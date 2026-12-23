"""What the headset uses while one of its settings was never written.

Android answers `null` for a setting nobody has changed yet, which is how a new headset starts. The headset's own code
then uses the values below (read in its VR runtime and framework, firmware 190), so `null` is not an unknown state.
Only `null` is replaced: an empty or odd answer is still a failed read.
"""
FIRMWARE = {
    'vr_tracking_enabled': '1',
    'xr_tracking_hand_enabled': '0',
    'xr_low_light_quality_enabled': '0',
    'xr_etfr_screen_enabled': '0',
    'xr_display_4k_mode': '0',
}


def effective(args, reply):
    """The reply to a shell command, with the headset's own default when the command read a setting never written."""
    if len(args) == 4 and args[:3] == ('settings', 'get', 'system') and isinstance(reply, str) and reply.strip() == 'null':
        return FIRMWARE.get(args[3], reply)
    return reply
