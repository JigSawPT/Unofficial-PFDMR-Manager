"""Opt-in, process/session-local Tk input for regressions. No network or OS input.

The channel generates Tk events with warp=False. A Motion carrier delivers raw
and key payloads to the same callbacks without requiring Tk or OS keyboard focus.
"""
import json
import math
import os
from pathlib import Path
import secrets
from types import SimpleNamespace

VIA = 'via canal de teste'


def prepare_test_window(window, enabled):
    if enabled:
        window.withdraw()


def reveal_test_window(window, enabled):
    if not enabled:
        return
    window.update_idletasks()
    # This is the process's private test desktop, never the user's input
    # desktop. Tk's normal mapping/activation stays confined to that desktop.
    window.deiconify()


class TestInputChannel:
    __test__ = False

    def __init__(self, window, canvas, session_folder, *, enabled=False, handlers=None, describe=None, purpose='test'):
        if purpose not in ('test', 'sandbox'):
            raise ValueError('Unknown local input purpose.')
        self.via = VIA if purpose == 'test' else 'via Windows Sandbox'
        self.purpose = purpose
        self.enabled = enabled
        self.window, self.canvas = window, canvas
        self.handlers = handlers or {}
        self.describe = describe or (lambda: {})
        self.dispatching = False
        self.current_command = None
        self.closed = False
        self.last_sequence = 0
        self.last_request = None
        self.pending_result = None
        self.point = (0, 0)
        if not enabled:
            return
        if session_folder is None:
            raise ValueError('Test input requires the current session folder.')
        source = Path(session_folder)
        if source.is_symlink() or not source.is_dir():
            raise ValueError('Test input requires an existing, non-linked session folder.')
        self.session_folder = source.resolve()
        self.folder = self.session_folder / ('test-input' if purpose == 'test' else 'sandbox-input')
        self.folder.mkdir(exist_ok=False)
        self.pid = os.getpid()
        self.session = self.session_folder.name
        self.token = secrets.token_hex(24)
        self.callbacks = {
            'raw_motion': lambda: self.handlers['raw_motion'](self.current_command['dx'], self.current_command['dy']),
            'raw_button': lambda: self.handlers['raw_button'](self.current_command['number'], self.current_command['down']),
            'raw_wheel': lambda: self.handlers['raw_wheel'](self.current_command['delta']),
            'key': lambda: self.handlers['key'](SimpleNamespace(keysym=self.current_command['keysym'], char=self.current_command.get('char', ''), state=self.current_command.get('state', 0)), self.current_command['down']),
            'stop': lambda: self.handlers['stop'](),
            # Control on, off or between modes in the running window: the same switch as its buttons.
            'control': lambda: self.handlers['control'](self.current_command['control']),
            # The Long press button under Menu (Tab).
            'menu_hold': lambda: self.handlers['menu_hold'](),
            # The short press of the headset Menu (PC VR controllers window).
            'menu_press': lambda: self.handlers['menu_press'](),
            # The Headset settings button.
            'headset_settings': lambda: self.handlers['headset_settings'](),
            # The Headset displays on / off button.
            'headset_displays': lambda: self.handlers['headset_displays'](),
            # The Button press combobox (auto, short, long).
            'button_press': lambda: self.handlers['button_press'](self.current_command['button_press']),
            # The Level headset view combobox and -2..+2 deg slider.
            'level_view': lambda: self.handlers['level_view'](self.current_command['mode'], self.current_command.get('degrees')),
        }
        if purpose == 'sandbox':
            self.callbacks['ui'] = lambda: self.handlers['ui'](self.current_command)
        # Tk rejects -warp on virtual/key events. Motion supports it and is
        # delivered without keyboard focus. Normal image Motion bindings ignore
        # these carrier commands, then this additional binding calls the handler.
        def routed(event):
            if self.dispatching and self.current_command['kind'] in self.callbacks:
                self.callback_seen=True
                try:self.callback_value=self.callbacks[self.current_command['kind']]()
                except Exception as error:self.callback_error=error
        canvas.bind('<Motion>',routed,add='+')
        self._write('ready.json', self._identity())

    def _identity(self):
        return dict(via=self.via, pid=self.pid, session=self.session, token=self.token, last_sequence=self.last_sequence,
                    closed=self.closed, **self.describe())

    def _write(self, name, data):
        path = self.folder / name
        temporary = path.with_suffix('.next')
        temporary.write_bytes((json.dumps(data, ensure_ascii=False) + '\n').encode('utf-8'))
        try:temporary.replace(path)
        except PermissionError:
            # A Windows reader may hold the previous telemetry file without
            # FILE_SHARE_DELETE. Retry the receipt next tick, never its input.
            return False
        return True

    def _validate(self, command):
        if not isinstance(command, dict) or (command.get('pid'), command.get('session'), command.get('token')) != (self.pid, self.session, self.token):
            raise ValueError('Test command is outside this process/session.')
        sequence = command.get('sequence')
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= self.last_sequence:
            raise ValueError('New positive command sequence required; input is never replayed.')
        kind = command.get('kind')
        fields = {'move': ('x', 'y'), 'button': (), 'wheel': ('delta',), 'key': (),
                  'raw_motion': ('dx', 'dy'), 'raw_button': (), 'raw_wheel': ('delta',), 'stop': (), 'control': (), 'menu_hold': (), 'menu_press': (), 'headset_settings': (), 'headset_displays': (), 'button_press': (), 'level_view': ()}
        if self.purpose == 'sandbox':
            fields['ui'] = ()
        if kind not in fields:
            raise ValueError('Unsupported test input kind.')
        for name in fields[kind]:
            value = command.get(name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError('Finite numeric test input required: ' + name)
        if kind in ('button', 'raw_button'):
            if type(command.get('number')) is not int or command['number'] not in (1, 2, 3) or type(command.get('down')) is not bool:
                raise ValueError('Button 1..3 and boolean down required.')
        if kind == 'key':
            if not isinstance(command.get('keysym'), str) or not command['keysym'] or len(command['keysym']) > 64 or type(command.get('down')) is not bool:
                raise ValueError('A Tk keysym and boolean down are required.')
            if not isinstance(command.get('char', ''), str) or len(command.get('char', '')) > 1:
                raise ValueError('At most one character per key event.')
        if kind == 'control' and command.get('control') not in ('view', 'cursor', 'controllers'):
            raise ValueError('Control must be view, cursor or controllers.')
        if kind == 'button_press' and command.get('button_press') not in ('auto', 'short', 'long'):
            raise ValueError('button_press must be auto, short or long.')
        if kind == 'level_view':
            if command.get('mode') not in ('off', 'fixed', 'follow_head'):
                raise ValueError('level_view mode must be off, fixed or follow_head.')
            deg = command.get('degrees')
            if deg is not None:
                if isinstance(deg, bool) or not isinstance(deg, (int, float)) or not math.isfinite(deg) or not (-2.0 <= float(deg) <= 2.0):
                    raise ValueError('level_view degrees must be between -2.0 and +2.0.')
                if abs(float(deg) - round(float(deg) * 2.0) * 0.5) > 1e-6:
                    raise ValueError('level_view degrees must be a 0.5 step.')
        if kind == 'ui':
            from sandbox_ui import validate
            validate(command)
        return kind

    def dispatch(self, command):
        if not self.enabled or self.closed:
            raise ValueError('Test input is disabled.')
        kind = self._validate(command)
        self.last_sequence = command['sequence']  # Consume before dispatch, including uncertain failures.
        self.current_command = command
        self.dispatching = True
        self.callback_error = None
        self.callback_value = None
        self.callback_seen=False
        try:
            options = dict(warp=False, when='now')
            if kind == 'move':
                self.point = self.handlers.get('point', lambda x, y: (x, y))(command['x'], command['y'])
                self.canvas.event_generate('<Motion>', x=round(self.point[0]), y=round(self.point[1]), **options)
            elif kind == 'button':
                self.canvas.event_generate('<Button%s-%d>' % ('Press' if command['down'] else 'Release', command['number']),
                                           x=round(self.point[0]), y=round(self.point[1]), **options)
            elif kind == 'wheel':
                self.canvas.event_generate('<MouseWheel>', x=round(self.point[0]), y=round(self.point[1]), delta=int(command['delta']), **options)
            else:
                self.canvas.event_generate('<Motion>',x=round(self.point[0]),y=round(self.point[1]),**options)
                if self.callback_error is not None:raise self.callback_error
                if not self.callback_seen:raise RuntimeError('The control window is still starting, so this was not sent. Try again in a moment.')
        finally:
            self.dispatching = False
            self.current_command = None
        result = dict(via=self.via, session=self.session, pid=self.pid, sequence=self.last_sequence, kind=kind, tk_event_generated=True)
        if kind == 'ui':
            result['ui_result'] = self.callback_value
            result['action'] = command['action']
        return result

    def poll(self):
        if not self.enabled or self.closed:
            return
        if self.pending_result is not None and self._write('result.json',self.pending_result):
            self.pending_result=None
        path = self.folder / 'command.json'
        command=None
        try:
            if not path.exists():
                self._write('ready.json', self._identity())
                return
            if path.is_symlink() or path.resolve().parent != self.folder:
                raise ValueError('Command file is outside the session channel.')
            raw = path.read_bytes()
            if raw == self.last_request:
                self._write('ready.json', self._identity())
                return
            self.last_request = raw
            command = json.loads(raw)
            result = self.dispatch(command)
        except Exception as error:
            result = dict(via=self.via, pid=self.pid, session=self.session, rejected=True, error=str(error),
                          sequence=command.get('sequence') if isinstance(command,dict) else None)
        if (self.purpose == 'sandbox' and isinstance(command,dict) and command.get('action') == 'send_text'
                and not path.is_symlink()):
            # Text must cross the local IPC once, but it is not an audit log.
            # Remove the consumed envelope; receipts contain only character count.
            try:path.unlink(missing_ok=True)
            except OSError as error:result['ipc_text_cleanup_error']=str(error)
        self.pending_result=result
        if self._write('result.json',result):self.pending_result=None
        with (self.folder / 'events.jsonl').open('a', encoding='utf-8') as output:
            output.write(json.dumps(result, ensure_ascii=False) + '\n')
        self._write('ready.json', self._identity())

    def close(self):
        self.closed = True
        if self.enabled:
            self._write('ready.json', self._identity())
