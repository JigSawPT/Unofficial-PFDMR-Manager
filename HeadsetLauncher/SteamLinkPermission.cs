// Asked once: this PC still misses the Windows permission Steam Link needs to show its picture in the headset.
// PC VR Direct asks for it when it connects; a person who opens Steam Link in the headset never saw that question, only
// "Host not responding, error 450". StandaloneControl/firewall_offer.py says whether it is missing (it only reads) and makes it.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class SteamLinkPermissionDialog : PFDMHeadset.Shown.Form
    {
        internal const string Title = "Steam Link on this PC";
        internal const string Body = "Steam Link can fail to show its picture in the headset, with \u201cHost not responding, error 450\u201d.\r\n\r\n" +
            "The Manager can set Windows Firewall so that this does not happen with your headset. Windows asks you to confirm.\r\n\r\n" +
            "You can change this later in Manager \u203a Manager functions and fixes.";

        internal SteamLinkPermissionDialog()
        {
            Text = Title;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(600, 260);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false; MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(table);
            table.Controls.Add(new Label { Name = "steamLinkPermissionText", Dock = DockStyle.Fill, Text = Body }, 0, 0);
            Button allow = new Button { Name = "steamLinkPermissionAllow", Text = "Allow", DialogResult = DialogResult.Yes, Size = new Size(150, 38), Margin = new Padding(8, 4, 0, 0) };
            Button later = new Button { Name = "steamLinkPermissionLater", Text = "Not now", DialogResult = DialogResult.No, Size = new Size(150, 38), Margin = new Padding(8, 4, 0, 0) };
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(later); buttons.Controls.Add(allow);
            table.Controls.Add(buttons, 0, 1);
            CancelButton = later;
            Theme.Apply(this, allow);
            HoverHelp.Apply(this);
        }
    }

    internal sealed partial class LauncherForm
    {
        internal const string PermissionWorking = "Waiting for Windows\u2026";
        internal const string PermissionWorkingDetail = "Answer the question Windows shows, to let Steam Link through.";
        internal const string PermissionMade = "Windows Firewall now lets Steam Link through.";
        internal const string PermissionDeclined = "Steam Link: nothing was changed. PC VR Direct asks again when it connects.";
        internal const string PermissionFailed = "Steam Link: Windows Firewall could not be changed. PC VR Direct tries again when it connects.";
        internal const int PermissionTries = 5;
        private bool permissionSettled, permissionBusy, permissionAgreed;
        private int permissionTries;
        // Replaced only by the offline checks, which never show this window.
        private Func<Form, bool> permissionSeen = delegate(Form window) { return window.Visible && window.WindowState != FormWindowState.Minimized; };
        private Func<IWin32Window, DialogResult> permissionQuestion = delegate(IWin32Window owner) {
            using (SteamLinkPermissionDialog dialog = new SteamLinkPermissionDialog()) return dialog.ShowDialog(owner);
        };

        // The person is at this window and nothing else is going on: the only moment the question may appear.
        private bool PermissionMayAsk()
        {
            return !testInput && IsIdleForTrackingFix() && settingsDialogsOpen == 0 && leftoverChoice == null
                && permissionSeen(this) && CompanionState.AllowedMayBeTold(appFolder);
        }

        // After a reading the headset answered. The check only reads and holds nothing; most PCs settle it at the first one.
        private async Task OfferSteamLinkPermissionAsync()
        {
            if (permissionSettled || permissionBusy || !PermissionMayAsk()) return;
            permissionBusy = true;
            try
            {
                Dictionary<string, object> found = await Task.Run(delegate { return CompanionState.Run(appFolder, "firewall_offer.py", "--action check", usbPreferred, 180000); });
                string state = PermissionState(found);
                if (state == "blocked")
                {
                    permissionSettled = true;
                    object sentence;
                    string text = found.TryGetValue("reason", out sentence) ? sentence as string : null;
                    AppendLog("Steam Link permission: a Windows Firewall rule blocks SteamVR", true);
                    if (!String.IsNullOrEmpty(text) && session == null && !IsDisposed) detail.Text = text;
                    return;
                }
                if (state != "offer") { permissionSettled = state == "no" || ++permissionTries >= PermissionTries; return; }
                if (!PermissionMayAsk()) return;            // something started meanwhile: a later reading asks
                permissionSettled = true;
                bool allow = permissionAgreed;
                if (!allow)
                {
                    settingsDialogsOpen++;
                    try { allow = permissionQuestion(this) == DialogResult.Yes; }
                    finally { settingsDialogsOpen--; }
                }
                if (!allow)
                {
                    await Task.Run(delegate { return CompanionState.Run(appFolder, "firewall_offer.py", "--action later", usbPreferred, 60000); });
                    AppendLog("Steam Link permission: not now", false);
                    return;
                }
                await AllowSteamLinkAsync();
            }
            catch (Exception error)
            {
                permissionSettled = permissionSettled || ++permissionTries >= PermissionTries;
                AppendLog("Steam Link permission: " + error.Message, true);
            }
            finally { permissionBusy = false; }
        }

        private async Task AllowSteamLinkAsync()
        {
            // Something started behind the box: the yes is kept, and a later reading does it without asking again.
            permissionAgreed = !IsIdleForTrackingFix();
            if (permissionAgreed) { permissionSettled = false; return; }
            powerReapplyBusy = true;                         // no session starts while Windows' question waits
            SyncPanelsOffGuard();
            SetActive(false);
            string[] before = { statusBadge.Text, status.Text, detail.Text };
            statusBadge.Text = "SETTING UP"; status.Text = PermissionWorking; detail.Text = PermissionWorkingDetail;
            string said = PermissionFailed;
            try
            {
                Dictionary<string, object> done = await Task.Run(delegate { return CompanionState.Run(appFolder, "firewall_offer.py", "--action allow", usbPreferred, 300000); });
                string state = PermissionState(done);
                said = state == "made" ? PermissionMade : state == "declined" ? PermissionDeclined : state == "nothing to do" ? before[1] : PermissionFailed;
                AppendLog("Steam Link permission: " + state, said == PermissionFailed);
            }
            finally
            {
                powerReapplyBusy = false;
                SyncPanelsOffGuard();
                if (!IsDisposed && !Disposing)
                {
                    SetActive(session != null);
                    if (session == null) { statusBadge.Text = before[0]; status.Text = said; detail.Text = said == before[1] ? before[2] : ""; }
                }
            }
        }

        /// <summary>The state firewall_offer.py answered, or "failed" when it did not give one.</summary>
        internal static string PermissionState(Dictionary<string, object> result)
        {
            object state;
            return result != null && result.TryGetValue("state", out state) && state is string ? (string)state : "failed";
        }
    }
}
