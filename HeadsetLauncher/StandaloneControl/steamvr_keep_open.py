"""SteamVR and the game stay open when Steam Link leaves the headset; importing is inert.

What it fixes (seen with SteamVR 2.19.7, vrserver.txt): when Steam Link stops talking to
the PC (closed in the headset, the headset asleep, the Wi-Fi gone), Steam Link's driver on the PC waits 30 seconds and then
closes SteamVR and the game ("vrlink: Connection inactive for 30.15 > 30 seconds. Sending quit event."). PC VR Direct then
cannot keep the game for the person to come back to. The wait is SteamVR's own setting driver_vrlink /
wirelessShutdownTimeout, 30 by default (drivers/vrlink/resources/settings/default.vrsettings); SteamVR's settings call it
"On disconnect, exit SteamVR after" and offer "Never", which is 0.

Switched on, the Manager writes "wirelessShutdownTimeout" : 0 into the driver_vrlink section of SteamVR's own settings
(Steam/config/steamvr.vrsettings) and nothing else. Switched off, the file goes back to what it was: byte for byte when
nothing else changed in it since, otherwise only that one key goes back (its old value, or no key at all when there was
none), and only while it still holds the 0 written here.

SteamVR reads the file when it starts and writes it back when it closes, so it is only written with SteamVR closed: when
the switch changes with SteamVR open, it counts from the next PC VR Direct connection (which starts with SteamVR closed).
Before the first write the whole file is copied beside the note, and the note keeps whether the key was there and its
value. Both are in %LOCALAPPDATA%\\PFDM Manager (steamvr-keep-open.json and steamvr-keep-open.before), beside
the Manager's other notes of what it changed on this PC, so Remove everything the Manager added (pc_traces.py) can put the
value back even after the Manager's folder is gone. PFDM_PC_CHANGES moves the folder for tests.

    python steamvr_keep_open.py --list      what the note and the file say (reads only)
    python steamvr_keep_open.py --sync      do what the switch says now (only with SteamVR closed)
    python steamvr_keep_open.py --undo      put the file back (only with SteamVR closed)
    python steamvr_keep_open.py --close-steamvr   close SteamVR the clean way (its own Quit), for PC VR Direct's button
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import state_files

SECTION = 'driver_vrlink'
KEY = 'wirelessShutdownTimeout'
VALUE = 0
NOTE_FILE = 'steamvr-keep-open.json'
BACKUP_FILE = 'steamvr-keep-open.before'
FIX = 'steamvr_keep_open'

# Texts of the window (workarounds.py and FixesPanel.cs show them as they are).
WAITING_ON = 'SteamVR is open now: this counts from your next PC VR Direct connection.'
WAITING_OFF = "SteamVR is open now: its setting goes back as it was at your next PC VR Direct connection."
NEXT_CONNECTION = 'This counts from your next PC VR Direct connection.'
BACK_NEXT = "SteamVR's setting goes back as it was at your next PC VR Direct connection."
STEAMVR_OPEN = 'SteamVR is open; its settings are only changed while it is closed.'
NO_SETTINGS = 'SteamVR has not saved its settings on this PC yet. Start SteamVR once, then connect again.'


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def note_path():
    from stream_picture import changes_folder
    return changes_folder() / NOTE_FILE


def settings_path():
    from stream_picture import settings_path as steamvr_settings
    return steamvr_settings()


def steamvr_running():
    from stream_picture import steamvr_running as running
    return running()


class MissingDrive(RuntimeError):
    pass


def deferred_notes(note):
    return sorted(note.parent.glob('steamvr-offline-*/' + NOTE_FILE))


class KeepOpen:
    """One place for the setting: apply() writes it, undo() puts the file back, sync(on) does what the switch says."""

    def __init__(self, *, settings=None, note=None, running=None):
        if settings is None and state_files.under_tests():
            raise RuntimeError('SteamVR settings are never written under a test runner without a file of their own.')
        self.settings = Path(settings) if settings else settings_path()
        self.note = Path(note) if note else note_path()
        self.backup = self.note.with_name(BACKUP_FILE)
        self.running = running or steamvr_running

    # ----- reading -----

    def pending(self):
        """The note as a table, None when there is none, {'unreadable': True} when it cannot be read as one."""
        if not self.note.exists():
            return None
        try:
            note = json.loads(state_files.read_text(self.note, 'utf-8'))
        except (OSError, ValueError):
            return {'unreadable': True}
        return note if isinstance(note, dict) else {'unreadable': True}

    def _data(self, raw):
        data = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('SteamVR settings are not a table.')
        return data

    def current(self):
        """The key's value in the file now: (there, value). (False, None) when the file or the key is not there."""
        if not self.settings.exists():
            return False, None
        table = self._data(self.settings.read_bytes()).get(SECTION)
        if isinstance(table, dict) and KEY in table:
            return True, table[KEY]
        return False, None

    def applied(self):
        """True when the note is there and the file holds the 0 written here."""
        note = self.pending()
        if not note or note.get('unreadable'):
            return False
        there, value = self.current()
        return there and _is_zero(value)

    # ----- writing -----

    def apply(self):
        """Write the 0 (SteamVR must be closed). The copy of the file and the note are written before it; an earlier note
        is kept, so switching off still goes back to what was there before the Manager first changed it."""
        if self.running():
            return {'state': 'waiting', 'detail': WAITING_ON}
        if not self.settings.exists():
            raise RuntimeError(NO_SETTINGS)
        raw = self.settings.read_bytes()
        data = self._data(raw)
        table = data.get(SECTION)
        note = self.pending()
        if note and note.get('unreadable'):
            raise RuntimeError('The note of this fix could not be read: ' + str(self.note) + '. Nothing was changed.')
        # A previous installation owns its own backup. Finish that restoration before recording this one.
        previous = Path(note.get('settings') or self.settings) if note else None
        if previous and previous != self.settings and not (previous.exists() and previous.samefile(self.settings)):
            if self.undo()['state'] == 'waiting':
                return {'state': 'waiting', 'detail': WAITING_ON}
            note = None
        fresh = not note
        if fresh:
            existed = isinstance(table, dict) and KEY in table
            note = {'settings': str(self.settings), 'section_existed': isinstance(table, dict), 'existed': existed,
                    'previous': table.get(KEY) if existed else None, 'written': VALUE, 'before_sha256': _sha(raw)}
            self.note.parent.mkdir(parents=True, exist_ok=True)
            from stream_picture import write_atomic
            # The copy first, then the note: a note never points at a copy that is not there.
            write_atomic(self.backup, raw)
            write_atomic(self.note, json.dumps(note, indent=2))
        elif isinstance(table, dict) and KEY in table and _is_zero(table[KEY]):
            return {'state': 'on', 'changed': False}
        if not isinstance(data.get(SECTION), dict):
            data[SECTION] = {}
        data[SECTION][KEY] = VALUE
        from stream_picture import write_settings
        write_settings(self.settings, data)
        after = self.settings.read_bytes()
        again = self._data(after).get(SECTION) or {}
        if not _is_zero(again.get(KEY)):
            raise RuntimeError('SteamVR settings did not keep ' + SECTION + '.' + KEY + '.')
        # Byte for byte only back to the copy taken just now: once SteamVR has written the file since, other settings
        # may have changed in it, and then only the key goes back.
        note['after_sha256'] = _sha(after) if fresh else None
        from stream_picture import write_atomic
        write_atomic(self.note, json.dumps(note, indent=2))
        return {'state': 'on', 'changed': True}

    def undo(self):
        """Put the file back (SteamVR must be closed) and delete the note and the copy. Byte for byte when the file is still
        the one written here; otherwise only the key, and only while it still holds the 0 written here."""
        note = self.pending()
        if note is None:
            return {'state': 'off', 'changed': False}
        if self.running():
            return {'state': 'waiting', 'detail': WAITING_OFF}
        if note.get('unreadable'):
            raise RuntimeError('The note of this fix could not be read: ' + str(self.note) + '. Check "On disconnect, exit '
                               'SteamVR after" in SteamVR\'s Steam Link settings, then delete that file.')
        path = Path(note.get('settings') or self.settings)
        result = {'state': 'off', 'changed': False}
        available = path.exists()
        if not available and path.drive and not Path(path.anchor).exists():
            raise MissingDrive('Reconnect the drive with the previous SteamVR settings and try again. '
                               'The backup was kept: ' + str(path))
        if available:
            raw = path.read_bytes()
            backup = self.backup.read_bytes() if self.backup.exists() else None
            if (backup is not None and note.get('after_sha256') == _sha(raw)
                    and note.get('before_sha256') == _sha(backup)):
                from stream_picture import write_atomic
                write_atomic(path, backup)
                result.update(changed=True, how='byte for byte')
            else:
                data = self._data(raw)
                table = data.get(SECTION)
                if isinstance(table, dict) and KEY in table and _is_zero(table[KEY]):
                    if note.get('existed'):
                        table[KEY] = note.get('previous')
                    else:
                        table.pop(KEY)
                        if not table and not note.get('section_existed'):
                            data.pop(SECTION)
                    from stream_picture import write_settings
                    write_settings(path, data)
                    result.update(changed=True, how='the key only')
                elif isinstance(table, dict) and KEY in table:
                    result['changed_since'] = SECTION + '.' + KEY      # set since by the person in SteamVR: left as it is
        for leftover in (self.note, self.backup):
            leftover.unlink(missing_ok=True)
        try:
            self.note.parent.rmdir()
        except OSError:
            pass
        return result

    def sync(self, on):
        """Do what the switch says: on writes the 0, off puts the file back. With SteamVR open nothing is written."""
        if not on:
            return self.undo()
        for path in deferred_notes(self.note):
            old = KeepOpen(settings=self.settings, note=path, running=self.running)
            saved = old.pending()
            if not saved or Path(saved.get('settings') or 'unused') != self.settings:
                continue
            # The drive came back and is SteamVR's active install again. Blocking here
            # would fail every connection, and Remove could not help once SteamVR had rewritten the file. The other
            # install's own backup goes back first (as apply() does), then this one returns to its place, verified.
            current = self.pending()
            if current is not None:
                if current.get('unreadable') or Path(current.get('settings') or self.settings) == self.settings:
                    raise RuntimeError('A previous SteamVR backup exists for this location. Use Manager \u2192 Remove '
                                       'everything the Manager added to this PC to review it: ' + str(path))
                if self.undo()['state'] == 'waiting':
                    return {'state': 'waiting', 'detail': WAITING_ON}
            receipt = path.read_bytes()
            backup = old.backup.read_bytes() if old.backup.exists() else None
            if backup is None or _sha(backup) != saved.get('before_sha256'):
                raise RuntimeError('The previous SteamVR backup could not be verified. It was kept: ' + str(path))
            from stream_picture import write_atomic
            self.note.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(self.backup, backup)
            write_atomic(self.note, receipt)
            if self.backup.read_bytes() != backup or self.note.read_bytes() != receipt:
                raise RuntimeError('Could not bring the previous SteamVR backup back. It was kept: ' + str(path))
            path.unlink()
            old.backup.unlink(missing_ok=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass
            break
        try:
            return self.apply()
        except MissingDrive:
            # Leave the old disk alone. Retain a separate, verified copy for explicit removal.
            from stream_picture import write_atomic
            receipt = self.note.read_bytes()
            backup = self.backup.read_bytes()
            if _sha(backup) != json.loads(receipt).get('before_sha256'):
                raise RuntimeError('The previous SteamVR backup could not be verified. It was kept.')
            folder = self.note.parent / ('steamvr-offline-' + _sha(receipt))
            folder.mkdir(exist_ok=True)
            write_atomic(folder / BACKUP_FILE, backup)
            write_atomic(folder / NOTE_FILE, receipt)
            if (folder / NOTE_FILE).read_bytes() != receipt or (folder / BACKUP_FILE).read_bytes() != backup:
                raise RuntimeError('Could not preserve the previous SteamVR backup.')
            self.note.unlink()
            return self.apply()

    def remove_all(self):
        # Only explicit Remove revisits disconnected installations. A reused drive letter
        # is not evidence that the Manager owns the file now occupying that path.
        result = self.undo()
        for path in deferred_notes(self.note):
            old = KeepOpen(settings=self.settings, note=path, running=self.running)
            note = old.pending() or {}
            target = Path(note.get('settings') or 'unused')
            if not note.get('after_sha256') or not target.is_file() or _sha(target.read_bytes()) != note['after_sha256']:
                raise RuntimeError('Older SteamVR settings are missing or have changed. Backup kept: ' + str(path))
            old.undo()
        return result

    def now(self, on):
        """One sentence for the window when what the file says is not yet what the switch says, else None."""
        try:
            if on and not self.applied():
                if not self.settings.exists():
                    return None
                return WAITING_ON if self.running() else NEXT_CONNECTION
            if not on and self.pending() is not None:
                return WAITING_OFF if self.running() else BACK_NEXT
        except Exception:
            return None
        return None


def _is_zero(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def close_steamvr(processes=None, stop=None, wait=None):
    """Close SteamVR the way PC VR Direct closes its own: vrmonitor's own Quit (vrmonitor://quit), then wait until its
    server and compositor are gone. Never kills a process. Returns {'closed': bool, 'left': [names]}."""
    import time
    from steamlink import VR_PROCESSES, pc_processes, stop_pc_process
    processes = processes or pc_processes
    stop = stop or stop_pc_process
    wait = wait or time.sleep
    running = processes(VR_PROCESSES)
    if not running:
        return {'closed': True, 'left': [], 'was_open': False}
    left, asked = running, False
    for _ in range(30):
        # Its window can appear a moment after its server. Asked once: a second request while it closes could open it again.
        monitor = None if asked else next((item for item in left if item['Name'] == 'vrmonitor.exe'), None)
        if monitor:
            asked = True
            stop(monitor)
        left = processes(VR_PROCESSES)
        if not left:
            break
        wait(1)
    return {'closed': not left, 'left': sorted({item['Name'] for item in left}), 'was_open': True}


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--list', action='store_true')
    group.add_argument('--sync', action='store_true')
    group.add_argument('--undo', action='store_true')
    group.add_argument('--close-steamvr', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.close_steamvr:
            result = close_steamvr()
        else:
            keep = KeepOpen()
            if args.list:
                there, value = keep.current()
                result = {'note': str(keep.note), 'pending': keep.pending(), 'key_there': there, 'value': value}
            elif args.undo:
                result = keep.undo()
            else:
                import workarounds
                on = workarounds.enabled_or_none(FIX)
                result = {'state': 'unknown', 'detail': 'The choices could not be read.'} if on is None else keep.sync(on)
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False))
        return 0
    except Exception as error:
        print(json.dumps({'success': False, 'error': str(error)[:300]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
