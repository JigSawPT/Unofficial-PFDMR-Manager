// One-sentence explanations shown when the mouse rests on a control, and the inventory used to check
// that no interactive control is left without one (PFDMHeadset.exe --interface-inventory).
using System;
using System.Collections.Generic;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class HoverHelp
    {
        // Key: the control's visible text (buttons, check boxes, options) or its Name (lists, sliders, fields).
        // Each sentence says what happens when the control is used, in plain words.
        internal static readonly Dictionary<string, string> Text = HoverHelpText.Build();

        private static readonly Dictionary<Form, ToolTip> tips = new Dictionary<Form, ToolTip>();
        private static readonly Dictionary<Control, ToolTip> detachedTips = new Dictionary<Control, ToolTip>();
        private static readonly HashSet<Control> disabledHooks = new HashSet<Control>();
        // Controls whose full explanation is shown inline in their own window (for example the fix rows in
        // Manager functions and fixes, whose details appear in the panel below). Apply never attaches a hover
        // ToolTip popup to them, while Inventory still verifies they carry an explanation.
        private static readonly Dictionary<Control, string> inlineExplanations = new Dictionary<Control, string>();

        internal static void SetInlineExplanation(Control control, string text)
        {
            if (control == null) return;
            bool added = !inlineExplanations.ContainsKey(control);
            inlineExplanations[control] = text;
            if (added) control.Disposed += delegate { inlineExplanations.Remove(control); };
        }

        internal static bool IsInlineExplained(Control control)
        {
            return control != null && inlineExplanations.ContainsKey(control);
        }

        internal static string ToolTipText(Control control)
        {
            if (control == null) return "";
            Form form = control as Form ?? control.FindForm();
            ToolTip tip;
            if (form != null && tips.TryGetValue(form, out tip)) return tip.GetToolTip(control) ?? "";
            for (Control host = control; host != null; host = host.Parent)
                if (detachedTips.TryGetValue(host, out tip)) return tip.GetToolTip(control) ?? "";
            return "";
        }

        internal static bool Interactive(Control control)
        {
            if (control is ButtonBase || control is ComboBox || control is TrackBar || control is NumericUpDown ||
                control is ListView || control is System.Windows.Forms.ListBox || control is LinkLabel || control is CheckedListBox) return true;
            // The edit box inside a number field is part of that field, not a control of its own.
            if (control.Parent is NumericUpDown) return false;
            TextBoxBase box = control as TextBoxBase;
            return box != null && !box.ReadOnly;
        }

        internal static string Key(Control control)
        {
            if ((control is ButtonBase || control is LinkLabel) && !String.IsNullOrEmpty(control.Text)) return control.Text;
            return control.Name ?? "";
        }

        internal static string Find(Control control)
        {
            string key = Key(control), value;
            Form form = control.FindForm();
            // "Window/text" wins when two windows use the same text for different things.
            if (form != null && key.Length > 0 && Text.TryGetValue(form.GetType().Name + "/" + key, out value)) return value;
            if (key.Length > 0 && Text.TryGetValue(key, out value)) return value;
            // Texts that change while running ("Stop mouse control", "60 fps") fall back to the control's Name.
            if (!String.IsNullOrEmpty(control.Name) && Text.TryGetValue(control.Name, out value)) return value;
            return null;
        }

        // A help text that depends on the moment (the OpenXR runtime in use): replaces the one Apply set.
        internal static void Set(Control control, string text)
        {
            Form form = control.FindForm();
            ToolTip tip;
            if (form != null && tips.TryGetValue(form, out tip)) { tip.SetToolTip(control, text); return; }
            for (Control host = control; host != null; host = host.Parent)
                if (detachedTips.TryGetValue(host, out tip)) { tip.SetToolTip(control, text); return; }
        }

        private static ToolTip TipOf(Control control)
        {
            Form form = control.FindForm();
            ToolTip tip;
            if (form != null && tips.TryGetValue(form, out tip)) return tip;
            for (Control host = control; host != null; host = host.Parent)
                if (detachedTips.TryGetValue(host, out tip)) return tip;
            return null;
        }

        // Shows a help text at once under its control (an ⓘ that was clicked). True when it was shown.
        internal static bool ShowNow(Control control, string text)
        {
            ToolTip tip = TipOf(control);
            if (tip == null || String.IsNullOrEmpty(text) || !control.IsHandleCreated) return false;
            tip.Show(text, control, 0, control.Height + 2, tip.AutoPopDelay);
            return true;
        }

        internal static void HideNow(Control control)
        {
            ToolTip tip = TipOf(control);
            if (tip != null && control.IsHandleCreated) tip.Hide(control);
        }

        // Attach the explanations to every interactive control under root. Safe to call again after controls are added.
        internal static void Apply(Control root)
        {
            Form form = root as Form ?? root.FindForm();
            ToolTip tip = null;
            if (form != null && !tips.TryGetValue(form, out tip))
            {
                // With ShowAlways off, Windows shows a
                // tip only while this window is the active one, and Deactivate below switched the tips off until the
                // window was active again. The Manager often sits beside another window (the headset picture, a game),
                // so a help text showed only after a click on the window. Tips now show whenever the mouse rests.
                tip = new ToolTip { AutoPopDelay = 20000, InitialDelay = 500, ReshowDelay = 200, ShowAlways = true };
                Theme.Tip(tip);
                tips[form] = tip;
                Form owner = form; ToolTip owned = tip;
                form.Disposed += delegate { tips.Remove(owner); TipRest.Forget(owned); owned.Dispose(); };
                // A help text already showing stays up while the mouse does not move, even when another
                // window comes in front (seen over the Control window). Put it away
                // when this window stops being the active one; it comes back once the mouse has moved. Switched on again
                // at once, it came back by itself over the other window, also over another program's.
                form.Deactivate += delegate { TipRest.Sleep(owned); };
            }
            if (tip == null && !detachedTips.TryGetValue(root, out tip))
            {
                tip = new ToolTip { AutoPopDelay = 20000, InitialDelay = 500, ReshowDelay = 200, ShowAlways = true };
                Theme.Tip(tip);
                detachedTips[root] = tip;
                Control owner = root; ToolTip owned = tip;
                owner.Disposed += delegate { detachedTips.Remove(owner); owned.Dispose(); };
            }
            Walk(root, delegate(Control control)
            {
                // The ⓘ marks carry their own explanation.
                InfoMark info = control as InfoMark;
                if (info != null) { tip.SetToolTip(info, info.Help); return; }
                if (!Interactive(control)) return;
                if (inlineExplanations.ContainsKey(control))
                {
                    tip.SetToolTip(control, "");
                    return;
                }
                string text = Find(control);
                if (text == null) return;
                tip.SetToolTip(control, text);
                HookDisabled(control, tip);
            });
            if (form != null) foreach (ToolStripItem item in MenuItems(form))
            {
                string text;
                if (Text.TryGetValue(ToolStripMenuItem.OwnText(item), out text)) { item.ToolTipText = text; if (item.Owner != null) MenuTips(item.Owner); }
            }
        }

        private static readonly HashSet<ToolStrip> menuTips = new HashSet<ToolStrip>();

        // A menu's own help is one white line as long as its sentence. On a 1920 x 1080 display at 150 % it was wider than the
        // screen, covered the entries below it and took their click: "Save logs for a problem report" did nothing.
        // Menus show the same dark help as the windows, beside the menu.
        internal static void MenuTips(ToolStrip menu)
        {
            menu.ShowItemToolTips = false;
            if (!menuTips.Add(menu)) return;
            ToolTip tip = new ToolTip();
            Theme.Tip(tip);
            // A menu says nothing while the mouse moves over its entries, so look while it is open.
            Timer watch = new Timer { Interval = 100 };
            ToolStripItem under = null;
            int looks = 0;
            Action away = delegate { under = null; looks = 0; if (menu.IsHandleCreated) tip.Hide(menu); };
            watch.Tick += delegate
            {
                ToolStripItem now = menu.Visible ? menu.GetItemAt(menu.PointToClient(Cursor.Position)) : null;
                if (now != under) { away(); under = now; return; }
                if (now == null || String.IsNullOrEmpty(now.ToolTipText) || ++looks != 5) return;
                System.Drawing.Rectangle place = Theme.TipBesideMenu(menu.Bounds, menu.PointToScreen(now.Bounds.Location).Y, now.ToolTipText, menu, Screen.FromControl(menu).WorkingArea);
                if (place.IsEmpty) return;
                tip.Tag = place;
                tip.Show(now.ToolTipText, menu, menu.PointToClient(place.Location), 20000);
            };
            menu.VisibleChanged += delegate { away(); watch.Enabled = menu.Visible; };
            menu.Disposed += delegate { menuTips.Remove(menu); watch.Dispose(); tip.Dispose(); };
        }

        // Tips put away until the mouse really moves. When windows open and close Windows also sends a mouse message to
        // a mouse that stayed where it was; that one does not count.
        private sealed class TipRest : IMessageFilter
        {
            private static readonly Dictionary<ToolTip, System.Drawing.Point> asleep = new Dictionary<ToolTip, System.Drawing.Point>();
            private static TipRest filter;

            internal static void Sleep(ToolTip tip)
            {
                if (filter == null) Application.AddMessageFilter(filter = new TipRest());
                tip.Active = false;
                asleep[tip] = Cursor.Position;
            }

            internal static void Forget(ToolTip tip) { asleep.Remove(tip); }

            public bool PreFilterMessage(ref Message m)
            {
                if (m.Msg != 0x0200 || asleep.Count == 0) return false; // WM_MOUSEMOVE
                System.Drawing.Point now = Cursor.Position;
                foreach (ToolTip tip in new List<ToolTip>(asleep.Keys))
                    if (asleep[tip] != now) { asleep.Remove(tip); tip.Active = true; }
                return false;
            }
        }

        // Windows sends no mouse messages to a disabled control, so its help never shows (for example
        // "Pause apps if I take the headset off" while greyed out). The nearest enabled ancestor gets them instead, also
        // when a whole group is disabled: every ancestor shows the help of the disabled control under the mouse.
        private static void HookDisabled(Control control, ToolTip tip)
        {
            for (Control host = control.Parent; host != null; host = host.Parent)
            {
                if (disabledHooks.Contains(host)) continue;
                Control hooked = host;
                disabledHooks.Add(hooked);
                hooked.Disposed += delegate { disabledHooks.Remove(hooked); };
                Control shown = null;
                hooked.MouseMove += delegate(object sender, MouseEventArgs e)
                {
                    Control under = Deepest(hooked, e.Location);
                    // Enabled is false when the control or any of its containers is disabled.
                    Control target = under != null && !under.Enabled && !String.IsNullOrEmpty(tip.GetToolTip(under)) ? under : null;
                    if (target == shown) return;
                    shown = target;
                    if (target == null) tip.Hide(hooked);
                    else tip.Show(tip.GetToolTip(target), hooked, e.X + 12, e.Y + 20, tip.AutoPopDelay);
                };
                hooked.MouseLeave += delegate { if (shown != null) { shown = null; tip.Hide(hooked); } };
            }
        }

        // The innermost visible control under a point of host, or null when the point is on host itself.
        private static Control Deepest(Control host, System.Drawing.Point point)
        {
            Control current = host;
            while (true)
            {
                Control child = current.GetChildAtPoint(point, GetChildAtPointSkip.Invisible);
                if (child == null) return current == host ? null : current;
                point = child.PointToClient(current.PointToScreen(point));
                current = child;
            }
        }

        // Entries of the pop-up menus a window keeps in its fields (they are not in the control tree).
        private static List<ToolStripItem> MenuItems(Form form)
        {
            List<ToolStripItem> items = new List<ToolStripItem>();
            foreach (System.Reflection.FieldInfo field in form.GetType().GetFields(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Public))
            {
                ToolStrip strip = field.GetValue(form) as ToolStrip;
                if (strip == null) continue;
                foreach (ToolStripItem item in strip.Items) if (!(item is ToolStripSeparator)) items.Add(item);
            }
            return items;
        }

        private static void Walk(Control root, Action<Control> visit)
        {
            visit(root);
            foreach (Control child in root.Controls) Walk(child, visit);
        }

        internal sealed class Row
        {
            public string window, type, name, text, hover;
            public bool interactive;
        }

        internal static List<Row> Inventory(Form form, string label)
        {
            List<Row> rows = new List<Row>();
            Walk(form, delegate(Control control)
            {
                if (control == form || !Interactive(control)) return;
                string inlineText;
                string explanation = inlineExplanations.TryGetValue(control, out inlineText) ? inlineText : Find(control);
                rows.Add(new Row { window = label, type = control.GetType().Name, name = control.Name ?? "", text = control.Text ?? "", hover = explanation, interactive = true });
            });
            foreach (ToolStripItem item in MenuItems(form))
            {
                string text;
                rows.Add(new Row { window = label, type = "MenuItem", name = "", text = ToolStripMenuItem.OwnText(item), hover = Text.TryGetValue(ToolStripMenuItem.OwnText(item), out text) ? text : null, interactive = true });
            }
            return rows;
        }

        // Draws a window that was built but never shown into a PNG file. No Load event runs, so nothing starts.
        // Windows caps a top-level window at the size of the current monitor, so the window's contents are moved
        // into a plain panel of the real client size, and a dark title bar with the icon is drawn above them.
        internal static void Preview(Form form, string file, System.Drawing.Size size)
        {
            Panel host = new Panel { Size = size, BackColor = form.BackColor, ForeColor = form.ForeColor, Font = form.Font };
            Control[] children = new Control[form.Controls.Count];
            form.Controls.CopyTo(children, 0);
            host.Controls.AddRange(children);
            Walk(host, delegate(Control control) { IntPtr handle = control.Handle; });
            host.PerformLayout();
            const int bar = 32;
            using (System.Drawing.Bitmap content = new System.Drawing.Bitmap(size.Width, size.Height))
            using (System.Drawing.Bitmap image = new System.Drawing.Bitmap(size.Width + 2, size.Height + bar + 1))
            {
                host.DrawToBitmap(content, new System.Drawing.Rectangle(0, 0, size.Width, size.Height));
                using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(content))
                    Walk(host, delegate(Control control)
                    {
                        ComboBox combo = control as ComboBox;
                        if (combo == null || combo.FlatStyle != FlatStyle.Flat) return;
                        // Skip a list that a scrolling panel is hiding.
                        System.Drawing.Rectangle seen = combo.RectangleToScreen(combo.ClientRectangle);
                        for (Control parent = combo.Parent; parent != null && parent != host; parent = parent.Parent)
                            if (!parent.RectangleToScreen(parent.ClientRectangle).Contains(seen)) return;
                        System.Drawing.Point origin = host.PointToClient(combo.PointToScreen(System.Drawing.Point.Empty));
                        System.Drawing.Rectangle area = new System.Drawing.Rectangle(origin, combo.Size);
                        using (System.Drawing.SolidBrush back = new System.Drawing.SolidBrush(combo.BackColor)) g.FillRectangle(back, area);
                        TextRenderer.DrawText(g, combo.Text, combo.Font, System.Drawing.Rectangle.Inflate(area, -4, 0), combo.Enabled ? combo.ForeColor : Theme.DisabledText, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
                        int x = area.Right - 14, y = area.Top + area.Height / 2 - 2;
                        using (System.Drawing.SolidBrush arrow = new System.Drawing.SolidBrush(combo.ForeColor)) g.FillPolygon(arrow, new System.Drawing.Point[] { new System.Drawing.Point(x, y), new System.Drawing.Point(x + 8, y), new System.Drawing.Point(x + 4, y + 4) });
                    });
                // DrawToBitmap paints the children of a container in reverse order, so a text that reaches under an ⓘ
                // was drawn over it here, unlike in the window. Draw the marks again on top, inside what their parents show.
                using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(content))
                    Walk(host, delegate(Control control)
                    {
                        InfoMark info = control as InfoMark;
                        if (info == null || !info.Visible || info.Width <= 0 || info.Height <= 0) return;
                        System.Drawing.Rectangle seen = info.RectangleToScreen(info.ClientRectangle);
                        for (Control parent = info.Parent; parent != null; parent = parent.Parent)
                            seen.Intersect(parent.RectangleToScreen(parent.ClientRectangle));
                        if (seen.Width <= 0 || seen.Height <= 0) return;
                        using (System.Drawing.Bitmap mark = new System.Drawing.Bitmap(info.Width, info.Height))
                        {
                            info.DrawToBitmap(mark, new System.Drawing.Rectangle(0, 0, info.Width, info.Height));
                            System.Drawing.Point from = info.PointToClient(seen.Location), to = host.PointToClient(seen.Location);
                            g.DrawImage(mark, new System.Drawing.Rectangle(to, seen.Size), new System.Drawing.Rectangle(from, seen.Size), System.Drawing.GraphicsUnit.Pixel);
                        }
                    });
                using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(image))
                {
                    g.Clear(System.Drawing.Color.FromArgb(32, 32, 32));
                    if (form.Icon != null) using (System.Drawing.Icon small = new System.Drawing.Icon(form.Icon, 16, 16)) g.DrawIcon(small, new System.Drawing.Rectangle(10, 8, 16, 16));
                    using (System.Drawing.Font font = new System.Drawing.Font("Segoe UI", 9F))
                        TextRenderer.DrawText(g, form.Text, font, new System.Drawing.Point(34, 8), System.Drawing.Color.FromArgb(230, 230, 230), TextFormatFlags.NoPrefix);
                    g.DrawImage(content, 1, bar);
                }
                image.Save(file, System.Drawing.Imaging.ImageFormat.Png);
            }
            form.Controls.AddRange(children);
            host.Dispose();
        }

        // Prints every interactive control of every window as JSON. Exit code 1 when one has no explanation.
        internal static int Run(Func<List<Row>> collect)
        {
            List<Row> rows = collect();
            int missing = 0;
            foreach (Row row in rows) if (row.hover == null) missing++;
            // A window program has no console: write UTF-8 bytes straight to the redirected output.
            byte[] bytes = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new { controls = rows.Count, without_explanation = missing, rows = rows }) + Environment.NewLine);
            using (System.IO.Stream output = Console.OpenStandardOutput()) output.Write(bytes, 0, bytes.Length);
            return missing == 0 ? 0 : 1;
        }
    }
}
