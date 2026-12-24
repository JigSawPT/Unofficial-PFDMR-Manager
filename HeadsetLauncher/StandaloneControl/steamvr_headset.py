"""Does this connection's SteamVR have the headset? Answered from SteamVR's own log only.

Import is inert. Nothing here starts, stops or changes anything: it reads
`vrserver.txt` and, for Virtual Desktop, the PC's own TCP table.

Why: a connection was reported as connected while SteamVR had no
headset ("No connected devices found", then "Refusing connect from <pid>: hlvr"), and a
game started into it died. The signs used here are:
- attached: "Active HMD set to vrlink.VRLINK_PFD_MR_HMD" (Steam Link), or
  "VirtualDesktop: Shimming new TrackedDeviceClass_HMD" then "Active HMD set to oculus.<id>"
  (Virtual Desktop);
- failed: "No connected devices found" with no later "Active HMD set to".

A line from an earlier SteamVR never counts. SteamVR starts a new `vrserver.txt` each
time vrserver starts, and its first lines say "vrserver <version> startup with PID=<n>".
Only lines after the last such line count, and only when <n> is the PID of this
connection's own vrserver and the line was written within moments of that process's
creation time. A replaced file is simply read again on the next check.

The Virtual Desktop link to the PC is the Streamer's established TCP connections to the
headset's address on local ports 38810/38820/38830/38840 (port
38810 also talks to a Virtual Desktop server on the internet, so the remote address must
be the headset's).
"""
import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

import steam_location
from session import NO_WINDOW

LOG_NAME = 'vrserver.txt'
STARTUP = re.compile(r'^(?P<when>\w{3} \w{3} +\d{1,2} \d{4} \d\d:\d\d:\d\d\.\d+) \[\w+\] - '
                     r'vrserver \S+ startup with PID=(?P<pid>\d+)\b')
ATTACHED = 'Active HMD set to '
NOT_FOUND = 'No connected devices found'
# The startup line is written as the process starts; a line far from the creation time
# belongs to another vrserver that happened to have the same PID.
EARLIEST, LATEST = dt.timedelta(seconds=-10), dt.timedelta(seconds=180)

VD_CONTROL_PORT = 38810
VD_PORTS = (38810, 38820, 38830, 38840)


def _when(line):
    try:
        return dt.datetime.strptime(' '.join(line.split()[:5]), '%a %b %d %Y %H:%M:%S.%f')
    except ValueError:
        return None


def verdict(text, pid, started=None):
    """Pure. `text` is the whole vrserver.txt, `pid` our vrserver's PID, `started` its creation
    time as a naive local datetime (the log's own clock), or None to skip that check.

    Returns {'state': 'attached' | 'failed' | 'waiting', 'line': the deciding line or None,
    'reason': why}. 'failed' is the failure signature so far; SteamVR can still recover
    (Steam Link logs it before the headset arrives), so callers keep waiting up to their bound.
    """
    # A line still being written has no newline yet; it is read on the next check.
    lines = text.replace('\r\n', '\n').split('\n')[:-1]
    start = None
    for index, line in enumerate(lines):
        match = STARTUP.match(line)
        if match:
            start = (index, match)
    if start is None:
        return {'state': 'waiting', 'line': None, 'reason': 'The SteamVR log has no start line yet.'}
    index, match = start
    if int(match['pid']) != int(pid):
        return {'state': 'waiting', 'line': lines[index],
                'reason': 'The SteamVR log belongs to another vrserver (PID ' + match['pid'] + ').'}
    when = _when(lines[index])
    if started is not None and when is not None and not EARLIEST <= when - started <= LATEST:
        return {'state': 'waiting', 'line': lines[index],
                'reason': 'The SteamVR log start does not match the creation time of this vrserver.'}
    attached = failed = None
    for line in lines[index + 1:]:
        if ATTACHED in line:
            attached, failed = line, None
        elif NOT_FOUND in line:
            failed = line
    if failed:
        return {'state': 'failed', 'line': failed, 'reason': 'SteamVR found no headset.'}
    if attached:
        return {'state': 'attached', 'line': attached, 'reason': 'SteamVR has the headset.'}
    return {'state': 'waiting', 'line': None, 'reason': 'SteamVR has not reported a headset yet.'}


def log_folder(paths_file=None):
    """SteamVR's log folder from its own path record (the same file apk_install.py reads), or None."""
    paths_file = Path(paths_file) if paths_file else Path(os.environ.get('LOCALAPPDATA', '')) / 'openvr/openvrpaths.vrpath'
    try:
        record = json.loads(paths_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    candidates = [Path(entry) for entry in record.get('log') or [] if isinstance(entry, str) and entry.strip()]
    candidates += [Path(entry).parent / 'logs' for entry in record.get('config') or [] if isinstance(entry, str) and entry.strip()]
    for folder in candidates:
        if folder.is_absolute() and folder.is_dir():
            return folder
    return None


def read_text(path):
    """The whole log, or '' while it does not exist. SteamVR keeps it open for writing; reading is shared."""
    try:
        return Path(path).read_bytes().decode('utf-8', errors='replace')
    except FileNotFoundError:
        return ''


def filetime_to_local(created):
    """A Windows FILETIME in UTC (as pc_processes reports it) as a naive local datetime, the log's clock."""
    return dt.datetime.fromtimestamp(int(created) / 10_000_000 - 11_644_473_600)


class SteamVrHeadset:
    """Thin reader around `verdict`. Every part is injectable for tests."""

    def __init__(self, *, folder=None, locate=log_folder, read=read_text, local_time=filetime_to_local,
                 system_logs=None):
        self.folder, self.locate, self.read, self.local_time = folder, locate, read, local_time
        self.system_logs = system_logs

    def check(self, server):
        """`server` is one row of steamlink.pc_processes for our own vrserver.exe."""
        folder = self.folder or self.locate()
        if folder is None:
            return {'state': 'waiting', 'line': None, 'reason': 'The SteamVR log folder was not found.'}
        started = self.local_time(server['Created']) if server.get('Created') is not None else None
        answer = self._verdict_at(folder, server, started)
        # A private OpenVR folder's vrserver.txt can stay at 0 bytes
        # while Steam's own log, for the same vrserver PID, already said
        # "Active HMD set to vrlink.VRLINK_PFD_MR_HMD". The sentence the user reads
        # stays the verdict; the path and the size stay on the record.
        if answer['reason'].startswith('The SteamVR log has no start line yet.'):
            fallback = self.system_logs
            if fallback is None:
                fallback = steam_location.steam_root() / 'logs'
            if Path(folder) != Path(fallback) and (Path(fallback) / LOG_NAME).is_file():
                other = self._verdict_at(fallback, server, started)
                other['fallback_from'] = str(folder)
                if not other['reason'].startswith('The SteamVR log has no start line yet.'):
                    return other
        return answer

    def _verdict_at(self, folder, server, started):
        path = Path(folder) / LOG_NAME
        text = self.read(path)
        answer = verdict(text, server['ProcessId'], started)
        answer['pid'] = server['ProcessId']
        answer['log'] = str(path)
        answer['log_bytes'] = len(text)
        return answer


def vd_links(rows, streamer_pids, headset_ip):
    """Pure. The documented local ports on which a Streamer process has an established
    connection to the headset's address. `rows` are Get-NetTCPConnection rows."""
    pids = {int(pid) for pid in streamer_pids}
    ports = set()
    for row in rows:
        try:
            port, owner = int(row.get('LocalPort')), int(row.get('OwningProcess'))
        except (TypeError, ValueError):
            continue
        if owner in pids and port in VD_PORTS and str(row.get('RemoteAddress')) == headset_ip:
            ports.add(port)
    return sorted(ports)


def vd_connected(ports):
    """The control channel plus at least one stream channel. Runs that showed the PC
    desktop had all four; the client on its Computers list has none."""
    return VD_CONTROL_PORT in ports and len(ports) >= 2


def tcp_connections():
    """Established TCP connections of this PC; Get-NetTCPConnection needs no elevation and its
    state names are not translated."""
    command = ("Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue | "
               "Select-Object LocalPort,RemoteAddress,OwningProcess | ConvertTo-Json -Compress")
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([ps, '-NoProfile', '-Command', command],
                            capture_output=True, text=True, errors='replace', creationflags=NO_WINDOW, timeout=30)
    data = json.loads(result.stdout) if result.stdout.strip() else []
    return data if isinstance(data, list) else [data]
