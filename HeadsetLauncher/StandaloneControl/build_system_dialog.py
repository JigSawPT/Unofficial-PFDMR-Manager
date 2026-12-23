"""Build only our temporary Android system-dialog helper, without third-party APKs."""
import hashlib
import json
from pathlib import Path
import zipfile
from build import run, HERE, ROOT
from installation_config import load_tool_manifest


def build():
    sdk = load_tool_manifest(ROOT, '.tools/wifi-auto/sdk-manifest.json')
    jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
    tools = Path(sdk['build_tools'])
    output = HERE / 'build/system-dialog'
    output.mkdir(parents=True, exist_ok=True)
    classes = output / 'classes'
    classes.mkdir(exist_ok=True)
    source = HERE / 'SystemDialogInstrumentation.java'
    manifest = HERE / 'SystemDialogManifest.xml'
    run([jdk['javac'], '-encoding', 'UTF-8', '-source', '8', '-target', '8',
         '-bootclasspath', sdk['android_jar'], '-d', classes, source])
    run([jdk['java'], '-cp', tools / 'lib/d8.jar', 'com.android.tools.r8.D8',
         '--min-api', '34', '--lib', sdk['android_jar'], '--output', output, *classes.rglob('*.class')])
    run([tools / 'aapt2.exe', 'link', '-I', sdk['android_jar'], '--manifest', manifest,
         '-o', output / 'unsigned.apk'])
    with zipfile.ZipFile(output / 'unsigned.apk', 'a', zipfile.ZIP_DEFLATED) as archive:
        archive.write(output / 'classes.dex', 'classes.dex')
    run([tools / 'zipalign.exe', '-f', '4', output / 'unsigned.apk', output / 'aligned.apk'])
    signing = ROOT / '.tools/wifi-auto/signing'
    apk = HERE / 'build/system-dialog.apk'
    run([jdk['java'], '-jar', tools / 'lib/apksigner.jar', 'sign', '--ks',
         signing / 'pfdm-wifi-auto.p12', '--ks-key-alias', 'pfdm-wifi-auto',
         '--ks-pass', 'file:' + str(signing / 'store-pass.txt'), '--v4-signing-enabled', 'false',
         '--out', apk, output / 'aligned.apk'])
    run([jdk['java'], '-jar', tools / 'lib/apksigner.jar', 'verify', apk])
    files = [source, manifest, Path(__file__).resolve(), apk]
    receipt = {'package': 'pt.pfdm.systemdialogs', 'sha256': {
        str(path.relative_to(HERE)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}}
    (HERE / 'build/system-dialog-receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print('Built and signature-verified PFDM system-dialog helper.')


if __name__ == '__main__':
    build()
