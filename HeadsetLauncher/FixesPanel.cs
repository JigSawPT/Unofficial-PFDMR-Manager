// The Manager's optional fixes for faults of the headset, Steam Link, SteamVR and Virtual Desktop:
// one switch per fix (or one choice, for Steam Link's pause), in Manager functions and fixes. Each fix reads as the
// problem, what the Manager does about it and the versions where it was seen. StandaloneControl/workarounds.py is the one list: it gives the
// rows (--list), saves a choice (--set, which also does what the PC must do at once, such as removing the firewall rule),
// and switches them all off or back to the recommended choice (--all-off, --recommended). The fixes that change the
// headset for good are left out of those two buttons and change one at a time.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Linq;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    /// <summary>The launcher's own reading of state/workarounds.json for the fixes it starts itself, without Python.
    /// Same rules as workarounds.enabled: a name not in the file has its default, a damaged file is off.</summary>
    internal static class WorkaroundsState
    {
        // What the Steam Link guard (steamlink_guard.py) does; one box used to switch them together.
        internal static readonly string[] SteamLinkGuardFixes = { "steamlink_keeper", "steamlink_answer_permissions", "steamlink_move_task", "steamlink_close_permission_request" };

        internal static string File(string appFolder) { return Path.Combine(appFolder, "state", "workarounds.json"); }

        internal static bool On(string appFolder, string name, bool byDefault)
        {
            string path = File(appFolder);
            try
            {
                object chosen;
                if (System.IO.File.Exists(path))
                {
                    Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(path, Encoding.UTF8));
                    if (data == null) return false;
                    foreach (object value in data.Values) if (!(value is bool)) return false;
                    if (data.TryGetValue(name, out chosen)) return (bool)chosen;
                }
                // The old Steam Link box, when switched off, still means these are off while the file does not
                // name them, file or no file (workarounds.choices).
                return Array.IndexOf(SteamLinkGuardFixes, name) >= 0 && OldSteamLinkBoxOff(appFolder) ? false : byDefault;
            }
            catch (Exception) { return false; }
        }

        private static bool OldSteamLinkBoxOff(string appFolder)
        {
            try
            {
                Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(CompanionState.File(appFolder), Encoding.UTF8));
                object value;
                return data != null && data.TryGetValue("steamlink_guard", out value) && value is bool && !(bool)value;
            }
            catch (Exception) { return false; }
        }

        /// <summary>The Steam Link guard runs while at least one of the fixes it does is on.</summary>
        internal static bool SteamLinkGuardWanted(string appFolder)
        {
            return On(appFolder, "steamlink_keeper", true) || On(appFolder, "steamlink_answer_permissions", true)
                || On(appFolder, "steamlink_move_task", true) || On(appFolder, "steamlink_close_permission_request", true)
                || On(appFolder, "steamlink_presence_hold", true);
        }

        /// <summary>The Manager keeps the headset's Wi-Fi awake (its own hold, sessions and PC VR) only while this fix is on.</summary>
        internal static bool WifiAwake(string appFolder) { return On(appFolder, "headset_wifi_awake", true); }

        /// <summary>Reads a legacy panels_off_on_charge choice from state/workarounds.json (before it moved to Headset settings).</summary>
        internal static bool? LegacyPanelsOffChoice(string appFolder)
        {
            try
            {
                string path = File(appFolder);
                if (!System.IO.File.Exists(path)) return null;
                Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(path, Encoding.UTF8));
                object value;
                return data != null && data.TryGetValue("panels_off_on_charge", out value) && value is bool ? (bool?)((bool)value) : null;
            }
            catch (Exception) { return null; }
        }

        /// <summary>Runs workarounds.py and returns its whole answer; throws with the sentence to show.</summary>
        internal static Dictionary<string, object> Run(string appFolder, string arguments, bool usbSelected, int timeoutMs)
        {
            ProcessStartInfo info = new ProcessStartInfo
            {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "workarounds.py")) + " " + arguments,
                WorkingDirectory = appFolder, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            ConnectionEnv.Apply(info, usbSelected);
            using (Process process = Process.Start(info))
            {
                Task<string> errors = process.StandardError.ReadToEndAsync();
                Task<string> reading = process.StandardOutput.ReadToEndAsync();
                if (timeoutMs > 0 && !process.WaitForExit(timeoutMs))
                {
                    try { process.Kill(true); } catch (Exception) { }
                    throw new TimeoutException("The list of fixes did not answer in time.");
                }
                process.WaitForExit(); errors.Wait();
                string output = reading.Result;
                JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
                Dictionary<string, object> reply = String.IsNullOrWhiteSpace(output) ? null : json.Deserialize<Dictionary<string, object>>(output);
                object success, value;
                if (reply == null || !reply.TryGetValue("success", out success) || !(success is bool) || !(bool)success)
                    throw new InvalidOperationException(reply != null && reply.TryGetValue("error", out value) ? Convert.ToString(value) : "The list of fixes did not answer. " + errors.Result);
                return reply;
            }
        }

        internal static List<Dictionary<string, object>> Rows(Dictionary<string, object> reply)
        {
            List<Dictionary<string, object>> rows = new List<Dictionary<string, object>>();
            object value;
            IEnumerable list = reply != null && reply.TryGetValue("fixes", out value) ? value as IEnumerable : null;
            if (list != null) foreach (object item in list) { Dictionary<string, object> row = item as Dictionary<string, object>; if (row != null) rows.Add(row); }
            return rows;
        }

        /// <summary>The part of the reply that says what every session does ("always_on": heading, about and items), or null.</summary>
        internal static Dictionary<string, object> AlwaysOn(Dictionary<string, object> reply)
        {
            object value;
            return reply != null && reply.TryGetValue("always_on", out value) ? value as Dictionary<string, object> : null;
        }

        internal static string Text(Dictionary<string, object> row, string key) { object value; return row.TryGetValue(key, out value) && value != null ? Convert.ToString(value) : ""; }

        internal static bool Flag(Dictionary<string, object> row, string key) { object value; return row.TryGetValue(key, out value) && value is bool && (bool)value; }
    }

    /// <summary>The fixes, in tabs with no scroll: one tab per scenario, in each the fixes from the one you
    /// notice most to the one you notice least, two to a line, each with its box (or its choice); the problem, what the Manager does and where it
    /// was seen show below for the fix the mouse or the focus is on. The fixes that change the headset for good have a box of their own, which the
    /// three buttons do not touch. The last tab says what every session does and why it has no switch.</summary>
    internal sealed class FixesPanel : Panel
    {
        internal const string Intro = "Each fix works around a fault in the headset, Steam Link, SteamVR or Virtual Desktop.";
        internal const string AboutHeading = "About this list";
        // Recommendations stand on the newest Steam Link and SteamVR and say they work on
        // the tested headset; the versions come from workarounds.TESTED_ON (row tested_on).
        internal const string AboutRecommended = "what works on our own headset with the newest Steam Link and SteamVR: ";
        internal const string RecommendedOn = "It works on our headset.";
        internal const string RecommendedOff = "Our headset works well without it.";
        // In each group the fixes good with any version, then those for some versions.
        internal const string KindAny = "Good with any version";
        internal const string KindAnyAbout = "These help whatever the version of the headset software, Steam Link, SteamVR or Virtual Desktop.";
        internal const string KindSome = "For the versions where the problem was seen";
        internal const string KindSomeAbout = "A newer version may fix the problem. Then you can turn the fix off.";
        internal const string AboutAllOff = "the Manager does none of the fixes, so you can try a new version. What you had is kept. Changes that stay on the headset and Always on are not touched.";
        internal const string AboutMine = "puts every fix back as it was before you first pressed the \"Turn all fixes off\" or \"Back to recommended\" button (only after one of them).";
        internal const string AboutRecommendedButton = "puts every fix at its recommended setting. Back to my choices brings your own choices back.";
        internal const string Reading = "Reading the fixes…";
        internal const string DamagedText = "Your fixes file was damaged; fixes are off until you press the \"Back to recommended\" button.";
        internal const string WhatHappens = "What happens:";
        internal const string WhatItDoes = "What the Manager does:";
        internal const string SeenOn = "Seen on:";
        internal const string RecommendedCaption = "Recommended:";
        internal const string NowCaption = "Now:";
        // Beside the fixes for Steam Link's error 450, the check that says what is missing and sets it up.
        internal const string CheckAbout = "Steam Link shows error 450?";
        internal const string CheckButton = "Check Steam Link";
        // Some fixes have no switch; this part says what each does and why (workarounds.ALWAYS_ON).
        internal const string AlwaysOnDoes = "What it does:";
        internal const string AlwaysOnWhy = "Why it has no switch:";
        // A button called Back to recommended must never leave a row different from the recommendation that row shows,
        // without saying so. The four fixes that change the headset for good are not touched by the buttons, and the window says it next to them.
        internal const string StaysHeading = "Changes that stay on the headset";
        internal const string StaysAbout = "These are not changed by the \"Turn all fixes off\", \"Back to recommended\" or \"Back to my choices\" buttons. They change the headset for good, until you switch them off here. Change each one yourself.";
        internal const string NotByButtons = "The buttons at the top leave this one as it is; only you change it.";

        /// <summary>The warning for a damaged workarounds.json (workarounds.py --list says damaged), or null.</summary>
        internal static string Warning(Dictionary<string, object> reply)
        {
            return reply != null && WorkaroundsState.Flag(reply, "damaged") ? DamagedText : null;
        }

        // Sizes are pixels at 100 %. On a real PerMonitorV2 monitor, Px() scales by DeviceDpi / 96 while F() keeps true
        // point sizes (which GDI scales by DeviceDpi); in the offline check harness (no handle), LayoutScale scales both
        // pixels and fonts so "it fits without scrolling" is proved at 100 %, 150 % and 300 % from the real texts and fonts.
        internal static float LayoutScale = 1F;
        internal static int S(int value) { return (int)Math.Round(value * LayoutScale); }
        private Font F(float points, FontStyle style) { return Theme.Font(points * LayoutScale * Theme.TextZoom(this), style); }
        private float PixelScale { get { return LayoutScale * Theme.TextZoom(this) * (IsHandleCreated ? DeviceDpi / 96F : 1F); } }
        private int Px(int value) { return (int)Math.Round(value * PixelScale); }
        internal const int StripHeight = 28;
        internal int CompactWidth { get; set; }
        private bool Compact => CompactWidth > 0;
        private int ContentWidth => (Compact ? CompactWidth : PageWidth) - 2 * PagePadding;
        internal int RequiredHeight => (needed.Count == 0 ? 0 : needed.Max()) + strip.Height;
        internal const int PageWidth = 1200;           // the window's width (CompanionDialog.WindowWidth) less its margins
        internal const int ColumnGap = 8;
        internal const int ColumnWidth = (PageWidth - 2 * PagePadding - ColumnGap) / 2;
        internal const int DetailsHeight = 190;
        internal const int PagePadding = 4;
        internal const string AlwaysOnTab = "Always on";

        private readonly FlowLayoutPanel strip = new FlowLayoutPanel { Name = "fixesTabStrip", Dock = DockStyle.Top, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, Margin = new Padding(0), Padding = new Padding(0) };
        private readonly List<Button> tabButtons = new List<Button>();
        private readonly List<Panel> pages = new List<Panel>();
        private readonly List<string> tabNames = new List<string>();
        private readonly List<int> tabNumbers = new List<int>();
        private readonly List<Label> counts = new List<Label>();
        private readonly List<Panel> detailPanels = new List<Panel>();
        private readonly List<int> needed = new List<int>();           // for each tab: the height the list and the details need (the proof compares it with PageHeight)
        private readonly List<int> detailsNeeded = new List<int>();   // for each tab: the tallest details text of its fixes
        private readonly Dictionary<string, Control> cellOf = new Dictionary<string, Control>();
        private readonly Dictionary<string, int> pageOf = new Dictionary<string, int>();
        private readonly Dictionary<string, Label> marks = new Dictionary<string, Label>();
        private readonly Dictionary<int, Dictionary<string, object>> pinned = new Dictionary<int, Dictionary<string, object>>();
        private readonly Dictionary<string, ComboBox> combos = new Dictionary<string, ComboBox>();
        private readonly Dictionary<string, CheckBox> boxes = new Dictionary<string, CheckBox>();
        private readonly Dictionary<string, List<string>> choiceValues = new Dictionary<string, List<string>>();
        private readonly Dictionary<string, bool> saved = new Dictionary<string, bool>();
        private readonly Dictionary<string, string> savedChoice = new Dictionary<string, string>();
        private readonly Dictionary<string, Dictionary<string, object>> fixes = new Dictionary<string, Dictionary<string, object>>();
        private List<Dictionary<string, object>> lastRows;
        private Font bodyFont, boldFont, detailFont;
        private int selectedTab;

        internal FixesPanel()
        {
            Name = "fixesPanel";
            Dock = DockStyle.Fill;
            Margin = new Padding(0, 4, 0, 4);
            Controls.Add(strip);
            Controls.Add(new Label { Name = "fixesReading", Text = Reading, AutoSize = true, ForeColor = Theme.Muted, UseMnemonic = false, Location = new Point(8, StripHeight + 8) });
        }

        /// <summary>What every session does and why it has no switch (workarounds.py "always_on": heading, about, items), shown in the last tab
        /// the next time the list is filled. Null or empty: no such tab.</summary>
        internal Dictionary<string, object> AlwaysOn { get; set; }

        /// <summary>The height of the page of each tab at the design size (the window leaves this much under the tab strip).</summary>
        internal static int PageHeight { get { return CompanionDialog.FixesAreaHeight - StripHeight - 10; } }

        /// <summary>For each tab, how many pixels its list and its details need, at the current Scale; the proof compares them with S(PageHeight).</summary>
        internal int[] Needed { get { return needed.ToArray(); } }

        /// <summary>For each tab, the tallest details text of its fixes, at the current Scale; the proof compares it with S(DetailsHeight).</summary>
        internal int[] DetailsNeeded { get { return detailsNeeded.ToArray(); } }

        internal string[] TabNames { get { return tabNames.ToArray(); } }

        private static List<Control> Copy(Control.ControlCollection collection)
        {
            List<Control> copy = new List<Control>();
            foreach (Control control in collection) copy.Add(control);
            return copy;
        }

        private int MeasureHeight(string text, Font font, int width)
        {
            Size proposed = new Size(Math.Max(1, width), 0);
            TextFormatFlags flags = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix;
            if (IsHandleCreated)
            {
                // WinForms scales the font of a newly parented label, but the
                // measurement runs before it has a parent or a native handle.
                using (Graphics g = CreateGraphics())
                using (Font measured = Theme.Font(font.SizeInPoints * DeviceDpi / Theme.StartDpi, font.Style))
                    return TextRenderer.MeasureText(g, text, measured, proposed, flags).Height;
            }
            return TextRenderer.MeasureText(text, font, proposed, flags).Height;
        }

        private int MeasureWidth(string text, Font font)
        {
            Size proposed = new Size(int.MaxValue, int.MaxValue);
            TextFormatFlags flags = TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix;
            if (IsHandleCreated)
            {
                // WinForms scales the font of a newly parented label, but the
                // measurement runs before it has a parent or a native handle.
                using (Graphics g = CreateGraphics())
                using (Font measured = Theme.Font(font.SizeInPoints * DeviceDpi / Theme.StartDpi, font.Style))
                    return TextRenderer.MeasureText(g, text, measured, proposed, flags).Width;
            }
            return TextRenderer.MeasureText(text, font, proposed, flags).Width;
        }

        private Label Words(string name, string text, Font font, Color color, int x, int y, int width)
        {
            // A line is drawn about one pixel in sixteen taller than it is measured: a little more height than the measure, so that no line is cut.
            int height = (int)Math.Ceiling(MeasureHeight(text, font, width) * 1.07) + Px(3);
            return new Label { Name = name, Text = text, Font = font, ForeColor = color, AutoSize = false, UseMnemonic = false, Location = new Point(x, y), Size = new Size(width, height) };
        }

        /// <summary>Captions with their texts, one line of the stack each, from y; the text wraps to the width. Returns the y below it.</summary>
        private int Stack(Control host, string name, List<string[]> lines, int x, int y, int width, Color color, Font text)
        {
            int captionWidth = Px(140), gap = Px(6), number = 0;
            // "What the Manager does:" was wider than 140 and broke onto two lines; the column takes the widest caption.
            foreach (string[] line in lines) captionWidth = Math.Max(captionWidth, MeasureWidth(line[0], boldFont) + Px(10));
            foreach (string[] line in lines)
            {
                Color textColor = line.Length > 2 && line[2] == "warn" ? Theme.Warning : line[0] == SeenOn ? Theme.Muted : color;
                Label caption = Words(name + "Caption_" + number, line[0], boldFont, Theme.Muted, x, y, captionWidth);
                Label words = Words(name + "_" + number, line[1], text, textColor, x + captionWidth + gap, y, width - captionWidth - gap);
                host.Controls.Add(caption); host.Controls.Add(words);
                y += Math.Max(caption.Height, words.Height) + Px(2);
                number++;
            }
            return y;
        }

        private void SelectTab(int index)
        {
            selectedTab = index;
            for (int i = 0; i < pages.Count; i++)
            {
                pages[i].Visible = i == index;
                tabButtons[i].BackColor = i == index ? Theme.Surface : Theme.Page;
                tabButtons[i].ForeColor = i == index ? Theme.Ink : tabButtons[i].Tag is int && (int)tabButtons[i].Tag > 0 ? Theme.Warning : Theme.Muted;
                tabButtons[i].Font = Theme.Font(10F * LayoutScale * Theme.FontScale(this), i == index ? FontStyle.Bold : FontStyle.Regular);
                tabButtons[i].AccessibleDescription = i == index ? "Selected tab" : "";
            }
        }

        internal int SelectedTab { get { return selectedTab; } }

        internal void ShowTab(int index) { if (index >= 0 && index < pages.Count) SelectTab(index); }

        /// <summary>Raised when the person ticks or unticks a fix, or picks another choice.</summary>
        internal bool KeepAllowedSelected => boxes.TryGetValue("keep_pc_allowed", out var box) && box.Checked;
        internal event Action Changed;

        internal IEnumerable<CheckBox> Boxes { get { return boxes.Values; } }

        internal IEnumerable<ComboBox> Combos { get { return combos.Values; } }

        /// <summary>The choices a row offers as (value, label), empty for a fix that is a plain switch.</summary>
        internal static List<string[]> Options(Dictionary<string, object> row)
        {
            List<string[]> options = new List<string[]>();
            object value;
            IEnumerable items = row.TryGetValue("options", out value) ? value as IEnumerable : null;
            if (items == null || value is string) return options;
            foreach (object item in items)
            {
                List<string> pair = new List<string>();
                IEnumerable parts = item as IEnumerable;
                if (parts == null || item is string) continue;
                foreach (object part in parts) pair.Add(Convert.ToString(part));
                if (pair.Count >= 2) options.Add(new string[] { pair[0], pair[1] });
            }
            return options;
        }

        private static string OptionLabel(List<string[]> options, string value)
        {
            foreach (string[] option in options) if (option[0] == value) return option[1];
            return value;
        }

        /// <summary>Builds the tabs from workarounds.py's list. A fix that is only a proposal, or only a half of a choice, is not shown.</summary>
        internal void Fill(List<Dictionary<string, object>> rows)
        {
            lastRows = rows;
            SuspendLayout();
            foreach (Control old in Copy(Controls)) if (old != strip) { Controls.Remove(old); old.Dispose(); }
            foreach (Button old in tabButtons) { strip.Controls.Remove(old); old.Dispose(); }
            tabButtons.Clear(); pages.Clear(); tabNames.Clear(); tabNumbers.Clear(); counts.Clear(); detailPanels.Clear(); needed.Clear(); detailsNeeded.Clear();
            boxes.Clear(); combos.Clear(); choiceValues.Clear(); saved.Clear(); savedChoice.Clear(); fixes.Clear(); cellOf.Clear(); pageOf.Clear(); marks.Clear(); pinned.Clear();
            if (bodyFont != null) { bodyFont.Dispose(); boldFont.Dispose(); detailFont.Dispose(); }
            bodyFont = F(9F, FontStyle.Regular); boldFont = F(9F, FontStyle.Bold); detailFont = F(9F, FontStyle.Regular);
            strip.WrapContents = Compact;
            strip.Height = Px(Compact ? StripHeight * 3 : StripHeight);
            List<Dictionary<string, object>> shown = Ordered(rows);
            string testedOn = rows.Count > 0 ? WorkaroundsState.Text(rows[0], "tested_on") : "";
            for (int position = 0; position < shown.Count; )
            {
                int number = TabNumber(shown[position]);
                List<Dictionary<string, object>> mine = new List<Dictionary<string, object>>();
                while (position < shown.Count && TabNumber(shown[position]) == number) mine.Add(shown[position++]);
                AddFixPage(number, TabTitle(mine[0]), mine);
            }
            AddAlwaysOnPage(testedOn);
            foreach (Panel page in pages) { Controls.Add(page); Theme.Apply(page); }
            strip.SendToBack();          // WinForms docks the last control first: the strip goes before the pages, which take what it leaves
            for (int i = 0; i < pages.Count; i++)
            {
                int at = i;
                using (Font font = F(10F, FontStyle.Bold))
                {
                    Button tab = new Button { Name = "fixesTab_" + i, Text = tabNames[i], FlatStyle = FlatStyle.Flat, UseVisualStyleBackColor = false, UseMnemonic = false, Cursor = Cursors.Hand,
                                              Margin = new Padding(0, 0, Px(6), 0), Size = new Size(MeasureWidth(tabNames[i], font) + Px(36), Px(26)) };
                    tab.FlatAppearance.BorderSize = 0;
                    tab.Click += delegate { SelectTab(at); };
                    tabButtons.Add(tab); strip.Controls.Add(tab);
                }
            }
            RefreshMarks();
            ResumeLayout();
        }

        protected override void OnDpiChangedAfterParent(EventArgs e)
        {
            base.OnDpiChangedAfterParent(e);
            RefreshScale();
        }

        internal void RefreshScale()
        {
            if (lastRows == null) return;
            Dictionary<string, object> shownNow = ShownValues();
            Dictionary<string, bool> keptSaved = new Dictionary<string, bool>(saved);
            Dictionary<string, string> keptSavedChoice = new Dictionary<string, string>(savedChoice);
            int tab = selectedTab;
            Dictionary<int, string> pinnedNames = new Dictionary<int, string>();
            foreach (KeyValuePair<int, Dictionary<string, object>> item in pinned)
            {
                string n = WorkaroundsState.Text(item.Value, "name");
                if (n.Length > 0) pinnedNames[item.Key] = n;
            }
            Fill(lastRows);
            foreach (KeyValuePair<string, bool> item in keptSaved) if (saved.ContainsKey(item.Key)) saved[item.Key] = item.Value;
            foreach (KeyValuePair<string, string> item in keptSavedChoice) if (savedChoice.ContainsKey(item.Key)) savedChoice[item.Key] = item.Value;
            ShowValues(shownNow);
            foreach (KeyValuePair<int, string> item in pinnedNames)
            {
                Dictionary<string, object> row;
                if (fixes.TryGetValue(item.Value, out row)) { pinned[item.Key] = row; ShowDetails(item.Key, row); }
            }
            if (pages.Count > 0) SelectTab(Math.Min(tab, pages.Count - 1));
            HoverHelp.Apply(this);
        }

        private static int TabNumber(Dictionary<string, object> row)
        {
            string text = WorkaroundsState.Text(row, "tab_index");
            int number;
            return int.TryParse(text, out number) ? number : 0;
        }

        private static string TabTitle(Dictionary<string, object> row)
        {
            string title = WorkaroundsState.Text(row, "tab");
            return title.Length > 0 ? title : WorkaroundsState.Text(row, "group");
        }

        /// <summary>The fixes to show, tab by tab and, inside a tab, from the one you notice most to the one you notice least (the row's rank).
        /// A proposal, or half of a choice, is not shown.</summary>
        internal static List<Dictionary<string, object>> Ordered(List<Dictionary<string, object>> rows)
        {
            List<Dictionary<string, object>> shown = new List<Dictionary<string, object>>();
            foreach (Dictionary<string, object> row in rows)
                if (WorkaroundsState.Flag(row, "available") && !WorkaroundsState.Flag(row, "hidden")) shown.Add(row);
            // A stable order: tab number, then rank, then the list's own order.
            List<KeyValuePair<int, Dictionary<string, object>>> keyed = new List<KeyValuePair<int, Dictionary<string, object>>>();
            for (int i = 0; i < shown.Count; i++) keyed.Add(new KeyValuePair<int, Dictionary<string, object>>(i, shown[i]));
            keyed.Sort(delegate(KeyValuePair<int, Dictionary<string, object>> a, KeyValuePair<int, Dictionary<string, object>> b)
            {
                int byTab = TabNumber(a.Value).CompareTo(TabNumber(b.Value));
                if (byTab != 0) return byTab;
                int rankA, rankB;
                int.TryParse(WorkaroundsState.Text(a.Value, "rank"), out rankA); int.TryParse(WorkaroundsState.Text(b.Value, "rank"), out rankB);
                int byRank = rankA.CompareTo(rankB);
                return byRank != 0 ? byRank : a.Key.CompareTo(b.Key);
            });
            List<Dictionary<string, object>> result = new List<Dictionary<string, object>>();
            foreach (KeyValuePair<int, Dictionary<string, object>> item in keyed) result.Add(item.Value);
            return result;
        }

        private static bool Differs(Dictionary<string, object> row)
        {
            return Options(row).Count > 0 ? WorkaroundsState.Text(row, "choice") != WorkaroundsState.Text(row, "default_choice")
                : WorkaroundsState.Flag(row, "on") != WorkaroundsState.Flag(row, "default");
        }

        private void AddFixPage(int number, string title, List<Dictionary<string, object>> rows)
        {
            int index = pages.Count;
            Panel page = new Panel { Name = "fixPage_" + index, Dock = DockStyle.Fill, Visible = false };
            pages.Add(page); tabNames.Add(title); tabNumbers.Add(number);
            int x0 = Px(PagePadding), x1 = x0 + Px(ColumnWidth + ColumnGap), width = Px(Compact ? ContentWidth : ColumnWidth), y = Px(4);
            Label count = Words("fixTabCount_" + index, "x", bodyFont, Theme.Muted, x0, y, Px(ContentWidth));

            count.Height = Px(16);
            counts.Add(count); page.Controls.Add(count);
            y += Px(17);
            if (rows.Any(row => AboutError450(row))) y = AddCheck(page, count, x0, y, rows.Any(row => Options(row).Count > 0));
            List<Dictionary<string, object>> wide = new List<Dictionary<string, object>>(), plain = new List<Dictionary<string, object>>(), stays = new List<Dictionary<string, object>>();
            foreach (Dictionary<string, object> row in rows)
                (WorkaroundsState.Flag(row, "permanent") ? stays : Options(row).Count > 0 ? wide : plain).Add(row);
            foreach (Dictionary<string, object> row in wide) y += AddCell(page, index, row, x0, y, width, !Compact);
            int left = y, right = y;
            int firstColumn = Compact || stays.Count > 0 ? plain.Count : BalancedSplit(plain, width);
            for (int i = 0; i < plain.Count; i++)
            {
                if (i < firstColumn) left += AddCell(page, index, plain[i], x0, left, width, false);
                else right += AddCell(page, index, plain[i], x1, right, width, false);
            }
            if (stays.Count > 0)
            {
                if (Compact) { x1 = x0; y = left + Px(6); }
                GroupBox box = new GroupBox { Name = "fixStaysBox", Text = StaysHeading, Font = boldFont, Location = new Point(x1, y), Width = width };
                int inner = Px(12), innerWidth = width - 2 * inner, boxY = Px(32);
                Label about = Words("fixStaysAbout", StaysAbout, bodyFont, Theme.Muted, inner, boxY, innerWidth);
                box.Controls.Add(about);
                boxY += about.Height + Px(4);
                foreach (Dictionary<string, object> row in stays) boxY += AddCell(box, index, row, inner, boxY, innerWidth, false);
                box.Height = boxY + Px(8);
                page.Controls.Add(box);
                right = y + box.Height;
            }
            Panel details = new Panel { Name = "fixDetails_" + index, Location = new Point(x0, Px(PageHeight - DetailsHeight - 4)), Size = new Size(Px(ContentWidth), Px(DetailsHeight)) };
            detailPanels.Add(details); page.Controls.Add(details);
            needed.Add(Math.Max(left, right) + Px(4) + Px(DetailsHeight) + Px(4));
            int tallest = 0;
            foreach (Dictionary<string, object> row in rows) tallest = Math.Max(tallest, DetailsContent(row, null));
            detailsNeeded.Add(tallest);
            if (Compact)
            {
                details.Top = Math.Max(left, right) + Px(8);
                details.Height = tallest + Px(6);
                needed[index] = details.Bottom + Px(4);
            }
            if (rows.Count > 0)
            {
                Dictionary<string, object> initial = DefaultPinnedRow(rows);
                pinned[index] = initial;
                ShowDetails(index, initial);
            }
        }

        internal event Action CheckSteamLink;

        private static bool AboutError450(Dictionary<string, object> row)
        {
            string name = WorkaroundsState.Text(row, "name");
            return name == "steamlink_udp_rule" || name == "steamlink_ipv6_discovery";
        }

        /// <summary>The question and the button, at the right of the page's first line. Returns where the fixes start.</summary>
        private int AddCheck(Panel page, Label count, int x0, int y, bool roomBelow)
        {
            int right = x0 + Px(ContentWidth);
            int wide;
            using (Font font = F(10F, FontStyle.Bold)) wide = MeasureWidth(CheckButton, font) + Px(36);      // the size the buttons of the window get
            Button check = new Button { Name = "fixesCheckSteamLink", Text = CheckButton, UseMnemonic = false, Size = new Size(wide, Px(26)) };
            check.Location = new Point(right - check.Width, Px(1));
            check.Click += delegate { if (CheckSteamLink != null) CheckSteamLink(); };
            int asked = MeasureWidth(CheckAbout, bodyFont) + Px(16);
            Label about = Words("fixesCheckAbout", CheckAbout, bodyFont, Theme.Ink, check.Left - asked - Px(6), Px(5), asked);
            if (Compact)
            {
                about.Location = new Point(x0, y + Px(5)); check.Location = new Point(x0 + asked + Px(6), y);
                y += check.Height + Px(4);
            }
            else
            {
                count.Width = Math.Max(Px(100), about.Left - x0 - Px(8));
                if (!roomBelow) y += Px(8);
            }
            page.Controls.Add(about); page.Controls.Add(check);
            return y;
        }

        /// <summary>True for a fix that is ticked but not in Windows yet (workarounds.py "not_set_up").</summary>
        private bool NotSetUp(string name)
        {
            return WorkaroundsState.Flag(fixes[name], "not_set_up") && boxes.ContainsKey(name) && boxes[name].Checked;
        }

        internal static string NotSetUpSummary(int count)
        {
            return count == 0 ? "" : count == 1 ? " One is ticked but not set up in Windows yet (marked \u25CF)."
                : " " + count + " are ticked but not set up in Windows yet (marked \u25CF).";
        }

        /// <summary>First differing fix on a tab (non-permanent preferred) so the details panel matches the marked row on open.</summary>
        private Dictionary<string, object> DefaultPinnedRow(List<Dictionary<string, object>> rows)
        {
            Dictionary<string, object> permanentDiff = null;
            foreach (Dictionary<string, object> row in rows)
            {
                string name = WorkaroundsState.Text(row, "name");
                if (!fixes.ContainsKey(name) || !LiveDiffers(name) && !NotSetUp(name)) continue;
                if (!WorkaroundsState.Flag(row, "permanent")) return row;
                if (permanentDiff == null) permanentDiff = row;
            }
            return permanentDiff ?? rows[0];
        }

        /// <summary>How many of the plain fixes go in the left column: the split that makes the taller column shortest, so a column of
        /// two-line titles does not run under the details. The order stays
        /// the same, down the left column and then down the right; on a tie the left column keeps the extra fix, as before.</summary>
        private int BalancedSplit(List<Dictionary<string, object>> plain, int width)
        {
            int cw = width - Px(14), total = 0;
            int[] heights = new int[plain.Count];
            for (int i = 0; i < plain.Count; i++)
            {
                heights[i] = Math.Max(Px(22), MeasureHeight(WorkaroundsState.Text(plain[i], "title"), bodyFont, cw - Px(26)) + Px(4)) + Px(2);
                total += heights[i];
            }
            int best = (plain.Count + 1) / 2, bestTaller = int.MaxValue, left = 0;
            for (int k = 0; k <= plain.Count; k++)
            {
                int taller = Math.Max(left, total - left);
                if (taller < bestTaller || (taller == bestTaller && k == (plain.Count + 1) / 2)) { best = k; bestTaller = taller; }
                if (k < plain.Count) left += heights[k];
            }
            return best;
        }

        /// <summary>One fix: its box (or its title and list, for a choice) at x, y, in a column of this width; returns the height it takes.</summary>
        private int AddCell(Control host, int pageIndex, Dictionary<string, object> row, int x, int y, int width, bool wide)
        {
            string name = WorkaroundsState.Text(row, "name"), title = WorkaroundsState.Text(row, "title");
            fixes[name] = row; pageOf[name] = pageIndex;
            // A row that is not as recommended is marked on the row itself, in a gutter on its left, without the mouse on it.
            int gutter = Px(14), cx = x + gutter, cw = width - gutter;
            Label mark = new Label { Name = "fixMark_" + name, Text = "", Font = boldFont, ForeColor = Theme.Warning, AutoSize = false, UseMnemonic = false, Location = new Point(x, y + Px(2)), Size = new Size(gutter, Px(18)) };
            host.Controls.Add(mark); marks[name] = mark;
            // The details follow the mouse while it is on a fix, and go back to the fix last clicked or focused when it leaves; they never go blank.
            Action preview = delegate { ShowDetails(pageOf[name], fixes[name]); };
            Action leave = delegate { Dictionary<string, object> kept; if (pinned.TryGetValue(pageOf[name], out kept)) ShowDetails(pageOf[name], kept); };
            Action pin = delegate { pinned[pageOf[name]] = fixes[name]; ShowDetails(pageOf[name], fixes[name]); };
            List<string[]> options = Options(row);
            if (options.Count > 0)
            {
                int titleWidth = wide ? Px(640) : cw;
                Label label = Words("fixTitle_" + name, title, bodyFont, Theme.Ink, cx, y + Px(2), titleWidth);
                ComboBox combo = new ComboBox { Name = "fix_" + name, AccessibleName = title, DropDownStyle = ComboBoxStyle.DropDownList, Width = Px(340), Font = bodyFont };
                List<string> values = new List<string>();
                foreach (string[] option in options) { combo.Items.Add(option[1]); values.Add(option[0]); }
                combo.SelectedIndex = Math.Max(0, values.IndexOf(WorkaroundsState.Text(row, "choice")));
                combo.SelectedIndexChanged += delegate { RefreshMarks(); if (Changed != null) Changed(); };
                combo.Location = wide ? new Point(x + Px(660), y) : new Point(cx + Px(20), label.Bottom + Px(2));
                host.Controls.Add(label); host.Controls.Add(combo);
                combos[name] = combo; choiceValues[name] = values; savedChoice[name] = values[combo.SelectedIndex];
                // No hover ToolTip on fix rows (the full details already show below); keep the explanation for inventory only.
                HoverHelp.SetInlineExplanation(combo, InlineExplanation(row));
                label.MouseEnter += delegate { preview(); }; combo.MouseEnter += delegate { preview(); };
                label.MouseLeave += delegate { leave(); }; combo.MouseLeave += delegate { leave(); };
                combo.GotFocus += delegate { pin(); }; label.Click += delegate { pin(); }; combo.Click += delegate { pin(); };
                cellOf[name] = combo;
                return (wide ? Math.Max(label.Height + Px(2), combo.Height) : label.Bottom - y + Px(2) + combo.Height) + Px(6);
            }
            int textHeight = MeasureHeight(title, bodyFont, cw - Px(26));
            CheckBox box = new CheckBox { Name = "fix_" + name, Text = title, Font = bodyFont, AutoSize = false, Checked = WorkaroundsState.Flag(row, "on"),
                                          Location = new Point(cx, y), Size = new Size(cw, Math.Max(Px(22), textHeight + Px(4))) };
            box.CheckedChanged += delegate { RefreshMarks(); if (Changed != null) Changed(); };
            box.MouseEnter += delegate { preview(); }; box.MouseLeave += delegate { leave(); };
            box.GotFocus += delegate { pin(); }; box.Click += delegate { pin(); };
            host.Controls.Add(box);
            boxes[name] = box; saved[name] = box.Checked; cellOf[name] = box;
            HoverHelp.SetInlineExplanation(box, InlineExplanation(row));
            return box.Height + Px(2);
        }

        /// <summary>True when the row shows something else than the recommendation (what the window shows, saved or not).</summary>
        private bool LiveDiffers(string name)
        {
            Dictionary<string, object> row = fixes[name];
            if (combos.ContainsKey(name)) return choiceValues[name][Math.Max(0, combos[name].SelectedIndex)] != WorkaroundsState.Text(row, "default_choice");
            return boxes[name].Checked != WorkaroundsState.Flag(row, "default");
        }

        private void RefreshMarks()
        {
            foreach (KeyValuePair<string, Label> item in marks)
            {
                if (!fixes.ContainsKey(item.Key)) continue;
                bool differs = LiveDiffers(item.Key);
                bool missing = !differs && NotSetUp(item.Key);
                item.Value.Text = differs || missing ? "\u25CF" : "";
                Control cell;
                if (cellOf.TryGetValue(item.Key, out cell)) cell.AccessibleDescription = differs ? "Not as recommended" : missing ? "Not set up in Windows yet" : "";
            }
            UpdateCounts();
        }

        /// <summary>What the details show for a fix: its title, then the lines of Lines(row). Returns the height they take; with a panel, shows them.</summary>
        private int DetailsContent(Dictionary<string, object> row, Panel panel)
        {
            int width = Px(ContentWidth) - Px(8);
            int y = Px(2);
            string title = WorkaroundsState.Text(row, "title");
            int titleHeight = Compact ? MeasureHeight(title, boldFont, width) + Px(3) : Px(18);
            if (panel != null) panel.Controls.Add(new Label { Name = "fixDetailsTitle", Text = title, Font = boldFont, ForeColor = Theme.Ink, AutoSize = false, AutoEllipsis = true, UseMnemonic = false, Location = new Point(Px(4), y), Size = new Size(width, titleHeight) });
            y += titleHeight + Px(1);
            Panel scratch = panel ?? new Panel();
            y = Stack(scratch, "fixDetailsLine", Lines(row), Px(4), y, width, Theme.Ink, detailFont);
            if (panel == null) scratch.Dispose();
            return y;
        }

        private void ShowDetails(int pageIndex, Dictionary<string, object> row)
        {
            if (pageIndex < 0 || pageIndex >= detailPanels.Count) return;
            Panel panel = detailPanels[pageIndex];
            if (panel.Tag == row) return;
            panel.SuspendLayout();
            foreach (Control old in Copy(panel.Controls)) { panel.Controls.Remove(old); old.Dispose(); }
            panel.Tag = row;
            DetailsContent(row, panel);
            panel.ResumeLayout();
        }

        private void AddAlwaysOnPage(string testedOn)
        {
            int index = pages.Count;
            Panel page = new Panel { Name = "fixPage_" + index, Dock = DockStyle.Fill, Visible = false };
            pages.Add(page); tabNames.Add(AlwaysOnTab); tabNumbers.Add(99);
            counts.Add(null); detailPanels.Add(null); detailsNeeded.Add(0);
            int x0 = Px(PagePadding), x1 = x0 + Px(ColumnWidth + ColumnGap), width = Px(Compact ? ContentWidth : ColumnWidth), y = Px(4);
            object value;
            IEnumerable items = AlwaysOn != null && AlwaysOn.TryGetValue("items", out value) ? value as IEnumerable : null;
            int bottom = y;
            if (items != null)
            {
                page.Controls.Add(Words("fixAlwaysOnHeading", WorkaroundsState.Text(AlwaysOn, "heading"), boldFont, Theme.Ink, x0, y, Px(ContentWidth)));
                y += Px(22);
                string about = WorkaroundsState.Text(AlwaysOn, "about");
                if (about.Length > 0) { Label label = Words("fixAlwaysOnAbout", about, bodyFont, Theme.Muted, x0, y, Px(ContentWidth)); page.Controls.Add(label); y += label.Height + Px(6); }
                int number = 0, left = y, right = y;
                foreach (object item in items)
                {
                    Dictionary<string, object> row = item as Dictionary<string, object>;
                    if (row == null) continue;
                    bool inLeft = Compact || number < 2;
                    number++;
                    int x = inLeft ? x0 : x1, at = inLeft ? left : right;
                    Label title = Words("fixAlwaysOnTitle_" + number, WorkaroundsState.Text(row, "title"), boldFont, Theme.Ink, x, at, width);
                    page.Controls.Add(title);
                    at = Stack(page, "fixAlwaysOn_" + number, new List<string[]> {
                        new string[] { AlwaysOnDoes, WorkaroundsState.Text(row, "does") },
                        new string[] { AlwaysOnWhy, WorkaroundsState.Text(row, "why") } }, x, at + title.Height + Px(2), width, Theme.Ink, bodyFont) + Px(8);
                    if (inLeft) left = at; else right = at;
                }
                y = Math.Max(left, right);
            }
            page.Controls.Add(Words("fixesAboutHeading", AboutHeading, boldFont, Theme.Ink, x0, y, Px(ContentWidth)));
            y += Px(22);
            Label intro = Words("fixesIntro", Intro, bodyFont, Theme.Muted, x0, y, Px(ContentWidth));
            page.Controls.Add(intro);
            y += Compact ? intro.Height + Px(4) : Px(22);
            y = Stack(page, "fixesAboutLines", new List<string[]> {
                new string[] { "Recommended:", AboutRecommended + (testedOn.Length > 0 ? testedOn : "the versions shown under each fix") + "." },
                new string[] { "Turn all fixes off:", AboutAllOff },
                new string[] { "Back to my choices:", AboutMine },
                new string[] { "Back to recommended:", AboutRecommendedButton } }, x0, y, Px(ContentWidth), Theme.Ink, bodyFont);
            needed.Add(y + Px(6));
        }

        private void UpdateCounts()
        {
            for (int i = 0; i < pages.Count; i++)
            {
                if (counts[i] == null) continue;
                int differing = 0, total = 0;
                foreach (KeyValuePair<string, Dictionary<string, object>> item in fixes)
                    if (pageOf[item.Key] == i && !Permanent(item.Key)) { total++; if (LiveDiffers(item.Key)) differing++; }
                int staying = StayingDifferences(i);
                int missing = fixes.Keys.Count(name => pageOf[name] == i && !LiveDiffers(name) && NotSetUp(name));
                counts[i].Text = (staying == 0 ? TabSummary(differing, total) : SplitSummary(differing, staying)) + NotSetUpSummary(missing);
                differing += staying;
                // The tab says it without changing its name: a colour, and the same words for a screen reader (the page says it in full).
                tabButtons[i].AccessibleName = tabNames[i] + (differing > 0 ? ", " + differing + (differing == 1 ? " fix is" : " fixes are") + " not as recommended" : "");
                if (missing > 0) tabButtons[i].AccessibleName += "," + NotSetUpSummary(missing).TrimEnd('.').Replace(" (marked \u25CF)", "");
                tabButtons[i].Tag = differing + missing;
            }
            if (pages.Count > 0) SelectTab(Math.Min(selectedTab, pages.Count - 1));      // shows the page and colours the tabs
        }

        internal static string TabSummary(int differing, int total)
        {
            if (total == 0) return "";
            if (differing == 0) return total == 1 ? "This fix is as recommended." : "All " + total + " fixes here are as recommended.";
            if (total == 1) return "This fix is not as recommended (marked \u25CF).";
            return differing == 1 ? "1 of " + total + " fixes here is not as recommended (marked \u25CF)." : differing + " of " + total + " fixes here are not as recommended (marked \u25CF).";
        }

        /// <summary>What a fix says about itself, line by line: the problem, the solution, where it was seen, what is
        /// recommended and when a change counts. A line starting differently from the person's own setting is marked.</summary>
        internal static List<string[]> Lines(Dictionary<string, object> row)
        {
            List<string[]> lines = new List<string[]>();
            lines.Add(new string[] { WhatHappens, WorkaroundsState.Text(row, "fixes") });
            lines.Add(new string[] { WhatItDoes, WorkaroundsState.Text(row, "solution") });
            lines.Add(new string[] { SeenOn, WorkaroundsState.Text(row, "seen") });
            // The Wi-Fi and firewall lines also say the real current state (workarounds.wifi_now / udp_rule); strip a leading
            // "Now: " prefix because NowCaption already renders "Now:" beside it.
            string now = WorkaroundsState.Text(row, "now");
            if (now.Length > 0)
            {
                if (now.StartsWith("Now: ", StringComparison.Ordinal))
                {
                    now = now.Substring(5);
                    if (now.Length > 0 && char.IsLower(now[0])) now = char.ToUpperInvariant(now[0]) + now.Substring(1);
                }
                lines.Add(new string[] { NowCaption, now });
            }
            string effect = WorkaroundsState.Text(row, "effect");
            string when = effect == "next session" ? " A change counts from the next session." : effect == "next connection" ? " A change counts from the next connection." : "";
            List<string[]> options = Options(row);
            string recommended, yours;
            bool differs;
            if (options.Count > 0)
            {
                recommended = OptionLabel(options, WorkaroundsState.Text(row, "default_choice")) + ". " + RecommendedOn; yours = OptionLabel(options, WorkaroundsState.Text(row, "choice"));
                differs = WorkaroundsState.Text(row, "choice") != WorkaroundsState.Text(row, "default_choice");
            }
            else
            {
                recommended = WorkaroundsState.Flag(row, "default") ? "on. " + RecommendedOn : "off. " + RecommendedOff; yours = WorkaroundsState.Flag(row, "on") ? "on" : "off";
                differs = WorkaroundsState.Flag(row, "on") != WorkaroundsState.Flag(row, "default");
            }
            string leftAlone = WorkaroundsState.Flag(row, "permanent") ? " " + NotByButtons : "";
            lines.Add(differs
                ? new string[] { RecommendedCaption, recommended + " Yours is " + yours + "." + when + leftAlone, "warn" }
                : new string[] { RecommendedCaption, recommended + when + leftAlone });
            return lines;
        }

        /// <summary>The same three texts as one block, for the interface inventory (never shown as a hover ToolTip).</summary>
        internal static string InlineExplanation(Dictionary<string, object> row)
        {
            return WhatHappens + " " + WorkaroundsState.Text(row, "fixes") + "\n" + WhatItDoes + " " + WorkaroundsState.Text(row, "solution")
                + "\n" + SeenOn + " " + WorkaroundsState.Text(row, "seen");
        }

        /// <summary>Shows values in the window without saving them (nothing is saved before Save):
        /// a fix name with true/false ticks or unticks its box, a fix name with a choice's value picks that choice.</summary>
        internal void ShowValues(Dictionary<string, object> values)
        {
            if (values == null) return;
            foreach (KeyValuePair<string, object> item in values)
            {
                CheckBox box; ComboBox combo;
                if (boxes.TryGetValue(item.Key, out box) && item.Value is bool) box.Checked = (bool)item.Value;
                else if (combos.TryGetValue(item.Key, out combo) && item.Value is string)
                {
                    int index = choiceValues[item.Key].IndexOf((string)item.Value);
                    if (index >= 0) combo.SelectedIndex = index;
                }
            }
            RefreshMarks();
        }

        /// <summary>Every box and choice as the window shows it now, saved or not.</summary>
        internal Dictionary<string, object> ShownValues()
        {
            Dictionary<string, object> values = new Dictionary<string, object>();
            foreach (KeyValuePair<string, CheckBox> item in boxes) values[item.Key] = item.Value.Checked;
            foreach (KeyValuePair<string, ComboBox> item in combos) values[item.Key] = choiceValues[item.Key][Math.Max(0, item.Value.SelectedIndex)];
            return values;
        }

        /// <summary>The fixes ticked or unticked since the list was read, with the new choice.</summary>
        internal Dictionary<string, bool> Changes()
        {
            Dictionary<string, bool> changes = new Dictionary<string, bool>();
            foreach (KeyValuePair<string, CheckBox> item in boxes)
                if (item.Value.Checked != saved[item.Key]) changes[item.Key] = item.Value.Checked;
            return changes;
        }

        /// <summary>The choices picked since the list was read (fix name, option value).</summary>
        internal Dictionary<string, string> ChoiceChanges()
        {
            Dictionary<string, string> changes = new Dictionary<string, string>();
            foreach (KeyValuePair<string, ComboBox> item in combos)
            {
                string value = choiceValues[item.Key][Math.Max(0, item.Value.SelectedIndex)];
                if (value != savedChoice[item.Key]) changes[item.Key] = value;
            }
            return changes;
        }

        internal void Saved(string name, bool on) { if (saved.ContainsKey(name)) saved[name] = on; UpdateCounts(); }

        internal void SavedChoice(string name, string value) { if (savedChoice.ContainsKey(name)) savedChoice[name] = value; UpdateCounts(); }

        internal bool Permanent(string name) { Dictionary<string, object> row; return fixes.TryGetValue(name, out row) && WorkaroundsState.Flag(row, "permanent"); }

        internal string Title(string name) { Dictionary<string, object> row; return fixes.TryGetValue(name, out row) ? WorkaroundsState.Text(row, "title") : name; }

        // A preview or a manual edit changes the controls before Save changes the stored choices.
        internal int NotRecommended() { return NotRecommended(-1); }

        internal int NotRecommended(int tab)
        {
            int count = 0;
            foreach (KeyValuePair<string, Dictionary<string, object>> item in fixes)
            {
                if (tab >= 0 && TabNumber(item.Value) != tab) continue;
                if (!Permanent(item.Key) && LiveDiffers(item.Key)) count++;
            }
            return count;
        }

        internal int OnCount()
        {
            int count = 0;
            foreach (KeyValuePair<string, object> item in ShownValues())
            {
                if (Permanent(item.Key)) continue;
                if (item.Value is bool ? (bool)item.Value : (string)item.Value != "nothing") count++;
            }
            return count;
        }

        /// <summary>An older backup can omit fixes added since it was saved. Count only the rows it would set.</summary>
        internal int PreviewChanges(Dictionary<string, object> preview)
        {
            if (preview == null) return -1;
            int count = 0;
            foreach (KeyValuePair<string, object> item in ShownValues())
            {
                object target;
                if (!Permanent(item.Key) && preview.TryGetValue(item.Key, out target) && !object.Equals(item.Value, target)) count++;
            }
            return count;
        }

        internal static string Summary(int notRecommended, int count)
        {
            if (count == 0) return "";
            if (notRecommended == 0) return "Every fix is as recommended.";
            return notRecommended == 1 ? "1 fix is not as recommended." : notRecommended + " fixes are not as recommended.";
        }

        internal static string SummaryWithTabs(int notRecommended, int count, IList<string> differingTabs)
        {
            if (count == 0) return "";
            if (notRecommended == 0) return "Every fix is as recommended.";
            string head = notRecommended == 1 ? "1 fix not as recommended" : notRecommended + " fixes not as recommended";
            if (differingTabs != null && differingTabs.Count == 1) return head + " (" + differingTabs[0] + ").";
            if (differingTabs != null && differingTabs.Count > 1) return head + " (" + differingTabs.Count + " tabs).";
            return Summary(notRecommended, count);
        }

        // The global buttons exclude these rows. The summaries must still
        // account for every visible mark, including an unsaved headset change.
        private int StayingDifferences(int page)
        {
            int count = 0;
            foreach (string key in fixes.Keys)
                if ((page < 0 || pageOf[key] == page) && Permanent(key) && LiveDiffers(key)) count++;
            return count;
        }

        private static string SplitSummary(int regular, int staying)
        {
            string headset = staying == 1 ? "1 headset setting" : staying + " headset settings";
            return regular == 0 ? headset + " not as recommended."
                : "Not as recommended: " + regular + (regular == 1 ? " fix, " : " fixes, ") + headset + ".";
        }

        internal string GlobalSummary()
        {
            int total = Count;
            int differing = NotRecommended();
            int staying = StayingDifferences(-1);
            if (staying > 0) return SplitSummary(differing, staying);
            if (total == 0) return "";
            if (differing == 0) return "Every fix is as recommended.";
            List<string> tabs = new List<string>();
            for (int i = 0; i < tabNames.Count; i++)
            {
                if (counts[i] == null) continue;
                if (NotRecommended(tabNumbers[i]) > 0) tabs.Add(tabNames[i]);
            }
            return SummaryWithTabs(differing, total, tabs);
        }

        /// <summary>The fixes the buttons count: every fix shown except the ones that stay on the headset.</summary>
        internal int Count
        {
            get
            {
                int count = 0;
                foreach (KeyValuePair<string, Dictionary<string, object>> item in fixes) if (!WorkaroundsState.Flag(item.Value, "permanent")) count++;
                return count;
            }
        }

        internal void SetBusy(bool busy)
        {
            foreach (CheckBox box in boxes.Values) box.Enabled = !busy;
            foreach (ComboBox combo in combos.Values) combo.Enabled = !busy;
        }
    }
}
