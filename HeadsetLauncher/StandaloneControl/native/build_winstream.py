"""Build build/pfdm-winstream.jar from native/WinStream.java (javac against android.jar, then d8).

Needs a JDK (javac/java on PATH, or JAVA_HOME), .tools/dl-r8/r8-8.13.25.jar and .tools/wifi-auto/sdk/platforms/android-34/android.jar."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ANDROID_JAR = ROOT / '.tools/wifi-auto/sdk/platforms/android-34/android.jar'
R8 = ROOT / '.tools/dl-r8/r8-8.13.25.jar'
OUT = HERE.parent / 'build/pfdm-winstream.jar'


def tool(name):
    home = os.environ.get('JAVA_HOME')
    if home and (Path(home) / 'bin' / (name + '.exe')).exists():
        return str(Path(home) / 'bin' / (name + '.exe'))
    found = shutil.which(name)
    if not found:
        sys.exit(name + ' not found: set JAVA_HOME to a JDK.')
    return found


def main():
    with tempfile.TemporaryDirectory() as work:
        subprocess.run([tool('javac'), '-source', '11', '-target', '11', '-nowarn', '-cp', str(ANDROID_JAR), '-d', work,
                        str(HERE / 'WinStream.java')], check=True)
        classes = [str(p) for p in Path(work).rglob('*.class')]
        subprocess.run([tool('java'), '-cp', str(R8), 'com.android.tools.r8.D8', '--release', '--min-api', '29',
                        '--lib', str(ANDROID_JAR), '--output', str(OUT)] + classes, check=True)
    print('BUILT', OUT, OUT.stat().st_size, 'bytes')


if __name__ == '__main__':
    main()
