"""Finite read-only check of the headset state through the cached Wi-Fi endpoint (no discovery, no cache write).

Confirms the cleanup of a session whose identity and connection are already known: serial, firmware, boot count,
tracking setting, sensor, physical panel power, and whether listed packages are still running. Prints one JSON line
and exits non-zero if the cached endpoint does not answer as the expected headset. A full discovery hung once, while a readback on the known endpoint took ~1 s.
Usage: python .tools/headset-readback.py [--endpoint IP:PORT] [--boot N] [--package VirtualDesktop.Android ...]
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--endpoint', help='default: Endpoint from .tools/headset-wifi.json')
    parser.add_argument('--boot', help='expected boot count; a different one fails the check')
    parser.add_argument('--package', action='append', default=[], help='package that must not be running')
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('headset_runtime', ROOT / '.tools' / 'headset-runtime.py')
    helper = importlib.util.module_from_spec(spec); spec.loader.exec_module(helper)
    endpoint = args.endpoint or json.loads((ROOT / '.tools' / 'headset-wifi.json').read_text(encoding='utf-8-sig'))['Endpoint']
    device = helper.Device(endpoint, helper.EXPECTED_FIRMWARE)
    if args.boot:
        device.expected_boot = args.boot
    result = {'endpoint': endpoint}
    try:
        device.assert_identity()  # no reconnect: a known endpoint answers or the check fails
        physical = device.shell('dumpsys', 'SurfaceFlinger', '--displays', timeout=5)
        powers = [line.split('=', 1)[1].strip() for line in physical.splitlines() if line.strip().startswith('powerMode=')]
        result.update(serial=helper.EXPECTED_SERIAL, firmware=device.expected_firmware, boot=device.expected_boot,
                      tracking=device.setting('system', 'vr_tracking_enabled'), sensor=device.read_sensor(),
                      hands=device.setting('system', 'xr_tracking_hand_enabled'),
                      physical_power=powers[0] if powers else None,
                      running={p: bool(device.shell(f'pidof {p} || true', timeout=5)) for p in args.package})
        result['ok'] = True
    except Exception as error:  # identity, boot or transport: report and fail, never guess
        result.update(
            ok=False,
            error=repr(error),
            hint='The cached Wi-Fi endpoint may be stale after a reconnect or reboot. Pass --endpoint HOST:PORT or run: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 status',
        )
    print(json.dumps(result))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
