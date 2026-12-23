"""Optional telemetry of one existing session; no app, owner or connection is started."""
import csv
import re
import threading
import time
import uuid

from headset_battery import parse_battery


def parse_sample(text, expected_pid=None):
    """Energy-matrix semantics: retain raw values, certify focus PID and age separately."""
    parts = text.split('==')
    perf = parts[2] if len(parts) > 2 else ''
    def number(pattern, source=perf):
        found = re.search(pattern, source)
        return float(found.group(1)) if found else None
    battery = parts[3] if len(parts) > 3 else ''
    epoch = re.search(r'^\s*(\d+\.\d+)\s+(\d+)\s+', perf)
    now = number(r'(\d+(?:\.\d+)?)', parts[4]) if len(parts) > 4 else None
    age = now - float(epoch[1]) if epoch and now is not None else None
    fresh = age is not None and -1.5 <= age <= 5
    correct_pid = bool(epoch and expected_pid is not None and int(epoch[2]) == int(expected_pid))
    return {'utc': time.strftime('%H:%M:%S', time.gmtime()), 'cpu_max': parts[0].strip(),
        'focus': (re.search(r'FocusApp:\d+ (\S+)', parts[1] if len(parts) > 1 else '') or [None, None])[1],
        'fps': number(r'FPS=([0-9.]+)/'), 'target': number(r'FPS=[0-9.]+/([0-9.]+)'), 'stale': number(r'Stale=([0-9.]+)'),
        'levels': (re.search(r'CPU/GPU=(\d+/\d+)', perf) or [None, None])[1], 'cpu_use': number(r'CPU%=([0-9.]+)'),
        'gpu_use': number(r'GPU%=([0-9.]+)'), 'app_ms': (re.search(r'APP=([0-9.]+ms/[0-9.]+ms)', perf) or [None, None])[1],
        'level': number(r'level:\s*(\d+)', battery), 'temperature': number(r'temperature:\s*(\d+)', battery),
        'temperature_unit': 'tenths Celsius', 'utilization_unit': 'raw PerfStats CPU%/GPU%',
        'perf_line': perf.strip(), 'perf_pid': int(epoch[2]) if epoch else None,
        'expected_perf_pid': expected_pid, 'perf_age_seconds': age,
        'perf_fresh': fresh, 'perf_pid_matches_focus': correct_pid,
        'usable_perf': bool(fresh and correct_pid and number(r'FPS=([0-9.]+)/') is not None)}


def parse_cpu_clocks(text):
    """Two scaling_cur_freq lines in kHz -> 'small/big' MHz text; anything else gives None."""
    values = text.split()
    if len(values) != 2 or not all(v.isdecimal() for v in values):
        return None
    return '/'.join(str(round(int(v) / 1000)) for v in values)


def read_sample(s):
    """Only ordinary read calls on the supplied live Session; no discovery or wake."""
    errors = []
    generation = getattr(s, 'input_generation', None)
    def read(name, action):
        if s.closed:
            raise InterruptedError('Session ended before the next telemetry read.')
        try:
            return action()
        except Exception as exc:
            errors.append(name + ': ' + str(exc))
            return ''
    # The runtime's own dump can bring the VR runtime down when it is asked while an app is closing
    # The session already follows the app in front; its process id is enough here.
    package = getattr(s, 'observed_package', None) or getattr(s, 'active_package', None)
    if not package:
        try:
            from live_session import live_foreground
            package = live_foreground(read('focus', lambda: s.shell('dumpsys', 'activity', 'activities', timeout=4)),
                                      read('focus window', lambda: s.shell('dumpsys', 'window', timeout=4)))
        except Exception as exc:
            errors.append('focus: ' + str(exc))
            package = None
    found = read('focus pid', lambda: s.shell('pidof', package, check=False, timeout=4)).split() if package else []
    pid = int(found[0]) if found and found[0].isdecimal() else None
    focus = re.search(r'FocusApp:(\d+)\s+([A-Za-z0-9_.]+)', 'FocusApp:%d %s' % (pid, package)) if pid is not None else None
    log = read('PerfStats', lambda: s.adb_run('logcat', '-d', '-v', 'epoch', '-t', '600',
        '--pid=' + str(pid), '-s', 'PerfStats.cpp:I', timeout=4)) if pid is not None else ''
    lines = [line for line in log.splitlines() if re.search(r'\bPerfStats\.cpp\s*:\s*FPS=', line)]
    widget = getattr(s, 'home_widget', None)
    gpu = read('GPU clock', widget.read_gpu) if widget is not None else []
    clocks = read('CPU clock', lambda: s.shell('cat', '/sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq',
        '/sys/devices/system/cpu/cpufreq/policy2/scaling_cur_freq', timeout=4))
    battery = read('battery', lambda: s.shell('dumpsys', 'battery', timeout=4))
    battery_read = time.monotonic()
    device_time = read('device clock', lambda: s.shell('date', '+%s', timeout=4))
    perf_read = time.monotonic()
    row = parse_sample('=='.join(('', focus[0] if focus else '', lines[-1] if lines else '', battery, device_time)), pid)
    row.update(session=s.id, serial=s.serial, boot=s.boot, generation=generation,
        read_monotonic=perf_read, perf_read_monotonic=perf_read, battery_read_monotonic=battery_read,
        host_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), error='; '.join(errors) or None,
        battery_source_age_known=False, current_now_ma=None, current_average_ma=None,
        current_source=None,
        current_read_monotonic=None, counter_net_ma=None, counter_interval_seconds=None,
        battery_raw=battery, runtime_focus_raw=focus[0] if focus else None)
    try:
        row.update(battery=parse_battery(battery))
    except RuntimeError as exc:
        row['battery'] = None
        row['error'] = '; '.join(filter(None, [row['error'], str(exc)]))
    def integer(name):
        found = re.search(r'(?m)^\s*' + re.escape(name) + r':\s*(-?\d+)\s*$', battery)
        return int(found[1]) if found else None
    row['cpu_mhz'] = parse_cpu_clocks(clocks)
    latest = gpu[-1] if gpu else {}
    row.update(gpu_samples=gpu or [], gpu_source='Home devfreq/cur_freq' if gpu else None,
               gpu_mhz=latest['hz'] / 1e6 if latest.get('hz') is not None else None,
               gpu_busy_percent=latest.get('busy_percent'))
    row.update(charge_counter_uah=integer('Charge counter'), charge_counter_source='BatteryService',
               voltage_mv=integer('voltage'))
    row['temperature_c'] = row['temperature'] / 10 if row['temperature'] is not None else None
    if generation != getattr(s, 'input_generation', None):
        row['usable_perf'] = False
        row['error'] = '; '.join(filter(None, [row['error'], 'Foreground changed during telemetry read.']))
    return row


CSV_FIELDS = ('sample', 'host_utc', 'session', 'serial', 'boot', 'focus', 'generation', 'perf_pid',
    'expected_perf_pid', 'perf_age_seconds', 'perf_fresh', 'perf_pid_matches_focus', 'usable_perf',
    'fps', 'target', 'cpu_use', 'gpu_use', 'utilization_unit', 'levels', 'app_ms', 'level', 'temperature_c',
    'battery_state', 'external_power', 'charge_counter_uah', 'charge_counter_source', 'current_now_ma',
    'current_average_ma', 'current_source', 'counter_net_ma', 'counter_interval_seconds', 'battery_source_age_known',
    'perf_read_monotonic', 'battery_read_monotonic', 'current_read_monotonic', 'error', 'perf_line',
    'gpu_mhz', 'gpu_busy_percent', 'gpu_samples', 'cpu_mhz')


def sample_delay(started, finished, period):
    """Next future tick on this batch's grid; skip missed ticks, never catch up."""
    return period - (finished-started) % period


class SessionTelemetry:
    """One asynchronous worker/CSV on the existing session's preview lifetime."""
    def __init__(self, session, *, every=1):
        self.session, self.every = session, every
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.end = threading.Event()
        self.thread = None
        self.visible = self.csv_enabled = False
        self.latest = None
        self.remote = None
        self.battery_attempted = False
        self.battery_available = False
        self.current_source = 'binder_getProperty'
        self.csv_handle = self.csv_writer = None
        self.counter_anchor = None
        self.csv_created = False
        self.report = {'enabled': True, 'source': 'read-only existing session; no extra app/owner',
            'period_seconds': every, 'samples': 0, 'csv_file': None, 'helper_removed': True,
            'current_source': self.current_source,
            'cadence': 'batch-start target; missed ticks skipped; actual interval depends on read duration',
            'cleanup_errors': [], 'instantaneous_scope': 'signed net battery current; not wall or total headset power'}

    def start(self, *, visible=True, csv_enabled=False):
        if self.session.closed or not self.session.reserved:
            raise RuntimeError('Start a headset session before reading performance.')
        if self.thread is not None:
            return self
        self.session.report['telemetry'] = self.report
        self.session.previews.append(self)
        self.configure(visible=visible, csv_enabled=csv_enabled)
        self.thread = threading.Thread(target=self._run, name='PFDM session telemetry', daemon=True)
        self.thread.start()
        return self

    def configure(self, *, visible, csv_enabled):
        with self.lock:
            self.visible, self.csv_enabled = bool(visible), bool(csv_enabled)
        self.wake.set()

    def snapshot(self):
        with self.lock:
            return dict(self.latest) if self.latest is not None else None

    def _prepare_battery(self):
        try:
            if self.end.is_set() or self.session.closed:
                return
            from battery_properties import verify_helper
            dex = verify_helper()
            if self.end.is_set() or self.session.closed:
                return
            self.remote = '/data/local/tmp/pfdm-telemetry-' + uuid.uuid4().hex + '.dex'
            self.report.update(helper_remote=self.remote, helper_removed=False)
            self.session.adb_run('push', str(dex), self.remote, timeout=10)
            self.battery_available = True
        except Exception as exc:
            self.report['battery_helper_error'] = str(exc)

    def _read_battery(self, row):
        if self.end.is_set() or self.session.closed:
            return
        if self.current_source == 'binder_getProperty':
            from battery_properties import parse_current_parcel
            try:
                # Same four-second read budget, also finite on Android. Never
                # transaction 2 (scheduleUpdate), and never any setter.
                raw = self.session.shell('timeout', '4', 'service', 'call', 'batteryproperties', '1', 'i32', '2', timeout=4)
            except Exception as exc:
                # A transport/native timeout has no confirmed reply/ABI. Do
                # not turn uncertainty into another process or a fallback.
                self.report['binder_last_error'] = str(exc)
                row['error'] = '; '.join(filter(None, [row['error'], 'Battery current: ' + str(exc)]))
                return
            try:
                value = parse_current_parcel(raw)
            except ValueError as exc:
                self.report['binder_unavailable'] = {'error': str(exc), 'raw': raw}
                self.current_source = 'finite_Dex_fallback'
                self.report['current_source'] = self.current_source
            else:
                row.update(current_now_ma=value['value'] / 1000, current_read_monotonic=time.monotonic(),
                    current_source=self.current_source, battery_properties=value)
                return
        if not self.battery_attempted:
            self.battery_attempted = True
            self._prepare_battery()
        if not self.battery_available or self.end.is_set() or self.session.closed:
            return
        from battery_properties import parse_snapshot
        try:
            raw = self.session.shell('CLASSPATH=' + self.remote, 'app_process', '/',
                'pfdm.probe.BatteryPropertiesSnapshot', '1', '100', timeout=35)
            battery = parse_snapshot(raw)
            row.update(current_now_ma=battery['current_now_ma'],
                current_average_ma=(battery['current_average_ua'] / 1000 if battery['current_average_ua'] is not None else None),
                current_read_monotonic=time.monotonic(), current_source=self.current_source, battery_properties=battery)
            if battery['charge_counter_uah'] is not None:
                row.update(charge_counter_uah=battery['charge_counter_uah'], charge_counter_source='BatteryManager')
        except Exception as exc:
            # A finite helper that failed/expired is not launched repeatedly.
            self.battery_available = False
            self.report['battery_helper_error'] = str(exc)

    def _counter(self, row):
        battery = row.get('battery') or {}
        key = (row['boot'], row['charge_counter_source'], battery.get('external_power'))
        charge = row['charge_counter_uah']
        if charge is None:
            return
        anchor = self.counter_anchor
        if anchor is None or anchor[0] != key:
            self.counter_anchor = (key, row['read_monotonic'], charge)
        else:
            span = row['read_monotonic'] - anchor[1]
            if span >= 600:
                row.update(counter_interval_seconds=span, counter_net_ma=(charge-anchor[2])*3.6/span)

    def _csv(self, row, enabled):
        if not enabled:
            if self.csv_handle is not None:
                self.csv_handle.close()
                self.csv_handle = self.csv_writer = None
            return
        if self.csv_handle is None:
            path = self.session.output / 'telemetry.csv'
            self.csv_handle = path.open('a' if self.csv_created else 'x', newline='', encoding='utf-8')
            self.csv_writer = csv.DictWriter(self.csv_handle, CSV_FIELDS, extrasaction='ignore')
            if not self.csv_created:
                self.csv_writer.writeheader()
            self.csv_created = True
        values = dict(row, battery_state=(row.get('battery') or {}).get('state'),
            external_power=(row.get('battery') or {}).get('external_power'))
        self.csv_writer.writerow(values)
        self.csv_handle.flush()
        self.report['csv_file'] = self.csv_handle.name
        self.report.pop('csv_error', None)

    def _run(self):
        try:
            while not self.end.is_set() and not self.session.closed:
                with self.lock:
                    visible, logging = self.visible, self.csv_enabled
                if not (visible or logging):
                    self._csv({}, False)
                    self.wake.wait();self.wake.clear()
                    continue
                self.wake.clear()
                batch_started = time.monotonic()
                try:
                    row = read_sample(self.session)
                    self._read_battery(row)
                    if row['generation'] != getattr(self.session, 'input_generation', None):
                        row['usable_perf'] = False
                    elif row.get('usable_perf') and row.get('fps') is not None:
                        record_fps = getattr(self.session, 'record_observed_fps', None)
                        if record_fps is not None:
                            record_fps(row['fps'], generation=row['generation'])
                    self._counter(row)
                    self.report['samples'] += 1
                    row['sample'] = self.report['samples']
                    with self.lock:
                        self.latest = row
                    self.report['last'] = row
                    try:
                        self._csv(row, logging)
                    except Exception as exc:
                        self.report['csv_error'] = str(exc)
                except InterruptedError:
                    break
                except Exception as exc:
                    self.report['read_error'] = str(exc)
                self.wake.wait(sample_delay(batch_started, time.monotonic(), self.every));self.wake.clear()
        finally:
            try:
                self._csv({}, False)
            except Exception as exc:
                self.report['cleanup_errors'].append('CSV: ' + str(exc))
            if self.remote is not None:
                try:
                    serial = self.session.shell('getprop', 'ro.serialno', timeout=4)
                    boot = self.session.shell('settings', 'get', 'global', 'boot_count', timeout=4)
                    if serial != self.session.serial or boot != self.session.boot:
                        raise RuntimeError('Headset identity changed; helper cleanup unconfirmed.')
                    self.session.shell('rm', '-f', self.remote, timeout=4)
                    removed = self.session.shell('test', '!', '-e', self.remote, '&&', 'echo', 'REMOVED', timeout=4)
                    self.report['helper_removed'] = removed == 'REMOVED'
                    if not self.report['helper_removed']:
                        raise RuntimeError('Telemetry helper removal unconfirmed.')
                except Exception as exc:
                    self.report['cleanup_errors'].append(str(exc))
            self.report['closed'] = True

    def stop(self):
        self.end.set();self.wake.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=55)
        return bool((self.thread is None or not self.thread.is_alive()) and not self.report['cleanup_errors'])


def display_sample(row, *, generation=None, now=None):
    if row is None:
        return 'Waiting for performance readings...'
    now = time.monotonic() if now is None else now
    def number(value):
        return 'unavailable' if value is None else format(value, '.2f').rstrip('0').rstrip('.')
    extra = max(0, now-row['perf_read_monotonic'])
    fresh = row['usable_perf'] and (generation is None or generation == row['generation'])
    age = row['perf_age_seconds'] + extra if row['perf_age_seconds'] is not None else None
    valid = fresh and age is not None and -1.5 <= age <= 5
    # Plain words: the PID, the age of each reading and "raw" mean little to people.
    perf = ('App ' + number(row['fps']) + ' of ' + number(row['target']) + ' fps · VR load CPU ' + number(row['cpu_use']) +
            ', GPU ' + number(row['gpu_use'])) if valid else 'App frame rate and load not available right now'
    if row.get('cpu_mhz'):
        perf += ' · CPU clock ' + row['cpu_mhz'] + ' MHz'
    if row.get('gpu_mhz') is not None:
        perf += ' · GPU clock ' + number(row['gpu_mhz']) + ' MHz'
    battery = row.get('battery') or {}
    second = 'Battery ' + number(battery.get('percent')) + '% · ' + number(row.get('temperature_c')) + ' °C'
    current = row.get('current_now_ma')
    if current is not None:
        # Measured on the headset: on the charger, in Motion controllers mode, the charge counter fell 1248 mA on
        # average over 100 s and this reading said 991. The number is right; "using ... from the battery" alone looked wrong.
        plugged = 'on the charger, but still using ' if battery.get('external_power') else 'using '
        second += (' · charging ' + str(round(current)) + ' mA') if current > 0 else (' · ' + plugged + str(round(-current)) + ' mA from the battery')
    return perf + '\n' + second
