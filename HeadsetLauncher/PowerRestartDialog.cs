// Asked once: the first time a headset restart leaves a power mode unapplied, the user chooses whether this Manager
// applies modes again after restarts. The answer is the "Reapply the power mode after the headset restarts" option of
// Headset options, where it can be changed later. There is no close box: one of the two answers is needed.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class PowerRestartDialog : PFDMHeadset.Shown.Form
    {
        internal const string Later = "You can change this later in Headset settings › Power & Performance: “Reapply the power mode after the headset restarts”.";

        internal const string LaterAfterApply = "You can turn this on or off later in Headset settings › Power & Performance: \u201cReapply the power mode after the headset restarts\u201d.";

        internal PowerRestartDialog(string mode) : this(mode, false) { }

        /// <summary>justApplied: asked right after the first power mode is applied, instead of after a restart.</summary>
        internal PowerRestartDialog(string mode, bool justApplied)
        {
            Text = "Power mode after a restart";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(600, 300);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false; MaximizeBox = false; ControlBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(table);
            Label body = new Label { Name = "powerAskText", Dock = DockStyle.Fill, Text = justApplied ? BodyAfterApply(mode) : Body(mode) };
            table.Controls.Add(body, 0, 0);
            Button yes = new Button { Name = "powerAskYes", Text = "Apply again after restarts", DialogResult = DialogResult.Yes, Size = new Size(270, 38), Margin = new Padding(8, 4, 0, 0) };
            Button no = new Button { Name = "powerAskNo", Text = "Leave in Default", DialogResult = DialogResult.No, Size = new Size(190, 38), Margin = new Padding(8, 4, 0, 0) };
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(no); buttons.Controls.Add(yes);
            table.Controls.Add(buttons, 0, 1);
            Theme.Apply(this, yes);
            HoverHelp.Apply(this);
        }

        internal static string Body(string mode)
        {
            return "The headset restarted, so it is back in Default.\r\n\r\n" +
                "Before the restart: " + (string.IsNullOrEmpty(mode) ? "a power mode" : mode) + ".\r\n\r\n" +
                "This Manager can apply the power mode again each time the headset restarts while the Manager is open. " +
                "The headset wakes up and Home may restart; it takes up to a minute and a half.\r\n\r\n" + Later;
        }

        internal static string BodyAfterApply(string mode)
        {
            return (string.IsNullOrEmpty(mode) ? "The power mode" : mode) + " is applied.\r\n\r\n" +
                "A power mode is lost when the headset restarts: it reverts to Default.\r\n\r\n" +
                "The Manager can apply your mode again after each restart, while the Manager is open. " +
                "Note: the headset wakes up and Home may restart; it takes up to a minute and a half.\r\n\r\n" + LaterAfterApply;
        }

        /// <summary>Saves the answer with power_reapply.py; without a boot, so a yes applies on the boot that asked.</summary>
        internal static void Save(string appFolder, bool enabled)
        {
            ProcessStartInfo info = new ProcessStartInfo {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "power_reapply.py")) + " --action set --enabled " + (enabled ? "1" : "0"),
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
            using (Process process = Process.Start(info))
            {
                process.StandardError.ReadToEndAsync();
                string output = process.StandardOutput.ReadToEnd();
                process.WaitForExit(30000);
                Dictionary<string, object> reply = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                object value;
                if (reply == null || !reply.TryGetValue("success", out value) || !(value is bool) || !(bool)value)
                    throw new InvalidOperationException(reply != null && reply.TryGetValue("error", out value) ? Convert.ToString(value) : "The answer could not be saved.");
            }
        }
    }
}
