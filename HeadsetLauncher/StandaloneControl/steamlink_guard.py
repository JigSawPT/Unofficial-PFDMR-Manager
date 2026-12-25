"""Keep Steam Link from staying on its own window when it is opened in the headset; importing is inert.

When Steam Link's immersive part (VRLink) starts, it asks for optional permissions. The headset can open that
request on the 2D display of Steam Link's PC chooser and take VRLink's task there with it, off display 0. VRLink
then never reaches SteamVR: the person keeps seeing the Steam Link window, and afterwards the Home stops opening
apps until it restarts. The Manager's own Connect already avoids this.
This guard does it for a Steam Link the person opened in the headset, for as long as the Manager is open.

Counted with Steam Link opened the way a person opens it, 20 times for each case: the task landed off display 0 in about one opening in seven,
in two forms, and stayed there for more than a minute each time:
    VRLink alone on the chooser's display;
    VRLink with the permission request on top of it, on the chooser's display, neither of them running.
On display 0 the same permission request goes away by itself within two seconds.

The same permission request can also take the headset down. Steam Link was opened by hand in
the headset, with the Manager closed, twice; both times the headset restarted by itself:
the headset refused to show the request while Steam
Link was in VR ("canAcceptePermissionRequset=false"), VRLink died, the restarted Steam Link had no network, then
every tracking and eye camera reported errors and the system restarted. Steam Link asks for location and
notifications every time it starts until someone answers. So the guard also answers it beforehand: while Steam
Link is not running, it gives Steam Link those permissions if they were never granted and the person did not
refuse them for good. Android keeps that answer, so the request stops even when the Manager is closed.

The guard reads Android's activity list only while Steam Link is starting, and Steam Link's permissions once
when it can first reach the headset (again after the headset was away or restarted). The Manager also answers
them right after it installs or puts back Steam Link (apk_install.py) and before Connect opens it. It changes four things: the display of a misplaced task, once; the permissions
listed in PERMISSIONS; once per task, a permission request left over VRLink on display 0 (BLOCKED_SECONDS); and the
Steam Link keeper, which closes the app at a pause by default, or briefly suspends it (MODE_HOLD).

Command line (used by the launcher): python steamlink_guard.py --action watch   (ends when its input closes)
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

PACKAGE = 'com.valvesoftware.steamlinkvr'
VRLINK = PACKAGE + '/com.valvesoftware.steamlink.VRLink'
PERMISSION = 'GrantPermissionsActivity'
PERMISSION_PACKAGE = 'com.android.permissioncontroller'
STARTING_SECONDS = 180
# Steam Link also asks, at every start, for com.oculus.permission.EYE_TRACKING and FACE_TRACKING, which this headset
# does not define, so they cannot be granted beforehand. On display 0 that request goes away by itself within two
# seconds. Moved there together with VRLink from the chooser's display it stayed, and VRLink waited behind it until it
# was closed (XR_SESSION_STATE_VISIBLE, never FOCUSED). After this long the
# guard closes the request; Steam Link gets no answer for those two permissions and goes on.
BLOCKED_SECONDS = 3
# VRLink starts on display 0 and is taken away a fraction of a second later, when it asks for its permissions
# (two of 30 openings were missed by a guard that stopped at the first sight of it on display 0).
SETTLED_SECONDS = 10
# What Steam Link asks for at every start until it is answered (dumpsys package). Microphone and
# Bluetooth are left to the person: Steam Link asks for them when they are used, not at every start.
PERMISSIONS = ('android.permission.ACCESS_FINE_LOCATION', 'android.permission.ACCESS_COARSE_LOCATION',
               'android.permission.POST_NOTIFICATIONS')


def unanswered(dump):
    """The PERMISSIONS that Steam Link would ask for: not granted, and not refused for good by the person or fixed by
    the system (a fixed permission is never asked for again). An empty list when Steam Link is not installed."""
    found = []
    for name in PERMISSIONS:
        state = re.search(r'(?m)^\s+' + re.escape(name) + r': granted=(true|false), flags=\[([^\]]*)\]', dump)
        if state and state[1] == 'false' and not re.search(r'\b(USER|POLICY|SYSTEM)_FIXED\b', state[2]):
            found.append(name)
    return found


def answer_permissions(shell, report=None):
    """Grant the PERMISSIONS Steam Link would ask for, so its request never opens in VR. Returns what was granted."""
    granted = []
    for name in unanswered(shell('dumpsys', 'package', PACKAGE, timeout=8)):
        shell('pm', 'grant', PACKAGE, name, check=False)
        granted.append(name)
    if granted and report:
        report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'granted': [name.rsplit('.', 1)[1] for name in granted]})
    return granted


def look(dump):
    """What the activity list says about Steam Link's immersive task:
    ('settled', None)            VRLink is running on display 0 at this moment;
    ('blocked', task)            VRLink is on display 0 but its task still holds the permission request;
    ('move', (task, display))    its task sits on another display, alone or under the permission request;
    ('wait', None)               anything else (still on the PC chooser, not started, or not a case known here)."""
    head = dump.split('\nActivityTaskSupervisor state:', 1)[0]
    blocks = re.split(r'(?m)^Display #(\d+) \(activities from top to bottom\):', head)
    found = []
    for screen, tree in zip(blocks[1::2], blocks[2::2]):
        if int(screen) == 0:
            if re.search(r'topResumedActivity=ActivityRecord\{[^\n}]+ u0 ' + re.escape(VRLINK) + r' t\d+', tree):
                for task in re.split(r'(?m)(?=^  \* Task\{)', tree):
                    header = re.match(r'  \* Task\{[^\n]*? #(\d+) type=standard A=\d+:' + re.escape(PACKAGE) + r' U=0 ', task)
                    if header and VRLINK in task and PERMISSION in task:
                        return 'blocked', header[1]
                return 'settled', None
            continue
        for task in re.split(r'(?m)(?=^  \* Task\{)', tree):
            header = re.match(r'  \* Task\{[^\n]*? #(\d+) type=standard A=\d+:' + re.escape(PACKAGE) + r' U=0 [^\n]*?sz=([12])\}', task)
            if header is None:
                continue
            activities = re.findall(r'(?m)^\s+\* Hist\s+#\d+: ActivityRecord\{([^}]+)\}', task)
            if len(activities) != int(header[2]) or not all(re.search(r' t' + header[1] + r'\b', a) for a in activities):
                continue
            # Listed from top to bottom: VRLink is the task's own activity, the permission request may sit above it.
            if not re.search(r'\bu0 ' + re.escape(VRLINK) + r' t', activities[-1]):
                continue
            if len(activities) == 2 and PERMISSION not in activities[0]:
                continue
            found.append((header[1], int(screen)))
    return ('move', found[0]) if len(found) == 1 else ('wait', None)


# Optional (workarounds.py steamlink_connect_by_hand, off at first): Steam Link opened by hand, from the headset's
# library, shows its list of PCs first, in a flat window on a display of its own, until a PC is chosen; the
# window can look empty to the person. The guard then presses Connect for the person, as the Manager's own Connect does (one Enter on
# that window's own display), once per Steam Link process. Read from Steam Link's own log on the headset (SDL/APP lines, logcat -v
# epoch): "Connected to Remote Client service" about 2 s after the process started; a press about 4 s after that line
# (about 7 s after the start) works: "STREAM: SetPanelStateConnecting" follows within 100 ms, and the chooser ends about 2 s after
# that, when VRLink is born. The Manager's own Connect presses about 7 s after the start.
CONNECT_FIX = 'steamlink_connect_by_hand'
CHOOSER = PACKAGE + '/com.valvesoftware.steamlink.SteamLink'
CONNECT_AFTER_SECONDS = 5.0
SDL_LINE = re.compile(r'\s*(\d+\.\d+)\s+\d+\s+\d+ \w SDL/APP\s*: (.*)')


def chooser_display(dump):
    """The one display, not 0, whose top resumed activity is Steam Link's own list of PCs (the chooser, not VRLink); else None."""
    found = []
    head = dump.split('\nActivityTaskSupervisor state:', 1)[0]
    for block in re.split(r'(?m)(?=^Display #\d+ \(activities)', head):
        number = re.match(r'Display #(\d+) \(activities', block)
        if number and int(number[1]) != 0 and re.search(
                r'topResumedActivity=ActivityRecord\{[^\n}]+ u0 ' + re.escape(CHOOSER) + r' t\d+\}', block):
            found.append(int(number[1]))
    return found[0] if len(found) == 1 else None


def chooser_progress(log, now, after=CONNECT_AFTER_SECONDS):
    """(state, seconds) from Steam Link's own log lines and the headset's clock (both seconds since 1970): 'connecting' when a
    stream was already asked for (the person pressed first), 'ready' when the connection to Steam's service is `after` seconds
    old (seconds = its age), else 'wait'."""
    connected = None
    for line in (log or '').splitlines():
        found = SDL_LINE.match(line)
        if not found:
            continue
        stamp, text = float(found[1]), found[2]
        if 'SetPanelStateConnecting' in text or text.startswith('Starting Streaming'):
            return 'connecting', 0.0
        if text.startswith('Connected to Remote Client service'):
            connected = stamp
    if connected is not None and now - connected >= after:
        return 'ready', now - connected
    return 'wait', 0.0


# The notes the Manager's own PC VR connections write in the reservation (steamlink.py and virtualdesktop.py, reservation_note).
# An earlier check was "'connection' in note", and a Cursor or Motion controllers
# session's note ("...retain app and restore connection before hands.") matched it, so Steam Link opened by hand during a session
# was never connected, and was connected only after the person pressed Stop.
PCVR_RESERVATION_PREFIXES = ('Steam Link connection:', 'Virtual Desktop connection:')


def pcvr_connection_note(note):
    """True when a reservation note is one of the Manager's own PC VR connections."""
    return str(note or '').startswith(PCVR_RESERVATION_PREFIXES)


def chooser_reservation(path):
    """Stop belongs to this opening, even after the control session releases its reservation."""
    try:
        record = json.loads(path.read_text(encoding='utf-8-sig'))
        name = record.get('sessao')
        if isinstance(name, str) and re.fullmatch(r'standalone-[0-9a-f]{32}', name):
            owner = path.parent / name / 'owner'
            if (owner / 'stop.notice').exists() or (owner / 'stop.request').exists():
                return 'stopping'
        return pcvr_connection_note(record.get('o_que_vai_mudar'))
    except FileNotFoundError:
        return False
    except (OSError, ValueError, AttributeError):
        return True


def connect_chooser(shell, pid, dump, report, done, manager_connecting=None):
    """Press Connect on Steam Link's list of PCs, once per process (done holds ('connect', pid)). Nothing is pressed when the Manager's
    own PC VR connection runs (it presses Connect itself), when the list is not ready, or when the person pressed first."""
    pid = str(pid)
    if ('connect', pid) in done or not pid.isdecimal():
        return

    def blocked():
        state = manager_connecting and manager_connecting()
        if state == 'stopping':
            done.add(('connect', pid))
            if report:
                report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'connect_cancelled': 'session_stop', 'pid': pid})
        return state

    display = chooser_display(dump)
    if display is None or blocked():
        return
    try:
        now = float((shell('date', '+%s.%N', timeout=5, check=False) or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return
    state, age = chooser_progress(shell('logcat', '-d', '-v', 'epoch', '--pid=' + pid, '-s', 'SDL/APP:I', timeout=8, check=False), now)
    if state == 'wait':
        return
    done.add(('connect', pid))
    if state == 'connecting' or blocked():
        return
    reply = shell('input', '-d', str(display), 'keyevent', '66', timeout=8, check=False)
    if report:
        report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'connect_pressed': display, 'pid': pid,
                'seconds_after_steam_service': round(age, 1), 'reply': reply})


ALIVE = 'pfdm-alive'

# When Steam Link loses the
# front while its stream is running (Home and back, the headset asleep and awake, a permission request over VRLink),
# OpenXR goes to STOPPING, Steam Link closes its video decoder, and when it comes back it opens a new one: the headset's
# video firmware fails (0x5000003) and, after a few seconds of repeated failures, the whole headset restarts (boots
# 369 -> 372). Every such return seen with Steam Link failed or came back without a picture (for example, the person
# double-pressed the crown, the Home came forward, and the return showed nothing); a stop before the first image at a
# cold start came back fine 7 of 7 times (with a SteamVR already running it does not: see the strict keeper).
# Closing Steam Link at the first failure kept the headset up every time (8 of 8 trials, 25-78 ms after it).
# So, for as long as a Steam Link runs, a small watch runs inside the headset: it closes that Steam Link as soon as its
# stream stops after having shown an image, before it can come back, or at the first video firmware failure.
# It reacts inside the headset (milliseconds), not through the PC's rounds.
# With D3_4.7.0.191 / Steam Link 5002627, reopening the decoder after 2.29 s still failed.
# IDLE follows decoder release. Hold the process there, before OpenXR can deliver READY. By the time a slow
# return arrives the process is already free. No task switch or artificial input is needed in either case.
MODE_CLOSE = 'close'
MODE_HOLD = 'hold'
HOLD_SECONDS = 2.65
# The sticky freeze is not undone by the system, and the only `unfreeze` ran inside
# the keeper's own subshell, so a SIGKILL there (or a keeper killed with its whole tree) left Steam Link frozen for ever. Before
# each freeze the subshell leaves a mark (THAW_DIR/pfdm-thaw-<owner>-<pid>, holding a token) and starts a small independent shell,
# without the keeper's mark in its command line, that thaws THAW_AFTER_SECONDS later, but only when the mark still holds its
# own token: the normal thaw removes the mark, and a later hold has another token, so that shell never cuts a hold short.
THAW_AFTER_SECONDS = 5.5  # Leave half a second of the six for scheduling, pidof and the Android unfreeze call.
THAW_DIR = '/data/local/tmp'
KEEPER_MARK = 'pfdm-steamlink-keeper-'
KEEPER_LINE = 'PFDM_KEEPER'
# A keeper that ends within KEEPER_QUICK_SECONDS of starting, without
# having closed Steam Link, is a failed start; after KEEPER_TRIES of them for one Steam Link the guard stops trying,
# keeps the reason and says that the protection is off.
KEEPER_TRIES = 3
KEEPER_QUICK_SECONDS = 10.0
# Giving up is for KEEPER_RETRY_SECONDS, not for ever (three adb hiccups must not leave a session of hours
# without a keeper); the person is told once per Steam Link.
KEEPER_RETRY_SECONDS = 60.0
KEEPER_OFF_NOTICE = 'The Manager cannot watch Steam Link right now, so it cannot keep it from restarting the headset.'
# Optional (steamlink_presence_hold): while a Steam Link runs the guard holds the headset's
# presence sensor off (presence_hold.py), so the headset does not sleep when it is taken off. A hold that ended while its Steam Link
# still runs (a session already holds the sensor, a firmware it was not checked on, a link that dropped) is tried again after
# HOLD_RETRY_SECONDS; HOLD_FINISH_SECONDS is how long the guard waits at its end for the headset to say it put the sensor back.
HOLD_RETRY_SECONDS = 30.0
HOLD_FINISH_SECONDS = 8.0
# Restart SteamVR closes Steam Link's stream on purpose. While this file (in the state
# folder) is younger than PAUSE_SECONDS, the guard runs no keeper; an older one is a restart that fell and is ignored.
PAUSE_FILE = 'steamlink-keeper.pause'
PAUSE_SECONDS = 300


def keepers_paused(now=time.time):
    """True while a Restart SteamVR holds the keepers (see PAUSE_FILE)."""
    try:
        import state_files
        return now() - state_files.path(PAUSE_FILE).stat().st_mtime < PAUSE_SECONDS
    except OSError:
        return False
CLOSED_NOTICE = 'Steam Link was closed to keep the headset from restarting. Open it again.'
# With Steam Link 5002627: connecting to a SteamVR that was already running on the PC, the
# permission request stopped the session before the first image, but after the video decoder had opened, and coming
# back failed (one 0x5000003, closed by the keeper; boot unchanged). With a SteamVR already running the picture flows at
# once, so there a stop after the decoder opened is closed too (the keeper is strict). The headset says nothing then
# (it shows five messages only); what happened is said in the PC window (steamlink.py closed_in_headset).


# The owners that run on a PC (guard, pcvr) also say which PC, so that two Managers on one
# headset (two PCs, two copies, two Windows users) do not end each other's keepers. The tag comes after the pid, which the headset
# app's keeperProcesses accepts (the mark must be followed by a non-digit). The headset app's own keeper ("hub") belongs to the
# headset, not to a PC: no tag.
PC_OWNERS = ('guard', 'pcvr')
_tag = []


def pc_tag():
    """Six lowercase letters or digits that name this Manager's install: this PC, this Windows user and this folder."""
    if not _tag:
        import hashlib
        import os
        import platform
        try:
            import getpass
            user = getpass.getuser()
        except Exception:
            user = ''
        here = str(Path(__file__).resolve().parent)
        _tag.append(hashlib.sha256('|'.join((platform.node(), user, os.path.normcase(here))).encode('utf-8')).hexdigest()[:6])
    return _tag[0]


def keeper_mark(owner, pid):
    """The name that marks one keeper's processes inside the headset: whose it is (guard, pcvr or hub), for which pid and, for the
    owners that run on a PC, which PC."""
    if not str(owner).isalpha() or not (str(pid) == '' or str(pid).isdecimal()):
        raise ValueError('A keeper owner is a word and a Steam Link process id is a number.')
    mark = KEEPER_MARK + owner + '-' + str(pid)
    return mark + '-' + pc_tag() if owner in PC_OWNERS else mark


def kill_pattern(owner, pid=''):
    """The `pkill -f` pattern for one owner's keepers (all of them, or the one for pid). The owner's last letter is put
    in brackets so the pattern does not match the command line of the pkill that carries it (a keeper must not
    outlive its owner)."""
    keeper_mark(owner, pid)
    pattern = KEEPER_MARK + owner[:-1] + '[' + owner[-1] + ']-'
    if owner in PC_OWNERS:
        return pattern + (str(pid) if str(pid) else '[0-9]+') + '-' + pc_tag()
    return pattern + str(pid)


def _pkill(shell, pattern):
    import shlex
    try:
        shell('pkill', '-f', shlex.quote(pattern), check=False)
    except Exception:
        pass


def end_old_keepers(shell, owner='guard'):
    """End keepers that a previous guard (or PC VR Direct) left in the headset, for instance after the Manager fell."""
    _pkill(shell, kill_pattern(owner))


# The headset app's keeper ("hub") is started by its Java, which stopped starting one when
# the switch was off but never ended one that ran. The keeper of that owner now reads the helper's copy of the switches (the file the PC
# writes, hub_control.REMOTE_FIXES) before it acts and ends itself when steamlink_keeper is off. Only that owner: the Manager's
# keepers (guard, pcvr) answer to the PC's own switch, and a stale file in the headset must never switch them off.
HUB_OWNER = 'hub'
HUB_FIXES_FILE = '/data/local/tmp/pfdm-hub-fixes.conf'


# Restart SteamVR closes Steam Link's stream on purpose. The PC pauses its keepers (PAUSE_FILE); the
# headset app's keeper starts when no Manager's keeper runs, so it is paused with a mark in the headset too: the device's own clock
# (seconds since 1970) written by the PC, honoured for PAUSE_SECONDS, then ignored (a restart that fell).
HUB_PAUSE_FILE = '/data/local/tmp/pfdm-keepers.pause'


def pause_hub_keepers(shell):
    try:
        shell('date +%s > ' + HUB_PAUSE_FILE, check=False)
    except Exception:
        pass


def resume_hub_keepers(shell):
    try:
        shell('rm', '-f', HUB_PAUSE_FILE, check=False)
    except Exception:
        pass


def _hub_checks(owner):
    """Shell text run once an event says the keeper should act, for the headset app's keeper only; '' for the others: it ends
    when the helper's switch is off and does nothing while a Restart SteamVR holds the keepers."""
    if owner != HUB_OWNER:
        return ''
    return ("grep -qs '^steamlink_keeper=off$' " + HUB_FIXES_FILE + " && { pkill -f $t; break; }; "
            "z=$(cat " + HUB_PAUSE_FILE + " 2>/dev/null); case \"$z\" in ''|*[!0-9]*) ;; "
            "*) [ $(( $(date +%s) - z )) -lt " + str(PAUSE_SECONDS) + " ] && continue;; esac; ")


def _hub_toast(owner):
    """The headset app's keeper says in the headset that it closed Steam Link (the Manager's own keepers leave it to the PC's guard,
    which says it through headset_notice). Without it, nobody said it with the Manager closed."""
    if owner != HUB_OWNER:
        return ''
    import headset_notice
    return ("content call --uri content://com.yvr.dialogcenter --method showToast --arg '" + headset_notice.toast_json(CLOSED_NOTICE) +
            "' >/dev/null 2>&1; ")


# If the first image has rolled out of the log, protect a process over a minute old.
# A first connection after four minutes in Computer Selection was once closed
# before its first image. Only waive the age fallback if the main log still includes this
# process starting and there was no video setup yet. Never clear an explicit confirmation.
# Android ps prints a blank header even with ETIME=, so strip spaces AND newlines.
STREAM_HISTORY = (
    'since=$(date +%s.%N); '
    'history=$(logcat -d -b main --pid=$p -v brief -e "Using CollectorTypeCC GC|Stream was rendered|Finished decoder init" 2>/dev/null); '
    'case "$history" in *"Stream was rendered"*) seen=1;; '
    '*"Finished decoder init"*) ;; *"are.steamlinkvr("*"Using CollectorTypeCC GC."*) choosing=1;; esac; '
    'case "$(ps -o ETIME= -p $p 2>/dev/null | tr -d " \\n")" in 0:*|00:*|"") ;; *) [ -n "$choosing" ] || seen=1;; esac; '
    'unset history choosing; '
)


def keeper_script(pid, rendered=False, strict=False, owner='guard', mode=MODE_CLOSE):
    """The device shell script that watches one Steam Link process (pid) and closes it at the moment described above.
    It prints 'PFDM_KEEPER rendered' once the stream shows an image and 'PFDM_KEEPER closed <reason> <epoch>' when it
    closed Steam Link (reason: stopping or codec). It ends by itself when that Steam Link ends.
    A keeper started after the first image must know it: rendered=True says so (PC VR Direct confirmed the video), and
    the script also looks in that process's own log for an image already shown (PC VR Direct's own
    keeper started 2.5 s after the image and would have let a stop through).
    strict=True (a SteamVR was already running on the PC when this Steam Link opened) also counts the video decoder
    opening ('Finished decoder init') as the moment from which a stop is closed.
    MODE_HOLD reports held and released instead of closing at the stop."""
    if not str(pid).isdecimal():
        raise ValueError('A Steam Link process id is a number.')
    if mode == MODE_HOLD:
        return _hold_script(pid, rendered, strict, owner)
    if mode != MODE_CLOSE:
        raise ValueError('A keeper closes Steam Link or holds it.')
    mark = keeper_mark(owner, pid)
    return (
        'p=' + str(pid) + '; t=' + mark + "; trap '' PIPE; "
        # In mksh $$ is the original shell even in this child. Losing adb can leave only this child behind.
        '( while [ -d /proc/$p ] && [ -d /proc/$$ ]; do sleep 2; done; pkill -f $t ) & '
        'seen=' + ('1' if rendered else '') + '; '
        + STREAM_HISTORY +
        "tag=$(printf 'steamlinkvr(%5d):' \"$p\"); "
        'logcat -b main,kernel -T "$since" -v brief '
        '-e "Stream was rendered|' + ('Finished decoder init|' if strict else '') +
        'XR_SESSION_STATE_STOPPING|received system error 0x5000003|$t" | '
        'while IFS= read -r l; do r=; case "$l" in '
        '*"$tag"*"Stream was rendered"*) seen=1; echo ' + KEEPER_LINE + ' rendered; continue;; '
        + ('*"$tag"*"Finished decoder init"*) seen=1; continue;; ' if strict else '') +
        '*"$tag"*XR_SESSION_STATE_STOPPING*) [ -n "$seen" ] && r=stopping;; '
        '*"received system error 0x5000003"*) r=codec;; '
        'esac; [ -n "$r" ] || continue; ' + _hub_checks(owner) +
        # pidof may list two processes (one ending, one starting): this Steam Link is the one if it is among them.
        'case " $(pidof ' + PACKAGE + ') " in *" $p "*) am force-stop ' + PACKAGE + '; ' + _hub_toast(owner) +
        'echo ' + KEEPER_LINE + ' closed $r $(date +%s.%N);; esac; '
        'pkill -f $t; break; done; pkill -f $t'
    )


def _hold_script(pid, rendered, strict, owner):
    # The short-lived subshell ignores keeper teardown (including a lost adb pipe) until it has thawed the app.
    # A memory dump temporarily thaws non-sticky freezes. Plain unfreeze clears the sticky flag.
    # Android 14 takes a process name, not a pid. Check both the log source and the current process.
    script = f"""
    p={pid}; t={keeper_mark(owner, pid)}; trap '' PIPE;
    ( while [ -d /proc/$p ] && [ -d /proc/$$ ]; do sleep 2; done; pkill -f $t ) &
    app={PACKAGE}; seen={'1' if rendered else ''}; paused=; m={THAW_DIR}/pfdm-thaw-{owner}-$p;
    live() {{ case " $(pidof $app) " in *" $p "*) return 0;; esac; return 1; }};
    {STREAM_HISTORY}
    tag=$(printf 'steamlinkvr(%5d):' "$p");
    logcat -b main,kernel -T "$since" -v brief
    -e "Stream was rendered|Finished decoder init|XR_SESSION_STATE_(STOPPING|IDLE)|received system error 0x5000003|$t" |
    while IFS= read -r l; do case "$l" in
    *"$tag"*"Stream was rendered"*) seen=1; paused=; echo PFDM_KEEPER rendered; continue;;
    *"$tag"*"Finished decoder init"*) paused=; {'seen=1;' if strict else ''} continue;;
    *"$tag"*XR_SESSION_STATE_STOPPING*) paused=$seen; continue;;
    *"$tag"*XR_SESSION_STATE_IDLE*) [ -n "$paused" ] || continue; paused=; reason=stopping;;
    *"received system error 0x5000003"*) reason=codec;;
    *) continue;; esac;
    {_hub_checks(owner)}live || continue;
    if [ "$reason" = stopping ] && (
        trap '' HUP TERM INT PIPE;
        k=$$.$RANDOM.$(date +%s.%N); echo $k > $m;
        setsid sh -c 'sleep "$1"; [ "$(cat "$2" 2>/dev/null)" = "$3" ] && {{ cmd activity unfreeze "$4" >/dev/null 2>&1; rm -f "$2"; }}' sh {THAW_AFTER_SECONDS} $m $k $app $p >/dev/null 2>&1 &
        case "$(cmd activity freeze --sticky $app 2>&1)" in *"Freezing pid: $p "*|*"Freezing pid: $p") ;; *) rm -f $m; exit 1;; esac;
        echo PFDM_KEEPER held idle;
        sleep {HOLD_SECONDS};
        cmd activity unfreeze $app >/dev/null 2>&1; r=$?; rm -f $m; live || r=1; exit $r
    ); then echo PFDM_KEEPER released; continue; fi;
    if live; then am force-stop $app; {_hub_toast(owner)}echo PFDM_KEEPER closed $reason $(date +%s.%N); fi;
    pkill -f $t; break; done; pkill -f $t
    """
    return ' '.join(line.strip() for line in script.strip().splitlines())


def keeper_event(line):
    """('rendered', None), ('closed', reason), ('held', reason) or ('released', None) from one line of the keeper's
    output, or None."""
    parts = (line or '').split()
    if len(parts) >= 2 and parts[0] == KEEPER_LINE:
        if parts[1] == 'rendered':
            return 'rendered', None
        if parts[1] == 'released':
            return 'released', None
        if parts[1] == 'held' and len(parts) >= 3:
            return 'held', parts[2]
        if parts[1] == 'closed' and len(parts) >= 3:
            return 'closed', parts[2]
    return None


class Keeper:
    """The PC side of one keeper: start(script) gives a process whose output lines are read in the background."""

    def __init__(self, start, pid, rendered=False, strict=False, owner='guard', shell=None, mode=MODE_CLOSE):
        import collections
        import queue
        self.pid, self.rendered, self.strict, self.owner, self.shell = pid, rendered, strict, owner, shell
        self.mode = mode
        self.lines = queue.Queue()
        self.other = collections.deque(maxlen=5)
        if shell is not None:
            # One keeper per owner: a keeper this owner left before (it fell, or its link dropped) ends first.
            _pkill(shell, kill_pattern(owner))
        self.started = time.monotonic()
        self.process = start(keeper_script(pid, rendered, strict, owner, mode=mode))
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line.strip())
        except Exception:
            pass

    def events(self):
        found = []
        while not self.lines.empty():
            line = self.lines.get_nowait()
            event = keeper_event(line)
            if event:
                self.rendered = self.rendered or event[0] == 'rendered'
                found.append(event)
            elif line:
                self.other.append(line[:200])
        return found

    def lifetime(self):
        return time.monotonic() - self.started

    @property
    def reason(self):
        code = self.process.poll()
        return ('exit ' + str(code) if code is not None else 'running') + (': ' + ' | '.join(self.other) if self.other else '')

    def alive(self):
        return self.process.poll() is None

    def finish(self, seconds=2.0):
        """Let a keeper whose Steam Link just ended deliver its last lines (it ends by itself once it closed Steam Link
        or Steam Link is gone). Otherwise the guard could see Steam Link gone before it read the
        keeper's 'closed' line, and the notice was lost."""
        self.reader.join(seconds)

    def stop(self):
        """End the adb process on the PC and the watch inside the headset (it would otherwise run until its Steam Link
        ends)."""
        try:
            if self.process.poll() is None:
                self.process.terminate()
        except Exception:
            pass
        if self.shell is not None:
            _pkill(self.shell, kill_pattern(self.owner, self.pid))


def newest_pid(reply):
    """The newest process id in a `pidof` reply (it may list two: one ending, one starting), or ''."""
    pids = [int(part) for part in (reply or '').split() if part.isdecimal()]
    return str(max(pids)) if pids else ''


def steam_link_pid(shell):
    """Steam Link's process id, or '' when the headset answered and Steam Link is not running.
    A `pidof` read with check=False also gave '' when the headset did not answer at all (asleep, restarted on
    another port), and that was taken for "Steam Link closed". A headset that does not answer raises: a failed round.
    Several processes count as running: the newest is the one watched."""
    pid = newest_pid(shell('pidof', PACKAGE, check=False))
    if pid:
        return pid
    if (shell('echo', ALIVE, check=False) or '').strip() != ALIVE:
        raise RuntimeError('The headset did not answer.')
    return ''


def parse_elapsed(text):
    """Seconds from a `ps -o ETIME` value ([[dd-]hh:]mm:ss), or None."""
    text = (text or '').strip()
    days, _, clock = text.rpartition('-')
    parts = clock.split(':')
    if not (2 <= len(parts) <= 3) or not all(part.isdecimal() for part in parts) or (days and not days.isdecimal()):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds + (int(days) * 86400 if days else 0)


def process_started(shell, pid, now=time.time):
    """When a headset process started, in this PC's seconds since 1970 (its elapsed time read now; 1 s steps), or None.
    Strict mode is decided by when Steam Link really started, not by when the guard first
    saw it (a guard that started late or skipped rounds sees it after SteamVR)."""
    try:
        elapsed = parse_elapsed(shell('ps', '-o', 'ETIME=', '-p', str(pid), check=False))
    except Exception:
        return None
    return None if elapsed is None else now() - elapsed


def fresh_transport(session):
    """Forget the headset's address so the next read finds it again (its ADB port changes when it restarts,
    and the watch kept asking the old one)."""
    try:
        import transport
        transport._recent.clear()
    except Exception:
        pass
    for name, value in (('transport_resolved', False), ('endpoint', None), ('boot', None), ('firmware', None)):
        if hasattr(session, name):
            setattr(session, name, value)


def watch(shell, stop, report=None, sleep=time.sleep, clock=time.monotonic, skip=None, idle=3.0, busy=1.0, slow=10.0, lost=None,
          keep=None, tell=None, steamvr_before=None, fix=None, started=None, paused=None, reopen_safe=None, presence=None, connect_by_hand=None):
    """Until stop() is true: answer Steam Link's permission request beforehand, once, the first time Steam Link is
    seen not running (again after a failed read: the headset was away or restarted); while a Steam Link is starting, look for its immersive task off display 0 and put it
    on display 0, once. A Steam Link that stayed on display 0 for SETTLED_SECONDS is not looked at again. A read
    that fails is a round without an answer, and lost() is called so the next round finds the headset again (it may be on
    another port after a restart). skip() true (the Manager's own session holds the headset) is a round without reading.
    connect_by_hand(), when given, answers whether the Manager's own PC VR connection runs (then nothing is pressed); with the switch
    steamlink_connect_by_hand on (it is off at first, and never on for fix=None) the list of PCs of a Steam Link opened by hand gets its Connect.
    keep(pid), when given, starts a Keeper for each running Steam Link (again if its link to the headset dropped);
    when the keeper closes Steam Link, it is reported and tell(CLOSED_NOTICE) says so in the headset (not after a strict keeper's
    close unless reopen_safe(): then the headset says nothing and the PC window says what happened).
    steamvr_before(seen), when given, says whether a SteamVR server was already running on this PC when a Steam Link was
    first seen (wall-clock time `seen`); that Steam Link's keeper is then strict (see keeper_script). started(pid), when
    given, says when that Steam Link really started (process_started); without an answer the guard's first sight counts.
    paused() true (Restart SteamVR, keepers_paused) stops a running keeper and starts none.
    reopen_safe(), when given and true (Steam Link has the tracking permissions declared, so opening it again to the
    SteamVR that is still running does not fail, and PC VR Direct keeps that SteamVR), makes even a strict keeper say
    CLOSED_NOTICE: the headset never says to open Steam Link again where that can restart the headset.
    fix(name) says whether one of the optional fixes in workarounds.py is switched on (read each time it is needed;
    None = all on, as before the switches existed): steamlink_keeper, steamlink_answer_permissions, steamlink_move_task
    and steamlink_close_permission_request. Switched off, that step is not done at all.
    presence(pid), when given, starts a presence hold (presence_hold.Hold) for a running Steam Link while the optional fix
    steamlink_presence_hold is switched on (on by default, and on for fix=None): one per Steam Link process, released
    when that Steam Link ends, when the switch goes off and when this watch ends; the headset puts the sensor back by itself
    in each case, and also when this process or the PC disappears."""
    def on(name):
        if fix is None:
            return True
        try:
            return bool(fix(name))
        except Exception:
            return False

    process, since, settled, moved, good, asked = None, None, False, set(), None, False
    blocked, closed = None, set()
    keeper, kept, first_seen = None, None, {}
    holding = False
    quick, gave_up, told_off = {}, {}, set()
    holder, releasing, hold_wait = None, [], {}

    def drop_keeper(finished=False):
        nonlocal keeper, holding
        if keeper is not None:
            if finished and hasattr(keeper, 'finish'):
                keeper.finish()
            read_keeper(gone=finished)
            keeper.stop()
            keeper = None
            holding = False

    def read_holders():
        for item in ([holder] if holder is not None else []) + list(releasing):
            if not item.alive():
                item.wait(1.0)
            for word, rest in item.events():
                if report:
                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'presence_hold': (word + ' ' + rest).strip(), 'pid': item.pid})
        releasing[:] = [item for item in releasing if item.alive()]

    def drop_holder():
        nonlocal holder
        if holder is not None:
            holder.release()      # closes the headset's input: it puts the sensor back by itself
            releasing.append(holder)
            holder = None

    def read_keeper(gone=False):
        nonlocal kept, holding
        events = keeper.events() if keeper is not None else []
        # Android can kill the process while freezing Binder. The shell then has
        # nothing to force-stop. Only a confirmed absence after draining its last
        # lines counts, never a broken pipe, a new PID or a keeper we stopped.
        if gone:
            events = [*events, ('gone', None)]
        for kind, reason in events:
            if kind == 'gone' and holding:
                kind, reason = 'closed', 'during_wait'
            if kind in ('held', 'released', 'closed'):
                holding = kind == 'held'
            if kind == 'held' and report:
                report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'steam_link_held': reason, 'pid': keeper.pid})
            if kind == 'closed':
                kept = keeper.pid
                strict = getattr(keeper, 'strict', False)
                if report:
                    report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'steam_link_closed': reason, 'pid': keeper.pid,
                            **({'steamvr_was_running': True} if strict else {})})
                if tell:
                    safe = False
                    if strict and reopen_safe is not None:
                        try:
                            safe = bool(reopen_safe())
                        except Exception:
                            safe = False
                    if safe or not strict:   # «Open it again» must not be said where opening it again can restart the headset
                        tell(CLOSED_NOTICE)

    try:
        while not stop():
            pause = idle
            try:
                read_keeper()
                read_holders()
                if skip is not None and skip():
                    process = None
                else:
                    pid = steam_link_pid(shell)
                    if not pid:
                        process = None
                        drop_keeper(finished=True)
                        drop_holder()
                        if not asked:
                            if on('steamlink_answer_permissions'):
                                answer_permissions(shell, report)
                            asked = True
                    else:
                        if pid != process:
                            process, since, settled, moved, good = pid, clock(), False, set(), None
                            blocked, closed = None, set()
                        try:
                            hold = paused is not None and bool(paused())
                        except Exception:
                            hold = False
                        if keeper is not None and (hold or (keeper.pid == pid and keeper.alive() and not on('steamlink_keeper'))):
                            drop_keeper()   # paused, or switched off while it runs: it ends inside the headset too
                        if keeper is not None and keeper.pid == pid and not keeper.alive() and kept != pid:
                            read_keeper()
                            if kept != pid and getattr(keeper, 'lifetime', lambda: KEEPER_QUICK_SECONDS)() < KEEPER_QUICK_SECONDS:
                                quick[pid] = quick.get(pid, 0) + 1
                                if quick[pid] >= KEEPER_TRIES and pid not in gave_up:
                                    gave_up[pid] = clock()
                                    if report:
                                        report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'pid': pid,
                                                'keeper_failed': str(getattr(keeper, 'reason', 'ended at once'))[:400]})
                                    if tell and pid not in told_off:
                                        told_off.add(pid)
                                        tell(KEEPER_OFF_NOTICE)
                                    drop_keeper()    # the dead one must not count its failures again after the retry
                        if pid in gave_up and clock() - gave_up[pid] >= KEEPER_RETRY_SECONDS:
                            del gave_up[pid]
                            quick[pid] = 0
                        if (keep is not None and not hold and kept != pid and pid not in gave_up
                                and (keeper is None or keeper.pid != pid or not keeper.alive())
                                and on('steamlink_keeper')):
                            read_keeper()
                            shown = keeper is not None and keeper.pid == pid and getattr(keeper, 'rendered', False)
                            drop_keeper()
                            if kept != pid:
                                if pid not in first_seen:
                                    real = None
                                    if started is not None:
                                        try:
                                            real = started(pid)
                                        except Exception:
                                            real = None
                                    first_seen[pid] = real if real is not None else time.time()
                                seen_at = first_seen[pid]
                                strict = False
                                if steamvr_before is not None:
                                    try:
                                        strict = bool(steamvr_before(seen_at))
                                    except Exception:
                                        strict = False
                                options = {**({'rendered': True} if shown else {}), **({'strict': True} if strict else {})}
                                keeper = keep(pid, **options)
                        if presence is not None:
                            wanted = on('steamlink_presence_hold')
                            if holder is not None and (not wanted or holder.pid != pid):
                                drop_holder()
                            if holder is not None and not holder.alive():
                                # Steam Link still runs here, so it ended without holding: say why (read_holders) and try again later.
                                read_holders()
                                hold_wait[pid] = clock() + HOLD_RETRY_SECONDS
                                drop_holder()
                            if wanted and holder is None and clock() >= hold_wait.get(pid, 0.0):
                                try:
                                    holder = presence(pid)
                                except Exception as error:
                                    hold_wait[pid] = clock() + HOLD_RETRY_SECONDS
                                    if report:
                                        report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'pid': pid,
                                                'presence_hold': 'failed to start: ' + str(error)[:200]})
                        if not settled:
                            pause, (blocked, settled, good) = _starting_round(
                                shell, report, clock, since, settled, good, blocked, closed, moved, busy, slow, on,
                                connect=(lambda dump, pid=pid: connect_chooser(shell, pid, dump, report, closed, connect_by_hand))
                                if connect_by_hand is not None and fix is not None else None)
            except Exception:
                asked = False
                if lost is not None:
                    lost()
            sleep(pause)
    finally:
        drop_keeper()
        try:
            drop_holder()
            for item in releasing:
                item.wait(HOLD_FINISH_SECONDS)
            read_holders()
        except Exception:
            pass


def _starting_round(shell, report, clock, since, settled, good, blocked, closed, moved, busy, slow, on=lambda name: True, connect=None):
    """One round while a Steam Link is starting (see watch). Returns (pause, (blocked, settled, good))."""
    pause = busy if clock() - since < STARTING_SECONDS else slow
    dump = shell('dumpsys', 'activity', 'activities', timeout=8)
    verdict, target = look(dump)
    if verdict == 'settled':
        good = clock() if good is None else good
        settled = clock() - good >= SETTLED_SECONDS
    else:
        good = None
    if verdict == 'blocked':
        blocked = clock() if blocked is None else blocked
        if clock() - blocked >= BLOCKED_SECONDS and target not in closed and on('steamlink_close_permission_request'):
            closed.add(target)
            reply = shell('am', 'force-stop', PERMISSION_PACKAGE, check=False)
            if report:
                report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'task': target, 'closed': 'permission request', 'reply': reply})
    else:
        blocked = None
    if verdict == 'move' and target[0] not in moved and on('steamlink_move_task'):
        moved.add(target[0])
        reply = shell('am', 'display', 'move-stack', target[0], '0', check=False)
        if report:
            report({'utc': time.strftime('%H:%M:%S', time.gmtime()), 'task': target[0], 'from': target[1], 'to': 0, 'reply': reply})
    if verdict == 'wait' and connect is not None and on('steamlink_connect_by_hand'):    # the same name as CONNECT_FIX
        connect(dump)    # optional, off at first: press Connect on Steam Link's list of PCs (connect_chooser)
    return pause, (blocked, settled, good)


def reading(session):
    """The watch's way to ask the headset: (shell, lost). The headset may be away when the Manager starts, and its address
    changes when it restarts. A read that raises forgets the old address inside shell(); a read that only comes back empty
    (adb with check=False does not raise when the old port is dead) is reported by the watch through lost().
    Before, the watch stayed on the old port after a restart because nothing ever called fresh_transport."""
    known = {'headset': False}

    def lost():
        known['headset'] = False
        fresh_transport(session)

    def shell(*args, **kwargs):
        try:
            if not known['headset']:
                session.identity()
                known['headset'] = True
            return session.shell(*args, **kwargs)
        except Exception:
            lost()
            raise

    return shell, lost


def reopen_is_safe(shell):
    """Opening Steam Link again to the SteamVR that is still running is safe: the helper declares the tracking permissions, Steam
    Link has them and the person has not switched that fix off (the permissions stay in the headset when
    the fix is switched off, so the headset alone is not the answer)."""
    from tracking_permissions import PERMISSIONS, STEAM_LINK, granted
    from workarounds import enabled
    return bool(enabled('steamlink_tracking_permissions')) and len(granted(shell('dumpsys', 'package', STEAM_LINK, timeout=8))) == len(PERMISSIONS)


def reconcile_udp_rule():
    """At every Manager start, switched-off firewall rules that a Manager made and could not
    remove are cleaned up (combined into one UAC when both need removal). Does nothing, and runs no PowerShell, when
    there are none or when preferences cannot be read."""
    try:
        import udp_rule
        import workarounds
        if workarounds.enabled is workarounds._REAL_ENABLED:
            saved = workarounds.choices()
            if saved is None:
                return {'state': 'preferences unreadable',
                        'udp_rule': {'state': 'preferences unreadable'},
                        'ipv6_rule': {'state': 'preferences unreadable'}}
            udp_on = saved.get('steamlink_udp_rule', workarounds.BY_NAME['steamlink_udp_rule'].default)
            ipv6_on = saved.get('steamlink_ipv6_discovery', workarounds.BY_NAME['steamlink_ipv6_discovery'].default)
        else:
            udp_on = workarounds.enabled('steamlink_udp_rule')
            ipv6_on = workarounds.enabled('steamlink_ipv6_discovery')
        if not udp_on and not ipv6_on and udp_rule._made_path().exists() and udp_rule._ipv6_made_path().exists():
            udp_res, ipv6_res = udp_rule.reconcile_pair(False, False)
            return {'udp_rule': udp_res, 'ipv6_rule': ipv6_res, 'state': udp_res.get('state')}
        udp_res = udp_rule.reconcile(udp_on)
        udp_rule.reconcile_ipv6(ipv6_on)
        return udp_res
    except Exception as error:
        return {'state': 'failed: ' + str(error)[:200]}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', required=True, choices=['watch'])
    parser.parse_args(argv)
    try:
        from session import Session, ANY
        session = Session('home', bridge=False)
        session.firmware_policy = ANY     # reads Android's activity list only; no VR runtime contract
        closed, looking, started = threading.Event(), threading.Event(), []
        connect = session.connect

        def connecting(*args, **kwargs):
            looking.set()
            try:
                return connect(*args, **kwargs)
            finally:
                looking.clear()

        session.connect = connecting

        def wait_for_the_manager():
            sys.stdin.read()
            closed.set()
            if looking.is_set() and not started:
                os._exit(0)      # still looking for the headset (up to 42 s) with nothing running on it: the Manager's window waited for this

        threading.Thread(target=wait_for_the_manager, daemon=True).start()
        print(json.dumps({'success': True, 'result': {'state': 'watching'}}), flush=True)
        log = Path(session.reservation).parent / 'steamlink-guard.log'

        def report(row):
            kind = next((key for key in ('granted', 'steam_link_closed', 'steam_link_held', 'keeper_failed', 'presence_hold', 'connect_pressed', 'connect_cancelled', 'closed')
                         if key in row), 'moved')
            print(json.dumps({kind: row}), flush=True)
            try:
                with log.open('a', encoding='utf-8') as file:
                    file.write(json.dumps(row) + '\n')
            except OSError:
                pass

        shell, lost = reading(session)

        def keep(pid, rendered=False, strict=False):
            import subprocess
            from session import NO_WINDOW
            from workarounds import enabled as fix_on
            # Read when each keeper starts: it holds Steam Link at a pause instead of closing it only when the person
            # switched that fix on (workarounds.py steamlink_keeper_hold; the next Steam Link, not the running one).
            mode = MODE_HOLD if fix_on('steamlink_keeper_hold') else MODE_CLOSE
            started.append('keeper')
            return Keeper(lambda script: subprocess.Popen(
                [str(session.adb), '-s', session.endpoint, 'shell', script], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=NO_WINDOW), pid, rendered, strict, owner='guard', shell=shell, mode=mode)

        def hold(pid):
            import subprocess
            import tempfile
            import presence_hold
            from session import NO_WINDOW

            def push(script, remote):
                with tempfile.TemporaryDirectory() as folder:
                    local = Path(folder) / 'pfdm-presence-hold.sh'
                    local.write_bytes(script.encode('ascii'))
                    session.adb_run('push', str(local), remote, timeout=30)

            started.append('hold')
            return presence_hold.Hold(lambda remote, number: subprocess.Popen(
                [str(session.adb), '-s', session.endpoint, 'shell', '-T', 'sh', remote, number], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                creationflags=NO_WINDOW), push, pid, tag=pc_tag())

        def steamvr_before(seen):
            """A vrserver.exe on this PC created before `seen` (seconds since 1970)."""
            from steamlink import pc_processes
            limit = int((seen + 11644473600) * 10_000_000)   # Windows FILETIME, as pc_processes gives it
            return any(int(item['Created']) < limit for item in pc_processes(('vrserver.exe',)))

        def reopen_safe():
            """Steam Link has the tracking permissions declared: the same test as PC VR Direct's _reconnect_safe."""
            return reopen_is_safe(shell)

        def manager_connecting():
            return chooser_reservation(Path(session.reservation))

        def tell(text):
            from types import SimpleNamespace
            from headset_notice import tell as notice
            notice(SimpleNamespace(shell=shell), text)

        # It runs during the Manager's own sessions too: a person can open Steam Link while the mirror is on, and
        # Connect's own repair is the same move.
        from workarounds import enabled
        threading.Thread(target=reconcile_udp_rule, daemon=True).start()   # may wait for Windows' question
        end_old_keepers(shell)   # a guard before this one may have fallen with its keeper still inside the headset
        watch(shell, closed.is_set, report=report, sleep=closed.wait, lost=lost, keep=keep, tell=tell,
              steamvr_before=steamvr_before, fix=enabled, started=lambda pid: process_started(shell, pid),
              paused=keepers_paused, reopen_safe=reopen_safe,
              connect_by_hand=manager_connecting, presence=hold)
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
