"""The question the headset's Home is showing and waiting on, and clearing it from this PC.

The headset asks its questions through one service (com.yvr.dialogcenter): the system and apps send it a question,
the Home shows it and the answer goes back to whoever asked. Nobody may be wearing the headset to answer, and a
question left there blocks what it is about (opening an app, for one). The service logs when a question is shown
(MSG_DEQUEUE_DIALOG, with its title and buttons as JSON), answered (MSG_ONCLICK_VIEW) or hidden (MSG_HIDE_DIALOG),
and it hides every question when the Home stops ("sphome is died"); the Home registers again when it starts
(firmware 191). Clearing first asks the same service to hide that question (instant)
and restarts the Home (about ten seconds) only if it is still there.

    python headset_question.py --action status    (read only)
    python headset_question.py --action clear     (hides the question; restarts the Home if it stays)
    python headset_question.py --action answer --button "Cancel"   (presses one of its buttons, then closes it)
"""
import argparse
import json
import re
import sys
import time

HOME = 'com.yvr.spatialhome'
EVENT = re.compile(r'MSG_DEQUEUE_DIALOG dialogStr=(\{.*\})\s+size=|MSG_ONCLICK_VIEW|MSG_HIDE_DIALOG|sphome is died')
# The Home button in a VR app makes the Home ask 'Confirm exit "<app>"' (Exit / Continue). That
# question is not the notice service's: the system's strategy service moves to state 102 with the action that shows the Home's
# focus-awareness panel, and leaves 102 when the panel goes (101: back to the app; 0: the app stopped). The app is the one the
# window manager names when the Home button is pressed.
EXIT_PANEL = re.compile(r'YvrStrategyService\s*:\s*(?:reportDeviceStateChange action change \{"dest":"com\.yvr\.show\.fa\.panel"\}'
                        r'|updateDeviceStrategyInternal newStrategy = (\d+))')
PAUSED_APP = re.compile(r'Yvr_PhoneWindowManager\s*:\s*mainDisplayPackageName = ([\w.]+),')
EXIT_BUTTONS = ['Exit', 'Continue']


def same_dialog(first, second):
    return bool(first and second and first.get('owner') == second.get('owner') and first.get('id') == second.get('id'))


def waiting(log, current=None):
    """Read the whole log or continue from the last question in the live reader."""
    for line in (log or '').splitlines():
        found = EVENT.search(line)
        if not found:
            continue
        if found.group(1) is None:
            # One click and a later hide can both refer to the same overlay.
            try:
                closed = json.loads(line.split('Json=', 1)[1])
            except (IndexError, ValueError):
                closed = {}
            if not isinstance(closed, dict) or not closed.get('pkgName') or closed.get('dialogId') is None:
                current = None
            elif same_dialog(current, {'owner': closed['pkgName'], 'id': closed['dialogId']}):
                current = current.get('underneath')
            continue
        try:
            data = json.loads(found.group(1))
        except ValueError:
            data = {}
        buttons = [row.get('buttonName') for row in data.get('buttonList', []) if isinstance(row, dict) and row.get('buttonName')]
        # Keep the headset's labels in rows. Only offer actions that answer() can address.
        if not data.get('pkgName') or data.get('dialogId') is None:
            buttons = []
        previous = current or {}
        current = {'title': data.get('title') or 'a question', 'name': data.get('dialogname'), 'buttons': buttons,
                   'about': data.get('targetpkg') or None, 'owner': data.get('pkgName'), 'id': data.get('dialogId'),
                   'rows': [row for row in data.get('buttonList', []) if isinstance(row, dict) and row.get('buttonName')],
                   'fastate': data.get('fastate', 0), 'background': data.get('bgVRPkgName', ''), 'intent': data.get('intenturi')}
        # FW191: Quit covers the permission sheet without dismissing it. Never revive actionable buttons.
        if current['name'] == 'showAppDialog' and current['owner'] == 'android' and current['id'] is not None:
            if previous.get('owner') == 'com.android.permissioncontroller' and previous.get('id') is None:
                current['underneath'] = previous
            elif same_dialog(previous, current) and 'underneath' in previous:
                current['underneath'] = previous['underneath']
    return current


def exit_panel(line):
    """'shown' when this log line shows the Home's 'Confirm exit' panel, 'gone' when the strategy leaves the panel's state,
    otherwise None."""
    found = EXIT_PANEL.search(line or '')
    if not found:
        return None
    if found.group(1) is None:
        return 'shown'
    return None if found.group(1) == '102' else 'gone'


def exit_question(package, label=None):
    """The control window's copy of the Home's question about leaving the VR app `package`."""
    name = label or package or 'the app'
    return {'title': 'Confirm exit "' + name + '"', 'name': 'confirm_exit', 'buttons': list(EXIT_BUTTONS), 'about': package,
            'kind': 'exit'}


def resume_component(s, package):
    """The activity that brings `package`'s running task back to the front: its task's own activity, else its launcher."""
    listing = s.shell('dumpsys', 'activity', 'recents', timeout=10, check=False) or ''
    found = re.search(r'realActivity=\{(' + re.escape(package) + r'/[\w.$]+)\}', listing)
    if found:
        return found.group(1)
    reply = s.shell('cmd', 'package', 'resolve-activity', '--brief', '-c', 'android.intent.category.LAUNCHER', package,
                    timeout=10, check=False) or ''
    lines = [line.strip() for line in reply.splitlines() if line.strip().startswith(package + '/')]
    if not lines:
        raise RuntimeError('The headset could not go back to the app.')
    return lines[-1]


def answer_exit(s, question, name, waiting=None, seconds=10):
    """Answer the Home's 'Confirm exit' as its own buttons do: Exit stops the app (as the Manager closes apps), Continue brings
    its task back to the front. Exit took the strategy to 0 and the Home closed the
    panel; Continue took it to 101 with the app in front."""
    package = (question or {}).get('about')
    if not package or not re.fullmatch(r'[\w.]+', package):
        raise RuntimeError('The headset is not asking anything now.')
    if name == 'Exit':
        from app_catalog import close_window_app
        close_window_app(s, package, immersive=True)
    elif name == 'Continue':
        # Continue answered on the PC only closes the question and carries on, exactly
        # as the headset's own button does, whatever the pause choice and whatever the app. Starting the app's activity
        # again tore down Steam Link's stream (firmware 191: APP_CMD_PAUSE even with OpenXR visible); a second Home closes
        # the exit panel in place. If the question has already gone (answered in the headset), nothing is sent: a Home
        # press then would leave the app for the Home.
        if waiting is not None and not waiting():
            return {'answered': name, 'cleared': True, 'sent': False}
        s.shell('input', 'keyevent', '3', timeout=15, check=False)
    else:
        raise ValueError('The headset question has no button named ' + repr(name) + '.')
    still = waiting or (lambda: False)
    for _ in range(int(seconds * 2)):
        if not still():
            return {'answered': name, 'cleared': True}
        time.sleep(.5)
    return {'answered': name, 'cleared': False}


def read(s, timeout=8, check=False):
    """The question waiting in the headset, or None. check=True raises when adb did not read the log, so a caller can tell
    'no question' from 'not read'."""
    return waiting(s.shell('logcat', '-d', '-s', 'YvrDialogServiceBinder:I', timeout=timeout, check=check))


def hide(s, question, waiting=None, seconds=3):
    """Ask the notice service to hide this question, as its owner would. True when it is no longer waiting.
    `waiting` says whether it still waits; by default a fresh read of the log (the control window passes what its
    session's log reader last saw: a read of the whole log takes over 8 s while a session keeps the headset busy)."""
    if not question or not question.get('owner') or question.get('id') is None:
        return False
    data = {'pkgName': question['owner'], 'type': 'dialog', 'dialogId': question['id']}
    if question.get('name'):
        data['dialogname'] = question['name']
    text = json.dumps(data, separators=(',', ':'))
    if "'" in text:
        return False
    s.shell("content call --uri content://com.yvr.dialogcenter --method hideDialog --arg '" + text + "'", timeout=12, check=False)
    waiting = waiting or (lambda: same_dialog(question, read(s)))
    for _ in range(int(seconds * 2)):
        time.sleep(.5)
        if not waiting():
            return True
    return False


CONTROLLERS_CANCEL = 6      # the same button when the headset is not in English and names it otherwise


def click_json(question, name):
    """The click the Home would send for this button."""
    row = next((r for r in question.get('rows', []) if r.get('buttonName') == name), None)
    if row is None and name == 'Cancel' and question.get('name') == 'showNoControllerThroughDialog':
        row = next((r for r in question.get('rows', []) if r.get('viewId') == CONTROLLERS_CANCEL), None)
    if row is None:
        raise ValueError('The headset question has no button named ' + repr(name) + '.')
    return json.dumps({'dialogId': question['id'], 'fastate': question.get('fastate', 0), 'pkgName': question['owner'],
                       'bgVrPkgName': question.get('background', ''), 'buttonIndex': row.get('buttonIndex'),
                       'viewId': row.get('viewId'), 'intenturi': question.get('intent')}, separators=(',', ':'))


def answer(s, question, name, waiting=None, seconds=3):
    """Press one button as the Home would; the Home keeps showing the question, so it is hidden afterwards."""
    if question and question.get('kind') == 'exit':
        return answer_exit(s, question, name, waiting, seconds)
    if not question or not question.get('owner') or question.get('id') is None:
        raise RuntimeError('The headset is not asking anything now.')
    text = click_json(question, name)
    if "'" in text:
        raise ValueError('The question cannot be answered from this PC.')
    s.shell("content call --uri content://com.yvr.dialogcenter --method onClick --arg '" + text + "'", timeout=12, check=False)
    time.sleep(1)
    # On FW191 the headset can acknowledge Quit and still keep the permission sheet in front.
    # Reuse the read that confirms dismissal, or the live Control session's existing reader.
    underneath = question.get('underneath')
    check_permissions = underneath and any(row.get('buttonName') == name and row.get('viewId') == 13
                                           for row in question.get('rows', []))
    remaining = None
    def still_waiting():
        nonlocal remaining
        remaining = read(s)
        return same_dialog(question, remaining)
    if check_permissions and waiting is None:
        waiting = still_waiting
    result = clear(s, question, waiting, seconds)
    if check_permissions and not result.get('home_restarted'):
        current = remaining if waiting is still_waiting else getattr(s, 'headset_question', None)
        if same_dialog(underneath, current):
            result['notice'] = 'App permissions is still open. Answer it in the headset before opening the next app.'
    result['answered'] = name
    return result


def cancel(s, question):
    """Press Cancel and hide the question, and nothing more: True when it is gone. The Home is never restarted here."""
    if not question or not question.get('owner') or question.get('id') is None:
        return False
    try:
        text = click_json(question, 'Cancel')
    except ValueError:
        return False
    if "'" in text:
        return False
    s.shell("content call --uri content://com.yvr.dialogcenter --method onClick --arg '" + text + "'", timeout=12, check=False)
    time.sleep(1)
    return hide(s, question)


def clear(s, question=None, waiting=None, seconds=3):
    if hide(s, question, waiting, seconds):
        return {'cleared': True, 'home_restarted': False, 'hidden': True}
    before = (s.shell('pidof', HOME, timeout=8, check=False) or '').strip()
    s.shell('am', 'force-stop', HOME, timeout=20)
    for _ in range(30):
        time.sleep(.5)
        now = (s.shell('pidof', HOME, timeout=8, check=False) or '').strip()
        if now and now != before:
            return {'cleared': True, 'home_restarted': True}
    # The Home starts again on its own; the question is hidden the moment it stops.
    return {'cleared': True, 'home_restarted': False}


def execute(action, button=None):
    from session import Session, ANY, headset_reserved
    s = Session('home')
    s.firmware_policy = ANY
    if action == 'status':
        return {'question': read(s)}
    if headset_reserved(s):  # here or in another checkout of this repository
        raise RuntimeError('The headset is in use by another session; nothing was changed.')
    s.identity()
    question = read(s)
    result = answer(s, question, button) if action == 'answer' else clear(s, question)
    result['question'] = {k: v for k, v in (question or {}).items() if k in ('title', 'name', 'buttons', 'about')}
    return result


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', choices=['status', 'clear', 'answer'], required=True)
    parser.add_argument('--button', help='with answer: the button name, as the question shows it')
    args = parser.parse_args(argv)
    if args.action == 'answer' and not args.button:
        parser.error('--button is required with answer')
    try:
        print(json.dumps({'success': True, 'result': execute(args.action, args.button)}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
