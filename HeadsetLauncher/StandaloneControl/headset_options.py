"""Read and change a short list of headset settings from the launcher; importing is inert.

For the seven stored options, a system service reported the change, not only the setting.
The normal volume keys were measured with AudioService reporting 0 -> 1 -> 0. Volume changes
borrow the normal owner's wake/restore cycle and confirm the active media-volume index. Reads never wake it.

Command line (used by the launcher):
    python headset_options.py --action read
    python headset_options.py --action apply --values "{\"brightness\": 180}"
    python headset_options.py --action volume-up
"""
import argparse
from contextlib import redirect_stdout
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from types import SimpleNamespace
from session import ROOT, Session, utc, write_reservation

# name -> (settings key, lowest, highest, allowed values or None)
OPTIONS = {
    'position_tracking': ('vr_tracking_enabled', 0, 1, (0, 1)),
    'brightness': ('screen_brightness', 1, 255, None),
    'screen_off_ms': ('screen_off_timeout', 15000, 600000, (15000, 30000, 60000, 120000, 300000, 600000)),
    # YvrRuntimeService (services.jar): seconds asleep before automatic power-off. D3 default is 21600 (6 h); <= 0 (-1) disables it.
    'sleep_shutdown_s': ('sleep_timeout_shutdown', -1, 86400, (-1, 1800, 3600, 7200, 21600, 43200, 86400)),
    'charge_limit': ('yvr_battery_plugin_limit', 50, 100, None),
    'fov_indicator': ('xr_fov_indicator_enabled', 0, 1, None),
    'boundary': ('vr_boundary_enabled', 0, 1, None),
    'motion_compensation': ('xr_motion_compensation_state', 0, 1, None),
    'low_light_quality': ('xr_low_light_quality_enabled', 0, 1, None),
}
# Android's 'Disable adb authorization timeout'. Unset, a PC that no USB connection renewed for 7 days is dropped at
# the next restart; Wi-Fi connections do not renew it (the stored last connection does not move during Wi-Fi use).
# 0 keeps authorised PCs for good. Shown as one checkbox: 1 = no expiry, 0 = Android's own time.
AUTHORISATION = 'adb_allowed_connection_time'
# How long a read looks for the headset on Wi-Fi before saying it is not answering (the window promises 30 s in all).
READ_WIFI_WAIT_SECONDS = 18


def power_key(s, key, origin, reason, **options):
    """The wake or sleep key, then one line in the power-key journal; a missing journal never holds it back."""
    try:
        import power_keys
    except Exception:
        return s.shell('input', 'keyevent', key, **options)
    return power_keys.send(s.shell, key, origin=origin, reason=reason, serial=getattr(s, 'serial', None),
                           boot=getattr(s, 'boot', None), **options)


def keep_authorised(s):
    text = s.shell('settings', 'get', 'global', AUTHORISATION).strip()
    if text == '0':
        return 1
    if text == 'null' or text.lstrip('-').isdigit():
        return 0
    # An empty or garbled reply is not "off": treating it as off could later delete the setting.
    raise RuntimeError('Could not read keep_authorised from the headset (got ' + repr(text[:40]) + ').')


def set_keep_authorised(s, value):
    if value:
        s.shell('settings', 'put', 'global', AUTHORISATION, '0')
    else:
        # Back to Android's own time: the preference absent, not a number of ours.
        s.shell('settings', 'delete', 'global', AUTHORISATION)
    now = s.shell('settings', 'get', 'global', AUTHORISATION).strip()
    if now != ('0' if value else 'null'):
        raise RuntimeError('The headset did not keep the new value for keep_authorised; it reads ' + now + '.')


def checked(name, value):
    if name == 'keep_authorised':
        if isinstance(value, bool) or value not in (0, 1):
            raise ValueError('Value out of range for keep_authorised.')
        return AUTHORISATION, value
    if name not in OPTIONS:
        raise ValueError('Unknown headset option: ' + str(name))
    key, lowest, highest, allowed = OPTIONS[name]
    if isinstance(value, bool) or not isinstance(value, int) or not lowest <= value <= highest or (allowed and value not in allowed):
        raise ValueError('Value out of range for ' + name + '.')
    return key, value


def read(s):
    values = {}
    for name, (key, *_rest) in OPTIONS.items():
        text = s.shell('settings', 'get', 'system', key).strip()
        value = int(text) if text.lstrip('-').isdigit() else None
        if name == 'sleep_shutdown_s':
            if value is None:
                value = 21600
            elif value in (6, 12, 24):
                value *= 3600
            elif value <= 0 or value > 86400:
                # Android's "never" is -1 here, but a headset set to Never can also hold 2147483647.
                value = -1
        values[name] = value
    values['keep_authorised'] = keep_authorised(s)
    return values


ACTIVE_SHUTDOWN_ALARM_RE = re.compile(
    r'RTC_WAKEUP #\d+:\s*Alarm\{[^\n]+\}\r?\n\s*tag=\*walarm\*:com\.android\.internal\.intent\.action\.REQUEST_SHUTDOWN'
)


def count_active_shutdown_alarms(alarm_dump):
    """Count actively scheduled AlarmManager REQUEST_SHUTDOWN entries (ignoring Reason=alarm_cancelled history)."""
    return len(ACTIVE_SHUTDOWN_ALARM_RE.findall(alarm_dump or ''))


def read_active_shutdown_alarms(s):
    return count_active_shutdown_alarms(s.shell('dumpsys', 'alarm', timeout=20))


def _refresh_shutdown_alarm_if_asleep(s):
    """YvrRuntimeService updates its in-memory timer on change, but cancels/re-arms the AlarmManager entry on SCREEN_ON/OFF."""
    woken = False
    error = None
    try:
        power = s.shell('dumpsys', 'power')
        if 'mWakefulness=Asleep' in power or 'mWakefulness=Dozing' in power:
            power_key(s, 'KEYCODE_WAKEUP', 'Headset options: auto shutdown', 'wake briefly so the shutdown timer is armed again')
            time.sleep(.4)
            power_key(s, 'KEYCODE_SLEEP', 'Headset options: auto shutdown', 'back to sleep after arming the shutdown timer')
            woken = True
    except Exception as exc:
        error = str(exc)[:200]
    active_alarms = None
    try:
        active_alarms = read_active_shutdown_alarms(s)
    except Exception as exc:
        if error is None:
            error = str(exc)[:200]
    return {'woken': woken, 'active_alarms': active_alarms, 'error': error}


def apply(s, wanted):
    """Change only the options whose value differs, one at a time, and confirm each by reading it back."""
    requests = [(name,) + checked(name, value) for name, value in wanted.items()]
    before = read(s)
    changed = {}
    try:
        shutdown_alarm = _write(s, requests, before, changed)
    except Exception as exc:
        if not changed:
            raise
        # The ones before it are already on the headset: a person told "not applied" would believe nothing changed.
        raise RuntimeError(PARTLY + ', '.join(WORDS.get(name, name.replace('_', ' ')) for name in changed) + '. ' + str(exc)) from exc
    out = {'changed': changed, 'values': read(s)}
    if shutdown_alarm is not None:
        out['shutdown_alarm'] = shutdown_alarm
    return out


PARTLY = 'Only part was applied: '
WORDS = {'screen_off_ms': 'screen off time', 'sleep_shutdown_s': 'shut down in sleep', 'fov_indicator': 'field of view indicator',
         'position_tracking': 'tracking', 'keep_authorised': 'keep this PC allowed'}


def _write(s, requests, before, changed):
    shutdown_alarm = None
    for name, key, value in requests:
        if before.get(name) == value:
            continue
        if name == 'keep_authorised':
            set_keep_authorised(s, value)
            changed[name] = {'before': before.get(name), 'after': value}
            continue
        s.shell('settings', 'put', 'system', key, str(value))
        now = s.shell('settings', 'get', 'system', key).strip()
        if now != str(value):
            raise RuntimeError('The headset did not keep the new value for ' + name + '; it reads ' + now + '.')
        if name == 'sleep_shutdown_s':
            shutdown_alarm = _refresh_shutdown_alarm_if_asleep(s)
        changed[name] = {'before': before.get(name), 'after': value}
    return shutdown_alarm


SYNC_FAILED_TEXT = ("The headset now has the new value, but the Manager's own copy of this choice could not be saved. "
                    'Manager functions and fixes may still show the old one.')


def record_keep_authorised(result, wanted):
    """After the window's Apply: 'Keep this PC allowed' is one choice in two boxes, so what the headset confirmed is also
    written where the other box reads it. A copy that cannot be saved is said in the reply, not hidden."""
    if 'keep_authorised' not in wanted or (result.get('values') or {}).get('keep_authorised') != wanted['keep_authorised']:
        return
    try:
        import companion
        companion.record_confirmed(bool(wanted['keep_authorised']))
    except Exception:
        result['companion_sync_error'] = SYNC_FAILED_TEXT


def read_volume(s):
    """Read the active media-volume index from AudioService, not a stored route preference."""
    text = s.shell('cmd', 'media_session', 'volume', '--stream', '3', '--get')
    matches = re.findall(r'(?m)^\[V\]\s+volume is (\d+) in range \[(\d+)\.\.(\d+)\]\s*$', text)
    if len(matches) != 1:
        raise RuntimeError('The headset did not report one media-volume value and range.')
    value, minimum, maximum = map(int, matches[0])
    if not minimum <= value <= maximum or minimum == maximum:
        raise RuntimeError('The headset reported an invalid media-volume range.')
    return {'available': True, 'value': value, 'minimum': minimum, 'maximum': maximum, 'stream': 3}


def volume_status(s):
    # An unavailable AudioService must not hide the seven independently readable settings.
    try:
        return read_volume(s)
    except Exception as exc:
        return {'available': False, 'error': str(exc)}


def adjust_volume(s, direction):
    """One normal volume key, then read back its effect. Never set a stored volume or retry a key."""
    if direction not in ('up', 'down'):
        raise ValueError('Unknown volume direction.')
    before = read_volume(s)
    target = before['value'] + (1 if direction == 'up' else -1)
    if not before['minimum'] <= target <= before['maximum']:
        return {**before, 'before': before['value'], 'changed': False, 'key_sent': False}
    # Measured key 24 -> AudioService 0/15 to 1/15, and key 25 -> 0/15 again.
    # cmd media_session --set was accepted without effect and is deliberately not used.
    s.shell('input', 'keyevent', '24' if direction == 'up' else '25')
    time.sleep(.5)
    after = read_volume(s)
    if (after['minimum'], after['maximum'], after['value']) != (before['minimum'], before['maximum'], target):
        raise RuntimeError('The volume key was sent, but media volume reads ' + str(after['value']) +
                           ' instead of ' + str(target) + '. Press the "Read from headset" button before trying again.')
    return {**after, 'before': before['value'], 'changed': True, 'key_sent': True}


def awake_volume(s, direction, mutex):
    """Borrow the normal owner's wake/restore cycle for one key, under our existing lock."""
    tracking = s.shell('settings', 'get', 'system', 'vr_tracking_enabled').strip()
    if tracking not in ('0', '1'):
        raise RuntimeError('Tracking baseline could not be read; nothing was changed.')
    owner_spec = importlib.util.spec_from_file_location('options_owner', ROOT / 'HeadsetLauncher/Mouse/owner.py')
    owner = importlib.util.module_from_spec(owner_spec)
    owner_spec.loader.exec_module(owner)
    control_spec = importlib.util.spec_from_file_location('options_control', ROOT / '.tools/headset-control.py')
    control = importlib.util.module_from_spec(control_spec)
    control_spec.loader.exec_module(control)
    # Keep the reviewed helper/lease pins enforced, without taking a second mutex.
    reviewed = control.load_helper()
    output = s.output / 'volume-owner'
    output.mkdir(parents=True, exist_ok=False)
    # owner.py emits lifecycle diagnostics; keep stdout as the launcher's single JSON reply.
    import os
    import transport
    resolved_mode = transport.resolved_connection_mode(s)
    prev_conn = os.environ.get('PFDM_CONNECTION')
    if resolved_mode in ('USB', 'WiFi'):
        os.environ['PFDM_CONNECTION'] = resolved_mode
    try:
        with (output / 'stdout.txt').open('x', encoding='utf-8') as log, redirect_stdout(log):
            result = owner.run_owned(SimpleNamespace(output=output, tracking=tracking, seconds=0),
                                     control, reviewed, mutex, operation=lambda: adjust_volume(s, direction))
    finally:
        if resolved_mode in ('USB', 'WiFi'):
            if prev_conn is None:
                os.environ.pop('PFDM_CONNECTION', None)
            else:
                os.environ['PFDM_CONNECTION'] = prev_conn
    return {'media_volume': result, 'awake_receipt': str(output / 'result.json')}


def execute(action, wanted=None):
    s = Session('home')
    s.identity()
    spec = importlib.util.spec_from_file_location('options_runtime', ROOT / '.tools/headset-runtime.py')
    helper = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper
    spec.loader.exec_module(helper)
    with helper.CaptureMutex() as mutex:
        write_reservation(s.reservation, {'sessao': s.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                          'o_que_vai_mudar': ('Headset options ' + action + '; temporary wake and presence lease, restore baseline'
                                              if action in ('volume-up', 'volume-down') else
                                              'Headset options ' + action)})
        try:
            if action in ('volume-up', 'volume-down'):
                return awake_volume(s, action.removeprefix('volume-'), mutex)
            result = {'values': read(s)} if action == 'read' else apply(s, wanted or {})
            result['media_volume'] = volume_status(s)
            return result
        finally:
            if json.loads(s.reservation.read_text())['sessao'] == s.id:
                s.reservation.unlink()


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description=(
            'Read or change headset settings and media volume (one JSON line reply).\n\n'
            'Accepted integer keys for --action apply --values JSON:\n'
            '  brightness           1..255 (screen brightness)\n'
            '  charge_limit         50..100 (stop charging at %)\n'
            '  screen_off_ms        15000 | 30000 | 60000 | 120000 | 300000 | 600000\n'
            '  sleep_shutdown_s     -1 (never) | 1800 | 3600 | 7200 | 21600 | 43200 | 86400\n'
            '  position_tracking    0 | 1 (6DoF tracking outside sessions)\n'
            '  fov_indicator        0 | 1 (field-of-view indicator)\n'
            '  boundary             0 | 1 (safety boundary)\n'
            '  motion_compensation  0 | 1\n'
            '  low_light_quality    0 | 1\n'
            '  keep_authorised      0 | 1 (disable 7-day ADB authorisation expiry)\n\n'
            'Examples:\n'
            '  python headset_options.py --action read\n'
            '  python headset_options.py --action apply --values \'{"brightness": 180, "charge_limit": 80}\''
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--action', choices=['read', 'apply', 'volume-up', 'volume-down'], required=True,
                        help='read: inspect all options; apply: write --values; volume-up / volume-down: step media volume.')
    parser.add_argument('--values', help='JSON object mapping option names to integer values (for --action apply).')
    args = parser.parse_args()
    if args.action == 'read':
        # A headset that is off must say so in seconds, not after the full discovery time.
        os.environ.setdefault('PFDM_WIFI_WAIT_SECONDS', str(READ_WIFI_WAIT_SECONDS))
    try:
        wanted = json.loads(args.values) if args.values else None
        if args.action == 'apply' and not isinstance(wanted, dict):
            raise ValueError('apply needs --values with a JSON object.')
        result = execute(args.action, wanted)
        if args.action == 'apply':
            record_keep_authorised(result, wanted)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
