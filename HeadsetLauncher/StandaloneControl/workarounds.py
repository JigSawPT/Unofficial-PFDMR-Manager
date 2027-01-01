"""The Manager's optional fixes for other people's faults, each with its own switch; importing is inert.

No fix runs for ever behind the person's back: one day the fault may be fixed upstream and the Manager would be
patching something that no longer exists. So every fix here has a name, one sentence on what it fixes, where the
fault was seen, what goes wrong without it, and a switch. It may be on by
default when it is a limit of today's firmware or app. Switched off, the Manager behaves exactly as without it.

This is the one list of fixes (codes F01-F31). The window's list ("Manager functions and fixes") reads list_all().

Where each choice is kept:
  - the fixes that had no switch before keep it in HeadsetLauncher/state/workarounds.json ({"<name>": true|false});
    a name not in the file has its default. A fix that is only a proposal (available False) is always off, whatever
    the file says. A damaged file switches every fix kept there off (it never brings back
    fixes the person switched off) and is kept beside as workarounds.json.damaged-<time>; the file is written whole
    or not at all. A file Windows will not let be read is never taken for a
    damaged one or for the values of origin: the write stops and says so. The
    place that does the fix reads enabled(name) each
    time it runs (`enabled('<name>')` in Python, `WorkaroundsState.On(folder, "<name>", default)` in the launcher).
  - the fixes that already had a switch elsewhere keep it there (store and key below): Headset settings, Advanced
    settings, Headset care. One choice, two views; nothing is copied. The place that does the fix reads that file as
    before (reads below).
  Each fix names in reads the modules that read its switch. A test fails when a fix is read
  anywhere else or not in one of them (calls in the code itself, not comments or docstrings), or when a place reads a
  name not listed here; for the fixes kept elsewhere, the key must be a string in the code of the modules named.

Always on, with no switch: the core of every
session, F10 keep the headset awake during sessions (pfdm-awake-lease.sh), F22 bring the app forward after the virtual
controllers connect, F23 wait for the physical controllers to switch off, F24 hand tracking off while virtual
controllers run. Switched off, sessions stop working; F10 cannot be switched off without redesigning the session owner.
They are not fixes of the list: the window says what each does and why it has no switch in a part of its own, below the
groups ("Always on: what the Manager does automatically"); its texts are ALWAYS_ON below, in a person's words, and list in the reply
of --list ("always_on").
Why F22 and F24 exist:
  F22: the Home -> app focus cycle, keeping the app's process, was part of the sequence with which an already open
       DeoVR took the simulated controller. That the cycle is needed is a deduction: no run without it was recorded.
  F24: deduction. With hand tracking off the headset's input device is the controllers: the effective input device
       (Binder 19) read 0 before, 1 (controllers) during a session with hand tracking off, and 2 (hands) after. No
       session with hand tracking left on was recorded.

Not fixes, so not listed: PC VR Direct's check that Steam Link showed video before it says Connected (a truth check,
steamlink.py no_video), the diagnostic copy flag PFDM_STEAMLINK_DIAGNOSTIC, and the Manager's own product
functions (the Home restart for our own widget, Apply and restart Home, Anti-fog, Fix tracking, SOS...).

Each fix reads, in the window, as: the problem (title, fixes: what happens), the Manager's solution (solution) and the
versions where the problem was seen (seen). The four fixes that change the headset for good are shown apart, under their
own heading (group STAYS). Steam Link's pause is one choice (wait, close or nothing, PAUSE_OPTIONS) kept in the two
switches steamlink_keeper and steamlink_keeper_hold, so every reader of those keys keeps working; PAUSE_DEFAULT is the
recommended choice and the one place to change it.

"Turn all fixes off" and "Back to recommended" never touch the fixes that change the headset for good (permanent):
finding the headset again after a Wi-Fi drop, keeping this PC allowed (it would bring back Android's 7-day expiry),
overnight always-on, and applying the power mode again after a restart. Those change one at a time, by the person.

Command line:  python workarounds.py --list
               python workarounds.py --set <name> on|off      (steamlink_keeper also takes wait|close|nothing)
               python workarounds.py --all-off           (every fix off, except the permanent ones)
               python workarounds.py --recommended       (every fix back to its default, except the permanent ones)
               python workarounds.py --my-choices        (every fix back to what it was before the last --all-off)
"""
import argparse
import json
import os
import sys
import time
import uuid
from collections import namedtuple

FILE = 'workarounds.json'
READ_WAIT = 2.0       # seconds a write waits for a program that holds the file open before it gives up
# What the fixes were before the last "Turn all fixes off", for "Back to my choices" (Back to recommended could put the
# level view from Follow head to Off).
SAVED_FILE = 'workarounds-before-off.json'

STEAM_LINK = 'PC VR: Steam Link and Virtual Desktop'
AWAKE = 'Keeping the headset awake and reachable'
VIEW = 'The view and tracking in the headset'
APPS = 'Apps'
STAYS = 'Changes that stay on the headset'
CONTROL = 'Control window on this PC'
GROUPS = (STEAM_LINK, AWAKE, CONTROL, VIEW, APPS, STAYS)

# One line about each group, shown under its heading in the window.
GROUP_ABOUT = {
    STEAM_LINK: 'For games that run on the PC and show in the headset through Steam Link or Virtual Desktop.',
    AWAKE: 'For the headset going to sleep, its Wi-Fi, and the PC reaching it.',
    CONTROL: 'For Cursor mode and Motion controllers mode on Windows.',
    VIEW: 'For what you see in the headset and how it follows your head.',
    APPS: 'For apps that run inside the headset.',
    STAYS: 'These are not changed by the "Turn all fixes off", "Back to recommended" or "Back to my choices" buttons. They change the headset for good, '
           'until you switch them off here. Change each one yourself.',
}

# The window has one tab per scenario, with no scroll, and in each tab the fixes go from the one you
# notice most to the one you notice least. A fix is in exactly one tab; the fixes that change the headset for good (permanent) are shown
# in a box of their own in the second tab, with a sentence that the three buttons do not change them. The fifth tab, Always on, is
# not a list of fixes (ALWAYS_ON below).
TABS = (
    ('Steam Link and PC VR',
     ('steamlink_keeper', 'steamvr_keep_open', 'pcvr_fresh_steamvr', 'steamlink_tracking_permissions', 'steamlink_move_task',
      'steamlink_close_permission_request', 'steamlink_answer_permissions', 'steamlink_udp_rule', 'pcvr_retry',
      'pcvr_hand_tracking_off', 'pcvr_startup_dashboard', 'vd_close_streamer', 'steamlink_presence_hold',
      'steamlink_connect_by_hand')),
    ('Headset and connection',
     ('headset_wifi_awake', 'steamlink_ipv6_discovery', 'pause_box_discovery', 'keep_apps_running', 'screens_sleep_again',
      'wifi_reconnect', 'keep_pc_allowed', 'overnight_always_on', 'power_reapply')),
    ('View', ('steady_resting_view', 'level_view', 'recover_lost_tracking', 'pcvr_lost_tracking_watch', 'tracking_reach_6dof')),
    ('Apps and this PC', ('clean_leftover_windows', 'control_window_wake')),
)
ALWAYS_ON_TAB = 'Always on'


def tab_of(name):
    """(tab number, rank inside it) of a fix, from TABS; (len(TABS) - 1, 99) for one that is in none (a test keeps that from happening)."""
    for number, (_title, names) in enumerate(TABS):
        if name in names:
            return number, names.index(name)
    return len(TABS) - 1, 99


# F10, F22, F23 and F24 stay without a switch; the window says what each does and why it has none
# (title: what happens; does: what the Manager does; why: why there is no switch). F22 and F24 are deductions, said as such:
# the reasons are the ones written in the top docstring, in a person's words.
ALWAYS_ON_HEADING = 'Always on: what the Manager does automatically'
ALWAYS_ON_ABOUT = ('These actions run automatically when needed, depending on how you use the headset. '
                   'They are essential for the features that rely on them and cannot be switched off. They are listed here so you know what the Manager does and why.')
AlwaysOnItem = namedtuple('AlwaysOnItem', 'code title does why')
ALWAYS_ON = (
    AlwaysOnItem('F10', 'All sessions · The headset stays awake during a session',
                 'While a session runs, the Manager keeps the headset awake, so it does not fall asleep in the middle of it.',
                 'Without it sessions stop working. It is part of how every session is held together, so it cannot be switched off.'),
    AlwaysOnItem('F22', 'Virtual controllers only · Your app comes back to the front when the virtual controllers connect',
                 'When the virtual controllers connect, the Manager sends the headset to its Home and straight back to your app, '
                 'so the app picks the virtual controllers up.',
                 'An app that was already open took the virtual controllers this way.'),
    AlwaysOnItem('F23', 'Virtual controllers only · The Manager waits for your controllers to be switched off',
                 'Before the mouse and keyboard take the place of your controllers, the Manager asks you to switch them off '
                 'and waits until they are off.',
                 'A controller that is on keeps the control, and this PC cannot control the headset until it is off. '
                 'Without the wait the session does not work, so it has no switch.'),
    AlwaysOnItem('F24', 'Virtual controllers only · Hand tracking is off while the virtual controllers run',
                 'While the virtual controllers run, the Manager turns hand tracking off, and puts it back as it was when they stop.',
                 'With hand tracking off, the headset follows the virtual controllers instead of your hands.'),
)


def always_on():
    """The part of the window that says what every session does, for the reply of --list."""
    return {'heading': ALWAYS_ON_HEADING, 'about': ALWAYS_ON_ABOUT, 'tab': ALWAYS_ON_TAB,
            'items': [{'title': item.title, 'does': item.does, 'why': item.why} for item in ALWAYS_ON]}


# Coming back to Steam Link quickly can restart the headset. One choice, kept in two switches that the rest of the
# Manager already reads: steamlink_keeper (Steam Link is closed or paused when it leaves the screen) and
# steamlink_keeper_hold (paused instead of closed). wait = keeper on + hold on, close = keeper on + hold off,
# nothing = keeper off. Waiting is the recommended choice; the
# defaults of both switches follow PAUSE_DEFAULT, and a choice the person already saved stays as it is.
PAUSE_OPTIONS = (('wait', 'Wait about 3 seconds when you come back'), ('close', 'Close Steam Link'),
                 ('nothing', 'Do nothing'))
PAUSE_DEFAULT = 'wait'      # proved on the headset; a choice already saved stays
PAUSE_FIX = 'steamlink_keeper'
PAUSE_HOLD = 'steamlink_keeper_hold'

# store 'workarounds': this module's own file. The others are the files the Manager already kept these choices in.
# title: the problem or the scenario, in the person's words. fixes: what happens (the fault and what it costs the person).
# solution: what the Manager does, and what that costs. seen: the versions where the fault was seen.
# options: ((value, label), ...) for a fix that is one choice instead of one switch. hidden: kept in the list for the
# code that reads it, never shown as a row of its own.
Fix = namedtuple('Fix', 'name title fixes seen default available group code store key permanent effect reads '
                        'solution options hidden kind',
                 defaults=(STEAM_LINK, '', 'workarounds', None, False, 'now', (), '', (), False, ''))

# The fixes good with any version are shown apart from those for the versions where a
# fault was seen. ANY_VERSION: it helps whatever the version (a limit of how the headset or Windows works, or simply
# tidier). SOME_VERSIONS: it works around a fault seen on the versions in seen; a newer version may fix the fault, and
# then the fix can be switched off. The kind of each fix is set once, in KINDS below.
ANY_VERSION = 'any'
SOME_VERSIONS = 'versions'

# The versions the recommendations stand on: the newest Steam Link and SteamVR tried on the headset.
# Change it here when a newer version has been tried with the fixes.
TESTED_ON = 'headset software D3_4.7.0.191, Steam Link 2.0.25 (5002627) and SteamVR 2.19.6 (startup menu, and SteamVR closing 30 seconds after Steam Link leaves, on SteamVR 2.19.7)'

REGISTRY = (
    # ----- PC VR: Steam Link and Virtual Desktop -----
    Fix('steamlink_answer_permissions',
        'Answer Steam Link\'s location and notification request for you, so it cannot get stuck or restart the headset',
        'The request shows inside the headset, where nobody can answer it. Steam Link can get stuck, or the headset '
        'can restart.',
        'headset software D3_4.7.0.190/191; Steam Link 2.0.25; 1 December 2026', True, True,
        solution='The Manager allows location and notifications for Steam Link before it starts, so the request never shows. '
        'Android keeps this answer, also after the Manager is closed or removed.',
        code='F01',
        reads=(('FixesPanel.cs', 'steamlink_answer_permissions'), ('StandaloneControl/apk_install.py', 'steamlink_answer_permissions'), ('StandaloneControl/hub_control.py', 'steamlink_answer_permissions'), ('StandaloneControl/steamlink.py', 'steamlink_answer_permissions'), ('StandaloneControl/steamlink_guard.py', 'steamlink_answer_permissions'))),
    Fix('steamlink_move_task',
        'Move Steam Link back to the headset display when it opens on a flat window, so the game shows in the headset',
        'About one opening in seven, Steam Link opens on its own flat window and its VR view never reaches SteamVR. '
        'You see no game in the headset.',
        'headset software D3_4.7.0.190; Steam Link 2.0.25; 22 November 2026', True, True,
        solution='The Manager moves Steam Link\'s VR view back onto the headset display.', code='F02',
        reads=(('FixesPanel.cs', 'steamlink_move_task'), ('StandaloneControl/hub_control.py', 'steamlink_move_task'), ('StandaloneControl/steamlink.py', 'steamlink_move_task'), ('StandaloneControl/steamlink_guard.py', 'steamlink_move_task')), effect='next connection'),
    Fix('steamlink_close_permission_request',
        'Close the permission request that stays in front of the game, so the game shows',
        'The request for eye and face permission can stay over Steam Link\'s VR view. The game then waits behind it '
        'for ever and does not show.',
        'headset software D3_4.7.0.191; Steam Link 2.0.25 (5002532, 5002627); 4 and 11 December 2026', True, True,
        solution='The Manager closes the request so the game can show.', code='F03',
        reads=(('FixesPanel.cs', 'steamlink_close_permission_request'), ('StandaloneControl/hub_control.py', 'steamlink_close_permission_request'), ('StandaloneControl/steamlink_guard.py', 'steamlink_close_permission_request')), effect='next connection'),
    Fix(PAUSE_FIX,
        'Wait or close Steam Link when you leave it, so coming back too quickly cannot restart the headset',
        'During a game you leave Steam Link (the cameras with a double press of the top button, the Home menu, the '
        'crown, sleep) and come back within about 2 seconds. The headset can restart.',
        'headset software D3_4.7.0.191; Steam Link 2.0.25 (5002532 and 5002627); SteamVR 2.19.6 (27305959); '
        '10 to 12 December 2026', True, True,
        solution='You choose:\n'
                 '• Wait about 3 seconds when you come back: Steam Link stays open. Coming back fast takes about 3 '
                 'seconds longer; coming back later has no wait.\n'
                 '• Close Steam Link: the Manager closes it when it leaves the screen and says so in the headset. '
                 'Open it again from the headset; your game keeps running on the PC.\n'
                 '• Do nothing: the headset does as it does on its own, and it can restart.',
        code='F07a', options=PAUSE_OPTIONS,
        reads=(('FixesPanel.cs', 'steamlink_keeper'), ('StandaloneControl/hub_control.py', 'steamlink_keeper'), ('StandaloneControl/steamlink.py', 'steamlink_keeper'), ('StandaloneControl/steamlink_guard.py', 'steamlink_keeper')), effect='next connection'),
    Fix(PAUSE_HOLD,
        'Wait instead of closing Steam Link when you leave it (part of the choice above)',
        'The second half of the choice above: pause Steam Link for about 3 seconds instead of closing it.',
        'headset software D3_4.7.0.191, Steam Link 2.0.25 (5002627), SteamVR 27305959, 12 December 2026',
        PAUSE_DEFAULT == 'wait', True,
        solution='Chosen with the choice above ("Wait about 3 seconds when you come back").',
        code='F07f', hidden=True,
        reads=(('StandaloneControl/hub_control.py', 'steamlink_keeper_hold'), ('StandaloneControl/steamlink.py', 'steamlink_keeper_hold'), ('StandaloneControl/steamlink_guard.py', 'steamlink_keeper_hold')), effect='next connection'),
    Fix('steamlink_tracking_permissions',
        'Give Steam Link the permissions it asks for, so opening it again to a running SteamVR cannot restart the headset',
        'Steam Link asks for permissions the headset software does not define, so its request opens at every start. '
        'Opening Steam Link again to a running SteamVR could then restart the headset.',
        'headset software D3_4.7.0.191; Steam Link 5002532 and 5002627; 11 December 2026', True, True,
        solution='The Manager\'s helper app on the headset gives Steam Link those permissions before PC VR Direct opens it. '
                 'Switching this off does not take them away: they stay until the helper is removed. Then, when Steam '
                 'Link closes, PC VR Direct ends the connection and closes SteamVR.', code='F07b',
        reads=(('StandaloneControl/tracking_permissions.py', 'steamlink_tracking_permissions'), ('StandaloneControl/steamlink.py', 'steamlink_tracking_permissions'), ('StandaloneControl/steamlink_guard.py', 'steamlink_tracking_permissions')), effect='next connection'),
    Fix('pcvr_fresh_steamvr',
        'Keep SteamVR and your game when Steam Link closes, so connecting again cannot restart the headset',
        'When Steam Link\'s permission request opened on a connection to a SteamVR that was already running, the '
        'headset restarted.',
        'headset software D3_4.7.0.191; Steam Link 5002532 and 5002627; SteamVR 2.19.6; 10-11 December 2026', True, True,
        solution='When Steam Link closes in the headset and the helper app\'s permissions are in place (then it is safe), '
                 'PC VR Direct keeps SteamVR and your game and tells you to open Steam Link again. They stay only with '
                 '"Keep SteamVR and your game open when Steam Link leaves the headset" on; without it SteamVR closes them '
                 'by itself after 30 seconds. Without the permissions, PC VR Direct ends the connection and closes '
                 'SteamVR, so the next connection starts a new one.', code='F07c',
        reads=(('StandaloneControl/steamlink.py', 'pcvr_fresh_steamvr'),)),
    # F31: SteamVR's own wait before it quits, set to Never (steamvr_keep_open.py).
    Fix('steamvr_keep_open',
        'Keep SteamVR and your game open when Steam Link leaves the headset, so you can go back to your game',
        'When Steam Link leaves the headset (closed, the headset asleep, the Wi-Fi gone), SteamVR closes itself and your '
        'game 30 seconds later, and the game is lost.',
        'SteamVR 2.19.7; Steam Link 2.0.25 (5002627); 14 and 15 December 2026', True, True,
        solution='The Manager sets SteamVR\'s own "On disconnect, exit SteamVR after" to Never, while SteamVR is closed. '
                 'SteamVR and your game then stay open until you close them: press the "Close SteamVR" or "Disconnect" button in PC VR '
                 'Direct. Switched off, the setting goes back as it was. ' + 'This stays on your PC until you press "Remove '
                 'everything the Manager added to this PC", in the Manager menu.',
        code='F31', reads=(('StandaloneControl/steamlink.py', 'steamvr_keep_open'),)),
    Fix('steamlink_udp_rule',
        'Allow SteamVR through the Windows firewall for your headset, to reduce the risk of error 450',
        'Windows can treat the headset\'s picture as coming from a public network even when this PC\'s network is '
        'private, and SteamVR\'s own firewall rules only cover private networks. On some PCs Steam Link then shows '
        '"Host not responding, error 450".',
        'Windows 11; SteamVR 2.19.6; Steam Link 5002532 and 5002627; 11 December 2026', True, True,
        solution='Where this PC\'s rules would cause it, the Manager asks (Windows asks you to allow it) and adds a '
                 'firewall rule only for SteamVR, for devices on the same network as this PC. It asks again, at the next PC VR Direct '
                 'connection, if this PC\'s address changes. Switched off, the rule is '
                 'removed; switched on again, it is put back at once (Windows asks). This stays on your PC until you '
                 'press "Remove everything the Manager added to this PC", in the Manager menu.', code='F07e',
        reads=(('StandaloneControl/steamlink.py', 'steamlink_udp_rule'), ('StandaloneControl/steamlink_guard.py', 'steamlink_udp_rule'))),
    Fix('steamlink_ipv6_discovery',
        'Block direct IPv6 discovery between Steam and your headset, to reduce the risk of error 450',
        'Steam can answer the headset over IPv6 while SteamVR only sends the picture over IPv4. Steam Link then shows '
        '"Host not responding, error 450" and no picture.',
        'Windows 11; Steam Link 2.0.25 (5002627); 13 December 2026', True, True,
        solution='With your permission, the Manager adds Windows firewall rules for IPv6 discovery only. '
                 'It also stops the IPv6 announcement Steam sends to the whole network; other devices still find this PC by IPv4. '
                 'They are there while IPv6 is off on this PC too, so switching it on later brings no error. '
                 'Switched off, the rules are removed; switched on again, they are put back at once '
                 '(Windows asks). This stays on your PC until you press "Remove everything the Manager added to this PC", in the '
                 'Manager menu.', code='F29',
        reads=(('StandaloneControl/steamlink.py', 'steamlink_ipv6_discovery'), ('StandaloneControl/steamlink_guard.py', 'steamlink_ipv6_discovery'))),
    Fix('steamlink_presence_hold',
        'Keep the headset awake when you take it off during PC VR, so Steam Link or Virtual Desktop stays ready when you put it back on',
        'Taken off during PC VR or with Steam Link open, the headset goes to sleep, Steam Link pauses and SteamVR can close.',
        'headset software D3_4.7.0.191; Steam Link 2.0.25 (5002532 and 5002627); 11 and 15 December 2026', True, True,
        solution='Take the headset off during a PC VR Direct connection or with Steam Link open and it stays awake, so it is ready when '
                 'you put it back on. It uses more battery. Disconnect in PC VR Direct, closing a Steam Link you opened yourself, or switching this off lets the '
                 'headset sleep again. With the headset app installed, this also works for Steam Link with the Manager closed.',
        code='F07d',
        reads=(('FixesPanel.cs', 'steamlink_presence_hold'),
               ('Mouse/owner.py', 'steamlink_presence_hold'),
               ('StandaloneControl/hub_control.py', 'steamlink_presence_hold'),
               ('StandaloneControl/steamlink_guard.py', 'steamlink_presence_hold'))),
    Fix('pcvr_retry',
        'Restart the Home menu and connect again when a Steam Link start fails, so apps keep opening',
        'Connecting again works, but after a failed try the Home menu can stop opening app windows until it restarts.',
        'headset software D3_4.7.0.190; Steam Link 2.0.25; 11, 15 and 16 November 2026', True, True,
        solution='The Manager closes the failed try, restarts the Home menu and connects again: twice for Steam Link, '
                 'once for Virtual Desktop. Without it, you press the "Connect" button again yourself.', code='F04',
        reads=(('StandaloneControl/steamlink.py', 'pcvr_retry'),),
        effect='next connection'),
    Fix('pcvr_hand_tracking_off',
        'Turn Steam Link\'s hand tracking off during the connection, so games use the virtual controllers',
        'With hand tracking on, Steam Link adds hands of its own, and games use them instead of the Manager\'s virtual '
        'controllers.',
        'Steam Link with SteamVR on Windows; 11 November 2026 (three games)', True, True,
        solution='The Manager turns hand tracking off in SteamVR\'s settings for the connection and puts it back after.',
        code='F05',
        reads=(('StandaloneControl/emulated_controllers.py', 'pcvr_hand_tracking_off'),),
        effect='next connection'),
    Fix('pcvr_startup_dashboard',
        'Close the SteamVR menu if it opens over the first game, so you do not have to choose Resume Game',
        'The first game can start behind the SteamVR menu. You have to choose Resume Game or press System.',
        'SteamVR 2.19.7 with Virtual Desktop 1.34.25 or Steam Link 2.0.25, 12 December 2026', True, True,
        solution='The Manager closes the menu once if SteamVR opened it at startup and left it over the first game.',
        code='F27', effect='next connection',
        reads=(('StandaloneControl/steamvr_dashboard.py', 'pcvr_startup_dashboard'),)),
    Fix('vd_close_streamer',
        'Close the Virtual Desktop Streamer when the connection ends, so your monitors go back as they were',
        'While the Virtual Desktop Streamer runs, Windows keeps every monitor on and extended and can change the main '
        'one. After a connection the monitors stay that way and the Streamer stays open.',
        'Virtual Desktop Streamer on Windows 11; 19 and 24 November 2026', True, True,
        solution='The Manager closes the Streamer it opened when the connection ends. A Streamer that was already '
                 'running is never closed.', code='F06',
        reads=(('StandaloneControl/virtualdesktop.py', 'vd_close_streamer'),)),

    # F28: not a fault of a version but a function, off at first. Why it exists: Steam Link
    # opened by hand shows its list of PCs in a flat window that can look empty.
    Fix('steamlink_connect_by_hand',
        'Press the "Connect" button for you when you open Steam Link by hand, so you do not wait on its list of PCs',
        'When you open Steam Link from the headset, its list of PCs can look empty. You have to point at it and press the "Connect" button.',
        'headset software D3_4.7.0.191; Steam Link 2.0.25 (5002627); 13 December 2026', False, True,
        solution='The Manager presses Connect for you a few seconds after Steam Link opens. It leaves it alone if you pressed first, '
                 'or while the Manager is making its own PC VR connection. With more than one PC, it connects the selected one.',
        code='F28',
        reads=(('StandaloneControl/steamlink_guard.py', 'steamlink_connect_by_hand'),)),

    # ----- Keeping the headset awake and reachable -----
    Fix('headset_wifi_awake',
        'Keep the headset\'s Wi-Fi awake, to stop short stalls and a jerky picture',
        'The headset\'s Wi-Fi goes to sleep between bursts of data. You see short stalls and a jerky picture when PC VR '
        'starts and when you go back to the Home menu.',
        'headset software D3_4.7.0.191; 16 November 2026 (ping 60 ms, 3 ms with it)', True, True, group=AWAKE,
        solution='The Manager keeps the headset\'s Wi-Fi awake. Headset settings → Wi-Fi & Diagnostics chooses when: during '
                 'sessions, PC VR, or whenever the Manager is open.',
        code='F08',
        reads=(('FixesPanel.cs', 'headset_wifi_awake'), ('StandaloneControl/wifi_latency.py', 'headset_wifi_awake'))),
    Fix('pause_box_discovery',
        'Pause the Dream Box search during sessions, to stop the picture stalling every 7.5 seconds if you do not use a Dream Box',
        'The headset looks for a Dream Box about every 7.5 seconds, and the stream stops or halves for a moment each '
        'time.',
        'headset software D3_4.7.0.191; 20 November 2026', False, True, group=AWAKE,
        solution='The Manager pauses that search during sessions. It comes back when the session ends.', code='F09',
        store='advanced', key='pause_box_discovery', effect='next session',
        reads=(('StandaloneControl/box_discovery.py', 'pause_box_discovery'),)),
    # F11 evidence: Mount state fixed at 1 with 0 drops to 0 during a real session with DeoVR, mount lost
    # after about 0.8 s without it (base read on D3_4.7.0.191).
    Fix('keep_apps_running',
        'Keep apps running when the headset rests on the desk, so they do not pause',
        'Resting on the desk, the headset thinks nobody is wearing it and pauses apps within a second.',
        'headset software D3_4.7.0.191; 29 November 2026', True, True, group=AWAKE,
        solution='The Manager keeps apps running while the headset is off your head, for as long as a session lasts.',
        code='F11',
        store='session_options', key='keep_apps_running', effect='next session',
        reads=(('Mouse/owner.py', 'keep_apps_running'),)),
    Fix('screens_sleep_again',
        'Press sleep again when the screens stay on after a session, so they go off',
        'After a session the headset screens sometimes stayed on for a few seconds after the sleep key.',
        'headset software D3_4.7.0.190/191; 21 and 22 November 2026 (2 sessions in about 15)', True, True, group=AWAKE,
        solution='The Manager presses sleep again when it sees the screens still on.', code='F12',
        reads=(('Mouse/owner.py', 'screens_sleep_again'),)),

    Fix('control_window_wake',
        'Nudge the control window on this PC when it stops updating, so it does not freeze for seconds at a time',
        'The picture and the buttons stop responding for a few seconds, sometimes more than a minute, then carry on.',
        'Windows 11 with Tcl 8.6.15; 12 December 2026', True, True, group=CONTROL,
        solution='When the window stops updating, the Manager nudges it so it carries on at once. '
                 'This does not click or type anything.',
        code='F26', effect='next session', reads=(('StandaloneControl/game_panel.py', 'control_window_wake'),)),

    # ----- The view and tracking in the headset -----
    # F17 evidence: in the dark, 5 minutes resting: +65.7 degrees of yaw, +13.1 a minute, without the fix;
    # -0.011 degrees with it (10.8 to 13.5 a minute measured in an earlier trial).
    Fix('steady_resting_view',
        'Keep the view steady while the headset rests, so it does not turn by itself',
        'In the dark, a resting headset\'s view turns slowly by itself (11 to 13 degrees a minute).',
        'headset software D3_4.7.0.191; 29 November 2026', True, True, group=VIEW,
        solution='The Manager keeps the view steady while the headset rests.', code='F17',
        store='session_options', key='steady_resting_view',
        reads=(('Mouse/owner.py', 'steady_resting_view'),)),
    Fix('level_view',
        'Level the view, so the horizon does not look tilted',
        'With the headset on, the horizon can look slightly tilted (owners describe a tilt to the left). Without this '
        'fix the view is shown as the headset gives it.',
        'headset software D3_4.7.0.190/191; November 2026 (Play For Dream Discord)', False, True, group=VIEW,
        solution='The Manager levels the view by the angle you choose in the control window, Fixed or Follow head; at 0° '
                 'nothing changes. Switched on here it follows your head. The app in the headset has the same choice: the last change, in either, counts.', code='F18',
        store='session_options', key='level_view_mode',
        reads=(('Mouse/owner.py', 'level_view_mode'),)),
    Fix('recover_lost_tracking',
        'Switch tracking off and on when "Lost Tracking" stays on, so the message goes away',
        'The message can stay on until tracking is switched off and on.',
        'headset software D3_4.7.0.191; 1, 8, 10 and 11 December 2026', True, True, group=VIEW,
        solution='The Manager does that switch for you when the message has stayed 15 seconds, at the start and during a '
                 'session, and while the Manager is open. Without it, press the "Fix tracking" button yourself.', code='F19',
        store='session_options', key='recover_lost_tracking',
        reads=(('StandaloneControl/steamlink.py', 'recover_lost_tracking'),
               ('StandaloneControl/simulated_session.py', 'recover_lost_tracking'),
               ('StandaloneControl/live_session.py', 'recover_lost_tracking'))),
    Fix('pcvr_lost_tracking_watch',
        'Switch tracking off and on when "Lost Tracking" stays on during PC VR, so SteamVR does not close',
        'With the headset resting on the desk, "Lost Tracking" can stay on during a connection: Steam Link shows no picture '
        'and SteamVR closes after 30 seconds.',
        'headset software D3_4.7.0.191; Steam Link; 14 December 2026', False, True, group=VIEW,
        solution='While PC VR connects and runs, the Manager switches tracking off and on when the message has stayed '
                 '5 seconds, so the picture comes back before SteamVR gives up. It needs the Lost Tracking fix in the View tab.',
        code='F30', reads=(('StandaloneControl/steamlink.py', 'pcvr_lost_tracking_watch'),)),
    Fix('tracking_reach_6dof',
        'Switch tracking off and on when the headset stays in head turning only, so moving around moves the view',
        'Asked for full tracking (6DoF), the headset often stays in head turning only (3DoF), so a session can start '
        'with moving around not moving the view.',
        'headset software D3_4.7.0.190/191; 20 November 2026 (every start from 3DoF)', True, True, group=VIEW,
        solution='The Manager switches tracking off and on when it sees the headset stuck in head turning only.',
        code='F20',
        reads=(('StandaloneControl/tracking.py', 'tracking_reach_6dof'),)),
    # ----- Apps -----
    Fix('clean_leftover_windows',
        'Clear what an app leaves behind when it closes, so opening it again does not wait on a question nobody sees',
        'Some flat apps (Wolvic, SideQuest, Story, VLC) leave a window behind when closed. The next start asks "Quit '
        'the app and continue?" inside the headset, where nobody sees it, and the app waits.',
        'headset software D3_4.7.0.191; 6 to 8 December 2026', True, True, group=APPS,
        solution='The Manager clears what the app leaves behind when it closes.', code='F25',
        reads=(('StandaloneControl/app_catalog.py', 'clean_leftover_windows'),)),

    # ----- Changes that stay on the headset (left alone by Turn all fixes off and Back to recommended) -----
    Fix('wifi_reconnect',
        'Find the headset again by itself after its Wi-Fi drops or it restarts, so you do not have to connect it again',
        'Every time the headset loses its Wi-Fi or restarts, Android turns its wireless debugging off. The PC then cannot '
        'find the headset until you turn it on again inside the headset, or connect the cable.',
        'headset software D3_4.7.0.190/191 (Android); 22 December 2026', True, True, group=STAYS,
        solution='The Manager\'s helper on the headset turns it on again, only on the Wi-Fi networks where you already used '
                 'the Manager. Android may ask you once for each network: choose Always allow on this network.',
        code='F32', store='companion', key='wifi_reconnect', permanent=True,
        reads=(('StandaloneControl/companion.py', 'wifi_reconnect'),)),
    Fix('keep_pc_allowed',
        'Keep this PC allowed in the headset, so it does not forget it after 7 days',
        'Android forgets a PC after 7 days without a USB cable. Wi-Fi then stops working after the next restart, and '
        'the cable is needed once to connect again.',
        'headset software D3_4.7.0.190/191 (Android); 22 November 2026', True, True, group=STAYS,
        solution='The Manager removes Android\'s 7-day limit on the headset, so this PC stays allowed.',
        code='F13', store='companion', key='keep_authorised', permanent=True,
        reads=(('StandaloneControl/companion.py', 'keep_authorised'),)),
    Fix('overnight_always_on',
        'Keep the headset from shutting itself off overnight, so your PC still reaches it in the morning',
        'Asleep for some hours, the headset switches itself off, and the PC cannot reach it in the morning.',
        'headset software D3_4.7.0.191; 3 December 2026', False, True, group=STAYS,
        solution='The Manager keeps the headset from shutting down. It also keeps this PC allowed and the Wi-Fi awake; '
                 'switched off, the shutdown time and the Wi-Fi setting come back, and this PC stays allowed.',
        code='F14', store='headset_care', key='always_on', permanent=True,
        reads=(('StandaloneControl/headset_care.py', 'always_on'),)),
    Fix('power_reapply',
        'Apply the last power mode again after the headset restarts, so it does not go back to Default',
        'The CPU and GPU limits of a power mode do not survive a headset restart: the headset goes back to Default.',
        'headset software D3_4.7.0.191; 16 November 2026', False, True, group=STAYS,
        solution='After a restart, the Manager applies the last power mode again once, when no session is running. You '
                 'see the headset wake up.', code='F16',
        store='power_reapply', key='enabled', permanent=True,
        reads=(('StandaloneControl/power_reapply.py', 'enabled'),)),
)
KINDS = {
    ANY_VERSION: ('steamlink_answer_permissions', 'pcvr_retry', 'pcvr_hand_tracking_off', 'vd_close_streamer',
                  'headset_wifi_awake', 'keep_apps_running', 'steady_resting_view', 'level_view',
                  'wifi_reconnect', 'keep_pc_allowed', 'overnight_always_on', 'steamlink_connect_by_hand'),
    SOME_VERSIONS: ('pcvr_startup_dashboard', 'steamlink_move_task', 'steamlink_close_permission_request', PAUSE_FIX, PAUSE_HOLD,
                    'steamlink_tracking_permissions', 'pcvr_fresh_steamvr', 'steamvr_keep_open', 'steamlink_udp_rule', 'steamlink_ipv6_discovery',
                    'steamlink_presence_hold', 'pcvr_lost_tracking_watch',
                    'pause_box_discovery', 'screens_sleep_again', 'control_window_wake', 'recover_lost_tracking',
                    'tracking_reach_6dof', 'clean_leftover_windows', 'power_reapply'),
}
_KIND_OF = {name: kind for kind, names in KINDS.items() for name in names}
REGISTRY = tuple(fix._replace(kind=_KIND_OF.get(fix.name, '')) for fix in REGISTRY)
BY_NAME = {fix.name: fix for fix in REGISTRY}


# ----- the files the Manager already kept some of these choices in -----
# Each is the file the place doing the fix reads (the module's own default). Under a test runner they are throwaway
# files instead (state_files), so no suite writes the person's choices.

def _where(default, name):
    import state_files
    return state_files.path(name) if state_files.under_tests() else default


def _session_options_get(key):
    import session_options
    value = session_options.load(_where(session_options.STATE, 'session-options.json'))[key]
    return value != 'off' if key == 'level_view_mode' else value is True


def _session_options_set(key, on):
    import session_options
    where = _where(session_options.STATE, 'session-options.json')
    if key == 'level_view_mode':
        # Switched on from the list: Follow head, or the mode chosen last (the control window chooses the angle).
        current = session_options.load(where)[key]
        value = ('follow_head' if current == 'off' else current) if on else 'off'
    else:
        value = bool(on)
    session_options.update({key: value}, where)
    return None


def _companion_get(key):
    import companion
    return companion.load(_where(companion.STATE, 'companion.json'))[key] is True


def _companion_set(key, on):
    import companion
    result = companion.apply({key: bool(on)}, _where(companion.STATE, 'companion.json'))
    # Keeping this PC allowed and finding the headset again are told to the headset; away, they are saved and told when
    # it connects (companion ensure).
    return result.get('errors') or None


def _under_tests():
    import state_files
    return state_files.under_tests()


def _advanced_get(key):
    import advanced_cli
    if _under_tests():
        return False                    # advanced_cli keeps one fixed file: never read or written under a test runner
    return advanced_cli.remembered().get(key) is True


def _advanced_set(key, on):
    import advanced_cli
    if _under_tests():
        raise RuntimeError('Advanced settings are not written under a test runner.')
    raw = advanced_cli._read_current_raw()
    raw[key] = bool(on)
    advanced_cli._write_current(raw)
    return None


def _care_get(key):
    import headset_care
    return headset_care.load_config(_where(headset_care.CONFIG_PATH, 'headset-care.json'))[key] is True


def _care_set(key, on):
    import headset_care
    if _under_tests():
        raise RuntimeError('Overnight always-on talks to the headset; never under a test runner.')
    from session import Session, ANY  # overnight always-on writes the headset, with its own save and restore
    s = Session('home', bridge=False)
    s.firmware_policy = ANY
    headset_care.set_always_on(s, bool(on))
    return None


def _power_get(key):
    import power_reapply
    return power_reapply.load(_where(power_reapply.STATE, 'power-mode-reapply.json'))[key] is True


def _power_set(key, on):
    import power_reapply
    power_reapply.set_enabled(bool(on), _where(power_reapply.STATE, 'power-mode-reapply.json'))
    return None


STORES = {
    'session_options': (_session_options_get, _session_options_set),
    'companion': (_companion_get, _companion_set),
    'advanced': (_advanced_get, _advanced_set),
    'headset_care': (_care_get, _care_set),
    'power_reapply': (_power_get, _power_set),
}


def _file(path=None):
    if path is not None:
        return path
    import state_files
    return state_files.path(FILE)


def _keep_damaged(target, text):
    """A copy of a damaged file, once per content, so the person's choices are not lost. True when the copy is there."""
    for old in target.parent.glob(target.name + '.damaged-*'):
        try:
            if old.read_text(encoding='utf-8') == text:
                return True
        except OSError:
            continue
    try:
        suffix = time.strftime('%Y%m%dT%H%M%S', time.gmtime()) + '-' + uuid.uuid4().hex
        with target.with_name(target.name + '.damaged-' + suffix).open('x', encoding='utf-8') as copy:
            copy.write(text)
        return True
    except OSError:
        return False


# Earlier versions had one box, "Keep Steam Link from getting stuck or restarting the headset" (companion.json
# steamlink_guard), that switched these together. A person who had it off finds them off.
OLD_STEAM_LINK_BOX = ('steamlink_answer_permissions', 'steamlink_move_task', 'steamlink_close_permission_request',
                      'steamlink_keeper')


def _companion_file():
    import companion
    return _where(companion.STATE, 'companion.json')


def _old_steam_link_box_off():
    try:
        raw = json.loads(_companion_file().read_text(encoding='utf-8-sig'))
        return isinstance(raw, dict) and raw.get('steamlink_guard') is False
    except (OSError, ValueError, ImportError):
        return False


def _forget_old_steam_link_box():
    """Once its fixes are written in workarounds.json, the old key leaves companion.json (it switches nothing now)."""
    try:
        import companion, state_files
        target = _companion_file()
        if not target.exists():
            return
        with companion._locked(target):
            raw = json.loads(state_files.read_text(target, encoding='utf-8-sig'))
            if not isinstance(raw, dict) or 'steamlink_guard' not in raw:
                return
            del raw['steamlink_guard']
            temporary = target.parent / (target.name + '.' + str(os.getpid()) + '.' + uuid.uuid4().hex[:8] + '.tmp')
            try:
                temporary.write_text(json.dumps(raw, indent=2) + '\n', encoding='utf-8')
                state_files.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
    except (OSError, ValueError, ImportError):
        pass


def choices(path=None):
    """What the person chose ({name: bool}) among the fixes kept in this module's file; {} when there is no file;
    None when the file is damaged. Reading writes nothing: the copy of a damaged file is made by the first write
    (choose).
    The old Steam Link box switched off counts for its four fixes not in the file yet, file or no file; the first
    write puts them in the file (choose)."""
    state, data, _ = _read_file(_file(path))
    if state != 'ok':
        return None
    return _known(data, path)


UNREADABLE_TEXT = ('The Manager could not read its saved choices just now, so nothing was changed. '
                   'Try again in a moment.')
NO_COPY_TEXT = ('The Manager could not keep a copy of its damaged choices file, so nothing was changed. '
                'Try again in a moment.')


def _read_file(target, wait=0.0):
    """The file as a reader or a writer meets it: ('ok', data, text) (a file that is not there is an empty one),
    ('damaged', None, text) when the content is not a JSON object of true and false, or ('unreadable', None, None) when
    Windows would not let it be read. A writer waits `wait` seconds for a program that holds it open for a moment."""
    try:
        if wait:
            import state_files
            text = state_files.while_busy(lambda: target.read_text(encoding='utf-8'), wait)
        else:
            text = target.read_text(encoding='utf-8')
    except FileNotFoundError:
        text = '{}'
    except OSError:
        return 'unreadable', None, None
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(isinstance(value, bool) for value in data.values()):
        return 'damaged', None, text
    return 'ok', data, text


def _known(data, path):
    chosen = {name: value for name, value in data.items() if name in BY_NAME}
    if path is None and _old_steam_link_box_off():
        for name in OLD_STEAM_LINK_BOX:
            chosen.setdefault(name, False)
    return chosen


def legacy_panels_off_choice(state_dir=None):
    """Read-only lookup of a legacy panels_off_on_charge choice in workarounds.json (before F15 moved to Headset settings)."""
    from pathlib import Path
    target = (Path(state_dir) / FILE) if state_dir is not None else _file(None)
    state, data, _ = _read_file(target)
    if state == 'ok' and isinstance(data.get('panels_off_on_charge'), bool):
        return data['panels_off_on_charge']
    return None


def _current_to_change(target, path):
    """What a writer starts from: (choices, None), or (None, why not). Only a file that is not there starts from the
    values of origin. One that cannot be read is not written over, because the person's choices are in it, unseen;
    a damaged one is replaced only after a copy of it is kept beside, and
    every other fix stays off, as it was while it was damaged."""
    state, data, text = _read_file(target, READ_WAIT)
    if state == 'unreadable':
        return None, UNREADABLE_TEXT
    if state == 'damaged':
        if not _keep_damaged(target, text):
            return None, NO_COPY_TEXT
        return {item.name: False for item in REGISTRY if item.available and item.store == 'workarounds'}, None
    if isinstance(data.get('panels_off_on_charge'), bool):
        try:
            import headset_care
            headset_care.migrate_panels_off_choice(target.parent / 'headset-care.json', legacy_value=data['panels_off_on_charge'])
        except Exception:
            pass
    return _known(data, path), None


def enabled_or_none(name, path=None):
    """True/False when the fix choice was read, or None when the preferences store is unreadable or damaged.
    Callers that would remove persistent PC state (such as firewall rules) use this so a transient read failure
    preserves existing rules and markers instead of acting as a deliberate switch-off."""
    fix = BY_NAME.get(name)
    if fix is None or not fix.available:
        return False
    if fix.store != 'workarounds':
        try:
            return bool(STORES[fix.store][0](fix.key))
        except Exception:
            return None
    chosen = choices(path)
    if chosen is None:
        return None
    return chosen.get(name, fix.default)


def enabled(name, path=None):
    """True when the fix runs: known, available, and switched on (or on by default and not switched off). An unknown
    name, a damaged file or an unreadable store is off."""
    return bool(enabled_or_none(name, path))


_REAL_ENABLED = enabled


def _write(target, current):
    import state_files
    target.parent.mkdir(parents=True, exist_ok=True)
    # A name of its own per process and per write: two writers never share a temporary file.
    temporary = target.parent / (target.name + '.' + str(os.getpid()) + '.' + uuid.uuid4().hex[:8] + '.tmp')
    try:
        temporary.write_text(json.dumps(current, indent=1), encoding='utf-8')
        # The launcher reading a choice, an indexer or an antivirus may hold the file for a moment: wait a few seconds
        # instead of losing the choice.
        state_files.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _change(target, path, changes):
    """Read the choices, change the named ones and write them back as one step, with one writer at a time across
    processes (the window and the command line): two choices that were both accepted cannot cancel one another. The lock is held for this step only, never while the Windows or the headset is
    asked anything. Returns the text of what stopped it (nothing was written then), or None."""
    from companion import _locked
    with _locked(target):
        current, problem = _current_to_change(target, path)   # with the old Steam Link box's fixes, written down now
        if current is None:
            return problem
        current.update({name: bool(on) for name, on in changes.items()})
        _write(target, current)
    return None


def choose(name, on, path=None):
    """Keep the person's choice for one fix. A proposal cannot be switched on. Returns what the store said went
    wrong (None when nothing did); the choice is kept all the same, except when the choices file could not be read
    or its damaged content could not be copied beside first: then nothing is written and the text says so."""
    fix = BY_NAME.get(name)
    if fix is None:
        raise ValueError('Unknown fix: ' + str(name))
    if on and not fix.available:
        raise ValueError(fix.title + ' is not available yet.')
    if fix.store != 'workarounds':
        return STORES[fix.store][1](fix.key, bool(on))
    problem = _change(_file(path), path, {name: on})
    if problem:
        return problem                  # nothing was written: the file could not be read or its copy could not be kept
    if path is None:
        _forget_old_steam_link_box()
    if name == 'headset_wifi_awake' and on and not _wifi_part('companion', 'wifi_always'):
        # One line for the Wi-Fi. Ticked, it asks for the recommended state, so the old box
        # "while the Manager is open" comes on too; unticked, only this switch changes and the old box stays as the
        # person left it.
        try:
            STORES['companion'][1]('wifi_always', True)
        except Exception as exc:
            return {'wifi_always': str(exc)[:300]}
    return None


# ----- Steam Link's pause: one choice kept in two switches -----

def pause_choice(path=None):
    """'wait', 'close' or 'nothing': what the two switches steamlink_keeper and steamlink_keeper_hold mean together."""
    if not enabled(PAUSE_FIX, path):
        return 'nothing'
    return 'wait' if enabled(PAUSE_HOLD, path) else 'close'


def choose_pause(option, path=None):
    """Keep one of PAUSE_OPTIONS in the two switches every reader already reads. Returns what choose() said went wrong."""
    if option not in dict(PAUSE_OPTIONS):
        raise ValueError('Unknown choice: ' + str(option))
    changes = {PAUSE_FIX: option != 'nothing', PAUSE_HOLD: option == 'wait'}
    for name, on in changes.items():
        if on and not BY_NAME[name].available:
            raise ValueError(BY_NAME[name].title + ' is not available yet.')
    problem = _change(_file(path), path, changes)     # both switches in one write, so no other writer sees half a choice
    if problem is None and path is None:
        _forget_old_steam_link_box()
    return problem


def after_pause(option):
    """What the PC does at once when the choice changes: the headset app's copy of both switches is written again."""
    return after_change(PAUSE_HOLD, option == 'wait')


def _pause_from_old(saved):
    """A choice saved before there was one choice: steamlink_keeper as true or false, steamlink_keeper_hold beside it."""
    if not saved.get(PAUSE_FIX, True):
        return 'nothing'
    return 'wait' if saved.get(PAUSE_HOLD) else 'close'


# ----- the Wi-Fi line (F08) shows what really happens -----

def _wifi_part(store, key):
    try:
        return bool(STORES[store][0](key))
    except Exception:
        return False


def _wifi_mode():
    """When Advanced settings ask for the Wi-Fi low-latency mode: normal, session, session_pcvr or always."""
    if _under_tests():
        return 'session_pcvr'
    try:
        from advanced_cli import remembered
        return remembered().get('wifi', 'session_pcvr')
    except Exception:
        return 'session_pcvr'


def shown(name, path=None):
    """What the window's box shows. For the Wi-Fi it is ticked only when the Manager keeps it awake as recommended:
    this fix on and the old "while the Manager is open" box on. Elsewhere it is enabled()."""
    if name == 'headset_wifi_awake':
        return enabled(name, path) and _wifi_part('companion', 'wifi_always')
    return enabled(name, path)


def wifi_now(path=None):
    """One sentence for the Wi-Fi line: when the Wi-Fi is kept awake now, with what else decides it."""
    overnight = _wifi_part('headset_care', 'always_on')
    if not enabled('headset_wifi_awake', path):
        return ('Now: the Manager keeps the Wi-Fi awake at no time, whatever Headset settings ask' +
                (', except overnight: "Keep the headset from shutting itself off overnight" keeps it awake.' if overnight else '.'))
    mode = _wifi_mode()
    sessions = {'normal': 'not during sessions (Headset settings: Normal)', 'session': 'during sessions',
                'session_pcvr': 'during control and PC VR sessions',
                'always': 'whenever the Manager is open (Headset settings)'}.get(mode, 'during sessions')
    if mode == 'always':
        text = 'Now: kept awake ' + sessions
    elif mode == 'normal' and _wifi_part('companion', 'wifi_always'):
        text = ('Now: still kept awake while the Manager is open. To let it rest, untick "' + BY_NAME['headset_wifi_awake'].title +
                '" in Manager functions and fixes')
    elif _wifi_part('companion', 'wifi_always'):
        text = 'Now: kept awake ' + sessions + ' and while the Manager is open'
    else:
        text = 'Now: kept awake ' + sessions + ', not while the Manager is otherwise open'
    return text + ('; overnight too.' if overnight else '.')


RULE_MISSING_TEXT = ("Steam Link's picture is still blocked by Windows Firewall. Switch this fix on again and answer Yes "
                     "when Windows asks.")
IPV6_RULE_MISSING_TEXT = ("Steam Link can still try IPv6 and show error 450. Switch this fix on again and answer Yes "
                          "when Windows asks.")
RULE_KEPT_TEXT = 'The fix is off. Windows kept the rule. Press the "Turn all fixes off" button again to ask Windows once more.'


HUB_PENDING_TEXT = ('The headset app has not got this choice yet. It gets it as soon as the headset is free and answers (the Manager '
                    'checks every minute while it is open), or the next time the app starts.')


def hub_problem(extra):
    """The text for the window when the headset app's helper was told nothing of a choice (the headset reserved by PC VR Direct,
    or away): it is kept and sent later (hub_control.retry_pending)."""
    helper = (extra or {}).get('hub_helper')
    if isinstance(helper, dict) and helper.get('refreshed') is False and (helper.get('busy') or helper.get('error')):
        return HUB_PENDING_TEXT
    return None


KEEP_OPEN = 'steamvr_keep_open'


def rule_problem(name, on, extra):
    """The text for the window when the Steam Link firewall rule should be there but was not made (Windows' question was
    answered No or it failed), or when the headset app's helper did not get the choice; None otherwise.
    F31: SteamVR's setting could not be written."""
    if name == KEEP_OPEN:
        keep = (extra or {}).get('keep_open') or {}
        if keep.get('state') == 'failed':
            return "SteamVR's setting could not be changed: " + str(keep.get('error', ''))
        return None
    if name == 'steamlink_udp_rule':
        state = str(((extra or {}).get('udp_rule') or {}).get('state', ''))
        if state == 'declined' or state.startswith('failed'):
            # On: the rule was not made. Off: the fix is off all the same, but Windows did not remove the rule.
            return RULE_MISSING_TEXT if on else RULE_KEPT_TEXT
    if name == 'steamlink_ipv6_discovery':
        state = str(((extra or {}).get('ipv6_rule') or {}).get('state', ''))
        if state == 'declined' or state.startswith('failed'):
            return IPV6_RULE_MISSING_TEXT if on else RULE_KEPT_TEXT
    return hub_problem(extra)


def hub_refresh(session=None):
    """Write the headset app helper's copy of the fix choices and of the Steam Link keeper again, when the app is
    installed and the headset answers (so a switch changed in the window reaches it without waiting for the helper
    to restart). The helper reads both files each time it
    needs them, so nothing is restarted. Best effort: it never raises, and says what it did. `session` is for tests."""
    try:
        if session is None:
            if _under_tests():
                return {'refreshed': False, 'skipped': 'under tests'}
            from session import Session
            session = Session('home')
        import hub_control
        try:
            result = hub_control.refresh_fixes(session)
        except Exception as exc:
            result = {'refreshed': False, 'error': str(exc)[:200]}
        return hub_control.note_delivery(result)
    except Exception as exc:
        return {'refreshed': False, 'error': str(exc)[:200]}


def after_change(name, on):
    """What the PC does at once when a fix changes; the rest follow the next time they run."""
    if name == 'steamlink_udp_rule':
        # Switched off, the Manager's own rule is removed (Windows asks).
        import udp_rule
        return {'udp_rule': udp_rule.reconcile(on, forced=True)}
    if name == 'steamlink_ipv6_discovery':
        import udp_rule
        return {'ipv6_rule': udp_rule.reconcile_ipv6(on, forced=True)}
    if name == KEEP_OPEN:
        # SteamVR's own setting, written at once while SteamVR is closed; with SteamVR open it waits for the next connection.
        if _under_tests():
            return {'keep_open': {'state': 'skipped under tests'}}
        try:
            import steamvr_keep_open
            return {'keep_open': steamvr_keep_open.KeepOpen().sync(on)}
        except Exception as exc:
            return {'keep_open': {'state': 'failed', 'error': str(exc)[:300]}}
    try:
        import hub_control
        # Level headset view is one choice for the Manager and for the app in the headset: a change here goes to the
        # headset's file through the same best-effort delivery.
        helper_fix = name in hub_control.HELPER_FIXES or name in hub_control.SCRIPT_FIXES or name == 'level_view'
    except Exception:
        helper_fix = False
    if helper_fix:
        return {'hub_helper': hub_refresh()}
    return {}


_DEFAULT_AFTER_CHANGE = after_change


def switched_off(path=None):
    """Names of the recommended fixes currently switched off (in registry order; permanent fixes and
    recommended-off fixes are excluded). Returned in --list as 'fixes_off' and recorded in session reports."""
    return [fix.name for fix in REGISTRY
            if fix.available and not fix.hidden and not fix.permanent and fix.default and not shown(fix.name, path)]


def list_all(path=None):
    """Every fix with its state, in the list's order, for the window."""
    rows = []
    for fix in REGISTRY:
        row = fix._asdict()
        row['reads'] = [list(item) for item in fix.reads]
        row['tested_on'] = TESTED_ON
        row['on'] = shown(fix.name, path)
        row['group_about'] = GROUP_ABOUT.get(fix.group, '')
        row['tab_index'], row['rank'] = tab_of(fix.name)
        row['tab'] = TABS[row['tab_index']][0]
        row['options'] = [list(item) for item in fix.options]
        if fix.options:
            row['choice'] = pause_choice(path)
            row['default_choice'] = PAUSE_DEFAULT
        if fix.name == 'headset_wifi_awake':
            row['now'] = wifi_now(path)
        elif fix.name == 'steamlink_udp_rule':
            try:
                import udp_rule
                if row['on'] and udp_rule.pending():
                    row['now'] = udp_rule.PENDING_TEXT
                elif row['on'] and udp_rule.not_set_up():
                    row['now'], row['not_set_up'] = udp_rule.NOT_SET_UP_TEXT, True
                elif not row['on'] and udp_rule.removal_left():
                    row['now'] = udp_rule.KEPT_TEXT   
            except Exception:
                pass
        elif fix.name == 'steamlink_ipv6_discovery':
            try:
                import udp_rule
                if row['on'] and udp_rule.ipv6_pending():
                    row['now'] = udp_rule.IPV6_PENDING_TEXT
                elif row['on'] and udp_rule.ipv6_not_set_up():
                    row['now'], row['not_set_up'] = udp_rule.NOT_SET_UP_TEXT, True
                elif not row['on'] and udp_rule.ipv6_removal_left():
                    row['now'] = udp_rule.IPV6_KEPT_TEXT
            except Exception:
                pass
        elif fix.name == KEEP_OPEN and not _under_tests():
            try:
                import steamvr_keep_open
                waiting = steamvr_keep_open.KeepOpen().now(row['on'])
                if waiting:
                    row['now'] = waiting
            except Exception:
                pass
        rows.append(row)
    return rows


def _saved_path(path=None):
    if path is not None:
        return path.parent / SAVED_FILE
    import state_files
    return state_files.path(SAVED_FILE)


# An older saved file may hold a '_after_recommended' mark; it is ignored (the choices in it are still the
# person's, and Back to my choices puts them back).
# What goes with a fix and is saved beside it, optional so that a copy saved before these existed still goes back: the angle that belongs to the level view's mode, and the old "while the Manager is open"
# Wi-Fi box, which Back to recommended ticks.
SAVED_DEGREES = '_level_view_degrees'
SAVED_WIFI = '_wifi_always'


def _read_saved(path=None):
    import state_files
    try:
        return json.loads(state_files.read_text(_saved_path(path), 'utf-8'))
    except (OSError, ValueError):
        return None


def _write_saved(path, data):
    target_path = _saved_path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    import state_files
    temporary = target_path.parent / (target_path.name + '.' + str(os.getpid()) + '.tmp')
    try:
        temporary.write_text(json.dumps(data, indent=1), encoding='utf-8')
        state_files.replace(temporary, target_path)
    finally:
        temporary.unlink(missing_ok=True)


def has_saved_choices(path=None):
    """True when Back to my choices has something to put back."""
    return _saved_path(path).exists()


def _value(fix, path=None):
    """What a fix is set to, as Back to my choices puts it back: the fix's own switch (for the Wi-Fi, not the old box),
    and the level view's mode itself (Fixed or Follow head), not only on or off."""
    if fix.name == 'level_view':
        import session_options
        return session_options.load(_where(session_options.STATE, 'session-options.json'))['level_view_mode']
    if fix.options:
        return pause_choice(path)
    return enabled(fix.name, path)


def _is_on(value):
    return value not in (False, 'off', 'nothing')


def _associated():
    """The optional fields saved with the fixes (Turn all fixes off): what Back to my choices puts back with them."""
    extra = {}
    try:
        import session_options
        degrees = session_options.load(_where(session_options.STATE, 'session-options.json'))['level_view_degrees']
        extra[SAVED_DEGREES] = float(degrees)
    except Exception:
        pass
    try:
        extra[SAVED_WIFI] = bool(STORES['companion'][0]('wifi_always'))
    except Exception:
        pass
    return extra


def _put_back_associated(saved, result, after=None):
    """Put back what was saved with the fixes, when the copy has it: the angle with the level view's mode, and the old Wi-Fi box
    as it was (the operation Back to recommended ticks it). Only what differs is written."""
    degrees = saved.get(SAVED_DEGREES)
    if isinstance(degrees, (int, float)) and not isinstance(degrees, bool) and 'level_view' in BY_NAME and BY_NAME['level_view'].available:
        try:
            import session_options
            where = _where(session_options.STATE, 'session-options.json')
            if session_options.load(where)['level_view_degrees'] != float(degrees):
                session_options.update({'level_view_degrees': float(degrees)}, where)
                if 'level_view' not in result['changed']:
                    result['changed'].append('level_view')
                if after is not None:      # the angle is part of the one choice the headset app shares: it goes to the headset too
                    result['extra'].update(after('level_view', session_options.load(where)['level_view_mode'] != 'off'))
        except Exception as exc:
            result['errors']['level_view'] = str(exc)[:300]
    wifi = saved.get(SAVED_WIFI)
    if isinstance(wifi, bool) and 'headset_wifi_awake' in BY_NAME and BY_NAME['headset_wifi_awake'].available:
        try:
            if _wifi_part('companion', 'wifi_always') is not wifi:
                problem = STORES['companion'][1]('wifi_always', wifi)
                if problem and 'headset_wifi_awake' not in result['errors']:
                    result['errors']['headset_wifi_awake'] = str(problem)[:300]
        except Exception as exc:
            result['errors']['headset_wifi_awake'] = str(exc)[:300]


def _put_back(fix, value, path=None):
    """Put one fix back as it was, with nothing else (no old Wi-Fi box, no mode chosen for the person)."""
    if fix.name == 'level_view':
        import session_options
        session_options.update({'level_view_mode': value}, _where(session_options.STATE, 'session-options.json'))
        return None
    if fix.options:
        return choose_pause(value, path)
    if fix.store != 'workarounds':
        return STORES[fix.store][1](fix.key, bool(value))
    return _change(_file(path), path, {fix.name: value})   # a file that cannot be read says so, as by any first write


FIREWALL_FIXES = ('steamlink_udp_rule', 'steamlink_ipv6_discovery')


def _reconcile_firewall_batch(pending_fw, result):
    """Run firewall rule reconciliations collected during a bulk change in one UAC elevation when both changed."""
    if not pending_fw:
        return
    if len(pending_fw) == 2:
        udp_on, udp_had_problem, udp_retry = pending_fw['steamlink_udp_rule']
        ipv6_on, ipv6_had_problem, ipv6_retry = pending_fw['steamlink_ipv6_discovery']
        try:
            import udp_rule
            udp_res, ipv6_res = udp_rule.reconcile_pair(udp_on, ipv6_on, forced=True)
            result['extra']['udp_rule'] = udp_res
            result['extra']['ipv6_rule'] = ipv6_res
            for name, on, had_prob, retry, key, res in (
                    ('steamlink_udp_rule', udp_on, udp_had_problem, udp_retry, 'udp_rule', udp_res),
                    ('steamlink_ipv6_discovery', ipv6_on, ipv6_had_problem, ipv6_retry, 'ipv6_rule', ipv6_res)):
                missing = rule_problem(name, on, {key: res})
                if missing and not had_prob:
                    result['errors'][name] = missing
                elif retry and str((res or {}).get('state')) == 'removed' and name not in result['changed']:
                    result['changed'].append(name)
        except Exception as exc:
            for name in FIREWALL_FIXES:
                result['errors'].setdefault(name, str(exc)[:300])
        return
    for name, (on, had_prob, retry) in pending_fw.items():
        try:
            more = after_change(name, on)
            result['extra'].update(more)
            missing = rule_problem(name, on, more)
            if missing and not had_prob:
                result['errors'][name] = missing
            elif retry:
                key = 'udp_rule' if name == 'steamlink_udp_rule' else 'ipv6_rule'
                if str((more.get(key) or {}).get('state')) == 'removed' and name not in result['changed']:
                    result['changed'].append(name)
        except Exception as exc:
            result['errors'][name] = str(exc)[:300]


def _go_back(path, after, batch_firewall=False):
    saved_path = _saved_path(path)
    try:
        saved = json.loads(saved_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = None
    if not isinstance(saved, dict) or not saved:
        raise ValueError('There is nothing to go back to: the fixes were not turned off with the "Turn all fixes off" button.')
    result = {'changed': [], 'left': [], 'errors': {}, 'extra': {}}
    pending_fw = {}
    for fix in REGISTRY:
        if fix.permanent:
            result['left'].append(fix.name)
            continue
        if fix.hidden:
            continue                                   # part of a choice shown by another fix
        if not fix.available or fix.name not in saved:
            continue
        wanted = saved[fix.name]
        if fix.options and isinstance(wanted, bool):
            wanted = _pause_from_old(saved)            # saved before there was one choice
        if _value(fix, path) == wanted:
            continue
        try:
            problem = _put_back(fix, wanted, path)
            result['changed'].append(fix.name)
            if problem:
                result['errors'][fix.name] = str(problem)[:300]
            if batch_firewall and fix.name in FIREWALL_FIXES:
                pending_fw[fix.name] = (_is_on(wanted), bool(problem), False)
                continue
            more = after_pause(wanted) if fix.options else after(fix.name, _is_on(wanted))
            result['extra'].update(more)
            missing = rule_problem(fix.name, _is_on(wanted), more)
            if missing and not problem:
                result['errors'][fix.name] = missing
        except Exception as exc:
            result['errors'][fix.name] = str(exc)[:300]
    _reconcile_firewall_batch(pending_fw, result)
    _put_back_associated(saved, result, after)
    if not result['errors']:
        saved_path.unlink()
    return result


def _removal_left(name='steamlink_udp_rule'):
    try:
        import udp_rule
        return udp_rule.ipv6_removal_left() if name == 'steamlink_ipv6_discovery' else udp_rule.removal_left()
    except Exception:
        return False


def go_back_changes(path=None):
    """How many fixes Back to my choices would change now (0 when there is nothing to go back to). The window says it in the
    question it asks before it changes anything; it counts what _go_back would change, and changes nothing."""
    try:
        saved = json.loads(_saved_path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return 0
    if not isinstance(saved, dict) or not saved:
        return 0
    count = 0
    for fix in REGISTRY:
        if fix.permanent or fix.hidden or not fix.available or fix.name not in saved:
            continue
        wanted = saved[fix.name]
        if fix.options and isinstance(wanted, bool):
            wanted = _pause_from_old(saved)
        if _value(fix, path) != wanted:
            count += 1
    return count


def preview(target, path=None):
    """What Turn all fixes off ('off'), Back to recommended ('recommended') or Back to my choices ('mine') would set each shown
    fix to, without writing anything: {name: True/False, or the choice's value}. The window shows this and only Save writes it,
    through change_all (nothing is saved before Save). Permanent fixes are never in it."""
    if target not in ('off', 'recommended', 'mine'):
        raise ValueError('Expected off, recommended or mine.')
    result = {}
    if target == 'mine':
        saved = _read_saved(path)
        if not (isinstance(saved, dict) and saved):
            raise ValueError('There is nothing to go back to: the fixes were not turned off with the "Turn all fixes off" button.')
        for fix in REGISTRY:
            if fix.permanent or fix.hidden or not fix.available or fix.name not in saved:
                continue
            wanted = saved[fix.name]
            if fix.options:
                result[fix.name] = _pause_from_old(saved) if isinstance(wanted, bool) else wanted
            elif fix.name == 'headset_wifi_awake':
                wifi = saved.get(SAVED_WIFI)
                result[fix.name] = _is_on(wanted) and (wifi if isinstance(wifi, bool) else _wifi_part('companion', 'wifi_always'))
            else:
                result[fix.name] = _is_on(wanted)
        return result
    for fix in REGISTRY:
        if fix.permanent or fix.hidden or not fix.available:
            continue
        if fix.options:
            result[fix.name] = 'nothing' if target == 'off' else PAUSE_DEFAULT
        else:
            result[fix.name] = False if target == 'off' else bool(fix.default)
    return result


def change_all(target, path=None, *, after=None):
    """Every fix that is not permanent switched off (target 'off'), back to its default ('recommended') or back to
    what it was before the last Turn all fixes off ('mine').
    Returns {'changed': [...], 'left': [permanent names], 'errors': {name: text}, 'extra': {...}}."""
    if target not in ('off', 'recommended', 'mine'):
        raise ValueError('Expected off, recommended or mine.')
    batch_firewall = after is None and after_change is _DEFAULT_AFTER_CHANGE
    after = after or after_change
    if target == 'mine':
        return _go_back(path, after, batch_firewall=batch_firewall)
    kept_now = False
    if target in ('off', 'recommended'):
        # Before either button changes anything, the choices as the person made them
        # are kept for Back to my choices. They are kept once, before the first of these buttons, and no later press replaces them: not
        # the same button again, not the other one, and not a fix ticked in between (that is a try with a new version). Only Back to
        # my choices uses them up. So what Back to my choices puts back is never a state that a button made.
        waiting = _read_saved(path)
        if not (isinstance(waiting, dict) and waiting):
            before = {fix.name: _value(fix, path) for fix in REGISTRY if fix.available and not fix.permanent and not fix.hidden}
            _write_saved(path, {**before, **_associated()})
            kept_now = True
    result = {'changed': [], 'left': [], 'errors': {}, 'extra': {}}
    pending_fw = {}
    for fix in REGISTRY:
        if not fix.available or fix.hidden:
            continue
        if fix.permanent:
            result['left'].append(fix.name)
            continue
        if fix.options:
            # One choice in two switches: off is "Do nothing", recommended is PAUSE_DEFAULT.
            wanted_choice = 'nothing' if target == 'off' else PAUSE_DEFAULT
            if pause_choice(path) == wanted_choice:
                continue
            try:
                problem = choose_pause(wanted_choice, path)
                result['changed'].append(fix.name)
                if problem:
                    result['errors'][fix.name] = str(problem)[:300]
                more = after(PAUSE_HOLD, wanted_choice == 'wait')
                result['extra'].update(more)
                missing = hub_problem(more)
                if missing and not problem:
                    result['errors'][fix.name] = missing
            except Exception as exc:
                result['errors'][fix.name] = str(exc)[:300]
            continue
        wanted = False if target == 'off' else fix.default
        # Off looks at the fix's own switch, recommended at what the window shows (they differ only for the Wi-Fi).
        if (enabled(fix.name, path) if target == 'off' else shown(fix.name, path)) == wanted:
            if target == 'off' and fix.name in FIREWALL_FIXES and _removal_left(fix.name):
                # Already off, but Windows kept the rule the last time: the person presses the button again, so Windows is
                # asked once more (never by itself: at a start nothing is asked again).
                if batch_firewall:
                    pending_fw[fix.name] = (False, False, True)
                    continue
                try:
                    more = after(fix.name, False)
                    result['extra'].update(more)
                    missing = rule_problem(fix.name, False, more)
                    key = 'udp_rule' if fix.name == 'steamlink_udp_rule' else 'ipv6_rule'
                    if missing:
                        result['errors'][fix.name] = missing
                    elif str((more.get(key) or {}).get('state')) == 'removed':
                        result['changed'].append(fix.name)
                except Exception as exc:
                    result['errors'][fix.name] = str(exc)[:300]
            continue
        try:
            problem = choose(fix.name, wanted, path)
            result['changed'].append(fix.name)
            if problem:
                result['errors'][fix.name] = str(problem)[:300]
            if batch_firewall and fix.name in FIREWALL_FIXES:
                pending_fw[fix.name] = (wanted, bool(problem), False)
                continue
            more = after(fix.name, wanted)
            result['extra'].update(more)
            missing = rule_problem(fix.name, wanted, more)
            if missing and not problem:
                result['errors'][fix.name] = missing
        except Exception as exc:
            result['errors'][fix.name] = str(exc)[:300]
    _reconcile_firewall_batch(pending_fw, result)
    if kept_now and not result['changed'] and not result['errors']:
        _saved_path(path).unlink(missing_ok=True)          # the press changed nothing: there is nothing to go back to
    return result


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--list', action='store_true')
    group.add_argument('--set', nargs=2, metavar=('NAME', 'ON_OFF'))
    group.add_argument('--all-off', action='store_true')
    group.add_argument('--recommended', action='store_true')
    group.add_argument('--my-choices', action='store_true')
    group.add_argument('--preview', choices=('off', 'recommended', 'mine'))
    args = parser.parse_args(argv)
    try:
        extra = {}
        if args.set:
            name, value = args.set
            options = [item[0] for item in BY_NAME[name].options] if name in BY_NAME else []
            if name not in BY_NAME or value not in ['on', 'off'] + options:
                raise ValueError('Unknown fix or value.')
            if value in options:
                # The one choice: wait, close or nothing (python workarounds.py --set steamlink_keeper wait).
                problem = choose_pause(value)
                more = after_pause(value)
            else:
                problem = choose(name, value == 'on')
                more = after_change(name, value == 'on')
            if problem:
                extra['errors'] = {name: problem}
            extra.update(more)
            missing = rule_problem(name, value == 'on', more)
            if missing and not problem:
                extra['errors'] = {name: missing}
        elif args.preview:
            extra['preview'] = preview(args.preview)
        elif args.all_off or args.recommended or args.my_choices:
            done = change_all('off' if args.all_off else 'recommended' if args.recommended else 'mine')
            extra.update(done.pop('extra'))
            extra.update(done)
        # A damaged file switches the fixes kept in it off; the window says so.
        print(json.dumps({'success': True, 'fixes': list_all(), 'always_on': always_on(), 'damaged': choices() is None,
                          'saved_choices': has_saved_choices(), 'saved_changes': go_back_changes(), 'fixes_off': switched_off(), **extra}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:300]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
