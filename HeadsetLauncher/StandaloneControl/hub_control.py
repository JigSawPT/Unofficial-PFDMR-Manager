"""Install the PFDM Manager app in the headset (pt.pfdm.hub) and start its shell-user helper; importing is inert.

    python hub_control.py --action status    read only: installed? version? helper running?
    python hub_control.py --action install   install or update the app and copy the helper (no setting changed)
    python hub_control.py --action start     start the helper (after each headset restart)
    python hub_control.py --action stop      stop the helper; Fast Wi-Fi it held ends with it
    python hub_control.py --action ensure    start the helper when the app is installed and the helper is not running
                                             (the Manager runs this while it is open; nothing when the app is absent)
    python hub_control.py --action remove    stop the helper, uninstall the app and delete the helper's files
    python hub_control.py --action reopen --value on|off   reopen the app after a VR game (default on)

The helper (HeadsetLauncher/Hub/shell) runs as the shell user, answers only the app's
UID and only a closed list of operations. Install, start and stop take the headset reservation for their few
seconds and refuse when another job holds it. Prints one JSON line {"success": ..., "result" | "error": ...}.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

from session import Session, write_reservation, utc, headset_reserved

HERE = Path(__file__).resolve().parent
HUB = HERE.parent / 'Hub' / 'build'
APK = HUB / 'pfdm-hub.apk'
JAR = HUB / 'pfdm-hub-shell.jar'
PACKAGE = 'pt.pfdm.hub'
REMOTE_JAR = '/data/local/tmp/pfdm-hub-shell.jar'
# Level headset view uses the Manager's own view-keeper (the program its sessions start), checked by the Manager's
# build receipt; the helper runs fresh copies of this master copy (the program deletes its own file when it ends).
VIEW_KEEPER = HERE / 'build' / 'view-keeper'
REMOTE_VIEW_KEEPER = '/data/local/tmp/pfdm-hub-view-keeper'
REMOTE_LOG = '/data/local/tmp/pfdm-hub-shell.log'
# The secret both sides prove: the helper's copy is readable by the shell user only;
# the app keeps its copy in its private preferences, set through its SecretProvider, which only holders of
# android.permission.DUMP (the shell user, the system) may write. A file under Android/data was tried first: on the
# headset the folder ended up owned by the shell user and the app could not read it.
REMOTE_TOKEN = '/data/local/tmp/pfdm-hub-token'
# The fingerprint of the secret the RUNNING helper holds ("check=" and 16 hex digits of its SHA-256, Ops.READY_FILE): the helper
# reads the token file once, so the file alone cannot say what it holds.
REMOTE_READY = '/data/local/tmp/pfdm-hub-ready'
# The reservation is a file on each PC and cannot see another PC's Manager: one lock directory in the headset (mkdir is atomic),
# taken for the few seconds of an install, start, stop, remove or repair.
LOCK_DIR = '/data/local/tmp/pfdm-hub-lock'
LOCK_MAX_AGE_SECONDS = 180      # an older lock belongs to a PC that went away
SECRET_URI = 'content://' + PACKAGE + '.secret'
VIEW_COPIES = '/data/local/tmp/pfdm-view-hub-'
CLASS = 'pt.pfdm.hub.shell.HubShell'
# A pattern that matches the helper's command line but not the shell running pgrep (pkill -f would otherwise match itself).
PATTERN = "'pt[.]pfdm[.]hub[.]shell[.]HubShell'"
SOCKET = '@pfdm.hub.v1'
# "Reopen this app after a VR game": one choice, kept in the headset, read by the helper at each use and
# written by the app (through the helper) or by the Manager here. Only "off" turns it off.
REMOTE_REOPEN = '/data/local/tmp/pfdm-hub-reopen.conf'
REMOTE_LEVEL = '/data/local/tmp/pfdm-hub-level.conf'
REMOTE_TRACKING_MARK = '/data/local/tmp/pfdm-hub-tracking.mark'     # while the helper's Fix tracking has it off (TrackingFix.java)
REMOTE_WIFI = '/data/local/tmp/pfdm-hub-wifi.conf'
# Steam Link opened from the app goes the Manager's guarded way, keeper included. The
# helper runs the Manager's own keeper script (steamlink_guard.keeper_script), written here for the process id
# KEEPER_SENTINEL; the helper puts the real process id in its place (SteamLinkRules.keeperScript). A Manager without
# a keeper leaves no script, and the helper then says keeper=absent.
REMOTE_KEEPER = '/data/local/tmp/pfdm-hub-steamlink-keeper.sh'
REMOTE_PRESENCE_HOLD = '/data/local/tmp/pfdm-hub-presence-hold.sh'
KEEPER_SENTINEL = '999999999'
KEEPER_OWNER = 'hub'  # steamlink_guard.keeper_mark: pfdm-steamlink-keeper-hub-<pid> (SteamLinkRules.KEEPER_OWNER)
# The switches for the fixes the helper does for Steam Link.
# Written at every start; without workarounds.py no file is left and the helper keeps the four on (and F07d fail-closed off).
REMOTE_FIXES = '/data/local/tmp/pfdm-hub-fixes.conf'
HELPER_FIXES = ('steamlink_answer_permissions', 'steamlink_move_task', 'steamlink_close_permission_request', 'steamlink_keeper', 'steamlink_presence_hold')
# Not read by the helper: it decides which keeper script is left for it (keeper_template). A change of either kind reaches
# the helper through refresh_fixes (workarounds.after_change).
SCRIPT_FIXES = ('steamlink_keeper_hold',)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def receipt():
    data = json.loads((HUB / 'receipt.json').read_text(encoding='utf-8'))
    for name, path in (('build/pfdm-hub.apk', APK), ('build/pfdm-hub-shell.jar', JAR)):
        if sha256(path) != data['outputs_sha256'][name]:
            raise RuntimeError('The app in HeadsetLauncher/Hub/build does not match its build receipt; rebuild it.')
    return data


def view_keeper_hash():
    data = json.loads((HERE / 'build' / 'receipt.json').read_text(encoding='utf-8'))
    expected = data['sha256'].get('build\\view-keeper') or data['sha256'].get('build/view-keeper')
    if not expected or sha256(VIEW_KEEPER) != expected:
        raise RuntimeError('The view-keeper does not match the Manager build receipt; rebuild the Manager helpers.')
    return expected


def keeper_template():
    """The Manager's Steam Link keeper script for KEEPER_SENTINEL, owned by the helper ('hub': the Manager's pkill of its
    own keepers, owner 'guard' or 'pcvr', never ends it, nor it theirs), or None when this Manager has no keeper."""
    import steamlink_guard
    make = getattr(steamlink_guard, 'keeper_script', None)
    if make is None:
        return None
    mode = getattr(steamlink_guard, 'MODE_CLOSE', 'close')
    try:
        import workarounds
        if workarounds.enabled('steamlink_keeper_hold'):
            mode = getattr(steamlink_guard, 'MODE_HOLD', mode)
    except ImportError:
        pass
    try:
        try:
            script = make(KEEPER_SENTINEL, owner=KEEPER_OWNER, mode=mode).strip()
        except TypeError:       # a keeper without the hold mode
            script = make(KEEPER_SENTINEL, owner=KEEPER_OWNER).strip()
    except (TypeError, ValueError):
        return None
    if not script.startswith('p=' + KEEPER_SENTINEL + '; t=pfdm-steamlink-keeper-' + KEEPER_OWNER + '-' + KEEPER_SENTINEL + ';'):
        raise RuntimeError('The Steam Link keeper changed shape; the headset app helper needs an update.')
    return script + '\n'


def put_keeper(s):
    """Leave the Manager's keeper script for the helper (or remove an old one when this Manager has none)."""
    script = keeper_template()
    if script is None:
        s.shell('rm', '-f', REMOTE_KEEPER, check=False, timeout=5)
        return None
    import tempfile
    with tempfile.TemporaryDirectory(prefix='pfdm-hub-') as work:
        local = Path(work) / 'keeper.sh'
        local.write_bytes(script.encode('ascii'))
        s.adb_run('push', str(local), REMOTE_KEEPER, timeout=30)
    expected = hashlib.sha256(script.encode('ascii')).hexdigest()
    if remote_hash(s, REMOTE_KEEPER) != expected:
        raise RuntimeError('The Steam Link keeper copied to the headset does not match the Manager.')
    return REMOTE_KEEPER


def presence_hold_template():
    """The Manager's F07d presence hold script (presence_hold.SCRIPT), or None when unavailable."""
    try:
        import presence_hold
    except ImportError:
        return None
    script = getattr(presence_hold, 'SCRIPT', None)
    if not isinstance(script, str) or 'PFDM_HOLD_READY' not in script:
        return None
    return script.replace('\r\n', '\n')


def put_presence_hold(s):
    """Leave the Manager's F07d presence hold script for the helper (or remove an old one when unavailable)."""
    script = presence_hold_template()
    if script is None:
        s.shell('rm', '-f', REMOTE_PRESENCE_HOLD, check=False, timeout=5)
        return None
    import tempfile
    with tempfile.TemporaryDirectory(prefix='pfdm-hub-') as work:
        local = Path(work) / 'presence-hold.sh'
        local.write_bytes(script.encode('ascii'))
        s.adb_run('push', str(local), REMOTE_PRESENCE_HOLD, timeout=30)
    expected = hashlib.sha256(script.encode('ascii')).hexdigest()
    if remote_hash(s, REMOTE_PRESENCE_HOLD) != expected:
        raise RuntimeError('The Steam Link presence hold script copied to the headset does not match the Manager.')
    return REMOTE_PRESENCE_HOLD


def fix_choices():
    """{name: on} for HELPER_FIXES from workarounds.enabled, or None while this Manager has no workarounds.py."""
    try:
        import workarounds
    except ImportError:
        return None
    return {name: bool(workarounds.enabled(name)) for name in HELPER_FIXES if name in getattr(workarounds, 'BY_NAME', {})}


def put_fixes(s):
    choices = fix_choices()
    if choices is None:
        s.shell('rm', '-f', REMOTE_FIXES, check=False, timeout=5)
        return None
    text = ''.join('%s=%s\n' % (name, 'on' if on else 'off') for name, on in sorted(choices.items()))
    s.shell("printf '" + text.replace('\n', '\\n') + "' > " + REMOTE_FIXES, timeout=5)  # fixed names, on/off only
    if choices.get('steamlink_keeper') is False:
        # The helper will no longer start a keeper. End one already waiting for an event too.
        from steamlink_guard import end_old_keepers
        end_old_keepers(s.shell, KEEPER_OWNER)
    return choices


def send_fixes(s):
    # The caller holds the headset, either for this write or for its own Steam Link connection.
    return {'refreshed': True, 'fixes': put_fixes(s), 'steamlink_keeper': put_keeper(s),
            'steamlink_presence_hold': put_presence_hold(s)}


# ----- "Level headset view": one choice for the Manager on the PC and for the app in the headset -----
# The file in the headset (REMOTE_LEVEL, "off 0.0" or "fixed 1.5") is the choice: the app writes it through the helper, whose LevelKeeper reads it
# again every two seconds; the Manager writes it when the person changes the level on the PC and reads it when it connects, so its window shows
# what the headset has. The last change wins. The PC keeps what the two last agreed on (LEVEL_SYNCED), which tells which side changed since.
LEVEL_SYNCED = 'hub-level-synced.json'


def level_canon(mode, degrees):
    """'off', or '<fixed|follow_head> <degrees, one decimal>': what the two sides compare. None when it is not a choice."""
    if mode == 'off':
        return 'off'
    if mode not in ('fixed', 'follow_head'):
        return None
    import session_options
    snapped = session_options.snap_level_degrees(degrees)
    return None if snapped is None else '%s %.1f' % (mode, snapped)


def level_parse(text):
    """The choice in the headset's file as level_canon says it; None when the text is not one."""
    words = str(text or '').split()
    if len(words) == 1 and words[0] == 'off' or len(words) == 2 and words[0] == 'off':
        return 'off'
    if len(words) != 2:
        return None
    try:
        return level_canon(words[0], float(words[1]))
    except ValueError:
        return None


def level_plan(pc, file, synced):
    """What makes the PC and the headset's file say the same, given the PC's choice, the file's (None: none yet) and what they last
    agreed on (None: never). ('none' | 'push' | 'pull', the choice): push writes the headset's file, pull takes the file into the PC.
    When both changed since they agreed, the PC's wins: it is only the PC that could change while the other was out of reach."""
    if file is None:
        return ('none', pc) if pc == 'off' else ('push', pc)
    if pc == file:
        return 'none', pc
    if synced is None or pc == synced:
        return 'pull', file           # the file changed since (the app in the headset), or the PC has not agreed with it before
    return 'push', pc                 # the PC changed since they agreed: the last change is here


def _level_options_path():
    import session_options
    import state_files
    return state_files.path('session-options.json') if state_files.under_tests() else session_options.STATE


def _read_synced():
    import state_files
    try:
        value = json.loads(state_files.read_text(state_files.path(LEVEL_SYNCED), 'utf-8')).get('choice')
        return value if isinstance(value, str) else None
    except (OSError, ValueError, AttributeError):
        return None


def _write_synced(choice):
    import state_files
    import uuid
    path = state_files.path(LEVEL_SYNCED)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        temporary.write_text(json.dumps({'choice': choice}), encoding='utf-8')
        state_files.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def sync_level(shell):
    """Make the Manager's level choice and the headset's file one: the PC's change goes to the file, the file's change (the app in the headset)
    comes into the Manager's saved options. `shell` is the headset's shell (a Session's or the owner's). Best effort: it never raises, never
    changes the headset's file when it could not read it, and says what it did."""
    try:
        import session_options
        where = _level_options_path()
        current = session_options.load(where)
        pc = level_canon(current['level_view_mode'], current['level_view_degrees'])
        try:
            file = level_parse(shell('cat', REMOTE_LEVEL))
        except Exception as error:
            if 'No such file' not in str(error):
                return {'action': 'unread', 'error': str(error)[:200]}
            file = None
        action, choice = level_plan(pc, file, _read_synced())
        if action == 'push':
            text = 'off 0.0' if choice == 'off' else choice
            shell("printf '%s\\n' '" + text + "' > " + REMOTE_LEVEL)
        elif action == 'pull':
            patch = {'level_view_mode': choice.split()[0]}
            if choice != 'off':
                patch['level_view_degrees'] = float(choice.split()[1])
            session_options.update(patch, where)
        _write_synced(choice)
        return {'action': action, 'choice': choice}
    except Exception as error:
        return {'action': 'failed', 'error': str(error)[:200]}


# A choice that could not be sent (the headset reserved by PC VR Direct, or away) is
# remembered here and sent by the Manager's minute check (ensure) as soon as it can; the window says it is not delivered yet.
PENDING_FILE = 'hub-fixes-pending.json'


def _pending_path():
    import state_files
    return state_files.path(PENDING_FILE)


def pending():
    """True while a choice (or the keeper script) changed in the window has not reached the headset app's helper."""
    return _pending_path().exists()


def mark_pending(why):
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'since': utc(), 'why': str(why)[:200]}), encoding='utf-8')


def clear_pending():
    try:
        _pending_path().unlink()
    except FileNotFoundError:
        pass


def note_delivery(result):
    """Keep or clear the pending mark from what refresh_fixes answered; returns result. Nothing is owed when the app is not
    installed (the next install writes both files)."""
    if result.get('refreshed') or result.get('installed') is False or result.get('skipped'):
        if not result.get('skipped'):
            clear_pending()
    else:
        mark_pending('headset busy' if result.get('busy') else result.get('error') or 'not sent')
    return result


def retry_pending(s):
    """The minute check: send what is pending (refresh_fixes does nothing while the headset is reserved or away)."""
    try:
        return note_delivery(refresh_fixes(s))
    except Exception as exc:
        return note_delivery({'refreshed': False, 'error': str(exc)[:200]})


def refresh_fixes(s):
    """The fix choices and the Steam Link keeper script, written again for a helper that is already running (workarounds.
    after_change: the helper reads them each time it needs them, so no restart is needed). Nothing is sent while the
    headset is reserved by someone else, nothing is written when the app is not installed."""
    if headset_reserved(s):
        return {'refreshed': False, 'busy': True}
    s.identity()
    try:
        present = installed(s)
    except Exception as exc:
        # The headset did not answer: that is not "the app is not there", and what waits for delivery must wait on.
        return {'refreshed': False, 'error': str(exc).strip()[:200] or 'The headset did not answer.'}
    if not present:
        return {'refreshed': False, 'installed': False}
    try:
        with Reserved(s, 'Write the fix choices for the PFDM Manager app helper again'):
            result = send_fixes(s)
            # The level choice the Manager and the app share goes with it (a change made in the fixes window), and the app's change comes in.
            result['level'] = sync_level(s.shell)
            return result
    except HeadsetBusy:
        return {'refreshed': False, 'busy': True}


def apk_path(s):
    """Is the app there? `pm path`, much lighter than dumpsys package, for the Manager's minute round.
    True or False when the headset answered; it raises when it did not ('device offline', no device, a time-out): a
    connection fault is not an app that is missing. pm path says 'not installed'
    with nothing at all and exit code 1, so an error that says something is a fault."""
    try:
        text = s.shell('pm', 'path', PACKAGE, timeout=8)
    except RuntimeError as error:
        if str(error).strip():
            raise
        return None
    if not text.strip():
        return None
    match = re.fullmatch(r'package:(/data/app/[A-Za-z0-9._~=/+-]+/base[.]apk)', text.strip())
    if not match:
        raise RuntimeError('Could not identify the headset app file.')
    return match.group(1)


def installed(s):
    return apk_path(s) is not None


def apk_hash(s):
    path = apk_path(s)
    return remote_hash(s, path) if path else None


def build_version():
    """The versionName of the app this Manager carries (its build receipt)."""
    match = re.search(r"versionName='([^']+)'", receipt().get('badging_first_line', ''))
    return match.group(1) if match else None


def installed_version(s):
    text = s.shell('dumpsys', 'package', PACKAGE, check=False, timeout=15)
    match = re.search(r'versionName=(\S+)', text)
    return match.group(1) if match else None


def app_newer(version):
    """True when the headset's app is a later version than the one this Manager carries (1.10 after 1.9); False when unreadable."""
    numbers = [[int(part) for part in text.split('.')] if re.fullmatch(r'\d+(\.\d+)*', text or '') else None for text in (version, build_version())]
    return None not in numbers and numbers[0] > numbers[1]


def helper_pids(s):
    text = s.shell('pgrep', '-f', PATTERN, check=False, timeout=8)
    return [int(p) for p in text.split() if p.isdigit()]


# 127.0.0.1:17181 (0x431D), the helper's door for the app (Ops.TCP_PORT). The headset lists it in /proc/net/tcp6 as
# ::ffff:127.0.0.1, so both tables are read and both spellings accepted (as Ops.loopback).
TCP_LISTEN = ('0100007F:431D', '0000000000000000FFFF00000100007F:431D')


def helper_sockets(s, pids):
    """The socket inodes the helper's processes hold open (the shell user reads its own processes' fds)."""
    inodes = set()
    for pid in pids:
        inodes.update(re.findall(r'socket:\[(\d+)\]', s.shell('ls -l /proc/%d/fd 2>/dev/null' % pid, check=False, timeout=8) or ''))
    return inodes


def listening(s, pids=None):
    """True when the helper itself holds 127.0.0.1:17181, the only door the app can use (the abstract name is a spare:
    SELinux refuses it the app). That the port exists is not enough: another app may hold it.
    """
    pids = helper_pids(s) if pids is None else pids
    if not pids:
        return False
    own = helper_sockets(s, pids)
    tables = s.shell('cat', '/proc/net/tcp', '/proc/net/tcp6', check=False, timeout=8) or ''
    return any(len(f) >= 10 and f[1].upper() in TCP_LISTEN and f[3] == '0A' and f[7] == '2000' and f[9] in own
               for f in (line.split() for line in tables.splitlines()))


def remote_hash(s, path):
    found = s.shell('sha256sum', path, check=False, timeout=8).split()
    return found[0] if found and len(found[0]) == 64 else None


def steamlink_keeper_current(s):
    script = keeper_template()
    if script is None:
        return None
    return remote_hash(s, REMOTE_KEEPER) == hashlib.sha256(script.encode('ascii')).hexdigest()


def steamlink_keeper_stale(s):
    """True only when REMOTE_KEEPER exists on the headset with a 64-hex hash different from this Manager's template."""
    script = keeper_template()
    if script is None:
        return False
    existing = remote_hash(s, REMOTE_KEEPER)
    return existing is not None and existing != hashlib.sha256(script.encode('ascii')).hexdigest()


def steamlink_presence_hold_current(s):
    script = presence_hold_template()
    if script is None:
        return None
    return remote_hash(s, REMOTE_PRESENCE_HOLD) == hashlib.sha256(script.encode('ascii')).hexdigest()


def steamlink_presence_hold_stale(s):
    """True only when REMOTE_PRESENCE_HOLD exists on the headset with a 64-hex hash different from this Manager's script."""
    script = presence_hold_template()
    if script is None:
        return False
    existing = remote_hash(s, REMOTE_PRESENCE_HOLD)
    return existing is not None and existing != hashlib.sha256(script.encode('ascii')).hexdigest()


def helper_check(s):
    """The 16 hex digits the running helper wrote for its own secret, or None (no file: an older helper)."""
    match = re.search(r'check=([0-9a-f]{16})', s.shell('cat', REMOTE_READY, check=False, timeout=5) or '')
    return match.group(1) if match else None


def secret_fingerprint(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()[:16]


def status(s):
    s.identity()
    pids = helper_pids(s)
    remote = s.shell('sha256sum', REMOTE_JAR, check=False, timeout=8).split()
    ready = listening(s, pids)
    held = helper_check(s) if ready else None
    secret_ok = None
    if held is not None:
        token = (s.shell('cat', REMOTE_TOKEN, check=False, timeout=5) or '').strip()
        secret_ok = held == secret_fingerprint(token)
    ready = ready and secret_ok is not False
    version = installed_version(s)
    result = {'installed_version': version, 'helper_pids': pids, 'listening': ready,
            'helper_jar_current': bool(remote) and remote[0] == sha256(JAR) if JAR.exists() else None,
            'view_keeper_current': remote_hash(s, REMOTE_VIEW_KEEPER) == sha256(VIEW_KEEPER) if VIEW_KEEPER.exists() else None,
            'steamlink_keeper_current': steamlink_keeper_current(s),
            'steamlink_presence_hold_current': steamlink_presence_hold_current(s),
            'ready': ready, 'helper_secret_ok': secret_ok, 'reopen': reopen_choice(s)}
    # The window says "installed and ready" only when what runs in the headset is this Manager's.
    # Different signed releases of the Hub share versionName 1.2 and versionCode 3.
    result['app_newer'] = app_newer(version)
    result['app_current'] = version is not None and version == build_version() and apk_hash(s) == sha256(APK)
    result['up_to_date'] = bool(result['app_current'] and result['helper_jar_current']
                                and result['view_keeper_current'] is not False
                                and result['steamlink_keeper_current'] is not False
                                and result['steamlink_presence_hold_current'] is not False)
    return result


def reopen_choice(s):
    """'on' or 'off', as the helper reads it (a missing file is the default, on)."""
    text = s.shell('cat ' + REMOTE_REOPEN + ' 2>/dev/null', check=False, timeout=5)
    return 'off' if (text or '').strip() == 'off' else 'on'


class HeadsetBusy(RuntimeError):
    """Another job holds the headset reservation (here or in another checkout)."""


def headset_lock(s):
    """Take the lock directory in the headset, or raise HeadsetBusy when another PC's Manager holds it (one that is older than
    LOCK_MAX_AGE_SECONDS is taken over: that PC went away in the middle of its job)."""
    for attempt in range(2):
        taken = (s.shell('mkdir ' + LOCK_DIR + ' 2>/dev/null && echo locked || echo busy', check=False, timeout=8) or '').strip()
        if taken == 'locked':
            return
        age = (s.shell('echo $(( $(date +%s) - $(stat -c %Y ' + LOCK_DIR + ' 2>/dev/null || echo 0) ))', check=False, timeout=8) or '').strip()
        if attempt == 0 and age.isdigit() and int(age) > LOCK_MAX_AGE_SECONDS:
            s.shell('rmdir', LOCK_DIR, check=False, timeout=5)
            continue
        break
    raise HeadsetBusy('Another Manager (another PC) is changing the PFDM Manager app in this headset; try again in a minute.')


class Reserved:
    """The headset reservation for a few seconds; refuses when another job holds it, here, in another checkout, or on
    another PC (the lock directory in the headset)."""
    def __init__(self, s, what):
        self.s, self.what = s, what

    def __enter__(self):
        try:
            write_reservation(self.s.reservation, {'sessao': self.s.id, 'projeto': 'PDFM_MANAGER', 'inicio_utc': utc(),
                                                   'o_que_vai_mudar': self.what})
        except RuntimeError as exc:
            # Told apart by the reservation itself, not by the wording.
            if headset_reserved(self.s):
                raise HeadsetBusy(str(exc)) from None
            raise
        try:
            headset_lock(self.s)
        except BaseException:
            self._give_back()
            raise
        return self

    def _give_back(self):
        try:
            if json.loads(self.s.reservation.read_text(encoding='utf-8-sig')).get('sessao') == self.s.id:
                self.s.reservation.unlink()
        except (OSError, ValueError):
            pass

    def __exit__(self, *exc):
        try:
            self.s.shell('rmdir', LOCK_DIR, check=False, timeout=5)
        except Exception:
            pass   # the lock ends by age if the headset cannot be reached now
        self._give_back()
        return False


# These signed builds predate ours but use the same Android version number.
# Never infer the direction of an update from a digest mismatch alone.
PREVIOUS_APKS = {
    'd185a25f8fd0a64d02f85e1bbf6556fb0f7a31bd1316de6247b51fd2ec4701b9',
    '9067401902d7c4c7c1dfbfeb9a80c0ab38068758dcdb444d7568fb6c744b2c77',
    # 1.2 (code 3) as built earlier, and 1.3 (code 4), as built twice.
    '4002bc0f15d3e4eef769f055527d3a5e98d69d42ede164e7daa457f7419bc550',
    '42fbe3c19f3d2b3c784aaeebf68c97c06f85732f3cf05e6b61016633b5eab621',
}


HOME_APPS = ('com.yvr.spatialhome', 'com.yvr.main', 'com.yvr.homeview')
PC_VR_APPS = ('com.valvesoftware.steamlinkvr', 'VirtualDesktop.Android')


def may_update_app(s, old):
    if old not in PREVIOUS_APKS or apk_hash(s) != old:
        return False
    if remote_hash(s, REMOTE_JAR) not in PREVIOUS_JARS | {sha256(JAR)}:
        return False
    tree = s.shell('dumpsys', 'activity', 'activities', timeout=10)
    focus = [line for line in tree.splitlines() if 'mFocusedApp=ActivityRecord' in line
             or 'topResumedActivity=ActivityRecord' in line]
    if not focus or any(PACKAGE + '/' in line for line in focus):
        return False
    # Without a Manager session the helper keeps Steam Link's guard (Wi-Fi, presence)
    # and the Hub's level, and the update stops it. Only at the Home: every focused app is the Home's, and no PC VR app
    # runs, even behind the Home. Otherwise the next round tries again.
    apps = [re.search(r'ActivityRecord\{\S+ u0 ([\w.]+)/', line) for line in focus]
    if not all(app and app[1] in HOME_APPS for app in apps):
        return False
    return not any(s.shell('pidof', package, check=False, timeout=5).strip() for package in PC_VR_APPS)


def install(s, wait=None, *, automatic_from=None):
    receipt()
    keeper = view_keeper_hash()
    with Reserved(s, 'Install the PFDM Manager app (pt.pfdm.hub) and copy its helper'):
        s.identity()
        if automatic_from is not None and not may_update_app(s, automatic_from):
            return {'deferred': True}
        # The app first: an install that fails (a signing key that changed, no room) must leave the helper
        # that runs as it is.
        reply = s.adb_run('install', '-r', str(APK), timeout=120)
        if 'Success' not in reply:
            raise RuntimeError('The app was not installed: ' + reply[-300:])
        if apk_hash(s) != sha256(APK):
            raise RuntimeError('The installed app could not be verified. Check Headset app before trying again.')
        # An update must not write over the file of a helper that is running (and an old helper would keep the old
        # operations until the next restart): stop it before its file is written; the Manager starts the new one (start / ensure).
        replaced = stop_helper(s, wait)['stopped'] if helper_pids(s) else []
        if helper_pids(s):
            raise RuntimeError('The old helper is still running. Its file was left untouched.')
        # Copy beside the old file and rename only a verified copy, as
        # update_stopped_helper does, so a copy cut short leaves the old helper, which the next round repairs.
        stage = REMOTE_JAR + '.new'
        s.shell('rm', '-f', stage, check=False, timeout=5)
        try:
            s.adb_run('push', str(JAR), stage, timeout=60)
            staged = s.shell('sha256sum', stage, timeout=8).split()
            if not staged or staged[0] != sha256(JAR):
                raise RuntimeError('The helper copied to the headset does not match the built one.')
            s.shell('mv', '-f', stage, REMOTE_JAR, timeout=8)
        finally:
            s.shell('rm', '-f', stage, check=False, timeout=5)
        remote = s.shell('sha256sum', REMOTE_JAR, timeout=8).split()
        if not remote or remote[0] != sha256(JAR):
            raise RuntimeError('The helper copied to the headset does not match the built one.')
        s.adb_run('push', str(VIEW_KEEPER), REMOTE_VIEW_KEEPER, timeout=60)
        s.shell('chmod', '755', REMOTE_VIEW_KEEPER, timeout=8)
        if remote_hash(s, REMOTE_VIEW_KEEPER) != keeper:
            raise RuntimeError('The view-keeper copied to the headset does not match the Manager build.')
        return {'installed_version': installed_version(s), 'helper_jar': REMOTE_JAR, 'view_keeper': REMOTE_VIEW_KEEPER,
                'steamlink_keeper': put_keeper(s), 'steamlink_presence_hold': put_presence_hold(s), 'stopped_old_helper': replaced}


def start(s, wait=None, report=None, older=False):
    """report: what to answer with (the full status by default; the minute round answers with less). older: the helper of an app from
    before is started as it is (only ensure, which checked that the app is one of ours; the person's own Start asks for the update)."""
    import time
    report = report or status
    wait = wait or time.sleep
    with Reserved(s, 'Start the PFDM Manager app helper (shell user, closed list of operations)'):
        s.identity()
        if not installed(s):
            raise RuntimeError('The PFDM Manager app is not installed in the headset. Install it first.')
        remote = s.shell('sha256sum', REMOTE_JAR, check=False, timeout=8).split()
        if not remote or remote[0] not in {sha256(JAR)} | (PREVIOUS_JARS if older else set()):
            raise RuntimeError('The helper in the headset is missing or out of date. Install again.')
        # Fresh at every start: the keeper and presence hold are the Manager's, and this Manager may be newer than the last install.
        put_keeper(s)
        put_presence_hold(s)
        put_fixes(s)
        sync_level(s.shell)       # the level choice the Manager and the app share, before the helper reads its file
        clear_pending()
        if helper_pids(s):
            return dict(report(s), started=False, reason='already running')
        s.shell('rm', '-f', REMOTE_READY, check=False, timeout=5)   # the new helper writes its own; an old one would lie
        token = secrets.token_hex(32)
        s.shell('umask 077; rm -f ' + REMOTE_TOKEN + '; printf %s ' + token + ' > ' + REMOTE_TOKEN + '; chmod 600 ' + REMOTE_TOKEN, timeout=8)
        s.shell('content', 'insert', '--uri', SECRET_URI, '--bind', 'token:s:' + token, timeout=15)
        if s.shell('cat', REMOTE_TOKEN, check=False, timeout=5).strip() != token or \
                'set=1' not in s.shell('content', 'query', '--uri', SECRET_URI, check=False, timeout=15):
            raise RuntimeError('The helper secret could not be written in the headset.')
        # setsid + nohup: the helper must outlive this adb shell; its first line goes to the log.
        s.shell('setsid nohup sh -c "CLASSPATH=' + REMOTE_JAR + ' exec app_process / ' + CLASS + '" > ' + REMOTE_LOG +
                ' 2>&1 < /dev/null &', timeout=10)
        for _ in range(20):
            wait(0.5)
            log = s.shell('cat', REMOTE_LOG, check=False, timeout=5)
            if 'PFDM_HUB ready' in log or 'PFDM_HUB error' in log:
                break
        log = s.shell('cat', REMOTE_LOG, check=False, timeout=5)
        if 'PFDM_HUB ready' not in log:
            raise RuntimeError('The helper did not start: ' + (log.strip().splitlines() or ['no output'])[-1])
        return dict(report(s), started=True)


def stop(s, wait=None):
    with Reserved(s, 'Stop the PFDM Manager app helper'):
        s.identity()
        return stop_helper(s, wait)


def stop_helper(s, wait=None):
    """Stop inside a reservation already held (stop, and install before it replaces a running helper's file)."""
    import time
    wait = wait or time.sleep
    pids = helper_pids(s)
    for pid in pids:
        s.shell('kill', str(pid), check=False, timeout=5)
    # The helper puts the view back and deletes its view-keeper copy as it ends (shutdown hook). A copy still
    # there once nothing of ours runs is removed here too, not only at the next start.
    for _ in range(12):
        if not helper_pids(s):
            break
        wait(0.5)
    left = []
    if not helper_pids(s) and not s.shell('pgrep', '-f', "'pfdm-view-hub-[0-9]'", check=False, timeout=8).split():
        left = s.shell('ls ' + VIEW_COPIES + '* 2>/dev/null', check=False, timeout=5).split()
        if left:
            s.shell('rm -f ' + VIEW_COPIES + '[0-9]*', check=False, timeout=5)
    s.shell('rm', '-f', REMOTE_TOKEN, REMOTE_READY, check=False, timeout=5)
    s.shell('content', 'delete', '--uri', SECRET_URI, check=False, timeout=15)
    return dict(status(s), stopped=pids, removed_view_copies=left)


# Only replace recognised predecessors. A different digest could also be a newer
# helper installed by a second PC. Extend this list when shipping a new helper.
PREVIOUS_JARS = {
    '09856efd81b0f892f9d35274899bf29a859660591c4dc3113fbc7645010857b5',
    '17b80b69361ba2f934b580e266654856150590c20e222712378ab4d5f631b487',
    # A helper build from before the live level change.
    '7a1d0b3b9d8b6c2c63202610c641ddbf2a958cafe86b90f95f130fa9cf831169',
    # The one that came with app 1.3.
    '8be5d41ef357d6008fe69dc13d48f4a2fee918b502025ac553dff7dece1d161e',
}


def update_stopped_helper(s):
    expected = receipt()['outputs_sha256']['build/pfdm-hub-shell.jar']
    with Reserved(s, 'Update the stopped headset app helper'):
        s.identity()
        if apk_hash(s) != sha256(APK) or helper_pids(s):
            return False
        previous = remote_hash(s, REMOTE_JAR)
        if previous == expected:
            return True
        if previous not in PREVIOUS_JARS:
            if previous or s.shell('if [ ! -e ' + REMOTE_JAR + ' ]; then echo missing; fi', timeout=8) != 'missing':
                return False
        # The old file survives interrupted copies. Verify both before and after the rename.
        stage = REMOTE_JAR + '.new'
        s.shell('rm', '-f', stage, timeout=5)
        try:
            s.adb_run('push', str(JAR), stage, timeout=30)
            # Empty output can also mean transport failure. Require an explicit no-match.
            if remote_hash(s, stage) != expected or s.shell(
                    'pgrep -f ' + PATTERN + ' || { [ $? -eq 1 ] && echo stopped; }', timeout=8) != 'stopped':
                return False
            s.shell('mv', '-f', stage, REMOTE_JAR, timeout=8)
            return remote_hash(s, REMOTE_JAR) == expected
        finally:
            s.shell('rm', '-f', stage, check=False, timeout=5)


def ensure(s, wait=None, *, auto_update=False):
    """What the Manager runs while it is open: start the helper when the app is installed and the helper is not running
    (after each headset restart). A running helper keeps its JAR. Nothing is written when the app is absent; another
    job holding the headset is a "busy" answer, and the Manager asks again later. With the headset reserved, here or
    in another checkout, not one ADB command is sent."""
    if headset_reserved(s):
        return {'started': False, 'busy': True}
    s.identity()
    path = apk_path(s)
    if path is None:
        if helper_pids(s):
            try:
                cleared = clear_uninstalled(s, wait)
            except HeadsetBusy:
                return {'started': False, 'busy': True}
            if cleared:
                return cleared
        return {'installed': False, 'started': False}
    current = remote_hash(s, path)
    older_app = current != sha256(APK)
    update = {'installed': True, 'started': False, 'app_update_required': True}
    if older_app:
        if current not in PREVIOUS_APKS:
            # Put there by a newer Manager (another PC, or this one before an older copy was opened): there is nothing to update.
            return {'installed': True, 'started': False, 'app_newer': True} if app_newer(installed_version(s)) else update
        if auto_update:
            try:
                if not install(s, wait, automatic_from=current).get('deferred'):
                    return ensure(s, wait)  # verify again, never install twice in one round
            except HeadsetBusy:
                return dict(update, busy=True)
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                return dict(update, app_update_failed=True)
    remote = remote_hash(s, REMOTE_JAR)
    pids = helper_pids(s)
    if older_app and (remote not in PREVIOUS_JARS | {sha256(JAR)} or apk_hash(s) != current):
        return update
    if older_app and not pids:
        # A known older app with its own helper works as it did: it is started as it is, and the window keeps offering the update.
        try:
            return dict(start(s, wait, report=lambda s: {'ready': listening(s)}, older=True), installed=True, app_update_required=True)
        except HeadsetBusy:
            return {'installed': True, 'started': False, 'busy': True}
    if not older_app:
        update = {'installed': True, 'started': False, 'helper_update_required': True}
        if remote and remote != sha256(JAR) and remote not in PREVIOUS_JARS:
            return update
    stale = older_app or remote != sha256(JAR)
    if stale and not pids:
        try:
            if not update_stopped_helper(s):
                return update
        except HeadsetBusy:
            return {'installed': True, 'started': False, 'busy': True}
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return update
    if pids:
        if not listening(s, pids):
            (wait or time.sleep)(2)
            if not listening(s):   # a second look: one unlucky read must not restart a healthy helper
                if stale:
                    return update
                try:
                    return dict(restart_helper(s, wait, 'Start the PFDM Manager app helper again: it lost its port'), installed=True)
                except HeadsetBusy:
                    return {'installed': True, 'started': False, 'busy': True}
        answer = dict(repair_secret(s, wait, allow_restart=not stale), installed=True)
        if pending():
            answer['fixes_pending'] = retry_pending(s)
        elif steamlink_keeper_stale(s) or steamlink_presence_hold_stale(s):
            # After a Manager update while the helper is already
            # running, refresh pfdm-hub-steamlink-keeper.sh so it does not keep the older keeper script until reboot.
            try:
                answer['steamlink_keeper_refreshed'] = refresh_fixes(s)
            except HeadsetBusy:
                return {'installed': True, 'started': False, 'busy': True}
        if stale:
            answer.update(update, ready=False)
        return answer
    try:
        result = start(s, wait, report=lambda s: {'ready': listening(s)})
    except HeadsetBusy:
        return {'installed': True, 'started': False, 'busy': True}
    return dict(result, installed=True)


def restart_helper(s, wait, why):
    """Stop the running helper and start another, with a new secret for both sides (the stop under its own reservation;
    start takes its own)."""
    with Reserved(s, why):
        s.identity()
        stop_helper(s, wait)
    return dict(start(s, wait, report=lambda s: {'ready': listening(s)}), restarted=True)


def app_secret_check(s):
    """The app's own word on its secret: None when it has none, else the first 16 hex of its SHA-256."""
    reply = s.shell('content', 'query', '--uri', SECRET_URI, check=False, timeout=15) or ''
    if 'set=1' not in reply:
        return None
    match = re.search(r'check=([0-9a-f]{16})', reply)
    return match.group(1) if match else ''


def repair_secret(s, wait=None, *, allow_restart=True):
    """A helper runs: make sure the app holds the same secret. The
    app may have none (its data cleared) or another one; it gets the helper's own again. A helper whose secret file is
    gone cannot be matched any more, so it is started again with a new secret for both."""
    token = (s.shell('cat', REMOTE_TOKEN, check=False, timeout=5) or '').strip()
    if not re.fullmatch(r'[0-9a-f]{32,128}', token):
        if not allow_restart:
            return {'ready': False, 'started': False}
        with Reserved(s, 'Start the PFDM Manager app helper again: its secret file is gone'):
            s.identity()
            stop_helper(s, wait)
        return dict(start(s, wait, report=lambda s: {'ready': listening(s)}), secret_repaired=True)
    held = helper_check(s)
    if held is not None and held != secret_fingerprint(token):
        if not allow_restart:
            return {'ready': False, 'started': False}
        # The file is not what the helper holds (a second start overwrote it): nothing outside can repair that; start again.
        return dict(restart_helper(s, wait, 'Start the PFDM Manager app helper again: its secret and the file disagree'), secret_repaired=True)
    if app_secret_check(s) == hashlib.sha256(token.encode('ascii')).hexdigest()[:16]:
        return {'started': False, 'ready': listening(s)}
    with Reserved(s, 'Give the PFDM Manager app its helper\'s secret again'):
        s.identity()
        s.shell('content', 'insert', '--uri', SECRET_URI, '--bind', 'token:s:' + token, timeout=15)
        if app_secret_check(s) != hashlib.sha256(token.encode('ascii')).hexdigest()[:16]:
            raise RuntimeError('The helper secret could not be given to the app again.')
    return {'started': False, 'ready': listening(s), 'secret_repaired': True}


def delete_files(s):
    """Every file of the headset app's helper, inside a reservation already held."""
    s.shell('rm', '-f', REMOTE_JAR, REMOTE_JAR + ".new", REMOTE_VIEW_KEEPER, REMOTE_LOG, REMOTE_TOKEN, REMOTE_READY, REMOTE_KEEPER, REMOTE_PRESENCE_HOLD, REMOTE_REOPEN,
            REMOTE_LEVEL, REMOTE_WIFI, REMOTE_FIXES, REMOTE_TRACKING_MARK, '/data/local/tmp/pfdm-hub-steamlink-keeper.log', check=False, timeout=8)
    # A copy a restart left (the helper was not running to delete it) stays for ever otherwise.
    s.shell('rm -f ' + VIEW_COPIES + '[0-9]*', check=False, timeout=5)


def clear_uninstalled(s, wait=None):
    """The app was uninstalled from inside the headset and its helper went on (the view stayed tilted, the Wi-Fi awake), with nothing left that
    could stop it. A failed read can also look like "not installed", so it is read again under the reservation. None: it is installed."""
    with Reserved(s, 'Stop the helper of the PFDM Manager app that was uninstalled in the headset'):
        s.identity()
        if apk_path(s) is not None:
            return None
        stop_helper(s, wait)
        delete_files(s)
        return {'installed': False, 'started': False, 'cleaned': True}


def remove(s, wait=None):
    """The person chose not to keep the app: stop the helper (the view goes back), uninstall the app, delete our files."""
    # One reservation from the first command to the last: the Manager's minute round (ensure) must not start a
    # helper between the stop and the uninstall.
    with Reserved(s, 'Remove the PFDM Manager app (pt.pfdm.hub) and its helper files'):
        s.identity()
        stopped = stop_helper(s, wait) if helper_pids(s) else {}
        reply = s.adb_run('uninstall', PACKAGE, check=False, timeout=60) if installed_version(s) is not None else 'Success'
        if 'Success' not in (reply or ''):
            raise RuntimeError('The app was not removed: ' + (reply or '')[-300:])
        delete_files(s)
        return {'removed': True, 'stopped': stopped.get('stopped', []), 'installed_version': installed_version(s)}


def set_reopen(s, value):
    if value not in ('on', 'off'):
        raise RuntimeError('Reopen after a VR game is on or off.')
    with Reserved(s, 'Reopen the headset app after a VR game: ' + value):
        s.identity()
        s.shell('echo ' + value + ' > ' + REMOTE_REOPEN, timeout=5)
        now = reopen_choice(s)
        if now != value:
            raise RuntimeError('The headset did not keep the choice.')
        return {'reopen': now}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=['status', 'install', 'start', 'stop', 'ensure', 'remove', 'reopen'], default='status')
    parser.add_argument('--auto-update', action='store_true')
    parser.add_argument('--value', choices=['on', 'off'])
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        s = Session('home')
        if args.action == 'ensure':
            result = ensure(s, auto_update=args.auto_update)
        elif args.action == 'reopen':
            result = set_reopen(s, args.value)
        else:
            result = {'status': status, 'install': install, 'start': start, 'stop': stop,
                      'remove': remove}[args.action](s)
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
