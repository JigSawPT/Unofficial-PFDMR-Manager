"""Control-window presentation and local fold preferences; no session or input API."""
from dataclasses import dataclass, field
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path

PANEL_WIDTH = 279
STRIP_WIDTH = 36
GAP = 8
IMAGE_WIDTH = 690
CLIENT_HEIGHT = 632
BUTTON_HEIGHT = 29
GROUPS = ('session', 'mode', 'gamepad', 'tools', 'left_controller', 'right_controller', 'capture', 'performance')
PREFERENCES = Path(__file__).resolve().parent.parent / 'state' / 'control-layout.json'
BUTTON = 'Control.TButton'
PRIMARY = 'Control.Primary.TButton'
SMALL_BUTTON = 'Control.Small.TButton'
COMBO = 'Control.TCombobox'


@dataclass
class FoldState:
    panels: dict = field(default_factory=lambda: {'left': False, 'right': False})
    groups: dict = field(default_factory=lambda: {key: key == 'performance' for key in GROUPS})

    @classmethod
    def decode(cls, value):
        state = cls()
        if not isinstance(value, dict) or value.get('schema') != 1:
            return state
        for name in ('panels', 'groups'):
            incoming = value.get(name)
            if isinstance(incoming, dict):
                getattr(state, name).update({key: incoming[key] for key in getattr(state, name)
                                             if type(incoming.get(key)) is bool})
        return state

    def encode(self):
        return dict(schema=1, panels=dict(self.panels), groups=dict(self.groups))

    panel_width: int = PANEL_WIDTH

    @property
    def strip_width(self):
        # The two chevrons and the rotated caption use the enlarged Tk fonts.
        return max(STRIP_WIDTH, round(24 * self.panel_width / PANEL_WIDTH))

    def width(self, side):
        return self.strip_width if self.panels[side] else self.panel_width

    def chrome_width(self):
        return self.width('left') + self.width('right') + 2 * GAP


class FoldPreferences:
    def __init__(self, path=PREFERENCES):
        self.path = Path(path)

    def load(self):
        try:
            return FoldState.decode(json.loads(self.path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            return FoldState()

    def save(self, state):
        temporary = self.path.with_name(self.path.name + '.next')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(state.encode(), indent=2) + '\n', encoding='utf-8')
            temporary.replace(self.path)
        except OSError:
            # Presentation remains usable if preferences cannot be saved.
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def fit_image(source, available):
    """Largest proportional integer image, including enlargement, inside the canvas."""
    width, height = source
    if width <= 0 or height <= 0:
        raise ValueError('Image dimensions must be positive.')
    limit_w, limit_h = (max(1, int(value)) for value in available)
    scale = min(limit_w / width, limit_h / height)
    return max(1, min(limit_w, int(width * scale))), max(1, min(limit_h, int(height * scale)))


def initial_size(state, screen):
    # The Shift work area is 1280 x 672, including the window frame.
    # Leave room for ordinary window borders, caption and the taskbar.
    return min(IMAGE_WIDTH + state.chrome_width(), max(240, screen[0] - 16)), min(CLIENT_HEIGHT, max(240, screen[1] - 88))


def folded_width(client_width, old_chrome, new_chrome, screen_width):
    """Keep the image's width when folding a normal window; fit on this screen."""
    return min(max(160 + new_chrome, client_width + new_chrome - old_chrome), max(240, screen_width - 16))


def clamped_position(rect, work_area):
    """Move the complete outer rectangle only; never resize its image or controls."""
    left, top, right, bottom = rect
    work_left, work_top, work_right, work_bottom = work_area
    return (min(max(left, work_left), max(work_left, work_right - (right - left))),
            min(max(top, work_top), max(work_top, work_bottom - (bottom - top))))


@contextmanager
def physical_window_api(window):
    # Tk may be DPI-unaware. Keep the Win32 read and move in one physical-pixel
    # context; restore the thread before returning to any Tk event processing.
    import ctypes as C
    from ctypes import wintypes as W
    child = window.winfo_id()
    user = C.WinDLL('user32', use_last_error=True)
    user.SetThreadDpiAwarenessContext.argtypes = [W.HANDLE]
    user.SetThreadDpiAwarenessContext.restype = W.HANDLE
    user.GetAncestor.argtypes = [W.HWND, W.UINT]
    user.GetAncestor.restype = W.HWND
    previous = user.SetThreadDpiAwarenessContext(W.HANDLE(-4))
    if not previous:
        raise C.WinError(C.get_last_error())
    try:
        yield user, user.GetAncestor(child, 2)  # GA_ROOT includes frame and caption.
    finally:
        user.SetThreadDpiAwarenessContext(previous)


def monitor_work_area(window, *, full=False):
    """Select this monitor before folding, so expansion cannot select its neighbour."""
    try:
        import ctypes as C
        from ctypes import wintypes as W
        class MonitorInfo(C.Structure):
            _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT),
                        ('rcWork', W.RECT), ('dwFlags', W.DWORD)]
        with physical_window_api(window) as (user, handle):
            user.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
            user.MonitorFromWindow.restype = W.HANDLE
            user.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(MonitorInfo)]
            user.GetMonitorInfoW.restype = W.BOOL
            info = MonitorInfo(cbSize=C.sizeof(MonitorInfo))
            if user.GetMonitorInfoW(user.MonitorFromWindow(handle, 2), C.byref(info)):
                rect = info.rcMonitor if full else info.rcWork
                return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        pass  # A presentation-only failure must not interrupt the running session.
    return None


def place_physical(window, bounds):
    x, y, right, bottom = bounds
    with physical_window_api(window) as (user, handle):
        user.SetWindowPos(handle, None, x, y, right-x, bottom-y, 0x14)


def keep_window_in_work_area(window, work_area):
    if work_area is None or window.state() != 'normal':
        return
    try:
        import ctypes as C
        from ctypes import wintypes as W
        with physical_window_api(window) as (user, handle):
            user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
            user.GetWindowRect.restype = W.BOOL
            user.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int,
                                          C.c_int, C.c_int, W.UINT]
            user.SetWindowPos.restype = W.BOOL
            rect = W.RECT()
            if user.GetWindowRect(handle, C.byref(rect)):
                x, y = clamped_position((rect.left, rect.top, rect.right, rect.bottom), work_area)
                if (x, y) != (rect.left, rect.top):
                    user.SetWindowPos(handle, None, x, y, 0, 0, 0x15)
                    # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE: position only.
    except (AttributeError, OSError):
        pass


MANAGER_TITLE = 'Unofficial PFDMR Manager'


def centred_position(size, work_area):
    """Top-left corner that centres a window of this size in the work area, kept inside it."""
    width, height = size
    left, top, right, bottom = work_area
    x, y = left + (right - left - width) // 2, top + (bottom - top - height) // 2
    return clamped_position((x, y, x + width, y + height), work_area)


def position_clear_of_status(rect, work, status):
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    sx, sy, ex, ey = status
    candidates = [(left, top), (left, sy - height), (ex, top), (left, ey), (sx - width, top)]

    def score(position):
        x, y = position
        overlap = max(0, min(x + width, ex) - max(x, sx)) * max(0, min(y + height, ey) - max(y, sy))
        return overlap, (x - left) ** 2 + (y - top) ** 2

    return min((clamped_position((x, y, x + width, y + height), work) for x, y in candidates), key=score)


def logical_work(window, owner=None, *, client=False):
    """Use Tk's logical coordinates here, not the physical pixels used for placement."""
    try:
        import ctypes as C
        from ctypes import wintypes as W
        class Info(C.Structure):
            _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]
        user = C.WinDLL('user32')
        user.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
        user.FindWindowW.restype = W.HWND
        user.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        user.MonitorFromWindow.restype = W.HANDLE
        user.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(Info)]
        info = Info(C.sizeof(Info))
        target = owner.winfo_id() if owner is not None else user.FindWindowW(None, MANAGER_TITLE)
        if target and user.GetMonitorInfoW(user.MonitorFromWindow(target, 2), C.byref(info)):
            if not client:
                return info.work.left, info.work.top, info.work.right, info.work.bottom
            # Caption, sizing borders and padded border, all at the caller's DPI.
            metric = user.GetSystemMetrics
            if owner is not None and getattr(owner, '_native_pixels', False):
                dpi = window_dpi(owner)
                metric = lambda code: user.GetSystemMetricsForDpi(code, dpi)
            dx, dy = metric(32) + metric(92), metric(33) + metric(92)
            return (max(1, info.work.right - info.work.left - 2*dx),
                    max(1, info.work.bottom - info.work.top - 2*dy - metric(4)))
    except (AttributeError, OSError):
        pass
    if not client:
        return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()
    return max(240, window.winfo_screenwidth()-16), max(240, window.winfo_screenheight()-88)


def client_limit(window, owner=None):
    return logical_work(window, owner, client=True)


class ScrollPage:
    """Let the controls keep their measured size when the window reaches the work area."""
    def __init__(self, window, tk, ttk):
        self.window = window
        host = ttk.Frame(window)
        host.pack(fill='both', expand=True)
        # Removing both bars must not collapse the grid to the canvas request (1x1).
        host.grid_propagate(False)
        host.columnconfigure(0, weight=1)
        host.rowconfigure(0, weight=1)
        self.view = tk.Canvas(host, width=1, height=1, highlightthickness=0, borderwidth=0)
        self.view.grid(row=0, column=0, sticky='nsew')
        self.body = ttk.Frame(self.view)
        self.item = self.view.create_window(0, 0, window=self.body, anchor='nw')
        self.x = ttk.Scrollbar(host, orient='horizontal', command=self.view.xview)
        self.y = ttk.Scrollbar(host, orient='vertical', command=self.view.yview)
        self.view.configure(xscrollcommand=self.x.set, yscrollcommand=self.y.set)
        from hover_help import HoverHelp, TEXT
        for widget in (self.view, self.x, self.y):
            widget._pfdm_hover_help = HoverHelp(widget, TEXT['pageScroll'])
        host.bind('<Configure>', self.layout)
        self.body.bind('<Configure>', self.layout)

    def layout(self, event=None):
        host = self.view.master
        w, h = host.winfo_width(), host.winfo_height()
        if min(w, h) <= 1:
            return
        need_w, need_h = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        if need_h > h:
            w -= self.y.winfo_reqwidth()
        if need_w > w:
            h -= self.x.winfo_reqheight()
            if need_h <= host.winfo_height() and need_h > h:
                w -= self.y.winfo_reqwidth()
            self.x.grid(row=1, column=0, sticky='ew')
        else:
            self.x.grid_remove()
        if need_h > h:
            self.y.grid(row=0, column=1, sticky='ns')
        else:
            self.y.grid_remove()
        width, height = max(need_w, w), max(need_h, h)
        self.view.itemconfigure(self.item, width=width, height=height)
        self.view.configure(scrollregion=(0, 0, width, height))

    def fit(self, preferred=(0, 0), owner=None, extra_width=0):
        self.window.update_idletasks()
        limit_w, limit_h = client_limit(self.window, owner)
        w, h = max(extra_width, self.body.winfo_reqwidth()), self.body.winfo_reqheight()
        if h > limit_h:
            w += self.y.winfo_reqwidth()
        if w > limit_w:
            h += self.x.winfo_reqheight()
        self.window.minsize(min(w, limit_w), min(h, limit_h))
        width, height = min(max(w, preferred[0]), limit_w), min(max(h, preferred[1]), limit_h)
        geometry = '%dx%d' % (width, height)
        if owner is not None:
            left, top, _, _ = logical_work(self.window, owner)
            geometry += '+%d+%d' % (left + (limit_w-width)//2, top + (limit_h-height)//2)
        # place_pad already requested the preferred size before mapping.
        if owner is not None or (width, height) != preferred:
            self.window.geometry(geometry)
        if owner is not None and getattr(owner, '_native_pixels', False):
            # Tk can size the withdrawn dialog with the primary monitor's borders.
            # Compensate only for measured width loss on the first mapping.
            def restore_width():
                actual = self.window.winfo_width()
                if 1 < actual < width:
                    self.window.geometry('%dx%d' % (width + (width - actual), height))

            def mapped(event):
                if event.widget is self.window:
                    self.window.unbind('<Map>', binding)
                    self.window.after_idle(restore_width)

            binding = self.window.bind('<Map>', mapped, add='+')


def open_on_manager_monitor(window):
    """Place the new window on the Manager's monitor and keep its session status visible."""
    try:
        if window.state() != 'normal':
            return None
        import ctypes as C
        from ctypes import wintypes as W
        class MonitorInfo(C.Structure):
            _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT),
                        ('rcWork', W.RECT), ('dwFlags', W.DWORD)]
        with physical_window_api(window) as (user, handle):
            user.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
            user.FindWindowW.restype = W.HWND
            user.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
            user.MonitorFromWindow.restype = W.HANDLE
            user.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(MonitorInfo)]
            user.GetMonitorInfoW.restype = W.BOOL
            user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
            user.GetWindowRect.restype = W.BOOL
            user.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
            user.SetWindowPos.restype = W.BOOL
            manager = user.FindWindowW(None, MANAGER_TITLE)
            if not manager:
                return None
            wanted = user.MonitorFromWindow(manager, 2)
            info = MonitorInfo(cbSize=C.sizeof(MonitorInfo))
            rect = W.RECT()
            if not user.GetMonitorInfoW(wanted, C.byref(info)) or not user.GetWindowRect(handle, C.byref(rect)):
                return None
            work = (info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom)
            width, height = rect.right - rect.left, rect.bottom - rect.top
            x, y = rect.left, rect.top
            if wanted != user.MonitorFromWindow(handle, 2):
                x, y = centred_position((width, height), work)
            status_handle = os.environ.get('PFDM_STATUS_WINDOW', '')
            status = W.RECT()
            user.IsChild.argtypes = [W.HWND, W.HWND]
            if status_handle.isdecimal() and user.IsChild(manager, int(status_handle)) and user.GetWindowRect(int(status_handle), C.byref(status)):
                x, y = position_clear_of_status((x, y, x + width, y + height), work,
                                                (status.left, status.top, status.right, status.bottom))
            if (x, y) == (rect.left, rect.top):
                return work
            user.SetWindowPos(handle, None, x, y, 0, 0, 0x15)
            return work
    except (AttributeError, OSError):
        return None  # A presentation-only failure must not interrupt the running session.


def place_after_map(window, *, enabled=lambda:True):
    """Place once after this toplevel's first map, never after a child's map."""
    def place():
        if enabled():keep_window_in_work_area(window,open_on_manager_monitor(window) or monitor_work_area(window))
    def mapped(event):
        if event.widget is not window:return
        window.unbind('<Map>',binding_id)
        window.after_idle(place)
    binding_id=window.bind('<Map>',mapped,add='+')


def place_control(widget, row, column=0, columnspan=1):
    """One row of at least 29 points; neighbours share its height. Only placement, never the command."""
    widget.master.rowconfigure(row, minsize=BUTTON_HEIGHT)
    widget.grid(row=row, column=column, columnspan=columnspan, sticky='nsew',
                padx=(0, 5) if column == 0 and columnspan == 1 else 0, pady=(0, 2))
    return widget


# The launcher's main-action button (Theme.cs, Kind.Primary): 8 px rounded corners,
# the accent gradient from AccentStart at the left to AccentEnd at the right, a light
# veil while the mouse is over it, a dark veil while pressed, a plain dark fill when off.
ACCENT_START = (246, 196, 112)
ACCENT_END = (236, 104, 98)
ACCENT_TEXT = '#20140e'
DISABLED_FILL = '#21242a'
DISABLED_TEXT = '#5e646e'
BUTTON_RADIUS = 8
FOCUS_RADIUS = 6
HOVER_VEIL = (255, 255, 255, 22)
PRESSED_VEIL = (0, 0, 0, 40)
FOCUS_VEIL = (255, 255, 255, 150)


def blend(colour, veil):
    """Paint a translucent veil (r, g, b, alpha 0..255) over an opaque colour."""
    red, green, blue, alpha = veil
    return tuple(int(round(base + (top - base) * alpha / 255)) for base, top in zip(colour, (red, green, blue)))


def hex_colour(colour):
    return '#%02x%02x%02x' % tuple(colour)


def rounded_span(x, width, height, radius=BUTTON_RADIUS):
    """Top and bottom of a rounded rectangle in pixel column x, or None outside it."""
    radius = max(0.0, min(float(radius), width / 2, height / 2))
    centre = x + 0.5
    if centre < radius:
        dx = radius - centre
    elif centre > width - radius:
        dx = centre - (width - radius)
    else:
        return 0, height
    if dx >= radius:
        return None
    inset = radius - math.sqrt(radius * radius - dx * dx)
    top, bottom = int(round(inset)), int(round(height - inset))
    return (top, bottom) if bottom > top else None


def gradient_colour(x, width, *, over=False, down=False):
    # Theme.Gradient widens its brush by one pixel on each side.
    t = min(1.0, max(0.0, (x + 1.5) / (width + 2)))
    colour = tuple(int(round(a + (b - a) * t)) for a, b in zip(ACCENT_START, ACCENT_END))
    if down:
        colour = blend(colour, PRESSED_VEIL)
    elif over:
        colour = blend(colour, HOVER_VEIL)
    return colour


def button_columns(width, height, *, enabled=True, over=False, down=False, radius=BUTTON_RADIUS):
    """One (x, top, bottom, colour) per pixel column of the rounded button face."""
    columns = []
    for x in range(max(0, int(width))):
        span = rounded_span(x, width, height, radius)
        if span is None:
            continue
        colour = gradient_colour(x, width, over=over, down=down) if enabled else None
        columns.append((x, span[0], span[1], hex_colour(colour) if colour else DISABLED_FILL))
    return columns


def rounded_outline(left, top, right, bottom, radius, steps=6):
    """Closed polyline of a rounded rectangle, for the keyboard focus ring."""
    radius = max(0.0, min(float(radius), (right - left) / 2, (bottom - top) / 2))
    points = []
    for cx, cy, start in ((right - radius, top + radius, -90), (right - radius, bottom - radius, 0),
                          (left + radius, bottom - radius, 90), (left + radius, top + radius, 180)):
        for step in range(steps + 1):
            angle = math.radians(start + 90 * step / steps)
            points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    points.extend(points[:2])
    return points


def gradient_button_class(tk):
    """A Canvas drawn like the launcher's main button; it behaves as a ttk.Button does."""
    class GradientButton(tk.Canvas):
        def __init__(self, master, *, text, command, background, font=('Segoe UI', 9, 'bold')):
            super().__init__(master, width=40, height=BUTTON_HEIGHT - 2, background=background,
                             highlightthickness=0, borderwidth=0, takefocus=1, cursor='hand2')
            self._text, self._command, self._font, self._state = text, command, font, 'normal'
            self._over = self._held = self._down = self._focused = False
            for event, handler in (('<Configure>', self.paint), ('<Enter>', self._enter), ('<Leave>', self._leave),
                                   ('<ButtonPress-1>', self._press), ('<ButtonRelease-1>', self._release),
                                   ('<KeyPress-space>', self._key), ('<FocusIn>', self._focus_in),
                                   ('<FocusOut>', self._focus_out)):
                # Additive, like ttk's class bindings: the window still sees the same events.
                self.bind(event, handler, add='+')

        def cget(self, key):
            if key in ('text', 'state', 'command'):
                return {'text': self._text, 'state': self._state, 'command': self._command}[key]
            return super().cget(key)

        def configure(self, cnf=None, **kw):
            if 'text' in kw:self._text = kw.pop('text')
            if 'command' in kw:self._command = kw.pop('command')
            if 'state' in kw:
                self._state = 'disabled' if str(kw.pop('state')) == 'disabled' else 'normal'
                if self._state == 'disabled':self._held = self._down = False
                super().configure(cursor='' if self._state == 'disabled' else 'hand2')
            result = super().configure(cnf, **kw) if cnf or kw else None
            self.paint()
            return result

        config = configure

        def invoke(self):
            if self._state == 'disabled' or self._command is None:
                return None
            return self._command()

        def _enter(self, event=None):
            self._over = True;self._down = self._held;self.paint()

        def _leave(self, event=None):
            self._over = False;self._down = False;self.paint()

        def _press(self, event=None):
            if self._state == 'disabled':return
            self._held = self._down = True;self.paint()

        def _release(self, event=None):
            invoke = self._held and self._down
            self._held = self._down = False;self.paint()
            if invoke:self.invoke()

        def _key(self, event=None):
            # As ttk::button::activate: show the press briefly, then invoke.
            if self._state == 'disabled':return
            self._down = True;self.paint()
            def finish():
                self._down = self._held;self.paint();self.invoke()
            self.after(100, finish)

        def _focus_in(self, event=None):
            self._focused = True;self.paint()

        def _focus_out(self, event=None):
            self._focused = False;self.paint()

        def paint(self, event=None):
            self.delete('all')
            width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
            enabled = self._state != 'disabled'
            for x, top, bottom, colour in button_columns(width, height, enabled=enabled,
                                                         over=self._over, down=self._down):
                self.create_rectangle(x, top, x + 1, bottom, fill=colour, width=0)
            if self._focused and enabled:
                middle = gradient_colour(width / 2, width, over=self._over, down=self._down)
                self.create_line(*rounded_outline(2.5, 2.5, width - 2.5, height - 2.5, FOCUS_RADIUS),
                                 fill=hex_colour(blend(middle, FOCUS_VEIL)), width=1)
            self.create_text(width / 2, height / 2, text=self._text, font=self._font,
                             fill=ACCENT_TEXT if enabled else DISABLED_TEXT)
    return GradientButton


def bind_fold_keys(widget, command):
    # The game's toplevel also observes keys. Local presentation activation must
    # end here, including its release and autorepeat, before either class or game.
    held = set()
    def activate(event):
        if event.keysym not in held:
            held.add(event.keysym)
            command()
        return 'break'
    def release(event):
        held.discard(event.keysym)
        return 'break'
    for key in ('space', 'Return'):
        widget.bind('<KeyPress-' + key + '>', activate)
        widget.bind('<KeyRelease-' + key + '>', release)


def configure_styles(style, theme):
    style.configure(BUTTON, font=('Segoe UI', 9, 'bold'), padding=(4, 2))
    style.configure(PRIMARY, font=('Segoe UI', 9, 'bold'), padding=(4, 2))
    style.configure(SMALL_BUTTON, font=('Segoe UI', 9, 'bold'), padding=(2, 2))
    style.configure(COMBO, font=('Segoe UI', 9), padding=(4, 1))
    style.configure('Control.Side.TFrame', background=theme.NAVY)
    style.configure('Control.Group.TFrame', background=theme.PANEL)
    style.configure('Control.Group.TLabel', background=theme.PANEL, foreground=theme.MUTED, font=('Segoe UI', 9))
    style.configure('Control.Group.TCheckbutton', background=theme.PANEL, font=('Segoe UI', 9))
    style.map('Control.Group.TCheckbutton', background=[('active', theme.PANEL)])
    style.configure('Control.Heading.TButton', background=theme.PANEL, foreground=theme.MUTED,
                    font=('Segoe UI', 9, 'bold'), padding=(6, 2), anchor='w')
    style.map('Control.Heading.TButton', background=[('active', theme.RAISED_HOVER)])
    style.configure('Control.Fold.TButton', font=('Segoe UI', 9), padding=(2, 1), foreground=theme.TEAL)


class FoldGroup:
    def __init__(self, layout, panel, key, text):
        self.layout, self.panel, self.key, self.text = layout, panel, key, text
        self.command = None
        ttk = layout.ttk
        self.frame = ttk.Frame(panel.content, style='Control.Group.TFrame')
        self.frame.pack(fill='x', pady=(0, 2))
        self.header = ttk.Button(self.frame, text=text, style='Control.Heading.TButton', command=self.toggle)
        self.header.pack(fill='x')
        bind_fold_keys(self.header, self.toggle)
        self.body = ttk.Frame(self.frame, style='Control.Group.TFrame', padding=(8, 0, 8, 2))
        self.body.columnconfigure(0, weight=1, uniform=key)
        self.body.columnconfigure(1, weight=1, uniform=key)
        from hover_help import TEXT
        layout.help(self.header, TEXT['Performance (RCtrl+P)'] if key == 'performance' else TEXT['layoutGroup'])
        self.set_collapsed(layout.folds.groups[key], persist=False)

    def toggle(self):
        if self.command is not None:
            return self.command()
        self.set_collapsed(not self.layout.folds.groups[self.key])

    def set_collapsed(self, collapsed, persist=True):
        self.layout.folds.groups[self.key] = bool(collapsed)
        self.header.configure(text=self.text + ('  ▸' if collapsed else '  ▾'))
        if collapsed:
            self.body.pack_forget()
        else:
            self.body.pack(fill='x')
        if persist:
            self.layout.save_preferences()
        self.panel.refresh()


class SidePanel:
    def __init__(self, layout, side, text):
        self.layout, self.side, self.text = layout, side, text
        tk, ttk, theme = layout.tk, layout.ttk, layout.theme
        column = 0 if side == 'left' else 2
        self.frame = ttk.Frame(layout.outer, width=layout.folds.width(side), style='Control.Side.TFrame')
        self.frame.grid(row=0, column=column, sticky='nsew')
        self.frame.grid_propagate(False)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(0, weight=1)
        self.opened = ttk.Frame(self.frame, style='Control.Side.TFrame', padding=(8, 4, 8, 4))
        self.opened.grid(row=0, column=0, sticky='nsew')
        self.opened.columnconfigure(0, weight=1)
        self.opened.rowconfigure(1, weight=1)
        header = ttk.Frame(self.opened)
        header.grid(row=0, column=0, sticky='ew', pady=(0, 2))
        heading = ttk.Label(header, text=text, font=('Segoe UI', 9), foreground=theme.MUTED)
        heading.pack(side='left' if side == 'left' else 'right')
        hide = ttk.Button(header, text='Hide panel', style='Control.Fold.TButton', command=lambda: layout.toggle_panel(side))
        hide.pack(side='right' if side == 'left' else 'left')
        from hover_help import TEXT
        layout.help(hide, TEXT['Hide panel'])
        bind_fold_keys(hide, lambda: layout.toggle_panel(side))
        self.scroll_host = ttk.Frame(self.opened)
        self.scroll_host.grid(row=1, column=0, sticky='nsew')
        self.scroll_host.columnconfigure(0, weight=1)
        self.scroll_host.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self.scroll_host, bg=theme.NAVY, highlightthickness=0, width=1)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.scroll = ttk.Scrollbar(self.scroll_host, orient='vertical', command=self.canvas.yview)
        # Keep this column fixed even when the scrollbar itself is hidden.
        self.scroll_host.columnconfigure(1, minsize=self.scroll.winfo_reqwidth())
        self.scroll.grid(row=0, column=1, sticky='ns')
        self.canvas.configure(yscrollcommand=self.scroll_position)
        self.content = ttk.Frame(self.canvas, style='Control.Side.TFrame')
        # Until the first visible resize a folded canvas has no measured width.
        # Letting wrapped labels set it can oscillate forever after a DPI change.
        self.item = self.canvas.create_window(0, 0, window=self.content, anchor='nw', width=1)
        self.canvas.bind('<Configure>', self.resize)
        self.content.bind('<Configure>', lambda event: self.refresh())
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.content.bind('<MouseWheel>', self.wheel)
        layout.help(self.canvas, TEXT['layoutScroll'])
        layout.help(self.scroll, TEXT['layoutScroll'])
        # With enlarged text a long status and its actions can be taller than
        # the entire panel. Keep them on the same scrollable page as the groups.
        self.scroll_status = layout.folds.panel_width > PANEL_WIDTH
        self.status = ttk.Frame(self.content if self.scroll_status else self.opened,
                                style='Control.Group.TFrame', padding=6)
        self.strip = tk.Canvas(self.frame, bg=theme.PANEL, highlightthickness=0, width=layout.folds.strip_width, takefocus=True)
        self.strip.grid(row=0, column=0, sticky='nsew')
        self.strip.bind('<Button-1>', lambda event: layout.toggle_panel(side))
        bind_fold_keys(self.strip, lambda: layout.toggle_panel(side))
        self.strip.bind('<Configure>', self.paint_strip)
        layout.help(self.strip, TEXT['layoutShowPanel'])
        self.apply()

    def paint_strip(self, event=None):
        self.strip.delete('all')
        height = max(1, self.strip.winfo_height())
        scaling = getattr(self.layout, 'monitor_scale', None)
        def size(points):
            return -round(points * scaling.zoom * (scaling.dpi or 96) / 72) if scaling else points
        arrow = '>>' if self.side == 'left' else '<<'
        width = self.layout.folds.strip_width
        self.strip.create_text(width / 2, width / 2, text=arrow, fill=self.layout.theme.TEAL, font=('Segoe UI', size(10)))
        self.strip.create_text(width / 2, max(60, (height + width) / 2), text=self.text, angle=270,
                               fill=self.layout.theme.MUTED, font=('Segoe UI', size(9)))

    def apply(self):
        collapsed = self.layout.folds.panels[self.side]
        width = self.layout.folds.width(self.side)
        self.frame.configure(width=width)
        self.layout.outer.columnconfigure(0 if self.side == 'left' else 2, minsize=width)
        if collapsed:
            self.opened.grid_remove()
            self.strip.grid()
        else:
            self.strip.grid_remove()
            self.opened.grid()
        self.refresh()

    def refresh(self):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def resize(self, event):
        self.canvas.itemconfigure(self.item, width=max(1, event.width))
        self.refresh()

    def scroll_position(self, first, last):
        # The fixed column above prevents a width/rewrap feedback loop on reopen.
        self.scroll.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.scroll.grid_remove()
        else:
            self.scroll.grid()

    def wheel(self, event):
        if event.delta:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        return 'break'


def enable_monitor_dpi():
    """Only the Control UI thread needs physical coordinates."""
    if os.name == 'nt':
        import ctypes as C
        try:
            return bool(C.WinDLL('user32').SetThreadDpiAwarenessContext(C.c_void_p(-4)))
        except (AttributeError, OSError):
            pass
    return False


def window_dpi(window):
    import ctypes as C
    user = C.WinDLL('user32')
    return user.GetDpiForWindow(C.c_void_p(window.winfo_id())) or 96


def fit_note(label, canvas, beside=0, widest=460):
    """Wrap a note shown over the picture to the width there is, with room for what stands beside it. In a narrow window
    the note ran past both sides of the picture, and its own button with it."""
    room = canvas.winfo_width() - beside
    label.configure(wraplength=max(80, min(round(widest * label.winfo_fpixels('1i') / 96), room)))


class MonitorScale:
    """Keep Tk point sizes and pixel dimensions in step as the window moves."""
    def __init__(self, layout):
        self.layout = layout
        self.window = layout.window
        self.style = layout.ttk.Style(self.window)
        self.zoom = layout.theme.text_percent() / 100
        self.dpi = None
        self.fonts = []
        self.labels = []
        self.rows = []
        self.buttons = []
        self.widgets(self.window)
        self.window.after_idle(self.refresh)

    def widgets(self, parent):
        for widget in parent.winfo_children():
            opts = widget.keys()
            if 'font' in opts:
                spec = widget.cget('font')
                if widget.winfo_class() in ('TCombobox', 'TEntry'):
                    self.fonts.append((widget, ('Segoe UI', '9')))
                elif spec:
                    parts = self.window.tk.splitlist(str(spec))
                    if len(parts) >= 2 and parts[1].isdigit():
                        self.fonts.append((widget, parts))
            if 'wraplength' in opts:
                wrap = widget.winfo_pixels(widget.cget('wraplength') or 0)
                if wrap > 0:
                    self.labels.append((widget, wrap))
            if hasattr(widget, '_font') and hasattr(widget, 'paint'):
                self.buttons.append((widget, widget._font))
            if widget.winfo_manager() == 'grid':
                row = widget.grid_info()['row']
                if parent.rowconfigure(row)['minsize'] == BUTTON_HEIGHT:
                    self.rows.append((parent, row))
            self.widgets(widget)

    def refresh(self):
        win, layout = self.window, self.layout
        dpi = window_dpi(win)
        if layout.fullscreen or win.state() in ('withdrawn', 'iconic') or dpi == self.dpi:
            return
        prev, self.dpi = self.dpi, dpi
        ratio, scale = dpi / (prev or 96), dpi / 96
        factor = scale * self.zoom
        def font(parts):
            return (parts[0], -round(int(parts[1]) * factor * 96 / 72), *parts[2:])
        win.tk.call('tk', 'scaling', dpi * self.zoom / 72)
        for name, points, bold in (('.', 10, False), (BUTTON, 9, True), (PRIMARY, 9, True),
                (SMALL_BUTTON, 9, True), (COMBO, 9, False), ('Control.Group.TLabel', 9, False),
                ('Control.Group.TCheckbutton', 9, False), ('Control.Heading.TButton', 9, True),
                ('Control.Fold.TButton', 9, False), ('Control.LongPress.TButton', 8, False)):
            self.style.configure(name, font=font(('Segoe UI', points, 'bold' if bold else 'normal')))
        for name in ('TCombobox', 'Vertical.TScrollbar', 'Horizontal.TScrollbar'):
            self.style.configure(name, arrowsize=round(14 * factor))
        self.style.configure('TCheckbutton', font=font(('Segoe UI', 9)), indicatorsize=round(12 * factor))
        self.style.configure('TLabel', font=font(('Segoe UI', 10)))
        self.style.configure('TButton', font=font(('Segoe UI', 10, 'bold')))
        win.option_add('*TCombobox*Listbox.font', font(('Segoe UI', 10)))
        for widget, parts in self.fonts:
            if widget.winfo_exists():
                widget.configure(font=font(parts))
        for button, parts in self.buttons:
            button._font = font(parts)
            button.configure(height=round((BUTTON_HEIGHT-2) * factor))
        for parent, row in self.rows:
            parent.rowconfigure(row, minsize=round(BUTTON_HEIGHT * factor))
        for widget, wrap in self.labels:
            if widget.winfo_exists():
                widget.configure(wraplength=round(wrap * scale))
        folds = layout.folds
        folds.panel_width = round(PANEL_WIDTH * factor)
        for panel in layout.panels.values():
            panel.scroll_host.columnconfigure(1, minsize=panel.scroll.winfo_reqwidth())
            panel.apply()
            panel.paint_strip()
        if getattr(layout, 'on_monitor_change', None):
            layout.on_monitor_change()
        width, height = client_limit(win, win)
        layout.minimum_image = round(160 * scale), round(360 * scale)
        win.minsize(min(width, folds.chrome_width() + layout.minimum_image[0]),
                    min(height, layout.minimum_image[1]))
        if win.state() == 'normal':
            import ctypes as C
            from ctypes import wintypes as W
            area = monitor_work_area(win)
            if area:
                with physical_window_api(win) as (user, handle):
                    rect = W.RECT()
                    user.GetWindowRect(handle, C.byref(rect))
                x, y = rect.left, rect.top
                w = min(area[2]-area[0], round((rect.right-x)*ratio))
                h = min(area[3]-area[1], round((rect.bottom-y)*ratio))
                x, y = clamped_position((x,y,x+w,y+h), area)
                place_physical(win, (x,y,x+w,y+h))
        return True


class ControlLayout:
    """Own only widgets, local geometry and fold preferences; never headset state."""
    minimum_image = (160, 360)

    def __init__(self, window, tk, ttk, theme, style, preferences=None, initial_panels=None):
        self.window, self.tk, self.ttk, self.theme = window, tk, ttk, theme
        self.preferences = preferences or FoldPreferences()
        self.folds = self.preferences.load()
        self._saved_panels = dict(self.folds.panels)
        self._temporary_sides = set()
        if isinstance(initial_panels, dict):
            for side in ('left', 'right'):
                if type(initial_panels.get(side)) is bool:
                    self.folds.panels[side] = initial_panels[side]
                    self._temporary_sides.add(side)
        self.on_panels_changed = None
        # Build once in 96-dpi units, including on PCs with a scaled primary.
        if getattr(window, '_native_pixels', False):
            self.folds.panel_width = round(PANEL_WIDTH * theme.text_percent() / 100)
        else:
            self.folds.panel_width = max(PANEL_WIDTH, round(PANEL_WIDTH * window.winfo_fpixels('1i') / 96))
        limit_w, limit_h = client_limit(window)
        if self.folds.chrome_width() + self.minimum_image[0] > limit_w and not any(self.folds.panels.values()):
            self.folds.panels['right'] = True
            self._temporary_sides.add('right')
        self.help_enabled = lambda: True
        configure_styles(style, theme)
        self.outer = ttk.Frame(window, style='Control.Side.TFrame')
        self.outer.pack(fill='both', expand=True)
        self.outer.rowconfigure(0, weight=1)
        self.outer.columnconfigure(1, weight=1, minsize=160)
        self.panels = {side: SidePanel(self, side, text) for side, text in
                       (('left', 'Session and mode'), ('right', 'Controllers and capture'))}
        self.groups = {}
        self.fullscreen = False
        self.windowed = None
        self.preferred_size = min(IMAGE_WIDTH + self.folds.chrome_width(), limit_w), min(CLIENT_HEIGHT, limit_h)
        window.geometry('%dx%d' % self.preferred_size)
        window.minsize(160 + self.folds.chrome_width(), min(360, self.preferred_size[1]))
        place_after_map(window,enabled=lambda:not self.fullscreen)
        self._last_area = None
        self._before_fit = None
        self._folded_for_move = False
        window.bind('<Configure>', self._configured, add='+')

    def _configured(self, event):
        if event.widget is not self.window or self.fullscreen:
            return
        scaling = getattr(self, 'monitor_scale', None)
        if scaling and window_dpi(self.window) != scaling.dpi:
            self._last_area = None
            self.window.after_idle(scaling.refresh)
            return
        if self.window.state() != 'normal':
            return
        area = monitor_work_area(self.window)
        if area is None or area == self._last_area:
            return
        self._last_area = area
        self._fit_monitor(client_limit(self.window, self.window))
        self.window.after_idle(lambda: keep_window_in_work_area(self.window, area)
                               if not self.fullscreen and area == self._last_area else None)

    def _fit_monitor(self, limit):
        """Keep Tk in logical pixels and remember a size reduced by the previous monitor."""
        window = self.window
        current = window.winfo_width(), window.winfo_height()
        wanted = current
        if self._before_fit and current == self._before_fit[1]:
            wanted = self._before_fit[0]
        fitted = min(limit[0], wanted[0]), min(limit[1], wanted[1])
        restore = self._folded_for_move and 2 * self.folds.panel_width + 2 * GAP + self.minimum_image[0] <= fitted[0]
        if restore:
            self._folded_for_move = False
            self._temporary_sides.discard('right')
            self.set_panel_collapsed('right', False, persist=False)
        elif self.folds.chrome_width() + self.minimum_image[0] > limit[0] and not any(self.folds.panels.values()):
            self._temporary_sides.add('right')
            self.set_panel_collapsed('right', True, persist=False)
            self._folded_for_move = True
        self._before_fit = (wanted, fitted) if wanted != fitted else None
        if fitted != current or restore:
            window.geometry('%dx%d' % fitted)
            self.preferred_size = fitted

    def help(self, widget, text):
        from hover_help import HoverHelp
        widget._pfdm_hover_help = HoverHelp(widget, text, enabled=lambda: self.help_enabled())

    def gradient_button(self, master, *, text, command):
        """The main action, drawn like the launcher's own buttons; placement stays with the caller."""
        return gradient_button_class(self.tk)(master, text=text, command=command, background=self.theme.PANEL)

    def group(self, side, key, *, text):
        group = FoldGroup(self, self.panels[side], key, text)
        self.groups[key] = group
        return group

    def save_preferences(self):
        self.preferences.save(FoldState(panels=dict(self._saved_panels), groups=dict(self.folds.groups)))

    def set_panel_collapsed(self, side, collapsed, *, persist=True):
        if persist or side == 'right':
            self._folded_for_move = False
        collapsed = bool(collapsed)
        if self.folds.panels[side] == collapsed:
            if persist:
                self._temporary_sides.discard(side)
                self._saved_panels[side] = collapsed
                self.save_preferences()
            if self.on_panels_changed:
                self.on_panels_changed()
            return
        was_zoomed = self.window.state() == 'zoomed'
        work_area = None if was_zoomed else monitor_work_area(self.window)
        old_chrome = self.folds.chrome_width()
        width = max(self.preferred_size[0], self.window.winfo_width()) if self.window.winfo_width() <= 1 else self.window.winfo_width()
        height = self.window.winfo_height() if self.window.winfo_height() > 1 else self.preferred_size[1]
        self.folds.panels[side] = collapsed
        limit_w, _ = client_limit(self.window, self.window)
        if not collapsed and self.folds.chrome_width() + self.minimum_image[0] > limit_w:
            other = 'left' if side == 'right' else 'right'
            self._temporary_sides.add(other)
            self.folds.panels[other] = True
            self.panels[other].apply()
        self.panels[side].apply()
        if persist:
            self._temporary_sides.discard(side)
            self._saved_panels[side] = collapsed
            self.save_preferences()
        if not was_zoomed:
            self.window.minsize(min(limit_w, self.minimum_image[0] + self.folds.chrome_width()),
                                min(self.minimum_image[1], height))
            target = folded_width(width, old_chrome, self.folds.chrome_width(), limit_w + 16)
            self.window.geometry('%dx%d' % (target, height))
            self.preferred_size = target, height
            self.window.after_idle(lambda: keep_window_in_work_area(self.window, work_area))
        if self.on_panels_changed:
            self.on_panels_changed()

    def restore_saved_panels(self, ensure_left_open=False):
        for side in ('left', 'right'):
            if side in self._temporary_sides:
                target = False if (ensure_left_open and side == 'left') else self._saved_panels[side]
                self.set_panel_collapsed(side, target, persist=False)
                self._temporary_sides.discard(side)
        if ensure_left_open and self.folds.panels['left']:
            self.set_panel_collapsed('left', False, persist=False)

    def toggle_panel(self, side):
        self.set_panel_collapsed(side, not self.folds.panels[side], persist=True)

    def toggle_fullscreen(self, image):
        """Hide all control chrome, without touching input, video or audio."""
        if not self.fullscreen:
            self.windowed = (self.window.geometry(), self.window.state(), self.window.minsize())
            for side, panel in self.panels.items():
                panel.frame.grid_remove()
                self.outer.columnconfigure(0 if side == 'left' else 2, minsize=0)
            image.grid_configure(padx=0, pady=0)
            self.window.minsize(1, 1)
            # Tk fullscreen on Windows targets the primary screen. Preserve the
            # physical monitor and normal placement even when entering maximised.
            self.full_monitor = monitor_work_area(self.window, full=True) if os.name == 'nt' and hasattr(self.window, 'winfo_id') else None
            if self.full_monitor:
                self.window.state('normal')
                self.window.update_idletasks()
                import ctypes as C
                from ctypes import wintypes as W
                with physical_window_api(self.window) as (user, handle):
                    rect = W.RECT()
                    user.GetWindowRect(handle, C.byref(rect))
                    self.normal_rect = (rect.left, rect.top, rect.right, rect.bottom)
                self.window.overrideredirect(True)
                self.window.update_idletasks()
                place_physical(self.window, self.full_monitor)
            else:
                self.window.attributes('-fullscreen', True)
            self.fullscreen = True
        else:
            if getattr(self, 'full_monitor', None):
                self.window.overrideredirect(False)
            else:
                self.window.attributes('-fullscreen', False)
            for panel in self.panels.values():
                panel.frame.grid()
                panel.apply()
            image.grid_configure(padx=GAP, pady=0)
            geometry, state, minimum = self.windowed
            self.window.minsize(*minimum)
            if getattr(self, 'full_monitor', None):
                self.window.update_idletasks()
                place_physical(self.window, self.normal_rect)
                self.window.update_idletasks()
            else:
                self.window.geometry(geometry)
            self.window.state(state)
            self.fullscreen = False
            self.windowed = None
        return self.fullscreen

    def finish(self):
        if getattr(self.window, '_native_pixels', False):
            self.monitor_scale = MonitorScale(self)
        # Bind only sidebar descendants: scrolling controls never reaches the image.
        # The lists too. Tk's own wheel on a closed list picks its next value, so
        # scrolling the panel past one changed it (the gamepad mode was seen changed, and Level headset view writes to
        # the headset). The panel's wheel answers 'break', so the list keeps its value; an open list still scrolls.
        for panel in self.panels.values():
            pending = [panel.content]
            while pending:
                widget = pending.pop()
                pending.extend(widget.winfo_children())
                widget.bind('<MouseWheel>', panel.wheel, add='+')

    def describe(self):
        return {**self.folds.encode(), 'panel_widths': {side: self.folds.width(side) for side in self.panels},
                'fullscreen': self.fullscreen}
