using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class ConnectionEnv
    {
        // Passes USB-PREFERRED when USB is selected in the main window so Python helpers use USB
        // when the cable is attached and fall back cleanly to Wi-Fi otherwise.
        internal static void Apply(ProcessStartInfo info, bool usbSelected)
        {
            if (info != null && usbSelected) info.EnvironmentVariables["PFDM_CONNECTION"] = "USB-PREFERRED";
        }
    }

    internal static class Program
    {
        [DllImport("kernel32.dll")] private static extern bool AttachConsole(int processId);

        private static int ShowCliHelp()
        {
            // WinExe has no console unless redirected; attach to parent console when invoked interactively.
            if (!Console.IsOutputRedirected) AttachConsole(-1);
            Console.WriteLine("Unofficial PFDMR Manager (HeadsetLauncher\\PFDMHeadset.exe)");
            Console.WriteLine();
            Console.WriteLine("Usage:");
            Console.WriteLine("  PFDMHeadset.exe                   Open the Manager window (or bring it to front)");
            Console.WriteLine("  PFDMHeadset.exe --help            Show this command-line help and exit");
            Console.WriteLine("  PFDMHeadset.exe --stop-session    Stop the active mirroring or control session");
            Console.WriteLine("  PFDMHeadset.exe --release-mouse   Release the captured PC mouse without ending the session");
            Console.WriteLine("  PFDMHeadset.exe --portable-status Print portable runtime readiness as JSON");
            Console.WriteLine("  PFDMHeadset.exe --portable-prepare [--offline]  Prepare bundled runtime tools");
            Console.WriteLine("  PFDMHeadset.exe --self-check      Run offline launcher self-checks");
            Console.WriteLine("  PFDMHeadset.exe --remove-pc-traces [--list] [--remove-driver]  Remove everything the Manager added to this PC (--list: only show it)");
            Console.WriteLine();
            Console.WriteLine("For full command-line control (status, render, freq, power, options, apps, mirror, control, recover, advanced, care, pair, uninstall, ui), run:");
            Console.WriteLine("  powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 --help");
            return 0;
        }

        [STAThread]
        private static int Main(string[] args)
        {
            if (args.Length >= 1 && (args[0] == "--help" || args[0] == "-h" || args[0] == "/?" || args[0] == "help"))
                return ShowCliHelp();
            string appFolder = RuntimePaths.AppFolder;
            Language.Start(appFolder);
            if ((args.Length == 4 || args.Length == 5) && args[0] == "--confirm-helper-install")
                return HelperInstallDialog.RunFor(args[1], args[2], args[3], args.Length == 5 ? args[4] : null);
            if (args.Length == 1 && args[0] == "--mouse-plan") {
                Console.WriteLine(new JavaScriptSerializer().Serialize(new { inert = true, button = "Motion controllers mode", stop_button = "Stop session", process_starts = 0, device_calls = 0, session_ttl = (object)null, runtime = Path.GetFullPath(Path.Combine(appFolder, @"StandaloneControl\unified_mouse.py")), live_mode_switch = true, acceptance_required = false }));
                return 0;
            }
            // Started elevated ("runas") only by the OpenXR button of the PC VR window; writes one registry value and exits.
            if ((args.Length == 3 || (args.Length == 4 && args[3] == "--confirmed")) && args[0] == "--set-openxr-runtime")
                return Pfdm.PcvrCandidate.OpenXrRuntime.SetFromCommandLine(args[1], args[2], Path.Combine(appFolder, "state"), args.Length == 4);
            // The same finding and removal as Manager -> Remove everything the Manager added.
            if (args.Length >= 1 && args[0] == "--remove-pc-traces")
                return PcTraces.RunFromCommandLine(appFolder, args);
            if (args.Length == 1 && args[0] == "--pcvr-self-check")
                return Pfdm.PcvrCandidate.Checks.Run();
            if (args.Length == 1 && args[0] == "--self-check")
                return SelfCheck(appFolder);
            if (args.Length == 1 && args[0] == "--helper-inspect")
                return HelperInspection.Run(appFolder);
            if (args.Length == 1 && args[0] == "--interface-inventory")
            {
                // Builds every window without showing it and lists its controls. No session, no headset call.
                return HoverHelp.Run(delegate
                {
                    List<HoverHelp.Row> rows = new List<HoverHelp.Row>();
                    string state = Path.Combine(appFolder, "state");
                    using (SessionWarning warning = new SessionWarning("Session ended","Session details",null)) rows.AddRange(HoverHelp.Inventory(warning,"Session warning"));
                    using (OpenXrPathDialog question = new OpenXrPathDialog("OpenXR runtime")) rows.AddRange(HoverHelp.Inventory(question, "OpenXR runtime"));
                    using (LauncherForm main = new LauncherForm(appFolder)) rows.AddRange(HoverHelp.Inventory(main, "Unofficial PFDMR Manager (main window)"));
                    using (HeadsetSettingsDialog settings = new HeadsetSettingsDialog(appFolder, "WiFi", state)) rows.AddRange(HoverHelp.Inventory(settings, "Headset settings"));
                    using (UltraEcoDialog ultra = new UltraEcoDialog("Ultra eco", true, true, true)) rows.AddRange(HoverHelp.Inventory(ultra, "Ultra eco"));
                    using (UltraEcoDialog eco = new UltraEcoDialog("Eco", false, false, true)) rows.AddRange(HoverHelp.Inventory(eco, "Eco"));
                    using (UltraEcoDialog back = new UltraEcoDialog(new ModeChanges { Rendering = "4K", HomeHz = 80, Immersion = 0 })) rows.AddRange(HoverHelp.Inventory(back, "Default"));
                    using (PowerRestartDialog asked = new PowerRestartDialog("Power mode Ultra eco")) rows.AddRange(HoverHelp.Inventory(asked, "Power mode after a restart"));
                    using (SteamLinkPermissionDialog permission = new SteamLinkPermissionDialog()) rows.AddRange(HoverHelp.Inventory(permission, SteamLinkPermissionDialog.Title));
                    using (LeftoverChoiceDialog leftover = new LeftoverChoiceDialog(true)) rows.AddRange(HoverHelp.Inventory(leftover, LeftoverChoiceDialog.Title));
                    using (CompanionDialog companion = new CompanionDialog(appFolder)) { companion.LoadFixesNow(); rows.AddRange(HoverHelp.Inventory(companion, CompanionDialog.Title)); }
                    using (WifiCodePairingDialog pairCode = new WifiCodePairingDialog(appFolder)) rows.AddRange(HoverHelp.Inventory(pairCode, "Pair Wi-Fi by 6-digit code"));
                    using (WifiCodeTutorialDialog pairTutorial = new WifiCodeTutorialDialog()) rows.AddRange(HoverHelp.Inventory(pairTutorial, "Pair Wi-Fi by 6-digit code - Tutorial"));
                    using (PairingAddressChoice pairChoice = new PairingAddressChoice(new List<string> { "192.0.2.1:41000", "192.0.2.2:41000" })) rows.AddRange(HoverHelp.Inventory(pairChoice, "Pair Wi-Fi by 6-digit code - Choose address"));
                    using (WindowPlacementDialog placement = new WindowPlacementDialog(appFolder)) rows.AddRange(HoverHelp.Inventory(placement, "Window placement"));
                    using (PcTracesDialog traces = new PcTracesDialog(appFolder)) rows.AddRange(HoverHelp.Inventory(traces, PcTraces.Title));
                    using (AudioOptionsDialog audio = new AudioOptionsDialog("raw-50",true)) rows.AddRange(HoverHelp.Inventory(audio,"Sound options"));
                    using (RecoveryPanel recovery = new RecoveryPanel(appFolder, delegate { return null; }, delegate { return null; })) rows.AddRange(HoverHelp.Inventory(recovery, "SOS - recovery controls"));
                    string workspace = Path.GetFullPath(Path.Combine(appFolder, ".."));
                    using (Pfdm.PcvrCandidate.SessionForm pc = new Pfdm.PcvrCandidate.SessionForm(workspace, Pfdm.PcvrCandidate.Integration.AssetRoot(workspace))) rows.AddRange(HoverHelp.Inventory(pc, "PC VR game"));
                    using (HelperInstallDialog helper = new HelperInstallDialog()) rows.AddRange(HoverHelp.Inventory(helper, "Install Manager's headset helper"));
                    using (HubAppDialog hub = new HubAppDialog(appFolder, null)) rows.AddRange(HoverHelp.Inventory(hub, "Headset app"));
                    using (PortableSetupDialog tools = new PortableSetupDialog(workspace)) rows.AddRange(HoverHelp.Inventory(tools, "App tools setup"));
                    using (FirstUseDialog guide = new FirstUseDialog(appFolder, progress => Task.FromResult(new Dictionary<string,object>()), delegate {}, serial => false, () => Task.FromResult(false), owner => false)) rows.AddRange(HoverHelp.Inventory(guide, "Setup guide"));
                    using (AppPickerDialog picker = new AppPickerDialog(new HeadsetApp[0], new string[0])) rows.AddRange(HoverHelp.Inventory(picker, "Favourite apps"));
                        using (SteamLinkCheckDialog steamLink = new SteamLinkCheckDialog(make => null)) rows.AddRange(HoverHelp.Inventory(steamLink, SteamLinkCheckDialog.Title));
                    using (UntestedFirmwareDialog firmware = new UntestedFirmwareDialog("D3_4.7.0.192")) rows.AddRange(HoverHelp.Inventory(firmware, "Firmware not tested"));
                    using (UntestedRuntimeDialog runtime = new UntestedRuntimeDialog("D3_4.7.0.192")) rows.AddRange(HoverHelp.Inventory(runtime, "VR system not tested"));
                    using (CloseImmersiveDialog close = new CloseImmersiveDialog("Wolvic", "HereSphere")) rows.AddRange(HoverHelp.Inventory(close, "One immersive app at a time"));
                    using (CloseImmersiveDialog controllers = new CloseImmersiveDialog("Controllers needed", CloseImmersiveDialog.ControllersQuestion("HereSphere"), CloseImmersiveDialog.VirtualControllers, CloseImmersiveDialog.ControllersOn)) rows.AddRange(HoverHelp.Inventory(controllers, "Controllers needed"));
                    return rows;
                });
            }

            if (args.Length == 2 && args[0] == "--interface-preview")
            {
                // Saves a picture of every window without showing it. No session, no headset call.
                Application.EnableVisualStyles();
                Directory.CreateDirectory(args[1]);
                string state = Path.Combine(appFolder, "state");
                string workspace = Path.GetFullPath(Path.Combine(appFolder, ".."));
                using (LauncherForm main = new LauncherForm(appFolder)) HoverHelp.Preview(main, Path.Combine(args[1], "main.png"), new Size(1264, 632));
                // The client size is also the minimum; native DPI/outer-window fit is checked in a real capture.
                using (LauncherForm main = new LauncherForm(appFolder)) HoverHelp.Preview(main, Path.Combine(args[1], "main-minimum.png"), new Size(1264, 632));
                using (LauncherForm main = new LauncherForm(appFolder)) main.TrayPreview(args[1]);
                string[] tabNames = { "general", "display", "power", "wifi", "care" };
                for (int tab = 0; tab < tabNames.Length; tab++)
                    using (HeadsetSettingsDialog settings = new HeadsetSettingsDialog(appFolder, "WiFi", state, tab))
                        HoverHelp.Preview(settings, Path.Combine(args[1], "settings-" + tabNames[tab] + ".png"), settings.ClientSize);
                using (UltraEcoDialog ultra = new UltraEcoDialog("Ultra eco", true, true, true)) HoverHelp.Preview(ultra, Path.Combine(args[1], "ultra-eco.png"), ultra.ClientSize);
                using (UltraEcoDialog eco = new UltraEcoDialog("Eco", false, false, true)) HoverHelp.Preview(eco, Path.Combine(args[1], "eco.png"), eco.ClientSize);
                using (UltraEcoDialog back = new UltraEcoDialog(new ModeChanges { Rendering = "4K", HomeHz = 80, Immersion = 0 })) HoverHelp.Preview(back, Path.Combine(args[1], "default-back.png"), back.ClientSize);
                using (PowerRestartDialog asked = new PowerRestartDialog("Power mode Ultra eco")) HoverHelp.Preview(asked, Path.Combine(args[1], "power-restart.png"), asked.ClientSize);
                using (CompanionDialog companion = new CompanionDialog(appFolder)) { companion.LoadFixesNow(); HoverHelp.Preview(companion, Path.Combine(args[1], "companion.png"), companion.ClientSize); }
                using (SteamLinkCheckDialog steamLink = new SteamLinkCheckDialog(make => null)) { steamLink.Fill(SteamLinkCheckDialog.Sample()); HoverHelp.Preview(steamLink, Path.Combine(args[1], "check-steam-link.png"), steamLink.ClientSize); }
                using (HubAppDialog hub = new HubAppDialog(appFolder, null)) HoverHelp.Preview(hub, Path.Combine(args[1], "headset-app.png"), hub.ClientSize);
                using (WifiCodePairingDialog pairCode = new WifiCodePairingDialog(appFolder)) HoverHelp.Preview(pairCode, Path.Combine(args[1], "wifi-code-pairing.png"), pairCode.ClientSize);
                using (WifiCodeTutorialDialog pairTutorial = new WifiCodeTutorialDialog()) HoverHelp.Preview(pairTutorial, Path.Combine(args[1], "wifi-code-tutorial.png"), pairTutorial.ClientSize);
                using (CloseImmersiveDialog controllers = new CloseImmersiveDialog("Controllers needed", CloseImmersiveDialog.ControllersQuestion("HereSphere"), CloseImmersiveDialog.VirtualControllers, CloseImmersiveDialog.ControllersOn)) HoverHelp.Preview(controllers, Path.Combine(args[1], "controllers-needed.png"), controllers.ClientSize);
                using (WindowPlacementDialog placement = new WindowPlacementDialog(appFolder)) HoverHelp.Preview(placement, Path.Combine(args[1], "window-placement.png"), placement.ClientSize);
                using (PcTracesDialog traces = new PcTracesDialog(appFolder, delegate { return PcTracesDialog.Sample(); })) { traces.LoadNow(); HoverHelp.Preview(traces, Path.Combine(args[1], "remove-pc-traces.png"), traces.ClientSize); }
                int guidePage = 0;
                foreach (string screen in new string[] { "welcome", "developer", "usb", "authorization", "serial", "wifi", "disconnect", "wifi_check", "image", "finish" })
                    using (FirstUseDialog guide = new FirstUseDialog(appFolder, progress => Task.FromResult(new Dictionary<string,object>()), delegate {}, serial => false, () => Task.FromResult(false), owner => false, owner => {}))
                    { guide.PreviewScreen(screen); HoverHelp.Preview(guide, Path.Combine(args[1], "guide-" + (++guidePage).ToString("00") + "-" + screen + ".png"), guide.ClientSize); }
                using (AudioOptionsDialog audio = new AudioOptionsDialog("raw-50",true)) HoverHelp.Preview(audio,Path.Combine(args[1],"sound.png"),audio.ClientSize);
                using (RecoveryPanel recovery = new RecoveryPanel(appFolder, delegate { return null; }, delegate { return null; })) HoverHelp.Preview(recovery, Path.Combine(args[1], "recovery.png"), recovery.ClientSize);
                using (Pfdm.PcvrCandidate.SessionForm pc = new Pfdm.PcvrCandidate.SessionForm(workspace, Pfdm.PcvrCandidate.Integration.AssetRoot(workspace))) HoverHelp.Preview(pc, Path.Combine(args[1], "pcvr.png"), pc.ClientSize);
                return 0;
            }

            if (args.Length == 1 && args[0] == "--portable-status") {
                string portableRoot=PortableRuntime.Root(appFolder);
                Console.WriteLine(new JavaScriptSerializer().Serialize(new {prepared=PortableRuntime.Prepared(portableRoot),python=RuntimePaths.PythonExecutable,device_calls=0,window_created=false}));return 0;
            }
            if (args.Length >= 1 && args[0] == "--portable-prepare") return PortableRuntime.PrepareHeadless(appFolder, Array.IndexOf(args,"--offline") >= 0);
            if (args.Length == 1 && (args[0] == "--stop-session" || args[0] == "--release-mouse"))
                return CliCommandIpc.SendFromCli(appFolder, args[0].Substring(2));

            bool ownsMutex;
            bool testInput=Array.IndexOf(args,"--test-input")>=0;
            string mutexName = Environment.GetEnvironmentVariable("PFDM_STEAMLINK_DIAGNOSTIC") == "1"
                ? @"Local\PFDM_Headset_Launcher_SteamLink_Diagnostic" : @"Local\PFDM_Headset_Launcher";
            using (Mutex singleton = new Mutex(true, mutexName, out ownsMutex))
            {
                if (!ownsMutex)
                {
                    if(testInput){Console.Error.WriteLine("Unofficial PFDMR Manager is already open; test launch refused without a dialog.");return 1;}
                    // Another copy, such as the version before an update: without this it opened instead, and nothing said so.
                    string other = OtherCopy(Environment.ProcessPath, RunningCopies());
                    if (other != null) MessageBox.Show(OtherCopyText(other), "PFDM Manager", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    // The running Manager may be in the notification area: ask it to show its windows.
                    TaskbarIdentity.AskRunningManagerToShow(Path.Combine(appFolder, "state"));
                    return 0;
                }
                Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
                TaskbarIdentity.Apply();
                CrashGuard.Install(Path.Combine(appFolder, "state"), testInput);
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                string portableRoot=PortableRuntime.Root(appFolder);
                if(!PortableRuntime.Prepared(portableRoot)) {
                    if(testInput){Console.Error.WriteLine("App tools are not ready. Open the app normally to prepare them first.");return 1;}
                    using(var preparation=new PortableSetupDialog(portableRoot))if(preparation.ShowDialog()!=DialogResult.OK)return 0;
                }
                PortableRuntime.ConfigureEnvironment(portableRoot);
                PortableRuntime.RefreshAfterUpdate(portableRoot);
                Application.Run(new LauncherForm(appFolder,testInput));
                singleton.ReleaseMutex();
            }
            return 0;
        }

        // The folder of the Manager that is open, when it is not this one. Null: it is this one, or it cannot be told.
        internal static string OtherCopy(string mine, IEnumerable<string> running)
        {
            string other = null;
            foreach (string path in running)
            {
                if (String.IsNullOrEmpty(path) || String.Equals(path, mine, StringComparison.OrdinalIgnoreCase)) return null;
                other = Path.GetDirectoryName(Path.GetDirectoryName(path)) ?? path;
            }
            return other;
        }

        internal static string OtherCopyText(string folder)
        {
            return "Another PFDM Manager is already open, from this folder:\n" + folder +
                "\n\nIt shows now. To use the one you just opened, close that one first (Manager \u2192 Exit Manager), then open this one again.";
        }

        private static List<string> RunningCopies()
        {
            List<string> found = new List<string>();
            using (Process me = Process.GetCurrentProcess())
                foreach (Process process in Process.GetProcessesByName(me.ProcessName))
                    using (process)
                    {
                        if (process.Id == me.Id || process.SessionId != me.SessionId) continue;
                        try { found.Add(process.MainModule.FileName); }
                        catch (System.ComponentModel.Win32Exception) { found.Add(null); }
                        catch (InvalidOperationException) { }
                    }
            return found;
        }

        private static int SelfCheck(string folder)
        {
            string state = Path.Combine(folder, "state");
            Directory.CreateDirectory(state);
            string backend = Path.GetFullPath(Path.Combine(folder, "..", "Open-HeadsetMirror.ps1"));
            RenderModeReply jsonCheck = RenderModeReply.Parse("{\"Success\":true,\"RenderMode\":\"4K\",\"RuntimeRenderType\":\"0\",\"NeedsReboot\":false,\"Rebooted\":false,\"Reconnected\":true,\"Message\":\"Check\"}");
            RenderModeReply pendingCheck = RenderModeReply.Parse("{\"Success\":true,\"RenderMode\":\"Eco\",\"RuntimeRenderType\":\"0\",\"NeedsReboot\":true,\"Rebooted\":false,\"Reconnected\":false,\"Message\":\"Change pending\"}");
            RenderModeReply failureCheck = RenderModeReply.Parse("{\"Success\":false,\"RenderMode\":\"Unknown\",\"RuntimeRenderType\":\"\",\"Message\":\"Unavailable\"}");
            bool jsonValid = jsonCheck.Success && jsonCheck.RenderMode == "4K" && jsonCheck.Reconnected && !jsonCheck.Rebooted &&
                pendingCheck.NeedsReboot && pendingCheck.EffectiveMode == "4K" && !failureCheck.Success && failureCheck.EffectiveMode == "Unknown";
            FrequencyModeReply frequencyCheck = FrequencyModeReply.Parse("{\"Success\":true,\"ConfiguredHz\":72,\"HomeHz\":72,\"PhysicalHz\":72,\"HomeRestarted\":true,\"Changed\":true,\"Message\":\"Check\",\"BackupPath\":\"backup.json\"}");
            FrequencyModeReply frequencyUnknown = FrequencyModeReply.Parse("{\"Success\":false,\"ConfiguredHz\":null,\"HomeHz\":null,\"PhysicalHz\":null,\"Message\":\"Unavailable\",\"RestoreErrors\":[\"Confirm the state\"]}");
            bool frequencyValid = frequencyCheck.Success && frequencyCheck.ConfiguredHz == 72 && frequencyCheck.HomeHz == 72 && frequencyCheck.PhysicalHz == 72 &&
                frequencyCheck.HomeRestarted && frequencyCheck.Changed && !frequencyUnknown.Success && !frequencyUnknown.HomeHz.HasValue && frequencyUnknown.RestoreErrors.Length == 1;
            RecenterReply recenterCheck = RecenterReply.Parse("{\"Success\":true,\"Accepted\":true,\"Message\":\"Recenter request sent\",\"Errors\":[]}");
            RecenterReply recenterFailure = RecenterReply.Parse("{\"Success\":false,\"Accepted\":true,\"Message\":\"Final state not confirmed\",\"Errors\":[\"Context changed\"]}");
            bool recenterValid = recenterCheck.Success && recenterCheck.Accepted && !recenterFailure.Success && recenterFailure.Accepted &&
                recenterFailure.Errors.Length == 1 && RecenterCommand.CanRun(true, false, false, false, false) &&
                !RecenterCommand.CanRun(false, false, false, false, false) &&
                !RecenterCommand.CanRun(true, true, false, false, false) && !RecenterCommand.CanRun(true, false, true, false, false) &&
                !RecenterCommand.CanRun(true, false, false, true, false) && !RecenterCommand.CanRun(true, false, false, false, true);
            bool switchValid = ControlSwitch.Target("view", "cursor") == "cursor" && ControlSwitch.Target("cursor", "controllers") == "controllers" &&
                ControlSwitch.Target("controllers", "controllers") == "view" && ControlSwitch.Target("cursor", "cursor") == "view" &&
                ControlSwitch.Target("cursor", "view") == "view" && ControlSwitch.Target(null, "cursor") == "cursor" &&
                ControlSwitch.Caption("controllers", "view") == "Switch to mirror only" &&
                ControlSwitch.Caption("controllers", "controllers") == "Turn off Motion controllers mode" &&
                ControlSwitch.Caption("controllers", "cursor") == ControlSwitch.CursorIdle &&
                ControlSwitch.Caption("view", "view") == "Mirroring" && ControlSwitch.Caption(null, "view") == "Start mirroring";
            bool firmwareValid = UntestedFirmware.SelfCheck();
            bool reapplyValid = PowerReapplyCheck();
            bool unfinishedValid = HumanReset.UnfinishedSessionCheck();
            bool arrangeValid = WindowArranger.SelfCheck();
            bool changesValid = ModeChanges.SelfCheck();
            bool driverValid = DriverIntegrity.SelfCheck();
            bool crashValid = CrashGuard.SelfCheck();
            Rectangle laptop = new Rectangle(0, 0, 1280, 680), tiny = new Rectangle(100, 50, 960, 520);
            bool fitValid = LauncherForm.LimitToArea(new Size(1264 + 16, 632 + 39), new Rectangle(0, 0, 2560, 1400)) == new Size(1264 + 16, 632 + 39) &&
                LauncherForm.LimitToArea(new Size(1280, 671), laptop) == new Size(1280, 671) && LauncherForm.LimitToArea(new Size(1280, 671), tiny) == new Size(960, 520) &&
                LauncherForm.FitBounds(new Rectangle(300, 200, 1280, 671), laptop) == new Rectangle(0, 9, 1280, 671) &&
                LauncherForm.FitBounds(new Rectangle(300, 200, 1280, 671), tiny) == new Rectangle(100, 50, 960, 520) &&
                LauncherForm.FitBounds(new Rectangle(-50, -50, 800, 400), laptop) == new Rectangle(0, 0, 800, 400);
            var displayedOptions = new Dictionary<string, int> { { "brightness", 255 }, { "low_light_quality", 0 }, { "keep_authorised", 1 } };
            var draftOptions = new Dictionary<string, int>(displayedOptions) { { "position_tracking", 0 } };
            draftOptions["brightness"] = 254;
            var editedOptions = HeadsetOptions.ChangedOptions(displayedOptions, draftOptions);
            bool optionsValid = editedOptions.Count == 1 && editedOptions.ContainsKey("brightness") && editedOptions["brightness"] == 254 &&
                HeadsetOptions.ChangedOptions(displayedOptions, displayedOptions).Count == 0 &&
                HeadsetOptions.DraftStatus(HeadsetOptions.CurrentValues, true) == HeadsetOptions.PendingValues &&
                HeadsetOptions.DraftStatus(HeadsetOptions.PendingValues, false) == HeadsetOptions.CurrentValues &&
                HeadsetOptions.DraftStatus("1 setting changed and confirmed on the headset.", true) == HeadsetOptions.PendingValues &&
                HeadsetOptions.DraftStatus("Not applied", true) == "Not applied";
            // Mirror sizes and slow charging, checked without a headset.
            var slowHeadset = new Dictionary<string, object> { { "percent", 57 }, { "state", "charging" }, { "external_power", true }, { "pc_usb", false }, { "charging_slowly", true } };
            var slowResult = new Dictionary<string, object> { { "headset", slowHeadset } };
            var profileHeadset = new Dictionary<string, object> { { "percent", 100 }, { "state", "charging" }, { "external_power", true }, { "slow_charging_profile", true } };
            var profileResult = new Dictionary<string, object> { { "headset", profileHeadset } };
            slowHeadset["slow_charging_profile"] = true;
            bool batteryValid = LauncherForm.BatteryAdvice(profileResult).Contains("Slow charging profile detected") && LauncherForm.BatteryAlarm(profileResult) == 1 &&
                LauncherForm.BatteryAdvice(slowResult).Contains("Charging slowly: unplug the cable and plug it in again") && LauncherForm.BatteryAlarm(slowResult) == 1 &&
                LauncherVideo.SizeNames.Length == 6 && LauncherVideo.LegacySize(5) == 1440 && LauncherVideo.LegacySize(3) == 1440 && LauncherVideo.LegacySize(1) == 1080 && LauncherVideo.SizeArgument(5) == "native" && LauncherVideo.SizeArgument(3) == "1920" &&
                LauncherVideo.Help(false, 4).Contains("heavy") && !LauncherVideo.Help(true, 5).Contains("heavy") &&
                PairWifiHint.WithCable("Not answering. Plug in the USB cable and press the \"Pair Wi-Fi by USB\" button.") == "Not answering. Plug in the USB cable and press the \"Pair Wi-Fi by USB\" button." &&
                PairWifiHint.WithCable("Not answering.") == "Not answering. " + PairWifiHint.Sentence &&
                LauncherVideo.MirrorForPowerMode("ultra_eco", 0) == 1 && LauncherVideo.MirrorForPowerMode("eco", 0) == 0 &&
                LauncherVideo.MirrorForPowerMode("default", 1) == 1 &&
                LauncherVideo.DefaultMirrorIndex == 1 && LauncherVideo.Help(LauncherVideo.DefaultMirrorIndex == 1, 0) == LauncherVideo.CleanHelp;
            bool guestValid = PcvrCoexistence.MirrorStartReason(true, false, false, false, false) == null &&
                PcvrCoexistence.MirrorStartReason(true, true, true, true, false) == null &&
                PcvrCoexistence.MirrorStartReason(true, true, false, true, false) == PcvrCoexistence.ConnectingReason &&
                PcvrCoexistence.MirrorStartReason(true, true, false, true, true) == PcvrCoexistence.DisconnectingReason &&
                PcvrCoexistence.MirrorStartReason(true, true, false, false, false) == PcvrCoexistence.MonitorBusyReason &&
                PcvrCoexistence.UseGuestMirror(true, true) && !PcvrCoexistence.UseGuestMirror(true, false) &&
                PcvrCoexistence.GuestFps(90) == 30 && PcvrCoexistence.GuestSizeArgument(5, false) == "1080" &&
                PcvrCoexistence.GuestSizeArgument(5, true) == "720" &&
                PcvrCoexistence.IsGuestLinkDetail(PcvrCoexistence.GuestStoppedDetail(true, true, false)) &&
                PcvrCoexistence.IsGuestLinkDetail(PcvrCoexistence.GuestStoppedDetail(true, false, true)) &&
                !PcvrCoexistence.IsGuestLinkDetail("See the log") &&
                PcvrCoexistence.GuestStoppedDetail(true, true, false).Contains("stays connected") &&
                !PcvrCoexistence.GuestStoppedDetail(true, false, true).Contains("stays connected") &&
                !PcvrCoexistence.GuestStoppedDetail(true, false, false).Contains("stays connected") &&
                !PcvrCoexistence.GuestStoppedDetail(false, false, false).Contains("stays connected") &&
                PcvrCoexistence.GuestStoppingDetail(true, true, false).Contains("stays connected") &&
                !PcvrCoexistence.GuestStoppingDetail(true, false, true).Contains("stays connected") &&
                !PcvrCoexistence.GuestStoppingDetail(true, false, false).Contains("stays connected");
            var frameA = new Dictionary<string, object> { { "boot_identity", new Dictionary<string, object> { { "serial", "S" }, { "boot", "41" } } }, { "tracking_lost", new Dictionary<string, object> { { "lost", true }, { "reason", "guardian_frame" }, { "since_epoch", 100.0 }, { "auto_repair_wait", 0.0 }, { "auto_repair_enabled", true } } } };
            var frameB = new Dictionary<string, object> { { "boot_identity", new Dictionary<string, object> { { "serial", "S" }, { "boot", "41" } } }, { "tracking_lost", new Dictionary<string, object> { { "lost", true }, { "reason", "guardian_frame" }, { "since_epoch", 111.0 }, { "auto_repair_wait", 0.0 }, { "auto_repair_enabled", true } } } };
            var visA = new Dictionary<string, object> { { "boot_identity", new Dictionary<string, object> { { "serial", "S" }, { "boot", "41" } } }, { "tracking_lost", new Dictionary<string, object> { { "lost", true }, { "reason", "guardian_visible" }, { "since_epoch", 100.0 }, { "auto_repair_wait", 0.0 }, { "auto_repair_enabled", true } } } };
            var visB = new Dictionary<string, object> { { "boot_identity", new Dictionary<string, object> { { "serial", "S" }, { "boot", "41" } } }, { "tracking_lost", new Dictionary<string, object> { { "lost", true }, { "reason", "guardian_visible" }, { "since_epoch", 200.0 }, { "auto_repair_wait", 0.0 }, { "auto_repair_enabled", true } } } };
            var triedCheck = new HashSet<string>(StringComparer.Ordinal) { LauncherForm.TrackingLostKey(frameA) };
            bool trackingKeyValid = LauncherForm.TrackingLostKey(frameA) == LauncherForm.TrackingLostKey(frameB) &&
                LauncherForm.AutoFixTrackingDelaySeconds(frameB, triedCheck, true) == null &&
                LauncherForm.TrackingLostKey(visA) != LauncherForm.TrackingLostKey(visB);
            LauncherForm.ClearCachedTrackingLost(frameA, triedCheck, LauncherForm.TrackingLostKey(frameA));
            ((Dictionary<string, object>)frameB["tracking_lost"])["since_epoch"] = 165.0;
            trackingKeyValid &= !LauncherForm.HeadsetTrackingLost(frameA) &&
                LauncherForm.AutoFixTrackingDelaySeconds(frameB, triedCheck, true) == 0.0;
            var pendingRestore = new Dictionary<string, object> { { "tracking_restore_pending", true } };
            trackingKeyValid &= LauncherForm.TrackingFixAvailable(pendingRestore) &&
                LauncherForm.AutoFixTrackingDelaySeconds(pendingRestore, triedCheck, true) == null &&
                !LauncherForm.TrackingRepairVerified(new Dictionary<string, object> { { "repaired", true } });
            bool valid = File.Exists(backend) && typeof(Form).Assembly != null && jsonValid && frequencyValid && recenterValid && switchValid && firmwareValid && reapplyValid && unfinishedValid && arrangeValid && changesValid && driverValid && fitValid && crashValid && batteryValid && optionsValid && guestValid && trackingKeyValid;
            string report = "Unofficial PFDMR Manager - headless self-check\r\n" +
                "Date: " + DateTimeOffset.Now.ToString("o") + "\r\n" +
                "Runtime: " + Environment.Version + "\r\n" +
                "64-bit process: " + Environment.Is64BitProcess + "\r\n" +
                "Backend: " + backend + "\r\n" +
                "Backend present: " + File.Exists(backend) + "\r\n" +
                "Render JSON: " + (jsonValid ? "OK" : "FAILED") + "\r\n" +
                "Render helper present: " + File.Exists(Path.GetFullPath(Path.Combine(folder, "..", ".tools", "HeadsetPower.ps1"))) + "\r\n" +
                "Refresh rate JSON: " + (frequencyValid ? "OK" : "FAILED") + "\r\n" +
                "Refresh rate helper present: " + File.Exists(Path.GetFullPath(Path.Combine(folder, "..", ".tools", "HeadsetFrequency.ps1"))) + "\r\n" +
                "Recenter JSON and guards: " + (recenterValid ? "OK" : "FAILED") + "\r\n" +
                "Recenter helper present: " + File.Exists(Path.GetFullPath(Path.Combine(folder, "..", ".tools", "HeadsetRecenter.ps1"))) + "\r\n" +
                "Control switch targets: " + (switchValid ? "OK" : "FAILED") + "\r\n" +
                "Untested firmware answer: " + (firmwareValid ? "OK" : "FAILED") + "\r\n" +
                "Power mode reapply replies: " + (reapplyValid ? "OK" : "FAILED") + "\r\n" +
                "Unfinished session warning: " + (unfinishedValid ? "OK" : "FAILED") + "\r\n" +
                "Window arrangement: " + (arrangeValid ? "OK" : "FAILED") + "\r\n" +
                "Power mode changes kept for Default: " + (changesValid ? "OK" : "FAILED") + "\r\n" +
                "Main window fits a small screen: " + (fitValid ? "OK" : "FAILED") + "\r\n" +
                "Unhandled errors are logged, one plain message: " + (crashValid ? "OK" : "FAILED") + "\r\n" +
                "Driver files checked before elevation: " + (driverValid ? "OK" : "FAILED") + "\r\n" +
                "Headset options send only edits: " + (optionsValid ? "OK" : "FAILED") + "\r\n" +
                "Tracking episodes: " + (trackingKeyValid ? "OK" : "FAILED") + "\r\n" +
                "Battery advice and capture sizes: " + (batteryValid ? "OK" : "FAILED") + "\r\n" +
                "Defaults: Wi-Fi; 30 fps; capture 720; 2D; 3DoF; headset displays off\r\n" +
                "Result: " + (valid ? "OK" : "FAILED") + "\r\n" +
                "No window was created and no headset session was started.\r\n";
            File.WriteAllText(Path.Combine(state, "self-check.txt"), report, new UTF8Encoding(true));
            return valid ? 0 : 1;
        }

        // Fake helper replies: only "applied" and "failed" put a sentence on the status line; deferred and nothing-to-do stay silent.
        private static bool PowerReapplyCheck()
        {
            JavaScriptSerializer json = new JavaScriptSerializer();
            Func<string, Dictionary<string, object>> parse = delegate(string text) { return json.Deserialize<Dictionary<string, object>>(text); };
            if (HeadsetOptions.PowerReadingText(parse("{\"cpu_max_khz\":[1920000,1920000],\"gpu_max_hz\":\"unknown\"}"), "Eco") !=
                "CPU maximum 1.92 GHz · Readings match Eco") return false;
            string applied, failed, deferred, none, broken, missing;
            bool ok = PowerReapply.Describe(parse("{\"success\":true,\"result\":{\"action\":\"applied\",\"message\":\"Power mode Eco applied again after the headset restarted.\"}}"), out applied) == "applied" &&
                applied == "Power mode Eco applied again after the headset restarted." &&
                PowerReapply.Describe(parse("{\"success\":true,\"result\":{\"action\":\"failed\",\"message\":\"The headset restarted. Power mode Eco was not applied again: x. Choose it again in Headset settings › Power & Performance.\"}}"), out failed) == "failed" &&
                failed.StartsWith("The headset restarted.") &&
                PowerReapply.Describe(parse("{\"success\":true,\"result\":{\"action\":\"deferred\",\"message\":null}}"), out deferred) == "deferred" && deferred == null &&
                PowerReapply.Describe(parse("{\"success\":true,\"result\":{\"action\":\"done\",\"message\":null}}"), out none) == "none" && none == null &&
                PowerReapply.Describe(parse("{\"success\":false,\"error\":\"No headset\"}"), out broken) == "failed" && broken.EndsWith("No headset") &&
                PowerReapply.Describe(null, out missing) == "failed" && missing != null &&
                PowerReapply.Due(parse("{\"headset\":{},\"power_mode_reapply\":true}")) && !PowerReapply.Due(parse("{\"headset\":{}}")) &&
                !PowerReapply.Due(parse("{\"busy\":true}")) && !PowerReapply.Due(null);
            // Only a boot that changed while the Manager is open, once per run, never with a settings window open.
            Func<string, string, Dictionary<string, object>> reading = delegate(string seen, string due) {
                return parse("{\"headset\":{},\"boot_identity\":{\"serial\":\"SER1\",\"boot\":\"" + seen + "\"}" + (due == null ? "" : ",\"power_mode_reapply\":" + due) + "}"); };
            HashSet<string> tried = new HashSet<string>();
            string serial, boot;
            ok = ok && PowerReapply.BootKey(reading("8", null), out serial, out boot) == "SER1/8" && serial == "SER1" && boot == "8" &&
                !PowerReapply.ShouldRun(reading("7", "true"), "SER1/7", tried, false) &&          // first boot read: the starting point
                PowerReapply.ShouldRun(reading("8", "true"), "SER1/7", tried, false) &&
                !PowerReapply.ShouldRun(reading("8", null), "SER1/7", tried, false) &&
                !PowerReapply.ShouldRun(reading("8", "true"), "SER1/7", tried, true) &&           // Headset options or Advanced settings open
                !PowerReapply.ShouldRun(reading("8", "true"), null, tried, false) &&
                !PowerReapply.ShouldRun(parse("{\"headset\":{},\"power_mode_reapply\":true}"), "SER1/7", tried, false);
            tried.Add("SER1/8");
            ok = ok && !PowerReapply.ShouldRun(reading("8", "true"), "SER1/7", tried, false) &&   // tried once in this run
                PowerReapply.ShouldRun(reading("9", "true"), "SER1/7", tried, false) &&
                PowerReapply.BootKey(parse("{\"boot_identity\":{\"serial\":\"S 1\",\"boot\":\"8\"}}"), out serial, out boot) == null &&
                PowerReapply.Describe(parse("{\"success\":true,\"result\":{\"action\":\"skipped\",\"message\":null}}"), out none) == "none" && none == null;
            return ok;
        }
    }

    internal static class LauncherVideo
    {
        internal static string Flags(bool stereo) { return " --video-view " + (stereo ? "half_sbs" : "2d"); }
        // Section 1's mirror: Standard copies the headset screen; Clean is the headset's own straight picture of the eye.
        // Anyone who never chose a mirror gets Clean (index 1). A mirror saved in section 1 is kept.
        internal const int DefaultMirrorIndex = 1;
        // A saved mirror counts only when the person chose it; an older file wrote "standard" for anyone who changed fps or quality.
        internal static int MirrorIndexFromSaved(string saved, bool chosen) { return chosen ? (saved == "clean" ? 1 : 0) : DefaultMirrorIndex; }
        internal static string MirrorFlag(bool clean) { return " --mirror " + (clean ? "clean" : "standard"); }
        internal const string StandardHelp = "Standard shows what you see in the lenses, including games' start screens and the room. Quality sets PC picture size.";
        // The Clean mirror is called "Raw" on screen; the
        // saved value and the flags stay "clean".
        internal const string CleanName = "Raw";
        internal const string CleanHelp = "Raw is the headset's own picture, sharper and lighter; some games' start screens do not show. Quality sets PC picture size.";
        // The same ladder for both mirrors. Native is the whole headset screen for
        // Standard, and 2880 x 2880 for Clean (where its detail stops growing; never enlarged).
        internal static readonly object[] SizeNames = { "Economy (720)", "Balanced (1080)", "Detail (1440)", "Sharp (1920)", "Ultra (2560)", "Native" };
        private static readonly int[] SizeValues = { 720, 1080, 1440, 1920, 2560, 0 };
        internal static int SizeValue(int index) { return SizeValues[Math.Max(0, Math.Min(SizeValues.Length - 1, index))]; }
        // Open-HeadsetMirror.ps1 and pfdm.ps1 accept 720, 1080 and 1440 only: larger choices and Native (0) use 1440.
        internal static int LegacySize(int index) { int value = SizeValue(index); return value == 0 ? 1440 : Math.Min(1440, value); }
        internal static string SizeArgument(int index) { int value = SizeValue(index); return value == 0 ? "native" : value.ToString(System.Globalization.CultureInfo.InvariantCulture); }
        internal const string HeavyHelp = " Ultra and Native are heavy for the headset: its own frame rate can drop. For tests.";
        // With Ultra eco the Standard mirror's picture is
        // 638-663 ms old and the Clean one's 117-138 ms, so Ultra eco switches section 1 to Clean (index 1).
        internal static int MirrorForPowerMode(string profile, int current) { return profile == "ultra_eco" ? 1 : current; }
        internal const string CleanForUltraEco = "Mirror set to Raw: with Ultra eco it shows the picture about 5 times sooner. Standard is still in the Mirror list.";
        internal static string Help(bool clean, int sizeIndex) { return clean ? CleanHelp : StandardHelp + (sizeIndex >= 4 ? HeavyHelp : ""); }
        // What draws the picture on this PC. Processor sends no flag at all: the session starts exactly as without this choice.
        internal static readonly object[] RendererNames = { "Processor", "Graphics card" };
        internal static string RendererFlags(bool graphicsCard) { return graphicsCard ? " --gpu-surface on --hw-decoder auto" : ""; }
    }

    internal static class LauncherAudio
    {
        internal static string Flags(bool enabled,string preset,bool duplicate,int volume,bool mute)
        {
            if(!enabled)return "";
            if(preset!="aac-200" && preset!="opus-200" && preset!="opus-150" && preset!="raw-50")throw new ArgumentException("Unknown audio preset.");
            if(volume<0 || volume>100)throw new ArgumentOutOfRangeException("volume");
            return " --audio --audio-codec "+(preset=="aac-200" ? "aac" : preset=="raw-50" ? "raw" : "opus")+
                " --audio-bit-rate 128000 --audio-buffer-ms "+(preset=="opus-150" ? "150" : preset=="raw-50" ? "50" : "200")+
                (duplicate ? " --audio-duplicate" : " --no-audio-duplicate")+
                " --audio-volume "+(volume/100.0).ToString("0.##",System.Globalization.CultureInfo.InvariantCulture)+
                (mute ? " --audio-mute" : " --no-audio-mute");
        }
    }

    internal sealed class AudioOptionsDialog : PFDMHeadset.Shown.Form
    {
        readonly ComboBox preset=new ComboBox {Name="audioPreset",DropDownStyle=ComboBoxStyle.DropDownList,Dock=DockStyle.Fill};
        readonly CheckBox duplicate=new CheckBox {Text="Mute the headset while its sound plays on this PC",Dock=DockStyle.Fill};
        // A ticked box turns on what the Manager changes; the saved value stays "duplicate".
        // Shortest delay (no compression, 50 ms) is the default: 57-85 ms behind the picture
        // in the window against 279-297 ms for Standard, with no gaps.
        internal string Preset {get {return new string[]{"raw-50","aac-200","opus-200","opus-150"}[preset.SelectedIndex];}}
        internal bool Duplicate {get {return !duplicate.Checked;}}
        internal AudioOptionsDialog(string selected,bool keep)
        {
            Text="Sound options";AutoScaleDimensions=new SizeF(Theme.StartDpi, Theme.StartDpi);AutoScaleMode=AutoScaleMode.Dpi;
            ClientSize=new Size(620,248);FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;Theme.Minimizable(this);StartPosition=FormStartPosition.CenterParent;Theme.Window(this);
            TableLayoutPanel body=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=5,Padding=new Padding(16),Margin=new Padding(0)};
            foreach(int height in new int[]{24,34,30,78,44})body.RowStyles.Add(new RowStyle(SizeType.Absolute,height));
            Label title=new Label {Text="Audio preset",Dock=DockStyle.Fill,ForeColor=Theme.Ink,Font=Theme.Font(11F,FontStyle.Bold)};
            preset.Items.AddRange(new object[]{"Shortest delay (recommended)","Standard","Lighter on the network","Shorter delay"});
            preset.SelectedIndex=selected=="aac-200" ? 1 : selected=="opus-200" ? 2 : selected=="opus-150" ? 3 : 0;
            duplicate.Checked=!keep;
            Label help=new Label {Text="Shortest delay suits most people: the sound comes about a quarter of a second sooner and uses about 1.5 Mbit/s of Wi-Fi. Standard compresses the sound to use less Wi-Fi. Lighter on the network sends even less sound data. Shorter delay plays the compressed sound about 50 ms sooner than Standard.",Dock=DockStyle.Fill,ForeColor=Theme.Muted,Font=Theme.Font(9F,FontStyle.Regular)};
            FlowLayoutPanel buttons=new FlowLayoutPanel {Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft,Margin=new Padding(0)};
            Button cancel=new Button {Text="Cancel",DialogResult=DialogResult.Cancel,Size=new Size(100,34)};
            Button apply=new Button {Text="Apply",DialogResult=DialogResult.OK,Size=new Size(100,34)};
            buttons.Controls.Add(cancel);buttons.Controls.Add(apply);
            body.Controls.Add(title,0,0);body.Controls.Add(preset,0,1);body.Controls.Add(duplicate,0,2);body.Controls.Add(help,0,3);body.Controls.Add(buttons,0,4);Controls.Add(body);
            HoverHelp.Text["AudioOptionsDialog/audioPreset"]="Shortest delay suits most people: the sound comes about a quarter of a second sooner and uses about 1.5 Mbit/s of Wi-Fi. Standard compresses the sound to use less Wi-Fi. Lighter on the network sends even less sound data. Shorter delay plays the compressed sound about 50 ms sooner than Standard.";
            HoverHelp.Text[duplicate.Text]="Ticked: the headset goes quiet while its sound plays on this PC. Unticked: the sound also keeps playing in the headset, as without the Manager.";
            HoverHelp.Text["AudioOptionsDialog/Apply"]="Use these choices the next time sound is enabled. The current video and control session stays open.";
            HoverHelp.Text["AudioOptionsDialog/Cancel"]="Close Sound options without changing the choices.";
            AcceptButton=apply;CancelButton=cancel;Theme.Apply(this,apply);HoverHelp.Apply(this);
        }
    }

    // The launcher's mode buttons on a running control window: the mode already on switches control off ("view").
    // The same rule as toggle() in StandaloneControl/control_command.py, used by the window's own buttons.
    /// <summary>The PC VR Direct window and the main window side by side. The PC VR window is a window of its own: not modal,
    /// without an owner and not topmost, so clicking the main window brings it forward like any program. While it is open and idle, Start mirroring runs
    /// normally. While Steam Link or Virtual Desktop is connected, Start mirroring joins that connection as a view-only Clean mirror with modest sizes
    /// (never taking a reservation, never running owner.py, never touching tracking, displays or settings). Stopping the mirror leaves PC VR connected,
    /// and Disconnect closes the mirror automatically.</summary>
    internal static class PcvrCoexistence
    {
        internal const string OpenStatus = "PC VR Direct is open · the \"Start mirroring\" button works here (view only).";
        internal const string OpenDetail = "View only while connected. Cursor and Motion controllers modes disconnect PC VR first.";
        internal const string BusyReason = "PC VR Direct is connected to the headset. Wait until it connects to start a view-only mirror, or Disconnect there first.";
        internal const string ConnectingReason = "PC VR Direct is still connecting to the headset. Wait until it connects, then press the \"Start mirroring\" button.";
        internal const string DisconnectingReason = "PC VR Direct is disconnecting. Wait for it to finish, then press the \"Start mirroring\" button.";
        internal const string MonitorBusyReason = "PC VR Direct is showing a game on a monitor. Stop showing there, then press the \"Start mirroring\" button.";
        internal const string OtherModesReason = "PC VR Direct is open. Close that window to use Cursor mode or Motion controllers mode.";
        internal const int GuestMaxFps = 30;

        /// <summary>Legacy overload retained for callers without link state.</summary>
        internal static string MirrorStartReason(bool pcOpen, bool pcBusy) { return pcOpen && pcBusy ? BusyReason : null; }

        /// <summary>The sentence to say instead of starting the mirror, or null when it may start.</summary>
        internal static string MirrorStartReason(bool pcOpen, bool pcBusy, bool linkConnected, bool linkRunning, bool linkStopping)
        {
            if (!pcOpen || !pcBusy) return null;
            if (linkStopping) return DisconnectingReason;
            if (linkConnected) return null;
            if (linkRunning) return ConnectingReason;
            return MonitorBusyReason;
        }

        internal static bool UseGuestMirror(bool pcOpen, bool linkConnected) { return pcOpen && linkConnected; }

        internal static string GuestStoppingDetail(bool pcOpen, bool linkConnected, bool linkStopping)
        {
            if (pcOpen && linkConnected && !linkStopping)
                return "Closing the view-only mirror. PC VR Direct stays connected.";
            if (pcOpen && linkStopping)
                return "Closing the view-only mirror while PC VR Direct disconnects.";
            return "Closing the view-only mirror.";
        }

        internal static string GuestStoppedDetail(bool pcOpen, bool linkConnected, bool linkStopping)
        {
            if (pcOpen && linkConnected && !linkStopping)
                return "PC VR Direct stays connected. Press the \"Start mirroring\" button to open the view-only mirror again.";
            if (pcOpen && linkStopping)
                return "PC VR Direct is disconnecting.";
            return "You can change the options and start another session.";
        }

        internal static bool IsGuestLinkDetail(string text)
        {
            return text == GuestStoppedDetail(true, true, false) ||
                   text == GuestStoppedDetail(true, false, true);
        }

        internal static int GuestFps(int requestedFps)
        {
            return Math.Max(30, Math.Min(GuestMaxFps, requestedFps > 0 ? requestedFps : GuestMaxFps));
        }

        internal static string GuestSizeArgument(int qualityIndex, bool stereo)
        {
            if (stereo) return "720";
            int value = LauncherVideo.SizeValue(qualityIndex);
            int capped = value == 0 ? 1080 : Math.Min(1080, value);
            return capped.ToString(System.Globalization.CultureInfo.InvariantCulture);
        }

        private static string QuoteArg(string text) { return "\"" + (text ?? "").Replace("\"", "\\\"") + "\""; }

        internal static string BuildGuestMirrorArguments(
            string scriptPath, string sessionId, string stopFilePath, int launcherPid,
            string hostRunFolder, string hostStopFilePath, bool testInput, bool usb,
            int requestedFps, int qualityIndex, bool stereo)
        {
            string hostStop = String.IsNullOrEmpty(hostStopFilePath) ? "" : " --guest-host-stop " + QuoteArg(hostStopFilePath);
            return "-B " + QuoteArg(scriptPath)
                + " --execute --live --mode view"
                + " --session " + sessionId
                + " --stop-file " + QuoteArg(stopFilePath)
                + " --launcher-parent " + launcherPid.ToString(System.Globalization.CultureInfo.InvariantCulture)
                + " --guest-pcvr " + QuoteArg(hostRunFolder)
                + hostStop
                + (testInput ? " --test-input" : "")
                + (usb ? " --connection usb" : "")
                + " --max-fps " + GuestFps(requestedFps).ToString(System.Globalization.CultureInfo.InvariantCulture)
                + " --max-size " + GuestSizeArgument(qualityIndex, stereo)
                + LauncherVideo.Flags(stereo)
                + " --mirror clean";
        }
    }

    internal static class ControlSwitch
    {
        // What each mode is for.
        internal const string CursorIdle = "Cursor mode \u00b7 Home & 2D apps", ControllersIdle = "Motion controllers \u00b7 immersive apps";

        internal static string Caption(string reported, string button)
        {
            if (button == "view")
                return reported == null ? "Start mirroring" : reported == "view" ? "Mirroring" : "Switch to mirror only";
            if (button == "cursor")
                // The same names as the control window's own buttons.
                // The idle buttons also say what each mode is for.
                return reported == "cursor" ? "Turn off Cursor mode" : CursorIdle;
            return reported == "controllers" ? "Turn off Motion controllers mode" : ControllersIdle;
        }

        internal static string Target(string reported, string pressed)
        {
            if (pressed != "view" && pressed != "cursor" && pressed != "controllers") throw new ArgumentException("Unknown control.");
            return pressed != "view" && reported == pressed ? "view" : pressed;
        }
    }

    internal sealed partial class LauncherForm : PFDMHeadset.Shown.Form
    {
        private readonly Color navy = Theme.Navy;
        private readonly Color ink = Theme.Ink;
        private readonly Color muted = Theme.Muted;
        private readonly Color teal = Theme.Teal;
        private readonly Color page = Theme.Page;
        private readonly string appFolder;
        private readonly bool testInput;
        protected override bool ShowWithoutActivation { get { return testInput; } }
        protected override CreateParams CreateParams { get { CreateParams p=base.CreateParams;if(testInput)p.ExStyle|=0x08000000;return p; } }
        private readonly string stateFolder;
        private readonly string backendPath;
        private readonly object logLock = new object();
        private ComboBox connection;
        private Button pairWifi;
        private Button pairWifiCode;
        private Label pairFeedback;
        private bool pairBusy;
        private bool connectionFailureSeen;
        private CheckBox headsetScreenOff;
        private TrackBar fps;
        private ComboBox captureQuality, mirrorChoice, pictureRenderer;
        private bool mirrorChosen;
        private Label fpsValue;
        private CheckBox playSound, muteSound;
        private TrackBar soundVolume;
        private Button soundOptions;
        private Label soundStatus;
        private string soundPreset="raw-50", soundError;
        private bool soundDuplicate=true, soundSyncing, soundDirty, soundBusy, soundActual, soundReceiving;
        private int audioSequence, pendingAudioSequence;

        private RadioButton flatView;
        private RadioButton stereoView;
        private RadioButton tracking3;
        private RadioButton tracking6;
        private Panel viewPair, trackPair;   // image and tracking: two radio groups in one card
        private Button start;
        private Button stop;
        private Button renderSettings;
        private Button pcvr;
        private Button androidControl;
        private Button mouseControl;
        private Button cursorControl;
        private bool mouseSession;
        private bool guestMirrorSession;
        private bool mouseSessionUsb;   // the running control window was started over the cable (Connection: USB)
        private string mouseRun;
        // Control as a switch on top of the picture. 2D mirroring opens the control window with control off; the three
        // buttons then switch control in that running window. The launcher shows what the window reports (status.json).
        private static readonly bool MirrorInControlWindow = true;
        private string mouseStartMode;
        private string reportedControl;
        private bool controlSwitching, controlSwitchable;
        private int controlSequence, pendingControlSequence;
        private string controlError;
        private bool mouseWindowReady, controlUsed;
        private RecoveryPanel recoveryPanel;
        private ResetHotKey resetHotKey; private bool resetHotKeyAvailable = true;
        private Button resetControl;
        private volatile string resetResultFile;
        // The session a Take back was asked to stop. When that session ends with a cleanup error, the Take back
        // itself reports the outcome; the "Session ended" warning told the person to press Take back, which they had just done.
        private Process takeBackSession;
        private readonly object resetLock = new object();
        private string interruptedSession;
        private SessionWarning interruptedWarning;
        private Pfdm.PcvrCandidate.SessionForm pcDialog;
        private bool pcParentCloseRequested;
        private readonly Pfdm.PcvrCandidate.RecoveryGate commonRecoveryGate = new Pfdm.PcvrCandidate.RecoveryGate();
        private bool RecoveryBlocked { get {
            if(resetResultFile!=null || interruptedSession!=null)return true;
            string root = Pfdm.PcvrCandidate.Integration.AssetRoot(Path.GetFullPath(Path.Combine(appFolder, "..")));
            return !commonRecoveryGate.CanStart(
                File.Exists(Path.Combine(root, "recovery-required.json")),
                File.Exists(Path.Combine(root, "active-oem-session.json")));
        } }
        // Take back put the headset right, so what blocked the buttons until it did is over: the check a session asked for, and the two notes
        // Show game on monitor leaves when it ends badly. No button removed them, so one bad end blocked the Manager for good. A Take back
        // that only put back the last session's values (quiet) says nothing about that window's; and while it is open the notes are its own.
        private void ReleaseRecovery(bool notes)
        {
            commonRecoveryGate.Clear();
            if (!notes || pcDialog != null) return;
            string root = Pfdm.PcvrCandidate.Integration.AssetRoot(Path.GetFullPath(Path.Combine(appFolder, "..")));
            foreach (string name in new string[] { "recovery-required.json", "active-oem-session.json" })
                try { File.Delete(Path.Combine(root, name)); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
        }

        private HeadsetSettingsDialog settingsDialog;
        private ContextMenuStrip managerMenu;
        private Button managerButton;
        private ToolStripMenuItem companionMenuItem;
        private ToolStripMenuItem windowsMenuItem;
        private WindowPlacementDialog placementDialog;
        private PcTracesDialog pcTracesDialog;
        private CompanionDialog companionDialog;
        private HubAppDialog hubAppDialog;
        private readonly HubHelperHold hubHelper = new HubHelperHold();
        // Background companion/care guards (WifiHold, SteamLinkGuardHold, PanelsOffGuardHold) follow Connection via USB-PREFERRED.
        private readonly WifiHold wifiHold = new WifiHold();
        private readonly SteamLinkGuardHold steamLinkGuard = new SteamLinkGuardHold();
        private readonly PanelsOffGuardHold panelsOffGuard = new PanelsOffGuardHold();
        private volatile bool usbPreferred;
        private DateTime lastCareWriteUtc = DateTime.MinValue;
        private readonly Dictionary<string, int> staysTries = new Dictionary<string, int>();   // by headset start and connection
        private bool staysBusy;
        private const int StaysAttempts = 3;
        private bool recenterBusy;
        private DateTime recenterFeedbackUntil;
        private Label status;
        private Label detail;
        private Label statusBadge;
        // The first words of the session's request to switch the physical controllers off (simulated_session.SWITCH_OFF_TEXT).
        internal const string SwitchOffStep = "Switch your controllers off";
        private Label batteryLine;
        private Label subtitle;
        private Button clearQuestion;
        private Button fixTracking;
        private bool trackingFixBusy;
        private Button wakeHeadset;private bool wakeBusy;
        private DateTime wakeWatchUntil;
        private int wakeGeneration;
        private const string AwakeMessage = "The headset is awake.";
        private void EndWakeWatch()
        {
            wakeWatchUntil = default(DateTime);
            batteryTimer.Interval = 60000;
            if (session == null && status.Text == AwakeMessage)
            {
                status.Text = "Ready to start";
                detail.Text = "";
            }
        }
        private string trackingFixNotice = "";
        private string trackingAutoPendingKey;
        private System.Windows.Forms.Timer trackingAutoTimer;
        private readonly HashSet<string> trackingAutoTried = new HashSet<string>(StringComparer.Ordinal);
        private readonly Button[] answerQuestion = new Button[2];
        private Color batteryMuted;
        private WindowArranger arranger;
        private string pcStatusBefore, pcDetailBefore;
        private const string PcvrOpenStatus = PcvrCoexistence.OpenStatus;
        private const string PcvrOpenDetail = PcvrCoexistence.OpenDetail;
        private AppCatalogPanel appCatalog;
        private readonly string steamLinkCheckSession = Guid.NewGuid().ToString("N");
        private InfoMark trackingHelp;
        private bool trackingHeld, trackingChoice;
        internal const string PictureUseText = "Settings for Mirror, Control and PC VR. Peek (in PC VR Direct): up to 1080p 2D, 720p 3D, 30 fps.";
        private const string TrackingHelpText = "Cursor mode and Motion controllers mode always use 6DoF; your choice comes back when the session ends.";
        private System.Windows.Forms.Timer batteryTimer;
        private bool batteryBusy, batteryRefreshPending;
        private int reportedDisplaysSeq;
        private readonly HashSet<string> firmwareWarned = new HashSet<string>(StringComparer.Ordinal);
        private readonly HashSet<string> runtimeChecked = new HashSet<string>(StringComparer.Ordinal);
        // Set while the power mode is applied again after a headset restart (Headset options, off by default).
        private bool powerReapplyBusy;
        // Extreme saving below 20 %: the helper of the minute, what it said last, and the close with the limits to put back.
        private bool extremeBusy, extremeClosing;
        private string extremeSuffix = "", extremeDetail = "";
        private Dictionary<string,object> lastBatteryResult;
        // The first headset boot read in this run (the starting point), the boots already tried in this run,
        // the headset and boot read last, and how many of Headset options and Advanced settings are open.
        private string powerBootFirst, powerBootSerial, powerBootValue;
        private readonly HashSet<string> powerBootTried = new HashSet<string>();
        private readonly HashSet<string> powerBootAsked = new HashSet<string>();
        private int settingsDialogsOpen;
        private TableLayoutPanel options;
        private Process session;
        private string stopPath;
        private string logPath;
        private DateTime started;
        private DateTime stopRequestedAt;
        private bool stopRequested;
        // A control mode pressed while a session is still stopping: started once that session has ended cleanly
        // (otherwise the click was lost until «Control session stopped» appeared).
        private string startAfterStop;
        // PC VR and the control session take turns directly. PC VR Direct pressed during a session
        // ends the session and opens PC VR Direct when the headset is back as it was; Cursor or Motion controllers pressed while PC VR
        // Direct is open disconnects PC VR (after asking, when SteamVR or a game would close) and starts that mode.
        private bool pcvrAfterStop;
        private string pcvrSwitchMode;
        private bool closing;
        private bool allowClose;
        // Tells Windows why it must wait while a session is put back (ShutdownGuard.cs).
        private readonly ShutdownGuard shutdownGuard = new ShutdownGuard();
        private System.Windows.Forms.Timer refreshTimer;

        internal LauncherForm(string folder,bool testInput=false)
        {
            this.testInput=testInput;
            appFolder = folder;
            stateFolder = Path.Combine(folder, "state");
            backendPath = Path.GetFullPath(Path.Combine(folder, "..", "Open-HeadsetMirror.ps1"));
            Text = "Unofficial PFDMR Manager";
            AutoScaleDimensions = new SizeF(Theme.StartDpi, Theme.StartDpi);
            ClientSize = new Size(1264, 632);
            MinimumSize = SizeFromClientSize(new Size(1264, 632));
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = Theme.Font(10F, FontStyle.Regular);
            BackColor = page;
            Icon = File.Exists(Path.Combine(folder, "PFDMHeadset.ico"))
                ? new Icon(Path.Combine(folder, "PFDMHeadset.ico")) : SystemIcons.Application;
            Theme.Window(this);
            BuildInterface();
            connection.Name = "connection"; fps.Name = "fps"; captureQuality.Name = "captureQuality"; mouseControl.Name = "mouseControl";
            Theme.Apply(this);
            HoverHelp.Apply(this);
            // What can be clicked says what it does, also a line of text.
            HoverHelp.Set(batteryLine, "Opens Headset settings at Power & Performance.");
            SetActive(false);
            Shown+=delegate {
                CheckInterruptedSession();
                if(interruptedSession==null&&!RecoveryBlocked&&!testInput){string unfinished=HumanReset.UnfinishedSession(appFolder);
                    if(unfinished!=null){statusBadge.Text="CHECK REQUIRED";status.Text=unfinished;detail.Text="Click the \"Take back headset control\" button to put the headset back as it was.";BeginInvoke((Action)ShowLeftoverChoice);}
                    else if(IsStaleReservation()){statusBadge.Text="CHECK REQUIRED";status.Text="Previous session left a stale lock.";detail.Text="A previous session left a lock file. Click the \"Take back headset control\" button to clear it.";BeginInvoke((Action)ShowLeftoverChoice);}}
                resetHotKey=new ResetHotKey(RequestHumanReset,delegate(bool registered) {
                    if(!IsDisposed)BeginInvoke((Action)delegate {resetHotKeyAvailable=registered;resetControl.Text=registered ? "Take back headset control (Ctrl+Alt+F10)" : "Take back headset control (shortcut unavailable)";if(pcDialog!=null&&!pcDialog.IsDisposed)pcDialog.UpdateShortcutsText();});
                });
            };
            FormClosed+=delegate {if(resetHotKey!=null)resetHotKey.Dispose();};
            FormClosing += OnFormClosing;
            Shown += delegate { StartTray(); };
            Shown += delegate { StartSteamVrRecovery(); };
            // The 1264 x 632 size is a wish, not a right. On a small screen or a high Windows scale the
            // window and its minimum shrink to the working area of the screen it is on and the page scrolls (AutoScroll above).
            Load += delegate { FitToScreen(); };
            Shown += delegate { FitToScreen(); };
            // Theme refits after WinForms finishes scaling the frame and its children.
            wifiHold.CleanupFailed += delegate(string message) {
                try {
                    if (!IsDisposed && IsHandleCreated)
                        BeginInvoke((Action)delegate {
                            if (IsDisposed) return;
                            AppendLog(message, true);
                            if (session == null && !closing) {
                                statusBadge.Text = "CHECK REQUIRED";
                                status.Text = "Wi-Fi low-latency cleanup was not confirmed.";
                                detail.Text = "Reconnect the headset or click the \"Take back headset control\" button to finish cleanup.";
                            }
                        });
                } catch (Exception) { }
            };
            Shown += delegate { if (!testInput) { wifiHold.Update(appFolder, usbPreferred); steamLinkGuard.Update(appFolder, usbPreferred); hubHelper.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); } };
            Shown += delegate {
                if (testInput) return;
                var view = CompanionState.Startup(appFolder, FirstUseState.Needs(appFolder, false));
                if (view == CompanionState.StartupView.Guide) BeginInvoke((Action)OpenFirstUse);
                else if (view == CompanionState.StartupView.Companion) BeginInvoke((Action)OpenCompanion);
                else if (view == CompanionState.StartupView.Tray || view == CompanionState.StartupView.TrayWithGuide) {
                    guideOnTrayOpen = view == CompanionState.StartupView.TrayWithGuide;
                    BeginInvoke((Action)HideToTray);
                }
            };
            FormClosed += delegate {
                try { StopBackgroundGuards(); }
                finally { shutdownGuard.Release(); }
            };
            try { string carePath = Path.Combine(stateFolder, "headset-care.json"); if (File.Exists(carePath)) lastCareWriteUtc = File.GetLastWriteTimeUtc(carePath); } catch (Exception) { }
            refreshTimer = new System.Windows.Forms.Timer();
            refreshTimer.Interval = 1000;
            refreshTimer.Tick += delegate { RefreshStatus(); };
            refreshTimer.Start();
            System.Windows.Forms.Timer cliTimer = new System.Windows.Forms.Timer { Interval = 250 };
            cliTimer.Tick += delegate { PollCliCommands(); };
            cliTimer.Start();
            FormClosed += delegate { cliTimer.Stop(); cliTimer.Dispose(); };
            if (!testInput) {
                arranger = new WindowArranger(this, appFolder); FormClosed += delegate { arranger.Dispose(); };
                // Back on the monitor, at the place and size it was left, before it shows.
                Load += delegate { arranger.RestoreMain(); FitToScreen(); };
            }
        }

        // The window reads top to bottom by task: 1 see the headset, 2 control it or play, 3 apps;
        // then what is running (with the one Stop), then the recovery buttons, always in the same place.
        // The size a window of `wanted` size may have on a screen whose usable area is `area`.
        internal static Size LimitToArea(Size wanted, Rectangle area)
        {
            return new Size(Math.Max(1, Math.Min(wanted.Width, area.Width)), Math.Max(1, Math.Min(wanted.Height, area.Height)));
        }

        // The window's bounds moved and shrunk so that all of it is inside `area`.
        internal static Rectangle FitBounds(Rectangle bounds, Rectangle area)
        {
            Size size = LimitToArea(bounds.Size, area);
            int x = Math.Max(area.Left, Math.Min(bounds.X, area.Right - size.Width));
            int y = Math.Max(area.Top, Math.Min(bounds.Y, area.Bottom - size.Height));
            return new Rectangle(x, y, size.Width, size.Height);
        }

        private void FitToScreen()
        {
            if (WindowState != FormWindowState.Normal) return;
            Rectangle area = Screen.FromControl(this).WorkingArea;
            MinimumSize = LimitToArea(MinimumSize, area);
            Rectangle fitted = FitBounds(Bounds, area);
            if (fitted != Bounds) Bounds = fitted;
        }

        private bool compactHeader;
        private Func<Size, int, Size> fitPage;
        internal Size FitPage(Size page, int available) => fitPage(page, available);

        private void BuildInterface()
        {
            // The 1264 x 632 client area. Only smaller screens use the fallback scrollbars.
            AutoScroll = true;
            AutoScrollMinSize = new Size(1264, 632);
            TableLayoutPanel layout = new TableLayoutPanel { Name="condensedLayout", Dock=DockStyle.Fill, ColumnCount=1, RowCount=3, Padding=new Padding(14,8,14,8), Margin=new Padding(0) };
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,52));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,54));
            Controls.Add(layout);

            Panel hero = new Panel { Name="header", Dock=DockStyle.Fill, Margin=new Padding(0,0,0,8) };
            Theme.Hero(hero,true);
            Label title=MakeLabel("Unofficial PFDMR Manager",15F,FontStyle.Bold,ink);
            title.Name="productTitle";
            subtitle=MakeLabel("Monitor and control your Play For Dream MR headset from this PC.",9F,FontStyle.Regular,muted);
            subtitle.Name="productTagline";title.TextAlign=ContentAlignment.MiddleLeft;subtitle.TextAlign=ContentAlignment.MiddleLeft;
            statusBadge=MakeLabel("READY",9F,FontStyle.Bold,Theme.Good);
            statusBadge.Name="statusBadge";Theme.Pill(statusBadge);
            batteryLine=MakeLabel("",9F,FontStyle.Regular,muted);batteryMuted=muted;
            batteryLine.Name="batteryLine";batteryLine.TextAlign=ContentAlignment.MiddleRight;
            // With no headset the line is empty, and a click on that empty space opened Headset settings.
            batteryLine.TextChanged+=delegate { batteryLine.Cursor = batteryLine.Text.Length > 0 ? Cursors.Hand : Cursors.Default; };
            batteryLine.Click+=delegate { if (batteryLine.Text.Length > 0 && !busyForHeadsetOptions()) OpenHeadsetSettings(2); };
            Button setup=CompactButton("Setup guide",false);
            setup.Name="setupGuideProposal";setup.Enabled=true;setup.Font=Theme.Font(9F,FontStyle.Bold);
            setup.AccessibleDescription="Reopens the connection guide.";
            setup.Click+=delegate {OpenFirstUse();};
            HoverHelp.Text[setup.Text]=setup.AccessibleDescription;
            clearQuestion=CompactButton("Clear it",false);
            clearQuestion.Name="clearHeadsetQuestion";clearQuestion.Visible=false;clearQuestion.Font=Theme.Font(9F,FontStyle.Bold);
            clearQuestion.AccessibleDescription="Clears the question the headset is showing and waiting on. If it does not go away, the headset's Home restarts (about ten seconds).";
            clearQuestion.Click+=async delegate {await ClearHeadsetQuestionAsync();};
            HoverHelp.Text[clearQuestion.Text]=clearQuestion.AccessibleDescription;
            fixTracking=CompactButton("Fix tracking",true);
            fixTracking.Name="fixLostTracking";fixTracking.Visible=false;fixTracking.Font=Theme.Font(9F,FontStyle.Bold);
            fixTracking.AccessibleDescription=HoverHelp.Text["Fix tracking"];
            fixTracking.Click+=async delegate {await FixLostTrackingAsync(false);};
            // A headset put to sleep with a double tap did not always wake by hand, so the PC can wake it. Shown only while it is asleep.
            wakeHeadset=CompactButton("Wake headset",false);
            wakeHeadset.Name="wakeHeadset";wakeHeadset.Visible=false;wakeHeadset.Font=Theme.Font(9F,FontStyle.Bold);
            wakeHeadset.AccessibleDescription=HoverHelp.Text["Wake headset"];
            wakeHeadset.Click+=async delegate {await WakeHeadsetAsync();};
            // The question's own buttons: pressed as the Home would press them, then closed.
            for(int i=0;i<answerQuestion.Length;i++){Button answer=CompactButton("Answer",false);answer.Name="answerHeadsetQuestion"+(i+1);answer.Visible=false;answer.Font=Theme.Font(9F,FontStyle.Bold);answer.AccessibleDescription="Presses this button of the question the headset is showing, as if you pressed it in the headset, and closes the question.";answer.Click+=async delegate {await ClearHeadsetQuestionAsync(answer.Text);};answerQuestion[i]=answer;}
            hero.Controls.AddRange(new Control[]{title,subtitle,batteryLine,fixTracking,wakeHeadset,clearQuestion,answerQuestion[0],answerQuestion[1],setup,statusBadge});
            Action headerLayout=delegate {
                Place(title,46,3,270,36);Place(subtitle,317,3,362,36);
                subtitle.Width=Math.Max(subtitle.Width,Theme.TextWidth(subtitle,6));      // at 150 % the last word went to a second line
                int right=hero.ClientSize.Width;
                statusBadge.SetBounds(right-Ui(164),Ui(8),Ui(164),Ui(28));
                setup.SetBounds(compactHeader ? right-Ui(120) : statusBadge.Left-Ui(110),Ui(compactHeader ? 44 : 8),Ui(compactHeader ? 120 : 102),Ui(28));
                int lineRight=setup.Left;
                if(clearQuestion.Visible){clearQuestion.SetBounds(setup.Left-Ui(80),Ui(8),Ui(72),Ui(28));lineRight=clearQuestion.Left;}
                for(int i=answerQuestion.Length-1;i>=0;i--)if(answerQuestion[i].Visible){int w=Ui(Math.Min(110,Math.Max(64,TextRenderer.MeasureText(answerQuestion[i].Text,answerQuestion[i].Font).Width/Math.Max(1,Ui(1))+20)));answerQuestion[i].SetBounds(lineRight-w-Ui(6),Ui(8),w,Ui(28));lineRight=answerQuestion[i].Left;}
                if(fixTracking.Visible){int w=Ui(98);fixTracking.SetBounds(lineRight-w-Ui(6),Ui(8),w,Ui(28));lineRight=fixTracking.Left;}
                if(wakeHeadset.Visible){int w=Ui(112);wakeHeadset.SetBounds(lineRight-w-Ui(6),Ui(8),w,Ui(28));lineRight=wakeHeadset.Left;}
                // While the headset asks something, lost tracking, or the status line needs more room than sits beside the subtitle,
                // the subtitle yields its space so the headset state line stays on a single clean line.
                if(compactHeader)
                {
                    subtitle.Visible=false;
                    foreach (Button action in new[]{clearQuestion,answerQuestion[0],answerQuestion[1],fixTracking,wakeHeadset})
                        if (action.Visible) action.Top=Ui(44);
                    batteryLine.SetBounds(0,Ui(77),right,Ui(34));
                    return;
                }
                int narrowWidth=Math.Max(0,lineRight-subtitle.Right-Ui(8));
                bool fitsWithSubtitle=String.IsNullOrEmpty(batteryLine.Text) || TextRenderer.MeasureText(batteryLine.Text,batteryLine.Font,new Size(int.MaxValue,int.MaxValue),TextFormatFlags.SingleLine).Width<=narrowWidth;
                subtitle.Visible=!clearQuestion.Visible && !fixTracking.Visible && !wakeHeadset.Visible && String.IsNullOrEmpty(trackingFixNotice) && fitsWithSubtitle;
                int lineLeft=subtitle.Visible?subtitle.Right:title.Right;
                batteryLine.SetBounds(lineLeft+Ui(2),Ui(4),Math.Max(0,lineRight-lineLeft-Ui(6)),Ui(34));
            };
            hero.Layout+=delegate {headerLayout();};
            batteryLine.TextChanged+=delegate {headerLayout();};
            headerLayout();
            trackingAutoTimer=new System.Windows.Forms.Timer {Interval=15000};
            trackingAutoTimer.Tick+=async delegate {
                trackingAutoTimer.Stop();
                if(IsDisposed || closing || testInput || trackingFixBusy || !IsIdleForTrackingFix()) return;
                if(!HeadsetTrackingLost(lastBatteryResult)) return;
                string currentKey = TrackingLostKey(lastBatteryResult);
                if(trackingAutoPendingKey != null && currentKey != trackingAutoPendingKey) return;
                if(currentKey != null && trackingAutoTried.Contains(currentKey)) return;
                await FixLostTrackingAsync(true);
            };
            FormClosed+=delegate {trackingAutoTimer.Stop(); trackingAutoTimer.Dispose();};
            batteryTimer=new System.Windows.Forms.Timer {Interval=60000};
            batteryTimer.Tick+=delegate {
                if (wakeWatchUntil != default(DateTime) && (DateTime.UtcNow >= wakeWatchUntil || session != null)) EndWakeWatch();
                RefreshBattery();
            };
            Shown+=delegate {if(!testInput){batteryTimer.Start();
                // Also while the guide is not finished but the headset is known: this reading is what asks about an untested firmware, and
                // without that answer the guide's last page could never pass.
                if(!FirstUseState.Needs(appFolder,testInput)||File.Exists(Path.Combine(Path.GetFullPath(Path.Combine(appFolder,"..")),"local","config.json")))StartBatteryReading();}};
            FormClosed+=delegate {batteryTimer.Dispose();};
            layout.Controls.Add(hero,0,0);

            // No step numbers. Left: how the headset is reached, and the picture, tracking and
            // sound options that Mirror, Control and PC VR Direct use. Right: what you can do, each card on its own.
            TableLayoutPanel main=new TableLayoutPanel {Name="sections",Dock=DockStyle.Fill,ColumnCount=2,RowCount=1,Margin=new Padding(0)};
            main.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));main.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));
            layout.Controls.Add(main,0,1);
            // The whole left column is "options": closing, a settings window or a recenter still grey it out as one, as before.
            options=new TableLayoutPanel {Name="mirrorOptions",Dock=DockStyle.Fill,ColumnCount=1,RowCount=3,Margin=new Padding(0,0,6,0)};
            options.RowStyles.Add(new RowStyle(SizeType.Absolute,120));options.RowStyles.Add(new RowStyle(SizeType.Percent,100));options.RowStyles.Add(new RowStyle(SizeType.Absolute,44));
            main.Controls.Add(options,0,0);

            Panel connectionCard=Card();connectionCard.Name="connectionCard";connectionCard.Margin=new Padding(0,0,0,8);connectionCard.Padding=new Padding(16,8,16,8);
            options.Controls.Add(connectionCard,0,0);
            Panel connectionBlock=Block();connectionCard.Controls.Add(connectionBlock);
            InfoRow connectionTitle=new InfoRow(Theme.Heading(Theme.Glyph.Connection,"Headset connection"),
                "How this PC reaches the headset for mirroring and Headset settings: Wi-Fi, or USB with a cable. The \"Pair Wi-Fi by USB\" button sets up Wi-Fi once with the cable; the \"Pair by code\" button does it without one.",Theme.HeadingInset);
            connectionTitle.Name="connectionTitle";
            connection=new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList,FlatStyle=FlatStyle.Flat,Font=Theme.Font(10F,FontStyle.Regular),BackColor=page};
            connection.Items.AddRange(new object[]{"USB","Wi-Fi"});connection.SelectedIndex=1;
            usbPreferred = connection.SelectedIndex == 0;
            connection.SelectedIndexChanged += delegate {
                usbPreferred = connection.SelectedIndex == 0;
                SaveSection1Choices();
                if (!testInput) { wifiHold.Update(appFolder, usbPreferred); steamLinkGuard.Update(appFolder, usbPreferred); hubHelper.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); }
            };
            pairWifi=CompactButton("Pair Wi-Fi by USB",false);pairWifi.Name="pairWifi";pairWifi.Font=Theme.Font(9F,FontStyle.Bold);
            pairWifi.Click+=async delegate {await PairWifiAsync();};
            // "Pair by code" without the three dots, to the right of Pair Wi-Fi by USB.
            pairWifiCode=CompactButton("Pair by code",false);pairWifiCode.Name="pairWifiCode";pairWifiCode.Font=Theme.Font(9F,FontStyle.Bold);
            pairWifiCode.Click+=delegate {PairWifiByCode();};
            pairFeedback=MakeLabel("",9F,FontStyle.Regular,muted);pairFeedback.Name="pairFeedback";pairFeedback.AutoEllipsis=false;
            connectionBlock.Controls.AddRange(new Control[]{connectionTitle,connection,pairWifi,pairWifiCode,pairFeedback});
            connectionBlock.Layout+=delegate {
                int width=connectionBlock.ClientSize.Width;
                connectionTitle.SetBounds(0,0,Math.Min(width,connectionTitle.Needed),Ui(30));
                Place(connection,0,32,74,28);Place(pairWifi,82,32,168,28);Place(pairWifiCode,258,32,138,28);
                // The pairing result shows under its button, as before (PairWifiFeedbackChecks).
                pairFeedback.SetBounds(0,Ui(62),width,Ui(34));
            };
            // No empty band under the buttons. The card is 84 high (logical) without a
            // pairing result and 120 with one, the result still under its button; the picture card below takes the rest.
            float connectionRow=120F;
            Action fitConnection=delegate {
                bool shown=!String.IsNullOrEmpty(pairFeedback.Text);pairFeedback.Visible=shown;
                float wanted=shown?120F:84F;
                if(wanted==connectionRow)return;
                RowStyle row=options.RowStyles[0];row.Height=row.Height*wanted/connectionRow;connectionRow=wanted;
            };
            pairFeedback.TextChanged+=delegate {fitConnection();};fitConnection();

            Panel pictureCard=Card();pictureCard.Name="pictureCard";pictureCard.Margin=new Padding(0,0,0,8);pictureCard.Padding=new Padding(16,8,16,8);
            options.Controls.Add(pictureCard,0,1);
            Panel picture=Block();pictureCard.Controls.Add(picture);
            Label pictureHeading=Theme.Heading(Theme.Glyph.Settings,"Picture, tracking and sound");pictureHeading.Dock=DockStyle.None;
            // The line says what these settings serve and the Peek's limits.
            // Two sentences, one per line, so the card keeps one layout at every width.
            Label pictureUse=MakeLabel(PictureUseText,9F,FontStyle.Regular,muted);pictureUse.AutoEllipsis=false;
            pictureUse.Name="pictureUse";
            // An ⓘ holds only what the controls' own help does not say.
            InfoRow viewTitle=new InfoRow(MakeLabel("Image",10.5F,FontStyle.Bold,ink),
                "3D works with any 3D monitor that plays side-by-side video. Tested with Owl3D: enable Stereo 3D Playback for the Shift monitor.",0);
            flatView=MakeRadio("2D · left eye",0,26,true);stereoView=MakeRadio("3D · Half SBS",0,52,false);
            flatView.Font=stereoView.Font=Theme.Font(10F,FontStyle.Regular);
            trackingHelp=new InfoMark(TrackingHelpText);
            Label trackingTitle=MakeLabel("Tracking",10.5F,FontStyle.Bold,ink);
            tracking3=MakeRadio("3DoF · rotation only",0,26,true);tracking6=MakeRadio("6DoF · rotation and position",0,52,false);
            tracking3.Font=tracking6.Font=Theme.Font(10F,FontStyle.Regular);
            // v8 put the four choices in one card, and Windows makes every radio button of one parent a single group: choosing 2D
            // cleared 6DoF, and an arrow key crossed from one pair to the other. Each pair has its own panel.
            viewPair=new Panel{BackColor=Color.Transparent,Name="viewPair"};viewPair.Controls.AddRange(new Control[]{flatView,stereoView});
            trackPair=new Panel{BackColor=Color.Transparent,Name="trackPair"};trackPair.Controls.AddRange(new Control[]{tracking3,tracking6});
            InfoRow fpsTitle=new InfoRow(MakeLabel("Frame rate",10.5F,FontStyle.Bold,ink),
                "The real rate can be lower: it depends on the headset, the connection and the monitor.",0);
            fpsValue=MakeLabel("30 fps",12F,FontStyle.Bold,teal);fpsValue.TextAlign=ContentAlignment.MiddleRight;
            // 30 fps until the person chooses; at 4K the Home and the 2D live view gain
            // nothing from 60, and 60 can add half a second of lag.
            // The 30 / 60 / 90 marks below still switch in one click, and a saved choice wins.
            fps=new NumberSlider {Minimum=30,Maximum=90,Value=30,SmallChange=1,LargeChange=10,TickFrequency=15,AutoSize=false,BackColor=Theme.Surface};
            fps.ValueChanged+=delegate {fpsValue.Text=fps.Value+" fps";};
            Label low=MakeLabel("30 fps",9F,FontStyle.Regular,muted),mid=MakeLabel("60 fps",9F,FontStyle.Regular,muted),high=MakeLabel("90 fps",9F,FontStyle.Regular,muted);
            mid.TextAlign=ContentAlignment.TopCenter;high.TextAlign=ContentAlignment.TopRight;
            // The scale labels set their value when clicked.
            foreach (Label mark in new[]{low,mid,high}) { Label m=mark; m.Cursor=Cursors.Hand; m.Click+=delegate { if (fps.Enabled) fps.Value=m==low?30:m==mid?60:90; }; }
            // The mirror: the Clean mirror is shown as "Raw";
            // the saved value and the flags stay "clean". It has no ⓘ: it would only repeat what the two lists' help says.
            Label qualityTitle=MakeLabel("Mirror",10.5F,FontStyle.Bold,ink);
            mirrorChoice=new ComboBox {Name="mirrorChoice",DropDownStyle=ComboBoxStyle.DropDownList,FlatStyle=FlatStyle.Flat,Font=Theme.Font(10F,FontStyle.Regular),BackColor=page};
            mirrorChoice.Items.AddRange(new object[]{"Standard",LauncherVideo.CleanName});mirrorChoice.SelectedIndex=LauncherVideo.DefaultMirrorIndex;
            captureQuality=new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList,FlatStyle=FlatStyle.Flat,Font=Theme.Font(10F,FontStyle.Regular),BackColor=page};
            captureQuality.Items.AddRange(LauncherVideo.SizeNames);captureQuality.SelectedIndex=0;
            Label sizeTitle=MakeLabel("Quality",10.5F,FontStyle.Bold,ink);
            Label rendererTitle=MakeLabel("Picture drawn by",10.5F,FontStyle.Bold,ink);rendererTitle.Name="rendererTitle";
            pictureRenderer=new ComboBox {Name="pictureRenderer",DropDownStyle=ComboBoxStyle.DropDownList,FlatStyle=FlatStyle.Flat,Font=Theme.Font(10F,FontStyle.Regular),BackColor=page};
            pictureRenderer.Items.AddRange(LauncherVideo.RendererNames);pictureRenderer.SelectedIndex=0;
            Panel pictureLine=Separator();pictureLine.Dock=DockStyle.None;
            headsetScreenOff=new CheckBox {Text="Turn off headset displays",Checked=true,Font=Theme.Font(9.5F,FontStyle.Bold),ForeColor=ink,Cursor=Cursors.Hand};
            // Its ⓘ would say what the box's own help says: the box keeps only its help.
            soundStatus=MakeLabel("Sound off",9F,FontStyle.Regular,muted);soundStatus.Name="audioStatus";soundStatus.Margin=new Padding(0);
            playSound=new CheckBox {Text="Play headset sound on this PC",Name="playSoundProposal",Font=Theme.Font(9F,FontStyle.Bold)};
            Label volume=MakeLabel("Volume",9F,FontStyle.Regular,muted);
            soundVolume=new NumberSlider {Name="soundVolumeProposal",Minimum=0,Maximum=100,Value=50,AutoSize=false};
            muteSound=new CheckBox {Text="Mute",Name="muteSoundProposal",Font=Theme.Font(9F,FontStyle.Regular)};
            soundOptions=CompactButton("Sound options",false);Theme.Dropdown(soundOptions);soundOptions.Name="soundOptionsProposal";
            foreach(Control proposed in new Control[]{playSound,soundVolume,muteSound,soundOptions}) {proposed.AccessibleDescription="Plays the headset's sound on this PC. Sound is off until you turn it on. Volume and Mute change only this session; the Windows volume and other apps stay as they are.";HoverHelp.Text[HoverHelp.Key(proposed)]=proposed.AccessibleDescription;}
            playSound.AccessibleDescription="Play headset sound on this PC. Sound is off until you enable it.";HoverHelp.Text[HoverHelp.Key(playSound)]=playSound.AccessibleDescription;
            picture.Controls.AddRange(new Control[]{pictureHeading,pictureUse,viewTitle,viewPair,trackingTitle,trackingHelp,trackPair,fpsTitle,fpsValue,fps,low,mid,high,
                qualityTitle,mirrorChoice,sizeTitle,captureQuality,pictureLine,headsetScreenOff,rendererTitle,pictureRenderer,soundStatus,playSound,volume,soundVolume,muteSound,soundOptions});
            picture.Layout+=delegate {
                int width=picture.ClientSize.Width,half=width/2+Ui(6);
                pictureHeading.SetBounds(0,0,width,Ui(28));
                pictureUse.SetBounds(0,Ui(28),width,Ui(36));
                viewTitle.SetBounds(0,Ui(70),Math.Min(half-Ui(8),viewTitle.Needed),Ui(24));
                viewPair.SetBounds(0,Ui(95),half-Ui(8),Ui(51));flatView.SetBounds(0,0,half-Ui(8),Ui(26));stereoView.SetBounds(0,Ui(25),half-Ui(8),Ui(26));
                // The tracking help changes while control holds 6DoF: one mark after the title, placed by hand.
                int trackingText=Theme.TextWidth(trackingTitle,0)+Ui(10);
                trackingTitle.SetBounds(half,Ui(70),Math.Min(width-half-Ui(20),trackingText),Ui(24));
                // The title reached under the mark and cut its left edge; the mark is now in front.
                trackingHelp.PlaceRing(half+Theme.TextWidth(trackingTitle,0)+Ui(7),Ui(70),Ui(24));
                trackPair.SetBounds(half,Ui(95),width-half,Ui(51));tracking3.SetBounds(0,0,width-half,Ui(26));tracking6.SetBounds(0,Ui(25),width-half,Ui(26));
                int rate=Math.Min(Ui(286),width/2);
                fpsTitle.SetBounds(0,Ui(154),Math.Min(rate-Ui(76),fpsTitle.Needed),Ui(26));fpsValue.SetBounds(rate-Ui(75),Ui(154),Ui(75),Ui(26));fps.SetBounds(0,Ui(182),rate,Ui(22));
                low.SetBounds(0,Ui(204),rate/3,Ui(16));mid.SetBounds(rate/3,Ui(204),rate/3,Ui(16));high.SetBounds(rate*2/3,Ui(204),rate-rate*2/3,Ui(16));
                int box=rate+Ui(24),field=box+Ui(84);
                qualityTitle.SetBounds(box,Ui(154),Ui(80),Ui(26));
                mirrorChoice.SetBounds(field,Ui(154),Math.Max(0,width-field),Ui(26));
                sizeTitle.SetBounds(box,Ui(188),Ui(80),Ui(26));captureQuality.SetBounds(field,Ui(188),Math.Max(0,width-field),Ui(28));
                pictureLine.SetBounds(0,Ui(230),width,1);
                headsetScreenOff.SetBounds(0,Ui(237),Math.Min(width,Theme.TextWidth(headsetScreenOff,18)+Ui(12)),Ui(30));
                // Beside the displays box, under Mirror and Quality: this row had room, so nothing else moved.
                int renderer=box+Theme.TextWidth(rendererTitle,0)+Ui(10);
                rendererTitle.SetBounds(box,Ui(239),renderer-box,Ui(26));pictureRenderer.SetBounds(renderer,Ui(239),Math.Max(0,width-renderer),Ui(26));
                soundStatus.SetBounds(0,Ui(270),width,Ui(18));
                if(width<Ui(560)){
                    Place(playSound,0,290,206,28);
                    soundOptions.SetBounds(width-Ui(150),Ui(290),Ui(150),Ui(28));
                    Place(volume,0,320,50,28);Place(soundVolume,52,323,100,24);Place(muteSound,158,320,57,28);
                } else {
                Place(playSound,0,290,206,28);Place(volume,210,290,50,28);Place(soundVolume,262,293,100,24);Place(muteSound,368,290,57,28);soundOptions.SetBounds(Ui(429),Ui(290),Math.Max(0,width-Ui(429)),Ui(28));
                }
            };
            playSound.CheckedChanged+=delegate {RequestSoundChange();};
            soundVolume.ValueChanged+=delegate {RequestSoundChange();};
            muteSound.CheckedChanged+=delegate {RequestSoundChange();};
            soundOptions.Click+=delegate {OpenSoundOptions();};
            flatView.CheckedChanged+=delegate {RefreshSoundUi();};
            // Section 1 choices stay from one start of the Manager to the next.
            LoadSection1Choices();
            foreach (RadioButton choice in new[]{flatView,stereoView,tracking3,tracking6}) choice.CheckedChanged+=delegate {SaveSection1Choices();};
            fps.ValueChanged+=delegate {SaveSection1Choices();};
            captureQuality.SelectedIndexChanged+=delegate {SaveSection1Choices();};
            mirrorChoice.SelectedIndexChanged+=delegate {SaveSection1Choices();};
            pictureRenderer.SelectedIndexChanged+=delegate {SaveSection1Choices();};
            mirrorChoice.SelectionChangeCommitted+=delegate {MirrorChosenByPerson();};
            headsetScreenOff.CheckedChanged+=delegate {SaveSection1Choices();};
            playSound.CheckedChanged+=delegate {SaveSection1Choices();};
            soundVolume.ValueChanged+=delegate {SaveSection1Choices();};
            muteSound.CheckedChanged+=delegate {SaveSection1Choices();};

            Panel leftActions=Block();options.Controls.Add(leftActions,0,2);
            start=CompactButton("Start mirroring",true);start.Click+=delegate {StartMirroring();};
            renderSettings=CompactButton("Headset settings",false);
            managerButton=CompactButton("Manager",false);managerButton.Name="managerMenuButton";Theme.Dropdown(managerButton);
            leftActions.Controls.AddRange(new Control[]{renderSettings,managerButton});
            leftActions.Layout+=delegate {
                int width=leftActions.ClientSize.Width,half=(width-Ui(10))/2;
                renderSettings.SetBounds(0,Ui(6),half,Ui(34));managerButton.SetBounds(half+Ui(10),Ui(6),width-half-Ui(10),Ui(34));
            };

            TableLayoutPanel side=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=3,Margin=new Padding(6,0,0,0)};
            side.RowStyles.Add(new RowStyle(SizeType.Absolute,194));side.RowStyles.Add(new RowStyle(SizeType.Absolute,78));side.RowStyles.Add(new RowStyle(SizeType.Percent,100));main.Controls.Add(side,1,0);
            Panel controlCard=Card();controlCard.Name="seeOrControlCard";controlCard.Margin=new Padding(0,0,0,8);controlCard.Padding=new Padding(16,8,16,6);
            side.Controls.Add(controlCard,0,0);
            Panel control=Block();controlCard.Controls.Add(control);
            Label controlHeading=Theme.Heading(Theme.Glyph.Eye,"See or control the headset");controlHeading.Dock=DockStyle.None;
            // The ⓘ of these two lines would only say what Start mirroring and the two mode buttons say when the mouse rests.
            Label mirrorTitle=MakeLabel("Mirror · view only",10F,FontStyle.Bold,ink);
            mirrorTitle.Name="mirrorTitle";
            Label mirrorNote=MakeLabel("The headset's view in a window on this PC.",9F,FontStyle.Regular,muted);mirrorNote.Name="mirrorNote";
            Panel controlLine=Separator();controlLine.Dock=DockStyle.None;
            Label controlTitle=Theme.Heading(Theme.Glyph.Mouse,"Control with this PC's mouse and keyboard",10.5F);controlTitle.Name="controlTitle";controlTitle.Dock=DockStyle.None;
            Label controlHelp=Theme.Emphasis("Emulates virtual controllers (and gamepad) ","inside the headset",", for the headset's own apps.");
            controlHelp.Name="section2Subtitle";
            cursorControl=CompactButton(ControlSwitch.Caption(null,"cursor"),false);cursorControl.Name="cursorControl";cursorControl.Click+=delegate {PressControl("cursor");};
            mouseControl=CompactButton(ControlSwitch.Caption(null,"controllers"),false);mouseControl.Name="mouseControl";mouseControl.Click+=delegate {PressControl("controllers");};
            sandboxControl.Font=Theme.Font(9.5F,FontStyle.Regular);sandboxControl.AutoSize=false;sandboxControl.Margin=new Padding(0);
            control.Controls.AddRange(new Control[]{controlHeading,mirrorTitle,mirrorNote,start,controlLine,controlTitle,controlHelp,cursorControl,mouseControl,sandboxControl});
            control.Layout+=delegate {
                int width=control.ClientSize.Width,button=Ui(196);
                controlHeading.SetBounds(0,0,width,Ui(28));
                mirrorTitle.SetBounds(0,Ui(28),width-button-Ui(10),Ui(20));
                mirrorNote.SetBounds(0,Ui(47),width-button-Ui(10),Ui(18));
                start.SetBounds(width-button,Ui(30),button,Ui(34));
                controlLine.SetBounds(0,Ui(69),width,1);
                controlTitle.SetBounds(0,Ui(73),width,Ui(24));
                controlHelp.SetBounds(0,Ui(97),width,Ui(18));
                bool stack = compactHeader;
                int half = stack ? width : (width - Ui(8)) / 2;
                cursorControl.SetBounds(0,Ui(116),half,Ui(32));
                mouseControl.SetBounds(stack ? 0 : half+Ui(8),Ui(stack ? 152 : 116),stack ? width : width-half-Ui(8),Ui(32));
                sandboxControl.SetBounds(0,Ui(stack ? 186 : 150),width,Ui(22));
            };
            Panel directCard=Card();directCard.Name="pcvrCard";directCard.Margin=new Padding(0,0,0,8);directCard.Padding=new Padding(16,6,16,1);side.Controls.Add(directCard,0,1);
            Panel direct=Block();directCard.Controls.Add(direct);
            Label directHeading=Theme.Heading(Theme.Glyph.Headset,"PC VR games on this PC");directHeading.Dock=DockStyle.None;
            // Two sentences, one per line, under the heading and its button.
            Label directHelp=Theme.Emphasis("Open and control PC VR games directly, through SteamVR or Virtual Desktop.\nEmulates virtual controllers ","outside the headset",".");
            directHelp.Name="pcvrNote";
            pcvr=CompactButton("PC VR Direct",false);pcvr.Click+=async delegate {await OpenPcvrAsync();};
            direct.Controls.AddRange(new Control[]{directHeading,directHelp,pcvr});
            direct.Layout+=delegate {
                int width=direct.ClientSize.Width,button=Ui(196);
                directHeading.SetBounds(0,0,width-button-Ui(10),Ui(28));
                pcvr.SetBounds(width-button,0,button,Ui(30));
                directHelp.SetBounds(0,Ui(29),width,Math.Max(Ui(31),directHelp.Font.Height*2));
            };
            androidControl=new Button();
            appCatalog=new AppCatalogPanel(appFolder,
                delegate {return Section4LiveRun(mouseSession, stopRequested, mouseRun);},
                delegate {return Section4Blocked(closing, recenterBusy, pairBusy, powerReapplyBusy, pcDialog!=null, RecoveryBlocked, session!=null, mouseSession, stopRequested);},
                delegate(Dictionary<string,object> result) {if(session==null)StartMouseSession("controllers");},
                delegate {return usbPreferred;},
                delegate {PressControl("controllers");},
                delegate {return session!=null && mouseSession && mouseWindowReady && !stopRequested && reportedControl=="controllers";});
            appCatalog.Name="section4";appCatalog.Margin=new Padding(0);side.Controls.Add(appCatalog,0,2);
            appCatalog.AllowLaunch=LeftoverAllowsStart;
            appCatalog.RefreshHeadsetQuestion=RefreshBattery;
            appCatalog.ControlWindowOpen=delegate {return session!=null && mouseSession && mouseWindowReady && !stopRequested;};

            renderSettings.Click+=async delegate {
                if (session != null) { await RecenterViewAsync(); return; }
                OpenHeadsetSettings(0);
            };

            // The popup scales its own font as it crosses monitors, independently of this form.
            managerMenu=new ContextMenuStrip {Font=Theme.Font(10F,FontStyle.Regular)};Theme.Menu(managerMenu);
            companionMenuItem=new ToolStripMenuItem(CompanionDialog.Title);companionMenuItem.Click+=delegate {OpenCompanion();};
            windowsMenuItem=new ToolStripMenuItem("Window placement");windowsMenuItem.Click+=delegate {OpenWindowPlacement();};
            ToolStripMenuItem hubMenuItem=new ToolStripMenuItem("Headset app");hubMenuItem.Click+=delegate {OpenHubApp();};
            ToolStripMenuItem tracesMenuItem=new ToolStripMenuItem(PcTraces.MenuText);tracesMenuItem.Click+=delegate {OpenPcTraces();};
            ToolStripMenuItem logsMenuItem=new ToolStripMenuItem(SupportLog.MenuText);logsMenuItem.Click+=async delegate {await SupportLog.SaveAsync(this,appFolder,logsMenuItem);};
            ToolStripMenuItem exitManager = new ToolStripMenuItem("Exit Manager");
            exitManager.Click += delegate { Close(); };
            managerMenu.Items.AddRange(new ToolStripItem[]{companionMenuItem,hubMenuItem,windowsMenuItem,Language.Menu(this,appFolder),new ToolStripSeparator(),logsMenuItem,tracesMenuItem,exitManager});
            managerButton.Click+=delegate {if(closing)return;SetActive(session!=null);managerMenu.Show(managerButton,new Point(0,managerButton.Height));};

            TableLayoutPanel footer=new TableLayoutPanel {Name="footer",Dock=DockStyle.Fill,ColumnCount=4,RowCount=1,Margin=new Padding(0,8,0,0)};
            // Keep the same total width, including when Ctrl+Alt+F10 is in use.
            int[] actionWidths = {136,206,364};
            footer.RowStyles.Add(new RowStyle(SizeType.Percent,100));footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));foreach(int width in actionWidths) footer.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,width));
            Panel state=Block();footer.Controls.Add(state,0,0);
            status=MakeLabel("Ready to start",10.5F,FontStyle.Bold,ink);status.Name="sessionStatus";
            detail=MakeLabel("The headset stays awake during the session.",9F,FontStyle.Regular,muted);detail.Name="sessionDetail";
            // A line cut with an ellipsis opens in full, copyable, with a click.
            foreach (Label line in new Label[] { status, detail }) {
                Label shown = line;
                EventHandler mark = delegate { bool cut = Truncated(shown); shown.Cursor = cut ? Cursors.Hand : Cursors.Default; HoverHelp.Set(shown, cut ? "Click to see the whole message, which you can copy." : ""); };
                shown.TextChanged += mark; shown.Resize += mark;
                shown.Click += delegate { if (Truncated(status) || Truncated(detail)) SessionWarning.Display(this, status.Text, status.Text + Environment.NewLine + detail.Text, logPath); };
            }
            state.Controls.AddRange(new Control[]{status,detail});state.Layout+=delegate {status.SetBounds(0,0,state.ClientSize.Width-Ui(8),Ui(22));detail.SetBounds(0,Ui(22),state.ClientSize.Width-Ui(8),Ui(24));};
            stop=CompactButton("Stop session",false);stop.Enabled=false;stop.Click+=delegate {RequestStop("Stop session button");};
            resetControl=CompactButton("Take back headset control (Ctrl+Alt+F10)",false);Theme.Button(resetControl,Theme.Kind.Danger);resetControl.Click+=delegate {RequestHumanReset();};
            Button sos=CompactButton("SOS · recovery controls",false);sos.Click+=delegate {
                if(recoveryPanel!=null && !recoveryPanel.IsDisposed){recoveryPanel.Activate();return;}
                recoveryPanel=new RecoveryPanel(appFolder,delegate {return session==null ? null : stopPath;},delegate {return mouseSession ? mouseRun : null;},delegate {return usbPreferred;});PlaceOver(recoveryPanel);recoveryPanel.Show(this);
            };
            foreach(Button button in new Button[]{stop,sos,resetControl}) {button.Dock=DockStyle.Top;button.Height=38;button.Margin=new Padding(8,4,0,4);}
            footer.Controls.Add(stop,1,0);footer.Controls.Add(sos,2,0);footer.Controls.Add(resetControl,3,0);layout.Controls.Add(footer,0,2);
            // Below the width of both cards, keep the same controls and tab order.
            // Reflow whole groups so the user only needs to scroll down the page.
            fitPage = delegate(Size page, int available) {
                bool narrow = page.Width > available;
                if (!narrow && !compactHeader) return page;
                compactHeader = narrow;
                layout.SuspendLayout();
                main.SuspendLayout();
                footer.SuspendLayout();
                main.RowCount = narrow ? 2 : 1;
                main.ColumnCount = narrow ? 1 : 2;
                main.ColumnStyles.Clear();
                main.RowStyles.Clear();
                main.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, narrow ? 100 : 50));
                if (!narrow) main.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50));
                main.RowStyles.Add(new RowStyle(SizeType.Percent, narrow ? 50 : 100));
                if (narrow) main.RowStyles.Add(new RowStyle(SizeType.Percent, 50));
                main.SetCellPosition(side, narrow ? new TableLayoutPanelCellPosition(0, 1) : new TableLayoutPanelCellPosition(1, 0));
                options.Margin = narrow ? Padding.Empty : new Padding(0, 0, Ui(6), 0);
                side.Margin = narrow ? new Padding(0, Ui(8), 0, 0) : new Padding(Ui(6), 0, 0, 0);
                side.RowStyles[0].Height = Ui(narrow ? 230 : 194);
                layout.RowStyles[0].Height = Ui(narrow ? 124 : 52);
                layout.RowStyles[2].Height = Ui(narrow ? 144 : 54);
                footer.ColumnStyles.Clear();
                footer.RowStyles.Clear();
                footer.ColumnCount = narrow ? 2 : 4;
                footer.RowCount = narrow ? 3 : 1;
                footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, narrow ? 40 : 100));
                if (narrow) footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 60));
                else foreach (int width in actionWidths) footer.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, Ui(width)));
                for(int row=0; row<footer.RowCount; row++) footer.RowStyles.Add(new RowStyle(SizeType.Percent, 100F/footer.RowCount));
                footer.SetColumnSpan(state, narrow ? 2 : 1);
                footer.SetColumnSpan(resetControl, narrow ? 2 : 1);
                footer.SetCellPosition(stop, new TableLayoutPanelCellPosition(narrow ? 0 : 1, narrow ? 1 : 0));
                footer.SetCellPosition(sos, new TableLayoutPanelCellPosition(narrow ? 1 : 2, narrow ? 1 : 0));
                footer.SetCellPosition(resetControl, new TableLayoutPanelCellPosition(narrow ? 0 : 3, narrow ? 2 : 0));
                footer.ResumeLayout(true);
                main.ResumeLayout(true);
                layout.ResumeLayout(true);
                headerLayout();
                return narrow ? new Size(Ui(548), Ui(1432)) : page;
            };
            ArrangeChildren(this);
            AcceptButton=start;AccessibleName="Unofficial PFDMR Manager — headset mirroring";
        }

        private static void ArrangeChildren(Control parent)
        {
            parent.PerformLayout();
            foreach(Control child in parent.Controls)ArrangeChildren(child);
        }

        private void Place(Control control,int x,int y,int width,int height)
        {
            control.SetBounds(Ui(x),Ui(y),Ui(width),Ui(height));
        }

        private Button CompactButton(string text,bool primary)
        {
            Button button=MakeButton(text,primary);button.Font=Theme.Font(10F,FontStyle.Bold);return button;
        }

        private Panel Separator()
        {
            Panel line=new Panel {Dock=DockStyle.Fill,Margin=new Padding(0,4,0,5),BackColor=Theme.Line};return line;
        }

        // A plain area inside a card: it only groups a few controls placed by hand.
        private static Panel Block()
        {
            return new Panel { Dock = DockStyle.Fill, Margin = new Padding(0), Padding = new Padding(0), BackColor = Color.Transparent };
        }

        // One or two lines of grey explanation under a heading or a button.
        private Label Note(string text)
        {
            Label label = MakeLabel(text, 9F, FontStyle.Regular, muted);
            label.Dock = DockStyle.Fill;
            label.Margin = new Padding(1, 3, 0, 0);
            return label;
        }

        private void Span(Control control, int row)
        {
            options.Controls.Add(control, 0, row);
            options.SetColumnSpan(control, 2);
        }

        private Panel Card()
        {
            Panel card = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Surface, Margin = new Padding(0, 0, 0, 14), Padding = new Padding(0) };
            Theme.Card(card);
            return card;
        }

        private int Ui(int pixels)
        {
            return (int)Math.Round(pixels * Theme.Scale(this));
        }

        private static bool Truncated(Label label)
        {
            return !String.IsNullOrEmpty(label.Text) && TextRenderer.MeasureText(label.Text, label.Font).Width > label.ClientSize.Width;
        }

        private Label MakeLabel(string text, float size, FontStyle style, Color color)
        {
            return new Label { Text = text, Font = Theme.Font(size, style), ForeColor = color, BackColor = Color.Transparent, AutoEllipsis = true };
        }

        private RadioButton MakeRadio(string text, int x, int y, bool selected)
        {
            return new RadioButton { Text = text, Location = new Point(x, y), Size = new Size(355, 30), Checked = selected, ForeColor = ink, Font = Theme.Font(10.5F, FontStyle.Regular), Cursor = Cursors.Hand };
        }

        private Button MakeButton(string text, bool primary)
        {
            Button button = new Button { Text = text, FlatStyle = FlatStyle.Flat, BackColor = primary ? teal : Theme.Ink, ForeColor = primary ? Theme.OnAccent : ink, Font = Theme.Font(10.5F, FontStyle.Bold), Cursor = Cursors.Hand, UseVisualStyleBackColor = false };
            button.FlatAppearance.BorderSize = primary ? 0 : 1;
            button.FlatAppearance.BorderColor = Theme.Line;
            button.FlatAppearance.MouseOverBackColor = primary ? Theme.Hover : Theme.Hover;
            Theme.Button(button, primary ? Theme.Kind.Primary : Theme.Kind.Secondary);
            return button;
        }

        internal static string Quote(string value)
        {
            // Windows command line quoting, including a possible trailing backslash.
            StringBuilder output = new StringBuilder("\"");
            int slashes = 0;
            foreach (char c in value)
            {
                if (c == '\\') { slashes++; continue; }
                if (c == '"') { output.Append('\\', slashes * 2 + 1); output.Append(c); slashes = 0; continue; }
                output.Append('\\', slashes); slashes = 0; output.Append(c);
            }
            output.Append('\\', slashes * 2); output.Append('"');
            return output.ToString();
        }

        private string Section1Path { get { return Path.Combine(stateFolder, "launcher-section1.json"); } }
        private bool section1Loading;

        private void LoadSection1Choices()
        {
            if (!File.Exists(Section1Path)) return;
            section1Loading = true;
            try
            {
                Dictionary<string, object> saved = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(Section1Path, Encoding.UTF8));
                object value;
                if (saved.TryGetValue("stereo", out value) && value is bool) { stereoView.Checked = (bool)value; flatView.Checked = !(bool)value; }
                if (saved.TryGetValue("six_dof", out value) && value is bool) { tracking6.Checked = (bool)value; tracking3.Checked = !(bool)value; }
                if (saved.TryGetValue("fps", out value) && value != null) fps.Value = Math.Max(fps.Minimum, Math.Min(fps.Maximum, Convert.ToInt32(value, System.Globalization.CultureInfo.InvariantCulture)));
                if (saved.TryGetValue("quality", out value) && value != null) { int index = Convert.ToInt32(value, System.Globalization.CultureInfo.InvariantCulture); if (index >= 0 && index < captureQuality.Items.Count) captureQuality.SelectedIndex = index; }
                if (saved.TryGetValue("mirror_chosen", out value) && value is bool) mirrorChosen = (bool)value;
                if (saved.TryGetValue("mirror", out value) && value is string) mirrorChoice.SelectedIndex = LauncherVideo.MirrorIndexFromSaved((string)value, mirrorChosen);
                if (saved.TryGetValue("picture_renderer", out value)) pictureRenderer.SelectedIndex = (value as string) == "gpu" ? 1 : 0;
                if (saved.TryGetValue("panels_off", out value) && value is bool) headsetScreenOff.Checked = (bool)value;
                if (saved.TryGetValue("play_sound", out value) && value is bool) playSound.Checked = (bool)value;
                if (saved.TryGetValue("volume", out value) && value != null) soundVolume.Value = Math.Max(soundVolume.Minimum, Math.Min(soundVolume.Maximum, Convert.ToInt32(value, System.Globalization.CultureInfo.InvariantCulture)));
                if (saved.TryGetValue("mute", out value) && value is bool) muteSound.Checked = (bool)value;
                string word = saved.TryGetValue("connection", out value) ? value as string : null;
                if (word == "USB" || word == "WiFi") connection.SelectedIndex = word == "USB" ? 0 : 1;
                word = saved.TryGetValue("sound_preset", out value) ? value as string : null;
                if (Array.IndexOf(new string[] { "raw-50", "aac-200", "opus-200", "opus-150" }, word) >= 0) soundPreset = word;
                if (saved.TryGetValue("sound_duplicate", out value) && value is bool) soundDuplicate = (bool)value;
            }
            catch (Exception) { }
            finally { section1Loading = false; }
        }

        // Only the person changing the list marks the mirror as chosen; a change of fps or quality, or the Ultra eco switch, does not.
        private void MirrorChosenByPerson() { mirrorChosen = true; SaveSection1Choices(); }

        // The setup guide's picture test runs over Wi-Fi whatever the person chose: their choice is the one kept.
        private int? connectionDuringTest;

        private void SaveSection1Choices()
        {
            if (section1Loading || stateFolder == null) return;
            try
            {
                Directory.CreateDirectory(stateFolder);
                Dictionary<string, object> choices = new Dictionary<string, object> {
                    {"stereo", stereoView.Checked}, {"six_dof", trackingHeld ? trackingChoice : tracking6.Checked}, {"fps", fps.Value},
                    {"quality", captureQuality.SelectedIndex}, {"mirror", mirrorChoice.SelectedIndex == 1 ? "clean" : "standard"}, {"mirror_chosen", mirrorChosen}, {"panels_off", headsetScreenOff.Checked},
                    {"play_sound", playSound.Checked}, {"volume", soundVolume.Value}, {"mute", muteSound.Checked},
                    {"connection", (connectionDuringTest ?? connection.SelectedIndex) == 0 ? "USB" : "WiFi"},
                    {"sound_preset", soundPreset}, {"sound_duplicate", soundDuplicate} };
                if (pictureRenderer.SelectedIndex == 1) choices["picture_renderer"] = "gpu";
                File.WriteAllText(Section1Path, new JavaScriptSerializer().Serialize(choices), new UTF8Encoding(false));
            }
            catch (Exception) { }
        }

        // Control always runs in 6DoF: the simulated controllers are tracked only there. Section 1 shows it and gets its choice back at the end.
        private void HoldTracking(bool hold)
        {
            if (hold == trackingHeld) return;
            trackingHeld = hold;
            // The person's choice stays shown (switching it to 6DoF looked as if it was not kept).
            if (hold) { trackingChoice = tracking6.Checked; }
            else { tracking6.Checked = trackingChoice; tracking3.Checked = !trackingChoice; }
            tracking3.Enabled = tracking6.Enabled = !hold;
            trackingHelp.Help = hold ? "Held in 6DoF while control is on: the simulated controllers are tracked only in 6DoF. Your choice returns when the session ends." : TrackingHelpText;
        }

        private readonly CheckBox sandboxControl = new CheckBox { Name = "sandboxControl", Text = "Open control in Windows Sandbox (experimental)", AutoSize = true };
        private volatile string sandboxFailure;
        // True while the session that is running was started with "Open control in Windows Sandbox".
        private bool sessionInSandbox;

        // "Start mirroring" opens the same 2D/3D control window with control off.
        // While the control window runs with control on, the same button switches control off and the picture stays.
        internal static string Section4LiveRun(bool mouseSession, bool stopRequested, string mouseRun)
        {
            return mouseSession && !stopRequested ? mouseRun : null;
        }

        internal static bool Section4Blocked(bool closing, bool recenterBusy, bool pairBusy, bool powerReapplyBusy,
            bool pcDialogOpen, bool recoveryBlocked, bool sessionActive, bool mouseSession, bool stopRequested)
        {
            return closing || recenterBusy || pairBusy || powerReapplyBusy || pcDialogOpen || recoveryBlocked
                || (sessionActive && (!mouseSession || stopRequested));
        }

        private void StartMirroring()
        {
            if (session != null) { if (MouseSwitchable() && reportedControl != "view") SendControlCommand("view"); return; }
            if (MirrorInControlWindow) {
                // Cold mirroring stays local. Its later control switches use that
                // same local window; an existing Sandbox session never migrates.
                sandboxControl.Checked = false;
                StartMouseSession("view");
            } else StartSession();
        }

        // "Cursor mode" / "Motion controllers mode": start the control window in that mode, or switch the running one.
        private void PressControl(string mode)
        {
            if (pcDialog != null && !pcDialog.IsDisposed) { SwitchFromPcvr(mode); return; }
            if (session == null) { StartMouseSession(mode); return; }
            // While the session stops, a press that means «use this mode» is kept for afterwards; «turn off» needs nothing more.
            if (stopRequested) { if (reportedControl != mode) { startAfterStop = mode; pcvrAfterStop = false; } return; }
            if (MouseSwitchable()) SendControlCommand(ControlSwitch.Target(reportedControl, mode));
        }

        internal const string SwitchFromPcvrQuestion = "This disconnects PC VR. SteamVR and the game close on this PC, and anything not saved in the game is lost.\n\nSwitch now?";

        private void SwitchFromPcvr(string mode)
        {
            if (pcvrSwitchMode != null || closing) return;
            string label = mode == "cursor" ? "Cursor mode" : "Motion controllers mode";
            bool loses = pcDialog.IsLinkRunning || pcDialog.HasGameMirrorOperation;
            if (loses && !Theme.ConfirmPcVrExit(this, "Switch to " + label, SwitchFromPcvrQuestion)) return;
            if (pcDialog == null || pcDialog.IsDisposed) { if (session == null) StartMouseSession(mode); return; }
            pcvrSwitchMode = mode;
            AppendLog("Switching from PC VR Direct to " + label + ".", false);
            status.Text = (loses ? "Disconnecting PC VR, then starting " : "Closing PC VR Direct, then starting ") + label + "…";
            SetActive(session != null);
            // The same path as closing the window: Disconnect, wait for the connection to end, then FinishPcvrWindow.
            pcDialog.Close();
        }

        private bool MouseSwitchable()
        {
            return session != null && mouseSession && mouseWindowReady && controlSwitchable && !controlSwitching && pendingControlSequence == 0 &&
                !stopRequested && !closing && !recenterBusy && pendingAudioSequence==0 && !soundBusy && reportedControl != null;
        }

        // One command file in the run folder, read by the window's tick; the window acknowledges it in status.json.
        private void SendControlCommand(string target)
        {
            int sequence = controlSequence + 1;
            string path = Path.Combine(mouseRun, "control-command.json");
            string next = path + ".next";
            try {
                File.WriteAllText(next, new JavaScriptSerializer().Serialize(new { sequence = sequence, control = target, utc = DateTime.UtcNow.ToString("o") }), new UTF8Encoding(false));
                for (int attempt = 0; ; attempt++) {
                    try { if (File.Exists(path)) File.Replace(next, path, null); else File.Move(next, path); break; }
                    catch (IOException) { if (attempt >= 5) throw; Thread.Sleep(30); }
                }
                controlSequence = pendingControlSequence = sequence;
                controlError = null;
                AppendLog("Control command " + sequence + ": " + target, false);
                SetActive(true);
            } catch (Exception ex) {
                AppendLog("Control command not sent: " + ex.Message, true);
                ShowFailure("Could not send the control switch to the control window.\n\n" + ex.Message);
            }
        }

        private void RequestSoundChange()
        {
            if(soundSyncing)return;
            soundDirty=true;soundError=null;
            if(session!=null && mouseSession && mouseWindowReady && !stopRequested && pendingAudioSequence==0 && !soundBusy)SendSoundCommand();
            RefreshSoundUi();
        }

        private void SendSoundCommand()
        {
            if(!soundDirty || !mouseSession || !mouseWindowReady || stopRequested || closing || pendingAudioSequence!=0 || soundBusy)return;
            int sequence=audioSequence+1;
            string path=Path.Combine(mouseRun,"audio-command.json"),next=path+".next";
            try {
                var request=new {sequence=sequence,enabled=playSound.Checked,preset=soundPreset,duplicate=soundDuplicate,volume=soundVolume.Value/100.0,mute=muteSound.Checked};
                File.WriteAllText(next,new JavaScriptSerializer().Serialize(request),new UTF8Encoding(false));
                if(File.Exists(path))File.Replace(next,path,null);else File.Move(next,path);
                audioSequence=pendingAudioSequence=sequence;soundDirty=false;
            } catch(Exception error) {soundDirty=false;soundError="Sound command was not sent: "+error.Message;}
        }

        private void ReadSoundStatus(Dictionary<string,object> info)
        {
            object value;int sequence=0;string result=null,error=null;
            if(info.TryGetValue("audio_command_sequence",out value) && value!=null)sequence=Convert.ToInt32(value);
            if(info.TryGetValue("audio_command_result",out value))result=Convert.ToString(value);
            if(info.TryGetValue("audio_command_error",out value))error=Convert.ToString(value);
            Dictionary<string,object> audio=info.TryGetValue("audio",out value) ? value as Dictionary<string,object> : null;
            if(audio!=null) {
                soundActual=Convert.ToBoolean(audio["enabled"]);soundBusy=Convert.ToBoolean(audio["busy"]);
                soundReceiving=audio.TryGetValue("receiving",out value) && Convert.ToBoolean(value);
                if(pendingAudioSequence!=0 && sequence>=pendingAudioSequence && result!="pending") {
                    pendingAudioSequence=0;soundError=result=="done" ? null : error;
                    if(!soundDirty) {
                        soundSyncing=true;
                        try {playSound.Checked=soundActual;}finally {soundSyncing=false;}
                    }
                }
                if(pendingAudioSequence==0 && !soundDirty && Convert.ToString(info["phase"])=="window_ready") {
                    soundSyncing=true;try {playSound.Checked=soundActual;}finally {soundSyncing=false;}
                }
            }
            if(soundDirty && pendingAudioSequence==0 && !soundBusy)SendSoundCommand();
            RefreshSoundUi();
        }

        private void RefreshSoundUi()
        {
            if(playSound==null)return;
            if(session==null){soundBusy=soundActual=soundReceiving=false;pendingAudioSequence=0;}
            bool compatible=session==null ? (MirrorInControlWindow || flatView.Checked) : mouseSession;
            bool editable=compatible && !closing && !stopRequested && !pairBusy && !recenterBusy && settingsDialog==null && pcDialog==null && !RecoveryBlocked;
            playSound.Enabled=editable;
            soundVolume.Enabled=muteSound.Enabled=editable && playSound.Checked;
            soundOptions.Enabled=editable && !playSound.Checked && !soundActual && pendingAudioSequence==0 && !soundBusy;
            if(!compatible && session==null && playSound.Checked) {
                soundSyncing=true;try {playSound.Checked=false;}finally {soundSyncing=false;}
                soundDirty=false;
            }
            soundStatus.Text=soundError ?? (!compatible ? "Sound is available with 2D mirroring or headset control." :
                pendingAudioSequence!=0 || soundBusy ? "Changing sound…" :
                session!=null ? (soundActual ? (soundReceiving ? "Receiving headset audio" : "Waiting for headset audio…") : "Sound off") :
                playSound.Checked ? "Sound will start with the session" : "Sound off");
            soundStatus.AccessibleDescription=soundStatus.Text;
        }

        private void OpenSoundOptions()
        {
            if(!soundOptions.Enabled)return;
            using(AudioOptionsDialog dialog=new AudioOptionsDialog(soundPreset,soundDuplicate)) {
                if(dialog.ShowDialog(this)!=DialogResult.OK)return;
                soundPreset=dialog.Preset;soundDuplicate=dialog.Duplicate;soundDirty=true;SaveSection1Choices();
            }
            RefreshSoundUi();
        }

        private bool PanelsGuardMayRun()
        {
            bool settingsMutating = settingsDialog != null && settingsDialog.IsHeadsetMutating;
            return !testInput && !removalQuiet && session == null && pcDialog == null && !settingsMutating && firstUseDialog == null && !pairBusy && !powerReapplyBusy && !trackingFixBusy && !closing;
        }

        private void SyncPanelsOffGuard()
        {
            if (PanelsGuardMayRun()) panelsOffGuard.Update(appFolder, usbPreferred);
            else panelsOffGuard.RequestStop();
        }

        internal static List<string> MissingVideoComponents(string portableRoot)
        {
            return PortableRuntime.MissingFirstUse(portableRoot).FindAll(delegate(string name) { return name == "av" || name == "ffmpeg"; });
        }

        // PyAV decodes the mirror picture and records video. The offline package does not carry it (nor FFmpeg): when it is not
        // here, say so, and offer to download it now, the way first use does. Returns false when the session must not start.
        private bool EnsureVideoComponents()
        {
            if (testInput) return true;
            string portableRoot = PortableRuntime.Root(appFolder);
            if (RuntimePaths.VerifiedPrivatePython(portableRoot) == null) return true;
            var absent = MissingVideoComponents(portableRoot);
            // No PyAV: no picture, so the session cannot start without it. No FFmpeg only: asked once, and a "No" is kept until the Manager closes.
            bool needed = absent.IndexOf("av") >= 0;
            if (absent.Count == 0 || (!needed && videoOfferDeclined)) return true;
            DialogResult answer = MessageBox.Show(this, "Some video components are missing.\n\n" +
                PortableSetupDialog.DownloadOffer(PortableSetupDialog.Tools(portableRoot)),
                "PFDM Manager", MessageBoxButtons.YesNo, MessageBoxIcon.Information);
            if (answer != DialogResult.Yes) {
                videoOfferDeclined = true;
                if (needed) status.Text = "Not started: the video decoder is not on this PC yet.";
                return !needed;
            }
            using (PortableSetupDialog preparation = new PortableSetupDialog(portableRoot)) if (preparation.ShowDialog(this) != DialogResult.OK) return !needed;
            return MissingVideoComponents(portableRoot).IndexOf("av") < 0;
        }
        private bool videoOfferDeclined;

        private void StartMouseSession(string mode)
        {
            // The PC VR window is open: idle allows normal mirroring; an active Steam Link or Virtual Desktop connection
            // allows a view-only Clean guest mirror; control modes wait until the PC VR window closes.
            bool guestPcvr = false;
            string hostRunFolder = null, hostStopFile = null, hostBackendName = null;
            if (pcDialog != null && session == null)
            {
                bool linked = pcDialog.IsLinkConnected;
                string why = mode == "view"
                    ? PcvrCoexistence.MirrorStartReason(true, pcDialog.HasPendingOperation, linked, pcDialog.IsLinkRunning, pcDialog.IsLinkStopping)
                    : PcvrCoexistence.OtherModesReason;
                if (why != null) { status.Text = why; return; }
                guestPcvr = mode == "view" && PcvrCoexistence.UseGuestMirror(true, linked);
                if (guestPcvr)
                {
                    hostRunFolder = pcDialog.ConnectionRunFolder;
                    hostStopFile = pcDialog.ConnectionStopFile;
                    hostBackendName = pcDialog.ConnectionBackendName;
                    if (String.IsNullOrEmpty(hostRunFolder)) { status.Text = PcvrCoexistence.ConnectingReason; return; }
                }
            }
            if (session != null || closing || recenterBusy || pairBusy || RecoveryBlocked || powerReapplyBusy) return;
            if (!LeftoverAllowsStart(delegate { StartMouseSession(mode); })) return;
            if (!EnsureVideoComponents()) return;
            bool isolated = !guestPcvr && sandboxControl.Checked;
            string root = Path.GetFullPath(Path.Combine(appFolder, isolated ? @"StandaloneControl\sandbox_control.py" : @"StandaloneControl\unified_mouse.py"));
            string python = RuntimePaths.PythonExecutable;
            bool launched = false;
            try {
                string id = Guid.NewGuid().ToString("N");
                sandboxFailure = null; sessionInSandbox = isolated;
                mouseRun = Path.Combine(appFolder, "Mouse", "runs", id);
                stopPath = Path.Combine(stateFolder, "mouse-stop-" + id);
                logPath = Path.Combine(stateFolder, "mouse-" + id + ".log");
                mouseStartMode = mode; reportedControl = mode == "view" ? "view" : null; mouseWindowReady = false;
                // Connection: USB keeps the picture and the control on the cable. The Sandbox client has no cable.
                mouseSessionUsb = !isolated && connection.SelectedIndex == 0;
                controlSwitching = controlSwitchable = false; controlSequence = pendingControlSequence = 0; controlError = null;
                reportedDisplaysSeq = 0;
                audioSequence=pendingAudioSequence=0;soundBusy=soundActual=false;soundError=null;soundDirty=isolated && playSound.Checked;
                int launcherPid = 0;
                string parentFlag = "";
                if (!isolated && mode == "view")
                    using (Process launcher = Process.GetCurrentProcess()) { launcherPid = launcher.Id; parentFlag = " --launcher-parent " + launcherPid; }
                string processArgs = guestPcvr
                    ? PcvrCoexistence.BuildGuestMirrorArguments(root, id, stopPath, launcherPid, hostRunFolder, hostStopFile, testInput, mouseSessionUsb, fps.Value, captureQuality.SelectedIndex, stereoView.Checked)
                    : "-B " + Quote(root) + " --execute --live --mode " + mode + " --session " + id + " --stop-file " + Quote(stopPath)+parentFlag+(testInput && !isolated?" --test-input":"")+(mouseSessionUsb?" --connection usb":"")
                        // Section 1 applies to the control window too: frame rate, capture quality, headset displays off and,
                        // while control is off, the tracking choice (control itself always runs in 6DoF).
                        + " --max-fps " + fps.Value + " --max-size " + LauncherVideo.SizeArgument(captureQuality.SelectedIndex) + (headsetScreenOff.Checked ? " --panels-off" : "")
                        + " --tracking " + (tracking6.Checked ? "6dof" : "3dof") + AdvancedSettings.SessionFlags(appFolder) + LauncherVideo.Flags(stereoView.Checked) + LauncherVideo.MirrorFlag(mirrorChoice.SelectedIndex == 1 || ExtremeSavings.MirrorOn(stateFolder)) + (isolated ? "" : LauncherVideo.RendererFlags(pictureRenderer.SelectedIndex == 1)) + (isolated ? "" : LauncherAudio.Flags(playSound.Checked,soundPreset,soundDuplicate,soundVolume.Value,muteSound.Checked));
                Process process = new Process { EnableRaisingEvents = true, StartInfo = new ProcessStartInfo {
                    FileName = python, Arguments = processArgs,
                    WorkingDirectory = Path.GetDirectoryName(root), UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
                }};
                if (!isolated) process.StartInfo.EnvironmentVariables["PFDM_STATUS_WINDOW"] = status.Parent.Handle.ToInt64().ToString();
                string thisLogPath = logPath;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { AppendLogAt(thisLogPath, e.Data, false); };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (isolated && !String.IsNullOrWhiteSpace(e.Data)) sandboxFailure = e.Data;
                    AppendLogAt(thisLogPath, e.Data, true);
                };
                process.Exited += SessionExited;
                session = process; mouseSession = true; guestMirrorSession = guestPcvr; stopRequested = false; started = DateTime.Now; connectionFailureSeen = false;
                SyncPanelsOffGuard();
                HoldTracking(mode != "view");
                SetActive(true); statusBadge.Text = "STARTING";
                status.Text = guestPcvr ? "Starting view-only mirror…" : (mode == "view" ? "Starting mirroring…" : "Connecting the control session…");
                detail.Text = guestPcvr
                    ? "View only while " + (hostBackendName ?? "PC VR Direct") + " is connected. The \"Stop mirroring\" button closes only this mirror; PC VR stays connected."
                    : (mode == "view" ? "Close the mirror window or press the \"Stop session\" button to end the session." : "Detecting the foreground app. The \"Stop session\" button ends it.");
                process.Start(); launched = true; process.BeginOutputReadLine(); process.BeginErrorReadLine();
            } catch (Exception ex) {
                if (launched) RequestStop("session start failed");
                else { if (session != null) session.Dispose(); session = null; mouseSession = false; guestMirrorSession = false; HoldTracking(false); SetActive(false); SyncPanelsOffGuard(); }
                ShowFailure(ex.Message);
            }
        }

        private void StartSession()
        {
            if (pcDialog != null && session == null)
            {
                // Legacy Open-HeadsetMirror.ps1 never joins an active PC VR connection as a guest mirror.
                string why = PcvrCoexistence.MirrorStartReason(true, pcDialog.HasPendingOperation, false, pcDialog.IsLinkRunning, pcDialog.IsLinkStopping);
                if (why != null) { status.Text = why; return; }
            }
            if (session != null || closing || recenterBusy || pairBusy || RecoveryBlocked || powerReapplyBusy) return;
            if (!LeftoverAllowsStart(StartSession)) return;
            if (!File.Exists(backendPath))
            {
                ShowFailure("A file the mirror needs is missing:\n" + backendPath);
                return;
            }
            bool launched = false;
            try
            {
                Directory.CreateDirectory(stateFolder);
                string sessionId = DateTime.Now.ToString("yyyyMMdd-HHmmss") + "-" + Guid.NewGuid().ToString("N");
                stopPath = Path.Combine(stateFolder, "stop-" + sessionId);
                logPath = Path.Combine(stateFolder, "session-" + sessionId + ".log");
                string mode = connection.SelectedIndex == 1 ? "WiFi" : "USB";
                string view = stereoView.Checked ? "3D" : "2D";
                string tracking = tracking6.Checked ? "6DoF" : "3DoF";
                // The older mirror script knows the first three sizes only; larger choices use its largest.
                int captureSize = LauncherVideo.LegacySize(captureQuality.SelectedIndex);
                string powershell = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
                // The mirror ends and restores by itself if this Manager is killed.
                int managerId; using (Process self = Process.GetCurrentProcess()) managerId = self.Id;
                ProcessStartInfo info = new ProcessStartInfo {
                    FileName = powershell,
                    Arguments = "-NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File " + Quote(backendPath) + " -SessionPython " + Quote(RuntimePaths.PythonExecutable) +
                        " -Mode " + mode + " -Fps " + fps.Value + " -ViewMode " + view +
                        " -TrackingMode " + tracking + " -CaptureSize " + captureSize + " -StopSignalPath " + Quote(stopPath) + " -LauncherParent " + managerId +
                        (headsetScreenOff.Checked ? " -HeadsetScreenOff" : ""),
                    WorkingDirectory = Path.GetDirectoryName(backendPath),
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                File.WriteAllText(logPath, "Start: " + DateTimeOffset.Now.ToString("o") + Environment.NewLine +
                    "Options: " + mode + "; " + fps.Value + " fps; " + view + "; " + tracking +
                    "; capture: " + captureSize + "; headset displays off: " + headsetScreenOff.Checked + Environment.NewLine +
                    "Stop signal: " + stopPath + Environment.NewLine, new UTF8Encoding(true));
                Process process = new Process { StartInfo = info, EnableRaisingEvents = true };
                string thisLogPath = logPath;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { AppendLogAt(thisLogPath, e.Data, false); };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { AppendLogAt(thisLogPath, e.Data, true); };
                process.Exited += SessionExited;
                session = process;
                SyncPanelsOffGuard();
                stopRequested = false;
                started = DateTime.Now;
                connectionFailureSeen = false;
                SetActive(true);
                status.Text = "Starting mirroring…";
                detail.Text = "Close the mirror window or press the \"Stop session\" button to end the session.";
                statusBadge.Text = "STARTING";
                process.Start();
                launched = true;
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                AppendLog("Helper PID: " + process.Id, false);
            }
            catch (Exception ex)
            {
                if (launched && session != null)
                {
                    bool signalled = RequestStop("session preparation failed");
                    ShowFailure("The helper started, but session preparation failed. " +
                        (signalled ? "A stop request was sent." : "Close the mirror window to end the session.") +
                        "\n\n" + ex.Message);
                    return;
                }
                if (session != null) { session.Dispose(); session = null; }
                SetActive(false);
                SyncPanelsOffGuard();
                ShowFailure("Could not start mirroring.\n\n" + ex.Message);
            }
        }

        private static Dictionary<string, object> ReadAndroidJson(string path)
        {
            using (FileStream file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (StreamReader reader = new StreamReader(file, Encoding.UTF8, true))
                return new JavaScriptSerializer { MaxJsonLength = 8 * 1024 * 1024 }.Deserialize<Dictionary<string, object>>(reader.ReadToEnd());
        }

        // The shutdown line goes to the session log and to state\recovery.log, which the next start can be checked against.
        private void LogShutdown(string line, bool error)
        {
            if (line == null) return;
            AppendLog(line, error);
            AppendLogAt(Path.Combine(stateFolder, "recovery.log"), line, error);
        }

        private void AppendLog(string line, bool error)
        {
            AppendLogAt(logPath, line, error);
        }

        private void AppendLogAt(string path, string line, bool error)
        {
            if (line == null || String.IsNullOrEmpty(path)) return;
            try
            {
                lock (logLock)
                {
                    File.AppendAllText(path, DateTime.Now.ToString("HH:mm:ss") + " " +
                        (error ? "[error] " : "") + line + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private void SessionExited(object sender, EventArgs args)
        {
            Process process = (Process)sender;
            if (IsDisposed || Disposing) return;
            try
            {
                BeginInvoke((Action)delegate { FinishSession(process); });
            }
            catch (InvalidOperationException) { }
        }

        private bool MouseCleanupConfirmed()
        {
            // The backend creates this folder before it touches the headset. Without it nothing was started
            // (for example a Sandbox that was not ready), so there is nothing to restore and no Take back to ask for.
            if (!Directory.Exists(mouseRun)) { AppendLog("The headset was not accessed, so there was nothing to restore.", false); return true; }
            try {
                var result = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Deserialize<Dictionary<string, object>>(File.ReadAllText(Path.Combine(mouseRun, "result.json")));
                return result.ContainsKey("clean") && result["clean"] is bool && (bool)result["clean"];
            } catch (Exception error) { AppendLog("Mouse restoration not confirmed: " + error.Message, true); return false; }
        }

        // A Sandbox the session opened is closed by it when it ends (closing its window
        // does not end it); one that was already open stays as it was and needs no note.
        internal const string SandboxClosedNote = "Windows Sandbox was closed.";
        internal const string SandboxStillOpenNote = "Windows Sandbox could not be closed and still uses memory; restarting Windows closes it.";
        internal static string SandboxNote(string sandboxRun) {
            try {
                Dictionary<string, object> found = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(Path.Combine(sandboxRun, "sandbox.json")));
                object closed; return found.TryGetValue("closed", out closed) && closed is bool && (bool)closed ? SandboxClosedNote : SandboxStillOpenNote;
            }
            catch (IOException) { return null; } catch (UnauthorizedAccessException) { return null; } catch (ArgumentException) { return null; } catch (InvalidOperationException) { return null; }
        }

        private Dictionary<string,object> ReadControlStatus()
        {
            var info=ReadAndroidJson(Path.Combine(mouseRun,"status.json"));
            if(info!=null && info.TryGetValue("closed_windows",out var closed) && closed is System.Collections.IList packages)
                appCatalog.ClosedFromControl(packages);
            return info;
        }

        // A tab can close after Stop or between the final timer tick and process exit.
        private void ReadLastControlCloses()
        {
            if(!mouseSession || String.IsNullOrEmpty(mouseRun))return;
            try { ReadControlStatus(); }
            catch(IOException) {}
            catch(UnauthorizedAccessException) {}
            catch(ArgumentException) {}
            catch(InvalidOperationException) {}
        }

        private void FinishSession(Process process)
        {
            if (session != process) return;
            int code = -1;
            try { code = process.ExitCode; } catch (InvalidOperationException) { }
            // A stop request belongs to the session it was sent to: left set, it kept the sound options and Recenter headset view off afterwards.
            bool requested = stopRequested; stopRequested = false;
            bool takenBack = takeBackSession == process; if (takenBack) takeBackSession = null;
            string badgeBefore = statusBadge.Text, statusBefore = status.Text, detailBefore = detail.Text;
            ReadLastControlCloses();
            bool wasMouse = mouseSession;
            bool wasGuest = guestMirrorSession; guestMirrorSession = false;
            string mouseResultFile = wasMouse && !String.IsNullOrEmpty(mouseRun) ? Path.Combine(mouseRun,"result.json") : (String.IsNullOrEmpty(stopPath) ? null : stopPath+".reset-cleanup.json");
            bool mouseClean = !wasMouse || MouseCleanupConfirmed();
            if (!mouseClean && code == 0) code = 2;
            // A control window that ended with control off was, for the user, a mirror.
            if (wasMouse && reportedControl == "view" && !controlUsed) wasMouse = false;
            mouseSession = false; HoldTracking(false);
            mouseStartMode = reportedControl = null; controlUsed = false; mouseWindowReady = controlSwitching = controlSwitchable = false; pendingControlSequence = 0; reportedDisplaysSeq = 0;
            appCatalog.SessionEnded();
            AppendLog("Helper ended. Exit code: " + code, false);
            session = null;
            process.Dispose();
            SyncPanelsOffGuard();
            if (!String.IsNullOrEmpty(stopPath))
            {
                try { if (File.Exists(stopPath)) File.Delete(stopPath); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            SetActive(false);
            statusBadge.Text = code == 0 ? "READY" : "CHECK REQUIRED";
            status.Text = code == 0 ? (wasGuest ? (requested ? "Mirror stopped" : "Mirror ended") : (requested ? "Session stopped" : "Session ended")) : (wasGuest ? "The mirror ended with an error" : "The session ended with an error");
            detail.Text = code == 0
                ? (wasGuest ? PcvrCoexistence.GuestStoppedDetail(pcDialog != null, pcDialog != null && pcDialog.IsLinkConnected, pcDialog != null && pcDialog.IsLinkStopping)
                   : (wasMouse ? "Control session stopped. The headset is back as it was." : "You can change the options and start another session."))
                : "See the log in HeadsetLauncher\\state. Exit code: " + code + ".";
            // A session that ended by itself for a reason the person should know says so (a controller switched on).
            string endedNote = code == 0 && !requested ? SessionWarning.Note(mouseResultFile) : null;
            if (endedNote != null) detail.Text = endedNote;
            // A Sandbox the session opened was closed by it; the line says so, or that it could not be closed.
            bool usedSandbox = sessionInSandbox; sessionInSandbox = false;
            string sandboxNote = usedSandbox && mouseRun != null ? SandboxNote(Path.Combine(appFolder, "AndroidControl", "runs", Path.GetFileName(mouseRun))) : null;
            // One line has room for both only without "Control session stopped." (the status above already says it).
            if (code == 0 && sandboxNote != null) detail.Text = (detail.Text == "Control session stopped. The headset is back as it was." ? "The headset is back as it was." : detail.Text) + " " + sandboxNote;
            // A helper that could not reach the headset over Wi-Fi gets one sentence pointing at the pairing button.
            bool needsCable = code != 0 && (connectionFailureSeen || PairWifiHint.Needed(ReadLogQuietly(logPath)));
            connectionFailureSeen = false;
            if (needsCable) detail.Text = PairWifiHint.WithCable(detail.Text);
            if (code != 0 && takenBack) { statusBadge.Text = badgeBefore; status.Text = statusBefore; detail.Text = detailBefore; }
            else if (code != 0) {
                string fallback = !String.IsNullOrWhiteSpace(sandboxFailure) && wasMouse && sandboxControl.Checked
                    ? sandboxFailure : "The session ended before it reported a reason (exit " + code + ").";
                fallback = SessionWarning.ReportedError(ReadLogQuietly(logPath), fallback);
                string reason = SessionWarning.Reason(mouseResultFile, fallback);
                // A reason from adb ends without a full stop, and ran into the advice below: "connection reset Click Take back...".
                if (reason.Length > 0 && Char.IsLetterOrDigit(reason[reason.Length - 1])) reason += ".";
                bool restored = SessionWarning.Restored(mouseResultFile);
                // With no headset set up yet (Windows Sandbox) the session stops before it reaches
                // any headset, so there is nothing to take back; it showed CHECK REQUIRED and "Click Take back headset control".
                bool noSetup = reason.StartsWith("Headset setup is missing", StringComparison.Ordinal);
                if (restored || noSetup) { statusBadge.Text = "READY"; status.Text = noSetup ? "No headset is set up yet" : (wasGuest ? "Mirror could not start" : "The session could not continue"); }
                detail.Text = needsCable ? PairWifiHint.WithCable(reason) : reason + (noSetup || reason.IndexOf("Take back headset control", StringComparison.Ordinal) >= 0 ? ""
                    : restored ? (wasGuest ? " PC VR Direct was left untouched." : " The headset is back as it was.")
                    : (wasGuest ? " Check the mirror log; PC VR Direct was not stopped." : " Click the \"Take back headset control\" button to put the headset right."));
                if (!closing && !testInput) {
                    using (var warning = new SessionWarning(wasGuest ? "Mirror ended" : "Session ended", detail.Text, logPath)) {
                        // ShowDialog pumps the timer while the owner recovers a dead control process.
                        // Only the matching session may replace this warning's Take back advice.
                        if (!wasGuest && !restored && !noSetup && !needsCable && mouseResultFile != null && !File.Exists(mouseResultFile)) {
                            try {
                                var info = ReadAndroidJson(Path.Combine(Path.GetDirectoryName(mouseResultFile), "status.json"));
                                object id;
                                if (info.TryGetValue("session_id", out id)) warning.WatchRecovery(id as string, reason);
                            } catch (Exception error) { AppendLog("Session status: " + error.Message, true); }
                        }
                        interruptedWarning = warning;
                        try { warning.ShowDialog(this); } finally { interruptedWarning = null; }
                    }
                }
            }
            string next = startAfterStop; startAfterStop = null;
            bool openPcvr = pcvrAfterStop; pcvrAfterStop = false;
            if (next != null && code == 0 && requested && !closing) BeginInvoke((Action)delegate { if (session == null) StartMouseSession(next); });
            else if (openPcvr && code == 0 && requested && !closing) BeginInvoke((Action)delegate { if (session == null && pcDialog == null) { Task ignored = OpenPcvrAsync(); } });
            else { if (openPcvr) SetActive(session != null); RefreshBattery(); }
        }

        /// <summary>The name a person knows an app by, for the status lines; the package name when it is not known.</summary>
        internal static string AppName(string package)
        {
            switch (package)
            {
                case "com.yvr.spatialhome": case "com.yvr.main": return "Home";
                case "com.yvr.appstore": return "App Store";
                case "com.valvesoftware.steamlinkvr": return "Steam Link";
                case "VirtualDesktop.Android": return "Virtual Desktop";
                case "com.igalia.wolvic": return "Wolvic";
                default: return CatalogLabel(package) ?? package;
            }
        }

        private static Dictionary<string, string> catalogLabels;
        private static DateTime catalogStamp;

        /// <summary>The name the headset shows for an app, from section 4's app list (state/app-catalog.json).</summary>
        internal static string CatalogLabel(string package)
        {
            if (String.IsNullOrEmpty(package)) return null;
            try
            {
                string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "state", "app-catalog.json");
                DateTime stamp = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue;
                if (catalogLabels == null || stamp != catalogStamp)
                {
                    Dictionary<string, string> labels = new Dictionary<string, string>();
                    if (stamp != DateTime.MinValue)
                    {
                        Dictionary<string, object> root = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                        object apps;
                        if (root != null && root.TryGetValue("apps", out apps) && apps is System.Collections.IEnumerable)
                            foreach (object item in (System.Collections.IEnumerable)apps)
                            {
                                Dictionary<string, object> app = item as Dictionary<string, object>; object name, label;
                                if (app != null && app.TryGetValue("package", out name) && app.TryGetValue("label", out label) && name != null && label != null)
                                    labels[Convert.ToString(name)] = Convert.ToString(label);
                            }
                    }
                    catalogLabels = labels; catalogStamp = stamp;
                }
                string found;
                return catalogLabels.TryGetValue(package, out found) && !String.IsNullOrWhiteSpace(found) ? found : null;
            }
            catch (Exception) { return null; }
        }

        // Every stop request says where it came from, so a stop nobody remembers can be explained from the log.
        private bool RequestStop(string source = "unspecified")
        {
            if (recenterBusy) return false;
            if (session == null || stopRequested) return true;
            try
            {
                File.WriteAllText(stopPath, DateTimeOffset.Now.ToString("o"), Encoding.UTF8);
                MarkStopping();
                AppendLog("Stop request sent (" + source + ").", false);
                return true;
            }
            catch (Exception ex)
            {
                ShowFailure("Could not send the stop request. Close the mirror window.\n\n" + ex.Message);
                return false;
            }
        }

        private void MarkStopping()
        {
            stopRequested = true;
            stopRequestedAt = DateTime.Now;
            stop.Enabled = false;
            statusBadge.Text = "STOPPING";
            status.Text = guestMirrorSession ? "Stopping mirror…" : "Ending the session…";
            detail.Text = guestMirrorSession
                ? PcvrCoexistence.GuestStoppingDetail(pcDialog != null, pcDialog != null && pcDialog.IsLinkConnected, pcDialog != null && pcDialog.IsLinkStopping)
                : "The helper will close the mirror and release the headset session.";
        }

        private void SetActive(bool active)
        {
            // Only the Control window can answer through its running owner.
            if (active && mouseSession && batteryLine.Text.Contains(" · The headset is asking: ")) HideQuestionButtons();
            bool settingsOpen = settingsDialog != null || pcDialog != null || RecoveryBlocked || pairBusy || powerReapplyBusy;
            // Start mirroring and the choices of the mirror do not wait for the PC VR window (the button explains itself while that window is connected);
            // the rest of this window does.
            bool mirrorBlocked = settingsDialog != null || RecoveryBlocked || pairBusy || powerReapplyBusy;
            sandboxControl.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            // A running control window takes the switches: both modes, and Start mirroring while control is on.
            bool switchable = active && MouseSwitchable();
            string current = active && mouseSession && mouseWindowReady ? reportedControl : null;
            start.Text = active && guestMirrorSession ? "Mirroring (view only)" : ControlSwitch.Caption(current, "view");
            cursorControl.Text = ControlSwitch.Caption(current, "cursor");
            mouseControl.Text = ControlSwitch.Caption(current, "controllers");
            bool othersOpen = settingsDialog != null || RecoveryBlocked || pairBusy || powerReapplyBusy;
            bool fromPcvr = pcDialog != null && !pcDialog.IsDisposed && pcvrSwitchMode == null && !stopRequested;
            mouseControl.Enabled = cursorControl.Enabled = ((!active || switchable) && !settingsOpen || fromPcvr && !othersOpen) && !closing && !recenterBusy;
            androidControl.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            pcvr.Enabled = (!active || mouseSession && !guestMirrorSession && !stopRequested) && !pcvrAfterStop && !closing && !settingsOpen && !recenterBusy;
            start.Enabled = (!active || (switchable && reportedControl != "view")) && !closing && !mirrorBlocked && !recenterBusy;
            stop.Text = active && guestMirrorSession ? "Stop mirroring" : "Stop session";
            stop.Enabled = active && !stopRequested && !closing && !recenterBusy;
            renderSettings.Text = active ? "Recenter headset view" : "Headset settings";
            renderSettings.Enabled = active
                ? (!mouseSession || RecenterSessionReady()) && RecenterCommand.CanRun(RecenterSessionReady(), recenterBusy, closing, stopRequested, settingsOpen)
                : (!closing && !settingsOpen && !recenterBusy);
            connection.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            pairWifi.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            pairWifiCode.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            headsetScreenOff.Enabled = !active && !closing && !settingsOpen && !recenterBusy;
            options.Enabled = !closing && !mirrorBlocked && !recenterBusy;
            bool choicesEnabled=!active && options.Enabled;
            flatView.Enabled=stereoView.Enabled=fps.Enabled=captureQuality.Enabled=mirrorChoice.Enabled=pictureRenderer.Enabled=choicesEnabled;
            tracking3.Enabled=tracking6.Enabled=choicesEnabled && !trackingHeld;
            RefreshSoundUi();
            if (RecoveryBlocked) { statusBadge.Text = "CHECK REQUIRED"; status.Text = "Previous restoration needs checking"; detail.Text = "Click the \"Take back headset control\" button to finish putting the headset back. Start and settings work again after it."; }
            if (interruptedSession != null) ShowInterruptedStatus(resetResultFile != null);
        }

        internal static string FirstError(Dictionary<string,object> reset)
        {
            object errors;
            if(reset==null||!reset.TryGetValue("errors",out errors))return "";
            foreach(object error in (errors as System.Collections.IEnumerable)??new object[0]) return (Convert.ToString(error)??"").Trim();
            return "";
        }

        private void ShowInterruptedStatus(bool running)
        {
            statusBadge.Text = running ? "RESTORING" : "CHECK REQUIRED";
            status.Text = running ? "Restoring the settings from before the interrupted session…" : "The interrupted session still needs to be restored.";
            detail.Text = running ? "Keep the headset connected while the Manager finishes." : "Click the \"Take back headset control\" button to retry. Keep the headset connected.";
            if (interruptedWarning != null) interruptedWarning.RecoveryStatus(interruptedSession, status.Text + " " + detail.Text);
        }

        // When the Manager opens and SteamVR is closed, what an earlier PC VR connection
        // changed in SteamVR and did not put back (the controller add-on, Steam Link's hand tracking setting, the sharper picture settings)
        // goes back by itself, only what still holds the value the Manager wrote (pc_traces.py --recover-steamvr), and one line of status
        // says so. With SteamVR open it does nothing. Never while a test input channel drives the window.
        private void StartSteamVrRecovery()
        {
            if (testInput) return;
            System.Threading.Tasks.Task.Run(delegate {
                string line;
                try { line = PcTraces.Text(CompanionState.Run(appFolder, "pc_traces.py", "--recover-steamvr", false, 90000), "line"); }
                catch (Exception error) { AppendLogAt(Path.Combine(stateFolder, "recovery.log"), "SteamVR check at start: " + error.Message, true); return; }
                if (line.Length == 0) return;
                try {
                    BeginInvoke((Action)delegate {
                        if (IsDisposed) return;
                        AppendLog(line, false);
                        if (session == null && pcDialog == null && statusBadge.Text == "READY") detail.Text = line;
                    });
                } catch (Exception) { }
            });
        }

        private void CheckInterruptedSession()
        {
            if (testInput || closing || session != null || pcDialog != null) return;
            string pending = HumanReset.InterruptedSession(appFolder);
            if (pending == interruptedSession) return;
            lock (resetLock) {
                if (resetResultFile != null) return;
                interruptedSession = pending;
                if (pending != null) {
                    try { resetResultFile = HumanReset.Request(appFolder, null, null, pending, usbPreferred); }
                    catch (Exception error) { AppendLogAt(Path.Combine(stateFolder, "recovery.log"), error.Message, true); }
                }
            }
            SetActive(false);
            if (pending == null && !RecoveryBlocked) {
                statusBadge.Text = "READY";
                status.Text = "The previous session has ended.";
                detail.Text = "";
            }
        }

        // The last session died before it put the headset back. The Manager asks how to
        // put it back: as it was, without waking the headset (reset_control.py --quiet), or as Take back headset control does.
        // Closing the box keeps the warning; Take back headset control still works from the main window.
        private LeftoverChoiceDialog leftoverChoice;
        private void ShowLeftoverChoice() { ShowLeftoverChoice(null); }

        // startAnyway: set when the box was opened by a session the person asked to start.
        private void ShowLeftoverChoice(Action startAnyway)
        {
            if (testInput || IsDisposed || session != null || pcDialog != null || resetResultFile != null) return;
            if (leftoverChoice != null)
            {
                // The box that opened with the Manager has no Start anyway: it is replaced by the one for this start.
                if (startAnyway == null) return;
                leftoverChoice.Close();
            }
            LeftoverChoiceDialog dialog = new LeftoverChoiceDialog(startAnyway != null);
            leftoverChoice = dialog;
            dialog.FormClosed += delegate {
                DialogResult choice = dialog.DialogResult;
                leftoverChoice = null;
                dialog.Dispose();
                if (IsDisposed || session != null || pcDialog != null) return;
                if (choice == DialogResult.Yes) RequestQuietRestore();
                else if (choice == DialogResult.No) RequestHumanReset();
                else if (choice == DialogResult.Ignore && startAnyway != null) StartAfterLeftover(startAnyway);
            };
            if (Visible)
            {
                PlaceOver(dialog);
                // Its initial dimensions are still those of the primary DPI.
                dialog.Shown += delegate { PlaceOver(dialog); };
                dialog.Show(this);
            }
            else { dialog.StartPosition = FormStartPosition.CenterScreen; dialog.Show(); }
        }

        // Starting a session while the warning "The last session did not finish" is still on
        // asks first, with the box above. Put back as it was and Take back start nothing; Start anyway goes on as before; closing
        // the box starts nothing. Every start (mirror, Cursor, Motion controllers, PC VR Direct) passes through here.
        private bool leftoverAccepted;
        private bool LeftoverAllowsStart(Action again)
        {
            if (testInput) return true;
            if (leftoverAccepted) { leftoverAccepted = false; return true; }
            if (HumanReset.UnfinishedSession(appFolder) == null && !IsStaleReservation()) return true;
            ShowLeftoverChoice(again);
            return false;
        }

        private void StartAfterLeftover(Action again)
        {
            DropDeadReservation();
            leftoverAccepted = true;
            try { again(); } finally { leftoverAccepted = false; }
        }

        // When the warning came from a dead session whose lock was still there,
        // Start anyway opened the window but the new session could not take the lock ("Previous session left a stale lock"). The
        // lock of a session that is gone (the rule of reset_control.dead_reserved_session) is dropped before the start. Nothing is put
        // back and the dead session is not marked as recovered, so it keeps warning until Put back as it was or Take back. A lock
        // whose session is alive is never touched: the start then refuses as it always did.
        private void DropDeadReservation()
        {
            try {
                if (!IsStaleReservation()) return;
                File.Delete(Path.Combine(stateFolder, "headset-reserva.json"));
            } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }

        private void RequestQuietRestore()
        {
            try {
                lock (resetLock) {
                    if (resetResultFile != null) return;
                    resetResultFile = HumanReset.Request(appFolder, null, null, null, usbPreferred, true);
                }
                statusBadge.Text = "RESTORING";
                status.Text = "Putting the headset back as it was before the last session…";
                detail.Text = "The headset is not woken. Keep it connected.";
            } catch (Exception ex) {
                statusBadge.Text = "NEEDS CHECKING";
                status.Text = ex.Message;
            }
        }

        private void RequestHumanReset()
        {
            try {
                // A connection made in the PC VR window has its own stop file; RESET signals it like any other session.
                string result;
                lock (resetLock) {
                    if(resetResultFile!=null)return;
                    Pfdm.PcvrCandidate.SessionForm dialog=pcDialog;
                    string resetStop = session!=null ? stopPath : dialog!=null ? dialog.ConnectionStopFile : null;
                    string resetRun = mouseSession ? mouseRun : null;
                    if (guestMirrorSession && dialog != null && !String.IsNullOrEmpty(dialog.ConnectionStopFile))
                    {
                        if (session != null && !String.IsNullOrEmpty(stopPath))
                            try { File.WriteAllText(stopPath, DateTimeOffset.Now.ToString("o"), Encoding.UTF8); } catch (Exception) { }
                        resetStop = dialog.ConnectionStopFile;
                        resetRun = null;
                    }
                    takeBackSession=session;
                    result=HumanReset.Request(appFolder,resetStop,resetRun,null,usbPreferred);
                    resetResultFile=result;
                }
                if(!IsDisposed)BeginInvoke((Action)delegate {statusBadge.Text="TAKING BACK";status.Text="Mouse released. Restoring normal headset control…";detail.Text="The \"Take back headset control\" button works outside the control window. Keep the headset connected.";});
            } catch(Exception ex) {
                if(!IsDisposed)BeginInvoke((Action)delegate {statusBadge.Text="NEEDS CHECKING";status.Text=ex.Message;});
            }
        }

        private void PollCliCommands()
        {
            if (closing || IsDisposed || String.IsNullOrEmpty(stateFolder)) return;
            string path = Path.Combine(stateFolder, CliCommandIpc.RequestFileName);
            if (!File.Exists(path)) return;
            string raw;
            try { raw = File.ReadAllText(path, Encoding.UTF8); File.Delete(path); }
            catch (IOException) { return; }
            Dictionary<string, object> req = null;
            try { req = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(raw); }
            catch (Exception) { return; }
            if (req == null) return;
            object v;
            string id = req.TryGetValue("id", out v) && v != null ? Convert.ToString(v) : null;
            string action = req.TryGetValue("action", out v) && v != null ? Convert.ToString(v) : "";
            if (action == "show")
            {
                if (!testInput) ShowFromTray();
                return;
            }
            if (action == "release-mouse")
            {
                TaskbarIdentity.ClipCursor(IntPtr.Zero);
                bool active = session != null;
                if (mouseSession && !String.IsNullOrEmpty(mouseRun) && Directory.Exists(mouseRun))
                {
                    try
                    {
                        // Releasing input must not replace a mode switch or its acknowledgement.
                        File.WriteAllText(Path.Combine(mouseRun, "release-mouse.request"), "Release mouse");
                    }
                    catch (IOException error)
                    {
                        CliCommandIpc.WriteReply(stateFolder, id, new { handled = false, running = true, active = active, action = action, message = "Could not request mouse release in the control window: " + error.Message });
                        return;
                    }
                }
                CliCommandIpc.WriteReply(stateFolder, id, new { handled = true, running = true, active = active, action = action, message = active ? "Mouse release requested." : "Mouse clipping cleared (no active session)." });
                return;
            }
            if (action == "stop-session")
            {
                bool active = session != null || (pcDialog != null && !pcDialog.IsDisposed);
                bool stopped = false;
                if (session != null) stopped = RequestStop("command line (pfdm.ps1)");
                else if (pcDialog != null && !pcDialog.IsDisposed) { pcDialog.Close(); stopped = true; }
                // A Headset Care warm-up is a timed session of its own (headset_care.py), outside `session`: it was
                // answered "No active session to stop." It stops the way
                // pfdm.ps1 recover stop-session stops it, with a stop.request in its folder.
                string care = active ? null : RequestCareStop(stateFolder);
                if (care != null) { active = true; stopped = true; }
                string msg = !active ? "No active session to stop."
                    : care != null ? (care == "warmup" ? "Stop requested for the Headset Care warm-up." : "Stop requested for the Headset Care session.")
                    : stopped ? "Stop requested for the active session."
                    : "Stop could not be requested while recentering is running; try again in a moment.";
                CliCommandIpc.WriteReply(stateFolder, id, new { handled = !active || stopped, running = true, active = active, action = action, message = msg });
            }
        }

        private void RefreshStatus()
        {
            if (!testInput)
            {
                try
                {
                    string carePath = Path.Combine(stateFolder, "headset-care.json");
                    if (File.Exists(carePath))
                    {
                        DateTime cur = File.GetLastWriteTimeUtc(carePath);
                        if (cur != lastCareWriteUtc)
                        {
                            lastCareWriteUtc = cur;
                            wifiHold.Update(appFolder, usbPreferred);
                            SyncPanelsOffGuard();
                        }
                    }
                }
                catch (Exception) { }
            }
            if(resetResultFile!=null) {
                try {
                    var reset=ReadAndroidJson(resetResultFile);
                    object ended;
                    if(reset.TryGetValue("ended",out ended)) {
                        bool ok=Convert.ToBoolean(reset["success"]);
                        string completedResult=resetResultFile;
                        object previous;
                        bool interrupted=reset.TryGetValue("interrupted_session",out previous);
                        if(interrupted)interruptedSession=ok ? null : previous as string;
                        resetResultFile=null;
                        object quietReset;
                        if(ok)ReleaseRecovery(!interrupted&&!(reset.TryGetValue("quiet",out quietReset)&&quietReset is bool&&(bool)quietReset));
                        SetActive(session!=null);
                        if(interrupted) {
                            if(ok) {
                                statusBadge.Text="RESTORED";
                                status.Text="Previous headset settings restored.";
                                if (interruptedWarning != null) interruptedWarning.RecoveryStatus(previous as string, status.Text);
                                detail.Text="You can start another session.";
                            } else {
                                ShowInterruptedStatus(false);
                                string why=FirstError(reset);
                                if(why.Length>0)detail.Text=why+" "+detail.Text;
                            }
                            return;
                        }
                        object quiet;
                        if(reset.TryGetValue("quiet",out quiet)&&quiet is bool&&(bool)quiet) {
                            statusBadge.Text=ok ? "RESTORED" : "NEEDS CHECKING";
                            status.Text=ok ? "The headset is back as it was before the last session." : "The headset could not be put back as it was.";
                            detail.Text=ok ? "It was not woken. You can start another session." : "Check that the headset is connected, then press the \"Take back headset control\" button.";
                            return;
                        }
                        statusBadge.Text=ok ? "CONTROL RESTORED" : "NEEDS CHECKING";
                        status.Text=ok ? "Mouse released. Check the headset for Home or an exit prompt." : "Recovery was not fully confirmed. See the log for details.";
                        detail.Text=ok ? "Tracking and displays are back on, and hand tracking is as it was before. You can start another session." : "Press the \"Take back headset control\" button again, or restart the headset.";
                    }
                } catch(IOException) {} catch(ArgumentException) {}
                return;
            }
            Process process = session;
            if (process == null) { CheckInterruptedSession(); return; }
            bool exited;
            try { exited = process.HasExited; }
            catch (InvalidOperationException) { return; }
            if (exited) { FinishSession(process); return; }
            if(stopRequested)ReadLastControlCloses();
            if (mouseSession && !stopRequested) {
                bool ready = false;
                string currentApp = null, currentMode = null, controlLabel = null, cursorError = null, failure = null; bool controllable = true, manualOverride = false, experimental = false;
                string control = null, ackResult = null, ackError = null, step = null; bool switching = false, switchableNow = false, readOk = false; int ackSequence = 0;
                int displaysSeq = 0; bool? displaysOn = null;
                try {
                    var info = ReadControlStatus();
                    if (Convert.ToString(info["phase"]) == "stopping") {
                        // The control window already started cleanup. No second stop file.
                        MarkStopping();
                        SetActive(true);
                        return;
                    }
                    ready = Convert.ToString(info["phase"]) == "window_ready";
                    object value;
                    // The control the window really has, and its acknowledgement of the last switch command.
                    if (info.TryGetValue("control", out value) && value != null) control = Convert.ToString(value);
                    if (info.TryGetValue("switching", out value) && value != null) switching = Convert.ToBoolean(value);
                    if (info.TryGetValue("switchable", out value) && value != null) switchableNow = Convert.ToBoolean(value);
                    if (info.TryGetValue("command_sequence", out value) && value != null) ackSequence = Convert.ToInt32(value);
                    if (info.TryGetValue("command_result", out value) && value != null) ackResult = Convert.ToString(value);
                    if (info.TryGetValue("command_error", out value) && value != null) ackError = Convert.ToString(value);
                    if (info.TryGetValue("headset_displays_seq", out value) && value != null) displaysSeq = Convert.ToInt32(value);
                    if (info.TryGetValue("headset_displays_on", out value) && value is bool) displaysOn = (bool)value;
                    if (!guestMirrorSession) ReadSoundStatus(info);
                    readOk = true;
                    if (info.TryGetValue("current_app", out value)) currentApp = AppName(Convert.ToString(value));
                    if (info.TryGetValue("step", out value) && value != null) step = Convert.ToString(value);
                    if (info.TryGetValue("mode", out value)) currentMode = Convert.ToString(value);
                    if (info.TryGetValue("control_available", out value)) controllable = Convert.ToBoolean(value);
                    if (info.TryGetValue("manual_override", out value)) manualOverride = Convert.ToBoolean(value);
                    if (info.TryGetValue("experimental", out value)) experimental = Convert.ToBoolean(value);
                    if (info.TryGetValue("control_label", out value)) controlLabel = Convert.ToString(value);
                    if (info.TryGetValue("cursor_start_error", out value) && value != null) cursorError = Convert.ToString(value);
                    if ((Convert.ToString(info["phase"]) == "failed" || Convert.ToString(info["phase"]) == "unavailable") && info.TryGetValue("error", out value)) failure = Convert.ToString(value);
                } catch { }
                if (readOk) {
                    // A local switch can change mode without replacing the launcher's previous command receipt.
                    if (ready && control != null && control != reportedControl) controlError = null;
                    if (pendingControlSequence != 0 && ackSequence >= pendingControlSequence && ackResult != "pending") {
                        pendingControlSequence = 0; controlError = ackResult == "done" ? null : ackError;
                    }
                    bool windowShown = ready && !mouseWindowReady;
                    mouseWindowReady = ready; controlSwitching = switching; controlSwitchable = switchableNow;
                    if (windowShown) { appCatalog.ControlWindowShown(); RefreshBattery(); }
                    if (displaysSeq > reportedDisplaysSeq && displaysOn.HasValue) {
                        reportedDisplaysSeq = displaysSeq;
                        ApplyLiveDisplaysState(displaysOn.Value);
                        RefreshBattery();
                    }
                    if (ready && control != null) { reportedControl = control; HoldTracking(control != "view"); if (control != "view") controlUsed = true; }
                    SetActive(true);
                }
                if (recenterBusy || DateTime.Now < recenterFeedbackUntil) return;
                // The request to switch the physical controllers off must stand out, not sit in the
                // small detail line (the session waits for it, and the time runs out).
                bool switchOff = failure == null && !ready && step != null && step.StartsWith(SwitchOffStep, StringComparison.Ordinal);
                status.ForeColor = switchOff ? Theme.Warning : ink;
                statusBadge.ForeColor = switchOff ? Theme.Warning : Theme.Good;
                if (switchOff) {
                    statusBadge.Text = "SWITCH OFF CONTROLLERS";
                    status.Text = "Switch your controllers off";
                    detail.Text = "Hold the Menu button on each controller for a few seconds. The virtual controllers start as soon as they are off.";
                    return;
                }
                if (failure == null && ready && controlSwitching) {
                    statusBadge.Text = "RUNNING";
                    status.Text = "Switching control…";
                    detail.Text = "The picture keeps running. The \"Stop session\" button ends the session.";
                    return;
                }
                if (failure == null && ready && reportedControl == "view") {
                    statusBadge.Text = "RUNNING";
                    if (guestMirrorSession) {
                        status.Text = "Mirroring · view only (PC VR)";
                        detail.Text = "Showing the headset picture while PC VR Direct is connected. The \"Stop mirroring\" button closes only this mirror.";
                    } else {
                        status.Text = "Mirroring · control off";
                        detail.Text = controlError ?? "Cursor mode or Motion controllers mode switches control on in this same window. The \"Stop session\" button ends it.";
                    }
                    return;
                }
                if (failure != null) {
                    if (guestMirrorSession) {
                        statusBadge.Text = "MIRROR STOPPED";
                        status.Text = failure;
                        detail.Text = "The view-only mirror could not start. PC VR Direct was left untouched.";
                        return;
                    }
                    statusBadge.Text = "INPUT UNAVAILABLE";
                    bool missingPhysical = experimental && failure.IndexOf("physical right controller", StringComparison.OrdinalIgnoreCase) >= 0;
                    bool staleLock = !missingPhysical && IsStaleReservation();
                    status.Text = missingPhysical ? "DeoVR: right controller unavailable." : staleLock ? "Previous session left a stale lock." : failure;
                    detail.Text = missingPhysical ? "Connect or wake the physical right controller, then start Motion controllers mode again. No virtual input was published." : staleLock ? "A previous session ended unexpectedly and left a lock file. Click the \"Take back headset control\" button below to clear it." : "Input did not start. The \"Stop session\" button ends this attempt. The control window shows details.";
                    if (PairWifiHint.Needed(failure)) { connectionFailureSeen = true; detail.Text = "Input did not start. The \"Stop session\" button ends this attempt. " + PairWifiHint.Sentence; }
                    return;
                }
                statusBadge.Text = ready ? "RUNNING" : "STARTING";
                // The window and the hand route can be ready before the requested Cursor mode.
                if (ready && control == "preparing") {
                    statusBadge.Text = "STARTING";
                    status.Text = "Preparing Cursor mode…";
                    detail.Text = "Wait for Cursor mode in the control window. The \"Stop session\" button cancels it.";
                    return;
                }
                if (ready && experimental) {
                    statusBadge.Text = "EXPERIMENTAL";
                    status.Text = "Control · " + controlLabel + (controllable ? "" : " · input paused");
                    detail.Text = controlError ?? cursorError ?? (!controllable
                        ? "Wait for input to resume in the control window, or choose the \"Stop session\" button."
                        : (String.IsNullOrEmpty(currentApp) ? "" : currentApp + " · ") + "Capture mouse to aim; click to select; R goes back; RCtrl+Esc releases the mouse. The \"Stop session\" button puts the headset back.");
                    return;
                }
                status.Text = ready ? currentMode == null ? "The control session is active" : "Control · " + (manualOverride ? "Manual Home cursor" : currentMode == "cursor" ? "Cursor" : "Motion controllers") + (controllable ? "" : " · input unavailable in this app") : "Preparing the control session…";
                detail.Text = ready ? currentApp == null ? "Home: mouse and wheel. Game: Capture mouse, WASD, RCtrl+Esc to release. The \"Stop session\" button ends it." : (manualOverride ? "Detected app: " : "") + currentApp + " · change the mode in the control window." : (String.IsNullOrEmpty(step) ? "Preparing the headset." : step.TrimEnd('.', '…') + ".") + " This takes up to a minute. The \"Stop session\" button cancels it.";
                if (ready && (controlError ?? cursorError) != null) detail.Text = controlError ?? cursorError;
                if (!ready && mouseStartMode == "view") {
                    status.Text = guestMirrorSession ? "Starting view-only mirror…" : "Starting mirroring…";
                    detail.Text = guestMirrorSession ? "Joining the active PC VR Direct connection (Raw mirror, view only)." : "Close the mirror window or press the \"Stop session\" button to end the session.";
                }
                return;
            }
            if (recenterBusy || DateTime.Now < recenterFeedbackUntil) return;
            if (stopRequested)
            {
                if ((DateTime.Now - stopRequestedAt).TotalSeconds >= 10)
                {
                    status.Text = "Waiting for the session to end";
                    detail.Text = "The stop request was sent. If the mirror is still open, close its window.";
                }
            }
            else if ((DateTime.Now - started).TotalSeconds >= 2)
            {
                statusBadge.Text = "RUNNING";
                status.Text = "Mirror running";
                detail.Text = "If the mirror window has not opened, check its messages. Closing the mirror window ends the session.";
            }
        }

        private async void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            if (e.CloseReason == CloseReason.WindowsShutDown && !testInput)
                LogShutdown(shutdownGuard.Begin(Handle, ShutdownGuard.Needed(session != null, pcDialog != null, ExtremeSavings.Active(stateFolder), wifiHold.IsActive, steamLinkGuard.IsActive, ShutdownGuard.ExternalPcvrActive(stateFolder)), DateTime.UtcNow), false);
            if (pairBusy) { e.Cancel = true; StopPairWait(); detail.Text = firstUseDialog != null ? "Wait for the first-use operation to finish before closing." : "Wait for Wi-Fi pairing to finish before closing."; return; }
            if (recenterBusy || (settingsDialog != null && settingsDialog.IsOperationRunning))
            {
                e.Cancel = true;
                return;
            }
            if (pcDialog != null) {
                e.Cancel = true;
                pcParentCloseRequested = true;
                pcDialog.TraceHost("parent.closing", new { close_reason = e.CloseReason.ToString(), pending = pcDialog.HasPendingOperation });
                pcDialog.Close();
                return;
            }
            if (extremeClosing) { e.Cancel = true; ExtremeSecondClick(); return; }
            if (!allowClose && session == null && !closing && !testInput && ExtremeSavings.Active(stateFolder)) { e.Cancel = true; await CloseWithExtremeAsync(); return; }
            if (!allowClose && e.CloseReason == CloseReason.WindowsShutDown && session == null && !closing && !testInput && (wifiHold.IsActive || steamLinkGuard.IsActive)) { e.Cancel = true; closing = true; await Task.Run(delegate { StopBackgroundGuards(); }); allowClose = true; if (!IsDisposed) Close(); return; }
            if (!allowClose && closing) { e.Cancel = true; return; }
            if (allowClose || session == null) return;
            e.Cancel = true;
            if (closing) return;
            Process process = session;
            if (!RequestStop("main window closed")) return;
            closing = true;
            start.Enabled = false;
            stop.Enabled = false;
            status.Text = "Ending the session before closing…";
            detail.Text = "Restoring the headset; this usually takes 10 to 20 seconds.";
            bool exited = await Task.Run(delegate {
                // Ending a session normally takes 10 to 20 s (stop the helpers, restore the headset).
                try { return process.WaitForExit(30000); }
                catch (InvalidOperationException) { return true; }
            });
            if (!exited)
            {
                int pid = 0;
                try { pid = process.Id; } catch (InvalidOperationException) { }
                string warning = "A stop request was sent, but the helper has not ended after 30 seconds.\n\n" +
                    "Probable reason: the mirror window may still be open. Close it to end the session and release the headset. " +
                    "The stop request remains saved.\n\nHelper PID: " + pid + "\nLog:\n" + logPath;
                AppendLog("WARNING: helper still running when the launcher closed. PID: " + pid, true);
                if(!testInput)SessionWarning.Display(this,"Session still active",warning,null);
            }
            if (!testInput && ExtremeSavings.Active(stateFolder))
            {
                extremeClosing = true;
                ExtremeSavings.StopAsked = false;
                detail.Text = ExtremeSavings.Closing;
                try { await RunExtremeAsync("restore", true, 120000, true); }
                catch (Exception ex) { AppendLog("Extreme saving: " + ex.Message, true); }
                extremeClosing = false;
            }
            allowClose = true;
            Close();
        }

        // Not modal: the main window stays usable while the question is open, and closing it without choosing asks again next time.
        // CenterParent only works for modal windows: a window shown beside the main one is placed over it by hand.
        private void PlaceOver(Form child)
        {
            child.StartPosition = FormStartPosition.Manual;
            Rectangle area = Screen.FromControl(this).WorkingArea;
            int x = Left + (Width - child.Width) / 2, y = Top + (Height - child.Height) / 2;
            child.Location = new Point(Math.Max(area.Left, Math.Min(x, area.Right - child.Width)), Math.Max(area.Top, Math.Min(y, area.Bottom - child.Height)));
        }

        internal void OpenCompanion()
        {
            if (companionDialog != null) { companionDialog.Activate(); return; }
            CompanionDialog dialog = new CompanionDialog(appFolder, delegate { return usbPreferred; });

            companionDialog = dialog;
            dialog.Saved += delegate { if (!IsDisposed) { wifiHold.Update(appFolder, usbPreferred); steamLinkGuard.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); } };
            dialog.FormClosed += delegate { companionDialog = null; dialog.Dispose(); };
            PlaceOver(dialog);
            dialog.Show(this);
        }

        // The Manager as a window inside the headset: optional, installed or removed here.
        internal void OpenHubApp()
        {
            if (hubAppDialog != null) { hubAppDialog.Activate(); return; }
            HubAppDialog dialog = new HubAppDialog(appFolder, delegate { return usbPreferred; }, hubHelper);
            hubAppDialog = dialog;
            dialog.Changed += delegate { hubHelper.Soon(); };
            dialog.FormClosed += delegate { hubAppDialog = null; dialog.Dispose(); };
            PlaceOver(dialog);
            dialog.Show(this);
        }

        // Where the Manager's windows open; a PC-side choice, so it opens with or without a headset.
        internal void OpenWindowPlacement()
        {
            if (placementDialog != null) { placementDialog.Activate(); return; }
            WindowPlacementDialog dialog = new WindowPlacementDialog(appFolder);
            placementDialog = dialog;
            dialog.Saved += delegate { if (!IsDisposed && arranger != null) arranger.Reload(); };
            dialog.FormClosed += delegate { placementDialog = null; dialog.Dispose(); };
            PlaceOver(dialog);
            dialog.Show(this);
        }

        // What the Manager added to this PC outside its folder, listed and then removed.
        // Refused while a session or the PC VR window runs; the list is read when the window shows.
        internal void OpenPcTraces()
        {
            if (pcTracesDialog != null) { pcTracesDialog.Activate(); return; }
            PcTracesDialog dialog = new PcTracesDialog(appFolder, null, delegate { return session != null ? PcTraces.StopSession : pcDialog != null ? PcTraces.ClosePcVr : null; });
            pcTracesDialog = dialog;
            dialog.Removing += delegate { QuietForRemoval(true); };
            dialog.Removed += delegate(bool done) { if (!done) QuietForRemoval(false); };
            dialog.FormClosed += delegate { pcTracesDialog = null; dialog.Dispose(); };
            PlaceOver(dialog);
            dialog.Show(this);
        }

        private bool removalQuiet;
        private IDisposable hubQuiet;
        // From the start of Remove everything nothing of the Manager's own talks to the headset by itself, and once it is done it stays
        // so until the Manager closes: any of it would start again the connection program that was removed.
        private void QuietForRemoval(bool quiet)
        {
            if (IsDisposed || testInput) return;
            removalQuiet = quiet;
            if (quiet)
            {
                wifiHold.RequestStop(); steamLinkGuard.RequestStop(); panelsOffGuard.RequestStop();
                if (hubQuiet == null) hubQuiet = hubHelper.Pause(0);
                return;
            }
            if (hubQuiet != null) { hubQuiet.Dispose(); hubQuiet = null; }
            wifiHold.Update(appFolder, usbPreferred); steamLinkGuard.Update(appFolder, usbPreferred); hubHelper.Update(appFolder, usbPreferred); SyncPanelsOffGuard();
        }

        private void OnPcvrLinkStopping()
        {
            if (guestMirrorSession && session != null && !stopRequested)
                RequestStop("PC VR Direct disconnecting");
            // The mirror may have ended before Disconnect. Retire only its link-specific
            // message, so closing the PC VR window can restore the previous status.
            if (session == null && PcvrCoexistence.IsGuestLinkDetail(detail.Text)) {
                status.Text = PcvrOpenStatus;
                detail.Text = PcvrOpenDetail;
            }
        }

        // The main window's choices, read when PC VR Direct opens and again when it starts showing a game.
        private Pfdm.PcvrCandidate.SessionSettings CurrentPcvrSettings()
        {
            return new Pfdm.PcvrCandidate.SessionSettings { Wifi = connection.SelectedIndex == 1, SixDof = tracking6.Checked, Stereo = stereoView.Checked, Fps = fps.Value, PanelsOff = headsetScreenOff.Checked };
        }

        private async Task OpenPcvrAsync()
        {
            if (session != null && mouseSession && !guestMirrorSession && !closing && pcDialog == null) {
                // End the session first; the session-ended handler opens PC VR Direct once the headset is back as it was.
                startAfterStop = null; pcvrAfterStop = true;
                if (!stopRequested && !RequestStop("PC VR Direct")) { pcvrAfterStop = false; SetActive(true); return; }
                status.Text = "Ending the session, then opening PC VR Direct…";
                SetActive(true);
                return;
            }
            if (session != null || closing || recenterBusy || pairBusy || settingsDialog != null || pcDialog != null || RecoveryBlocked || powerReapplyBusy) return;
            if (!LeftoverAllowsStart(delegate { Task ignored = OpenPcvrAsync(); })) return;
            string workspace = Path.GetFullPath(Path.Combine(appFolder, ".."));
            FormWindowState previousState = WindowState;
            try {
                pcDialog = new Pfdm.PcvrCandidate.SessionForm(workspace, Pfdm.PcvrCandidate.Integration.AssetRoot(workspace),testInput,
                    CurrentPcvrSettings(), CurrentPcvrSettings);
                pcDialog.LinkStopping += OnPcvrLinkStopping;
                // Peek at the headset and Check in main window, in the PC VR window, act here.
                pcDialog.PeekAvailable = delegate { return start.Enabled; };
                pcDialog.PeekCaption = delegate { return start.Text; };
                pcDialog.PeekRequested = PeekFromPcvr;
                pcDialog.ShowMainRequested = ShowFromPcvr;
                pcDialog.RecoveryShortcutAvailable = delegate { return resetHotKeyAvailable; };
                pcDialog.UpdateShortcutsText();
                SyncPanelsOffGuard();
                AttachPcWindowToTray();
                SetActive(false);
                // Say why most of this window waits while the PC VR window is open (it is a window of its own: this one stays usable).
                pcStatusBefore = status.Text;
                pcDetailBefore = detail.Text;
                status.Text = PcvrOpenStatus;
                detail.Text = PcvrOpenDetail;
                // A window of its own, not a dialog: no owner, not modal, not topmost, so clicking the main window
                // brings it forward like any program. The PC form owns its heartbeat and its normal Stop and cleanup; this waits for it to close.
                DialogResult result;
                TaskCompletionSource<DialogResult> closed=new TaskCompletionSource<DialogResult>();
                pcDialog.FormClosed+=delegate {closed.TrySetResult(pcDialog.DialogResult);};
                pcDialog.Show();result=await closed.Task;
                pcDialog.TraceHost("parent.showdialog.return", new { dialog_result = result.ToString(), is_disposed = pcDialog.IsDisposed, visible = pcDialog.Visible, pending = pcDialog.HasPendingOperation });
                if (!pcDialog.IsDisposed && pcDialog.HasPendingOperation) {
                    pcDialog.RequestHostClose();
                    // Return to the normal Application.Run message loop; keep events/references and heartbeat alive until the existing Close35 path ends.
                    while (!pcDialog.IsDisposed && pcDialog.HasPendingOperation) await Task.Delay(50);
                }
            }
            catch (Exception error) { ShowFailure("Could not open PC VR games.\n\n" + error.Message); }
            finally {
                FinishPcvrWindow(previousState, delegate { BeginInvoke(new Action(Close)); });
            }
        }

        // Peek at the headset in the PC VR window: the same as Start mirroring here. Returns the sentence that says why
        // nothing started (the PC VR window shows it under its button), or null.
        private string PeekFromPcvr()
        {
            if (!start.Enabled) return null;
            StartMirroring();
            return session == null && !String.IsNullOrEmpty(status.Text) && status.Text.StartsWith("PC VR Direct", StringComparison.Ordinal) ? status.Text : null;
        }

        // Check in main window: brings this window forward, also when it was minimised.
        private void ShowFromPcvr()
        {
            if (closing || IsDisposed) return;
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Show(); Activate(); BringToFront();
        }

        private void FinishPcvrWindow(FormWindowState previousState, Action requestParentClose)
        {
            if (pcDialog != null) { pcDialog.LinkStopping -= OnPcvrLinkStopping; if (pcDialog.RequiresRecovery) commonRecoveryGate.Demand(); pcDialog.Dispose(); pcDialog = null; }
            if (guestMirrorSession && session != null && !stopRequested) RequestStop("PC VR Direct closed");
            SyncPanelsOffGuard();
            if (status.Text == PcvrOpenStatus) status.Text = pcStatusBefore ?? "";
            if (detail.Text == PcvrOpenDetail) detail.Text = pcDetailBefore ?? "";
            bool closeParent = pcParentCloseRequested;
            pcParentCloseRequested = false;
            if (!closeParent && WindowState == FormWindowState.Minimized) WindowState = previousState;
            string switchMode = pcvrSwitchMode; pcvrSwitchMode = null;
            if (switchMode != null && !closeParent && !closing && !RecoveryBlocked) {
                // A view-only mirror of the connection is stopping (above): the mode starts when it has ended; only if it is stopping
                // (otherwise a refused stop left the mode armed for a later, unrelated stop).
                if (session != null) { if (stopRequested) startAfterStop = switchMode; else status.Text = pcStatusBefore ?? ""; }
                else BeginInvoke((Action)delegate { if (session == null && pcDialog == null) StartMouseSession(switchMode); });
            } else if (switchMode != null) {
                // The mode does not start; the "Disconnecting PC VR, then starting" line must not stay.
                status.Text = pcStatusBefore ?? "";
                if (RecoveryBlocked) detail.Text = "Check what PC VR Direct put back first: click the \"Take back headset control\" button.";
            }
            SetActive(session != null);
            RefreshBattery();
            // Do not set allowClose here: OnFormClosing must still stop an active mirror session or restore Extreme Savings.
            if (closeParent) requestParentClose();
        }

        private static string ReadLogQuietly(string path)
        {
            try {
                if (String.IsNullOrEmpty(path) || !File.Exists(path)) return "";
                using (FileStream file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (StreamReader reader = new StreamReader(file, Encoding.UTF8, true))
                    return reader.ReadToEnd();
            } catch (IOException) { return ""; } catch (UnauthorizedAccessException) { return ""; }
        }

        // Pairing has a short result beside its button as well as full status/details below.
        // It does not show a message box or take focus, including through the test channel.
        private async Task PairWifiAsync()
        {
            if (session != null || closing || recenterBusy || pairBusy || settingsDialog != null || pcDialog != null || RecoveryBlocked || powerReapplyBusy) return;
            pairBusy = true;
            SyncPanelsOffGuard();
            SetPairFeedback("pairing");
            SetActive(false);
            statusBadge.Text = "PAIRING";
            status.Text = "Pairing Wi-Fi through the USB cable…";
            detail.Text = "Keep the USB cable connected until this line says it can be unplugged.";
            string helper = Path.Combine(appFolder, "StandaloneControl", "wifi_pairing.py");
            Dictionary<string, object> reply = null;
            string failure = null;
            try {
                reply = await Task.Run(delegate { return RunPairing(helper, delegate(string step) {
                    try { BeginInvoke((Action)delegate { if (IsDisposed || !pairBusy) return; detail.Text = step; SetPairFeedback(step.StartsWith(FirstUseDialog.HeadsetAsks, StringComparison.Ordinal) ? "asking" : "pairing"); }); } catch (InvalidOperationException) { }
                }); });
            } catch (Exception ex) { failure = ex.Message; }
            finally { pairBusy = false; SyncPanelsOffGuard(); }
            if (IsDisposed || Disposing) return;
            SetActive(session != null);
            if (reply != null && reply.ContainsKey("success") && reply["success"] is bool && (bool)reply["success"]) {
                Dictionary<string, object> result = reply.ContainsKey("result") ? reply["result"] as Dictionary<string, object> : null;
                string endpoint = result != null && result.ContainsKey("endpoint") ? Convert.ToString(result["endpoint"]) : "";
                bool switched = connection.SelectedIndex != 1;
                connection.SelectedIndex = 1;
                SetPairFeedback("ready");
                statusBadge.Text = "READY";
                status.Text = result != null && result.ContainsKey("message") ? Convert.ToString(result["message"]) : "Wi-Fi is working again; you can unplug the cable.";
                detail.Text = "The headset answered over Wi-Fi at " + endpoint + " and its serial number was confirmed." + (switched ? " Connection is now set to Wi-Fi." : "");
                return;
            }
            if (failure == null) failure = reply != null && reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "The pairing helper gave no answer.";
            bool refused = reply != null && reply.ContainsKey("refused") && reply["refused"] is bool && (bool)reply["refused"];
            string reason = reply != null && reply.ContainsKey("reason") ? Convert.ToString(reply["reason"]) : "failed";
            SetPairFeedback(reason);
            pairFeedback.AccessibleDescription = failure;
            statusBadge.Text = "CHECK REQUIRED";
            // Keep the headline short so it fits at 1280x671 without ellipsis; put full reason + recovery guidance in detail.
            if (refused && reason == "busy") {
                bool stale = IsStaleReservation();
                status.Text = stale ? "Wi-Fi pairing blocked by a stale session lock." : "Wi-Fi pairing did not start: headset is busy.";
                detail.Text = stale
                    ? "A previous session left a lock file. Click the \"Take back headset control\" button to clear it."
                    : failure + " If no session is running, click the \"Take back headset control\" button.";
            } else {
                int end = failure.IndexOf(". ", StringComparison.Ordinal);
                status.Text = (refused ? "Wi-Fi pairing did not start: " : "Wi-Fi pairing did not finish: ") + (end > 0 ? failure.Substring(0, end + 1) : failure);
                detail.Text = end > 0 ? failure.Substring(end + 2) : "";
            }
        }

        private void PairWifiByCode()
        {
            if (session != null || closing || recenterBusy || pairBusy || settingsDialog != null || pcDialog != null || RecoveryBlocked || powerReapplyBusy) return;
            pairBusy = true;
            SyncPanelsOffGuard();
            SetActive(false);
            try
            {
                using (WifiCodePairingDialog dialog = new WifiCodePairingDialog(appFolder))
                {
                    if (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        bool switched = connection.SelectedIndex != 1;
                        connection.SelectedIndex = 1;
                        SetPairFeedback("code_ready");
                        statusBadge.Text = "READY";
                        status.Text = String.IsNullOrEmpty(dialog.PairedMessage) ? "Wi-Fi is paired and working." : dialog.PairedMessage;
                        detail.Text = "The headset answered over Wi-Fi at " + dialog.PairedEndpoint + " and its serial number was confirmed." + (switched ? " Connection is now set to Wi-Fi." : "");
                    }
                }
            }
            finally
            {
                pairBusy = false;
                SyncPanelsOffGuard();
                if (!IsDisposed && !Disposing) SetActive(session != null);
            }
        }

        private bool busyForHeadsetOptions()
        {
            return session != null || closing || recenterBusy || pairBusy || settingsDialog != null || pcDialog != null || RecoveryBlocked || powerReapplyBusy;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint desiredAccess, bool inheritHandle, int processId);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetProcessTimes(IntPtr processHandle, out long creationTime, out long exitTime, out long kernelTime, out long userTime);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr handle);

        private void StopBackgroundGuards()
        {
            try { Task.WaitAll(new Task[] { Task.Run(delegate { wifiHold.Dispose(); }), Task.Run(delegate { steamLinkGuard.Dispose(); }), Task.Run(delegate { panelsOffGuard.Dispose(); }), Task.Run(delegate { hubHelper.Dispose(); }) }, 25000); }
            catch (Exception) { wifiHold.Dispose(); steamLinkGuard.Dispose(); panelsOffGuard.Dispose(); hubHelper.Dispose(); }
        }

        internal static bool TryGetInt64(Dictionary<string, object> data, string key, out long value)
        {
            value = 0;
            object raw;
            if (data == null || !data.TryGetValue(key, out raw) || raw == null || raw is bool) return false;
            if (raw is int) { value = (int)raw; return true; }
            if (raw is long) { value = (long)raw; return true; }
            return false;
        }

        internal static bool IsProcessInstanceAlive(int pid, long createdTicks)
        {
            if (pid <= 0 || createdTicks <= 0) return false;
            IntPtr handle = OpenProcess(0x00101000, false, pid);
            if (handle == IntPtr.Zero)
            {
                int err = Marshal.GetLastWin32Error();
                if (err == 87) return false; // ERROR_INVALID_PARAMETER: PID does not exist
                return true; // Fail safe: cannot confirm dead
            }
            try
            {
                long created, exitT, kernelT, userT;
                if (!GetProcessTimes(handle, out created, out exitT, out kernelT, out userT)) return true;
                if (created != createdTicks) return false;
                return WaitForSingleObject(handle, 0) == 258; // WAIT_TIMEOUT -> still running
            }
            finally { CloseHandle(handle); }
        }

        // Matches reset_control.dead_reserved_session(): only reports stale when project, session id,
        // recorded (pid, created_ticks) AND owner (owner_pid, owner_created_ticks) are confirmed gone.
        private bool IsStaleReservation()
        {
            try
            {
                string lockFile = Path.Combine(stateFolder, "headset-reserva.json");
                if (!File.Exists(lockFile)) return false;
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                TimeSpan age = DateTime.UtcNow - File.GetLastWriteTimeUtc(lockFile);
                Dictionary<string, object> data = null;
                try { data = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(lockFile, Encoding.UTF8)); }
                catch (ArgumentException) { } catch (InvalidOperationException) { }
                // No record in it: the PC lost power while Windows was writing it (reset_control.unreadable_reservation).
                if (data == null) return age > TimeSpan.FromMinutes(1);
                object projObj, sidObj;
                if (!data.TryGetValue("projeto", out projObj) || !"PDFM_MANAGER".Equals(projObj)) return false;
                if (!data.TryGetValue("sessao", out sidObj) || !(sidObj is string)) return false;
                string sid = (string)sidObj;
                // A Wi-Fi pairing's own leftover counts too: reset_control.dead_reserved_session.
                if (!System.Text.RegularExpressions.Regex.IsMatch(sid, @"\A(?:standalone|wifi-pairing|reset)-[0-9a-f]{32}\z")) return false;
                // So does a Take back that was cut short; an earlier version did not say which process it was.
                if (sid.StartsWith("reset-", StringComparison.Ordinal) && !data.ContainsKey("pid") && !data.ContainsKey("created_ticks")) return age > TimeSpan.FromMinutes(15);
                long pidLong, createdTicks;
                if (!TryGetInt64(data, "pid", out pidLong) || !TryGetInt64(data, "created_ticks", out createdTicks)) return false;
                if (pidLong <= 0 || pidLong > int.MaxValue || createdTicks <= 0) return false;
                if (IsProcessInstanceAlive((int)pidLong, createdTicks)) return false;
                string ownerReady = Path.Combine(stateFolder, sid, "owner", "ready.json");
                if (File.Exists(ownerReady))
                {
                    Dictionary<string, object> ownerData = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(ownerReady, Encoding.UTF8));
                    if (ownerData == null) return false;
                    long ownerPid, ownerCreated;
                    if (TryGetInt64(ownerData, "owner_pid", out ownerPid) && TryGetInt64(ownerData, "owner_created_ticks", out ownerCreated)
                        && ownerPid > 0 && ownerPid <= int.MaxValue && ownerCreated > 0
                        && IsProcessInstanceAlive((int)ownerPid, ownerCreated))
                        return false;
                }
                return true;
            }
            catch (Exception) { return false; }
        }

        // Consumes StandaloneControl/power_reapply.py's state file (power-mode-reapply.json -> last.serial/boot/profile)
        // and displays a mode only when confirmed for the current headset serial and boot.
        private string ActivePowerModeLabel(string serial, string boot)
        {
            try
            {
                if (String.IsNullOrEmpty(serial) || String.IsNullOrEmpty(boot)) return "";
                string path = Path.Combine(stateFolder, "power-mode-reapply.json");
                if (!File.Exists(path)) return "";
                Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                if (data == null || !data.ContainsKey("last")) return "";
                Dictionary<string, object> last = data["last"] as Dictionary<string, object>;
                if (last == null) return "";
                object serialObj, bootObj, profileObj;
                if (!last.TryGetValue("serial", out serialObj) || Convert.ToString(serialObj) != serial) return "";
                if (!last.TryGetValue("boot", out bootObj) || Convert.ToString(bootObj) != boot) return "";
                if (last.TryGetValue("profile", out profileObj) && profileObj != null)
                {
                    string profile = Convert.ToString(profileObj);
                    if (profile == "default") return " · Default";
                    if (profile == "eco") return " · Eco";
                    if (profile == "ultra_eco") return " · Ultra eco";
                }
                if (last.ContainsKey("values") || last.ContainsKey("custom")) return " · Custom";
                return "";
            }
            catch (Exception) { return ""; }
        }

        private void MirrorForPowerMode(string profile)
        {
            if (IsDisposed) return;
            int wanted = LauncherVideo.MirrorForPowerMode(profile, mirrorChoice.SelectedIndex);
            if (wanted == mirrorChoice.SelectedIndex) return;
            mirrorChoice.SelectedIndex = wanted;
            if (session == null) detail.Text = LauncherVideo.CleanForUltraEco;
        }

        private void SetPairFeedback(string reason)
        {
            pairFeedback.Text = PairWifiFeedback.Text(reason);
            pairFeedback.AccessibleDescription = pairFeedback.Text;
        }

        private volatile string pairStopFile;

        /// <summary>The person closed the guide or the Manager: end the wait for the answer in the headset. Every other step still finishes on its own.</summary>
        private void StopPairWait()
        {
            string file = pairStopFile;
            if (file == null) return;
            try { Directory.CreateDirectory(stateFolder); File.WriteAllText(file, ""); }
            catch (IOException) { } catch (UnauthorizedAccessException) { }
        }

        private Dictionary<string, object> RunPairing(string helper, Action<string> progress)
        {
            string stop = Path.Combine(stateFolder, "wifi-pairing-" + Guid.NewGuid().ToString("N") + ".stop");
            pairStopFile = stop;
            try { return RunPairing(helper, stop, progress); }
            finally { pairStopFile = null; try { File.Delete(stop); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
        }

        private Dictionary<string, object> RunPairing(string helper, string stop, Action<string> progress)
        {
            ProcessStartInfo info = new ProcessStartInfo {
                FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + Quote(helper) + " --action pair --stop-file " + Quote(stop),
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
            JavaScriptSerializer json = new JavaScriptSerializer();
            StringBuilder log = new StringBuilder("Wi-Fi pairing by USB: " + DateTimeOffset.Now.ToString("o") + Environment.NewLine);
            Dictionary<string, object> last = null;
            using (Process process = Process.Start(info))
            // The helper bounds every ADB call, its wait for the answer in the headset (90 s) and the resolver (55 s); this only stops a helper that hangs.
            using (new System.Threading.Timer(delegate { try { process.Kill(); } catch (Exception) { } }, null, 270000, Timeout.Infinite))
            {
                Task<string> errors = process.StandardError.ReadToEndAsync();
                string line;
                while ((line = process.StandardOutput.ReadLine()) != null) {
                    log.AppendLine(line);
                    Dictionary<string, object> item;
                    try { item = json.Deserialize<Dictionary<string, object>>(line); } catch (ArgumentException) { continue; }
                    if (item == null) continue;
                    if (item.ContainsKey("progress")) progress(Convert.ToString(item["progress"]));
                    else if (item.ContainsKey("success")) last = item;
                }
                process.WaitForExit();
                errors.Wait(2000);
                if (errors.IsCompleted && !String.IsNullOrWhiteSpace(errors.Result)) log.AppendLine("[error] " + errors.Result.Trim());
            }
            try { Directory.CreateDirectory(stateFolder); File.WriteAllText(Path.Combine(stateFolder, "wifi-pairing.log"), log.ToString(), new UTF8Encoding(true)); }
            catch (IOException) { } catch (UnauthorizedAccessException) { }
            if (last == null) throw new InvalidOperationException("The pairing helper gave no readable answer. See HeadsetLauncher\\state\\wifi-pairing.log.");
            return last;
        }

        private void ShowFailure(string message)
        {
            statusBadge.Text = "CHECK REQUIRED";
            status.Text = "A check is required";
            if(!testInput)SessionWarning.Display(this,"A check is required",message,session != null ? logPath : null);
        }

        // The running Headset Care session (warm-up), found as pfdm.ps1 finds it: the reservation names a standalone
        // session whose session.json has mode warmup or panels_on and no "ended". Returns its mode after asking it to stop.
        internal static string RequestCareStop(string stateFolder)
        {
            try
            {
                string reservation = Path.Combine(stateFolder, "headset-reserva.json");
                if (!File.Exists(reservation)) return null;
                JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
                Dictionary<string, object> held = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(reservation));
                object sessionId;
                if (held == null || !held.TryGetValue("sessao", out sessionId) || !(sessionId is string)) return null;
                string name = (string)sessionId;
                if (!System.Text.RegularExpressions.Regex.IsMatch(name, "^standalone-[0-9a-f]{32}$")) return null;
                string folder = Path.Combine(stateFolder, name), meta = Path.Combine(folder, "session.json");
                if (!File.Exists(meta)) return null;
                Dictionary<string, object> info = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(meta));
                object mode, ended;
                if (info == null || !info.TryGetValue("mode", out mode)) return null;
                string careMode = Convert.ToString(mode);
                if (careMode != "warmup" && careMode != "panels_on") return null;
                if (info.TryGetValue("ended", out ended) && ended != null) return null;
                File.WriteAllText(Path.Combine(folder, "stop.request"), "stop", new UTF8Encoding(false));
                return careMode;
            }
            catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { } catch (InvalidOperationException) { }
            return null;
        }

        // A question the headset's Home shows and nobody answered: its title, or null.
        internal static string HeadsetQuestion(Dictionary<string, object> result)
        {
            object value;
            if (result == null || !result.TryGetValue("headset_question", out value)) return null;
            Dictionary<string, object> question = value as Dictionary<string, object>;
            object title;
            return question != null && question.TryGetValue("title", out title) && title is string ? (string)title : null;
        }

        // A question's button names, as the headset sends them, or an empty list.
        internal static List<string> HeadsetQuestionButtons(Dictionary<string, object> result)
        {
            List<string> names = new List<string>(); object value, buttons;
            if (result != null && result.TryGetValue("headset_question", out value) && value is Dictionary<string, object> && ((Dictionary<string, object>)value).TryGetValue("buttons", out buttons) && buttons is System.Collections.IEnumerable)
                foreach (object name in (System.Collections.IEnumerable)buttons) { string text = Convert.ToString(name); if (!String.IsNullOrWhiteSpace(text) && text.IndexOf('"') < 0) names.Add(text); }
            return names;
        }

        private void HideHeadsetQuestion()
        {
            appCatalog.HeadsetQuestionShown(null);
            HideQuestionButtons();
        }

        private void HideQuestionButtons()
        {
            clearQuestion.Visible = false; foreach (Button answer in answerQuestion) answer.Visible = false;
            int asked = batteryLine.Text.IndexOf(" · The headset is asking: ", StringComparison.Ordinal); if (asked >= 0) batteryLine.Text = batteryLine.Text.Substring(0, asked); batteryLine.Parent.PerformLayout();
        }

        private async Task ClearHeadsetQuestionAsync(string button = null)
        {
            clearQuestion.Enabled = false; foreach (Button answer in answerQuestion) answer.Enabled = false;
            string before = status.Text;
            status.Text = button == null ? "Clearing the headset's question…" : "Answering the headset's question: " + button + "…";
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "headset_question.py")) + (button == null ? " --action clear" : " --action answer --button " + Quote(button)),
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        string output = process.StandardOutput.ReadToEnd();
                        if (!process.WaitForExit(60000)) return null;
                        errors.Wait(2000);
                        return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                    }
                });
                object ok, error;
                if (reply != null && reply.TryGetValue("success", out ok) && ok is bool && (bool)ok)
                {
                    object res; bool restarted = reply.TryGetValue("result", out res) && res is Dictionary<string, object> && ((Dictionary<string, object>)res).ContainsKey("home_restarted") && Equals(((Dictionary<string, object>)res)["home_restarted"], true);
                    object notice;
                    if (res is Dictionary<string, object> && ((Dictionary<string, object>)res).TryGetValue("notice", out notice) && notice is string)
                    {
                        HideHeadsetQuestion();
                        status.Text = (string)notice;
                        AppendLog(status.Text, false);
                        return;
                    }
                    status.Text = button != null ? "Answered the headset's question: " + button + "." : restarted ? "Cleared the headset's question; its Home restarted." : "Cleared the headset's question.";
                    HideHeadsetQuestion();
                    AppendLog(button != null ? "Answered the headset's question: " + button + (restarted ? " (Home restarted)." : ".") : restarted ? "Cleared the headset's question (Home restarted)." : "Cleared the headset's question (hidden, no Home restart).", false);
                }
                else status.Text = reply != null && reply.TryGetValue("error", out error) ? Convert.ToString(error) : "The headset's question could not be cleared.";
            }
            catch (Exception ex) { status.Text = ex.Message; }
            finally { clearQuestion.Enabled = true; foreach (Button answer in answerQuestion) answer.Enabled = true; if (status.Text.StartsWith("Clearing the headset's question…", StringComparison.Ordinal) || status.Text.StartsWith("Answering the headset's question", StringComparison.Ordinal)) status.Text = before; }
        }

        internal static string BatteryText(Dictionary<string, object> result)
        {
            if (result == null || !result.ContainsKey("headset")) return null;
            Dictionary<string, object> headset = (Dictionary<string, object>)result["headset"];
            string state = Convert.ToString(headset["state"]);
            // On a computer's USB port Android says "charging" while the level falls; the advice after the number says what happens.
            bool pcUsb = headset.ContainsKey("pc_usb") && Convert.ToBoolean(headset["pc_usb"]);
            bool external = headset.ContainsKey("external_power") && Convert.ToBoolean(headset["external_power"]);
            // On the charger but not charging (the charge limit) it said only "Headset 80%", as if unplugged.
            string text = "Headset " + Convert.ToInt32(headset["percent"]) + "%" + ((state == "charging" && !pcUsb) || state == "full" ? " · " + state : external && !pcUsb ? " · on the charger" : "");
            Dictionary<string, object> controllers = result.ContainsKey("controllers") ? result["controllers"] as Dictionary<string, object> : null;
            if (controllers != null)
            {
                List<string> sides = new List<string>();
                foreach (string side in new string[] { "left", "right" })
                    if (controllers.ContainsKey(side)) sides.Add((side == "left" ? "L " : "R ") + Convert.ToInt32(((Dictionary<string, object>)controllers[side])["percent"]) + "%");
                if (sides.Count > 0) text += " · Controllers " + String.Join(" ", sides.ToArray());
            }
            return text;
        }

        // Amber under 40 %, red under 30 %. Below 40 % without external power no new session starts.
        // On this PC's USB port the line is red from 40 % and mirror and control sessions stop at 25 % (PC VR goes on).
        internal static int BatteryAlarm(Dictionary<string, object> result)
        {
            if (result == null || !result.ContainsKey("headset")) return 0;
            Dictionary<string, object> headset = (Dictionary<string, object>)result["headset"];
            int percent = Convert.ToInt32(headset["percent"]);
            if (headset.ContainsKey("pc_usb") && Convert.ToBoolean(headset["pc_usb"])) return percent < 40 ? 2 : 0;
            int level = percent < 30 ? 2 : percent < 40 ? 1 : 0;
            return ChargingSlowly(headset) || OptionalFlag(headset, "slow_charging_profile") == true ? Math.Max(1, level) : level;
        }

        internal static bool ChargingSlowly(Dictionary<string, object> headset)
        {
            object value;
            return headset != null && headset.TryGetValue("charging_slowly", out value) && value is bool && (bool)value;
        }

        internal static string BatteryAdvice(Dictionary<string, object> result)
        {
            int alarm = BatteryAlarm(result);
            if (result == null || !result.ContainsKey("headset")) return "";
            Dictionary<string, object> headset = (Dictionary<string, object>)result["headset"];
            // A computer's USB port gives about 4.5 W and the headset uses 15 W or more: the level falls in every mode.
            if (headset.ContainsKey("pc_usb") && Convert.ToBoolean(headset["pc_usb"]))
                return alarm == 2 ? " · put it on its charger: on USB, mirror and control stop at 25 %" : " · on this PC's USB port: the battery still goes down";
            // The charger can get stuck in its slow regime; only a new plug-in changes it.
            if (ChargingSlowly(headset)) return " · Charging slowly: unplug the cable and plug it in again";
            if (OptionalFlag(headset, "slow_charging_profile") == true) return " · Slow charging profile detected";
            if (alarm == 0) return "";
            bool powered = headset.ContainsKey("external_power") && Convert.ToBoolean(headset["external_power"]);
            if (powered) return alarm == 2 ? " · low, charging" : "";
            return alarm == 2 ? " · charge it now" : " · charge it soon; sessions need power below 40 %";
        }

        private static bool? OptionalFlag(Dictionary<string, object> map, string key)
        {
            object value;
            return map != null && map.TryGetValue(key, out value) && value is bool ? (bool?)(bool)value : null;
        }

        // Say whether the headset is on your head and whether its displays are on, not just 'awake'.
        internal static string HeadsetStateText(Dictionary<string, object> result)
        {
            object raw;
            Dictionary<string, object> state = result != null && result.TryGetValue("headset_state", out raw) ? raw as Dictionary<string, object> : null;
            if (state == null) return "";
            bool? awake = OptionalFlag(state, "awake");
            bool? displaysOn = OptionalFlag(state, "displays_on");
            bool? onHead = OptionalFlag(state, "on_head");
            string presence = onHead == true ? "Presence ON" : onHead == false ? "Presence OFF" : "Presence unknown";
            if (awake == false) return presence + " · Asleep";
            if (displaysOn.HasValue) return presence + (displaysOn.Value ? " · Displays ON" : " · Displays OFF");
            return onHead.HasValue ? presence : "";
        }

        internal static bool HeadsetTrackingLost(Dictionary<string, object> result)
        {
            object raw;
            Dictionary<string, object> info = result != null && result.TryGetValue("tracking_lost", out raw) ? raw as Dictionary<string, object> : null;
            return OptionalFlag(info, "lost") == true;
        }

        internal static string TrackingLostKey(Dictionary<string, object> result)
        {
            if (!HeadsetTrackingLost(result)) return null;
            Dictionary<string, object> info = result["tracking_lost"] as Dictionary<string, object>;
            string serial, boot;
            string bootKey = PowerReapply.BootKey(result, out serial, out boot) ?? "";
            object reasonObj;
            string reason = info != null && info.TryGetValue("reason", out reasonObj) ? Convert.ToString(reasonObj) : "";
            if (reason == "guardian_frame")
                return bootKey + ":guardian_frame";
            object since;
            if (info != null && info.TryGetValue("since_epoch", out since) && since != null)
                return bootKey + ":" + Convert.ToDouble(since, System.Globalization.CultureInfo.InvariantCulture).ToString("F1", System.Globalization.CultureInfo.InvariantCulture);
            return bootKey + ":" + (String.IsNullOrEmpty(reason) ? "lost" : reason);
        }

        internal static double? HeadsetTrackingAutoRepairWait(Dictionary<string, object> result)
        {
            if (!HeadsetTrackingLost(result)) return null;
            Dictionary<string, object> info = result["tracking_lost"] as Dictionary<string, object>;
            object raw;
            if (info == null || !info.TryGetValue("auto_repair_wait", out raw) || raw == null) return null;
            try
            {
                double wait = Convert.ToDouble(raw, System.Globalization.CultureInfo.InvariantCulture);
                return wait >= 0.0 ? (double?)wait : null;
            }
            catch (Exception) { return null; }
        }

        internal static bool HeadsetTrackingAutoRepairEnabled(Dictionary<string, object> result)
        {
            if (!HeadsetTrackingLost(result)) return false;
            Dictionary<string, object> info = result["tracking_lost"] as Dictionary<string, object>;
            return OptionalFlag(info, "auto_repair_enabled") == true;
        }

        internal static double? AutoFixTrackingDelaySeconds(Dictionary<string, object> result, HashSet<string> alreadyTried, bool idle)
        {
            if (!idle || result == null || result.ContainsKey("busy") || !HeadsetTrackingLost(result)) return null;
            if (!HeadsetTrackingAutoRepairEnabled(result)) return null;
            string key = TrackingLostKey(result);
            if (key != null && alreadyTried != null && alreadyTried.Contains(key)) return null;
            return HeadsetTrackingAutoRepairWait(result);
        }

        internal static bool TrackingRepairVerified(Dictionary<string, object> res)
        {
            return OptionalFlag(res, "repaired") == true && OptionalFlag(res, "verified") == true &&
                OptionalFlag(res, "loss_cleared") == true;
        }

        internal static bool TrackingFixAvailable(Dictionary<string, object> result)
        {
            return HeadsetTrackingLost(result) || OptionalFlag(result, "tracking_restore_pending") == true;
        }

        internal static string TrackingStatusText(bool lost, string notice)
        {
            if (!String.IsNullOrEmpty(notice)) return notice;
            return lost ? "Headset lost tracking" : "";
        }

        private bool IsIdleForTrackingFix()
        {
            return !closing && !IsDisposed && session == null && pcDialog == null && settingsDialog == null
                && firstUseDialog == null && !recenterBusy && !pairBusy && !powerReapplyBusy
                && !extremeBusy && !RecoveryBlocked;
        }

        internal static void ClearCachedTrackingLost(Dictionary<string, object> lastBatteryResult, HashSet<string> tried, string key)
        {
            // The rolling frame window shares a key until the end of this episode is confirmed.
            if (key != null && key.EndsWith(":guardian_frame", StringComparison.Ordinal)) tried.Remove(key);
            if (lastBatteryResult != null && lastBatteryResult.ContainsKey("tracking_lost"))
                lastBatteryResult.Remove("tracking_lost");
            if (lastBatteryResult != null) lastBatteryResult.Remove("tracking_restore_pending");
        }

        private void ScheduleTrackingAutoTimer(string key, double waitSeconds)
        {
            if (testInput || IsDisposed || trackingAutoTimer == null) return;
            trackingAutoPendingKey = key;
            trackingAutoTimer.Stop();
            trackingAutoTimer.Interval = Math.Max(500, Math.Min(120000, (int)Math.Ceiling(waitSeconds * 1000.0) + 500));
            trackingAutoTimer.Start();
        }

        // True when the last reading says the headset is asleep (the power service, not only its displays).
        internal static bool HeadsetAsleep(Dictionary<string, object> result)
        {
            object raw;
            Dictionary<string, object> state = result != null && result.TryGetValue("headset_state", out raw) ? raw as Dictionary<string, object> : null;
            return OptionalFlag(state, "awake") == false;
        }

        // Wake headset: the wake key only, through headset_battery.py --action wake. No session, no
        // reservation and no setting, so it also works while PC VR Direct holds the headset.
        private async Task WakeHeadsetAsync()
        {
            if (wakeBusy || closing || IsDisposed) return;
            wakeBusy = true;
            wakeGeneration++;
            wakeHeadset.Visible = false; batteryLine.Parent.PerformLayout();
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable,
                        Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "headset_battery.py")) + " --action wake",
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder
                    };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        Task<string> reading = process.StandardOutput.ReadToEndAsync();
                        if (!process.WaitForExit(60000)) { try { process.Kill(); } catch (Exception) { } return null; }
                        errors.Wait(2000);
                        if (!reading.Wait(2000)) return null;
                        return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(reading.Result);
                    }
                });
                if (IsDisposed) return;
                object okObj, resObj, errObj;
                Dictionary<string, object> res = reply != null && reply.TryGetValue("success", out okObj) && okObj is bool && (bool)okObj && reply.TryGetValue("result", out resObj) ? resObj as Dictionary<string, object> : null;
                bool awake = OptionalFlag(res, "awake") == true;
                // The power reply supersedes the old sleep state. It cannot
                // confirm panel power or presence, so wait for fresh readings.
                if (awake && HeadsetAsleep(lastBatteryResult))
                {
                    lastBatteryResult.Remove("headset_state");
                    ShowBatteryLine(lastBatteryResult);
                }
                string said = awake ? AwakeMessage : res != null ? "The headset did not wake up. Press its power button." :
                    (reply != null && reply.TryGetValue("error", out errObj) ? "Wake headset: " + Convert.ToString(errObj) : "The headset did not answer.");
                AppendLog(said, !awake);
                if (session == null)
                {
                    status.Text = said;
                    detail.Text = "";
                    if (awake)
                    {
                        object value;
                        int seconds = res.TryGetValue("screen_off_ms", out value) ? Convert.ToInt32(value) / 1000 : 0;
                        bool early = OptionalFlag(res, "ac_power") == true && PanelsGuardMayRun() && HeadsetCareState.PanelsAlwaysOff(appFolder);
                        if (early && seconds > 20) detail.Text = "On charger without presence: screens off in about 20 seconds.";
                        else if (seconds > 0) detail.Text = "Screen timeout: " + (seconds == 60 ? "1 minute" : seconds % 60 == 0 ? (seconds/60) + " minutes" : seconds + " seconds") + ".";
                        wakeWatchUntil = DateTime.UtcNow.AddSeconds(80);
                        batteryTimer.Interval = 5000;
                    }
                }
            }
            catch (Exception ex)
            {
                if (!IsDisposed && session == null) status.Text = ex.Message;
                AppendLog("Wake headset: " + ex.Message, true);
            }
            finally
            {
                wakeBusy = false;
                if (!IsDisposed) RefreshBattery();
            }
        }

        private async Task FixLostTrackingAsync(bool auto)
        {
            if (trackingAutoTimer != null) trackingAutoTimer.Stop();
            if (trackingFixBusy || closing || IsDisposed) return;
            if (!IsIdleForTrackingFix())
            {
                if (!auto) status.Text = "The headset is in use; nothing was changed.";
                return;
            }
            string key = TrackingLostKey(lastBatteryResult);
            trackingFixBusy = true;
            SyncPanelsOffGuard();
            trackingFixNotice = "Fixing lost tracking\u2026";
            if (lastBatteryResult != null) ShowBatteryLine(lastBatteryResult);
            else { fixTracking.Visible = false; batteryLine.Text = trackingFixNotice; batteryLine.Parent.PerformLayout(); }
            string beforeStatus = status.Text;
            if (!auto && session == null) status.Text = "Fixing headset tracking\u2026";
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable,
                        Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "headset_battery.py")) + " --action fix-tracking" + (auto ? " --auto" : ""),
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder
                    };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        Task<string> reading = process.StandardOutput.ReadToEndAsync();
                        // The worker bounds its ADB calls and owns restoration and reservation release.
                        process.WaitForExit();
                        errors.Wait(2000);
                        if (!reading.Wait(2000)) return null;
                        return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(reading.Result);
                    }
                });
                if (IsDisposed) return;
                object okObj, resObj, errObj;
                if (reply != null && reply.TryGetValue("success", out okObj) && okObj is bool && (bool)okObj)
                {
                    Dictionary<string, object> res = reply.TryGetValue("result", out resObj) ? resObj as Dictionary<string, object> : null;
                    bool repaired = TrackingRepairVerified(res);
                    object skippedObj = null, reasonObj = null, waitObj = null;
                    if (res != null) { res.TryGetValue("skipped", out skippedObj); res.TryGetValue("reason", out reasonObj); res.TryGetValue("wait_seconds", out waitObj); }
                    string skipped = Convert.ToString(skippedObj) ?? "";
                    string reason = Convert.ToString(reasonObj) ?? "";
                    if (repaired)
                    {
                        if (key != null && !key.EndsWith(":guardian_frame", StringComparison.Ordinal)) trackingAutoTried.Add(key);
                        ClearCachedTrackingLost(lastBatteryResult, trackingAutoTried, key);
                        trackingFixNotice = auto ? "Fixed lost tracking automatically" : "Fixed lost tracking";
                        AppendLog(trackingFixNotice + ".", false);
                        if (!auto && session == null) status.Text = "Fixed headset tracking.";
                    }
                    else if (skipped == "not_lost")
                    {
                        ClearCachedTrackingLost(lastBatteryResult, trackingAutoTried, key);
                        trackingFixNotice = "";
                        AppendLog("Headset tracking already recovered.", false);
                        if (!auto && session == null) status.Text = "Headset tracking already recovered.";
                    }
                    else if (skipped == "too_recent" && waitObj != null)
                    {
                        trackingFixNotice = "";
                        double wait = Convert.ToDouble(waitObj, System.Globalization.CultureInfo.InvariantCulture);
                        ScheduleTrackingAutoTimer(key, wait);
                    }
                    else
                    {
                        if ((skipped == "intentional_3dof" || skipped == "not_confirmed") && key != null) trackingAutoTried.Add(key);
                        trackingFixNotice = "";
                        if (!auto && session == null) status.Text = reason.Length > 0 ? reason : "Tracking was left as it is.";
                        if (reason.Length > 0) AppendLog("Fix tracking: " + reason, false);
                    }
                }
                else
                {
                    string err = reply != null && reply.TryGetValue("error", out errObj) ? Convert.ToString(errObj) : "Headset tracking could not be fixed.";
                    trackingFixNotice = "";
                    if (!auto && session == null) status.Text = err;
                    AppendLog("Fix tracking: " + err, true);
                }
            }
            catch (Exception ex)
            {
                trackingFixNotice = "";
                if (!IsDisposed && !auto && session == null) status.Text = ex.Message;
                AppendLog("Fix tracking: " + ex.Message, true);
            }
            finally
            {
                trackingFixBusy = false;
                SyncPanelsOffGuard();
                if (!IsDisposed)
                {
                    if (!auto && session == null && status.Text == "Fixing headset tracking\u2026") status.Text = beforeStatus;
                    if (lastBatteryResult != null) ShowBatteryLine(lastBatteryResult);
                    else { fixTracking.Visible = false; if (batteryLine.Text == "Fixing lost tracking\u2026") batteryLine.Text = ""; batteryLine.Parent.PerformLayout(); }
                }
            }
        }

        // The battery line from one reading; also redrawn when extreme saving's suffix changes.
        object lastKnownQuestion;   // the headset_question of the last battery reading whose question read worked
        private bool ShowBatteryLine(Dictionary<string,object> result)
        {
            string text=BatteryText(result);
            if(text==null)return false;
            string untested=UntestedFirmware.Reported(result);
            string bSerial, bBoot;
            PowerReapply.BootKey(result, out bSerial, out bBoot);
            string modeSuffix = ActivePowerModeLabel(bSerial, bBoot);
            // A question read that failed says nothing about the question; keep the last one read until a read works.
            if(OptionalFlag(result,"headset_question_unknown")==true){
                Dictionary<string,object> kept=new Dictionary<string,object>(result);
                if(lastKnownQuestion!=null)kept["headset_question"]=lastKnownQuestion;else kept.Remove("headset_question");
                result=kept;
            }else{object read;lastKnownQuestion=result.TryGetValue("headset_question",out read)?read:null;}
            // Control owns the buttons, but the app catalogue still needs the actual question.
            string question=HeadsetQuestion(result);
            string asking=mouseSession && session!=null ? null : question;
            string stateSuffix = HeadsetStateText(result);
            bool lostTracking = HeadsetTrackingLost(result);
            if(!lostTracking && !trackingFixBusy && trackingAutoTimer != null) trackingAutoTimer.Stop();
            string trackingText = TrackingStatusText(lostTracking, trackingFixNotice);
            if (!trackingFixBusy && OptionalFlag(result, "tracking_restore_pending") == true)
                trackingText = "6DoF off. Press the \"Fix tracking\" button to turn it on.";
            string prevBatteryText = batteryLine.Text;
            batteryLine.Text=text+hubHelper.UpdateNotice+modeSuffix+extremeSuffix+(trackingText.Length>0?" · "+trackingText:"")+(stateSuffix.Length>0?" · "+stateSuffix:"")+BatteryAdvice(result)+(untested!=null?" · Firmware not tested":"")+(asking!=null?" · The headset is asking: "+asking:"");
            List<string> choices=asking!=null?HeadsetQuestionButtons(result):new List<string>();bool relayout=clearQuestion.Visible!=(asking!=null) || batteryLine.Text!=prevBatteryText;clearQuestion.Visible=asking!=null;
            appCatalog.HeadsetQuestionShown(question);
            bool showFix = TrackingFixAvailable(result) && !trackingFixBusy;
            if(fixTracking.Visible!=showFix)relayout=true;
            fixTracking.Visible=showFix;
            bool showWake = HeadsetAsleep(result) && !wakeBusy;
            if(wakeHeadset.Visible!=showWake)relayout=true;
            wakeHeadset.Visible=showWake;
            for(int i=0;i<answerQuestion.Length;i++){bool show=i<choices.Count;string label=show?choices[i]:"Answer";if(answerQuestion[i].Visible!=show||answerQuestion[i].Text!=label){answerQuestion[i].Visible=show;answerQuestion[i].Text=label;relayout=true;}}
            bool wantSubtitle = !clearQuestion.Visible && !fixTracking.Visible && !wakeHeadset.Visible && String.IsNullOrEmpty(trackingFixNotice);
            if(relayout || subtitle.Visible != wantSubtitle)batteryLine.Parent.PerformLayout();
            int alarm=BatteryAlarm(result);
            if(lostTracking) alarm = Math.Max(1, alarm);
            batteryLine.ForeColor=alarm==2?Theme.Danger:alarm==1?Theme.Warning:batteryMuted;
            return true;
        }

        // The Manager opens: what an earlier run left behind goes back first, before the battery reading and before any
        // other write (extreme saving).
        private async void StartBatteryReading()
        {
            if (!testInput && ExtremeSavings.Active(stateFolder))
            {
                extremeBusy = true;
                detail.Text = ExtremeSavings.LeftOpen;
                try { ApplyExtremeReply(await RunExtremeAsync("restore", false, 600000)); }
                catch (Exception ex) { AppendLog("Extreme saving: " + ex.Message, true); }
                finally { extremeBusy = false; }
            }
            RefreshBattery();
        }

        // The minute: only when the option is ticked or the file says something is still changed on the headset.
        private async Task ExtremeTickAsync()
        {
            if (extremeBusy || closing || IsDisposed || testInput || session != null || settingsDialog != null || pcDialog != null || recenterBusy || pairBusy || powerReapplyBusy || RecoveryBlocked) return;
            if (!ExtremeSavings.Active(stateFolder) && !ExtremeSavings.OptionOn(stateFolder)) { if (extremeSuffix.Length > 0) { extremeSuffix = ""; if (lastBatteryResult != null) ShowBatteryLine(lastBatteryResult); } return; }
            extremeBusy = true;
            try { ApplyExtremeReply(await RunExtremeAsync("tick", false, 660000)); }
            catch (Exception ex) { AppendLog("Extreme saving: " + ex.Message, true); }
            finally { extremeBusy = false; }
        }

        private void ApplyExtremeReply(Dictionary<string,object> result)
        {
            if (IsDisposed || result == null) return;
            string suffix = ExtremeSavings.Text(result, "suffix"), words = ExtremeSavings.Text(result, "detail");
            if (suffix != extremeSuffix) { extremeSuffix = suffix; if (lastBatteryResult != null) ShowBatteryLine(lastBatteryResult); }
            if (words != extremeDetail)
            {
                extremeDetail = words;
                if (words.Length > 0 && session == null && !closing && !powerReapplyBusy && !pairBusy && !recenterBusy) detail.Text = words;
            }
        }

        // One helper at a time (ExtremeSavings.RunAsync); the close and the opening ask a round in progress to stop first.
        private Task<Dictionary<string,object>> RunExtremeAsync(string action, bool closingRound, int timeoutMs, bool stopCurrent = false)
        {
            return ExtremeSavings.RunAsync(appFolder, stateFolder, action, closingRound, usbPreferred, timeoutMs, stopCurrent);
        }

        // Closing with limits still changed on the headset: one try each, 45 s in all. A second click on the close button
        // stops the wait (the helper leaves by itself within 8 s; only then is it ended); the rest is put back at the next opening.
        private async Task CloseWithExtremeAsync()
        {
            extremeClosing = true;
            ExtremeSavings.StopAsked = false;
            closing = true;
            start.Enabled = false; stop.Enabled = false;
            detail.Text = ExtremeSavings.Closing;
            try { await RunExtremeAsync("restore", true, 120000, true); }
            catch (Exception ex) { AppendLog("Extreme saving: " + ex.Message, true); }
            extremeClosing = false;
            allowClose = true;
            if (!IsDisposed) Close();
        }

        private async void ExtremeSecondClick()
        {
            if (ExtremeSavings.StopAsked) return;
            ExtremeSavings.StopAsked = true;
            detail.Text = ExtremeSavings.SecondClick;
            ExtremeSavings.RequestStop(stateFolder);
            Process helper = ExtremeSavings.Current;
            if (helper != null) await ExtremeSavings.LeaveOrEndAsync(helper, ExtremeSavings.LeaveSeconds);
        }

        // When the Control window toggles the headset displays on/off, update the main window's state
        // line immediately while a fresh headset_battery.py read confirms the real SurfaceFlinger/power state.
        internal void ApplyLiveDisplaysState(bool displaysOn)
        {
            if (lastBatteryResult == null) return;
            object raw;
            Dictionary<string, object> state = lastBatteryResult.TryGetValue("headset_state", out raw)
                ? raw as Dictionary<string, object> : null;
            if (state == null)
            {
                state = new Dictionary<string, object>();
                lastBatteryResult["headset_state"] = state;
            }
            state["displays_on"] = displaysOn;
            if (displaysOn) state["awake"] = true;
            ShowBatteryLine(lastBatteryResult);
        }

        private async void RefreshBattery()
        {
            // During a session the reading still runs: with the headset held, headset_battery.py only reads the battery
            // (the window kept 80 % while the headset was at 79 %).
            if (testInput || closing || IsDisposed || removalQuiet) return;
            if (batteryBusy) { batteryRefreshPending = true; return; }
            if (powerReapplyBusy || trackingFixBusy || firstUseDialog != null || settingsDialog != null || recenterBusy || pairBusy) return;
            batteryRefreshPending = false;
            batteryBusy = true;
            int generation = wakeGeneration;
            Dictionary<string,object> result = null;
            try
            {
                result = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "headset_battery.py"))+" --steam-link-session "+steamLinkCheckSession,
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        // Read beside the wait: a read to the end placed before it would make the time limit count for nothing.
                        Task<string> reading = process.StandardOutput.ReadToEndAsync();
                        if (!process.WaitForExit(20000)) { try { process.Kill(); } catch (InvalidOperationException) { } return null; }
                        errors.Wait(2000);
                        if (!reading.Wait(2000)) return null;
                        Dictionary<string, object> reply = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(reading.Result);
                        if (reply == null || !(bool)reply["success"]) return null;
                        // "busy" keeps the last reading on screen: another job holds the headset.
                        return (Dictionary<string,object>)reply["result"];
                    }
                });
                if (generation != wakeGeneration || wakeBusy) return;
                if (!IsDisposed) {
                    string untested=UntestedFirmware.Reported(result);
                    lastBatteryResult=result;
                    object seenBoot = null, identityRead;
                    if (result == null) hubHelper.HeadsetSeen(false, null);
                    else if (!result.ContainsKey("busy")) {
                        Dictionary<string,object> identity = result.TryGetValue("boot_identity", out identityRead) ? identityRead as Dictionary<string,object> : null;
                        if (identity != null) identity.TryGetValue("boot", out seenBoot);
                        hubHelper.HeadsetSeen(true, Convert.ToString(seenBoot));
                    }
                    if (wakeWatchUntil != default(DateTime) && !wakeBusy && HeadsetAsleep(result)) EndWakeWatch();
                    if (!trackingFixBusy) trackingFixNotice = "";
                    NoteTrayReading(result);
                    if(!ShowBatteryLine(result) && result==null) { bool had = batteryLine.Text.Length > 0 || fixTracking.Visible; batteryLine.Text=""; fixTracking.Visible=false; if (had) batteryLine.Parent.PerformLayout(); }
                    if(result==null || !result.ContainsKey("busy"))
                        appCatalog.SteamLinkUpdate.Observe(result!=null && result.ContainsKey("steam_link") ? result["steam_link"] as Dictionary<string,object> : null);
                    WarnUntestedFirmware(untested);
                    await CheckUntestedRuntimeAsync(untested);
                }
            }
            catch (Exception) { if (!IsDisposed) { bool had = batteryLine.Text.Length > 0 || fixTracking.Visible; batteryLine.Text = ""; fixTracking.Visible = false; if (had) batteryLine.Parent.PerformLayout(); appCatalog.SteamLinkUpdate.Observe(null); } }
            finally
            {
                batteryBusy = false;
                if (batteryRefreshPending && !IsDisposed && !closing)
                {
                    batteryRefreshPending = false;
                    try { BeginInvoke((Action)RefreshBattery); } catch (InvalidOperationException) { }
                }
            }
            // The same reading says whether the headset restarted since the power mode was applied and the user asked
            // for it to be applied again (power_reapply.py decides; a busy headset or a running session defers it).
            // The first boot read in this run is the starting point: only a restart seen while the Manager is open
            // counts, each boot is tried once per run, and never while Headset options or Advanced settings is open.
            string serial, boot;
            string key = PowerReapply.BootKey(result, out serial, out boot);
            if (key != null) { powerBootSerial = serial; powerBootValue = boot; if (powerBootFirst == null) powerBootFirst = key; }
            // The headset answered: what was chosen to stay on it (keeping this PC allowed, finding it again after a Wi-Fi drop) goes
            // there now if it is missing, but only after the person has seen the window that says what it does and how to turn it off.
            if (key != null && !result.ContainsKey("busy")) await SetWhatStaysAsync(key + (usbPreferred ? "|usb" : "|wifi"));
            // Extreme saving first: after a restart it gives back what survived before the power mode is applied again.
            if (result != null && !result.ContainsKey("busy")) await ExtremeTickAsync();
            // No reading (the headset restarting or out of reach): nothing to ask or apply this time.
            if (result == null) return;
            object question;
            if (result.TryGetValue("power_mode_question", out question) && question != null && PowerReapply.ShouldAsk(key, powerBootFirst, powerBootAsked, settingsDialogsOpen > 0))
                await AskPowerModeAsync(key, Convert.ToString(question));
            else if (PowerReapply.ShouldRun(result, powerBootFirst, powerBootTried, settingsDialogsOpen > 0)) await ReapplyPowerModeAsync(key);
            if (!result.ContainsKey("busy") && !HeadsetTrackingLost(result))
                trackingAutoTried.Remove((key ?? "") + ":guardian_frame");
            double? trackingDelay = AutoFixTrackingDelaySeconds(result, trackingAutoTried, IsIdleForTrackingFix());
            if (trackingDelay.HasValue)
            {
                if (trackingDelay.Value <= 0.0) await FixLostTrackingAsync(true);
                else ScheduleTrackingAutoTimer(TrackingLostKey(result), trackingDelay.Value);
            }
            else if (trackingAutoTimer != null) trackingAutoTimer.Stop();
            if (key != null && !result.ContainsKey("busy")) await OfferSteamLinkPermissionAsync();
        }

        internal const string StaysWorking = "Setting up the headset\u2026";
        internal const string StaysWorkingDetail = "Putting your Manager functions and fixes on the headset. This takes a few seconds.";
        internal const string StaysFailed = "One choice could not be set on the headset.";

        // Asked once for each start of the headset and each connection (three times when it fails). The question is read only and does
        // not hold anything; only when something is missing does the window wait, so that no session starts in the middle.
        private async Task SetWhatStaysAsync(string key)
        {
            int tries;
            staysTries.TryGetValue(key, out tries);
            if (testInput || staysBusy || tries >= StaysAttempts || !CompanionState.AllowedMayBeTold(appFolder) || !CompanionState.StaysToCheck(appFolder)) return;
            if (busyForHeadsetOptions() || settingsDialogsOpen > 0 || IsDisposed) return;
            staysBusy = true;
            staysTries[key] = tries + 1;
            string failure = null;
            string[] before = null;
            try
            {
                Dictionary<string, object> due = await Task.Run(delegate { return CompanionState.Run(appFolder, "--action due", usbPreferred); });
                if (!CompanionState.AnyDue(due)) { staysTries[key] = StaysAttempts; return; }
                // The person started something meanwhile: the next reading asks again.
                if (IsDisposed || busyForHeadsetOptions() || settingsDialogsOpen > 0) { staysTries[key] = tries; return; }
                powerReapplyBusy = true;
                SyncPanelsOffGuard();
                SetActive(false);
                before = new[] { statusBadge.Text, status.Text, detail.Text };
                statusBadge.Text = "SETTING UP";
                status.Text = StaysWorking;
                detail.Text = StaysWorkingDetail;
                Dictionary<string, object> done = await Task.Run(delegate { return CompanionState.Run(appFolder, "--action ensure", usbPreferred); });
                failure = CompanionState.FirstError(done);
                if (failure == null || !CompanionState.StaysToCheck(appFolder)) staysTries[key] = StaysAttempts;
            }
            catch (Exception error) { failure = error.Message; }
            finally
            {
                staysBusy = false;
                if (failure != null) AppendLog("What stays on the headset: " + failure, true);
                if (before != null)
                {
                    powerReapplyBusy = false;
                    SyncPanelsOffGuard();
                    if (!IsDisposed && !Disposing)
                    {
                        SetActive(session != null);
                        if (session == null)
                        {
                            bool tell = failure != null && staysTries[key] >= StaysAttempts;
                            statusBadge.Text = before[0];
                            status.Text = tell ? StaysFailed : before[1];
                            detail.Text = tell ? failure : before[2];
                        }
                    }
                }
            }
        }

        // The first restart that leaves a power mode unapplied: ask once, save the answer as the Headset options
        // setting, and on a yes apply the mode on this boot.
        private async Task AskPowerModeAsync(string key, string mode)
        {
            if (powerReapplyBusy || closing || IsDisposed || session != null || pcDialog != null || settingsDialog != null || recenterBusy || pairBusy || RecoveryBlocked || settingsDialogsOpen > 0) return;
            powerBootAsked.Add(key);
            bool again;
            settingsDialogsOpen++;
            try { using (PowerRestartDialog dialog = new PowerRestartDialog(mode)) again = dialog.ShowDialog(this) == DialogResult.Yes; }
            finally { settingsDialogsOpen--; }
            try { await Task.Run(delegate { PowerRestartDialog.Save(appFolder, again); }); }
            catch (Exception ex) { AppendLog("Power mode after restart: the answer was not saved: " + ex.Message, true); return; }
            AppendLog("Power mode after restart: " + (again ? "apply again after restarts" : "leave in Default"), false);
            if (again) await ReapplyPowerModeAsync(key);
        }

        private async Task ReapplyPowerModeAsync(string key)
        {
            if (powerReapplyBusy || closing || IsDisposed || session != null || pcDialog != null || settingsDialog != null || recenterBusy || pairBusy || RecoveryBlocked || settingsDialogsOpen > 0) return;
            powerReapplyBusy = true;
            SyncPanelsOffGuard();
            powerBootTried.Add(key);
            SetActive(false);
            string[] before = { statusBadge.Text, status.Text, detail.Text };
            statusBadge.Text = "POWER MODE";
            status.Text = PowerReapply.WorkingText;
            detail.Text = PowerReapply.WorkingDetail;
            string message = null, outcome = "failed";
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "power_reapply.py")) + " --action run",
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        string output = process.StandardOutput.ReadToEnd();
                        // Two apply attempts and a Home read stay well inside ten minutes; the helper is not killed earlier.
                        if (!process.WaitForExit(600000)) return null;
                        errors.Wait(2000);
                        return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                    }
                });
                outcome = PowerReapply.Describe(reply, out message);
                // In use or refused by the battery guard: not an attempt, the next reading may ask again.
                if (outcome == "deferred") powerBootTried.Remove(key);
                AppendLog("Power mode after restart: " + outcome + (message == null ? "" : ": " + message), outcome == "failed");
            }
            catch (Exception ex) { message = PowerReapply.FailedText(ex.Message); AppendLog("Power mode after restart: " + ex.Message, true); }
            finally
            {
                powerReapplyBusy = false;
                SyncPanelsOffGuard();
                if (!IsDisposed && !Disposing)
                {
                    SetActive(session != null);
                    if (session == null && message != null)
                    {
                        statusBadge.Text = outcome == "applied" ? "READY" : "CHECK REQUIRED";
                        status.Text = message;
                        detail.Text = outcome == "applied" ? PowerReapply.DoneDetail : PowerReapply.FailedDetail;
                    }
                    // Deferred (the headset is in use) or nothing to do: the next reading decides again.
                    else if (session == null) { statusBadge.Text = before[0]; status.Text = before[1]; detail.Text = before[2]; }
                }
            }
        }

        // Once per firmware string and launcher run, until the user chooses Continue for exactly that string.
        private void WarnUntestedFirmware(string firmware)
        {
            if (firmware == null || closing || firmwareWarned.Contains(firmware) || UntestedFirmware.Acknowledged(appFolder, firmware)) return;
            firmwareWarned.Add(firmware);
            using (UntestedFirmwareDialog dialog = new UntestedFirmwareDialog(firmware))
                if (dialog.ShowDialog(this) == DialogResult.OK) UntestedFirmware.Acknowledge(appFolder, firmware);
        }

        // Once per firmware string and launcher run, after the user chose Continue for it: firmware_identity.py (read only)
        // compares the headset's VR system with the tested firmwares; when it differs, the second warning asks again.
        // Busy or another firmware: the next battery reading tries again. A failed read is not retried in this run; the
        // sessions read the identity again themselves and refuse with a clear message.
        private async Task CheckUntestedRuntimeAsync(string firmware)
        {
            if (firmware == null || closing || runtimeChecked.Contains(firmware) || !UntestedFirmware.Acknowledged(appFolder, firmware)) return;
            runtimeChecked.Add(firmware);
            Dictionary<string, object> result = null;
            try
            {
                result = await Task.Run(delegate {
                    ProcessStartInfo info = new ProcessStartInfo {
                        FileName = RuntimePaths.PythonExecutable, Arguments = "-B " + Quote(Path.Combine(appFolder, "StandaloneControl", "firmware_identity.py")) + " --action read",
                        UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
                        StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = appFolder };
                    ConnectionEnv.Apply(info, usbPreferred);
                    using (Process process = Process.Start(info))
                    {
                        Task<string> errors = process.StandardError.ReadToEndAsync();
                        string output = process.StandardOutput.ReadToEnd();
                        if (!process.WaitForExit(60000)) { try { process.Kill(); } catch (InvalidOperationException) { } return null; }
                        errors.Wait(2000);
                        Dictionary<string, object> reply = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                        if (reply == null || !(bool)reply["success"]) return null;
                        return (Dictionary<string, object>)reply["result"];
                    }
                });
            }
            catch (Exception) { result = null; }
            string identity, verdict = UntestedFirmware.RuntimeVerdict(result, firmware, out identity);
            if (verdict == null) { runtimeChecked.Remove(firmware); return; }
            if (closing || IsDisposed) return;
            if (verdict == "same") AppendLog("Firmware " + firmware + ": its VR system matches a tested firmware.", false);
            else if (verdict == "unreadable") AppendLog("Firmware " + firmware + ": its VR system could not be checked. The Manager will try.", false);
            else if (verdict == "failed") AppendLog("Firmware " + firmware + ": the VR system check did not answer.", true);
            else if (verdict == "different")
            {
                using (UntestedRuntimeDialog dialog = new UntestedRuntimeDialog(firmware))
                {
                    if (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        UntestedFirmware.AcknowledgeRuntime(appFolder, firmware, identity);
                        AppendLog("Firmware " + firmware + ": its VR system differs from the tested firmwares. The Manager will try.", false);
                    }
                    else AppendLog("Firmware " + firmware + ": its VR system differs from the tested firmwares. Functions that keep the headset awake stay off.", false);
                }
            }
        }

        private void OpenHeadsetSettings(int initialTab = 0)
        {
            if (session != null || closing || recenterBusy || pairBusy || settingsDialog != null || pcDialog != null || RecoveryBlocked || powerReapplyBusy) return;
            settingsDialogsOpen++;
            string mode = connection.SelectedIndex == 1 ? "WiFi" : "USB";
            if (testInput)
            {
                HeadsetSettingsDialog shown = new HeadsetSettingsDialog(appFolder, mode, stateFolder, initialTab) { CurrentSerial = powerBootSerial, CurrentBoot = powerBootValue };
                shown.CareSettingsChanged += delegate { if (!IsDisposed && !testInput) { wifiHold.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); } };
                shown.HeadsetMutatingChanged += delegate { if (!IsDisposed && !testInput) SyncPanelsOffGuard(); };
                shown.PowerModeApplied += MirrorForPowerMode;
                settingsDialog = shown;
                SyncPanelsOffGuard();
                SetActive(false);
                shown.FormClosed += delegate
                {
                    settingsDialog = null;
                    settingsDialogsOpen--;
                    shown.Dispose();
                    if (!testInput) { wifiHold.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); }
                    if (!IsDisposed) SetActive(session != null);
                };
                shown.Show(this);
                return;
            }
            using (HeadsetSettingsDialog dialog = new HeadsetSettingsDialog(appFolder, mode, stateFolder, initialTab) { CurrentSerial = powerBootSerial, CurrentBoot = powerBootValue })
            {
                dialog.CareSettingsChanged += delegate { if (!IsDisposed) { wifiHold.Update(appFolder, usbPreferred); SyncPanelsOffGuard(); } };
                dialog.HeadsetMutatingChanged += delegate { if (!IsDisposed) SyncPanelsOffGuard(); };
                dialog.PowerModeApplied += MirrorForPowerMode;
                settingsDialog = dialog;
                SyncPanelsOffGuard();
                SetActive(false);
                try { dialog.ShowDialog(this); }
                finally
                {
                    settingsDialog = null;
                    settingsDialogsOpen--;
                    wifiHold.Update(appFolder, usbPreferred);
                    SyncPanelsOffGuard();
                    if (!IsDisposed) { SetActive(session != null); RefreshBattery(); }
                }
            }
        }

        private bool RecenterSessionReady()
        {
            return session != null && (!mouseSession ||
                (mouseWindowReady && !controlSwitching && pendingControlSequence == 0));
        }

        private async Task RecenterViewAsync()
        {
            bool settingsOpen = settingsDialog != null || pcDialog != null || RecoveryBlocked;
            if (!RecenterCommand.CanRun(RecenterSessionReady(), recenterBusy, closing, stopRequested, settingsOpen)) return;
            Process original = session;
            string helper = Path.GetFullPath(Path.Combine(appFolder, "..", ".tools", "HeadsetRecenter.ps1"));
            string mode = (mouseSession && !mouseSessionUsb) || connection.SelectedIndex == 1 ? "WiFi" : "USB";
            int backendPid;
            long startedTicks;
            try
            {
                if (original.HasExited) { FinishSession(original); return; }
                backendPid = original.Id;
                startedTicks = original.StartTime.ToUniversalTime().Ticks;
            }
            catch (InvalidOperationException) { return; }
            recenterBusy = true;
            SetActive(true);
            statusBadge.Text = "RECENTERING";
            status.Text = "Sending the recenter request…";
            detail.Text = "Wait for request confirmation, then check the headset image.";
            try
            {
                string sessionPythonExecutable = mouseSession ? original.StartInfo.FileName : null;
                RecenterReply reply = await Task.Run(delegate { return RecenterCommand.Run(helper, mode, stateFolder, backendPid, startedTicks, sessionPythonExecutable); });
                AppendLog("Recentragem: Success=" + reply.Success + "; Accepted=" + reply.Accepted + "; " + reply.Message, !reply.Success);
                if (IsDisposed || Disposing) return;
                if (session != original)
                {
                    statusBadge.Text = reply.Success ? "READY" : "CHECK REQUIRED";
                    status.Text = "The mirroring session ended";
                    detail.Text = reply.Message;
                    return;
                }
                statusBadge.Text = reply.Success ? "RUNNING" : "CHECK REQUIRED";
                status.Text = reply.Success ? "Recenter request sent" : "Recentering not confirmed";
                detail.Text = String.IsNullOrWhiteSpace(reply.Message) ? "Check the view in the headset image." : reply.Message;
                recenterBusy = false;
                SetActive(session != null);
                if (!reply.Success)
                    SessionWarning.Display(this,"Recentering not confirmed",detail.Text + (reply.Errors == null || reply.Errors.Length == 0 ? "" : "\n\n" + String.Join("\n",reply.Errors)),logPath);
            }
            catch (Exception ex)
            {
                recenterBusy = false;
                AppendLog("Recenter not confirmed: " + ex.Message, true);
                if (!IsDisposed && !Disposing) { SetActive(session != null); ShowFailure(ex.Message); }
            }
            finally
            {
                recenterBusy = false;
                recenterFeedbackUntil = DateTime.Now.AddSeconds(8);
                if (!IsDisposed && !Disposing)
                {
                    SetActive(session != null);
                    if (session != original) RefreshStatus();
                }
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (refreshTimer != null) refreshTimer.Dispose();
                if (managerMenu != null) managerMenu.Dispose();
                if (session != null)
                {
                    session.Exited -= SessionExited;
                    session.EnableRaisingEvents = false;
                    // Dispose releases local process handles; it does not terminate the backend.
                    session.Dispose();
                    session = null;
                }
            }
            base.Dispose(disposing);
        }
    }

    internal static class PairWifiFeedback
    {
        internal static string Text(string reason)
        {
            switch (reason) {
                case "pairing": return "Pairing Wi-Fi. Keep USB connected.";
                case "asking": return "Put the headset on and answer\nits question about this network.";
                case "ready": return "Wi-Fi confirmed. You can unplug USB.";
                case "code_ready": return "Wi-Fi paired by code and confirmed.";
                case "busy": return "Headset busy with another session.\nWait for it to finish, then try again.";
                case "usb_absent": return "Connect the USB data cable,\nthen try again.";
                case "usb_not_allowed": return "Allow USB debugging in the headset,\nthen try again.";
                case "usb_offline": return "USB is offline. Reconnect the cable,\nthen try again.";
                case "wrong_serial": return "The USB device is a different headset.";
                case "setting_unreadable": return "Could not read wireless debugging.\nNothing was changed.";
                case "setting_unexpected": return "Wireless debugging could not be used.\nNothing was changed.";
                default: return "Pairing failed. Keep USB connected.\nRead the details below.";
            }
        }
    }

    // The shared resolver (.tools/HeadsetTransport.ps1, StandaloneControl/transport.py) ends every Wi-Fi failure by
    // asking for a USB data cable once. The helpers keep their own wording; the launcher only adds this sentence.
    internal static class PairWifiHint
    {
        internal const string Sentence = "Connect the USB cable and press the \"Pair Wi-Fi by USB\" button, or use the \"Pair by code\" button.";

        internal static bool Needed(string message)
        {
            if (String.IsNullOrEmpty(message)) return false;
            return message.IndexOf("USB data cable once", StringComparison.OrdinalIgnoreCase) >= 0 ||
                message.IndexOf("headset is not answering", StringComparison.OrdinalIgnoreCase) >= 0 ||
                message.IndexOf("Wi-Fi discovery timed out", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        // A shown message that already names the button (HeadsetTransport.ps1, wifi_pairing.py) needs no second copy.
        internal static bool Missing(string message)
        {
            return Needed(message) && message.IndexOf("Pair Wi-Fi by USB", StringComparison.Ordinal) < 0;
        }

        // Without this check the text would read "...press Pair Wi-Fi by USB. Connect the USB cable and press Pair Wi-Fi
        // by USB." The cable sentence is added only when the message does not already name the button.
        internal static string WithCable(string message)
        {
            if (!String.IsNullOrEmpty(message) && message.IndexOf("Pair Wi-Fi by USB", StringComparison.Ordinal) >= 0) return message;
            return (message ?? "").TrimEnd() + " " + Sentence;
        }

        internal static string Append(string message)
        {
            if (!Missing(message)) return message;
            return message.TrimEnd() + " " + Sentence;
        }
    }
}
