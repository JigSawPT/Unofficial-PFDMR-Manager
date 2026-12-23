"""Where Steam and SteamVR are on this PC; importing is inert.

Steam is found from the registry (HKCU\\Software\\Valve\\Steam SteamPath, then HKLM\\SOFTWARE\\WOW6432Node\\Valve\\Steam
InstallPath) and SteamVR from the Steam libraries listed in steamapps/libraryfolders.vdf (SteamVR is app 250820 and may
sit in another library than Steam itself). The old fixed folder is only the last answer.
The C# twin is Pcvr/SteamLocation.cs; keep the two in step.
"""
import json
import os
import re
from pathlib import Path

FALLBACK = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Steam'
STEAMVR_APP = '250820'


def _registry(hive_name, subkey, value):
    try:
        import winreg
        hive = getattr(winreg, hive_name)
        with winreg.OpenKey(hive, subkey) as key:
            text = winreg.QueryValueEx(key, value)[0]
        return text if isinstance(text, str) and text.strip() else None
    except (ImportError, OSError, ValueError):
        return None


def steam_roots(registry=None):
    """Steam folders that exist, best first: the registry's two answers, then the old fixed folder. `registry` is
    a function (hive, subkey, value) -> text or None; tests give a fake one."""
    read = registry or _registry
    candidates = [read('HKEY_CURRENT_USER', r'Software\Valve\Steam', 'SteamPath'),
                  read('HKEY_LOCAL_MACHINE', r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath')]
    found = []
    for text in candidates:
        if text:
            path = Path(text.replace('/', '\\') if os.name == 'nt' else text)
            if path.is_absolute() and path.is_dir() and path not in found:
                found.append(path)
    if FALLBACK not in found and FALLBACK.is_dir():
        found.append(FALLBACK)
    return found


def steam_root(registry=None):
    """The Steam folder: the registry's, else the old fixed one (even when it does not exist)."""
    roots = steam_roots(registry)
    return roots[0] if roots else FALLBACK


def libraries(root):
    """The Steam folder itself plus every library named in its steamapps/libraryfolders.vdf (that exist)."""
    found = [Path(root)]
    try:
        text = (Path(root) / 'steamapps' / 'libraryfolders.vdf').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return found
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        path = Path(match.group(1).replace('\\\\', '\\'))
        if path.is_absolute() and path.is_dir() and path not in found:
            found.append(path)
    return found


def steamvr_folder(registry=None):
    """The SteamVR folder: the library holding app 250820's manifest or folder, else the one under Steam itself."""
    roots = steam_roots(registry) or [FALLBACK]
    for root in roots:
        for library in libraries(root):
            if (library / 'steamapps' / 'common' / 'SteamVR').is_dir():
                return library / 'steamapps' / 'common' / 'SteamVR'
    return roots[0] / 'steamapps' / 'common' / 'SteamVR'


def runtimes(paths_file=None):
    """The SteamVR folders to try: the ones SteamVR recorded in openvrpaths.vrpath, then, when that record is this
    PC's own, the folder found through Steam. SteamVR writes the record the first time it runs, so a PC where it was
    only installed has none yet."""
    record = Path(paths_file) if paths_file else Path(os.environ.get('LOCALAPPDATA', '')) / 'openvr/openvrpaths.vrpath'
    try:
        data = json.loads(record.read_text(encoding='utf-8'))
        found = data.get('runtime', []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        found = []
    found = [item for item in found if isinstance(item, str) and item.strip()] if isinstance(found, list) else []
    return found if paths_file else found + [str(steamvr_folder())]


def vrsettings(registry=None):
    """Steam's own copy of the SteamVR settings file."""
    return steam_root(registry) / 'config' / 'steamvr.vrsettings'
