"""Finite control-only scrcpy/3DoF lease. Offline by default.

No video/audio encoding requested, no PC window or input devices. Baseline physical panels must already be On:
scrcpy cleanup may restore normal power, not a captured prior Off state.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
HELPER=HERE/'headset-runtime.py'
SCRCPY=ROOT/'.tools/scrcpy-win64-v5.0.1/scrcpy.exe'
SERVER=SCRCPY.parent/'scrcpy-server'
ADB=ROOT/'.tools/android/platform-tools/adb.exe'
LEASE=HERE/'pfdm-awake-lease.sh'
HASHES={HELPER:'FC0F2272B3B87A27E841BF634AB09281475BA3F0F324F1DB4AFDC38864CBF3DD',
        SCRCPY:'64BCEE493D9243DAB1E84093928014348738E31F3225E67558210E6B6CFB9CD6',
        SERVER:'764EB6F79811D5211FE9DF341120882BA9994C7A61B897D7BF3FB662E53BC536',
        ADB:'B4A6B455702684652CCCF7B46258B29E653538904359A58FD4931CF3EF286B3F',
        LEASE:'B89F04DDAED9F3C8E9331BB656E57CCCD04832600584F93581C91B871752BA83'}
OPTIONS=('--no-video','--no-audio','--no-window','--turn-screen-off','--stay-awake',
         '--no-power-on','--keyboard=disabled','--mouse=disabled','--gamepad=disabled',
         '--no-clipboard-autosync','--no-terminal-title')


def load_helper():
    for path,wanted in HASHES.items():
        if hashlib.sha256(path.read_bytes()).hexdigest().upper()!=wanted:
            raise RuntimeError('Reviewed dependency changed: '+str(path))
    spec=importlib.util.spec_from_file_location('reviewed_awake_helper',HELPER)
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    helper.enforce_binder_review()
    return helper


def power_source(snapshot):
    """Where the power comes from: 'charger' (wall charger, dock or a USB charger at 7 V or more), 'pc' (a
    computer's USB port, 5 V and about 4.5 W: the level still falls in use) or None (battery alone)."""
    if snapshot.get('ac_powered') or snapshot.get('wireless_powered'):return 'charger'
    if snapshot.get('usb_powered'):
        return 'charger' if (snapshot.get('max_charging_voltage_uv') or 0)>=7000000 else 'pc'
    return None


STOP_LEVEL=25       # percent: on a charger, a session stops at or below this level if the battery keeps falling
TREND_WINDOW=1800   # seconds of readings kept on one charger connection and one boot
TREND_HOLD=60       # seconds a one-point fall must last; a fall of two points counts at once


class ChargeTrend:
    """Battery levels read on a charger during one boot, kept in a small file so a restarted owner keeps them.

    With the charger plugged in, the session stops at 25 % or below if the battery has kept
    going down in the last minutes, whatever the charger announces (5, 9 or 12 V), the Android status, the charge
    limit or the sleep state. A 12 V charger may still report
    "charging" while the level falls. The level alone decides: a charging battery never falls, and a
    fall of one point that comes back within a minute is not a fall. Wall-clock seconds, so two processes (the
    owner before and after a restart of the Manager) agree on the times."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.identity = None
        self.samples = []
        if self.path:
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                self.identity = data.get('identity')
                self.samples = [[float(t), int(level)] for t, level in data.get('samples', [])]
            except (OSError, ValueError, TypeError, AttributeError):
                self.identity, self.samples = None, []

    def _save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + '.tmp')
            temporary.write_text(json.dumps({'identity': self.identity, 'samples': self.samples}), encoding='utf-8')
            os.replace(temporary, self.path)
        except OSError:
            pass  # A lost file only shortens the history; the readings in memory still count.

    def observe(self, snapshot, identity, now):
        """Record one reading; True when the session must stop for a battery falling on a charger."""
        identity = [str(part) for part in identity] if identity else None
        level = snapshot.get('level')
        if power_source(snapshot) != 'charger' or level is None or level < 0 or (
                re.search(r'updates\s+stopped\s*:\s*true', snapshot.get('raw', ''), re.I)):
            self.identity, self.samples = identity, []
            self._save()
            return False
        if identity != self.identity:
            self.identity, self.samples = identity, []
        # Readings from the future (the PC clock moved back) or older than the window are dropped.
        self.samples = [row for row in self.samples if 0 <= now - row[0] <= TREND_WINDOW]
        self.samples.append([now, int(level)])
        self._save()
        return self.falling(now)

    def falling(self, now):
        if not self.samples:
            return False
        level = self.samples[-1][1]
        if level > STOP_LEVEL:
            return False
        peak = max(row[1] for row in self.samples)
        last_peak = max(row[0] for row in self.samples if row[1] == peak)
        fell_at = next((row[0] for row in self.samples if row[0] > last_peak), now)
        drop = peak - level
        return drop >= 2 or (drop >= 1 and now - fell_at >= TREND_HOLD)


def battery_guard(snapshot):
    level=snapshot.get('level',-1)
    if level is None or level<0:raise RuntimeError('Battery below30% or unavailable.')
    temp=snapshot.get('temperature_tenths_c')
    if temp is None or not 0<=temp<450:raise RuntimeError('Temperature unavailable or outside0..44.9C.')
    # By power source: on a computer's USB port a session runs down to 25 % (the windows warn
    # from 40 %); on battery alone nothing starts or goes on below 40 %.
    # On a charger a session stops at 25 % or below only while the battery keeps falling
    # (ChargeTrend sets falling_on_charger). No stop on a charger that keeps the level.
    source=power_source(snapshot)
    if source=='charger' and snapshot.get('falling_on_charger') and level<=STOP_LEVEL:
        raise RuntimeError('Battery at25% or below and falling on the charger.')
    if source=='pc' and level<25:raise RuntimeError('Battery below25% on a computer USB port.')
    if source is None:
        if level<30:raise RuntimeError('Battery below30% or unavailable.')
        if level<40:raise RuntimeError('Battery below40% without external power.')
    if re.search(r'updates\s+stopped\s*:\s*true',snapshot.get('raw',''),re.I):
        raise RuntimeError('Battery telemetry updates are stopped.')


def physical_power(raw):
    modes=[]
    blocks=re.split(r'(?m)(?=^Display \d+\s*$)',raw)
    for block in blocks:
        if not re.match(r'Display \d+\s*\n',block) or 'connectionType=Internal' not in block:
            continue
        match=re.search(r'(?m)^\s*powerMode=(\w+)\s*$',block)
        if match:modes.append(match[1])
    if len(modes)!=1:raise RuntimeError('Expected exactly one identifiable Internal physical display.')
    return modes[0]


def command(endpoint,seconds):
    return [str(SCRCPY),'--serial='+endpoint,*OPTIONS,'--time-limit='+str(seconds)]


def stop_owned(process,report):
    if process is None:return
    if process.poll() is None:
        report['own_scrcpy_terminated']=True
        process.terminate()  # Popen's own process handle only; never adb/server/runtime.
        try:process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            report['own_scrcpy_killed']=True;process.kill();process.wait(timeout=1)
    report['scrcpy_exit_code']=process.returncode


def run_session(helper,endpoint,seconds,folder,stop_file=None,process_factory=subprocess.Popen,clock=time,*,expected_firmware=None):
    if expected_firmware != "D3_4.7.0.190":
        raise ValueError("Explicit reviewed expected-firmware D3_4.7.0.190 required.")
    helper.enforce_binder_review()
    started=clock.monotonic();overall_deadline=started+75;work_deadline=started+45
    report={'started_utc':helper.utc(),'endpoint':endpoint,'requested_seconds':seconds,'samples':[],
            'errors':[],'cleanup':{},'baseline':{},'own_scrcpy_terminated':False,'own_scrcpy_killed':False,
            'contract':'No video/audio requested; control socket remains enabled. Runtime behavior/energy unverified.'}
    class BoundedDevice(helper.Device):
        cleanup=False
        def adb(self,*args,timeout=12):
            remaining=(overall_deadline if self.cleanup else work_deadline)-clock.monotonic()
            if remaining<=0:raise TimeoutError('Device phase deadline reached.')
            return super().adb(*args,timeout=min(timeout,2,remaining))
    device=BoundedDevice(endpoint,expected_firmware);lease=None;process=None;lease_attempted=False;status=1
    def sf(name):
        raw=device.shell('dumpsys','SurfaceFlinger','--displays')
        (folder/name).write_text(raw,encoding='utf-8')
        return physical_power(raw)
    try:
        with helper.CaptureMutex() as mutex:
            report['mutex_abandoned']=mutex.abandoned
            try:
                device.assert_identity()
                baseline=report['baseline']
                baseline['native']=helper.read_native_context(device)
                baseline['boot_count']=device.expected_boot
                baseline.update(sensor=device.read_sensor(),tracking=device.setting('system','vr_tracking_enabled'),
                                stay=device.setting('global','stay_on_while_plugged_in'),battery=device.battery())
                battery_guard(baseline['battery'])
                if baseline['tracking'] not in ('0','1','null'):raise RuntimeError('Unrecognized tracking baseline.')
                baseline['physical_power']=sf('surfaceflinger-before.txt')
                if baseline['physical_power']!='On':
                    raise RuntimeError('Baseline physical panels must already beOn; refusing to promise restoration of anOff baseline.')
                if stop_file is not None and stop_file.exists():raise RuntimeError('Stop requested before lease; no device mutation.')
                if work_deadline-clock.monotonic()<15:raise TimeoutError('Insufficient startup/cleanup reserve.')
                lease=helper.AwakeLease(device,folder/'lease.json');lease_attempted=True;lease.start();lease.assert_alive()
                if stop_file is not None and stop_file.exists():
                    raise RuntimeError('Stop requested during lease startup; scrcpy was not launched.')
                report['native_after_lease']=helper.read_native_context(device,baseline['native']['identity'],'3dof')
                duration=min(seconds,math.floor(work_deadline-clock.monotonic()-3))
                if duration<5:raise TimeoutError('Insufficient work budget for a five-second control session.')
                report['effective_time_limit_seconds']=duration;report['command']=command(endpoint,duration)
                environment=os.environ.copy();environment['ADB']=str(ADB);environment['SCRCPY_SERVER_PATH']=str(SERVER)
                with (folder/'scrcpy.stdout.log').open('wb') as stdout,(folder/'scrcpy.stderr.log').open('wb') as stderr:
                    process=process_factory(report['command'],cwd=str(SCRCPY.parent),env=environment,
                                            stdout=stdout,stderr=stderr,creationflags=helper.CREATE_NO_WINDOW)
                    process_started=clock.monotonic();next_sample=process_started;off_confirmed=False
                    while process.poll() is None:
                        lease.assert_alive()
                        if clock.monotonic()>=work_deadline:raise TimeoutError('Control process exceeded work budget.')
                        if stop_file is not None and stop_file.exists():
                            report['stop_requested']=True;break
                        if clock.monotonic()>=next_sample:
                            sample=device.battery();battery_guard(sample)
                            sample['native']=helper.read_native_context(device,baseline['native']['identity'],'3dof')
                            sample['physical_power']=sf('surfaceflinger-during-'+str(len(report['samples']))+'.txt')
                            report['samples'].append(sample);next_sample=clock.monotonic()+2
                            if sample['physical_power']=='Off':
                                if not off_confirmed:
                                    off_confirmed=True;report['panels_off_confirmed_utc']=helper.utc()
                                    helper.write_json(folder/'result.json',report)
                                    print(json.dumps({'phase':'ready','panels_off_confirmed':True,'folder':str(folder)}),flush=True)
                            elif off_confirmed or clock.monotonic()-process_started>5:
                                raise RuntimeError('Physical panels did not remainOff in this control-only session.')
                        clock.sleep(min(.2,max(0,work_deadline-clock.monotonic())))
                    if process.poll() is not None and process.returncode!=0:
                        raise RuntimeError('Own scrcpy exited with code'+str(process.returncode))
                    if not off_confirmed:raise RuntimeError('No physicalOff readback observed during this session.')
                    report['normal_time_limit_exit']=process.poll() is not None and process.returncode==0
                    status=0
            except BaseException as exc:report['errors'].append(repr(exc))
            finally:
                device.cleanup=True
                try:stop_owned(process,report)
                except BaseException as exc:report['errors'].append('own scrcpy stop: '+repr(exc))
                # Confirm scrcpy's documented normal-power cleanup BEFORE the
                # sensor lease is released and normal OEM sleep policy resumes.
                if process is not None:
                    try:
                        device.assert_identity()
                        power_deadline=min(overall_deadline,clock.monotonic()+4)
                        while True:
                            mode=sf('surfaceflinger-after-scrcpy.txt')
                            if mode=='On':break
                            if clock.monotonic()>=power_deadline:raise RuntimeError('scrcpy normal-power restoration did not verifyOn.')
                            clock.sleep(.2)
                        report['cleanup']['physical_power_restored_before_lease_release']=True
                    except BaseException as exc:report['errors'].append('physical power restoration: '+repr(exc))
                if lease_attempted:
                    try:
                        report['cleanup']['lease_release']=lease.release()
                        if report['cleanup']['lease_release'].get('release_error'):
                            report['errors'].append('lease release reported: '+str(report['cleanup']['lease_release']['release_error']))
                    except BaseException as exc:report['errors'].append('lease release: '+repr(exc))
                    identity=False
                    try:device.assert_identity();identity=True
                    except BaseException as exc:report['errors'].append('restore identity: '+repr(exc))
                    if identity:
                        for key,namespace,name in [('tracking','system','vr_tracking_enabled'),('stay','global','stay_on_while_plugged_in')]:
                            try:
                                restored=device.restore_setting(namespace,name,report['baseline'][key])
                                report['cleanup'][key+'_restored']=restored
                                if not restored:raise RuntimeError('Restoration mismatch.')
                            except BaseException as exc:report['errors'].append(key+' restoration: '+repr(exc))
                        try:
                            if device.read_sensor()!=report['baseline']['sensor']:
                                device.shell('service','call','yvr_runtime','13','i32',report['baseline']['sensor'])
                            report['cleanup']['sensor_restored']=device.read_sensor()==report['baseline']['sensor']
                            if not report['cleanup']['sensor_restored']:raise RuntimeError('Restoration mismatch.')
                        except BaseException as exc:report['errors'].append('sensor restoration: '+repr(exc))
                        try:report['cleanup']['physical_power_after_policy_release']=sf('surfaceflinger-final.txt')
                        except BaseException as exc:report['errors'].append('final display readback: '+repr(exc))
                        try:report['cleanup']['battery']=device.battery()
                        except BaseException as exc:report['errors'].append('final battery readback: '+repr(exc))
    except BaseException as exc:report['errors'].append('session/mutex: '+repr(exc))
    if report['errors']:status=2 if lease_attempted else 1
    report.update(finished_utc=helper.utc(),elapsed_seconds=clock.monotonic()-started,exit_code=status)
    helper.write_json(folder/'result.json',report)
    print(json.dumps({'phase':'finished','exit_code':status,'errors':report['errors'],'folder':str(folder)}),flush=True)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true');parser.add_argument('--endpoint')
    parser.add_argument('--expected-firmware',choices=('D3_4.7.0.190',))
    parser.add_argument('--seconds',type=int,default=20);parser.add_argument('--stop-file',type=Path)
    args=parser.parse_args()
    if not 5<=args.seconds<=25:parser.error('Requested control session must be5..25seconds within75s total.')
    if not args.execute:
        print(json.dumps({'mode':'offline','options':OPTIONS,'requested_seconds':args.seconds,'total_budget_seconds':75,
            'work_budget_seconds':45,'cleanup_reserve_seconds':30,'source_required':True,'battery_min_percent':40,
            'temperature_max_exclusive_c':45,'baseline_physical_power_required':'On',
            'normal_stop':'scrcpy--time-limit; early stop/guard failure may terminate only the own local scrcpy, then verify server cleanup.',
            'no_claim':'Runtime support, sustained panelsOff, VR continuity and energy are not yet measured.'},indent=2));return 0
    if not args.endpoint or not re.fullmatch(r'[A-Za-z0-9_.:-]+',args.endpoint):parser.error('Explicit already-connected endpoint required.')
    if args.stop_file is not None and not args.stop_file.is_absolute():parser.error('stop-file must be absolute.')
    if args.expected_firmware is None:parser.error('Explicit --expected-firmware required before execute.')
    helper=load_helper();folder=HERE/('fw190-finite-control-'+helper.dt.datetime.now(helper.dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));folder.mkdir()
    return run_session(helper,args.endpoint,args.seconds,folder,args.stop_file,expected_firmware=args.expected_firmware)['exit_code']


if __name__=='__main__':sys.exit(main())
