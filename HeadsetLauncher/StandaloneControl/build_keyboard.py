"""Build our temporary UHID keyboard/layout; never modifies another APK."""
import hashlib
import json
from pathlib import Path
import zipfile
from build import HERE, ROOT, run
from installation_config import load_tool_manifest


SOURCES = (
    'KeyboardProbe.java', 'UhidKeyboard.java', 'KeyboardReportPlan.java',
    'LayoutsReceiver.java', 'AndroidManifest.xml', 'res/xml/layouts.xml',
    'res/raw/pfdm_unicode.kcm', 'lease.sh',
)


def build():
    sdk = load_tool_manifest(ROOT, '.tools/wifi-auto/sdk-manifest.json')
    jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
    tools = Path(sdk['build_tools'])
    source = HERE / 'keyboard_input'
    output = HERE / 'build/keyboard-input'
    output.mkdir(parents=True, exist_ok=True)
    classes = output / 'classes'
    classes.mkdir(exist_ok=True)
    java_sources = [source / name for name in SOURCES if name.endswith('.java')]
    run([jdk['javac'], '-encoding', 'UTF-8', '-source', '8', '-target', '8',
         '-bootclasspath', sdk['android_jar'], '-d', classes, *java_sources])
    run([jdk['java'], '-cp', tools / 'lib/d8.jar', 'com.android.tools.r8.D8',
         '--min-api', '34', '--lib', sdk['android_jar'], '--output', output,
         *classes.rglob('*.class')])
    jar = output / 'keyboard.jar'
    with zipfile.ZipFile(jar, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(output / 'classes.dex', 'classes.dex')
    run([tools / 'aapt2.exe', 'compile', '--dir', source / 'res',
         '-o', output / 'resources.zip'])
    run([tools / 'aapt2.exe', 'link', '-I', sdk['android_jar'], '--manifest',
         source / 'AndroidManifest.xml', '-R', output / 'resources.zip',
         '-o', output / 'unsigned.apk'])
    with zipfile.ZipFile(output / 'unsigned.apk', 'a', zipfile.ZIP_DEFLATED) as archive:
        archive.write(output / 'classes.dex', 'classes.dex')
    run([tools / 'zipalign.exe', '-f', '4', output / 'unsigned.apk', output / 'aligned.apk'])
    signing = ROOT / '.tools/wifi-auto/signing'
    apk = output / 'layout.apk'
    run([jdk['java'], '-jar', tools / 'lib/apksigner.jar', 'sign', '--ks',
         signing / 'pfdm-wifi-auto.p12', '--ks-key-alias', 'pfdm-wifi-auto',
         '--ks-pass', 'file:' + str(signing / 'store-pass.txt'),
         '--v4-signing-enabled', 'false', '--out', apk, output / 'aligned.apk'])
    run([jdk['java'], '-jar', tools / 'lib/apksigner.jar', 'verify', apk])
    # Use LF on Android, without recoding any source text or private identity.
    lease = source / 'lease.sh'
    lease.write_bytes(lease.read_bytes().replace(b'\r\n', b'\n'))
    files = [source / name for name in SOURCES] + [Path(__file__).resolve(), jar, apk]
    receipt = {'schema': 1, 'package': 'pt.pfdm.kcmprobe', 'min_api': 34,
               'firmware': 'D3_4.7.0.190', 'sha256': {
                   path.relative_to(HERE).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                   for path in files}}
    (output / 'receipt.json').write_bytes((json.dumps(receipt, indent=2) + '\n').encode('utf-8'))
    print('Built and signature-verified PFDM temporary keyboard. No device action.')


if __name__ == '__main__':
    build()
