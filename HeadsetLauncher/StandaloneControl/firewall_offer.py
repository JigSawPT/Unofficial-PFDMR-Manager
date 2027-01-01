"""Whether this PC still misses the Windows permission Steam Link needs (udp_rule.py), so the main window can ask once.

PC VR Direct asks for it at Connect. A person who opens Steam Link in the headset instead never got it, and saw "Host not
responding, error 450" with nothing to say why. The main window runs --action check after the headset answered: it only
reads, and says 'offer' only when a rule is missing and was never asked for, made or found unnecessary on this PC. The
answer is kept (ASKED_FILE), so the question comes once. A no here, or at Windows' own question, stops nothing: PC VR Direct
still asks at its next Connect. An address that changed later is also left to PC VR Direct, as before.

    python firewall_offer.py --action check
    python firewall_offer.py --action allow      (Windows asks with UAC)
    python firewall_offer.py --action later
"""
import argparse
import json
import sys

import udp_rule

ASKED_FILE = 'steamlink-permission-asked.json'
TOLD_FILE = 'steamlink-block-told.json'
# The same question once more, for who has the rules of an earlier version: they named one address of the headset.
RENEW_FILE = 'steamlink-permission-network.json'
STEAM_LINK = 'com.valvesoftware.steamlinkvr'


def _asked_path():
    import state_files
    return state_files.path(ASKED_FILE)


def _renew_path():
    import state_files
    return state_files.path(RENEW_FILE)


def _told_path():
    import state_files
    return state_files.path(TOLD_FILE)


def _wanted():
    """The two firewall fixes as chosen: (udp, ipv6), or None when the choices cannot be read."""
    import workarounds
    saved = workarounds.choices()
    if saved is None:
        return None
    return tuple(bool(saved.get(name, workarounds.BY_NAME[name].default)) for name in workarounds.FIREWALL_FIXES)


def _settled():
    """Which of the two this PC already dealt with: asked for, made, or checked for an address."""
    return (any(path.exists() for path in (udp_rule._asked_path(), udp_rule._made_path(), udp_rule._address_path())),
            any(path.exists() for path in (udp_rule._ipv6_asked_path(), udp_rule._ipv6_made_path(), udp_rule._ipv6_address_path())))


def _plans(session, udp_on, ipv6_on, run, renew=(False, False)):
    """What each missing rule needs, by udp_rule's own test; reading only. None: not known now, ask again later."""
    headset_ip = udp_rule.headset_address(session.shell, getattr(session, 'endpoint', None))
    pc_ip = udp_rule.pc_address(headset_ip, run) if headset_ip else None
    if not pc_ip:
        return None
    skip = {'done': {'state': 'left'}}
    udp = udp_rule._plan_udp_ensure(udp_rule.vrserver_path(), headset_ip, pc_ip, run, None) if udp_on else skip
    if udp.get('done', {}).get('state') == 'blocked':
        return 'blocked'                              # another rule blocks SteamVR: this permission would not help
    ipv6 = udp_rule._plan_ipv6_ensure(run, None) if ipv6_on else skip
    if any(str(plan.get('done', {}).get('state', '')).startswith('failed') for plan in (udp, ipv6)):
        return None                                   # Windows did not answer: nothing is offered on half a reading
    # Only a rule that is not there, or (renew) one of an earlier version. Any other is brought up to date by PC VR Direct.
    return tuple(plan if plan.get('action') == 'make' or (again and plan.get('action') == 'update') else dict(skip, was=plan.get('done'))
                 for plan, again in zip((udp, ipv6), renew))


def _headset():
    """A session that only reads, or None while another job holds the headset."""
    from session import Session, ANY, headset_reserved
    session = Session('home')
    session.firmware_policy = ANY
    if headset_reserved(session):
        return None
    session.identity()
    return session


def missing(run=udp_rule.powershell, headset=_headset):
    """('offer', plans), ('blocked', the sentence to show once), ('no', why) for good in this run, or ('later', why)."""
    wanted = _wanted()
    if wanted is None:
        return 'no', 'choices unreadable'
    settled = _settled()
    # A person who opens Steam Link in the headset never passes by PC VR Direct, which would renew the rules at Connect.
    older = udp_rule.older_rules() if not _renew_path().exists() else (False, False)
    renew = tuple(on and done and old for on, done, old in zip(wanted, settled, older))
    asked = _asked_about(settled)
    udp_on, ipv6_on = (on and (again or not done and not told) for on, done, again, told in zip(wanted, settled, renew, asked))
    if not udp_on and not ipv6_on:
        return 'no', 'asked before' if any(asked) else 'nothing left to ask'
    if not udp_rule.vrserver_path():
        return 'no', 'no SteamVR on this PC'
    session = headset()
    if session is None:
        return 'later', 'headset in use'
    if 'package:' not in (session.shell('pm', 'path', STEAM_LINK, check=False) or ''):
        return 'no', 'no Steam Link on the headset'
    plans = _plans(session, udp_on, ipv6_on, run, renew)
    if plans is None:
        return 'later', 'not known now'
    if plans == 'blocked':
        # Said once, with what to do: no permission of ours wins over that rule.
        if _told_path().exists():
            return 'no', 'blocked by another rule, said before'
        udp_rule.write_state(_told_path(), {'told': 'blocked'})
        return 'blocked', udp_rule.BLOCK_TEXT
    if not any('script' in plan for plan in plans):
        return 'no', 'nothing missing'
    return 'offer', plans


def _asked_about(settled):
    """Which of the two the person was already asked about here. Versions up to 1.0.8 did not note it: with IPv6 off on this PC they
    asked about the first one only, and never came back to the other when IPv6 was switched on again."""
    if not _asked_path().exists():
        return False, False
    kept = udp_rule._read_state(_asked_path())
    about = kept.get('about')
    if isinstance(about, list):
        return 'udp' in about, 'ipv6' in about
    return (True, True) if kept.get('answer') == 'later' else (True, settled[1])


def answer(kept):
    # Whoever already had the rules was asked to renew them: that answer is kept too, so neither question comes back.
    if any(_settled()):
        udp_rule.write_state(_renew_path(), {'answer': kept})
    udp_rule.write_state(_asked_path(), {'answer': kept, 'about': ['udp', 'ipv6']})


def allow(run=udp_rule.powershell, headset=_headset):
    """The person pressed Allow: what is still missing is made, with one question from Windows. A no to Windows is not kept
    as a no to PC VR Direct."""
    state, plans = missing(run, headset)
    if state == 'offer':
        answer('allow')
        results = udp_rule._execute_plans(*plans, run=run, forget_declined=True)
        states = [str(result.get('state')) for plan, result in zip(plans, results) if 'script' in plan]
        if udp_rule.UAC_DECLINED in states:
            return {'state': udp_rule.UAC_DECLINED}
        failed = [text for text in states if text not in ('made', 'updated')]
        return {'state': 'failed', 'reason': failed[0]} if failed else {'state': 'made'}
    return {'state': 'nothing to do' if state == 'no' else 'failed', 'reason': plans}


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--action', required=True, choices=('check', 'allow', 'later'))
    args = parser.parse_args(argv)
    try:
        if args.action == 'check':
            state, detail = missing()
            result = {'state': state} if state == 'offer' else {'state': state, 'reason': detail}
        elif args.action == 'allow':
            result = allow()
        else:
            answer('later')
            result = {'state': 'kept'}
        print(json.dumps({'success': True, 'result': result}, ensure_ascii=False), flush=True)
        return 0
    except Exception as error:
        print(json.dumps({'success': False, 'error': str(error)[:300]}, ensure_ascii=False), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
