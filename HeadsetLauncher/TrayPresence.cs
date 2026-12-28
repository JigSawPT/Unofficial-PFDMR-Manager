// The Manager stays in the notification area: one icon there and one taskbar button for all of its windows.
// The close box sends the windows to that icon; "Exit" in its menu ends the program through the normal closing path.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class TaskbarIdentity
    {
        // Every window of the Manager, in this process or in its helpers, carries this identity so Windows keeps them in one taskbar button.
        internal const string AppId = "UnofficialPFDMRManager.Manager";
        internal const string ControlTitle = "Unofficial PFDMR Manager · Control";
        internal const string MirrorTitle = "Unofficial PFDMR Manager · Mirror";
        internal const int SysCommand = 0x0112, CloseCommand = 0xF060;

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SetCurrentProcessExplicitAppUserModelID(string appId);
        [DllImport("user32.dll")] internal static extern bool ShowWindow(IntPtr window, int command);
        [DllImport("user32.dll")] internal static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr window);
        [DllImport("user32.dll")] private static extern bool DestroyIcon(IntPtr icon);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetWindowText(IntPtr window, StringBuilder text, int count);
        private delegate bool WindowVisitor(IntPtr window, IntPtr value);
        [DllImport("user32.dll")] private static extern bool EnumWindows(WindowVisitor visitor, IntPtr value);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int RegisterWindowMessage(string name);
        [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] internal static extern bool ClipCursor(IntPtr rect);
        // A second start of the program asks the running one to show its windows.
        internal static readonly int ShowMessage = RegisterWindowMessage("UnofficialPFDMRManager.Show");
        internal static void AskRunningManagerToShow() { AskRunningManagerToShow(null); }
        internal static void AskRunningManagerToShow(string stateFolder)
        {
            PostMessage(new IntPtr(0xFFFF), ShowMessage, IntPtr.Zero, IntPtr.Zero);
            if (!String.IsNullOrEmpty(stateFolder))
            {
                try { CliCommandIpc.WriteRequest(stateFolder, "show"); }
                catch (Exception) { }
            }
        }

        [ComImport, Guid("56FDF342-FD6D-11d0-958A-006097C9A090"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface ITaskbarList { void HrInit(); void AddTab(IntPtr window); void DeleteTab(IntPtr window); void ActivateTab(IntPtr window); void SetActiveAlt(IntPtr window); }
        [ComImport, Guid("56FDF344-FD6D-11d0-958A-006097C9A090")] private class TaskbarList { }
        // A window that must stay open and unseen (a modal window ends when it is hidden) loses or regains its taskbar button here.
        internal static void TaskbarButton(IntPtr window, bool present)
        {
            try { ITaskbarList list = (ITaskbarList)new TaskbarList(); list.HrInit(); if (present) list.AddTab(window); else list.DeleteTab(window); Marshal.ReleaseComObject(list); }
            catch (COMException) { } catch (InvalidCastException) { }
        }

        internal static void Apply()
        {
            try { SetCurrentProcessExplicitAppUserModelID(AppId); }
            catch (EntryPointNotFoundException) { }
        }

        internal static bool IsCloseBox(ref Message m) { return m.Msg == SysCommand && (m.WParam.ToInt64() & 0xFFF0) == CloseCommand; }

        internal static IntPtr ControlWindow()
        {
            IntPtr found = IntPtr.Zero;
            StringBuilder text = new StringBuilder(128);
            EnumWindows(delegate(IntPtr window, IntPtr value) {
                if (!IsWindowVisible(window)) return true;
                text.Length = 0;
                GetWindowText(window, text, text.Capacity);
                string title = text.ToString();
                if (!title.StartsWith(ControlTitle, StringComparison.Ordinal) && !title.StartsWith(MirrorTitle, StringComparison.Ordinal)) return true;
                found = window;
                return false;
            }, IntPtr.Zero);
            return found;
        }

        internal static void BringForward(IntPtr window)
        {
            if (window == IntPtr.Zero) return;
            ShowWindow(window, IsIconic(window) ? 9 : 5);
            SetForegroundWindow(window);
        }

        // The application icon with a small count in the corner, drawn once per count.
        internal static Icon Badged(Icon source, int count)
        {
            const int size = 32;
            using (Icon sized = new Icon(source, size, size))
            using (Bitmap picture = new Bitmap(size, size, System.Drawing.Imaging.PixelFormat.Format32bppArgb))
            using (Graphics g = Graphics.FromImage(picture))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                g.DrawIcon(sized, new Rectangle(0, 0, size, size));
                RectangleF dot = new RectangleF(14, 14, 18, 18);
                using (Brush edge = new SolidBrush(Theme.Page)) g.FillEllipse(edge, RectangleF.Inflate(dot, 1.5f, 1.5f));
                using (LinearGradientBrush fill = new LinearGradientBrush(dot, Theme.AccentStart, Theme.AccentEnd, LinearGradientMode.Horizontal)) g.FillEllipse(fill, dot);
                using (Font font = new Font("Segoe UI", 11f, FontStyle.Bold, GraphicsUnit.Pixel))
                using (StringFormat center = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                using (Brush ink = new SolidBrush(Color.FromArgb(30, 24, 20)))
                    g.DrawString(count.ToString(), font, ink, new RectangleF(dot.X, dot.Y + 0.5f, dot.Width, dot.Height), center);
                IntPtr handle = picture.GetHicon();
                try { using (Icon temporary = Icon.FromHandle(handle)) return (Icon)temporary.Clone(); }
                finally { DestroyIcon(handle); }
            }
        }
    }

    // The headset's battery and how long ago it was read, for the icon next to the clock and its menu. Pure text logic.
    internal static class TrayBattery
    {
        internal static string Age(TimeSpan age)
        {
            double minutes = age.TotalMinutes;
            if (minutes < 1) return "just now";
            if (minutes < 60) return (int)minutes + " min ago";
            return (int)(minutes / 60) + " h ago";
        }

        // "Headset 67% · 1 min ago"; with the controllers (the menu): "Headset 67% · L 80% R 75% · 1 min ago". Null when the reading
        // has no battery in it (a reading that failed, or one that was refused as busy without a battery).
        internal static string Line(Dictionary<string, object> reading, TimeSpan age, bool withControllers)
        {
            if (reading == null || !reading.ContainsKey("headset")) return null;
            Dictionary<string, object> headset = reading["headset"] as Dictionary<string, object>;
            object percent;
            if (headset == null || !headset.TryGetValue("percent", out percent) || percent == null) return null;
            int level;
            try { level = Convert.ToInt32(percent, CultureInfo.InvariantCulture); }
            catch (FormatException) { return null; }
            catch (InvalidCastException) { return null; }
            catch (OverflowException) { return null; }
            string text = "Headset " + level + "%";
            Dictionary<string, object> controllers = reading.ContainsKey("controllers") ? reading["controllers"] as Dictionary<string, object> : null;
            if (withControllers && controllers != null)
            {
                List<string> sides = new List<string>();
                foreach (string side in new string[] { "left", "right" })
                {
                    Dictionary<string, object> one = controllers.ContainsKey(side) ? controllers[side] as Dictionary<string, object> : null;
                    object value;
                    int controllerLevel;
                    if (one != null && one.TryGetValue("percent", out value) && value != null && Int32.TryParse(Convert.ToString(value, CultureInfo.InvariantCulture), NumberStyles.Integer, CultureInfo.InvariantCulture, out controllerLevel))
                        sides.Add((side == "left" ? "L " : "R ") + controllerLevel + "%");
                }
                if (sides.Count > 0) text += " · " + String.Join(" ", sides.ToArray());
            }
            return text + " · " + Age(age);
        }

        // What the icon and the menu say. The PC VR phase (or its error) and a session's status come first; the battery only when
        // nothing runs, and nothing is inferred from it (a running Steam Link process is not "protected").
        internal static void Lines(bool pcVr, string pcVrLine, bool session, string sessionLine, Dictionary<string, object> reading, TimeSpan age, out string tip, out string menu)
        {
            if (pcVr) { tip = menu = pcVrLine; return; }
            if (session) { tip = menu = sessionLine; return; }
            tip = Line(reading, age, false) ?? "No session";
            menu = Line(reading, age, true) ?? "No session";
        }
    }

    // What a PC VR connection put back when it ended, read from its own receipt (steamlink.json or virtualdesktop.json in its
    // run folder). Only what the receipt says is listed; nothing missing from it is shown as done.
    internal static class DisconnectSummary
    {
        internal static string FromRun(string name, string runFolder, string file)
        {
            Dictionary<string, object> report = null;
            try
            {
                string path = Path.Combine(runFolder, file);
                if (File.Exists(path))
                    report = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 }.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
            }
            catch (IOException) { report = null; }
            catch (UnauthorizedAccessException) { report = null; }
            catch (ArgumentException) { report = null; }
            catch (InvalidOperationException) { report = null; }
            return Build(name, report, DateTime.Now);
        }

        private static string Text(Dictionary<string, object> map, string key)
        {
            object value;
            return map != null && map.TryGetValue(key, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : "";
        }

        private static bool? Flag(Dictionary<string, object> map, string key)
        {
            object value;
            return map != null && map.TryGetValue(key, out value) && value is bool ? (bool?)(bool)value : null;
        }

        private static int? Count(Dictionary<string, object> map, string key)
        {
            object value;
            System.Collections.ICollection list = map != null && map.TryGetValue(key, out value) ? value as System.Collections.ICollection : null;
            return list == null ? (int?)null : list.Count;
        }

        internal static List<string> Pieces(Dictionary<string, object> report)
        {
            List<string> pieces = new List<string>();
            List<string> errors = new List<string>();
            object raw;
            System.Collections.IEnumerable listed = report.TryGetValue("cleanup_errors", out raw) ? raw as System.Collections.IEnumerable : null;
            if (listed != null && !(raw is string)) foreach (object item in listed) errors.Add(Convert.ToString(item, CultureInfo.InvariantCulture));
            bool ownerProblem = false, controllerProblem = false, pictureProblem = false, steamVrProblem = false;
            int others = 0;
            foreach (string error in errors)
            {
                if (error.StartsWith("owner", StringComparison.OrdinalIgnoreCase)) ownerProblem = true;
                else if (error.StartsWith("Controllers", StringComparison.OrdinalIgnoreCase) || error.IndexOf("controller add-on", StringComparison.OrdinalIgnoreCase) >= 0) controllerProblem = true;
                else if (error.StartsWith("Sharper picture", StringComparison.OrdinalIgnoreCase)) pictureProblem = true;
                else if (error.StartsWith("SteamVR", StringComparison.OrdinalIgnoreCase)) steamVrProblem = true;
                else others++;
            }
            Dictionary<string, object> owner = report.TryGetValue("owner_result", out raw) ? raw as Dictionary<string, object> : null;
            if (owner != null || ownerProblem)
            {
                bool? tracking = Flag(owner, "tracking_restored"), sensor = Flag(owner, "sensor_restored");
                if (tracking == false || sensor == false) pieces.Add("Tracking was not put back");
                else if (tracking == true && sensor == true && !ownerProblem) pieces.Add("Tracking restored");
                else pieces.Add("Tracking not confirmed");
            }
            int? left = Count(report, "pc_vr_left");
            if (left.HasValue && left.Value > 0) pieces.Add("SteamVR is still running");
            else if (left.HasValue && !steamVrProblem) pieces.Add("SteamVR closed");
            else if (steamVrProblem) pieces.Add("SteamVR needs checking");
            if (Text(report, "streamer_left_open").Length > 0) pieces.Add("Streamer left open by choice");
            else if (Text(report, "streamer_started_here").Length > 0)
            {
                int? streamerLeft = Count(report, "streamer_left");
                pieces.Add(!streamerLeft.HasValue ? "Streamer not confirmed closed" : streamerLeft.Value > 0 ? "Streamer is still open" : "Streamer closed");
            }
            Dictionary<string, object> controllers = report.TryGetValue("controllers", out raw) ? raw as Dictionary<string, object> : null;
            bool? registry = Flag(controllers, "registry_restored");
            if (controllerProblem || registry == false) pieces.Add(registry == false ? "Controller add-on was not removed" : "Controller add-on needs checking");
            else if (registry == true) pieces.Add("Controller add-on removed");
            if (pictureProblem) pieces.Add("Picture settings need checking");
            if (others > 0) pieces.Add(others == 1 ? "Another clean-up step needs checking" : others + " other clean-up steps need checking");
            return pieces;
        }

        internal static string Build(string name, Dictionary<string, object> report, DateTime now)
        {
            DateTime ended = now, parsed;
            string stamp = Text(report, "ended");
            if (stamp.Length > 0 && DateTime.TryParse(stamp, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out parsed)) ended = parsed.ToLocalTime();
            string head = name + " ended at " + ended.ToString("HH:mm", CultureInfo.InvariantCulture) + ".";
            if (report == null || stamp.Length == 0)
                return head + Environment.NewLine + "No record of what Disconnect put back was found, so nothing is confirmed. Check the headset.";
            List<string> pieces = Pieces(report);
            return head + Environment.NewLine + (pieces.Count == 0 ? "Nothing was changed." : String.Join(Environment.NewLine, pieces.ToArray()));
        }
    }

    internal sealed class TrayMenuColors : ProfessionalColorTable
    {
        public override Color ToolStripDropDownBackground { get { return Theme.Surface; } }
        public override Color MenuBorder { get { return Theme.Edge; } }
        public override Color MenuItemBorder { get { return Theme.Hover; } }
        public override Color MenuItemSelected { get { return Theme.Hover; } }
        public override Color MenuItemSelectedGradientBegin { get { return Theme.Hover; } }
        public override Color MenuItemSelectedGradientEnd { get { return Theme.Hover; } }
        public override Color MenuItemPressedGradientBegin { get { return Theme.Pressed; } }
        public override Color MenuItemPressedGradientEnd { get { return Theme.Pressed; } }
        public override Color ImageMarginGradientBegin { get { return Theme.Surface; } }
        public override Color ImageMarginGradientMiddle { get { return Theme.Surface; } }
        public override Color ImageMarginGradientEnd { get { return Theme.Surface; } }
        public override Color SeparatorDark { get { return Theme.Edge; } }
        public override Color SeparatorLight { get { return Theme.Edge; } }
    }

    internal sealed class TrayMenuRenderer : ToolStripProfessionalRenderer
    {
        internal TrayMenuRenderer() : base(new TrayMenuColors()) { RoundedEdges = false; }
        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            if (e.Item is ToolStripLabel) e.TextColor = e.Item.Font.Bold ? Theme.Accent : Theme.Muted;
            else e.TextColor = e.Item.Enabled ? Theme.Ink : Theme.DisabledText;
            base.OnRenderItemText(e);
        }
    }

    internal sealed partial class LauncherForm
    {
        private NotifyIcon tray;
        private ContextMenuStrip trayMenu;
        private ToolStripLabel trayState;
        private ToolStripMenuItem trayOpen, trayControl, trayPcvr, trayRestore;
        // The last battery reading that had a battery in it, and when it was read; what the last PC VR connection put back.
        private Dictionary<string, object> trayReading;
        private DateTime trayReadingAt = DateTime.MinValue;
        private string lastDisconnect;
        private System.Windows.Forms.Timer trayTimer;
        private Icon trayTwo, trayThree;
        private int trayCount = -1;
        private string trayLine;
        private bool pcAside;
        private Rectangle pcBounds;
        private FormWindowState pcState;
        private bool pcWasConnected;

        private Form trayNotice;
        // When a Manager window last lost the front. Clicking the tray icon takes the front away first, so a window that
        // lost it a moment ago was in front when the person clicked.
        private DateTime trayLeftFront = DateTime.MinValue;
        // A double-click on the icon showed the window with its first click and hid it again
        // with the second, so it seemed to do nothing. A click that comes within the double-click time of a show keeps it.
        private DateTime trayShownAt = DateTime.MinValue;

        private bool WasInFront()
        {
            if (Form.ActiveForm == this || (PcWindowAlive && Form.ActiveForm == pcDialog)) return true;
            return (DateTime.UtcNow - trayLeftFront).TotalMilliseconds < 700;
        }

        private sealed class TrayNotice : PFDMHeadset.Shown.Form
        {
            protected override bool ShowWithoutActivation { get { return true; } }
        }

        private void CloseWindowToTray()
        {
            Rectangle area = Screen.FromControl(this).WorkingArea;
            HideToTray();
            if (trayNotice != null) trayNotice.Close();
            // The note says where the Manager went only the first time it goes to the tray.
            string seenMark = Path.Combine(appFolder, "state", "tray-notice-seen");
            if (File.Exists(seenMark)) return;
            try { File.WriteAllText(seenMark, DateTime.UtcNow.ToString("o")); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            Form notice = CreateTrayNotice();
            notice.Location = new Point(area.Right - notice.Width - Ui(8), area.Bottom - notice.Height - Ui(8));
            System.Windows.Forms.Timer timeout = new System.Windows.Forms.Timer { Interval = 7000 };
            timeout.Tick += delegate { notice.Close(); };
            notice.FormClosed += delegate { timeout.Dispose(); trayNotice = null; };
            trayNotice = notice;
            notice.Show();
            timeout.Start();
        }

        private Form CreateTrayNotice()
        {
            Form notice = new TrayNotice {
                Text = "Manager is still running", FormBorderStyle = FormBorderStyle.FixedSingle,
                Icon = Icon, MinimizeBox = false, MaximizeBox = false,
                StartPosition = FormStartPosition.Manual, TopMost = true,
                BackColor = Theme.Surface, ForeColor = Theme.Ink, ClientSize = new Size(340, 64)
            };
            Theme.PrepareWindow(notice);
            notice.Controls.Add(new Label {
                Dock = DockStyle.Fill, Padding = new Padding(12), TextAlign = ContentAlignment.MiddleLeft,
                Text = "Open the Manager again from its icon next to the clock."
            });
            return notice;
        }

        private void BuildTrayMenu()
        {
            Font plain = new Font("Segoe UI", 9f), bold = new Font("Segoe UI", 9f, FontStyle.Bold);
            trayMenu = new ContextMenuStrip { Renderer = new TrayMenuRenderer(), ShowImageMargin = false, Font = plain, BackColor = Theme.Surface, ForeColor = Theme.Ink, Padding = new Padding(2, 6, 2, 6) };
            trayState = new ToolStripLabel(Language.Show("No session")) { Font = plain, Padding = new Padding(8, 0, 8, 4) };
            trayOpen = new ToolStripMenuItem("Show Manager") { Font = bold, Padding = new Padding(8, 3, 8, 3) };
            trayControl = new ToolStripMenuItem("Control window") { Padding = new Padding(8, 3, 8, 3) };
            trayPcvr = new ToolStripMenuItem("PC VR Direct") { Padding = new Padding(8, 3, 8, 3) };
            trayRestore = new ToolStripMenuItem("What did Disconnect restore?") { Padding = new Padding(8, 3, 8, 3), Visible = false,
                ToolTipText = "Shows what the last PC VR connection put back when it ended: tracking, the Streamer, the controller add-on and the picture settings." };
            HoverHelp.MenuTips(trayMenu);
            ToolStripMenuItem exit = new ToolStripMenuItem("Exit") { Padding = new Padding(8, 3, 8, 3) };
            trayOpen.Click += delegate { ShowFromTray(); };
            trayControl.Click += delegate { TaskbarIdentity.BringForward(TaskbarIdentity.ControlWindow()); };
            trayPcvr.Click += delegate { ShowFromTray(); };
            trayRestore.Click += delegate { ShowFromTray(); if (lastDisconnect != null) MessageBox.Show(this, lastDisconnect, "Last PC VR connection", MessageBoxButtons.OK, MessageBoxIcon.Information); };
            exit.Click += delegate { ShowFromTray(); Close(); };
            trayMenu.Items.AddRange(new ToolStripItem[] {
                new ToolStripLabel("Unofficial PFDMR Manager") { Font = bold, Padding = new Padding(8, 2, 8, 0) },
                trayState, new ToolStripSeparator(), trayOpen, trayControl, trayPcvr, trayRestore, new ToolStripSeparator(), exit });
        }

        // Pictures of the menu and of the three icons, for the interface preview. Nothing is shown.
        internal void TrayPreview(string folder)
        {
            BuildTrayMenu();
            trayState.Text = Language.Show("Steam Link - connected");
            trayMenu.CreateControl();
            trayMenu.PerformLayout();
            Size size = trayMenu.GetPreferredSize(Size.Empty);
            trayMenu.Size = size;
            using (Bitmap picture = new Bitmap(size.Width, size.Height)) { trayMenu.DrawToBitmap(picture, new Rectangle(Point.Empty, size)); picture.Save(Path.Combine(folder, "tray-menu.png")); }
            using (Bitmap picture = new Bitmap(3 * 40 + 8, 48))
            using (Graphics g = Graphics.FromImage(picture))
            using (Icon two = TaskbarIdentity.Badged(Icon, 2))
            using (Icon three = TaskbarIdentity.Badged(Icon, 3))
            using (Icon one = new Icon(Icon, 32, 32))
            {
                g.Clear(Color.FromArgb(32, 32, 32));
                g.DrawIcon(one, new Rectangle(8, 8, 32, 32)); g.DrawIcon(two, new Rectangle(48, 8, 32, 32)); g.DrawIcon(three, new Rectangle(88, 8, 32, 32));
                picture.Save(Path.Combine(folder, "tray-icons.png"));
            }
            trayMenu.Dispose();
        }

        private void StartTray()
        {
            if (testInput || tray != null) return;
            BuildTrayMenu();
            tray = new NotifyIcon { Icon = Icon, Text = "Unofficial PFDMR Manager", ContextMenuStrip = trayMenu, Visible = true };
            tray.MouseUp += delegate(object sender, MouseEventArgs e) {
                if (e.Button != MouseButtons.Left) return;
                // Hide only a window that was in front; a covered one comes to the front instead.
                if (Visible && WindowState != FormWindowState.Minimized && WasInFront())
                {
                    if ((DateTime.UtcNow - trayShownAt).TotalMilliseconds < SystemInformation.DoubleClickTime + 150) return;
                    HideToTray();
                }
                else { ShowFromTray(); trayShownAt = DateTime.UtcNow; }
            };
            Deactivate += delegate { trayLeftFront = DateTime.UtcNow; };
            trayTimer = new System.Windows.Forms.Timer { Interval = 1000 };
            trayTimer.Tick += delegate { UpdateTray(); };
            trayTimer.Start();
            FormClosed += delegate {
                if (trayNotice != null) trayNotice.Close();
                trayTimer.Dispose();
                tray.Visible = false; tray.Dispose(); tray = null;
                trayMenu.Dispose();
                if (trayTwo != null) trayTwo.Dispose();
                if (trayThree != null) trayThree.Dispose();
            };
            UpdateTray();
        }

        // Called once for each PC VR window: its close box and Alt+Tab reach the same two paths as the main window's.
        private void AttachPcWindowToTray()
        {
            pcAside = false;
            pcWasConnected = false;
            if (CompanionState.CloseToTray(appFolder)) pcDialog.TrayRequested += CloseWindowToTray;
            pcDialog.Activated += delegate { if (pcAside) BeginInvoke((Action)ShowFromTray); };
            pcDialog.Deactivate += delegate { trayLeftFront = DateTime.UtcNow; };
            pcDialog.DisconnectSummaryReady += delegate(string text) { lastDisconnect = text; RefreshBattery(); };
        }

        internal bool NotePcvrLinkConnected(bool connected)
        {
            if (connected == pcWasConnected) return false;
            pcWasConnected = connected;
            RefreshBattery();
            return true;
        }

        private bool PcWindowAlive { get { return pcDialog != null && !pcDialog.IsDisposed && pcDialog.IsHandleCreated; } }

        // The close box of the main window: the windows go to the notification area and everything keeps running.
        internal void HideToTray()
        {
            if (tray == null) { WindowState = FormWindowState.Minimized; return; }
            if (PcWindowAlive && !pcAside)
            {
                // Hiding a modal window would end it, and its connection with it: it moves off the screen and leaves the taskbar instead.
                pcState = pcDialog.WindowState;
                if (pcState != FormWindowState.Normal) pcDialog.WindowState = FormWindowState.Normal;
                pcBounds = pcDialog.Bounds;
                pcAside = true;
                pcDialog.Location = new Point(-32000, -32000);
                TaskbarIdentity.TaskbarButton(pcDialog.Handle, false);
            }
            Hide();
            UpdateTray();
        }

        private bool guideOnTrayOpen;
        private void ShowFromTray()
        {
            if (trayNotice != null) trayNotice.Close();
            if (!Visible) Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            if (!PcWindowAlive) pcAside = false;
            if (pcAside)
            {
                pcAside = false;
                // The monitor it was on may be gone by now.
                pcDialog.Bounds = FitBounds(pcBounds, Screen.FromRectangle(pcBounds).WorkingArea);
                if (pcState != FormWindowState.Normal) pcDialog.WindowState = pcState;
                TaskbarIdentity.TaskbarButton(pcDialog.Handle, true);
            }
            if (PcWindowAlive) TaskbarIdentity.SetForegroundWindow(pcDialog.Handle);
            else { Activate(); TaskbarIdentity.SetForegroundWindow(Handle); }
            UpdateTray();
            // Defer unfinished setup until the person opens the window. Exit also restores it briefly.
            if (guideOnTrayOpen) {
                guideOnTrayOpen = false;
                BeginInvoke((Action)delegate { if (!IsDisposed && Visible && !closing) OpenFirstUse(); });
            }
        }

        // The battery of a reading that has one: its time is the time of the last valid sample, and it grows without new readings.
        private void NoteTrayReading(Dictionary<string, object> result)
        {
            if (result == null || TrayBattery.Line(result, TimeSpan.Zero, false) == null) return;
            trayReading = result;
            trayReadingAt = DateTime.UtcNow;
            UpdateTray();
        }

        private void UpdateTray()
        {
            if (tray == null) return;
            IntPtr control = TaskbarIdentity.ControlWindow();
            bool pc = PcWindowAlive;
            NotePcvrLinkConnected(pc && pcDialog.IsLinkConnected);
            int count = 1 + (control != IntPtr.Zero ? 1 : 0) + (pc ? 1 : 0);
            // The PC VR window's own line (Steam Link or Virtual Desktop, connecting, connected, game on monitor), else the main window's,
            // else, with nothing running, the headset's battery and how long ago it was read.
            string line, menuLine;
            TrayBattery.Lines(pc, pc ? pcDialog.TrayLine : null, session != null, session != null ? status.Text : null, trayReading, DateTime.UtcNow - trayReadingAt, out line, out menuLine);
            bool sameLine = menuLine == line;
            if (line.Length > 38) line = line.Substring(0, 37) + "…";
            menuLine = sameLine ? line : menuLine.Length > 60 ? menuLine.Substring(0, 59) + "…" : menuLine;
            trayControl.Visible = control != IntPtr.Zero;
            trayPcvr.Visible = pc;
            trayRestore.Visible = lastDisconnect != null;
            if (line + "\n" + menuLine != trayLine) { trayLine = line + "\n" + menuLine; trayState.Text = Language.Show(menuLine); tray.Text = "Unofficial PFDMR Manager\n" + Language.Show(line); }
            if (count == trayCount) return;
            trayCount = count;
            if (count == 2 && trayTwo == null) trayTwo = TaskbarIdentity.Badged(Icon, 2);
            if (count >= 3 && trayThree == null) trayThree = TaskbarIdentity.Badged(Icon, 3);
            tray.Icon = count >= 3 ? trayThree : count == 2 ? trayTwo : Icon;
        }

        protected override void WndProc(ref Message m)
        {
            // Windows is ending the session (or gave the shutdown up). Say so in the log if the headset was not put back yet.
            if (m.Msg == ShutdownGuard.EndSession && !testInput)
                LogShutdown(shutdownGuard.Ended(m.WParam != IntPtr.Zero, ShutdownGuard.Needed(session != null, pcDialog != null, ExtremeSavings.Active(stateFolder), wifiHold.IsActive, steamLinkGuard.IsActive, ShutdownGuard.ExternalPcvrActive(stateFolder)), DateTime.UtcNow), m.WParam != IntPtr.Zero);
            // The X leaves the Manager next to the clock only when the user chose that (Companion functions); otherwise it closes.
            if (tray != null && TaskbarIdentity.IsCloseBox(ref m) && CompanionState.CloseToTray(appFolder)) { CloseWindowToTray(); return; }
            if (m.Msg == TaskbarIdentity.ShowMessage && !testInput) { ShowFromTray(); return; }
            base.WndProc(ref m);
        }
    }

    internal static class CliCommandIpc
    {
        internal const string RequestFileName = "cli-command.json";

        internal static string WriteRequest(string stateFolder, string action)
        {
            Directory.CreateDirectory(stateFolder);
            string id = Guid.NewGuid().ToString("N");
            string path = Path.Combine(stateFolder, RequestFileName);
            string next = path + ".next";
            string payload = new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(
                new { id = id, action = action, utc = DateTime.UtcNow.ToString("o") });
            File.WriteAllText(next, payload, new UTF8Encoding(false));
            if (File.Exists(path)) File.Delete(path);
            File.Move(next, path);
            return id;
        }

        internal static int SendFromCli(string appFolder, string action)
        {
            var json = new System.Web.Script.Serialization.JavaScriptSerializer();
            if (action == "release-mouse") TaskbarIdentity.ClipCursor(IntPtr.Zero);
            bool running;
            bool created;
            using (System.Threading.Mutex probe = new System.Threading.Mutex(true, @"Local\PFDM_Headset_Launcher", out created))
            {
                running = !created;
                if (created) probe.ReleaseMutex();
            }
            if (!running)
            {
                Console.WriteLine(json.Serialize(new { handled = false, running = false, action = action, message = "Unofficial PFDMR Manager is not running." }));
                return 0;
            }
            string stateFolder = Path.Combine(appFolder, "state");
            string id = WriteRequest(stateFolder, action);
            string replyPath = Path.Combine(stateFolder, "cli-reply-" + id + ".json");
            DateTime deadline = DateTime.UtcNow.AddSeconds(5);
            while (DateTime.UtcNow < deadline)
            {
                if (File.Exists(replyPath))
                {
                    try
                    {
                        string text = File.ReadAllText(replyPath, Encoding.UTF8);
                        try { File.Delete(replyPath); } catch (IOException) { }
                        Console.WriteLine(text.Trim());
                        return 0;
                    }
                    catch (IOException) { }
                }
                System.Threading.Thread.Sleep(80);
            }
            Console.WriteLine(json.Serialize(new { handled = false, running = true, action = action, message = "The running Manager did not answer within 5 seconds." }));
            return 1;
        }

        internal static void WriteReply(string stateFolder, string id, object reply)
        {
            if (String.IsNullOrEmpty(id)) return;
            string path = Path.Combine(stateFolder, "cli-reply-" + id + ".json");
            string next = path + ".next";
            string payload = new System.Web.Script.Serialization.JavaScriptSerializer().Serialize(reply);
            File.WriteAllText(next, payload, new UTF8Encoding(false));
            if (File.Exists(path)) File.Delete(path);
            File.Move(next, path);
        }
    }
}
