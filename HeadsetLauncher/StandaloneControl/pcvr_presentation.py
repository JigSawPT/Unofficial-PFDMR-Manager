"""A pad may toggle only the native presentation bound to its own connection.

No discovery, window/input calls, capture or event creation occurs here.
The native renderer writes the effective geometry in its existing journal.
"""
import json
from pathlib import Path
import re


def binding(folder):
    if folder is None:
        return None
    folder=Path(folder)
    marker=folder/'pcvr-presentation.json'
    if not marker.exists():
        return None
    if marker.is_symlink() or marker.resolve().parent!=folder.resolve():
        raise ValueError('Presentation binding is outside this connection.')
    value=json.loads(marker.read_bytes())
    token=value.get('native_session')
    if value.get('connection_session')!=folder.name or not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',token):
        raise ValueError('Presentation binding differs from this connection.')
    return token


def signal_event(name):
    import ctypes as c
    from ctypes import wintypes as w
    kernel=c.WinDLL('kernel32',use_last_error=True)
    kernel.OpenEventW.argtypes=[w.DWORD,w.BOOL,w.LPCWSTR];kernel.OpenEventW.restype=w.HANDLE
    kernel.SetEvent.argtypes=[w.HANDLE];kernel.SetEvent.restype=w.BOOL
    kernel.CloseHandle.argtypes=[w.HANDLE];kernel.CloseHandle.restype=w.BOOL
    handle=kernel.OpenEventW(0x0002,False,name) # EVENT_MODIFY_STATE; never create a new event.
    if not handle:raise c.WinError(c.get_last_error())
    try:
        if not kernel.SetEvent(handle):raise c.WinError(c.get_last_error())
    finally:kernel.CloseHandle(handle)


def request_fullscreen(folder,*,signal=signal_event):
    token=binding(folder)
    if token is None:
        return False
    signal('Local\\PFDM.PCVR.'+token+'.fullscreen')
    return True
