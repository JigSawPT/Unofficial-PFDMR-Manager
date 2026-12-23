"""Build only the read-only PackageManager helper, using the local toolchain."""
import json
import subprocess
import zipfile
from pathlib import Path
from installation_config import load_tool_manifest
from session import ROOT,HERE,NO_WINDOW

def build():
    sdk=load_tool_manifest(ROOT,'.tools/wifi-auto/sdk-manifest.json')
    jdk=load_tool_manifest(ROOT,'.tools/cpu-lease/toolchain.json')
    out=HERE/'build/inventory';out.mkdir(parents=True,exist_ok=True)
    def run(args):
        p=subprocess.run(list(map(str,args)),capture_output=True,text=True,creationflags=NO_WINDOW)
        if p.returncode:raise RuntimeError(p.stdout+p.stderr)
    run([jdk['javac'],'-source','8','-target','8','-cp',sdk['android_jar'],'-d',out,HERE/'AppInventory.java'])
    run([jdk['java'],'-cp',jdk['r8_jar'],'com.android.tools.r8.D8','--lib',sdk['android_jar'],
         '--min-api','28','--output',out,out/'AppInventory.class'])
    with zipfile.ZipFile(HERE/'build/app-inventory.jar','w',zipfile.ZIP_DEFLATED) as jar:
        jar.write(out/'classes.dex','classes.dex')
    print('Built read-only app inventory helper')

if __name__=='__main__':build()
