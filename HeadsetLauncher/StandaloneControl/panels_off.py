"""Keep the headset's physical displays off while a control session shows its picture on the PC; importing is inert.

The scrcpy 5.0.1 client does it, the same way the mirror's "Turn off headset displays" does: one client
with no video, no audio and no window turns the displays off, and its own cleanup turns them back on when it ends.
It sends no input: mouse and keyboard forwarding are disabled.
"""
import os
import threading

from owned_audio_process import OwnedScrcpyProcess
from session import ROOT

CLIENT = ROOT / '.tools/scrcpy-win64-v5.0.1/scrcpy.exe'


def command(endpoint):
    return [str(CLIENT), '-s', endpoint, '--no-video', '--no-audio', '--no-window', '--turn-screen-off', '--no-power-on',
            '--mouse=disabled', '--keyboard=disabled',
            # What is copied in the headset reaches this PC only with Ctrl+Shift+C.
            '--no-clipboard-autosync']


class PanelsOff:
    def __init__(self, session):
        self.session = session
        self.process = None
        self.lines = []
        self.report = {'requested': True, 'turned_off': False}

    def _read(self, stream):
        with stream:
            for line in stream:
                self.lines.append(line.rstrip())
                if 'Device display turned off' in line:
                    self.report['turned_off'] = True

    def start(self):
        s = self.session
        s.previews.append(self)
        self.process = OwnedScrcpyProcess(command(s.endpoint), env=os.environ.copy(), cwd=CLIENT.parent)
        threading.Thread(target=self._read, args=(self.process.stdout,), daemon=True).start()
        s.report['panels_off'] = self.report
        return self

    def stop(self):
        """Ending the client lets its cleanup restore the displays; the owner's own restoration still runs afterwards."""
        process = self.process
        if process is None:
            return True
        self.process = None
        try:
            if process.poll() is None:
                process.terminate()
            process.wait(8)
        finally:
            process.close()
        self.report['client_exit'] = process.returncode
        self.report['log_tail'] = self.lines[-6:]
        # The session treats anything but True as an unconfirmed shutdown.
        return True
