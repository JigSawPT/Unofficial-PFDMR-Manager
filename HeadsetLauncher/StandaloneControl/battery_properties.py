"""Pure verifier/parser for the finite, read-only BatteryManager helper.

Importing this module never loads Java, starts a process or contacts a headset.
The Session telemetry owner provides transport and owns the helper's lifetime.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
PREFIX = 'PFDM_BATTERY_PROPERTIES1:'
JAVA_CLASS = 'pfdm.probe.BatteryPropertiesSnapshot'
DEX = 'build/battery-properties.dex'
SOURCE = 'telemetry_java/pfdm/probe/BatteryPropertiesSnapshot.java'
RECEIPT = 'build/battery-properties-receipt.json'
PINNED_FILES = (SOURCE, 'build_telemetry.py', DEX)
LONG_MIN, LONG_MAX = -(1 << 63), (1 << 63) - 1
PROPERTIES = {'charge_counter': (1, 'microampere-hours'),
              'current_now': (2, 'microamperes'),
              'current_average': (3, 'microamperes')}
_readback = None


def parse_current_parcel(raw):
    """Use the same TX1 decoder as the PC VR supervisor; only property 2."""
    global _readback
    if _readback is None:
        spec = importlib.util.spec_from_file_location('pfdm_battery_readback', HERE.parents[1] / '.tools/battery-readback.py')
        _readback = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_readback)
    return _readback.parse_battery_property(raw, 2)


def verify_helper(folder=None):
    """Verify the packaged source/builder/Dex receipt; return the existing Dex."""
    folder = Path(folder) if folder is not None else HERE
    try:
        receipt = json.loads((folder / RECEIPT).read_text(encoding='utf-8'))
        if receipt['schema'] != 1 or set(receipt['files']) != set(PINNED_FILES):
            raise ValueError('Unexpected helper receipt schema/files.')
        for name in PINNED_FILES:
            expected = receipt['files'][name]
            if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
                raise ValueError('Invalid helper hash: ' + name)
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
                raise ValueError('Helper hash differs: ' + name)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Some of the Manager's files do not match this version (battery helper: " + str(exc) + "). Reinstall the Manager, then try again.") from exc
    return folder / DEX


def _value(row):
    if row.get('api') != 'BatteryManager.getLongProperty':
        raise ValueError('Unexpected battery property API.')
    if 'error' in row or 'error_class' in row:
        if 'raw_decimal' in row:
            raise ValueError('Battery property contains both an error and a value.')
        return None
    raw = row.get('raw_decimal')
    if not isinstance(raw, str) or not re.fullmatch(r'-?\d+', raw):
        raise ValueError('Battery property requires an exact decimal string.')
    value = int(raw)
    if not LONG_MIN <= value <= LONG_MAX:
        raise ValueError('Battery property is outside signed 64-bit range.')
    sentinel = row.get('unsupported_or_unavailable_sentinel')
    if type(sentinel) is not bool or sentinel != (value == LONG_MIN):
        raise ValueError('Battery unavailable sentinel does not match its value.')
    return None if sentinel else value


def parse_snapshot(stdout):
    """Read one complete helper row; unavailable/error properties remain None.

    Unrelated OEM log lines are ignored. Multiple prefixed snapshots are refused
    rather than selecting an arbitrary sample. Decimal strings preserve all
    signed 64-bit bits through JSON; zero and negative current remain values.
    """
    lines = [line[len(PREFIX):] for line in stdout.splitlines() if line.startswith(PREFIX)]
    if len(lines) != 1:
        raise ValueError('Expected exactly one battery properties snapshot.')
    raw = json.loads(lines[0])
    if not isinstance(raw, dict) or raw.get('schema') != 1:
        raise ValueError('Unexpected battery snapshot schema.')
    if raw.get('battery_access') != 'public read-only BatteryManager.getLongProperty':
        raise ValueError('Unexpected battery snapshot source.')
    properties = raw.get('properties')
    if not isinstance(properties, list) or len(properties) != len(PROPERTIES):
        raise ValueError('Incomplete battery properties snapshot.')
    values = {}
    for row in properties:
        if not isinstance(row, dict):
            raise ValueError('Invalid battery property row.')
        name = row.get('name')
        if name not in PROPERTIES or name in values or (row.get('id'), row.get('unit')) != PROPERTIES[name]:
            raise ValueError('Unexpected or repeated battery property identity/unit.')
        values[name] = _value(row)
    if values['charge_counter'] is not None and values['charge_counter'] < 0:
        raise ValueError('Battery charge counter cannot be negative.')
    return {'charge_counter_uah': values['charge_counter'],
            'current_now_ua': values['current_now'],
            'current_now_ma': values['current_now'] / 1000 if values['current_now'] is not None else None,
            'current_average_ua': values['current_average'],
            'current_average_ma': values['current_average'] / 1000 if values['current_average'] is not None else None,
            'properties': properties, 'raw': raw,
            'source': 'BatteryManager.getLongProperty', 'read_only': True,
            'context_bootstrap': raw.get('context_bootstrap'),
            'elapsed_realtime_ns': raw.get('elapsed_realtime_ns'),
            'current_scope': 'net battery current, not total headset or wall power',
            'sign_contract': 'positive enters battery; negative leaves battery'}
