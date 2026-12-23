"""Generate this installation's private PC VR file pins; no headset/runtime/UI.

Run after verified tools are installed. The launcher still verifies and holds
every pinned file before starting input. Paths stay outside the public tree.
"""
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def item(path):
    # The launcher looks up the installation path even when a tools folder is a junction.
    path = path.absolute()
    if not path.is_file():
        raise RuntimeError('Required installed artifact missing: ' + str(path))
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest().upper()}


def reference(root=ROOT, *, python=None, runtime=None):
    root = Path(root).resolve()
    here = root / '.tools/pcvr-session-launcher-candidate/candidate-oem'
    python = Path(python or sys.executable).resolve()
    # A venv interpreter loads DLLs and extensions from its base installation.
    runtime = Path(runtime or sys.base_prefix).resolve()
    files = [here/'ConsoleBroker.exe', here/'ResolveEndpoint.ps1', root/'.tools/HeadsetTransport.ps1',
        root/'.tools/pfdm-awake-lease.sh', root/'.tools/headset-runtime.py', root/'.tools/headset-control.py',
        root/'.tools/firmware-contracts/fw190/contract.json', root/'.tools/firmware-contracts/fw190/native-parser.py',
        root/'.tools/battery-readback.py', root/'.tools/android/platform-tools/adb.exe',
        root/'.tools/scrcpy-win64-v5.0.1/scrcpy.exe', root/'.tools/scrcpy-win64-v5.0.1/scrcpy-server']
    for folder in [root/'.tools/android/platform-tools', root/'.tools/scrcpy-win64-v5.0.1']:
        files.extend(sorted(folder.glob('*.dll')))
    for name in ['python312.dll', 'python3.dll', 'vcruntime140.dll', 'vcruntime140_1.dll']:
        files.append(runtime/name)
    for name in ['_ctypes.pyd', 'libffi-8.dll', '_hashlib.pyd', 'libcrypto-3.dll', '_queue.pyd', '_datetime.pyd', '_struct.pyd']:
        path = runtime/'DLLs'/name
        if path.is_file():
            files.append(path)
        elif name.endswith('.pyd') and importlib.util.find_spec(name[:-4]).origin == 'built-in':
            continue
        else:
            raise RuntimeError('Expected runtime dependency missing: ' + str(path))
    return {'python': item(python), 'sidecar': item(here/'oem-sidecar.py'),
            'files': [item(p) for p in dict.fromkeys(files)]}


def write(root=ROOT):
    data = reference(root)
    root = Path(root).resolve()
    target = root/'.tools/pcvr-session-launcher-candidate/candidate-oem/oem-reference.json'
    encoded = (json.dumps(data, indent=2) + '\n').encode('utf-8')
    if target.exists() and target.read_bytes() == encoded:
        return target, len(data['files'])
    if target.exists():
        backup = root/'.backups'/('oem-reference-' + uuid.uuid4().hex)
        backup.mkdir(parents=True)
        shutil.copy2(target, backup/target.name)
    temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_bytes(encoded)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target, len(data['files'])


if __name__ == '__main__':
    path, count = write()
    print(json.dumps({'path': str(path), 'file_count': count, 'sha256': item(path)['sha256']}))
