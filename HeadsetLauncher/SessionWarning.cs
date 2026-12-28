using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal sealed class SessionWarning : PFDMHeadset.Shown.Form {
        // A missing result file is diagnostic evidence, not the reason a session ended.
        // Leave the full path in the log and prefer the last error from the session itself.
        internal static string ReportedError(string log, string fallback) {
            string[] lines = log.Split(new[] {'\r','\n'},StringSplitOptions.RemoveEmptyEntries);
            for (int i = lines.Length - 1; i >= 0; --i) {
                int mark = lines[i].IndexOf("[error] ",StringComparison.Ordinal);
                if (mark < 0) continue;
                string error = lines[i].Substring(mark+8).Trim();
                if (error.Length > 0 && !error.StartsWith("Mouse restoration not confirmed:", StringComparison.Ordinal))
                    return error;
            }
            return fallback;
        }

        internal static string Reason(string resultFile, string fallback) {
            if (String.IsNullOrEmpty(resultFile) || !File.Exists(resultFile)) return fallback;
            try {
                var result = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(resultFile));
                foreach (string key in new[] {"cleanup_errors","errors","unavailable_reason","error","detail","message"}) {
                    object value;
                    if (!result.TryGetValue(key, out value) || value == null) continue;
                    string line = value as string;
                    if (line != null && !String.IsNullOrWhiteSpace(line)) return line.Trim();
                    var items = value as IEnumerable;
                    if (line == null && items != null)
                        foreach (object item in items)
                            if (item is string && !String.IsNullOrWhiteSpace((string)item)) return ((string)item).Trim();
                }
            } catch (IOException) {} catch (UnauthorizedAccessException) {} catch (ArgumentException) {} catch (InvalidOperationException) {}
            return fallback;
        }
        /// <summary>The sentence a session left for when it ended by itself and cleanly (result.json, ended_note), or null.</summary>
        internal static string Note(string resultFile) {
            if (String.IsNullOrEmpty(resultFile) || !File.Exists(resultFile)) return null;
            try {
                var result = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(resultFile));
                object value;
                string note = result != null && result.TryGetValue("ended_note", out value) ? value as string : null;
                return String.IsNullOrWhiteSpace(note) ? null : note.Trim();
            } catch (IOException) {} catch (UnauthorizedAccessException) {} catch (ArgumentException) {} catch (InvalidOperationException) {}
            return null;
        }
        /// <summary>True when the session's result.json says every restoration passed ("clean": true). A start that failed
        /// (for example controllers still on) with the headset put back needs no Take back.</summary>
        internal static bool Restored(string resultFile) {
            if (String.IsNullOrEmpty(resultFile) || !File.Exists(resultFile)) return false;
            try {
                var result = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(resultFile));
                object value;
                return result != null && result.TryGetValue("clean", out value) && value is bool && (bool)value;
            } catch (IOException) {} catch (UnauthorizedAccessException) {} catch (ArgumentException) {} catch (InvalidOperationException) {}
            return false;
        }
        /// <summary>The text the Copy button puts on the clipboard: this PC's Windows user folder is written %USERPROFILE%, so a warning pasted into a
        /// public help request does not carry the person's name. The window itself shows the warning.</summary>
        internal static string ForCopy(string text, string profile = null) {
            if (String.IsNullOrEmpty(text)) return text;
            profile = (profile ?? Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) ?? "").TrimEnd('\\', '/');
            if (profile.Length == 0) return text;
            // A report may contain Windows paths, JSON-escaped paths and file URLs
            // in the same warning. Match only whole profile names.
            string[] parts = profile.Split('\\', '/');
            for (int i = 0; i < parts.Length; i++)
            {
                string literal = Regex.Escape(parts[i]);
                string encoded = Regex.Escape(Uri.EscapeDataString(parts[i]));
                parts[i] = literal == encoded || i == 0 ? literal : "(?:" + literal + "|" + encoded + ")";
            }
            string pattern = String.Join(@"[\\/]{1,2}", parts) + @"(?![\p{L}\p{M}\p{N}_.-])";
            text = Regex.Replace(text, pattern, "%USERPROFILE%", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
            return text;
        }
        internal string CopyText { get; private set; }
        private readonly TextBox body;
        private readonly string logSuffix;
        private string recoveryId, originalReason;
        internal void WatchRecovery(string id, string reason) {
            recoveryId = id;
            originalReason = reason;
        }
        internal void RecoveryStatus(string id, string status) {
            if (String.IsNullOrEmpty(id) || id != recoveryId || IsDisposed) return;
            body.Text = (originalReason + " " + status).ReplaceLineEndings();
            CopyText = ForCopy(body.Text + logSuffix);
        }
        internal SessionWarning(string title, string reason, string log) {
            Text = title; StartPosition = FormStartPosition.CenterParent;
            MinimumSize = new Size(490,235); ClientSize = new Size(640,250);
            Theme.Minimizable(this); MaximizeBox = false; Theme.Window(this);
            logSuffix = String.IsNullOrWhiteSpace(log) ? "" : Environment.NewLine + Environment.NewLine + "Log: " + log;
            CopyText = ForCopy(reason + logSuffix);
            body = new PFDMHeadset.Shown.NoteBox {Name="WarningText", Text=reason?.ReplaceLineEndings(), ReadOnly=true, Multiline=true,
                Dock=DockStyle.Fill, ScrollBars=ScrollBars.Vertical, Font=Theme.Font(10,FontStyle.Regular)};
            var copy = new Button {Text="Copy",AutoSize=true}; var ok = new Button {Text="OK",AutoSize=true, DialogResult=DialogResult.OK};
            copy.Click += delegate { try { Clipboard.SetDataObject(CopyText,true,4,60); }
                catch (System.Runtime.InteropServices.ExternalException) { body.Focus();body.SelectAll(); } };
            var buttons = new FlowLayoutPanel {Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft, AutoSize=true};
            buttons.Controls.Add(ok); buttons.Controls.Add(copy);
            var layout = new TableLayoutPanel {Dock=DockStyle.Fill,Padding=new Padding(14),RowCount=2,ColumnCount=1};
            layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.Controls.Add(body,0,0);layout.Controls.Add(buttons,0,1);Controls.Add(layout);
            AcceptButton=ok; CancelButton=ok;
            HoverHelp.Text["SessionWarning/Copy"]="Copies the complete warning and its log path to the clipboard. Your Windows user folder is written %USERPROFILE%, so your name is not in it.";
            HoverHelp.Text["SessionWarning/OK"]="Closes this warning.";HoverHelp.Apply(this);
        }
        internal static void Display(IWin32Window owner,string title,string reason,string log) {
            using(var warning=new SessionWarning(title,reason,log)) warning.ShowDialog(owner);
        }
    }
}
