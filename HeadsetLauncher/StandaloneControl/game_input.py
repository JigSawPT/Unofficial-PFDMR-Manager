"""Window-local keyboard/mouse state -> complete native VR controller samples."""
import copy
from dataclasses import dataclass, replace
import math
import time

# A mouse press counts for at least this long. The controllers are sampled about 60 times a second, and a tap that
# goes down and up between two samples (a touchpad tap, a very quick click) was never sent as a trigger pull.
MIN_PRESS=.06

# On-screen controller buttons shared by the Control window and the PC VR controllers window.
# Each entry: side, button text (function first, key after), and the input the key drives:
# a string is the GameInput key name, an int is the GameInput mouse button.
CONTROLLER_BUTTONS=(
    ('left','Trigger (V)','v'),
    ('left','Grip (Shift)','shift_l'),
    ('left','X (X)','x'),
    ('left','Y (C)','c'),
    ('left','Menu (Tab)','tab'),
    ('left','Stick click (Left Ctrl)','control_l'),
    ('right','Trigger (left click)',1),
    ('right','Grip (F)','f'),
    ('right','A (Space)','space'),
    ('right','B (R)','r'),
)

HEADSET_BUTTONS = CONTROLLER_BUTTONS + (
    ('right','System (N)','n'),
    ('right','Stick click (B)','b'),
    ('left','Stick up (W)','w'),
    ('left','Stick down (S)','s'),
    ('left','Stick left (A)','a'),
    ('left','Stick right (D)','d'),
    ('right','Stick up (I)','i'),
    ('right','Stick down (K)','k'),
    ('right','Stick left (Q)','q'),
    ('right','Stick right (E)','e'),
)

def latin_key(event):
    """The key's name, with a letter key called by its Latin letter whatever the keyboard layout. With a Russian, Greek or Hebrew
    layout Windows names the W key by the letter it types, and no letter key or Right Ctrl shortcut worked. A layout that types Latin
    letters keeps its own (Z and W change places on a French keyboard, as the person sees them printed)."""
    name=event.keysym
    if len(name)==1 and name.isascii():return name
    code=getattr(event,'keycode',0)
    return chr(code).lower() if isinstance(code,int) and 0x41<=code<=0x5A else name


@dataclass(frozen=True)
class Hand:
    yaw: float = 0
    pitch: float = 0
    trigger: float = 0
    buttons: int = 0
    sx: float = 0
    sy: float = 0
    x: float = .15
    y: float = -.15
    z: float = -.35

def dual_command(left, right):
    from session import command
    fields=[]
    for hand in (left,right):
        command(hand.yaw,hand.pitch,hand.trigger,hand.buttons,hand.sx,hand.sy)
        if any(not math.isfinite(v) or abs(v)>2 for v in (hand.x,hand.y,hand.z)):
            raise ValueError('Hand position must be finite and within 2 metres of the head.')
        fields.append(f'{hand.yaw:.6f} {hand.pitch:.6f} {hand.trigger:.6f} {hand.buttons} {hand.sx:.6f} {hand.sy:.6f} {hand.x:.6f} {hand.y:.6f} {hand.z:.6f}')
    return 'duo '+' '.join(fields)

class GameInput:
    def __init__(self, *, headset_buttons=False):
        self.headset_buttons = headset_buttons
        self.keys=set()
        self.left=Hand(x=-.15)
        self.right=Hand()
        self.mouse_buttons=set()
        self.pressed_at={};self.press_until={};self.clock=time.monotonic
        self.sensitivity=.12
        self.grip=False
        self.mouse_hand = 'right'
        self.gamepad=None

    def key(self,key,down):
        key=key.lower()
        if down:
            if key=='f' and key not in self.keys: self.grip=not self.grip
            self.keys.add(key)
        else:self.keys.discard(key)

    def mouse(self,dx,dy):
        target='left' if 'alt_l' in self.keys else self.mouse_hand
        self.move_controller(target,dx,dy,translate='g' in self.keys)

    def move_controller(self,target,dx,dy,*,translate=False):
        """Shared relative pose handler for the mouse and gamepad."""
        if target not in ('left','right'):raise ValueError('Unknown controller side.')
        hand=getattr(self,target)
        if translate:
            setattr(self,target,replace(hand,x=max(-1.8,min(1.8,hand.x+dx*.001)),y=max(-1.8,min(1.8,hand.y-dy*.001))))
            return
        yaw=max(-179,min(179,hand.yaw-dx*self.sensitivity))
        pitch=max(-120,min(120,hand.pitch-dy*self.sensitivity))
        setattr(self,target,replace(hand,yaw=yaw,pitch=pitch))

    def mouse_button(self,number,down):
        """A real mouse button going down or up; a release keeps the press alive until MIN_PRESS has passed.
        Returns the seconds until the release shows in sample(): the caller sends one more sample then."""
        if down:self.mouse_buttons.add(number);self.pressed_at[number]=self.clock();return 0
        self.mouse_buttons.discard(number)
        if number in self.pressed_at:self.press_until[number]=self.pressed_at.pop(number)+MIN_PRESS
        return max(0,self.press_until.get(number,0)-self.clock())

    def pressed(self,number):
        return number in self.mouse_buttons or self.clock()<self.press_until.get(number,0)

    def release(self):
        self.keys.clear();self.mouse_buttons.clear();self.pressed_at.clear();self.press_until.clear();self.grip=False;self.gamepad=None

    def sample(self):
        k=self.keys
        x=float('d' in k)-float('a' in k);y=float('w' in k)-float('s' in k)
        length=max(1,math.hypot(x,y))
        left_buttons=(256 if 'shift_l' in k or 'shift_r' in k else 0)|(4 if 'x' in k else 0)|(8 if 'c' in k else 0)|(1024 if 'control_l' in k else 0)|(16 if 'tab' in k else 0)
        right_buttons=(512 if self.grip or self.pressed(3) else 0)|(1 if 'space' in k else 0)|(2 if 'r' in k else 0)
        if self.headset_buttons:
            right_buttons |= (32 if 'n' in k else 0) | (2048 if 'b' in k else 0)
        left=replace(self.left,trigger=float('v' in k),buttons=left_buttons,sx=x/length,sy=y/length)
        right=replace(self.right,trigger=float(self.pressed(1)),buttons=right_buttons,sx=float('e' in k)-float('q' in k),sy=float('i' in k)-float('k' in k))
        if self.gamepad is not None:
            def merge(hand,pad):
                return replace(hand,trigger=max(hand.trigger,pad.trigger),buttons=hand.buttons|pad.buttons,
                               sx=max(-1.,min(1.,hand.sx+pad.sx)),sy=max(-1.,min(1.,hand.sy+pad.sy)))
            left,right=merge(left,self.gamepad[0]),merge(right,self.gamepad[1])
        return left,right

def hold(game,control,down):
    """The state change of the key or mouse button an on-screen button names (CONTROLLER_BUTTONS)."""
    if isinstance(control,int):(game.mouse_buttons.add if down else game.mouse_buttons.discard)(control)
    else:game.key(control,down)

def pressed_sample(game,control):
    """The complete sample while the control is held, leaving the game's own state unchanged."""
    probe=copy.copy(game);probe.keys=set(game.keys);probe.mouse_buttons=set(game.mouse_buttons)
    hold(probe,control,True)
    return probe.sample()
