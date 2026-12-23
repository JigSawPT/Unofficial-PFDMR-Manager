"""The Manager's own headset helper (pt.pfdm.standaloneinput, README "Good to know") also declares the eye, face and
hand permissions Steam Link asks for, so Steam Link's permission request never opens over VR.

Why: Steam Link asks at every start for com.oculus.*, com.picovr.* and android.permission.* eye, face and hand
tracking. Dream OS D3_4.7.0.191 does not define them, so they can never be granted and the request opens every time;
the system closes it within two seconds, and that pause and return made a reconnection to the same SteamVR
restart the headset. Measured on the headset:
- Android accepts all nine declarations, the android.permission.* ones included, in the helper as in a package alone;
- a Steam Link already installed does not get them when they appear: it must be installed again over itself (same
  file, its data and its other permissions kept); a Steam Link installed or updated afterwards gets them at install
  (5002532 -> 5002627 after the helper: 9 granted at once);
- with them: no request in 18 starts, and 10 of 10 reconnections to the same SteamVR without a video firmware failure,
  on Steam Link 5002532 and 5002627;
- the helper with the declarations keeps the same native library (byte for byte) and its one activity;
- the helper put back without them (or a package removed) takes them away, and the request opens again.

The helper's HostManifest.xml declares them; ensure_for_steam_link offers the helper in Steam Link's own words before
PC VR Direct opens it, and the fix has its switch (workarounds.py, steamlink_tracking_permissions). The proof package
alone stays in apk/tracking-permissions/. Importing is inert.
"""
import re
from pathlib import Path

HELPER = 'pt.pfdm.standaloneinput'
STEAM_LINK = 'com.valvesoftware.steamlinkvr'
FOLDER = Path(__file__).resolve().parent / 'apk' / 'tracking-permissions'
PERMISSIONS = (
    'com.oculus.permission.EYE_TRACKING', 'com.oculus.permission.FACE_TRACKING', 'com.oculus.permission.HAND_TRACKING',
    'com.picovr.permission.EYE_TRACKING', 'com.picovr.permission.FACE_TRACKING', 'com.picovr.permission.HAND_TRACKING',
    'android.permission.EYE_TRACKING_FINE', 'android.permission.FACE_TRACKING', 'android.permission.HAND_TRACKING',
)


def granted(dump):
    """The PERMISSIONS that `dumpsys package com.valvesoftware.steamlinkvr` shows as granted."""
    return [name for name in PERMISSIONS
            if re.search(r'(?m)^\s+' + re.escape(name) + r': granted=true\b', dump or '')]


def declared(dump):
    """The PERMISSIONS that `dumpsys package pt.pfdm.standaloneinput` lists under its declared permissions."""
    block = (dump or '').split('declared permissions:', 1)
    if len(block) < 2:
        return []
    lines = re.match(r'((?:\n\s+[\w.]+: prot=\w+)*)', block[1])
    return [name for name in PERMISSIONS if re.search(r'\n\s+' + re.escape(name) + r': prot=normal\b', lines[1])]


def status(shell):
    """{'declared': what the helper declares of PERMISSIONS, 'granted': what Steam Link has, 'steam_link': installed}."""
    helper = shell('dumpsys', 'package', HELPER, timeout=8) or ''
    dump = shell('dumpsys', 'package', STEAM_LINK, timeout=8) or ''
    return {'declared': declared(helper), 'steam_link': 'versionCode=' in dump, 'granted': granted(dump)}


def steam_link_path(shell):
    """The installed Steam Link file on the headset (base.apk), or None."""
    reply = shell('pm', 'path', STEAM_LINK, check=False) or ''
    paths = [line[len('package:'):].strip() for line in reply.splitlines() if line.startswith('package:')]
    return paths[0] if len(paths) == 1 and paths[0].endswith('/base.apk') else None


def grant_to_steam_link(shell):
    """After a helper that declares PERMISSIONS is installed: install Steam Link again over itself from its own file on
    the headset (its data and other permissions stay), so Android grants them. Returns the status afterwards; nothing is
    installed when the helper does not declare them or Steam Link already has them."""
    before = status(shell)
    if not before['steam_link']:
        raise RuntimeError('Steam Link is not installed on the headset. Nothing was changed.')
    if len(before['declared']) < len(PERMISSIONS) or len(before['granted']) == len(PERMISSIONS):
        return before
    path = steam_link_path(shell)
    if path is None:
        raise RuntimeError('Could not find Steam Link\'s file on the headset to install it again.')
    reply = shell('pm', 'install', '-r', path, timeout=120, check=False)
    if 'Success' not in (reply or ''):
        raise RuntimeError('Steam Link was not installed again: ' + (reply or '')[:200])
    return status(shell)


def ensure_for_steam_link(session):
    """Before PC VR Direct opens Steam Link: when steamlink_tracking_permissions is on, make sure the helper
    declares the permissions (offering it in Steam Link's words when it does not: helper_install.ensure_helper, the
    window's Continue / Back) and that Steam Link has them (grant_to_steam_link). Never stops the connection: the answer
    says what happened ('switched off', 'granted', 'declined', 'not declared', 'failed: ...')."""
    import helper_install
    from workarounds import enabled
    if not enabled('steamlink_tracking_permissions'):
        return {'state': 'switched off'}
    try:
        if len(status(session.shell)['declared']) < len(PERMISSIONS):
            try:
                helper_install.ensure_helper(session, reason='steamlink')
            except InterruptedError:
                return {'state': 'declined'}
        after = grant_to_steam_link(session.shell)
        if len(after['declared']) < len(PERMISSIONS):
            return {'state': 'not declared', 'declared': len(after['declared'])}
        return {'state': 'granted' if len(after['granted']) == len(PERMISSIONS) else 'failed: not granted',
                'granted': len(after['granted'])}
    except Exception as error:
        return {'state': 'failed: ' + str(error)[:200]}
