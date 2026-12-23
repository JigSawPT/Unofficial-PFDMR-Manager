"""Count short drops in the data the headset sends over Wi-Fi.

A ping every second misses them: with the radio in power save, and each time the headset looks for a Dream Box
(Wi-Fi Direct discovery, about every 7.5 s), the data stops or halves for a fraction of a second, which shows as a
stutter in a streamed picture. Method: the headset sends zeros over one plain TCP connection, this PC counts what
arrives in each 100 ms slot. A drop is a run of slots below half the median rate. Nothing is changed on the headset;
the sender is stopped at the end.
"""
import socket
import statistics
import subprocess
import time

PORT = 39218
SLOT = 0.1
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def summarize(rates):
    """From megabit-per-second values, one per 100 ms slot: median rate, low and empty slots, and drops (runs)."""
    if len(rates) < 20:
        raise ValueError('Too few samples to count drops.')
    median = statistics.median(rates)
    if median <= 0:
        raise ValueError('No data arrived from the headset.')
    low = [index for index, rate in enumerate(rates) if rate < median / 2]
    drops = [slot for number, slot in enumerate(low) if number == 0 or slot - low[number - 1] > 5]
    return {'seconds': round(len(rates) * SLOT), 'median_mbit': round(median), 'low_slots': len(low),
            'empty_slots': sum(1 for rate in rates if rate == 0), 'drops': len(drops)}


class CancelledError(Exception):
    """Raised when the caller cancels an active drop measurement."""


def receive(host, seconds, *, connect=socket.create_connection, clock=time.perf_counter, cancelled=None):
    """Megabits per second in each 100 ms slot for `seconds`."""
    if cancelled and cancelled():
        raise CancelledError('Connection test cancelled.')
    link = connect((host, PORT), timeout=10)
    rates, got = [], 0
    try:
        link.settimeout(.5)
        start = clock()
        slot_end = start + SLOT
        while clock() - start < seconds:
            if cancelled and cancelled():
                raise CancelledError('Connection test cancelled.')
            try:
                data = link.recv(1 << 20)
                if not data:
                    break
                got += len(data)
            except socket.timeout:
                pass
            now = clock()
            while now >= slot_end:
                rates.append(got * 8 / 1e6 / SLOT)
                got = 0
                slot_end += SLOT
    finally:
        link.close()
    return rates


def measure(session, host, seconds=20, *, popen=subprocess.Popen, sleep=time.sleep, receiver=receive, cancelled=None):
    """Drops in `seconds` of data sent by the headset. Returns the summary, or {'error': text} when it could not run."""
    if cancelled and cancelled():
        raise CancelledError('Connection test cancelled.')
    session.connect()
    sender = popen([str(session.adb), '-s', session.endpoint, 'shell', 'toybox nc -l -p %d < /dev/zero' % PORT],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        if cancelled:
            waited = 0.0
            while waited < 1.5:
                if cancelled():
                    raise CancelledError('Connection test cancelled.')
                step = min(0.25, 1.5 - waited)
                sleep(step)
                waited += step
        else:
            sleep(1.5)
        if receiver is receive:
            return summarize(receiver(host, seconds, cancelled=cancelled))
        return summarize(receiver(host, seconds))
    except CancelledError:
        raise
    except (OSError, ValueError) as error:
        return {'error': str(error)[:200]}
    finally:
        if sender.poll() is None:
            sender.kill()
        try:
            # The listener on the headset ends with its connection; this covers a connection that never opened.
            session.shell('pkill', '-f', 'nc -l -p %d' % PORT, check=False, timeout=8)
        except Exception:
            pass
