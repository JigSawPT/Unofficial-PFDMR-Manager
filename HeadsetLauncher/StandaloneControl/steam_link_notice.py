"""Once-per-launcher/headset-boot version hint, using the existing read heartbeat.

This module neither connects nor owns the headset. The caller supplies its fresh
identity and existing Session. Only the explicit update action verifies signers
and copies the installed APK; this background hint reads versions alone.
"""
import json
import re
from pathlib import Path

from apk_install import steam_link_source, steam_link_version_status


def _save(path, key, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps({'key': key, 'result': result}, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def check(s, identity, launcher_session, cache_path):
    """Cache success or a quiet failure before another version query is possible."""
    if not re.fullmatch(r'[0-9a-f]{32}', launcher_session):
        raise ValueError('Invalid launcher session token.')
    key = {name: identity[name] for name in ('serial', 'boot')}
    key['launcher_session'] = launcher_session
    cache_path = Path(cache_path)
    try:
        cached = json.loads(cache_path.read_text(encoding='utf-8'))
        if cached.get('key') == key:
            return cached['result']
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    # Claim this one attempt before reading tools or the device. An interrupted
    # heartbeat remains quiet and cannot accidentally repeat the comparison.
    _save(cache_path, key, {'key': key, 'state': 'unavailable', 'update_available': False})
    try:
        source = steam_link_source()
        # With no installed SteamVR/APK, do not load SDK tools or read the headset.
        result = steam_link_version_status(s, source=source)
    except Exception as exc:
        result = {'state': 'unavailable', 'error': str(exc)}
    result.update(key=key, update_available=result['state'] == 'update_available')
    _save(cache_path, key, result)
    return result
