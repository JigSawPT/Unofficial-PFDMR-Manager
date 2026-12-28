// The warning shown once per firmware string that this build was not tested on, and the user's answer.
// The answer lives in state\untested-firmware.json; the Python helpers (session.py) accept an untested
// firmware only when that file names exactly the firmware they read from the headset.
// The second warning: after Continue, StandaloneControl\firmware_identity.py compares the headset's VR runtime
// with the tested firmwares; when it differs the user is asked again, and Continue adds "runtime_identity" to the
// same file, kept for exactly that firmware and identity (firmware_identity.decide reads both).
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal static class UntestedFirmware {
        internal static string File(string appFolder) { return Path.Combine(appFolder, "state", "untested-firmware.json"); }

        internal static bool Valid(string firmware) { return firmware != null && Regex.IsMatch(firmware, @"\A[A-Za-z0-9._-]{1,80}\z"); }

        // True only when the saved answer names exactly this firmware; another or unreadable answer is ignored.
        internal static bool Acknowledged(string appFolder, string firmware) {
            if (!Valid(firmware)) return false;
            try {
                Dictionary<string, object> saved = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(File(appFolder)));
                object value;
                return saved != null && saved.TryGetValue("firmware", out value) && value is string && String.Equals((string)value, firmware, StringComparison.Ordinal);
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (ArgumentException) { return false; }
            catch (InvalidOperationException) { return false; }
        }

        // The firmware a battery read (headset_battery.py) reports when this build was not tested on it; null otherwise.
        internal static string Reported(Dictionary<string, object> result) {
            object firmware, tested;
            if (result == null || !result.TryGetValue("firmware", out firmware) || !result.TryGetValue("firmware_tested", out tested) ||
                !(tested is bool) || (bool)tested || !Valid(firmware as string)) return null;
            return (string)firmware;
        }

        // Replaces any earlier answer: only one firmware string is accepted at a time.
        internal static void Acknowledge(string appFolder, string firmware) {
            if (!Valid(firmware)) throw new ArgumentException("Invalid firmware version.");
            string path = File(appFolder), temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string json = new JavaScriptSerializer().Serialize(new Dictionary<string, object> {
                { "firmware", firmware }, { "acknowledged_utc", DateTime.UtcNow.ToString("o") } });
            try {
                System.IO.File.WriteAllText(temporary, json, new UTF8Encoding(false));
                System.IO.File.Copy(temporary, path, true);
            }
            finally { try { System.IO.File.Delete(temporary); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
        }

        internal static bool ValidRuntime(string identity) {
            return identity != null && Regex.IsMatch(identity, @"\Aframework\.jar:[0-9a-f]{64},services\.jar:[0-9a-f]{64}\z");
        }

        static Dictionary<string, object> Saved(string appFolder) {
            try { return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(File(appFolder))); }
            catch (IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            catch (ArgumentException) { return null; }
            catch (InvalidOperationException) { return null; }
        }

        // True only when the saved second answer names exactly this firmware and this VR runtime identity.
        internal static bool RuntimeAcknowledged(string appFolder, string firmware, string identity) {
            if (!Acknowledged(appFolder, firmware) || !ValidRuntime(identity)) return false;
            Dictionary<string, object> saved = Saved(appFolder);
            object value;
            return saved != null && saved.TryGetValue("runtime_identity", out value) && value is string && String.Equals((string)value, identity, StringComparison.Ordinal);
        }

        // Keeps the first answer for this firmware and adds the second; refused without the first answer.
        internal static void AcknowledgeRuntime(string appFolder, string firmware, string identity) {
            if (!ValidRuntime(identity)) throw new ArgumentException("Invalid VR system identity.");
            if (!Acknowledged(appFolder, firmware)) throw new InvalidOperationException("The firmware warning was not answered.");
            Dictionary<string, object> saved = Saved(appFolder);
            object first;
            string path = File(appFolder), temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            string json = new JavaScriptSerializer().Serialize(new Dictionary<string, object> {
                { "firmware", firmware },
                { "acknowledged_utc", saved != null && saved.TryGetValue("acknowledged_utc", out first) && first is string ? first : DateTime.UtcNow.ToString("o") },
                { "runtime_identity", identity }, { "runtime_acknowledged_utc", DateTime.UtcNow.ToString("o") } });
            try {
                System.IO.File.WriteAllText(temporary, json, new UTF8Encoding(false));
                System.IO.File.Copy(temporary, path, true);
            }
            finally { try { System.IO.File.Delete(temporary); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
        }

        // What the read of firmware_identity.py --action read means for this firmware: "same", "unreadable",
        // "acknowledged" (already answered), "different" (ask; identity set), "failed", or null (busy or another
        // firmware: the next battery reading tries again).
        internal static string RuntimeVerdict(Dictionary<string, object> result, string firmware, out string identity) {
            identity = null;
            if (result == null) return "failed";
            object value;
            if (result.ContainsKey("busy") || !result.TryGetValue("firmware", out value) || !String.Equals(value as string, firmware, StringComparison.Ordinal)) return null;
            if (!result.TryGetValue("comparison", out value) || !(value is string)) return "failed";
            string comparison = (string)value;
            if (comparison == "same" || comparison == "unreadable") return comparison;
            if (comparison != "different" || !result.TryGetValue("identity", out value) || !ValidRuntime(value as string)) return "failed";
            identity = (string)value;
            return result.TryGetValue("runtime_acknowledged", out value) && value is bool && (bool)value ? "acknowledged" : "different";
        }

        // Offline check for --self-check, in a temporary folder.
        internal static bool SelfCheck() {
            string folder = Path.Combine(Path.GetTempPath(), "pfdm-firmware-check-" + Guid.NewGuid().ToString("N"));
            try {
                bool empty = !Acknowledged(folder, "TEST-FW-1");
                Acknowledge(folder, "TEST-FW-1");
                bool exact = Acknowledged(folder, "TEST-FW-1") && !Acknowledged(folder, "TEST-FW-2") && !Acknowledged(folder, "test-fw-1");
                Acknowledge(folder, "TEST-FW-2");
                bool replaced = Acknowledged(folder, "TEST-FW-2") && !Acknowledged(folder, "TEST-FW-1");
                bool refused = false;
                try { Acknowledge(folder, "two words"); } catch (ArgumentException) { refused = true; }
                string first = "framework.jar:" + new string('a', 64) + ",services.jar:" + new string('b', 64);
                string other = "framework.jar:" + new string('c', 64) + ",services.jar:" + new string('b', 64);
                bool withoutFirst = false;
                try { AcknowledgeRuntime(folder, "TEST-FW-1", first); } catch (InvalidOperationException) { withoutFirst = true; }
                AcknowledgeRuntime(folder, "TEST-FW-2", first);
                bool runtime = withoutFirst && Acknowledged(folder, "TEST-FW-2") && RuntimeAcknowledged(folder, "TEST-FW-2", first) &&
                    !RuntimeAcknowledged(folder, "TEST-FW-2", other) && !RuntimeAcknowledged(folder, "TEST-FW-1", first) &&
                    !ValidRuntime("framework.jar:" + new string('a', 64) + ";services.jar:" + new string('b', 64)) && !ValidRuntime("unread");
                Acknowledge(folder, "TEST-FW-3");
                runtime = runtime && !RuntimeAcknowledged(folder, "TEST-FW-3", first) && !RuntimeAcknowledged(folder, "TEST-FW-2", first);
                string identity;
                Func<string, object, Dictionary<string, object>> read = (comparison, acknowledged) => new Dictionary<string, object> {
                    { "firmware", "TEST-FW-3" }, { "comparison", comparison }, { "identity", first }, { "runtime_acknowledged", acknowledged } };
                bool verdicts = RuntimeVerdict(read("same", false), "TEST-FW-3", out identity) == "same" &&
                    RuntimeVerdict(read("unreadable", false), "TEST-FW-3", out identity) == "unreadable" &&
                    RuntimeVerdict(read("different", true), "TEST-FW-3", out identity) == "acknowledged" &&
                    RuntimeVerdict(read("different", false), "TEST-FW-3", out identity) == "different" && identity == first &&
                    RuntimeVerdict(read("different", false), "TEST-FW-4", out identity) == null &&
                    RuntimeVerdict(new Dictionary<string, object> { { "busy", true } }, "TEST-FW-3", out identity) == null &&
                    RuntimeVerdict(null, "TEST-FW-3", out identity) == "failed" &&
                    RuntimeVerdict(new Dictionary<string, object> { { "firmware", "TEST-FW-3" }, { "comparison", "different" }, { "identity", "unread" } }, "TEST-FW-3", out identity) == "failed";
                System.IO.File.WriteAllText(File(folder), "{broken");
                bool reported = Reported(new Dictionary<string, object> { { "firmware", "D3_4.7.0.192" }, { "firmware_tested", false } }) == "D3_4.7.0.192" &&
                    Reported(new Dictionary<string, object> { { "firmware", "D3_4.7.0.191" }, { "firmware_tested", true } }) == null &&
                    Reported(new Dictionary<string, object> { { "busy", true } }) == null && Reported(null) == null;
                return empty && exact && replaced && refused && runtime && verdicts && reported && !Acknowledged(folder, "TEST-FW-2") &&
                    !RuntimeAcknowledged(folder, "TEST-FW-3", first);
            }
            finally { try { Directory.Delete(folder, true); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
        }
    }

    internal sealed class UntestedFirmwareDialog : PFDMHeadset.Shown.Form {
        internal UntestedFirmwareDialog(string firmware) {
            Text = "Firmware not tested"; ClientSize = new Size(640, 360);
            UntestedFirmwareLayout.Build(this, "This headset has firmware " + firmware + ". This Manager has not been tested on it.\n" +
                "Some functions may not work, and some stay off on this firmware.\n" +
                "The Manager talks to the headset's VR system by function number. On this firmware a function may do nothing or change a VR setting.\n" +
                "If the headset behaves oddly, restart it.\n" +
                "Continue lets the Manager try. Cancel asks again the next time the Manager starts.");
        }
    }

    // Shown after Continue when the headset's VR system differs from the one on the tested firmwares.
    internal sealed class UntestedRuntimeDialog : PFDMHeadset.Shown.Form {
        internal UntestedRuntimeDialog(string firmware) {
            Text = "VR system not tested"; ClientSize = new Size(640, 380);
            UntestedFirmwareLayout.Build(this, "On firmware " + firmware + " the headset's VR system is not the one this Manager was tested with.\n" +
                "The Manager talks to the headset's VR system by function number. On this firmware those numbers may mean something else: " +
                "a function may do nothing or change a VR setting.\n" +
                "If the headset behaves oddly, restart it.\n" +
                "Continue lets the Manager try the functions that keep the headset awake, such as Cursor mode, Motion controllers mode, " +
                "mirroring and PC VR Connect. Cancel keeps them off and asks again the next time the Manager starts.");
        }
    }

    static class UntestedFirmwareLayout {
        internal static void Build(Form form, string text) {
            form.AutoScaleMode = AutoScaleMode.Dpi; form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = false; Theme.Minimizable(form); form.StartPosition = FormStartPosition.CenterParent; Theme.Window(form);
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(24) };
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100)); layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            var body = new Label { Dock = DockStyle.Fill, Font = Theme.Font(11, FontStyle.Regular), Text = text };
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = Padding.Empty };
            var next = new Button { Text = "Continue", DialogResult = DialogResult.OK, Width = 160, Height = 40 };
            var back = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel, Width = 160, Height = 40 };
            buttons.Controls.Add(next); buttons.Controls.Add(back); layout.Controls.Add(body, 0, 0); layout.Controls.Add(buttons, 0, 1); form.Controls.Add(layout);
            // Cancel is the safe default: Enter does not accept an untested firmware by accident.
            form.AcceptButton = back; form.CancelButton = back; Theme.Apply(form, next); HoverHelp.Apply(form);
        }
    }
}
