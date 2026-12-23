"""Open or close the headset's own Settings panel from the PC.

Settings is a panel of the headset's Home, not an Android activity: Home opens and closes it when asked with its
widget broadcast. It also appears on top of a running VR app or game. Nothing inside Settings is read or changed.
Checked on firmware D3_4.7.0.191 (opened and closed in Home, seen in the picture).
"""
import json

HOME = 'com.yvr.spatialhome'
SETTINGS = 'com.yvr.settings'
ACTIONS = {'open': HOME + '.action.OPEN_WIDGET', 'close': HOME + '.action.CLOSE_WIDGET'}


def command(action):
    """The `adb shell` arguments for 'open' or 'close'."""
    if action not in ACTIONS and action != 'grid':
        raise ValueError('Unknown Home panel request.')
    package = 'com.yvr.homeview' if action == 'grid' else SETTINGS
    payload = json.dumps({'packageName': package, 'uri': ''}, separators=(',', ':'))
    code = ACTIONS['open' if action == 'grid' else action]
    return ('am', 'broadcast', '-a', code, '-p', HOME, '--es', 'result', "'" + payload + "'")


def send(shell, action):
    """Ask Home to show the grid or open or close Settings. `shell` is a session's shell method. Raises when Home did not take it."""
    reply = shell(*command(action))
    if 'Broadcast completed: result=0' not in reply:
        raise RuntimeError('The headset did not accept the request: ' + ' '.join(reply.split())[-160:])
    return reply
