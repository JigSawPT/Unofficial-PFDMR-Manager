"""First-install notice for the Manager's own headset helper.

Every existing installer uses this gate. Package read errors are not absence;
an existing installation keeps its ordinary install -r update path.
"""
import json
import os
from pathlib import Path
import re
import subprocess

HOST = 'pt.pfdm.standaloneinput'
HERE = Path(__file__).resolve().parent
NOTICE = 'This action needs a small helper on the headset.'


def _identity(value):
    if not isinstance(value, dict) or not value.get('serial') or not value.get('boot'):
        raise RuntimeError('The headset identity was not confirmed.')
    return str(value['serial']), str(value['boot'])


def _cancelled(session):
    stopped = getattr(session, 'follow_stop', None)
    return (getattr(session, 'closed', False) or
            getattr(session, '_helper_notice_cancelled', False) or
            (stopped is not None and stopped.is_set()))


def cancel_notice(session):
    """Cancel only the exact notice process created for this session."""
    session._helper_notice_cancelled = True
    child = getattr(session, '_helper_notice_process', None)
    if child is not None and child.poll() is None:
        child.terminate()


REASONS = ('steamlink', 'wifi')   # the window's own wording for an offer made for that reason (HelperInstallDialog.cs)


def request_notice(session, identity, reason=None):
    if os.name != 'nt':
        raise RuntimeError(NOTICE)
    serial, boot = _identity(identity)
    executable = HERE.parent / 'PFDMHeadset.exe'
    if reason is not None and reason not in REASONS:
        raise ValueError('Unknown reason for the helper notice.')
    child = subprocess.Popen([str(executable), '--confirm-helper-install', serial, boot, str(os.getpid()),
                              *([reason] if reason else [])],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding='utf-8', creationflags=0x08000000)
    session._helper_notice_process = child
    try:
        while True:
            if _cancelled(session):
                cancel_notice(session)
                raise InterruptedError('Startup was cancelled.')
            try:
                output, _ = child.communicate(timeout=.2)
                break
            except subprocess.TimeoutExpired:
                continue
        if child.returncode:
            return False
        reply = json.loads(output)
        return reply.get('approved') is True and _identity(reply) == (serial, boot)
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
        session._helper_notice_process = None


def ensure_helper(session, *, confirm=None, reason=None):
    before = session.identity()
    identity = _identity(before)
    listing = session.shell('pm', 'list', 'packages', '--user', '0')
    lines = listing.splitlines()
    if not lines or any(not re.fullmatch(r'package:[A-Za-z0-9_.]+', line) for line in lines):
        raise RuntimeError('The installed package list could not be read.')
    if _identity(session.identity()) != identity:
        raise RuntimeError('The headset identity changed; nothing was installed.')
    present = 'package:' + HOST in lines
    if not present:
        if _cancelled(session):
            raise InterruptedError('Startup was cancelled.')
        accepted = (confirm or (lambda value: request_notice(session, value, reason=reason)))(before)
        if not accepted:
            raise InterruptedError(NOTICE)
        if _cancelled(session):
            raise InterruptedError('Startup was cancelled.')
        if _identity(session.identity()) != identity:
            raise RuntimeError('The headset identity changed; nothing was installed.')
    session.report['helper_install'] = {'package': HOST, 'present_before': present,
                                       'serial': identity[0], 'boot': identity[1],
                                       'notice_accepted': not present}
    return session.adb_run('install', '-r', str(HERE / 'build/host.apk'), timeout=40)
