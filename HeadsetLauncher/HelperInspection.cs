using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

namespace PFDMHeadset
{
    internal static class HelperInspection
    {
        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool TerminateProcess(IntPtr process, uint exitCode);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(IntPtr process, uint milliseconds);

        private static int Remaining(Stopwatch clock, int deadlineMilliseconds)
        {
            return (int)Math.Max(0, deadlineMilliseconds - clock.ElapsedMilliseconds);
        }

        private static Dictionary<string, object> InspectOne(string helperPath, string arguments, bool frequency)
        {
            Stopwatch clock = Stopwatch.StartNew();
            Dictionary<string, object> result = new Dictionary<string, object> {
                { "HelperPath", helperPath }, { "Arguments", arguments },
                { "Success", false }, { "ExitCode", null }, { "CleanupConfirmed", false },
                { "Stdout", "" }, { "Stderr", "" }, { "Error", "" }
            };
            Process process = null;
            IntPtr ownHandle = IntPtr.Zero;
            try
            {
                if (!File.Exists(helperPath)) throw new FileNotFoundException("The headset helper is missing.", helperPath);
                ProcessStartInfo start = new ProcessStartInfo {
                    FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe"),
                    Arguments = arguments, WorkingDirectory = Path.GetDirectoryName(helperPath),
                    UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardOutput = true, RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
                };
                process = new Process { StartInfo = start };
                if (!process.Start()) throw new InvalidOperationException("Could not start the headset query.");
                ownHandle = process.Handle;
                Task<string> stdout = process.StandardOutput.ReadToEndAsync();
                Task<string> stderr = process.StandardError.ReadToEndAsync();
                // Reserve the last 2 s of this helper's 60 s bound for own-handle cleanup.
                if (!process.WaitForExit(Remaining(clock, 58000))) throw new TimeoutException("The helper query exceeded 58 seconds.");
                if (!Task.WaitAll(new Task[] { stdout, stderr }, Remaining(clock, 58000)))
                    throw new TimeoutException("The helper reply did not finish within 58 seconds.");
                string output = stdout.Result;
                string errors = stderr.Result;
                if (output.Length > 262144 || errors.Length > 262144)
                    throw new InvalidDataException("The helper reply exceeded the inspection limit.");
                result["Stdout"] = output;
                result["Stderr"] = errors;
                result["ExitCode"] = process.ExitCode;
                if (frequency)
                {
                    FrequencyModeReply reply = FrequencyModeReply.Parse(output);
                    result["Parsed"] = reply;
                    result["Success"] = process.ExitCode == 0 && reply.Success &&
                        (reply.Errors == null || reply.Errors.Length == 0) &&
                        (reply.RestoreErrors == null || reply.RestoreErrors.Length == 0);
                }
                else
                {
                    RenderModeReply reply = RenderModeReply.Parse(output);
                    result["Parsed"] = reply;
                    result["Success"] = process.ExitCode == 0 && reply.Success;
                }
            }
            catch (Exception error)
            {
                result["Success"] = false;
                result["Error"] = error.Message;
            }
            finally
            {
                bool cleanup = ownHandle == IntPtr.Zero;
                if (ownHandle != IntPtr.Zero)
                {
                    uint status = WaitForSingleObject(ownHandle, 0);
                    if (status == 258)
                    {
                        // Exactly the retained handle of the helper we started; never PID/name/tree.
                        bool terminated = TerminateProcess(ownHandle, 124);
                        result["OwnTerminationRequested"] = terminated;
                        status = WaitForSingleObject(ownHandle, (uint)Remaining(clock, 60000));
                    }
                    cleanup = status == 0;
                }
                if (process != null)
                {
                    try { process.Dispose(); }
                    catch (Exception error) { cleanup = false; result["CleanupError"] = error.Message; }
                }
                result["CleanupConfirmed"] = cleanup;
                if (!cleanup) result["Success"] = false;
                result["ElapsedMilliseconds"] = clock.ElapsedMilliseconds;
            }
            return result;
        }

        internal static int Run(string appFolder)
        {
            try
            {
                string folder = Path.GetFullPath(appFolder);
                string project = Path.GetFullPath(Path.Combine(folder, ".."));
                string state = Path.Combine(folder, "state");
                Directory.CreateDirectory(state);
                string power = Path.Combine(project, @".tools\HeadsetPower.ps1");
                string frequency = Path.Combine(project, @".tools\HeadsetFrequency.ps1");
                Dictionary<string, object> renderResult = InspectOne(power,
                    RenderSettings.BuildHelperArguments(power, "WiFi", "Inspect", null), false);
                Dictionary<string, object> frequencyResult = InspectOne(frequency,
                    FrequencySettings.BuildHelperArguments(frequency, "WiFi", "Inspect", null), true);
                RenderModeReply render = renderResult.ContainsKey("Parsed") ? renderResult["Parsed"] as RenderModeReply : null;
                FrequencyModeReply rates = frequencyResult.ContainsKey("Parsed") ? frequencyResult["Parsed"] as FrequencyModeReply : null;
                string firmware = render != null && rates != null && render.Firmware == rates.Firmware ? render.Firmware : "";
                bool passed = (bool)renderResult["Success"] && (bool)frequencyResult["Success"] &&
                    (firmware == "D3_4.7.0.190" || firmware == "D3_4.7.0.191");
                Dictionary<string, object> report = new Dictionary<string, object> {
                    { "Schema", 1 }, { "FinishedUtc", DateTime.UtcNow.ToString("o") },
                    { "Success", passed }, { "Action", "Inspect" }, { "Mode", "WiFi" },
                    { "ExpectedFirmware", "Auto" }, { "Firmware", firmware }, { "ReviewedFirmware", "D3_4.7.0.190" },
                    { "Power", renderResult }, { "Frequency", frequencyResult },
                    { "DeviceMutationsRequested", false }, { "GuiOpened", false }
                };
                JavaScriptSerializer serializer = new JavaScriptSerializer { MaxJsonLength = 2097152 };
                File.WriteAllText(Path.Combine(state, "helper-inspection-fw190.json"), serializer.Serialize(report), new UTF8Encoding(false));
                return passed ? 0 : 1;
            }
            catch { return 1; }
        }
    }
}
