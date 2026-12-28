// Window placement: the switch that arranges the Manager's windows around one another, and
// for each window the monitor and the place it opens in, with a drawing of the monitors that shows the result.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class WindowPlacementDialog : PFDMHeadset.Shown.Form
    {
        private readonly string appFolder;
        private readonly WindowLayout layout;
        private readonly Dictionary<string, string> names = MonitorNames.Read();
        private readonly Dictionary<string, string> ids = MonitorNames.Ids();
        private readonly CheckBox together = new CheckBox { Name = "windowsTogether", Text = "Arrange the Manager's windows around one another", AutoSize = true };
        private readonly Dictionary<WindowKind, ComboBox> monitors = new Dictionary<WindowKind, ComboBox>();
        private readonly Dictionary<WindowKind, ComboBox> places = new Dictionary<WindowKind, ComboBox>();
        private readonly Panel preview = new DoubleBufferedPanel { Dock = DockStyle.Fill, Margin = new Padding(0, 6, 0, 6) };
        private readonly Label status = new Label { Dock = DockStyle.Fill, ForeColor = Theme.Muted, TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button save = new Button { Name = "windowsSave", Text = "Save", Size = new Size(180, 38), Margin = new Padding(8, 4, 0, 0) };
        private readonly Button leave = new Button { Name = "windowsClose", Text = "Close", Size = new Size(180, 38), Margin = new Padding(8, 4, 0, 0) };

        internal event Action Saved;

        private const string TogetherNote = "One window sits centred; two stand side by side when they fit, or stay at natural size in a clean cascade (on narrow screens Main and Control maximize for Alt+Tab). " +
            "Windows move only when one opens or closes, so a window you move stays where you put it.";
        private const string SameMonitor = "Same monitor as the main window";

        private bool compact;
        private readonly Func<Size, int, Size> fitPage;
        internal Size FitPage(Size size, int available) => fitPage(size, available);

        internal WindowPlacementDialog(string folder)
        {
            appFolder = folder;
            layout = WindowLayout.Load(folder);
            Text = "Window placement";
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(980, 620);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            Theme.Minimizable(this); MaximizeBox = false; ShowInTaskbar = false;
            Theme.Window(this);

            TableLayoutPanel page = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7, Padding = new Padding(20, 16, 20, 14) };
            page.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            foreach (float height in new float[] { 30, 58, 30 }) page.RowStyles.Add(new RowStyle(SizeType.Absolute, height));
            page.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            page.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            page.RowStyles.Add(new RowStyle(SizeType.Absolute, 26));
            page.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
            Controls.Add(page);

            together.Margin = new Padding(0, 4, 0, 0);
            page.Controls.Add(together, 0, 0);
            page.Controls.Add(new Label { Text = TogetherNote, Dock = DockStyle.Fill, ForeColor = Theme.Muted, Margin = new Padding(20, 0, 0, 0) }, 0, 1);
            page.Controls.Add(new Label { Text = "Where each window opens", Dock = DockStyle.Fill, TextAlign = ContentAlignment.BottomLeft, Font = Theme.Font(10F, FontStyle.Bold) }, 0, 2);

            TableLayoutPanel grid = new TableLayoutPanel { Dock = DockStyle.Top, AutoSize = true, ColumnCount = 3, Margin = new Padding(0, 6, 0, 0) };
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 40));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 35));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 25));
            var labels = new Dictionary<WindowKind, TableLayoutPanel>();
            foreach (WindowKind kind in WindowKind.All)
            {
                TableLayoutPanel label = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Margin = new Padding(0, 2, 8, 2) };
                label.RowStyles.Add(new RowStyle(SizeType.Percent, 50)); label.RowStyles.Add(new RowStyle(SizeType.Percent, 50));
                label.Controls.Add(new Label { Text = kind.Label, Dock = DockStyle.Fill, TextAlign = ContentAlignment.BottomLeft, Font = Theme.Font(10F, FontStyle.Bold), Margin = new Padding(0) }, 0, 0);
                label.Controls.Add(new Label { Text = kind.Note, Dock = DockStyle.Fill, TextAlign = ContentAlignment.TopLeft, ForeColor = Theme.Muted, Font = Theme.Font(9F, FontStyle.Regular), Margin = new Padding(0) }, 0, 1);
                ComboBox monitor = new ComboBox { Name = "monitor_" + kind.Key, DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill, Margin = new Padding(0, 8, 8, 2) };
                ComboBox place = new ComboBox { Name = "place_" + kind.Key, DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill, Margin = new Padding(0, 8, 0, 2) };
                monitor.Items.Add(kind == WindowKind.Main ? "The monitor it is on" : SameMonitor);
                foreach (Screen screen in Screen.AllScreens) monitor.Items.Add(MonitorNames.Describe(screen, names));
                foreach (string value in WindowPlace.All) place.Items.Add(WindowPlace.Label(value));
                monitors[kind] = monitor; places[kind] = place;
                grid.RowStyles.Add(new RowStyle(SizeType.Absolute, 48));
                labels[kind] = label;
                grid.Controls.Add(label); grid.Controls.Add(monitor); grid.Controls.Add(place);
                monitor.SelectedIndexChanged += delegate { preview.Invalidate(); };
                // Where you left it keeps the monitor too, so the monitor list has nothing to choose then.
                ComboBox shownMonitor = monitor, shownPlace = place;
                place.SelectedIndexChanged += delegate { shownMonitor.Enabled = WindowPlace.All[Math.Max(0, shownPlace.SelectedIndex)] != WindowPlace.Remember; preview.Invalidate(); };
            }
            page.Controls.Add(grid, 0, 3);
            preview.BackColor = Theme.Surface;
            preview.Paint += PaintPreview;
            page.Controls.Add(preview, 0, 4);
            page.Controls.Add(status, 0, 5);
            FlowLayoutPanel buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft, Margin = new Padding(0) };
            buttons.Controls.Add(leave); buttons.Controls.Add(save);
            page.Controls.Add(buttons, 0, 6);
            together.CheckedChanged += delegate { preview.Invalidate(); };
            save.Click += delegate { Save(); };
            leave.Click += delegate { Close(); };
            AcceptButton = save;
            Show(layout);
            Theme.Apply(this, save);
            HoverHelp.Apply(this);
            fitPage = delegate(Size size, int available) {
                int U(int n) => (int)Math.Round(n * Theme.Scale(this));
                bool stacked = available < size.Width;
                if (stacked == compact) return stacked ? new Size(U(530), U(930)) : size;
                compact = stacked;
                page.SuspendLayout();
                grid.SuspendLayout();
                page.RowStyles[1].Height = U(stacked ? 104 : 58);
                grid.ColumnStyles.Clear();
                grid.ColumnCount = stacked ? 2 : 3;
                if (!stacked) grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 40));
                grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, stacked ? 56 : 35));
                grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, stacked ? 44 : 25));
                grid.RowStyles.Clear();
                int row = 0;
                foreach (WindowKind kind in WindowKind.All)
                {
                    grid.RowStyles.Add(new RowStyle(SizeType.Absolute, U(48)));
                    grid.SetCellPosition(labels[kind], new TableLayoutPanelCellPosition(0, row));
                    grid.SetColumnSpan(labels[kind], stacked ? 2 : 1);
                    if (stacked) { row++; grid.RowStyles.Add(new RowStyle(SizeType.Absolute, U(44))); }
                    grid.SetCellPosition(monitors[kind], new TableLayoutPanelCellPosition(stacked ? 0 : 1, row));
                    grid.SetCellPosition(places[kind], new TableLayoutPanelCellPosition(stacked ? 1 : 2, row++));
                }
                grid.RowCount = row;
                grid.ResumeLayout(true);
                page.ResumeLayout(true);
                return stacked ? new Size(U(530), U(930)) : size;
            };
        }

        private void Show(WindowLayout values)
        {
            together.Checked = values.ArrangeTogether;
            Screen[] screens = Screen.AllScreens;
            foreach (WindowKind kind in WindowKind.All)
            {
                WindowChoice choice = values.For(kind);
                int index = Array.FindIndex(screens, screen => String.Equals(MonitorNames.Id(screen, ids), choice.Monitor, StringComparison.OrdinalIgnoreCase) || screen.DeviceName == choice.Monitor);
                monitors[kind].SelectedIndex = index < 0 ? 0 : index + 1;
                places[kind].SelectedIndex = Math.Max(0, Array.IndexOf(WindowPlace.All, choice.Place));
            }
        }

        private WindowChoice Chosen(WindowKind kind) { return Chosen(kind, layout); }

        // What the lists say for a window. Where you left it keeps the monitor, the place and the maximized state last seen.
        private WindowChoice Chosen(WindowKind kind, WindowLayout seen)
        {
            Screen[] screens = Screen.AllScreens;
            int monitor = monitors[kind].SelectedIndex;
            string place = WindowPlace.All[Math.Max(0, places[kind].SelectedIndex)];
            WindowChoice last = seen.For(kind);
            return new WindowChoice {
                Monitor = place == WindowPlace.Remember ? last.Monitor : monitor > 0 && monitor <= screens.Length ? MonitorNames.Id(screens[monitor - 1], ids) : "",
                Place = place,
                Last = last.Last,
                Maximized = last.Maximized };
        }

        private void Save()
        {
            layout.ArrangeTogether = together.Checked;
            // The windows may have moved since this window opened: take where they were left from the file as it is now.
            WindowLayout now = WindowLayout.Load(appFolder);
            foreach (WindowKind kind in WindowKind.All) layout.Choices[kind.Key] = Chosen(kind, now);
            try
            {
                layout.Save(appFolder);
                status.Text = "Saved. Windows that open from now on follow these choices.";
                if (Saved != null) Saved();
            }
            catch (Exception error) { status.Text = "Your choices could not be saved: " + error.Message; }
        }

        // Preserve the desktop map. If its labels would be clipped, use the spare width for
        // a labelled detail view per display, with the same window positions inside each one.
        internal static RectangleF[] PreviewBoxes(Rectangle area, RectangleF[] map, SizeF[] labels)
        {
            bool fits = true;
            for (int i = 0; i < map.Length; i++)
                if (map[i].Width < labels[i].Width + 12 || map[i].Height < labels[i].Height + 24) fits = false;
            if (fits) return map;
            float left = area.Left + area.Width / 4f;
            float step = (area.Right - left) / map.Length;
            RectangleF[] detail = new RectangleF[map.Length];
            for (int i = 0; i < detail.Length; i++)
                detail[i] = new RectangleF(left + step * i + 5, area.Top, step - 10, area.Height);
            return detail;
        }

        private void PaintPreview(object sender, PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            Screen[] screens = Screen.AllScreens;
            if (screens.Length == 0) return;
            Rectangle all = screens[0].Bounds;
            foreach (Screen screen in screens) all = Rectangle.Union(all, screen.Bounds);
            Rectangle area = Rectangle.Inflate(preview.ClientRectangle, -14, -12);
            string legend = Language.Show("Arranged windows in green (up to four at once), fixed places in orange; the main window's monitor has the orange edge.");
            if (area.Width <= 4) return;
            int legendHeight = (int)Math.Ceiling(g.MeasureString(legend, Font, area.Width).Height);
            using (SolidBrush muted = new SolidBrush(Theme.Muted)) g.DrawString(legend, Font, muted,
                new RectangleF(area.Left, area.Bottom - legendHeight, area.Width, legendHeight));
            area.Height -= legendHeight + 4;
            if (area.Width <= 4 || area.Height <= 0) return;
            float scale = Math.Min(area.Width / (float)all.Width, area.Height / (float)all.Height);
            Screen mainScreen = Owner != null ? Screen.FromControl(Owner) : Screen.PrimaryScreen;
            using (Font small = Theme.Font(8.5F * Theme.FontScale(preview), FontStyle.Regular))
            using (Font bold = Theme.Font(8.5F * Theme.FontScale(preview), FontStyle.Bold))
            {
                float line = (float)Math.Ceiling(Math.Max(small.GetHeight(g), bold.GetHeight(g))) + 2;
                RectangleF[] mapBoxes = new RectangleF[screens.Length];
                SizeF[] labels = new SizeF[screens.Length];
                for (int i = 0; i < screens.Length; i++)
                {
                    Screen screen = screens[i];
                    Rectangle bounds = screen.Bounds;
                    mapBoxes[i] = new RectangleF((bounds.X - all.X) * scale, (bounds.Y - all.Y) * scale, bounds.Width * scale, bounds.Height * scale);
                    SizeF title = g.MeasureString(MonitorNames.Name(screen, names), bold);
                    SizeF size = g.MeasureString(MonitorNames.Size(screen), small);
                    labels[i] = new SizeF(Math.Max(title.Width, size.Width), 2 * line);
                }
                RectangleF[] boxes = PreviewBoxes(area, mapBoxes, labels);
                bool detail = boxes != mapBoxes;
                float mapWidth = detail ? area.Width / 4f : area.Width;
                float mapScale = Math.Min(1, (mapWidth - 4) / (all.Width * scale));
                for (int i = 0; i < screens.Length; i++)
                {
                    Screen screen = screens[i];
                    RectangleF outline = mapBoxes[i];
                    outline = new RectangleF(area.X + (mapWidth - all.Width * scale * mapScale) / 2 + outline.X * mapScale,
                        area.Y + (area.Height - all.Height * scale * mapScale) / 2 + outline.Y * mapScale,
                        outline.Width * mapScale, outline.Height * mapScale);
                    string marker = ((char)('A' + i)).ToString();
                    if (detail) Draw(g, outline, marker, screen.DeviceName == mainScreen.DeviceName ? Theme.Accent : Theme.Edge, false, bold);
                    else boxes[i] = outline;
                    RectangleF box = boxes[i];
                    using (GraphicsPath path = Rounded(box, 6))
                    using (SolidBrush fill = new SolidBrush(Theme.Raised))
                    using (Pen edge = new Pen(screen.DeviceName == mainScreen.DeviceName ? Theme.Accent : Theme.Edge, 1.5F)) { g.FillPath(fill, path); g.DrawPath(edge, path); }
                    using (SolidBrush ink = new SolidBrush(Theme.Ink))
                    using (SolidBrush muted = new SolidBrush(Theme.Muted))
                    using (StringFormat format = new StringFormat { Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap })
                    {
                        g.DrawString((detail ? marker + "   " : "") + MonitorNames.Name(screen, names), bold, ink, new RectangleF(box.X + 6, box.Y + 4, box.Width - 12, line), format);
                        g.DrawString(Language.Show(MonitorNames.Size(screen)), small, muted, new RectangleF(box.X + 6, box.Y + 4 + line, box.Width - 12, line), format);
                    }
                }
                // Keep each window relative to its own screen below the label.
                Func<Rectangle, RectangleF> map = r => {
                    Screen target = Screen.FromRectangle(r);
                    int index = Array.FindIndex(screens, s => s.DeviceName == target.DeviceName);
                    if (index < 0) return RectangleF.Empty;
                    Rectangle bounds = target.Bounds;
                    RectangleF box = boxes[index];
                    float header = 6 + 2 * line;
                    float sx = box.Width / bounds.Width, sy = Math.Max(0, box.Height - header) / bounds.Height;
                    return new RectangleF(box.X + (r.X - bounds.X) * sx, box.Y + header + (r.Y - bounds.Y) * sy, r.Width * sx, r.Height * sy);
                };
                // Two windows can occupy the same place. Paint their names once above both outlines.
                var captions = new List<(RectangleF Box, string Text)>();
                void DrawSlot(Rectangle slot, string title, Color colour, bool dashed)
                {
                    RectangleF box = map(slot);
                    if (box.Width <= 0 || box.Height <= 0) return;
                    Draw(g, box, "", colour, dashed, bold);
                    for (int i = captions.Count - 1; i >= 0; i--)
                    {
                        if (!box.IntersectsWith(captions[i].Box)) continue;
                        box = RectangleF.Union(box, captions[i].Box);
                        title = captions[i].Text + " · " + title;
                        captions.RemoveAt(i);
                    }
                    captions.Add((box, title));
                }
                Dictionary<string, List<WindowKind>> together = new Dictionary<string, List<WindowKind>>();
                foreach (WindowKind kind in WindowKind.All)
                {
                    WindowChoice choice = Chosen(kind);
                    Screen screen = WindowLayout.Monitor(choice.Monitor) ?? mainScreen;
                    if (choice.Place == WindowPlace.Arrange)
                    {
                        if (!together.ContainsKey(screen.DeviceName)) together[screen.DeviceName] = new List<WindowKind>();
                        together[screen.DeviceName].Add(kind);
                        continue;
                    }
                    if (choice.Place == WindowPlace.Remember && !choice.Last.HasValue) continue;
                    Rectangle slot = choice.Place == WindowPlace.Remember ? choice.Last.Value : Shrink(WindowPlace.Slot(screen.WorkingArea, choice.Place), choice.Place == WindowPlace.Centre);
                    DrawSlot(slot, kind.Short, Theme.Accent, false);
                }
                foreach (KeyValuePair<string, List<WindowKind>> group in together)
                {
                    Screen screen = WindowLayout.Monitor(group.Key) ?? mainScreen;
                    List<WindowKind> kinds = group.Value;
                    string label = String.Join(" · ", kinds.ConvertAll(k => k.Short).ToArray());
                    Rectangle[] slots = this.together.Checked ? WindowArranger.Slots(screen.WorkingArea, Math.Min(4, kinds.Count)) : null;
                    if (slots == null) { DrawSlot(Shrink(screen.WorkingArea, true), label, Theme.Muted, true); continue; }
                    for (int i = 0; i < slots.Length && i < kinds.Count; i++) DrawSlot(Rectangle.Inflate(slots[i], -slots[i].Width / 20, -slots[i].Height / 20), kinds[i].Short, Theme.Good, true);
                }
                using (SolidBrush ink = new SolidBrush(Theme.Ink))
                using (StringFormat format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                {
                    foreach (var caption in captions) g.DrawString(Language.Show(caption.Text), bold, ink, caption.Box, format);
                }
            }
        }

        private static Rectangle Shrink(Rectangle r, bool centre)
        {
            return centre ? Rectangle.Inflate(r, -r.Width / 4, -r.Height / 4) : Rectangle.Inflate(r, -r.Width / 20, -r.Height / 20);
        }

        private static void Draw(Graphics g, RectangleF box, string text, Color colour, bool dashed, Font font)
        {
            using (GraphicsPath path = Rounded(box, 4))
            using (SolidBrush fill = new SolidBrush(Color.FromArgb(46, colour)))
            using (Pen pen = new Pen(colour, 1.5F) { DashStyle = dashed ? DashStyle.Dash : DashStyle.Solid })
            using (SolidBrush ink = new SolidBrush(Theme.Ink))
            using (StringFormat format = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap })
            {
                g.FillPath(fill, path); g.DrawPath(pen, path);
                if (text.Length > 0) g.DrawString(Language.Show(text), font, ink, RectangleF.Inflate(box, -2, -1), format);
            }
        }

        private static GraphicsPath Rounded(RectangleF r, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float d = Math.Min(radius * 2, Math.Min(r.Width, r.Height));
            if (d <= 0) { path.AddRectangle(r); return path; }
            path.AddArc(r.X, r.Y, d, d, 180, 90); path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90); path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        private sealed class DoubleBufferedPanel : Panel { internal DoubleBufferedPanel() { DoubleBuffered = true; ResizeRedraw = true; } }
    }
}
