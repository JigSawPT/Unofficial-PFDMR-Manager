using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace PFDMHeadset
{
    internal sealed class RecenterReply
    {
        public bool Success { get; set; }
        public bool Accepted { get; set; }
        public string Message { get; set; }
        public string[] Errors { get; set; }

        internal static RecenterReply Parse(string json)
        {
            if (String.IsNullOrWhiteSpace(json)) throw new InvalidDataException("The helper did not return a recenter reply.");
            RecenterReply reply;
            try { reply = new JavaScriptSerializer().Deserialize<RecenterReply>(json.Trim().TrimStart('\uFEFF')); }
            catch (Exception ex) { throw new InvalidDataException("The recenter reply was not recognised.", ex); }
            if (reply == null || (reply.Success && !reply.Accepted))
                throw new InvalidDataException("The recenter reply is incomplete.");
            return reply;
        }
    }

    internal static class RecenterCommand
    {
        // Accepted in 3DoF and in 6DoF; the helper checks that the tracking setting and mode agree.
        internal static bool CanRun(bool active, bool busy, bool closing, bool stopping, bool settingsOpen)
        {
            return active && !busy && !closing && !stopping && !settingsOpen;
        }

        internal static RecenterReply Run(string helperPath, string mode, string stateFolder, int backendPid, long backendStartedTicks, string sessionPythonExecutable = null)
        {
            if (!File.Exists(helperPath)) throw new FileNotFoundException("The recenter helper is missing.", helperPath);
            if (mode != "USB" && mode != "WiFi") throw new ArgumentException("Invalid connection.");
            if (backendPid <= 0 || backendStartedTicks <= 0) throw new ArgumentException("The original session was not recognised.");
            Directory.CreateDirectory(stateFolder);
            string log = Path.Combine(stateFolder, "recenter-" + DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + "-" + Guid.NewGuid().ToString("N") + ".log");
            ProcessStartInfo info = new ProcessStartInfo {
                FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + helperPath + "\" -Mode " + mode +
                    " -SessionProcessId " + backendPid.ToString(CultureInfo.InvariantCulture) +
                    " -SessionStartTimeUtcTicks " + backendStartedTicks.ToString(CultureInfo.InvariantCulture) +
                    (sessionPythonExecutable == null ? "" : " -SessionPythonExecutable \"" + sessionPythonExecutable + "\""),
                WorkingDirectory = Path.GetDirectoryName(helperPath), UseShellExecute = false, CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            string stdout = "", stderr = "";
            int exitCode = -1;
            bool timedOut = false;
            Stopwatch budget = Stopwatch.StartNew();
            using (Process process = new Process { StartInfo = info })
            {
                if (!process.Start()) throw new InvalidOperationException("Could not start the recenter request.");
                Task<string> output = process.StandardOutput.ReadToEndAsync();
                Task<string> errors = process.StandardError.ReadToEndAsync();
                timedOut = !process.WaitForExit(Math.Max(0, 30000 - (int)budget.ElapsedMilliseconds));
                if (timedOut)
                {
                    // Only this owned helper process; never the backend, scrcpy or ADB server.
                    try { process.Kill(); } catch (InvalidOperationException) { }
                }
                int remaining = Math.Max(0, 30000 - (int)budget.ElapsedMilliseconds);
                bool streamsEnded = Task.WaitAll(new Task[] { output, errors }, remaining);
                if (output.Status == TaskStatus.RanToCompletion) stdout = output.Result;
                if (errors.Status == TaskStatus.RanToCompletion) stderr = errors.Result;
                if (process.HasExited) exitCode = process.ExitCode;
                if (!streamsEnded) stderr += "\r\nCollecting the reply did not finish in time.";
            }
            File.WriteAllText(log, "Connection: " + mode + "\r\nExit code: " + exitCode + "\r\nTimed out: " + timedOut +
                "\r\nJSON:\r\n" + stdout + "\r\nErrors:\r\n" + stderr, new UTF8Encoding(true));
            if (timedOut) throw new TimeoutException("The request exceeded 30 seconds. The result was not confirmed; do not repeat it automatically.");
            RecenterReply reply = RecenterReply.Parse(stdout);
            if (exitCode != 0 && reply.Success)
            {
                reply.Success = false;
                reply.Message = "The request ended with an error; the final state was not confirmed.";
            }
            return reply;
        }
    }
}
