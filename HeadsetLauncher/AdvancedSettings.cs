// Values of the advanced settings that sessions and the connection test use (StandaloneControl/advanced_cli.py does the work).
// Their rows live in Headset settings.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    /// <summary>Reads state/advanced-current.json for sessions and words the Wi-Fi connection test.</summary>
    internal static class AdvancedSettings
    {
        private static readonly string[] WifiModes = { "normal", "session", "session_pcvr", "always" };

        private static readonly string[] QueueModes = { "all", "two", "newest" };

        private static int Number(Dictionary<string, object> values, string name, int fallback)
        {
            object value;
            return values.TryGetValue(name, out value) && value != null ? Convert.ToInt32(value, CultureInfo.InvariantCulture) : fallback;
        }

        private static string Word(Dictionary<string, object> values, string name, string fallback)
        {
            object value;
            return values.TryGetValue(name, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : fallback;
        }

        private static Dictionary<string, object> Part(Dictionary<string, object> values, string name)
        {
            object value;
            return values.TryGetValue(name, out value) ? value as Dictionary<string, object> : null;
        }

        // "11 in 20 s" from the reading's drops part; "Not measured" when the data stream could not be opened.
        internal static string Drops(Dictionary<string, object> reading)
        {
            Dictionary<string, object> drops = reading == null ? null : Part(reading, "drops");
            if (drops == null || !drops.ContainsKey("drops")) return "Not measured";
            return Number(drops, "drops", 0) + " in " + Number(drops, "seconds", 20) + " s";
        }

        // What the two columns of the connection test mean for the person: which side had the shorter worst ping and
        // the fewer data drops. A side with a worst ping up to 30 ms and at most two drops is good as it is.
        internal static string Verdict(Dictionary<string, object> before, Dictionary<string, object> test)
        {
            if (before == null || test == null || Number(before, "answered", 0) == 0 || Number(test, "answered", 0) == 0) return "The headset did not answer part of the test. Check that it is awake and on the same Wi-Fi as this PC, then test again.";
            int worstBefore = Number(before, "worst_one_in_ten_ms", 0), worstTest = Number(test, "worst_one_in_ten_ms", 0);
            Dictionary<string, object> dropsA = Part(before, "drops"), dropsB = Part(test, "drops");
            bool counted = dropsA != null && dropsA.ContainsKey("drops") && dropsB != null && dropsB.ContainsKey("drops");
            int dropsBefore = counted ? Number(dropsA, "drops", 0) : 0, dropsTest = counted ? Number(dropsB, "drops", 0) : 0;
            string pingOnly = counted ? "" : " Data drops could not be measured, so this compares ping only.";
            bool goodBefore = worstBefore <= 30 && dropsBefore <= 2, goodTest = worstTest <= 30 && dropsTest <= 2;
            if (goodBefore && goodTest) return "Measured: the connection is good both ways, so this Wi-Fi choice changes little here." + pingOnly;
            bool testBetter = worstTest * 2 <= worstBefore || dropsTest * 2 < dropsBefore, beforeBetter = worstBefore * 2 <= worstTest || dropsBefore * 2 < dropsTest;
            if (testBetter && !beforeBetter) return "Measured: this Wi-Fi choice is better here. The \"Apply Wi-Fi & video\" button keeps it." + pingOnly;
            if (beforeBetter && !testBetter) return "Measured: this Wi-Fi choice did not help here." + pingOnly;
            return "Measured: no clear difference here." + pingOnly;
        }

        /// <summary>The flags a control session gets from the values applied last (none when nothing was ever applied).</summary>
        internal static string SessionFlags(string appFolder)
        {
            try
            {
                string path = Path.Combine(appFolder, "state", "advanced-current.json");
                if (!File.Exists(path)) return "";
                Dictionary<string, object> values = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                int rate = Number(values, "video_bit_rate_mbit", 8);
                string queue = Word(values, "picture_queue", "two"), wifi = Word(values, "wifi", "session_pcvr");
                if (rate < 2 || rate > 24 || Array.IndexOf(QueueModes, queue) < 0 || Array.IndexOf(WifiModes, wifi) < 0) return "";
                return " --video-bit-rate " + rate + " --picture-queue " + queue + " --wifi " + (wifi == "normal" ? "normal" : "session");
            }
            catch (Exception) { return ""; }
        }

        /// <summary>True when the values applied last ask for low latency whenever the Manager is open.</summary>
        internal static bool AlwaysLowLatency(string appFolder)
        {
            try
            {
                string path = Path.Combine(appFolder, "state", "advanced-current.json");
                if (!File.Exists(path)) return false;
                return Word(new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8)), "wifi", "session") == "always";
            }
            catch (Exception) { return false; }
        }
    }

    /// <summary>Keeps the headset's Wi-Fi in low latency while the Manager is open, when Advanced settings asks for it.
    /// Transitions run serialized on a background worker so the WinForms UI thread never blocks on process teardown.</summary>
    internal sealed class WifiHold : IDisposable
    {
        private readonly object gate = new object();
        private Process process;
        private bool processUsb;
        private string[] processErrBox;
        private bool desiredRunning;
        private string desiredFolder;
        private bool desiredUsb;
        private bool disposed;
        private Task worker = Task.CompletedTask;

        internal event Action<string> CleanupFailed;
        internal string LastCleanupError { get; private set; }

        internal bool IsActive
        {
            get
            {
                lock (gate)
                {
                    if (!disposed && desiredRunning) return true;
                    Process cur = process;
                    if (cur == null) return false;
                    try { return !cur.HasExited; } catch (Exception) { return false; }
                }
            }
        }

        internal void Update(string appFolder, bool usbPreferred = false)
        {
            // The fix "Keep the headset's Wi-Fi awake" (workarounds.py headset_wifi_awake) switched off: no hold,
            // whatever the old box or Advanced settings ask. Overnight always-on is a fix of its own and keeps its hold.
            bool wanted = (WorkaroundsState.WifiAwake(appFolder) && (CompanionState.WifiAlways(appFolder) || AdvancedSettings.AlwaysLowLatency(appFolder)))
                || HeadsetCareState.AlwaysOn(appFolder);
            Schedule(wanted, appFolder, usbPreferred);
        }

        internal void RequestStop()
        {
            Schedule(false, null, false);
        }

        private void Schedule(bool wanted, string appFolder, bool usbPreferred)
        {
            lock (gate)
            {
                if (disposed) return;
                if (wanted && desiredRunning && desiredFolder == appFolder && desiredUsb == usbPreferred
                    && process != null && !process.HasExited && processUsb == usbPreferred)
                    return;
                if (!wanted && !desiredRunning && process == null)
                    return;
                desiredRunning = wanted;
                if (wanted) { desiredFolder = appFolder; desiredUsb = usbPreferred; }
                worker = worker.ContinueWith(delegate { Reconcile(); }, TaskScheduler.Default);
            }
        }

        private void Reconcile()
        {
            bool want; string folder; bool usb; Process cur; bool curUsb;
            lock (gate)
            {
                want = !disposed && desiredRunning;
                folder = desiredFolder;
                usb = desiredUsb;
                cur = process;
                curUsb = processUsb;
            }
            if (!want) { StopCurrent(); return; }
            bool curAlive = false;
            if (cur != null)
            {
                try { curAlive = !cur.HasExited; } catch (Exception) { curAlive = false; }
            }
            if (curAlive && curUsb == usb) return;
            StopCurrent();
            lock (gate)
            {
                if (disposed || !desiredRunning) return;
                folder = desiredFolder;
                usb = desiredUsb;
            }
            StartNew(folder, usb);
        }

        private void StartNew(string appFolder, bool usbPreferred)
        {
            Process started = null;
            try
            {
                ProcessStartInfo info = new ProcessStartInfo
                {
                    FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "advanced_cli.py")) + " --action hold-wifi",
                    UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, WorkingDirectory = appFolder
                };
                ConnectionEnv.Apply(info, usbPreferred);
                started = Process.Start(info);
                string[] errBox = new string[1];
                started.OutputDataReceived += delegate { };
                started.ErrorDataReceived += delegate(object _s, DataReceivedEventArgs e)
                {
                    if (!String.IsNullOrWhiteSpace(e.Data))
                        System.Threading.Volatile.Write(ref errBox[0], e.Data);
                };
                started.BeginOutputReadLine(); started.BeginErrorReadLine();
                bool keep;
                lock (gate)
                {
                    keep = !disposed && desiredRunning && desiredUsb == usbPreferred;
                    if (keep) { process = started; processUsb = usbPreferred; processErrBox = errBox; }
                }
                if (!keep) StopProcess(started, errBox);
            }
            catch (Exception)
            {
                if (started != null) StopProcess(started, null);
            }
        }

        private void StopCurrent()
        {
            Process current;
            string[] errBox;
            lock (gate) { current = process; errBox = processErrBox; process = null; processErrBox = null; }
            if (current != null) StopProcess(current, errBox);
        }

        private void NotifyCleanupFailure(string message)
        {
            LastCleanupError = message;
            Action<string> handler = CleanupFailed;
            if (handler != null)
            {
                try { handler(message); } catch (Exception) { }
            }
        }

        private void StopProcess(Process current, string[] errBox)
        {
            bool timedOut = false;
            int exitCode = 0;
            bool hasExit = false;
            try
            {
                if (!current.HasExited)
                {
                    try { current.StandardInput.Close(); } catch (Exception) { }
                    if (!current.WaitForExit(20000))
                    {
                        timedOut = true;
                        try { current.Kill(); current.WaitForExit(3000); } catch (Exception) { }
                    }
                }
                if (!timedOut && current.HasExited)
                {
                    // Flush async ErrorDataReceived callbacks even when the process exited before StopProcess ran.
                    try { current.WaitForExit(); } catch (Exception) { }
                }
                if (current.HasExited)
                {
                    hasExit = true;
                    exitCode = current.ExitCode;
                }
            }
            catch (Exception ex)
            {
                NotifyCleanupFailure("Wi-Fi low-latency guard close error: " + ex.Message);
            }
            finally
            {
                try { current.Dispose(); } catch (Exception) { }
            }
            string detail = errBox != null ? System.Threading.Volatile.Read(ref errBox[0]) : null;
            if (timedOut)
            {
                NotifyCleanupFailure("Wi-Fi low-latency guard timed out while releasing the headset lock; recovery receipt kept for next reconnect or the \"Take back headset control\" button.");
            }
            else if (hasExit && exitCode != 0)
            {
                string suffix = String.IsNullOrWhiteSpace(detail) ? "" : " " + detail;
                NotifyCleanupFailure("Wi-Fi low-latency guard did not confirm lock release (exit " + exitCode + ")." + suffix);
            }
        }

        internal void Stop()
        {
            Task pending;
            lock (gate) { disposed = true; desiredRunning = false; pending = worker; }
            try { pending.Wait(20000); } catch (Exception) { }
            StopCurrent();
        }

        public void Dispose() { Stop(); }
    }
}
