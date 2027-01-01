"""The newer way to read, decode and draw the headset picture. Loaded only when it was chosen (picture_choice.py).

Today's classes do all the rest and stay as they are: FastDirectVideo and FastCleanVideo add to DirectVideo and
CleanVideo, FollowingVideo adds to the one in following_video.py. What changes here:

- reading does not wait for decoding: the reader hands its packets to a short queue that another thread empties;
- the graphics card can decode, and the processor takes over at the next key picture when it fails;
- the picture is made at the size of the window, in memory, without the JPEG step;
- the graphics card can also draw it (gpu_surface.py). When it fails, this window goes back to the processor for good.
"""
from collections import deque
from fractions import Fraction
import io
import json
import queue
import threading
import time

import following_video
from clean_video import BLACK_CHECK_SECONDS, CleanVideo
from direct_video import DirectVideo, ShownPicture
from gpu_surface import BUSY, GpuFrameSnapshot, canvas_layout, strongest_adapter, view_dimensions
from picture_choice import choice
from stereo_view import fit_half_sbs, straighten

# At most this many packets wait to be decoded, a fraction of a second of picture. When decoding is slower than the
# headset the reader waits, as it always did, instead of letting the picture fall further and further behind.
QUEUE_PACKETS = 12
QUEUE_BYTES = 16 * 1024 * 1024
KEY_PICTURE_SECONDS = 5.0   # both mirrors ask the headset for a key picture every one or two seconds
CARD_BLACK_CHECK_SECONDS = 1.0
BAD_PACKETS = 30            # this many failures in a row are a broken stream, not a damaged packet
BACK_TO_PROCESSOR = 'The graphics card could not show the picture, so the Manager went back to Processor.'


class BoundedPacketQueue:
    """First in, first out, bounded by packets and by bytes. close() never blocks and never drops what is waiting:
    the consumer gets the packets left and then None."""

    def __init__(self, max_packets=QUEUE_PACKETS, max_bytes=QUEUE_BYTES):
        self.max_packets, self.max_bytes = max(1, int(max_packets)), max(1, int(max_bytes))
        self.items, self.bytes, self.closed = deque(), 0, False
        self.changed = threading.Condition()
        self.max_depth = 0

    @staticmethod
    def size_of(packet):
        size = getattr(packet, 'size', None)
        if size is not None:
            return int(size)
        return len(packet) if hasattr(packet, '__len__') else 0

    def put(self, packet, timeout=None):
        size = self.size_of(packet)
        with self.changed:
            # One packet larger than the whole limit still passes when nothing else waits.
            room = lambda: (self.closed or not self.items
                            or (len(self.items) < self.max_packets and self.bytes + size <= self.max_bytes))
            if not self.changed.wait_for(room, timeout):
                raise queue.Full
            if self.closed:
                return
            self.items.append((packet, size))
            self.bytes += size
            self.max_depth = max(self.max_depth, len(self.items))
            self.changed.notify_all()

    def get(self, timeout=None):
        with self.changed:
            if not self.changed.wait_for(lambda: self.items or self.closed, timeout):
                raise queue.Empty
            if not self.items:
                return None
            packet, size = self.items.popleft()
            self.bytes -= size
            self.changed.notify_all()
            return packet

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()


def nal_types(payload):
    """The H.264 unit types in a packet (5 is a key picture, 7 its settings)."""
    data = bytes(payload)
    at = data.find(b'\0\0\1')
    while 0 <= at and at + 3 < len(data):
        yield data[at + 3] & 31
        at = data.find(b'\0\0\1', at + 3)


def available_decoders():
    try:
        from av.codec.hwaccel import hwdevices_available
        return tuple(hwdevices_available())
    except Exception:
        return ()


def open_decoder(preference, *, surface=False, threads=1, without=()):
    """(decoder, what it is). 'auto' tries the graphics card and ends on the processor, with the reasons kept.
    `without` names the ones that already failed on this stream.

    With a surface the decoded picture stays on the card (d3d11va); without one, cuda is tried first because its
    copy back to this PC's memory is made only for the pictures that are shown."""
    import av
    tried = []

    def processor(reason=None):
        decoder = av.CodecContext.create('h264', 'r')
        if threads > 1:
            decoder.thread_type = 'SLICE'
        decoder.thread_count = threads
        return decoder, {'backend': 'cpu', 'on_card': False, 'threads': threads, 'reason': reason, 'tried': tried}

    if preference == 'cpu':
        return processor()
    candidates = {'d3d11va': [('d3d11va', surface)], 'cuda': [('cuda', True)],
                  'auto': [('d3d11va', True), ('cuda', True), ('d3d11va', False)] if surface else [('cuda', True), ('d3d11va', False)]}
    available = available_decoders()
    for backend, on_card in candidates[preference]:
        error = 'failed on this stream' if backend in without else 'not available'
        if backend in available and backend not in without:
            try:
                from av.codec.hwaccel import HWAccel
                card = strongest_adapter() if backend == 'd3d11va' else None
                decoder = av.CodecContext.create('h264', 'r', hwaccel=HWAccel(
                    device_type=backend, device=str(card[0]) if card else None, allow_software_fallback=False, is_hw_owned=on_card))
                decoder.thread_count = 1
                decoder.open()
                return decoder, {'backend': backend, 'on_card': on_card, 'card': card[1] if card else None, 'threads': 1,
                                 'reason': None, 'tried': tried}
            except Exception as exc:
                error = str(exc)
        tried.append({'backend': backend, 'on_card': on_card, 'error': error})
    return processor(tried[-1]['error'])


def block_picture(frame):
    """An rgb0 frame as one contiguous picture: Tk copies it in one go, about twice as fast."""
    from PIL import Image
    plane = frame.planes[0]
    if plane.line_size <= 0:
        return frame.to_image()
    size = frame.width, frame.height
    source = Image.frombuffer('RGB', size, memoryview(plane), 'raw', 'RGBX', plane.line_size, 1)
    source.load()
    out = Image.new('RGB', size)
    if not out.im.isblock():
        block = Image.core.new_block('RGB', size)
        out = out._new(block)
    source.im.convert2(out.im, source.im)
    return out


def black_level_picture(frame):
    """A 32 x 32 grey picture of a decoded frame, for the Raw mirror's watch for black."""
    from PIL import Image
    plane = frame.planes[0]
    small = Image.frombuffer('L', (frame.width, frame.height), memoryview(plane), 'raw', 'L', plane.line_size, 1).resize((32, 32))
    if frame.format.name == 'yuvj420p' or int(getattr(frame, 'color_range', 0) or 0) == 2:
        return small
    return small.point([max(0, min(255, round((value - 16) * 255 / 219))) for value in range(256)])


class WindowPicture:
    """One picture made for the window: already fitted to the canvas, or already on the surface (presented)."""

    __slots__ = ('image', 'eyes', 'layout', 'view', 'roll', 'presented')

    def __init__(self, layout, view, roll, *, image=None, eyes=None, presented=False):
        self.layout, self.view, self.roll = layout, view, roll
        self.image, self.eyes, self.presented = image, eyes, presented

    @property
    def size(self):
        return self.layout['view_size']

    def fits(self, canvas_size, top, view, roll):
        return (self.layout.get('canvas_size') == canvas_size and self.layout['top'] == top
                and self.view == view and abs(self.roll - roll) < 1e-4)

    def sample(self):
        """A picture to test for black: the whole one, or one eye."""
        return self.image if self.image is not None else self.eyes['left']


class FittedPicture(ShownPicture):
    """ShownPicture that scales straight to the window, in YUV and before the turn, so only the pixels shown are
    converted. The two eyes of a 3D picture are made at the same time."""

    def __init__(self):
        super().__init__()
        self.pool = None
        self.guard = threading.Lock()

    def close(self):
        pool, self.pool = self.pool, None
        if pool is not None:
            pool.shutdown(wait=False)

    def fit(self, frame, *, pair, view, rotate, canvas_size, top, roll):
        """The picture for the window, or None for a frame this cannot handle (the caller uses today's way)."""
        if frame.format.name not in ('yuv420p', 'yuvj420p', 'nv12') or frame.width % 2 or frame.height % 2:
            return None
        if pair and (frame.width // 2) % 2 or view == 'half_sbs' and not pair:
            return None
        if frame.time_base is None:
            frame.time_base = Fraction(1, 1000000)
        layout = canvas_layout(view_dimensions(frame.width, frame.height, pair=pair, view=view, rotate=rotate),
                               canvas_size, view=view, top=top)
        if view == '2d':
            image = self._eye(frame, pair, rotate, 0, layout['fitted_size'])
            if roll:
                image = straighten(image, [(0, 0, *image.size)], roll)
            return WindowPicture(layout, view, roll, image=image)
        if self.pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pfdm-eye')
        rects = layout['local_eye_rects']
        left, right = [self.pool.submit(self._eye, frame, pair, rotate, eye, rects[name][2:])
                       for eye, name in enumerate(('left', 'right'))]
        eyes = {'left': left.result(), 'right': right.result()}
        if roll:
            # The eyes are squeezed to half their width in 3D: they are turned as if they were not.
            eyes = {name: straighten(image, [(0, 0, *image.size)], roll, 2.0) for name, image in eyes.items()}
        return WindowPicture(layout, view, roll, eyes=eyes)

    def _eye(self, frame, pair, rotate, eye, size):
        key = (frame.width, frame.height, frame.format.name, str(frame.time_base), pair, rotate, eye, size)
        with self.guard:
            graph = self.graphs.get(key)
            if graph is None:
                if len(self.graphs) > 32:   # a window being resized asks for many sizes
                    self.graphs.clear()
                graph = self.graphs[key] = self._fitted_graph(frame, pair, rotate, eye, size)
        graph.push(frame)
        return block_picture(graph.pull())

    @staticmethod
    def _fitted_graph(frame, pair, rotate, eye, size):
        import av
        width = frame.width // 2 if pair else frame.width
        wanted = size[::-1] if rotate else tuple(size)
        steps = []
        if pair:
            steps.append(('crop', '%d:%d:%d:0' % (width, frame.height, eye * width)))
        if wanted != (width, frame.height):
            steps.append(('scale', '%d:%d:flags=bilinear' % wanted))
        steps.append(('format', 'rgb0'))
        if rotate:
            steps.append(('transpose', '2'))
        graph = av.filter.Graph()
        nodes = [graph.add_buffer(template=frame)] + [graph.add(name, value) for name, value in steps] + [graph.add('buffersink')]
        graph.link_nodes(*nodes)
        graph.configure()
        return graph


class HandOver:
    """What today's reader sees as its decoder: it only puts the packet in the queue."""

    def __init__(self, stream):
        self.stream = stream

    def decode(self, packet):
        stream = self.stream
        while not stream.closed:
            if stream.decoding_error is not None:
                raise stream.decoding_error
            try:
                stream.packets.put(packet, timeout=.2)
                break
            except queue.Full:
                continue
        return ()


AGAIN = object()   # in the queue of pictures to make: make the last one again, for a new window size


class FastVideo:
    """The part DirectVideo and CleanVideo get when the newer code was chosen. Listed before them in the class."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        options = getattr(self.session, 'video_options', None) or {}
        self.on_card, self.decoder_asked, _ = choice(options)
        self.decoder_threads = max(1, int(options.get('decoder_threads', 1)))
        self.packets = BoundedPacketQueue()
        self.decoding = None                 # the decoding thread
        self.decoding_error = None           # raised again in the reader, which reports it as it always did
        self.real_decoder = None
        self.backend = 'cpu'
        self.waiting_key_since = None
        self.failed_decoders = []
        self.decoder_worked = False          # the present decoder already gave a picture
        self.bad_packets = 0
        self.graphics_failed = None          # why the graphics card was given up; FollowingVideo tells the person
        self.fitted = FittedPicture()
        self.canvas = None                   # (width, height, top, roll) of the window
        self.surface = None
        self.shown = deque(maxlen=600)       # (when, age in ms) of the pictures the graphics card drew
        self.metrics.update(decoder_fallbacks=0, skipped_until_key=0, decode_errors=0, card_pictures=0, made_again=0)
        self.timings.update({name: deque(maxlen=2048) for name in ('decoding_ms', 'download_ms', 'present_ms')})
        self.report.update(new_picture=True, graphics_card=self.on_card, decoder_asked=self.decoder_asked)

    # Reading and decoding

    def _read(self):
        """Today's reader as it is, with the queue in the place of its decoder."""
        self.decoder = HandOver(self)
        try:
            self.real_decoder, about = open_decoder(self.decoder_asked, surface=self.on_card, threads=self.decoder_threads)
            self.backend = about['backend']
            self.report['decoder'] = about
        except Exception as exc:
            self.decoding_error = exc
        self.decoding = threading.Thread(target=self._decode, name='pfdm-decode', daemon=True)
        self.decoding.start()
        try:
            super()._read()
        finally:
            self.packets.close()
            self.decoding.join(timeout=3)

    def _decode(self):
        try:
            while not self.closed:
                try:
                    packet = self.packets.get(timeout=.2)
                except queue.Empty:
                    continue
                if packet is None:
                    return
                self._decode_packet(packet)
        except Exception as exc:
            self.decoding_error = exc

    def _packet(self, payload, like):
        import av
        packet = av.Packet(payload)
        packet.pts = packet.dts = like.pts
        packet.time_base = like.time_base
        return packet

    def _give_up_on_card(self, reason):
        if self.graphics_failed is None:
            self.graphics_failed = ' '.join(str(reason).split()) or 'unknown'
            self.report['graphics_card_failed'] = self.graphics_failed

    def _decode_packet(self, packet):
        """Every packet is decoded in order: a picture depends on the ones before it."""
        before = time.perf_counter()
        try:
            if self.waiting_key_since is not None:
                packet = self._key_packet(packet)
                if packet is None:
                    return
            frames = self.real_decoder.decode(packet)
            self.bad_packets = 0
        except Exception as exc:
            if self.backend != 'cpu':
                self._next_decoder(exc)
                return self._decode_packet(packet)
            self.metrics['decode_errors'] += 1
            self.bad_packets += 1
            self.report['last_decode_error'] = str(exc)
            if self.bad_packets >= BAD_PACKETS:
                raise
            return
        self.timings['decoding_ms'].append(1000 * (time.perf_counter() - before))
        self.decoder_worked = self.decoder_worked or bool(frames)
        for frame in frames:
            stamp = frame.pts if frame.pts is not None else packet.pts
            if not self._keeps(frame, stamp / 1000000 + self.offset, stamp):
                continue
            with self.lock:
                self.metrics['decoded_frames'] += 1
                if len(self.pending) == self.pending.maxlen:
                    self.metrics['coalesced_frames'] += 1
                self.pending.append((stamp / 1000000 + self.offset, frame))
            self.frame_ready.set()

    def _next_decoder(self, reason):
        """The graphics card did not decode: another decoder starts, at a key picture.

        A card that never gave a picture may only not take this size: the next one is tried, and the card can still
        draw. One that stopped in the middle is in trouble: the processor does everything from here on."""
        self.report.setdefault('decoder_fallbacks', []).append(
            {'from': self.backend, 'reason': str(reason), 'at_packet': self.metrics['media_packets'], 'had_worked': self.decoder_worked})
        self.metrics['decoder_fallbacks'] += 1
        self.failed_decoders.append(self.backend)
        if self.decoder_worked:
            self._give_up_on_card(reason)
        self.real_decoder, about = open_decoder('cpu' if self.decoder_worked else self.decoder_asked, surface=self.on_card,
                                                threads=self.decoder_threads, without=self.failed_decoders)
        self.backend, self.decoder_worked = about['backend'], False
        self.report['decoder'] = about
        self.waiting_key_since = time.monotonic()

    def _key_packet(self, packet):
        """The packet with its settings when it is a key picture, else None; an error when none comes for too long."""
        payload = bytes(packet)
        kinds = set(nal_types(payload))
        if 5 not in kinds:
            self.metrics['skipped_until_key'] += 1
            if time.monotonic() - self.waiting_key_since > KEY_PICTURE_SECONDS:
                self.bad_packets = BAD_PACKETS   # the caller ends this stream, and the mirror opens again
                raise RuntimeError('No key picture came after the graphics card stopped decoding.')
            return None
        self.waiting_key_since = None
        return packet if 7 in kinds else self._packet(self.record_config + payload, packet)

    # The window

    def set_canvas(self, width, height, top, roll):
        """The window's size, what is kept free above the picture, and the straightening angle."""
        canvas = (int(width), int(height), int(top), float(roll or 0))
        if canvas[0] < 2 or canvas[1] < 2:
            return
        with self.lock:
            changed, self.canvas = canvas != self.canvas, canvas
            on_surface = self.surface is not None   # the surface draws its own last picture again
        if changed and not on_surface:
            self._make_again()

    def set_surface(self, surface):
        with self.lock:
            if surface is self.surface:
                return
            self.surface = surface
        self._make_again()

    def _make_again(self):
        """A still headset picture sends nothing new: the last one is made again for the window as it is now."""
        with self.lock:
            if self._source is None or self.pending or self.closed:
                return
            self.pending.append((self._source[1], AGAIN))
        self.frame_ready.set()

    def waiting(self):
        """True while a picture made for the window waits to be drawn by it."""
        return any(not item[2].presented for item in tuple(self.ready))

    # Making the picture

    def _encode_loop(self):
        try:
            while not self.closed:
                pending = self._next_pending()
                if pending is None:
                    self.frame_ready.wait(.2)
                    self.frame_ready.clear()
                    continue
                self._make(*pending)
        except Exception as exc:
            if not self.closed:
                self._give_up_on_card(exc)   # whatever went wrong here, today's code takes over (FollowingVideo)
            raise
        finally:
            self.fitted.close()

    def _on_this_pc(self, frame):
        """A frame the graphics card holds, copied to this PC's memory."""
        if frame.format.name not in ('cuda', 'd3d11'):
            return frame
        before = time.perf_counter()
        frame = frame.reformat(format='nv12')
        self.timings['download_ms'].append(1000 * (time.perf_counter() - before))
        return frame

    def _watch_for_black(self, frame):
        """The Raw mirror links itself again when it shows only black, so it looks at a picture a few times a second.
        Less often when the graphics card holds it: each look is a copy to this PC's memory."""
        pause = CARD_BLACK_CHECK_SECONDS if frame.format.name in ('cuda', 'd3d11') else BLACK_CHECK_SECONDS
        if self.engine == 'clean' and time.monotonic() - self._dark_checked >= pause:
            self._note_picture(black_level_picture(self._on_this_pc(frame)))

    def _keeps(self, frame, capture, pts):
        """A picture the graphics card holds is looked at in _make, by the thread that also draws: copied from here it
        waited for the card while the drawing waited for this copy, and the window hung (1.0.9, 1 January 2027)."""
        return frame.format.name in ('cuda', 'd3d11') or super()._keeps(frame, capture, pts)

    def _make(self, capture, frame):
        again = frame is AGAIN
        with self.lock:
            view, generation, canvas, surface = self.view, self.view_generation, self.canvas, self.surface
            source = self._source
        if again:
            if source is None:
                return
            capture, frame = source[1:]
            if isinstance(frame, GpuFrameSnapshot):
                frame = frame.to_frame()
            if frame is None:
                return
        else:
            if frame.format.name in ('cuda', 'd3d11') and not super()._keeps(frame, capture, None):
                return
            self._watch_for_black(frame)
        picture = kept = None
        if canvas is not None and surface is not None and surface.visible:
            picture, kept = self._draw_on_card(surface, frame, view, canvas)
        if picture is None:
            picture, kept = self._draw_with_processor(frame, view, canvas)
        with self.lock:
            # A picture made for the view before is not shown under the new one: clicks would land elsewhere.
            if generation != self.view_generation:
                return
            self.sequence += 1
            self._latest = (self.sequence, capture, picture)
            self.ready.append(self._latest)
            self._source = (self.sequence, capture, kept)
            self.source_view = view
            age = time.monotonic() - capture
            if picture.presented and not again:
                self.shown.append((time.monotonic(), 1000 * age))
        if again:
            self.metrics['made_again'] += 1
            return
        self.report['last_age_seconds'] = age
        self.timings['publish_age_ms'].append(1000 * age)
        self.report.setdefault('first_published_capture', capture)
        self.report['last_published_capture'] = capture

    def _draw_on_card(self, surface, frame, view, canvas):
        """(picture, what a screenshot keeps), or (None, None) when the processor has to draw it."""
        rotate = self.engine != 'clean'
        if frame.format.name == 'cuda':
            frame = self._on_this_pc(frame)
        before = time.perf_counter()
        try:
            layout = surface.present(frame, {'top': canvas[2]}, pair=self.capture_pair, view=view, rotate=rotate, roll=canvas[3])
            if layout is None:
                return None, None
            kept = surface.capture_source_snapshot() if frame.format.name == 'd3d11' else frame
        except Exception as exc:
            with self.lock:
                if self.surface is surface:
                    self.surface = None
            surface.failed = True
            surface.set_visible(False)
            self._give_up_on_card(exc)
            return None, None
        self.timings['present_ms'].append(1000 * (time.perf_counter() - before))
        self.metrics['card_pictures'] += 1
        return WindowPicture(layout, view, canvas[3], presented=True), kept

    def _draw_with_processor(self, frame, view, canvas):
        """(picture, what a screenshot keeps)."""
        if canvas is None:
            # The window has not said its size yet; it gets this picture when it does.
            return WindowPicture({'view_size': (0, 0), 'top': 0}, view, 0.0), frame
        size, top, roll = canvas[:2], canvas[2], canvas[3]
        frame = self._on_this_pc(frame)
        before = time.perf_counter()
        picture = self.fitted.fit(frame, pair=self.capture_pair, view=view, rotate=self.engine != 'clean',
                                  canvas_size=size, top=top, roll=roll)
        if picture is None:
            picture = self._fit_whole_view(frame.to_image(), view, size, top, roll)
        self.timings['rgb_ms'].append(1000 * (time.perf_counter() - before))
        return picture, frame

    def _fit_whole_view(self, original, view, size, top, roll):
        """Today's way, for a frame the fitted one cannot handle."""
        from PIL import Image
        whole = self._compose(original, view)
        layout = canvas_layout(whole.size, size, view=view, top=top)
        if view == '2d':
            image = straighten(whole.resize(layout['fitted_size'], Image.Resampling.BILINEAR), [(0, 0, *layout['fitted_size'])], roll)
            return WindowPicture(layout, view, roll, image=image)
        fitted, rects = fit_half_sbs(whole, layout['fitted_size'])
        eyes = {name: straighten(fitted.crop((x, y, x + w, y + h)), [(0, 0, w, h)], roll, 2.0) for name, (x, y, w, h) in rects.items()}
        return WindowPicture(layout, view, roll, eyes=eyes)

    # Screenshot, report, end

    def save_snapshot(self, stem):
        """The same files as today: the decoded source, and the whole view as a JPEG made now."""
        with self.lock:
            source, view = self._source, self.source_view
        if source is None:
            raise RuntimeError('No video frame has arrived.')
        sequence, capture, kept = source
        original = None if kept is None else kept.to_image()
        if original is None:
            raise RuntimeError('The picture is no longer on the graphics card. Try the screenshot again.')
        jpeg = io.BytesIO()
        self._compose(original, view).save(jpeg, format='JPEG', quality=80)
        shot = SnapshotSource(self, (sequence, capture, original), (sequence, capture, jpeg.getvalue()), view)
        return DirectVideo.save_snapshot(shot, stem)

    def performance(self):
        result = super().performance()
        timings = result['timings_last_2048_samples']
        if 'decode_ms' in timings:   # today's reader timed only the hand-over to the queue
            timings['hand_over_ms'] = timings.pop('decode_ms')
        if 'decoding_ms' in timings:
            timings['decode_ms'] = timings.pop('decoding_ms')
        result.update(decoder=self.backend, packets_waiting_at_most=self.packets.max_depth,
                      scope='Newer picture code: receive, decode (own thread), then drawn by the graphics card (present) or '
                            'made at the window size (RGB). No JPEG. Receive age combines device capture/encoding, '
                            'transport and clock-anchor uncertainty.')
        return result

    def stop(self):
        first = not self.closed
        clean = super().stop()
        if not first:
            return clean
        self.packets.close()
        with self.lock:
            self.surface = None
        running = [name for name, thread in (('reader', self.thread), ('decoder', self.decoding), ('picture', self.encoder))
                   if thread is not None and thread.is_alive()]
        if running:
            self.clean = False
            self.report.update(remote_stop_confirmed=False, threads_still_running=running)
            self.report.setdefault('cleanup_errors', []).append('Video threads still running after stop: ' + ', '.join(running))
            (self.session.output / (self.report_name + self.token + '.json')).write_text(json.dumps(self.report, indent=2), encoding='utf-8')
        return self.clean


class SnapshotSource:
    """The stream as DirectVideo.save_snapshot reads it, with this one picture and its JPEG."""

    def __init__(self, stream, source, latest, view):
        self.stream, self._source, self._latest, self.source_view = stream, source, latest, view
        self.lock = threading.Lock()

    def __getattr__(self, name):
        return getattr(self.stream, name)


class FastDirectVideo(FastVideo, DirectVideo):
    pass


class FastCleanVideo(FastVideo, CleanVideo):
    pass


def fast_stream(plain):
    """The stream today's code decided to open, with the newer reading and drawing."""
    if plain.engine == 'clean':
        fast = FastCleanVideo(plain.session, view=plain.view, max_size=plain.max_size, app_texture=plain.app_texture,
                              least_divider=plain.least_divider)
        fast.steady = plain.steady
        return fast
    return FastDirectVideo(plain.session, display_id=plain.display_id, max_size=plain.max_size,
                           capture_pair=plain.capture_pair, view=plain.view)


class FollowingVideo(following_video.FollowingVideo):
    """Same name as today's on purpose: the session finds its main picture by the name of its class."""

    def __init__(self, session, **options):
        super().__init__(session, **options)
        self.canvas = self.surface = self.surface_holder = None
        self.back_to_processor = False
        self.replacing = False   # the newer code stopped with an error: today's stream is opening in its place

    def _new_stream(self):
        # Today's code decides what to open, with every rule it has; nothing has started yet at this point.
        plain = super()._new_stream()
        if self.back_to_processor:
            return plain
        stream = fast_stream(plain)
        if self.canvas is not None:
            stream.set_canvas(*self.canvas)
        return stream

    def _open(self):
        inner = self.inner
        if isinstance(inner, FastVideo) and inner.graphics_failed is not None:
            self.back_to_processor = True
        super()._open()
        self._attach()
        if self.replacing:
            self.replacing = False
            self._say(BACK_TO_PROCESSOR)

    def _attach(self):
        """The window's size and surface go to the stream that is the picture now, and leave the one before."""
        with self.lock:
            inner, before = self.inner, self.surface_holder
            fast = isinstance(inner, FastVideo)
            surface = self.surface if fast and inner.graphics_failed is None and not self.back_to_processor else None
            if before is not None and before is not inner:
                before.set_surface(None)
            self.surface_holder = inner if surface is not None else None
            if fast:
                if self.canvas is not None:
                    inner.set_canvas(*self.canvas)
                inner.set_surface(surface)

    def set_window(self, canvas, surface):
        """Called by the window on each turn: (width, height, top, roll) and the surface to draw on, or None."""
        if canvas == self.canvas and surface is self.surface:
            return
        with self.lock:
            self.canvas, self.surface = canvas, surface
            self._attach()

    def graphics_card_failed(self):
        """Said once; from here on every new stream of this session is today's own."""
        with self.lock:
            if self.back_to_processor:
                return
            self.back_to_processor = True
            self._say(BACK_TO_PROCESSOR)

    def latest(self):
        with self.lock:
            inner = self.inner
            if (isinstance(inner, FastVideo) and inner.error and inner.graphics_failed is not None
                    and not self.back_to_processor and not self.closed):
                # The stream ended because of the newer code. Raw opens again by itself after any error; Standard is
                # opened again here, once.
                self.back_to_processor = self.replacing = True
                self.reopen_requested = inner.engine != 'clean'
        return super().latest()

    def _pull(self):
        super()._pull()
        if getattr(self.inner, 'graphics_failed', None) is not None:
            self.graphics_card_failed()

    def waiting(self):
        inner = self.inner
        return isinstance(inner, FastVideo) and inner.waiting()

    def card_numbers(self):
        """Pictures a second the graphics card drew and their median age, over the last 600; {} when it drew none."""
        shown = tuple(getattr(self.inner, 'shown', ()))
        if len(shown) < 2:
            return {}
        ages = sorted(age for _, age in shown)
        return {'card_fps': round((len(shown) - 1) / max(.001, shown[-1][0] - shown[0][0]), 1),
                'card_age_ms': round(ages[len(ages) // 2], 1), 'card_pictures': len(shown)}


class Turn:
    """The video as the window's tick uses it on one turn: latest() gives a picture made for the window. Making this
    asks nothing of the video, which may be stopping."""

    def __init__(self, window, state, video, window_video, top):
        self.asked = window, state, video, window_video, top

    def latest(self):
        window, *asked = self.asked
        return window.next_picture(*asked)

    def __getattr__(self, name):
        return getattr(self.asked[2], name)


class PictureWindow:
    """The control window's side: the surface in its canvas, and drawing a picture made for it."""

    def __init__(self, window, canvas, video_options=None, *, make_surface=None):
        self.canvas = canvas
        self.make_surface = make_surface
        self.wanted = choice(video_options)[0]
        self.surface = None
        self.in_use = False      # the surface is the one showing the picture now
        self.failed = False
        self.user = None
        self.drawn_for = None    # what the surface was last drawn for: size, place, view, angle, monitor
        self.waiting = False
        self.video = None
        self.place = None        # (width, height, top, angle) on this turn
        self.photos = self.items = None
        self.details = {}
        self.details_at = 0.0
        canvas.bind('<Destroy>', lambda event: self.close(), add='+')
        window.bind('<Map>', lambda event: setattr(self, 'drawn_for', None), add='+')

    # Tk asks a picture for its size before it reuses it: never reuse this one for today's painting.
    def width(self):
        return -1

    height = width

    def turn(self, state, video, window_video, top):
        return Turn(self, state, video, window_video, top)

    def next_picture(self, state, video, window_video, top):
        """The picture to draw on this turn, or None. Called by the window's thread, which never waits here."""
        self.waiting, self.video = False, video
        if window_video or not isinstance(video, FollowingVideo):
            self._use_surface(video if not window_video else state.get('video'), None)
            return (window_video or video).latest()
        view = state['video_view']
        size = self.canvas.winfo_width(), self.canvas.winfo_height()
        if min(size) < 2:
            return None
        self.place = place = (*size, 0 if view == 'half_sbs' else top, float(state.get('straighten') or 0))
        # While an app opens, the Raw mirror's window says so with a text on the canvas, which the surface would cover.
        opening = getattr(state.get('session'), 'app_opening', None) and getattr(video, 'engine', None) == 'clean'
        self._use_surface(video, None if opening else place, place)
        frame = video.latest()
        self.waiting = video.waiting()
        if frame is None or not isinstance(frame[2], WindowPicture):
            return frame
        picture = frame[2]
        if picture.presented:
            if not self.in_use:
                return None   # drawn on the surface just before it was put away; the next one is made for the canvas
            self._draw_surface_again(place, view)
            return frame
        # Made for the window as it was: the same picture is already being made for it as it is.
        return frame if picture.fits(size, place[2], view, place[3]) else None

    def _use_surface(self, video, drawing, place=None):
        """Show the surface and give it to the video, or put it away (drawing is None)."""
        if not self.failed and (self.surface is not None and self.surface.failed or getattr(video, 'back_to_processor', False)):
            self._give_up(video)
        use = drawing is not None and self.wanted and not self.failed
        if use and self.surface is None:
            try:
                from gpu_surface import D3D11VideoSurface
                self.surface = (self.make_surface or D3D11VideoSurface)(self.canvas.winfo_id(), *place[:2])
            except Exception:
                self._give_up(video)
                use = False
        if self.surface is not None:
            if use:
                self.surface.set_bounds(*place[:2])
            self.surface.set_visible(use)
        self.in_use = use
        if isinstance(video, FollowingVideo):
            video.set_window(place or video.canvas, self.surface if use else None)

    def _give_up(self, video):
        """For good in this window: the surface goes away and the processor draws from the next picture on."""
        self.failed = True
        self.details = {}
        surface, self.surface = self.surface, None
        if isinstance(video, FollowingVideo):
            video.set_window(video.canvas, None)
            video.graphics_card_failed()
        if surface is not None:
            surface.close()

    def _draw_surface_again(self, place, view):
        """A new size, angle or monitor, a restored window, or a label that went away: draw the last picture again."""
        wanted = (*place, view, self._monitor())
        asked = self.surface.take_paint_request()
        if wanted == self.drawn_for and not asked:
            return
        try:
            done = self.surface.redraw_last(*place[:2], top=place[2], roll=place[3], view=view)
        except Exception:
            return   # the surface is marked as failed: the next turn puts it away
        self.drawn_for = None if done is BUSY else wanted

    def _monitor(self):
        """The monitor the window is on, or None when Windows does not say."""
        try:
            if self.user is None:
                import ctypes
                from ctypes import wintypes
                self.user = ctypes.WinDLL('user32')
                self.user.MonitorFromWindow.restype = wintypes.HANDLE
                self.user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            return self.user.MonitorFromWindow(self.canvas.winfo_id(), 2)
        except Exception:
            return None

    def draw(self, state, picture, show_opening):
        """Put the picture on the canvas and say in `state` where it is, as today's painting does."""
        canvas, layout, first = self.canvas, picture.layout, state.get('photo') is not self
        if picture.presented:
            layout = canvas_layout(picture.size, self.place[:2], view=state['video_view'], top=self.place[2])
            if first or self.items:
                canvas.delete('all')
            self.photos = self.items = state['photo_item'] = None
        else:
            self._draw_on_canvas(state, picture, first)
            show_opening(picture.sample(), None)
        state['photo'] = self
        state['image_rect'], state['eye_rects'] = layout['image_rect'], layout['eye_rects']
        return True

    def _draw_on_canvas(self, state, picture, first):
        from PIL import ImageTk
        if picture.eyes:
            images = [picture.eyes['left'], picture.eyes['right']]
            rects = [picture.layout['eye_rects']['left'], picture.layout['eye_rects']['right']]
        else:
            images, rects = [picture.image], [picture.layout['image_rect']]
        sizes = [image.size for image in images]
        if first or not self.photos or [(photo.width(), photo.height()) for photo in self.photos] != sizes:
            self.canvas.delete('all')
            self.photos = [ImageTk.PhotoImage(image) for image in images]
            self.items = [self.canvas.create_image(x, y, image=photo, anchor='nw') for photo, (x, y, _, _) in zip(self.photos, rects)]
        else:
            for photo, image, item, (x, y, _, _) in zip(self.photos, images, self.items, rects):
                photo.paste(image)
                self.canvas.coords(item, x, y)
        state['photo_item'] = self.items[0]   # today's painting clears the canvas when it takes over

    def report(self):
        """What drew the picture, for the session's report; the numbers are refreshed once a second."""
        now = time.monotonic()
        if self.in_use and now - self.details_at >= 1:
            self.details_at, self.details = now, self.video.card_numbers()
        return {'renderer': 'd3d11' if self.in_use else 'tk-fitted', **self.details}

    def delay(self):
        """Milliseconds to the window's next turn: at once only while a picture waits to be drawn."""
        waiting, self.waiting = self.waiting, False
        return 1 if waiting else 5

    def close(self):
        """The canvas is going: the surface first, and Tk's pictures here, in the window's own thread."""
        surface, self.surface = self.surface, None
        self.photos = self.items = None
        self.wanted = self.in_use = False
        if surface is not None:
            surface.close()
