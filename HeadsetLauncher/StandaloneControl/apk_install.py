"""Inspect an unchanged APK and install it in place through the shared session."""
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
import steam_location
from installation_config import load_tool_manifest
from session import ROOT, utc


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def run(args, timeout=120):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=timeout, creationflags=0x08000000)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


APK_TOOLS_MISSING = (
    'Android APK tools (aapt2 and apksigner, 56 MB from Google) are not on this PC yet. '
    'The Manager offers to download them once the first time you install or check an APK (internet needed once).'
)


class ApkToolsMissing(RuntimeError):
    """Android SDK build-tools (download_on_first_use) are not on this PC yet."""


def require_apk_tools(build_tools=None):
    """Return the build-tools directory containing aapt2.exe and lib/apksigner.jar, or raise ApkToolsMissing."""
    if build_tools is None:
        try:
            sdk = load_tool_manifest(ROOT, '.tools/wifi-auto/sdk-manifest.json')
            build_tools = Path(sdk['build_tools'])
        except (OSError, ValueError, KeyError) as exc:
            raise ApkToolsMissing(APK_TOOLS_MISSING) from exc
    else:
        build_tools = Path(build_tools)
    if not (build_tools / 'aapt2.exe').is_file() or not (build_tools / 'lib/apksigner.jar').is_file():
        raise ApkToolsMissing(APK_TOOLS_MISSING)
    return build_tools


def tooling():
    build_tools = require_apk_tools()
    jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
    return build_tools, jdk['java']


def parse_badging(text):
    match = re.search(r"(?m)^package: name='([^']+)' versionCode='(\d+)' versionName='([^']*)'", text)
    if not match or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', match[1]):
        raise ValueError('The APK did not provide one valid package and version.')
    result = {'package': match[1], 'version_code': int(match[2]), 'version_name': match[3]}
    label = re.search(r"(?m)^application-label:'([^'\n]+)'", text)
    if label:result['label'] = label[1]
    split = re.search(r"(?m)^package: .*\bsplit='([^']+)'", text)
    if split:result['split'] = split[1]
    return result


@contextlib.contextmanager
def plain_name(path):
    """Java reads a file name only in the alphabet of this Windows: a name in another one is read through a plain one."""
    try:
        str(path).encode('mbcs', errors='strict')
    except UnicodeEncodeError:
        pass
    else:
        yield path
        return
    folder = ROOT / 'HeadsetLauncher/state'
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder / ('apk-check-' + uuid.uuid4().hex + '.apk')
    try:
        try:
            os.link(path, plain)        # the same file under a second name: nothing is copied
        except OSError:
            shutil.copyfile(path, plain)
        yield plain
    finally:
        plain.unlink(missing_ok=True)


def certificates(path, tools):
    build_tools, java = tools
    build_tools = Path(build_tools)
    if not (build_tools / 'lib/apksigner.jar').is_file():
        raise ApkToolsMissing(APK_TOOLS_MISSING)
    with plain_name(path) as readable:
        output = run([java, '-jar', build_tools / 'lib/apksigner.jar', 'verify',
                      '--print-certs', readable])
    values = re.findall(r'(?m)^Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]{64})\s*$', output)
    if not values:
        raise RuntimeError('The APK signature could not be verified.')
    return sorted(set(value.lower() for value in values))


def describe_version(path, build_tools=None):
    """Read the same APK metadata used by an update, without running Java."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != '.apk':
        raise ValueError('Choose an APK file.')
    if build_tools is None:
        build_tools = require_apk_tools()
    try:
        output = run([Path(build_tools) / 'aapt2.exe', 'dump', 'badging', path])
    except FileNotFoundError as exc:
        raise ApkToolsMissing(APK_TOOLS_MISSING) from exc
    except RuntimeError as exc:
        # aapt2 starts its diagnostic with the path, which can fill the status area.
        raise RuntimeError('The APK could not be read. Check the file and try again. ' + str(exc)) from exc
    result = parse_badging(output)
    result.update(path=str(path), sha256=digest(path))
    return result


def describe(path, tools=None):
    result = describe_version(path, tools[0] if tools else None)
    tools = tools or tooling()
    result['certificates'] = certificates(result['path'], tools)
    return result


def installed_version(text):
    code = re.search(r'(?m)^\s+versionCode=(\d+)\b', text)
    name = re.search(r'(?m)^\s+versionName=(.*)$', text)
    if not code:
        raise ValueError('The installed package version could not be read.')
    return {'version_code': int(code[1]), 'version_name': name[1].strip() if name else ''}


STEAM_LINK = 'com.valvesoftware.steamlinkvr'
STEAM_LINK_APK = 'drivers/vrlink/resources/android-steamlinkvr-release.apk'


def steam_link_source(paths_file=None):
    """Find this PC's SteamVR (steam_location.runtimes); distinguish a missing runtime from its missing APK."""
    missing = {'state': 'steamvr_not_found', 'package': STEAM_LINK}
    folders = []
    for runtime in steam_location.runtimes(paths_file):
        if not isinstance(runtime, str) or not runtime.strip():
            continue
        stripped = runtime.strip()
        if stripped.startswith(('\\\\', '//')):
            continue
        root = Path(stripped)
        if not root.is_absolute() or (os.name == 'nt' and not root.drive.endswith(':')) or not root.is_dir():
            continue
        candidate = root.resolve() / STEAM_LINK_APK
        folders.append(str(candidate.parent))
        if candidate.is_file():
            return {'state': 'apk_found', 'package': STEAM_LINK,
                    'apk': str(candidate), 'apk_directory': str(candidate.parent),
                    'steamvr_branch': steamvr_branch(root)}
    return {'state': 'apk_not_found', 'package': STEAM_LINK,
            'expected_apk_directories': folders} if folders else missing


def steamvr_branch(runtime):
    """The Steam branch SteamVR was installed from ('beta', ...), or None for the normal release.
    The beta's Steam Link (2.0.25 build 5002610) did not connect to this headset; the release build did."""
    try:
        text = (Path(runtime).parents[1] / 'appmanifest_250820.acf').read_text(encoding='utf-8', errors='replace')
    except (OSError, IndexError):
        return None
    found = re.search(r'"UserConfig"\s*\{[^}]*?"BetaKey"\s*"([^"]*)"', text)
    return found[1].strip() or None if found else None


def bundled_steam_link(paths_file=None):
    """Compatibility helper: the registered SteamVR APK, or None when absent."""
    path = steam_link_source(paths_file).get('apk')
    return Path(path) if path else None


def compare_versions(incoming, installed):
    """What the launcher can say about one APK against the installed app. installed is None when it is not installed."""
    if installed is None:
        state = 'not_installed'
    elif incoming['version_code'] > installed['version_code']:
        state = 'update_available'
    elif incoming['version_code'] == installed['version_code']:
        state = 'up_to_date'
    else:
        state = 'installed_is_newer'
    return {'state': state, 'package': incoming['package'], 'apk': incoming['path'], 'apk_sha256': incoming['sha256'],
            'apk_version': incoming['version_name'], 'apk_version_code': incoming['version_code'],
            'installed_version': installed['version_name'] if installed else None,
            'installed_version_code': installed['version_code'] if installed else None}


def steam_link_version_status(s, build_tools=None, paths_file=None, *, source=None, incoming=None):
    """Compare versions only, using an already connected, identified session."""
    source = source if source is not None else steam_link_source(paths_file)
    if source['state'] != 'apk_found':
        return dict(source, state='apk_not_found', source_state=source['state'])
    incoming = incoming if incoming is not None else describe_version(source['apk'], build_tools)
    if incoming['package'] != STEAM_LINK:
        raise RuntimeError('The file shipped with SteamVR is not the Steam Link app.')
    listing = s.shell('dumpsys', 'package', STEAM_LINK, check=False)
    installed = installed_version(listing) if re.search(r'(?m)^\s+versionCode=\d+', listing or '') else None
    result = compare_versions(incoming, installed)
    result.update(apk_directory=source['apk_directory'], source_state='apk_found',
                  steamvr_branch=source.get('steamvr_branch'))
    return result


def previous_copy(package, installed_code, root=None):
    """The newest copy of `package` saved before an update on this PC that is older than the installed version, or None.

    Every update through the launcher leaves the replaced APK in .backups/apk-updates/<time>/before.apk with a receipt.
    The copy must still have the SHA-256 the receipt recorded when it was read from the headset."""
    if installed_code is None:
        return None
    for receipt in sorted(((root or ROOT) / '.backups/apk-updates').glob('*/receipt.json'), reverse=True):
        try:
            data = json.loads(receipt.read_text(encoding='utf-8'))
            before, apk = data.get('before'), receipt.parent / 'before.apk'
            if ((data.get('incoming') or {}).get('package') != package or not before or not data.get('backup_sha256')
                    or not apk.is_file() or int(before['version_code']) >= installed_code):
                continue
            if digest(apk) != data['backup_sha256']:
                continue
            return {'apk': str(apk), 'version_code': int(before['version_code']), 'version_name': before.get('version_name'),
                    'folder': str(receipt.parent), 'sha256': data['backup_sha256']}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def answer_steam_link_permissions(s):
    """After Steam Link is installed or put back: grant what it would ask for at its first start, a request that the
    headset cannot show in VR and that restarted it (steamlink_guard.py). Never fails the install."""
    try:
        from workarounds import enabled
        if not enabled('steamlink_answer_permissions'):
            return 'switched off'
        from steamlink_guard import answer_permissions
        return [name.rsplit('.', 1)[1] for name in answer_permissions(s.shell)]
    except Exception as error:
        return 'not answered: ' + str(error)[:200]


def installed_state(listing):
    """What one `dumpsys package` listing says: ('installed', version), ('removed', None) or ('unknown', None).
    An empty reading is not "not installed", and a package removed for user 0 with
    its data kept (`pm uninstall -k --user 0`) still lists its version, with `installed=false` on the user line."""
    text = listing or ''
    if re.search(r'(?i)unable to find package', text):
        return 'removed', None
    if not re.search(r'(?m)^\s+versionCode=\d+', text):
        return 'unknown', None
    user = re.search(r'(?m)^\s*User 0:[^\n]*\binstalled=(true|false)\b', text)
    if user and user[1] == 'false':
        return 'removed', None
    return 'installed', installed_version(text)


def read_installed(s, package, tries=2, pause=1.0, sleep=time.sleep):
    """The package's state from the headset, read again once when the reading says nothing."""
    state = ('unknown', None)
    for attempt in range(tries):
        state = installed_state(s.shell('dumpsys', 'package', package, check=False))
        if state[0] != 'unknown':
            break
        if attempt + 1 < tries:
            sleep(pause)
    return state


UNREAD = object()


def put_back_failure(left, before, folder):
    """The words after a refused put-back, from what the headset lists now: left is the installed version, None when
    Steam Link is not installed, or UNREAD when the headset gave no answer."""
    if left is UNREAD:
        return ('The headset did not accept the earlier Steam Link, and it did not say what is installed now. Check '
                'Steam Link on the headset; the copy is saved in ' + str(folder) + '.')
    if left is None:
        return ('The headset did not accept the earlier Steam Link, and Steam Link is not installed now. Install it '
                'again from the copy saved in ' + str(folder) + '.')
    if left['version_code'] == before['version_code']:
        return 'The headset did not accept the earlier Steam Link; the newer one (' + str(left['version_name']) + ') is still installed.'
    return ('The headset did not accept the earlier Steam Link; version ' + str(left['version_name']) + ' is installed now.')


def put_back(s, request):
    """Return Steam Link to the copy saved before its last update, keeping the app's data.

    Android refuses an older version over a newer one. What works on this firmware: remove
    the app for this user only, keeping its data, then install the copy with the downgrade flag. Without `--user 0`
    the package is gone and the copy is still refused; then only the newer file installs, so that is the fallback:
    the headset is never left without Steam Link."""
    package = request.get('package') or STEAM_LINK
    if package != STEAM_LINK:
        raise ValueError('Only Steam Link is put back here.')
    identity = s.identity()
    installed = installed_version(s.shell('dumpsys', 'package', package))
    copy = previous_copy(package, installed['version_code'])
    if copy is None:
        raise RuntimeError('No earlier Steam Link saved on this PC was found. Nothing was changed.')
    described = describe(copy['apk'], tooling())
    if described['package'] != package or described['version_code'] != copy['version_code']:
        raise RuntimeError('The saved copy is not the expected Steam Link. Nothing was changed.')
    report = {'started': utc(), 'identity': identity, 'package': package, 'before': installed, 'copy': copy, 'success': False}
    receipt = Path(copy['folder']) / ('put-back-' + utc().replace(':', '-') + '.json')
    def save():
        receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')
    try:
        s.shell('am', 'force-stop', package, check=False)
        report['uninstall_reply'] = s.shell('pm', 'uninstall', '-k', '--user', '0', package, check=False, timeout=60)
        save()
        report['android_reply'] = s.adb_run('install', '-r', '-d', copy['apk'], check=False, timeout=180)
        state, after = read_installed(s, package)
        report['after'] = after
        if state != 'installed' or after['version_code'] != copy['version_code']:
            newer = Path(copy['folder']) / 'incoming.apk'
            if newer.is_file():
                expected_sha = None
                try:
                    saved_receipt = json.loads((Path(copy['folder']) / 'receipt.json').read_text(encoding='utf-8'))
                    candidate = ((saved_receipt.get('incoming') or {}).get('sha256') or '').lower()
                    if re.fullmatch(r'[0-9a-f]{64}', candidate):
                        expected_sha = candidate
                except (OSError, ValueError, TypeError, AttributeError):
                    expected_sha = None
                if expected_sha and digest(newer) == expected_sha:
                    report['fallback_reply'] = s.adb_run('install', '-r', str(newer), check=False, timeout=180)
                else:
                    report['fallback_refused'] = 'incoming.apk SHA-256 did not match its saved receipt.'
            # Say what is installed now, read from the headset, not what should be.
            state, left = read_installed(s, package)
            if state == 'unknown':
                left = UNREAD
            report['left_installed'] = None if left is UNREAD else left
            report['left_state'] = state
            raise RuntimeError(put_back_failure(left, installed, copy['folder']))
        report['success'] = True
        report['steam_link_permissions'] = answer_steam_link_permissions(s)
        return report
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        report['ended'] = utc()
        save()


def steam_link_status(s, tools=None, paths_file=None):
    """Read-only: nothing is installed. The caller holds the reservation or an existing owner."""
    source = steam_link_source(paths_file)
    if source['state'] != 'apk_found':
        return dict(source, state='apk_not_found', source_state=source['state'])
    tools = tools or tooling()
    incoming = describe(source['apk'], tools)
    result = steam_link_version_status(s, source=source, incoming=incoming)
    result.update(
                  apk_certificates=incoming['certificates'], installed_certificates=None,
                  signature_match=None)
    if result['installed_version_code'] is not None:
        paths = [line[8:] for line in s.shell('pm', 'path', STEAM_LINK).splitlines()
                 if line.startswith('package:')]
        if len(paths) != 1:
            raise RuntimeError('The installed Steam Link APK could not be identified as one file.')
        # This is a local inspection copy only; the headset APK stays unchanged.
        # Reuse the ordinary read path, including its shell-read fallback.
        with tempfile.TemporaryDirectory(prefix='pfdm-steam-link-check-') as folder:
            copy = Path(folder) / 'installed.apk'
            copy_installed_apk(s, paths[0], copy, result)
            result['installed_certificates'] = certificates(copy, tools)
        result['signature_match'] = result['installed_certificates'] == result['apk_certificates']
    # An earlier build saved by an update on this PC: the launcher offers to put it back when the new one does not connect.
    result['previous'] = previous_copy(STEAM_LINK, result['installed_version_code'])
    return result


def verify_installed_apk_copy(s, remote, target):
    """Accept a local copy only after comparing it with the headset's SHA-256."""
    try:
        reply = s.shell('sha256sum', remote).split()
        expected = reply[0].lower() if reply else ''
        if not re.fullmatch(r'[0-9a-f]{64}', expected):
            raise RuntimeError('The headset did not return a valid SHA-256.')
        actual = digest(target)
        if actual != expected:
            raise RuntimeError('The installed APK copy does not match the headset SHA-256.')
        return actual
    except subprocess.TimeoutExpired:
        Path(target).unlink(missing_ok=True)
        raise
    except Exception as error:
        Path(target).unlink(missing_ok=True)
        raise RuntimeError('The installed APK copy could not be verified against the headset: ' + str(error)) from error


def read_through_shell(s, remote, target):
    """Copy one headset file by reading it through the shell; the copy counts only if its SHA-256 matches the headset's."""
    parts = remote.split('/') if isinstance(remote, str) else []
    if (not isinstance(remote, str) or not remote.startswith('/data/app/')
            or any(part in ('', '.', '..') for part in parts[1:])
            or not re.fullmatch(r"/[A-Za-z0-9_./~=+-]+", remote)):
        raise RuntimeError('Unexpected characters in the installed APK path; it was not copied.')
    try:
        with Path(target).open('wb') as stream:
            done = subprocess.run([str(s.adb), '-s', s.endpoint, 'exec-out', 'cat -- ' + remote], stdout=stream,
                                  stderr=subprocess.PIPE, timeout=180, creationflags=0x08000000)
        if done.returncode:
            raise RuntimeError('The installed APK could not be copied through the shell either.')
        return verify_installed_apk_copy(s, remote, target)
    except Exception:
        Path(target).unlink(missing_ok=True)
        raise


def copy_installed_apk(s, remote, target, report):
    """Try adb pull, then shell if refused; verify either copy against the headset."""
    try:
        s.adb_run('pull', remote, target, timeout=180)
    except subprocess.TimeoutExpired:
        Path(target).unlink(missing_ok=True)
        raise
    except RuntimeError as refused:
        # This firmware refuses adb pull from /data/app but lets the shell read the same file.
        report['pull_refused'] = str(refused)[:300]
        Path(target).unlink(missing_ok=True)
        try:
            verified = read_through_shell(s, remote, target)
        except subprocess.TimeoutExpired:
            raise
        except Exception as second:
            raise RuntimeError(str(refused)) from second
        report['backup_method'] = 'exec-out cat, SHA-256 compared with the headset'
    else:
        verified = verify_installed_apk_copy(s, remote, target)
        report['backup_method'] = 'adb pull, SHA-256 compared with the headset'
    report['backup_sha256'] = verified


class BackupVerificationError(RuntimeError):
    """The mandatory original-APK copy failed before installation was requested."""


def install(s, request, *, progress=None, base_apk_only=False):
    """Called only inside the catalog executor's reservation or existing owner."""
    identity = s.identity()
    tools = tooling()
    incoming = describe(request['apk'], tools)
    if base_apk_only and incoming.get('split'):
        raise ValueError('This is a split APK. Choose one complete APK file.')
    if request.get('sha256') and request['sha256'] != incoming['sha256']:
        raise RuntimeError('The chosen APK changed after inspection. Choose the file again.')
    folder = ROOT / '.backups/apk-updates' / (utc().replace(':', '-') + '-' + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    report = {'started': utc(), 'identity': identity, 'incoming': incoming,
              'backup': str(folder), 'install_command': 'install -r', 'success': False}
    def save():
        (folder / 'receipt.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    try:
        snapshot = folder / 'incoming.apk'
        shutil.copyfile(incoming['path'], snapshot)
        if digest(snapshot) != incoming['sha256']:
            raise RuntimeError('The APK changed while creating the installation copy.')
        paths = installed_paths(s, incoming['package'])
        report['installed_before'] = bool(paths)
        if paths:
            if len(paths) != 1:
                raise RuntimeError('This installation uses split APKs. A single APK update is not supported here.')
            report['before'] = installed_version(s.shell('dumpsys', 'package', incoming['package']))
            old = folder / 'before.apk'
            if progress:progress('backup')
            try:
                copy_installed_apk(s, paths[0], old, report)
            except subprocess.TimeoutExpired as error:
                raise BackupVerificationError('Copying the installed APK timed out. Nothing was installed; check the connection before retrying.') from error
            except OSError as error:
                if base_apk_only and request.get('require_backup'):
                    report['previous_apk_backup_error'] = str(error)
                    raise BackupVerificationError(str(error)) from error
                raise
            except RuntimeError as error:
                report['previous_apk_backup_error'] = str(error)
                if request.get('require_backup'):
                    raise BackupVerificationError('The required original APK backup failed; nothing was installed.') from error
                # install -r preserves data and Package Manager enforces the
                # installed signing identity. An unreadable old APK does not
                # prevent an ordinary update. Never retry by uninstalling.
                report['signature_comparison'] = 'Android Package Manager during install -r'
            else:
                report['before_certificates'] = certificates(old, tools)
                if report['before_certificates'] != incoming['certificates']:
                    raise RuntimeError('The signatures differ. Nothing was installed or uninstalled.')
        else:
            report['before'] = None
        save()
        s.identity()
        if progress:progress('install')
        try:
            report['android_reply'] = s.adb_run('install', '-r', snapshot, timeout=180)
        except subprocess.TimeoutExpired as error:
            report['installation_status'] = 'unknown; Android may still be installing'
            raise RuntimeError('Android did not return the installation result in time. It may still be installing; check the installed version before retrying.') from error
        if not re.search(r'(?m)^Success\s*$', report['android_reply']):
            raise RuntimeError('Android did not confirm installation. Inspect the receipt before retrying.')
        s.identity()
        report['after'] = installed_version(s.shell('dumpsys', 'package', incoming['package']))
        if report['after']['version_code'] != incoming['version_code']:
            raise RuntimeError('The installed version differs from the selected APK.')
        report['success'] = True
        if incoming['package'] == STEAM_LINK:
            report['steam_link_permissions'] = answer_steam_link_permissions(s)
        # Nothing is said in the headset about an install: the PC window says it.
        return report
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        report['ended'] = utc()
        save()


VIRTUAL_DESKTOP = 'VirtualDesktop.Android'
PROTECTED = {STEAM_LINK: 'Steam Link is not removed here. This app needs it for PC VR.',
             VIRTUAL_DESKTOP: 'Virtual Desktop is not removed here. This app needs it for PC VR.'}
# Helpers that stay installed between sessions. The system-dialog reader (pt.pfdm.systemdialogs) is installed on demand, so it may be removed.
PROJECT_HELPERS = {'pt.pfdm.standaloneinput', 'pt.pfdm.wifiauto'}


def installed_paths(s, package):
    """The installed APK paths of `package`, or [] only when the headset's package list confirms it is absent.
    `pm path` read with check=False would turn a failed read into "not installed", and
    "Require backup" would then install with no copy of the original."""
    paths = [line[8:] for line in (s.shell('pm', 'path', package, check=False) or '').splitlines()
             if line.startswith('package:')]
    if paths:
        return paths
    if package in listed_packages(s):
        raise RuntimeError('The headset lists ' + package + ' but did not give its APK path. Nothing was installed; '
                           'check the connection and try again.')
    return []


def listed_packages(s, *flags):
    """Package names from pm list packages, read without changing anything."""
    names = {line[8:].strip() for line in (s.shell('pm', 'list', 'packages', *flags) or '').splitlines()
             if line.startswith('package:')}
    if not names and not flags:
        # A headset always lists system packages; an empty answer is a failed read, never proof of absence.
        raise RuntimeError('The headset did not return its list of installed apps.')
    return names


def removal_refusal(package, installed, third_party):
    """Why this package must not be removed, or None. Checked before anything is copied or removed."""
    if package in PROTECTED:
        return PROTECTED[package]
    if package in PROJECT_HELPERS:
        return package + ' is a helper this app installs on the headset. It is not removed here.'
    if package not in installed:
        return package + ' is not installed on the headset. Refresh the list.'
    if package not in third_party:
        return package + ' is part of the headset system, not an app you installed. It is not removed here.'
    return None


def remove(s, request):
    """Called only inside the catalog executor's reservation or existing owner. Uninstalls one third-party app."""
    package = request.get('package')
    if not isinstance(package, str) or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', package):
        raise ValueError('Invalid Android package name.')
    if package in PROTECTED:
        raise RuntimeError(PROTECTED[package])
    identity = s.identity()
    refusal = removal_refusal(package, listed_packages(s), listed_packages(s, '-3'))
    if refusal:
        raise RuntimeError(refusal)
    folder = ROOT / '.backups/apk-updates' / (utc().replace(':', '-') + '-remove-' + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    report = {'action': 'remove', 'started': utc(), 'identity': identity, 'package': package,
              'backup': str(folder), 'backup_required': bool(request.get('require_backup')),
              'uninstall_command': 'pm uninstall', 'success': False}
    def save():
        (folder / 'receipt.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    try:
        paths = s.shell('pm', 'path', package, check=False).splitlines()
        paths = [line[8:] for line in paths if line.startswith('package:')]
        if not paths:
            raise RuntimeError(package + ' is not installed on the headset. Refresh the list.')
        report['apk_paths'] = paths
        report['before'] = installed_version(s.shell('dumpsys', 'package', package))
        if request.get('require_backup'):
            if len(paths) != 1:
                raise RuntimeError('This app is installed as several APK files. Backing it up is not supported here, so nothing was removed.')
            old = folder / 'before.apk'
            try:
                copy_installed_apk(s, paths[0], old, report)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                report['backup_error'] = str(error)
                raise RuntimeError('The app file could not be copied to this PC, so nothing was removed.') from error
            report['backup_sha256'] = digest(old)
        save()
        s.identity()
        try:
            report['android_reply'] = s.shell('pm', 'uninstall', package, check=False, timeout=60)
        except subprocess.TimeoutExpired as error:
            report['removal_status'] = 'unknown; Android may still be removing'
            raise RuntimeError('The headset did not answer in time. Check the app list before retrying.') from error
        s.identity()
        # Success is the readback, not Android's reply.
        if package in listed_packages(s):
            raise RuntimeError(package + ' is still installed on the headset. It was not removed.')
        report['success'] = True
        return report
    except Exception as error:
        report['error'] = str(error)
        raise
    finally:
        report['ended'] = utc()
        save()


if __name__ == '__main__':
    import sys
    print('apk_install.py is an internal helper module used by app_catalog.py.')
    print('To inspect, install, update, or remove headset APKs from the CLI, run: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 apps --help')
    raise SystemExit(0 if any(arg in ('-h', '--help', '/?') for arg in sys.argv[1:]) else 2)
