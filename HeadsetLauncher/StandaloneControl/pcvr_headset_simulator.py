"""Use the stock headset controller simulator inside an owned session."""
from contextlib import contextmanager
import re
import shlex
import subprocess
import time
from session import NO_WINDOW


def connections(session):
    dataset = session.shell('dumpsys', 'android.yvr.trackingservice', '-m', 'dataset', 'show')
    match = re.search(r'(?m)^CtrlConInfo:\[([01]):([01])\]', dataset)
    if not match:
        raise RuntimeError('The headset controller connection state is unavailable.')
    return match.groups()


# The remote shell owns both simulated connections. EOF also runs its cleanup
# if the Manager exits before its normal session teardown.
SIMULATE_PAIR = """
simulate() { dumpsys android.yvr.trackingservice -m dataset simulate "$@"; }
cleanup() {
    if [ "$right" = 1 ]; then simulate disconnect right; fi
    if [ "$left" = 1 ]; then simulate disconnect left; fi
}
left=0
right=0
trap cleanup EXIT
trap 'exit 1' HUP TERM
left=1
simulate connect left || exit 1
right=1
simulate connect right || exit 1
read -r -t 900 line || :
"""


@contextmanager
def _headset_pair(session, report_key, report, save):
    lease = session._json(session.reservation) or {}
    if lease.get('sessao') != session.id:
        raise RuntimeError('This session does not hold the headset reservation.')
    session.identity()
    if connections(session) != ('0', '0'):
        raise RuntimeError('The headset already has a connected controller.')
    record = report[report_key] = {'before': '0:0'}
    log_name = report_key.replace('_', '-') + '.log'
    with (session.output / log_name).open('w', encoding='utf-8') as log:
        child = subprocess.Popen(
            [str(session.adb), '-s', session.endpoint, 'shell', '-T', 'sh', '-c', shlex.quote(SIMULATE_PAIR)],
            stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        record['restored'] = None
        try:
            def connected():
                if child.poll() is not None:
                    raise RuntimeError('The stock headset simulator exited during connection.')
                return connections(session) == ('1', '1')
            session._wait(connected, 10, 'The headset did not confirm both simulated connections.')
            record['connected'] = '1:1'
            save()
            yield record
        finally:
            child.stdin.close()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(5)
            session.identity()
            session._wait(lambda: connections(session) == ('0', '0'), 8,
                          'Headset controller disconnection was not confirmed.')
            record['restored'] = '0:0'
            # The stock pair also logs battery levels that look like physical controllers.
            import headset_battery
            headset_battery.note_virtual_controllers_ended(session)
            save()


@contextmanager
def headset_pair(connection):
    if not connection.reserved:
        raise RuntimeError('This PC VR session does not hold the headset reservation.')
    with _headset_pair(connection.s, 'test_headset_controllers', connection.report, connection._save) as record:
        yield record


def press_headset_menu(session):
    """Hold the headset's left Menu in an owned mirror session."""
    if session.closed or not session.reserved or session.input_enabled:
        raise RuntimeError('Turn off motion control before using the headset Menu.')
    with _headset_pair(session, 'headset_menu', session.report, session._save) as record:
        _hold_menu(session, record)


def _hold_menu(session, record, sleep=None, seconds=1.5):
    def edge(action):
        reply = session.shell('dumpsys', 'android.yvr.trackingservice', '-m', 'dataset',
                              'simulate', action, 'Start', timeout=8)
        record[action] = reply
        if not any(line.strip() == f'Start {action}' for line in reply.splitlines()):
            raise RuntimeError(f'The headset did not confirm Menu {action}.')

    try:
        edge('down')
        (sleep or time.sleep)(seconds)
    finally:
        edge('up')


def press_connection_menu(connection, sleep=None, seconds=1.5):
    """Press the headset's left Menu during a PC VR connection: 1.5 s opens the Virtual Desktop menu, a short press
    (0.2 s) closes it and returns to VR.
    The headset's own two simulated controllers are connected only for the press and disconnected after it;
    the SteamVR virtual controllers on this PC are a separate driver and are not touched."""
    if not connection.reserved:
        raise RuntimeError('This PC VR session does not hold the headset reservation.')
    with _headset_pair(connection.s, 'headset_menu', connection.report, connection._save) as record:
        _hold_menu(connection.s, record, sleep, seconds)
