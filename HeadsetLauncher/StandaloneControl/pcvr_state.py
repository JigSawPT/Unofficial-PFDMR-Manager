"""Does the headset show the PC VR picture now?

"Connected" means the Manager accepted the link (steamlink.py); it stays connected on purpose when Steam Link
leaves the front. "Connected" is not a picture: the headset may have gone to sleep, and a person looking at the PC VR
Direct window would have no way to see it. This reads the headset once and says
yes, no (and why) or unknown. Read only: Android's own state and logs, never the VR runtime's dump. Importing is inert.

`picture_now` says that Steam Link's picture is in front in the headset. It does not say that the displays are lit.
"""
import re

from session import utc

STEAM_LINK = 'com.valvesoftware.steamlinkvr'
SYSTEM = ('com.yvr.', 'com.android.', 'android')
RENDERED = '[SceneStream] Stream was rendered, transitioning to STREAM_SCENE_STATE_STREAMING'
UNFOCUSING = '[SceneStream] Began unfocusing'
ENDS = ('STOPPING', 'IDLE', 'EXITING', 'LOSS_PENDING')


def front_app(activities):
    """Package of the activity Android reports as top resumed on the headset's own display (0), or None."""
    block = re.search(r'(?ms)^Display #0 \(activities[^\n]*\n(.*?)(?=^Display #|^ActivityTaskSupervisor state:|\Z)', activities or '')
    found = block and re.search(r'topResumedActivity=ActivityRecord\{\S+ u0 ([\w.]+)/', block[1])
    return found[1] if found else None


def follow(memory, client_log, pid, runtime_focus):
    """Bring `memory` up to date with the log lines written since the last reading; True while the picture shows. A new Steam
    Link process starts over. `runtime_focus` answers whether the VR runtime's focus is on this process; it is a slow reading,
    asked only when Steam Link's own log does not settle it."""
    if memory.get('pid') != pid:
        memory.clear()
        memory.update(pid=pid, state=None, scene=False, seen=False, leaving=False)
    for line in (client_log or '').splitlines():
        moved = re.search(r'Session transition to XR_SESSION_STATE_([A-Z_]+)', line)
        if moved:
            memory['state'] = moved[1]
            if moved[1] in ENDS or moved[1] == 'READY':
                memory['scene'] = False          # that XR session is over, or a new one starts: it needs its own scene
            if moved[1] == 'FOCUSED':
                memory['leaving'] = False
            elif memory['scene'] and moved[1] in ('VISIBLE', 'SYNCHRONIZED'):
                # Steam Link's own question "Confirm exit Steam Link" over the picture leaves
                # Steam Link at VISIBLE, still the app in front and with the runtime's focus.
                memory['leaving'] = True
        elif UNFOCUSING in line:
            memory['leaving'] = True
        elif RENDERED in line:
            memory.update(scene=True, leaving=False, seen=memory['seen'] or memory['state'] == 'FOCUSED')
    # Steam Link's own log can stop at READY while it shows its picture; the runtime's focus says it then.
    shows = memory['scene'] and not memory['leaving'] and (
        memory['state'] == 'FOCUSED' or (memory['state'] in ('READY', 'SYNCHRONIZED', 'VISIBLE') and runtime_focus()))
    memory['seen'] = memory['seen'] or shows
    return shows


def judge(*, name, awake, front, package, pid, lost, shows, state, seen, covered=False, label=lambda package: package):
    """('yes' | 'no' | 'unknown', why) from facts read at the same moment."""
    if not awake:
        return 'no', 'The headset is asleep.'
    if not pid:
        return 'no', name + ' is not open in the headset.'
    if lost:
        return 'no', 'Lost Tracking is on the headset\'s screen.'
    if front and front.startswith(SYSTEM):
        return 'no', 'The headset\'s Home or one of its menus is in front.'
    if front and front != package:
        return 'no', label(front) + ' is in front in the headset.'
    if package != STEAM_LINK:
        return 'unknown', name + ' is in front. The Manager cannot tell whether it shows the PC.'
    if shows:
        return 'yes', ''
    if covered and state in ('VISIBLE', 'SYNCHRONIZED'):
        return 'no', 'A menu or a question of the headset is over the picture.'
    if state in ENDS:
        return 'no', name + ' is in the background, as after pressing Home.'
    return 'unknown', name + (' is in front, but its picture is not confirmed.' if seen else ' has not shown its picture yet.')


def read(s, *, package=STEAM_LINK, name='Steam Link', memory=None, lost_age=None):
    """One reading of the headset. `memory` (a dict the caller keeps) makes the next reading ask only for newer log lines."""
    from app_catalog import app_label
    from steamlink_guard import newest_pid
    memory = {} if memory is None else memory
    facts = s.shell("date +%s.%N; dumpsys power | grep mWakefulness=; echo pid=$(pidof " + package + "); "
                    "dumpsys activity activities | grep -E '^Display #|topResumedActivity='")
    stamp = re.match(r'\d{10}\.\d+', facts or '')
    wake = re.search(r'mWakefulness=(\w+)', facts or '')
    if not stamp or not wake:
        raise RuntimeError('The headset did not answer the reading.')
    pid = newest_pid((re.search(r'(?m)^pid=(.*)$', facts) or ['', ''])[1])
    awake = wake[1] == 'Awake'
    shows = False
    if pid and package == STEAM_LINK:
        since = '-T ' + memory['since'] + ' ' if memory.get('pid') == pid and memory.get('since') else ''
        client = s.shell(f"logcat -d {since}--pid={pid} -s steamlinkvr:I | grep -F -e 'XR_SESSION_STATE_' -e '[SceneStream]'", check=False)

        def runtime_focus():
            moves = re.findall(r'Update focus \[(\d+) -> (\d+)\]', s.shell(
                "logcat -d -s ClientMgr:I | grep -F 'Update focus [' | tail -1", check=False) or '')
            return bool(moves) and moves[-1][1] == pid
        shows = follow(memory, client, pid, runtime_focus)
        memory['since'] = stamp[0]
    if lost_age is None:
        from tracking import lost_card_age as lost_age
    lost = awake and lost_age(s, now=float(stamp[0])) is not None
    now, why = judge(name=name, awake=awake, front=front_app(facts), package=package, pid=pid, lost=lost, shows=shows,
                     state=memory.get('state'), seen=memory.get('seen'), covered=memory.get('leaving', False), label=app_label)
    return {'picture_now': now, 'why': why, 'picture_seen': bool(memory.get('seen')), 'headset_awake': awake,
            'front_app': front_app(facts), 'lost_tracking': lost, 'xr_state': memory.get('state'), 'read_utc': utc(),
            'followed': dict(memory)}


def no_answer():
    return {'picture_now': 'unknown', 'why': 'The headset is not answering.', 'picture_seen': None, 'headset_awake': None,
            'front_app': None, 'lost_tracking': None, 'xr_state': None, 'read_utc': utc(), 'followed': {}, 'answered': False}


def line(reading):
    """The sentence the PC VR Direct window shows under "connected"; '' while there is nothing sure to say."""
    if not reading:
        return ''
    if reading['picture_now'] == 'yes':
        return 'Picture in the headset now: yes.'
    if reading['picture_now'] == 'no':
        return 'Picture in the headset now: no. ' + reading['why']
    if reading.get('answered') is False:
        return 'Picture in the headset now: unknown. ' + reading['why']
    return ''
