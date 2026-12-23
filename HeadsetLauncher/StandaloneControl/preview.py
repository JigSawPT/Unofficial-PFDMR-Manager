"""Read-only headset JPEG stream with original device capture timestamps."""
import json
import hashlib
from pathlib import Path
import struct
import subprocess
import threading
import time
import uuid
from session import NO_WINDOW

REMOTE_PREVIEW = '/data/local/tmp/pfdm-standalone-preview'
MAGIC = b'PFDMV01\0'
MAX_FRAME = 16 * 1024 * 1024

def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            raise EOFError('Preview transport ended.')
        data.extend(part)
    return bytes(data)

def read_frame(stream):
    length, captured_boot_ns = struct.unpack('<IQ', read_exact(stream, 12))
    if not 4 <= length <= MAX_FRAME or captured_boot_ns == 0:
        raise ValueError('Invalid preview frame header.')
    jpeg = read_exact(stream, length)
    if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
        raise ValueError('Invalid JPEG packet; image was not displayed.')
    return captured_boot_ns, jpeg

class PreviewStream:
    def __init__(self, session, *, remote=REMOTE_PREVIEW):
        if remote != REMOTE_PREVIEW:
            raise ValueError('Only the owned preview executable is supported.')
        self.session, self.remote = session, remote
        self.token = uuid.uuid4().hex
        self.process = self.pid = self.thread = None
        self.error = None
        self._latest = None
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._header = threading.Event()
        self._stop_lock = threading.Lock()
        self.sequence = 0
        self.closed = False
        self.clean = None
        self.report = {'source': 'Android display 0, system screencap raw RGBA',
                       'source_dimensions': [7104, 3840], 'crop': [0, 0, 3552, 3840],
                       'nearest_sample_step': 3, 'rotation': '90 CCW', 'jpeg_quality': 75,
                       'decoded_dimensions': [1280, 1184], 'token': self.token,
                       'host_input': False, 'input_or_settings_modified': False}

    def start(self):
        if self.process is not None or self.closed:
            raise RuntimeError('PreviewStream is single-use.')
        if self.session.closed or 'ready' not in self.session.report:
            raise RuntimeError('A ready owned session is required.')
        self.session.identity()
        before = time.monotonic()
        uptime = float(self.session.shell('cat', '/proc/uptime').split()[0])
        after = time.monotonic()
        # /proc/uptime and the native capture both use CLOCK_BOOTTIME. Select
        # the earliest host offset, including uptime's 10ms rounding, so image
        # age is conservative rather than renewed when bytes arrive.
        self.offset = before - uptime - .02
        self.report['clock_anchor'] = {'host_before': before, 'host_after': after,
                                       'device_boot_seconds': uptime, 'offset': self.offset}
        # exec-out preserves arbitrary JPEG bytes. On this OEM shell -T still
        # translates LF to CRLF, so it must not carry binary images.
        # Command text contains only a constant owned path and our hex token.
        command = f'{self.remote} --stream {self.token} 2>/dev/null'
        self.process = subprocess.Popen([str(self.session.adb), '-s', self.session.endpoint,
                                         'exec-out', command], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        bufsize=0, creationflags=NO_WINDOW)
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        self.session.previews.append(self)
        return self

    def _read(self):
        try:
            magic, width, height, pid = struct.unpack('<8sIII', read_exact(self.process.stdout, 20))
            if magic != MAGIC or (width, height) != (1280, 1184) or not 1 <= pid <= 4194304:
                raise ValueError('Unexpected native preview header.')
            self.pid = pid
            self.report['pid'] = pid
            self._header.set()
            while not self._stopped.is_set():
                captured_ns, jpeg = read_frame(self.process.stdout)
                capture_host = captured_ns / 1e9 + self.offset
                with self._lock:
                    self.sequence += 1
                    self._latest = self.sequence, capture_host, jpeg
                self.report['last_capture_boot_ns'] = captured_ns
                self.report['last_age_at_receive_seconds'] = time.monotonic() - capture_host
        except Exception as exc:
            if not self._stopped.is_set() and not self.closed:
                self.error = str(exc)
        finally:
            self._header.set()

    def latest(self):
        with self._lock:
            return self._latest

    def save_snapshot(self,stem):
        with self._lock:frame=self._latest
        if frame is None:raise RuntimeError('No native preview frame available.')
        stem=Path(stem);source=stem.with_name(stem.name+'-source.jpg')
        source.write_bytes(frame[2])
        record={'source':'Exact JPEG received from periodic native display-0 screencap',
                'session':self.session.id,'sequence':frame[0],'capture_host_monotonic':frame[1],
                'source_file':source.name,'sha256':hashlib.sha256(frame[2]).hexdigest(),
                'server_transform':{k:self.report[k] for k in ['source_dimensions','crop','nearest_sample_step','rotation','jpeg_quality','decoded_dimensions']},
                'client_transform':'none','original_rgba_retained':False}
        metadata=stem.with_suffix('.json');metadata.write_text(json.dumps(record,indent=2),encoding='utf-8')
        return {'source':str(source),'metadata':str(metadata)}

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None and not self.closed and self.error is None

    def stop(self):
        with self._stop_lock:
            return self._close()

    def _close(self):
        if self.closed:
            return self.clean
        self.closed = True
        clean = True
        if self.process is not None and self.process.poll() is None:
            self._header.wait(timeout=2)
            try:
                self.session.identity()
                if self.pid is None:
                    raise RuntimeError('Native preview PID was not received.')
                actual = self.session.shell('cat', f'/proc/{self.pid}/cmdline', check=False)
                if actual and actual.split('\0')[:3] != [self.remote, '--stream', self.token]:
                    raise RuntimeError('Preview PID identity changed; left untouched.')
                if actual:
                    self.session.shell('kill', '-TERM', str(self.pid))
                # Keep consuming while the native process completes its current
                # screenshot; otherwise its final write could block shutdown.
                self.process.wait(timeout=15)
            except Exception as exc:
                clean = False
                self.report['cleanup_error'] = str(exc)
                if self.process.poll() is None:
                    self.process.terminate()
                    try: self.process.wait(timeout=3)
                    except subprocess.TimeoutExpired: pass
        self._stopped.set()
        if self.process is not None:
            self.report['transport_returncode'] = self.process.poll()
            if self.process.stdout:
                self.process.stdout.close()
        if self.thread:
            self.thread.join(timeout=2)
        self.clean = clean
        self.report.update({'frames': self.sequence, 'error': self.error, 'remote_stop_confirmed': clean})
        (self.session.output / ('preview-' + self.token + '.json')).write_text(json.dumps(self.report, indent=2), encoding='utf-8')
        return clean
