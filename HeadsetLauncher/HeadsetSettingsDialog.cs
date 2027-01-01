// Unified Headset settings window with five themed tabs:
//   0 · General & Sessions   (headset_options.py, session_options.py)
//   1 · Display & Refresh    (HeadsetPower.ps1, HeadsetFrequency.ps1, advanced_cli.py Home appearance)
//   2 · Power & Performance  (energy_profile.py, power_reapply.py, advanced_cli.py CPU/GPU + profiles)
//   3 · Wi-Fi & Diagnostics  (advanced_cli.py state, read-home, Wi-Fi, connection test, picture on PC)
//   4 · Headset Care         (headset_care.py: anti-fog warm-up, overnight always-on)
// Uses the Manager's dark theme (Theme.Window dark title bar, Theme.Apply, rounded cards, warm accent gradient)
// and locks tab switching + closing while any headset operation is active.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class HeadsetSettingsDialog : PFDMHeadset.Shown.Form
    {
        [DllImport("user32.dll")] private static extern bool HideCaret(IntPtr hWnd);

        private static readonly int[] OffValues = { 15000, 30000, 60000, 120000, 300000, 600000 };
        private static readonly string[] OffLabels = { "15 seconds", "30 seconds", "1 minute", "2 minutes", "5 minutes", "10 minutes" };
        private static readonly int[] ShutdownValues = { 1800, 3600, 7200, 21600, 43200, 86400, -1 };
        private static readonly string[] ShutdownLabels = { "30 minutes", "1 hour", "2 hours", "6 hours (default)", "12 hours", "24 hours", "Never" };
        private static readonly string[] EnergyProfiles = { "default", "eco", "ultra_eco" };
        private static readonly string[] EnergyLabels = { "Default · no limits", "Eco", "Ultra eco" };
        private static readonly string[] EnergyNames = { "Default", "Eco", "Ultra eco" };
        private static readonly int[] CpuSteps = { 691200, 960000, 1094400, 1228800, 1382400, 1516800, 1651200, 1920000, 2054400, 2208000, 2361600 };
        private static readonly int[] GpuSteps = { 285000000, 317000000, 350000000, 421000000, 456000000, 492000000, 545000000, 599000000, 640000000, 690000000, 730000000, 750000000, 788000000 };
        private static readonly string[] WifiModes = { "normal", "session", "session_pcvr", "always" };
        private static readonly string[] QueueModes = { "all", "two", "newest" };
        private static readonly int[] WarmupMinutes = { 2, 3, 5, 8 };
        private static readonly string[] WarmupLabels = { "2 minutes", "3 minutes (recommended)", "5 minutes", "8 minutes" };

        private readonly string folder;
        private readonly string renderHelperPath;
        private readonly string frequencyHelperPath;
        private readonly string connectionMode;
        private readonly string stateFolder;
        private readonly JavaScriptSerializer json = new JavaScriptSerializer();

        // Tab strip & 5 content pages
        private readonly Button[] tabButtons = new Button[5];
        private readonly bool[] tabHover = new bool[5];
        private readonly Panel[] tabPanels = new Panel[5];
        private int activeTab;
        private bool shownOnce;
        private bool generalLoaded, displayLoaded, powerLoaded, advLimitsLoaded;
        private bool generalLoading;
        private bool energyObservedKnown;
        private string energyObservedProfile;

        // Tab 0 · General & Sessions
        private readonly TrackBar brightness = new NumberSlider { Name = "optBrightness", Minimum = 1, Maximum = 255, TickFrequency = 32, SmallChange = 5, LargeChange = 25, AutoSize = false, Height = 34, Dock = DockStyle.Fill };
        private readonly Label brightnessValue = new Label { AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight };
        private readonly Button volumeDown = new Button { Name = "optVolumeDown", Text = "Volume −", Size = new Size(100, 32) };
        private readonly Button volumeUp = new Button { Name = "optVolumeUp", Text = "Volume +", Size = new Size(100, 32) };
        private readonly Label volumeValue = new Label { Name = "optMediaVolume", Text = "Not read", AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight };
        private readonly ComboBox screenOff = new ComboBox { Name = "optScreenOff", DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        private readonly CheckBox carePanelsAlwaysOff = new CheckBox { Name = "carePanelsAlwaysOff", Text = "Turn the screens off sooner on the charger when nobody wears it (experimental)", AutoSize = false, Dock = DockStyle.Fill, Checked = false, Margin = new Padding(0) };
        private readonly ComboBox sleepShutdown = new ComboBox { Name = "optSleepShutdown", DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        private readonly NumericUpDown chargeLimit = new NumericUpDown { Name = "optChargeLimit", Minimum = 50, Maximum = 100, Dock = DockStyle.Top };
        private readonly CheckBox fov = new CheckBox { Text = "Show the field-of-view indicator", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox boundary = new CheckBox { Text = "Safety boundary", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox motion = new CheckBox { Text = "Motion compensation", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox lowLight = new CheckBox { Text = "Low Light Mode (infrared light)", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox keepAuthorised = new CheckBox { Name = "optKeepAuthorised", Text = HeadsetOptions.KeepAllowedText, AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox positionTracking = new CheckBox { Name = "optPositionTracking", Text = "Track headset position outside sessions", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox keepAppsRunning = new CheckBox { Name = "optKeepAppsRunning", Text = "Keep apps running with the headset off", AutoSize = false, Dock = DockStyle.Fill, Checked = true, Margin = new Padding(0) };
        private readonly CheckBox pauseOnTakeOff = new CheckBox { Name = "optPauseOnTakeOff", Text = "Keep apps running when I take the headset off", Checked = true, AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(20, 0, 0, 0) };
        private readonly CheckBox passEyeBlinks = new CheckBox { Name = "optPassEyeBlinks", Text = "Always show my eyes open in apps", Checked = true, AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(20, 0, 0, 0) };
        private readonly CheckBox steadyRestingView = new CheckBox { Name = "optSteadyRestingView", Text = "Keep the view steady while the headset rests", AutoSize = false, Dock = DockStyle.Fill, Checked = true, Margin = new Padding(0, 6, 0, 0) };
        private readonly CheckBox recoverLostTracking = new CheckBox { Name = "optRecoverLostTracking", Text = "Fix lost tracking when a session starts", AutoSize = false, Dock = DockStyle.Fill, Checked = true, Margin = new Padding(0, 6, 0, 0) };
        private readonly Button generalRead = new Button { Text = "Read from headset" };
        private readonly Button generalApply = new Button { Name = "generalApply", Text = "Apply to headset" };
        private readonly Button generalClose = new Button { Text = "Close", DialogResult = DialogResult.Cancel };
        private readonly Label generalStatus = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft, AutoEllipsis = true };

        // Tab 1 · Display & Refresh
        private readonly Label renderObserved = new Label { Text = "Current mode: checking…", AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, Font = Theme.Font(10.5F, FontStyle.Bold) };
        private readonly ComboBox renderModes = new ComboBox { Name = "renderMode", DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill, Enabled = false };
        private readonly Label renderWarning = new Label { AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular) };
        private readonly Marquee renderProgress = new Marquee { Dock = DockStyle.Fill, Visible = false };
        private readonly Label renderResult = new Label { Text = "The current mode will be read directly from the headset.", AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular) };
        private readonly Button renderRefresh = new Button { Name = "renderRefresh", Text = "Refresh status" };
        private readonly Button renderApply = new Button { Text = "Apply and restart", Enabled = false };

        private readonly Label freqObserved = new Label { Text = "Current refresh rate: checking…", AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, Font = Theme.Font(9.5F, FontStyle.Bold) };
        private readonly ListBox freqList = new ListBox { Name = "homeFrequency", IntegralHeight = false, BorderStyle = BorderStyle.FixedSingle, Dock = DockStyle.Top, Font = Theme.Font(10.5F, FontStyle.Regular), Enabled = false };
        private readonly Marquee freqProgress = new Marquee { Dock = DockStyle.Fill, Visible = false };
        private readonly TextBox freqResult = new PFDMHeadset.Shown.NoteBox { Text = "The \"Refresh status\" button reads the headset without waking or restarting it.", Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.None, BorderStyle = BorderStyle.None, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), TabStop = false };
        private readonly Button freqRefresh = new Button { Name = "freqRefresh", Text = "Refresh status" };
        private readonly Button freqApply = new Button { Text = "Apply and restart Home", Enabled = false };

        private readonly TrackBar scale = Slider("advScale", 50, 100);
        private readonly Label scaleValue = Figure();
        private readonly ComboBox immersion = List("advImmersion");
        private readonly Label immersionNote = Note("0 shows your room; higher levels show the headset's chosen environment. Changes live after Apply.");
        private readonly Label displayAdvStatus = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button displayApplyHome = new Button { Name = "displayApplyHome", Text = "Apply Home appearance" };
        private readonly Button displayClose = new Button { Text = "Close", DialogResult = DialogResult.Cancel };

        // Tab 2 · Power & Performance
        private readonly ComboBox energyMode = new ComboBox { Name = "optEnergyMode", DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        private readonly Button energyApply = new Button { Name = "optEnergyApply", Text = "Apply power mode" };
        private readonly Button energyRead = new Button { Name = "optEnergyRead", Text = "Read power mode" };
        // Off by default; ticking it is the request, unticking puts everything back at once.
        private readonly CheckBox extremeSavings = new CheckBox { Name = "optExtremeSavings", Text = ExtremeSavings.OptionText, AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly Label extremeNote = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), TextAlign = ContentAlignment.TopLeft };
        private bool extremeLoading;
        private readonly CheckBox energyReapply = new CheckBox { Name = "optEnergyReapply", Text = PowerReapply.OptionText, AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly Label energyState = new Label { Name = "optEnergyState", Text = "On the headset now: not read yet.", AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft };

        private readonly TrackBar cpu = Slider("advCpu", 0, CpuSteps.Length - 1);
        private readonly TrackBar gpu = Slider("advGpu", 0, GpuSteps.Length - 1);
        private readonly Label cpuValue = Figure();
        private readonly Label gpuValue = Figure();
        private readonly ComboBox cpuLevel = List("advCpuLevel");
        private readonly ComboBox gpuLevel = List("advGpuLevel");
        private readonly Label levelTag = Mark();
        private readonly ComboBox profile = new ComboBox { Name = "advProfile", DropDownStyle = ComboBoxStyle.DropDown, Width = 220, MaxLength = 40 };
        private readonly Button saveProfile = new Button { Text = "Save profile" };
        private readonly Button deleteProfile = new Button { Text = "Delete profile" };
        private readonly Label powerStatus = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button powerReset = new Button { Name = "powerReset", Text = "Reset to defaults" };
        private readonly Button powerApply = new Button { Name = "powerApply", Text = "Apply custom limits" };
        private readonly Button powerClose = new Button { Text = "Close", DialogResult = DialogResult.Cancel };

        // Tab 3 · Wi-Fi & Diagnostics
        private readonly Timer advRefreshTimer = new Timer { Interval = 10000 };
        private readonly Label nowCpu = Value(), nowWifi = Value(), nowPing = Value(), nowImmersion = Value(), nowBattery = Value(), nowTemperature = Value(), nowGpu = Value(), nowEye = Value();
        private readonly Button readHome = new Button { Text = "Read from Home", Size = new Size(150, 28) };
        private readonly RadioButton wifiNormal = new RadioButton { Text = "Normal · the headset decides", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly RadioButton wifiSession = new RadioButton { Text = "Low latency while a session is open", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly RadioButton wifiPcvr = new RadioButton { Text = "Low latency in control and PC VR sessions", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly RadioButton wifiAlways = new RadioButton { Text = "Low latency whenever the Manager is open", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0) };
        private readonly CheckBox pauseBox = new CheckBox { Text = "Pause Dream Box discovery during sessions", AutoSize = false, Dock = DockStyle.Fill, Margin = new Padding(0, 6, 0, 0) };
        private readonly Button testBtn = new Button { Text = "Test the connection", Size = new Size(162, 32) };
        private readonly Marquee testProgress = new Marquee { Visible = false, Height = 12, Dock = DockStyle.Fill, Margin = new Padding(10, 11, 0, 11) };
        private readonly Label testBefore = Value(), testAfter = Value(), testBeforeWorst = Value(), testAfterWorst = Value(), testBeforeDrops = Value(), testAfterDrops = Value();
        private readonly TrackBar bitRate = Slider("advBitRate", 2, 24);
        private readonly Label bitRateValue = Figure();
        private readonly ComboBox queue = List("advQueue");
        private readonly Label wifiStatus = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button wifiReset = new Button { Name = "wifiReset", Text = "Reset to defaults" };
        private readonly Button wifiApply = new Button { Name = "wifiApply", Text = "Apply Wi-Fi & video" };
        private readonly Button wifiClose = new Button { Text = "Close", DialogResult = DialogResult.Cancel };

        // Tab 4 · Headset Care
        private readonly ComboBox careWarmupDuration = new ComboBox { Name = "careWarmupDuration", DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        private readonly CheckBox careWarmupPanels = new CheckBox { Name = "careWarmupPanels", Text = "Also turn OLED panels on (warms faster; off avoids OLED wear)", AutoSize = false, Dock = DockStyle.Fill, Checked = false, Margin = new Padding(0) };
        private readonly Label careWarmupLive = new Label { Name = "careWarmupLive", Text = "Idle \u00b7 OLED panels stay off by default during warm-up.", AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button careWarmupBtn = new Button { Name = "careWarmupBtn", Text = "Start warm-up", Size = new Size(164, 34) };
        private readonly Panel careWarmupProgress = new Panel { Visible = false, Height = 10, Dock = DockStyle.Fill, Margin = new Padding(12, 16, 4, 16), AccessibleRole = AccessibleRole.ProgressBar, AccessibleName = "Warm-up progress" };
        private double careWarmupFraction;

        private readonly CheckBox careAlwaysOn = new CheckBox { Name = "careAlwaysOn", Text = "Keep the headset reachable overnight", AutoSize = false, Dock = DockStyle.Fill, Checked = false, UseMnemonic = false, Margin = new Padding(0) };
        private readonly Label careAlwaysOnState = new Label { Name = "careAlwaysOnState", Text = "Not read yet.", AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), TextAlign = ContentAlignment.MiddleLeft };

        private readonly Label careNowVisor = Value(), careNowSoc = Value(), careNowBattery = Value(), careNowPanels = Value(), careNowSleep = Value(), careNowWifi = Value();
        private readonly Button careRefresh = new Button { Name = "careRefresh", Text = "Refresh care status", Size = new Size(176, 30) };
        private readonly Label careStatus = new Label { UseMnemonic = false, AutoSize = false, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button careApply = new Button { Name = "careApply", Text = "Apply care settings" };
        private readonly Button careClose = new Button { Text = "Close", DialogResult = DialogResult.Cancel };

        // Shared state
        private readonly HashSet<string> tried = new HashSet<string>(StringComparer.Ordinal);
        private Dictionary<string, int> displayedOptions;
        private int screenOffReadback = 60000;
        private int shutdownReadback = 21600;   // what the headset held when the list has no matching entry
        private int trackingReadback = -1;
        private bool optionsKnown, volumeKnown, volumeBusy, reapplyLoading, sessionOptionsLoading, panelsOffLoading;
        private int volumeSteps;
        private int? immersionLevel, immersionBefore;
        private bool renderObservedKnown, renderRestartOwed;
        private int renderObservedIndex = -1;
        private bool freqObservedKnown, freq90Available;
        private int freqSettledHz;
        private bool advLoading, advReading, testing, testCancelRequested;
        private string testStopFile;
        private int? observedImmersion;
        // Set once the person picks an immersion level here; until then the list follows the headset's own level.
        private bool immersionChosen;
        /// <summary>The headset answered and has no level yet: nobody ever chose one on it.</summary>
        private bool immersionUnset;
        private bool immersionReadFailed;
        private bool careRunning, careLoading;
        private string careRunningMode;
        private string careStopFile;
        private bool careSavedPanelsOff, careSavedAlwaysOn, careNeedsAttention;

        // Global operation lock: prevents tab switching or closing while any headset operation is active.
        private bool busy;
        private string busyCloseReason;
        // Reading the headset changes nothing, so it never keeps the window open
        // (with the headset off, the X said "Wait for the headset to answer before closing").
        private bool busyReading;
        private const int ReadLimitSeconds = 30;   // the reader looks for the headset for 18 s of it (headset_options.py READ_WIFI_WAIT_SECONDS)

        internal event Action CareSettingsChanged;
        // A power mode applied and read back from the headset (the main window chooses the mirror that suits it).
        internal event Action<string> PowerModeApplied;

        internal bool IsOperationRunning { get { return busy; } }
        private bool headsetMutating;
        internal bool IsHeadsetMutating { get { return headsetMutating; } }
        internal event Action HeadsetMutatingChanged;
        private void SetHeadsetMutating(bool value)
        {
            if (headsetMutating == value) return;
            headsetMutating = value;
            Action handler = HeadsetMutatingChanged;
            if (handler != null) handler();
        }
        internal string CurrentSerial { get; set; }
        internal string CurrentBoot { get; set; }
        internal string AppliedWifiMode { get; private set; }
        internal int ActiveTabIndex { get { return activeTab; } }

        internal HeadsetSettingsDialog(string appFolder, string connectionMode, string stateFolder, int initialTab = 0)
        {
            folder = appFolder;
            this.connectionMode = connectionMode == "USB" ? "USB" : "WiFi";
            this.stateFolder = String.IsNullOrEmpty(stateFolder) ? Path.Combine(appFolder, "state") : stateFolder;
            string tools = Path.GetFullPath(Path.Combine(appFolder, "..", ".tools"));
            renderHelperPath = Path.Combine(tools, "HeadsetPower.ps1");
            frequencyHelperPath = Path.Combine(tools, "HeadsetFrequency.ps1");

            Text = "Headset settings";
            AutoScaleDimensions = new SizeF(Theme.StartDpi, Theme.StartDpi);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(1120, 624);
            MinimumSize = new Size(960, 560);
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this);
            MaximizeBox = false;
            Theme.Window(this);

            BuildTabStrip();
            tabPanels[0] = BuildGeneralTab();
            tabPanels[1] = BuildDisplayTab();
            tabPanels[2] = BuildPowerTab();
            tabPanels[3] = BuildWifiTab();
            tabPanels[4] = BuildCareTab();

            Panel host = new Panel { Name = "settingsTabHost", Dock = DockStyle.Fill, BackColor = Theme.Page, Margin = new Padding(0), Padding = new Padding(0) };
            for (int i = 0; i < 5; i++)
            {
                tabPanels[i].Dock = DockStyle.Fill;
                tabPanels[i].BackColor = Theme.Page;
                tabPanels[i].Visible = false;
                host.Controls.Add(tabPanels[i]);
            }
            // WinForms docks in reverse order of addition: host first (Fill); add tabBarPanel after Theme.Apply
            // so Theme.Button does not attach button chrome to the custom dark tab strip.
            Controls.Add(host);

            PopulateStaticData();
            WireEvents();

            Theme.Apply(this, generalApply, renderApply, freqApply, displayApplyHome, energyApply, powerApply, wifiApply, careWarmupBtn, careApply);
            Controls.Add(tabBarPanel);
            StyleTabButtons();
            foreach (Label v in new Label[] { cpuValue, gpuValue, scaleValue, bitRateValue, levelTag }) v.ForeColor = Theme.Accent;
            freqResult.BackColor = Theme.Surface;
            freqList.BackColor = Theme.Raised;
            freqList.ForeColor = Theme.Ink;
            freqList.DrawMode = DrawMode.OwnerDrawFixed;
            // OwnerDrawFixed keeps its old row height when accessibility text grows.
            freqList.FontChanged += delegate { FitFreqList(); };
            FitFreqList();
            freqList.DrawItem += delegate(object sender, DrawItemEventArgs e)
            {
                if (e.Index < 0 || e.Index >= freqList.Items.Count) return;
                bool selected = (e.State & DrawItemState.Selected) != 0;
                Color bg = selected ? Theme.Pressed : Theme.Raised;
                Color fg = selected ? Theme.Ink : freqList.Enabled ? Theme.Ink : Theme.Muted;
                using (SolidBrush br = new SolidBrush(bg)) e.Graphics.FillRectangle(br, e.Bounds);
                if (selected)
                {
                    using (Pen pen = new Pen(Theme.Accent)) e.Graphics.DrawRectangle(pen, e.Bounds.X, e.Bounds.Y, Math.Max(0, e.Bounds.Width - 1), Math.Max(0, e.Bounds.Height - 1));
                }
                string text = freqList.GetItemText(freqList.Items[e.Index]);
                TextRenderer.DrawText(e.Graphics, text, e.Font, new Rectangle(e.Bounds.X + 8, e.Bounds.Y, Math.Max(0, e.Bounds.Width - 12), e.Bounds.Height), fg, TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);
            };

            HoverHelp.Apply(this);
            AttachStateTooltip();

            activeTab = Math.Max(0, Math.Min(4, initialTab));
            SelectTab(activeTab);
            UpdateBusyState();

            Load += delegate
            {
                SelectTab(activeTab);
                FitToArea(Screen.FromControl(Owner ?? this).WorkingArea);
            };
            Shown += async delegate
            {
                shownOnce = true;
                await EnsureTabLoadedAsync(activeTab);
            };
            FormClosing += delegate(object sender, FormClosingEventArgs e)
            {
                if (!busy || busyReading) return;
                e.Cancel = true;
                SetActiveTabStatus(busyCloseReason ?? "Wait for the headset operation to finish before closing.");
            };
            Disposed += delegate { advRefreshTimer.Stop(); advRefreshTimer.Dispose(); };
        }

        // Preserve the original cells and spans when switching between two
        // columns and a vertical list. The controls retain their values and events.
        private readonly List<Action<float>> restoreTables = new List<Action<float>>();

        private void StackCards(TableLayoutPanel table, float scale, params int[] heights)
        {
            var cells = new List<(Control Item, TableLayoutPanelCellPosition At, int Across, int Down)>();
            foreach (Control child in table.Controls)
                cells.Add((child, table.GetCellPosition(child), table.GetColumnSpan(child), table.GetRowSpan(child)));
            var columns = new List<ColumnStyle>();
            foreach (ColumnStyle col in table.ColumnStyles) columns.Add(new ColumnStyle(col.SizeType, col.Width));
            var rows = new List<RowStyle>();
            foreach (RowStyle row in table.RowStyles)
                rows.Add(new RowStyle(row.SizeType, row.SizeType == SizeType.Absolute ? row.Height / scale : row.Height));
            table.SuspendLayout();
            table.RowStyles.Clear();
            table.ColumnStyles.Clear();
            table.ColumnCount = 1;
            table.RowCount = cells.Count;
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
            for (int i = 0; i < cells.Count; i++)
            {
                var cell = cells[i];
                table.SetRowSpan(cell.Item, 1);
                table.SetColumnSpan(cell.Item, 1);
                table.SetCellPosition(cell.Item, new TableLayoutPanelCellPosition(0,i));
                table.RowStyles.Add(heights[i] < 0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute, heights[i] * scale));
            }
            table.ResumeLayout(true);
            restoreTables.Add(current => {
                table.SuspendLayout();
                table.RowStyles.Clear();
                table.ColumnStyles.Clear();
                table.ColumnCount = columns.Count;
                table.RowCount = rows.Count;
                foreach (ColumnStyle col in columns) table.ColumnStyles.Add(col);
                foreach (RowStyle row in rows)
                    table.RowStyles.Add(new RowStyle(row.SizeType, row.SizeType == SizeType.Absolute ? row.Height * current : row.Height));
                foreach (var cell in cells)
                {
                    table.SetCellPosition(cell.Item, cell.At);
                    table.SetColumnSpan(cell.Item, cell.Across);
                    table.SetRowSpan(cell.Item, cell.Down);
                }
                table.ResumeLayout(true);
            });
        }

        internal Size FitPage(Size page, int available)
        {
            float scale = Theme.Scale(this);
            bool narrow = page.Width > available;
            if (restoreTables.Count > 0)
            {
                foreach (var restore in restoreTables) restore(scale);
                restoreTables.Clear();
            }
            var tabs = (FlowLayoutPanel)tabBarPanel.Controls[0];
            tabs.WrapContents = narrow;
            tabBarPanel.Height = (int)Math.Round((narrow ? 86 : 46) * scale);
            var profileRow = (FlowLayoutPanel)profile.Parent;
            profileRow.WrapContents = narrow;
            // Keep the charger option readable when the two cards stack.
            var general = (TableLayoutPanel)carePanelsAlwaysOff.Parent;
            general.RowStyles[general.GetRow(carePanelsAlwaysOff)].Height = (float)Math.Round((narrow ? 46 : 26) * scale);
            if (!narrow) return page;
            TableLayoutPanel Grid(int tab) => (TableLayoutPanel)tabPanels[tab].Controls[0];
            StackCards(Grid(0),scale,-1,-1,64,46);
            StackCards(Grid(1),scale,-1,-1,154,64);
            StackCards(Grid(2),scale,-1,-1,136,56,46);
            StackCards(Grid(3),scale,280,280,-1,-1,56,46);
            StackCards(Grid(4),scale,260,264,-1,56,46);
            return new Size(Math.Max((int)Math.Ceiling(550 * scale), available), (int)Math.Ceiling(1260 * scale));
        }

        internal void FitToArea(Rectangle area)
        {
            if (area.Width <= 0 || area.Height <= 0) return;
            MinimumSize = new Size(Math.Min(MinimumSize.Width, area.Width), Math.Min(MinimumSize.Height, area.Height));
            Size = new Size(Math.Min(Width, area.Width), Math.Min(Height, area.Height));
            int x = Math.Max(area.Left, Math.Min(Left, area.Right - Width));
            int y = Math.Max(area.Top, Math.Min(Top, area.Bottom - Height));
            Location = new Point(x, y);
        }

        private Panel tabBarPanel;

        private void BuildTabStrip()
        {
            tabBarPanel = new Panel { Name = "settingsTabBar", Dock = DockStyle.Top, Height = 46, BackColor = Theme.Page, Padding = new Padding(16, 8, 16, 1) };
            tabBarPanel.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (Pen pen = new Pen(Theme.Line, 1F))
                    e.Graphics.DrawLine(pen, 0, tabBarPanel.ClientSize.Height - 1, tabBarPanel.ClientSize.Width, tabBarPanel.ClientSize.Height - 1);
            };
            FlowLayoutPanel flow = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, BackColor = Theme.Page, Margin = new Padding(0), Padding = new Padding(0) };
            string[] names = { "tabGeneral", "tabDisplay", "tabPower", "tabWifi", "tabCare" };
            string[] titles = { "General & Sessions", "Display & Refresh", "Power & Performance", "Wi-Fi & Diagnostics", "Headset Care" };
            int[] widths = { 168, 158, 178, 166, 138 };
            for (int i = 0; i < 5; i++)
            {
                int idx = i;
                Button b = new Button
                {
                    Name = names[i],
                    Text = titles[i],
                    Size = new Size(widths[i], 36),
                    Margin = new Padding(0, 0, 6, 0),
                    FlatStyle = FlatStyle.Flat,
                    UseVisualStyleBackColor = false,
                    UseMnemonic = false,
                    Cursor = Cursors.Hand,
                    BackColor = Theme.Page,
                    ForeColor = Theme.Muted,
                    Font = Theme.Font(10F, FontStyle.Regular)
                };
                b.FlatAppearance.BorderSize = 0;
                b.Click += async delegate
                {
                    if (busy || activeTab == idx) return;
                    SelectTab(idx);
                    if (shownOnce) await EnsureTabLoadedAsync(idx);
                };
                tabButtons[i] = b;
                flow.Controls.Add(b);
            }
            tabBarPanel.Controls.Add(flow);
        }

        private void StyleTabButtons()
        {
            for (int i = 0; i < 5; i++)
            {
                int idx = i;
                Button b = tabButtons[i];
                b.MouseEnter += delegate { tabHover[idx] = true; b.Invalidate(); };
                b.MouseLeave += delegate { tabHover[idx] = false; b.Invalidate(); };
                b.GotFocus += delegate { b.Invalidate(); };
                b.LostFocus += delegate { b.Invalidate(); };
                b.EnabledChanged += delegate { b.Invalidate(); };
                b.Paint += delegate(object sender, PaintEventArgs e) { PaintTabButton(idx, b, e.Graphics); };
            }
        }

        private void PaintTabButton(int idx, Button b, Graphics g)
        {
            float scaleF = Theme.Scale(b);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.Half;
            using (SolidBrush bg = new SolidBrush(Theme.Page)) g.FillRectangle(bg, b.ClientRectangle);

            bool selected = (idx == activeTab);
            RectangleF pill = new RectangleF(0.5F, 1F, b.ClientSize.Width - 1F, b.ClientSize.Height - 2F);
            if (selected)
            {
                using (GraphicsPath path = Theme.Rounded(pill, 7F * scaleF))
                using (SolidBrush fill = new SolidBrush(Theme.Surface))
                    g.FillPath(fill, path);
                float lineH = Math.Max(2F, 2.5F * scaleF);
                RectangleF bar = new RectangleF(10F * scaleF, b.ClientSize.Height - lineH - 1F, b.ClientSize.Width - 20F * scaleF, lineH);
                using (LinearGradientBrush grad = new LinearGradientBrush(new RectangleF(bar.X - 1F, bar.Y, bar.Width + 2F, bar.Height), Theme.AccentStart, Theme.AccentEnd, LinearGradientMode.Horizontal))
                using (GraphicsPath barPath = Theme.Rounded(bar, lineH / 2F))
                    g.FillPath(grad, barPath);
            }
            else if (tabHover[idx] && b.Enabled)
            {
                using (GraphicsPath path = Theme.Rounded(pill, 7F * scaleF))
                using (SolidBrush fill = new SolidBrush(Theme.Raised))
                    g.FillPath(fill, path);
            }

            if (b.Focused && b.Enabled)
            {
                RectangleF ring = new RectangleF(2F, 2F, b.ClientSize.Width - 4F, b.ClientSize.Height - 4F);
                using (GraphicsPath rp = Theme.Rounded(ring, 6F * scaleF))
                using (Pen pen = new Pen(Color.FromArgb(140, Theme.Accent), 1F))
                    g.DrawPath(pen, rp);
            }

            Color fg = !b.Enabled ? (selected ? Theme.Muted : Theme.DisabledText)
                : selected ? Theme.Ink
                : tabHover[idx] ? Theme.Ink : Theme.Muted;
            using (Font f = Theme.Font(10F * Theme.FontScale(b), selected ? FontStyle.Bold : FontStyle.Regular))
            {
                TextRenderer.DrawText(g, b.Text, f, b.ClientRectangle, fg,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
            }
        }

        internal void PrepareTabs()
        {
            // All pages must receive the first DPI transition before their
            // fonts are enlarged. No reads run until Shown or a tab click.
            foreach (Panel panel in tabPanels) panel.Visible = true;
        }

        internal void SelectTab(int index)
        {
            if (index < 0 || index >= 5) return;
            activeTab = index;
            for (int i = 0; i < 5; i++)
            {
                tabPanels[i].Visible = (i == index);
                tabButtons[i].AccessibleDescription = (i == index) ? "Selected tab" : "";
                tabButtons[i].Invalidate();
            }
            CancelButton = index == 0 ? generalClose : index == 1 ? displayClose : index == 2 ? powerClose : index == 3 ? wifiClose : careClose;
            if (shownOnce)
            {
                if (index == 3 && !advRefreshTimer.Enabled) advRefreshTimer.Start();
                else if (index != 3 && advRefreshTimer.Enabled) advRefreshTimer.Stop();
            }
        }

        // ------------------------------------------------------------------
        // Tab 0: General & Sessions
        // ------------------------------------------------------------------
        private Panel BuildGeneralTab()
        {
            Panel page = new Panel { Name = "panelGeneral" };
            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 3, Padding = new Padding(16, 8, 16, 8), Margin = new Padding(0) };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 61F));
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 39F));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            // Two lines: "Could not read the headset: …" was cut on one; a longer one opens in full on click.
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            page.Controls.Add(outer);

            GroupBox headsetCard = new GroupBox { Text = "Headset settings", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(0, 0, 10, 4) };
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 15, Margin = new Padding(0) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 168));
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 68));
            foreach (int h in new int[] { 22, 34, 34, 32, 26, 38, 32, 32, 26, 26, 26, 26, 26, 26 }) table.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            Label intro = new Label { Text = "Settings of the headset itself. Each change is confirmed by reading it back.", Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular) };
            table.Controls.Add(intro, 0, 0); table.SetColumnSpan(intro, 3);
            brightness.Height = 30;
            table.Controls.Add(Caption("Screen brightness"), 0, 1); table.Controls.Add(brightness, 1, 1); table.Controls.Add(brightnessValue, 2, 1);
            FlowLayoutPanel volFlow = new FlowLayoutPanel { Dock = DockStyle.Fill, Margin = new Padding(0), WrapContents = false };
            volumeDown.Height = 30; volumeUp.Height = 30;
            volumeDown.Margin = new Padding(0, 2, 8, 2); volumeUp.Margin = new Padding(0, 2, 0, 2);
            volFlow.Controls.AddRange(new Control[] { volumeDown, volumeUp });
            table.Controls.Add(Caption("Media volume"), 0, 2); table.Controls.Add(volFlow, 1, 2); table.Controls.Add(volumeValue, 2, 2);
            table.Controls.Add(Caption("Screen off after"), 0, 3); table.Controls.Add(screenOff, 1, 3);
            table.Controls.Add(carePanelsAlwaysOff, 0, 4); table.SetColumnSpan(carePanelsAlwaysOff, 3);
            Label panelsOffNote = Note("Saved on this PC: puts the screens off after about 20 s if it wakes up on its charger unworn. Useful if Screen off after is long.");
            panelsOffNote.Margin = new Padding(20, 0, 0, 2);
            table.Controls.Add(panelsOffNote, 0, 5); table.SetColumnSpan(panelsOffNote, 3);
            table.Controls.Add(Caption("Shut down in sleep"), 0, 6); table.Controls.Add(sleepShutdown, 1, 6);
            table.Controls.Add(Caption("Stop charging at (%)"), 0, 7); table.Controls.Add(chargeLimit, 1, 7);
            int r = 8;
            foreach (CheckBox box in new CheckBox[] { fov, boundary, motion, lowLight, keepAuthorised, positionTracking })
            {
                table.Controls.Add(box, 1, r); table.SetColumnSpan(box, 2); r++;
            }
            headsetCard.Controls.Add(table);
            outer.Controls.Add(headsetCard, 0, 0);

            GroupBox sessionsCard = new GroupBox { Text = "During sessions", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(4, 0, 0, 4) };
            TableLayoutPanel sTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 11, Margin = new Padding(0) };
            sTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 38, 28, 36, 26, 28, 28, 34, 36, 30, 40 }) sTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            sTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            sTable.Controls.Add(new Label { Text = "Saved automatically on this PC for every session. The \"Stop session\" button puts the headset back as it was.", Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular) }, 0, 0);
            sTable.Controls.Add(keepAppsRunning, 0, 1);
            sTable.Controls.Add(new Label { Text = "Apps keep playing on a desk instead of pausing when nobody wears the headset.", Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), Margin = new Padding(20, 0, 0, 2) }, 0, 2);
            sTable.Controls.Add(new Label { Text = "When you wear the headset during a session:", Dock = DockStyle.Fill, TextAlign = ContentAlignment.BottomLeft, Margin = new Padding(20, 2, 0, 2) }, 0, 3);
            sTable.Controls.Add(pauseOnTakeOff, 0, 4);
            sTable.Controls.Add(passEyeBlinks, 0, 5);
            sTable.Controls.Add(steadyRestingView, 0, 6);
            sTable.Controls.Add(new Label { Text = "Stops the picture from slowly turning on its own on a desk in a dim or dark room.", Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), Margin = new Padding(20, 0, 0, 2) }, 0, 7);
            sTable.Controls.Add(recoverLostTracking, 0, 8);
            sTable.Controls.Add(new Label { Text = "If the headset shows Lost Tracking when a session starts, the session turns tracking off and on again.", Dock = DockStyle.Fill, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), Margin = new Padding(20, 0, 0, 2) }, 0, 9);
            sessionsCard.Controls.Add(sTable);
            outer.Controls.Add(sessionsCard, 1, 0);

            outer.Controls.Add(generalStatus, 0, 1); outer.SetColumnSpan(generalStatus, 2);
            generalStatus.Click += delegate { if (generalStatus.Text.Length > 0 && TextRenderer.MeasureText(generalStatus.Text, generalStatus.Font).Width > generalStatus.Width * 2 - 40) SessionWarning.Display(this, "Headset settings", generalStatus.Text, null); };
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            generalClose.Size = new Size(106, 38); generalApply.Size = new Size(176, 38); generalRead.Size = new Size(176, 38);
            foreach (Button btn in new Button[] { generalClose, generalApply, generalRead }) { btn.Margin = new Padding(8, 4, 0, 0); buttons.Controls.Add(btn); }
            outer.Controls.Add(buttons, 0, 2); outer.SetColumnSpan(buttons, 2);
            return page;
        }

        // ------------------------------------------------------------------
        // Tab 1: Display & Refresh
        // ------------------------------------------------------------------
        private Panel BuildDisplayTab()
        {
            Panel page = new Panel { Name = "panelDisplay" };
            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 3, Padding = new Padding(16, 10, 16, 10), Margin = new Padding(0) };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 146));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 46));
            page.Controls.Add(outer);

            // Top-Left: Headset rendering
            GroupBox renderCard = new GroupBox { Text = "Headset rendering", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 10), Margin = new Padding(0, 0, 8, 8) };
            TableLayoutPanel rTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7, Margin = new Padding(0) };
            rTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 40, 22, 34, 72, 8, 72, 40 }) rTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            Panel renderBadge = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Raised, Padding = new Padding(10, 6, 10, 6), Margin = new Padding(0, 0, 0, 6) };
            renderBadge.Controls.Add(renderObserved);
            rTable.Controls.Add(renderBadge, 0, 0);
            rTable.Controls.Add(new Label { Text = "Requested mode", Dock = DockStyle.Fill, Font = Theme.Font(9.5F, FontStyle.Bold), TextAlign = ContentAlignment.BottomLeft }, 0, 1);
            renderModes.Margin = new Padding(0, 2, 0, 4);
            rTable.Controls.Add(renderModes, 0, 2);
            renderWarning.Text = RenderSettings.ReducedNote + "\n\n" + RenderSettings.RestartNote;
            rTable.Controls.Add(renderWarning, 0, 3);
            rTable.Controls.Add(renderProgress, 0, 4);
            rTable.Controls.Add(renderResult, 0, 5);
            FlowLayoutPanel rBtns = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            renderApply.Size = new Size(176, 34); renderRefresh.Size = new Size(140, 34);
            renderApply.Margin = new Padding(8, 2, 0, 0); renderRefresh.Margin = new Padding(0, 2, 0, 0);
            rBtns.Controls.Add(renderApply); rBtns.Controls.Add(renderRefresh);
            rTable.Controls.Add(rBtns, 0, 6);
            renderCard.Controls.Add(rTable);
            outer.Controls.Add(renderCard, 0, 0);

            // Top-Right: Home refresh rate
            GroupBox freqCard = new GroupBox { Text = "Home refresh rate", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 10), Margin = new Padding(8, 0, 0, 8) };
            TableLayoutPanel fTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 6, Margin = new Padding(0) };
            fTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 74, 22, 74, 8, 76, 40 }) fTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            Panel freqBadge = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Raised, Padding = new Padding(10, 5, 10, 5), Margin = new Padding(0, 0, 0, 6) };
            freqBadge.Controls.Add(freqObserved);
            fTable.Controls.Add(freqBadge, 0, 0);
            fTable.Controls.Add(new Label { Text = "Requested refresh rate (90 Hz needs Reduced rendering)", Dock = DockStyle.Fill, Font = Theme.Font(9.5F, FontStyle.Bold), TextAlign = ContentAlignment.BottomLeft }, 0, 1);
            freqList.Margin = new Padding(0, 2, 0, 4);
            fTable.Controls.Add(freqList, 0, 2);
            fTable.Controls.Add(freqProgress, 0, 3);
            freqResult.Margin = new Padding(0, 4, 0, 4);
            fTable.Controls.Add(freqResult, 0, 4);
            FlowLayoutPanel fBtns = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            freqApply.Size = new Size(216, 34); freqRefresh.Size = new Size(140, 34);
            freqApply.Margin = new Padding(8, 2, 0, 0); freqRefresh.Margin = new Padding(0, 2, 0, 0);
            fBtns.Controls.Add(freqApply); fBtns.Controls.Add(freqRefresh);
            fTable.Controls.Add(fBtns, 0, 5);
            freqCard.Controls.Add(fTable);
            outer.Controls.Add(freqCard, 1, 0);

            // Bottom span-2: Home appearance (Picture size + Immersion)
            GroupBox homeCard = new GroupBox { Text = "Home appearance", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(0, 0, 0, 4) };
            TableLayoutPanel hTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            hTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            hTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            hTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            TableLayoutPanel scaleTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 2, Margin = new Padding(0, 0, 14, 0) };
            scaleTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 108));
            scaleTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            scaleTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 80));
            scaleTable.RowStyles.Add(new RowStyle(SizeType.Absolute, 40));
            scaleTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            scaleTable.Controls.Add(Caption("Picture size"), 0, 0); scaleTable.Controls.Add(scale, 1, 0); scaleTable.Controls.Add(scaleValue, 2, 0);
            Label scaleNote = Note("A smaller picture asks less of the headset. Text in Home gets softer.");
            scaleTable.Controls.Add(scaleNote, 0, 1); scaleTable.SetColumnSpan(scaleNote, 3);
            hTable.Controls.Add(scaleTable, 0, 0);

            TableLayoutPanel immTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 2, Margin = new Padding(14, 0, 0, 0) };
            immTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 96));
            immTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            immTable.RowStyles.Add(new RowStyle(SizeType.Absolute, 40));
            immTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            immersion.Dock = DockStyle.Fill; immersion.Margin = new Padding(0, 5, 0, 0);
            immTable.Controls.Add(Caption("Immersion"), 0, 0); immTable.Controls.Add(immersion, 1, 0);
            immTable.Controls.Add(immersionNote, 0, 1); immTable.SetColumnSpan(immersionNote, 2);
            hTable.Controls.Add(immTable, 1, 0);
            homeCard.Controls.Add(hTable);
            outer.Controls.Add(homeCard, 0, 1); outer.SetColumnSpan(homeCard, 2);

            // Footer
            TableLayoutPanel footer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            footer.Controls.Add(displayAdvStatus, 0, 0);
            FlowLayoutPanel dBtns = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            displayClose.Size = new Size(106, 38); displayApplyHome.Size = new Size(206, 38);
            displayClose.Margin = new Padding(8, 4, 0, 0); displayApplyHome.Margin = new Padding(8, 4, 0, 0);
            dBtns.Controls.Add(displayClose); dBtns.Controls.Add(displayApplyHome);
            footer.Controls.Add(dBtns, 1, 0);
            outer.Controls.Add(footer, 0, 2); outer.SetColumnSpan(footer, 2);
            return page;
        }

        // ------------------------------------------------------------------
        // Tab 2: Power & Performance
        // ------------------------------------------------------------------
        private Panel BuildPowerTab()
        {
            Panel page = new Panel { Name = "panelPower" };
            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 4, Padding = new Padding(16, 10, 16, 10), Margin = new Padding(0) };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 46F));
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 54F));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 92));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 46));
            page.Controls.Add(outer);

            // Left: Power mode presets
            GroupBox presetCard = new GroupBox { Text = "Power mode presets", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 10), Margin = new Padding(0, 0, 8, 8) };
            TableLayoutPanel pTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 6, Margin = new Padding(0) };
            pTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 54F));
            pTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 46F));
            foreach (int h in new int[] { 40, 74, 30, 52, 42 }) pTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            pTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            energyMode.Margin = new Padding(0, 5, 10, 0);
            energyApply.MinimumSize = energyApply.Size = new Size(182, 36); energyApply.Anchor = AnchorStyles.Left; energyApply.Margin = new Padding(0, 2, 0, 0);
            pTable.Controls.Add(energyMode, 0, 0); pTable.Controls.Add(energyApply, 1, 0);
            Label presetNote = Note("Default: full speed for 3D games on the headset.\nEco: for PC VR streaming.\nUltra eco: lowest limits for 2D apps and light video. Kept until changed or restart.");
            pTable.Controls.Add(presetNote, 0, 1); pTable.SetColumnSpan(presetNote, 2);
            energyReapply.Margin = new Padding(0, 4, 0, 0);
            pTable.Controls.Add(energyReapply, 0, 2); pTable.SetColumnSpan(energyReapply, 2);
            Panel eBadge = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Raised, Padding = new Padding(10, 6, 10, 6), Margin = new Padding(0, 6, 0, 6) };
            eBadge.Controls.Add(energyState);
            pTable.Controls.Add(eBadge, 0, 3); pTable.SetColumnSpan(eBadge, 2);
            energyRead.MinimumSize = energyRead.Size = new Size(172, 34); energyRead.Anchor = AnchorStyles.Left; energyRead.Margin = new Padding(0, 4, 0, 0);
            pTable.Controls.Add(energyRead, 0, 4); pTable.SetColumnSpan(energyRead, 2);
            TableLayoutPanel extremeBox = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Margin = new Padding(0, 4, 0, 0) };
            extremeBox.RowStyles.Add(new RowStyle(SizeType.Absolute, 28)); extremeBox.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            extremeSavings.Margin = new Padding(0, 2, 0, 0);
            extremeBox.Controls.Add(extremeSavings, 0, 0); extremeBox.Controls.Add(extremeNote, 0, 1);
            pTable.Controls.Add(extremeBox, 0, 5); pTable.SetColumnSpan(extremeBox, 2);
            presetCard.Controls.Add(pTable);
            outer.Controls.Add(presetCard, 0, 0);

            // Right: Processor and graphics speed
            GroupBox speedCard = new GroupBox { Text = "Processor and graphics speed", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 10), Margin = new Padding(8, 0, 0, 8) };
            TableLayoutPanel sTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 5, Margin = new Padding(0) };
            sTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 134));
            sTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            sTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 96));
            foreach (int h in new int[] { 46, 46, 42, 60 }) sTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            sTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            sTable.Controls.Add(Caption("CPU maximum"), 0, 0); sTable.Controls.Add(cpu, 1, 0); sTable.Controls.Add(cpuValue, 2, 0);
            sTable.Controls.Add(Caption("GPU maximum"), 0, 1); sTable.Controls.Add(gpu, 1, 1); sTable.Controls.Add(gpuValue, 2, 1);
            TableLayoutPanel levels = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            levels.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50)); levels.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            cpuLevel.Dock = DockStyle.Fill; gpuLevel.Dock = DockStyle.Fill; cpuLevel.Margin = new Padding(0, 6, 8, 0); gpuLevel.Margin = new Padding(0, 6, 0, 0);
            levels.Controls.Add(cpuLevel, 0, 0); levels.Controls.Add(gpuLevel, 1, 0);
            sTable.Controls.Add(Caption("Performance level"), 0, 2); sTable.Controls.Add(levels, 1, 2); sTable.Controls.Add(levelTag, 2, 2);
            Label speedNote = Note("Never above the headset's own maximum: this is not overclocking. Applying custom limits replaces the Power mode preset on the left.");
            sTable.Controls.Add(speedNote, 0, 3); sTable.SetColumnSpan(speedNote, 3);
            speedCard.Controls.Add(sTable);
            outer.Controls.Add(speedCard, 1, 0);

            // Saved profiles bar (span-2)
            GroupBox profCard = new GroupBox { Text = "Saved custom profiles", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(0, 0, 0, 4) };
            FlowLayoutPanel profFlow = new FlowLayoutPanel { Dock = DockStyle.Fill, WrapContents = false, Margin = new Padding(0) };
            Label profLabel = new Label { Text = "Profile", AutoSize = true, Margin = new Padding(0, 10, 10, 0) };
            profile.Margin = new Padding(0, 6, 10, 0);
            saveProfile.Size = new Size(134, 34); saveProfile.Margin = new Padding(0, 3, 8, 0);
            deleteProfile.Size = new Size(142, 34); deleteProfile.Margin = new Padding(0, 3, 14, 0);
            Label profHint = new Label { Text = "Custom values; to send them, press the \"Apply\" button on each tab.", AutoSize = false, Size = new Size(420, 22), TextAlign = ContentAlignment.MiddleLeft, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), Margin = new Padding(0, 8, 0, 0) };
            profFlow.Controls.AddRange(new Control[] { profLabel, profile, saveProfile, deleteProfile, profHint });
            profCard.Controls.Add(profFlow);
            outer.Controls.Add(profCard, 0, 1); outer.SetColumnSpan(profCard, 2);

            outer.Controls.Add(powerStatus, 0, 2); outer.SetColumnSpan(powerStatus, 2);
            FlowLayoutPanel pBtns = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            powerClose.Size = new Size(106, 38); powerApply.Size = new Size(192, 38); powerReset.Size = new Size(166, 38);
            foreach (Button btn in new Button[] { powerClose, powerApply, powerReset }) { btn.Margin = new Padding(8, 4, 0, 0); pBtns.Controls.Add(btn); }
            outer.Controls.Add(pBtns, 0, 3); outer.SetColumnSpan(pBtns, 2);
            return page;
        }

        // ------------------------------------------------------------------
        // Tab 3: Wi-Fi & Diagnostics
        // ------------------------------------------------------------------
        private Panel BuildWifiTab()
        {
            Panel page = new Panel { Name = "panelWifi" };
            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 4, Padding = new Padding(16, 8, 16, 8), Margin = new Padding(0) };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 44F));
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 56F));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 274));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            page.Controls.Add(outer);

            // Top-Left: Headset now
            GroupBox nowCard = new GroupBox { Text = "Headset now", Dock = DockStyle.Fill, Padding = new Padding(14, 18, 14, 6), Margin = new Padding(0, 0, 8, 8) };
            TableLayoutPanel nTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 10, Margin = new Padding(0) };
            nTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 134));
            nTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 20, 20, 20, 20, 20, 20, 20, 20, 20, 34 }) nTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            Label nowNote = Note("Read every 10 s here; GPU and eye with the \"Read from Home\" button.");
            nTable.Controls.Add(nowNote, 0, 0); nTable.SetColumnSpan(nowNote, 2);
            AddPair(nTable, 1, "CPU maximum", nowCpu);
            AddPair(nTable, 2, "Wi-Fi", nowWifi);
            AddPair(nTable, 3, "Ping", nowPing);
            AddPair(nTable, 4, "Home immersion", nowImmersion);
            AddPair(nTable, 5, "Battery", nowBattery);
            AddPair(nTable, 6, "Temperature", nowTemperature);
            AddPair(nTable, 7, "GPU maximum", nowGpu);
            AddPair(nTable, 8, "Picture per eye", nowEye);
            readHome.MinimumSize = readHome.Size;
            readHome.Margin = new Padding(0, 4, 0, 0);
            nTable.Controls.Add(readHome, 0, 9); nTable.SetColumnSpan(readHome, 2);
            nowCard.Controls.Add(nTable);
            outer.Controls.Add(nowCard, 0, 0);

            // Top-Right: Headset Wi-Fi
            GroupBox wifiCard = new GroupBox { Text = "Headset Wi-Fi", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(8, 0, 0, 8) };
            TableLayoutPanel wTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7, Margin = new Padding(0) };
            wTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 44, 28, 28, 28, 28, 34 }) wTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            wTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            Label wNote = Note("The headset's Wi-Fi sleeps between packets to save battery. That makes the picture arrive in bursts and the mouse feel late.");
            wNote.Margin = new Padding(0, 0, 0, 4);
            wTable.Controls.Add(wNote, 0, 0);
            RadioButton[] wifiRadios = new RadioButton[] { wifiNormal, wifiSession, wifiPcvr, wifiAlways };
            for (int i = 0; i < wifiRadios.Length; i++) wTable.Controls.Add(wifiRadios[i], 0, i + 1);
            wTable.Controls.Add(pauseBox, 0, 5);
            wifiCard.Controls.Add(wTable);
            outer.Controls.Add(wifiCard, 1, 0);

            // Bottom-Left: Connection test
            GroupBox testCard = new GroupBox { Text = "Connection test", Dock = DockStyle.Fill, Padding = new Padding(14, 18, 14, 6), Margin = new Padding(0, 0, 8, 4) };
            TableLayoutPanel tTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 6, Margin = new Padding(0) };
            tTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 122));
            tTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            tTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
            foreach (int h in new int[] { 40, 38, 20, 22, 22, 22 }) tTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            Label tNote = Note("Ping and short data drops, as the headset is and with the Wi-Fi choice on the right.");
            tTable.Controls.Add(tNote, 0, 0); tTable.SetColumnSpan(tNote, 3);
            TableLayoutPanel tRow = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            tRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); tRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            testBtn.Margin = new Padding(0, 2, 0, 2);
            tRow.Controls.Add(testBtn, 0, 0); tRow.Controls.Add(testProgress, 1, 0);
            tTable.Controls.Add(tRow, 0, 1); tTable.SetColumnSpan(tRow, 3);
            tTable.Controls.Add(Head("Before"), 1, 2); tTable.Controls.Add(Head("Test"), 2, 2);
            tTable.Controls.Add(Caption("Ping, median"), 0, 3); tTable.Controls.Add(testBefore, 1, 3); tTable.Controls.Add(testAfter, 2, 3);
            tTable.Controls.Add(Caption("Worst 1 in 10"), 0, 4); tTable.Controls.Add(testBeforeWorst, 1, 4); tTable.Controls.Add(testAfterWorst, 2, 4);
            tTable.Controls.Add(Caption("Data drops"), 0, 5); tTable.Controls.Add(testBeforeDrops, 1, 5); tTable.Controls.Add(testAfterDrops, 2, 5);
            testCard.Controls.Add(tTable);
            outer.Controls.Add(testCard, 0, 1);

            // Bottom-Right: Picture on this PC
            GroupBox picCard = new GroupBox { Text = "Picture on this PC", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(8, 0, 0, 4) };
            TableLayoutPanel picTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 3, RowCount = 4, Margin = new Padding(0) };
            picTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 152));
            picTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            picTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 96));
            foreach (int h in new int[] { 42, 38, 52 }) picTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            picTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            picTable.Controls.Add(Caption("Video bit rate"), 0, 0); picTable.Controls.Add(bitRate, 1, 0); picTable.Controls.Add(bitRateValue, 2, 0);
            queue.Dock = DockStyle.Fill; queue.Margin = new Padding(0, 6, 0, 0);
            picTable.Controls.Add(Caption("When pictures pile up"), 0, 1); picTable.Controls.Add(queue, 1, 1); picTable.SetColumnSpan(queue, 2);
            Label picNote = Note("Every picture: smoother, later. Two newest (default): balanced. Only the newest: soonest, may skip. Used by the next session you start.");
            picTable.Controls.Add(picNote, 0, 2); picTable.SetColumnSpan(picNote, 3);
            picCard.Controls.Add(picTable);
            outer.Controls.Add(picCard, 1, 1);

            outer.Controls.Add(wifiStatus, 0, 2); outer.SetColumnSpan(wifiStatus, 2);
            FlowLayoutPanel wBtns = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            wifiClose.Size = new Size(106, 36); wifiApply.Size = new Size(192, 36); wifiReset.Size = new Size(166, 36);
            foreach (Button btn in new Button[] { wifiClose, wifiApply, wifiReset }) { btn.Margin = new Padding(8, 4, 0, 0); wBtns.Controls.Add(btn); }
            outer.Controls.Add(wBtns, 0, 3); outer.SetColumnSpan(wBtns, 2);
            return page;
        }

        // ------------------------------------------------------------------
        // Tab 4: Headset Care (Anti-fog warm-up, Always-On)
        // ------------------------------------------------------------------
        private Panel BuildCareTab()
        {
            Panel page = new Panel { Name = "panelCare" };
            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 4, Padding = new Padding(16, 8, 16, 8), Margin = new Padding(0) };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50F));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 246));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 28));
            outer.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            page.Controls.Add(outer);

            // Top-Left: Anti-fog warm-up
            GroupBox warmCard = new GroupBox { Text = "Anti-fog warm-up", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(0, 0, 8, 8) };
            TableLayoutPanel wTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 5, Margin = new Padding(0) };
            wTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 96));
            wTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 52, 34, 30, 24, 42 }) wTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            Label warmNote = Note("Warms the front visor by 8 to 17 \u00b0C in 2 to 3 minutes with the screens off. It stops by itself if you put the headset on.");
            wTable.Controls.Add(warmNote, 0, 0); wTable.SetColumnSpan(warmNote, 2);
            careWarmupDuration.Margin = new Padding(0, 3, 0, 3);
            wTable.Controls.Add(Caption("Duration"), 0, 1); wTable.Controls.Add(careWarmupDuration, 1, 1);
            careWarmupPanels.Margin = new Padding(0, 4, 0, 0);
            wTable.Controls.Add(careWarmupPanels, 0, 2); wTable.SetColumnSpan(careWarmupPanels, 2);
            wTable.Controls.Add(careWarmupLive, 0, 3); wTable.SetColumnSpan(careWarmupLive, 2);
            TableLayoutPanel warmRow = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Margin = new Padding(0) };
            warmRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); warmRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            careWarmupBtn.Margin = new Padding(0, 4, 0, 2);
            careWarmupProgress.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.PixelOffsetMode = PixelOffsetMode.Half;
                using (SolidBrush bg = new SolidBrush(Theme.Surface)) g.FillRectangle(bg, careWarmupProgress.ClientRectangle);
                RectangleF track = new RectangleF(0.5F, 0.5F, Math.Max(4F, careWarmupProgress.ClientSize.Width - 1F), Math.Max(4F, careWarmupProgress.ClientSize.Height - 1F));
                float r = track.Height / 2F;
                using (GraphicsPath tp = Theme.Rounded(track, r))
                using (SolidBrush tb = new SolidBrush(Theme.Raised))
                    g.FillPath(tb, tp);
                float fillW = Math.Max(track.Height, (float)(track.Width * Math.Max(0.06, Math.Min(1.0, careWarmupFraction))));
                RectangleF fill = new RectangleF(track.X, track.Y, Math.Min(track.Width, fillW), track.Height);
                using (GraphicsPath fp = Theme.Rounded(fill, r))
                using (LinearGradientBrush gb = new LinearGradientBrush(new RectangleF(fill.X - 1F, fill.Y, fill.Width + 2F, fill.Height), Theme.AccentStart, Theme.AccentEnd, LinearGradientMode.Horizontal))
                    g.FillPath(gb, fp);
            };
            warmRow.Controls.Add(careWarmupBtn, 0, 0); warmRow.Controls.Add(careWarmupProgress, 1, 0);
            wTable.Controls.Add(warmRow, 0, 4); wTable.SetColumnSpan(warmRow, 2);
            warmCard.Controls.Add(wTable);
            outer.Controls.Add(warmCard, 0, 0);

            // Bottom-Left: Overnight always-on
            GroupBox alwaysCard = new GroupBox { Text = "Overnight always-on (keep Wi-Fi ready)", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(0, 0, 8, 4) };
            TableLayoutPanel aTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 4, Margin = new Padding(0) };
            aTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 28, 56, 36, 28 }) aTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            careAlwaysOn.Margin = new Padding(0, 2, 0, 0);
            aTable.Controls.Add(careAlwaysOn, 0, 0);
            Label alwaysNote = Note("Sets Shut down in sleep to Never (normally the headset switches off after 6 hours asleep), keeps this PC allowed and keeps Wi-Fi ready all night. Turning it off puts back your shutdown setting and Wi-Fi choice; this PC stays allowed in the headset.");
            aTable.Controls.Add(alwaysNote, 0, 1);
            Label acNote = Note("Plug the headset into an external wall charger before leaving Always-On enabled overnight.");
            aTable.Controls.Add(acNote, 0, 2);
            aTable.Controls.Add(careAlwaysOnState, 0, 3);
            alwaysCard.Controls.Add(aTable);
            outer.Controls.Add(alwaysCard, 0, 1);

            // Right: Headset thermals & power now
            GroupBox liveCard = new GroupBox { Text = "Headset thermals & power now", Dock = DockStyle.Fill, Padding = new Padding(16, 20, 16, 8), Margin = new Padding(8, 0, 0, 4) };
            TableLayoutPanel lTable = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 8, Margin = new Padding(0) };
            lTable.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 148));
            lTable.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (int h in new int[] { 22, 22, 22, 22, 22, 22, 42 }) lTable.RowStyles.Add(new RowStyle(SizeType.Absolute, h));
            lTable.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            AddPair(lTable, 0, "Front visor", careNowVisor);
            AddPair(lTable, 1, "CPU / GPU", careNowSoc);
            AddPair(lTable, 2, "Battery", careNowBattery);
            AddPair(lTable, 3, "OLED panels", careNowPanels);
            AddPair(lTable, 4, "Shut down in sleep", careNowSleep);
            AddPair(lTable, 5, "Wi-Fi low latency", careNowWifi);
            careRefresh.MinimumSize = careRefresh.Size;
            careRefresh.Margin = new Padding(0, 8, 0, 2);
            lTable.Controls.Add(careRefresh, 0, 6); lTable.SetColumnSpan(careRefresh, 2);
            liveCard.Controls.Add(lTable);
            outer.Controls.Add(liveCard, 1, 0); outer.SetRowSpan(liveCard, 2);

            outer.Controls.Add(careStatus, 0, 2); outer.SetColumnSpan(careStatus, 2);
            FlowLayoutPanel cBtns = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, WrapContents = false, Margin = new Padding(0) };
            careClose.Size = new Size(106, 36); careApply.Size = new Size(192, 36);
            foreach (Button btn in new Button[] { careClose, careApply }) { btn.Margin = new Padding(8, 4, 0, 0); cBtns.Controls.Add(btn); }
            outer.Controls.Add(cBtns, 0, 3); outer.SetColumnSpan(cBtns, 2);
            return page;
        }

        private void PopulateStaticData()
        {
            screenOff.Items.AddRange(OffLabels);
            sleepShutdown.Items.AddRange(ShutdownLabels);
            sleepShutdown.SelectedIndex = -1;   // nothing read yet: empty, like Screen off after
            brightness.Value = 255;
            brightnessValue.Text = "100%";
            generalStatus.Text = "Reading the current values needs the headset connected.";

            renderModes.Items.AddRange(new object[] { "Reduced (2880 × 2664 per eye)", "4K (3840 × 3552 per eye)" });
            renderModes.SelectedIndex = -1;
            freqList.Items.AddRange(new object[] { "72 Hz", "80 Hz" });
            freqList.SelectedIndex = -1;
            FitFreqList();

            energyMode.Items.AddRange(EnergyLabels);
            energyMode.SelectedIndex = 0;

            for (int level = 0; level <= 4; level++) cpuLevel.Items.Add("CPU " + level);
            for (int level = 0; level <= 5; level++) gpuLevel.Items.Add("GPU " + level);
            cpuLevel.AccessibleName = "CPU performance level";
            gpuLevel.AccessibleName = "GPU performance level";
            immersion.Items.AddRange(new object[] { "0 · see the room", "1 · in between", "2 · virtual surroundings" });
            queue.Items.AddRange(new object[] { "Show every picture, in order", "Show the two newest", "Show only the newest" });

            foreach (int step in CpuSteps) tried.Add("cpu_max_khz:" + step);
            foreach (int step in GpuSteps) tried.Add("gpu_max_hz:" + step);
            foreach (string key in new string[] {
                "render_scale:100", "render_scale:80", "render_scale:70", "video_bit_rate_mbit:2", "video_bit_rate_mbit:4",
                "video_bit_rate_mbit:8", "video_bit_rate_mbit:12", "video_bit_rate_mbit:16", "video_bit_rate_mbit:24",
                "levels:4,5", "levels:1,2", "levels:0,0" }) tried.Add(key);

            ShowAdvanced(AdvancedDefaults());
            foreach (Label l in new Label[] { nowCpu, nowWifi, nowPing, nowImmersion, nowBattery, nowTemperature, nowGpu, nowEye }) l.Text = "Not read yet";
            foreach (Label l in new Label[] { testBefore, testAfter, testBeforeWorst, testAfterWorst, testBeforeDrops, testAfterDrops }) l.Text = "–";
            SetAdvancedStatus("Nothing is sent to the headset until you press an \"Apply\" button.");

            careWarmupDuration.Items.AddRange(WarmupLabels);
            careWarmupDuration.SelectedIndex = 1; // 3 minutes (recommended)
            foreach (Label l in new Label[] { careNowVisor, careNowSoc, careNowBattery, careNowPanels, careNowSleep, careNowWifi }) l.Text = "Not read yet";
            careStatus.Text = "The \"Start warm-up\" button works at once. The other choices go to the headset when you press the \"Apply care settings\" button.";
        }

        private void WireEvents()
        {
            // Tab 0
            EventHandler generalChanged = delegate {
                if (generalLoading) return;
                bool pending = GeneralPending();
                generalApply.Enabled = !busy && pending;
                generalStatus.Text = HeadsetOptions.DraftStatus(generalStatus.Text, pending);
            };
            brightness.ValueChanged += delegate { brightnessValue.Text = (int)Math.Round(brightness.Value * 100.0 / 255.0) + "%"; generalChanged(brightness, EventArgs.Empty); };
            screenOff.SelectedIndexChanged += generalChanged;
            sleepShutdown.SelectedIndexChanged += generalChanged;
            chargeLimit.ValueChanged += generalChanged;
            foreach (CheckBox box in new CheckBox[] { fov, boundary, motion, lowLight, keepAuthorised, positionTracking })
                box.CheckedChanged += generalChanged;
            generalRead.Click += async delegate { await ReadOptionsAsync(); };
            generalApply.Click += async delegate { await ApplyOptionsAsync(); };
            volumeDown.Click += async delegate { await AdjustVolumeAsync("down"); };
            volumeUp.Click += async delegate { await AdjustVolumeAsync("up"); };
            keepAppsRunning.CheckedChanged += async delegate { RefreshSessionOptionControls(); if (!sessionOptionsLoading) await SaveSessionOptionAsync("keep_apps_running", keepAppsRunning, keepAppsRunning.Checked ? "Saved. Apps stay running while the headset is off your head." : "Saved. Apps pause as usual when nobody wears the headset."); };
            pauseOnTakeOff.CheckedChanged += async delegate { if (!sessionOptionsLoading) await SaveSessionOptionAsync("pause_on_take_off", pauseOnTakeOff, pauseOnTakeOff.Checked ? "Saved. Apps keep running after you take the headset off." : "Saved. Taking the headset off after wearing it lets apps pause, as without the Manager.", true); };
            passEyeBlinks.CheckedChanged += async delegate { if (!sessionOptionsLoading) await SaveSessionOptionAsync("pass_eye_blinks", passEyeBlinks, passEyeBlinks.Checked ? "Saved. Apps always see your eyes open." : "Saved. Apps are meant to see when you blink while wearing the headset (experimental).", true); };
            steadyRestingView.CheckedChanged += async delegate { if (!sessionOptionsLoading) await SaveSessionOptionAsync("steady_resting_view", steadyRestingView, steadyRestingView.Checked ? "Saved. The view stays steady while the headset rests on a desk." : "Saved. Resting view steadying is off."); };
            recoverLostTracking.CheckedChanged += async delegate { if (!sessionOptionsLoading) await SaveSessionOptionAsync("recover_lost_tracking", recoverLostTracking, recoverLostTracking.Checked ? "Saved. Sessions fix lost tracking when they start." : "Saved. Sessions leave lost tracking as it is."); };

            // Tab 1
            renderModes.SelectedIndexChanged += delegate
            {
                renderWarning.Text = (renderModes.SelectedIndex == 1 ? RenderSettings.FullNote : RenderSettings.ReducedNote) + "\n\n" + RenderSettings.RestartNote;
                if (!busy) renderApply.Enabled = renderObservedKnown && renderModes.SelectedIndex >= 0 && (renderModes.SelectedIndex != renderObservedIndex || renderRestartOwed);
            };
            renderRefresh.Click += async delegate { await InspectRenderAsync(); };
            renderApply.Click += async delegate { await ApplyRenderAsync(); };
            freqList.SelectedIndexChanged += delegate
            {
                if (!busy) freqApply.Enabled = freqObservedKnown && FrequencySettings.CanApplyFrequency(FrequencySettings.SelectedFrequency(freqList.SelectedItem as string), freq90Available) && FrequencySettings.SelectedFrequency(freqList.SelectedItem as string) != freqSettledHz;
            };
            freqResult.GotFocus += delegate { try { HideCaret(freqResult.Handle); } catch (Exception) { } };
            freqResult.TextChanged += delegate { UpdateFreqScrollbars(); };
            freqResult.SizeChanged += delegate { UpdateFreqScrollbars(); };
            freqRefresh.Click += async delegate { await InspectFrequencyAsync(); };
            freqApply.Click += async delegate { await ApplyFrequencyAsync(); };
            displayApplyHome.Click += async delegate { await ApplyAdvancedScopeAsync("home"); };

            // Tab 2
            energyMode.SelectedIndexChanged += delegate { energyApply.Enabled = !busy && EnergyPending(); };
            energyApply.Click += async delegate { await ApplyEnergyAsync(); };
            energyRead.Click += async delegate { await ReadEnergyAsync(); };
            energyReapply.CheckedChanged += async delegate { if (!reapplyLoading) await SaveReapplyAsync(); };
            extremeSavings.CheckedChanged += async delegate { if (!extremeLoading) await SaveExtremeAsync(); };
            saveProfile.Click += async delegate { await SaveProfileAsync(); };
            deleteProfile.Click += async delegate { await DeleteProfileAsync(); };
            profile.SelectionChangeCommitted += async delegate { await LoadProfileAsync(); };
            powerReset.Click += delegate { ResetPerformanceToDefaults(); };
            powerApply.Click += async delegate { await ApplyAdvancedScopeAsync("performance"); };

            // Tab 3
            EventHandler advChanged = delegate { if (!advLoading) { DescribeAdvanced(); UpdateImmersionNote(); } };
            foreach (TrackBar slider in new TrackBar[] { cpu, gpu, scale, bitRate }) slider.ValueChanged += advChanged;
            cpuLevel.SelectedIndexChanged += advChanged;
            gpuLevel.SelectedIndexChanged += advChanged;
            immersion.SelectedIndexChanged += advChanged;
            immersion.SelectedIndexChanged += delegate { if (!advLoading) immersionChosen = true; };
            readHome.Click += async delegate { await ReadHomeAsync(); };
            testBtn.Click += async delegate { await TestConnectionAsync(); };
            wifiReset.Click += delegate { ResetWifiToDefaults(); };
            wifiApply.Click += async delegate { await ApplyAdvancedScopeAsync("wifi"); };
            advRefreshTimer.Tick += async delegate { if (activeTab == 3 && !loadingTab) await ReadAdvancedStateAsync(); };

            // Tab 0 · charger screen-off option (saved immediately on this PC)
            carePanelsAlwaysOff.CheckedChanged += async delegate { if (!panelsOffLoading) await SavePanelsOffOptionAsync(); };

            // Tab 4 · Headset Care
            careWarmupBtn.Click += async delegate { await RunCareTimedModeAsync("warmup"); };
            careRefresh.Click += async delegate { await ReadCareStatusAsync(); };
            careApply.Click += async delegate { await ApplyCareSettingsAsync(); };
            careAlwaysOn.CheckedChanged += delegate { if (!careLoading) careApply.Enabled = !busy && CarePending(); };

            foreach (Button closeBtn in new Button[] { generalClose, displayClose, powerClose, wifiClose, careClose })
                closeBtn.Click += delegate { Close(); };
        }

        private void AttachStateTooltip()
        {
            string stateHelp;
            if (HoverHelp.Text.TryGetValue("optEnergyState", out stateHelp))
            {
                ToolTip tip = new ToolTip { AutoPopDelay = 20000, InitialDelay = 500, ReshowDelay = 200, ShowAlways = true };
                Theme.Tip(tip);
                tip.SetToolTip(energyState, stateHelp);
                Disposed += delegate { tip.Dispose(); };
            }
        }

        private void SetActiveTabStatus(string message)
        {
            if (activeTab == 0) generalStatus.Text = message;
            else if (activeTab == 1) displayAdvStatus.Text = message;
            else if (activeTab == 2) powerStatus.Text = message;
            else if (activeTab == 3) wifiStatus.Text = message;
            else careStatus.Text = message;
        }

        private void SetAdvancedStatus(string message)
        {
            displayAdvStatus.Text = message;
            powerStatus.Text = message;
            wifiStatus.Text = message;
        }

        private void SetBusy(bool value, string closeReason = null)
        {
            busy = value;
            busyCloseReason = value ? closeReason : null;
            UpdateBusyState();
            if (!busy && !loadingTab && pendingTab >= 0 && !IsDisposed)
                _ = EnsureTabLoadedAsync(pendingTab);
        }

        private void UpdateBusyState()
        {
            bool locked = busy || loadingTab;
            for (int i = 0; i < 5; i++) { tabButtons[i].Enabled = !busy; tabButtons[i].Invalidate(); }

            // Tab 0 controls
            foreach (Control c in new Control[] { brightness, screenOff, sleepShutdown, chargeLimit, fov, boundary, motion, lowLight, keepAuthorised })
                c.Enabled = !locked && optionsKnown;
            positionTracking.Enabled = !locked && optionsKnown && (trackingReadback == 0 || trackingReadback == 1);
            carePanelsAlwaysOff.Enabled = !locked && !panelsOffLoading;
            volumeDown.Enabled = volumeUp.Enabled = (!locked || volumeBusy) && volumeKnown;
            generalRead.Enabled = !locked;
            generalApply.Enabled = !locked && GeneralPending();
            generalClose.Enabled = !locked || busyReading;   // a reading that is slow does not hold the window
            RefreshSessionOptionControls();

            // Tab 1 controls
            renderModes.Enabled = !locked && renderObservedKnown;
            renderRefresh.Enabled = !locked;
            renderApply.Enabled = !locked && renderObservedKnown && renderModes.SelectedIndex >= 0 && (renderModes.SelectedIndex != renderObservedIndex || renderRestartOwed);
            freqList.Enabled = !locked && freqObservedKnown;
            freqRefresh.Enabled = !locked;
            freqApply.Enabled = !locked && freqObservedKnown && FrequencySettings.CanApplyFrequency(FrequencySettings.SelectedFrequency(freqList.SelectedItem as string), freq90Available) && FrequencySettings.SelectedFrequency(freqList.SelectedItem as string) != freqSettledHz;
            scale.Enabled = displayClose.Enabled = !locked;
            // Until the headset's level is read the list shows this PC's saved one; applying then would send it
            // (otherwise 0 was shown for some seconds while the headset had 2).
            immersion.Enabled = displayApplyHome.Enabled = !locked && (observedImmersion.HasValue || immersionUnset);

            // Tab 2 controls
            energyMode.Enabled = energyRead.Enabled = !locked;
            energyApply.Enabled = !locked && EnergyPending();
            energyReapply.Enabled = !locked && !reapplyLoading;
            extremeSavings.Enabled = !locked && !extremeLoading;
            foreach (Control c in new Control[] { cpu, gpu, cpuLevel, gpuLevel, profile, saveProfile, deleteProfile, powerReset, powerApply, powerClose })
                c.Enabled = !locked;

            // Tab 3 controls
            foreach (Control c in new Control[] { readHome, pauseBox, wifiNormal, wifiSession, wifiPcvr, wifiAlways, bitRate, queue, wifiReset, wifiApply, wifiClose })
                c.Enabled = !locked;
            // Live Wi-Fi readings refresh this state while the test runs.
            testBtn.Enabled = testing ? !testCancelRequested : !locked;

            // Tab 4 controls
            foreach (Control c in new Control[] { careWarmupDuration, careWarmupPanels, careAlwaysOn, careRefresh, careClose })
                c.Enabled = !locked;
            careApply.Enabled = !locked && CarePending();
            careWarmupBtn.Enabled = !locked || (careRunning && careRunningMode == "warmup");
        }

        /// <summary>Same rule as CarePending: "Apply to headset" only while an option differs from the last reading.</summary>
        private bool GeneralPending()
        {
            return optionsKnown && displayedOptions != null && HeadsetOptions.ChangedOptions(displayedOptions, ReadOptionsDraft()).Count > 0;
        }

        /// <summary>Same rule as CarePending: "Apply power mode" only when the chosen preset differs from the headset's reading.</summary>
        private bool EnergyPending()
        {
            return energyObservedKnown && energyMode.SelectedIndex >= 0 && energyMode.SelectedIndex < EnergyProfiles.Length
                && !String.Equals(EnergyProfiles[energyMode.SelectedIndex], energyObservedProfile, StringComparison.Ordinal);
        }

        /// <summary>"Apply care settings" only with a change still to send; the warm-up does not count
        /// (it runs with its own button).</summary>
        private bool CarePending()
        {
            return careNeedsAttention || careAlwaysOn.Checked != careSavedAlwaysOn;
        }

        private void RefreshSessionOptionControls()
        {
            keepAppsRunning.Enabled = steadyRestingView.Enabled = recoverLostTracking.Enabled = !sessionOptionsLoading;
            pauseOnTakeOff.Enabled = passEyeBlinks.Enabled = !sessionOptionsLoading && keepAppsRunning.Checked;
        }

        // Local option reads yield before the headset is busy. Keep navigation
        // responsive, but only let the latest selection start the next reader.
        private bool loadingTab;
        private int pendingTab = -1;

        private async Task EnsureTabLoadedAsync(int tab)
        {
            pendingTab = tab;
            if (loadingTab || busy) return;
            loadingTab = true;
            try
            {
                while (pendingTab >= 0 && !IsDisposed && !busy)
                {
                    int next = pendingTab;
                    pendingTab = -1;
                    UpdateBusyState();
                    await LoadTabAsync(next);
                }
            }
            finally
            {
                loadingTab = false;
                if (!IsDisposed) UpdateBusyState();
            }
        }

        private async Task LoadTabAsync(int tab)
        {
            if (tab == 0 && !generalLoaded)
            {
                await LoadSessionOptionsAsync();
                await LoadPanelsOffOptionAsync();
                if (IsDisposed || pendingTab >= 0) return;
                generalLoaded = true;
                await ReadOptionsAsync();
            }
            else if (tab == 1 && !displayLoaded)
            {
                await EnsureAdvancedLoadedAsync();
                if (IsDisposed || pendingTab >= 0) return;
                displayLoaded = true;
                await InspectRenderAsync();
                await InspectFrequencyAsync();
                if (!observedImmersion.HasValue && !IsDisposed) await ReadAdvancedStateAsync();
            }
            else if (tab == 2 && !powerLoaded)
            {
                await LoadReapplyAsync();
                await LoadExtremeAsync();
                await EnsureAdvancedLoadedAsync();
                if (IsDisposed || pendingTab >= 0) return;
                powerLoaded = true;
                await ReadEnergyAsync();
            }
            else if (tab == 3)
            {
                await EnsureAdvancedLoadedAsync();
                if (IsDisposed || pendingTab >= 0) return;
                await ReadAdvancedStateAsync();
                if (!IsDisposed && activeTab == 3) advRefreshTimer.Start();
            }
            else if (tab == 4)
            {
                await ReadCareStatusAsync();
            }
        }

        // ------------------------------------------------------------------
        // Shared helper runners
        // ------------------------------------------------------------------
        internal static ProcessStartInfo BuildPythonStartInfo(string appFolder, string helper, string connectionMode, IEnumerable<string> arguments)
        {
            string script = Path.Combine(appFolder, "StandaloneControl", helper);
            ProcessStartInfo info = new ProcessStartInfo
            {
                FileName = RuntimePaths.PythonExecutable,
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = appFolder
            };
            info.ArgumentList.Add("-B");
            info.ArgumentList.Add(script);
            if (arguments != null) foreach (string arg in arguments) info.ArgumentList.Add(arg);
            ConnectionEnv.Apply(info, String.Equals(connectionMode, "USB", StringComparison.OrdinalIgnoreCase));
            return info;
        }

        internal const int DefaultHelperTimeoutMs = 120000;
        // An action that changes the headset bounds its own attempts, and asking a Home that has just restarted again takes it past
        // two minutes (114 s was seen, and then the helper was stopped in the middle of its last reading: "did not answer in
        // time" over a mode that was applied, and the headset left in use). Ten minutes only ends one that really hung.
        internal const int ChangeHelperTimeoutMs = 600000;

        private Dictionary<string, object> RunPython(string helper, string what, IEnumerable<string> arguments, Action<string> onProgress = null, int timeoutMs = DefaultHelperTimeoutMs)
        {
            return RunPythonInfo(BuildPythonStartInfo(folder, helper, connectionMode, arguments), what, onProgress, timeoutMs);
        }

        private Dictionary<string, object> RunPython(string helper, string what, string arguments, Action<string> onProgress = null, int timeoutMs = DefaultHelperTimeoutMs)
        {
            string script = Path.Combine(folder, "StandaloneControl", helper);
            ProcessStartInfo info = new ProcessStartInfo
            {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(script) + " " + arguments,
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = folder
            };
            ConnectionEnv.Apply(info, String.Equals(connectionMode, "USB", StringComparison.OrdinalIgnoreCase));
            return RunPythonInfo(info, what, onProgress, timeoutMs);
        }

        private Dictionary<string, object> RunPythonInfo(ProcessStartInfo info, string what, Action<string> onProgress = null, int timeoutMs = DefaultHelperTimeoutMs)
        {
            return RunPythonProcess(info, what, onProgress, timeoutMs);
        }

        internal static Dictionary<string, object> RunPythonProcess(ProcessStartInfo info, string what, Action<string> onProgress = null, int timeoutMs = DefaultHelperTimeoutMs)
        {
            JavaScriptSerializer parser = new JavaScriptSerializer();
            using (Process process = Process.Start(info))
            {
                StringBuilder stderrBuilder = new StringBuilder();
                Task stderrTask = Task.Run(delegate
                {
                    string line;
                    while ((line = process.StandardError.ReadLine()) != null)
                    {
                        if (onProgress != null && line.StartsWith("PFDM_TEST_PHASE ", StringComparison.Ordinal))
                        {
                            try
                            {
                                Dictionary<string, object> update = parser.Deserialize<Dictionary<string, object>>(line.Substring("PFDM_TEST_PHASE ".Length));
                                string detail = Word(update, "detail", "");
                                if (detail.Length > 0) onProgress(detail);
                            }
                            catch (ArgumentException) { }
                        }
                        else if (onProgress != null && line.StartsWith("PFDM_CARE_PROGRESS ", StringComparison.Ordinal))
                        {
                            onProgress(line.Substring("PFDM_CARE_PROGRESS ".Length));
                        }
                        else
                        {
                            if (stderrBuilder.Length > 0) stderrBuilder.AppendLine();
                            stderrBuilder.Append(line);
                        }
                    }
                });
                Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
                if (timeoutMs > 0 && !process.WaitForExit(timeoutMs))
                {
                    try { process.Kill(true); } catch (Exception) { }
                    throw new TimeoutException("The " + what + " helper did not answer in time.");
                }
                process.WaitForExit();
                stdoutTask.Wait(2000);
                stderrTask.Wait(2000);
                string output = stdoutTask.IsCompleted ? stdoutTask.Result : "";
                string error = stderrBuilder.ToString();
                Dictionary<string, object> reply;
                try { reply = parser.Deserialize<Dictionary<string, object>>(output); }
                catch (ArgumentException) { throw new InvalidOperationException("The " + what + " helper gave no readable answer. " + error); }
                if (reply != null && reply.ContainsKey("cancelled") && reply["cancelled"] is bool && (bool)reply["cancelled"])
                    throw new OperationCanceledException(reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "Operation cancelled.");
                if (reply == null || process.ExitCode != 0 || !(bool)reply["success"])
                    throw new InvalidOperationException(reply != null && reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "The headset did not answer.");
                return (Dictionary<string, object>)reply["result"];
            }
        }

        internal static string RunPowerShellProcess(ProcessStartInfo start, int timeoutMs = DefaultHelperTimeoutMs)
        {
            using (Process process = Process.Start(start))
            {
                Task<string> stderrTask = process.StandardError.ReadToEndAsync();
                Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
                if (timeoutMs > 0 && !process.WaitForExit(timeoutMs))
                {
                    try { process.Kill(true); } catch (Exception) { }
                    throw new TimeoutException("The helper did not answer in time.");
                }
                process.WaitForExit();
                stdoutTask.Wait(2000);
                stderrTask.Wait(2000);
                string stdout = stdoutTask.IsCompleted ? stdoutTask.Result : "";
                string stderr = stderrTask.IsCompleted ? stderrTask.Result : "";
                if (String.IsNullOrWhiteSpace(stdout))
                    throw new InvalidOperationException(String.IsNullOrWhiteSpace(stderr) ? "The helper returned no output." : stderr.Trim());
                return stdout;
            }
        }

        private static string RunPowerShellJson(string arguments, string workingDirectory, int timeoutMs = DefaultHelperTimeoutMs)
        {
            ProcessStartInfo start = new ProcessStartInfo
            {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = arguments,
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = workingDirectory
            };
            return RunPowerShellProcess(start, timeoutMs);
        }

        // ------------------------------------------------------------------
        // Tab 0 Logic: General & Sessions
        // ------------------------------------------------------------------
        private async Task LoadSessionOptionsAsync()
        {
            sessionOptionsLoading = true; RefreshSessionOptionControls();
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("session_options.py", "session options", "--action status"); });
                object value;
                keepAppsRunning.Checked = !result.TryGetValue("keep_apps_running", out value) || !(value is bool) || (bool)value;
                // Ticked means the Manager's change, so these two boxes show the saved value inverted.
                pauseOnTakeOff.Checked = !(result.TryGetValue("pause_on_take_off", out value) && value is bool && (bool)value);
                passEyeBlinks.Checked = !(result.TryGetValue("pass_eye_blinks", out value) && value is bool && (bool)value);
                steadyRestingView.Checked = !result.TryGetValue("steady_resting_view", out value) || !(value is bool) || (bool)value;
                recoverLostTracking.Checked = !result.TryGetValue("recover_lost_tracking", out value) || !(value is bool) || (bool)value;
            }
            catch (Exception error) { generalStatus.Text = "The session options could not be read: " + error.Message; }
            finally { sessionOptionsLoading = false; RefreshSessionOptionControls(); }
        }

        private async Task SaveSessionOptionAsync(string key, CheckBox box, string savedMessage, bool inverted = false)
        {
            bool ticked = box.Checked;
            bool wanted = inverted ? !ticked : ticked;   // inverted: the box shows the opposite of the saved value
            sessionOptionsLoading = true; RefreshSessionOptionControls();
            try
            {
                string payload = "{\\\"" + key + "\\\":" + (wanted ? "true" : "false") + "}";
                await Task.Run(delegate { return RunPython("session_options.py", "session options", "--action set --values \"" + payload + "\""); });
                generalStatus.Text = savedMessage;
            }
            catch (Exception error)
            {
                box.Checked = !ticked;
                generalStatus.Text = "Not saved: " + error.Message;
            }
            finally { sessionOptionsLoading = false; RefreshSessionOptionControls(); }
        }

        private async Task LoadPanelsOffOptionAsync()
        {
            panelsOffLoading = true; carePanelsAlwaysOff.Enabled = false;
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", "--action status --offline"); });
                Dictionary<string, object> cfg = Part(result, "config");
                // Off unless this installation saved it on (headset_care.py resolves saved and legacy choices).
                careSavedPanelsOff = cfg != null && cfg.ContainsKey("panels_always_off") && cfg["panels_always_off"] is bool && (bool)cfg["panels_always_off"];
                carePanelsAlwaysOff.Checked = careSavedPanelsOff;
            }
            catch (Exception)
            {
                careSavedPanelsOff = HeadsetCareState.PanelsAlwaysOff(folder);
                carePanelsAlwaysOff.Checked = careSavedPanelsOff;
            }
            finally { panelsOffLoading = false; carePanelsAlwaysOff.Enabled = !busy; }
        }

        private async Task SavePanelsOffOptionAsync()
        {
            bool wanted = carePanelsAlwaysOff.Checked;
            panelsOffLoading = true; carePanelsAlwaysOff.Enabled = false;
            try
            {
                string args = "--action set-panels-off --enabled " + (wanted ? "true" : "false");
                await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", args); });
                careSavedPanelsOff = wanted;
                if (CareSettingsChanged != null) CareSettingsChanged();
                generalStatus.Text = wanted
                    ? "Saved on this PC: the Manager turns the screens off sooner when the headset wakes up on its charger and nobody is wearing it (experimental)."
                    : "Saved on this PC: the headset follows its own Screen off after setting when it wakes up on its charger.";
            }
            catch (Exception error)
            {
                carePanelsAlwaysOff.Checked = !wanted;
                generalStatus.Text = "Not saved: " + error.Message;
            }
            finally { panelsOffLoading = false; carePanelsAlwaysOff.Enabled = !busy; }
        }

        private void ShowOptions(Dictionary<string, object> values)
        {
            generalLoading = true;
            try
            {
                brightness.Value = Math.Max(1, Math.Min(255, Number(values, "brightness", 255)));
                // A time the list does not offer (another program can set one) stays empty, not "1 minute".
                screenOffReadback = Number(values, "screen_off_ms", 60000);
                screenOff.SelectedIndex = Array.IndexOf(OffValues, screenOffReadback);
                int shutdownVal = Number(values, "sleep_shutdown_s", 21600);
                // Never can be stored as -1, 0 or 2147483647; anything else the list does not offer stays empty, not "6 hours".
                if (shutdownVal <= 0 || shutdownVal > 86400) shutdownVal = -1;
                shutdownReadback = shutdownVal;
                sleepShutdown.SelectedIndex = Array.IndexOf(ShutdownValues, shutdownVal);
                // Never written: the headset charges to 100% and keeps the boundary on.
                chargeLimit.Value = Math.Max(50, Math.Min(100, Number(values, "charge_limit", 100)));
                fov.Checked = Number(values, "fov_indicator", 0) == 1;
                boundary.Checked = Number(values, "boundary", 1) == 1;
                motion.Checked = Number(values, "motion_compensation", 0) == 1;
                lowLight.Checked = Number(values, "low_light_quality", 0) == 1;
                trackingReadback = Number(values, "position_tracking", -1);
                positionTracking.Checked = trackingReadback == 1;
                keepAuthorised.Checked = Number(values, "keep_authorised", 0) == 1;
                displayedOptions = ReadOptionsDraft();
            }
            finally { generalLoading = false; }
            generalApply.Enabled = !busy && GeneralPending();
        }

        private Dictionary<string, int> ReadOptionsDraft()
        {
            var draft = new Dictionary<string, int>
            {
                { "brightness", brightness.Value }, { "screen_off_ms", screenOff.SelectedIndex >= 0 ? OffValues[screenOff.SelectedIndex] : screenOffReadback },
                { "sleep_shutdown_s", sleepShutdown.SelectedIndex >= 0 ? ShutdownValues[sleepShutdown.SelectedIndex] : shutdownReadback }, { "charge_limit", (int)chargeLimit.Value },
                { "fov_indicator", fov.Checked ? 1 : 0 }, { "boundary", boundary.Checked ? 1 : 0 },
                { "motion_compensation", motion.Checked ? 1 : 0 }, { "low_light_quality", lowLight.Checked ? 1 : 0 },
                { "keep_authorised", keepAuthorised.Checked ? 1 : 0 }
            };
            if (trackingReadback == 0 || trackingReadback == 1) draft["position_tracking"] = positionTracking.Checked ? 1 : 0;
            return draft;
        }

        private void ShowVolume(Dictionary<string, object> result)
        {
            object value;
            Dictionary<string, object> media = result.TryGetValue("media_volume", out value) ? value as Dictionary<string, object> : null;
            volumeKnown = media != null && media.TryGetValue("available", out value) && value is bool && (bool)value;
            volumeValue.Text = volumeKnown ? Number(media, "value", 0) + " / " + Number(media, "maximum", 0) : "Unavailable";
        }

        private async Task ReadOptionsAsync()
        {
            if (busy) return;
            volumeKnown = false; volumeValue.Text = "Reading…";
            optionsKnown = false;
            busyReading = true;
            SetBusy(true, null);
            generalStatus.Text = "Reading the current values from the headset…";
            DateTime started = DateTime.UtcNow;
            bool stillReading = false;
            Timer ticker = new Timer { Interval = 1000 };
            ticker.Tick += delegate {
                int seconds = (int)(DateTime.UtcNow - started).TotalSeconds;
                if (!IsDisposed && busyReading) generalStatus.Text = "Reading the current values from the headset… " + seconds + " s (up to " + ReadLimitSeconds + " s)";
            };
            ticker.Start();
            try
            {
                Task<Dictionary<string, object>> reading = Task.Run(delegate { return RunPython("headset_options.py", "headset options", "--action read"); });
                if (await Task.WhenAny(reading, Task.Delay(ReadLimitSeconds * 1000)) != reading)
                {
                    // The reader keeps the headset's reservation while it works, so Read again
                    // stays off (and the other buttons with it) until it ends, or a second reading finds the headset busy.
                    // Close is open meanwhile. Nothing was changed on the headset; the late answer is not used.
                    stillReading = true;
                    volumeValue.Text = "Not read";
                    generalStatus.Text = "The headset has not answered in " + ReadLimitSeconds + " s. Check that it is on and awake. You can close this window; the \"Read again\" button comes back when the headset answers.";
                    Task late = reading.ContinueWith(delegate(Task<Dictionary<string, object>> t)
                    {
                        Exception ignored = t.Exception;
                        try
                        {
                            BeginInvoke((MethodInvoker)delegate
                            {
                                if (IsDisposed) return;
                                busyReading = false; SetBusy(false);
                                generalStatus.Text = t.IsFaulted || t.IsCanceled
                                    ? "The headset did not answer. Check that it is on, awake and connected, then press the \"Read again\" button."
                                    : "The headset answered late. Press the \"Read again\" button to see its values.";
                            });
                        }
                        catch (InvalidOperationException) { }
                    });
                    return;
                }
                Dictionary<string, object> result = await reading;
                if (IsDisposed) return;
                ShowOptions((Dictionary<string, object>)result["values"]);
                ShowVolume(result);
                optionsKnown = true;
                generalStatus.Text = HeadsetOptions.CurrentValues;
            }
            catch (Exception error) { if (IsDisposed) return; optionsKnown = false; volumeKnown = false; volumeValue.Text = "Not read"; generalStatus.Text = PairWifiHint.Append("Could not read the headset: " + error.Message); }
            finally { ticker.Stop(); ticker.Dispose(); if (!stillReading) { busyReading = false; if (!IsDisposed) SetBusy(false); } }
        }

        private async Task ApplyOptionsAsync()
        {
            if (busy || displayedOptions == null) return;
            Dictionary<string, int> wanted = HeadsetOptions.ChangedOptions(displayedOptions, ReadOptionsDraft());
            string values = json.Serialize(wanted).Replace("\"", "\\\"");
            SetBusy(true, "Wait for the headset to confirm the settings before closing.");
            generalStatus.Text = "Applying and reading back from the headset…";
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("headset_options.py", "headset options", "--action apply --values \"" + values + "\""); });
                ShowOptions((Dictionary<string, object>)result["values"]);
                ShowVolume(result);
                int count = ((Dictionary<string, object>)result["changed"]).Count;
                generalStatus.Text = count == 0 ? "Nothing to change: the headset already had these values." : count + (count == 1 ? " setting" : " settings") + " changed and confirmed on the headset.";
                object copyNote;
                // "Keep this PC allowed" is also a box in Manager functions and fixes: if the Manager's copy of that choice
                // could not be saved, say so (the other box would still show the old one).
                if (result.TryGetValue("companion_sync_error", out copyNote)) generalStatus.Text += " " + Convert.ToString(copyNote);
            }
            catch (Exception error) { generalStatus.Text = PairWifiHint.Append(NotAppliedText(error.Message)); }
            finally { SetBusy(false); }
        }

        // headset_options.py says which settings had already changed when it stopped half way.
        internal const string PartlyApplied = "Only part was applied: ";
        internal static string NotAppliedText(string message)
        {
            return message != null && message.StartsWith(PartlyApplied, StringComparison.Ordinal) ? message + " Press the \"Read from headset\" button to see what it has now." : "Not applied: " + message;
        }

        private async Task AdjustVolumeAsync(string direction)
        {
            if (!volumeKnown) return;
            if (busy)
            {
                if (volumeBusy) { volumeSteps += direction == "up" ? 1 : -1; generalStatus.Text = "Next volume step queued."; }
                return;
            }
            volumeBusy = true;
            SetBusy(true, "Wait for the volume change to finish before closing.");
            generalStatus.Text = "Changing and reading the media volume…";
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("headset_options.py", "headset options", "--action volume-" + direction); });
                ShowVolume(result);
                generalStatus.Text = "Media volume: " + volumeValue.Text + ". The headset confirmed the value.";
            }
            catch (Exception error) { volumeKnown = false; volumeSteps = 0; volumeValue.Text = "Read again"; generalStatus.Text = PairWifiHint.Append(error.Message); }
            finally { volumeBusy = false; SetBusy(false); }
            if (volumeSteps != 0 && volumeKnown && !IsDisposed)
            {
                string next = volumeSteps > 0 ? "up" : "down";
                volumeSteps += volumeSteps > 0 ? -1 : 1;
                await AdjustVolumeAsync(next);
            }
        }

        // ------------------------------------------------------------------
        // Tab 1 Logic: Display & Refresh
        // ------------------------------------------------------------------
        private async Task InspectRenderAsync()
        {
            if (busy) return;
            if (!File.Exists(renderHelperPath)) { renderObserved.Text = "Current mode: helper missing"; renderResult.Text = renderHelperPath; return; }
            renderObservedKnown = false;
            renderObserved.Text = "Current mode: checking…";
            renderModes.SelectedIndex = -1;
            renderResult.ForeColor = Theme.Muted;
            renderResult.Text = "Querying the headset over " + (connectionMode == "WiFi" ? "Wi-Fi" : "USB") + "…";
            renderProgress.Visible = true;
            SetBusy(true, "Wait for the rendering state to be read before closing.");
            try
            {
                string args = RenderSettings.BuildHelperArguments(renderHelperPath, connectionMode, "Inspect", null);
                string raw = await Task.Run(delegate { return RunPowerShellJson(args, Path.GetDirectoryName(renderHelperPath)); });
                RenderModeReply reply = RenderModeReply.Parse(raw);
                if (!reply.Success) throw new InvalidOperationException(reply.Message ?? "Could not query the headset.");
                ShowRenderObserved(reply);
                renderResult.Text = String.IsNullOrWhiteSpace(reply.Message) ? "Headset state read." : reply.Message;
                if (reply.NeedsReboot) renderResult.Text += " A restart is needed to complete a pending change.";
            }
            catch (Exception ex)
            {
                renderObserved.Text = "Current mode: could not be confirmed";
                renderResult.ForeColor = Theme.Danger;
                renderResult.Text = PairWifiHint.Append(ex.Message);
            }
            finally { renderProgress.Visible = false; SetBusy(false); }
        }

        private async Task ApplyRenderAsync()
        {
            if (busy || !renderObservedKnown || renderModes.SelectedIndex < 0) return;
            string requested = renderModes.SelectedIndex == 0 ? "Eco" : "4K";
            renderResult.ForeColor = Theme.Muted;
            renderResult.Text = "Applying the chosen mode. The headset may restart; wait for completion before switching tabs or closing.";
            renderProgress.Visible = true;
            SetBusy(true, "Headset rendering change is in progress (the headset may be restarting). Wait for it to finish.");
            SetHeadsetMutating(true);
            try
            {
                string args = RenderSettings.BuildHelperArguments(renderHelperPath, connectionMode, "Apply", requested);
                string raw = await Task.Run(delegate { return RunPowerShellJson(args, Path.GetDirectoryName(renderHelperPath), ChangeHelperTimeoutMs); });
                RenderModeReply reply = RenderModeReply.Parse(raw);
                if (!reply.Success)
                {
                    renderObservedKnown = false; renderModes.SelectedIndex = -1;
                    renderObserved.Text = "Current mode: confirm with the \"Refresh status\" button";
                    throw new InvalidOperationException(reply.Message ?? "Could not complete the change.");
                }
                ShowRenderObserved(reply);
                renderResult.ForeColor = Theme.Teal;
                renderResult.Text = String.IsNullOrWhiteSpace(reply.Message) ? "Operation completed and confirmed." : reply.Message;
                if (reply.Rebooted && !reply.Reconnected)
                {
                    renderObservedKnown = false; renderModes.SelectedIndex = -1;
                    renderObserved.Text = "Current mode: awaiting confirmation after restart";
                    renderResult.ForeColor = Theme.Danger;
                    renderResult.Text += " Use the \"Refresh status\" button when the headset is back.";
                }
            }
            catch (Exception ex)
            {
                renderObservedKnown = false; renderModes.SelectedIndex = -1;
                renderObserved.Text = "Current mode: confirm with the \"Refresh status\" button";
                renderResult.ForeColor = Theme.Danger;
                renderResult.Text = PairWifiHint.Append(ex.Message);
            }
            finally { renderProgress.Visible = false; SetHeadsetMutating(false); SetBusy(false); }
            if (!IsDisposed && renderObservedKnown) await InspectFrequencyAsync();
        }

        private void ShowRenderObserved(RenderModeReply reply)
        {
            if (reply.EffectiveMode == "Eco")
            {
                renderObservedKnown = true; renderObservedIndex = 0; renderRestartOwed = reply.NeedsReboot;
                renderObserved.Text = "Current mode: Reduced · 2880 × 2664 per eye";
                renderModes.SelectedIndex = 0;
            }
            else if (reply.EffectiveMode == "4K")
            {
                renderObservedKnown = true; renderObservedIndex = 1; renderRestartOwed = reply.NeedsReboot;
                renderObserved.Text = "Current mode: 4K · 3840 × 3552 per eye";
                renderModes.SelectedIndex = 1;
            }
            else
            {
                renderObservedKnown = false; renderObservedIndex = -1; renderRestartOwed = false;
                renderObserved.Text = "Current mode: unrecognised value";
                renderModes.SelectedIndex = -1;
            }
        }

        private void UpdateFreqScrollbars()
        {
            ScrollBars wanted = FrequencySettings.ResultNeedsScrollbars(freqResult.Text, freqResult.Font,
                new Size(freqResult.Width, freqResult.ClientSize.Height)) ? ScrollBars.Vertical : ScrollBars.None;
            if (freqResult.ScrollBars != wanted) freqResult.ScrollBars = wanted;
        }

        private void InvalidateFreq(string text)
        {
            freqObservedKnown = false; freq90Available = false; freqSettledHz = 0;
            freqList.Items.Clear(); freqList.Items.AddRange(new object[] { "72 Hz", "80 Hz" });
            FitFreqList();
            freqObserved.Text = text;
            freqList.SelectedIndex = -1;
        }

        // The list is as tall as the rates it shows: without 90 Hz there was an empty third line.
        private void FitFreqList()
        {
            freqList.ItemHeight = (int)Math.Round(22 * Theme.Scale(freqList));
            freqList.Height = freqList.ItemHeight * Math.Max(1, freqList.Items.Count) + 2;
        }

        private static string HzText(double? value) { return value.HasValue ? value.Value.ToString("0.##", CultureInfo.InvariantCulture) + " Hz" : "not confirmed"; }
        private static bool IsHz(double? value, int expected) { return value.HasValue && Math.Abs(value.Value - expected) < 0.01; }

        private void ShowFreqObserved(FrequencyModeReply reply)
        {
            freq90Available = FrequencySettings.Is90Available(reply);
            freqSettledHz = reply.ConfiguredHz.HasValue && IsHz(reply.HomeHz, reply.ConfiguredHz.Value) ? reply.ConfiguredHz.Value : 0;
            freqObserved.Text = "Saved: " + HzText(reply.ConfiguredHz) +
                "\r\nHome: " + HzText(reply.HomeHz) + " · Panel: " + HzText(reply.PhysicalHz) +
                (freq90Available ? "\r\n90 Hz available at Reduced resolution." : "\r\n90 Hz unavailable in 4K profile.");
            freqObservedKnown = IsHz(reply.HomeHz, 72) || IsHz(reply.HomeHz, 80) || IsHz(reply.HomeHz, 90);
            int? selected = reply.ConfiguredHz == 72 || reply.ConfiguredHz == 80 || reply.ConfiguredHz == 90
                ? reply.ConfiguredHz : IsHz(reply.HomeHz, 72) ? (int?)72 : IsHz(reply.HomeHz, 80) ? (int?)80 : IsHz(reply.HomeHz, 90) ? (int?)90 : null;
            freqList.Items.Clear();
            foreach (int hz in FrequencySettings.AvailableFrequencies(reply)) freqList.Items.Add(hz + " Hz");
            FitFreqList();
            freqList.SelectedIndex = freqObservedKnown && selected.HasValue ? freqList.Items.IndexOf(selected.Value + " Hz") : -1;
        }

        private void ShowFreqReply(FrequencyModeReply reply, bool wasApply)
        {
            bool hasErrors = (reply.Errors != null && reply.Errors.Length > 0) || (reply.RestoreErrors != null && reply.RestoreErrors.Length > 0);
            freqResult.ForeColor = reply.Success && !hasErrors ? (wasApply ? Theme.Teal : Theme.Muted) : Theme.Danger;
            StringBuilder text = new StringBuilder(String.IsNullOrWhiteSpace(reply.Message) ? (reply.Success ? "State received from the headset." : "Could not complete the operation.") : reply.Message);
            if (reply.Errors != null) foreach (string err in reply.Errors) if (!String.IsNullOrWhiteSpace(err) && !String.Equals(err, reply.Message, StringComparison.Ordinal)) text.Append("\r\n" + err);
            if (reply.RestoreErrors != null) foreach (string err in reply.RestoreErrors) if (!String.IsNullOrWhiteSpace(err)) text.Append("\r\nRestoration: " + err);
            if (!FrequencySettings.Is90Available(reply) && !String.IsNullOrWhiteSpace(reply.Frequency90Reason))
                text.Append("\r\n" + (reply.Frequency90Reason.StartsWith("90 Hz", StringComparison.Ordinal) ? "" : "90 Hz: ") + reply.Frequency90Reason);
            if (!String.IsNullOrWhiteSpace(reply.BackupPath)) text.Append("\r\nYour previous settings were backed up.");
            if (!reply.Success && PairWifiHint.Missing(text.ToString())) text.Append("\r\n" + PairWifiHint.Sentence);
            freqResult.Text = text.ToString();
        }

        private async Task InspectFrequencyAsync()
        {
            if (busy) return;
            if (!File.Exists(frequencyHelperPath)) { InvalidateFreq("Current refresh rate: helper missing"); freqResult.Text = frequencyHelperPath; return; }
            InvalidateFreq("Current refresh rate: checking…");
            freqResult.ForeColor = Theme.Muted;
            freqResult.Text = "Querying the headset over " + (connectionMode == "WiFi" ? "Wi-Fi" : "USB") + "…";
            freqProgress.Visible = true;
            SetBusy(true, "Wait for the refresh rate state to be read before closing.");
            try
            {
                string args = FrequencySettings.BuildHelperArguments(frequencyHelperPath, connectionMode, "Inspect", null);
                string raw = await Task.Run(delegate { return RunPowerShellJson(args, Path.GetDirectoryName(frequencyHelperPath)); });
                FrequencyModeReply reply = FrequencyModeReply.Parse(raw);
                if (reply.Success) ShowFreqObserved(reply);
                else InvalidateFreq("Current refresh rate: could not be confirmed");
                ShowFreqReply(reply, false);
            }
            catch (Exception ex)
            {
                InvalidateFreq("Current refresh rate: could not be confirmed");
                freqResult.ForeColor = Theme.Danger;
                freqResult.Text = PairWifiHint.Append(ex.Message);
            }
            finally { freqProgress.Visible = false; SetBusy(false); }
        }

        private async Task ApplyFrequencyAsync()
        {
            if (busy || !freqObservedKnown || freqList.SelectedIndex < 0) return;
            int requestedHz = FrequencySettings.SelectedFrequency(freqList.SelectedItem as string);
            if (!FrequencySettings.CanApplyFrequency(requestedHz, freq90Available)) return;
            freqResult.ForeColor = Theme.Muted;
            freqResult.Text = "Applying " + requestedHz + " Hz. Wait for Home to restart and confirm…";
            freqProgress.Visible = true;
            SetBusy(true, "Home refresh rate change is in progress (Home is restarting). Wait for confirmation.");
            SetHeadsetMutating(true);
            try
            {
                string args = FrequencySettings.BuildHelperArguments(frequencyHelperPath, connectionMode, "Apply", requestedHz, freq90Available);
                string raw = await Task.Run(delegate { return RunPowerShellJson(args, Path.GetDirectoryName(frequencyHelperPath), ChangeHelperTimeoutMs); });
                FrequencyModeReply reply = FrequencyModeReply.Parse(raw);
                if (reply.Success && (!IsHz(reply.HomeHz, requestedHz) || !IsHz(reply.PhysicalHz, requestedHz) || (reply.ConfiguredHz.HasValue && reply.ConfiguredHz != requestedHz)))
                {
                    reply.Success = false;
                    reply.Message = "The reply does not confirm the requested refresh rate in every observed value. " + reply.Message;
                }
                if (reply.Success) ShowFreqObserved(reply);
                else InvalidateFreq("Current refresh rate: confirm with the \"Refresh status\" button");
                ShowFreqReply(reply, true);
            }
            catch (Exception ex)
            {
                InvalidateFreq("Current refresh rate: confirm with the \"Refresh status\" button");
                freqResult.ForeColor = Theme.Danger;
                freqResult.Text = PairWifiHint.Append(ex.Message);
            }
            finally { freqProgress.Visible = false; SetHeadsetMutating(false); SetBusy(false); }
        }

        // ------------------------------------------------------------------
        // Tab 2 Logic: Power mode presets + Reapply
        // ------------------------------------------------------------------
        private async Task LoadReapplyAsync()
        {
            reapplyLoading = true; UpdateBusyState();
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("power_reapply.py", "power mode option", "--action status"); });
                object value;
                energyReapply.Checked = result.TryGetValue("enabled", out value) && value is bool && (bool)value;
            }
            catch (Exception error) { powerStatus.Text = "The power mode option could not be read: " + error.Message; }
            finally { reapplyLoading = false; UpdateBusyState(); }
        }

        // The option lives with the other session options; the words under it come from the layer's own files.
        private async Task LoadExtremeAsync()
        {
            extremeLoading = true; UpdateBusyState();
            try
            {
                Dictionary<string, object> options = await Task.Run(delegate { return RunPython("session_options.py", "session options", "--action status"); });
                object value;
                extremeSavings.Checked = options.TryGetValue("extreme_savings", out value) && value is bool && (bool)value;
                Dictionary<string, object> words = await Task.Run(delegate { return RunPython("extreme_savings.py", "extreme saving", "--action status"); });
                extremeNote.Text = ExtremeSavings.Text(words, "detail");
            }
            catch (Exception error) { powerStatus.Text = "The option to save more power could not be read: " + error.Message; }
            finally { extremeLoading = false; UpdateBusyState(); }
        }

        private async Task SaveExtremeAsync()
        {
            bool wanted = extremeSavings.Checked;
            extremeLoading = true;
            SetBusy(true, "Wait for the headset to confirm before closing.");
            try
            {
                bool saved = false;
                try
                {
                    string payload = "{\\\"extreme_savings\\\":" + (wanted ? "true" : "false") + "}";
                    await Task.Run(delegate { return RunPython("session_options.py", "session options", "--action set --values \"" + payload + "\""); });
                    saved = true;
                    powerStatus.Text = wanted ? ExtremeSavings.OnText : ExtremeSavings.OffText;
                    if (wanted) extremeNote.Text = "";
                }
                catch (Exception error)
                {
                    extremeSavings.Checked = !wanted;
                    powerStatus.Text = "Not saved: " + error.Message;
                }
                // Unticking puts everything back now, not at the next minute (the minute does not run while this window is
                // open). The option is saved by then: if the putting back fails the box stays unticked and says so.
                // A round in progress is asked to stop first, and waited for.
                if (saved && !wanted)
                {
                    Dictionary<string, object> after = await ExtremeSavings.RunAsync(folder, stateFolder, "restore", false, String.Equals(connectionMode, "USB", StringComparison.OrdinalIgnoreCase), 600000, true);
                    if (after == null) extremeNote.Text = "Extreme saving is off, but it could not put everything back yet. It is still saved and is tried again when the Manager is open.";
                    else extremeNote.Text = ExtremeSavings.Text(after, "detail");
                }
            }
            finally { extremeLoading = false; SetBusy(false); }
        }

        private async Task SaveReapplyAsync()
        {
            bool wanted = energyReapply.Checked;
            reapplyLoading = true; UpdateBusyState();
            try
            {
                string current = wanted && PowerReapply.SafeArgument(CurrentSerial) && PowerReapply.SafeArgument(CurrentBoot) ? " --serial " + CurrentSerial + " --boot " + CurrentBoot : "";
                await Task.Run(delegate { return RunPython("power_reapply.py", "power mode option", "--action set --enabled " + (wanted ? "1" : "0") + current); });
                powerStatus.Text = wanted ? PowerReapply.OnText : PowerReapply.OffText;
            }
            catch (Exception error)
            {
                energyReapply.Checked = !wanted;
                powerStatus.Text = "Not saved: " + error.Message;
            }
            finally { reapplyLoading = false; UpdateBusyState(); }
        }

        private static string EnergyName(string prof)
        {
            int idx = Array.IndexOf(EnergyProfiles, prof);
            return idx < 0 ? null : EnergyNames[idx];
        }

        private string ShowEnergyReading(Dictionary<string, object> result)
        {
            object value;
            string prof = result != null && result.TryGetValue("profile", out value) && value != null ? Convert.ToString(value) : "unknown";
            string name = EnergyName(prof);
            energyState.Text = HeadsetOptions.PowerReadingText(result ?? new Dictionary<string, object>(), name);
            energyObservedKnown = true;
            energyObservedProfile = prof;
            if (name != null) energyMode.SelectedIndex = Array.IndexOf(EnergyProfiles, prof);
            energyApply.Enabled = !busy && EnergyPending();
            return prof;
        }

        private async Task<string> ReadEnergyCoreAsync()
        {
            energyState.Text = "On the headset now: reading…";
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("energy_profile.py", "power mode", "--action read"); });
                return ShowEnergyReading(result);
            }
            catch (Exception error)
            {
                energyObservedKnown = false;
                energyObservedProfile = null;
                energyState.Text = "On the headset now: could not be read. " + error.Message;
                energyApply.Enabled = !busy && EnergyPending();
                return null;
            }
        }

        private async Task ReadEnergyAsync()
        {
            if (busy) return;
            string prev = powerStatus.Text;
            SetBusy(true, "Wait for the power mode reading to finish before closing.");
            powerStatus.Text = "Reading the power mode from the headset…";
            await ReadEnergyCoreAsync();
            if (powerStatus.Text == "Reading the power mode from the headset…") powerStatus.Text = prev;
            SetBusy(false);
        }

        private async Task ApplyEnergyAsync()
        {
            if (busy) return;
            string wanted = EnergyProfiles[Math.Max(0, energyMode.SelectedIndex)];
            SetBusy(true, "Power mode is being applied on the headset. Wait for confirmation before closing.");
            SetHeadsetMutating(true);
            try
            {
            string companionNote = null;
            immersionLevel = null; immersionBefore = null;
            if (wanted == "ultra_eco" || wanted == "eco" || wanted == "default")
            {
                string stopped = wanted == "default" ? await PrepareDefaultAsync() : await PrepareUltraEcoAsync(wanted);
                if (stopped == "") { SetBusy(false); return; }
                companionNote = stopped;
            }
            powerStatus.Text = "Applying… this can take a minute and a half.";
            Dictionary<string, object> result = null;
            string failure = null;
            string immArg = immersionLevel.HasValue ? " --immersion " + immersionLevel.Value : "";
            Task<Dictionary<string, object>> applying = Task.Run(delegate { return RunPython("energy_profile.py", "power mode", "--action apply --profile " + wanted + immArg, timeoutMs: ChangeHelperTimeoutMs); });
            Task slowNotice = Task.Delay(100000).ContinueWith(delegate
            {
                if (!applying.IsCompleted && !IsDisposed) powerStatus.Text = HeadsetOptions.SlowApplyText;
            }, TaskScheduler.FromCurrentSynchronizationContext());
            try { result = await applying; }
            catch (Exception error) { failure = error.Message; }
            string now = await ReadEnergyCoreAsync();
            if (failure != null) powerStatus.Text = PairWifiHint.Append(failure);
            else
            {
                TakeIdentity(result);
                object value;
                string prof = result.TryGetValue("profile", out value) && value != null ? Convert.ToString(value) : wanted;
                string text = (EnergyName(prof) ?? prof) + " applied";
                text += now == prof ? ", confirmed on the headset." : ". Reading the mode back from the headset did not confirm it.";
                if (result.TryGetValue("immersion_error", out value) && value != null) text += " Immersion Adjustment could not be set: " + Convert.ToString(value);
                else if (immersionLevel.HasValue)
                {
                    ModeChanges changes = ModeChanges.Load(stateFolder, CurrentSerial);
                    if (immersionLevel.Value == 2) changes.NoteImmersion(immersionBefore); else changes.Immersion = null;
                    changes.Save(stateFolder, CurrentSerial);
                }
                if (companionNote != null) text += " " + companionNote;
                else if (result.TryGetValue("companion_hint", out value) && value != null) text += " " + Convert.ToString(value);
                powerStatus.Text = text;
                SetHeadsetMutating(false);
                SetBusy(false);
                if (now == prof && PowerModeApplied != null) PowerModeApplied(prof);
                if (prof != "default") await AskReapplyOnceAsync(EnergyName(prof) ?? prof);
                return;
            }
            SetBusy(false);
            }
            finally { SetHeadsetMutating(false); }
        }

        private async Task AskReapplyOnceAsync(string modeName)
        {
            try
            {
                Dictionary<string, object> option = await Task.Run(delegate { return RunPython("power_reapply.py", "power mode option", "--action status"); });
                object value;
                if (option.TryGetValue("asked", out value) && value is bool && (bool)value) return;
                bool wanted;
                using (PowerRestartDialog ask = new PowerRestartDialog(modeName, true)) wanted = ask.ShowDialog(this) == DialogResult.Yes;
                string current = wanted && PowerReapply.SafeArgument(CurrentSerial) && PowerReapply.SafeArgument(CurrentBoot) ? " --serial " + CurrentSerial + " --boot " + CurrentBoot : "";
                await Task.Run(delegate { return RunPython("power_reapply.py", "power mode option", "--action set --enabled " + (wanted ? "1" : "0") + current); });
                reapplyLoading = true; energyReapply.Checked = wanted; reapplyLoading = false;
            }
            catch (Exception) { }
        }

        // Which headset and which start of it a reply came from. The window may have opened before the main one had read it, and
        // applying a mode can restart the headset.
        private void TakeIdentity(Dictionary<string, object> reply)
        {
            object part, serial, boot;
            Dictionary<string, object> headset = reply != null && reply.TryGetValue("headset", out part) ? part as Dictionary<string, object> : null;
            if (headset == null || !headset.TryGetValue("serial", out serial) || !headset.TryGetValue("boot", out boot)) return;
            CurrentSerial = Convert.ToString(serial); CurrentBoot = Convert.ToString(boot);
        }

        private async Task<string> PrepareDefaultAsync()
        {
            ModeChanges kept = ModeChanges.Load(stateFolder, CurrentSerial);
            bool unknownHeadset = String.IsNullOrEmpty(CurrentSerial);      // this window opened before the first reading of the headset
            if (kept.Empty && !unknownHeadset) return null;
            powerStatus.Text = "Reading what the power mode changed…";
            ModeChanges still, record;
            try
            {
                Dictionary<string, object> needs = await Task.Run(delegate { return RunPython("energy_profile.py", "power mode", "--action companions --profile default"); });
                TakeIdentity(needs);
                if (unknownHeadset) kept = ModeChanges.Load(stateFolder, CurrentSerial);
                if (kept.Empty) return null;
                object nowVal, item;
                Dictionary<string, object> now = needs.TryGetValue("now", out nowVal) ? nowVal as Dictionary<string, object> : null;
                if (now == null) return null;
                string renderingNow = now.TryGetValue("rendering", out item) && item != null ? Convert.ToString(item) : null;
                int? homeHzNow = now.TryGetValue("home_hz", out item) && item != null ? (int?)Convert.ToInt32(item) : null;
                int? immersionNow = now.TryGetValue("immersion", out item) && item != null ? (int?)Convert.ToInt32(item) : null;
                still = kept.Still(renderingNow, homeHzNow, immersionNow);
                record = kept.Kept(renderingNow, homeHzNow, immersionNow);
            }
            catch (Exception) { return null; }
            record.Save(stateFolder, CurrentSerial);
            if (still.Empty) return null;
            bool rendering, frequency;
            using (UltraEcoDialog confirm = new UltraEcoDialog(still))
            {
                if (confirm.ShowDialog(this) != DialogResult.OK) { powerStatus.Text = "Nothing was changed."; return ""; }
                rendering = confirm.Rendering; frequency = confirm.Frequency;
                if (confirm.Immersion) immersionLevel = still.Immersion;
            }
            int? homeHz = still.HomeHz; string renderMode = still.Rendering;
            if (still.Rendering != null && !rendering) record.Rendering = null;
            if (still.HomeHz.HasValue && !frequency) record.HomeHz = null;
            if (still.Immersion.HasValue && !immersionLevel.HasValue) record.Immersion = null;
            record.Save(stateFolder, CurrentSerial);
            string tools = Path.GetFullPath(Path.Combine(folder, "..", ".tools"));
            if (rendering)
            {
                powerStatus.Text = "Setting " + renderMode + " rendering. The headset restarts; this takes about 2 minutes.";
                string failure = null;
                try { await Task.Run(delegate { UltraEcoSteps.Rendering(tools, connectionMode, stateFolder, renderMode); }); }
                catch (Exception error) { failure = error.Message; }
                if (failure != null) { await ReadEnergyCoreAsync(); powerStatus.Text = PairWifiHint.Append("Default was not applied. " + failure); return ""; }
                record.Rendering = null; record.Save(stateFolder, CurrentSerial);
            }
            if (frequency)
            {
                powerStatus.Text = "Setting Home to " + homeHz + " Hz. Home restarts.";
                try { await Task.Run(delegate { UltraEcoSteps.Frequency(tools, connectionMode, stateFolder, homeHz.Value); }); }
                catch (Exception error) { return "Home was not set to " + homeHz + " Hz: " + error.Message; }
                record.HomeHz = null; record.Save(stateFolder, CurrentSerial);
            }
            return null;
        }

        private async Task<string> PrepareUltraEcoAsync(string wanted)
        {
            bool ultra = wanted == "ultra_eco";
            string name = ultra ? "Ultra eco" : "Eco";
            powerStatus.Text = "Reading what " + name + " still needs…";
            bool rendering, frequency, imm;
            long cpuMaxKhz = 0, gpuMaxHz = 0; string renderingNow = null; int? homeHzNow = null, immersionNow = null;
            try
            {
                Dictionary<string, object> needs = await Task.Run(delegate { return RunPython("energy_profile.py", "power mode", "--action companions --profile " + wanted); });
                TakeIdentity(needs);
                object limVal, nowVal;
                Dictionary<string, object> limits = needs.TryGetValue("limits", out limVal) ? limVal as Dictionary<string, object> : null;
                Dictionary<string, object> now = needs.TryGetValue("now", out nowVal) ? nowVal as Dictionary<string, object> : null;
                if (limits == null) throw new InvalidOperationException("The mode's limits could not be read.");
                cpuMaxKhz = Convert.ToInt64(limits["cpu_max_khz"]); gpuMaxHz = Convert.ToInt64(limits["gpu_max_hz"]);
                if (now != null)
                {
                    object item;
                    if (now.TryGetValue("rendering", out item) && item != null) renderingNow = Convert.ToString(item);
                    if (now.TryGetValue("home_hz", out item) && item != null) homeHzNow = Convert.ToInt32(item);
                    if (now.TryGetValue("immersion", out item) && item != null) immersionNow = Convert.ToInt32(item);
                }
                object value;
                rendering = needs.TryGetValue("rendering_needed", out value) && value is bool && (bool)value;
                frequency = needs.TryGetValue("home_72_needed", out value) && value is bool && (bool)value;
                imm = needs.TryGetValue("immersion_2_needed", out value) && value is bool && (bool)value;
            }
            catch (Exception error) { powerStatus.Text = PairWifiHint.Append("Not applied: " + error.Message); return ""; }
            if (!ultra) { rendering = false; frequency = false; }
            if (!rendering && !frequency && !imm) return null;
            using (UltraEcoDialog confirm = new UltraEcoDialog(name, rendering, frequency, imm, cpuMaxKhz, gpuMaxHz, renderingNow, homeHzNow, immersionNow))
            {
                // The status said "Reading…" while this window waited for an answer; say where the question is.
                powerStatus.Text = "Choose what " + name + " may change in the window that opened.";
                confirm.Shown += delegate { confirm.Activate(); };
                if (confirm.ShowDialog(this) != DialogResult.OK) { powerStatus.Text = "Nothing was changed."; return ""; }
                rendering = confirm.Rendering; frequency = confirm.Frequency;
                if (confirm.Immersion) { immersionLevel = 2; immersionBefore = immersionNow; }
            }
            ModeChanges changes = ModeChanges.Load(stateFolder, CurrentSerial);
            string tools = Path.GetFullPath(Path.Combine(folder, "..", ".tools"));
            if (rendering)
            {
                // Noted before the step: the headset can restart with the change made and not come back to say so. A note about a
                // change that was not made goes at the next Default, which reads what the headset has.
                changes.NoteRendering(renderingNow); changes.Save(stateFolder, CurrentSerial);
                powerStatus.Text = "Setting economy rendering. The headset restarts; this takes about 2 minutes.";
                string failure = null;
                try { await Task.Run(delegate { UltraEcoSteps.Rendering(tools, connectionMode, stateFolder); }); }
                catch (Exception error) { failure = error.Message; }
                if (failure != null) { await ReadEnergyCoreAsync(); powerStatus.Text = PairWifiHint.Append("Ultra eco was not applied. " + failure); return ""; }
            }
            if (frequency)
            {
                changes.NoteHomeHz(homeHzNow); changes.Save(stateFolder, CurrentSerial);
                powerStatus.Text = "Setting Home to 72 Hz. Home restarts.";
                try { await Task.Run(delegate { UltraEcoSteps.Frequency(tools, connectionMode, stateFolder); }); }
                catch (Exception error) { return "Home was not set to 72 Hz: " + error.Message; }
            }
            return null;
        }

        // ------------------------------------------------------------------
        // Shared Advanced Logic (Tabs 1 bottom, 2 right/profiles, 3 all)
        // ------------------------------------------------------------------
        private static Dictionary<string, object> AdvancedDefaults()
        {
            return new Dictionary<string, object> {
                { "wifi", "session_pcvr" }, { "pause_box_discovery", false },
                { "cpu_max_khz", 2361600 }, { "gpu_max_hz", 788000000 }, { "cpu_level", 4 }, { "gpu_level", 5 },
                { "render_scale", 100 }, { "immersion", 0 }, { "video_bit_rate_mbit", 8 }, { "picture_queue", "two" }
            };
        }

        private void ResetPerformanceToDefaults()
        {
            Dictionary<string, object> d = AdvancedDefaults();
            advLoading = true;
            cpu.Value = Math.Max(0, Array.IndexOf(CpuSteps, Number(d, "cpu_max_khz", 2361600)));
            gpu.Value = Math.Max(0, Array.IndexOf(GpuSteps, Number(d, "gpu_max_hz", 788000000)));
            cpuLevel.SelectedIndex = Math.Max(0, Math.Min(4, Number(d, "cpu_level", 4)));
            gpuLevel.SelectedIndex = Math.Max(0, Math.Min(5, Number(d, "gpu_level", 5)));
            advLoading = false;
            DescribeAdvanced();
            powerStatus.Text = "Default CPU/GPU limits shown. Press the \"Apply custom limits\" button to send them to the headset.";
        }

        private void ResetWifiToDefaults()
        {
            Dictionary<string, object> d = AdvancedDefaults();
            advLoading = true;
            string mode = Word(d, "wifi", "session_pcvr");
            pauseBox.Checked = String.Equals(Word(d, "pause_box_discovery", "False"), "True", StringComparison.OrdinalIgnoreCase);
            wifiNormal.Checked = mode == "normal";
            wifiAlways.Checked = mode == "always";
            wifiPcvr.Checked = mode == "session_pcvr";
            wifiSession.Checked = !wifiNormal.Checked && !wifiAlways.Checked && !wifiPcvr.Checked;
            bitRate.Value = Math.Max(2, Math.Min(24, Number(d, "video_bit_rate_mbit", 8)));
            queue.SelectedIndex = Math.Max(0, Array.IndexOf(QueueModes, Word(d, "picture_queue", "two")));
            advLoading = false;
            DescribeAdvanced();
            wifiStatus.Text = "Default Wi-Fi and PC picture values shown. Press the \"Apply Wi-Fi & video\" button to save them.";
        }

        private void ShowAdvanced(Dictionary<string, object> values)
        {
            advLoading = true;
            string mode = Word(values, "wifi", "session_pcvr");
            pauseBox.Checked = String.Equals(Word(values, "pause_box_discovery", "False"), "True", StringComparison.OrdinalIgnoreCase);
            wifiNormal.Checked = mode == "normal";
            wifiAlways.Checked = mode == "always";
            wifiPcvr.Checked = mode == "session_pcvr";
            wifiSession.Checked = !wifiNormal.Checked && !wifiAlways.Checked && !wifiPcvr.Checked;
            cpu.Value = Math.Max(0, Array.IndexOf(CpuSteps, Number(values, "cpu_max_khz", 2361600)));
            gpu.Value = Math.Max(0, Array.IndexOf(GpuSteps, Number(values, "gpu_max_hz", 788000000)));
            cpuLevel.SelectedIndex = Math.Max(0, Math.Min(4, Number(values, "cpu_level", 4)));
            gpuLevel.SelectedIndex = Math.Max(0, Math.Min(5, Number(values, "gpu_level", 5)));
            scale.Value = Math.Max(50, Math.Min(100, Number(values, "render_scale", 100)));
            immersion.SelectedIndex = Math.Max(0, Math.Min(2, Number(values, "immersion", 0)));
            bitRate.Value = Math.Max(2, Math.Min(24, Number(values, "video_bit_rate_mbit", 8)));
            queue.SelectedIndex = Math.Max(0, Array.IndexOf(QueueModes, Word(values, "picture_queue", "two")));
            advLoading = false;
            DescribeAdvanced();
            UpdateImmersionNote();
        }

        private Dictionary<string, object> ChosenAdvanced()
        {
            return new Dictionary<string, object> {
                { "wifi", wifiNormal.Checked ? "normal" : wifiAlways.Checked ? "always" : wifiPcvr.Checked ? "session_pcvr" : "session" },
                { "pause_box_discovery", pauseBox.Checked },
                { "cpu_max_khz", CpuSteps[cpu.Value] }, { "gpu_max_hz", GpuSteps[gpu.Value] },
                { "cpu_level", cpuLevel.SelectedIndex }, { "gpu_level", gpuLevel.SelectedIndex },
                { "render_scale", scale.Value }, { "immersion", Math.Max(0, immersion.SelectedIndex) },
                { "video_bit_rate_mbit", bitRate.Value }, { "picture_queue", QueueModes[Math.Max(0, queue.SelectedIndex)] }
            };
        }

        private void DescribeAdvanced()
        {
            cpuValue.Text = (CpuSteps[cpu.Value] / 1000.0).ToString("0", CultureInfo.InvariantCulture) + " MHz" + NotTried("cpu_max_khz:" + CpuSteps[cpu.Value]);
            gpuValue.Text = (GpuSteps[gpu.Value] / 1000000.0).ToString("0", CultureInfo.InvariantCulture) + " MHz" + NotTried("gpu_max_hz:" + GpuSteps[gpu.Value]);
            scaleValue.Text = scale.Value + "%" + NotTried("render_scale:" + scale.Value);
            bitRateValue.Text = bitRate.Value + " Mbit/s" + NotTried("video_bit_rate_mbit:" + bitRate.Value);
            levelTag.Text = tried.Contains("levels:" + cpuLevel.SelectedIndex + "," + gpuLevel.SelectedIndex) ? "" : "not tried";
        }

        private string NotTried(string key) { return tried.Contains(key) ? "" : "\nnot tried"; }

        private void UpdateImmersionNote()
        {
            if (!observedImmersion.HasValue && immersionUnset)
            {
                immersionNote.Text = immersion.SelectedIndex < 0
                    ? "No level was ever chosen on this headset. Choose one here, or apply only the picture size."
                    : busy ? "Sending your choice\u2026" : "Press the \"Apply Home appearance\" button to send your choice.";
                immersionNote.ForeColor = immersion.SelectedIndex < 0 ? Theme.Muted : Theme.Warning;
            }
            else if (!observedImmersion.HasValue)
            {
                immersionNote.Text = immersionReadFailed
                    ? "Could not read the headset. Reopen this window or switch to Wi-Fi & Diagnostics to try again."
                    : "Reading the headset\u2026";
                immersionNote.ForeColor = immersionReadFailed ? Theme.Warning : Theme.Muted;
            }
            else if (immersion.SelectedIndex >= 0 && observedImmersion.Value != immersion.SelectedIndex)
            {
                immersionNote.Text = "Headset now has level " + observedImmersion.Value + " (selected: " + immersion.SelectedIndex + ")." + (busy ? " Sending your choice\u2026" : " Press the \"Apply Home appearance\" button to send your choice.");  // it asked to press Apply while applying
                immersionNote.ForeColor = Theme.Warning;
            }
            else
            {
                immersionNote.Text = "0 shows your room; higher levels show the headset's chosen environment. Changes live after Apply.";
                immersionNote.ForeColor = Theme.Muted;
            }
        }

        private Dictionary<string, object> ChosenScope(string scope)
        {
            if (scope == "home")
            {
                Dictionary<string, object> home = new Dictionary<string, object> { { "render_scale", scale.Value } };
                if (immersion.SelectedIndex >= 0) home["immersion"] = immersion.SelectedIndex;
                return home;
            }
            if (scope == "performance")
            {
                return new Dictionary<string, object> {
                    { "cpu_max_khz", CpuSteps[cpu.Value] }, { "gpu_max_hz", GpuSteps[gpu.Value] },
                    { "cpu_level", cpuLevel.SelectedIndex }, { "gpu_level", gpuLevel.SelectedIndex }
                };
            }
            if (scope == "wifi")
            {
                return new Dictionary<string, object> {
                    { "wifi", wifiNormal.Checked ? "normal" : wifiAlways.Checked ? "always" : wifiPcvr.Checked ? "session_pcvr" : "session" },
                    { "pause_box_discovery", pauseBox.Checked },
                    { "video_bit_rate_mbit", bitRate.Value }, { "picture_queue", QueueModes[Math.Max(0, queue.SelectedIndex)] }
                };
            }
            return ChosenAdvanced();
        }

        private string AdvancedValuesArgument(Dictionary<string, object> values = null)
        {
            return "--values \"" + json.Serialize(values ?? ChosenAdvanced()).Replace("\"", "\\\"") + "\"";
        }

        private void FillProfiles(Dictionary<string, object> result, string selected)
        {
            object value;
            profile.Items.Clear();
            System.Collections.IEnumerable names = result.TryGetValue("names", out value) ? value as System.Collections.IEnumerable : null;
            if (names != null) foreach (object name in names) profile.Items.Add(Convert.ToString(name));
            profile.Text = selected ?? "";
        }

        private async Task EnsureAdvancedLoadedAsync()
        {
            if (advLimitsLoaded) return;
            advLimitsLoaded = true;
            try
            {
                Dictionary<string, object> limits = await Task.Run(delegate { return RunPython("advanced_cli.py", "advanced settings", "--action limits"); });
                Dictionary<string, object> current = Part(limits, "current");
                if (current != null) ShowAdvanced(current);
                FillProfiles(await Task.Run(delegate { return RunPython("advanced_cli.py", "advanced settings", "--action profiles"); }), null);
            }
            catch (Exception error) { SetAdvancedStatus(error.Message); }
        }

        private void ShowAdvancedState(Dictionary<string, object> state)
        {
            object value;
            List<string> speeds = new List<string>();
            System.Collections.IEnumerable list = state.TryGetValue("cpu_max_khz", out value) ? value as System.Collections.IEnumerable : null;
            if (list != null) foreach (object item in list) { string t = (Convert.ToDouble(item, CultureInfo.InvariantCulture) / 1000.0).ToString("0", CultureInfo.InvariantCulture); if (!speeds.Contains(t)) speeds.Add(t); }
            nowCpu.Text = speeds.Count == 0 ? "Not read" : String.Join(" / ", speeds.ToArray()) + " MHz";
            Dictionary<string, object> wifi = Part(state, "wifi");
            bool awake = wifi != null && wifi.TryGetValue("low_latency", out value) && value is bool && (bool)value;
            nowWifi.Text = wifi == null ? "Not read" : awake ? "Low latency" : "Normal";
            nowWifi.ForeColor = awake ? Theme.Good : Theme.Ink;
            Dictionary<string, object> ping = Part(state, "ping");
            nowPing.Text = ping == null ? "Not read" : ping.ContainsKey("needs_wifi") ? "Needs Wi-Fi" : Number(ping, "answered", 0) == 0 ? "No answer" : Number(ping, "median_ms", 0) + " ms, worst " + Number(ping, "max_ms", 0);
            if (state.TryGetValue("immersion", out value) && value != null)
            {
                int level = Convert.ToInt32(value, CultureInfo.InvariantCulture);
                observedImmersion = level;
                immersionReadFailed = immersionUnset = false;
                nowImmersion.Text = level.ToString(CultureInfo.InvariantCulture);
                // The list used to open at the level saved on this PC (0) while the headset had 2, so
                // Apply Home appearance after changing only the picture size changed the immersion too. Until the person
                // picks a level, the list shows the one the headset has.
                if (!immersionChosen && level >= 0 && level < immersion.Items.Count)
                {
                    advLoading = true; immersion.SelectedIndex = level; advLoading = false;
                }
            }
            else
            {
                observedImmersion = null;
                immersionUnset = state.TryGetValue("immersion_unset", out value) && value is bool && (bool)value;
                immersionReadFailed = !immersionUnset;
                nowImmersion.Text = immersionUnset ? "Not chosen yet" : "Not read";
                if (immersionUnset && !immersionChosen) { advLoading = true; immersion.SelectedIndex = -1; advLoading = false; }
            }
            UpdateImmersionNote();
            UpdateBusyState();
            Dictionary<string, object> battery = Part(state, "battery");
            if (battery != null)
            {
                bool pwr = battery.TryGetValue("on_external_power", out value) && value is bool && (bool)value;
                nowBattery.Text = (battery.TryGetValue("level", out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) + "%" : "Not read") + (pwr ? " · on power" : " · on battery");
                nowTemperature.Text = battery.TryGetValue("temperature_c", out value) && value != null ? Convert.ToDouble(value, CultureInfo.InvariantCulture).ToString("0.0", CultureInfo.InvariantCulture) + " °C" : "Not read";
            }
        }

        internal static string FormatHomeEye(Dictionary<string, object> home)
        {
            if (home == null) return "Unknown";
            object value;
            string eye = home.TryGetValue("eye", out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : "";
            if (eye.Length > 0 && eye != "0x0") return eye.Replace("x", " × ") + " pixels";
            if (home.TryGetValue("render_scale", out value) && value != null)
            {
                try
                {
                    double scaleVal = Convert.ToDouble(value, CultureInfo.InvariantCulture);
                    if (scaleVal > 0.0)
                    {
                        double pct = scaleVal <= 2.5 ? scaleVal * 100.0 : scaleVal;
                        return "Scale " + Math.Round(pct).ToString("0", CultureInfo.InvariantCulture) + "% (Home idle)";
                    }
                }
                catch (Exception) { }
            }
            return "Unknown";
        }

        private void ShowHomeReading(Dictionary<string, object> home)
        {
            object value;
            nowGpu.Text = home.TryGetValue("gpu_max_hz", out value) && value != null ? (Convert.ToDouble(value, CultureInfo.InvariantCulture) / 1000000.0).ToString("0", CultureInfo.InvariantCulture) + " MHz" : "Unknown";
            nowEye.Text = FormatHomeEye(home);
        }

        private async Task ReadAdvancedStateAsync()
        {
            if (busy || advReading || IsDisposed) return;
            advReading = true;
            if (!observedImmersion.HasValue) { immersionReadFailed = false; UpdateImmersionNote(); }
            try { ShowAdvancedState(await Task.Run(delegate { return RunPython("advanced_cli.py", "advanced settings", "--action state"); })); }
            catch (Exception error)
            {
                if (!IsDisposed)
                {
                    if (!observedImmersion.HasValue) { immersionReadFailed = true; UpdateImmersionNote(); }
                    foreach (Label l in new Label[] { nowCpu, nowWifi, nowPing, nowImmersion, nowBattery, nowTemperature, nowGpu, nowEye }) l.Text = "Not read";
                    if (!busy) wifiStatus.Text = PairWifiHint.Append("Could not read the headset: " + error.Message);
                }
            }
            finally { advReading = false; }
        }

        private async Task ReadHomeAsync()
        {
            if (busy) return;
            SetBusy(true, "Wait for Home to finish reading before closing.");
            wifiStatus.Text = "Reading from Home… the headset wakes up; this can take a minute.";
            try
            {
                Task<Dictionary<string, object>> reading = Task.Run(delegate { return RunPython("advanced_cli.py", "advanced settings", "--action read-home",
                    // The owner bounds each attempt. A second attempt can start after
                    // 110 seconds. Killing its tree at 120 s skips session cleanup.
                    timeoutMs: 0); });
                Task slowNotice = Task.Delay(100000).ContinueWith(delegate { if (!reading.IsCompleted && !IsDisposed) wifiStatus.Text = "Still reading. Home was slow to answer; asking again…"; }, TaskScheduler.FromCurrentSynchronizationContext());
                ShowHomeReading(await reading);
                wifiStatus.Text = "Read from Home. No setting was changed.";
            }
            catch (Exception error) { nowGpu.Text = nowEye.Text = "Not read"; wifiStatus.Text = PairWifiHint.Append("Not read: " + error.Message); }
            finally { SetBusy(false); }
        }

        private async Task ApplyAdvancedScopeAsync(string scope)
        {
            if (busy) return;
            Dictionary<string, object> payload = ChosenScope(scope);
            string arguments = "--action apply --scope " + scope + " " + AdvancedValuesArgument(payload);
            Label statusLabel = scope == "home" ? displayAdvStatus : scope == "performance" ? powerStatus : wifiStatus;
            string busyReason = scope == "wifi"
                ? "Saving Wi-Fi and PC video settings."
                : scope == "home"
                    ? "Applying Home appearance to the headset. Wait for confirmation before closing."
                    : "Applying custom CPU/GPU limits to the headset. Wait for confirmation before closing.";
            string workingText = scope == "wifi"
                ? "Saving Wi-Fi and PC video settings…"
                : scope == "home"
                    ? "Applying Home appearance to the headset…"
                    : "Applying custom CPU/GPU limits… this can take a minute and a half.";
            SetBusy(true, busyReason);
            statusLabel.Text = workingText;
            if (scope == "home") UpdateImmersionNote();  // say it is sending, not "Press Apply"
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("advanced_cli.py", "advanced settings", arguments, timeoutMs: ChangeHelperTimeoutMs); });
                object value;
                bool confirmed = result.TryGetValue("confirmed", out value) && value is bool && (bool)value;
                Dictionary<string, object> state = Part(result, "state");
                if (state != null) ShowAdvancedState(state);
                Dictionary<string, object> home = Part(result, "home");
                if (home != null) ShowHomeReading(home);
                if (scope == "wifi")
                {
                    AppliedWifiMode = Convert.ToString(payload["wifi"]);
                    // Another choice can keep the Wi-Fi awake whatever was saved here, so say what happens now.
                    statusLabel.Text = "Saved Wi-Fi and PC video settings." + (result.TryGetValue("wifi_now", out value) && value is string ? " " + (string)value : "");
                }
                else if (scope == "home")
                {
                    statusLabel.Text = confirmed
                        ? "Home appearance applied and confirmed on the headset. CPU/GPU and Wi-Fi settings were not changed."
                        : "Sent Home appearance, but reading the values back from the headset did not confirm them.";
                }
                else
                {
                    await ReadEnergyCoreAsync();
                    statusLabel.Text = confirmed
                        ? "Custom CPU/GPU limits applied and confirmed on the headset. Home appearance and Wi-Fi settings were not changed."
                        : "Sent custom limits, but reading the values back from the headset did not confirm them.";
                }
            }
            catch (Exception error) { statusLabel.Text = PairWifiHint.Append("Not applied: " + error.Message); }
            finally { SetBusy(false); if (scope == "home") UpdateImmersionNote(); }
        }

        private async Task TestConnectionAsync()
        {
            if (testing)
            {
                try
                {
                    if (String.IsNullOrEmpty(testStopFile)) throw new InvalidOperationException("No active cancellation signal file.");
                    Directory.CreateDirectory(Path.GetDirectoryName(testStopFile));
                    File.WriteAllText(testStopFile, "stop", Encoding.UTF8);
                    testCancelRequested = true;
                    testBtn.Enabled = false;
                    testBtn.Text = "Cancelling…";
                    wifiStatus.Text = "Cancellation requested. Waiting for the test to stop and confirm lock release…";
                }
                catch (Exception error)
                {
                    testCancelRequested = false;
                    testBtn.Enabled = true;
                    testBtn.Text = "Cancel test";
                    wifiStatus.Text = "Could not request cancellation: " + error.Message;
                }
                return;
            }
            if (busy) return;
            testing = true;
            testStopFile = Path.Combine(stateFolder, "advanced-test-stop-" + Guid.NewGuid().ToString("N") + ".flag");
            string arguments = "--action test --progress --stop-file " + LauncherForm.Quote(testStopFile) + " " + AdvancedValuesArgument();
            testBtn.Text = "Cancel test";
            testProgress.Visible = true;
            SetBusy(true, "Connection test is running. Press the \"Cancel test\" button or wait for it to finish before closing.");
            wifiStatus.Text = "Starting connection test… about a minute and a half (press the \"Cancel test\" button to stop safely).";
            Action<string> progress = delegate(string detail)
            {
                if (IsDisposed || Disposing) return;
                BeginInvoke((Action)delegate { if (!IsDisposed && testing && !testCancelRequested) wifiStatus.Text = detail; });
            };
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("advanced_cli.py", "connection test", arguments, progress, 300000); });
                Dictionary<string, object> before = Part(result, "before"), after = Part(result, "test");
                testBefore.Text = Milliseconds(before, "median_ms"); testAfter.Text = Milliseconds(after, "median_ms");
                testBeforeWorst.Text = Milliseconds(before, "worst_one_in_ten_ms"); testAfterWorst.Text = Milliseconds(after, "worst_one_in_ten_ms");
                testBeforeDrops.Text = AdvancedSettings.Drops(before); testAfterDrops.Text = AdvancedSettings.Drops(after);
                bool lockReleaseFailed = result != null && result.ContainsKey("lock_released") && result["lock_released"] is bool && !(bool)result["lock_released"];
                wifiStatus.Text = AdvancedSettings.Verdict(before, after) + (lockReleaseFailed
                    ? " Warning: releasing the temporary Wi-Fi lock was not confirmed. Use the \"Take back headset control\" button if needed."
                    : " Nothing was left changed on the headset.");
            }
            catch (OperationCanceledException error) { wifiStatus.Text = error.Message; }
            catch (Exception error) { wifiStatus.Text = PairWifiHint.Append("Not measured: " + error.Message); }
            finally
            {
                try { if (!String.IsNullOrEmpty(testStopFile) && File.Exists(testStopFile)) File.Delete(testStopFile); }
                catch (IOException) { } catch (UnauthorizedAccessException) { }
                testStopFile = null; testing = false; testCancelRequested = false; testProgress.Visible = false; testBtn.Text = "Test the connection";
                SetBusy(false);
            }
        }

        private async Task SaveProfileAsync()
        {
            string name = profile.Text.Trim();
            if (busy) return;
            if (name.Length == 0) { powerStatus.Text = "Type a name for the profile first."; return; }
            string[] arguments = { "--action", "profiles", "--save", name, "--values", json.Serialize(ChosenAdvanced()) };
            SetBusy(true, "Wait for the profile to finish saving.");
            try { FillProfiles(await Task.Run(delegate { return RunPython("advanced_cli.py", "profiles", arguments); }), name); powerStatus.Text = "Profile saved: " + name + "."; }
            catch (Exception error) { powerStatus.Text = "Not saved: " + error.Message; }
            finally { SetBusy(false); }
        }

        private async Task DeleteProfileAsync()
        {
            string name = profile.Text.Trim();
            if (busy || name.Length == 0 || !profile.Items.Contains(name)) { if (!busy) powerStatus.Text = "Choose a saved profile to delete."; return; }
            string[] arguments = { "--action", "profiles", "--delete", name };
            SetBusy(true, "Wait for the profile to finish deleting.");
            try { FillProfiles(await Task.Run(delegate { return RunPython("advanced_cli.py", "profiles", arguments); }), null); powerStatus.Text = "Profile deleted: " + name + "."; }
            catch (Exception error) { powerStatus.Text = "Not deleted: " + error.Message; }
            finally { SetBusy(false); }
        }

        private static bool ScopeDiffers(Dictionary<string, object> before, Dictionary<string, object> after)
        {
            foreach (KeyValuePair<string, object> kv in after)
            {
                object prev;
                if (!before.TryGetValue(kv.Key, out prev) || !String.Equals(Convert.ToString(prev, CultureInfo.InvariantCulture), Convert.ToString(kv.Value, CultureInfo.InvariantCulture), StringComparison.Ordinal))
                    return true;
            }
            return false;
        }

        private async Task LoadProfileAsync()
        {
            string name = Convert.ToString(profile.SelectedItem);
            if (busy || String.IsNullOrEmpty(name)) return;
            string[] arguments = { "--action", "profiles", "--load", name };
            SetBusy(true, "Wait for the profile to load.");
            try
            {
                Dictionary<string, object> beforeHome = ChosenScope("home");
                Dictionary<string, object> beforePerf = ChosenScope("performance");
                Dictionary<string, object> beforeWifi = ChosenScope("wifi");
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("advanced_cli.py", "profiles", arguments); });
                Dictionary<string, object> values = Part(result, "values");
                if (values != null) ShowAdvanced(values);
                // The profile's level is the person's choice: the next reading of the headset must not put its own there.
                if (values != null && values.ContainsKey("immersion")) immersionChosen = true;
                List<string> changedTabs = new List<string>();
                if (ScopeDiffers(beforeHome, ChosenScope("home"))) changedTabs.Add("Display & Refresh");
                if (ScopeDiffers(beforePerf, ChosenScope("performance"))) changedTabs.Add("Power & Performance");
                if (ScopeDiffers(beforeWifi, ChosenScope("wifi"))) changedTabs.Add("Wi-Fi & Diagnostics");
                string msg = changedTabs.Count > 0
                    ? "Profile shown: " + name + ". Unapplied changes on: " + String.Join(", ", changedTabs.ToArray()) + ". Press the \"Apply\" button on those tabs."
                    : "Profile shown: " + name + ". It matches the values already shown.";
                SetAdvancedStatus(msg);
            }
            catch (Exception error) { powerStatus.Text = "Not loaded: " + error.Message; }
            finally { SetBusy(false); }
        }

        // ------------------------------------------------------------------
        // Tab 4 Logic: Headset Care
        // ------------------------------------------------------------------
        private static string FormatTemp(Dictionary<string, object> data, string key)
        {
            object v;
            if (data == null || !data.TryGetValue(key, out v) || v == null) return "\u2013";
            return Convert.ToDouble(v, CultureInfo.InvariantCulture).ToString("0.0", CultureInfo.InvariantCulture) + " \u00b0C";
        }

        private static string FormatSleepLabel(int seconds)
        {
            if (seconds <= 0) return "Never";
            if (seconds % 3600 == 0) return (seconds / 3600) + (seconds == 3600 ? " hour" : " hours");
            if (seconds % 60 == 0) return (seconds / 60) + (seconds == 60 ? " minute" : " minutes");
            return seconds + " s";
        }

        private void ApplyCareStatusToUi(Dictionary<string, object> result)
        {
            if (result == null) return;
            careLoading = true;
            try
            {
                careNeedsAttention = result.ContainsKey("needs_attention") && result["needs_attention"] is bool && (bool)result["needs_attention"];
                Dictionary<string, object> cfg = Part(result, "config");
                if (cfg != null)
                {
                    careSavedPanelsOff = cfg.ContainsKey("panels_always_off") && cfg["panels_always_off"] is bool && (bool)cfg["panels_always_off"];
                    careSavedAlwaysOn = cfg.ContainsKey("always_on") && cfg["always_on"] is bool && (bool)cfg["always_on"];
                    panelsOffLoading = true;
                    try { carePanelsAlwaysOff.Checked = careSavedPanelsOff; }
                    finally { panelsOffLoading = false; }
                    careAlwaysOn.Checked = careSavedAlwaysOn;
                    int wm = Number(cfg, "warmup_minutes", 3);
                    int wmIdx = Array.IndexOf(WarmupMinutes, wm);
                    careWarmupDuration.SelectedIndex = wmIdx < 0 ? 1 : wmIdx;
                    careWarmupPanels.Checked = cfg.ContainsKey("warmup_with_panels") && cfg["warmup_with_panels"] is bool && (bool)cfg["warmup_with_panels"];
                }
                bool reachable = result.ContainsKey("headset_reachable") && result["headset_reachable"] is bool && (bool)result["headset_reachable"];
                Dictionary<string, object> live = Part(result, "live");
                if (reachable && live != null)
                {
                    Dictionary<string, object> th = Part(live, "thermals");
                    Dictionary<string, object> batt = Part(live, "battery");
                    Dictionary<string, object> wifi = Part(live, "wifi");
                    careNowVisor.Text = FormatTemp(th, "visor_c");
                    careNowSoc.Text = FormatTemp(th, "cpu_c") + " / " + FormatTemp(th, "gpu_c");
                    string pwr = batt != null && batt.ContainsKey("ac_powered") && batt["ac_powered"] is bool && (bool)batt["ac_powered"] ? "AC power"
                        : batt != null && batt.ContainsKey("usb_powered") && batt["usb_powered"] is bool && (bool)batt["usb_powered"] ? "USB power"
                        : "Battery";
                    careNowBattery.Text = batt != null && batt.ContainsKey("level") && batt["level"] != null
                        ? Number(batt, "level", 0) + "% \u00b7 " + FormatTemp(batt, "temperature_c") + " \u00b7 " + pwr
                        : pwr;
                    careNowPanels.Text = Word(live, "power_mode", "Unknown") + " (" + Word(live, "wakefulness", "Unknown") + ")";
                    int sleepS = Number(live, "sleep_shutdown_s", 21600);
                    careNowSleep.Text = FormatSleepLabel(sleepS);
                    bool heldByMgr = wifi != null && wifi.ContainsKey("held_by_manager") && wifi["held_by_manager"] is bool && (bool)wifi["held_by_manager"];
                    bool lowLat = wifi != null && wifi.ContainsKey("low_latency") && wifi["low_latency"] is bool && (bool)wifi["low_latency"];
                    careNowWifi.Text = heldByMgr ? "Held by Manager" : lowLat ? "Active" : "Normal";
                    careAlwaysOnState.Text = "Headset now: Shut down in sleep = " + FormatSleepLabel(sleepS) + " \u00b7 Power = " + pwr;
                    careWarmupLive.Text = "Visor " + FormatTemp(th, "visor_c") + " \u00b7 CPU " + FormatTemp(th, "cpu_c") + " \u00b7 Panels " + Word(live, "power_mode", "Unknown");
                }
                else
                {
                    foreach (Label l in new Label[] { careNowVisor, careNowSoc, careNowBattery, careNowPanels, careNowSleep, careNowWifi }) l.Text = "Offline";
                    string err = Word(result, "live_error", "Headset not reachable.");
                    careAlwaysOnState.Text = "Headset offline \u2014 saved preferences shown.";
                    careStatus.Text = PairWifiHint.Append("Headset not reachable: " + err);
                }
                if (careNeedsAttention)
                {
                    careAlwaysOnState.Text = "Overnight always-on needs attention \u2014 press the \"Apply care settings\" button to retry.";
                    careAlwaysOnState.ForeColor = Theme.Warning;
                }
                else
                {
                    careAlwaysOnState.ForeColor = Theme.Muted;
                }
            }
            finally { careLoading = false; } careApply.Enabled = !busy && CarePending();
        }

        private async Task ReadCareStatusAsync()
        {
            if (busy) return;
            SetBusy(true, "Wait for Headset Care status to finish reading.");
            careStatus.Text = "Reading headset thermals, display power, and care settings\u2026";
            try
            {
                Dictionary<string, object> result = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", "--action status"); });
                ApplyCareStatusToUi(result);
                if (careNeedsAttention)
                    careStatus.Text = "Overnight always-on needs attention \u2014 press the \"Apply care settings\" button to retry.";
                else if (result != null && result.ContainsKey("headset_reachable") && result["headset_reachable"] is bool && (bool)result["headset_reachable"])
                    careStatus.Text = "Headset Care status read (read-only; headset was not woken).";
            }
            catch (Exception error) { careStatus.Text = PairWifiHint.Append("Could not read Headset Care status: " + error.Message); }
            finally { SetBusy(false); }
        }

        private async Task ApplyCareSettingsAsync()
        {
            if (busy) return;
            bool wantAlwaysOn = careAlwaysOn.Checked;
            SetBusy(true, "Wait for Headset Care settings to finish applying.");
            careStatus.Text = "Applying Headset Care settings\u2026";
            try
            {
                string summary;
                if (wantAlwaysOn != careSavedAlwaysOn || careNeedsAttention)
                {
                    string args = "--action set-always-on --enabled " + (wantAlwaysOn ? "true" : "false");
                    Dictionary<string, object> res = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", args); });
                    careSavedAlwaysOn = wantAlwaysOn;
                    careNeedsAttention = false;
                    bool returnedPanelsOff = res.ContainsKey("panels_always_off") && res["panels_always_off"] is bool && (bool)res["panels_always_off"];
                    careSavedPanelsOff = returnedPanelsOff;
                    generalLoaded = false; // sync Tab 0 Shut down in sleep on next visit
                    int sleepS = Number(res, "sleep_shutdown_s", wantAlwaysOn ? -1 : 21600);
                    summary = wantAlwaysOn
                        ? "Overnight Always-On enabled (Shut down in sleep: Never; Wi-Fi kept ready" + (returnedPanelsOff ? "; charger screen-off on" : "") + ")."
                        : "Overnight Always-On disabled (Shut down in sleep restored to " + FormatSleepLabel(sleepS) + (returnedPanelsOff ? "; charger screen-off on" : "") + "; this PC stays allowed on the headset).";
                    object warnsObj;
                    if (res.TryGetValue("warnings", out warnsObj) && warnsObj is System.Collections.IList)
                    {
                        System.Collections.IList warns = (System.Collections.IList)warnsObj;
                        if (warns.Count > 0) summary += " " + Convert.ToString(warns[0]);
                    }
                }
                else
                {
                    summary = "Headset Care settings are already up to date.";
                }
                if (CareSettingsChanged != null) CareSettingsChanged();
                Dictionary<string, object> refreshed = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", "--action status"); });
                ApplyCareStatusToUi(refreshed);
                careStatus.Text = summary;
            }
            catch (Exception error) { careStatus.Text = PairWifiHint.Append("Not applied: " + error.Message); }
            finally { SetBusy(false); }
        }

        private async Task RunCareTimedModeAsync(string mode)
        {
            if (careRunning && careRunningMode == mode)
            {
                try
                {
                    if (String.IsNullOrEmpty(careStopFile)) throw new InvalidOperationException("No active stop signal file.");
                    Directory.CreateDirectory(Path.GetDirectoryName(careStopFile));
                    File.WriteAllText(careStopFile, "stop", Encoding.UTF8);
                    Button activeBtn = careWarmupBtn;
                    activeBtn.Enabled = false;
                    activeBtn.Text = "Stopping\u2026";
                    careStatus.Text = "Stopping and restoring the headset baseline\u2026";
                }
                catch (Exception error)
                {
                    careStatus.Text = "Could not request stop: " + error.Message;
                }
                return;
            }
            if (busy) return;
            int minutes = WarmupMinutes[Math.Max(0, Math.Min(WarmupMinutes.Length - 1, careWarmupDuration.SelectedIndex))];
            bool withPanels = mode == "warmup" && careWarmupPanels.Checked;
            careRunning = true;
            careRunningMode = mode;
            careStopFile = Path.Combine(stateFolder, "care-stop-" + Guid.NewGuid().ToString("N") + ".flag");
            string args = "--action " + mode + " --minutes " + minutes + " --save-prefs --progress --stop-file " + LauncherForm.Quote(careStopFile)
                + (withPanels ? " --with-panels" : "");

            if (mode == "warmup")
            {
                careWarmupFraction = 0.08;
                careWarmupBtn.Text = "Stop warm-up";
                careWarmupProgress.Visible = true;
                careWarmupProgress.Invalidate();
                careWarmupLive.Text = "Starting warm-up (" + minutes + " min, OLED panels " + (withPanels ? "ON" : "OFF") + ")\u2026";
                careStatus.Text = "Anti-fog warm-up running. Press the \"Stop warm-up\" button at any time to restore the headset.";
            }
            SetBusy(true, "Anti-fog warm-up is running. Press the \"Stop warm-up\" button before closing.");
            SetHeadsetMutating(true);

            Action<string> progress = delegate(string payloadJson)
            {
                if (IsDisposed || Disposing) return;
                BeginInvoke((Action)delegate
                {
                    if (IsDisposed || !careRunning) return;
                    try
                    {
                        Dictionary<string, object> p = json.Deserialize<Dictionary<string, object>>(payloadJson);
                        int rem = Math.Max(0, (int)Math.Round(Convert.ToDouble(p["remaining_s"], CultureInfo.InvariantCulture)));
                        string clockText = (rem / 60) + ":" + (rem % 60).ToString("00", CultureInfo.InvariantCulture);
                        string visor = FormatTemp(p, "visor_c");
                        string cpuT = FormatTemp(p, "cpu_c");
                        string gpuT = FormatTemp(p, "gpu_c");
                        string pwrMode = Word(p, "power_mode", "Unknown");
                        careNowVisor.Text = visor;
                        careNowSoc.Text = cpuT + " / " + gpuT;
                        careNowPanels.Text = pwrMode + " (Awake)";
                        if (mode == "warmup")
                        {
                            double el = p.ContainsKey("elapsed_s") && p["elapsed_s"] != null ? Convert.ToDouble(p["elapsed_s"], CultureInfo.InvariantCulture) : 0.0;
                            double tot = p.ContainsKey("total_s") && p["total_s"] != null ? Math.Max(1.0, Convert.ToDouble(p["total_s"], CultureInfo.InvariantCulture)) : 180.0;
                            careWarmupFraction = Math.Max(0.08, Math.Min(1.0, el / tot));
                            careWarmupProgress.Invalidate();
                            string delta = p.ContainsKey("delta_visor_c") && p["delta_visor_c"] != null
                                ? " (" + (Convert.ToDouble(p["delta_visor_c"], CultureInfo.InvariantCulture) >= 0 ? "+" : "") + Convert.ToDouble(p["delta_visor_c"], CultureInfo.InvariantCulture).ToString("0.0", CultureInfo.InvariantCulture) + " \u00b0C)"
                                : "";
                            careWarmupLive.Text = clockText + " left \u00b7 Visor " + visor + delta + " \u00b7 Panels " + pwrMode;
                        }
                    }
                    catch (Exception) { }
                });
            };

            try
            {
                Dictionary<string, object> res = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", args, progress, (minutes * 60 + 180) * 1000); });
                string reason = Word(res, "stop_reason", "completed");
                string safety = Word(res, "safety_message", "");
                bool started = !res.ContainsKey("started") || !(res["started"] is bool) || (bool)res["started"];
                Dictionary<string, object> endT = Part(res, "end_thermals");
                string deltaText = res.ContainsKey("delta_visor_c") && res["delta_visor_c"] != null
                    ? " (visor " + (Convert.ToDouble(res["delta_visor_c"], CultureInfo.InvariantCulture) >= 0 ? "+" : "") + Convert.ToDouble(res["delta_visor_c"], CultureInfo.InvariantCulture).ToString("0.0", CultureInfo.InvariantCulture) + " \u00b0C)"
                    : "";
                string finalStatus;
                string finalLive;
                if (!started)
                {
                    string detailMsg = !String.IsNullOrWhiteSpace(safety) ? safety : "Limit already reached.";
                    finalStatus = (reason == "visor_target_reached"
                        ? "Warm-up not started: front visor is already at target (" + detailMsg + ") Nothing was changed."
                        : "Not started: " + detailMsg + " Nothing was changed.");
                    finalLive = mode == "warmup"
                        ? "Not started \u00b7 Visor " + FormatTemp(endT, "visor_c")
                        : "Not started (" + reason.Replace('_', ' ') + ")";
                }
                else
                {
                    string reasonText;
                    if (reason == "visor_target_reached")
                        reasonText = "Warm-up reached the visor target early.";
                    else if (reason == "thermal_safety_cutoff")
                        reasonText = "Stopped early for thermal safety: " + safety;
                    else if (reason == "telemetry_lost")
                        reasonText = "Stopped: headset temperatures could not be read.";
                    else if (reason == "put_on")
                        reasonText = "The headset was put on, so the warm-up stopped and the picture is back.";
                    else if (reason == "owner_ended")
                        reasonText = "Stopped by another action (Take back or the headset helper ended).";
                    else if (reason == "user_stopped")
                        reasonText = "Warm-up stopped" + deltaText + ".";
                    else
                        reasonText = "Warm-up finished" + deltaText + ".";
                    finalStatus = reasonText + " Headset baseline restored.";
                    finalLive = mode == "warmup"
                        ? "Done \u00b7 Visor " + FormatTemp(endT, "visor_c") + deltaText + " \u00b7 Restored"
                        : "Ended (" + reason.Replace('_', ' ') + ") \u00b7 Restored";
                }
                if (mode == "warmup") careWarmupLive.Text = finalLive;
                careStatus.Text = finalStatus;
                Dictionary<string, object> refreshed = await Task.Run(delegate { return RunPython("headset_care.py", "Headset Care", "--action status"); });
                ApplyCareStatusToUi(refreshed);
                careStatus.Text = finalStatus;
                if (mode == "warmup") careWarmupLive.Text = finalLive;
            }
            catch (Exception error)
            {
                bool restoreUnconfirmed = error.Message != null && (error.Message.IndexOf("Take back", StringComparison.OrdinalIgnoreCase) >= 0 || error.Message.IndexOf("restoring", StringComparison.OrdinalIgnoreCase) >= 0);
                bool nothingStarted = error.Message != null && error.Message.IndexOf("nothing was started", StringComparison.OrdinalIgnoreCase) >= 0;
                string failedLive = restoreUnconfirmed ? "Stopped \u00b7 Check baseline (Take back)" : (nothingStarted ? "Not started" : "Failed");
                if (mode == "warmup") careWarmupLive.Text = failedLive;
                careStatus.Text = PairWifiHint.Append((nothingStarted ? "" : "Warm-up failed: ") + error.Message);
            }
            finally
            {
                try { if (!String.IsNullOrEmpty(careStopFile) && File.Exists(careStopFile)) File.Delete(careStopFile); }
                catch (IOException) { } catch (UnauthorizedAccessException) { }
                careStopFile = null;
                careRunning = false;
                careRunningMode = null;
                careWarmupProgress.Visible = false;
                careWarmupBtn.Text = "Start warm-up";
                SetHeadsetMutating(false);
                SetBusy(false);
            }
        }

        // ------------------------------------------------------------------
        // Static control & JSON helpers
        // ------------------------------------------------------------------
        private static Label Caption(string text) { return new Label { Text = text, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft }; }
        private static Label Value() { return new Label { AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight, AutoEllipsis = true }; }
        private static Label Figure() { return new Label { AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight }; }
        private static Label Mark() { return new Label { AutoSize = false, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight, Font = Theme.Font(9F, FontStyle.Regular) }; }
        private static Label Head(string text) { return new Label { Text = text, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight, ForeColor = Theme.Muted }; }
        private static Label Note(string text) { return new Label { Text = text, Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.TopLeft, Font = Theme.Font(9F, FontStyle.Regular), UseMnemonic = false }; }
        private static TrackBar Slider(string name, int minimum, int maximum) { return new NumberSlider { Name = name, Minimum = minimum, Maximum = maximum, TickStyle = TickStyle.None, SmallChange = 1, LargeChange = 1, AutoSize = false, Height = 34, Dock = DockStyle.Fill }; }
        private static ComboBox List(string name) { return new ComboBox { Name = name, DropDownStyle = ComboBoxStyle.DropDownList }; }

        private static void AddPair(TableLayoutPanel table, int row, string caption, Label value)
        {
            table.Controls.Add(new Label { Text = caption, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleLeft, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular) }, 0, row);
            value.Font = Theme.Font(9F, FontStyle.Regular);
            table.Controls.Add(value, 1, row);
        }

        private static int Number(Dictionary<string, object> values, string name, int fallback)
        {
            object value;
            return values.TryGetValue(name, out value) && value != null ? Convert.ToInt32(value, CultureInfo.InvariantCulture) : fallback;
        }

        private static string Word(Dictionary<string, object> values, string name, string fallback)
        {
            object value;
            return values.TryGetValue(name, out value) && value != null ? Convert.ToString(value, CultureInfo.InvariantCulture) : fallback;
        }

        private static Dictionary<string, object> Part(Dictionary<string, object> values, string name)
        {
            object value;
            return values.TryGetValue(name, out value) ? value as Dictionary<string, object> : null;
        }

        private static string Milliseconds(Dictionary<string, object> ping, string name)
        {
            return ping == null || Number(ping, "answered", 0) == 0 ? "No answer" : Number(ping, name, 0) + " ms";
        }
    }

    /// <summary>Reads saved Headset Care choices from state/headset-care.json without contacting the headset.</summary>
    internal static class HeadsetCareState
    {
        private static bool? OptionalFlag(string appFolder, string name)
        {
            try
            {
                string path = Path.Combine(appFolder, "state", "headset-care.json");
                if (!File.Exists(path)) return null;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object value;
                return data != null && data.TryGetValue(name, out value) && value is bool ? (bool?)((bool)value) : null;
            }
            catch (Exception) { return null; }
        }

        private static bool Flag(string appFolder, string name, bool fallback)
        {
            bool? found = OptionalFlag(appFolder, name);
            return found.HasValue ? found.Value : fallback;
        }

        internal static bool PanelsAlwaysOff(string appFolder)
        {
            bool? saved = OptionalFlag(appFolder, "panels_always_off");
            if (saved.HasValue) return saved.Value;
            bool? legacy = WorkaroundsState.LegacyPanelsOffChoice(appFolder);
            return legacy.HasValue ? legacy.Value : false;   // off by default
        }
        internal static bool AlwaysOn(string appFolder) { return Flag(appFolder, "always_on", false); }
    }

    /// <summary>Runs StandaloneControl/headset_care.py --action watch-panels-off while Panels Always Off is enabled.
    /// Transitions run serialized on a background worker so the WinForms UI thread never blocks on process teardown.</summary>
    internal sealed class PanelsOffGuardHold : IDisposable
    {
        private readonly object gate = new object();
        private Process process;
        private bool processUsb;
        private bool desiredRunning;
        private string desiredFolder;
        private bool desiredUsb;
        private bool disposed;
        private Task worker = Task.CompletedTask;

        internal void Update(string appFolder, bool usbPreferred = false)
        {
            bool wanted = HeadsetCareState.PanelsAlwaysOff(appFolder);
            Schedule(wanted, appFolder, usbPreferred);
        }

        internal void RequestStop()
        {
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
                    FileName = RuntimePaths.PythonExecutable,
                    Arguments = "-B " + LauncherForm.Quote(Path.Combine(appFolder, "StandaloneControl", "headset_care.py")) + " --action watch-panels-off",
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
            try { if (!current.HasExited) { current.StandardInput.Close(); if (!current.WaitForExit(20000)) current.Kill(); } }
            catch (Exception) { }
            try { current.Dispose(); } catch (Exception) { }
        }

        internal void Stop()
        {
            Task pending;
            lock (gate) { disposed = true; desiredRunning = false; pending = worker; }
            try { pending.Wait(20000); } catch (Exception) { }
            StopCurrent();
        }

        public void Dispose() { Stop(); }
    }
}
