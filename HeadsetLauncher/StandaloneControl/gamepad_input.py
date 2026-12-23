"""Opt-in Windows XInput -> GameInput. Import and construction do not read devices.

No keyboard/mouse injection, vibration, driver install or network is used. Device
input is read only after Use gamepad is selected in this process's own window.
"""
import ctypes
from dataclasses import asdict, dataclass, replace
import math
import os

from game_input import Hand

GAMEPAD_HELP = '''Gamepad (Use gamepad / RCtrl+G; off until selected)
Left stick       move                 Right stick      aim selected controller
Back / View      cycle: aim right, move right, aim left, move left
In move mode     right stick moves sideways/up/down; D-pad up/down adjusts reach
D-pad otherwise  right VR stick       LT / RT          left / right trigger
LB / RB          left / right grip    A / B / X / Y    same controller buttons
Start            left Menu            Stick clicks     same left / right stick
RCtrl+Esc turns gamepad off. Losing focus or the pad releases its held inputs.
After connecting or returning, let the sticks, triggers and buttons go to resume.'''

BUTTONS = 0xF3FF  # Reserved XInput button bits have no defined meaning.


@dataclass(frozen=True)
class Reading:
    index: int = 0
    packet: int = 0
    buttons: int = 0
    lt: float = 0.
    rt: float = 0.
    lx: float = 0.
    ly: float = 0.
    rx: float = 0.
    ry: float = 0.

    def neutral(self):
        return not (self.buttons & BUTTONS) and not any((self.lt,self.rt,self.lx,self.ly,self.rx,self.ry))


class _Gamepad(ctypes.Structure):
    _fields_ = [('buttons',ctypes.c_uint16),('lt',ctypes.c_uint8),('rt',ctypes.c_uint8),
                ('lx',ctypes.c_int16),('ly',ctypes.c_int16),('rx',ctypes.c_int16),('ry',ctypes.c_int16)]


class _State(ctypes.Structure):
    _fields_ = [('packet',ctypes.c_uint32),('gamepad',_Gamepad)]


def stick(x,y,deadzone):
    """Radial deadzone and unit-circle normalization, preserving signed axis directions."""
    x=max(-1.,min(1.,x/32767.));y=max(-1.,min(1.,y/32767.))
    length=math.hypot(x,y)
    if length<=deadzone:return 0.,0.
    magnitude=min(1.,(length-deadzone)/(1.-deadzone))
    return x/length*magnitude,y/length*magnitude


def decode_state(index,state):
    """Pure conversion of one actual XINPUT_STATE, shared by the reader and OS proof."""
    p=state.gamepad
    lx,ly=stick(p.lx,p.ly,7849/32767.)
    rx,ry=stick(p.rx,p.ry,8689/32767.)
    trigger=lambda value:0. if value<=30 else (value-30)/225.
    return Reading(index,state.packet,p.buttons & BUTTONS,trigger(p.lt),trigger(p.rt),lx,ly,rx,ry)


class XInputReader:
    """The documented XInputGetState ABI; a connected slot stays selected until disabled."""
    source='Windows XInputGetState'
    def __init__(self):
        if os.name!='nt':raise RuntimeError('Gamepad control requires Windows XInput.')
        self.index=None
        for name in ('xinput1_4.dll','xinput9_1_0.dll'):
            try:
                self.dll=ctypes.WinDLL(os.path.join(os.environ['SystemRoot'],'System32',name))
                self.dll_name=name
                break
            except OSError:continue
        else:raise RuntimeError('Windows XInput is unavailable; mouse and keyboard remain available.')
        self.get_state=self.dll.XInputGetState
        self.get_state.argtypes=[ctypes.c_uint32,ctypes.POINTER(_State)]
        self.get_state.restype=ctypes.c_uint32

    def poll(self):
        for index in range(4) if self.index is None else (self.index,):
            state=_State();code=self.get_state(index,ctypes.byref(state))
            if code==1167:continue  # ERROR_DEVICE_NOT_CONNECTED, not GetLastError.
            if code:raise RuntimeError('XInputGetState failed with error '+str(code)+'.')
            self.index=index
            return decode_state(index,state)
        return None


class GamepadInput:
    """One window's gamepad state, merged through the same GameInput sample as other input."""
    MODES=(('right',False),('right',True),('left',False),('left',True))

    def __init__(self,game,publish,status=lambda text:None,*,reader_factory=None):
        self.game,self.publish,self.status=game,publish,status
        self.reader_factory=reader_factory or XInputReader
        self.reader=None;self.enabled=False;self.armed=False;self.connected=False
        self.mode=0;self.last_buttons=0;self.last=None;self.message='Gamepad off'

    def _message(self,text):
        if text!=self.message:self.message=text;self.status(text)

    def set_enabled(self,enabled):
        enabled=bool(enabled)
        if enabled==self.enabled:return
        if enabled:
            reader=self.reader_factory()  # The only place the Windows DLL is loaded.
            self.reader=reader;self.enabled=True;self.armed=False;self.last_buttons=0
            self._message('Gamepad on · waiting for a connected XInput controller')
        else:
            self.enabled=False;self.reader=None;self.connected=False;self.last=None
            self.suspend();self._message('Gamepad off')

    def suspend(self):
        before=self.game.sample()
        self.game.gamepad=None;self.armed=False;self.last_buttons=0
        if self.game.sample()!=before:self.publish()

    def poll(self,elapsed,*,active=True):
        if not self.enabled:return
        if not active:
            self.suspend();self._message('Gamepad paused · select Motion controllers and focus this window')
            return
        try:reading=self.reader.poll()
        except Exception as error:
            self.set_enabled(False);self._message('Gamepad stopped · '+str(error));return
        self.last=reading;self.connected=reading is not None
        if reading is None:
            self.suspend();self._message('Gamepad disconnected · waiting for the same controller slot');return
        if not self.armed:
            if not reading.neutral():
                self._message('Gamepad '+str(reading.index+1)+' · release sticks, triggers and buttons to resume');return
            self.armed=True
        before=self.game.sample()
        buttons=reading.buttons
        if buttons&0x20 and not self.last_buttons&0x20:self.mode=(self.mode+1)%len(self.MODES)
        self.last_buttons=buttons
        side,moving=self.MODES[self.mode]
        elapsed=max(0.,min(.1,elapsed))
        speed=400. if moving else 90./self.game.sensitivity
        self.game.move_controller(side,reading.rx*speed*elapsed,-reading.ry*speed*elapsed,translate=moving)
        up=float(bool(buttons&1));down=float(bool(buttons&2))
        if moving:
            hand=getattr(self.game,side)
            setattr(self.game,side,replace(hand,z=max(-1.7,min(.2,hand.z+(down-up)*.4*elapsed))))
        left_buttons=(256 if buttons&0x100 else 0)|(4 if buttons&0x4000 else 0)|(8 if buttons&0x8000 else 0)|(16 if buttons&0x10 else 0)|(1024 if buttons&0x40 else 0)
        right_buttons=(512 if buttons&0x200 else 0)|(1 if buttons&0x1000 else 0)|(2 if buttons&0x2000 else 0)|(2048 if buttons&0x80 else 0)
        self.game.gamepad=(Hand(trigger=reading.lt,buttons=left_buttons,sx=reading.lx,sy=reading.ly),
                           Hand(trigger=reading.rt,buttons=right_buttons,sx=float(bool(buttons&8))-float(bool(buttons&4)),sy=0. if moving else up-down))
        self._message('Gamepad '+str(reading.index+1)+' · '+('move ' if moving else 'aim ')+side+' · Back / View changes mode')
        if self.game.sample()!=before:self.publish()

    def describe(self):
        return {'enabled':self.enabled,'connected':self.connected,'armed':self.armed,'status':self.message,
                'source':getattr(self.reader,'source',None),'reader':type(self.reader).__name__ if self.reader else None,
                'dll':getattr(self.reader,'dll_name',None),
                'reading':asdict(self.last) if self.last else None,
                'controller_sample':[asdict(hand) for hand in self.game.sample()]}

    def close(self):
        self.set_enabled(False)
