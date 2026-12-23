"""Explicit Android permission-dialog actions under the existing headset owner."""
import hashlib
import json
import re
from session import HERE, utc

PACKAGE = 'pt.pfdm.systemdialogs'
COMPONENT = PACKAGE + '/.SystemDialogInstrumentation'
BUTTONS = frozenset(('permission_allow_button', 'permission_allow_foreground_only_button',
                     'permission_allow_one_time_button', 'permission_deny_button',
                     'permission_deny_and_dont_ask_again_button', 'permission_allow_selected_button'))


# Without this, the window showed the helper's Java exception as it came
# ("java.lang.IllegalStateException: No supported Android permission dialog is active.").
NO_DIALOG = 'The headset is not showing a permission request now.'


def plain_error(text):
    """The helper's error in plain words: without the Java exception class, and 'no dialog' said simply."""
    message = re.sub(r'^(?:[A-Za-z_$][\w$]*\.)+[A-Za-z_$][\w$]*(?:Exception|Error):\s*', '', text.strip()).strip()
    if message == 'No supported Android permission dialog is active.':
        return NO_DIALOG
    return message or 'The system dialog request was not confirmed. Refresh before trying another action.'


def parse_result(output):
    codes = re.findall(r'(?m)^INSTRUMENTATION_CODE:\s*(-?\d+)\s*$', output)
    payloads = re.findall(r'(?m)^INSTRUMENTATION_RESULT: payload=(.*)$', output)
    if codes != ['0'] or len(payloads) != 1:
        errors = re.findall(r'(?m)^INSTRUMENTATION_RESULT: error=(.*)$', output)
        raise RuntimeError(plain_error(errors[-1]) if errors else 'The system dialog request was not confirmed. Refresh before trying another action.')
    payload = json.loads(payloads[0])
    if payload.get('package') != 'com.android.permissioncontroller' or not isinstance(payload.get('window'), int):
        raise ValueError('Invalid Android system-dialog response.')
    if not isinstance(payload.get('buttons'), list):
        raise ValueError('Invalid Android system-dialog buttons.')
    if not re.fullmatch(r'[a-f0-9]{64}', payload.get('token', '')):
        raise ValueError('Invalid Android system-dialog identity.')
    for button in payload['buttons']:
        if button.get('id') not in BUTTONS or not isinstance(button.get('label'), str):
            raise ValueError('Invalid Android permission button.')
    return payload


def verify_helper():
    receipt = json.loads((HERE / 'build/system-dialog-receipt.json').read_text(encoding='utf-8'))
    if receipt.get('package') != PACKAGE:
        raise RuntimeError('The PFDM system-dialog helper build is not available.')
    for name, expected in receipt['sha256'].items():
        path = (HERE / name).resolve()
        if not path.is_relative_to(HERE) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError("Some of the Manager's files do not match this version (system dialog helper). Reinstall the Manager, then try again.")


def request(session, *, token=None, resource=None):
    """Inspect by default. Bind a click to the displayed request and choices."""
    action = 'inspect' if resource is None else 'click'
    if action == 'click' and (resource not in BUTTONS or not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token)):
        raise ValueError('Choose a button from the current system dialog.')
    if session.closed or not session.reserved:
        raise RuntimeError('Start headset control before opening a system dialog.')
    reservation = session._json(session.reservation)
    if not reservation or reservation.get('sessao') != session.id:
        raise RuntimeError('The headset reservation changed; no system action was sent.')
    with session.lock:
        session.identity()
        if not getattr(session, '_system_dialog_helper_ready', False):
            verify_helper()
            session._system_dialog_helper_owned = True
            (session.output / 'system-dialog-helper.json').write_text(json.dumps({'owned': True, 'package': PACKAGE}), encoding='utf-8')
            session.shell('touch', '/data/local/tmp/pfdm-system-dialog-' + session.id + '.owned')
            installed = session.adb_run('install', '-r', HERE / 'build/system-dialog.apk', timeout=40)
            if not re.search(r'(?m)^Success\s*$', installed):
                raise RuntimeError('The PFDM system-dialog helper installation was not confirmed.')
            session._system_dialog_helper_ready = True
        if session.closed:
            raise RuntimeError('Headset control ended; the system action was discarded.')
        args = ['am', 'instrument', '-w', '-r', '-e', 'action', action]
        if action == 'click':
            args += ['-e', 'token', token, '-e', 'resource', resource]
        output = session.shell(*args, COMPONENT, check=False, timeout=23)
        result = parse_result(output)
        if action == 'click' and result.get('accepted') is not True:
            raise RuntimeError('Android did not accept this button action. Refresh the system dialog.')
        session.report.setdefault('system_dialog_actions', []).append({
            'utc': utc(), 'action': action, 'window': result['window'],
            'token': result['token'], 'resource': resource, 'accepted': result.get('accepted')})
        session._save()
        return result


def cleanup(session):
    """Remove only the temporary helper acquired by this session."""
    if not getattr(session, '_system_dialog_helper_owned', False):
        return
    with session.lock:
        session.identity()
        installed = session.shell('pm', 'list', 'packages', '--user', '0', PACKAGE).strip()
        reply = session.adb_run('uninstall', PACKAGE, check=False, timeout=30) if installed else 'Already absent'
        absent = not session.shell('pm', 'list', 'packages', '--user', '0', PACKAGE).strip()
        session.report['system_dialog_cleanup'] = {'reply': reply, 'package_absent': absent}
        if not absent:
            raise RuntimeError('The temporary Android system-dialog helper is still installed.')
        session._system_dialog_helper_ready = session._system_dialog_helper_owned = False
        session.shell('rm', '-f', '/data/local/tmp/pfdm-system-dialog-' + session.id + '.owned')
        (session.output / 'system-dialog-helper.json').write_text(json.dumps({'owned': False, 'package': PACKAGE}), encoding='utf-8')
