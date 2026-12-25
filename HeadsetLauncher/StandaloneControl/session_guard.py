"""A guard on the headset that puts hand tracking, head tracking and the infrared light back if the PC disappears.

When the PC goes away in the middle of a session (Wi-Fi gone, Windows shut down, the Manager
killed with its owner), the keep-awake lease (.tools/pfdm-awake-lease.sh) already puts back the tracking mode and the
presence sensor by itself. Hand tracking switched off by Motion controllers and the infrared light switched on by the
session option stayed changed until Take back. So did head tracking when the PC went away in the seconds in which a session
switches it off and on again (at the start with a controller awake, and to clear Lost Tracking): the lease puts it back only when
the lease itself changed it. This guard runs beside the lease with the same lifetime rules: it lives
while the owner (Mouse/owner.py) feeds it KEEPALIVE every 3 s; its input closing or 4 missed reads of 5 s end it and it
puts back, on the headset, only what the session changed: hand tracking and head tracking to 1 if they were 1 before and are
0 now, the infrared light to 0 if it was 0 before and is 1 now. A value the person changed in another direction is left alone.
The owner does not send RELEASE: it closes the input after its own last restoration, so a
restoration that failed is still repaired here and a clean end changes nothing (the script still understands RELEASE).

The lease itself is unchanged: it is a file whose hash is pinned in several places. This guard is a separate, smaller script that
plain Android settings commands are enough for, so it needs no firmware contract.

Best effort, like the presence keeper: if it does not start, the session goes on as before and says why in its report.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

HANDS = 'xr_tracking_hand_enabled'
TRACKING = 'vr_tracking_enabled'
LIGHT = 'xr_low_light_quality_enabled'
REMOTE_PREFIX = '/data/local/tmp/pfdm-session-guard-'

SCRIPT = r'''# PFDM session guard: hand tracking, head tracking and infrared light back if the PC disappears.
# Arguments, each as it was before the session (0, 1 or -): hand tracking, infrared light, head tracking.
set -u
hands_before="${1:-}"
light_before="${2:-}"
tracking_before="${3:--}"
period="${PFDM_GUARD_PERIOD:-5}"
case "$hands_before" in 0|1|-) ;; *) echo 'PFDM_GUARD_ERROR invalid_hands'; exit 2 ;; esac
case "$light_before" in 0|1|-) ;; *) echo 'PFDM_GUARD_ERROR invalid_light'; exit 2 ;; esac
case "$tracking_before" in 0|1|-) ;; *) echo 'PFDM_GUARD_ERROR invalid_tracking'; exit 2 ;; esac
case "$period" in ''|*[!0-9]*) echo 'PFDM_GUARD_ERROR invalid_period'; exit 2 ;; esac
case "$0" in /data/local/tmp/pfdm-session-guard-*) rm -f "$0" ;; esac
released=0
restore() {
    # When the PC side is ended at once, the input closes and a hang-up follows: it must not stop this half way.
    trap '' HUP INT TERM
    [ "$released" = 1 ] && return 0
    # Settings first, words after: the PC's end of the output may already be gone.
    if [ "$tracking_before" = 1 ] && [ "$(settings get system vr_tracking_enabled)" = 0 ]; then
        settings put system vr_tracking_enabled 1
    fi
    if [ "$hands_before" = 1 ] && [ "$(settings get system xr_tracking_hand_enabled)" = 0 ]; then
        settings put system xr_tracking_hand_enabled 1
    fi
    if [ "$light_before" = 0 ] && [ "$(settings get system xr_low_light_quality_enabled)" = 1 ]; then
        settings put system xr_low_light_quality_enabled 0
    fi
    echo "PFDM_GUARD_RESTORED hands=$(settings get system xr_tracking_hand_enabled) light=$(settings get system xr_low_light_quality_enabled) tracking=$(settings get system vr_tracking_enabled)"
}
trap restore EXIT
trap 'exit 0' HUP INT TERM
trap '' PIPE
echo "PFDM_GUARD_READY hands_before=$hands_before light_before=$light_before tracking_before=$tracking_before"
missed=0
cr="$(printf '\r')"
while true; do
    IFS= read -r -t "$period" command
    status=$?
    # The owner writes from Windows in text mode: each line reaches the headset ending in a carriage return.
    command="${command%"$cr"}"
    case "$status" in
        0)
            if [ "$command" = RELEASE ]; then released=1; echo 'PFDM_GUARD_RELEASED'; break; fi
            [ "$command" = KEEPALIVE ] && missed=0
            ;;
        1) break ;;
        *)
            if [ "$status" -gt 128 ]; then
                missed=$((missed + 1))
                if [ "$missed" -ge 4 ]; then echo 'PFDM_GUARD_ERROR keepalive_timeout' >&2; exit 1; fi
            else
                exit 1
            fi
            ;;
    esac
done
'''


def arguments(baseline):
    """The three values the guard puts back, from the owner's baseline: '-' where nothing is to be guarded."""
    hands = baseline.get('hands_setting')
    # low_light_planned: the owner read it and starts this guard before it switches the light on.
    light = baseline.get('low_light') if (baseline.get('low_light_set') or baseline.get('low_light_planned')) else None
    tracking = baseline.get('tracking')
    return tuple(value if value in ('0', '1') else '-' for value in (hands, light, tracking))


def start(device, helper, output, report, baseline, *, popen=subprocess.Popen, ready_seconds=4.0):
    """Push and start the guard; returns a handle for owner.keepalive_presence and release(), or None."""
    hands, light, tracking = arguments(baseline)
    info = report['session_guard'] = {'started': False, 'hands_before': hands, 'light_before': light, 'tracking_before': tracking}
    if hands != '1' and light != '0' and tracking != '1':
        info['reason'] = 'nothing-to-guard'
        return None
    raw_token = output.parent.name if output.name == 'owner' else output.name
    token = re.sub(r'[^A-Za-z0-9_-]', '', raw_token)[-32:] or str(os.getpid())
    remote = REMOTE_PREFIX + token + '-' + str(os.getpid()) + '.sh'
    info['remote'] = remote
    lines = []
    ready = threading.Event()
    proc = None

    def read(stream):
        try:
            for raw in stream:
                line = raw.strip()
                if line:
                    lines.append(line)
                    if line.startswith(('PFDM_GUARD_READY', 'PFDM_GUARD_ERROR')):
                        ready.set()
        finally:
            ready.set()

    try:
        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder) / 'pfdm-session-guard.sh'
            local.write_bytes(SCRIPT.encode('ascii'))
            device.adb('push', str(local), remote)
        proc = popen([str(helper.ADB), '-s', device.endpoint, 'shell', '-T', 'sh', remote, hands, light, tracking],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     text=True, encoding='utf-8', creationflags=helper.CREATE_NO_WINDOW)
        reader = threading.Thread(target=read, args=(proc.stdout,), daemon=True)
        reader.start()
        ready.wait(ready_seconds)
        if any(line.startswith('PFDM_GUARD_READY') for line in lines) and proc.poll() is None:
            info['started'] = True
            return {'proc': proc, 'lines': lines, 'reader': reader, 'lock': threading.Lock(), 'remote': remote}
        info['reason'] = next((line for line in lines if line.startswith('PFDM_GUARD_ERROR')), 'ready-timeout')
    except Exception as error:
        info['reason'] = repr(error)
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        device.shell('rm', '-f', remote)
    except Exception:
        pass
    info['lines'] = lines[-4:]
    return None


def finish(handle, report, *, seconds=5):
    """The owner's last restoration is done: close the guard's input (not RELEASE). What it
    puts back is only what is still as the session left it, so after a clean end it changes nothing."""
    proc = handle['proc']
    info = report.setdefault('session_guard', {})
    with handle['lock']:
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
    try:
        proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        info['finish_timeout'] = True
        try:
            proc.kill()
        except OSError:
            pass
    handle['reader'].join(timeout=2)
    lines = handle['lines']
    info['finished'] = proc.poll() is not None
    restored = next((line for line in reversed(lines) if line.startswith('PFDM_GUARD_RESTORED')), None)
    if restored:
        info['restored_on_headset'] = restored
    info['lines'] = lines[-4:]
