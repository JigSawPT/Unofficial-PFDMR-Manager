"""Bounded, opt-in PFDM capture test: no PC window, no reboot, no CPU writes.

Without --execute it only prints the proposed plan and makes no device call.
Production launcher, helpers, display topology and Owl3D preferences are not edited.
The existing awake lease temporarily selects 3DoF and restores its prior values.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import statistics
import subprocess
import threading
import time
import uuid


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
INSPECTION = ROOT / ".tools" / "inspection"
ADB = ROOT / ".tools" / "android" / "platform-tools" / "adb.exe"
SCRCPY_FOLDER = ROOT / ".tools" / "scrcpy-win64-v5.0.1"
SCRCPY = SCRCPY_FOLDER / "scrcpy.exe"
TRANSPORT = ROOT / ".tools" / "HeadsetTransport.ps1"
LEASE = HERE / "pfdm-awake-lease.sh"
REMOTE_LEASE = "/data/local/tmp/pfdm-awake-lease-fw190.sh"
from functools import lru_cache


@lru_cache(maxsize=1)
def expected_serial():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pfdm_runtime_installation", ROOT / "HeadsetLauncher/StandaloneControl/installation_config.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    return config.load(ROOT)["HeadsetSerial"]


@lru_cache(maxsize=1)
def setting_defaults():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pfdm_runtime_defaults", ROOT / "HeadsetLauncher/StandaloneControl/setting_defaults.py")
    defaults = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(defaults)
    return defaults


def __getattr__(name):
    # Backward-compatible read for existing owner/readback callers; import is inert.
    if name == "EXPECTED_SERIAL":
        return expected_serial()
    raise AttributeError(name)
EXPECTED_FIRMWARE = "D3_4.7.0.190"
# The 191 maintenance update carries forward the 190 runtime contract. Keep the reviewed ABI artifact intact;
# observations and the running lease still bind to the actual firmware/boot.
SUPPORTED_FIRMWARES = (EXPECTED_FIRMWARE, "D3_4.7.0.191")
MUTEX_NAME = r"Local\PFDM_MR_Screen_USB"
TARGETS = (30, 60, 90)
MIN_BATTERY = 40
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# Deliberate fail-closed gate. Replaced only with the exact reviewed artifact hash.
BINDER_REVIEW = ROOT / ".tools/firmware-contracts/fw190/contract.json"
BINDER_REVIEW_SHA256 = "72EACE6DF57D601404BD5387A664CA47A35C543375BBF868C8C3A1071E16A5F0"
NATIVE_PARSER = ROOT / ".tools/firmware-contracts/fw190/native-parser.py"
NATIVE_PARSER_SHA256 = "1E6CFCD2C64B1E6BBCBD34DE704BBE8D526822E1D25CFF1FD98C70CA9A26AF8F"

def enforce_binder_review():
    if BINDER_REVIEW_SHA256 == "PENDING_REVIEW":
        raise RuntimeError("Execution blocked pending firmware190 Binder13/14 review.")
    if hashlib.sha256(BINDER_REVIEW.read_bytes()).hexdigest().upper() != BINDER_REVIEW_SHA256:
        raise RuntimeError("Firmware190 Binder review artifact changed.")
    review = json.loads(BINDER_REVIEW.read_text(encoding="utf-8-sig"))
    if (review.get("schema") != 2 or review.get("scope") != "firmware-abi" or review.get("firmware") != EXPECTED_FIRMWARE
            or review.get("static_contract_validated") is not True
            or review.get("system_jar_bytes_equal_to_reviewed_old_cache") is not True
            or review.get("get", {}).get("transaction") != 14
            or review.get("set", {}).get("transaction") != 13
            or review.get("set", {}).get("service_call_canonical_i32_values") != [0, 1]):
        raise RuntimeError("Firmware190 Binder contract schema/identity does not validate this lease.")

def read_native_context(device, expected=None, tracking=None):
    import importlib.util
    if hashlib.sha256(NATIVE_PARSER.read_bytes()).hexdigest().upper() != NATIVE_PARSER_SHA256:
        raise RuntimeError("Reviewed native parser changed.")
    spec = importlib.util.spec_from_file_location("fw190_native_parser", NATIVE_PARSER)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    raw = device.shell("dumpsys", "vrruntimeservice_native", "-d")
    native = module.parse_native(raw)
    target = expected or native["focus_app"]
    reason = module.native_guard(native, target["package"], target["pid"])
    if reason:
        raise RuntimeError("Native context invalid: "+reason)
    if tracking is not None and native["tracking_mode"] != tracking:
        raise RuntimeError("Native tracking mode does not match the requested setting.")
    return {"identity": target, "tracking_mode": native["tracking_mode"], "parsed": native, "raw": raw}


def utc() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def run_local(command: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True,
                          encoding="utf-8-sig", errors="replace", timeout=timeout,
                          creationflags=CREATE_NO_WINDOW)


class CaptureMutex:
    """Same Windows named mutex as .NET launcher; held by the main Python thread."""
    def __enter__(self):
        if os.name != "nt":
            raise RuntimeError("This test requires Windows.")
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.CreateMutexW.restype = wintypes.HANDLE
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.WaitForSingleObject.restype = wintypes.DWORD
        self.kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        self.kernel.ReleaseMutex.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.handle = self.kernel.CreateMutexW(None, False, MUTEX_NAME)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        status = self.kernel.WaitForSingleObject(self.handle, 0)
        if status not in (0, 0x80):  # WAIT_OBJECT_0, WAIT_ABANDONED
            self.kernel.CloseHandle(self.handle)
            self.handle = None
            raise RuntimeError("Another PFDM mirror/render session owns the mutex; nothing started.")
        self.abandoned = status == 0x80
        return self

    def __exit__(self, *_):
        if self.handle:
            self.kernel.ReleaseMutex(self.handle)
            self.kernel.CloseHandle(self.handle)
            self.handle = None


class Device:
    def __init__(self, endpoint: str, expected_firmware: str):
        if expected_firmware not in SUPPORTED_FIRMWARES:
            raise ValueError("Only the supported 190/191 firmware family is allowed.")
        self.endpoint = endpoint
        self.expected_firmware = expected_firmware
        self.firmware_latched = False
        self.expected_boot = None
        self.expected_serial = expected_serial()

    def adb(self, *arguments: str, timeout: float = 12) -> str:
        reply = run_local([str(ADB), "-s", self.endpoint, *arguments], timeout)
        if reply.returncode:
            raise RuntimeError(f"ADB failed ({reply.returncode}): {arguments!r}: {reply.stderr} {reply.stdout}")
        return reply.stdout.strip()

    def shell(self, *arguments: str, timeout: float = 12) -> str:
        return self.adb("shell", *arguments, timeout=timeout)

    def assert_identity(self) -> None:
        if self.shell("getprop", "ro.serialno") != self.expected_serial:
            raise RuntimeError("Headset identity mismatch; stopping.")
        firmware = self.shell("getprop", "ro.build.display.id")
        if not self.firmware_latched and firmware in SUPPORTED_FIRMWARES:
            self.expected_firmware = firmware
        if firmware != self.expected_firmware:
            raise RuntimeError("Headset firmware changed; review the lease before testing.")
        boot = self.setting("global", "boot_count")
        if not re.fullmatch(r"[0-9]+", boot):
            raise RuntimeError("Current boot count unavailable.")
        if self.expected_boot is None:
            self.expected_boot = boot
        elif boot != self.expected_boot:
            raise RuntimeError("Headset boot changed; do not restore another generation.")
        self.firmware_latched = True

    def battery(self) -> dict:
        raw = self.shell("dumpsys", "battery", timeout=8)
        result = {"time_utc": utc(), "raw": raw}
        for name, pattern in {
            "level": r"^\s*level:\s*(-?\d+)",
            "temperature_tenths_c": r"^\s*temperature:\s*(-?\d+)",
            "voltage_mv": r"^\s*voltage:\s*(-?\d+)",
            "charge_counter_uah": r"^\s*Charge counter:\s*(-?\d+)",
            "max_charging_current_ua": r"^\s*Max charging current:\s*(-?\d+)",
            "max_charging_voltage_uv": r"^\s*Max charging voltage:\s*(-?\d+)",
        }.items():
            match = re.search(pattern, raw, re.MULTILINE | re.IGNORECASE)
            if match:
                result[name] = int(match[1])
        for name in ("AC", "USB", "Wireless"):
            match = re.search(r"^\s*" + name + r" powered:\s*(true|false)", raw, re.MULTILINE)
            if match:
                result[name.lower() + "_powered"] = match[1] == "true"
        if "level" not in result:
            raise RuntimeError("Battery level unavailable; no safe capture can start.")
        if not 0 <= result["level"] <= 100:
            raise RuntimeError("Battery level is outside the expected range; no capture can start.")
        return result

    def guard_battery(self, snapshot: dict) -> None:
        if snapshot["level"] < MIN_BATTERY:
            raise RuntimeError(f"Battery {snapshot['level']}% is below the {MIN_BATTERY}% stop threshold.")

    def read_sensor(self) -> str:
        raw = self.shell("service", "call", "yvr_runtime", "14")
        match = re.search(r"\b00000000\s+0000000([01])\b", raw)
        if not match:
            raise RuntimeError("Unexpected presence-sensor reply: " + raw)
        return match[1]

    def setting(self, namespace: str, name: str) -> str:
        # A setting never written on this headset reads as the headset's own default, not as `null`.
        return setting_defaults().effective(("settings", "get", namespace, name),
                                            self.shell("settings", "get", namespace, name))

    def restore_setting(self, namespace: str, name: str, previous: str) -> bool:
        if self.setting(namespace, name) != previous:
            if previous == "null":
                self.shell("settings", "delete", namespace, name)
            else:
                self.shell("settings", "put", namespace, name, previous)
        return self.setting(namespace, name) == previous


def resolve_pinned_wifi() -> dict:
    """Reuse production discovery/pinning and cache refresh, without USB bootstrap.

    PFDM_CONNECTION=USB in the environment (set by the control window when Connection is USB) asks for the cable
    instead, so a session chosen as USB starts without the wireless link.
    """
    mode = 'USB' if os.environ.get('PFDM_CONNECTION') == 'USB' else 'WiFi'
    def literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"
    source = "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$ProgressPreference = 'SilentlyContinue'",
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)",
        "$expectedSerial = " + literal(expected_serial()),
        "$adbPath = " + literal(str(ADB)),
        "$wifiConfigPath = " + literal(str(ROOT / '.tools' / 'headset-wifi.json')),
        ". " + literal(str(TRANSPORT)),
        "$connection = Resolve-HeadsetConnection " + mode + " -DisableUsbBootstrap",
        "if (-not (Test-HeadsetIdentity $connection.Serial)) { throw 'Serial mismatch.' }",
        "$connection | ConvertTo-Json -Compress",
    ])
    encoded = base64.b64encode(source.encode("utf-16-le")).decode("ascii")
    powershell = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    reply = run_local([str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
                       "-WindowStyle", "Hidden", "-EncodedCommand", encoded], timeout=55)
    if reply.returncode:
        raise RuntimeError("Pinned Wi-Fi discovery failed: " + reply.stderr + " " + reply.stdout)
    connection = json.loads(reply.stdout)
    if not connection.get("Serial"):
        raise RuntimeError("Discovery returned no verified transport.")
    return connection


class AwakeLease:
    def __init__(self, device: Device, log_path: Path):
        self.device = device
        self.log_path = log_path
        self.process = None
        self.lines = queue.Queue()
        self.stop = threading.Event()
        self.keepalive = None
        self.error = None
        self.records = []
        self.ready = None

    def _read(self, stream, channel):
        try:
            for line in stream:
                self.records.append({"time_utc": utc(), "channel": channel, "line": line.rstrip()})
                if channel == "stdout":
                    self.lines.put(line.rstrip())
        finally:
            stream.close()

    def _keepalive(self):
        while not self.stop.wait(3):
            try:
                if self.process.poll() is not None:
                    raise RuntimeError("Awake lease exited unexpectedly.")
                self.process.stdin.write("KEEPALIVE\n")
                self.process.stdin.flush()
            except BaseException as exc:
                self.error = repr(exc)
                return

    def start(self):
        enforce_binder_review()
        self.device.assert_identity()
        self.device.adb("push", str(LEASE), REMOTE_LEASE)
        self.process = subprocess.Popen(
            [str(ADB), "-s", self.device.endpoint, "shell", "-T", "sh",
             REMOTE_LEASE, "0", self.device.expected_firmware, self.device.expected_serial, self.device.expected_boot],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=CREATE_NO_WINDOW)
        threading.Thread(target=self._read, args=(self.process.stdout, "stdout"), daemon=True).start()
        threading.Thread(target=self._read, args=(self.process.stderr, "stderr"), daemon=True).start()
        try:
            self.ready = self.lines.get(timeout=10)
        except queue.Empty:
            raise RuntimeError("Awake lease did not confirm readiness within 10 seconds.")
        if not re.fullmatch(r"PFDM_AWAKE_READY previous=[01] current=0 tracking_previous=(0|1|null) tracking_current=0", self.ready):
            raise RuntimeError("Unexpected awake-lease reply: " + self.ready)
        self.process.stdin.write("KEEPALIVE\n")
        self.process.stdin.flush()
        self.keepalive = threading.Thread(target=self._keepalive, daemon=True)
        self.keepalive.start()

    def assert_alive(self):
        if self.error or self.process is None or self.process.poll() is not None:
            raise RuntimeError("Awake lease lost: " + str(self.error))

    def release(self) -> dict:
        self.stop.set()
        if self.keepalive:
            self.keepalive.join(timeout=1)
        release_error = None
        forced_client_exit = False
        if self.process:
            try:
                if self.process.poll() is None:
                    self.process.stdin.write("RELEASE\n")
                    self.process.stdin.flush()
                    self.process.stdin.close()
                self.process.wait(timeout=8)
            except BaseException as exc:
                release_error = repr(exc)
                if self.process.poll() is None:
                    forced_client_exit = True
                    self.process.terminate()  # Only this test's local ADB client; never adbd/server.
                    try:
                        self.process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        release_error += "; local lease client did not exit"
        time.sleep(0.2)
        write_json(self.log_path, {"ready": self.ready, "records": self.records,
                                  "release_error": release_error,
                                  "forced_local_client_exit": forced_client_exit})
        return {"release_error": release_error, "forced_local_client_exit": forced_client_exit,
                "restored_line_observed": any("PFDM_AWAKE_RESTORED" in r["line"] for r in self.records)}


def stop_owned_capture(process: subprocess.Popen | None) -> None:
    if process and process.poll() is None:
        process.terminate()  # Only the scrcpy process created by this test.
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def capture_one(device: Device, lease: AwakeLease, geometry: dict,
                target: int, seconds: int, folder: Path) -> dict:
    before = device.battery()
    device.guard_battery(before)
    stage = {"target_fps": target, "requested_seconds": seconds, "battery_before": before,
             "battery_during": [], "recording": str(folder / f"target-{target}.mkv")}
    arguments = [str(SCRCPY), f"--serial={device.endpoint}", f"--display-id={geometry['display_id']}",
                 "--no-audio", "--stay-awake", "--keep-active", "--no-clipboard-autosync",
                 "--video-codec=h264", "--video-bit-rate=8M", f"--max-fps={target}",
                 f"--crop={geometry['eye_width']}:{geometry['eye_height']}:0:0", "--max-size=720",
                 "--mouse=disabled", "--keyboard=disabled", "--gamepad=disabled", "--no-terminal-title", "--turn-screen-off", "--no-playback", "--no-window",
                 "--record-format=mkv", f"--record={stage['recording']}", f"--time-limit={seconds}"]
    stage["command"] = arguments
    stage["started_utc"] = utc()
    process = None
    environment = os.environ.copy()
    environment["ADB"] = str(ADB)
    environment["SCRCPY_SERVER_PATH"] = str(SCRCPY_FOLDER / "scrcpy-server")
    started = time.monotonic()
    last_battery = started
    try:
        with (folder / f"target-{target}.stdout.log").open("wb") as stdout, (folder / f"target-{target}.stderr.log").open("wb") as stderr:
            process = subprocess.Popen(arguments, cwd=str(SCRCPY_FOLDER), env=environment,
                                       stdout=stdout, stderr=stderr, creationflags=CREATE_NO_WINDOW)
            while process.poll() is None:
                lease.assert_alive()
                if time.monotonic() - started > seconds + 15:
                    raise RuntimeError("scrcpy exceeded its bounded recording window.")
                if time.monotonic() - last_battery >= 5:
                    sample = device.battery()
                    stage["battery_during"].append(sample)
                    device.guard_battery(sample)
                    last_battery = time.monotonic()
                time.sleep(0.2)
            stage["exit_code"] = process.returncode
            if process.returncode:
                raise RuntimeError(f"scrcpy target {target} exited with code {process.returncode}.")
    except BaseException as exc:
        stage["error"] = repr(exc)
        raise
    finally:
        try:
            stop_owned_capture(process)
        except BaseException as exc:
            stage["capture_cleanup_error"] = repr(exc)
            if "error" not in stage:
                stage["error"] = repr(exc)
        stage["elapsed_wall_seconds"] = time.monotonic() - started
        stage["ended_utc"] = utc()
        try:
            stage["battery_after"] = device.battery()
            device.guard_battery(stage["battery_after"])
        except BaseException as exc:
            stage["battery_after_error"] = repr(exc)
            if "error" not in stage:
                stage["error"] = repr(exc)
        write_json(folder / f"target-{target}.capture.json", stage)
    if stage.get("error"):
        raise RuntimeError(stage["error"])
    return stage


def percentile(values: list[float], fraction: float):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def timing_summary(timestamps: list[float]) -> dict:
    gaps = [b - a for a, b in zip(timestamps, timestamps[1:])]
    span = timestamps[-1] - timestamps[0] if len(timestamps) > 1 else 0
    return {"frames": len(timestamps), "pts_span_seconds": span,
            "frames_per_pts_second": (len(timestamps) - 1) / span if span > 0 else None,
            "duplicate_or_backward_pts": sum(g <= 0 for g in gaps),
            "gap_ms_median": statistics.median(gaps) * 1000 if gaps else None,
            "gap_ms_p95": percentile(gaps, .95) * 1000 if gaps else None,
            "gap_ms_p99": percentile(gaps, .99) * 1000 if gaps else None,
            "gap_ms_max": max(gaps) * 1000 if gaps else None,
            "gaps_over_33_34_ms": sum(g > .03334 for g in gaps),
            "gaps_over_66_67_ms": sum(g > .06667 for g in gaps)}


def analyze_recording(stage: dict, ffprobe: str, ffmpeg: str, folder: Path) -> dict:
    target = stage["target_fps"]
    path = stage["recording"]
    probe_command = [ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames",
                     "-show_streams", "-show_frames", "-show_format", "-show_entries",
                     "stream=codec_name,width,height,time_base,avg_frame_rate,r_frame_rate,nb_frames,nb_read_frames,duration:format=duration:frame=best_effort_timestamp_time,pts_time,pkt_duration_time",
                     "-of", "json", path]
    probe = run_local(probe_command, timeout=60)
    (folder / f"target-{target}.ffprobe.json").write_text(probe.stdout, encoding="utf-8")
    if probe.returncode:
        raise RuntimeError("FFprobe failed: " + probe.stderr)
    data = json.loads(probe.stdout)
    timestamps = []
    for frame in data.get("frames", []):
        value = frame.get("best_effort_timestamp_time", frame.get("pts_time"))
        if value is not None:
            timestamps.append(float(value))
    md5_path = folder / f"target-{target}.framemd5"
    md5_command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path,
                   "-map", "0:v:0", "-an", "-sn", "-dn", "-fps_mode", "passthrough",
                   "-f", "framemd5", str(md5_path)]
    md5 = run_local(md5_command, timeout=90)
    if md5.returncode:
        raise RuntimeError("FFmpeg framemd5 failed: " + md5.stderr)
    hashes = [line.rsplit(",", 1)[-1].strip() for line in md5_path.read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.startswith("#")]
    same_adjacent = sum(a == b for a, b in zip(hashes, hashes[1:]))
    steady = [t for t in timestamps if timestamps and timestamps[0] + 1 <= t <= timestamps[-1] - 1]
    result = {"target_fps": target, "streams": data.get("streams", []),
              "format": data.get("format", {}), "full": timing_summary(timestamps),
              "steady_trim_one_second_each_end": timing_summary(steady),
              "decoded_hash_frames": len(hashes), "global_distinct_decoded_hashes": len(set(hashes)),
              "exact_adjacent_duplicates": same_adjacent,
              "adjacent_pixel_changes": max(0, len(hashes) - 1 - same_adjacent),
              "frame_count_matches_hash_count": len(timestamps) == len(hashes),
              "probe_command": probe_command, "framemd5_command": md5_command,
              "semantic_distinct_frame_rate": None,
              "limits": ["No PC presentation was measured: capture is intentionally headless.",
                         "PTS and hashes do not measure end-to-end latency or physical display Hz.",
                         "Different decoded hashes can reflect compression noise, not new semantic content.",
                         "Global hash uniqueness undercounts legitimate repeated animation cycles.",
                         "No controlled frame-ID stimulus was installed or started.",
                         "Battery samples are a guard and context, not an energy comparison."]}
    write_json(folder / f"target-{target}.analysis.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Actually run the reviewed headset test.")
    parser.add_argument("--seconds", type=int, choices=(15, 20), default=20)
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({"executed": False, "targets": TARGETS, "seconds_each": args.seconds,
                          "maximum_recorded_seconds": 3 * args.seconds,
                          "mode": "WiFi / H264 8M / one eye max720 / no window",
                          "minimum_battery": MIN_BATTERY,
                          "instruction": "Review the source; use --execute only when approved."}, indent=2))
        return 0
    raise RuntimeError("Library-only runtime: use headset-control.py or the supervised launcher; original three-target main remains disabled.")
    if os.name != "nt":
        raise RuntimeError("Windows is required.")
    for path in (ADB, SCRCPY, TRANSPORT, LEASE, SCRCPY_FOLDER / "scrcpy-server"):
        if not path.is_file():
            raise FileNotFoundError(path)
    ffprobe, ffmpeg = shutil.which("ffprobe.exe"), shutil.which("ffmpeg.exe")
    if not ffprobe or not ffmpeg:
        raise RuntimeError("Local FFprobe and FFmpeg are required; nothing will be installed.")
    folder = INSPECTION / ("headless-fps-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8])
    folder.mkdir(parents=True, exist_ok=False)
    summary = {"started_utc": utc(), "expected_serial": expected_serial(),
               "expected_firmware": EXPECTED_FIRMWARE, "targets": TARGETS,
               "seconds_each": args.seconds, "minimum_battery": MIN_BATTERY,
               "stages": [], "restoration_errors": [], "test_error": None,
               "files": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (SCRCPY, TRANSPORT, LEASE)},
               "ffprobe": ffprobe, "ffmpeg": ffmpeg}
    device, lease, baseline = None, None, None
    with CaptureMutex() as mutex:
        summary["mutex_abandoned"] = mutex.abandoned
        try:
            connection = resolve_pinned_wifi()
            summary["connection"] = connection
            device = Device(connection["Serial"])
            device.assert_identity()
            battery = device.battery()
            device.guard_battery(battery)
            baseline = {"time_utc": utc(), "battery": battery, "sensor": device.read_sensor(),
                        "tracking": device.setting("system", "vr_tracking_enabled"),
                        "stay_awake": device.setting("global", "stay_on_while_plugged_in"),
                        "power_dump": device.shell("dumpsys", "power")}
            if baseline["tracking"] not in ("0", "1", "null"):
                raise RuntimeError("Unknown tracking baseline; nothing changed.")
            write_json(folder / "baseline.json", baseline)
            lease = AwakeLease(device, folder / "lease.json")
            lease.start()
            display = device.shell("dumpsys", "display")
            (folder / "display-before.txt").write_text(display, encoding="utf-8")
            match = re.search(r'mBaseDisplayInfo=DisplayInfo\{"com\.yvr\.spatialhome", displayId (\d+),[^\r\n]*?\breal (\d+) x (\d+),', display)
            if not match or int(match[2]) % 2:
                raise RuntimeError("Expected native two-eye Home display geometry was not found.")
            geometry = {"display_id": int(match[1]), "pair_width": int(match[2]),
                        "pair_height": int(match[3]), "eye_width": int(match[2]) // 2,
                        "eye_height": int(match[3])}
            summary["geometry"] = geometry
            for target in TARGETS:
                device.assert_identity()
                summary["stages"].append(capture_one(device, lease, geometry, target, args.seconds, folder))
        except BaseException as exc:
            summary["test_error"] = repr(exc)
        finally:
            if lease:
                try:
                    summary["lease_release"] = lease.release()
                except BaseException as exc:
                    summary["restoration_errors"].append("lease_release: " + repr(exc))
            restoration_identity_verified = False
            if device and baseline:
                try:
                    device.assert_identity()
                    restoration_identity_verified = True
                except BaseException as exc:
                    summary["restoration_errors"].append("identity_before_restore: " + repr(exc))
            if device and baseline and restoration_identity_verified:
                # Restore each independent value even when another restoration fails.
                for namespace, name, previous in (
                        ("system", "vr_tracking_enabled", baseline["tracking"]),
                        ("global", "stay_on_while_plugged_in", baseline["stay_awake"])):
                    try:
                        if not device.restore_setting(namespace, name, previous):
                            raise RuntimeError("restoration did not verify")
                    except BaseException as exc:
                        summary["restoration_errors"].append(name + ": " + repr(exc))
                try:
                    if device.read_sensor() != baseline["sensor"]:
                        device.shell("service", "call", "yvr_runtime", "13", "i32", baseline["sensor"])
                    if device.read_sensor() != baseline["sensor"]:
                        raise RuntimeError("presence sensor restoration did not verify")
                except BaseException as exc:
                    summary["restoration_errors"].append("sensor: " + repr(exc))
                try:
                    summary["final_battery"] = device.battery()
                    (folder / "power-after-release.txt").write_text(device.shell("dumpsys", "power"), encoding="utf-8")
                except BaseException as exc:
                    summary["restoration_errors"].append("final_readback: " + repr(exc))
            summary["device_phase_ended_utc"] = utc()
            write_json(folder / "summary.json", summary)
    # Post-processing happens only after release/restoration, with no active awake lease.
    analyses = []
    for stage in summary["stages"]:
        try:
            analyses.append(analyze_recording(stage, ffprobe, ffmpeg, folder))
        except BaseException as exc:
            analyses.append({"target_fps": stage["target_fps"], "analysis_error": repr(exc)})
    summary["analyses"] = analyses
    summary["finished_utc"] = utc()
    write_json(folder / "summary.json", summary)
    print(json.dumps({"result_folder": str(folder), "test_error": summary["test_error"],
                      "restoration_errors": summary["restoration_errors"],
                      "analysis_count": len(analyses)}, ensure_ascii=False, indent=2))
    return 1 if summary["test_error"] or summary["restoration_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
