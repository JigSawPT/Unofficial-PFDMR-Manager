"""Keep the headset's Wi-Fi out of power save while a control session is open.

Without it the headset's Wi-Fi sleeps between packets: pictures reach the PC in bursts and mouse
movements wait for the radio to wake. Measured (ping from the PC, headset awake):
60 ms median and 265 ms at the 90th percentile without the lock; 3 ms and 6 ms with it.

One shell process on the headset holds one Wi-Fi low-latency lock. Android releases the lock when that
process ends, and the process ends when this side closes its input, so nothing is left behind if the PC
program dies. No setting is written. Importing this module starts nothing.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid
import session_resources

HERE = Path(__file__).resolve().parent
JAVA_CLASS = 'pfdm.net.WifiLowLatency'
DEX = 'build/wifi-low-latency.dex'
SOURCE = 'wifi_java/pfdm/net/WifiLowLatency.java'
RECEIPT = 'build/wifi-low-latency-receipt.json'
PINNED_FILES = (SOURCE, 'build_wifi.py', DEX)
LEASE_SECONDS = 12 * 3600  # upper bound if the PC side never closes; a session normally ends long before
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def verify_helper(folder=None):
    """Verify the packaged source/builder/Dex receipt; return the Dex path."""
    folder = Path(folder) if folder is not None else HERE
    try:
        receipt = json.loads((folder / RECEIPT).read_text(encoding='utf-8'))
        if receipt['schema'] != 1 or set(receipt['files']) != set(PINNED_FILES):
            raise ValueError('Unexpected helper receipt schema/files.')
        for name in PINNED_FILES:
            expected = receipt['files'][name]
            if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
                raise ValueError('Invalid helper hash: ' + name)
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
                raise ValueError('Helper hash differs: ' + name)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Some of the Manager's files do not match this version (Wi-Fi helper: " + str(exc) + "). Reinstall the Manager, then try again.") from exc
    return folder / DEX


class WifiLowLatency:
    """One owned lock holder. Session.previews also closes it on external Stop/error."""

    def __init__(self, session, *, popen=subprocess.Popen):
        self.session = session
        self.popen = popen
        self.token = uuid.uuid4().hex
        self.remote = '/data/local/tmp/pfdm-wifi-' + self.token + '.dex'
        self.resource_receipt = None
        self.push_started = False
        self.process = None
        self.pid = None
        self.closed = False
        self.lock = threading.Lock()
        self.report = {'requested': 'Wi-Fi low-latency lock for the session', 'state': 'not started'}

    def start(self):
        s = self.session
        s.previews.append(self)
        s.report['wifi_low_latency'] = self.report
        dex = verify_helper()
        self.resource_receipt = session_resources.begin(s, 'wifi', self.token, [dex])
        self.push_started = True
        s.adb_run('push', str(dex), self.remote)
        command = ('echo PFDM_WIFI_PID=$$; CLASSPATH=' + self.remote + ' exec app_process / '
                   + JAVA_CLASS + ' ' + str(LEASE_SECONDS) + ' resource=' + self.token)
        self.process = self.popen([str(s.adb), '-s', s.endpoint, 'shell', '-T', command], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                                  creationflags=NO_WINDOW)
        answered = threading.Event()

        def read():
            for line in self.process.stdout:
                line = line.strip()
                if line.startswith('PFDM_WIFI_PID='):
                    self.pid = line.split('=')[1]
                elif line.startswith('PFDM_WIFI '):
                    self.report['answer'] = line[len('PFDM_WIFI '):][:200]
                    answered.set()
            answered.set()

        threading.Thread(target=read, daemon=True).start()
        answered.wait(10)
        answer = self.report.get('answer', '')
        self.report['state'] = 'held' if answer == 'ACQUIRED true' else 'not held'
        if self.report['state'] != 'held':
            self.stop()
        return self

    @property
    def held(self):
        return self.report['state'] == 'held' and self.process is not None and self.process.poll() is None

    def stop(self):
        with self.lock:
            if self.closed:
                return True
            self.closed = True
        errors = []
        if self.process is not None:
            try:
                self.process.stdin.close()  # the holder ends when its input closes
            except OSError:
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    self.process.terminate()
                    self.process.wait(timeout=5)
                    if self.resource_receipt is None:
                        session_resources.wait_holder_exit(self.session.shell, 'wifi', self.token)
                except Exception as exc:
                    errors.append(str(exc))
        try:
            if self.resource_receipt is not None:
                session_resources.finish(self.session, self.resource_receipt)
            elif self.push_started and not errors:
                self.session.shell('rm', '-f', self.remote)
        except Exception as exc:
            errors.append(str(exc))
        if not errors and self.report['state'] == 'held':
            self.report['state'] = 'released'
        if errors:
            self.report['stop_errors'] = errors
        return not errors


def fix_on():
    """Whether the optional fix headset_wifi_awake is on (workarounds.py); unreadable means off."""
    try:
        from workarounds import enabled
        return enabled('headset_wifi_awake')
    except Exception:
        return False


def ensure(session):
    """Start the session's lock holder once. A failure is reported in the session report and never stops the session."""
    if getattr(session, 'wifi_mode', 'session') == 'normal':  # Advanced settings: leave the headset's Wi-Fi as it is
        holder = WifiLowLatency(session)
        holder.closed = True
        holder.report['state'] = 'not requested'
        return holder
    if not fix_on():  # the optional fix headset_wifi_awake (workarounds.py) is switched off
        holder = WifiLowLatency(session)
        holder.closed = True
        holder.report['state'] = 'switched off'
        return holder
    current = getattr(session, 'wifi_low_latency', None)
    if current is not None and not current.closed:
        return current
    holder = WifiLowLatency(session)
    session.wifi_low_latency = holder
    try:
        holder.start()
    except Exception as exc:
        holder.report.update(state='not held', error=str(exc)[:300])
        try:
            holder.stop()
        except Exception:
            pass
    return holder
