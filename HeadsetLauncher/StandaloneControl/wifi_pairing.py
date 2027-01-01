"""Make the Wi-Fi connection to the headset work again through the USB cable or by pairing code; importing is inert.

Mechanisms supported:
- USB pairing (`pair`): the primary recovery.
  This PC must be allowed on the USB cable ("Allow USB debugging", always allow this PC). Turns on
  `adb_wifi_enabled` only when 0/unset, resolves via the shared resolver, verifies serial and saves cache.
  Never used: `adb tcpip` / `adb usb`, `adb pair` in USB flow, deleting ADB keys or pairings, or forgetting trusted networks.
- Advanced Wi-Fi pairing by code (`discover-pairing`, `pair-code`): uses standard Android 14 `adb pair <ip:port> <6-digit-code>`
  when the user opens Android Settings -> Developer options -> Wireless debugging -> Pair device with pairing code on the
  headset, then resolves and verifies serial through the shared resolver.

`status` and `discover-pairing` read only; they write nothing to the headset or to .tools/headset-wifi.json.

Command line (used by the launcher):
    python wifi_pairing.py --action status
    python wifi_pairing.py --action pair
    python wifi_pairing.py --action discover-pairing
    python wifi_pairing.py --action pair-code --endpoint 10.0.0.25:41899 --code-stdin
Each output line is one JSON object: {"progress": text} while working, then a last line with "success".
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ADB = ROOT / '.tools/android/platform-tools/adb.exe'
CACHE = ROOT / '.tools/headset-wifi.json'
RESERVATION = ROOT / 'HeadsetLauncher/state/headset-reserva.json'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SETTING = 'adb_wifi_enabled'
HELPER_SERVICE = 'pt.pfdm.standaloneinput/.WifiReturnService'
DONE = 'Wi-Fi is working again; you can unplug the cable.'
PRESS = 'press the "Pair Wi-Fi by USB" button'
NEW_HEADSET = ('If that is a new headset, press the "Setup guide" button in the main window, answer No, connect it with the USB cable and press the '
               '"Use this headset instead" button.')
NOTHING_CHANGED = 'Nothing was changed.'
USB_NOT_ALLOWED = ('The headset is on the USB cable, but this PC is not allowed yet. In the headset, accept '
                   '"Allow USB debugging" and choose to always allow this PC, then ' + PRESS + ' again.')
IP_ENDPOINT = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}$')
PAIR_CODE_RE = re.compile(r'^[0-9]{6}$')
NO_ANSWER_AT = 'The headset did not answer at '
CHECK_ADDRESS = ('Check the numbers on its Wireless debugging page (they change when wireless debugging goes off and on) and keep '
                 'the headset awake on the same Wi-Fi as this PC. If it still does not answer, use the USB cable.')
APPROVAL_SECONDS = 90       # time to find the headset, put it on and answer its question
ASKING = ('The headset is asking about this Wi-Fi network. Put the headset on and, if you trust this network, choose '
          'Always allow on this network. The Manager waits up to 90 seconds for your answer.')



class Refused(RuntimeError):
    """Stopped before anything was changed; reason drives the launcher's nearby result."""

    def __init__(self, message, reason='check'):
        super().__init__(message)
        self.reason = reason


class NotAnnounced(RuntimeError):
    """This PC is paired, but the network does not tell it where the headset is: the person types the headset's address."""
    reason = 'connect_address'

    def __init__(self):
        super().__init__('This PC is paired, but this network does not tell it where the headset is. In the headset, close the code window: '
                         'the Wireless debugging page shows another IP address & port. Type that one here and press the "Connect headset" button.')


def run_adb(*args, timeout=10, input=None):
    """One ADB command on this PC: (exit code, stdout and stderr together). `input` goes to ADB's stdin,
    so secrets such as pairing codes never appear on a process command line."""
    try:
        p = subprocess.run([str(ADB), *map(str, args)], capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=timeout, creationflags=NO_WINDOW,
                           input=input if input is not None else '')
    except subprocess.TimeoutExpired:
        return 124, 'The connection to the headset timed out.'
    except OSError as exc:
        return 127, 'ADB could not be started: ' + str(exc)
    return p.returncode, (p.stdout + '\n' + p.stderr).strip()


def is_network(name):
    return bool(IP_ENDPOINT.match(name)) or '._adb' in name


def devices(adb):
    code, out = adb('devices', timeout=5)
    if code:
        raise RuntimeError('ADB on this PC did not answer: ' + out)
    found = {}
    for line in out.splitlines():
        name, tab, state = line.partition('\t')     # a name can have spaces: "adb-… (2)._adb-tls-connect._tcp"
        if tab and state.strip():
            found[name.strip()] = state.strip()
    return found


def usb_state(found, serial):
    """'device', 'unauthorized', 'offline' (or another ADB word) for the expected serial on USB, or 'absent'."""
    return found.get(serial, 'absent') if not is_network(serial) else 'absent'


def other_usb(found, serial):
    return sorted(name for name in found if name != serial and not is_network(name))


def identity(adb, transport):
    code, out = adb('-s', transport, 'shell', 'getprop', 'ro.serialno', timeout=5)
    return (out.strip() if code == 0 and out.strip() else None), out


def read_setting(adb, serial):
    code, out = adb('-s', serial, 'shell', 'settings', 'get', 'global', SETTING, timeout=5)
    return out.strip() if code == 0 and out.strip() else None


def wait_until_on(adb, serial, progress, stopped=lambda: False):
    """After 1 was written to adb_wifi_enabled: return once it stays 1, or raise with what the person can do.

    On a network the headset does not know yet, Android opens its question inside the headset, writes 0 back at once and
    writes 1 only when the person allows the network. Without Wi-Fi it also writes 0 back, with no question. The setting is
    not written again while waiting: each write would open the question again."""
    now = read_setting(adb, serial)
    if now == '1':
        time.sleep(1)               # Android may still be about to write 0 back
        now = read_setting(adb, serial)
        if now == '1':
            return
    code, wifi = adb('-s', serial, 'shell', 'cmd', 'wifi', 'status', timeout=5)
    if code == 0 and 'Wifi is connected to' not in wifi and re.search(r'Wifi is (not connected|disabled)', wifi):
        raise RuntimeError('The headset is not connected to Wi-Fi. Connect it to the same network as this PC, then ' + PRESS + ' again.')
    progress(ASKING)
    deadline = time.monotonic() + APPROVAL_SECONDS
    silent = 0
    while time.monotonic() < deadline:
        time.sleep(1.5)
        if stopped():
            raise RuntimeError('The Manager stopped waiting for your answer in the headset.')
        now = read_setting(adb, serial)
        if now == '1':
            return
        silent = silent + 1 if now is None else 0
        if silent == 3:
            raise RuntimeError('The headset stopped answering on the USB cable. Check the cable, then ' + PRESS + ' again.')
    raise RuntimeError('The headset did not turn on wireless debugging, because its question about this Wi-Fi network was not '
                       'accepted in time. The question opens inside the headset: put it on, choose Always allow on this network, then ' + PRESS + ' again.')


def cable_address(adb, serial, *, tries=3, pause=time.sleep):
    """The headset's own wireless debugging address, read over the cable, or None. On a network that does not carry the
    headset's announcement (guest, company, some mesh) this is the only way to know the port, which changes each time.
    The port is the one adb's service (user 2000) listens on for every address; 5555 is the old fixed one, not this."""
    for attempt in range(tries):
        code, table = adb('-s', serial, 'shell', 'cat', '/proc/net/tcp6', timeout=5)
        ports = set()
        for row in (table or '').splitlines() if code == 0 else []:
            cells = row.split()
            if len(cells) > 7 and re.fullmatch(r'0{32}:[0-9A-Fa-f]{4}', cells[1]) and cells[3] == '0A' and cells[7] == '2000':
                ports.add(int(cells[1][-4:], 16))
        ports.discard(5555)
        if len(ports) == 1:
            code, shown = adb('-s', serial, 'shell', 'ip', '-4', '-o', 'addr', 'show', 'wlan0', timeout=5)
            address = re.search(r'\binet (\d{1,3}(?:\.\d{1,3}){3})/', shown or '') if code == 0 else None
            return _valid_ip_endpoint(address[1] + ':' + str(ports.pop())) if address else None
        if attempt + 1 < tries:
            pause(1)
    return None


def helper_active(adb, serial):
    code, out = adb('-s', serial, 'shell', 'dumpsys', 'activity', 'services', HELPER_SERVICE, timeout=8)
    if code:
        return None
    return HELPER_SERVICE in out and re.search(r'\bisForeground=true\b', out) is not None


def saved_endpoint(cache, serial):
    """The resolver's saved address, read only. It is a hint until the serial is confirmed."""
    try:
        values = json.loads(Path(cache).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return {'endpoint': None, 'note': 'No Wi-Fi address is saved yet.'}
    except (OSError, ValueError):
        return {'endpoint': None, 'note': 'The saved Wi-Fi address cannot be read.'}
    if not isinstance(values, dict) or values.get('Serial') != serial:
        return {'endpoint': None, 'note': 'The saved Wi-Fi address belongs to another headset.'}
    endpoint = values.get('Endpoint')
    return {'endpoint': endpoint if isinstance(endpoint, str) and endpoint else None,
            'updated_utc': values.get('UpdatedUtc')}


def shared_probe(serial):
    # Discovery, identity and error policy remain in HeadsetTransport.ps1.
    from transport import resolve
    return resolve(serial, write_cache=False)


def status(adb, serial, cache, resolve=shared_probe):
    found = devices(adb)
    usb = usb_state(found, serial)
    reported = wireless = helper = None
    if usb == 'device':
        reported = identity(adb, serial)[0]
        if reported == serial:
            wireless = read_setting(adb, serial)
            helper = helper_active(adb, serial)
    saved = saved_endpoint(cache, serial)
    try:
        reply = resolve(serial)
        if reply.get('serial') != serial or not reply.get('endpoint'):
            raise RuntimeError('The shared connection layer did not confirm the expected headset.')
        wifi = {'state': 'working', 'endpoint': reply['endpoint']}
    except RuntimeError as exc:
        error = str(exc)
        refused = error.startswith('The headset refused wireless debugging authorisation.')
        wifi = {'state': 'refused' if refused else 'unreachable', 'endpoint': None, 'error': error}
    result = {'serial': serial, 'usb': usb, 'usb_serial': reported,
              'usb_serial_confirmed': None if usb != 'device' else reported == serial,
              'other_usb': other_usb(found, serial), 'wireless_debugging': wireless, 'wifi_helper_active': helper,
              'saved_endpoint': saved['endpoint'], 'wifi': wifi}
    if 'note' in saved:
        result['saved_note'] = saved['note']
    result['message'] = status_message(result)
    return result


def status_message(r):
    if r['wifi']['state'] == 'working':
        return 'Wi-Fi works: the headset answers at ' + r['wifi']['endpoint'] + '.'
    why = ('the headset refused this PC\'s authorisation' if r['wifi']['state'] == 'refused'
           else 'the headset was not found on the network')
    text = 'Wi-Fi does not work now (' + why + '). '
    if r['usb'] == 'device' and r['usb_serial_confirmed']:
        return text + 'The USB cable is connected: ' + PRESS + '.'
    if r['usb'] == 'device':
        return text + 'The device on the USB cable reports serial ' + str(r['usb_serial']) + ', not the expected headset.'
    if r['usb'] == 'unauthorized':
        return text + USB_NOT_ALLOWED
    return text + 'Connect the USB cable and ' + PRESS + ', or use the "Pair by code" button.'


def pair(adb, serial, resolve, cache, progress=lambda text: None, stopped=lambda: False):
    progress('Checking the headset on the USB cable…')
    found = devices(adb)
    usb = usb_state(found, serial)
    if usb == 'absent':
        others = other_usb(found, serial)
        if others:
            raise Refused('The expected headset is not on the USB cable (only ' + ', '.join(others) + ' is connected). '
                          'Connect it with a USB data cable and ' + PRESS + ' again. If it is connected already, this PC may need its '
                          'USB driver: the "Setup guide" button in the main window installs it. ' + NEW_HEADSET + ' ' + NOTHING_CHANGED, 'usb_absent')
        raise Refused('The headset was not found on the USB cable. Connect it with a USB data cable, keep it awake and ' + PRESS +
                      ' again. If it is connected already, this PC may need its USB driver: the "Setup guide" button in the main window installs it. '
                      'Without a cable, use the "Pair by code" button. ' + NOTHING_CHANGED, 'usb_absent')
    if usb == 'unauthorized':
        raise Refused(USB_NOT_ALLOWED + ' ' + NOTHING_CHANGED, 'usb_not_allowed')
    if usb != 'device':
        raise Refused('The headset on the USB cable is ' + usb + '. Unplug the cable, plug it in again and ' + PRESS +
                      ' again. ' + NOTHING_CHANGED, 'usb_offline')
    reported = identity(adb, serial)[0]
    if reported != serial:
        raise Refused('The device on the USB cable reports serial ' + str(reported) + ', not the expected headset. ' + NEW_HEADSET + ' ' + NOTHING_CHANGED, 'wrong_serial')
    progress('Checking wireless debugging on the headset…')
    before = read_setting(adb, serial)
    if before is None:
        raise Refused('Could not read whether wireless debugging is on. ' + NOTHING_CHANGED, 'setting_unreadable')
    if before not in ('0', '1', 'null'):
        raise Refused('Wireless debugging reads an unexpected value (' + before + '), so it was left as it is. ' + NOTHING_CHANGED, 'setting_unexpected')
    attempted = False
    try:
        if before != '1':
            progress('Turning on wireless debugging. If the headset asks, choose Always allow on this network and accept.')
            attempted = True
            adb('-s', serial, 'shell', 'settings', 'put', 'global', SETTING, '1', timeout=5)
            wait_until_on(adb, serial, progress, stopped)
        progress('Finding the headset on the network and connecting; this can take up to 45 seconds…')
        try:
            address = cable_address(adb, serial)
            reply = resolve(serial, address) if address else resolve(serial)
        except RuntimeError as exc:
            raise RuntimeError('Wi-Fi still does not work. ' + str(exc)) from exc
        endpoint = reply['endpoint']
        progress('Confirming over Wi-Fi that it is the same headset…')
        if identity(adb, endpoint)[0] != serial:
            raise RuntimeError('The Wi-Fi connection at ' + endpoint + ' did not confirm the expected headset.')
        saved = saved_endpoint(cache, serial)
        if IP_ENDPOINT.match(endpoint) and saved['endpoint'] != endpoint:
            raise RuntimeError('Wi-Fi answered at ' + endpoint + ', but that address was not saved for this headset.')
    except Exception as exc:
        if not attempted:
            raise
        raise RuntimeError(str(exc) + ' ' + put_back(adb, serial, before)) from exc
    return {'serial': serial, 'endpoint': endpoint, 'kind': reply.get('kind'), 'saved_endpoint': saved['endpoint'],
            'wireless_debugging_before': before, 'wireless_debugging_turned_on': attempted, 'message': DONE}


def put_back(adb, serial, before):
    """Return wireless debugging to what it was before this attempt, and say what the headset reads now."""
    now = read_setting(adb, serial)
    if now == before:
        return 'Wireless debugging is as it was before.'
    if before == 'null':
        # Restore an absent preference as absent, rather than persisting a new 0.
        adb('-s', serial, 'shell', 'settings', 'delete', 'global', SETTING, timeout=5)
    else:
        adb('-s', serial, 'shell', 'settings', 'put', 'global', SETTING, before, timeout=5)
    now = read_setting(adb, serial)
    if now == before:
        return 'Wireless debugging was put back as it was before.'
    return 'Wireless debugging could not be put back to ' + before + '; it reads ' + str(now) + '.'


def _valid_ip_endpoint(text):
    if not isinstance(text, str):
        return None
    cleaned = unicodedata.normalize('NFKC', text).strip()
    if not IP_ENDPOINT.match(cleaned):
        return None
    host, port_s = cleaned.rsplit(':', 1)
    octets = host.split('.')
    if any(int(o) > 255 for o in octets):
        return None
    port = int(port_s)
    if not (1 <= port <= 65535):
        return None
    return cleaned


def _redact(text, secret):
    if not secret:
        return str(text)
    return str(text).replace(secret, '<redacted>')


def _pairing_services(out):
    """Pairing endpoints in one `adb mdns services` listing (tab or space separated); connect services never count."""
    services = []
    for line in (out or '').splitlines():
        found = re.match(r'\s*(\S.*?)\s+_adb-tls-pairing\._tcp\.?\s+(\S+)\s*$', line)
        ep = _valid_ip_endpoint(found[2]) if found else None
        if ep and all(s['endpoint'] != ep for s in services):
            services.append({'service': found[1], 'endpoint': ep})
    return services


def discover_pairing(adb, *, tries=4, pause=time.sleep):
    """Read-only scan of mDNS for Android's `_adb-tls-pairing._tcp` pairing dialog service.
    ADB's mDNS list can be empty for the first seconds after its server starts, so the listing is
    read up to `tries` times, 1.5 s apart (about 5 s at most), and stops at the first pairing service."""
    services = []
    for attempt in range(tries):
        code, out = adb('mdns', 'services', timeout=8)
        if code:
            raise RuntimeError('ADB mDNS discovery did not answer: ' + out)
        services = _pairing_services(out)
        if services:
            break
        if attempt + 1 < tries:
            pause(1.5)
    first = services[0]['endpoint'] if services else None
    msg = ('Pairing service found at ' + first + '.' if first else
           'No pairing dialog found on the network yet. Open "Pair device with pairing code" in Android Settings on the headset and try again.')
    return {'services': services, 'endpoint': first, 'message': msg}


CONNECT_SERVICE = re.compile(r'_adb-tls-connect\._tcp\S*\s+(\d{1,3}(?:\.\d{1,3}){3}:\d{1,5})\s*$')


def announces(adb, serial=None, host=None):
    """The addresses the network tells for this headset (by its serial, or on the pairing dialog's own address)."""
    code, out = adb('mdns', 'services', timeout=8)
    if code:
        return []
    named = re.compile(r'\s*(?:adb-)?' + re.escape(serial) + r'(?:[-._\s]|$)') if serial else None
    found = [m.group(1) for line in (out or '').splitlines()
             for m in [CONNECT_SERVICE.search(line)] if m and (named is None or named.match(line))]
    return [ep for ep in dict.fromkeys(found) if host is None or ep.rsplit(':', 1)[0] == host]


def first_identity(adb, pairing_endpoint, *, tries=6, pause=time.sleep, connect_endpoint=None):
    """A new installation has no local/config.json, so the first pairing by code has no
    serial to confirm. After `adb pair`, find the headset's own connect service on the same address as the pairing
    dialog (or the address the person typed), connect to it and read its serial and firmware there.
    Returns (serial, endpoint, firmware)."""
    host = None if connect_endpoint else pairing_endpoint.rsplit(':', 1)[0]
    unread = announced = False
    for attempt in range(tries):
        found = [connect_endpoint] if connect_endpoint else announces(adb, host=host)
        announced = announced or bool(found)
        for ep in found:
            adb('connect', ep, timeout=10)
            serial, _ = identity(adb, ep)
            if serial and re.fullmatch(r'[A-Za-z0-9._-]{1,80}', serial):
                fw_code, firmware = adb('-s', ep, 'shell', 'getprop', 'ro.build.display.id', timeout=5)
                firmware = firmware.strip() if fw_code == 0 and isinstance(firmware, str) else ''
                # The identity is saved before the last check, and the USB route already
                # needs a readable firmware; an empty one would be kept as "verified". Ask again, never save it.
                if re.fullmatch(r'[A-Za-z0-9._-]{1,80}', firmware):
                    return serial, ep, firmware
                unread = True
        if attempt + 1 < tries:
            pause(2)
    if unread:
        raise RuntimeError('Paired, but the headset did not tell its firmware version. Keep it awake on the same Wi-Fi as '
                           'this PC and press the "Pair over Wi-Fi" button again. Nothing was saved.')
    if connect_endpoint:
        raise RuntimeError(NO_ANSWER_AT + connect_endpoint + '. ' + CHECK_ADDRESS)
    if not announced:
        raise NotAnnounced()
    raise RuntimeError('Paired, but the headset was not found on the network to confirm its serial. Keep it awake '
                       'on the same Wi-Fi as this PC and press the "Pair over Wi-Fi" button again.')


def save_identity(root, serial, firmware):
    """Write local/config.json as .tools/Configure-Installation.ps1 does, only when it does not exist yet."""
    from datetime import datetime, timezone
    path = Path(root) / 'local/config.json'
    if path.exists():
        raise RuntimeError('local/config.json appeared while pairing; it was left as it is.')
    path.parent.mkdir(parents=True, exist_ok=True)
    values = {'SchemaVersion': 1, 'HeadsetSerial': serial, 'VerifiedFirmware': firmware,
              'IdentityVerifiedUtc': datetime.now(timezone.utc).isoformat()}
    temporary = path.with_name('config-' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(values, indent=2) + '\n', encoding='utf-8')
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return values


def pair_by_code(adb, serial, endpoint, code, resolve, cache, progress=lambda text: None, *, root=None, pause=time.sleep,
                 connect_endpoint=None):
    """Pair this PC over Wi-Fi using Android 14's 6-digit pairing code (no USB cable), then verify serial.
    With no serial yet (a new installation), the paired headset's serial is read and saved first.
    connect_endpoint: this PC is paired already and only the headset's own address was missing (NotAnnounced); no code is used."""
    if connect_endpoint is not None:
        address = _valid_ip_endpoint(connect_endpoint)
        if not address:
            raise Refused('Enter the IP address & port shown on the Wireless debugging page (for example 10.0.0.25:38269).', 'connect_address')
        return _confirm_paired(adb, serial, address, resolve, cache, progress, root, pause, connect_endpoint=address)
    cleaned_ep = _valid_ip_endpoint(endpoint)
    if not cleaned_ep:
        raise Refused('Enter a valid IP:port address (for example 10.0.0.25:41899), or click the "Detect on network" button. ' + NOTHING_CHANGED, 'invalid_endpoint')
    cleaned_code = unicodedata.normalize('NFKC', code).strip() if isinstance(code, str) else ''     # a Chinese or Japanese keyboard writes １２３
    if not PAIR_CODE_RE.match(cleaned_code):
        raise Refused('Enter the 6-digit Wi-Fi pairing code shown on the headset. ' + NOTHING_CHANGED, 'invalid_code')
    progress('Pairing with ' + cleaned_ep + ' using the 6-digit code…')
    # `adb pair <ip:port>` asks for the code on stdin; keep it off the command line.
    rc, reply = adb('pair', cleaned_ep, timeout=25, input=cleaned_code + '\n')
    safe_reply = _redact(reply, cleaned_code)
    if rc != 0 or 'Successfully paired' not in safe_reply:
        detail = (' ' + safe_reply) if safe_reply else ''
        raise RuntimeError('Wi-Fi pairing by code did not succeed. Make sure the pairing dialog is still open on the headset and the port and 6 digits match.' + detail)
    # ADB names the headset it paired with: [guid=adb-<serial>-<suffix>].
    named = re.search(r'\[guid=adb-([^\]]+)\]', safe_reply)
    if named and serial is not None and named[1] != serial and not named[1].startswith(serial + '-'):
        raise RuntimeError('This is not the headset this Manager was set up with. ' + NEW_HEADSET)
    return _confirm_paired(adb, serial, cleaned_ep, resolve, cache, progress, root, pause)


def _confirm_paired(adb, serial, cleaned_ep, resolve, cache, progress, root, pause, connect_endpoint=None):
    """This PC is paired: find the headset, confirm its serial and let the shared resolver save its address."""
    first_setup = serial is None
    progress('Connecting to ' + connect_endpoint + '…' if connect_endpoint else
             'Paired. Finding the headset on the network and confirming its serial…')
    if first_setup:
        serial, _, firmware = first_identity(adb, cleaned_ep, pause=pause, tries=2 if connect_endpoint else 6, connect_endpoint=connect_endpoint)
        save_identity(root or ROOT, serial, firmware)
        progress('This headset (' + serial + ') is now the one this Manager uses.')
    try:
        resolved = resolve(serial, connect_endpoint) if connect_endpoint else resolve(serial)
    except RuntimeError as exc:
        if connect_endpoint:
            raise RuntimeError(NO_ANSWER_AT + connect_endpoint + '. ' + CHECK_ADDRESS) from exc
        if not announces(adb, serial=serial):
            raise NotAnnounced() from exc
        raise RuntimeError('Paired, but Wi-Fi connection could not be confirmed afterwards. ' + str(exc)) from exc
    wifi_ep = resolved['endpoint']
    if identity(adb, wifi_ep)[0] != serial:
        raise RuntimeError('The Wi-Fi connection at ' + wifi_ep + ' did not confirm the expected headset.')
    saved = saved_endpoint(cache, serial)
    if IP_ENDPOINT.match(wifi_ep) and saved['endpoint'] != wifi_ep:
        raise RuntimeError('Wi-Fi answered at ' + wifi_ep + ', but that address was not saved for this headset.')
    return {
        'serial': serial,
        'endpoint': wifi_ep,
        'kind': resolved.get('kind'),
        'saved_endpoint': saved['endpoint'],
        'paired_via': 'code',
        'first_setup': first_setup,
        'pairing_endpoint': cleaned_ep,
        'message': 'Wi-Fi paired by code; the headset answers at ' + wifi_ep + '.',
    }


PAIRING_SESSION = re.compile(r'wifi-pairing-[0-9a-f]{32}')
LEFT_TEXT = ('The headset is still marked as in use: that mark could not be given back. '
             'Starting Wi-Fi pairing again clears it.')
UNKNOWN_LEFTOVER = ('An earlier Wi-Fi pairing left the headset marked as in use, and the Manager cannot tell whether it is '
                    'still running. If no pairing is open, delete HeadsetLauncher\\state\\headset-reserva.json and try again. '
                    + NOTHING_CHANGED)


def _pairing_record(path):
    """The reservation as a Wi-Fi pairing's own record, or None: a JSON object of this project whose session id is one a
    pairing makes. Never by a prefix alone and never by age."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    if (isinstance(data, dict) and data.get('projeto') == 'PDFM_MANAGER' and isinstance(data.get('sessao'), str)
            and PAIRING_SESSION.fullmatch(data['sessao'])):
        return data
    return None


def _stale_own_reservation(path):
    """The session id of a Wi-Fi pairing's own reservation whose process (pid and creation time recorded in it) is gone,
    or None when it is anybody else's, still running, or without the identity that would show it is over."""
    data = _pairing_record(path)
    if data is None or type(data.get('pid')) is not int or type(data.get('created_ticks')) is not int:
        return None
    from parent_process import is_instance_alive
    return None if is_instance_alive(data['pid'], data['created_ticks']) else data['sessao']


def _busy(path):
    """Why the headset is taken, as the pairing refuses it."""
    data = _pairing_record(path)
    if data is not None and not (type(data.get('pid')) is int and type(data.get('created_ticks')) is int):
        return UNKNOWN_LEFTOVER
    return 'Another job is using the headset (HeadsetLauncher/state/headset-reserva.json). ' + NOTHING_CHANGED


def _release(path, session):
    """Give back the reservation if it is still this pairing's own. Returns the sentence to tell when it could not be."""
    try:
        if json.loads(Path(path).read_text(encoding='utf-8'))['sessao'] == session:
            Path(path).unlink()
    except FileNotFoundError:
        pass
    except (ValueError, KeyError, TypeError):
        pass                                    # somebody else's now (or not a record of ours): it is not ours to remove
    except OSError:
        return LEFT_TEXT
    return None


def execute(action, progress, endpoint=None, code=None, stopped=lambda: False, connect_endpoint=None):
    from installation_config import load as load_installation_config
    if action == 'discover-pairing':
        return discover_pairing(run_adb)
    # A new installation has no local/config.json yet: pairing by code identifies the headset and saves it.
    first_setup = action == 'pair-code' and not (ROOT / 'local/config.json').exists()
    serial = None if first_setup else load_installation_config(ROOT)['HeadsetSerial']
    if action == 'status':
        return status(run_adb, serial, CACHE)
    if RESERVATION.exists():
        # Only a pairing's own record whose process is gone is cleared, and only while it is still the same record.
        stale = _stale_own_reservation(RESERVATION)
        cleared = False
        if stale is not None:
            problem = _release(RESERVATION, stale)
            if problem:
                raise Refused(problem + ' ' + NOTHING_CHANGED, 'busy')
            cleared = not RESERVATION.exists()
        if not cleared:
            raise Refused(_busy(RESERVATION), 'busy')
    from transport import resolve
    spec = importlib.util.spec_from_file_location('pairing_runtime', ROOT / '.tools/headset-runtime.py')
    helper = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = helper
    spec.loader.exec_module(helper)
    session = 'wifi-pairing-' + uuid.uuid4().hex
    desc = {
        'pair': 'Wi-Fi pairing by USB: adb_wifi_enabled only if it is 0, and the saved Wi-Fi address',
        'pair-code': 'Wi-Fi pairing by 6-digit pairing code (no USB) and the saved Wi-Fi address',
    }[action]
    from session import write_reservation
    with helper.CaptureMutex():
        RESERVATION.parent.mkdir(parents=True, exist_ok=True)
        # The common reservation: it looks at the other checkouts of the repository and records this process, so the
        # Manager can tell a leftover of this pairing from a pairing still running.
        write_reservation(RESERVATION, {'sessao': session, 'projeto': 'PDFM_MANAGER', 'o_que_vai_mudar': desc})
        try:
            if action == 'pair':
                result = pair(run_adb, serial, resolve, CACHE, progress, stopped)
            else:
                result = pair_by_code(run_adb, serial, endpoint, code, resolve, CACHE, progress, connect_endpoint=connect_endpoint)
        finally:
            left = _release(RESERVATION, session)
            if left:
                progress(left)
        if left and isinstance(result, dict):
            result['reservation_left'] = left
        return result


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=['status', 'pair', 'discover-pairing', 'pair-code'], required=True)
    parser.add_argument('--endpoint', help='pair-code: pairing IP:port shown on the headset (or detected via discover-pairing).')
    parser.add_argument('--connect-endpoint', help='pair-code, when this PC is paired already but the network does not tell it where '
                        'the headset is: the IP:port of the Wireless debugging page. No code is used.')
    parser.add_argument('--code', help='pair-code: 6-digit pairing code shown on the headset.')
    parser.add_argument('--code-stdin', action='store_true', help='pair-code: read the 6-digit pairing code from stdin.')
    parser.add_argument('--stop-file', help='pair: when this file appears, stop waiting for the answer in the headset.')
    args = parser.parse_args(argv)

    def progress(text):
        print(json.dumps({'progress': text}, ensure_ascii=False), flush=True)

    code_val = args.code
    if args.code_stdin:
        code_val = sys.stdin.readline().lstrip('\ufeff').strip()  # a BOM from some PowerShell hosts is not part of the code

    try:
        res = (execute(args.action, progress, connect_endpoint=args.connect_endpoint) if args.action == 'pair-code' and args.connect_endpoint else
               execute(args.action, progress, endpoint=args.endpoint, code=code_val)
               if args.action == 'pair-code' else
               execute(args.action, progress, stopped=Path(args.stop_file).exists) if args.stop_file else execute(args.action, progress))
        print(json.dumps({'success': True, 'result': res}, ensure_ascii=False), flush=True)
        return 0
    except Exception as exc:
        safe_err = _redact(str(exc), code_val)
        print(json.dumps({'success': False, 'refused': isinstance(exc, Refused), 'reason': getattr(exc, 'reason', 'failed') if isinstance(exc, (Refused, NotAnnounced)) else 'failed', 'error': safe_err}, ensure_ascii=False), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
