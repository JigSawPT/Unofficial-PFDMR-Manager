"""Build the PFDM Manager app for the headset (pt.pfdm.hub) and its shell-user helper. No ADB, no headset.

    python -B HeadsetLauncher/Hub/build_hub.py

Same toolchain as the Manager's helper (StandaloneControl/build.py): .tools/cpu-lease/toolchain.json (JDK 17, R8)
and .tools/wifi-auto/sdk-manifest.json (android-34 platform, build-tools 34). In a worktree those ignored tools
are taken from the primary checkout. Zip entries get a fixed date so the same inputs give the same files.
The signing key is local and outside git (.tools/hub-signing/), created on first build.

Outputs: build/pfdm-hub.apk, build/pfdm-hub-shell.jar and build/receipt.json (hashes of inputs, tools and outputs).
"""
import hashlib
import json
import pathlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
BUILD = HERE / 'build'
FIXED = (2026, 12, 7, 0, 0, 0)
MIN_SDK, TARGET_SDK = 29, 30


def tool_root():
    """This checkout when it has the ignored toolchain, else the primary checkout of the same repository."""
    if (PROJECT / '.tools/cpu-lease/toolchain').is_dir() and (PROJECT / '.tools/wifi-auto/sdk').is_dir():
        return PROJECT
    common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=PROJECT,
                            capture_output=True, text=True, check=True).stdout.strip()
    return pathlib.Path(common).resolve().parent


ROOT = tool_root()


def resolve(value):
    return str(ROOT / value) if isinstance(value, str) and value.startswith('.tools/') else value


TOOLS = {k: resolve(v) for k, v in json.loads((PROJECT / '.tools/cpu-lease/toolchain.json').read_text(encoding='utf-8')).items()}
SDK = {k: resolve(v) for k, v in json.loads((PROJECT / '.tools/wifi-auto/sdk-manifest.json').read_text(encoding='utf-8')).items()}


def run(*args):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError('Command failed: ' + ' '.join(map(str, args[:3])) + '\n' + result.stdout + result.stderr)
    return result.stdout + result.stderr


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def fixed_zip(source, target, extra=()):
    """Rewrite a zip with sorted entries and a fixed date; `extra` adds (name, bytes) entries."""
    entries = []
    if source is not None:
        with zipfile.ZipFile(source) as z:
            entries = [(i.filename, z.read(i.filename), i.compress_type) for i in z.infolist() if not i.is_dir()]
    entries += [(name, data, zipfile.ZIP_DEFLATED) for name, data in extra]
    with zipfile.ZipFile(target, 'w') as out:
        for name, data, kind in sorted(entries, key=lambda e: e[0]):
            info = zipfile.ZipInfo(name, FIXED)
            info.compress_type = kind
            info.external_attr = 0o644 << 16
            out.writestr(info, data)


def javac(sources, classpath, out):
    run(TOOLS['javac'], '--release', '8', '-encoding', 'UTF-8', '-nowarn', '-cp', classpath, '-d', out, *sources)


def d8(classes, out):
    run(TOOLS['java'], '-cp', TOOLS['r8_jar'], 'com.android.tools.r8.D8', '--release', '--min-api', str(MIN_SDK),
        '--lib', SDK['android_jar'], '--output', out, *sorted(str(p) for p in pathlib.Path(classes).rglob('*.class')))


def signing():
    folder = ROOT / '.tools/hub-signing'
    folder.mkdir(parents=True, exist_ok=True)
    password, keystore = folder / 'store-pass.txt', folder / 'pfdm-hub.p12'
    if not keystore.exists():
        if password.exists():
            raise RuntimeError('A signing password exists without its key; inspect .tools/hub-signing before replacing it.')
        password.write_text(secrets.token_urlsafe(32), encoding='ascii')
        run(pathlib.Path(TOOLS['jdk_home']) / 'bin/keytool.exe', '-genkeypair', '-keystore', keystore, '-storetype', 'PKCS12',
            '-storepass:file', password, '-keypass:file', password, '-alias', 'pfdm-hub', '-keyalg', 'RSA', '-keysize', '3072',
            '-sigalg', 'SHA256withRSA', '-validity', '10000', '-dname', 'CN=PFDM Manager in the headset, OU=Local tools, O=PFDM local, C=PT')
    return keystore, password


def main():
    BUILD.mkdir(exist_ok=True)
    android = SDK['android_jar']
    tools = pathlib.Path(SDK['build_tools'])
    aapt2, zipalign, apksigner = tools / 'aapt2.exe', tools / 'zipalign.exe', tools / 'lib/apksigner.jar'
    with tempfile.TemporaryDirectory(prefix='pfdm-hub-') as work:
        work = pathlib.Path(work)
        # Shell helper: plain classes dexed into a jar that app_process can load.
        (work / 'shell-classes').mkdir()
        javac(sorted((HERE / 'shell/src').rglob('*.java')), android, work / 'shell-classes')
        (work / 'shell-dex').mkdir()
        d8(work / 'shell-classes', work / 'shell-dex')
        shell_jar = BUILD / 'pfdm-hub-shell.jar'
        fixed_zip(None, shell_jar, [('classes.dex', (work / 'shell-dex/classes.dex').read_bytes())])
        # App.
        compiled = work / 'res.zip'
        run(aapt2, 'compile', '--dir', HERE / 'app/res', '-o', compiled)
        base, generated = work / 'base.apk', work / 'gen'
        generated.mkdir()
        run(aapt2, 'link', '-I', android, '--manifest', HERE / 'app/AndroidManifest.xml', '--java', generated,
            '--min-sdk-version', MIN_SDK, '--target-sdk-version', TARGET_SDK, '-o', base, compiled)
        (work / 'app-classes').mkdir()
        javac(sorted((HERE / 'app/src').rglob('*.java')) + sorted(generated.rglob('*.java')), android, work / 'app-classes')
        (work / 'app-dex').mkdir()
        d8(work / 'app-classes', work / 'app-dex')
        unsigned, aligned = work / 'unsigned.apk', work / 'aligned.apk'
        fixed_zip(base, unsigned, [('classes.dex', (work / 'app-dex/classes.dex').read_bytes())])
        run(zipalign, '-f', '4', unsigned, aligned)
        keystore, password = signing()
        apk = BUILD / 'pfdm-hub.apk'
        run(TOOLS['java'], '-jar', apksigner, 'sign', '--ks', keystore, '--ks-key-alias', 'pfdm-hub', '--ks-pass', 'file:' + str(password),
            '--v1-signing-enabled', 'false', '--v2-signing-enabled', 'true', '--v3-signing-enabled', 'true',
            '--v4-signing-enabled', 'false', '--out', apk, aligned)
        verification = run(TOOLS['java'], '-jar', apksigner, 'verify', '--print-certs', apk)
        badging = run(aapt2, 'dump', 'badging', apk)
        permissions = run(aapt2, 'dump', 'permissions', apk)
    inputs = sorted(p for p in HERE.rglob('*') if p.is_file() and 'build' not in p.relative_to(HERE).parts and p.suffix != '.pyc')
    receipt = {
        'schema': 1, 'package': 'pt.pfdm.hub', 'min_sdk': MIN_SDK, 'target_sdk': TARGET_SDK, 'java_release': 8,
        'installed_or_executed_on_headset': False,
        'inputs_sha256': {p.relative_to(HERE).as_posix(): sha(p) for p in inputs},
        'tools_sha256': {'javac': sha(TOOLS['javac']), 'java': sha(TOOLS['java']), 'r8_jar': sha(TOOLS['r8_jar']),
                         'android_jar': sha(android), 'aapt2': sha(aapt2)},
        'outputs_sha256': {'build/pfdm-hub.apk': sha(BUILD / 'pfdm-hub.apk'), 'build/pfdm-hub-shell.jar': sha(BUILD / 'pfdm-hub-shell.jar')},
        'signature': verification.strip().splitlines(), 'permissions': permissions.strip().splitlines(),
        'badging_first_line': badging.splitlines()[0] if badging else '',
    }
    (BUILD / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps({'apk': str(BUILD / 'pfdm-hub.apk'), 'shell_jar': str(shell_jar), **receipt['outputs_sha256']}, indent=2))


if __name__ == '__main__':
    sys.exit(main())
