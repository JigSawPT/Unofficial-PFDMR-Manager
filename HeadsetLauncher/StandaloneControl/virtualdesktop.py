"""Connect the headset to the PC through Virtual Desktop, with one automatic retry.

Import is inert. `VirtualDesktopConnection.start()` holds the headset owner in
6DoF, opens the Virtual Desktop app and confirms that the headset presents it.
The app connects by itself to the paired PC; no key is sent. If the Virtual
Desktop Streamer is not running on the PC it is started and the report records
it; `close()` stops that Streamer again, because while it runs Windows keeps
every monitor on and extended (connecting woke the other
monitors and changed the main one; closing the Streamer brought back the single
screen). A Streamer that was already running is never stopped, and
`VirtualDesktop.Service.exe` is never touched. SteamVR is started by the user
from the Virtual Desktop menu; `close()` ends only the app it opened, the
SteamVR processes that appeared after it started and its own Streamer, and
restores the owner baseline.

With emulated controllers the connection starts SteamVR itself through Steam,
because the controllers need a running SteamVR and nobody is wearing the headset
to press the button in the Virtual Desktop menu. A SteamVR that was already
running is refused in that case: our driver would not be loaded in it.
`steamvr=True` asks for the same SteamVR start without controllers.

What counts as connected: the app
showing in the headset is not enough, because it can still be on its Computers
list. The Streamer must hold established TCP connections to the headset's address
on the documented ports (steamvr_headset.vd_links). When this connection starts
SteamVR, it does so only after that link is up, then requires SteamVR's own log
to show the headset; if SteamVR came up without it, only our own SteamVR is
restarted once, after the link is confirmed again. Without SteamVR to start, the
link is looked for but never required, and the status says whether it was seen.

Command line (used by the launcher):
    python virtualdesktop.py --execute --stop-file <file> --run-folder <folder> [--emulated-controllers]
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
import steamlink
from app_catalog import stop_app_and_clear_tasks
from session import NO_WINDOW
from steamlink import HOME, STEAMVR_RUNNING, VR_PROCESSES, SteamLinkConnection, presented_client, utc
from steamvr_headset import tcp_connections, vd_connected, vd_links

PACKAGE = 'VirtualDesktop.Android'
COMPONENT = PACKAGE + '/md59102214312e19799944a61bf7bc2f23e.VrActivity'
STREAMER = 'VirtualDesktop.Streamer.exe'


def find_streamer():
    """Installed Streamer executable, or None."""
    for variable in ('ProgramW6432', 'ProgramFiles'):
        base = os.environ.get(variable)
        path = Path(base) / 'Virtual Desktop Streamer' / STREAMER if base else None
        if path and path.is_file():
            return path
    return None


def launch_streamer(path):
    # No inherited pipes: the Streamer must not keep the launcher's log open.
    subprocess.Popen([str(path)], cwd=str(Path(path).parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)


def stop_streamer(item):
    """Stop the Streamer this connection started, checked by PID and creation time.
    Try Virtual Desktop's own graceful exit event first (works even when minimized to tray), then CloseMainWindow;
    force-close only if both graceful paths fail. Returns which close path ran."""
    pid, created = int(item['ProcessId']), int(item['Created'])
    command = (
        f"$p=Get-Process -Id {pid} -ErrorAction SilentlyContinue; if(-not $p){{Write-Output 'already_exited'; exit 0}}; "
        f"if($p.ProcessName -ne 'VirtualDesktop.Streamer' -or ($p.StartTime.ToUniversalTime().ToFileTimeUtc() - {created}) -notin (0..9)){{Write-Output 'already_exited'; exit 0}}; "
        "$exited=$false; $path=''; "
        "$all=@(Get-Process 'VirtualDesktop.Streamer' -ErrorAction SilentlyContinue); "
        "if($all.Count -eq 1){try{$ev=[System.Threading.EventWaitHandle]::OpenExisting('Global\\VirtualDesktop.Exit');[void]$ev.Set();$ev.Dispose();$exited=$p.WaitForExit(8000);if($exited){$path='exit_event'}}catch{}}; "
        "if(-not $exited){$null=$p.CloseMainWindow(); $exited=$p.WaitForExit(3000); if($exited){$path='close_main_window'}}; "
        "if(-not $exited){ Stop-Process -Id $p.Id -Force; if(-not $p.WaitForExit(10000)){exit 3}; $path='kill' }; "
        "Write-Output $path")
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([ps, '-NoProfile', '-Command', command], capture_output=True, text=True, errors='replace',
                            creationflags=NO_WINDOW, timeout=30)
    if result.returncode:
        raise RuntimeError('The Virtual Desktop Streamer started by this connection did not close.')
    out = (getattr(result, 'stdout', None) or '').strip().splitlines()
    return out[-1].strip() if out else 'unknown'


def resumed_on_primary(activities):
    """Package of the activity Android reports as resumed on display 0, or None."""
    block = re.search(r'(?ms)^Display #0 \(activities[^\n]*\n(.*?)(?=^Display #|^ActivityTaskSupervisor state:|\Z)', activities)
    found = re.search(r'topResumedActivity=ActivityRecord\{\S+ \S+ ([A-Za-z0-9_.]+)/', block[1]) if block else None
    return found[1] if found else None


def asked_for_update_since(log, since, slack=2.0):
    """True when a showAppNeedUpgradeDialog line (logcat -v epoch) was written after `since`: an older one, from
    an earlier launch, is not this launch's answer. Without a time, nothing counts."""
    if since is None:
        return False
    for line in (log or '').splitlines():
        # Another app's request is not Virtual Desktop's.
        if 'showAppNeedUpgradeDialog' not in line or PACKAGE not in line:
            continue
        try:
            if float(line.split()[0]) >= since - slack:
                return True
        except (IndexError, ValueError):
            continue
    return False


class VirtualDesktopConnection(SteamLinkConnection):
    package = PACKAGE
    component = COMPONENT
    name = 'Virtual Desktop'
    failed_help = ''
    report_file = 'virtualdesktop.json'
    repeats = ('retry',)   # the two-repeat rule was measured for Steam Link only
    reservation_note = 'Virtual Desktop connection: owner in 6DoF, own Virtual Desktop app and own SteamVR only; a Streamer started here is closed again at the end.'
    # Without SteamVR to start: the detail says whether the link to this PC was seen (see _connect_once).
    connected_detail = ('Virtual Desktop is open in the headset but not connected to this PC yet. '
                        'Choose this PC in Virtual Desktop, then start SteamVR from its menu.')
    connected_to_pc = 'Virtual Desktop is connected to this PC. Start SteamVR from the Virtual Desktop menu.'
    # Shown only after SteamVR's own log confirmed the headset.
    connected_with_controllers = 'Virtual Desktop is connected. SteamVR is running with the headset.'
    not_linked = ('Virtual Desktop on the headset did not connect to this PC. Open it in the headset, connect to this PC '
                  'there once, then press the "Connect" button again.')
    not_installed = ('Virtual Desktop is not installed on the headset. Install it there and connect it to this PC once, '
                     'then press the "Connect" button again. Nothing was changed.')
    link_wait_seconds = 30   # the link opened about 7 s after the app
    # The app on the headset can ask for an update when opened (showAppNeedUpgradeDialog in the
    # log) and never come in front; trying again blindly would look stuck. Say it, and stop there.
    needs_update = ('Update Virtual Desktop on the headset: it asked for an update when it opened. Update it from the '
                    'Store on the headset, then connect again.')

    def __init__(self, *, find=find_streamer, launch=launch_streamer, open_url=None, connections=tcp_connections,
                 steamvr=False, stop_streamer=stop_streamer, **options):
        super().__init__(**options)
        self.find, self.launch, self.stop_streamer = find, launch, stop_streamer
        self.open_url = open_url or os.startfile
        self.connections = connections      # rows of established TCP connections on this PC
        self.starts_steamvr = bool(steamvr)
        self.streamer_path = None
        self.streamer_started = False
        self.streamers_started = set()      # (ProcessId, Created) of every Streamer this connection started

    def _own_streamer(self):
        """The Streamer processes this connection started and that still run. One the person starts later, even in place
        of ours, is not ours: the origin has to be shown, not guessed."""
        return [item for item in self.processes((STREAMER,))
                if (item['ProcessId'], item['Created']) in self.streamers_started]

    def _check_pc(self):
        self.report['streamer_before'] = self._listed((STREAMER,))
        if not self.report['streamer_before']:
            self.streamer_path = self.find()
            if self.streamer_path is None:
                raise RuntimeError('Virtual Desktop Streamer is not running and was not found under Program Files. '
                                   'Install or open the Streamer first.')
        # A SteamVR that already runs is recorded so that close() never stops it.
        self.report['pc_vr_before'] = self._listed(VR_PROCESSES)
        if self.controllers and self.report['pc_vr_before']:
            raise RuntimeError('SteamVR is already running on this PC. Close it first: the emulated controllers '
                               'are only loaded by a SteamVR that starts after Connect.')
        if self.starts_steamvr and self.report['pc_vr_before']:
            raise RuntimeError(STEAMVR_RUNNING)
        if (self.controllers or self.starts_steamvr) and not self._listed(('steam.exe',)):
            raise RuntimeError('Steam is not running on this PC. Open Steam and sign in first.')

    def _own_server(self):
        server = [item for item in self._own_vr() if item['Name'] == 'vrserver.exe']
        return server[0] if server else None

    def _start_steamvr(self):
        """Start SteamVR through Steam (app 250820) and wait for its server."""
        self.report['steamvr_started_here'] = True
        self._check_start()
        self.open_url('steam://run/250820')
        for _ in range(45):
            self._startup_sleep(2)
            if self._own_server():
                # The server exists before it has loaded its drivers.
                self._startup_sleep(8)
                return self._own_server()
        return None

    def _stop_own_steamvr(self):
        """Close only the SteamVR processes this connection started, vrmonitor first, as Disconnect does."""
        for item in sorted(self._own_vr(), key=lambda entry: entry['Name'] != 'vrmonitor.exe'):
            self.stop_process(item)
        for _ in range(10):
            if not self._own_vr():
                return
            self._startup_sleep(1)
        raise RuntimeError('SteamVR did not close. Disconnect closes it.')

    def _vr_server_for_controllers(self):
        """Start SteamVR and require the headset in it. If SteamVR came up without the headset,
        restart only our own SteamVR once, after the link to this PC is confirmed again: a SteamVR
        started before Virtual Desktop was connected has no headset until it is restarted with
        Virtual Desktop connected."""
        record = self.report.setdefault('steamvr', {})
        for label in ('start', 'restart'):
            step = record[label] = {}
            if label == 'start':
                self.status('connecting', 'Starting SteamVR on this PC')
            else:
                self.status('connecting', 'Restarting SteamVR on this PC')
                self._check_start()
                self._stop_own_steamvr()
                if not self._wait_for_link(step):
                    raise RuntimeError(self.not_linked)
            server = self._start_steamvr()
            if server is None:
                if label == 'start':
                    return None
                raise RuntimeError('SteamVR was closed but did not start again.')
            if self.wait_for_headset(step):
                return self._own_server() or server
        raise RuntimeError(self.no_headset)

    def _headset_ip(self):
        """The headset's IPv4 address: from the Wi-Fi ADB endpoint, else read from the headset."""
        endpoint = str(getattr(self.s, 'endpoint', None) or '')
        match = re.fullmatch(r'(\d{1,3}(?:\.\d{1,3}){3}):\d+', endpoint)
        if match:
            return match[1]
        found = re.search(r'\binet (\d{1,3}(?:\.\d{1,3}){3})/', self.s.shell('ip', '-4', '-o', 'addr', 'show', 'wlan0', check=False) or '')
        return found[1] if found else None

    def _wait_for_link(self, record):
        """Wait up to link_wait_seconds for the Streamer's TCP connections to the headset."""
        ip = self._headset_ip()
        ports = []
        if ip:
            for _ in range(max(1, self.link_wait_seconds // 2)):
                pids = [item['ProcessId'] for item in self.processes((STREAMER,))]
                ports = vd_links(self.connections(), pids, ip)
                if vd_connected(ports):
                    break
                self._startup_sleep(2)
        record.update(headset_ip=ip, pc_link_ports=ports)
        return bool(ip) and vd_connected(ports)

    def _connect_once(self, label):
        s = self.s
        attempt = {'label': label, 'utc': utc()}
        self.report['attempts'].append(attempt)
        if not self.processes((STREAMER,)):
            if self.streamer_path is None:
                attempt['result'] = 'The Virtual Desktop Streamer that was running on this PC has closed.'
                return False
            self.status('connecting', 'Starting Virtual Desktop Streamer on this PC')
            self.streamer_started = True
            # Recorded because close() stops this Streamer again.
            self.report['streamer_started_here'] = str(self.streamer_path)
            known = {(item['ProcessId'], item['Created']) for item in self.processes((STREAMER,))}
            self.launch(self.streamer_path)
            for _ in range(20):
                self._startup_sleep(1)
                new = [(item['ProcessId'], item['Created']) for item in self.processes((STREAMER,))
                       if (item['ProcessId'], item['Created']) not in known]
                if new:
                    self.streamers_started.update(new)    # what this launch made: the only Streamer Disconnect may close
                    break
            else:
                attempt['result'] = 'Virtual Desktop Streamer did not start on this PC.'
                return False
            # The process exists before it accepts the headset.
            self._startup_sleep(5)
            self.status('connecting', 'Opening Virtual Desktop')
        attempt['streamer_started_here'] = self.streamer_started
        self._check_start()
        try:
            since = float((s.shell('date', '+%s.%N', check=False, timeout=4) or '').strip())
        except (ValueError, TypeError):
            since = None
        attempt['launched_pc'] = time.time()
        attempt['launch'] = s.shell('am', 'start', '-n', self.component)
        self.opened = True
        for tick in range(20):
            self._startup_sleep(2)
            if tick % 5 == 4 and self._asked_for_update(since, attempt):
                break
            # Android's own activity list, not the VR runtime's dump: that dump can bring the runtime
            # down when it is asked while an app starts or closes.
            presented = resumed_on_primary(s.shell('dumpsys', 'activity', 'activities'))
            attempt['presented'] = presented
            if presented == PACKAGE:
                # The app can be showing its Computers list, not connected to this PC.
                linked = self._wait_for_link(attempt)
                if not linked and (self.controllers or self.starts_steamvr):
                    # The app in front can be asking for an update: say that, and do not try again.
                    if self._asked_for_update(since, attempt):
                        attempt['result'] = self.needs_update
                        attempt['no_retry'] = True
                        return False
                    attempt['result'] = self.not_linked
                    return False
                if not (self.controllers or self.starts_steamvr):
                    self.connected_detail = self.connected_to_pc if linked else type(self).connected_detail
                attempt['result'] = 'connected'
                return True
        if attempt.get('needs_update') or self._asked_for_update(since, attempt):
            attempt['result'] = self.needs_update
            attempt['no_retry'] = True   # another attempt cannot help (and restarted the Home for nothing)
            return False
        attempt['result'] = ('Virtual Desktop did not open on the headset. Open it from Home and check for '
                             'an update or error before reconnecting.')
        return False

    def _asked_for_update(self, since, attempt):
        """True when the headset's log, since this launch, shows the app asking for an update."""
        if attempt.get('needs_update'):
            return True
        try:
            log = self.s.shell('logcat', '-d', '-v', 'epoch', *(['-T', '%.3f' % since] if since else ['-t', '2000']),
                               check=False, timeout=10) or ''
        except Exception:
            return False
        if asked_for_update_since(log, since if since else attempt.get('launched_pc')):
            attempt['needs_update'] = True
        return bool(attempt.get('needs_update'))

    def reconnect_after_restart(self):
        """After Restart SteamVR the Virtual Desktop app stays linked to this PC, and a SteamVR started
        with it linked finds the headset by itself. Only wait for it."""
        record = {}
        self.report.setdefault('restart_headset', []).append(record)
        return self.wait_for_headset(record)

    def _stop_own_pc_apps(self):
        """After SteamVR: end the Streamer this connection started, so the monitors go back."""
        if not self.streamer_started:
            return
        # One of the optional fixes (workarounds.py vd_close_streamer): switched off, the Streamer stays open.
        if not self._fix('vd_close_streamer'):
            self.report['streamer_left_open'] = 'switched off'
            return
        for item in self._own_streamer():
            path = self.stop_streamer(item)
            if path:
                self.report['streamer_close_path'] = path
        left = self._own_streamer()
        self.report['streamer_left'] = left
        if left:
            raise RuntimeError('The Virtual Desktop Streamer started by this connection is still running.')

    def _reset_for_retry(self):
        """Close only our Virtual Desktop app and bring Home back."""
        s = self.s
        stop_app_and_clear_tasks(s, PACKAGE, own_clean_up=True)
        self._restart_home()
        self._startup_sleep(5)


def main():
    return steamlink.main(VirtualDesktopConnection, 'virtualdesktop')


if __name__ == '__main__':
    sys.exit(main())
