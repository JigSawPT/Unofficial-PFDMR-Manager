// The headset app (pt.pfdm.hub): the Manager as a window inside the headset's Home. Optional:
// the person installs or removes it here, and the Manager works the same without it. While the Manager
// is open, HubHelperHold gets the app ready after each headset restart (hub_control.py --action ensure).
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class HubAppUpdate
    {
        private static string Preference(string folder) { return Path.Combine(folder, "state", "hub-auto-update.json"); }
        internal static bool Enabled(string folder)
        {
            try { return File.ReadAllText(Preference(folder)).Trim() == "true"; }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }
        internal static void Save(string folder, bool enabled)
        {
            string path = Preference(folder);
            if (!enabled) { if (Directory.Exists(Path.GetDirectoryName(path))) File.Delete(path); return; }
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, "true");
        }
    }

    /// <summary>
    /// While the Manager is open: every minute (every five while the app is not installed) asks hub_control.py to start
    /// the app's helper if the app is installed and the helper is not running. One request at a time; nothing is written
    /// when the app is absent, and a headset held by another job is simply asked again later. Pause() stops the rounds
    /// while the Headset app window installs or removes the app.
    /// </summary>
    internal sealed class HubHelperHold : IDisposable
    {
        internal static readonly TimeSpan Often = TimeSpan.FromMinutes(1), Rarely = TimeSpan.FromMinutes(5), Longest = TimeSpan.FromMinutes(16);
        /// <summary>One round never waits longer than this for hub_control.py.</summary>
        internal const int RoundDeadlineMs = 90000;
        private readonly object gate = new object();
        private readonly Func<string, bool, CancellationToken, Dictionary<string, object>> round;
        private CancellationTokenSource cancel;
        private Task loop = Task.CompletedTask;
        private string folder;
        private bool usb;
        private bool disposed;
        private bool inRound;
        private int paused;
        private volatile bool soon;
        private volatile bool helperUpdateRequired;
        private volatile bool failedAutoUpdate;
        internal string UpdateNotice { get { return helperUpdateRequired ? " · Manager → Headset app → Update" : ""; } }

        internal void Observe(Dictionary<string, object> reply)
        {
            if (reply == null || reply.ContainsKey("busy")) return;
            object update;
            if (reply.TryGetValue("app_update_failed", out update) && true.Equals(update)) failedAutoUpdate = true;
            helperUpdateRequired = (reply.TryGetValue("helper_update_required", out update) && true.Equals(update))
                || (reply.TryGetValue("app_update_required", out update) && true.Equals(update));
        }

        internal HubHelperHold() : this((Func<string, bool, CancellationToken, Dictionary<string, object>>)null) { }

        /// <summary>round(appFolder, usbPreferred) is one ensure; tests give their own.</summary>
        internal HubHelperHold(Func<string, bool, Dictionary<string, object>> round)
            : this(round == null ? (Func<string, bool, CancellationToken, Dictionary<string, object>>)null
                                 : delegate(string appFolder, bool usbPreferred, CancellationToken token) { return round(appFolder, usbPreferred); }) { }

        internal HubHelperHold(Func<string, bool, CancellationToken, Dictionary<string, object>> round)
        {
            this.round = round ?? delegate(string appFolder, bool usbPreferred, CancellationToken token) {
                bool auto = !failedAutoUpdate && HubAppUpdate.Enabled(appFolder);
                return CompanionState.Run(appFolder, "hub_control.py", auto ? "--action ensure --auto-update" : "--action ensure",
                    usbPreferred, auto ? 240000 : RoundDeadlineMs, token);
            };
        }

        /// <summary>
        /// The wait before the next round: a minute, doubled after each round in a row that failed (the headset asleep,
        /// away or not answering), up to 16 minutes; five minutes while the app is not installed.
        /// </summary>
        internal static TimeSpan Next(int failures, bool absent)
        {
            TimeSpan wait = absent ? Rarely : Often;
            for (int i = 0; i < failures && wait < Longest; i++) wait = TimeSpan.FromTicks(wait.Ticks * 2);
            return wait > Longest ? Longest : wait;
        }

        internal void Update(string appFolder, bool usbPreferred)
        {
            lock (gate)
            {
                if (disposed) return;
                folder = appFolder; usb = usbPreferred;
                if (cancel != null) return;
                cancel = new CancellationTokenSource();
                CancellationToken token = cancel.Token;
                loop = Task.Run(async delegate { await Run(token); });
            }
        }

        /// <summary>The app was just installed or removed: look again within a few seconds.</summary>
        internal void Soon() { soon = true; }
        internal bool AskedSoon { get { return soon; } }

        private bool headsetAway;
        private string headsetBoot;

        /// <summary>
        /// Each battery reading of the main window says whether the headset answered. When it is back after being away, or has
        /// restarted, its app is looked at within seconds: the wait had grown to 16 minutes, and the app told the person to open the
        /// Manager that was open.
        /// </summary>
        internal void HeadsetSeen(bool reachable, string boot)
        {
            bool back;
            lock (gate)
            {
                back = reachable && (headsetAway || (!String.IsNullOrEmpty(boot) && headsetBoot != null && boot != headsetBoot));
                headsetAway = !reachable;
                if (reachable && !String.IsNullOrEmpty(boot)) headsetBoot = boot;
            }
            if (back) Soon();
        }

        /// <summary>
        /// No round starts until the returned object is disposed; a round already under way is waited for (at most
        /// waitMs). Blocks: call it off the window's thread.
        /// </summary>
        internal IDisposable Pause(int waitMs = 90000)
        {
            lock (gate)
            {
                paused++;
                DateTime end = DateTime.UtcNow.AddMilliseconds(waitMs);
                while (inRound)
                {
                    int left = (int)(end - DateTime.UtcNow).TotalMilliseconds;
                    if (left <= 0) break;
                    Monitor.Wait(gate, left);
                }
            }
            return new Resume(this);
        }

        private sealed class Resume : IDisposable
        {
            private HubHelperHold hold;
            internal Resume(HubHelperHold hold) { this.hold = hold; }
            public void Dispose()
            {
                HubHelperHold h = Interlocked.Exchange(ref hold, null);
                if (h == null) return;
                // Publish the wake-up with the release. Otherwise Run can start a
                // round between the two writes and then immediately run another.
                lock (h.gate)
                {
                    if (--h.paused == 0) h.soon = true;
                }
            }
        }

        private async Task Run(CancellationToken token)
        {
            int failures = 0;
            bool absent = false;
            while (!token.IsCancellationRequested)
            {
                TimeSpan next;
                string appFolder; bool usbPreferred; bool go;
                lock (gate)
                {
                    appFolder = folder; usbPreferred = usb;
                    // A request during Pause must not keep skipping the delay.
                    // The last Resume requests a fresh round under this same lock.
                    soon = false;
                    go = paused == 0 && !disposed;
                    if (go) inRound = true;
                }
                if (go)
                {
                    try
                    {
                        Dictionary<string, object> reply = round(appFolder, usbPreferred, token);
                        Observe(reply);
                        object installed;
                        absent = reply != null && reply.TryGetValue("installed", out installed) && installed is bool && !(bool)installed;
                        failures = 0;
                    }
                    catch (OperationCanceledException) { return; }
                    catch (Exception) { failures++; }
                    finally { lock (gate) { inRound = false; Monitor.PulseAll(gate); } }
                }
                next = Next(failures, absent);
                DateTime until = DateTime.UtcNow + next;
                try
                {
                    while (DateTime.UtcNow < until && !soon) await Task.Delay(2000, token);
                }
                catch (TaskCanceledException) { return; }
            }
        }

        public void Dispose()
        {
            Task pending;
            CancellationTokenSource cts;
            lock (gate)
            {
                disposed = true;
                cts = cancel;
                if (cts != null) cts.Cancel();
                pending = loop;
            }
            try { pending.Wait(2000); } catch (Exception) { }
            if (cts != null && pending.IsCompleted) { try { cts.Dispose(); } catch (Exception) { } }
        }
    }

    internal sealed class HubAppDialog : PFDMHeadset.Shown.Form
    {
        internal const string Intro = "The Manager can also live inside the headset, as a window in its Home: your apps in a grid, Steam Link, Level headset view and a few settings the headset does not have. It is optional: the Manager works the same without it.";
        internal const string ReadyNote = "While the Manager is open, it gets the headset app ready each time the headset starts.";
        internal const string ReopenText = "Reopen the headset app after a VR game";
        internal const string ReopenNote = "The headset closes every 2D window when a VR game opens. With this on, the headset app comes back by itself when you leave the game.";

        private readonly string appFolder;
        private readonly Func<bool> preferUsb;
        private readonly HubHelperHold hold;
        private readonly Label state = new Label { Name = "hubState", AutoSize = false, Dock = DockStyle.Fill, UseMnemonic = false, Font = Theme.Font(10.5F, FontStyle.Bold) };
        private readonly CheckBox autoUpdate = new CheckBox { Name = "hubAutoUpdate", Text = "Automatically update the installed headset app when it is not in use", AutoSize = true };
        private readonly CheckBox reopen = new CheckBox { Name = "hubReopen", Text = ReopenText, AutoSize = true, Enabled = false, Checked = true };
        private readonly Label status = new Label { Name = "hubStatus", AutoSize = false, Dock = DockStyle.Fill, UseMnemonic = false, ForeColor = Theme.Muted };
        private readonly Button install = new Button { Name = "hubInstall", Text = "Install", Size = new Size(170, 38), Margin = new Padding(8, 4, 0, 0) };
        private readonly Button remove = new Button { Name = "hubRemove", Text = "Remove", Size = new Size(170, 38), Margin = new Padding(8, 4, 0, 0), Enabled = false };
        private readonly Button leave = new Button { Name = "hubClose", Text = "Close", Size = new Size(120, 38), Margin = new Padding(8, 4, 0, 0) };
        private bool busy, installed, removeAsked, showing, newer;

        /// <summary>Raised after an install or a removal, so the Manager looks at the headset again soon.</summary>
        internal event Action Changed;

        internal HubAppDialog(string folder, Func<bool> preferUsb, HubHelperHold hold = null)
        {
            appFolder = folder;
            this.hold = hold;
            this.preferUsb = preferUsb ?? delegate { return false; };
            Text = "Headset app";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(660, 418);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);

            int[] heights = { 66, 34, 42, 32, 46, 38 };
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = heights.Length + 2, Padding = new Padding(20, 14, 20, 12) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int height in heights) table.RowStyles.Add(new RowStyle(SizeType.Absolute, height));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 46));
            Controls.Add(table);
            table.Controls.Add(new Label { Text = Intro, Dock = DockStyle.Fill, UseMnemonic = false }, 0, 0);
            table.Controls.Add(state, 0, 1);
            table.Controls.Add(new Label { Text = ReadyNote, Dock = DockStyle.Fill, ForeColor = Theme.Muted, UseMnemonic = false }, 0, 2);
            reopen.Margin = new Padding(0, 6, 0, 0);
            table.Controls.Add(reopen, 0, 3);
            table.Controls.Add(new Label { Text = ReopenNote, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Margin = new Padding(20, 0, 0, 0), UseMnemonic = false }, 0, 4);
            table.Controls.Add(autoUpdate, 0, 5);
            autoUpdate.Checked = HubAppUpdate.Enabled(folder);
            autoUpdate.CheckedChanged += delegate {
                if (showing) return;
                try {
                    HubAppUpdate.Save(appFolder, autoUpdate.Checked);
                    status.Text = autoUpdate.Checked ? "Automatic app updates are on for this Manager." : "Automatic app updates are off.";
                    if (Changed != null) Changed();
                }
                catch (Exception ex) {
                    showing = true;
                    autoUpdate.Checked = HubAppUpdate.Enabled(appFolder);
                    showing = false;
                    status.Text = "Could not save this choice. " + ex.Message;
                }
            };
            table.Controls.Add(status, 0, 6);
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0), WrapContents = false };
            buttons.Controls.Add(leave); buttons.Controls.Add(remove); buttons.Controls.Add(install);
            table.Controls.Add(buttons, 0, 7);

            state.Text = "In the headset: not read yet.";
            install.Click += async delegate { await InstallAsync(); };
            remove.Click += async delegate { await RemoveAsync(); };
            reopen.CheckedChanged += async delegate { if (!showing) await ReopenAsync(); };
            leave.Click += delegate { if (!busy) Close(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
            Shown += async delegate { await ReadAsync(); };
            Theme.Apply(this, install);
            HoverHelp.Apply(this);
        }

        private Task<Dictionary<string, object>> Hub(string arguments)
        {
            bool usb = preferUsb();
            return Task.Run(delegate { return CompanionState.Run(appFolder, "hub_control.py", arguments, usb, 300000); });
        }

        private void SetBusy(bool value)
        {
            busy = value;
            autoUpdate.Enabled = !value;
            install.Enabled = !value && !newer;       // the headset has a later app than this Manager carries
            remove.Enabled = !value && installed;
            reopen.Enabled = !value && installed;
            leave.Enabled = !value;
        }

        private static string Value(Dictionary<string, object> values, string name)
        {
            object value;
            return values != null && values.TryGetValue(name, out value) && value != null ? Convert.ToString(value) : null;
        }

        private static bool Flag(Dictionary<string, object> values, string name)
        {
            object value;
            return values != null && values.TryGetValue(name, out value) && value is bool && (bool)value;
        }

        private void Display(Dictionary<string, object> now)
        {
            string version = Value(now, "installed_version");
            installed = !String.IsNullOrEmpty(version);
            state.Text = StateText(now);
            newer = Flag(now, "app_newer");
            install.Text = installed ? "Update" : "Install";
            removeAsked = false; remove.Text = "Remove";
            showing = true;
            reopen.Checked = Value(now, "reopen") != "off";
            showing = false;
        }

        private async Task ReadAsync()
        {
            SetBusy(true);
            status.Text = "Reading the headset…";
            try { Display(await Hub("--action status")); status.Text = ""; }
            catch (Exception ex) { state.Text = "In the headset: could not read it."; status.Text = ex.Message; }
            finally { SetBusy(false); }
        }

        /// <summary>The minute round waits while the app is installed or removed (it could start a helper half way).</summary>
        private async Task<IDisposable> PauseRounds()
        {
            HubHelperHold h = hold;
            return h == null ? null : await Task.Run(delegate { return h.Pause(); });
        }

        /// <summary>What the window says about the app in the headset, from hub_control.py status.</summary>
        internal static string StateText(Dictionary<string, object> now)
        {
            string version = Value(now, "installed_version");
            if (String.IsNullOrEmpty(version)) return "In the headset: not installed.";
            object current;
            bool upToDate = now != null && now.TryGetValue("up_to_date", out current) && current is bool && (bool)current;
            if (Flag(now, "app_newer")) return "In the headset: a newer version than this Manager's. Update the Manager on this PC.";
            if (!upToDate) return "In the headset: an older version. Press the \"Update\" button.";
            return Flag(now, "ready") ? "In the headset: installed and ready."
                : "In the headset: installed. It gets ready when the Manager connects to the headset.";
        }

        private async Task InstallAsync()
        {
            SetBusy(true);
            IDisposable paused = await PauseRounds();
            status.Text = installed ? "Updating the headset app…" : "Installing the headset app…";
            try
            {
                await Hub("--action install");
                status.Text = "Getting the headset app ready…";
                await Hub("--action start");
                Display(await Hub("--action status"));
                status.Text = "Done. Open Unofficial PFDMR Manager from the headset's app library.";
                if (Changed != null) Changed();
            }
            catch (Exception ex) { status.Text = ex.Message; }
            finally { if (paused != null) paused.Dispose(); SetBusy(false); }
        }

        private async Task RemoveAsync()
        {
            if (!removeAsked)
            {
                removeAsked = true; remove.Text = "Confirm removal";
                status.Text = "The headset app and its files leave the headset; the headset's own settings stay as they are. Press the \"Confirm removal\" button to remove it.";
                return;
            }
            SetBusy(true);
            IDisposable paused = await PauseRounds();
            status.Text = "Removing the headset app…";
            try
            {
                await Hub("--action remove");
                Display(await Hub("--action status"));
                status.Text = "Removed.";
                if (Changed != null) Changed();
            }
            catch (Exception ex) { status.Text = ex.Message; }
            finally { if (paused != null) paused.Dispose(); SetBusy(false); }
        }

        private async Task ReopenAsync()
        {
            bool wanted = reopen.Checked;
            SetBusy(true);
            try { await Hub("--action reopen --value " + (wanted ? "on" : "off")); status.Text = "Saved in the headset."; }
            catch (Exception ex)
            {
                status.Text = ex.Message;
                showing = true; reopen.Checked = !wanted; showing = false;
            }
            finally { SetBusy(false); }
        }
    }
}
