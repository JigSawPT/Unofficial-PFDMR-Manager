"""One reading of the headset's head pose for Straighten picture, without the VR runtime's dump.

`dumpsys vrruntimeservice_native -d` is not used for this reading in live sessions.
The receipt-verified view-keeper helper has a
read-only mode (`view-keeper pose <serial>`) that asks the tracking library for the head pose and prints
"POSE pose:[x,y,z,w] flags=N", the same quaternion layout stereo_view.roll_degrees reads. Importing is inert.
"""
import hashlib
import json
import re
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
HELPER = HERE / 'build' / 'view-keeper'
RECEIPT = HERE / 'build' / 'receipt.json'
PREFIX = '/data/local/tmp/pfdm-view-pose-'   # the helper only deletes itself under /data/local/tmp/pfdm-view-


def verified_helper(helper=HELPER, receipt=RECEIPT):
    """The helper binary when its SHA-256 matches the build receipt, else None."""
    try:
        hashes = json.loads(Path(receipt).read_text(encoding='utf-8')).get('sha256') or {}
        expected = hashes.get('build\\view-keeper') or hashes.get('build/view-keeper')
        if expected and hashlib.sha256(Path(helper).read_bytes()).hexdigest() == expected:
            return Path(helper)
    except (OSError, ValueError):
        pass
    return None


def valid(reply):
    """The POSE line only when the tracking library marked the orientation valid (bit 2 of its flags); asleep it
    answers the neutral pose with flags 0, which is no reading at all."""
    match = re.search(r'(?m)^POSE (pose:\[[^\]]*\]) flags=(\d+)', reply or '')
    return match.group(0) if match and int(match.group(2)) & 2 else ''


def read(s, helper=None):
    """The helper's POSE line from the headset, or '' when it could not be read."""
    binary = helper or verified_helper()
    serial = getattr(s, 'serial', None)
    if binary is None or not serial:
        return ''
    remote = PREFIX + uuid.uuid4().hex
    try:
        s.adb_run('push', str(binary), remote, timeout=30)
        s.shell('chmod', '755', remote, timeout=8, check=False)
        return valid(s.shell(remote, 'pose', serial, timeout=8, check=False) or '')
    finally:
        # The helper deletes itself; this covers a push that never ran it.
        s.shell('rm', '-f', remote, timeout=8, check=False)
