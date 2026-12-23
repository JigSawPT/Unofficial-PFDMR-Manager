"""Thin JSON adapter to the project's sole ADB connection resolver.

Import and construction are inert. No discovery policy lives here. One reply is reused for a few seconds inside this
process, because one start asks twice in a row (its probe, then its session) and each question costs about three seconds.
"""
import json
import os
from pathlib import Path
import subprocess
import time

ROOT=Path(__file__).resolve().parents[2]
NO_WINDOW=getattr(subprocess,'CREATE_NO_WINDOW',0)

RECENT_SECONDS=20
_recent={}
# 'USB' when the person chose USB in section 1 and started mirroring, or passed -Mode USB via pfdm.ps1:
# every connection of this process then goes through the cable.
# 'USB-PREFERRED' checks `adb devices` for the expected serial on USB and uses USB if connected, else Wi-Fi.
def _env_mode():
    raw = os.environ.get('PFDM_CONNECTION', '').strip().upper()
    if raw in ('USB', 'USB-PREFERRED'):
        return raw
    return 'WiFi'

MODE = _env_mode()


def _usb_serial_ready(serial):
    adb_candidates = (
        ROOT / '.tools/portable/android/platform-tools/adb.exe',
        ROOT / '.tools/android/platform-tools/adb.exe',
    )
    adb = next((str(p) for p in adb_candidates if p.is_file()), 'adb')
    try:
        res = subprocess.run([adb, 'devices'], capture_output=True, text=True, encoding='utf-8-sig',
                             errors='replace', timeout=10, creationflags=NO_WINDOW)
    except Exception:
        return False
    if res.returncode:
        return False
    for line in (res.stdout or '').splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] == serial and parts[1] == 'device':
            return True
    return False


def _wifi_wait():
    """Seconds the shared resolver may look for the headset on Wi-Fi (1 to 45); None keeps its own 42."""
    try:value=int(os.environ.get('PFDM_WIFI_WAIT_SECONDS','').strip())
    except ValueError:return None
    return value if 1<=value<=45 else None


def resolve(serial,preferred_endpoint=None,*,write_cache=True):
    effective_mode = 'USB' if (MODE == 'USB' or (MODE == 'USB-PREFERRED' and _usb_serial_ready(serial))) else 'WiFi'
    hit=_recent.get((serial,effective_mode))
    if hit and time.monotonic()-hit[0]<RECENT_SECONDS and preferred_endpoint in (None,hit[1].get('endpoint')):return dict(hit[1])
    ps=os.path.join(os.environ.get('SystemRoot',r'C:\Windows'),'System32','WindowsPowerShell','v1.0','powershell.exe')
    args=[ps,'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
          '-File',str(ROOT/'.tools/Resolve-HeadsetConnection.ps1'),'-ExpectedSerial',serial]
    if preferred_endpoint:args+=['-PreferredEndpoint',preferred_endpoint]
    if not write_cache:args+=['-NoCacheWrite']
    if effective_mode=='USB':args+=['-ConnectionMode','USB']
    wait=_wifi_wait()
    if wait and effective_mode!='USB':args+=['-WifiWaitSeconds',str(wait)]
    try:
        result=subprocess.run(args,capture_output=True,text=True,encoding='utf-8-sig',
                              errors='replace',timeout=55,creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Wi-Fi discovery timed out. Accept debugging on the headset, or connect a USB data cable once and authorize this PC.') from exc
    try:reply=json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError('The shared connection layer failed: '+(result.stderr or result.stdout).strip()) from exc
    if result.returncode or not reply.get('success'):
        raise RuntimeError(reply.get('error','The shared connection layer did not confirm the headset connection.'))
    if reply.get('serial')!=serial or not isinstance(reply.get('endpoint'),str) or not reply['endpoint']:
        raise RuntimeError('Invalid reply from the shared connection layer.')
    _recent[(serial,effective_mode)]=(time.monotonic(),dict(reply))
    return reply


def _normalize_transport_kind(kind):
    if not isinstance(kind, str):
        return None
    low = kind.strip().lower()
    if low == 'usb':
        return 'USB'
    if low in ('wifi', 'wi-fi'):
        return 'WiFi'
    return None


def resolved_connection_mode(session=None, *, base_env=None, serial=None):
    """Return the concrete 'USB' or 'WiFi' transport mode to propagate to Mouse/owner.py.

    headset-runtime.py (hash-pinned) only recognizes literal PFDM_CONNECTION=USB and otherwise
    falls back to WiFi. Propagating the resolved mode ensures owner.py uses the exact same link
    the parent Session already resolved when launched under PFDM_CONNECTION=USB-PREFERRED.
    """
    if session is not None:
        info = (getattr(session, 'report', None) or {}).get('transport')
        if isinstance(info, dict):
            normalized = _normalize_transport_kind(info.get('kind'))
            if normalized is not None:
                return normalized
    source_env = os.environ if base_env is None else base_env
    raw = str(source_env.get('PFDM_CONNECTION', '') or '').strip().upper()
    if not raw and base_env is None and MODE in ('USB', 'USB-PREFERRED'):
        raw = MODE
    if raw == 'USB':
        return 'USB'
    if raw == 'USB-PREFERRED':
        if session is not None:
            ep = getattr(session, 'endpoint', None)
            ser = getattr(session, 'serial', None)
            if ep and ser:
                if ep == ser:
                    return 'USB'
                if ':' in str(ep) or '_adb-tls-' in str(ep):
                    return 'WiFi'
        target_serial = serial or (getattr(session, 'serial', None) if session is not None else None)
        if not target_serial:
            try:
                from installation_config import load as load_installation_config
                target_serial = load_installation_config(ROOT).get('HeadsetSerial')
            except Exception:
                target_serial = None
        return 'USB' if (target_serial and _usb_serial_ready(target_serial)) else 'WiFi'
    return None


def owner_env(session=None, *, base_env=None, serial=None):
    """Build a child-process environment for Mouse/owner.py with resolved PFDM_CONNECTION."""
    env = dict(os.environ if base_env is None else base_env)
    mode = resolved_connection_mode(session, base_env=base_env, serial=serial)
    if mode in ('USB', 'WiFi'):
        env['PFDM_CONNECTION'] = mode
    return env
