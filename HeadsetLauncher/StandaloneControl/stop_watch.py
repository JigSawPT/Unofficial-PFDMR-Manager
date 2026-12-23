"""External stop-file handling that never calls the Tk event loop."""
import ctypes
import os
from pathlib import Path
import threading

def release_cursor():
    if os.name=='nt':ctypes.windll.user32.ClipCursor(None)

def private_stop_options(isolated,parent_process=None):
    options={'release':lambda:None} if isolated else {}
    if parent_process is not None:options['stop_when']=parent_process.exited
    return options

class StopWatch:
    def __init__(self,path,shutdown,save,*,busy=lambda:False,release=release_cursor,exit_process=os._exit,cancel_startup=lambda:None,stop_when=lambda:False):
        self.path=Path(path);self.shutdown=shutdown;self.save=save;self.busy=busy
        self.release=release;self.exit_process=exit_process;self.cancel=threading.Event()
        self.cancel_startup=cancel_startup
        self.stop_when=stop_when
        self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()

    def _run(self):
        while not self.cancel.wait(.1):
            errors=[]
            try:requested=self.path.exists() or self.stop_when()
            except Exception as exc:requested=True;errors.append('external lifetime: '+str(exc))
            if not requested:continue
            try:self.cancel_startup()
            except Exception as exc:errors.append('cancel startup: '+str(exc))
            try:self.release()
            except Exception as exc:errors.append('release cursor: '+str(exc))
            # A session start/close already running in its worker finishes
            # first. This wait needs no GUI callback or window message.
            while self.busy() and not self.cancel.wait(.05):pass
            if self.cancel.is_set():return
            try:errors.extend(self.shutdown())
            except Exception as exc:errors.append('external stop: '+str(exc))
            try:self.save(errors)
            except Exception as exc:
                # Do not turn a missing completion receipt into exit success.
                errors.append('save stop result: '+str(exc))
            # Every owned headset component has now had its normal close
            # path, including publisher EOF and owner baseline restoration.
            # Exit this Play process even if its GUI cannot process messages.
            self.exit_process(1 if errors else 0);return

    def close(self):self.cancel.set()
