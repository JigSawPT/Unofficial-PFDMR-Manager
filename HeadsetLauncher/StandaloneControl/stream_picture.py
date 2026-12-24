"""Sharper picture through Steam Link: SteamVR's stream settings for a sharper profile; importing is inert.

It is the PC side only: 1920 pixels per eye, 400 Mbps and SteamVR's own sharpening at 0.45
on the PC; the headset keeps its factory filter (nothing is sent to the headset). The keys and values are those of
that profile, including vrlink_yvr_d3.maxStreamFormatWidth, which is kept although that section name is not in the
driver (so the profile stays the one that was tried).

One PC VR Direct connection through Steam Link, with the box ticked:

    apply()    before SteamVR starts (the connection refuses to start with SteamVR open): first puts back what an earlier
               run left, then keeps every key's previous value (whether it was there, and its value) in the note, and
               only then writes the profile into steamvr.vrsettings
    restore()  after SteamVR closed (SteamVR writes its settings back when it exits): puts each key back only while it
               still holds the value written here; a key the person changed since is left as it is

The note is %LOCALAPPDATA%\\PFDM Manager\\steamvr-picture.json, outside the Manager's folder: if the connection ends
without restore() (a crash, a power cut), the setting outlives the Manager, and the next Connect, Take back, Remove
everything the Manager added (pc_traces.py) or .tools/Remove-PFDM-Manager-Traces.ps1 puts it back from there.
PFDM_PC_CHANGES moves the folder for tests (the note sits beside pc-changes.json).

    python stream_picture.py --list       what the note says (reads only)
    python stream_picture.py --restore    put back what the note says, only with SteamVR closed
"""
import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import state_files

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
STEAMVR_PROCESSES = ('vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe')
NOTE_FILE = 'steamvr-picture.json'
# (section, key, value) in the order the study wrote them.
PROFILE = (
    ('vrlink_yvr_d3', 'maxStreamFormatWidth', 1920),
    ('driver_vrlink', 'automaticStreamFormatWidth', False),
    ('driver_vrlink', 'streamFormatWidth', 1920),
    ('driver_vrlink', 'automaticBandwidth', False),
    ('driver_vrlink', 'targetBandwidth', 400),
    ('driver_vrlink', 'useSharpening', True),
    ('driver_vrlink', 'sharpeningStrength', 0.45),
    ('driver_vrlink', 'qualitySharpeningThresholdMbit', 50.0),
)

# Texts of the PC VR Direct window (Pcvr/SessionLauncher.cs and HoverHelpText.cs keep the same words;
# a test checks them).
BOX = 'Sharper picture through Steam Link'
HOVER = ('Off by default. Sends a sharper picture to the headset through Steam Link. It asks more of the headset, the '
         "Wi-Fi and this PC's graphics card: if the picture stutters, turn it off. SteamVR's own settings go back as they "
         'were when you disconnect.')
NOT_USED = 'The sharper picture could not be turned on: '
STEAMVR_OPEN = 'SteamVR is open; its picture settings go back after it closes.'
UNREADABLE = ("The record of the sharper picture could not be read: {note}. SteamVR's picture settings may still be changed. "
              'Check them in SteamVR, then delete that file.')


def changes_folder():
    """%LOCALAPPDATA%\\PFDM Manager: what must outlive the Manager's own folder is noted here (pc-changes.json, this note and the
    note of the controller add-on). PFDM_PC_CHANGES moves it for tests: the folder of the file it names."""
    chosen = os.environ.get('PFDM_PC_CHANGES')
    if chosen:
        return Path(chosen).parent
    return Path(os.environ.get('LOCALAPPDATA', '')) / 'PFDM Manager'


def note_path():
    return changes_folder() / NOTE_FILE


def settings_path():
    import steam_location
    return steam_location.vrsettings()


def steamvr_running():
    """Names of SteamVR processes running on this PC (empty when it is closed)."""
    names = ','.join("'" + name + "'" for name in STEAMVR_PROCESSES)
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    result = subprocess.run([ps, '-NoProfile', '-NonInteractive', '-Command',
                             '@(Get-CimInstance Win32_Process | Where-Object { $_.Name -in @(' + names + ') } | '
                             'ForEach-Object { $_.Name }) -join ","'],
                            capture_output=True, text=True, errors='replace', timeout=30, creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError('Could not read whether SteamVR is running.')
    return [name for name in result.stdout.strip().split(',') if name]


def same(now, written):
    """The value still the one written here. SteamVR may write a number back as int or float, and a float with fewer
    digits (0.45 as 0.449999988); a switch stays a switch (False is not 0)."""
    if isinstance(written, bool) or isinstance(now, bool):
        return isinstance(now, bool) and isinstance(written, bool) and now == written
    if isinstance(now, (int, float)) and isinstance(written, (int, float)):
        return abs(float(now) - float(written)) < 1e-4
    return now == written


def read_settings(path):
    data = json.loads(state_files.read_text(path, 'utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('SteamVR settings are not a table.')
    return data


def write_atomic(path, text):
    """Whole or not at all: the text goes to a temporary file beside the target and replaces it in one step. A writer that
    ends halfway (the whole tree ended, a power cut) leaves the old file, not an empty one: SteamVR would start from its
    defaults and the person would lose every setting."""
    path = Path(path)
    temporary = path.with_name(f'{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        if isinstance(text, bytes):
            temporary.write_bytes(text)
        else:
            temporary.write_text(text, encoding='utf-8')
        # An indexer, an antivirus or SteamVR itself may hold the target for a moment: wait a few seconds.
        state_files.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_settings(path, data):
    # SteamVR writes this file with three spaces and " : " (emulated_controllers.set_hand_tracking keeps the same look).
    write_atomic(path, json.dumps(data, indent=3, separators=(',', ' : ')) + '\n')


def utc():
    return datetime.now(timezone.utc).isoformat()


def _manager_created_sections(note_file, settings_file):
    """Sections in steamvr.vrsettings created moments ago by EmulatedControllers.prepare(),
    so SharperPicture does not record them in sections_before and leave an empty driver_vrlink: {} behind."""
    sibling = Path(note_file).with_name('pcvr-controllers-pending.json')
    try:
        info = json.loads(state_files.read_text(sibling, 'utf-8-sig'))
    except (OSError, ValueError):
        return set()
    if not isinstance(info, dict) or not info.get('setting_changed') or info.get('section_existed_before') is not False:
        return set()
    other = info.get('settings')
    if other:
        try:
            if os.path.normcase(str(Path(other).resolve())) != os.path.normcase(str(Path(settings_file).resolve())):
                return set()
        except OSError:
            return set()
    return {'driver_vrlink'}


class SharperPicture:
    def __init__(self, *, settings=None, note=None, running=steamvr_running):
        self.settings = Path(settings) if settings else settings_path()
        self.note = Path(note) if note else note_path()
        self.running = running
        self.applied = False
        self._note_data = None
        self.report = {}

    def pending(self):
        """The note as a table, None when there is none; {'unreadable': True} when it is there but is not a table (cut short
        by a power cut, empty, or something else): it is never guessed."""
        if not self.note.exists():
            return None
        try:
            note = json.loads(self.note.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'unreadable': True}
        return note if isinstance(note, dict) else {'unreadable': True}

    def _put_back(self, note):
        """Each key back to its previous value while it still holds the one written here. Returns (back, left)."""
        path = Path(note.get('settings') or self.settings)
        data = read_settings(path) if path.exists() else None
        back, left = [], []
        if data is None:
            return back, [item['section'] + '.' + item['key'] for item in note.get('keys', [])]
        for item in note.get('keys', []):
            section, key, name = item['section'], item['key'], item['section'] + '.' + item['key']
            table = data.get(section)
            if not isinstance(table, dict) or key not in table:
                if not item.get('existed'):
                    continue            # gone, and it was not there before: nothing to put back and nothing to say
                left.append(name)
                continue
            if not same(table[key], item['written']):
                left.append(name)
                continue
            if item.get('existed'):
                table[key] = item.get('previous')
            else:
                table.pop(key)
                if not table and section not in note.get('sections_before', []):
                    data.pop(section)
            back.append(name)
        if back:
            write_settings(path, data)
        return back, left

    def recover(self):
        """Put back what the note says and delete it; nothing while SteamVR runs. Returns a short report, or None when
        there was no note."""
        note = self.pending()
        if note is None:
            return None
        if self.running():
            raise RuntimeError(STEAMVR_OPEN)
        if note.get('unreadable'):
            raise RuntimeError(UNREADABLE.format(note=self.note))
        try:
            back, left = self._put_back(note)
        except (KeyError, TypeError, AttributeError):
            raise RuntimeError(UNREADABLE.format(note=self.note))
        self.note.unlink()
        try:
            self.note.parent.rmdir()
        except OSError:
            pass
        return {'put_back': back, 'changed_since': left}

    def apply(self):
        """Write the profile; SteamVR must be closed. The note is written before the settings."""
        self.report['recovered'] = self.recover()
        if self.running():
            raise RuntimeError(STEAMVR_OPEN)
        if not self.settings.exists():
            raise RuntimeError('SteamVR has not saved its settings on this PC yet. Start SteamVR once, then connect again.')
        data = read_settings(self.settings)
        keys = []
        for section, key, value in PROFILE:
            table = data.get(section)
            existed = isinstance(table, dict) and key in table
            keys.append({'section': section, 'key': key, 'existed': existed,
                         'previous': table.get(key) if existed else None, 'written': value})
        created_by_manager = _manager_created_sections(self.note, self.settings)
        note = {'utc': utc(), 'settings': str(self.settings), 'keys': keys,
                'sections_before': sorted(name for name in {section for section, _, _ in PROFILE}
                                          if isinstance(data.get(name), dict) and name not in created_by_manager)}
        self.note.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.note, json.dumps(note, indent=2))
        self._note_data = note
        self.applied = True
        for section, key, value in PROFILE:
            if not isinstance(data.get(section), dict):
                data[section] = {}
            data[section][key] = value
        write_settings(self.settings, data)
        again = read_settings(self.settings)
        wrong = [section + '.' + key for section, key, value in PROFILE
                 if not same((again.get(section) or {}).get(key), value)]
        if wrong:
            raise RuntimeError('SteamVR settings did not keep ' + ', '.join(wrong) + '.')
        self.report['applied'] = {section + '.' + key: value for section, key, value in PROFILE}
        return self

    def ensure_applied(self):
        """Before a Connect retry (SteamVR closed): confirm the note and the profile are still in place, and re-apply
        them from the saved pre-session baseline if something cleared or reverted them between attempts."""
        if not self.applied or self.running() or not self.settings.exists():
            return False
        data = read_settings(self.settings)
        intact = self.note.exists() and all(
            same((data.get(section) or {}).get(key), value) for section, key, value in PROFILE)
        if intact:
            return False
        if not self.note.exists() and self._note_data is not None:
            self.note.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(self.note, json.dumps(self._note_data, indent=2))
        for section, key, value in PROFILE:
            if not isinstance(data.get(section), dict):
                data[section] = {}
            data[section][key] = value
        write_settings(self.settings, data)
        again = read_settings(self.settings)
        wrong = [section + '.' + key for section, key, value in PROFILE
                 if not same((again.get(section) or {}).get(key), value)]
        if wrong:
            raise RuntimeError('SteamVR settings did not keep ' + ', '.join(wrong) + '.')
        self.report['reapplied_on_retry'] = True
        return True

    def warning(self):
        """After restore(): a sentence for the window when some settings were not put back because they no longer held the
        value written here (SteamVR or the person changed them while it ran); None when everything went back."""
        left = (self.report.get('restored') or {}).get('changed_since') or []
        if not left:
            return None
        return ('These picture settings were changed while SteamVR ran, so they were left as they are: ' + ', '.join(left) + '.')

    def restore(self):
        """After SteamVR closed. Returns a list of problems (empty when clean); the note stays when it could not."""
        if not self.applied:
            return []
        try:
            self.report['restored'] = self.recover()
            self.applied = False
            return []
        except Exception as error:
            return ['Sharper picture: ' + str(error)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--restore', action='store_true')
    args = parser.parse_args(argv)
    picture = SharperPicture()
    if args.restore:
        try:
            print(json.dumps({'restored': picture.recover()}))
            return 0
        except Exception as error:
            print(json.dumps({'error': str(error)}))
            return 1
    print(json.dumps({'note': str(picture.note), 'pending': picture.pending()}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
