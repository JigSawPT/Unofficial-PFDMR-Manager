"""Explicit text batches for a field already focused by the immersive VR ray."""
import subprocess
from home_keyboard import NO_ANSWER, text_commands
from live_session import live_foreground
from home_widget import HOME


def _foreground(session):
    return live_foreground(session.shell('dumpsys', 'activity', 'activities', timeout=4),
                           session.shell('dumpsys', 'window', timeout=4))


def _send_hardware(session, text, *, generation, package):
    """One batch through the temporary own keyboard, for apps that ignore `input`.

    The keyboard, its layout provider and their files exist only for this batch.
    Session close cancels it through `session._keyboard_batch`.
    """
    from uhid_keyboard import KeyboardBatch

    def check():
        if (session.closed or not session.reserved or not session.input_ready
                or generation != session.input_generation
                or package != session.observed_package
                or package in (None, HOME, 'com.yvr.main', 'com.android.permissioncontroller')):
            raise RuntimeError('The app changed or input is paused. Text was discarded without retrying.')

    def verify():
        with session.lock:
            check()
            session.identity()
            if _foreground(session) != package:
                raise RuntimeError('The foreground app changed. Text was discarded without retrying.')
            check()

    verify()
    with session.lock:
        check()
        if getattr(session, '_keyboard_batch', None) is not None:
            raise RuntimeError('Another text batch is still running. Nothing was sent.')
        batch = session._keyboard_batch = KeyboardBatch(session)
    row = {'package': package, 'generation': generation, 'characters': len(text),
           'route': 'hardware', 'delivered': False}
    failure = None
    try:
        batch.start()
        # Preparing the keyboard takes seconds; the user may have left the app.
        verify()
        batch.send(text)
        row['delivered'] = True
    except BaseException as error:
        failure = error
        row['error'] = type(error).__name__ + ': ' + str(error)
        raise
    finally:
        cleanup = None
        try:
            batch.close()
        except Exception as error:
            cleanup = error
        row['cleanup_errors'] = batch.report.get('cleanup_errors')
        with session.lock:
            if getattr(session, '_keyboard_batch', None) is batch:
                session._keyboard_batch = None
            session.report.setdefault('immersive_text_batches', []).append(row)
            session._save()
        # The reason typing failed is what the user needs; a cleanup error
        # alone is raised, and both are kept in the session report.
        if cleanup is not None and failure is None:
            raise cleanup


def send_text(session, text, *, generation, package, hardware=False):
    """Send once to the retained foreground app; never log the entered text."""
    if not isinstance(text, str) or not text or any(not c.isprintable() for c in text):
        raise ValueError('Enter printable text. Return and form submission are separate actions.')
    if hardware:
        return _send_hardware(session, text, generation=generation, package=package)
    commands, unsupported = text_commands([('text', c) for c in text])
    # The clipboard paste the Home cursor keyboard uses for the euro and emoji is not proved in VR apps.
    if unsupported or any(isinstance(command, tuple) for command in commands):
        raise ValueError('Some characters do not have an Android keyboard mapping. Nothing was sent.')
    with session.lock:
        def check():
            if (session.closed or not session.reserved or not session.input_ready
                    or generation != session.input_generation
                    or package != session.observed_package
                    or package in (None, HOME, 'com.yvr.main', 'com.android.permissioncontroller')):
                raise RuntimeError('The app changed or input is paused. Text was discarded without retrying.')
        check()
        session.identity()
        if _foreground(session) != package:
            raise RuntimeError('The foreground app changed. Text was discarded without retrying.')
        check()
        # This is an explicit typing action after the user focused a field. A
        # focused Android window cannot certify a VR app's internal field focus.
        # Keep the same display-0 map proved by ray-focused Wolvic, and do not
        # silently focus a field or submit a form on the user's behalf.
        for command in commands:
            check()
            try:
                session.shell('input -d 0 ' + command, timeout=5)
            except subprocess.TimeoutExpired:
                raise RuntimeError(NO_ANSWER) from None      # its own words hold what was typed
        session.report.setdefault('immersive_text_batches', []).append(
            {'package': package, 'generation': generation, 'characters': len(text), 'display': 0})
        session._save()
