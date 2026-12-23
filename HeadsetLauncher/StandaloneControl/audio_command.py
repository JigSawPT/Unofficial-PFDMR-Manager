"""Launcher audio controls for the existing owned scrcpy client; import is inert."""
import json
import math
import time
from pathlib import Path

# 'raw-50': sound without compression and a 50 ms queue, 0.14-0.18 s behind the picture instead of about 0.4 s, with no
# gaps in 6 windows; it uses about 1.5 Mbit/s of Wi-Fi. 20 ms had gaps.
PRESETS = {'aac-200': ('aac', 200), 'opus-200': ('opus', 200), 'opus-150': ('opus', 150), 'raw-50': ('raw', 50)}


def validate(command):
    if not isinstance(command, dict) or type(command.get('enabled')) is not bool:
        raise ValueError('Sound needs an explicit on/off choice.')
    if command.get('preset') not in PRESETS or type(command.get('duplicate')) is not bool:
        raise ValueError('Choose one of the existing measured audio presets.')
    volume = command.get('volume')
    if type(volume) not in (int, float) or not math.isfinite(volume) or not 0 <= volume <= 1:
        raise ValueError('Session volume must be between 0 and 1.')
    if type(command.get('mute')) is not bool:
        raise ValueError('Mute must be on or off.')
    return {name: command[name] for name in ('enabled', 'preset', 'duplicate', 'volume', 'mute')}


class AudioCommands:
    def __init__(self, folder, starter=None):
        self.path = Path(folder) / 'audio-command.json' if folder else None
        self.starter = starter
        self.preview = None
        self.configuration = None
        self.last_raw = None
        self.last_sequence = 0
        # Shortest delay is the default preset.
        self.values = dict(enabled=False, preset='raw-50', duplicate=True, volume=.5, mute=False)
        self.ack = dict(audio_command_sequence=0, audio_command_result=None, audio_command_error=None)

    def finish(self, sequence, error=None, result=None):
        self.ack = dict(audio_command_sequence=sequence,
                        audio_command_result=result or ('failed' if error else 'done'), audio_command_error=error)

    def poll(self):
        if self.path is None:
            return None
        try:
            raw = self.path.read_bytes()
        except OSError:
            return None
        if raw == self.last_raw:
            return None
        try:
            command = json.loads(raw.decode('utf-8-sig'))
        except ValueError:
            return None
        self.last_raw = raw
        sequence = command.get('sequence') if isinstance(command, dict) else None
        if type(sequence) is not int or sequence <= self.last_sequence:
            self.finish(sequence if type(sequence) is int else None,
                        'A new positive audio command sequence is required; commands are never replayed.', 'refused')
            return None
        self.last_sequence = sequence
        try:
            request = validate(command)
        except ValueError as error:
            self.finish(sequence, str(error), 'refused')
            return None
        self.finish(sequence, result='pending')
        return sequence, request

    def adopt(self, preview, options):
        """Retain the same CLI-started audio object across control-mode switches."""
        self.preview = preview
        if preview is None:
            return
        options = dict(options)
        config = (options.get('codec', 'raw'), options.get('buffer_ms', 200), options.get('duplicate', True))
        self.configuration = config
        preset = next((key for key, value in PRESETS.items() if value == config[:2]), 'custom')
        current = preview.report.get('volume_current') or preview.report.get('volume_baseline') or {}
        self.values.update(enabled=True, preset=preset, duplicate=config[2],
                           volume=current.get('Volume', self.values['volume']), mute=current.get('Muted', self.values['mute']))

    def snapshot(self):
        value = dict(self.values)
        if self.preview is not None:
            value['enabled'] = not self.preview.closed
            process = getattr(self.preview, 'process', None)
            if process is not None and process.poll() is not None:
                value['enabled'] = False
        value['busy'] = self.ack['audio_command_result'] == 'pending'
        last_audio = getattr(self.preview, 'last_buffered_audio', None)
        value['receiving'] = value['enabled'] and last_audio is not None and time.monotonic() - last_audio < 5
        return dict(self.ack, audio=value)

    def apply(self, session, request):
        """Called by the window's existing serialized background-operation path."""
        request = validate(request)
        preview = self.preview
        if not request['enabled']:
            if preview is not None and not preview.stop():
                raise RuntimeError('Audio cleanup was not confirmed. Stop the session and read its restoration result.')
            self.values.update(request)
            return
        codec, buffer_ms = PRESETS[request['preset']]
        config = codec, buffer_ms, request['duplicate']
        if preview is not None and preview.closed and not preview.clean:
            raise RuntimeError('Audio cleanup was not confirmed. Stop the session before starting sound again.')
        if preview is not None and not preview.closed:
            process = getattr(preview, 'process', None)
            if process is not None and process.poll() is not None:
                raise RuntimeError('The audio client ended. Turn sound off and check the session restoration result.')
            if self.configuration != config:
                raise RuntimeError('Turn sound off before changing its preset or headset playback option.')
            if request['volume'] != self.values['volume']:
                # A setter may change Windows before its confirmation fails.
                # Unknown is not the previous value and must never skip a retry.
                self.values['volume'] = None
                preview.set_gain(request['volume'])
                self.values['volume'] = request['volume']
            if request['mute'] != self.values['mute']:
                self.values['mute'] = None
                preview.set_mute(request['mute'])
                self.values['mute'] = request['mute']
        else:
            if self.starter is None:
                from scrcpy_audio import start_session_audio
                starter = start_session_audio
            else:
                starter = self.starter
            before = list(session.previews)
            try:
                preview = starter(session, dict(enabled=True, codec=codec, bit_rate=128000,
                    buffer_ms=buffer_ms, duplicate=request['duplicate'],
                    initial_volume=request['volume'], initial_mute=request['mute']))
            except Exception:
                # The existing starter registers before binding volume. Retain
                # its cleanup obligation if that later startup step fails.
                for created in session.previews:
                    if not any(created is old for old in before):
                        self.preview = created
                        created.stop()
                raise
            self.preview, self.configuration = preview, config
        self.values.update(request)
        session.report['audio'] = self.preview.report
        session._save()
