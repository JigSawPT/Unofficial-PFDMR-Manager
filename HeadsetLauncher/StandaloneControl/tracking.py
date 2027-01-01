"""Effective runtime tracking and the existing bounded 6DoF transition.

Import is inert. The caller owns the awake owner, reservation, cancellation and
the point in its lifecycle where changing tracking is permitted.
"""
import datetime as dt
import json
from pathlib import Path
import re
import time


def presented_client(dump):
    found = re.findall(r'(?m)^\s*PresentedClient:\d+ ([\w.]+)\s*$', dump)
    return found[-1] if found else None


def app_layer_ready(dump, pid, package):
    """True when the runtime presents this process and its app layer is ready to be shown.

    Measured: after a Home restart the old "presents Home" line can still be
    the previous process, and a new Home needs about 20 s (Default) or 37 s (Eco) before its layer
    reports ready. An app started before that never gets its window."""
    found = re.findall(r'(?m)^\s*PresentedClient:(\d+) ([\w.]+)', dump)
    if not found or found[-1] != (str(pid), package):
        return False
    return re.search(r'(?m)^type:app \|.*\| ready:yes \|', dump) is not None


def tracking_mode(dump):
    found = re.findall(r'(?m)^\s*TrackingMode: (\w+)', dump)
    return found[-1] if found else None


def tracking_loss(dump):
    found = re.findall(r'(?m)^\s*TrackingLoss:\s*(\w+)', dump)
    return found[-1] if found else None


GUARDIAN_SHOWN = re.compile(r'\brruntimeservice:\s*\[Focus\]\s+com\.yvr\.guardianservice\s+visible change\((\d) -> (\d)\)')
GUARDIAN_FRAME = re.compile(r'\bguardianservice:\s*SubmitFrame:\s*Frame=\[\d+\]')
TRACKING_LOSS_PAUSE = re.compile(r'\bFOO\s*:\s*BoundaryPause\s+trackingloss:1\b')
TRACKING_LOSS_END = re.compile(r'\bFOO\s*:\s*BoundaryPause\s+trackingloss:0\b')
TRACKING_LOSS_RESUME = re.compile(r'\bFOO\s*:\s*BoundaryResume\s+curResume\s+(?:\d+,)*0\s*$')
TRACKING_SLEEP = re.compile(r'\b(?:FOO\s*:\s*worker loop wait|rruntimeservice:\s*Screen off timer expired)\b')
SLAM_QUALITY = re.compile(r'\bDataMonitor:\s*\(slam\):[^\n]*\[ql:\s*(\d+)\s+([0-9.]+)\]\s*total:(\d+)')
CARD_FRAME_SECONDS = 20.0   # the guardian draws a frame about every 12.5 s while the card is up


CARD_REPAIR_AFTER_SECONDS = 15.0   # a stuck card is repaired by itself only after it has lasted this long
TRACKING_LOG_WINDOW_SECONDS = 600.0  # real time window (-T <epoch.mmm>), never raw line count (-t 400 cuts ~10 s on Android 14)
AUTO_REPAIR_REASONS = frozenset(('guardian_visible', 'guardian_frame', 'guardian_pause', 'startup_tracking_loss'))
# The card itself is on screen (its visibility change or its own frames), not only a BoundaryPause.
CARD_SEEN_REASONS = frozenset(('guardian_visible', 'guardian_frame'))
TRACKING_LOSS_END_REASONS = frozenset(('guardian_pause', 'slam_quality', 'startup_tracking_loss_unconfirmed'))


def _tracking_log_args(now, tags, *, window=TRACKING_LOG_WINDOW_SECONDS):
    """Logcat arguments bounded by a real epoch timestamp (-T <sec>.000) instead of raw line count (-t 400).
    Android 14 logd applies integer -t <N> to the unfiltered ring buffer before -s, dropping >10 s history."""
    if now is not None:
        since = max(0.0, float(now) - float(window))
        return ('logcat', '-d', '-v', 'epoch', '-T', f'{since:.3f}', '-s', *tags)
    return ('logcat', '-d', '-v', 'epoch', '-s', *tags)


def auto_repair_wait(lost, reason, age_seconds, *, after=CARD_REPAIR_AFTER_SECONDS):
    """Seconds before a stuck Lost Tracking card may be repaired by itself (0.0 = now), or None when not auto-repairable.
    Same criterion as LiveSession.tracking_auto_repair_wait (AUTO_REPAIR_REASONS and CARD_REPAIR_AFTER_SECONDS)."""
    if not lost or reason not in AUTO_REPAIR_REASONS or age_seconds is None:
        return None
    return max(0.0, after - age_seconds)


def parse_tracking_loss(log, now=None, *, include_pause=True):
    """Parse bounded logcat output (epoch timestamps; rruntimeservice, guardianservice, FOO, DataMonitor) for active
    Lost Tracking. Uses the same cheap log signals as LiveSession without ever calling dumpsys vrruntimeservice_native -d."""
    lost = False
    reason = None
    since = None
    saw_visibility = False
    last_hidden = None
    last_frame = None
    first_frame = None
    for line in (log or '').splitlines():
        parts = line.split()
        try:
            stamp = float(parts[0])
        except (IndexError, ValueError):
            stamp = None
        change = GUARDIAN_SHOWN.search(line)
        if change:
            saw_visibility = True
            shown = change.group(2) == '1'
            if shown:
                if not lost or reason not in AUTO_REPAIR_REASONS:
                    since = stamp
                elif since is None:
                    since = stamp
                lost = True
                reason = 'guardian_visible'
                last_hidden = None
                last_frame = first_frame = None
            else:
                lost = False
                reason = None
                since = None
                last_hidden = stamp
                last_frame = first_frame = None
        elif GUARDIAN_FRAME.search(line):
            if stamp is not None:
                if last_hidden is None or (stamp - last_hidden) > 2.0:
                    last_frame = stamp
                    if first_frame is None:
                        first_frame = stamp
            if lost and reason == 'guardian_pause':
                reason = 'guardian_frame'
        elif include_pause and TRACKING_LOSS_PAUSE.search(line):
            if not lost:
                lost = True
                reason = 'guardian_pause'
                since = stamp
        elif TRACKING_LOSS_END.search(line):
            # A frame can outlive the start of the episode in the bounded log.
            last_frame = first_frame = None
            if lost and (reason in TRACKING_LOSS_END_REASONS or reason == 'guardian_frame'):
                lost = False
                reason = None
                since = None
        elif TRACKING_LOSS_RESUME.search(line):
            last_frame = first_frame = None
            if lost and reason in ('guardian_pause', 'guardian_frame'):
                lost = False
                reason = None
                since = None
        elif TRACKING_SLEEP.search(line):
            # Real headset D3_4.7.0.191: normal wake/sleep cycles log BoundaryPause trackingloss:1
            # without trackingloss:0; sleep boundaries must not carry a prior wake's pause forward.
            if lost and reason == 'guardian_pause':
                lost = False
                reason = None
                since = None
        else:
            slam = SLAM_QUALITY.search(line)
            if slam and int(slam.group(3)) >= 100 and float(slam.group(2)) >= 0.8:
                # Matches LiveSession._handle_tracking_line: healthy SLAM clears a transient wake BoundaryPause,
                # while NEVER clearing a visible guardian card or SubmitFrame.
                if lost and reason == 'guardian_pause':
                    lost = False
                    reason = None
                    since = None
    if lost and reason == 'guardian_frame' and now is not None and last_frame is not None and not (-5.0 <= (now - last_frame) <= CARD_FRAME_SECONDS):
        lost = False
        reason = None
        since = None
    if not lost and last_frame is not None and now is not None and -5.0 <= (now - last_frame) <= CARD_FRAME_SECONDS:
        if not saw_visibility or (last_hidden is not None and (last_frame - last_hidden) > 2.0):
            lost = True
            reason = 'guardian_frame'
            since = first_frame
    if not lost:
        return {'lost': False, 'reason': None, 'since_epoch': None, 'age_seconds': None, 'auto_repair_wait': None}
    age = max(0.0, now - since) if (now is not None and since is not None) else None
    wait = auto_repair_wait(True, reason, age)
    return {
        'lost': True,
        'reason': reason,
        'since_epoch': since,
        'age_seconds': round(age, 1) if age is not None else None,
        'auto_repair_wait': round(wait, 1) if wait is not None else None,
    }


def read_tracking_loss(session, *, now=None, timeout=6, strict=False):
    """Cheap read-only check for Lost Tracking from bounded logcat tags; never calls dumpsys vrruntimeservice_native -d."""
    if now is None:
        try:
            clock = (session.shell('date', '+%s', timeout=5, check=strict) or '').strip()
            now = float(clock) if clock else None
            if strict and now is None:
                raise RuntimeError('Could not read the headset clock.')
        except Exception:
            if strict:
                raise
            now = None
    try:
        raw = session.shell(*_tracking_log_args(now, ('rruntimeservice:I', 'guardianservice:I', 'FOO:I', 'DataMonitor:I')),
                            timeout=timeout, check=strict)
        if strict and not isinstance(raw, str):
            raise RuntimeError('Could not read tracking log.')
        log = raw or ''
    except Exception:
        if strict:
            raise
        return {'lost': False, 'reason': None, 'since_epoch': None, 'age_seconds': None, 'auto_repair_wait': None}
    return parse_tracking_loss(log, now)


def _pending_tracking_path(session, pending_path=None):
    if pending_path is not None:
        return Path(pending_path)
    res = getattr(session, 'reservation', None)
    if res is not None:
        return Path(res).parent / 'fix-tracking.pending.json'
    return None


def _read_pending_tracking(path, session):
    if path is None:
        return False
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return False
    if not (isinstance(data, dict) and data.get('before') == '1' and data.get('set') == '0'):
        return False
    rec_serial = str(data.get('serial') or '')
    cur_serial = str(getattr(session, 'serial', '') or '')
    boot = str(getattr(session, 'boot', '') or '')
    return bool(cur_serial and rec_serial == cur_serial and boot and data.get('boot') == boot)


def tracking_restore_pending(session, pending_path=None):
    if not _read_pending_tracking(_pending_tracking_path(session, pending_path), session):
        return False
    current = session.shell('settings', 'get', 'system', 'vr_tracking_enabled', timeout=6)
    return (current or '').strip() == '0'


def _write_pending_tracking(path, session):
    if path is None:
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        'serial': str(getattr(session, 'serial', '') or ''),
        'boot': str(getattr(session, 'boot', '') or ''),
        'before': '1',
        'set': '0',
        'utc': dt.datetime.now(dt.timezone.utc).isoformat(),
    }), encoding='utf-8')


def _clear_pending_tracking(path):
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def repair_idle_tracking_loss(session, *, auto=False, sleep=time.sleep, options_loader=None, now=None, pending_path=None,
                              card_after=None):
    """Toggle vr_tracking_enabled 0 -> 1.5 s -> 1 outside a session without ever calling dumpsys vrruntimeservice_native -d.
    Never overrides intentional 3DoF (vr_tracking_enabled == 0 unless manually resuming a repair from this boot).
    Verifies both vr_tracking_enabled == 1 and that Lost Tracking cleared before reporting repaired=True.
    card_after (PC VR): seconds the card itself (CARD_SEEN_REASONS) must have stayed, instead of
    CARD_REPAIR_AFTER_SECONDS; a BoundaryPause alone still waits CARD_REPAIR_AFTER_SECONDS.
    The caller owns reservation checks."""
    if auto:
        if options_loader is None:
            import session_options
            opts = (session_options.load_or_none()
                    if session_options.load is session_options._REAL_LOAD
                    else session_options.load())
        else:
            try:
                opts = options_loader()
            except Exception:
                opts = None
        if not isinstance(opts, dict):
            return {'repaired': False, 'skipped': 'options_unreadable', 'reason': 'Could not read saved options; nothing was changed.'}
        if opts.get('recover_lost_tracking') is not True:
            return {'repaired': False, 'skipped': 'option_off', 'reason': 'Automatic lost-tracking repair is off.'}
        try:
            power = session.shell('dumpsys', 'power', timeout=6) or ''
        except Exception:
            power = ''
        wake = re.search(r'mWakefulness=([A-Za-z0-9_]+)', power)
        if wake and wake.group(1) in ('Asleep', 'Dozing'):
            return {'repaired': False, 'skipped': 'asleep', 'reason': 'The headset is asleep; nothing was changed.'}
        if not wake or wake.group(1) != 'Awake':
            return {'repaired': False, 'skipped': 'awake_unknown', 'reason': 'Could not confirm the headset is awake; nothing was changed.'}
        if tracking_restore_pending(session, pending_path):
            return {'repaired': False, 'skipped': 'restore_pending',
                    'reason': 'Position tracking is off. Press the "Fix tracking" button to turn 6DoF back on.'}
        status = read_tracking_loss(session, now=now, strict=True)
        if not status['lost']:
            return {'repaired': False, 'skipped': 'not_lost', 'reason': 'Headset tracking already recovered.'}
        wait = status['auto_repair_wait']
        if card_after is not None and status['reason'] in CARD_SEEN_REASONS and status['age_seconds'] is not None:
            wait = round(max(0.0, card_after - status['age_seconds']), 1)
        if wait is None:
            return {'repaired': False, 'skipped': 'not_repairable', 'reason': 'Tracking loss is not a stuck Lost Tracking card.'}
        if wait > 0:
            return {'repaired': False, 'skipped': 'too_recent', 'wait_seconds': wait,
                    'reason': 'Lost Tracking just appeared; waiting before repairing.'}
    debt_path = _pending_tracking_path(session, pending_path)
    pending = _read_pending_tracking(debt_path, session)
    current = (session.shell('settings', 'get', 'system', 'vr_tracking_enabled', timeout=6) or '').strip()
    if current == '0' and (auto or not pending):
        return {'repaired': False, 'skipped': 'intentional_3dof',
                'reason': 'Position tracking is off. Turn it on in the headset if you want 6DoF.'}
    if current not in ('0', '1'):
        raise RuntimeError('Could not confirm headset tracking is on; nothing was changed.')

    def restore_one():
        try:
            session.shell('settings', 'put', 'system', 'vr_tracking_enabled', '1', timeout=6)
        finally:
            # Even a timed-out put can have arrived. Retire only a confirmed restoration.
            readback = (session.shell('settings', 'get', 'system', 'vr_tracking_enabled', timeout=6) or '').strip()
            if readback == '1':
                _clear_pending_tracking(debt_path)
        return readback

    after = None
    if current == '1':
        _write_pending_tracking(debt_path, session)
        primary_err = None
        try:
            session.shell('settings', 'put', 'system', 'vr_tracking_enabled', '0', timeout=6)
            sleep(1.5)
        except BaseException as exc:
            primary_err = exc
            raise
        finally:
            try:
                after = restore_one()
            except Exception:
                if primary_err is None:
                    raise
    else:
        after = restore_one()

    if after != '1':
        raise RuntimeError('Could not confirm headset tracking returned to on (read: ' + repr(after) + ').')

    loss_cleared = False
    for attempt in range(4):
        try:
            post = read_tracking_loss(session, now=now, strict=True)
            if not post['lost']:
                loss_cleared = True
                break
        except Exception:
            break
        if attempt < 3:
            sleep(1.0)
    if not loss_cleared:
        return {
            'repaired': False,
            'verified': False,
            'tracking_setting': '1',
            'loss_cleared': False,
            'skipped': 'not_confirmed',
            'auto': bool(auto),
            'reason': 'Position tracking is back on, but Lost Tracking could not be confirmed cleared.',
        }
    return {
        'repaired': True,
        'verified': True,
        'tracking_setting': '1',
        'loss_cleared': True,
        'auto': bool(auto),
    }


def lost_card_on_screen(session, log=None, now=None):
    """True when the headset's log says the Lost Tracking card is up: its last visibility change was 0 -> 1, or it
    drew a frame in the last CARD_FRAME_SECONDS with no 1 -> 0 after it. Reads the log only (no runtime dump)."""
    return lost_card_age(session, log, now) is not None


def lost_card_age(session, log=None, now=None):
    """Seconds the Lost Tracking card has been up, or None when the log does not say it is up (see lost_card_on_screen).
    Uses the same time-windowed logcat read as read_tracking_loss, matching only the
    guardian card itself (visible change / SubmitFrame) and never a transient wake BoundaryPause."""
    if log is None:
        try:
            if now is None:
                now = float(session.shell('date', '+%s').strip())
            log = session.shell(*_tracking_log_args(now, ('rruntimeservice:I', 'guardianservice:I')))
        except Exception:
            return None
    state = parse_tracking_loss(log, now, include_pause=False)
    if not state['lost']:
        return None
    since = state['since_epoch']
    if now is None or since is None:
        return 0.0
    return max(0.0, float(now) - float(since))


class TrackingUnavailable(RuntimeError):
    """Valid runtime readings did not reach 6DoF; transport errors are distinct."""
    def __init__(self, record):
        self.record = record
        super().__init__('The headset did not reach 6DoF tracking (runtime ' + record['mode'] + '). '
                         'Place it where its cameras see the room and try again.')


def startup_loss(prepared):
    """(reason, since) for a tracking loss read while the Home was prepared (the `home_tracking_preparation` record).
    Only a loss that the log confirmed as the stuck Lost Tracking card is repaired by
    itself; a loss read once (the headset being moved) waits for the card to show up, like a low SLAM quality. `since`
    is the monotonic instant the loss was first read, so the 15 s are counted from there; a loss that survived the
    repair starts its 15 s again (None = now). With the repair option off the log is not read and nothing says the loss
    was not the card: it stays what it was (SLAM does not clear it, a dark room keeps reporting good SLAM)."""
    reason = 'startup_tracking_loss_unconfirmed' if prepared.get('loss_not_confirmed') else 'startup_tracking_loss'
    since = None if prepared.get('toggled') else prepared.get('loss_first_seen')
    return reason, since


# Said when the fix tracking_reach_6dof is switched off and the headset stayed in 3DoF.
TRACKING_3DOF = ('The headset is in head turning only (3DoF): moving around does not move the view. For full '
                 'tracking, turn on "Switch tracking off and on when the headset stays in 3DoF" in Manager functions '
                 'and fixes.')


def reach_6dof_fix():
    """Whether the optional fix tracking_reach_6dof is on (workarounds.py); unreadable means off."""
    try:
        from workarounds import enabled
        return enabled('tracking_reach_6dof')
    except Exception:
        return False


def ensure_6dof(session, report, label, *, sleep=time.sleep, repair_lost=False):
    """Observe first, then use the project's existing 0→1 repair if necessary.

    Steam Link requires success. A Home caller may retain its existing entry
    route after TrackingUnavailable; it must not swallow shell or cancellation
    errors. No owner is created here and no input connection is managed here.
    """
    record = {'label': label}
    report.setdefault('tracking', []).append(record)

    def read_dump():
        dump = session.shell('dumpsys', 'vrruntimeservice_native', '-d')
        record.update(mode=tracking_mode(dump), presented=presented_client(dump), loss=tracking_loss(dump))
        # The instant a loss was first read goes with the answer, so the window counts its
        # 15 s from there; a loss that reads "no" again starts over.
        if record['loss'] == 'yes':
            record.setdefault('loss_first_seen', time.monotonic())
        else:
            record.pop('loss_first_seen', None)
        return dump

    def wait_for(wanted, tries, settled_other=None):
        seen = 0
        # Poll every 1 s with the same total budget as `tries` x 2 s
        # and the same 2 s steady threshold (3 readings at 0, 1, 2 s) before repairing a 3DoF baseline.
        total = max(1, (tries - 1) * 2 + 1)
        for attempt in range(total):
            read_dump()
            if record['mode'] == wanted:
                return True
            seen = seen + 1 if settled_other and record['mode'] == settled_other else 0
            if seen >= 3:
                record['steady_before_repair'] = settled_other
                return False
            if attempt + 1 < total:
                sleep(1)
        return False

    def wait_for_loss_cleared():
        for attempt in range(9):
            read_dump()
            if record['loss'] != 'yes':
                return True
            if attempt + 1 < 9:
                sleep(1)
        return False

    if wait_for('6dof', 5, settled_other='3dof'):
        # Measured: after a start in a dark room the runtime can stay in 6DoF
        # with TrackingLoss: yes until tracking is switched off and on again. The same
        # 0->1 repair below clears it; the person can turn this off in Headset options.
        if not (repair_lost and record.get('loss') == 'yes'):
            return record
        # A loss read once can be the headset being moved or picked up, and the 0->1 repair then restarted the Home.
        # The stuck loss shows the Lost Tracking card (the guardian overlay), which the log tells without another
        # runtime dump (no new `dumpsys vrruntimeservice_native -d`).
        age = lost_card_age(session)
        record['lost_card'] = age is not None
        if age is None:
            record['loss_not_confirmed'] = True
            return record
        # The 15 s count from the card's own first sign, however early the start saw it.
        record['loss_first_seen'] = min(record.get('loss_first_seen', float('inf')), time.monotonic() - age)
        if age < CARD_REPAIR_AFTER_SECONDS:
            record['loss_card_young'] = True    # the window repairs it when the 15 s are over, if it is still there
            return record
        record['lost_repair'] = True
    elif not reach_6dof_fix():
        # The optional fix tracking_reach_6dof (workarounds.py) is switched off: the headset stays as it is.
        record['reach_6dof'] = 'switched off'
        if record['mode'] not in ('3dof', 'stop'):
            raise RuntimeError('The effective headset tracking mode could not be read.')
        raise TrackingUnavailable(record)
    record['toggled'] = True
    session.shell('settings', 'put', 'system', 'vr_tracking_enabled', '0')
    record['three_dof_observed'] = wait_for('3dof', 5)
    session.shell('settings', 'put', 'system', 'vr_tracking_enabled', '1')
    if not wait_for('6dof', 15):
        if record['mode'] not in ('3dof', 'stop'):
            raise RuntimeError('The effective headset tracking mode could not be read.')
        raise TrackingUnavailable(record)
    if record.get('lost_repair') and record.get('loss') == 'yes':
        # Best effort only: a session that still reads a loss continues exactly as before.
        record['loss_cleared'] = wait_for_loss_cleared()
    return record
