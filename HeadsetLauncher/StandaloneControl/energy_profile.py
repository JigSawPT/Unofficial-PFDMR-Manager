"""Apply or read a named energy profile from the launcher, without the control window; importing is inert.

Apply goes through our temporary Home widget (home_widget.py) in 'idle' mode, with the keep flag: Home,
which runs as the system user, sets the maker CPU/GPU levels and the CPU/GPU maximums and leaves them
applied when the widget retires. No simulated controllers and no video are started.

Command line (used by the launcher):
    python energy_profile.py --action read
    python energy_profile.py --action apply --profile eco
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from home_widget import HomeWidget, HOME, mode_text
from session import ANY, HERE, ROOT, NO_WINDOW, Session, utc, verify_build, write_reservation

# name -> maker CPU level 0..4, maker GPU level 0..5, CPU maximum in kHz, GPU maximum in Hz.
# The same rules as home_widget.mode_text apply.
# Trial: an optional 'render_scale' (50..100 %) also holds the size Home draws at; no named mode uses it.
PROFILES = {
    'default': {'cpu_level': 4, 'gpu_level': 5, 'cpu_max_khz': 2361600, 'gpu_max_hz': 788000000},
    # Eco is for PC VR. CPU 1920000 keeps 80 pictures a second in two games with a third of the
    # slow-network warnings of 1094400. One Eco for Steam Link and Virtual Desktop, GPU 350 MHz,
    # because Virtual Desktop with Half-Life: Alyx gave 52 pictures a second at 285 and 80 at 350. Ultra eco is for 2D apps: 1382400/350
    # is the lowest point that still paints 29 pictures a second in Cursor mode with reduced rendering and Home at 72 Hz.
    'eco': {'cpu_level': 0, 'gpu_level': 0, 'cpu_max_khz': 1920000, 'gpu_max_hz': 350000000},
    'ultra_eco': {'cpu_level': 0, 'gpu_level': 0, 'cpu_max_khz': 1382400, 'gpu_max_hz': 350000000},
}

CPU_FILES = ('/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq', '/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq',
             '/sys/devices/system/cpu/cpufreq/policy2/scaling_min_freq', '/sys/devices/system/cpu/cpufreq/policy2/scaling_max_freq')
APPLY_SECONDS = 60
KEPT_SECONDS = 20
OWNER_SECONDS = 300
PERFSTATS_RECENT_SECONDS = 30
_LIBRARY = '/data/app/~~check/pt.pfdm.standaloneinput-check/lib/arm64/libpfdm_standalone.so'


def profile_field(name):
    """The mode file's 7th field for this profile, with the keep flag; raises on an invalid profile."""
    if name not in PROFILES:
        raise ValueError('Unknown energy profile: ' + str(name))
    p = PROFILES[name]
    if set(p) - {'render_scale'} != {'cpu_level', 'gpu_level', 'cpu_max_khz', 'gpu_max_hz'}:
        raise ValueError('Energy profile ' + name + ' needs cpu_level, gpu_level, cpu_max_khz and gpu_max_hz (and optionally render_scale).')
    text = mode_text('SERIAL', '1', '0' * 32, 'idle', _LIBRARY, p['cpu_level'], p['cpu_max_khz'], p['gpu_level'], p['gpu_max_hz'], True,
                     p.get('render_scale'))
    return text.rstrip('\n').split('|')[6]


def own_lines(log, token):
    """Home's log from this run's first line on (the first line naming its session id)."""
    lines = log.splitlines()
    for index, line in enumerate(lines):
        if 'session=' + token in line:
            return lines[index:]
    return []


# GPU_SAMPLE_ERROR is the PC telemetry's GPU sampler (HomeHandBridge.SampleGpu), logged once per Home process, for
# example when the mode file of an ended session is gone; it says nothing about the profile.
# Without this, an Eco that read back as applied was shown as "Home reported: … GPU_SAMPLE_ERROR FileNotFoundException …".
_ERROR = re.compile(r'PFDM_HOME_PERF (?!GPU_SAMPLE_ERROR\b)\w*ERROR\b.*|PFDM_HOME_HAND ERROR\b.*')


def check_errors(lines):
    for line in lines:
        found = _ERROR.search(line)
        if found:
            raise RuntimeError('Home reported: ' + found[0].strip())


def gpu_state(lines, when):
    states = [line for line in lines if 'PFDM_HOME_PERF GPU_STATE ' + when + ' ' in line]
    if not states:
        return None
    values = dict(re.findall(r'(\w+)=(\S+)', states[-1].split('GPU_STATE ' + when, 1)[1]))
    return {**values, 'source': 'GPU_STATE ' + when}


def applied(lines, profile):
    """None while Home has not finished; the confirmed values once it has; raises on an error or a different value."""
    check_errors(lines)
    found = [m for m in (re.search(r'PFDM_HOME_PERF APPLIED cpu=(-?\d+) gpu=(-?\d+)', line) for line in lines) if m]
    if not found:
        return None
    cpu, gpu = int(found[-1][1]), int(found[-1][2])
    if cpu != profile['cpu_level'] or (profile['gpu_level'] is not None and gpu != profile['gpu_level']):
        raise RuntimeError('Home reports CPU/GPU levels ' + str(cpu) + '/' + str(gpu) + ', not the requested '
                           + str(profile['cpu_level']) + '/' + str(profile['gpu_level']) + '.')
    result = {'levels': {'cpu': cpu, 'gpu': gpu}}
    if profile['cpu_max_khz'] is not None:
        caps = [m for m in (re.search(r'PFDM_HOME_PERF CAP_APPLIED max=([0-9,]+)', line) for line in lines) if m]
        if not caps:
            return None
        # The value Home logs right after writing is often still the old one (seen live), so the
        # line only shows the write was made; the maximum is confirmed afterwards by reading it through the shell.
        result['cpu_max_logged'] = [int(value) for value in caps[-1][1].split(',')]
    gpu_after = gpu_state(lines, 'after_cap')
    if profile['gpu_max_hz'] is not None:
        if gpu_after is None:
            return None
        if gpu_after.get('max_freq') != str(profile['gpu_max_hz']):
            raise RuntimeError('Home reports GPU maximum ' + str(gpu_after.get('max_freq')) + ', not ' + str(profile['gpu_max_hz']) + '.')
    result['gpu'] = gpu_after or gpu_state(lines, 'after_level')
    if profile.get('render_scale') is not None:
        render = render_state(lines, profile['render_scale'])
        if render is None:
            return None
        result['render'] = render
    return result


def render_state(lines, percent):
    """The size Home draws at after the change, as a part of its full size, or None while Home has not said it yet.
    Home's full scale is 1.333 in 4K and 1 in Reduced. The size in the RENDER_APPLIED line is still the old one."""
    found = {kind: re.findall(r'PFDM_HOME_PERF RENDER_' + kind + r' scale=(\S+) eye=(\S+)(?:.* full=(\S+))?', '\n'.join(lines))
             for kind in ('BASELINE', 'STATE')}
    if not found['STATE'] or not found['BASELINE']:
        return None
    try:
        scale, full = float(found['STATE'][-1][0]), float(found['BASELINE'][-1][2])
    except ValueError:
        scale = full = None
    if not scale or not full or abs(scale / full - percent / 100) > .0015:
        raise RuntimeError('Home did not keep the picture size: it reports ' + found['STATE'][-1][0] + ', not ' + str(percent) + ' %.')
    return {'scale': round(scale / full, 3), 'eye': found['STATE'][-1][1], 'source': 'RENDER_STATE'}


def kept(lines):
    check_errors(lines)
    if any('PFDM_HOME_PERF RESTORE ' in line or 'PFDM_HOME_PERF CAP_RESTORE ' in line or 'PFDM_HOME_PERF RENDER_RESTORE ' in line for line in lines):
        raise RuntimeError('Home restored its previous profile instead of keeping the new one.')
    return next((line.split('PFDM_HOME_PERF ', 1)[1].strip() for line in lines if 'PFDM_HOME_PERF KEPT ' in line), None)


def retired_lines(lines):
    """After a failure: once the poller stopped, the restoration lines Home wrote (possibly none)."""
    if not any('PFDM_HOME_HAND POLL_STOP' in line for line in lines):
        return None
    return {'lines': [line.split('PFDM_HOME_PERF ', 1)[1].strip() for line in lines if 'PFDM_HOME_PERF ' in line and 'RESTORE' in line]}


def read_cpu(s):
    values = s.shell('cat', *CPU_FILES).split()
    if len(values) != 4 or not all(value.isdecimal() for value in values):
        raise RuntimeError('CPU frequency files unreadable: ' + ' '.join(values))
    values = [int(value) for value in values]
    return {'policy0': {'min_khz': values[0], 'max_khz': values[1]}, 'policy2': {'min_khz': values[2], 'max_khz': values[3]}}


def read_levels(s):
    """Last CPU/GPU level pair from the runtime's PerfStats line, with its age in seconds."""
    now = s.shell('date', '+%s')
    log = s.adb_run('logcat', '-d', '-v', 'epoch', '-s', 'PerfStats.cpp:I', timeout=15)
    found = [m for m in (re.search(r'^\s*(\d+)(?:\.\d+)?\s.*CPU/GPU=(\d+)/(\d+)', line) for line in log.splitlines()) if m]
    if not found or not now.isdecimal():
        return None
    age = int(now) - int(found[-1][1])
    return {'cpu': int(found[-1][2]), 'gpu': int(found[-1][3]), 'age_seconds': age,
            'recent': -2 <= age <= PERFSTATS_RECENT_SECONDS, 'source': 'PerfStats'}


def matching_profiles(cpu, levels=None):
    names = []
    for name, p in PROFILES.items():
        if p['cpu_max_khz'] is None or any(cpu[policy]['max_khz'] != p['cpu_max_khz'] for policy in ('policy0', 'policy2')):
            continue
        if levels and levels['recent'] and (levels['cpu'] != p['cpu_level'] or (p['gpu_level'] is not None and levels['gpu'] != p['gpu_level'])):
            continue
        names.append(name)
    return names


def read(s):
    """No writes: CPU floors and maximums from the shell, levels from PerfStats; the GPU maximum needs the widget."""
    identity = s.identity()
    cpu = read_cpu(s)
    levels = read_levels(s)
    names = matching_profiles(cpu, levels)
    # The graphics maximum cannot be read here. With the person's own limits on, the rest can look like a named mode: saying so
    # left Default greyed out with the graphics chip still held.
    import power_reapply
    if names and isinstance(identity, dict) and power_reapply.custom_limits_on(identity):
        names = []
    return {'cpu': cpu, 'levels': levels, 'gpu_max_hz': 'unknown',
            'profile': names[0] if len(names) == 1 else 'unknown', 'matching_profiles': names}


class StopRequested(RuntimeError):
    """The caller asked this round to end (extreme saving: the person closed the Manager twice). The words say
    "did not confirm" on purpose: a round cut at its KEPT line reads the CPU files back, as when the line is missing."""
    def __init__(self):
        super().__init__('Stopped on request: Home did not confirm in time.')


class EnergySession(Session):
    """Owner, reservation and our Home widget in 'idle' mode; no controllers, debugger or video."""
    owner_args = ()          # extra owner.py options (extreme saving runs the owner's own --layer path)
    receiver_seconds = 150   # with the CPU at its lowest maximum a restarted Home took more than 40 s to register
    stop_check = None        # a callable that says the round must end now
    retire_wait_seconds = 10  # after a failed round: how long Home is given to say it put the previous profile back
    quiet_stop = True         # no "The session was stopped from the PC." in the headset (Session._request_owner_stop)

    def __init__(self, profile, status=None, **kwargs):
        profile_field(profile)
        super().__init__('home', status, gameplay=False, bridge=False, adopt=True, seconds=OWNER_SECONDS, **kwargs)
        self.profile_name = profile
        self.profile = dict(PROFILES[profile])
        # Read by HomeWidget.set_mode for the 7th field.
        self.home_cpu_level = self.profile['cpu_level']
        self.home_gpu_level = self.profile['gpu_level']
        self.home_cpu_cap = self.profile['cpu_max_khz']
        self.home_gpu_cap = self.profile['gpu_max_hz']
        self.home_render_scale = self.profile.get('render_scale')
        self.home_perf_keep = True
        self.token = self.id.removeprefix('standalone-')
        self.home_widget = None
        self.confirmed = None
        self.retiring = self.widget_closed = self.retired = False
        self.apply_seconds, self.kept_seconds = APPLY_SECONDS, KEPT_SECONDS
        self.report['energy_profile'] = {'name': profile, 'field': profile_field(profile)}

    def _reserve(self):
        write_reservation(self.reservation, {'sessao': self.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                          'o_que_vai_mudar': 'Energy profile ' + self.profile_name + ' through our Home widget; kept after the session'})
        self.reserved = True

    def start(self):
        verify_build()
        self._reserve()
        self.output.mkdir(parents=True, exist_ok=False)
        self.identity()
        self._auto_recover_other_boot()
        tracking = self.shell('settings', 'get', 'system', 'vr_tracking_enabled')
        if tracking not in ('0', '1'):
            raise RuntimeError('Tracking baseline could not be read; nothing was changed.')
        from live_session import live_foreground
        package = live_foreground(self.shell('dumpsys', 'activity', 'activities', timeout=8), self.shell('dumpsys', 'window', timeout=8))
        if package not in (HOME, 'com.yvr.main'):
            raise RuntimeError('Open Home on the headset first (' + package + ' is in front); nothing was changed.')
        self.report['baseline'] = {'tracking': tracking, 'foreground': package}
        self._start_owner(tracking)
        self.identity()
        # As LiveSession.start: a resident Home can be alive with its activity stopped; wake-up alone does not resume it.
        reply = self.shell('am', 'start', '-n', HOME + '/' + self.activity)
        if 'Error:' in reply or 'Exception' in reply:
            raise RuntimeError(reply)
        from helper_install import ensure_helper
        ensure_helper(self)
        self.home_widget = HomeWidget(self)
        # With the CPU held at its lowest maximum, a restarted Home took more than 40 s to register.
        self.home_widget.receiver_seconds = self.receiver_seconds
        self.home_widget.start(mode='idle', confirm=self._confirm)
        return self

    def _start_owner(self, tracking):
        # The session owner wakes the headset, holds the presence sensor and the tracking value as they are,
        # and on Stop restores them and puts the display back to sleep if it was off.
        self.status('Preparing headset')
        for name in ('owner.stdout.txt', 'owner.stderr.txt'):
            self.logs.append((self.output / name).open('w', encoding='utf-8'))
        import transport
        self.owner = subprocess.Popen([sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'),
                                      '--execute', '--tracking', tracking, '--seconds', str(self.seconds), '--parent-pid', str(os.getpid()),
                                      '--output', str(self.output / 'owner'), '--no-runtime-dump', *self.owner_args],
                                     stdout=self.logs[0], stderr=self.logs[1], env=transport.owner_env(self), creationflags=NO_WINDOW)
        ready = self._wait(lambda: self._json(self.output / 'owner/ready.json'), 20, 'Owner did not become ready.')
        self.report['display_before'] = (ready.get('baseline') or {}).get('physical_mode')
        # Home may be restarted below; keep the owner's runtime dumps paused, as Session.start does.
        (self.output / 'owner/dump.pause').write_text('Energy profile', encoding='ascii')
        self._wait(lambda: (self.output / 'owner/dump.pause.ack').exists(), 12, 'Owner did not acknowledge the native-dump pause.')

    def _watch(self, check, seconds, what):
        deadline = time.monotonic() + seconds
        while True:
            if self.stop_check is not None and self.stop_check():
                raise StopRequested()
            try:
                log = self.home_widget.log()
            except subprocess.TimeoutExpired:
                # A slow log read (seen at 691 MHz) is a round without lines, not a failure.
                log = ''
            value = check(own_lines(log, self.token))
            if value:
                return value
            if self.owner is not None and self.owner.poll() is not None:
                raise RuntimeError('Headset owner stopped: inspect owner/result.json.')
            if time.monotonic() >= deadline:
                tail = [line.strip() for line in log.splitlines() if 'PFDM_HOME_' in line][-4:]
                # The Home's raw log lines stay out of the Headset settings window ("Last Home
                # lines: 12-13 30047 … Tuanjie : side=O tracked=True"). They stay in the report and the log; the window
                # gets the sentence alone.
                report = getattr(self, 'report', None)
                if isinstance(report, dict):
                    report['last_home_lines'] = tail
                print('Last Home lines: ' + (' | '.join(tail) or 'none'), file=sys.stderr)
                raise RuntimeError(what + ' within ' + str(seconds) + ' s.')
            time.sleep(.5)

    def _confirm(self):
        self.status('Applying energy profile ' + self.profile_name)
        try:
            self.confirmed = self._watch(lambda lines: applied(lines, self.profile), self.apply_seconds, 'Home did not confirm the profile')
        except RuntimeError as error:
            # Home's own lines can be missing from the headset log while its code has run: in one case
            # a first request in a restarted Home showed no APPLY, APPLIED or CAP line, yet on retiring Home
            # logged that it was undoing a CPU maximum, a GPU maximum and levels it had applied. The lines
            # follow a burst of about ninety probe lines written in one frame. So when the log does not
            # confirm, the values themselves are read: the CPU maximum of both groups and the level pair.
            if 'did not confirm' not in str(error):
                raise
            self.confirmed = self._read_back_applied()
            if self.confirmed is None:
                raise
        self.report['confirmed'] = self.confirmed
        self._save()

    def _read_back_applied(self):
        """The requested values as the headset itself reports them, or None when they do not match."""
        wanted = self.profile
        cpu = read_cpu(self)
        if wanted['cpu_max_khz'] is None or any(cpu[policy]['max_khz'] != wanted['cpu_max_khz'] for policy in ('policy0', 'policy2')):
            return None
        levels = read_levels(self)
        if not levels or not levels['recent'] or levels['cpu'] != wanted['cpu_level'] or (wanted['gpu_level'] is not None and levels['gpu'] != wanted['gpu_level']):
            return None
        return {'levels': {'cpu': levels['cpu'], 'gpu': levels['gpu']}, 'gpu': None,
                'confirmed_by': 'CPU maximum and level pair read back; Home log lines were missing'}

    def _remove_receipts(self):
        w = self.home_widget
        if w.home_pid and w.read_ack():
            # The native library ran (a controller was connected); it confirms its own restoration first.
            w.finish_ack()
        else:
            for path in (w.ack_path, w.ack_path + '.tmp', w.focus_path, w.gpu_path):
                self.shell('rm', '-f', path)

    def retire(self):
        """Remove the widget the normal way, wait for KEPT, and read the CPU files back."""
        self.retiring = True
        self.widget_closed = True
        self.home_widget.close()
        try:
            line = self._watch(kept, self.kept_seconds, 'Home did not confirm that the profile was kept')
        except RuntimeError as error:
            if 'did not confirm' not in str(error):
                raise
            line = 'KEPT line missing from the headset log; the CPU maximum is read back below'
        self._remove_receipts()
        self.retired = True
        cpu = read_cpu(self)
        wanted = self.profile['cpu_max_khz']
        if wanted is not None and any(cpu[policy]['max_khz'] != wanted for policy in ('policy0', 'policy2')):
            raise RuntimeError('The CPU maximum reads ' + str(cpu['policy0']['max_khz']) + '/' + str(cpu['policy2']['max_khz']) + ' after the widget retired, not ' + str(wanted) + '.')
        result = {'profile': self.profile_name, 'requested': self.profile, 'field': profile_field(self.profile_name),
                  'levels': self.confirmed['levels'], 'cpu': cpu, 'gpu': self.confirmed.get('gpu'), 'kept': line,
                  'home_pid': self.home_widget.home_pid, 'home_restarted': not self.home_widget.report.get('reused_resident'),
                  'session': self.id}
        if 'render' in self.confirmed:
            result['render'] = self.confirmed['render']
        if 'confirmed_by' in self.confirmed:
            result['confirmed_by'] = self.confirmed['confirmed_by']
        self.report['result'] = result
        return result

    def _before_producer_stop(self):
        w = self.home_widget
        if w is None or self.retired:
            return
        errors = []
        loaded = False
        if w.config_digest and not self.retiring:
            # Failure before retiring: drop the keep flag, so that retiring restores the profile Home had before.
            try:
                loaded = bool(own_lines(w.log(), self.token))
                self.home_perf_keep = False
                w.set_mode('idle', wait=False)
                time.sleep(1)
                self.report['restore_requested'] = True
            except Exception as exc:
                errors.append('restore request: ' + str(exc))
        if w.home_pid and not any(a['action'] == 'close' for a in w.report['actions']):
            # Failed before HomeWidget.start closed its panel: close it and show Home's grid, as start would have.
            try:
                w.broadcast('close'); w.broadcast('grid')
            except Exception as exc:
                errors.append('widget panel: ' + str(exc))
        if not self.widget_closed:
            self.widget_closed = True
            try:
                w.close()
            except Exception as exc:
                errors.append(str(exc))
        if loaded and not errors:
            try:
                self.report['restore_lines'] = self._watch(retired_lines, self.retire_wait_seconds, 'Home did not retire the widget')
            except Exception as exc:
                errors.append('previous profile restoration unconfirmed: ' + str(exc))
        try:
            if w.home_pid:
                self._remove_receipts()
        except Exception as exc:
            errors.append('receipts: ' + str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))

    def display_report(self):
        result = self._json(self.output / 'owner/result.json') or {}
        return {'before': self.report.get('display_before'), 'after': result.get('final_physical_mode'),
                'woken_during_apply': True, 'owner_restored': self.report.get('owner_restored')}


def read_line(lines):
    """The values of Home's READ line for this session, or None while it has not been written."""
    check_errors(lines)
    found = [line for line in lines if 'PFDM_HOME_PERF READ ' in line]
    if not found:
        return None
    values = dict(re.findall(r'(\w+)=(\S+)', found[-1].split('PFDM_HOME_PERF READ', 1)[1]))
    gpu = {name + '_freq': values.get('gpu_' + name) for name in ('max', 'min', 'cur')}
    try:
        scale = round(float(values.get('scale', '')) / float(values.get('full', '')), 3)
    except (ValueError, ZeroDivisionError):
        scale = None
    return {'gpu': {**gpu, 'source': 'Home READ'}, 'render': {'scale': scale, 'eye': values.get('eye'), 'source': 'Home READ'}}


class HomeReadSession(EnergySession):
    """Our Home widget with a read request: Home logs the GPU limits and its eye picture; nothing is applied."""
    def __init__(self, status=None, **kwargs):
        PROFILES['_read'] = dict(PROFILES['default'])
        try:
            super().__init__('_read', status, **kwargs)
        finally:
            PROFILES.pop('_read', None)
        self.profile_name, self.profile = 'read', None
        self.home_cpu_level = self.home_gpu_level = self.home_cpu_cap = self.home_gpu_cap = self.home_render_scale = None
        self.home_perf_keep = False
        self.home_read = True
        self.report['energy_profile'] = {'name': 'read', 'field': '?'}

    def _reserve(self):
        write_reservation(self.reservation, {'sessao': self.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                          'o_que_vai_mudar': 'Nothing: our Home widget reads the GPU limits and the eye picture'},
                          refused='The headset is in use by another session; nothing was read.')
        self.reserved = True

    def _confirm(self):
        self.status('Reading from Home')
        self.confirmed = self._watch(read_line, self.apply_seconds, 'Home did not answer the read request')
        self.report['confirmed'] = self.confirmed
        self._save()

    def retire(self):
        self.retiring = self.widget_closed = True
        self.home_widget.close()
        self._remove_receipts()
        self.retired = True
        result = {**self.confirmed, 'home_pid': self.home_widget.home_pid,
                  'home_restarted': not self.home_widget.report.get('reused_resident'), 'session': self.id}
        self.report['result'] = result
        return result


def immersion_line(lines):
    """Home's answer to an immersion request: the levels before and after, or None while it has not answered."""
    check_errors(lines)
    for line in lines:
        if 'PFDM_HOME_IMMERSION ERROR' in line:
            raise RuntimeError('Home could not set Immersion Adjustment: ' + line.split('PFDM_HOME_IMMERSION ERROR', 1)[1].strip())
    found = [line for line in lines if 'PFDM_HOME_IMMERSION SET ' in line]
    if not found:
        return None
    values = dict(re.findall(r'(\w+)=(\S+)', found[-1].split('PFDM_HOME_IMMERSION SET', 1)[1]))
    number = lambda name: int(values[name]) if values.get(name, '').isdigit() else None
    return {'immersion': {'before': number('before'), 'target': number('target'), 'max': number('max'),
                          'after': number('after'), 'source': 'Home EnvironmentSystem'}}


class HomeImmersionSession(HomeReadSession):
    """Our Home widget with an immersion request: Home sets Immersion Adjustment as its own control does, live."""
    def __init__(self, level, status=None, **kwargs):
        super().__init__(status, **kwargs)
        self.home_read = False
        self.home_immersion = level
        self.profile_name = 'immersion'
        self.report['energy_profile'] = {'name': 'immersion', 'field': 'i' + str(level)}

    def _confirm(self):
        self.status('Setting Immersion Adjustment in Home')
        self.confirmed = self._watch(immersion_line, self.apply_seconds, 'Home did not answer the immersion request')
        self.report['confirmed'] = self.confirmed
        self._save()


def set_immersion(level, factory=HomeImmersionSession):
    """Set Immersion Adjustment without restarting Home. 'max' is Home's own maximum."""
    s = factory(level)
    result = error = None
    try:
        s.start()
        result = s.retire()
    except Exception as exc:
        error = exc
    errors = s.close()
    if error is not None:
        raise (CleanupError if errors else RuntimeError)(str(error) + ('; cleanup: ' + '; '.join(errors) if errors else ''))
    if errors:
        raise CleanupError('Home answered, but cleanup is unconfirmed: ' + '; '.join(errors))
    return result


class CleanupError(RuntimeError):
    """A Home read whose cleanup is unconfirmed, whether or not Home answered."""


def read_home(factory=HomeReadSession, sleep=time.sleep):
    """The shell reading plus what only Home can read: the GPU maximum and the eye picture size.

    As with apply(): Home sometimes does not answer a first request and answers the same request repeated
    (Read from Home once failed after two and a half minutes). So ask once more."""
    try:
        return read_home_once(factory)
    except CleanupError:
        raise
    except RuntimeError as first:
        if 'did not answer' not in str(first):
            raise
        sleep(20)
        result = read_home_once(factory)
        result['first_request'] = str(first)[:300]
        return result


def read_home_once(factory=HomeReadSession):
    s = factory()
    result = error = None
    try:
        s.start()
        result = s.retire()
    except Exception as exc:
        error = exc
    errors = s.close()
    if error is not None:
        raise (CleanupError if errors else RuntimeError)(str(error) + ('; cleanup: ' + '; '.join(errors) if errors else ''))
    if errors:
        raise CleanupError('Home answered, but cleanup is unconfirmed: ' + '; '.join(errors))
    return result


HOME_NOT_READY = 'OPEN_WIDGET receiver missing'


def apply(name, factory=EnergySession, sleep=time.sleep, reader=None):
    """Apply and confirm a profile. When Home does not confirm, ask once more.

    Measured: after Home was restarted with the CPU capped (Eco, Ultra eco),
    the first request stalled inside Home in 6 of 12 sessions; the same request repeated passed 10 of 10.
    Every result is still confirmed by reading the CPU maximum back; nothing else is repeated.
    When Home's log lines were missing and the values were confirmed by reading them back, the GPU maximum
    (which the shell cannot read) is read afterwards through a read request to Home."""
    waits = 0
    while True:
        try:
            result = apply_once(name, factory)
            break
        except RuntimeError as first:
            # Shortly after a headset restart Home is running but has not registered its request receiver yet
            # (seen 80 s after a restart). Wait for it instead of failing: up to four waits of 20 s.
            if HOME_NOT_READY in str(first) and waits < 4:
                waits += 1
                sleep(20)
                continue
            if 'did not confirm' not in str(first):
                raise
            sleep(20)
            result = apply_once(name, factory)
            result['first_request'] = str(first)[:300]
            break
    if waits:
        result['home_not_ready_waits'] = waits
    wanted = PROFILES[name].get('gpu_max_hz')
    if wanted is not None and result.get('confirmed_by') and not (result.get('gpu') or {}).get('max_freq'):
        try:
            read = (reader or read_home)()
            result['gpu'] = dict(read['gpu'], source='Home READ after apply')
            read_max = str(read['gpu'].get('max_freq') or '')
            # A reply that is not a number (for example a read error Home logged) leaves the GPU maximum unknown.
            result['gpu_confirmed'] = read_max == str(wanted) if read_max.isdigit() else None
        except CleanupError as exc:
            raise RuntimeError('The profile was applied and confirmed, but cleanup of the GPU read is unconfirmed: '
                               + str(exc)) from exc
        except Exception as exc:
            result['gpu_confirmed'] = None
            result['gpu_read_error'] = str(exc)[:300]
    return result


def apply_once(name, factory=EnergySession):
    s = factory(name)
    result = error = None
    try:
        s.start()
        result = s.retire()
    except Exception as exc:
        error = exc
        # Kept in the session's own record: apply() may ask again, and then only the second session is reported.
        report = getattr(s, 'report', None)
        if isinstance(report, dict):
            report['error'] = str(exc)[:500]
    errors = s.close()
    if error is not None:
        raise RuntimeError(str(error) + ('; cleanup: ' + '; '.join(errors) if errors else ''))
    if errors:
        raise RuntimeError('The profile was applied and kept, but cleanup is unconfirmed: ' + '; '.join(errors))
    result['display'] = s.display_report()
    # The headset and boot it was applied on: power_reapply.py applies it again only after a later boot.
    serial, boot = getattr(s, 'serial', None), getattr(s, 'boot', None)
    if serial and boot:
        result['headset'] = {'serial': serial, 'boot': boot}
    return result


def custom_profile(text):
    """Checked profile table from 'cpu_khz,gpu_hz,cpu_level,gpu_level[,scale]'."""
    import advanced_settings
    parts = (text or '').split(',')
    if len(parts) not in (4, 5) or not all(part.strip().isdecimal() for part in parts):
        raise ValueError('--custom needs cpu_khz,gpu_hz,cpu_level,gpu_level and optionally the scale.')
    numbers = [int(part) for part in parts]
    return advanced_settings.energy_profile({'cpu_max_khz': numbers[0], 'gpu_max_hz': numbers[1], 'cpu_level': numbers[2],
                                             'gpu_level': numbers[3], 'render_scale': numbers[4] if len(numbers) == 5 else 100})


def execute(action, profile=None):
    if action == 'read':
        # Shell and log reads only; no VR runtime contract, so any firmware.
        s = Session('home')
        s.firmware_policy = ANY
        return read(s)
    if action == 'read-home':
        home = read_home()
        return {**read(Session('home')), **home}
    return apply(profile)


# Home's immersion level (Immersion Adjustment on the headset: 0 shows the room, the maximum the chosen environment).
# Measured: about 100 mA less at the maximum than at 0. It is offered when Eco
# (unticked) or Ultra eco (ticked) is applied, and set live through Home's own EnvironmentSystem, without restarting
# Home (set_immersion below). Home keeps 2 as the stored maximum.
IMMERSION_KEY = 'SpatialHome_ImmersiveLeve'


ULTRA_ECO_HINT = ('For Ultra eco to save power, also choose economy rendering and a 72 Hz Home refresh rate '
                  'in Headset settings.')


def companion_hint(profile, shell):
    """Ultra eco only lowers the two limits. Home at 90 Hz or 4K rendering keeps the GPU near saturation
    (measured), so say what else to set; both are separate settings that restart Home or the headset."""
    if profile != 'ultra_eco':
        return None
    try:
        rendering = shell('settings', 'get', 'system', 'xr_display_4k_mode').strip()
        refresh = shell('settings', 'get', 'system', 'SpatialHome_SystemFrequencyMode').strip()
    except Exception:
        return None
    if rendering == '0' and refresh == '72':
        return None
    if rendering not in ('0', '1') or refresh not in ('72', '80', '90'):
        return None
    return ULTRA_ECO_HINT


def companions(shell, profile=None):
    """What a power mode still needs, for the launcher's confirmation: True when a setting is not the economical one
    yet, None when it could not be read (then the launcher does not offer to change it). Also the values now on the
    headset and the mode's own limits, so the confirmation shows exactly what changes."""
    def value(name, known):
        try:
            found = shell('settings', 'get', 'system', name).strip()
        except Exception:
            return None
        return found if found in known else None
    rendering = value('xr_display_4k_mode', ('0', '1'))
    refresh = value('SpatialHome_SystemFrequencyMode', ('72', '80', '90'))
    immersion = value(IMMERSION_KEY, ('0', '1', '2'))
    result = {'rendering_needed': None if rendering is None else rendering != '0',
              'home_72_needed': None if refresh is None else refresh != '72',
              'immersion_2_needed': None if immersion is None else immersion != '2',
              'now': {'rendering': {'1': '4K', '0': 'Eco'}.get(rendering), 'home_hz': int(refresh) if refresh else None,
                      'immersion': int(immersion) if immersion else None}}
    if profile in PROFILES:
        result['limits'] = {'cpu_max_khz': PROFILES[profile]['cpu_max_khz'], 'gpu_max_hz': PROFILES[profile]['gpu_max_hz']}
    return result


def flat(result):
    """Add the plain fields the launcher's window shows, next to the detailed ones."""
    cpu = result.get('cpu') or {}
    if 'policy0' in cpu and 'policy2' in cpu:
        result['cpu_min_khz'] = [cpu['policy0']['min_khz'], cpu['policy2']['min_khz']]
        result['cpu_max_khz'] = [cpu['policy0']['max_khz'], cpu['policy2']['max_khz']]
    levels = result.get('levels') or {}
    if 'cpu' in levels:
        result['cpu_level'], result['gpu_level'] = levels['cpu'], levels.get('gpu')
    gpu = result.get('gpu')
    if isinstance(gpu, dict) and str(gpu.get('max_freq', '')).isdigit():
        result['gpu_max_hz'] = int(gpu['max_freq'])
    return result


def remember_applied(result, **mode):
    """Note the mode the user applied, for the optional reapply after a headset restart; never fails the apply."""
    try:
        import power_reapply
        power_reapply.remember(result['headset'], **mode)
    except Exception as exc:
        result['reapply_record_error'] = str(exc)[:200]


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description=(
            'Read or apply headset power modes (default, eco, ultra_eco, or custom).\n\n'
            'Examples:\n'
            '  python energy_profile.py --action read\n'
            '  python energy_profile.py --action apply --profile eco'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--action', choices=['read', 'read-home', 'apply', 'companions', 'immersion'], required=True,
                        help='read: current CPU/profile; read-home: read GPU/eye size from Home; apply: set --profile; immersion: set Home immersion level.')
    parser.add_argument('--profile', choices=sorted(PROFILES) + ['custom'], help='Power profile name for --action apply.')
    parser.add_argument('--immersion', type=lambda v: v if v == 'max' else int(v), choices=[0, 1, 2, 3, 'max'],
                        help='With apply: set Home immersion first (Home restarts); put back if the mode fails.')
    parser.add_argument('--custom', metavar='CPU_KHZ,GPU_HZ,CPU_LEVEL,GPU_LEVEL[,SCALE]',
                        help='With --profile custom: the values of Advanced settings; each is checked against what this headset accepts.')
    args = parser.parse_args()
    try:
        if args.action == 'apply' and not args.profile:
            raise ValueError('apply needs --profile.')
        if args.profile == 'custom':
            PROFILES['custom'] = custom_profile(args.custom)
        if args.action == 'immersion':
            if args.immersion is None:
                raise ValueError('immersion needs --immersion.')
            print(json.dumps({'success': True, 'result': set_immersion(args.immersion)}))
            return 0
        if args.action == 'companions':
            reader = Session('home')
            reader.firmware_policy = ANY
            identity = reader.identity()
            print(json.dumps({'success': True, 'result': dict(companions(reader.shell, args.profile), headset={
                'serial': str(identity['serial']), 'boot': str(identity['boot'])})}))
            return 0
        result = flat(execute(args.action, args.profile))
        if args.action == 'apply' and args.immersion is not None:
            # After the limits, through Home's own control: no Home restart. A failure is reported, the mode stays.
            try:
                result['immersion'] = set_immersion(args.immersion)['immersion']
            except Exception as exc:
                result['immersion_error'] = str(exc)[:300]
        if args.action == 'apply':
            # A custom profile is the last mode too, so an older named mode is not applied after it.
            remember_applied(result, **({'custom': args.custom} if args.profile == 'custom' else {'profile': args.profile}))
            try:
                reader = Session('home')
                reader.firmware_policy = ANY
                hint = companion_hint(args.profile, reader.shell)
            except Exception:
                hint = None
            if hint:
                result['companion_hint'] = hint
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
