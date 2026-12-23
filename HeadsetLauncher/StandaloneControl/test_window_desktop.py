"""Opt-in: own Tk windows on a desktop that is never the input desktop.

Bind the GUI thread before Tk() creates any native windows. There is no desktop
switch, foreground/cursor setter, input injection, or fallback to the main
desktop. Destroy the Tk windows before close(); the GUI thread's desktop binding
lasts until this dedicated process exits, even if its open handle can be closed.

API contracts:
https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-createdesktopw
https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setthreaddesktop
https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-closedesktop
"""
import ctypes
from ctypes import wintypes
import os
import uuid


class TestWindowDesktop:
    __test__ = False
    # Read/write UI objects, create windows/menus, enumerate and control own
    # desktop hooks. Deliberately excludes DESKTOP_SWITCHDESKTOP (0x0100).
    ACCESS = 0x00CF

    def __init__(self, enabled=False):
        self.enabled = enabled
        self.name = None
        self.handle = None
        self.bound = False
        self.close_result = None
        if not enabled:
            return
        if os.name != 'nt':
            raise RuntimeError('The test window desktop requires Windows.')
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.CreateDesktopW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        self.user.CreateDesktopW.restype = ctypes.c_void_p
        self.user.SetThreadDesktop.argtypes = [ctypes.c_void_p]
        self.user.SetThreadDesktop.restype = wintypes.BOOL
        self.user.CloseDesktop.argtypes = [ctypes.c_void_p]
        self.user.CloseDesktop.restype = wintypes.BOOL
        self.name = 'PFDM-TEST-' + str(os.getpid()) + '-' + uuid.uuid4().hex
        # NULL device/devmode/security: current window station, non-inherited
        # handle. Zero flags do not allow hooks from other user accounts.
        self.handle = self.user.CreateDesktopW(self.name, None, None, 0, self.ACCESS, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if not self.user.SetThreadDesktop(self.handle):
            original_error = ctypes.get_last_error()
            cleanup = self.close()
            error = ctypes.WinError(original_error)
            error.desktop_cleanup = cleanup
            raise error
        self.bound = True

    def close(self):
        if self.close_result is not None:
            return dict(self.close_result)
        if self.handle is None:
            self.close_result = dict(enabled=self.enabled, desktop=self.name,
                                     handle_closed=None, thread_restored=False,
                                     deferred_until_process_exit=False)
            return dict(self.close_result)
        closed = bool(self.user.CloseDesktop(self.handle))
        error = None if closed else ctypes.get_last_error()
        if closed:
            self.handle = None
        self.close_result = dict(enabled=self.enabled, desktop=self.name,
                                 handle_closed=closed, close_error=error,
                                 thread_restored=False,
                                 deferred_until_process_exit=not closed,
                                 desktop_lifetime='GUI thread/process lifetime; no input-desktop switch')
        return dict(self.close_result)

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.close()
