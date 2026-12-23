"""Where a session's first minute goes, for the response-time work.

Off unless the file HeadsetLauncher/state/trace-startup exists. Then a daemon thread reads every thread's Python stack
every 50 ms for the first 60 s (or as many seconds as the flag file says) and writes startup-samples.txt in the session's
run folder as it goes (every 0.5 s): one line per thread per sample, "seconds<TAB>thread<TAB>outer;...;inner"
(file:function:line). Nothing else changes, nothing is sent anywhere.
"""
import sys
import threading
import time
from pathlib import Path

FLAG = Path(__file__).resolve().parents[1] / 'state' / 'trace-startup'
INTERVAL, DURATION, DEPTH = .05, 60, 12


def _stack(frame):
    parts = []
    while frame is not None and len(parts) < DEPTH:
        code = frame.f_code
        parts.append(Path(code.co_filename).name + ':' + code.co_name + ':' + str(frame.f_lineno))
        frame = frame.f_back
    return ';'.join(reversed(parts))


def start(run_folder, flag=FLAG):
    """Start sampling when the flag file exists; returns the thread, or None."""
    if run_folder is None or not Path(flag).is_file():
        return None
    try:
        duration = float(Path(flag).read_text(encoding='utf-8').strip() or DURATION)
    except (OSError, ValueError):
        duration = DURATION
    path = Path(run_folder) / 'startup-samples.txt'

    def sample():
        # Written every 0.5 s, so a session that is ended from outside still leaves what was sampled.
        began, me, names, lines, flushed = time.monotonic(), threading.get_ident(), {}, [], time.monotonic()
        while (now := time.monotonic() - began) < duration:
            names.update((t.ident, t.name) for t in threading.enumerate())
            for ident, frame in sys._current_frames().items():
                if ident != me:
                    lines.append('%.2f\t%s\t%s' % (now, names.get(ident, ident), _stack(frame)))
            if time.monotonic() - flushed >= .5 or now + INTERVAL >= duration:
                try:
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(''.join(line + '\n' for line in lines))
                except OSError:
                    pass
                lines, flushed = [], time.monotonic()
            time.sleep(INTERVAL)

    thread = threading.Thread(target=sample, name='startup-sampler', daemon=True)
    thread.start()
    return thread
