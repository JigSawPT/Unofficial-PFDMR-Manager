"""Emulated Touch controllers for PC VR games, driven from this PC.

Import is inert. One `EmulatedControllers` object serves one PC VR connection:

    prepare()  before SteamVR starts: registers our SteamVR driver and switches
               Steam Link's hand-tracking controllers off (both are undone later)
    start()    once SteamVR runs: starts the consumer that feeds the driver
    update()   new state of both hands, relative to the headset
    close()    stops the consumer; the controllers disconnect
    restore()  after SteamVR closed: unregisters the driver and puts the
               SteamVR setting back exactly as it was

Why both changes are needed (measured with three games): with hand
tracking on, Steam Link creates its own hand controllers and games use those
instead of ours; and games written before SteamVR Input pick their control
scheme from the controller's identity, which is why the driver presents itself
as a Quest 2 Touch pair.

A crash between prepare() and restore() leaves a note in the state folder;
the next prepare(), or `python emulated_controllers.py --restore`, undoes it.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from session import ROOT, NO_WINDOW, utc
import state_files
import steam_location
from stream_picture import changes_folder, steamvr_running, write_atomic

FOLDER = ROOT / 'HeadsetLauncher/PcvrControllers'
PENDING_FILE = 'pcvr-controllers-pending.json'
# The note is kept outside the Manager's own folder, which a person may delete.
LEGACY_PENDING = ROOT / 'HeadsetLauncher/state' / PENDING_FILE
# Found when needed (registry and Steam libraries, then the old fixed folder): see steam_location.py.
DRIVER_NAME = 'pfdm_hidmaestro'
SECTION, KEY = 'driver_vrlink', 'enableHandTracking'
# Consumer button bits (one byte per hand).
SYSTEM, A, A_TOUCH, B, B_TOUCH, TRIGGER_CLICK, GRIP_CLICK, STICK_CLICK = 1, 2, 4, 8, 16, 32, 64, 128


def pending_path():
    """The note of what a connection changed: %LOCALAPPDATA%\\PFDM Manager\\, beside the other notes that outlive the folder."""
    return changes_folder() / PENDING_FILE


def migrate_pending(new, old):
    """A note left in the old place is moved to the new one, whole (it may be cut short: it is not read here). True when it moved;
    when the new place already has a note, that one wins and the old file is left alone."""
    new, old = Path(new), Path(old)
    if not old.exists() or new.exists():
        return False
    new.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(new, state_files.read_text(old, 'utf-8'))
    old.unlink()
    return True


def registry_path():
    return Path(os.environ['LOCALAPPDATA']) / 'openvr/openvrpaths.vrpath'


def rotate(q, v):
    """Rotate vector v by unit quaternion q (w, x, y, z)."""
    w, x, y, z = q
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + y * tz - z * ty, vy + w * ty + z * tx - x * tz, vz + w * tz + x * ty - y * tx)


def head_yaw(q):
    """Heading of the headset in degrees, positive to the left, from its orientation."""
    fx, _, fz = rotate(q, (0.0, 0.0, -1.0))
    return math.degrees(math.atan2(-fx, -fz))


def orientation(yaw, pitch):
    """Unit quaternion (w, x, y, z): yaw to the left, then pitch up, in degrees."""
    y, p = math.radians(yaw) * .5, math.radians(pitch) * .5
    cy, sy, cp, sp = math.cos(y), math.sin(y), math.cos(p), math.sin(p)
    return [round(v, 6) for v in (cy * cp, cy * sp, sy * cp, -sy * sp)]


def hand_command(hand, side, head_position, yaw):
    """One hand of the consumer command from a head-relative `game_input.Hand`.

    The launcher's button numbers are the ones its headset controllers use:
    right 1=A 2=B 512=grip, left 4=X 8=Y 16=menu 256=grip 1024=stick click.
    """
    angle = math.radians(yaw)
    cos, sin = math.cos(angle), math.sin(angle)
    # Head-relative (x right, y up, z forward negative) turned by the head's heading only,
    # so looking up or down does not tilt the hands.
    position = [head_position[0] + hand.x * cos + hand.z * sin, head_position[1] + hand.y,
                head_position[2] - hand.x * sin + hand.z * cos]
    bits = 0
    if side == 'right':
        bits |= (A | A_TOUCH if hand.buttons & 1 else 0) | (B | B_TOUCH if hand.buttons & 2 else 0)
        grip = bool(hand.buttons & 512)
    else:
        bits |= (A | A_TOUCH if hand.buttons & 4 else 0) | (B | B_TOUCH if hand.buttons & 8 else 0)
        bits |= (SYSTEM if hand.buttons & 16 else 0) | (STICK_CLICK if hand.buttons & 1024 else 0)
        grip = bool(hand.buttons & 256)
    trigger = max(0.0, min(1.0, float(hand.trigger)))
    bits |= (TRIGGER_CLICK if trigger > .5 else 0) | (GRIP_CLICK if grip else 0)
    return {'position': [round(v, 5) for v in position], 'orientation': orientation(yaw + hand.yaw, hand.pitch),
            'buttons': bits, 'trigger': trigger, 'grip': 1.0 if grip else 0.0,
            'stick': [max(-1.0, min(1.0, float(hand.sx))), max(-1.0, min(1.0, float(hand.sy)))]}


def command(left, right, head_position, head_orientation, now=None):
    yaw = head_yaw(head_orientation)
    now = now or datetime.now(timezone.utc)
    return {'left': hand_command(left, 'left', head_position, yaw), 'right': hand_command(right, 'right', head_position, yaw),
            'expires_utc': (now + timedelta(seconds=1.5)).isoformat()}


def vrserver_start_time(pid):
    """Exact start time (FILETIME, UTC) of a process. CIM rounds it; the consumer compares it exactly."""
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([ps, '-NoProfile', '-Command',
                             '(Get-Process -Id ' + str(int(pid)) + ').StartTime.ToUniversalTime().ToFileTimeUtc()'],
                            capture_output=True, text=True, errors='replace', timeout=30, creationflags=NO_WINDOW)
    return int(result.stdout.strip())


STILL_OPEN = ('SteamVR is still open: the controller add-on and the hand tracking setting go back at the next Connect, Take back '
              'or Remove everything, once it is closed.')
BLOCKED = ("SteamVR has blocked the Manager's controller add-on (pfdm_hidmaestro), so the emulated controllers will not "
           'appear. In SteamVR open Settings > Startup / Shutdown > Manage Add-ons, click UNBLOCK next to it, then Disconnect and Connect again.')


def blocked_by_safe_mode(settings):
    """True when SteamVR switched this driver off after a crash (it then starts in safe mode and blocks add-ons).
    Read only; SteamVR's own Manage Add-ons window switches it back on."""
    try:
        data = json.loads(state_files.read_text(settings, 'utf-8'))
    except (OSError, ValueError):
        return False
    section = data.get('driver_' + DRIVER_NAME) if isinstance(data, dict) else None
    return isinstance(section, dict) and section.get('blocked_by_safe_mode') is True


def hand_tracking_fix():
    """Whether the optional fix pcvr_hand_tracking_off is on (workarounds.py); unreadable means off."""
    try:
        from workarounds import enabled
        return enabled('pcvr_hand_tracking_off')
    except Exception:
        return False


def set_hand_tracking(settings, value, *, remove_empty_section=True):
    """Write driver_vrlink.enableHandTracking (None removes the key). Returns the previous value or None."""
    data = json.loads(state_files.read_text(settings, 'utf-8')) if settings.exists() else {}
    section = data.setdefault(SECTION, {})
    before = section.get(KEY)
    if value is None:
        section.pop(KEY, None)
    else:
        section[KEY] = value
    if not section and remove_empty_section:
        data.pop(SECTION, None)
    # SteamVR writes this file with three spaces and " : "; keep its look.
    write_atomic(settings, json.dumps(data, indent=3, separators=(',', ' : ')) + '\n')
    return before


def section_exists(settings):
    """True when driver_vrlink already exists as a table in steamvr.vrsettings."""
    try:
        data = json.loads(state_files.read_text(settings, 'utf-8-sig'))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and isinstance(data.get(SECTION), dict)


def current_hand_tracking(settings):
    """driver_vrlink.enableHandTracking as the file holds it now (None when the key or the file is not there)."""
    try:
        data = json.loads(state_files.read_text(settings, 'utf-8-sig'))
    except (OSError, ValueError):
        return None
    section = data.get(SECTION) if isinstance(data, dict) else None
    return section.get(KEY) if isinstance(section, dict) else None


class EmulatedControllers:
    def __init__(self, *, folder=FOLDER, registry=None, settings=None, pending=None, legacy_pending=None, steamvr=None,
                 run=subprocess.run, popen=subprocess.Popen, start_time=vrserver_start_time, sleep=time.sleep,
                 steamvr_open=steamvr_running):
        self.folder = Path(folder)
        # With no note given, it is the one in %LOCALAPPDATA%\\PFDM Manager and the old place is read once and moved.
        self.pending = Path(pending) if pending else pending_path()
        self.legacy_pending = Path(legacy_pending) if legacy_pending else (None if pending else LEGACY_PENDING)
        self.settings = Path(settings) if settings else steam_location.vrsettings()
        self.steamvr = Path(steamvr) if steamvr else steam_location.steamvr_folder()
        self.registry = Path(registry) if registry else registry_path()
        self.run, self.popen, self.start_time, self.sleep = run, popen, start_time, sleep
        self.steamvr_open = steamvr_open       # SteamVR processes now running; SteamVR rewrites its settings when it exits
        self.driver = self.folder / 'package' / DRIVER_NAME
        self.prepared = False
        self.process = None
        self.log = None
        self.running = False
        self.lock = threading.Lock()
        self.head = None            # (position, orientation) last reported by the consumer
        self.hands = None           # (left, right) game_input.Hand
        self.report = {}

    # ----- driver registration and the SteamVR setting -----

    def _vrpathreg(self, verb, path):
        result = self.run([str(self.steamvr / 'bin/win64/vrpathreg.exe'), verb, str(path)],
                          capture_output=True, text=True, errors='replace', timeout=20, creationflags=NO_WINDOW)
        if result.returncode:
            raise RuntimeError('SteamVR could not ' + ('register' if verb == 'adddriver' else 'unregister') +
                               ' the controller driver: ' + (result.stderr or result.stdout or '').strip())

    def _register(self):
        """Our add-on into SteamVR's own record. SteamVR's path tool writes a folder with an accent in the Windows code page, and
        then neither SteamVR nor the Manager could read the record again; so it is written here, as UTF-8. SteamVR is closed."""
        if not self.registry.exists():
            self._vrpathreg('adddriver', self.driver)       # SteamVR never ran: its tool makes the whole record
            if not self.registry.exists():
                return
        data = steam_location.read_path_record(self.registry)
        drivers = data.get('external_drivers')
        drivers = [item for item in drivers if str(item) != str(self.driver)] if isinstance(drivers, list) else []
        data['external_drivers'] = drivers + [str(self.driver)]
        write_atomic(self.registry, json.dumps(data, indent='\t', ensure_ascii=False) + '\n')

    def _unregister(self, original=None):
        """Our add-on out of the record, every other entry as it is; the file as it was to the byte when nothing else changed."""
        ours = self._registered()
        if not ours:
            return
        data = steam_location.read_path_record(self.registry)
        kept = [item for item in data['external_drivers'] if item not in ours]
        data['external_drivers'] = kept or None
        if original:
            try:
                was = json.loads(original.decode('utf-8-sig'))
                if {**was, 'external_drivers': was.get('external_drivers') or None} == data:
                    write_atomic(self.registry, original)
                    return
            except (ValueError, AttributeError, TypeError):
                pass
        write_atomic(self.registry, json.dumps(data, indent='\t', ensure_ascii=False) + '\n')

    def _registered(self):
        if not self.registry.exists():
            return []
        drivers = steam_location.read_path_record(self.registry).get('external_drivers') or []
        return [item for item in drivers if isinstance(item, str) and item.lower().replace('\\', '/').rstrip('/').split('/')[-1] == DRIVER_NAME]

    def recover(self):
        """Undo a prepare() whose restore() never ran. Returns True when something was undone."""
        if self.legacy_pending is not None:
            migrate_pending(self.pending, self.legacy_pending)
        if not self.pending.exists():
            return False
        if self.steamvr_open():
            raise RuntimeError(STILL_OPEN)
        note = json.loads(state_files.read_text(self.pending, 'utf-8'))
        self._unregister()
        if note.get('setting_changed') and current_hand_tracking(self.settings) is False:
            set_hand_tracking(self.settings, note.get('hand_tracking_before'),
                              remove_empty_section=not bool(note.get('section_existed_before')))
        self.pending.unlink()
        return True

    def prepare(self):
        """Call before SteamVR starts."""
        if not (self.driver / 'bin/win64/driver_pfdm_hidmaestro.dll').exists():
            raise RuntimeError('The controller driver is missing from ' + str(self.driver))
        self.report['recovered'] = self.recover()
        # Not a refusal: the driver is registered anyway, so it is listed in SteamVR's Manage Add-ons while it runs.
        self.report['blocked_by_safe_mode'] = blocked_by_safe_mode(self.settings)
        if self._registered():
            raise RuntimeError('A PFDM controller driver is already registered in SteamVR. It was left untouched.')
        self.report['registry_before'] = self.registry.read_bytes().hex() if self.registry.exists() else None
        note = {'utc': utc(), 'driver': str(self.driver), 'settings': str(self.settings), 'setting_changed': False}
        self.pending.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.pending, json.dumps(note))
        self.prepared = True
        self._register()
        # One of the optional fixes (workarounds.py pcvr_hand_tracking_off): switched off, SteamVR's own
        # hand tracking setting is left as it is, and nothing is put back after.
        if not hand_tracking_fix():
            self.report['hand_tracking'] = 'left as it is (switched off)'
            return self
        # The value from before goes into the note first: a process that ends between the two writes is undone by the next run
        # (recover() puts it back only while the file holds the false written here).
        note['hand_tracking_before'] = current_hand_tracking(self.settings)
        note['section_existed_before'] = section_exists(self.settings)
        note['setting_changed'] = True
        write_atomic(self.pending, json.dumps(note))
        set_hand_tracking(self.settings, False)
        self.report['hand_tracking_before'] = note['hand_tracking_before']
        self.report['section_existed_before'] = note['section_existed_before']
        self.report['hand_tracking_changed'] = True
        return self

    def restore(self):
        """Call after SteamVR closed. Returns a list of problems (empty when clean)."""
        errors = []
        if not self.prepared:
            return errors
        try:
            if self.steamvr_open():
                return [STILL_OPEN]
        except Exception as error:
            return ['Could not read whether SteamVR is still running, so the controller add-on and the hand tracking setting were not '
                    'put back: ' + str(error)]
        try:
            before = self.report.get('registry_before')
            self._unregister(bytes.fromhex(before) if before else None)
            now = self.registry.read_bytes().hex() if self.registry.exists() else None
            self.report['registry_restored'] = now == before
            if now != before and self._registered():
                errors.append('The controller driver is still registered in SteamVR.')
        except Exception as error:
            errors.append('Controller driver: ' + str(error))
        try:
            if self.report.get('hand_tracking_changed') and current_hand_tracking(self.settings) is False:
                set_hand_tracking(self.settings, self.report.get('hand_tracking_before'),
                                  remove_empty_section=not bool(self.report.get('section_existed_before')))
        except Exception as error:
            errors.append('SteamVR hand tracking setting: ' + str(error))
        if not errors:
            try:
                if self.pending.exists():
                    self.pending.unlink()
            except OSError as error:
                # The note stays and says so: the next Disconnect, or the next start, finishes the clean-up.
                # What was put back is not undone.
                errors.append('The note about the controller add-on could not be removed: ' + str(error))
            # Only a clean restore ends the preparation: after a failed one, Disconnect tries again.
            self.prepared = bool(errors)
        return errors

    # ----- the consumer -----

    def start(self, vrserver_pid, run_folder, seconds=43200):
        """Start feeding the driver. SteamVR must be running with the driver loaded."""
        from game_input import Hand
        run_folder = Path(run_folder)
        self.command_file = run_folder / 'controllers-command.json'
        self.stop_file = run_folder / 'controllers.stop'
        self.hands = self.hands or (Hand(x=-.15), Hand())
        created = self.start_time(vrserver_pid)
        self.log = (run_folder / 'controllers.log').open('w', encoding='utf-8')
        self.running = True
        self._write()

        def keep():
            # The consumer ends when SteamVR ends or readiness is lost; relaunch while the connection lasts.
            while self.running:
                self.process = self.popen(
                    [sys.executable, '-B', str(self.folder / 'consumer.py'), '--execute', '--allow-buttons',
                     '--expected-vrserver-pid', str(int(vrserver_pid)), '--expected-vrserver-created-filetime', str(created),
                     '--duration-seconds', str(int(seconds)), '--command-file', str(self.command_file),
                     '--stop-file', str(self.stop_file)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', creationflags=NO_WINDOW)
                for line in self.process.stdout:
                    self.log.write(line)
                    self._status_line(line)
                self.process.wait()
                self.report.setdefault('consumer_runs', []).append({'utc': utc(), 'rc': self.process.returncode})
                if self.running:
                    self.sleep(2)

        def feed():
            while self.running:
                self._write()
                self.sleep(1 / 30)

        self.threads = [threading.Thread(target=keep, daemon=True), threading.Thread(target=feed, daemon=True)]
        for thread in self.threads:
            thread.start()
        return self

    def _status_line(self, line):
        try:
            item = json.loads(line)
        except ValueError:
            return
        status = item.get('status') or {}
        if item.get('event') == 'status' and status.get('hmd_valid'):
            with self.lock:
                self.head = (status['hmd_position'], status['hmd_orientation'])
                self.report['ready'] = bool(item.get('ready'))

    def blocked(self):
        return bool(self.report.get('blocked_by_safe_mode'))

    def ready(self):
        with self.lock:
            return bool(self.report.get('ready'))

    def update(self, left, right):
        with self.lock:
            self.hands = (left, right)

    def _write(self):
        with self.lock:
            head, hands = self.head, self.hands
        if head is None:
            body = {'left': {}, 'right': {}}      # neutral until the consumer reports where the headset is
        else:
            body = command(hands[0], hands[1], head[0], head[1])
        temporary = self.command_file.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(body), encoding='utf-8')
            os.replace(temporary, self.command_file)
        except OSError:
            pass                                    # the consumer is reading it; the next write is 33 ms away

    def close(self):
        """Stop the consumer; the driver then disconnects both controllers."""
        if not self.running:
            return
        self.running = False
        try:
            self.stop_file.write_text('stop', encoding='ascii')
        except OSError:
            pass
        process = self.process
        if process is not None:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        if self.log:
            self.log.close()


def main():
    parser = argparse.ArgumentParser(description='Undo a leftover controller-driver registration.')
    parser.add_argument('--restore', action='store_true')
    args = parser.parse_args()
    if not args.restore:
        print(json.dumps({'inert': True, 'pending': pending_path().exists() or LEGACY_PENDING.exists()}))
        return 0
    print(json.dumps({'restored': EmulatedControllers().recover()}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
