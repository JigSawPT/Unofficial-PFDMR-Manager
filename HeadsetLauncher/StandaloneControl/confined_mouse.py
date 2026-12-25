import ctypes
from ctypes import wintypes

class ConfinedMouse:
    """Give the PC VR pad focus when a foreign foreground window confines the pointer."""
    def __init__(self):
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user.GetAncestor.restype = wintypes.HWND
        self.user.SetForegroundWindow.argtypes = (wintypes.HWND,)
        self.pressed = False

    def foreign_clip(self, pad):
        foreground = self.user.GetForegroundWindow()
        if not foreground or foreground == self.user.GetAncestor(pad, 2):
            return False
        # Both readings in real pixels: with display scaling this program is given scaled sizes, which never matched, and the
        # window said that another one held the mouse whenever any was in front.
        aware = getattr(self.user, 'SetThreadDpiAwarenessContext', None)
        if aware is not None:
            aware.argtypes, aware.restype = (ctypes.c_void_p,), ctypes.c_void_p
        before = aware(-4) if aware is not None else None
        try:
            rect = wintypes.RECT()
            if not self.user.GetClipCursor(ctypes.byref(rect)):
                return False
            metric = self.user.GetSystemMetrics
            x,y = metric(76),metric(77)
            return (rect.left,rect.top,rect.right,rect.bottom) != (x,y,x+metric(78),y+metric(79))
        finally:
            if before:
                aware(before)

    def requested(self):
        down = all(self.user.GetAsyncKeyState(key) & 0x8000 for key in (0xA3,0x1B))
        edge = down and not self.pressed
        self.pressed = down
        return edge

    def release(self, window):
        window.deiconify()
        window.lift()
        window.update_idletasks()
        handle = self.user.GetAncestor(window.winfo_id(),2)
        self.user.SetForegroundWindow(handle)
        window.focus_force()
        return bool(self.user.ClipCursor(None))


WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
VK_ESCAPE, VK_RCONTROL = 0x1B, 0xA3


def escape_decision(vk, message, rctrl_down, swallowing_up):
    """(swallow, fire, swallowing_up) for one low-level key event while the mouse is captured.

    Right Ctrl+Esc releases the mouse. Windows also treats Ctrl+Esc as "open Start", so the Esc press
    and its release are swallowed instead of reaching Windows; every other key passes through."""
    if vk != VK_ESCAPE:
        return False, False, swallowing_up
    if message in (WM_KEYDOWN, WM_SYSKEYDOWN) and rctrl_down:
        return True, True, True
    if message in (WM_KEYUP, WM_SYSKEYUP) and swallowing_up:
        return True, False, False
    return False, False, swallowing_up


class EscapeChordHook:
    """While the mouse is captured: catch Right Ctrl+Esc before Windows opens the Start menu.

    A keyboard hook runs on its own thread only between start() and stop(). If it cannot be installed,
    nothing changes: ConfinedMouse.requested() still sees the chord from the keyboard state."""

    def __init__(self):
        import threading
        self._threading = threading
        self.thread = None
        self.thread_id = None
        self.fired = False
        self.swallowing_up = False
        self.installed = False

    def sync(self, captured):
        """Called on every tick: the hook exists exactly while the mouse is captured, whatever ended the capture."""
        try:
            if captured and self.thread is None:
                self.start()
            elif not captured and self.thread is not None:
                self.stop()
        except Exception:
            pass

    def start(self):
        if self.thread is not None:
            return self.installed
        self.fired = False
        self.swallowing_up = False
        ready = self._threading.Event()
        self.thread = self._threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        ready.wait(2.0)
        return self.installed

    def _run(self, ready):
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [('vkCode', wintypes.DWORD), ('scanCode', wintypes.DWORD), ('flags', wintypes.DWORD),
                        ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]

        user.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
        user.SetWindowsHookExW.restype = wintypes.HHOOK
        user.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user.CallNextHookEx.restype = LRESULT
        user.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        user.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        user.GetAsyncKeyState.restype = ctypes.c_short
        kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel.GetModuleHandleW.restype = wintypes.HMODULE
        kernel.GetCurrentThreadId.restype = wintypes.DWORD
        hook = None

        def proc(code, wparam, lparam):
            try:
                if code == 0:
                    vk = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents.vkCode
                    rctrl = bool(user.GetAsyncKeyState(VK_RCONTROL) & 0x8000)
                    swallow, fire, self.swallowing_up = escape_decision(vk, wparam, rctrl, self.swallowing_up)
                    if fire:
                        self.fired = True
                    if swallow:
                        return 1
            except Exception:
                pass
            return user.CallNextHookEx(hook, code, wparam, lparam)

        callback = HOOKPROC(proc)
        self.thread_id = kernel.GetCurrentThreadId()
        hook = user.SetWindowsHookExW(13, callback, kernel.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        self.installed = bool(hook)
        ready.set()
        if not hook:
            return
        try:
            msg = wintypes.MSG()
            while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user.UnhookWindowsHookEx(hook)
            self.installed = False

    def take(self):
        fired, self.fired = self.fired, False
        return fired

    def stop(self):
        """Remove the hook. If its thread does not confirm, keep it so the next sync() tries again."""
        thread = self.thread
        self.fired = False
        self.swallowing_up = False
        if thread is None:
            return True
        user = ctypes.WinDLL('user32')
        user.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user.PostThreadMessageW.restype = wintypes.BOOL
        for _ in range(20):
            if not thread.is_alive():
                break
            if self.thread_id and user.PostThreadMessageW(self.thread_id, 0x0012, 0, 0):  # WM_QUIT
                thread.join(1.0)
            else:
                thread.join(0.05)  # its message queue may not exist yet
        if thread.is_alive():
            return False
        self.thread = None
        self.thread_id = None
        return True
