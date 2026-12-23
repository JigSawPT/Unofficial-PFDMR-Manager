"""Observe an exact Windows process lifetime without controlling its windows."""
import ctypes
from ctypes import wintypes
import os


def creation_ticks(handle, api=None):
    if api is None:
        api = ctypes.WinDLL('kernel32', use_last_error=True)
    times = api.GetProcessTimes
    times.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    times.restype = wintypes.BOOL
    values = [wintypes.FILETIME() for _ in range(4)]
    if not times(handle, *(ctypes.byref(value) for value in values)):
        raise ctypes.WinError(ctypes.get_last_error())
    return values[0].dwLowDateTime + (values[0].dwHighDateTime << 32)


def current_creation_ticks():
    import _winapi
    return creation_ticks(_winapi.GetCurrentProcess())


class ParentProcess:
    def __init__(self, pid=None, creation_time=None):
        self.handle = None
        self.missing = False
        if pid is not None:
            pid_int = int(pid)
            if pid_int <= 0:
                self.missing = True
                return
            self.api = ctypes.WinDLL('kernel32', use_last_error=True)
            self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.api.OpenProcess.restype = wintypes.HANDLE
            self.api.GetCurrentProcess.restype = wintypes.HANDLE
            self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            self.api.WaitForSingleObject.restype = wintypes.DWORD
            self.api.CloseHandle.argtypes = [wintypes.HANDLE]
            # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION: observe exit + verify creation time.
            self.handle = self.api.OpenProcess(0x00101000, False, pid_int)
            if not self.handle:
                error = ctypes.get_last_error()
                if error != 87:
                    raise ctypes.WinError(error)
                self.missing = True
                return
            try:
                actual_ticks = creation_ticks(self.handle, self.api)
                if creation_time is not None:
                    if actual_ticks != int(creation_time):
                        self.api.CloseHandle(self.handle)
                        self.handle = None
                        self.missing = True
                elif pid_int == os.getppid():
                    if actual_ticks > creation_ticks(self.api.GetCurrentProcess(), self.api):
                        self.api.CloseHandle(self.handle)
                        self.handle = None
                        self.missing = True
            except BaseException:
                if self.handle:
                    self.api.CloseHandle(self.handle)
                    self.handle = None
                raise

    def exited(self):
        if self.missing:
            return True
        if self.handle:
            result = self.api.WaitForSingleObject(self.handle, 0)
            if result == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error())
            return result == 0
        return False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None
