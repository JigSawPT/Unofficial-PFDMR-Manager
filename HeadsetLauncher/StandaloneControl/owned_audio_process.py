"""One scrcpy client in an atomic Windows kill-on-close Job; no import-time native calls.

Only the explicitly created process joins this Job. Its descendants silently
break away, so an ADB server started by the client never becomes our kill target.
"""
import ctypes as C
import io
import os
import subprocess
import sys

DWORD, WORD, HANDLE, SIZE = C.c_uint32, C.c_uint16, C.c_void_p, C.c_size_t


class BasicLimits(C.Structure):
    _fields_ = [('process_time', C.c_int64), ('job_time', C.c_int64), ('flags', DWORD),
        ('minimum_ws', SIZE), ('maximum_ws', SIZE), ('active_limit', DWORD),
        ('affinity', SIZE), ('priority', DWORD), ('scheduling', DWORD)]


class ExtendedLimits(C.Structure):
    _fields_ = [('basic', BasicLimits), ('io_counters', C.c_uint64 * 6),
        ('process_memory', SIZE), ('job_memory', SIZE), ('peak_process', SIZE), ('peak_job', SIZE)]


class Startup(C.Structure):
    _fields_ = [('cb', DWORD), ('reserved', C.c_wchar_p), ('desktop', C.c_wchar_p), ('title', C.c_wchar_p),
        ('x', DWORD), ('y', DWORD), ('cx', DWORD), ('cy', DWORD), ('xchars', DWORD), ('ychars', DWORD),
        ('fill', DWORD), ('flags', DWORD), ('show', WORD), ('reserved_bytes', WORD),
        ('reserved_data', C.c_void_p), ('stdin', HANDLE), ('stdout', HANDLE), ('stderr', HANDLE)]


class StartupEx(C.Structure):
    _fields_ = [('startup', Startup), ('attributes', C.c_void_p)]


class ProcessInfo(C.Structure):
    _fields_ = [('process', HANDLE), ('thread', HANDLE), ('pid', DWORD), ('tid', DWORD)]


def kernel():
    if sys.platform != 'win32':
        raise RuntimeError('The owned scrcpy process requires Windows 10 or later.')
    api = C.WinDLL('kernel32', use_last_error=True)
    signatures = {
        'CreateJobObjectW': ([C.c_void_p, C.c_wchar_p], HANDLE),
        'SetInformationJobObject': ([HANDLE, C.c_int, C.c_void_p, DWORD], C.c_int),
        'InitializeProcThreadAttributeList': ([C.c_void_p, DWORD, DWORD, C.POINTER(SIZE)], C.c_int),
        'UpdateProcThreadAttribute': ([C.c_void_p, DWORD, SIZE, C.c_void_p, SIZE, C.c_void_p, C.c_void_p], C.c_int),
        'DeleteProcThreadAttributeList': ([C.c_void_p], None),
        'CreateProcessW': ([C.c_wchar_p, C.c_wchar_p, C.c_void_p, C.c_void_p, C.c_int, DWORD,
            C.c_void_p, C.c_wchar_p, C.POINTER(StartupEx), C.POINTER(ProcessInfo)], C.c_int),
        'IsProcessInJob': ([HANDLE, HANDLE, C.POINTER(C.c_int)], C.c_int),
        'WaitForSingleObject': ([HANDLE, DWORD], DWORD),
        'GetExitCodeProcess': ([HANDLE, C.POINTER(DWORD)], C.c_int),
        'TerminateProcess': ([HANDLE, DWORD], C.c_int),
        'CloseHandle': ([HANDLE], C.c_int),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(api, name); function.argtypes = arguments; function.restype = result
    return api


def checked(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


class OwnedScrcpyProcess:
    """Keep the original process handle for the audio or display-power client."""
    def __init__(self, args, *, env, cwd):
        self.api = None
        self.job = self.handle = self.stdout = None
        self.returncode = None
        self.args = list(map(str, args))
        read_fd = write_fd = input_fd = None
        attributes_initialized = False
        attributes = None
        try:
            import msvcrt
            self.api = kernel()
            self.job = checked(self.api.CreateJobObjectW(None, None))  # Non-inheritable; only this Python owns it.
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000 | 0x1000  # KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK for descendants.
            checked(self.api.SetInformationJobObject(self.job, 9, C.byref(limits), C.sizeof(limits)))
            read_fd, write_fd = os.pipe()
            input_fd = os.open(os.devnull, os.O_RDONLY | os.O_BINARY)
            os.set_inheritable(write_fd, True); os.set_inheritable(input_fd, True)
            size = SIZE()
            self.api.InitializeProcThreadAttributeList(None, 2, 0, C.byref(size))
            if not size.value:
                raise C.WinError(C.get_last_error())
            attributes = C.create_string_buffer(size.value)
            checked(self.api.InitializeProcThreadAttributeList(attributes, 2, 0, C.byref(size)))
            attributes_initialized = True
            inherited = (HANDLE * 2)(msvcrt.get_osfhandle(input_fd), msvcrt.get_osfhandle(write_fd))
            jobs = (HANDLE * 1)(self.job)
            checked(self.api.UpdateProcThreadAttribute(attributes, 0, 0x20002, inherited, C.sizeof(inherited), None, None))
            checked(self.api.UpdateProcThreadAttribute(attributes, 0, 0x2000d, jobs, C.sizeof(jobs), None, None))
            startup = StartupEx()
            startup.startup.cb = C.sizeof(startup)
            startup.startup.flags = 0x100 | 1  # Explicit stdio, hidden window.
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = inherited[0], inherited[1], inherited[1]
            startup.attributes = C.addressof(attributes)
            command = C.create_unicode_buffer(subprocess.list2cmdline(self.args))
            environment = C.create_unicode_buffer('\0'.join(name + '=' + value for name, value in sorted(env.items(), key=lambda item: item[0].upper())) + '\0\0')
            info = ProcessInfo()
            checked(self.api.CreateProcessW(self.args[0], command, None, None, True,
                0x08000000 | 0x00080000 | 0x400, environment, str(cwd), C.byref(startup), C.byref(info)))
            self.handle, self.pid = info.process, info.pid
            checked(self.api.CloseHandle(info.thread))
            member = C.c_int()
            checked(self.api.IsProcessInJob(self.handle, self.job, C.byref(member)))
            if not member.value:
                raise RuntimeError('The scrcpy client was not created in its own Job.')
            self.stdout = io.TextIOWrapper(os.fdopen(read_fd, 'rb', buffering=0), encoding='utf-8', errors='replace')
            read_fd = None
        except BaseException:
            self.close()
            raise
        finally:
            if attributes_initialized:
                self.api.DeleteProcThreadAttributeList(attributes)
            for descriptor in (read_fd, write_fd, input_fd):
                if descriptor is not None:
                    os.close(descriptor)

    def poll(self):
        if self.returncode is None:
            result = self.api.WaitForSingleObject(self.handle, 0)
            if result == 0:
                code = DWORD(); checked(self.api.GetExitCodeProcess(self.handle, C.byref(code)))
                self.returncode = code.value
            elif result != 258:
                raise C.WinError(C.get_last_error())
        return self.returncode

    def wait(self, timeout=None):
        result = self.api.WaitForSingleObject(self.handle, 0xffffffff if timeout is None else int(timeout * 1000))
        if result == 258:
            raise subprocess.TimeoutExpired(self.args, timeout)
        if result != 0:
            raise C.WinError(C.get_last_error())
        return self.poll()

    def terminate(self):
        if self.poll() is None:
            checked(self.api.TerminateProcess(self.handle, 1))

    def close(self):
        # The breakaway ADB server keeps its independent lifetime.
        if self.job is not None:
            checked(self.api.CloseHandle(self.job)); self.job = None
        if self.handle is not None:
            checked(self.api.CloseHandle(self.handle)); self.handle = None

    def __del__(self):
        try: self.close()
        except Exception: pass  # Process exit also closes non-inherited kernel handles.


OwnedAudioProcess = OwnedScrcpyProcess
