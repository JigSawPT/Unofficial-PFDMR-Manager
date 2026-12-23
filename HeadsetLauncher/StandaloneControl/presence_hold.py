"""steamlink_presence_hold: the headset stays awake when it is taken off while Steam Link runs.

Taken off with Steam Link open, the headset's presence sensor sends it to sleep and Steam Link pauses. With the switch on
the guard (steamlink_guard.py) holds the sensor off for as long as one Steam Link process runs, and puts it back when
that Steam Link ends, when the switch goes off, or when the PC disappears. Off by default. The sensor is the one the keep-awake lease (.tools/pfdm-awake-lease.sh) already holds during a session: the same
binder calls (`service call yvr_runtime 13` sets it, 14 reads it; 0 is off), checked on the same two firmware versions.

The script runs inside the headset beside Steam Link, like the session guard (session_guard.py): it lives while the
PC feeds it KEEPALIVE every 3 s, and its input closing or 4 missed reads of 5 s end it, so a Manager that was killed, a PC
that went away or a Wi-Fi that dropped all end in the same restoration as a clean end. The rules that keep the sensor from
being left off:
  - it only holds a sensor that was ON when it started, and puts back only what it changed: a sensor already off
    (a session's lease, the person's own choice) is never touched;
  - it does not start while a keep-awake lease runs (the session already holds the sensor);
  - a session that begins while this holds the sensor reads "off" as the value from before and would put "off" back when
    it ends: so when this ends it first waits (at most an hour) for that lease to end, and puts the sensor back after it.
Not covered: a script killed without warning (SIGKILL) or a headset that loses power in the middle; "Take back headset
control" sets the sensor on again, and a restart does too (not verified on a headset).

Best effort, like the keepers: if it does not start, Steam Link goes on as before and the guard's log says why."""
from collections import deque
import queue
import threading
import time

REMOTE_PREFIX = '/data/local/tmp/pfdm-presence-hold-'
KEEPALIVE_SECONDS = 3.0
PREFIX = 'PFDM_HOLD_'

SCRIPT = r'''# PFDM presence hold (steamlink_presence_hold): the presence sensor stays off while one Steam Link runs.
# Argument: the Steam Link process id. Settings first, words after: the PC's end of the output may already be gone.
set -u
p="${1:-}"
period="${PFDM_HOLD_PERIOD:-5}"
proc="${PFDM_HOLD_PROC:-/proc}"
case "$p" in ''|*[!0-9]*) echo 'PFDM_HOLD_ERROR invalid_pid'; exit 2 ;; esac
case "$period" in ''|*[!0-9]*) echo 'PFDM_HOLD_ERROR invalid_period'; exit 2 ;; esac
case "$0" in /data/local/tmp/pfdm-presence-hold-*) rm -f "$0" ;; esac
# The binder numbers were checked on these two versions only (the keep-awake lease does the same).
case "$(getprop ro.build.display.id)" in D3_4.7.0.190|D3_4.7.0.191) ;; *) echo 'PFDM_HOLD_ERROR firmware'; exit 1 ;; esac
sensor() {
    reply="$(service call yvr_runtime 14 2>/dev/null | tr -s '[:space:]' ' ')"
    case "$reply" in
        *'00000000 00000001'*) echo 1 ;;
        *'00000000 00000000'*) echo 0 ;;
        *) return 1 ;;
    esac
}
# A keep-awake lease of a session (the brackets keep this line from matching itself).
lease() { pgrep -f 'pfdm-awake-leas[e]|pfdm-frequency-awak[e]' >/dev/null 2>&1; }
previous="$(sensor)" || { echo 'PFDM_HOLD_ERROR cannot_read_sensor'; exit 1; }
if [ "$previous" != 1 ]; then echo 'PFDM_HOLD_SKIPPED sensor_already_off'; exit 0; fi
if lease; then echo 'PFDM_HOLD_SKIPPED session_running'; exit 0; fi
if [ ! -d "$proc/$p" ]; then echo 'PFDM_HOLD_SKIPPED steam_link_gone'; exit 0; fi
held=0
restore() {
    trap '' HUP INT TERM
    [ "$held" = 1 ] || return 0
    held=0
    # A session that began while the sensor was off read "off" as its value from before: let it end first.
    waited=0
    while lease && [ "$waited" -lt 1800 ]; do sleep 2; waited=$((waited + 1)); done
    if [ "$(sensor)" != 1 ]; then service call yvr_runtime 13 i32 1 >/dev/null; fi
    echo "PFDM_HOLD_RESTORED sensor=$(sensor || echo unknown)"
}
trap restore EXIT
trap 'exit 0' HUP INT TERM
trap '' PIPE
held=1
service call yvr_runtime 13 i32 0 >/dev/null
if [ "$(sensor)" != 0 ]; then echo 'PFDM_HOLD_ERROR cannot_hold'; exit 1; fi
echo "PFDM_HOLD_READY previous=1 pid=$p"
missed=0
cr="$(printf '\r')"
while true; do
    IFS= read -r -t "$period" command
    status=$?
    # The PC writes from Windows in text mode: each line reaches the headset ending in a carriage return.
    command="${command%"$cr"}"
    if [ ! -d "$proc/$p" ]; then echo 'PFDM_HOLD_ENDED steam_link_closed'; break; fi
    case "$status" in
        0)
            if [ "$command" = RELEASE ]; then echo 'PFDM_HOLD_ENDED released'; break; fi
            [ "$command" = KEEPALIVE ] && missed=0
            ;;
        1) echo 'PFDM_HOLD_ENDED pc_gone'; break ;;
        *)
            if [ "$status" -gt 128 ]; then
                missed=$((missed + 1))
                if [ "$missed" -ge 4 ]; then echo 'PFDM_HOLD_ENDED no_keepalive'; break; fi
            else
                echo 'PFDM_HOLD_ENDED read_error'; break
            fi
            ;;
    esac
    # Eye and motion callbacks can schedule sleep even with the sensor off: this renews their timers, as the lease does.
    service call yvr_runtime 13 i32 0 >/dev/null 2>&1 || { echo 'PFDM_HOLD_ENDED sensor_call_failed'; break; }
done
'''


def hold_event(line):
    """(word, rest) from one line of the script's output ('ready', 'skipped', 'error', 'ended', 'restored'), or None."""
    text = (line or '').strip()
    if not text.startswith(PREFIX):
        return None
    word, _, rest = text[len(PREFIX):].partition(' ')
    return word.lower(), rest.strip()


class Hold:
    """The PC side of one presence hold. push(script, remote) puts the script in the headset; start(remote, pid) gives the
    process (adb shell sh remote pid, input and output piped) whose lines are read in the background. KEEPALIVE goes in every
    KEEPALIVE_SECONDS from a thread of its own, so a slow round of the guard cannot make the headset think the PC is gone; when this
    process ends, in any way, the input closes and the headset puts the sensor back by itself."""

    def __init__(self, start, push, pid, tag='', clock=time.monotonic):
        self.pid = str(pid)
        self.remote = REMOTE_PREFIX + (tag + '-' if tag else '') + self.pid + '.sh'
        self.lines = queue.Queue()
        self.other = deque(maxlen=5)
        self.restored = None
        self.ended = None
        self._lock = threading.Lock()
        self._closing = threading.Event()
        push(SCRIPT, self.remote)
        self.started = clock()
        self._clock = clock
        self.process = start(self.remote, self.pid)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.writer = threading.Thread(target=self._keepalive, daemon=True)
        self.writer.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line.strip())
        except Exception:
            pass

    def _keepalive(self):
        while not self._closing.is_set():
            with self._lock:
                stdin = self.process.stdin
                if self._closing.is_set() or stdin is None or self.process.poll() is not None:
                    return
                try:
                    stdin.write('KEEPALIVE\n')
                    stdin.flush()
                except (OSError, ValueError):
                    return
            self._closing.wait(KEEPALIVE_SECONDS)

    def events(self):
        """[(word, rest), ...] read since the last call; 'restored' and 'ended' are kept in .restored and .ended."""
        found = []
        while not self.lines.empty():
            line = self.lines.get_nowait()
            event = hold_event(line)
            if event:
                if event[0] == 'restored':
                    self.restored = event[1]
                elif event[0] == 'ended':
                    self.ended = event[1]
                found.append(event)
            elif line:
                self.other.append(line[:200])
        return found

    def alive(self):
        return self.process.poll() is None

    def lifetime(self):
        return self._clock() - self.started

    @property
    def reason(self):
        code = self.process.poll()
        return ('exit ' + str(code) if code is not None else 'running') + (': ' + ' | '.join(self.other) if self.other else '')

    def release(self):
        """Close the headset's input: it puts the sensor back by itself and ends. Does not wait."""
        self._closing.set()
        with self._lock:
            try:
                if self.process.stdin is not None:
                    self.process.stdin.close()
            except (OSError, ValueError):
                pass

    def wait(self, seconds=8.0):
        """True when the script has ended and its last lines are read. A client that does not end in time is ended here: the
        headset's script still puts the sensor back when it sees its input gone."""
        try:
            self.process.wait(timeout=seconds)
        except Exception:
            try:
                self.process.terminate()
            except Exception:
                pass
            self.reader.join(1)
            return False
        self.reader.join(2)
        return True
