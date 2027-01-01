"""Explicit human takeover. Signals owned workers before resolving the headset."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from session import ROOT,Session,utc
from unified_mouse import HOME

STATE=ROOT/'HeadsetLauncher/state'
RUNS=ROOT/'HeadsetLauncher/Mouse/runs'

def power_key(s, key, origin, reason, **options):
    """The wake or sleep key, then one line in the power-key journal; a missing journal never holds it back."""
    try:
        import power_keys
    except Exception:
        return s.shell('input', 'keyevent', key, **options)
    return power_keys.send(s.shell, key, origin=origin, reason=reason, serial=getattr(s, 'serial', None),
                           boot=getattr(s, 'boot', None), **options)


def inside(path,parent):
    path=Path(path).resolve();parent=Path(parent).resolve()
    if not path.is_relative_to(parent) or path==parent:raise ValueError('Reset path is outside the launcher workspace.')
    return path

def signal_owned(*,state=STATE,runs=RUNS,run_folder=None,stop_file=None):
    state=Path(state).resolve();runs=Path(runs).resolve();targets=[];signals=[]
    if run_folder:
        folder=inside(run_folder,runs)
        if not re.fullmatch('[0-9a-f]{32}',folder.name):raise ValueError('Invalid launcher run.')
        if not (folder/'result.json').exists():targets.append(folder)
    reservation=state/'headset-reserva.json'
    if reservation.exists():
        data=json.loads(reservation.read_text(encoding='utf-8-sig'));name=data.get('sessao','')
        if data.get('projeto')=='PDFM_MANAGER' and re.fullmatch(r'standalone-[0-9a-f]{32}',name):
            folder=inside(state/name,state)
            if folder.is_dir():
                report=json.loads((folder/'session.json').read_text(encoding='utf-8-sig')) if (folder/'session.json').exists() else {}
                if not report.get('ended'):targets.append(folder)
    external=inside(stop_file,state) if stop_file else None
    if external and (external.parent!=state or not external.name.startswith(('mouse-stop-','stop-','pcvr-stop-'))):raise ValueError('Invalid launcher stop signal.')
    mouse_run = (Path(run_folder).resolve() if run_folder else None)
    orderly_mouse = (mouse_run in targets and external is not None
                     and external.name == 'mouse-stop-' + mouse_run.name)
    # Every takeover marker precedes every stop marker. Cleanup must see the
    # human target before it can release the lease or restore an Off baseline.
    for folder in dict.fromkeys(targets):
        owner=folder/'owner'
        if owner.is_dir():
            marker=owner/('human-present.request' if orderly_mouse else 'takeover.request')
            marker.write_text(utc(),encoding='ascii');signals.append(str(marker))
    if external:
        Path(str(external)+'.takeover').write_text(utc(),encoding='ascii')
    # A running mouse session retires its cursor before releasing its owner.
    # Keep the emergency stop for orphan owners and other kinds of session.
    deferred_owners = []
    for folder in dict.fromkeys(targets):
        if not folder.is_dir():
            continue
        (folder/'stop.request').write_text('Human RESET',encoding='ascii')
        if (folder/'owner').is_dir():
            if orderly_mouse:
                deferred_owners.append(str(folder/'owner'))
            else:
                (folder/'owner/stop.request').write_text('Human RESET',encoding='ascii')
        signals.append(str(folder/'stop.request'))
    if external:external.write_text('Human RESET',encoding='ascii');signals.append(str(external))
    return {'signals':signals,'deferred_owners':deferred_owners,'owners':[str(x/'owner') for x in dict.fromkeys(targets) if (x/'owner').is_dir()],
            'sessions':[str(x) for x in dict.fromkeys(targets)],
            'mirror_cleanup':str(external)+'.reset-cleanup.json' if external and external.name.startswith('stop-') else None}

def normal_control(s,*,final=False):
    identity=s.identity()
    s.shell('settings','put','system','vr_tracking_enabled','1',timeout=5)
    s.shell('settings','put','system','xr_tracking_hand_enabled','1',timeout=5)
    s.shell('service','call','yvr_runtime','13','i32','1',timeout=5)
    power_key(s,'KEYCODE_WAKEUP','Reset control','normal control: the person gets the headset back awake',timeout=5)
    # Starting the activity can immediately pause Home behind Virtual Desktop.
    # The Home key toggles its exit panel, so only send it once, after cleanup,
    # and never when the panel itself (display 2) is already in front.
    windows=''
    if final:
        from window_dump import current_windows
        try:windows=current_windows(s.shell('dumpsys','window',timeout=5,check=False))
        except subprocess.TimeoutExpired:pass  # No focus evidence: keep the original activity request.
    focus=re.findall(r'(?m)^\s*mCurrentFocus=(Window[{].+)$',windows)
    overlay=(re.findall(r'(?m)^\s*mTopFocusedDisplayId=(\d+)\s*$',windows)==['0']
             and len(focus)==1 and ' VirtualDesktop.Android/' in focus[0])
    if overlay:
        reply=s.shell('input','keyevent','3',timeout=5)
    else:
        reply=s.shell('am','start','-n',HOME+'/com.yvr.launchersdk.UnityPlayerActivity',timeout=5)
    if any(x in reply for x in ('Error:','Exception','Permission Denial')):raise RuntimeError(reply)
    tracking=s.shell('settings','get','system','vr_tracking_enabled',timeout=5)
    hands=s.shell('settings','get','system','xr_tracking_hand_enabled',timeout=5)
    sensor=s.shell('service','call','yvr_runtime','14',timeout=5)
    if tracking!='1' or hands!='1' or not re.search(r'00000000\s+00000001',sensor):raise RuntimeError('Normal input settings were not confirmed.')
    return {'identity':identity,'tracking':tracking,'hands':hands,'sensor':sensor,'home_delivery':reply,'home_request':'key' if overlay else 'activity','visible_effect_confirmed':False}

SIMULATED='/data/local/tmp/pfdm-simulated-'
PROBE=SIMULATED+'probe-'
CONTROLLER='/data/local/tmp/pfdm-standalone-controller'

# The files our own helpers push to the headset and delete themselves once they run. A helper that was killed,
# crashed, or never started leaves its file behind. Only names exactly as the owner makes them.
LEFTOVER_FILES=(r'/data/local/tmp/pfdm-(?:presence|view)-[0-9a-f]{32}-[0-9]+',
                r'/data/local/tmp/pfdm-session-guard-[0-9a-f]{32}-[0-9]+\.sh',
                r'/data/local/tmp/pfdm-awake-lease-fw190\.sh',
                r'/data/local/tmp/pfdm-clean-clock-0[0-9a-f]{7}',
                r'/data/local/tmp/pfdm-clean-0[0-9a-f]{7}\.jar')

def remove_leftover_files(s):
    """Remove those files that no process is using; returns the paths removed."""
    listing=s.shell("find /data/local/tmp -maxdepth 1 -type f -name 'pfdm-*'",timeout=8)
    names=[line.strip() for line in (listing or '').splitlines() if any(re.fullmatch(pattern,line.strip()) for pattern in LEFTOVER_FILES)]
    if not names:return []
    rows=(s.shell('ps','-A','-o','PID,ARGS',timeout=8) or '').splitlines()
    if not rows or rows[0].split()[:2]!=['PID','ARGS']:raise RuntimeError('Could not tell which of our helper files are in use.')
    removed=[]
    reservation=getattr(s,'reservation',None)
    state=Path(reservation).parent if reservation else STATE
    for path in names:
        clean=re.search(r'/pfdm-clean-(?:clock-)?(0[0-9a-f]{7})(?:\.jar)?$',path)
        if clean:
            token=clean.group(1)
            # A pending receipt owns both files, including after a hash refusal.
            if any(state.glob('*/resource-clean-'+token+'.pending.json')):continue
            if any('resource='+token in row.split() for row in rows[1:]):continue
        if any(path in row for row in rows[1:]):continue   # a helper still runs from it
        s.shell('rm','-f',path,timeout=5)
        if s.shell(f'if [ -e {path} ]; then echo PRESENT; fi',timeout=5).strip():raise RuntimeError('Removal was not confirmed: '+path)
        removed.append(path)
    return removed

def remove_home_mode_file(s,own):
    """The file that tells Home which control mode to be in, left by a session of any age or of another Manager folder: while it is
    there no control mode starts. Only while this Take back holds the headset, so never under a running session; True when it went."""
    import state_files
    from home_widget import CONFIG
    reservation=Path(getattr(s,'reservation',None) or STATE/'headset-reserva.json')
    try:held=json.loads(reservation.read_text(encoding='utf-8-sig')).get('sessao')
    except (OSError,ValueError,AttributeError):held=None
    if held!=own or state_files.held_elsewhere(reservation.resolve().parents[2]) is not None:return False
    test=f'if [ -e {CONFIG} ]; then echo PRESENT; fi'
    if not (s.shell(test,timeout=5) or '').strip():return False
    s.shell('rm','-f',CONFIG,timeout=5)
    if (s.shell(test,timeout=5) or '').strip():raise RuntimeError('Removal was not confirmed: '+CONFIG)
    return True

def stop_orphan_controllers(s):
    """End controller helpers that a crashed session left running on the headset. They are our own shell processes
    (the file name is ours). Left alone they keep the virtual controllers connected, and the next session finds
    "a physical controller awake" or never gets its own controllers ready."""
    name=CONTROLLER.rsplit('/',1)[1]
    def running():
        reply=s.shell('pidof',name,check=False,timeout=5)
        found=reply.split() if isinstance(reply,str) else []
        return found if all(p.isdecimal() for p in found) else []
    found=running()
    if found:
        s.shell('kill',*found,check=False,timeout=5);time.sleep(3)
        left=running()
        if left:s.shell('kill','-9',*left,check=False,timeout=5);time.sleep(.5)
        if running():raise RuntimeError('A leftover controller helper is still running on the headset.')
    return {'ended':found}

def recovered(folder):
    """True when a Take back already put this session's values back: its takeback-recovered.json lists nothing pending
    (the file is written after the put-back, with what failed; an older file has no list)."""
    try:marker=json.loads((Path(folder)/'takeback-recovered.json').read_text(encoding='utf-8-sig'))
    except FileNotFoundError:return False
    except (OSError,ValueError):return True
    return not (isinstance(marker,dict) and marker.get('pending'))

def mark_recovered(state,unconfirmed,pending):
    """The marker that keeps a session out of the next Take back is written only after its values were put back,
    with the ones still pending; a put-back that failed is tried again by the next Take back or Put back as it was."""
    for item in unconfirmed['sessions']:
        if item['errors']:continue
        (Path(state)/item['session']/'takeback-recovered.json').write_text(json.dumps({'utc':utc(),'pending':sorted(pending)}),encoding='utf-8')

LEFTOVER_HOURS=24*14     # a headset switched off in the middle of a session is often used again only days later
OWNER_WORDS='Owner restoration is unconfirmed'


def nothing_left(report):
    """The only problem told is the owner's own exit, which earlier versions also told after an ordinary stop on a low battery."""
    errors=[str(e) for e in report.get('cleanup_errors') or []]
    return bool(report.get('ended')) and bool(errors) and all(e.startswith(OWNER_WORDS) for e in errors)


def unconfirmed_sessions(state,*,now=None,hours=LEFTOVER_HOURS,active_sessions=(),warnings=None):
    """Control sessions that ended or died without confirming their cleanup and were not taken back yet, newest first."""
    now=time.time() if now is None else now;found=[]
    skip={Path(x).resolve() for x in active_sessions}
    reservation=Path(state)/'headset-reserva.json'
    if reservation.is_file():
        try:
            data=json.loads(reservation.read_text(encoding='utf-8-sig'))
            sid=data.get('sessao')
            if data.get('projeto')=='PDFM_MANAGER' and isinstance(sid,str) and re.fullmatch('standalone-[0-9a-f]{32}',sid):
                skip.add((Path(state)/sid).resolve())
        except (OSError,ValueError):pass
    candidates=list(Path(state).glob('standalone-*'))+list(Path(state).glob('guest-mirror-*'))
    for folder in candidates:
        is_guest=bool(re.fullmatch('guest-mirror-[0-9a-f]{32}',folder.name))
        if (not is_guest and not re.fullmatch('standalone-[0-9a-f]{32}',folder.name)) or recovered(folder):continue
        if folder.resolve() in skip:continue
        try:
            if now-folder.stat().st_mtime>hours*3600:continue
            report=json.loads((folder/'session.json').read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        if not isinstance(report,dict):continue
        if report.get('ended') and not report.get('cleanup_errors') and not list(folder.glob('resource-*.pending.json')):continue
        if nothing_left(report) and now-folder.stat().st_mtime>24*3600:continue
        if is_guest:
            pid,created=report.get('pid'),report.get('created_ticks')
            try:
                from parent_process import is_instance_alive
                if not all(type(v) is int and v>0 for v in (pid,created)):
                    raise ValueError('Missing guest process identity')
                if is_instance_alive(pid,created):continue
            except (ImportError,OSError,ValueError,OverflowError):
                if warnings is not None:
                    warnings.append('Could not check the PC VR mirror. Close it and try recovery again.')
                continue
        found.append((folder.stat().st_mtime,folder,report))
    return [(folder,report) for _,folder,report in sorted(found,key=lambda x:x[0],reverse=True)]

def saved_hands(report):
    """Hand tracking as it was before a session started ('0' or '1'), from its session report, or None.
    Take back puts hand tracking back to that value, as it does for tracking."""
    for value in ((report.get('baseline') or {}).get('hands'), (report.get('owner_baseline') or {}).get('hands_setting')):
        if value in ('0','1'):return value
    return None

def taken_back_hands(folders):
    """The hand tracking from before the first of these session folders that recorded it, or None."""
    for folder in folders:
        try:report=json.loads((Path(folder)/'session.json').read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        value=saved_hands(report) if isinstance(report,dict) else None
        if value is not None:return value
    return None

def lease_values(folder):
    """What a session's keep-awake lease found and set, from its owner/ready.json:
    {'tracking': (before, set), 'sensor': (before, set)}, each only when both are 0 or 1."""
    try:ready=json.loads((Path(folder)/'owner'/'ready.json').read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}
    line=ready.get('ready','') if isinstance(ready,dict) and isinstance(ready.get('ready'),str) else ''
    if not line.startswith('PFDM_AWAKE_READY '):return {}
    fields=dict(part.split('=',1) for part in line.split()[1:] if '=' in part)
    values={}
    for key,before,now in (('tracking','tracking_previous','tracking_current'),('sensor','previous','current')):
        if fields.get(before) in ('0','1') and fields.get(now) in ('0','1'):values[key]=(fields[before],fields[now])
    return values

def read_sensor(s):
    reply=s.shell('service','call','yvr_runtime','14',timeout=5)
    found=re.search(r'00000000\s+0000000([01])',reply or '')
    return found.group(1) if found else None

LIGHT='xr_low_light_quality_enabled'

def light_debt_file(folder):
    return Path(folder)/'owner'/'infrared.pending.json'

def settle_light(s,folders):
    """A session whose owner switched the infrared light on left a note before it did (owner/
    infrared.pending.json). Take back and Put back as it was switch it off again while it is still on, then drop the note;
    a light somebody changed since is left alone. Returns a line for the report, or None when no session left a note."""
    results=[]
    for folder in folders:
        try:note=json.loads(light_debt_file(folder).read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        if not (isinstance(note,dict) and note.get('before')=='0' and note.get('set')=='1'):continue
        raw=s.shell('settings','get','system',LIGHT,timeout=5)
        current=raw.strip() if isinstance(raw,str) else ''
        if current not in ('0','1'):
            results.append('not confirmed (unreadable: '+str(raw)+')');continue
        if current=='1':
            s.shell('settings','put','system',LIGHT,'0',timeout=5)
            after_raw=s.shell('settings','get','system',LIGHT,timeout=5)
            after=after_raw.strip() if isinstance(after_raw,str) else ''
            if after!='0':results.append('not confirmed ('+str(after_raw)+')');continue
            results.append('put back to 0')
        else:results.append('left as it is ('+str(current)+')')
        light_debt_file(folder).unlink(missing_ok=True)
    if not results:return None
    return next((r for r in results if r.startswith('not confirmed')),results[0])

def _owner_result(folder):
    try:
        data=json.loads((Path(folder)/'owner'/'result.json').read_text(encoding='utf-8-sig'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):
        return {}

def _owner_key_restored(report,owner_result,key):
    if isinstance(report,dict) and report.get('owner_restored') is True:
        return True
    if isinstance(owner_result,dict) and not owner_result.get('release_timeout'):
        flag='tracking_restored' if key=='tracking' else 'sensor_restored'
        if owner_result.get(flag) is True:
            return True
    return False

def _hands_restore_pending(report,owner_result):
    if not isinstance(report,dict) or saved_hands(report)!='1':
        return False
    if report.get('hands_restored') is True or report.get('hand_preference_restored') is True:
        return False
    if isinstance(owner_result,dict) and owner_result.get('hands_setting_restored') is True:
        return False
    if report.get('hands_changed') is False or report.get('hand_runtime_restoration_required') is False:
        return False
    if report.get('view_only_start') and not report.get('hands_changed'):
        changes=report.get('control_changes') or []
        if not any(isinstance(c,dict) and c.get('control')=='on' for c in changes) and not report.get('adopted_pid'):
            return False
    return True

def quiet_restore(s,folders):
    """What a session that died left changed goes back without waking the headset
    or opening Home. Each value goes back to what it was before the session only while it still has the value the
    session gave it; a value changed since (by the person, or already put back by the headset itself) is left alone.
    folders: the dead sessions, newest first; the first one that knows a value decides it."""
    wanted={}
    observed=set()
    for folder in folders:
        try:report=json.loads((Path(folder)/'session.json').read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):report={}
        owner_result=_owner_result(folder)
        for key,pair in lease_values(folder).items():
            if key not in observed and not _owner_key_restored(report,owner_result,key):
                wanted[key]=pair
            observed.add(key)
        if saved_hands(report) is not None and 'hands' not in observed:
            observed.add('hands')
            if _hands_restore_pending(report,owner_result):
                wanted['hands']=('1','0')
    settings={'tracking':'vr_tracking_enabled','hands':'xr_tracking_hand_enabled'}
    done={}
    for key,(before,changed) in wanted.items():
        # One value failing (a timeout, a refused write) never stops the others from being tried.
        try:
            if before==changed:done[key]='unchanged by the session';continue
            raw=read_sensor(s) if key=='sensor' else s.shell('settings','get','system',settings[key],timeout=5)
            current=raw.strip() if isinstance(raw,str) else raw
            if current not in ('0','1'):done[key]='not confirmed (unreadable: '+str(raw)+')';continue
            if current!=changed:done[key]='left as it is ('+str(current)+')';continue
            if key=='sensor':s.shell('service','call','yvr_runtime','13','i32',before,timeout=5)
            else:s.shell('settings','put','system',settings[key],before,timeout=5)
            after_raw=read_sensor(s) if key=='sensor' else s.shell('settings','get','system',settings[key],timeout=5)
            after=after_raw.strip() if isinstance(after_raw,str) else after_raw
            done[key]='put back to '+before if after==before else 'not confirmed ('+str(after_raw)+')'
        except Exception as e:done[key]='failed ('+str(e)+')'
    try:
        light=settle_light(s,folders)
        if light is not None:done['light']=light
    except Exception as e:done['light']='failed ('+str(e)+')'
    return done

def recover_unconfirmed(s,state,*,active=False,active_sessions=(),warnings=None):
    """Finish what an unconfirmed session left: its recorded files and its saved tracking and hand-tracking values."""
    import session_resources
    done=[];tracking=None;hands=None
    for folder,report in unconfirmed_sessions(state,active_sessions=active_sessions,warnings=warnings):
        sid=folder.name;item={'session':sid,'errors':[]}
        transport=report.get('transport') or {}
        if transport.get('serial') and transport.get('serial')!=s.serial:continue
        try:session_resources.recover_ended(s.shell,s.adb_run,folder,sid,s.serial,s.boot,s.endpoint)
        except Exception as e:item['errors'].append(str(e))
        if not sid.startswith('guest-mirror-'):
            try:
                import control_recovery
                control_recovery.retire_home_after_end(s,folder)
            except Exception as e:item['errors'].append('Home widget: '+str(e))
            try:
                # The simulated session's own files, named after it (a headset shutdown mid-session can leave
                # its payload and connection helpers behind).
                for path in [PROBE+sid]+[SIMULATED+kind+'-'+sid for kind in ('payload','connection','stop')]:
                    s.shell('rm','-f',path,timeout=5)
                    if s.shell(f'if [ -e {path} ]; then echo PRESENT; fi',timeout=5).strip():
                        item['errors'].append('Probe removal was not confirmed.' if path.startswith(PROBE) else 'Removal was not confirmed: '+path)
            except Exception as e:item['errors'].append(str(e))
        saved=(report.get('owner_baseline') or {}).get('tracking')
        if tracking is None and saved in ('0','1'):tracking=saved
        item['saved_tracking']=saved
        item['saved_hands']=saved_hands(report)
        if hands is None:hands=item['saved_hands']
        done.append(item)
    if done and not active:
        # The shared controller helper belongs to no running session here (the takeover holds the reservation).
        try:s.shell('rm','-f',CONTROLLER,timeout=5)
        except Exception as e:done[0]['errors'].append(str(e))
    return {'sessions':done,'saved_tracking':tracking,'saved_hands':hands}

def _session_identity(folder,report):
    """Recorded (serial, boot) for an unconfirmed session folder, from session.json and owner/ready.json."""
    serials,boots=[],[]
    for mapping in (report.get('transport'),report.get('baseline'),report.get('owner_baseline')):
        if isinstance(mapping,dict):
            if mapping.get('serial'):serials.append(str(mapping['serial']))
            if mapping.get('boot') is not None:boots.append(str(mapping['boot']))
    try:ready=json.loads((Path(folder)/'owner'/'ready.json').read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):ready=None
    if isinstance(ready,dict) and isinstance(ready.get('baseline'),dict):
        base=ready['baseline']
        if base.get('serial'):serials.append(str(base['serial']))
        if base.get('boot') is not None:boots.append(str(base['boot']))
    serial=serials[0] if serials and len(set(serials))==1 else None
    valid=[b for b in boots if b.isdecimal()]
    boot=valid[0] if valid and len(set(valid))==1 else None
    return serial,boot

def other_boot_unconfirmed(state,serial,boot,*,active_sessions=()):
    """Unconfirmed sessions on this exact headset serial from an earlier boot (newest first)."""
    if not serial or not str(boot or '').isdecimal():return []
    current_boot=str(boot)
    matched=[]
    for folder,report in unconfirmed_sessions(state,active_sessions=active_sessions):
        rec_serial,rec_boot=_session_identity(folder,report)
        if rec_serial==serial and rec_boot is not None and rec_boot!=current_boot:
            matched.append((folder,report,rec_boot))
    return matched

def auto_recover_other_boot(s,state=None):
    """Recover leftovers from a session interrupted by a headset reboot BEFORE the new
    session reads its baseline. Restores settings first (verified by readback); only after readback confirms every
    setting are the old files removed and takeback-recovered.json written."""
    current_serial=str(getattr(s,'serial','') or '')
    current_boot=str(getattr(s,'boot','') or '')
    if not current_serial or not current_boot.isdecimal():return None
    if state is None:
        reservation=getattr(s,'reservation',None)
        state=Path(reservation).parent if reservation is not None else STATE
    state=Path(state)
    output=getattr(s,'output',None)
    active=(output,) if output is not None else ()
    other=other_boot_unconfirmed(state,current_serial,current_boot,active_sessions=active)
    if not other:return None
    folders=[folder for folder,_,_ in other]
    # Step 1: put settings back and confirm each one by readback BEFORE touching any receipt or marker.
    restored=quiet_restore(s,folders)
    unrestored={key for key,value in restored.items() if value.startswith(('not confirmed','failed'))}
    if unrestored:
        raise RuntimeError('Automatic recovery after a headset restart could not confirm '
                           + ', '.join(sorted(unrestored))
                           + '. Click the "Take back headset control" button, then try again.')
    # Step 2: every setting is confirmed; now remove the old boot's files and verify each removal.
    import session_resources
    import control_recovery
    done=[];tracking=None;hands=None
    for folder,report,rec_boot in other:
        sid=folder.name;item={'session':sid,'boot':rec_boot,'errors':[]}
        try:session_resources.recover_ended(s.shell,s.adb_run,folder,sid,s.serial,s.boot,s.endpoint)
        except Exception as e:item['errors'].append(str(e))
        if not sid.startswith('guest-mirror-'):
            try:control_recovery.retire_home_after_end(s,folder)
            except Exception as e:item['errors'].append('Home widget: '+str(e))
            try:
                for path in [PROBE+sid]+[SIMULATED+kind+'-'+sid for kind in ('payload','connection','stop')]:
                    s.shell('rm','-f',path,timeout=5)
                    if s.shell(f'if [ -e {path} ]; then echo PRESENT; fi',timeout=5).strip():
                        item['errors'].append('Probe removal was not confirmed.' if path.startswith(PROBE) else 'Removal was not confirmed: '+path)
            except Exception as e:item['errors'].append(str(e))
        saved=(report.get('owner_baseline') or {}).get('tracking')
        if tracking is None and saved in ('0','1'):tracking=saved
        item['saved_tracking']=saved
        item['saved_hands']=saved_hands(report)
        if hands is None:hands=item['saved_hands']
        done.append(item)
    leftover_files=[]
    extra_errors=[]
    try:
        name=CONTROLLER.rsplit('/',1)[1]
        running=s.shell('pidof',name,check=False,timeout=5)
        if not (isinstance(running,str) and running.strip()):
            s.shell('rm','-f',CONTROLLER,timeout=5)
    except Exception as e:extra_errors.append(str(e))
    try:leftover_files=remove_leftover_files(s)
    except Exception as e:extra_errors.append('Leftover files: '+str(e))
    rec={'sessions':done,'saved_tracking':tracking,'saved_hands':hands}
    # Step 3: only sessions whose settings and file removals were all confirmed are marked recovered.
    if not extra_errors:
        mark_recovered(state,rec,set())
    file_errors=[e for item in done for e in item['errors']]+extra_errors
    if file_errors:
        raise RuntimeError('Automatic recovery after a headset restart did not finish: '
                           + '; '.join(file_errors)
                           + '. Click the "Take back headset control" button, then try again.')
    return {'current_boot':current_boot,'restored':restored,'leftover_files':leftover_files,'recovery':rec}

def finished(folder):
    folder=Path(folder)
    try:
        if folder.name.startswith('standalone-'):
            # A Steam Link or Virtual Desktop connection saves its own report name.
            saved=[folder/x for x in ('session.json','steamlink.json','virtualdesktop.json') if (folder/x).exists()]
            return any(json.loads(x.read_text(encoding='utf-8-sig')).get('ended') for x in saved)
        return (folder/'result.json').exists()
    except (OSError,ValueError):return False

TAKE_BACK_MOST = 900     # seconds: no Take back lasts this long; one that did not say its process is over by then


def unreadable_reservation(state, wait=2.0):
    """The lock file is there but holds no record: the PC lost power while Windows was writing it. A file that is being written now
    is empty only for a moment, so it is read again for up to `wait` seconds."""
    path = Path(state) / 'headset-reserva.json'
    deadline = time.monotonic() + wait
    while path.is_file():
        try:
            if isinstance(json.loads(path.read_text(encoding='utf-8-sig')), dict):
                return False
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            return True
        time.sleep(.1)
    return False


def dead_reserved_session(state):
    """Return the reserved PDFM_MANAGER session id only when its recorded session and owner processes are gone. A Take back that was
    cut short (its window closed, the PC restarted) leaves its own; one of an earlier version has no process number."""
    reservation = Path(state) / 'headset-reserva.json'
    if not reservation.is_file():
        return None
    try:
        data = json.loads(reservation.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    sid = data.get('sessao')
    pid, created = data.get('pid'), data.get('created_ticks')
    if (data.get('projeto') == 'PDFM_MANAGER' and isinstance(sid, str) and pid is None and created is None
            and re.fullmatch(r'reset-[0-9a-f]{32}', sid)):
        try:
            return sid if time.time() - reservation.stat().st_mtime > TAKE_BACK_MOST else None
        except OSError:
            return None
    if (data.get('projeto') != 'PDFM_MANAGER' or not isinstance(sid, str)
            or not re.fullmatch(r'(?:standalone|wifi-pairing|reset)-[0-9a-f]{32}', sid)   # a Wi-Fi pairing's own leftover too
            or type(pid) is not int or type(created) is not int):
        return None
    from parent_process import is_instance_alive
    if is_instance_alive(pid, created):
        return None
    owner_ready = Path(state) / sid / 'owner' / 'ready.json'
    if owner_ready.is_file():
        try:
            owner_data = json.loads(owner_ready.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            return None
        owner_pid, owner_created = owner_data.get('owner_pid'), owner_data.get('owner_created_ticks')
        if type(owner_pid) is int and type(owner_created) is int and is_instance_alive(owner_pid, owner_created):
            return None
    return sid


LEFTOVER_REFUSAL = ('The last session did not finish, so nothing was started. Put the headset back first: run '
                    'pfdm.ps1 recover take-back, or click the "Take back headset control" button in the Manager.')

def leftover_warning(state):
    """The warning "The last session did not finish" is still on. A session that left
    something on the headset, or a lock whose session and owner are both gone, is what Take back would put back. Returns the
    sentence the command line refuses to start a session with, or None. A lock whose session is alive is not this warning: the
    command line already says the headset is in use."""
    if (Path(state)/'headset-reserva.json').is_file():
        return LEFTOVER_REFUSAL if dead_reserved_session(state) is not None or unreadable_reservation(state) else None
    return LEFTOVER_REFUSAL if unconfirmed_sessions(state) else None


def interrupted_session(state):
    try:
        reservation = json.loads((state/'headset-reserva.json').read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return None
    sid = reservation.get('sessao')
    if (reservation.get('projeto') == 'PDFM_MANAGER' and isinstance(sid, str)
            and re.fullmatch('standalone-[0-9a-f]{32}', sid)
            and (state/sid/'owner'/'parent-exited.json').is_file()):
        return sid
    return None

def recover_interrupted(state, sid):
    """Let the original owner finish, then retry only its retained reservation."""
    if not re.fullmatch('standalone-[0-9a-f]{32}', sid):
        raise ValueError('Invalid interrupted session.')
    owner = state/sid/'owner'
    marker = json.loads((owner/'parent-exited.json').read_text(encoding='utf-8'))
    if marker.get('owner_pid') and marker.get('owner_created_ticks'):
        from parent_process import wait_for_instance
        wait_for_instance(marker['owner_pid'], marker['owner_created_ticks'])
    if interrupted_session(state) == sid:
        import transport
        source = ROOT/'HeadsetLauncher/Mouse/owner.py'
        attempt = subprocess.run([sys.executable, '-B', str(source), '--execute', '--recover',
                                  '--output', str(owner)], capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', env=transport.owner_env(),
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if attempt.returncode:
            raise RuntimeError(attempt.stderr.strip() or 'Interrupted session restoration failed.')
    restarted = owner/'headset-restarted.json'
    if restarted.is_file() and interrupted_session(state) != sid:
        # The headset restarted after the session stopped; its owner let the reservation go. The rest
        # (its files, tracking and hand tracking) is the normal Take back below.
        return {'headset_restarted': json.loads(restarted.read_text(encoding='utf-8'))}
    result = json.loads((owner/'result.json').read_text(encoding='utf-8'))
    confirmed = all(result.get(key) is True for key in
                    ('parent_cleanup_complete', 'tracking_restored', 'sensor_restored', 'physical_off_restored_if_required'))
    if not confirmed or result.get('cleanup_errors') != [] or result.get('release_timeout') or interrupted_session(state) == sid:
        raise RuntimeError('Restoration of the interrupted session was not confirmed.')
    return str(owner/'result.json')

def recover_pcvr_controllers(state, controllers_factory=None):
    """Restore a crashed PC VR virtual-controller driver registration/setting if pending. The note is in
    %LOCALAPPDATA%\\PFDM Manager; one left in the state folder (where it used to be) is moved there first."""
    from emulated_controllers import PENDING_FILE, migrate_pending, pending_path
    pending = pending_path()
    migrate_pending(pending, Path(state) / PENDING_FILE)
    if not pending.exists():
        return 'No pending change.'
    if controllers_factory is None:
        from emulated_controllers import EmulatedControllers
        controllers = EmulatedControllers(pending=pending)
    else:
        controllers = controllers_factory(pending)
    return 'Restored SteamVR virtual controller driver and setting.' if controllers.recover() else 'No pending change.'


def recover_stream_picture(picture_factory=None):
    """Put back SteamVR's Steam Link stream settings that a PC VR connection with Sharper picture through Steam
    Link left (stream_picture.py's note, outside the Manager's folder). With SteamVR open it waits for the next Connect."""
    from stream_picture import STEAMVR_OPEN, SharperPicture
    picture = (picture_factory or SharperPicture)()
    if picture.pending() is None:
        return 'No pending change.'
    try:
        done = picture.recover()
    except RuntimeError as error:
        if str(error) == STEAMVR_OPEN:
            return STEAMVR_OPEN
        raise
    left = (done or {}).get('changed_since') or []
    return 'Put back the SteamVR picture settings.' + (' Left as they are, because they changed since: ' + ', '.join(left) + '.' if left else '')


def pc_leftovers(state):
    """What the Manager changed in SteamVR that is still changed after Take back tried to put it back (the headset did not
    answer, SteamVR is open, a note that cannot be read); '' when nothing is."""
    found = []
    from emulated_controllers import PENDING_FILE, pending_path
    if pending_path().exists() or (Path(state) / PENDING_FILE).exists():
        found.append("the controller add-on and Steam Link's hand tracking setting")
    from stream_picture import SharperPicture
    if SharperPicture(settings='unused', running=lambda: []).pending() is not None:
        found.append('the sharper picture settings')
    if not found:
        return ''
    return ('SteamVR is still changed by the Manager (' + ' and '.join(found) + '). They go back at the next Connect, at a Take back '
            'with the headset connected and SteamVR closed, or with "Remove everything the Manager added to this PC".')


def note_pc_leftovers(report, state):
    """Take back is not a clean success while SteamVR still holds the Manager's changes: the window then says it needs checking."""
    try:
        text = pc_leftovers(state)
    except Exception:
        return
    if text:
        report['pc_leftovers'] = text
        report['errors'].append(text)
        report['success'] = False


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--run-folder');ap.add_argument('--stop-file');ap.add_argument('--result-file',required=True);ap.add_argument('--recover-session');ap.add_argument('--quiet',action='store_true',help='Put back what a dead session left without waking the headset or opening Home.');a=ap.parse_args()
    began=time.monotonic();report={'started':utc(),'success':False,'errors':[]}
    output=inside(a.result_file,STATE);output.parent.mkdir(parents=True,exist_ok=True)
    reservation=STATE/'headset-reserva.json';own_reservation='reset-'+uuid.uuid4().hex
    def reserve_if_free():
        record={'sessao':own_reservation,'projeto':'PDFM_MANAGER','inicio_utc':utc(),'o_que_vai_mudar':'Explicit human RESET: restore normal input and Home'}
        try:
            # Which process this is, so that a Take back cut short is not taken for one that still runs.
            from parent_process import current_creation_ticks
            record.update(pid=os.getpid(),created_ticks=current_creation_ticks())
        except OSError:pass
        try:
            with reservation.open('x',encoding='utf-8') as f:
                json.dump(record,f);f.flush();os.fsync(f.fileno())
        except FileExistsError:pass
    def save():output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    def finish_report():
        report.update(ended=utc(),elapsed_ms=round(1000*(time.monotonic()-began)))
        save()
        print(json.dumps(report,ensure_ascii=False))
        return 0 if report['success'] else 1
    try:
        if unreadable_reservation(STATE):
            reservation.unlink(missing_ok=True)
            report['unreadable_reservation_cleared'] = True
        interrupted = a.recover_session or interrupted_session(STATE)
        if interrupted:
            report['interrupted_session'] = interrupted
            try:
                report['owner_result'] = recover_interrupted(STATE, interrupted)
                report['success'] = True
            except Exception as error:
                report['errors'].append(str(error))
            result = report.get('owner_result')
            # A normal recovery returns the path of the owner's result; only the headset-restarted case returns a dict.
            if not (isinstance(result, dict) and result.get('headset_restarted')):
                # The SteamVR controller add-on is on this PC, not on the headset, and a PC VR session whose
                # owner outlived it leaves its note behind. It is put back here as well, whatever the headset side said.
                try:
                    report['pcvr_controllers'] = recover_pcvr_controllers(STATE)
                except Exception as error:
                    report['errors'].append('PC VR controllers recovery: ' + str(error))
                    report['success'] = False
                try:
                    report['stream_picture'] = recover_stream_picture()
                except Exception as error:
                    report['errors'].append('Sharper picture recovery: ' + str(error))
                    report['success'] = False
                note_pc_leftovers(report, STATE)
                return finish_report()
            report['success'] = False
            report['notice'] = 'The headset restarted after the last session stopped. Its leftovers are being cleared.'
        report['local']=signal_owned(state=STATE,runs=RUNS,run_folder=a.run_folder,stop_file=a.stop_file);report['signals_elapsed_ms']=round(1000*(time.monotonic()-began));save()
        taken_back=list(report['local']['sessions'])
        # No session mutex: this emergency channel must work while an owner is
        # occupied. It changes no app data and never kills a system process.
        reserve_if_free();s=Session('home')
        report['quiet']=bool(a.quiet)
        own_hands=None
        if not a.quiet and not taken_back:
            try:own_hands=s.shell('settings','get','system','xr_tracking_hand_enabled',timeout=5)
            except Exception:pass  # The takeover below reports a headset that does not answer.
        # Quiet: no takeover settings, no wake key, no Home; only what the dead session changed goes back.
        if not a.quiet:
            try:report['normal_control']=normal_control(s)
            except Exception as e:
                # A lease being released can temporarily replace these settings.
                # The final readback follows the explicit cleanup receipt below.
                report['initial_normal_control_error']=str(e)
        else:
            # The serial and boot the dead sessions are matched against (normal_control reads them otherwise): without
            # it every dead session would be skipped. A read only, nothing is woken.
            report['identity']=s.identity()
        save()
        local = report['local']
        mirror = local['mirror_cleanup']
        def pending_receipts():
            owners = [x for x in local['owners'] if not (Path(x)/'result.json').exists()]
            sessions = [x for x in local['sessions'] if not finished(x)]
            return owners, sessions, bool(mirror and not Path(mirror).exists())

        def wait_for_cleanup(seconds):
            deadline = time.monotonic() + seconds
            receipts = pending_receipts()
            while any(receipts) and time.monotonic() < deadline:
                time.sleep(.1)
                receipts = pending_receipts()
            return receipts

        # The normal mouse cleanup itself waits up to 30 seconds for its owner.
        if dead_reserved_session(STATE) is None:
            pending, sessions, mirror_pending = wait_for_cleanup(30 if local['deferred_owners'] else 10)
            emergency = set(pending).intersection(local['deferred_owners'])
            for owner in emergency:
                (Path(owner)/'stop.request').write_text('Human RESET', encoding='ascii')
            if emergency:
                wait_for_cleanup(30)
        pending, sessions, mirror_pending = pending_receipts()
        dead_sid = dead_reserved_session(STATE)
        if dead_sid is not None:
            dead_folder = str((STATE / dead_sid).resolve())
            dead_owner = str((STATE / dead_sid / 'owner').resolve())
            if dead_folder in sessions or dead_owner in pending or not (STATE / dead_sid).is_dir():
                try:
                    current_res = json.loads(reservation.read_text(encoding='utf-8-sig')) if reservation.is_file() else {}
                    if current_res.get('sessao') == dead_sid:
                        reservation.unlink()
                        report['dead_reservation_cleared'] = dead_sid
                        local['sessions'] = [x for x in local['sessions'] if x != dead_folder]
                        local['owners'] = [x for x in local['owners'] if x != dead_owner]
                except (OSError, ValueError) as e:
                    report['errors'].append('Dead reservation cleanup: ' + str(e))
        reserve_if_free()
        if not a.quiet:report['normal_control'] = normal_control(s,final=True)
        # A session that ended without confirming its cleanup (headset restart, lost ADB) leaves files and its
        # saved tracking value behind; put the saved value back after the takeover settings.
        report['unconfirmed'] = recover_unconfirmed(s, STATE, active=bool(local['sessions']), active_sessions=local['sessions'], warnings=report['errors'])
        saved = report['unconfirmed']['saved_tracking']
        # What is still not back is listed in each session's marker, so the next try sees it.
        unrestored = set()
        if a.quiet:
            # No takeover settings were written: only what the dead session itself changed goes back.
            folders=[STATE/item['session'] for item in report['unconfirmed']['sessions']]
            try:report['quiet_restored']=quiet_restore(s,folders)
            except Exception as e:report['errors'].append('Quiet restore: '+str(e));unrestored.add('all')
            bad=[key for key,value in (report.get('quiet_restored') or {}).items() if value.startswith(('not confirmed','failed'))]
            if bad:report['errors'].append('A setting was not confirmed after it was put back.')
            unrestored.update(bad)
        elif saved is not None:
            s.shell('settings','put','system','vr_tracking_enabled',saved,timeout=5)
            report['tracking_restored_to_saved'] = s.shell('settings','get','system','vr_tracking_enabled',timeout=5)
            if report['tracking_restored_to_saved'] != saved:report['errors'].append('The saved tracking value was not confirmed.');unrestored.add('tracking')
        # Hand tracking goes back to what it was before the session when that is known
        # (a session that ended without its cleanup first, then the one taken back now); otherwise it stays on.
        # With no session taken back or left over, nothing of the Manager had switched it: the value found goes back.
        hands = None if a.quiet else report['unconfirmed'].get('saved_hands') or taken_back_hands(taken_back)
        if hands is None and own_hands in ('0','1') and not report['unconfirmed']['sessions']:hands = own_hands
        if hands is not None:
            if hands != '1':s.shell('settings','put','system','xr_tracking_hand_enabled',hands,timeout=5)
            report['hands_restored_to_saved'] = s.shell('settings','get','system','xr_tracking_hand_enabled',timeout=5)
            if report['hands_restored_to_saved'] != hands:report['errors'].append('The saved hand-tracking value was not confirmed.');unrestored.add('hands')
        if not a.quiet:
            # The infrared light a dead session switched on (the quiet way does it inside quiet_restore).
            try:
                light=settle_light(s,[STATE/item['session'] for item in report['unconfirmed']['sessions']])
                if light is not None:report['light_restored']=light
                if light is not None and light.startswith('not confirmed'):report['errors'].append('The infrared light was not confirmed.');unrestored.add('light')
            except Exception as e:report['errors'].append('Infrared light: '+str(e));unrestored.add('light')
        mark_recovered(STATE,report['unconfirmed'],unrestored)
        report['errors'].extend(e for item in report['unconfirmed']['sessions'] for e in item['errors'])
        if not local['sessions']:
            try:report['orphan_controllers']=stop_orphan_controllers(s)
            except Exception as e:report['errors'].append(str(e))
            try:report['leftover_files']=remove_leftover_files(s)
            except Exception as e:report['errors'].append('Leftover files: '+str(e))
            try:report['home_mode_file_removed']=remove_home_mode_file(s,own_reservation)
            except Exception as e:report['errors'].append('Home mode file: '+str(e))
        pending, sessions, mirror_pending = pending_receipts()
        report.update(owners_pending=pending, sessions_pending=sessions, mirror_pending=mirror_pending)
        if mirror and not report['mirror_pending']:
            report['mirror_cleanup']=json.loads(Path(mirror).read_text(encoding='utf-8-sig'))
            if not report['mirror_cleanup'].get('success'):report['errors'].append('Mirror cleanup was not confirmed.')
        # The final assertion follows normal cleanup, preventing a late lease
        # release from undoing the takeover settings.
        if not pending and not sessions and not report['mirror_pending']:
            from box_discovery import recover
            report['box_discovery'] = recover(s)
            if reservation.is_file() and json.loads(reservation.read_text(encoding='utf-8-sig')).get('sessao') == own_reservation:
                from session_resources import recover_orphan_wifi, recover_previous_boot_wifi, clear_wifi_hold_pending
                from wifi_latency import verify_helper
                report['previous_boot_wifi_removed'] = recover_previous_boot_wifi(s.shell, verify_helper)
                report['orphan_wifi_removed'] = recover_orphan_wifi(s.shell, verify_helper)
                from session_resources import wifi_hold_owner_alive
                if wifi_hold_owner_alive(STATE / 'wifi-hold-pending.json'):
                    # The Manager that is still open holds Wi-Fi low latency on purpose; not a leftover.
                    report['wifi_hold_active'] = True
                else:
                    try:
                        report['wifi_hold_pending_cleared'] = clear_wifi_hold_pending(s.shell, STATE / 'wifi-hold-pending.json', verify_helper)
                    except Exception as e:
                        report['errors'].append('Wi-Fi hold recovery: ' + str(e))
                try:
                    report['pcvr_controllers'] = recover_pcvr_controllers(STATE)
                except Exception as e:
                    report['errors'].append('PC VR controllers recovery: ' + str(e))
                try:
                    report['stream_picture'] = recover_stream_picture()
                except Exception as e:
                    report['errors'].append('Sharper picture recovery: ' + str(e))
        report['success']=not pending and not sessions and not report['mirror_pending'] and not report['errors']
        missing = pending + sessions + ([mirror] if mirror_pending else [])
        if missing:
            report['errors'].append('Missing cleanup receipts for ' + ', '.join(missing))
    except Exception as e:report['errors'].append(str(e))
    note_pc_leftovers(report, STATE)
    try:
        if reservation.exists() and json.loads(reservation.read_text(encoding='utf-8-sig')).get('sessao')==own_reservation:reservation.unlink()
    except (OSError,ValueError) as e:report['errors'].append('Reset reservation cleanup: '+str(e));report['success']=False
    return finish_report()

if __name__=='__main__':raise SystemExit(main())
