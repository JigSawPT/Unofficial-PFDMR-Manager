"""Retain this child process's real parent; no process enumeration or input APIs."""
import ctypes
from ctypes import wintypes
import os
import threading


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


def is_instance_alive(pid, created):
    """True only when this exact (pid, creation_ticks) process is still running."""
    if type(pid) is not int or pid <= 0 or type(created) is not int or created <= 0:
        return False
    import _winapi
    try:
        handle = _winapi.OpenProcess(0x00101000, False, pid)
    except OSError as error:
        if error.winerror == 87:
            return False
        raise
    try:
        if creation_ticks(handle) != created:
            return False
        return _winapi.WaitForSingleObject(handle, 0) == 258
    finally:
        _winapi.CloseHandle(handle)


def wait_for_instance(pid, created):
    """Wait only for the process that recorded its PID and Windows creation time."""
    import _winapi
    try:
        handle = _winapi.OpenProcess(0x00101000, False, pid)
    except OSError as error:
        if error.winerror == 87:  # The PID has already exited.
            return
        raise
    try:
        if creation_ticks(handle) == created:
            _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
    finally:
        _winapi.CloseHandle(handle)


def retain_manager_parent(expected_image, *, api=None):
    """Keep only the canonical launcher's handle; other callers remain standalone."""
    parent = ParentProcess(os.getppid(), api=api)
    retained = False
    try:
        query = parent.api.QueryFullProcessImageNameW
        query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        query.restype = wintypes.BOOL
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not query(parent.handle, 0, path, ctypes.byref(size)):
            raise RuntimeError('The control window could not verify its launcher.')
        if os.path.normcase(os.path.abspath(path.value)) != os.path.normcase(os.path.abspath(expected_image)):
            return None
        retained = True
        return parent
    finally:
        if not retained:
            parent.close()


class ParentProcess:
    def __init__(self, pid, *, api=None):
        if type(pid) is not int or pid <= 0 or pid != os.getppid():
            raise RuntimeError('The control backend must retain its actual parent.')
        self.lock = threading.Lock()
        self.handle = None
        self.api = api if api is not None else ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.OpenProcess.argtypes = [wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.GetCurrentProcess.restype = wintypes.HANDLE
        self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE,wintypes.DWORD]
        self.api.WaitForSingleObject.restype = wintypes.DWORD
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        # Synchronize + query limited information; never terminate/control rights.
        self.handle = self.api.OpenProcess(0x00101000,False,pid)
        if not self.handle:
            raise RuntimeError('The launcher ended before the backend retained its handle.')
        try:
            # A recycled PID can only have been born after this already-created
            # child. Refuse it, then retain the original handle for all waits.
            if creation_ticks(self.handle,self.api)>creation_ticks(self.api.GetCurrentProcess(),self.api):
                raise RuntimeError('The parent PID was reused before the session started.')
            if self.exited():
                raise RuntimeError('The control window parent has already ended.')
        except BaseException:
            self.close()
            raise

    def exited(self):
        with self.lock:
            if self.handle is None:return True
            value=self.api.WaitForSingleObject(self.handle,0)
            if value not in (0,258):raise RuntimeError('The parent process handle could not be read.')
            return value==0

    def close(self):
        with self.lock:
            if self.handle is not None:
                self.api.CloseHandle(self.handle)
                self.handle=None
