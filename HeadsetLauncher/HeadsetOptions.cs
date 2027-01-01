// Headset options shared by Headset settings, the main window and the always-on window (StandaloneControl/headset_options.py).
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
    /// <summary>Texts and small rules of the headset options.</summary>
    internal static class HeadsetOptions
    {
        internal const string KeepAllowedText = "Keep this PC \u201callowed\u201d in the headset";

        internal const string CurrentValues = "These are the values the headset has now.";
        internal const string PendingValues = "Changes are pending. Press the \"Apply to headset\" button to save them.";

        internal static string DraftStatus(string status, bool pending)
        {
            // Keep unrelated messages, especially a failed read or a failed save.
            if (status != CurrentValues && status != PendingValues &&
                status != "Nothing to change: the headset already had these values." &&
                !System.Text.RegularExpressions.Regex.IsMatch(status, @"^[0-9]+ settings? changed and confirmed on the headset\.$"))
                return status;
            return pending ? PendingValues : CurrentValues;
        }

        internal static Dictionary<string, int> ChangedOptions(Dictionary<string, int> displayed, Dictionary<string, int> draft)
        {
            var changed = new Dictionary<string, int>();
            foreach (var option in draft)
            {
                int before;
                if (displayed.TryGetValue(option.Key, out before) && option.Value != before)
                    changed.Add(option.Key, option.Value);
            }
            return changed;
        }

        internal static string PowerReadingText(Dictionary<string, object> result, string name)
        {
            string cpu = Frequencies(result, "cpu_max_khz", 1000000.0, "GHz");
            string gpu = Frequencies(result, "gpu_max_hz", 1000000.0, "MHz");
            List<string> parts = new List<string>();
            if (cpu != null) parts.Add("CPU maximum " + cpu);
            if (gpu != null) parts.Add("GPU maximum " + gpu);
            if (parts.Count == 0) return "Power limits unavailable.";
            parts.Add(name == null ? "No matching preset" : "Readings match " + name);
            return String.Join(" · ", parts.ToArray());
        }

        // "1.52 GHz" from one number or a list of numbers (one per processor cluster); null when the helper gave none.
        private static string Frequencies(Dictionary<string, object> values, string name, double divisor, string unit)
        {
            object value;
            if (!values.TryGetValue(name, out value) || value == null) return null;
            List<object> items = new List<object>();
            System.Collections.IEnumerable list = value as System.Collections.IEnumerable;
            if (list != null && !(value is string)) foreach (object item in list) items.Add(item); else items.Add(value);
            List<string> shown = new List<string>();
            foreach (object item in items)
            {
                double number;
                try { number = Convert.ToDouble(item, System.Globalization.CultureInfo.InvariantCulture); }
                catch (FormatException) { continue; } catch (InvalidCastException) { continue; }
                if (number <= 0) continue;
                string text = (number / divisor).ToString(unit == "GHz" ? "0.##" : "0", System.Globalization.CultureInfo.InvariantCulture);
                if (!shown.Contains(text)) shown.Add(text);
            }
            return shown.Count == 0 ? null : String.Join(" / ", shown.ToArray()) + " " + unit;
        }

        internal const string SlowApplyText = "Still applying. Home was slow to confirm, so the Manager asks it again when needed; this can take a few minutes.";
    }

    /// <summary>Texts and reply reading for applying the power mode again after a headset restart (StandaloneControl/power_reapply.py).</summary>
    internal static class PowerReapply
    {
        internal const string ModeHelp = "A mode stays applied until you choose another one. After a headset restart the headset is back in Default until you apply a mode again.";
        internal const string OptionText = "Reapply the power mode after the headset restarts";
        internal const string OnText = "Saved. After a headset restart while this Manager is open, the last mode you applied is applied again.";
        internal const string OffText = "Saved. After a headset restart the headset stays in Default until you apply a mode again.";
        internal const string WorkingText = "The headset restarted. Applying the power mode again\u2026";
        internal const string WorkingDetail = "The headset wakes up and Home may restart. This can take a minute and a half.";
        internal const string DoneDetail = "Headset settings shows the mode the headset has now.";
        internal const string FailedDetail = "It is not tried again until the next headset restart.";

        /// <summary>True when the launcher's headset reading says the mode is due again (only when the user switched it on).</summary>
        internal static bool Due(Dictionary<string, object> reading)
        {
            object value;
            return reading != null && reading.TryGetValue("power_mode_reapply", out value) && value is bool && (bool)value;
        }

        /// <summary>"applied", "failed", "deferred" or "none", with the sentence for the status line (null when nothing is shown).</summary>
        internal static string Describe(Dictionary<string, object> reply, out string message)
        {
            message = null;
            object value;
            if (reply == null) { message = FailedText("the helper gave no answer."); return "failed"; }
            if (!reply.TryGetValue("success", out value) || !(value is bool) || !(bool)value)
            {
                message = FailedText(reply.TryGetValue("error", out value) && value != null ? Convert.ToString(value) : "the helper failed.");
                return "failed";
            }
            Dictionary<string, object> result = reply.TryGetValue("result", out value) ? value as Dictionary<string, object> : null;
            string action = result != null && result.TryGetValue("action", out value) && value != null ? Convert.ToString(value) : "";
            string text = result != null && result.TryGetValue("message", out value) && value != null ? Convert.ToString(value) : null;
            if (action == "applied" || action == "failed") { message = text ?? FailedText("no message."); return action; }
            return action == "deferred" ? "deferred" : "none";
        }

        internal static string FailedText(string error) { return "The headset restarted. The power mode was not applied again: " + error; }

        /// <summary>"serial/boot" of the headset the reading came from, or null; serial and boot are given apart for power_reapply.py.</summary>
        internal static string BootKey(Dictionary<string, object> reading, out string serial, out string boot)
        {
            serial = boot = null;
            object value;
            Dictionary<string, object> identity = reading != null && reading.TryGetValue("boot_identity", out value) ? value as Dictionary<string, object> : null;
            if (identity == null) return null;
            string s = identity.TryGetValue("serial", out value) && value != null ? Convert.ToString(value) : "";
            string b = identity.TryGetValue("boot", out value) && value != null ? Convert.ToString(value) : "";
            if (!SafeArgument(s) || !SafeArgument(b)) return null;
            serial = s; boot = b;
            return s + "/" + b;
        }

        /// <summary>Only a boot that differs from the first one read in this run, not tried yet in this run, with no settings window open.</summary>
        internal static bool ShouldRun(Dictionary<string, object> reading, string firstKey, ICollection<string> tried, bool settingsOpen)
        {
            string serial, boot;
            string key = BootKey(reading, out serial, out boot);
            return Due(reading) && key != null && firstKey != null && key != firstKey && !tried.Contains(key) && !settingsOpen;
        }

        /// <summary>A restart seen in this run (not the first boot read), not asked about yet, with no settings window open.</summary>
        internal static bool ShouldAsk(string key, string firstKey, ICollection<string> asked, bool settingsOpen)
        {
            return key != null && firstKey != null && key != firstKey && !asked.Contains(key) && !settingsOpen;
        }

        internal static bool SafeArgument(string text)
        {
            if (string.IsNullOrEmpty(text) || text.Length > 64) return false;
            foreach (char c in text) if (!(char.IsLetterOrDigit(c) && c < 128) && c != '.' && c != '-' && c != '_') return false;
            return true;
        }
    }

    /// <summary>A slider whose value can be set as a number by assistive tools and by the test channel, whatever the decimal separator.</summary>
    internal sealed class NumberSlider : TrackBar
    {
        protected override AccessibleObject CreateAccessibilityInstance() { return new NumberSliderAccessible(this); }

        sealed class NumberSliderAccessible : ControlAccessibleObject
        {
            readonly NumberSlider slider;
            public NumberSliderAccessible(NumberSlider owner) : base(owner) { slider = owner; }
            public override AccessibleRole Role { get { return AccessibleRole.Slider; } }
            public override string Value
            {
                get { return slider.Value.ToString(System.Globalization.CultureInfo.InvariantCulture); }
                set
                {
                    double number;
                    if (!Double.TryParse((value ?? "").Replace(',', '.'), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out number)) return;
                    slider.Value = Math.Max(slider.Minimum, Math.Min(slider.Maximum, (int)Math.Round(number)));
                }
            }
        }
    }
}
