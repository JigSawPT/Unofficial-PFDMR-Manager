"""Optional PC recording of the existing H.264 stream; no second capture.

The reader only queues immutable packets. A single worker owns the MP4, so a
slow disk or recording failure cannot block decoding or headset restoration.
"""
from datetime import datetime
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
from media_components import FFMPEG, VideoComponentMissing, require_av, require_ffmpeg



def view_filter(transform):
    """ffmpeg filter that arranges a recorded source pair like the window (each eye rotated 90 CCW;
    Half SBS squeezes each eye to half width), or None when the MP4 already plays as seen."""
    if not isinstance(transform, dict) or transform.get('source_eyes') != 'left and right':
        return None
    if transform.get('rotation') == 'none':
        # The Clean mirror's pair is already upright: Half SBS squeezes the whole pair to half width; 2D keeps the left eye.
        if transform.get('presentation') == 'half_sbs':
            return '[0:v]scale=trunc(iw/4)*2:ih,format=yuv420p'
        return '[0:v]crop=trunc(iw/4)*2:ih:0:0,format=yuv420p'
    left = 'crop=trunc(iw/4)*2:ih:0:0,transpose=2'
    if transform.get('presentation') == 'half_sbs':
        right = 'crop=trunc(iw/4)*2:ih:trunc(iw/4)*2:0,transpose=2'
        return ('[0:v]split=2[a][b];[a]' + left + ',scale=trunc(iw/4)*2:ih[l];'
                '[b]' + right + ',scale=trunc(iw/4)*2:ih[r];[l][r]hstack=inputs=2,format=yuv420p')
    return '[0:v]' + left + ',format=yuv420p'


class _ViewCopyCancelled(Exception):
    pass


def odd_pictures(source):
    """Times in the file, in microseconds, of the pictures that came without the app (steady_picture). The first seconds
    are looked at once before, so that what is learned there counts from the first picture on."""
    from steady_picture import SteadyPicture, small
    with require_av().open(str(source)) as file:
        pictures = [(float(frame.time), small(frame)) for frame in file.decode(video=0)]
    steady = SteadyPicture()
    opening = [item for item in pictures if item[0] < 4]
    for at, picture in opening:
        steady.keep(picture, at)
    shift = opening[-1][0] + .04 if opening else 0
    return {round(at * 1000000) for at, picture in pictures if not steady.keep(picture, at + shift)}


def without_pictures(source, left_out, *, rotation=0, cancel_event=None):
    """Make the recording again without the pictures the mirror kept back; the one before each stays on for longer.
    `left_out` holds their times in the file, in microseconds. Returns how many were left out."""
    av = require_av()
    source = Path(source)
    partial = source.with_name(source.stem + '.part.mp4')
    partial.unlink(missing_ok=True)
    gone = 0
    try:
        with av.open(str(source)) as original, av.open(str(partial), 'w', format='mp4') as output:
            video = original.streams.video[0]
            length = round(float(video.duration * video.time_base) * 1000000) if video.duration else None
            stream = output.add_stream('libx264', rate=60, options={'preset': 'veryfast', 'crf': '18', 'bf': '0'})
            stream.width, stream.height, stream.pix_fmt = video.width, video.height, 'yuv420p'
            stream.time_base = stream.codec_context.time_base = Fraction(1, 1000000)
            if rotation:
                stream.set_display_rotation(rotation)
            last = None
            for frame in original.decode(video):
                if cancel_event is not None and cancel_event.is_set():
                    raise _ViewCopyCancelled('Cancelled when the session closed.')
                at = round(float(frame.pts * frame.time_base) * 1000000)
                if any(abs(at - other) <= 100 for other in left_out):
                    gone += 1
                    continue
                shown = av.VideoFrame.from_ndarray(frame.to_ndarray(format='yuv420p'), format='yuv420p')
                shown.pts, shown.time_base = (at if last is not None else 0), Fraction(1, 1000000)
                output.mux(stream.encode(shown))
                last = shown
            if last is None:
                raise RuntimeError('No picture would be left in the recording.')
            if length is not None and length - 1000 > last.pts:
                # The last picture once more at the very end, so the file keeps its length.
                end = av.VideoFrame.from_ndarray(last.to_ndarray(), format='yuv420p')
                end.pts, end.time_base = length - 1000, Fraction(1, 1000000)
                output.mux(stream.encode(end))
            output.mux(stream.encode())
        if gone:
            partial.replace(source)
    finally:
        partial.unlink(missing_ok=True)
    return gone


def write_view_copy(source, transform, *, ffmpeg=FFMPEG, run=subprocess.run, cancel_event=None):
    """Best effort: <name>-view.mp4 arranged like the window. The original MP4 is never changed."""
    graph = view_filter(transform)
    if graph is None:
        return None
    if cancel_event is not None and cancel_event.is_set():
        raise _ViewCopyCancelled('Cancelled when the session closed.')
    require_ffmpeg(ffmpeg)
    target = Path(source).with_name(Path(source).stem + '-view.mp4')
    if target.exists():
        raise RuntimeError('An arranged copy already exists: ' + target.name)
    # Written under a temporary name and renamed at the end, so an interrupted copy never looks finished.
    partial = target.with_name(target.stem + '.part.mp4')
    partial.unlink(missing_ok=True)
    cmd = [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(source),
           '-filter_complex', graph, '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', str(partial)]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        if run is subprocess.run and cancel_event is not None:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    text=True, errors='replace', creationflags=flags)
            deadline = time.monotonic() + 120
            try:
                while True:
                    if cancel_event.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=0.5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            try:
                                proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                pass
                        raise _ViewCopyCancelled('Cancelled when the session closed.')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        proc.kill()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                        raise subprocess.TimeoutExpired(cmd, 120)
                    try:
                        proc.wait(timeout=min(0.1, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                stderr_text = proc.stderr.read() if proc.stderr is not None else ''
                rc = proc.returncode
            finally:
                if proc.stderr is not None:
                    try:
                        proc.stderr.close()
                    except OSError:
                        pass
            if rc != 0 or not partial.is_file():
                raise RuntimeError('The arranged copy could not be made: ' + (stderr_text or '').strip()[:200])
        else:
            result = run(cmd, capture_output=True, text=True, errors='replace', timeout=120, creationflags=flags)
            if result.returncode != 0 or not partial.is_file():
                raise RuntimeError('The arranged copy could not be made: ' + (result.stderr or '').strip()[:200])
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return target


def media_folder(kind):
    """Respect the current Windows user's redirected Pictures/Videos folder."""
    if kind not in ('Pictures', 'Videos'):
        raise ValueError('Expected Pictures or Videos.')
    folder = Path.home() / kind
    try:
        import os
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
            value, _ = winreg.QueryValueEx(key, 'My Pictures' if kind == 'Pictures' else 'My Video')
        folder = Path(os.path.expandvars(value))
    except (ImportError, OSError):
        pass
    return folder / 'PFDM Manager'


def capture_stem(kind):
    folder = media_folder(kind)
    folder.mkdir(parents=True, exist_ok=True)
    subsecond = f'{time.time_ns() % 1_000_000_000:09d}'[:6]
    return folder / ('headset-' + datetime.now().strftime('%Y%m%d-%H%M%S-') + subsecond)


class VideoRecording:
    """Copy framed, monotonic H.264 packets to one finite, video-only MP4.

    Start at the next keyframe. scrcpy's low-latency H.264 has no B frames;
    presentation timestamps are preserved, with duration inferred from the next
    packet. The final static frame may cover the remaining requested interval.
    """
    def __init__(self, stem, metadata, *, seconds=10, queue_size=256):
        if not 0 < seconds <= 10:
            raise ValueError('Recording duration must be between zero and ten seconds.')
        self.path = Path(stem).with_suffix('.mp4')
        self.receipt = Path(stem).with_suffix('.json')
        self.seconds = seconds
        self.queue = queue.Queue(maxsize=queue_size)
        self.done = threading.Event()
        self.end = threading.Event()
        self._cancel_view = threading.Event()
        self.lock = threading.Lock()
        self.reason = None
        self.failure = None
        self.queued_bytes = 0
        self.odd_seen = False     # the mirror kept a picture back while this was recorded
        self.requested_at = time.monotonic()
        self.rotation = metadata.get('recording_rotation_degrees_ccw', 90)
        self.report = dict(metadata, video_file=str(self.path), audio=False,
            codec='H.264 packet copy; no re-encoding', time_base='1/1000000',
            requested_seconds=seconds, requested_host_monotonic=self.requested_at,
            rotation_degrees_ccw=self.rotation, packets=0, complete=False)
        self.thread = threading.Thread(target=self._run, name='PFDM video recording', daemon=True)
        self.thread.start()

    def feed(self, payload, pts, keyframe, config):
        """Nonblocking; errors belong to this recording, never to the stream."""
        with self.lock:
            if self.end.is_set() or self.done.is_set():
                return
            if self.queued_bytes + len(payload) > 32 * 1024 * 1024:
                self.failure = 'Recording disk queue exceeded 32 MiB.'
                self.reason = 'queue_overflow'; self.end.set(); return
            try:
                self.queue.put_nowait((payload, pts, keyframe, config, time.monotonic()))
                self.queued_bytes += len(payload)
            except queue.Full:
                self.failure = 'Recording disk queue filled.'
                self.reason = 'queue_overflow'; self.end.set()

    def odd_pictures_seen(self):
        """The mirror kept a picture back: the finished file is looked through and made again without such pictures."""
        self.odd_seen = True

    def request_stop(self, reason='user_stop'):
        with self.lock:
            if self.reason is None:
                self.reason = reason
            if reason in ('session_closed', 'source_closed'):
                self._cancel_view.set()
            self.end.set()

    def close(self, reason='source_closed'):
        self._cancel_view.set()
        self.request_stop(reason)
        if self.thread is not threading.current_thread():
            self.thread.join(timeout=5)
        return self.done.is_set()

    def _run(self):
        output = handle = template = stream = pending = None
        first_pts = last_pts = first_received = None
        last_interval = 1
        end_pts = None
        try:
            av = require_av()
            while True:
                # Ordinary pictures may arrive continuously without a keyframe.
                # Their arrival must not keep the initial wait alive forever.
                if first_pts is None and time.monotonic() >= self.requested_at + 10:
                    self.reason = self.reason or 'no_keyframe'
                    break
                try:
                    item = self.queue.get(timeout=.05)
                    with self.lock:
                        self.queued_bytes -= len(item[0])
                except queue.Empty:
                    if self.end.is_set():
                        break
                    deadline = (first_received + self.seconds) if first_received is not None else (self.requested_at + 10)
                    if time.monotonic() >= deadline:
                        self.reason = 'duration' if first_received is not None else 'no_keyframe'
                        if first_pts is not None:
                            end_pts = first_pts + round(self.seconds * 1000000)
                        break
                    continue
                payload, pts, keyframe, config, received = item
                if first_pts is None:
                    if not keyframe or not config:
                        continue
                    first_pts = pts; first_received = received
                    self.report.update(first_source_pts_us=pts,
                        keyframe_wait_seconds=received-self.requested_at)
                    template = av.open(io.BytesIO(config + payload), format='h264')
                    # Exclusive creation keeps an existing recording untouched.
                    handle = self.path.open('xb')
                    output = av.open(handle, 'w', format='mp4')
                    stream = output.add_stream_from_template(template.streams.video[0])
                    stream.time_base = Fraction(1, 1000000)
                    stream.set_display_rotation(self.rotation)
                    self.report['encoded_dimensions'] = [stream.width, stream.height]
                    payload = config + payload
                if last_pts is not None and pts <= last_pts:
                    raise ValueError('H.264 presentation timestamps did not advance; recording stopped.')
                boundary = first_pts + round(self.seconds * 1000000)
                if pts >= boundary:
                    end_pts = boundary; self.reason = 'duration'; break
                if pending is not None:
                    last_interval = pts - last_pts
                    self._mux(output, stream, pending, first_pts, pts)
                pending = (payload, pts, keyframe)
                last_pts = pts
            if pending is not None:
                if end_pts is None:
                    # Early close retains exactly the received pictures; do not
                    # claim the unobserved remainder of a ten-second capture.
                    end_pts = min(first_pts + round(self.seconds*1000000), last_pts + last_interval)
                self._mux(output, stream, pending, first_pts, end_pts)
                self.report['duration_seconds'] = (end_pts-first_pts)/1000000
                self.report['final_packet_duration_seconds'] = (end_pts-last_pts)/1000000
                self.report['final_packet_duration_inferred'] = True
                self.report['last_source_pts_us'] = last_pts
            elif not self.failure:
                self.failure = 'No keyframe was received; no video file was created.'
        except Exception as exc:
            self.failure = str(exc)
        finally:
            for resource in (output, handle, template):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception as exc:
                        self.failure = self.failure or str(exc)
            self.report.update(end_reason=self.reason or 'recording_error', error=self.failure,
                complete=self.reason == 'duration' and not self.failure,
                finished_host_monotonic=time.monotonic())
            if self.path.exists() and self.report.get('packets') and not self.failure:
                try:
                    left_out = odd_pictures(self.path) if self.odd_seen and not self._cancel_view.is_set() else None
                    if left_out and not self._cancel_view.is_set():
                        self.report['left_out_pictures'] = without_pictures(
                            self.path, left_out, rotation=self.rotation, cancel_event=self._cancel_view)
                        self.report['codec'] = 'H.264, encoded again without the pictures that came without the app'
                except Exception as exc:
                    self.report['left_out_error'] = str(exc)[:300]     # the file stays as it was received
                # A 3D source pair is stored as received (each eye on its side); add a copy that plays like the window.
                try:
                    view_copy = write_view_copy(self.path, self.report.get('window_transform'),
                                                cancel_event=self._cancel_view)
                    if view_copy is not None:
                        self.report['view_file'] = str(view_copy)
                except _ViewCopyCancelled as exc:
                    self.report['view_error'] = str(exc)[:300]
                except VideoComponentMissing as exc:
                    # No FFmpeg yet: the original is kept; the window tells the person (report['view_needs_ffmpeg']).
                    self.report['view_error'] = str(exc)[:300]
                    self.report['view_needs_ffmpeg'] = True
                except Exception as exc:
                    self.report['view_error'] = str(exc)[:300]
            try:
                if self.path.exists() and self.report['packets']:
                    self.report['sha256'] = hashlib.sha256(self.path.read_bytes()).hexdigest()
                with self.receipt.open('x', encoding='utf-8') as receipt:
                    json.dump(self.report, receipt, indent=2)
            except Exception as exc:
                self.report['error'] = self.failure = self.failure or str(exc)
                self.report['complete'] = False
            finally:
                self.done.set()

    def _mux(self, output, stream, item, first_pts, next_pts):
        import av
        payload, pts, keyframe = item
        packet = av.Packet(payload)
        packet.stream = stream
        packet.pts = packet.dts = pts-first_pts
        packet.duration = max(1, next_pts-pts)
        packet.time_base = Fraction(1, 1000000)
        packet.is_keyframe = keyframe
        output.mux(packet)
        self.report['packets'] += 1
