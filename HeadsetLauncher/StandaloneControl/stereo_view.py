"""Presentation of one decoded eye or a real eye pair; no capture or input."""
import math

VIEWS = ('2d', 'half_sbs')


def checked_view(value):
    if value not in VIEWS:
        raise ValueError('Unknown video presentation.')
    return value


# The encoder's side for the sizes up to Detail and Sharp. Ultra and Native lift it:
# the headset's encoder takes up to 8192 a side, at a cost to its own frame rate.
SIDE_LIMIT = 4096
HEAVY_SIDE_LIMIT = 8192


# The capture sizes of section 1; 0 is Native. The window passes "native".
SECTION_SIZES = (720, 1080, 1440, 1920, 2560, 0)


def section_size(text):
    return 0 if str(text).strip().lower() == 'native' else int(text)


def heavy_size(eye_max_size):
    """True for Ultra (2560) and Native (0: the whole screen, nothing scaled)."""
    return eye_max_size == 0 or eye_max_size >= 2560


def side_limit(eye_max_size):
    return HEAVY_SIDE_LIMIT if heavy_size(eye_max_size) else SIDE_LIMIT


def pair_max_size(dimensions, eye_max_size):
    """Keep the requested eye height when the encoder captures the whole pair; 0 (Native) scales nothing."""
    if eye_max_size == 0:
        return 0
    width, height = dimensions
    return min(side_limit(eye_max_size), int(math.ceil(eye_max_size * width / height / 8)) * 8)


def compose_view(original, *, pair=False, view='2d'):
    from PIL import Image
    checked_view(view)
    if view == 'half_sbs' and not pair:
        raise ValueError('Half SBS needs both source eyes.')
    width, height = original.size
    eye_width = width // 2 if pair else width
    left = original.crop((0, 0, eye_width, height)) if pair else original
    left = left.transpose(Image.Transpose.ROTATE_90)
    if view == '2d':
        return left
    right = original.crop((eye_width, 0, width, height)).transpose(Image.Transpose.ROTATE_90)
    # Half SBS keeps the mono picture's outer aspect. Each eye is squeezed
    # horizontally by two; the 3D display expands each half again.
    split = left.width // 2
    result = Image.new('RGB', left.size)
    result.paste(left.resize((split, left.height), Image.Resampling.BILINEAR), (0, 0))
    result.paste(right.resize((left.width - split, left.height), Image.Resampling.BILINEAR), (split, 0))
    return result


def eye_point(u, v, *, view='2d', image_width=None):
    """Undo the displayed Half SBS squeeze, returning eye and eye-local UV.

    This is a pixel transform, not a calibration of right-eye optical disparity.
    Both eyes use the existing normalized cursor/aim contract at the caller.
    """
    checked_view(view)
    if not 0 <= u < 1 or not 0 <= v < 1:
        return None
    if view == '2d':
        return 'left', u, v
    split = (image_width // 2) / image_width if image_width else .5
    return ('left', u / split, v) if u < split else ('right', (u - split) / (1 - split), v)


def eye_geometry(image, available):
    """Letterbox each compressed eye within its own half of the canvas.

    Fitting the compact pair as one ordinary picture would shift the eyes
    towards the centre whenever the window and image aspects differ.
    """
    from control_layout import fit_image
    width, height = (max(2, int(available[0])), max(1, int(available[1])))
    source_split = image.width // 2
    canvas_split = width // 2
    rectangles = {}
    for eye, source_box, start, space in (
            ('left', (0, 0, source_split, image.height), 0, canvas_split),
            ('right', (source_split, 0, image.width, image.height), canvas_split, width - canvas_split)):
        fitted = fit_image((source_box[2]-source_box[0], image.height), (space, height))
        x, y = start + (space - fitted[0]) // 2, (height - fitted[1]) // 2
        rectangles[eye] = (x, y, *fitted)
    return (width, height), rectangles


def fit_half_sbs(image, available):
    from PIL import Image
    size, rectangles = eye_geometry(image, available)
    canvas = Image.new('RGB', size)
    split = image.width // 2
    for eye, start, end in (('left', 0, split), ('right', split, image.width)):
        x, y, w, h = rectangles[eye]
        source = image.crop((start, 0, end, image.height))
        canvas.paste(source.resize((w, h), Image.Resampling.BILINEAR), (x, y))
    return canvas, rectangles


def point_cursor(canvas, name):
    """Set the canvas's mouse pointer only when it changes. Any configure makes Tk repaint the whole canvas, and Tk does not
    know the picture VideoSurface draws under it: with the picture enlarged, moving the mouse over it left
    the picture blank about half of the time."""
    if str(canvas.cget('cursor')) != name:
        canvas.configure(cursor=name)


class VideoSurface:
    """Stretch only the video with GDI. Keep Tk controls and mouse coordinates native."""
    def __init__(self, canvas):
        import ctypes as C
        self.canvas = canvas
        self.user = C.WinDLL("user32")
        self.gdi = C.WinDLL("gdi32")
        self.user.GetDC.restype = C.c_void_p
        self.frame = None
        canvas.bind('<Expose>', self.exposed, add='+')

    def exposed(self, event):
        if self.frame:
            self.canvas.after_idle(self.redraw)

    def redraw(self):
        if self.frame:
            frame, self.frame = self.frame, None
            self.paint(*frame)

    def paint(self, image, target, stereo, roll):
        import ctypes as C
        import struct
        width, height = image.size
        split = width // 2
        sources = [(0, 0, split, height), (split, 0, width-split, height)] if stereo else [(0, 0, width, height)]
        if roll:
            image = straighten(image, sources, roll, 2.0 if stereo else 1.0)
        if image.mode != 'RGB':
            image = image.convert('RGB')
        data = image.tobytes('raw', 'BGRX')
        info = struct.pack('<IiiHH6I', 40, width, -height, 1, 32, 0, len(data), 0, 0, 0, 0)
        hwnd = C.c_void_p(self.canvas.winfo_id())
        dc = C.c_void_p(self.user.GetDC(hwnd))
        if not dc:
            return False
        try:
            # Clear letterboxing on a resize, mode switch or first native frame.
            if not self.frame or self.frame[1] != target:
                self.gdi.PatBlt(dc, 0, 0, self.canvas.winfo_width(), self.canvas.winfo_height(), 0x42)
            # HALFTONE is useful for reduction but too slow for 4K enlargement.
            self.gdi.SetStretchBltMode(dc, 4 if target[0][3] < height else 3)
            self.gdi.SetBrushOrgEx(dc, 0, 0, None)
            for dest, src in zip(target, sources):
                if self.gdi.StretchDIBits(dc, *dest, *src, data, info, 0, 0xcc0020) <= 0:
                    return False
        finally:
            self.user.ReleaseDC(hwnd, dc)
        self.frame = image, target, stereo, 0
        return True


def canvas_point(x, y, image_rect, *, view='2d', image_width=None, eye_rects=None):
    if view == 'half_sbs' and eye_rects is not None:
        for eye, (left, top, width, height) in eye_rects.items():
            u, v = (x - left) / width, (y - top) / height
            if 0 <= u < 1 and 0 <= v < 1:
                return eye, u, v
        return None
    left, top, width, height = image_rect
    return eye_point((x - left) / width, (y - top) / height, view=view, image_width=image_width)


def canvas_image_point(x, y, source_size, image_rect, *, view='2d', eye_rects=None):
    """The inverse pixel mapping used by the existing session-local channel."""
    width, height = source_size
    if not 0 <= x < width or not 0 <= y < height:
        raise ValueError('Point is outside the current image.')
    if view == 'half_sbs' and eye_rects is not None:
        eye, u, v = eye_point(x / width, y / height, view=view, image_width=width)
        left, top, w, h = eye_rects[eye]
        return left + u * w, top + v * h
    left, top, w, h = image_rect
    return left + x * w / width, top + y * h / height


# A headset resting at an angle sends the whole picture turned by that angle (about 15 degrees was seen).
# The window can show it level. The picture is turned inside each eye's rectangle, and every point taken from the
# window is turned back before it is used, so a click lands on what the person sees.
def roll_degrees(dump):
    """Head roll in degrees from the first layer pose of the headset runtime's dump; None when it is not there."""
    import re
    match = re.search(r'pose:\[([^\]]*)\]', dump or '')
    try:
        x, y, z, w = (float(value) for value in match.group(1).split(','))
    except (AttributeError, ValueError):
        return None
    if not (x * x + y * y + z * z + w * w):
        return None
    # OpenXR / YVR poses are Y-up (intrinsic Y-X-Z: yaw around Y, pitch around X, roll around Z).
    # Roll is atan2(R[1,0], R[1,1]) so yawing near +-90 deg never corrupts the roll angle.
    return math.degrees(math.atan2(2 * (w * z + x * y), w * w + y * y - x * x - z * z))


OFF_PICTURE = (-1.0, -1.0)   # a window point that is on no picture: the callers ignore it


def straighten(image, rects, degrees, stretch=1.0):
    """The picture turned counter-clockwise by `degrees` inside each (left, top, width, height) rectangle.

    `stretch` is how much wider the eye really is than it is drawn: 2 for Half SBS, whose eyes are squeezed to half
    their width. The turn is made on the unsqueezed eye; turning the squeezed one would not level it.
    """
    if not degrees:
        return image
    from PIL import Image
    out = image.copy()
    for left, top, width, height in rects:
        box = (int(left), int(top), int(left) + int(width), int(top) + int(height))
        eye = image.crop(box)
        if stretch != 1:
            wide = eye.resize((max(1, round(eye.width * stretch)), eye.height), Image.Resampling.BILINEAR)
            eye = wide.rotate(degrees, resample=Image.Resampling.BILINEAR).resize(eye.size, Image.Resampling.BILINEAR)
        else:
            eye = eye.rotate(degrees, resample=Image.Resampling.BILINEAR)
        out.paste(eye, box[:2])
    return out


def unstraightened_point(x, y, rects, degrees, stretch=1.0):
    """A point on the straightened picture -> the same point on the picture as the headset sent it.

    A point whose origin falls outside its own rectangle (the corners the turn leaves black) is on no picture: without
    this, a click in a black corner of the right eye could come back inside the left eye and be sent as a click.
    """
    if not degrees:
        return x, y
    for left, top, width, height in rects:
        if left <= x < left + width and top <= y < top + height:
            centre_x, centre_y = left + width / 2, top + height / 2
            angle = math.radians(degrees)
            dx, dy = (x - centre_x) * stretch, y - centre_y
            source_x = centre_x + (dx * math.cos(angle) - dy * math.sin(angle)) / stretch
            source_y = centre_y + dx * math.sin(angle) + dy * math.cos(angle)
            if left <= source_x < left + width and top <= source_y < top + height:
                return source_x, source_y
            return OFF_PICTURE
    return x, y


def straightened_point(x, y, rects, degrees, stretch=1.0):
    """A point on the picture as the headset sent it -> where the straightened picture shows it."""
    return unstraightened_point(x, y, rects, -degrees, stretch)


def view_transform(*, pair, view):
    checked_view(view)
    return {'presentation': view, 'source_eyes': 'left and right' if pair else 'left',
            'rotation': '90 CCW per eye' if pair else '90 CCW',
            'eye_order': ['left', 'right'] if view == 'half_sbs' else ['left'],
            'horizontal_scale_per_eye': .5 if view == 'half_sbs' else 1,
            'method': 'split source pair, rotate each eye, compose Half SBS' if view == 'half_sbs'
                      else 'crop left eye, rotate' if pair else 'rotate'}
