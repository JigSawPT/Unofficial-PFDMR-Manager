"""Headset Care modes: Anti-fog Warm-up, Display Protection (Panels Always Off), and Overnight Always-On
(never shut down after 6 h + auto-renewing Wi-Fi low-latency lock).

Design notes on Play For Dream MR (firmware D3_4.7.0.191):
- Anti-fog Warm-up: runs the standard owner in 6DoF (--tracking 1, restoring the headset's baseline tracking
  on stop) with OLED panels off by default so CPU/GPU warm the front visor without OLED wear. In tests
  the visor warmed 8 to 17 C in 2 to 3 minutes with the OLED panels off. Requires valid initial thermal telemetry,
  stops cleanly if telemetry disappears twice in a row, and stops if the headset is put on (Mount held 3 s).
- Panels Always Off (charger wake guard): never holds scrcpy PanelsOff over active sessions or a worn headset.
  Instead, puts the headset back to sleep with a single KEYCODE_SLEEP after a 15 s grace period ONLY when all
  conditions hold: no headset-reserva.json, external power connected, SurfaceFlinger powerMode=On and
  mWakefulness=Awake, only Home (com.yvr.spatialhome) is resumed, and rruntimeservice logcat shows no
  sustained Mount=1 (>= 3 s) since that wake.
- Timed panels-on (run_timed_mode mode 'panels_on'): no longer reachable from the window or the command line;
  kept only as the timer the warm-up shares. Strictly bounded to 1..30 minutes (never infinite) using an
  absolute deadline measured from owner popen (including Ready wait and >= 20 s restore margin) plus hard
  thermal safety cutoffs.
- Overnight Always-On: writes pending_transition before mutating, sets sleep_timeout_shutdown=-1 (confirming
  0 active REQUEST_SHUTDOWN alarms), keeps PC allowed, and enables the auto-renewing Wi-Fi hold. Rolls back
  on partial failure and restores exact saved values (including -1 and prior companion preferences) on disable.

Importing this module starts nothing.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / 'state'
CONFIG_PATH = STATE / 'headset-care.json'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

WARMUP_MIN_MINUTES = 1
WARMUP_MAX_MINUTES = 10
WARMUP_WITH_PANELS_MAX_MINUTES = 8
PANELS_ON_MIN_MINUTES = 1
PANELS_ON_MAX_MINUTES = 30

MAX_VISOR_PANELS_OFF_C = 55.0
MAX_VISOR_PANELS_ON_C = 56.0
MAX_CPU_C = 80.0
MAX_BATTERY_C = 42.0
# An awake headset's cameras already sit near 50 C: within the smallest warm-up gain (8 C) of the 55 C limit there is
# nothing to warm.
WARM_ENOUGH_VISOR_C = MAX_VISOR_PANELS_OFF_C - 8.0

ALLOWED_SLEEP_SHUTDOWN_S = (-1, 1800, 3600, 7200, 21600, 43200, 86400)
HOME_PACKAGES = frozenset({'com.yvr.spatialhome', 'com.yvr.main', 'com.yvr.homeview'})

DEFAULTS = {
    # Off by default for installations that never saved a choice. Its guard
    # (watch-panels-off) runs two adb reads every 2 s while the Manager is open, waking the headset's Wi-Fi even asleep;
    # the headset already turns its screens off after Screen off after; and the charger waking the screens was never
    # reproduced. A choice already saved is kept (on or off).
    'panels_always_off': False,
    'always_on': False,
    'saved_sleep_shutdown_s': 21600,
    'saved_wifi_always': None,
    'saved_keep_authorised_companion': None,
    'saved_keep_authorised_headset': None,
    'saved_panels_always_off': None,
    'pending_transition': None,
    'warmup_minutes': 3,
    'warmup_with_panels': False,
}

THERMAL_SHELL_CMD = (
    'for z in /sys/class/thermal/thermal_zone*; do '
    't=$(cat "$z/type" 2>/dev/null); '
    'v=$(cat "$z/temp" 2>/dev/null); '
    'case "$t" in cpuss-0|gpuss-0|camera-0|camera-1|sys-therm-*|battery) echo "$t=$v";; esac; '
    'done'
)


def power_key(s, key, origin, reason, **options):
    """The wake or sleep key, then one line in the power-key journal; a missing journal never holds it back."""
    try:
        import power_keys
    except Exception:
        return s.shell('input', 'keyevent', key, **options)
    return power_keys.send(s.shell, key, origin=origin, reason=reason, serial=getattr(s, 'serial', None),
                           boot=getattr(s, 'boot', None), **options)


def _legacy_panels_off_choice(path):
    """Read-only fallback to a legacy panels_off_on_charge key via workarounds.py (never writes workarounds)."""
    try:
        import workarounds
        return workarounds.legacy_panels_off_choice(Path(path).parent)
    except Exception:
        return None


def load_config(path=None):
    # Resolved per call so a patched CONFIG_PATH (tests, portable copies) is honoured.
    import state_files
    path = Path(CONFIG_PATH if path is None else path)
    try:
        raw = json.loads(state_files.read_text(path, 'utf-8-sig'))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    saved_sleep = raw.get('saved_sleep_shutdown_s', DEFAULTS['saved_sleep_shutdown_s'])
    if isinstance(saved_sleep, bool) or not isinstance(saved_sleep, int) or saved_sleep not in ALLOWED_SLEEP_SHUTDOWN_S:
        saved_sleep = DEFAULTS['saved_sleep_shutdown_s']
    saved_wifi = raw.get('saved_wifi_always')
    if not isinstance(saved_wifi, bool):
        saved_wifi = None
    saved_keep_comp = raw.get('saved_keep_authorised_companion')
    if not isinstance(saved_keep_comp, bool):
        saved_keep_comp = None
    saved_keep_hmd = raw.get('saved_keep_authorised_headset')
    if isinstance(saved_keep_hmd, bool) or saved_keep_hmd not in (0, 1):
        saved_keep_hmd = None
    saved_panels = raw.get('saved_panels_always_off')
    if not isinstance(saved_panels, bool):
        saved_panels = None
    pending = raw.get('pending_transition')
    if not isinstance(pending, dict):
        pending = None
    warmup_min = raw.get('warmup_minutes', DEFAULTS['warmup_minutes'])
    if isinstance(warmup_min, bool) or not isinstance(warmup_min, int) or not WARMUP_MIN_MINUTES <= warmup_min <= WARMUP_MAX_MINUTES:
        warmup_min = DEFAULTS['warmup_minutes']
    warmup_panels = raw.get('warmup_with_panels') is True
    if warmup_panels and warmup_min > WARMUP_WITH_PANELS_MAX_MINUTES:
        warmup_min = WARMUP_WITH_PANELS_MAX_MINUTES
    raw_panels = raw.get('panels_always_off')
    if isinstance(raw_panels, bool):
        panels_always_off = raw_panels
    else:
        legacy_panels = _legacy_panels_off_choice(path)
        panels_always_off = DEFAULTS['panels_always_off'] if legacy_panels is None else legacy_panels
    return {
        'schema': 1,
        'panels_always_off': panels_always_off,
        'always_on': raw.get('always_on') is True,
        'saved_sleep_shutdown_s': saved_sleep,
        'saved_wifi_always': saved_wifi,
        'saved_keep_authorised_companion': saved_keep_comp,
        'saved_keep_authorised_headset': saved_keep_hmd,
        'saved_panels_always_off': saved_panels,
        'pending_transition': pending,
        'warmup_minutes': warmup_min,
        'warmup_with_panels': warmup_panels,
    }


def migrate_panels_off_choice(config_path=None, legacy_value=None):
    """Persist a legacy panels_off_on_charge choice into headset-care.json when no explicit
    panels_always_off boolean is saved there yet. Existing headset-care.json choices stay untouched."""
    import state_files
    path = Path(CONFIG_PATH if config_path is None else config_path)
    try:
        raw = json.loads(state_files.read_text(path, 'utf-8-sig'))
    except (OSError, ValueError):
        raw = {}
    if isinstance(raw, dict) and isinstance(raw.get('panels_always_off'), bool):
        return False
    if not isinstance(legacy_value, bool):
        legacy_value = _legacy_panels_off_choice(path)
    if not isinstance(legacy_value, bool):
        return False
    cfg = load_config(path)
    cfg['panels_always_off'] = legacy_value
    save_config(cfg, path)
    return True


def save_config(data, path=None):
    import state_files
    import uuid
    path = Path(CONFIG_PATH if path is None else path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        tmp.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        state_files.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return data


def parse_thermals(text):
    """Parse `type=temp` lines from /sys/class/thermal into rounded Celsius summary."""
    sensors = {}
    for line in (text or '').splitlines():
        if '=' not in line:
            continue
        name, val = line.split('=', 1)
        name = name.strip()
        val = val.strip()
        if not name or not re.fullmatch(r'-?\d+(?:\.\d+)?', val):
            continue
        num = float(val)
        if abs(num) > 200.0:
            num = num / 1000.0
        sensors[name] = round(num, 2)
    cam = [sensors[k] for k in ('camera-0', 'camera-1') if k in sensors]
    sys_therms = [v for k, v in sensors.items() if k.startswith('sys-therm-')]
    visor_all = cam + sys_therms
    visor_c = round(sum(cam) / len(cam), 1) if cam else (round(max(sys_therms), 1) if sys_therms else None)
    visor_max_c = round(max(visor_all), 1) if visor_all else None
    return {
        'visor_c': visor_c,
        'visor_max_c': visor_max_c,
        'cpu_c': round(sensors['cpuss-0'], 1) if 'cpuss-0' in sensors else None,
        'gpu_c': round(sensors['gpuss-0'], 1) if 'gpuss-0' in sensors else None,
        'battery_c': round(sensors['battery'], 1) if 'battery' in sensors else None,
        'sensors': sensors,
    }


def has_valid_thermals(thermals):
    return (isinstance(thermals, dict)
            and thermals.get('visor_max_c') is not None
            and thermals.get('cpu_c') is not None
            and thermals.get('battery_c') is not None)


def read_thermals(shell, *, timeout=8):
    return parse_thermals(shell(THERMAL_SHELL_CMD, check=False, timeout=timeout))


def parse_display_power_mode(text):
    match = re.search(r'powerMode=([A-Za-z0-9_]+)', text or '')
    return match[1] if match else 'Unknown'


def read_display_power_mode(shell, *, timeout=8, check=False):
    return parse_display_power_mode(shell('dumpsys', 'SurfaceFlinger', '--displays', check=check, timeout=timeout))


def parse_wakefulness(text):
    match = re.search(r'mWakefulness=([A-Za-z0-9_]+)', text or '')
    return match[1] if match else 'Unknown'


def parse_battery(text):
    def num(key):
        m = re.search(r'^\s*' + key + r':\s*(-?\d+)', text or '', re.M)
        return int(m[1]) if m else None
    temp = num('temperature')
    ac = bool(re.search(r'AC powered:\s*true', text or ''))
    usb = bool(re.search(r'USB powered:\s*true', text or ''))
    wireless = bool(re.search(r'Wireless powered:\s*true', text or ''))
    return {
        'level': num('level'),
        'temperature_c': None if temp is None else round(temp / 10.0, 1),
        'ac_powered': ac,
        'usb_powered': usb,
        'wireless_powered': wireless,
        'on_external_power': bool(ac or usb or wireless),
    }


def parse_resumed_packages(activities_text):
    """Return the set of packages reported in topResumedActivity / ResumedActivity lines."""
    pkgs = set()
    for pattern in (
        r'topResumedActivity=ActivityRecord\{\S+\s+\S+\s+([A-Za-z0-9_.]+)/',
        r'ResumedActivity:\s*ActivityRecord\{\S+\s+\S+\s+([A-Za-z0-9_.]+)/',
    ):
        for match in re.finditer(pattern, activities_text or ''):
            pkgs.add(match.group(1))
    return pkgs


def is_home_only(activities_text):
    """True only when Home (com.yvr.spatialhome) is resumed and no third-party/VR app is in front."""
    pkgs = parse_resumed_packages(activities_text)
    return 'com.yvr.spatialhome' in pkgs and pkgs.issubset(HOME_PACKAGES)


def parse_mount_events(logcat_text):
    """Parse `logcat -v epoch` lines for `Mount state changed to (1|0)` into sorted (epoch, state) pairs."""
    events = []
    for line in (logcat_text or '').splitlines():
        m = re.match(r'^\s*(\d+(?:\.\d+)?)\s+.*?Mount state changed to \(?([01])\)?\s*$', line)
        if m:
            events.append((float(m.group(1)), int(m.group(2))))
    events.sort(key=lambda item: item[0])
    return events


def mount_status(events, wake_headset_epoch, now_headset_epoch, *, hold_seconds=3.0):
    """Classify headset proximity/mount state over [wake_headset_epoch, now_headset_epoch].

    Fail-closed design (never returns 'clear' without positive unmounted evidence from THIS wake):
      - 'worn': unknown timing (fail-safe), or any Mount=1 interval intersecting
        [wake_headset_epoch, now_headset_epoch] lasted >= hold_seconds (completed or open).
      - 'mounted': not yet 'worn', and the sensor is currently Mount=1 (open interval < hold_seconds);
        caller must wait and poll again rather than sleeping or marking worn.
      - 'unknown': no mount events belonging to this wake (ts >= wake_headset_epoch) were read
        (e.g. empty buffer, only stale pre-wake events, logcat failure/rotation, or clock skew),
        so unmounted state for this wake cannot be positively confirmed; caller must NOT sleep.
      - 'clear': positive confirmation that at least one mount event belongs to this wake
        (ts >= wake_headset_epoch), the sensor is currently Mount=0, and no Mount=1 interval
        intersecting [wake_headset_epoch, now_headset_epoch] lasted >= hold_seconds.
    """
    if wake_headset_epoch is None or now_headset_epoch is None:
        return 'worn'
    if now_headset_epoch < wake_headset_epoch:
        return 'unknown'
    if not events:
        return 'unknown'
    mounted_since = None
    last_state = None
    saw_current_wake_event = False
    for ts, state in events:
        last_state = state
        if ts < wake_headset_epoch:
            if state == 1:
                if mounted_since is None:
                    mounted_since = ts
            elif state == 0:
                mounted_since = None
            continue
        saw_current_wake_event = True
        if state == 1:
            if mounted_since is None:
                mounted_since = ts
        elif state == 0:
            if mounted_since is not None:
                if (ts - mounted_since) >= hold_seconds:
                    return 'worn'
                mounted_since = None
    if mounted_since is not None:
        if (now_headset_epoch - mounted_since) >= hold_seconds:
            return 'worn'
        return 'mounted'
    if not saw_current_wake_event or last_state != 0:
        return 'unknown'
    return 'clear'


def mount_indicates_worn(events, wake_headset_epoch, now_headset_epoch, *, hold_seconds=3.0):
    """True when mount_status(...) == 'worn'."""
    return mount_status(events, wake_headset_epoch, now_headset_epoch, hold_seconds=hold_seconds) == 'worn'


def put_on_since(shell, since_epoch, *, hold_seconds=3.0):
    """True only with positive evidence that the headset was put on (Mount=1 held >= hold_seconds) after
    since_epoch. Read failures count as not put on: this only ends a warm-up early, it never starts anything."""
    if since_epoch is None:
        return False
    try:
        now = read_headset_epoch(shell, timeout=5)
        if now is None:
            return False
        text = shell('logcat', '-d', '-v', 'epoch', '-t', f'{since_epoch:.3f}',
                     '-e', 'Mount', '-s', 'rruntimeservice', check=False, timeout=8)
    except Exception:
        return False
    events = [e for e in parse_mount_events(text) if e[0] >= since_epoch]
    return bool(events) and mount_status(events, since_epoch, now, hold_seconds=hold_seconds) == 'worn'


def read_headset_epoch(shell, *, timeout=8):
    raw = (shell('date', '+%s.%N', check=False, timeout=timeout) or '').strip()
    m = re.match(r'^(\d+(?:\.\d+)?)', raw)
    return float(m.group(1)) if m else None


def classify_thermal_cutoff(thermals, *, mode='warmup', with_panels=False):
    """Return (stop_reason, message) when any thermal limit is reached, else (None, None).

    Distinguishes CPU/battery hard safety cutoffs ('thermal_safety_cutoff') from warm-up visor target
    reached ('visor_target_reached'). For timed panels-on, visor limit is also a safety cutoff.
    """
    if not isinstance(thermals, dict):
        return None, None
    cpu = thermals.get('cpu_c')
    batt = thermals.get('battery_c')
    if cpu is not None and cpu >= MAX_CPU_C:
        return 'thermal_safety_cutoff', f'CPU reached {cpu:.1f} C (safety limit {MAX_CPU_C:.0f} C).'
    if batt is not None and batt >= MAX_BATTERY_C:
        return 'thermal_safety_cutoff', f'Battery reached {batt:.1f} C (safety limit {MAX_BATTERY_C:.0f} C).'
    visor_limit = MAX_VISOR_PANELS_ON_C if with_panels else MAX_VISOR_PANELS_OFF_C
    visor_max = thermals.get('visor_max_c')
    if visor_max is not None and visor_max >= visor_limit:
        reason = 'visor_target_reached' if mode == 'warmup' else 'thermal_safety_cutoff'
        return reason, f'Front visor reached {visor_max:.1f} C (safety limit {visor_limit:.0f} C).'
    return None, None


def thermal_safety_tripped(thermals, *, with_panels=False):
    """Return a clear reason string if any safety thermal threshold is reached, else None."""
    _kind, msg = classify_thermal_cutoff(thermals, mode='panels_on', with_panels=with_panels)
    return msg


def validate_duration(mode, minutes, *, with_panels=False):
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        raise ValueError('Duration must be a whole number of minutes.')
    if mode == 'warmup':
        limit = WARMUP_WITH_PANELS_MAX_MINUTES if with_panels else WARMUP_MAX_MINUTES
        if not WARMUP_MIN_MINUTES <= minutes <= limit:
            raise ValueError(f'Warm-up duration must be between {WARMUP_MIN_MINUTES} and {limit} minutes'
                             + (' when OLED panels are on.' if with_panels else '.'))
    elif mode == 'panels_on':
        if not PANELS_ON_MIN_MINUTES <= minutes <= PANELS_ON_MAX_MINUTES:
            raise ValueError(f'Timed Panels Always On must be between {PANELS_ON_MIN_MINUTES} and {PANELS_ON_MAX_MINUTES} minutes (burn-in protection cap).')
    else:
        raise ValueError('Unknown timed care mode: ' + str(mode))
    return minutes


def care_limits():
    return {
        'warmup_min_minutes': WARMUP_MIN_MINUTES,
        'warmup_max_minutes': WARMUP_MAX_MINUTES,
        'warmup_with_panels_max_minutes': WARMUP_WITH_PANELS_MAX_MINUTES,
        'max_visor_panels_off_c': MAX_VISOR_PANELS_OFF_C,
        'max_visor_panels_on_c': MAX_VISOR_PANELS_ON_C,
        'max_cpu_c': MAX_CPU_C,
        'max_battery_c': MAX_BATTERY_C,
    }


def status(session=None, *, config_path=None, include_live=True):
    """Read saved care preferences and (when reachable) live read-only headset state."""
    cfg = load_config(config_path)
    out = {
        'config': cfg,
        'limits': care_limits(),
        'needs_attention': bool(cfg.get('pending_transition')),
        'headset_reachable': False,
        'live': None,
    }
    if not include_live:
        return out
    try:
        from session import headset_reserved
        if session is None:
            from session import Session, ANY
            session = Session('home', bridge=False)
            session.firmware_policy = ANY
        identity = session.identity()
        import advanced_cli
        import headset_options
        thermals = read_thermals(session.shell)
        power_mode = read_display_power_mode(session.shell)
        wakefulness = parse_wakefulness(session.shell('dumpsys', 'power', check=False, timeout=8))
        battery = parse_battery(session.shell('dumpsys', 'battery', check=False, timeout=8))
        opts = headset_options.read(session)
        wifi = advanced_cli.wifi_state(session.adb_run('shell', 'dumpsys', 'wifi', timeout=20))
        try:
            active_alarms = headset_options.read_active_shutdown_alarms(session)
        except Exception:
            active_alarms = None
        out['headset_reachable'] = True
        out['live'] = {
            'identity': identity,
            'thermals': thermals,
            'power_mode': power_mode,
            'wakefulness': wakefulness,
            'battery': battery,
            'sleep_shutdown_s': opts.get('sleep_shutdown_s'),
            'keep_authorised': opts.get('keep_authorised'),
            'active_shutdown_alarms': active_alarms,
            'wifi': wifi,
            'in_use': bool(headset_reserved(session)),
        }
    except Exception as exc:
        out['live_error'] = str(exc)[:400]
    return out


def set_panels_off(enabled, *, config_path=None):
    if type(enabled) is not bool:
        raise ValueError('enabled must be true or false.')
    cfg = load_config(config_path)
    cfg['panels_always_off'] = enabled
    save_config(cfg, config_path)
    return {'panels_always_off': enabled, 'config': cfg}


def set_prefs(*, warmup_minutes=None, warmup_with_panels=None, config_path=None):
    cfg = load_config(config_path)
    with_panels = cfg['warmup_with_panels'] if warmup_with_panels is None else bool(warmup_with_panels)
    if warmup_minutes is not None:
        validate_duration('warmup', warmup_minutes, with_panels=with_panels)
        cfg['warmup_minutes'] = warmup_minutes
    elif with_panels and cfg['warmup_minutes'] > WARMUP_WITH_PANELS_MAX_MINUTES:
        cfg['warmup_minutes'] = WARMUP_WITH_PANELS_MAX_MINUTES
    cfg['warmup_with_panels'] = with_panels
    save_config(cfg, config_path)
    return {'config': cfg}


def set_always_on(session, enabled, *, pair_panels_off=None, config_path=None, companion_path=None,
                  options_read=None, options_apply=None, companion_read=None, companion_apply=None,
                  alarm_count_fn=None):
    """Enable or disable Overnight Always-On mode safely with pending-transition logging, rollback,
    active-alarm verification, and full save/restore of prior sleep and companion preferences.

    "Keep this PC authorised" is only ever turned on here, never off: restoring it to off would delete
    adb_allowed_connection_time and bring back Android's 7-day expiry, which drops Wi-Fi after the next
    restart. Turning it off stays the user's own choice in Headset settings."""
    if type(enabled) is not bool:
        raise ValueError('enabled must be true or false.')
    if pair_panels_off is not None and type(pair_panels_off) is not bool:
        raise ValueError('pair_panels_off must be true or false when provided.')
    session.identity()
    from session import headset_reserved, utc, write_reservation
    if headset_reserved(session):  # here or in another checkout of this repository
        raise RuntimeError('The headset is in use by another session; nothing was changed.')

    import companion as companion_mod
    import headset_options

    read_opts = options_read or headset_options.read
    apply_opts = options_apply or headset_options.apply
    cpath = companion_path or companion_mod.STATE
    if companion_read is None:
        def read_comp():
            # A writer must never treat an unreadable companion.json as the values of origin.
            data, _ = companion_mod._load_to_change(cpath)
            return data
    else:
        read_comp = companion_read
    if companion_apply is None:
        def apply_comp(wanted):
            return companion_mod.apply(wanted, path=cpath, headset=lambda v: {'values': {'keep_authorised': 1 if v else 0}})
    else:
        apply_comp = companion_apply
    read_alarms = alarm_count_fn or headset_options.read_active_shutdown_alarms

    cfg = load_config(config_path)
    comp_before = read_comp() or {}
    warnings = []

    write_reservation(session.reservation, {
        'sessao': session.id,
        'projeto': 'PDFM_MANAGER',
        'inicio_utc': utc(),
        'o_que_vai_mudar': 'Headset Care always-on ' + ('enable' if enabled else 'disable'),
    })
    try:
        before = read_opts(session)
        battery = parse_battery(session.shell('dumpsys', 'battery', check=False, timeout=8))
        prev_always_on = bool(cfg['always_on'])
        prev_panels_always_off = bool(cfg['panels_always_off'])
        prev_hmd_sleep = before.get('sleep_shutdown_s')
        prev_hmd_keep = before.get('keep_authorised')
        prev_comp_wifi = comp_before.get('wifi_always')
        prev_comp_keep = comp_before.get('keep_authorised')
        prior_pending = cfg.get('pending_transition')

        if enabled:
            if not prev_always_on and not prior_pending:
                if isinstance(prev_hmd_sleep, int) and not isinstance(prev_hmd_sleep, bool) and prev_hmd_sleep in ALLOWED_SLEEP_SHUTDOWN_S:
                    cfg['saved_sleep_shutdown_s'] = prev_hmd_sleep
                else:
                    cfg['saved_sleep_shutdown_s'] = DEFAULTS['saved_sleep_shutdown_s']
                cfg['saved_wifi_always'] = bool(comp_before.get('wifi_always', False))
                cfg['saved_keep_authorised_companion'] = bool(comp_before.get('keep_authorised', False))
                cfg['saved_keep_authorised_headset'] = 1 if prev_hmd_keep == 1 else 0
                # Overnight no longer keeps a copy of the screens-off option.
                cfg['saved_panels_always_off'] = None

            target_panels = prev_panels_always_off if pair_panels_off is None else pair_panels_off
            cfg['pending_transition'] = {
                'target_always_on': True,
                'target_panels_always_off': target_panels,
                'previous_always_on': prev_always_on,
                'previous_panels_always_off': prev_panels_always_off,
                'previous_headset': {
                    'sleep_shutdown_s': prev_hmd_sleep,
                    'keep_authorised': prev_hmd_keep,
                },
                'previous_companion': {
                    'wifi_always': prev_comp_wifi,
                    'keep_authorised': prev_comp_keep,
                },
                'saved_sleep_shutdown_s': cfg['saved_sleep_shutdown_s'],
                'saved_wifi_always': cfg['saved_wifi_always'],
                'saved_keep_authorised_companion': cfg['saved_keep_authorised_companion'],
                'saved_keep_authorised_headset': cfg['saved_keep_authorised_headset'],
                'saved_panels_always_off': cfg['saved_panels_always_off'],
                'started_utc': utc(),
            }
            save_config(cfg, config_path)

            headset_touched = False
            companion_touched = False
            try:
                headset_touched = True
                applied = apply_opts(session, {'sleep_shutdown_s': -1, 'keep_authorised': 1})

                active_alarms = read_alarms(session)
                if active_alarms is not None and active_alarms > 0:
                    headset_options._refresh_shutdown_alarm_if_asleep(session)
                    active_alarms = read_alarms(session)
                if active_alarms is not None and active_alarms > 0:
                    raise RuntimeError(f'Shutdown alarm was not cancelled ({active_alarms} active REQUEST_SHUTDOWN alarm(s) remain).')

                companion_touched = True
                apply_comp({'wifi_always': True, 'keep_authorised': True})

                final_cfg = dict(cfg, always_on=True, panels_always_off=target_panels, pending_transition=None)
                save_config(final_cfg, config_path)
                cfg = final_cfg
            except Exception as exc:
                rollback_errors = []
                if companion_touched:
                    try:
                        rb_comp = {}
                        if isinstance(prev_comp_wifi, bool):
                            rb_comp['wifi_always'] = prev_comp_wifi
                        if prev_comp_keep is True:  # never turn Keep off
                            rb_comp['keep_authorised'] = prev_comp_keep
                        if rb_comp:
                            apply_comp(rb_comp)
                    except Exception as rb_exc:
                        rollback_errors.append('companion rollback: ' + str(rb_exc))
                if headset_touched:
                    try:
                        rb_opts = {}
                        if isinstance(prev_hmd_sleep, int) and not isinstance(prev_hmd_sleep, bool) and prev_hmd_sleep in ALLOWED_SLEEP_SHUTDOWN_S:
                            rb_opts['sleep_shutdown_s'] = prev_hmd_sleep
                        if prev_hmd_keep == 1 and not isinstance(prev_hmd_keep, bool):  # never turn Keep off
                            rb_opts['keep_authorised'] = prev_hmd_keep
                        if rb_opts:
                            apply_opts(session, rb_opts)
                    except Exception as rb_exc:
                        rollback_errors.append('headset rollback: ' + str(rb_exc))
                if not rollback_errors:
                    try:
                        cfg['always_on'] = prev_always_on
                        cfg['panels_always_off'] = prev_panels_always_off
                        cfg['pending_transition'] = prior_pending
                        save_config(cfg, config_path)
                    except Exception:
                        # Final save_config itself failed; pending_transition written before step 1 remains on disk!
                        pass
                else:
                    try:
                        if isinstance(cfg.get('pending_transition'), dict):
                            cfg['pending_transition']['rollback_errors'] = list(rollback_errors)
                        save_config(cfg, config_path)
                    except Exception:
                        pass
                if rollback_errors:
                    raise RuntimeError(f'{exc} (rollback incomplete: {"; ".join(rollback_errors)})') from exc
                raise

            if not battery.get('on_external_power'):
                warnings.append('Headset is on battery power. Plug in an external charger before leaving Always-On enabled overnight.')
            elif battery.get('usb_powered') and not battery.get('ac_powered'):
                warnings.append('Headset is on a PC USB port. Use a wall charger or external power supply for overnight Always-On.')
            return {
                'always_on': True,
                'sleep_shutdown_s': applied['values']['sleep_shutdown_s'],
                'keep_authorised': applied['values']['keep_authorised'],
                'saved_sleep_shutdown_s': cfg['saved_sleep_shutdown_s'],
                'panels_always_off': cfg['panels_always_off'],
                'active_shutdown_alarms': active_alarms,
                'battery': battery,
                'warnings': warnings,
                'config': cfg,
            }

        # Disable Overnight Always-On: idempotent no-op if already disabled and no pending transition,
        # while still honouring an explicit pair_panels_off change if requested.
        if not prev_always_on and not prior_pending:
            panels_changed = (pair_panels_off is not None and bool(pair_panels_off) != prev_panels_always_off)
            if panels_changed:
                cfg['panels_always_off'] = bool(pair_panels_off)
                save_config(cfg, config_path)
            try:
                active_alarms = read_alarms(session)
            except Exception:
                active_alarms = None
            return {
                'always_on': False,
                'changed': panels_changed,
                'already_disabled': True,
                'sleep_shutdown_s': before.get('sleep_shutdown_s'),
                'keep_authorised': before.get('keep_authorised'),
                'restored_sleep_shutdown_s': before.get('sleep_shutdown_s'),
                'panels_always_off': cfg['panels_always_off'],
                'active_shutdown_alarms': active_alarms,
                'warnings': warnings,
                'config': cfg,
            }

        # Restore all saved preferences faithfully (including -1).
        restore_sleep = cfg.get('saved_sleep_shutdown_s', DEFAULTS['saved_sleep_shutdown_s'])
        if isinstance(restore_sleep, bool) or restore_sleep not in ALLOWED_SLEEP_SHUTDOWN_S:
            restore_sleep = DEFAULTS['saved_sleep_shutdown_s']
        restore_keep_hmd = cfg.get('saved_keep_authorised_headset')
        restore_wifi = cfg.get('saved_wifi_always')
        restore_keep_comp = cfg.get('saved_keep_authorised_companion')
        # Overnight and the screens-off option are separate boxes. The copy saved
        # when overnight was turned on (an earlier version paired them) no longer puts the screens-off option back.
        restore_panels = prev_panels_always_off if pair_panels_off is None else pair_panels_off

        cfg['pending_transition'] = {
            'target_always_on': False,
            'target_panels_always_off': restore_panels,
            'previous_always_on': prev_always_on,
            'previous_panels_always_off': prev_panels_always_off,
            'previous_headset': {
                'sleep_shutdown_s': prev_hmd_sleep,
                'keep_authorised': prev_hmd_keep,
            },
            'previous_companion': {
                'wifi_always': prev_comp_wifi,
                'keep_authorised': prev_comp_keep,
            },
            'restore_sleep_shutdown_s': restore_sleep,
            'restore_wifi_always': restore_wifi,
            'restore_keep_authorised_companion': restore_keep_comp,
            'restore_keep_authorised_headset': restore_keep_hmd,
            'started_utc': utc(),
        }
        save_config(cfg, config_path)

        headset_touched = False
        companion_touched = False
        try:
            wanted_opts = {'sleep_shutdown_s': restore_sleep}
            if restore_keep_hmd == 1 and not isinstance(restore_keep_hmd, bool):  # never turn Keep off
                wanted_opts['keep_authorised'] = restore_keep_hmd
            headset_touched = True
            applied = apply_opts(session, wanted_opts)

            try:
                active_alarms = read_alarms(session)
            except Exception:
                active_alarms = None

            wanted_comp = {}
            if isinstance(restore_wifi, bool):
                wanted_comp['wifi_always'] = restore_wifi
            if restore_keep_comp is True:  # never turn Keep off
                wanted_comp['keep_authorised'] = restore_keep_comp
            if wanted_comp:
                companion_touched = True
                apply_comp(wanted_comp)

            final_cfg = dict(cfg, always_on=False, panels_always_off=restore_panels, pending_transition=None)
            save_config(final_cfg, config_path)
            cfg = final_cfg
        except Exception as exc:
            rollback_errors = []
            if companion_touched:
                try:
                    rb_comp = {}
                    if isinstance(prev_comp_wifi, bool):
                        rb_comp['wifi_always'] = prev_comp_wifi
                    if prev_comp_keep is True:  # never turn Keep off
                        rb_comp['keep_authorised'] = prev_comp_keep
                    if rb_comp:
                        apply_comp(rb_comp)
                except Exception as rb_exc:
                    rollback_errors.append('companion rollback: ' + str(rb_exc))
            if headset_touched:
                try:
                    rb_opts = {}
                    if isinstance(prev_hmd_sleep, int) and not isinstance(prev_hmd_sleep, bool) and prev_hmd_sleep in ALLOWED_SLEEP_SHUTDOWN_S:
                        rb_opts['sleep_shutdown_s'] = prev_hmd_sleep
                    if prev_hmd_keep == 1 and not isinstance(prev_hmd_keep, bool):  # never turn Keep off
                        rb_opts['keep_authorised'] = prev_hmd_keep
                    if rb_opts:
                        apply_opts(session, rb_opts)
                except Exception as rb_exc:
                    rollback_errors.append('headset rollback: ' + str(rb_exc))
            if not rollback_errors:
                try:
                    cfg['always_on'] = prev_always_on
                    cfg['panels_always_off'] = prev_panels_always_off
                    cfg['pending_transition'] = prior_pending
                    save_config(cfg, config_path)
                except Exception:
                    pass
            else:
                try:
                    if isinstance(cfg.get('pending_transition'), dict):
                        cfg['pending_transition']['rollback_errors'] = list(rollback_errors)
                    save_config(cfg, config_path)
                except Exception:
                    pass
            if rollback_errors:
                raise RuntimeError(f'{exc} (rollback incomplete: {"; ".join(rollback_errors)})') from exc
            raise

        return {
            'always_on': False,
            'sleep_shutdown_s': applied['values']['sleep_shutdown_s'],
            'keep_authorised': applied['values'].get('keep_authorised'),
            'restored_sleep_shutdown_s': restore_sleep,
            'panels_always_off': cfg['panels_always_off'],
            'active_shutdown_alarms': active_alarms,
            'warnings': warnings,
            'config': cfg,
        }
    finally:
        try:
            if session.reservation.exists() and json.loads(session.reservation.read_text(encoding='utf-8-sig')).get('sessao') == session.id:
                session.reservation.unlink()
        except OSError:
            pass


def watch_panels_off(session, stop, *, poll_idle=2.0, poll_active=1.5, grace_seconds=15.0,
                     mount_hold_seconds=3.0, sleep=time.sleep, clock=time.monotonic, report=None):
    """Background charger-wake sleep guard (never holds scrcpy PanelsOff).

    Fail-closed design: sends `input keyevent KEYCODE_SLEEP` at most once per wake ONLY when ALL hold:
    - guard observed an asleep/off -> awake/on transition (never sleeps an already-awake user);
    - no headset-reserva.json exists;
    - headset is on external power (AC / USB / Wireless);
    - SurfaceFlinger powerMode=On and dumpsys power mWakefulness=Awake;
    - only Home (com.yvr.spatialhome) is resumed (no other app in front);
    - continuous Home-only + external power duration >= grace_seconds (15 s);
    - rruntimeservice logcat positively confirms unmounted ('clear') with no Mount=1 >= 3 s
      observed at any point during this wake (continuously tracked even while an app is open).
    """
    known = {'headset': False}
    saw_asleep = False
    wake_headset_epoch = None
    home_idle_since = None
    sleep_sent_for_wake = False
    worn_this_wake = False

    def reset_wake(*, mark_asleep=False):
        nonlocal saw_asleep, wake_headset_epoch, home_idle_since, sleep_sent_for_wake, worn_this_wake
        if mark_asleep:
            saw_asleep = True
        wake_headset_epoch = None
        home_idle_since = None
        sleep_sent_for_wake = False
        worn_this_wake = False

    def ensure_headset():
        if not known['headset']:
            try:
                import transport
                transport._recent.clear()
            except Exception:
                pass
            if hasattr(session, 'transport_resolved'):
                session.transport_resolved = False
            if hasattr(session, 'endpoint') and hasattr(session, 'transport_resolved'):
                session.endpoint = None
            if hasattr(session, 'boot'):
                session.boot = None
            if hasattr(session, 'firmware'):
                session.firmware = None
            session.identity()
            known['headset'] = True

    def read_mount_state():
        now_ep = read_headset_epoch(session.shell, timeout=8)
        if now_ep is None:
            return 'unknown'
        since_arg = f'{max(0.0, wake_headset_epoch - 60.0):.3f}'
        lc = session.shell(
            'logcat', '-d', '-v', 'epoch', '-t', since_arg,
            '-e', 'Mount', '-s', 'rruntimeservice', check=True, timeout=8,
        )
        events = parse_mount_events(lc)
        if not events:
            lc = session.shell(
                'logcat', '-d', '-v', 'epoch',
                '-e', 'Mount', '-s', 'rruntimeservice', check=True, timeout=10,
            )
            events = parse_mount_events(lc)
        # mount_status requires at least one event with ts >= wake_headset_epoch for 'clear';
        # stale pre-wake Mount(0) events from the fallback buffer always classify as 'unknown'.
        return mount_status(events, wake_headset_epoch, now_ep, hold_seconds=mount_hold_seconds)

    try:
        while not stop():
            pause = poll_idle
            try:
                from session import headset_reserved
                if headset_reserved(session):
                    # A Manager session owns the headset; wait for a fresh sleep->wake cycle afterward.
                    saw_asleep = False
                    reset_wake(mark_asleep=False)
                else:
                    ensure_headset()
                    mode = read_display_power_mode(session.shell, timeout=8, check=True)
                    wake = parse_wakefulness(session.shell('dumpsys', 'power', check=True, timeout=8))
                    if mode == 'Unknown' or wake == 'Unknown':
                        # Indeterminate power/display read: fail closed without arming saw_asleep or wiping worn state.
                        home_idle_since = None
                    elif mode != 'On' or wake != 'Awake':
                        reset_wake(mark_asleep=True)
                    elif not saw_asleep:
                        # Guard started or resumed while headset was already awake; never sleep this wake.
                        home_idle_since = None
                    else:
                        if wake_headset_epoch is None:
                            now_ep = read_headset_epoch(session.shell, timeout=8)
                            if now_ep is None:
                                sleep(pause)
                                continue
                            # Include a small lookback so an initial Mount(1) right at wake is captured.
                            wake_headset_epoch = now_ep - max(3.0, poll_idle + 1.5)
                            home_idle_since = None
                            sleep_sent_for_wake = False
                            worn_this_wake = False

                        # Continuously track Mount state throughout this wake (even while an app is open
                        # or on battery) so sustained Mount=1 is latched before logcat can rotate.
                        mstate = 'unknown'
                        if not worn_this_wake and not sleep_sent_for_wake:
                            mstate = read_mount_state()
                            if mstate == 'worn':
                                worn_this_wake = True
                                home_idle_since = None
                                if report:
                                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'event': 'worn_detected'})
                            elif mstate == 'unknown':
                                # Missing or stale presence telemetry for this wake: fail closed.
                                home_idle_since = None

                        if not sleep_sent_for_wake and not worn_this_wake and mstate in ('clear', 'mounted'):
                            batt = parse_battery(session.shell('dumpsys', 'battery', check=True, timeout=8))
                            if not batt.get('on_external_power'):
                                home_idle_since = None
                            else:
                                acts = session.shell('dumpsys', 'activity', 'activities', check=True, timeout=8)
                                if not is_home_only(acts):
                                    home_idle_since = None
                                else:
                                    now_mono = clock()
                                    if home_idle_since is None:
                                        home_idle_since = now_mono
                                    elapsed = max(0.0, now_mono - home_idle_since)
                                    if elapsed < grace_seconds:
                                        pause = poll_active
                                    elif mstate == 'mounted':
                                        pause = poll_active
                                    elif mstate == 'clear':
                                        # Immediately revalidate presence and reservation right before sleeping.
                                        from session import headset_reserved
                                        if headset_reserved(session):
                                            saw_asleep = False
                                            reset_wake(mark_asleep=False)
                                        else:
                                            confirm_state = read_mount_state()
                                            if confirm_state == 'worn':
                                                worn_this_wake = True
                                                home_idle_since = None
                                                if report:
                                                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'event': 'worn_detected'})
                                            elif confirm_state == 'mounted':
                                                pause = poll_active
                                            elif confirm_state != 'clear':
                                                home_idle_since = None
                                            elif not headset_reserved(session):
                                                power_key(session, 'KEYCODE_SLEEP', 'Turn screens off when idle', 'the headset rested on the Home with nobody wearing it', timeout=8)
                                                sleep_sent_for_wake = True
                                                if report:
                                                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'event': 'sleep_sent', 'elapsed_s': round(elapsed, 1)})
            except Exception as exc:
                known['headset'] = False
                saw_asleep = False
                reset_wake(mark_asleep=False)
                if report:
                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'event': 'poll_error', 'error': str(exc)[:200]})
            sleep(pause)
    finally:
        if report:
            report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'event': 'guard_stopped'})


# A warm-up ends without a word in the headset (no «The session was stopped from the PC», no «The visor is warm…» or
# «Warm-up stopped…»): the owner is told so with stop.quiet.


def _stop_owner(owner_proc, owner_dir, *, wait_seconds=25, dir_wait_seconds=5.0, sleep=time.sleep, clock=time.monotonic,
                quiet=False):
    if owner_proc is None:
        return True
    # Wait briefly for owner.py to create owner_dir (it uses exist_ok=False, so never pre-create it).
    dir_deadline = clock() + dir_wait_seconds
    wrote = False
    while not wrote:
        if owner_proc.poll() is not None:
            return owner_proc.returncode == 0
        if owner_dir.is_dir():
            try:
                if quiet:
                    (owner_dir / 'stop.quiet').write_text('Quiet', encoding='ascii')
                (owner_dir / 'stop.request').write_text('Headset Care stop', encoding='ascii')
                wrote = True
                break
            except OSError:
                pass
        if clock() >= dir_deadline:
            break
        sleep(0.1)
    try:
        owner_proc.wait(timeout=wait_seconds)
        return owner_proc.returncode == 0
    except subprocess.TimeoutExpired:
        try:
            owner_proc.terminate()
            owner_proc.wait(timeout=5)
        except Exception:
            pass
        return False


def run_timed_mode(mode, minutes, *, with_panels=False, stop_file=None, progress=None,
                   save_prefs=False, config_path=None, session_factory=None,
                   panels_factory=None, verify_build_fn=None, battery_guard_fn=None,
                   popen=subprocess.Popen, poll_seconds=4.0, sleep=time.sleep, clock=time.monotonic):
    """Run Anti-fog Warm-up (default OLEDs off) or Timed Panels Always On (strict 1..30 min absolute cap).

    Uses the standard Session + owner.py (--tracking 1, restoring baseline on stop) + headset-reserva.json
    + PanelsOff lifecycle so Take back headset control and crash recovery work identically to every other session.
    """
    validate_duration(mode, minutes, with_panels=(with_panels if mode == 'warmup' else True))
    if mode == 'panels_on':
        with_panels = True
    total_seconds = minutes * 60

    from session import ROOT, Session, utc, verify_build, write_reservation
    from headset_battery import guard_refusal
    if panels_factory is None:
        from panels_off import PanelsOff as panels_factory
    if verify_build_fn is None:
        verify_build_fn = verify_build
    if battery_guard_fn is None:
        battery_guard_fn = guard_refusal

    if save_prefs and mode == 'warmup':
        set_prefs(warmup_minutes=minutes, warmup_with_panels=with_panels, config_path=config_path)

    verify_build_fn()
    cleanup_reserve = min(40.0, max(25.0, float(total_seconds) * 0.4))
    owner_seconds = max(10, int(total_seconds - cleanup_reserve))
    s = session_factory(owner_seconds) if session_factory else Session('home', bridge=False, seconds=owner_seconds)
    identity = s.identity()
    from session import headset_reserved
    if headset_reserved(s):  # here or in another checkout of this repository
        raise RuntimeError('The headset is in use by another session; nothing was changed.')

    batt_dump = s.shell('dumpsys', 'battery', timeout=8)
    refusal = battery_guard_fn(batt_dump)
    if refusal:
        raise RuntimeError('Nothing was changed: ' + refusal)
    batt_initial = parse_battery(batt_dump)

    s.output.mkdir(parents=True, exist_ok=False)
    label = ('Anti-fog warm-up (' + ('OLED panels ON' if with_panels else 'CPU/GPU only, OLED panels OFF') + f', {minutes} min)'
             if mode == 'warmup' else f'Timed panels always on ({minutes} min dev timer)')
    write_reservation(s.reservation, {
        'sessao': s.id,
        'projeto': 'PDFM_MANAGER',
        'inicio_utc': utc(),
        'fim_previsto_utc': (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=total_seconds)).isoformat(),
        'o_que_vai_mudar': label + '; restore baseline on stop',
    })
    s.reserved = True

    stop_path = Path(stop_file) if stop_file else None
    session_stop = s.output / 'stop.request'
    owner_dir = s.output / 'owner'
    owner_proc = None
    owner_logs = []
    panels_holder = None
    start_thermals = {}
    end_thermals = {}
    last_power_mode = 'Unknown'
    stop_reason = 'completed'
    safety_message = None
    popen_time = None
    hard_deadline = None
    cleanup_start = None
    cleanup_s = 0.0
    owner_restored = False
    panels_restored = True
    started = False

    def stop_requested():
        return (stop_path is not None and stop_path.exists()) or session_stop.exists()

    try:
        (s.output / 'session.json').write_text(json.dumps({
            'session': s.id, 'mode': mode, 'with_panels': with_panels,
            'minutes': minutes, 'started': utc(), 'ended': None,
        }, indent=2), encoding='utf-8')

        start_thermals = read_thermals(s.shell, timeout=8)
        end_thermals = start_thermals
        if not has_valid_thermals(start_thermals):
            stop_reason = 'start_failed'
            raise RuntimeError('Headset temperatures could not be read; nothing was started.')
        last_power_mode = read_display_power_mode(s.shell, timeout=8)

        # Enforce all Care thermal limits BEFORE launching owner.py (never wake or start when already at/above limits).
        check_start_thermals = dict(start_thermals)
        batt_dump_c = batt_initial.get('temperature_c')
        if batt_dump_c is not None and (check_start_thermals.get('battery_c') is None or batt_dump_c > check_start_thermals['battery_c']):
            check_start_thermals['battery_c'] = batt_dump_c
        initial_cutoff_reason, initial_cutoff_msg = classify_thermal_cutoff(
            check_start_thermals, mode=mode, with_panels=with_panels,
        )
        if not initial_cutoff_reason and mode == 'warmup' and (start_thermals.get('visor_c') or 0) >= WARM_ENOUGH_VISOR_C:
            initial_cutoff_reason = 'already_warm'
            initial_cutoff_msg = 'the front visor is already warm (%.0f °C), so it does not need warming.' % start_thermals['visor_c']
        if initial_cutoff_reason:
            stop_reason = initial_cutoff_reason
            safety_message = initial_cutoff_msg
        else:
            import transport
            owner_env = transport.owner_env(s)
            for name in ('owner.stdout.txt', 'owner.stderr.txt'):
                owner_logs.append((s.output / name).open('w', encoding='utf-8'))
            popen_time = clock()
            hard_deadline = popen_time + float(total_seconds)
            loop_deadline = popen_time + max(10.0, float(total_seconds) - cleanup_reserve)
            started = True
            owner_proc = popen(
                [sys.executable, '-B', str(ROOT / 'HeadsetLauncher/Mouse/owner.py'),
                 '--execute', '--tracking', '1', '--seconds', str(owner_seconds),
                 '--parent-pid', str(os.getpid()), '--output', str(owner_dir), '--no-runtime-dump'],
                stdout=owner_logs[0], stderr=owner_logs[1], env=owner_env, creationflags=NO_WINDOW,
            )
            # Wait for owner ready.json inside the absolute deadline
            ready_deadline = min(popen_time + 30.0, loop_deadline)
            ready_file = owner_dir / 'ready.json'
            while not ready_file.exists():
                if stop_requested():
                    stop_reason = 'user_stopped'
                    break
                if owner_proc.poll() is not None:
                    raise RuntimeError(s._owner_stop_reason() if hasattr(s, '_owner_stop_reason') else 'Headset owner stopped before becoming ready.')
                if clock() >= ready_deadline:
                    raise RuntimeError('Headset owner did not become ready in time.')
                sleep(0.25)

            if stop_reason == 'completed':
                if not with_panels:
                    panels_holder = panels_factory(s).start()
                    settle_deadline = min(clock() + 3.0, loop_deadline)
                    while clock() < settle_deadline:
                        if getattr(panels_holder, 'report', {}).get('turned_off'):
                            break
                        if stop_requested():
                            stop_reason = 'user_stopped'
                            break
                        sleep(0.15)
                missing_reads = 0
                effective_budget = max(10.0, float(total_seconds) - cleanup_reserve)
                # Warm-up is for before the headset goes on: if someone puts it on, stop and give the picture back.
                try:
                    care_since_epoch = read_headset_epoch(s.shell, timeout=5) if mode == 'warmup' else None
                except Exception:
                    care_since_epoch = None
                while True:
                    if stop_requested():
                        stop_reason = 'user_stopped'
                        break
                    if owner_proc.poll() is not None:
                        stop_reason = 'owner_ended'
                        break
                    rem = loop_deadline - clock()
                    if rem <= 0.0:
                        stop_reason = 'completed' if mode == 'warmup' else 'timer_expired'
                        break
                    try:
                        cur_thermals = read_thermals(s.shell, timeout=max(1.0, min(8.0, rem)))
                    except Exception:
                        cur_thermals = None
                    rem_after_therm = loop_deadline - clock()
                    if rem_after_therm <= 0.0:
                        if has_valid_thermals(cur_thermals):
                            end_thermals = cur_thermals
                            cutoff_reason, cutoff_msg = classify_thermal_cutoff(end_thermals, mode=mode, with_panels=with_panels)
                            if cutoff_reason:
                                stop_reason = cutoff_reason
                                safety_message = cutoff_msg
                                break
                        stop_reason = 'completed' if mode == 'warmup' else 'timer_expired'
                        break
                    try:
                        last_power_mode = read_display_power_mode(s.shell, timeout=max(1.0, min(8.0, rem_after_therm)))
                    except Exception:
                        pass
                    if not has_valid_thermals(cur_thermals):
                        missing_reads += 1
                        if missing_reads >= 2:
                            stop_reason = 'telemetry_lost'
                            safety_message = 'Headset temperatures could not be read twice in a row; stopped for safety.'
                            break
                    else:
                        missing_reads = 0
                        end_thermals = cur_thermals
                        elapsed = max(0.0, clock() - popen_time)
                        remaining = max(0.0, loop_deadline - clock())
                        delta_v = (round(end_thermals['visor_c'] - start_thermals['visor_c'], 1)
                                   if end_thermals.get('visor_c') is not None and start_thermals.get('visor_c') is not None else None)
                        if progress:
                            progress({
                                'mode': mode,
                                'with_panels': with_panels,
                                'elapsed_s': round(elapsed, 1),
                                'remaining_s': round(remaining, 1),
                                'total_s': round(effective_budget, 1),
                                'requested_s': total_seconds,
                                'visor_c': end_thermals.get('visor_c'),
                                'visor_max_c': end_thermals.get('visor_max_c'),
                                'cpu_c': end_thermals.get('cpu_c'),
                                'gpu_c': end_thermals.get('gpu_c'),
                                'battery_c': end_thermals.get('battery_c'),
                                'delta_visor_c': delta_v,
                                'power_mode': last_power_mode,
                            })
                        cutoff_reason, cutoff_msg = classify_thermal_cutoff(end_thermals, mode=mode, with_panels=with_panels)
                        if cutoff_reason:
                            stop_reason = cutoff_reason
                            safety_message = cutoff_msg
                            break
                    if mode == 'warmup' and put_on_since(s.shell, care_since_epoch):
                        stop_reason = 'put_on'
                        safety_message = 'The headset was put on, so the warm-up stopped and the picture is back.'
                        break
                    if clock() >= loop_deadline:
                        stop_reason = 'completed' if mode == 'warmup' else 'timer_expired'
                        break
                    slice_end = min(clock() + poll_seconds, loop_deadline)
                    while clock() < slice_end:
                        if stop_requested() or owner_proc.poll() is not None:
                            break
                        sleep(min(0.5, max(0.05, slice_end - clock())))
    except Exception:
        if stop_reason == 'completed':
            stop_reason = 'start_failed' if owner_proc is None else 'error'
        raise
    finally:
        cleanup_start = clock()
        if owner_proc is None and panels_holder is None:
            owner_restored = True
            panels_restored = True
        else:
            if panels_holder is not None:
                try:
                    panels_restored = bool(panels_holder.stop())
                except Exception:
                    panels_restored = False
            stop_wait = 25.0
            dir_wait = 5.0
            if hard_deadline is not None:
                rem_hard = hard_deadline - clock()
                stop_wait = max(1.0, min(25.0, rem_hard))
                dir_wait = min(5.0, max(0.5, stop_wait / 4.0))
            owner_restored = _stop_owner(
                owner_proc, owner_dir, wait_seconds=stop_wait, dir_wait_seconds=dir_wait,
                sleep=sleep, clock=clock, quiet=(mode == 'warmup'),
            )
        cleanup_end = clock()
        cleanup_s = round(max(0.0, cleanup_end - cleanup_start), 1)
        restored = bool(owner_restored and panels_restored)
        for handle in owner_logs:
            try:
                handle.close()
            except OSError:
                pass
        try:
            (s.output / 'session.json').write_text(json.dumps({
                'session': s.id, 'mode': mode, 'with_panels': with_panels,
                'minutes': minutes, 'started_owner': started, 'stop_reason': stop_reason,
                'owner_restored': owner_restored, 'panels_restored': panels_restored,
                'restored': restored, 'ended': utc(),
            }, indent=2), encoding='utf-8')
        except OSError:
            pass
        if restored:
            try:
                if s.reservation.exists() and json.loads(s.reservation.read_text(encoding='utf-8-sig')).get('sessao') == s.id:
                    s.reservation.unlink()
            except OSError:
                pass

    effective_s = round(max(0.0, (cleanup_start - popen_time) if popen_time is not None else 0.0), 1)
    total_elapsed_s = round(max(0.0, (cleanup_end - popen_time) if popen_time is not None else 0.0), 1)
    within_cap = bool(total_elapsed_s <= float(total_seconds) + 0.05)
    delta_visor = (round(end_thermals['visor_c'] - start_thermals['visor_c'], 1)
                   if end_thermals.get('visor_c') is not None and start_thermals.get('visor_c') is not None else None)
    return {
        'mode': mode,
        'minutes': minutes,
        'with_panels': with_panels,
        'started': started,
        'requested_s': total_seconds,
        'effective_s': effective_s,
        'cleanup_s': cleanup_s,
        'total_elapsed_s': total_elapsed_s,
        'within_cap': within_cap,
        'elapsed_s': effective_s,
        'stop_reason': stop_reason,
        'safety_message': safety_message,
        'identity': identity,
        'start_thermals': start_thermals,
        'end_thermals': end_thermals,
        'delta_visor_c': delta_visor,
        'last_power_mode': last_power_mode,
        'owner_restored': bool(owner_restored),
        'panels_restored': bool(panels_restored),
        'restored': bool(owner_restored and panels_restored),
    }


def _parse_bool(value):
    low = str(value).strip().lower()
    if low in ('1', 'true', 'yes', 'on'):
        return True
    if low in ('0', 'false', 'no', 'off'):
        return False
    raise ValueError('Expected true or false, got: ' + str(value))


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description=(
            'Headset Care utilities: Anti-fog Warm-up, Display Protection (Panels Always Off), '
            'and Overnight Always-On (one JSON line reply).\n\n'
            'Examples:\n'
            '  python headset_care.py --action status\n'
            '  python headset_care.py --action warmup --minutes 3\n'
            '  python headset_care.py --action warmup --minutes 3 --with-panels\n'
            '  python headset_care.py --action set-panels-off --enabled true\n'
            '  python headset_care.py --action set-always-on --enabled true\n'
            '  python headset_care.py --action watch-panels-off'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--action', required=True,
                        choices=['status', 'warmup', 'set-panels-off', 'set-always-on', 'set-prefs', 'watch-panels-off'])
    parser.add_argument('--offline', action='store_true', help='status: return saved preferences only without contacting the headset.')
    parser.add_argument('--minutes', type=int, help='Duration in minutes (warmup: 1..10, or 1..8 with panels).')
    parser.add_argument('--with-panels', action='store_true', help='warmup: also turn OLED panels on (warms faster; off avoids OLED wear).')
    parser.add_argument('--enabled', help='set-panels-off / set-always-on: true or false.')
    parser.add_argument('--pair-panels-off', help='set-always-on: optionally also set panels_always_off (true or false).')
    parser.add_argument('--save-prefs', action='store_true', help='warmup: save chosen duration/options as defaults.')
    parser.add_argument('--stop-file', help='warmup: stop cooperatively when this file exists.')
    parser.add_argument('--progress', action='store_true', help='warmup: emit PFDM_CARE_PROGRESS JSON lines on stderr.')
    args = parser.parse_args(argv)
    try:
        if args.action == 'status':
            result = status(include_live=not args.offline)
        elif args.action == 'set-panels-off':
            if args.enabled is None:
                raise ValueError('--enabled true|false is required.')
            result = set_panels_off(_parse_bool(args.enabled))
        elif args.action == 'set-prefs':
            result = set_prefs(
                warmup_minutes=args.minutes if args.minutes is not None else None,
                warmup_with_panels=True if args.with_panels else None,
            )
        elif args.action == 'set-always-on':
            if args.enabled is None:
                raise ValueError('--enabled true|false is required.')
            from session import Session, ANY
            s = Session('home', bridge=False)
            s.firmware_policy = ANY
            pair = None if args.pair_panels_off is None else _parse_bool(args.pair_panels_off)
            result = set_always_on(s, _parse_bool(args.enabled), pair_panels_off=pair)
        elif args.action == 'watch-panels-off':
            from session import Session, ANY
            s = Session('home', bridge=False)
            s.firmware_policy = ANY
            closed = threading.Event()
            threading.Thread(target=lambda: (sys.stdin.read(), closed.set()), daemon=True).start()
            print(json.dumps({'success': True, 'result': {'state': 'watching'}}), flush=True)
            log_path = STATE / 'panels-off-guard.log'

            def report(row):
                print(json.dumps({'care': row}), flush=True)
                try:
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    if log_path.exists() and log_path.stat().st_size > 512 * 1024:
                        tail = log_path.read_bytes()[-(256 * 1024):]
                        nl = tail.find(b'\n')
                        log_path.write_bytes(tail[nl + 1:] if nl >= 0 else tail)
                    with log_path.open('a', encoding='utf-8') as f:
                        f.write(json.dumps(row) + '\n')
                except OSError:
                    pass

            watch_panels_off(s, closed.is_set, sleep=closed.wait, report=report)
            return 0
        else:
            mode = 'warmup'
            cfg = load_config()
            minutes = args.minutes if args.minutes is not None else cfg['warmup_minutes']
            emit = (lambda payload: print('PFDM_CARE_PROGRESS ' + json.dumps(payload, ensure_ascii=False), file=sys.stderr, flush=True)) if args.progress else None
            result = run_timed_mode(
                mode, minutes, with_panels=bool(args.with_panels),
                stop_file=args.stop_file, progress=emit, save_prefs=bool(args.save_prefs),
            )
            if not result.get('restored'):
                print(json.dumps({
                    'success': False,
                    'error': 'Stopped, but restoring the headset was not confirmed. Use the "Take back headset control" button.',
                    'result': result,
                }, ensure_ascii=False), flush=True)
                return 1
            if result.get('started') is False and result.get('stop_reason') in ('thermal_safety_cutoff', 'already_warm'):
                msg = result.get('safety_message') or 'Thermal safety limit already reached.'
                print(json.dumps({
                    'success': False,
                    'error': 'Nothing was started: ' + msg,
                    'result': result,
                }, ensure_ascii=False), flush=True)
                return 1
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False), flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
