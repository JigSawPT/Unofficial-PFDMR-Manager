# One explicit Start preflight. Does not keep the headset awake or change settings.
param(
    [string]$Endpoint,
    [Parameter(Mandatory=$true)][string]$ExpectedSerial,
    [string]$OwnerPid,
    [string]$OwnerFileTime,
    [string]$OwnerImage,
    [string]$OwnerSha256,
    [string]$DeadlineMilliseconds = '11000'
)
$wakeClock = [Diagnostics.Stopwatch]::StartNew()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

$wakeSource = @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace PfdmStartWake {
    public sealed class Report {
        public bool Success = false;
        public bool CleanupConfirmed = false;
        public bool Awakened = false;
        public string Before = "Unknown";
        public string After = "Unknown";
        public string Message = "";
        public List<string> Errors = new List<string>();
        public string Serial = "";
        public string Firmware = "";
        public string ReviewedFirmware = Policy.ReviewedFirmware;
        public string BootCount = "";
        public string Endpoint = "";
    }

    public static class Policy {
        // The190 reference remains the reviewed ABI;191 is explicitly carried forward.
        public const string ReviewedFirmware = "D3_4.7.0.190";
        public static bool SupportedFirmware(string firmware) {
            return firmware == ReviewedFirmware || firmware == "D3_4.7.0.191";
        }
        public static string PhysicalPower(string raw) {
            string[] blocks = Regex.Split(raw ?? "", @"(?m)(?=^(?:Virtual )?Display [0-9]+[ \t]*\r?$)");
            int internalCount = 0;
            string found = "Unknown";
            foreach (string block in blocks) {
                if (!Regex.IsMatch(block, @"\ADisplay [0-9]+[ \t]*\r?\n")) continue;
                if (!Regex.IsMatch(block, @"(?m)^[ \t]*connectionType=Internal[ \t]*\r?$")) continue;
                ++internalCount;
                MatchCollection modes = Regex.Matches(block, @"(?m)^[ \t]*powerMode=(\w+)[ \t]*\r?$" );
                if (modes.Count != 1) throw new InvalidOperationException("Physical display power mode is missing or ambiguous.");
                found = modes[0].Groups[1].Value;
            }
            if (internalCount != 1 || (found != "On" && found != "Off"))
                throw new InvalidOperationException("Exactly one Internal physical display with power On/Off is required.");
            return found;
        }
        // Waking only reads the display state and sends KEYCODE_WAKEUP: no VR runtime contract, so
        // any firmware that reports a plain version string is accepted and pinned for this run.
        public static void Identity(string serial, string firmware, string expectedSerial) {
            if (String.IsNullOrEmpty(expectedSerial) || !Regex.IsMatch(expectedSerial, @"\A[A-Za-z0-9._-]{1,80}\z") ||
                !String.Equals(serial, expectedSerial, StringComparison.Ordinal) ||
                !Regex.IsMatch(firmware ?? "", @"\A[A-Za-z0-9._-]{1,80}\z"))
                throw new InvalidOperationException("The headset serial/firmware does not match the pinned device.");
        }
        public static void Generation(string firmware, string boot, string expectedFirmware, string expectedBoot) {
            if (!Regex.IsMatch(boot ?? "", @"\A[0-9]+\z")) throw new InvalidOperationException("The headset boot count is unknown.");
            if ((expectedFirmware != null && !String.Equals(firmware, expectedFirmware, StringComparison.Ordinal)) ||
                (expectedBoot != null && !String.Equals(boot, expectedBoot, StringComparison.Ordinal)))
                throw new InvalidOperationException("The headset firmware or boot changed during preparation.");
        }
        public static bool NeedsWake(string before) {
            if (before != "On" && before != "Off") throw new InvalidOperationException("Unknown physical panel state; wake refused.");
            return before == "Off";
        }
        public static void OwnerIdentity(ulong actualTime, ulong expectedTime, string actualImage, string expectedImage) {
            if (actualTime != expectedTime || !String.Equals(actualImage, expectedImage, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("The GUI PID/FILETIME/image identity changed.");
        }
    }

    internal static class Native {
        [StructLayout(LayoutKind.Sequential)] internal struct FileTime { public uint Low, High; }
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern bool GetProcessTimes(IntPtr handle, out FileTime created, out FileTime exited, out FileTime kernel, out FileTime user);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] internal static extern bool QueryFullProcessImageName(IntPtr handle, uint flags, StringBuilder path, ref uint size);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern bool TerminateProcess(IntPtr handle, uint code);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern bool CloseHandle(IntPtr handle);
    }

    // Each redirected channel has a fixed capture bound and is drained independently.
    internal sealed class BoundedReader {
        private readonly StreamReader reader;
        private readonly StringBuilder text = new StringBuilder();
        private readonly Thread thread;
        internal volatile bool Overflow;
        internal volatile bool Done;
        internal Exception Error;
        internal BoundedReader(StreamReader stream) {
            reader = stream;
            thread = new Thread(Read); thread.IsBackground = true; thread.Start();
        }
        private void Read() {
            try {
                char[] buffer = new char[2048]; int count;
                while ((count = reader.Read(buffer, 0, buffer.Length)) != 0) {
                    lock (text) {
                        int room = 262144 - text.Length;
                        if (count > room) Overflow = true;
                        if (room > 0) text.Append(buffer, 0, Math.Min(room, count));
                    }
                }
            } catch (Exception e) { Error = e; }
            finally { Done = true; }
        }
        internal string Value { get { lock (text) { return text.ToString(); } } }
    }

    public sealed class Preparation : IDisposable {
        private readonly Stopwatch clock;
        private readonly int deadline;
        private readonly string endpoint, ownerImage, ownerHash, adb;
        private readonly uint ownerPid;
        private readonly ulong ownerTime;
        private IntPtr owner = IntPtr.Zero;
        private FileStream ownerFile, adbFile;
        private Mutex capture;
        private bool held;
        private int clientsStarted, clientExitsConfirmed;
        private string bootCount, firmware;
        private readonly string expectedSerial;
        private bool guardsDisposed, guardCleanupFailed;
        public bool CleanupConfirmed {
            get { return guardsDisposed && !guardCleanupFailed && clientsStarted == clientExitsConfirmed; }
        }
        private const string AdbSha256 = "B4A6B455702684652CCCF7B46258B29E653538904359A58FD4931CF3EF286B3F";

        public Preparation(string project, string endpointValue, string pidValue, string timeValue,
                           string imageValue, string hashValue, string deadlineValue, Stopwatch timer, string serialValue) {
            clock = timer;
            if (String.IsNullOrEmpty(serialValue) || !Regex.IsMatch(serialValue, @"\A[A-Za-z0-9._-]{1,80}\z")) throw new ArgumentException("Explicit authorized serial required.");
            expectedSerial = serialValue;
            if (!Int32.TryParse(deadlineValue, NumberStyles.None, CultureInfo.InvariantCulture, out deadline) || deadline < 10000 || deadline > 12000)
                throw new ArgumentException("DeadlineMilliseconds must be between 10000 and 12000.");
            if (String.IsNullOrEmpty(endpointValue) || !Regex.IsMatch(endpointValue, @"\A[A-Za-z0-9_.:-]{1,255}\z"))
                throw new ArgumentException("An explicit resolved endpoint is required.");
            endpoint = endpointValue;
            if (!UInt32.TryParse(pidValue, NumberStyles.None, CultureInfo.InvariantCulture, out ownerPid) || ownerPid == 0 ||
                !UInt64.TryParse(timeValue, NumberStyles.None, CultureInfo.InvariantCulture, out ownerTime) || ownerTime == 0)
                throw new ArgumentException("Exact positive GUI PID and FILETIME are required.");
            if (String.IsNullOrEmpty(imageValue) || !Regex.IsMatch(imageValue, @"\A[A-Za-z]:[\\/]"))
                throw new ArgumentException("The GUI image must be an absolute local path.");
            ownerImage = Path.GetFullPath(imageValue);
            if (String.IsNullOrEmpty(hashValue) || !Regex.IsMatch(hashValue, @"\A[0-9A-Fa-f]{64}\z"))
                throw new ArgumentException("The exact GUI SHA256 is required.");
            ownerHash = hashValue.ToUpperInvariant();
            adb = Path.GetFullPath(Path.Combine(project, @".tools\android\platform-tools\adb.exe"));
        }

        private void Budget() {
            if (clock.ElapsedMilliseconds >= deadline) throw new TimeoutException("Headset preparation exceeded its global deadline.");
        }
        private void OwnerAlive() {
            Budget();
            if (owner == IntPtr.Zero || Native.WaitForSingleObject(owner, 0) != 258)
                throw new InvalidOperationException("The pinned GUI is no longer running.");
            Native.FileTime created, exited, kernel, user;
            if (!Native.GetProcessTimes(owner, out created, out exited, out kernel, out user)) throw new Win32Exception(Marshal.GetLastWin32Error());
            uint length = 32768; StringBuilder path = new StringBuilder((int)length);
            if (!Native.QueryFullProcessImageName(owner, 0, path, ref length)) throw new Win32Exception(Marshal.GetLastWin32Error());
            ulong actual = ((ulong)created.High << 32) | created.Low;
            Policy.OwnerIdentity(actual, ownerTime, Path.GetFullPath(path.ToString()), ownerImage);
        }
        private FileStream Pin(string path, string expectedHash) {
            Budget();
            FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            try {
                using (SHA256 hash = SHA256.Create()) {
                    byte[] buffer = new byte[65536]; int count;
                    while ((count = stream.Read(buffer, 0, buffer.Length)) != 0) {
                        Budget(); hash.TransformBlock(buffer, 0, count, buffer, 0);
                    }
                    hash.TransformFinalBlock(new byte[0], 0, 0);
                    string actual = BitConverter.ToString(hash.Hash).Replace("-", "");
                    if (!String.Equals(actual, expectedHash, StringComparison.Ordinal))
                        throw new InvalidOperationException("Pinned executable SHA256 mismatch: " + Path.GetFileName(path));
                }
                stream.Position = 0; return stream;
            } catch { stream.Dispose(); throw; }
        }
        private void OpenGuards() {
            Budget();
            owner = Native.OpenProcess(0x00101000, false, ownerPid); // SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            if (owner == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error(), "Cannot retain the GUI process handle.");
            OwnerAlive(); ownerFile = Pin(ownerImage, ownerHash); OwnerAlive();
            capture = new Mutex(false, @"Local\PFDM_MR_Screen_USB");
            try { held = capture.WaitOne(0); }
            catch (AbandonedMutexException) {
                held = true;
                throw new InvalidOperationException("Abandoned capture mutex; recover the earlier session before starting again.");
            }
            if (!held) throw new InvalidOperationException("The headset capture/control mutex is already in use.");
            adbFile = Pin(adb, AdbSha256); OwnerAlive();
        }
        private static string Quote(string value) {
            // All actual ADB arguments are fixed tokens or an endpoint constrained above.
            if (String.IsNullOrEmpty(value) || !Regex.IsMatch(value, @"\A[A-Za-z0-9_.:-]+\z")) throw new ArgumentException("Unexpected ADB argument.");
            return value;
        }
        private string Adb(int callLimit, params string[] args) {
            OwnerAlive();
            int permitted = (int)Math.Min(callLimit, deadline - clock.ElapsedMilliseconds);
            if (permitted <= 0) throw new TimeoutException("No ADB call budget remains.");
            StringBuilder command = new StringBuilder("-s ").Append(Quote(endpoint));
            foreach (string arg in args) command.Append(' ').Append(Quote(arg));
            ProcessStartInfo start = new ProcessStartInfo(adb, command.ToString());
            start.UseShellExecute = false; start.CreateNoWindow = true;
            start.RedirectStandardOutput = true; start.RedirectStandardError = true;
            start.StandardOutputEncoding = new UTF8Encoding(false); start.StandardErrorEncoding = new UTF8Encoding(false);
            Process child = new Process(); child.StartInfo = start;
            IntPtr childHandle = IntPtr.Zero;
            BoundedReader stdout = null, stderr = null;
            try {
                ++clientsStarted;
                if (!child.Start()) { --clientsStarted; throw new InvalidOperationException("Could not create the own ADB client."); }
                childHandle = child.Handle; // Retained handle of precisely the process just created.
                stdout = new BoundedReader(child.StandardOutput); stderr = new BoundedReader(child.StandardError);
                long until = Math.Min(deadline, clock.ElapsedMilliseconds + permitted);
                while (!child.WaitForExit(25)) {
                    OwnerAlive();
                    if (stdout.Overflow || stderr.Overflow) throw new InvalidOperationException("ADB output exceeded the fixed capture bound.");
                    if (clock.ElapsedMilliseconds >= until) throw new TimeoutException("The own ADB client exceeded its call deadline.");
                }
                while (!stdout.Done || !stderr.Done) {
                    OwnerAlive();
                    if (clock.ElapsedMilliseconds >= until) throw new TimeoutException("ADB output streams did not finish within the call deadline.");
                    Thread.Sleep(5);
                }
                OwnerAlive();
                if (stdout.Overflow || stderr.Overflow || stdout.Error != null || stderr.Error != null)
                    throw new InvalidOperationException("ADB output was incomplete or exceeded its bound.");
                if (child.ExitCode != 0) throw new InvalidOperationException("ADB client failed (" + child.ExitCode + "): " + stderr.Value.Trim());
                return stdout.Value;
            } finally {
                // Never kill by PID/name, a tree, the shared daemon, or an unrelated process.
                try {
                    if (childHandle != IntPtr.Zero) {
                        uint status = Native.WaitForSingleObject(childHandle, 0);
                        if (status == 258) {
                            if (!Native.TerminateProcess(childHandle, 124)) throw new Win32Exception(Marshal.GetLastWin32Error(), "The own ADB client could not be terminated.");
                            uint remaining = (uint)Math.Max(0, Math.Min(150, deadline - clock.ElapsedMilliseconds));
                            status = Native.WaitForSingleObject(childHandle, remaining);
                        }
                        if (status != 0) throw new InvalidOperationException("The own ADB client exit could not be confirmed.");
                        ++clientExitsConfirmed;
                    }
                } finally {
                    try { child.Dispose(); } catch { guardCleanupFailed = true; throw; }
                }
            }
        }
        private void DeviceIdentity(Report report) {
            report.Serial = Adb(1500, "shell", "getprop", "ro.serialno").Trim();
            report.Firmware = Adb(1500, "shell", "getprop", "ro.build.display.id").Trim();
            Policy.Identity(report.Serial, report.Firmware, expectedSerial);
            report.BootCount = Adb(1500, "shell", "settings", "get", "global", "boot_count").Trim();
            Policy.Generation(report.Firmware, report.BootCount, firmware, bootCount);
            if (firmware == null) firmware = report.Firmware;
            if (bootCount == null) bootCount = report.BootCount;
        }
        public void Execute(Report report) {
            OpenGuards(); DeviceIdentity(report);
            report.Before = Policy.PhysicalPower(Adb(2000, "shell", "dumpsys", "SurfaceFlinger", "--displays"));
            if (Policy.NeedsWake(report.Before)) {
                // The user pressed Start. Revalidate identity/owner before this sole permitted input.
                DeviceIdentity(report); OwnerAlive();
                report.Awakened = true; // Conservative: input may have arrived even if its ACK fails.
                Adb(1500, "shell", "input", "keyevent", "KEYCODE_WAKEUP");
            }
            do {
                report.After = Policy.PhysicalPower(Adb(2000, "shell", "dumpsys", "SurfaceFlinger", "--displays"));
                if (report.After == "On") break;
                OwnerAlive(); Thread.Sleep(75);
            } while (clock.ElapsedMilliseconds < deadline - 100);
            OwnerAlive();
            if (report.After != "On") throw new InvalidOperationException("Physical panel On was not confirmed; wake will not be retried automatically.");
            DeviceIdentity(report);
            report.Success = true;
            report.Message = report.Awakened ? "Headset awake; physical displays confirmed On." : "Physical displays already On; no wake input was sent.";
        }
        public void Dispose() {
            List<string> failures = new List<string>();
            try { if (adbFile != null) { adbFile.Dispose(); adbFile = null; } } catch (Exception e) { failures.Add("ADB file pin: " + e.Message); }
            try { if (held && capture != null) { capture.ReleaseMutex(); held = false; } } catch (Exception e) { failures.Add("Capture mutex release: " + e.Message); }
            try { if (capture != null) { capture.Dispose(); capture = null; } } catch (Exception e) { failures.Add("Capture mutex handle: " + e.Message); }
            try { if (ownerFile != null) { ownerFile.Dispose(); ownerFile = null; } } catch (Exception e) { failures.Add("GUI file pin: " + e.Message); }
            try {
                if (owner != IntPtr.Zero) {
                    if (!Native.CloseHandle(owner)) throw new Win32Exception(Marshal.GetLastWin32Error());
                    owner = IntPtr.Zero;
                }
            } catch (Exception e) { failures.Add("GUI process handle: " + e.Message); }
            guardsDisposed = true;
            if (failures.Count != 0) {
                guardCleanupFailed = true;
                throw new InvalidOperationException(String.Join("; ", failures.ToArray()));
            }
        }
    }
}
'@

$wakePreparation = $null
$wakeReport = $null
try {
    Add-Type -TypeDefinition $wakeSource -Language CSharp -ErrorAction Stop | Out-Null
    $wakeReport = New-Object PfdmStartWake.Report
    $wakeReport.Endpoint = $Endpoint
    $wakeProject = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $wakePreparation = New-Object PfdmStartWake.Preparation($wakeProject, $Endpoint, $OwnerPid, $OwnerFileTime, $OwnerImage, $OwnerSha256, $DeadlineMilliseconds, $wakeClock, $ExpectedSerial)
    $wakePreparation.Execute($wakeReport)
} catch {
    if ($null -eq $wakeReport) {
        $wakeReport = [pscustomobject]@{ Success=$false; CleanupConfirmed=$false; Awakened=$false; Before='Unknown'; After='Unknown'; Message=''; Errors=(New-Object 'Collections.Generic.List[string]'); Serial=''; Firmware=''; Endpoint=$Endpoint }
    }
    $wakeReport.Success = $false
    $wakeError = $_.Exception
    while ($null -ne $wakeError.InnerException) { $wakeError = $wakeError.InnerException }
    $wakeReport.Errors.Add($wakeError.Message)
    $wakeReport.Message = $wakeError.Message
} finally {
    if ($null -ne $wakePreparation) {
        try { $wakePreparation.Dispose() } catch {
            $wakeReport.Success = $false
            $wakeReport.Errors.Add('Guard cleanup: ' + $_.Exception.Message)
            $wakeReport.Message = 'Preparation ended without confirming that all resources were released.'
        }
        $wakeReport.CleanupConfirmed = $wakePreparation.CleanupConfirmed
    } else {
        # The constructor performs only pure validation; Execute opens the guards/clients.
        $wakeReport.CleanupConfirmed = $true
    }
    if (-not $wakeReport.CleanupConfirmed) {
        $wakeReport.Success = $false
        $wakeReport.Errors.Add('Cleanup of the own ADB clients or preparation guards is not confirmed.')
        $wakeReport.Message = 'Preparation ended without confirming that all resources were released.'
    }
}
if ($wakeReport.Awakened) {
    # One line in the power-key journal (.tools\PowerKeys.ps1, pinned here), written after the key: a missing or
    # changed journal script, or any failure in it, only loses the line.
    try {
        $journalRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
        $journalBytes = [IO.File]::ReadAllBytes((Join-Path $journalRoot '.tools\PowerKeys.ps1'))
        $journalHasher = [Security.Cryptography.SHA256]::Create()
        try { $journalHash = ([BitConverter]::ToString($journalHasher.ComputeHash($journalBytes))).Replace('-', '') } finally { $journalHasher.Dispose() }
        if ($journalHash -ceq 'A83CC19B41254E4B3A793BADD4B8839583CDA1397051B5EA464239C6366D40FA') {
            . ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($journalBytes)))
            Write-PfdmPowerKey -Root $journalRoot -Key KEYCODE_WAKEUP -Origin 'PC VR Start' -Reason 'wake the physical displays before starting the PC VR session' -Result $(if ($wakeReport.After -ne 'Unknown') { 'accepted' } else { 'failed' }) -Serial $wakeReport.Serial -Boot $wakeReport.BootCount
        }
    } catch { }
}
$wakeReport | ConvertTo-Json -Depth 6 -Compress
if ($wakeReport.Success -eq $true) { exit 0 }
exit 1
