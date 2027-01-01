"""The Raw mirror: the headset's own picture of one eye, straight and without the lens.

The headset's VR runtime can draw the left eye, the right eye or both into a surface of ours (SingleEyeCast, started
with the broadcast com.yvr.action.SCREEN_REC_STATUS_CHANGED). build/pfdm-singleeye.jar (native/SingleEye.java) gives it
a hardware H.264 encoder and sends the packets in scrcpy's framed format, so the reading, the queue, the screenshot and
the ten-second recording are DirectVideo's own. Compared with the Standard mirror (a copy of the headset screen, through
its lenses) it is sharper and lighter on the headset: 12 to 15 points less processor at the same size, the app keeps
its 80 frames a second, less Wi-Fi.
Two things it does not show: the loading layer (the Home's ring, the games' start
screens), and the room when the headset has no 6DoF depth.

While the picture runs, persist.sys.single_eye_display holds our display number; -1 is the idle value. Every way out
puts it back: the helper itself (end of socket, no heartbeat for six seconds, shutdown hook, finally) and the shell
that starts it, which sends the stop until the property reads -1, also after the helper was killed (measured: 391 ms).
A headset restart also resets it.
Importing is inert."""
from collections import deque
import json
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

import session_resources
import steady_picture
from media_components import require_av
from direct_video import DirectVideo, clock_anchor, receive
from session import HERE, NO_WINDOW

JAR = HERE / 'build/pfdm-singleeye.jar'
CLOCK = HERE / 'build/controller'
PROPERTY = 'persist.sys.single_eye_display'
ACTION = 'com.yvr.action.SCREEN_REC_STATUS_CHANGED'
# Each picture runs under its own number (any positive number works; the probe used 99): a stop is only ever sent while
# the property still holds this picture's number, so a late stop of an old picture cannot end a newer one.
OUR_NUMBERS = range(200, 900)


def display_number(token):
    return OUR_NUMBERS.start + int(token, 16) % len(OUR_NUMBERS)


def leftover(value, helpers_running):
    """What to do with the property before a new picture: 'clear' a number of ours with no helper of ours alive (left by a
    crash; -1 is the normal value), 'keep' anything else that is not idle (another app's picture), or None."""
    if value == '-1' or value == '':
        return None
    if value.isdecimal() and int(value) in OUR_NUMBERS and not helpers_running:
        return 'clear'
    return 'keep'
HEARTBEAT_SECONDS = 1.0
BLACK_CHECK_SECONDS = 0.25  # the picture is measured at most this often (a 32 x 32 reduction, cheap)
SILENCE_SECONDS = 4.0  # the runtime sends a picture for every frame (26-80 a second), also of a still Home

# Picture sizes for each capture quality of section 1 (the same three sizes as the Standard
# mirror). 2D is the left eye in a square: 16:9 cut the top and bottom of game menus, a square shows them whole and a
# taller shape shows no more. 3D is both eyes side by side, each 16:9; Detail stays at
# 3840 x 1080 because the encoder's width limit is 4096.
SIZES = {
    '2d': {720: (720, 720), 1080: (1080, 1080), 1440: (1440, 1440), 1920: (1920, 1920), 2560: (2560, 2560)},
    'half_sbs': {720: (2560, 720), 1080: (3840, 1080), 1440: (3840, 1080), 1920: (3840, 1080), 2560: (3840, 1080)},
}
# Native is 2880 x 2880 or the open app's eye texture when smaller (e.g. Steam Link
# 1536 x 1536, standard apps 2880 x 2664 -> 2656 x 2656), never enlarged. In 3D the pair caps at 3840 x 1080.
NATIVE = {'2d': (2880, 2880), 'half_sbs': (3840, 1080)}
# IVrRuntimeNativeManager::getSysStatsInfo (transaction 6) calls ClientMgr::getFocusAppEBInfo -> LayerState::getEBInfo
# (ref-counted, null/ready-checked, never calls ClientMgr::dump / LayerState::getDumpInfo, so safe with owner/dump.pause).
_SYS_STATS_TX = '6'
_PARCEL_HEX_LINE = re.compile(r'^\s*0x[0-9a-fA-F]+:\s+((?:[0-9a-fA-F]{8}\s*)+)')

# Where the Home's cursor lands for a point of the clean picture: (u, v, 1) -> (u_home, v_home, w), both normalized,
# u_home/v_home being the Home cursor's own coordinates (what home_cursor_point gives for the Standard mirror).
# The Home casts its cursor ray from the left eye, the eye this picture shows, so one fixed homography per picture shape
# holds for any pose of the headset. One per shape, whatever its size.
HOMOGRAPHIES = {
    # 16:9 eye, 1280 x 720, 12 Home points (corners, edges, centre): 0.77 px mean, 0.36-1.97 px at corners and edges
    # Checked again on the left eye of the 3D pair (2560 x 720) with the
    # headset resting tilted about 10 degrees: 18 points over the grid, 3 rounds: 53 of 54 readings
    # within 0.09-1.73 px; one reading 47 px off, where the detection picked something else (the same point read
    # 0.36 px in the other rounds).
    'wide': ((1.00213400, -0.00114386, 0.00787199),
             (-0.06243079, 0.64835752, 0.17530222),
             (-0.12692345, -0.00178511, 1.0)),
    # Square eye: 'wide' composed with the square's isotropic zoom of 1.080.
    # Measured (1080 x 1080, tilted headset, 3 rounds, background without the cursor), against this
    # mapping: at the grid's four corners 16 of 18 readings within 0.07-0.58 px; over the grid and its edges 33 of 54
    # within 0.05-1.91 px, 11 at 2.4-10.8 px with a highlighted icon under the cursor (the highlight pulls the
    # detection); the remaining 12 readings (68-381 px) found something else than the cursor (the one looked at had no
    # cursor in the picture: a point off the Home panel). A refit from these readings was worse, so the composition
    # stays.
    'square': None,
}


def _compose_square():
    k = 1.080
    # square (u, v) -> 16:9 (u, v): u16 = .5 + (u - .5) / k ; v16 = .5 + (v - .5) * (16 / 9) / k
    a, b = 1 / k, (16 / 9) / k
    s = ((a, 0, .5 - .5 * a), (0, b, .5 - .5 * b), (0, 0, 1))
    w = HOMOGRAPHIES['wide']
    return tuple(tuple(sum(w[i][m] * s[m][j] for m in range(3)) for j in range(3)) for i in range(3))


HOMOGRAPHIES['square'] = _compose_square()


def parse_sys_stats_texture(parcel):
    """Active focus VR app's primary eye-buffer texture (w, h) from `service call vrruntimeservice_native 6`, or None.

    The reply Parcel carries status (word 0), BLOB_INPLACE=0 (word 1), and the 84-byte SysStatsInfo_ struct (words 2..22).
    Words 13 and 14 hold the eye-buffer width and height packed by LayerState::getEBInfo: low 16 bits are the main eye
    texture (w, h); high 16 bits carry the secondary foveated texture when foveated rendering is active."""
    if not parcel:
        return None
    words = []
    for line in parcel.splitlines():
        match = _PARCEL_HEX_LINE.match(line)
        if not match:
            continue
        for token in match.group(1).split():
            words.append(int(token, 16))
    if len(words) < 23 or words[0] != 0 or words[1] != 0:
        return None
    w = words[13] & 0xFFFF
    h = words[14] & 0xFFFF
    if 64 <= w <= 8192 and 64 <= h <= 8192:
        return (w, h)
    return None


def read_app_texture(session):
    """Read the active VR app's eye-buffer texture (w, h) via getSysStatsInfo, or None. Never calls dumpsys -d, and
    never runs on a guest mirror (a view-only mirror beside a PC VR connection reads nothing from the runtime)."""
    if getattr(session, 'guest', False) or getattr(session, 'no_runtime_dump', False):
        return None
    try:
        reply = session.shell('service', 'call', 'vrruntimeservice_native', _SYS_STATS_TX, timeout=4, check=False)
    except Exception:
        return None
    return parse_sys_stats_texture(reply)


def picture_size(view, max_size, app_texture=None):
    if max_size == 'native' or max_size == 0:
        if NATIVE is None:
            raise ValueError('The native size is not available yet.')
        if view not in NATIVE:
            raise ValueError('Unknown Raw mirror size: ' + repr((view, max_size)))
        cap_w, cap_h = NATIVE[view]
        if isinstance(app_texture, (tuple, list)) and len(app_texture) == 2:
            tw, th = int(app_texture[0]), int(app_texture[1])
            if tw > 0 and th > 0:
                if view == '2d':
                    side = min(cap_w, cap_h, tw, th)
                    side = max(64, (side // 16) * 16)
                    return side, side
                if th < cap_h:
                    h = max(64, (th // 16) * 16)
                    w = min(cap_w, max(64, (int(round(h * 32 / 9)) // 16) * 16))
                    return w, h
        return cap_w, cap_h
    if view not in SIZES or type(max_size) is not int or max_size <= 0:
        raise ValueError('Unknown Raw mirror size: ' + repr((view, max_size)))
    # The section 1 sizes; any other request takes the nearest one above it (the largest at most).
    sizes = SIZES[view]
    return sizes[min((size for size in sizes if size >= max_size), default=max(sizes))]


def frame_plan(max_fps, hz=80):
    """(divider, cap) for the runtime's frame divider and the encoder's cap, for at most max_fps pictures a second.

    The runtime sends every first, second, third or fourth frame of the headset (80 Hz: 80, 40, 26.7 or 20 a second).
    An even divider close to the request (within 15 %) keeps an even rhythm: 30 -> every third frame (26.7). Otherwise
    every frame, capped by the encoder: 60 -> 80 capped at 60, measured at 59.9."""
    max_fps = int(max_fps)
    if max_fps < 1:
        raise ValueError('Frame rate must be positive.')
    for divider in (1, 2, 3, 4):
        rate = hz / divider
        if rate <= max_fps:
            if rate >= .85 * max_fps:
                return divider, 0
            break
    divider = 1
    while divider < 4 and hz / (divider + 1) >= max_fps:
        divider += 1
    return divider, (max_fps if hz / divider > max_fps else 0)


STEPS = (1, 2, 3, 4, 6, 8)      # the runtime's frame dividers the mirror uses, fastest first


def calmer_divider(divider, rate, hz=80):
    """A divider the headset can keep up with, after it fell behind sending `rate` pictures a second at `divider`:
    about a fifth fewer than it managed. None when there is no slower one."""
    slower = [step for step in STEPS if step > divider]
    if not slower:
        return None
    if divider > 1 and .9 * 60 <= rate * divider <= 1.1 * 90:
        hz = rate * divider                 # it sent all it was asked for, so this is the headset's refresh rate
    return next((step for step in slower if hz / step <= .8 * rate), slower[-1])


def shape(width, height, eye):
    eye_width = width // 2 if eye == 2 else width
    return 'square' if eye_width == height else 'wide'


def home_point(name, u, v):
    """The Home cursor's (u, v) for a point of the clean picture's left eye, or None where the Home cannot point."""
    matrix = HOMOGRAPHIES[name]
    w = matrix[2][0] * u + matrix[2][1] * v + matrix[2][2]
    if w <= 1e-6:
        return None
    return ((matrix[0][0] * u + matrix[0][1] * v + matrix[0][2]) / w,
            (matrix[1][0] * u + matrix[1][1] * v + matrix[1][2]) / w)


def present_frame(shown, frame, *, pair, view):
    """The clean picture from YUV: crop and scale before RGB. One upright eye is already every shown pixel, so that
    case returns None and the caller converts the whole frame as before."""
    return shown.image(frame, pair=pair, view=view, rotate=False)


def compose(original, *, pair=False, view='2d'):
    """The window's picture: the eye as sent (already upright), or each eye squeezed by two for Half SBS."""
    from PIL import Image
    if view == 'half_sbs' and not pair:
        raise ValueError('Half SBS needs both source eyes.')
    if not pair:
        return original
    width, height = original.size
    half = width // 2
    if view == '2d':
        return original.crop((0, 0, half, height))
    result = Image.new('RGB', (half, height))
    result.paste(original.crop((0, 0, half, height)).resize((half // 2, height), Image.Resampling.BILINEAR), (0, 0))
    result.paste(original.crop((half, 0, width, height)).resize((half - half // 2, height), Image.Resampling.BILINEAR), (half // 2, 0))
    return result


def transform(*, pair, view):
    return {'presentation': view, 'engine': 'clean', 'source_eyes': 'left and right' if pair else 'left',
            'rotation': 'none', 'eye_order': ['left', 'right'] if view == 'half_sbs' else ['left'],
            'horizontal_scale_per_eye': .5 if view == 'half_sbs' else 1,
            'method': 'upright eye pair, each eye squeezed by two' if view == 'half_sbs'
                      else 'left half of the upright pair' if pair else 'upright left eye'}


def picture_is_dark(image, limit=4.0):
    """True for a picture that is black, or nearly: what the Raw mirror sends while an app shows its loading screen."""
    from PIL import ImageStat
    small = image.convert('L').resize((32, 32))
    # Raw omits passthrough. A small Home grid on black can average
    # below four even with dozens of clearly lit cells. Ignore isolated noise.
    return ImageStat.Stat(small).mean[0] < limit and sum(small.histogram()[32:]) < 4


def opening_note(opening, dark, now):
    """The control window's note while an app the Manager opened loads: (text or None, keep the request).

    The loading screen is black in the Clean mirror. The note shows while the picture is dark, and ends when the app
    shows something; a picture that never goes dark within 10 s (a 2D window) ends it too, and so do 45 s."""
    if not opening:
        return None, False
    age = now - opening['at']
    if age > 45:
        return None, False
    if dark:
        opening['seen_dark'] = True
        return 'Opening ' + str(opening.get('label') or 'the app') + '…', True
    if opening.get('seen_dark') or age > 10:
        return None, False
    return None, True


def helper_command(remote, token, width, height, bit_rate, eye, divider, cap):
    """The headset shell line: the helper; on any end of the shell, the helper is ended if it still runs (a PC that never
    connected, or vanished) and the stop is sent while the property still holds this picture's number."""
    stop = 'am broadcast -a ' + ACTION + ' --ei displayId -1 --receiver-foreground >/dev/null 2>&1'
    return ("trap '' PIPE; D=%d; C=; " % display_number(token) +
            'restore() { if [ -n "$C" ] && kill -0 "$C" 2>/dev/null; then kill "$C" 2>/dev/null; fi; '
            # Three readings in a row without our number before giving up: the runtime writes it after the start.
            'i=0; n=0; while [ "$i" -lt 16 ]; do v=$(getprop ' + PROPERTY + '); '
            'if [ "$v" = "$D" ]; then ' + stop + '; n=0; else n=$((n+1)); [ "$n" -ge 3 ] && break; fi; '
            'sleep 0.25; i=$((i+1)); done; '
            'echo "PFDM_CLEAN_IDLE=$(getprop ' + PROPERTY + ')"; }; '
            'trap restore EXIT INT TERM HUP; '
            'echo PFDM_CLEAN_SHELL=$$; '
            'CLASSPATH=' + remote + ' app_process / pfdm.SingleEye resource=' + token + ' socket=pfdm_clean_' + token +
            ' width=%d height=%d bitrate=%d eye=%d divider=%d cap=%d display=$D & ' % (width, height, bit_rate, eye, divider, cap) +
            'C=$!; wait "$C"; echo "PFDM_CLEAN_EXIT=$?"')


class CleanVideo(DirectVideo):
    engine = 'clean'
    report_name = 'clean-video-'

    def __init__(self, session, *, view='2d', max_size=None, app_texture=None, least_divider=1, before=None):
        pair = view == 'half_sbs'
        super().__init__(session, display_id=0, capture_pair=pair, view=view)
        if max_size is not None:
            self.max_size = max_size
        if getattr(session, 'guest', False):
            from session import guest_video_options
            capped = guest_video_options({'max_size': self.max_size, 'max_fps': self.max_fps, 'video_bit_rate': self.bit_rate}, view=view)
            self.max_size = capped['max_size']
            self.max_fps = capped['max_fps']
            self.bit_rate = capped.get('video_bit_rate', self.bit_rate)
            app_texture = None
        self.app_texture = app_texture
        self.width, self.height = picture_size(view, self.max_size, app_texture=app_texture)
        self.eye = 2 if pair else 0
        self.least_divider = least_divider
        self.divider, self.cap = frame_plan(self.max_fps)
        if least_divider > self.divider:
            self.divider, self.cap = least_divider, 0     # the headset fell behind (steady_picture): fewer pictures
        self.shape = shape(self.width, self.height, self.eye)
        self.display = display_number(self.token)
        self.remote = '/data/local/tmp/pfdm-clean-' + self.token + '.jar'
        self.clock = '/data/local/tmp/pfdm-clean-clock-' + self.token
        self.heartbeat = None
        self.idle_after = None
        # Black watch: after a headset restart the runtime can keep drawing black into our
        # surface until the mirror is linked again. dark_since is when the pictures went black (None while they show anything).
        self.dark_since = None
        self.bright_seen = False
        self._dark_checked = 0.0
        self.steady = steady_picture.SteadyPicture(before)
        self.metrics['kept_back_pictures'] = 0
        self.timings['steady_ms'] = deque(maxlen=2048)
        self.report.update(source='SingleEyeCast eye %d H.264, framed protocol' % self.eye, engine='clean',
                           max_size=self.max_size, requested_max_fps=self.max_fps, video_bit_rate=self.bit_rate,
                           rotation='none', picture=[self.width, self.height], eye=self.eye, shape=self.shape,
                           frame_divider=self.divider, encoder_cap=self.cap, display_number=self.display,
                           window_transform=transform(pair=pair, view=view))
        if app_texture is not None:
            self.report['app_texture'] = list(app_texture)

    def _compose(self, original, view):
        return compose(original, pair=self.capture_pair, view=view)

    def _transform(self, view):
        return transform(pair=self.capture_pair, view=view)

    def home_point(self, u, v):
        return home_point(self.shape, u, v)

    def silence_limit(self):
        return SILENCE_SECONDS

    def _keeps(self, frame, capture, pts):
        """False for a picture that came without the open app (steady_picture). A recording is then looked through too."""
        if self.steady is None:
            return True
        before = time.perf_counter()
        try:
            shown = self.steady.keep(steady_picture.small(self._on_this_pc(frame)), capture)
        except Exception as exc:
            # The mirror matters more than this: it goes on as it came.
            self.steady = None
            self.report['steady_picture_failed'] = str(exc)[:200]
            return True
        self.timings['steady_ms'].append(1000 * (time.perf_counter() - before))
        if not shown:
            self.metrics['kept_back_pictures'] += 1
            with self.lock:
                job = self.record_job
            if job is not None:
                job.odd_pictures_seen()
        return shown

    def _on_this_pc(self, frame):
        return frame

    def _note_picture(self, image):
        now = time.monotonic()
        if now - self._dark_checked < BLACK_CHECK_SECONDS:
            return
        self._dark_checked = now
        if picture_is_dark(image):
            if self.dark_since is None:
                self.dark_since = now
        else:
            self.dark_since = None
            self.bright_seen = True

    def dark_for(self):
        """Seconds the pictures have been black without a break (0.0 while they show anything, or none came)."""
        since = self.dark_since
        return 0.0 if since is None else time.monotonic() - since

    def age(self):
        """Seconds since this picture was started."""
        started = getattr(self, 'started_at', None)
        return 0.0 if started is None else time.monotonic() - started

    def silent_for(self):
        """Seconds since the last packet, or since the start when none came."""
        last = self.last_received or getattr(self, 'started_at', None)
        return 0.0 if last is None else time.monotonic() - last

    def start(self):
        av = require_av()
        s = self.session
        s.identity()
        if s.closed or not ('ready' in s.report or getattr(s, 'owner_awake', False)):
            raise RuntimeError('Ready owned game session required.')
        s.previews.append(self)
        try:
            # A number of ours with no helper of ours alive is what a crash left: put the normal value back first.
            value = s.shell('getprop', PROPERTY).strip()
            helpers = [row for row in s.shell('ps -A -o PID,ARGS').splitlines() if 'pfdm.SingleEye' in row.split()]
            action = leftover(value, bool(helpers))
            self.report['property_before'] = {'value': value, 'our_helpers_running': len(helpers), 'action': action}
            if action == 'clear':
                s.shell('am', 'broadcast', '-a', ACTION, '--ei', 'displayId', '-1', '--receiver-foreground')
                self.report['property_before']['after'] = s.shell('getprop', PROPERTY).strip()
            # Every step that leaves something on the headset runs under the stop lock and only while not stopped, so a
            # Stop during this start either comes before it (nothing is made) or after it (stop() removes what was made).
            self.resource_receipt = self._step(lambda: session_resources.begin(s, 'clean', self.token, [CLOCK, JAR]))
            self._step(lambda: setattr(self, 'transfer_started', True))
            self._step(lambda: s.adb_run('push', str(CLOCK), self.clock))
            s.shell('chmod', '755', self.clock)
            self.offset, self.report['clock_anchor'] = clock_anchor(lambda: s.shell(self.clock, '--clock'))
            s.shell('rm', self.clock)
            self._step(lambda: s.adb_run('push', str(JAR), self.remote))
            self.port = self._step(lambda: s.adb_run('forward', 'tcp:0', 'localabstract:pfdm_clean_' + self.token))
            if not self.port.isdecimal():
                raise RuntimeError('Video forward was not allocated.')
            if self.max_size in (0, 'native') and self.app_texture is None:
                tex = read_app_texture(s)
                if tex is not None:
                    self.app_texture = tex
                    self.width, self.height = picture_size(self.view, self.max_size, app_texture=tex)
                    self.shape = shape(self.width, self.height, self.eye)
                    self.report.update(picture=[self.width, self.height], shape=self.shape, app_texture=list(tex))
            command = helper_command(self.remote, self.token, self.width, self.height, self.bit_rate, self.eye, self.divider, self.cap)
            self.started_at = time.monotonic()
            self.process = self._step(lambda: subprocess.Popen([str(s.adb), '-s', s.endpoint, 'shell', '-T', command], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW))

            def logs():
                for line in self.process.stdout:
                    line = line.rstrip()
                    self.rows.append(line)
                    if line.startswith('PFDM_CLEAN_IDLE='):
                        self.idle_after = line.split('=', 1)[1]
            threading.Thread(target=logs, daemon=True).start()
            deadline = time.monotonic() + 12
            while True:
                try:
                    self.sock = self._step(lambda: socket.create_connection(('127.0.0.1', int(self.port)), timeout=1))
                    if receive(self.sock, 1) != b'\0':
                        raise ValueError('Invalid Raw mirror handshake.')
                    break
                except (OSError, EOFError):
                    if self.sock:
                        self.sock.close()
                        self.sock = None
                    if time.monotonic() > deadline or self.process.poll() is not None:
                        raise RuntimeError('The Raw mirror helper did not listen: ' + repr(self.rows[-5:]))
                    time.sleep(.1)
            self.sock.settimeout(15)
            if receive(self.sock, 4) != b'h264':
                raise ValueError('Expected H.264 video stream.')
            self.sock.settimeout(None)
            self.decoder = av.CodecContext.create('h264', 'r')
            self.decoder.thread_count = 1
            self.encoder = threading.Thread(target=self._encode, daemon=True)
            self.encoder.start()
            self.thread = threading.Thread(target=self._read, daemon=True)
            self.thread.start()
            self.heartbeat = threading.Thread(target=self._beat, daemon=True)
            self.heartbeat.start()
            # The helper stops the picture when this PC is silent; the first picture proves the runtime took the surface.
            deadline = time.monotonic() + 8
            while self.metrics['decoded_frames'] == 0:
                if self.error or self.closed:
                    raise RuntimeError(self.error or 'The Raw mirror stopped while starting.')
                if time.monotonic() > deadline:
                    raise RuntimeError('The headset sent no clean picture: ' + repr(self.rows[-5:]))
                time.sleep(.05)
            self.report['first_picture_seconds'] = round(time.monotonic() - self.started_at, 3)
            from wifi_latency import ensure as wifi_low_latency
            self.report['wifi_low_latency'] = wifi_low_latency(s).report
            return self
        except Exception:
            self.stop()
            raise

    def _step(self, action):
        with self.stop_lock:
            if self.closed:
                raise RuntimeError('The Raw mirror was stopped while it started.')
            return action()

    def _beat(self):
        while not self.closed:
            try:
                self.sock.sendall(b'\1')
            except OSError:
                return
            time.sleep(HEARTBEAT_SECONDS)

    def _recording_metadata(self):
        metadata = super()._recording_metadata()
        metadata.update(recording_rotation_degrees_ccw=0, engine='clean',
                        server_transform={'picture': [self.width, self.height], 'eye': self.eye,
                                          'frame_divider': self.divider, 'encoder_cap': self.cap},
                        client_transform={'rotation': 'none', 'method': 'encoded clean picture unchanged'})
        return metadata

    def _wait_helper_exit(self):
        session_resources.wait_holder_exit(self.session.shell, 'clean', self.token)

    def stop(self):
        clean = super().stop()
        # The helper's shell sends the stop while the property holds this picture's number; confirm it here once more, the
        # PC's last word. Another number is another picture (a newer one of ours, or another app's): it is left alone.
        try:
            idle = self.session.shell('getprop', PROPERTY).strip()
            if idle == str(self.display):
                self.session.shell('am', 'broadcast', '-a', ACTION, '--ei', 'displayId', '-1', '--receiver-foreground')
                idle = self.session.shell('getprop', PROPERTY).strip()
            self.report['single_eye_display_after'] = idle
            if idle == str(self.display):
                self.report.setdefault('cleanup_errors', []).append(PROPERTY + ' stayed ' + idle)
                clean = self.clean = False
        except Exception as exc:
            self.report['single_eye_display_after'] = None
            self.report.setdefault('cleanup_errors', []).append('Could not read ' + PROPERTY + ': ' + str(exc))
            clean = self.clean = False
        self.report['helper_idle_reported'] = self.idle_after
        (self.session.output / (self.report_name + self.token + '.json')).write_text(json.dumps(self.report, indent=2), encoding='utf-8')
        return clean
