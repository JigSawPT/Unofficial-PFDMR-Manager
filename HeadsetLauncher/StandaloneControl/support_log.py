"""One ZIP with the Manager's recent logs for a problem report, with the personal details taken out.

Only the files on the list below go in, as text;
pictures, typed text, the list of installed apps and the Android activity lists never do. In what goes in, the headset's serial
number, network addresses, the Wi-Fi name, the Windows user and computer names, e-mail addresses, Steam ids and the names of the
person's own headset apps are replaced (<serial>, <ip>, app-1...). A file where one of the known values is still found after that
is left out and named. Nothing is sent anywhere: the person decides who gets the file. Importing is inert.
"""
import argparse
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from session import NO_WINDOW, ROOT, utc

STATE = ROOT / 'HeadsetLauncher/state'
RUNS = ROOT / 'HeadsetLauncher/Mouse/runs'
DAYS = 3
MOST_BYTES = 400_000            # of one file: its start and its end
MOST_TOTAL = 40_000_000
STATE_FILES = ('mouse-*.log', 'mouse-*.log.err', 'steamlink-*.log', 'virtualdesktop-*.log', 'reset-*.json', 'android-*.log',
               'session-options.json', 'pcvr-options.json', 'headset-care.json', 'companion.json', 'workarounds*.json',
               'battery-trend.json', 'battery-on-charger.json', 'panels-off-guard.log', 'headset-power-keys.jsonl',
               'power-mode-reapply.json', 'advanced-current.json', 'launcher-section1.json', 'home-input-resident.json',
               'sos-last-result.json', 'crash.log', 'steam-link-version-check.json', 'frequency-*.log', 'render-*.log', 'recenter-*.log')
SESSION_FILES = ('session.json', 'owner.log', 'owner.err', 'owner.stderr.txt', 'owner.stdout.txt', 'owner/result.json',
                 'owner/ready.json', 'owner/live.json', 'steamlink.json', 'virtualdesktop.json', 'following-video.json',
                 'clean-video*.json', 'takeback-recovered.json', 'cursor-*/result.json', 'cursor-*/lifecycle.json',
                 'cursor-*/state.json', 'controllers.log')
RUN_FILES = ('status.json', 'dispatch.json', 'result.json', 'steamlink.json', 'virtualdesktop.json', 'route-events.jsonl')
OWN_PACKAGES = ('com.yvr.', 'com.pfdm.', 'com.valvesoftware.', 'com.android.', 'com.google.android.', 'com.qualcomm.', 'com.unity.', 'com.unity3d.',
                'pt.pfdm.', 'org.pdfm.', 'android.')
PACKAGE = re.compile(r'(?<![\w.@\\])(?:com|org|net|io|tv|co|app|air|me|de|jp|cn|uk|fr|pt|eu|xyz|dev|ai|gg|info|biz|us|ca|be|nl|se|no|fi|dk|ch|at|es|br|ru|kr|tw|hk|sg|au|nz|pl|cz|games|game|studio|vr|online|world|club|edu|gov)(?:\.[A-Za-z0-9_]+){2,}')
PATTERNS = (
    (re.compile(r'(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.[\w.-]{1,63}\w'), '<e-mail>'),
    (re.compile(r'\b7656119\d{10}\b'), '<steam id>'),
    (re.compile(r'(?i)(?<![0-9a-f:])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f:])'), '<mac>'),
    (re.compile(r'(?i)(?<![\w:.])(?:(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}|[0-9a-f]{0,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}:)*[0-9a-f]{1,4})(?![\w:])'), '<ip>'),
    # Not the firmware (D3_4.7.0.191): a version there follows a letter or an underscore.
    (re.compile(r'(?<![\w.])(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\w\.\d)'), '<ip>'),
    (re.compile(r'(?i)(\bb?ssid\b["\']?\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,;}]+)'), r'\1<wi-fi name>'),
    (re.compile(r'(?i)(\b\w{0,40}(?:token|secret|password|passphrase|pairing_code)\b["\']?\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,;}]+)'), r'\1<removed>'),
    # Windows names a work or school folder after the organisation.
    (re.compile(r'(OneDrive - )(?:[^\\/"<>|\r\n]|\\{1,2}u[0-9a-fA-F]{4})+'), r'\1<organisation>'),
    # A name with letters outside English is written as \uXXXX in the JSON files.
    (re.compile(r'(?i)([a-z]:(?:\\{4}|\\{2}|[\\/])Users(?:\\{4}|\\{2}|[\\/]))(?:[^\\/"\'<>|\r\n]|\\{1,2}u[0-9a-f]{4})+'), r'\1<user>'),
)


# Fields that hold the name of a headset app, whatever its form (in.startv.hotstar, com.tinder).
APP_FIELD = re.compile(r'("(?:\w*package|observed|active|current_app|foreground|adopted_app)"\s*:\s*")([A-Za-z]\w*(?:\.\w+)+)(?=")')
SHORT_PACKAGE = re.compile(r'(?<![\w.@\\/-])com\.[a-z]\w{2,}(?![\w.])')
MESSAGE_TEXT = re.compile(r'("text"\s*:\s*)"(?:[^"\\]|\\.)*"')


def written_forms(value):
    """The value as it is, as the JSON files write it (\\uXXXX), and as a JSON text kept inside another writes it."""
    once = json.dumps(value)[1:-1]
    return dict.fromkeys((value, once, json.dumps(once)[1:-1]))


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def wifi_name(run=subprocess.run):
    """This PC's Wi-Fi name, which the headset usually shares, or ''."""
    try:
        reply = run(['netsh', 'wlan', 'show', 'interfaces'], capture_output=True, text=True, encoding='oem' if os.name == 'nt' else 'utf-8', errors='replace',
                    timeout=10, creationflags=NO_WINDOW).stdout or ''
    except (OSError, subprocess.SubprocessError):
        return ''
    found = re.search(r'(?m)^\s*SSID\s*:\s*(\S.*?)\s*$', reply)
    return found[1] if found else ''


def known_values(root=ROOT, environ=os.environ, host=None, ssid=None):
    """[(value, what replaces it)] for this PC and headset, longest first."""
    wifi, usb = read_json(root / '.tools/headset-wifi.json'), read_json(root / 'local/config.json')
    # The copies first_use.py keeps of the headset used before: its number can still be in the last days' logs.
    before = [read_json(path) for path in sorted((root / 'local').glob('config-*.bak'))]
    values = {}
    for value, mask in ((wifi.get('Serial'), '<serial>'), (usb.get('HeadsetSerial'), '<serial>'),
                        *((old.get('HeadsetSerial'), '<serial>') for old in before),
                        (str(wifi.get('Endpoint') or '').rpartition(':')[0], '<ip>'),
                        (environ.get('USERNAME'), '<user>'), (Path(environ.get('USERPROFILE') or '').name, '<user>'),
                        (host or socket.gethostname(), '<computer>'), (wifi_name() if ssid is None else ssid, '<wi-fi name>')):
        value = str(value or '').strip()
        if len(value) >= 3 and value.lower() not in ('user', 'users', 'admin', 'desktop', 'home', 'windows'):
            for written in written_forms(value):
                values.setdefault(written, mask)
    return sorted(values.items(), key=lambda item: -len(item[0]))


class Cleaner:
    def __init__(self, known, catalog=()):
        self.known = [(re.compile(r'(?<![A-Za-z0-9])' + re.escape(value) + r'(?![A-Za-z0-9])', re.I), mask, value) for value, mask in known]
        self.apps = {}
        self.labels = []
        for row in catalog:
            package, label = str(row.get('package') or ''), str(row.get('label') or '').strip()
            if package and not package.startswith(OWN_PACKAGES):
                name = self.app(package)
                # English letters count only as whole words, three or more; other alphabets have no spaces to tell a word by.
                if not label.isascii():
                    self.labels += [(re.compile(re.escape(written)), name) for written in written_forms(label)]
                elif len(label) >= 3:
                    self.labels.append((re.compile(r'(?<!\w)' + re.escape(label) + r'(?!\w)'), name))
        self.labels.sort(key=lambda item: -len(item[0].pattern))

    def app(self, package):
        return self.apps.setdefault(package, 'app-' + str(len(self.apps) + 1))

    def clean(self, text):
        # Whole e-mail addresses, then the known names, then the rest: a pattern that stops in the middle of a name (an
        # apostrophe, a \uXXXX) would leave the rest of it.
        text = PATTERNS[0][0].sub(PATTERNS[0][1], text)
        for pattern, mask, _ in self.known:
            text = pattern.sub(lambda m, mask=mask: mask, text)
        for pattern, mask in PATTERNS[1:]:
            text = pattern.sub(mask, text)
        for package in sorted(self.apps, key=len, reverse=True):
            text = text.replace(package, self.apps[package])
        for pattern, name in self.labels:
            text = pattern.sub(name, text)
        ours = lambda name: (name + '.').startswith(OWN_PACKAGES) or re.fullmatch(r'app-\d+', name)
        text = APP_FIELD.sub(lambda m: m[0] if ours(m[2]) else m[1] + self.app(m[2]), text)
        text = PACKAGE.sub(lambda m: m[0] if ours(m[0]) else self.app(m[0]), text)
        return SHORT_PACKAGE.sub(lambda m: m[0] if ours(m[0]) else self.app(m[0]), text)

    def left(self, text):
        """Kinds of known values still in the text, even joined to other letters. A user name or a Wi-Fi name can be part of a
        common word ("Steam" in SteamVR): those count only as words, which clean() has already replaced."""
        low = text.lower()
        return sorted({mask for _, mask, value in self.known if mask in ('<serial>', '<ip>') and value.lower() in low})


def recent(state=STATE, runs=RUNS, days=DAYS, now=None):
    """[(path, name in the ZIP)], newest first."""
    oldest = (now or time.time()) - days * 86400
    found = []

    def take(folder, patterns, prefix):
        for pattern in patterns:
            for path in Path(folder).glob(pattern):
                try:
                    if path.is_file() and path.stat().st_mtime >= oldest:
                        found.append((path.stat().st_mtime, path, prefix + path.relative_to(folder).as_posix()))
                except OSError:
                    continue
    take(state, STATE_FILES, 'state/')
    for parent, match, patterns, prefix in ((state, 'standalone-*', SESSION_FILES, 'state/'), (runs, '*', RUN_FILES, 'runs/')):
        for folder in Path(parent).glob(match):
            try:
                if folder.is_dir() and folder.stat().st_mtime >= oldest - 86400:
                    take(folder, patterns, prefix + folder.name + '/')
            except OSError:
                continue
    return [(path, name) for _, path, name in sorted(found, key=lambda item: -item[0])]


def text_of(path):
    with open(path, 'rb') as stream:
        size, half = os.fstat(stream.fileno()).st_size, MOST_BYTES // 2
        if size <= MOST_BYTES:
            data = stream.read()
        else:
            data = stream.read(half) + b'\n[... ' + str(size - MOST_BYTES).encode() + b' bytes left out ...]\n'
            stream.seek(-half, os.SEEK_END)
            data += stream.read()
    return data.decode('utf-8-sig', errors='replace')


def about(state=STATE, root=ROOT):
    lines = ['Unofficial PFDMR Manager: logs for a problem report', 'Made: ' + utc(), '',
             'Windows: ' + platform.platform(), 'Python: ' + platform.python_version()]
    exe = root / 'HeadsetLauncher/PFDMHeadset.exe'
    if exe.is_file():
        import hashlib
        # The Manager has no version number: this says exactly which build it is.
        lines.append('Manager program: ' + time.strftime('%Y-%m-%d', time.localtime(exe.stat().st_mtime)) + ', SHA-256 '
                     + hashlib.sha256(exe.read_bytes()).hexdigest()[:16])
    try:
        reply = subprocess.run(['nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'], capture_output=True,
                               text=True, errors='replace', timeout=8, creationflags=NO_WINDOW).stdout.strip()
        if reply:
            lines.append('Graphics: ' + reply.splitlines()[0])
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        import workarounds
        lines.append('Fixes switched off: ' + (', '.join(workarounds.switched_off()) or 'none'))
    except Exception:
        pass
    lines += ['', 'Taken out: the headset\'s serial number, network addresses, Wi-Fi name, Windows user and computer names,',
              'e-mail addresses, Steam ids and the names of your own headset apps (app-1, app-2...). Names of PC games can be in it.',
              'Pictures and what you typed are never included. Look through it before you send it.']
    return '\n'.join(lines) + '\n'


def save(target, *, state=STATE, runs=RUNS, days=DAYS, cleaner=None, header=None):
    target = Path(target).expanduser().resolve()
    if target.suffix.lower() != '.zip':
        raise RuntimeError('Give a file name that ends in .zip.')
    if not target.parent.is_dir():
        raise RuntimeError('That folder does not exist: ' + str(target.parent))
    if cleaner is None:
        cleaner = Cleaner(known_values(), read_json(Path(state) / 'app-catalog.json').get('apps') or [])
    files, skipped, total = 0, [], 0
    part = target.with_name(target.name + '.part')
    try:
        with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as out:
            for path, name in recent(state, runs, days):
                try:
                    text = text_of(path)
                    if not cleaner.apps:
                        # The list of apps was never read on this PC: the headset's own messages, which name them, stay out.
                        text = MESSAGE_TEXT.sub(r'\1"<removed>"', text)
                    text = cleaner.clean(text)
                except OSError:
                    skipped.append(name + ': could not be read')
                    continue
                if cleaner.left(text):
                    skipped.append(name + ': left out, ' + ', '.join(cleaner.left(text)) + ' was still in it')
                    continue
                if total + len(text) > MOST_TOTAL:
                    skipped.append('older files: left out, the ZIP was getting too big')
                    break
                out.writestr(cleaner.clean(name), text)
                files, total = files + 1, total + len(text)
            words = cleaner.clean(header if header is not None else about(state))
            out.writestr('about.txt', words + f'\n{files} files from the last {days} days.\n' + cleaner.clean(''.join('- ' + line + '\n' for line in skipped)))
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)
    return {'file': str(target), 'files': files, 'left_out': skipped, 'bytes': target.stat().st_size}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True)
    parser.add_argument('--days', type=int, default=DAYS, choices=range(1, 31), metavar='1..30')
    args = parser.parse_args(argv)
    try:
        print(json.dumps({'success': True, 'result': save(args.out, days=args.days)}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': ' '.join(str(exc).split())[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
