// Advanced Wi-Fi pairing by Android's 6-digit Wireless debugging pairing code (no USB cable),
// plus an optional clickable tutorial explaining when to use it and how it relates to
// "Keep this PC allowed".
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class WifiCodePairingDialog : PFDMHeadset.Shown.Form
    {
        private readonly string appFolder;
        private readonly TextBox endpointBox = new TextBox
        {
            Name = "pairCodeEndpoint",
            AccessibleName = "Pairing IP address and port",
            BorderStyle = BorderStyle.FixedSingle,
            Dock = DockStyle.Fill,
            Margin = new Padding(0, 3, 8, 3)
        };
        private readonly Button detectBtn = new Button
        {
            Name = "pairCodeDetect",
            Text = "Detect on network",
            Dock = DockStyle.Fill,
            Margin = new Padding(0, 1, 0, 1)
        };
        private readonly TextBox codeBox = new TextBox
        {
            Name = "pairCodeInput",
            AccessibleName = "6-digit pairing code",
            MaxLength = 6,
            BorderStyle = BorderStyle.FixedSingle,
            Dock = DockStyle.Fill,
            Margin = new Padding(0, 3, 8, 3)
        };
        private readonly Button tutorialBtn = new Button
        {
            Name = "pairCodeTutorial",
            Text = "How to get the code (tutorial)\u2026",
            Dock = DockStyle.Fill,
            Margin = new Padding(0, 2, 0, 2)
        };
        private readonly Label statusLabel = new Label
        {
            Name = "pairCodeStatus",
            AutoSize = false,
            Dock = DockStyle.Fill,
            ForeColor = Theme.Muted,
            UseMnemonic = false,
            Text = "Detect or type the headset's pairing IP:port and 6-digit code, then press the \"Pair over Wi-Fi\" button."
        };
        private readonly Button pairBtn = new Button
        {
            Name = "pairCodeRun",
            Text = "Pair over Wi-Fi",
            Size = new Size(168, 38),
            Margin = new Padding(8, 4, 0, 0)
        };
        private readonly Button closeBtn = new Button
        {
            Name = "pairCodeClose",
            Text = "Close",
            Size = new Size(124, 38),
            Margin = new Padding(8, 4, 0, 0),
            DialogResult = DialogResult.Cancel
        };
        private readonly JavaScriptSerializer json = new JavaScriptSerializer();
        private bool busy;
        // This PC is paired, but the network does not tell it where the headset is: only the headset's own address is missing.
        internal bool AddressOnly { get; private set; }
        internal const string PairText = "Pair over Wi-Fi", ConnectText = "Connect headset";
        private readonly Label hint = new Label
        {
            Name = "pairCodeHint",
            Text = PairHint,
            Dock = DockStyle.Fill,
            ForeColor = Theme.Muted,
            Font = Theme.Font(9F, FontStyle.Regular),
            Margin = new Padding(0, 6, 0, 0),
            UseMnemonic = false
        };
        internal const string PairHint = "In the headset, open PFDM Manager helper, then Pair device with pairing code. Keep that window open while you pair.";
        internal const string ConnectHint = "In the headset, close the code window. The Wireless debugging page shows another IP address & port: type that one. No code is needed.";

        internal string PairedEndpoint { get; private set; }
        internal string PairedMessage { get; private set; }

        internal WifiCodePairingDialog(string folder)
        {
            appFolder = folder;
            Text = "Pair Wi-Fi by 6-digit code";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(650, 524);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this);
            MaximizeBox = false;
            ShowInTaskbar = false;
            Theme.Window(this);

            TableLayoutPanel layout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 6,
                Padding = new Padding(20, 16, 20, 14)
            };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 84));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 178));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 46));
            Controls.Add(layout);

            layout.Controls.Add(new Label
            {
                Text = "Pair this PC over Wi-Fi without a USB cable, with the 6-digit code the headset shows under Wireless debugging.",
                Dock = DockStyle.Fill,
                UseMnemonic = false
            }, 0, 0);

            layout.Controls.Add(new Label
            {
                Text = "Staying paired: Keep this PC \u201callowed\u201d removes Android's 7-day timeout on the headset, so this PC stays paired even after weeks without use. Use pairing by code when you have no USB cable, or when this PC is no longer allowed.",
                Dock = DockStyle.Fill,
                ForeColor = Theme.Muted,
                Font = Theme.Font(9F, FontStyle.Regular),
                UseMnemonic = false
            }, 0, 1);

            GroupBox card = new GroupBox
            {
                Text = "Pairing code from the headset",
                Dock = DockStyle.Fill,
                Padding = new Padding(14, 28, 14, 10),
                Margin = new Padding(0, 4, 0, 6)
            };
            TableLayoutPanel form = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 3,
                RowCount = 3,
                Margin = new Padding(0)
            };
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 134));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 168));
            form.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
            form.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
            form.RowStyles.Add(new RowStyle(SizeType.Percent, 100));

            form.Controls.Add(Caption("IP address & port"), 0, 0);
            form.Controls.Add(endpointBox, 1, 0);
            form.Controls.Add(detectBtn, 2, 0);

            form.Controls.Add(Caption("6-digit code"), 0, 1);
            form.Controls.Add(codeBox, 1, 1);
            form.Controls.Add(new Label
            {
                Text = "6 digits, e.g. 123456",
                Dock = DockStyle.Fill,
                ForeColor = Theme.Muted,
                Font = Theme.Font(9F, FontStyle.Regular),
                TextAlign = ContentAlignment.MiddleLeft,
                UseMnemonic = false
            }, 2, 1);

            form.Controls.Add(hint, 0, 2);
            form.SetColumnSpan(hint, 3);
            card.Controls.Add(form);
            layout.Controls.Add(card, 0, 2);

            TableLayoutPanel tutorialRow = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 2,
                RowCount = 1,
                Margin = new Padding(0, 2, 0, 4)
            };
            tutorialRow.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 266));
            tutorialRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            tutorialRow.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            tutorialRow.Controls.Add(tutorialBtn, 0, 0);
            tutorialRow.Controls.Add(new Label
            {
                Text = "Optional guide: when to use this option and how to open Wireless debugging in VR.",
                Dock = DockStyle.Fill,
                ForeColor = Theme.Muted,
                Font = Theme.Font(9F, FontStyle.Regular),
                TextAlign = ContentAlignment.MiddleLeft,
                Margin = new Padding(10, 0, 0, 0),
                UseMnemonic = false
            }, 1, 0);
            layout.Controls.Add(tutorialRow, 0, 3);

            statusLabel.Margin = new Padding(0, 4, 0, 4);
            layout.Controls.Add(statusLabel, 0, 4);

            FlowLayoutPanel buttons = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                FlowDirection = FlowDirection.RightToLeft,
                WrapContents = false,
                Margin = new Padding(0)
            };
            buttons.Controls.Add(closeBtn);
            buttons.Controls.Add(pairBtn);
            layout.Controls.Add(buttons, 0, 5);

            detectBtn.Click += async delegate { await DetectAsync(); };
            pairBtn.Click += async delegate { await PairAsync(); };
            tutorialBtn.Click += delegate { ShowTutorial(); };
            closeBtn.Click += delegate { if (!busy) Close(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };

            AcceptButton = pairBtn;
            CancelButton = closeBtn;
            Theme.Apply(this, pairBtn);
            detectBtn.Font = Theme.Font(9.5F, FontStyle.Bold);
            tutorialBtn.Font = Theme.Font(9.5F, FontStyle.Bold);
            HoverHelp.Apply(this);
        }

        private static Label Caption(string text)
        {
            return new Label
            {
                Text = text,
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                UseMnemonic = false
            };
        }

        private void SetBusy(bool value)
        {
            busy = value;
            foreach (Control control in new Control[] { endpointBox, codeBox, detectBtn, tutorialBtn, pairBtn, closeBtn })
                control.Enabled = !value;
            if (!value && AddressOnly) codeBox.Enabled = false;
        }

        // Detect on network goes back to pairing: it looks for the code window again.
        internal void AskForAddress(bool only)
        {
            AddressOnly = only;
            pairBtn.Text = only ? ConnectText : PairText;
            hint.Text = only ? ConnectHint : PairHint;
            codeBox.Enabled = !only && !busy;
            if (!only) return;
            codeBox.Text = "";
            endpointBox.Text = "";
        }

        internal static string Arguments(string endpoint, bool addressOnly)
        {
            return "--action pair-code " + (addressOnly ? "--connect-endpoint " + LauncherForm.Quote(endpoint)
                                                        : "--endpoint " + LauncherForm.Quote(endpoint) + " --code-stdin");
        }

        private void ShowTutorial()
        {
            if (busy) return;
            using (WifiCodeTutorialDialog tutorial = new WifiCodeTutorialDialog())
                tutorial.ShowDialog(this);
        }

        private async Task DetectAsync()
        {
            if (busy) return;
            AskForAddress(false);
            SetBusy(true);
            statusLabel.ForeColor = Theme.Muted;
            statusLabel.Text = "Looking for a headset pairing service on the local network\u2026";
            try
            {
                Dictionary<string, object> reply = await Task.Run(delegate { return RunHelper("--action discover-pairing", null, null); });
                if (IsDisposed) return;
                if (reply != null && reply.ContainsKey("success") && reply["success"] is bool && (bool)reply["success"])
                {
                    Dictionary<string, object> result = reply.ContainsKey("result") ? reply["result"] as Dictionary<string, object> : null;
                    object rawServices = result != null && result.ContainsKey("services") ? result["services"] : null;
                    // The JSON reader hands arrays back as ArrayList (or object[]); both must be accepted.
                    System.Collections.IList services = rawServices as System.Collections.IList;
                    List<string> found = PairingAddresses.Distinct(services);
                    if (found.Count == 1)
                    {
                        endpointBox.Text = found[0];
                        statusLabel.ForeColor = Theme.Good;
                        statusLabel.Text = "Detected pairing service at " + found[0] + ". Enter the 6-digit code shown in the headset.";
                        codeBox.Focus();
                    }
                    else if (found.Count > 1)
                    {
                        // Several headsets show a pairing code. Nothing is filled in until the person chooses the address
                        // the headset in their hands shows, so a code is never spent on the first one of the list.
                        string chosen = PairingAddressChoice.Ask(this, found);
                        if (IsDisposed) return;
                        if (chosen != null)
                        {
                            endpointBox.Text = chosen;
                            statusLabel.ForeColor = Theme.Good;
                            statusLabel.Text = "Using " + chosen + ". Enter the 6-digit code shown in the headset.";
                            codeBox.Focus();
                        }
                        else
                        {
                            statusLabel.ForeColor = Theme.Warning;
                            statusLabel.Text = "Detected " + found.Count + " pairing addresses and none was chosen. Press the \"Detect on network\" button to choose one, or type the IP:port the headset shows.";
                        }
                    }
                    else
                    {
                        statusLabel.ForeColor = Theme.Warning;
                        statusLabel.Text = "No pairing service detected yet. Keep Pair device with pairing code open in the headset and try again, or type the IP:port shown there.";
                    }
                }
                else
                {
                    string error = reply != null && reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "Could not check the network for pairing services.";
                    statusLabel.ForeColor = Theme.Danger;
                    statusLabel.Text = error;
                }
            }
            catch (Exception error)
            {
                if (!IsDisposed)
                {
                    statusLabel.ForeColor = Theme.Danger;
                    statusLabel.Text = error.Message;
                }
            }
            finally { if (!IsDisposed) SetBusy(false); }
        }

        // A Chinese, Japanese or Korean keyboard can write wide digits (１２３) and a wide colon, which look right in the box.
        internal static string PlainDigits(string text)
        {
            return (text ?? "").Normalize(NormalizationForm.FormKC).Trim();
        }

        internal static bool IsAddress(string endpoint)
        {
            return endpoint != null && Regex.IsMatch(endpoint, @"^[0-9]{1,3}(\.[0-9]{1,3}){3}:[0-9]{1,5}$");
        }

        private async Task PairAsync()
        {
            if (busy) return;
            string endpoint = PlainDigits(endpointBox.Text);
            string code = PlainDigits(codeBox.Text);
            if (!IsAddress(endpoint))
            {
                statusLabel.ForeColor = Theme.Warning;
                statusLabel.Text = AddressOnly
                    ? "Enter the IP address & port shown on the headset's Wireless debugging page (for example 10.0.0.25:38269)."
                    : "Enter the pairing address shown in the headset as IP:port (for example 10.0.0.25:37123), or click the \"Detect on network\" button.";
                endpointBox.Focus();
                return;
            }
            if (!AddressOnly && !Regex.IsMatch(code, @"^[0-9]{6}$"))
            {
                statusLabel.ForeColor = Theme.Warning;
                statusLabel.Text = "Enter the 6-digit numeric pairing code shown inside the headset.";
                codeBox.Focus();
                return;
            }

            SetBusy(true);
            statusLabel.ForeColor = Theme.Muted;
            statusLabel.Text = (AddressOnly ? "Connecting to " : "Pairing over Wi-Fi with ") + endpoint + "\u2026";
            try
            {
                string args = Arguments(endpoint, AddressOnly);
                if (AddressOnly) code = null;
                Dictionary<string, object> reply = await Task.Run(delegate
                {
                    return RunHelper(args, code, delegate(string step)
                    {
                        try { BeginInvoke((Action)delegate { if (!IsDisposed && busy) statusLabel.Text = step; }); }
                        catch (InvalidOperationException) { }
                    });
                });
                if (IsDisposed) return;
                if (reply != null && reply.ContainsKey("success") && reply["success"] is bool && (bool)reply["success"])
                {
                    Dictionary<string, object> result = reply.ContainsKey("result") ? reply["result"] as Dictionary<string, object> : null;
                    PairedEndpoint = result != null && result.ContainsKey("endpoint") ? Convert.ToString(result["endpoint"]) : "";
                    PairedMessage = result != null && result.ContainsKey("message") ? Convert.ToString(result["message"]) : "Wi-Fi pairing by code succeeded.";
                    codeBox.Text = "";
                    SetBusy(false);
                    DialogResult = DialogResult.OK;
                    Close();
                    return;
                }
                if (reply != null && !AddressOnly && reply.ContainsKey("reason") && Convert.ToString(reply["reason"]) == "connect_address")
                {
                    AskForAddress(true);
                    statusLabel.ForeColor = Theme.Warning;
                    statusLabel.Text = Convert.ToString(reply["error"]);
                    return;
                }
                string failure = reply != null && reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "Wi-Fi pairing by code did not finish.";
                statusLabel.ForeColor = Theme.Danger;
                statusLabel.Text = failure;
            }
            catch (Exception error)
            {
                if (!IsDisposed)
                {
                    statusLabel.ForeColor = Theme.Danger;
                    statusLabel.Text = error.Message;
                }
            }
            finally { if (!IsDisposed) { SetBusy(false); if (AddressOnly) endpointBox.Focus(); } }
        }

        private Dictionary<string, object> RunHelper(string arguments, string stdinSecret, Action<string> progress)
        {
            string helper = Path.Combine(appFolder, "StandaloneControl", "wifi_pairing.py");
            ProcessStartInfo info = new ProcessStartInfo
            {
                FileName = RuntimePaths.PythonExecutable,
                Arguments = "-B " + LauncherForm.Quote(helper) + " " + arguments,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = stdinSecret != null,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = appFolder
            };
            Dictionary<string, object> last = null;
            using (Process process = Process.Start(info))
            using (new System.Threading.Timer(delegate { try { process.Kill(); } catch (Exception) { } }, null, 120000, Timeout.Infinite))
            {
                if (stdinSecret != null)
                {
                    process.StandardInput.WriteLine(stdinSecret);
                    process.StandardInput.Close();
                }
                Task<string> errors = process.StandardError.ReadToEndAsync();
                string line;
                while ((line = process.StandardOutput.ReadLine()) != null)
                {
                    Dictionary<string, object> item;
                    try { item = json.Deserialize<Dictionary<string, object>>(line); }
                    catch (ArgumentException) { continue; }
                    if (item == null) continue;
                    if (item.ContainsKey("progress") && progress != null) progress(Convert.ToString(item["progress"]));
                    else if (item.ContainsKey("success")) last = item;
                }
                process.WaitForExit();
                errors.Wait(2000);
            }
            if (last == null) throw new InvalidOperationException("The Wi-Fi pairing helper gave no readable answer.");
            return last;
        }
    }

    internal sealed class WifiCodeTutorialDialog : PFDMHeadset.Shown.Form
    {
        private readonly TextBox body = new PFDMHeadset.Shown.NoteBox
        {
            Name = "pairCodeTutorialBody",
            Multiline = true,
            ReadOnly = true,
            ScrollBars = ScrollBars.Vertical,
            WordWrap = true,
            BorderStyle = BorderStyle.None,
            TabStop = false,
            Dock = DockStyle.Fill
        };
        private readonly Button closeBtn = new Button
        {
            Name = "pairCodeTutorialClose",
            Text = "Close",
            Size = new Size(124, 38),
            Margin = new Padding(8, 4, 0, 0),
            DialogResult = DialogResult.Cancel
        };

        // The guide has its own vertical scroll bar. Keep its header and Close
        // visible together unless even a few lines would no longer fit.
        internal static int PageHeight(int wanted, int available, float scale)
        {
            return Math.Min(wanted, Math.Max(available, (int)Math.Ceiling(240 * scale)));
        }

        internal WifiCodeTutorialDialog()
        {
            Text = "Pair Wi-Fi by 6-digit code \u2014 Tutorial";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(660, 560);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this);
            MaximizeBox = false;
            ShowInTaskbar = false;
            Theme.Window(this);

            TableLayoutPanel layout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 3,
                Padding = new Padding(20, 16, 20, 14)
            };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 46));
            Controls.Add(layout);

            layout.Controls.Add(new Label
            {
                Text = "Pairing over Wi-Fi without a USB cable",
                Dock = DockStyle.Fill,
                Font = Theme.Font(11F, FontStyle.Bold),
                TextAlign = ContentAlignment.MiddleLeft,
                UseMnemonic = false
            }, 0, 0);

            Panel card = new Panel
            {
                Dock = DockStyle.Fill,
                Padding = new Padding(14, 12, 14, 12),
                Margin = new Padding(0, 4, 0, 8)
            };
            Theme.Card(card);
            body.Text = BuildGuideText();
            body.Font = Theme.Font(9.5F, FontStyle.Regular);
            card.Controls.Add(body);
            layout.Controls.Add(card, 0, 1);

            FlowLayoutPanel buttons = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                FlowDirection = FlowDirection.RightToLeft,
                WrapContents = false,
                Margin = new Padding(0)
            };
            buttons.Controls.Add(closeBtn);
            layout.Controls.Add(buttons, 0, 2);

            closeBtn.Click += delegate { Close(); };
            AcceptButton = closeBtn;
            CancelButton = closeBtn;
            Theme.Apply(this, closeBtn);
            body.BackColor = Theme.Surface;
            body.ForeColor = Theme.Ink;
            Shown += delegate { body.Select(0, 0); };
            HoverHelp.Apply(this);
        }

        private static string BuildGuideText()
        {
            return String.Join(Environment.NewLine, new string[]
            {
                "TWO WAYS TO PAIR",
                "\u2022 With a USB cable: press the \"Pair Wi-Fi by USB\" button on the main window. The first time, this PC needs the USB driver that comes with the Manager.",
                "\u2022 Without a cable: pair by code in this window. The first time, the headset needs the PFDM Manager helper app.",
                "If the USB driver is already on this PC, use the cable. Otherwise both ways are equally valid.",
                "",
                "THE HELPER APP",
                "PFDM Manager helper opens the headset's Wireless debugging page, where the code is. If the Manager already installed its helper, it is in the headset's app library. If not, open the headset's browser, go to the GitHub page of the Manager, choose Releases, download PFDM-Manager-helper.apk and install it. If the headset asks which app to open it with, choose the package installer.",
                "",
                "STEP BY STEP INSIDE THE HEADSET",
                "1. Make sure the headset and this PC are on the same Wi-Fi.",
                "2. Open PFDM Manager helper from the app library. The Wireless debugging page opens.",
                "   If the About page opens instead, Developer Mode may be off: turn it on here (Settings \u2192 General \u2192 About \u2192 Developer Mode), then open PFDM Manager helper again.",
                "3. Switch Use wireless debugging On, if it is off. If the headset asks, choose Always allow on this network, so the Manager finds it again after a restart.",
                "4. Tap Pair device with pairing code. A window shows an IP address & port and a 6-digit code. Keep it open.",
                "   The code window closes when the headset's screen turns off, after about a minute. If it closed, tap Pair device with pairing code again for a new code.",
                "5. On this PC, press the \"Detect on network\" button (or type the IP address & port), type the 6-digit code and press the \"Pair over Wi-Fi\" button.",
                "",
                "STAYING AUTHORISED AFTERWARDS",
                "\u2022 Keep this PC \u201callowed\u201d in the headset (recommended default): sets Android's Disable adb authorization timeout on the headset. Your PC stays authorised even if the headset stays switched off for weeks or months."
            });
        }
    }

    // The pairing addresses found on the network, each once, in the order the network gave them.
    internal static class PairingAddresses
    {
        internal static bool Valid(string endpoint)
        {
            return WifiCodePairingDialog.IsAddress(endpoint);
        }

        internal static List<string> Distinct(System.Collections.IList services)
        {
            List<string> found = new List<string>();
            if (services == null) return found;
            foreach (object item in services)
            {
                Dictionary<string, object> service = item as Dictionary<string, object>;
                string endpoint = service != null && service.ContainsKey("endpoint") ? (Convert.ToString(service["endpoint"]) ?? "").Trim() : "";
                if (Valid(endpoint) && !found.Contains(endpoint)) found.Add(endpoint);
            }
            return found;
        }
    }

    // More than one address was found, so the person chooses the one the headset in their hands shows. Nothing is chosen for them:
    // the button stays off until an address is selected, and closing the box chooses nothing.
    internal sealed class PairingAddressChoice : PFDMHeadset.Shown.Form
    {
        private readonly ListBox list = new ListBox { Name = "pairAddressList", Dock = DockStyle.Fill, IntegralHeight = false };
        private readonly Button use = new Button { Name = "pairAddressUse", Text = "Use this address", Size = new Size(170, 38), Margin = new Padding(8, 4, 0, 0), Enabled = false };
        private readonly Button cancel = new Button { Name = "pairAddressCancel", Text = "Cancel", Size = new Size(110, 38), Margin = new Padding(8, 4, 0, 0) };

        internal string Chosen { get; private set; }

        internal PairingAddressChoice(List<string> addresses)
        {
            Text = "Which headset?";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(520, 330);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MinimizeBox = false; MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);
            TableLayoutPanel table = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 3, Padding = new Padding(20, 16, 20, 14) };
            table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 64));
            table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            table.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(table);
            table.Controls.Add(new Label
            {
                Text = "More than one pairing address was found on your network. Choose the one the headset in your hands shows under Wireless debugging.",
                Dock = DockStyle.Fill, UseMnemonic = false
            }, 0, 0);
            foreach (string address in addresses ?? new List<string>()) list.Items.Add(address);
            table.Controls.Add(list, 0, 1);
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(cancel); buttons.Controls.Add(use);
            table.Controls.Add(buttons, 0, 2);
            list.SelectedIndexChanged += delegate { use.Enabled = list.SelectedIndex >= 0; };
            // Closed by the button itself, so it also works when the box is not shown as a modal window.
            use.Click += delegate { if (list.SelectedIndex < 0) return; Chosen = Convert.ToString(list.SelectedItem); DialogResult = DialogResult.OK; Close(); };
            cancel.Click += delegate { Chosen = null; DialogResult = DialogResult.Cancel; Close(); };
            list.DoubleClick += delegate { use.PerformClick(); };
            AcceptButton = use; CancelButton = cancel;
            HoverHelp.Text["PairingAddressChoice/pairAddressList"] = "The pairing addresses found on your network. Choose the one the headset in your hands shows. Nothing is sent until you choose one.";
            HoverHelp.Text["PairingAddressChoice/Use this address"] = "Fills this address into the pairing window. The code is only sent when you press the \"Pair over Wi-Fi\" button there.";
            HoverHelp.Text["PairingAddressChoice/Cancel"] = "Closes this box without choosing an address.";
            Theme.Apply(this, use);
            HoverHelp.Apply(this);
        }

        // The address the person chose, or null when they chose none.
        internal static string Ask(IWin32Window owner, List<string> addresses)
        {
            using (PairingAddressChoice box = new PairingAddressChoice(addresses))
                return box.ShowDialog(owner) == DialogResult.OK ? box.Chosen : null;
        }
    }
}
