"""Short messages inside the headset, through the headset's own notice service (com.yvr.dialogcenter).

The Manager says five things inside the headset: «Connecting to the PC…» and «Could not connect»
(steamlink.py), «Steam Link was closed… Open it again» and «The Manager cannot watch Steam Link right now» (steamlink_guard.py)
and «The session was stopped from the PC» (Mouse/owner.py). Besides these, only the battery warnings (Mouse/owner.py): at
40 % and 25 % on a computer's USB port, and at 45 % on battery alone, before the session stops at 40 %. Nothing else is sent: a new
message is added only on purpose.

A short message is a banner at the top of the Home with a title and a line of text; it closes by itself after about
three seconds (fixed by the Home: neither a duration field nor a hide request shortens it). With an immersive app in front, the Home comes forward for those seconds and the app returns by
itself. Importing is inert.
"""
import json
import re
import time

TITLE = 'PFDM Manager'
STOPPED = 'The session was stopped from the PC.'


def toast_json(text, title=TITLE):
    return json.dumps({'type': 'toast', 'pkgName': 'pt.pfdm.manager', 'priority': 3, 'iconType': 'Default',
                       'iconUrl': 'DefaultIcon', 'title': title, 'DesMessage': text}, separators=(',', ':'))


def show(device, text, title=TITLE):
    """Ask the headset to show a short message. The text is quoted for the device shell."""
    data = toast_json(text, title)
    if "'" in data:
        raise ValueError('A short message cannot contain an apostrophe.')
    return device.shell("content call --uri content://com.yvr.dialogcenter --method showToast --arg '" + data + "'")


def tell(device, text):
    """A short message that never stops the caller: returns the text shown, or None."""
    try:
        show(device, text)
        return text
    except Exception:
        return None


def battery_message(level, source, said, goes_on=False, brief=False):
    """(threshold, text) due now, or None: on a computer's USB port, and on battery alone (source None) before the session
    stops. `said` holds the thresholds already said; goes_on: the battery does not end this session (PC VR); brief: a power
    mode or the warm-up, which end by themselves in moments."""
    if level is None or level < 0:
        return None
    if source is None:
        if 40 <= level <= 45 and 45 not in said and not goes_on and not brief:
            return 45, 'Battery at ' + str(level) + ' %. The session stops at 40 %.'
        return None
    if source != 'pc':
        return None
    if level < 25 and 25 not in said:
        return 25, 'Battery at ' + str(level) + ' %. ' + ('' if goes_on else 'The session stops now. ') + 'Put the headset on its charger.'
    if level <= 40 and 40 not in said and 25 not in said:
        return 40, 'Battery at ' + str(level) + ' %. Put the headset on its charger.'
    return None


# The headset's own messages, as its notice service logs them (`logcat -v epoch -s YvrDialogServiceBinder:I`).
SAYS, ASKS = 'Headset says', 'Headset asks'
_SHOWN = re.compile(r'(?m)^\s*(\d+(?:\.\d+)?)\s+\d+\s+\d+\s+\w\s+YvrDialogServiceBinder: MSG_DEQUEUE_(TOAST|DIALOG) \w+=(\{.*\}) size=')


def headset_says(log, since):
    """The short messages and questions the headset showed after `since` (epoch seconds), oldest first, as
    (epoch, is_question, text); the Manager's own messages are left out (the person at the PC already knows them). Also returns
    the newest epoch read, for the next reading."""
    said, newest = [], since
    for m in _SHOWN.finditer(log or ''):
        when = float(m.group(1))
        if since is not None and when <= since:
            continue
        newest = when if newest is None else max(newest, when)
        try:
            data = json.loads(m.group(3))
        except ValueError:
            continue
        if data.get('pkgName') == 'pt.pfdm.manager':
            continue
        text = ' — '.join(str(data[k]).strip() for k in ('title', 'DesMessage') if str(data.get(k) or '').strip())
        if text:
            said.append((when, m.group(2) == 'DIALOG', text))
    return said, newest


def says_line(when, question, text):
    """«Headset says (12:41): …» for a short message, «Headset asks (12:41): …» for a question."""
    return '%s (%s): %s' % (ASKS if question else SAYS, time.strftime('%H:%M', time.localtime(when)), text)
