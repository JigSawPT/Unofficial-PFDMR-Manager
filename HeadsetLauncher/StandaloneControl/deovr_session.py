"""Experimental, physical-controller-only DeoVR input. The normal publisher stays unchanged."""
from dataclasses import replace
import json
import queue
import subprocess
import sys
import os
import threading
import time
from live_session import LiveSession, live_foreground
from session import Session, ROOT, HERE, REMOTE, NO_WINDOW, utc, verify_build, DEOVR_PACKAGES, write_reservation

PACKAGE = 'com.deovr'
LABEL = 'Experimental DeoVR · physical controllers connected'
MISSING = ('The experimental DeoVR mode needs the physical right controller connected and awake. '
           'Connect or wake that controller and start Motion controllers mode again. No virtual input was published.')


class PhysicalControllerUnavailable(RuntimeError):
    """An unmet precondition, rather than a failed controller operation."""


class DeovrSession(LiveSession):
    experimental_label = LABEL
    MIN_INPUT_HOLD_SECONDS = .18

    def __init__(self, app='observe', status=None, *, package=PACKAGE, **kwargs):
        if app != 'observe' or package not in DEOVR_PACKAGES:
            raise ValueError('This experimental mode is only for DeoVR.')
        super().__init__('observe', status, package=package, **kwargs)
        self.name = 'DeoVR (experimental)'
        self.native_remote = '/data/local/tmp/pfdm-deovr-physical-' + self.id
        self.native_written = False
        self.last_right_down = False
        self.right_down_at = 0
        self.paused_for_foreground = False
        self.last_hands = (replace(self.last_hands[0], z=-.35), self.last_hands[1])
        self.report['input_method'] = 'experimental-deovr-physical-committed-payloads'
        self.report['app'] = self.package

    def _probe(self):
        output = self.shell(self.native_remote, '--probe', '--serial', self.serial)
        repaired = [line for line in output.splitlines() if line.startswith('RING_REPAIRED ')]
        if repaired:
            # A stuck controller slot of the tracking ring was put right (native/ring_repair.h).
            self.report.setdefault('ring_repaired', []).extend(repaired)
        lines = [line[6:] for line in output.splitlines() if line.startswith('PROBE ')]
        if len(lines) != 1:
            raise RuntimeError('Could not confirm the state of the physical right controller.')
        return json.loads(lines[0])

    def _readback(self):
        check = subprocess.run([sys.executable, '-B', str(ROOT / '.tools/headset-readback.py'),
                                '--endpoint', self.endpoint, '--boot', self.boot],
                               capture_output=True, text=True, encoding='utf-8', timeout=30, creationflags=NO_WINDOW)
        actual = json.loads(check.stdout)
        if check.returncode or not actual.get('ok'):
            raise RuntimeError('Could not confirm the baseline with an independent readback: ' + str(actual.get('error', 'no valid reply')))
        return actual

    def start(self):
        verify_build()
        info = self.inspect()
        if not info['running'].isdecimal():
            raise RuntimeError('Open DeoVR in the headset first, then press the "Motion controllers mode" button again.')
        write_reservation(self.reservation, {'sessao': self.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                       'o_que_vai_mudar': 'Experimental DeoVR with the physical right controller: owner, hands off and payloads only; restore and confirm with an independent readback.'})
        self.reserved = True
        try:
            self._auto_recover_other_boot()
            self.hands = self.shell('settings', 'get', 'system', 'xr_tracking_hand_enabled')
            if self.hands not in ('0', '1'):
                raise RuntimeError('Could not read the hand tracking preference before starting.')
        except Exception:
            self._release_own_reservation()
            raise
        import extreme_state
        self.hands = extreme_state.hands_for_session(self.hands)   # extreme saving's file open: its saved hands, not our 0
        self.output.mkdir(parents=True, exist_ok=False)
        self._record_entry_readback()
        # self.hands stays what hands_for_session chose: the live read is 0 while extreme saving is on (the person's value is in its file)
        self.report['baseline'] = {**info, 'hands': self.hands}
        self.report['hands_changed'] = False
        self.name_agent_session()
        from box_discovery import start_if_requested
        self.box_holder = start_if_requested(self)
        self.adb_run('push', HERE / 'build/deovr-physical', self.native_remote)
        self.native_written = True
        self.shell('chmod', '700', self.native_remote)
        self.report['physical_before_wakeup'] = self._probe()
        if not self.report['physical_before_wakeup']['right_connected']:
            raise PhysicalControllerUnavailable(MISSING)
        self.status('Experimental DeoVR · keeping the headset awake and confirming the right controller…')
        self.logs = [(self.output / name).open('w', encoding='utf-8') for name in ('owner.stdout.txt', 'owner.stderr.txt')]
        import transport
        self.owner = subprocess.Popen([sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'),
                                      '--execute', '--tracking', '1', '--seconds', str(self.seconds), '--parent-pid', str(os.getpid()),
                                      '--output', str(self.output / 'owner')],
                                     stdout=self.logs[0], stderr=self.logs[1], env=transport.owner_env(self), creationflags=NO_WINDOW)
        ready = self._wait(lambda: self._json(self.output / 'owner/ready.json'), 20, 'The headset did not become ready.')
        self.report['owner_baseline'] = ready['baseline']
        (self.output / 'owner/dump.pause').write_text('DeoVR retained app lifetime', encoding='ascii')
        self._wait(lambda: (self.output / 'owner/dump.pause.ack').exists(), 12, 'The owner did not confirm that the image is ready.')
        self.adb_run('push', HERE / 'build/controller', REMOTE)
        self.remote_written = True
        self.shell('chmod', '700', REMOTE)
        self.report['hands_changed'] = True
        self.report.pop('hands_restored', None)
        self._save()
        self.shell(REMOTE, '--hands', '0')
        self.shell('settings', 'put', 'system', 'xr_tracking_hand_enabled', '0')
        def physical_ready():
            probe = self._probe()
            self.report['physical_ready'] = probe
            # Wakeup briefly re-enumerates real controllers through 0/0.
            # Wait only for this existing preparation window; never publish
            # before both connection and a changing physical pose are present.
            return probe if probe['right_connected'] and probe['right_awake'] else None
        try:
            self._wait(physical_ready, 5, MISSING)
        except RuntimeError as exc:
            if str(exc) == MISSING:
                raise PhysicalControllerUnavailable(MISSING) from exc
            raise
        if self.shell('pidof', self.package, check=False) != info['running']:
            raise RuntimeError('The DeoVR process changed during preparation; it was left untouched.')
        self.pid = info['running']
        self.report['adopted_pid'] = self.pid
        self.producer = subprocess.Popen([str(self.adb), '-s', self.endpoint, 'shell', '-T',
                                          self.native_remote, '--run', str(self.seconds or 7200), '--serial', self.serial],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
        def reader():
            try:
                for line in self.producer.stdout:
                    line = line.rstrip()
                    self.rows.append({'utc': utc(), 'line': line})
                    if line.startswith(('COMMAND ', 'INVALID', 'LIVE right=1 ', 'READY', 'REFUSED')):
                        self.messages.put(line)
            finally:
                self.reader_done.set()
        threading.Thread(target=reader, daemon=True).start()
        self._wait(lambda: any(row['line'].startswith('LIVE right=1 ') for row in self.rows), 12,
                   'The right controller did not become available; no gesture was repeated.')
        self.active_package = self.observed_package = self.package
        self.input_ready = True
        self.video_display = 0
        self.report.update(ready=utc(), live_session=True, experimental=True,
                           native_seconds=self.seconds or 7200, normal_publisher_unchanged=True)
        self._save()
        self.follower = threading.Thread(target=self._follow, daemon=True)
        self.follower.start()
        self._start_message_watch()
        self.status(LABEL + ' · Capture mouse to aim; click selects; R goes back; RCtrl+Esc releases.')
        return self

    def _send_payload(self, left, right):
        # The measured profile used -.40 m; preserve all user reach adjustments.
        # GameInput already has the measured yaw sign. Do not invert it again.
        # Minimum hold is scheduled non-blockingly by InputSender.
        result = Session.send_game(self, left, replace(right, z=right.z - .05))
        if right.trigger >= .5 and not self.last_right_down:
            self.right_down_at = time.monotonic()
        self.last_right_down = right.trigger >= .5
        return result

    def send_game(self, left, right, *, view=None):
        if not self.input_ready or not self.video_ready or self.paused_for_foreground:
            return
        with self.lock:
            self.last_hands = (left, right)
            return self._send_payload(left, right)

    def _follow(self):
        while not self.follow_stop.wait(.8):
            try:
                if self.owner.poll() is not None or (not self.paused_for_foreground and self.producer.poll() is not None):
                    self.input_ready = False
                    self.changed('unavailable', 'Experimental mode ended; restoring the headset.')
                    errors = self.close()
                    self.changed('ended', errors)
                    return
                from app_catalog import process_requests, video_stopped
                process_requests(self)
                if self.paused_for_foreground:
                    continue
                if self.input_ready:
                    try: self._watch_app_fps()
                    except Exception: pass
                activities = self.shell('dumpsys', 'activity', 'activities', timeout=4)
                windows = self.shell('dumpsys', 'window', timeout=4)
                package = live_foreground(activities, windows)
                if package != self.package:
                    self.input_ready = False
                    self.input_generation += 1
                    neutral = tuple(replace(hand, trigger=0, buttons=0, sx=0, sy=0) for hand in self.last_hands)
                    with self.lock:
                        self._send_payload(*neutral)
                        self.producer.stdin.write('stop\n')
                        self.producer.stdin.flush()
                    self.producer.wait(timeout=10)
                    self.reader_done.wait(2)
                    self.paused_for_foreground = True
                    self.observed_package = self.active_package = package
                    self.changed('unavailable', 'DeoVR left the foreground. Virtual input stopped. Press the "Stop session" button and start it again in the app you want.')
                elif not self.input_ready:
                    self.input_generation += 1
                    self.input_changed_at = time.monotonic()
                    if not video_stopped(self):
                        self.video_ready = False
                    self.input_ready = True
                    self.changed('ready', self.package)
            except Exception as exc:
                self.input_ready = False
                self.input_generation += 1
                try:
                    with self.lock:
                        self._send_payload(*(replace(hand, trigger=0, buttons=0, sx=0, sy=0) for hand in self.last_hands))
                except Exception:
                    pass
                self.changed('unavailable', 'Gesture discarded; control paused: ' + str(exc))

    def request_mode(self, *args, **kwargs):
        raise RuntimeError('This experimental mode uses the virtual right controller. Switching between Cursor and Motion controllers remains available in the normal Home mode.')

    def show_home(self):
        self.input_ready = False
        self.input_generation += 1
        with self.lock:
            self._send_payload(*(replace(hand, trigger=0, buttons=0, sx=0, sy=0) for hand in self.last_hands))
        self.shell('input', 'keyevent', '3')

    def _restore_hands(self):
        super()._restore_hands()
        # The public API acknowledgement alone was insufficient in the trials.
        self.shell('settings', 'put', 'system', 'xr_tracking_hand_enabled', self._hands_restore_target())

    def _after_input_restore(self):
        pass

    def _hub_presence_hold(self, receipt):
        # The Hub can take over immediately after the session lease puts the sensor back.
        if (receipt.get('sensor_restored') is not True or receipt.get('cleanup_errors') != [] or
                'PFDM_AWAKE_RESTORED sensor=1 tracking=1' not in (receipt.get('lease_records') or [])):
            return None
        return self._active_hub_hold()

    def _record_entry_readback(self):
        entry = self._readback()
        self.report['independent_entry_baseline'] = entry
        if entry.get('sensor') == '0':
            hold = self._active_hub_hold()
            if hold:
                self.report['entry_hub_presence_hold'] = hold

    def _active_hub_hold(self):
        rows = self.shell('pidof com.valvesoftware.steamlinkvr && '
                          'pgrep -f "pt[.]pfdm[.]hub[.]shell[.]HubShell" && '
                          'ps -A -o PID,PPID,ARGS | grep "[p]fdm-hub-presence-hold.sh [0-9]"',
                          check=False).splitlines()
        if len(rows) == 3:
            app, helper, process = rows
            fields = process.split()
            if (app.isdecimal() and helper.isdecimal() and fields and fields[0].isdecimal() and
                    fields[1:] == [helper, 'sh', '/data/local/tmp/pfdm-hub-presence-hold.sh', app]):
                return {'steam_link': app, 'helper': helper, 'hold': fields[0]}
        return None

    def _after_owner_restore(self):
        actual = self._readback()
        baseline = self.report.get('owner_baseline')
        expected = {'hands': self.hands}
        receipt = self._json(self.output / 'owner/result.json') or {}
        takeover = bool(receipt.get('human_takeover'))
        if takeover:
            expected = {'hands': '1', 'tracking': '1', 'sensor': '1', 'physical_power': 'On'}
        elif baseline:
            expected.update(tracking=baseline['tracking'], sensor=baseline['sensor'], physical_power=baseline['physical_mode'])
        else:
            entry = self.report.get('independent_entry_baseline', {})
            expected.update({key: entry[key] for key in ('tracking', 'sensor', 'physical_power') if key in entry})
        normal_standby = not takeover and expected.get('physical_power') == 'On' and actual.get('physical_power') == 'Off'
        hold = None
        if not takeover and expected.get('sensor') == '1' and actual.get('sensor') == '0':
            hold = self._hub_presence_hold(receipt)
        # The Hub only holds a previously ON sensor. When a session starts during that hold,
        # the helper waits for our lease to end and can restore ON before the independent read.
        entry_hold = self.report.get('entry_hub_presence_hold')
        released = False
        if (not takeover and entry_hold and expected.get('sensor') == '0' and actual.get('sensor') == '1'
                and receipt.get('sensor_restored') is True and receipt.get('cleanup_errors') == []
                and 'PFDM_AWAKE_RESTORED sensor=0 tracking=1' in (receipt.get('lease_records') or [])):
            released = self.shell('test ! -d /proc/' + entry_hold['hold'] + ' && echo released', check=False).strip() == 'released'
        passed = (not self.owner or baseline is not None) and actual.get('ok') and all(
            actual.get(key) == value or (key == 'physical_power' and normal_standby) or
            (key == 'sensor' and (hold is not None or released)) for key, value in expected.items())
        self.report['independent_exit_readback'] = {'target': 'human_takeover' if takeover else 'baseline', 'expected': expected, 'observed': actual,
                                                  'normal_standby_after_exit': normal_standby, 'passed': bool(passed)}
        if released:
            self.report['independent_exit_readback']['hub_presence_released'] = True
        if hold:
            self.report['independent_exit_readback']['hub_presence_hold'] = hold
        if self.native_written:
            self.shell('rm', '-f', self.native_remote)
            self.native_written = False
        if not passed:
            raise RuntimeError('The independent readback did not confirm a complete restoration. See the session report.')

    def _close(self):
        # Even a disconnected preflight has a unique, owned read-only probe to remove.
        if not self.owner and self.native_written and not self.closed:
            try:
                self.identity()
                self.shell('rm', '-f', self.native_remote)
                self.native_written = False
            except Exception as exc:
                self.report['probe_cleanup_error'] = str(exc)
        return super()._close()
