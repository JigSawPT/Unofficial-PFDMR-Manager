"""Experimental standalone controller. Importing this module is inert."""
from pathlib import Path
import datetime as dt
import hashlib
import json
import math
import queue
import re
import socket
import subprocess
import sys
import os
import threading
import time
import uuid
import transport
from transport import resolve as resolve_transport
from installation_config import load as load_installation_config, load_tool_manifest
import firmware_identity
import setting_defaults

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HOST = 'pt.pfdm.standaloneinput'
REMOTE = '/data/local/tmp/pfdm-standalone-controller'


def helper_reason(rows, what, timed_out=False):
    """Why a headset helper gave up, in words a person can act on. The rows themselves stay in the session report."""
    lines = [row.get('line', '') if isinstance(row, dict) else str(row) for row in rows]
    if any('could not be read consistently' in line for line in lines):
        return "The headset's controller service is not answering properly. Restart the headset, then try again."
    own = ('BASELINE', 'RIGHT_BASELINE', 'LEFT_BASELINE', 'READY', 'REFUSED', 'REJECTED', 'INVALID', 'HANDS', 'CLOCK')
    if timed_out and not any(line.startswith(own) for line in lines):
        # The helper never got past its first reading of the controllers: the headset's tracking service is stuck.
        return "The headset did not answer the controller check. Restart the headset, then try again."
    reason = next((line for line in reversed(lines) if line.startswith(('REFUSED ', 'REJECTED '))), None)
    return what + (': ' + reason.split(' ', 1)[1] + '.' if reason else '. Click the "Take back headset control" button, then try again.')
REMOTE_PREVIEW = '/data/local/tmp/pfdm-standalone-preview'
# A game agent (native/input_agent.cpp) reads this property when it starts and exits, restoring the game's
# input device, once the value changes. A physical controller on its charger stays connected, so the agent
# cannot rely on our controller disconnecting.
AGENT_PROPERTY = 'debug.pfdm.agent'


def agent_log_settled(read, timeout=2.0):
    """The agent log once its newest attach has written RESTORED, or the last read after timeout seconds."""
    deadline = time.monotonic() + timeout
    while True:
        log = read()
        if 'RESTORED input=' in (log or '').rsplit('START pid=', 1)[-1] or time.monotonic() >= deadline:
            return log
        time.sleep(.2)
FIRMWARE = 'D3_4.7.0.190'
# Build/wire artifacts retain the 190 ABI label. The 191 maintenance release is
# carried forward; record and pin its actual identity per session.
SUPPORTED_FIRMWARES = (FIRMWARE, 'D3_4.7.0.191')
# What a session may do on a firmware outside that list: ANY, ACKNOWLEDGED or REVIEWED, as described
# in firmware_identity.py. Every Session is REVIEWED.
ANY, ACKNOWLEDGED, REVIEWED = firmware_identity.ANY, firmware_identity.ACKNOWLEDGED, firmware_identity.REVIEWED
FIRMWARE_ACK = ROOT / 'HeadsetLauncher/state/untested-firmware.json'


def acknowledged_firmware(path=None):
    """The exact firmware string the user accepted in the launcher's warning, or None."""
    return firmware_identity.acknowledgement(path or FIRMWARE_ACK).get('firmware')


def decide_firmware(firmware, policy, read_runtime=None, ack=None):
    """(status, accepted VR runtime identity) when the step may run; a plain refusal otherwise."""
    return firmware_identity.decide(firmware, policy, read_runtime, ack or FIRMWARE_ACK, SUPPORTED_FIRMWARES)


def check_firmware(firmware, policy, ack=None, read_runtime=None):
    """'reviewed', 'untested', 'acknowledged' or 'runtime-…' when the step may run; a plain refusal otherwise."""
    return decide_firmware(firmware, policy, read_runtime, ack)[0]
DEOVR_PACKAGES = ('com.deovr', 'com.deovs')
EXTRA_APPS = HERE / 'extra_apps.json'


def extra_apps(path=None):
    """Apps this installation adds to the controller bridge, from extra_apps.json beside this file, in file order:
    {"apps": {"<key>": ["<name>", "<package>", "<activity>"]}}. {} when the file is absent or not valid."""
    try:
        entries = json.loads(Path(path or EXTRA_APPS).read_text(encoding='utf-8')).get('apps', {})
    except (OSError, ValueError, AttributeError):
        return {}
    apps = {}
    for key, value in entries.items() if isinstance(entries, dict) else ():
        if (isinstance(key, str) and re.fullmatch(r'[a-z0-9_]{1,32}', key) and key not in ('home', 'observe')
                and isinstance(value, list) and len(value) == 3 and all(isinstance(v, str) and v for v in value)):
            apps[key] = tuple(value)
    return apps


# Apps that get the controller bridge: the ones of extra_apps.json first (when the file is there), then HereSphere.
APPS = {**extra_apps(),
        'heresphere': ('HereSphere VR Video Player', 'net.heresphere.vrvideoplayer', 'com.epicgames.ue4.GameActivity')}
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

def headset_reserved(session):
    """The session's own reservation exists (and is not a read-only reservation without a Manager session),
    or another checkout of this repository holds the headset."""
    import state_files
    if session.reservation.exists():
        if not hasattr(session.reservation, 'read_text') or not state_files.is_read_only_reservation_file(session.reservation):
            return True
    return state_files.held_elsewhere(ROOT) is not None


def write_reservation(path, record, refused='The headset is in use by another session; nothing was changed.'):
    """Create the reservation file; an existing one, here or in another checkout of this repository (the main folder
    or a git worktree), is reported in plain words, naming who holds the headset.
    A read-only reservation without a Manager session does not block the owner."""
    import state_files
    elsewhere = state_files.held_elsewhere(Path(path).resolve().parents[2])
    if elsewhere is not None:
        holder = state_files.describe_reservation(elsewhere)
        extra = '; ' + holder if holder else ''
        raise RuntimeError(refused + ' (Another copy of the Manager holds it: ' + str(elsewhere.parents[2]) + extra + ')')
    payload = dict(record)
    if os.name == 'nt' and 'pid' not in payload and 'created_ticks' not in payload:
        try:
            from parent_process import current_creation_ticks
            payload['pid'] = os.getpid()
            payload['created_ticks'] = current_creation_ticks()
        except OSError:
            pass
    try:
        with path.open('x', encoding='utf-8') as stream:
            json.dump(payload, stream)
            # On the disk before anything changes: a PC that loses power left an empty lock that nobody could clear.
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if state_files.is_read_only_reservation_file(path):
            moved = path.with_name(f'.pfdm-ro-{os.getpid()}-{uuid.uuid4().hex}.tmp')
            try:
                os.rename(path, moved)
            except OSError:
                moved = None
            if moved is not None:
                if not state_files.is_read_only_reservation_file(moved):
                    try:
                        os.rename(moved, path)
                    except OSError:
                        pass
                else:
                    try:
                        with path.open('x', encoding='utf-8') as stream:
                            json.dump(payload, stream)
                        moved.unlink(missing_ok=True)
                        return
                    except FileExistsError:
                        moved.unlink(missing_ok=True)
                    except Exception:
                        try:
                            os.rename(moved, path)
                        except OSError:
                            pass
                        raise
        holder = state_files.describe_reservation(path)
        own = state_files.own_session_words(path)
        raise RuntimeError((own + ' ' if own else '') + refused + (' ' + holder if holder else '')) from None


def owned_permission_activity(activities, package):
    """Return the resumed permission record only when its launcher is our app."""
    resumed = re.search(r'^\s*ResumedActivity:\s*(ActivityRecord\{[^\n]+\})', activities, re.M)
    if not resumed or not re.search(r'com\.android\.permissioncontroller/\.permission\.ui\.GrantPermissionsActivity\s', resumed[1]):
        return None
    for block in re.split(r'(?=^\s*\* Hist\s+#\d+:)', activities, flags=re.M)[1:]:
        header = block.splitlines()[0]
        if resumed[1] not in header:
            continue
        origin = re.search(r'\blaunchedFromPackage=([^\s]+)', block)
        return resumed[1] if origin and origin[1] == package else None
    return None

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def command(yaw, pitch, trigger=0, buttons=0, stick_x=0, stick_y=0):
    values = (yaw, pitch, trigger, stick_x, stick_y)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError('Finite numeric pose/input required.')
    if abs(yaw) > 180 or abs(pitch) > 180 or not 0 <= trigger <= 1:
        raise ValueError('Pose or trigger outside the supported range.')
    if isinstance(buttons, bool) or not isinstance(buttons, int) or not 0 <= buttons <= 4095:
        raise ValueError('Invalid controller button mask.')
    if abs(stick_x) > 1 or abs(stick_y) > 1:
        raise ValueError('Stick outside -1..1.')
    return f'{yaw:.6f} {pitch:.6f} {trigger:.6f} {buttons} {stick_x:.6f} {stick_y:.6f}'

def verify_build():
    receipt = json.loads((HERE / 'build/receipt.json').read_text(encoding='utf-8'))
    if receipt.get('firmware') != FIRMWARE or receipt.get('abi') != 'arm64-v8a':
        raise RuntimeError('Build does not match the supported firmware/ABI.')
    for name, expected in receipt['sha256'].items():
        path = (HERE / name).resolve()
        if not path.is_relative_to(HERE):
            raise RuntimeError('Invalid build receipt path.')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError("Some of the Manager's files do not match this version (" + name + "). Reinstall the Manager, then try again.")
    home_sources = ROOT / '.tools/inspection/g04-threechannels-20261022/runtime'
    for name, expected in receipt.get('home_source_sha256', {}).items():
        path = (ROOT / name).resolve()
        if not path.is_relative_to(home_sources) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError("Some of the Manager's files do not match this version (" + name + "). Reinstall the Manager, then try again.")
    return receipt

class ControllerUnavailable(RuntimeError):
    """Native publisher refused physical connections before publishing input."""


def left_to_physical_controller(report, lines):
    """True when a controller helper ended without RESTORED only because a physical controller took over.

    A physical controller switched on during the session ends our connection (the takeover is established there,
    before the helpers are stopped). Each helper then puts its own writes back (PAYLOAD_RESTORED) and finds the
    controllers active again, which is the person's controller and not something left behind, so it does not print
    RESTORED: seen on the right helper and on the left one."""
    return bool((report.get('physical_controller_took_over') or report.get('connection_interrupted_by_charging'))
                and any(line.startswith('PAYLOAD_RESTORED ') for line in lines)
                and any(line.startswith('POLICY_AFTER active=1') for line in lines))


class Session:
    AWAKE_WAIT_SECONDS = 90
    # Every control session starts the keep-awake lease (Binder 13/14) and the owner: on an untested
    # firmware only as firmware_identity.decide allows. Entry points that use plain Android commands set ANY.
    firmware_policy = REVIEWED
    owner_wait_seconds = 30   # how long close() waits for the owner to restore and exit (shorter when the person asked to stop)

    def __init__(self, app='heresphere', status=None, *, endpoint=None, serial=None, gameplay=False, seconds=1800, bridge=True, adopt=False):
        if app not in APPS and app != 'home':
            raise ValueError('Unsupported app; target must already be debuggable.')
        self.endpoint = endpoint
        self.serial = serial
        self.transport_resolved = False
        if endpoint is not None and not re.fullmatch(r'[A-Za-z0-9_.:\-]{1,160}', endpoint):
            raise ValueError('Invalid explicit ADB endpoint.')
        self.app = app
        self.gameplay = gameplay
        self.bridge = bridge
        self.adopt = adopt
        if isinstance(seconds,bool) or not isinstance(seconds,int) or seconds not in (0,) and not 10<=seconds<=2400:
            raise ValueError('Session duration must be 0 or 10..2400 seconds.')
        self.seconds=seconds
        self.name, self.package, self.activity = APPS[app] if app != 'home' else ('Home', 'com.yvr.spatialhome', 'com.yvr.launchersdk.UnityPlayerActivity')
        self.adb = ROOT / '.tools/android/platform-tools/adb.exe'
        self.status = status or (lambda text: None)
        self.id = 'standalone-' + uuid.uuid4().hex
        self.output = ROOT / 'HeadsetLauncher/state' / self.id
        self.reservation = ROOT / 'HeadsetLauncher/state/headset-reserva.json'
        self.report = {'session': self.id, 'app': self.package, 'started': utc(), 'candidate': True,
                       'input_method': 'publisher-and-debugger' if bridge else 'publisher-only'}
        self.owner = self.producer = None
        self.port = self.pid = None
        self.boot = self.hands = None
        self.firmware = None
        self.reserved = self.remote_written = self.launched = False
        self.preview_written = False
        self.previews = []
        self.debug_baseline = {}
        self.rows = []
        self.messages = queue.Queue()
        self.reader_done = threading.Event()
        self.pose = (0.0, 0.0)
        self.held = (0.0, 0)
        self.lock = threading.RLock()
        self.close_lock = threading.RLock()
        self.logs = []
        self.closed = False
        self._view_endpoint = None
        self._view_socket = None
        self.controller_unavailable = False
        self.cursor_on_controller_refusal = False

    def connect(self):
        # Resolve once before the first device command. Never silently rebind
        # an active session across a reboot: identity() retains its boot check.
        with self.lock:
            if not self.transport_resolved:
                if self.serial is None:
                    self.serial = load_installation_config(ROOT)['HeadsetSerial']
                self.status('Connecting to the headset over %s…'%('USB' if transport.MODE=='USB' else 'Wi-Fi'))
                connection=resolve_transport(self.serial,self.endpoint)
                self.endpoint=connection['endpoint']
                self.report['transport']=connection
                self.transport_resolved=True
        return self.endpoint

    def adb_run(self, *args, check=True, timeout=20):
        self.connect()
        p = subprocess.run([str(self.adb), '-s', self.endpoint, *map(str, args)],
                           capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, creationflags=NO_WINDOW)
        if check and p.returncode:
            raise RuntimeError(p.stdout.strip() + '\n' + p.stderr.strip())
        return p.stdout.strip()

    def shell(self, *args, **kwargs):
        # A setting never written on this headset reads as the headset's own default, not as `null`.
        return setting_defaults.effective(args, self.adb_run('shell', *args, **kwargs))

    IDENTITY_TRIES = 3
    IDENTITY_PAUSE = 1.0

    def identity_again(self):
        """The identity read that opens the restorations at the end of a session or of the control. One adb hiccup there
        could skip every restoration (hand tracking stayed off), so it is read up to three times, a second apart,
        before the restorations are given up."""
        for attempt in range(self.IDENTITY_TRIES):
            try:
                return self.identity()
            except Exception:
                if attempt == self.IDENTITY_TRIES - 1:
                    raise
                time.sleep(self.IDENTITY_PAUSE)

    def identity(self):
        serial = self.shell('getprop', 'ro.serialno')
        firmware = self.shell('getprop', 'ro.build.display.id')
        boot = self.shell('settings', 'get', 'global', 'boot_count')
        if self.firmware is None:
            # Decided once per session; later reads only compare with the latched firmware, so a
            # removed acknowledgement can never skip this session's own cleanup.
            status, runtime = decide_firmware(firmware, self.firmware_policy, self._read_runtime)
            self.report['firmware_status'] = status
            if runtime is not None:
                self.report['runtime_identity'] = runtime
        if serial != self.serial or (self.firmware is not None and firmware != self.firmware) or not boot.isdecimal() or (self.boot is not None and boot != self.boot):
            raise RuntimeError(f'Headset identity/firmware/boot changed: {serial} {firmware} {boot}')
        self.boot = boot
        self.firmware = firmware
        return {'serial': serial, 'firmware': firmware, 'boot': boot, 'endpoint': self.endpoint}

    def _read_runtime(self):
        """The VR runtime identity (read-only `sha256sum` of two system files), for an untested firmware only."""
        return firmware_identity.read(lambda command: self.shell(command, check=False, timeout=30))

    def inspect(self):
        result = self.identity()
        data = self.shell('dumpsys', 'package', self.package)
        flags = re.search(r'(?m)^\s*flags=\[([^\]]+)\]', data)
        result['debuggable'] = bool(flags and 'DEBUGGABLE' in flags[1].split())
        result['running'] = self.shell('pidof', self.package, check=False)
        result['package'] = self.package
        result['package_path'] = self.shell('pm', 'path', self.package)
        return result

    def _owner_stop_reason(self):
        """What the person can do when the headset owner refused to start, from its own error line."""
        last = ''
        for name in ('owner.err', 'owner.stderr.txt'):
            try:
                lines = [line.strip() for line in (self.output / name).read_text(encoding='utf-8', errors='replace').splitlines()]
            except OSError:
                continue
            last = next((line for line in reversed(lines) if line), last)
        # The owner refuses to start on a low battery; say why, not only to inspect a file.
        if 'Battery below40% without external power' in last:
            return 'The headset battery is below 40 %. Put it on its charger or dock, or charge it to at least 40 %, then try again.'
        if 'Battery below25% on a computer USB port' in last:
            return ("The headset battery is below 25 % on this PC's USB port, which cannot keep it charged. "
                    'The session stopped and the headset is left asleep to charge. Put it on its charger to go on.')
        if 'falling on the charger' in last:
            return ('The headset battery fell to 25 % while on its charger, so the charger is not giving it enough power. '
                    'The session stopped so the battery can charge. Use the charger that came with the headset, or one of at least 30 W.')
        if 'Battery below30%' in last:
            return 'The headset battery is below 30 %. Charge it to at least 30 %, then try again.'
        if 'Temperature unavailable or outside0..44.9C' in last:
            return 'The headset battery is too warm (45 °C or more), or its temperature could not be read. Let it cool down, then try again.'
        if 'owns the mutex' in last:
            return 'Another mirror or control session is using the headset. Stop it, then try again.'
        if last and not (self.output / 'owner/result.json').is_file():
            # It refused before it had anything to report: its own last line is all there is.
            return 'The headset could not be prepared: ' + re.sub(r'^[A-Za-z_.]*(?:Error|Exception|Exit): ', '', last)[:240]
        return 'Headset owner stopped: inspect owner/result.json.'

    def _wait(self, predicate, seconds, message, *, on_timeout=RuntimeError, interval=.2):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            if self.owner is not None and self.owner.poll() is not None:
                raise RuntimeError(self._owner_stop_reason())
            time.sleep(interval)
        raise on_timeout(message)

    def _json(self, path):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    def _release_own_reservation(self):
        if not self.reserved:
            return
        current = self._json(self.reservation)
        if current and current.get('sessao') == self.id:
            self.reservation.unlink(missing_ok=True)
        self.reserved = False

    def _auto_recover_other_boot(self):
        """Recover leftovers from a session interrupted by a headset reboot before reading this session's baseline."""
        import reset_control
        state = Path(self.reservation).parent if getattr(self, 'reservation', None) else reset_control.STATE
        recovered = reset_control.auto_recover_other_boot(self, state)
        if recovered is not None:
            self.report['auto_recovered_other_boot'] = recovered
        return recovered

    def start(self):
        verify_build()
        info = self.inspect()
        if self.bridge and not info['debuggable']:
            raise RuntimeError('This installed app does not allow Android debugging. Its APK will not be changed.')
        if info['running'] and not self.adopt:
            raise RuntimeError('Close this game before starting a new control session.')
        if self.adopt and not info['running'].isdecimal():
            raise RuntimeError('One existing game process is required to attach without restarting it.')
        self.debug_baseline = {k: self.shell('settings', 'get', 'global', k) for k in ('debug_app', 'wait_for_debugger')}
        if self.debug_baseline['debug_app'] not in ('null', ''):
            raise RuntimeError('Another Android debug app is configured; leave that session untouched.')
        reservation = {'sessao': self.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                       'fim_previsto_utc': (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=self.seconds)).isoformat() if self.seconds else None,
                       'o_que_vai_mudar': 'Standalone input candidate, right controller; restore on Stop'}
        write_reservation(self.reservation, reservation)
        self.reserved = True
        try:
            self._auto_recover_other_boot()
            self.hands = self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled')
            if self.hands not in ('0', '1'):
                raise RuntimeError('Hand-tracking baseline could not be read.')
        except Exception:
            self._release_own_reservation()
            raise
        import extreme_state
        self.hands = extreme_state.hands_for_session(self.hands)   # extreme saving's file open: its saved hands, not our 0
        self.output.mkdir(parents=True, exist_ok=False)
        self.report['baseline'] = {**info, 'hands': self.hands, 'debug': self.debug_baseline}
        self.name_agent_session()
        from box_discovery import start_if_requested
        self.box_holder = start_if_requested(self)
        self.status('Preparing headset')
        for name in ('owner.stdout.txt', 'owner.stderr.txt'):
            self.logs.append((self.output / name).open('w', encoding='utf-8'))
        self.owner = subprocess.Popen([sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'),
                                      '--execute', '--tracking', '1', '--seconds', str(self.seconds), '--parent-pid', str(os.getpid()),
                                      '--output', str(self.output / 'owner')],
                                     stdout=self.logs[0], stderr=self.logs[1], env=transport.owner_env(self), creationflags=NO_WINDOW)
        self._wait(lambda: self._json(self.output / 'owner/ready.json'), 20, 'Owner did not become ready.')
        # Firmware 190 may retain the Home's old tracking mode on a direct 0->1
        # request. Use the project's documented transition, observing 0 first.
        self.shell('settings', 'put', 'system', 'vr_tracking_enabled', '0')
        self._wait(lambda: (self._json(self.output / 'owner/live.json') or {}).get('tracking_setting') == '0',
                   25, 'Tracking transition to 0 was not observed.')
        self.shell('settings', 'put', 'system', 'vr_tracking_enabled', '1')
        self.identity()
        if self.bridge:
            from helper_install import ensure_helper
            ensure_helper(self)
        self.adb_run('push', str(HERE / 'build/preview'), REMOTE_PREVIEW)
        self.preview_written = True
        self.shell('chmod', '755', REMOTE_PREVIEW)
        try:
            self._start_controller_waiting()
        except ControllerUnavailable as exc:
            if not self.cursor_on_controller_refusal:
                raise
            self.report['home_cursor_fallback'] = str(exc)
            self.status("A physical controller is awake, so the cursor uses the Home's own pointer.")
        # Reuse the owner's existing cold-start protocol: firmware 190 can
        # crash LayerState::getDumpInfo while a VR client creates its layers.
        # Keep runtime dumps paused for this owned app lifetime. Settings,
        # battery and lease checks continue; cached native readings are marked.
        (self.output / 'owner/dump.pause').write_text('Standalone app lifetime', encoding='ascii')
        self._wait(lambda: (self.output / 'owner/dump.pause.ack').exists(), 12,
                   'Owner did not acknowledge the native-dump pause.')
        self.report['native_dump_paused_during_app'] = True
        self.status('Opening ' + self.name)
        if self.adopt:
            if self.shell('pidof', self.package, check=False) != info['running']:
                raise RuntimeError('Existing game process changed during preparation; left untouched.')
            self.report['adopted_pid'] = info['running']
        else:
            self.launched = True
            self.shell('am', 'start', *(['-D'] if self.bridge else []), '-n', self.package + '/' + self.activity)
        self.pid = self._wait(lambda: self.shell('pidof', self.package, check=False), 15, 'Game did not start.')
        if not self.pid.isdecimal():
            raise RuntimeError('Expected one game process.')
        if self.bridge:
            self._load_bridge()
            self.shell('am', 'clear-debug-app')
        if not self.controller_unavailable:
            self.send(0, 0)
        self.status('Ready · Home cursor · motion controllers unavailable' if self.controller_unavailable else
                    'Ready · two controllers · desktop play' if self.gameplay else 'Ready · right controller · experimental')
        self.report['ready'] = utc()
        self.report['tracking_effective_at_ready'] = self._json(self.output / 'owner/live.json')
        self._save()
        def supervise():
            while not self.closed:
                if self.owner.poll() is not None or (not self.controller_unavailable and self.producer.poll() is not None):
                    self.status('Session ended · restoring headset')
                    errors = self.close()
                    self.status('Stopped · headset restored' if not errors else 'Check cleanup: ' + '; '.join(errors))
                    return
                time.sleep(.25)
        threading.Thread(target=supervise, daemon=True).start()
        return self

    def name_agent_session(self):
        """Ends any game agent an earlier session left behind and names this session for the next attach."""
        try:
            self.shell('setprop', AGENT_PROPERTY, self.id)
            self.agent_named = True
        except Exception as exc:
            self.report['agent_property_error'] = str(exc)

    def _load_bridge(self):
        if self.shell('getprop', AGENT_PROPERTY) != self.id:
            self.name_agent_session()
        previous_log = self.adb_run('logcat', '-d', '--pid=' + self.pid, '-s', 'PFDM_STANDALONE:I')
        previous_starts = previous_log.count('START pid=')
        self.port = self.adb_run('forward', 'tcp:0', 'jdwp:' + self.pid)
        if not self.port.isdecimal():
            raise RuntimeError('ADB did not allocate a debugger port.')
        try:
            library = self.shell('pm', 'path', HOST)
            if not library.startswith('package:/data/app/') or not library.endswith('/base.apk') or '\n' in library:
                raise RuntimeError('Unexpected path for our own native host.')
            library = library[len('package:'):-len('/base.apk')] + '/lib/arm64/libpfdm_standalone.so'
            if not re.fullmatch(r'/data/app/[A-Za-z0-9_~=+-]+/pt\.pfdm\.standaloneinput-[A-Za-z0-9_~=+-]+/lib/arm64/libpfdm_standalone\.so', library):
                raise RuntimeError('Unexpected path for our own native host.')
            jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
            self.status('Connecting controls')
            loaded = subprocess.run([jdk['java'], '--add-modules', 'jdk.jdi', '-cp', str(HERE / 'build'),
                                     'LoadAgent', library, self.port], capture_output=True, text=True, errors='replace',
                                    timeout=35, creationflags=NO_WINDOW)
            self.report['debugger'] = {'code': loaded.returncode, 'stdout': loaded.stdout, 'stderr': loaded.stderr}
            if loaded.returncode or 'LOADED ' not in loaded.stdout or 'DISPOSED ' not in loaded.stdout:
                raise RuntimeError('Input bridge did not load: ' + loaded.stdout + loaded.stderr)
        finally:
            if self.port:
                port = self.port
                try:
                    self.adb_run('forward', '--remove', 'tcp:' + port)
                    self.port = None
                except Exception as exc:
                    self.report['debugger_forward_remove_error'] = str(exc)
        def active_bridge():
            log = self.adb_run('logcat', '-d', '--pid=' + self.pid, '-s', 'PFDM_STANDALONE:I')
            self.report['agent_initial_log'] = log
            # A prior attach in a retained process must not satisfy this load.
            return log.count('START pid=') > previous_starts and 'ACTIVE input=1 right=1' in log.rsplit('START pid=',1)[-1]
        self._wait(active_bridge, 6, 'Library loaded, but effective controller input was not confirmed.')

    def _start_controller_waiting(self):
        """_start_controller, waiting up to AWAKE_WAIT_SECONDS while a physical controller is moving: one woken by the
        session that just ended, or shaken by its own identification pulses, falls asleep again within about a
        minute. Without a Cursor mode fallback to go to, waiting beats refusing at once."""
        deadline = time.monotonic() + self.AWAKE_WAIT_SECONDS
        while True:
            try:
                return self._start_controller()
            except ControllerUnavailable:
                if self.cursor_on_controller_refusal or time.monotonic() >= deadline or self.closed:
                    raise
                self.report.setdefault('physical_wait', []).append(utc())
                self.status('Waiting for the controllers to go to sleep. Put them down…')
                time.sleep(5)

    def _start_controller(self):
        # A refused peer published nothing. Retrying still uses the same native
        # guard; it must never queue old input or overwrite a running publisher.
        if self.producer is not None:
            if self.producer.poll() is None:
                raise RuntimeError('Controller is already running.')
            if not self.controller_unavailable:
                raise RuntimeError('The previous controller ended unexpectedly; restart the session.')
            if not self.reader_done.wait(2):
                raise RuntimeError('The refused controller reader has not stopped.')
            if self.producer.stdin and not self.producer.stdin.closed:
                self.producer.stdin.close()
            self.report.setdefault('controller_attempts', []).append({
                'rc': self.producer.returncode, 'log': list(self.rows)})
        self.rows = []
        self.reader_done.clear()
        while True:
            try:self.messages.get_nowait()
            except queue.Empty:break
        self.adb_run('push', str(HERE / 'build/controller'), REMOTE)
        self.remote_written = True
        self.shell('chmod', '755', REMOTE)
        self.producer = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T', REMOTE, *(['--dual'] if self.gameplay else []),'--seconds',str(self.seconds)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        def reader():
            try:
                for line in self.producer.stdout:
                    line = line.rstrip()
                    self.rows.append({'utc': utc(), 'line': line})
                    if line.startswith(('COMMAND ','INVALID','LIVE right=1 ','READY','REFUSED')):
                        self.messages.put(line)
            finally:
                self.reader_done.set()
        threading.Thread(target=reader, daemon=True).start()
        deadline = time.monotonic() + 12
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError(helper_reason(self.rows, 'The virtual controllers did not become ready', timed_out=True))
            try:
                line = self.messages.get(timeout=.2)
            except queue.Empty:
                if self.producer.poll() is not None:
                    lines = [row['line'] for row in self.rows]
                    if self.producer.returncode == 5 and 'REFUSED physical controllers connected' in lines and not any(line.startswith('READY ') for line in lines):
                        self.controller_unavailable = True
                        raise ControllerUnavailable('A physical controller stayed awake, so the virtual controllers were not started. Switch the controllers off, or start Motion controllers from the Home and open the game from there.')
                    raise RuntimeError(helper_reason(self.rows, 'The virtual controllers were refused'))
                continue
            if line.startswith('LIVE right=1 '):
                break
        self.shell(REMOTE, '--hands', '0')
        self.controller_unavailable = False

    def send(self, yaw, pitch, trigger=0, buttons=0, stick_x=0, stick_y=0):
        text = command(yaw, pitch, trigger, buttons, stick_x, stick_y)
        with self.lock:
            if self.closed or self.producer is None or self.producer.poll() is not None:
                raise RuntimeError('Controller is not running.')
            if any(self.held) and (yaw, pitch) != self.pose:
                raise ValueError('Release at the held pose before moving.')
            self.producer.stdin.write(text + '\n')
            self.producer.stdin.flush()
            deadline = time.monotonic() + 3
            while True:
                if time.monotonic() > deadline:
                    raise RuntimeError('Controller acknowledgement missing; gesture was not repeated.')
                try:
                    line = self.messages.get(timeout=.1)
                except queue.Empty:
                    continue
                if line.startswith('INVALID'):
                    raise RuntimeError(line)
                if line.startswith('COMMAND '):
                    break
            self.pose = (yaw, pitch)
            self.held = (trigger, buttons)

    def pulse(self, *, trigger=0, buttons=0):
        with self.lock:
            if any(self.held):
                raise ValueError('Release the held input first.')
            yaw, pitch = self.pose
            try:
                self.send(yaw, pitch, trigger, buttons)
                time.sleep(.18)
            finally:
                if not self.closed:
                    self.send(yaw, pitch, 0, 0)

    def send_game(self, left, right, *, view=None):
        """One complete two-hand sample, including held inputs and spatial poses."""
        from game_input import dual_command
        text = dual_command(left, right)
        if view is not None:
            vy,vp=view
            if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in view) or abs(vy)>180 or abs(vp)>85:
                raise ValueError('Invalid view angles.')
            text += f' {vy:.6f} {vp:.6f}'
        if not self.gameplay:
            raise RuntimeError('This session was not started with two controllers.')
        with self.lock:
            if self.closed or self.producer is None or self.producer.poll() is not None:
                raise RuntimeError('Controller is not running.')
            self.producer.stdin.write(text + '\n')
            self.producer.stdin.flush()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try: line = self.messages.get(timeout=.05)
                except queue.Empty: continue
                if line.startswith('INVALID'): raise RuntimeError(line)
                if line.startswith('COMMAND duo '):
                    self.pose = (right.yaw, right.pitch)
                    self.held = (right.trigger, right.buttons)
                    return
            raise RuntimeError('Controller acknowledgement missing; input was not repeated.')

    def set_view_offset(self, yaw, pitch=0.0):
        """Rotate the headset view through the session owner's view-keeper helper (no dumpsys)."""
        if self.closed:
            return False
        if isinstance(yaw, bool) or isinstance(pitch, bool) or not (math.isfinite(yaw) and math.isfinite(pitch)):
            raise ValueError('Finite numeric view offset required.')
        yaw = ((float(yaw) + 180.0) % 360.0) - 180.0
        pitch = max(-85.0, min(85.0, float(pitch)))
        endpoint = getattr(self, '_view_endpoint', None)
        if endpoint is None:
            ready = self._json(self.output / 'owner/ready.json') or {}
            port = ready.get('view_port')
            token = ready.get('view_token')
            if isinstance(port, int) and 1 <= port <= 65535 and isinstance(token, str) and token:
                endpoint = (port, token)
                self._view_endpoint = endpoint
            else:
                return False
        sock = getattr(self, '_view_socket', None)
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._view_socket = sock
        port, token = endpoint
        try:
            sock.sendto(f'{token} {yaw:.3f} {pitch:.3f}'.encode('ascii'), ('127.0.0.1', port))
            return True
        except OSError:
            return False

    def _close_view_socket(self):
        sock = getattr(self, '_view_socket', None)
        self._view_socket = None
        self._view_endpoint = None
        if sock is not None:
            try: sock.close()
            except OSError: pass

    def _save(self):
        self.report['producer'] = list(self.rows)
        try:
            import workarounds
            self.report['fixes_off'] = workarounds.switched_off()
        except Exception:
            pass
        (self.output / 'session.json').write_text(json.dumps(self.report, indent=2), encoding='utf-8')

    def close(self):
        with self.close_lock:
            return self._close()

    # A power mode, an immersion or a Home read also runs the owner, and its end would make the headset say
    # "The session was stopped from the PC." after every Eco or Default. Those have no session for the person, so they
    # end without a word, as the warm-up does (owner.stopped_from_pc, stop.quiet).
    quiet_stop = False

    def _request_owner_stop(self):
        if self.quiet_stop:
            (self.output / 'owner/stop.quiet').write_text('Quiet', encoding='ascii')
        (self.output / 'owner/stop.request').write_text('Stop', encoding='ascii')
    stop_notice_wait_seconds = 3.0

    def _notify_stop_before_disconnect(self):
        # Show 'The session was stopped from the PC.' before disconnecting the virtual controllers,
        # otherwise the headset shows 'The left controller is not connected...' first.
        if (self.owner is None or self.producer is None or self.quiet_stop or self._takeover_requested()
                or self.report.get('physical_controller_took_over')):
            return
        owner_dir = self.output / 'owner'
        if not (owner_dir / 'ready.json').is_file():
            return
        poll = getattr(self.owner, 'poll', None)
        if callable(poll) and poll() is not None:
            return
        notice = owner_dir / 'stop.notice'
        ack = owner_dir / 'stop.notice.ack'
        try:
            notice.write_text('Stop', encoding='ascii')
        except OSError:
            return
        deadline = time.monotonic() + self.stop_notice_wait_seconds
        while time.monotonic() < deadline and not ack.exists():
            if callable(poll) and poll() is not None:
                break
            time.sleep(0.05)

    def _stop_producer(self):
        # Also used when control is switched off and the picture stays: the
        # same EOF and the same RESTORED receipt, without closing the session.
        if self.producer.poll() is None:
            try:
                self.producer.stdin.write('stop\n')
                self.producer.stdin.flush()
                self.producer.stdin.close()
            except (BrokenPipeError, OSError) as exc:
                # A native peer can already be restoring after its
                # connection helper stopped. Its final receipt decides.
                self.report['producer_stop_transport_error'] = str(exc)
        try: self.producer.wait(timeout=15)
        except subprocess.TimeoutExpired:
            # Left running, the helper keeps the virtual controllers connected and blocks every later session.
            self.report['producer_ended_after_timeout'] = True
            self.producer.kill()
            try:
                # Ask first: the helper restores what it changed when it is asked to end. Force only what is left.
                name = REMOTE.rsplit('/', 1)[1]
                left = self.shell('pidof', name, check=False, timeout=5).split()
                if left and all(p.isdecimal() for p in left):
                    self.shell('kill', *left, check=False, timeout=5); time.sleep(3)
                    left = self.shell('pidof', name, check=False, timeout=5).split()
                    if left and all(p.isdecimal() for p in left): self.shell('kill', '-9', *left, check=False, timeout=5)
            except Exception as exc: self.report['producer_end_error'] = str(exc)
            raise RuntimeError('The controller helper did not stop in time and was ended.')
        self.reader_done.wait(timeout=2)
        self.report['producer_restored'] = any(r['line'] == 'RESTORED' for r in self.rows)
        # Exit 5 with this exact receipt is the native read-only
        # preflight, before any pose/state/connection publication.
        # Keep it distinct from successful restoration and from a
        # process that became ready and subsequently failed.
        lines = [r['line'] for r in self.rows]
        refused_before_publish = (
            self.producer.returncode == 5
            and 'REFUSED physical controllers connected' in lines
            and not any(line.startswith('READY ') for line in lines)
            and not self.report['producer_restored'])
        if refused_before_publish:
            self.report['producer_not_started'] = True
            return
        # The virtual controllers have left the headset: their battery lines no longer count as real controllers.
        from headset_battery import note_virtual_controllers_ended
        note_virtual_controllers_ended(self)
        if any(r['line']=='VIEW_CHANGED' for r in self.rows):
            self.report['view_restored']=any(r['line']=='VIEW_RESTORED' for r in self.rows)
            if not self.report['view_restored']:raise RuntimeError('Head-view baseline restoration is unconfirmed.')
        if self.producer.returncode != 0 or not self.report['producer_restored']:
            if left_to_physical_controller(self.report, lines):
                self.report['producer_side_left_to_physical_controller'] = True
                return
            raise RuntimeError('No RESTORED acknowledgement.')

    def _restore_hands(self):
        return self.shell(REMOTE, '--hands', self._hands_restore_target())

    def _takeover_requested(self):
        owner = self.output / 'owner'
        return (owner/'takeover.request').is_file() or (owner/'human-present.request').is_file()

    def _hands_restore_target(self):
        takeover = self._takeover_requested() or bool((self._json(self.output / 'owner/result.json') or {}).get('human_takeover'))
        return '1' if takeover else self.hands

    def _close(self):
        if self.closed:
            return self.report.get('cleanup_errors', [])
        self.closed = True
        msg_stop = getattr(self, 'message_stop', None)
        if msg_stop is not None:
            msg_stop.set()
        join = getattr(self, '_join_widget_beside', None)  # live sessions: a widget staged beside a switch-on
        if join:
            join()
        self._close_view_socket()
        errors = []
        # Seconds per step, kept in the report.
        steps = self.report.setdefault('close_seconds', [])
        def attempt(label, action):
            started = time.monotonic()
            try:
                return action()
            except Exception as exc:
                errors.append(label + ': ' + str(exc))
                return None
            finally:
                steps.append([label, round(time.monotonic() - started, 2)])
        batch = getattr(self, '_keyboard_batch', None)
        if batch is not None:
            # EOF first: a text batch in flight stops between key reports, and
            # its own keyboard and layout provider are removed before the rest.
            batch.cancel()
            attempt('temporary keyboard', batch.close)
        attempt('stop notice', self._notify_stop_before_disconnect)
        hook = getattr(self, '_before_producer_stop', None)
        if hook:
            attempt('live session cleanup', hook)
        if getattr(self, 'box_holder', None) and attempt('Dream Box discovery', self.box_holder.stop) is False:
            errors.append('Dream Box discovery restoration was not confirmed.')
        # The previews (Wi-Fi holder, displays-off client, sound) are separate processes; they stop
        # together instead of one after the other (about 1 s of every stop).
        previews = list(getattr(self, 'previews', []))
        stopped = {}
        def stop_preview(index, preview):
            stopped[index] = attempt('preview', preview.stop)
        waits = [threading.Thread(target=lambda index=index, preview=preview: stop_preview(index, preview), daemon=True)
                 for index, preview in enumerate(previews)]
        for wait in waits:
            wait.start()
        for wait in waits:
            wait.join(timeout=60)
        for index in range(len(previews)):
            if stopped.get(index) is not True:
                errors.append('Native preview shutdown is unconfirmed.')
        if self.producer is not None:
            attempt('controller', self._stop_producer)
        same = attempt('identity', self.identity_again) if self.reserved else None
        if same:
            # Tell every agent of this session to restore its process-local input device and exit.
            if getattr(self, 'agent_named', False):
                attempt('agent stop', lambda: self.shell('setprop', AGENT_PROPERTY, 'stopped-' + self.id))
            if self.pid:
                self.report['agent_log'] = attempt('agent log', lambda: agent_log_settled(
                    lambda: self.adb_run('logcat', '-d', '--pid=' + self.pid, '-s', 'PFDM_STANDALONE:I')))
                from live_session import agent_restored
                self.report['agent_restored_before_game_close'] = agent_restored(self.report['agent_log'])
                if self.bridge and self.adopt and not self.report['agent_restored_before_game_close']:
                    if self.shell('pidof', self.package, check=False) == self.pid:
                        errors.append('Input-device restoration in the retained game is unconfirmed.')
            if self.launched:
                # force-stop alone can leave the system-owned permission Activity
                # on top. Cancel only our own resumed request, before closing its app.
                def cancel_owned_permission():
                    before = self.shell('dumpsys', 'activity', 'activities')
                    record = owned_permission_activity(before, self.package)
                    if not record:
                        return
                    self.report['permission_cleanup'] = {'record': record, 'action': 'Back'}
                    self.shell('input', '-d', '0', 'keyevent', '4')
                    after = self.shell('dumpsys', 'activity', 'activities')
                    cleared = record not in after
                    self.report['permission_cleanup']['removed'] = cleared
                    if not cleared:
                        raise RuntimeError('Owned permission request remains after cancellation; no repeat sent.')
                attempt('permission cancellation', cancel_owned_permission)
                attempt('game', lambda: self.shell('am', 'force-stop', self.package))
                running = attempt('game readback', lambda: self.shell('pidof', self.package, check=False))
                self.report['game_closed'] = running == ''
                if running:
                    errors.append('Game opened by this session is still running.')
            if self.bridge or self.launched:
                attempt('debug clear', lambda: self.shell('am', 'clear-debug-app'))
                for key, value in self.debug_baseline.items():
                    args = ('delete', 'global', key) if value == 'null' else ('put', 'global', key, value)
                    attempt('debug baseline ' + key, lambda args=args: self.shell('settings', *args))
                    actual = attempt('debug readback ' + key, lambda key=key: self.shell('settings', 'get', 'global', key))
                    if actual != value:
                        errors.append('Debug baseline mismatch: ' + key)
            if self.remote_written:
                attempt('hands', self._restore_hands)
                actual = attempt('hands readback', lambda: self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled'))
                target = self._hands_restore_target()
                self.report['hands_restore_target'] = target
                self.report['hands_restored'] = actual == target
                if actual != target:
                    errors.append('Hand tracking restoration target mismatch.')
                attempt('remove controller file', lambda: self.shell('rm', REMOTE))
            if getattr(self, 'preview_written', False):
                attempt('remove preview file', lambda: self.shell('rm', REMOTE_PREVIEW))
        hook = getattr(self, '_after_input_restore', None)
        if hook and same:
            attempt('attached input restoration', hook)
        if getattr(self, '_system_dialog_helper_owned', False):
            from system_dialog import cleanup
            attempt('system dialog helper removal', lambda:cleanup(self))
        if self.owner is not None:
            attempt('owner stop', self._request_owner_stop)
            attempt('owner wait', lambda: self.owner.wait(timeout=self.owner_wait_seconds))
            result = self._json(self.output / 'owner/result.json')
            # Its own record says whether everything went back. Its exit code does not: a stop on a low battery ends with an error
            # after putting everything back.
            self.report['owner_restored'] = bool(result and self.owner.returncode is not None and not result.get('cleanup_errors') and not result.get('release_timeout') and
                                                 all(result.get(k) is True for k in ('tracking_restored', 'sensor_restored', 'physical_off_restored_if_required')))
            if result is None and self.producer is None and self.owner.returncode not in (None, 0) and not (self.output / 'owner/ready.json').exists():
                self.report['owner_refused'] = True        # it changed nothing, and the start already says why
            elif not self.report['owner_restored']:
                errors.append('Owner restoration is unconfirmed; inspect owner/result.json.')
        hook = getattr(self, '_after_owner_restore', None)
        if hook and same:
            attempt('independent baseline readback', hook)
        if self.port:
            attempt('debugger forward', lambda: self.adb_run('forward', '--remove', 'tcp:' + self.port))
        for log in self.logs:
            log.close()
        if self.reserved:
            current = self._json(self.reservation)
            if current and current.get('sessao') == self.id:
                attempt('reservation', self.reservation.unlink)
            else:
                errors.append('Reservation changed; left untouched.')
        self.report['ended'] = utc()
        self.report['cleanup_errors'] = errors
        if self.output.exists():
            self._save()
        return errors


PCVR_BACKENDS = {'steamlink': 'Steam Link', 'virtualdesktop': 'Virtual Desktop'}
PCVR_RESERVATION_PREFIXES = {
    'steamlink': 'Steam Link connection:',
    'virtualdesktop': 'Virtual Desktop connection:',
}
GUEST_DEFAULT_SIZE = 720
GUEST_MAX_SIZES = {'2d': 1080, 'half_sbs': 720}
GUEST_DEFAULT_FPS = 30
GUEST_MAX_FPS = 30
GUEST_MAX_BIT_RATE = 8_000_000


def guest_video_options(video_options=None, *, view='2d'):
    """Modest Clean-mirror options for a view-only guest mirror beside PC VR Direct (never native)."""
    from stereo_view import checked_view
    view = checked_view(view)
    cap_size = GUEST_MAX_SIZES[view]
    source = dict(video_options or {})
    raw_size = source.get('max_size')
    if raw_size is None:
        max_size = min(GUEST_DEFAULT_SIZE, cap_size)
    elif raw_size in (0, 'native'):
        max_size = cap_size
    elif type(raw_size) is int and raw_size > 0:
        max_size = min(raw_size, cap_size)
    else:
        raise ValueError('Unknown guest mirror size: ' + repr(raw_size))
    raw_fps = source.get('max_fps')
    if raw_fps is None:
        max_fps = GUEST_DEFAULT_FPS
    elif type(raw_fps) is int and raw_fps > 0:
        max_fps = min(raw_fps, GUEST_MAX_FPS)
    else:
        raise ValueError('Unknown guest mirror frame rate: ' + repr(raw_fps))
    result = {'max_size': max_size, 'max_fps': max_fps}
    raw_rate = source.get('video_bit_rate')
    if raw_rate is not None:
        if type(raw_rate) is not int or raw_rate <= 0:
            raise ValueError('Unknown guest mirror bit rate: ' + repr(raw_rate))
        result['video_bit_rate'] = min(raw_rate, GUEST_MAX_BIT_RATE)
    if 'queue' in source and source['queue'] is not None:
        result['queue'] = source['queue']
    return result


class _TransientHostStatus(RuntimeError):
    """Raised when the PC VR host status.json is briefly empty, truncated, or locked during rewrite."""


def read_pcvr_host(reservation_path, *, host_run=None, host_stop_file=None, check_elsewhere=True):
    """Verify an active Steam Link or Virtual Desktop PC VR Direct connection that a guest mirror may join."""
    reservation_path = Path(reservation_path)
    if host_stop_file is not None and Path(host_stop_file).exists():
        raise RuntimeError('PC VR Direct is disconnecting. Wait for it to finish before mirroring.')
    if check_elsewhere:
        import state_files
        resolved = reservation_path.resolve()
        repo_root = resolved.parents[2] if len(resolved.parents) >= 3 else ROOT
        elsewhere = state_files.held_elsewhere(repo_root)
        if elsewhere is not None:
            holder = state_files.describe_reservation(elsewhere)
            extra = '; ' + holder if holder else ''
            raise RuntimeError('Another copy of the Manager holds the headset (' + str(elsewhere.parents[2]) + extra + ').')
    status_data = None
    backend = None
    if host_run is not None:
        host_run = Path(host_run)
        try:
            status_data = json.loads((host_run / 'status.json').read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            raise _TransientHostStatus('PC VR Direct is not connected yet. Wait until it connects, then try again.') from None
        if not isinstance(status_data, dict):
            raise RuntimeError('PC VR Direct status is unreadable.')
        backend = status_data.get('backend')
        if backend not in PCVR_BACKENDS:
            raise RuntimeError('Mirroring during PC VR Direct only supports Steam Link and Virtual Desktop connections.')
        phase = status_data.get('phase')
        if phase in ('stopping', 'stopped', 'finished'):
            raise RuntimeError('PC VR Direct is disconnecting. Wait for it to finish before mirroring.')
        if phase != 'connected':
            raise RuntimeError('Wait for PC VR Direct to finish connecting before starting the mirror.')
    try:
        record = json.loads(reservation_path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise RuntimeError('No active PC VR Direct connection holds the headset right now.') from None
    if not isinstance(record, dict):
        raise RuntimeError('The headset reservation is unreadable; cannot attach a view-only mirror.')
    if record.get('projeto') != 'PDFM_MANAGER':
        raise RuntimeError('The headset is reserved by another project; cannot attach a view-only mirror.')
    sid = record.get('sessao')
    if not isinstance(sid, str) or not re.fullmatch(r'standalone-[0-9a-f]{32}', sid):
        raise RuntimeError('The active headset reservation does not belong to a PC VR Direct connection.')
    note = str(record.get('o_que_vai_mudar') or '')
    if backend is not None:
        if not note.startswith(PCVR_RESERVATION_PREFIXES[backend]):
            raise RuntimeError('The headset is held by another session, not the active ' + PCVR_BACKENDS[backend] + ' connection.')
    else:
        for key, prefix in PCVR_RESERVATION_PREFIXES.items():
            if note.startswith(prefix):
                backend = key
                break
        if backend is None:
            raise RuntimeError('The headset is held by another session, not an active PC VR Direct connection.')
    if status_data is not None and status_data.get('session') and status_data.get('session') != sid:
        raise RuntimeError('The active PC VR Direct connection changed; start mirroring again.')
    pid, created_ticks = record.get('pid'), record.get('created_ticks')
    if type(pid) is int and type(created_ticks) is int:
        from parent_process import is_instance_alive
        if not is_instance_alive(pid, created_ticks):
            raise RuntimeError('The PC VR Direct connection is no longer running.')
    endpoint = status_data.get('endpoint') if isinstance(status_data, dict) else None
    if not (isinstance(endpoint, str) and re.fullmatch(r'[A-Za-z0-9_.:\-]{1,160}', endpoint)):
        endpoint = None
    return {
        'session': sid,
        'backend': backend,
        'backend_name': PCVR_BACKENDS[backend],
        'endpoint': endpoint,
        'pid': pid if type(pid) is int else None,
        'created_ticks': created_ticks if type(created_ticks) is int else None,
        'host_run': str(host_run) if host_run is not None else None,
        'reservation': str(reservation_path),
    }


class GuestMirrorSession(Session):
    """View-only Clean-mirror guest that joins an active PC VR Direct connection without owning the headset.

    Never creates or touches headset-reserva.json, never starts owner.py or a lease, never touches tracking,
    hands, displays, presence sensor, Wi-Fi locks or settings, and never calls dumpsys vrruntimeservice_native.
    """
    firmware_policy = ANY
    guest = True
    no_runtime_dump = True

    def __init__(self, *, host_run, host_stop_file=None, status=None, endpoint=None, serial=None,
                 video_view='2d', video_options=None, reservation=None, output=None, check_elsewhere=True):
        super().__init__('home', status=status, endpoint=endpoint, serial=serial,
                         gameplay=False, seconds=0, bridge=False, adopt=True)
        self.id = 'guest-mirror-' + uuid.uuid4().hex
        self.output = Path(output) if output is not None else ROOT / 'HeadsetLauncher/state' / self.id
        self.reservation = Path(reservation) if reservation is not None else ROOT / 'HeadsetLauncher/state/headset-reserva.json'
        self.host_run = Path(host_run)
        self.host_stop_file = Path(host_stop_file) if host_stop_file is not None else None
        self.check_elsewhere = bool(check_elsewhere)
        self.guest = True
        self.no_runtime_dump = True
        self.reserved = False
        self.owner = None
        self.producer = None
        self.video_engine = 'clean'
        self.wifi_mode = 'normal'
        self.panels_off = False
        self.audio_options = None
        self.video_view = video_view
        self.video_options = guest_video_options(video_options, view=video_view)
        self.view_tracking = '1'
        self.video_display = 0
        self.video_ready = False
        self.input_enabled = False
        self.input_ready = False
        self.input_changed_at = float('-inf')
        self.mode = 'view'
        self.mode_changing = False
        self.cursor = None
        self.native_route = False
        self.bridge_route = False
        self.active_package = None
        self.observed_package = None
        self.manual_cursor_override = False
        self.host_info = None
        self._transient_status_misses = 0
        self.report = {
            'session': self.id,
            'guest_mirror': True,
            'reservation_owned': False,
            'view_only': True,
            'started': utc(),
            'host_run': str(self.host_run),
            'video_engine': 'clean',
        }

    def connect(self):
        with self.lock:
            if not self.transport_resolved:
                if self.serial is None:
                    self.serial = load_installation_config(ROOT)['HeadsetSerial']
                self.status('Connecting to the headset for view-only mirroring…')
                connection = resolve_transport(self.serial, self.endpoint, write_cache=False)
                self.endpoint = connection['endpoint']
                self.report['transport'] = connection
                self.transport_resolved = True
        return self.endpoint

    def host_alive(self):
        """True while the PC VR Direct connection that owns the headset is still connected and not stopping."""
        if self.closed:
            return False
        expected = self.host_info.get('session') if isinstance(self.host_info, dict) else None
        try:
            info = read_pcvr_host(
                self.reservation,
                host_run=self.host_run,
                host_stop_file=self.host_stop_file,
                check_elsewhere=False,
            )
        except _TransientHostStatus:
            # A transient truncation/lock on status.json while the host reservation and process are still ours
            # must not immediately close the guest mirror; require repeated failures before giving up.
            try:
                res_info = read_pcvr_host(
                    self.reservation,
                    host_run=None,
                    host_stop_file=self.host_stop_file,
                    check_elsewhere=False,
                )
            except RuntimeError:
                self._transient_status_misses = 0
                return False
            if expected and res_info.get('session') != expected:
                self._transient_status_misses = 0
                return False
            self._transient_status_misses += 1
            return self._transient_status_misses < 3
        except RuntimeError:
            self._transient_status_misses = 0
            return False
        self._transient_status_misses = 0
        if expected and info.get('session') != expected:
            return False
        return True

    def start(self):
        info = read_pcvr_host(
            self.reservation,
            host_run=self.host_run,
            host_stop_file=self.host_stop_file,
            check_elsewhere=self.check_elsewhere,
        )
        self.host_info = info
        if self.endpoint is None and info.get('endpoint'):
            self.endpoint = info['endpoint']
        ident = self.identity()
        self.output.mkdir(parents=True, exist_ok=True)
        self.report['baseline'] = ident
        self.report['host_session'] = info['session']
        self.report['host_backend'] = info['backend']
        self.report['host_backend_name'] = info['backend_name']
        if os.name == 'nt':
            try:
                from parent_process import current_creation_ticks
                self.report['pid'] = os.getpid()
                self.report['created_ticks'] = current_creation_ticks()
            except OSError:
                pass
        self.report['ready'] = utc()
        self.status('View only · ' + info['backend_name'])
        self._save()
        return self

    def send(self, *args, **kwargs):
        raise RuntimeError('Guest mirroring during PC VR Direct is view-only; headset input is not allowed.')

    def send_game(self, *args, **kwargs):
        raise RuntimeError('Guest mirroring during PC VR Direct is view-only; headset input is not allowed.')

    def show_home(self):
        raise RuntimeError('Guest mirroring during PC VR Direct is view-only; headset navigation is not allowed.')

    def _close(self):
        if self.closed:
            return self.report.get('cleanup_errors', [])
        self.closed = True
        errors = []
        steps = self.report.setdefault('close_seconds', [])

        def attempt(label, action):
            started = time.monotonic()
            try:
                return action()
            except Exception as exc:
                errors.append(label + ': ' + str(exc))
                return None
            finally:
                steps.append([label, round(time.monotonic() - started, 2)])

        previews = list(getattr(self, 'previews', []))
        stopped = {}

        def stop_preview(index, preview):
            stopped[index] = attempt('preview', preview.stop)

        waits = [threading.Thread(target=lambda index=index, preview=preview: stop_preview(index, preview), daemon=True)
                 for index, preview in enumerate(previews)]
        for wait in waits:
            wait.start()
        for wait in waits:
            wait.join(timeout=60)
        for index in range(len(previews)):
            if stopped.get(index) is not True:
                errors.append('Raw mirror shutdown is unconfirmed.')
        self.report['ended'] = utc()
        self.report['cleanup_errors'] = errors
        if self.output.exists():
            self._save()
        return errors
