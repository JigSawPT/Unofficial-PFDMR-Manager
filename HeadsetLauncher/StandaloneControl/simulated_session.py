"""Service-connected, payload-only right controller for retained native apps.

This backend owns its connection helper. Controllers resting on their charger
are adopted as they are; a controller that is being held keeps the input.
"""
from dataclasses import replace
import hashlib
import json
import re
import shlex
import subprocess
import sys
import os
import threading
import time
from deovr_session import DeovrSession, PhysicalControllerUnavailable
from live_session import LiveSession, live_foreground, visible_package
from home_widget import HOME, HomeWidget
from session import Session, ROOT, HERE, REMOTE, NO_WINDOW, utc, verify_build, write_reservation, helper_reason
from tracking import TRACKING_3DOF, TrackingUnavailable, ensure_6dof, startup_loss


def lost_tracking_warning(repair_lost, toggled):
    """The line for a start that still shows Lost Tracking in 6DoF. After a restart in the dark nothing may have been
    toggled (the card was not yet in the log), so the line must not say tracking was turned off and on; the control
    window repairs a card that stays. The time it takes is about 15 s, not "a few"."""
    if not repair_lost:
        return ('The headset lost tracking. Turn on "Fix lost tracking when a session starts" '
                'in Headset settings, then start again.')
    if toggled:
        return 'The headset still shows Lost Tracking after turning tracking off and on. Stop the session and start it again.'
    return 'The headset shows Lost Tracking. If it stays, the control window fixes it by itself within about 15 seconds.'


class PhysicalControllersPresent(PhysicalControllerUnavailable):
    pass


class InputCleanupError(RuntimeError):
    """Switching control off (or undoing a refused switch-on) did not confirm every restoration."""


class HomeProcessChanged(RuntimeError):
    """Home restarted before the native input connection could be made."""


class EarlyWork:
    """What a session prepares while it waits for the person to switch the physical controllers off (so that
    "Preparing controls" does not run the Home preparation, the pushes and the widget install only after that
    wait). The thread pushes the three helpers, stages and installs the Home widget archive and prepares the Home;
    _start_input then takes the result, joining the thread first, and does only what is left."""
    def __init__(self):
        self.thread = None
        self.cancel = threading.Event()
        self.pushed = {}          # key -> remote path of a helper already on the headset
        self.home_pid = None
        self.home_ready = False
        self.finished_at = None
        self.widget = None
        self.widget_error = None
        self.error = None
        self.notes = []           # the status lines the preparation would have shown over the "switch off" request
        self.started_at = time.monotonic()


def input_device(reply):
    words = re.findall(r'\b[0-9a-fA-F]{8}\b', reply)
    if len(words) < 2 or int(words[0], 16) != 0 or int(words[1], 16) not in (0, 1, 2):
        raise RuntimeError('The input service did not return a valid device state.')
    return int(words[1], 16)


def resume_component(activities, package):
    pattern = r'ActivityRecord\{[^\n}]*\bu0 (' + re.escape(package) + r'/[A-Za-z0-9_.$]+)\s'
    resumed = re.search(r'ResumedActivity:\s*' + pattern, activities)
    found = resumed or re.search(pattern, activities)
    if not found:
        raise RuntimeError('The current app activity could not be identified without restarting it.')
    return found[1]


def verify_helpers():
    receipt = json.loads((HERE / 'build/simulated-receipt.json').read_text(encoding='utf-8'))
    if receipt.get('firmware') != 'D3_4.7.0.190' or receipt.get('abi') != 'arm64-v8a':
        raise RuntimeError('The simulated-input helpers do not match this firmware.')
    required = {'native/controller_charge.h', 'native/controller_state.h', 'native/simulated_connection.cpp', 'native/simulated_payload.cpp',
                'build/simulated-connection', 'build/simulated-payload', 'build_simulated.py'}
    if set(receipt.get('sha256', {})) != required:
        raise RuntimeError('The simulated-input build receipt is incomplete.')
    for name, digest in receipt['sha256'].items():
        if hashlib.sha256((HERE / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError('Rebuild the simulated-input helpers: ' + name)


# Apps built for another runtime can read the controller pose with its forward
# axis pointing down. In DeoVR 15.4 the ray
# went straight down at pitch 0 and into the menu at pitch 70 to 110.
PITCH_OFFSETS = {'com.deovs': 80.0}


# Shown when a physical controller switched on during a session took control from the virtual ones.
CONTROL_LOST = ('A controller was switched on, so control from this PC is off. The picture stays. '
                'Switch the controller off (hold its Menu button for a few seconds), then press the "Motion controllers mode" '
                'or "Cursor mode" button to take control again.')
CHARGING_LOST = ('Controller charging interrupted control from this PC. The picture stays. '
                 'Press the "Motion controllers mode" or "Cursor mode" button to take control again.')
# Shown when fixing tracking (vr_tracking_enabled 0 -> 1) ended the virtual controllers: the headset drops every
# controller connection when tracking goes off (which could be read as "a controller was switched on").
TRACKING_RESET_LOST = ('Fixing tracking switched the virtual controllers off, so control from this PC is off. '
                       'The picture stays. Press the "Motion controllers mode" or "Cursor mode" button to take control again.')
# Shown when the headset went to sleep while resting (e.g. pause_on_take_off -> screenOffTimeout=60000 ->
# "Screen off timer expired" stops the controller service).
HEADSET_SLEEP_LOST = ('The headset went to sleep while resting, so control from this PC is off. '
                      'The picture stays. Put the headset on or wake it, then press the "Motion controllers mode" '
                      'or "Cursor mode" button to take control again.')
# How long after a tracking repair started an ended controller helper is put down to that repair (the helper ends
# a fraction of a second after it; a Home it restarts follows within 2 s).
TRACKING_RESET_WINDOW_SECONDS = 12.0
# After fixing tracking ended the virtual controllers the window brings the same mode back by itself, once
# per repair, and never again within this many seconds of the last reconnection (a channel that aborts again is a
# problem to show, not one to retry in a loop).
TRACKING_RECONNECT_QUIET_SECONDS = 90.0
# While that reconnection runs, the Home the repair restarts can end the new channel later than the 12 s above; it is
# still the repair's doing, not a controller switched on.
TRACKING_RECONNECT_WINDOW_SECONDS = 60.0
# The headset writes this line (logcat, level D) the moment tracking goes off, whoever switched it: the headset app's Fix
# tracking, the headset's own Settings. The headset app's Fix tracking ends the virtual controllers
# a fraction of a second after this line, which must not be read as "A controller was switched on".
TRACKING_OFF_LINE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s.*\bYVR3SettingsStrategy\s*:\s*tracking setting changed enable: 0\s*$', re.M)
SCREEN_OFF_EXPIRED_LINE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s.*\brruntimeservice\s*:\s*Screen off timer expired\b', re.M)


def _utc_seconds(text):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except (TypeError, ValueError):
        return None


def ended_by_tracking_repair(rows, repairs, window=TRACKING_RESET_WINDOW_SECONDS):
    """True when the helper's abort line came within `window` seconds after one of this session's tracking repairs."""
    aborted = [_utc_seconds(row.get('utc')) for row in rows or [] if row.get('line') == 'WRITER_OR_CONNECTION_CHANGED abort simulation']
    started = [_utc_seconds(item.get('utc')) for item in repairs or []]
    return any(a is not None and r is not None and -1.0 <= a - r <= window for a in aborted for r in started)


def tracking_switched_off_before(log, abort, window=TRACKING_RESET_WINDOW_SECONDS):
    """True when the headset's log (logcat -v epoch, the headset's clock) shows tracking switched off up to `window`
    seconds before the helper's abort, or up to 1 s after it (`abort` on the same clock): fixing tracking from inside the
    headset ends the virtual controllers just as the Manager's own repair does."""
    if abort is None:
        return False
    return any(-1.0 <= abort - float(m.group(1)) <= window for m in TRACKING_OFF_LINE.finditer(log or ''))


def screen_off_expired_before(log, abort, window=TRACKING_RESET_WINDOW_SECONDS):
    """True when the runtime's screen-off timer expired just before the helper aborted (headset went to sleep while
    resting, stopping controller IMU and clearing SPAIRING connected without any physical controller involved)."""
    if abort is None:
        return False
    return any(-1.0 <= abort - float(m.group(1)) <= window for m in SCREEN_OFF_EXPIRED_LINE.finditer(log or ''))


def power_dump_asleep(dump):
    match = re.search(r'(?m)^\s*mWakefulness=(\w+)\s*$', dump or '')
    return bool(match and match.group(1) != 'Awake')


def headset_asleep(shell):
    """True when Android's power service reports the headset is not Awake (Dozing / Asleep / Dreaming).
    Returns False when Awake or unreadable, so a failed read never excuses an unconfirmed hand restore."""
    try:
        dump = shell('dumpsys', 'power', check=False, timeout=6)
    except Exception:
        return False
    return power_dump_asleep(dump)


def aborted_at(rows):
    """The PC time of the helper's abort line, or None."""
    times = [_utc_seconds(row.get('utc')) for row in rows or [] if row.get('line') == 'WRITER_OR_CONNECTION_CHANGED abort simulation']
    times = [t for t in times if t is not None]
    return times[-1] if times else None


def disconnect_requested_at(rows):
    """The PC time of the helper's DISCONNECT_REQUEST line (our own controllers asked to leave), or None."""
    times = [_utc_seconds(row.get('utc')) for row in rows or [] if str(row.get('line', '')).startswith('DISCONNECT_REQUEST ')]
    times = [t for t in times if t is not None]
    return times[-1] if times else None


def headset_clock_offset(shell, clock=time.time):
    """Seconds to add to this PC's time to get the headset's wall clock (the clock of `logcat -v epoch`), or None.
    The PC and the headset clocks can be seconds apart, and the abort time (PC) is compared with the logcat stamps
    (headset). One read of the headset's clock, taken at the middle of the call."""
    try:
        before = clock()
        reply = shell('date', '+%s.%N', check=False, timeout=8)
        after = clock()
        return float(str(reply).strip().splitlines()[-1]) - (before + after) / 2
    except (ValueError, IndexError, RuntimeError, OSError, subprocess.SubprocessError):
        return None


def pairing_after(log, since, slack=2.0):
    """The SPAIRING lines (logcat -v epoch) written after `since` (a few seconds of clock difference allowed); all of
    them when `since` is unknown. A line from before the abort says nothing about what ended the helper."""
    if since is None:
        return log or ''
    kept = []
    for line in (log or '').splitlines():
        try:
            stamp = float(line.split()[0])
        except (IndexError, ValueError):
            continue
        if stamp >= since - slack:
            kept.append(line)
    return '\n'.join(kept)


def final_explained_by_physical(initial, final, log, driven=(False, True), after_disconnect=None):
    """True when every side connected in the helper's final reading but not in its first one is a physical
    controller the tracking service says is connected and on (newest SPAIRING line, written after the abort). A side
    this session drives itself (driven: left, right) is explained only by a line written after our own disconnection
    was requested (`after_disconnect`, on the logcat clock) saying that side is connected and on: before that line the
    connection may be ours, left behind. Without that time such a side is never explained. A second controller
    switched on in the same session leaves FINAL conn=1/0 against INITIAL conn=0/0: the
    person's controller, not ours left behind (also when this session drives both)."""
    first = re.fullmatch(r'INITIAL conn=([01])/([01])', initial or '')
    last = re.fullmatch(r'FINAL t=[0-9.]+ valid=1 conn=([01])/([01])', final or '')
    found = re.findall(r'SPAIRING connected \(([01]):([01])\)[^\n]*?en\(([01])\)', log or '')
    if not first or not last or not found or found[-1][2] != '1':
        return False
    extra = [i for i in range(2) if last.group(i + 1) == '1' and first.group(i + 1) == '0']
    if not extra or not all(found[-1][i] == '1' for i in extra):
        return False
    ours = [i for i in extra if driven[i]]
    if not ours:
        return True
    if after_disconnect is None:
        return False
    later = re.findall(r'SPAIRING connected \(([01]):([01])\)[^\n]*?en\(([01])\)', pairing_after(log, after_disconnect, slack=0.0))
    return bool(later) and later[-1][2] == '1' and all(later[-1][i] == '1' for i in ours)


def preflight_read_off(report):
    """True when the preflight probe read both controllers disconnected and the right one asleep."""
    probe = report.get('physical_preflight') or {}
    return bool(probe) and not probe.get('left_connected') and not probe.get('right_connected') and not probe.get('right_awake')


def connected_sides(probe):
    return [side for side in ('left', 'right') if probe.get(side + '_connected')]


def all_charging(probe):
    return all(probe.get(side + '_charging') is True for side in connected_sides(probe))


def preflight_settles_controllers(report):
    """True when that reading was taken with the headset awake, so no reconnection after a wake is pending."""
    return preflight_read_off(report) and report.get('preflight_headset_awake') is True


PAIR = re.compile(r'SPAIRING connected \(([01]):([01])\)(.*?) en\(([01])\)')
CHARGE = re.compile(r'DataSetModule: mcu log: \[log_level:\d+ msg:controller \(([01])\) battery level:\d+ is_charging:([01])\]')
MOTION = re.compile(r'\[Motion\] controller:[01] buttons:(\d+) touches:(\d+), index_trigger:(-?\d+\.\d+), pressed: (\d+), thumb_stick:\[(-?\d+\.\d+):(-?\d+\.\d+)\]')


def controller_state(log, *, interruption=False):
    """Return connected and charging sides. SPAIRING can precede the actual charge by 23-32 ms.
    Only the MCU reports later changes, including removal without a disconnect.
    In the abort window the simulator's own ring/ring disconnect must not erase the radio event."""
    connected, charging = set(), set()
    for line in (log or '').splitlines():
        pair = PAIR.search(line)
        if pair:
            if interruption and pair[4] == '0' and 'left(ring) right(ring)' in line:
                continue
            connected = {i for i in range(2) if pair[4] == '1' and pair[i+1] == '1'}
            flags = re.search(r'cha\(([01]):([01])\)', pair[3])
            charging = {i for i in connected if flags and flags[i+1] == '1'}
        elif update := CHARGE.search(line):
            side = int(update[1])
            if update[2] == '1':
                charging.add(side)
            else:
                charging.discard(side)
                if interruption:
                    connected.add(side)
    return connected, charging


def physical_connected(log):
    """A connected side without positive evidence of charging still belongs to the person."""
    connected, charging = controller_state(log)
    return bool(connected - charging)


def dock_interruption(log, abort):
    """Require a fresh physical connection, all its sides charging, and no active input."""
    connected, charging = controller_state(log, interruption=True)
    if not connected or connected - charging or any(any(map(float, row)) for row in MOTION.findall(log)):
        return None
    # Cleanup can read the same abort several times, even after the second side docked.
    # Require charge near the abort itself as well as no pickup since. pairing_after validated the stamps.
    near = [line for line in log.splitlines() if abs(float(line.split()[0]) - abort) <= 2]
    then, on_dock = controller_state('\n'.join(near), interruption=True)
    if not then or then - on_dock:
        return None
    for line in reversed(near):
        pair = PAIR.search(line)
        if pair and pair[4] == '1' and '1' in pair.group(1, 2):
            return float(line.split()[0])
    return None


class SimulatedSession(DeovrSession):
    AWAKE_WAIT_SECONDS = 90
    ACTIVE_POSE_COMMITS = 4
    EARLY_WORK = True               # prepare the Home and push the helpers while waiting for the person
    EARLY_FRESH_SECONDS = 30        # a Home prepared longer ago than this is prepared again before the connection
    SWITCH_OFF_WAIT_SECONDS = 120   # time given to switch the physical controllers off
    # The tracking service writes the controllers' state when the headset wakes; a controller that was on reconnects
    # a moment after. No line means nothing changed since the preflight read them off (5 s: waiting longer only
    # delays every start from a sleeping headset). A later reconnect is still caught by the second look and
    # by the helper, which refuses a physical controller that writes poses.
    FRESH_STATE_SECONDS = 5
    SWITCH_OFF_POLL_SECONDS = 1     # how often the log is read while waiting for the controllers to go off (a shorter
                                    # interval ends the wait sooner once they are off)
    MIN_INPUT_HOLD_SECONDS = .18    # short button/trigger taps (<180 ms) drop between frames in ~23-30 fps Unity/YVR apps
    STILL_ON_TEXT = ('Your controllers are still on. Switch them off (hold the Menu button on each for a few seconds), '
                     'then start again.')
    SWITCH_OFF_TEXT = ('Switch your controllers off: hold the Menu button on each for a few seconds. '
                       'The virtual controllers start as soon as they are off.')
    experimental_label = 'Virtual right controller'
    default_right_z = -.4

    def __init__(self, app='observe', status=None, *, package, launch_activity=None, both=False, **kwargs):
        if app != 'observe':
            raise ValueError('An explicit native foreground app is required.')
        LiveSession.__init__(self, app, status, package=package, **kwargs)
        if launch_activity is not None and not re.fullmatch(r'[A-Za-z0-9_.$]+', launch_activity):
            raise ValueError('Invalid app activity.')
        self.launch_activity = launch_activity
        self.both = bool(both)
        self.experimental_label = 'Virtual controllers' if self.both else SimulatedSession.experimental_label
        self.native_remote = '/data/local/tmp/pfdm-simulated-payload-' + self.id
        self.connection_remote = '/data/local/tmp/pfdm-simulated-connection-' + self.id
        self.probe_remote = '/data/local/tmp/pfdm-simulated-probe-' + self.id
        self.connection_stop = '/data/local/tmp/pfdm-simulated-stop-' + self.id
        self.native_written = False
        self._early = None
        self._staged_widget = None
        self.connection = None
        self.connection_rows = []
        self.connection_done = threading.Event()
        self.connection_end = threading.Event()
        self.connection_write_lock = threading.Lock()
        self.last_right_down = False
        self.right_down_at = 0
        self.paused_for_foreground = False
        # Control on/off in one session (start_view, enable_input, disable_input).
        self.input_enabled = False
        self.input_switching = False
        self.input_used = False
        self.view_tracking = '1'
        self.view_watch = None
        self.switch_lock = threading.Lock()
        self.last_hands = (replace(self.last_hands[0], z=-.4), replace(self.last_hands[1], z=-.4))
        self.report['input_method'] = 'service-connected-counter-free-right-controller'
        self.report['app'] = package

    def _probe(self):
        lines = self.shell(self.probe_remote, '--probe', '--serial', self.serial).splitlines()
        values = [json.loads(line[6:]) for line in lines if line.startswith('PROBE ')]
        if len(values) != 1:
            raise RuntimeError('The physical-controller state could not be read.')
        return values[0]

    def _tracking_startup_check(self):
        if self.closed or self.follow_stop.is_set():
            raise InterruptedError('Home tracking preparation was cancelled.')
        cancel = getattr(threading.current_thread(), 'early_cancel', None)
        if cancel is not None and cancel.is_set():
            raise InterruptedError('Home tracking preparation was cancelled.')
        if self.owner is None or self.owner.poll() is not None:
            raise RuntimeError('The headset owner stopped during Home preparation.')
        if self.connection is not None or self.producer is not None:
            raise RuntimeError('Home tracking preparation belongs before input connection.')

    def _tracking_startup_pause(self, seconds):
        self._tracking_startup_check()
        if self.follow_stop.wait(seconds):
            raise InterruptedError('Home tracking preparation was cancelled.')
        self._tracking_startup_check()

    def _prep_status(self, text):
        # While the person is asked to switch the controllers off, the preparation running beside that request must not
        # replace the request on the window: its lines wait and the last one shows once the wait is over.
        early = self._early
        if early is not None and threading.current_thread() is early.thread:
            early.notes.append(text)
            return
        self.status(text)

    def _begin_early_work(self):
        """Start the preparation beside a wait for the person. Idempotent; needs the owner of this session up."""
        if not self.EARLY_WORK or self._early is not None or self.closed or self.input_enabled:
            return
        if self.owner is None or self.owner.poll() is not None or self.connection is not None or self.producer is not None:
            return
        early = EarlyWork()
        self._early = early
        def work():
            threading.current_thread().early_cancel = early.cancel
            try:
                self._early_work(early)
            except InterruptedError:
                pass
            except Exception as exc:
                early.error = exc
            finally:
                early.finished_at = time.monotonic()
        early.thread = threading.Thread(target=work, daemon=True)
        early.thread.start()

    def _early_work(self, early):
        for key, source, remote in (('controller', 'build/controller', REMOTE),
                                    ('connection', 'build/simulated-connection', self.connection_remote),
                                    ('payload', 'build/simulated-payload', self.native_remote)):
            self._tracking_startup_check()
            self.adb_run('push', HERE / source, remote)
            early.pushed[key] = remote
            self.shell('chmod', '700', remote)
        if self.package == HOME and self.home_widget is None:
            # The widget archive and its install request: the Home waits 10 s after the request before it restarts, and
            # those seconds are spent here instead of after the wait. A failure here is not the start's failure: the
            # widget is made again when the Home is first used, and says its own reason then.
            self._tracking_startup_check()
            widget = HomeWidget(self)
            early.widget = widget
            try:
                widget.stage_install(check=True)
            except InterruptedError:
                raise
            except Exception as exc:
                early.widget_error = str(exc)
        if self.view_tracking == '1':
            self._tracking_startup_check()
            early.home_pid = self._prepare_home_tracking()
            early.home_ready = True

    def _collect_early_work(self):
        """Join the preparation that ran beside the wait for the person; None when none ran."""
        early, self._early = self._early, None
        if early is None:
            return None
        early.thread.join()
        self.report['early_work'] = {
            'seconds_before_taken': round(time.monotonic() - early.started_at, 1), 'pushed': sorted(early.pushed),
            'home_prepared': early.home_ready, 'widget_staged': bool(early.widget is not None and early.widget.staged),
            'widget_error': early.widget_error, 'error': None if early.error is None else str(early.error)}
        return early

    def _cancel_early_work(self):
        early, self._early = self._early, None
        if early is None:
            return
        early.cancel.set()
        early.thread.join(timeout=20)
        if early.pushed:
            try:
                self.shell('rm', '-f', *early.pushed.values(), check=False)
            except Exception:
                pass
        self._drop_widget(early.widget)

    def _start_push_beside(self):
        """Control switched on in a running session: the helpers go to the headset while the session reads what is in
        front (pushing them one after the other later would add about 1 s to every switch-on)."""
        done = {}
        def push():
            for key, source, remote in (('controller', 'build/controller', REMOTE),
                                        ('connection', 'build/simulated-connection', self.connection_remote),
                                        ('payload', 'build/simulated-payload', self.native_remote)):
                try:
                    self.adb_run('push', HERE / source, remote)
                    self.shell('chmod', '700', remote)
                except Exception as exc:
                    # What did not go is pushed again by _start_input, as before.
                    self.report['push_beside_error'] = str(exc)
                    return
                done[key] = remote
        self._pushed_beside = done
        self._push_beside = threading.Thread(target=push, daemon=True)
        self._push_beside.start()

    def _stage_widget_beside(self):
        """Control switched on in a running session: the Home widget's archive and install request are made while the
        helpers start (making it after they are up would add about 3 s to every switch-on). stage_install
        needs no controller and does not touch the Home; _home and the stop wait for this thread before they use it."""
        def stage():
            widget = HomeWidget(self)
            try:
                widget.stage_install(check=True)
            except Exception as exc:
                # Not the switch-on's failure: the widget is made again when the Home is first used.
                self.report['widget_beside_error'] = str(exc)
                self._drop_widget(widget)
                return
            self._staged_widget = widget
        self._widget_beside = threading.Thread(target=stage, daemon=True)
        self._widget_beside.start()

    def _drop_widget(self, widget):
        if widget is None:
            return
        try:
            widget.close()
        except Exception as exc:
            self.report.setdefault('early_work_cleanup_errors', []).append(str(exc))
        try:
            widget.folder.rename(widget.folder.with_name('home-widget-unused-' + str(int(time.time()))))
        except OSError:
            pass

    def _prepare_home_tracking(self):
        if self.package == HOME:self._prep_status('Preparing tracking…')
        if self.package != HOME:
            self.report['home_tracking_preparation'] = {
                'attempted': False, 'reason': 'Existing immersive app retained; no Home resume or tracking transition.'}
            return None
        reused = self._home_still_prepared() if getattr(self, 'input_switching', False) else None
        if reused:
            # Switching control back on in the same session, with the owner up, the same Home process
            # and 6DoF confirmed for it earlier: the Home resume, its pause and the tracking check are not repeated
            # (which would take 10-12 s of each "Preparing controls").
            self.report.setdefault('home_tracking_reused', []).append({'utc': utc(), 'home_pid': reused})
            return reused
        try:
            return self._prepare_current_home()
        except HomeProcessChanged as error:
            self.report['home_tracking_retry'] = str(error)
            return self._prepare_current_home()

    def _home_still_prepared(self):
        """The Home pid when this session already prepared that same Home process in 6DoF and nothing changed since:
        the owner alive, tracking still on, the same process. None otherwise (then it is prepared as usual)."""
        record = self.report.get('home_tracking_preparation') or {}
        if not record.get('six_dof_confirmed') or self.owner is None or self.owner.poll() is not None:
            return None
        if getattr(self, 'view_tracking', '1') not in (None, '1'):
            return None
        if (self.shell('settings', 'get', 'system', 'vr_tracking_enabled', check=False) or '').strip() != '1':
            return None
        pid = (self.shell('pidof', HOME, check=False) or '').strip()
        return pid if pid and pid == str(record.get('home_pid')) else None

    def _prepare_current_home(self):
        self._tracking_startup_check()
        self.identity()
        looks = []
        def current_home():
            self._tracking_startup_check()
            pid=self.shell('pidof', HOME, check=False)
            looks.append(pid)
            return pid if re.fullmatch(r'[1-9][0-9]*',pid) else None
        before=self._wait(current_home,15,'Home is still starting. Return to Home and try again.')
        # A Home that had no process at the first look is starting cold: its layer is not
        # ready for several seconds (about 20 s in Default).
        cold = len(looks) > 1
        record = {'attempted': True, 'owner_pid': self.owner.pid, 'home_pid': before, 'cold_home': cold}
        # Resuming a warm Home hides the focused Android app (e.g. VLC).
        # A cold Home still needs its full settling pause before any runtime read.
        preserved = getattr(self, 'reconnect_window', None)
        if (not preserved and not cold and getattr(self, 'view_tracking', None) == '1'
                and 'home_tracking_preparation' not in self.report and 'ready' not in self.report):
            # Before the owner wakes the headset even an open app can report display 0.
            visible = visible_package(*self._activities_and_windows(), HOME)
            if visible != HOME:
                preserved = visible
        self.report['home_tracking_preparation'] = record
        if preserved:
            record['preserved_window'] = preserved
        else:
            reply = self.shell('am', 'start', '-n', HOME + '/com.yvr.launchersdk.UnityPlayerActivity')
            record['resume_reply'] = reply
            if 'Error:' in reply or 'Exception' in reply:
                raise RuntimeError('The Home resume request was rejected: ' + reply)
            # A cold Home (no process at the first look) is not ready for several seconds and a runtime dump that lands
            # on its start has brought the VR runtime down: it waits 8 s. A warm Home is already presenting
            # frames; bringing it forward is not a start, and ensure_6dof below waits and reads again by itself.
            if cold:
                self._tracking_startup_pause(8)
        if current_home() != before:
            raise HomeProcessChanged('The Home process changed during preparation.')

        class BeforeConnection:
            def shell(_proxy, *args, **kwargs):
                self._tracking_startup_check()
                return self.shell(*args, **kwargs)

        import session_options
        repair_lost = session_options.load().get('recover_lost_tracking', True)
        try:
            effective = ensure_6dof(BeforeConnection(), self.report, 'Home before simulated connection',
                                   sleep=self._tracking_startup_pause, repair_lost=repair_lost)
        except TrackingUnavailable as error:
            # Tracking quality must not remove the existing Home hand/cursor
            # entry. Only this measured inability to reach 6DoF is non-fatal.
            effective = error.record
        self._tracking_startup_check()
        self.identity()
        if current_home() != before:
            raise HomeProcessChanged('The Home process changed during preparation.')
        record.update(effective_mode=effective['mode'], tracking_loss=effective['loss'],
                      presented=effective['presented'], toggled=effective.get('toggled', False),
                      loss_not_confirmed=bool(effective.get('loss_not_confirmed')), loss_first_seen=effective.get('loss_first_seen'))
        record['six_dof_confirmed'] = (effective['mode'] == '6dof' and effective['loss'] == 'no'
                                      and effective['presented'] == HOME)
        if effective['loss'] == 'yes':  # SimulatedSession is a LiveSession: _set_tracking_lost always exists
            reason, since = startup_loss(record)
            self._set_tracking_lost(True, reason, notify=False, **({} if since is None else {'since': since}))
        if effective['mode'] == '6dof' and effective['loss'] == 'yes':
            # After a start in a dark room the headset can keep reporting a loss.
            record['warning'] = lost_tracking_warning(repair_lost, effective.get('toggled'))
            self._prep_status(record['warning'])
        elif effective.get('reach_6dof') == 'switched off' and effective['mode'] != '6dof':
            record['warning'] = TRACKING_3DOF   # the fix that brings 6DoF is switched off
            self._prep_status(record['warning'])
        elif not record['six_dof_confirmed']:
            record['warning'] = ('Home effective tracking: ' + str(effective['mode']) +
                                 '; loss: ' + str(effective['loss']) +
                                 '. Motion controllers and Cursor remain available; immersive framing may drift.')
            self._prep_status(record['warning'])
        return before

    def start(self):
        # Control from the start: the order of the steps is unchanged.
        info = self._start_entry()
        self.status('Checking the controllers…')
        self._physical_preflight()
        self.status('Waking the headset…')
        self._start_owner('1')
        try:
            self._wait_physical_off()
        except BaseException:
            self._cancel_early_work()
            raise
        self.status('Connecting the virtual controllers…')
        self._start_input(info['running'])
        return self

    def start_view(self, tracking):
        """Picture only: reservation and owner with the section 1 tracking; no input route.

        No physical-controller probe, no simulated connection, no payload
        publisher, no hand-tracking change and no Home widget. enable_input()
        adds them later in this same session; the caller's video keeps running.
        """
        if tracking not in ('0', '1'):
            raise ValueError('Tracking must be 0 (3DoF) or 1 (6DoF).')
        self.view_tracking = tracking
        self._start_entry(view=True)
        self.status('Waking the headset…')
        self._start_owner(tracking)
        if tracking == '1' and self.package == HOME:
            # The owner's preference readback is not the Home's effective
            # runtime mode. Reuse the existing observation and 0->1 preparation
            # before authorizing video; a tracking-quality warning keeps it open.
            self._prepare_home_tracking()
        # Video requires the owned session to be ready, independently of input.
        # The owner has confirmed its lease above; no controller is ready yet.
        self.report.update(ready=utc(), view_only_start=utc(), view_tracking=tracking)
        self._save()
        self._ensure_view_watch()
        return self

    def _start_entry(self, view=False):
        verify_build()
        verify_helpers()
        info = self.inspect()
        if not info['running'].isdecimal() and not self.launch_activity:
            raise RuntimeError('Open the native app in the headset before starting Mouse.')
        if info['running'] and self.launch_activity:
            raise RuntimeError('The requested app is already running; it was retained.')
        self.debug_baseline = {key:self.shell('settings', 'get', 'global', key)
                               for key in ('debug_app', 'wait_for_debugger')}
        if self.debug_baseline['debug_app'] not in ('null', ''):
            raise RuntimeError('Another Android debug session is configured; it was retained.')
        change = ('Picture only, tracking as chosen; control can switch on later in this session: one service-connected right controller, restored before hands.'
                  if view else 'One service-connected right controller; no physical writers; retain app and restore connection before hands.')
        write_reservation(self.reservation, {'sessao':self.id, 'projeto':'PDFM_MANAGER', 'inicio_utc':utc(), 'o_que_vai_mudar':change})
        self.reserved = True
        try:
            self._auto_recover_other_boot()
            self.hands = self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled')
            if self.hands not in ('0', '1'):
                raise RuntimeError('The hand-tracking preference could not be read.')
        except Exception:
            self._release_own_reservation()
            raise
        import extreme_state
        self.hands = extreme_state.hands_for_session(self.hands)   # extreme saving's file open: its saved hands, not our 0
        self.output.mkdir(parents=True, exist_ok=False)
        self._record_entry_readback()
        self.report['entry_input_device'] = input_device(self.shell('service', 'call', 'android.yvr.trackingservice', '19'))
        self.report['baseline'] = {**info, 'hands':self.hands}
        self.report['hands_changed'] = False
        self.name_agent_session()
        from box_discovery import start_if_requested
        self.box_holder = start_if_requested(self)
        return info

    def _physical_preflight(self):
        # Whether the headset was awake for this reading: asleep, its controllers are not connected even when they
        # are on, and they reconnect a moment after it wakes, so then the reading proves nothing.
        try:
            power = self.shell('dumpsys', 'power', check=False, timeout=8) or ''
            self.report['preflight_headset_awake'] = 'mWakefulness=Awake' in power
        except Exception:
            self.report['preflight_headset_awake'] = False
        self.adb_run('push', HERE / 'build/deovr-physical', self.probe_remote)
        self.shell('chmod', '700', self.probe_remote)
        try:
            probe = self._probe()
        except subprocess.TimeoutExpired as error:
            self.report['controller_check_error'] = str(error)
            raise RuntimeError('The headset did not answer the controller check in time. Restart the headset, then try again.') from error
        self.report['physical_preflight'] = probe
        # A resting charging controller emits 0 poses in 250 ms (or at most an occasional 1-2),
        # whereas a controller replugged while still awake streams ~350 Hz (about 84 commits in
        # 250 ms, fighting simulated-payload and making SpatialHome vibrate nonstop). Wait for any active physical pose stream to go to sleep, even while charging.
        deadline = time.monotonic() + self.AWAKE_WAIT_SECONDS
        def right_in_use():
            if probe.get('right_connected') and probe.get('right_awake'):
                if probe.get('right_charging') is not True:
                    return True
                if int(probe.get('pose_commits') or 0) >= self.ACTIVE_POSE_COMMITS:
                    return True
            if probe.get('left_connected') and int(probe.get('left_pose_commits') or 0) >= self.ACTIVE_POSE_COMMITS:
                return True
            return False
        while right_in_use() and time.monotonic() < deadline:
            self.status('Waiting for the controllers to go to sleep. Put them down…')
            self._begin_early_work()
            if self.follow_stop.wait(3):
                raise InterruptedError('Startup was cancelled.')
            try:
                probe = self._probe()
            except subprocess.TimeoutExpired as error:
                self.report['controller_check_error'] = str(error)
                raise RuntimeError('The headset did not answer the controller check in time. Restart the headset, then try again.') from error
            self.report.setdefault('physical_wait', []).append({'utc': utc(), 'right_awake': probe['right_awake']})
        self.report['physical_preflight'] = probe
        if right_in_use():
            raise PhysicalControllersPresent('A physical controller is still awake, so the virtual ones were not started. Put it down until it goes to sleep, then start again.')

    def _wait_physical_off(self):
        """Ask only for controllers off the charger. Prefer the awake probe and fresh radio data.
        A controller can keep blinking on the dock; the identification warning is independent."""
        probe = self.report.get('physical_preflight') or {}
        if self.report.get('preflight_headset_awake') and connected_sides(probe) and all_charging(probe):
            self.report['physical_switched_on'] = False
            self.report['charging_from_preflight'] = True
            return
        if preflight_settles_controllers(self.report):
            # The preflight read both controllers off with the headset awake; the wait for a fresh pairing line
            # (10 s) and the whole-log read after it would only repeat that (about 15 s of "Preparing controls").
            self.report['physical_switched_on'] = False
            self.report['physical_off_from_preflight'] = True
            return
        # The wait that follows (the headset's fresh pairing line, then the person) is time for the Home preparation.
        self._begin_early_work()
        try:
            since = float(self.shell('date', '+%s', check=False, timeout=4).strip()) - 2
        except (ValueError, Exception):
            return
        def fresh():
            # Only the lines since the wake (-T): the whole buffer can take over 8 s while the video starts.
            # A slow or failed read is skipped; it never ends the session.
            try:
                log = self.shell('logcat', '-d', '-v', 'epoch', '-T', f'{since:.3f}', '-s', 'DataSetModule:I',
                                 check=False, timeout=15)
            except Exception:
                return None
            return '\n'.join(line for line in log.splitlines() if ('SPAIRING connected' in line or CHARGE.search(line))
                             and line.split()[0].replace('.', '', 1).isdecimal() and float(line.split()[0]) >= since)
        def pause(seconds):
            # Stop session or closing the window ends the wait within a second, not at the end of the two minutes.
            def cancelled():
                stop = getattr(self, 'follow_stop', None)
                return bool(getattr(self, 'closed', False)) or (stop is not None and stop.is_set())
            for _ in range(seconds):
                if cancelled():
                    raise InterruptedError('The start was cancelled.')
                time.sleep(1)
            if cancelled():
                raise InterruptedError('The start was cancelled.')
        current = fresh()
        settle = time.monotonic() + self.FRESH_STATE_SECONDS
        while 'SPAIRING connected' not in (current or '') and time.monotonic() < settle:
            pause(1)
            current = fresh()
        if 'SPAIRING connected' not in (current or '') and preflight_read_off(self.report):
            # No line since the wake and the preflight read them off: that is the newest older state; the whole log
            # (several seconds over Wi-Fi) would say the same. The second look below still catches a reconnect.
            current = ''
            self.report['physical_off_from_preflight_after_wake'] = True
        elif 'SPAIRING connected' not in (current or ''):
            # No line since the wake: the state has not changed, so the newest older line still holds.
            try:
                current = self.shell('logcat', '-d', '-s', 'DataSetModule:I', check=False, timeout=15)
            except Exception:
                return
        # A first battery packet can still say 0 just before the MCU reports charging.
        if not physical_connected(current) or CHARGE.search(current):
            # A controller that was already on reconnects a moment after the headset wakes: the service first writes
            # "connected (0:0)" and the controller's own line 0.1 s later (taking the first line as the answer
            # made the start fail on the controller). Read once more before believing it.
            pause(2)
            again = fresh()
            if again:
                current += '\n' + again
        on = physical_connected(current)
        self.report['physical_switched_on'] = on
        if not on:
            return
        self.report['asked_to_switch_off'] = utc()
        self.status(self.SWITCH_OFF_TEXT)
        deadline = time.monotonic() + self.SWITCH_OFF_WAIT_SECONDS
        while time.monotonic() < deadline:
            pause(getattr(self, 'SWITCH_OFF_POLL_SECONDS', 1))
            update = fresh()
            if not update:
                continue
            current = update if 'SPAIRING connected' in update else current + '\n' + update
            if not physical_connected(current):
                self.report['switched_off'] = utc()
                self.status('Controllers off.')
                return
        # Starting anyway fails (the physical right can come back seconds after the virtual one and the
        # virtual controllers never connect), so the attempt ends here, before anything is connected.
        self.report['switched_off'] = None
        raise RuntimeError(self.STILL_ON_TEXT)

    def _start_owner(self, tracking):
        # Stop can arrive while the entry or controller checks are still running.
        if self.follow_stop.is_set():
            raise InterruptedError('Startup was cancelled.')
        self.logs = [(self.output / name).open('w', encoding='utf-8') for name in ('owner.log', 'owner.err')]
        import transport
        self.owner = subprocess.Popen([sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'),
                                      '--execute', '--tracking', tracking, '--seconds', str(self.seconds), '--parent-pid', str(os.getpid()),
                                      '--output', str(self.output / 'owner')],
                                     stdout=self.logs[0], stderr=self.logs[1], env=transport.owner_env(self), creationflags=NO_WINDOW)
        ready = self._wait(lambda:self._json(self.output / 'owner/ready.json'), 20, 'The headset owner did not become ready.')
        self.report['owner_baseline'] = ready['baseline']
        (self.output / 'owner/dump.pause').write_text('Native app control lifetime', encoding='ascii')
        self._wait(lambda:(self.output / 'owner/dump.pause.ack').exists(), 12, 'The runtime-dump pause was not confirmed.')

    def _activities_and_windows(self, timeout=8):
        """Read `dumpsys activity activities` and `dumpsys window` together (each is a large Wi-Fi round trip)."""
        if not isinstance(threading.Thread, type):
            return self.shell('dumpsys', 'activity', 'activities', timeout=timeout), self.shell('dumpsys', 'window', timeout=timeout)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            reading = pool.submit(self.shell, 'dumpsys', 'activity', 'activities', timeout=timeout)
            windows = self.shell('dumpsys', 'window', timeout=timeout)
            return reading.result(), windows

    def _focus_cycle(self, component):
        """Home forward, then the app, and read what is in front. -W returns once each activity is shown (it replaced a
        fixed second after each start), but both starts run with check=False: a start that failed would leave Home in
        front and the input would be switched on all the same. The app has to be the
        one presented; one more asking, then the start stops before any input is published."""
        import steamlink_guard
        import workarounds
        # Starting Home then VRLink sends a live stream through IDLE and READY
        # in the same millisecond. In wait mode keep it in front and verify it.
        # FW191: starting Virtual Desktop again while it is in front leaves it in
        # STATE_VR_GAME_PREPARE. A short Home then kills it without asking.
        if self.package == 'VirtualDesktop.Android' or (
                component == steamlink_guard.VRLINK and workarounds.pause_choice() == 'wait'):
            front = live_foreground(*self._activities_and_windows(timeout=8))
            if front == self.package:
                return False
            # Not in front, so its stream is already paused: bring it forward as before.
        self.shell('am', 'start', '-W', '-n', HOME + '/com.yvr.launchersdk.UnityPlayerActivity', check=False, timeout=8)
        for attempt in range(2):
            self.shell('am', 'start', '-W', '-n', shlex.quote(component), check=False, timeout=8)
            front = live_foreground(*self._activities_and_windows(timeout=8))
            if front == 'com.yvr.main':
                front = HOME       # the Home's launcher activity is the Home (as in the rest of this module)
            if front == self.package:
                if attempt:
                    self.report['focus_cycle_asked_again'] = True
                return True
        self.report['focus_cycle_front'] = front
        raise RuntimeError('The app did not come to the front, so control from this PC was not started. Open it in the headset and try again.')

    def _start_input(self, running):
        early = self._collect_early_work()
        pushed = {}
        beside, self._push_beside = getattr(self, '_push_beside', None), None
        if beside is not None:
            beside.join(timeout=60)
            if early is None:
                pushed = dict(self._pushed_beside)
        if early is not None:
            if early.error is not None:
                self._drop_widget(early.widget)
                raise early.error
            pushed = early.pushed
            if early.widget is not None:
                if early.widget.staged:
                    self._staged_widget = early.widget
                else:
                    self._drop_widget(early.widget)
        if early is not None and early.home_ready and time.monotonic() - early.finished_at <= self.EARLY_FRESH_SECONDS:
            home_pid = early.home_pid
            if early.notes and early.notes[-1] != 'Preparing tracking…':
                self.status(early.notes[-1])
        else:
            home_pid = self._prepare_home_tracking()
        if 'controller' not in pushed:
            self.adb_run('push', HERE / 'build/controller', REMOTE)
        self.remote_written = True
        if 'controller' not in pushed:
            self.shell('chmod', '700', REMOTE)
        if self.launch_activity:
            self.launched = True
            self.report['opened_by_session'] = True
            self._save()
            self.shell('am', 'start', '-n', shlex.quote(self.package + '/' + self.launch_activity))
            self.pid = self._wait(lambda:self.shell('pidof', self.package, check=False), 15, 'The app did not start.')
        else:
            self.pid = home_pid or running
        self.report['adopted_pid'] = self.pid
        component = resume_component(self.shell('dumpsys', 'activity', 'activities'), self.package)
        self.report['hands_changed'] = True
        self.report.pop('hands_restored', None)
        self.report.pop('hand_preference_restored', None)
        self._save()
        self.shell(REMOTE, '--hands', '0')
        self.shell('settings', 'put', 'system', 'xr_tracking_hand_enabled', '0')
        seconds = str(self.seconds or 0)     # 0: until the session ends; both helpers end by themselves when this PC goes quiet
        if 'connection' not in pushed:
            self.adb_run('push', HERE / 'build/simulated-connection', self.connection_remote)
            self.shell('chmod', '700', self.connection_remote)
        self.connection = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T',
                                            self.connection_remote, self.connection_stop, seconds, self.serial, self.hands, *(['both'] if self.both else [])],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        def connection_reader():
            try:
                for line in self.connection.stdout:
                    self.connection_rows.append({'utc':utc(), 'line':line.rstrip()})
            finally:
                self.connection_done.set()
        threading.Thread(target=connection_reader, daemon=True).start()
        def keep_connection():
            while not self.connection_end.is_set():
                try:
                    with self.connection_write_lock:
                        self.connection.stdin.write('KEEPALIVE\n')
                        self.connection.stdin.flush()
                except (OSError, ValueError):
                    return
                self.connection_end.wait(1)
        threading.Thread(target=keep_connection, daemon=True).start()
        def connected():
            if self.connection.poll() is not None:
                lines = [row['line'] for row in self.connection_rows]
                if (any(line.startswith('REJECTED_AFTER_CONNECT') for line in lines)
                        or any(re.fullmatch(r'INITIAL conn=(1/[01]|0/1)', line) for line in lines)):
                    # The helper found a physical controller connected and connected nothing: say that, not a riddle.
                    self.report['connection_refused_physical_controller'] = True
                    raise RuntimeError(self.STILL_ON_TEXT)
                raise RuntimeError(helper_reason(self.connection_rows, 'The virtual controllers could not connect'))
            return any(row['line'].startswith('READY_SIMULATED ') for row in self.connection_rows)
        self._wait(connected, 15, 'The service connection did not become ready.', interval=.05)
        self.report['connected_input_device'] = input_device(self.shell('service', 'call', 'android.yvr.trackingservice', '19'))
        # A secondary Android window already routes input through Home. Bringing
        # the Home activity forward here would hide that window on reconnect.
        activities, windows = self._activities_and_windows()
        visible = visible_package(activities, windows, self.package)
        if getattr(self, 'reconnect_window', None) and visible != self.reconnect_window:
            raise RuntimeError('The focused Android window changed while control was reconnecting.')
        if self.package == HOME and visible != HOME:
            self.report['preserved_window'] = visible
            cycled = False
        else:
            cycled = self._focus_cycle(component)
        if self.shell('pidof', self.package, check=False) != self.pid:
            raise RuntimeError('The app process changed during the focus cycle; no input was published.')
        self.report['focus_cycle'] = {'component':component, 'same_pid':True, 'cycled':cycled}
        if 'payload' not in pushed:
            self.adb_run('push', HERE / 'build/simulated-payload', self.native_remote)
        self.native_written = True
        if 'payload' not in pushed:
            self.shell('chmod', '700', self.native_remote)
        self.producer = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T',
                                          self.native_remote, seconds, self.serial, self.connection_stop],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        def producer_reader():
            try:
                for line in self.producer.stdout:
                    line = line.rstrip()
                    self.rows.append({'utc':utc(), 'line':line})
                    if line.startswith(('COMMAND ', 'INVALID', 'LIVE right=1 ', 'REFUSED')):
                        self.messages.put(line)
            finally:
                self.reader_done.set()
        threading.Thread(target=producer_reader, daemon=True).start()
        # Start the left publisher concurrently with the right one (independent sides in simulated_payload.cpp,
        # saving ~0.5 s of serial startup wait).
        if self.both:
            self._launch_left_producer(seconds)
        self._wait(lambda:any(row['line'].startswith('LIVE right=1 ') for row in self.rows), 12, 'The payload publisher did not become ready.', interval=.05)
        if self.both:
            self._wait_left_producer()
        self.active_package = self.observed_package = self.package
        self.input_ready = True
        self.video_display = 0
        self.report.update(ready=utc(), live_session=True, native_seconds=int(seconds), normal_publisher_unchanged=True)
        self.input_enabled = True
        self._save()
        self.follower = threading.Thread(target=self._follow, daemon=True)
        self.follower.start()
        self._start_message_watch()

    # The left hand is the same payload publisher started for side 0. It reads the
    # same two-hand lines and restores its own side when it stops.
    def _launch_left_producer(self, seconds):
        self.left_rows = []
        self.left_done = threading.Event()
        self.left_producer = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T',
                                               self.native_remote, seconds, self.serial, self.connection_stop, '0'],
                                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                              text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        rows, done, process = self.left_rows, self.left_done, self.left_producer
        def left_reader():
            try:
                for line in process.stdout:
                    rows.append({'utc':utc(), 'line':line.rstrip()})
                    if len(rows) > 400:
                        # Keep the start-up receipts and the newest lines.
                        del rows[40:len(rows) - 200]
            finally:
                done.set()
        threading.Thread(target=left_reader, daemon=True).start()

    def _wait_left_producer(self):
        rows, process = self.left_rows, self.left_producer
        def live():
            if process.poll() is not None:
                raise RuntimeError('The left controller publisher ended: ' + repr([r['line'] for r in rows[-4:]]))
            return any(row['line'].startswith('LIVE right=0 side=0 ') for row in rows)
        self._wait(live, 12, 'The left controller publisher did not become ready.', interval=.05)
        self.report['left_publisher'] = 'live'

    def _start_left_producer(self, seconds):
        self._launch_left_producer(seconds)
        self._wait_left_producer()

    def _stop_left_producer(self):
        process, rows = self.left_producer, self.left_rows
        if process.poll() is None:
            try:
                process.stdin.write('stop\n')
                process.stdin.flush()
                process.stdin.close()
            except (BrokenPipeError, OSError) as exc:
                self.report['left_stop_transport_error'] = str(exc)
        process.wait(timeout=15)
        self.left_done.wait(timeout=2)
        self.report['left_producer'] = list(rows)
        self.report['left_producer_restored'] = any(r['line'] == 'RESTORED' for r in rows)
        if not self.report['left_producer_restored']:
            from session import left_to_physical_controller
            if left_to_physical_controller(self.report, [r['line'] for r in rows]):
                self.report['left_side_left_to_physical_controller'] = True
                return
            raise RuntimeError('The left controller restoration was not confirmed.')

    def _stop_producer(self):
        # Both the full close and switching control off come through here.
        left_error = None
        if getattr(self, 'left_producer', None) is not None:
            try:
                self._stop_left_producer()
            except Exception as exc:
                left_error = exc
            self.left_producer = None
        Session._stop_producer(self)
        if left_error is not None:
            raise left_error

    # Control on and off in one session. The reservation, the owner, the
    # runtime-dump pause and the caller's video stay; only the input route
    # (connection, payload publisher, hands, Home widget, cursor) comes and goes.
    def enable_input(self, *, cursor_only=False):
        with self.switch_lock:
            if self.closed:
                raise RuntimeError('The session has ended.')
            if self.input_enabled:
                return
            # A physical controller that took over earlier belongs to that input cycle: a later helper failure must not
            # be read as another takeover.
            after_dock = self.report.get('connection_interrupted_by_charging') is not None
            for stale in ('physical_controller_took_over', 'hands_checked_with_physical_took_over', 'connection_interrupted_by_tracking_repair',
                          'tracking_switched_off_on_headset', 'connection_interrupted_by_charging',
                          'connection_interrupted_by_headset_sleep', 'hands_checked_while_asleep',
                          'producer_side_left_to_physical_controller', 'left_side_left_to_physical_controller'):
                self.report.pop(stale, None)
            if self.owner is None or self.owner.poll() is not None:
                raise RuntimeError('The headset owner is not running; start the session again.')
            self.input_switching = True
            # A fresh event: Stop cancels this preparation like a start-up.
            self.follow_stop = threading.Event()
            try:
                try:
                    self._start_push_beside()
                    self.identity()
                    # The large reads run together (each is a round trip over Wi-Fi).
                    # Also check mWakefulness in parallel (0 extra wait when awake) so enabling control on a
                    # sleeping headset wakes vrruntimeservice before simulated_connection connects.
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(3) as pool:
                        reading = pool.submit(self.shell, 'dumpsys', 'activity', 'activities', timeout=8)
                        power = pool.submit(self.shell, 'dumpsys', 'power', check=False, timeout=6)
                        windows = self.shell('dumpsys', 'window', timeout=8)
                        activities = reading.result()
                        power_out = power.result()
                    if power_dump_asleep(power_out):
                        self.shell('input', 'keyevent', 'KEYCODE_WAKEUP', check=False, timeout=10)
                        self._wait(lambda: not headset_asleep(self.shell), 6, 'The headset did not wake up.', interval=.25)
                        self.report['woke_headset_before_input'] = utc()
                        settle = getattr(self, 'WAKE_SETTLE_SECONDS', 2.0)
                        if settle > 0:
                            time.sleep(settle)
                    package = live_foreground(activities, windows)
                    visible = visible_package(activities, windows, package)
                    self.reconnect_window = visible if package == HOME and visible != HOME else None
                    if package == 'com.yvr.main':
                        package = HOME
                    if package == 'com.android.permissioncontroller':
                        raise RuntimeError('An Android permission request is in front. Answer it in the headset, then switch control on.')
                    if cursor_only and package != HOME:
                        raise RuntimeError('Cursor mode needs Home. Press the "Motion controllers mode" button, the "Home" button, then the "Cursor mode" button.')
                    pid = self.shell('pidof', package, check=False)
                    if not pid.isdecimal():
                        raise RuntimeError('One foreground app process is required.')
                    self.package = self.name = package
                    self.report['app'] = package
                    self.report.setdefault('control_changes', []).append({'utc': utc(), 'control': 'on', 'package': package, 'pid': pid})
                    self._physical_preflight()
                    if after_dock and not all_charging(self.report['physical_preflight']):
                        raise PhysicalControllersPresent('A physical controller was taken off its charger.')
                    if self.view_tracking != '1':
                        # What the owner's lease does when a session starts with control.
                        self.shell('settings', 'put', 'system', 'vr_tracking_enabled', '1')
                    if package == HOME and self.home_widget is None and getattr(self, '_staged_widget', None) is None:
                        self._stage_widget_beside()
                    self._start_input(pid)
                    if package == HOME:
                        self.video_display = 2
                except Exception as exc:
                    errors = self._stop_input()
                    self._save()
                    if errors:
                        raise InputCleanupError(str(exc) + ' · cleanup: ' + '; '.join(errors)) from exc
                    raise
            finally:
                self.input_switching = False

    def disable_input(self, *, restore_tracking=True):
        with self.switch_lock:
            if self.closed:
                raise RuntimeError('The session has ended.')
            if not self.input_enabled:
                return []
            self.input_switching = True
            try:
                errors = self._stop_input(restore_tracking=restore_tracking)
            finally:
                self.input_switching = False
            self.report.setdefault('control_changes', []).append({'utc': utc(), 'control': 'off', 'errors': errors})
            self._save()
            self._ensure_view_watch()
            if errors:
                raise InputCleanupError('; '.join(errors))
            return errors

    def _stop_input(self, *, restore_tracking=True):
        """The input part of Session._close, in the same order; the owner and the video stay."""
        self._join_widget_beside()  # a widget still being staged beside the switch-on writes in this session's folder
        beside, self._push_beside = getattr(self, '_push_beside', None), None
        if beside is not None:
            beside.join(timeout=60)
        errors = []
        def attempt(label, action):
            try:
                return action()
            except Exception as exc:
                errors.append(label + ': ' + str(exc))
                return None
        wrote = self.remote_written
        self._cancel_early_work()
        self.input_ready = False
        self.input_generation += 1
        attempt('live session cleanup', self._before_producer_stop)
        if self.producer is not None:
            attempt('controller', self._stop_producer)
        same = attempt('identity', self.identity_again)
        if same:
            if self.remote_written:
                attempt('hands', self._restore_hands)
                actual = attempt('hands readback', lambda: self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled'))
                target = self._hands_restore_target()
                self.report['hands_restore_target'] = target
                self.report['hands_restored'] = actual == target
                if actual != target:
                    errors.append('Hand tracking restoration target mismatch.')
                attempt('remove controller file', lambda: self.shell('rm', REMOTE))
            attempt('attached input restoration', self._after_input_restore)
            if self.native_written:
                attempt('remove payload file', lambda: self.shell('rm', '-f', self.native_remote))
            if restore_tracking:
                attempt('tracking', self._restore_view_tracking)
        if not errors and same:
            self._reset_input_state(wrote)
        return errors

    def _restore_view_tracking(self):
        # Control needs 6DoF; without control the section 1 choice returns.
        target = self.view_tracking
        before = self.shell('settings', 'get', 'system', 'vr_tracking_enabled')
        if before != target:
            self.shell('settings', 'put', 'system', 'vr_tracking_enabled', target)
        after = self.shell('settings', 'get', 'system', 'vr_tracking_enabled')
        self.report.setdefault('tracking_after_control', []).append({'utc': utc(), 'target': target, 'before': before, 'after': after})
        if after != target:
            raise RuntimeError('Tracking did not return to the section 1 choice.')

    def _reset_input_state(self, wrote):
        self.report.setdefault('control_cycles', []).append({
            'utc': utc(), 'producer': list(self.rows), 'connection': list(self.connection_rows),
            'connection_rc': self.connection.returncode if self.connection else None})
        self.producer = self.connection = self.left_producer = None
        self.rows = []
        self.reader_done = threading.Event()
        while True:
            try:
                self.messages.get_nowait()
            except Exception:
                break
        self.connection_rows = []
        self.connection_done = threading.Event()
        self.connection_end = threading.Event()
        self.remote_written = self.native_written = False
        self.follower = self.cursor = None
        self.retired_cursors = []
        if self.home_widget is not None:
            # A later Cursor mode creates a new widget record in this session folder.
            folder = self.output / 'home-widget'
            if folder.exists():
                folder.rename(self.output / ('home-widget-' + str(len(self.report['control_cycles']))))
            self.home_widget = None
        self.attachments = {}
        self.mode = 'hand'
        self.active_package = self.observed_package = None
        self.paused_for_foreground = self.manual_cursor_override = self.last_right_down = False
        self.video_display = 0
        self.input_enabled = False
        # The exit readback then still confirms the input service as after any control.
        self.input_used = self.input_used or wrote

    def _ensure_view_watch(self):
        # Without control nobody else supervises the owner or app/message watches; keep both active in view mode.
        self._start_message_watch()
        if self.view_watch is None:
            self.view_watch = threading.Thread(target=self._watch_view, daemon=True)
            self.view_watch.start()

    def _watch_view(self):
        while not self.closed:
            time.sleep(1)
            if self.closed or self.input_enabled or self.input_switching:
                continue
            from app_catalog import process_requests
            try:
                process_requests(self)
            except Exception as exc:
                self.report.setdefault('view_request_errors', []).append(str(exc))
            if self.owner is not None and self.owner.poll() is not None:
                because = self._owner_stop_reason()
                if because.startswith('The headset battery'):
                    self.report['battery_ended_it'] = because       # the window says this, not that something failed
                self.changed('unavailable', 'The headset owner ended; restoring the headset.')
                self.changed('ended', self.close())
                return

    def _send_payload(self, left, right, *, immediate=False):
        # Never sleep here: minimum per-button holds are scheduled non-blockingly by InputSender
        # so mouse aiming and rapid taps never stall the sender thread.
        offset = PITCH_OFFSETS.get(self.active_package)
        if offset:
            # Applied only on the wire; callers keep their own uncorrected hands.
            left, right = (replace(hand, pitch=max(-180.0, min(180.0, hand.pitch + offset))) for hand in (left, right))
        result = Session.send_game(self, left, right)
        left_producer = getattr(self, 'left_producer', None)
        if left_producer is not None and left_producer.poll() is None:
            from game_input import dual_command
            try:
                prefix = 'vd-menu ' if self.active_package == 'VirtualDesktop.Android' and left.buttons & 16 else ''
                left_producer.stdin.write(prefix + dual_command(left, right) + '\n')
                left_producer.stdin.flush()
            except (OSError, ValueError):
                # The follower notices an ended helper and closes the session.
                pass
        if right.trigger >= .5 and not getattr(self, 'last_right_down', False):
            self.right_down_at = time.monotonic()
        self.last_right_down = right.trigger >= .5
        return result

    def _control_lost_to_physical(self):
        """True when an ended helper was a physical controller taking its side, and control was switched off for it.

        A physical controller switched on takes its side and ends our helper. That is the person's choice, not a
        failure: control goes off like "Turn off motion control" and the picture stays (it does not end the whole
        session with an error). Anything else still ends the session, as the callers do next."""
        if self.owner is not None and self.owner.poll() is not None:
            return False
        mode = 'cursor' if getattr(self, 'mode', 'hand') == 'cursor' else 'controllers'
        try:
            self.disable_input()
        except Exception:
            return False
        # Cleanup checks the helper more than once. A pickup on a later read
        # cancels any earlier evidence for automatically resuming control.
        if self.report.get('physical_controller_took_over'):
            self._tracking_reconnect_pending = None
            self.changed('control_lost', CONTROL_LOST)
            return True
        if self.report.get('connection_interrupted_by_tracking_repair'):
            repairs = self.report.get('tracking_loss_repairs') or [{}]
            repair = self.report.get('tracking_switched_off_on_headset') or repairs[-1].get('utc')
            self._tracking_reconnect_pending = {'mode': mode, 'repair': repair}
            self.changed('control_lost', TRACKING_RESET_LOST)
            return True
        dock = self.report.get('connection_interrupted_by_charging')
        if dock:
            self._tracking_reconnect_pending = {'mode': mode, 'dock': dock}
            self.changed('control_lost', CHARGING_LOST)
            return True
        if self.report.get('connection_interrupted_by_headset_sleep'):
            self._tracking_reconnect_pending = None
            self.changed('control_lost', HEADSET_SLEEP_LOST)
            return True
        return False

    def _tracking_repair_window(self):
        repairs = self.report.get('tracking_loss_repairs') or []
        latest = repairs[-1].get('utc') if repairs else None
        if latest and any(item.get('repair') == latest for item in self.report.get('tracking_reconnects') or []):
            return TRACKING_RECONNECT_WINDOW_SECONDS
        return TRACKING_RESET_WINDOW_SECONDS

    def tracking_reconnect_plan(self, now=None):
        """The mode ('cursor' or 'controllers') to restore after a docking or tracking repair,
        or None. Asked once per ending, by the window: it says nothing when a physical controller took over, when the
        session was stopped, when control is already on again (the person pressed a mode button first), when this repair
        was already reconnected, or after a recent tracking reconnection for the same kind of interruption."""
        pending = getattr(self, '_tracking_reconnect_pending', None)
        self._tracking_reconnect_pending = None
        if pending is None or self.closed or self.input_enabled or self.input_switching:
            return None
        if 'dock' in pending:
            # The two sides docked seconds apart. Each distinct radio event gets one recovery.
            dockings = self.report.setdefault('charging_reconnects', [])
            if pending['dock'] in dockings:
                return None
            dockings.append(pending['dock'])
            return pending['mode']
        done = self.report.setdefault('tracking_reconnects', [])
        now = time.monotonic() if now is None else now
        last = getattr(self, '_last_tracking_reconnect', None)
        if any(item.get('repair') == pending['repair'] for item in done) or (last is not None and now - last < TRACKING_RECONNECT_QUIET_SECONDS):
            self.report.setdefault('tracking_reconnect_skipped', []).append({'utc': utc(), 'repair': pending['repair']})
            return None
        self._last_tracking_reconnect = now
        done.append({'utc': utc(), 'repair': pending['repair'], 'mode': pending['mode']})
        return pending['mode']

    def _follow(self):
        while not self.follow_stop.wait(.8):
            try:
                if any(p.poll() is not None for p in (self.owner, self.producer, self.connection, getattr(self, 'left_producer', None)) if p is not None):
                    self.input_ready = False
                    if self._control_lost_to_physical():
                        return
                    self.changed('unavailable', 'The input helper ended; restoring the headset.')
                    self.changed('ended', self.close())
                    return
                if self.input_ready:
                    try: self._watch_app_fps()
                    except Exception: pass
                from app_catalog import process_requests
                if process_requests(self):
                    self.observed_package = None
                package = live_foreground(self.shell('dumpsys', 'activity', 'activities', timeout=4),
                                          self.shell('dumpsys', 'window', timeout=4))
                paused = package in (HOME, 'com.android.permissioncontroller', 'com.yvr.main')
                if package == self.observed_package and self.input_ready == (not paused):
                    continue
                self.input_generation += 1
                self._reset_observed_fps()
                self.input_ready = False
                self.changed('changing', package)
                with self.lock:
                    self.last_hands = tuple(replace(h, trigger=0, buttons=0, sx=0, sy=0) for h in self.last_hands)
                    self._send_payload(*self.last_hands, immediate=True)
                self.observed_package = self.active_package = package
                self.paused_for_foreground = paused
                self.input_ready = not self.paused_for_foreground
                if self.input_ready:
                    self.changed('ready', package)
                else:
                    self.changed('unavailable', 'Input paused while ' + __import__('window_theme').in_front_name(package) + ' is in front.')
            except Exception as exc:
                self.input_ready = False
                self.input_generation += 1
                try:
                    with self.lock:
                        self.last_hands = tuple(replace(h, trigger=0, buttons=0, sx=0, sy=0) for h in self.last_hands)
                        self._send_payload(*self.last_hands, immediate=True)
                except Exception as release_error:
                    self.report.setdefault('release_errors', []).append(str(release_error))
                self.changed('unavailable', 'Gesture discarded: ' + str(exc))

    def _stop_connection(self):
        if self.connection:
            self.connection_end.set()
            if self.connection.poll() is None:
                # Closing the owned transport is independent of identity/readback.
                # The native peer treats EOF/HUP as a cleanup request.
                with self.connection_write_lock:
                    if self.connection.stdin and not self.connection.stdin.closed:
                        self.connection.stdin.close()
                try:
                    self.connection.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    self.connection.terminate()
                    try:
                        self.connection.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.connection.kill()
                        self.connection.wait(timeout=5)
                    raise RuntimeError('The connection transport timed out and was terminated; native restoration needs readback.')
            self.connection_done.wait(2)
            self.report['connection_log'] = self.connection_rows
            self.report['connection_rc'] = self.connection.returncode
            if any(row['line'].startswith('CONNECT_REQUEST ') for row in self.connection_rows):
                final = self.connection_rows[-1]['line'] if self.connection_rows else ''
                disconnect = [row['line'] for row in self.connection_rows if row['line'].startswith('DISCONNECT_REQUEST ')]
                lines = [row['line'] for row in self.connection_rows]
                takeover = self._takeover_requested()
                # The helper also aborts on its own when a physical controller wakes and publishes; the final reading below still has to match the initial one.
                offset = None
                interrupted = (self.connection.returncode == 8
                               and 'WRITER_OR_CONNECTION_CHANGED abort simulation' in lines
                               and 'ORPHAN_HANDS api_rc=0 setting_rc=0 target='+self.hands in lines
                               and all(line.endswith(' rc=0') for line in lines if line.startswith('ORPHAN_DIALOG_UNINSTALL')))
                initial = next((line for line in lines if re.fullmatch(r'INITIAL conn=[01]/[01]', line)), 'INITIAL conn=0/0')
                restored = bool((self.connection.returncode == 0 or interrupted) and re.fullmatch(r'FINAL t=[0-9.]+ valid=1 conn=' + initial[13:], final)
                                and disconnect and disconnect[-1].endswith(' rc=0'))
                pairing = ''
                log = ''
                abort = None
                if interrupted and not takeover:
                    # What the tracking service wrote after the abort: a physical controller switched on there is the
                    # person's, whatever else happened just before.
                    try:
                        log = self.shell('logcat', '-d', '-v', 'epoch', '-s', 'DataSetModule:I', 'YVR3SettingsStrategy:D', 'rruntimeservice:I', check=False, timeout=8)
                        offset = headset_clock_offset(self.shell)
                        abort = aborted_at(self.connection_rows)
                        # The abort time is the PC's, the log's stamps are the headset's: bring one to the other.
                        pairing = pairing_after(log, None if abort is None else abort + (offset or 0.0))
                    except Exception:
                        pairing = ''
                if not restored and interrupted and not takeover and disconnect and disconnect[-1].endswith(' rc=0'):
                    left = disconnect_requested_at(self.connection_rows)
                    if final_explained_by_physical(initial, final, pairing, driven=(self.both, True),
                                                   after_disconnect=None if left is None or offset is None else left + offset):
                        self.report['connection_final_physical'] = final
                        restored = True
                # The helper found a physical controller connected, connected nothing of ours to stay and asked for the
                # disconnection itself (REJECTED_AFTER_CONNECT). The final reading may then differ from the first one
                # only because the person's controller changed meanwhile: that is not something left behind (not a case for
                # "disconnect not confirmed" after a start the controller had refused).
                refused = (self.connection.returncode == 8 and any(line.startswith('REJECTED_AFTER_CONNECT') for line in lines)
                           and bool(disconnect) and disconnect[-1].endswith(' rc=0')
                           and bool(re.fullmatch(r'FINAL t=[0-9.]+ valid=1 conn=[01]/[01]', final)))
                if refused:
                    self.report['connection_refused_physical_controller'] = True
                    restored = True
                self.report['connection_restored'] = restored
                if interrupted and not takeover:
                    ours = ended_by_tracking_repair(self.connection_rows, self.report.get('tracking_loss_repairs'), self._tracking_repair_window())
                    # Tracking switched off inside the headset (its app's Fix tracking, its Settings) ends the helper the same way.
                    on_headset = (not ours and abort is not None and offset is not None
                                  and tracking_switched_off_before(log, abort + offset))
                    dock = (dock_interruption(pairing, abort + offset)
                            if restored and abort is not None and offset is not None else None)
                    if (ours or on_headset) and not physical_connected(pairing):
                        self.report['connection_interrupted_by_tracking_repair'] = True
                        if on_headset:
                            self.report['tracking_switched_off_on_headset'] = utc()
                    elif dock is not None:
                        self.report['connection_interrupted_by_charging'] = dock
                    elif (not physical_connected(pairing)
                          and ((abort is not None and offset is not None and screen_off_expired_before(log, abort + offset))
                               or headset_asleep(self.shell))):
                        self.report['connection_interrupted_by_headset_sleep'] = True
                    else:
                        self.report['physical_controller_took_over'] = True
                if not restored:
                    raise RuntimeError('Controller disconnect not confirmed (exit %s, %s, %s).' % (self.connection.returncode, disconnect[-1] if disconnect else 'no disconnect receipt', final or 'no final connection reading'))

    def _before_producer_stop(self):
        errors = []
        for cleanup in (lambda:LiveSession._before_producer_stop(self), self._stop_connection):
            try:
                cleanup()
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))

    def _restore_hands(self):
        # A later simulated disconnect resets the input device to 0. Disconnect
        # first, then restore hands, and independently read the runtime below.
        errors = []
        try:
            self._stop_connection()
        except Exception as exc:
            errors.append(str(exc))
        try:
            if self.connection:
                # The native peer also restores hands and deletes its files on
                # an ordinary EOF, including when Python identity later fails.
                # Recreate this one API executable only for the independent
                # Python restoration attempt; Session removes it afterwards.
                self.adb_run('push', HERE / 'build/controller', REMOTE)
                self.shell('chmod', '700', REMOTE)
            DeovrSession._restore_hands(self)
            self.report['restored_input_device'] = input_device(self.shell('service', 'call', 'android.yvr.trackingservice', '19'))
            if self._hands_restore_target() == '1' and self.report['restored_input_device'] not in self._hands_expected():
                raise RuntimeError('Hand preference was restored, but the input service did not confirm hands.')
        except Exception as exc:
            errors.append(str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))

    def _hands_expected(self):
        """Input-service devices that mean the hand preference is back. The Home shows hands (2). A VR app in front
        that asks for controllers keeps the service on them (1) while they are connected: the app's choice."""
        if self._hands_restore_target() != '1':
            return {0}
        if ((self.report.get('connection_interrupted_by_headset_sleep') or headset_asleep(self.shell))
                and self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled').strip() == '1'):
            # While the headset is asleep (e.g. screenOffTimeout after being taken off), the tracking service
            # suspends and reports input device 0 (the same 0 seen at entry on a sleeping headset) until wake;
            # the hand preference is confirmed on and hands return on wake.
            self.report['hands_checked_while_asleep'] = True
            return {0, 1, 2}
        find = getattr(self, '_vr_app_in_front', None)
        try:
            app = find() if find else None
        except Exception:
            app = None
        if app and self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled').strip() == '1':
            self.report['hands_checked_with_app_in_front'] = app
            return {1, 2}
        if self.report.get('connection_interrupted_by_charging'):
            # The radio still owns the input device, even though no person took over.
            return {1, 2}
        if self.report.get('physical_controller_took_over'):
            # A physical controller switched on in the middle of the session ended our helper:
            # the service is rightly on controllers. The pairing log cannot say so here, because its newest line is
            # our own two controllers leaving, written a moment after the physical one arrived.
            self.report['hands_checked_with_physical_took_over'] = True
            return {1, 2}
        if self.report.get('physical_controllers_vibrating'):
            # The physical controllers were awake during the session (the headset kept identifying them): the
            # service rightly stays on controllers until they sleep again (not a case for "check required").
            self.report['hands_checked_with_physical_awake'] = True
            return {1, 2}
        # Awake but out of the cameras' view, or in Cursor mode, they are not identified and do not vibrate, yet the
        # service also stays on controllers while one is connected (also not a case for "check required").
        try:
            log = self.shell('logcat', '-d', '-s', 'DataSetModule:I', check=False, timeout=8)
        except Exception:
            log = ''
        if controller_state(log)[0]:
            self.report['hands_checked_with_physical_connected'] = True
            return {1, 2}
        return {2}

    def _after_input_restore(self):
        try:
            self._stop_connection()
        finally:
            self.shell('rm', '-f', self.connection_remote, self.connection_stop, self.probe_remote)

    def _after_owner_restore(self):
        if not self.remote_written and not self.input_used:
            # A read-only physical preflight made no hand-input changes. Its
            # current device may legitimately be 1, allowing the physical route.
            DeovrSession._after_owner_restore(self)
            self.report['hand_runtime_restoration_required'] = False
            self.report['independent_exit_input_device'] = input_device(self.shell('service', 'call', 'android.yvr.trackingservice', '19'))
            return
        preference_restored = self.report.get('hands_restored', False)
        self.report['hand_preference_restored'] = preference_restored
        self.report['hands_restored'] = False
        DeovrSession._after_owner_restore(self)
        actual = input_device(self.shell('service', 'call', 'android.yvr.trackingservice', '19'))
        self.report['independent_exit_input_device'] = actual
        expected = self._hands_expected()
        self.report['hand_runtime_restored'] = actual in expected
        self.report['hands_restored'] = bool(preference_restored and actual in expected)
        if actual not in expected:
            raise RuntimeError('The input service lost restored hands after owner shutdown.')
