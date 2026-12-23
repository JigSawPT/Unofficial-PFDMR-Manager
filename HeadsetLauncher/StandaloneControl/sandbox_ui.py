"""Validated guest UI requests routed to the Control window's existing callbacks.

No Tk, Windows Sandbox, network or device access occurs here. Text is never included in
receipts. The real text/catalog/system-dialog operations keep their own checks.
"""
import re

ACTIONS = ('prepare_text', 'send_text', 'system_dialog', 'align_aim', 'point_aim', 'refresh_apps', 'open_app')


def validate(command):
    action = command.get('action')
    if action not in ACTIONS:
        raise ValueError('Unknown Sandbox UI action.')
    if action == 'send_text':
        text = command.get('text')
        if not isinstance(text, str) or not 1 <= len(text) <= 4096 or not text.isprintable():
            raise ValueError('Enter 1 to 4096 printable characters; form submission is separate.')
        if type(command.get('hardware')) is not bool or type(command.get('generation')) is not int or command['generation'] < 0:
            raise ValueError('Retain the text dialog context and keyboard choice.')
        if not isinstance(command.get('package'), str) or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', command['package']):
            raise ValueError('Retain the text dialog app.')
    elif action == 'system_dialog' and command.get('resource') is not None:
        from system_dialog import BUTTONS
        if command['resource'] not in BUTTONS or not isinstance(command.get('dialog_token'), str) or not re.fullmatch(r'[a-f0-9]{64}', command['dialog_token']):
            raise ValueError('Choose a button from the displayed Android system dialog.')
    elif action == 'open_app':
        from app_catalog import component
        component(command.get('component'))
    return action


class UiActions:
    def __init__(self, callbacks):
        self.callbacks = callbacks

    def dispatch(self, command):
        action = validate(command)
        if action == 'send_text':
            # Only the shared callback sees the text. The receipt is an
            # acceptance of this request, not proof of the field's contents.
            self.callbacks[action](command['text'], command['hardware'], command['generation'], command['package'])
            return {'accepted': True, 'characters': len(command['text'])}
        if action == 'system_dialog':
            self.callbacks[action](command.get('resource'), command.get('dialog_token'))
            return {'accepted': True}
        if action == 'open_app':
            self.callbacks[action](command['component'])
            return {'accepted': True, 'visible_effect_confirmed': False}
        return self.callbacks[action]()


def text_context(session):
    from session import DEOVR_PACKAGES
    if session is None or session.closed or not session.reserved or not session.input_ready:
        raise RuntimeError('Start control and focus a field in the headset app first.')
    if session.active_package in ('com.yvr.spatialhome', 'com.yvr.main'):
        # In Cursor mode the PC keyboard already types into the clicked field.
        raise RuntimeError('Click the field in the picture, then type on this keyboard.' if getattr(session, 'mode', None) == 'cursor'
                           else 'Use Cursor mode, click the field in the picture, then type on this keyboard.')
    return {'generation': session.input_generation, 'package': session.observed_package,
            'hardware': session.observed_package in DEOVR_PACKAGES}


def send_app_text(session, text, hardware, generation, package):
    context = text_context(session)
    if (context['generation'], context['package']) != (generation, package):
        raise RuntimeError('The app changed after the text dialog opened. Nothing was sent.')
    from immersive_keyboard import send_text
    return send_text(session, text, generation=generation, package=package, hardware=hardware)


def catalog_request(session, request, live_run):
    if request.get('action') not in ('refresh', 'launch'):
        raise ValueError('Only inventory and opening apps are available in this picker.')
    if session is None or session.closed or not session.reserved or not getattr(session, 'input_enabled', True):
        raise RuntimeError('Switch control on before choosing a headset app.')
    if live_run is None:
        raise RuntimeError('The existing live control session is required; no second owner was started.')
    from app_catalog import execute
    return execute(request, live_run=live_run)
