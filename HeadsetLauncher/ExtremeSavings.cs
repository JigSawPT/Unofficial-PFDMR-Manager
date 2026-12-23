// Extreme saving below 20 %: what the Manager's windows say and read of
// StandaloneControl/extreme_savings.py. The layer itself is in Python; the files it keeps are in HeadsetLauncher/state.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace PFDMHeadset
{
    internal static class ExtremeSavings
    {
        internal const string OptionText = "Save more power below 20%";
        internal const string OnText = "Saved. Below 20% and falling, the Manager lowers brightness, turns hands off and holds the CPU and GPU low. It puts everything back at 25%.";
        internal const string OffText = "Saved. Nothing changes by itself when the battery is low. Anything this option changed is being put back.";
        internal const string Closing = "Putting the power limits back… Close again to stop waiting.";
        internal const string SecondClick = "Close without waiting. The rest is put back the next time the Manager opens.";
        internal const string LeftOpen = "The Manager closed while extreme saving was on. Putting the headset back.";
        // Waits: 45 s for the limits and the immersion together. After the second click the helper gets this
        // long to leave by itself (the clean-up that follows a stop takes about 11 s, so 8 s ended the helper
        // in the middle of it).
        internal const int CloseSeconds = 45;
        internal const int LeaveSeconds = 25;
        internal const string StateName = "extreme-savings.json";
        internal const string StopName = "extreme-savings.stop";

        internal static string StatePath(string stateFolder) { return Path.Combine(stateFolder, StateName); }
        internal static string StopPath(string stateFolder) { return Path.Combine(stateFolder, StopName); }

        /// <summary>The file says the layer changed something on the headset that has not been given back.</summary>
        internal static bool Active(string stateFolder)
        {
            try { return File.Exists(StatePath(stateFolder)); } catch (IOException) { return false; }
        }

        /// <summary>The person ticked "Save more power below 20%" (the saved session option; off unless ticked).</summary>
        internal static bool OptionOn(string stateFolder)
        {
            try
            {
                string path = Path.Combine(stateFolder, "session-options.json");
                if (!File.Exists(path)) return false;
                Dictionary<string, object> options = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object value;
                return options != null && options.TryGetValue("extreme_savings", out value) && value is bool && (bool)value;
            }
            catch (Exception) { return false; }
        }

        /// <summary>The next mirror is Clean while the layer is on (a flag in the file; the person's own choice is not touched).</summary>
        internal static bool MirrorOn(string stateFolder)
        {
            try
            {
                if (!File.Exists(StatePath(stateFolder))) return false;
                Dictionary<string, object> state = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(StatePath(stateFolder), Encoding.UTF8));
                object value;
                return state != null && state.TryGetValue("mirror", out value) && value is bool && (bool)value;
            }
            catch (Exception) { return false; }
        }

        /// <summary>The "result" of a helper reply, or null.</summary>
        internal static Dictionary<string, object> Result(string output)
        {
            try
            {
                Dictionary<string, object> reply = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                object value;
                if (reply == null || !reply.TryGetValue("success", out value) || !(value is bool) || !(bool)value) return null;
                return reply.TryGetValue("result", out value) ? value as Dictionary<string, object> : null;
            }
            catch (Exception) { return null; }
        }

        internal static string Text(Dictionary<string, object> result, string key)
        {
            object value;
            return result != null && result.TryGetValue(key, out value) && value != null ? Convert.ToString(value) : "";
        }

        // One helper at a time, whoever asks (the minute, the opening, the close, the box in Headset settings): a restore
        // never runs beside a round.
        private static readonly System.Threading.SemaphoreSlim gate = new System.Threading.SemaphoreSlim(1, 1);
        private static volatile Process current;
        /// <summary>The person clicked the close button a second time: whatever runs is asked to stop, and one that starts later too.</summary>
        internal static volatile bool StopAsked;
        internal static Process Current { get { return current; } }

        /// <summary>Run one helper action and return its result (null when it failed or ran out of time, "timeoutMs" counted
        /// from its start). A helper already running is waited for; with "stopCurrent" it is asked to stop first.</summary>
        internal static async Task<Dictionary<string, object>> RunAsync(string appFolder, string stateFolder, string action, bool closing, bool usbPreferred, int timeoutMs, bool stopCurrent)
        {
            if (stopCurrent && gate.CurrentCount == 0) RequestStop(stateFolder);
            await gate.WaitAsync();
            try
            {
                try { File.Delete(StopPath(stateFolder)); } catch (IOException) { }
                return await Task.Run(delegate
                {
                    Process process = null;
                    try
                    {
                        process = Start(appFolder, action, closing, usbPreferred);
                        current = process;
                        if (StopAsked) RequestStop(stateFolder);
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        Task<string> output = process.StandardOutput.ReadToEndAsync();
                        // The wait counts: a read to the end placed before it made the time limits mean nothing.
                        if (!process.WaitForExit(timeoutMs)) { try { process.Kill(); } catch (InvalidOperationException) { } return null; }
                        errors.Wait(2000);
                        if (!output.Wait(5000)) return null;
                        return Result(output.Result);
                    }
                    catch (Exception) { return null; }
                    finally { current = null; if (process != null) process.Dispose(); }
                });
            }
            finally { gate.Release(); }
        }

        /// <summary>Start the helper. The caller reads its output and waits; "closing" gives it 45 s in all and lets the stop file end it.</summary>
        internal static Process Start(string appFolder, string action, bool closing, bool usbPreferred)
        {
            ProcessStartInfo info = new ProcessStartInfo {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "extreme_savings.py")) + " --action " + action + (closing ? " --closing" : ""),
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
            ConnectionEnv.Apply(info, usbPreferred);
            return Process.Start(info);
        }

        /// <summary>Ask the helper that is putting things back to stop waiting (the second click on the close button).</summary>
        internal static void RequestStop(string stateFolder)
        {
            try { File.WriteAllText(StopPath(stateFolder), "Stop"); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }

        /// <summary>After the helper was asked to stop: wait for it to leave on its own, then only if it is still there, end it.
        /// Returns true when it left by itself. The reservation is not touched from here: the next opening says what was left behind.</summary>
        internal static async Task<bool> LeaveOrEndAsync(Process process, int seconds)
        {
            bool left = await Task.Run(delegate { try { return process.WaitForExit(seconds * 1000); } catch (InvalidOperationException) { return true; } });
            if (left) return true;
            try { process.Kill(); } catch (InvalidOperationException) { } catch (System.ComponentModel.Win32Exception) { }
            return false;
        }
    }
}
