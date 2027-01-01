// Remove everything the Manager added to this PC. The finding and the
// removal are StandaloneControl/pc_traces.py; this file holds the window (Manager menu), the command line
// (PFDMHeadset.exe --remove-pc-traces [--list] [--remove-driver]) and the one record kept outside the Manager's folder:
// %LOCALAPPDATA%\PFDM Manager\pc-changes.json, the OpenXR value from before the Manager changed it.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    /// <summary>The record of a lasting change that needs its previous value to be undone: today only the OpenXR runtime.
    /// Created by the first such change and written before it is made; deleted by the removal.</summary>
    internal static class PcChanges
    {
        internal const string FolderName = "PFDM Manager", FileName = "pc-changes.json";

        // PFDM_PC_CHANGES moves it for tests only: an elevated process does not get the caller's environment.
        internal static string File
        {
            get
            {
                string chosen = Environment.GetEnvironmentVariable("PFDM_PC_CHANGES");
                if (!String.IsNullOrWhiteSpace(chosen)) return chosen;
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), FolderName, FileName);
            }
        }

        private static bool Same(string a, string b)
        {
            if (String.IsNullOrWhiteSpace(a) || String.IsNullOrWhiteSpace(b)) return false;
            try { return String.Equals(Path.GetFullPath(a.Trim().Trim('"')), Path.GetFullPath(b.Trim().Trim('"')), StringComparison.OrdinalIgnoreCase); }
            catch (Exception) { return false; }
        }

        /// <summary>The OpenXR entry after the Manager writes `written`. While the setting is still what the Manager wrote
        /// last time, the first previous value is kept (it is the one to put back); otherwise it starts again from now.</summary>
        internal static Dictionary<string, object> Merge(Dictionary<string, object> earlier, bool keyExisted, bool valueExisted, string previous, string written, string utc)
        {
            object last;
            if (earlier != null && earlier.TryGetValue("written", out last) && Same(previous, last as string))
            {
                Dictionary<string, object> kept = new Dictionary<string, object>(earlier);
                kept["written"] = written; kept["utc"] = utc;
                return kept;
            }
            return new Dictionary<string, object> {
                { "key", @"HKLM\SOFTWARE\Khronos\OpenXR\1" }, { "value", "ActiveRuntime" },
                { "key_existed", keyExisted }, { "value_existed", valueExisted && previous != null },
                { "previous", previous }, { "written", written }, { "utc", utc } };
        }

        internal static Dictionary<string, object> Read(string file)
        {
            try
            {
                if (!System.IO.File.Exists(file)) return null;
                return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(file, Encoding.UTF8));
            }
            catch (Exception) { return null; }
        }

        /// <summary>Writes the OpenXR entry whole or not at all; throws when it cannot (then nothing is changed).</summary>
        internal static void RecordOpenXr(string file, bool keyExisted, bool valueExisted, string previous, string written)
        {
            Dictionary<string, object> record = Read(file) ?? new Dictionary<string, object>();
            object earlier;
            record.TryGetValue("openxr", out earlier);
            record["schema"] = 1;
            record["openxr"] = Merge(earlier as Dictionary<string, object>, keyExisted, valueExisted, previous, written, DateTime.UtcNow.ToString("O", System.Globalization.CultureInfo.InvariantCulture));
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(file)));
            string next = file + ".next";
            System.IO.File.WriteAllText(next, new JavaScriptSerializer().Serialize(record), new UTF8Encoding(false));
            if (System.IO.File.Exists(file)) System.IO.File.Replace(next, file, null);
            else System.IO.File.Move(next, file);
        }
    }

    internal static class PcTraces
    {
        internal const string Title = "Remove everything the Manager added to this PC";
        internal const string MenuText = "Remove everything the Manager added to this PC…";
        internal const string DriverBox = "Also remove the USB driver";
        internal const string DriverWarning = "Other Android tools that use this driver may stop seeing their device.";
        internal const string Lasting = "This stays on your PC until you press \"Remove everything the Manager added to this PC\", in the Manager menu.";
        internal const string StopSession = "Stop the session first.";
        internal const string ClosePcVr = "Close the PC VR game window first.";
        internal const string NotTouched = "Not touched: your captures, the .NET runtime, Python, this PC's key for the headset, the headset's permission for this PC, and Steam's own settings and firewall rules.";
        internal static readonly string[] Elevated = { "firewall", "adb_firewall", "openxr", "driver" };

        internal static Dictionary<string, object> Run(string appFolder, string arguments)
        {
            return CompanionState.Run(appFolder, "pc_traces.py", arguments);
        }

        internal static List<Dictionary<string, object>> Items(Dictionary<string, object> result)
        {
            List<Dictionary<string, object>> items = new List<Dictionary<string, object>>();
            object value;
            if (result != null && result.TryGetValue("items", out value) && value is IEnumerable)
                foreach (object item in (IEnumerable)value) { Dictionary<string, object> row = item as Dictionary<string, object>; if (row != null) items.Add(row); }
            return items;
        }

        internal static string Text(Dictionary<string, object> row, string name)
        {
            object value;
            return row != null && row.TryGetValue(name, out value) && value != null ? Convert.ToString(value) : "";
        }

        internal static bool Flag(Dictionary<string, object> row, string name)
        {
            object value;
            return row != null && row.TryGetValue(name, out value) && value is bool && (bool)value;
        }

        [System.Runtime.InteropServices.DllImport("kernel32.dll")] private static extern bool AttachConsole(int processId);

        /// <summary>PFDMHeadset.exe --remove-pc-traces [--list] [--remove-driver]: the same finding and removal without the
        /// window, for when the window does not open. Refused while the Manager is open (pc_traces.py says so).</summary>
        internal static int RunFromCommandLine(string appFolder, string[] args)
        {
            bool list = false, removeDriver = false, accept = false;
            for (int i = 1; i < args.Length; i++)
            {
                if (args[i] == "--list") list = true;
                else if (args[i] == "--remove-driver") removeDriver = true;
                else if (args[i] == "--accept-openxr-path") accept = true;
                else { Write("Usage: PFDMHeadset.exe --remove-pc-traces [--list] [--remove-driver] [--accept-openxr-path]"); return 2; }
            }
            try
            {
                string portableRoot = PortableRuntime.Root(appFolder);
                if (PortableRuntime.Prepared(portableRoot)) PortableRuntime.ConfigureEnvironment(portableRoot);
                Dictionary<string, object> result = Run(appFolder, (list ? "--list" : "--remove") + (removeDriver ? " --remove-driver" : "") + (accept ? " --accept-openxr-path" : ""));
                StringBuilder text = new StringBuilder(Title + Environment.NewLine);
                string ask = "";
                foreach (Dictionary<string, object> row in Items(result)) { text.AppendLine("  " + Text(row, "line")); if (Text(row, "ask").Length > 0) ask = Text(row, "ask"); }
                string blocked = Text(result, "blocked"), summary = Text(result, "summary");
                if (blocked.Length > 0) text.AppendLine(blocked);
                else if (list) text.AppendLine("Nothing was changed. Run it again without --list to remove these.");
                else if (summary.Length > 0) text.AppendLine(summary);
                // The OpenXR runtime from before is in a place the Manager does not know (not Program Files, not a Steam library).
                if (ask.Length > 0 && !accept) text.AppendLine("To put the OpenXR runtime back to " + ask + ", run it again with --accept-openxr-path.");
                text.AppendLine(NotTouched);
                Write(text.ToString().TrimEnd());
                return blocked.Length > 0 || (!list && summary.StartsWith("Some")) ? 1 : 0;
            }
            catch (Exception error) { Write("Could not finish: " + error.Message); return 1; }
        }

        private static void Write(string text)
        {
            if (!Console.IsOutputRedirected) AttachConsole(-1);
            byte[] bytes = Encoding.UTF8.GetBytes(text + Environment.NewLine);
            using (Stream output = Console.OpenStandardOutput()) output.Write(bytes, 0, bytes.Length);
        }
    }

    // A TaskDialog shortens long file names in the middle. Both decisions must show the exact path.
    internal sealed class OpenXrPathDialog : PFDMHeadset.Shown.Form
    {
        internal OpenXrPathDialog(string question)
        {
            Text = "OpenXR runtime";
            StartPosition = FormStartPosition.CenterParent;
            ClientSize = new Size(640, 270);
            MinimumSize = new Size(450, 225);
            MaximizeBox = MinimizeBox = ShowInTaskbar = false;
            Theme.Window(this);
            Icon = SystemIcons.Warning;

            var body = new PFDMHeadset.Shown.NoteBox {
                Name = "runtimeQuestion", Text = question, Multiline = true, WordWrap = true, ReadOnly = true,
                ScrollBars = ScrollBars.Vertical, Dock = DockStyle.Fill, BackColor = Theme.Page, ForeColor = Theme.Ink,
                BorderStyle = BorderStyle.None, TabIndex = 1
            };
            var no = new Button { Text = "&No", DialogResult = DialogResult.No, Size = new Size(105, 37), TabIndex = 0 };
            var yes = new Button { Text = "&Yes", DialogResult = DialogResult.Yes, Size = no.Size, TabIndex = 1 };
            var actions = new FlowLayoutPanel { Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft,
                AutoSize = true, TabIndex = 0 };
            actions.Controls.AddRange(new Control[] { no, yes });
            var page = new Panel { Dock = DockStyle.Fill, Padding = new Padding(18) };
            page.Controls.AddRange(new Control[] { body, actions });
            Controls.Add(page);
            HoverHelp.Text["OpenXrPathDialog/&Yes"] = "Allow the file shown here to be used as the OpenXR runtime on this PC.";
            HoverHelp.Text["OpenXrPathDialog/&No"] = "Leave the current OpenXR runtime unchanged.";
            HoverHelp.Apply(this);
            AcceptButton = CancelButton = no;
            ActiveControl = no;
        }

        internal static bool Ask(IWin32Window owner, string question)
        {
            using (var dialog = new OpenXrPathDialog(question)) return dialog.ShowDialog(owner) == DialogResult.Yes;
        }
    }

    /// <summary>Manager menu → Remove everything the Manager added to this PC…: a list read first (nothing changes),
    /// Remove or Cancel, then the same list read again after the removal.</summary>
    internal sealed class PcTracesDialog : PFDMHeadset.Shown.Form
    {
        private readonly Func<string, Dictionary<string, object>> run;
        private readonly Func<string> blocked;
        private readonly TableLayoutPanel list = new TableLayoutPanel { Name = "pcTracesList", Dock = DockStyle.Fill, ColumnCount = 1, AutoScroll = true, Margin = new Padding(0, 6, 0, 6) };
        private readonly CheckBox driver = new CheckBox { Name = "pcTracesDriver", Text = PcTraces.DriverBox, Checked = false, AutoSize = true, Margin = new Padding(0, 6, 0, 0) };
        private readonly Label status = new Label { Name = "pcTracesStatus", Dock = DockStyle.Fill, Text = "Looking for what the Manager added…", UseMnemonic = false };
        private readonly Button remove = new Button { Name = "pcTracesRemove", Text = "Remove", Size = new Size(150, 38), Margin = new Padding(8, 4, 0, 0), Enabled = false };
        private readonly Button cancel = new Button { Name = "pcTracesCancel", Text = "Cancel", DialogResult = DialogResult.Cancel, Size = new Size(130, 38), Margin = new Padding(8, 4, 0, 0) };
        private List<Dictionary<string, object>> found = new List<Dictionary<string, object>>();
        private bool busy, finished, acceptOpenXr;
        // The OpenXR runtime from before is in a place that is not Program Files or a Steam library: its path is shown and the person says
        // yes or no. The check harness replaces the question.
        internal Func<string, bool> ConfirmOpenXrPath;

        internal PcTracesDialog(string appFolder, Func<string, Dictionary<string, object>> run = null, Func<string> blocked = null)
        {
            ConfirmOpenXrPath = path => OpenXrPathDialog.Ask(this, Pfdm.PcvrCandidate.OpenXrRuntime.AskPutBackText(path));
            this.run = run ?? delegate(string arguments) { return PcTraces.Run(appFolder, arguments); };
            this.blocked = blocked ?? delegate { return null; };
            Text = PcTraces.Title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(720, 540);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (SizeType size in new[] { SizeType.AutoSize, SizeType.Percent, SizeType.AutoSize, SizeType.AutoSize, SizeType.AutoSize, SizeType.Absolute, SizeType.Absolute })
                table.RowStyles.Add(new RowStyle(size, size == SizeType.Percent ? 100 : 0));
            table.RowStyles[5].Height = 46; table.RowStyles[6].Height = 48;
            Controls.Add(table);
            table.Controls.Add(new Label { Name = "pcTracesIntro", AutoSize = true, MaximumSize = new Size(676, 0), UseMnemonic = false,
                Text = "What the Manager added to this PC outside its own folder. Nothing changes until you press the \"Remove\" button." }, 0, 0);
            list.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            Theme.Card(list);
            table.Controls.Add(list, 0, 1);
            table.Controls.Add(new Label { Name = "pcTracesNotTouched", AutoSize = true, MaximumSize = new Size(676, 0), ForeColor = Theme.Muted, UseMnemonic = false, Text = PcTraces.NotTouched }, 0, 2);
            table.Controls.Add(driver, 0, 3);
            table.Controls.Add(new Label { Name = "pcTracesDriverWarning", AutoSize = true, MaximumSize = new Size(676, 0), ForeColor = Theme.Muted, Margin = new Padding(24, 0, 0, 0), UseMnemonic = false, Text = PcTraces.DriverWarning }, 0, 4);
            table.Controls.Add(status, 0, 5);
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(cancel); buttons.Controls.Add(remove);
            table.Controls.Add(buttons, 0, 6);
            CancelButton = cancel;
            // This window is shown without ShowDialog, where a DialogResult does not close it, so Cancel and Esc close it
            // by hand. The leftover box does the same.
            cancel.Click += delegate { Close(); };
            driver.CheckedChanged += delegate { ShowRows(found, false); };
            remove.Click += async delegate { await RemoveAsync(); };
            // Read when shown, never while the window is only built (the interface inventory builds it without showing it).
            Shown += async delegate { await LoadAsync(); };
            Theme.Apply(this, remove);
            HoverHelp.Apply(this);
        }

        // A list for the interface preview (PFDMHeadset.exe --interface-preview); nothing is read from this PC.
        internal static Dictionary<string, object> Sample()
        {
            List<object> items = new List<object>();
            foreach (string[] row in new[] {
                new[] { "addon", "SteamVR add-on for the virtual controllers: not found", "false" },
                new[] { "hand_tracking", "SteamVR hand tracking: not changed by the Manager", "false" },
                new[] { "picture", "Sharper Steam Link picture: not changed by the Manager", "false" },
                new[] { "keep_open", "SteamVR kept open when Steam Link leaves: changed by the Manager, will be put back as it was", "true" },
                new[] { "firewall", "Firewall rule for Steam Link: found, will be removed", "true" },
                new[] { "adb_firewall", "Windows Firewall rules for the Manager's headset connection: found (2), will be removed", "true" },
                new[] { "openxr", "OpenXR runtime: set by the Manager, will go back to Virtual Desktop", "true" },
                new[] { "driver", "USB driver: found (oem12.inf), will be removed", "true" },
                new[] { "shortcut", "Startup shortcut: not found", "false" },
                new[] { "adb", "The Manager's headset connection program: running, will be stopped", "true" },
                new[] { "record", "The Manager's note of the OpenXR change: found, deleted at the end", "true" } })
                items.Add(new Dictionary<string, object> { { "id", row[0] }, { "line", row[1] }, { "act", row[2] == "true" } });
            return new Dictionary<string, object> { { "items", items }, { "blocked", null } };
        }

        internal string Arguments(bool removing)
        {
            return (removing ? "--remove" : "--list") + " --from-manager" + (driver.Checked ? " --remove-driver" : "") + (removing && acceptOpenXr ? " --accept-openxr-path" : "");
        }

        // The driver's line follows the box without reading again. The box is not ticked at first (other Android tools may
        // use the driver), so the list is first read without --remove-driver and says "kept".
        private string Line(Dictionary<string, object> row)
        {
            string line = PcTraces.Text(row, "line");
            if (PcTraces.Text(row, "id") != "driver") return line;
            if (driver.Checked) return line.Replace(", kept", ", will be removed").Replace("could not be read; kept", "could not be read; Windows looks for it when it asks");
            return line.Replace(", will be removed", ", kept").Replace("could not be read; Windows looks for it when it asks", "could not be read; kept");
        }

        // The path of the OpenXR runtime that waits for a confirmation, or "".
        private string OpenXrQuestion()
        {
            foreach (Dictionary<string, object> row in found) { string ask = PcTraces.Text(row, "ask"); if (ask.Length > 0) return ask; }
            return "";
        }

        private bool Acts(Dictionary<string, object> row)
        {
            if (PcTraces.Text(row, "ask").Length > 0) return true;
            if (PcTraces.Text(row, "id") == "driver") return driver.Checked && (PcTraces.Flag(row, "act") || PcTraces.Text(row, "state").EndsWith(", kept") || PcTraces.Text(row, "state").EndsWith("; kept"));
            return PcTraces.Flag(row, "act");
        }

        private void ShowRows(List<Dictionary<string, object>> rows, bool readBack)
        {
            list.SuspendLayout();
            list.Controls.Clear(); list.RowStyles.Clear();
            list.RowCount = rows.Count;
            float scale = Theme.Scale(this);     // these rows are made while the window shows, after it was scaled
            int Px(int value) => (int)Math.Round(value * scale);
            for (int i = 0; i < rows.Count; i++)
            {
                list.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                bool acts = !readBack && Acts(rows[i]);
                list.Controls.Add(new Label { Name = "pcTrace_" + PcTraces.Text(rows[i], "id"), Text = (readBack ? "" : acts ? "• " : "  ") + Line(rows[i]), AutoSize = true, MaximumSize = new Size(Px(650), 0),
                    ForeColor = acts || readBack ? Theme.Ink : Theme.Muted, Margin = new Padding(Px(8), Px(4), Px(8), Px(4)), UseMnemonic = false }, 0, i);
            }
            list.ResumeLayout();
            if (readBack || finished) return;
            bool elevated = false, any = false;
            foreach (Dictionary<string, object> row in rows)
                if (Acts(row)) { any = true; if (Array.IndexOf(PcTraces.Elevated, PcTraces.Text(row, "id")) >= 0) elevated = true; }
            string refusal = blocked();
            remove.Enabled = !busy && any && refusal == null;
            if (!busy) status.Text = refusal ?? (!any ? "Nothing to remove." : elevated ? "Windows asks once for administrator permission." : "Windows does not need to ask for permission.");
        }

        /// <summary>Reads the list now, on this thread (the check harness calls it; the window calls LoadAsync).</summary>
        internal void LoadNow() { Fill(run(Arguments(false)), false); }

        private async Task LoadAsync()
        {
            busy = true;
            string arguments = Arguments(false);
            try { Dictionary<string, object> result = await Task.Run(() => run(arguments)); busy = false; Fill(result, false); }
            catch (Exception error) { busy = false; status.Text = "The list could not be read: " + error.Message; }
        }

        private void Fill(Dictionary<string, object> result, bool readBack)
        {
            found = PcTraces.Items(result);
            if (readBack)
            {
                finished = true;
                remove.Enabled = false; remove.Visible = false; driver.Enabled = false;
                cancel.Text = "Close";
                string summary = PcTraces.Text(result, "summary");
                status.Text = summary.Length > 0 ? summary : PcTraces.Text(result, "blocked");
            }
            ShowRows(found, readBack);
        }

        /// <summary>Removes now, on this thread (the check harness calls it; the button calls RemoveAsync).</summary>
        internal void RemoveNow()
        {
            string refusal = blocked();
            if (refusal != null) { status.Text = refusal; remove.Enabled = false; return; }
            string question = OpenXrQuestion();
            acceptOpenXr = question.Length > 0 && ConfirmOpenXrPath(question);
            Fill(run(Arguments(true)), true);
        }

        /// <summary>The removal starts; it ended (true: done, false: refused or failed). The Manager's own background work would
        /// start again, within seconds, the headset connection program that was just stopped.</summary>
        internal event Action Removing;
        internal event Action<bool> Removed;

        private async Task RemoveAsync()
        {
            if (busy || finished) return;
            string refusal = blocked();
            if (refusal != null) { status.Text = refusal; remove.Enabled = false; return; }
            string question = OpenXrQuestion();
            acceptOpenXr = question.Length > 0 && ConfirmOpenXrPath(question);
            busy = true; remove.Enabled = false; driver.Enabled = false; cancel.Enabled = false;
            if (Removing != null) Removing();
            status.Text = "Removing… Windows asks once for administrator permission when it is needed.";
            string arguments = Arguments(true);
            try { Dictionary<string, object> result = await Task.Run(() => run(arguments)); busy = false; Fill(result, true); }
            catch (Exception error) { busy = false; driver.Enabled = true; status.Text = "Not finished: " + error.Message; ShowRows(found, false); }
            if (Removed != null) Removed(finished);
            cancel.Enabled = true;
        }
    }
}
