"""Temporary own keyboard for one Type text batch (hardware route).

Used by immersive_keyboard.send_text(hardware=True). Session close cancels an
active batch. Delivery, cancellation during preparation and during key reports,
and cleanup were tried on the headset.
"""
import base64
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid
from session import HERE, NO_WINDOW


PACKAGE = 'pt.pfdm.kcmprobe'
SOURCE = HERE / 'keyboard_input'
BUILD = HERE / 'build/keyboard-input'
REQUIRED = frozenset((
    'keyboard_input/KeyboardProbe.java', 'keyboard_input/UhidKeyboard.java',
    'keyboard_input/KeyboardReportPlan.java', 'keyboard_input/LayoutsReceiver.java',
    'keyboard_input/AndroidManifest.xml', 'keyboard_input/res/xml/layouts.xml',
    'keyboard_input/res/raw/pfdm_unicode.kcm', 'keyboard_input/lease.sh',
    'build_keyboard.py', 'build/keyboard-input/keyboard.jar', 'build/keyboard-input/layout.apk',
))
SETTINGS = ('default_input_method', 'enabled_input_methods',
            'enabled_accessibility_services', 'accessibility_enabled')


def verify_helper():
    receipt = json.loads((BUILD / 'receipt.json').read_text(encoding='utf-8'))
    if (receipt.get('schema') != 1 or receipt.get('package') != PACKAGE
            or receipt.get('min_api') != 34 or receipt.get('firmware') != 'D3_4.7.0.190'
            or set(receipt.get('sha256', {})) != REQUIRED):
        raise RuntimeError('Rebuild the temporary keyboard helper before typing.')
    for name, expected in receipt['sha256'].items():
        if hashlib.sha256((HERE / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError('The temporary keyboard build changed. Rebuild before typing.')
    return receipt


class KeyboardBatch:
    def __init__(self, session):
        self.s = session
        self.token = uuid.uuid4().hex
        self.base = '/data/local/tmp/pfdm-keyboard-' + self.token
        self.output = session.output / ('keyboard-' + self.token)
        self.cancelled = threading.Event()
        self.state_lock = threading.RLock()
        self.close_lock = threading.RLock()
        self.processes = {}
        self.threads = []
        self.owned = False
        self.started = False
        self.finished = False
        self.sent = False
        self.report = {'token': self.token, 'rows': {}, 'text_recorded': False,
                       'native_deadlines': {'provider_seconds': 60, 'keyboard_seconds': 45}}

    def _save(self):
        if self.output.exists():
            (self.output / 'result.json').write_bytes(
                (json.dumps(self.report, indent=2) + '\n').encode('utf-8'))

    def _check(self):
        if self.cancelled.is_set() or self.s.closed or getattr(self.s, '_text_cancelled', False):
            raise RuntimeError('Typing was cancelled. Check the field before another batch.')

    def _settings(self):
        return {key: self.s.shell('settings', 'get', 'secure', key) for key in SETTINGS}

    def _spawn(self, kind, arguments):
        with self.state_lock:
            self._check()
            process = subprocess.Popen(
                [str(self.s.adb), '-s', self.s.endpoint, 'shell', '-T', *arguments],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', creationflags=NO_WINDOW)
            messages = queue.Queue()
            self.processes[kind] = (process, messages)
            rows = self.report['rows'][kind] = []

            def read():
                for line in process.stdout:
                    rows.append(line.strip())
                    messages.put(line.strip())
                messages.put(None)
            thread = threading.Thread(target=read, daemon=True)
            thread.start()
            self.threads.append(thread)
            return process

    def _wait(self, kind, prefix):
        process, messages = self.processes[kind]
        while True:
            self._check()
            try:
                line = messages.get(timeout=.2)
            except queue.Empty:
                if process.poll() is not None:
                    break
                continue
            if line is None:
                break
            if line.startswith('UHID_TEXT_REJECTED '):
                raise ValueError('Some characters cannot be typed with this keyboard. Nothing was sent.')
            if line.startswith(('UHID_TEXT_ERROR ', 'UHID_TEXT_CANCELLED')):
                raise RuntimeError('Typing stopped. Check the field before sending more text.')
            if line.startswith(prefix):
                return line
        raise RuntimeError('The keyboard did not confirm delivery. Check the field; do not retry blindly.')

    def _inspect(self):
        reply = self.s.shell('timeout', '12', 'env', 'CLASSPATH=' + self.base + '.jar',
                             'app_process', '/system/bin', 'KeyboardProbe', 'inspect', timeout=17)
        records = [json.loads(line[15:]) for line in reply.splitlines()
                   if line.startswith('KEYBOARD_PROBE ')]
        if len(records) != 1:
            raise RuntimeError('The keyboard state could not be read.')
        return records[0]

    @staticmethod
    def _own_devices(info):
        return [device for device in info['devices'] if device['name'] == 'PFDM Unicode Probe'
                and device['vendor'] == 0x1209 and device['product'] == 0x5046]

    def start(self):
        self._check()
        verify_helper()
        reservation = self.s._json(self.s.reservation)
        if not reservation or reservation.get('sessao') != self.s.id:
            raise RuntimeError('The headset reservation changed. No keyboard was started.')
        self.output.mkdir()
        self.report['settings_before'] = self._settings()
        if self.s.shell('pm', 'path', PACKAGE, check=False):
            raise RuntimeError('A temporary keyboard provider already exists and was left untouched.')
        self.owned = True
        for suffix, path in (('.jar', BUILD / 'keyboard.jar'), ('.apk', BUILD / 'layout.apk'),
                             ('.sh', SOURCE / 'lease.sh')):
            with self.state_lock:
                self._check()
                self.s.adb_run('push', str(path), self.base + suffix)
        if self._own_devices(self._inspect()):
            raise RuntimeError('Another PFDM keyboard is active and was left untouched.')
        self._spawn('lease', ['sh', self.base + '.sh', self.s.serial, self.s.boot, self.token, self.s.firmware or ''])
        self._wait('lease', 'KCM_READY ')
        self._spawn('keyboard', ['timeout', '45', 'env', 'CLASSPATH=' + self.base + '.jar',
                                'app_process', '/system/bin', 'UhidKeyboard', 'create-neutral', self.token])
        self._wait('keyboard', 'UHID_CREATED ')
        # A layout the system rejects leaves the default map on the device.
        # Stop early with the reason instead of waiting for the native deadline.
        deadline = time.monotonic() + 20
        while True:
            self._check()
            for process, _ in self.processes.values():
                if process.poll() is not None:
                    raise RuntimeError('The temporary keyboard ended before becoming ready.')
            if time.monotonic() > deadline:
                raise RuntimeError('The headset did not apply the keyboard layout. Nothing was sent.')
            devices = self._own_devices(self._inspect())
            if len(devices) > 1:
                raise RuntimeError('The PFDM keyboard identity is ambiguous.')
            if devices and [devices[0].get(key) for key in
                            ('e_unicode', 'c_unicode', 'a_unicode', 'e_alt', 'c_alt', 'a_alt')
                            ] == [101, 99, 97, 233, 231, 227]:
                self.report['ready_device'] = devices[0]
                break
        self.started = True
        self._save()
        return self

    def send(self, text):
        self._check()
        if not self.started or self.sent:
            raise RuntimeError('Start one temporary keyboard for each text batch.')
        self.sent = True
        process, _ = self.processes['keyboard']
        encoded = base64.b64encode(text.encode('utf-8')).decode('ascii')
        process.stdin.write('text:' + encoded + '\n')
        process.stdin.flush()
        self._wait('keyboard', 'UHID_TEXT_DONE')
        self.report['delivery_confirmed'] = True
        self._save()

    def cancel(self):
        self.cancelled.set()
        with self.state_lock:
            # EOF is delivered before identity checks, waits or other cleanup.
            for process, _ in self.processes.values():
                if not process.stdin.closed:
                    try:
                        process.stdin.close()
                    except (OSError, ValueError):
                        pass

    def close(self):
        self.cancelled.set()
        with self.close_lock:
            if self.finished:
                if self.report.get('cleanup_errors'):
                    raise RuntimeError('; '.join(self.report['cleanup_errors']))
                return
            errors = []
            # Keep the provider alive until the keyboard has gone and its
            # independent device readback has completed.
            with self.state_lock:
                keyboard = self.processes.get('keyboard')
                lease = self.processes.get('lease')
                if keyboard and not keyboard[0].stdin.closed:
                    try:
                        keyboard[0].stdin.close()
                    except (OSError, ValueError) as error:
                        errors.append('Keyboard EOF: ' + str(error))
            try:
                if keyboard:
                    keyboard[0].wait(timeout=48)
                    if keyboard[0].returncode != 0:
                        errors.append('The keyboard process did not end normally.')
                if self.owned and lease and lease[0].poll() is None:
                    self.report['device_absent'] = not self._own_devices(self._inspect())
                    if not self.report['device_absent']:
                        errors.append('The temporary keyboard remains present.')
            except Exception as error:
                errors.append('Keyboard cleanup: ' + str(error))
            finally:
                if lease:
                    try:
                        if not lease[0].stdin.closed:
                            lease[0].stdin.close()
                        lease[0].wait(timeout=55)
                    except Exception as error:
                        errors.append('Provider cleanup: ' + str(error))
            for thread in self.threads:
                thread.join(timeout=2)
            if lease and (lease[0].returncode != 0 or
                          not self.report['rows']['lease'] or
                          self.report['rows']['lease'][-1] != 'KCM_FINAL rc=0'):
                errors.append('The provider did not confirm removal.')
            if self.owned:
                try:
                    self.s.identity()
                    if self.report.get('device_absent') is None and keyboard:
                        # A cancelled batch ends its provider before the probe above
                        # can run. The input service still answers without our files.
                        self.report['device_absent'] = 'PFDM Unicode Probe' not in self.s.shell(
                            'dumpsys', 'input', timeout=12)
                        if not self.report['device_absent']:
                            errors.append('The temporary keyboard remains present.')
                    self.s.shell('rm', '-f', self.base + '.jar', self.base + '.apk', self.base + '.sh')
                    self.report['package_absent'] = not self.s.shell('pm', 'path', PACKAGE, check=False)
                    self.report['files_absent'] = all(self.s.shell('test ! -e ' + self.base + suffix +
                                                                   ' && echo ABSENT') == 'ABSENT'
                                                      for suffix in ('.jar', '.apk', '.sh'))
                    self.report['settings_after'] = self._settings()
                    self.report['settings_unchanged'] = (
                        self.report['settings_after'] == self.report['settings_before'])
                    if not all(self.report.get(key) for key in
                               ('package_absent', 'files_absent', 'settings_unchanged')):
                        errors.append('Independent keyboard cleanup was not confirmed.')
                except Exception as error:
                    errors.append('Keyboard readback: ' + str(error))
            self.report['cleanup_errors'] = errors
            self.finished = True
            self._save()
            if errors:
                raise RuntimeError('; '.join(errors))
