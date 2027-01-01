"""Work behind the launcher's Advanced settings window. One action per run; the answer is one JSON line.

    --action limits                      the values this headset accepts, the defaults and what has been tried
    --action state                       what the headset has now (read only) and the ping from this PC
    --action apply --values JSON         check, apply CPU/GPU/Home values, read back, remember the session choices
    --action test --values JSON          measure the connection as it is, then with the chosen Wi-Fi mode
    --action read-home                   ask Home for the GPU maximum and its eye picture; nothing is applied
    --action profiles [--save N --values JSON | --delete N | --load N]
    --action hold-wifi                   keep the Wi-Fi in low latency until this program's input closes

Importing this module starts nothing.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

import advanced_settings as adv

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / 'state'
PROFILES = STATE / 'advanced-profiles.json'
CURRENT = STATE / 'advanced-current.json'
IMMERSION_KEY = 'SpatialHome_ImmersiveLeve'
HOME_PACKAGE = 'com.yvr.spatialhome'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SCOPES = {
    'all': tuple(adv.DEFAULTS.keys()),
    'home': ('render_scale', 'immersion'),
    'performance': ('cpu_max_khz', 'gpu_max_hz', 'cpu_level', 'gpu_level'),
    'wifi': ('wifi', 'pause_box_discovery', 'video_bit_rate_mbit', 'picture_queue'),
}


class TestCancelled(Exception):
    """Raised when a connection test is cancelled via stop_file."""
    def __init__(self, message, *, restored=True):
        super().__init__(message)
        self.restored = bool(restored)


def ping_times(text):
    """The answer times in what Windows' ping printed, in any Windows language: the number just before TTL=, which is
    written the same everywhere ("time=3ms TTL=64", "Zeit<1ms TTL=64", "temps=3 ms TTL=64")."""
    return [int(value) for value in re.findall(r'[=<]\s*(\d+)[^\d=<\r\n]*TTL=', text or '')]


def ping(host, count=10, run=subprocess.run, cancelled=None):
    """Ping from this PC: median, the value only one in ten exceeds, and how many were lost."""
    if cancelled is None:
        done = run(['ping', '-n', str(count), '-w', '1000', host], capture_output=True, text=True, errors='replace', timeout=count * 2 + 10, creationflags=NO_WINDOW)
        times = sorted(ping_times(done.stdout))
    else:
        times = []
        remaining = int(count)
        while remaining > 0:
            if cancelled():
                raise TestCancelled('Connection test cancelled. Nothing was left changed on the headset.')
            chunk = min(2, remaining)
            done = run(['ping', '-n', str(chunk), '-w', '1000', host], capture_output=True, text=True, errors='replace', timeout=chunk * 2 + 10, creationflags=NO_WINDOW)
            times.extend(ping_times(done.stdout))
            remaining -= chunk
        times.sort()
    if not times:
        return {'answered': 0, 'sent': count}
    return {'answered': len(times), 'sent': count, 'median_ms': times[len(times) // 2],
            'worst_one_in_ten_ms': times[min(len(times) - 1, int(len(times) * .9))], 'max_ms': times[-1]}


def wifi_state(text):
    """From `dumpsys wifi`: whether something asks the Wi-Fi to stay awake now."""
    requests = re.search(r'mPowerSaveDisableRequests (\d+)', text)
    held = re.search(r'Locks held:\s*\n\s*WifiLock\{', text) is not None
    return {'low_latency': bool(held or (requests and int(requests[1]) > 0)),
            'held_by_manager': 'WifiLock{pfdm-control' in text}


def battery_state(text):
    def number(key):
        found = re.search(r'^\s*' + key + r':\s*(-?\d+)', text, re.M)
        return int(found[1]) if found else None
    temperature = number('temperature')
    return {'level': number('level'), 'temperature_c': None if temperature is None else temperature / 10,
            'on_external_power': bool(re.search(r'(AC|USB|Wireless) powered: true', text))}


NEEDS_WIFI = 'This test measures the Wi-Fi connection. Choose Wi-Fi in the main window, then test again.'


def host_of(endpoint):
    """The headset's Wi-Fi address, or None over the USB cable, where the endpoint is the serial number."""
    host, _, port = endpoint.rpartition(':')
    return host if host and port.isdecimal() else None


def read_state(session, *, do_ping=True):
    import energy_profile
    import session_resources
    session.identity()
    cpu = energy_profile.read_cpu(session)
    immersion = session.shell('settings', 'get', 'system', IMMERSION_KEY)
    wifi_raw = session.adb_run('shell', 'dumpsys', 'wifi', timeout=20)
    wifi = wifi_state(wifi_raw)
    wifi['manager_locks'] = wifi_raw.count('WifiLock{pfdm-control')
    wifi['background_hold'] = bool(wifi['held_by_manager'] and session_resources.wifi_hold_owner_alive(STATE / 'wifi-hold-pending.json'))
    state = {'cpu_max_khz': [cpu['policy0']['max_khz'], cpu['policy2']['max_khz']],
             'immersion': int(immersion) if immersion.isdecimal() else None,
             # Home writes its level the first time someone changes it; a new headset answers 'null'.
             'immersion_unset': immersion.strip() == 'null',
             'wifi': wifi,
             'battery': battery_state(session.shell('dumpsys', 'battery'))}
    if do_ping:
        host = host_of(session.endpoint)
        state['ping'] = ping(host, 8) if host else {'needs_wifi': True}
    return state


def _read_current_raw():
    try:
        data = json.loads(CURRENT.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_UNSET = object()


def _read_home_pid(session):
    try:
        out = (session.shell('pidof', 'com.yvr.spatialhome', check=False) or '').strip()
        if out and out.split()[0].isdigit():
            return out.split()[0]
    except Exception:
        pass
    return None


def _write_current(merged, *, home_scale_boot=_UNSET, home_scale_pid=_UNSET, home_scale_unconfirmed=_UNSET):
    payload = dict(merged)
    raw = _read_current_raw()
    if home_scale_boot is _UNSET:
        if raw.get('home_scale_boot') is not None:
            payload['home_scale_boot'] = str(raw['home_scale_boot'])
    elif home_scale_boot is not None:
        payload['home_scale_boot'] = str(home_scale_boot)
    if home_scale_pid is _UNSET:
        if raw.get('home_scale_pid') is not None:
            payload['home_scale_pid'] = str(raw['home_scale_pid'])
    elif home_scale_pid is not None:
        payload['home_scale_pid'] = str(home_scale_pid)
    if home_scale_unconfirmed is _UNSET:
        if raw.get('home_scale_unconfirmed') is True:
            payload['home_scale_unconfirmed'] = True
    elif home_scale_unconfirmed is True:
        payload['home_scale_unconfirmed'] = True
    STATE.mkdir(parents=True, exist_ok=True)
    CURRENT.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')


def _scale_matches(reported, requested_pct):
    if reported is None or isinstance(reported, bool):
        return False
    try:
        val = float(reported)
    except (TypeError, ValueError):
        return False
    pct = val * 100.0 if val <= 2.0 else val
    return abs(pct - float(requested_pct)) <= 1.0


def remembered():
    """The picture and Wi-Fi choices the next control session uses; the defaults when nothing was saved."""
    raw = _read_current_raw()
    filtered = {k: v for k, v in raw.items() if k in adv.DEFAULTS}
    try:
        return adv.validate(filtered)
    except ValueError:
        return dict(adv.DEFAULTS)


def apply(session, values, *, energy=None, immersion=None, scope='all', read_home_fn=None):
    """Apply and read back. When scope is 'home', 'performance', or 'wifi', only that section's keys are applied
    and updated in advanced-current.json; untouched settings on the headset and in other tabs are preserved."""
    import energy_profile
    if scope not in SCOPES:
        raise ValueError('Unknown apply scope: ' + str(scope))
    if not isinstance(values, dict):
        raise ValueError('Settings must be a table.')
    allowed_keys = set(SCOPES[scope])
    if scope != 'all':
        extra = set(values) - allowed_keys
        if extra:
            raise ValueError('Setting outside scope ' + scope + ': ' + ', '.join(sorted(extra)))
        base = remembered()
        merged = adv.validate({**base, **values})
    else:
        base = remembered()
        merged = adv.validate(values)

    if scope == 'wifi':
        _write_current(merged)
        return {'scope': 'wifi', 'untried': adv.untried(merged), 'values': merged, 'confirmed': True}

    session.identity()
    # Refuse before anything is written: the power-mode step below would refuse a headset in use or one its
    # owner's battery guard rejects.
    from session import headset_reserved
    if headset_reserved(session):  # here or in another checkout of this repository
        raise RuntimeError('The headset is in use by another session; nothing was changed.')
    from headset_battery import guard_refusal
    refusal = guard_refusal(session.shell('dumpsys', 'battery'))
    if refusal:
        raise RuntimeError('Nothing was changed: ' + refusal + ' This needs enough battery and a normal temperature.')

    result = {'scope': scope, 'untried': adv.untried(merged)}
    applied = None
    current_boot = getattr(session, 'boot', None)

    if scope == 'all':
        before = session.shell('settings', 'get', 'system', IMMERSION_KEY)
        changed = str(merged['immersion']) != before
        energy_profile.PROFILES['custom'] = adv.energy_profile(merged)
        try:
            applied = (energy or energy_profile.apply)('custom')
        finally:
            energy_profile.PROFILES.pop('custom', None)
        if changed:
            try:
                answer = (immersion or energy_profile.set_immersion)(merged['immersion'])['immersion']
                result['immersion_in_home'] = answer.get('after')
            except Exception as exc:
                result['immersion_in_home'] = None
                result['immersion_error'] = str(exc)[:300]
        result['energy'] = energy_profile.flat(applied)
        result['home'] = home_values(applied)
        result['values'] = merged
        result['state'] = read_state(session, do_ping=False)
        scale_read = (result.get('home') or {}).get('render_scale')
        if scale_read is not None:
            scale_confirmed = _scale_matches(scale_read, merged['render_scale'])
        else:
            scale_confirmed = (merged['render_scale'] == adv.DEFAULTS['render_scale'])
        cpu_ok = (result['state']['cpu_max_khz'] == [merged['cpu_max_khz']] * 2)
        immersion_ok = (result['state']['immersion'] == merged['immersion']
                        and (not changed or result['immersion_in_home'] == merged['immersion']))
        gpu_ok = (applied.get('gpu_confirmed') is not False)
        result['confirmed'] = bool(cpu_ok and immersion_ok and gpu_ok and scale_confirmed)
        to_save = dict(merged)
        if not scale_confirmed:
            to_save['render_scale'] = base['render_scale']
            after_boot = None
            after_pid = None
            unconfirmed_flag = True
        else:
            after_boot = current_boot
            after_pid = _read_home_pid(session)
            unconfirmed_flag = False
        if changed and not immersion_ok:
            to_save['immersion'] = base['immersion']
        if not cpu_ok:
            to_save['cpu_max_khz'] = base['cpu_max_khz']
        _write_current(to_save, home_scale_boot=after_boot, home_scale_pid=after_pid,
                       home_scale_unconfirmed=unconfirmed_flag)
        return result

    if scope == 'performance':
        perf_profile = {name: merged[name] for name in ('cpu_level', 'gpu_level', 'cpu_max_khz', 'gpu_max_hz')}
        energy_profile.PROFILES['custom'] = perf_profile
        try:
            applied = (energy or energy_profile.apply)('custom')
        finally:
            energy_profile.PROFILES.pop('custom', None)
        result['energy'] = energy_profile.flat(applied)
        result['home'] = home_values(applied)
        result['values'] = merged
        result['state'] = read_state(session, do_ping=False)
        result['confirmed'] = (result['state']['cpu_max_khz'] == [merged['cpu_max_khz']] * 2
                               and applied.get('gpu_confirmed') is not False)
        # Applying performance limits without render_scale resets live Home scale, so clear cached Home markers.
        _write_current(merged if result['confirmed'] else base,
                       home_scale_boot=None, home_scale_pid=None, home_scale_unconfirmed=False)
        return result

    # scope == 'home': apply only render_scale (if changed, unconfirmed, after reboot, or after any Home restart, preserving live CPU/GPU) and immersion.
    before = session.shell('settings', 'get', 'system', IMMERSION_KEY)
    immersion_changed = ('immersion' in values) and (str(merged['immersion']) != before)
    raw_before = _read_current_raw()
    saved_boot = raw_before.get('home_scale_boot')
    saved_pid = raw_before.get('home_scale_pid')
    saved_unconfirmed = bool(raw_before.get('home_scale_unconfirmed'))
    live_pid = _read_home_pid(session)
    boot_changed = (current_boot is not None and str(saved_boot) != str(current_boot))
    pid_changed = (live_pid is not None and str(saved_pid) != str(live_pid))
    scale_changed = ('render_scale' in values) and (
        merged['render_scale'] != base['render_scale']
        or saved_unconfirmed
        or (merged['render_scale'] != adv.DEFAULTS['render_scale'] and (boot_changed or pid_changed or saved_boot is None))
    )
    if scale_changed:
        live_cpu = energy_profile.read_cpu(session)
        live_levels = energy_profile.read_levels(session)
        live_home = (read_home_fn or energy_profile.read_home)()
        live_flat = home_values(live_home) if isinstance(live_home, dict) else {}
        cpu_max = (live_cpu.get('policy0') or {}).get('max_khz')
        if cpu_max not in adv.CPU_STEPS_KHZ:
            cpu_max = base['cpu_max_khz']
        gpu_max = live_flat.get('gpu_max_hz')
        if gpu_max not in adv.GPU_STEPS_HZ:
            gpu_max = base['gpu_max_hz']
        cpu_lvl = live_levels.get('cpu') if isinstance(live_levels, dict) and live_levels.get('cpu') in adv.CPU_LEVELS else base['cpu_level']
        gpu_lvl = live_levels.get('gpu') if isinstance(live_levels, dict) and live_levels.get('gpu') in adv.GPU_LEVELS else base['gpu_level']
        energy_profile.PROFILES['custom'] = {
            'cpu_level': cpu_lvl, 'gpu_level': gpu_lvl, 'cpu_max_khz': cpu_max, 'gpu_max_hz': gpu_max,
            'render_scale': merged['render_scale']
        }
        try:
            applied = (energy or energy_profile.apply)('custom')
        finally:
            energy_profile.PROFILES.pop('custom', None)
        result['home'] = home_values(applied)
    if immersion_changed:
        try:
            answer = (immersion or energy_profile.set_immersion)(merged['immersion'])['immersion']
            result['immersion_in_home'] = answer.get('after')
        except Exception as exc:
            result['immersion_in_home'] = None
            result['immersion_error'] = str(exc)[:300]
    scale_confirmed = (not scale_changed) or _scale_matches((result.get('home') or {}).get('render_scale'), merged['render_scale'])
    result['values'] = merged
    result['state'] = read_state(session, do_ping=False)
    immersion_ok = ('immersion' not in values   # nothing was sent, so there is nothing to confirm
                    or (result['state']['immersion'] == merged['immersion']
                        and (not immersion_changed or result['immersion_in_home'] == merged['immersion'])))
    gpu_ok = (applied is None or applied.get('gpu_confirmed') is not False)
    result['confirmed'] = bool(immersion_ok and gpu_ok and scale_confirmed)

    to_save = dict(merged)
    if scale_changed and not scale_confirmed:
        # Never persist an unconfirmed render_scale or keep stale boot/pid markers so a repeat Apply always retries.
        to_save['render_scale'] = base['render_scale']
        after_boot = None
        after_pid = None
        unconfirmed_flag = True
    elif result['confirmed'] and ('render_scale' in values):
        after_boot = current_boot
        after_pid = _read_home_pid(session)
        unconfirmed_flag = False
    else:
        after_boot = saved_boot
        after_pid = saved_pid
        unconfirmed_flag = saved_unconfirmed
    if immersion_changed and not immersion_ok:
        to_save['immersion'] = base['immersion']
    _write_current(to_save, home_scale_boot=after_boot, home_scale_pid=after_pid,
                   home_scale_unconfirmed=unconfirmed_flag)
    return result


def home_values(result):
    """The GPU maximum and Home's eye picture from an energy_profile result, for the window."""
    import energy_profile
    flat = energy_profile.flat(dict(result))
    render = result.get('render') or {}
    return {'gpu_max_hz': flat.get('gpu_max_hz'), 'eye': render.get('eye'), 'render_scale': render.get('scale')}


def read_home(read=None):
    import energy_profile
    return home_values((read or energy_profile.read_home)())


def connection_test(session, values, *, seconds=20, sleep=time.sleep, drops=None, stop_file=None, progress=None):
    """Ping, then short data drops (wifi_drops.py), as the headset is now and then with the chosen Wi-Fi mode.
    The lock is released before returning."""
    from wifi_latency import WifiLowLatency
    import wifi_drops
    values = adv.validate(values)
    session.identity()
    host = host_of(session.endpoint)
    if not host:
        raise RuntimeError(NEEDS_WIFI)
    stop_path = Path(stop_file) if stop_file else None
    cancelled = (lambda: stop_path.exists()) if stop_path else None

    def check_cancel():
        if cancelled and cancelled():
            raise TestCancelled('Connection test cancelled. Nothing was left changed on the headset.')

    def notify(phase, detail):
        if progress:
            progress(phase, detail)

    if drops is None:
        def measure_drops():
            try:
                return wifi_drops.measure(session, host, seconds, cancelled=cancelled)
            except wifi_drops.CancelledError as exc:
                raise TestCancelled('Connection test cancelled. Nothing was left changed on the headset.') from exc
    else:
        measure_drops = drops

    def reading(ping_phase, ping_detail, drops_phase, drops_detail):
        check_cancel()
        notify(ping_phase, ping_detail)
        ping_result = ping(host, seconds, cancelled=cancelled)
        check_cancel()
        notify(drops_phase, drops_detail)
        drop_result = measure_drops()
        check_cancel()
        return dict(ping_result, drops=drop_result)

    result = {'wifi': values['wifi'],
              'before': reading('before_ping', 'Step 1/4: measuring current ping…',
                                'before_drops', 'Step 2/4: measuring current data drops…')}
    if values['wifi'] == 'normal':
        result['test'] = reading('after_ping', 'Step 3/4: repeating ping (Normal Wi-Fi)…',
                                 'after_drops', 'Step 4/4: repeating data drops (Normal Wi-Fi)…')
        return result
    check_cancel()
    notify('lock', 'Enabling temporary low-latency Wi-Fi lock…')
    holder = WifiLowLatency(session)
    released = False
    cancelled_exc = None
    other_exc = None
    try:
        holder.start()
        result['lock'] = holder.report['state']
        if cancelled:
            waited = 0.0
            while waited < 2.0:
                check_cancel()
                step = min(0.25, 2.0 - waited)
                sleep(step)
                waited += step
        else:
            sleep(2)
        result['test'] = reading('after_ping', 'Step 3/4: measuring ping with selected Wi-Fi mode…',
                                 'after_drops', 'Step 4/4: measuring data drops with selected Wi-Fi mode…')
    except TestCancelled as exc:
        cancelled_exc = exc
    except Exception as exc:
        other_exc = exc
    finally:
        try:
            released = bool(holder.stop())
        except Exception as stop_exc:
            released = False
            holder.report.setdefault('stop_errors', []).append(str(stop_exc))
    if cancelled_exc is not None:
        if released:
            raise TestCancelled('Connection test cancelled. The temporary Wi-Fi lock was released; nothing was left changed on the headset.', restored=True) from cancelled_exc
        detail = '; '.join(str(err) for err in (holder.report.get('stop_errors') or []) if err)
        suffix = (': ' + detail) if detail else ''
        raise TestCancelled('Connection test cancelled, but releasing the temporary Wi-Fi lock was not confirmed' + suffix + '. Use the "Take back headset control" button if needed.', restored=False) from cancelled_exc
    if other_exc is not None:
        if not released:
            detail = '; '.join(str(err) for err in (holder.report.get('stop_errors') or []) if err)
            suffix = (': ' + detail) if detail else ''
            raise RuntimeError(f'{other_exc} (temporary Wi-Fi lock release was not confirmed{suffix})') from other_exc
        raise other_exc
    result['lock_released'] = released
    if not released:
        result['lock_release_errors'] = list(holder.report.get('stop_errors') or [])
    return result


WIFI_HOLD_CHECK_SECONDS = 30.0
WIFI_HOLD_RENEW_SECONDS = 10 * 3600
WIFI_HOLD_RETRY_SECONDS = 15.0


def _host_identity():
    """This process's PID and Windows creation time (empty elsewhere or on failure)."""
    if os.name != 'nt':
        return {}
    try:
        from parent_process import current_creation_ticks
        return {'host_pid': os.getpid(), 'host_created_ticks': current_creation_ticks()}
    except Exception:
        return {}


def hold_wifi(session, *, stream=sys.stdin, holder_cls=None, check_seconds=WIFI_HOLD_CHECK_SECONDS,
              renew_seconds=WIFI_HOLD_RENEW_SECONDS, retry_seconds=WIFI_HOLD_RETRY_SECONDS,
              clock=time.monotonic, wait=None, recovery_path=None, leave=os._exit):
    """Keep the headset's Wi-Fi low-latency lock held until stdin closes, renewing proactively before the
    12-hour lease expires and re-acquiring automatically if the headset disconnects or restarts overnight.

    Retains a recovery receipt on disk while a lock is held or when release fails, preserves unconfirmed
    holders in session.previews, and exits with rc=1 if cleanup is not confirmed."""
    if holder_cls is None:
        from wifi_latency import WifiLowLatency as holder_cls

    rec_path = Path(recovery_path) if recovery_path is not None else (STATE / 'wifi-hold-pending.json')

    def _write_recovery(data):
        try:
            rec_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = rec_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
            tmp.replace(rec_path)
        except OSError:
            pass

    def _clear_recovery():
        try:
            rec_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _holder_receipt(item, *, cleanup_failed_flag=False, errors=None):
        report = getattr(item, 'report', None) or {}
        payload = {
            'token': getattr(item, 'token', None),
            'remote': getattr(item, 'remote', None),
            'pid': getattr(item, 'pid', None),
            'serial': getattr(session, 'serial', None),
            'boot': getattr(session, 'boot', None),
            'endpoint': getattr(session, 'endpoint', None),
            'state': report.get('state', 'held'),
            'cleanup_failed': bool(cleanup_failed_flag),
        }
        # The holder process itself, so Take back can tell a live Manager hold from a leftover.
        payload.update(_host_identity())
        if errors:
            payload['errors'] = [str(e) for e in errors if e]
        return payload

    closed, looking = threading.Event(), threading.Event()
    holder = None
    acquired_at = None
    cleanup_failed = False
    last_cleanup_error = None
    if wait is None:
        def _watch_stdin():
            try:
                while stream.read(1):
                    pass
            except Exception:
                pass
            finally:
                closed.set()
                # The Manager is closing and this is still looking for the headset (up to 42 s) with nothing held on it: there is
                # nothing to give back, and waiting for the search kept the Manager's window frozen.
                if looking.is_set() and holder is None and not cleanup_failed:
                    leave(0)

        threading.Thread(target=_watch_stdin, daemon=True).start()
        wait_fn = closed.wait
    else:
        wait_fn = wait

    def _stop_holder(item):
        nonlocal cleanup_failed, last_cleanup_error
        stop_ok = False
        stop_err = None
        try:
            stop_ok = bool(item.stop())
        except Exception as exc:
            stop_ok = False
            stop_err = str(exc)
        report = getattr(item, 'report', None) or {}
        report_errors = [str(e) for e in (report.get('stop_errors') or []) if e]
        if stop_err:
            report_errors.append(stop_err)
        if stop_ok and not report_errors:
            previews = getattr(session, 'previews', None)
            if isinstance(previews, list):
                try:
                    previews.remove(item)
                except ValueError:
                    pass
            if not cleanup_failed:
                _clear_recovery()
            return True
        detail = '; '.join(report_errors) or 'Wi-Fi lock stop returned False'
        cleanup_failed = True
        last_cleanup_error = detail
        _write_recovery(_holder_receipt(item, cleanup_failed_flag=True, errors=report_errors or [detail]))
        return False

    def release_current():
        nonlocal holder, acquired_at
        if holder is None:
            return True
        old = holder
        holder = None
        acquired_at = None
        return _stop_holder(old)

    def acquire(*, fresh=False):
        nonlocal holder, acquired_at, cleanup_failed, last_cleanup_error
        release_current()
        if fresh:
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
        looking.set()
        try:
            session.identity()
        finally:
            looking.clear()
        try:
            import session_resources
            from wifi_latency import verify_helper
            if rec_path.is_file():
                if session_resources.clear_wifi_hold_pending(session.shell, rec_path, verify_helper):
                    cleanup_failed = False
                    last_cleanup_error = None
            session_resources.recover_orphan_wifi(session.shell, verify_helper, min_age_seconds=30.0)
        except Exception:
            pass
        candidate = holder_cls(session)
        try:
            candidate.start()
        except Exception:
            _stop_holder(candidate)
            raise
        if candidate.held:
            holder = candidate
            acquired_at = clock()
            if not cleanup_failed:
                _write_recovery(_holder_receipt(candidate, cleanup_failed_flag=False))
            return candidate.report.get('state', 'held')
        _stop_holder(candidate)
        return candidate.report.get('state', 'not held')

    try:
        initial_state = acquire(fresh=False)
    except Exception:
        initial_state = 'waiting'
    print(json.dumps({'success': True, 'result': {'state': initial_state}}), flush=True)

    try:
        while not closed.is_set():
            if holder is not None and holder.held:
                if acquired_at is not None and (clock() - acquired_at) >= renew_seconds:
                    try:
                        acquire(fresh=False)
                    except Exception:
                        release_current()
                if wait_fn(check_seconds):
                    closed.set()
                    break
            else:
                release_current()
                if wait_fn(retry_seconds):
                    closed.set()
                    break
                if closed.is_set():
                    break
                try:
                    acquire(fresh=True)
                except Exception:
                    release_current()
    finally:
        final_ok = release_current()
    if not final_ok or cleanup_failed:
        print(json.dumps({
            'success': False,
            'event': 'cleanup_failed',
            'error': last_cleanup_error or 'Wi-Fi lock cleanup was not confirmed.',
            'recovery_file': str(rec_path),
        }, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1
    return 0


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    # The window reads the test's progress lines on stderr as UTF-8 (otherwise '…' showed as a broken character).
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description=(
            'Read or apply advanced headset speed, Wi-Fi, Home, and stream settings (one JSON line reply).\n\n'
            'Accepted keys for --values JSON (apply / test / profiles --save):\n'
            '  wifi                 normal | session | session_pcvr | always\n'
            '  pause_box_discovery  true | false\n'
            '  cpu_max_khz          supported CPU step (see --action limits)\n'
            '  gpu_max_hz           supported GPU step (see --action limits)\n'
            '  cpu_level            0..4\n'
            '  gpu_level            0..5\n'
            '  render_scale         50..100 (%)\n'
            '  immersion            0..2\n'
            '  video_bit_rate_mbit  2..24\n'
            '  picture_queue        all | two | newest\n\n'
            'Examples:\n'
            '  python advanced_cli.py --action state\n'
            '  python advanced_cli.py --action limits'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--action', required=True, choices=['limits', 'state', 'apply', 'test', 'profiles', 'hold-wifi', 'read-home'],
                        help='Operation to run (state/limits/profiles are read-only; apply/test/read-home contact the headset).')
    parser.add_argument('--values', help='JSON object with settings for apply, test, or profiles --save.')
    parser.add_argument('--scope', default='all', choices=['all', 'home', 'performance', 'wifi'],
                        help='apply: limit changes to one section (all, home, performance, or wifi).')
    parser.add_argument('--save', help='profiles: save --values under this profile name.')
    parser.add_argument('--delete', help='profiles: delete a saved profile by name.')
    parser.add_argument('--load', help='profiles: read a saved profile by name.')
    parser.add_argument('--stop-file', help='test: stop cooperatively when this file exists')
    parser.add_argument('--progress', action='store_true', help='test: write phase lines to stderr')
    args = parser.parse_args(argv)
    try:
        values = json.loads(args.values) if args.values else {}
        if args.action == 'limits':
            result = {'cpu_steps_khz': adv.CPU_STEPS_KHZ, 'gpu_steps_hz': adv.GPU_STEPS_HZ, 'defaults': adv.DEFAULTS,
                      'tried': {name: sorted(map(list, tried)) if name == 'levels' else sorted(tried) for name, tried in adv.TRIED.items()},
                      'current': remembered()}
        elif args.action == 'read-home':
            result = read_home()
        elif args.action == 'profiles':
            store = adv.Profiles(PROFILES)
            if args.save:
                store.save(args.save, values)
            if args.delete:
                store.delete(args.delete)
            result = {'names': store.names()}
            if args.load:
                result['values'] = store.load(args.load)
        elif args.action == 'apply' and args.scope == 'wifi':
            result = apply(None, values, scope='wifi')
            import workarounds
            result['wifi_now'] = workarounds.wifi_now()
        else:
            from session import Session, ANY
            session = Session('home', bridge=False)
            if args.action != 'apply':
                # Reads and the Wi-Fi low-latency lock use Android only. Apply restarts Home through
                # the power-mode step and its keep-awake lease, so it keeps the reviewed-firmware rule.
                session.firmware_policy = ANY
            if args.action == 'hold-wifi':
                return hold_wifi(session)
            if args.action == 'state':
                result = read_state(session)
            elif args.action == 'apply':
                result = apply(session, values, scope=args.scope)
                if args.scope == 'performance':
                    from energy_profile import remember_applied
                    perf_vals = {k: result['values'][k] for k in SCOPES['performance']}
                    remember_applied(dict(result, headset={'serial': session.serial, 'boot': session.boot}),
                                     values=perf_vals, scope='performance')
                elif args.scope == 'all':
                    from energy_profile import remember_applied
                    remember_applied(dict(result, headset={'serial': session.serial, 'boot': session.boot}), values=result['values'])
            else:
                emit = (lambda phase, detail: print('PFDM_TEST_PHASE ' + json.dumps({'phase': phase, 'detail': detail}, ensure_ascii=False), file=sys.stderr, flush=True)) if args.progress else None
                result = connection_test(session, values, stop_file=args.stop_file, progress=emit)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except TestCancelled as exc:
        print(json.dumps({'success': False, 'cancelled': True, 'restored': bool(exc.restored), 'error': str(exc)}, ensure_ascii=False))
        return 1
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
