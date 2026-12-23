"""Build the packaged Wi-Fi low-latency lock Dex using local SDK/JDK only.

Java is a build dependency, not a runtime dependency. No device or network calls.
"""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from installation_config import load_tool_manifest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = 'wifi_java/pfdm/net/WifiLowLatency.java'
DEX = 'build/wifi-low-latency.dex'
RECEIPT = 'build/wifi-low-latency-receipt.json'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build(tools_root=ROOT):
    tools_root = Path(tools_root)
    sdk = load_tool_manifest(tools_root, '.tools/wifi-auto/sdk-manifest.json')
    jdk = load_tool_manifest(tools_root, '.tools/cpu-lease/toolchain.json')
    if sha(jdk['r8_jar']) != jdk['r8_sha256']:
        raise RuntimeError('R8 differs from the pinned local toolchain.')
    with tempfile.TemporaryDirectory(prefix='pfdm-wifi-build-') as temporary:
        classes, dex = Path(temporary) / 'classes', Path(temporary) / 'dex'
        classes.mkdir(); dex.mkdir()
        commands = [
            [jdk['javac'], '--release', '8', '-encoding', 'UTF-8', '-classpath', sdk['android_jar'],
             '-d', classes, HERE / SOURCE],
            [jdk['java'], '-cp', jdk['r8_jar'], 'com.android.tools.r8.D8', '--release', '--min-api', '26',
             '--lib', sdk['android_jar'], '--output', dex]]
        for index, command in enumerate(commands):
            if index:
                command.extend(sorted(classes.rglob('*.class')))
            result = subprocess.run(list(map(str, command)), capture_output=True, text=True, timeout=30,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)
        (HERE / DEX).parent.mkdir(parents=True, exist_ok=True)
        (HERE / DEX).write_bytes((dex / 'classes.dex').read_bytes())
    receipt = {'schema': 1, 'built_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'java_class': 'pfdm.net.WifiLowLatency', 'lease': 'ends with its standard input or its seconds argument',
               'runtime_requires_java': False, 'scope': 'One Wi-Fi low-latency lock held by a shell process; no APK installation, no setting written',
               'files': {name: sha(HERE / name) for name in (SOURCE, 'build_wifi.py', DEX)},
               'tool_hashes': {name: sha(jdk[name]) for name in ('javac', 'java', 'r8_jar')},
               'android_jar_sha256': sha(sdk['android_jar'])}
    (HERE / RECEIPT).write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tools-root', type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(build(args.tools_root), indent=2))


if __name__ == '__main__':
    main()
