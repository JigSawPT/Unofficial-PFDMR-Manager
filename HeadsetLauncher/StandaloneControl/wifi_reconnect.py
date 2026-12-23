"""Finding the headset again after its Wi-Fi dropped or it restarted; importing is inert.

Android turns wireless debugging off every time the headset leaves a Wi-Fi network and every time it restarts, so the PC
then has nothing to connect to until somebody turns it on in the headset. The Manager's own app on the headset
(pt.pfdm.standaloneinput, WifiReturnService) turns it on again, only on the Wi-Fi networks where this Manager already
reached the headset.

Switched on, this gives that app the one permission it needs (WRITE_SECURE_SETTINGS), tells it which network this is and
starts it; from then on it also starts by itself with the headset. Switched off, the app forgets the networks, stops and
loses the permission. The app itself is installed only after the person said yes (helper_install.py).
"""
import re
import time

PACKAGE = 'pt.pfdm.standaloneinput'
SERVICE = PACKAGE + '/.WifiReturnService'
ADDRESS = 'content://' + PACKAGE + '.wifi'
PERMISSION = 'android.permission.WRITE_SECURE_SETTINGS'
VERSION = 3           # the first version of the app that has this service
NOT_CONFIRMED = 'The headset did not confirm this change. Keep it on and connected, and try again.'


def app_version(s):
    """The version of the Manager's app on the headset, or None when it is not there."""
    text = s.shell('pm', 'list', 'packages', '--user', '0', '--show-versioncode', PACKAGE, check=False) or ''
    found = re.search(r'(?m)^package:' + re.escape(PACKAGE) + r'\s+versionCode:(\d+)\s*$', text)
    return int(found[1]) if found else None


def ask(s, method):
    """One question to the app (status, learn or forget), or None when it did not answer. Asking also starts its
    process, without which this headset refuses to start its service."""
    text = s.shell('content', 'call', '--uri', ADDRESS, '--method', method, check=False) or ''
    found = re.search(r'Bundle\[\{([^}]*)\}\]', text)
    if not found:
        return None
    values = dict(part.strip().split('=', 1) for part in found[1].split(',') if '=' in part)
    return {name: values.get(name) == 'true' for name in ('allowed', 'watching', 'on_wifi', 'known')}


def over_wifi(s):
    from transport import resolved_connection_mode
    return resolved_connection_mode(s) == 'WiFi'


def complete(reply, wifi):
    """The app looks after the Wi-Fi and, when the PC is on it now, knows this network."""
    return bool(reply and reply['allowed'] and reply['watching'] and (reply['known'] or not wifi))


def ready(s):
    """Read only: nothing is missing on the headset."""
    return (app_version(s) or 0) >= VERSION and complete(ask(s, 'status'), over_wifi(s))


def switch(s, on, *, confirm=None, sleep=time.sleep):
    if on:
        if (app_version(s) or 0) < VERSION:
            from helper_install import ensure_helper
            ensure_helper(s, confirm=confirm, reason='wifi')
        s.shell('pm', 'grant', PACKAGE, PERMISSION)
        wifi = over_wifi(s)
        ask(s, 'learn' if wifi else 'status')
        s.shell('am', 'start-foreground-service', '-n', SERVICE)
        for _ in range(10):
            if complete(ask(s, 'status'), wifi):
                return
            sleep(.5)
        raise RuntimeError(NOT_CONFIRMED)
    if app_version(s) is None:
        return                       # no app, so nothing of this is left on the headset
    ask(s, 'forget')
    s.shell('am', 'stopservice', '-n', SERVICE, check=False)
    s.shell('pm', 'revoke', PACKAGE, PERMISSION)
    reply = ask(s, 'status')
    if reply and reply['allowed']:
        raise RuntimeError(NOT_CONFIRMED)


def session():
    """A short connection to the headset; nothing here depends on its firmware version."""
    from session import ANY, Session
    s = Session('home', bridge=False)
    s.firmware_policy = ANY
    s.identity()
    return s


def execute(on):
    """Switch it on or off in the headset, with the same mutex and reservation as any other change."""
    from extreme_savings import writing
    s = session()
    with writing(s, 'Wireless debugging after a Wi-Fi drop: ' + ('on' if on else 'off')):
        switch(s, on)
