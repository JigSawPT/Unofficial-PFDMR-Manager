"""Launcher -> control window: switch control on, off or between modes in the running window.

Importing is inert. The launcher writes one JSON file in the session's run
folder (next to status.json); the window's tick polls it, like the stop file.
Each command carries a new positive sequence; the window acknowledges it in
status.json (command_sequence, command_result, command_error) and reports the
control it really has (control), never the one that was asked for.
"""
import json
from pathlib import Path

NAME = 'control-command.json'
TARGETS = ('view', 'cursor', 'controllers')
ACTIONS = ('release_mouse',)


def control_of(session):
    """The control a window really has: 'view' (picture only), 'cursor' or 'controllers'."""
    if session is None or getattr(session, 'closed', False) or not getattr(session, 'input_enabled', True):
        return 'view'
    return 'cursor' if getattr(session, 'mode', 'hand') == 'cursor' else 'controllers'


def toggle(current, pressed):
    """A Cursor mode / Motion controllers mode button: the mode already on switches control off."""
    if pressed not in TARGETS:
        raise ValueError('Unknown control.')
    return 'view' if pressed != 'view' and current == pressed else pressed


def plan(current, target):
    """The one step from current to target: None, 'off', 'on' or 'switch'."""
    if current not in TARGETS or target not in TARGETS:
        raise ValueError('Unknown control.')
    if current == target:
        return None
    if target == 'view':
        return 'off'
    return 'on' if current == 'view' else 'switch'


class ControlCommands:
    def __init__(self, run_folder):
        self.path = Path(run_folder) / NAME if run_folder else None
        self.release_path = self.path.with_name('release-mouse.request') if self.path else None
        self.last_raw = None
        self.last_sequence = 0
        self.ack = {'command_sequence': 0, 'command_result': None, 'command_error': None}

    def _acknowledge(self, sequence, result, error=None):
        self.ack = {'command_sequence': sequence, 'command_result': result, 'command_error': error}

    def take_mouse_release(self):
        if self.release_path is None:
            return False
        try:
            self.release_path.unlink()
        except OSError:
            return False
        return True

    def poll(self):
        """Return (sequence, target) for a new valid command; refusals are acknowledged here."""
        if self.path is None:
            return None
        try:
            raw = self.path.read_bytes()
        except OSError:
            return None  # absent, or the launcher is replacing it: next tick
        if raw == self.last_raw:
            return None
        try:
            command = json.loads(raw.decode('utf-8-sig'))
        except ValueError:
            return None  # partly written: read again next tick, never acknowledged as a command
        self.last_raw = raw
        sequence = command.get('sequence') if isinstance(command, dict) else None
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= self.last_sequence:
            self._acknowledge(sequence if isinstance(sequence, int) and not isinstance(sequence, bool) else None,
                              'refused', 'A new positive command sequence is required; commands are never replayed.')
            return None
        self.last_sequence = sequence  # consumed before it runs, like the test channel
        target = command.get('control')
        if target not in TARGETS and target not in ACTIONS:
            self._acknowledge(sequence, 'refused', 'Unknown control command.')
            return None
        self._acknowledge(sequence, 'pending')
        return sequence, target

    def finish(self, sequence, error=None):
        if sequence is not None and sequence == self.ack['command_sequence']:
            self._acknowledge(sequence, 'failed' if error else 'done', error)
