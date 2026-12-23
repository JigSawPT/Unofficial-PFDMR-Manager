"""The file extreme saving keeps on this PC; importing is inert.

HeadsetLauncher/state/extreme-savings.json says what the layer changed on the headset, what each value was before, and
which changes were confirmed by reading them back. It is written, by an atomic swap, before the first change on the
headset. Only a confirmed value can be put back by a restoration; a failed reading never deletes a key.

Kept apart from extreme_savings.py so that session.py can read it without importing the layer.
"""
import json
import os
import uuid
from pathlib import Path

import state_files

NAME = 'extreme-savings.json'
SAMPLES = 'extreme-savings-samples.json'
STOP = 'extreme-savings.stop'      # the Manager's second click on X while the limits are being put back

BRIGHTNESS_KEY, BRIGHTNESS = 'screen_brightness', '15'
HANDS_KEY, HANDS = 'xr_tracking_hand_enabled', '0'
IMMERSION_KEY, IMMERSION = 'SpatialHome_ImmersiveLeve', 2
CPU_KHZ, GPU_HZ = 960000, 350000000
KEYS = ('brightness', 'hands', 'cpu', 'gpu', 'immersion')


def path():
    return state_files.path(NAME)


def load(file=None):
    """The state, or None when there is none (or it cannot be read: it is then left where it is)."""
    try:
        # A read that meets a swap in flight waits a moment: "no state" would make the layer enter again over its own values.
        data = json.loads(state_files.read_text(Path(file or path()), 'utf-8-sig'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get('schema') == 1 else None


def save(state, file=None):
    file = Path(file or path())
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(file.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(state, indent=2) + '\n', encoding='utf-8')
        state_files.replace(temporary, file)    # waits while another program holds the file open
    finally:
        temporary.unlink(missing_ok=True)


def drop(file=None):
    Path(file or path()).unlink(missing_ok=True)


def hands_for_session(live):
    """The hand preference a control session puts back at its end. A session that starts with the file open reads
    hands at 0 (ours); it puts back the value the file saved, not that 0."""
    state = load()
    if state and live == HANDS and 'hands' in (state.get('confirmed') or []):
        saved = (state.get('before') or {}).get('hands')
        if saved in ('0', '1'):
            return saved
    return live
