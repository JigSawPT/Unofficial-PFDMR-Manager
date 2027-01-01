// What Steam Link needs, one line each, with one button that makes what is missing. Opened from the setup guide and from PC VR
// Direct. StandaloneControl/steamlink_check.py reads it and makes it; this window only shows what it says.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class SteamLinkCheckDialog : PFDMHeadset.Shown.Form
    {
        internal const string Title = "Check Steam Link";
        internal const string Reading = "Checking this PC and the headset\u2026";
        internal const string Fixing = "Fixing what is missing. Windows may ask you to confirm.";
        internal const string AllReady = "Everything Steam Link needs is ready.";
        internal const string SomeMissing = "Something is missing. Press the \"Fix it\" button.";
        internal const string YourTurn = "Something needs you: see the lines marked !";
        internal const string StillThere = "Still error 450? Switch off any VPN, allow SteamVR in any other firewall, and unplug a network cable from the headset. If it stays, press the \"Copy summary\" button and send the text when you ask for help.";
        internal const string WhatFixDoes = "The \"Fix it\" button only turns on the fixes that are missing. You can switch each one off in Manager › Manager functions and fixes.";
        internal const string Copied = "Copied. Paste it in your message.";
        internal const string Failed = "The check did not finish. Try again in a moment.";

        private readonly Func<bool, Dictionary<string, object>> read;      // true: make what is missing first
        private readonly Label headline = new Label { Name = "steamLinkCheckHeadline", Dock = DockStyle.Fill, AutoEllipsis = true };
        private readonly TableLayoutPanel rows = new TableLayoutPanel { Name = "steamLinkCheckRows", Dock = DockStyle.Fill, ColumnCount = 2, AutoScroll = true, Margin = new Padding(0) };
        private readonly Button fix = new Button { Name = "steamLinkCheckFix", Text = "Fix it" };
        private readonly Button again = new Button { Name = "steamLinkCheckAgain", Text = "Check again" };
        private readonly Button copy = new Button { Name = "steamLinkCheckCopy", Text = "Copy summary" };
        private readonly Button close = new Button { Name = "steamLinkCheckClose", Text = "Close", DialogResult = DialogResult.Cancel };
        private bool busy, fixable;
        private string summary;

        internal SteamLinkCheckDialog(string appFolder, bool usbPreferred)
            : this(delegate(bool make) { return CompanionState.Run(appFolder, "steamlink_check.py", "--action " + (make ? "fix" : "check"), usbPreferred, make ? 300000 : 120000); }) { }

        internal SteamLinkCheckDialog(Func<bool, Dictionary<string, object>> reader)
        {
            read = reader;
            Text = Title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(700, 540);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false; MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            var table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 5, Padding = new Padding(20, 14, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 38));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 54));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
            headline.Font = Theme.Font(12F, FontStyle.Bold);
            rows.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 28));
            rows.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            foreach (Button button in new[] { close, copy, again, fix }) { button.Size = new Size(156, 38); button.Margin = new Padding(8, 6, 0, 0); buttons.Controls.Add(button); }
            table.Controls.Add(headline, 0, 0); table.Controls.Add(rows, 0, 1); table.Controls.Add(buttons, 0, 4);
            // Always there: a cause the check cannot see must not end at "everything is ready".
            table.Controls.Add(new Label { Name = "steamLinkCheckStill", Text = StillThere, Dock = DockStyle.Fill, UseMnemonic = false, TextAlign = ContentAlignment.MiddleLeft }, 0, 2);
            table.Controls.Add(new Label { Name = "steamLinkCheckWhatFixDoes", Text = WhatFixDoes, Dock = DockStyle.Fill, UseMnemonic = false, TextAlign = ContentAlignment.MiddleLeft }, 0, 3);
            Controls.Add(table);
            CancelButton = close;
            Theme.Apply(this, fix);
            HoverHelp.Apply(this);
            fix.Click += async delegate { await Read(true); };
            again.Click += async delegate { await Read(false); };
            copy.Click += delegate
            {
                if (String.IsNullOrEmpty(summary)) return;
                try { Clipboard.SetText(summary); headline.Text = Copied; headline.ForeColor = Theme.Ink; }
                catch (System.Runtime.InteropServices.ExternalException) { }      // another program holds the clipboard: press again
            };
            Shown += async delegate { await Read(false); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy && asking) e.Cancel = true; };      // Windows' question is open
            Buttons();
        }

        /// <summary>Opens the check over a window of the Manager and waits until the person closes it.</summary>
        internal static void Open(IWin32Window owner, string appFolder, bool usbPreferred)
        {
            using (var check = new SteamLinkCheckDialog(appFolder, usbPreferred)) check.ShowDialog(owner);
        }

        private bool asking;

        private void Buttons()
        {
            fix.Enabled = !busy && fixable; again.Enabled = !busy; copy.Enabled = !busy && !String.IsNullOrEmpty(summary); close.Enabled = !(busy && asking);
        }

        private async Task Read(bool make)
        {
            if (busy) return;
            busy = true; asking = make; Buttons();
            headline.Text = make ? Fixing : Reading; headline.ForeColor = Theme.Muted;
            Dictionary<string, object> found = null;
            try { found = await Task.Run(delegate { return read(make); }); }
            catch (Exception) { }
            busy = asking = false;
            if (IsDisposed || Disposing) return;
            Fill(found);
        }

        /// <summary>Shows what the check said; null when it gave nothing.</summary>
        internal void Fill(Dictionary<string, object> found)
        {
            object value;
            var items = found != null && found.TryGetValue("items", out value) ? value as IEnumerable : null;
            bool mine = false;
            rows.SuspendLayout();
            while (rows.Controls.Count > 0) rows.Controls[0].Dispose();
            rows.RowStyles.Clear(); rows.RowCount = 0;
            foreach (object each in items ?? new object[0])
            {
                var item = each as Dictionary<string, object>;
                if (item == null) continue;
                string state = FirstUseModel.Text(item, "state");
                mine = mine || state == "problem";
                int row = rows.RowCount++;
                rows.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                rows.Controls.Add(new Label { Text = Mark(state), AutoSize = true, Font = Theme.Font(11F, FontStyle.Bold), ForeColor = Colour(state), Margin = new Padding(0, 4, 0, 4), AccessibleName = state }, 0, row);
                rows.Controls.Add(new Label { Name = "steamLinkCheck_" + FirstUseModel.Text(item, "id"), Text = FirstUseModel.Text(item, "text"), AutoSize = true, MaximumSize = new Size((int)Math.Round(600 * Theme.Scale(this)), 0),
                                              ForeColor = state == "ok" || state == "note" ? Theme.Muted : Theme.Ink, UseMnemonic = false, Margin = new Padding(0, 5, 0, 5) }, 1, row);
            }
            rows.RowCount++; rows.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            rows.ResumeLayout();
            fixable = FirstUseModel.Flag(found, "fixable");
            summary = FirstUseModel.Text(found, "summary");
            string said = FirstUseModel.Text(found, "said");
            headline.Text = items == null ? Failed : said.Length > 0 ? said : fixable ? SomeMissing : mine ? YourTurn : AllReady;
            headline.ForeColor = items == null || said.Length > 0 || fixable || mine ? Theme.Accent : Theme.Good;
            Buttons();
        }

        private static string Mark(string state) { return state == "ok" ? "\u2713" : state == "note" ? "i" : "!"; }
        private static Color Colour(string state) { return state == "ok" ? Theme.Good : state == "note" ? Theme.Muted : Theme.Accent; }

        // For --interface-preview: what a person with error 450 would see; nothing is read from this PC.
        internal static Dictionary<string, object> Sample()
        {
            var items = new List<object>();
            foreach (string[] row in new[] {
                new[] { "steamvr", "ok", "SteamVR is installed on this PC." },
                new[] { "headset", "ok", "The headset answers." },
                new[] { "steam_link", "ok", "Steam Link is on the headset." },
                new[] { "permissions", "ok", "Steam Link has the permissions it asks for." },
                new[] { "firewall", "missing", "Windows Firewall can block Steam Link's picture (error 450)." },
                new[] { "route", "missing", "Steam can find the headset by a second route that brings no picture (error 450)." },
                new[] { "cable", "note", "The headset uses a network cable. With the cable in, it can turn Wi-Fi debugging off, and the Manager cannot reach it then." } })
                items.Add(new Dictionary<string, object> { { "id", row[0] }, { "state", row[1] }, { "text", row[2] } });
            return new Dictionary<string, object> { { "items", items }, { "fixable", true }, { "summary", "sample" } };
        }
    }
}
