"""The Windows firewall rule that lets SteamVR receive the headset's video channel (UDP 10400); importing is inert.

The Manager creates it for every user; it is one optional fix (workarounds.py steamlink_udp_rule). Measured: the
headset's UDP 10400 packets to vrserver.exe arrive with no network profile (WFP net events: originalProfile 0,
currentProfile 0, filter "Query User", ALE_AUTH_RECV_ACCEPT_V4), which the firewall treats like Public; the rules Windows made for SteamVR when it first asked ("VR Server", Domain and Private
only) never match them, and Steam Link shows "Host not responding, error 450". A rule for every profile fixes it; the
narrowest such rule is this one: the real vrserver.exe of the installed SteamVR, UDP, local port 10400, from the
headset's address to this PC's address on that network. (Widening Steam's own rule to every profile also worked, but
opens vrserver.exe on every UDP port to every address on every network.)

Every change runs in one elevated PowerShell (Windows asks with UAC), removes the old rule by name and makes the new one;
reading needs no elevation.
"""
import base64
import ipaddress
import json
import os
import re
import subprocess
import time
from pathlib import Path
import steam_location

RULE_NAME = 'PFDM-SteamLinkVR-UDP10400'
DISPLAY_NAME = 'PFDM Manager: Steam Link VR from the headset (UDP 10400)'
PORT = 10400
IPV6_RULE_IN = 'PFDM-SteamLinkVR-IPv6Disc-In'
IPV6_RULE_OUT = 'PFDM-SteamLinkVR-IPv6Disc-Out'
IPV6_DISPLAY_IN = 'PFDM Manager: Steam Link IPv6 discovery from the headset (UDP 27036)'
IPV6_DISPLAY_OUT = 'PFDM Manager: Steam Link IPv6 discovery to the headset (UDP 27036)'
DISCOVERY_PORT = 27036
# Every device on the network. When Steam starts, and again when a game does, it announces this PC there; the headset heard the
# PC's IPv6 address in that announcement although the rules kept the two from talking directly, and error 450 came back.
IPV6_EVERYONE = 'ff02::1'
ALL_RULE_NAMES = (RULE_NAME, IPV6_RULE_IN, IPV6_RULE_OUT)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
UAC_DECLINED = 'declined'


def powershell_exe():
    return os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


def _is_unc(text):
    stripped = str(text or '').strip()
    return stripped.startswith('\\\\') or stripped.startswith('//')


def vrserver_path(paths_file=None):
    """The vrserver.exe of this PC's SteamVR (steam_location.runtimes), or None when there is none."""
    for runtime in steam_location.runtimes(paths_file):
        if isinstance(runtime, str):
            text = runtime.strip()
            if not text or _is_unc(text):
                continue
            path = Path(text)
            if path.is_absolute() and len(path.drive) == 2 and path.drive[1] == ':' and path.drive[0].isalpha():
                candidate = path / 'bin' / 'win64' / 'vrserver.exe'
                if candidate.is_file():
                    resolved = str(candidate.resolve())
                    if not _is_unc(resolved):
                        return resolved
    return None


def ipv4(text):
    """The address as text when it is one routable unicast IPv4 address, else None."""
    try:
        addr = ipaddress.IPv4Address(str(text).strip())
    except (ipaddress.AddressValueError, ValueError):
        return None
    if addr.is_unspecified or addr.is_loopback or addr.is_multicast or int(addr) == 0xFFFFFFFF:
        return None
    return str(addr)


def ipv6_link_local(text):
    """The address as canonical text when it is one link-local unicast IPv6 address (fe80::/10), else None.
    A zone suffix (%15, %wlan0) is stripped only when it contains plain identifier characters."""
    raw = str(text or '').strip()
    if not raw:
        return None
    if '%' in raw:
        base, zone = raw.split('%', 1)
        if not zone or any(not (c.isalnum() or c in '_.-') for c in zone):
            return None
        raw = base
    try:
        addr = ipaddress.IPv6Address(raw)
    except (ipaddress.AddressValueError, ValueError):
        return None
    if not addr.is_link_local or addr.is_multicast or addr.is_loopback or addr.is_unspecified:
        return None
    return str(addr)


def desired_ipv6(headset_ipv6):
    """The two IPv6 UDP 27036 block rules wanted for the headset's link-local IPv6 address, or None. The one for what leaves
    this PC also covers Steam's announcement to every device; other devices still find this PC by IPv4."""
    addr = ipv6_link_local(headset_ipv6)
    if not addr:
        return None
    return {
        'remote_address': addr,
        'in': {'name': IPV6_RULE_IN, 'direction': 'Inbound', 'action': 'Block', 'protocol': 'UDP',
               'local_port': str(DISCOVERY_PORT), 'remote_port': 'Any', 'remote_address': addr,
               'local_address': 'Any', 'profile': 'Any', 'enabled': True},
        'out': {'name': IPV6_RULE_OUT, 'direction': 'Outbound', 'action': 'Block', 'protocol': 'UDP',
                'local_port': 'Any', 'remote_port': str(DISCOVERY_PORT), 'remote_address': addr + ' ' + IPV6_EVERYONE,
                'local_address': 'Any', 'profile': 'Any', 'enabled': True},
    }


def _addresses(text):
    """The addresses of a rule as Windows lists them, in one way of writing."""
    found = []
    for part in re.split(r'[\s,]+', str(text or '').strip()):
        try:
            found.append(str(ipaddress.IPv6Address(part.split('%', 1)[0])))
        except ValueError:
            found.append(part)
    return found


def matches_ipv6(current, want):
    """True when both IPv6 discovery block rules on this PC match the wanted headset link-local address."""
    if not isinstance(current, dict) or not isinstance(want, dict):
        return False
    rule_in, rule_out = current.get('in'), current.get('out')
    if not isinstance(rule_in, dict) or not isinstance(rule_out, dict):
        return False
    addr = want.get('remote_address')
    return (rule_in.get('enabled') is True and rule_in.get('action') == 'Block' and rule_in.get('direction') == 'Inbound'
            and rule_in.get('protocol') == 'UDP' and rule_in.get('local_port') == str(DISCOVERY_PORT)
            and ipv6_link_local(rule_in.get('remote_address')) == addr and rule_in.get('profile') == 'Any'
            and rule_out.get('enabled') is True and rule_out.get('action') == 'Block' and rule_out.get('direction') == 'Outbound'
            and rule_out.get('protocol') == 'UDP' and rule_out.get('remote_port') == str(DISCOVERY_PORT)
            and set(_addresses(rule_out.get('remote_address'))) == {addr, IPV6_EVERYONE} and rule_out.get('profile') == 'Any')


def desired(program, headset_ip, pc_ip):
    """The rule wanted: None when any part is missing or not plain."""
    headset_ip, pc_ip = ipv4(headset_ip), ipv4(pc_ip)
    # An apostrophe is allowed: _quote doubles it, so it cannot end the string (SteamVR in a folder with an
    # apostrophe would otherwise give "not possible" and error 450 would stay with no reason).
    if not program or _is_unc(program) or not headset_ip or not pc_ip or any(c in program for c in '"`$\r\n'):
        return None
    return {'name': RULE_NAME, 'program': program, 'protocol': 'UDP', 'local_port': str(PORT),
            'remote_address': headset_ip, 'local_address': pc_ip, 'profile': 'Any',
            'direction': 'Inbound', 'action': 'Allow', 'enabled': True}


def matches(current, want):
    """True when the rule on this PC is the wanted one (paths compared without case, as Windows does)."""
    if not current or not want:
        return False
    return (current.get('enabled') is True and current.get('action') == 'Allow' and current.get('direction') == 'Inbound'
            and str(current.get('program', '')).lower() == want['program'].lower()
            and current.get('protocol') == 'UDP' and current.get('local_port') == want['local_port']
            and current.get('remote_address') == want['remote_address']
            and current.get('local_address') == want['local_address'] and current.get('profile') == 'Any')


# PowerShell closes a single-quoted string at ' and also at the typographic quotes U+2018, U+2019, U+201A and U+201B (a
# quote character followed by another one stays inside it), so every one of them is doubled.
_QUOTES = "'\u2018\u2019\u201a\u201b"


def _quote(text):
    return "'" + ''.join(c + c if c in _QUOTES else c for c in str(text)) + "'"


def _apply_body(want):
    """PowerShell body (without $ErrorActionPreference header) that replaces the UDP 10400 rule."""
    return ('Get-NetFirewallRule -Name ' + _quote(RULE_NAME) + ' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; '
            'New-NetFirewallRule -Name ' + _quote(RULE_NAME) + ' -DisplayName ' + _quote(DISPLAY_NAME) +
            ' -Direction Inbound -Action Allow -Program ' + _quote(want['program']) + ' -Protocol UDP -LocalPort ' +
            want['local_port'] + ' -RemoteAddress ' + want['remote_address'] + ' -LocalAddress ' + want['local_address'] +
            ' -Profile Any -EdgeTraversalPolicy Block | Out-Null')


def apply_script(want):
    """PowerShell (run elevated) that puts the wanted rule in place of any rule of the same name."""
    return '$ErrorActionPreference = "Stop"; ' + _apply_body(want)


def remove_script():
    """PowerShell (run elevated) that removes the rule; no rule is not an error."""
    return 'Get-NetFirewallRule -Name ' + _quote(RULE_NAME) + ' -ErrorAction SilentlyContinue | Remove-NetFirewallRule'


def _apply_ipv6_body(want):
    """PowerShell body (without $ErrorActionPreference header) that replaces the two narrow IPv6 discovery block rules."""
    addr = want['remote_address']
    return ('Get-NetFirewallRule -Name ' + _quote(IPV6_RULE_IN) + ',' + _quote(IPV6_RULE_OUT) +
            ' -ErrorAction SilentlyContinue | Remove-NetFirewallRule; '
            'New-NetFirewallRule -Name ' + _quote(IPV6_RULE_IN) + ' -DisplayName ' + _quote(IPV6_DISPLAY_IN) +
            ' -Direction Inbound -Action Block -Protocol UDP -LocalPort ' + str(DISCOVERY_PORT) +
            ' -RemoteAddress ' + addr + ' -Profile Any | Out-Null; '
            'New-NetFirewallRule -Name ' + _quote(IPV6_RULE_OUT) + ' -DisplayName ' + _quote(IPV6_DISPLAY_OUT) +
            ' -Direction Outbound -Action Block -Protocol UDP -RemotePort ' + str(DISCOVERY_PORT) +
            ' -RemoteAddress ' + addr + ',' + IPV6_EVERYONE + ' -Profile Any | Out-Null')


def apply_ipv6_script(want):
    """PowerShell (run elevated) that puts the two IPv6 discovery block rules in place of any rules of the same names."""
    return '$ErrorActionPreference = "Stop"; ' + _apply_ipv6_body(want)


def remove_ipv6_script():
    """PowerShell (run elevated) that removes the two IPv6 discovery rules; missing rules are not an error."""
    return ('Get-NetFirewallRule -Name ' + _quote(IPV6_RULE_IN) + ',' + _quote(IPV6_RULE_OUT) +
            ' -ErrorAction SilentlyContinue | Remove-NetFirewallRule')


# Windows PowerShell writes in the console's code page: a folder with an accent or in another alphabet came back changed, and a
# rule that was right never looked right.
UTF8_OUTPUT = 'try { [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false) } catch { }; '


def _encoded(script):
    return base64.b64encode(script.encode('utf-16-le')).decode('ascii')


def powershell(script, timeout=60, stop=None):
    """Run PowerShell without a window; returns (exit code, what it printed; its errors only when it printed nothing).
    stop, when given, is asked every quarter of a second: when it says yes (the person pressed Disconnect while Windows' question
    waited) PowerShell is ended and RuntimeError is raised."""
    if _under_tests() and ('-Verb RunAs' in script or any(cmd in script for cmd in ('New-NetFirewallRule', 'Remove-NetFirewallRule', 'Set-NetFirewallRule'))):
        raise RuntimeError('Refused to modify the real Windows Firewall under a test runner.')
    command = [powershell_exe(), '-NoProfile', '-NonInteractive', '-EncodedCommand',
               _encoded(UTF8_OUTPUT + '$ProgressPreference = "SilentlyContinue"; ' + script)]
    if stop is None:
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                                creationflags=NO_WINDOW)
        return result.returncode, (result.stdout or '').strip() or (result.stderr or '')
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                               creationflags=NO_WINDOW)
    started = time.monotonic()
    while True:
        try:
            out, err = process.communicate(timeout=0.25)
            return process.returncode, (out or '').strip() or (err or '')
        except subprocess.TimeoutExpired:
            if stop():
                process.kill()
                process.communicate()
                raise RuntimeError('Stopped: the connection was cancelled.')
            if time.monotonic() - started > timeout:
                process.kill()
                process.communicate()
                raise subprocess.TimeoutExpired(command, timeout)


def cancellable_powershell(stop):
    """PowerShell runner carrying a stop callback; still recognized as real PowerShell by the test guard."""
    def run(script, timeout=60):
        return powershell(script, timeout, stop=stop)
    run._real_powershell = True
    return run


def _under_tests():
    if os.environ.get('PFDM_FORBID_REAL_WINDOWS') == '1':
        return True
    try:
        import state_files
        return state_files.under_tests()
    except Exception:
        return False


def _forbid_real_firewall_in_tests(run):
    if (run is powershell or getattr(run, '_real_powershell', False)) and _under_tests():
        raise RuntimeError('Refused to modify the real Windows Firewall under a test runner.')


def elevated(script, run=powershell):
    """Run script in an elevated PowerShell (Windows shows UAC once). Returns 'ok', UAC_DECLINED or 'failed: ...'."""
    _forbid_real_firewall_in_tests(run)
    outer = ("try { $p = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\\WindowsPowerShell\\v1.0\\powershell.exe') -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList "
             "'-NoProfile','-NonInteractive','-EncodedCommand','" + _encoded(script) + "'; exit $p.ExitCode } "
             # Windows PowerShell 5.1 can drop the native error and keep only the system's own,
             # localized message for ERROR_CANCELLED (for example "cancelada" on a Portuguese Windows).
             'catch { if ($_.Exception.NativeErrorCode -eq 1223 -or $_.Exception.Message -match "canceled" '
             '-or $_.Exception.Message.Contains([ComponentModel.Win32Exception]::new(1223).Message)) { exit 1223 }; '
             'Write-Output $_.Exception.Message; exit 2 }')
    code, output = run(outer, timeout=120)
    if code == 0:
        return 'ok'
    if code == 1223:
        return UAC_DECLINED
    return 'failed: ' + ' '.join(output.split())[:200]


def _rule_reply(output, *, ipv6=False):
    """Only an empty successful answer means absent. Ignore trailing PowerShell progress XML."""
    message = 'Could not verify the firewall rules. Check Windows Firewall and try again.'
    if not isinstance(output, str):
        raise RuntimeError(message)
    if not output.strip():
        return None
    try:
        data = json.loads(output.split('#< CLIXML', 1)[0].strip())
    except ValueError as exc:
        raise RuntimeError(message) from exc
    rows = data if ipv6 and isinstance(data, list) else [data]
    keys = ('action', 'direction', 'profile', 'protocol', 'local_port', 'remote_address', 'local_address')
    keys += ('name', 'remote_port') if ipv6 else ('program',)
    if not rows:
        raise RuntimeError(message)
    for row in rows:
        if (not isinstance(row, dict) or row.get('enabled') not in ('True', 'False')
                or not all(isinstance(row.get(k), str) and row[k] for k in keys)):
            raise RuntimeError(message)
        row['enabled'] = row['enabled'] == 'True'
    if not ipv6:
        return rows[0]
    by_name = {row['name']: row for row in rows}
    if len(by_name) != len(rows) or set(by_name) - {IPV6_RULE_IN, IPV6_RULE_OUT}:
        raise RuntimeError(message)
    return {'in': by_name.get(IPV6_RULE_IN), 'out': by_name.get(IPV6_RULE_OUT)}


def read(run=powershell):
    """The rule of this name on this PC, as a dict like desired(), or None when it is not there. Raises when Windows did
    not answer the question."""
    # A rule that is not there makes Get-NetFirewallRule fail with ObjectNotFound, and
    # PowerShell then exits with 1. Read as "Windows did not answer", it hid a missing rule: removing it said "Windows kept
    # the rule" and putting it back never happened (the rule was gone from this PC). Only another error is a failure.
    code, output = run('$r = Get-NetFirewallRule -Name ' + _quote(RULE_NAME) + ' -ErrorAction SilentlyContinue -ErrorVariable e; '
                       "if (-not $r) { if (@($e | Where-Object { $_.CategoryInfo.Category -ne 'ObjectNotFound' }).Count) "
                       '{ exit 2 }; exit 0 }; '
                       '$a = $r | Get-NetFirewallApplicationFilter; $p = $r | Get-NetFirewallPortFilter; '
                       '$d = $r | Get-NetFirewallAddressFilter; [pscustomobject]@{enabled=[string]$r.Enabled; '
                       'action=[string]$r.Action; direction=[string]$r.Direction; profile=[string]$r.Profile; '
                       'program=[Environment]::ExpandEnvironmentVariables([string]$a.Program); protocol=[string]$p.Protocol; local_port=[string]$p.LocalPort; '
                       'remote_address=[string]$d.RemoteAddress; local_address=[string]$d.LocalAddress} | '
                       'ConvertTo-Json -Compress; exit 0')
    if code != 0:
        # Windows could not answer: that is not "there is no rule".
        raise RuntimeError('Windows did not say whether the firewall rule is there.')
    return _rule_reply(output)


def put(want, run=powershell):
    """Make the rule (elevated) and read it back: 'ok' only when it reads as wanted."""
    _forbid_real_firewall_in_tests(run)
    answer = elevated(apply_script(want), run)
    if answer != 'ok':
        return answer
    try:
        return 'ok' if matches(read(run), want) else 'failed: the rule did not read back as made'
    except RuntimeError as error:
        return 'failed: ' + str(error)


def remove(run=powershell):
    """Remove the rule (elevated) when it is there; 'ok' when it is gone."""
    _forbid_real_firewall_in_tests(run)
    try:
        if read(run) is None:
            return 'ok'
    except RuntimeError as error:
        return 'failed: ' + str(error)
    answer = elevated(remove_script(), run)
    if answer != 'ok':
        return answer
    try:
        return 'ok' if read(run) is None else 'failed: the rule is still there'
    except RuntimeError as error:
        return 'failed: ' + str(error)


def read_ipv6(run=powershell):
    """The two IPv6 discovery block rules on this PC as {'in': dict|None, 'out': dict|None}, or None when neither is there.
    Raises RuntimeError when Windows could not answer."""
    code, output = run('$rules = @(Get-NetFirewallRule -Name ' + _quote(IPV6_RULE_IN) + ',' + _quote(IPV6_RULE_OUT) +
                       ' -ErrorAction SilentlyContinue -ErrorVariable e); '
                       "if (@($e | Where-Object { $_.CategoryInfo.Category -ne 'ObjectNotFound' }).Count) { exit 2 }; "
                       'if (-not $rules.Count) { exit 0 }; '
                       '@($rules | ForEach-Object { $p = $_ | Get-NetFirewallPortFilter; $d = $_ | Get-NetFirewallAddressFilter; '
                       '[pscustomobject]@{name=[string]$_.Name; enabled=[string]$_.Enabled; action=[string]$_.Action; '
                       'direction=[string]$_.Direction; profile=[string]$_.Profile; protocol=[string]$p.Protocol; '
                       'local_port=[string]$p.LocalPort; remote_port=[string]$p.RemotePort; '
                       'remote_address=[string]$d.RemoteAddress; local_address=[string]$d.LocalAddress} }) | '
                       'ConvertTo-Json -Compress; exit 0')
    if code != 0:
        raise RuntimeError('Windows did not say whether the IPv6 firewall rules are there.')
    return _rule_reply(output, ipv6=True)


def announcement_open(run=powershell):
    """True when the IPv6 rules are there as versions up to 1.0.6 made them, without Steam's announcement to every device.
    Windows is asked only on a PC where the Manager made them and did not note yet that they cover it."""
    address = _ipv6_address_path()
    if not _ipv6_made_path().exists() or not address.exists() or _read_state(address).get('everyone') is True:
        return False
    try:
        current = read_ipv6(run)
    except RuntimeError:
        return False
    out = (current or {}).get('out')
    return bool(out and out.get('enabled') is True and IPV6_EVERYONE not in _addresses(out.get('remote_address')))


def put_ipv6(want, run=powershell):
    """Make the two IPv6 discovery block rules (elevated) and read them back: 'ok' only when both read as wanted."""
    _forbid_real_firewall_in_tests(run)
    answer = elevated(apply_ipv6_script(want), run)
    if answer != 'ok':
        return answer
    try:
        return 'ok' if matches_ipv6(read_ipv6(run), want) else 'failed: the IPv6 rules did not read back as made'
    except RuntimeError as error:
        return 'failed: ' + str(error)


def remove_ipv6(run=powershell):
    """Remove the two IPv6 discovery block rules (elevated) when either is there; 'ok' when both are gone."""
    _forbid_real_firewall_in_tests(run)
    try:
        if read_ipv6(run) is None:
            return 'ok'
    except RuntimeError as error:
        return 'failed: ' + str(error)
    answer = elevated(remove_ipv6_script(), run)
    if answer != 'ok':
        return answer
    try:
        return 'ok' if read_ipv6(run) is None else 'failed: the IPv6 rules are still there'
    except RuntimeError as error:
        return 'failed: ' + str(error)


def program_rules(program, run=powershell):
    """The enabled inbound rules of this PC for program (compared without case): a list of dicts with name, action,
    profile, protocol, local_port, remote and local; None when they could not be read."""
    code, output = run('$prog = ' + _quote(program) + '; Get-NetFirewallApplicationFilter | '
                       'Where-Object { $_.Program -and [Environment]::ExpandEnvironmentVariables([string]$_.Program) -ieq $prog } | Get-NetFirewallRule | '
                       'Where-Object { $_.Direction -eq "Inbound" -and $_.Enabled -eq "True" } | ForEach-Object { '
                       '$p = $_ | Get-NetFirewallPortFilter; $d = $_ | Get-NetFirewallAddressFilter; '
                       '[pscustomobject]@{name=$_.Name; action=[string]$_.Action; profile=[string]$_.Profile; '
                       'protocol=[string]$p.Protocol; local_port=[string]$p.LocalPort; '
                       'remote=[string]$d.RemoteAddress; local=[string]$d.LocalAddress} } | ConvertTo-Json -Compress',
                       timeout=60)
    if code != 0:
        return None
    lines = [line for line in (output or '').splitlines() if line.strip().startswith(('[', '{'))]
    if not lines:
        return []
    try:
        data = json.loads(lines[0])
    except ValueError:
        return None
    return data if isinstance(data, list) else [data]


def _listed(value, wanted, everything=('Any', '*', '')):
    parts = [part.strip() for part in str(value).split()]
    return any(part in everything or part == wanted for part in parts) or str(value).strip() in everything


def covers(rule, headset_ip, pc_ip=None):
    """True when this rule lets the headset's UDP 10400 reach the program with no network profile (what this PC's
    firewall sees for it), that is in the Public profile too."""
    profile = str(rule.get('profile', ''))
    return (str(rule.get('protocol')) in ('UDP', 'Any')
            and _listed(str(rule.get('local_port', '')).replace(',', ' '), str(PORT))
            and (profile == 'Any' or 'Public' in profile)
            and (_listed(str(rule.get('remote', '')).replace(',', ' '), headset_ip)
                 or 'LocalSubnet' in str(rule.get('remote', '')))
            and (pc_ip is None or _listed(str(rule.get('local', 'Any')).replace(',', ' '), pc_ip)))


def condition(program, headset_ip, pc_ip=None, run=powershell):
    """Whether the cause of error 450 is there: {'blocked': True|False|None, 'reason': ...}. Blocked when no enabled
    inbound allow rule for SteamVR's vrserver.exe covers the headset's UDP 10400 in every profile, or a block rule does
    (a block rule wins over any allow rule). None when the rules could not be read."""
    rules = program_rules(program, run)
    if rules is None:
        return {'blocked': None, 'reason': 'The firewall rules could not be read.'}
    blocks = [rule for rule in rules if rule.get('action') == 'Block' and covers(rule, headset_ip, pc_ip)]
    if blocks:
        # A new allow cannot override an explicit block, and `covers` already keeps only the ones that meet the headset's
        # packets (Windows treats them as Public). Leave all third-party rules alone: the person is told which one it is.
        return {'blocked': True, 'reason': 'A firewall rule blocks SteamVR.', 'block_rule': True}
    allowing = [rule.get('name') for rule in rules if rule.get('action') == 'Allow' and covers(rule, headset_ip, pc_ip)]
    if allowing:
        return {'blocked': False, 'reason': 'Allowed by ' + ', '.join(allowing)[:200]}
    return {'blocked': True, 'reason': 'No rule lets the headset reach SteamVR on UDP 10400 in every profile.'}


BLOCK_TEXT = ('Windows Firewall blocks SteamVR (vrserver.exe), so Steam Link cannot connect. Delete its Block rule in Windows Defender '
              'Firewall with Advanced Security, under Inbound Rules, then connect again.')
ASK_TEXT = "Windows will ask once to let the headset's picture reach SteamVR on this PC."
UPDATE_TEXT = "The headset or this PC has a new address: Windows will ask to let the picture through again."
ASK_BOTH_TEXT = "Windows will ask once to let Steam Link connect and show its picture on this PC."
IPV6_ASK_TEXT = "Windows will ask once to keep Steam Link on IPv4 for your headset."
IPV6_UPDATE_TEXT = "Windows will ask to update the Steam Link firewall rules for your headset."
ASKED_FILE = 'udp-rule-asked.json'
# Written before Windows is asked to make or change the rule, removed only once the rule is gone: whatever the Manager
# fell in between, a switched-off fix finds the rule to remove at the next start (reconcile).
MADE_FILE = 'udp-rule-made.json'
# The headset's address the rule was made for, kept so that switching the
# fix on again (or Back to recommended) puts the rule back at once; and a mark while it waits for the next connection.
ADDRESS_FILE = 'udp-rule-address.json'
PENDING_FILE = 'udp-rule-pending.json'
PENDING_TEXT = ('Now: the firewall rule comes back at the next PC VR Direct connection; until then Steam Link opened '
                'from the headset can show error 450.')
IPV6_ASKED_FILE = 'ipv6-rule-asked.json'
IPV6_MADE_FILE = 'ipv6-rule-made.json'
IPV6_ADDRESS_FILE = 'ipv6-rule-address.json'
IPV6_PENDING_FILE = 'ipv6-rule-pending.json'
IPV6_PENDING_TEXT = ('Now: the IPv6 firewall rules come back at the next PC VR Direct connection; until then Steam Link '
                     'opened from the headset can show error 450.')
IPV6_KEPT_TEXT = 'Now: Windows kept the IPv6 firewall rules when it was asked to remove them.'

_NEIGHBOR_ORDER = {'Reachable': 0, 'Delay': 1, 'Probe': 2, 'Stale': 3, 'Permanent': 4}


def neighbor_ipv6(headset_ip, run=powershell):
    """(headset_ipv6_or_None, pc_has_ipv6_bool) read from this PC's neighbor table by matching the headset's MAC on the
    interface that reaches headset_ip. Read-only; never modifies PC network state."""
    ip4 = ipv4(headset_ip)
    if not ip4:
        return None, False
    script = (
        '$n4 = Get-NetNeighbor -AddressFamily IPv4 -IPAddress ' + _quote(ip4) + ' -ErrorAction SilentlyContinue | '
        'Where-Object { $_.LinkLayerAddress -and $_.LinkLayerAddress -notmatch "^(00-){5}00$" } | Select-Object -First 1; '
        'if (-not $n4) { exit 0 }; '
        '$has6 = [bool](Get-NetIPAddress -AddressFamily IPv6 -InterfaceIndex $n4.InterfaceIndex -ErrorAction SilentlyContinue | '
        'Where-Object { $_.IPAddress -like "fe80:*" }); '
        '$n6 = @(Get-NetNeighbor -AddressFamily IPv6 -InterfaceIndex $n4.InterfaceIndex -ErrorAction SilentlyContinue | '
        'Where-Object { $_.LinkLayerAddress -ieq $n4.LinkLayerAddress -and $_.IPAddress -like "fe80:*" } | '
        'ForEach-Object { [pscustomobject]@{ip=[string]$_.IPAddress; state=[string]$_.State} }); '
        '[pscustomobject]@{has_ipv6=$has6; neighbors=$n6} | ConvertTo-Json -Compress; exit 0'
    )
    code, output = run(script, timeout=30)
    if code != 0:
        return None, False
    lines = [line for line in (output or '').splitlines() if line.strip().startswith('{')]
    if not lines:
        return None, False
    try:
        data = json.loads(lines[0])
    except ValueError:
        return None, False
    has_ipv6 = bool(data.get('has_ipv6'))
    raw_neighbors = data.get('neighbors') or []
    if isinstance(raw_neighbors, dict):
        raw_neighbors = [raw_neighbors]
    candidates = []
    for item in raw_neighbors:
        if not isinstance(item, dict):
            continue
        rank = _NEIGHBOR_ORDER.get(str(item.get('state', '')))
        if rank is None:
            continue
        addr = ipv6_link_local(item.get('ip'))
        if addr:
            candidates.append((rank, addr))
    if candidates:
        candidates.sort(key=lambda pair: pair[0])
        return candidates[0][1], True
    return None, has_ipv6


def headset_ipv6_from_shell(shell):
    """Fallback when the PC neighbor cache has no IPv6 entry yet (e.g. cold boot): wlan0's link-local IPv6 address."""
    if shell is None:
        return None
    try:
        text = shell('ip', '-6', '-o', 'addr', 'show', 'wlan0', 'scope', 'link', check=False) or ''
    except Exception:
        return None
    for part in text.split():
        if '/' in part:
            addr = ipv6_link_local(part.split('/', 1)[0])
            if addr:
                return addr
    return None


def headset_ipv6_address(headset_ip, shell=None, run=powershell):
    """(headset_ipv6_or_None, pc_has_ipv6): prefers this PC's IPv6 neighbor matching the headset's MAC; falls back to
    wlan0 only when the PC's headset interface has IPv6 enabled and the neighbor cache is still cold."""
    addr, has_ipv6 = neighbor_ipv6(headset_ip, run=run)
    if addr:
        return addr, True
    if has_ipv6 and shell is not None:
        addr = headset_ipv6_from_shell(shell)
        if addr:
            return addr, True
    return None, has_ipv6


def pc_address(headset_ip, run=powershell):
    """This PC's IPv4 address on the way to the headset (Windows' own route choice), or None."""
    if not ipv4(headset_ip):
        return None
    code, output = run('(Find-NetRoute -RemoteIPAddress ' + ipv4(headset_ip) + ' | Where-Object { $_.IPAddress } | '
                       'Select-Object -First 1).IPAddress')
    lines = [ipv4(line) for line in (output or '').splitlines() if ipv4(line)]
    return lines[0] if code == 0 and lines else None


def headset_address(shell, endpoint=None):
    """The headset's Wi-Fi IPv4 address: the host of a Wi-Fi ADB endpoint, else what wlan0 says."""
    host = str(endpoint or '').rsplit(':', 1)[0]
    if ipv4(host):
        return ipv4(host)
    try:
        text = shell('ip', '-4', '-o', 'addr', 'show', 'wlan0', check=False) or ''
    except Exception:
        return None
    found = [ipv4(part.split('/')[0]) for part in text.split() if '/' in part and ipv4(part.split('/')[0])]
    return found[0] if found else None


def _asked_path(path=None):
    if path is not None:
        return Path(path)
    import state_files
    return state_files.path(ASKED_FILE)


def _made_path(asked_path=None):
    return _asked_path(asked_path).parent / MADE_FILE


def _address_path(asked_path=None):
    return _asked_path(asked_path).parent / ADDRESS_FILE


def _pending_path(asked_path=None):
    return _asked_path(asked_path).parent / PENDING_FILE


def _ipv6_asked_path(path=None):
    if path is not None:
        return Path(path)
    import state_files
    return state_files.path(IPV6_ASKED_FILE)


def _ipv6_made_path(asked_path=None):
    return _ipv6_asked_path(asked_path).parent / IPV6_MADE_FILE


def _ipv6_address_path(asked_path=None):
    return _ipv6_asked_path(asked_path).parent / IPV6_ADDRESS_FILE


def _ipv6_pending_path(asked_path=None):
    return _ipv6_asked_path(asked_path).parent / IPV6_PENDING_FILE


def known_address(asked_path=None):
    """The headset's address the rule was last made or checked for, or None."""
    return ipv4(_read_state(_address_path(asked_path)).get('headset_ip')) if _address_path(asked_path).exists() else None


def known_ipv6_address(asked_path=None):
    """The headset's link-local IPv6 address the IPv6 rules were last made or checked for, or None."""
    path = _ipv6_address_path(asked_path)
    return ipv6_link_local(_read_state(path).get('headset_ipv6')) if path.exists() else None


KEPT_TEXT = 'Now: Windows kept the firewall rule when it was asked to remove it.'


def removal_left(asked_path=None):
    """True when the fix was switched off but Windows did not remove the rule (the question was declined or failed): the
    Manager's note of it stays until the rule is gone."""
    made = _made_path(asked_path)
    if not made.exists():
        return False
    removal = str(_read_state(made).get('removal', ''))
    return removal == UAC_DECLINED or removal.startswith('failed')


def ipv6_removal_left(asked_path=None):
    """True when steamlink_ipv6_discovery was switched off but Windows kept the IPv6 rules."""
    made = _ipv6_made_path(asked_path)
    if not made.exists():
        return False
    removal = str(_read_state(made).get('removal', ''))
    return removal == UAC_DECLINED or removal.startswith('failed')


def pending(asked_path=None):
    """True while the fix is on but the rule waits for the next PC VR Direct connection (no address was known)."""
    return _pending_path(asked_path).exists()


def ipv6_pending(asked_path=None):
    """True while steamlink_ipv6_discovery is on but waits for the next PC VR Direct connection."""
    return _ipv6_pending_path(asked_path).exists()


def _remember(headset_ip, asked_path=None):
    if ipv4(headset_ip):
        write_state(_address_path(asked_path), {'headset_ip': ipv4(headset_ip)})
    _forget(_pending_path(asked_path))


def _remember_ipv6(headset_ipv6, asked_path=None, everyone=True):
    addr = ipv6_link_local(headset_ipv6)
    if addr:
        # everyone: the rules also cover Steam's announcement to every device; versions up to 1.0.6 did not write it.
        write_state(_ipv6_address_path(asked_path), {'headset_ipv6': addr, **({'everyone': True} if everyone else {})})
    _forget(_ipv6_pending_path(asked_path))


def _ipv6_current_address(current):
    if not isinstance(current, dict):
        return None
    for side in ('in', 'out'):
        row = current.get(side)
        if isinstance(row, dict):
            for text in _addresses(row.get('remote_address')):
                if ipv6_link_local(text):
                    return ipv6_link_local(text)
    return None


def _read_state(path, *, strict=False):
    import state_files
    try:
        data = json.loads(state_files.read_text(path, 'utf-8'))
        if not isinstance(data, dict) or not data:
            raise ValueError('Invalid firewall record')
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        if strict:
            raise RuntimeError('Could not read the firewall record. Check the Manager folder and try again.') from exc
        return {}


def write_state(path, data):
    """Whole or not at all."""
    import state_files
    import uuid
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f'{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp'
    try:
        temporary.write_text(json.dumps(data), encoding='utf-8')
        state_files.replace(temporary, path)     # waits a few seconds while another program holds the file
    finally:
        temporary.unlink(missing_ok=True)


def _forget(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def _udp_update_target(want):
    return {'program': want['program'].lower(), 'remote_address': want['remote_address'], 'local_address': want['local_address']}


def _ipv6_update_target(want):
    return {'remote_address': want['remote_address']}


def _creation_declined(asked, target):
    saved = _read_state(asked, strict=True)
    # First creation refusals cover the feature. An update refusal covers only that destination.
    return saved.get('answer') == UAC_DECLINED and saved.get('update_target', target) == target


def ensure(program, headset_ip, pc_ip, status=None, run=powershell, asked_path=None):
    """Before Steam Link connects: keep the rule current, or ask once to make it when the cause of error 450 is there.
    Returns {'state': ...}: 'in place', 'updated', 'made', 'not needed', 'declined before', 'not possible', or what
    Windows answered ('declined', 'failed: ...'). Never raises: the connection goes on either way."""
    _forbid_real_firewall_in_tests(run)
    try:
        want = desired(program, headset_ip, pc_ip)
        if want is None:
            return {'state': 'not possible', 'reason': 'SteamVR, the headset or this PC has no usable address or path.'}
        current = read(run)
        if matches(current, want):
            _remember(headset_ip, asked_path)
            return {'state': 'in place'}
        asked = _asked_path(asked_path)
        if current is not None:
            # Ours, with an old address or SteamVR path: the person agreed already, Windows asks for the change.
            target = _udp_update_target(want)
            saved = _read_state(asked, strict=True)
            if saved.get('answer') == UAC_DECLINED and saved.get('update_target') == target:
                return {'state': 'declined before'}
            if status:
                status(UPDATE_TEXT)
            write_state(_made_path(asked_path), {'state': 'asking'})
            answer = put(want, run)
            try:
                if answer == 'ok':
                    write_state(asked, {'answer': 'ok'})
                    _remember(headset_ip, asked_path)
                elif answer == UAC_DECLINED:
                    write_state(asked, {'answer': UAC_DECLINED, 'update_target': target})
            except OSError:
                pass
            return {'state': 'updated' if answer == 'ok' else answer}
        found = condition(program, headset_ip, pc_ip, run)
        if found.get('block_rule'):
            if status:
                status(found['reason'])
            return {'state': 'blocked', 'reason': found['reason']}
        if found['blocked'] is not True:
            _remember(headset_ip, asked_path)
            return {'state': 'not needed', 'reason': found['reason']}
        asked = _asked_path(asked_path)
        if _creation_declined(asked, _udp_update_target(want)):
            return {'state': 'declined before', 'reason': found['reason']}
        if status:
            status(ASK_TEXT)
        write_state(_made_path(asked_path), {'state': 'asking'})
        answer = put(want, run)
        try:
            write_state(asked, {'answer': answer})
            if answer == 'ok':
                _remember(headset_ip, asked_path)
        except OSError:
            pass
        return {'state': 'made' if answer == 'ok' else answer, 'reason': found['reason']}
    except Exception as error:
        return {'state': 'failed: ' + str(error)[:200]}


def reconcile(on, forced=False, run=powershell, asked_path=None, program=None):
    """Make the PC follow the steamlink_udp_rule switch. Off: remove the Manager's own rule (by its name only) when
    the Manager may have made it, and forget the earlier question so that switched on again it asks again. On: with
    forced (the person just switched it on, or pressed Back to recommended), forget an earlier no and put the rule back
    at once for the headset's last known address, as before a PC VR Direct (Windows asks once); with no address known,
    it waits for the next PC VR Direct and pending() says so. At a start
    (not forced) nothing is asked. forced is the person's own act: a removal declined before is asked again only then.
    Returns {'state': 'on' | what ensure answers | 'nothing to remove' | 'removed' | 'declined before' | what Windows
    answered, 'when': 'now' | 'next connection' (on, forced)}; never raises."""
    _forbid_real_firewall_in_tests(run)
    asked, made = _asked_path(asked_path), _made_path(asked_path)
    try:
        if on:
            if not forced:
                return {'state': 'on'}
            _forget(asked)
            headset_ip = known_address(asked_path)
            program = program or vrserver_path()
            pc_ip = pc_address(headset_ip, run) if headset_ip and program else None
            if headset_ip and program and pc_ip:
                done = dict(ensure(program, headset_ip, pc_ip, run=run, asked_path=asked_path), when='now')
                if done.get('state') == UAC_DECLINED:
                    # The person pressed the button and then said no: the window tells them, and the next Connect must
                    # still ask. Only a no given at a Connect itself stops later Connects from asking.
                    _forget(asked)
                return done
            write_state(_pending_path(asked_path), {'reason': 'no address' if not headset_ip else
                                                    'no SteamVR' if not program else 'no route'})
            return {'state': 'on', 'when': 'next connection'}
        _forget(asked)
        _forget(_pending_path(asked_path))
        mark = _read_state(made, strict=True) if made.exists() else None
        if mark is None and forced and read(run) is not None:
            # The person just switched the fix off and the rule is there under the Manager's fixed name, but its marker is
            # in another folder (the Manager is portable: an update is a new folder). It is the Manager's all the same.
            mark = {}
        if mark is None:
            return {'state': 'nothing to remove'}
        if mark.get('removal') == UAC_DECLINED and not forced:
            return {'state': 'declined before'}
        try:
            current = read(run)
        except RuntimeError as error:
            # Windows could not say whether the rule is there: it is not called removed, and the note says so.
            answer = 'failed: ' + str(error)
            write_state(made, dict(mark, removal=answer))
            return {'state': answer}
        if current is not None:
            _remember(current.get('remote_address'), asked_path)     # so switching it on again puts it back at once
        answer = remove(run)
        if answer == 'ok':
            _forget(made)
            return {'state': 'removed'}
        write_state(made, dict(mark, removal=answer))
        return {'state': answer}
    except Exception as error:
        return {'state': 'failed: ' + str(error)[:200]}


def _plan_udp_ensure(program, headset_ip, pc_ip, run, asked_path):
    try:
        want = desired(program, headset_ip, pc_ip)
        if want is None:
            return {'done': {'state': 'not possible', 'reason': 'SteamVR, the headset or this PC has no usable address or path.'}}
        current = read(run)
        if matches(current, want):
            _remember(headset_ip, asked_path)
            return {'done': {'state': 'in place'}}
        asked = _asked_path(asked_path)
        if current is not None:
            target = _udp_update_target(want)
            saved = _read_state(asked, strict=True)
            if saved.get('answer') == UAC_DECLINED and saved.get('update_target') == target:
                return {'done': {'state': 'declined before'}}
            return {'kind': 'udp', 'action': 'update', 'script': _apply_body(want), 'want': want,
                    'headset_ip': headset_ip, 'update_target': target, 'status': UPDATE_TEXT}
        found = condition(program, headset_ip, pc_ip, run)
        if found.get('block_rule'):
            return {'done': {'state': 'blocked', 'reason': found['reason']}, 'notice': found['reason']}
        if found['blocked'] is not True:
            _remember(headset_ip, asked_path)
            return {'done': {'state': 'not needed', 'reason': found['reason']}}
        if _creation_declined(asked, _udp_update_target(want)):
            return {'done': {'state': 'declined before', 'reason': found['reason']}}
        return {'kind': 'udp', 'action': 'make', 'script': _apply_body(want), 'want': want,
                'headset_ip': headset_ip, 'reason': found['reason'], 'status': ASK_TEXT}
    except Exception as error:
        return {'done': {'state': 'failed: ' + str(error)[:200]}}


def _plan_udp_remove(forced, run, asked_path):
    asked, made = _asked_path(asked_path), _made_path(asked_path)
    try:
        _forget(asked)
        _forget(_pending_path(asked_path))
        mark = _read_state(made, strict=True) if made.exists() else None
        if mark is None and forced and read(run) is not None:
            mark = {}
        if mark is None:
            return {'done': {'state': 'nothing to remove'}}
        if mark.get('removal') == UAC_DECLINED and not forced:
            return {'done': {'state': 'declined before'}}
        try:
            current = read(run)
        except RuntimeError as error:
            answer = 'failed: ' + str(error)
            write_state(made, dict(mark, removal=answer))
            return {'done': {'state': answer}}
        if current is None:
            _forget(made)
            return {'done': {'state': 'removed'}}
        _remember(current.get('remote_address'), asked_path)
        return {'kind': 'udp', 'action': 'remove', 'script': remove_script(), 'mark': mark}
    except Exception as error:
        return {'done': {'state': 'failed: ' + str(error)[:200]}}


def _finish_udp(plan, answer, run, asked_path, forget_declined=False):
    if 'done' in plan:
        return plan['done']
    asked, made = _asked_path(asked_path), _made_path(asked_path)
    action = plan['action']
    if action == 'remove':
        if answer != UAC_DECLINED:
            try:
                if read(run) is None:
                    _forget(made)
                    return {'state': 'removed'}
                if answer == 'ok':
                    answer = 'failed: the rule is still there'
            except RuntimeError as error:
                if answer == 'ok':
                    answer = 'failed: ' + str(error)
        write_state(made, dict(plan['mark'], removal=answer))
        return {'state': answer}
    if answer != UAC_DECLINED:
        try:
            if matches(read(run), plan['want']):
                answer = 'ok'
            elif answer == 'ok':
                answer = 'failed: the rule did not read back as made'
        except RuntimeError as error:
            if answer == 'ok':
                answer = 'failed: ' + str(error)
    if action == 'make':
        try:
            if not (forget_declined and answer == UAC_DECLINED):
                write_state(asked, {'answer': answer})
            else:
                _forget(asked)
            if answer == 'ok':
                _remember(plan['headset_ip'], asked_path)
        except OSError:
            pass
        return {'state': 'made' if answer == 'ok' else answer, 'reason': plan['reason']}
    try:
        if answer == 'ok':
            write_state(asked, {'answer': 'ok'})
            _remember(plan['headset_ip'], asked_path)
        elif answer == UAC_DECLINED:
            if not forget_declined:
                write_state(asked, {'answer': UAC_DECLINED, 'update_target': plan.get('update_target')})
            else:
                _forget(asked)
    except OSError:
        pass
    return {'state': 'updated' if answer == 'ok' else answer}


def _plan_ipv6_ensure(headset_ipv6, has_ipv6, run, asked_path):
    try:
        want = desired_ipv6(headset_ipv6)
        if want is None:
            if not has_ipv6:
                return {'done': {'state': 'not needed', 'reason': 'No IPv6 on the headset network.'}}
            return {'done': {'state': 'not possible', 'reason': 'The headset has no usable link-local IPv6 address.'}}
        current = read_ipv6(run)
        if matches_ipv6(current, want):
            _remember_ipv6(want['remote_address'], asked_path)
            return {'done': {'state': 'in place'}}
        asked = _ipv6_asked_path(asked_path)
        if current is not None:
            target = _ipv6_update_target(want)
            saved = _read_state(asked, strict=True)
            if saved.get('answer') == UAC_DECLINED and saved.get('update_target') == target:
                return {'done': {'state': 'declined before'}}
            return {'kind': 'ipv6', 'action': 'update', 'script': _apply_ipv6_body(want), 'want': want,
                    'headset_ipv6': want['remote_address'], 'update_target': target, 'status': IPV6_UPDATE_TEXT}
        if _creation_declined(asked, _ipv6_update_target(want)):
            return {'done': {'state': 'declined before'}}
        return {'kind': 'ipv6', 'action': 'make', 'script': _apply_ipv6_body(want), 'want': want,
                'headset_ipv6': want['remote_address'], 'status': IPV6_ASK_TEXT}
    except Exception as error:
        return {'done': {'state': 'failed: ' + str(error)[:200]}}


def _plan_ipv6_remove(forced, run, asked_path):
    asked, made = _ipv6_asked_path(asked_path), _ipv6_made_path(asked_path)
    try:
        _forget(asked)
        _forget(_ipv6_pending_path(asked_path))
        mark = _read_state(made, strict=True) if made.exists() else None
        if mark is None and forced and read_ipv6(run) is not None:
            mark = {}
        if mark is None:
            return {'done': {'state': 'nothing to remove'}}
        if mark.get('removal') == UAC_DECLINED and not forced:
            return {'done': {'state': 'declined before'}}
        try:
            current = read_ipv6(run)
        except RuntimeError as error:
            answer = 'failed: ' + str(error)
            write_state(made, dict(mark, removal=answer))
            return {'done': {'state': answer}}
        if current is None:
            _forget(made)
            return {'done': {'state': 'removed'}}
        _remember_ipv6(_ipv6_current_address(current), asked_path, everyone=False)
        return {'kind': 'ipv6', 'action': 'remove', 'script': remove_ipv6_script(), 'mark': mark}
    except Exception as error:
        return {'done': {'state': 'failed: ' + str(error)[:200]}}


def _finish_ipv6(plan, answer, run, asked_path, forget_declined=False):
    if 'done' in plan:
        return plan['done']
    asked, made = _ipv6_asked_path(asked_path), _ipv6_made_path(asked_path)
    action = plan['action']
    partial_info = {}
    if action == 'remove':
        if answer != UAC_DECLINED:
            try:
                actual = read_ipv6(run)
                if actual is None:
                    _forget(made)
                    return {'state': 'removed'}
                if answer == 'ok':
                    answer = 'failed: the IPv6 rules are still there'
                present = [k for k in ('in', 'out') if isinstance(actual, dict) and actual.get(k) is not None]
                if len(present) == 1:
                    partial_info = {'partial': True, 'present': present}
            except RuntimeError as error:
                if answer == 'ok':
                    answer = 'failed: ' + str(error)
        write_state(made, dict(plan['mark'], removal=answer))
        return {'state': answer, **partial_info}
    if answer != UAC_DECLINED:
        try:
            actual = read_ipv6(run)
            if matches_ipv6(actual, plan['want']):
                answer = 'ok'
            else:
                if answer == 'ok':
                    answer = 'failed: the IPv6 rules did not read back as made'
                present = [k for k in ('in', 'out') if isinstance(actual, dict) and actual.get(k) is not None]
                if len(present) == 1:
                    partial_info = {'partial': True, 'present': present}
        except RuntimeError as error:
            if answer == 'ok':
                answer = 'failed: ' + str(error)
    if action == 'make':
        try:
            if not (forget_declined and answer == UAC_DECLINED):
                write_state(asked, {'answer': answer})
            else:
                _forget(asked)
            if answer == 'ok':
                _remember_ipv6(plan['headset_ipv6'], asked_path)
        except OSError:
            pass
        return {'state': 'made' if answer == 'ok' else answer, **partial_info}
    try:
        if answer == 'ok':
            write_state(asked, {'answer': 'ok'})
            _remember_ipv6(plan['headset_ipv6'], asked_path)
        elif answer == UAC_DECLINED:
            if not forget_declined:
                write_state(asked, {'answer': UAC_DECLINED, 'update_target': plan.get('update_target')})
            else:
                _forget(asked)
    except OSError:
        pass
    return {'state': 'updated' if answer == 'ok' else answer, **partial_info}


def _execute_plans(udp_plan, ipv6_plan, status=None, run=powershell, asked_path=None, ipv6_asked_path=None,
                   forget_declined=False):
    """Run any needed elevation for UDP 10400 and IPv6 discovery in a single UAC prompt."""
    plans = (udp_plan, ipv6_plan)
    if any(p.get('done', {}).get('state', '').startswith('failed') for p in plans):
        return tuple(p.get('done', {'state': 'failed: Check Windows Firewall and try again.'}) for p in plans)
    active = [plan for plan in plans if 'script' in plan]
    answer = 'ok'
    if status:
        notice = udp_plan.get('notice', '')
        if len(active) == 2 and any(p['action'] != 'remove' for p in active):
            notice = ASK_BOTH_TEXT
        elif active and active[0].get('status'):
            notice = ' '.join(filter(None, (notice, active[0]['status'])))
        if notice:
            status(notice)
    if active:
        for plan in active:
            if plan['action'] in ('make', 'update'):
                target_made = _made_path(asked_path) if plan['kind'] == 'udp' else _ipv6_made_path(ipv6_asked_path)
                write_state(target_made, {'state': 'asking'})
        combined = '$ErrorActionPreference = "Stop"; ' + '; '.join(plan['script'] for plan in active)
        answer = elevated(combined, run)
    udp_res = _finish_udp(udp_plan, answer, run, asked_path, forget_declined=forget_declined)
    ipv6_res = _finish_ipv6(ipv6_plan, answer, run, ipv6_asked_path, forget_declined=forget_declined)
    return udp_res, ipv6_res


def ensure_ipv6(headset_ipv6, has_ipv6=True, status=None, run=powershell, asked_path=None):
    """Before Steam Link connects: keep the two narrow IPv6 discovery block rules current for headset_ipv6."""
    _forbid_real_firewall_in_tests(run)
    plan = _plan_ipv6_ensure(headset_ipv6, has_ipv6, run, asked_path)
    if 'done' in plan:
        return plan['done']
    if status and plan.get('status'):
        status(plan['status'])
    write_state(_ipv6_made_path(asked_path), {'state': 'asking'})
    answer = elevated(apply_ipv6_script(plan['want']), run)
    return _finish_ipv6(plan, answer, run, asked_path)


def _plan_ipv6_reconcile(on, forced, run, asked_path, ipv4_asked_path):
    if on:
        if not forced:
            return {'done': {'state': 'on'}}
        _forget(_ipv6_asked_path(asked_path))
        ip4 = known_address(ipv4_asked_path)
        live_ipv6, has_ipv6 = neighbor_ipv6(ip4, run=run) if ip4 else (None, False)
        saved_ipv6 = known_ipv6_address(asked_path)
        target_ipv6 = live_ipv6 or saved_ipv6
        if target_ipv6:
            plan = _plan_ipv6_ensure(target_ipv6, True, run, asked_path)
            plan['when'] = 'now'
            return plan
        write_state(_ipv6_pending_path(asked_path), {'reason': 'no ipv6 address'})
        return {'done': {'state': 'on', 'when': 'next connection'}}
    return _plan_ipv6_remove(forced, run, asked_path)


def _plan_udp_reconcile(on, forced, run, asked_path, program):
    if on:
        if not forced:
            return {'done': {'state': 'on'}}
        _forget(_asked_path(asked_path))
        headset_ip = known_address(asked_path)
        program = program or vrserver_path()
        pc_ip = pc_address(headset_ip, run) if headset_ip and program else None
        if headset_ip and program and pc_ip:
            plan = _plan_udp_ensure(program, headset_ip, pc_ip, run, asked_path)
            plan['when'] = 'now'
            return plan
        write_state(_pending_path(asked_path), {'reason': 'no address' if not headset_ip else
                                                'no SteamVR' if not program else 'no route'})
        return {'done': {'state': 'on', 'when': 'next connection'}}
    return _plan_udp_remove(forced, run, asked_path)


def reconcile_ipv6(on, forced=False, run=powershell, asked_path=None, ipv4_asked_path=None):
    """Make this PC follow the steamlink_ipv6_discovery switch (same lifecycle as reconcile())."""
    _forbid_real_firewall_in_tests(run)
    try:
        plan = _plan_ipv6_reconcile(on, forced, run, asked_path, ipv4_asked_path)
        if 'done' in plan:
            result = dict(plan['done'])
            if plan.get('when'):
                result['when'] = plan['when']
            return result
        if plan['action'] in ('make', 'update'):
            write_state(_ipv6_made_path(asked_path), {'state': 'asking'})
        script = remove_ipv6_script() if plan['action'] == 'remove' else apply_ipv6_script(plan['want'])
        answer = elevated(script, run)
        result = _finish_ipv6(plan, answer, run, asked_path, forget_declined=bool(on and forced))
        if plan.get('when'):
            result['when'] = plan['when']
        return result
    except Exception as error:
        return {'state': 'failed: ' + str(error)[:200]}


def ensure_pair(udp_on, ipv6_on, program, headset_ip, pc_ip, headset_ipv6, has_ipv6=True, status=None,
                run=powershell, asked_path=None, ipv6_asked_path=None):
    """Keep UDP 10400 and IPv6 discovery rules aligned with their switches before PC VR Direct connects,
    combining any needed UAC elevations into a single prompt. Returns (udp_result, ipv6_result)."""
    _forbid_real_firewall_in_tests(run)
    udp_plan = (_plan_udp_ensure(program, headset_ip, pc_ip, run, asked_path)
                if udp_on else _plan_udp_remove(False, run, asked_path))
    ipv6_plan = (_plan_ipv6_ensure(headset_ipv6, has_ipv6, run, ipv6_asked_path)
                 if ipv6_on else _plan_ipv6_remove(False, run, ipv6_asked_path))
    return _execute_plans(udp_plan, ipv6_plan, status=status, run=run, asked_path=asked_path,
                          ipv6_asked_path=ipv6_asked_path)


def reconcile_pair(udp_on, ipv6_on, forced=False, run=powershell, asked_path=None, ipv6_asked_path=None, program=None):
    """Make this PC follow both switches (steamlink_udp_rule and steamlink_ipv6_discovery) in a single UAC prompt when
    both need elevation. Returns (udp_result, ipv6_result)."""
    _forbid_real_firewall_in_tests(run)
    udp_plan = _plan_udp_reconcile(udp_on, forced, run, asked_path, program)
    ipv6_plan = _plan_ipv6_reconcile(ipv6_on, forced, run, ipv6_asked_path, asked_path)
    udp_res, ipv6_res = _execute_plans(udp_plan, ipv6_plan, run=run, asked_path=asked_path,
                                       ipv6_asked_path=ipv6_asked_path, forget_declined=bool(forced))
    if udp_plan.get('when') and 'when' not in udp_res:
        udp_res['when'] = udp_plan['when']
    if ipv6_plan.get('when') and 'when' not in ipv6_res:
        ipv6_res['when'] = ipv6_plan['when']
    return udp_res, ipv6_res
