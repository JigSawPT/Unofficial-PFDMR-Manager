"""First-use checks; import/default plan are inert. Probe changes no device/config/cache.

Only explicit confirm saves the freshly authorised USB identity on this PC.
Wireless discovery remains in the shared transport; pairing is handled elsewhere.
"""
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import sys
import uuid
from installation_config import load
from session import FIRMWARE, SUPPORTED_FIRMWARES
from wifi_pairing import ROOT, SETTING, run_adb, devices, is_network, identity, shared_probe


def configured(root):
    return load(root) if (Path(root)/'local/config.json').exists() else None


def readable(firmware):
    return isinstance(firmware,str) and re.fullmatch(r'[A-Za-z0-9._-]{1,80}',firmware) is not None


def firmware_facts(firmware):
    # Setup uses only USB, Android settings reads and Wi-Fi pairing, so a firmware this build was
    # not tested on is set up too; 'untested_firmware' lets the guide and launcher say so.
    tested=firmware in SUPPORTED_FIRMWARES
    return {'supported_firmware':tested,'untested_firmware':readable(firmware) and not tested}


def looks_like_headset(firmware, maker):
    """False only when the device says it is somebody else's (a phone, another headset); None when it does not say who made it.
    It never refuses anything: a later headset may name itself another way, so the guide warns and the person decides."""
    if readable(firmware) and firmware.startswith('D3_'):return True
    if not isinstance(maker,str) or not maker.strip():return None
    return re.search(r'play ?for ?dream|\bpfdm?\b|\byvr\b',maker,re.IGNORECASE) is not None


def is_emulator(name):
    return re.fullmatch(r'emulator-\d+',name) is not None


def probe(adb=run_adb, resolve=shared_probe, *, root=ROOT, wifi=False, another=False):
    # another: the person chose to set up a headset other than the one this Manager knows; it is looked at as in a new copy.
    settings=None if another else configured(root)
    expected=settings['HeadsetSerial'] if settings else None
    found=devices(adb)
    # An Android emulator is not a cable, and so is nobody's headset.
    cables={key:value for key,value in found.items() if not is_network(key) and not is_emulator(key)}
    result={'configured_serial':expected,'usb':'absent','usb_identifier':None,'serial':None,'firmware':None,
            'model':None,'usb_serial_confirmed':False,'supported_firmware':False,'untested_firmware':False,'developer_enabled':None,
            'usb_debugging_enabled':None,'wifi_confirmed':False,'wifi_error':None,'other_usb':[],
            'looks_like_headset':None,'read_only':True,'code':'no_usb'}
    wireless=None
    if expected:
        result['other_usb']=[key for key in cables if key!=expected]
        selected=expected if expected in cables else None
        if selected is None and cables:result['code']='wrong_usb'
    elif len(cables)>1:
        result['code']='multiple_usb';result['other_usb']=sorted(cables);selected=None
    else:selected=next(iter(cables),None)
    if selected:
        result.update(usb=cables[selected],usb_identifier=selected,code='usb_'+cables[selected])
        if cables[selected]=='device':
            reported=identity(adb,selected)[0]
            if not isinstance(reported,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,80}',reported) or reported!=selected:
                result['code']='identity_failed'
            elif expected and reported!=expected:
                result.update(code='wrong_usb',serial=reported)
            else:
                def read(*args):
                    code,value=adb('-s',selected,'shell',*args,timeout=5)
                    return value.strip() if code==0 else None
                firmware=read('getprop','ro.build.display.id')
                result.update(serial=reported,firmware=firmware,model=read('getprop','ro.product.model'),
                    usb_serial_confirmed=True,**firmware_facts(firmware),
                    developer_enabled=read('settings','get','global','development_settings_enabled'),
                    usb_debugging_enabled=read('settings','get','global','adb_enabled'),
                    looks_like_headset=looks_like_headset(firmware,read('getprop','ro.product.manufacturer')),
                    code='usb_verified' if readable(firmware) else 'unsupported_firmware')
                if wifi:wireless=read('settings','get','global',SETTING)
    target=expected or (result['serial'] if result['usb_serial_confirmed'] and readable(result['firmware']) else None)
    if wifi and target and wireless in ('0','null'):
        # The cable says wireless debugging is off: nothing can answer on the network. Looking for it kept the pairing button grey for 42 s.
        result['wifi_error']='Wireless debugging is off on the headset.'
    elif wifi and target:
        try:
            reply=resolve(target)
            result['wifi_confirmed']=reply.get('serial')==target and bool(reply.get('endpoint'))
            if result['wifi_confirmed']:
                endpoint=reply['endpoint'];result['wifi_endpoint']=endpoint
                code,firmware=adb('-s',endpoint,'shell','getprop','ro.build.display.id',timeout=5)
                firmware=firmware.strip() if code==0 else None
                result.update(firmware=firmware,**firmware_facts(firmware))
                if not readable(firmware):result['code']='unsupported_firmware'
            else:result['wifi_error']='The common transport did not confirm this headset.'
        except RuntimeError as error:result['wifi_error']=str(error)
    if result['wifi_confirmed'] and expected and selected is None and result['code']=='wrong_usb':
        # No cable path: Wi-Fi confirmed the configured serial and its own cable is away, so a phone left on a cable is not
        # a problem. Nothing else is selected and nothing is saved. A different USB device is still refused on the USB path.
        result['code']='no_usb'
    return result


def set_aside(path):
    """A dated copy beside the file, as confirm keeps of the identity it replaces."""
    backup=path.with_name(path.stem+'-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.bak')
    backup.write_bytes(path.read_bytes())
    return backup


def confirm(serial, adb=run_adb, *, root=ROOT, another=False):
    if not isinstance(serial,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,80}',serial):raise ValueError('Invalid headset serial.')
    facts=probe(adb,root=root,another=another)
    if not facts['usb_serial_confirmed'] or not readable(facts['firmware']) or facts['serial']!=serial:
        raise RuntimeError('Fresh authorised USB identity was not confirmed. Installation identity was not changed.')
    previous=configured(root)
    replaced=bool(previous) and previous['HeadsetSerial']!=serial
    if replaced and not another:raise RuntimeError('This installation belongs to another headset. It was preserved.')
    values=dict(previous or {})
    values.update(SchemaVersion=1,HeadsetSerial=serial,VerifiedFirmware=facts['firmware'],
                  IdentityVerifiedUtc=dt.datetime.now(dt.timezone.utc).isoformat())
    path=Path(root)/'local/config.json';path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name('config-'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_text(json.dumps(values,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if path.exists():set_aside(path)
        if replaced:
            # The saved Wi-Fi address is the other headset's, and the shared transport refuses an address that is not this one's.
            address=Path(root)/'.tools/headset-wifi.json'
            if address.exists():set_aside(address);address.unlink()
        temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
    return {**facts,'configured_serial':serial,'identity_saved':True,'read_only':False}


def ask(adb=run_adb):
    """Make the headset on the cable show its USB debugging question again: the cable connection starts over. Only devices that
    did not allow this PC yet are touched, and nothing is changed in them or on this PC."""
    waiting=[key for key,value in devices(adb).items() if value=='unauthorized' and not is_network(key) and not is_emulator(key)]
    if not waiting:return {'asked':False}
    code,_=adb('reconnect','offline',timeout=15)
    return {'asked':code==0}


def main():
    parser=argparse.ArgumentParser(
        description=(
            'Check USB/Wi-Fi headset setup readiness or save a confirmed headset serial locally.\n\n'
            'Examples:\n'
            '  python first_use.py --execute --action probe --wifi\n'
            '  python first_use.py --execute --action confirm --serial <HEADSET_SERIAL>'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--execute',action='store_true',help='Run the requested probe or confirm action (omitting prints a dry-run summary).')
    parser.add_argument('--action',choices=['probe','confirm','ask'],default='probe',help='probe: read-only USB/Wi-Fi check; confirm: save verified USB serial to local/config.json; ask: make the headset on the cable show its USB debugging question again.')
    parser.add_argument('--wifi',action='store_true',help='With probe: also test wireless ADB reachability.')
    parser.add_argument('--another',action='store_true',help='The headset on the cable takes the place of the one this Manager knows (the earlier files are kept as .bak).')
    parser.add_argument('--serial',help='Headset serial number to confirm (required for --action confirm).')
    args=parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    if not args.execute:
        print(json.dumps({'inert':True,'probe':'read only','confirm':'explicit local identity save','pairing':'existing S4'}));return 0
    try:
        result=confirm(args.serial,another=args.another) if args.action=='confirm' else ask() if args.action=='ask' else probe(wifi=args.wifi,another=args.another)
        print(json.dumps({'success':True,'result':result}));return 0
    except Exception as error:
        print(json.dumps({'success':False,'error':str(error)}));return 1


if __name__=='__main__':raise SystemExit(main())
