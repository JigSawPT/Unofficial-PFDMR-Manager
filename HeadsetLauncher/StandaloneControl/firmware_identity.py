"""Which headset firmware a step may run on, and the identity of the headset's VR runtime service.

Importing is inert and needs no other module of this folder, so the owner (HeadsetLauncher/Mouse/owner.py)
loads this same file by path: session.py and the owner take one decision with one rule.

The VR runtime service is the Binder service yvr_runtime (interface android.os.IYvrRuntimeManager). The
keep-awake lease calls it by transaction number (14 reads the presence sensor, 13 sets it); those numbers
are compiled into /system/framework/framework.jar (the interface stub) and served by
/system/framework/services.jar (com.yvrruntime.YvrRuntimeService in system_server). The identity is the
SHA-256 of those two files, read without root by `sha256sum`. The values known for the tested firmwares
live in runtime-identities.json; an UNRECORDED entry never matches.

Command line (read only: no reservation, no change; prints the values to record for this firmware):
    python -B firmware_identity.py --action read
"""
import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
TABLE = HERE / 'runtime-identities.json'
ACK = HERE.parent / 'state/untested-firmware.json'
TESTED = ('D3_4.7.0.190', 'D3_4.7.0.191')
UNRECORDED = 'UNRECORDED'
UNREAD = 'unread'
NAMES = ('framework.jar', 'services.jar')
COMMAND = 'sha256sum ' + ' '.join('/system/framework/' + name for name in NAMES) + ' 2>&1; echo PFDM_RC=$?'
FIRMWARE_PATTERN = r'[A-Za-z0-9._-]{1,80}'
IDENTITY_PATTERN = r'framework\.jar:[0-9a-f]{64},services\.jar:[0-9a-f]{64}'
# What a step may do on a firmware outside TESTED:
#   ANY: plain Android commands only (apps, battery, Back/Home); no VR runtime contract is used.
#   ACKNOWLEDGED: VR runtime steps whose replies are checked as they run; only after the user chose
#     Continue in the launcher's firmware warning for exactly this firmware string.
#   REVIEWED: steps that call the VR runtime by transaction number ("service call yvr_runtime 13/14",
#     the keep-awake lease). After that Continue, and then: the runtime identity equals a recorded one;
#     or it differs and the user chose Continue in the second warning for exactly this firmware and
#     identity; or it cannot be read on this headset (the first warning states the risk).
ANY, ACKNOWLEDGED, REVIEWED = 'any', 'acknowledged', 'reviewed'
NOT_ACKNOWLEDGED = ('Not tested on headset firmware {0}. To try anyway, restart the Manager and choose Continue '
                    'when it warns about the firmware. Nothing was changed.')
DIFFERENT = ("The headset's VR system on firmware {0} is not the one this Manager was tested with. To try anyway, "
             'restart the Manager and choose Continue when it warns about the VR system. Nothing was changed.')
NO_ANSWER = 'The headset did not answer the VR system check. Nothing was changed.'


def parse(output):
    """The identity text from the reply to COMMAND; UNREAD when the headset answered without both hashes."""
    if not isinstance(output, str) or not re.search(r'(?m)^PFDM_RC=\d+\s*$', output):
        raise RuntimeError(NO_ANSWER)
    found = dict((name, digest) for digest, name in re.findall(
        r'(?m)^([0-9a-f]{64})\s+\*?/system/framework/(framework\.jar|services\.jar)\s*$', output))
    if set(found) != set(NAMES) or not re.search(r'(?m)^PFDM_RC=0\s*$', output):
        return UNREAD
    return ','.join(name + ':' + found[name] for name in NAMES)


def read(shell):
    """Read the identity with one shell command; shell(text) returns the command's standard output."""
    return parse(shell(COMMAND))


def known(path=None):
    """{firmware: identity text, or None while UNRECORDED} from the table; an unreadable table knows nothing."""
    try:
        firmwares = json.loads(Path(path or TABLE).read_text(encoding='utf-8-sig'))['firmwares']
        result = {}
        for firmware, entry in firmwares.items():
            text = ','.join(name + ':' + str(entry.get(name, UNRECORDED)) for name in NAMES)
            result[firmware] = text if re.fullmatch(IDENTITY_PATTERN, text) else None
        return result
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {}


def compare(identity, table=None):
    """'same' (equals a recorded identity), 'unreadable' or 'different'. An UNRECORDED entry is never 'same'."""
    if identity == UNREAD or identity is None:
        return 'unreadable'
    return 'same' if identity in [value for value in known(table).values() if value] else 'different'


def acknowledgement(path=None):
    """The user's answers saved by the launcher: firmware, and runtime_identity after the second warning."""
    try:
        saved = json.loads(Path(path or ACK).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    return {key: saved[key] for key in ('firmware', 'runtime_identity') if isinstance(saved.get(key), str) and saved[key]}


def decide(firmware, policy, read_runtime=None, ack=None, supported=TESTED, table=None):
    """(status, accepted runtime identity) when the step may run; raises a plain refusal otherwise.

    The runtime identity is read only for a REVIEWED step on an untested firmware the user accepted.
    It is UNREAD when it could not be read (option A); None when it was not needed."""
    if firmware in supported:
        return 'reviewed', None
    if not isinstance(firmware, str) or not re.fullmatch(FIRMWARE_PATTERN, firmware):
        raise RuntimeError('The headset did not report its firmware version. Nothing was changed.')
    if policy == ANY:
        return 'untested', None
    saved = acknowledgement(ack)
    if saved.get('firmware') != firmware:
        raise RuntimeError(NOT_ACKNOWLEDGED.format(firmware))
    if policy == ACKNOWLEDGED:
        return 'acknowledged', None
    if policy != REVIEWED:
        raise ValueError('Unknown firmware policy.')
    runtime = read_runtime()
    verdict = compare(runtime, table)
    if verdict == 'same':
        return 'runtime-same', runtime
    if verdict == 'unreadable':
        return 'runtime-unread', UNREAD
    if saved.get('runtime_identity') == runtime:
        return 'runtime-acknowledged', runtime
    raise RuntimeError(DIFFERENT.format(firmware))


def execute():
    from session import Session, headset_reserved
    s = Session('home')
    s.firmware_policy = ANY
    if headset_reserved(s):  # here or in another checkout of this repository
        return {'busy': True}
    identity = s.identity()
    firmware = identity['firmware']
    runtime = read(lambda command: s.shell(command, check=False, timeout=30))
    saved = acknowledgement()
    result = {'firmware': firmware, 'tested': firmware in TESTED, 'identity': runtime,
              'comparison': compare(runtime),
              'firmware_acknowledged': saved.get('firmware') == firmware,
              'runtime_acknowledged': saved.get('firmware') == firmware and saved.get('runtime_identity') == runtime}
    if runtime != UNREAD:
        # The entry to paste into runtime-identities.json for this firmware.
        result['record'] = {firmware: dict(part.split(':', 1) for part in runtime.split(','))}
    return result


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=('read',), required=True)
    parser.parse_args()
    try:
        print(json.dumps({'success': True, 'result': execute()}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
