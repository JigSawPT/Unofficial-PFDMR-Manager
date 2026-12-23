"""Keeps the headset awake and its settings in order while a PC VR game is shown on a monitor.

It draws nothing and does not touch the game or SteamVR. It does nothing to the headset without --execute.
The PC VR Direct window starts it and tells it when to stop.
"""
from __future__ import annotations
import argparse
import ctypes as c
from ctypes import wintypes as w
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
FINITE=ROOT/'.tools/headset-control.py'
MONITOR=ROOT/'.tools/battery-readback.py'
BROKER=ROOT/'.tools/pcvr-session-launcher-candidate/candidate-oem/ConsoleBroker.exe'
FIXED={FINITE:'F0839274E69F9CC567F39E1020567C756212EA156D2211821CA20F22924CF520',
       MONITOR:'8E393C5D6F704C8047D18B9D689CFF6F0C9D8A1623C9910EAB2E656F21AB330C',
       BROKER:'D23DA8697C3AB8E8CE2376A9379D36B3A8EE0D329EF4E939B53B37ED3554F8EB'}

def utc():return dt.datetime.now(dt.timezone.utc).isoformat()
def save(path,value):path.write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding='utf-8')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest().upper()
def module(path):
    spec=importlib.util.spec_from_file_location(path.stem.replace('-','_'),path)
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj

class StopRequested(Exception):pass

class Policy:
    """Pure monotonic supervisor policy, shared by fixtures and the real supervisor."""
    def __init__(self,now):
        self.started=now;self.phase='starting';self.beat=None;self.progress=None
        self.stopping=None;self.reason=None;self.fault=False
    def stop(self,now,reason,fault=False):
        if self.phase!='stopping':
            self.phase='stopping';self.stopping=now;self.reason=reason;self.fault=fault
    def step(self,now,*,gui_alive,heartbeat=False,progress=False,ready=False,stop=False):
        if stop:self.stop(now,'stop_event')
        if self.phase=='stopping':return
        if not gui_alive:self.stop(now,'gui_identity_lost',True);return
        if now-(self.started if self.beat is None else self.beat)>=5:
            self.stop(now,'gui_heartbeat_expired',True);return
        if heartbeat:self.beat=now
        if self.phase=='starting':
            if now-self.started>=45:self.stop(now,'startup_deadline',True);return
            if ready:self.phase='running';self.progress=now
        else:
            if now-self.progress>=5:self.stop(now,'worker_progress_expired',True);return
            if progress:self.progress=now
    def authorized(self,now):return self.phase!='stopping' and self.beat is not None and now-self.beat<5
    def cleanup_expired(self,now):return self.phase=='stopping' and now-self.stopping>=30

class Win:
    def __init__(self):
        self.k=c.WinDLL('kernel32',use_last_error=True);k=self.k
        for name,args,result in [
            ('OpenEventW',[w.DWORD,w.BOOL,w.LPCWSTR],w.HANDLE),
            ('SetEvent',[w.HANDLE],w.BOOL),('WaitForSingleObject',[w.HANDLE,w.DWORD],w.DWORD),
            ('CloseHandle',[w.HANDLE],w.BOOL),('OpenProcess',[w.DWORD,w.BOOL,w.DWORD],w.HANDLE),
            ('GetProcessTimes',[w.HANDLE,*([c.POINTER(w.FILETIME)]*4)],w.BOOL),
            ('QueryFullProcessImageNameW',[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)],w.BOOL),
            ('CreateFileW',[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE],w.HANDLE)]:
            fn=getattr(k,name);fn.argtypes=args;fn.restype=result
        self.handles=[]
    def close(self):
        for h in reversed(self.handles):self.k.CloseHandle(h)
        self.handles=[]
    def event(self,name,write=False):
        h=self.k.OpenEventW(0x100000|(2 if write else 0),False,name)
        if not h:raise RuntimeError('Required existing generation event missing: '+name)
        self.handles.append(h);return h
    def signaled(self,h):
        status=self.k.WaitForSingleObject(h,0)
        if status not in (0,258):raise RuntimeError('Event/process wait failed: '+str(status))
        return status==0
    def signal(self,h):
        if not self.k.SetEvent(h):raise c.WinError(c.get_last_error())
    def created(self,h):
        ft=[w.FILETIME() for _ in range(4)]
        if not self.k.GetProcessTimes(h,*[c.byref(x) for x in ft]):raise c.WinError(c.get_last_error())
        return (ft[0].dwHighDateTime<<32)|ft[0].dwLowDateTime
    def image(self,h):
        buf=c.create_unicode_buffer(32768);n=w.DWORD(len(buf))
        if not self.k.QueryFullProcessImageNameW(h,0,buf,c.byref(n)):raise c.WinError(c.get_last_error())
        return Path(buf.value).resolve()
    def file_pin(self,path,wanted):
        h=self.k.CreateFileW(str(path),0x80000000,1,None,3,0x80,None)
        if not h or h==w.HANDLE(-1).value:raise c.WinError(c.get_last_error())
        self.handles.append(h)
        if sha(path)!=wanted.upper():raise RuntimeError('Pinned file hash changed: '+str(path))
    def pin(self,pid,created,image,image_sha=None):
        h=self.k.OpenProcess(0x101000,False,pid)
        if not h:raise RuntimeError('Pinned owner process unavailable.')
        self.handles.append(h)
        if self.signaled(h) or self.created(h)!=created or self.image(h)!=image.resolve():
            raise RuntimeError('PID/FILETIME/image identity mismatch.')
        if image_sha:self.file_pin(image,image_sha)
        return h

class Permit:
    """Private parent pipe: no other consumer of the GUI AutoReset heartbeat."""
    def __init__(self,stream,clock=time):
        self.clock=clock;self.last=None;self.eof=False;self.error=None;self.stream=stream
    def read(self):
        try:
            while True:
                line=self.stream.readline(32)
                if not line:self.eof=True;return
                if line not in ('PERMIT\n','PERMIT\r\n'):raise RuntimeError('Malformed parent permit.')
                self.last=self.clock.monotonic()
        except BaseException as exc:self.error=repr(exc)
    def valid(self,now):return not self.eof and not self.error and self.last is not None and now-self.last<5

class Ring(list):
    def append(self,value):
        if len(self)>=128:del self[0]
        super().append(value)

def cleanup_evidence(report):
    """Pure strict recovery proof, independent of earlier operational errors."""
    if type(report) is not dict or type(report.get('cleanup_schema')) is not int or report['cleanup_schema']!=1:return False
    if report.get('forced_worker') is not False or type(report.get('errors')) is not list:return False
    if 'mutex_abandoned' in report and report['mutex_abandoned'] is not False:return False
    if not all(type(item) is str for item in report['errors']):return False
    clean=report.get('cleanup');cut=report.get('cleanup_started_error_count')
    if type(clean) is not dict or type(clean.get('broker_start_attempted')) is not bool or type(clean.get('broker_started')) is not bool:return False
    if type(report.get('ready')) is not bool or type(report.get('panels_off_requested')) is not bool:return False
    if type(report.get('cleanup_errors')) is not list:return False
    if report.get('no_device_mutation') is True:
        return (not report['errors'] and report.get('ready') is False and
                (cut is None or type(cut) is int and cut==0) and
                not report['cleanup_errors'] and set(clean)=={'broker_start_attempted','broker_started'} and
                clean['broker_start_attempted'] is False and clean['broker_started'] is False and
                'broker' not in clean and 'lease_release' not in clean)
    if report.get('no_device_mutation') is not False or type(cut) is not int or cut<0 or cut!=len(report['errors']):return False
    if report['cleanup_errors']!=report['errors'][cut:]:return False
    if report['ready'] and report['panels_off_requested'] and not clean['broker_started']:return False
    required=('physical_power_restored_before_lease_release','tracking_restored','stay_restored','sensor_restored',
              'identity_verified_before_restore','identity_verified_after_lease_release')
    if not all(clean.get(key) is True for key in required):return False
    lease=clean.get('lease_release')
    if (type(lease) is not dict or 'release_error' not in lease or lease['release_error'] is not None or
        lease.get('forced_local_client_exit') is not False or lease.get('restored_line_observed') is not True or
        lease.get('restored_baseline_line_observed') is not True or
        type(lease.get('local_client_exit_code')) is not int or lease['local_client_exit_code']!=0):return False
    if clean['broker_started'] is False:
        return clean['broker_start_attempted'] is False and 'broker' not in clean and 'broker_returncode' not in clean
    broker=clean.get('broker')
    return (clean['broker_start_attempted'] is True and type(broker) is dict and
            type(clean.get('broker_returncode')) is int and clean['broker_returncode']==0 and
            type(broker.get('child_exit_code')) is int and broker['child_exit_code']==0 and
            broker.get('own_child_forced') is False and broker.get('ctrl_break_sent') is True and
            'error' in broker and broker['error'] is None)

def worker_cleanup_evidence(result,returncode,session,endpoint):
    """Validate this generation's final worker record and actual process exit."""
    return (type(result) is dict and type(returncode) is int and returncode in (0,2) and
            type(result.get('exit_code')) is int and result['exit_code']==returncode and
            result.get('session')==session and result.get('endpoint')==endpoint and
            type(result.get('finished_utc')) is str and bool(result['finished_utc']) and
            result.get('cleanup_confirmed') is True and cleanup_evidence(result) and
            (returncode==0)==(not result['errors']))

def restore(device,lease,baseline,report,physical,clock=time):
    """Same order and independent settings/sensor recovery as the reviewed lease."""
    try:
        device.assert_identity();report['cleanup']['identity_verified_before_restore']=True
        until=min(device.cleanup_deadline,clock.monotonic()+4)
        while physical('surfaceflinger-after-control.txt')!='On':
            if clock.monotonic()>=until:raise RuntimeError('Physical On not verified before lease release.')
            clock.sleep(.2)
        report['cleanup']['physical_power_restored_before_lease_release']=True
    except BaseException as exc:report['errors'].append('physical restoration: '+repr(exc))
    if lease is not None:
        try:
            value=lease.release()
            value['local_client_exit_code']=lease.process.poll() if lease.process is not None else None
            expected='PFDM_AWAKE_RESTORED sensor='+baseline['sensor']+' tracking='+baseline['tracking']
            value['restored_baseline_line_observed']=any(type(row) is dict and row.get('channel')=='stdout' and row.get('line')==expected for row in lease.records)
            report['cleanup']['lease_release']=value
            if (value.get('release_error') is not None or value.get('forced_local_client_exit') is not False or
                value.get('restored_line_observed') is not True or value.get('restored_baseline_line_observed') is not True or
                type(value.get('local_client_exit_code')) is not int or value['local_client_exit_code']!=0):
                raise RuntimeError('Lease did not confirm a clean restored exit.')
        except BaseException as exc:report['errors'].append('lease release: '+repr(exc))
    try:device.assert_identity();report['cleanup']['identity_verified_after_lease_release']=True
    except BaseException as exc:report['errors'].append('restoration identity: '+repr(exc));return
    for key,namespace,name in [('tracking','system','vr_tracking_enabled'),('stay','global','stay_on_while_plugged_in')]:
        try:
            ok=device.restore_setting(namespace,name,baseline[key]);report['cleanup'][key+'_restored']=ok
            if not ok:raise RuntimeError('Mismatch')
        except BaseException as exc:report['errors'].append(key+' restoration: '+repr(exc))
    try:
        if device.read_sensor()!=baseline['sensor']:device.shell('service','call','yvr_runtime','13','i32',baseline['sensor'])
        ok=device.read_sensor()==baseline['sensor'];report['cleanup']['sensor_restored']=ok
        if not ok:raise RuntimeError('Mismatch')
    except BaseException as exc:report['errors'].append('sensor restoration: '+repr(exc))
    try:report['cleanup']['physical_power_after_policy_release']=physical('surfaceflinger-final.txt')
    except BaseException as exc:report['errors'].append('final SF: '+repr(exc))

def worker(args,win,events,gui):
    finite=module(FINITE);monitor=module(MONITOR);helper=finite.load_helper()
    parent=win.pin(args.parent_pid,args.parent_filetime,Path(args.parent_image))
    permit=Permit(sys.stdin);threading.Thread(target=permit.read,daemon=True).start()
    folder=args.output;report={'started_utc':utc(),'session':args.session,'endpoint':args.endpoint,'cleanup_schema':1,
        'baseline':{},'cleanup':{'broker_start_attempted':False,'broker_started':False},'errors':[],
        'samples':Ring(),'ready':False,'forced_worker':False,'tracking_requested':args.tracking,'panels_off_requested':args.panels_off};save(folder/'worker.json',report)
    tracking_flag='0' if args.tracking=='3' else '1';tracking_mode=args.tracking+'dof'
    started=time.monotonic();last_stage=started;last_critical=None;phase='starting';lease=None;broker=None;mutated=False;cleanup_error_start=None
    def pulse():
        nonlocal last_stage
        last_stage=time.monotonic();win.signal(events['progress'])
    def authorized():
        now=time.monotonic()
        if win.signaled(events['stop']):raise StopRequested('Normal generation Stop.')
        if win.signaled(gui) or win.signaled(parent) or not permit.valid(now):raise RuntimeError('GUI/parent/permit lost.')
        if phase=='starting' and now-started>=45:raise TimeoutError('Starting45s exceeded.')
        if phase=='running' and (last_critical is None or now-last_critical>15):raise TimeoutError('Critical telemetry freshness exceeded15s.')
    class Device(helper.Device):
        cleanup=False;cleanup_deadline=None
        def adb(self,*values,timeout=12):
            if not self.cleanup:authorized()
            remaining=(self.cleanup_deadline-time.monotonic()) if self.cleanup else ((started+45-time.monotonic()) if phase=='starting' else 2)
            if remaining<=0:raise TimeoutError('OEM phase budget exhausted.')
            result=super().adb(*values,timeout=min(timeout,2,remaining))
            if not self.cleanup:pulse();authorized()
            return result
    class Lease(helper.AwakeLease):
        def __init__(self,*a):
            super().__init__(*a);self.records=Ring();self.lines=queue.Queue(maxsize=8)
        def _read(self,stream,channel):
            try:
                for line in stream:
                    self.records.append({'time_utc':utc(),'channel':channel,'line':line.rstrip()})
                    if channel=='stdout':
                        try:self.lines.put_nowait(line.rstrip())
                        except queue.Full:self.error='Unexpected lease stdout overflow';return
            finally:stream.close()
        def start(self):
            # Same reviewed lease shell and lifecycle; its supported0/1 argument selects3/6DoF.
            helper.enforce_binder_review()
            self.device.assert_identity()
            self.device.adb('push',str(helper.LEASE),helper.REMOTE_LEASE,timeout=12)
            authorized()
            self.process=subprocess.Popen([str(helper.ADB),'-s',self.device.endpoint,'shell','-T','sh',
                helper.REMOTE_LEASE,tracking_flag,self.device.expected_firmware,helper.EXPECTED_SERIAL,self.device.expected_boot],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',bufsize=1,creationflags=subprocess.CREATE_NO_WINDOW)
            threading.Thread(target=self._read,args=(self.process.stdout,'stdout'),daemon=True).start()
            threading.Thread(target=self._read,args=(self.process.stderr,'stderr'),daemon=True).start()
            self.ready=self.lines.get(timeout=min(10,max(.001,started+45-time.monotonic())))
            if not re.fullmatch(r'PFDM_AWAKE_READY previous=[01] current=0 tracking_previous=(?:0|1|null) tracking_current='+tracking_flag,self.ready):
                raise RuntimeError('Lease did not confirm the requested sensor/tracking state: '+repr(self.ready))
            authorized();self.process.stdin.write('KEEPALIVE\n');self.process.stdin.flush();pulse()
            self.keepalive=threading.Thread(target=self._keepalive,daemon=True);self.keepalive.start()
        def _keepalive(self):
            next_renew=time.monotonic()+3
            while not self.stop.wait(.2):
                if win.signaled(events['stop']):return
                try:
                    authorized()
                    if time.monotonic()-last_stage>5:raise RuntimeError('No actual worker stage within5s.')
                    if time.monotonic()>=next_renew:
                        if self.process.poll() is not None:raise RuntimeError('Lease process ended.')
                        self.process.stdin.write('KEEPALIVE\n');self.process.stdin.flush();next_renew=time.monotonic()+3
                except BaseException as exc:self.error=repr(exc);return
    device=Device(args.endpoint,helper.EXPECTED_FIRMWARE)
    def physical(name):
        raw=device.shell('dumpsys','SurfaceFlinger','--displays');(folder/name).write_text(raw,encoding='utf-8')
        return finite.physical_power(raw)
    def critical():
        nonlocal last_critical
        began=time.monotonic();device.assert_identity()
        battery=device.battery();save(folder/'critical-latest.json',{'battery':battery,'started_utc':utc()});finite.battery_guard(battery)
        raw=device.shell('service','call','batteryproperties','1','i32','4')
        (folder/'capacity-latest.txt').write_text(raw,encoding='utf-8')
        capacity=monitor.parse_battery_property(raw,4)['value'];battery['hal_capacity_percent']=capacity
        if min(battery['level'],capacity)<40:raise RuntimeError('Battery service/HAL minimum below40%.')
        native=device.shell('dumpsys','vrruntimeservice_native','-d')
        (folder/'native-latest.txt').write_text(native,encoding='utf-8')
        mode=re.search(r'\bTrackingMode:\s*([^\n.]+)',native)
        usb_raw=device.shell('dumpsys','usb');(folder/'usb-latest.txt').write_text(usb_raw,encoding='utf-8');usb=monitor.parse_usb(usb_raw)
        if not usb['actual_role_known'] or usb.get('connected')!='true' or usb.get('power_role')!='sink':
            raise RuntimeError('Received USB power role is absent/unknown/not sink.')
        tracking_ready=True
        if lease is not None and lease.ready is not None:
            if device.read_sensor()!='0' or device.setting('system','vr_tracking_enabled')!=tracking_flag:raise RuntimeError('Active sensor/tracking lease changed.')
            if not mode or mode[1].strip() not in ('3dof','6dof'):raise RuntimeError('Effective tracking changed/unknown: expected '+tracking_mode)
            tracking_ready=mode[1].strip()==tracking_mode
            # A setting ACK is earlier than the native mode transition. Only
            # startup may wait, inside its existing45s/permit/source guards.
            if not tracking_ready and phase!='starting':raise RuntimeError('Effective tracking changed/unknown: expected '+tracking_mode)
        if time.monotonic()-began>15:raise TimeoutError('Critical getter cycle exceeded15s.')
        last_critical=time.monotonic();battery.update(utc=utc(),tracking_mode=mode[1].strip() if mode else None,tracking_ready=tracking_ready,usb_role=usb.get('power_role'))
        report['samples'].append(battery);save(folder/'critical-latest.json',battery);return battery
    try:
        until=time.monotonic()+5
        while not permit.valid(time.monotonic()):
            if win.signaled(events['stop']):raise StopRequested('Normal generation Stop before initial permit.')
            if time.monotonic()>=until:raise RuntimeError('No initial parent permit.')
            time.sleep(.05)
        with helper.CaptureMutex() as mutex:
            report['mutex_abandoned']=mutex.abandoned
            try:
                if mutex.abandoned:raise RuntimeError('Abandoned capture mutex: recover the prior saved baseline before a new OEM session.')
                authorized();baseline=report['baseline'];device.assert_identity()
                baseline.update(sensor=device.read_sensor(),tracking=device.setting('system','vr_tracking_enabled'),stay=device.setting('global','stay_on_while_plugged_in'))
                if baseline['tracking'] not in ('0','1','null'):raise RuntimeError('Unknown baseline tracking.')
                baseline['physical_power']=physical('surfaceflinger-before.txt');baseline['battery']=critical()
                if baseline['physical_power']!='On':raise RuntimeError('Baseline physicalOn required.')
                save(folder/'baseline.json',baseline);authorized()
                lease=Lease(device,folder/'lease.json');mutated=True;lease.start();lease.assert_alive();authorized()
                control=folder/'control';control.mkdir();self_h=win.k.OpenProcess(0x101000,False,os.getpid())
                if not self_h:raise RuntimeError('Cannot pin own broker owner.')
                try:own_created=win.created(self_h);own_image=win.image(self_h)
                finally:win.k.CloseHandle(self_h)
                command=[str(BROKER),'--execute','--session',args.session,'--stop-event',args.prefix+'.stop',
                    '--owner-pid',str(os.getpid()),'--owner-filetime',str(own_created),'--owner-image',str(own_image),
                    '--child',str(finite.SCRCPY),'--child-sha256',finite.HASHES[finite.SCRCPY],
                    '--adb-image',str(finite.ADB),'--adb-sha256',finite.HASHES[finite.ADB],'--output',str(control),'--',
                    '--serial='+args.endpoint,*finite.OPTIONS]
                si=subprocess.STARTUPINFO();si.dwFlags|=subprocess.STARTF_USESHOWWINDOW;si.wShowWindow=0
                env=os.environ.copy();env['ADB']=str(finite.ADB);env['SCRCPY_SERVER_PATH']=str(finite.SERVER)
                with (folder/'broker.stdout.log').open('wb') as stdout,(folder/'broker.stderr.log').open('wb') as stderr:
                    authorized()
                    if args.panels_off:
                        report['cleanup']['broker_start_attempted']=True
                        broker=subprocess.Popen(command,stdout=stdout,stderr=stderr,env=env,cwd=str(finite.SCRCPY.parent),creationflags=subprocess.CREATE_NEW_CONSOLE,startupinfo=si)
                        report['cleanup']['broker_started']=True
                    next_sample=0;power_ready=False;wanted_power='Off' if args.panels_off else 'On'
                    while True:
                        if win.signaled(events['stop']):report['stop_requested']=True;break
                        authorized();lease.assert_alive()
                        if broker is not None and broker.poll() is not None:raise RuntimeError('Control broker exited unexpectedly: '+str(broker.returncode))
                        if time.monotonic()>=next_sample:
                            sample=critical();power=physical('surfaceflinger-current.txt');sample['physical_power']=power
                            if power==wanted_power and sample['tracking_ready']:
                                if not power_ready:
                                    power_ready=True;phase='running';report['ready']=True;report['ready_utc']=utc();pulse();save(folder/'worker.json',report);win.signal(events['ready'])
                            elif power_ready:raise RuntimeError('Physical panel changed from requested '+wanted_power+' during session.')
                            next_sample=time.monotonic()+2
                        pulse();time.sleep(.1)
            except StopRequested:report['stop_requested']=True
            except BaseException as exc:
                report['errors'].append(repr(exc));win.signal(events['stop'])
            finally:
                cleanup_error_start=len(report['errors'])
                phase='stopping';device.cleanup=True;device.cleanup_deadline=time.monotonic()+30
                win.signal(events['stop'])
                if broker is not None:
                    try:
                        broker.wait(timeout=min(4.5,max(.001,device.cleanup_deadline-time.monotonic())))
                        control_report=json.loads((folder/'control/broker-result.json').read_text())
                        report['cleanup']['broker']=control_report
                        report['cleanup']['broker_returncode']=broker.returncode
                        if type(broker.returncode) is not int or broker.returncode!=0 or control_report.get('own_child_forced') is not False or control_report.get('ctrl_break_sent') is not True or type(control_report.get('child_exit_code')) is not int or control_report['child_exit_code']!=0 or 'error' not in control_report or control_report['error'] is not None:
                            raise RuntimeError('Control did not confirm requested graceful exit.')
                    except BaseException as exc:report['errors'].append('broker cleanup unknown: '+repr(exc))
                if mutated:restore(device,lease,report['baseline'],report,physical)
    except StopRequested:report['stop_requested']=True
    except BaseException as exc:report['errors'].append('worker/mutex: '+repr(exc));win.signal(events['stop'])
    report.update(finished_utc=utc(),exit_code=2 if report['errors'] else 0)
    report['no_device_mutation']=not mutated
    report['cleanup_started_error_count']=cleanup_error_start
    report['cleanup_errors']=report['errors'][cleanup_error_start:] if cleanup_error_start is not None else list(report['errors'])
    report['cleanup_confirmed']=cleanup_evidence(report)
    if not report['cleanup_confirmed'] and not report['errors']:
        report['errors'].append('Worker cleanup evidence is missing or incoherent.');report['exit_code']=2
        report['cleanup_errors']=report['errors'][cleanup_error_start:] if cleanup_error_start is not None else list(report['errors'])
    save(folder/'worker.json',report);return report['exit_code']

def supervisor(args,win,events,gui):
    policy=Policy(time.monotonic());child=None;last_permit=0;stdout=None;stderr=None
    report={'started_utc':utc(),'errors':[],'forced_worker':False,'cleanup_confirmed':False,'tracking_requested':args.tracking,'panels_off_requested':args.panels_off}
    try:
        while True:
            now=time.monotonic();policy.step(now,gui_alive=not win.signaled(gui),heartbeat=win.signaled(events['heartbeat']),
                progress=win.signaled(events['progress']),ready=win.signaled(events['ready']),stop=win.signaled(events['stop']))
            if policy.phase=='stopping':
                win.signal(events['stop'])
                if child is not None and child.stdin is not None and not child.stdin.closed:
                    try:child.stdin.close()
                    except BrokenPipeError:pass
            if child is None and policy.authorized(now):
                folder=args.output/'worker';folder.mkdir();stdout=(args.output/'worker.stdout.log').open('wb');stderr=(args.output/'worker.stderr.log').open('wb')
                h=win.k.OpenProcess(0x101000,False,os.getpid())
                if not h:raise RuntimeError('Own supervisor identity unavailable.')
                try:created=win.created(h);image=win.image(h)
                finally:win.k.CloseHandle(h)
                argv=[sys.executable,str(Path(__file__).resolve()),'--execute','--worker','--session',args.session,
                    '--gui-pid',str(args.gui_pid),'--gui-filetime',str(args.gui_filetime),'--gui-image',str(args.gui_image),
                    '--gui-sha256',args.gui_sha256,'--endpoint',args.endpoint,'--output',str(folder),
                    '--tracking',args.tracking,'--panels-off','1' if args.panels_off else '0',
                    '--parent-pid',str(os.getpid()),'--parent-filetime',str(created),'--parent-image',str(image)]
                if win.signaled(events['stop']):policy.stop(time.monotonic(),'stop_event');continue
                child=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW)
            if child is not None:
                if child.poll() is not None:
                    if policy.phase!='stopping':
                        if win.signaled(events['stop']):policy.stop(time.monotonic(),'stop_event')
                        else:report['errors'].append('Worker exited without a generation Stop.')
                    result=json.loads((args.output/'worker/worker.json').read_text());report['worker']=result;report['worker_returncode']=child.returncode
                    if child.returncode!=0:report['errors'].append('Worker operation failed with exit '+repr(child.returncode)+'.')
                    if not worker_cleanup_evidence(result,child.returncode,args.session,args.endpoint):report['errors'].append('Worker did not confirm clean recovery.')
                    break
                if policy.authorized(now) and now-last_permit>=1:
                    os.write(child.stdin.fileno(),b'PERMIT\n');last_permit=now
                if policy.cleanup_expired(now):
                    report['forced_worker']=True;child.terminate();child.wait(timeout=1);report['errors'].append('Worker exceeded cleanup30s; recovery unknown.');break
            elif policy.phase=='stopping':break
            time.sleep(.1)
        if policy.fault:report['errors'].append(policy.reason)
    except BaseException as exc:
        report['errors'].append(repr(exc));policy.stop(time.monotonic(),'supervisor_error',True);win.signal(events['stop'])
        if child is not None and child.poll() is None:
            try:
                if not child.stdin.closed:
                    try:child.stdin.close()
                    except BrokenPipeError:pass
                child.wait(timeout=max(.001,30-(time.monotonic()-policy.stopping)))
            except BaseException:report['forced_worker']=True;child.terminate();child.wait(timeout=1)
    finally:
        for f in [stdout,stderr]:
            if f:f.close()
    report.update(finished_utc=utc(),reason=policy.reason,exit_code=2 if report['errors'] else 0)
    report['no_worker_started']=child is None
    report['cleanup_confirmed']=(report['forced_worker'] is False and
        (not report['errors'] if child is None else worker_cleanup_evidence(report.get('worker'),report.get('worker_returncode'),args.session,args.endpoint)))
    save(args.output/'supervisor.json',report);return report['exit_code']

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--execute',action='store_true');p.add_argument('--worker',action='store_true')
    p.add_argument('--tracking',choices=['3','6'],default='3');p.add_argument('--panels-off',choices=['0','1'],default='1')
    for name in ['session','gui-image','gui-sha256','endpoint','output','parent-image']:p.add_argument('--'+name)
    for name in ['gui-pid','gui-filetime','parent-pid','parent-filetime']:p.add_argument('--'+name,type=int)
    args=p.parse_args()
    args.panels_off=args.panels_off=='1'
    if not args.execute:
        print(json.dumps({'mode':'offline','implemented_candidate':True,'integrated':False,'live_tested':False,'startup_seconds':45,'gui_heartbeat_max_age_seconds':5,'worker_progress_max_age_seconds':5,'cleanup_seconds':30,'running':'Only while fresh GUI authorization and real worker progress/guards remain valid; no arbitrary total deadline.'},indent=2));return 0
    if not args.session or not re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',args.session):p.error('Fresh canonical D36 GUID required (same token as PC backend).')
    if not args.endpoint or not re.fullmatch('[A-Za-z0-9_.:-]+',args.endpoint):p.error('Explicit pinned endpoint required.')
    if not all([args.gui_pid,args.gui_filetime,args.gui_image,args.gui_sha256,args.output]):p.error('Exact GUI identity/output required.')
    args.gui_image=Path(args.gui_image);args.output=Path(args.output)
    if not args.gui_image.is_absolute() or not args.output.is_absolute() or not re.fullmatch('[0-9A-Fa-f]{64}',args.gui_sha256):p.error('Absolute paths and GUI SHA256 required.')
    if args.worker and not all([args.parent_pid,args.parent_filetime,args.parent_image]):p.error('Worker requires exact supervisor parent.')
    if not args.worker:args.output.mkdir(exist_ok=False)
    args.prefix='Local\\PFDM.PCVR.'+args.session;win=Win()
    try:
        own_source=Path(__file__).resolve();win.file_pin(own_source,sha(own_source))
        for path,wanted in FIXED.items():win.file_pin(path,wanted)
        finite=module(FINITE)
        for path,wanted in finite.HASHES.items():win.file_pin(path,wanted)
        gui=win.pin(args.gui_pid,args.gui_filetime,args.gui_image,args.gui_sha256)
        events={key:win.event(args.prefix+suffix,write=key in ('stop','progress','ready')) for key,suffix in
            [('stop','.stop'),('heartbeat','.oem.heartbeat'),('progress','.oem.progress'),('ready','.oem.ready')]}
        return worker(args,win,events,gui) if args.worker else supervisor(args,win,events,gui)
    finally:win.close()

if __name__=='__main__':sys.exit(main())
