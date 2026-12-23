"""Extreme saving below 20 %; importing is inert.

A temporary layer on top of the power mode the person already chose. It is not a fourth mode. It writes six things and
gives them back: brightness 15, hands off, immersion 2 (through Home's widget), CPU 960 MHz and GPU 350 MHz (the same
round, with the keep flag), and the next mirror in Clean (a flag in the state file; the person's own choice is not
touched). Off unless the person ticks "Save more power below 20%" in Headset settings; unticking puts everything back.

What it does not use: HeadsetPower.ps1, energy_profile.apply (its owner refuses below 20 % on battery), the saved
power mode (remember_applied / power-mode-reapply.json), a written SpatialHome_ImmersiveLeve, switching the panels
off, `dumpsys vrruntimeservice_native`, adb_allowed_connection_time, the charge limit, Home's Hz and the rendering.

The rounds run under the owner's own `--layer` path (HeadsetLauncher/Mouse/owner.py): the temperature only, no wake key,
and nothing at all when the screen is not On.

Command line (used by the launcher, once a minute and when it opens and closes):
    python extreme_savings.py --action tick        # read the battery, enter or leave, finish what is pending
    python extreme_savings.py --action restore     # put everything back (the Manager opened with the file left behind)
    python extreme_savings.py --action restore --closing   # the same at close: one try each, 45 s in all
    python extreme_savings.py --action status      # read-only: the words the window shows
"""
import argparse
import contextlib
import importlib.util
import json
import re
import sys
import time

import extreme_state as state_file
from extreme_state import (BRIGHTNESS, BRIGHTNESS_KEY, CPU_KHZ, GPU_HZ, HANDS, HANDS_KEY, IMMERSION, IMMERSION_KEY, KEYS)

ENTER_BELOW, EXIT_AT = 20, 25            # percent
ENTER_MA, EXIT_MA, MAX_MA = -500, -50, 6000
MIN_GAP, MAX_GAP = 45, 900               # seconds between two readings that count
BIG_FALL_POINTS, BIG_FALL_UAH = 10, 100000
CLOSING_SECONDS = 45
# After the second click on the close button: what the round's own clean-up may still wait for (the previous profile put
# back by Home, then the owner's exit), and what the window waits before it ends the helper (ExtremeSavings.LeaveSeconds).
STOP_RETIRE_WAIT_SECONDS, STOP_OWNER_WAIT_SECONDS = 3, 5
# How long the immersion round waits for Home's answer. Straight after the limits round, Home applied
# the immersion 69 s after the widget started, and the 60 s of every other round gave it up.
IMMERSION_ANSWER_SECONDS = 100
MAX_TEMPERATURE_TENTHS = 450
MAX_TRIES = 3

SUFFIX = ' · Extreme saving'
SUFFIX_PENDING = ' · Extreme saving, pending'
TEXT_WAITING = 'Battery below 20%. Extreme saving starts if the next reading is still below 20%.'
TEXT_ON = ('Extreme saving is on. Brightness 15, hands off, immersion at maximum, CPU at 960 MHz, GPU at 350 MHz. '
           'The next mirror is Raw. Your previous values are saved and come back at 25%, or sooner on a charger that holds the battery.')
TEXT_PARTLY = 'Extreme saving is on for brightness and hands. CPU, GPU and immersion wait until Home is in front.'
TEXT_CLOSING = 'Putting the power limits back… Close again to stop waiting.'
TEXT_SECOND_CLICK = 'Close without waiting. The rest is put back the next time the Manager opens.'
TEXT_GAME_AT_CLOSE = 'Power limits and immersion stay until Home is in front. Brightness and hands are back.'
TEXT_LEFT_OPEN = 'The Manager closed while extreme saving was on. Putting the headset back.'
TEXT_RESTARTED = ('The headset restarted during extreme saving. Brightness, hands and immersion are back. '
                  'CPU and GPU came back with the restart.')
NAMES = {'brightness': 'brightness', 'hands': 'hands', 'cpu': 'CPU limit', 'gpu': 'GPU limit', 'immersion': 'immersion'}


def text_not_put_back(key):
    return ('Extreme saving could not put one setting back: ' + NAMES.get(key, str(key)) + '. '
            'It is still saved and will be tried again.')


# --- readings ---------------------------------------------------------------------------------------------------------

def screen_is_on(surfaceflinger):
    """True when the one internal display says powerMode=On."""
    modes = []
    for segment in re.split(r'(?m)(?=^(?:Virtual )?Display \d+)', surfaceflinger or ''):
        if re.match(r'Display \d+', segment) and re.search(r'(?m)^\s*connectionType=Internal\s*$', segment):
            modes.extend(re.findall(r'(?m)^\s*powerMode=(\w+)\s*$', segment))
    return modes == ['On']


def make_sample(raw, serial, boot, now):
    """One line of the minute-by-minute list: when, how full, the charge counter in µAh and what powers the headset."""
    from headset_battery import parse_battery, charging_trend
    battery = parse_battery(raw)
    temperature = re.search(r'(?m)^\s*temperature:\s*(-?\d+)\s*$', raw or '')
    source = 'pc' if battery['pc_usb'] else 'charger' if battery['external_power'] else 'battery'
    return {'at': float(now), 'serial': str(serial), 'boot': str(boot), 'percent': battery['percent'],
            'counter_uah': charging_trend(raw)['counter_uah'], 'source': source,
            'temperature_tenths': int(temperature[1]) if temperature else None}


def pair(previous, current):
    """(counts, milliamps). A reading counts when its counter exists and is above 0, the headset and boot are the same
    as the one before, and the two are 45 s to 900 s apart. It is thrown away when the percentage fell 10 points or more
    while the counter fell by less than 100 mAh (for example 55 % to 22 % with 47 mAh), or when the current passes 6 A
    (a meter once read 14 A)."""
    if previous.get('serial') != current.get('serial') or previous.get('boot') != current.get('boot'):
        return False, None
    before, after = previous.get('counter_uah'), current.get('counter_uah')
    if not before or not after or before <= 0 or after <= 0:
        return False, None
    seconds = current['at'] - previous['at']
    if not MIN_GAP <= seconds <= MAX_GAP:
        return False, None
    if previous['percent'] - current['percent'] >= BIG_FALL_POINTS and before - after < BIG_FALL_UAH:
        return False, None
    milliamps = (after - before) * 3.6 / seconds
    if abs(milliamps) > MAX_MA:
        return False, None
    return True, milliamps


def evaluate(samples, active):
    """What the readings say: {'enter': bool, 'exit': None | 'percent' | 'charger', 'waiting': bool}.

    Enter: two readings that count, both below 20 %, the current between them at -500 mA or lower (any power source).
    Leave: one reading that counts at 25 % or more; or, on a charger that is not this PC's port, two currents at -50 mA
    or higher. Between -500 and -50 the layer stays. ChargeTrend and battery-trend.json are not used."""
    result = {'enter': False, 'exit': None, 'waiting': False}
    if not samples:
        return result
    current = samples[-1]
    previous = samples[-2] if len(samples) > 1 else None
    counts, milliamps = pair(previous, current) if previous else (False, None)
    if not active:
        if current['percent'] < ENTER_BELOW:
            if counts and previous['percent'] < ENTER_BELOW and milliamps <= ENTER_MA:
                result['enter'] = True
            else:
                result['waiting'] = True
        return result
    if counts and current['percent'] >= EXIT_AT:
        result['exit'] = 'percent'
    elif counts and len(samples) > 2 and all(sample['source'] == 'charger' for sample in samples[-3:]):
        earlier_counts, earlier = pair(samples[-3], samples[-2])
        if earlier_counts and milliamps >= EXIT_MA and earlier >= EXIT_MA:
            result['exit'] = 'charger'
    return result


# --- how the headset is written -------------------------------------------------------------------------------------

_helper = []


def _runtime_helper():
    if not _helper:
        from session import ROOT
        spec = importlib.util.spec_from_file_location('extreme_runtime', ROOT / '.tools/headset-runtime.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _helper.append(module)
    return _helper[0]


@contextlib.contextmanager
def writing(s, what):
    """The capture mutex and the reservation around a plain settings write, as Headset options does. Another job
    holding the headset is a refusal with the words "in use by another session"; nothing is written then."""
    from session import write_reservation, utc
    with _runtime_helper().CaptureMutex():
        write_reservation(s.reservation, {'sessao': s.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(), 'o_que_vai_mudar': what})
        try:
            yield
        finally:
            try:
                if json.loads(s.reservation.read_text())['sessao'] == s.id:
                    s.reservation.unlink()
            except (OSError, ValueError, KeyError):
                pass


def is_busy(error):
    return any(words in str(error) for words in ('in use by another session', 'reserved by another session', 'owns the mutex'))


class Rounds:
    """The two Home rounds, each under the owner's --layer path (energy_profile's own sessions, one attempt each)."""
    def __init__(self, stop_check=None, sleep=time.sleep):
        self.stop_check, self.sleep = stop_check, sleep
        self.stopped = False

    def _classes(self):
        import energy_profile as ep

        def layered(base):
            class Layer(base):
                owner_args = ('--layer',)

                def _before_producer_stop(self):
                    # The person's stop must not cut the clean-up that follows it: the previous profile is still put back.
                    self.stop_check = None
                    return super()._before_producer_stop()
            return Layer
        return ep, layered

    def _watch_stop(self, session):
        def check():
            if self.stop_check is not None and self.stop_check():
                self.stopped = True
                session.owner_wait_seconds = STOP_OWNER_WAIT_SECONDS   # the owner is told to stop at once; no 30 s wait here
                session.retire_wait_seconds = STOP_RETIRE_WAIT_SECONDS
                return True
            return False
        session.stop_check = check

    def _stopped_before_it_starts(self):
        if self.stop_check is not None and self.stop_check():
            self.stopped = True
            from energy_profile import StopRequested
            raise StopRequested()

    def limits(self, values, *, seconds=None, retries=True):
        """CPU and GPU limits with the keep flag. Returns {'cpu': bool, 'gpu': bool}: the CPU maximum read back after the
        widget left, and Home's own line for the GPU maximum. A failure puts back what Home had at the start of the round."""
        self._stopped_before_it_starts()
        ep, layered = self._classes()
        name = '_extreme_layer'
        ep.PROFILES[name] = dict(values)
        base = layered(ep.EnergySession)

        def factory(profile):
            s = base(profile)
            self._watch_stop(s)
            if seconds is not None:
                s.apply_seconds, s.kept_seconds, s.receiver_seconds = min(60, seconds), min(20, seconds), min(150, seconds)
            return s
        try:
            waits = 0
            while True:
                try:
                    result = ep.apply_once(name, factory)
                    break
                except RuntimeError as first:
                    if self.stopped or not retries:
                        raise
                    if ep.HOME_NOT_READY in str(first) and waits < 4:
                        waits += 1
                        self.sleep(20)
                        continue
                    if 'did not confirm' not in str(first):
                        raise
                    self.sleep(20)
                    result = ep.apply_once(name, factory)
                    break
        finally:
            ep.PROFILES.pop(name, None)
        gpu = result.get('gpu') if isinstance(result.get('gpu'), dict) else {}
        return {'cpu': True, 'gpu': values['gpu_max_hz'] is not None and str(gpu.get('max_freq')) == str(values['gpu_max_hz']),
                'result': result}

    def immersion(self, level, *, seconds=None):
        self._stopped_before_it_starts()
        ep, layered = self._classes()
        base = layered(ep.HomeImmersionSession)

        def factory(wanted):
            s = base(wanted)
            self._watch_stop(s)
            s.apply_seconds = IMMERSION_ANSWER_SECONDS
            if seconds is not None:
                s.apply_seconds, s.receiver_seconds = min(IMMERSION_ANSWER_SECONDS, seconds), min(150, seconds)
            return s
        try:
            result = ep.set_immersion(level, factory=factory)
        except ep.CleanupError:
            raise                    # an unconfirmed clean-up is never a success, even when its text says "did not answer"
        except RuntimeError as error:
            # No answer in time is not yet "failed": Home may have applied it late. One reading of the value itself, no waiting.
            if self.stopped or 'did not answer' not in str(error) or self.live_immersion() != str(level):
                raise
            return {'after': level, 'read_back': True}
        return {'after': (result.get('immersion') or {}).get('after')}

    def live_immersion(self):
        """The immersion level the headset shows now (one read), or None."""
        try:
            from session import Session, ANY
            s = Session('home')
            s.firmware_policy = ANY
            return (s.shell('settings', 'get', 'system', IMMERSION_KEY) or '').strip()
        except Exception:
            return None

    def gpu_before(self):
        """Home's own reading of the GPU maximum, or None."""
        ep, layered = self._classes()
        base = layered(ep.HomeReadSession)
        read = ep.read_home(factory=lambda: base())
        found = str((read.get('gpu') or {}).get('max_freq') or '')
        return int(found) if found.isdigit() else None


# --- the layer ------------------------------------------------------------------------------------------------------

class Savings:
    def __init__(self, s, rounds, *, lock=writing, wall=time.time, mono=time.monotonic):
        self.s, self.rounds, self.lock, self.wall, self.mono = s, rounds, lock, wall, mono

    # reads
    def get(self, key):
        return (self.s.shell('settings', 'get', 'system', key) or '').strip()

    def home_in_front_and_screen_on(self):
        from live_session import live_foreground
        from recovery import focused_window_package
        from window_dump import current_windows
        try:
            activities = self.s.shell('dumpsys', 'activity', 'activities', timeout=8)
            windows = current_windows(self.s.shell('dumpsys', 'window', timeout=8))
            # Control routes secondary displays through Home. Starting a widget there would
            # take focus from the actual window (including Steam Link's PC picker).
            front = focused_window_package(activities, windows) or live_foreground(activities, windows)
            on = screen_is_on(self.s.shell('dumpsys', 'SurfaceFlinger', '--displays', timeout=8))
        except Exception:
            return False
        return on and front in ('com.yvr.spatialhome', 'com.yvr.main')

    def read_cpu_before(self):
        """{'max_khz', 'cpu_level', 'gpu_level', 'gpu_max_hz'} for what the headset runs now, or None.

        The GPU maximum comes from the table when the CPU maximum matches exactly one of Default, Eco or Ultra eco; else
        a Home read (screen On, Home in front). Without it the GPU is not written (gpu_max_hz stays 'unknown')."""
        import energy_profile as ep
        cpu = ep.read_cpu(self.s)
        maxima = {cpu['policy0']['max_khz'], cpu['policy2']['max_khz']}
        if len(maxima) != 1:
            return None
        khz = maxima.pop()
        levels = ep.read_levels(self.s)
        names = ep.matching_profiles(cpu, levels if levels and levels.get('recent') else None)
        if len(names) == 1:
            table = ep.PROFILES[names[0]]
            return {'max_khz': khz, 'cpu_level': table['cpu_level'], 'gpu_level': table['gpu_level'], 'gpu_max_hz': table['gpu_max_hz']}
        if not levels or not levels.get('recent'):
            return None
        gpu = 'unknown'
        if self.home_in_front_and_screen_on():
            try:
                gpu = self.rounds.gpu_before() or 'unknown'
            except Exception:
                gpu = 'unknown'
        return {'max_khz': khz, 'cpu_level': levels['cpu'], 'gpu_level': levels['gpu'], 'gpu_max_hz': gpu}

    # state
    def new_state(self, serial, boot):
        before = {}
        brightness = self.get(BRIGHTNESS_KEY)
        if not brightness.isdecimal():
            return None             # brightness unreadable: no file, nothing written
        # A value that already is the layer's own is not written and not given back (it is nobody's change).
        if brightness != BRIGHTNESS:
            before['brightness'] = brightness
        hands = self.get(HANDS_KEY)
        if hands in ('0', '1') and hands != HANDS:
            before['hands'] = hands
        immersion = self.get(IMMERSION_KEY)
        if immersion in ('0', '1') and int(immersion) != IMMERSION:
            before['immersion'] = immersion
        try:
            cpu = self.read_cpu_before()
        except Exception:
            cpu = None
        if cpu and cpu['max_khz'] != CPU_KHZ:
            before['cpu'] = cpu
        return {'schema': 1, 'serial': str(serial), 'boot': str(boot), 'started': self.wall(), 'phase': 'entering',
                'before': before, 'confirmed': [], 'mirror': True}

    @staticmethod
    def pending(state):
        before = state['before']
        want = ['brightness'] if 'brightness' in before else []
        want += ['hands'] if 'hands' in before else []
        if 'cpu' in before:
            want += ['cpu']
            if isinstance(before['cpu'].get('gpu_max_hz'), int):
                want += ['gpu']
        want += ['immersion'] if 'immersion' in before else []
        return [key for key in want if key not in state['confirmed']]

    # entering
    def enter(self, serial, boot):
        """Brightness and hands now; the limits and the immersion as soon as Home is in front with the screen On.
        Returns the state, or None when nothing was started."""
        state = self.new_state(serial, boot)
        if state is None:
            return None
        state_file.save(state)       # before the first write on the headset
        try:
            matched = self.write_settings(state)
        except Exception as error:
            if not is_busy(error):
                raise
            matched = True
        if not matched:
            # A reading back that fails: what the file lists as confirmed is given back, and the file goes once each key matches.
            self.restore(state, settings_only=True)
            return state_file.load()
        self.apply_pending(state)
        state['phase'] = 'on'
        state_file.save(state)
        return state

    @staticmethod
    def mark_attempted(state, *keys):
        """The file says a write is about to be made: a value that was put and
        not confirmed (the reading back failed, the adb link dropped, the process died after the widget applied it)
        can then still be given back, if what the headset has now is the layer's own value."""
        attempted = state.setdefault('attempted', [])
        added = [key for key in keys if key not in attempted]
        if added:
            attempted.extend(added)
            state_file.save(state)

    def write_settings(self, state):
        """Brightness 15 and hands 0, each confirmed by reading it back."""
        todo = [key for key in ('brightness', 'hands') if key in state['before'] and key not in state['confirmed']]
        if not todo:
            return True
        with self.lock(self.s, 'Extreme saving: brightness and hands'):
            for key in todo:
                name, value = (BRIGHTNESS_KEY, BRIGHTNESS) if key == 'brightness' else (HANDS_KEY, HANDS)
                self.mark_attempted(state, key)
                self.s.shell('settings', 'put', 'system', name, value)
                if self.get(name) != value:
                    return False        # the reading back failed: the caller gives back what was confirmed
                state['confirmed'].append(key)
                state_file.save(state)
        return True

    def apply_pending(self, state, *, seconds=None):
        """The limits and then the immersion, when Home is in front and the screen is On. One try when `seconds` is given."""
        todo = [key for key in self.pending(state) if key in ('cpu', 'gpu', 'immersion')]
        if todo and not self.home_in_front_and_screen_on():
            # The condition changed (Home left the front or the screen went dark): the tries start again when it is back.
            if state.get('limit_tries') or state.get('immersion_tries'):
                state['limit_tries'] = state['immersion_tries'] = 0
                state_file.save(state)
            return
        # A round that keeps not confirming is not asked every minute for ever: three tries, then it stays pending.
        if 'cpu' in todo or 'gpu' in todo:
            todo = [key for key in todo if key == 'immersion' or state.get('limit_tries', 0) < MAX_TRIES]
        if 'immersion' in todo and state.get('immersion_tries', 0) >= MAX_TRIES:
            todo.remove('immersion')
        if not todo:
            return
        started = self.mono()

        def left():
            return None if seconds is None else max(0.0, seconds - (self.mono() - started))
        retries = seconds is None
        if 'cpu' in todo or 'gpu' in todo:
            if left() == 0:
                return
            cpu = state['before'].get('cpu')
            gpu_known = bool(cpu) and isinstance(cpu.get('gpu_max_hz'), int)
            # Without the GPU's previous maximum the GPU is not written (design): the round carries the CPU alone.
            values = {'cpu_level': 0, 'gpu_level': 0 if gpu_known else None, 'cpu_max_khz': CPU_KHZ, 'gpu_max_hz': GPU_HZ if gpu_known else None}
            if cpu and ('cpu' in todo or 'gpu' in todo):
                self.mark_attempted(state, 'cpu', *(['gpu'] if gpu_known else []))
                state['limit_tries'] = state.get('limit_tries', 0) + 1
                state_file.save(state)
                try:
                    done = self.rounds.limits(values, seconds=left(), retries=retries)
                except Exception as error:
                    state['last_error'] = str(error)[:300]
                    state_file.save(state)
                    return
                for key in ('cpu', 'gpu'):
                    if done[key] and key not in state['confirmed']:
                        state['confirmed'].append(key)
                state_file.save(state)
                if not done['cpu']:
                    return
        if 'immersion' in todo and (left() is None or left() > 0):
            self.mark_attempted(state, 'immersion')
            state['immersion_tries'] = state.get('immersion_tries', 0) + 1
            state_file.save(state)
            try:
                after = self.rounds.immersion(IMMERSION, seconds=left())['after']
            except Exception as error:
                state['last_error'] = str(error)[:300]
                state_file.save(state)
                return
            if after == IMMERSION:
                state['confirmed'].append('immersion')
                state_file.save(state)

    # leaving
    def restore(self, state, *, closing=False, restarted=False, settings_only=False):
        """Give back every confirmed value that still is the layer's own. Returns {'left': [keys], 'game': bool}.
        A value the person changed meanwhile is theirs and is left (the key is dropped); a failed reading keeps its key.
        At close: brightness and hands first, then one try for the limits and one for the immersion in 45 s in all."""
        started = self.mono()
        before = state['before']
        # What the layer owns: the confirmed values and the ones it was about to write (the file said so before the write).
        # An attempted value counts only while the headset still shows the layer's own value; any other is the person's.
        confirmed = [key for key in KEYS if key in state['confirmed'] or key in state.get('attempted', [])]
        owned = list(confirmed)
        if restarted:
            confirmed = [key for key in confirmed if key not in ('cpu', 'gpu')]   # they came back with the restart
        left = []
        try:
            with self.lock(self.s, 'Extreme saving: putting brightness and hands back'):
                for key, name, ours in (('brightness', BRIGHTNESS_KEY, BRIGHTNESS), ('hands', HANDS_KEY, HANDS)):
                    if key not in confirmed:
                        continue
                    live = self.get(name)
                    if live == ours:
                        self.s.shell('settings', 'put', 'system', name, before[key])
                        if self.get(name) != before[key]:
                            left.append(key)
                            continue
                    confirmed.remove(key)
        except Exception as error:
            if not is_busy(error):
                raise
            left += [key for key in ('brightness', 'hands') if key in confirmed and key not in left]
        game = False
        widget = [key for key in ('cpu', 'gpu', 'immersion') if key in confirmed]
        left = [key for key in left if key in confirmed]
        if settings_only:
            # Out of the temperature range (or a failed reading back): only brightness and hands go back; what is not
            # confirmed is not asked for again. The limits and the immersion wait for the next minute.
            for key in ('brightness', 'hands'):
                if key not in confirmed:
                    state['before'].pop(key, None)
            widget = []
        if widget:
            if self.home_in_front_and_screen_on():
                seconds = (CLOSING_SECONDS if closing else None)
                retries = not closing
                limits_done = True
                if 'cpu' in widget or 'gpu' in widget:
                    limits_done = self._put_limits_back(state, confirmed, left, seconds, started, retries)
                if 'immersion' in widget and limits_done:
                    self._put_immersion_back(state, confirmed, left, seconds, started)
            else:
                game = True
        # What is still confirmed is still the layer's and still has to go back; the rest is done or the person's.
        remaining = [key for key in KEYS if key in confirmed]
        state['attempted'] = [key for key in state.get('attempted', []) if key in remaining]
        # A key that is done or that the person changed leaves the file's plan too: whoever
        # changes a value wins, and the minute must not write ours over it again.
        for key in KEYS:
            if key in remaining or key not in owned + (['cpu', 'gpu'] if restarted else []):
                continue
            if key in ('brightness', 'hands', 'immersion'):
                before.pop(key, None)
            elif key in ('cpu', 'gpu') and 'cpu' not in remaining and 'gpu' not in remaining:
                # The two limits share a profile. A GPU retry still needs the original levels and caps.
                before.pop('cpu', None)
        if remaining:
            state['confirmed'] = remaining
            if not settings_only:
                state['phase'] = 'restoring'
            if restarted:
                state['restarted'] = True
            state_file.save(state)
        else:
            state_file.drop()
        return {'left': remaining, 'game': game}

    def _remaining(self, seconds, started):
        return None if seconds is None else max(0.0, seconds - (self.mono() - started))

    def _put_limits_back(self, state, confirmed, left, seconds, started, retries):
        import energy_profile as ep
        cpu = state['before'].get('cpu') or {}
        try:
            live = ep.read_cpu(self.s)
        except Exception:
            return False
        expected = CPU_KHZ if 'cpu' in confirmed else cpu.get('max_khz')
        if expected is not None and any(live[policy]['max_khz'] != expected for policy in ('policy0', 'policy2')):
            # The person changed it: their value stays. (With the CPU already back and only the GPU left, the round is asked again.)
            for key in ('cpu', 'gpu'):
                if key in confirmed:
                    confirmed.remove(key)
            return True
        if cpu.get('cpu_level') is None or cpu.get('max_khz') is None:
            # Nothing was saved to give back (a damaged file): the keys cannot wait for ever in "restoring".
            state['last_error'] = 'The previous CPU limit was not saved.'
            for key in ('cpu', 'gpu'):
                if key in confirmed:
                    confirmed.remove(key)
            return True
        if self._remaining(seconds, started) == 0:
            return False
        gpu_known = isinstance(cpu.get('gpu_max_hz'), int) and cpu.get('gpu_level') is not None
        try:
            done = self.rounds.limits({'cpu_level': cpu['cpu_level'], 'gpu_level': cpu['gpu_level'] if gpu_known else None,
                                       'cpu_max_khz': cpu['max_khz'], 'gpu_max_hz': cpu['gpu_max_hz'] if gpu_known else None},
                                      seconds=self._remaining(seconds, started), retries=retries)
        except Exception as error:
            state['last_error'] = str(error)[:300]
            return False
        # Each key goes only when the round confirmed it: the GPU maximum is Home's own
        # line, so a round that did not read it back leaves the GPU key to be tried again.
        if done.get('cpu') and 'cpu' in confirmed:
            confirmed.remove('cpu')
        if (done.get('gpu') or not gpu_known) and 'gpu' in confirmed:
            confirmed.remove('gpu')
        return 'gpu' not in confirmed

    def _put_immersion_back(self, state, confirmed, left, seconds, started):
        if self.get(IMMERSION_KEY) != str(IMMERSION):
            confirmed.remove('immersion')       # the person's own value now
            return
        if self._remaining(seconds, started) == 0:
            return
        try:
            after = self.rounds.immersion(int(state['before']['immersion']), seconds=self._remaining(seconds, started))['after']
        except Exception as error:
            state['last_error'] = str(error)[:300]
            return
        if after == int(state['before']['immersion']):
            confirmed.remove('immersion')


# --- the words and the minute ----------------------------------------------------------------------------------------

def describe(state, samples=None):
    """{'suffix', 'detail'} for what is true now."""
    if state:
        pending = Savings.pending(state)
        widget_pending = [key for key in pending if key in ('cpu', 'gpu', 'immersion')]
        if state.get('phase') == 'restoring':
            left = [key for key in KEYS if key in state['confirmed']]
            return {'suffix': SUFFIX_PENDING,
                    'detail': text_not_put_back(left[0]) if left and left[0] in ('brightness', 'hands') else TEXT_GAME_AT_CLOSE}
        if pending:
            return {'suffix': SUFFIX_PENDING if widget_pending else SUFFIX, 'detail': TEXT_PARTLY}
        return {'suffix': SUFFIX, 'detail': TEXT_ON}
    if samples and samples[-1]['percent'] < ENTER_BELOW:
        return {'suffix': '', 'detail': TEXT_WAITING}
    return {'suffix': '', 'detail': ''}


def keep_samples(samples):
    return samples[-8:]


def tick(s, savings, *, enabled, wall=time.time, samples_file=None):
    """The minute. Reads the battery, keeps the list, enters or leaves, finishes what is pending. Writes nothing while
    another job holds the headset. Returns {'state', 'suffix', 'detail', 'mirror'}."""
    from session import headset_reserved
    state = state_file.load()
    if not enabled and not state:
        _drop_samples(samples_file)
        return {'state': 'off', 'suffix': '', 'detail': '', 'mirror': False}
    identity = s.identity()
    serial, boot = str(identity['serial']), str(identity['boot'])
    if headset_reserved(s):
        return dict(describe(state), state='busy', mirror=bool(state and state.get('mirror')))
    raw = s.shell('dumpsys', 'battery', timeout=8)
    sample = make_sample(raw, serial, boot, wall())
    samples = _load_samples(samples_file)
    samples = keep_samples(samples + [sample])
    _save_samples(samples, samples_file)
    if state and state.get('serial') != serial:
        # Another headset's file: it is kept for that headset. Nothing is entered or
        # given back here, and the next opening with that headset puts its values back.
        return {'state': 'foreign', 'suffix': '', 'detail': '', 'mirror': False}
    restarted = bool(state and state.get('boot') != boot)
    if state and (restarted or not enabled):
        savings.restore(state, restarted=restarted)
        after = state_file.load()
        words = describe(after)
        return {'state': 'restoring' if after else 'restored', 'suffix': words['suffix'],
                'detail': words['detail'] if after else TEXT_RESTARTED if restarted else '', 'mirror': bool(after and after.get('mirror'))}
    verdict = evaluate(samples, active=bool(state))
    temperature = sample.get('temperature_tenths')
    in_range = temperature is not None and 0 <= temperature < MAX_TEMPERATURE_TENTHS
    if state:
        if verdict['exit'] and state.get('phase') != 'restoring':
            state['phase'] = 'restoring'
            state_file.save(state)
        if state.get('phase') == 'restoring':
            # Giving back goes on until the file is gone, whatever the battery does meanwhile (a fall below 20 % again
            # does not start a second layer over a half-restored one); out of the temperature range only the settings.
            savings.restore(state, settings_only=not in_range)
            state = state_file.load()
        elif in_range:
            try:
                savings.write_settings(state)          # brightness and hands that were held back (another job had the headset)
            except Exception as error:
                if not is_busy(error):
                    raise
            savings.apply_pending(state)
            state = state_file.load()
        else:
            # Too hot or too cold: brightness and hands go back at once; the limits and the immersion wait.
            savings.restore(state, settings_only=True)
            state = state_file.load()
    elif verdict['enter'] and in_range:
        state = savings.enter(serial, boot)
    return dict(describe(state, samples), state='on' if state else 'off', mirror=bool(state and state.get('mirror')))


def _load_samples(file=None):
    import state_files
    try:
        data = json.loads(state_files.read_text(file or state_files.path(state_file.SAMPLES), 'utf-8-sig'))
    except (OSError, ValueError):
        return []
    return [row for row in data if isinstance(row, dict) and {'at', 'serial', 'boot', 'percent', 'source'} <= set(row)] if isinstance(data, list) else []


def _save_samples(samples, file=None):
    import state_files
    import os
    import uuid
    file = file or state_files.path(state_file.SAMPLES)
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(samples), encoding='utf-8')
        state_files.replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)


def _drop_samples(file=None):
    import state_files
    (file or state_files.path(state_file.SAMPLES)).unlink(missing_ok=True)


# --- command line ---------------------------------------------------------------------------------------------------

def status():
    """Read-only: what the window shows. No headset is touched."""
    state = state_file.load()
    samples = _load_samples()
    return dict(describe(state, samples), state='on' if state else 'off', mirror=bool(state and state.get('mirror')))


def restore_now(s, savings, *, closing=False):
    state = state_file.load()
    if not state:
        return {'state': 'off', 'suffix': '', 'detail': '', 'mirror': False}
    identity = s.identity()
    if state.get('serial') != str(identity['serial']):
        return {'state': 'foreign', 'suffix': '', 'detail': '', 'mirror': False}
    restarted = state.get('boot') != str(identity['boot'])
    result = savings.restore(state, closing=closing, restarted=restarted)
    after = state_file.load()
    if after:
        detail = TEXT_GAME_AT_CLOSE if result['game'] else describe(after)['detail']
        return {'state': 'restoring', 'suffix': SUFFIX_PENDING, 'detail': detail, 'mirror': bool(after.get('mirror'))}
    return {'state': 'restored', 'suffix': '', 'detail': TEXT_RESTARTED if restarted else '', 'mirror': False}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', choices=['tick', 'restore', 'status'], required=True)
    parser.add_argument('--closing', action='store_true', help='With restore: one try each, 45 s in all, and the stop file ends the wait.')
    args = parser.parse_args(argv)
    try:
        if args.action == 'status':
            print(json.dumps({'success': True, 'result': status()}))
            return 0
        from session import Session, ANY
        import state_files
        s = Session('home')
        s.firmware_policy = ANY
        stop_file = state_files.path(state_file.STOP)
        # The window deletes the stop file before it starts each helper, and writes it on the second click at close.
        rounds = Rounds(stop_check=stop_file.exists)
        savings = Savings(s, rounds)
        if args.action == 'tick':
            import session_options
            result = tick(s, savings, enabled=bool(session_options.load().get('extreme_savings', False)))
        else:
            result = restore_now(s, savings, closing=args.closing)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
