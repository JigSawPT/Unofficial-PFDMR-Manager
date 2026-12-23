"""Built-in Windows Sandbox (.wsb) launcher for isolated control sessions.

Generates a temporary .wsb configuration with the minimum mapped folders:
- a staged read-only folder containing only the WinForms client and guest runner;
- a writable per-session exchange folder for frames, commands and receipts.

Networking, audio input, video input and printer redirection are disabled inside
the guest: all host-guest communication goes through the mapped exchange folder,
while ADB, keys, Python and headset ownership stay on this PC.
"""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SESSION_RE = re.compile(r'^[a-f0-9]{32}$')

GUEST_CLIENT_DIR = r'C:\PFDM\client'
GUEST_IPC_ROOT = r'C:\PFDM\ipc'
GUEST_POWERSHELL = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'

CLIENT_SCRIPT_NAME = 'Open-SandboxControl.ps1'
RUNNER_SCRIPT_NAME = 'Run-SandboxControl.ps1'
WSB_FILE_NAME = 'session.wsb'
SHUTDOWN_SIGNAL_NAME = 'shutdown-sandbox.request'

# Active Windows Sandbox session processes only. WindowsSandboxServer.exe is the
# permanent Windows 11 24H2+ background host service and stays alive with zero
# running sandboxes, so it must never be treated as an open Sandbox.
ACTIVE_SANDBOX_IMAGES = frozenset({
    'windowssandbox.exe',
    'windowssandboxclient.exe',
    'windowssandboxremotesession.exe',
})

ALREADY_OPEN_MESSAGE = (
    'Another Windows Sandbox is already open. Windows only allows one Sandbox at a time. '
    'Close it, then try again. The headset was not accessed.'
)
MISSING_EXE_MESSAGE = (
    'Windows Sandbox launcher (WindowsSandbox.exe) was not found. '
    'Enable Windows Sandbox in Windows Features, then try again. The headset was not accessed.'
)

GUEST_RUNNER_TEMPLATE = r"""# Runs inside Windows Sandbox only. Starts Open-SandboxControl.ps1 and shuts down the guest when the host finishes.
param(
    [Parameter(Mandatory=$true)][string]$SharedFolder,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-f0-9]{32}$')][string]$SessionId
)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Write-AtomicJson([string]$Name, [hashtable]$Data) {
    try {
        $target = Join-Path $SharedFolder $Name
        $tmp = $target + '.next'
        $text = ($Data | ConvertTo-Json -Compress)
        [System.IO.File]::WriteAllText($tmp, $text, $utf8)
        if (Test-Path -LiteralPath $target) {
            [System.IO.File]::Replace($tmp, $target, $null)
        } else {
            [System.IO.File]::Move($tmp, $target)
        }
    } catch { }
}

$configPath = Join-Path $SharedFolder 'client-config.json'
$deadline = [DateTime]::UtcNow.AddSeconds(20)
while (-not (Test-Path -LiteralPath $configPath) -and [DateTime]::UtcNow -lt $deadline) {
    Start-Sleep -Milliseconds 200
}

try {
    if (-not (Test-Path -LiteralPath $configPath)) {
        throw 'Shared session folder did not appear inside Windows Sandbox.'
    }
    $client = Join-Path $PSScriptRoot 'Open-SandboxControl.ps1'
    & $client -SharedFolder $SharedFolder -SessionId $SessionId
} catch {
    if (-not (Test-Path -LiteralPath (Join-Path $SharedFolder 'client-ready.json'))) {
        Write-AtomicJson 'client-error.json' @{ session = $SessionId; error = $_.Exception.Message }
    }
} finally {
    $shutdownPath = Join-Path $SharedFolder 'shutdown-sandbox.request'
    $waitUntil = [DateTime]::UtcNow.AddSeconds(45)
    while (-not (Test-Path -LiteralPath $shutdownPath) -and [DateTime]::UtcNow -lt $waitUntil) {
        Start-Sleep -Milliseconds 200
    }
    if (Test-Path -LiteralPath $shutdownPath) {
        $shutdownExe = Join-Path $env:SystemRoot 'System32\shutdown.exe'
        if (Test-Path -LiteralPath $shutdownExe) {
            & $shutdownExe /s /f /t 0
        }
    }
}
"""


def sandbox_executable():
    system_root = os.environ.get('SystemRoot') or r'C:\Windows'
    return Path(system_root) / 'System32' / 'WindowsSandbox.exe'


def wsb_cli_path():
    local = os.environ.get('LOCALAPPDATA')
    if local:
        candidate = Path(local) / 'Microsoft' / 'WindowsApps' / 'wsb.exe'
        if candidate.is_file():
            return candidate
    found = shutil.which('wsb.exe')
    return Path(found) if found else None


def _is_link_or_junction(path):
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, 'isjunction', None)
    if is_junction is not None and is_junction(str(path)):
        return True
    return False


def _validated_host_dir(path, label):
    raw = str(path)
    if raw.startswith('\\\\'):
        raise ValueError(f'{label} must be a local folder, not a UNC path.')
    candidate = Path(path)
    if _is_link_or_junction(candidate) or not candidate.is_dir():
        raise ValueError(f'{label} must be an existing non-linked host folder.')
    resolved = candidate.resolve()
    if str(resolved).startswith('\\\\') or str(resolved) == resolved.anchor:
        raise ValueError(f'{label} must be a narrow local host folder, not a drive root.')
    return resolved


def validate_session_id(session_id):
    if not isinstance(session_id, str) or not SESSION_RE.fullmatch(session_id):
        raise ValueError('A new 32-character hexadecimal session ID is required.')
    return session_id


def build_wsb_xml(client_dir, shared_dir, session_id):
    """Build the minimal valid .wsb XML configuration for one control session."""
    validate_session_id(session_id)
    resolved_client = _validated_host_dir(client_dir, 'Client folder')
    resolved_shared = _validated_host_dir(shared_dir, 'Session IPC folder')
    if resolved_shared.name != session_id:
        raise ValueError('Session IPC folder name must match the session ID.')

    guest_ipc = GUEST_IPC_ROOT + '\\' + session_id
    guest_runner = GUEST_CLIENT_DIR + '\\' + RUNNER_SCRIPT_NAME
    logon_cmd = (
        f'{GUEST_POWERSHELL} -NoProfile -STA -WindowStyle Hidden '
        f'-ExecutionPolicy Bypass -Command '
        f'"for($i=0;$i -lt 100 -and -not (Test-Path -LiteralPath \'{guest_runner}\');$i++)'
        f'{{Start-Sleep -Milliseconds 200}}; '
        f'. \'{guest_runner}\' -SharedFolder \'{guest_ipc}\' -SessionId \'{session_id}\'"'
    )

    root = ET.Element('Configuration')
    ET.SubElement(root, 'vGPU').text = 'Default'
    ET.SubElement(root, 'Networking').text = 'Disable'
    ET.SubElement(root, 'AudioInput').text = 'Disable'
    ET.SubElement(root, 'VideoInput').text = 'Disable'
    ET.SubElement(root, 'PrinterRedirection').text = 'Disable'

    mapped = ET.SubElement(root, 'MappedFolders')
    for host_folder, sandbox_folder, read_only in (
        (str(resolved_client), GUEST_CLIENT_DIR, 'true'),
        (str(resolved_shared), guest_ipc, 'false'),
    ):
        entry = ET.SubElement(mapped, 'MappedFolder')
        ET.SubElement(entry, 'HostFolder').text = host_folder
        ET.SubElement(entry, 'SandboxFolder').text = sandbox_folder
        ET.SubElement(entry, 'ReadOnly').text = read_only

    logon = ET.SubElement(root, 'LogonCommand')
    ET.SubElement(logon, 'Command').text = logon_cmd

    ET.indent(root, space='  ')
    return ET.tostring(root, encoding='unicode') + '\n'


def stage_session_files(run_dir, shared_dir, client_source, session_id):
    """Stage the read-only guest client folder and the temporary session.wsb file."""
    validate_session_id(session_id)
    run_dir = Path(run_dir)
    shared_dir = Path(shared_dir)
    client_source = Path(client_source)
    if not client_source.is_file():
        raise FileNotFoundError(f'Sandbox client script is missing: {client_source}')

    client_dir = run_dir / 'client'
    client_dir.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(client_source, client_dir / CLIENT_SCRIPT_NAME)
    (client_dir / RUNNER_SCRIPT_NAME).write_bytes(b'\xef\xbb\xbf' + GUEST_RUNNER_TEMPLATE.encode('utf-8'))

    wsb_xml = build_wsb_xml(client_dir, shared_dir, session_id)
    wsb_path = run_dir / WSB_FILE_NAME
    wsb_path.write_text(wsb_xml, encoding='utf-8')
    return {'client_dir': client_dir, 'wsb_path': wsb_path, 'xml': wsb_xml}


def _list_windows_processes():
    if os.name != 'nt':
        return []

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ('dwSize', wintypes.DWORD),
            ('cntUsage', wintypes.DWORD),
            ('th32ProcessID', wintypes.DWORD),
            ('th32DefaultHeapID', ctypes.c_size_t),
            ('th32ModuleID', wintypes.DWORD),
            ('cntThreads', wintypes.DWORD),
            ('th32ParentProcessID', wintypes.DWORD),
            ('pcPriClassBase', wintypes.LONG),
            ('dwFlags', wintypes.DWORD),
            ('szExeFile', wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    invalid = ctypes.c_void_p(-1).value
    if not snap or snap == invalid:
        return []
    rows = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            rows.append((int(entry.th32ProcessID), entry.szExeFile))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return rows


def running_sandbox_processes(process_list_fn=None):
    listing = (process_list_fn or _list_windows_processes)()
    return [(pid, name) for pid, name in listing if (name or '').casefold() in ACTIVE_SANDBOX_IMAGES]


def list_wsb_instances(wsb_cli):
    if not wsb_cli or not Path(wsb_cli).is_file():
        return None
    try:
        result = subprocess.run(
            [str(wsb_cli), 'list', '--raw'],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding='utf-8-sig', errors='replace', timeout=15, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    environments = data.get('WindowsSandboxEnvironments')
    if not isinstance(environments, list):
        return None
    active = []
    for item in environments:
        if isinstance(item, dict):
            status = str(item.get('Status') or item.get('status') or '').strip().casefold()
            if status in ('stopped', 'exited'):
                continue
            ident = next(
                (item.get(key) for key in ('Id', 'id', 'InstanceId', 'instanceId', 'SandboxId', 'sandboxId')
                 if isinstance(item.get(key), str) and item.get(key).strip()),
                None,
            )
            if ident is not None:
                active.append(ident.strip())
            else:
                active.append(json.dumps(item, sort_keys=True))
        elif isinstance(item, str) and item.strip():
            active.append(item.strip())
    return active


def stop_wsb_instance(wsb_cli, instance_id, timeout=45):
    if not wsb_cli or not Path(wsb_cli).is_file() or not instance_id:
        return False
    try:
        result = subprocess.run(
            [str(wsb_cli), 'stop', '--id', str(instance_id), '--raw'],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding='utf-8-sig', errors='replace', timeout=timeout, creationflags=NO_WINDOW,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def detect_running_sandbox(wsb_cli=None, process_list_fn=None):
    ids = list_wsb_instances(wsb_cli)
    processes = running_sandbox_processes(process_list_fn)
    return {
        'running': bool(ids) or bool(processes),
        'instance_ids': ids if ids is not None else [],
        'processes': processes,
    }


def _same_path(left, right):
    try:
        return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))
    except OSError:
        return False


class SandboxSession:
    """Lifecycle of one Windows Sandbox opened by the Manager."""

    def __init__(self, session_id, run_dir, shared_dir, client_source, *,
                 sandbox_exe=None, wsb_cli='auto', popen=subprocess.Popen,
                 process_list_fn=None, list_instances_fn=None, stop_instance_fn=None):
        self.session_id = validate_session_id(session_id)
        self.run_dir = Path(run_dir)
        self.shared_dir = Path(shared_dir)
        self.client_source = Path(client_source)
        self.sandbox_exe = Path(sandbox_exe) if sandbox_exe is not None else sandbox_executable()
        self.wsb_cli = wsb_cli_path() if wsb_cli == 'auto' else (Path(wsb_cli) if wsb_cli else None)
        self._popen = popen
        self._process_list_fn = process_list_fn
        self._list_instances_fn = list_instances_fn
        self._stop_instance_fn = stop_instance_fn

        self.client_dir = self.run_dir / 'client'
        self.wsb_path = self.run_dir / WSB_FILE_NAME
        self.process = None
        self.pid = None
        self.instance_id = None
        self.opened = False
        self.started_at = None

    def _list_instances(self):
        if self._list_instances_fn is not None:
            return self._list_instances_fn()
        return list_wsb_instances(self.wsb_cli)

    def _stop_instance(self, instance_id, timeout):
        if self._stop_instance_fn is not None:
            return self._stop_instance_fn(instance_id, timeout)
        return stop_wsb_instance(self.wsb_cli, instance_id, timeout=timeout)

    def preflight(self):
        existing_ids = self._list_instances()
        existing_procs = running_sandbox_processes(self._process_list_fn)
        if existing_ids or existing_procs:
            raise RuntimeError(ALREADY_OPEN_MESSAGE)
        if not self.sandbox_exe.is_file():
            raise RuntimeError(MISSING_EXE_MESSAGE)

    def start(self):
        self.preflight()
        if os.environ.get('PFDM_FORBID_REAL_WINDOWS') == '1' and _same_path(self.sandbox_exe, sandbox_executable()):
            raise RuntimeError('Refusing to launch real Windows Sandbox while PFDM_FORBID_REAL_WINDOWS=1.')
        staged = stage_session_files(self.run_dir, self.shared_dir, self.client_source, self.session_id)
        self.client_dir = staged['client_dir']
        self.wsb_path = staged['wsb_path']
        self.process = self._popen([str(self.sandbox_exe), str(self.wsb_path)], stdin=subprocess.DEVNULL)
        self.pid = getattr(self.process, 'pid', None)
        self.opened = True
        self.started_at = time.monotonic()
        self.refresh_instance_id()
        return self

    def refresh_instance_id(self):
        if not self.opened or self.instance_id is not None:
            return self.instance_id
        ids = self._list_instances()
        if ids is not None and len(ids) == 1:
            self.instance_id = ids[0]
        return self.instance_id

    def is_alive(self):
        if not self.opened:
            return False
        self.refresh_instance_id()
        if self.instance_id is not None:
            ids = self._list_instances()
            if ids is not None:
                return self.instance_id in ids
        if self.process is not None and self.process.poll() is None:
            return True
        if self.wsb_cli is not None or self._list_instances_fn is not None:
            ids = self._list_instances()
            if ids:
                return True
        return False

    def startup_failure(self, grace_seconds=5.0):
        if not self.opened:
            return None
        self.refresh_instance_id()
        if self.instance_id is not None:
            ids = self._list_instances()
            if ids is not None and self.instance_id not in ids:
                return 'Windows Sandbox closed before the control window opened. The headset was not accessed.'
            return None
        if self.process is not None:
            code = self.process.poll()
            if code is not None:
                if code != 0:
                    return f'Windows Sandbox exited before the control window opened (exit {code}). The headset was not accessed.'
                has_wsb = self.wsb_cli is not None or self._list_instances_fn is not None
                if not has_wsb and self.started_at is not None and (time.monotonic() - self.started_at) >= grace_seconds:
                    if not running_sandbox_processes(self._process_list_fn):
                        return 'Windows Sandbox closed before the control window opened. The headset was not accessed.'
        return None

    def _confirmed_stopped(self):
        self.refresh_instance_id()
        proc_done = self.process is None or self.process.poll() is not None
        has_wsb = self.wsb_cli is not None or self._list_instances_fn is not None
        if self.instance_id is not None:
            ids = self._list_instances()
            return ids is not None and self.instance_id not in ids and proc_done
        if has_wsb:
            ids = self._list_instances()
            return ids is not None and len(ids) == 0 and proc_done
        return proc_done

    def _terminate_own_process(self):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            self.process.terminate()
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                self.process.kill()
                self.process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        except OSError:
            pass

    def close(self, wait_guest_seconds=10.0, stop_timeout=45.0):
        """Close ONLY the Windows Sandbox instance opened by this session."""
        if not self.opened:
            return False
        if self.shared_dir.is_dir():
            try:
                (self.shared_dir / SHUTDOWN_SIGNAL_NAME).write_text(self.session_id, encoding='utf-8')
            except OSError:
                pass
        deadline = time.monotonic() + max(0.0, wait_guest_seconds)
        while True:
            if self._confirmed_stopped():
                return True
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)

        if self.instance_id is not None:
            self._stop_instance(self.instance_id, stop_timeout)
            stop_deadline = time.monotonic() + 10.0
            while time.monotonic() < stop_deadline:
                if self._confirmed_stopped():
                    return True
                time.sleep(0.2)
            self._terminate_own_process()
            return self._confirmed_stopped()

        self._terminate_own_process()
        return self._confirmed_stopped()

    def cleanup(self, remove_ipc=True):
        """Remove the temporary .wsb file, staged read-only client folder, and exchange folder."""
        try:
            if self.wsb_path.exists():
                self.wsb_path.unlink()
        except OSError:
            pass
        if self.client_dir.exists():
            shutil.rmtree(self.client_dir, ignore_errors=True)
        if remove_ipc:
            ipc_root = self.run_dir / 'ipc'
            if ipc_root.exists():
                shutil.rmtree(ipc_root, ignore_errors=True)
