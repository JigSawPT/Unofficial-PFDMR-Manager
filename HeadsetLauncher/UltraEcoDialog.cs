// Ultra eco works best with economy rendering, Home at 72 Hz and Immersion Adjustment at the maximum (the chosen environment instead of the room); Eco offers
// the background only (ticked in Ultra eco, unticked in Eco). Each restarts something, so the
// user is asked first: each setting that is not economical yet gets a box, and the button says what will restart.
// Default asks the other way round: what a mode changed here is remembered (ModeChanges), and going
// back to Default offers to put it back, ticked. Without that, Default left economy rendering, 72 Hz and the environment.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class UltraEcoDialog : PFDMHeadset.Shown.Form
    {
        internal const string OnlyLimits = "Only the processor and graphics limits are applied. Nothing restarts.";
        internal const string BackOnlyLimits = "Only the processor and graphics limits go back. Nothing restarts.";
        internal const string BackHeadsetRestarts = "The headset restarts and whatever is open on it closes. It takes about 2 minutes.";
        internal const string BackIntro = "Default gives the processor and graphics their full speed back. A power mode also changed these settings on this headset; untick what you want to keep as it is now:";
        internal const string HomeRestarts = "Home restarts. Leave Home in front and close other apps on the headset first.";
        internal const string HeadsetRestarts = "The headset restarts and whatever is open on it closes. It takes about 2 minutes; the limits are applied when it is back.";

        private readonly CheckBox rendering = new CheckBox { Name = "ultraRendering", AutoSize = true, Checked = true, Margin = new Padding(0, 4, 0, 4) };
        private readonly CheckBox frequency = new CheckBox { Name = "ultraFrequency", AutoSize = true, Checked = true, Margin = new Padding(0, 4, 0, 4) };
        private readonly CheckBox immersion = new CheckBox { Name = "ultraImmersion", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0, 4, 0, 4) };
        private readonly Label consequence = new Label { Name = "ultraConsequence", AutoSize = false, Dock = DockStyle.Fill };
        private readonly Button apply = new Button { Name = "ultraApply", DialogResult = DialogResult.OK, Size = new Size(250, 38), Margin = new Padding(8, 4, 0, 0) };
        private readonly Button cancel = new Button { Name = "ultraCancel", Text = "Cancel", DialogResult = DialogResult.Cancel, Size = new Size(110, 38), Margin = new Padding(8, 4, 0, 0) };

        private readonly bool offerRendering, offerFrequency, offerImmersion, back;

        /// <summary>What the user left ticked; a setting that was not offered is never changed.</summary>
        internal bool Rendering { get { return offerRendering && rendering.Checked; } }
        internal bool Frequency { get { return offerFrequency && frequency.Checked; } }
        internal bool Immersion { get { return offerImmersion && immersion.Checked; } }

        internal UltraEcoDialog(bool renderingNeeded, bool frequencyNeeded) : this("Ultra eco", renderingNeeded, frequencyNeeded, false) { }

        // Sample values for the interface preview and inventory: the 4K headset of the test bench at 80 Hz, room visible.
        internal UltraEcoDialog(string modeName, bool renderingNeeded, bool frequencyNeeded, bool immersionNeeded)
            : this(modeName, renderingNeeded, frequencyNeeded, immersionNeeded,
                   modeName == "Eco" ? 1920000 : 1382400, 350000000, "4K", 80, 0) { }

        /// <summary>Eco offers only Immersion Adjustment, unticked; Ultra eco offers all three, ticked. Every line says
        /// the exact value that will be set and the one on the headset now.</summary>
        internal UltraEcoDialog(string modeName, bool renderingNeeded, bool frequencyNeeded, bool immersionNeeded,
                                long cpuMaxKhz, long gpuMaxHz, string renderingNow, int? homeHzNow, int? immersionNow)
            : this(modeName, renderingNeeded, frequencyNeeded, immersionNeeded, Intro(modeName, cpuMaxKhz, gpuMaxHz),
                   "Rendering: Eco, 2880 × 2664 per eye" + Now(renderingNow) + ". Restarts the headset.",
                   "Home refresh rate: 72 Hz" + Now(homeHzNow.HasValue ? homeHzNow.Value + " Hz" : null) + ". Restarts Home.",
                   "Immersion Adjustment: maximum, your environment replaces the room" + Now(ImmersionWords(immersionNow)) + ".",
                   modeName != "Eco", false) { }

        /// <summary>Default: offers to put back what a power mode changed on this headset, every box ticked.</summary>
        internal UltraEcoDialog(ModeChanges changed)
            : this("Default", changed.Rendering != null, changed.HomeHz.HasValue, changed.Immersion.HasValue, BackIntro,
                   "Rendering: " + changed.Rendering + " (now Eco, 2880 × 2664 per eye). Restarts the headset.",
                   "Home refresh rate: " + changed.HomeHz + " Hz (now 72 Hz). Restarts Home.",
                   "Immersion Adjustment: " + ImmersionWords(changed.Immersion) + " (now the environment).", true, true) { }

        private UltraEcoDialog(string modeName, bool renderingNeeded, bool frequencyNeeded, bool immersionNeeded, string introText,
                               string renderingText, string frequencyText, string immersionText, bool immersionTicked, bool putBack)
        {
            back = putBack;
            if (back) { rendering.Name = "defaultRendering"; frequency.Name = "defaultFrequency"; immersion.Name = "defaultImmersion"; }
            Text = modeName;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(740, 344);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);

            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 6, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int height in new int[] { 66, renderingNeeded ? 34 : 0, frequencyNeeded ? 34 : 0, immersionNeeded ? 50 : 0 }) table.RowStyles.Add(new RowStyle(SizeType.Absolute, height));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(table);
            Label intro = new Label { Text = introText, Dock = DockStyle.Fill, ForeColor = Theme.Muted };
            rendering.Text = renderingText;
            frequency.Text = frequencyText;
            immersion.Text = immersionText;
            table.Controls.Add(intro, 0, 0);
            offerRendering = renderingNeeded; offerFrequency = frequencyNeeded; offerImmersion = immersionNeeded;
            rendering.Visible = renderingNeeded; frequency.Visible = frequencyNeeded; immersion.Visible = immersionNeeded;
            immersion.Checked = immersionTicked;
            table.Controls.Add(rendering, 0, 1);
            table.Controls.Add(frequency, 0, 2);
            table.Controls.Add(immersion, 0, 3);
            table.Controls.Add(consequence, 0, 4);
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(cancel); buttons.Controls.Add(apply);
            table.Controls.Add(buttons, 0, 5);
            rendering.CheckedChanged += delegate { Describe(); };
            frequency.CheckedChanged += delegate { Describe(); };
            immersion.CheckedChanged += delegate { Describe(); };
            AcceptButton = apply; CancelButton = cancel;
            Theme.Apply(this, apply);
            HoverHelp.Apply(this);
            Describe();
        }

        internal static string Intro(string modeName, long cpuMaxKhz, long gpuMaxHz)
        {
            string limits = modeName + " sets the processor maximum to " + (cpuMaxKhz / 1000000.0).ToString("0.00", System.Globalization.CultureInfo.InvariantCulture) +
                " GHz and the graphics maximum to " + (gpuMaxHz / 1000000) + " MHz";
            return modeName == "Eco"
                ? limits + ", for PC VR. Tick the box to change this too:"
                : limits + ", for 2D apps and light video. It saves the most with these too; untick what you do not want changed:";
        }

        private static string Now(string value) { return String.IsNullOrEmpty(value) ? "" : " (now " + value + ")"; }

        internal static string ImmersionWords(int? level)
        {
            if (!level.HasValue) return null;
            return level.Value == 0 ? "the room" : level.Value == 1 ? "the room and the environment mixed" : "the environment";
        }

        private void Describe()
        {
            // Immersion Adjustment is set live through Home's own control: it restarts nothing.
            apply.Text = ButtonText(Rendering, Frequency);
            consequence.Text = back ? BackConsequence(Rendering, Frequency) : Consequence(Rendering, Frequency);
        }

        internal static string BackConsequence(bool rendering, bool frequency)
        {
            return rendering ? BackHeadsetRestarts : frequency ? HomeRestarts : BackOnlyLimits;
        }

        internal static string ButtonText(bool rendering, bool frequency)
        {
            return rendering ? "Apply and restart headset" : frequency ? "Apply and restart Home" : "Apply";
        }

        internal static string Consequence(bool rendering, bool frequency)
        {
            return rendering ? HeadsetRestarts : frequency ? HomeRestarts : OnlyLimits;
        }
    }

    /// <summary>What a power mode changed on this headset besides the two limits, so that Default can offer to put it
    /// back. Only a change the Manager made itself is kept, with the value from before; a setting the person changed
    /// by hand since then is theirs and is no longer offered.</summary>
    internal sealed class ModeChanges
    {
        internal string Rendering;   // "4K" when a mode switched 4K rendering to economy rendering
        internal int? HomeHz;        // 80 or 90: the rate Home had when a mode switched it to 72 Hz
        internal int? Immersion;     // 0 or 1 when a mode set Immersion Adjustment to the maximum

        internal bool Empty { get { return Rendering == null && !HomeHz.HasValue && !Immersion.HasValue; } }

        internal void NoteRendering(string before) { if (before == "4K") Rendering = before; }
        internal void NoteHomeHz(int? before) { if (before == 80 || before == 90) HomeHz = before; }
        internal void NoteImmersion(int? before) { if (before == 0 || before == 1) Immersion = before; }

        /// <summary>The part that is still as the mode left it (economy rendering, 72 Hz, the maximum). A value that
        /// could not be read counts as changed: nothing is offered on a guess.</summary>
        internal ModeChanges Still(string renderingNow, int? homeHzNow, int? immersionNow)
        {
            return new ModeChanges {
                Rendering = renderingNow == "Eco" ? Rendering : null,
                HomeHz = homeHzNow == 72 ? HomeHz : null,
                Immersion = immersionNow == 2 ? Immersion : null };
        }

        /// <summary>The record to keep after a reading: an entry goes only when the setting was read and is no longer
        /// as the mode left it. A setting that could not be read this time keeps its entry for the next time.</summary>
        internal ModeChanges Kept(string renderingNow, int? homeHzNow, int? immersionNow)
        {
            return new ModeChanges {
                Rendering = renderingNow == null || renderingNow == "Eco" ? Rendering : null,
                HomeHz = !homeHzNow.HasValue || homeHzNow == 72 ? HomeHz : null,
                Immersion = !immersionNow.HasValue || immersionNow == 2 ? Immersion : null };
        }

        private static string File_(string stateFolder) { return Path.Combine(stateFolder, "power-mode-changes.json"); }

        /// <summary>The record kept for this headset; empty when there is none or it belongs to another headset.</summary>
        internal static ModeChanges Load(string stateFolder, string serial)
        {
            ModeChanges found = new ModeChanges();
            try
            {
                string path = File_(stateFolder);
                if (!File.Exists(path)) return found;
                System.Collections.Generic.Dictionary<string, object> values =
                    new JavaScriptSerializer().Deserialize<System.Collections.Generic.Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object value;
                if (values == null || !values.TryGetValue("serial", out value) || Convert.ToString(value) != (serial ?? "")) return found;
                if (values.TryGetValue("rendering", out value) && value != null) found.NoteRendering(Convert.ToString(value));
                if (values.TryGetValue("home_hz", out value) && value != null) found.NoteHomeHz(Convert.ToInt32(value));
                if (values.TryGetValue("immersion", out value) && value != null) found.NoteImmersion(Convert.ToInt32(value));
            }
            catch (Exception) { return new ModeChanges(); }
            return found;
        }

        /// <summary>Writes the record, or removes the file when nothing is left to put back. Never stops a power mode.</summary>
        internal void Save(string stateFolder, string serial)
        {
            try
            {
                string path = File_(stateFolder);
                if (Empty) { if (File.Exists(path)) File.Delete(path); return; }
                Directory.CreateDirectory(stateFolder);
                System.Collections.Generic.Dictionary<string, object> values = new System.Collections.Generic.Dictionary<string, object>();
                values["serial"] = serial ?? "";
                if (Rendering != null) values["rendering"] = Rendering;
                if (HomeHz.HasValue) values["home_hz"] = HomeHz.Value;
                if (Immersion.HasValue) values["immersion"] = Immersion.Value;
                File.WriteAllText(path, new JavaScriptSerializer().Serialize(values), new UTF8Encoding(false));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        internal static bool SelfCheck()
        {
            string folder = Path.Combine(Path.GetTempPath(), "pfdm-mode-changes-" + Guid.NewGuid().ToString("N"));
            try
            {
                ModeChanges made = new ModeChanges();
                made.NoteRendering("4K"); made.NoteHomeHz(80); made.NoteImmersion(0);
                ModeChanges nothing = new ModeChanges();
                nothing.NoteRendering("Eco"); nothing.NoteHomeHz(72); nothing.NoteHomeHz(null); nothing.NoteImmersion(2); nothing.NoteImmersion(null);
                ModeChanges ninety = new ModeChanges(); ninety.NoteHomeHz(90);
                ModeChanges unreadKept = made.Kept(null, null, null), changedKept = made.Kept("4K", 80, 0);
                made.Save(folder, "A1");
                ModeChanges read = Load(folder, "A1");
                ModeChanges other = Load(folder, "B2");
                ModeChanges byHand = read.Still("4K", 72, 0);          // rendering and immersion changed by hand since
                ModeChanges unread = read.Still(null, null, null);
                bool ok = !made.Empty && nothing.Empty && ninety.HomeHz == 90 && unreadKept.Rendering == "4K" && unreadKept.HomeHz == 80 &&
                    unreadKept.Immersion == 0 && changedKept.Empty && read.Rendering == "4K" && read.HomeHz == 80 && read.Immersion == 0 && other.Empty &&
                    byHand.Rendering == null && byHand.HomeHz == 80 && !byHand.Immersion.HasValue && unread.Empty &&
                    read.Still("Eco", 72, 2).Rendering == "4K" && read.Still("Eco", 72, 2).Immersion == 0;
                new ModeChanges().Save(folder, "A1");
                ok = ok && !File.Exists(File_(folder)) && Load(folder, "A1").Empty;
                ok = ok && UltraEcoDialog.BackConsequence(true, true) == UltraEcoDialog.BackHeadsetRestarts &&
                    UltraEcoDialog.BackConsequence(false, true) == UltraEcoDialog.HomeRestarts &&
                    UltraEcoDialog.BackConsequence(false, false) == UltraEcoDialog.BackOnlyLimits &&
                    UltraEcoDialog.Intro("Eco", 1920000, 350000000).Contains(", for PC VR. ");
                return ok;
            }
            catch (Exception) { return false; }
            finally { try { if (Directory.Exists(folder)) Directory.Delete(folder, true); } catch (Exception) { } }
        }
    }

    /// <summary>The two settings a power mode can change first, through the same helpers as Headset rendering and Home refresh rate.</summary>
    internal static class UltraEcoSteps
    {
        /// <summary>Switches to economy rendering; the helper restarts the headset and waits for it. Throws with the sentence to show.</summary>
        internal static void Rendering(string toolsFolder, string mode, string stateFolder) { Rendering(toolsFolder, mode, stateFolder, "Eco"); }

        /// <summary>Switches the rendering ("Eco" or "4K"); the helper restarts the headset and waits for it.</summary>
        internal static void Rendering(string toolsFolder, string mode, string stateFolder, string renderMode)
        {
            string words = renderMode == "Eco" ? "economy rendering" : "4K rendering";
            string helper = Path.Combine(toolsFolder, "HeadsetPower.ps1");
            if (!File.Exists(helper)) throw new FileNotFoundException("The headset rendering helper is missing.", helper);
            // The helper owns the restart and reconnection sequence, so it is never stopped from here.
            string output = Run(helper, RenderSettings.BuildHelperArguments(helper, mode, "Apply", renderMode), 0, stateFolder, "render");
            RenderModeReply reply = RenderModeReply.Parse(output);
            if (!reply.Success) throw new InvalidOperationException(reply.Message ?? (renderMode == "Eco" ? "Economy rendering" : "4K rendering") + " could not be set.");
            if (reply.Rebooted && !reply.Reconnected) throw new InvalidOperationException("The headset restarted and has not connected again yet. Apply the power mode again when it is back.");
            if (reply.EffectiveMode != renderMode) throw new InvalidOperationException("The headset did not confirm " + words + ".");
        }

        /// <summary>Sets Home to 72 Hz; the helper restarts Home. Throws with the sentence to show.</summary>
        internal static void Frequency(string toolsFolder, string mode, string stateFolder) { Frequency(toolsFolder, mode, stateFolder, 72); }

        /// <summary>Sets Home to 72 or 80 Hz; the helper restarts Home. Throws with the sentence to show.</summary>
        internal static void Frequency(string toolsFolder, string mode, string stateFolder, int hz)
        {
            string helper = Path.Combine(toolsFolder, "HeadsetFrequency.ps1");
            if (!File.Exists(helper)) throw new FileNotFoundException("The Home refresh rate helper is missing.", helper);
            string output = Run(helper, FrequencySettings.BuildHelperArguments(helper, mode, "Apply", hz, hz == 90), 240000, stateFolder, "frequency");
            FrequencyModeReply reply = FrequencyModeReply.Parse(output);
            if (!reply.Success) throw new InvalidOperationException(reply.Message ?? "Home could not be set to " + hz + " Hz.");
            if (!reply.HomeHz.HasValue || Math.Abs(reply.HomeHz.Value - hz) >= 0.01) throw new InvalidOperationException("Home did not confirm " + hz + " Hz.");
        }

        private static string Run(string helper, string arguments, int timeoutMilliseconds, string stateFolder, string prefix)
        {
            ProcessStartInfo info = new ProcessStartInfo {
                FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = arguments, WorkingDirectory = Path.GetDirectoryName(helper),
                UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            string stdout = "", stderr = "";
            int exitCode = -1;
            bool timedOut = false;
            using (Process process = new Process { StartInfo = info })
            {
                if (!process.Start()) throw new InvalidOperationException("Could not start the headset helper.");
                Task<string> output = process.StandardOutput.ReadToEndAsync();
                Task<string> errors = process.StandardError.ReadToEndAsync();
                if (timeoutMilliseconds <= 0) process.WaitForExit();
                else if (!process.WaitForExit(timeoutMilliseconds))
                {
                    timedOut = true;
                    try { process.Kill(); } catch (InvalidOperationException) { }
                    process.WaitForExit(5000);
                }
                Task.WaitAll(new Task[] { output, errors }, 5000);
                if (output.Status == TaskStatus.RanToCompletion) stdout = output.Result;
                if (errors.Status == TaskStatus.RanToCompletion) stderr = errors.Result;
                if (process.HasExited) exitCode = process.ExitCode;
            }
            try
            {
                Directory.CreateDirectory(stateFolder);
                string log = Path.Combine(stateFolder, prefix + "-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + "-" + Guid.NewGuid().ToString("N") + ".log");
                File.WriteAllText(log, "Action: Apply (power mode)\r\nExit code: " + exitCode + "\r\nTimed out: " + timedOut + "\r\nJSON:\r\n" + stdout + "\r\nErrors:\r\n" + stderr, new UTF8Encoding(true));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            if (timedOut) throw new TimeoutException("The helper took more than 4 minutes and was stopped.");
            if (String.IsNullOrWhiteSpace(stdout))
                throw new InvalidOperationException(String.IsNullOrWhiteSpace(stderr) ? "The helper returned no output." : stderr.Trim());
            return stdout;
        }
    }
}
