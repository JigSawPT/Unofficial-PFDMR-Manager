"""Download portable, pinned official tools; verify published SHA-256 before use."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
from pathlib import Path
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]
DOWNLOADS = ROOT / 'downloads'
TOOLS = ROOT / 'toolchain'
JDK_NAME = 'OpenJDK17U-jdk_x64_windows_hotspot_17.0.20.1_1.zip'
JDK_URL = 'https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.20.1%2B1/' + JDK_NAME
JDK_SHA = 'e53a79c3c3d86865bd7e787903884331068e71321714ffd44f145785affc7cb0'
R8_URL = 'https://dl.google.com/dl/android/maven2/com/android/tools/r8/9.5.26/r8-9.5.26.jar'
R8_SHA = '3502f087388ce95bbf5254555927f09385dc2636873964d0bd53f3eaf4fb49ad'
DOWNLOADS.mkdir(parents=True, exist_ok=True)
TOOLS.mkdir(parents=True, exist_ok=True)

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def download(url, target, expected):
    if target.exists():
        if sha(target) != expected:
            raise RuntimeError('Existing tool hash mismatch: ' + str(target))
        print('VERIFIED existing ' + str(target), flush=True)
        return target
    print('DOWNLOAD ' + url, flush=True)
    request = urllib.request.Request(url, headers={'User-Agent': 'PFDM-manager-toolchain-setup'})
    temporary = target.with_suffix(target.suffix + '.part')
    with urllib.request.urlopen(request, timeout=40) as response, temporary.open('wb') as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            output.write(block)
    observed = sha(temporary)
    if observed != expected:
        raise RuntimeError(f'SHA-256 mismatch: {target}: {observed}')
    temporary.rename(target)
    print('VERIFIED SHA256 ' + observed + ' ' + str(target), flush=True)
    return target

with ThreadPoolExecutor(max_workers=2) as executor:
    jdk_job = executor.submit(download, JDK_URL, DOWNLOADS / JDK_NAME, JDK_SHA)
    r8_job = executor.submit(download, R8_URL, TOOLS / 'r8-9.5.26.jar', R8_SHA)
    jdk_archive = jdk_job.result()
    r8_path = r8_job.result()

with zipfile.ZipFile(jdk_archive) as archive:
    for member in archive.infolist():
        resolved = (TOOLS / member.filename).resolve()
        if not resolved.is_relative_to(TOOLS.resolve()):
            raise RuntimeError('Archive path escaped toolchain directory')
    archive.extractall(TOOLS)
javac = list(TOOLS.glob('jdk-*/bin/javac.exe'))
if len(javac) != 1:
    raise RuntimeError('Cannot resolve the unique extracted JDK')
jdk = javac[0].parent.parent
def rel(path):
    # Paths relative to the project root keep the descriptor portable.
    return Path(path).resolve().relative_to(PROJECT).as_posix()


manifest = {
    'created_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
    'java': rel(jdk / 'bin/java.exe'), 'javac': rel(javac[0]), 'jar': rel(jdk / 'bin/jar.exe'),
    'jdk_home': rel(jdk), 'jdk_version': '17.0.20.1+1', 'r8_version': '9.5.26', 'r8_jar': rel(r8_path),
    'jdk_source': JDK_URL, 'jdk_sha256_source': JDK_URL + '.sha256.txt', 'jdk_sha256': JDK_SHA,
    'r8_source': R8_URL, 'r8_sha256_source': R8_URL + '.sha256', 'r8_sha256': R8_SHA,
    'selection': 'Official Temurin17 release metadata; stable numeric Google Maven R8 version, excluding alpha/dev releases.',
}
(ROOT / 'toolchain.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
print('READY ' + str(ROOT / 'toolchain.json'), flush=True)
