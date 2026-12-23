"""Build our controller and host APK; never reads or repacks a target APK."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import zipfile

from installation_config import load_tool_manifest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

def run(args):
    p = subprocess.run(list(map(str, args)), capture_output=True, text=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if p.returncode:
        raise RuntimeError(p.stdout + p.stderr)
    return p.stdout

def build_home(out):
    source = ROOT / '.tools/inspection/g04-threechannels-20261022/runtime'
    refs = out / 'home-reference-only-never-package'
    refs.mkdir(exist_ok=True)
    compiler = Path('C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe')
    dependencies = [
        ('UnityEngine.CoreModule', 'UnityCore.ReferenceOnly', []),
        ('UnityEngine.UI', 'UnityUI.ReferenceOnly', ['UnityEngine.CoreModule']),
        ('UnityEngine.UIModule', 'UnityUIModule.ReferenceOnly', ['UnityEngine.CoreModule']),
        ('Unity.XR.Interaction.Toolkit', 'Toolkit.ReferenceOnly', ['UnityEngine.CoreModule', 'UnityEngine.UI']),
        ('YVR.Core.Runtime', 'YVRCore.ReferenceOnly', []),
        ('YVR.AppRenderer.Runtime', 'AppRenderer.ReferenceOnly', ['UnityEngine.CoreModule', 'YVR.Core.Runtime']),
    ]
    inputs = []
    for assembly, name, requires in dependencies:
        path = source / (name + '.cs'); inputs.append(path)
        run([compiler, '/nologo', '/target:library', '/optimize+',
             *['/reference:' + str(refs / (r + '.dll')) for r in requires],
             '/out:' + str(refs / (assembly + '.dll')), path])
    original = source / 'PassiveBootstrapV2.cs'; inputs.append(original)
    text = original.read_text(encoding='utf-8')
    marker = '            OwnLog.Write(Marker + "BOOT_ENTER");'
    if text.count(marker) != 1:
        raise RuntimeError('Home cursor bootstrap changed; review the adapter before building.')
    text = text.replace(marker, marker + '\n            try { if (!HomeHandBridge.Prepare(ownedRoot)) return; }\n'
                        '            catch (Exception error) { OwnLog.Write("PFDM_HOME_HAND ERROR"); OwnLog.Write(error.ToString()); return; }')
    generated = out / 'HomeCursorBootstrap.cs'
    generated.write_text(text, encoding='utf-8')
    names = ['HomeTcpEcho', 'HomeTcpInputReader', 'RendererInputReadback', 'RendererWheelDispatch',
             'OwnLog', 'MailboxV11', 'MailboxHoverInteractor', 'PressReadback', 'ScrollReadback', 'CursorVisual']
    inputs += [source / (name + '.cs') for name in names]
    interactor=source/'MailboxHoverInteractor.cs'
    adapted=interactor.read_text(encoding='utf-8')
    marker='  public void StopOwned(){RequestStop();}'
    if adapted.count(marker)!=1:raise RuntimeError('Home cleanup adapter marker changed.')
    adapted=adapted.replace(marker,marker+'\n  private float lastCleanupFrame;')
    marker='  private void LateUpdate(){'
    if adapted.count(marker)!=1:raise RuntimeError('Home active cleanup marker changed.')
    adapted=adapted.replace(marker,marker+'\n   float now=Time.realtimeSinceStartup;\n   if(stopping&&(now-lastCleanupFrame>=3f||(module!=null&&!module.isActiveAndEnabled)))hardStopAt=now+3f;\n   lastCleanupFrame=now;')
    # Keep the original Home mouse source/binary intact. The live adapter's
    # normalized stereo ray supports the two equal-aspect rasters.
    marker='   if(camera.pixelWidth!=7104){LogEligibilityFailure("camera.pixelWidth",es);return false;}\n   if(camera.pixelHeight!=3840){LogEligibilityFailure("camera.pixelHeight",es);return false;}'
    if adapted.count(marker)!=1:raise RuntimeError('Home camera geometry contract changed.')
    adapted=adapted.replace(marker,'   if(!((camera.pixelWidth==7104&&camera.pixelHeight==3840)||(camera.pixelWidth==5328&&camera.pixelHeight==2880))){LogEligibilityFailure("camera.geometry",es);return false;}')
    marker='RendererWheelDispatch.SendNavigationTarget(model,mailbox.Session'
    if adapted.count(marker)!=1:raise RuntimeError('Home navigation camera contract changed.')
    adapted=adapted.replace(marker,'RendererWheelDispatch.SendNavigationTarget(model,camera,mailbox.Session')
    generated_interactor=out/'HomeCursorInteractor.cs'
    generated_interactor.write_text(adapted,encoding='utf-8')
    navigation=(source/'RendererWheelDispatch.cs').read_text(encoding='utf-8')
    marker='SendNavigationTarget(TrackedDeviceModel model,string session'
    if navigation.count(marker)!=1 or navigation.count('int display=2,width=7104,height=3840')!=1:raise RuntimeError('Home navigation geometry contract changed.')
    navigation=navigation.replace(marker,'SendNavigationTarget(TrackedDeviceModel model,Camera camera,string session').replace('int display=2,width=7104,height=3840','int display=2,width=camera.pixelWidth,height=camera.pixelHeight')
    generated_navigation=out/'HomeCursorNavigation.cs';generated_navigation.write_text(navigation,encoding='utf-8')
    receipts=(source/'HomeTcpInputReader.cs').read_text(encoding='utf-8')
    marker='else if(marker=="PAIR_REJECTED"||marker=="EXPIRED_UNSUBMITTED")count=9;'
    if receipts.count(marker)!=1:raise RuntimeError('Home gesture receipt contract changed.')
    receipts=receipts.replace(marker,marker+'\n     else if(marker=="GESTURE_CANCELLED")count=6;')
    generated_receipts=out/'HomeCursorReceipts.cs';generated_receipts.write_text(receipts,encoding='utf-8')
    run([compiler, '/nologo', '/target:library', '/optimize+', '/reference:System.dll',
         *['/reference:' + str(refs / (assembly + '.dll')) for assembly, _, _ in dependencies],
         '/out:' + str(out / 'Pdfm.Pointer.Ead06388.dll'), generated,
         HERE / 'HomeHandBridge.cs', generated_interactor,generated_navigation,generated_receipts,
         *[source / (name + '.cs') for name in names if name not in ('MailboxHoverInteractor','RendererWheelDispatch','HomeTcpInputReader')]])
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}

def build_preview(clang, out, common):
    # assert() in stb_image_write records __FILE__; keep the check, remove only
    # the build machine prefix from compiler-generated filenames.
    prefixes = dict.fromkeys((str(ROOT), ROOT.as_posix()))
    prefix_maps = ['-ffile-prefix-map=' + prefix + '=.' for prefix in prefixes]
    run([clang / 'aarch64-linux-android34-clang.cmd', *common, *prefix_maps,
         HERE / 'native/preview.c', '-o', out / 'preview', '-lm'])


def build_home_java(jdk, sdk, out):
    """Own inert Java class; no application entry point or target APK input."""
    dex = out / 'home-java-dex'
    dex.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='home-java-', dir=out) as temporary:
        classes = Path(temporary)
        run([jdk['javac'], '--release', '8', '-d', classes, HERE / 'HomeBridge.java'])
        run([jdk['java'], '-cp', jdk['r8_jar'], 'com.android.tools.r8.D8',
             '--min-api', '34', '--lib', sdk['android_jar'], '--output', dex,
             *sorted(classes.rglob('*.class'))])
    return dex / 'classes.dex'

# The helper app's own Java: its icon (Wireless debugging page) and the return of wireless debugging with the Wi-Fi.
HELPER_JAVA = ('DeveloperOptionsActivity.java', 'KnownNetworks.java', 'WifiReturnProvider.java', 'WifiReturnReceiver.java',
               'WifiReturnService.java')


def build_launcher_java(jdk, sdk, out):
    """The helper app's own classes, kept in classes2.dex so the Home class dex stays as it is."""
    dex = out / 'launcher-java-dex'
    dex.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='launcher-java-', dir=out) as temporary:
        classes = Path(temporary)
        run([jdk['javac'], '--release', '8', '-encoding', 'UTF-8', '-cp', sdk['android_jar'], '-d', classes,
             *(HERE / name for name in HELPER_JAVA)])
        run([jdk['java'], '-cp', jdk['r8_jar'], 'com.android.tools.r8.D8',
             '--min-api', '34', '--lib', sdk['android_jar'], '--output', dex,
             *sorted(classes.rglob('*.class'))])
    return dex / 'classes.dex'

def package_host(jdk, sdk, out, native_library, home_dex):
    """Manifest, icon, the Home class dex, the helper's own dex and our native library, aligned and signed."""
    bt = Path(sdk['build_tools'])
    launcher_dex = build_launcher_java(jdk, sdk, out)
    resources = out / 'host-resources.zip'
    run([bt / 'aapt2.exe', 'compile', '--dir', HERE / 'host_res', '-o', resources])
    run([bt / 'aapt2.exe', 'link', '-I', sdk['android_jar'], '--manifest',
         HERE / 'HostManifest.xml', '-o', out / 'unsigned.apk', resources])
    with zipfile.ZipFile(out / 'unsigned.apk', 'a', zipfile.ZIP_DEFLATED) as z:
        z.write(native_library, 'lib/arm64-v8a/libpfdm_standalone.so')
        z.write(home_dex, 'classes.dex')
        z.write(launcher_dex, 'classes2.dex')
    run([bt / 'zipalign.exe', '-f', '4', out / 'unsigned.apk', out / 'aligned.apk'])
    sign = ROOT / '.tools/wifi-auto/signing'
    run([jdk['java'], '-jar', bt / 'lib/apksigner.jar', 'sign', '--ks',
         sign / 'pfdm-wifi-auto.p12', '--ks-key-alias', 'pfdm-wifi-auto', '--ks-pass',
         'file:' + str(sign / 'store-pass.txt'), '--v4-signing-enabled', 'false',
         '--out', out / 'host.apk', out / 'aligned.apk'])
    run([jdk['java'], '-jar', bt / 'lib/apksigner.jar', 'verify', out / 'host.apk'])

def write_receipt(out, home_dex, home_sources):
    files = [*sorted((HERE / 'native').glob('*')), *sorted((HERE / 'third_party').glob('*')), HERE / 'LoadAgent.java',
             HERE / 'HostManifest.xml', *sorted((HERE / 'host_res').rglob('*.xml')), *(HERE / name for name in HELPER_JAVA),
             HERE / 'HomeHandBridge.cs', HERE / 'HomeBridge.java', HERE / 'build.py', home_dex, out / 'Pdfm.Pointer.Ead06388.dll', out / 'controller',
             out / 'host.apk', out / 'LoadAgent.class', out / 'preview', out / 'deovr-physical',
             out / 'presence-keeper', out / 'view-keeper']
    receipt = {'firmware': 'D3_4.7.0.190', 'abi': 'arm64-v8a', 'candidate': True,
               'sha256': {str(f.relative_to(HERE)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
               'home_source_sha256': home_sources}
    (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt

def build_host_apk_only():
    """Repackage host.apk (manifest, icon, activity) around the native library and Home dex already shipped in it.
    The native programs and the Home class dex are not rebuilt, so their hashes stay as they are."""
    sdk = load_tool_manifest(ROOT, '.tools/wifi-auto/sdk-manifest.json')
    jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
    out = HERE / 'build'
    home_dex = out / 'home-java-dex' / 'classes.dex'
    with tempfile.TemporaryDirectory(prefix='host-lib-', dir=out) as temporary:
        library = Path(temporary) / 'libpfdm_standalone.so'
        with zipfile.ZipFile(out / 'host.apk') as shipped:
            library.write_bytes(shipped.read('lib/arm64-v8a/libpfdm_standalone.so'))
            if shipped.read('classes.dex') != home_dex.read_bytes():
                raise RuntimeError('The shipped host.apk does not hold build/home-java-dex/classes.dex; run the full build.')
        package_host(jdk, sdk, out, library, home_dex)
    previous = json.loads((out / 'receipt.json').read_text(encoding='utf-8'))
    receipt = write_receipt(out, home_dex, previous['home_source_sha256'])
    print('Repackaged and signature-verified PFDM Manager helper (native programs unchanged).')
    return receipt

def build_view_keeper(clang, out):
    run([clang / 'aarch64-linux-android34-clang++.cmd', '-O2', '-Wall', '-Wextra', '-Werror', '-std=c++17', '-static-libstdc++',
         HERE / 'native/view_keeper.cpp', '-o', out / 'view-keeper', '-ldl', '-lm'])

def build_view_keeper_only(ndk):
    """Rebuild view-keeper alone; every other program stays as it is and keeps its hash in the receipt."""
    out = HERE / 'build'
    build_view_keeper(Path(ndk) / 'toolchains/llvm/prebuilt/windows-x86_64/bin', out)
    previous = json.loads((out / 'receipt.json').read_text(encoding='utf-8'))
    receipt = write_receipt(out, out / 'home-java-dex' / 'classes.dex', previous['home_source_sha256'])
    print('Rebuilt view-keeper (every other program unchanged).')
    return receipt

def build(ndk):
    sdk = load_tool_manifest(ROOT, '.tools/wifi-auto/sdk-manifest.json')
    jdk = load_tool_manifest(ROOT, '.tools/cpu-lease/toolchain.json')
    clang = Path(ndk) / 'toolchains/llvm/prebuilt/windows-x86_64/bin'
    out = HERE / 'build'
    out.mkdir(exist_ok=True)
    home_sources = build_home(out)
    common = ['-O2', '-Wall', '-Wextra', '-Werror']
    run([clang / 'aarch64-linux-android34-clang.cmd', *common,
         HERE / 'native/controller.c', '-o', out / 'controller', '-ldl', '-lm'])
    build_preview(clang, out, common)
    run([clang / 'aarch64-linux-android34-clang++.cmd', *common, '-std=c++17', '-static-libstdc++',
         HERE / 'native/deovr_physical.cpp', '-o', out / 'deovr-physical', '-ldl', '-lm'])
    run([clang / 'aarch64-linux-android34-clang++.cmd', *common, '-std=c++17', '-static-libstdc++',
         HERE / 'native/presence_keeper.cpp', '-o', out / 'presence-keeper', '-ldl', '-lm'])
    build_view_keeper(clang, out)
    run([clang / 'aarch64-linux-android34-clang++.cmd', *common, '-shared', '-fPIC',
         '-fno-exceptions', '-fno-rtti', '-static-libstdc++',
         HERE / 'native/input_agent.cpp', '-o', out / 'libpfdm_standalone.so', '-ldl', '-llog'])
    run([jdk['javac'], '--add-modules', 'jdk.jdi', '-d', out, HERE / 'LoadAgent.java'])
    home_dex = build_home_java(jdk, sdk, out)
    package_host(jdk, sdk, out, out / 'libpfdm_standalone.so', home_dex)
    receipt = write_receipt(out, home_dex, home_sources)
    print('Built and signature-verified PFDM Standalone Input candidate.')
    return receipt

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ndk', type=Path, default=os.environ.get('ANDROID_NDK_HOME'))
    parser.add_argument('--host-apk-only', action='store_true',
                        help='Only repackage host.apk (manifest, icon, activity); no NDK needed.')
    parser.add_argument('--view-keeper-only', action='store_true', help='Only rebuild view-keeper; every other program stays as it is.')
    args = parser.parse_args()
    if args.host_apk_only:
        build_host_apk_only()
        raise SystemExit(0)
    if not args.ndk:
        parser.error('Pass --ndk pointing to Android NDK r27c.')
    if args.view_keeper_only:
        build_view_keeper_only(args.ndk)
        raise SystemExit(0)
    build(args.ndk)
