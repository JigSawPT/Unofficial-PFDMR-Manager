"""The companion functions: what the Manager looks after while it stays open; importing is inert.

The Manager can stay open beside a headset in use. These functions serve that. They are on
from the first start; the user only switches off what is not wanted:

    wifi_always      the headset's Wi-Fi is kept awake while the Manager is open (read by the launcher)
    keep_authorised  Android's 7-day expiry of this PC's authorisation is turned off (headset_options)
    wifi_reconnect   the headset is found again by itself after its Wi-Fi drops or it restarts (wifi_reconnect)
    close_to_tray    the close box leaves the Manager running as an icon next to the clock (read by the launcher)

and one that is off until chosen:

    start_in_tray    the Manager starts as that icon, without its window (read by the launcher)

steamlink_guard, the old box "Keep Steam Link from getting stuck or restarting the headset", is no longer a choice
here: its four fixes are rows of Manager functions and fixes (workarounds.py). A value still in the file
is kept as it is until workarounds.py writes it down for those four fixes and removes it.

keep_authorised and wifi_reconnect stay on the headset: they are put there the first time it answers, and the matching
..._applied records that. Every time the Manager starts, `ensure` also reads what the headset really has, because
another headset, or this one after a factory reset, has neither. (A silent Wi-Fi renewal, auto_renew_auth, was taken
out: with keep_authorised on it did nothing.)
Starting with Windows is a shortcut the launcher itself creates.
Applying a power mode again after a headset restart is asked the first time a power mode is applied, not here.

Command line (used by the launcher):
    python companion.py --action status
    python companion.py --action apply --values "{\"wifi_always\": false}"
    python companion.py --action due            (which of those are chosen and not on the headset; read only)
    python companion.py --action ensure         (put on the headset what was chosen and is not there)
    python companion.py --action seen           (the window was shown once)
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / 'state' / 'companion.json'
DEFAULTS = {
    'wifi_always': True,
    'keep_authorised': True,
    'wifi_reconnect': True,
    'close_to_tray': True,
    'start_in_tray': False,
}
NAMES = tuple(DEFAULTS)
REPLACE_WAIT = 5.0    # seconds a save waits for a program that holds the file open before it reports the failure
READ_WAIT = 2.0       # the same for a read, which falls back to the defaults only after this


from state_files import while_busy as _while_busy    # one implementation for every file the Manager keeps


UNREADABLE_TEXT = ('The Manager could not read its saved choices just now, so nothing was changed. '
                   'Try again in a moment.')


DECLINED_TEXT = ("The Manager's helper was not installed on the headset, so finding the headset again by itself is off. "
                 'You can switch it on here at any time.')


class Unreadable(OSError):
    """The file is there but Windows would not let it be read. What could not be seen is never written over, and
    never taken for the values of origin."""


def _normalised(data):
    values = {name: data[name] if type(data.get(name)) is bool else default for name, default in DEFAULTS.items()}
    return dict(
        {
            'schema': 2,
            'seen': data.get('seen') is True,
            'keep_authorised_applied': data.get('keep_authorised_applied') is True,
            'wifi_reconnect_applied': data.get('wifi_reconnect_applied') is True,
        },
        **values,
    )


def load(path=STATE):
    """What a reader sees: the values of origin when there is nothing usable. Never for a writer: see _load_to_change."""
    try:
        # A read that meets a replace in flight must not turn into "nothing saved": that would be the defaults.
        data = json.loads(_while_busy(lambda: Path(path).read_text(encoding='utf-8-sig'), READ_WAIT))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return _normalised(data)


def _load_to_change(path):
    """What a writer starts from: (data, damaged). A file that is not there is the values of origin; one whose content
    is not a JSON object is the values of origin too, and `damaged` is its text, to be kept before it is replaced; one
    that cannot be read raises Unreadable, because the next save would put values of origin over the person's choices."""
    try:
        text = _while_busy(lambda: Path(path).read_text(encoding='utf-8-sig'), READ_WAIT)
    except FileNotFoundError:
        return _normalised({}), None
    except OSError as exc:
        raise Unreadable(UNREADABLE_TEXT) from exc
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return _normalised({}), text
    return _normalised(data), None


def _keep_damaged(path, text):
    """A copy of a damaged file beside it (once per content) before it is replaced; raises when it cannot be made."""
    path = Path(path)
    for old in path.parent.glob(path.name + '.damaged-*'):
        try:
            if old.read_text(encoding='utf-8') == text:
                return
        except OSError:
            continue
    suffix = time.strftime('%Y%m%dT%H%M%S', time.gmtime()) + '-' + uuid.uuid4().hex
    with path.with_name(path.name + '.damaged-' + suffix).open('x', encoding='utf-8') as copy:
        copy.write(text)


def save(data, path=STATE):
    path = Path(path)
    data = dict(data)
    try:  # the old Steam Link box waits in the file for workarounds.py's migration
        old = json.loads(path.read_text(encoding='utf-8-sig')).get('steamlink_guard')
        if type(old) is bool:
            data.setdefault('steamlink_guard', old)
    except (OSError, ValueError, AttributeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own per process and per write: two writers never share a temporary file.
    temporary = path.with_name('%s.%d.%s.tmp' % (path.name, os.getpid(), uuid.uuid4().hex[:8]))
    try:
        temporary.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        # Another process may be reading the file right now (the launcher, status, a second writer's first read):
        # on Windows that makes the replace fail for a moment, and the choice must still be saved.
        _while_busy(lambda: os.replace(temporary, path), REPLACE_WAIT)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink()


@contextlib.contextmanager
def _locked(path, wait=5.0, stale=30.0):
    """One writer at a time for the read-again-and-save step (never held while the headset is talked to).
    A lock older than `stale` seconds belongs to a dead process and is taken over; after `wait` seconds the
    step goes ahead anyway, because losing a save is worse than a rare overlap."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + '.lock')
    deadline = time.monotonic() + wait
    held = False
    while True:
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            held = True
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > stale:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue    # it was released just now: take it
            except OSError:
                pass
        except PermissionError:
            pass    # Windows: the lock is being deleted or is held open for a moment by a scanner; wait like for a lock
        except OSError:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.02)
    try:
        yield
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


def _update(path, wanted=None, applied=None, reconnect_applied=None):
    """Read the file again under the lock, change only what this caller owns, save. Returns what was saved."""
    with _locked(path):
        data, damaged = _load_to_change(path)
        if damaged is not None:
            _keep_damaged(path, damaged)        # before it is replaced; without the copy it is not replaced
        data.update(wanted or {})
        if applied is not None:
            data['keep_authorised_applied'] = applied
        if reconnect_applied is not None:
            data['wifi_reconnect_applied'] = reconnect_applied
        save(data, path)
    return data


def status(path=STATE):
    data = load(path)
    return dict(
        {
            'seen': data['seen'],
            'keep_authorised_applied': data['keep_authorised_applied'],
            'wifi_reconnect_applied': data['wifi_reconnect_applied'],
        },
        **{name: data[name] for name in NAMES},
    )


def _headset(value):
    import headset_options
    return headset_options.execute('apply', {'keep_authorised': 1 if value else 0})


def _reconnect(value):
    import wifi_reconnect
    wifi_reconnect.execute(value)


def _look():
    """What the headset has now, read only: nothing is reserved and nothing is written."""
    import headset_options
    import wifi_reconnect
    s = wifi_reconnect.session()
    return {'keep_authorised': headset_options.keep_authorised(s) == 1, 'wifi_reconnect': wifi_reconnect.ready(s)}


def _switch_reconnect(value, reconnect, result):
    """Put the Wi-Fi return on the headset, or take it off. Returns (confirmed, declined): declined is a person who
    did not want the Manager's app on the headset, so the choice goes back to off and is not asked again."""
    try:
        (reconnect or _reconnect)(value)
        return True, False
    except InterruptedError:
        result['errors']['wifi_reconnect'] = DECLINED_TEXT
        return False, True
    except Exception as exc:
        result['errors']['wifi_reconnect'] = str(exc)[:300]
        return False, False


def _write_authorisation(data, value, headset, result):
    """Tell the headset; True when it confirmed. The wish itself is already in data."""
    try:
        reply = (headset or _headset)(value)
        if reply['values']['keep_authorised'] != (1 if value else 0):
            raise RuntimeError('The headset did not confirm the new value.')
        data['keep_authorised_applied'] = value
        return True
    except Exception as exc:
        result['errors']['keep_authorised'] = str(exc)[:300]
        return False


def apply(wanted, path=STATE, *, headset=None, reconnect=None):
    """Set the named functions to the given values. A function that is not named is left as it is.

    The headset step can fail (headset away, in use by a session): the wish is saved all the same, the reply
    says so, and `ensure` writes it later."""
    if not isinstance(wanted, dict) or any(name not in NAMES or type(value) is not bool for name, value in wanted.items()):
        raise ValueError('Companion values must be true or false for: ' + ', '.join(NAMES) + '.')
    data, _ = _load_to_change(path)        # a file that cannot be read stops here, before the headset hears anything
    result = {'changed': {}, 'errors': {}}
    for name, value in wanted.items():
        if data[name] is not value:
            result['changed'][name] = value

    def owed(name):
        # Switched off now: the headset is told even without a record here that it has it. It can come from before, for
        # example from the Manager in another folder, and a new folder has no record.
        return name in wanted and (data[name + '_applied'] is not wanted[name] or (data[name] and not wanted[name]))
    applied = None
    if owed('keep_authorised'):
        scratch = {}
        if _write_authorisation(scratch, wanted['keep_authorised'], headset, result):
            applied = scratch['keep_authorised_applied']
        elif not wanted['keep_authorised']:
            applied = True                 # it may still be there: `ensure` takes it off later
    reconnected = None
    if owed('wifi_reconnect'):
        confirmed, declined = _switch_reconnect(wanted['wifi_reconnect'], reconnect, result)
        if confirmed:
            reconnected = wanted['wifi_reconnect']
        elif not wanted['wifi_reconnect']:
            reconnected = True
        if declined:
            wanted = dict(wanted, wifi_reconnect=False)
    data = _update(path, wanted, applied, reconnected)
    result['status'] = {name: data[name] for name in NAMES}
    return result


def _there(data, look):
    """What the headset has of the two functions that stay there. `look` reads it now; without it the record of what was
    confirmed decides, as it does for one that is switched off (that is only taken off a headset it was put on)."""
    there = {name: data[name + '_applied'] for name in ('keep_authorised', 'wifi_reconnect')}
    if look and (data['keep_authorised'] or data['wifi_reconnect']):
        now = look()
        for name in there:
            if data[name]:
                there[name] = now[name]
    return there


def due(path=STATE, *, look=None):
    """Which of the two are not on the headset as chosen. Read only."""
    data, _ = _load_to_change(path)
    return {'due': [name for name, value in _there(data, look).items() if data[name] is not value]}


def ensure(path=STATE, *, headset=None, reconnect=None, look=None):
    """Put on the headset what was chosen for the two functions that stay there, on or off, when it is not there yet."""
    data, _ = _load_to_change(path)        # the values of origin must not decide what the headset is told
    result = {'changed': {}, 'errors': {}}
    there = _there(data, look)
    if data['keep_authorised'] is not there['keep_authorised']:
        wish = data['keep_authorised']
        scratch = {}
        if _write_authorisation(scratch, wish, headset, result):
            result['changed']['keep_authorised'] = wish
            # Only what the headset confirmed is written; a choice saved meanwhile (the window's Apply) stays.
            _update(path, applied=scratch['keep_authorised_applied'])
    if data['wifi_reconnect'] is not there['wifi_reconnect']:      # last: it may have a question for the person
        wish = data['wifi_reconnect']
        confirmed, declined = _switch_reconnect(wish, reconnect, result)
        if confirmed:
            result['changed']['wifi_reconnect'] = wish
            _update(path, reconnect_applied=wish)
        elif declined:
            _update(path, {'wifi_reconnect': False})
    return result


def record_confirmed(value, path=None):
    """The person changed 'Keep this PC allowed' in Headset settings and the headset read the new value back: write that
    choice and its confirmation here, so the other box and the matching fix show what the headset has, and nothing is owed.
    Only this key; and the headset is told nothing."""
    if path is None:
        import state_files
        path = state_files.path('companion.json') if state_files.under_tests() else STATE
    _update(path, {'keep_authorised': bool(value)}, bool(value))


def seen(path=STATE):
    _update(path, {'seen': True})
    return {'seen': True}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        description=(
            'Manage Manager always-on companion settings (one JSON line reply).\n\n'
            'Accepted boolean keys for --action apply --values JSON:\n'
            '  wifi_always      Keep headset Wi-Fi in low-latency mode while Manager is open\n'
            '  keep_authorised  Disable Android 7-day ADB authorisation expiry on the headset\n'
            '  wifi_reconnect   Find the headset again by itself after its Wi-Fi drops or it restarts\n'
            '  close_to_tray    Keep Manager running in the system tray when closing its window\n'
            '  start_in_tray    Start Manager directly in the system tray\n\n'
            'Example:\n'
            '  python companion.py --action status\n'
            '  python companion.py --action apply --values \'{"wifi_always": true, "close_to_tray": true}\''
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--action', required=True, choices=['status', 'apply', 'due', 'ensure', 'seen'],
                        help='status: read settings; apply: update booleans in --values; due: what was chosen and is not on the headset, read only; ensure: put it there; seen: mark intro shown.')
    parser.add_argument('--values', help='JSON object of boolean companion settings (required for --action apply).')
    args = parser.parse_args(argv)
    try:
        if args.action == 'status':
            result = status()
        elif args.action == 'ensure':
            result = ensure(look=_look)
        elif args.action == 'due':
            result = due(look=_look)
        elif args.action == 'seen':
            result = seen()
        else:
            result = apply(json.loads(args.values) if args.values else None)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
