"""Where the Manager keeps its small state files; importing is inert.

HeadsetLauncher/state/<name> normally. PFDM_STATE_DIR moves them (a portable copy or a trial). Under a test runner
(unittest imported) they go to a throwaway folder of that process instead, so no suite ever writes the real files
(once the suites wrote made-up lines into the real power-key journal).
"""
import atexit
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPLACE_WAIT = 5.0    # seconds a write waits for a program that holds the file open before it reports the failure
READ_WAIT = 2.0       # the same for a read
REAL = Path(__file__).resolve().parents[1] / 'state'
_throwaway = []


def while_busy(action, wait):
    """Windows refuses to read or replace a file that another program has open for a moment (the launcher reading a
    choice, another writer's read, an indexer, an antivirus): PermissionError, WinError 5 or 32. Try again for a few
    seconds before giving up; nothing is lost meanwhile, because the old file stays as it was. Only that error waits: a
    file that is not there, or a disk that is full, is reported at once."""
    deadline = time.monotonic() + wait
    pause = 0.01
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(pause)
            pause = min(pause * 2, 0.1)


def read_text(path, encoding='utf-8', wait=None):
    """Path(path).read_text that waits while the file is busy (READ_WAIT)."""
    return while_busy(lambda: Path(path).read_text(encoding=encoding), READ_WAIT if wait is None else wait)


def replace(source, target, wait=None):
    """os.replace that waits while the target is busy (REPLACE_WAIT)."""
    return while_busy(lambda: os.replace(source, target), REPLACE_WAIT if wait is None else wait)


def under_tests():
    # No module of the Manager imports unittest; every suite does.
    return 'unittest' in sys.modules


def folder():
    chosen = os.environ.get('PFDM_STATE_DIR')
    if chosen:
        return Path(chosen)
    if under_tests():
        if not _throwaway:
            _throwaway.append(Path(tempfile.mkdtemp(prefix='pfdm-test-state-')))
            atexit.register(shutil.rmtree, _throwaway[0], True)
        return _throwaway[0]
    return REAL


def path(name):
    return folder() / name


def checkouts(root):
    """The folders of every checkout of this repository: the main folder and its git worktrees, read from .git
    without running git. A copy without .git (a portable package, a test folder) is only itself."""
    root = Path(root).resolve()
    git = root / '.git'
    try:
        if git.is_file():
            # A worktree: "gitdir: <main>/.git/worktrees/<name>".
            common = Path(git.read_text(encoding='utf-8').split(':', 1)[1].strip())
            common = (common if common.is_absolute() else root / common).resolve().parents[1]
        elif git.is_dir():
            common = git
        else:
            return [root]
    except (OSError, IndexError):
        return [root]
    found = [root, common.parent]
    for gitdir in sorted((common / 'worktrees').glob('*/gitdir')):
        try:
            found.append(Path(gitdir.read_text(encoding='utf-8').strip()).parent)
        except OSError:
            pass
    return list(dict.fromkeys(path.resolve() for path in found))


def _real(path):
    try:
        return Path(path).resolve()
    except (OSError, ValueError):
        return Path(path)


def _same(text, folder):
    try:
        return Path(text).resolve() == folder
    except (OSError, ValueError):
        return False


_MANAGER_SESSION_PREFIXES = ('standalone-', 'wifi-pairing-', 'reset-')
_READ_ONLY_MODES = frozenset((
    'read_only', 'read-only', 'readonly',
    'so_leitura', 'só leitura', 'so leitura', 'somente_leitura', 'somente leitura',
))
_READ_ONLY_NOTES = (
    'nada', 'nothing', 'só leitura', 'so leitura', 'somente leitura', 'read-only', 'read only',
)


def is_manager_session_id(sessao):
    """True when sessao names a Manager-owned operation (Control, PC VR, Care, pairing, reset)."""
    return isinstance(sessao, str) and sessao.startswith(_MANAGER_SESSION_PREFIXES)


def is_read_only_reservation(data):
    """True when a parsed headset-reserva.json belongs to a read-only agent without a Manager session.

    Such a reservation never blocks the Manager's own sessions or owner (a forgotten
    read-only reservation used to block Connect). A Manager session, an active writing session, or an
    unreadable/non-dict reservation always blocks."""
    if not isinstance(data, dict):
        return False
    if is_manager_session_id(data.get('sessao')):
        return False
    if any(data.get(key) is True for key in ('read_only', 'readonly', 'so_leitura', 'somente_leitura')):
        return True
    mode = data.get('mode') if isinstance(data.get('mode'), str) else data.get('modo')
    if isinstance(mode, str) and mode.strip().lower() in _READ_ONLY_MODES:
        return True
    note = data.get('o_que_vai_mudar')
    if isinstance(note, str):
        low = note.strip().lower()
        for prefix in _READ_ONLY_NOTES:
            if low == prefix or (low.startswith(prefix) and low[len(prefix)] in ' :;(,.-—–'):
                return True
    return False


def read_reservation(path):
    """Best-effort parse of a headset-reserva.json file; returns a dict or None."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_read_only_reservation_file(path):
    """True when path exists and is a readable read-only agent reservation without a Manager session."""
    return is_read_only_reservation(read_reservation(path))


def own_session_words(path):
    """Plain words when the holder is a running session of this same Manager (its own Mirror, Cursor, Motion controllers or
    PC VR Direct connection), else ''. Without it, Connect with Start mirroring running said only
    "in use by another session ... Held by: standalone-..."; the session is now named."""
    data = read_reservation(path)
    if not data or data.get('projeto') != 'PDFM_MANAGER' or not re.fullmatch(r'standalone-[0-9a-f]{32}', str(data.get('sessao') or '')):
        return ''
    pid, created = data.get('pid'), data.get('created_ticks')
    if type(pid) is int and type(created) is int:
        try:
            from parent_process import is_instance_alive
            if not is_instance_alive(pid, created):
                return ''
        except (ImportError, OSError):
            pass
    if str(data.get('o_que_vai_mudar') or '').startswith(('Steam Link connection:', 'Virtual Desktop connection:')):
        return 'PC VR Direct is connected in this Manager. Press the "Disconnect" button in PC VR Direct, then try again.'
    return 'A session is already running in this Manager. Press the "Stop session" button in the main window, then try again.'


def describe_reservation(path):
    """Short plain-English summary of who holds a headset-reserva.json file, or '' when unreadable/empty."""
    data = read_reservation(path)
    if not data:
        return ''
    who = []
    project = data.get('projeto')
    sessao = data.get('sessao')
    if isinstance(project, str) and project.strip() and project.strip() != 'PDFM_MANAGER':
        who.append(project.strip()[:80])
    if isinstance(sessao, str) and sessao.strip():
        who.append(sessao.strip()[:80])
    elif not who and isinstance(project, str) and project.strip():
        who.append(project.strip()[:80])
    details = []
    note = data.get('o_que_vai_mudar')
    if isinstance(note, str) and note.strip():
        text = ' '.join(note.split())
        if len(text) > 120:
            text = text[:117] + '...'
        details.append(text)
    pid = data.get('pid')
    if type(pid) is int and pid > 0:
        details.append(f'PID {pid}')
    if not who and not details:
        return ''
    lead = ' / '.join(who) if who else 'another process'
    return f"Held by: {lead}{(' (' + ', '.join(details) + ')') if details else ''}."


def held_elsewhere(root):
    """The headset reservation of another checkout of this repository whose holder still runs, or None.

    Each checkout keeps its own HeadsetLauncher/state, so a Manager or a tool run from another checkout would not
    see the reservation held in the main folder, and two programs could use the headset at once.
    A reservation that names a process (pid and created_ticks) that has ended is left for its own checkout to
    clear; one without them, or unreadable, counts as held. A reservation may list in "covers" the
    checkouts whose Manager it runs: sessions started there are its own and are not refused."""
    own = Path(root).resolve()
    if under_tests() and own == REAL.parents[1].resolve():
        return None  # suites never depend on what other checkouts hold now; tests build their own checkouts
    mine = _real(own / 'HeadsetLauncher' / 'state' / 'headset-reserva.json')
    for folder in checkouts(own):
        if folder == own:
            continue
        path = folder / 'HeadsetLauncher' / 'state' / 'headset-reserva.json'
        if _real(path) == mine:
            continue  # a checkout whose state folder is a junction to ours (seen in an old worktree)
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return path
        if not isinstance(data, dict):
            return path
        if is_read_only_reservation(data):
            continue
        covers = data.get('covers')
        if isinstance(covers, list) and any(isinstance(item, str) and _same(item, own) for item in covers):
            continue
        pid, created = data.get('pid'), data.get('created_ticks')
        if type(pid) is int and type(created) is int:
            try:
                from parent_process import is_instance_alive
                if not is_instance_alive(pid, created):
                    continue
            except (ImportError, OSError):
                pass
        return path
    return None
