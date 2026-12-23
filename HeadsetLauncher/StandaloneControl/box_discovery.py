"""Temporarily suspend Dream Box discovery for a session that explicitly requests it."""
import json
from pathlib import Path
import re
import subprocess
import sys

PACKAGE = 'com.yvr.boxmanager'
OP = 'NEARBY_WIFI_DEVICES'
STATE = Path(__file__).resolve().parents[1] / 'state'
JOURNAL = STATE / 'box-discovery-restore.json'


def exclusive(path):
    """A killed worker releases this Windows file lock automatically."""
    import msvcrt
    stream = path.open('a+b')
    try:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        stream.close()
        raise RuntimeError('Box discovery is already managed by a session.')
    return stream


def package_uid(s):
    listing = s.shell('cmd', 'package', 'list', 'packages', '-U', '--user', '0', PACKAGE)
    match = re.fullmatch(r'package:' + re.escape(PACKAGE) + r' uid:(\d+)', listing.strip())
    if not match:
        raise RuntimeError('The Dream Box package identity is unavailable.')
    uid = match[1]
    if s.shell('cmd', 'package', 'list', 'packages', '--uid', uid).strip() != listing.strip():
        raise RuntimeError('Dream Box shares its Android identity with another package.')
    return uid


def mode(s, uid):
    text = s.shell('cmd', 'appops', 'get', uid, OP)
    if text.split() == ['No', 'operations.', 'Default', 'mode:', 'allow']:
        return 'implicit-allow'
    match = re.fullmatch(r'Uid mode:\s*' + OP + r':\s*(allow|ignore|default|deny|foreground)', text.strip())
    if not match:
        raise RuntimeError('The original Dream Box permission could not be identified.')
    return match[1]


def restore(s, journal=JOURNAL):
    if not journal.exists():
        return 'No pending change.'
    record = json.loads(journal.read_text(encoding='utf-8'))
    uid = package_uid(s)
    if s.identity()['serial'] != record['serial'] or uid != record['uid']:
        raise RuntimeError('The saved box discovery change belongs to another headset or package.')
    current = mode(s, uid)
    original = record['original']
    if original != 'implicit-allow':
        raise ValueError('Unrecognized box discovery restoration record.')
    if current == 'ignore':
        # On this firmware, setting allow removes the UID override and returns "No operations".
        s.shell('cmd', 'appops', 'set', uid, OP, 'allow')
    if mode(s, uid) != original:
        raise RuntimeError('The original Dream Box permission was not confirmed. Recovery is still pending.')
    journal.unlink()
    return 'Original Dream Box permission confirmed.'


def hold(s, input_stream, output, journal=JOURNAL):
    restore(s, journal)
    identity = s.identity()
    uid = package_uid(s)
    prior = mode(s, uid)
    if prior != 'implicit-allow':
        raise RuntimeError('Dream Box already has an explicit permission choice. It was preserved.')
    tmp = journal.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(serial=identity['serial'], uid=uid, original=prior)), encoding='utf-8')
    tmp.replace(journal)
    try:
        s.shell('cmd', 'appops', 'set', uid, OP, 'ignore')
        if mode(s, uid) != 'ignore':
            raise RuntimeError('Dream Box discovery suppression was not confirmed.')
        print('HELD', file=output, flush=True)
        input_stream.read()
    finally:
        restore(s, journal)


class BoxDiscovery:
    def __init__(self, process, session):
        self.process = process
        self.session = session

    def stop(self):
        self.process.stdin.close()
        exited = self.process.wait(timeout=30)
        if exited and JOURNAL.exists():
            recover(self.session)
        return not JOURNAL.exists()


def start_if_requested(s):
    from advanced_cli import remembered
    if not remembered().get('pause_box_discovery'):
        if JOURNAL.exists():
            recover(s)
        return None
    from session import NO_WINDOW
    process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--hold', s.endpoint, s.serial],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding='utf-8', errors='replace', creationflags=NO_WINDOW)
    holder = BoxDiscovery(process, s)
    response = process.stdout.readline().strip()
    if response != 'HELD':
        holder.stop()
        raise RuntimeError(response or 'Dream Box discovery could not be paused.')
    return holder


def recover(s):
    if not JOURNAL.exists():
        return 'No pending change.'
    with exclusive(STATE / 'box-discovery.lock'):
        return restore(s)


if __name__ == '__main__':
    from session import Session
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        session = Session('home', endpoint=sys.argv[2], serial=sys.argv[3])
        session.transport_resolved = True  # Parent already resolved the selected USB or Wi-Fi transport.
        session.identity()
        if sys.argv[1] == '--mirror':
            from advanced_cli import remembered
            from wifi_latency import ensure
            preferences = remembered()
            box = start_if_requested(session)
            radio = None
            try:
                if preferences['wifi'] != 'normal':
                    radio = ensure(session)
                    if not radio.held:
                        raise RuntimeError('The mirror Wi-Fi request was not confirmed.')
                print('READY', flush=True)
                sys.stdin.read()
            finally:
                try:
                    if radio and not radio.stop():
                        raise RuntimeError('The mirror Wi-Fi request was not released.')
                finally:
                    if box and not box.stop():
                        raise RuntimeError('Dream Box discovery was not restored.')
        else:
            with exclusive(STATE / 'box-discovery.lock'):
                hold(session, sys.stdin, sys.stdout)
    except Exception as exc:
        print(str(exc), flush=True)
        raise SystemExit(1)
