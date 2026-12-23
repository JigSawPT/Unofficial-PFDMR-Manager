"""Opt-in scrcpy UHID gamepad, inside an existing owned standalone session.

No discovery, owner, video, keyboard/mouse forwarding or Windows input injection.
SDL needs its small window to dispatch gamepad events; do not use --no-window.
"""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

VR_MODE = 'VR motion controllers'
ANDROID_MODE = 'Android gamepad (2D apps)'
MODES = (VR_MODE, ANDROID_MODE)
ANDROID_HELP = '''Android gamepad (2D apps; choose beside Use gamepad)
The PC gamepad is forwarded as an Android gamepad, not as VR controllers.
Buttons, sticks and D-pad keep their normal gamepad roles; the app chooses the actions.
Open and focus the 2D app on the headset. The small gamepad window must stay open.
This mode continues in the background. RCtrl+G off, RCtrl+Esc here or Stop session disconnects it.
Mouse and keyboard are not forwarded by that window. Xbox login is separate.'''


HOME_PACKAGES = ('com.yvr.spatialhome', 'com.yvr.main')


def parse_focused_display_id(windows_dump):
    """Focused display ID from `dumpsys window windows`, or None when absent or ambiguous."""
    for pattern in (r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$', r'(?m)^\s*mFocusedDisplayId=(\d+)\s*$'):
        found = re.findall(pattern, windows_dump or '')
        if len(found) == 1:
            return int(found[0])
    return None


def find_2d_task(activities_dump, display=None):
    """Visible 2D app task (outside Home displays 0 and 2) as (task_dict, reason).
    When `display` is None and multiple 2D apps are visible, refuses to guess ('multiple_2d_apps')."""
    tasks = []
    current_display = None
    current_task = None
    for line in (activities_dump or '').splitlines():
        disp = re.match(r'^Display #(\d+)', line)
        if disp:
            current_display = int(disp.group(1))
            current_task = None
            continue
        task = re.match(r'^\s*\* Task\{[^\n]*?#(\d+)\b[^\n]*\}', line)
        if task:
            current_task = int(task.group(1)) if 'visible=true' in line else None
            continue
        if current_display in (None, 0, 2) or current_task is None:
            continue
        act = re.search(r'(?:topResumedActivity=|\* Hist\s+#\d+:\s+|Resumed:\s+)ActivityRecord\{\S+ u0 ([\w.]+)/', line)
        if act and not act.group(1).startswith(HOME_PACKAGES):
            if all(item['display'] != current_display for item in tasks):
                tasks.append({'display': current_display, 'task_id': current_task, 'package': act.group(1)})
    if display is not None:
        wanted = int(display)
        for item in tasks:
            if item['display'] == wanted:
                return item, None
        return None, 'no_2d_app'
    if not tasks:
        return None, 'no_2d_app'
    if len(tasks) > 1:
        return None, 'multiple_2d_apps'
    return tasks[0], None


def focus_2d_app(shell, *, display=None, attempts=3, sleep=time.sleep, pause=0.25):
    """Give focus to a 2D app window via `cmd activity task focus <taskId>` without touching its content,
    then confirm FocusedDisplayId (firmware 191 succeeds ~3/5 and fails silently ~2/5 with rc=0)."""
    activities = shell('dumpsys', 'activity', 'activities', timeout=8, check=False) or ''
    target, reason = find_2d_task(activities, display=display)
    if target is None:
        return {'focused': False, 'reason': reason, 'attempts': []}
    before = parse_focused_display_id(shell('dumpsys', 'window', 'windows', timeout=8, check=False) or '')
    if before == target['display']:
        return {'focused': True, 'already_focused': True, **target, 'focused_display': before, 'attempts': []}
    tried = []
    after = before
    for number in range(1, max(1, int(attempts)) + 1):
        reply = shell('cmd', 'activity', 'task', 'focus', str(target['task_id']), timeout=8, check=False) or ''
        if pause:
            sleep(pause)
        after = parse_focused_display_id(shell('dumpsys', 'window', 'windows', timeout=8, check=False) or '')
        tried.append({'attempt': number, 'reply': reply.strip(), 'focused_display': after})
        if after == target['display']:
            return {'focused': True, 'already_focused': False, **target, 'focused_display': after, 'attempts': tried}
    return {'focused': False, 'reason': 'focus_not_confirmed', **target, 'focused_display': after, 'attempts': tried}


def close_owned_window(pid, title):
    """Ask only our exact SDL window to quit, without activation or global input."""
    if os.name != 'nt':raise RuntimeError('Android gamepad forwarding requires Windows.')
    user=ctypes.WinDLL('user32',use_last_error=True)
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    user.EnumWindows.argtypes=[callback_type,wintypes.LPARAM];user.EnumWindows.restype=wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    user.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
    user.PostMessageW.restype=wintypes.BOOL
    found=[]
    @callback_type
    def visit(hwnd,_):
        owner=wintypes.DWORD();user.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
        if owner.value==pid:
            text=ctypes.create_unicode_buffer(512);user.GetWindowTextW(hwnd,text,len(text))
            if text.value==title:found.append(hwnd)
        return True
    # EnumWindows can return 0 with no error set (seen as "WinError 0, the operation completed
    # successfully"); only a real error code is a failure.
    if not user.EnumWindows(visit,0):
        error=ctypes.get_last_error()
        if error:raise ctypes.WinError(error)
    if not found:raise RuntimeError('The owned Android gamepad window was not found; shutdown is unconfirmed.')
    for hwnd in found:
        if not user.PostMessageW(hwnd,0x0010,0,0):raise ctypes.WinError(ctypes.get_last_error()) # WM_CLOSE


class AndroidGamepad:
    """One owned client. Session.previews also closes it on external Stop/error."""
    def __init__(self,session,*,popen=None,window_close=None):
        self.session=session;self.popen=popen or subprocess.Popen
        self.window_close=window_close or close_owned_window
        self.token=uuid.uuid4().hex;self.title='PFDM Android gamepad '+self.token
        self.process=None;self.log=None;self.clean=None;self.lock=threading.Lock()
        self._sleep=time.sleep
        self.report={'kind':'android-gamepad','transport':'scrcpy 5.0.1 UHID',
                     'keyboard':False,'mouse':False,'video':False,'audio':False,'token':self.token}

    def _save(self):
        (self.session.output/('android-gamepad-'+self.token+'.json')).write_text(json.dumps(self.report,indent=2),encoding='utf-8')

    def start(self):
        # External Stop uses the same lock through Session.close: it must
        # observe either no child, or the registered child, never a gap.
        with self.session.close_lock:
            return self._start_owned()

    def _start_owned(self):
        s=self.session
        s.identity() # Existing common transport and the session's serial/boot checks.
        if s.closed or 'ready' not in s.report:raise RuntimeError('Start the headset session before enabling Android gamepad.')
        root=Path(__file__).resolve().parents[2]
        exe=root/'.tools/scrcpy-win64-v5.0.1/scrcpy.exe'
        if not exe.is_file():raise RuntimeError('scrcpy 5.0.1 is missing. Run the normal installer first.')
        args=[str(exe),'--serial='+s.endpoint,'--gamepad=uhid','--keyboard=disabled','--mouse=disabled',
              '--no-video','--no-audio','--no-power-on','--no-clipboard-autosync','--window-title='+self.title,
              '--window-width=360','--window-height=120']
        if s.seconds:args.append('--time-limit='+str(s.seconds))
        env=os.environ.copy();env['ADB']=str(s.adb)
        env['SDL_WINDOW_ACTIVATE_WHEN_SHOWN']='0'
        # No SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS here: scrcpy sets that hint itself, and the environment variable
        # overrode it and made it print "Could not allow joystick background events"; the events reach it in the
        # background without it.
        env.pop('SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS',None)
        self.log=(s.output/('android-gamepad-'+self.token+'.log')).open('w',encoding='utf-8')
        try:
            self.process=self.popen(args,stdin=subprocess.DEVNULL,stdout=self.log,stderr=subprocess.STDOUT,
                                    env=env,cwd=exe.parent,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except Exception:
            self.log.close();self.log=None;raise
        s.previews.append(self)
        self.report.update(pid=self.process.pid,requested=True,window_title=self.title)
        self._save();return self

    def focus_app(self,display=None,attempts=3):
        """Try to focus the 2D app window for Android gamepad input without touching app content."""
        shell=getattr(self.session,'shell',None)
        if not callable(shell):
            return None
        try:
            result=focus_2d_app(shell,display=display,attempts=attempts,sleep=self._sleep)
        except Exception as error:
            result={'focused':False,'reason':'focus_read_failed','error':str(error)[:200],'attempts':[]}
        self.report['focus']=result
        try:
            self._save()
        except OSError:
            pass
        return result

    def stop(self):
        with self.lock:
            if self.clean is not None:return self.clean
            errors=[]
            try:
                if self.process is not None:
                    if self.process.poll() is None:self.window_close(self.process.pid,self.title)
                    code=self.process.wait(timeout=5)
                    if code!=0:raise RuntimeError('scrcpy exited with code '+str(code)+'.')
            except Exception as error:errors.append(str(error))
            self.clean=not errors
            if self.log:self.log.close();self.log=None
            self.report.update(clean=self.clean,cleanup_errors=errors,returncode=self.process.poll() if self.process else None)
            self._save();return self.clean


class StandaloneGamepad:
    """Mutually exclusive VR mapper / Android forwarding; VR remains the default."""
    def __init__(self,vr,status,*,android_factory=None):
        self.vr=vr;self.status=status;self.android_factory=android_factory or AndroidGamepad
        self.mode=VR_MODE;self.android=None;self.enabled=False

    def set_enabled(self,enabled,*,mode=None,session=None,display=None):
        mode=self.mode if mode is None else mode
        if mode not in MODES:raise ValueError('Unknown gamepad mode.')
        if enabled and self.enabled and mode==self.mode:return
        if self.enabled or self.android is not None:
            self.vr.set_enabled(False)
            if self.android is not None:
                if not self.android.stop():raise RuntimeError('Android gamepad shutdown is unconfirmed. Stop the session and check its log.')
                self.android=None
            self.enabled=False
        self.mode=mode
        if enabled and not self.enabled:
            if mode==VR_MODE:self.vr.set_enabled(True)
            else:
                if session is None:raise RuntimeError('Start the headset session before enabling Android gamepad.')
                self.android=self.android_factory(session)
                try:self.android.start()
                except Exception:
                    if self.android.process is not None:
                        if not self.android.stop():self.enabled=True
                    else:self.android=None
                    raise
                focus=self.android.focus_app(display=display) if hasattr(self.android,'focus_app') else None
                if isinstance(focus,dict) and focus.get('focused'):
                    self.status('Gamepad forwarding on · 2D app focused · RCtrl+G to stop')
                elif isinstance(focus,dict) and focus.get('reason')=='focus_not_confirmed':
                    self.status('Android gamepad on · focus stayed on Home — click the 2D app window once · RCtrl+G off disconnects')
                elif isinstance(focus,dict) and focus.get('reason')=='no_2d_app':
                    self.status('Android gamepad on · open and focus a 2D app on the headset · RCtrl+G off disconnects')
                elif isinstance(focus,dict) and focus.get('reason')=='multiple_2d_apps':
                    self.status('Android gamepad on · click the 2D app you want to control · RCtrl+G off disconnects')
                else:
                    self.status('Android gamepad forwarding requested · focus the 2D app on the headset · RCtrl+G off disconnects')
            self.enabled=True
        elif not enabled:self.status('Gamepad off')

    def poll(self,elapsed,*,active=True):
        if not self.enabled:return
        if self.mode==VR_MODE:
            self.vr.poll(elapsed,active=active);self.enabled=self.vr.enabled
        elif self.android.process.poll() is not None:
            clean=self.android.stop();self.enabled=False
            self.status('Android gamepad disconnected' if clean else 'Android gamepad ended with an error · check the session log')

    def close(self):
        try:self.set_enabled(False)
        finally:self.vr.close()

    def describe(self):
        if self.mode==VR_MODE:return {**self.vr.describe(),'mode':self.mode}
        return {'enabled':self.enabled,'mode':self.mode,'source':'scrcpy 5.0.1 SDL → Android UHID',
                'pid':self.android.process.pid if self.android and self.android.process else None,
                'clean':self.android.clean if self.android else None}
