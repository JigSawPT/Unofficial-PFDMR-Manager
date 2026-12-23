"""Support for the Manager's own temporary Home widget."""
from pathlib import Path
import re
import shlex
import time

HOME = 'com.yvr.spatialhome'
OPEN_ACTION = HOME + '.action.OPEN_WIDGET'
CLOSE_ACTION = HOME + '.action.CLOSE_WIDGET'
APPMGR = 'com.yvr.downloadmanager'
INSTALL_ACTION = 'com.yvr.action.INSTALL_WIDGET'
REMOVE_ACTION = 'com.yvr.action.REMOVE_WIDGET'


def receiver_guard(raw, pid):
    """Require the live AppManager install/remove filter at the expected PID/UID."""
    registered = raw.split('Receiver Resolver Table:')[0]
    matches = [block for block in re.split(r'(?m)^\s*\* ReceiverList', registered)[1:]
               if re.search(r'\bpid=' + str(pid) + r'\s+uid=1000\b', block)
               and APPMGR in block and '"' + INSTALL_ACTION + '"' in block
               and '"' + REMOVE_ACTION + '"' in block]
    if len(matches) != 1:
        raise RuntimeError('No unique fresh AppManager dynamic INSTALL/REMOVE receiver at expected PID/UID')
    block = matches[0]
    if re.search(r'(?i)(?:requiredPermission|permission)\s*[:=]\s*(?!null\b|none\b)([A-Za-z][\w.]+)', block):
        raise RuntimeError('Receiver shows an explicit permission requirement; no grants attempted')
    if re.search(r'(?i)exported\s*[:=]\s*false', block):
        raise RuntimeError('Receiver explicitly not exported')
    return {'pid': pid, 'uid': 1000, 'filter_block': block,
            'runtime_export_permission_fields_may_be_absent': True,
            'not_a_proof_of_gateway_acceptance': True}


def home_receiver_guard(raw, pid, action=OPEN_ACTION):
    if action not in (OPEN_ACTION, CLOSE_ACTION):
        raise ValueError('Fixed Home actions only')
    registered = raw.split('Receiver Resolver Table:')[0]
    blocks = [block for block in re.split(r'(?m)^\s*\* ReceiverList', registered)[1:]
              if re.search(r'\bpid=' + str(pid) + r'\s+uid=1000\b', block)
              and HOME in block and '"' + action + '"' in block]
    if len(blocks) != 1:
        raise RuntimeError('Fresh Home OPEN_WIDGET receiver missing/ambiguous at current PID/UID1000')
    block = blocks[0]
    if re.search(r'(?i)exported\s*[:=]\s*false', block):
        raise RuntimeError('Home OPEN receiver explicitly not exported')
    if re.search(r'(?i)(?:requiredPermission|permission)\s*[:=]\s*(?!null\b|none\b)([A-Za-z][\w.]+)', block):
        raise RuntimeError('Home OPEN receiver requires permission; no grants')
    return {'pid': pid, 'uid': 1000, 'block': block}


def allocate_version(ledger):
    """Reserve a new version locally, starting above old campaign versions.

    Wall-clock seconds also give a fresh installation a newer widget version than
    an earlier installation. Atomic directory creation resolves same-second reuse.
    """
    ledger = Path(ledger)
    ledger.mkdir(parents=True, exist_ok=True)
    current = [int(path.name[1:]) for path in ledger.iterdir()
               if path.is_dir() and re.fullmatch(r'v[0-9]+', path.name)]
    version = max([127, int(time.time())] + current) + 1
    while True:
        try:
            (ledger / ('v' + str(version))).mkdir()
            return version
        except FileExistsError:
            version += 1


def reap_abandoned_acks(session, config):
    """Remove only old, complete Home receipts whose writers have exited."""
    session.identity()
    download = '/sdcard/Download/'
    index = session.shell('ls -1 ' + download + 'pfdm-home-focus-*.ack '
                          + download + 'pfdm-home-input-*.ack', check=False)
    removed = []
    for path in index.splitlines():
        match = re.fullmatch(r'/sdcard/Download/pfdm-home-(focus|input)-([0-9a-f]{32})\.ack', path)
        if not match:
            continue
        name = shlex.quote(path)
        stat = "stat -c '%i|%s|%Y' " + name
        digest = "sha256sum " + name
        record = session.shell(f'test -f {name} && test ! -L {name} && '
                               f'{{ date +%s; {stat}; head -c 512 {name}; {digest}; }}', check=False)
        parts = record.splitlines()
        if len(parts) != 4 or not parts[0].isascii() or not parts[0].isdecimal():
            continue
        now, file_stat, header, checksum = parts
        meta = re.fullmatch(r'[0-9]+\|([0-9]+)\|([0-9]+)', file_stat)
        hashed = re.fullmatch(r'([0-9a-f]{64})\s+' + re.escape(path), checksum)
        if not meta or not hashed or not 0 < int(meta[1]) < 512 or int(now) - int(meta[2]) <= 86400:
            continue
        fields = header.split('|')
        magic = 'PFDM_HOME_FOCUS1' if match[1] == 'focus' else 'PFDM_HOME_MODE1'
        if len(fields) < 5 or fields[:2] != [magic, match[2]] or not re.fullmatch(r'[1-9][0-9]{0,8}', fields[2]):
            continue
        pid = fields[2]
        # Re-check the file, the on-device process list and the active config
        # immediately before removing this one validated path.
        cfg = shlex.quote(config)
        preflight = (
            f'test -f {name} && test ! -L {name} && '
            f'test "$({stat})" = {shlex.quote(file_stat)} && '
            f'test "$({digest})" = {shlex.quote(checksum)} || exit 0\n'
            f'if test -e {cfg} || test -L {cfg}; then\n'
            f'  test -f {cfg} && test ! -L {cfg} && '
            f"IFS='|' read -r serial firmware boot token rest < {cfg} && "
            f'test "$token" != {match[2]} || exit 0\n'
            'fi\n'
            'pids=$(ps -A -o PID) || exit 0\n'
            'first=$(printf "%s\\n" "$pids" | head -n 1)\n'
            'test "$(echo $first)" = PID || exit 0\n'
            f"if printf '%s\\n' \"$pids\" | grep -Eq '^[[:space:]]*{pid}[[:space:]]*$'"
            f' || test -d /proc/{pid}; then exit 0; fi\n'
            f'rm -- {name} && echo REMOVED'
        )
        if session.shell(preflight, check=False) == 'REMOVED':
            removed.append(path)
    return removed
