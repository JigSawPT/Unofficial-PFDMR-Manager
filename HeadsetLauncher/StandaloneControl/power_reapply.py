"""Apply the last power mode again after a headset restart, only when the user switched that on. Importing is inert.

The CPU and GPU limits of a power mode do not survive a headset restart: the headset comes back in Default.
By default nothing is applied again. The option "Reapply the power mode
after the headset restarts" in Headset options turns it on. Then, while the Manager is open, the launcher's
existing one-minute headset reading (headset_battery.py) asks `due` whether the boot changed since the mode
was applied; when it did, the launcher runs `--action run` once:

- the mode is the last one the user applied through the Manager: a Headset options mode or a custom profile
  (energy_profile.py) or the values of Advanced settings (advanced_cli.py);
- only for a restart seen while the Manager is open: the launcher takes the first boot it reads in a run as
  the starting point, and ticking the option marks the boot the launcher last read as handled;
- once per boot: the boot is marked as handled before the apply, so a failed apply is reported once and never
  repeated in a loop; the next attempt is after the next headset restart. The launcher also remembers each
  boot it tried in this run;
- a headset in use by another session, or one the power owner's battery guard would refuse (no external
  power, battery too low, temperature out of range: .tools/headset-control.py battery_guard) is left alone and
  the apply waits; the boot is not marked, so it is applied once the headset is free and charged enough;
- a headset that cannot be identified, or a firmware the session layer refuses, is skipped silently;
- the apply is the same one the windows use, with its owner and battery guard, so the headset wakes up and
  Home may restart.

Command line (used by the launcher):
    python power_reapply.py --action status
    python power_reapply.py --action set --enabled 1 [--serial SERIAL --boot BOOT]
    python power_reapply.py --action run
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / 'state' / 'power-mode-reapply.json'
NAMES = {'default': 'Default', 'eco': 'Eco', 'ultra_eco': 'Ultra eco'}
# The apply refuses a headset another session holds with one of these (older and newer wording).
IN_USE = ('reserved by another session', 'in use by another session')


def load(path=STATE):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {'schema': 1, 'enabled': data.get('enabled') is True,
            # True once the user chose, in the launcher's question or with the option in Headset options.
            'asked': data.get('asked') is True or data.get('enabled') is True,
            'last': data.get('last') if isinstance(data.get('last'), dict) else None,
            'handled': data.get('handled') if isinstance(data.get('handled'), dict) else None}


def save(data, path=STATE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def set_enabled(value, path=STATE, current=None):
    """Save the option. `current` is the headset and boot the launcher read last: switching the option on
    marks it as handled, so only a later restart applies the mode again."""
    data = load(path)
    data['enabled'] = bool(value)
    data['asked'] = True
    if value and current and current.get('serial') and current.get('boot') and not _applied_since(data, current):
        data['handled'] = {'serial': str(current['serial']), 'boot': str(current['boot'])}
    save(data, path)
    return data


def _applied_since(data, current):
    """The mode was applied on a later start of this headset than the one the window knew: that start is already handled."""
    last, handled = data.get('last') or {}, data.get('handled') or {}
    boots = [str(one.get('boot') or '') for one in (last, handled, current)]
    return (last.get('serial') == handled.get('serial') == str(current['serial']) and all(boot.isdecimal() for boot in boots)
            and boots[0] == boots[1] and int(boots[0]) > int(boots[2]))


def custom_limits_on(identity, path=STATE):
    """The last thing applied on this headset since it started was the person's own limits, not a named mode."""
    last = load(path).get('last') or {}
    return (last.get('serial') == str(identity.get('serial')) and last.get('boot') == str(identity.get('boot'))
            and ('values' in last or 'custom' in last) and last.get('scope') in (None, 'all', 'performance'))


def remember(identity, *, profile=None, values=None, custom=None, scope=None, path=STATE):
    """Record the mode the user just applied through the Manager, on this headset and boot."""
    from datetime import datetime, timezone
    if [profile, values, custom].count(None) != 2:
        raise ValueError('Remember one of a named profile, Advanced settings values or a custom profile.')
    if profile is not None and profile not in NAMES:
        raise ValueError('Unknown power mode: ' + str(profile))
    data = load(path)
    here = {'serial': str(identity['serial']), 'boot': str(identity['boot'])}
    mode = {'profile': profile} if profile is not None else {'values': values} if values is not None else {'custom': str(custom)}
    if scope is not None:
        mode['scope'] = str(scope)
    data['last'] = dict(here, utc=datetime.now(timezone.utc).isoformat(), **mode)
    data['handled'] = here
    save(data, path)
    return data


def supported(identity):
    """False for a firmware the session layer refuses; nothing is ever flagged or applied there."""
    from session import SUPPORTED_FIRMWARES
    return identity.get('firmware') in SUPPORTED_FIRMWARES


def decide(data, identity):
    """'off', 'unsupported', 'nothing' (no mode to apply again), 'done' (this boot was handled) or 'apply'."""
    if not data.get('enabled'):
        return 'off'
    if not supported(identity):
        return 'unsupported'
    last = data.get('last')
    if not last or str(identity.get('serial')) != last.get('serial'):
        return 'nothing'
    if last.get('profile') == 'default':
        return 'nothing'        # the headset comes back in Default by itself
    handled = data.get('handled') or {}
    if handled.get('serial') == str(identity.get('serial')) and handled.get('boot') == str(identity.get('boot')):
        return 'done'
    return 'apply'


def question(data, identity):
    """The mode to ask about, or None. The first time a headset restart would leave a mode unapplied, the launcher
    asks whether to apply modes again after restarts; the answer is saved with
    `set`, so it is asked once. Nothing is asked for Default, another headset, an untested firmware or the boot
    the mode was applied on."""
    if data.get('enabled') or data.get('asked'):
        return None
    return mode_name(data['last']) if decide(dict(data, enabled=True), identity) == 'apply' else None


def due(data, identity, battery):
    """True only when `run` would apply now: the option is on, the boot changed, and the guard would allow it.
    `battery` returns the `dumpsys battery` reply; it is called only when a reapply is pending."""
    from headset_battery import guard_refusal
    return decide(data, identity) == 'apply' and guard_refusal(battery()) is None


def mode_name(last):
    if 'values' in last:
        return 'Your custom limits'
    if 'custom' in last:
        return 'The custom power mode'
    return 'Power mode ' + NAMES.get(last.get('profile'), str(last.get('profile')))


def _apply_values(session, values, scope='all'):
    import advanced_cli
    result = advanced_cli.apply(session, values, scope=scope)
    if not result.get('confirmed'):
        raise RuntimeError('reading the values back did not confirm them.')
    return result


def _apply_profile(name, custom=None):
    import energy_profile
    if custom is None:
        return energy_profile.apply(name)
    energy_profile.PROFILES['custom'] = energy_profile.custom_profile(custom)
    try:
        return energy_profile.apply('custom')
    finally:
        energy_profile.PROFILES.pop('custom', None)


def _refusal(session):
    """Why the apply must wait now (in use, or the power owner's battery guard), or None."""
    from headset_battery import guard_refusal
    from session import headset_reserved
    if headset_reserved(session):  # here or in another checkout of this repository
        return 'in use'
    return guard_refusal(session.shell('dumpsys', 'battery'))


def run(session, *, path=STATE, apply_profile=_apply_profile, apply_values=_apply_values):
    """Apply the last mode once for this boot. Returns {'action', 'message'}; never retries by itself.

    'deferred': in use or refused by the battery guard; the boot is not marked and the launcher may ask again.
    'skipped': the headset could not be identified (or its firmware is refused); nothing is shown or marked.
    """
    from session import headset_reserved
    if headset_reserved(session):  # here or in another checkout of this repository
        return {'action': 'deferred', 'message': None}
    try:
        identity = session.identity()
    except Exception:
        return {'action': 'skipped', 'message': None}
    data = load(path)
    choice = decide(data, identity)
    if choice == 'unsupported':
        return {'action': 'skipped', 'message': None}
    if choice != 'apply':
        return {'action': choice, 'message': None}
    try:
        if _refusal(session):
            return {'action': 'deferred', 'message': None}
    except Exception:
        return {'action': 'skipped', 'message': None}
    last, before = data['last'], data.get('handled')
    data['handled'] = {'serial': str(identity['serial']), 'boot': str(identity['boot'])}
    save(data, path)
    name = mode_name(last)
    verb = 'were' if 'values' in last else 'was'
    where = ('Apply them again in Headset settings › Power & Performance.' if 'values' in last else
             'Apply it again.' if 'custom' in last else 'Choose it again in Headset settings › Power & Performance.')
    try:
        if 'values' in last:
            apply_values(session, last['values'], **({'scope': last['scope']} if last.get('scope') else {}))
        elif 'custom' in last:
            apply_profile('custom', last['custom'])
        else:
            apply_profile(last['profile'])
    except Exception as exc:
        text = ' '.join(str(exc).split())[:240]
        try:
            waiting = any(words in text for words in IN_USE) or _refusal(session) is not None
        except Exception:
            waiting = False
        if waiting:
            # A session took the headset, or the guard refused it, between the check and the apply:
            # wait for it, do not drop the boot.
            data['handled'] = before
            save(data, path)
            return {'action': 'deferred', 'message': None}
        return {'action': 'failed',
                'message': 'The headset restarted. ' + name + ' ' + verb + ' not applied again: ' + text.rstrip('.') + '. ' + where}
    return {'action': 'applied', 'message': name + ' applied again after the headset restarted.'}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', required=True, choices=['status', 'set', 'run'])
    parser.add_argument('--enabled', choices=['0', '1'])
    parser.add_argument('--serial', help='With set: the headset the launcher read last.')
    parser.add_argument('--boot', help='With set: the boot the launcher read last.')
    args = parser.parse_args(argv)
    try:
        if args.action == 'set':
            if args.enabled is None:
                raise ValueError('set needs --enabled 0 or 1.')
            data = set_enabled(args.enabled == '1', current={'serial': args.serial, 'boot': args.boot})
            result = {'enabled': data['enabled']}
        elif args.action == 'status':
            data = load()
            result = {'enabled': data['enabled'], 'asked': data['asked'], 'last': data['last']}
        else:
            from session import Session
            result = run(Session('home', bridge=False))
        print(json.dumps({'success': True, 'result': result}))
        return 0
    except Exception as exc:
        print(json.dumps({'success': False, 'error': str(exc)[:600]}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
