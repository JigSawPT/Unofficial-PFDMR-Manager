// Manager > Save logs for a problem report: one ZIP with the last days' logs and the personal details taken out
// (StandaloneControl/support_log.py). Nothing is sent: the
// person chooses where the file goes, sees it in its folder and decides who gets it.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class SupportLog
    {
        internal const string Title = "Save logs for a problem report";
        internal const string MenuText = "Save logs for a problem report…";
        internal const string Script = "support_log.py";
        internal const int TimeoutMs = 120000;

        internal static string DefaultName(DateTime now)
        {
            return "PFDM-Manager-logs-" + now.ToString("yyyyMMdd-HHmm", CultureInfo.InvariantCulture) + ".zip";
        }

        internal static string Said(Dictionary<string, object> result)
        {
            object value;
            string file = result.TryGetValue("file", out value) ? Convert.ToString(value) : "";
            return "Saved: " + file + Environment.NewLine + Environment.NewLine +
                "Taken out: the headset's serial number, network addresses, the Wi-Fi name, your Windows user name and the names of your headset apps. " +
                "Pictures and what you typed are never included." + Environment.NewLine + Environment.NewLine +
                "Look through it before you send it. Nothing was sent.";
        }

        internal static async Task SaveAsync(Form owner, string appFolder, ToolStripMenuItem item)
        {
            string target;
            using (SaveFileDialog picker = new SaveFileDialog {
                Title = Language.Show(Title), Filter = "ZIP file (*.zip)|*.zip", DefaultExt = "zip", AddExtension = true, OverwritePrompt = true,
                FileName = DefaultName(DateTime.Now), InitialDirectory = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory) })
            {
                if (picker.ShowDialog(owner) != DialogResult.OK) return;
                target = picker.FileName;
            }
            item.Enabled = false;
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate {
                    return CompanionState.Run(appFolder, Script, "--out " + LauncherForm.Quote(target), false, TimeoutMs); });
                if (owner.IsDisposed) return;
                MessageBox.Show(owner, Said(result), Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
                // The folder opens with the file selected, ready to look at or to drag into a report.
                Process.Start(new ProcessStartInfo("explorer.exe", "/select," + LauncherForm.Quote(target)) { UseShellExecute = false }).Dispose();
            }
            catch (Exception error)
            {
                if (!owner.IsDisposed) MessageBox.Show(owner, "The logs were not saved. " + error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            finally { if (!item.IsDisposed) item.Enabled = true; }
        }
    }
}
