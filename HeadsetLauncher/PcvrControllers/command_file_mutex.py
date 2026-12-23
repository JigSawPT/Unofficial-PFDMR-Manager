"""Coordination for a single local command file. No VR APIs/input."""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import os
from pathlib import Path


def name_for(path):
    canonical=os.path.normcase(os.path.abspath(str(Path(path).resolve())))
    return 'Local\\PFDM_CommandFile_'+hashlib.sha256(canonical.encode('utf-16-le')).hexdigest()


class PathMutex:
    def __init__(self,path,timeout_ms=5):
        if not isinstance(timeout_ms,int) or not 0<=timeout_ms<=20:
            raise ValueError('Command mutex wait must be0..20ms.')
        self.name=name_for(path);self.timeout_ms=timeout_ms;self.handle=None;self.owned=False
        self.k=C.WinDLL('kernel32',use_last_error=True)
        for name,args,result in [('CreateMutexW',[C.c_void_p,W.BOOL,W.LPCWSTR],W.HANDLE),
                                 ('WaitForSingleObject',[W.HANDLE,W.DWORD],W.DWORD),
                                 ('ReleaseMutex',[W.HANDLE],W.BOOL),('CloseHandle',[W.HANDLE],W.BOOL)]:
            fn=getattr(self.k,name);fn.argtypes=args;fn.restype=result

    def __enter__(self):
        self.handle=self.k.CreateMutexW(None,False,self.name)
        if not self.handle:raise C.WinError(C.get_last_error())
        result=self.k.WaitForSingleObject(self.handle,self.timeout_ms)
        if result not in (0,0x80):
            self.k.CloseHandle(self.handle);self.handle=None
            if result==0x102:raise TimeoutError('Command-file mutex wait timed out')
            raise C.WinError(C.get_last_error())
        self.owned=True;self.abandoned=result==0x80
        return self

    def __exit__(self,*_):
        if self.owned:
            self.k.ReleaseMutex(self.handle);self.owned=False
        if self.handle:
            self.k.CloseHandle(self.handle);self.handle=None
