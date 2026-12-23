"""Recovery receipts for the files and ADB routes created by one Control session."""
import hashlib
import json
import re
import time
from pathlib import Path


def _files(kind, token):
    if kind == 'video' and re.fullmatch(r'0[0-9a-f]{7}', token):
        return ['/data/local/tmp/pfdm-play-clock-' + token, '/data/local/tmp/pfdm-play-video-' + token + '.jar']
    if kind == 'clean' and re.fullmatch(r'0[0-9a-f]{7}', token):
        return ['/data/local/tmp/pfdm-clean-clock-' + token, '/data/local/tmp/pfdm-clean-' + token + '.jar']
    if kind == 'window' and re.fullmatch(r'0[0-9a-f]{7}', token):
        return ['/data/local/tmp/pfdm-window-' + token + '.jar']
    if kind == 'wifi' and re.fullmatch(r'[0-9a-f]{32}', token):
        return ['/data/local/tmp/pfdm-wifi-' + token + '.dex']
    if kind == 'reverse' and re.fullmatch(r'[0-9a-f]{32}', token):
        return []
    raise ValueError('Invalid session resource name.')


def _digest(shell, path):
    # These paths are constructed by _files from a validated token.
    reply = shell(f'if [ -e {path} ]; then sha256sum {path}; else echo ABSENT; fi').strip()
    if reply == 'ABSENT':
        return None
    fields = reply.split()
    if len(fields) != 2 or fields[1] != path or not re.fullmatch('[0-9a-f]{64}', fields[0]):
        raise RuntimeError('Could not verify ' + path)
    return fields[0]


def _route(adb, kind, token, endpoint):
    if kind in ('wifi', 'window'):
        return None
    command = 'reverse' if kind == 'reverse' else 'forward'
    matches = []
    for line in adb(command, '--list').splitlines():
        if not line.strip():
            continue
        device, source, target = line.split()
        if kind == 'reverse' and source == 'tcp:29741':
            matches.append((source, target))
        elif kind == 'video' and device == endpoint and target == 'localabstract:scrcpy_' + token:
            matches.append((source, target))
        elif kind == 'clean' and device == endpoint and target == 'localabstract:pfdm_clean_' + token:
            matches.append((source, target))
    if len(matches) > 1:
        raise RuntimeError('More than one ADB route matches the session receipt.')
    return matches[0] if matches else None


def begin(session, kind, token, sources=(), reverse_target=None):
    """Record intent before any transfer or mapping. Short administrative calls have no Control owner."""
    reserved = bool(getattr(session, 'reserved', False))
    guest_clean = bool(getattr(session, 'guest', False) and kind == 'clean')
    if not reserved and not guest_clean:
        return None
    folder = getattr(session, 'output', None)
    if folder is None:
        return None
    owned_control = bool(reserved and re.fullmatch(r'standalone-[0-9a-f]{32}', folder.name))
    guest_folder = bool(guest_clean and re.fullmatch(r'guest-mirror-[0-9a-f]{32}', folder.name))
    if (not owned_control and not guest_folder) or folder.name != getattr(session, 'id', None):
        return None
    paths = _files(kind, token)
    if len(paths) != len(sources) or not session.serial or not str(session.boot).isdecimal():
        raise ValueError('Missing Control session resource identity.')
    if kind == 'reverse' and not re.fullmatch(r'tcp:[1-9][0-9]{0,4}', reverse_target or ''):
        raise ValueError('Invalid reverse target.')
    if _route(session.adb_run, kind, token, session.endpoint) or any(_digest(session.shell, p) for p in paths):
        raise RuntimeError('A session resource already occupies this file or route.')
    receipt = folder / f'resource-{kind}-{token}.pending.json'
    if receipt.exists():
        raise RuntimeError('An existing session resource still awaits recovery.')
    record = {
        'session': session.id, 'serial': session.serial, 'boot': str(session.boot), 'endpoint': session.endpoint,
        'kind': kind, 'token': token, 'reverse_target': reverse_target,
        'hashes': [hashlib.sha256(Path(source).read_bytes()).hexdigest() for source in sources],
    }
    temporary = receipt.with_suffix('.writing')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(record, stream)
    temporary.replace(receipt)
    return receipt


def wait_holder_exit(shell, kind, token, timeout=5):
    """ADB closes the holder's input or video socket. Observe exit without signalling a numeric PID."""
    marker = 'scid=' + token if kind == 'video' else 'resource=' + token
    java = {'video': 'com.genymobile.scrcpy.Server', 'window': 'pfdm.WinStream', 'clean': 'pfdm.SingleEye'}.get(kind, 'pfdm.net.WifiLowLatency')
    deadline = time.monotonic() + timeout
    while True:
        listing = shell('ps -A -o PID,PPID,ARGS').splitlines()
        if not listing or listing[0].split() != ['PID', 'PPID', 'ARGS']:
            raise RuntimeError('Could not verify that the session helper stopped.')
        for row in listing[1:]:
            fields = row.split()
            if (len(fields) >= 5 and fields[0].isdecimal() and java in fields and marker in fields
                    and fields[2].rsplit('/', 1)[-1] in ('app_process', 'app_process32', 'app_process64')):
                break
        else:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('The session helper still owns its files.')
        time.sleep(.1)


def _restore(shell, adb, receipt, session_id, serial, boot, endpoint, any_boot=False):
    record = json.loads(receipt.read_text(encoding='utf-8'))
    kind, token = record['kind'], record['token']
    paths = _files(kind, token)
    hashes = record['hashes']
    restarted = record['boot'] != str(boot)
    if (receipt.parent.name != session_id or record['session'] != session_id
            or record['serial'] != serial or (restarted and not any_boot)
            or receipt.name != f'resource-{kind}-{token}.pending.json'
            or len(hashes) != len(paths) or not all(re.fullmatch('[0-9a-f]{64}', h) for h in hashes)):
        raise RuntimeError('Session resource receipt does not match this headset.')
    # Android reverse routes follow the device. ADB forward reports the original transport explicitly.
    # A headset restart drops every ADB route of the old boot; only the files, checked by hash, remain.
    route = None if restarted else _route(adb, kind, token, record['endpoint'])
    if route and (kind in ('video', 'clean') or route == ('tcp:29741', record['reverse_target'])):
        if kind in ('video', 'clean') and record['endpoint'] != endpoint:
            raise RuntimeError('The saved video route still belongs to another ADB endpoint.')
        if not re.fullmatch(r'tcp:[1-9][0-9]{0,4}', route[0]):
            raise RuntimeError('Unexpected ADB route in the session receipt.')
        command = 'forward' if kind in ('video', 'clean') else 'reverse'
        adb(command, '--remove', route[0])
        if _route(adb, kind, token, endpoint) == route:
            raise RuntimeError('ADB route removal was not confirmed.')
    # A missing route, or a reverse rebound to a different peer, means our old mapping is gone.
    if paths and not restarted:
        wait_holder_exit(shell, kind, token)
    for path, expected in zip(paths, hashes):
        actual = _digest(shell, path)
        if actual is None:
            continue
        if actual != expected:
            raise RuntimeError('Unexpected contents in ' + path)
        shell('rm', '-f', path)
        if _digest(shell, path) is not None:
            raise RuntimeError('File removal was not confirmed for ' + path)
    receipt.unlink()


def finish(session, receipt):
    _restore(session.shell, session.adb_run, receipt, session.id, session.serial, session.boot, session.endpoint)


def recover_previous_boot_wifi(shell, packaged_dex):
    """An unjournalled lock holder cannot survive a reboot or reuse its random file name."""
    listing = shell("find /data/local/tmp -maxdepth 1 -type f -name 'pfdm-wifi-*.dex'")
    paths = [path for path in listing.splitlines()
             if re.fullmatch(r'/data/local/tmp/pfdm-wifi-[0-9a-f]{32}\.dex', path)]
    removed = []
    if paths:
        boot = int(shell('grep', '^btime', '/proc/stat').split()[1])
        expected = hashlib.sha256(packaged_dex().read_bytes()).hexdigest()
        for path in paths:
            # adb push preserves mtime. ctime records when this copy reached the device.
            if int(shell('stat', '-c', '%Z', path)) < boot and _digest(shell, path) == expected:
                shell('rm', '-f', path)
                if _digest(shell, path) is not None:
                    raise RuntimeError('Previous Wi-Fi helper removal was not confirmed.')
                removed.append(path)
    return removed


def recover_orphan_wifi(shell, packaged_dex, *, min_age_seconds=0.0):
    """Remove /data/local/tmp/pfdm-wifi-*.dex files whose hash matches our helper and that no running
    app_process references (covers same-boot orphans safely without disturbing any active holder).
    When min_age_seconds > 0, skips freshly pushed files (by device ctime) to avoid racing an in-flight start()."""
    listing = shell("find /data/local/tmp -maxdepth 1 -type f -name 'pfdm-wifi-*.dex'")
    paths = [path.strip() for path in (listing or '').splitlines()
             if re.fullmatch(r'/data/local/tmp/pfdm-wifi-[0-9a-f]{32}\.dex', path.strip())]
    if not paths:
        return []
    ps_lines = (shell('ps -A -o PID,ARGS') or '').splitlines()
    if not ps_lines or ps_lines[0].split()[:2] != ['PID', 'ARGS']:
        return []
    active_lines = [row for row in ps_lines[1:] if 'app_process' in row]
    now_epoch = None
    if min_age_seconds and min_age_seconds > 0:
        try:
            now_epoch = int((shell('date', '+%s') or '').strip())
        except (TypeError, ValueError):
            return []
    expected = hashlib.sha256(packaged_dex().read_bytes()).hexdigest()
    removed = []
    for path in paths:
        filename = path.rsplit('/', 1)[-1]
        token = filename[len('pfdm-wifi-'):-len('.dex')]
        if any(filename in row or token in row for row in active_lines):
            continue
        if now_epoch is not None:
            try:
                ctime = int((shell('stat', '-c', '%Z', path) or '').strip())
            except (TypeError, ValueError):
                continue
            if (now_epoch - ctime) < min_age_seconds:
                continue
        if _digest(shell, path) != expected:
            continue
        shell('rm', '-f', path)
        if _digest(shell, path) is not None:
            raise RuntimeError('Orphan Wi-Fi helper removal was not confirmed for ' + path)
        removed.append(path)
    return removed


def wifi_hold_owner_alive(pending_path, alive=None):
    """True when the receipt belongs to a hold that is still running on this PC (the Manager's own
    Wi-Fi low-latency hold) and did not report a failed cleanup. Such a helper is not a leftover."""
    pending = Path(pending_path)
    try:
        record = json.loads(pending.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return False
    if not isinstance(record, dict) or record.get('cleanup_failed'):
        return False
    pid, created = record.get('host_pid'), record.get('host_created_ticks')
    if type(pid) is not int or type(created) is not int:
        return False
    if alive is None:
        try:
            from parent_process import is_instance_alive as alive
        except Exception:
            return False
    try:
        return bool(alive(pid, created))
    except Exception:
        return False


def clear_wifi_hold_pending(shell, pending_path, packaged_dex=None):
    """Verify and clear a retained wifi-hold-pending.json receipt once the headset helper/file is gone."""
    pending = Path(pending_path)
    if not pending.is_file():
        return False
    record = json.loads(pending.read_text(encoding='utf-8-sig'))
    if not isinstance(record, dict):
        raise RuntimeError('Invalid Wi-Fi hold recovery receipt.')
    token = record.get('token')
    remote = record.get('remote')
    if token and re.fullmatch(r'[0-9a-f]{32}', str(token)):
        if not remote:
            remote = '/data/local/tmp/pfdm-wifi-' + token + '.dex'
    elif remote and re.fullmatch(r'/data/local/tmp/pfdm-wifi-[0-9a-f]{32}\.dex', str(remote)):
        token = remote[len('/data/local/tmp/pfdm-wifi-'):-len('.dex')]
    else:
        token = None
        remote = None
    if remote:
        ps_lines = (shell('ps -A -o PID,ARGS') or '').splitlines()
        if not ps_lines or ps_lines[0].split()[:2] != ['PID', 'ARGS']:
            raise RuntimeError('Could not verify whether the previous Wi-Fi helper stopped.')
        filename = remote.rsplit('/', 1)[-1]
        if any('app_process' in row and (filename in row or token in row) for row in ps_lines[1:]):
            raise RuntimeError('Previous Wi-Fi low-latency helper is still running on the headset.')
        actual = _digest(shell, remote)
        if actual is not None:
            if packaged_dex is None:
                raise RuntimeError('Previous Wi-Fi helper file still exists on the headset: ' + remote)
            expected = hashlib.sha256(packaged_dex().read_bytes()).hexdigest()
            if actual != expected:
                raise RuntimeError('Unexpected contents in ' + remote)
            shell('rm', '-f', remote)
            if _digest(shell, remote) is not None:
                raise RuntimeError('Previous Wi-Fi helper removal was not confirmed for ' + remote)
    pending.unlink(missing_ok=True)
    return True


def recover(shell, adb, folder, session_id, serial, boot, endpoint):
    """Called under the existing owner mutex, after verifying identity and the death of Control."""
    errors = []
    for receipt in sorted(folder.glob('resource-*.pending.json')):
        try:
            _restore(shell, adb, receipt, session_id, serial, boot, endpoint)
        except Exception as exc:
            errors.append(f'{receipt.name}: {exc}')
    if errors:
        raise RuntimeError('; '.join(errors))


def recover_ended(shell, adb, folder, session_id, serial, boot, endpoint):
    """Human takeover of a session that ended without confirming its cleanup (for example the headset
    restarted mid-session). Same receipts and hash checks as recover(); a different boot is allowed because the
    restart already ended the helpers and dropped the routes."""
    errors = []
    for receipt in sorted(folder.glob('resource-*.pending.json')):
        try:
            _restore(shell, adb, receipt, session_id, serial, boot, endpoint, any_boot=True)
        except Exception as exc:
            errors.append(f'{receipt.name}: {exc}')
    if errors:
        raise RuntimeError('; '.join(errors))
