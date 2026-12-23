"""Pure parsers used by the PC VR supervisor; no transport, setters or process calls."""
import re


def parse_battery_property(raw, property_id):
    """Decode the batteryproperties TX1 reply without accepting an absent value as zero."""
    if property_id not in (1, 2, 4, 6):
        raise ValueError('Only charge-counter 1, current-now 2, capacity 4 and status 6 are permitted')
    words = []
    for line in raw.splitlines():
        match = re.match(r"\s*0x[0-9a-fA-F]+:\s*([^']*)", line)
        if match:
            words.extend(re.findall(r'\b[0-9a-fA-F]{8}\b', match[1]))
    if len(words) != 5:
        raise ValueError('Unexpected batteryproperties parcel word count')
    exception, result, present, low, high = (int(word, 16) for word in words)
    if (exception, result, present) != (0, 0, 1):
        raise ValueError('Battery property is unavailable or failed')
    unsigned = (high << 32) | low
    value = unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned
    if value == -(1 << 63):
        raise ValueError('Battery property contains the unavailable sentinel')
    if property_id == 4 and not 0 <= value <= 100:
        raise ValueError('HAL capacity is outside 0..100 percent')
    if property_id == 1 and value < 0:
        raise ValueError('HAL charge counter is negative')
    if property_id == 6 and value not in (1, 2, 3, 4, 5):
        raise ValueError('HAL charge status is outside the Android status enum')
    return {'property_id': property_id, 'value': value, 'exception': exception,
            'result': result, 'present': present, 'raw_parcel': raw}


def parse_usb(raw):
    manager = raw.split('port_manager={', 1)
    block = re.search(r'\bstatus=\{(.*?)\brole_combinations=', manager[1], re.S) if len(manager) == 2 else None
    result = {'raw': raw}
    if block:
        for key in ('connected', 'current_mode', 'power_role', 'data_role'):
            value = re.search(r'(?m)^\s*' + key + r'=(\S+)', block[1])
            result[key] = value[1] if value else None
    result['actual_role_known'] = all(result.get(k) is not None for k in ('connected', 'power_role', 'data_role'))
    return result
