"""Private installation identity. Reading configuration never contacts a device."""
import json
import os
from pathlib import Path
import re
import sys


class InstallationConfigError(RuntimeError):
    pass


def load(root):
    path = Path(root) / 'local/config.json'
    # A test run must never reach the real headset. Under a test runner (unittest imported; no module of the Manager
    # imports it) the config of a real checkout (the main folder or a git worktree: it has .git) is refused, present
    # or not. Tests give their own folder (a copied tree has no .git) or mock this function.
    # PFDM_TESTS_MAY_USE_HEADSET=1 is for a live test someone runs on purpose, with the reservation held.
    if ('unittest' in sys.modules and os.environ.get('PFDM_TESTS_MAY_USE_HEADSET') != '1'
            and (Path(root) / '.git').exists()):
        raise InstallationConfigError('Tests do not read the headset setup of this installation (local/config.json). '
                                      'Give the test its own folder, or mock installation_config.load.')
    try:
        values = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError as exc:
        raise InstallationConfigError(
            # No PowerShell command here: the Setup guide makes the setup.
            'Headset setup is missing: no headset is set up on this PC yet. Press the "Setup guide" button in the Manager window '
            'to connect one.') from exc
    except (OSError, ValueError) as exc:
        raise InstallationConfigError('Cannot read local/config.json. Correct the installation configuration.') from exc
    if not isinstance(values, dict) or type(values.get('SchemaVersion')) is not int or values['SchemaVersion'] != 1:
        raise InstallationConfigError('local/config.json requires SchemaVersion 1.')
    serial = values.get('HeadsetSerial')
    if not isinstance(serial, str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', serial):
        raise InstallationConfigError('HeadsetSerial must be the authorized headset serial, without spaces or an endpoint.')
    return values


def load_tool_manifest(root, relative):
    """Read a local SDK/JDK descriptor such as .tools/cpu-lease/toolchain.json.

    Paths in it are stored relative to the project root ('.tools/...') so the
    descriptor is portable; they are returned as absolute paths under root.
    Absolute paths written by older setups are returned unchanged.
    """
    root = Path(root)

    def resolve(value):
        if isinstance(value, dict):
            return {key: resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolve(item) for item in value]
        if isinstance(value, str) and value.startswith('.tools/'):
            return str(root / value)
        return value
    return resolve(json.loads((root / relative).read_text(encoding='utf-8')))
