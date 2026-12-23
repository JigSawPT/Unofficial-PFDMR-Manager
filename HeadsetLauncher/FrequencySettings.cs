// The headset refresh rate: the helper reply, the rates offered and the helper arguments (Headset settings, Display).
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
    internal sealed class FrequencyModeReply
    {
        public bool Success { get; set; }
        public string Firmware { get; set; }
        public string ReviewedFirmware { get; set; }
        public bool Frequency90Available { get; set; }
        public string Frequency90Reason { get; set; }
        public int[] AvailableHz { get; set; }
        public int? ConfiguredHz { get; set; }
        public double? HomeHz { get; set; }
        public double? PhysicalHz { get; set; }
        public bool HomeRestarted { get; set; }
        public bool Changed { get; set; }
        public string Message { get; set; }
        public string BackupPath { get; set; }
        public string[] Errors { get; set; }
        public string[] RestoreErrors { get; set; }
        internal string LogPath { get; set; }

        internal static FrequencyModeReply Parse(string json)
        {
            if (String.IsNullOrWhiteSpace(json))
                throw new InvalidDataException("The helper did not return the refresh rate state.");
            FrequencyModeReply reply;
            try
            {
                reply = new JavaScriptSerializer().Deserialize<FrequencyModeReply>(json.Trim().TrimStart('\uFEFF'));
            }
            catch (Exception ex)
            {
                throw new InvalidDataException("Could not read the headset refresh rate reply.", ex);
            }
            if (reply == null) throw new InvalidDataException("The refresh rate reply is empty.");
            return reply;
        }
    }

    /// <summary>Which refresh rates may be applied and how the helper is called.</summary>
    internal static class FrequencySettings
    {
        internal static bool ResultNeedsScrollbars(string text, Font font, Size available)
        {
            if (String.IsNullOrEmpty(text) || available.Width <= 2 || available.Height <= 0) return false;
            Size measured = TextRenderer.MeasureText(text, font, new Size(available.Width - 2, Int32.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.TextBoxControl | TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
            return measured.Height > available.Height;
        }

        internal static bool Is90Available(FrequencyModeReply reply)
        {
            return reply != null && reply.Success && reply.Frequency90Available && reply.AvailableHz != null &&
                reply.AvailableHz.Length == 3 && Array.IndexOf(reply.AvailableHz, 72) >= 0 &&
                Array.IndexOf(reply.AvailableHz, 80) >= 0 && Array.IndexOf(reply.AvailableHz, 90) >= 0;
        }

        internal static int[] AvailableFrequencies(FrequencyModeReply reply)
        {
            return Is90Available(reply) ? new int[] { 72, 80, 90 } : new int[] { 72, 80 };
        }

        internal static int SelectedFrequency(string label)
        {
            return label == "72 Hz" ? 72 : label == "80 Hz" ? 80 : label == "90 Hz" ? 90 : 0;
        }

        internal static bool CanApplyFrequency(int hz, bool available90)
        {
            return hz == 72 || hz == 80 || (hz == 90 && available90);
        }

        internal static string BuildHelperArguments(string helper, string mode, string action, int? hz, bool available90 = false)
        {
            if (String.IsNullOrWhiteSpace(helper) || helper.IndexOfAny(new char[] { '"', '\r', '\n' }) >= 0)
                throw new ArgumentException("Invalid helper path.");
            if (mode != "USB" && mode != "WiFi") throw new ArgumentException("Invalid connection.");
            if (action != "Inspect" && action != "Apply") throw new ArgumentException("Invalid refresh rate action.");
            string arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + helper + "\" -Mode " + mode + " -Action " + action + " -ExpectedFirmware Auto";
            if (action == "Apply")
            {
                if (!hz.HasValue || !CanApplyFrequency(hz.Value, available90)) throw new ArgumentException("Refresh rate unavailable in the confirmed profile.");
                arguments += " -FrequencyHz " + hz.Value + " -AllowHomeRestart -AllowWake";
            }
            return arguments;
        }
    }
}
