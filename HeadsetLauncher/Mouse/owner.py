"""Bounded owner process for a headset session; no Windows input."""
from pathlib import Path
import importlib.util, argparse, hashlib, math, secrets, socket, subprocess, threading, queue, time, json, re, sys, os
ROOT=Path(__file__).resolve().parents[2]
_REAL_ROOT=ROOT

def recovery_module():
    path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
    if path not in sys.path:
        sys.path.insert(0, path)
    import control_recovery
    return control_recovery

def session_guard_module():
    """StandaloneControl/session_guard.py: hand tracking and the infrared light back on the headset if the PC disappears."""
    path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
    if path not in sys.path:
        sys.path.insert(0, path)
    import session_guard
    return session_guard

def session_options_path():
    """HeadsetLauncher/state/session-options.json, or a throwaway folder under a test runner (unless ROOT was patched)."""
    if ROOT != _REAL_ROOT:
        return ROOT / 'HeadsetLauncher/state/session-options.json'
    return state_file('session-options.json')

def load_session_options():
    path = str(_REAL_ROOT / 'HeadsetLauncher/StandaloneControl')
    if path not in sys.path:
        sys.path.insert(0, path)
    import session_options
    return session_options.load(session_options_path())

def sync_level_with_headset(device):
    """One choice for Level headset view, for the Manager and for the app in the headset: what the person changed on the PC
    goes to the headset's file, and what they changed in the app comes into the Manager's saved options. Done before a session reads its
    options and whenever the level changes during it. Best effort: it never stops a session."""
    try:
        path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
        if path not in sys.path:
            sys.path.insert(0, path)
        import hub_control
        return hub_control.sync_level(device.shell)
    except Exception:
        return None

def state_file(name):
    """HeadsetLauncher/state/<name>, or a throwaway folder under a test runner (StandaloneControl/state_files.py)."""
    path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
    if path not in sys.path:
        sys.path.insert(0, path)
    import state_files
    return state_files.path(name)

def fix_on(name):
    """One of the optional fixes in StandaloneControl/workarounds.py, read when it runs; unreadable means off."""
    try:
        path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
        if path not in sys.path:
            sys.path.insert(0, path)
        from workarounds import enabled
        return enabled(name)
    except Exception:
        return False

def power_key(device, key, origin, reason):
    """The wake or sleep key, then one line in the power-key journal; a missing journal never holds it back."""
    try:
        path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
        if path not in sys.path:
            sys.path.insert(0, path)
        import power_keys
    except Exception:
        return device.shell('input', 'keyevent', key)
    return power_keys.send(device.shell, key, origin=origin, reason=reason,
                           serial=getattr(device, 'expected_serial', None), boot=getattr(device, 'expected_boot', None))

def receipt_verified_helper(relative_name):
    """Return a receipt-verified StandaloneControl/build helper binary, or None if unavailable."""
    standalone = ROOT / 'HeadsetLauncher/StandaloneControl'
    binary = standalone / 'build' / relative_name
    receipt_path = standalone / 'build/receipt.json'
    if not binary.is_file() or not receipt_path.is_file():
        return None
    try:
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        hashes = receipt.get('sha256') or {}
        expected = hashes.get('build\\' + relative_name) or hashes.get('build/' + relative_name)
        if not expected:
            return None
        if hashlib.sha256(binary.read_bytes()).hexdigest() != expected:
            return None
    except (OSError, ValueError):
        return None
    return binary

def presence_helper_path():
    """Return the receipt-verified presence-keeper binary, or None if unavailable."""
    return receipt_verified_helper('presence-keeper')

def view_helper_path():
    """Return the receipt-verified view-keeper binary, or None if unavailable."""
    return receipt_verified_helper('view-keeper')

SIMULATED_WEAR_FILE = '/data/local/tmp/pfdm-presence-simulate-wear'

def drop_stale_simulated_wear(device, max_age=30):
    """The test file that makes the presence keeper count N seconds of wear only counts while it is
    fresh (written at most `max_age` seconds ago). One left on the headset from earlier would start a pretended wear in a
    real session. Returns True when a stale one was removed."""
    reply = device.shell('f=%s; if [ -e $f ]; then a=$(( $(date +%%s) - $(stat -c %%Y $f) )); '
                         'if [ $a -gt %d ]; then rm -f $f; echo STALE; else echo FRESH; fi; fi' % (SIMULATED_WEAR_FILE, max_age))
    return reply.strip() == 'STALE'

def start_presence_keeper(device, helper, seconds, output, report, *, pause_on_take_off=False, pass_eye_blinks=False,
                          on_event=None):
    """Hold HMD Mount state = 1 while the headset rests unmounted during a Manager session.

    Best-effort and non-fatal: if eye-tracking or the helper is unavailable on this firmware,
    the session still starts normally and records why in report['presence']."""
    pause_flag = '1' if pause_on_take_off else '0'
    blinks_flag = '1' if pass_eye_blinks else '0'
    binary = presence_helper_path()
    if binary is None:
        report['presence'] = {'started': False, 'enabled': True, 'reason': 'helper-unavailable'}
        return None
    raw_token = output.parent.name if output.name == 'owner' else output.name
    token = re.sub(r'[^A-Za-z0-9_-]', '', raw_token)[-32:] or str(os.getpid())
    remote = f'/data/local/tmp/pfdm-presence-{token}-{os.getpid()}'
    info = {
        'started': False,
        'enabled': True,
        'pause_on_take_off': bool(pause_on_take_off),
        'pass_eye_blinks': bool(pass_eye_blinks),
        'remote': remote,
    }
    report['presence'] = info
    proc = None
    lines = []
    ready_event = threading.Event()
    def _read(stream):
        try:
            for raw in stream:
                line = raw.strip()
                if not line:
                    continue
                lines.append(line)
                # Take-off events go to the keep-awake lease at once (the option "Pause apps if I take the
                # headset off"): ABSENT lets the presence sensor work as without the Manager, PRESENT keeps it awake again.
                if on_event is not None and line in ('PRESENCE_REMOVED', 'PRESENCE_WORN'):
                    try:
                        on_event(line)
                    except Exception as error:
                        info.setdefault('event_errors', []).append(repr(error))
                if line.startswith(('PRESENCE_READY ', 'PRESENCE_UNAVAILABLE ', 'PRESENCE_RESTORED ')):
                    ready_event.set()
        finally:
            ready_event.set()
    try:
        try:
            if drop_stale_simulated_wear(device):
                info['stale_simulated_wear_removed'] = True
        except Exception as error:
            info['stale_simulated_wear_check'] = repr(error)
        device.adb('push', str(binary), remote)
        device.shell('chmod', '755', remote)
        proc = subprocess.Popen(
            [str(helper.ADB), '-s', device.endpoint, 'shell', '-T', remote,
             str(seconds), helper.EXPECTED_SERIAL, pause_flag, blinks_flag],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', creationflags=helper.CREATE_NO_WINDOW)
        threading.Thread(target=_read, args=(proc.stdout,), daemon=True).start()
        ready_event.wait(timeout=4.0)
        ready_line = next((l for l in lines if l.startswith('PRESENCE_READY ')), None)
        if ready_line and proc.poll() is None:
            info.update(started=True, ready=ready_line)
            return {
                'proc': proc,
                'remote': remote,
                'lines': lines,
                'lock': threading.Lock(),
                'options': (bool(pause_on_take_off), bool(pass_eye_blinks)),
            }
        reason = next((l for l in lines if l.startswith('PRESENCE_UNAVAILABLE ')), None)
        info['reason'] = reason or ('exited-' + str(proc.poll()) if proc.poll() is not None else 'ready-timeout')
    except Exception as exc:
        info['reason'] = repr(exc)
    if proc is not None:
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write('STOP\n'); proc.stdin.flush(); proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
    try:
        device.shell('rm', '-f', remote)
    except Exception:
        pass
    info['lines'] = lines[-6:]
    return None

def pcvr_removed(handle):
    if not handle or 'proc' not in handle or handle['proc'].poll() is not None:
        return False
    for line in reversed(handle['lines']):
        if line in ('PRESENCE_REMOVED', 'PRESENCE_WORN'):
            return line == 'PRESENCE_REMOVED'
    return False


def pcvr_takeoff_warning(device, handle):
    # The runtime's Mount stays true under steamlink_presence_hold, even after the real eye signal disappears.
    if not pcvr_removed(handle):
        return False
    try:
        return physical_mode(device.shell('dumpsys', 'SurfaceFlinger', '--displays', timeout=3)) == 'On'
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return False


def keepalive_presence(handle):
    with handle['lock']:
        proc = handle['proc']
        if proc.poll() is not None or proc.stdin is None:
            return
        try:
            proc.stdin.write('KEEPALIVE\n')
            proc.stdin.flush()
        except (OSError, ValueError):
            pass

def stop_presence_keeper(device, handle, report):
    proc = handle['proc']
    with handle['lock']:
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write('STOP\n')
                proc.stdin.flush()
                proc.stdin.close()
            except (OSError, ValueError):
                pass
    timed_out = False
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    try:
        device.shell('rm', '-f', handle['remote'])
    except Exception:
        pass
    lines = handle['lines']
    restored_line = next((l for l in reversed(lines) if l.startswith('PRESENCE_RESTORED ')), None)
    info = report.setdefault('presence', {})
    info['restored'] = bool(restored_line) and not timed_out
    if restored_line:
        info['restored_line'] = restored_line
        pkv = dict(tok.split('=', 1) for tok in restored_line.split()[1:] if '=' in tok)
        for field in ('writes', 'skipped_human', 'skipped_blink', 'paused_removed'):
            if pkv.get(field, '').isdecimal():
                info[field] = int(pkv[field])
    if timed_out:
        info['stop_timeout'] = True
    info['lines'] = lines[-6:]

ROLL_MODE_CODES = {'off': '0', 'fixed': '1', 'follow_head': '2'}

def start_view_keeper(device, helper, seconds, output, report, *, steady_resting_view=True, level_view_mode='off', level_view_degrees=0.0):
    """Hold resting headset view steady against dark/3DoF gyro drift and/or level headset horizon roll."""
    binary = view_helper_path()
    roll_code = ROLL_MODE_CODES.get(level_view_mode, '0')
    roll_deg = round(float(level_view_degrees or 0.0) * 2.0) * 0.5
    if binary is None:
        report['drift_stabilizer'] = {'started': False, 'enabled': bool(steady_resting_view), 'reason': 'helper-unavailable'}
        report['roll_leveler'] = {'started': False, 'mode': level_view_mode, 'degrees': roll_deg, 'reason': 'helper-unavailable'}
        return None
    raw_token = output.parent.name if output.name == 'owner' else output.name
    token = re.sub(r'[^A-Za-z0-9_-]', '', raw_token)[-32:] or str(os.getpid())
    remote = f'/data/local/tmp/pfdm-view-{token}-{os.getpid()}'
    info = {'started': False, 'enabled': bool(steady_resting_view), 'remote': remote}
    report['drift_stabilizer'] = info
    report['roll_leveler'] = {'started': False, 'mode': level_view_mode, 'degrees': roll_deg, 'remote': remote}
    report['view_turn'] = {'started': False}
    proc = None
    lines = []
    ready_event = threading.Event()
    def _read(stream):
        try:
            for raw in stream:
                line = raw.strip()
                if not line:
                    continue
                lines.append(line)
                if line.startswith(('VIEW_READY ', 'VIEW_UNAVAILABLE ', 'DRIFT_RESTORED ')):
                    ready_event.set()
        finally:
            ready_event.set()
    try:
        device.adb('push', str(binary), remote)
        device.shell('chmod', '755', remote)
        proc = subprocess.Popen(
            [str(helper.ADB), '-s', device.endpoint, 'shell', '-T', remote,
             str(seconds), helper.EXPECTED_SERIAL,
             '1' if steady_resting_view else '0', roll_code, f'{roll_deg:.1f}'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', creationflags=helper.CREATE_NO_WINDOW)
        reader = threading.Thread(target=_read, args=(proc.stdout,), daemon=True)
        reader.start()
        ready_event.wait(timeout=4.0)
        ready_line = next((l for l in lines if l.startswith('VIEW_READY ')), None)
        if ready_line and proc.poll() is None:
            info.update(started=True, ready=ready_line)
            report['roll_leveler']['started'] = True
            report['view_turn']['started'] = True
            return {
                'proc': proc,
                'remote': remote,
                'lines': lines,
                'reader': reader,
                'lock': threading.Lock(),
                'config': (bool(steady_resting_view), roll_code, roll_deg),
            }
        reason = next((l for l in lines if l.startswith('VIEW_UNAVAILABLE ')), None)
        info['reason'] = reason or ('exited-' + str(proc.poll()) if proc.poll() is not None else 'ready-timeout')
    except Exception as exc:
        info['reason'] = repr(exc)
    if proc is not None:
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write('STOP\n'); proc.stdin.flush(); proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
    try:
        device.shell('rm', '-f', remote)
    except Exception:
        pass
    info['lines'] = lines[-6:]
    return None

def send_view_config(handle, steady_resting_view, level_view_mode, level_view_degrees):
    roll_code = ROLL_MODE_CODES.get(level_view_mode, '0')
    roll_deg = round(float(level_view_degrees or 0.0) * 2.0) * 0.5
    wanted = (bool(steady_resting_view), roll_code, roll_deg)
    with handle['lock']:
        if handle.get('config') == wanted:
            return
        proc = handle['proc']
        if proc.poll() is not None or proc.stdin is None:
            return
        try:
            proc.stdin.write(f'CONFIG drift={1 if steady_resting_view else 0} roll_mode={roll_code} roll_deg={roll_deg:.1f}\n')
            proc.stdin.flush()
            handle['config'] = wanted
        except (OSError, ValueError):
            pass

def send_view_look(handle, yaw_deg, pitch_deg):
    if not (math.isfinite(yaw_deg) and math.isfinite(pitch_deg)):
        return
    yaw = ((float(yaw_deg) + 180.0) % 360.0) - 180.0
    pitch = max(-85.0, min(85.0, float(pitch_deg)))
    wanted = (round(yaw, 3), round(pitch, 3))
    with handle['lock']:
        if handle.get('look') == wanted:
            return
        proc = handle['proc']
        if proc.poll() is not None or proc.stdin is None:
            return
        try:
            proc.stdin.write(f'LOOK yaw={wanted[0]:.3f} pitch={wanted[1]:.3f}\n')
            proc.stdin.flush()
            handle['look'] = wanted
        except (OSError, ValueError):
            pass

def stop_view_keeper(device, handle, report):
    proc = handle['proc']
    with handle['lock']:
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write('STOP\n')
                proc.stdin.flush()
                proc.stdin.close()
            except (OSError, ValueError):
                pass
    timed_out = False
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    # Process exit can precede consumption of the final lines in its stdout pipe.
    handle['reader'].join(timeout=2)
    receipt_complete = not timed_out and not handle['reader'].is_alive()
    info = report.setdefault('drift_stabilizer', {})
    try:
        device.shell('rm', '-f', handle['remote'])
    except Exception as exc:
        info['cleanup_error'] = str(exc)
    lines = handle['lines']
    drift_line = next((l for l in reversed(lines) if l.startswith('DRIFT_RESTORED ')), None)
    roll_line = next((l for l in reversed(lines) if l.startswith('ROLL_RESTORED ')), None)
    turn_line = next((l for l in reversed(lines) if l.startswith('VIEW_TURN_RESTORED ')), None)
    roll_info = report.setdefault('roll_leveler', {})
    roll_info['restored'] = False
    if drift_line:
        kv = dict(tok.split('=', 1) for tok in drift_line.split()[1:] if '=' in tok)
        info.update({
            'restored': kv.get('restored') == '1' and receipt_complete,
            'corrections': int(kv['corrections']) if kv.get('corrections', '').isdecimal() else 0,
            'external_recenter': kv.get('external_recenter') == '1',
            'line': drift_line,
        })
    else:
        info['restored'] = False
    if roll_line:
        rkv = dict(tok.split('=', 1) for tok in roll_line.split()[1:] if '=' in tok)
        roll_info.update({
            'restored': rkv.get('restored') == '1' and receipt_complete,
            'writes': int(rkv['writes']) if rkv.get('writes', '').isdecimal() else 0,
            'line': roll_line,
        })
    turn_info = report.setdefault('view_turn', {})
    turn_info['restored'] = False
    if turn_line:
        tkv = dict(tok.split('=', 1) for tok in turn_line.split()[1:] if '=' in tok)
        turn_info.update({
            'restored': tkv.get('restored') == '1' and receipt_complete,
            'writes': int(tkv['writes']) if tkv.get('writes', '').isdecimal() else 0,
            'line': turn_line,
        })
    if timed_out:
        info['stop_timeout'] = True
    info['lines'] = lines[-6:]

def _can_say_stopped(output, report):
    return ('stop_message' not in report and not (output / 'takeover.request').exists()
            and not (output / 'human-present.request').exists() and not report.get('parent_exited')
            and not (output / 'stop.quiet').exists()   # the warm-up ends without a word
            and ('25' not in report.get('battery_messages', {}) or 'pcvr_battery_low' in report))

def early_stop_notice(output, report):
    """True when the session asks to show the stop notice before disconnecting virtual controllers."""
    return (output / 'stop.notice').exists() and _can_say_stopped(output, report)

def stopped_from_pc(output, report):
    """A normal Stop from the PC: not a takeover, a vanished Manager or the battery guard."""
    return (output / 'stop.request').exists() and _can_say_stopped(output, report)

def say_stopped(device, report, output=None):
    """Tell whoever wears the headset that the PC ended the session.
    The warm-up does not (stop.quiet, see stopped_from_pc)."""
    try:
        path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
        if path not in sys.path:
            sys.path.insert(0, path)
        import headset_notice
        text = headset_notice.STOPPED
        report['stop_message'] = text
        headset_notice.show(device, text)
    except Exception as error:
        report.setdefault('stop_message_errors', []).append(repr(error))

def running_battery(control, snapshot, pcvr):
    """The battery guard of a running session. In PC VR the battery level never ends the connection, because that closed
    SteamVR and the game: True says the level is under the limit and the connection
    goes on. A temperature out of range or a battery that cannot be read still ends every session."""
    try:
        control.battery_guard(snapshot)
        return False
    except RuntimeError:
        level = snapshot.get('level')
        if not pcvr or level is None or level < 0:
            raise
        control.battery_guard({**snapshot, 'level': 100, 'falling_on_charger': False})
        return True


def say_battery(device, control, snapshot, report, goes_on=False, brief=False):
    """On a computer's USB port, tell the person in the headset at 40 % and when the session stops at 25 % (in PC VR it
    goes on: goes_on). On battery alone, once at 45 %, before the session stops at 40 %. Safety messages: always shown, even when the headset's messages are reduced to five."""
    try:
        path = str(ROOT / 'HeadsetLauncher/StandaloneControl')
        if path not in sys.path:
            sys.path.insert(0, path)
        import headset_notice
        said = {int(k) for k in report.setdefault('battery_messages', {})}
        level = snapshot.get('level')
        due = headset_notice.battery_message(level, control.power_source(snapshot), said, goes_on=goes_on, brief=brief)
        if due:
            # Recorded before showing, so a failed request is not repeated every few seconds.
            report['battery_messages'][str(due[0])] = {'level': level, 'text': due[1]}
            headset_notice.show(device, due[1])
    except Exception as error:
        report.setdefault('battery_message_errors', []).append(repr(error))

LOW_LIGHT='xr_low_light_quality_enabled'

# The session option "Turn on the infrared light" is gone (a dark-room trial showed no difference in
# tracking, with the light on or off), so no session switches Low Light Mode on any more. What is below only puts it back: a session of an
# older version may have left it on, with its note (infrared.pending.json) or its baseline, and Take back and Put back as it was still do.
def restore_infrared_light(device, baseline, report, debt=None):
    if not baseline.get('low_light_set'):
        return
    info = report.setdefault('infrared_light', {})
    device.assert_identity()
    if device.setting('system', LOW_LIGHT) != baseline['low_light']:
        device.shell('settings', 'put', 'system', LOW_LIGHT, baseline['low_light'])
    info['restored'] = device.setting('system', LOW_LIGHT) == baseline['low_light']
    if not info['restored']:
        raise RuntimeError('Low Light Mode was not put back.')
    if debt is not None:
        debt.unlink(missing_ok=True)

def repair_tracking_and_sensor(device, target, report):
    """The readback after the lease ended is not only a report: a value that is not back is put
    back once (the lease refuses to write when its own identity read fails once) and read again, so the end of a session
    never hands the next one a value it left."""
    if report['tracking_restored'] is not True:
        if target['tracking'] == 'null':
            device.shell('settings', 'delete', 'system', 'vr_tracking_enabled')
        else:
            device.shell('settings', 'put', 'system', 'vr_tracking_enabled', target['tracking'])
        report['tracking_restored'] = device.setting('system', 'vr_tracking_enabled') == target['tracking']
        report['tracking_repaired_by_owner'] = True
    if report['sensor_restored'] is not True:
        device.shell('service', 'call', 'yvr_runtime', '13', 'i32', target['sensor'])
        report['sensor_restored'] = device.read_sensor() == target['sensor']
        report['sensor_repaired_by_owner'] = True

def restore_hands_left_off(device, baseline, report):
    """A normal end, after the session's own restoration. Hand tracking that is still off while it
    was on before the session (the session's restoration failed, e.g. one lost adb answer) goes back on; anything else is left."""
    if baseline.get('hands_setting') != '1':
        return
    if device.setting('system', 'xr_tracking_hand_enabled') != '0':
        return
    device.shell('settings', 'put', 'system', 'xr_tracking_hand_enabled', '1')
    report['hands_put_back_by_owner'] = device.setting('system', 'xr_tracking_hand_enabled') == '1'
    if not report['hands_put_back_by_owner']:
        raise RuntimeError('Hand tracking was not put back.')

def save_json(path, report):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, indent=2), encoding='utf-8')
    temporary.replace(path)

def mark_parent_exit(folder, baseline):
    from parent_process import current_creation_ticks
    marker = {'parent_exited': True, 'owner_pid': os.getpid(), 'owner_created_ticks': current_creation_ticks(),
              'baseline': baseline}
    save_json(folder / 'parent-exited.json', marker)

def cleanup_home_text(device,folder,sid):
    if not re.fullmatch(r'standalone-[0-9a-f]{32}',sid):raise RuntimeError('Invalid Home text session.')
    token=sid.removeprefix('standalone-')
    prefix='/sdcard/Download/pfdm-home-text-'+token
    device.shell('rm','-f',prefix+'.cmd',prefix+'.tmp',prefix+'.ack')
    (folder/'home-widget/text.pending').unlink(missing_ok=True)
def physical_mode(text):
    """Only the single internal physical display, never an off virtual overlay."""
    modes=[]
    for segment in re.split(r'(?m)(?=^(?:Virtual )?Display \d+)',text):
        if re.match(r'Display \d+',segment) and re.search(r'(?m)^\s*connectionType=Internal\s*$',segment):
            found=re.findall(r'(?m)^\s*powerMode=(On|Off)\s*$',segment)
            if len(found)!=1:raise RuntimeError('Ambiguous physical display power')
            modes.extend(found)
    if len(modes)!=1:raise RuntimeError('One internal physical display required')
    return modes[0]

def open_identity(device,helper):
    """First identity read. On 190/191 exactly as before; returns None. headset-runtime.py (pinned, unchanged)
    refuses any other firmware: then the launcher's single rule (StandaloneControl/firmware_identity.py, policy
    'reviewed') decides, the firmware is latched and read again, and the VR runtime identity it accepted is
    returned for the lease to find again on the headset."""
    try:
        device.assert_identity();return None
    except RuntimeError as refusal:
        firmware=device.shell('getprop','ro.build.display.id')
        if firmware in helper.SUPPORTED_FIRMWARES:raise refusal
    spec=importlib.util.spec_from_file_location('owner_firmware_identity',ROOT/'HeadsetLauncher/StandaloneControl/firmware_identity.py')
    rule=importlib.util.module_from_spec(spec);spec.loader.exec_module(rule)
    _,runtime=rule.decide(firmware,rule.REVIEWED,lambda:rule.read(lambda command:device.shell(command,timeout=30)),supported=helper.SUPPORTED_FIRMWARES)
    device.expected_firmware=firmware;device.assert_identity()
    return runtime

def main():
    p=argparse.ArgumentParser();p.add_argument('--execute',action='store_true');p.add_argument('--recover',action='store_true');p.add_argument('--tracking',choices=['0','1'],default='0');p.add_argument('--seconds',type=int,default=900);p.add_argument('--output',type=Path,required=True);p.add_argument('--parent-pid',type=int);p.add_argument('--parent-created',type=int);p.add_argument('--no-runtime-dump',action='store_true',help='Short operations: keep the headset awake without the VR runtime dump.');p.add_argument('--layer',action='store_true',help='Extreme saving: keep the headset as it is for one Home round. No battery guard and no wake key, only the temperature; leaves at once when the screen is not On.');p.add_argument('--pcvr',action='store_true',help='PC VR Direct connection: hold presence according to steamlink_presence_hold (F07d).');a=p.parse_args()
    if not a.execute: return
    # 0 = no deadline (mouse mode: runs until Stop; the remote lease restores if this process dies).
    if a.seconds!=0 and not 10<=a.seconds<=2400: raise ValueError('Bounded trial required')
    if not a.recover:
        try:
            a.output.mkdir(parents=True,exist_ok=False)
        except FileExistsError:
            raise SystemExit(f'Output folder already exists: {a.output}. Choose a new folder for each session, or pass --recover to finish restoring an interrupted one.')
    s=importlib.util.spec_from_file_location('trial_control',ROOT/'.tools/headset-control.py');c=importlib.util.module_from_spec(s);s.loader.exec_module(c);h=c.load_helper()
    # Hold the same nonblocking mutex as the stable production mirror, across
    # baseline, mutation and restoration, on this main thread.
    with h.CaptureMutex() as mutex:
        if a.recover:
            return retry_recovery(a.output, h)
        return run_owned(a,c,h,mutex)

def run_owned(a,c,h,mutex,operation=None):
    spec=importlib.util.spec_from_file_location('owner_parent_watch',Path(__file__).with_name('parent_watch.py'))
    watch=importlib.util.module_from_spec(spec);spec.loader.exec_module(watch)
    with watch.ParentProcess(getattr(a,'parent_pid',None), getattr(a,'parent_created',None)) as parent:
        return _run_owned(a,c,h,mutex,parent,operation)

def resolve_owner_transport(helper):
    """Resolve USB-PREFERRED before invoking the hash-pinned headset-runtime.resolve_pinned_wifi(),
    which only recognizes literal PFDM_CONNECTION=USB."""
    raw = os.environ.get('PFDM_CONNECTION', '').strip().upper()
    if raw != 'USB-PREFERRED':
        return helper.resolve_pinned_wifi()
    usb_ready = False
    serial_fn = getattr(helper, 'expected_serial', None)
    adb_path = getattr(helper, 'ADB', None)
    if callable(serial_fn) and adb_path is not None:
        try:
            serial = serial_fn()
            res = subprocess.run([str(adb_path), 'devices'], capture_output=True, text=True,
                                 encoding='utf-8-sig', errors='replace', timeout=10,
                                 creationflags=getattr(helper, 'CREATE_NO_WINDOW', 0))
            if res.returncode == 0:
                for line in (res.stdout or '').splitlines():
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[0] == serial and parts[1] == 'device':
                        usb_ready = True
                        break
        except Exception:
            usb_ready = False
    previous = os.environ.get('PFDM_CONNECTION')
    os.environ['PFDM_CONNECTION'] = 'USB' if usb_ready else 'WiFi'
    try:
        return helper.resolve_pinned_wifi()
    finally:
        if previous is None:
            os.environ.pop('PFDM_CONNECTION', None)
        else:
            os.environ['PFDM_CONNECTION'] = previous

def layer_refusal(d):
    """The extreme-saving layer runs below 20 %, where battery_guard refuses every start on
    battery, so it has its own entry: the temperature only (0 to 44.9 C), and the screen must already be On. Returns
    None to go on, or the reason to leave at once, before any key or lease."""
    temperature=d.battery().get('temperature_tenths_c')
    if temperature is None or not 0<=temperature<450:raise RuntimeError('Temperature unavailable or outside0..44.9C.')
    mode=physical_mode(d.shell('dumpsys','SurfaceFlinger','--displays'))
    return None if mode=='On' else 'screen_'+mode.lower()

def _run_owned(a,c,h,mutex,parent,operation=None):
    d=h.Device(resolve_owner_transport(h)['Serial'],'D3_4.7.0.190');accepted_runtime=open_identity(d,h)
    layer=getattr(a,'layer',False)
    # A short settings operation is not a VR trial: it must work on battery too.
    # The normal owner keeps its existing external-power/temperature guard.
    if layer:
        skipped=layer_refusal(d)
        if skipped:
            save_json(a.output/'result.json',{'layer_skipped':skipped,'tracking_restored':True,'sensor_restored':True,'physical_off_restored_if_required':True,'cleanup_errors':[]})
            print(json.dumps({'layer_skipped':skipped}),flush=True)
            return
    elif operation is None:
        c.battery_guard(d.battery())
    h.enforce_binder_review()
    baseline={'tracking':d.setting('system','vr_tracking_enabled'),'sensor':d.read_sensor(),'boot':d.expected_boot,'endpoint':d.endpoint,'physical':d.shell('dumpsys','SurfaceFlinger','--displays')}
    baseline['physical_mode']=physical_mode(baseline['physical'])
    control_owner = (getattr(a, 'parent_pid', None) is not None and
                     re.fullmatch(r'standalone-[0-9a-f]{32}', a.output.parent.name))
    if control_owner:
        recovery_module().extend_baseline(d, baseline)
    if layer and a.tracking!=baseline['tracking']:raise RuntimeError('Tracking baseline changed before the extreme saving round; nothing was changed.')
    if operation is not None:
        # An immediate operation borrows this lifecycle under its caller's mutex.
        # Keep the current tracking value; this is not a controller session.
        if baseline['tracking'] not in ('0','1') or a.tracking!=baseline['tracking']:raise RuntimeError('Tracking baseline changed before the temporary operation; nothing was changed.')
        baseline['hands_setting']=d.setting('system','xr_tracking_hand_enabled')
        if baseline['hands_setting'] not in ('0','1'):raise RuntimeError('Hand-tracking baseline could not be read; nothing was changed.')
    report={'baseline':baseline,'rows':[],'mutex_abandoned':mutex.abandoned}; proc=None; presence_handle=None; view_handle=None; guard_handle=None; view_sock=None; view_token=None; current_look=[0.0,0.0]; stop=threading.Event();q=queue.Queue();records=[]
    view_sync_lock = threading.Lock()
    sensor_warning=(None if baseline['sensor']=='1' else
                    f"Presence sensor was {baseline['sensor']} before this session started; normal stop restores that baseline instead of enabling the sensor.")
    if sensor_warning:
        report['sensor_baseline_warning']=sensor_warning
        print('WARNING: '+sensor_warning,file=sys.stderr,flush=True)
    def reader(stream):
        for line in stream: records.append(line.strip());q.put(line.strip())
    lease_lock=threading.Lock()
    presence_lock=threading.Lock()
    lease_absent=[False]
    pcvr=getattr(a,'pcvr',False)
    battery_low=threading.Event()   # PC VR goes on with a low battery, but does not keep a headset nobody wears awake
    def send_lease(command):
        with lease_lock:
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            proc.stdin.write(command+'\n');proc.stdin.flush()
            return True
    def presence_event(line):
        # From the presence keeper: the person took the headset off (ABSENT) or put it back on (PRESENT).
        command='ABSENT' if line=='PRESENCE_REMOVED' else 'PRESENT'
        if send_lease(command):
            lease_absent[0]=(command=='ABSENT')
        report.setdefault('presence',{}).setdefault('events',[]).append({'utc':h.utc(),'event':line,'lease':command})
    def apply_pcvr_presence(wanted, reason):
        # steamlink_presence_hold during PC VR Direct: with the switch on, keep sensor=0 and presence-keeper
        # active with pause_on_take_off=False so taking the headset off does not sleep it or pause Steam Link/VD.
        # Switched off (at start or mid-connection), stop presence-keeper and let the lease restore sensor=1 immediately
        # (leaving a pre-existing sensor=0 untouched).
        nonlocal presence_handle
        with presence_lock:
            if stop.is_set():
                return
            if wanted:
                if lease_absent[0] and send_lease('PRESENT'):
                    lease_absent[0]=False
                    report.setdefault('presence',{}).setdefault('events',[]).append({'utc':h.utc(),'event':'PCVR_FIX_ON','reason':reason,'lease':'PRESENT'})
                if presence_handle is None:
                    prior_events=list(report.get('presence',{}).get('events',[]))
                    cur=load_session_options()
                    presence_handle=start_presence_keeper(
                        d, h, a.seconds, a.output, report,
                        pause_on_take_off=False,
                        pass_eye_blinks=cur.get('pass_eye_blinks', False),
                        on_event=None,
                    )
                    if prior_events:
                        report.setdefault('presence',{})['events']=prior_events
                report.setdefault('presence',{})['pcvr_fix']=True
            else:
                if presence_handle is not None:
                    stop_presence_keeper(d, presence_handle, report)
                    presence_handle=None
                else:
                    report.setdefault('presence',{'started':False,'enabled':False,'reason':'disabled-by-fix'})
                report.setdefault('presence',{})['pcvr_fix']=False
                if baseline['sensor']=='1' and not lease_absent[0] and send_lease('ABSENT'):
                    lease_absent[0]=True
                    report.setdefault('presence',{}).setdefault('events',[]).append({'utc':h.utc(),'event':'PCVR_FIX_OFF','reason':reason,'lease':'ABSENT'})
    def watch_pcvr_presence(initial):
        current=initial
        while not stop.wait(0.25):
            low=battery_low.is_set()
            wanted=fix_on('steamlink_presence_hold') and not low
            if wanted==current:
                continue
            current=wanted
            apply_pcvr_presence(wanted, 'low battery' if low else 'switch')
    def keepalive():
        while not stop.wait(3):
            try:
                with lease_lock:proc.stdin.write('KEEPALIVE\n');proc.stdin.flush()
                with presence_lock: ph=presence_handle
                if ph is not None: keepalive_presence(ph)
                if view_handle is not None: keepalive_presence(view_handle)
                if guard_handle is not None: keepalive_presence(guard_handle)
            except Exception: return
    try:
        d.assert_identity();wake_started=time.monotonic();(None if layer else power_key(d,'KEYCODE_WAKEUP','session owner: '+a.output.parent.name,'wake the headset for the session'));d.adb('push',str(h.LEASE),h.REMOTE_LEASE);d.assert_identity()
        proc=subprocess.Popen([str(h.ADB),'-s',d.endpoint,'shell','-T','sh',h.REMOTE_LEASE,a.tracking,d.expected_firmware,h.EXPECTED_SERIAL,d.expected_boot,*([accepted_runtime] if accepted_runtime else [])],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',creationflags=h.CREATE_NO_WINDOW)
        threading.Thread(target=reader,args=(proc.stdout,),daemon=True).start();ready=q.get(timeout=10)
        if not ready.startswith('PFDM_AWAKE_READY ') or not ready.endswith('tracking_current='+a.tracking): raise RuntimeError(ready)
        ready_payload={'ready':ready,'baseline':baseline}
        if os.name=='nt':
            try:
                sc=str(ROOT/'HeadsetLauncher/StandaloneControl')
                if sc not in sys.path:sys.path.insert(0,sc)
                from parent_process import current_creation_ticks
                ready_payload.update(owner_pid=os.getpid(),owner_created_ticks=current_creation_ticks())
            except (ImportError, OSError):
                pass
        if operation is None and not layer:
            try:
                view_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                view_sock.bind(('127.0.0.1', 0))
                view_sock.settimeout(0.25)
                view_token = secrets.token_hex(16)
                ready_payload['view_port'] = view_sock.getsockname()[1]
                ready_payload['view_token'] = view_token
            except OSError:
                if view_sock is not None:
                    try: view_sock.close()
                    except OSError: pass
                view_sock = None; view_token = None
        if sensor_warning:ready_payload['sensor_baseline_warning']=sensor_warning
        threading.Thread(target=keepalive,daemon=True).start();(a.output/'ready.json').write_text(json.dumps(ready_payload,indent=2),encoding='utf-8'); print(ready,flush=True)
        if operation is not None:
            # No native dump or monitoring loop is needed for the one operation.
            # The same lease release and independent restoration checks run below.
            try:return operation()
            except BaseException as error:
                report['operation_error']=repr(error)
                raise
        if not parent.exited() and not layer:
            sync_level_with_headset(d)      # the level the headset has (the app may have changed it), before the options are read
            opts = load_session_options()
            if opts.get('keep_apps_running', True):
                if not getattr(a, 'pcvr', False):
                    presence_handle = start_presence_keeper(
                        d, h, a.seconds, a.output, report,
                        pause_on_take_off=opts.get('pause_on_take_off', False),
                        pass_eye_blinks=opts.get('pass_eye_blinks', False),
                        on_event=presence_event if opts.get('pause_on_take_off', False) else None,
                    )
            elif not getattr(a, 'pcvr', False):
                report['presence'] = {'started': False, 'enabled': False, 'reason': 'disabled-by-option'}
            if getattr(a, 'pcvr', False):
                pcvr_hold = fix_on('steamlink_presence_hold')
                apply_pcvr_presence(pcvr_hold, 'start')
                threading.Thread(target=watch_pcvr_presence, args=(pcvr_hold,), daemon=True).start()
            if control_owner:
                # If the PC disappears, the headset puts hand tracking and the
                # infrared light back by itself, as the lease does for tracking and the presence sensor.
                guard_handle = session_guard_module().start(d, h, a.output, report, baseline)
            steady_on = opts.get('steady_resting_view', True)
            roll_mode = opts.get('level_view_mode', 'off')
            roll_deg = opts.get('level_view_degrees', 0.0)
            if steady_on or roll_mode != 'off':
                view_handle = start_view_keeper(
                    d, h, a.seconds, a.output, report,
                    steady_resting_view=steady_on,
                    level_view_mode=roll_mode,
                    level_view_degrees=roll_deg,
                )
            else:
                report['drift_stabilizer'] = {'started': False, 'enabled': False, 'reason': 'disabled-by-option'}
                report['roll_leveler'] = {'started': False, 'mode': 'off', 'degrees': 0.0}
            def watch_view_options():
                nonlocal view_handle
                opts_file = session_options_path()
                last_mtime = None
                last_level = (roll_mode, roll_deg)
                while not stop.wait(0.20):
                    try:
                        st_mtime = opts_file.stat().st_mtime_ns if opts_file.exists() else 0
                    except OSError:
                        continue
                    if st_mtime == last_mtime:
                        continue
                    last_mtime = st_mtime
                    cur = load_session_options()
                    s_on = cur.get('steady_resting_view', True)
                    r_mode = cur.get('level_view_mode', 'off')
                    r_deg = cur.get('level_view_degrees', 0.0)
                    if (r_mode, r_deg) != last_level:
                        last_level = (r_mode, r_deg)
                        sync_level_with_headset(d)      # the person changed it on the PC: the headset's file follows (the last change wins)
                    with view_sync_lock:
                        if stop.is_set():
                            return
                        if view_handle is not None:
                            report.setdefault('roll_leveler', {}).update(mode=r_mode, degrees=r_deg)
                            send_view_config(view_handle, s_on, r_mode, r_deg)
                        elif s_on or r_mode != 'off':
                            view_handle = start_view_keeper(
                                d, h, a.seconds, a.output, report,
                                steady_resting_view=s_on,
                                level_view_mode=r_mode,
                                level_view_degrees=r_deg,
                            )
                            if view_handle is not None and (abs(current_look[0]) >= 0.01 or abs(current_look[1]) >= 0.01):
                                send_view_look(view_handle, current_look[0], current_look[1])
            threading.Thread(target=watch_view_options, daemon=True).start()
            def watch_view_look():
                nonlocal view_handle
                if view_sock is None or not view_token:
                    return
                while not stop.is_set():
                    try:
                        raw_pkt, _ = view_sock.recvfrom(256)
                    except socket.timeout:
                        continue
                    except OSError:
                        return
                    # Coalesce bursts: drain any already-queued datagrams and apply only the newest target.
                    view_sock.setblocking(False)
                    try:
                        for _ in range(64):
                            try:
                                raw_pkt, _ = view_sock.recvfrom(256)
                            except OSError:
                                break
                    finally:
                        try: view_sock.settimeout(0.25)
                        except OSError: return
                    parts = raw_pkt.decode('ascii', errors='ignore').strip().split()
                    if len(parts) != 3 or parts[0] != view_token:
                        continue
                    try:
                        yaw = float(parts[1]); pitch = float(parts[2])
                    except ValueError:
                        continue
                    if not (math.isfinite(yaw) and math.isfinite(pitch)):
                        continue
                    with view_sync_lock:
                        if stop.is_set():
                            return
                        current_look[0] = ((yaw + 180.0) % 360.0) - 180.0
                        current_look[1] = max(-85.0, min(85.0, pitch))
                        if view_handle is None and (abs(current_look[0]) >= 0.01 or abs(current_look[1]) >= 0.01):
                            cur = load_session_options()
                            view_handle = start_view_keeper(
                                d, h, a.seconds, a.output, report,
                                steady_resting_view=cur.get('steady_resting_view', True),
                                level_view_mode=cur.get('level_view_mode', 'off'),
                                level_view_degrees=cur.get('level_view_degrees', 0.0),
                            )
                        if view_handle is not None:
                            send_view_look(view_handle, current_look[0], current_look[1])
            if view_sock is not None:
                threading.Thread(target=watch_view_look, daemon=True).start()
        # Kept on disk by serial and boot: a restarted owner keeps the readings.
        try:
            charge_trend = c.ChargeTrend() if layer else c.ChargeTrend(state_file('battery-on-charger.json'))
        except Exception:
            charge_trend = c.ChargeTrend()  # in memory only: the stop still works, a restart loses the readings
        start=wake_started;last=None
        # `dumpsys vrruntimeservice_native -d` during a Home cold start crashed the VR runtime repeatedly
        # (LayerState::getDumpInfo). While dump.pause exists (root-control: Home restart) the last real reading is
        # repeated, marked cached; dump.pause.ack tells root-control that no dump is in flight. When the pause ends a
        # real dump follows at once (the reading before the restart can be 'stop.', which the host refuses).
        # The dump is read once, when the owner starts, and never again: the user can open or
        # close an app by hand at any moment, and a dump at that moment can crash the runtime (ClientMgr::dump).
        # Every later row repeats that reading, marked cached, with a fresh utc and tracking setting; nothing reads
        # mode or loss from these rows as current state.
        while not (a.output/'stop.request').exists() and not (a.output/'takeover.request').exists():
            if parent.exited():report['parent_exited']=True;break
            if a.seconds and time.monotonic()-start>=a.seconds:report['deadline_reached']=True;break
            if proc.poll() is not None: raise RuntimeError('Lease exited')
            row=None
            try:
                d.assert_identity()
                snapshot = d.battery()
                if not layer:   # the layer has no battery guard: the caller's own rules decide
                    snapshot['falling_on_charger'] = charge_trend.observe(
                        snapshot, (getattr(d, 'expected_serial', None), d.expected_boot), time.time())
                    say_battery(d, c, snapshot, report, goes_on=pcvr, brief=getattr(a, 'no_runtime_dump', False))
                    if running_battery(c, snapshot, pcvr):
                        report.setdefault('pcvr_battery_low', {'utc': h.utc(), 'percent': snapshot['level']})
                        battery_low.set()
                    else:
                        battery_low.clear()
                if last is not None:row={**last,'utc':h.utc(),'tracking_setting':d.setting('system','vr_tracking_enabled'),'cached':True}
                elif getattr(a,'no_runtime_dump',False):
                    # Short operations (warm-up, power mode) need no runtime reading, and the dump
                    # taken while the headset wakes is avoided.
                    row={'utc':h.utc(),'tracking_setting':d.setting('system','vr_tracking_enabled'),'mode':None,'loss':None,'runtime_dump':'skipped'};last=row
                elif (a.output/'dump.pause').exists():
                    row={'utc':h.utc(),'tracking_setting':d.setting('system','vr_tracking_enabled'),'mode':None,'loss':None,'cached':True,'runtime_dump':'paused'};last=row
                else:
                    native=d.shell('dumpsys','vrruntimeservice_native','-d',timeout=5)
                    if control_owner:
                        baseline['home_hz'] = recovery_module().home_hz(native)
                    mode=re.search(r'TrackingMode:\s*([^\n]+)',native);loss=re.search(r'TrackingLoss:\s*([^\n]+)',native)
                    row={'utc':h.utc(),'tracking_setting':d.setting('system','vr_tracking_enabled'),'mode':mode[1].strip() if mode else None,'loss':loss[1].strip() if loss else None};last=row
            except subprocess.TimeoutExpired as exc:
                # Sampling is independent of the lease's existing heartbeat.
                # Lose this observation, not the live session. Identity changes,
                # battery failures and an exited lease still fail normally.
                event={'utc':h.utc(),'error':str(exc),'observation_discarded':True}
                report.setdefault('transient_observation_errors',[]).append(event)
                print(json.dumps({'transient_observation':event}),flush=True)
            if row is not None:
                source = c.power_source(snapshot)
                row['battery_power'] = {'percent': snapshot['level'], 'source': source}
                if getattr(a, 'pcvr', False):
                    row['off_head_displays_on'] = pcvr_takeoff_warning(d, presence_handle)
                report['rows'].append(row);(a.output/'live.json').write_text(json.dumps(row),encoding='utf-8');print(json.dumps(row),flush=True)
                if row.get('cached'):(a.output/'dump.pause.ack').write_text(row['utc'],encoding='ascii')
            removed = getattr(a, 'pcvr', False) and pcvr_removed(presence_handle)
            for i in range(20):
                if getattr(a, 'pcvr', False) and removed != pcvr_removed(presence_handle):
                    break
                if operation is None and not layer and early_stop_notice(a.output, report):
                    say_stopped(d, report, a.output)
                    (a.output / 'stop.notice.ack').write_text('ack', encoding='ascii')
                if parent.exited() or (a.seconds and time.monotonic()-start>=a.seconds) or (a.output/'stop.request').exists() or (a.output/'takeover.request').exists() or (row is not None and (a.output/'dump.pause').exists() and not row.get('cached')):break
                time.sleep(.5)
    finally:
        errors=[]
        def end_guard():
            # The headset-side guard ends after the last restoration, with its input closed and
            # not released: a restoration that failed here is still put back there, and a clean end changes nothing.
            nonlocal guard_handle
            handle, guard_handle = guard_handle, None
            if handle is None:return
            try:session_guard_module().finish(handle, report)
            except Exception as error:report.setdefault('session_guard', {})['finish_error'] = repr(error)
        if operation is None and not layer and stopped_from_pc(a.output, report):
            say_stopped(d, report, a.output)
        if control_owner and parent.exited():
            report['parent_exited'] = True
        if report.get('parent_exited'):
            try:
                mark_parent_exit(a.output, baseline)
            except Exception as error:
                errors.append('Owner exit marker: ' + str(error))
            try:
                recover_parent(d, a.output.parent, report, errors)
            except Exception as error:
                errors.append('Control recovery: ' + str(error))
        stop.set()
        if view_sock is not None:
            try: view_sock.close()
            except OSError: pass
        with view_sync_lock:
            if view_handle is not None:
                stop_view_keeper(d, view_handle, report)
                if not view_restoration_verified(report):
                    errors.append('View restoration or helper cleanup is unconfirmed; inspect drift_stabilizer, roll_leveler and view_turn.')
        with presence_lock:
            if presence_handle is not None:
                stop_presence_keeper(d, presence_handle, report)
                presence_handle = None
        if proc is not None:
            if proc.poll() is None:
                try:proc.stdin.write('RELEASE\n');proc.stdin.flush();proc.stdin.close()
                except (OSError,ValueError) as e:errors.append('release_write: '+repr(e))
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:report['release_timeout']=True
        takeover=not report.get('parent_exited') and ((a.output/'takeover.request').exists() or (a.output/'human-present.request').exists())
        report['human_takeover']=takeover
        target={'tracking':'1','sensor':'1'} if takeover else baseline
        try:
            d.assert_identity()
            if takeover:
                d.shell('settings','put','system','vr_tracking_enabled','1')
                d.shell('settings','put','system','xr_tracking_hand_enabled','1')
                d.shell('service','call','yvr_runtime','13','i32','1')
                power_key(d,'KEYCODE_WAKEUP','session owner: '+a.output.parent.name,'leave the headset awake for the person who took it')
            report['restoration_target']={k:target[k] for k in ('tracking','sensor')}
            report['tracking_restored']=d.setting('system','vr_tracking_enabled')==target['tracking'];report['sensor_restored']=d.read_sensor()==target['sensor']
            repair_tracking_and_sensor(d,target,report)
            if control_owner and not takeover and not report.get('parent_exited'):restore_hands_left_off(d,baseline,report)
        except Exception as e:errors.append('restoration_readback: '+repr(e))
        report['lease_records']=records
        try:
            d.assert_identity()
            if baseline['physical_mode']=='Off' and not takeover:power_key(d,'KEYCODE_SLEEP','session owner: '+a.output.parent.name,'put the displays back to sleep as before the session')
            # The screens could still be on 4 s after the sleep key in some power-mode sessions,
            # and off by themselves some seconds later; the session then ended as 'restoration unconfirmed'.
            # So: one more sleep key at 4 s (it only ever puts to sleep) and up to 12 s in all. A normal end is unchanged.
            # The second key is one of the optional fixes (workarounds.py screens_sleep_again).
            asked=time.monotonic();deadline=asked+12;again=False;second=fix_on('screens_sleep_again')
            if not second:report['sleep_key_again']='switched off'
            while True:
                final=d.shell('dumpsys','SurfaceFlinger','--displays',timeout=3)
                report['final_physical']=final;report['final_physical_mode']=physical_mode(final)
                if takeover or baseline['physical_mode']!='Off' or report['final_physical_mode']=='Off' or time.monotonic()>=deadline:break
                if second and not again and time.monotonic()-asked>=4:
                    again=True;power_key(d,'KEYCODE_SLEEP','session owner: '+a.output.parent.name,'second sleep key: the displays were still on after 4 s')
                time.sleep(.15)
            if baseline['physical_mode']=='Off' and not takeover:
                report['physical_off_seconds']=round(time.monotonic()-asked,1);report['sleep_key_sent_again']=again
            report['physical_off_restored_if_required']=(takeover or baseline['physical_mode']!='Off' or report['final_physical_mode']=='Off')
        except Exception as e:errors.append('physical_restoration: '+repr(e))
        try:
            restore_infrared_light(d, baseline, report, a.output / 'infrared.pending.json')
        except Exception as e:errors.append('infrared_light_restoration: '+repr(e))
        if operation is not None:
            try:
                d.assert_identity()
                report['final_hands_setting']=d.setting('system','xr_tracking_hand_enabled')
                report['hands_setting_restored']=report['final_hands_setting']==baseline['hands_setting']
                report['physical_restored']=report.get('final_physical_mode')==baseline['physical_mode']
                if not report['hands_setting_restored'] or not report['physical_restored']:raise RuntimeError('Temporary operation baseline restoration did not verify.')
            except Exception as e:errors.append('operation_restoration: '+repr(e))
        if not report.get('parent_exited'):end_guard()
        report['cleanup_errors']=errors
        if report.get('parent_exited'):
            try:
                # The lease has exited. Recheck its values after the last reader
                # and panel client have finished, including a baseline that was On.
                if not report.get('release_timeout'):
                    restore_crash_baseline(d, baseline, report, a.output / 'infrared.pending.json')
            except Exception as error:
                errors.append('Owner baseline: ' + str(error))
            end_guard()
            finish_recovery(a.output, report)
        else:
            save_json(a.output / 'result.json', report)
        print(json.dumps({k:v for k,v in report.items() if k in ['tracking_restored','sensor_restored','release_timeout','physical_off_restored_if_required','cleanup_errors']}),flush=True)
        if not restoration_verified(report):
            raise RuntimeError('Owner restoration unconfirmed; inspect result.json')

def recover_parent(device, folder, report, errors):
    resources = recovery_module()
    completed = report.setdefault('resources_restored', [])
    try:
        resources.retire_parent_resources(device, folder, report['baseline'], errors, completed)
    except Exception as error:
        errors.append('Control recovery: ' + str(error))
        return
    sid = folder.name
    try:
        cleanup_home_text(device, folder, sid)
        keeper='/data/local/tmp/pfdm-simulated-connection-'+sid
        deadline=time.monotonic()+30
        while resources.present(device, keeper):
            if time.monotonic()>=deadline:raise RuntimeError('Native connection cleanup is still pending; reservation retained.')
            time.sleep(.2)
    except Exception as error:
        errors.append('Control files: ' + str(error))
    try:
        marker=folder/'system-dialog-helper.json'
        if marker.exists() and json.loads(marker.read_text(encoding='utf-8')).get('owned'):
            if device.shell('pm','list','packages','--user','0','pt.pfdm.systemdialogs').strip():device.adb('uninstall','pt.pfdm.systemdialogs')
            if device.shell('pm','list','packages','--user','0','pt.pfdm.systemdialogs').strip():raise RuntimeError('System-dialog helper remains installed.')
            device.shell('rm','-f','/data/local/tmp/pfdm-system-dialog-'+sid+'.owned')
            save_json(marker, {'owned': False, 'package': 'pt.pfdm.systemdialogs'})
    except Exception as error:
        errors.append('System dialog helper: ' + str(error))
    try:
        saved=folder/'session.json'
        previous=json.loads(saved.read_text(encoding='utf-8')) if saved.exists() else {}
        package=previous.get('app','');pid=previous.get('adopted_pid')
        if previous.get('opened_by_session') and re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+',package) and pid and resources.read_pid(device, package)==pid:
            device.shell('am','force-stop',package)
    except Exception as error:
        errors.append('Session application: ' + str(error))

def view_restoration_verified(report):
    return all(not info.get('started') or (info.get('restored') is True and not info.get('cleanup_error'))
               for info in (report.get('drift_stabilizer', {}), report.get('roll_leveler', {}), report.get('view_turn', {})))

def restoration_verified(report):
    return (not report.get('cleanup_errors') and not report.get('release_timeout') and
            view_restoration_verified(report) and
            all(report.get(key) is True for key in ('tracking_restored','sensor_restored','physical_off_restored_if_required')))

def restore_crash_baseline(device, baseline, report, debt=None):
    """Each value is checked and put back on its own. One that cannot be (a baseline that was never
    read, a refused write) is reported at the end and never stops the others, the infrared light and the displays included."""
    device.assert_identity()
    problems = []
    def step(name, action):
        try:
            action()
        except Exception as error:
            problems.append(name + ': ' + str(error))
    def put_setting(key, setting, flag):
        report[flag] = False
        wanted = baseline.get(key)
        if wanted == 'null' and key == 'tracking':
            # The setting did not exist before the session: deleting it is how it goes back (as the lease does).
            if device.setting('system', setting) != 'null':
                device.shell('settings', 'delete', 'system', setting)
        elif wanted in ('0', '1'):
            if device.setting('system', setting) != wanted:
                device.shell('settings', 'put', 'system', setting, wanted)
        else:
            raise RuntimeError('the baseline of ' + setting + ' is unknown (' + repr(wanted) + ')')
        report[flag] = device.setting('system', setting) == wanted
    def put_sensor():
        report['sensor_restored'] = False
        if baseline.get('sensor') not in ('0', '1'):
            raise RuntimeError('the baseline of the presence sensor is unknown (' + repr(baseline.get('sensor')) + ')')
        if device.read_sensor() != baseline['sensor']:
            device.shell('service', 'call', 'yvr_runtime', '13', 'i32', baseline['sensor'])
        report['sensor_restored'] = device.read_sensor() == baseline['sensor']
    def put_displays():
        def panel():
            return physical_mode(device.shell('dumpsys', 'SurfaceFlinger', '--displays'))
        if baseline.get('physical_mode') not in ('On', 'Off'):
            raise RuntimeError('the baseline of the displays is unknown (' + repr(baseline.get('physical_mode')) + ')')
        if panel() != baseline['physical_mode']:
            power_key(device, 'KEYCODE_SLEEP' if baseline['physical_mode'] == 'Off' else 'KEYCODE_WAKEUP', 'session owner recovery', 'put the displays back as before the session that ended without its owner')
        deadline = time.monotonic() + 4
        while panel() != baseline['physical_mode'] and time.monotonic() < deadline:
            time.sleep(.15)
        report['final_physical_mode'] = panel()
        report['physical_off_restored_if_required'] = report['final_physical_mode'] == baseline['physical_mode']
    step('tracking', lambda: put_setting('tracking', 'vr_tracking_enabled', 'tracking_restored'))
    step('hand tracking', lambda: put_setting('hands_setting', 'xr_tracking_hand_enabled', 'hands_setting_restored'))
    step('presence sensor', put_sensor)
    step('infrared light', lambda: restore_infrared_light(device, baseline, report, debt))
    step('displays', put_displays)
    if not report.get('hands_setting_restored'):
        problems.append('Hand-tracking preference restoration did not verify.')
    if problems:
        raise RuntimeError('; '.join(problems))

def finish_recovery(output, report):
    report['parent_cleanup_complete'] = restoration_verified(report)
    save_json(output / 'result.json', report)
    if report['parent_cleanup_complete']:
        try:
            recovery_module().require_reservation(output.parent).unlink()
        except Exception as error:
            report['parent_cleanup_complete'] = False
            report['cleanup_errors'].append('Reservation: ' + str(error))
            save_json(output / 'result.json', report)

def retry_recovery(output, helper):
    output = output.resolve()
    if output.name != 'owner' or output.parent.parent != (ROOT / 'HeadsetLauncher/state').resolve():
        raise ValueError('Expected a Control owner folder in Manager state.')
    recovery = recovery_module()
    recovery.require_reservation(output.parent)
    marker_file = output / 'parent-exited.json'
    result = output / 'result.json'
    marker = json.loads((marker_file if marker_file.exists() else result).read_text(encoding='utf-8'))
    if marker.get('parent_exited') is not True:
        raise RuntimeError('Control has not exited.')
    report = json.loads(result.read_text(encoding='utf-8')) if result.exists() else dict(marker)
    baseline = marker['baseline']
    if baseline != report['baseline']:
        raise RuntimeError('The owner baseline changed.')
    device = helper.Device(resolve_owner_transport(helper)['Serial'], 'D3_4.7.0.190')
    open_identity(device, helper)
    if device.expected_serial != baseline['serial']:
        raise RuntimeError('The headset or boot changed after Control stopped.')
    if (device.expected_boot, device.expected_firmware) != (baseline['boot'], baseline['firmware']):
        # The same headset restarted after Control stopped. The restart ended the
        # helpers, the lease and the routes, so nothing of this owner is left to stop; keeping the reservation only
        # locked every start button until it was deleted by hand. Say so and let the session go: Take back then
        # clears its files and puts tracking and hand tracking back (reset_control.recover_unconfirmed), with no
        # write here.
        save_json(output / 'headset-restarted.json', {'boot_before': baseline['boot'], 'boot_now': device.expected_boot,
                                                      'firmware_now': device.expected_firmware, 'utc': helper.utc()})
        recovery.require_reservation(output.parent).unlink()
        return
    helper.enforce_binder_review()
    if recovery.present(device, '/data/local/tmp/pfdm-simulated-connection-' + output.parent.name):
        raise RuntimeError('The previous Control session is still closing.')
    errors = []
    recover_parent(device, output.parent, report, errors)
    report['cleanup_errors'] = errors
    try:
        # A timed-out release is not a success on retry if its remote process survived.
        if report.get('release_timeout'):
            running = device.shell('ps','-A','-o','PID,ARGS')
            if any(helper.REMOTE_LEASE in line.split() for line in running.splitlines()):
                raise RuntimeError('The headset lease is still running.')
            report['release_timeout'] = False
        restore_crash_baseline(device, baseline, report, output / 'infrared.pending.json')
    except Exception as error:
        errors.append('Owner baseline: ' + str(error))
    finish_recovery(output, report)
    if not report['parent_cleanup_complete']:
        raise RuntimeError('Headset restoration is still pending; inspect owner/result.json.')

if __name__=='__main__':main()
