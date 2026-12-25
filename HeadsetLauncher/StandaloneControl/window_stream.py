"""A 2D app window from the headset as live video, worked with this PC's mouse and keyboard.

The headset keeps each 2D app on a private display of its own window system, which scrcpy cannot copy (its mirror
falls back to the main screen). build/pfdm-winstream.jar (native/WinStream.java) asks the compositor directly for a
display showing that display's layer stack (DisplayControl.createDisplay), feeds it to the hardware H.264 encoder and
injects input on that display from the same process. Measured: about 48 pictures a second while the
VLC played 4K video, 80-160 ms from a click to its picture.

The class answers the calls the control window makes of its lens video (latest, capture_source, save_snapshot,
start_recording, stop), so painting, Screenshot and Record work unchanged. Importing is inert."""
import hashlib
import io
import json
import re
import socket
import struct
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import session_resources
from media_components import require_av
from session import HERE, NO_WINDOW, utc

JAR = HERE / 'build/pfdm-winstream.jar'
MAX_FRAME_BYTES = 16 * 1024 * 1024
MARKER = 0x40000000
SWITCH = 0x20000000  # the packets after it belong to another app window (payload: width, height, display, 0)
CLIP = 0x10000000  # the answer to G: the headset clipboard as UTF-8 text
CTRL = 0x3000  # META_CTRL_ON | META_CTRL_LEFT_ON
ALT = 0x12  # META_ALT_ON | META_ALT_LEFT_ON
HOME_PACKAGES = ('com.yvr.spatialhome', 'com.yvr.main')


def window_is_transparent(session, display):
    """True when the app window on this display is see-through (the App Store draws a smaller panel in a transparent
    1920 x 1080 window; in the picture the transparent part is black). Straight to adb, not the session's
    locked shell."""
    try:
        dump = subprocess.run([str(session.adb), '-s', session.endpoint, 'shell', 'dumpsys', 'window', 'windows'],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=8,
                              creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    for block in re.split(r'\n(?=  Window #\d+ )', dump):
        if re.search(r'mDisplayId=' + str(int(display)) + r'\b', block) and re.search(r'\bty=BASE_APPLICATION\b', block):
            return bool(re.search(r'\bfmt=(TRANSPARENT|TRANSLUCENT)\b', block))
    return False


def open_windows(shell, timing=None):
    """The 2D app windows open in the headset, as [{'display', 'package', 'size'}]; the Home's own displays are left out."""
    t0 = time.monotonic()
    found, current, visible = [], None, False
    t_act = time.monotonic()
    activities_out = shell('dumpsys', 'activity', 'activities', timeout=8)
    act_ms = round((time.monotonic() - t_act) * 1000.0, 1)
    for line in activities_out.splitlines():
        m = re.match(r'Display #(\d+)', line)
        if m:
            current, visible = int(m.group(1)), False
            continue
        if re.search(r'\* Task\{.* visible=true', line):
            visible = True  # a display whose app window was closed keeps its task record, not visible
        # The package comes from the activity record: a task's affinity can differ (com.android.settings.root).
        # Only the shown activity: a task also lists its last paused one (Termux's display was named
        # after the permission dialog it had closed, "mLastPausedActivity: ... permissioncontroller").
        m = re.search(r'(?:topResumedActivity=|\* Hist +#\d+: |Resumed: )ActivityRecord\{\S+ u0 ([\w.]+)/', line)
        if m and visible and current not in (None, 0, 2) and not m.group(1).startswith(HOME_PACKAGES) \
                and all(f['display'] != current for f in found):
            found.append({'display': current, 'package': m.group(1)})
    disp_ms = 0.0
    if found:
        t_disp = time.monotonic()
        displays = shell('dumpsys', 'display', timeout=8)
        disp_ms = round((time.monotonic() - t_disp) * 1000.0, 1)
        for f in found:
            # Only the displays the headset's 2D system makes for app windows ("com.yvr.spatialhome_N"); the dump also
            # lists the resumed activities again under other displays (the Manager's own mirror, 16 x 16 overlays).
            m = re.search(r'"com\.yvr\.spatialhome_\d+", displayId ' + str(f['display']) + r',[^}]*?real (\d+) x (\d+)', displays)
            f['size'] = (int(m.group(1)), int(m.group(2))) if m else None
    result = [f for f in found if f.get('size') and min(f['size']) >= 100]
    if timing is not None:
        timing['activities_ms'] = act_ms
        timing['display_ms'] = disp_ms
        timing['total_ms'] = round((time.monotonic() - t0) * 1000.0, 1)
    return result


def poll_open_windows(session, last=None, limit=256):
    """Run open_windows(session.shell) and record its timing, result, and any error in session.report."""
    timing = {}
    t0 = time.monotonic()
    found, error = None, None
    try:
        found = open_windows(session.shell, timing=timing)
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    changed = found is not None and [(f['display'], f['package']) for f in found] != last
    report = getattr(session, 'report', None)
    if isinstance(report, dict):
        polls = report.setdefault('open_windows_polls', [])
        polls.append({
            'utc': utc(),
            'elapsed_ms': elapsed_ms,
            'activities_ms': timing.get('activities_ms'),
            'display_ms': timing.get('display_ms'),
            'ok': found is not None,
            'error': error,
            'windows': [{'display': f['display'], 'package': f['package'], 'size': list(f['size'])} for f in found] if found is not None else None,
            'changed': changed,
        })
        if limit and len(polls) > limit:
            del polls[:-limit]
    return found, changed


def app_labels():
    """Package -> the name the headset shows, from the Manager's app list."""
    try:
        apps = json.loads((HERE.parent / 'state/app-catalog.json').read_text(encoding='utf-8-sig'))['apps']
        return {a['package']: a['label'] for a in apps}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def typing_lines(text):
    """Lines for the stream's text input. It trims each line, so spaces and line breaks go as keys."""
    lines = []
    for part in re.split(r'( +|\r?\n)', text):
        if not part:
            continue
        if part.strip(' ') == '':
            lines += ['K 62'] * len(part)
        elif part in ('\n', '\r\n'):
            lines.append('K 66')
        else:
            lines.append('C ' + ''.join(ch for ch in part if ch.isprintable()))
    return lines


def receive(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise EOFError('The app window stream ended.')
        data.extend(part)
    return bytes(data)


class WindowStream:
    def __init__(self, session, display, size, label=''):
        self.session = session
        self.display = int(display)
        self.width, self.height = int(size[0]), int(size[1])
        self.label = label
        self.package = None  # set by the control window (Termux pastes with Ctrl+Alt+V)
        self.token = '0' + uuid.uuid4().hex[:7]
        self.remote = '/data/local/tmp/pfdm-window-' + self.token + '.jar'
        # Each window its own port, so the next one can start while the previous one is still closing.
        self.channel = 'pfdm_window_' + self.token
        self.lock, self.send_lock, self.stop_lock, self.switch_lock = threading.Lock(), threading.Lock(), threading.Lock(), threading.Lock()
        self.closed = False
        self.error = None
        self.sequence = 0
        self._latest = self._source = None
        self.pending = deque(maxlen=4)
        self.frame_ready = threading.Event()
        self.listening = threading.Event()
        # Switching to another window keeps the program on the headset (its start took about 2 s of a switch).
        self.generation = 0
        self._switch_target_gen = 0
        self.switching = False
        self.switch_done = threading.Event()
        self.parked = threading.Event()
        if self.display <= 0:
            self.parked.set()
        self.clip_ready = threading.Event()
        self.clip_reply = None
        self._begin_stop_started = False
        self.timing = {}
        self.process = self.sock = self.reader = self.encoder = self.forward = self.receipt = None
        self.config = b''
        self.record_config = b''
        self.record_job = None
        self.rows = []
        source = 'pfdm-winstream standby' if self.display <= 0 else 'pfdm-winstream display %d H.264' % self.display
        self.report = {'source': source, 'display_id': self.display,
                       'size': [self.width, self.height], 'label': label, 'token': self.token}

    # Starting and stopping
    def _mark(self, name):
        """Seconds since start() or switch() for each step, kept in the report (where an app switch spends its time)."""
        self.timing[name] = round(time.monotonic() - self.t0, 3)

    def start(self):
        av = require_av()
        s = self.session
        self.t0 = time.monotonic()
        self.timing = self.report['timing'] = {}
        s.identity()
        self._mark('identity')
        try:
            self.receipt = session_resources.begin(s, 'window', self.token, [JAR])
            s.adb_run('push', str(JAR), self.remote)
            self._mark('pushed')
            command = ('CLASSPATH=%s exec app_process / pfdm.WinStream %d %d %d %s 8000000 60 0 resource=%s'
                       % (self.remote, self.display, self.width, self.height, self.channel, self.token))
            self.process = subprocess.Popen([str(s.adb), '-s', s.endpoint, 'shell', '-T', command], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                            errors='replace', creationflags=NO_WINDOW)
            threading.Thread(target=self._logs, daemon=True).start()
            host, port = self._address()
            deadline = time.monotonic() + 12
            while True:
                try:
                    self.sock = socket.create_connection((host, port), timeout=2)
                    self.sock.settimeout(4)
                    head = receive(self.sock, 16)
                    break
                except (OSError, EOFError):
                    if self.sock:
                        self.sock.close()
                        self.sock = None
                    if time.monotonic() > deadline or self.process.poll() is not None:
                        raise RuntimeError('The app window picture did not start: ' + repr(self.rows[-3:]))
                    if self.listening.is_set():
                        time.sleep(.05)
                    else:
                        self.listening.wait(.15)
            if head[:4] != b'PFDM':
                raise RuntimeError('Unexpected app window stream.')
            self._mark('connected')
            self.report['stream_size'] = list(struct.unpack('>HH', head[6:10]))
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock.settimeout(None)
            self.decoder = av.CodecContext.create('h264', 'r')
            self.decoder.thread_count = 1
            self.encoder = threading.Thread(target=self._encode, daemon=True)
            self.encoder.start()
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            return self
        except Exception:
            self.stop()
            raise

    def _address(self):
        """Always through an ADB forward on this PC's 127.0.0.1 to the program's named socket, which answers only adb's own user: a port
        on the headset would answer whichever app there connects first (docs/limites.md)."""
        self.forward = self.session.adb_run('forward', 'tcp:0', 'localabstract:' + self.channel).strip()
        if not self.forward.isdecimal():
            raise RuntimeError('The app window route was not allocated.')
        return '127.0.0.1', int(self.forward)

    def _logs(self):
        for line in self.process.stdout:
            if line.startswith(('WINSTREAM_LISTENING', 'WINSTREAM_STANDBY', 'CODEC_CONFIGURED', 'WINSTREAM_READY', 'WINSTREAM_NUDGED', 'WINSTREAM_FIRST_FRAME')):
                self._mark(line.split()[0].lower())
                if line.startswith('WINSTREAM_LISTENING'):
                    self.listening.set()
            self.rows.append(line.rstrip())
            del self.rows[:-50]

    def begin_stop(self):
        """Signal the headset WinStream process to exit right away without blocking the caller."""
        self.frame_ready.set()
        if getattr(self, '_begin_stop_started', False):
            return
        self._begin_stop_started = True
        def _signal():
            try:
                self.send('Q')
            except OSError:
                pass
            sock = self.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        threading.Thread(target=_signal, daemon=True).start()

    def stop(self):
        with self.stop_lock:
            if self.closed:
                return
            self.closed = True
            self.frame_ready.set()
            self.parked.set()
            self.switch_done.set()
            errors = []
            if self.record_job:
                self.record_job.request_stop('source_closed')
            try:
                self.send('Q')
            except OSError:
                pass
            if self.sock:
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.sock.close()
            if self.process:
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        try:
                            self.process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                if getattr(self.process, 'stdout', None):
                    try:
                        self.process.stdout.close()
                    except OSError:
                        pass
            try:
                if self.forward:
                    self.session.adb_run('forward', '--remove', 'tcp:' + self.forward)
                if self.receipt is not None:
                    session_resources.finish(self.session, self.receipt)
                else:
                    self.session.shell('rm', '-f', self.remote)
            except Exception as exc:
                errors.append(str(exc))
            self.frame_ready.set()
            for thread in (self.reader, self.encoder):
                if thread:
                    thread.join(timeout=3)
            if self.record_job and not self.record_job.close('source_closed'):
                errors.append('Video recording worker did not finish.')
            self.report.update(frames=self.sequence, error=self.error, cleanup_errors=errors, server_log=self.rows)
            try:
                (self.session.output / ('window-video-' + self.token + '.json')).write_text(json.dumps(self.report, indent=2), encoding='utf-8')
            except (OSError, AttributeError, TypeError):
                pass

    # Picture
    def _read(self):
        import av
        from fractions import Fraction
        try:
            while not self.closed:
                pts, flags, size = struct.unpack('>qII', receive(self.sock, 16))
                if flags & MARKER:
                    continue
                if size > MAX_FRAME_BYTES:
                    raise ValueError('App window packet too large: %d bytes' % size)
                payload = receive(self.sock, size)
                if flags & CLIP:
                    self.clip_reply = payload.decode('utf-8', 'replace')
                    self.clip_ready.set()
                    continue
                if flags & SWITCH:
                    # Another window (or display 0 = standby) from here on: fresh decoder, drop old queued pictures.
                    disp = struct.unpack('>HHHH', payload[:8])[2] if len(payload) >= 8 else 1
                    with self.lock:
                        self.generation += 1
                        self.pending.clear()
                        if disp == 0:
                            self._latest = self._source = None
                    self.decoder = av.CodecContext.create('h264', 'r')
                    self.decoder.thread_count = 1
                    self.config = self.record_config = b''
                    if disp == 0:
                        self.parked.set()
                        self._mark('parked')
                    else:
                        self._mark('switched')
                    continue
                if flags & 2:
                    self.config = self.record_config = payload
                    continue
                with self.lock:
                    job = self.record_job
                if job:
                    job.feed(payload, pts, bool(flags & 1), self.record_config)
                packet = av.Packet(self.config + payload)
                self.config = b''
                packet.pts = packet.dts = pts
                packet.time_base = Fraction(1, 1000000)
                for frame in self.decoder.decode(packet):
                    if 'first_picture' not in self.timing:
                        self._mark('first_picture')
                    with self.lock:
                        self.pending.append((time.monotonic(), frame, self.generation))
                    self.frame_ready.set()
        except Exception as exc:
            if not self.closed:
                self.error = str(exc) or 'The app window stream ended.'

    def _encode(self):
        while not self.closed:
            with self.lock:
                item = self.pending.popleft() if self.pending else None
            if item is None:
                self.frame_ready.wait(.2)
                self.frame_ready.clear()
                continue
            capture, frame, generation = item
            if generation != self.generation:
                continue
            image = frame.to_image()
            output = io.BytesIO()
            image.save(output, format='JPEG', quality=85)
            with self.lock:
                if generation != self.generation:
                    continue
                self.sequence += 1
                self._latest = (self.sequence, capture, output.getvalue())
                self._source = (self.sequence, capture, image)
                if self.switching and generation >= self._switch_target_gen:
                    self.switching = False
                    self.switch_done.set()

    def latest(self):
        with self.lock:
            return self._latest

    def capture_source(self):
        if self.closed or self.error:
            raise RuntimeError('The app window picture is not running.')
        return self

    def save_snapshot(self, stem):
        with self.lock:
            source, view = self._source, self._latest
        if source is None:
            raise RuntimeError('No picture of the app window has arrived.')
        stem = Path(stem)
        original = stem.with_name(stem.name + '-source.png')
        source[2].save(original)
        record = {'source': 'Decoded H.264 picture of the 2D app window on headset display %d' % self.display, 'app': self.label,
                  'sequence': source[0], 'source_file': original.name, 'source_dimensions': list(source[2].size),
                  'source_sha256': hashlib.sha256(original.read_bytes()).hexdigest()}
        stem.with_suffix('.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
        return record

    def start_recording(self, stem, *, seconds=10):
        from video_recording import VideoRecording
        with self.lock:
            if self.closed or self.error:
                raise RuntimeError('The app window picture is not running.')
            if self.record_job is not None and not self.record_job.done.is_set():
                raise RuntimeError('A recording is already running.')
            self.record_job = VideoRecording(stem, {'source': self.report['source'], 'app': self.label, 'display_id': self.display,
                                                    'size': [self.width, self.height], 'recording_rotation_degrees_ccw': 0}, seconds=seconds)
        self.send('I')  # a keyframe now, so the recording can begin at once
        return self.record_job

    # Another window
    def can_switch(self):
        """True while the program runs and no recording is going (a recording belongs to one window)."""
        with self.lock:
            recording = self.record_job is not None and not self.record_job.done.is_set()
        return (not self.closed and self.error is None and self.sock is not None and not recording
                and self.process is not None and self.process.poll() is None)

    def park(self, timeout=3):
        """Release the headset encoder and virtual display while keeping WinStream warm in standby."""
        with self.switch_lock:
            if not self.can_switch():
                raise RuntimeError('The app window picture cannot park now.')
            if self.display == 0 and self.parked.is_set():
                return self
            self.t0 = time.monotonic()
            self.timing = {}
            self.parked.clear()
            with self.lock:
                self.switching = True
                self._latest = self._source = None
            self.display, self.width, self.height, self.label, self.package = 0, 0, 0, '', None
            try:
                self.send('S 0 0 0')
                ok = self.parked.wait(timeout)
            finally:
                with self.lock:
                    self.switching = False
            if not ok or self.closed or self.error:
                raise RuntimeError('The app window did not park: ' + repr(self.rows[-3:]))
            self.report.update(display_id=0, size=[0, 0], label='', source='pfdm-winstream standby')
            return self

    def switch(self, display, size, label='', timeout=6):
        """Show another app window from the program already on the headset: no new start, no new transfer.
        Returns once that window's first picture is ready; raises if it does not come (the caller then starts anew)."""
        with self.switch_lock:
            if not self.can_switch():
                raise RuntimeError('The app window picture cannot switch now.')
            width, height = int(size[0]), int(size[1])
            from_standby = self.display <= 0
            self.t0 = time.monotonic()
            self.timing = {}
            self.report.setdefault('switches', []).append({'display': int(display), 'label': label,
                                                            'from_standby': from_standby, 'timing': self.timing})
            with self.lock:
                self._switch_target_gen = self.generation + 1
                self.parked.clear()
                self.switch_done.clear()
                self.switching = True  # input is held back until the new window shows
            self.display, self.width, self.height, self.label = int(display), width, height, label
            try:
                self.send('S %d %d %d' % (self.display, width, height))
                ok = self.switch_done.wait(timeout)
            except Exception:
                with self.lock:
                    self.switching = False
                raise
            if not ok or self.closed or self.error:
                with self.lock:
                    self.switching = False
                raise RuntimeError('The app window did not switch: ' + repr(self.rows[-3:]))
            self.report.update(display_id=self.display, size=[width, height], label=label,
                               source='pfdm-winstream display %d H.264' % self.display)
            return self

    # Input
    def send(self, *lines):
        if self.sock is None or self.closed and lines != ('Q',):
            return
        with self.send_lock:
            self.sock.sendall(''.join(line + '\n' for line in lines).encode('utf-8'))

    def pointer(self, kind, x, y):
        """kind: down, move, up or cancel (ends the touch without a tap), at window pixels."""
        if self.switching:
            return
        self.send('%s %.1f %.1f' % ({'down': 'D', 'move': 'M', 'up': 'U', 'cancel': 'X'}[kind], x, y))

    def wheel(self, x, y, notches):
        if self.switching:
            return
        self.send('W %.1f %.1f %.2f 0' % (x, y, notches))

    def key(self, code, meta=0):
        if self.switching:
            return
        self.send('K %d %d' % (code, meta))

    def headset_clipboard(self):
        """The text on the headset's clipboard, or None. The stream's own program answers over its connection; starting
        a second program for it took 5 to 8 s during a session."""
        self.clip_ready.clear()
        self.send('G')
        if not self.clip_ready.wait(3):
            raise TimeoutError('the headset did not answer in time')
        return self.clip_reply or None

    def type_text(self, text):
        """Typed text: ASCII as keys through the keyboard map, accents, euro and emoji through the headset clipboard.
        Keys work in every window (Termux ignores a clipboard paste, so text from this PC's
        clipboard never arrived); only the parts the keyboard map cannot type go through the clipboard."""
        if self.switching:
            return
        for part in re.findall(r'[\x00-\x7f]+|[^\x00-\x7f]+', text):
            if part.isascii():
                self.send(*typing_lines(part))
            else:
                self.paste_text(part)
                if getattr(self, 'package', None) == 'com.termux':
                    # Termux ignores Android's paste key; its own paste is Ctrl+Alt+V (the euro was lost otherwise).
                    self.key(50, CTRL | ALT)
                    time.sleep(.15)

    def paste_text(self, text):
        """Any text, exactly: put on the headset's clipboard and pasted into the window."""
        import base64
        if text and not self.switching:
            self.send('P ' + base64.b64encode(text.encode('utf-8')).decode('ascii'))
