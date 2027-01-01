// The companion functions: what the Manager looks after while it stays open beside a headset in use, and
// the list of the Manager's fixes, each with its own switch (FixesPanel.cs, workarounds.py).
// They are on from the first start; this window is where one is switched off.
// It is shown once, the first time the Manager starts with a headset set up (after the setup guide on a new
// installation), and opened later from Headset settings. Opening as an icon and opening with Windows are off until chosen.
// The choices are saved by StandaloneControl/companion.py; starting with Windows is a shortcut made here.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    /// <summary>What the launcher itself needs from the saved choices, read without starting Python.</summary>
    internal static class CompanionState
    {
        internal static string File(string appFolder) { return Path.Combine(appFolder, "state", "companion.json"); }

        // A choice that was never saved has its default: the companion functions are on, opening as an icon is off.
        private static bool Flag(string appFolder, string name, bool byDefault)
        {
            try
            {
                Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(ReadWhileBusy(File(appFolder)));
                object value;
                return data != null && data.TryGetValue(name, out value) && value is bool ? (bool)value : byDefault;
            }
            catch (Exception) { return byDefault; }
        }

        // companion.py swaps the file in one step, and an indexer or an antivirus may hold it for a moment: a read that meets that is
        // tried again for a short time (about a third of a second) before the value of origin is taken for what the person chose
        // A file that is not there is not waited for: that really is the value of origin.
        internal static string ReadWhileBusy(string path)
        {
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    using (FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                    using (StreamReader reader = new StreamReader(stream, Encoding.UTF8, true))
                        return reader.ReadToEnd();
                }
                catch (FileNotFoundException) { throw; }
                catch (DirectoryNotFoundException) { throw; }
                catch (IOException) { if (attempt >= 6) throw; }
                catch (UnauthorizedAccessException) { if (attempt >= 6) throw; }
                System.Threading.Thread.Sleep(50);
            }
        }

        internal static bool Seen(string appFolder) { return Flag(appFolder, "seen", false); }
        internal static bool WifiAlways(string appFolder) { return Flag(appFolder, "wifi_always", true); }
        internal static bool CloseToTray(string appFolder) { return Flag(appFolder, "close_to_tray", true); }
        internal static bool StartInTray(string appFolder) { return Flag(appFolder, "start_in_tray", false); }

        internal enum StartupView { Main, Guide, Companion, Tray, TrayWithGuide }
        internal static StartupView Startup(string appFolder, bool needsGuide)
        {
            bool seen = Seen(appFolder);
            if (seen && StartInTray(appFolder)) return needsGuide ? StartupView.TrayWithGuide : StartupView.Tray;
            if (needsGuide) return StartupView.Guide;
            return seen ? StartupView.Main : StartupView.Companion;
        }
        /// <summary>Nothing that stays on the headset is written before the person has seen the window that says so.</summary>
        internal static bool AllowedMayBeTold(string appFolder) { return Seen(appFolder); }
        /// <summary>Something that stays on the headset is chosen, or was put there and has to be taken off: worth asking companion.py
        /// whether the headset has it (--action due). A choice that is confirmed is asked about too: another headset, or this one
        /// after a factory reset, does not have it.</summary>
        internal static bool StaysToCheck(string appFolder)
        {
            return Flag(appFolder, "keep_authorised", true) || Flag(appFolder, "keep_authorised_applied", false)
                || Flag(appFolder, "wifi_reconnect", true) || Flag(appFolder, "wifi_reconnect_applied", false);
        }

        /// <summary>The first problem in an answer of companion.py --action ensure, or null.</summary>
        internal static string FirstError(Dictionary<string, object> result)
        {
            object value;
            Dictionary<string, object> errors = result != null && result.TryGetValue("errors", out value) ? value as Dictionary<string, object> : null;
            if (errors == null) return null;
            foreach (object text in errors.Values) return Convert.ToString(text);
            return null;
        }

        internal static bool AnyDue(Dictionary<string, object> result)
        {
            object value;
            System.Collections.ICollection names = result != null && result.TryGetValue("due", out value) ? value as System.Collections.ICollection : null;
            return names != null && names.Count > 0;
        }

        /// <summary>Runs companion.py and returns its result; throws with the sentence to show.</summary>
        internal static Dictionary<string, object> Run(string appFolder, string arguments, bool usbSelected = false) { return Run(appFolder, "companion.py", arguments, usbSelected); }

        internal static Dictionary<string, object> Run(string appFolder, string script, string arguments, bool usbSelected = false)
        {
            return Run(appFolder, script, arguments, usbSelected, 0);
        }

        /// <summary>
        /// As Run, but a helper still running after timeoutMs (0: no deadline) is stopped with its children and a
        /// TimeoutException is thrown (the headset app's minute round must never wait for ever).
        /// </summary>
        internal static Dictionary<string, object> Run(string appFolder, string script, string arguments, bool usbSelected, int timeoutMs)
        {
            return Run(appFolder, script, arguments, usbSelected, timeoutMs, CancellationToken.None);
        }

        /// <summary>
        /// A helper ended half way cannot give back its hold on the headset, and the next opening then said that a session did not
        /// finish. Only a hold with this process's own number goes, and only when no session of that name exists.
        /// </summary>
        internal static void ForgetReservation(string appFolder, Process ended)
        {
            try
            {
                if (!ended.WaitForExit(3000)) return;
                string state = Path.Combine(appFolder, "state"), path = Path.Combine(state, "headset-reserva.json");
                if (!System.IO.File.Exists(path)) return;
                Dictionary<string, object> held = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(path));
                object pid, name;
                if (held == null || !held.TryGetValue("pid", out pid) || pid == null || Convert.ToInt64(pid) != ended.Id) return;
                string session = held.TryGetValue("sessao", out name) ? name as string : null;
                if (String.IsNullOrEmpty(session) || session.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || Directory.Exists(Path.Combine(state, session))) return;
                System.IO.File.Delete(path);
            }
            catch (Exception) { }
        }

        internal static Dictionary<string, object> Run(string appFolder, string script, string arguments, bool usbSelected, int timeoutMs, CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            ProcessStartInfo info = new ProcessStartInfo
            {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", script)) + " " + arguments,
                WorkingDirectory = appFolder, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            ConnectionEnv.Apply(info, usbSelected);
            using (Process process = Process.Start(info))
            using (cancellationToken.Register(delegate { try { if (!process.HasExited) process.Kill(true); } catch (Exception) { } }))
            {
                Task<string> errors = process.StandardError.ReadToEndAsync();
                Task<string> reading = process.StandardOutput.ReadToEndAsync();
                if (cancellationToken.IsCancellationRequested)
                {
                    try { if (!process.HasExited) process.Kill(true); } catch (Exception) { }
                    ForgetReservation(appFolder, process);
                    throw new OperationCanceledException(cancellationToken);
                }
                if (timeoutMs > 0 && !process.WaitForExit(timeoutMs))
                {
                    try { process.Kill(true); } catch (Exception) { }
                    ForgetReservation(appFolder, process);
                    if (cancellationToken.IsCancellationRequested) throw new OperationCanceledException(cancellationToken);
                    throw new TimeoutException(script + " did not answer in time.");
                }
                process.WaitForExit();
                if (cancellationToken.IsCancellationRequested)
                {
                    ForgetReservation(appFolder, process);
                    throw new OperationCanceledException(cancellationToken);
                }
                errors.Wait(2000); reading.Wait(2000);
                string output = reading.IsCompleted ? reading.Result : "";
                string errText = errors.IsCompleted ? errors.Result : "";
                Dictionary<string, object> reply = String.IsNullOrWhiteSpace(output) ? null : new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                object success, value;
                if (reply == null || !reply.TryGetValue("success", out success) || !(success is bool) || !(bool)success)
                    throw new InvalidOperationException(reply != null && reply.TryGetValue("error", out value) ? Convert.ToString(value) : "The companion helper did not answer. " + errText);
                return (Dictionary<string, object>)reply["result"];
            }
        }
    }

    /// <summary>The shortcut in this user's Startup folder that opens the Manager when Windows starts.</summary>
    internal static class StartupShortcut
    {
        internal static string File { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), "Unofficial PFDMR Manager.lnk"); } }

        internal static bool Exists { get { try { return System.IO.File.Exists(File); } catch (Exception) { return false; } } }

        internal static void Set(bool wanted, string executable)
        {
            if (!wanted) { if (Exists) System.IO.File.Delete(File); return; }
            Type type = Type.GetTypeFromProgID("WScript.Shell");
            if (type == null) throw new InvalidOperationException("Windows did not offer its shortcut service.");
            object shell = Activator.CreateInstance(type);
            object link = type.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { File });
            Type made = link.GetType();
            made.InvokeMember("TargetPath", BindingFlags.SetProperty, null, link, new object[] { executable });
            made.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, link, new object[] { Path.GetDirectoryName(executable) });
            made.InvokeMember("Description", BindingFlags.SetProperty, null, link, new object[] { "Unofficial PFDMR Manager" });
            made.InvokeMember("Save", BindingFlags.InvokeMethod, null, link, null);
        }
    }

    /// <summary>Runs StandaloneControl/steamlink_guard.py for as long as the Manager is open, while one of the Steam Link
    /// fixes it does is on (WorkaroundsState.SteamLinkGuardFixes; each is read again by the guard when it acts).</summary>
    internal sealed class SteamLinkGuardHold : IDisposable
    {
        private readonly object gate = new object();
        private Process process;
        private bool processUsb;
        private bool desiredRunning;
        private string desiredFolder;
        private bool desiredUsb;
        private bool disposed;
        private Task worker = Task.CompletedTask;
        // The guard used to start only when the window changed (Shown, USB/Wi-Fi, a saved
        // window), never again when it died, and a fix switched on from the command line while all four were off started nothing.
        // Once asked, the hold looks again every minute: a guard that ended is started again, and the switches are read again.
        internal static readonly TimeSpan Again = TimeSpan.FromMinutes(1);
        private System.Threading.Timer watchdog;
        private string lastFolder;
        private bool lastUsb;

        internal bool IsActive
        {
            get
            {
                lock (gate)
                {
                    if (!disposed && desiredRunning) return true;
                    Process cur = process;
                    if (cur == null) return false;
                    try { return !cur.HasExited; } catch (Exception) { return false; }
                }
            }
        }

        internal void Update(string appFolder, bool usbPreferred = false)
        {
            lock (gate)
            {
                if (disposed) return;
                lastFolder = appFolder; lastUsb = usbPreferred;
                if (watchdog == null) watchdog = new System.Threading.Timer(delegate { Recheck(); }, null, Again, Again);
            }
            bool wanted = WorkaroundsState.SteamLinkGuardWanted(appFolder);
            Schedule(wanted, appFolder, usbPreferred);
        }

        /// <summary>The minute look: the same as the last Update, with the switches read again.</summary>
        internal void Recheck()
        {
            string folder; bool usb;
            lock (gate) { if (disposed || lastFolder == null) return; folder = lastFolder; usb = lastUsb; }
            try { Schedule(WorkaroundsState.SteamLinkGuardWanted(folder), folder, usb); } catch (Exception) { }
        }

        internal void RequestStop()
        {
            lock (gate) { lastFolder = null; }     // the minute look must not start it again
            Schedule(false, null, false);
        }

        private void Schedule(bool wanted, string appFolder, bool usbPreferred)
        {
            lock (gate)
            {
                if (disposed) return;
                if (wanted && desiredRunning && desiredFolder == appFolder && desiredUsb == usbPreferred
                    && process != null && !process.HasExited && processUsb == usbPreferred)
                    return;
                if (!wanted && !desiredRunning && process == null)
                    return;
                desiredRunning = wanted;
                if (wanted) { desiredFolder = appFolder; desiredUsb = usbPreferred; }
                worker = worker.ContinueWith(delegate { Reconcile(); }, TaskScheduler.Default);
            }
        }

        private void Reconcile()
        {
            bool want; string folder; bool usb; Process cur; bool curUsb;
            lock (gate)
            {
                want = !disposed && desiredRunning;
                folder = desiredFolder;
                usb = desiredUsb;
                cur = process;
                curUsb = processUsb;
            }
            if (!want) { StopCurrent(); return; }
            if (cur != null && !cur.HasExited && curUsb == usb) return;
            StopCurrent();
            lock (gate)
            {
                if (disposed || !desiredRunning) return;
                folder = desiredFolder;
                usb = desiredUsb;
            }
            StartNew(folder, usb);
        }

        private void StartNew(string appFolder, bool usbPreferred)
        {
            Process started = null;
            try
            {
                ProcessStartInfo info = new ProcessStartInfo
                {
                    FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "steamlink_guard.py")) + " --action watch",
                    UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, WorkingDirectory = appFolder
                };
                ConnectionEnv.Apply(info, usbPreferred);
                started = Process.Start(info);
                started.OutputDataReceived += delegate { }; started.ErrorDataReceived += delegate { };
                started.BeginOutputReadLine(); started.BeginErrorReadLine();
                bool keep;
                lock (gate)
                {
                    keep = !disposed && desiredRunning && desiredUsb == usbPreferred;
                    if (keep) { process = started; processUsb = usbPreferred; }
                }
                if (!keep) StopProcess(started);
            }
            catch (Exception)
            {
                if (started != null) StopProcess(started);
            }
        }

        private void StopCurrent()
        {
            Process current;
            lock (gate) { current = process; process = null; }
            if (current != null) StopProcess(current);
        }

        private static void StopProcess(Process current)
        {
            // The guard ends when its input closes.
            try { if (!current.HasExited) { current.StandardInput.Close(); if (!current.WaitForExit(20000)) current.Kill(); } }
            catch (Exception) { }
            try { current.Dispose(); } catch (Exception) { }
        }

        internal void Stop()
        {
            Task pending;
            System.Threading.Timer timer;
            lock (gate) { disposed = true; desiredRunning = false; pending = worker; timer = watchdog; watchdog = null; }
            if (timer != null) { try { timer.Dispose(); } catch (Exception) { } }
            try { pending.Wait(20000); } catch (Exception) { }
            StopCurrent();
        }

        public void Dispose() { Stop(); }
    }

    internal sealed class CompanionDialog : PFDMHeadset.Shown.Form
    {
        internal const string Title = "Manager functions and fixes";
        internal const string Intro = "Leave the Manager open while you use the headset and these stay active.";
        // This PC is kept allowed from the start, and the person is told here, before the headset is touched.
        internal const string KeepAllowedNotice = "This PC is kept allowed in the headset: the headset no longer forgets it after 7 days, and every PC you allowed stays allowed until you remove it there. To switch this off, untick \u201cKeep this PC allowed in the headset, so it does not forget it after 7 days\u201d below and press the \"Save\" button.";
        internal const string FixesHeading = "Fixes";
        internal const string StartHeading = "Manager options";
        internal const string AllOffText = "Turn all fixes off";
        internal const string RecommendedText = "Back to recommended";
        internal const string MineText = "Back to my choices";
        internal const string AllOffDone = "All fixes are off, except those that stay on the headset. Turn them back on one at a time, or press the \"Back to my choices\" or \"Back to recommended\" button.";
        internal const string MineDone = "The fixes are back to what you had before you pressed the \"Turn all fixes off\" or \"Back to recommended\" button.";
        internal const string RecommendedDone = "The fixes are back to the recommended settings, except those that stay on the headset. Back to my choices brings your own choices back.";

        // The three buttons ask first (Turn all fixes off can be pressed by mistake), and say in a few words
        // what changes (Yes or No, No at first). The check harness replaces the question.
        internal Func<string, bool> ConfirmChange;

        internal static TaskDialogPage ChangeQuestion(string text)
        {
            return new TaskDialogPage {
                Caption = Language.Show(Title), Text = Language.Show(text), Icon = new TaskDialogIcon(SystemIcons.Question),
                Buttons = { TaskDialogButton.Yes, TaskDialogButton.No },
                DefaultButton = TaskDialogButton.No
            };
        }

        private static string Fixes(int count) { return count == 1 ? "1 fix" : count + " fixes"; }

        internal static string AskAllOff(int on)
        {
            if (on <= 0) return "Turn all fixes off? No fix is switched on, so nothing will change.";
            return "Turn all fixes off? " + Fixes(on) + " will be switched off. You can go back to your choices afterwards.";
        }

        /// <summary>Back to recommended keeps the person's choices first, so Back to my choices brings them back.</summary>
        internal static string AskRecommended(int differing)
        {
            if (differing <= 0) return "Back to recommended? Every fix is already as recommended, so nothing will change.";
            return "Back to recommended? " + Fixes(differing) + " will change to the recommended setting. Back to my choices brings your own choices back.";
        }

        /// <summary>changing: how many fixes would change in the window, or -1 when unknown.</summary>
        internal static string AskMine(int changing)
        {
            if (changing < 0) return "Back to my choices? Your fixes will go back to what you had before you pressed the \"Turn all fixes off\" or \"Back to recommended\" button.";
            if (changing == 0) return "Back to my choices? Every fix is already as you had it, so nothing will change.";
            return "Back to my choices? " + Fixes(changing) + " will go back to what you had before you pressed the \"Turn all fixes off\" or \"Back to recommended\" button.";
        }

        // The fixes are in tabs, with no scroll, and the three buttons, the status line and Save are always in view.
        // The window fits a 1920 x 1080 screen at 100 % and at 150 % (1240 x 632 is 1256 x 671 with its title bar and borders: 1884 x 1007 at 150 %); what the tabs
        // get is FixesAreaHeight, and the check harness proves from the real texts, fonts and sizes that every tab fits in it.
        internal const int WindowWidth = 1240, WindowHeight = 632;
        internal const int TopRows = 35 + 36 + 18 + 36, VerticalPadding = 8;
        internal const int FixesAreaHeight = WindowHeight - TopRows - VerticalPadding;

        private readonly string appFolder;
        private readonly Func<bool> preferUsb;
        private readonly FixesPanel fixes = new FixesPanel();
        private readonly Func<Size, int, Size> fitPage;
        internal Size FitPage(Size page, int available) => fitPage(page, available);

        internal void RefreshListScale()
        {
            fixes.RefreshScale();
            SizeList();
        }

        private void SizeList()
        {
            if (fixes.CompactWidth > 0)
                AutoScrollMinSize = new Size(AutoScrollMinSize.Width, fixes.RequiredHeight + (int)Math.Ceiling(426 * Theme.Scale(this)));
        }
        private readonly Label allowedNotice = new Label { Name = "keepAllowedNotice", Text = FixesPanel.Intro, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), UseMnemonic = false };
        private readonly Label summary = new Label { Name = "fixesSummary", AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, Font = Theme.Font(9F, FontStyle.Regular), ForeColor = Theme.Muted, UseMnemonic = false };
        private readonly Button allOff = new Button { Name = "fixesAllOff", Text = AllOffText, Size = new Size(160, 34), Margin = new Padding(0, 2, 4, 0) };
        private readonly Button recommended = new Button { Name = "fixesRecommended", Text = RecommendedText, Size = new Size(180, 34), Margin = new Padding(0, 2, 4, 0) };
        // Back to recommended used to take away the person's own choices (the level
        // view went from Follow head to Off); this puts back what was there before the last Turn all fixes off.
        private readonly Button mine = new Button { Name = "fixesMine", Text = MineText, Size = new Size(166, 34), Margin = new Padding(0, 2, 4, 0), Enabled = false };
        private bool canGoBack;
        private readonly CheckBox closeToTray = new CheckBox { Name = "companionClose", Text = "Keep running when I close the window", AutoSize = true };
        private readonly CheckBox withWindows = new CheckBox { Name = "companionWindows", Text = "Open the Manager at Windows startup", AutoSize = true };
        private readonly CheckBox startHidden = new CheckBox { Name = "companionHidden", Text = "Open directly to the tray icon", AutoSize = true };
        private readonly Label status = new Label { Name = "companionStatus", AutoSize = false, Dock = DockStyle.Fill, Font = Theme.Font(9F, FontStyle.Regular), UseMnemonic = false };
        private readonly Button apply = new Button { Name = "companionApply", Text = "Save", Size = new Size(112, 34), Margin = new Padding(8, 1, 0, 0) };
        private readonly Button leave = new Button { Name = "companionLeave", Text = "Close", Size = new Size(112, 34), Margin = new Padding(8, 1, 0, 0) };
        private readonly JavaScriptSerializer json = new JavaScriptSerializer();
        private Dictionary<string, bool> before = new Dictionary<string, bool>();
        private bool busy;

        /// <summary>Raised after the choices were saved, so the launcher can start or stop what they ask for.</summary>
        internal event Action Saved;

        internal CompanionDialog(string folder) : this(folder, null) { }

        internal CompanionDialog(string folder, Func<bool> preferUsb)
        {
            ConfirmChange = text => TaskDialog.ShowDialog(this, ChangeQuestion(text), TaskDialogStartupLocation.CenterOwner) == TaskDialogButton.Yes;
            appFolder = folder;
            this.preferUsb = preferUsb;
            Text = Title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(WindowWidth, WindowHeight);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);

            // The rows around the tabs: what the window is for, the notice, the heading with the three buttons and the summary, the tabs (which take what is
            // left, and do not scroll), the status line, and the Manager options with Save and Close.
            int[] heights = { 35, 36, -1, 18, 36 };
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = heights.Length, Padding = new Padding(20, 4, 20, 4) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int height in heights) table.RowStyles.Add(height < 0 ? new RowStyle(SizeType.Percent, 100) : new RowStyle(SizeType.Absolute, height));
            Controls.Add(table);
            int row = 0;
            table.Controls.Add(allowedNotice, 0, row++);
            TableLayoutPanel top = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 1, Margin = new Padding(0) };
            top.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 470)); top.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 520)); top.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            top.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            summary.TextAlign = ContentAlignment.MiddleRight;
            FlowLayoutPanel actions = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, Margin = new Padding(0) };
            actions.Controls.Add(allOff); actions.Controls.Add(mine); actions.Controls.Add(recommended);
            top.Controls.Add(new Label { Name = "companionIntro", Text = Intro, AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, UseMnemonic = false }, 0, 0); top.Controls.Add(actions, 1, 0); top.Controls.Add(summary, 2, 0);
            table.Controls.Add(top, 0, row++);
            table.Controls.Add(fixes, 0, row++);
            table.Controls.Add(status, 0, row++);
            TableLayoutPanel bottom = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            bottom.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 244));
            FlowLayoutPanel options = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, Margin = new Padding(0) };
            Label optionsHeading = new Label { Text = StartHeading, AutoSize = true, Font = Theme.Font(10F, FontStyle.Bold), UseMnemonic = false, Margin = new Padding(0, 8, 10, 0) };
            options.Controls.Add(optionsHeading);
            foreach (CheckBox box in new CheckBox[] { closeToTray, withWindows, startHidden }) { box.Margin = new Padding(0, 6, 8, 0); options.Controls.Add(box); }
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(leave); buttons.Controls.Add(apply);
            bottom.Controls.Add(options, 0, 0); bottom.Controls.Add(buttons, 1, 0);
            table.Controls.Add(bottom, 0, row);
            fitPage = delegate(Size page, int available) {
                float scale = Theme.Scale(this);
                bool narrow = page.Width > available;
                if (!narrow && fixes.CompactWidth == 0) return page;
                int width = Math.Max(550, (int)Math.Floor(available / scale));
                fixes.CompactWidth = narrow ? width - 48 : 0;
                void Stack(TableLayoutPanel panel, int[] columns, int[] rows)
                {
                    panel.SuspendLayout();
                    panel.ColumnStyles.Clear();
                    panel.RowStyles.Clear();
                    panel.ColumnCount = narrow ? 1 : columns.Length;
                    panel.RowCount = narrow ? columns.Length : 1;
                    if (narrow) panel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
                    else panel.RowStyles.Add(new RowStyle(SizeType.Percent,100));
                    for (int i=0; i<columns.Length; i++)
                    {
                        if (narrow) panel.RowStyles.Add(new RowStyle(SizeType.Absolute, rows[i]*scale));
                        else panel.ColumnStyles.Add(columns[i]<0 ? new ColumnStyle(SizeType.Percent,100) : new ColumnStyle(SizeType.Absolute,columns[i]*scale));
                        panel.SetCellPosition(panel.Controls[i], new TableLayoutPanelCellPosition(narrow ? 0 : i, narrow ? i : 0));
                    }
                    panel.ResumeLayout(true);
                }
                actions.WrapContents = options.WrapContents = narrow;
                Stack(top,new[]{470,520,-1},new[]{32,78,40});
                Stack(bottom,new[]{-1,244},new[]{100,42});
                int[] rows = narrow ? new[]{76,150,-1,42,142} : heights;
                for (int i=0;i<rows.Length;i++) if (rows[i]>0) table.RowStyles[i].Height = rows[i]*scale;
                return narrow ? new Size((int)(width*scale), (int)(900*scale)) : page;
            };
            apply.Click += async delegate { await ApplyAsync(); };
            leave.Click += delegate { if (!busy) { Seen(); Close(); } };
            allOff.Click += async delegate { await ChangeAllAsync("--all-off", AllOffDone, AskAllOff(fixes.OnCount())); };
            recommended.Click += async delegate { await ChangeAllAsync("--recommended", RecommendedDone, AskRecommended(fixes.NotRecommended())); };
            mine.Click += async delegate { await ChangeAllAsync("--my-choices", MineDone, null); };
            fixes.Changed += RefreshSummary;
            fixes.CheckSteamLink += async delegate { if (busy) return; SteamLinkCheckDialog.Open(this, appFolder, Usb()); await ReadFixesAsync(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
            Shown += async delegate { await ReadAsync(); shownOnce = true; WatchState(); };
            // A switch changed outside this window (pfdm.ps1 fixes, Headset settings, the
            // headset app) shows here: the files the choices are kept in are watched, and the list is read again when
            // the window comes back to the front.
            ExternallyChanged += delegate { try { if (IsHandleCreated && !IsDisposed) BeginInvoke(new Action(RefreshFromOutside)); } catch (Exception) { } };
            Activated += delegate { RefreshFromOutside(); };
            FormClosed += delegate { StopWatching(); };
            AcceptButton = apply;
            Theme.Apply(this, apply);
            HoverHelp.Apply(this);
            // What a first start has, until ReadAsync shows the saved choices.
            closeToTray.Checked = true;
        }

        private static Label Heading(string text)
        {
            return new Label { Text = text, Dock = DockStyle.Fill, TextAlign = ContentAlignment.BottomLeft, Font = Theme.Font(10F, FontStyle.Bold), UseMnemonic = false };
        }

        /// <summary>The list read at once, for the window inventory and its picture (they never show the window).</summary>
        internal void LoadFixesNow()
        {
            try { ShowFixes(WorkaroundsState.Run(appFolder, "--list", false, 20000)); }
            catch (Exception error) { status.Text = "The list of fixes could not be read: " + error.Message; }
        }

        private void RefreshSummary()
        {
            summary.Text = fixes.GlobalSummary();
            allowedNotice.Text = fixes.KeepAllowedSelected ? KeepAllowedNotice : FixesPanel.Intro;
        }

        private void ShowFixes(Dictionary<string, object> reply)
        {
            object list;
            lastList = reply != null && reply.TryGetValue("fixes", out list) ? json.Serialize(list) : null;
            fixes.AlwaysOn = WorkaroundsState.AlwaysOn(reply);
            fixes.Fill(WorkaroundsState.Rows(reply));
            SizeList();
            RefreshSummary();
            UpdateBackButton(reply);
            string warning = FixesPanel.Warning(reply);
            if (warning != null) status.Text = warning;
            HoverHelp.Apply(fixes);
        }

        /// <summary>The files where the fixes' choices are kept (workarounds.py and its stores), in the state folder.</summary>
        internal static readonly string[] ChoiceFiles = { "workarounds.json", "workarounds-before-off.json", "session-options.json", "companion.json",
            "advanced-current.json", "headset-care.json", "power-mode-reapply.json", "udp-rule-pending.json", "ipv6-rule-pending.json" };
        internal const string OutsideKept = "A fix was changed outside this window. Your changes here are kept: press the \"Save\" button to keep them, or the \"Close\" button to drop them.";

        /// <summary>Raised (on a worker thread) a moment after one of ChoiceFiles changed.</summary>
        internal event Action ExternallyChanged;
        private FileSystemWatcher watcher;
        private System.Threading.Timer settle;
        private string lastList;
        private bool shownOnce, refreshing;

        /// <summary>Closing a confirmation activates the window too. Only a different list warrants a warning.</summary>
        internal static string OutsideChange(bool busy, bool editing, bool changed)
        {
            if (busy || !changed) return "wait";
            return editing ? "keep" : "read";
        }

        /// <summary>Starts watching ChoiceFiles; a burst of writes (a save writes several files) counts once.</summary>
        internal void WatchState()
        {
            if (watcher != null) return;
            try
            {
                string folder = Path.Combine(appFolder, "state");
                Directory.CreateDirectory(folder);
                settle = new System.Threading.Timer(delegate { Action raise = ExternallyChanged; if (raise != null) raise(); }, null, System.Threading.Timeout.Infinite, System.Threading.Timeout.Infinite);
                watcher = new FileSystemWatcher(folder, "*.json") { NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size, IncludeSubdirectories = false };
                FileSystemEventHandler seen = delegate(object sender, FileSystemEventArgs e) { Noticed(e.Name); };
                watcher.Changed += seen; watcher.Created += seen; watcher.Deleted += seen;
                watcher.Renamed += delegate(object sender, RenamedEventArgs e) { Noticed(e.Name); };
                watcher.EnableRaisingEvents = true;
            }
            catch (Exception) { StopWatching(); }
        }

        private void Noticed(string name)
        {
            System.Threading.Timer timer = settle;
            if (timer == null || Array.IndexOf(ChoiceFiles, Path.GetFileName(name ?? "")) < 0) return;
            try { timer.Change(400, System.Threading.Timeout.Infinite); } catch (ObjectDisposedException) { }
        }

        private void StopWatching()
        {
            if (watcher != null) { try { watcher.EnableRaisingEvents = false; watcher.Dispose(); } catch (Exception) { } watcher = null; }
            if (settle != null) { try { settle.Dispose(); } catch (Exception) { } settle = null; }
        }

        private async void RefreshFromOutside()
        {
            if (!shownOnce || refreshing || IsDisposed || busy) return;
            refreshing = true;
            try
            {
                var update = await Task.Run(() => (
                    List: WorkaroundsState.Run(appFolder, "--list", false, 20000),
                    Close: CompanionState.CloseToTray(appFolder), Hidden: CompanionState.StartInTray(appFolder)));
                var reply = update.List;
                object list;
                if (IsDisposed || !reply.TryGetValue("fixes", out list)) return;
                // A backup may appear or disappear without changing a single row.
                if (!busy)
                {
                    UpdateBackButton(reply);
                    RefreshOption(closeToTray, update.Close);
                    RefreshOption(startHidden, update.Hidden);
                }
                string what = OutsideChange(busy, fixes.Changes().Count > 0 || fixes.ChoiceChanges().Count > 0, json.Serialize(list) != lastList);
                if (what == "keep") status.Text = OutsideKept;
                if (what != "read") return;
                Point scroll = fixes.AutoScrollPosition;
                ShowFixes(reply);
                fixes.AutoScrollPosition = new Point(-scroll.X, -scroll.Y);
            }
            catch (Exception) { }
            finally { refreshing = false; }
        }

        // An external write can change the Manager options without changing the fixes.
        // Follow it only where there is no local edit. Save compares with the latest value.
        private void RefreshOption(CheckBox box, bool saved)
        {
            string key = Key(box);
            if (!before.TryGetValue(key, out bool original)) return;
            if (box.Checked == original) box.Checked = saved;
            before[key] = saved;
        }

        // Closing by the X without pressing anything leaves the functions on and shows this window again at the next start.
        private void Seen()
        {
            string folder = appFolder;
            Task.Run(delegate { try { CompanionState.Run(folder, "--action seen"); } catch (Exception) { } });
        }

        // The choices companion.py saves. Starting with Windows is not one of them: the shortcut itself is the record.
        // The fixes it once kept apart (Wi-Fi, Steam Link, this PC allowed) are rows of the list now.
        private CheckBox[] Boxes() { return new CheckBox[] { closeToTray, startHidden }; }

        private static string Key(CheckBox box)
        {
            return box.Name == "companionClose" ? "close_to_tray" : "start_in_tray";
        }

        private void SetBusy(bool value)
        {
            busy = value;
            foreach (Control control in new Control[] { closeToTray, withWindows, startHidden, apply, leave, allOff, recommended }) control.Enabled = !value;
            mine.Enabled = !value && (canGoBack || pendingAll != null);
            fixes.SetBusy(value);
        }

        private static bool Flag(Dictionary<string, object> values, string name)
        {
            object value;
            return values != null && values.TryGetValue(name, out value) && value is bool && (bool)value;
        }

        private bool Usb() { return preferUsb != null && preferUsb(); }

        /// <summary>The list again, with what the person ticked and did not save yet kept as it is.</summary>
        private async Task ReadFixesAsync()
        {
            SetBusy(true);
            try { ShowFixes(await Task.Run(delegate { return WorkaroundsState.Run(appFolder, "--list", false, 20000); })); }
            catch (Exception error) { status.Text = "The list of fixes could not be read: " + error.Message; }
            SetBusy(false);
        }

        private async Task ReadAsync()
        {
            SetBusy(true);
            try
            {
                Dictionary<string, object> now = await Task.Run(delegate { return CompanionState.Run(appFolder, "--action status"); });
                before = new Dictionary<string, bool>();
                foreach (CheckBox box in Boxes()) { before[Key(box)] = Flag(now, Key(box)); box.Checked = before[Key(box)]; }
                withWindows.Checked = StartupShortcut.Exists;
                Dictionary<string, object> list = await Task.Run(delegate { return WorkaroundsState.Run(appFolder, "--list", false, 20000); });
                ShowFixes(list);
            }
            catch (Exception error) { status.Text = "Your choices could not be read: " + error.Message; }
            SetBusy(false);
        }

        /// <summary>True when workarounds.py has the choices from before the last Turn all fixes off.</summary>
        private void UpdateBackButton(Dictionary<string, object> reply)
        {
            canGoBack = CanGoBack(reply);
            mine.Enabled = !busy && (canGoBack || pendingAll != null);
        }

        internal static bool CanGoBack(Dictionary<string, object> reply) { return reply != null && WorkaroundsState.Flag(reply, "saved_choices"); }

        /// <summary>Only what differs from the saved choice is sent.</summary>
        internal static Dictionary<string, bool> Changes(Dictionary<string, bool> before, Dictionary<string, bool> wanted)
        {
            Dictionary<string, bool> changes = new Dictionary<string, bool>();
            foreach (KeyValuePair<string, bool> item in wanted)
            {
                bool had;
                if (!before.TryGetValue(item.Key, out had) || item.Value != had) changes[item.Key] = item.Value;
            }
            return changes;
        }

        /// <summary>The first problem a workarounds.py answer reports, or null.</summary>
        internal static string Problem(Dictionary<string, object> reply)
        {
            object value;
            Dictionary<string, object> errors = reply != null && reply.TryGetValue("errors", out value) ? value as Dictionary<string, object> : null;
            if (errors == null || errors.Count == 0) return null;
            foreach (KeyValuePair<string, object> item in errors)
            {
                Dictionary<string, object> inner = item.Value as Dictionary<string, object>;
                // What stays on the headset, with the headset away: saved, told to the headset as soon as it connects.
                if (item.Key == "keep_pc_allowed" || item.Key == "wifi_reconnect" || (inner != null && inner.ContainsKey("keep_authorised")))
                    return Declined(inner) ?? NotToldYet;
                // The fix itself is off; Windows only kept its firewall rule: say that, not "not everything was saved".
                if ((item.Key == "steamlink_udp_rule" || item.Key == "steamlink_ipv6_discovery") && inner == null && Convert.ToString(item.Value).StartsWith("The fix is off.", StringComparison.Ordinal)) return Convert.ToString(item.Value);
                return "Not everything was saved: " + Convert.ToString(inner != null && inner.Count > 0 ? new List<object>(inner.Values)[0] : item.Value);
            }
            return null;
        }

        internal const string NotToldYet = "Saved. The headset hasn't been told yet. The Manager tells it the next time it reads the headset; if that fails, it tries again.";

        /// <summary>The person did not want the helper on the headset (companion.py DECLINED_TEXT): that is an answer, not something still to be told.</summary>
        private static string Declined(Dictionary<string, object> errors)
        {
            object text;
            string said = errors != null && errors.TryGetValue("wifi_reconnect", out text) ? Convert.ToString(text) : "";
            return said.StartsWith("The Manager's helper was not installed", StringComparison.Ordinal) ? said : null;
        }

        internal static string Describe(Dictionary<string, object> result, string shortcutError)
        {
            object value;
            Dictionary<string, object> errors = result.TryGetValue("errors", out value) ? value as Dictionary<string, object> : null;
            if (errors != null && (errors.ContainsKey("keep_authorised") || errors.ContainsKey("wifi_reconnect")))
                return Declined(errors) ?? NotToldYet;
            if (errors != null && errors.Count > 0) return "Not everything was saved: " + Convert.ToString(new List<object>(errors.Values)[0]);
            if (shortcutError != null) return "Saved, but Windows did not let the Manager set itself to open at start: " + shortcutError;
            return "Saved.";
        }

        private async Task ApplyAsync()
        {
            if (busy) return;
            Dictionary<string, bool> wanted = new Dictionary<string, bool>();
            foreach (CheckBox box in Boxes()) wanted[Key(box)] = box.Checked;
            Dictionary<string, bool> changes = Changes(before, wanted);
            string all = pendingAll;
            Dictionary<string, object> shownNow = all != null ? fixes.ShownValues() : null;
            Dictionary<string, bool> fixChanges = fixes.Changes();
            Dictionary<string, string> choiceChanges = fixes.ChoiceChanges();
            bool shortcut = withWindows.Checked, usb = Usb();
            SetBusy(true);
            status.Text = fixChanges.Count + choiceChanges.Count > 0 ? "Saving the fixes\u2026" : "Saving\u2026";
            try
            {
                string problem = null;
                Dictionary<string, object> last = null;
                if (all != null)
                {
                    // The button pressed before Save is done now, through the same path as before (it keeps the person's own choices first);
                    // what was changed in the window after it is then saved on top, one fix at a time.
                    status.Text = "Changing the fixes\u2026";
                    last = await Task.Run(delegate { return WorkaroundsState.Run(appFolder, all, usb, 120000); });
                    problem = Problem(last);
                    pendingAll = null;
                    ShowFixes(last);
                    fixes.ShowValues(shownNow);
                    fixChanges = fixes.Changes();
                    choiceChanges = fixes.ChoiceChanges();
                }
                foreach (KeyValuePair<string, bool> item in fixChanges)
                {
                    string name = item.Key; bool on = item.Value;
                    try
                    {
                        // The overnight change talks to the headset and can take a minute; the others are local.
                        last = await Task.Run(delegate { return WorkaroundsState.Run(appFolder, "--set " + name + " " + (on ? "on" : "off"), usb, 0); });
                        fixes.Saved(name, on);
                        problem = problem ?? Problem(last);
                    }
                    catch (Exception error) { problem = problem ?? (fixes.Title(name) + ": " + error.Message); }
                }
                foreach (KeyValuePair<string, string> item in choiceChanges)
                {
                    string name = item.Key, value = item.Value;
                    try
                    {
                        // One choice in two switches (workarounds.py --set <fix> wait|close|nothing); the values are fixed words.
                        last = await Task.Run(delegate { return WorkaroundsState.Run(appFolder, "--set " + name + " " + value, usb, 0); });
                        fixes.SavedChoice(name, value);
                        problem = problem ?? Problem(last);
                    }
                    catch (Exception error) { problem = problem ?? (fixes.Title(name) + ": " + error.Message); }
                }
                Dictionary<string, object> result = changes.Count == 0 ? new Dictionary<string, object>() :
                    await Task.Run(delegate { return CompanionState.Run(appFolder, "--action apply --values \"" + json.Serialize(changes).Replace("\"", "\\\"") + "\"", usb); });
                string shortcutError = null;
                if (shortcut != StartupShortcut.Exists)
                {
                    try { StartupShortcut.Set(shortcut, Application.ExecutablePath); }
                    catch (Exception error) { shortcutError = error.Message; withWindows.Checked = StartupShortcut.Exists; }
                }
                status.Text = problem ?? Describe(result, shortcutError);
                foreach (KeyValuePair<string, bool> item in changes) before[item.Key] = item.Value;
                if (last != null) ShowFixes(last);
                Seen();
                if (Saved != null) Saved();
                // Saved without a problem: nothing more to do here.
                if (status.Text == "Saved.") { SetBusy(false); Close(); return; }
            }
            catch (Exception error) { status.Text = "Not saved: " + error.Message; }
            SetBusy(false);
        }

        /// <summary>Turn all fixes off, back to the person's own choices, or back to the recommended choice; the window
        /// shows the list as it is after.</summary>
        private async Task ChangeAllAsync(string argument, string done, string question)
        {
            if (busy) return;
            if (question != null && !ConfirmChange(question)) return;     // No: nothing is changed, and the window stays as it was
            // Nothing is saved before Save. The button only shows in the window what it would do; Save then
            // does it through workarounds.py (which keeps the person's own choices first), and closing the window leaves the fixes as they were.
            if (argument == "--my-choices" && pendingAll != null && !canGoBack)
            {
                // Nothing kept yet (the button before it was only shown): going back means the window shows what is saved again.
                if (!ConfirmChange(AskMine(fixes.Changes().Count + fixes.ChoiceChanges().Count))) return;
                pendingAll = null;
                LoadFixesNow();
                status.Text = BackToSaved;
                return;
            }
            string target = argument == "--all-off" ? "off" : argument == "--recommended" ? "recommended" : "mine";
            SetBusy(true);
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate { return WorkaroundsState.Run(appFolder, "--preview " + target, false, 20000); });
                object values;
                var preview = reply.TryGetValue("preview", out values) ? values as Dictionary<string, object> : null;
                // Compare with the same read-only preview that will be shown, including edits made before Save.
                if (argument == "--my-choices" && !ConfirmChange(AskMine(fixes.PreviewChanges(preview)))) return;
                fixes.ShowValues(preview);
                pendingAll = argument;
                status.Text = NotSavedYet;
            }
            catch (Exception error) { status.Text = "Not changed: " + error.Message; }
            finally { SetBusy(false); }
        }

        internal const string NotSavedYet = "Shown here, not saved yet. Press the \"Save\" button to keep it, or close this window to leave the fixes as they were.";
        internal const string BackToSaved = "Back to what is saved. Nothing was changed.";
        private string pendingAll;
    }
}
