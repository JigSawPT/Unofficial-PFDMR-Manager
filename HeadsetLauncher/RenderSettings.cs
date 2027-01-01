// The headset rendering (4K or reduced): the helper reply, the notes and the helper arguments (Headset settings, Display).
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
    internal sealed class RenderModeReply
    {
        public bool Success { get; set; }
        public string Firmware { get; set; }
        public string ReviewedFirmware { get; set; }
        public string RenderMode { get; set; }
        public string RuntimeRenderType { get; set; }
        public bool NeedsReboot { get; set; }
        public bool Rebooted { get; set; }
        public bool Reconnected { get; set; }
        public string Message { get; set; }
        public string BackupPath { get; set; }

        internal string EffectiveMode
        {
            get { return RuntimeRenderType == "0" ? "4K" : RuntimeRenderType == "1" ? "Eco" : "Unknown"; }
        }

        internal static RenderModeReply Parse(string json)
        {
            if (String.IsNullOrWhiteSpace(json))
                throw new InvalidDataException("The helper did not return the headset state.");
            JavaScriptSerializer serializer = new JavaScriptSerializer();
            RenderModeReply reply;
            try { reply = serializer.Deserialize<RenderModeReply>(json.Trim().TrimStart('\uFEFF')); }
            catch (Exception ex) { throw new InvalidDataException("Could not read the headset reply.", ex); }
            if (reply == null) throw new InvalidDataException("The headset reply is empty.");
            return reply;
        }
    }

    /// <summary>Notes shown under the rendering choice and how the helper is called.</summary>
    internal static class RenderSettings
    {
        internal const string ReducedNote = "Reduces rendered pixels (2880 \u00d7 2664 per eye); battery savings are not guaranteed.";

        internal const string FullNote = "Full per-eye resolution (3840 \u00d7 3552); sharpest inside the headset.";

        internal const string RestartNote = "Applying can restart the headset and take about 2 minutes. If it does not come back over Wi-Fi, use the \"Pair Wi-Fi by USB\" or \"Pair by code\" button.";

        internal static string BuildHelperArguments(string helper, string mode, string action, string renderMode)
        {
            if (String.IsNullOrWhiteSpace(helper) || helper.IndexOfAny(new char[] { '"', '\r', '\n' }) >= 0)
                throw new ArgumentException("Invalid helper path.");
            if (mode != "USB" && mode != "WiFi") throw new ArgumentException("Invalid connection.");
            if (action != "Inspect" && action != "Apply") throw new ArgumentException("Invalid render action.");
            string arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + helper + "\" -Mode " + mode + " -Action " + action + " -ExpectedFirmware Auto";
            if (action == "Apply")
            {
                if (renderMode != "Eco" && renderMode != "4K") throw new ArgumentException("Invalid render mode.");
                arguments += " -RenderMode " + renderMode + " -AllowReboot";
            }
            return arguments;
        }
    }
}
