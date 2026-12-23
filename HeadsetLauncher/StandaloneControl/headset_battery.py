"""Read the headset's battery for the launcher's main window; importing is inert.

Only reads: it does not wake the headset, start a session or write a reservation.
If another job holds the reservation, report "busy" and read the battery only.

Command line (used by the launcher):
    python headset_battery.py
"""
import argparse
import importlib.util
import json
import re
import sys
import subprocess
from functools import lru_cache
from types import SimpleNamespace

STATUS = {2: 'charging', 3: 'discharging', 4: 'not charging', 5: 'full'}


def parse_battery(text):
    """Turn `dumpsys battery` into level, state and whether external power is present."""
    def number(name):
        found = re.search(r'(?m)^\s*' + re.escape(name) + r':\s*(-?\d+)\s*$', text)
        return int(found.group(1)) if found else None

    def flag(name):
        found = re.search(r'(?m)^\s*' + re.escape(name) + r':\s*(true|false)\s*$', text)
        return found is not None and found.group(1) == 'true'

    level, scale = number('level'), number('scale') or 100
    if level is None or scale <= 0 or not 0 <= level <= scale:
        raise RuntimeError('The headset did not report a battery level.')
    return {'percent': round(level * 100 / scale), 'state': STATUS.get(number('status'), 'unknown'),
            'external_power': flag('AC powered') or flag('USB powered') or flag('Wireless powered'),
            # A computer's USB port (5 V, 900 mA): the headset reports power, yet in use the battery falls one to
            # two points a minute in every mode.
            # A USB charger at 9 V (power delivery) charges like a wall charger: only 5 V is a computer's port.
            'pc_usb': flag('USB powered') and not flag('AC powered') and not flag('Wireless powered')
                      and (number('Max charging voltage') or 0) < 7000000}


# A 70 W charger agrees one of two regimes when the cable goes in: "2.8 A" (full charge, +3.1 A asleep; seen at both
# 12 V / 2.8 A and 9 V / 2.8 A, both treated as normal charging) or "3.0 A" (5 V / 3.0 A or 12 V without PD), often stuck
# at 3-4 W (+0.3-0.4 A asleep, falling awake). Only unplugging and plugging the cable in again changes it. The headset's
# own charge counter between two readings gives the net current, without any helper on the headset.
SLOW_REGIME_MAX_CURRENT = 3000000   # uA, `Max charging current` in the stuck regime
# A second slow agreement exists: 9 V and `Max charging current` 2000000, "charging" while the battery falls (100 to
# 47 % in 65 min with a session awake); unplugging and plugging the cable in again gave 12 V and 2.8 A (and later 9 V
# and 2.8 A at 93 %). Both 9 V / 2.8 A and 12 V / 2.8 A remain outside SLOW_REGIMES (normal charging).
SLOW_REGIMES = (SLOW_REGIME_MAX_CURRENT, 2000000)
SLOW_NET_MA = 500                   # mA; below this the battery is not really charging
TREND_MIN_SECONDS, TREND_MAX_SECONDS = 45, 900


def charging_trend(text):
    """The parts of `dumpsys battery` the slow-charging check compares between two readings."""
    def number(name):
        found = re.search(r'(?m)^\s*' + re.escape(name) + r':\s*(-?\d+)\s*$', text)
        return int(found.group(1)) if found else None
    return {'counter_uah': number('Charge counter'), 'max_current_ua': number('Max charging current'),
            'max_voltage_uv': number('Max charging voltage'),
            'level': number('level'), 'scale': number('scale') or 100}


TREND_PATH = None        # the kept reading; None is HeadsetLauncher/state/battery-trend.json (tests give their own)
SLOW_TOP_PERCENT = 90   # above this the charge slows down by itself near the end


def power_source(reading, battery=None):
    """What the headset was fed by when a reading was taken: (on a charger, this PC's port, charge-current regime)."""
    battery = battery if battery is not None else reading
    return (bool(battery.get('external_power')), bool(battery.get('pc_usb')), reading.get('max_current_ua'))


def charging_slowly(previous, current, battery):
    """True when the headset says it is charging from a charger (not this PC's port), in a slow regime ("3.0 A", or 9 V at 2.0 A), well
    below its charge limit and below SLOW_TOP_PERCENT, and its charge counter rose less than SLOW_NET_MA over the
    last readings (45 s to 15 min apart, same known boot).

    Kept out on purpose: a battery held at its charge limit (the counter is flat there),
    the end of a charge (the current falls by itself above about 90 %), and "discharging" on a charger, which is
    the stuck regime with the headset awake but also any heavy load; the window says nothing then."""
    if not previous or not battery.get('external_power') or battery.get('pc_usb') or battery.get('state') != 'charging':
        return False
    limit = current.get('charge_limit') or 100
    if current.get('max_current_ua') not in SLOW_REGIMES or battery.get('percent', 100) >= min(limit - 2, SLOW_TOP_PERCENT):
        return False
    if not current.get('boot') or previous.get('boot') != current.get('boot') or previous.get('serial') != current.get('serial'):
        return False
    # The interval counts only while the headset was on the same charger and regime at both
    # ends. A battery that fell for most of the minute and met a good charger just before the second reading still
    # showed a negative balance. A kept reading from before this rule has no source: it is not compared.
    if 'external_power' not in previous or power_source(previous) != power_source(current, battery):
        return False
    seconds = current['at'] - previous['at']
    if not TREND_MIN_SECONDS <= seconds <= TREND_MAX_SECONDS or None in (previous.get('counter_uah'), current.get('counter_uah')):
        return False
    net_ma = (current['counter_uah'] - previous['counter_uah']) * 3.6 / seconds
    return net_ma < SLOW_NET_MA


CONTROLLER_LINE = re.compile(r'(?m)^\s*(\d+(?:\.\d+)?)\s.*ControllerFWUpgrade: update ([LR])Ctrl battery level: (\d+)\s*$')
CONTROLLER_MAX_AGE = 300  # seconds; the headset logs the level only while a controller is connected


VIRTUAL_ENDED = 'virtual-controllers-ended.json'


def note_virtual_controllers_ended(s):
    """The Manager's virtual controllers log the same battery line as real
    ones when they connect, so for five minutes after a Motion controllers session the Manager took them for real
    controllers ("Controllers L 100% R 100%") and opened a controllers-only app without asking; the headset then asked
    "Connect the Controller" inside. The headset's clock when they leave is kept, and older lines are not counted."""
    try:
        import state_files
        now = float(s.shell('date', '+%s', timeout=5, check=False).strip())
        target = state_files.path(VIRTUAL_ENDED)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({'headset_epoch': now}), encoding='utf-8')
    except Exception:
        pass


def virtual_controllers_ended():
    """The headset's clock when the Manager's virtual controllers last left, or None."""
    try:
        import state_files
        return float(json.loads(state_files.path(VIRTUAL_ENDED).read_text(encoding='utf-8'))['headset_epoch'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def parse_controllers(log, now, ignore_until=None):
    """The newest level the tracking service logged for each controller, kept only while it is recent. Lines up to
    `ignore_until` (and 3 s after) came from the Manager's own virtual controllers and are left out."""
    found = {}
    for stamp, side, percent in CONTROLLER_LINE.findall(log):
        if ignore_until is not None and float(stamp) <= ignore_until + 3:
            continue
        age = now - float(stamp)
        if 0 <= int(percent) <= 100 and -5 <= age <= CONTROLLER_MAX_AGE:
            found['left' if side == 'L' else 'right'] = {'percent': int(percent), 'age_seconds': max(0, round(age))}
    # With a controller switched off the headset logs level 0; that is "not connected", not an empty battery.
    found = {side: value for side, value in found.items() if value['percent'] > 0}
    return found or None


@lru_cache(maxsize=None)
def _tool(name, file):
    from session import ROOT
    spec = importlib.util.spec_from_file_location(name, ROOT / '.tools' / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def guard_refusal(raw):
    """None when the power owner's battery guard would allow a mode change on this `dumpsys battery` reply;
    otherwise its reason. The owner's own parser and guard are used (.tools/headset-runtime.py Device.battery and
    .tools/headset-control.py battery_guard, as HeadsetLauncher/Mouse/owner.py does), so the thresholds are theirs."""
    try:
        snapshot = _tool('pfdm_guard_runtime', 'headset-runtime.py').Device.battery(
            SimpleNamespace(shell=lambda *args, **kwargs: raw))
        _tool('pfdm_guard_control', 'headset-control.py').battery_guard(snapshot)
    except RuntimeError as error:
        # The guard's own words, with the missing spaces before numbers put back ("below30%" -> "below 30%").
        return re.sub(r'(?<=[a-z])(?=\d)', ' ', str(error))
    return None


def parse_headset_state(displays_text, power_text, mount_log):
    """Parse read-only display power, wakefulness, and on-head mount state."""
    displays_on = None
    text = displays_text or ''
    internal = re.search(r'(?ms)^Display\s+\d+\s+\(HWC display 0\):.*?(?=^Display\s+\d+|\Z)', text)
    mode_match = re.search(r'(?m)^\s*powerMode=(\w+)\s*$', internal.group(0) if internal else text)
    if mode_match:
        mode = mode_match.group(1)
        if mode == 'On':
            displays_on = True
        elif mode in ('Off', 'Doze', 'DozeSuspend'):
            displays_on = False
    awake = None
    wake_match = re.search(r'mWakefulness=([A-Za-z0-9_]+)', power_text or '')
    if wake_match:
        wake = wake_match.group(1)
        if wake == 'Awake':
            awake = True
        elif wake in ('Asleep', 'Dozing'):
            awake = False
    on_head = None
    events = []
    for line in (mount_log or '').splitlines():
        m = re.match(r'^\s*(\d+(?:\.\d+)?)\s+.*?Mount state changed to \(?([01])\)?\s*$', line)
        if m:
            events.append((float(m.group(1)), int(m.group(2))))
    if events:
        events.sort(key=lambda item: item[0])
        on_head = events[-1][1] == 1
    return {'awake': awake, 'displays_on': displays_on, 'on_head': on_head}


def read_headset_state(s):
    """Read-only display power, wakefulness and mount state; failures leave individual fields None."""
    def safe_shell(*args):
        try:
            return s.shell(*args, timeout=6, check=False) or ''
        except Exception:
            return ''
    displays = safe_shell('dumpsys', 'SurfaceFlinger', '--displays')
    power = safe_shell('dumpsys', 'power')
    mount = safe_shell('logcat', '-d', '-v', 'epoch', '-e', 'Mount', '-s', 'rruntimeservice')
    return parse_headset_state(displays, power, mount)


def slow_charging_profile(s, raw):
    """A single charger observation, independent of the measured charge trend."""
    if (charging_trend(raw)['max_current_ua'] != SLOW_REGIME_MAX_CURRENT
            or not re.search(r'(?m)^\s*AC powered:\s*true\s*$', raw)
            or not re.search(r'(?m)^\s*USB powered:\s*false\s*$', raw)):
        return False
    try:
        usb = s.shell('dumpsys', 'usb', timeout=3)
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return False
    return re.findall(r'(?m)^\s*can_change_power_role\s*=\s*(\S+)\s*$', usb) == ['false']


def read(s):
    # `settings system box_battery_info` is not shown: it belongs to the Dream Box accessory and keeps its last value
    # when the box is not connected. The controllers have no setting or service of their own: their level is read
    # from the headset's log, where the tracking service writes it while they are connected.
    # The main window says nothing about a charger that seems to deliver too little. The
    # single rule behind it gave the same advice for a heavy session, a battery above its charge limit and a
    # charger that had stopped. The session's own stop at 25 % on a falling battery stays (owner.py, ChargeTrend).
    raw = s.shell('dumpsys', 'battery')
    headset = parse_battery(raw)
    if slow_charging_profile(s, raw):
        headset['slow_charging_profile'] = True
    try:
        headset['charging_slowly'] = _check_slow_charging(s, raw, headset)
    except Exception:
        pass
    now = None
    try:
        now = float(s.shell('date', '+%s').strip())
        # During a session this logcat took longer than 20 s and its timeout lost the whole
        # reading, so the battery line went blank. Bounded, and a slow or failed read leaves only the controllers out.
        controllers = parse_controllers(s.shell('logcat', '-d', '-v', 'epoch', '-s', 'ControllerFWUpgrade:I', timeout=8), now,
                                        virtual_controllers_ended())
    except (RuntimeError, ValueError, subprocess.TimeoutExpired, OSError):
        controllers = None
    result = {'headset': headset, 'controllers': controllers}
    try:
        import headset_question
        # A question the headset's Home shows and nobody answered: the main window offers to clear it.
        question = headset_question.read(s, check=True)
    except Exception:
        # A read that timed out or failed says nothing about the question. The
        # window keeps what it last knew instead of taking it as answered and erasing the guidance for it.
        question = None
        result['headset_question_unknown'] = True
    if question:
        result['headset_question'] = question
    state = {}
    try:
        state = read_headset_state(s)
        if any(value is not None for value in state.values()):
            result['headset_state'] = state
    except Exception:
        pass
    try:
        import tracking
        if state.get('awake') is not False:
            if state.get('awake') and tracking.tracking_restore_pending(s):
                result['tracking_restore_pending'] = True
            lost_state = tracking.read_tracking_loss(s, now=now)
            if lost_state.get('lost'):
                try:
                    import session_options
                    opts = (session_options.load_or_none()
                            if session_options.load is session_options._REAL_LOAD
                            else session_options.load())
                    auto_enabled = (state.get('awake') is True and not result.get('tracking_restore_pending')
                                    and isinstance(opts, dict) and opts.get('recover_lost_tracking') is True)
                except Exception:
                    auto_enabled = False
                result['tracking_lost'] = dict(lost_state, auto_repair_enabled=auto_enabled)
    except Exception:
        pass
    return result


def _check_slow_charging(s, raw, headset, *, clock=None, path=None):
    """Compare this reading with the one kept from the last time, then keep this one (HeadsetLauncher/state)."""
    import time
    from session import ROOT
    path = path or TREND_PATH or ROOT / 'HeadsetLauncher/state/battery-trend.json'
    boot = str(getattr(s, 'boot', '') or '')
    if not boot:
        # The "busy" reading (another job holds the headset) has not read the boot: read it, or compare nothing.
        boot = (s.shell('settings', 'get', 'global', 'boot_count') or '').strip()
        boot = boot if boot.isdecimal() else ''
    limit = (s.shell('settings', 'get', 'system', 'yvr_battery_plugin_limit') or '').strip()
    current = dict(charging_trend(raw), at=(clock or time.time)(), serial=str(getattr(s, 'serial', '')),
                   boot=boot, charge_limit=int(limit) if limit.isdecimal() else None,
                   external_power=bool(headset.get('external_power')), pc_usb=bool(headset.get('pc_usb')))
    try:
        previous = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        previous = None
    slow = charging_slowly(previous, current, headset)
    # Keep the older reading while it is still short of the minimum gap, so quick refreshes still compare; a clock
    # that went back replaces it.
    gap = current['at'] - (previous or {}).get('at', 0)
    changed_source = bool(previous) and ('external_power' not in previous or power_source(previous) != power_source(current))
    if not previous or gap >= TREND_MIN_SECONDS or gap < 0 or previous.get('boot') != current['boot'] or changed_source:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(current), encoding='utf-8')
        except OSError:
            pass
    return slow


def _virtual_pair_active(s):
    # The tracking service reports 100% even for simulated controllers.
    # Until the end marker exists, consult only the current owner's receipt.
    from pathlib import Path
    path = getattr(s, 'reservation', None)
    if not isinstance(path, Path):
        return False
    try:
        lease = json.loads(path.read_text(encoding='utf-8-sig'))
        name = lease.get('sessao') if isinstance(lease, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r'standalone-[0-9a-f]{32}', name):
            return False
        report = json.loads((path.parent / name / 'session.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if not isinstance(report, dict) or report.get('session') != name or report.get('ended'):
        return False
    menu = report.get('headset_menu')
    if isinstance(menu, dict) and menu.get('connected') == '1:1' and not menu.get('restored'):
        return True
    # SimulatedSession releases the pair before restoring hands on each switch.
    return (report.get('input_method') == 'service-connected-counter-free-right-controller'
            and report.get('hands_changed') is True and not report.get('hands_restored')
            and not report.get('physical_controller_took_over'))


def execute(steam_link_session=None):
    from session import Session, ROOT, ANY, SUPPORTED_FIRMWARES, headset_reserved
    s = Session('home')
    # Battery and log reads use no VR runtime contract; they run on any firmware. The launcher
    # warns once when the firmware is not one this build was tested on.
    s.firmware_policy = ANY
    if headset_reserved(s):
        # Another job holds the headset (here or in another checkout of this repository): still read the battery, which only reads;
        # otherwise the window would keep an old level through a whole session. Nothing else is checked or applied.
        try:
            result = dict(read(s), busy=True)
            if result.get('controllers') and _virtual_pair_active(s):
                result['controllers'] = None
            return result
        except Exception:
            return {'busy': True}
    identity = s.identity()
    result = read(s)
    if identity.get('firmware'):
        result.update(firmware=identity['firmware'], firmware_tested=identity['firmware'] in SUPPORTED_FIRMWARES)
    # The launcher takes the first boot it reads as its starting point: only a later boot is a restart it saw.
    result['boot_identity'] = {'serial': str(identity['serial']), 'boot': str(identity['boot'])}
    try:
        import power_reapply
        # Off unless the user switched it on in Headset options; the launcher then runs power_reapply.py once.
        # Flagged only when the apply's owner would accept it (battery_guard); otherwise the reading waits.
        # The battery is read again for the guard only when a reapply is pending.
        if power_reapply.due(power_reapply.load(), identity, lambda: s.shell('dumpsys', 'battery')):
            result['power_mode_reapply'] = True
        asking = power_reapply.question(power_reapply.load(), identity)
        if asking:
            result['power_mode_question'] = asking
    except Exception:
        pass
    if steam_link_session:
        from steam_link_notice import check
        result['steam_link'] = check(s, identity, steam_link_session,
                                    ROOT / 'HeadsetLauncher/state/steam-link-version-check.json')
    return result


def execute_fix_tracking(auto=False, *, session_factory=None, mutex_factory=None, sleep=None, options_loader=None):
    """Fix stuck Lost Tracking from the main window when the headset is idle (no session or other reservation).
    Never calls dumpsys vrruntimeservice_native -d and never touches intentional 3DoF (vr_tracking_enabled == 0)."""
    import time
    from session import Session, ANY, headset_reserved, write_reservation, utc
    import tracking
    s = (session_factory or (lambda: Session('home')))()
    s.firmware_policy = ANY
    if headset_reserved(s):
        raise RuntimeError('The headset is in use by another session; nothing was changed.')
    mutex_ctx = _tool('pfdm_guard_runtime', 'headset-runtime.py').CaptureMutex() if mutex_factory is None else mutex_factory()
    with mutex_ctx:
        write_reservation(s.reservation, {
            'sessao': s.id,
            'projeto': 'PDFM_MANAGER',
            'inicio_utc': utc(),
            'o_que_vai_mudar': 'Fix stuck Lost Tracking from the main window (vr_tracking_enabled 0 -> 1.5 s -> 1; no dumpsys -d)',
        })
        try:
            s.identity()
            return tracking.repair_idle_tracking_loss(
                s,
                auto=auto,
                sleep=time.sleep if sleep is None else sleep,
                options_loader=options_loader,
            )
        finally:
            try:
                if s.reservation.exists() and json.loads(s.reservation.read_text(encoding='utf-8-sig')).get('sessao') == s.id:
                    s.reservation.unlink()
            except (OSError, ValueError):
                pass


WAKE_ORIGIN = 'main window: Wake headset'


def execute_wake(*, session_factory=None, sleep=None, attempts=6):
    """Wake headset in the main window. After a double tap the headset could not be woken by
    hand, only Show game did it. The Android wake key through the Manager's one power-key path (power_keys.py, journal
    headset-power-keys.jsonl), then the power service is read until it says Awake. Nothing else: no session, no reservation,
    no setting; so it also works while PC VR Direct holds the headset. Returns {'awake': bool, 'wakefulness': text}."""
    import time
    import power_keys
    from session import Session, ANY
    s = (session_factory or (lambda: Session('home')))()
    s.firmware_policy = ANY
    identity = s.identity()
    power_keys.send(s.shell, 'KEYCODE_WAKEUP', origin=WAKE_ORIGIN, reason='the person pressed Wake headset',
                    serial=identity.get('serial'), boot=identity.get('boot'), timeout=20)
    wakefulness = None
    for _ in range(attempts):
        (sleep or time.sleep)(0.5)
        power = s.shell('dumpsys', 'power', check=False) or ''
        found = re.search(r'mWakefulness=([A-Za-z0-9_]+)', power)
        wakefulness = found.group(1) if found else None
        if wakefulness == 'Awake':
            break
    result = {'awake': wakefulness == 'Awake', 'wakefulness': wakefulness}
    if result['awake']:
        timeout = re.search(r'\bmScreenOffTimeoutSetting=(\d+)', power)
        if timeout:
            result['screen_off_ms'] = int(timeout[1])
        result['ac_power'] = bool(re.search(r'\bmPlugType=1\b', power))
    return result


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=('read', 'fix-tracking', 'wake'), default='read')
    parser.add_argument('--auto', action='store_true')
    parser.add_argument('--steam-link-session')
    args = parser.parse_args()
    try:
        if args.action == 'wake':
            result = execute_wake()
        else:
            result = execute_fix_tracking(auto=args.auto) if args.action == 'fix-tracking' else execute(args.steam_link_session)
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
