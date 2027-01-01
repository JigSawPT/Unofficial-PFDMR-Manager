"""Opt-in Sandbox frontend, with the existing control backend staying on this PC.

Import and the default plan are inert. Only --execute may launch Windows Sandbox.
No ADB key, Python dependency or project source folder is shared with the guest.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import sandbox_launcher
from stereo_view import SECTION_SIZES, section_size

ROOT = Path(__file__).resolve().parents[2]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FEATURE = 'Containers-DisposableClientVM'
STARTUP_TIMEOUT = 150.0
MAX_IPC_JSON_BYTES = 65536


def _powershell_executable():
    # Always the full System32 path, never a name looked up in PATH or the current folder.
    return os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


_powershell_exe = _powershell_executable


def client_config(session):
    from game_input import CONTROLLER_BUTTONS
    from game_panel import KEYS, SHORTCUTS
    from hover_help import TEXT
    shortcuts=[]
    for key,_meaning,label in SHORTCUTS:
        if key not in ('M','Home','RCtrl+S','RCtrl+G','RCtrl+Esc'):continue
        help_key='releaseInputs' if key=='RCtrl+Esc' else label
        if not TEXT.get(help_key):raise ValueError('The offered shortcut has no common hover help: '+label)
        # The guest sends the channel's own command names; the keyboard combinations exist only in the host window.
        shortcuts.append({'label':label,'key':{'RCtrl+Esc':'Escape','RCtrl+S':'F12','RCtrl+G':'F9'}.get(key,key),'toggle':key in ('M','RCtrl+G'),
                          'requires_view':key in ('M','Home'),'help_key':help_key})
    return {'session':session,'keys':KEYS,'help':dict(TEXT),'shortcuts':shortcuts,
            'buttons':[{'side':side,'label':label,'control':control,
                        'help_key':'pcvr '+label if 'pcvr '+label in TEXT else label}
                       for side,label,control in CONTROLLER_BUTTONS]}


def feature_message(state):
    if state == 'Enabled':
        return None
    if state in ('EnablePending', 'DisablePending'):
        return 'Windows Sandbox needs a Windows restart. Save your work and restart Windows yourself, then try again. This app will not restart this PC.'
    if state in ('Disabled', 'DisabledWithPayloadRemoved'):
        return ('Windows Sandbox is not enabled. In an administrator PowerShell window, run '
                'Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All -NoRestart. '
                'Then save your work and restart Windows yourself. No setting was changed by this app.')
    return 'Windows Sandbox availability could not be verified. Check Windows optional features before trying again. No setting was changed by this app.'


def feature_state():
    command = ("$ErrorActionPreference='Stop';try{(Get-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM).State.ToString()}"
               "catch{$f=Get-CimInstance Win32_OptionalFeature -Filter \"Name='Containers-DisposableClientVM'\";"
               "switch($f.InstallState){1{'Enabled'}2{'Disabled'}3{'DisabledWithPayloadRemoved'}default{'Unknown'}}}")
    result = subprocess.run([_powershell_executable(), '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, text=True, errors='replace', timeout=30, creationflags=NO_WINDOW)
    return result.stdout.strip() if result.returncode == 0 else 'Unknown'


def _read_json_object(path, max_bytes=MAX_IPC_JSON_BYTES):
    """Read a bounded JSON object from the shared IPC folder; return (raw_bytes, dict) or (None, None)."""
    try:
        with Path(path).open('rb') as handle:
            raw = handle.read(max_bytes + 1)
    except OSError:
        return None, None
    if not raw or len(raw) > max_bytes:
        return None, None
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    return raw, data


SANDBOX_WINDOW_TITLES = frozenset({'windows sandbox', 'sandbox do windows'})
SANDBOX_IMAGE_NAMES = frozenset({
    'windowssandboxclient.exe',
    'windowssandboxremotesession.exe',
    'windowssandbox.exe',
})


def is_sandbox_window(title, image_name=''):
    base = Path(image_name).name.casefold() if image_name else ''
    if base in SANDBOX_IMAGE_NAMES:
        return True
    return (title or '').strip().casefold() in SANDBOX_WINDOW_TITLES


def _window_image_name(window):
    import ctypes
    from ctypes import wintypes
    pid = wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    if not pid.value:
        return ''
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ''
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ''
    finally:
        kernel.CloseHandle(handle)


def restore_sandbox_window():
    """Windows Sandbox's own window minimizes when another window takes focus (for example one click
    on the Manager), and a minimized Sandbox has no interactive session. Restore it without taking focus.
    Returns True when a minimized Sandbox window was restored."""
    if os.name != 'nt' or os.environ.get('PFDM_FORBID_REAL_WINDOWS') == '1':
        return False
    import ctypes
    from ctypes import wintypes
    user = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window, _):
        length = user.GetWindowTextLengthW(window)
        if length and user.IsIconic(window):
            title = ctypes.create_unicode_buffer(length + 1)
            user.GetWindowTextW(window, title, length + 1)
            if is_sandbox_window(title.value, _window_image_name(window)):
                found.append(window)
        return True
    user.EnumWindows(each, 0)
    for window in found:
        user.ShowWindow(window, 4)  # SW_SHOWNOACTIVATE
    return bool(found)


def checked_paths(session):
    if not re.fullmatch(r'[a-f0-9]{32}', session or ''):
        raise ValueError('A new launcher session ID is required.')
    run = ROOT / 'HeadsetLauncher/AndroidControl/runs' / session
    # Only this fresh, narrow IPC folder is eligible for sharing. It contains no
    # runtime config, local profile, ADB keys or source code.
    return run, run / 'ipc' / session


def create_launcher(session_id, run_dir, shared_dir, client_source):
    return sandbox_launcher.SandboxSession(session_id, run_dir, shared_dir, client_source)


def execute(args):
    run, shared = checked_paths(args.session)
    message = feature_message(feature_state())
    if message:
        raise RuntimeError(message)
    if args.stop_file.exists():
        return 0
    client = ROOT / 'HeadsetLauncher/AndroidControl/Open-SandboxControl.ps1'
    launcher = create_launcher(args.session, run, shared, client)
    # Refuse before creating session folders or touching the headset if another Sandbox is open.
    launcher.preflight()
    shared.mkdir(parents=True, exist_ok=False)
    (shared / 'client-config.json').write_text(json.dumps(client_config(args.session)), encoding='utf-8')
    backend = None
    try:
        launcher.start()
        start_time = time.monotonic()
        deadline = start_time + STARTUP_TIMEOUT
        receipt = None
        restored_once = False
        poll_count = 0
        while receipt is None:
            if args.stop_file.exists():
                return 0
            _, err_doc = _read_json_object(shared / 'client-error.json')
            if err_doc is not None and err_doc.get('session') == args.session:
                detail = str(err_doc.get('error') or 'unknown error').strip()
                raise RuntimeError(f'The Sandbox client failed to start: {detail}. The headset was not accessed.')
            _, ready_doc = _read_json_object(shared / 'client-ready.json')
            if ready_doc is not None:
                receipt = ready_doc
                break
            poll_count += 1
            if poll_count % 10 == 0:
                launcher.refresh_instance_id()
                early_failure = launcher.startup_failure()
                if early_failure:
                    raise RuntimeError(early_failure)
            now = time.monotonic()
            if not restored_once and (now - start_time) >= 20.0:
                restore_sandbox_window()
                restored_once = True
            if now >= deadline:
                raise TimeoutError('The Sandbox client did not report ready. No headset process was started.')
            time.sleep(.1)
        launcher.refresh_instance_id()
        if receipt.get('session') != args.session or receipt.get('via') != 'via Windows Sandbox':
            raise RuntimeError('Sandbox client readiness belongs to another session.')
        if args.stop_file.exists() or (shared / 'client-closed.json').exists():
            return 0
        command = [sys.executable, '-B', str(ROOT / 'HeadsetLauncher/StandaloneControl/unified_mouse.py'),
                   '--execute', '--live', '--mode', args.mode, '--session', args.session,
                   '--stop-file', str(args.stop_file), '--sandbox-folder', str(shared),
                   '--sandbox-parent', str(os.getpid()),
                   '--max-fps', str(args.max_fps), '--max-size', str(args.max_size), '--tracking', args.tracking,
                   '--video-view', getattr(args,'video_view','2d'), '--mirror', getattr(args,'mirror','clean')]
        if args.panels_off:
            command.append('--panels-off')
        command += advanced_flags(args)
        with (run / 'backend.log').open('wb') as log:
            backend = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            heartbeat, heartbeat_at = None, time.monotonic()
            ticks = 0
            while backend.poll() is None:
                raw, live_doc = _read_json_object(shared / 'client-live.json')
                if raw is not None and raw != heartbeat and live_doc.get('session') == args.session:
                    heartbeat, heartbeat_at = raw, time.monotonic()
                ticks += 1
                sandbox_gone = (ticks % 10 == 0) and (not launcher.is_alive())
                # A discarded/disconnected guest may never deliver FormClosing.
                # Host monotonic liveness, not a comparison of guest/host clocks.
                if (sandbox_gone or (shared / 'stop.request').exists()
                        or (shared / 'client-closed.json').exists() or time.monotonic() - heartbeat_at > 15):
                    args.stop_file.parent.mkdir(parents=True, exist_ok=True)
                    args.stop_file.write_text('Stop Sandbox control', encoding='utf-8')
                time.sleep(.1)
        return backend.returncode
    finally:
        # Only a Sandbox this session opened is closed (below), after the backend restores the headset.
        # The backend owns restoration; this wrapper never claims its result.
        if backend is not None and backend.poll() is None:
            args.stop_file.parent.mkdir(parents=True, exist_ok=True)
            args.stop_file.write_text('Stop Sandbox backend after wrapper failure', encoding='utf-8')
            # Wait only for the child we started. Never kill ADB or a process by name.
            try:
                backend.wait(timeout=45)
            except subprocess.TimeoutExpired:
                print('The host backend has not finished restoration. The session remains active; use the "Take back headset control" button.', file=sys.stderr)
                # Retain the child and active launcher session. Exiting this
                # wrapper early would allow another owner while cleanup runs.
                while backend.poll() is None:
                    time.sleep(.25)
        if shared.is_dir():
            try:
                (shared / 'host-closed.json').write_text(json.dumps({
                    'session': args.session,
                    'backend_started': backend is not None,
                    'backend_exit': backend.poll() if backend else None,
                }), encoding='utf-8')
            except OSError:
                pass
        if launcher.opened:
            closed = launcher.close()
            (run / 'sandbox.json').write_text(json.dumps({'opened': True, 'closed': closed}), encoding='utf-8')
        launcher.cleanup(remove_ipc=True)


def advanced_flags(args):
    """The advanced settings of Headset settings (bit rate, picture queue, Wi-Fi), passed on to the host backend as they came."""
    flags = []
    if getattr(args, 'video_bit_rate', None) is not None:
        flags += ['--video-bit-rate', str(args.video_bit_rate)]
    if getattr(args, 'picture_queue', None):
        flags += ['--picture-queue', args.picture_queue]
    if getattr(args, 'wifi', None):
        flags += ['--wifi', args.wifi]
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--live', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--session')
    parser.add_argument('--stop-file', type=Path)
    parser.add_argument('--mode', choices=['view', 'cursor', 'controllers'], default='cursor')
    parser.add_argument('--video-view', choices=['2d','half_sbs'], default='2d', help=argparse.SUPPRESS)
    parser.add_argument('--mirror', choices=['standard', 'clean'], default='clean')
    parser.add_argument('--tracking', choices=['3dof', '6dof'], default='3dof')
    parser.add_argument('--max-fps', type=int, choices=range(30, 91), default=60)
    parser.add_argument('--max-size', type=section_size, choices=SECTION_SIZES, default=720)
    parser.add_argument('--panels-off', action='store_true')
    parser.add_argument('--video-bit-rate', type=int, choices=range(2, 25), metavar='2..24')
    parser.add_argument('--picture-queue', choices=['all', 'two', 'newest'])
    parser.add_argument('--wifi', choices=['normal', 'session'])
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'inert': True, 'launcher': 'built-in Windows Sandbox (.wsb)',
                          'guest': 'PowerShell/WinForms client only', 'adb_keys_shared': False,
                          'networking': 'Disable', 'backend': 'existing host unified_mouse.py'}))
        return 0
    if not args.stop_file:
        parser.error('--stop-file is required with --execute.')
    try:
        return execute(args)
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
