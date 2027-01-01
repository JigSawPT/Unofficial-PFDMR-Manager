"""What Steam Link needs on this PC and in the headset, one line each, for a person who sees "Host not responding, error 450".

The setup guide and PC VR Direct show it (SteamLinkCheck.cs). --action check only reads. --action fix makes what is missing
and can be made from here: the Windows Firewall permission for SteamVR and the closed second route (udp_rule.py; Windows asks
once), and the permissions Steam Link asks for inside the headset (steamlink_guard.py). A no given to Windows before does not
count here: the person has just pressed the button. A fix switched off in Manager functions and fixes stays off and is named.

    python steamlink_check.py --action check
    python steamlink_check.py --action fix      (Windows asks with UAC)
"""
import argparse
import datetime
import json
from pathlib import Path
import platform
import re
import sys

import firewall_offer
import udp_rule

ROOT = Path(__file__).resolve().parents[2]
STEAM_LINK = firewall_offer.STEAM_LINK
# ok: ready. missing: the Fix button makes it. problem: the person has to do it. note: good to know, nothing wrong by itself.
OK, MISSING, PROBLEM, NOTE = 'ok', 'missing', 'problem', 'note'
FIREWALL, ROUTE, PERMISSIONS = 'firewall', 'route', 'permissions'
SWITCHED_OFF = ' is switched off in Manager functions and fixes.'
IN_USE = 'The headset is in use by a session of the Manager. Stop it, then check again.'
OTHER_FIREWALLS = ('Get-CimInstance -Namespace root/SecurityCenter2 -ClassName FirewallProduct -ErrorAction Stop | '
                   'ForEach-Object { [string]$_.productState + "|" + $_.displayName }')


def item(name, state, text):
    return {'id': name, 'state': state, 'text': text}


def manager_version(root=ROOT):
    """The newest version in the list of versions that comes with the Manager."""
    try:
        found = re.search(r'(?m)^\*\*(\d+(?:\.\d+)+)\*\*', (Path(root) / 'CHANGELOG.md').read_text(encoding='utf-8'))
    except OSError:
        return 'unknown'
    return found[1] if found else 'unknown'


def other_firewalls(run):
    """Names of other programs' firewalls that are on. Windows Firewall rules do not reach them."""
    code, output = run(OTHER_FIREWALLS)
    names = []
    for line in (output or '').splitlines() if code == 0 else []:
        state, _, name = line.strip().partition('|')
        # The second byte of productState is 0x10 or 0x11 while the product is on.
        if state.isdigit() and name and (int(state) >> 8) & 0xF0 == 0x10 and not re.match(r'(?i)(microsoft|windows)\b', name):
            names.append(name.strip()[:60])
    return sorted(set(names))


def same_network(headset_ip, run):
    """False when this PC reaches the headset only through a router or a VPN; None when Windows did not say."""
    code, output = run('(Find-NetRoute -RemoteIPAddress ' + headset_ip + ' | Where-Object { $_.NextHop } | Select-Object -First 1).NextHop')
    hop = (output or '').strip()
    return hop in ('0.0.0.0', '::') if code == 0 and re.fullmatch(r'[0-9a-fA-F.:]{2,45}', hop) else None


def on_cable(addresses):
    """Whether the headset has an address on a network cable adapter (eth0, usb0)."""
    return re.search(r'(?m)^\d+:\s+(?:eth|usb|en[opsx])\w*\s+inet\s', addresses or '') is not None


def steam_link_version(dump):
    code, name = re.search(r'versionCode=(\d+)', dump or ''), re.search(r'versionName=([^\s]+)', dump or '')
    return (name[1] + (' (' + code[1] + ')' if code else '')) if name else None


def _rule(name, plan, on, ready, missing, label):
    if not on:
        return item(name, NOTE, label + SWITCHED_OFF)
    done = str(plan.get('done', {}).get('state', ''))
    if plan.get('action') in ('make', 'update'):
        return item(name, MISSING, missing)
    if done == 'declined before':
        return item(name, MISSING, missing)
    if done == 'blocked':
        return item(name, PROBLEM, udp_rule.BLOCK_TEXT)
    if done in ('in place', 'not needed'):
        return item(name, OK, ready)
    return item(name, NOTE, label + ' could not be read. Check again in a moment.')


def plans(session, run, chosen):
    """(udp plan, ipv6 plan) by udp_rule's own test, an update for a new address included; None when an address is not known."""
    udp_on, ipv6_on = chosen
    headset_ip = udp_rule.headset_address(session.shell, getattr(session, 'endpoint', None))
    pc_ip = udp_rule.pc_address(headset_ip, run) if headset_ip else None
    if not pc_ip:
        return None
    skip = {'done': {'state': 'left'}}
    udp = udp_rule._plan_udp_ensure(udp_rule.vrserver_path(), headset_ip, pc_ip, run, None) if udp_on else skip
    ipv6 = skip
    if ipv6_on:
        address, has_ipv6 = udp_rule.headset_ipv6_address(headset_ip, shell=session.shell, run=run)
        ipv6 = udp_rule._plan_ipv6_ensure(address, has_ipv6, run, None)
    return udp, ipv6


def _answers_wanted():
    import workarounds
    saved = workarounds.choices() or {}
    return bool(saved.get('steamlink_answer_permissions', workarounds.BY_NAME['steamlink_answer_permissions'].default))


def check(run=udp_rule.powershell, headset=firewall_offer._headset):
    """{'items': [...], 'fixable': bool, 'summary': text to paste}. Changes nothing on this PC or in the headset."""
    items, facts = [], {}
    steamvr = udp_rule.vrserver_path()
    items.append(item('steamvr', OK, 'SteamVR is installed on this PC.') if steamvr else
                 item('steamvr', PROBLEM, 'SteamVR was not found on this PC. Install it from Steam and open it once.'))
    session = None
    try:
        session = headset()
        if session is None:
            items.append(item('headset', PROBLEM, IN_USE))
    except Exception:
        items.append(item('headset', PROBLEM, 'The headset did not answer. Wake it up, check that it is on the same Wi-Fi, then check again.'))
    if session is not None:
        items.append(item('headset', OK, 'The headset answers.'))
        facts['firmware'] = getattr(session, 'firmware', None)
        dump = session.shell('dumpsys', 'package', STEAM_LINK, timeout=8, check=False) or ''
        facts['steam_link'] = steam_link_version(dump)
        headset_ip = udp_rule.headset_address(session.shell, getattr(session, 'endpoint', None))
        if not facts['steam_link']:
            items.append(item('steam_link', PROBLEM, 'Steam Link is not on the headset. Press the "Update Steam Link" button in the main window to install it.'))
        else:
            items.append(item('steam_link', OK, 'Steam Link is on the headset.'))
            import steamlink_guard
            if not _answers_wanted():
                items.append(item(PERMISSIONS, NOTE, "Answering Steam Link's questions" + SWITCHED_OFF))
            elif steamlink_guard.unanswered(dump):
                items.append(item(PERMISSIONS, MISSING, 'Steam Link still has to ask for permissions in the headset, where it can get stuck.'))
            else:
                items.append(item(PERMISSIONS, OK, 'Steam Link has the permissions it asks for.'))
        if headset_ip and same_network(headset_ip, run) is False:
            items.append(item('network', PROBLEM, 'This PC and the headset are on different networks. Connect both to the same router, and switch off a VPN.'))
        if steamvr:
            chosen = firewall_offer._wanted()
            planned = plans(session, run, chosen) if chosen is not None else None
            if planned is None:
                items.append(item(FIREWALL, NOTE, 'Windows Firewall could not be read. Check again in a moment.'))
            else:
                items.append(_rule(FIREWALL, planned[0], chosen[0], "Windows Firewall lets Steam Link's picture through.",
                                   "Windows Firewall can block Steam Link's picture (error 450).", 'The firewall permission for Steam Link'))
                items.append(_rule(ROUTE, planned[1], chosen[1], 'Steam finds the headset only by the route that brings a picture.',
                                   'Steam can find the headset by a second route that brings no picture (error 450).', 'Closing the second route'))
        facts['cable'] = on_cable(session.shell('ip', '-4', '-o', 'addr', 'show', check=False))
        if facts['cable']:
            items.append(item('cable', NOTE, 'The headset uses a network cable. The firewall permission covers its Wi-Fi only: if error 450 shows, try without the cable.'))
    names = other_firewalls(run)
    if names:
        items.append(item('other_firewall', NOTE, ', '.join(names) + ' has its own firewall, which the Manager cannot change. If error 450 stays, allow SteamVR (vrserver.exe) there.'))
    return {'items': items, 'fixable': any(each['state'] == MISSING for each in items), 'summary': summary(items, facts)}


def summary(items, facts, today=None, version=None):
    """A few lines to paste in a message. English, for whoever helps; no address, serial number or name of this PC."""
    marks = {OK: '[ok]', MISSING: '[missing]', PROBLEM: '[problem]', NOTE: '[note]'}
    known = ['Windows ' + platform.version(), 'headset ' + str(facts.get('firmware') or 'not read'),
             'Steam Link ' + str(facts.get('steam_link') or 'not read')]
    return '\n'.join(['Unofficial PFDMR Manager ' + (version or manager_version()) + ' - Steam Link check, '
                      + (today or datetime.date.today()).isoformat(), ' | '.join(known)]
                     + [marks[each['state']] + ' ' + each['text'] for each in items])


def fix(run=udp_rule.powershell, headset=firewall_offer._headset):
    """Make what check() calls missing, then check again. 'said' tells what Windows or the headset answered, when not all was made."""
    session = headset()
    if session is None:
        return dict(check(run, headset), said=IN_USE)
    said = None
    chosen = firewall_offer._wanted()
    if chosen is not None and udp_rule.vrserver_path():
        # A no given earlier is forgotten: pressing the button asks again.
        for path in (udp_rule._asked_path(), udp_rule._ipv6_asked_path()):
            if udp_rule._read_state(path).get('answer') == udp_rule.UAC_DECLINED:
                udp_rule._forget(path)
        planned = plans(session, run, chosen)
        if planned is not None and any('script' in plan for plan in planned):
            states = [str(result.get('state')) for plan, result in
                      zip(planned, udp_rule._execute_plans(*planned, run=run, forget_declined=True)) if 'script' in plan]
            if udp_rule.UAC_DECLINED in states:
                said = 'Windows was not allowed to change its firewall, so nothing was changed there.'
            elif any(state.startswith('failed') for state in states):
                said = 'Windows Firewall could not be changed. Try again, or restart this PC first.'
    if _answers_wanted():
        import steamlink_guard
        steamlink_guard.answer_permissions(session.shell)
    return dict(check(run, headset), said=said)


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', required=True, choices=('check', 'fix'))
    args = parser.parse_args(argv)
    try:
        result = fix() if args.action == 'fix' else check()
    except Exception as error:
        print(json.dumps({'success': False, 'error': str(error)[:300]}, ensure_ascii=False))
        return 1
    print(json.dumps({'success': True, 'result': result}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
