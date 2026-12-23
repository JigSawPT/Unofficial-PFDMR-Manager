"""Keep Windows from going to sleep while a session runs.

When the PC slept in the middle of a session the headset's keep-awake lease ran out after about 20 s, and what only the PC
puts back (hand tracking, the infrared light, the panels, the Home widget) stayed changed until Take back. The session
now asks Windows not to sleep for as long as it runs: ES_SYSTEM_REQUIRED only, never the display, so the monitor still
turns off by its own timer. The request belongs to a thread (SetThreadExecutionState), so one small thread holds it and
clears it at the end; Windows also drops it by itself if this process ends in any way.

    with StayAwake():
        ...run the session...
Nothing here ever raises: if Windows refuses, the session goes on as before and `held` stays False."""
import os
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
# Cap the keep-awake request at 6 hours so a session forgotten overnight does not keep the PC awake indefinitely.
DEFAULT_MAX_SECONDS = 6 * 3600


def _windows_call():
    import ctypes
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes = [ctypes.c_uint32]
    call.restype = ctypes.c_uint32
    return call


class StayAwake:
    def __init__(self, call=None, *, max_seconds=DEFAULT_MAX_SECONDS):
        if max_seconds is not None and max_seconds <= 0:
            raise ValueError('max_seconds must be positive or None.')
        self.call = call
        self.max_seconds = max_seconds
        self.held = False
        self.timed_out = False
        self.error = None
        self._release = threading.Event()
        self._ready = threading.Event()
        self._thread = None

    def _hold(self):
        try:
            call = self.call or _windows_call()
            # Zero is the failure value; the previous state it returns on success is never zero in practice.
            self.held = bool(call(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
            if not self.held:
                self.error = 'Windows refused the request.'
        except Exception as error:
            self.error = str(error)
        finally:
            self._ready.set()
        if not self.held:
            return
        stopped = self._release.wait(self.max_seconds)
        if not stopped:
            self.timed_out = True
        try:
            call(ES_CONTINUOUS)  # the same thread clears it: ES_CONTINUOUS alone, no flags
        except Exception as error:
            self.error = str(error)
        self.held = False

    def start(self):
        if self.call is None and os.name != 'nt':
            return self
        self._thread = threading.Thread(target=self._hold, name='stay-awake', daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self

    def stop(self):
        self._release.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False
