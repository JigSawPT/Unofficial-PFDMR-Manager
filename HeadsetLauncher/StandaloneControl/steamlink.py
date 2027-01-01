"""Connect the headset to the PC through Steam Link, with one automatic retry.

Import is inert. `SteamLinkConnection.start()` holds the headset owner in 6DoF,
opens the Steam Link app, presses Connect once and confirms that the headset
presents Steam Link, that SteamVR runs on the PC and that SteamVR's own log shows
the headset attached to that SteamVR (steamvr_headset.py). It never touches a SteamVR
or a Steam Link instance that existed before it started. `close()` ends only
what it opened and restores the owner baseline.

Command line (used by the launcher):
    python steamlink.py --execute --stop-file <file> --run-folder <folder> [--emulated-controllers] [--sharper-picture]

With --emulated-controllers the connection also registers our SteamVR controller
driver for its own lifetime and opens a small window where this PC's mouse and
keyboard act as the two controllers (see emulated_controllers.py and pcvr_pad.py).

With --sharper-picture (Steam Link only) SteamVR's stream settings take the sharper
profile 8M for the connection's lifetime and go back at the end (see stream_picture.py).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from app_catalog import app_label, close_window_app, stop_app_and_clear_tasks
from pcvr_state import front_app
from session import ROOT, NO_WINDOW, Session, utc, write_reservation
from tracking import TRACKING_3DOF, app_layer_ready, ensure_6dof, presented_client, tracking_mode

PACKAGE = 'com.valvesoftware.steamlinkvr'
COMPONENT = PACKAGE + '/com.valvesoftware.steamlink.SteamLink'
HOME = 'com.yvr.spatialhome/com.yvr.launchersdk.UnityPlayerActivity'
VR_PROCESSES = ('vrmonitor.exe', 'vrserver.exe', 'vrcompositor.exe')


def steamlink_display(activities):
    """The one secondary Android display whose top activity is Steam Link."""
    displays = []
    head = activities.split('\nActivityTaskSupervisor state:', 1)[0]
    for block in re.split(r'(?m)(?=^Display #\d+ \(activities)', head):
        number = re.match(r'Display #(\d+) \(activities', block)
        if number and re.search(r'topResumedActivity=ActivityRecord\{[^\n]+ u0 ' + re.escape(PACKAGE) + '/', block):
            displays.append(int(number[1]))
    return displays[0] if len(displays) == 1 and displays[0] != 0 else None


HEADSET_ENDED = 'The headset stopped answering'
STEAMVR_RUNNING = ('SteamVR is already running on this PC. Press the "Close SteamVR" button in this window, or close it yourself, '
                   'then press the "Connect" button again. Nothing was changed.')
RENDERED_EVENT = '[SceneStream] Stream was rendered, transitioning to STREAM_SCENE_STATE_STREAMING'
VRLINK = PACKAGE + '/com.valvesoftware.steamlink.VRLink'


ENDED_READINGS = 4
GAVE_UP_EVENT = '[SceneStream] Timeout exceeded, transitioning to STREAM_SCENE_STATE_STREAM_SPINNER'


def ended_without_video(log):
    """True when no picture can be expected any more from this Steam Link's VR session: since it was ready it gave up waiting for
    the first one, or stopped, and showed none. In 209 starts on our headset the picture never came after it gave up (17 times)."""
    since = (log or '').rpartition('Session transition to XR_SESSION_STATE_READY')
    if not since[1] or RENDERED_EVENT in (log or ''):
        return False
    return GAVE_UP_EVENT in since[2] or 'Session transition to XR_SESSION_STATE_STOPPING' in since[2]


def shown_then_left(log, runtime='', pid=None):
    """True when this Steam Link process showed its scene for this Connect and since then has only gone to the
    background: no XR session in front again without a new scene, and no end of its XR session.

    Example: the person saw SteamVR and pressed the
    Home button. Steam Link paused its stream ('Began unfocusing', 'Shutdown start', then STOPPING and IDLE), and the
    Connect, which wanted the picture at the very moment it looked, closed a working link for a retry.

    A scene counts as shown when it was rendered while the client's XR session was FOCUSED, or, as the Connect already
    accepts at one moment (the client's log can stop at READY while it shows the picture), while
    the VR runtime's last focus move before it was to this process (both logs carry the headset's time; e.g. the client logged
    IDLE, READY, the scene, then VISIBLE only when the Home came). After that, the client going
    to VISIBLE, SYNCHRONIZED, STOPPING or IDLE, or 'Began unfocusing', is the background. Back in front (READY or
    FOCUSED again) only a new scene counts, as before: the person is looking and must see video.

    After READY, a session coming up again logs SYNCHRONIZED and VISIBLE before
    FOCUSED (in the same millisecond on the headset); until FOCUSED or a new scene they are not a trip to the background."""
    stamp = re.compile(r'^\s*(\d\d-\d\d \d\d:\d\d:\d\d\.\d+)')
    events = []
    for order, line in enumerate((log or '').splitlines()):
        found = stamp.match(line)
        moved = re.search(r'Session transition to XR_SESSION_STATE_([A-Z_]+)', line)
        kind = (('state', moved[1]) if moved else ('unfocus', None) if '[SceneStream] Began unfocusing' in line
                else ('render', None) if RENDERED_EVENT in line else None)
        if kind:
            events.append([found[1] if found else None, 0, order, *kind])
    focus = []
    for order, line in enumerate((runtime or '').splitlines()):
        found, moved = stamp.match(line), re.search(r'Update focus \[(\d+) -> (\d+)\]', line)
        if moved:
            focus.append([found[1] if found else None, 1, order, 'focus', str(pid) == moved[2]])
    # The runtime's moves can be placed among the client's events only when every line carries the headset's time.
    if focus and pid is not None and all(item[0] for item in events + focus):
        events += focus
        if any(item[0].startswith('12-') for item in events) and any(item[0].startswith('01-') for item in events):
            for item in events:   # a Connect across New Year's Eve
                item[0] = ('1' if item[0].startswith('01-') else '0') + item[0]
        events.sort(key=lambda item: (item[0], item[1], item[2]))
    state, unfocusing, runtime_here, shown, away, back_shown = None, False, False, False, False, False
    coming_up = False                                # after READY, until FOCUSED or a scene: a session starting
    for _, _, _, kind, value in events:
        if kind == 'focus':
            runtime_here = value
        elif kind == 'unfocus':
            unfocusing = True
            away = away or shown
        elif kind == 'state':
            if coming_up and value in ('VISIBLE', 'SYNCHRONIZED'):
                pass                                 # the new session coming up, not a trip to the Home
            elif shown and value in ('VISIBLE', 'SYNCHRONIZED', 'STOPPING', 'IDLE'):
                away = True
            elif shown and away and value in ('READY', 'FOCUSED'):
                away, back_shown = False, False      # in front again: wait for a new scene
            state = value
            coming_up = value == 'READY' or (coming_up and value in ('VISIBLE', 'SYNCHRONIZED'))
            if value == 'FOCUSED':
                unfocusing = False
        elif not unfocusing and (state == 'FOCUSED' or (runtime_here and state in ('READY', 'SYNCHRONIZED', 'VISIBLE'))):
            shown = back_shown = True
            coming_up = False
    if not shown or state in ('EXITING', 'LOSS_PENDING'):
        return False
    return away or back_shown


def vr_on_primary(activities):
    """True when Steam Link's VR activity is the top resumed activity of the headset's own display (0)."""
    block = re.search(r'(?ms)^Display #0 \(activities[^\n]*\n(.*?)(?=^Display #|^ActivityTaskSupervisor state:|\Z)', activities or '')
    return bool(block and re.search(r'topResumedActivity=ActivityRecord\{[^\n]+ u0 ' + re.escape(VRLINK) + r' t\d+', block[1]))


SYSTEM_PREFIXES = ('com.yvr.', 'com.android.', 'android')


LIST_FAILED_TEXT = 'Windows did not list the programs running on this PC just now.'


def pc_processes(names):
    """The PC's processes with these names. A listing that failed is an error, never an empty list: 'nothing is running'
    and 'I could not look' must not be told apart by whoever decides what to close."""
    command = ("Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {$_.Name -in @(" +
               ','.join("'" + name + "'" for name in names) +
               ")} | ForEach-Object {[pscustomobject]@{ProcessId=$_.ProcessId;Name=$_.Name;"
               "Created=$_.CreationDate.ToUniversalTime().ToFileTimeUtc()}} | ConvertTo-Json -Compress")
    try:
        ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
        result = subprocess.run([ps, '-NoProfile', '-Command', command],
                                capture_output=True, text=True, errors='replace', creationflags=NO_WINDOW, timeout=30)
    except (subprocess.TimeoutExpired, OSError):
        # A PC so busy that Windows does not answer within 30 s, or no PowerShell: the window says it in words. Left alone, the
        # error carried the whole PowerShell command line into "PC VR was not started. ...".
        raise RuntimeError(LIST_FAILED_TEXT) from None
    if result.returncode:
        raise RuntimeError(LIST_FAILED_TEXT)
    if not (result.stdout or '').strip():
        return []
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError(LIST_FAILED_TEXT) from None
    data = data if isinstance(data, list) else [data]
    if not all(isinstance(item, dict) and {'ProcessId', 'Name', 'Created'} <= set(item) for item in data):
        raise RuntimeError(LIST_FAILED_TEXT)
    return data


def stop_pc_process(item):
    """Let the owned VR monitor request Quit All before its server and compositor exit."""
    name = item['Name']
    if name not in VR_PROCESSES:
        raise ValueError('Unexpected SteamVR process.')
    pid, created = int(item['ProcessId']), int(item['Created'])
    command = (
        f"$p=Get-Process -Id {pid} -ErrorAction SilentlyContinue; if(-not $p){{exit 0}}; "
        f"if($p.ProcessName -ne '{name[:-4]}' -or ($p.StartTime.ToUniversalTime().ToFileTimeUtc() - {created}) -notin (0..9)){{exit 0}}; "
        "try {[void]$p.Handle; if($p.HasExited){exit 0}; "
    )
    if name == 'vrmonitor.exe':
        command += "if(@(Get-Process vrmonitor -ErrorAction SilentlyContinue).Count -ne 1){exit 2}; Start-Process 'vrmonitor://quit' -WindowStyle Hidden; if(-not $p.WaitForExit(15000)){exit 3}; "
    else:
        command += "if(-not $p.WaitForExit(5000)){exit 3}; "
    command += "} catch {if(-not $p.HasExited){throw}} finally {$p.Dispose()}"
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([ps, '-NoProfile', '-Command', command], capture_output=True,
                            creationflags=NO_WINDOW, timeout=25)
    if result.returncode:
        raise RuntimeError(f'{name} did not confirm a clean SteamVR shutdown (code {result.returncode}).')


class ConnectionCancelled(Exception):
    """The user pressed Disconnect while this connection was opening."""


def internal_display_power_mode(dump):
    """Return the SurfaceFlinger powerMode (e.g. 'On', 'Off') of the headset's internal display, or None."""
    if not dump:
        return None
    for block in re.split(r'(?m)^(?=Display |Virtual Display )', dump):
        if 'connectionType=Internal' in block:
            m = re.search(r'(?m)^\s*powerMode=(\w+)\s*$', block)
            return m.group(1) if m else None
    return None


def _display_is_off(mode):
    return mode is not None and mode.lower() in ('off', 'doze', 'dozesuspend')


class SteamLinkConnection:
    # virtualdesktop.py reuses this lifecycle with its own values and checks.
    package = PACKAGE
    component = COMPONENT
    name = 'Steam Link'
    report_file = 'steamlink.json'
    reservation_note = 'Steam Link connection: owner in 6DoF, own Steam Link app and own SteamVR only.'
    # Shown only after SteamVR's own log confirmed the headset for this connection's SteamVR.
    connected_detail = 'Steam Link is connected. SteamVR is running with the headset.'
    # Where to look after every try failed; Virtual Desktop has nothing of the kind.
    failed_help = ' Press the "Check Steam Link" button in PC VR Direct: it shows what is missing and can fix it.'
    no_headset = 'SteamVR started on this PC but did not get the headset.'
    not_installed = ('Steam Link is not installed on the headset. In the main window, under Apps on the headset, press '
                     'Update Steam Link: it installs the one that comes with SteamVR. Then press the "Connect" button again. '
                     'Nothing was changed.')
    # Not one of the optional fixes (workarounds.py): a check that Connected is true for this Connect, so it has no switch.
    no_video = 'SteamVR has the headset, but Steam Link did not confirm video for this connection.'
    repeats = ('retry', 'second retry')   # see start(): the Steam Link client's own start race
    starts_steamvr = False   # Steam Link starts SteamVR itself; Virtual Desktop can be asked to (virtualdesktop.py)
    headset_wait_seconds = 60
    home_restart_wait_seconds = 60   # covers Default (~12-20 s) and Eco (~37 s) without stalling >2.5 min
    # Short messages inside the headset for whoever waits there for PC VR (Steam Link only).
    connecting_notice = 'Connecting to the PC…'
    # No "connected" message in the headset: the person already sees they are inside SteamVR;
    # the connected text stays in the PC window only.
    failed_notice = 'Could not connect. Check Steam on the PC.'
    # Steam Link closed in the headset ends this connection, so SteamVR closes too and the
    # next opening meets a new SteamVR (connecting again to the same SteamVR is what restarted the headset).
    app_check_seconds = 5
    picture_check_seconds = 15   # how often the connection reads whether the headset shows the picture (pcvr_state.py)
    # pcvr_lost_tracking_watch (off at first): how often the connection looks for a stuck
    # Lost Tracking card while it connects and runs. The card can take the front from
    # Steam Link within a second of showing, and SteamVR quits 30 s after the link goes inactive, so the card itself
    # (not only a BoundaryPause) is cleared once it has stayed tracking_card_seconds, and a card seen younger is looked
    # at again the moment it is due. In the headset logs examined no card cleared by itself between 0.1 s and
    # 20 s; the ones that went away alone did so with the headset sleeping or taken off.
    tracking_watch_seconds = 5
    tracking_card_seconds = 5.0
    # After a repair the watch waits as long as a Motion controllers session does (live_session TRACKING_REPAIR_COOLDOWN_SECONDS),
    # and stops for this connection after three repairs that did not clear the card.
    tracking_repair_pause_seconds = 30
    tracking_repair_attempts = 3
    closed_in_headset = ('Steam Link was closed in the headset. PC VR stopped and SteamVR and the game were closed, '
                         'because connecting to them again could restart the headset.')
    # Steam Link closing at the Home is fine, losing the game is not. With the tracking
    # permissions declared, reconnecting to the same SteamVR was safe (3 of 3 with a game running, Steam Link 5002627).
    reopen_detail = 'Steam Link was closed in the headset. Open it again there to go on with the game.'
    # With the keep-open fix off (or SteamVR's setting not written): SteamVR quits by itself 30 seconds after Steam Link leaves.
    reopen_detail_short = ('Steam Link was closed in the headset. Open it again there within 30 seconds to go on with the game; '
                           'SteamVR can close after that.')
    # The headset stopped answering (Wi-Fi gone, restarted, switched off) or its battery got too hot: the connection ends, but
    # SteamVR and the game stay on the PC.
    headset_lost_detail = ('The connection to the headset ended. SteamVR and your game were left open on this PC: open {name} '
                           'in the headset to go on, or press the "Close SteamVR" button when you are done.')
    steamvr_closed = 'SteamVR closed on this PC. {name} was closed and the headset is back as it was.'

    def __init__(self, *, seconds=0, status=None, session=None, processes=pc_processes, stop_process=stop_pc_process,
                 sleep=time.sleep, controllers=None, headset=None, stop_requested=None, picture=None):
        self.s = session or Session('home', bridge=False, seconds=seconds or 1800)
        self.seconds = seconds
        self.diagnostic = self.package == PACKAGE and os.environ.get('PFDM_STEAMLINK_DIAGNOSTIC') == '1'
        self.status = status or (lambda phase, detail='': None)
        self.processes, self.stop_process, self.sleep = processes, stop_process, sleep
        self.stop_requested = stop_requested
        self.controllers = controllers      # optional emulated_controllers.EmulatedControllers
        self.picture = picture              # optional stream_picture.SharperPicture
        if headset is None:
            from steamvr_headset import SteamVrHeadset
            headset = SteamVrHeadset()
        self.headset = headset              # steamvr_headset.SteamVrHeadset: reads SteamVR's own log
        self.owner = None
        self.panels_off = None
        self.wifi_holder = None
        self.box_holder = None
        self.owner_log = None
        self.opened = False
        self.reserved = False
        self.closed = False
        self._attempt = None          # (this attempt, how many are allowed) while the connection is being made
        self.report = {'attempts': []}
        self._app_checked = None
        self._app_pid = None          # the Steam Link process this connection last saw
        self._tracking_watch_at = None
        self._tracking_watch_thread = None
        self._tracking_watch_failed = 0
        self._tracking_watch_armed = False   # The watch may look from the first 6DoF check on, before Steam Link runs
        self._tracking_lock = threading.RLock()   # the start's own tracking steps and the watch's repair, one at a time
        self._tracking_quiet = 0              # > 0 while the start switches tracking or restarts the Home itself
        self._save_lock = threading.RLock()
        self._waiting_reopen = False  # Steam Link closed in the headset; SteamVR and the game wait for it
        self._keep_pc = False         # The headset side ended by itself: close() leaves SteamVR and the game open
        self._steamvr_watched = False  # True once this connection's own vrserver.exe was confirmed running
        self.keeper = None
        self.on_picture = None          # called with each reading of whether the headset shows the picture (pcvr_state.py)
        self.headset_picture = None     # the last reading
        self._picture_memory = {}
        self._picture_at = None
        self._picture_thread = None
        self._picture_missed = 0
        # Serialize SteamVR restart and display changes with connection cleanup.
        self.busy = threading.Lock()

    def attempt_info(self):
        """{'attempt': n, 'attempts': total} while the connection is being made, for the status the window reads; else {}.
        The window counts the wait itself: no time left is guessed here."""
        return {'attempt': self._attempt[0], 'attempts': self._attempt[1]} if self._attempt else {}

    def _notice(self, text):
        """A short message in the headset; it never stops the connection."""
        if self.package != PACKAGE:
            return
        try:
            from headset_notice import show
            show(self.s, text)
            self.report.setdefault('headset_notices', []).append(text)
        except Exception as exc:
            self.report.setdefault('headset_notice_errors', []).append(str(exc)[:200])

    def _check_start(self):
        if self.stop_requested and self.stop_requested():
            raise ConnectionCancelled()

    def _startup_sleep(self, seconds):
        if self.stop_requested is None:
            self.sleep(seconds)
            self._watch_tracking()
            return
        self._check_start()
        while seconds > 0:
            interval = min(seconds, .25)
            self.sleep(interval)
            seconds -= interval
            self._check_start()
        self._watch_tracking()

    def _tracking_kept(self):
        """While the start checks tracking itself or restarts the Home, the Lost Tracking watch neither looks nor repairs."""
        from contextlib import contextmanager

        @contextmanager
        def kept():
            with self._tracking_lock:
                self._tracking_quiet += 1
                try:
                    yield
                finally:
                    self._tracking_quiet -= 1
        return kept()

    def _wait_start(self, predicate, seconds, message):
        def poll():
            self._check_start()
            return predicate()
        return self.s._wait(poll, seconds, message)

    def _own_vr(self):
        before = {(item['ProcessId'], item['Created']) for item in self.report.get('pc_vr_before', [])}
        return [item for item in self.processes(VR_PROCESSES) if (item['ProcessId'], item['Created']) not in before]

    def _single_task(self, display, dump, component):
        """Find a task containing just the specified Steam Link activity."""
        blocks = re.split(r'(?m)^Display #(\d+) \(activities from top to bottom\):', dump)
        for screen, tree in zip(blocks[1::2], blocks[2::2]):
            if int(screen) != display:
                continue
            for task in re.split(r'(?m)(?=^  \* Task\{)', tree):
                header = re.match(r'  \* Task\{[^\n]*? #(\d+) type=standard A=\d+:'
                                  + re.escape(PACKAGE) + r' U=0 [^\n]*?sz=1\}', task)
                if header is None:
                    continue
                task_id = header[1]
                activities = re.findall(r'(?m)^\s+\* Hist\s+#\d+: ActivityRecord\{([^}]+)\}', task)
                if len(activities) == 1 and re.search(
                        r'\bu0 ' + re.escape(component)
                        + r' t' + task_id + r'\b', activities[0]):
                    return task_id
        return None

    def _misplaced_vr_task(self, display, dump=None):
        if dump is None:
            dump = self.s.shell('dumpsys', 'activity', 'activities')
        return self._single_task(display, dump, PACKAGE + '/com.valvesoftware.steamlink.VRLink')

    def _prepare_chooser(self, display, attempt):
        # A permission activity opened by VRLink can drag its entire task back
        # to the chooser display. Put our single chooser on display 0 first.
        tree = self.s.shell('dumpsys', 'activity', 'activities')
        def resumed_task(number, activities):
            header = 'Display #' + str(number) + ' (activities from top to bottom):'
            block = activities.partition(header)[2].split('Display #', 1)[0].split('ActivityTaskSupervisor state:', 1)[0]
            match = re.search(r'topResumedActivity=ActivityRecord\{[^\n}]+ u0 ' + re.escape(self.component)
                              + r' t(\d+)\}', block)
            return match[1] if match else None

        task = resumed_task(display, tree)
        if task is None:
            return None
        if self._single_task(display, tree, self.component) != task:
            return display
        if not self._fix('steamlink_move_task'):
            # Switched off: Connect presses Enter on the chooser's own display, as before this repair existed.
            return display
        record = {'task': task, 'from': display, 'to': 0}
        attempt['chooser_display_restore'] = record
        record['reply'] = self.s.shell('am', 'display', 'move-stack', task, '0', check=False)
        for poll in range(8):
            tree = self.s.shell('dumpsys', 'activity', 'activities')
            if resumed_task(0, tree) == task:
                # ActivityTaskManager may report the chooser resumed while
                # InputDispatcher has already removed its focused window.
                focus = self.s.shell('dumpsys', 'input')
                windows = focus.partition('  FocusedWindows:')[2].split('  FocusRequests:', 1)[0]
                if re.search(r"(?m)^    displayId=0, name='[^'\n]* "
                             + re.escape(self.component) + r"'$", windows):
                    # InputDispatcher can name this window while its own ViewRoot
                    # still drops Enter. Use the same refocus path.
                    client = self.s.shell('dumpsys', 'activity', self.component, check=False)
                    flags = re.findall(r'(?m)^\s*mHasWindowFocus=(true|false)\b', client)
                    record['client_focus'] = flags == ['true'] if flags else None
                    if record['client_focus'] is not False:
                        record['confirmed'] = True
                        record['input_focus'] = True
                        return 0
                # A delayed move can miss poll 2 on every retry. Refocus this task once,
                # leaving a poll to confirm both focus and task before sending Enter.
                if 2 <= poll < 7 and 'refocus_reply' not in record and self._single_task(0, tree, self.component) == task:
                    record['refocus_reply'] = self.s.shell(
                        'am', 'start', '--display', '0', '--task', task, '--activity-single-top',
                        '--activity-reorder-to-front', '-n', self.component, check=False)
            self._startup_sleep(.2)
        record['confirmed'] = False
        if resumed_task(display, tree) == task:
            return display
        return None

    def _device_time(self):
        stamp = self.s.shell('date', '+%s.%N')
        if not re.fullmatch(r'[0-9]{10}[.][0-9]+', stamp):
            raise RuntimeError('Could not timestamp the headset startup.')
        return stamp

    def _wait_for_home_drawer(self, attempt):
        # On a cold Home, Android can acknowledge the launch before its 2D
        # panel host can deliver it. The drawer logs readiness in its own PID.
        home = HOME.split('/')[0]
        pid = self.s.shell('pidof', home, check=False)
        if not pid.isdecimal():
            return
        age = self.s.shell('ps', '-p', pid, '-o', 'ETIME', check=False).strip().splitlines()
        if not age:
            return
        elapsed = re.fullmatch(r'(\d{1,2}):(\d{2})', age[-1].strip())
        if not elapsed or int(elapsed[1]) != 0:
            return
        for _ in range(60 - int(elapsed[2])):
            out = self.s.shell('logcat', '-d', '--pid=' + pid, '-s', 'YUnity:I')
            if 'app drawer init completed' in out:
                attempt['home_drawer'] = 'ready'
                return
            if self.s.shell('pidof', home, check=False) != pid:
                break
            self._startup_sleep(1)
        attempt['home_drawer'] = 'readiness not confirmed'

    def _client_stream(self, since, record):
        """True when this Connect's Steam Link shows its video now, or showed it with focus and only went to the
        background since (shown_then_left). since=None reads this attempt's own Steam Link process from its start,
        for a Steam Link that left its list of PCs without this Connect's Enter."""
        from steamlink_guard import newest_pid
        pid = newest_pid(self.s.shell('pidof', PACKAGE, check=False))
        window = ('-T', since) if since else ()
        log = (self.s.shell('logcat', '-d', *window, '--pid=' + pid, '-s', 'steamlinkvr:I')
               if pid.isdecimal() else '')
        states = re.findall(r'Session transition to XR_SESSION_STATE_([A-Z_]+)', log)
        record['openxr_state'] = states[-1] if states else None
        record['app_pid'] = int(pid) if pid.isdecimal() else None
        # The spinner logs a separate render event. A scene frame from before the
        # latest loss of focus or OpenXR stop does not confirm the current stream.
        # Nor one from before the XR session went to IDLE or READY (a new session) or
        # EXITING or LOSS_PENDING (its end). VISIBLE alone does not count: after a quick trip to the Home Steam Link goes
        # back to FOCUSED and keeps streaming without logging a new scene (seen in real logs).
        rendered = RENDERED_EVENT
        events = re.findall(re.escape(rendered) + r'|\[SceneStream\] Began unfocusing'
                            r'|Session transition to XR_SESSION_STATE_(?:STOPPING|IDLE|READY|EXITING|LOSS_PENDING)', log)
        record['video_rendered'] = bool(events and events[-1] == rendered)
        # ...but a scene shown with focus for this Connect, followed only by a trip to the Home, is a working link
        # (the same process, still running, with no focus since): that case lacked a new scene.
        # Error 450. The socket creation log is sometimes
        # missing. Use both stages of the client's failure for this Connect.
        spinner = '[SceneStream] StreamBehavior_Spinner timeout exceeded for rendering a valid frame'
        record['video_start_timeout'] = (
            '[SceneStream] StreamBehavior_Loading timeout info: 0 0' in log.partition(spinner)[2]
            and 'PEERED: true' not in log and 'SVLDataLinkTransferUDP::SetPeer' not in log and rendered not in log)
        # Steam Link can show the picture with its own log stopped at READY.
        # The VR runtime's last focus move since this Connect, to this Steam Link, says the same as FOCUSED would.
        runtime = self.s.shell('logcat', '-d', *window, '-s', 'ClientMgr:I') if pid.isdecimal() else ''
        moves = re.findall(r'Update focus \[(\d+) -> (\d+)\]', runtime or '')
        record['runtime_focus'] = bool(moves and moves[-1][1] == pid)
        record['video_established'] = bool(pid.isdecimal() and shown_then_left(log, runtime, pid))
        record['ended_without_video'] = ended_without_video(log)
        showing_now = record['video_rendered'] and (record['openxr_state'] == 'FOCUSED' or record['runtime_focus'])
        return showing_now or record['video_established']

    def _vr_reached(self, attempt, activities=None):
        """Steam Link left its list of PCs without this Connect's Enter: someone pressed Connect in the headset, or Steam Link
        went on by itself (VRLink and SteamVR were already streaming before the Manager found the list).
        True when its VR activity is in front on display 0, or this attempt's own Steam Link process started its XR session.
        Nothing is pressed then: a second Enter on a Steam Link already in VR is not needed and its effect is unknown."""
        if activities is None:
            activities = self.s.shell('dumpsys', 'activity', 'activities')
        reached = vr_on_primary(activities)
        if not reached:
            from steamlink_guard import newest_pid
            pid = newest_pid(self.s.shell('pidof', PACKAGE, check=False))
            if pid.isdecimal():
                log = self.s.shell('logcat', '-d', '--pid=' + pid, '-s', 'steamlinkvr:I')
                reached = 'Session transition to XR_SESSION_STATE_' in log
        if reached:
            attempt['chooser_skipped'] = True
        return reached

    def _retry_available(self):
        return bool(self._attempt and self._attempt[0] < self._attempt[1])

    ended_message = 'Steam Link gave up before the first picture came.'
    video_timeout_message = 'Steam Link timed out without a video connection. SteamVR did not detect the headset.'

    def _connect_once(self, label):
        s = self.s
        attempt = {'label': label, 'utc': utc()}
        self.report['attempts'].append(attempt)
        self._wait_for_home_drawer(attempt)
        self._check_start()
        # Answer Steam Link's start-up permission request first: shown in VR it can take the headset down.
        from steamlink_guard import answer_permissions
        try:
            attempt['permissions_granted'] = (answer_permissions(s.shell) if self._fix('steamlink_answer_permissions')
                                              else 'switched off')
        except Exception as exc:
            attempt['permissions_granted'] = 'not read: ' + str(exc)[:200]
        # Match a launch from Android's app grid. The Home manager creates the
        # chooser's secondary display in response to the launcher intent.
        attempt['launch'] = s.shell('am', 'start', '-a', 'android.intent.action.MAIN',
                                    '-c', 'android.intent.category.LAUNCHER', '-f', '0x10200000',
                                    '-n', self.component)
        self.opened = True
        display = None
        tree = ''
        for _ in range(25):
            self._startup_sleep(1)
            tree = s.shell('dumpsys', 'activity', 'activities')
            display = steamlink_display(tree)
            if display is not None or vr_on_primary(tree):
                break
        attempt['display'] = display
        if display is None:
            if self._vr_reached(attempt, tree):
                # Already in VR without our Enter: watch this link as any other, from the process's start.
                return self._watch_link(attempt, None, None)
            attempt['result'] = 'The Steam Link window did not appear on its own display.'
            return False
        # The window exists before its PC list is ready: an Enter sent in the first
        # second was ignored, one sent 7 s after launch connected.
        self._startup_sleep(6)
        # One Enter on the window's own display presses Connect on the selected PC.
        input_display = self._prepare_chooser(display, attempt)
        if input_display is None:
            if self._vr_reached(attempt):
                # Connect was pressed in the headset while the Manager waited: no second Enter.
                return self._watch_link(attempt, None, display)
            attempt['result'] = 'Steam Link chooser focus changed before Connect.'
            return False
        since = self._device_time()
        self._check_start()
        s.shell('input', '-d', str(input_display), 'keyevent', '66')
        return self._watch_link(attempt, since, display)

    def _watch_link(self, attempt, since, display):
        """After Connect: wait for SteamVR to have the headset and Steam Link to show video. since is the headset time just
        before this Connect's Enter, or None when Steam Link went to VR without it (read its process from its start)."""
        s = self.s
        if self._attempt:
            # Keep the attempt's phase so the window continues its elapsed time.
            self.status('connecting' if self._attempt[0] == 1 else 'recovering',
                        'Waiting for SteamVR to detect the headset and Steam Link to show video.')
        move_attempted = False
        server = []
        seen_server = None
        server_gone = 0
        ended = 0
        for _ in range(20):
            self._startup_sleep(2)
            self._client_stream(since, attempt)
            state = attempt['openxr_state']
            tree = s.shell('dumpsys', 'activity', 'activities')
            primary = re.search(r'(?ms)^Display #0 \(activities[^\n]*\n(.*?)(?=^Display #|^ActivityTaskSupervisor state:|\Z)', tree)
            resumed = bool(primary and re.search(r'topResumedActivity=ActivityRecord\{[^\n]+ u0 '
                                                 + re.escape(PACKAGE + '/com.valvesoftware.steamlink.VRLink') + r' t\d+', primary[1]))
            attempt['vr_resumed_on_primary'] = resumed
            # A connection that already shows the picture is not repeated: FOCUSED, or the picture of this
            # Connect with the runtime's focus on this Steam Link.
            showing = state == 'FOCUSED' or (attempt['video_rendered'] and attempt['runtime_focus'])
            presented = PACKAGE if showing and resumed else None
            server = [item for item in self._own_vr() if item['Name'] == 'vrserver.exe']
            if server:
                seen_server = server[0]
                server_gone = 0
            elif seen_server is not None:
                server_gone += 1
            attempt.update(presented=presented, pc_vrserver=bool(server))
            if server and not presented and attempt.get('video_start_timeout') and self._retry_available():
                answer = self.headset.check(server[0])
                if answer['state'] == 'failed':
                    attempt.update(steamvr_headset=answer, retry_video_timeout=True, result=self.video_timeout_message)
                    return False
            # Steam Link waits about four seconds for the first picture. On the first Connect after this PC starts, SteamVR and
            # the video encoder can take longer; with error 450 it never comes. Waiting on was 80 seconds of nothing.
            # Four readings in a row, so a session on its way back is left alone.
            ended = ended + 1 if attempt['ended_without_video'] and not presented and not attempt['video_established'] else 0
            if ended >= ENDED_READINGS and self._retry_available():
                if server:
                    attempt['steamvr_headset'] = self.headset.check(server[0])
                attempt['result'] = self.ended_message
                return False
            if (server and presented is None and display is not None and not move_attempted
                    and not attempt['video_established'] and self._fix('steamlink_move_task')):
                # The Android window manager sometimes moves VRLink from display 0
                # back onto its 2D chooser display as the chooser finishes.
                task = self._misplaced_vr_task(display, tree)
                if task is not None:
                    move_attempted = True
                    reply = s.shell('am', 'display', 'move-stack', task, '0', check=False)
                    attempt['vr_display_restore'] = {'task': task, 'from': display, 'to': 0, 'reply': reply}
            if server and (presented == PACKAGE or attempt['video_established']):
                # Presented now, or shown with focus for this Connect and then only left for the Home.
                # SteamVR can keep a prior attachment for the same vrserver PID.
                # Require the Android client to render a scene for this Connect as well.
                if not self.wait_for_headset(attempt, lambda: self._client_stream(since, attempt), seen_server=seen_server):
                    if attempt.get('retry_video_timeout'):
                        attempt['result'] = self.video_timeout_message
                    elif attempt.get('ended_early'):
                        attempt['result'] = self.ended_message
                    elif attempt.get('pc_vrserver_exited'):
                        attempt['result'] = ('SteamVR started on this PC and then closed before Steam Link connected. '
                                             + attempt['steamvr_headset']['reason'])
                    else:
                        attached = attempt['steamvr_headset']['state'] == 'attached'
                        attempt['result'] = self.no_video if attached else self.no_headset
                    return False
                self._steamvr_watched = True
                attempt['result'] = 'connected'
                return True
            if seen_server is not None and server_gone >= 2:
                # SteamVR started for this attempt and already closed on its own; stop polling early and
                # inspect its vrserver.txt before recovery starts a fresh attempt.
                break
        if server:
            # Read this attempt's PID-matched log before recovery closes it and SteamVR rotates it.
            answer = self.headset.check(server[0])
            attempt['steamvr_headset'] = answer
            # A READY-only log can also be the no-picture case. Report the
            # missing attachment or video without denying the runtime's focus.
            if attempt['vr_resumed_on_primary'] and attempt['runtime_focus']:
                attempt['result'] = self.no_video if answer['state'] == 'attached' else self.no_headset
            else:
                attempt['result'] = 'The headset did not switch to Steam Link. ' + answer['reason']
        elif seen_server is not None:
            answer = self.headset.check(seen_server)
            attempt['steamvr_headset'] = answer
            attempt['pc_vrserver_exited'] = True
            attempt['result'] = 'SteamVR started on this PC and then closed before Steam Link connected. ' + answer['reason']
        else:
            attempt['result'] = ('The headset did not switch to Steam Link and SteamVR was not running on the PC. '
                                 'If this headset and this PC were never connected with Steam Link before, open Steam Link in '
                                 'the headset, choose this PC and pair it there once. Then press the "Connect" button again.')
        return False

    def wait_for_headset(self, record, stream_ready=None, seen_server=None):
        """Wait for the headset to attach and, if supplied, for the current client stream."""
        answer = {'state': 'waiting', 'line': None, 'reason': 'SteamVR is not running.'}
        confirmed = False
        last_server = seen_server
        server_gone = 0
        ended = 0
        for _ in range(max(1, self.headset_wait_seconds // 2)):
            server = [item for item in self._own_vr() if item['Name'] == 'vrserver.exe']
            if server:
                last_server = server[0]
                server_gone = 0
                answer = self.headset.check(server[0])
                if answer['state'] == 'failed' and stream_ready and self._retry_available():
                    stream_ready()
                    if record.get('video_start_timeout'):
                        record['retry_video_timeout'] = True
                        break
                if answer['state'] == 'attached' and (stream_ready is None or stream_ready()):
                    confirmed = True
                    break
                # As in _watch_link: no picture can be expected any more, several readings in a row.
                ended = ended + 1 if stream_ready and record.get('ended_without_video') and not record.get('video_established') else 0
                if ended >= ENDED_READINGS and self._retry_available():
                    record['ended_early'] = True
                    break
            elif last_server is not None:
                server_gone += 1
                # Allow a replacement PID on the next poll after two empty samples.
                if server_gone >= 3:
                    answer = self.headset.check(last_server)
                    record['pc_vrserver_exited'] = True
                    break
            self._startup_sleep(2)
        record['steamvr_headset'] = answer
        return confirmed

    def reconnect_after_restart(self):
        """After Restart SteamVR: Steam Link leaves its VR view when SteamVR closes, and the new SteamVR
        waits for a headset that never comes. Open Steam Link again and press Connect,
        as at the start; our new SteamVR is already running. True when the headset is in it."""
        self._stop_keeper()
        stop_app_and_clear_tasks(self.s, PACKAGE, own_clean_up=True)
        self._restart_home()
        connected = self._connect_once('after Restart SteamVR')
        if connected:
            self._start_keeper()
        return connected

    def _reset_for_retry(self):
        """Close only our Steam Link and our SteamVR, and bring Home back."""
        s = self.s
        stop_app_and_clear_tasks(s, PACKAGE, own_clean_up=True)
        for item in sorted(self._own_vr(), key=lambda entry: entry['Name'] != 'vrmonitor.exe'):
            self.stop_process(item)
        self._restart_home()

    def _restart_home(self):
        """After a failed attempt the Home app can stop opening new app windows
        (`am start` returned normally, no process appeared).
        Restarting only the Home app cleared it; the system starts it again."""
        with self._tracking_kept():
            self._restart_home_kept()

    def _restart_home_kept(self):
        s = self.s
        package = HOME.split('/')[0]
        # Never call the VR runtime dump during a cold Home start;
        # fail with a connection error if the headset timestamp cannot be read.
        since = self._device_time()
        before = s.shell('pidof', package, check=False)
        self._check_start()
        deadline = time.monotonic() + self.home_restart_wait_seconds
        s.shell('am', 'force-stop', package)
        for _ in range(20):
            self._startup_sleep(1)
            current = s.shell('pidof', package, check=False)
            if current.isdecimal() and current != before:
                break
        else:
            s.shell('am', 'start', '-n', HOME)
        record = {'before': before, 'after': s.shell('pidof', package, check=False)}
        self.report.setdefault('home_restarts', []).append(record)
        # A new Home process is not yet able to host an app window: an app started
        # too early never gets its window. Wait until either the runtime logs the NEW
        # Home process as visible (then let it settle 8 s), or the new Home PID logs
        # 'app drawer init completed' (needed when Lost Tracking or PRESENCE_REMOVED
        # hides Home focus), bounded by a wall-clock deadline.
        record['ready'] = False
        for _ in range(max(1, self.home_restart_wait_seconds // 2)):
            if time.monotonic() >= deadline:
                break
            self._startup_sleep(2)
            focus = s.shell('logcat', '-d', '-T', since, '-s', 'rruntimeservice:I')
            changes = re.findall(r'\[Focus\] com\.yvr\.spatialhome visible change\([01] -> ([01])\)', focus)
            live_pid = s.shell('pidof', package, check=False)
            if (not record['after'].isdecimal() or record['after'] == before) and live_pid.isdecimal() and live_pid != before:
                record['after'] = live_pid
            if record['after'].isdecimal() and live_pid == record['after']:
                if changes and changes[-1] == '1':
                    record['ready'] = True
                    record['ready_via'] = 'runtime_focus'
                    break
                drawer = s.shell('logcat', '-d', '--pid=' + record['after'], '-s', 'YUnity:I')
                if 'app drawer init completed' in drawer:
                    record['ready'] = True
                    record['ready_via'] = 'home_drawer'
                    break
            if time.monotonic() >= deadline:
                break
        if record.get('ready_via') == 'runtime_focus':
            self._startup_sleep(8)

    def _ensure_6dof(self, label):
        if self.diagnostic:
            configured = self.s.shell('settings', 'get', 'system', 'vr_tracking_enabled')
            self.report.setdefault('tracking', []).append({
                'label': label, 'configured': configured, 'runtime_dump': 'skipped'})
            if configured != '1':
                raise RuntimeError('The headset did not confirm the requested tracking setting.')
            return
        import session_options
        from tracking import TrackingUnavailable
        repair_lost = session_options.load().get('recover_lost_tracking', True)
        try:
            with (self._tracking_kept() if hasattr(self, '_tracking_lock') else nullcontext()):
                ensure_6dof(self.s, self.report, label, sleep=self._startup_sleep, repair_lost=repair_lost)
        except TrackingUnavailable as error:
            if error.record.get('reach_6dof') != 'switched off':
                raise
            # The fix that brings the headset to 6DoF is switched off; go on as the headset is, and say so.
            self.report['tracking_warning'] = TRACKING_3DOF

    def _vr_server_for_controllers(self):
        """The SteamVR server of this connection. Steam Link has started it by the time it is connected."""
        server = [item for item in self._own_vr() if item['Name'] == 'vrserver.exe']
        return server[0] if server else None

    def _listed(self, names):
        """The PC's processes with these names before anything is changed; when the list cannot be read the connection
        does not start, because 'nothing runs' would be a guess about what is the person's to keep."""
        try:
            return self.processes(names)
        except Exception as error:
            raise RuntimeError('PC VR was not started. ' + (str(error) or LIST_FAILED_TEXT) +
                               ' Nothing was changed. Try again in a moment.') from error

    def _check_pc(self):
        """Refuse to start, before anything is changed, when the PC is not ready."""
        if not self._listed(('steam.exe',)):
            raise RuntimeError('Steam is not running on this PC. Open Steam and sign in first.')
        self.report['pc_vr_before'] = self._listed(VR_PROCESSES)
        if self.report['pc_vr_before']:
            raise RuntimeError(STEAMVR_RUNNING)

    def _check_app(self):
        """Refuse at once when the app is not on the headset: opening it would wait, try again and end in a vague failure."""
        if 'package:' + self.package not in (self.s.shell('pm', 'list', 'packages', self.package) or '').split():
            raise RuntimeError(self.not_installed)

    def start(self):
        self._check_start()
        s = self.s
        s.identity()
        self._check_pc()
        if s.shell('pidof', self.package, check=False):
            # 'It was left untouched.' alone does not say how to go on. Someone
            # else's Steam Link is still never closed by the Manager.
            raise RuntimeError(self.name + ' is already open in the headset, so the Manager left it as it is. '
                               'Carry on there, or close it in the headset and press the "Connect" button again.')
        front = front_app(s.shell('dumpsys', 'activity', 'activities'))
        if front and front != self.package and not front.startswith(SYSTEM_PREFIXES):
            # A game left open in front (kept after a Motion controllers session) stopped
            # Steam Link from opening; the launch waited behind it and opened later, after this connection had ended.
            raise RuntimeError(app_label(front) + ' is open in the headset. Close it there, then press the "Connect" button again. '
                               'Nothing was changed.')
        self._check_app()
        self._check_start()
        s.output.mkdir(parents=True, exist_ok=False)
        write_reservation(s.reservation, {'sessao': s.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                                          'o_que_vai_mudar': self.reservation_note})
        self.reserved = True
        if hasattr(s, '_auto_recover_other_boot'):
            recovered = s._auto_recover_other_boot()
            if recovered is not None:
                self.report['auto_recovered_other_boot'] = recovered
        from box_discovery import start_if_requested
        self.box_holder = start_if_requested(s)
        from advanced_cli import remembered
        if remembered()['wifi'] == 'session_pcvr':
            from wifi_latency import ensure
            self.wifi_holder = ensure(s)
            self.report['wifi_low_latency'] = self.wifi_holder.report
        self.status('preparing', 'Waking the headset in 6DoF')
        self._check_start()
        self.owner_log = (s.output / 'owner.log').open('w', encoding='utf-8')
        import transport
        owner_flags = ['--pcvr'] + (['--no-runtime-dump'] if self.diagnostic else [])
        self.owner = subprocess.Popen(
            [sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'), '--execute', '--tracking', '1',
             '--seconds', str(self.seconds), '--parent-pid', str(os.getpid()), '--output', str(s.output / 'owner'), *owner_flags],
            stdout=self.owner_log, stderr=subprocess.STDOUT, env=transport.owner_env(s), creationflags=NO_WINDOW)
        def owner_ready():
            # Once the owner creates its directory, close() can deliver its stop request.
            if (s.output / 'owner').is_dir():
                self._check_start()
            return s._json(s.output / 'owner/ready.json')
        ready = s._wait(owner_ready, 20, 'The headset owner did not become ready.')
        self._check_start()
        self.report['owner_baseline'] = {key: ready['baseline'].get(key) for key in ('tracking', 'sensor', 'boot')}
        self._ensure_6dof('first')
        self._tracking_watch_armed = True
        if self.package == PACKAGE and not self.diagnostic:
            (s.output / 'owner/dump.pause').write_text('Steam Link startup and session', encoding='ascii')
            self._wait_start(lambda: (s.output / 'owner/dump.pause.ack').exists(), 12,
                    'The headset owner did not pause its runtime diagnostics.')
        self._check_start()
        self._ensure_tracking_permissions()
        self._check_start()
        self._ensure_udp_rule()
        self._check_start()
        self._ensure_keep_open()
        if self.controllers:
            # Must happen before SteamVR starts: it reads its drivers and settings once.
            self.controllers.prepare()
        if self.picture:
            # Also before SteamVR starts, for the same reason. When it cannot, the connection goes on with SteamVR's
            # own picture and says so once connected.
            try:
                self.picture.apply()
            except Exception as error:
                self.report['sharper_picture_error'] = str(error)[:300]
            self.report['sharper_picture'] = self.picture.report
            self._save()
        else:
            # A connection with the box unticked still puts back what an earlier one left (a crash, a power cut),
            # ONLY AFTER taking the headset reservation so an unreserved or refused run never clobbers an active
            # Sharper picture connection between retries.
            leftover = put_back_sharper_picture()
            if leftover:
                self.report['sharper_picture_leftover'] = leftover
                self._save()
        total = 1 + len(self._repeats())      # the attempts allowed: one, and the repeats when trying again is switched on
        self._attempt = (1, total)
        self.status('connecting', 'Opening ' + self.name)
        self._check_start()
        self._notice(self.connecting_notice)
        connected = self._connect_once('first')
        # The known failure (SteamVR error 216, or a client stuck on "Starting")
        # clears when our own SteamVR is closed and the connection is repeated.
        # In about one attempt in five the PC finds the
        # headset and then waits for projection values that the client had sent before the
        # host invalidated the session, and never sends again. Two attempts in a row failed
        # that way once in the real window, so there are two repeats, not one.
        for number, label in enumerate(self._repeats(), start=2):
            if connected or self.report['attempts'][-1].get('no_retry'):
                break
            self._check_start()
            self._attempt = (number, total)
            self.status('recovering', 'Closing the previous attempt and reconnecting')
            self._reset_for_retry()
            if self.picture and getattr(self.picture, 'applied', False):
                try:
                    self.picture.ensure_applied()
                except Exception as error:
                    self.report['sharper_picture_retry_error'] = str(error)[:300]
                self.report['sharper_picture'] = self.picture.report
                self._save()
            self._check_start()
            self._ensure_6dof(label)
            self._check_start()
            connected = self._connect_once(label)
        self._check_start()
        self._attempt = None
        self.report['connected'] = connected
        self._save()
        if not connected:
            self._notice(self.failed_notice)
            raise RuntimeError(self.report['attempts'][-1]['result'] + self._firewall_block() + self.failed_help)
        steamvr = self.controllers or self.starts_steamvr
        if steamvr:
            server = self._vr_server_for_controllers()
            if server is None:
                self._notice(self.failed_notice)
                raise RuntimeError('SteamVR did not start on this PC, so the emulated controllers have nothing to connect to.'
                                   if self.controllers else 'SteamVR did not start on this PC.')
            self._steamvr_watched = True
            if self.controllers:
                self._check_start()
                self.controllers.start(server['ProcessId'], s.output)
        blocked = self.controllers and getattr(self.controllers, 'blocked', lambda: False)()
        if blocked:
            from emulated_controllers import BLOCKED
            self.report['controllers_blocked_by_safe_mode'] = True
            self._save()
        self._check_start()
        detail = BLOCKED if blocked else (steamvr and getattr(self, 'connected_with_controllers', None)) or self.connected_detail
        detail += picture_detail(self.report)
        self.status('connected', detail + (' ' + TRACKING_3DOF if self.report.get('tracking_warning') else ''))
        self._start_keeper()
        self.stop_requested = None
        return self

    def _firewall_block(self):
        """After a failed connection: the sentence about a Windows rule that blocks SteamVR, or ''. Read only then, as it can take a
        minute; also with the Manager's own rule in place, because a block wins over it."""
        if self.package != PACKAGE:
            return ''
        try:
            import udp_rule
            program = udp_rule.vrserver_path()
            headset_ip = udp_rule.headset_address(self.s.shell, getattr(self.s, 'endpoint', None))
            if not program or not headset_ip:
                return ''
            run = udp_rule.cancellable_powershell(self.stop_requested) if self.stop_requested else udp_rule.powershell
            found = udp_rule.condition(program, headset_ip, udp_rule.pc_address(headset_ip, run=run), run=run)
            self.report['firewall_after_failure'] = found
            return ' ' + udp_rule.BLOCK_TEXT if found.get('block_rule') else ''
        except Exception as error:
            self.report['firewall_after_failure'] = {'error': str(error)[:200]}
            return ''

    def _start_keeper(self, rendered=True, strict=False):
        """The same keeper as the Manager's Steam Link guard (steamlink_guard.Keeper), for this connection's own
        Steam Link, so PC VR Direct is covered even with the guard switched off. In the closing mode two keepers on one
        Steam Link are harmless: the second finds it already closed. In the waiting mode (steamlink_keeper_hold) two keepers
        freezing the same process were never tried on the headset. A keeper that cannot start never stops the connection."""
        if self.package != PACKAGE or self.keeper is not None or not self._fix('steamlink_keeper'):
            return
        try:
            from steamlink_guard import Keeper, MODE_CLOSE, MODE_HOLD, steam_link_pid
            pid = steam_link_pid(self.s.shell)
            if not pid:
                return
            self._app_pid = pid
            # rendered: Connected means this Steam Link already showed video. strict: a Steam Link opened again to the
            # SteamVR that kept running (see app_alive) is protected from the moment its decoder opens.
            self.keeper = Keeper(lambda script: subprocess.Popen(
                [str(self.s.adb), '-s', self.s.endpoint, 'shell', script], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=NO_WINDOW), pid, rendered=rendered, strict=strict, owner='pcvr', shell=self.s.shell,
                mode=MODE_HOLD if self._fix('steamlink_keeper_hold') else MODE_CLOSE)
            self.report['keeper'] = {'pid': pid, **({'strict': True} if strict else {}),
                                     **({'mode': 'hold'} if self._fix('steamlink_keeper_hold') else {})}
            self._save()
        except Exception as exc:
            self.report['keeper'] = {'error': str(exc)[:200]}

    def pause_keepers(self):
        """Before Restart SteamVR closes SteamVR on purpose: hold the guard's keepers (PAUSE_FILE) and end this
        connection's keeper and the guard's inside the headset."""
        import state_files
        from steamlink_guard import PAUSE_FILE, end_old_keepers, pause_hub_keepers
        try:
            state_files.path(PAUSE_FILE).write_text(utc(), encoding='ascii')
        except OSError:
            pass
        self._stop_keeper()
        end_old_keepers(self.s.shell, 'guard')
        pause_hub_keepers(self.s.shell)     # the headset app's keeper too

    def resume_keepers(self):
        import state_files
        from steamlink_guard import PAUSE_FILE, resume_hub_keepers
        try:
            state_files.path(PAUSE_FILE).unlink()
        except OSError:
            pass
        resume_hub_keepers(self.s.shell)

    def _stop_keeper(self):
        if self.keeper is not None:
            for kind, reason in self.keeper.events():
                if kind == 'closed':
                    self.report.setdefault('keeper', {})['closed'] = reason
            self.keeper.stop()
            self.keeper = None

    def _repeats(self):
        """The labels of the repeated attempts after a failure. Trying again is one of the optional fixes
        (workarounds.py pcvr_retry): switched off, the first failure ends the connection."""
        if self.diagnostic:
            return ()
        if not self._fix('pcvr_retry'):
            self.report['retry'] = 'switched off'
            return ()
        return self.repeats

    @staticmethod
    def _fix(name):
        """One of the optional fixes in workarounds.py (each has its own switch); unreadable means off."""
        try:
            from workarounds import enabled
            return enabled(name)
        except Exception:
            return False

    def _ensure_tracking_permissions(self):
        """The helper's tracking permissions for Steam Link, before it opens (tracking_permissions.py; off
        unless steamlink_tracking_permissions is on). The answer goes in the report; it never stops the connection."""
        if self.package != PACKAGE or getattr(self, 'diagnostic', False):
            return
        try:
            import tracking_permissions
            self.report['tracking_permissions'] = tracking_permissions.ensure_for_steam_link(self.s)
        except Exception as error:
            self.report['tracking_permissions'] = {'state': 'failed: ' + str(error)[:200]}

    def _ensure_keep_open(self):
        """steamvr_keep_open: before SteamVR starts (the connection refuses to start
        with SteamVR open), SteamVR's own wait before it quits when Steam Link leaves is set to Never, or put back as it was
        when the switch is off. Choices that cannot be read change nothing. Never stops the connection."""
        if self.package != PACKAGE or getattr(self, 'diagnostic', False):
            return
        try:
            import workarounds
            if self._fix is _DEFAULT_FIX and workarounds.enabled is workarounds._REAL_ENABLED and workarounds.choices() is None:
                self.report['steamvr_keep_open'] = {'state': 'preferences unreadable'}
                return
            on = bool(self._fix('steamvr_keep_open'))
            self.report['steamvr_keep_open'] = self.keep_open().sync(on)
        except Exception as error:
            self.report['steamvr_keep_open'] = {'state': 'failed', 'error': str(error)[:300]}
        self._save()

    @staticmethod
    def keep_open():
        """steamvr_keep_open.KeepOpen on SteamVR's own settings; tests give one on a copy."""
        from steamvr_keep_open import KeepOpen
        return KeepOpen()

    def _ensure_udp_rule(self):
        """Before Steam Link opens, keep the Windows firewall rules for UDP 10400
        (steamlink_udp_rule) and IPv6 discovery UDP 27036 (steamlink_ipv6_discovery) aligned with their switches,
        combining elevations into a single UAC prompt when both need changes. Never stops the connection."""
        if self.package != PACKAGE or getattr(self, 'diagnostic', False):
            return
        try:
            import udp_rule
            import workarounds
            if self._fix is _DEFAULT_FIX and workarounds.enabled is workarounds._REAL_ENABLED:
                saved = workarounds.choices()
                if saved is None:
                    self.report['udp_rule'] = {'state': 'preferences unreadable'}
                    self.report['ipv6_rule'] = {'state': 'preferences unreadable'}
                    return
                udp_on = bool(saved.get('steamlink_udp_rule', workarounds.BY_NAME['steamlink_udp_rule'].default))
                ipv6_on = bool(saved.get('steamlink_ipv6_discovery', workarounds.BY_NAME['steamlink_ipv6_discovery'].default))
            else:
                udp_on = bool(self._fix('steamlink_udp_rule'))
                ipv6_on = bool(self._fix('steamlink_ipv6_discovery'))
            options = {}
            if self.stop_requested is not None:
                # Disconnect while Windows' question waits ends the question.
                options['run'] = udp_rule.cancellable_powershell(self.stop_requested)
            status_cb = lambda text: self.status('preparing', text)
            if not udp_on and not ipv6_on:
                if udp_rule._made_path().exists() and udp_rule._ipv6_made_path().exists():
                    udp_res, ipv6_res = udp_rule.reconcile_pair(False, False, **options)
                    self.report['udp_rule'] = udp_res
                    self.report['ipv6_rule'] = ipv6_res
                else:
                    self.report['udp_rule'] = udp_rule.reconcile(False, **options)
                    self.report['ipv6_rule'] = udp_rule.reconcile_ipv6(False, **options)
                return
            headset_ip = udp_rule.headset_address(self.s.shell, getattr(self.s, 'endpoint', None))
            if udp_on and not ipv6_on and not udp_rule._ipv6_made_path().exists():
                self.report['udp_rule'] = udp_rule.ensure(udp_rule.vrserver_path(), headset_ip,
                                                          udp_rule.pc_address(headset_ip),
                                                          status=status_cb, **options)
                self.report['ipv6_rule'] = udp_rule.reconcile_ipv6(False, **options)
                return
            run_fn = options.get('run', udp_rule.powershell)
            program = udp_rule.vrserver_path() if udp_on else None
            pc_ip = udp_rule.pc_address(headset_ip, run=run_fn) if udp_on and headset_ip else None
            headset_ipv6, has_ipv6 = (udp_rule.headset_ipv6_address(headset_ip, shell=self.s.shell, run=run_fn)
                                      if ipv6_on else (None, False))
            udp_res, ipv6_res = udp_rule.ensure_pair(
                udp_on, ipv6_on, program, headset_ip, pc_ip, headset_ipv6, has_ipv6=has_ipv6,
                status=status_cb, **options)
            self.report['udp_rule'] = udp_res
            self.report['ipv6_rule'] = ipv6_res
        except Exception as error:
            self.report['udp_rule'] = {'state': 'failed: ' + str(error)[:200]}

    def _reconnect_safe(self):
        """True when Steam Link has the tracking permissions declared (tracking_permissions.py): then its permission
        request never opens, and opening it again to the same SteamVR did not fail on the headset."""
        try:
            from tracking_permissions import PERMISSIONS, STEAM_LINK, granted
            # Switched off, the permissions still stay in the headset, but the Manager no longer counts on them.
            return (bool(self._fix('steamlink_tracking_permissions'))
                    and len(granted(self.s.shell('dumpsys', 'package', STEAM_LINK, timeout=8))) == len(PERMISSIONS))
        except Exception:
            return False

    def ended_detail(self):
        reason = self.report.get('ended_because')
        if reason == 'Steam Link closed in the headset':
            return self.closed_in_headset
        if reason == 'SteamVR closed on this PC':
            return self.steamvr_closed.format(name=self.name)
        if reason == HEADSET_ENDED and self._keep_pc:
            return self.headset_lost_detail.format(name=self.name)
        return self.name + ' closed and the headset baseline restored.'

    def headset_side_ended(self):
        """Call when the connection ends without a Disconnect. True when the headset owner failed: then close() leaves SteamVR,
        the game and the Streamer open. Not with the virtual controllers: their driver goes back only after SteamVR closes. An
        owner that ended well (its time limit, Take back headset control) closes everything, as Disconnect does."""
        if self.owner is None or self.owner.poll() in (None, 0) or self.report.get('ended_because'):
            return False
        self.report['ended_because'] = HEADSET_ENDED
        self._keep_pc = not self.controllers
        self.report['pc_vr_left_open'] = self._keep_pc
        self._save()
        return True

    def _steamvr_ended(self):
        """True when this connection's SteamVR (vrserver.exe) is confirmed gone on this PC.
        A transient failure reading processes counts as alive so a live connection is not dropped."""
        if not self._steamvr_watched:
            return False
        try:
            running = any(item['Name'] == 'vrserver.exe' for item in self._own_vr())
        except Exception:
            return False
        if running:
            return False
        self.report['ended_because'] = 'SteamVR closed on this PC'
        self.report['steamvr_closed_utc'] = utc()
        self._save()
        return True

    def app_alive(self):
        """Whether the connection goes on, read at most every app_check_seconds. A headset that does not answer, a
        SteamVR restart in progress (it closes and opens Steam Link itself) and Virtual Desktop without its own SteamVR
        count as alive. If this connection's SteamVR exits on the PC, the connection ends (False) so the PC VR Direct
        window updates and cleans up. Steam Link confirmed closed in the headset (pcvr_fresh_steamvr on): when opening it
        again to this SteamVR is safe (_reconnect_safe), SteamVR and the game stay, the window says to open Steam Link
        again, and the Steam Link opened again gets a strict keeper; otherwise the connection ends (False) and SteamVR
        closes, saying why."""
        if self.closed:
            return True
        self._watch_picture()
        if self.package != PACKAGE and not self._steamvr_watched:
            return True
        self._watch_tracking()     # The watch keeps its own pace (tracking_watch_seconds), not app_check_seconds
        now = time.monotonic()
        if self._app_checked is not None and now - self._app_checked < self.app_check_seconds:
            return True
        self._app_checked = now
        if self.package == PACKAGE and self.keeper is not None and not self._fix('steamlink_keeper'):
            # Switched off while it runs: the guard's keeper ends at once; so does this one.
            # The settings window cannot deliver "off" while this connection holds the headset.
            # Tell the helper before dropping our keeper, or it takes over with the old choice.
            import hub_control
            try:
                if hub_control.installed(self.s):
                    hub_control.note_delivery(hub_control.send_fixes(self.s))
            except Exception as error:
                self.report.setdefault('keeper', {})['hub_error'] = str(error)[:200]
            self._stop_keeper()
            self.report.setdefault('keeper', {})['stopped'] = 'switched off'
            self._save()
        if not self.busy.acquire(blocking=False):
            return True
        try:
            import hub_control
            if hub_control.pending():
                try:
                    if hub_control.installed(self.s):
                        hub_control.note_delivery(hub_control.send_fixes(self.s))
                except Exception as error:
                    self.report.setdefault('hub_fixes', {})['error'] = str(error)[:200]
            if self._steamvr_ended():
                return False
            if self.package != PACKAGE:
                return True
            from steamlink_guard import steam_link_pid
            pid = steam_link_pid(self.s.shell)
        except Exception:
            return True
        finally:
            self.busy.release()
        if pid:
            if self._waiting_reopen and pid != self._app_pid:
                self._waiting_reopen = False
                self.headset_picture = self._picture_at = None     # the old Steam Link's; the new one is read at once
                self._stop_keeper()
                self._start_keeper(rendered=False, strict=True)
                self._app_pid = pid
                self.report.setdefault('steam_link_reopened', []).append(utc())
                self.status('connected', self.connected_detail)
                self._save()
            elif self._app_pid is None:
                self._app_pid = pid
            return True
        if not self._fix('pcvr_fresh_steamvr') or self._waiting_reopen:
            return True
        if self._reconnect_safe():
            self._waiting_reopen = True
            self.headset_picture = None     # the sentence about reopening says it all
            self._stop_keeper()
            self.report.setdefault('steam_link_closed_in_headset', []).append(utc())
            # Without the keep-open fix SteamVR closes itself 30 s later: the window says so instead of promising the game stays.
            kept = (self.report.get('steamvr_keep_open') or {}).get('state') == 'on'
            self.status('connected', self.reopen_detail if kept else self.reopen_detail_short)
            self._save()
            return True
        self.report['ended_because'] = 'Steam Link closed in the headset'
        self._save()
        return False

    def _watch_picture(self):
        """Read every picture_check_seconds whether the headset shows the picture, for the status the window and `pfdm.ps1 pcvr
        status` show. In its own thread: the virtual controllers' window calls app_alive. It reads only."""
        if self.on_picture is None or (self._picture_thread is not None and self._picture_thread.is_alive()):
            return
        now = time.monotonic()
        if self._picture_at is not None and now - self._picture_at < self.picture_check_seconds:
            return
        self._picture_at = now
        self._picture_thread = threading.Thread(target=self._picture_once, daemon=True)
        self._picture_thread.start()

    def _picture_once(self):
        import pcvr_state
        try:
            reading = pcvr_state.read(self.s, package=self.package, name=self.name, memory=self._picture_memory)
            self._picture_missed = 0
        except Exception:
            # One missed answer keeps the last reading, with its own time; three in a row (45 seconds) say that nobody knows.
            self._picture_missed += 1
            if self._picture_missed < 3:
                return
            reading = pcvr_state.no_answer()
        if not self.closed and self.on_picture is not None:
            self.headset_picture = reading
            self.on_picture(reading)

    def _watch_tracking(self):
        """pcvr_lost_tracking_watch (PC VR works with the headset resting as Motion controllers does; off at first).
        A resting headset stuck in Lost Tracking left Steam Link without a picture and SteamVR quit after 30 s of an
        inactive link. The start already clears a stuck card (the recover_lost_tracking fix, in _ensure_6dof); a Motion controllers session also clears one that appears later, and this does the same
        while the connection runs: the same repair as the Manager's idle one (tracking.repair_idle_tracking_loss: only a
        card that has stayed 15 s, never intentional 3DoF, never dumpsys vrruntimeservice_native, only with that fix on).
        It runs in its own thread, at most every tracking_watch_seconds, from the start's first 6DoF check on (the card
        can come up while Steam Link is still connecting) or once Steam Link is seen running."""
        if (self.package != PACKAGE or getattr(self, 'diagnostic', False) or self.closed
                or (self._app_pid is None and not getattr(self, '_tracking_watch_armed', False))
                or getattr(self, '_tracking_quiet', 0) or self._waiting_reopen
                or self._tracking_watch_failed >= self.tracking_repair_attempts):
            return
        now = time.monotonic()
        if self._tracking_watch_at is not None and now - self._tracking_watch_at < self.tracking_watch_seconds:
            return
        if self._tracking_watch_thread is not None and self._tracking_watch_thread.is_alive():
            return
        if not self._fix('pcvr_lost_tracking_watch'):
            return
        try:
            import session_options
            if not session_options.load().get('recover_lost_tracking', True):
                return          # The watch uses the Lost Tracking repair; with it off there is nothing to run
        except Exception:
            return
        self._tracking_watch_at = now
        self._tracking_watch_thread = threading.Thread(target=self._tracking_watch_once, daemon=True)
        self._tracking_watch_thread.start()

    def _tracking_watch_once(self):
        # The connection's other headset readings hold busy; this waits for none of them and tries again later.
        if self.closed or not self.busy.acquire(blocking=False):
            return
        try:
            if not self._tracking_lock.acquire(blocking=False):
                return      # the start is checking tracking or restarting the Home itself
            try:
                from tracking import repair_idle_tracking_loss
                result = repair_idle_tracking_loss(self.s, auto=True, card_after=self.tracking_card_seconds)
            except Exception as error:
                result = {'repaired': False, 'error': str(error)[:200]}
            finally:
                self._tracking_lock.release()
        finally:
            self.busy.release()
        if result.get('skipped') == 'too_recent':
            # A card younger than tracking_card_seconds is looked at again the moment it is due, not a whole round later.
            wait = max(0.0, float(result.get('wait_seconds') or 0.0))
            self._tracking_watch_at = time.monotonic() + wait - self.tracking_watch_seconds
            return
        tried = result.get('repaired') or result.get('skipped') == 'not_confirmed' or 'error' in result
        if not tried:
            return          # nothing to repair now (no card, asleep, intentional 3DoF): nothing is written
        # The next look waits the repair pause; a repair that did not clear the card counts towards the limit.
        self._tracking_watch_at = time.monotonic() + self.tracking_repair_pause_seconds - self.tracking_watch_seconds
        if not result.get('repaired'):
            self._tracking_watch_failed += 1
        with self._save_lock:
            watch = self.report.setdefault('tracking_watch', [])
            watch.append(dict(result, utc=utc()))
            del watch[:-40]
            self._save()

    def _save(self):
        # The watch saves from its own thread: one writer at a time.
        lock = getattr(self, '_save_lock', None)
        if lock is None:
            return self._save_unlocked()
        with lock:
            self._save_unlocked()

    def _save_unlocked(self):
        if self.s.output.exists():
            try:
                import workarounds
                self.report['fixes_off'] = workarounds.switched_off()
            except Exception:
                pass
            (self.s.output / self.report_file).write_text(json.dumps(self.report, indent=2), encoding='utf-8')

    def _read_internal_display_power(self):
        try:
            dump = self.s.shell('dumpsys', 'SurfaceFlinger', '--displays', timeout=6, check=False)
        except Exception:
            return None
        return internal_display_power_mode(dump)

    def toggle_headset_displays(self):
        """Switch the physical displays while keeping the PC VR connection, confirming actual display state."""
        from panels_off import PanelsOff

        with self.busy:
            if self.closed or not self.reserved:
                raise RuntimeError('The PC VR connection has closed.')
            mode_before = self._read_internal_display_power()
            # Clean up a dead helper first so it never masquerades as displays-off.
            if self.panels_off is not None:
                proc = getattr(self.panels_off, 'process', None)
                alive = proc is not None and proc.poll() is None
                if not alive:
                    self._stop_panels_off()
            if self.panels_off is not None:
                self._stop_panels_off()
                mode_after = self._read_internal_display_power()
                deadline = time.monotonic() + 5.0
                while _display_is_off(mode_after) and time.monotonic() < deadline and not self.closed:
                    self.sleep(0.3)
                    mode_after = self._read_internal_display_power()
                self.report.setdefault('display_toggles', []).append({
                    'action': 'on', 'before': mode_before, 'after': mode_after,
                })
                self._save()
                if _display_is_off(mode_after):
                    raise RuntimeError('The headset displays stayed off (' + str(mode_after) + ').')
                return True
            helper = PanelsOff(self.s)
            self.panels_off = helper
            try:
                helper.start()
                deadline = time.monotonic() + 20.0
                mode_after = None
                while time.monotonic() < deadline and not self.closed:
                    proc = helper.process
                    if proc is None or proc.poll() is not None:
                        break
                    if helper.report.get('turned_off'):
                        mode_after = self._read_internal_display_power()
                        if mode_after is None or _display_is_off(mode_after):
                            break
                    self.sleep(0.3)
                if mode_after is None:
                    mode_after = self._read_internal_display_power()
                confirmed = bool(helper.report.get('turned_off')) or _display_is_off(mode_after)
                proc = helper.process
                alive = proc is not None and proc.poll() is None
                self.report.setdefault('display_toggles', []).append({
                    'action': 'off', 'before': mode_before, 'after': mode_after,
                    'turned_off_log': bool(helper.report.get('turned_off')), 'alive': alive,
                    'confirmed': bool(confirmed and alive),
                })
                self._save()
                if not (confirmed and alive):
                    self._stop_panels_off()
                    raise RuntimeError('The headset displays did not turn off. Press the "Headset displays on / off" button to try again.')
                return False
            except Exception:
                if self.panels_off is helper:
                    try:
                        self._stop_panels_off()
                    except Exception:
                        pass
                raise

    def _stop_panels_off(self):
        if self.panels_off is not None:
            helper = self.panels_off
            if not helper.stop():
                raise RuntimeError('The display helper did not confirm cleanup.')
            if helper in self.s.previews:
                self.s.previews.remove(helper)
            self.panels_off = None

    def _stop_own_pc_apps(self):
        """PC programs this connection started besides SteamVR; Steam Link has none."""

    def close(self):
        if self.closed:
            return self.report.get('cleanup_errors', [])
        self.closed = True
        s = self.s
        errors = []
        # A SteamVR restart sees `closed` between its steps and stops; this bound covers its whole run.
        from steamvr_restart import SteamVrRestart
        held = self.busy.acquire(timeout=SteamVrRestart.CLOSE_WAIT_SECONDS)
        if not held:
            errors.append('A SteamVR restart was still running; closing anyway.')
        # Driver restore problems met during a restart stay in the cleanup report.
        for restart in self.report.get('steamvr_restarts', []):
            errors.extend('During Restart SteamVR: ' + error for error in restart.get('restore_errors') or [])

        def attempt(label, action):
            try:
                return action()
            except Exception as error:
                errors.append(label + ': ' + str(error))

        def attempt_list(label, action):
            """A restoration that answers with its list of problems: the list is kept, and so is a failure of the step itself."""
            try:
                errors.extend(action())
            except Exception as error:
                errors.append(label + ': ' + str(error))

        attempt('headset displays', self._stop_panels_off)
        attempt('Steam Link keeper', self._stop_keeper)
        if self.controllers:
            attempt('controllers', self.controllers.close)
        if self.opened:
            attempts = self.report.get('attempts')
            if (self.package == PACKAGE and self.report.get('connected') and
                    attempts and attempts[-1].get('display')):
                attempt(self.name + ' app', lambda: close_window_app(s, self.package, pcvr=True))
            else:
                attempt(self.name + ' app', lambda: stop_app_and_clear_tasks(s, self.package, own_clean_up=True))
        if 'pc_vr_before' in self.report and self.reserved and self.opened and not self._keep_pc:
            # Only after this connection opened its app: before that, a SteamVR that appears is the person's own.
            def stop_vr():
                for item in sorted(self._own_vr(), key=lambda entry: entry['Name'] != 'vrmonitor.exe'):
                    self.stop_process(item)
                self.sleep(2)
                left = self._own_vr()
                self.report['pc_vr_left'] = left
                if left:
                    raise RuntimeError('SteamVR processes started by this connection are still running.')
            attempt('SteamVR', stop_vr)
        if self.reserved and not self._keep_pc:
            attempt(self.name + ' on this PC', self._stop_own_pc_apps)
        if self.controllers:
            # After SteamVR is gone, so it neither holds the driver nor rewrites its settings on exit.
            attempt_list('Controllers restoration', self.controllers.restore)
            self.report['controllers'] = {key: value for key, value in self.controllers.report.items() if key != 'registry_before'}
        if self.picture:
            # Also after SteamVR is gone: it writes its settings back when it exits. Each key goes back only while it
            # still holds the value written at Connect; with SteamVR still open the note stays for the next Connect.
            attempt_list('Sharper picture restoration', self.picture.restore)
            self.report['sharper_picture'] = self.picture.report
        if self.box_holder and attempt('Dream Box discovery', self.box_holder.stop) is False:
            errors.append('Dream Box discovery restoration was not confirmed.')
        if self.wifi_holder is not None:
            if attempt('Wi-Fi low latency', self.wifi_holder.stop) is False:
                errors.append('The PC VR Wi-Fi request did not confirm cleanup.')
        if self.owner:
            def stop_owner():
                (s.output / 'owner/stop.request').write_text('Stop', encoding='ascii')
                self.owner.wait(timeout=40)
                result = s._json(s.output / 'owner/result.json') or {}
                self.report['owner_result'] = {key: result.get(key) for key in
                                               ('tracking_restored', 'sensor_restored', 'cleanup_errors',
                                                'physical_off_restored_if_required')}
                if not result.get('tracking_restored') or not result.get('sensor_restored') or result.get('cleanup_errors'):
                    raise RuntimeError('The headset owner did not confirm its baseline.')
            attempt('owner', stop_owner)
        if self.owner_log:
            self.owner_log.close()
        if self.reserved:
            def release():
                current = s._json(s.reservation)
                if current and current.get('sessao') == s.id:
                    s.reservation.unlink()
            attempt('reservation', release)
        self.report['cleanup_errors'] = errors
        self.report['ended'] = utc()
        self._save()
        if held:
            self.busy.release()
        return errors


_DEFAULT_FIX = SteamLinkConnection._fix


def manager_parent(stop_file):
    """The Manager that started this connection, retained so the connection ends with it.

    Before this, killing the Manager (Task Manager, a crash, Windows ending the session) left the connection, the
    headset lease, SteamVR's controller add-on and its hand-tracking setting in place until the person pressed Take
    back. Only the installed Manager's own PC VR window is recognised: the stop file is pcvr-stop-* in its state folder
    and the parent process is HeadsetLauncher\\PFDMHeadset.exe (the same rule as unified_mouse.py for the control
    window). Any other caller (a script, a test, another copy) stays independent, as before. When the handle cannot be
    taken the connection goes on as before and says so in its report."""
    if os.name != 'nt' or stop_file is None:
        return None, None
    try:
        path = Path(stop_file).resolve()
        if path.parent != (ROOT / 'HeadsetLauncher/state').resolve() or not path.name.startswith('pcvr-stop-'):
            return None, None
        from parent_process import retain_manager_parent
        return retain_manager_parent(ROOT / 'HeadsetLauncher/PFDMHeadset.exe'), None
    except Exception as error:
        return None, str(error)


def picture_detail(report):
    """What the connected line says about the sharper picture when it could not be turned on, or when an earlier
    connection's settings could not be put back (SteamVR open, a note that cannot be read): '' when there is nothing to say."""
    text = ''
    if report.get('sharper_picture_error'):
        from stream_picture import NOT_USED
        text += ' ' + NOT_USED + report['sharper_picture_error']
    leftover = report.get('sharper_picture_leftover') or {}
    if isinstance(leftover, dict) and leftover.get('error'):
        text += " SteamVR's picture settings from an earlier connection were not put back: " + str(leftover['error'])
    return text


def picture_warning(picture):
    """A sentence for the disconnect line when SteamVR changed some of the sharper-picture settings while it ran and
    they were left as they are (stream_picture.SharperPicture.warning); '' when there is nothing to say."""
    warning = getattr(picture, 'warning', None)
    text = warning() if callable(warning) else None
    return ' ' + text if text else ''


def put_back_sharper_picture(picture_factory=None):
    """Put back SteamVR's stream settings that an earlier connection with Sharper picture through Steam Link left.
    None when there was nothing; with SteamVR open the note stays (the connection refuses to start anyway)."""
    from stream_picture import SharperPicture
    picture = (picture_factory or SharperPicture)()
    if picture.pending() is None:
        return None
    try:
        return picture.recover()
    except Exception as error:
        return {'error': str(error)[:300]}


class LastAnswer:
    """The last answer to a slow yes-or-no question, which is asked again in its own thread at most every `every` seconds."""
    def __init__(self, ask, every=.5):
        self.ask, self.every = ask, every
        self.answer, self.asked, self.thread, self.finished = True, None, None, False

    def _once(self):
        try:
            self.answer = bool(self.ask())
        except Exception:
            pass        # no answer this time: the last one stays

    def __call__(self):
        now = time.monotonic()
        idle = self.thread is None or not self.thread.is_alive()
        if self.answer and idle and not self.finished and (self.asked is None or now - self.asked >= self.every):
            self.asked = now
            self.thread = threading.Thread(target=self._once, daemon=True)
            self.thread.start()
        return self.answer

    def finish(self, seconds=30):
        """No more questions, and the one under way is over: what follows gives back what it may be using."""
        self.finished = True
        if self.thread is not None:
            self.thread.join(seconds)


def main(connection_class=SteamLinkConnection, backend='steamlink'):
    name = connection_class.name
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--stop-file', type=Path)
    parser.add_argument('--run-folder', type=Path)
    parser.add_argument('--seconds', type=int, default=0)
    parser.add_argument('--close-after', type=int, default=0, metavar='SECONDS',
                        help='End the connection as Disconnect does after this time (pfdm.ps1 pcvr connect -Minutes).')
    parser.add_argument('--emulated-controllers', action='store_true')
    parser.add_argument('--sharper-picture', action='store_true', help='Steam Link only: the image study profile 8M.')
    parser.add_argument('--test-input', action='store_true', help='Enable the session-local test input channel; disabled in normal use.')
    parser.add_argument('--test-headset-controllers', action='store_true',
                        help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.test_headset_controllers and not args.test_input:
        parser.error('--test-headset-controllers requires --test-input')
    if not args.execute:
        print(json.dumps({'inert': True, 'entry': name + ' connection with one automatic retry'}))
        return 0
    if args.stop_file is None or args.run_folder is None:
        raise ValueError('Stop file and run folder are required.')
    args.run_folder.mkdir(parents=True, exist_ok=True)

    import pcvr_state
    status_lock, last_status = threading.RLock(), ['', '']

    def status(phase, detail=''):
        with status_lock:
            last_status[:] = [phase, detail]
            write_status(phase, detail)

    def picture_read(reading):
        # Only while the connection is up: a reading that ends late never writes over "disconnecting".
        with status_lock:
            if last_status[0] == 'connected':
                write_status(*last_status)

    def write_status(phase, detail):
        try:
            attempt = connection.attempt_info()      # which attempt of how many, while the connection is being made
        except (NameError, AttributeError):
            attempt = {}                             # a status written before the connection exists, or by a stand-in without it
        host = {}
        try:
            current = connection.s
        except (NameError, AttributeError):
            current = None
        if current is not None:
            try:
                sid = current.id
            except AttributeError:
                sid = None
            if isinstance(sid, str) and sid:
                host['session'] = sid
            try:
                endpoint = current.endpoint
            except AttributeError:
                endpoint = None
            if isinstance(endpoint, str) and endpoint:
                host['endpoint'] = endpoint
        picture_now = {}
        if phase == 'connected':
            try:
                reading = connection.headset_picture
            except (NameError, AttributeError):
                reading = None
            if reading:
                said = pcvr_state.line(reading)
                detail, picture_now = detail + ('\n' + said if said else ''), {'picture': reading}
        payload = json.dumps({'phase': phase, 'detail': detail, 'backend': backend, 'utc': utc(), **attempt, **host, **picture_now,
                              **({'input_via': 'via canal de teste'} if args.test_input else {})})
        target = args.run_folder / 'status.json'
        tmp = args.run_folder / (f'status.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
        try:
            import state_files
            tmp.write_text(payload, encoding='utf-8')
            state_files.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)

    parent, parent_error = manager_parent(args.stop_file)
    manager_gone = []
    # Windows does not sleep while the connection runs (stay_awake.py); cleared in the finally below.
    import stay_awake
    awake = stay_awake.StayAwake().start()

    opened_at = time.monotonic()

    def stopping():
        """The stop file exists, the time asked for is over, or the Manager that started this connection is gone."""
        if args.stop_file.exists() or (args.close_after and time.monotonic() - opened_at > args.close_after):
            return True
        if parent is None:
            return False
        try:
            gone = parent.exited()
        except Exception:
            gone = True
        if gone:
            manager_gone.append(True)
        return gone

    controllers = None
    if args.emulated_controllers:
        from emulated_controllers import EmulatedControllers
        controllers = EmulatedControllers()
    picture = None
    if args.sharper_picture and backend == 'steamlink':
        from stream_picture import SharperPicture
        picture = SharperPicture()
    connection = connection_class(seconds=args.seconds, status=status, controllers=controllers,
                                  stop_requested=stopping, **({'picture': picture} if picture else {}))
    connection.on_picture = picture_read
    if parent_error:
        connection.report['manager_watch_unavailable'] = parent_error
    if args.test_input:
        connection.report['input_via'] = 'via canal de teste'
    code = 0
    try:
        from datetime import datetime
        since = datetime.now()
        connection.start()
        from contextlib import ExitStack
        with ExitStack() as trial:
            from steamvr_dashboard import first_game
            if not stopping():
                trial.enter_context(first_game(connection, backend, since))
            if args.test_headset_controllers:
                from pcvr_headset_simulator import headset_pair
                trial.enter_context(headset_pair(connection))
            keep_going = lambda: (not stopping() and connection.owner.poll() is None
                                  and getattr(connection, 'app_alive', lambda: True)())
            if controllers:
                # The controllers' window asks twice a second and draws in the same thread: a slow answer stopped the controllers.
                alive = LastAnswer(getattr(connection, 'app_alive', lambda: True))
                trial.callback(alive.finish)
                keep_going = lambda: not stopping() and connection.owner.poll() is None and alive()
                from pcvr_pad import run_pad
                from pcvr_headset_simulator import press_connection_menu
                from steamvr_restart import SteamVrRestart
                # Runs only when the user presses Restart SteamVR after Stop virtual controllers.
                restart = lambda game: SteamVrRestart(connection).run(game)
                run_pad(controllers, keep_going, title='Unofficial PFDMR Manager - SteamVR virtual controllers (' + name + ')',
                        session_folder=args.run_folder, test_input=args.test_input, restart_steamvr=restart,
                        headset_displays=connection.toggle_headset_displays,
                        headset_menu=(lambda seconds: press_connection_menu(connection, seconds=seconds))
                        if backend == 'virtualdesktop' else None)
            while keep_going():
                time.sleep(.5)
            if controllers:
                alive.finish()
            if not stopping():
                getattr(connection, 'headset_side_ended', lambda: False)()
            reason = getattr(connection, 'report', {}).get('ended_because')
            if reason:
                status('disconnecting', reason + '. Closing the connection and restoring the headset.')
    except ConnectionCancelled:
        connection.report['cancelled_during_startup'] = True
    except Exception as error:
        status('failed', str(error))
        code = 1
    finally:
        if manager_gone:
            connection.report['manager_exited'] = True
        errors = connection.close()
        # The window's "What did Disconnect restore?" reads the receipt from the run
        # folder, next to status.json, but the connection keeps it in its session's folder; without this copy the
        # window always said "No record of what Disconnect put back was found".
        receipt, report = getattr(connection, 'report_file', None), getattr(connection, 'report', None)
        if receipt and isinstance(report, dict):
            try:
                (args.run_folder / receipt).write_text(json.dumps(report, indent=2), encoding='utf-8')
            except (OSError, TypeError, ValueError):
                pass
        awake.stop()
        if parent is not None:
            parent.close()
        if errors:
            left_open = connection.ended_detail() + ' ' if getattr(connection, '_keep_pc', False) else ''
            status('restore_failed', left_open + '; '.join(errors) + picture_warning(picture))
            code = 2
        elif code == 0:
            detail_fn = getattr(connection, 'ended_detail', None)
            stopped_text = detail_fn() if callable(detail_fn) else (
                connection.closed_in_headset if getattr(connection, 'report', {}).get('ended_because')
                else name + ' closed and the headset baseline restored.')
            status('stopped', stopped_text + picture_warning(picture))
    return code


if __name__ == '__main__':
    sys.exit(main())
