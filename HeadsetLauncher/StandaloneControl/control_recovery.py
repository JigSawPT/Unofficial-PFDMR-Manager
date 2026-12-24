"""Restore the interrupted Control session while its owner holds the capture mutex."""
import hashlib
import json
from pathlib import Path
import re
import time

from home_widget import CONFIG, HOME, PACKAGE, parse_ack
from home_widget_support import APPMGR, REMOVE_ACTION, OPEN_ACTION, receiver_guard, home_receiver_guard


HERE = Path(__file__).resolve().parent
FIXED = {tool: '/data/local/tmp/pfdm-standalone-' + tool for tool in ('preview', 'controller')}
FREQUENCY = 'SpatialHome_SystemFrequencyMode'


def present(device, path):
    # Callers construct all paths from constants and the validated session token.
    reply = device.shell(f'if test -e {path} || test -L {path}; then echo PRESENT; else echo ABSENT; fi')
    if reply not in ('ABSENT', 'PRESENT'):
        raise RuntimeError('Unable to check ' + path)
    return reply == 'PRESENT'


def extend_baseline(device, baseline):
    baseline.update(serial=device.expected_serial, firmware=device.expected_firmware,
                    hands_setting=device.setting('system', 'xr_tracking_hand_enabled'),
                    frequency_setting=device.setting('system', FREQUENCY),
                    fixed_present={tool: present(device, remote) for tool, remote in FIXED.items()})


def require_reservation(folder):
    if not re.fullmatch(r'standalone-[0-9a-f]{32}', folder.name):
        raise ValueError('Invalid Control session folder.')
    path = folder.parent / 'headset-reserva.json'
    record = json.loads(path.read_text(encoding='utf-8-sig'))
    if record.get('projeto') != 'PDFM_MANAGER' or record.get('sessao') != folder.name:
        raise RuntimeError('Another session has the headset reservation.')
    return path


def remove_matching(device, path, digest):
    if not present(device, path):
        return
    # Verify and unlink in the same shell invocation; never follow a replacement link.
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Invalid file digest.')
    result = device.shell(f'test -f {path} && test ! -L {path} && '
                          f'test "$(sha256sum {path})" = "{digest}  {path}" && '
                          f'rm -- {path} && test ! -e {path} && echo REMOVED')
    if result != 'REMOVED':
        raise RuntimeError('Could not verify removal of the recorded file ' + path)


def retire_fixed(device, baseline, tool):
    path = FIXED[tool]
    if baseline['fixed_present'][tool] or not present(device, path):
        return
    if any(path in line.split()[1:] for line in device.shell('ps', '-A', '-o', 'PID,ARGS').splitlines()):
        raise RuntimeError('Session helper is still running: ' + path)
    remove_matching(device, path, hashlib.sha256((HERE / 'build' / tool).read_bytes()).hexdigest())


def read_pid(device, package):
    value = device.shell('pidof ' + package + ' || true')
    if value and not value.isdecimal():
        raise RuntimeError('Ambiguous process identity for ' + package)
    return value


def physical_hz(display):
    values = re.findall(r'\bactiveMode=([0-9.]+) Hz', display.split('Virtual Display', 1)[0])
    return float(values[0]) if len(values) == 1 else None


def home_hz(native, pid=None):
    rates = re.findall(r'(?m)^\s*Home pid:([0-9]+), VrMode:[0-9]+[^\r\n]*?RefreshRate:([\d.]+)', native)
    return float(rates[0][1]) if len(rates) == 1 and (pid is None or rates[0][0] == pid) else None


def read_receipt(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def confirm_home_retired(device, widget, token, record, ack, focus, gpu):
    def remote_ack():
        if not present(device, ack):
            return None
        raw = device.shell('cat', ack)
        fields = raw.split('|')
        receipt = parse_ack(raw, token, fields[2]) if len(fields) > 2 and fields[2].isdecimal() else None
        if not receipt:
            raise RuntimeError('Home receipt ownership was not confirmed.')
        return receipt

    current = read_pid(device, HOME)
    observed = remote_ack()
    pids = {pid for pid in (record.get('home_pid'), observed['pid'] if observed else None)
            if isinstance(pid, str) and pid.isdecimal()}
    if present(device, focus):
        fields = device.shell('cat', focus).strip().split('|')
        if len(fields) < 5 or fields[:2] != ['PFDM_HOME_FOCUS1', token] or not fields[2].isdecimal():
            raise RuntimeError('Home focus receipt ownership was not confirmed.')
        pids.add(fields[2])
    if present(device, gpu):
        fields = device.shell('cat', gpu).strip().split('|')
        if len(fields) != 4 or fields[:2] != ['PFDM_HOME_GPU1', token] or fields[-1] != 'end':
            raise RuntimeError('Home GPU receipt ownership was not confirmed.')
    if not current or (pids and current not in pids):
        return
    if not pids:
        raise RuntimeError('The Home writer could not be identified; its files were retained.')

    # A fresh acknowledgement takes precedence over a previous local copy.
    previous = record.get('native_ack')
    previous = previous if isinstance(previous, dict) else {}
    expected = previous.get('baseline') if (previous.get('session'), previous.get('pid')) == (token, current) else None
    if observed and observed['pid'] == current and expected is None:
        expected = observed['baseline']
    restored = widget / 'crash-restored.json'
    saved = read_receipt(restored)
    if (not observed and type(expected) is int and expected in (0, 1, 2) and
            (saved.get('session'), saved.get('pid'), saved.get('mode')) == (token, current, 'restored') and
            type(saved.get('actual')) is int and type(saved.get('baseline')) is int and
            saved['actual'] == saved['baseline'] == expected):
        return
    deadline = time.monotonic() + 8
    while True:
        if (observed and observed['pid'] == current and observed['mode'] == 'restored' and
                (expected is None or observed['baseline'] == expected)):
            temporary = restored.with_suffix('.tmp')
            temporary.write_text(json.dumps(observed), encoding='utf-8')
            temporary.replace(restored)
            return
        if read_pid(device, HOME) != current:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('Home has not confirmed the end of this session.')
        time.sleep(.2)
        observed = remote_ack()


def retire_home(device, folder, baseline):
    widget = folder / 'home-widget'
    if not widget.is_dir():
        return
    token = folder.name.removeprefix('standalone-')
    download = '/sdcard/Download/'
    ack = download + 'pfdm-home-input-' + token + '.ack'
    stage = download + 'pfdm-' + folder.name + '.widget'
    record = read_receipt(widget / 'widget.json')
    if present(device, CONFIG):
        fields = device.shell('cat', CONFIG).split('|')
        if fields[:4] != [baseline['serial'], 'D3_4.7.0.190', baseline['boot'], token]:
            raise RuntimeError('The current Home configuration belongs to another session.')
        # A mode change can be interrupted between its push and rename. The
        # on-device header identifies the last published mode, even then.
        digest = device.shell('sha256sum', CONFIG).split()[0]
        remove_matching(device, CONFIG, digest)
    archives = list(widget.glob('home-input-v*.widget'))
    if present(device, stage):
        if len(archives) != 1:
            raise RuntimeError('Missing the exact session widget archive.')
        digest = hashlib.sha256(archives[0].read_bytes()).hexdigest()
        if device.shell('sha256sum', stage).split()[0] != digest:
            raise RuntimeError('The staged Home widget has changed.')
        # This is the existing widget removal action; no component is opened.
        receiver_guard(device.shell('dumpsys', 'activity', 'broadcasts'), int(read_pid(device, APPMGR)))
        device.shell('am', 'broadcast', '-a', REMOVE_ACTION, '-p', APPMGR, '--es', 'pkg', PACKAGE)
        remove_matching(device, stage, digest)
    paths = [ack, ack + '.tmp', download + 'pfdm-home-input-' + token + '.tmp',
             download + 'pfdm-home-focus-' + token + '.ack', download + 'pfdm-home-gpu-' + token + '.txt']
    if not any(present(device, path) for path in paths):
        return
    confirm_home_retired(device, widget, token, record, ack, paths[3], paths[4])
    device.shell('rm', '-f', *paths)
    if any(present(device, path) for path in paths):
        raise RuntimeError('Home session files are still present.')


def retire_home_after_end(device, folder):
    """Take back of a session that ended without its own cleanup (no reservation, maybe a new boot): remove its
    Home widget files. The staged widget only when it still matches the session's archive; the shared mode file
    only when it names this session. The Home has no session to confirm any more."""
    if not re.fullmatch(r'standalone-[0-9a-f]{32}', folder.name):
        raise ValueError('Invalid Control session folder.')
    widget = folder / 'home-widget'
    token = folder.name.removeprefix('standalone-')
    download = '/sdcard/Download/'
    errors = []
    if present(device, CONFIG):
        fields = device.shell('cat', CONFIG).split('|')
        if len(fields) > 3 and fields[3] == token:
            remove_matching(device, CONFIG, device.shell('sha256sum', CONFIG).split()[0])
    stage = download + 'pfdm-' + folder.name + '.widget'
    if present(device, stage):
        archives = list(widget.glob('home-input-v*.widget')) if widget.is_dir() else []
        if len(archives) != 1:
            errors.append('Missing the exact session widget archive.')
        else:
            digest = hashlib.sha256(archives[0].read_bytes()).hexdigest()
            if device.shell('sha256sum', stage).split()[0] != digest:
                errors.append('The staged Home widget has changed.')
            else:
                receiver_guard(device.shell('dumpsys', 'activity', 'broadcasts'), int(read_pid(device, APPMGR)))
                device.shell('am', 'broadcast', '-a', REMOVE_ACTION, '-p', APPMGR, '--es', 'pkg', PACKAGE)
                remove_matching(device, stage, digest)
    paths = [download + 'pfdm-home-input-' + token + '.ack', download + 'pfdm-home-input-' + token + '.ack.tmp',
             download + 'pfdm-home-input-' + token + '.tmp', download + 'pfdm-home-focus-' + token + '.ack',
             download + 'pfdm-home-gpu-' + token + '.txt', download + 'pfdm-home-text-' + token + '.cmd',
             download + 'pfdm-home-text-' + token + '.tmp', download + 'pfdm-home-text-' + token + '.ack']
    device.shell('rm', '-f', *paths)
    if any(present(device, path) for path in paths):
        # An awake Home poller checks CONFIG every 0.2 s and stops writing focus/gpu once CONFIG is absent.
        time.sleep(0.4)
        device.shell('rm', '-f', *paths)
    if any(present(device, path) for path in paths):
        errors.append('Home session files are still present.')
    if errors:
        raise RuntimeError('; '.join(errors))


def restore_home_rate(device, baseline, folder, settle_seconds=30):
    if not (folder / 'home-widget').is_dir():
        return
    before = baseline.get('frequency_setting')
    initial = (baseline.get('home_hz'), physical_hz(baseline['physical']))
    if initial[1] is None:
        raise RuntimeError('The original effective Home or physical refresh rate was not available.')
    if device.setting('system', FREQUENCY) != before:
        raise RuntimeError('Home refresh preference changed outside this Control session.')
    # A control session pauses the runtime dump for its whole life (the dump
    # crashes the runtime while layers are created), so the Home rate it started with is never measured (home_hz None) and
    # a session that was killed could never be recovered. Without that measure, the Home is accepted as put back when,
    # with Home settled, it runs at the unchanged saved preference and the panel at its original rate; anything else is
    # still refused as before, and nothing is written here.
    unmeasured = initial[0] is None
    def read_settled():
        # Registration is checked with Android while Home is starting. Never
        # poll the VR runtime dump during its cold start or in an input loop.
        deadline = time.monotonic() + 30
        while True:
            pid = read_pid(device, HOME)
            if pid:
                raw = device.shell('dumpsys', 'activity', 'broadcasts')
                try:
                    home_receiver_guard(raw, int(pid), OPEN_ACTION)
                    break
                except RuntimeError:
                    pass
            if time.monotonic() >= deadline:
                raise RuntimeError('Home did not finish starting after its session ended.')
            time.sleep(.5)
        return (home_hz(device.shell('dumpsys', 'vrruntimeservice_native', '-d'), pid),
                physical_hz(device.shell('dumpsys', 'SurfaceFlinger', '--displays')))

    current = read_settled()
    if unmeasured:
        if before in ('72', '80', '90') and current == (float(before), initial[1]):
            return
        # A rate nobody ever chose has no preference to compare with: still unchosen, with Home at the rate the panel had.
        if before == 'null' and device.setting('system', FREQUENCY) == 'null' and initial[1] and current == (initial[1], initial[1]):
            return
        raise RuntimeError('The original effective Home refresh rate was not measured during the session, and Home now runs at '
                           + repr(current) + ' Hz instead of its saved preference.')
    if current == initial:
        return
    if before not in ('72', '80', '90') or initial != (float(before), float(before)):
        raise RuntimeError('The previous effective rates differed from the saved Home preference.')

    def restart():
        # Home reloads its preference on restart. No frequency outside the saved one is kept.
        device.shell('am', 'start', '-W', '-S', '-n', HOME + '/com.yvr.launchersdk.UnityPlayerActivity', timeout=30)

    def ask(hz):
        device.shell('settings', 'put', 'system', FREQUENCY, hz)
        if device.setting('system', FREQUENCY) != hz:
            raise RuntimeError('Home refresh preference was not saved.')
        restart()

    def wait_for(expected):
        deadline = time.monotonic() + settle_seconds
        while True:
            if read_settled() == expected:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(.3, deadline - time.monotonic()))

    # Measured: one restart while the runtime stayed at 90 and the
    # saved preference at 72 left both Home and the physical display at 90.
    # Writing the preference again and waiting, as the frequency tool does, is
    # the first attempt. If the runtime still disagrees, align it and apply the
    # saved preference once more. The saved preference is the only rate kept.
    ask(before)
    if wait_for(initial):
        return
    current = read_settled()
    aligned = current[0]
    if aligned not in (72.0, 80.0, 90.0) or current != (aligned, aligned):
        raise RuntimeError('Home and the physical display did not return to their original refresh rates.')
    ask(str(int(aligned)))
    if not wait_for((aligned, aligned)):
        raise RuntimeError('Home and the physical display did not return to their original refresh rates.')
    ask(before)
    if not wait_for(initial):
        raise RuntimeError('Home and the physical display did not return to their original refresh rates.')


def retire_parent_resources(device, folder, baseline, errors, completed):
    require_reservation(folder)
    device.assert_identity()
    if (baseline.get('serial'), baseline.get('boot'), baseline.get('firmware')) != (
            device.expected_serial, device.expected_boot, device.expected_firmware):
        raise RuntimeError('Recovery receipt is for another headset or boot.')
    def try_resource(name, action):
        if name in completed:
            return
        try:
            device.assert_identity()
            action()
            completed.append(name)
        except Exception as exc:
            errors.append(name + ': ' + str(exc))

    def transport():
        from session_resources import recover
        return recover(device.shell, device.adb, folder, folder.name, baseline['serial'],
                       baseline['boot'], device.endpoint)

    try_resource('session transport', transport)
    try_resource('Home widget', lambda: retire_home(device, folder, baseline))
    if 'Home widget' in completed:
        try_resource('Home refresh rate', lambda: restore_home_rate(device, baseline, folder))
    for tool in FIXED:
        try_resource(tool, lambda tool=tool: retire_fixed(device, baseline, tool))
