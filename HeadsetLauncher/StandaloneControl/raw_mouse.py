"""Foreground-only Windows Raw Input. Inert until the user captures the game."""
import atexit
import ctypes as C
from ctypes import wintypes as W
import struct
import queue
import weakref

_ACTIVE_CLIPS = weakref.WeakSet()


def _rect_values(rect):
    return (rect.left, rect.top, rect.right, rect.bottom)


def _rect_nonempty(rect):
    return rect is not None and rect.right > rect.left and rect.bottom > rect.top


def _rect_matches_or_contained(actual, applied):
    if not _rect_nonempty(actual) or not _rect_nonempty(applied):
        return False
    return (actual.left >= applied.left and actual.top >= applied.top
            and actual.right <= applied.right and actual.bottom <= applied.bottom)


def _release_all_clips():
    for instance in list(_ACTIVE_CLIPS):
        try:
            instance._release_clip()
        except Exception:
            pass


atexit.register(_release_all_clips)

class MouseMotion:
    """Convert absolute Raw Input devices without jumping on capture/device changes."""
    def __init__(self):self.previous={}

    def delta(self,device,flags,x,y,metrics):
        if not flags&1:
            if x or y:self.previous.pop(device,None)
            return x,y
        bounds=tuple(metrics(i) for i in (76,77,78,79)) if flags&2 else (0,0,metrics(0),metrics(1))
        left,top,width,height=bounds
        point=(round(x*width/65535)+left,round(y*height/65535)+top)
        previous=self.previous.get(device)
        self.previous[device]=(bounds,point)
        if previous is None or previous[0]!=bounds or flags&4:return 0,0
        return point[0]-previous[1][0],point[1]-previous[1][1]

def _center_cursor(user, clip):
    """Best-effort centre the Windows pointer inside clip so clicking Capture mouse in the left panel
    does not leave the pointer pinned to the canvas edge."""
    if clip.right > clip.left and clip.bottom > clip.top:
        user.SetCursorPos((clip.left + clip.right) // 2, (clip.top + clip.bottom) // 2)

class RawMouse:
    def __init__(self, widget, motion, button, wheel, error=None):
        self.widget,self.motion,self.button,self.wheel=widget,motion,button,wheel
        self.user=None
        self.active=False;self.old_proc=None;self.clip=None;self.previous_clip=None
        self.error=error
        self.motion_decoder=MouseMotion()
        self.pending=queue.SimpleQueue()

    def start(self):
        if self.active:return
        if self.old_proc is not None:self.stop()
        self.user=C.WinDLL('user32',use_last_error=True)
        self.motion_decoder=MouseMotion()
        self.user.GetAncestor.argtypes=[W.HWND,W.UINT];self.user.GetAncestor.restype=W.HWND
        self.hwnd=self.user.GetAncestor(self.widget.winfo_id(),2)
        self.user.GetForegroundWindow.restype=W.HWND
        if self.user.GetForegroundWindow()!=self.hwnd:
            raise RuntimeError('Click the game window before capturing its mouse.')
        pointer=C.c_ssize_t
        self.proc_type=C.WINFUNCTYPE(pointer,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        self.user.SetWindowLongPtrW.argtypes=[W.HWND,C.c_int,pointer];self.user.SetWindowLongPtrW.restype=pointer
        self.user.CallWindowProcW.argtypes=[pointer,W.HWND,W.UINT,W.WPARAM,W.LPARAM];self.user.CallWindowProcW.restype=pointer
        self.user.GetRawInputData.argtypes=[W.HANDLE,W.UINT,C.c_void_p,C.POINTER(W.UINT),W.UINT]
        self.user.GetRawInputData.restype=W.UINT
        class Device(C.Structure):
            _fields_=[('page',W.USHORT),('usage',W.USHORT),('flags',W.DWORD),('target',W.HWND)]
        self.Device=Device
        self.user.RegisterRawInputDevices.argtypes=[C.POINTER(Device),W.UINT,W.UINT]
        self.user.RegisterRawInputDevices.restype=W.BOOL
        self.user.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)];self.user.GetWindowRect.restype=W.BOOL
        self.user.GetClipCursor.argtypes=[C.POINTER(W.RECT)];self.user.GetClipCursor.restype=W.BOOL
        self.user.ClipCursor.argtypes=[C.POINTER(W.RECT)];self.user.ClipCursor.restype=W.BOOL
        self.user.SetCursorPos.argtypes=[C.c_int,C.c_int];self.user.SetCursorPos.restype=W.BOOL
        def window_proc(hwnd,message,wp,lp):
            if self.active and ((message==0x0006 and (wp&0xFFFF)==0) or (message==0x001C and wp==0) or message==0x0002):
                try:self._release_clip()
                except Exception:pass
            if message==0xff and self.active and self.user.GetForegroundWindow()==self.hwnd:
                try:
                    size=W.UINT()
                    header=8+2*C.sizeof(C.c_void_p)
                    if self.user.GetRawInputData(lp,0x10000003,None,C.byref(size),header)==0 and header+24<=size.value<=4096:
                        data=C.create_string_buffer(size.value)
                        if self.user.GetRawInputData(lp,0x10000003,data,C.byref(size),header)==size.value:
                            raw=data.raw
                            if struct.unpack_from('<I',raw)[0]==0:
                                flags=struct.unpack_from('<H',raw,header)[0]
                                buttons,value=struct.unpack_from('<HH',raw,header+4)
                                device=int.from_bytes(raw[8:8+C.sizeof(C.c_void_p)],'little')
                                dx,dy=self.motion_decoder.delta(device,flags,*struct.unpack_from('<ii',raw,header+12),self.user.GetSystemMetrics)
                                if dx or dy:self.pending.put(('motion',(dx,dy)))
                                # Buttons swapped in Windows for the left hand (metric 23): a real mouse reports the physical ones.
                                swapped=buttons&15 and device and self.user.GetSystemMetrics(23)
                                for mask,number,down in [(1,1,True),(2,1,False),(4,3,True),(8,3,False),(16,2,True),(32,2,False)]:
                                    if buttons&mask:self.pending.put(('button',(4-number if swapped and number!=2 else number,down)))
                                if buttons&0x400:self.pending.put(('wheel',(C.c_short(value).value/120,)))
                except Exception as exc:
                    self.pending.put(('error',(str(exc),)))
            return self.user.CallWindowProcW(self.old_proc,hwnd,message,wp,lp)
        self.callback=self.proc_type(window_proc)
        self.old_proc=self.user.SetWindowLongPtrW(self.hwnd,-4,C.cast(self.callback,C.c_void_p).value)
        if not self.old_proc:raise C.WinError(C.get_last_error())
        try:
            device=Device(1,2,0,self.hwnd) # no INPUTSINK, no global background input
            if not self.user.RegisterRawInputDevices(C.byref(device),1,C.sizeof(Device)):
                raise C.WinError(C.get_last_error())
            previous=W.RECT()
            self.previous_clip=previous if (self.user.GetClipCursor(C.byref(previous)) and _rect_nonempty(previous)) else None
            requested=W.RECT()
            if not self.user.GetWindowRect(self.widget.winfo_id(),C.byref(requested)) or not _rect_nonempty(requested):
                raise C.WinError(C.get_last_error())
            if not self.user.ClipCursor(C.byref(requested)):raise C.WinError(C.get_last_error())
            # Windows silently clamps ClipCursor to desktop bounds; read back the effective rect so release() recognises it.
            applied=W.RECT()
            self.clip=applied if (self.user.GetClipCursor(C.byref(applied)) and _rect_nonempty(applied)) else requested
            _ACTIVE_CLIPS.add(self)
            _center_cursor(self.user,self.clip)
            self.widget.configure(cursor='none');self.active=True
        except Exception:
            self.stop();raise

    def _release_clip(self):
        clip=self.clip
        self.clip=None
        _ACTIVE_CLIPS.discard(self)
        if clip is None or self.user is None:
            return
        previous=self.previous_clip
        self.previous_clip=None
        try:
            actual=W.RECT()
            got=bool(self.user.GetClipCursor(C.byref(actual)))
        except Exception:
            got=False
        if not got or _rect_values(actual)==_rect_values(clip) or _rect_matches_or_contained(actual,clip):
            restored=False
            if _rect_nonempty(previous):
                try:restored=bool(self.user.ClipCursor(C.byref(previous)))
                except Exception:restored=False
            if not restored:
                try:self.user.ClipCursor(None)
                except Exception:pass

    def poll(self):
        # Tk must only be called from its event loop, never inside a ctypes WndProc.
        if self.active and not self.foreground:
            self._release_clip()
        while not self.pending.empty():
            kind,args=self.pending.get()
            if not self.foreground:continue
            if kind=='error':
                self.release()
                if self.error:self.error(*args)
            else:getattr(self,kind)(*args)

    def release(self):
        try:
            self._release_clip()
        finally:
            self.active=False
            while not self.pending.empty():self.pending.get()
            try:self.widget.configure(cursor='crosshair')
            except Exception:pass # the containing Tk window may already be destroyed

    @property
    def foreground(self):
        return self.active and self.user.GetForegroundWindow()==self.hwnd

    def stop(self):
        try:
            self.release()
        finally:
            if self.old_proc is not None:
                old=self.old_proc
                self.old_proc=None
                try:
                    device=self.Device(1,2,1,None) # unregister only this process's device
                    self.user.RegisterRawInputDevices(C.byref(device),1,C.sizeof(self.Device))
                finally:
                    self.user.SetWindowLongPtrW(self.hwnd,-4,old)
