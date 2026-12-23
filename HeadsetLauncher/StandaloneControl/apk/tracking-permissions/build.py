"""Build the tracking-permissions APK. Needs the local toolchain (.tools/cpu-lease and
.tools/wifi-auto) of the main folder. The signing key is kept outside the repository.
Usage: python build.py [--no-android-prefix]"""
import json, secrets, subprocess as sp, sys
from pathlib import Path
out = Path(__file__).resolve().parent
local = Path(r'<project folder>')
tools = json.loads((local/'.tools/cpu-lease/toolchain.json').read_text())
sdk = json.loads((local/'.tools/wifi-auto/sdk-manifest.json').read_text())
bt, android = local/sdk['build_tools'], local/sdk['android_jar']
java, keytool = local/tools['java'], local/tools['jdk_home']/'bin/keytool.exe'
def run(*a):
    p = sp.run([str(x) for x in a], capture_output=True, encoding='utf-8', errors='replace')
    if p.returncode: raise RuntimeError(f'{Path(str(a[0])).name}: {p.stderr} {p.stdout}')
    return p.stdout
manifest = out/'AndroidManifest.xml'
name = 'permdefs'
if '--no-android-prefix' in sys.argv:
    text = '\n'.join(l for l in manifest.read_text().splitlines() if 'android:name="android.permission.' not in l)
    manifest = out/'AndroidManifest-noandroid.xml'; manifest.write_text(text); name = 'permdefs-noandroid'
run(bt/'aapt2.exe', 'link', '-I', android, '--manifest', manifest, '-o', out/f'{name}-unaligned.apk')
run(bt/'zipalign.exe', '-f', '4', out/f'{name}-unaligned.apk', out/f'{name}-aligned.apk')
private = local/'local/tracking-permissions-key'; private.mkdir(exist_ok=True)
pw, ks = private/'store-pass.txt', private/'permdefs.p12'
if not ks.exists():
    pw.write_text(secrets.token_urlsafe(28), encoding='ascii')
    run(keytool, '-genkeypair', '-keystore', ks, '-storetype', 'PKCS12', '-storepass:file', pw, '-keypass:file', pw,
        '-alias', 'permdefs', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '3650', '-dname', 'CN=PFDM tracking permissions')
apk = out/f'{name}.apk'
run(java, '-jar', bt/'lib/apksigner.jar', 'sign', '--ks', ks, '--ks-key-alias', 'permdefs', '--ks-pass', 'file:'+str(pw), '--out', apk, out/f'{name}-aligned.apk')
(out/f'{name}-permissions.txt').write_text(run(bt/'aapt2.exe', 'dump', 'permissions', apk))
print(apk, apk.stat().st_size)
