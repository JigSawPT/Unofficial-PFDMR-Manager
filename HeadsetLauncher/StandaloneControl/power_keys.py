"""Send the headset's wake and sleep keys and keep one line per key in a small journal; importing is inert.

Each KEYCODE_WAKEUP or KEYCODE_SLEEP the Manager sends is written to HeadsetLauncher/state/headset-power-keys.jsonl:
time, key, origin, reason, serial, boot and the result (accepted, failed or no reply). When the headset wakes or
sleeps by surprise, the journal says whether the Manager asked for it.

The journal never holds back a key: the key is sent first, the line is
written after it, and any problem with the journal (a missing folder, a locked or full file, anything else) only
loses the line. Callers import this module inside a try and send the key themselves when it is missing.
No lock: one short line per write, and the file is capped at MAX_BYTES with one older copy kept.
Bench tools that send keys outside the Manager do not write here.
"""
from datetime import datetime, timezone
import json
import os
import subprocess
import time

NAME = 'headset-power-keys.jsonl'
MAX_BYTES = 256 * 1024
POWER_KEYS = frozenset(('KEYCODE_WAKEUP', 'KEYCODE_SLEEP'))


def journal():
    import state_files
    return state_files.path(NAME)


def record(row):
    """Append one line; never raises."""
    try:
        path = journal()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.stat().st_size >= MAX_BYTES:
                os.replace(path, path.with_name(NAME + '.1'))
        except OSError:
            pass  # Missing, or open in another process: rotate next time.
        with open(path, 'ab') as stream:
            stream.write((json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8'))
    except Exception:
        pass


def send(shell, key, *, origin, reason, serial=None, boot=None, **options):
    """shell('input', 'keyevent', key, **options), then one journal line. Its reply and its errors are the caller's."""
    if key not in POWER_KEYS:
        raise ValueError('Expected an Android wake or sleep key.')
    sent = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
    started = time.monotonic()
    result, error = 'accepted', None
    try:
        return shell('input', 'keyevent', key, **options)
    except subprocess.TimeoutExpired as exc:
        result, error = 'no reply', str(exc)
        raise
    except BaseException as exc:
        result, error = 'failed', repr(exc)
        raise
    finally:
        row = {'utc': sent, 'key': key, 'origin': origin, 'reason': reason,
               'serial': None if serial is None else str(serial), 'boot': None if boot is None else str(boot),
               'result': result, 'seconds': round(time.monotonic() - started, 3), 'pid': os.getpid()}
        if error:
            row['error'] = error[:300]
        record(row)
