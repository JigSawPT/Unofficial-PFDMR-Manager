"""Restart this connection's SteamVR after the virtual controllers are switched off, only when the user asks.

Import is inert. Nothing here runs on its own: the controller window (pcvr_pad.py) calls `SteamVrRestart.run`
only when the user presses Restart SteamVR.

Why it is needed: with the physical controllers on, our virtual controllers take the left
and right roles in SteamVR. When they stop, SteamVR did not give the roles back to the physical controllers
(still the case after more than 20 s); restarting SteamVR
gave them back. Restarting SteamVR ends the game that runs in it.

What `run` touches, in this order, and nothing else:
1. the game process the mirror pinned for this connection (Show game on monitor), if there is one: asked to
   close, and ended only if the same PID still has the same start time and path. A game is never found by name.
2. the SteamVR processes this connection started (`SteamLinkConnection._own_vr`, the same PID and start-time
   check as Disconnect). Steam itself, the Virtual Desktop Streamer and a SteamVR that was running before
   Connect are never touched.
3. our controller driver registration and the Steam Link hand-tracking setting, put back as Disconnect does.
4. SteamVR started again through Steam (app 250820), as the Virtual Desktop connection already does.
5. the headset brought back into the new SteamVR by the connection (`reconnect_after_restart`): Steam Link
   leaves its VR view when SteamVR closes and must connect again (without it, the new SteamVR kept showing only
   "Disconnected VRLink Headset").
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

from session import NO_WINDOW, utc

STEAMVR_URL = 'steam://run/250820'
_SAFE_PATH = re.compile(r'[^\r\n\'"`$]+')


def game_pin(folder):
    """The game process the mirror pinned for this connection, or None while nothing is shown on a monitor."""
    from pcvr_presentation import binding
    if binding(folder) is None:
        return None
    marker = json.loads((Path(folder) / 'pcvr-presentation.json').read_bytes())
    output = marker.get('native_output')
    if not isinstance(output, str) or not output:
        return None
    pins = Path(output).parent / 'pins.txt'
    if not pins.is_file() or pins.is_symlink() or pins.stat().st_size > 65536:
        return None
    values = dict(line.split('=', 1) for line in pins.read_text(encoding='utf-8').splitlines() if '=' in line)
    pid, created, image = values.get('game.pid', ''), values.get('game.creation_filetime', ''), values.get('game.image', '')
    if not pid.isdecimal() or not created.isdecimal() or not image or not _SAFE_PATH.fullmatch(image):
        return None
    return {'pid': int(pid), 'created': int(created), 'image': image}


def close_pinned_game(pin, run=subprocess.run):
    """Ask the pinned game to close; end it only if the same PID still has the same start time and path."""
    pid, created, image = int(pin['pid']), int(pin['created']), str(pin['image'])
    if not _SAFE_PATH.fullmatch(image):
        raise ValueError('Unexpected game path; no process was closed.')
    same = ("$p -and $p.StartTime.ToUniversalTime().ToFileTimeUtc() -eq " + str(created) +
            " -and [string]::Equals($p.Path,'" + image + "',[StringComparison]::OrdinalIgnoreCase)")
    command = ("$p=Get-Process -Id " + str(pid) + " -ErrorAction SilentlyContinue;"
               "if(!$p){@{state='already closed';closed=$true}|ConvertTo-Json -Compress;exit};"
               "if(!(" + same + ")){@{state='a different process now; left untouched';closed=$false}|ConvertTo-Json -Compress;exit};"
               "[void]$p.CloseMainWindow();$exited=$p.WaitForExit(10000);"
               "if(!$exited){$p=Get-Process -Id " + str(pid) + " -ErrorAction SilentlyContinue;"
               "if(" + same + "){$p.Kill();$exited=$p.WaitForExit(5000)}else{$exited=$true}};"
               "@{state='closed by request';closed=[bool]$exited}|ConvertTo-Json -Compress")
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = run([ps, '-NoProfile', '-Command', command], capture_output=True, text=True, errors='replace', timeout=40,
                 creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Could not confirm that the game closed: ' + (result.stderr or '').strip())
    return json.loads(result.stdout)


class Aborted(RuntimeError):
    """Disconnect was pressed while the restart ran."""


class SteamVrRestart:
    # The worker checks Disconnect and this budget between steps; one step that began just before can still run
    # to its own timeout (restore(): two driver listings and a removal, about 80 s; a game close, 40 s).
    # SteamLinkConnection.close() waits CLOSE_WAIT_SECONDS for it, which covers both.
    BUDGET_SECONDS = 150
    SLOWEST_STEP_SECONDS = 120
    CLOSE_WAIT_SECONDS = BUDGET_SECONDS + SLOWEST_STEP_SECONDS + 10

    def __init__(self, connection, *, open_url=None, close_game=close_pinned_game, sleep=time.sleep, wait_seconds=90,
                 clock=time.monotonic):
        import os
        self.connection = connection
        self.open_url = open_url or getattr(connection, 'open_url', None) or os.startfile
        self.close_game, self.sleep, self.wait_seconds, self.clock = close_game, sleep, wait_seconds, clock
        self.deadline = None

    def _server(self):
        return [item for item in self.connection._own_vr() if item['Name'] == 'vrserver.exe']

    def _go_on(self):
        """Between steps: stop when Disconnect was pressed or the time budget is spent."""
        if self.connection.closed:
            raise Aborted('Disconnect was pressed, so SteamVR was not started again.')
        return self.clock() < self.deadline

    def run(self, game=None):
        """Close the pinned game, restart this connection's SteamVR and return the message to show. Raises on a refusal."""
        c = self.connection
        if c.closed or not c.busy.acquire(blocking=False):
            raise RuntimeError('The connection is closing; SteamVR was left as it is.')
        # Closing SteamVR here is on purpose: the Steam Link keepers are held meanwhile.
        pause, resume = getattr(c, 'pause_keepers', None), getattr(c, 'resume_keepers', None)
        try:
            if pause is not None:
                pause()
            return self._run(game)
        finally:
            try:
                if resume is not None:
                    resume()
            finally:
                c.busy.release()

    def _run(self, game):
        c = self.connection
        report = c.report.setdefault('steamvr_restarts', [])
        record = {'utc': utc(), 'game': None, 'stage': 'checks'}
        report.append(record)
        if c.controllers is not None and getattr(c.controllers, 'running', False):
            raise RuntimeError('Stop the virtual controllers first.')
        before = {(item['ProcessId'], item['Created']) for item in c.report.get('pc_vr_before', [])}
        if before and any((item['ProcessId'], item['Created']) in before for item in c.processes(('vrserver.exe',))):
            raise RuntimeError('SteamVR was already running before Connect, so it was left untouched.')
        c.status('connecting', 'Restarting SteamVR on this PC')
        self.deadline = self.clock() + self.BUDGET_SECONDS
        try:
            message = self._steps(game, record)
        except Exception as error:
            # Every way out leaves a status that says what happened; "connected" only while our SteamVR runs.
            message = self._failure(record, error)
            record['error'] = message
            try:
                running = bool(self._server())
            except Exception:
                running = False
            c.status('connected' if running else 'failed', message)
            try:
                c._save()
            except Exception:
                pass
            raise RuntimeError(message) from error
        c._save()
        c.status('connected', message)
        return message

    def _steps(self, game, record):
        c = self.connection
        if game:
            record['stage'] = 'game'
            record['game'] = self.close_game(game)
            if not record['game'].get('closed'):
                raise RuntimeError('The game did not close, so SteamVR was not restarted.')
        record['stage'] = 'stop'
        for item in sorted(c._own_vr(), key=lambda entry: entry['Name'] != 'vrmonitor.exe'):
            if not self._go_on():
                break
            c.stop_process(item)
        for _ in range(10):
            if not c._own_vr() or not self._go_on():
                break
            self.sleep(1)
        record['left'] = c._own_vr()
        if record['left']:
            raise RuntimeError('SteamVR did not close. Disconnect closes it.')
        if c.controllers is not None:
            # SteamVR is closed now: our driver and the Steam Link hand setting go back as on Disconnect,
            # so the new SteamVR starts with the physical controllers only.
            self._go_on()
            record['stage'] = 'restore'
            record['restore_errors'] = c.controllers.restore()
        record['stage'] = 'start'
        # Last check before anything is started: after Disconnect nothing may start SteamVR again.
        self._go_on()
        self.open_url(STEAMVR_URL)
        record['started'] = False
        for _ in range(max(1, self.wait_seconds // 2)):
            self.sleep(2)
            if self._server():
                record['started'] = True
                break
            if not self._go_on():
                break
        if not record['started']:
            raise RuntimeError('SteamVR was closed but did not start again. Start it from Steam, or press the "Disconnect" button.')
        reconnect = getattr(c, 'reconnect_after_restart', None)
        if reconnect is not None:
            record['stage'] = 'headset'
            self._go_on()
            c.status('connecting', 'Bringing the headset back into SteamVR')
            record['headset'] = bool(reconnect())
            if not record['headset']:
                raise RuntimeError('SteamVR restarted, but the headset did not come back to it. Press the "Disconnect" button, then the "Connect" button.')
        message = 'SteamVR restarted. Start the game again from Steam.'
        if record.get('restore_errors'):
            message += ' ' + '; '.join(record['restore_errors'])
        return message

    @staticmethod
    def _failure(record, error):
        text = ' '.join(str(error).split()).rstrip('.')
        stage = record.get('stage')
        if isinstance(error, Aborted) or stage in ('stop', 'start') and text.startswith(('SteamVR did not close', 'SteamVR was closed but')):
            return text + '.'
        if stage == 'headset':
            return text + '.'
        if stage == 'game':
            if text.startswith('The game did not close'):
                return text + '.'
            return 'The game could not be closed, so SteamVR was not restarted: ' + text + '.'
        if stage == 'stop':
            return 'SteamVR did not close: ' + text + '. Disconnect closes it.'
        if stage == 'restore':
            return 'SteamVR was closed, but the controller driver could not be put back, so SteamVR was not started again: ' + text + '. Press the "Disconnect" button.'
        return 'SteamVR was closed but could not be started again: ' + text + '. Start it from Steam, or press the "Disconnect" button.'
