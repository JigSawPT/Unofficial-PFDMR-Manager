"""Remove everything the Manager added to this PC; importing is inert.

Outside its own folder the Manager can leave a firewall rule, the
OpenXR runtime setting, the headset's USB driver, a startup shortcut, its SteamVR add-on and SteamVR's hand tracking
setting, and a running ADB server. Each has a fixed identity, so it is found again without any record:

  firewall rule      PFDM-SteamLinkVR-UDP10400 (udp_rule.py)
  adb's rules        the Windows Firewall rules for a program inside the Manager's folder: the first time the Manager's
                     adb starts, Windows asks whether it may use the network and makes inbound rules for adb.exe,
                     allow or block, whatever the answer
  USB driver         the driver package whose original name is yvr_winusb.inf and whose provider is Play For Dream Inc.
  startup shortcut   "Unofficial PFDMR Manager.lnk" in this user's Startup folder (CompanionDialog.cs)
  SteamVR add-on     external_drivers entries of openvrpaths.vrpath named pfdm_hidmaestro (emulated_controllers.py)
  hand tracking      only through the note emulated_controllers.py keeps while a connection runs
  sharper picture    SteamVR's Steam Link stream settings, only through the note stream_picture.py keeps beside the
                     record below (steamvr-picture.json) while a connection with Sharper picture through Steam Link runs
  SteamVR kept open  SteamVR's "On disconnect, exit SteamVR after" (driver_vrlink.wirelessShutdownTimeout), only through
                     the note steamvr_keep_open.py keeps beside the record below (steamvr-keep-open.json) while the fix that keeps SteamVR open
                     has it at Never. It is not put back when the Manager opens: it is a fix the person keeps on.
  ADB server         an adb.exe running from inside the Manager's folder

The one exception is the OpenXR value from before the Manager changed it: PFDMHeadset.exe --set-openxr-runtime keeps it,
before the change, in %LOCALAPPDATA%\\PFDM Manager\\pc-changes.json (whether the key and value existed, the previous
value, and the value the Manager wrote). It is put back only while the current value is still the one the Manager
wrote; otherwise it is left and the list says so.

    python pc_traces.py --list                                      what is there and what Remove does (reads only)
    python pc_traces.py --remove [--remove-driver] [--from-manager]   remove it, then read every item again
        [--accept-openxr-path]                                      put the OpenXR runtime from before back although its file is not in
                                                                    Program Files or a Steam library (otherwise it waits for this)
The USB driver stays unless --remove-driver is given (other Android tools may use it).
    python pc_traces.py --recover-steamvr                           when the Manager opens: with SteamVR closed, put back what an
                                                                    earlier PC VR connection left changed in SteamVR (nothing else)

Order: no session may be running; SteamVR's add-on, hand tracking and stream settings, only while
SteamVR is closed;
one elevated PowerShell (Windows asks once) for the firewall rules, the OpenXR setting and the USB driver
(pnputil /delete-driver <oemNN.inf> /uninstall, without /force); the startup shortcut; the ADB server of the Manager's
own folder (kill-server with that adb.exe, and only when no other program's adb runs); the record last.
Left alone on purpose: the .NET runtime, Python, this PC's ADB key, the headset's own permission for this PC, captures,
Steam's own firewall rules and other SteamVR settings, an OpenXR runtime changed after the Manager, Windows Sandbox.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

RULE_NAME = 'PFDM-SteamLinkVR-UDP10400'
RULE_NAMES = ('PFDM-SteamLinkVR-UDP10400', 'PFDM-SteamLinkVR-IPv6Disc-In', 'PFDM-SteamLinkVR-IPv6Disc-Out')
SHORTCUT = 'Unofficial PFDMR Manager.lnk'
DRIVER_INF = 'yvr_winusb.inf'
DRIVER_PROVIDER = 'Play For Dream Inc.'
ADDON = 'pfdm_hidmaestro'
OPENXR_KEY = r'SOFTWARE\Khronos\OpenXR\1'
OPENXR_VALUE = 'ActiveRuntime'
RECORD_FOLDER = 'PFDM Manager'
RECORD_FILE = 'pc-changes.json'
STEAMVR_PROCESSES = ('vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe')
MUTEX = 'Local\\PFDM_Headset_Launcher'
UAC_DECLINED = 'declined'
# The elevated PowerShell's exit code: one bit for each part it could not do; 1223 is Windows' "cancelled".
FIREWALL_FAILED, OPENXR_FAILED, DRIVER_FAILED, DRIVER_RESTART, ADB_RULES_FAILED = 1, 2, 4, 8, 16
NOT_STARTED = 99

TITLE = 'Remove everything the Manager added to this PC'
DRIVER_BOX = 'Also remove the USB driver'
DRIVER_WARNING = 'Other Android tools that use this driver may stop seeing their device.'
# The line before each button that makes a lasting change on this PC. The same words are in
# HoverHelpText.cs, FirstUse/content.json and workarounds.py; a test keeps them equal.
LASTING = 'This stays on your PC until you press "Remove everything the Manager added to this PC", in the Manager menu.'
STOP_PCVR = 'PC VR is connected. Press the "Disconnect" button in PC VR Direct, or run pfdm.ps1 pcvr disconnect, first.'
STOP_SESSION = 'Stop the session first.'
MANAGER_OPEN = ('The Manager is open. Stop any session and exit the Manager first, or use "Remove everything the '
                'Manager added to this PC" in its Manager menu.')
DONE_IN_MANAGER = 'Done. Exit the Manager now, then you can delete its folder.'
DONE = 'Done. You can delete the Manager\'s folder now.'
LEFT = 'Some things are still on this PC: see the list.'
# When Windows did not give administrator permission, the summary says what is needed, not only the line of each item.
LEFT_ADMIN = LEFT + ' Removing them needs an administrator account.'
NO_ADMIN = 'still there: Windows did not get administrator permission'
NOT_TOUCHED = ('Not touched: your captures, the .NET runtime, Python, this PC\'s key for the headset, the headset\'s '
               'permission for this PC, and Steam\'s own settings and firewall rules.')

NAMES = {
    'addon': 'SteamVR add-on for the virtual controllers',
    'hand_tracking': 'SteamVR hand tracking',
    'picture': 'Sharper Steam Link picture',
    'keep_open': 'SteamVR kept open when Steam Link leaves',
    'firewall': 'Firewall rule for Steam Link',
    'adb_firewall': 'Windows Firewall rules for the Manager\'s headset connection',
    'openxr': 'OpenXR runtime',
    'driver': 'USB driver',
    'shortcut': 'Startup shortcut',
    'adb': 'The Manager\'s headset connection program',
    'record': 'The Manager\'s note of the OpenXR change',
}
ORDER = ('addon', 'hand_tracking', 'picture', 'keep_open', 'firewall', 'adb_firewall', 'openxr', 'driver', 'shortcut', 'adb', 'record')
ELEVATED = ('firewall', 'adb_firewall', 'openxr', 'driver')
CLOSE_STEAMVR = 'close SteamVR, then press the "Remove" button again'


# ----- reading this PC -----

def _encoded(script):
    return base64.b64encode(script.encode('utf-16-le')).decode('ascii')


def powershell_exe():
    return os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


def powershell(script, timeout=60):
    """Run PowerShell without a window; returns (exit code, what it printed)."""
    result = subprocess.run([powershell_exe(), '-NoProfile', '-NonInteractive', '-EncodedCommand',
                             _encoded('$ProgressPreference = "SilentlyContinue"; ' + script)],
                            capture_output=True, text=True, errors='replace', timeout=timeout, creationflags=NO_WINDOW)
    return result.returncode, (result.stdout or '').strip() or (result.stderr or '')


# PowerShell closes a single-quoted string at ' and also at the typographic quotes U+2018, U+2019, U+201A and U+201B (a
# quote character followed by another one stays inside it), so every one of them is doubled.
_QUOTES = "'\u2018\u2019\u201a\u201b"


def _quote(text):
    return "'" + ''.join(c + c if c in _QUOTES else c for c in str(text)) + "'"


def firewall_rule(run=powershell):
    """True or False when any of the Manager's Steam Link firewall rules are or are not there; None when unreadable."""
    names = ','.join(_quote(name) for name in RULE_NAMES)
    try:
        code, output = run('$r = @(Get-NetFirewallRule -Name ' + names + ' -ErrorAction SilentlyContinue -ErrorVariable e); '
                           "if (@($e | Where-Object { $_.CategoryInfo.Category -ne 'ObjectNotFound' }).Count) { exit 2 }; "
                           "if ($r.Count) { 'found' } else { 'none' }")
    except Exception:
        return None
    words = (output or '').split()
    if code == 0 and 'found' in words:
        return True
    if code == 0 and 'none' in words:
        return False
    return None


def _rules_under(root):
    """PowerShell for the firewall rules whose program is inside `root` (its application filters, then their rules).
    Windows always has application filters of its own; none at all means they could not be read (in Windows Sandbox the
    firewall's WMI classes answer empty, without an error), and that stops with an error."""
    return ('$root = ' + _quote(str(root).rstrip('\\/') + '\\') + '; $all = @(Get-NetFirewallApplicationFilter -ErrorAction Stop); '
            "if (-not $all.Count) { throw 'The firewall rules could not be read.' }; "
            '$all | Where-Object { $_.Program -and [Environment]::ExpandEnvironmentVariables([string]$_.Program).StartsWith($root, [StringComparison]::OrdinalIgnoreCase) } | '
            'Get-NetFirewallRule -ErrorAction Stop')


def program_rules(root, run=powershell):
    """How many Windows Firewall rules there are for a program inside the Manager's folder (Windows makes them for adb.exe
    when it first asks about it); None when the rules could not be read."""
    try:
        code, output = run('@(' + _rules_under(root) + ').Count')
    except Exception:
        return None
    words = (output or '').split()
    if code == 0 and words and words[-1].isdigit():
        return int(words[-1])
    return None


def pnputil_list():
    """What pnputil /enum-drivers prints, or None when it could not run."""
    pnputil = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'pnputil.exe'
    try:
        result = subprocess.run([str(pnputil), '/enum-drivers'], capture_output=True, text=True, errors='replace',
                                timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def driver_packages(text):
    """The published names (oemNN.inf) of the driver packages whose original name is yvr_winusb.inf and whose provider
    is Play For Dream Inc.; one block per package, separated by an empty line. Only the values are compared, not the
    labels, which Windows translates. None when text is None."""
    if text is None:
        return None
    found, block = [], []
    for line in list(str(text).splitlines()) + ['']:
        if line.strip():
            block.append(line)
            continue
        values = [part.split(':', 1)[1].strip() for part in block if ':' in part]
        published = [value for value in values if value.lower().startswith('oem') and value.lower().endswith('.inf')
                     and value[3:-4].isdigit()]
        lowered = [value.lower() for value in values]
        if published and DRIVER_INF.lower() in lowered and DRIVER_PROVIDER.lower() in lowered:
            found.append(published[0].lower())
        block = []
    return found


def openxr_registry():
    """{'key': bool, 'value': bool, 'data': text or None} of HKLM\\SOFTWARE\\Khronos\\OpenXR\\1 ActiveRuntime (64-bit
    view). Raises OSError when it cannot be read."""
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OPENXR_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return {'key': False, 'value': False, 'data': None}
    with key:
        try:
            data = winreg.QueryValueEx(key, OPENXR_VALUE)[0]
        except FileNotFoundError:
            return {'key': True, 'value': False, 'data': None}
    return {'key': True, 'value': True, 'data': data if isinstance(data, str) else None}


def processes():
    """[(exe name in lower case, full path or None)] of the processes this user can see."""
    if os.name != 'nt':
        return []
    import ctypes
    import ctypes.wintypes as wt

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wt.DWORD), ('cntUsage', wt.DWORD), ('th32ProcessID', wt.DWORD),
                    ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wt.DWORD), ('cntThreads', wt.DWORD),
                    ('th32ParentProcessID', wt.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wt.DWORD),
                    ('szExeFile', ctypes.c_wchar * 260)]
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
    k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    found = []
    snapshot = k32.CreateToolhelp32Snapshot(2, 0)
    if not snapshot or snapshot == wt.HANDLE(-1).value:
        return found
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            path = None
            handle = k32.OpenProcess(0x1000, False, entry.th32ProcessID)
            if handle:
                try:
                    size = wt.DWORD(1024)
                    buffer = ctypes.create_unicode_buffer(1024)
                    if k32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                        path = buffer.value
                finally:
                    k32.CloseHandle(handle)
            found.append((entry.szExeFile.lower(), path))
            more = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return found


def manager_open():
    """True while a Manager window runs (it holds this mutex for as long as it is open)."""
    if os.name != 'nt':
        return False
    import ctypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    handle = k32.OpenMutexW(0x00100000, False, MUTEX)
    if not handle:
        return False
    k32.CloseHandle(ctypes.c_void_p(handle))
    return True


def _alive(pid):
    if os.name != 'nt':
        return False
    import ctypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and code.value == 259
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def cli_sessions(state=None):
    """How many control sessions started from pfdm.ps1 are still running (their markers, as pfdm.ps1 reads them)."""
    if state is None:
        import state_files
        state = state_files.folder()
    state = Path(state)
    markers = list((state / 'cli-control-sessions').glob('*.json')) + [state / 'cli-control-active.json']
    live = 0
    for marker in markers:
        try:
            mark = json.loads(marker.read_text(encoding='utf-8-sig'))
            pid, began = int(mark.get('pid') or 0), int(mark.get('start_ticks') or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        # Windows gives the number of a program that ended to another one: the start time says which it is.
        if pid and _alive(pid) and began in (0, _start_ticks(pid)):
            live += 1
    return live


def _start_ticks(pid):
    """When a running program started, as pfdm.ps1 writes it (.NET ticks, UTC); None when it cannot be read."""
    import ctypes
    from parent_process import creation_ticks
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        return creation_ticks(handle) + 504911232000000000       # from 1601, as Windows counts, to the year 1
    except OSError:
        return None
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def pcvr_connection():
    """Whether a PC VR connection opened with `pfdm.ps1 pcvr connect` or in the Manager window is running."""
    from pcvr_cli import active
    return active() is not None


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def same(a, b):
    """Two Windows paths name the same file (case and separators ignored)."""
    if not isinstance(a, str) or not isinstance(b, str) or not a.strip() or not b.strip():
        return False
    clean = lambda text: os.path.normcase(os.path.normpath(text.strip().strip('"').replace('/', '\\')))
    return clean(a) == clean(b)


def runtime_path_ok(text):
    """The recorded value from before is a drive-letter path to a .json file, as an OpenXR runtime always is. The record is a
    file of this account, so anything else is not written into HKLM."""
    return isinstance(text, str) and re.fullmatch(r'[A-Za-z]:\\[^<>"|?*\x00-\x1f]+\.json', text.strip()) is not None


def openxr_roots():
    """The places an OpenXR runtime file may be written into HKLM from without asking: %ProgramFiles%, %ProgramFiles(x86)% and the
    steamapps folder of every Steam library named in libraryfolders.vdf."""
    roots = [os.environ.get(name) for name in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432')]
    try:
        import steam_location
        for steam in steam_location.steam_roots():
            for library in steam_location.libraries(steam):
                roots.append(str(Path(library) / 'steamapps'))
    except Exception:
        pass
    return [root for root in dict.fromkeys(roots) if root]


def openxr_path_trusted(path, roots):
    """True when the runtime file is inside one of the roots (case and separators ignored, `..` resolved)."""
    if not isinstance(path, str) or not path.strip():
        return False
    clean = lambda text: os.path.normcase(os.path.normpath(str(text).strip().strip('"').replace('/', '\\'))).rstrip('\\')
    full = clean(path)
    return any(root and full.startswith(clean(root) + '\\') for root in roots)


def runtime_name(path):
    """SteamVR or Virtual Desktop when the file is theirs, else the file itself."""
    name = Path(str(path).replace('\\', '/')).name.lower()
    if name == 'steamxr_win64.json':
        return 'SteamVR'
    if name == 'virtualdesktop-openxr.json':
        return 'Virtual Desktop'
    return str(path)


def _ours(entry):
    return isinstance(entry, str) and entry.lower().replace('\\', '/').rstrip('/').split('/')[-1] == ADDON


def _path_record(openvrpaths):
    from steam_location import read_path_record
    try:
        return read_path_record(openvrpaths)
    except (OSError, ValueError):
        return None


def addon_entries(openvrpaths):
    """The add-on folders of ours that SteamVR's own record lists."""
    data = _path_record(openvrpaths) or {}
    drivers = data.get('external_drivers') or []
    return [entry for entry in drivers if _ours(entry)] if isinstance(drivers, list) else []


def drop_addon_entries(openvrpaths):
    """Take our add-on out of SteamVR's record, leaving every other entry as it is."""
    path = Path(openvrpaths)
    data = _path_record(path)
    if not data or not isinstance(data.get('external_drivers'), list):
        return
    kept = [entry for entry in data['external_drivers'] if not _ours(entry)]
    data['external_drivers'] = kept or None
    from stream_picture import write_atomic
    write_atomic(path, json.dumps(data, indent='\t') + '\n')


class Pc:
    """Every place outside the Manager's own code that the removal reads or changes. Tests give fakes for each."""

    def __init__(self, **given):
        local = Path(os.environ.get('LOCALAPPDATA', ''))
        self.root = ROOT
        self.startup = Path(os.environ.get('APPDATA', '')) / 'Microsoft/Windows/Start Menu/Programs/Startup'
        self.record = Path(os.environ['PFDM_PC_CHANGES']) if os.environ.get('PFDM_PC_CHANGES') else \
            local / RECORD_FOLDER / RECORD_FILE
        self.openvrpaths = local / 'openvr/openvrpaths.vrpath'
        self.pending = Path(self.record).parent / 'pcvr-controllers-pending.json'    # the note of the controller add-on and hand tracking
        self.legacy_pending = ROOT / 'HeadsetLauncher/state/pcvr-controllers-pending.json'   # where it used to be
        self.picture = None             # stream_picture.py's note; None means beside the record
        self.keep_open = None           # steamvr_keep_open.py's note; None means beside the record
        self.firewall = firewall_rule
        self.program_rules = program_rules
        self.pnputil = pnputil_list
        self.openxr = openxr_registry
        self.openxr_roots = openxr_roots
        self.processes = processes
        self.manager_open = manager_open
        self.cli_sessions = cli_sessions
        self.pcvr_connection = pcvr_connection
        self.controllers = _controllers
        self.elevated = elevated
        self.adb_stop = _adb_stop
        for name, value in given.items():
            if not hasattr(self, name):
                raise TypeError('Unknown part of the PC: ' + name)
            setattr(self, name, value)


def _controllers(pc):
    import emulated_controllers
    # find() only lets this run with SteamVR closed.
    return emulated_controllers.EmulatedControllers(pending=pc.pending, legacy_pending=pc.legacy_pending, registry=pc.openvrpaths,
                                                    steamvr_open=lambda: [])


def _picture_note(pc):
    if pc.picture is not None:
        return Path(pc.picture)
    from stream_picture import NOTE_FILE
    return Path(pc.record).parent / NOTE_FILE


def _picture_unreadable(pc):
    from stream_picture import SharperPicture
    return SharperPicture(settings='unused', note=_picture_note(pc), running=lambda: []).pending() == {'unreadable': True}


def _undo_picture(pc):
    """Put SteamVR's stream settings back from stream_picture.py's note (each key only while it still holds the value
    the Manager wrote), then delete the note. Called only with SteamVR closed."""
    from stream_picture import SharperPicture
    path = _picture_note(pc)
    note = read_json(path) or {}
    return SharperPicture(settings=note.get('settings'), note=path, running=lambda: []).recover()


def _keep_open_note(pc):
    if pc.keep_open is not None:
        return Path(pc.keep_open)
    from steamvr_keep_open import NOTE_FILE
    return Path(pc.record).parent / NOTE_FILE


def _keep_open(pc):
    """steamvr_keep_open.KeepOpen on the settings file its note names. Called only with SteamVR closed."""
    from steamvr_keep_open import KeepOpen
    path = _keep_open_note(pc)
    note = read_json(path) or {}
    return KeepOpen(settings=note.get('settings') or 'unused', note=path, running=lambda: [])


def _adb_stop(adb):
    subprocess.run([str(adb), 'kill-server'], capture_output=True, timeout=30, creationflags=NO_WINDOW)


def _under(path, folder):
    try:
        return path is not None and Path(path).resolve().is_relative_to(Path(folder).resolve())
    except (OSError, ValueError):
        return False


# ----- what is there -----

def _item(key, found, state, act=False, **more):
    return dict({'id': key, 'name': NAMES[key], 'found': found, 'state': state, 'act': act,
                 'line': NAMES[key] + ': ' + state}, **more)


def find(pc, remove_driver=False, from_manager=False, accept_openxr_path=False):
    """What is there and what Remove would do; reads only. {'blocked': text or None, 'steamvr_open': bool,
    'items': [{'id', 'name', 'found', 'state', 'act', 'line', ...}] in the order Remove works}."""
    try:
        running = list(pc.processes())
    except Exception:
        running = []
    steamvr_open = any(name in STEAMVR_PROCESSES for name, _ in running)
    blocked = None
    try:
        if pc.cli_sessions():
            blocked = STOP_SESSION
        elif pc.pcvr_connection():
            blocked = STOP_PCVR
        elif not from_manager and pc.manager_open():
            blocked = MANAGER_OPEN
    except Exception:
        pass
    items = []

    entries = addon_entries(pc.openvrpaths)
    note = _hands_note(pc)
    if entries or note is not None:
        if steamvr_open:
            items.append(_item('addon', True, 'found; ' + CLOSE_STEAMVR, entries=entries))
        else:
            items.append(_item('addon', True, 'found, will be removed', True, entries=entries))
    else:
        items.append(_item('addon', False, 'not found', entries=[]))
    changed = bool(note and note.get('setting_changed'))
    if changed and steamvr_open:
        items.append(_item('hand_tracking', True, 'turned off by the Manager; ' + CLOSE_STEAMVR))
    elif changed:
        items.append(_item('hand_tracking', True, 'turned off by the Manager, will be put back as it was', True))
    else:
        items.append(_item('hand_tracking', False, 'not changed by the Manager'))
    if not _picture_note(pc).exists():
        items.append(_item('picture', False, 'not changed by the Manager'))
    elif _picture_unreadable(pc):
        # Nothing is guessed: the person is told where the note is and what to do.
        items.append(_item('picture', True, 'changed by the Manager, but its note could not be read; check SteamVR\'s picture '
                           'settings, then delete ' + str(_picture_note(pc))))
    elif steamvr_open:
        items.append(_item('picture', True, 'changed by the Manager; ' + CLOSE_STEAMVR))
    else:
        items.append(_item('picture', True, 'changed by the Manager, will be put back as it was', True))
    keep_note = _keep_open_note(pc)
    from steamvr_keep_open import deferred_notes
    offline = deferred_notes(keep_note)
    if not keep_note.exists() and not offline:
        items.append(_item('keep_open', False, 'not changed by the Manager'))
    elif _keep_open(pc).pending() == {'unreadable': True}:
        items.append(_item('keep_open', True, 'changed by the Manager, but its note could not be read; check "On disconnect, exit '
                           'SteamVR after" in SteamVR\'s Steam Link settings, then delete ' + str(keep_note)))
    elif steamvr_open:
        items.append(_item('keep_open', True, 'changed by the Manager; ' + CLOSE_STEAMVR))
    elif offline:
        items.append(_item('keep_open', True, 'includes a previous drive; only unchanged older files can be restored', True))
    else:
        items.append(_item('keep_open', True, 'changed by the Manager, will be put back as it was', True))

    rule = pc.firewall()
    items.append(_item('firewall', rule, 'found, will be removed' if rule else 'not found' if rule is False
                       else 'could not be read; it is removed if it is there', rule is not False))

    rules = pc.program_rules(pc.root)
    if rules is None:
        items.append(_item('adb_firewall', None, 'could not be read; they are removed if they are there', True,
                           folder=str(pc.root)))
    elif rules:
        items.append(_item('adb_firewall', True, 'found (' + str(rules) + '), will be removed', True, folder=str(pc.root)))
    else:
        items.append(_item('adb_firewall', False, 'not found', folder=str(pc.root)))

    record = read_json(pc.record) if Path(pc.record).exists() else None
    change = record.get('openxr') if record and isinstance(record.get('openxr'), dict) else None
    if not change or not change.get('written'):
        items.append(_item('openxr', False, 'not changed by the Manager'))
    else:
        try:
            now = pc.openxr()
        except Exception:
            now = None
        if now is None:
            items.append(_item('openxr', None, 'could not be read; it goes back only if it is still the Manager\'s',
                               True, change=change))
        elif same(now.get('data'), change.get('written')) and change.get('value_existed') and change.get('previous') \
                and not runtime_path_ok(change.get('previous')):
            items.append(_item('openxr', False, 'set by the Manager, but the value recorded from before is not a runtime file path, '
                               'left as it is', change=change))
        elif same(now.get('data'), change.get('written')):
            back = change.get('previous') if change.get('value_existed') and change.get('previous') else None
            state = ('set by the Manager, will go back to ' + runtime_name(back) if back
                     else 'set by the Manager, will be cleared (none was set before)')
            if back and not accept_openxr_path and not openxr_path_trusted(back, pc.openxr_roots()):
                # Not in Program Files or a Steam library: the path is shown and Windows is not told to use it until the person
                # confirms.
                state = ('set by the Manager; the value from before is ' + str(back) + ', which is not in Program Files or a Steam library: '
                         'it goes back only if you confirm')
                items.append(_item('openxr', True, state, False, change=change, ask=back))
            else:
                items.append(_item('openxr', True, state, True, change=change))
        else:
            items.append(_item('openxr', False, 'changed after the Manager set it, left as it is', change=change))

    packages = driver_packages(pc.pnputil())
    if packages is None:
        items.append(_item('driver', None, 'could not be read; Windows looks for it when it asks' if remove_driver else
                           'could not be read; kept', remove_driver, packages=None))
    elif packages:
        where = ' (' + ', '.join(packages) + ')'
        items.append(_item('driver', True, 'found' + where + (', will be removed' if remove_driver else ', kept'),
                           remove_driver, packages=packages))
    else:
        items.append(_item('driver', False, 'not found', packages=[]))

    shortcut = Path(pc.startup) / SHORTCUT
    items.append(_item('shortcut', shortcut.exists(), 'found, will be removed' if shortcut.exists() else 'not found',
                       shortcut.exists()))

    adbs = [(name, path) for name, path in running if name == 'adb.exe']
    ours = sorted({path for _, path in adbs if _under(path, pc.root)})
    others = [path for _, path in adbs if not _under(path, pc.root)]
    if ours and others:
        items.append(_item('adb', True, 'running beside another program\'s own, left running', adb=ours[0]))
    elif ours:
        items.append(_item('adb', True, 'running, will be stopped', True, adb=ours[0]))
    else:
        items.append(_item('adb', False, 'not running'))

    there = Path(pc.record).exists()
    items.append(_item('record', there, 'found, deleted at the end' if there else 'not found', there))
    return {'blocked': blocked, 'steamvr_open': steamvr_open, 'items': items}


def _by_id(found):
    return {item['id']: item for item in found['items']}


# ----- the one elevated PowerShell -----

def elevated_script(items):
    """PowerShell to run elevated for the items that need it (firewall rules, OpenXR setting, USB driver), in that order.
    It names only the Manager's fixed identities, its own folder and the two OpenXR values of the record. Exit code: one
    bit per part that failed (FIREWALL_FAILED, ADB_RULES_FAILED, OPENXR_FAILED, DRIVER_FAILED) and DRIVER_RESTART when
    Windows needs a restart to
    finish removing the driver. None when nothing needs it."""
    acting = {item['id']: item for item in items if item['id'] in ELEVATED and item['act']}
    if not acting:
        return None
    parts = ['$failed = 0']
    if 'firewall' in acting:
        names = ','.join(_quote(name) for name in RULE_NAMES)
        parts.append('try { Get-NetFirewallRule -Name ' + names + ' -ErrorAction SilentlyContinue | '
                     'Remove-NetFirewallRule -ErrorAction Stop } catch { $failed = $failed -bor ' +
                     str(FIREWALL_FAILED) + ' }')
    if 'adb_firewall' in acting:
        parts.append('try { ' + _rules_under(acting['adb_firewall']['folder']) + ' | Remove-NetFirewallRule -ErrorAction Stop '
                     '} catch { $failed = $failed -bor ' + str(ADB_RULES_FAILED) + ' }')
    if 'openxr' in acting:
        change = acting['openxr']['change']
        if change.get('value_existed') and change.get('previous'):
            put_back = '$key.SetValue(' + _quote(OPENXR_VALUE) + ', ' + _quote(change['previous']) + ', "String")'
        else:
            put_back = '$key.DeleteValue(' + _quote(OPENXR_VALUE) + ', $false)'
        # A key the Manager created is removed again when nothing else is in it.
        drop_key = '' if change.get('key_existed', True) else \
            ' if ($empty) { $root.DeleteSubKey(' + _quote(OPENXR_KEY) + ', $false) }'
        parts.append('try { $root = [Microsoft.Win32.RegistryKey]::OpenBaseKey("LocalMachine", "Registry64"); '
                     '$key = $root.OpenSubKey(' + _quote(OPENXR_KEY) + ', $true); if ($key) { '
                     '$now = [string]$key.GetValue(' + _quote(OPENXR_VALUE) + '); '
                     'if ($now.Trim().Trim([char]34).Replace([char]47, [char]92) -ieq ' + _quote(change['written']) + ') { ' + put_back + ' }; '
                     '$empty = ($key.ValueCount -eq 0 -and $key.SubKeyCount -eq 0); $key.Close();' + drop_key + ' } '
                     '} catch { $failed = $failed -bor ' + str(OPENXR_FAILED) + ' }')
    if 'driver' in acting:
        parts.append('try { $pnputil = Join-Path $env:SystemRoot "System32\\pnputil.exe"; $lines = @(& $pnputil '
                     '/enum-drivers) + ""; $block = @(); $names = @(); foreach ($line in $lines) { '
                     'if ([string]::IsNullOrWhiteSpace($line)) { $values = @($block | Where-Object { $_ -match ":" } | '
                     'ForEach-Object { ($_ -split ":", 2)[1].Trim() }); $oem = @($values | Where-Object { $_ -match '
                     '"^oem[0-9]+\\.inf$" }); if ($oem.Count -and ($values -contains ' + _quote(DRIVER_INF) +
                     ') -and ($values -contains ' + _quote(DRIVER_PROVIDER) + ')) { $names += $oem[0] }; '
                     '$block = @() } else { $block += $line } }; foreach ($name in $names) { & $pnputil '
                     '/delete-driver $name /uninstall | Out-Null; if ($LASTEXITCODE -eq 3010) { $failed = $failed '
                     '-bor ' + str(DRIVER_RESTART) + ' } elseif ($LASTEXITCODE -ne 0) { $failed = $failed -bor ' +
                     str(DRIVER_FAILED) + ' } } } catch { $failed = $failed -bor ' + str(DRIVER_FAILED) + ' }')
    parts.append('exit $failed')
    return '; '.join(parts)


def elevated(script, run=powershell):
    """Run script in one elevated PowerShell (Windows asks once, as udp_rule.elevated does). Returns the script's exit
    code (0 when everything worked), UAC_DECLINED, or 'failed: ...' when it could not start."""
    outer = ("try { $p = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\\WindowsPowerShell\\v1.0\\powershell.exe') -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList "
             "'-NoProfile','-NonInteractive','-EncodedCommand','" + _encoded(script) + "'; exit $p.ExitCode } "
             # Windows PowerShell 5.1 can drop the native error and keep only the system's own, localized message
             # for ERROR_CANCELLED, as .tools/Prepare-PortableRuntime.ps1 knows.
             'catch { if ($_.Exception.NativeErrorCode -eq 1223 -or $_.Exception.Message -match "canceled" '
             '-or $_.Exception.Message.Contains([ComponentModel.Win32Exception]::new(1223).Message)) { exit 1223 }; '
             'Write-Output $_.Exception.Message; exit ' + str(NOT_STARTED) + ' }')
    code, output = run(outer, timeout=300)
    if code == 1223:
        return UAC_DECLINED
    if 0 <= code < 32:
        return code
    return 'failed: ' + ' '.join(str(output or '').split())[:200]


# ----- removing -----

DONE_WORDS = {'addon': 'removed', 'hand_tracking': 'put back as it was', 'picture': 'put back as it was',
              'keep_open': 'put back as it was',
              'firewall': 'removed', 'adb_firewall': 'removed', 'driver': 'removed', 'shortcut': 'removed', 'adb': 'stopped',
              'record': 'deleted'}


def _hands_note(pc):
    """The note of the controller add-on and hand tracking as a table: the one in %LOCALAPPDATA%\\PFDM Manager, else the one that used
    to be in the Manager's state folder; None when there is none."""
    for place in (pc.pending, pc.legacy_pending):
        if Path(place).exists():
            return read_json(place) or {}
    return None


def _undo_steamvr(pc, before):
    """SteamVR's add-on and hand tracking: the Manager's own recovery first (it reads the note), then any entry of ours
    still in SteamVR's record. Returns the problem, or None."""
    problem = None
    note = _hands_note(pc)
    controllers = None
    try:
        if note is not None:
            controllers = pc.controllers(pc)
            controllers.recover()
    except Exception as error:
        # SteamVR's vrpathreg may be missing: the entries are taken out of the record below, the setting put back here.
        problem = str(error)[:200]
        if note and note.get('setting_changed') and controllers is not None:
            try:
                import emulated_controllers
                emulated_controllers.set_hand_tracking(controllers.settings, note.get('hand_tracking_before'))
                problem = None
            except Exception as again:
                return str(again)[:200]
        for leftover in (pc.pending, pc.legacy_pending):
            try:
                Path(leftover).unlink()
            except OSError:
                pass
    try:
        if addon_entries(pc.openvrpaths):
            drop_addon_entries(pc.openvrpaths)
    except (OSError, ValueError) as error:
        problem = str(error)[:200]
    return problem


def _openxr_done(change):
    if change.get('value_existed') and change.get('previous'):
        return 'put back to ' + runtime_name(change['previous'])
    return 'cleared (none was set before)'


def report(before, after, answer, remove_driver=False):
    """Each item read again after Remove, in plain words: what was done, what was left and why."""
    lines, left = [], False
    first, now = _by_id(before), _by_id(after)
    for key in ORDER:
        was, item = first[key], now[key]
        if not was['act']:
            # The OpenXR line keeps what was found: once the record is deleted, the setting no longer reads as ours.
            state = was['state'] if key == 'openxr' else item['state']
            # Left on purpose (driver kept, OpenXR changed after) is said, not counted as left; SteamVR open is.
            if key in ('addon', 'hand_tracking', 'picture', 'keep_open') and item['found']:
                left = True
            if key == 'openxr' and was.get('ask') and item['found']:
                left = True
        elif item['found'] is False:
            state = _openxr_done(was['change']) if key == 'openxr' else DONE_WORDS[key]
        elif key in ('openxr', 'firewall', 'adb_firewall') and item['found'] is None:
            state = 'could not be read again'
            if key in ELEVATED and answer == UAC_DECLINED:
                state += ' (Windows did not get administrator permission)'
            left = True
        else:
            left = True
            if key in ELEVATED and answer == UAC_DECLINED:
                state = NO_ADMIN
            elif key == 'driver' and isinstance(answer, int) and answer & DRIVER_RESTART:
                state = 'Windows finishes removing it after a restart'
            elif key == 'record':
                state = 'kept, because the OpenXR setting is still the Manager\'s'
            else:
                state = 'still there'
        lines.append(_item(key, item['found'], state, False))
    return lines, left


def remove(pc, remove_driver=False, from_manager=False, accept_openxr_path=False):
    """Remove what find() lists, in its order, then read every item again. {'blocked', 'before', 'items' (read back),
    'elevated' ('not needed', the script's exit code, UAC_DECLINED or 'failed: ...'), 'summary', 'steps'}."""
    before = find(pc, remove_driver, from_manager, accept_openxr_path)
    if before['blocked']:
        return {'blocked': before['blocked'], 'before': before['items'], 'items': before['items'],
                'elevated': 'not needed', 'summary': before['blocked'], 'steps': []}
    first, steps, problems = _by_id(before), [], {}
    if first['addon']['act'] or first['hand_tracking']['act']:
        steps.append('steamvr')
        problem = _undo_steamvr(pc, before)
        if problem:
            problems['addon'] = problem
        try:
            Path(pc.pending).parent.rmdir()      # the folder of the notes goes when nothing else is in it
        except OSError:
            pass
    kept = []
    if first['picture']['act']:
        steps.append('picture')
        try:
            kept = ((_undo_picture(pc) or {}).get('changed_since') or [])
        except Exception as error:
            problems['picture'] = str(error)[:200]
    keep_kept = None
    if first['keep_open']['act']:
        steps.append('keep_open')
        try:
            keep_kept = _keep_open(pc).remove_all().get('changed_since')
        except Exception as error:
            problems['keep_open'] = str(error)[:200]
    script = elevated_script(before['items'])
    answer = 'not needed'
    if script:
        steps.append('elevated')
        answer = pc.elevated(script)
    if first['shortcut']['act']:
        steps.append('shortcut')
        try:
            (Path(pc.startup) / SHORTCUT).unlink()
        except OSError as error:
            problems['shortcut'] = str(error)[:200]
    if first['adb']['act']:
        steps.append('adb')
        try:
            pc.adb_stop(first['adb']['adb'])
        except Exception as error:
            problems['adb'] = str(error)[:200]
    # The record goes last, and only once the OpenXR setting is no longer the Manager's (put back, or changed since).
    middle = find(pc, remove_driver, True, accept_openxr_path)
    if first['record']['act'] and _by_id(middle)['openxr']['found'] is False:
        steps.append('record')
        try:
            Path(pc.record).unlink()
            try:
                Path(pc.record).parent.rmdir()
            except OSError:
                pass
        except OSError as error:
            problems['record'] = str(error)[:200]
    after = find(pc, remove_driver, True, accept_openxr_path)
    lines, left = report(before, after, answer, remove_driver)
    if kept:
        # Settings SteamVR (or the person) changed while it ran stay as they are; the person is told which.
        for line in lines:
            if line['id'] == 'picture':
                line['state'] += '; left as they are, because they changed since: ' + ', '.join(kept)
                line['line'] = NAMES['picture'] + ': ' + line['state']
    if keep_kept:
        # The person chose another wait in SteamVR since: theirs, left as it is.
        for line in lines:
            if line['id'] == 'keep_open':
                line['state'] += '; left as you set it in SteamVR since'
                line['line'] = NAMES['keep_open'] + ': ' + line['state']
    needs_admin = any(line.get('state') == NO_ADMIN for line in lines)
    summary = (LEFT_ADMIN if needs_admin else LEFT) if left else DONE_IN_MANAGER if from_manager else DONE
    if any(line['id'] in ('firewall', 'adb_firewall') and line['found'] is None for line in lines):
        summary = 'Some removals could not be verified. See the list.'
        if needs_admin or answer == UAC_DECLINED:
            summary += ' Removing them needs an administrator account.'
    return {'blocked': None, 'before': before['items'], 'items': lines, 'elevated': answer, 'summary': summary,
            'steps': steps, 'problems': problems}


def recover_steamvr(pc):
    """When the Manager opens, with SteamVR closed, what an earlier PC VR
    connection changed in SteamVR and did not put back goes back by itself: the controller add-on and Steam Link's hand tracking
    setting (only when the Manager's own note says it registered them) and the sharper picture settings. Each setting goes back only
    while it still holds the value the Manager wrote; one changed since is left and said. With SteamVR open, or when it cannot be
    told, nothing is done. Returns {'line': one sentence for the status line or '', 'done': [...], 'problems': [...]}."""
    try:
        open_now = [name for name, _ in pc.processes() if name in STEAMVR_PROCESSES]
    except Exception:
        return {'line': '', 'done': [], 'problems': [], 'steamvr_open': None}
    if open_now:
        return {'line': '', 'done': [], 'problems': [], 'steamvr_open': True}
    done, problems, kept = [], [], []
    note = _hands_note(pc)
    if note is not None:
        # A previous cleanup may already have removed the driver before it stopped.
        had_addon = bool(addon_entries(pc.openvrpaths))
        problem = _undo_steamvr(pc, None)
        if problem:
            problems.append('the controller add-on could not be taken out of SteamVR: ' + problem)
        else:
            if had_addon:
                done.append('the controller add-on')
            if note.get('setting_changed'):
                done.append("Steam Link's hand tracking setting")
        try:
            Path(pc.pending).parent.rmdir()
        except OSError:
            pass
    if _picture_note(pc).exists():
        if _picture_unreadable(pc):
            problems.append('the note of the sharper picture could not be read (' + str(_picture_note(pc)) + '), so SteamVR\'s picture settings '
                            'were not touched')
        else:
            try:
                kept = (_undo_picture(pc) or {}).get('changed_since') or []
                done.append('the sharper picture settings')
            except Exception as error:
                problems.append('the sharper picture settings could not be put back: ' + str(error)[:160])
    sentences = []
    if done:
        sentences.append('Put back in SteamVR what an earlier PC VR connection left changed: ' + ' and '.join(done) + '.')
    if kept:
        sentences.append('Left as they are, because they changed since: ' + ', '.join(kept) + '.')
    sentences.extend(item[0].upper() + item[1:] + '.' for item in problems)
    return {'line': ' '.join(sentences), 'done': done, 'problems': problems, 'steamvr_open': False}


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--list', action='store_true')
    group.add_argument('--remove', action='store_true')
    group.add_argument('--recover-steamvr', action='store_true')
    parser.add_argument('--remove-driver', action='store_true', help='Also remove the headset\'s USB driver (other Android tools '
                        'may use it, so it stays unless you ask).')
    parser.add_argument('--accept-openxr-path', action='store_true', help='The person confirmed that the OpenXR runtime file from before '
                        'is the one to put back, although it is not in Program Files or a Steam library.')
    parser.add_argument('--from-manager', action='store_true', help='Started by the Manager window, which checked its '
                        'own session first.')
    args = parser.parse_args(argv)
    try:
        pc = Pc()
        if args.list:
            found = find(pc, args.remove_driver, args.from_manager, args.accept_openxr_path)
            result = {'blocked': found['blocked'], 'items': found['items'], 'summary': found['blocked'] or '',
                      'not_touched': NOT_TOUCHED}
        elif args.recover_steamvr:
            result = recover_steamvr(pc)
        else:
            result = dict(remove(pc, args.remove_driver, args.from_manager, args.accept_openxr_path), not_touched=NOT_TOUCHED)
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:300]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
