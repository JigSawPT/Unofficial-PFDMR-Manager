"""Limits, checks and named profiles for the Advanced settings window. Importing touches nothing.

Every value a user can choose here is one this headset accepts; values nobody has run on this headset
yet are reported by `untried`, so the window can mark them. Nothing in this module talks to a headset.
"""
import json
from pathlib import Path
import re

# Read from the headset (firmware D3_4.7.0.191): scaling_available_frequencies of both
# CPU groups and the GPU's available frequencies.
CPU_STEPS_KHZ = (691200, 960000, 1094400, 1228800, 1382400, 1516800, 1651200, 1920000, 2054400, 2208000, 2361600)
GPU_STEPS_HZ = (285000000, 317000000, 350000000, 421000000, 456000000, 492000000, 545000000, 599000000,
                640000000, 690000000, 730000000, 750000000, 788000000)
CPU_LEVELS = range(0, 5)
GPU_LEVELS = range(0, 6)
RENDER_SCALE = range(50, 101)
IMMERSION = (0, 1, 2)
BIT_RATE_MBIT = range(2, 25)
PICTURE_QUEUE = ('all', 'two', 'newest')
WIFI_MODES = ('normal', 'session', 'session_pcvr', 'always')

DEFAULTS = {'wifi': 'session_pcvr', 'pause_box_discovery': False, 'cpu_max_khz': 2361600, 'gpu_max_hz': 788000000, 'cpu_level': 4, 'gpu_level': 5,
            'render_scale': 100, 'immersion': 0, 'video_bit_rate_mbit': 8, 'picture_queue': 'two'}

# What has actually been run on this headset.
# Every CPU and GPU step was applied, read back and Default restored. 60 s sessions at 2, 4, 12, 24.
TRIED = {'cpu_max_khz': set(CPU_STEPS_KHZ), 'gpu_max_hz': set(GPU_STEPS_HZ),
         'render_scale': {100, 80, 70}, 'immersion': {0, 1, 2}, 'video_bit_rate_mbit': {2, 4, 8, 12, 16, 24},
         'picture_queue': {'all', 'two', 'newest'}, 'wifi': set(WIFI_MODES),
         'levels': {(4, 5), (1, 2), (0, 0)}}

_ALLOWED = {'wifi': WIFI_MODES, 'cpu_max_khz': CPU_STEPS_KHZ, 'gpu_max_hz': GPU_STEPS_HZ, 'cpu_level': CPU_LEVELS,
            'gpu_level': GPU_LEVELS, 'render_scale': RENDER_SCALE, 'immersion': IMMERSION,
            'video_bit_rate_mbit': BIT_RATE_MBIT, 'picture_queue': PICTURE_QUEUE}


def validate(values):
    """Return a complete, checked copy: missing keys take the default, anything else raises ValueError."""
    if not isinstance(values, dict) or set(values) - set(DEFAULTS):
        raise ValueError('Unknown advanced setting: ' + ', '.join(sorted(set(values) - set(DEFAULTS))) if isinstance(values, dict) else 'Settings must be a table.')
    result = {**DEFAULTS, **values}
    for name, value in result.items():
        if name == 'pause_box_discovery' and type(value) is bool:
            continue
        if name not in _ALLOWED or isinstance(value, bool) or value not in _ALLOWED[name]:
            raise ValueError('Value not accepted for ' + name + ': ' + repr(value))
    return result


def untried(values):
    """Names of the chosen values that have not been run on this headset yet."""
    values = validate(values)
    names = [name for name in ('wifi', 'cpu_max_khz', 'gpu_max_hz', 'render_scale', 'immersion', 'video_bit_rate_mbit', 'picture_queue')
             if values[name] not in TRIED[name]]
    if (values['cpu_level'], values['gpu_level']) not in TRIED['levels']:
        names.append('levels')
    return names


def energy_profile(values):
    """The table energy_profile.PROFILES expects for these values."""
    values = validate(values)
    profile = {name: values[name] for name in ('cpu_level', 'gpu_level', 'cpu_max_khz', 'gpu_max_hz')}
    if values['render_scale'] != 100:
        profile['render_scale'] = values['render_scale']
    return profile


def session_arguments(values):
    """Arguments for unified_mouse.py that carry the picture and Wi-Fi choices into a control session."""
    values = validate(values)
    return ['--video-bit-rate', str(values['video_bit_rate_mbit']), '--picture-queue', values['picture_queue'],
            '--wifi', 'normal' if values['wifi'] == 'normal' else 'session']


class Profiles:
    """Named sets of values in one JSON file. Names are short, plain and unique without regard to case."""

    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('profiles'), dict):
            raise ValueError('The saved profiles file is not in the expected form.')
        return {name: validate(values) for name, values in data['profiles'].items()}

    def names(self):
        return sorted(self._read(), key=str.casefold)

    def load(self, name):
        return self._read()[name]

    def save(self, name, values):
        name = name.strip()
        if not re.fullmatch(r"[\w][\w .,'()+-]{0,39}", name):
            raise ValueError('Use a name of up to 40 letters, digits and spaces.')
        profiles = {old: kept for old, kept in self._read().items() if old.casefold() != name.casefold()}
        profiles[name] = validate(values)
        self._write(profiles)
        return name

    def delete(self, name):
        profiles = self._read()
        del profiles[name]
        self._write(profiles)

    def _write(self, profiles):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'schema': 1, 'profiles': profiles}, indent=2) + '\n', encoding='utf-8')
        temporary.replace(self.path)
