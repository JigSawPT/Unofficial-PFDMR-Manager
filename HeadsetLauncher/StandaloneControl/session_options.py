"""Saved choices for Manager sessions on this PC. Importing is inert and never talks to the headset.

Command line (used by Headset options):
    python session_options.py --action status
    python session_options.py --action set --values "{\"keep_apps_running\":true}"
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / 'state' / 'session-options.json'

BOOL_KEYS = ('keep_apps_running', 'pause_on_take_off', 'pass_eye_blinks', 'steady_resting_view', 'recover_lost_tracking', 'extreme_savings')
BUTTON_PRESS_MODES = ('auto', 'short', 'long')
LEVEL_VIEW_MODES = ('off', 'fixed', 'follow_head')
LEVEL_VIEW_STEPS = (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0)

DEFAULTS = {
    'keep_apps_running': True,
    'pause_on_take_off': False,
    'pass_eye_blinks': False,
    'steady_resting_view': True,
    'recover_lost_tracking': True,  # Lost Tracking is a stuck tracker, fixed by turning it off and on
    'extreme_savings': False,  # Off unless the person ticks "Save more power below 20%"
    'button_press': 'auto',
    'level_view_mode': 'off',
    'level_view_degrees': 0.0,
}


def snap_level_degrees(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not -2.000001 <= value <= 2.000001:
        return None
    val = round(float(value) * 2.0) * 0.5
    if abs(float(value) - val) < 1e-6:
        return 0.0 if val == 0.0 else val
    return None


def normalize(values):
    """Return a complete validated copy, substituting defaults for missing keys."""
    if not isinstance(values, dict):
        return dict(DEFAULTS)
    result = dict(DEFAULTS)
    for key in BOOL_KEYS:
        if key in values and isinstance(values[key], bool):
            result[key] = values[key]
    if values.get('button_press') in BUTTON_PRESS_MODES:
        result['button_press'] = values['button_press']
    if values.get('level_view_mode') in LEVEL_VIEW_MODES:
        result['level_view_mode'] = values['level_view_mode']
    snapped = snap_level_degrees(values.get('level_view_degrees'))
    if snapped is not None:
        result['level_view_degrees'] = snapped
    return result


def validate_patch(patch):
    """Validate an explicit update dictionary from the UI or CLI."""
    if not isinstance(patch, dict):
        raise ValueError('Session options must be a JSON object.')
    unknown = sorted(set(patch) - set(DEFAULTS))
    if unknown:
        raise ValueError('Unknown session option: ' + ', '.join(unknown))
    cleaned = {}
    for key, value in patch.items():
        if key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise ValueError(f'Boolean value required for {key}.')
            cleaned[key] = value
        elif key == 'button_press':
            if value not in BUTTON_PRESS_MODES:
                raise ValueError(f'Invalid button_press mode: {value!r}')
            cleaned[key] = value
        elif key == 'level_view_mode':
            if value not in LEVEL_VIEW_MODES:
                raise ValueError(f'Invalid level_view_mode: {value!r}')
            cleaned[key] = value
        elif key == 'level_view_degrees':
            snapped = snap_level_degrees(value)
            if snapped is None:
                raise ValueError(f'level_view_degrees must be -2.0..+2.0 in 0.5 steps, got {value!r}')
            cleaned[key] = snapped
    return cleaned


def load_or_none(path=None):
    """Load saved options, returning defaults if the file does not exist yet, or None if unreadable or damaged."""
    target = STATE if path is None else path
    try:
        text = Path(target).read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        return normalize({})
    except (OSError, UnicodeError):
        return None
    try:
        raw = json.loads(text)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    if not isinstance(raw.get('recover_lost_tracking', True), bool):
        return None
    return normalize(raw)


def load(path=None):
    loaded = load_or_none(path)
    return dict(DEFAULTS, recover_lost_tracking=False) if loaded is None else loaded


_REAL_LOAD = load


def save(values, path=STATE):
    checked = normalize(values)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {'schema': 1, **checked}
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    temporary.replace(target)
    return checked


def update(patch, path=STATE):
    cleaned = validate_patch(patch)
    current = load(path)
    current.update(cleaned)
    return save(current, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=('status', 'set'), required=True)
    parser.add_argument('--values', default='{}')
    parser.add_argument('--file', type=Path, default=STATE)
    args = parser.parse_args(argv)
    try:
        if args.action == 'status':
            result = load(args.file)
        else:
            result = update(json.loads(args.values), args.file)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as error:
        print(json.dumps({'success': False, 'error': str(error)}))
        return 1


if __name__ == '__main__':
    sys.exit(main())
