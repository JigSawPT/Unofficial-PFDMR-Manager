"""Two-controller mouse/keyboard play window. All controls are window-local."""
import collections
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import queue
import threading
import time
from session import APPS,Session,DEOVR_PACKAGES
from tracking import startup_loss
from game_input import GameInput,Hand,HEADSET_BUTTONS,hold,latin_key,pressed_sample
from gamepad_input import GamepadInput,GAMEPAD_HELP
from android_gamepad import StandaloneGamepad,MODES,VR_MODE,ANDROID_MODE,ANDROID_HELP
from aim_mapping import AimMap
from hover_help import apply_controls,hide_controls
from video_recording import capture_stem
from control_command import ControlCommands,control_of,toggle,plan
import window_theme
from control_layout import enable_monitor_dpi,ControlLayout,ScrollPage,fit_image,fit_note,place_control
from stereo_view import checked_view,canvas_point,canvas_image_point,fit_half_sbs,roll_degrees,straighten,straightened_point,unstraightened_point
from confined_mouse import ConfinedMouse, EscapeChordHook
from following_video import engine_from_options
from simulated_session import CONTROL_LOST
import language

MIRROR_LABELS={'standard':'Standard mirror','clean':'Raw mirror'}
def mirror_label(session_options):
    """The mirror list's text for a session's options: Clean unless the session chose Standard."""
    return MIRROR_LABELS[engine_from_options(session_options)]

HOME = 'com.yvr.spatialhome'
CONTROL_OFF = 'Control is off · Cursor mode or Motion controllers mode switches it on.'
VIEW_STATUS = 'The picture keeps running · Cursor mode or Motion controllers mode switches control on'
VIEW_MODE = 'Mode: mirroring · motion control is off'
# Fixing tracking drops the virtual controllers; the same mode is switched on again by itself. The short
# sentence is shown while it does; the notice that control is off comes back only if the reconnection fails.
RECONNECTING = 'Control from this PC is coming back…'
# The first try is early and the tries are many and close: a failed try already says the Home is restarting (no
# foreground process) and is tried again. That gives the same 20 s of cover for a Home that does restart, and wastes
# none when it does not.
RECONNECT_FIRST_WAIT_MS = 1500
RECONNECT_RETRY_MS = 4000
RECONNECT_TRIES = 6
VIEW_3D_WAIT = 'Changing to 3D · the picture comes back in a few seconds.'
GUEST_TITLE = 'Unofficial PFDMR Manager · Mirror (view only)'
GUEST_VIEW_MODE = 'View only · PC VR'
GUEST_VIEW_STATUS = 'View only while PC VR Direct is connected · stopping this window leaves PC VR running.'
GUEST_STOP_LABEL = 'Stop mirroring'
GUEST_TIP = 'Tip: View only · 2D/3D, Fullscreen (RCtrl+F), Screenshot (RCtrl+S) · Stop leaves PC VR running'


def guest_mode_label(guest_mirror):
    """Mode line for a view-only guest mirror beside PC VR Direct."""
    name = (guest_mirror or {}).get('host_backend_name')
    return f'View only · {name}' if name else GUEST_VIEW_MODE


def release_on_escape(captured, chord_edge):
    """Release the captured mouse when Right Ctrl and Esc are both down.

    The KeyPress path needs Tk to report Control_R: a
    keybd_event chord, with the control window in front and the extended key
    flag set, left the clip in place. The keyboard state is the same signal
    the PC VR pad already uses.
    """
    return bool(captured) and bool(chord_edge)
CURSOR_NEEDS_HOME = 'Cursor mode is available in Home · press the "Home" button (RCtrl+H), then the "Cursor mode" button'

def home_qe_labels(turn_in_home):
    """Button text and hover help for Q / E: view turn in Home (controllers mode), right stick in immersive apps."""
    if turn_in_home:
        return {
            'q': ('Turn left (Q)', 'Turns the headset view left while in Home. Hold Q to keep turning.'),
            'e': ('Turn right (E)', 'Turns the headset view right while in Home. Hold E to keep turning.'),
        }
    return {
        'q': ('Stick left (Q)', 'Moves the right stick left for one press. Key: Q.'),
        'e': ('Stick right (E)', 'Moves the right stick right for one press. Key: E.'),
    }

class WheelRoute:
    """How the mouse wheel reaches a 2D app's window: Android's scroll, or a short drag for an app that ignores it (the
    App Store, the Manager's headset app). One still picture is no
    proof (the end of a list, a slow app), so an app switches to the drag only after MISSES wheels in a row left the
    picture still, and it tries the scroll again after RETRY wheels, so no app stays on the drag for good. Until then a
    still picture is made up with a drag at once, so the wheel scrolls the App Store from the first notch."""
    STILL=1.5  # mean change of a 16x16 grey picture 0.4 s after the wheel
    MISSES=2
    RETRY=20

    def __init__(self):
        self.misses={};self.drag={}

    def use_drag(self,package):
        """True while the app is on the drag; every RETRY-th wheel goes back to the scroll to look again."""
        left=self.drag.get(package)
        if left is None:return False
        if left<=1:del self.drag[package];return False
        self.drag[package]=left-1;return True

    def observed(self,package,changed):
        """After a scroll: True when the picture stayed still (the caller drags now to make it up)."""
        if changed>=self.STILL:
            self.misses.pop(package,None);return False
        self.misses[package]=self.misses.get(package,0)+1
        if self.misses[package]>=self.MISSES:
            del self.misses[package];self.drag[package]=self.RETRY
        return True


class WheelDrag:
    """The wheel as a finger drag, one finger at a time. Each notch started its own drag
    in its own thread, so with a quick wheel the "up" of one drag landed on the "down" of the next, which the headset takes for
    a tap, and the game under the mouse opened by itself. Notches that arrive during a drag now go into the next one. A drag
    ends with a cancelled touch: at the top of its list the App Store took one notch up, let go, for a tap as well."""
    STEP=.12     # of the window's height for one notch
    MOST=.45     # of the height in one drag

    def __init__(self,sleep=time.sleep,start=None):
        self.sleep=sleep
        self.start=start or (lambda work:threading.Thread(target=work,daemon=True).start())
        self.lock=threading.Lock();self.waiting=None;self.running=False

    def add(self,stream,point,delta):
        with self.lock:
            left=self.waiting[2] if self.waiting and self.waiting[0] is stream else 0
            self.waiting=(stream,point,left+delta)
            if self.running:return
            self.running=True
        self.start(self.run)

    def run(self):
        while True:
            with self.lock:
                job,self.waiting=self.waiting,None
                if job is None or not job[2]:
                    self.running=False;return
                stream,point,delta=job;most=120*self.MOST/self.STEP
                now=max(-most,min(most,delta))
                if now!=delta:self.waiting=(stream,point,delta-now)
            try:self.drag(stream,point,now)
            except OSError:
                with self.lock:self.waiting=None;self.running=False
                return

    def drag(self,stream,point,delta):
        x,y=point;height=max(1,int(getattr(stream,'height',0) or 1))
        dy=delta/120*self.STEP*height     # wheel down (delta < 0): the finger goes up and the list moves down
        stream.pointer('down',x,y)
        try:
            for step in range(1,6):
                self.sleep(.016);stream.pointer('move',x,max(0,min(height-1,y+dy*step/5)))
            self.sleep(.016)
        finally:stream.pointer('cancel',x,max(0,min(height-1,y+dy)))


def keyless(text):
    """A label without its key in brackets, for Cursor mode, where every key types into the headset.
    Labels such as "Turn left (Q)" and "Mouse turns the view (M)" would promise keys that type letters there.
    The buttons still work with a click, and Right Ctrl shortcuts work in every mode and keep theirs."""
    head,sep,tail=text.rstrip().rpartition('(')
    if not sep or not tail.endswith(')') or tail.startswith('RCtrl'):return text
    return head.rstrip()

def view_status(session):
    warning=session.report.get('home_tracking_preparation',{}).get('warning')
    return VIEW_STATUS+(' · '+warning if warning else '')

def sync_startup_tracking_lost(session, state):
    """Sync startup tracking loss onto both LiveSession and window state so SLAM recovery clears the banner."""
    if session is None or state.get('tracking_lost'):
        return False
    report = getattr(session, 'report', None) or {}
    lost_at_start = (report.get('home_tracking_preparation') or {}).get('tracking_loss') == 'yes'
    already_lost = bool(getattr(session, 'tracking_lost', False))
    prepared = report.get('home_tracking_preparation') or {}
    if not (lost_at_start or already_lost):
        return False
    events = report.get('tracking_loss_events') or []
    if not already_lost and any(e.get('lost') is False for e in events):
        return False
    if not already_lost and hasattr(session, '_set_tracking_lost'):
        reason, since = startup_loss(prepared)
        session._set_tracking_lost(True, reason, notify=False, **({} if since is None else {'since': since}))
    state['tracking_lost'] = True
    return True

def ended_text(message, had_picture):
    """The words over the picture when the session failed: a frozen last picture alone did not say it had ended."""
    return ('The session ended. ' if had_picture else '')+str(message)

def lost_notice_text(reason):
    """Distinguish physical takeover, docking, headset sleep and tracking repair while the picture stays on."""
    if str(reason or '').startswith('Controller charging'):
        return 'Controller charging interrupted control\nPress the "Motion controllers mode" or "Cursor mode" button to take control again'
    if str(reason or '').startswith('Fixing tracking'):
        return 'Fixing tracking switched control off\nPress the "Motion controllers mode" or "Cursor mode" button to take control again'
    if str(reason or '').startswith('The headset went to sleep'):
        return 'The headset went to sleep\nWake it if needed. Press the "Motion controllers mode" or "Cursor mode" button to resume.'
    return 'A controller was switched on\nControl from this PC is off · switch it off to take control again'

def tracking_banner_message(state, *, failed=False):
    """The amber Lost Tracking banner's words for the window state, or None while it is hidden."""
    if failed or (state.get('tracking_repair_failed') and state.get('tracking_lost')):
        return 'Headset lost tracking · press the "Fix tracking" button'
    if not state.get('tracking_lost') or state.get('closing'):
        return None
    # The banner does not depend on what the window is doing (preparing controls, input paused, reconnecting): a
    # confirmed loss is always said. While the repair is about to run or running, say that instead of
    # asking the person to press the button.
    if state.get('tracking_repairing'):
        return 'Fixing lost tracking…'
    if state.get('tracking_auto_pending'):
        return 'Headset lost tracking · trying to fix it by itself…'
    if state.get('window_video') is not None:
        return 'Headset lost tracking · 2D windows pause until tracking returns'
    return 'Headset lost tracking · press the "Fix tracking" button'

def battery_band(reading):
    """The percent for the band round the picture, or None: only on this PC's USB port and under 40 %."""
    return reading['percent'] if reading.get('pc_usb') and reading['percent'] < 40 else None

def battery_band_text(percent):
    return 'Headset battery '+str(percent)+' % on this PC\'s USB port: put it on its charger. Below 25 % the session stops.'

def observation_hint(package,simulated):
    if package in DEOVR_PACKAGES:
        if simulated:
            return 'Virtual controllers · DeoVR can also use a physical controller'
        return 'EXPERIMENTAL · DeoVR with the physical right controller connected and awake'
    return '' if simulated else 'App control under observation'

def live_control_details(app, package, *, simulated=False, session=None):
    physical = (app == 'observe' and package in DEOVR_PACKAGES and not simulated)
    if getattr(session, 'bridge_route', False):return {}
    if getattr(session, 'native_route', False) and session.active_package:
        # One backend serves both places; the launcher text follows the current one.
        return {} if session.active_package == HOME else dict(experimental=True, control_label=session.experimental_label)
    if session is not None:
        physical = session.report.get('input_method') == 'experimental-deovr-physical-committed-payloads'
    if physical:
        return dict(experimental=True, control_label='DeoVR experimental · physical controllers connected')
    if app == 'observe':
        label = 'Virtual controllers' if getattr(session, 'both', False) else 'Virtual right controller'
        return dict(experimental=bool(simulated), control_label=label if simulated else 'App control under observation')
    return {}

def _digital_inputs(sample):
    active=set()
    for side,hand in enumerate(sample):
        if hand.trigger>=.5:active.add((side,'trigger'))
        buttons=int(hand.buttons)
        bit=1
        while buttons>=bit:
            if buttons&bit:active.add((side,bit))
            bit<<=1
    return active

def _apply_digital_holds(sample,holds):
    if not holds:return sample
    hands=list(sample)
    for side,which in holds:
        hand=hands[side]
        if which=='trigger':
            if hand.trigger<1.0:hands[side]=replace(hand,trigger=1.0)
        elif not (int(hand.buttons)&which):
            hands[side]=replace(hand,buttons=int(hand.buttons)|which)
    return tuple(hands)

def _clear_digital_inputs(sample,keys):
    if not keys:return sample
    hands=list(sample)
    for side,which in keys:
        hand=hands[side]
        if which=='trigger':
            if hand.trigger:hands[side]=replace(hand,trigger=0)
        elif int(hand.buttons)&which:
            hands[side]=replace(hand,buttons=int(hand.buttons)&~which)
    return tuple(hands)

def _changed_edge_keys(prev,curr):
    if prev is None:
        changed=_digital_inputs(curr)
        for side,hand in enumerate(curr):
            if (hand.sx,hand.sy)!=(0,0):changed.add((side,'stick'))
        return changed
    changed=_digital_inputs(prev)^_digital_inputs(curr)
    for side,(a,b) in enumerate(zip(prev,curr)):
        if (a.sx,a.sy)!=(b.sx,b.sy):changed.add((side,'stick'))
    return changed

class InputSender:
    AIM_HOVER_SECONDS=.0 if False else 2.2
    AIM_MIN_HOLD_SECONDS=.18
    PULSE_HOLD_SECONDS=.18
    def __init__(self, session, error):
        self.session,self.error=session,error
        self.pending=collections.deque();self.condition=threading.Condition();self.closed=False
        self.last=None;self.desired=None;self.base=None;self.interrupted=False
        self.epoch=0;self.aim_held=False
        self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()

    @staticmethod
    def edges(sample):return tuple((h.buttons,h.trigger,h.sx,h.sy) for h in sample)

    def _min_hold_seconds(self):
        raw=getattr(self.session,'min_input_hold_seconds',0.0)
        return float(raw) if isinstance(raw,(int,float)) and not isinstance(raw,bool) and raw>0 else 0.0

    def _min_edge_gap_seconds(self):
        raw=getattr(self.session,'min_edge_gap_seconds',None)
        return .035 if raw is None else max(0.0,float(raw))

    def submit(self,sample,view=None):
        with self.condition:
            if self.closed or self.interrupted:return
            self.base=sample
            packet=(sample,view,getattr(self.session,'input_generation',0),'state',self.epoch)
            if packet==self.desired:return
            self.desired=packet
            if self.pending and self.pending[-1][3]=='state' and self.edges(self.pending[-1][0])==self.edges(sample):self.pending[-1]=packet
            else:self.pending.append(packet)
            self.condition.notify()

    def pulse(self,pressed,fallback_release=None,*,hold_seconds=None):
        """Send a pressed sample, hold for hold_seconds AFTER delivery, then send the latest base state."""
        with self.condition:
            if self.closed or self.interrupted:return
            duration=(self._min_hold_seconds() or self.PULSE_HOLD_SECONDS) if hold_seconds is None else hold_seconds
            self.pending.append((pressed,(fallback_release,duration),getattr(self.session,'input_generation',0),'pulse',self.epoch))
            self.desired=None;self.condition.notify()

    def click_at_pose(self,sample,side='right'):
        if side not in ('left','right'):raise ValueError('Unknown controller side.')
        with self.condition:
            if self.closed or self.interrupted:return
            self.aim_held=False
            self.pending.append((sample,None,getattr(self.session,'input_generation',0),'click-'+side,self.epoch))
            self.desired=None;self.condition.notify()

    def start_aim_press(self,sample,side='right'):
        if side not in ('left','right'):raise ValueError('Unknown controller side.')
        with self.condition:
            if self.closed or self.interrupted:return
            self.aim_held=True
            self.pending.append((sample,None,getattr(self.session,'input_generation',0),'aim-press-'+side,self.epoch))
            self.desired=None;self.condition.notify()

    def release_aim_press(self):
        with self.condition:
            if not self.aim_held:return
            self.aim_held=False;self.condition.notify()

    def _run(self):
        last_sent=0.0
        last_send_started=0.0
        last_input_edge_started={}
        hold_until={}
        long_edges={}
        long_ready_at={}
        user_active=set()
        last_user_sample=None
        last_user_view=None
        last_sent_view=None
        hold_generation=None
        active_epoch=self.epoch

        def clear_holds():
            nonlocal last_user_sample,last_user_view,last_sent_view,hold_generation
            hold_until.clear();long_edges.clear();long_ready_at.clear()
            user_active.clear();last_input_edge_started.clear()
            last_user_sample=None;last_user_view=None;last_sent_view=None;hold_generation=None

        def send_wire(wire_sample,view,generation,epoch):
            nonlocal last_sent,last_send_started,last_sent_view
            changed=_changed_edge_keys(self.last,wire_sample)
            if self.last is not None and changed:
                now=time.monotonic()
                edge_gap=self._min_edge_gap_seconds()
                gap=max((edge_gap-(now-last_input_edge_started[k]) for k in changed if k in last_input_edge_started),default=0.0)
                if gap>0:time.sleep(gap)
            if self.closed or epoch!=self.epoch or generation!=getattr(self.session,'input_generation',0):
                return False
            started=time.monotonic()
            if view is None:self.session.send_game(*wire_sample)
            else:self.session.send_game(*wire_sample,view=view)
            self.last=wire_sample;last_send_started=started;last_sent=time.monotonic();last_sent_view=view
            for k in changed:last_input_edge_started[k]=started
            return True

        def send_long(sample,view,generation,epoch):
            # Each digital input has its own queue. A long A tap can delay the next
            # A tap, while new poses and other buttons still go through immediately.
            now=time.monotonic()
            on_wire=_digital_inputs(self.last) if self.last is not None else set()
            due={key:edges[0] for key,edges in long_edges.items() if long_ready_at.get(key,0)<=now}
            pressed={key for key,(down,_) in due.items() if down}
            deferred=long_edges.keys()-due.keys()
            held=pressed|(on_wire&deferred)
            suppressed=long_edges.keys()-held
            wire=_apply_digital_holds(_clear_digital_inputs(sample,suppressed),held-_digital_inputs(sample))
            if self.last is None or wire!=self.last or view!=last_sent_view:
                if not send_wire(wire,view,generation,epoch):return
            # Start the interval after the publisher acknowledges the edge.
            now=time.monotonic()
            for key,(_,duration) in due.items():
                long_ready_at[key]=now+duration
                edges=long_edges[key]
                edges.popleft()
                if not edges:del long_edges[key]

        while True:
            with self.condition:
                if self.closed:return
                if active_epoch!=self.epoch:
                    active_epoch=self.epoch;clear_holds()
                if not self.pending or (long_edges and self.pending[0][3]!='state'):
                    if long_edges and last_user_sample is not None:
                        if hold_generation!=getattr(self.session,'input_generation',0):
                            clear_holds();continue
                        remaining=min(long_ready_at.get(key,0) for key in long_edges)-time.monotonic()
                        if remaining>0:
                            self.condition.wait(timeout=remaining);continue
                        sample,view,generation,kind,epoch=last_user_sample,last_user_view,hold_generation,'long-edge',active_epoch
                    elif hold_until and last_user_sample is not None:
                        if hold_generation!=getattr(self.session,'input_generation',0):
                            clear_holds();continue
                        remaining=min(hold_until.values())-time.monotonic()
                        if remaining>0:
                            self.condition.wait(timeout=remaining);continue
                        sample,view,generation,kind,epoch=last_user_sample,last_user_view,hold_generation,'hold-release',active_epoch
                    else:
                        self.condition.wait_for(lambda:self.pending or self.closed)
                        if self.closed:return
                        continue
                else:
                    sample,view,generation,kind,epoch=self.pending.popleft()
            try:
                if epoch!=self.epoch or generation!=getattr(self.session,'input_generation',0):
                    if hold_generation is not None:clear_holds()
                    continue
                if kind=='long-edge':
                    send_long(sample,view,generation,epoch)
                    continue
                if kind=='hold-release':
                    now=time.monotonic()
                    for key in [k for k,deadline in hold_until.items() if deadline<=now]:
                        del hold_until[key]
                    wire_sample=_apply_digital_holds(sample,hold_until)
                    if self.last is None or wire_sample!=self.last:
                        send_wire(wire_sample,view,generation,epoch)
                    continue
                if kind=='pulse':
                    clear_holds()
                    fallback_release,duration=view
                    self.session.send_game(*sample)
                    self.last=sample;last_sent=time.monotonic()
                    with self.condition:
                        self.condition.wait_for(lambda:self.closed or epoch!=self.epoch,timeout=duration)
                        release_sample=self.base if self.base is not None else fallback_release
                    if self.closed or epoch!=self.epoch or generation!=getattr(self.session,'input_generation',0):continue
                    if release_sample is None:
                        release_sample=tuple(replace(h,trigger=0,buttons=0,sx=0,sy=0) for h in sample)
                    self.session.send_game(*release_sample)
                    self.last=release_sample;last_sent=time.monotonic()
                    user_active.clear();user_active.update(_digital_inputs(release_sample));continue
                if kind in ('click-left','click-right','aim-press-left','aim-press-right'):
                    clear_holds()
                    neutral=tuple(replace(h,trigger=0,buttons=0,sx=0,sy=0) for h in sample)
                    self.session.send_game(*neutral)
                    # The Wolvic pointer-enter trace measured up to 1.92 s from
                    # the native pose acknowledgement to the actual UI hover.
                    # Preserve pose through that interval, not just one frame.
                    # Cancellation discards the click instead of replaying it.
                    with self.condition:
                        self.condition.wait_for(lambda:self.closed or epoch!=self.epoch,timeout=self.AIM_HOVER_SECONDS)
                    if self.closed or epoch!=self.epoch or generation!=getattr(self.session,'input_generation',0):continue
                    pressed=list(neutral)
                    hand=0 if kind.endswith('-left') else 1
                    pressed[hand]=replace(pressed[hand],trigger=1)
                    self.session.send_game(*pressed)
                    pressed_at=time.monotonic()
                    if kind.startswith('aim-press-'):
                        with self.condition:
                            self.condition.wait_for(lambda:not self.aim_held or self.closed or epoch!=self.epoch)
                    remaining=self.AIM_MIN_HOLD_SECONDS-(time.monotonic()-pressed_at)
                    if remaining>0 and not self.closed and epoch==self.epoch:
                        with self.condition:
                            self.condition.wait_for(lambda:self.closed or epoch!=self.epoch,timeout=remaining)
                    self.session.send_game(*neutral)
                    self.last=neutral;last_sent=time.monotonic();continue
                hold_s=self._min_hold_seconds()
                if hold_generation is not None and hold_generation!=generation:
                    clear_holds()
                now=time.monotonic()
                if (getattr(self.session,'button_press_mode',None)=='long' or long_edges
                        or any(deadline>now for deadline in long_ready_at.values())):
                    gap=self._min_edge_gap_seconds()
                    next_user=_digital_inputs(sample)
                    for key,deadline in hold_until.items():
                        long_ready_at[key]=deadline
                        if key not in user_active:
                            long_edges.setdefault(key,collections.deque()).append((False,gap))
                    hold_until.clear()
                    for key in next_user^user_active:
                        down=key in next_user
                        long_edges.setdefault(key,collections.deque()).append((down,hold_s if down else gap))
                    user_active=next_user
                    last_user_sample,last_user_view,hold_generation=sample,view,generation
                    send_long(sample,view,generation,epoch)
                    continue
                long_ready_at.clear()
                if hold_s<=0:
                    if hold_until:clear_holds()
                    send_wire(sample,view,generation,epoch)
                    continue
                last_user_sample,last_user_view,hold_generation=sample,view,generation
                for key in [k for k,deadline in hold_until.items() if deadline<=now]:
                    del hold_until[key]
                next_user=_digital_inputs(sample)
                wire_now=_digital_inputs(self.last) if self.last is not None else set()
                # Rapid tap of a button still active on the wire after user release (whether its
                # synthetic tail is still running or just expired before hold-release sent 0):
                # emit a clean 0 edge first so the next press always produces a fresh rising edge.
                re_pressed={k for k in (next_user-user_active) if k in wire_now}
                if re_pressed:
                    for key in re_pressed:hold_until.pop(key,None)
                    cut_sample=_apply_digital_holds(_clear_digital_inputs(sample,re_pressed),hold_until)
                    if not send_wire(cut_sample,view,generation,epoch):continue
                    now=time.monotonic()
                    for key in [k for k,deadline in hold_until.items() if deadline<=now]:
                        del hold_until[key]
                    wire_now=_digital_inputs(self.last)
                rising=(next_user-user_active)|(next_user-wire_now)
                wire_sample=_apply_digital_holds(sample,hold_until)
                user_active.clear();user_active.update(next_user)
                if self.last is None or wire_sample!=self.last or view!=last_sent_view:
                    if send_wire(wire_sample,view,generation,epoch):
                        for key in rising:hold_until[key]=last_send_started+hold_s
            except Exception as exc:
                clear_holds()
                with self.condition:self.pending.clear();self.desired=None;self.interrupted=True
                neutral=tuple(replace(hand,trigger=0,buttons=0,sx=0,sy=0) for hand in sample)
                try:
                    if view is None:self.session.send_game(*neutral)
                    else:self.session.send_game(*neutral,view=view)
                    self.last=neutral
                    self.error(str(exc)+' · held inputs released')
                except Exception as release_error:
                    self.error(str(exc)+' · release unconfirmed: '+str(release_error))

    def resume(self):
        with self.condition:self.interrupted=False;self.desired=None

    def discard_pending(self):
        with self.condition:self.epoch+=1;self.aim_held=False;self.pending.clear();self.desired=None;self.base=None;self.last=None;self.condition.notify()

    def stop(self):
        with self.condition:self.closed=True;self.pending.clear();self.condition.notify()
        self.thread.join(timeout=4)

# The Keys table. Every shortcut names the on-screen button that does the same thing.
SHORTCUTS=(('Left click','right trigger','Trigger (left click)'),
           ('V','left trigger','Trigger (V)'),
           ('F / right click','right grip (F toggles)','Grip (F)'),
           ('Shift','left grip','Grip (Shift)'),
           ('Space','A','A (Space)'),
           ('X','X','X (X)'),
           ('R','B','B (R)'),
           ('C','Y','Y (C)'),
           ('Tab','left menu button','Menu (Tab)'),
           ('H','select mouse hand','Mouse hand: Right (H)'),
           ('N','right system button','System (N)'),
           ('B','right stick click','Stick click (B)'),
           ('Left Ctrl','left stick click','Stick click (Left Ctrl)'),
           ('Z','controllers back to the centre','Reset controllers (Z)'),
           ('M','mouse turns the view','Mouse turns the view (M)'),
           ('Home','view back to the front','Reset mouse/keyboard view (Home)'),
           ('RCtrl+S','save image','Screenshot (RCtrl+S)'),
           ('RCtrl+F','fullscreen or previous window','Fullscreen (RCtrl+F)'),
           ('RCtrl+P','show or hide performance','PERFORMANCE (RCtrl+P)'),
           ('RCtrl+L','log performance to CSV on or off','Log performance to CSV (RCtrl+L)'),
           ('RCtrl+H','Home in the headset','Home (RCtrl+H)'),
           ('RCtrl+G','enable gamepad','Use gamepad (RCtrl+G)'),
           ('RCtrl+Esc','give the mouse back','Release mouse (RCtrl+Esc)'))
# Right Ctrl + letter -> window command; and the names the private test and Sandbox channels use for the same commands.
KEYCODE_COPY=278  # Android's Copy key
HOT_KEYS={'f':'fullscreen','p':'performance','l':'csv','g':'gamepad','s':'screenshot','h':'home','escape':'release'}
CHANNEL_COMMANDS={'Escape':'release','F11':'fullscreen','F7':'performance','F9':'gamepad','F12':'screenshot','F10':'record','F1':'home'}
def window_has_focus(window):
    """True when focus is in this Tk window or one of its Tcl-internal popdowns (e.g. a Combobox dropdown)."""
    try:
        return window.focus_displayof() is not None
    except KeyError:
        return True

def wake_window(thread_id):
    # Tcl 8.6.15, win/tclWinNotify.c:471-476. A repaint can disappear between
    # PeekMessage and GetMessage. The latter has no timeout, even with after(5)
    # pending. WM_NULL releases that wait without input or a cross-thread Tk call.
    import ctypes
    ctypes.windll.user32.PostThreadMessageW(thread_id, 0, 0, 0)


def native_stack(stream):
    """Optional diagnostic on Windows. Use only a debugger explicitly selected by the operator."""
    import subprocess
    spy = os.environ.get('PFDM_PY_SPY', '')
    if os.name != 'nt' or not Path(spy).is_absolute():
        return
    try:
        stream.flush()
        subprocess.run([spy, 'dump', '--native', '--pid', str(os.getpid())],
                       stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        stream.write('Native stack unavailable: ' + str(exc) + '\n')


WAKE_SECONDS = .1
STALL_SECONDS = 2


def watch_stalls(state, run_folder, finished, thread_id):
    import faulthandler
    import workarounds
    wake = os.name == 'nt' and workarounds.enabled('control_window_wake')
    path = run_folder / 'stall-stacks.txt' if run_folder else None
    woken = dumped = None
    stopped = False
    while not stopped:
        stopped = finished.wait(WAKE_SECONDS if wake else 1)
        last = state['last_tick']
        elapsed = time.monotonic() - last
        if wake and not stopped and elapsed >= WAKE_SECONDS and last != woken:
            wake_window(thread_id)
            woken = last
        if path:
            try:
                # The first tick back knows the exact gap, even if the whole
                # recovery fell between polls. The next poll can be a second later.
                gap = state.pop('stall_over', None)
                if gap:
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(f'stall over at {gap[0]} after {gap[1]:.3f} s in all\n')
                if not stopped and elapsed >= STALL_SECONDS and last != dumped:
                    dumped = last
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(f'stall at {time.time()} after {elapsed:.1f} s\n')
                        stream.flush()
                        faulthandler.dump_traceback(file=stream, all_threads=True)
                        native_stack(stream)
                        stream.write('windows: ' + stall_native_hints(state.get('hwnd')) + '\n')
            except (OSError, ValueError):
                pass


def stall_native_hints(hwnd):
    """Record foreground, buttons and Tk's mouse capture without calling back into the stuck window."""
    import sys
    if sys.platform != 'win32':return 'not Windows'
    try:
        import ctypes
        from ctypes import wintypes
        user32=ctypes.windll.user32
        user32.GetForegroundWindow.restype=wintypes.HWND
        # GetCapture() would only report capture by the watchdog's own thread.
        class GuiInfo(ctypes.Structure):
            _fields_=[('size',wintypes.DWORD),('flags',wintypes.DWORD),
                      ('active',wintypes.HWND),('focus',wintypes.HWND),('capture',wintypes.HWND),
                      ('menu',wintypes.HWND),('move',wintypes.HWND),('caret',wintypes.HWND),('rect',wintypes.RECT)]
        info=GuiInfo(size=ctypes.sizeof(GuiInfo))
        tid=user32.GetWindowThreadProcessId(wintypes.HWND(hwnd),None) if hwnd else None
        captured=bool(info.capture) if tid and user32.GetGUIThreadInfo(tid,ctypes.byref(info)) else None
        front=user32.GetForegroundWindow()
        pid=wintypes.DWORD(0);user32.GetWindowThreadProcessId(front,ctypes.byref(pid))
        # GetWindowText on our own window sends WM_GETTEXT to the stalled thread.
        title=ctypes.create_unicode_buffer(120)
        if pid.value!=os.getpid():user32.GetWindowTextW(front,title,120)
        buttons=''.join(name for name,key in (('L',1),('R',2),('M',4)) if user32.GetAsyncKeyState(key)&0x8000)
        hung=bool(user32.IsHungAppWindow(wintypes.HWND(hwnd))) if hwnd else None
        return 'hung=%s front=%r pid=%s mine=%s buttons=%s capture=%s'%(hung,title.value,pid.value,pid.value==os.getpid(),buttons or '-',captured)
    except Exception as exc:
        return 'unreadable: '+str(exc)

# Keys sent to a chosen 2D app window as Android key codes.
WINDOW_KEYS={'Return':66,'KP_Enter':66,'BackSpace':67,'Delete':112,'Tab':61,'Escape':111,'Up':19,'Down':20,'Left':21,'Right':22,
             'Home':122,'End':123,'Prior':92,'Next':93,'space':62}
def window_command(event,down,state,private=False):
    """The window command a key event asks for: 'modifier' for Right Ctrl itself, a name from HOT_KEYS, or None.
    Window commands are Right Ctrl + a letter: the function keys clash with games and other
    programs, and Ctrl, Alt and Shift on the left are controller keys here. The private test and Sandbox channels keep
    their own command names, which no keyboard sends."""
    if event.keysym=='Control_R':state['rctrl']=down;return 'modifier'
    if private and event.keysym in CHANNEL_COMMANDS:return CHANNEL_COMMANDS[event.keysym]
    letter=latin_key(event).lower()
    if state.get('rctrl') or state.get('hot_down')==letter:
        name=HOT_KEYS.get(letter)
        if name:state['hot_down']=letter if down else None;return name
    return None
# Continuous movement of the captured mouse and keyboard: held keys, no buttons.
MOVEMENT=(('Mouse','aim the selected controller (H: switch hand; Alt: aim left; G: move)'),
          ('Middle mouse','look around'),
          ('W A S D / Q E','move / turn'),
          ('Wheel or U / O','controller nearer or farther'),
          ('I / K  J / L','controller higher or lower / left or right'))
def keys_table_text():
    cells=[f'{key:<17}{what:<32}' for key,what,_ in SHORTCUTS]
    rows=['Shortcuts (each also has a button)']+[(cells[i]+'   '+(cells[i+1] if i+1<len(cells) else '')).rstrip() for i in range(0,len(cells),2)]
    return '\n'.join(rows+['','Movement while the mouse is captured']+[f'{key:<17}{what}' for key,what in MOVEMENT]+['',GAMEPAD_HELP])
KEYS=keys_table_text()+'\n\n'+ANDROID_HELP

def showing_shutdown(state, cancelled):
    # During a switch the stop request cancels preparation before the close worker starts.
    return bool(state.get('stopping') or (cancelled and (state['busy'] or state['switching'])))


def preparing_control(initial_mode, state):
    session = state['session']
    if initial_mode not in ('cursor', 'controllers') or state['closing'] or state['failure']:
        return False
    if session is not None and session.closed:
        return False
    return bool(state['busy'] or state['initial_cursor'] or state['switching']
                or getattr(session, 'mode_changing', False))


def place_exit_notice(note,y):
    if not note.winfo_manager() or str(note.place_info().get('y'))!=str(y):
        note.place(relx=.5,y=y,anchor='n')


def raw_black_hint(video):
    # Changing input can leave the very same Raw stream black.
    if getattr(video,'black_explained',False) and video.engine=='clean':
        from following_video import BLACK_EXPLAINED
        if video.notice and video.notice[0]==BLACK_EXPLAINED:
            return BLACK_EXPLAINED
    return ''


def control_hint(cursor,video,*,sandbox=False):
    return raw_black_hint(video) or ('Cursor · move and click in the image' if cursor else
                                     'Motion controllers · Move the mouse in the image to aim' if sandbox else
                                     'Motion controllers · Capture mouse moves the hand')


def start_hint(label,*,sandbox,cursor=False):
    if sandbox:
        return control_hint(cursor,None,sandbox=True)
    return (label+' · Capture mouse to aim; click selects; R presses controller B; RCtrl+Esc releases'
            if label else 'Ready · Capture mouse enables WASD and aiming · RCtrl+Esc releases input')


def release_hint(*,sandbox,session=None):
    if session is not None:
        control=control_of(session)
        if control=='view':return view_status(session)
        if control=='cursor':return control_hint(True,None)
    return ('Move the mouse in the image to aim · RCtrl+Esc releases input' if sandbox else
            'Mouse released · Capture mouse aims again · the session stays on')


def raw_picture_notice(question,video,app_window,left_hidden):
    if app_window:return ''
    if getattr(video,'asleep_said',False) and not question:
        from following_video import ASLEEP_NOTICE
        return ASLEEP_NOTICE
    passing=getattr(video,'on_picture',None)
    if passing and not question and time.monotonic()<passing[1]:return passing[0]
    if getattr(video,'engine',None)!='clean':return ''
    if not question:return raw_black_hint(video) if left_hidden else ''
    if question.get('kind')!='exit':return ''
    answer=('Open the left panel and choose Exit or Continue.' if left_hidden else
            'Choose Exit or Continue in the left panel.')
    return 'The headset is asking whether to exit.\nThe Raw mirror can go black during this question.\n'+answer


def closable_window_app(package):
    """True for a 2D app window the control window may close (force-stop and its leftover task): never the Home."""
    return bool(package) and package not in (HOME,'com.yvr.main')

def gamepad_pauses_on_release(gamepad,session,*,closing=False):
    """True when releasing the mouse (a click elsewhere, focus lost) only pauses the gamepad: it is on, in the VR mode
    (its poll pauses without the focus), and the session goes on. Otherwise it is switched off and unticked."""
    return bool(gamepad is not None and gamepad.enabled and gamepad.mode==VR_MODE and not closing
                and session is not None and not getattr(session,'closed',False))

def gamepad_ready(session,*,live,busy=False,calibrating=False):
    if session is None or session.closed or busy or calibrating:return False
    if not getattr(session,'input_enabled',True):return False
    if not live:return True  # Direct game sessions do not have the live follower's flags.
    return bool(getattr(session,'input_ready',False) and getattr(session,'video_ready',False)
                and getattr(session,'mode','hand')=='hand' and not getattr(session,'mode_changing',False))

# The headset cannot always deliver the frame rate asked in section 1. With Home in front at 4K and 80 Hz its graphics
# chip is full: asked for 60 pictures a second it delivered 33, and each one reached the window half a second old; asked
# for 30 it delivered 27 to 29, 0.19 s old. So when
# the pictures keep arriving late and far below the rate asked, the window asks for 30 instead, once.
SLOW_PICTURE_FPS=30
def mirror_title(age,session):
    title='Unofficial PFDMR Manager · Control · '+language.show(f'image {age:.2f}s old')
    # Exit and other actions share the status line. Keep the changed request
    # next to the age while this session is still asking for that rate.
    change=getattr(session,'report',{}).get('picture_slowed')
    if change and (getattr(session,'video_options',None) or {}).get('max_fps')==change['now_asked']:
        title+=' · '+language.show(f"{change['now_asked']} fps requested (was {change['asked']})")
    return title

def slow_picture_notice(asked):
    return f'The picture is delayed. Requesting {SLOW_PICTURE_FPS} fps instead of {asked} fps to reduce the delay.'

def picture_too_slow(asked,painted_fps,median_age_ms,seconds,samples):
    """True when the picture should be asked for at SLOW_PICTURE_FPS: well under the rate asked and late, for a while."""
    return bool(asked and asked>SLOW_PICTURE_FPS and seconds>=25 and samples>=300
                and painted_fps<.7*asked and median_age_ms>350)
def window_paint_metrics(paint,now,ticks=None,tick_work=0.0):
    """Painted-picture summary for status.json, or None right after the sample buffers are cleared."""
    recent=paint.get('recent') or []
    ages=paint.get('ages') or []
    if now<=paint['first'] or len(recent)<2 or not ages:return None
    ordered=sorted(ages)
    return {'painted':paint['count'],'seconds':round(now-paint['first'],2),'painted_fps':round((paint['count']-1)/(now-paint['first']),2),
            'last_600_fps':round((len(recent)-1)/max(.001,recent[-1]-recent[0]),2),'ticks':ticks,'tick_work_ms':round(tick_work*1000/max(1,ticks or 1),2),
            'age_ms_last_600':{'p50':round(ordered[len(ordered)//2],1),'p95':round(ordered[max(0,int(len(ordered)*.95)-1)],1)}}
# What the launcher shows when a session ended by itself for a reason the person should know (result.json, ended_note).
TOOK_OVER_NOTE=('A controller was switched on, so the virtual controllers stopped and the session ended. '
                'The headset is back as it was. To control it from this PC again, switch the controller off '
                '(hold its Menu button for a few seconds) and start the session again.')
def ended_note(session):
    """The sentence for a session that ended by itself and cleanly, or None."""
    report=getattr(session,'report',None) or {}
    return TOOK_OVER_NOTE if report.get('physical_controller_took_over') else report.get('battery_ended_it') or None
# The session's request to switch the physical controllers off, shown on the notice over the image.
SWITCH_OFF_NOTICE=('Switch your controllers off','Hold the Menu button on each for a few seconds')
def switch_off_status(text):
    """Status fields for status.json while waiting for physical controllers to be switched off."""
    if str(text or '').startswith(SWITCH_OFF_NOTICE[0]):
        return {'waiting_for_controllers_off':True,'notice':str(text)}
    return {'waiting_for_controllers_off':False,'notice':None}

def shutdown_session_components(state, media=None):
    """Thread-safe cleanup of sender, recording, 2D windows, video, audio and session without calling Tk."""
    if media is None:
        media = state.get("media")
    job = media.get("job") if isinstance(media, dict) else None
    if job is not None:
        try:
            job.request_stop("session_closed")
        except Exception:
            pass
    app_window = state.get("window_video")
    state["window_video"] = None
    standby_window = state.pop("standby_window", None)
    standby_inflight = state.pop("standby_inflight", None)
    if standby_inflight is not None:
        with standby_inflight["lock"]:
            standby_inflight["taken"] = True
            if standby_inflight["stream"] is not None and standby_window is None:
                standby_window = standby_inflight["stream"]
                standby_inflight["stream"] = None
    for w in (app_window, standby_window):
        if w is not None and hasattr(w, "begin_stop"):
            try:
                w.begin_stop()
            except Exception:
                pass
    sender = state.get("sender")
    state["sender"] = None
    if sender is not None:
        try:
            sender.stop()
        except Exception:
            pass
    current = state.get("session")
    if state.get("settings_open") and current is not None and hasattr(current, "shell"):
        try:
            from headset_panel import send
            send(current.shell, "close")
        except Exception:
            pass
        state["settings_open"] = False
    app_threads = []
    for w in (app_window, standby_window):
        if w is not None:
            def _stop_window(target=w):
                try:
                    target.stop()
                except Exception:
                    pass
            t = threading.Thread(target=_stop_window, daemon=True)
            t.start()
            app_threads.append(t)
    if standby_inflight is not None:
        def _stop_inflight(box=standby_inflight):
            box["done"].wait(8)
            with box["lock"]:
                late = box["stream"]
                box["stream"] = None
            if late is not None:
                try:
                    late.stop()
                except Exception:
                    pass
        t = threading.Thread(target=_stop_inflight, daemon=True)
        t.start()
        app_threads.append(t)
    video = state.get("video")
    audio_cmd = state.get("audio_commands")
    audio = getattr(audio_cmd, "preview", None) if audio_cmd is not None else state.get("audio")
    try:
        errors = list(current.close()) if current is not None else []
    except Exception as exc:
        errors = ["session close failed: " + str(exc)]
    for extra_name, extra in (("video", video), ("audio", audio)):
        if extra is not None and not getattr(extra, "closed", False):
            try:
                extra.stop()
            except Exception as exc:
                errors.append(extra_name + " close failed: " + str(exc))
    if job is not None and not job.done.is_set():
        try:
            if not job.close("session_closed"):
                errors.append("Video recording worker did not finish.")
        except Exception as exc:
            errors.append("recording close failed: " + str(exc))
    for t in app_threads:
        t.join(timeout=15)
    state["video"] = None
    return errors

def play(app='heresphere', *, adopt=False, auto_start=False, stop_file=None, run_folder=None, live=False, initial_package=None, simulated=False, native_route=False, test_input=False,initial_mode=None,session_options=None,sandbox_folder=None,parent_process=None,video_view='2d',fullscreen=False,guest_mirror=None):
    video_view=checked_view(video_view)
    import tkinter as tk
    from tkinter import ttk
    from PIL import Image,ImageTk
    from raw_mouse import RawMouse
    from test_input_channel import TestInputChannel,prepare_test_window,reveal_test_window,VIA
    from test_window_desktop import TestWindowDesktop
    is_guest=guest_mirror is not None
    sandbox_input=sandbox_folder is not None
    if sandbox_input:
        if test_input:raise ValueError("Sandbox and test input are separate entry modes.")
        test_input=True  # Reuse the private desktop and callbacks, never host RawMouse.
        VIA="via Windows Sandbox"
    stop_file=Path(stop_file) if stop_file else None
    run_folder=Path(run_folder) if run_folder else None
    live_backend=[None]
    # Started by "Start mirroring": the picture only; control switches on and off in this same window.
    view_only=is_guest or (live and initial_mode=='view')
    control_status=[lambda:{}]
    from audio_command import AudioCommands
    audio_commands=AudioCommands(run_folder if (live and not is_guest) else None)
    last_phase=['preparing',{}]
    switch_off_state=[switch_off_status(None)]
    if run_folder:run_folder.mkdir(parents=True,exist_ok=True)
    def write_status():
        # Every write carries the real control state and the last command's acknowledgement.
        value,details=last_phase[0],dict(last_phase[1])
        if test_input:details['input_via']=VIA
        if live:details.update(live_control_details(app,initial_package,simulated=simulated,session=live_backend[0]));details.update(control_status[0]());details.update(audio_commands.snapshot())
        details.update(switch_off_state[0])
        current=live_backend[0]
        if current and getattr(current,'guest',False):
            details.update(guest_mirror=True,view_only=True)
        if current and getattr(current,'headset_displays_on',None) is not None:
            details['headset_displays_on']=current.headset_displays_on
            details['headset_displays_seq']=getattr(current,'headset_displays_seq',0)
        if current and getattr(current,'id',None):
            details['session_id']=current.id
        if current and current.report.get('window_paint'):
            details.update(window_paint=current.report['window_paint'],transport=current.report.get('transport',{}))
        if current and current.report.get('window_video_transform'):
            details['window_video_transform']=current.report['window_video_transform']
        if run_folder:
            if value=='preparing' and last_step[0]:details['step']=last_step[0]
            # A report that the next one replaces: a program that holds the file for a moment, or a full disk, must not stop the window.
            try:(run_folder/'status.json').write_text(json.dumps({'phase':value,'backend':'standalone','app':app,**details}),encoding='utf-8')
            except OSError:pass
    last_step=[None]
    def phase(value,**details):
        last_phase[:]=[value,details];write_status()
    phase('preparing')
    activation=TestWindowDesktop(test_input)
    window_theme.taskbar_identity()
    native_pixels=enable_monitor_dpi()
    language.install()
    window=tk.Tk()
    window._native_pixels=native_pixels
    prepare_test_window(window,test_input);window.title(GUEST_TITLE if is_guest else 'Unofficial PFDMR Manager · Control')
    style=ttk.Style();window_theme.apply(window,style)
    layout=ControlLayout(window,tk,ttk,window_theme,style,
                         initial_panels={'left':True,'right':True} if (view_only and not test_input) else None)
    auto_folded_view=[bool(view_only and not test_input)]
    style.configure('Control.LongPress.TButton',font=('Segoe UI',8),padding=(4,1))
    outer=layout.outer
    bar=layout.group('left','session',text='SESSION').body
    modes=layout.group('left','mode',text='MODE').body
    gamepad_row=layout.group('left','gamepad',text='GAMEPAD').body
    tools=layout.group('left','tools',text='TOOLS').body
    hands={side:layout.group('right',side+'_controller',text=title).body for side,title in
           (('left','LEFT CONTROLLER'),('right','RIGHT CONTROLLER'))}
    capture_row=layout.group('right','capture',text='CAPTURE').body
    performance_group=layout.group('right','performance',text='PERFORMANCE (RCtrl+P)')
    choices={k:v[0] for k,v in APPS.items()}
    if live:choices['home']='Home'
    if live and app=='observe':choices['observe']='DeoVR' if initial_package in DEOVR_PACKAGES else initial_package
    choice=tk.StringVar(value=choices[app]);combo=ttk.Combobox(bar,textvariable=choice,values=list(choices.values()),state='readonly',width=1,style='Control.TCombobox')
    place_control(combo,0,0,2)
    status=tk.StringVar(value='Connecting view-only mirror…' if is_guest else live_control_details(app,initial_package,simulated=simulated).get('control_label','Attach to the open game' if adopt else 'Start the game with virtual controllers'))
    mode_status=tk.StringVar(value=guest_mode_label(guest_mirror) if is_guest else VIEW_MODE if view_only else 'Preparing Cursor mode…' if initial_mode=='cursor' else 'Mode: motion controllers · identifying the app')
    left_panel=layout.panels['left']
    status_panel=left_panel.status
    status_width=layout.folds.panel_width-34
    if left_panel.scroll_status:status_panel.pack(fill='x',pady=(3,0))
    else:status_panel.grid(row=2,column=0,sticky='ew',pady=(3,0))
    if live:
        mode_line=ttk.Label(status_panel,textvariable=mode_status,wraplength=status_width,justify='left',style='Control.Group.TLabel',font=('Segoe UI',9,'bold'))
        mode_line.pack(fill='x',pady=(0,2))
    status_label=ttk.Label(status_panel,textvariable=status,wraplength=status_width,justify='left',style='Control.Group.TLabel')
    status_label.pack(fill='x')
    # While the headset waits on a question, its own buttons and Clear it, as in the main window.
    question_row=ttk.Frame(status_panel,style='Control.Group.TFrame')
    question_text=tk.StringVar()
    ttk.Label(question_row,textvariable=question_text,wraplength=status_width,justify='left',style='Control.Group.TLabel',
              foreground=window_theme.TEXT,font=('Segoe UI',9,'bold')).pack(fill='x')
    question_buttons=ttk.Frame(question_row,style='Control.Group.TFrame');question_buttons.pack(fill='x',pady=(2,0))
    shortcut_tip=tk.StringVar(value=GUEST_TIP if is_guest else 'Tip: Pick Cursor or Motion controllers to control · RCtrl+F fullscreen' if view_only else 'Tip: Click image directly · Right-click Back · Middle-click Home' if initial_mode=='cursor' else 'Tip: Capture mouse to aim · RCtrl+Esc releases · Keys shows all shortcuts')
    if live:ttk.Label(status_panel,textvariable=shortcut_tip,wraplength=status_width,justify='left',foreground=window_theme.MUTED,style='Control.Group.TLabel',font=('Segoe UI',9)).pack(fill='x',pady=(2,0))
    show_hint=None
    if live and app=='observe':
        hint=ttk.Label(tools,foreground=window_theme.WARNING,wraplength=235,justify='left',style='Control.Group.TLabel')
        def show_hint(package):
            text=observation_hint(package,simulated)
            if text:
                hint.configure(text=text)
                hint.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(5,0))
            else:
                hint.grid_remove()
        show_hint(initial_package)
    canvas=tk.Canvas(outer,bg=window_theme.NAVY,highlightthickness=0,cursor='crosshair')
    canvas.grid(row=0,column=1,sticky='nsew',padx=8)
    from stereo_view import VideoSurface,eye_geometry,point_cursor
    surface=VideoSurface(canvas) if native_pixels else None
    apps_bar=tk.Frame(canvas,bg=window_theme.NAVY)  # Headset view + one button per open 2D app window
    aim_hint='Move the mouse to aim. Left click selects. R presses controller B. Z resets the ray. RCtrl+Esc releases the mouse.'
    if live and app=='observe':
        ttk.Label(tools,text=aim_hint,style='Control.Group.TLabel',wraplength=235,justify='left').grid(row=3,column=0,columnspan=2,sticky='ew',pady=(5,0))
    keys_dialog=[None]
    def toggle_keys():
        current=keys_dialog[0]
        if current is not None and current.winfo_exists():
            current.destroy();keys_dialog[0]=None;return
        dialog=tk.Toplevel(window);keys_dialog[0]=dialog;dialog.title('Keys');dialog.configure(bg=window_theme.NAVY)
        dialog.withdraw();dialog.transient(window);window_theme.set_icon(dialog);window_theme.dark_title(dialog)
        page=ScrollPage(dialog,tk,ttk)
        tk.Label(page.body,text=KEYS,justify='left',anchor='w',bg=window_theme.PANEL,fg=window_theme.MUTED,font=('Consolas',10),padx=12,pady=8).pack(fill='both',expand=True)
        page.fit(owner=window);dialog.deiconify()
    events=queue.Queue();game=GameInput(headset_buttons=True);gamepad=[None]
    gamepad_use=tk.BooleanVar(value=False)
    gamepad_mode=tk.StringVar(value=VR_MODE)
    gamepad_status=tk.StringVar(value='Gamepad off')
    external_stop=[None]
    startup_cancel=threading.Event()
    look=tk.BooleanVar(value=False)
    view=[0.0,0.0]
    state={'session':None,'sender':None,'video':None,'busy':False,'stopping':False,'closing':False,'failure':None,'unavailable_reason':None,'photo':None,'seq':0,'frame_time':None,'last_sample':None,'last_mouse':None,'last_tick':time.monotonic(),
           'painted_frame':None,'image_rect':None,'image_size':None,'eye_rects':None,'cursor_point':None,'capture_after_mode':False,'mode_key_down':False,'home_key_down':False,
           'initial_cursor':initial_mode=='cursor','cursor_start_error':None,'switching':False,
           'video_view':video_view,'fullscreen_key_down':False,'audio_commands':audio_commands,'guest_mirror':guest_mirror}
    def present_mode(label):
        mode_status.set('' if state.get('stopping') else state['cursor_start_error'] or label)

    media={'pending':None,'job':None,'session':None,'video':None,'last_report':None}
    state['media']=media
    telemetry={'visible':not layout.folds.groups['performance'],'reader':None,'painted_at':0,'key_down':False}
    telemetry_csv=tk.BooleanVar(value=False)
    telemetry_text=tk.StringVar(value='Waiting for performance readings...')
    ui_state={'text':{'pending':False,'version':0},'system_dialog':{'pending':False,'version':0,'buttons':[]},'apps':{'pending':False,'version':0,'items':[]}}
    channel=None
    blocked_keys=set();blocked_buttons=set()
    aim={'model':None,'samples':None,'poses':None,'index':0,'ready_after':None,'generation':None}
    canvas.bind('<Configure>',lambda event:state.update(seq=-1))
    # The newer picture code is loaded only when it was chosen; without a choice nothing below meets it.
    from picture_choice import new_picture
    chosen_video=(session_options or {}).get('video_options')
    if new_picture(chosen_video,sandbox=sandbox_input,guest=is_guest):
        from fast_picture import PictureWindow
        state['picture_window']=PictureWindow(window,canvas,chosen_video)
    exit_note=tk.Label(canvas,background='#172435',foreground='white',padx=14,pady=10,
                       justify='center',font=('Segoe UI',11,'bold'))
    preparing = tk.Label(canvas, text='Preparing controls…', background='#172435',
                         foreground='white', padx=14, pady=6, font=('Segoe UI', 11, 'bold'))
    # Lost Tracking pauses 2D windows silently and covers the lenses; keep a visible amber banner
    # with a one-click Fix tracking button over both the 2D live view and the lens view.
    tracking_banner = tk.Frame(canvas, background='#7a5200', padx=14, pady=8)
    tracking_banner_text = tk.StringVar(value='Headset lost tracking · press the "Fix tracking" button')
    tk.Label(tracking_banner, textvariable=tracking_banner_text, background='#7a5200', foreground='white',
             font=('Segoe UI', 11, 'bold')).pack(side='left', padx=(0, 12))
    def trigger_tracking_repair(auto=False):
        s=state['session']
        if state.get('tracking_repairing') or s is None or getattr(s,'closed',False) or not hasattr(s,'repair_tracking_loss'):
            return
        state['tracking_repairing']=True;state['tracking_auto_pending']=False;state['tracking_repair_failed']=False
        tracking_fix_button.configure(state='disabled')
        tracking_banner_text.set(tracking_banner_message(state) or 'Fixing lost tracking…')
        status.set('Trying to recover headset tracking…' if auto else 'Fixing headset tracking…')
        def work(s=s,auto=auto):
            try:
                ran=s.repair_tracking_loss(auto=auto)
                events.put(('tracking_repair_done',(auto,ran,None)))
            except Exception as exc:
                events.put(('tracking_repair_done',(auto,False,str(exc))))
        background(work)
    def schedule_auto_tracking_repair():
        # Never at once. Only a stuck Lost Tracking card, once it has lasted, is repaired by itself
        # (LiveSession.tracking_auto_repair_wait); a loss from moving the headset is not. Used for a loss seen during
        # the session and for the card already up when the session became ready (startup_tracking_loss).
        state['tracking_loss_serial']=state.get('tracking_loss_serial',0)+1
        state['tracking_auto_pending']=False;state['tracking_repair_failed']=False
        def auto_tracking_check(serial=state['tracking_loss_serial'],s=state['session']):
            if state.get('tracking_loss_serial')!=serial or not state.get('tracking_lost') or state['session'] is not s or s is None or getattr(s,'closed',False):return
            try:
                import session_options
                if not session_options.load().get('recover_lost_tracking',True):
                    state['tracking_auto_pending']=False;return
                wait=s.tracking_auto_repair_wait() if hasattr(s,'tracking_auto_repair_wait') else None
            except Exception:return
            # The banner says it will be fixed by itself only while that is true (a stuck card that has lasted or will).
            state['tracking_auto_pending']=wait is not None
            if wait is None:window.after(5000,auto_tracking_check)
            elif wait>0:window.after(int(wait*1000)+250,auto_tracking_check)
            # The tracking toggle disconnects the controllers while Home is still taking them.
            # Recheck the same loss after the switch, including a card cleared during startup.
            elif state['switching']:window.after(1000,auto_tracking_check)
            else:trigger_tracking_repair(auto=True)
        window.after(1000,auto_tracking_check)
    tracking_fix_button = tk.Button(tracking_banner, text='Fix tracking', command=lambda:trigger_tracking_repair(auto=False),
                                    relief='flat', bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI', 9, 'bold'),
                                    bg='#f6a26b', fg='#10151f', activebackground='#ffb98a')
    tracking_fix_button.pack(side='left')
    layout.help(tracking_fix_button, 'Toggles headset tracking off and on again to clear a stuck Lost Tracking card.')
    # Until the first picture arrives the window is empty for some seconds: say what it is doing.
    starting = tk.Label(canvas, text='Starting the headset picture…', background='#172435',
                        foreground='white', padx=14, pady=6, font=('Segoe UI', 11, 'bold'))
    canvas_error = tk.Frame(canvas, background='#2a1618', highlightbackground='#8a3b3b', highlightthickness=1, padx=18, pady=14)
    canvas_error_label = tk.Label(canvas_error, text='', background='#2a1618', foreground='#f8d7da',
                                  wraplength=460, justify='center', font=('Segoe UI', 11, 'bold'))
    canvas_error_label.pack(pady=(0, 10))
    canvas_error_actions = tk.Frame(canvas_error, background='#2a1618')
    canvas_error_actions.pack()
    def retry_from_canvas(target=None):
        if state['busy'] or state['switching'] or state['closing']: return False
        canvas_error.place_forget()
        if state.get('guest_mirror'):
            state['retry_mode']=None
            start()
            return True
        if target is None and view_only and state.get('retry_mode') not in ('cursor','controllers'):
            start()
            return True
        wanted=target if target in ('cursor','controllers') else (state.get('retry_mode') or ('cursor' if initial_mode=='cursor' else 'controllers'))
        state['retry_mode']=wanted
        state['initial_cursor']=wanted=='cursor'
        state['cursor_start_error']=None;state['cursor_start_detail']=None
        status.set('Preparing Cursor mode…' if state['initial_cursor'] else 'Preparing controls…')
        present_mode('Preparing Cursor mode…' if state['initial_cursor'] else 'Mode: motion controllers · identifying the app')
        refresh_switches();write_status()
        start(view_only_override=False if (target in ('cursor','controllers') or view_only) else None)
        if state['initial_cursor']:window.after(0,initial_cursor_switch)
        return True
    def take_back_from_canvas():
        if state['busy']: return
        retry_button.configure(state='disabled');takeback_button.configure(state='disabled')
        canvas_error_label.configure(text='Taking back headset control and clearing any stale lock…')
        def work():
            try:
                import subprocess, sys, uuid
                import reset_control
                state_dir=Path(__file__).resolve().parent.parent/'state'
                state_dir.mkdir(parents=True,exist_ok=True)
                result_file=state_dir/('reset-'+uuid.uuid4().hex+'.json')
                script=Path(__file__).resolve().parent/'reset_control.py'
                cmd=[sys.executable,'-B',str(script),'--result-file',str(result_file)]
                # Do not pass this window's own --stop-file/--run-folder here: this window has no active
                # session and must stay open so the user can click Retry after recovery completes.
                interrupted=reset_control.interrupted_session(state_dir)
                if interrupted:cmd+=['--recover-session',interrupted]
                proc=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=300,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                reply={}
                lines=[line.strip() for line in (proc.stdout or '').splitlines() if line.strip()]
                if lines:
                    try:reply=json.loads(lines[-1])
                    except ValueError:reply={}
                if not reply and result_file.is_file():
                    try:reply=json.loads(result_file.read_text(encoding='utf-8'))
                    except (OSError,ValueError):reply={}
                ok=proc.returncode==0 and bool(reply.get('success'))
                errors=reply.get('errors') if isinstance(reply.get('errors'),list) else []
                err_text='; '.join(str(x) for x in errors if x) or str(reply.get('error') or '').strip() or (proc.stderr or '').strip()
                msg='Headset control restored. Click the "Retry" button to start.' if ok else (err_text or 'Could not take back headset control.')
            except Exception as exc:
                ok=False;msg=str(exc)
            events.put(('takeback_done',(ok,msg)))
        threading.Thread(target=work,daemon=True).start()
    retry_button=ttk.Button(canvas_error_actions,text='Retry',command=retry_from_canvas,style='Control.Primary.TButton')
    retry_button.pack(side='left',padx=(0,8))
    takeback_button=ttk.Button(canvas_error_actions,text='Take back headset control',command=take_back_from_canvas,style='Control.TButton')
    takeback_button.pack(side='left')
    guide_seen_path=Path(__file__).resolve().parent.parent/'state'/'control-guide-seen.json'
    def load_guide_seen():
        try:
            data=json.loads(guide_seen_path.read_text(encoding='utf-8'))
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError):return {}
    guide_state={'seen':load_guide_seen(),'mode':None}
    quick_guide=tk.Frame(canvas,background='#1c2330',highlightbackground=window_theme.TEAL,highlightthickness=1,padx=14,pady=8)
    quick_guide_label=tk.Label(quick_guide,text='',background='#1c2330',foreground=window_theme.TEXT,
                               wraplength=460,justify='left',font=('Segoe UI',10))
    quick_guide_label.pack(side='left',padx=(0,12))
    def dismiss_quick_guide():
        mode_key=guide_state['mode']
        quick_guide.place_forget()
        if mode_key:
            guide_state['seen'][mode_key]=True
            try:
                guide_seen_path.parent.mkdir(parents=True,exist_ok=True)
                guide_seen_path.write_text(json.dumps(guide_state['seen'],indent=2)+'\n',encoding='utf-8')
            except OSError:pass
    quick_guide_button=ttk.Button(quick_guide,text='Got it',command=dismiss_quick_guide,style='Control.Small.TButton')
    quick_guide_button.pack(side='right')
    def fit_notes(event=None):
        pixels=canvas.winfo_fpixels('1i')/96
        fit_note(quick_guide_label,canvas,quick_guide_button.winfo_reqwidth()+round(24*pixels)+42)
        fit_note(canvas_error_label,canvas,60)
    canvas.bind('<Configure>',fit_notes,add='+')
    def maybe_show_quick_guide(mode_key):
        if test_input or sandbox_input or not live or mode_key not in ('cursor','controllers'):return
        if guide_state['seen'].get(mode_key):return
        guide_state['mode']=mode_key
        if mode_key=='cursor':
            quick_guide_label.configure(text='Cursor mode: Click directly in the image · Right-click = Back · Middle-click = Home · Type with your keyboard.')
        else:
            quick_guide_label.configure(text='Motion controllers: Click Capture mouse to aim · Left-click = Trigger · RCtrl+Esc releases the mouse · Keys shows all shortcuts.')
        fit_notes()
        if not quick_guide.winfo_manager():
            quick_guide.place(relx=.5,rely=1.0,y=-14,anchor='s')

    def refuse_early_input():
        if not preparing_control(initial_mode, state):
            return False
        status.set('Controls are preparing. Try again when the notice disappears.')
        return True

    preparing.bind('<ButtonPress>', lambda event: refuse_early_input())
    def native():return bool(getattr(state['session'],'native_route',False))
    def control_off():
        # Picture only, with no motion-controller publisher.
        s=state['session'];return live and s is not None and control_of(s)=='view'
    def mirrored_menu():
        s=state['session']
        return control_off() and not s.closed and s.reserved
    def controllers_menu():
        # With motion control on, the left Menu is held through the left hand's own publisher.
        s=state['session']
        return live and s is not None and control_of(s)=='controllers' and state['sender'] is not None
    def aim_only():
        s=state['session']
        if getattr(s,'bridge_route',False):return False
        if s is not None and callable(getattr(s,'set_view_offset',None)):return False
        return native() or (live and app=='observe' and simulated)
    def immersive():
        if getattr(state['session'],'bridge_route',False):return False
        if native():return state['session'].active_package not in (HOME,None)
        return live and app=='observe' and simulated
    def publish(view_override=False):
        s=state['session']
        if view_override and s is not None and not getattr(s,'bridge_route',False) and callable(getattr(s,'set_view_offset',None)):
            try:s.set_view_offset(view[0],view[1])
            except Exception:pass
        sender=state['sender']
        if sender:sender.submit(game.sample(),tuple(view))
    def motion(dx,dy):
        turning=game.mouse_hand=='right' and not aim_only() and (look.get() or 2 in game.mouse_buttons) and 'alt_l' not in game.keys and 'g' not in game.keys
        if turning:
            view[0]=((view[0]-dx*game.sensitivity+180)%360)-180
            view[1]=max(-80,min(80,view[1]-dy*game.sensitivity))
        else:game.mouse(dx,dy)
        publish(turning)
    def drag_view(event,kind):
        if not look.get() or raw.active or aim_only():
            state['view_drag']=None;return False
        s=state['session']
        if s is None or getattr(s,'closed',False) or state['image_rect'] is None:
            state['view_drag']=None;return False
        if kind=='down':
            state['view_drag']=(event.x,event.y);return True
        if kind=='move' and state.get('view_drag') is not None:
            lx,ly=state['view_drag'];dx,dy=event.x-lx,event.y-ly
            state['view_drag']=(event.x,event.y)
            if dx or dy:
                view[0]=((view[0]-dx*0.25+180)%360)-180
                view[1]=max(-80,min(80,view[1]-dy*0.25))
                publish(True)
            return True
        if kind=='up' and state.get('view_drag') is not None:
            state['view_drag']=None;return True
        return False
    state['drag_view']=drag_view
    def turn_step(control):
        if control not in ('q','e'):return False
        s=state['session']
        if s is None or getattr(s,'closed',False) or getattr(s,'bridge_route',False):return False
        if getattr(s,'active_package',None) not in (HOME,None):return False
        if not callable(getattr(s,'set_view_offset',None)):return False
        view[0]=((view[0]+(30.0 if control=='q' else -30.0)+180)%360)-180
        publish(True);return True
    state['turn_step']=turn_step
    def set_view_channel(yaw,pitch=0.0):
        if refuse_early_input():return
        view[0]=((float(yaw)+180.0)%360.0)-180.0
        view[1]=max(-80.0,min(80.0,float(pitch)))
        publish(True)
    def button(number,down):
        if number in blocked_buttons:
            if not down:blocked_buttons.discard(number)
            return
        sender=state['sender']
        if sender and sender._min_hold_seconds()>0:
            # InputSender owns non-blocking minimum hold with clean edge cutting on rapid re-press;
            # holding in GameInput.mouse_button + window.after would swallow fast releases and merge clicks.
            hold(game,number,down)
            game.pressed_at.pop(number,None);game.press_until.pop(number,None)
            publish()
            return
        wait=game.mouse_button(number,down)
        publish()
        # A tap shorter than the minimum press is still held in this sample: send the release when its time is up.
        if wait:window.after(int(wait*1000)+2,publish)
    def wheel(delta):
        target='left' if 'alt_l' in game.keys else game.mouse_hand;hand=getattr(game,target)
        setattr(game,target,replace(hand,z=max(-1.7,min(.2,hand.z-delta*.05))));publish()
    def mouse_error(message):
        game.release();publish();events.put(('status','Mouse input skipped · '+message))
    raw=RawMouse(canvas,motion,button,wheel,error=mouse_error)
    escape_guard=ConfinedMouse()
    escape_hook=EscapeChordHook()  # keeps Right Ctrl+Esc from also opening Windows' Start menu
    layout.help_enabled=lambda:not raw.active and not layout.fullscreen
    def release(gamepad_off=False):
        state['fullscreen_capture_pending']=False
        state['fullscreen_gamepad_pending']=False
        gamepad_error=None
        s=state['session']
        try:
            if not gamepad_off and gamepad_pauses_on_release(gamepad[0],s,closing=state['closing']):
                # A click elsewhere unticked "Use gamepad"; it only pauses now, and the
                # window's tick takes it up again when this window has the focus and control is ready.
                gamepad[0].vr.suspend()
            else:
                gamepad_use.set(False)
                if gamepad[0]:gamepad[0].set_enabled(False)
        except Exception as error:gamepad_use.set(False);gamepad_error=str(error)
        raw.stop();game.release()
        try:escape_hook.stop()
        except Exception:pass
        if state['sender']:state['sender'].discard_pending()
        publish();state['last_mouse']=None;state['view_drag']=None;state['capture_after_mode']=False
        s=state['session']
        if live and s and s.cursor:s.cursor.submit('cancel',0,0,None)
        # While stopping, the route's own end releases input too: keep "Stopping session...".
        if not state.get('stopping'):status.set(gamepad_error or release_hint(sandbox=sandbox_input,session=s if live else None))
    def capture():
        if state.get('guest_mirror'):return
        if refuse_early_input():return
        if state['sender'] is None:return
        if control_off():status.set(CONTROL_OFF);return
        if test_input:
            state['sender'].resume();return
        if aim['samples'] is not None:
            status.set('Finish or cancel aim alignment before capturing the mouse.');return
        if live and getattr(state['session'],'mode','hand')=='cursor':
            status.set('Capture mouse is for Motion controllers mode. In Cursor mode, just click in the picture.');return
        if live and not state['session'].video_ready:
            state['capture_after_mode']=True;status.set('Preparing the image before capturing the mouse…');return
        try:
            point_choice.set(False)
            aim.update(model=None,samples=None,ready_after=None)
            canvas.focus_set();raw.start()
            try:escape_hook.start()
            except Exception:pass
            state['sender'].resume();status.set('Playing · RCtrl+Esc releases the mouse · Stop restores the headset')
        except Exception as exc:status.set(str(exc))
    def background(fn):
        def work():
            try:fn()
            except Exception as exc:events.put(('status',str(exc)))
        threading.Thread(target=work,daemon=True).start()
    def cancel_startup():
        startup_cancel.set()
        current=state['session']
        if current is not None:
            from helper_install import cancel_notice
            cancel_notice(current)
        cancelled=getattr(current,'follow_stop',None)
        if cancelled is not None and not state.get('audio_changing',False):cancelled.set()
    def start(view_only_override=None):
        if state['busy'] or (state['session'] and not state['session'].closed):return
        startup_cancel.clear()
        state['failure']=None;state['unavailable_reason']=None
        state['busy']=True;combo.configure(state='disabled')
        key=next(k for k,v in choices.items() if v==choice.get())
        if stop_file and run_folder:
            from stop_watch import StopWatch,private_stop_options
            def shutdown_external():
                from game_panel import shutdown_session_components
                return shutdown_session_components(state)
            def save_external(errors):
                phase('finished',cleanup_errors=errors)
                current=state['session']
                (run_folder/'result.json').write_text(json.dumps({'clean':not errors,'cleanup_errors':errors,'errors':[state['failure']] if state['failure'] else [],'unavailable_reason':state['unavailable_reason'],'backend':'standalone','session':current.id if current else None,'external_stop':True,**({'guest_mirror':True} if state.get('guest_mirror') else {}),**({'input_via':VIA} if test_input else {})}),encoding='utf-8')
                if sandbox_input:
                    # The wrapper may be the process that died. Notify the
                    # guest without calling Tk or waiting for that wrapper.
                    (Path(sandbox_folder)/'host-closed.json').write_text(json.dumps({'session':Path(sandbox_folder).name,
                        'backend_ended':True,'cleanup_errors':errors}),encoding='utf-8')
            if external_stop[0]:external_stop[0].close()
            watch_options=private_stop_options(test_input,parent_process)
            guest_cfg=state.get('guest_mirror')
            if guest_cfg:
                parent_stop=watch_options.get('stop_when')
                def guest_stop_when():
                    if parent_stop is not None and parent_stop():return True
                    current=state.get('session')
                    if current is not None and getattr(current,'host_info',None) is not None:
                        return not current.host_alive()
                    host_stop=guest_cfg.get('host_stop_file')
                    return bool(host_stop and Path(host_stop).exists())
                watch_options['release']=lambda:None
                watch_options['stop_when']=guest_stop_when
            external_stop[0]=StopWatch(stop_file,shutdown_external,save_external,busy=lambda:state['busy'] or state['switching'],cancel_startup=cancel_startup,
                **watch_options)
            if stop_file.exists():
                # Stop was pressed during dispatch. Let StopWatch save the normal
                # receipt without starting a worker or touching the headset.
                state['busy']=False
                return
        import threading as _early_threading,time as _early_time
        early_video_lock=_early_threading.Lock()
        def early_video(current):
            # The picture used to open only after the controls were ready, about 50 s into a start. It needs only an awake
            # headset, so it opens as soon as the owner reports ready, beside the rest of the start. If it cannot, the ordinary
            # place below opens it as before.
            def run():
                try:
                    if not isinstance(getattr(current,'output',None),Path):return   # a real session has a folder; anything else waits for the ordinary place
                    deadline=_early_time.monotonic()+45
                    while not (current.output/'owner'/'ready.json').exists():
                        if _early_time.monotonic()>deadline or current.closed or state.get('session') is not current or startup_cancel.is_set():return
                        _early_time.sleep(.3)
                    with early_video_lock:
                        if current.closed or state.get('session') is not current or state.get('video') is not None or startup_cancel.is_set():return
                        current.owner_awake=True
                        from following_video import FollowingVideo
                        if state.get('picture_window'):from fast_picture import FollowingVideo
                        state['video']=FollowingVideo(current,view=state.get('video_view','2d')).start()
                except Exception:
                    pass
            _early_threading.Thread(target=run,daemon=True).start()
        def work():
            try:
                guest_cfg=state.get('guest_mirror')
                if guest_cfg:
                    from session import GuestMirrorSession
                    s=GuestMirrorSession(
                        host_run=guest_cfg['host_run'],
                        host_stop_file=guest_cfg.get('host_stop_file'),
                        status=lambda text:events.put(('status',text)),
                        endpoint=guest_cfg.get('endpoint'),
                        video_view=state.get('video_view','2d'),
                        video_options=(session_options or {}).get('video_options'),
                        reservation=guest_cfg.get('reservation'),
                    )
                    state['session']=s;live_backend[0]=s
                    if startup_cancel.is_set():raise InterruptedError('Startup was cancelled.')
                    s.start()
                    if startup_cancel.is_set():raise InterruptedError('Startup was cancelled.')
                    if test_input:
                        s.report['input_via']=VIA;s._save()
                    from following_video import FollowingVideo
                    state['video']=FollowingVideo(s,view=state.get('video_view','2d'),engine='clean').start()
                    events.put(('ready',None))
                    return
                if live:
                    from live_start import start_live,start_view
                    def selected(current):
                        with early_video_lock:
                            # A replaced backend closed its own picture; the next one opens a new one.
                            if state.get('session') is not current:state['video']=None
                            state.update(session=current);live_backend[0]=current
                        # Section 1 of the launcher: video settings and displays off, set before the picture starts.
                        for name,value in (session_options or {}).items():setattr(current,name,value)
                        # Both virtual controllers in every mode. Cursor mode used to connect the right one only,
                        # and an immersive app opened from it (DeoVR) was left with one controller.
                        if getattr(current, 'native_route', False):
                            current.both = True
                        early_video(current)
                        if startup_cancel.is_set():
                            cancel_startup()
                            raise InterruptedError('Startup was cancelled.')
                    if (view_only if view_only_override is None else view_only_override):
                        s=start_view(key,package=initial_package,seconds=0,tracking=(session_options or {}).get('view_tracking','1'),
                                     on_session=selected,
                                     status=lambda text:events.put(('status',text)),
                                     changed=lambda kind,value:route_put('route_'+kind,value))
                    else:
                        s=start_live(key,package=initial_package,seconds=0,simulated=simulated,native_route=native_route,
                                     on_session=selected,
                                     status=lambda text:events.put(('status',text)),
                                     changed=lambda kind,value:route_put('route_'+kind,value))
                else:
                    s=Session(key,gameplay=True,seconds=0,adopt=adopt,status=lambda text:events.put(('status',text)))
                    state['session']=s
                    if startup_cancel.is_set():raise InterruptedError('Startup was cancelled.')
                    s.start()
                if startup_cancel.is_set():raise InterruptedError('Startup was cancelled.')
                if hasattr(s,'default_right_z'):game.right=replace(game.right,z=s.default_right_z)
                if test_input:
                    s.report['input_via']=VIA;s._save()
                if hasattr(s,'set_button_press_mode'):s.set_button_press_mode(state.get('button_press','auto'))
                state['sender']=InputSender(s,lambda error:events.put(('input_error',error)))
                state['sender'].submit(game.sample(),tuple(view))
                # Section 1 of the launcher: video settings and displays off, set before the picture starts.
                for name,value in (session_options or {}).items():setattr(s,name,value)
                # Trial option: ask Home to hold a CPU level; the widget restores the original pair when the session ends.
                if getattr(s,'home_cpu_level',None) is not None and getattr(s,'home_widget',None):s.home_widget.set_cpu_level(s.home_cpu_level)
                if live:
                    from following_video import FollowingVideo
                    if state.get('picture_window'):from fast_picture import FollowingVideo
                    with early_video_lock:
                        if state.get('video') is None or state['video'].session is not s:state['video']=FollowingVideo(s,view=state.get('video_view','2d')).start()
                    if getattr(s,'panels_off',False):
                        from panels_off import PanelsOff
                        first_video=state.get('video')
                        def displays_off_after_first_picture(s=s,video=first_video):
                            # Turned off before the first picture, display 0 sent no frame for about two
                            # minutes in picture-only mode (nothing moved on it); the displays go off once the picture
                            # runs, after 10 s at most.
                            deadline=time.monotonic()+10
                            while time.monotonic()<deadline and not s.closed and not state['closing']:
                                try:
                                    if video is None or video.latest() is not None:break
                                except Exception:break
                                time.sleep(.2)
                            if not s.closed and not state['closing']:PanelsOff(s).start()
                        threading.Thread(target=displays_off_after_first_picture,daemon=True).start()
                else:
                    from following_video import FollowingVideo
                    if state.get('picture_window'):from fast_picture import FollowingVideo
                    state['video']=FollowingVideo(s,view=state.get('video_view','2d')).start()
                no_sound=None
                if getattr(s,'audio_options',None):
                    # No speakers or headphones that open is no reason to have no session.
                    before=list(getattr(s,'previews',None) or [])
                    try:
                        from scrcpy_audio import start_session_audio
                        audio_commands.adopt(start_session_audio(s,s.audio_options),s.audio_options)
                    except Exception as sound:
                        no_sound=str(sound).strip() or type(sound).__name__
                        s.report['sound_not_started']=no_sound
                        for left in [item for item in (getattr(s,'previews',None) or []) if not any(item is known for known in before)]:
                            try:
                                if left.stop():s.previews.remove(left)
                            except Exception:pass
                events.put(('ready',None))
                if no_sound:events.put(('status','Sound could not start on this PC, so the session goes on without it. '+no_sound))
            except Exception as exc:
                from deovr_session import PhysicalControllerUnavailable
                s=state['session']
                if isinstance(exc,InterruptedError) and startup_cancel.is_set():
                    errors=s.close() if s else []
                    events.put(('stopped',errors));return
                if isinstance(exc,PhysicalControllerUnavailable):
                    state['unavailable_reason']=str(exc)
                    if s:s.report['startup_unavailable']=str(exc)
                else:state['failure']=str(exc)
                if state['sender']:state['sender'].stop();state['sender']=None
                if s:s.close()
                events.put(('failed',None));raise
            finally:state['busy']=False
        background(work)
    def stop():
        release()
        if state.get('stopping'):return
        stop_msg='Stopping mirror…' if state.get('guest_mirror') else 'Stopping session…'
        # Do not advertise a controllable session or invite input while disconnecting.
        mode_status.set('')
        shortcut_tip.set('')
        status.set(stop_msg)
        notify=state.get('notify_view')
        if notify:notify(stop_msg)
        if media['job'] is not None:media['job'].request_stop('session_closed')
        if state.get('audio_changing',False):
            window.after(200,stop);return
        if state['busy'] or state['switching']:
            # A control switch in progress is cancelled like a start-up, then the session closes.
            cancel_startup()
            window.after(200,stop);return
        state['stopping']=True
        state['busy']=True
        refresh_switches()
        try:
            phase('stopping',control_available=False)
        except OSError:
            # A status file locked by a reader must not interrupt restoration.
            pass
        app_window=state.get('window_video');state['window_video']=None
        standby_window=state.pop('standby_window',None)
        standby_inflight=state.pop('standby_inflight',None)
        if standby_inflight is not None:
            with standby_inflight['lock']:
                standby_inflight['taken']=True
                if standby_inflight['stream'] is not None and standby_window is None:
                    standby_window=standby_inflight['stream'];standby_inflight['stream']=None
        for w in (app_window,standby_window):
            if w is not None and hasattr(w,'begin_stop'):
                try:w.begin_stop()
                except Exception:pass
        def work():
            sender=state['sender'];state['sender']=None
            if sender:sender.stop()
            s=state['session']
            if state.get('settings_open') and s is not None and hasattr(s,'shell'):
                # The headset's Settings panel opened from this window closes with the session.
                try:
                    from headset_panel import send
                    send(s.shell,'close')
                except Exception:pass
                state['settings_open']=False
            app_threads=[]
            for w in (app_window,standby_window):
                if w is not None:
                    def _stop_window(target=w):
                        try:target.stop()
                        except Exception:pass
                    t=threading.Thread(target=_stop_window,daemon=True)
                    t.start();app_threads.append(t)
            if standby_inflight is not None:
                def _stop_inflight(box=standby_inflight):
                    box['done'].wait(8)
                    with box['lock']:
                        late=box['stream'];box['stream']=None
                    if late is not None:
                        try:late.stop()
                        except Exception:pass
                t=threading.Thread(target=_stop_inflight,daemon=True)
                t.start();app_threads.append(t)
            # A failed close still ends the stop: otherwise 'stopping' stays set and Stop session does nothing again.
            try:errors=s.close() if s else []
            except Exception as exc:errors=['session close failed: '+str(exc)]
            for t in app_threads:t.join(timeout=15)
            state['video']=None;events.put(('stopped',errors));state['stopping']=False;state['busy']=False
        background(work)
    def pulse(control):
        if state.get('guest_mirror'):return
        if refuse_early_input():return
        step=state.get('turn_step')
        if step is not None and step(control):return
        # control is the input the button's key drives (CONTROLLER_BUTTONS).
        sender=state['sender']
        if sender is None:return
        sender.resume() # a toolbar click is an explicit new gesture
        if control=='f':
            # F toggles the grip: the button presses and releases F, so the grip stays as the key leaves it.
            hold(game,'f',True);hold(game,'f',False);publish();return
        left,right=game.sample();pressed=pressed_sample(game,control)
        sender.pulse(pressed,(left,right))

    def headset_menu():
        if state.get('guest_mirror') or state['busy'] or state['switching'] or state['closing']:
            return
        if controllers_menu():
            if refuse_early_input():return
            sender=state['sender']
            sender.resume()
            hold(game,'tab',True);publish()
            status.set('Holding the headset Menu…')
            def release():
                hold(game,'tab',False)
                if state['sender'] is not None and not state['closing']:publish()
                status.set('Headset Menu sent.')
            window.after(1500,release)
            return
        if not mirrored_menu():
            return
        s=state['session']
        state['busy']=True
        refresh_switches()
        status.set('Holding the headset Menu…')

        def work():
            try:
                from pcvr_headset_simulator import press_headset_menu
                press_headset_menu(s)
            except Exception as error:
                events.put(('headset_menu_done',str(error)))
            else:
                events.put(('headset_menu_done',None))

        background(work)
    start_button=None;stop_button=None
    for label,command in [('Start',start),('Stop session',stop)]:
        # Start is drawn like the launcher's main buttons: rounded, with the accent gradient.
        widget=layout.gradient_button(bar,text=label,command=command) if label=='Start' else ttk.Button(bar,text=label,command=command,style='Control.TButton')
        if label=='Start':
            start_button=widget
            # A Canvas is not a button to the general help visitor, so its help is set here.
            from hover_help import purpose
            layout.help(widget,purpose('TButton',label,'play'))
        else:
            stop_button=widget
        place_control(widget,1,0 if label=='Start' else 1)
    # One button captures the mouse and, while it is captured, releases it (the Right Ctrl + Esc shortcut does the same).
    capture_text=tk.StringVar(value='Capture mouse')
    capture_button=place_control(ttk.Button(modes,textvariable=capture_text,command=lambda:release() if raw.active else capture(),style='Control.Small.TButton'),2,0)
    keys_button=place_control(ttk.Button(modes,text='Keys',command=toggle_keys,style='Control.TButton'),2,1)
    from hover_help import HoverHelp,TEXT
    import session_options as saved_options
    press_labels={'auto':'Button press: Automatic','short':'Button press: Short','long':'Button press: Long'}
    press_notes={
        'auto':'Button press: Automatic · adjusts to the app speed.',
        'short':'Button press: Short · presses reach the game sooner. If the app misses presses, go back to Automatic.',
        'long':'Button press: Long · holds quick taps longer for slower apps.',
    }
    state['button_press']=saved_options.load().get('button_press','auto')
    press_choice=tk.StringVar(value=press_labels[state['button_press']])
    press_combo=ttk.Combobox(modes,textvariable=press_choice,values=list(press_labels.values()),state='readonly',width=1,style='Control.TCombobox')
    place_control(press_combo,7,0,2)
    layout.help(press_combo,TEXT['buttonPress'])
    def apply_button_press(mode):
        if state.get('guest_mirror'):return
        if mode not in press_labels:raise ValueError('Unknown button press mode.')
        press_choice.set(press_labels[mode])
        state['button_press']=mode
        try:saved_options.update({'button_press':mode})
        except Exception:pass
        current=state['session']
        if current is not None and hasattr(current,'set_button_press_mode'):
            current.set_button_press_mode(mode)
        status.set(press_notes[mode])
    def change_button_press(event=None):
        selected=next(key for key,label in press_labels.items() if label==press_choice.get())
        if selected==state.get('button_press'):return
        apply_button_press(selected)
    press_combo.bind('<<ComboboxSelected>>',change_button_press)
    view_labels={'2d':'2D · left eye','half_sbs':'3D · Half SBS'}
    view_choice=tk.StringVar(value=view_labels[video_view])
    view_combo=ttk.Combobox(capture_row,textvariable=view_choice,values=list(view_labels.values()),state='readonly',width=1,style='Control.TCombobox')
    place_control(view_combo,3,0,2)
    layout.help(view_combo,TEXT['videoView'])
    def change_video_view(event=None):
        selected=next(key for key,label in view_labels.items() if label==view_choice.get())
        if selected==state['video_view']:return
        current=state['session']
        if current is not None and getattr(current,'cursor',None):current.cursor.submit('cancel',0,0,None)
        state.update(video_view=selected,image_rect=None,image_size=None,eye_rects=None,painted_frame=None,cursor_point=None)
        if state['video'] is not None:
            # The first 3D view restarts the stream with both eyes: about 8 s of a still picture.
            if selected=='half_sbs' and getattr(state['video'],'capture_pair',True) is False:
                state['status_before_3d']=status.get();status.set(VIEW_3D_WAIT)
            state['video'].set_view(selected)
    view_combo.bind('<<ComboboxSelected>>',change_video_view)
    # The mirror, changed while the session runs: the new one opens beside the old, whose picture stays meanwhile.
    mirror_labels=MIRROR_LABELS
    mirror_choice=tk.StringVar(value=mirror_label(session_options))
    mirror_combo=ttk.Combobox(capture_row,textvariable=mirror_choice,values=list(mirror_labels.values()),state='readonly',width=1,style='Control.TCombobox')
    place_control(mirror_combo,5,0,2)
    layout.help(mirror_combo,TEXT['videoMirror'])
    def change_mirror(event=None):
        if state.get('guest_mirror'):
            mirror_choice.set(MIRROR_LABELS['clean']);return
        selected=next(key for key,label in mirror_labels.items() if label==mirror_choice.get())
        current=state['session'];video=state['video']
        if current is not None:current.video_engine=selected
        if video is None or not hasattr(video,'set_engine'):return
        if getattr(current,'cursor',None):current.cursor.submit('cancel',0,0,None)
        if video.set_engine(selected):status.set('Changing to the %s mirror…'%('Raw' if selected=='clean' else 'Standard'))
    mirror_combo.bind('<<ComboboxSelected>>',change_mirror)
    def restore_fullscreen_capture():
        if not state.pop('fullscreen_capture_pending',False):return
        restore_gamepad=state.pop('fullscreen_gamepad_pending',False)
        if state['closing'] or state['sender'] is None:return
        try:
            raw.start()  # Refresh the HWND/clip and keep the existing foreground-only guard.
            canvas.focus_set();state['sender'].resume()
            if restore_gamepad:
                gamepad_use.set(True);gamepad[0].set_enabled(True,session=state['session'])
            status.set('Playing · RCtrl+Esc releases the mouse · Stop restores the headset')
        except Exception as exc:
            release();status.set(str(exc))
    def toggle_fullscreen():
        recapture=raw.active
        if recapture:
            restore_gamepad=gamepad[0].enabled
            release(gamepad_off=True)  # No held gesture crosses the window geometry change; the gamepad comes back after.
            state['fullscreen_capture_pending']=True
            state['fullscreen_gamepad_pending']=restore_gamepad
        hide_controls(window)
        dialog=keys_dialog[0]
        if dialog is not None and dialog.winfo_exists():dialog.destroy();keys_dialog[0]=None
        layout.toggle_fullscreen(canvas)
        state['seq']=-1
        if recapture:window.after_idle(restore_fullscreen_capture)
    place_control(ttk.Button(capture_row,text='Fullscreen (RCtrl+F)',command=toggle_fullscreen,style='Control.TButton'),4,0,2)
    hand_text = tk.StringVar(value='Mouse hand: Right (H)')
    def hand_label():
        # Cursor mode types H into the headset, so the label has no key there.
        s=state['session'];label='Mouse hand: ' + game.mouse_hand.title() + ' (H)'
        return keyless(label) if live and s is not None and control_of(s)=='cursor' else label
    def switch_mouse_hand():
        game.mouse_hand = 'left' if game.mouse_hand == 'right' else 'right'
        hand_text.set(hand_label())
    hand_choice = ttk.Button(status_panel, textvariable=hand_text, command=switch_mouse_hand, style='Control.Small.TButton')
    hand_choice.pack(fill='x', pady=(3,0))
    layout.help(hand_choice, 'Selects the controller moved by the mouse. Hold G to move its position. Release G to rotate it.')
    hand_rows={'left':0,'right':0}
    menu_hold=None
    qe_buttons={}
    hand_buttons=[]
    key_labels=[]  # (widget, label with its key): Cursor mode shows them without the key (keyless)
    for side,label,control in HEADSET_BUTTONS:
        index=hand_rows[side];hand_rows[side]+=1
        parent=hands[side]
        if live and control=='tab':
            parent=ttk.Frame(parent,style='Control.Group.TFrame')
            place_control(parent,index//2,index%2)
        widget=ttk.Button(parent,text=label,command=lambda control=control:pulse(control),
                          style='Control.Small.TButton' if control in ('control_l',1) else 'Control.TButton')
        hand_buttons.append(widget)
        if control in ('q','e'):qe_buttons[control]=widget
        if control=='control_l':widget.configure(text='Stick click\n(Left Ctrl)')
        elif control==1:widget.configure(text='Trigger\n(left click)')
        if control not in ('q','e'):key_labels.append((widget,widget.cget('text')))
        if live and control=='tab':
            widget.pack(fill='x')
            menu_hold=ttk.Button(parent,text='Long press',command=headset_menu,
                                 style='Control.LongPress.TButton',state='disabled')
            menu_hold.pack(fill='x',pady=(2,0))
        else:
            place_control(widget,index//2,index%2)
    actions=ttk.Frame(modes,style='Control.Group.TFrame')
    actions.grid(row=5,column=0,columnspan=2,sticky='ew')
    def toggle_gamepad():
        if state.get('guest_mirror'):gamepad_use.set(False);return
        try:
            if gamepad_use.get() and state['sender']:state['sender'].resume()
            gamepad[0].set_enabled(gamepad_use.get(),mode=gamepad_mode.get(),session=state['session'],display=getattr(state.get('window_video'),'display',None))
        except Exception as error:
            gamepad_use.set(False);gamepad_status.set(str(error))
    gamepad[0]=StandaloneGamepad(GamepadInput(game,publish,gamepad_status.set),gamepad_status.set)
    gamepad_row.columnconfigure(0,weight=0,uniform='');gamepad_row.columnconfigure(1,weight=1,uniform='')
    gamepad_box=place_control(ttk.Checkbutton(gamepad_row,text='Use gamepad (RCtrl+G)',variable=gamepad_use,command=toggle_gamepad,style='Control.Group.TCheckbutton'),0,0)
    gamepad_choice=ttk.Combobox(gamepad_row,textvariable=gamepad_mode,values=MODES,state='readonly',width=1,style='Control.TCombobox')
    place_control(gamepad_choice,1,0,2)
    gamepad_choice.bind('<<ComboboxSelected>>',lambda event:toggle_gamepad())
    gamepad_choice._pfdm_hover_help=HoverHelp(gamepad_choice,TEXT['gamepadMode'])
    ttk.Label(gamepad_row,textvariable=gamepad_status,wraplength=80,justify='left',style='Control.Group.TLabel').grid(row=0,column=1,sticky='ew')
    def centre():
        if refuse_early_input():return
        aim.update(model=None,samples=None,ready_after=None)
        game.left=Hand(x=-.15);game.right=Hand();publish()
    centre_button=ttk.Button(hands['right'],text='Reset controllers (Z)',command=centre,style='Control.TButton')
    place_control(centre_button,(hand_rows['right']+1)//2,0,2);key_labels.append((centre_button,'Reset controllers (Z)'))
    def front_view():
        if refuse_early_input():return
        view[:]=[0,0];publish(True)
    def toggle_look():
        if not look.get():state['view_drag']=None
        # Say what the mouse does now.
        status.set('Mouse turns the view · drag on the picture, or capture the mouse and move it · M switches back' if look.get()
                   else 'Mouse aims the controller · hold the right button to turn the view · M switches')
        publish()
    look_box=ttk.Checkbutton(actions,text='Mouse turns the view (M)',variable=look,command=toggle_look,style='Control.Group.TCheckbutton')
    front_button=ttk.Button(actions,text='Reset mouse/keyboard view (Home)',command=front_view,style='Control.TButton')
    key_labels.extend([(look_box,'Mouse turns the view (M)'),(front_button,'Reset mouse/keyboard view (Home)')])
    if not (live and app=='observe' and simulated):
        look_box.pack(fill='x',pady=(0,1));front_button.pack(fill='x',pady=(0,2))
    # Home handles the headset's Settings panel. A second press asks Home to close it.
    settings_panel={'open':False}
    def headset_settings():
        s=state['session']
        if state.get('guest_mirror') or not live or s is None or getattr(s,'closed',False) or state['closing'] or not hasattr(s,'shell'):return
        action='close' if settings_panel['open'] else 'open'
        def work():
            from headset_panel import send
            send(s.shell,action)
            events.put(('headset_settings',action))
        background(work)
    headset_settings_button=None
    if live:
        ttk.Button(status_panel,text='Headset settings',command=headset_settings,style='Control.TButton').pack(fill='x',pady=(0,2))
        headset_settings_button=status_panel.winfo_children()[-1]
    # The headset's own displays during the session: off saves power, on lets someone wear the headset and see.
    # The launcher's "Turn off headset displays" only chooses how the session starts; this switches while it runs.
    def headset_displays():
        s=state['session']
        if state.get('guest_mirror') or not live or s is None or getattr(s,'closed',False) or state['closing'] or not hasattr(s,'previews'):return
        from panels_off import PanelsOff
        running=[item for item in s.previews if isinstance(item,PanelsOff) and item.process is not None]
        def work():
            if running:
                for item in running:item.stop()
                events.put(('headset_displays_changed',True))
                events.put(('status','Headset displays are on. Press the "Headset displays on / off" button again to turn them off.'))
            else:
                # The helper takes some seconds to connect: say so, then confirm when the displays are really off.
                events.put(('status','Turning the headset displays off…'))
                helper=PanelsOff(s);helper.start()
                deadline=time.monotonic()+20
                while time.monotonic()<deadline and not helper.report.get('turned_off') and helper.process is not None and helper.process.poll() is None:
                    time.sleep(.3)
                if helper.report.get('turned_off'):
                    events.put(('headset_displays_changed',False))
                    events.put(('status','Headset displays are off. Press the "Headset displays on / off" button again to turn them on.'))
                else:
                    events.put(('status','The headset displays could not be turned off. Press the "Headset displays on / off" button to try again.'))
        background(work)
    headset_displays_button=None
    if live:
        ttk.Button(status_panel,text='Headset displays on / off',command=headset_displays,style='Control.TButton').pack(fill='x',pady=(0,2))
        headset_displays_button=status_panel.winfo_children()[-1]
    # A headset resting at an angle sends a tilted picture. Ticking this reads the tilt once and shows the picture
    # level; clicks are turned back by the same angle. The tilt is read only with a picture already arriving: the
    # same read during a cold start of Home took the headset runtime down four times.
    straighten_choice=tk.BooleanVar(value=False)
    def straight_xy(x,y):
        active=state.get('straight')
        return unstraightened_point(x,y,active[1],active[0],active[2]) if active else (x,y)
    def choose_straighten():
        if state.get('guest_mirror'):straighten_choice.set(False);return
        if not straighten_choice.get():
            state['straighten']=0;status.set('The picture is shown as the headset sends it.');return
        s=state['session']
        if not live or s is None or getattr(s,'closed',False) or state['closing'] or not hasattr(s,'shell') or state.get('painted_frame') is None:
            straighten_choice.set(False);status.set('Wait for the headset picture, then tick Straighten picture on PC again.');return
        def work():
            # The head pose from the tracking library, not the VR runtime's dump.
            try:
                import head_pose
                roll=roll_degrees(head_pose.read(s))
            except Exception:roll=None
            events.put(('straighten',roll))
        background(work)
    straighten_box=None
    if live:
        straighten_box=ttk.Checkbutton(status_panel,text='Straighten picture on PC',variable=straighten_choice,command=choose_straighten,style='Control.Group.TCheckbutton')
        straighten_box.pack(fill='x',pady=(0,2))
    level_labels={'off':'Adjust horizon in headset: Off','fixed':'Adjust horizon in headset: Fixed','follow_head':'Adjust horizon in headset: Follow head'}
    def format_deg(val):
        v=round(float(val)*2.0)*0.5
        return ('+%.1f°'%v) if v>0 else ('%.1f°'%v)
    init_opts=saved_options.load()
    state['level_view_mode']=init_opts.get('level_view_mode','off')
    state['level_view_degrees']=float(init_opts.get('level_view_degrees',0.0))
    roll_mode_choice=tk.StringVar(value=level_labels[state['level_view_mode']])
    roll_deg_var=tk.DoubleVar(value=state['level_view_degrees'])
    roll_deg_text=tk.StringVar(value=format_deg(state['level_view_degrees']))
    roll_scale=None;roll_combo=None
    def refresh_roll_ui():
        roll_deg_text.set(format_deg(state['level_view_degrees']))
        if roll_scale is not None:
            roll_scale.configure(state='disabled' if state.get('guest_mirror') else ('normal' if state['level_view_mode']!='off' else 'disabled'))
    def show_level_view(mode,deg):
        state['level_view_mode']=mode
        state['level_view_degrees']=deg
        roll_mode_choice.set(level_labels[mode])
        roll_deg_var.set(deg)
        refresh_roll_ui()
    def apply_level_view(mode,degrees=None):
        if state.get('guest_mirror'):return
        if mode not in level_labels:raise ValueError('Unknown level view mode.')
        deg=state['level_view_degrees'] if degrees is None else round(max(-2.0,min(2.0,float(degrees)))*2.0)*0.5
        if deg==0.0:deg=0.0
        show_level_view(mode,deg)
        try:saved_options.update({'level_view_mode':mode,'level_view_degrees':deg})
        except Exception:pass
        if mode=='off':
            status.set('Adjust horizon in headset: Off · horizon left as the headset sends it.')
        elif mode=='fixed':
            status.set('Adjust horizon in headset: Fixed (%s) · experimental, up to 2°: levelled straight ahead; the tilt can change as you turn.'%format_deg(deg))
        else:
            status.set('Adjust horizon in headset: Follow head (%s) · experimental, up to 2°: the tilt can still change as you turn.'%format_deg(deg))
    def on_roll_combo(event=None):
        selected=next(k for k,lbl in level_labels.items() if lbl==roll_mode_choice.get())
        if selected!=state.get('level_view_mode'):
            apply_level_view(selected)
    def on_roll_scale(val=None):
        snapped=round(float(roll_deg_var.get())*2.0)*0.5
        if snapped==0.0:snapped=0.0
        if abs(snapped-state.get('level_view_degrees',0.0))>1e-6:
            apply_level_view(state['level_view_mode'],snapped)
    if live:
        roll_combo=ttk.Combobox(status_panel,textvariable=roll_mode_choice,values=list(level_labels.values()),state='readonly',width=1,style='Control.TCombobox')
        roll_combo.pack(fill='x',pady=(2,1))
        roll_combo.bind('<<ComboboxSelected>>',on_roll_combo)
        layout.help(roll_combo,TEXT['levelHeadsetView'])
        roll_row=ttk.Frame(status_panel,style='Control.Group.TFrame')
        roll_row.pack(fill='x',pady=(0,2))
        roll_scale=tk.Scale(roll_row,from_=-2.0,to=2.0,resolution=0.5,orient='horizontal',variable=roll_deg_var,
                            command=on_roll_scale,showvalue=False,highlightthickness=0,bd=0,sliderlength=16,length=120,
                            bg=window_theme.PANEL,fg=window_theme.TEXT,troughcolor=window_theme.RAISED,activebackground=window_theme.TEAL)
        roll_scale.pack(side='left',fill='x',expand=True)
        layout.help(roll_scale,TEXT['levelHeadsetDegrees'])
        ttk.Label(roll_row,textvariable=roll_deg_text,width=6,anchor='e',style='Control.Group.TLabel').pack(side='right',padx=(4,0))
        refresh_roll_ui()
    def fail_initial_cursor(error, *, can_switch=True):
        state['initial_cursor']=False
        retry='Return to Home, then press the "Cursor mode" button to try again.' if can_switch else 'Press the "Stop session" button, return to Home, and start Cursor mode again.'
        # A reason that already says what to do is shown instead of the generic advice (for example "Leftovers
        # from a previous session… Click Take back headset control" would otherwise be hidden behind "Return to Home").
        if any(hint in str(error) for hint in ('Take back headset control','charger','dock','Stop session')):retry=str(error)
        state['cursor_start_error']="Cursor mode couldn't start. "+retry
        state['cursor_start_detail']=error
        status.set(error)
        present_mode('')
        refresh_switches()
        s=state['session']
        if s is not None and getattr(s,'input_ready',False) and not state.get('failure'):
            # Motion controllers already work in the app in front: the session is usable, so say so
            # instead of staying in preparation (the app list and the other requests wait for this).
            present_mode('Mode: Motion controllers · '+window_theme.app_name(s.observed_package)+' · controllable')
            phase('window_ready',session=s.id,current_app=s.observed_package,mode=s.mode,
                  control_available=s.input_ready,manual_override=getattr(s,'manual_cursor_override',False))
        write_status()

    def initial_cursor_switch(tries=0):
        s=state['session']
        if not state['initial_cursor'] or state['closing'] or state.get('failure'):return
        if s is not None and s.mode=='cursor':
            state['initial_cursor']=False
            return
        # A settled immersive app cannot switch to Cursor here. Release the
        # Home button now, but keep waiting while the foreground is changing.
        if (s is not None and not state['busy'] and not state.get('switching')
                and s.input_ready and s.video_ready and not getattr(s,'mode_changing',False)
                and s.active_package and s.active_package!=HOME and s.active_package==s.observed_package):
            fail_initial_cursor(CURSOR_NEEDS_HOME)
            return
        if tries>150:
            fail_initial_cursor(CURSOR_NEEDS_HOME)
            return
        if (s is not None and not state['busy'] and not state.get('switching') and
                s.input_ready and not s.video_ready and s.active_package==HOME):
            video=state.get('video',True)
            video_err=getattr(video,'error',None) if (video is not True and video is not None) else None
            # A picture that has not been created yet (None) is still starting, not stopped: it waits like any other
            # start. Only a closed or failed picture ends the wait at once.
            if video is not None and (getattr(video,'closed',False) or video_err):
                detail=('The headset picture stopped ('+str(video_err)+'). Press the "Stop session" button and start again.'
                        if video_err else
                        'The headset picture stopped before Cursor mode was ready. Press the "Stop session" button and start again.')
                fail_initial_cursor(detail,can_switch=False)
                return
        if (s is None or state['busy'] or state.get('switching') or
                not s.input_ready or not s.video_ready or s.active_package!=HOME):
            window.after(400,lambda:initial_cursor_switch(tries+1));return
        if not switchable():
            fail_initial_cursor(CURSOR_NEEDS_HOME,can_switch=False)
            return
        apply_control('cursor')
    home_modes=not (app=='observe' and (simulated or initial_package in DEOVR_PACKAGES))
    # Cursor mode and Motion controllers mode (made below) change the mode; there is no third button that does the same.
    mode_button=None
    def show_home():
        if state.get('guest_mirror') or not state['session'] or state['busy'] or state['switching']:return
        if control_off():status.set(CONTROL_OFF);return
        background(state['session'].show_home)
    home_button=None
    if live:home_button=place_control(ttk.Button(modes,text='Home (RCtrl+H)',command=show_home,style='Control.TButton'),4,0,2)
    # Control on, off and between modes in this same window, as the launcher's buttons do:
    # the button of the mode already on switches control off; the picture keeps running.
    commands=ControlCommands(run_folder if live else None)
    switch_buttons={}
    system_dialog_button=None;type_text_button=None
    def switch_label(target,on):
        name='Cursor mode' if target=='cursor' else 'Motion controllers mode'
        return 'Turn off '+name if on else name
    def switchable():
        if state.get('guest_mirror') or state.get('stopping'):return False
        s=state['session'];return live and s is not None and not s.closed and hasattr(s,'enable_input')
    def show_switch_notice():
        # Route events keep mode_status current behind the transition, even if a switch fails.
        notice=state.get('switch_notice')
        if not notice:return
        if state['switching'] and not state.get('stopping'):
            mode_line.configure(textvariable='',text=notice)
        else:
            state.pop('switch_notice')
            mode_line.configure(textvariable=mode_status)
        if not state.get('lost_notice') and not switch_off_state[0]['waiting_for_controllers_off']:
            preparing.configure(text=state.get('switch_notice','Preparing controls…'))
    def refresh_switches():
        show_switch_notice()
        if state.get('guest_mirror'):
            for target,widget in switch_buttons.items():
                widget.configure(text=switch_label(target,False),state='disabled',style='Control.TButton')
            if menu_hold is not None:menu_hold.configure(state='disabled')
            for widget in (system_dialog_button,type_text_button,home_button,straighten_box):
                if widget is not None:widget.configure(state='disabled')
            if start_button is not None:
                active_run=bool(state['busy'] or (state['session'] is not None and not state['session'].closed))
                start_button.configure(state='disabled' if active_run else 'normal')
            shortcut_tip.set('' if state.get('stopping') else GUEST_TIP)
            return
        current=control_of(state['session']);ready=switchable() and not state.get('initial_cursor') and not state['busy'] and not state['switching'] and not state['closing']
        can_retry=live and (state['session'] is None or state['session'].closed) and not state['busy'] and not state['switching'] and not state['closing'] and bool(state.get('failure') or state.get('unavailable_reason'))
        for target,widget in switch_buttons.items():
            # The button of the mode that is on says what another click does.
            widget.configure(text=switch_label(target,ready and current==target),state='normal' if (ready or can_retry) else 'disabled',style='Control.Primary.TButton' if ready and current==target else 'Control.TButton')
        if menu_hold is not None:
            menu_hold.configure(state='normal' if ready and (mirrored_menu() or controllers_menu()) else 'disabled')
        can_control=ready and not control_off() and not state.get('failure') and not state.get('unavailable_reason')
        for widget in (system_dialog_button,type_text_button,home_button):
            if widget is not None:widget.configure(state='normal' if can_control else 'disabled')
        if straighten_box is not None:
            straighten_box.configure(state='normal' if ready and not state.get('failure') else 'disabled')
        if start_button is not None:
            active_run=bool(state['busy'] or (state['session'] is not None and not state['session'].closed))
            start_button.configure(state='disabled' if active_run else 'normal')
        if state.get('stopping') or state['switching']:shortcut_tip.set('')
        elif current=='cursor':shortcut_tip.set('Tip: Click image directly · Right-click Back · Middle-click Home')
        elif current=='controllers':shortcut_tip.set('Tip: Capture mouse to aim · RCtrl+Esc releases · Keys shows all shortcuts')
        else:shortcut_tip.set('Tip: Pick Cursor or Motion controllers to control · RCtrl+F fullscreen')
    def control_report():
        guest_now=bool(state.get('guest_mirror'))
        return {'control':'view' if guest_now else ('preparing' if state.get('initial_cursor') else control_of(state['session'])),
                'switching':False if guest_now else state['switching'],'switchable':switchable(),
                **({'guest_mirror':True,'view_only':True} if guest_now else {}),
                **({'closed_windows':state['closed_windows']} if state.get('closed_windows') else {}),
                'cursor_start_error':state.get('cursor_start_error'),'cursor_start_detail':state.get('cursor_start_detail'),**commands.ack}
    control_status[0]=control_report
    def wait_then_cursor(s):
        # The same conditions as the launcher's Cursor mode start: Home in front, input ready, a new picture.
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            if s.closed or s.follow_stop.is_set():raise InterruptedError('Control switch was cancelled.')
            if s.input_ready and s.video_ready and s.active_package==HOME and not getattr(s,'mode_changing',False):
                if s.mode != 'cursor':
                    s.request_mode('cursor',manual=True)
                return
            time.sleep(.1)  # Only flags are read, the Cursor starts as soon as they are set
        raise RuntimeError(CURSOR_NEEDS_HOME)
    def wait_then_ready(s):
        # After fixing tracking the Home may restart: the same wait for it as the Cursor mode start has, up to 60 s.
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            if s.closed or s.follow_stop.is_set():raise InterruptedError('Control switch was cancelled.')
            if s.input_ready and s.video_ready and not getattr(s,'mode_changing',False):return
            time.sleep(.1)
        raise RuntimeError('The headset did not settle after fixing tracking. Press the "Motion controllers mode" or "Cursor mode" button to take control again.')
    def apply_control(target,sequence=None,replace_route=False,reconnect=False,destination=None):
        if state.get('guest_mirror'):
            error='This mirror is view-only while PC VR Direct is connected.'
            if sequence is not None:commands.finish(sequence,error);write_status()
            status.set(error);return False
        s=state['session']
        if (live and not replace_route and not reconnect and target in ('cursor','controllers')
                and (s is None or s.closed) and not state['busy'] and not state['switching'] and not state['closing']
                and (state.get('failure') or state.get('unavailable_reason'))):
            if sequence is not None:commands.finish(sequence);write_status()
            return retry_from_canvas(target)
        if not switchable() or state['busy'] or state['switching'] or state['closing']:
            error='Control cannot be switched now: the session is starting, switching or stopping.'
            if sequence is not None:commands.finish(sequence,error);write_status()
            status.set(error);return False
        if not reconnect:state['reconnect']=None  # a press of the person's own ends the automatic reconnection
        try:step='route' if replace_route else plan(control_of(s),target)
        except ValueError as exc:
            if sequence is not None:commands.finish(sequence,str(exc));write_status()
            return False
        if step is None:
            if sequence is not None:commands.finish(sequence);write_status()
            return False
        state['switching']=True
        state['cursor_start_error']=None;state['cursor_start_detail']=None
        if not reconnect:state['lost_notice']=False
        release();blocked_keys.update(game.keys);blocked_buttons.update(game.mouse_buttons);game.release()
        if state['sender']:state['sender'].discard_pending()
        aim.update(model=None,samples=None,ready_after=None);system_prompt.pack_forget()
        state['switch_notice']=('Input paused · '+destination if destination else
                                RECONNECTING if reconnect else 'Switching control off…' if step=='off'
                                else 'Preparing Cursor mode…' if target=='cursor' else 'Preparing Motion controllers…')
        status.set('')
        refresh_switches();write_status()
        def work():
            error=None;cleanup_failed=False
            try:
                if step=='off':s.disable_input()
                elif step=='route':
                    # Control remains on across a backend change. Do not
                    # transiently put a 6DoF app into the view-only 3DoF choice.
                    # Both controllers whatever the target: a cursor session can follow an immersive app
                    # (Virtual Desktop opens its menu with the left Menu button).
                    if getattr(s, 'native_route', False):
                        s.both = True
                    s.disable_input(restore_tracking=False)
                    s.enable_input()
                elif step=='on':
                    if getattr(s, 'native_route', False):
                        s.both = True
                    if target=='cursor' and not reconnect:
                        s.enable_input(cursor_only=True)
                    else:
                        s.enable_input()
                    if target=='cursor':wait_then_cursor(s)
                    elif reconnect:wait_then_ready(s)
                else:s.request_mode('cursor' if target=='cursor' else 'hand',manual=True)
            except Exception as exc:
                from simulated_session import InputCleanupError
                error=str(exc);cleanup_failed=isinstance(exc,InputCleanupError)
            events.put(('control_done',(sequence,error,cleanup_failed)))
        threading.Thread(target=work,daemon=True).start()
        return True  # started: a control_done will follow
    def start_tracking_reconnect(reason):
        """After a tracking repair or docking, restore the previous mode once. The
        session says whether and which (tracking_reconnect_plan); a controller switched on, Stop or a mode the person
        already chose all give None."""
        s=state['session']
        if not str(reason or '').startswith(('Fixing tracking', 'Controller charging')) or s is None or not hasattr(s,'tracking_reconnect_plan'):return False
        target=s.tracking_reconnect_plan()
        if target is None:return False
        state['reconnect']={'session':s,'target':target,'tries':0,'running':False,'reason':reason}
        preparing.configure(text=RECONNECTING);status.set(RECONNECTING)
        window.after(RECONNECT_FIRST_WAIT_MS,reconnect_step)
        return True
    def reconnect_step():
        r=state.get('reconnect');s=state['session']
        if r is None or r['session'] is not s or s is None or s.closed or state['closing'] or control_of(s)!='view':
            state['reconnect']=None;return
        repairing=getattr(s,'tracking_repair_running',None)
        if state['busy'] or state['switching'] or state.get('tracking_repairing') or (repairing is not None and repairing()):
            window.after(1000,reconnect_step);return  # the repair (or its Home restart) is still going
        r['tries']+=1;r['running']=True
        if not apply_control(r['target'],reconnect=True):
            # Nothing started, so no control_done will come: end the reconnection here, with the old sentence.
            r['running']=False;reconnect_give_up(r['reason'])
    def reconnect_give_up(reason):
        """The reconnection is over without control: the notice and the status line say why (the old sentences)."""
        state['reconnect']=None;state['lost_notice']=True
        preparing.configure(text=lost_notice_text(reason));status.set(reason);refresh_controls()
        return True
    def reconnect_done(error):
        """What the window's tick does with the result of its own reconnection attempt; True when it handled the result."""
        r=state.get('reconnect')
        if r is None or not r['running']:return False
        r['running']=False
        if not error or control_of(state['session'])!='view':
            # Done, or control is on in another way than planned (Cursor mode refused outside the Home): the usual
            # control-on path says what is there; no second try.
            state['reconnect']=None;state['lost_notice']=False
            return False
        s=state['session']
        if 'physical controller' in str(error).lower() or (getattr(s,'report',None) or {}).get('physical_controller_took_over'):
            # A controller switched on while control came back is the person's: no more tries against it, and the
            # words are the ones for a controller (not for fixing tracking).
            return reconnect_give_up(CONTROL_LOST)
        if r['tries']<RECONNECT_TRIES:
            # The Home may still be restarting after the tracking toggle: try again a little later.
            status.set(RECONNECTING);window.after(RECONNECT_RETRY_MS,reconnect_step)
            return True
        return reconnect_give_up(r['reason'])
    def on_control_lost(value):
        # A physical controller took control, or fixing tracking ended the virtual ones: the same picture-only state as
        # "Turn off motion control", with the reason on the notice over the image until control is switched on again
        # (after fixing tracking it comes back by itself: start_tracking_reconnect).
        release();game.release()
        if state['sender']:state['sender'].discard_pending()
        s=state['session'];state['lost_notice']=True
        preparing.configure(text=lost_notice_text(value),background='#7a5200',font=('Segoe UI',16,'bold'),pady=12)
        refresh_controls();refresh_switches()
        present_mode(VIEW_MODE);status.set(value)
        phase('window_ready',session=s.id,current_app=None,mode=None,control_available=False)
        start_tracking_reconnect(value)
    def on_control_done(value):
        sequence,error,cleanup_failed=value
        pending=state.pop('deferred_hint',None)
        state['switching']=False;commands.finish(sequence,error)
        if error and state['initial_cursor']:
            fail_initial_cursor(error)
        s=state['session'];refresh_controls();refresh_switches()
        if cleanup_failed:
            # Never keep watching with an input route whose restoration is uncertain.
            state['reconnect']=None
            status.set('Control switch was not confirmed · stopping the session to restore the headset')
            write_status();state['closing']=True;stop()
        elif reconnect_done(error):
            pass
        elif control_off():
            present_mode(VIEW_MODE);status.set(error or view_status(s))
            phase('window_ready',session=s.id,current_app=None,mode=None,control_available=False)
        else:
            if auto_folded_view[0]:
                auto_folded_view[0]=False
                layout.restore_saved_panels(ensure_left_open=True)
            if error:status.set(error)
            elif pending and pending==(s.mode=='cursor',status.get()) and s.input_ready:
                status.set(control_hint(pending[0],state.get('window_video') or state['video'],sandbox=sandbox_input))
            write_status()
    if live:
        for target,label in (('cursor','Cursor mode'),('controllers','Motion controllers mode')):
            switch_buttons[target]=ttk.Button(modes,text=switch_label(target,False),command=lambda target=target:apply_control(toggle(control_of(state['session']),target)),style='Control.TButton')
            place_control(switch_buttons[target],0 if target=='cursor' else 1,0,2)
        refresh_switches()
    def media_current(s,video):
        return state['session'] is s and (state.get('window_video') or state['video']) is video and not s.closed and not state['closing']
    def save_image():
        # Keep this source even if Stop or a later session runs before the worker.
        s=state['session'];video=state.get('window_video') or state['video']
        if s is None or video is None or s.closed or state['closing']:
            status.set('Start mirroring before saving an image.');return
        try:source=video.capture_source() if hasattr(video,'capture_source') else video
        except Exception as exc:status.set('Save image: '+str(exc));return
        edges=list(s.report.get('cursor_window_edges',[]))
        def snapshot():
            try:
                stem=capture_stem('Pictures');source.save_snapshot(stem)
                media['last_folder']=stem.parent
                (s.output/'cursor-window-edges.json').write_text(json.dumps(edges,indent=2),encoding='utf-8')
                # Plain words: where it went, not the file's technical name.
                message='Screenshot saved in '+stem.parent.parent.name+'\\'+stem.parent.name+'.'
            except Exception as exc:message='Save image: '+str(exc)
            events.put(('media_result',(s,video,message)))
        background(snapshot)
        return {'accepted':True}
    def media_result(value):
        s,video,message=value
        if media_current(s,video):
            status.set(message)
            notify=state.get('notify_view')
            if notify:notify(message)
    def record_video():
        job=media['job']
        if job is not None and not job.done.is_set():
            job.request_stop('user_stop');status.set('Finishing video recording...');return {'accepted':True}
        if media['pending'] is not None:return {'accepted':False}
        s=state['session'];video=state.get('window_video') or state['video']
        if s is None or video is None or s.closed or state['closing']:
            status.set('Start mirroring before recording a video.');return {'accepted':False}
        try:source=video.capture_source() if hasattr(video,'capture_source') else video
        except Exception as exc:status.set('Record video: '+str(exc));return {'accepted':False}
        token=object();media.update(pending=token,session=s,video=video,job=None,last_report=None,has_keyframe=False)
        record_button.configure(text='Starting recording...',state='disabled')
        status.set('Waiting for a video keyframe · up to 10 seconds · video only')
        def work():
            job=None;error=None
            try:
                stem=capture_stem('Videos');media['last_folder']=stem.parent
                job=source.start_recording(stem,seconds=10)
                if not media_current(s,video):job.request_stop('session_closed')
            except Exception as exc:error=str(exc)
            events.put(('recording_started',(token,s,video,job,error)))
        background(work)
        return {'accepted':True}
    def recording_started(value):
        token,s,video,job,error=value
        if media['pending'] is not token:
            if job is not None:job.request_stop('session_changed')
            return
        media['pending']=None
        if not media_current(s,video):
            if job is not None:job.request_stop('session_changed')
            record_button.configure(text='Record 10 s',state='normal');return
        media['job']=job
        record_button.configure(text='Stop recording' if job is not None else 'Record 10 s',state='normal')
        status.set('Record video: '+error if error else 'Waiting for a video keyframe · video only · the "Stop recording" button ends it early')
    def where_saved(report):
        folder=media.get('last_folder')
        if folder is None:
            name=Path(str(report.get('view_file') or report.get('video_file') or ''))
            folder=name.parent if name.parent!=Path('.') else None
        return (folder.parent.name+'\\'+folder.name) if folder is not None else 'Videos'
    def poll_recording():
        job=media['job']
        if job is None:return
        if not job.done.is_set():
            if 'first_source_pts_us' in job.report and not media.get('has_keyframe'):
                media['has_keyframe']=True
                if media_current(media['session'],media['video']):status.set('Recording up to 10 seconds · video only · the "Stop recording" button ends it early')
            return
        media['job']=None;media['last_report']=dict(job.report)
        record_button.configure(text='Record 10 s',state='normal')
        if media_current(media['session'],media['video']):
            report=media['last_report']
            if report.get('error'):message='Record video: '+report['error']
            elif report.get('complete'):message='Video saved in '+where_saved(report)+'.'
            else:
                detail=f"{report.get('duration_seconds',0):.2f} s";reason=report.get('end_reason')
                if reason and reason!='user_stop':detail+='; '+reason.replace('_',' ')
                message='Short video saved ('+detail+') in '+where_saved(report)+'.'
            if report.get('view_needs_ffmpeg') and not report.get('error'):
                from media_components import FFMPEG_NOTE
                message+=FFMPEG_NOTE
            status.set(message)
            notify=state.get('notify_view')
            if notify:notify(message)
    def open_captures_folder():
        try:
            from video_recording import media_folder
            folder=media.get('last_folder') or media_folder('Pictures')
            folder.mkdir(parents=True,exist_ok=True)
            os.startfile(str(folder))
        except Exception as exc:status.set('Open captures folder: '+str(exc))
    place_control(ttk.Button(capture_row,text='Screenshot (RCtrl+S)',command=save_image,style='Control.TButton'),0,0,2)
    record_button=ttk.Button(capture_row,text='Record 10 s',command=record_video,style='Control.Small.TButton')
    place_control(record_button,1,0,2)
    open_folder_button=ttk.Button(capture_row,text='Open captures folder',command=open_captures_folder,style='Control.Small.TButton')
    place_control(open_folder_button,2,0,2)
    layout.help(open_folder_button,TEXT['Open captures folder'])
    view_bar=tk.Frame(canvas,background='#171a20',highlightbackground='#323842',highlightthickness=1,padx=8,pady=5)
    view_shot_button=ttk.Button(view_bar,text='Screenshot',command=save_image,style='Control.Small.TButton')
    view_shot_button.pack(side='left',padx=(0,6))
    layout.help(view_shot_button,TEXT['Screenshot'])
    view_record_button=ttk.Button(view_bar,text='Record 10 s',command=record_video,style='Control.Small.TButton')
    view_record_button.pack(side='left',padx=(0,6))
    layout.help(view_record_button,TEXT['Record 10 s'])
    def toggle_view_level():
        straighten_choice.set(not straighten_choice.get())
        choose_straighten()
        if not straighten_choice.get():notify_view(status.get())
    view_level_button=ttk.Button(view_bar,text='Straighten',command=toggle_view_level,style='Control.Small.TButton')
    if live and not is_guest:
        view_level_button.pack(side='left',padx=(0,6))
        layout.help(view_level_button,TEXT['Straighten'])
    view_stop_button=ttk.Button(view_bar,text='Stop session',command=stop,style='Control.Small.TButton')
    view_stop_button.pack(side='left',padx=(0,6))
    layout.help(view_stop_button,TEXT['Stop session'])
    def show_controls_from_view():
        auto_folded_view[0]=False
        layout.restore_saved_panels(ensure_left_open=True)
    view_show_button=ttk.Button(view_bar,text='Show controls',command=show_controls_from_view,style='Control.Small.TButton')
    view_show_button.pack(side='left')
    layout.help(view_show_button,TEXT['Show controls'])
    # Simple-view confirmation toast above view_bar so Screenshot / Record / Stop feedback is visible when the left panel is folded.
    view_toast=tk.Label(canvas,background='#171a20',foreground='#e2e5ea',font=('Segoe UI',9,'bold'),padx=12,pady=5,
                        highlightbackground='#f2b06a',highlightthickness=1)
    view_toast_seq=[0]
    def notify_view(message,ms=4500):
        if not message or not layout.folds.panels['left']:return
        view_toast_seq[0]+=1;seq=view_toast_seq[0]
        view_toast.configure(wraplength=max(100,canvas.winfo_width()-48))
        view_toast.configure(text=message)
        view_toast.place(relx=.5,rely=1.0,anchor='s',y=-max(48,view_bar.winfo_reqheight()+14))
        window.after(ms,lambda seq=seq:view_toast.place_forget() if view_toast_seq[0]==seq else None)
    state['notify_view']=notify_view
    view_buttons=view_bar.pack_slaves()
    def fit_view_bar():
        width=max(1,canvas.winfo_width()-20)
        columns=max(1,min(len(view_buttons),width//(max(b.winfo_reqwidth() for b in view_buttons)+6)))
        if getattr(view_bar,'columns',None)==columns:return
        view_bar.columns=columns
        if not any(button.winfo_manager()=='grid' for button in view_buttons):
            for button in view_buttons:button.pack_forget()
        for i,button in enumerate(view_buttons):
            button.grid(row=i//columns,column=i%columns,padx=3,pady=1,sticky='ew')
    def update_view_bar():
        has_err=bool(state.get('failure') or state.get('unavailable_reason'))
        want=(live and not test_input and not layout.fullscreen and control_off()
              and layout.folds.panels['left'] and layout.folds.panels['right']
              and not state['closing'] and not state.get('stopping') and not has_err and not quick_guide.winfo_manager())
        if want:
            level_text='Undo straighten' if straighten_choice.get() else 'Straighten'
            if view_level_button.cget('text')!=level_text:
                view_level_button.configure(text=level_text)
            rtext,rstate=str(record_button.cget('text')),str(record_button.cget('state'))
            if str(view_record_button.cget('text'))!=rtext or str(view_record_button.cget('state'))!=rstate:
                view_record_button.configure(text=rtext,state=rstate)
        if want:fit_view_bar()
        if want and not view_bar.winfo_manager():
            view_bar.place(relx=.5,rely=1.0,anchor='s',y=-10)
        elif not want and view_bar.winfo_manager():
            view_bar.place_forget()
        if not layout.folds.panels['left'] and view_toast.winfo_manager():
            view_toast.place_forget()
    layout.on_panels_changed=update_view_bar
    def show_opening(image,window_video):
        # The Clean mirror hides the headset's loading screen: while an app the Manager opened loads, say so.
        canvas.delete('opening')
        s=state['session'];opening=getattr(s,'app_opening',None) if s else None
        if not opening or window_video or getattr(state.get('video'),'engine',None)!='clean':return
        from clean_video import opening_note,picture_is_dark
        text,keep=opening_note(opening,picture_is_dark(image),time.monotonic())
        if not keep:s.app_opening=None
        if text:canvas.create_text(canvas.winfo_width()/2,canvas.winfo_height()/2,text=text,fill='#e8e8e8',font=('Segoe UI',15),tags='opening')
    def performance_reader():
        if state.get('guest_mirror'):return None
        s=state['session']
        if s is None or s.closed or state['busy'] or state['closing']:return None
        reader=telemetry['reader']
        if reader is None or reader.session is not s:
            from telemetry import SessionTelemetry
            reader=SessionTelemetry(s).start(visible=telemetry['visible'],csv_enabled=telemetry_csv.get())
            telemetry['reader']=reader
        return reader
    def performance_options():
        reader=performance_reader()
        if reader is not None:
            reader.configure(visible=telemetry['visible'],csv_enabled=telemetry_csv.get())
        return {'accepted':reader is not None}
    def toggle_performance():
        if state.get('guest_mirror'):return {'accepted':False}
        s=state['session']
        if state['busy'] and not state['closing']:
            telemetry['visible']=not telemetry['visible']
            performance_group.set_collapsed(not telemetry['visible'],persist=False)
            if telemetry['visible']:status.set('Performance will appear as soon as the session finishes starting.')
            return {'accepted':True}
        if s is None or s.closed or state['closing']:
            status.set('Start mirroring before reading performance.');return {'accepted':False}
        telemetry['visible']=not telemetry['visible']
        performance_group.set_collapsed(not telemetry['visible'])
        return performance_options()
    performance_group.command=toggle_performance
    performance_panel=performance_group.body
    performance_values=ttk.Label(performance_panel,textvariable=telemetry_text,wraplength=235,justify='left',style='Control.Group.TLabel')
    performance_values.pack(fill='x')
    performance_panel.bind('<Configure>',lambda event:performance_values.configure(wraplength=max(1,event.width-16)))
    telemetry_csv_box=ttk.Checkbutton(performance_panel,text='Log performance to CSV (RCtrl+L)',variable=telemetry_csv,command=performance_options,style='Control.Group.TCheckbutton')
    telemetry_csv_box.pack(anchor='w')
    system_host=ttk.Frame(tools,style='Control.Group.TFrame');system_host.grid(row=4,column=0,columnspan=2,sticky='ew')
    system_prompt=ttk.Frame(system_host,style='Control.Group.TFrame')
    system_message=tk.StringVar()
    ttk.Label(system_prompt,textvariable=system_message,wraplength=235,style='Control.Group.TLabel').pack(anchor='w')
    system_buttons=ttk.Frame(system_prompt,style='Control.Group.TFrame');system_buttons.pack(fill='x')
    system_pending=[False]
    def system_dialog(resource=None,dialog_token=None):
        if state.get('guest_mirror'):return
        s=state['session']
        if s is None or s.closed or state['busy'] or state['switching'] or system_pending[0]:return
        if control_off():status.set(CONTROL_OFF);return
        release();system_pending[0]=True
        ui_state['system_dialog']={'pending':True,'version':ui_state['system_dialog']['version']+1,'buttons':[]}
        system_prompt.pack(fill='x',pady=(0,8))
        system_message.set('Reading Android system dialog…' if resource is None else 'Sending the selected Android action…')
        for child in system_buttons.winfo_children():child.configure(state='disabled')
        def work():
            try:
                from system_dialog import request
                result=request(s,token=dialog_token,resource=resource)
                events.put(('system_dialog_result',(s.id,result,resource is not None)))
            except Exception as error:events.put(('system_dialog_error',(s.id,str(error))))
        threading.Thread(target=work,daemon=True).start()
    system_dialog_button=place_control(ttk.Button(tools,text='Read system\ndialog',command=system_dialog,style='Control.Small.TButton'),0,0)
    def prepare_text():
        if state.get('guest_mirror'):raise RuntimeError('This mirror is view-only while PC VR Direct is connected.')
        if state['busy'] or state['switching'] or control_off():raise RuntimeError(CONTROL_OFF if control_off() else 'Wait for the control session.')
        from sandbox_ui import text_context
        context=text_context(state['session']);release();return context
    def send_text_batch(text,use_hardware,generation,package):
        current=state['session']
        if current is None or current.closed or state['closing'] or state['busy'] or state['switching'] or control_off() or ui_state['text']['pending']:raise RuntimeError('Wait for the current operation before sending text.')
        ui_state['text']={'pending':True,'version':ui_state['text']['version']+1,'characters':len(text)}
        s=state['session'];release()
        def work():
            error=None
            try:
                from sandbox_ui import send_app_text
                if use_hardware:events.put(('status','Preparing the temporary keyboard…'))
                send_app_text(s,text,use_hardware,generation,package)
            except Exception as exc:error=str(exc)
            events.put(('text_batch_done',(s.id,error,len(text))))
        threading.Thread(target=work,daemon=True).start()
    def type_in_app():
        try:context=prepare_text()
        except RuntimeError as error:status.set(str(error));return
        dialog=tk.Toplevel(window);dialog.title('Type in headset app');dialog.configure(bg=window_theme.NAVY)
        dialog.withdraw();dialog.transient(window);window_theme.set_icon(dialog);window_theme.dark_title(dialog)
        page=ScrollPage(dialog,tk,ttk)
        ttk.Label(page.body,text='First click the target field with the VR ray.\nText goes to the current app; this does not submit the form.',padding=12).pack()
        entry=ttk.Entry(page.body,width=48);entry.pack(padx=12,pady=8);entry.focus_set()
        hardware=tk.BooleanVar(value=context['hardware'])
        ttk.Checkbutton(page.body,text='Use a temporary hardware keyboard',variable=hardware).pack(padx=12,anchor='w')
        def send():
            text=entry.get();use_hardware=hardware.get();dialog.destroy()
            try:send_text_batch(text,use_hardware,context['generation'],context['package'])
            except RuntimeError as error:status.set(str(error))
        ttk.Button(page.body,text='Send text',command=send,style=window_theme.PRIMARY).pack(side='left',padx=12,pady=12)
        ttk.Button(page.body,text='Cancel',command=dialog.destroy).pack(side='right',padx=12,pady=12)
        page.fit(owner=window);dialog.deiconify()
        apply_controls(dialog,'text')
    if live:type_text_button=place_control(ttk.Button(tools,text='Type text',command=type_in_app,style='Control.TButton'),0,1)
    if live:refresh_switches()
    def aim_step():
        s=state['session'];index=aim['index'];generation=aim['generation']
        yaw,pitch=aim['poses'][index]
        side=aim['hand']
        setattr(game,side,replace(getattr(game,side),yaw=yaw,pitch=pitch,trigger=0,buttons=0))
        sample=game.sample();aim['ready_after']=None
        marker='small white interaction dot' if s.observed_package in DEOVR_PACKAGES else 'ray tip'
        status.set(f'Aim alignment {index+1}/6 · wait, then mark the {marker} in the image · Align aim cancels')
        def work():
            with s.lock:
                if generation!=s.input_generation or not s.input_ready:raise RuntimeError('App changed during aim alignment.')
                s.send_game(*sample)
            events.put(('aim_pose_ready',(generation,index,time.monotonic())))
        background(work)
    def align_aim():
        if state.get('guest_mirror'):return
        s=state['session']
        if aim['samples'] is not None:
            point_choice.set(False)
            aim.update(model=None,samples=None,ready_after=None)
            status.set('Aim alignment cancelled · Capture mouse keeps relative aiming available');return
        if s is None or s.closed or not s.input_ready or state['busy'] or state['switching'] or control_off():
            status.set('Start virtual controller input before aligning the aim.');return
        if not immersive():
            status.set('Aim alignment is for immersive apps · in Home use the ray, or Switch to the cursor.');return
        release();state['sender'].discard_pending();aim['model']=None
        aim['poses']=([(0,0),(0,10),(0,20),(15,10),(-20,0),(15,0)] if s.observed_package in DEOVR_PACKAGES
                      else [(0,20),(0,27),(0,33),(20,27),(30,18),(-20,27)])
        aim.update(samples=[],index=0,generation=s.input_generation,hand=game.mouse_hand)
        point_choice.set(True)
        aim_step()
    point_choice=tk.BooleanVar(value=False)
    def choose_pointing():
        if state.get('guest_mirror'):point_choice.set(False);return
        if point_choice.get():
            s=state['session']
            if not s or not immersive() or not s.input_ready or control_off() or state['busy'] or state['switching']:
                point_choice.set(False)
                return
            if game.mouse_hand=='left':
                align_aim()
                return
            release()
            aim.update(model=AimMap.headset_right(),samples=None,hand='right',generation=s.input_generation)
            status.set('Click a target in the left-eye image. If the ray misses, use the "Align aim" button for this scene.')
        else:
            release()
            aim.update(model=None,samples=None,ready_after=None)
            status.set('Relative hand movement · Capture mouse to move the selected hand.')
    point_button=None
    aim_button=None
    if live and (native_route or app in APPS or app=='observe' and simulated):
        point_button=ttk.Checkbutton(modes,text='Click image to aim',variable=point_choice,command=choose_pointing)
        place_control(point_button,6,0,2)
        layout.help(point_button,TEXT['Click image to aim'])
        aim_button=ttk.Button(tools,text='Align aim (experimental)',command=align_aim,style='Control.TButton');place_control(aim_button,1,0,2)
    def refresh_controls():
        # Only the native route changes what a control means while it runs.
        if state.get('guest_mirror'):
            if aim_button:aim_button.configure(state='disabled')
            if point_button:point_button.configure(state='disabled')
            return
        s=state['session']
        if not live or s is None:
            if aim_button:aim_button.configure(state='disabled')
            if point_button:point_button.configure(state='disabled')
            return
        if show_hint:
            show_hint(getattr(s,'active_package',None) or getattr(s,'observed_package',None))
        if mode_button:mode_button.configure(state='normal' if (s.active_package==HOME if native() else home_modes or getattr(s,'bridge_route',False)) else 'disabled')
        if aim_button:aim_button.configure(state='normal' if immersive() and not control_off() else 'disabled')
        if point_button:
            point_button.configure(state='normal' if immersive() and not control_off() else 'disabled')
            if not immersive() or aim.get('hand')!=game.mouse_hand or aim.get('generation')!=s.input_generation:
                if point_choice.get():
                    release()
                    aim.update(model=None,samples=None,ready_after=None)
                    point_choice.set(False)
        if aim_only():
            actions.grid_remove()
            if look_box:look_box.pack_forget()
            if front_button:front_button.pack_forget()
        else:
            actions.grid()
            if look_box and not look_box.winfo_manager():look_box.pack(fill='x',pady=(0,1))
            if front_button and not front_button.winfo_manager():front_button.pack(fill='x',pady=(0,2))
        turn_in_home=bool(not getattr(s,'closed',False) and not getattr(s,'bridge_route',False)
                          and getattr(s,'active_package',None)==HOME and control_of(s)=='controllers')
        typing=control_of(s)=='cursor'
        if hand_text.get()!=hand_label():hand_text.set(hand_label())
        for widget,full in key_labels:
            want=keyless(full) if typing else full
            if widget.cget('text')!=want:widget.configure(text=want)
        for key_name,(btn_text,btn_help) in home_qe_labels(turn_in_home).items():
            if typing:btn_text,btn_help=keyless(btn_text),btn_help.split(' Key: ')[0]
            btn=qe_buttons.get(key_name)
            if btn is not None:
                if btn.cget('text')!=btn_text:btn.configure(text=btn_text)
                tip=getattr(btn,'_pfdm_hover_help',None)
                if tip is not None:tip.text=btn_help
    if live:refresh_controls()
    def image_aim(event,kind):
        s=state['session'];rect=state['image_rect'];frame=state['painted_frame']
        if not live or not immersive() or raw.active or s is None or rect is None or frame is None:return
        if aim['samples'] is None and aim['model'] is None:return
        if aim['generation']!=s.input_generation or aim.get('hand',game.mouse_hand)!=game.mouse_hand or not s.input_ready:
            game.mouse_buttons.discard(1)
            aim.update(model=None,samples=None,press=None);return 'break'
        x,y,w,h=rect
        point=canvas_point(*straight_xy(event.x,event.y),rect,view=state['video_view'],image_width=state['image_size'][0],eye_rects=state.get('eye_rects'))
        # The existing absolute alignment is left-eye only. Do not silently
        # reuse it for the right eye's different optical projection.
        if point is None or point[0]!='left':
            game.mouse_buttons.discard(1)
            aim['press']=None
            if state['sender']:state['sender'].release_aim_press()
            point_cursor(canvas,'X_cursor');return 'break'
        point_cursor(canvas,'crosshair');_,u,v=point
        if aim['samples'] is not None:
            if kind!='down':return 'break'
            if aim['ready_after'] is None or frame[1]<aim['ready_after']:
                status.set('Wait for the new interaction-marker image before marking its position.');return 'break'
            index=aim['index'];yaw,pitch=aim['poses'][index]
            aim['samples'].append((u,v,yaw,pitch))
            state['video'].save_snapshot(s.output/('aim-alignment-'+str(index)))
            if len(aim['samples'])==6:
                try:aim['model']=AimMap.fit(aim['samples'])
                except ValueError as exc:status.set(str(exc));aim['samples']=None;point_choice.set(False);return 'break'
                s.report.setdefault('aim_alignments',[]).append({'package':s.observed_package,'generation':s.input_generation,'samples':list(aim['samples']),'coefficients':aim['model'].coefficients})
                s._save();aim['samples']=None
                status.set('Experimental aim · point in the image · click selects after 2.2 s · Capture mouse restores relative aiming')
            else:aim['index']+=1;aim_step()
            return 'break'
        if kind in ('back','home','wheel'):return 'break'
        # The last calibration DOWN installs the model. Its matching UP is
        # still a calibration mark, not a selection in the newly enabled mode.
        if kind=='up' and 1 not in game.mouse_buttons:return 'break'
        if kind=='move' and 1 in game.mouse_buttons:return 'break'
        if kind!='up':
            try:yaw,pitch=aim['model'].pose(u,v)
            except ValueError as exc:status.set(str(exc));return 'break'
            side=game.mouse_hand
            setattr(game,side,replace(getattr(game,side),yaw=yaw,pitch=pitch))
        if kind=='down':
            aim['press']=(game.sample(),game.mouse_hand)
            game.mouse_buttons.add(1)
            if not test_input:canvas.focus_set()
        elif kind=='up':game.mouse_buttons.discard(1)
        if kind in ('down','up'):
            s.report.setdefault('image_aim_edges',[]).append({'kind':kind,'point':[u,v],'hand':game.mouse_hand,'pose':[getattr(game,game.mouse_hand).yaw,getattr(game,game.mouse_hand).pitch],'frame':frame[0]})
        state['sender'].resume()
        if kind=='down':
            press=aim.get('press')
            if press:state['sender'].start_aim_press(*press)
        elif kind=='up':
            aim.pop('press',None)
            state['sender'].release_aim_press()
        else:publish()
        return 'break'
    def note_cursor_block(reason):
        # Why the picture ignored the mouse in Cursor mode, written once per change for the session report.
        if state.get('cursor_block')==reason:return
        state['cursor_block']=reason
        try:
            with open(run_folder/'cursor-blocks.txt','a',encoding='utf-8') as log:log.write('%s %s\n'%(time.strftime('%H:%M:%S'),reason or 'sending'))
        except (OSError,TypeError):pass
    # A 2D app window from the headset, straight and live, works with this PC's mouse and keyboard.
    def trim_window(image):
        # A see-through window (the App Store) shows its transparent part as black: show only the app's own panel.
        if not state.get('window_trim'):return image
        count=state.get('window_trim_count',0);state['window_trim_count']=count+1
        if count%30==0:
            box=image.reduce(8).convert('L').point(lambda p:255 if p>10 else 0).getbbox()
            crop=None
            if box:
                l,t,r,b=max(0,box[0]*8-8),max(0,box[1]*8-8),min(image.width,box[2]*8+8),min(image.height,box[3]*8+8)
                if .15<(r-l)*(b-t)/(image.width*image.height)<.97:crop=(l,t,r,b)
            state['window_crop']=crop
        crop=state.get('window_crop')
        return image.crop(crop) if crop else image
    def window_point(event):
        rect=state['image_rect'];stream=state.get('window_video')
        if rect is None or stream is None or rect[2]<=0 or rect[3]<=0:return None
        x,y,w,h=rect
        left,top,right,bottom=state.get('window_crop') or (0,0,stream.width,stream.height)
        return (max(0,min(stream.width-1,left+(event.x-x)/w*(right-left))),max(0,min(stream.height-1,top+(event.y-y)/h*(bottom-top))))
    # The App Store and the Manager's own headset app ignore a mouse wheel (Android's
    # ACTION_SCROLL); VLC takes it. When the picture has not changed 0.4 s after a wheel, that app gets the wheel as a short
    # touch drag from then on, the way a finger scrolls it.
    def window_signature(stream):
        try:
            with stream.lock:source=stream._source
            if source is None:return None
            return list(source[2].reduce(16).convert('L').getdata())
        except Exception:return None
    wheel_drag=WheelDrag()
    window_wheel_drag=wheel_drag.add
    def window_wheel(stream,point,delta):
        package=getattr(stream,'package',None);route=state.setdefault('wheel_route',WheelRoute())
        if package is not None and route.use_drag(package):return window_wheel_drag(stream,point,delta)
        stream.wheel(point[0],point[1],delta/120*1.5)
        pending=state.get('wheel_check')
        if pending is not None and pending['stream'] is stream:pending['delta']+=delta;return
        before=window_signature(stream)
        if before is None or package is None:return
        check=state['wheel_check']={'stream':stream,'point':point,'delta':delta,'before':before}
        def decide():
            if state.get('wheel_check') is check:state['wheel_check']=None
            after=window_signature(stream)
            if state.get('window_video') is not stream or after is None or len(after)!=len(check['before']):return
            changed=sum(abs(a-b) for a,b in zip(after,check['before']))/len(after)
            if route.observed(package,changed):window_wheel_drag(stream,check['point'],check['delta'])
        window.after(400,decide)
    def window_pointer(event,kind,delta=0):
        stream=state['window_video'];point=window_point(event)
        if point is None:return 'break'
        try:
            if kind=='down':
                state['window_down']=True;stream.pointer('down',*point)
                if not test_input:canvas.focus_set()
            elif kind=='move':
                if state.get('window_down') and time.monotonic()-state.get('window_moved',0)>=.016:
                    state['window_moved']=time.monotonic();stream.pointer('move',*point)
            elif kind=='up':
                if state.pop('window_down',False):stream.pointer('up',*point)
            elif kind=='back':stream.key(4)
            elif kind=='home':show_headset_view()
            elif kind=='wheel':window_wheel(stream,point,delta)
        except OSError as exc:status.set('App window: '+str(exc))
        return 'break'
    def window_key(event):
        from window_stream import CTRL,ALT
        stream=state['window_video'];ctrl=bool(event.state&0x4);shift=bool(event.state&0x1);name=latin_key(event)
        # AltGr reaches a window as Ctrl+Alt: with a character it is typing (@ € [ { and the Polish letters), not a shortcut.
        if ctrl and event.state&0x20000 and event.char and event.char.isprintable():ctrl=False
        try:
            # The PC's clipboard is only touched on purpose, with Shift. Ctrl+Shift+V types this PC's
            # text (as keys, so terminals such as Termux get it too); Ctrl+Shift+C copies in the app and brings the headset's
            # clipboard to this PC. Ctrl+C, Ctrl+V and the other Ctrl+letters go to the app as they are (in Termux Ctrl+C
            # interrupts, as in any terminal).
            if ctrl and shift and name.lower()=='v':
                try:text=window.clipboard_get()
                except tk.TclError:text=''
                if text:stream.type_text(text)
            elif ctrl and shift and name.lower()=='c':
                stream.key(KEYCODE_COPY,0)  # Android's Copy key: text fields copy their selection; Termux ignores it
                def copy_back(stream=stream):
                    time.sleep(.4)
                    try:text=stream.headset_clipboard()
                    except Exception as exc:
                        events.put(('copied_to_pc',(None,'Not copied to this PC: '+(str(exc).strip().splitlines() or ['no reply'])[-1])));return
                    events.put(('copied_to_pc',(text,None if text else 'Nothing to copy: select or copy some text in the app first.')))
                threading.Thread(target=copy_back,daemon=True).start()
            elif ctrl and len(name)==1 and name.isascii() and name.isalpha():
                stream.key(29+ord(name.lower())-97,CTRL)
            elif event.keysym in WINDOW_KEYS:stream.key(WINDOW_KEYS[event.keysym],CTRL if ctrl else 0)
            elif event.char and event.char.isprintable() and not ctrl:stream.type_text(event.char)
        except OSError as exc:status.set('App window: '+str(exc))
    def park_window(stream):
        try:stream.park()
        except Exception:
            try:stream.stop()
            except Exception:pass
    def stop_standby_window():
        standby=state.pop('standby_window',None)
        inflight=state.pop('standby_inflight',None)
        if inflight is not None:
            with inflight['lock']:
                inflight['taken']=True
                late=inflight['stream'];inflight['stream']=None
            if late is not None:background(late.stop)
        if standby is not None:background(standby.stop)
    def prewarm_window_stream():
        # Pre-warm pfdm.WinStream in zero-overhead standby while at least one 2D app window is open, so the first
        # live-view click skips the ~2.3-8.7 s ART VM + DisplayControl cold start and switches in ~0.4 s.
        s=state['session']
        if (not live or s is None or s.closed or state['closing'] or state.get('stopping')
                or not state.get('app_windows') or state.get('window_video') is not None
                or state.get('standby_window') is not None or state.get('standby_inflight') is not None
                or state.get('window_opening')):
            return
        box={'lock':threading.Lock(),'done':threading.Event(),'stream':None,'taken':False,'sid':s.id}
        state['standby_inflight']=box
        def work(s=s,box=box):
            stream=None
            try:
                from window_stream import WindowStream
                if not (state['closing'] or state.get('stopping') or s.closed):
                    stream=WindowStream(s,0,(0,0),'').start()
            except Exception:
                stream=None
            with box['lock']:
                if box['taken']:
                    late=stream
                else:
                    box['stream']=stream;late=None
            box['done'].set()
            if late is not None:
                try:late.stop()
                except Exception:pass
            else:
                events.put(('standby_window_ready',box))
        background(work)
    def show_headset_view(message='Headset view'):
        old=state.get('window_video');state['window_video']=None;state['seq']=-1;state.pop('window_down',None)
        if old is not None:
            if (state.get('app_windows') and not state.get('stopping') and not state['closing']
                    and state.get('standby_window') is None and hasattr(old,'park') and old.can_switch()):
                state['standby_window']=old
                background(lambda stream=old:park_window(stream))
            else:
                background(old.stop)
        show_apps_bar(state.get('app_windows',[]));status.set(message)
    HUB_APP='pt.pfdm.hub'
    def display_holds(s,display,package):
        """True when the headset's 2D window `display` also holds a task of `package`."""
        import re as _re
        text=s.shell('dumpsys','activity','activities',timeout=8,check=False) or ''
        section=_re.search(r'(?ms)^Display #'+str(int(display))+r' \(activities.*?(?=^Display #|\Z)',text)
        return bool(section and _re.search(r'Task\{\S+ #\d+ type=standard A=\d+:'+_re.escape(package)+r'\b',section.group(0)))
    def close_app_window(found,name):
        s=state['session']
        if s is None or s.closed or state.get('stopping') or state.get('window_closing'):return
        state['window_closing']=True
        show_headset_view('Closing '+name+'…')
        def work():
            from app_catalog import stop_app_and_clear_tasks,close_window_app,open_2d
            try:
                # An app the Manager's headset app opened inside its own window shares that
                # window; the headset closes the window when the app on top stops, and the Manager's app went with it
                # (a force-stop or a task removal alone did it, seen on the headset). Open it again in a window of its own.
                hub_below=found['package']!=HUB_APP and display_holds(s,found['display'],HUB_APP)
                if hub_below:stop_app_and_clear_tasks(s,found['package'])
                else:close_window_app(s,found['package'])
                s.report.setdefault('closed_from_2d_view',[]).append({'package':found['package'],'display':found['display']})
                events.put(('window_closed',found['package']))
                message=name+' closed in the headset.'
                if hub_below:
                    time.sleep(1.0)
                    if not (s.shell('pidof',HUB_APP,timeout=8,check=False) or '').strip():
                        opened,why=open_2d(s,HUB_APP+'/'+HUB_APP+'.HubActivity')
                        s.report.setdefault('hub_reopened_after_close',[]).append({'package':found['package'],'opened':opened,'why':str(why)[:120]})
                        # The consequence for the person, not the mechanism.
                        message+=(' The Manager\'s headset app is open again.' if opened else
                                  ' The Manager\'s headset app closed too; open it again from the app library.')
            except Exception as error:message='Could not close '+name+': '+str(error)
            state['window_closing']=False;app_windows_wake.set();events.put(('status',message))
        background(work)
    def show_app_window(found,name):
        s=state['session'];old=state.get('window_video')
        if s is None or s.closed or state.get('stopping') or state.get('window_opening') or (old is not None and old.display==found['display']):return
        state['window_opening']=True;status.set('Opening the '+name+' window…')
        standby=state.pop('standby_window',None) if old is None else None
        inflight=state.pop('standby_inflight',None) if (old is None and standby is None) else None
        def work():
            from window_stream import WindowStream,window_is_transparent
            # Run the transparency check concurrently so dumpsys window windows does not add latency to opening.
            trans=[False]
            def check_transparent():
                try:trans[0]=window_is_transparent(s,found['display'])
                except Exception:pass
            trans_thread=threading.Thread(target=check_transparent,daemon=True)
            trans_thread.start()
            warm=old or standby
            if warm is None and inflight is not None:
                inflight['done'].wait(4.0)
                with inflight['lock']:
                    inflight['taken']=True
                    warm=inflight['stream'];inflight['stream']=None
            # The program already on the headset (active or pre-warmed standby) moves to the other
            # window (~2 s faster); if it cannot, a new one starts as before.
            if warm is not None and warm.can_switch():
                try:
                    stream=warm.switch(found['display'],found['size'],name);stream.package=found.get('package')
                    trans_thread.join(timeout=1.5);stream.transparent=trans[0]
                    events.put(('window_video',(stream,name,None)));return
                except Exception:
                    if old is not None and old.closed:events.put(('window_cancelled',name));return  # Headset view was chosen meanwhile
            if warm is not None:background(warm.stop)  # closes in parallel; the new window has its own port
            if state['closing'] or state.get('stopping') or s.closed:
                events.put(('window_cancelled',name));return
            try:
                stream=WindowStream(s,found['display'],found['size'],name).start();stream.package=found.get('package')
                trans_thread.join(timeout=1.5);stream.transparent=trans[0]
                events.put(('window_video',(stream,name,None)))
            except Exception as exc:events.put(('window_video',(None,name,str(exc))))
        background(work)
    def show_question(question):
        # The question the headset waits on: two of its own buttons and Clear it, as in the main window.
        state['question']=question
        for child in question_buttons.winfo_children():child.destroy()
        if not question:question_row.pack_forget();return
        question_text.set('The headset is asking: '+str(question.get('title') or 'a question'))
        def press(button):
            s=state['session']
            if s is None or s.closed:return
            for child in question_buttons.winfo_children():child.configure(state='disabled')
            status.set("Answering the headset's question: "+button+'…' if button else "Clearing the headset's question…")
            def work():
                import headset_question
                try:
                    # The session's own log reader says when it closed (15 s at most: the headset is busy during a session).
                    still=lambda:getattr(s,'headset_question',None) is question
                    result=headset_question.answer(s,question,button,still,15) if button else headset_question.clear(s,question,still,15)
                    message=result.get("notice") or ("Answered the headset's question: "+button+'.' if button else
                             "Cleared the headset's question; its Home restarted." if result.get('home_restarted') else "Cleared the headset's question.")
                    events.put(('question_done',(question,True,message)))
                except Exception as error:events.put(('question_done',(question,False,str(error) or "The headset's question could not be cleared.")))
            threading.Thread(target=work,daemon=True).start()
        names=[name for name in question.get('buttons') or [] if str(name).strip()][:2]
        # The Home's 'Confirm exit' has no Clear it: hiding it would restart the Home under the paused app.
        for column,name in enumerate(names+([] if question.get('kind')=='exit' else [None])):
            button=ttk.Button(question_buttons,text=name or 'Clear it',command=lambda name=name:press(name),style='Control.Small.TButton')
            button.grid(row=0,column=column,sticky='w',padx=(0,4))
            layout.help(button,'Presses this button of the headset\'s question, as the headset would.' if name else
                        'Hides the headset\'s question without answering it (restarts the Home only if it stays).')
        question_row.pack(fill='x',pady=(4,0),after=status_label)
        if left_panel.scroll_status:
            left_panel.canvas.after_idle(lambda: left_panel.canvas.yview_moveto(1))
    def scale_apps_bar():
        if not native_pixels:return
        pixels=round(canvas.winfo_fpixels('1i')*9/72)
        for child in apps_bar.winfo_children():
            child.configure(font=('Segoe UI',-pixels,'bold'),pady=max(3,pixels//4))
    layout.on_monitor_change=scale_apps_bar
    def show_apps_bar(windows):
        state['app_windows']=windows;state['seq']=-1  # repaint: the picture moves down to make room for the row
        s_bar=state.get('session')
        if s_bar is not None and isinstance(getattr(s_bar,'report',None),dict):
            from session import utc as _utc
            updates=s_bar.report.setdefault('app_windows_bar_updates',[])
            updates.append({'utc':_utc(),'packages':[f['package'] for f in windows],'displays':[f['display'] for f in windows]})
            del updates[:-64]
        for child in apps_bar.winfo_children():child.destroy()
        if not windows:apps_bar.place_forget();stop_standby_window();return
        from window_stream import app_labels
        labels=app_labels();current=state.get('window_video')
        def add(text,command,active,tip):
            button=tk.Button(apps_bar,text=text,command=command,relief='flat',bd=0,padx=10,pady=3,cursor='hand2',font=('Segoe UI',9,'bold'),
                             bg='#f6a26b' if active else '#22324a',fg='#10151f' if active else 'white',activebackground='#f6a26b')
            button.pack(side='left',padx=(0,4));layout.help(button,tip)
        add('Headset view',show_headset_view,current is None,'Shows the headset picture, as seen in the lenses.')
        def label(package):
            # An activity from a sub-package (com.android.settings.intelligence) takes its app's name.
            parts=package.split('.')
            for n in range(len(parts),1,-1):
                if '.'.join(parts[:n]) in labels:return labels['.'.join(parts[:n])]
            return window_theme.APP_NAMES.get(package,parts[-1])
        for found in windows:
            name=label(found['package'])
            add(name,lambda found=found,name=name:show_app_window(found,name),current is not None and current.display==found['display'],
                'Shows this app straight and live, and sends this PC\'s mouse and keyboard to it.')
        shown=next((f for f in windows if current is not None and f['display']==current.display),None)
        if shown is not None and closable_window_app(shown['package']):
            # A button to close the app from the 2D view.
            add('Close '+label(shown['package'])+' ✕',lambda shown=shown:close_app_window(shown,label(shown['package'])),False,
                'Closes this app in the headset, as closing its window there would, then shows the headset view.')
        scale_apps_bar()
        apps_bar.place(x=8,y=6,anchor='nw')
        prewarm_window_stream()
    app_windows_wake=threading.Event()
    def watch_app_windows():
        from window_stream import poll_open_windows
        last=None
        while not state['closing']:
            app_windows_wake.clear()
            s=state['session']
            if s is not None and not s.closed and not state.get('stopping') and (getattr(s,'video_ready',False) or state.get('photo') is not None):
                found,changed=poll_open_windows(s,last)
                if changed:
                    last=[(f['display'],f['package']) for f in found];events.put(('app_windows',found))
            app_windows_wake.wait(4)
    def cursor_event(event,kind,delta=0):
        # Tk selects the specific ButtonPress-1 binding over HoverHelp's generic ButtonPress.
        if kind in ('down','wheel','home','back'):
            tip=getattr(canvas,'_pfdm_hover_help',None)
            if tip is not None:tip.hide()
        # A Sandbox or test command rides on this Motion event; returning 'break' first would stop it
        # reaching its own binding, so Home could not be pressed while Cursor mode waited for the Home.
        if channel and channel.dispatching and channel.current_command['kind'] in channel.callbacks:return
        if state.get('window_video'):return window_pointer(event,kind,delta)
        if preparing_control(initial_mode, state):
            note_cursor_block('preparing busy=%s initial=%s switching=%s'%(state['busy'],state['initial_cursor'],state['switching']))
            if kind in ('down','back','home','wheel'):refuse_early_input()
            return 'break'
        drag=state.get('drag_view')
        if drag is not None and drag(event,kind):return 'break'
        handled=image_aim(event,kind)
        if handled:note_cursor_block('aim');return handled
        s=state['session'];rect=state['image_rect'];frame=state['painted_frame']
        if not live or s is None or s.mode!='cursor' or s.cursor is None or not s.video_ready or rect is None or frame is None:
            note_cursor_block('live=%s session=%s mode=%s cursor=%s video=%s rect=%s frame=%s'%(live,s is not None,getattr(s,'mode',None),
                getattr(s,'cursor',None) is not None,getattr(s,'video_ready',None),rect is not None,frame is not None))
            return
        note_cursor_block(None)
        x,y,w,h=rect
        point=canvas_point(*straight_xy(event.x,event.y),rect,view=state['video_view'],image_width=state['image_size'][0],eye_rects=state.get('eye_rects'))
        if point is None or point[0]!='left':
            point_cursor(canvas,'X_cursor' if point is not None else 'crosshair')
            s.cursor.submit('cancel',0,0,None);state['cursor_point']=None;return
        point_cursor(canvas,'crosshair');eye,u,v=point
        if kind!='move':
            trace=s.report.setdefault('cursor_window_edges',[])
            trace.append({'kind':kind,'window_xy':[event.x,event.y],
                'desktop_xy':[event.x_root,event.y_root],'image_rect':list(rect),
                'canvas_root':[canvas.winfo_rootx(),canvas.winfo_rooty()],
                'canvas_size':[canvas.winfo_width(),canvas.winfo_height()],
                'normalized':[u,v],'eye':eye,'presentation':state['video_view'],'frame':frame[0],'frame_age_seconds':time.monotonic()-frame[1]})
            del trace[:-64]
        state['cursor_point']=(u,v)
        if kind=='down' and not test_input:canvas.focus_set()
        if kind in ('down','up') and not test_input:
            waiting=state.get('cursor_wait')
            if kind=='down' and waiting is None and time.monotonic()-frame[1]>.6:
                # On a still headset screen a new picture arrives about once a second, and the cursor refuses a
                # click on a picture older than that. Hold the click until the next picture is painted (two seconds
                # at most) and send it with that one.
                waiting=state['cursor_wait']={'down':(u,v),'up':None,'frame':frame[0]}
                status.set('Waiting for the next picture to send the click…')
                window.after(2000,lambda held=waiting:flush_cursor_wait(state['painted_frame']) if state.get('cursor_wait') is held else None)
                return 'break'
            if waiting is not None:
                if kind=='up':waiting['up']=(u,v)
                return 'break'
        s.cursor.submit(kind,u,v,frame,delta)
        return 'break'
    def flush_cursor_wait(frame):
        waiting=state.pop('cursor_wait',None);s=state['session']
        if not waiting or frame is None or not live or s is None or s.mode!='cursor' or s.cursor is None:return
        u,v=waiting['down'];s.cursor.submit('move',u,v,frame);s.cursor.submit('down',u,v,frame)
        if waiting['up']:s.cursor.submit('up',*waiting['up'],frame)
        status.set('Cursor · move and click in the image')
    if live:
        canvas.bind('<Motion>',lambda e:cursor_event(e,'move'))
        canvas.bind('<ButtonPress-1>',lambda e:cursor_event(e,'down'))
        canvas.bind('<ButtonRelease-1>',lambda e:cursor_event(e,'up'))
        canvas.bind('<ButtonRelease-3>',lambda e:cursor_event(e,'back'))
        canvas.bind('<ButtonRelease-2>',lambda e:cursor_event(e,'home'))
        canvas.bind('<MouseWheel>',lambda e:cursor_event(e,'wheel',e.delta))
        def cursor_leave(event):
            # Tk also sends Leave when a click grabs or releases the pointer while it stays on the picture;
            # cancelling then dropped the click between its press and its release.
            try:
                px,py=canvas.winfo_pointerxy();rx,ry=canvas.winfo_rootx(),canvas.winfo_rooty()
                if rx<=px<rx+canvas.winfo_width() and ry<=py<ry+canvas.winfo_height():return
            except tk.TclError:pass
            s=state['session']
            if s and s.cursor:s.cursor.submit('cancel',0,0,None)
        canvas.bind('<Leave>',cursor_leave)
        def paste_cursor(event):
            # Ctrl+V reaches the picture as Tk's <<Paste>>, which stops the key there: with an app window shown live,
            # it goes to that window (the euro was lost when this typed through Home's keyboard).
            stream=state.get('window_video')
            if stream is not None:
                try:
                    if event.state&0x1:
                        text=window.clipboard_get()
                        if text:stream.type_text(text)
                    else:
                        from window_stream import CTRL
                        stream.key(50,CTRL)
                except (tk.TclError,OSError):pass
                return 'break'
            s=state['session']
            if not event.state&0x1:
                # Only Ctrl+Shift+V types this PC's text, as in an app window shown live.
                status.set('Ctrl+Shift+V types this PC’s clipboard into the headset.')
                return 'break'
            if s and s.mode=='cursor' and s.cursor and s.cursor.keyboard:
                try:text=window.clipboard_get()
                except tk.TclError:return 'break'
                for char in text:
                    if char.isprintable():s.cursor.keyboard.submit('text',char)
                return 'break'
        canvas.bind('<<Paste>>',paste_cursor)
    def key(event,down):
        command=window_command(event,down,state,bool(channel and channel.dispatching));name=latin_key(event)
        if command=='modifier':return 'break'
        if state.get('guest_mirror'):
            if command=='fullscreen':
                if down and not state['fullscreen_key_down']:toggle_fullscreen()
                state['fullscreen_key_down']=down
                return 'break'
            if command in ('screenshot','record'):
                if down:
                    if command=='screenshot':save_image()
                    else:record_video()
                return 'break'
            if event.keysym=='Escape':
                if down and getattr(layout,'fullscreen',False) is True and not raw.active and not state.get('fullscreen_capture_pending'):toggle_fullscreen();return 'break'
            return
        if command is None and state.get('window_video') and not raw.active:
            if down:window_key(event)
            return 'break'
        if command=='fullscreen':
            if down and not state['fullscreen_key_down']:toggle_fullscreen()
            state['fullscreen_key_down']=down
            return 'break'
        if command in ('performance','csv'):
            if down and not telemetry['key_down']:
                if command=='csv':
                    current=state['session']
                    if current is None or current.closed:status.set('Start mirroring before logging performance.')
                    else:telemetry_csv.set(not telemetry_csv.get());performance_options()
                else:toggle_performance()
            telemetry['key_down']=down
            return 'break'
        if command=='gamepad':
            if down and 'f9' not in game.keys:
                gamepad_use.set(not gamepad_use.get());toggle_gamepad()
            game.key('f9',down);return 'break'
        if name.lower() in blocked_keys:
            if not down:blocked_keys.discard(name.lower())
            return 'break'
        if command in ('screenshot','record'):
            if down:
                if command=='screenshot':save_image()
                else:record_video()
            return 'break'
        if command=='release':
            if down:release(gamepad_off=True)  # Right Ctrl + Esc also switches the gamepad off, as its help says
            return 'break'
        if event.keysym=='Escape':
            # Esc also leaves fullscreen while the mouse is free, as in other programs.
            if down and getattr(layout,'fullscreen',False) is True and not raw.active and not state.get('fullscreen_capture_pending'):toggle_fullscreen();return 'break'
            return
        if preparing_control(initial_mode, state):
            if down:refuse_early_input()
            return 'break'
        if live and command=='home':
            if down and not state['home_key_down']:
                state['home_key_down']=True
                show_home()
            if not down:state['home_key_down']=False
            return 'break'
        if live and state['session'] and state['session'].mode=='cursor':
            s=state['session'];keyboard=s.cursor.keyboard if s.cursor else None
            if down and keyboard and event.state&0x4 and event.state&0x1 and name.lower()=='v':
                # Ctrl+Shift+V types this PC's clipboard through the Home keyboard.
                try:text=window.clipboard_get()
                except tk.TclError:text=''
                for char in text:
                    if char.isprintable():keyboard.submit('text',char)
                return 'break'
            if down and keyboard:
                editing={'Return':66,'KP_Enter':66,'BackSpace':67,'Delete':112,'Tab':61}
                media={'Pause':'play_pause','Left':'rewind','Right':'forward','XF86AudioPlay':'play_pause','XF86AudioStop':'stop','XF86AudioNext':'next','XF86AudioPrev':'previous','XF86AudioRaiseVolume':'volume_up','XF86AudioLowerVolume':'volume_down'}
                if event.keysym in editing:keyboard.submit('key',editing[event.keysym])
                elif event.keysym in media:keyboard.submit('media',media[event.keysym])
                # With Ctrl they change the volume; alone they are typed, as in an address or a password.
                elif event.state&0x4 and event.keysym in ('plus','minus','KP_Add','KP_Subtract'):
                    keyboard.submit('media','volume_up' if event.keysym in ('plus','KP_Add') else 'volume_down')
                elif event.char and event.char.isprintable():keyboard.submit('text',event.char)
            return 'break'
        if name.lower()=='m' and not raw.active and not (channel and channel.dispatching):
            # M also works with the mouse free (it used to work only while captured).
            if down and look_box is not None and look_box.winfo_manager() and not aim_only():look.set(not look.get());toggle_look()
            return 'break'
        if not raw.active and not (channel and channel.dispatching):return
        if name.lower()=='h' and down and 'h' not in game.keys:switch_mouse_hand()
        if name.lower()=='z' and down:centre()
        if name.lower()=='m' and down and 'm' not in game.keys and not aim_only():look.set(not look.get());toggle_look()
        if event.keysym=='Home' and down:front_view()
        game.key(name,down);publish();return 'break'
    window.bind('<KeyPress>',lambda e:key(e,True));window.bind('<KeyRelease>',lambda e:key(e,False))
    def focus_lost(event):
        if not (raw.active or (gamepad[0].enabled and gamepad[0].mode==VR_MODE)):return
        try:focused=window.focus_displayof() is not None
        except KeyError:focused=True  # Tcl-internal Combobox popdown keeps focus inside this window.
        if not focused:release()
    window.bind('<FocusOut>',focus_lost)
    def route_put(kind,value):
        log_route_event(kind,value,stage='queued');events.put((kind,value))
    def log_route_event(kind,value,stage='handled'):
        # The app the window names comes from these events; keep when each was handled (Wolvic).
        if not run_folder:return
        s=state['session']
        try:
            with (run_folder/'route-events.jsonl').open('a',encoding='utf-8') as stream:
                stream.write(json.dumps({'utc':time.time(),'stage':stage,'kind':kind,'value':str(value)[:200],'session':getattr(s,'id',None),
                    'observed':getattr(s,'observed_package',None),'active':getattr(s,'active_package',None),
                    'initial_cursor':bool(state.get('initial_cursor')),'busy':bool(state.get('busy')),'switching':bool(state.get('switching'))})+chr(10))
        except (OSError,TypeError,ValueError):pass
    loop_finished=threading.Event()
    threading.Thread(target=watch_stalls,args=(state,run_folder,loop_finished,threading.get_native_id()),daemon=True).start()
    def watch_battery():
        # On this PC's USB port (5 V, about 4.5 W) the battery falls even during a session;
        # under 40 % a red band goes round the picture and asks for the charger; under 25 % the owner stops the session.
        from headset_battery import parse_battery
        shown=None
        while not state.get('closing'):
            time.sleep(30)
            s=state.get('session')
            if not live or s is None or getattr(s,'closed',False) or state.get('stopping') or not hasattr(s,'shell'):continue
            try:reading=parse_battery(s.shell('dumpsys battery',timeout=8,check=False) or '')
            except Exception:continue
            low=battery_band(reading)
            if low!=shown:events.put(('battery_band',low));shown=low
    if not is_guest:
        threading.Thread(target=watch_battery,daemon=True).start()
    def tick():
        # One look at the session, and the next one always comes: an error in one used to leave the window drawn and dead, and neither
        # its X nor Stop session in the main window could end the session.
        try:look_at_session()
        except Exception as exc:
            try:alive=bool(window.winfo_exists())
            except tk.TclError:alive=False
            if not alive:return
            if state.get('tick_error')!=repr(exc):
                import traceback
                state['tick_error']=repr(exc);traceback.print_exc()
            window.after(50,tick)
    def look_at_session():
        tick_started=time.perf_counter();state['ticks']=state.get('ticks',0)+1
        if 'hwnd' not in state:
            try:state['hwnd']=int(window.winfo_id())
            except Exception:state['hwnd']=None
        if channel:channel.poll()
        raw.poll()
        hook_fired=escape_hook.take()  # always consumed, so a late Esc never releases the next capture
        if release_on_escape(raw.active, escape_guard.requested() or hook_fired):release(gamepad_off=True)  # the same chord, the same effect as the key path
        escape_hook.sync(raw.active)  # the hook lives exactly while the mouse is captured, however capture ended
        now=time.monotonic();gap=now-state['last_tick'];elapsed=min(.1,gap);state['last_tick']=now
        if gap>=STALL_SECONDS:state['stall_over']=(time.time(),gap)
        if live and run_folder and not state['closing'] and now-state.get('command_poll',0)>=.1:
            # The launcher's Start mirroring / Cursor mode / Motion controllers mode, while this window runs.
            state['command_poll']=now
            if commands.take_mouse_release():release()
            acknowledged=commands.ack;command=commands.poll()
            if command:
                if command[1]=='release_mouse':
                    release();commands.finish(command[0]);write_status()
                else:apply_control(command[1],command[0])
            elif commands.ack is not acknowledged:write_status()
        s=state['session']
        guest_now=state.get('guest_mirror')
        if guest_now and s is not None and not s.closed and not state['closing'] and not state['busy'] and not state.get('stopping') and getattr(s,'host_info',None) is not None and now-state.get('host_poll',0)>=.25:
            state['host_poll']=now
            if not s.host_alive():
                status.set('PC VR Direct disconnected · closing mirror…')
                state['closing']=True;stop()
        if live and not guest_now and run_folder and s is not None and not s.closed and not state['closing'] and not startup_cancel.is_set() and not state['busy'] and not state['switching'] and now-state.get('audio_command_poll',0)>=.1:
            state['audio_command_poll']=now
            acknowledged=audio_commands.ack;audio_request=audio_commands.poll()
            if audio_request:
                sequence,request=audio_request
                state['busy']=state['audio_changing']=True;write_status()
                def change_audio(sequence=sequence,request=request,current=s):
                    error=None
                    try:audio_commands.apply(current,request)
                    except Exception as exc:error=str(exc)
                    finally:
                        audio_commands.finish(sequence,error)
                        state['busy']=state['audio_changing']=False
                        events.put(('audio_done',error))
                background(change_audio)
            elif audio_commands.ack is not acknowledged:write_status()
        if gamepad[0].enabled:
            focused=test_input or window_has_focus(window)
            ready=state['sender'] is not None and gamepad_ready(s,live=live,busy=state['busy'],calibrating=aim['samples'] is not None)
            gamepad[0].poll(elapsed,active=bool(focused and ready))
            if not gamepad[0].enabled:gamepad_use.set(False)
        if raw.active or (test_input and game.keys):
            if raw.active and not raw.foreground:
                release();window.after(16,tick);return
            target='left' if 'alt_l' in game.keys else game.mouse_hand;hand=getattr(game,target);k=game.keys
            changes={'x':(int('l' in k)-int('j' in k))*.4*elapsed,'y':(int('i' in k)-int('k' in k))*.4*elapsed,'z':(int('o' in k)-int('u' in k))*.4*elapsed}
            if any(changes.values()):
                setattr(game,target,replace(hand,**{axis:max(-1.8,min(1.8,getattr(hand,axis)+delta)) for axis,delta in changes.items()}));publish()
        app_window=state.get('window_video')
        if app_window is not None and app_window.error and not state.get('window_opening'):
            show_headset_view('The '+app_window.label+' window picture stopped (the app may have closed).')
        standby_window=state.get('standby_window')
        if standby_window is not None and (standby_window.error or standby_window.closed):
            state['standby_window']=None;background(standby_window.stop)
        while not events.empty():
            kind,value=events.get()
            if kind=='ready' and live and not guest_now:
                # A different level may have been imported from the headset since the panel was built.
                options=saved_options.load()
                show_level_view(options['level_view_mode'],options['level_view_degrees'])
            if kind=='standby_window_ready':
                box=value
                if state.get('standby_inflight') is box:state['standby_inflight']=None
                with box['lock']:
                    stream=None if box['taken'] else box['stream']
                    box['stream']=None
                if stream is not None:
                    cur_s=state['session']
                    if (state['closing'] or state.get('stopping') or cur_s is None or cur_s.id!=box['sid'] or cur_s.closed
                            or not state.get('app_windows') or state.get('window_video') is not None
                            or state.get('standby_window') is not None):
                        background(stream.stop)
                    else:
                        state['standby_window']=stream
            if kind=='window_closed':
                # The launcher can read status after more than one tab was closed.
                state.setdefault('closed_windows',[]).append(value)
                write_status()
            if kind=='app_windows':
                current=state.get('window_video')
                if current is not None and all(f['display']!=current.display for f in value):
                    state['app_windows']=value;show_headset_view('The '+current.label+' window closed in the headset.')
                else:show_apps_bar(value)
            if kind=='window_cancelled':state['window_opening']=False
            if kind=='window_video':
                stream,name,error=value;state['window_opening']=False
                if stream is not None and (state['closing'] or state.get('stopping') or state['session'] is None or state['session'].closed):
                    background(stream.stop);stream=None
                if stream is not None:
                    state['window_video']=stream;state['seq']=-1
                    state.update(window_trim=bool(getattr(stream,'transparent',False)),window_crop=None,window_trim_count=0)
                    status.set(name+' · click, drag, wheel and type here · right-click Back · Ctrl+Shift+C copies to this PC · Ctrl+Shift+V types this PC’s clipboard')
                else:status.set('Could not show the '+name+' window: '+str(error))
                show_apps_bar(state.get('app_windows',[]))
            if kind.startswith('route_'):log_route_event(kind,value)
            if kind=='route_question':show_question(value)
            elif kind=='route_tracking_lost':
                state['tracking_lost']=bool(value)
                if state['tracking_lost']:
                    tracking_banner_text.set(tracking_banner_message(state) or '')
                    schedule_auto_tracking_repair()
                else:
                    state['tracking_repairing']=False;state['tracking_auto_pending']=False;state['tracking_repair_failed']=False
                    tracking_fix_button.configure(state='normal')
                    if tracking_banner.winfo_manager():tracking_banner.place_forget()
            elif kind=='tracking_repair_done':
                auto,ran,err=value
                state['tracking_repairing']=False
                tracking_fix_button.configure(state='normal')
                if err:
                    state['tracking_repair_failed']=True
                    tracking_banner_text.set(tracking_banner_message(state, failed=True))
                    status.set('Could not fix tracking: '+err)
                elif state.get('tracking_lost'):
                    tracking_banner_text.set(tracking_banner_message(state) or '')
                    if ran:status.set('Tracking toggle sent · waiting for headset tracking to return')
            elif kind=='copied_to_pc':
                text,problem=value
                if text:window.clipboard_clear();window.clipboard_append(text);window.update_idletasks();status.set('Copied to this PC.')
                else:status.set(problem)
            elif kind=='question_done':
                asked,ok,message=value;status.set(message)
                if ok and state.get('question') is asked:show_question(None)
                else:
                    for child in question_buttons.winfo_children():child.configure(state='normal')
            if kind=='status':
                if str(value).startswith(('Headset says (','Headset asks (')):
                    # The headset's own message stays 10 s, then the line it replaced comes back (unless something newer came).
                    before=status.get()
                    if not before.startswith(('Headset says (','Headset asks (')):status.pfdm_back=before
                    window.after(10000,lambda shown=value,back=getattr(status,'pfdm_back',''):status.get()==shown and status.set(back))
                status.set(value)
                # The request to switch the physical controllers off goes on the notice over the image,
                # large and in the warning colour, until the controllers are off.
                next_switch_off=switch_off_status(value)
                notice_changed=next_switch_off!=switch_off_state[0]
                switch_off_state[0]=next_switch_off
                if next_switch_off['waiting_for_controllers_off']:
                    preparing.configure(text=SWITCH_OFF_NOTICE[0]+'\n'+SWITCH_OFF_NOTICE[1],background='#7a5200',font=('Segoe UI',16,'bold'),pady=12)
                elif not state.get('lost_notice') and preparing.cget('text')!=state.get('switch_notice','Preparing controls…'):
                    preparing.configure(text=state.get('switch_notice','Preparing controls…'),background='#172435',font=('Segoe UI',11,'bold'),pady=6)
                if last_phase[0]=='preparing':last_step[0]=str(value)[:120];write_status()
                elif notice_changed:write_status()
            elif kind=='headset_menu_done':
                state['busy']=False
                refresh_switches()
                status.set(value or 'Headset Menu sent.')
            elif kind=='headset_settings':
                settings_panel['open']=value=='open';state['settings_open']=settings_panel['open']
                status.set('Headset settings opened in the headset. Press the "Headset settings" button again to close them.' if value=='open' else 'Headset settings closed.')
            elif kind=='headset_displays_changed':
                s=live_backend[0] or state.get('session')
                if s is not None:
                    s.headset_displays_on=bool(value)
                    s.headset_displays_seq=getattr(s,'headset_displays_seq',0)+1
                write_status()
            elif kind=='straighten':
                if not straighten_choice.get():continue
                if value is None:straighten_choice.set(False);status.set('The headset tilt could not be read. Tick Straighten picture on PC again in a moment.')
                elif abs(value)<2:straighten_choice.set(False);status.set('The headset is level: the picture is already straight.')
                else:
                    state['straighten']=round(value,1)
                    status.set('Picture turned %d° to level it. Untick Straighten picture on PC to see it as the headset sends it.'%round(abs(value)))
                notify_view(status.get().split('. ')[0]+'.')
            elif kind=='media_result':media_result(value)
            elif kind=='recording_started':recording_started(value)
            elif kind=='aim_pose_ready':
                generation,index,confirmed=value
                if aim['samples'] is not None and generation==aim['generation'] and index==aim['index']:
                    aim['ready_after']=confirmed
            elif kind=='input_error':
                release();status.set('Gesture interrupted · '+value+' · Capture mouse to resume')
            elif kind=='route_input_route':
                # A bridge app and a native app use different publishers.
                # Replace input through the existing serialized off/on path;
                # keep the same video, reservation and owner throughout.
                if not control_off():
                    if state['busy'] or state['switching']:
                        window.after(200,lambda package=value:events.put(('route_input_route',package)))
                    else:
                        destination=window_theme.app_name(value)
                        if apply_control('controllers',replace_route=True,destination=destination):
                            choice.set(destination)
                            present_mode('Input paused · '+destination)
            elif kind in ('route_changing','route_changing_mode'):
                aim.update(model=None,samples=None,ready_after=None)
                blocked_keys.update(game.keys);blocked_buttons.update(game.mouse_buttons)
                game.release();state['cursor_point']=None;state['painted_frame']=None
                if state['sender']:state['sender'].discard_pending()
                status.set('Changing input · '+window_theme.app_name(value))
                present_mode('Input paused · '+value)
            elif kind in ('route_ready','route_mode'):
                app_windows_wake.set()
                system_prompt.pack_forget()
                refresh_controls()
                s=state['session'];choice.set('Home' if s.active_package=='com.yvr.spatialhome' else next((v[0] for v in APPS.values() if v[1]==s.active_package),window_theme.app_name(s.active_package)))
                if state['initial_cursor'] and s.mode!='cursor':
                    present_mode('Preparing Cursor mode…')
                    refresh_switches()
                    if s.input_ready:
                        # Motion controllers already work in the app in front while Cursor mode waits for the
                        # Home: the session is usable, so the app list and other requests need not wait.
                        phase('window_ready',session=s.id,current_app=s.observed_package,mode=s.mode,
                              control_available=s.input_ready,manual_override=s.manual_cursor_override)
                    continue
                state['initial_cursor']=False
                if s.mode=='cursor':
                    state['cursor_start_error']=None
                    state['cursor_start_detail']=None
                refresh_switches()
                label='Manual cursor in Home' if s.manual_cursor_override else 'Cursor' if s.mode=='cursor' else 'Motion controllers'
                if s.mode != 'cursor' and s.active_package == HOME and s.observed_package != HOME:
                    label = 'Use Cursor mode for this 2D window'
                present_mode('Mode: '+label+' · '+window_theme.app_name(s.observed_package)+' · controllable')
                phase('window_ready',session=s.id,current_app=s.observed_package,mode=s.mode,
                      control_available=s.input_ready,manual_override=s.manual_cursor_override)
                cursor=s.mode=='cursor'
                if cursor:raw.stop()
                if cursor or not raw.active:
                    if state['switching']:
                        # route_mode can arrive before control_done. Keep the progress notice until success.
                        state['deferred_hint']=(cursor,status.get())
                    else:
                        status.set(control_hint(cursor,state.get('window_video') or state['video'],sandbox=sandbox_input))
                    maybe_show_quick_guide('cursor' if cursor else 'controllers')
            elif kind=='route_unavailable':
                status.set(value);s=state['session']
                if getattr(s,'experimental_label',None):release()
                present_mode('No control · '+window_theme.app_name(s.observed_package)+' · mirror available')
                phase('window_ready',session=s.id,current_app=s.observed_package,mode=s.mode,control_available=False)
                if 'com.android.permissioncontroller' in str(s.observed_package):status.set('Android permission request · press the "Read system dialog" button to choose an action')
            elif kind=='text_batch_done':
                current=state['session']
                if current is None or current.id!=value[0]:continue
                ui_state['text']={**ui_state['text'],'pending':False,'error':value[1],'characters':value[2]}
                status.set(value[1] or 'Text sent. Check the field in the headset image.')
            elif kind=='sandbox_apps_done':
                app_windows_wake.set()
                current=state['session']
                if current is None or current.id!=value[0]:continue
                _,result,error,component=value
                items=ui_state['apps']['items'] if component is not None or result is None else [
                    {'label':row['label'],'package':row['package'],'component':row['component']} for row in result['apps']]
                ui_state['apps']={**ui_state['apps'],'pending':False,'items':items,'error':error}
                status.set(error or ('App open requested. Check the headset image.' if component else 'Choose an app, then Open on headset.'))
            elif kind in ('system_dialog_result','system_dialog_error'):
                system_pending[0]=False
                s=state['session']
                if s is None or s.closed or value[0]!=s.id:continue
                prompt=value[1] if kind=='system_dialog_result' else None
                ui_state['system_dialog']={**ui_state['system_dialog'],'pending':False,
                    'message':str(value[1]) if prompt is None else 'Android accepted the selected action. Check the headset image.' if value[2] else prompt['message'],
                    'buttons':[] if prompt is None or value[2] else prompt['buttons'],
                    'token':None if prompt is None or value[2] else prompt['token']}
                for child in system_buttons.winfo_children():child.destroy()
                if kind=='system_dialog_error':
                    system_message.set(value[1])
                    ttk.Button(system_buttons,text='Refresh system dialog',command=system_dialog,style='Control.TButton').pack(fill='x',pady=2)
                elif value[2]:
                    system_message.set('Android accepted the selected action. Check the headset image.')
                    ttk.Button(system_buttons,text='Refresh system dialog',command=system_dialog,style='Control.TButton').pack(fill='x',pady=2)
                else:
                    prompt=value[1]
                    system_message.set(prompt['message'] or 'Choose an action in the Android permission dialog.')
                    for option in prompt['buttons']:
                        ttk.Button(system_buttons,text=option['label'],command=lambda resource=option['id'],dialog_token=prompt['token']:system_dialog(resource,dialog_token),style='Control.TButton').pack(fill='x',pady=2)
                    ttk.Button(system_buttons,text='Refresh',command=system_dialog,style='Control.TButton').pack(fill='x',pady=2)
                apply_controls(system_buttons,'system')
            elif kind=='ready' and control_off():
                s_ready=state['session']
                if guest_now:
                    status.set(GUEST_VIEW_STATUS);present_mode(guest_mode_label(guest_now));refresh_controls();refresh_switches()
                    phase('window_ready',session=s_ready.id,current_app=None,mode='view',control_available=False,guest_mirror=True)
                    continue
                app_windows_wake.set()
                if sync_startup_tracking_lost(s_ready, state):
                    tracking_banner_text.set(tracking_banner_message(state) or '')
                    schedule_auto_tracking_repair()  # the stuck card already up at the start
                status.set(view_status(s_ready));present_mode(VIEW_MODE);refresh_controls();refresh_switches()
                phase('window_ready',session=s_ready.id,current_app=None,mode=None,control_available=False)
            elif kind=='control_done':on_control_done(value)
            elif kind=='battery_band':
                if value is None:canvas.configure(highlightthickness=0)
                else:
                    canvas.configure(highlightthickness=6,highlightbackground=window_theme.WARNING,highlightcolor=window_theme.WARNING)
                    status.set(battery_band_text(value))
            elif kind=='takeback_done':
                ok,msg=value
                retry_button.configure(state='normal');takeback_button.configure(state='normal')
                canvas_error_label.configure(text=msg)
                status.set(msg)
            elif kind=='ready':
                app_windows_wake.set()
                s_ready=state['session']
                if sync_startup_tracking_lost(s_ready, state):
                    tracking_banner_text.set(tracking_banner_message(state) or '')
                    schedule_auto_tracking_repair()  # the stuck card already up at the start
                if state['initial_cursor'] and state['session'].mode!='cursor':
                    present_mode('Preparing Cursor mode…')
                    status.set('Preparing Cursor mode…')
                    refresh_switches()
                    continue
                status.set(start_hint(getattr(state['session'],'experimental_label',None),
                                      sandbox=sandbox_input,cursor=state['session'].mode=='cursor'))
                if getattr(state['session'],'experimental_label',None):present_mode('Mode: '+state['session'].experimental_label)
                refresh_controls()
                if native():
                    s=state['session'];present_mode('Mode: '+('Cursor' if s.mode=='cursor' else 'Motion controllers')+' · '+window_theme.app_name(s.observed_package)+(' · controllable' if s.input_ready else ' · input paused'))
                details={}
                if live:
                    s=state['session'];details=dict(current_app=s.observed_package,mode=s.mode,control_available=s.input_ready,manual_override=s.manual_cursor_override)
                phase('window_ready',session=state['session'].id,retains_existing_game=adopt,**details)
            elif kind=='failed':
                combo.configure(state='readonly');refresh_controls();refresh_switches()
                message=state['unavailable_reason'] or state['failure']
                if state['initial_cursor']:
                    fail_initial_cursor(message,can_switch=False)
                status.set(message)
                canvas_error_label.configure(text=ended_text(message,state['photo'] is not None))
                retry_button.configure(state='normal')
                if not guest_now:takeback_button.configure(state='normal')
                if state['unavailable_reason']:present_mode('Motion controllers unavailable · a physical controller is awake' if 'physical controller is awake' in state['unavailable_reason'] else 'Experimental mode unavailable · connect and wake the right controller')
                phase('unavailable' if state['unavailable_reason'] else 'failed',error=message,control_available=False,current_app=initial_package or app)
                if os.environ.get('PFDM_FAIL_FAST')=='1':
                    state['fail_fast_exit']=True
                    state['closing']=True
                    if channel:channel.close()
                    window.destroy();return
            elif kind=='route_control_lost':on_control_lost(value)
            elif kind=='route_ended':
                release();events.put(('stopped',value))
            elif kind=='audio_done':
                state['busy']=False
                if value:status.set('Sound: '+value)
                write_status();refresh_switches()
            elif kind=='stopped':
                app_windows_wake.set()
                state['tracking_lost']=False;state['tracking_repairing']=False;state['reconnect']=None
                state['tracking_auto_pending']=False;state['tracking_repair_failed']=False
                if tracking_banner.winfo_manager():tracking_banner.place_forget()
                show_question(None)
                combo.configure(state='disabled' if guest_now else 'readonly');refresh_controls();refresh_switches()
                stopped_msg=('Mirror stopped · PC VR Direct stays connected' if guest_now else 'Stopped · headset restored') if not value else 'Cleanup: '+'; '.join(value)
                status.set(stopped_msg)
                phase('finished',cleanup_errors=value)
                if run_folder:
                    try:(run_folder/'result.json').write_text(json.dumps({'clean':not value,'cleanup_errors':value,'errors':[state['failure']] if state['failure'] else [],'unavailable_reason':state['unavailable_reason'],'ended_note':ended_note(state['session']),'backend':'standalone','session':state['session'].id if state['session'] else None,**({'guest_mirror':True} if guest_now else {}),**({'input_via':VIA} if test_input else {})}),encoding='utf-8')
                    except OSError:pass
                    state['closing']=True
                if state['closing']:
                    if channel:channel.close()
                    window.destroy();return
        poll_recording()
        shutting_down = showing_shutdown(state, startup_cancel.is_set())
        if not guest_now and (telemetry['visible'] or telemetry_csv.get()):
            try:
                reader=performance_reader()
                if reader is not None and now-telemetry['painted_at']>=.5:
                    from telemetry import display_sample
                    telemetry['painted_at']=now
                    text=display_sample(reader.snapshot(),generation=getattr(state['session'],'input_generation',None),now=now)
                    if reader.report.get('read_error'):text+='\n'+reader.report['read_error']
                    if reader.report.get('csv_error'):text+='\nCould not save the performance sample.'
                    elif reader.report.get('csv_file'):text+='\nPerformance samples saved to CSV.'
                    telemetry_text.set(text)
                elif reader is None and shutting_down:telemetry_text.set('')
                elif reader is None:telemetry_text.set('Waiting for the session to finish starting…' if state['busy'] else 'Performance is stopped. Start mirroring to read values.')
            except Exception as exc:telemetry_text.set('Performance: '+str(exc))
        wanted='Release mouse\n(RCtrl+Esc)' if raw.active else 'Capture mouse'
        if capture_text.get()!=wanted:capture_text.set(wanted)
        # Trial option: stop the picture after some seconds while the session and the Home widget stay, to measure Home without capture.
        off=getattr(state['session'],'video_off_after',None) if state['session'] else None
        if off is not None and state['video'] and state.get('paint') and now-state['paint']['first']>off:
            import threading as _threading
            stopping=state['video'];state['video']=None;_threading.Thread(target=stopping.stop,daemon=True).start()
            state['session'].video_stopped=True;state['session'].report['video_stopped_for_trial']=time.time();status.set('Trial · picture stopped; the session stays')
        # The mirror's own news (the Clean mirror falling back, coming back), shown once on the status line.
        notice=getattr(state['video'],'notice',None) if state['video'] else None
        if isinstance(notice,tuple) and notice is not state.get('video_notice'):
            state['video_notice']=notice;status.set(notice[0])
        window_video=state.get('window_video')
        video=window_video or state['video']
        fast=state.get('picture_window')
        if fast and video:video=fast.turn(state,video,window_video,max(36,apps_bar.winfo_reqheight()+10) if state.get('app_windows') else 0)
        # The close worker can hold the video lock for seconds while stopping the decoder.
        if video and not shutting_down:
            frame=video.latest()
            if frame and frame[0]!=state['seq']:
                made=fast is not None and not isinstance(frame[2],bytes)  # already made for this window
                state['seq']=frame[0];state['frame_time']=frame[1];image=frame[2] if made else Image.open(io.BytesIO(frame[2]));state['image_size']=image.size
                roll=0 if window_video else state.get('straighten') or 0
                top=max(36,apps_bar.winfo_reqheight()+10) if state.get('app_windows') else 0
                if window_video:image=trim_window(image)
                pair=state['video_view']=='half_sbs' and not window_video
                available=canvas.winfo_width(),canvas.winfo_height()
                direct=made and fast.draw(state,image,show_opening)
                if (not made and surface and available[1]>top and min(available)>1
                    and not getattr(state['session'],'app_opening',None)
                    and available[0]*available[1]>image.width*image.height):
                    if pair:
                        fitted,eyes=eye_geometry(image,available)
                        targets=list(eyes.values())
                    else:
                        fitted=fit_image(image.size,(available[0],available[1]-top))
                        eyes=None
                        targets=[((available[0]-fitted[0])//2,top+(available[1]-top-fitted[1])//2,*fitted)]
                    direct=surface.paint(image,targets,pair,roll)
                    if direct:
                        if state.get('photo_item') is not None:canvas.delete('all')
                        state['photo'],state['photo_item']=surface,None
                        state['eye_rects']=eyes
                        state['image_rect']=(0,0,*available) if pair else targets[0]
                if not direct:
                    if surface:surface.frame=None
                    if state['video_view']=='half_sbs' and not window_video:
                        image,state['eye_rects']=fit_half_sbs(image,(canvas.winfo_width(),canvas.winfo_height()))
                        if roll:image=straighten(image,list(state['eye_rects'].values()),roll,2.0)   # Half SBS eyes are squeezed to half width
                    else:
                        state['eye_rects']=None
                        fitted=fit_image(image.size,(canvas.winfo_width(),canvas.winfo_height()-top))
                        if image.size!=fitted:image=image.resize(fitted,Image.Resampling.BILINEAR)
                        if roll:image=straighten(image,[(0,0,*image.size)],roll)
                    # Reuse the picture object and the canvas item: creating both for every picture cost more than decoding it.
                    centre=(canvas.winfo_width()/2,top+(canvas.winfo_height()-top)/2);photo=state.get('photo')
                    if photo is None or state.get('photo_item') is None or (photo.width(),photo.height())!=image.size:
                        state['photo']=ImageTk.PhotoImage(image);canvas.delete('all');state['photo_item']=canvas.create_image(*centre,image=state['photo'])
                    else:
                        photo.paste(image);canvas.coords(state['photo_item'],*centre)
                    state['image_rect']=((canvas.winfo_width()-image.width)/2,top+(canvas.winfo_height()-top-image.height)/2,image.width,image.height)
                    show_opening(image,window_video)
                if pair and 'status_before_3d' in state:
                    before=state.pop('status_before_3d')
                    if status.get()==VIEW_3D_WAIT:status.set(before)
                # Where the turned picture sits in the window, for turning each click back by the same angle.
                state['straight']=((roll,[state['image_rect']],1.0) if state['eye_rects'] is None else (roll,list(state['eye_rects'].values()),2.0)) if roll else None
                if state['session']:
                    state['session'].report['window_video_transform']={'presentation':state['video_view'],
                        'view_dimensions':list(state['image_size']),'image_rect':list(state['image_rect']),
                        'eye_rects':state['eye_rects'],'canvas_dimensions':[canvas.winfo_width(),canvas.winfo_height()],
                        'fullscreen':layout.fullscreen,**(fast.report() if made else {'renderer':'gdi' if direct else 'tk'}),'window_frame_sequence':frame[0],'capture_host_monotonic':frame[1],'straighten_degrees':roll}
                def painted(frame=frame):
                    if state['seq']==frame[0]:
                        state['painted_frame']=frame
                        if sandbox_input:
                            from sandbox_frames import publish as publish_sandbox_frame
                            publish_sandbox_frame(channel.folder,frame,state['image_size'])
                        s=state['session']
                        # Pictures actually painted in this window, for the session report (the video report counts what arrived).
                        if state['busy'] and status.get().startswith('Waking the headset') and not switch_off_state[0]['waiting_for_controllers_off']:
                            status.set('Picture live · finishing setup…' if view_only else 'Picture live · preparing controls…')
                        now=time.monotonic();paint=state.setdefault('paint',{'count':0,'first':now})
                        paint['count']+=1;paint.setdefault('recent',[]).append(now);del paint['recent'][:-600]
                        # Age of each picture when it reaches the window, to compare with its age when it became ready.
                        paint.setdefault('ages',[]).append(1000*(now-frame[1]));del paint['ages'][:-600]
                        if s and live and not state.get('guest_mirror') and not state.get('picture_slowed') and paint['count']%30==0 and len(paint['recent'])>1:
                            asked=(getattr(s,'video_options',None) or {}).get('max_fps')
                            rate=(len(paint['recent'])-1)/max(.001,paint['recent'][-1]-paint['recent'][0]);age=sorted(paint['ages'])[len(paint['ages'])//2]
                            video=state.get('video')
                            if picture_too_slow(asked,rate,age,now-paint['first'],len(paint['ages'])) and hasattr(video,'reopen'):
                                state['picture_slowed']=True
                                s.video_options={**s.video_options,'max_fps':SLOW_PICTURE_FPS}
                                s.report['picture_slowed']={'asked':asked,'painted_fps':round(rate,1),'median_age_ms':round(age),'now_asked':SLOW_PICTURE_FPS}
                                video.reopen();paint['recent'].clear();paint['ages'].clear()
                                status.set(slow_picture_notice(asked))
                        if s and paint['count']%30==0 and now>paint['first']:
                            metrics=window_paint_metrics(paint,now,state.get('ticks'),state.get('tick_work',0))
                            if metrics is not None:
                                s.report['window_paint']=metrics
                                write_status()
                        if live and s and s.mode=='cursor' and s.cursor and state['cursor_point']:
                            u,v=state['cursor_point'];s.cursor.submit('move',u,v,frame)
                        held=state.get('cursor_wait')
                        if held and held['frame']!=frame[0]:flush_cursor_wait(frame)
                window.after_idle(painted)
            if video.error:status.set(('Mirror: '+video.error+' · Stop mirroring and start again to retry') if guest_now else ('Video: '+video.error+' · Stop and start to reconnect'))
        # The exit panel may be visible in Raw or on a separate system layer. Update even when the frame is frozen.
        exit_words='' if shutting_down else raw_picture_notice(state.get('question'),video,window_video,layout.folds.panels['left'])
        if exit_words:
            width=max(100,canvas.winfo_width()-60)
            if exit_note.cget('text')!=exit_words or exit_note.cget('wraplength')!=width:
                exit_note.configure(text=exit_words,wraplength=width)
        elif exit_note.winfo_manager():exit_note.place_forget()
        show_notice = not shutting_down and state['photo'] is not None and (preparing_control(initial_mode, state) or (state.get('lost_notice') and control_off()))
        # Below the app buttons when they show.
        notice_y = 12 + (apps_bar.winfo_height() + 6 if apps_bar.winfo_manager() else 0)
        if show_notice and (not preparing.winfo_manager() or str(preparing.place_info().get('y')) != str(notice_y)):
            preparing.place(relx=.5, y=notice_y, anchor='n')
        elif not show_notice and preparing.winfo_manager():
            preparing.place_forget()
        tracking_words = tracking_banner_message(state)
        show_tracking = tracking_words is not None
        if show_tracking and tracking_banner_text.get() != tracking_words:tracking_banner_text.set(tracking_words)  # follows the repair's steps
        tracking_y = notice_y + (preparing.winfo_height() + 8 if show_notice and preparing.winfo_manager() else 0)
        if show_tracking and (not tracking_banner.winfo_manager() or str(tracking_banner.place_info().get('y')) != str(tracking_y)):
            tracking_banner.place(relx=.5, y=tracking_y, anchor='n')
            tracking_banner.lift()
        elif not show_tracking and tracking_banner.winfo_manager():
            tracking_banner.place_forget()
        if exit_words:
            place_exit_notice(exit_note,tracking_y+(tracking_banner.winfo_height()+8 if show_tracking else 0))
        no_picture = live and state['photo'] is None and not state['closing'] and not state.get('failure') and not state.get('unavailable_reason')
        if no_picture and not starting.winfo_manager():
            starting.place(relx=.5, rely=.5, anchor='center')
        elif not no_picture and starting.winfo_manager():
            starting.place_forget()
        # With a picture already shown the failure was not said and the image just froze; say it over it.
        show_error = live and not state['closing'] and bool(state.get('failure') or state.get('unavailable_reason'))
        if show_error and not canvas_error.winfo_manager():
            canvas_error.place(relx=.5, rely=.5, anchor='center')
        elif not show_error and canvas_error.winfo_manager():
            canvas_error.place_forget()
        update_view_bar()
        if start_button is not None:
            want_start = 'disabled' if (state['busy'] or (state['session'] is not None and not state['session'].closed)) else 'normal'
            if start_button.cget('state') != want_start:
                start_button.configure(state=want_start)
        ended=state['session']
        if (live and ended is not None and getattr(ended,'closed',False) and not state['closing'] and not state['busy']
                and not state.get('failure') and not state.get('unavailable_reason')):
            # The session ended by itself (its owner or helper stopped and it restored the headset): close this window
            # the normal way instead of leaving it open over everything with a still picture.
            state['closing']=True;stop()
        if state['frame_time'] is not None and now-state.get('title_time',0)>=.25:
            state['title_time']=now
            app_window=state.get('window_video')
            # An app window sends a picture only when it changes: an idle Termux read "image 8.12s old" as if frozen.
            if guest_now:window.title(f'{GUEST_TITLE} · image {time.monotonic()-state["frame_time"]:.2f}s old')
            elif app_window is not None:window.title('Unofficial PFDMR Manager · Control · '+app_window.label)
            else:window.title(mirror_title(time.monotonic()-state['frame_time'],state['session']))
        s=state['session']
        if live and s and state['capture_after_mode'] and s.mode=='hand' and s.video_ready and state['painted_frame'] and state['painted_frame'][1]>=s.input_changed_at:
            state['capture_after_mode']=False;capture()
        if (live and s is not None and not getattr(s,'closed',False) and not getattr(s,'bridge_route',False)
                and getattr(s,'active_package',None)==HOME and control_of(s)=='controllers'
                and (raw.active or (channel and channel.dispatching)) and ('q' in game.keys or 'e' in game.keys)):
            direction=(1.0 if 'q' in game.keys else 0.0)-(1.0 if 'e' in game.keys else 0.0)
            prev_turn=state.get('home_turn_tick')
            dt_turn=min(.05,max(.005,now-prev_turn)) if prev_turn is not None else .02
            state['home_turn_tick']=now
            if direction:
                view[0]=((view[0]+direction*90.0*dt_turn+180.0)%360.0)-180.0
                publish(True)
        else:
            state['home_turn_tick']=None
        if s and s.closed and raw.active:release()
        if stop_file and not external_stop[0] and stop_file.exists() and not state['closing']:
            state['closing']=True;stop()
        state['tick_work']=state.get('tick_work',0.0)+time.perf_counter()-tick_started
        window.after(state['picture_window'].delay() if state.get('picture_window') else 5,tick)
    def close():state['closing']=True;stop()
    def app_action(component=None):
        if ui_state['apps']['pending']:raise RuntimeError('Wait for the current app request.')
        if state['session'] is None or state['session'].closed:raise RuntimeError('Start control before choosing a headset app.')
        s=state['session'];release()
        ui_state['apps']={**ui_state['apps'],'pending':True,'version':ui_state['apps']['version']+1,'error':None}
        def work():
            result=None;error=None
            try:
                from sandbox_ui import catalog_request
                result=catalog_request(s,{'action':'refresh'} if component is None else {'action':'launch','component':component},run_folder)
            except Exception as exc:error=str(exc)
            events.put(('sandbox_apps_done',(s.id,result,error,component)))
        threading.Thread(target=work,daemon=True).start()
        return {'accepted':True}
    from sandbox_ui import UiActions
    ui_actions=UiActions({'prepare_text':prepare_text,'send_text':send_text_batch,'system_dialog':system_dialog,
                          'align_aim':align_aim,'point_aim':lambda:point_button.invoke() if point_button else None,'refresh_apps':app_action,'open_app':app_action})
    def sandbox_action(command):
        current=state['session']
        if current is None or current.closed or state['busy'] or state['switching'] or state['closing']:raise RuntimeError('Wait for the current control operation.')
        if control_off():raise RuntimeError(CONTROL_OFF)
        return ui_actions.dispatch(command)
    def sandbox_state():
        frame=state['painted_frame'];after=aim['ready_after']
        return {**ui_state,'aim':{'active':aim['samples'] is not None,'mapped':aim['model'] is not None,
                'index':aim['index'],'ready':after is not None and frame is not None and frame[1]>=after},
                'features':{'view_controls':state['session'] is not None and not control_off() and not aim_only() and look_box is not None and front_button is not None,
                            'mouse_turns_view':look.get(),
                            'direct_typing':getattr(state['session'],'mode',None)=='cursor' and
                                            getattr(state['session'],'active_package',None) in ('com.yvr.spatialhome','com.yvr.main')},
                'package':getattr(state['session'],'observed_package',None)}
    def test_point(x,y):
        if state['image_rect'] is None or state['image_size'] is None:raise ValueError('No current painted image.')
        width,height=state['image_size']
        if not 0<=x<width or not 0<=y<height:raise ValueError('Point is outside the current image.')
        x,y=canvas_image_point(x,y,state['image_size'],state['image_rect'],view=state['video_view'],eye_rects=state['eye_rects'])
        active=state.get('straight')
        return straightened_point(x,y,active[1],active[0],active[2]) if active else (x,y)
    channel=TestInputChannel(window,canvas,sandbox_folder if sandbox_input else run_folder,enabled=test_input,
        purpose="sandbox" if sandbox_input else "test",
        handlers={'raw_motion':motion,'raw_button':button,'raw_wheel':wheel,'key':key,'stop':stop,'point':test_point,'control':apply_control,'menu_hold':headset_menu,'headset_settings':headset_settings,'headset_displays':headset_displays,'button_press':apply_button_press,'level_view':apply_level_view,'view':set_view_channel,'ui':sandbox_action},
        describe=lambda:{'image_size':state['image_size'],'image_rect':state['image_rect'],'eye_rects':state['eye_rects'],'video_view':state['video_view'],
                         'button_press':state.get('button_press','auto'),
                         'level_view':{'mode':state.get('level_view_mode','off'),'degrees':state.get('level_view_degrees',0.0)},
                         'view':list(view),
                         'mode':getattr(state['session'],'mode',None),'frame':state['seq'],'busy':state['busy'],'status':status.get(),
                         'control':'preparing' if state.get('initial_cursor') else control_of(state['session']),'switching':state['switching'],
                         'cursor_start_error':state.get('cursor_start_error'),'failure':state.get('unavailable_reason') or state.get('failure'),
                         'recording':{'starting':media['pending'] is not None,'active':media['job'] is not None and not media['job'].done.is_set(),'waiting_keyframe':media['job'] is not None and 'first_source_pts_us' not in media['job'].report,'report':dict(media['job'].report) if media['job'] is not None else media['last_report']},
                         'telemetry':{'visible':telemetry['visible'],'csv_enabled':telemetry_csv.get(),'sample':telemetry['reader'].snapshot() if telemetry['reader'] is not None else None,
                                      'report':dict(telemetry['reader'].report) if telemetry['reader'] is not None else None},
                         'gamepad':gamepad[0].describe(),'layout':layout.describe(),
                         'ui':sandbox_state() if sandbox_input else None,
                         'video_ready':getattr(state['session'],'video_ready',False),'backend_session':getattr(state['session'],'id',None)})
    window.protocol('WM_DELETE_WINDOW',close);window.after(16,tick)
    if adopt or is_guest:combo.configure(state='disabled')
    if is_guest:
        if stop_button is not None:
            stop_button.configure(text=GUEST_STOP_LABEL)
            layout.help(stop_button,'Stops this view-only mirror window. PC VR Direct stays connected.')
        view_stop_button.configure(text=GUEST_STOP_LABEL)
        layout.help(view_stop_button,'Stops this view-only mirror window. PC VR Direct stays connected.')
        view_show_button.configure(text='Options')
        layout.help(view_show_button,'Shows view-only options (2D/3D, Fullscreen, Screenshot, Record, Stop mirroring).')
        mirror_choice.set(MIRROR_LABELS['clean'])
        mirror_combo.configure(state='disabled')
        layout.help(mirror_combo,'View-only mirroring during PC VR Direct uses only the Raw mirror.')
        takeback_button.configure(state='disabled')
        takeback_button.pack_forget()
        for widget in (capture_button,keys_button,press_combo,gamepad_box,gamepad_choice,hand_choice,
                       look_box,front_button,centre_button,headset_settings_button,headset_displays_button,
                       straighten_box,roll_combo,roll_scale,telemetry_csv_box,*hand_buttons):
            if widget is not None:
                try:widget.configure(state='disabled')
                except tk.TclError:pass
        refresh_switches()
    if auto_start:window.after(0,start)
    if state['initial_cursor']:window.after(0,initial_cursor_switch)
    layout.finish()
    if fullscreen:window.after(0,toggle_fullscreen)
    if live and not is_guest:threading.Thread(target=watch_app_windows,daemon=True).start()
    apply_controls(window,'play',enabled=layout.help_enabled)
    reveal_test_window(window,test_input)
    try:window.mainloop()
    finally:
        loop_finished.set()
        try:gamepad[0].close()
        finally:
            channel.close()
            if external_stop[0]:external_stop[0].close()
            raw.stop()
            try:escape_hook.stop()
            except Exception:pass
            shutdown_session_components(state, media)
            desktop_cleanup=activation.close()
            if test_input:channel._write('desktop-cleanup.json',{'via':VIA,**desktop_cleanup})
    if state.get('fail_fast_exit'):
        raise SystemExit(1)
