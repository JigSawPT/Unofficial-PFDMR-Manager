"""Explicit app inventory/launch requests; importing or reading cache is inert."""
import argparse
import importlib.util
import json
import re
import shlex
import sys
import time
import uuid
from pathlib import Path
import app_groups
from session import Session,ROOT,HERE,APPS,utc,DEOVR_PACKAGES,ANY,write_reservation

STATE=ROOT/'HeadsetLauncher/state'
CACHE=STATE/'app-catalog.json'
HOME_PACKAGE='com.yvr.spatialhome'
OPEN2D_JAR=HERE/'build/pfdm-open2d.jar'   # native/Open2D.java, built by native/build_open2d.py


def power_key(s, key, origin, reason, **options):
    """The wake or sleep key, then one line in the power-key journal; a missing journal never holds it back."""
    try:
        import power_keys
    except Exception:
        return s.shell('input', 'keyevent', key, **options)
    return power_keys.send(s.shell, key, origin=origin, reason=reason, serial=getattr(s, 'serial', None),
                           boot=getattr(s, 'boot', None), **options)


def session_ending(s):
    """True when the session that asked for an app is stopping: it does not wait for the app.

    With control on, the follower's stop event says so. With control off (picture only), that event stays set from
    the moment control was turned off, so the session's own lifetime event decides (otherwise
    every launch in picture-only mode after control was turned off failed with 'Control ended before the app
    opened')."""
    if getattr(s,'closed',False):return True
    stop=getattr(s,'follow_stop',None)
    if not getattr(s,'input_enabled',True) and getattr(s,'message_stop',None) is not None:stop=s.message_stop
    return stop is not None and stop.is_set()


def full_component(target):
    """package/full.Class: Android's launcher lists may give the class as .Name, and the 2D service does not expand it."""
    package,cls=target.split('/',1)
    return package+'/'+(package+cls if cls.startswith('.') else cls)


def open_2d(s,target):
    """Open a 2D app the way the Home opens it, through the headset's 2D service, not `am start`.
    `am start` of a 2D app can block Android for about 70 s (Dream Box: the YVR starter calls the 2D service
    while it holds the window lock); this request holds no lock and opened the Dream Box 3 times in 3.
    Returns (True, reply) when the service took it, (False, why) when it was not asked (then `am start` is used), and
    (None, why) when the outcome is unknown (then nothing else is sent, and the caller looks for the window)."""
    full=full_component(target)
    # The service crashes on an activity it cannot find (seen on the headset: the Home then lost its 2D windows until it
    # restarted), so only the activity Android itself resolves for this app is sent.
    resolved=[line.strip() for line in (s.shell('cmd','package','resolve-activity','--brief','-c','android.intent.category.LAUNCHER',
                                                 full.split('/')[0],timeout=10,check=False) or '').splitlines() if line.strip()]
    if not resolved or '/' not in resolved[-1] or full_component(resolved[-1])!=full:
        return False,'activity not resolved as '+full
    if not OPEN2D_JAR.is_file():
        return False,'helper missing'
    remote='/data/local/tmp/pfdm-open2d-'+uuid.uuid4().hex+'.jar'
    try:
        s.adb_run('push',str(OPEN2D_JAR),remote,timeout=30)
    except Exception as error:
        s.shell('rm','-f',remote,timeout=8,check=False)
        return False,'push failed: '+str(error)[:120]
    try:
        reply=s.shell('CLASSPATH='+remote+' app_process / Open2D '+shlex.quote(full),timeout=30,check=False) or ''
    except Exception as error:
        return None,'reply unknown: '+str(error)[:120]
    finally:
        s.shell('rm','-f',remote,timeout=8,check=False)
    if 'OPEN2D sent' in reply:return True,reply.strip()
    return (False,reply.strip()[:200]) if 'OPEN2D error' in reply else (None,reply.strip()[:200])


def permission_dialog_over(text,package):
    """True when a permission request sits in one of `package`'s own visible tasks. Only those count:
    looking in the whole listing would let a dialog of the app in front get Back whenever the
    app to close is only listed somewhere in the background."""
    for block in re.split(r'(?m)(?=^\s*\* Task\{)',text or ''):
        header=re.match(r'\s*\* Task\{[^\n]*?\bA=\d+:'+re.escape(package)+r'\b[^\n]*',block)
        if header is None or 'visible=false' in header[0]:continue
        # The next task or display begins where this one ends.
        own=re.split(r'(?m)^Display #',block,1)[0]
        # With the task's own activity records, only they count: a line after the last task (topResumedActivity) may
        # belong to another one.
        records=re.findall(r'(?m)^\s*\* Hist\s+#\d+: ActivityRecord\{[^}\n]*\}',own)
        if 'com.android.permissioncontroller' in ('\n'.join(records) if records else own):return True
    return False


def _clean_leftovers():
    try:
        from workarounds import enabled
        return enabled('clean_leftover_windows')
    except Exception:
        return False


def stop_app_and_clear_tasks(s,package,own_clean_up=False):
    """Stop `package` and remove any leftover standard Android task records (Wolvic, SideQuest and Story keep a task
    after `am force-stop`, causing Home to ask 'Quit the app and continue?' on the next launch).
    Also dismisses a foreground permission dialog (Story) with Back if one sits over the package.
    For flat apps the clean-up is one of the optional fixes (workarounds.py clean_leftover_windows): switched
    off, only the force-stop. PC VR's own app (Steam Link, Virtual Desktop) passes own_clean_up=True: its clean-up is
    part of the connection and stays as it was."""
    clean=own_clean_up or _clean_leftovers()
    if clean:
        before=s.shell('dumpsys activity activities',timeout=10,check=False) or ''
        if permission_dialog_over(before,package):
            s.shell('input','keyevent','KEYCODE_BACK',timeout=8,check=False)
    opening=getattr(s,'app_opening',None)
    s.shell('am','force-stop',package,timeout=20)
    if opening and opening.get('package')==package and s.app_opening is opening:
        s.app_opening=None
    if not clean:return []
    # Once stopped, a 2D app's task (VLC) is listed only under recents, not activities.
    after=(s.shell('dumpsys activity activities',timeout=10,check=False) or '')+'\n'+(s.shell('dumpsys activity recents',timeout=10,check=False) or '')
    tasks=list(dict.fromkeys(re.findall(r'Task\{\S+ #(\d+) type=standard [^\n}]*?\bA=\d+:'+re.escape(package)+r'\b',after)))
    for task in tasks:
        s.shell('am','stack','remove',task,timeout=10,check=False)
    return tasks


def close_window_app(s,package,*,immersive=False,pcvr=False):
    """Explicit Close or Exit only. The exit panel hides the grid and does not restore it."""
    def resumed():
        text=s.shell('dumpsys activity activities',timeout=8,check=False) or ''
        return re.findall(r'(?m)^\s*topResumedActivity=ActivityRecord\{\S+ u\d+ ([\w.]+)/',text)
    try:before=resumed()
    except Exception:before=[]
    if pcvr:
        stop_app_and_clear_tasks(s,package,own_clean_up=True)
    else:
        stop_app_and_clear_tasks(s,package)
    # A cached process is not a window. Never send a Home key, dismiss Settings, cover a
    # surviving app or race the reopening of the headset app that shared this display.
    home={HOME_PACKAGE,'com.yvr.main'}
    if package not in before or getattr(s,'closed',False):return
    if pcvr:
        # VRLink can be the sole resumed activity after its 2D chooser hid the grid.
        if set(before)-{HOME_PACKAGE,package}:return
    elif immersive:
        # The VR app occupies the main display while Home shows the exit panel.
        if set(before)!={HOME_PACKAGE,package}:return
    elif not home.issubset(before):return
    try:
        if set(resumed())!=home:return
        from headset_panel import send
        send(s.shell,'grid')
    except Exception as exc:
        # The app was closed even if the Home could not show the library.
        if hasattr(s,'report'):s.report['grid_after_close_error']=str(exc)


def immersive_on_main_display(s):
    """The immersive app in front on display 0, or None. The headset runs one immersive app at a time on display 0;
    its Home lives on display 2 and each 2D window on a virtual display of its own."""
    text=s.shell('dumpsys activity activities',timeout=8,check=False) or ''
    on_main=False
    for line in text.splitlines():
        header=re.match(r'\s*Display #(\d+)',line)
        if header:
            on_main=header.group(1)=='0';continue
        if on_main:
            record=re.search(r'ActivityRecord\{\S+ u\d+ ([\w.]+)/',line)
            if record:return None if record.group(1)==HOME_PACKAGE else record.group(1)
    return None


def app_info(s,package):
    """What the headset's own app manager says (the data its Home uses): immersive or not, and the controllers the app
    needs (controllerType 0 none, 1 controllers only, 3 controllers or hands). None for what cannot be read."""
    reply=s.shell('content','call','--uri','content://com.yvr.downloadmanager.service','--method',
                  'getInstlledAppInfoNew','--arg',package,timeout=10,check=False) or ''
    vr=re.search(r'"isVrApp":(true|false)',reply);controller=re.search(r'"controllerType":(\d+)',reply)
    return {'vr':None if not vr else vr.group(1)=='true','controller':None if not controller else int(controller.group(1))}


def is_vr_app(s,package):
    """The headset's own answer (the flag its Home uses): True, False, or None when it cannot be read."""
    return app_info(s,package)['vr']


KINDS=STATE/'app-kinds.json'


def update_kinds(s,apps):
    """The kind shown after each app's name ("2D window" or "VR app"), asked of the headset for apps not known yet.
    The file was written once and Refresh list never added to it: Termux, installed later, showed the
    debuggable guess "Motion controllers (likely)". Known kinds are kept as they are."""
    try:kinds=json.loads(KINDS.read_text(encoding='utf-8'))
    except (OSError,ValueError):kinds={}
    if not isinstance(kinds,dict):kinds={}
    changed=False
    for row in apps:
        pkg=row['package']
        if pkg in kinds or row.get('system'):continue
        try:info=app_info(s,pkg)
        except Exception:continue
        if info['vr'] is None:continue
        kinds[pkg]=('VR app · needs controllers' if info['controller']==1 else 'VR app') if info['vr'] else '2D window'
        changed=True
    if changed:
        temp=KINDS.with_suffix('.tmp');temp.write_text(json.dumps(kinds,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(KINDS)
    return kinds


def controllers_connected(s):
    """True when a headset controller was seen in the last five minutes (its battery in the tracking log), as the
    main window shows it; None when the log cannot be read."""
    try:
        from headset_battery import parse_controllers,virtual_controllers_ended
        now=float((s.shell('date','+%s',timeout=8,check=False) or '').strip())
        return parse_controllers(s.shell('logcat','-d','-v','epoch','-s','ControllerFWUpgrade:I',timeout=8,check=False) or '',now,
                                 virtual_controllers_ended()) is not None
    except (ValueError,RuntimeError):
        return None

def component(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+/[A-Za-z0-9_.$]+',value):
        raise ValueError('Invalid Android launch component.')
    return value

def control(package,debuggable=False):
    if package in DEOVR_PACKAGES:return ''
    if package=='com.yvr.spatialhome':return 'Motion controllers / Cursor'
    if package in {v[1] for v in APPS.values()}:return 'Motion controllers'
    if package=='com.yvr.appstore':return 'Home cursor'
    if debuggable:return 'Motion controllers (likely)'
    return ''

def normalize(rows):
    apps={}
    for row in rows:
        launch=component(row['component']);package=launch.split('/')[0]
        if row['package']!=package:raise ValueError('Inventory package/component mismatch.')
        apps[package]={'package':package,'component':launch,'label':str(row['label']) or package,
                       'debuggable':bool(row['debuggable']),'control':control(package,bool(row['debuggable']))}
    return sorted(apps.values(),key=lambda row:(row['label'].casefold(),row['package']))

def app_label(package,catalog_path=None):
    """Display name for package from the saved app catalog, or package when unknown."""
    path=Path(catalog_path) if catalog_path is not None else CACHE
    try:
        apps=json.loads(path.read_text(encoding='utf-8-sig')).get('apps',[])
    except (OSError,ValueError,AttributeError):
        return package
    for row in apps:
        if isinstance(row,dict) and row.get('package')==package:
            label=str(row.get('label') or '').strip()
            if label:return label
    return package

def forget(serial,package):
    """Drops a removed app from the saved list of this headset; another headset's list is left alone."""
    try:cache=json.loads(CACHE.read_text(encoding='utf-8'))
    except (OSError,ValueError):return
    if cache.get('serial')!=serial:return
    cache['apps']=[row for row in cache.get('apps',[]) if row.get('package')!=package]
    temp=CACHE.with_suffix('.tmp');temp.write_text(json.dumps(cache,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(CACHE)

def install_open(s, request, progress=None):
    """One complete APK through the existing backup/install/catalog/launch path."""
    from apk_install import install, BackupVerificationError
    if not isinstance(request.get('apk'), str) or not request['apk'].strip():
        raise ValueError('Choose one APK file.')
    try:
        installed = install(s, {**request, 'require_backup': True},
                            progress=progress, base_apk_only=True)
    except BackupVerificationError as error:
        raise RuntimeError('The backup could not be verified. Nothing was installed.') from error
    package = installed['incoming']['package']
    try:
        catalog = perform(s, {'action': 'refresh'})
        matches = [row for row in catalog['apps'] if row['package'] == package]
        if len(matches) != 1:
            raise RuntimeError('The APK was installed, but no launcher activity was found. Nothing was opened.')
        app = matches[0]
        if progress:progress('open')
        launched = perform(s, {'action': 'launch', 'component': app['component']})
    except RuntimeError as error:
        # The APK is on the headset by now: say so, so the person opens it instead of dropping it again. A moment without
        # the PC's ADB server (seen after a 45 MB install) showed only "daemon still not running".
        text = str(error).strip()
        if 'installed' in text:raise
        if 'daemon' in text or 'cannot connect' in text:text = 'The connection to the headset dropped for a moment.'
        raise RuntimeError('The app was installed but not opened. ' + text) from error
    # Installed is not opened: with another VR app in front, or an app that needs controllers and
    # none on, the launch only asks. The window asks the person the same questions as the app list and then opens it,
    # without installing again; until then nothing is handed to control.
    return {**installed, 'package': package, 'component': app['component'],
            'label': app['label'], 'control': app['control'], 'launch': launched,
            'installed': True, 'control_handoff_ready': launched.get('requested') is True}


def perform(s,request,progress=None):
    identity=s.identity()
    if request['action']=='install-open':return install_open(s,request,progress)
    if request['action']=='install-apk':
        from apk_install import install
        return install(s,request)
    if request['action']=='remove-app':
        from apk_install import remove
        report=remove(s,request)
        forget(identity['serial'],request['package'])
        return report
    if request['action']=='close-app':
        # An app opened from section 4 is closed from section 4 too, not only
        # from SOS. The window offers it only for an app it opened itself.
        package=str(request.get('package') or '')
        if not re.fullmatch(r'[A-Za-z][\w]*(\.[A-Za-z][\w]*)+',package):raise ValueError('Choose an app from the list.')
        # Only an app of this headset's list, the one the window shows; never the Home.
        try:cache=json.loads(CACHE.read_text(encoding='utf-8'))
        except (OSError,ValueError):cache={}
        listed={row.get('package') for row in cache.get('apps',[]) if isinstance(row,dict)}
        if package in (HOME_PACKAGE,'com.yvr.main') or cache.get('serial')!=identity['serial'] or package not in listed:
            raise ValueError('Choose an app from the list.')
        running=(s.shell('pidof',package,timeout=8,check=False) or '').split()
        # The same process that section 4 opened: an app closed in the headset and opened there again is the person's.
        opened=set(str(request.get('pid') or '').split())
        if running and opened and not any(p in running for p in opened):
            return {'package':package,'was_running':True,'closed':False,'opened_again':True}
        has_activity=False
        if not running:
            has_activity=(' '+package+'/') in (s.shell('dumpsys activity activities | grep ActivityRecord',timeout=8,check=False) or '')
        was_open=bool(running) or has_activity
        if was_open:close_window_app(s,package)
        return {'package':package,'was_running':was_open,'closed':was_open}
    if request['action']=='restore-steamlink':
        from apk_install import put_back
        return put_back(s,request)
    if request['action']=='check-steamlink':
        from apk_install import steam_link_status
        return steam_link_status(s)
    if request['action']=='refresh':
        remote='/data/local/tmp/pfdm-app-inventory-'+uuid.uuid4().hex+'.jar'
        try:
            s.adb_run('push',str(HERE/'build/app-inventory.jar'),remote)
            output=s.shell('CLASSPATH='+remote,'app_process','/','AppInventory',timeout=45)
            lines=[line[len('PFDM_APPS1:'):] for line in output.splitlines() if line.startswith('PFDM_APPS1:')]
            if len(lines)!=1:raise RuntimeError('Android app inventory did not return one result.')
            apps=normalize(json.loads(lines[0]))
            from apk_install import PROTECTED, PROJECT_HELPERS, listed_packages
            try:
                third_party=listed_packages(s,'-3')
                verified=True
            except Exception:
                third_party=None
                verified=False
            for row in apps:
                pkg=row['package']
                if pkg in PROTECTED or pkg in PROJECT_HELPERS or pkg.startswith('com.yvr.'):
                    row['system']=True;row['removable']='protected'
                elif verified:
                    is_sys=pkg not in third_party
                    row['system']=is_sys;row['removable']='protected' if is_sys else 'removable'
                else:
                    row['system']=False;row['removable']='unverified'
            result={'serial':identity['serial'],'updated_utc':utc(),'apps':apps}
            kinds=update_kinds(s,apps)
            for row in apps:row['group']=app_groups.classify(row['package'],app_groups.kind_is_vr(kinds.get(row['package'])),bool(row.get('system')))
            temp=CACHE.with_suffix('.tmp');temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(CACHE)
            return result
        finally:s.shell('rm','-f',remote,check=False)
    if request['action']=='launch':
        target=component(request['component'])
        cache=json.loads(CACHE.read_text(encoding='utf-8'))
        if cache['serial']!=identity['serial'] or target not in {row['component'] for row in cache['apps']}:
            raise RuntimeError('Refresh the app list for this headset before opening this app.')
        # A window in the headset Home stays where it was put. Opening an app that is already open only brings that
        # window forward, wherever it is: left open by an earlier session, the App Store came back tilted and behind
        # the Home grid, outside the picture. Android's reply is the same in both cases, so the open
        # activity is read first. The caller is told, and `fresh` closes the app so it opens in a new window in front.
        package=target.split('/')[0]
        # The Clean mirror does not show the headset's loading screen; the control window says what is opening.
        s.app_opening={'package':package,'label':next((row.get('label') for row in cache['apps'] if row['component']==target),package),
                       'at':time.monotonic()}
        def has_window():
            return (' '+package+'/') in s.shell('dumpsys activity activities | grep ActivityRecord',timeout=8,check=False)
        def ending():
            return session_ending(s)
        def appeared(reads):
            for _ in range(reads):
                if ending():raise RuntimeError('Control ended before the app opened.')
                if has_window():return True
                time.sleep(1)
            return False
        def asleep():
            return 'Awake' not in s.shell('dumpsys power | grep mWakefulness=',timeout=8,check=False)
        route={'two_d':None,'opened_by':None}
        def start():
            # A 2D app not already open goes through the headset's 2D service, as the Home opens it (open_2d above).
            if route['two_d'] is None:
                route['two_d']=package!=HOME_PACKAGE and is_vr_app(s,package) is False
            if route['two_d'] and not (was_open and not fresh):
                try:
                    sent,reply=open_2d(s,target)
                except Exception as error:
                    sent,reply=False,str(error)[:200]
                if sent is not False:
                    route['opened_by']='2d service' if sent else '2d service (outcome unknown)'
                    return reply
                route['fallback']=reply
            route['opened_by']='am start'
            # OEM spatial activities can throw in Android's synchronous -W waiter.
            # Submit the ordinary launcher intent once; this receipt is a request,
            # and the existing live observer establishes the resulting foreground.
            reply=s.shell('am','start','-a','android.intent.action.MAIN','-c','android.intent.category.LAUNCHER',
                          '-f','0x10200000','-n',shlex.quote(target),timeout=30)
            if 'Error:' in reply or 'Exception' in reply:raise RuntimeError(reply)
            return reply
        # The headset runs one immersive app at a time: opening a second one makes the Home ask «Quit the app and
        # continue?» inside the headset, which nobody may see. The person is asked on the PC instead,
        # and only after a yes is the open app closed and the new one opened.
        closed_other=None
        if package!=HOME_PACKAGE:
            other=immersive_on_main_display(s)
            # The system's own base activity (com.yvr.main, not immersive) sits on display 0 when no app is open.
            if other and other!=package and is_vr_app(s,package) and is_vr_app(s,other):
                if not request.get('close_other'):
                    labels={row['package']:row.get('label') for row in cache['apps']}
                    return {'requested':False,'needs_close':other,'other_label':labels.get(other) or other,
                            'component':target,'label':labels.get(package) or package}
                stop_app_and_clear_tasks(s,other);time.sleep(1);closed_other=other
        # An app made for controllers only makes the headset ask «Connect the Controller» when none is on, and the
        # question waits inside the headset. Outside a control session (whose virtual controllers count) the person is
        # told first and can still open it.
        if package!=HOME_PACKAGE and not request.get('without_controllers') and getattr(s,'follow_stop',None) is None:
            if app_info(s,package)['controller']==1 and controllers_connected(s) is False:
                labels={row['package']:row.get('label') for row in cache['apps']}
                return {'requested':False,'needs_controllers':True,'component':target,'label':labels.get(package) or package,
                        'closed_other':closed_other}
        # The Home itself is always open and is never closed from here.
        was_open=package!=HOME_PACKAGE and has_window()
        fresh=bool(request.get('fresh')) and was_open
        if fresh:
            stop_app_and_clear_tasks(s,package);time.sleep(1)
        # Record whether the package already had a running process (e.g. Termux
        # in the background with no visible window) so section 4's Close button never kills a pre-existing process.
        pid_before=(s.shell('pidof',package,timeout=8,check=False) or '').split()[:1] if package!=HOME_PACKAGE and not fresh else []
        # A headset that is asleep answers «Starting» and opens nothing (seen with the headset resting and no session:
        # the App Store never got a window), and an app that is already open would look opened. So a sleeping headset
        # is woken first, and then the window is looked for.
        woke=asleep()
        if woke:
            power_key(s,'KEYCODE_WAKEUP','app launch','a sleeping headset opens no app',timeout=20);time.sleep(2)
        output=start()
        if not appeared(5):
            if not woke and asleep():
                power_key(s,'KEYCODE_WAKEUP','app launch','the app did not appear and the headset had fallen asleep',timeout=20);time.sleep(2);woke=True
                output=start()
            if not appeared(8):
                try:
                    from headset_question import read as asking
                    question=asking(s)
                except Exception:
                    question=None
                if question:
                    # Keep the install receipt and selected package. The intent went out,
                    # but there is no app window to hand to Control yet.
                    controllers=question.get('name')=='showNoControllerThroughDialog' and question.get('about')==package
                    # The headset asks for controllers even for an app it lists as needing none (a developer's own build).
                    # Outside a session its question is cancelled and the person is asked on the PC, as for the
                    # apps that say so beforehand: there the Manager can start the virtual controllers and open the app.
                    if controllers and not request.get('without_controllers') and getattr(s,'follow_stop',None) is None:
                        try:
                            from headset_question import cancel
                            gone=cancel(s,question)
                        except Exception:
                            gone=False
                        if gone:
                            labels={row['package']:row.get('label') for row in cache['apps']}
                            return {'requested':False,'needs_controllers':True,'component':target,
                                    'label':labels.get(package) or package,'closed_other':closed_other}
                    return {'requested':False,'launch_sent':True,'component':target,'closed_other':closed_other,
                            'headset_question':question['title'],'controller_question':controllers}
                raise RuntimeError('The headset took the request but the app did not open. Wake the headset and try again.')
        # The process section 4 opened, so its Close button never closes the same app opened again another way.
        pids=(s.shell('pidof',package,timeout=8,check=False) or '').split() if package!=HOME_PACKAGE else []
        already_running=bool(pid_before and pids and pid_before[0] in pids)
        return {'requested':True,'component':target,'android_reply':output,'opened_by':route['opened_by'],**({'open_2d_skipped':route['fallback']} if route.get('fallback') else {}),
                **({'pid':' '.join(pids)} if pids and not already_running else {}),
                'visible_effect_confirmed':False,'left_open':True,
                'already_open':was_open and not fresh,'already_running':already_running,'reopened':fresh,'woke':woke,'closed_other':closed_other}
    raise ValueError('Unknown app action.')

def video_stopped(s):
    """True when the session's picture stream was stopped intentionally, so no new frame can restore video_ready."""
    if getattr(s,'video_stopped',False):return True
    report=getattr(s,'report',None)
    if isinstance(report,dict) and report.get('video_stopped_for_trial'):return True
    video_previews=[p for p in (getattr(s,'previews',None) or ()) if hasattr(p,'latest')]
    return bool(video_previews) and all(getattr(p,'closed',False) for p in video_previews)

def process_requests(s):
    """Executed by the existing live follower, never by a second owner."""
    launched=False
    for path in sorted(s.output.glob('app-request-*.json')):
        claimed=path.with_suffix('.working')
        try:path.rename(claimed)
        except FileNotFoundError:continue
        reply=path.with_suffix('.reply')
        try:
            request=json.loads(claimed.read_text(encoding='utf-8'))
            if time.time()>request['expires']:raise RuntimeError('App request expired before execution.')
            with s.mode_lock:
                if request['action'] in ('launch','install-apk','install-open','remove-app','restore-steamlink'):
                    launched=True
                    from dataclasses import replace
                    left,right=[replace(h,trigger=0,buttons=0,sx=0,sy=0) for h in s.last_hands]
                    # Cursor fallback can be ready with the normal publisher
                    # refused before startup. There is no controller input to
                    # release in that case; launching still uses this owner.
                    producer=getattr(s,'producer',None)
                    has_live_producer=(not hasattr(s,'producer')) or (producer is not None and producer.poll() is None)
                    if (not getattr(s,'controller_unavailable',False) and getattr(s,'input_enabled',True)
                            and not getattr(s,'paused_for_foreground',False) and has_live_producer):
                        Session.send_game(s,left,right)
                    s.last_hands=(left,right)
                    s.input_ready=False
                    if not video_stopped(s):s.video_ready=False
                    s.input_generation+=1;s.input_changed_at=time.monotonic()
                if request['action']=='install-open':
                    def progress(stage):
                        with path.with_suffix('.progress').open('a',encoding='utf-8') as stream:
                            stream.write(json.dumps({'stage':stage})+'\n')
                    result=perform(s,request,progress=progress)
                else:result=perform(s,request)
                launched=launched or request['action'] in ('launch','install-apk','install-open','remove-app','restore-steamlink')
            data={'success':True,'result':result}
        except Exception as exc:data={'success':False,'error':str(exc)}
        reply.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        claimed.unlink()
    return launched

def execute(request,live_run=None,progress=None):
    if live_run:
        run=Path(live_run).resolve()
        if run.parent!= (ROOT/'HeadsetLauncher/Mouse/runs').resolve():raise ValueError('Invalid live run path.')
        status=json.loads((run/'status.json').read_text(encoding='utf-8'))
        session=status.get('session','')
        if status.get('phase')!='window_ready' or not re.fullmatch(r'standalone-[a-f0-9]{32}',session):
            raise RuntimeError('The control session is still starting. Try again in a moment.')
        folder=STATE/session
        token=uuid.uuid4().hex;path=folder/('app-request-'+token+'.json');reply=path.with_suffix('.reply')
        allowance=240 if request['action'] in ('install-apk','install-open','remove-app','restore-steamlink') else 55
        request={**request,'expires':time.time()+allowance}
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(request),encoding='utf-8');temp.replace(path)
        until=time.monotonic()+allowance+5
        progress_count=0
        while time.monotonic()<until or path.with_suffix('.working').exists():
            if progress:
                try:lines=path.with_suffix('.progress').read_text(encoding='utf-8').splitlines()
                except OSError:lines=[]
                for line in lines[progress_count:]:
                    try:stage=json.loads(line)['stage']
                    except (ValueError,KeyError):break  # A partial diagnostic line can finish next poll.
                    progress(stage);progress_count+=1
            if reply.exists():
                data=json.loads(reply.read_text(encoding='utf-8'))
                if not data['success']:raise RuntimeError(data['error'])
                return data['result']
            if (folder/'owner/result.json').exists():
                raise RuntimeError('Control ended before the app result. Its status is unknown; check the installed version before retrying.')
            time.sleep(.1)
        raise RuntimeError('App request did not complete; inspect the live session before retrying.')
    # Listing, opening, installing and removing apps use only Android's package and activity
    # managers, so they run on any firmware.
    s=Session('home');s.firmware_policy=ANY;s.identity();STATE.mkdir(parents=True,exist_ok=True)
    spec=importlib.util.spec_from_file_location('catalog_runtime',ROOT/'.tools/headset-runtime.py')
    helper=importlib.util.module_from_spec(spec);sys.modules[spec.name]=helper;spec.loader.exec_module(helper)
    with helper.CaptureMutex():
        write_reservation(s.reservation,{'sessao':s.id,'projeto':'PDFM_MANAGER','inicio_utc':utc(),
                          'o_que_vai_mudar':'Explicit launcher app '+request['action']+'; no tracking or presence changes'})
        try:return perform(s,request,progress=progress) if progress else perform(s,request)
        finally:
            if json.loads(s.reservation.read_text())['sessao']==s.id:s.reservation.unlink()

def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action',choices=['refresh','launch','inspect-apk','install-apk','install-open','check-steamlink','restore-steamlink','remove-app','close-app'],required=True)
    parser.add_argument('--component');parser.add_argument('--package');parser.add_argument('--live-run')
    parser.add_argument('--pid',help='close-app: the process section 4 opened; another process of the same app is left open')
    parser.add_argument('--apk');parser.add_argument('--sha256');parser.add_argument('--require-backup',action='store_true')
    parser.add_argument('--fresh',action='store_true',help='launch: close the app first when it is already open')
    parser.add_argument('--close-other',action='store_true',help='launch: close the immersive app that is open, if the new app is immersive too')
    parser.add_argument('--without-controllers',action='store_true',help='launch: open an app made for controllers even when none is on')
    args=parser.parse_args()
    try:
        if args.action=='inspect-apk':
            from apk_install import describe
            result=describe(args.apk)
        else:
            progress=(lambda stage:print('PFDM_APK_PROGRESS '+json.dumps({'stage':stage}),flush=True)) if args.action=='install-open' else None
            result=execute({'action':args.action,'component':args.component,'package':args.package,'apk':args.apk,'sha256':args.sha256,'require_backup':args.require_backup,'fresh':args.fresh,'close_other':args.close_other,'without_controllers':args.without_controllers,'pid':args.pid},args.live_run,progress=progress)
        print(json.dumps({'success':True,'result':result},ensure_ascii=False));return 0
    except Exception as exc:
        print(json.dumps({'success':False,'error':str(exc)},ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
