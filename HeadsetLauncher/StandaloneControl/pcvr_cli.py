"""`pfdm.ps1 pcvr connect | status | picture | disconnect`: PC VR Direct from the command line, for scripts.

Connect runs the same program the PC VR Direct window runs (steamlink.py or virtualdesktop.py), with the same protections,
and leaves it running when the command ends. Status reads the headset at that moment. Picture saves what one eye of the
headset shows. Disconnect ends only a connection
opened from the command line; one opened in the window belongs to whoever opened it. Importing is inert.
"""
import argparse
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from parent_process import is_instance_alive
from session import ANY, NO_WINDOW, PCVR_BACKENDS, PCVR_RESERVATION_PREFIXES, ROOT, Session, utc

HERE = Path(__file__).resolve().parent
STATE = ROOT / 'HeadsetLauncher/state'
RUNS = ROOT / 'HeadsetLauncher/Mouse/runs'
MARK = 'pcvr-cli.json'            # in the run folder of a connection opened from the command line
CONNECT_WAIT_SECONDS = 300        # three attempts with a cold Home take under four minutes
PICTURE_WAIT_SECONDS = 20
CLOSE_WAIT_SECONDS = 90


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def active(state=STATE, runs=RUNS):
    """The PC VR connection that holds the headset now, opened here or in the window, or None."""
    held = read_json(Path(state) / 'headset-reserva.json')
    note, sid = str(held.get('o_que_vai_mudar') or ''), held.get('sessao')
    backend = next((key for key, prefix in PCVR_RESERVATION_PREFIXES.items() if note.startswith(prefix)), None)
    pid, created = held.get('pid'), held.get('created_ticks')
    if backend is None or not sid or type(pid) is not int or type(created) is not int or not is_instance_alive(pid, created):
        return None
    found = {'backend': backend, 'session': sid, 'pid': pid, 'created_ticks': created, 'run': None, 'status': {}, 'cli': False}
    folders = sorted((p for p in Path(runs).glob('*') if (p / 'status.json').is_file()),
                     key=lambda p: (p / 'status.json').stat().st_mtime, reverse=True)
    for folder in folders[:20]:
        status = read_json(folder / 'status.json')
        if status.get('session') == sid:
            found.update(run=folder, status=status, cli=(folder / MARK).is_file())
            break
    return found


def describe(connection, reading, error=''):
    """The one answer of connect and status."""
    status = connection['status'] if connection else {}
    return {'connection': PCVR_BACKENDS[connection['backend']] if connection else None,
            'connected': bool(connection and status.get('phase') == 'connected'),
            'phase': status.get('phase') if connection else None,
            'opened_by': None if not connection else 'command line' if connection['cli'] else 'PC VR Direct window',
            'picture_now': reading.get('picture_now', 'unknown'),
            'why': reading.get('why', '') or error,
            'picture_seen': reading.get('picture_seen'),
            'headset_awake': reading.get('headset_awake'), 'front_app': reading.get('front_app'),
            'lost_tracking': reading.get('lost_tracking'), 'xr_state': reading.get('xr_state'),
            'read_utc': reading.get('read_utc'),
            'run_folder': str(connection['run']) if connection and connection['run'] else None}


def reading_session(connection=None):
    """A Session for reading only: the address the connection already uses, or one found without writing the saved address."""
    session = Session('home', bridge=False)
    session.firmware_policy = ANY
    endpoint = connection['status'].get('endpoint') if connection else None
    if not endpoint:
        from installation_config import load as load_installation_config
        from transport import resolve
        session.serial = session.serial or load_installation_config(ROOT)['HeadsetSerial']
        endpoint = resolve(session.serial, session.endpoint, write_cache=False)['endpoint']
    session.endpoint, session.transport_resolved = endpoint, True
    return session


def status(*, session=None, find=active, reader=None):
    """One reading of the headset now. Read only: no reservation, nothing woken. The connection has followed Steam Link's log
    since the start, so this goes on from where its last reading stopped (the headset keeps only the newest log lines)."""
    connection = find()
    memory = dict((connection['status'].get('picture') or {}).get('followed') or {}) if connection else {}
    if reader is None:
        from pcvr_state import read as reader
    backend = connection['backend'] if connection else 'steamlink'
    from importlib import import_module
    package = import_module(backend).PACKAGE
    try:
        session = session or reading_session(connection)
        return describe(connection, reader(session, package=package, name=PCVR_BACKENDS[backend], memory=memory))
    except Exception as exc:
        return describe(connection, {}, 'The headset did not answer: ' + ' '.join(str(exc).split())[:200])


def picture(target, *, session=None, run=subprocess.run):
    """Save what the left eye shows as one upright image. Read only."""
    import io
    from PIL import Image
    target = Path(target).expanduser().resolve()
    if target.suffix.lower() not in ('.png', '.jpg', '.jpeg'):
        raise RuntimeError('Give a file name that ends in .png or .jpg.')
    if not target.parent.is_dir():
        raise RuntimeError('That folder does not exist: ' + str(target.parent))
    session = session or reading_session(active())
    if 'mWakefulness=Awake' not in session.shell('dumpsys power | grep mWakefulness=', check=False):
        raise RuntimeError('The headset is asleep: there is no picture to save.')
    session.connect()
    shot = run([str(session.adb), '-s', session.endpoint, 'exec-out', 'screencap', '-p'], capture_output=True, timeout=30,
               creationflags=NO_WINDOW)
    try:
        both = Image.open(io.BytesIO(shot.stdout))
        both.load()
    except Exception:
        raise RuntimeError('The headset did not give a picture. Nothing was saved.') from None
    eye = both.convert('RGB').crop((0, 0, both.width // 2, both.height)).transpose(Image.Transpose.ROTATE_90)
    eye.thumbnail((1280, 1280))
    eye.save(target)
    return {'file': str(target), 'width': eye.width, 'height': eye.height, 'read_utc': utc()}


def connect(backend='steamlink', *, minutes=0, virtual_controllers=False, find=active, popen=subprocess.Popen, sleep=time.sleep,
            clock=time.monotonic, say=lambda text: None, reader=status):
    already = find()
    if already:
        raise RuntimeError(PCVR_BACKENDS[already['backend']] + ' is already connected'
                           + ('.' if already['cli'] else ' in the PC VR Direct window.') + ' Nothing was changed.')
    run_id = uuid.uuid4().hex
    run, stop, log = RUNS / run_id, STATE / ('pcvr-stop-' + run_id), STATE / f'{backend}-{run_id}.log'
    run.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, '-B', '-u', str(HERE / (backend + '.py')), '--execute', '--stop-file', str(stop), '--run-folder', str(run)]
    if minutes:
        args += ['--close-after', str(int(minutes) * 60)]
    if virtual_controllers:
        args.append('--emulated-controllers')
    with open(log, 'ab') as out:
        def start(flags):
            return popen(args, cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=NO_WINDOW | flags)
        group = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        try:
            # Outside the caller's job, so a terminal that ends does not take the connection with it.
            process = start(group | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0))
        except OSError:
            process = start(group)      # the caller's job does not let a program leave it
    (run / MARK).write_text(json.dumps({'pid': process.pid, 'stop_file': str(stop), 'log': str(log), 'started': utc()}), encoding='utf-8')
    deadline, said, record = clock() + CONNECT_WAIT_SECONDS, None, {}
    while clock() < deadline:
        record = read_json(run / 'status.json')
        phase, detail = record.get('phase'), str(record.get('detail') or '')
        if (phase, detail) != said and phase:
            said = (phase, detail)
            say(phase + (': ' + detail.splitlines()[0] if detail else ''))
        if phase == 'connected':
            break
        if process.poll() is not None:
            raise RuntimeError((detail or 'The connection ended before it was ready.') + ' Log: ' + str(log))
        sleep(.5)
    else:
        raise RuntimeError('Still not connected after 5 minutes. It goes on trying: see pfdm.ps1 pcvr status, or stop it with '
                           'pfdm.ps1 pcvr disconnect. Log: ' + str(log))
    until = clock() + PICTURE_WAIT_SECONDS
    answer = reader()
    while answer['picture_now'] != 'yes' and clock() < until and process.poll() is None:
        sleep(2)
        answer = reader()
    return dict(answer, log=str(log))


def disconnect(*, find=active, sleep=time.sleep, clock=time.monotonic, alive=is_instance_alive):
    connection = find()
    if not connection:
        return {'disconnected': False, 'message': 'No PC VR connection is open. Nothing was changed.'}
    name = PCVR_BACKENDS[connection['backend']]
    if not connection['cli']:
        raise RuntimeError('This ' + name + ' connection was opened in the PC VR Direct window. Press the "Disconnect" button there. Nothing was changed.')
    mark = read_json(connection['run'] / MARK)
    if not mark.get('stop_file'):
        raise RuntimeError('The file that says how to close this ' + name + ' connection cannot be read. Nothing was changed.')
    stop = Path(mark['stop_file'])
    if not stop.exists():
        stop.write_text(utc(), encoding='utf-8')
    deadline = clock() + CLOSE_WAIT_SECONDS
    while alive(connection['pid'], connection['created_ticks']):
        if clock() >= deadline:
            raise RuntimeError(name + ' has not finished closing yet. See pfdm.ps1 pcvr status. Log: ' + str(mark.get('log')))
        sleep(.5)
    stop.unlink(missing_ok=True)
    last = read_json(connection['run'] / 'status.json')
    if last.get('phase') != 'stopped':
        raise RuntimeError(str(last.get('detail') or name + ' ended without saying how.') + ' Log: ' + str(mark.get('log')))
    return {'disconnected': True, 'message': str(last.get('detail') or name + ' closed.')}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', required=True, choices=['connect', 'status', 'picture', 'disconnect'])
    parser.add_argument('--backend', default='steamlink', choices=sorted(PCVR_BACKENDS))
    parser.add_argument('--file')
    parser.add_argument('--minutes', type=int, default=0)
    parser.add_argument('--virtual-controllers', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.action == 'connect':
            result = connect(args.backend, minutes=args.minutes, virtual_controllers=args.virtual_controllers,
                             say=lambda text: print(text, file=sys.stderr, flush=True))
        elif args.action == 'picture':
            result = picture(args.file or '')
        else:
            result = status() if args.action == 'status' else disconnect()
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': ' '.join(str(exc).split())[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
