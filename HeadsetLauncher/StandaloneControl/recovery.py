"""Explicit SOS commands. No owner, injection, inventory, or GUI dependencies."""
import argparse
import json
import re
from session import Session,utc,ANY,ACKNOWLEDGED
from unified_mouse import HOME
from live_session import live_foreground,visible_package

ACTIONS=('back','home','recenter','close-app','restore-box-discovery')
SETTLE_MS=15000

def recenter_refusal(s):
    """Why Recenter must wait, or None. Two Recenters followed by a restart seconds after a Home that had just woken
    the displays caused trouble, so the runtime command is sent only with the headset awake for SETTLE_MS.
    It does not require the displays to be on, as Recenter view does not (HeadsetRecenter.ps1): a session with "Turn
    off headset displays" (the default) keeps the headset awake with its displays off."""
    power=s.shell('dumpsys','power',timeout=8)
    if not re.search(r'(?m)^\s*mWakefulness=Awake\s*$',power):
        return 'The headset is asleep. Wake it, wait a few seconds and press the "Recenter headset view" button again.'
    woke=re.search(r'mLastWakeTime=\d+ \((\d+) ms ago\)',power)
    if not woke or int(woke[1])<SETTLE_MS:
        return 'The headset has only just woken up. Wait a few seconds and press the "Recenter headset view" button again.'
    return None

def focused_window_package(activities,windows):
    """The app of the focused 2D window (its own display, not the Home's 0 or 2), or None."""
    focused=re.findall(r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$',windows)
    if len(focused)!=1 or focused[0] in ('0','2'):return None
    section=re.search(r'(?ms)^Display #'+focused[0]+r' .*?(?=^Display #|\Z)',activities)
    if not section:return None
    found=re.search(r'(?:topResumedActivity=|\* Hist +#\d+: |Resumed: )ActivityRecord\{\S+ u0 ([\w.]+)/',section.group(0))
    return found.group(1) if found else None

def current_package(s):
    activities=s.shell('dumpsys','activity','activities',timeout=8)
    windows=s.shell('dumpsys','window',timeout=8)
    foreground=live_foreground(activities,windows)
    # With a 2D app window focused the Home is the foreground, but the app to close is the focused window's app,
    # not the Home ("part of the headset's own software").
    if foreground==HOME:
        window=focused_window_package(activities,windows)
        if window:return window
    return visible_package(activities,windows,foreground)

def execute(s,action):
    if action not in ACTIONS:raise ValueError('Unknown SOS action.')
    # Back, Home and closing an app are plain Android commands and work on any firmware. Recenter
    # is a VR runtime command (a named dumpsys option, no Binder number): after the user's Continue.
    s.firmware_policy=ACKNOWLEDGED if action=='recenter' else ANY
    identity=s.identity()
    report={'action':action,'utc':utc(),'identity':identity,'effect_confirmed':False}
    if action=='restore-box-discovery':
        from box_discovery import recover
        report.update(reply=recover(s), effect_confirmed=True)
    elif action=='back':
        # The full dump also contains the focus saved at the last app hang.
        windows=s.shell('dumpsys','window','windows',timeout=8)
        displays=re.findall(r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$',windows)
        if len(displays)!=1:raise RuntimeError('The focused screen was not identified; Back was not sent.')
        report['display_id']=int(displays[0])
        report['reply']=s.shell('input','-d',displays[0],'keyevent','KEYCODE_BACK',timeout=8)
    elif action=='home':
        report['reply']=s.shell('am','start','-n',HOME+'/com.yvr.launchersdk.UnityPlayerActivity',timeout=10)
    elif action=='recenter':
        # This is the explicit recenter command, never the crash-prone -d dump, and only on a settled, awake headset.
        refusal=recenter_refusal(s)
        if refusal:raise RuntimeError(refusal)
        report['reply']=s.shell('dumpsys','vrruntimeservice_native','--do_recenter',timeout=8)
    else:
        package=current_package(s)
        if package.startswith(('android','com.android.','com.yvr.','pt.pfdm.','org.pdfm.')):
            raise RuntimeError("The app in front is part of the headset's own software, so it was not closed.")
        pid=s.shell('pidof',package)
        if not re.fullmatch(r'[1-9][0-9]*',pid):raise RuntimeError('A single process for the app was not identified.')
        s.identity()
        if current_package(s)!=package or s.shell('pidof',package)!=pid:
            raise RuntimeError('The foreground app changed; request discarded.')
        report.update(package=package,pid=pid)
        report['reply']=s.shell('am','force-stop',package,timeout=8)
        report['effect_confirmed']=s.shell('pidof',package,check=False)==''
        if not report['effect_confirmed']:raise RuntimeError('Closing the app was not confirmed.')
    reply=report.get('reply','')
    if any(x in reply for x in ('Error:','Exception','Permission Denial')):raise RuntimeError(reply)
    return report

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--action',required=True,choices=ACTIONS);args=parser.parse_args()
    try:
        # Uses the established endpoint and identity check. This channel does
        # not wait for the Play window, its sender, or the session mutex.
        result=execute(Session('home'),args.action)
        print(json.dumps({'success':True,'result':result},ensure_ascii=False));return 0
    except Exception as exc:
        print(json.dumps({'success':False,'error':str(exc)},ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
