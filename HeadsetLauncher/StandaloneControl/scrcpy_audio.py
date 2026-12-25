"""Opt-in scrcpy 5.0.1 audio client preview. No import-time process, COM or audio."""
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

from session import ROOT, HERE, NO_WINDOW
from owned_audio_process import OwnedAudioProcess


def start_session_audio(session, options=None):
    """One opt-in preview for the whole session, including its control-off state."""
    if not options or not options.get('enabled',False):
        return None
    options=dict(options)
    volume=options.pop('initial_volume',None)
    mute=options.pop('initial_mute',None)
    audio=ScrcpyAudio(session,**options)
    audio.report.update(initial_volume=volume,initial_mute=mute)
    session.report['audio']=audio.report
    audio.start()  # Registers with session.previews before any initial volume operation.
    # Read-only startup polling uses the session's existing wait. Apply each
    # requested value once, after the original client/session is identified.
    transient={'The new audio server could not be identified uniquely; no remote process will be stopped.',
               'The client has no single exclusive audio session yet; volume was not changed.'}
    def ready():
        try:
            return audio.bind_volume()
        except RuntimeError as error:
            if str(error) not in transient:raise
            return None
    session._wait(ready,8,'The client has no single exclusive audio session yet; volume was not changed.')
    if volume is not None:audio.set_gain(volume)
    if mute is not None:audio.set_mute(mute)
    session._save()
    return audio


class SessionVolume:
    """One PowerShell MTA call per explicit operation; no resident bridge or dependency."""
    def _call(self, request):
        # Let Windows PowerShell rebuild its own module path, rather than inheriting a PowerShell 7 one.
        env = {name: value for name, value in os.environ.items() if name.lower() != 'psmodulepath'}
        ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
        result = subprocess.run([ps, '-Mta', '-NoProfile', '-NonInteractive',
            '-ExecutionPolicy', 'Bypass', '-File', str(HERE / 'SessionAudioVolume.ps1')],
            input=json.dumps(request), capture_output=True, text=True, encoding='utf-8',
            errors='replace', env=env, creationflags=NO_WINDOW)
        try:
            reply = json.loads(result.stdout.lstrip('\ufeff'))
        except ValueError as error:
            raise RuntimeError('Session volume bridge failed: ' + (result.stderr or result.stdout).strip()) from error
        if result.returncode or not reply.get('success'):
            raise RuntimeError(reply.get('error', 'Session volume operation failed.'))
        return reply['sessions']

    def read(self, pid, endpoint):
        return self._call(dict(action='read', process_id=pid, endpoint_id=endpoint))

    def set(self, expected, volume=None, mute=None):
        return self._call(dict(action='set', expected=expected, volume=volume, mute=mute))


def server_pids(session):
    rows = session.shell('ps', '-A', '-o', 'PID,ARGS')
    return {int(match[1]) for line in rows.splitlines()
        if 'com.genymobile.scrcpy.Server' in line and (match := re.match(r'\s*(\d+)\s+', line))}


def server_identity(session, pid):
    args = session.shell('cat', f'/proc/{pid}/cmdline', check=False).split('\0')
    stat = session.shell('cat', f'/proc/{pid}/stat', check=False)
    # Field 22, counted after the parenthesized comm, is the kernel process start time.
    fields = stat.rsplit(')', 1)[-1].split() if ')' in stat else []
    return {'pid': pid, 'args': args, 'start_time': fields[19] if len(fields) > 19 else None}


def is_audio_server(record, *, codec='raw', bit_rate=None, duplicate=True):
    args = record['args']
    values = dict(arg.split('=', 1) for arg in args if '=' in arg)
    # Options.java 5.0.1 defaults; the original CLI omits some default-valued server arguments.
    try:
        bitrate_matches = codec not in ('opus', 'aac') or int(values.get('audio_bit_rate', '128000')) == (128000 if bit_rate is None else bit_rate)
    except ValueError:
        return False
    return (record['start_time'] is not None and 'com.genymobile.scrcpy.Server' in args
        and '5.0.1' in args and values.get('video', 'true') == 'false'
        and values.get('control', 'true') == 'false' and values.get('audio', 'true') == 'true'
        and values.get('audio_source', 'output') == 'playback'
        and values.get('audio_codec', 'opus') == codec
        and (values.get('audio_dup', 'false').lower() == 'true') == duplicate and bitrate_matches
        and any(re.fullmatch(r'scid=[0-7][0-9a-f]{7}', arg) for arg in args))


class ScrcpyAudio:
    def __init__(self, session, *, enabled=False, buffer_ms=200, seconds=0, codec='raw',
            bit_rate=None, duplicate=True, record_path=None, endpoint_id=None, volume_bridge=None):
        if isinstance(buffer_ms, bool) or not isinstance(buffer_ms, int) or buffer_ms <= 0:
            raise ValueError('Audio buffer must be a positive integer in milliseconds.')
        self.session = session
        self.enabled, self.buffer_ms, self.endpoint_id = enabled, buffer_ms, endpoint_id
        if type(seconds) is not int or seconds < 0:
            raise ValueError('Native audio duration must be 0 or a positive integer in seconds.')
        self.seconds = seconds
        if codec not in ('raw', 'opus', 'aac', 'flac'):
            raise ValueError('Audio codec must be raw, opus, aac or flac.')
        if bit_rate is not None and (type(bit_rate) is not int or bit_rate <= 0):
            raise ValueError('Audio bit rate must be a positive integer in bits per second.')
        self.codec, self.duplicate = codec, bool(duplicate)
        self.bit_rate = bit_rate if codec in ('opus', 'aac') else None
        self.record_path = Path(record_path) if record_path is not None else None
        if self.record_path is not None and not self.record_path.is_absolute():
            self.record_path = session.output / self.record_path
        self.volume_bridge = volume_bridge or SessionVolume()
        self.token = uuid.uuid4().hex[:8]
        self.process = self.reader = self.baseline = self.remote_server = None
        self.server_before = set()
        self.closed = self.modified = False
        self.clean = None
        self.error = None
        self.lock = threading.RLock()
        self.rows = deque(maxlen=128)
        self.last_buffered_audio = None
        self.log_path = session.output / ('scrcpy-audio-' + self.token + '.log')
        self.report = dict(experimental=True, enabled=bool(enabled), client='scrcpy 5.0.1',
            source='playback', audio_dup=self.duplicate, codec=codec, sample_rate=48000, channels=2,
            requested_audio_bit_rate=bit_rate,
            configured_audio_bit_rate=(128000 if bit_rate is None else bit_rate) if codec in ('opus', 'aac') else None,
            bit_rate_ignored=bit_rate is not None and codec in ('raw', 'flac'),
            record_path=str(self.record_path) if self.record_path is not None else None,
            recording_scope='Incoming stream before PC playback regulator; not loopback-output acceptance',
            audio_buffer_ms=buffer_ms, audio_output_buffer_ms=10, above_unity_supported=False,
            native_time_limit_seconds=seconds,
            parent_death_cleanup='Atomic Windows Job assignment; kill-on-last-close; descendants break away',
            volume_scope='ISimpleAudioVolume of exact host process/session; 0..1 and mute only',
            global_volume_changed=False, device_volume_changed=False, token=self.token)

    def command(self):
        args = [str(ROOT / '.tools/scrcpy-win64-v5.0.1/scrcpy.exe'), '-s', self.session.endpoint,
            '--no-video', '--no-control', '--no-window', '--audio-source=playback',
            '--audio-codec=' + self.codec, '--audio-buffer=' + str(self.buffer_ms), '--audio-output-buffer=10',
            '--require-audio', '--force-adb-forward', '--no-power-on', '-V', 'verbose']
        if self.duplicate:
            args.append('--audio-dup')
        if self.bit_rate is not None:
            args.append('--audio-bit-rate=' + str(self.bit_rate))
        if self.record_path is not None:
            args.append('--record=' + str(self.record_path))
        if self.seconds:
            args.append('--time-limit=' + str(self.seconds))
        return args

    def start(self):
        with self.lock:
            if not self.enabled:
                raise RuntimeError('Scrcpy audio is disabled; explicit opt-in is required.')
            if self.closed or self.process is not None or self.session.closed or 'ready' not in self.session.report:
                raise RuntimeError('A ready owned session and unused audio preview are required.')
            self.session.identity()
            self.server_before = server_pids(self.session)
            env = os.environ.copy(); env['ADB'] = str(self.session.adb)
            command = self.command()
            self.report['command'] = command
            self.process = OwnedAudioProcess(command, env=env, cwd=str(ROOT))
            self.report['host_pid'] = self.process.pid
            self.session.previews.append(self)
            self.reader = threading.Thread(target=self._read, daemon=True)
            self.reader.start()
            return self  # Process requested; this is not confirmation of received/audible audio.

    def _read(self):
        try:
            with self.log_path.open('w', encoding='utf-8', newline='\n') as output:
                for line in self.process.stdout:
                    if line.startswith('VERBOSE: [Audio] Buffering:') and re.search(r'\bcur=[1-9]\d*\b', line):
                        self.last_buffered_audio = time.monotonic()
                    output.write(line); output.flush(); self.rows.append(line.rstrip())
        except Exception as error:
            self.error = str(error)

    def _bind_server(self):
        if self.remote_server is not None:
            return
        self.session.identity()
        candidates = [server_identity(self.session, pid) for pid in server_pids(self.session) - self.server_before]
        candidates = [record for record in candidates if is_audio_server(record,
            codec=self.codec, bit_rate=self.bit_rate, duplicate=self.duplicate)]
        if len(candidates) != 1:
            raise RuntimeError('The new audio server could not be identified uniquely; no remote process will be stopped.')
        self.remote_server = candidates[0]
        self.report['remote_server'] = self.remote_server

    def bind_volume(self):
        with self.lock:
            if self.closed or self.process is None or self.process.poll() is not None:
                raise RuntimeError('The owned audio client is not running.')
            self._bind_server()
            if self.baseline is None:
                rows = self.volume_bridge.read(self.process.pid, self.endpoint_id)
                if len(rows) != 1 or rows[0]['ProcessId'] != self.process.pid or not rows[0]['InstanceId']:
                    raise RuntimeError('The client has no single exclusive audio session yet; volume was not changed.')
                self.baseline = dict(rows[0])
                self.report['volume_baseline'] = self.baseline
            return dict(self.baseline)

    def _set_volume(self, volume=None, mute=None):
        with self.lock:
            baseline = self.bind_volume()
            self.modified = True  # A failed COM call may have partial effect; restoration remains owed.
            try:
                rows = self.volume_bridge.set(baseline, volume, mute)
                if len(rows) != 1 or any(rows[0][key] != baseline[key] for key in ('ProcessId', 'EndpointId', 'InstanceId')):
                    raise RuntimeError('The exact audio session did not confirm the volume operation.')
                if (volume is not None and abs(rows[0]['Volume'] - volume) > 1e-6 or
                        mute is not None and rows[0]['Muted'] != mute):
                    raise RuntimeError('Session volume/mute readback differs from the request.')
            except Exception as error:
                self.report['volume_error'] = str(error)
                raise
            self.report['volume_current'] = rows[0]
            return rows[0]

    def set_gain(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise ValueError('Scrcpy session volume supports 0..1, not PCM amplification.')
        return self._set_volume(volume=float(value))

    def set_mute(self, value):
        return self._set_volume(mute=bool(value))

    def stop(self):
        # The log reader never calls Stop or takes this lock, so concurrent external calls serialize safely.
        with self.lock:
            if self.closed:
                return self.clean
            self.closed = True
            errors = []
            if self.process is not None:
                try:
                    if self.modified:
                        if self.process.poll() is not None:
                            raise RuntimeError('Client ended before its session volume baseline could be restored.')
                        rows = self.volume_bridge.set(self.baseline, self.baseline['Volume'], self.baseline['Muted'])
                        if len(rows) != 1 or rows[0] != self.baseline:
                            raise RuntimeError('Session volume restoration was not confirmed.')
                        self.report['volume_restored'] = rows[0]
                except Exception as error:
                    errors.append(str(error))
                try:
                    if self.process.poll() is None:
                        self._bind_server()
                        self.session.identity()
                        current = server_identity(self.session, self.remote_server['pid'])
                        if current != self.remote_server:
                            raise RuntimeError('Audio server identity changed; remote process left untouched.')
                        self.session.shell('kill', '-TERM', self.remote_server['pid'])
                        self.report['stop_method'] = 'TERM of identified own audio server; client disconnects normally'
                    self.process.wait(timeout=8)
                except Exception as error:
                    errors.append(str(error))
                    if self.process.poll() is None:
                        self.process.terminate()  # Exact Popen handle; no global adb or process-name kill.
                        try: self.process.wait(timeout=8)
                        except Exception as host_error: errors.append(str(host_error))
                try:
                    self.session.identity()
                    if self.remote_server is None:
                        # The client ended before its server was identified (no sound output opens on this PC): with no new
                        # audio server on the headset there is nothing left there.
                        if self.process.poll() is None or server_pids(self.session) - self.server_before:
                            raise RuntimeError('Remote audio server cleanup remains unconfirmed.')
                    elif server_identity(self.session, self.remote_server['pid']) == self.remote_server:
                        raise RuntimeError('Owned audio server still exists after Stop.')
                    self.report['remote_stop_confirmed'] = True
                except Exception as error:
                    errors.append(str(error)); self.report['remote_stop_confirmed'] = False
                if self.reader:
                    self.reader.join(timeout=3)
                    if self.reader.is_alive(): errors.append('Audio log reader did not close.')
                if self.process.poll() is not None and (self.reader is None or not self.reader.is_alive()):
                    self.process.stdout.close()
                    self.process.close()
            self.clean = not errors
            self.report.update(error=self.error, cleanup_errors=errors, log_file=str(self.log_path),
                log_tail=list(self.rows), returncode=self.process.poll() if self.process else None)
            if self.process is not None:
                try:
                    (self.session.output / ('scrcpy-audio-' + self.token + '.json')).write_text(json.dumps(self.report, indent=2), encoding='utf-8')
                except Exception as error:
                    self.clean = False; self.report['cleanup_errors'].append('Report write failed: ' + str(error))
            return self.clean
