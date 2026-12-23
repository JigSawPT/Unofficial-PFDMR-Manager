"""Finite PFDM controller-only IPC producer. Default mode is offline.

Does not register drivers, launch SteamVR, install HID/UMDF, read the keyboard,
or create/modify an HMD. --execute is an explicit live-input opt-in.
The optional command file is polled; non-neutral controls require
--allow-buttons and an unexpired expires_utc at most two seconds ahead.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
import queue
import threading
from pathlib import Path
import struct
import time

ROOT = Path(__file__).resolve().parent
NAMES = (r"Local\PFDMHIDMaestroVR", r"Local\PFDMHIDMaestroVR_InputEvent",
         r"Local\PFDMHIDMaestroVR_HapticEvent")
SIZE, MAGIC, ABI = 2380, 0x52564D48, 1


def default_runtime():
    """vrserver.exe of the SteamVR found from the registry and Steam libraries (StandaloneControl/steam_location.py)."""
    import sys
    folder = str(ROOT.parent / "StandaloneControl")
    if folder not in sys.path:
        sys.path.append(folder)
    import steam_location
    return str(steam_location.steamvr_folder() / "bin" / "win64" / "vrserver.exe")


HAND = struct.Struct("<I16fI3f4f")
STATUS = struct.Struct("<IIII3f4fQ")
assert HAND.size == 100 and STATUS.size == 52


def utc():
    return datetime.now(timezone.utc).isoformat()


def finite(value, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Control values must be finite numbers")
    value = float(value)
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"Control outside [{lo}, {hi}]")
    return value


def parse_hand(obj, allow_buttons):
    if not isinstance(obj, dict) or set(obj) - {"buttons", "trigger", "grip", "stick", "position", "orientation"}:
        raise ValueError("Unknown hand field")
    bits = obj.get("buttons", 0)
    if isinstance(bits, bool) or not isinstance(bits, int) or not 0 <= bits <= 255:
        raise ValueError("buttons must be a uint8 mask")
    trigger = finite(obj.get("trigger", 0), 0, 1)
    grip = finite(obj.get("grip", 0), 0, 1)
    stick = obj.get("stick", [0, 0])
    if not isinstance(stick, list) or len(stick) != 2:
        raise ValueError("stick must have two coordinates")
    axes = [trigger, grip, finite(stick[0], -1, 1), finite(stick[1], -1, 1)] + [0.0] * 12
    active = bool(bits or any(axes))
    if active and not allow_buttons:
        raise ValueError("Non-neutral controls require --allow-buttons")
    pos, quat = obj.get("position"), obj.get("orientation")
    valid = pos is not None or quat is not None
    if valid:
        if not isinstance(pos, list) or len(pos) != 3 or not isinstance(quat, list) or len(quat) != 4:
            raise ValueError("Pose requires position[3] and orientation[4], W first")
        pos = [finite(v, -20, 20) for v in pos]
        quat = [finite(v, -1, 1) for v in quat]
        if abs(sum(v*v for v in quat) - 1) > 0.002:
            raise ValueError("Orientation must be a normalized quaternion")
    else:
        pos, quat = [0.0] * 3, [1.0, 0.0, 0.0, 0.0]
    return HAND.pack(bits, *axes, int(valid), *pos, *quat), active


def pack_command(obj, allow_buttons=False):
    if not isinstance(obj, dict) or set(obj) - {"left", "right", "expires_utc"}:
        raise ValueError("Unknown command field")
    left, la = parse_hand(obj.get("left", {}), allow_buttons)
    right, ra = parse_hand(obj.get("right", {}), allow_buttons)
    if la or ra:
        expiry = datetime.fromisoformat(obj.get("expires_utc", "").replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            raise ValueError("expires_utc requires a timezone")
        remaining = (expiry - datetime.now(timezone.utc)).total_seconds()
        if remaining > 2:
            raise ValueError("Controls may be armed at most two seconds ahead")
        if remaining <= 0:
            return neutral_hand(left) + neutral_hand(right)
    return left + right


def neutral_hand(hand):
    vals = list(HAND.unpack(hand))
    vals[0] = 0
    vals[1:17] = [0.0] * 16
    return HAND.pack(*vals)


NEUTRAL = pack_command({})


def contract():
    return {"mode": "offline", "driver": "pfdm_hidmaestro", "names": NAMES,
            "section_size": SIZE, "magic": hex(MAGIC), "abi": ABI,
            "offsets": {"consumer_pid": 8, "config_seq": 16, "config": 24,
                        "input_seq": 56, "input_qpc": 60, "left": 68, "right": 168,
                        "haptic_head": 272, "haptic_ring": 280, "status": 2328},
            "hand_size": HAND.size, "status_size": STATUS.size,
            "controls": "button mask uint8; trigger/grip 0..1; stick -1..1",
            "pose": "candidate driver raw space, metres, +Y up, -Z forward, unit quaternion WXYZ; standing transform not established",
            "input_bits": {"system": 1, "a": 2, "a_touch": 4, "b": 8, "b_touch": 16,
                           "trigger_click": 32, "grip_click": 64, "stick_click": 128},
            "registered": False, "executed": False}


COMMAND_MUTEX_SOURCE = ROOT / "command_file_mutex.py"
COMMAND_MUTEX_SHA256 = "E8889C70BF55142F536A6BAD901E4470911900B7CC60824A88DD84A67CE44F0F"
_command_mutex_module = None

def command_file_mutex(path, timeout_ms=5):
    global _command_mutex_module
    if _command_mutex_module is None:
        if hashlib.sha256(COMMAND_MUTEX_SOURCE.read_bytes()).hexdigest().upper() != COMMAND_MUTEX_SHA256:
            raise RuntimeError("Command-file mutex dependency changed")
        spec = importlib.util.spec_from_file_location("pfdm_command_file_mutex", COMMAND_MUTEX_SOURCE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _command_mutex_module = module
    return _command_mutex_module.PathMutex(path, timeout_ms)


class SharedCommandReader:
    """Read an existing local command with READ|WRITE|DELETE sharing.

    One handle pins the old or new complete file across atomic replacement.
    Reads at most64KiB+1 sentinel byte; never creates or writes a command.
    """
    def __init__(self):
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self.k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p,
                                      W.DWORD, W.DWORD, W.HANDLE]
        self.k.CreateFileW.restype = W.HANDLE
        self.k.ReadFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
        self.k.ReadFile.restype = W.BOOL
        self.k.CloseHandle.argtypes = [W.HANDLE]
        self.k.CloseHandle.restype = W.BOOL
        self.requests = queue.Queue()
        self.stopped = threading.Event()
        self.worker = threading.Thread(target=self._worker, name="PFDMCommandFileReader", daemon=True)
        self.worker.start()

    def _worker(self):
        while True:
            request = self.requests.get()
            if request is None or self.stopped.is_set():
                return
            path, response = request
            try:
                result = (True, self._read_sync(path))
            except BaseException as exc:
                result = (False, exc)
            # Each request has a private response queue. A timed-out old read
            # can never be mistaken for a subsequent command. This thread
            # owns its file handle/buffer until _read_sync finally completes.
            response.put_nowait(result)

    def read(self, path, timeout=0.015):
        if self.stopped.is_set():
            raise RuntimeError("Command reader is closed")
        response = queue.Queue(maxsize=1)
        self.requests.put_nowait((path, response))
        try:
            ok, result = response.get(timeout=max(0, timeout))
        except queue.Empty:
            raise TimeoutError("Bounded command file read timed out") from None
        if not ok:
            raise result
        return result

    def close(self):
        self.stopped.set()
        self.requests.put_nowait(None)
        self.worker.join(timeout=0.005)

    def _read_sync(self, path):
        with command_file_mutex(path, 5):
            return self._read_shared_existing(path)

    def _read_shared_existing(self, path):
        handle = self.k.CreateFileW(str(path), 0x80000000, 0x1 | 0x2 | 0x4,
                                    None, 3, 0x80, None)
        if handle == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        try:
            buffer, count = C.create_string_buffer(65537), W.DWORD()
            if not self.k.ReadFile(handle, buffer, 65537, C.byref(count), None):
                raise C.WinError(C.get_last_error())
            if count.value > 65536:
                raise ValueError("Command exceeds64KiB")
            return buffer.raw[:count.value]
        finally:
            self.k.CloseHandle(handle)


def command_status_ready(status):
    # Same readiness predicate as the consumer, centralized so
    # a read retry cannot recover active input after readiness has disappeared.
    return bool(status and status["driver_active"] and status["hands_live"] == 3
                and status["hmd_valid"] and status["heartbeat_age"] is not None
                and 0 <= status["heartbeat_age"] < 2)


def read_command_with_neutral_retry(live, path, session_deadline, stop_file=None):
    retries = 0
    retry_deadline = min(session_deadline, time.monotonic() + 0.06)
    while True:
        if time.monotonic() >= session_deadline:
            raise TimeoutError("Session ended during command read")
        if stop_file is not None and stop_file.exists():
            raise RuntimeError("Stop requested during command read")
        if retries:
            if time.monotonic() >= retry_deadline:
                raise TimeoutError("Command read retry budget exhausted")
            if not live.runtime_live() or not command_status_ready(live.status()):
                raise RuntimeError("Runtime/controller/HMD readiness lost during command read retry")
        try:
            remaining = retry_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Command read budget exhausted")
            raw = live.read_command_bytes(path, timeout=min(0.01, remaining))
            if time.monotonic() >= retry_deadline:
                raise TimeoutError("Command read completed outside retry budget")
            return raw
        except OSError:
            # The old active command is never reused. If neutral publication
            # itself fails, propagate immediately to the outer finally/close.
            live.publish(NEUTRAL)
            if retries >= 3:
                raise
            retries += 1
            remaining = retry_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Command read retry budget exhausted")
            time.sleep(min(0.002, remaining))


class Win32:
    def __init__(self, expected_pid, expected_path, expected_created=None):
        if os.name != "nt" or C.sizeof(C.c_void_p) != 8:
            raise RuntimeError("Live mode requires Windows x64")
        artifact = json.loads((ROOT / "artifacts.json").read_text(encoding="utf-8-sig"))
        for rel in ("pfdm_ipc_atomic.dll", "package/pfdm_hidmaestro/bin/win64/driver_pfdm_hidmaestro.dll"):
            wanted = artifact["sha256"][rel]
            if hashlib.sha256((ROOT / rel).read_bytes()).hexdigest().lower() != wanted.lower():
                raise RuntimeError("Candidate hash mismatch: " + rel)
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self.atomic = C.CDLL(str(ROOT / "pfdm_ipc_atomic.dll"))
        self.atomic.PfdmCompareExchange64.argtypes = [C.c_void_p, C.c_longlong, C.c_longlong]
        self.atomic.PfdmCompareExchange64.restype = C.c_longlong
        self.atomic.PfdmExchange64.argtypes = [C.c_void_p, C.c_longlong]
        self.atomic.PfdmExchange64.restype = C.c_longlong
        self.atomic.PfdmExchange32.argtypes = [C.c_void_p, C.c_long]
        self.atomic.PfdmExchange32.restype = C.c_long
        self.atomic.PfdmBarrier.argtypes = []
        self.atomic.PfdmBarrier.restype = None
        for name, args, restype in (
            ("CreateFileMappingW", [W.HANDLE, C.c_void_p, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR], W.HANDLE),
            ("MapViewOfFile", [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t], C.c_void_p),
            ("UnmapViewOfFile", [C.c_void_p], W.BOOL),
            ("CreateEventW", [C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR], W.HANDLE),
            ("SetEvent", [W.HANDLE], W.BOOL), ("CloseHandle", [W.HANDLE], W.BOOL),
            ("OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            ("WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
            ("QueryFullProcessImageNameW", [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)], W.BOOL),
            ("ProcessIdToSessionId", [W.DWORD, C.POINTER(W.DWORD)], W.BOOL),
            ("QueryPerformanceCounter", [C.POINTER(C.c_longlong)], W.BOOL),
            ("QueryPerformanceFrequency", [C.POINTER(C.c_longlong)], W.BOOL),
            ("GetProcessTimes", [W.HANDLE, C.POINTER(W.FILETIME), C.POINTER(W.FILETIME),
                                 C.POINTER(W.FILETIME), C.POINTER(W.FILETIME)], W.BOOL)):
            fn = getattr(self.k, name)
            fn.argtypes, fn.restype = args, restype
        self.runtime, self.mapping, self.view, self.input_event, self.haptic_event = None, None, None, None, None
        self.owns = False
        try:
            self.runtime = self.k.OpenProcess(0x1000 | 0x100000, False, expected_pid)
            if not self.runtime:
                raise C.WinError(C.get_last_error())
            pathbuf, n = C.create_unicode_buffer(32768), W.DWORD(32768)
            if not self.k.QueryFullProcessImageNameW(self.runtime, 0, pathbuf, C.byref(n)):
                raise C.WinError(C.get_last_error())
            if os.path.normcase(os.path.abspath(pathbuf.value)) != os.path.normcase(os.path.abspath(expected_path)):
                raise RuntimeError("PID is not the expected SteamVR vrserver executable")
            ours, theirs = W.DWORD(), W.DWORD()
            if not self.k.ProcessIdToSessionId(os.getpid(), C.byref(ours)) or not self.k.ProcessIdToSessionId(expected_pid, C.byref(theirs)):
                raise C.WinError(C.get_last_error())
            if ours.value != theirs.value:
                raise RuntimeError("Local IPC requires consumer and SteamVR in the same session")
            creation, exit_time, kernel, user = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
            if not self.k.GetProcessTimes(self.runtime, C.byref(creation), C.byref(exit_time), C.byref(kernel), C.byref(user)):
                raise C.WinError(C.get_last_error())
            self.created = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            if expected_created is not None and self.created != expected_created:
                raise RuntimeError("SteamVR creation FILETIME does not match")
            qpf = C.c_longlong()
            if not self.k.QueryPerformanceFrequency(C.byref(qpf)):
                raise C.WinError(C.get_last_error())
            self.frequency = qpf.value
            self.mapping = self.k.CreateFileMappingW(W.HANDLE(-1), None, 4, 0, SIZE, NAMES[0])
            if not self.mapping:
                raise C.WinError(C.get_last_error())
            self.view = self.k.MapViewOfFile(self.mapping, 6, 0, 0, SIZE)
            if not self.view:
                raise C.WinError(C.get_last_error())
            magic, abi = struct.unpack("<II", C.string_at(self.view, 8))
            if magic not in (0, MAGIC) or (magic == MAGIC and abi != ABI):
                raise RuntimeError("Existing IPC has foreign magic/ABI")
            previous = self.atomic.PfdmCompareExchange64(self.view + 8, os.getpid(), 0)
            if previous != 0:
                raise RuntimeError(f"IPC already claimed by PID {previous}; no stale takeover")
            self.owns = True
            self.input_event = self.k.CreateEventW(None, False, False, NAMES[1])
            self.haptic_event = self.k.CreateEventW(None, False, False, NAMES[2])
            if not self.input_event or not self.haptic_event:
                raise C.WinError(C.get_last_error())
            C.memmove(self.view + 24, struct.pack("<8I", 3, 0, 0, 0, 0, 0, 0, 0), 32)
            self.atomic.PfdmExchange64(self.view + 16, self.qpc())
            C.memmove(self.view, struct.pack("<II", MAGIC, ABI), 8)
            self.atomic.PfdmBarrier()
            self.publish(NEUTRAL)
        except BaseException:
            self.close()
            raise

    def read_command_bytes(self, path, timeout=0.015):
        if not hasattr(self, "command_reader"):
            self.command_reader = SharedCommandReader()
        return self.command_reader.read(path, timeout)

    def qpc(self):
        value = C.c_longlong()
        if not self.k.QueryPerformanceCounter(C.byref(value)):
            raise C.WinError(C.get_last_error())
        return value.value

    def runtime_live(self):
        return self.k.WaitForSingleObject(self.runtime, 0) == 0x102

    def publish(self, hands):
        if not self.owns or self.atomic.PfdmCompareExchange64(self.view + 8, 0, 0) != os.getpid():
            raise RuntimeError("IPC ownership was lost")
        if len(hands) != 200:
            raise ValueError("Bad hand payload size")
        seq = struct.unpack("<I", C.string_at(self.view + 56, 4))[0]
        odd = (seq + 1) | 1
        self.atomic.PfdmExchange32(self.view + 56, C.c_long(odd).value)
        frame = struct.pack("<Q", self.qpc()) + hands
        C.memmove(self.view + 60, frame, 208)
        self.atomic.PfdmBarrier()
        self.atomic.PfdmExchange32(self.view + 56, C.c_long((odd + 1) & 0xffffffff).value)
        if not self.k.SetEvent(self.input_event):
            raise C.WinError(C.get_last_error())

    def status(self):
        for _ in range(4):
            first = struct.unpack("<I", C.string_at(self.view + 2328, 4))[0]
            self.atomic.PfdmBarrier()
            data = C.string_at(self.view + 2328, 52)
            self.atomic.PfdmBarrier()
            last = struct.unpack("<I", C.string_at(self.view + 2328, 4))[0]
            if first == last and not first & 1:
                vals = STATUS.unpack(data)
                return {"driver_active": vals[1], "hands_live": vals[2], "hmd_valid": bool(vals[3]),
                        "hmd_position": list(vals[4:7]), "hmd_orientation": list(vals[7:11]),
                        "heartbeat_age": (self.qpc() - vals[11]) / self.frequency if vals[11] else None}
        return None

    def close(self):
        if self.owns and self.view:
            try:
                self.publish(NEUTRAL)
                time.sleep(0.05)
            except BaseException:
                pass
            self.atomic.PfdmCompareExchange64(self.view + 8, 0, os.getpid())
            self.owns = False
        if self.view:
            self.k.UnmapViewOfFile(self.view)
            self.view = None
        for field in ("mapping", "input_event", "haptic_event", "runtime"):
            handle = getattr(self, field, None)
            if handle:
                self.k.CloseHandle(handle)
                setattr(self, field, None)
        reader = getattr(self, "command_reader", None)
        if reader is not None:
            reader.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--allow-buttons", action="store_true")
    parser.add_argument("--expected-vrserver-pid", type=int)
    parser.add_argument("--expected-vrserver-created-filetime", type=int)
    parser.add_argument("--vrserver-path", default=None)
    parser.add_argument("--duration-seconds", type=float, default=15)
    parser.add_argument("--command-file", type=Path)
    parser.add_argument("--stop-file", type=Path)
    args = parser.parse_args()
    if not 1 <= args.duration_seconds <= 43200:
        parser.error("duration must be 1..43200 seconds")
    if not args.execute:
        result = contract()
        if args.command_file:
            pack_command(json.loads(args.command_file.read_text(encoding="utf-8-sig")), args.allow_buttons)
            result["command_validated_offline"] = str(args.command_file.resolve())
        print(json.dumps(result, indent=2))
        return
    if not args.expected_vrserver_pid or not 0 < args.expected_vrserver_pid <= 0xffffffff:
        parser.error("--execute requires a valid --expected-vrserver-pid")
    for path in (args.command_file, args.stop_file):
        if path is not None and not path.is_absolute():
            parser.error("command/stop paths must be absolute")
    if args.stop_file and args.stop_file.exists():
        parser.error("stop file already exists")
    started = time.monotonic()
    deadline = started + args.duration_seconds
    live, ever_ready, last_report = None, False, 0.0
    try:
        live = Win32(args.expected_vrserver_pid, args.vrserver_path or default_runtime(), args.expected_vrserver_created_filetime)
        print(json.dumps({"utc": utc(), "event": "started", "pid": os.getpid(),
                          "vrserver_pid": args.expected_vrserver_pid, "vrserver_created": live.created}), flush=True)
        while time.monotonic() < deadline:
            now = time.monotonic()
            if not live.runtime_live():
                raise RuntimeError("Pinned SteamVR process ended")
            if args.stop_file and args.stop_file.exists():
                break
            status = live.status()
            ready = command_status_ready(status)
            if ready:
                ever_ready = True
            elif ever_ready or now - started > min(8, args.duration_seconds):
                raise RuntimeError("Controller/HMD/driver readiness lost or not reached")
            hands = NEUTRAL
            if ready and args.command_file:
                # Parse afresh so expiry neutralizes controls even if the file does not change.
                raw = read_command_with_neutral_retry(live, args.command_file, deadline, args.stop_file)
                if len(raw) > 65536:
                    raise ValueError("Command exceeds 64 KiB")
                hands = pack_command(json.loads(raw.decode("utf-8-sig")), args.allow_buttons)
            live.publish(hands)
            if now - last_report >= 0.5:
                print(json.dumps({"utc": utc(), "event": "status", "ready": ready, "status": status}), flush=True)
                last_report = now
            time.sleep(min(1 / 60, max(0, deadline - time.monotonic())))
        if not ever_ready:
            raise RuntimeError("No ready real HMD with both virtual hands was observed")
    finally:
        if live is not None:
            live.close()
        print(json.dumps({"utc": utc(), "event": "closed", "neutralization_requested": live is not None}), flush=True)


if __name__ == "__main__":
    main()
