// The language of the windows. Inside the program every text stays in English, because some code goes by it (a message that starts with
// certain words, the name of a button). It is translated only when it is drawn, so with English nothing below does anything.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Forms = System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class Language
    {
        internal const string English = "en", German = "de";
        internal static readonly string[] Codes = { English, German };
        internal static readonly string[] Names = { "English", "Deutsch" };      // each in its own language

        private sealed class Template { internal Regex Match; internal string Shown, Longest; internal int Size; }
        private static readonly object gate = new object();
        private static Dictionary<string, string> whole = new Dictionary<string, string>(StringComparer.Ordinal);
        private static List<Template> templates = new List<Template>();
        private static readonly Dictionary<string, string> cache = new Dictionary<string, string>(StringComparer.Ordinal);
        private static readonly string Missing = Environment.GetEnvironmentVariable("PFDM_LANGUAGE_MISSING");      // a file for the texts with no translation
        internal static string Current { get; private set; } = English;
        internal static bool On { get { return Current != English; } }

        internal static string ChoicePath(string appFolder) { return Path.Combine(appFolder, "state", "language.json"); }

        /// <summary>What the person chose; with no choice, English.</summary>
        internal static string Chosen(string appFolder)
        {
            string forced = Environment.GetEnvironmentVariable("PFDM_LANGUAGE");
            if (Codes.Contains(forced)) return forced;
            try
            {
                object saved;
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(ChoicePath(appFolder)));
                if (data != null && data.TryGetValue("language", out saved) && Codes.Contains(saved as string)) return (string)saved;
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException || error is ArgumentException || error is InvalidOperationException) { }
            return English;
        }

        internal static void Save(string appFolder, string code)
        {
            string path = ChoicePath(appFolder);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, new JavaScriptSerializer().Serialize(new Dictionary<string, object> { { "language", code } }), new UTF8Encoding(false));
            Environment.SetEnvironmentVariable("PFDM_LANGUAGE", code);       // for the windows opened from now on
        }

        // Said in the language that was chosen: it is for the person who reads that one.
        private static readonly Dictionary<string, string> Next = new Dictionary<string, string> {
            { English, "The Manager will be in English the next time it opens. Close it with Manager \u2192 Exit Manager and open it again." },
            { German, "Der Manager ist beim n\u00e4chsten \u00d6ffnen auf Deutsch. Schlie\u00df ihn \u00fcber Manager \u2192 Manager beenden (Exit Manager) und \u00f6ffne ihn wieder." } };

        /// <summary>"Language" in the Manager menu, with the name in both languages: whoever needs it may not read the one in use.</summary>
        internal static Forms.ToolStripMenuItem Menu(Forms.IWin32Window owner, string appFolder)
        {
            var menu = new Forms.ToolStripMenuItem("Language \u00b7 Sprache") { Name = "languageMenu" };
            for (int i = 0; i < Codes.Length; i++)
            {
                string code = Codes[i];
                var item = new Forms.ToolStripMenuItem(Names[i]) { Name = "language-" + code, Checked = code == Current };
                item.Click += delegate
                {
                    try { Save(appFolder, code); }
                    catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
                    {
                        Forms.MessageBox.Show(owner, error.Message, "Unofficial PFDMR Manager", Forms.MessageBoxButtons.OK, Forms.MessageBoxIcon.Warning);
                        return;
                    }
                    foreach (Forms.ToolStripMenuItem other in menu.DropDownItems) other.Checked = other == item;
                    if (code != Current) Forms.MessageBox.Show(owner, Next[code], "Unofficial PFDMR Manager", Forms.MessageBoxButtons.OK, Forms.MessageBoxIcon.Information);
                };
                menu.DropDownItems.Add(item);
            }
            return menu;
        }

        /// <summary>Read the language's texts. One that cannot be read leaves the windows in English.</summary>
        internal static void Start(string appFolder)
        {
            string code = Chosen(appFolder);
            Environment.SetEnvironmentVariable("PFDM_LANGUAGE", code);       // the control window and the others it starts
            if (code != English) try { Load(Path.Combine(appFolder, "languages", code + ".json"), code); } catch (Exception) { Current = English; }
        }

        internal static void Load(string file, string code)
        {
            var data = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Deserialize<Dictionary<string, object>>(File.ReadAllText(file, Encoding.UTF8));
            var texts = ((Dictionary<string, object>)data["texts"]).ToDictionary(p => p.Key, p => (string)p.Value, StringComparer.Ordinal);
            var made = new List<Template>();
            foreach (KeyValuePair<string, object> row in (Dictionary<string, object>)data["templates"])
            {
                string[] pieces = Regex.Split(row.Key, @"\{\d+\}");
                made.Add(new Template {
                    Match = new Regex("^" + String.Join("(.+?)", pieces.Select(Regex.Escape)) + "$", RegexOptions.Singleline | RegexOptions.CultureInvariant),
                    Shown = (string)row.Value, Longest = pieces.OrderByDescending(p => p.Length).First(), Size = pieces.Sum(p => p.Length) });
            }
            lock (gate) { whole = texts; templates = made.OrderByDescending(t => t.Size).ToList(); cache.Clear(); Current = code; }
        }

        /// <summary>The text as the person reads it. A text with no translation is shown as it is.</summary>
        internal static string Show(string text)
        {
            if (!On || String.IsNullOrEmpty(text)) return text;
            lock (gate)
            {
                string shown;
                if (cache.TryGetValue(text, out shown)) return shown;
                if (cache.Count > 5000) cache.Clear();
                shown = Find(text, 0);
                if (shown == null && Missing != null) Note(text);
                if (shown != null) cache[shown] = shown;      // already in the language: a control may ask twice
                return cache[text] = shown ?? text;
            }
        }

        private static readonly Regex Ends = new Regex(@"(?<=[.!?…])(?= )"), Colons = new Regex("(?<=:)(?= )");
        private static readonly string[] Between = { " · ", " | ", "; " };

        private static string Find(string text, int depth)
        {
            string shown;
            if (whole.TryGetValue(text, out shown)) return shown;
            string bare = text.Trim();
            if (bare.Length == 0) return null;
            if (bare.Length != text.Length)
            {
                shown = Find(bare, depth);
                return shown == null ? null : text.Substring(0, text.IndexOf(bare[0])) + shown + text.Substring(text.TrimEnd().Length);
            }
            if ((text[text.Length - 1] == '.' || text[text.Length - 1] == ':') && whole.TryGetValue(text.Substring(0, text.Length - 1), out shown)) return shown + text[text.Length - 1];
            if (depth > 6) return null;
            if (text.IndexOf('\n') < 0 || text.Length < 400)
                foreach (Template template in templates)
                {
                    if (text.IndexOf(template.Longest, StringComparison.Ordinal) < 0) continue;
                    Match match = template.Match.Match(text);
                    if (!match.Success) continue;
                    // "{0} min ago" is about one part of "Headset 67% · 1 min ago", not about all of it.
                    if (text.Contains(" · ") && match.Groups.Cast<Group>().Skip(1).Any(g => g.Value.Contains(" · "))) continue;
                    return Regex.Replace(template.Shown, @"\{(\d+)\}", hole => {
                        string value = match.Groups[Int32.Parse(hole.Groups[1].Value, CultureInfo.InvariantCulture) + 1].Value;
                        return Part(value, depth) ?? value;
                    });
                }
            if (text.Contains("\n")) return Pieces(text.Split('\n'), "\n", depth);
            if (text.StartsWith("• ", StringComparison.Ordinal)) { shown = Part(text.Substring(2), depth); return shown == null ? null : "• " + shown; }
            string[] sentences = Ends.Split(text);
            if (sentences.Length > 1) return Pieces(sentences, "", depth);
            foreach (string separator in Between)
                if (text.Contains(separator)) return Pieces(text.Split(new[] { separator }, StringSplitOptions.None), separator, depth);
            if (text.Contains("  ")) return Columns(Regex.Split(text, "( {2,})"), depth);
            sentences = Colons.Split(text);
            return sentences.Length > 1 ? Pieces(sentences, "", depth) : null;
        }

        private static string Part(string text, int depth)
        {
            string shown = Find(text, depth + 1);
            if (shown == null && Missing != null && text.Trim().Contains(" ")) Note(text);
            return shown;
        }

        private static void Note(string text) { try { File.AppendAllText(Missing, new JavaScriptSerializer().Serialize(text) + "\n"); } catch (IOException) { } }

        /// <summary>A table written with spaces: every column starts where it did, when its text still fits.</summary>
        private static string Columns(string[] cells, int depth)
        {
            string line = ""; int wanted = 0; bool any = false;
            for (int i = 0; i < cells.Length; i += 2)
            {
                string shown = cells[i].Length == 0 ? null : Part(cells[i], depth);
                any = any || shown != null;
                line += shown ?? cells[i];
                if (i + 1 < cells.Length) { wanted += cells[i].Length + cells[i + 1].Length; line = line.PadRight(Math.Max(wanted, line.Length + 2)); }
            }
            return any ? line : null;
        }

        private static string Pieces(string[] pieces, string separator, int depth)
        {
            bool any = false;
            for (int i = 0; i < pieces.Length; i++)
            {
                string shown = pieces[i].Length == 0 ? null : Part(pieces[i], depth);
                if (shown != null) { pieces[i] = shown; any = true; }
            }
            return any ? String.Join(separator, pieces) : null;
        }
    }
}

// The same controls, drawn in the chosen language. GlobalUsings.cs puts them in place of Windows' own in every window of the program.
namespace PFDMHeadset.Shown
{
    internal static class TextRenderer
    {
        private static string S(string text) { return Language.Show(text); }
        internal static void DrawText(IDeviceContext g, string text, Font font, Point at, Color color) { Forms.TextRenderer.DrawText(g, S(text), font, at, color); }
        internal static void DrawText(IDeviceContext g, string text, Font font, Point at, Color color, Forms.TextFormatFlags flags) { Forms.TextRenderer.DrawText(g, S(text), font, at, color, flags); }
        internal static void DrawText(IDeviceContext g, string text, Font font, Rectangle box, Color color) { Forms.TextRenderer.DrawText(g, S(text), font, box, color); }
        internal static void DrawText(IDeviceContext g, string text, Font font, Rectangle box, Color color, Forms.TextFormatFlags flags) { Forms.TextRenderer.DrawText(g, S(text), font, box, color, flags); }
        internal static Size MeasureText(string text, Font font) { return Forms.TextRenderer.MeasureText(S(text), font); }
        internal static Size MeasureText(string text, Font font, Size room) { return Forms.TextRenderer.MeasureText(S(text), font, room); }
        internal static Size MeasureText(string text, Font font, Size room, Forms.TextFormatFlags flags) { return Forms.TextRenderer.MeasureText(S(text), font, room, flags); }
        internal static Size MeasureText(IDeviceContext g, string text, Font font) { return Forms.TextRenderer.MeasureText(g, S(text), font); }
        internal static Size MeasureText(IDeviceContext g, string text, Font font, Size room) { return Forms.TextRenderer.MeasureText(g, S(text), font, room); }
        internal static Size MeasureText(IDeviceContext g, string text, Font font, Size room, Forms.TextFormatFlags flags) { return Forms.TextRenderer.MeasureText(g, S(text), font, room, flags); }
    }

    // While a control draws or measures itself its Text is the shown one; at any other moment it is the program's own.
    internal class Label : Forms.Label
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
        public override Size GetPreferredSize(Size room) { bool was = showing; showing = true; try { return base.GetPreferredSize(room); } finally { showing = was; } }
    }
    internal class LinkLabel : Forms.LinkLabel
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
        public override Size GetPreferredSize(Size room) { bool was = showing; showing = true; try { return base.GetPreferredSize(room); } finally { showing = was; } }
    }
    internal class Button : Forms.Button
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
        public override Size GetPreferredSize(Size room) { bool was = showing; showing = true; try { return base.GetPreferredSize(room); } finally { showing = was; } }
    }
    internal class CheckBox : Forms.CheckBox
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
        public override Size GetPreferredSize(Size room) { bool was = showing; showing = true; try { return base.GetPreferredSize(room); } finally { showing = was; } }
    }
    internal class RadioButton : Forms.RadioButton
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
        public override Size GetPreferredSize(Size room) { bool was = showing; showing = true; try { return base.GetPreferredSize(room); } finally { showing = was; } }
    }
    internal class GroupBox : Forms.GroupBox
    {
        private bool showing;
        public override string Text { get { return showing ? Language.Show(base.Text) : base.Text; } set { base.Text = value; } }
        protected override void OnPaint(Forms.PaintEventArgs e) { bool was = showing; showing = true; try { base.OnPaint(e); } finally { showing = was; } }
    }
    internal class ToolStripMenuItem : Forms.ToolStripMenuItem
    {
        internal ToolStripMenuItem() { }
        internal ToolStripMenuItem(string text) : base(Language.Show(text)) { Own = text; }
        internal ToolStripMenuItem(string text, Image image, EventHandler click) : base(Language.Show(text), image, click) { Own = text; }
        public override string Text { get { return base.Text; } set { Own = value; base.Text = Language.Show(value); } }
        /// <summary>The program's own words for this entry.</summary>
        internal string Own { get; private set; }
        internal static string OwnText(Forms.ToolStripItem item) { var made = item as ToolStripMenuItem; return (made == null ? item.Text : made.Own) ?? ""; }
    }
    // The list keeps the program's own words; only what is written in the box is translated.
    internal class ComboBox : Forms.ComboBox
    {
        internal ComboBox() { if (Language.On) { FormattingEnabled = true; Format += Translate; } }
        internal static void Translate(object sender, Forms.ListControlConvertEventArgs e) { string text = e.ListItem as string; if (text != null) e.Value = Language.Show(text); }
    }
    internal class ListBox : Forms.ListBox
    {
        internal ListBox() { if (Language.On) { FormattingEnabled = true; Format += ComboBox.Translate; } }
    }
    internal class Form : Forms.Form
    {
        // Windows has the shown text. "own" comes last: a text that is already the control's own is not sent to Windows.
        private string own;
        public override string Text { get { return own ?? base.Text; } set { own = null; base.Text = Language.Show(value); own = value; } }
    }
    /// <summary>A box of text that is only read, for the ones a person can select and copy.</summary>
    internal class NoteBox : Forms.TextBox
    {
        // Windows has the shown text. "own" comes last: a text that is already the control's own is not sent to Windows.
        private string own;
        public override string Text { get { return own ?? base.Text; } set { own = null; base.Text = Language.Show(value); own = value; } }
    }
    internal static class MessageBox
    {
        internal static Forms.DialogResult Show(string text, string title, Forms.MessageBoxButtons buttons, Forms.MessageBoxIcon icon) { return Forms.MessageBox.Show(Language.Show(text), Language.Show(title), buttons, icon); }
        internal static Forms.DialogResult Show(Forms.IWin32Window owner, string text, string title, Forms.MessageBoxButtons buttons, Forms.MessageBoxIcon icon) { return Forms.MessageBox.Show(owner, Language.Show(text), Language.Show(title), buttons, icon); }
        internal static Forms.DialogResult Show(Forms.IWin32Window owner, string text, string title, Forms.MessageBoxButtons buttons, Forms.MessageBoxIcon icon, Forms.MessageBoxDefaultButton first) { return Forms.MessageBox.Show(owner, Language.Show(text), Language.Show(title), buttons, icon, first); }
    }
}
