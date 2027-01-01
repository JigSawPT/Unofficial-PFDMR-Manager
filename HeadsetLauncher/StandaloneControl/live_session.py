"""One publisher/owner/video lifetime, following the primary headset app."""
import collections
from window_dump import current_windows
from dataclasses import replace
import math
import re
import threading
import time
from pathlib import Path
from game_input import Hand
from home_widget import HomeWidget, HOME
from session import APPS, HERE, Session, utc
from unified_mouse import foreground
from tracking import CARD_REPAIR_AFTER_SECONDS, tracking_loss, tracking_mode

def live_foreground(activities, windows):
    windows = current_windows(windows)
    focused = re.findall(r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$', windows)
    if len(focused) == 1 and focused[0] != '0':
        # Home owns display 2 and presents secondary Android windows. A
        # background native game can retain topResumedActivity on display 0.
        return HOME
    return foreground(activities)

VIBRATION = re.compile(r'^\s*(\d+\.\d+)\s.*SPAIRING set vibrate, mask: (\d), amplitude: ([0-9.]+)', re.M)
IDENTIFY_PULSES = 12  # in about six seconds; a game's own feedback is far shorter and does not repeat like this
COMPOSITOR_FPS = re.compile(r'^\s*(\d+\.\d+)\s.*CompositorMonitor[^\n]*?\bfps:\s*([0-9.]+)', re.M)
# Firmware 191 non-dumpsys signals for Lost Tracking during a live session:
# - rruntimeservice logs "[Focus] com.yvr.guardianservice visible change(0 -> 1)" / "(1 -> 0)" when the Lost Tracking
#   overlay card appears or disappears (DataMonitor (slam) keeps reporting
#   ql: 1.000000 while the card is stuck on screen, so SLAM recovery must only clear slam_quality losses).
# - guardianservice logs "SubmitFrame: Frame=[N]" every ~12.5 s while the Lost Tracking card stays visible (catches
#   a session such as Start mirroring that opens after Lost Tracking is already on screen).
# - VrGuardianService (tag FOO) logs BoundaryPause trackingloss:1 / BoundaryResume.
# - DataMonitor logs 3-second SLAM pose quality windows: "(slam):..., [ql: <good> <ratio>] total:<n>".
SCREEN_ON = re.compile(r'\bYvrRuntimeService:\s*handleMessage - GET_SCREEN_ON\b')
TRACKING_LOSS_PAUSE = re.compile(r'\bFOO\s*:\s*BoundaryPause\s+trackingloss:1\b')
# The loss ending: the same line with trackingloss:0.
TRACKING_LOSS_END = re.compile(r'\bFOO\s*:\s*BoundaryPause\s+trackingloss:0\b')
# Losses that the headset's own tracking-loss line (or SLAM quality) raised: its trackingloss:0 ends them. A loss that
# the Lost Tracking card raised ends when the card goes away (guardianservice visible change(1 -> 0)).
TRACKING_LOSS_END_REASONS = frozenset(('guardian_pause', 'slam_quality', 'startup_tracking_loss_unconfirmed'))
# The headset prints 'BoundaryResume curResume 0,0,27,1' in the same millisecond after EVERY trackingloss:1, real
# losses included. Only a last field 0 says the loss is not on.
TRACKING_LOSS_RESUME = re.compile(r'\bFOO\s*:\s*BoundaryResume\s+curResume\s+(?:\d+,)*0\s*$')
GUARDIAN_VISIBLE = re.compile(r'\brruntimeservice:\s*\[Focus\]\s+com\.yvr\.guardianservice\s+visible change\(0 -> 1\)')
GUARDIAN_HIDDEN = re.compile(r'\brruntimeservice:\s*\[Focus\]\s+com\.yvr\.guardianservice\s+visible change\(1 -> 0\)')
GUARDIAN_FRAME = re.compile(r'\bguardianservice:\s*SubmitFrame:\s*Frame=\[\d+\]')
SLAM_QUALITY = re.compile(r'\bDataMonitor:\s*\(slam\):[^\n]*\[ql:\s*(\d+)\s+([0-9.]+)\]\s*total:(\d+)')
TRACKING_LOST_DEBOUNCE_SECONDS = 3.0
TRACKING_REPAIR_COOLDOWN_SECONDS = 30.0
# An automatic repair (vr_tracking_enabled 0 -> 1) right after a momentary loss, with the headset on the head or just
# picked up, made the system restart the Home ("Force stopping com.yvr.spatialhome") and end the virtual controllers
# (helper exit 8). So only the stuck Lost Tracking card (guardian overlay, or the loss read when the session started)
# is repaired by itself, and only once it has lasted this long. A low SLAM quality is what moving or picking the
# headset up looks like (and quality 0 is normal in a dark room): the banner shows it, the person may press Fix
# tracking, nothing runs alone.
TRACKING_AUTO_REPAIR_AFTER_SECONDS = CARD_REPAIR_AFTER_SECONDS
AUTO_REPAIR_REASONS = frozenset(('guardian_visible', 'guardian_frame', 'guardian_pause', 'startup_tracking_loss'))
# A loss read from SLAM quality ends when no low window has come for this long (otherwise the banner could stay for
# minutes after the headset was picked up, with a good picture of the room and no "recovered" line read).
TRACKING_SLAM_QUIET_SECONDS = 10.0
# Right after the headset is picked up and put on it says trackingloss:0 while the SLAM quality is 0 as it re-finds
# the room. A low SLAM quality only raises the banner once it has lasted this long since it first dropped, and not
# before this long after the headset said the loss ended (picking up or putting on). Seconds, not windows: a window
# is about 3 s.
TRACKING_SLAM_SETTLE_SECONDS = 20.0
# DataMonitor (slam) can log ql: 0 0.000000 for over 70 s while TrackingMode: 6dof and TrackingLoss: no, which
# would raise a false Lost Tracking banner. Low SLAM quality now confirms TrackingLoss: yes with the runtime (throttled, and only when Awake with a warm Home).
TRACKING_SLAM_CONFIRM_COOLDOWN_SECONDS = 15.0
TRACKING_SLAM_HOME_WARM_SECONDS = 30


def _etime_seconds(text):
    """Parse Android toybox `ps -o ETIME` (MM:SS, HH:MM:SS, or D-HH:MM:SS) into seconds, or None."""
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    if not lines:
        return None
    m = re.fullmatch(r'(?:(\d+)-)?(?:(\d+):)?(\d{1,2}):(\d{2})', lines[-1])
    if not m:
        return None
    days = int(m.group(1) or 0)
    if m.group(2) is not None:
        hours, minutes, seconds = int(m.group(2)), int(m.group(3)), int(m.group(4))
    else:
        hours, minutes, seconds = 0, int(m.group(3)), int(m.group(4))
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


SHORT_INPUT_HOLD_SECONDS = .050
SHORT_EDGE_GAP_SECONDS = .015


def adaptive_input_timing(fps, *, default_hold=.18, default_gap=.035):
    """Conservative FPS-adaptive (min_hold_s, min_edge_gap_s) for InputSender.

    Unknown FPS keeps 180 ms / 35 ms. Fast apps (25-80 fps) scale to 2.5 frames
    hold (50-100 ms) and 1 frame edge gap (15-35 ms) so rapid repeated taps
    release before the next press without adding extra lag; below 25 fps, hold
    ramps smoothly up to 180 ms at <=22.7 fps to protect slow ~23 fps apps
    (e.g. com.yvr.launcher2d) without a sharp jump on brief 24 fps dips.
    """
    if (fps is None or isinstance(fps, bool) or not isinstance(fps, (int, float))
            or not math.isfinite(fps) or fps <= 0):
        return (float(default_hold), float(default_gap))
    if fps >= 25.0:
        hold = max(.050, min(float(default_hold), 2.5 / float(fps)))
    else:
        hold = min(float(default_hold), .100 + (25.0 - float(fps)) * .035)
    gap = max(.015, min(max(float(default_gap), .045), 1.0 / float(fps)))
    return (round(hold, 4), round(gap, 4))


def button_press_timing(mode, fps, *, default_hold=.18, default_gap=.035):
    """Return (min_hold_s, min_edge_gap_s) for 'auto' (FPS-adaptive), 'short' (50/15 ms) or 'long' (180/35 ms)."""
    if mode == 'short':
        return (SHORT_INPUT_HOLD_SECONDS, SHORT_EDGE_GAP_SECONDS)
    if mode == 'long':
        return (float(default_hold), float(default_gap))
    return adaptive_input_timing(fps, default_hold=default_hold, default_gap=default_gap)


def compositor_fps_samples(log, since):
    """Parse (fps_values, newest_epoch) from `logcat -v epoch -s CompositorMonitor:I` strictly after `since`."""
    values, newest = [], since
    for stamp, fps_text in COMPOSITOR_FPS.findall(log or ''):
        moment = float(stamp)
        fps = float(fps_text)
        if moment > since and 1.0 <= fps <= 240.0:
            values.append(fps)
        newest = max(newest, moment)
    return values, newest


def agent_restored(log):
    """Whether the in-app agent left the app's input device as it found it. It writes RESTORED when the right
    controller goes away; with a physical right controller awake it never does, yet its last ACTIVE line already
    shows the starting device (in a game: START baseline=1, ACTIVE input=1 until the end)."""
    tail = (log or '').rsplit('START pid=', 1)[-1]
    restored = re.findall(r'RESTORED input=(\d+) baseline=(\d+)', tail)
    if restored:
        return restored[-1][0] == restored[-1][1]
    baseline = re.match(r'\d+ baseline=(\d+)', tail)
    active = re.findall(r'ACTIVE input=(\d+)', tail)
    return bool(baseline and active and active[-1] == baseline[1])


def identification_pulses(log, since):
    """Vibration pulses the tracking service sent to the physical controllers after `since` (headset epoch seconds),
    and the newest time seen. While our controllers are on, physical controllers left connected on their charger and
    in view of the cameras are put through the service's identification again and again: they blink and vibrate
    several times a second. A session can see over a hundred pulses in 15 s; without one there are none."""
    count, newest = 0, since
    for stamp, _mask, amplitude in VIBRATION.findall(log):
        moment = float(stamp)
        # 0.001 is the service clearing a pulse, not a new one.
        if moment > since and float(amplitude) > 0.01:
            count += 1
        newest = max(newest, moment)
    return count, newest


def visible_package(activities, windows, routed):
    windows = current_windows(windows)
    """Name the Android window while its controls remain routed through Home."""
    if routed!=HOME:return routed
    from home_keyboard import focused_display
    try:display=focused_display(activities,windows)
    except ValueError:return HOME
    for block in re.split(r'(?m)(?=^Display #\d+ \(activities)',activities.split('\nActivityTaskSupervisor state:',1)[0]):
        header=re.match(r'Display #(\d+) \(activities',block)
        if header and int(header[1])==display:
            found=re.search(r'(?m)^\s+\* Hist\s+#\d+: ActivityRecord\{[^\n]*\bu0 ([\w.]+)/',block)
            if found and found[1] not in ('com.yvr.main','com.yvr.homeview'):return found[1]
    return HOME

class LiveSession(Session):
    MIN_INPUT_HOLD_SECONDS = .18
    MIN_EDGE_GAP_SECONDS = .035

    @property
    def min_input_hold_seconds(self):
        # Non-blocking per-input minimum hold in InputSender follows the user's
        # Button press choice ('auto' FPS-adaptive default, 'short' 50 ms, 'long' 180 ms).
        return button_press_timing(
            getattr(self, 'button_press_mode', 'auto'),
            getattr(self, 'observed_fps', None),
            default_hold=self.MIN_INPUT_HOLD_SECONDS,
            default_gap=self.MIN_EDGE_GAP_SECONDS,
        )[0]

    @property
    def min_edge_gap_seconds(self):
        return button_press_timing(
            getattr(self, 'button_press_mode', 'auto'),
            getattr(self, 'observed_fps', None),
            default_hold=self.MIN_INPUT_HOLD_SECONDS,
            default_gap=self.MIN_EDGE_GAP_SECONDS,
        )[1]

    def set_button_press_mode(self, mode):
        if mode not in ('auto', 'short', 'long'):
            raise ValueError(f'Unknown button press mode: {mode!r}')
        self.button_press_mode = mode
        self._explicit_button_press = True
        self._report_button_press_timing()

    def _report_button_press_timing(self):
        if not hasattr(self, 'report'):
            return
        mode = getattr(self, 'button_press_mode', 'auto')
        fps = getattr(self, 'observed_fps', None)
        hold, gap = button_press_timing(mode, fps, default_hold=self.MIN_INPUT_HOLD_SECONDS,
                                        default_gap=self.MIN_EDGE_GAP_SECONDS)
        self.report.update(button_press_mode=mode, adaptive_input_timing={
            'mode': mode,
            'package': getattr(self, 'active_package', None),
            'observed_fps': fps,
            'hold_s': hold,
            'gap_s': gap,
        })

    def _reset_observed_fps(self):
        self._fps_samples = collections.deque(maxlen=15)
        self._fps_since = None
        self._fps_checked = 0.0
        self.observed_fps = None
        self._report_button_press_timing()

    def record_observed_fps(self, fps, *, generation=None):
        if generation is not None and generation != getattr(self, 'input_generation', None):
            return
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not (1.0 <= fps <= 240.0):
            return
        samples = getattr(self, '_fps_samples', None)
        if samples is None:
            samples = self._fps_samples = collections.deque(maxlen=15)
        samples.append(float(fps))
        if len(samples) < 3:
            return
        ordered = sorted(samples)
        # Require >=3 fresh samples before lowering hold below 180 ms (prevents one startup splash frame from lowering
        # protection on a slow ~23 fps app); once 4-5 samples exist, 2nd-lowest ignores a single 1 s hitch.
        self.observed_fps = round(ordered[1] if len(ordered) >= 4 else ordered[0], 2)
        self._report_button_press_timing()

    def _watch_app_fps(self):
        now = time.monotonic()
        interval = 1.6 if getattr(self, 'observed_fps', None) is None else 3.0
        if now - getattr(self, '_fps_checked', 0.0) < interval:
            return
        self._fps_checked = now
        generation = getattr(self, 'input_generation', 0)
        since = getattr(self, '_fps_since', None)
        if since is None:
            clock = self.shell('date', '+%s.%N', check=False, timeout=4).strip()
            try:
                self._fps_since = float(clock)
            except ValueError:
                clock2 = self.shell('date', '+%s', check=False, timeout=4).strip()
                self._fps_since = float(clock2) + 1.0 if clock2.isdecimal() else None
            return
        log = self.shell('logcat', '-d', '-v', 'epoch', '-T', '%.3f' % since, '-s', 'CompositorMonitor:I', check=False, timeout=4)
        values, newest = compositor_fps_samples(log, since)
        if generation != getattr(self, 'input_generation', 0):
            return
        self._fps_since = newest
        for fps in values:
            self.record_observed_fps(fps, generation=generation)

    def __init__(self, app='home', status=None, *, changed=None, package=None, **kwargs):
        observing=app=='observe'
        if observing and (not isinstance(package,str) or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+',package)):
            raise ValueError('An explicit foreground package is required for observation.')
        super().__init__('home' if observing else app, status, gameplay=True, bridge=app in APPS, adopt=True, **kwargs)
        if observing:self.app='observe';self.name=self.package=package;self.activity=''
        self.host_installed=app in APPS
        self.changed = changed or (lambda kind, value: None)
        self.input_ready = False
        self.input_generation = 0
        self.input_changed_at = time.monotonic()
        self.active_package = None
        self.observed_package = None
        self.manual_cursor_override = False
        self.manual_previous_ready = False
        self.mode = 'hand'
        self.preferred_home_mode = 'hand'
        self.cursor_on_controller_refusal = app == 'home'
        self.cursor = None
        self.retired_cursors=[]
        self.mode_lock = threading.RLock()
        self.video_display = 2 if app == 'home' else 0
        self.video_ready = False
        self.home_widget = None
        self.attachments = {}
        self.follow_stop = threading.Event()
        self.message_stop = threading.Event()
        self.follower = None
        self.last_hands = (Hand(x=-.15), Hand())
        self.button_press_mode = 'auto'
        self._explicit_button_press = False
        self._messages_since = None
        self.tracking_lost = False
        self._tracking_lost_reason = None
        self._tracking_lost_lock = threading.Lock()
        self._tracking_lost_timer = None
        self._tracking_lost_timer_reason = None
        self._tracking_lost_debounce = TRACKING_LOST_DEBOUNCE_SECONDS
        self._slam_low_windows = 0
        self._slam_settle = TRACKING_SLAM_SETTLE_SECONDS
        self._slam_low_started = None
        self._slam_pickup_at = None
        self._tracking_lost_since = None
        self._tracking_auto_after = TRACKING_AUTO_REPAIR_AFTER_SECONDS
        self._slam_quiet = TRACKING_SLAM_QUIET_SECONDS
        self._slam_quiet_timer = None
        self._last_slam_low = 0.0
        self._last_slam_check = None
        self._slam_confirm_cooldown = TRACKING_SLAM_CONFIRM_COOLDOWN_SECONDS
        self._tracking_repair_lock = threading.Lock()
        self._last_tracking_repair = 0.0
        self._reset_observed_fps()
        self.report['foreground_changes'] = []

    def start(self):
        if not getattr(self, '_explicit_button_press', False):
            import session_options
            self.button_press_mode = session_options.load().get('button_press', 'auto')
        self._report_button_press_timing()
        super().start()
        self.input_ready = False
        if self.app == 'home':
            # An adopted Home PID may be alive with its VR activity stopped
            # (only NotificationShade has focus). Wakeup alone cannot resume
            # that activity. Resume it once, preserving the resident process.
            reply=self.shell('am','start','-n',HOME+'/'+self.activity)
            if 'Error:' in reply or 'Exception' in reply:raise RuntimeError(reply)
            self._ensure_host()
            self._home()
        elif self.app in APPS:
            self.attachments[(self.package, self.pid)] = {'package': self.package, 'pid': self.pid, 'initial': True}
        self.active_package = self.package
        self.observed_package = self.package
        self.input_ready = self.app!='observe'
        self._neutralize(*self.last_hands,view=(0,0))
        if self.controller_unavailable:
            self.preferred_home_mode = 'cursor'
            self.request_mode('cursor',remember=False)
        self.report['live_session'] = True
        self.report['attached_processes'] = list(self.attachments.values())
        self._save()
        self.follower = threading.Thread(target=self._follow, daemon=True)
        self.follower.start()
        self._start_message_watch()
        return self

    def _neutralize(self, left, right, *, view=None):
        if not self.controller_unavailable:
            return Session.send_game(self, left, right, view=view)

    def _ensure_controller(self):
        if self.controller_unavailable:
            self._start_controller()

    def _ensure_host(self):
        if not self.host_installed:
            from helper_install import ensure_helper
            ensure_helper(self)
            self.host_installed=True

    def _join_widget_beside(self):
        """Wait for the widget staged beside a switch-on (simulated_session._stage_widget_beside), if one runs."""
        beside, self._widget_beside = getattr(self, '_widget_beside', None), None
        if beside is not None:
            beside.join(timeout=60)

    def _home(self, initial_mode='hand'):
        self._ensure_host()
        if self.home_widget is None:
            # A widget already staged while the session waited for the person is started, not made again.
            self._join_widget_beside()
            staged, self._staged_widget = getattr(self, '_staged_widget', None), None
            self.home_widget = staged or HomeWidget(self)
            self.home_widget.start(mode=initial_mode)
        else:
            current = self.shell('pidof', HOME, check=False)
            if current != self.home_widget.home_pid or (HOME,current) not in self.attachments:
                if not current.isdecimal(): raise RuntimeError('Home process unavailable.')
                self.home_widget.resume(current)
        pid = self.home_widget.home_pid
        desired='cursor' if self.cursor else initial_mode
        if self.home_widget.report.get('mode')!=desired:self.home_widget.set_mode(desired)
        self.attachments[(HOME, pid)] = {'package': HOME, 'pid': pid, 'method': 'own-widget'}
        if self.app == 'home': self.pid = pid

    def _game(self, key, pid):
        self._ensure_host()
        package = APPS[key][1]
        identity = (package, pid)
        if identity in self.attachments:
            if self.attachments[identity].get('error'): raise RuntimeError(self.attachments[identity]['error'])
            return
        data = self.shell('dumpsys', 'package', package)
        flags = re.search(r'(?m)^\s*flags=\[([^\]]+)\]', data)
        if not flags or 'DEBUGGABLE' not in flags[1].split():
            raise RuntimeError('This installed app does not allow the existing input bridge.')
        self._ensure_controller()
        record = {'package': package, 'pid': pid, 'method': 'debugger', 'utc': utc()}
        self.attachments[identity] = record
        previous_pid, previous_port = self.pid, self.port
        try:
            self.pid = pid; self.port = None
            self._load_bridge()
            record['debugger'] = self.report.get('debugger')
        except Exception as exc:
            record['error'] = str(exc)
            raise
        finally:
            if self.port: self.adb_run('forward', '--remove', 'tcp:' + self.port)
            self.pid, self.port = previous_pid, previous_port
        if self.shell('pidof', package, check=False) != pid:
            raise RuntimeError('App process changed while connecting its controls.')

    def _watch_physical_controllers(self):
        """Tell the person, once a minute at most, when the physical controllers keep vibrating during the session."""
        now = time.monotonic()
        if now - getattr(self, '_vibration_checked', 0) < 6:
            return
        self._vibration_checked = now
        since = getattr(self, '_vibration_since', None)
        if since is None:
            # The first reading only marks where this session starts: older pulses are not ours.
            clock = self.shell('date', '+%s', check=False, timeout=4).strip()
            self._vibration_since = float(clock) if clock.isdecimal() else None
            return
        # Only the lines since the last reading: the whole log takes about 10 s to read over Wi-Fi, these half a second.
        log = self.shell('logcat', '-d', '-v', 'epoch', '-T', '%.3f' % since, '-s', 'DataSetModule:I', check=False, timeout=4)
        count, self._vibration_since = identification_pulses(log, since)
        if count >= IDENTIFY_PULSES:
            self.report['physical_controllers_vibrating'] = self.report.get('physical_controllers_vibrating', 0) + 1
            said = getattr(self, '_vibration_said', None)
            if said is None or now - said > 60:
                self._vibration_said = now
                # Also happens off the charger, awake on the desk; only the right one, the one these controllers replace.
                self.status('Your controllers are blinking and vibrating: while these virtual controllers are on and the '
                            'Home is in front, the headset keeps trying to find them. Put them out of view of the headset '
                            'cameras or switch them off; it also stops when an app opens or the session ends.')
        elif count == 0 and getattr(self, '_vibration_said', None) is not None:
            # With an app in front the identification stops (no pulses with an app open, many in the Home).
            self._vibration_said = None
            self.status('Your controllers have stopped vibrating.')

    def _headset_lines(self, lines):
        """What the headset shows (its short messages and questions) also appears on this PC, in the control
        window's status line, for whoever controls it with the headset resting. While a question waits, its own
        buttons also go on the control window."""
        import headset_question
        from headset_notice import headset_says, says_line
        said, self._messages_since = headset_says(lines, self._messages_since)
        for when, question, text in said:
            self.report.setdefault('headset_messages', []).append({'epoch': when, 'question': question, 'text': text})
            self.status(says_line(when, question, text))
        if headset_question.EVENT.search(lines or ''):
            self._question_seen = True
            self._question_changed(headset_question.waiting(lines, getattr(self, 'headset_question', None)))
        paused = headset_question.PAUSED_APP.search(lines or '')
        if paused:
            self._paused_app = paused.group(1)
        panel = headset_question.exit_panel(lines)
        if panel == 'shown':
            # The Home's 'Confirm exit' over a VR app, with its two buttons on this PC.
            package = getattr(self, '_paused_app', None) or getattr(self, 'active_package', None)
            try:
                from window_stream import app_labels
                label = app_labels().get(package)
            except Exception:
                label = None
            self._question_seen = True
            self._question_changed(headset_question.exit_question(package, label))
        elif panel == 'gone' and (getattr(self, 'headset_question', None) or {}).get('kind') == 'exit':
            self._question_changed(None)
        handle_tracking = getattr(self, '_handle_tracking_line', None)
        if handle_tracking is not None:
            handle_tracking(lines)

    def _set_tracking_lost(self, lost, reason, *, notify=True, since=None):
        lost = bool(lost)
        with self._tracking_lost_lock:
            timer = self._tracking_lost_timer
            self._tracking_lost_timer = None
            self._tracking_lost_timer_reason = None
            if timer is not None:
                timer.cancel()
            if self.tracking_lost == lost:
                return
            self.tracking_lost = lost
            self._tracking_lost_reason = reason if lost else None
            self._tracking_lost_since = (time.monotonic() if since is None else since) if lost else None
        self.report.setdefault('tracking_loss_events', []).append({'utc': utc(), 'lost': lost, 'reason': reason})
        if not notify:
            return
        changed = getattr(self, 'changed', None)
        if changed is not None:
            changed('tracking_lost', lost)
        if lost:
            self.status('Headset lost tracking · press the "Fix tracking" button')
        else:
            self.status('Headset tracking recovered.')

    def _schedule_tracking_lost(self, reason):
        msg_stop = getattr(self, 'message_stop', self.follow_stop)
        with self._tracking_lost_lock:
            if self.tracking_lost or self._tracking_lost_timer is not None or msg_stop.is_set() or getattr(self, 'closed', False):
                return
            timer = threading.Timer(self._tracking_lost_debounce, self._confirm_tracking_lost, args=(reason,))
            timer.daemon = True
            self._tracking_lost_timer = timer
            self._tracking_lost_timer_reason = reason
            timer.start()

    def _cancel_tracking_timer(self, *, only_reason=None):
        with self._tracking_lost_lock:
            timer = self._tracking_lost_timer
            if timer is None:
                return
            if only_reason is not None and getattr(self, '_tracking_lost_timer_reason', None) != only_reason:
                return
            self._tracking_lost_timer = None
            self._tracking_lost_timer_reason = None
            timer.cancel()

    def _handle_tracking_line(self, lines):
        if not lines:
            return
        for line in lines.splitlines():
            if GUARDIAN_VISIBLE.search(line):
                with self._tracking_lost_lock:
                    if self.tracking_lost:
                        # A loss that becomes repairable (a SLAM loss that now shows the card) starts its 15 s here:
                        # its time as a SLAM loss does not count.
                        if self._tracking_lost_reason not in AUTO_REPAIR_REASONS:
                            self._tracking_lost_since = time.monotonic()
                        self._tracking_lost_reason = 'guardian_visible'
                # The card itself is stronger evidence than a pending trackingloss:1 line: it takes that timer's place
                # (BoundaryResume no longer cancels it, so the card must not be dropped behind it).
                self._cancel_tracking_timer(only_reason='guardian_pause')
                self._schedule_tracking_lost('guardian_visible')
            elif GUARDIAN_FRAME.search(line):
                with self._tracking_lost_lock:
                    if self.tracking_lost and getattr(self, '_tracking_lost_reason', None) == 'guardian_pause':
                        self._tracking_lost_reason = 'guardian_frame'
                    elif self.tracking_lost and self._tracking_lost_reason not in AUTO_REPAIR_REASONS:
                        # A card seen first by its frames (the session joined late) is the card:
                        # the loss stops being a SLAM one, its 15 s start here and quiet SLAM no longer ends it.
                        self._tracking_lost_since = time.monotonic()
                        self._tracking_lost_reason = 'guardian_frame'
                # The card itself is stronger evidence than a pending trackingloss:1 line: it takes that timer's place
                # (BoundaryResume no longer cancels it, so the card must not be dropped behind it).
                self._cancel_tracking_timer(only_reason='guardian_pause')
                self._schedule_tracking_lost('guardian_frame')
            elif GUARDIAN_HIDDEN.search(line):
                self._slam_pickup_at = time.monotonic()
                self._cancel_tracking_timer()
                if self.tracking_lost:
                    self._set_tracking_lost(False, 'guardian_hidden')
            elif TRACKING_LOSS_END.search(line):
                self._slam_pickup_at = time.monotonic()   # the headset was just picked up or put on: its SLAM is settling
                # A loss still pending is dropped; a confirmed one that the headset's own line raised ends here. A
                # later trackingloss:1 raises it again, so a blip that is still lost is not cleared for good.
                self._cancel_tracking_timer(only_reason='guardian_pause')
                with self._tracking_lost_lock:
                    ends = self.tracking_lost and self._tracking_lost_reason in TRACKING_LOSS_END_REASONS
                if ends:
                    self._set_tracking_lost(False, 'tracking_loss_ended')
            elif SCREEN_ON.search(line):
                # A pause reported before screen-on describes the sleeping headset.
                # A fresh pause after wake or an actual guardian card still counts.
                self._cancel_tracking_timer(only_reason='guardian_pause')
            elif TRACKING_LOSS_PAUSE.search(line):
                self._schedule_tracking_lost('guardian_pause')
            elif TRACKING_LOSS_RESUME.search(line):
                self._cancel_tracking_timer(only_reason='guardian_pause')
            else:
                m = SLAM_QUALITY.search(line)
                if m:
                    ratio, total = float(m.group(2)), int(m.group(3))
                    if total >= 100 and ratio < 0.5:
                        now = time.monotonic()
                        if self._slam_low_started is None:
                            self._slam_low_started = now
                        settled_from = max(self._slam_low_started, self._slam_pickup_at or 0.0)
                        if now - settled_from < self._slam_settle:
                            # Still settling after a drop or a pick-up: not a loss yet (it counts once it lasts).
                            self._slam_low_windows = 0
                            continue
                        self._slam_low_windows += 1
                        self._last_slam_low = now
                        if self._slam_low_windows >= 2:
                            if self.tracking_lost:
                                self._arm_slam_quiet()
                            elif self._confirm_slam_loss(now):
                                self._set_tracking_lost(True, 'slam_quality')
                                self._arm_slam_quiet()
                    elif total >= 100 and ratio >= 0.8:
                        self._slam_low_windows = 0
                        self._slam_low_started = None
                        self._last_slam_check = None
                        # DataMonitor (slam) keeps reporting
                        # ql: 1.000000 while the Lost Tracking overlay card is visibly stuck on screen,
                        # so good SLAM must not clear startup_tracking_loss or guardian overlay losses.
                        if self.tracking_lost and getattr(self, '_tracking_lost_reason', None) in ('slam_quality', 'guardian_pause', 'startup_tracking_loss_unconfirmed'):
                            self._set_tracking_lost(False, 'slam_recovered')
                        else:
                            self._cancel_tracking_timer(only_reason='guardian_pause')

    def _home_warm_and_awake(self):
        """True only when the headset is Awake and SpatialHome has been running at least TRACKING_SLAM_HOME_WARM_SECONDS.
        Never allows dumpsys vrruntimeservice_native -d during a cold Home start: it can take the VR runtime down."""
        if getattr(self, 'endpoint', None) is None and getattr(self.shell, '__func__', None) is Session.shell:
            return False
        try:
            power = self.shell('dumpsys', 'power', check=False, timeout=5)
            wake = re.search(r'(?m)^\s*mWakefulness=(\w+)\s*$', power or '')
            if not wake or wake.group(1) != 'Awake':
                return False
            home_pid = (self.shell('pidof', HOME, check=False, timeout=5) or '').strip()
            if not home_pid.isdecimal():
                return False
            age = _etime_seconds(self.shell('ps', '-p', home_pid, '-o', 'ETIME', check=False, timeout=5))
            return age is not None and age >= TRACKING_SLAM_HOME_WARM_SECONDS
        except Exception:
            return False

    def _confirm_slam_loss(self, now):
        """Confirm that low SLAM quality corresponds to an actual TrackingLoss: yes in the VR runtime."""
        if self._last_slam_check is not None and (now - self._last_slam_check) < self._slam_confirm_cooldown:
            return False
        self._last_slam_check = now
        # The owner process's pause (owner/dump.pause: a Home restart, or a native control session's whole lifetime) also stops this reading.
        output = getattr(self, 'output', None)
        if output is not None and any((Path(output) / name).exists() for name in ('owner/dump.pause', 'dump.pause')):
            return False
        if not self._home_warm_and_awake():
            return False
        try:
            dump = self.shell('dumpsys', 'vrruntimeservice_native', '-d', check=False, timeout=6)
        except Exception:
            return False
        loss = tracking_loss(dump or '')
        if loss == 'yes':
            return True
        self.report.setdefault('slam_low_ignored', []).append(
            {'utc': utc(), 'mode': tracking_mode(dump or ''), 'loss': loss})
        return False

    def _confirm_tracking_lost(self, reason):
        msg_stop = getattr(self, 'message_stop', self.follow_stop)
        if msg_stop.is_set() or getattr(self, 'closed', False):
            return
        self._set_tracking_lost(True, reason)

    def _arm_slam_quiet(self, delay=None):
        with self._tracking_lost_lock:
            if self._slam_quiet_timer is not None:
                return
            timer = threading.Timer(self._slam_quiet if delay is None else delay, self._slam_quiet_check)
            timer.daemon = True
            self._slam_quiet_timer = timer
            timer.start()

    def _slam_quiet_check(self):
        msg_stop = getattr(self, 'message_stop', self.follow_stop)
        with self._tracking_lost_lock:
            self._slam_quiet_timer = None
            if not self.tracking_lost or self._tracking_lost_reason != 'slam_quality':
                return
            left = self._slam_quiet - (time.monotonic() - self._last_slam_low)
        if msg_stop.is_set() or getattr(self, 'closed', False):
            return
        if left > 0:
            self._arm_slam_quiet(left)
            return
        self._slam_low_windows = 0
        self._set_tracking_lost(False, 'slam_quiet')

    def tracking_auto_repair_wait(self):
        """Seconds before the current loss may be repaired by itself (0 = now), or None when it never is: no loss, or a
        loss that is not the stuck Lost Tracking card (see AUTO_REPAIR_REASONS)."""
        with self._tracking_lost_lock:
            if not self.tracking_lost or self._tracking_lost_reason not in AUTO_REPAIR_REASONS or self._tracking_lost_since is None:
                return None
            # The panel schedules one repair per loss. A second card can outlast the first repair's cooldown.
            now = time.monotonic()
            due = self._tracking_lost_since + self._tracking_auto_after
            if self._last_tracking_repair:
                due = max(due, self._last_tracking_repair + TRACKING_REPAIR_COOLDOWN_SECONDS)
            return max(0.0, due - now)

    def tracking_repair_running(self):
        """True while a tracking repair (vr_tracking_enabled 0 -> 1) is in progress."""
        return self._tracking_repair_lock.locked()

    def repair_tracking_loss(self, *, auto=False, sleep=None):
        """Toggle vr_tracking_enabled 0 -> 1 (without dumpsys vrruntimeservice_native) to clear stuck Lost Tracking."""
        if auto:
            import session_options
            if not session_options.load().get('recover_lost_tracking', True):
                return False
            wait = self.tracking_auto_repair_wait()
            if wait is None or wait > 0:
                self.report.setdefault('tracking_auto_repair_skipped', []).append(
                    {'utc': utc(), 'reason': getattr(self, '_tracking_lost_reason', None),
                     'why': 'not a stuck Lost Tracking card' if wait is None else 'loss too recent'})
                return False
        if not self._tracking_repair_lock.acquire(blocking=False):
            return False
        try:
            now = time.monotonic()
            if auto and self._last_tracking_repair and (now - self._last_tracking_repair) < TRACKING_REPAIR_COOLDOWN_SECONDS:
                return False
            msg_stop = getattr(self, 'message_stop', self.follow_stop)
            if getattr(self, 'closed', False) or msg_stop.is_set():
                return False
            if auto:
                current = (self.shell('settings', 'get', 'system', 'vr_tracking_enabled', check=False, timeout=4) or '').strip()
                if current == '0':
                    return False  # intentional 3DoF session: never auto-override to 6DoF
            self._last_tracking_repair = now
            record = {'utc': utc(), 'auto': bool(auto)}
            self.report.setdefault('tracking_loss_repairs', []).append(record)
            self.shell('settings', 'put', 'system', 'vr_tracking_enabled', '0', timeout=6)
            try:
                if sleep is not None:
                    sleep(1.5)
                else:
                    msg_stop.wait(1.5)
            finally:
                self.shell('settings', 'put', 'system', 'vr_tracking_enabled', '1', timeout=6)
            record['completed'] = True
            return True
        finally:
            self._tracking_repair_lock.release()

    def _question_changed(self, question):
        if question == getattr(self, 'headset_question', None):
            return
        self.headset_question = question
        changed = getattr(self, 'changed', None)
        if changed is not None:
            changed('question', question)

    def _start_message_watch(self):
        """Its own thread: every kind of session (including view-only) keeps this reading for its full lifetime.
        One logcat that keeps running and gets each new line: a session keeps the headset's processors busy (tracking and
        the Home) and logcat -d, which goes through the whole log each time, then took 6 to over 25 s."""
        existing = getattr(self, '_message_watch', None)
        if existing is not None and existing.is_alive():
            return
        stop = getattr(self, 'message_stop', self.follow_stop)
        def watch():
            import subprocess
            import headset_question
            try:
                # Older messages are not news: the reading starts where the session starts.
                clock = self.shell('date', '+%s', check=False, timeout=10).strip()
                self._messages_since = float(clock) if clock.isdecimal() else None
            except Exception:
                self._messages_since = None
            first = True
            while not stop.is_set() and not getattr(self, 'closed', False):
                since = self._messages_since
                try:
                    reader = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T', 'logcat', '-v', 'epoch',
                                               *(['-T', '%.3f' % since] if since else ['-T', '1']), '-s',
                                               'YvrDialogServiceBinder:I', 'FOO:I', 'DataMonitor:I',
                                               'rruntimeservice:I', 'guardianservice:I', 'YvrStrategyService:I',
                                               'YvrRuntimeService:D', 'Yvr_PhoneWindowManager:D'],
                                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                                              errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                except Exception:
                    if stop.wait(5): return
                    continue
                self._message_reader = reader
                threading.Thread(target=lambda: (stop.wait(), reader.kill()), daemon=True).start()
                if first:
                    # A question already waiting when the session starts is news too: read once, beside the reader (slow while
                    # the headset is busy), and only used if the reader has not seen a question come or go in the meantime.
                    first = False
                    def waiting_before():
                        try: found = headset_question.read(self, timeout=40)
                        except Exception: return
                        if not getattr(self, '_question_seen', False): self._question_changed(found)
                    threading.Thread(target=waiting_before, daemon=True).start()
                for line in reader.stdout:
                    try: self._headset_lines(line)
                    except Exception: pass
                reader.wait()
                if stop.wait(3): return
        self._message_watch = threading.Thread(target=watch, daemon=True)
        self._message_watch.start()

    def _follow(self):
        previous = None
        while not self.follow_stop.wait(.8):
            try:
                if self.input_ready:
                    try: self._watch_physical_controllers()
                    except Exception: pass
                    try: self._watch_app_fps()
                    except Exception: pass
                check_lifetime = getattr(self, '_input_lifetime_ready', None)
                if check_lifetime and not check_lifetime():return
                from app_catalog import process_requests, video_stopped
                if process_requests(self):previous=None
                activities=self.shell('dumpsys','activity','activities',timeout=4)
                windows=self.shell('dumpsys','window',timeout=4)
                package = live_foreground(activities,windows)
                home_focus=self.home_widget.read_focus() if self.home_widget else None
                if home_focus=='active':
                    with self.mode_lock:self._close_retired()
                if home_focus=='active':package=HOME
                elif home_focus=='paused':package=foreground(activities)
                package = HOME if package == 'com.yvr.main' else package
                visible=visible_package(activities,windows,package)
                pid = self.shell('pidof', package, check=False, timeout=4)
                identity = (package, pid)
                with self.mode_lock:
                    if identity == previous:
                        if self.observed_package!=visible:
                            self.observed_package=visible
                            if self.input_ready:self.changed('ready',visible)
                        continue
                    previous = identity
                    self.observed_package=visible;self.manual_cursor_override=False
                    self.input_ready = False; self.input_generation += 1; self._reset_observed_fps()
                    if not video_stopped(self): self.video_ready = False
                    self.input_changed_at = time.monotonic()
                    self.video_display = 2 if package == HOME else 0
                    self.changed('changing', package)
                    left, right = [replace(h, trigger=0, buttons=0, sx=0, sy=0) for h in self.last_hands]
                    self._neutralize(left, right)
                    self.last_hands=(left,right)
                    self.report['foreground_changes'].append({'utc': utc(), 'package': package, 'pid': pid})
                    with self.mode_lock:
                        if self.cursor and (package!=HOME or self.cursor.widget.home_pid!=pid):
                            self._retire_cursor()
                        if self.home_widget and package!=HOME:self.home_widget.set_mode('idle',wait=False)
                        elif self.home_widget and self.mode=='cursor' and not self.cursor:self.home_widget.set_mode('hand',wait=False)
                        if not self.cursor:self.mode='hand'
                    if package == 'com.android.permissioncontroller':
                        self.status('Android permission request · press the "Read system dialog" button to choose an action')
                        self.changed('unavailable', 'Input paused while ' + __import__('window_theme').in_front_name(package) + ' is in front.')
                        continue
                    if not pid.isdecimal(): raise RuntimeError('One foreground app process is required.')
                    with self.mode_lock:
                        if package == HOME:
                            self._home()
                        else:
                            key = next((k for k, v in APPS.items() if v[1] == package), None)
                            if key is None:
                                replace_route = getattr(self, 'request_input_route', None)
                                if replace_route:
                                    replace_route(package)
                                    return
                                raise RuntimeError('Controls are not available for ' + package)
                            self._game(key, pid)
                    self.active_package = package; self.input_ready = True
                    self.video_display = 2 if package == HOME else 0
                    if package==HOME and self.preferred_home_mode=='cursor':self.request_mode('cursor',remember=False)
                    self.changed('ready', package)
                    self.status(('Cursor' if self.mode=='cursor' else 'Motion controllers')+' · '+__import__('window_theme').app_name(package)+' · same image and input session')
                    self.report['attached_processes'] = list(self.attachments.values()); self._save()
            except Exception as exc:
                if not self.follow_stop.is_set():
                    self.input_ready = False
                    self.status('Input paused · ' + str(exc))
                    self.changed('unavailable', str(exc))

    def send_game(self, left, right, *, view=None):
        if not self.input_ready or not self.video_ready or self.mode!='hand':
            # Do not queue held input for delivery in another app. Say why, once in a while: a press that does
            # nothing and says nothing is the worst thing for the person at the controls.
            why='the app is changing' if not self.input_ready else 'waiting for the picture of this app' if not self.video_ready else 'Cursor mode is on'
            dropped=self.report.setdefault('input_not_sent',{});dropped[why]=dropped.get(why,0)+1
            now=time.monotonic()
            if now-getattr(self,'_dropped_said',0)>3:
                self._dropped_said=now;self.status('Controller input not sent: '+why+'.')
            return
        self.last_hands = (left, right)
        return super().send_game(left, right, view=view)

    def _retire_cursor(self):
        if self.cursor:
            channel=self.cursor;self.cursor=None
            self.retired_cursors.append(channel);channel.retire()

    def _close_retired(self):
        while self.retired_cursors:
            channel=self.retired_cursors.pop(0)
            try:channel.close()
            except Exception as exc:
                self.report.setdefault('cursor_cleanup_warnings',[]).append(str(exc))
                raise

    def _vr_app_in_front(self):
        """The VR app shown on the headset's main display, or None when the Home (or an Android window) is in front."""
        package=live_foreground(self.shell('dumpsys','activity','activities',timeout=4),self.shell('dumpsys','window',timeout=4))
        return None if package in (HOME,'com.yvr.main','com.yvr.homeview') else package

    def _activate_home(self, settle=False):
        state=self.home_widget.read_focus() if self.home_widget else None
        if settle and state in ('active','paused'):
            # Right after an app opens from the Home, one reading still says "active": the Home only shows it has
            # stopped drawing once its frame count has stood still for two seconds. So watch the count for a moment;
            # otherwise the cursor is told to end while the Home cannot answer, and the session ends with an error.
            frame=getattr(self.home_widget,'focus_frame',None);until=time.monotonic()+2.6
            while state in ('active','paused') and time.monotonic()<until:
                time.sleep(.3);state=self.home_widget.read_focus()
                current=getattr(self.home_widget,'focus_frame',None)
                if current!=frame:
                    # During cleanup the Home can still process the cursor's RETIRED and CLOSED
                    # messages with its XR input paused. Leave it in front and require both replies.
                    if state=='paused' and frame is not None and current is not None:
                        self.report['home_frames_during_cursor_close']=[frame,current]
                        return False
                    break
        if state=='paused':
            self.shell('input','keyevent','3')
            self._wait(lambda:self.home_widget.read_focus()=='active',8,'The Home did not take its own controllers back. Click the "Take back headset control" button.')
            return True
        return False

    def show_home(self):
        with self.mode_lock:
            if self.closed:return
            left,right=[replace(h,trigger=0,buttons=0,sx=0,sy=0) for h in self.last_hands]
            self._neutralize(left,right);self.last_hands=(left,right)
            if self.home_widget is None:
                self.input_ready=False;self.video_ready=False;self.input_generation+=1
                self.input_changed_at=time.monotonic();self.changed('changing','Home')
                self._home()
            elif self.home_widget.read_focus()=='active':self.home_widget.broadcast('grid')
            else:self.shell('input','keyevent','3')

    def request_mode(self,mode,*,remember=True,manual=False):
        if mode not in ('hand','cursor'):raise ValueError('Unknown input mode.')
        with self.mode_lock:
            if mode=='hand':self._ensure_controller()
            left,right=[replace(h,trigger=0,buttons=0,sx=0,sy=0) for h in self.last_hands]
            self._neutralize(left,right);self.last_hands=(left,right)
            if manual and mode=='cursor' and self.home_widget is None:
                previous_ready=self.input_ready
                self.input_ready=False;self.video_ready=False;self.input_generation+=1
                self.changed('changing_mode','Preparing the Home cursor')
                try:self._home()
                except Exception:
                    self.input_ready=previous_ready
                    raise
                self.input_ready=previous_ready
            override=manual and mode=='cursor' and self.home_widget is not None
            if (not self.input_ready or self.active_package!=HOME) and not override and not self.manual_cursor_override:
                raise RuntimeError('Switching between Cursor and Motion controllers is available in Home and its Android windows.')
            if self.home_widget is None:raise RuntimeError('Visit Home first to prepare the cursor alternative.')
            if mode==self.mode:return
            self.input_generation+=1
            self.changed('changing_mode',mode)
            if mode=='cursor':
                from cursor_channel import CursorChannel
                if manual:self._activate_home()
                self._close_retired()
                self.manual_previous_ready=self.input_ready
                self.manual_cursor_override=override and self.active_package!=HOME
                if self.manual_cursor_override:self.input_ready=True
                channel=CursorChannel(self)
                try:channel.start()
                except Exception:
                    self.input_ready=self.manual_previous_ready;self.manual_cursor_override=False
                    self.home_widget.set_mode('hand',wait=False)
                    raise
                self.cursor=channel
                self.video_display=2;self.video_ready=False;self.input_changed_at=time.monotonic()
            else:
                if self.cursor:
                    self._retire_cursor()
                    if self.home_widget.read_focus()!='paused':self._close_retired()
                self.home_widget.set_mode('hand' if self.active_package==HOME else 'idle')
                if self.manual_cursor_override:self.input_ready=self.manual_previous_ready
                self.manual_cursor_override=False
                self.video_display=2 if self.active_package==HOME else 0
                self.video_ready=False;self.input_changed_at=time.monotonic()
            self.mode=mode
            if remember:self.preferred_home_mode=mode
            self.report.setdefault('mode_changes',[]).append({'utc':utc(),'mode':mode})
            self.changed('mode',mode);self._save()

    def _before_producer_stop(self):
        self.input_ready = False
        self.follow_stop.set()
        if getattr(self, 'closed', False):
            msg_stop = getattr(self, 'message_stop', None)
            if msg_stop is not None:
                msg_stop.set()
            with self._tracking_lost_lock:
                timer = self._tracking_lost_timer
                self._tracking_lost_timer = None
                if timer is not None:
                    timer.cancel()
                quiet = getattr(self, '_slam_quiet_timer', None)
                self._slam_quiet_timer = None
                if quiet is not None:
                    quiet.cancel()
        video_threads = []
        video_errors = []
        if getattr(self, 'closed', False):
            # During full session close (not control-off, where video stays live), stop the main
            # video preview concurrently with live-session cleanup and join before returning so
            # Session._close() sees it already stopped without racing baseline readback.
            for preview in list(getattr(self, 'previews', ())):
                if type(preview).__name__ == 'FollowingVideo' and not getattr(preview, 'closed', False):
                    def _stop_video(item=preview):
                        try:
                            if item.stop() is not True:
                                video_errors.append('Native preview shutdown is unconfirmed.')
                        except Exception as exc:
                            video_errors.append('preview: ' + str(exc))
                    thread = threading.Thread(target=_stop_video, daemon=True)
                    thread.start()
                    video_threads.append(thread)
        if self.follower and self.follower is not threading.current_thread():
            self.follower.join(timeout=45)
            if self.follower.is_alive(): raise RuntimeError('Foreground follower did not stop.')
        errors=list(self.report.get('cursor_cleanup_warnings',[]))
        self._join_widget_beside()
        staged, self._staged_widget = getattr(self, '_staged_widget', None), None
        if staged is not None:
            # Staged beside the wait for the person and never used: take its archive and install request back.
            try:
                staged.close()
                staged.folder.rename(staged.folder.with_name('home-widget-unused-' + str(int(time.time()))))
            except Exception as exc:errors.append('staged widget: '+str(exc))
        resume_game=False
        if self.cursor or self.retired_cursors:
            # Opening a VR app from the Home turns the Home's input module off, and our cursor component then ends
            # itself cleanly, about four seconds after the app opened. Pressing Home is not needed for that, and on
            # this headset Home closes the VR app in front. So with a VR app in front, wait for the Home instead.
            try:vr_app=self._vr_app_in_front()
            except Exception:vr_app=None
            settled=not self.cursor and all([channel.wait_retired(8 if vr_app else 1.5) for channel in self.retired_cursors])
            if settled:self.report['cursor_ended_by_home']=True
            # RETIRED confirms the cursor ended, but a paused Home cannot process CLOSE either.
            if vr_app:
                self.report['home_key_not_pressed_over']=vr_app
                for channel in self.retired_cursors+([self.cursor] if self.cursor else []):channel.left_to_home=True
            elif not settled:
                try:resume_game=self._activate_home(settle=True)
                except Exception as exc:errors.append(str(exc))
        if self.cursor:
            try:self.cursor.close()
            except Exception as exc:errors.append(str(exc))
            finally:self.cursor=None
        try:self._close_retired()
        except Exception as exc:errors.append(str(exc))
        if self.home_widget:
            try:self.home_widget.close()
            except Exception as exc:errors.append(str(exc))
        if resume_game:
            try:
                self.shell('input','keyevent','3')
                self.report['return_to_game_requested_after_cursor_cleanup']=True
            except Exception as exc:errors.append('Return to game: '+str(exc))
        for thread in video_threads:
            thread.join(timeout=20)
            if thread.is_alive():
                video_errors.append('Native preview shutdown timed out.')
        errors.extend(video_errors)
        if errors:raise RuntimeError('; '.join(errors))

    def _after_input_restore(self):
        failures = []
        if self.home_widget and self.home_widget.home_pid:
            pid = self.home_widget.home_pid
            self.attachments.setdefault((HOME,pid), {'package':HOME,'pid':pid,'method':'own-widget'})
        for record in self.attachments.values():
            package, pid = record['package'], record['pid']
            if self.shell('pidof', package, check=False) != pid:
                record['closed_process'] = True
                continue
            if package == HOME:
                try:
                    record['restored_ack'] = self.home_widget.finish_ack()
                    record['restored'] = True
                except Exception as exc:
                    record['restored'] = False
                    failures.append(package + '/' + pid + ': ' + str(exc))
                continue
            from session import agent_log_settled
            log = agent_log_settled(lambda: self.adb_run('logcat', '-d', '--pid=' + pid, '-s', 'PFDM_STANDALONE:I', timeout=8))
            record['restored'] = agent_restored(log)
            (self.output / ('bridge-' + pid + '.log')).write_text(log, encoding='utf-8')
            if not record['restored']: failures.append(package + '/' + pid)
        self.report['attached_processes'] = list(self.attachments.values())
        if failures: raise RuntimeError('Input restoration unconfirmed: ' + ', '.join(failures))
