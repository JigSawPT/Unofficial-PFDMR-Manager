// One look for every window: soft graphite surfaces, gentle contrast and one warm gradient for the main action.
// Only appearance lives here. Control types, names, texts and behaviour stay as each window defines them.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal static class Theme
    {
        internal static readonly Color Page = Color.FromArgb(21, 23, 27);
        internal static readonly Color Surface = Color.FromArgb(29, 32, 37);
        internal static readonly Color Raised = Color.FromArgb(39, 43, 50);
        internal static readonly Color Hover = Color.FromArgb(49, 54, 62);
        internal static readonly Color Pressed = Color.FromArgb(58, 64, 73);
        internal static readonly Color Line = Color.FromArgb(40, 44, 51);
        internal static readonly Color Edge = Color.FromArgb(56, 61, 70);
        internal static readonly Color Ink = Color.FromArgb(226, 229, 234);
        internal static readonly Color Muted = Color.FromArgb(139, 146, 157);
        internal static readonly Color Disabled = Color.FromArgb(33, 36, 42);
        internal static readonly Color DisabledText = Color.FromArgb(94, 100, 110);
        // The two ends of the accent gradient, and a single accent colour for values and marks.
        internal static readonly Color AccentStart = Color.FromArgb(246, 196, 112);
        internal static readonly Color AccentEnd = Color.FromArgb(236, 104, 98);
        internal static readonly Color Accent = Color.FromArgb(242, 176, 106);
        internal static readonly Color OnAccent = Color.White;
        internal static readonly Color Good = Color.FromArgb(94, 205, 150);
        internal static readonly Color Danger = Color.FromArgb(240, 128, 128);
        internal static readonly Color Warning = Color.FromArgb(240, 200, 96);
        // Kept as names used by the windows: the title band and the accent colour for text.
        internal static readonly Color Navy = Surface;
        internal static readonly Color Teal = Accent;

        internal enum Kind { Secondary, Primary, Danger }

        private sealed class ButtonState { public Kind Kind; public bool Over, Down; }
        private static readonly Dictionary<Button, ButtonState> buttons = new Dictionary<Button, ButtonState>();
        private static readonly HashSet<Control> marks = new HashSet<Control>();
        private static readonly HashSet<Button> dropdowns = new HashSet<Button>();
        private static readonly HashSet<Control> outlined = new HashSet<Control>();
        private static Icon icon;

        [DllImport("dwmapi.dll")] private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
        [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)] private static extern int SetWindowTheme(IntPtr window, string application, string idList);

        internal static Font Font(float size, FontStyle style)
        {
            // Bold, as in the main window.
            return new Font("Segoe UI", size, style);
        }

        // Keep the zoom with its window. Late-created rows and owner-drawn content
        // must use the same factor as the controls measured when the window opened.
        private static readonly ConditionalWeakTable<Form, StrongBox<float>> textZoom = new();

        internal static float TextZoom(Control control)
        {
            Form form = control?.FindForm();
            return form != null && textZoom.TryGetValue(form, out var value) ? value.Value : 1F;
        }

        // The scale this process began with: the main display's (144 at 150 %). A control has it until its window exists.
        private static int startDpi;
        internal static int StartDpi { get { if (startDpi == 0) using (Control probe = new Control()) startDpi = Math.Max(96, probe.DeviceDpi); return startDpi; } }

        internal static float Scale(Control control)
        {
            // Every window is built in pixels at 100 % and scaled once, when it is created (PrepareWindow).
            Form form = control.FindForm();
            int from = form != null && form.IsHandleCreated ? 96 : StartDpi;
            return control.DeviceDpi / (float)from * TextZoom(control);
        }

        // For a font made while painting: its points already have the scale the process began with (GDI's), pixels do not.
        internal static float FontScale(Control control)
        {
            return control.DeviceDpi / (float)StartDpi * TextZoom(control);
        }

        internal static GraphicsPath Rounded(RectangleF area, float radius)
        {
            float d = Math.Max(1F, Math.Min(radius * 2F, Math.Min(area.Width, area.Height)));
            GraphicsPath path = new GraphicsPath();
            path.AddArc(area.X, area.Y, d, d, 180, 90);
            path.AddArc(area.Right - d, area.Y, d, d, 270, 90);
            path.AddArc(area.Right - d, area.Bottom - d, d, d, 0, 90);
            path.AddArc(area.X, area.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        internal static LinearGradientBrush Gradient(RectangleF area)
        {
            return new LinearGradientBrush(new RectangleF(area.X - 1F, area.Y, area.Width + 2F, area.Height), AccentStart, AccentEnd, LinearGradientMode.Horizontal);
        }

        private static void Quality(Graphics g)
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.Half;
        }

        private static Color Behind(Control control)
        {
            Control parent = control.Parent;
            while (parent != null && parent.BackColor == Color.Transparent) parent = parent.Parent;
            return parent == null ? Page : parent.BackColor;
        }

        private static bool ParentShown(Control control)
        {
            Form form = control.FindForm();
            return form != null && form.Visible;
        }

        private static void WhenCreated(Control control, Action<IntPtr> action)
        {
            if (control.IsHandleCreated) action(control.Handle);
            control.HandleCreated += delegate { action(control.Handle); };
        }

        // Windows display scaling already covers DPI. The separate accessibility slider
        // changes the space needed by text, including controls with explicit point sizes.
        private static int TextPercent()
        {
            try
            {
                object value = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Accessibility", "TextScaleFactor", 100);
                if (value is int percent) return Math.Clamp(percent, 100, 225);
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is System.Security.SecurityException) { }
            return 100;
        }

        // A system MessageBox is bitmap-scaled from the primary display on mixed-DPI PCs.
        // Keep the native warning, translated buttons and safe default on the owner's monitor.
        internal static TaskDialogPage PcVrExitPage(string caption, string question)
        {
            return new TaskDialogPage {
                Caption = Language.Show(caption), Text = Language.Show(question), Icon = TaskDialogIcon.Warning,
                Buttons = { TaskDialogButton.OK, TaskDialogButton.Cancel },
                DefaultButton = TaskDialogButton.Cancel, AllowCancel = true
            };
        }

        internal static bool ConfirmPcVrExit(IWin32Window owner, string caption, string question)
        {
            return TaskDialog.ShowDialog(owner, PcVrExitPage(caption, question),
                TaskDialogStartupLocation.CenterOwner) == TaskDialogButton.OK;
        }

        internal static void FitToText(Form form, int percent)
        {
            if (textZoom.TryGetValue(form, out _)) return;
            float zoom = percent / 100F;
            Rectangle area = (form.IsHandleCreated ? Screen.FromControl(form) : Screen.FromRectangle(form.Bounds)).WorkingArea;
            Rectangle original = form.Bounds;
            Size frame = form.Size - form.ClientSize;
            Size originalClient = form.ClientSize;
            if (form is LauncherForm)
                originalClient = new Size((int)Math.Round(1264 * form.DeviceDpi / 96d), (int)Math.Round(632 * form.DeviceDpi / 96d));
            Size canvas = new Size((int)Math.Ceiling(originalClient.Width * zoom), (int)Math.Ceiling(originalClient.Height * zoom));
            var fonts = new Dictionary<Font, Font>();
            var controls = new List<(Control Item, Font Font)>();
            void Measure(Control item)
            {
                Font font = item.Font;
                if (!fonts.TryGetValue(font, out Font large))
                {
                    large = new Font(font.FontFamily, font.Size * zoom, font.Style, font.Unit);
                    fonts.Add(font, large);
                }
                controls.Add((item, large));
                foreach (Control child in item.Controls) Measure(child);
            }
            form.SuspendLayout();
            textZoom.Add(form, new StrongBox<float>(zoom));
            if (zoom > 1F)
            {
                Measure(form);
                form.Disposed += delegate { foreach (Font font in fonts.Values) font.Dispose(); };
                form.Scale(new SizeF(zoom, zoom));
                foreach (var pair in controls) pair.Item.Font = pair.Font;
            }
            Size minimum = form.MinimumSize;
            int baseDpi = form.DeviceDpi, currentDpi = baseDpi;
            Size preferredClient = canvas;
            bool dragging = false, queued = false;
            Size dragStart = Size.Empty;
            void Fit(Rectangle previous, Rectangle target)
            {
                int dpi = form.DeviceDpi;
                Size page = AtDpi(canvas, baseDpi, dpi);
                // Windows rounds the non-client area separately at each DPI.
                // Scaling the old frame can lose several pixels on a move back
                // from 300%, triggering two otherwise unnecessary scroll bars.
                frame = form.Size - form.ClientSize;
                Size outer = AtDpi(preferredClient, baseDpi, dpi) + frame;
                Size limit = AtDpi(minimum, baseDpi, dpi);
                int bar = (int)Math.Ceiling(17F * dpi / 96F);
                int available = target.Width - frame.Width;
                if (page.Height + frame.Height > target.Height || page.Width > available)
                    available -= bar;
                if (form is LauncherForm launcher)
                    page = launcher.FitPage(page, available);
                // These pages use docked text, lists and buttons. Only their
                // minimum usable line length has to be kept when space is tight.
                int line = form switch
                {
                    AppPickerDialog => 540,
                    AudioOptionsDialog => 500,
                    SessionWarning or OpenXrPathDialog => 450,
                    HelperInstallDialog or HubAppDialog or LeftoverChoiceDialog or
                    PcTracesDialog or PowerRestartDialog or SteamLinkPermissionDialog or UltraEcoDialog or
                    UntestedFirmwareDialog or UntestedRuntimeDialog or
                    WifiCodePairingDialog or WifiCodeTutorialDialog => 550,
                    _ => 0
                };
                if (line > 0 && form.IsHandleCreated && available < page.Width)
                    page.Width = Math.Min(page.Width, Math.Max((int)Math.Ceiling(line * Scale(form)), available));
                if (form is WifiCodeTutorialDialog)
                    page.Height = WifiCodeTutorialDialog.PageHeight(page.Height,
                        target.Height - frame.Height - (page.Width > target.Width - frame.Width ? bar : 0), Scale(form));
                if (form is Pfdm.PcvrCandidate.SessionForm pc)
                    page = pc.FitPage(page, available);
                if (form is PortableSetupDialog setup)
                    page = setup.FitPage(page, available);
                if (form is FirstUseDialog guide)
                    page = guide.FitPage(page, available);
                if (form is RecoveryPanel recovery)
                    page = recovery.FitPage(page, available);
                if (form is CompanionDialog companion)
                    page = companion.FitPage(page, available);
                if (form is HeadsetSettingsDialog settings)
                    page = settings.FitPage(page, available);
                if (form is WindowPlacementDialog placement)
                    page = placement.FitPage(page, available);
                if (outer.Height > target.Height && outer.Width <= target.Width)
                    outer.Width += bar;
                if (outer.Width > target.Width && outer.Height <= target.Height && page.Width > available)
                    outer.Height += bar;
                form.MinimumSize = LauncherForm.LimitToArea(limit, target);
                if (zoom > 1 || page.Width > available || page.Height + frame.Height > target.Height || form is LauncherForm)
                {
                    form.AutoScroll = true;
                    form.AutoScrollMinSize = page;
                }
                else if (currentDpi != dpi || target != area)
                    form.AutoScrollMinSize = Size.Empty;
                form.Bounds = FitFrame(previous, outer, target, form.MinimumSize);
                if (form is CompanionDialog list) list.RefreshListScale();
                currentDpi = dpi;
                area = target;
            }
            Fit(original, area);
            form.ResumeLayout(true);
            if (form.IsHandleCreated && (canvas.Width + frame.Width > area.Width || canvas.Height + frame.Height > area.Height))
                form.BeginInvoke((Action)delegate { if (!form.IsDisposed) form.AutoScrollPosition = Point.Empty; });

            void OnMove()
            {
                queued = false;
                if (dragging || form.IsDisposed || !form.IsHandleCreated || form.WindowState != FormWindowState.Normal) return;
                if (form.Left <= -30000 && form.Top <= -30000) return;   // put aside on purpose (the tray, a minimised box): no monitor is there
                Rectangle target = Screen.FromControl(form).WorkingArea;
                if (target == area && currentDpi == form.DeviceDpi) return;
                // WinForms can keep both scroll bars because each takes the room
                // the other needs. Measure the new monitor with a clear viewport.
                if (form.AutoScroll)
                {
                    form.AutoScrollPosition = Point.Empty;
                    form.AutoScrollMinSize = Size.Empty;
                    form.AutoScroll = false;
                }
                form.SuspendLayout();
                Fit(form.Bounds, target);
                form.ResumeLayout(true);
            }
            void QueueFit()
            {
                if (queued || dragging || !form.IsHandleCreated || form.IsDisposed) return;
                queued = true;
                form.BeginInvoke((Action)OnMove);
            }
            form.ResizeBegin += delegate { dragging = true; dragStart = form.Size; };
            form.ResizeEnd += delegate {
                dragging = false;
                if (currentDpi == form.DeviceDpi && dragStart != form.Size && form.WindowState == FormWindowState.Normal)
                    preferredClient = AtDpi(form.Size - frame, currentDpi, baseDpi);
                OnMove();
            };
            form.DpiChanged += delegate { QueueFit(); };
            form.LocationChanged += delegate { QueueFit(); };
            form.Resize += delegate { QueueFit(); };
        }

        internal static Size AtDpi(Size size, int from, int to)
        {
            return new Size((int)Math.Round((double)size.Width * to / from),
                (int)Math.Round((double)size.Height * to / from));
        }

        internal static Rectangle FitFrame(Rectangle previous, Size wanted, Rectangle work, Size minimum)
        {
            // Centre the size Windows will actually apply after enforcing MinimumSize.
            Size size = LauncherForm.LimitToArea(new Size(Math.Max(wanted.Width, minimum.Width),
                Math.Max(wanted.Height, minimum.Height)), work);
            return LauncherForm.FitBounds(new Rectangle(previous.X + (previous.Width - size.Width) / 2,
                previous.Y + (previous.Height - size.Height) / 2, size.Width, size.Height), work);
        }

        // Capture the frame before the first paint, even if Windows created the
        // handle on a display with a different scale from the primary display.
        internal static void PrepareWindow(Form form)
        {
            if (form.AutoScaleMode != AutoScaleMode.Dpi) form.AutoScaleMode = AutoScaleMode.Dpi;
            // With the main display at 125 % or more, a new process already starts at that scale. WinForms
            // then has nothing to change and left the rows and buttons at their 100 % size under text at the right one (the
            // main window opened squashed). Scale everything once here, before anything else reads a size.
            bool scaled = StartDpi == 96;
            form.HandleCreated += delegate {
                if (scaled) return;
                scaled = true;
                Rectangle before = form.Bounds;
                form.Scale(new SizeF(StartDpi / 96F, StartDpi / 96F));
                if (form.StartPosition != FormStartPosition.Manual)
                    form.Location = new Point(before.X - (form.Width - before.Width) / 2, before.Y - (form.Height - before.Height) / 2);
            };
            // A sequence of DPI changes during handle creation can compound the
            // last absolute column of a WinForms table. Keep its original ratio.
            var columns = new List<(ColumnStyle Style, float Width)>();
            var headings = new List<InfoRow>();
            void Capture(Control parent)
            {
                if (parent is InfoRow heading) headings.Add(heading);
                if (parent is TableLayoutPanel table)
                {
                    if (table.ColumnCount == 1 && table.ColumnStyles.Count == 0)
                        table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
                    if (table.RowCount == 1 && table.RowStyles.Count == 0)
                        table.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                    foreach (ColumnStyle col in table.ColumnStyles)
                        if (col.SizeType == SizeType.Absolute) columns.Add((col, col.Width / form.DeviceDpi));
                }
                foreach (Control child in parent.Controls) Capture(child);
            }
            void RestoreColumns()
            {
                form.SuspendLayout();
                foreach (var col in columns)
                    col.Style.Width = (float)Math.Round(col.Width * form.DeviceDpi * TextZoom(form));
                form.ResumeLayout(true);
                // The scaled font can arrive after the row has laid out its
                // title and help mark, especially on a move to a smaller DPI.
                foreach (InfoRow heading in headings) heading.PerformLayout();
            }
            form.HandleCreated += delegate {
                if (columns.Count == 0) Capture(form);
                if (form is HeadsetSettingsDialog settings && !textZoom.TryGetValue(form, out _)) settings.PrepareTabs();
            };
            form.DpiChanged += delegate { if (form.IsHandleCreated) form.BeginInvoke((Action)delegate { if (!form.IsDisposed) RestoreColumns(); }); };
            form.Load += delegate
            {
                if (form.WindowState != FormWindowState.Normal) return;
                FitToText(form, TextPercent());
                RestoreColumns();
                const uint noZOrder = 0x4, noActivate = 0x10, frameChanged = 0x20, noOwnerZOrder = 0x200;
                Rectangle r = form.Bounds;
                SetWindowPos(form.Handle, IntPtr.Zero, r.X, r.Y, r.Width, r.Height,
                    noZOrder | noActivate | frameChanged | noOwnerZOrder);
            };
        }

        // Window colours, font, the application icon and a dark title bar.
        internal static void Window(Form form)
        {
            PrepareWindow(form);
            form.BackColor = Page;
            form.ForeColor = Ink;
            form.Font = Font(10F, FontStyle.Regular);
            if (icon == null)
            {
                string file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "PFDMHeadset.ico");
                try { if (File.Exists(file)) icon = new Icon(file); } catch (ArgumentException) { } catch (IOException) { }
            }
            if (icon != null) form.Icon = icon;
            WhenCreated(form, delegate(IntPtr handle)
            {
                // Windows 10 2004 and later: dark caption. Older systems ignore the request.
                int dark = 1;
                try { DwmSetWindowAttribute(handle, 20, ref dark, sizeof(int)); } catch (DllNotFoundException) { } catch (EntryPointNotFoundException) { }
            });
        }

        [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr window, uint command);

        /// <summary>Every window can be minimised.
        /// A window that belongs to the Manager takes the Manager down with it, because an owned or
        /// modal window minimised on its own lands in a corner of the desktop; the Manager's taskbar button brings both
        /// back. A window of its own (no owner) minimises itself.</summary>
        internal static void Minimizable(Form form)
        {
            form.MinimizeBox = true;
            new ModalKeeper(form);
            form.Resize += delegate
            {
                if (form.WindowState != FormWindowState.Minimized) return;
                Form owner = form.Owner;
                if (owner == null && form.IsHandleCreated)
                {
                    try { owner = Control.FromHandle(GetWindow(form.Handle, 4)) as Form; } catch (DllNotFoundException) { } catch (EntryPointNotFoundException) { }
                }
                if (owner == null || owner == form) return;
                while (owner.Owner != null && owner.Owner != form) owner = owner.Owner;
                form.WindowState = FormWindowState.Normal;
                owner.WindowState = FormWindowState.Minimized;
            };
        }

        /// <summary>Minimising the Manager hides its owned windows, and
        /// WinForms takes that hiding of a modal window as "closed": ShowDialog returned, FormClosing never ran and the work
        /// that window had started (the anti-fog warm-up) was left without a window to stop it. A modal window that is hidden
        /// only because its owner went to the taskbar stays open; the owner's restore shows it again.</summary>
        private sealed class ModalKeeper : NativeWindow
        {
            private const int WM_SHOWWINDOW = 0x18, SW_PARENTCLOSING = 1, SW_PARENTOPENING = 3;
            internal static readonly System.Drawing.Point Away = new System.Drawing.Point(-32000, -32000);
            private System.Drawing.Point? home;
            private readonly Form form;
            internal ModalKeeper(Form form)
            {
                this.form = form;
                form.HandleCreated += delegate { if (Handle != form.Handle) { if (Handle != IntPtr.Zero) ReleaseHandle(); AssignHandle(form.Handle); } };
                form.HandleDestroyed += delegate { if (Handle != IntPtr.Zero) ReleaseHandle(); };
                // Back in place before anything reads or saves its position, and when it is brought forward another way.
                form.FormClosing += delegate { ComeBack(); };
                form.Activated += delegate { ComeBack(); };
            }
            /// <summary>Windows does not tell a window it never hid that its owner came back: follow the owner instead.</summary>
            private void FollowOwner()
            {
                Form owner = form.Owner;
                if (owner == null)
                {
                    try { owner = Control.FromHandle(GetWindow(form.Handle, 4)) as Form; } catch (DllNotFoundException) { } catch (EntryPointNotFoundException) { }
                }
                if (owner == null || owner == form) return;
                EventHandler back = null;
                back = delegate
                {
                    if (owner.WindowState == FormWindowState.Minimized) return;
                    owner.Resize -= back;
                    ComeBack();
                };
                owner.Resize += back;
            }
            private void ComeBack()
            {
                if (home == null) return;
                System.Drawing.Point place = home.Value;
                home = null;
                form.Location = place;
            }
            protected override void WndProc(ref Message m)
            {
                // Swallowing the message alone kept the window on the desktop while the
                // Manager was on the taskbar, and letting Windows hide it ends ShowDialog all the same. So the window stays
                // "shown" for WinForms but moves out of sight with its owner, and comes back to its place with it.
                long reason = m.LParam.ToInt64();
                if (m.Msg == WM_SHOWWINDOW && form.Modal && (reason == SW_PARENTCLOSING || reason == SW_PARENTOPENING))
                {
                    if (reason == SW_PARENTCLOSING && home == null) { home = form.Location; form.Location = Away; FollowOwner(); }
                    else if (reason == SW_PARENTOPENING) ComeBack();
                    return;
                }
                base.WndProc(ref m);
            }
        }

        private static void DarkScroll(Control control)
        {
            WhenCreated(control, delegate(IntPtr handle)
            {
                try { SetWindowTheme(handle, "DarkMode_Explorer", null); } catch (DllNotFoundException) { } catch (EntryPointNotFoundException) { }
            });
        }

        // Rounded button drawn by the theme. The control stays a normal Button.
        internal static void Button(Button button, Kind kind)
        {
            ButtonState state;
            if (buttons.TryGetValue(button, out state)) { state.Kind = kind; button.Invalidate(); return; }
            state = new ButtonState { Kind = kind };
            buttons[button] = state;
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderSize = 0;
            button.UseVisualStyleBackColor = false;
            button.UseMnemonic = false;
            button.BackColor = Page;
            button.ForeColor = Ink;
            button.Cursor = Cursors.Hand;
            button.Font = Font(10F, FontStyle.Bold);
            button.MouseEnter += delegate { state.Over = true; button.Invalidate(); };
            button.MouseLeave += delegate { state.Over = false; state.Down = false; button.Invalidate(); };
            button.MouseDown += delegate { state.Down = true; button.Invalidate(); };
            button.MouseUp += delegate { state.Down = false; button.Invalidate(); };
            button.EnabledChanged += delegate { button.Invalidate(); };
            button.GotFocus += delegate { button.Invalidate(); };
            button.LostFocus += delegate { button.Invalidate(); };
            button.Disposed += delegate { buttons.Remove(button); };
            button.Paint += delegate(object sender, PaintEventArgs e) { PaintButton(button, state, e.Graphics); };
        }

        private static void PaintButton(Button button, ButtonState state, Graphics g)
        {
            float scale = Scale(button);
            Quality(g);
            using (SolidBrush behind = new SolidBrush(Behind(button))) g.FillRectangle(behind, button.ClientRectangle);
            RectangleF area = new RectangleF(0.5F, 0.5F, button.ClientSize.Width - 1F, button.ClientSize.Height - 1F);
            Color text;
            using (GraphicsPath path = Rounded(area, 8F * scale))
            {
                if (!button.Enabled)
                {
                    using (SolidBrush brush = new SolidBrush(Disabled)) g.FillPath(brush, path);
                    text = DisabledText;
                }
                else if (state.Kind == Kind.Primary)
                {
                    using (LinearGradientBrush brush = Gradient(area)) g.FillPath(brush, path);
                    if (state.Over || state.Down)
                        using (SolidBrush shade = new SolidBrush(Color.FromArgb(state.Down ? 40 : 22, state.Down ? Color.Black : Color.White))) g.FillPath(shade, path);
                    text = Color.FromArgb(32, 20, 14);
                }
                else if (state.Kind == Kind.Danger)
                {
                    using (SolidBrush brush = new SolidBrush(state.Down ? Color.FromArgb(84, 40, 44) : state.Over ? Color.FromArgb(72, 36, 40) : Color.FromArgb(58, 32, 36))) g.FillPath(brush, path);
                    text = Color.FromArgb(255, 176, 172);
                }
                else
                {
                    using (SolidBrush brush = new SolidBrush(state.Down ? Pressed : state.Over ? Hover : Raised)) g.FillPath(brush, path);
                    text = Ink;
                }
            }
            if (button.Focused && button.Enabled && button.TabStop)
            {
                RectangleF ring = new RectangleF(2.5F, 2.5F, button.ClientSize.Width - 5F, button.ClientSize.Height - 5F);
                using (GraphicsPath path = Rounded(ring, 6F * scale))
                using (Pen pen = new Pen(Color.FromArgb(150, state.Kind == Kind.Primary ? Color.White : Accent), 1F)) g.DrawPath(pen, path);
            }
            Rectangle label = Rectangle.Inflate(button.ClientRectangle, -(int)(8 * scale), 0);
            if (dropdowns.Contains(button))
            {
                // A small chevron says that the button opens a list of choices.
                float cx = button.ClientSize.Width - 20F * scale, cy = button.ClientSize.Height / 2F, w = 4.5F * scale;
                using (Pen pen = new Pen(text, 1.6F * scale) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                    g.DrawLines(pen, new PointF[] { new PointF(cx - w, cy - w / 2F), new PointF(cx, cy + w / 2F), new PointF(cx + w, cy - w / 2F) });
                label = new Rectangle(label.X, label.Y, label.Width - (int)(14 * scale), label.Height);
            }
            TextRenderer.DrawText(g, button.Text, button.Font, label, text,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
        }

        // Marks a themed button that opens a menu: it gets a chevron instead of "…" in its text.
        internal static void Dropdown(Button button)
        {
            if (dropdowns.Add(button)) { button.Disposed += delegate { dropdowns.Remove(button); }; button.Invalidate(); }
        }

        // Check boxes and option buttons drawn by the theme, so their marks follow the dark look.
        // The box of a themed check box or radio button; also drawn by lists with check boxes.
        internal static void PaintMark(Graphics g, RectangleF box, bool on, bool enabled, float scale, bool radio)
        {
            float size = box.Width;
            using (GraphicsPath path = radio ? Circle(box) : Rounded(box, 4F * scale))
            {
                if (on && enabled) using (LinearGradientBrush brush = Gradient(box)) g.FillPath(brush, path);
                else using (SolidBrush brush = new SolidBrush(on ? Line : Raised)) g.FillPath(brush, path);
                if (!on) using (Pen pen = new Pen(Edge, 1F)) g.DrawPath(pen, path);
            }
            if (!on) return;
            Color mark = enabled ? Color.FromArgb(32, 20, 14) : DisabledText;
            if (radio)
                using (SolidBrush brush = new SolidBrush(mark)) g.FillEllipse(brush, box.X + size * 0.32F, box.Y + size * 0.32F, size * 0.36F, size * 0.36F);
            else
                using (Pen pen = new Pen(mark, 1.8F * scale) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                    g.DrawLines(pen, new PointF[] { new PointF(box.X + size * 0.24F, box.Y + size * 0.52F), new PointF(box.X + size * 0.43F, box.Y + size * 0.70F), new PointF(box.X + size * 0.76F, box.Y + size * 0.32F) });
        }

        // The up and down arrows of a number box, drawn over the light Windows ones including the native non-client border.
        private static readonly HashSet<Control> arrowBoxes = new HashSet<Control>();
        [DllImport("user32.dll")] private static extern IntPtr GetWindowDC(IntPtr hWnd);
        [DllImport("user32.dll")] private static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);

        private sealed class UpDownButtonsPainter : NativeWindow
        {
            private readonly NumericUpDown number;
            private readonly Control buttons;

            internal UpDownButtonsPainter(NumericUpDown number, Control buttons)
            {
                this.number = number;
                this.buttons = buttons;
                if (buttons.IsHandleCreated) AssignHandle(buttons.Handle);
                buttons.HandleCreated += delegate { AssignHandle(buttons.Handle); };
                buttons.HandleDestroyed += delegate { ReleaseHandle(); };
            }

            private void PaintOver()
            {
                if (Handle == IntPtr.Zero || buttons.IsDisposed || number.IsDisposed) return;
                IntPtr hdc = GetWindowDC(Handle);
                if (hdc == IntPtr.Zero) return;
                try
                {
                    using (Graphics g = Graphics.FromHdc(hdc))
                    {
                        // Fill with SmoothingMode.None first: AntiAlias half-pixel-blends row 0 and col 0 with Windows' light spin background.
                        g.SmoothingMode = SmoothingMode.None;
                        Rectangle area = new Rectangle(0, 0, buttons.Width, buttons.Height);
                        using (SolidBrush back = new SolidBrush(Raised)) g.FillRectangle(back, area);
                        float half = area.Height / 2F, mid = area.Width / 2F, size = Math.Max(3F, Math.Min(area.Width, half) * 0.28F);
                        using (Pen line = new Pen(Edge, 1F)) g.DrawLine(line, 1, (int)half, Math.Max(1, area.Width - 2), (int)half);
                        g.SmoothingMode = SmoothingMode.AntiAlias;
                        using (Pen pen = new Pen(number.Enabled ? Ink : DisabledText, 1.6F) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                        {
                            float up = half / 2F, down = half + half / 2F;
                            g.DrawLines(pen, new PointF[] { new PointF(mid - size, up + size / 2F), new PointF(mid, up - size / 2F), new PointF(mid + size, up + size / 2F) });
                            g.DrawLines(pen, new PointF[] { new PointF(mid - size, down - size / 2F), new PointF(mid, down + size / 2F), new PointF(mid + size, down - size / 2F) });
                        }
                    }
                }
                catch (Exception) { }
                finally { ReleaseDC(Handle, hdc); }
            }

            protected override void WndProc(ref Message m)
            {
                base.WndProc(ref m);
                // WM_PAINT (0x000F), WM_NCPAINT (0x0085), WM_ERASEBKGND (0x0014)
                if (m.Msg == 0x000F || m.Msg == 0x0085 || m.Msg == 0x0014) PaintOver();
            }
        }

        private static void Arrows(NumericUpDown number)
        {
            if (number.Controls.Count == 0 || !arrowBoxes.Add(number)) return;
            Control buttons = number.Controls[0];
            number.Disposed += delegate { arrowBoxes.Remove(number); };
            new UpDownButtonsPainter(number, buttons);
            // The box draws a light edge beside and above the arrows; cover it with the box's own colour.
            number.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (SolidBrush back = new SolidBrush(Raised))
                {
                    e.Graphics.FillRectangle(back, buttons.Left - 3, 0, 3, number.ClientSize.Height);
                    e.Graphics.FillRectangle(back, buttons.Left - 3, 0, buttons.Width + 3, Math.Max(0, buttons.Top));
                    e.Graphics.FillRectangle(back, buttons.Left - 3, buttons.Bottom, buttons.Width + 3, Math.Max(0, number.ClientSize.Height - buttons.Bottom));
                }
            };
            number.EnabledChanged += delegate { buttons.Invalidate(); number.Invalidate(); };
            buttons.Invalidate(); number.Invalidate();
        }

        internal static void Mark(ButtonBase control)
        {
            if (!marks.Add(control)) return;
            control.UseMnemonic = false;
            control.ForeColor = Ink;
            control.Cursor = Cursors.Hand;
            // The themed box is wider than the Windows one: an AutoSize box lost the end of its text (Ultra eco).
            if (control.AutoSize) control.Padding = new Padding(control.Padding.Left, control.Padding.Top, Math.Max(control.Padding.Right, (int)Math.Ceiling(8F * Scale(control))), control.Padding.Bottom);
            control.Disposed += delegate { marks.Remove(control); };
            control.EnabledChanged += delegate { control.Invalidate(); };
            control.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                float scale = Scale(control);
                Quality(g);
                Color back = control.BackColor == Color.Transparent ? Behind(control) : control.BackColor;
                using (SolidBrush behind = new SolidBrush(back)) g.FillRectangle(behind, control.ClientRectangle);
                float size = 14F * scale;
                Rectangle text = new Rectangle((int)(size + 4F * scale), 0, control.ClientSize.Width - (int)(size + 4F * scale), control.ClientSize.Height);
                // A box that does not size itself and whose text is longer than its line wraps (the fixes' titles); the others
                // draw one line, as before.
                bool wraps = !control.AutoSize && TextRenderer.MeasureText(g, control.Text, control.Font, new Size(int.MaxValue, 0),
                    TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix).Width > text.Width;
                float top = wraps ? Math.Max(0F, (control.Font.Height - size) / 2F + 2F * scale) : (control.ClientSize.Height - size) / 2F;
                RectangleF box = new RectangleF(0.5F, top, size, size);
                CheckBox check = control as CheckBox;
                RadioButton radio = control as RadioButton;
                bool on = check != null ? check.Checked : radio != null && radio.Checked;
                PaintMark(g, box, on, control.Enabled, scale, radio != null);
                if (wraps)
                {
                    text.Y = (int)Math.Round(2F * scale); text.Height -= text.Y;
                    TextRenderer.DrawText(g, control.Text, control.Font, text, control.Enabled ? control.ForeColor : DisabledText,
                        TextFormatFlags.Left | TextFormatFlags.Top | TextFormatFlags.WordBreak | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);
                }
                else
                    TextRenderer.DrawText(g, control.Text, control.Font, text, control.Enabled ? control.ForeColor : DisabledText,
                        TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);
            };
        }

        private static GraphicsPath Circle(RectangleF box)
        {
            GraphicsPath path = new GraphicsPath();
            path.AddEllipse(box);
            return path;
        }

        // Panel with rounded corners and a thin outline. The panel keeps one flat colour for its children.
        internal static void Card(Control panel)
        {
            panel.BackColor = Surface;
            panel.Paint += delegate(object sender, PaintEventArgs e) { PaintCard(panel, e.Graphics, null); };
            panel.Resize += delegate { panel.Invalidate(); };
        }

        private static void PaintCard(Control panel, Graphics g, string title)
        {
            float scale = Scale(panel);
            Quality(g);
            RectangleF area = new RectangleF(0.5F, 0.5F, panel.ClientSize.Width - 1F, panel.ClientSize.Height - 1F);
            using (GraphicsPath path = Rounded(area, 10F * scale))
            {
                using (Region outside = new Region(panel.ClientRectangle))
                {
                    outside.Exclude(path);
                    using (SolidBrush behind = new SolidBrush(Behind(panel))) g.FillRegion(behind, outside);
                }
            }
            if (title != null)
                using (Font font = Font(11F * FontScale(panel), FontStyle.Bold))
                    TextRenderer.DrawText(g, title, font, new Point((int)(16 * scale), (int)(11 * scale)), Ink, TextFormatFlags.NoPrefix);
        }

        // Title band: no box, a line-drawn headset mark in the accent gradient and a hairline underneath.
        internal static void Hero(Control band, bool compact = false)
        {
            band.BackColor = Page;
            band.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                float scale = Scale(band);
                Quality(g);
                RectangleF rule = new RectangleF(0F, band.ClientSize.Height - 2F, band.ClientSize.Width, 2F);
                using (LinearGradientBrush fade = new LinearGradientBrush(new RectangleF(-1F, rule.Y, rule.Width + 2F, rule.Height), Color.Empty, Color.Empty, LinearGradientMode.Horizontal))
                {
                    fade.InterpolationColors = new ColorBlend { Colors = new Color[] { AccentStart, AccentEnd, Line, Line }, Positions = new float[] { 0F, 0.22F, 0.5F, 1F } };
                    g.FillRectangle(fade, rule.X, rule.Y + 1F, rule.Width, 1F);
                }
                float size = (compact ? 34F : 44F) * scale, left = 6F * scale, height = size * 0.6F, top = ((compact ? 44F * scale : band.ClientSize.Height) - height) / 2F - 2F * scale;
                RectangleF visorArea = new RectangleF(left, top, size, height);
                using (LinearGradientBrush brush = Gradient(visorArea))
                using (Pen pen = new Pen(brush, 2.2F * scale) { LineJoin = LineJoin.Round })
                {
                    using (GraphicsPath visor = Rounded(visorArea, height / 2F)) g.DrawPath(pen, visor);
                    float lens = size * 0.2F, lensTop = top + (height - lens) / 2F;
                    g.DrawEllipse(pen, left + size * 0.2F, lensTop, lens, lens);
                    g.DrawEllipse(pen, left + size * 0.6F, lensTop, lens, lens);
                }
            };
            band.Resize += delegate { band.Invalidate(); };
        }

        // Window title in a calm semibold face. The label keeps its own text.
        internal static void Title(Label label)
        {
            label.BackColor = Page;
            label.ForeColor = Ink;
            label.Font = new Font("Segoe UI", 17F, FontStyle.Bold);
        }

        // Section heading: a step number in a gradient ring, then the title. The label keeps its text for screen readers.
        internal static Label Heading(string number, string text)
        {
            Label label = new Label { Text = number + " · " + text, Dock = DockStyle.Fill, Margin = new Padding(0), BackColor = Color.Transparent, ForeColor = Ink, Font = Font(12F, FontStyle.Bold), UseMnemonic = false };
            label.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                float scale = Scale(label);
                Quality(g);
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
                using (SolidBrush behind = new SolidBrush(Behind(label))) g.FillRectangle(behind, label.ClientRectangle);
                float size = 24F * scale, top = (label.ClientSize.Height - size) / 2F;
                RectangleF ring = new RectangleF(1F, top, size, size);
                using (LinearGradientBrush brush = Gradient(ring))
                {
                    using (Pen pen = new Pen(brush, 1.6F * scale)) g.DrawEllipse(pen, ring);
                    using (Font digits = Font(10.5F * FontScale(label), FontStyle.Bold))
                    using (StringFormat centre = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
                        g.DrawString(number, digits, brush, new RectangleF(ring.X, ring.Y + 1F * scale, ring.Width, ring.Height), centre);
                }
                Rectangle area = new Rectangle((int)(size + 11F * scale), 0, label.ClientSize.Width - (int)(size + 11F * scale), label.ClientSize.Height);
                TextRenderer.DrawText(g, text, label.Font, area, Ink, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);
            };
            return label;
        }

        // Card heading: no step numbers, which read as steps in order. A drawn symbol
        // in the same gradient ring says what the card is about. Tag "heading" lets the layout checks find it.
        internal static Label Heading(Glyph glyph, string text, float points = 12F)
        {
            Label label = new Label { Text = text, Tag = "heading", Dock = DockStyle.Fill, Margin = new Padding(0), BackColor = Color.Transparent, ForeColor = Ink, Font = Font(points, FontStyle.Bold), UseMnemonic = false };
            label.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                float scale = Scale(label);
                Quality(g);
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
                using (SolidBrush behind = new SolidBrush(Behind(label))) g.FillRectangle(behind, label.ClientRectangle);
                float size = 24F * scale, top = (label.ClientSize.Height - size) / 2F;
                PaintGlyphRing(g, new RectangleF(1F, top, size, size), glyph, scale);
                Rectangle area = new Rectangle((int)(size + 11F * scale), 0, label.ClientSize.Width - (int)(size + 11F * scale), label.ClientSize.Height);
                TextRenderer.DrawText(g, label.Text, label.Font, area, Ink, TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix);
            };
            return label;
        }

        // Space a heading's ring and gap take before its text, in logical pixels.
        internal const int HeadingInset = 35;

        internal enum Glyph { Connection, Settings, Eye, Mouse, Headset, Apps, Link, Monitor }

        // The symbols are drawn (no fonts that a Windows install may lack, no product logos). Coordinates are on a 24-unit grid.
        internal static void PaintGlyphRing(Graphics g, RectangleF ring, Glyph glyph, float scale)
        {
            using (LinearGradientBrush brush = Gradient(ring))
            {
                using (Pen pen = new Pen(brush, 1.6F * scale)) g.DrawEllipse(pen, ring);
                float box = ring.Width * 0.64F, unit = box / 24F, ox = ring.X + (ring.Width - box) / 2F, oy = ring.Y + (ring.Height - box) / 2F;
                Func<float, float, PointF> p = delegate(float x, float y) { return new PointF(ox + x * unit, oy + y * unit); };
                Func<float, float, float, float, RectangleF> r = delegate(float x, float y, float w, float h) { return new RectangleF(ox + x * unit, oy + y * unit, w * unit, h * unit); };
                using (Pen line = new Pen(brush, Math.Max(1F, 2.1F * unit)) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                {
                    switch (glyph)
                    {
                        case Glyph.Connection:
                            foreach (float radius in new float[] { 14.5F, 10F, 5.5F }) g.DrawArc(line, r(12F - radius, 20F - radius, radius * 2F, radius * 2F), 225F, 90F);
                            g.FillEllipse(brush, r(10.3F, 18.3F, 3.4F, 3.4F));
                            break;
                        case Glyph.Settings:
                            g.DrawEllipse(line, r(8.6F, 8.6F, 6.8F, 6.8F));
                            for (int i = 0; i < 8; i++)
                            {
                                double a = i * Math.PI / 4D;
                                g.DrawLine(line, p(12F + 6.6F * (float)Math.Cos(a), 12F + 6.6F * (float)Math.Sin(a)), p(12F + 9.6F * (float)Math.Cos(a), 12F + 9.6F * (float)Math.Sin(a)));
                            }
                            break;
                        case Glyph.Eye:
                            using (GraphicsPath eye = new GraphicsPath())
                            {
                                eye.AddBezier(p(2F, 12F), p(5.5F, 4F), p(18.5F, 4F), p(22F, 12F));
                                eye.AddBezier(p(22F, 12F), p(18.5F, 20F), p(5.5F, 20F), p(2F, 12F));
                                eye.CloseFigure();
                                g.DrawPath(line, eye);
                            }
                            g.FillEllipse(brush, r(9F, 9F, 6F, 6F));
                            break;
                        case Glyph.Mouse:
                            using (GraphicsPath body = Rounded(r(6.5F, 3F, 11F, 18F), 5.5F * unit)) g.DrawPath(line, body);
                            g.DrawLine(line, p(12F, 3.5F), p(12F, 9F));
                            break;
                        case Glyph.Headset:
                            g.DrawPolygon(line, new PointF[] { p(2.5F, 8F), p(21.5F, 8F), p(21.5F, 16.5F), p(15.5F, 16.5F), p(13.5F, 14F), p(10.5F, 14F), p(8.5F, 16.5F), p(2.5F, 16.5F) });
                            g.DrawLine(line, p(6.5F, 12F), p(8F, 12F));
                            g.DrawLine(line, p(16F, 12F), p(17.5F, 12F));
                            break;
                        case Glyph.Apps:
                            foreach (PointF corner in new PointF[] { new PointF(4F, 4F), new PointF(14F, 4F), new PointF(4F, 14F), new PointF(14F, 14F) })
                                using (GraphicsPath tile = Rounded(r(corner.X, corner.Y, 6F, 6F), 1.5F * unit)) g.FillPath(brush, tile);
                            break;
                        case Glyph.Link:
                            foreach (PointF centre in new PointF[] { new PointF(8.8F, 15.2F), new PointF(15.2F, 8.8F) })
                                using (GraphicsPath pill = Rounded(r(centre.X - 6F, centre.Y - 3F, 12F, 6F), 3F * unit))
                                using (Matrix turn = new Matrix())
                                {
                                    turn.RotateAt(-45F, p(centre.X, centre.Y));
                                    pill.Transform(turn);
                                    g.DrawPath(line, pill);
                                }
                            break;
                        case Glyph.Monitor:
                            using (GraphicsPath screen = Rounded(r(3F, 4.5F, 18F, 12F), 1.5F * unit)) g.DrawPath(line, screen);
                            g.DrawLine(line, p(9F, 20F), p(15F, 20F));
                            g.DrawLine(line, p(12F, 16.5F), p(12F, 20F));
                            break;
                    }
                }
            }
        }

        // A plain text line where one part is in bold white, for the words that tell the cards apart («inside the headset»,
        // «on this PC»). The label keeps the whole sentence as its text.
        internal static Label Emphasis(string before, string bold, string after, float points = 9F)
        {
            Label label = new Label { Text = before + bold + after, Margin = new Padding(0), BackColor = Color.Transparent, ForeColor = Muted, Font = Font(points, FontStyle.Regular), UseMnemonic = false };
            Font strong = Font(points, FontStyle.Bold);
            label.FontChanged += delegate { strong.Dispose(); strong = new Font(label.Font, FontStyle.Bold); };
            label.Disposed += delegate { strong.Dispose(); };
            label.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                using (SolidBrush behind = new SolidBrush(Behind(label))) g.FillRectangle(behind, label.ClientRectangle);
                FlowEmphasis(g, label, strong);
            };
            label.Tag = new string[] { before, bold, after };
            return label;
        }

        // An emphasis line may hold two sentences. A "\n" starts a new line, and a word that
        // would pass the right edge moves to the next one. One line stays centred in its height, as before.
        private static void FlowEmphasis(Graphics g, Label label, Font strong)
        {
            string[] parts = Array.ConvertAll((string[])label.Tag, Language.Show);
            const TextFormatFlags flags = TextFormatFlags.Left | TextFormatFlags.Top | TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix;
            Size huge = new Size(int.MaxValue, int.MaxValue);
            int width = label.ClientSize.Width, lineHeight = Math.Max(TextRenderer.MeasureText(g, "Ag", label.Font, huge, flags).Height, TextRenderer.MeasureText(g, "Ag", strong, huge, flags).Height);
            List<List<Tuple<string, Font, Color, int>>> lines = new List<List<Tuple<string, Font, Color, int>>> { new List<Tuple<string, Font, Color, int>>() };
            int x = 0;
            for (int p = 0; p < 3; p++)
            {
                Font font = p == 1 ? strong : label.Font; Color color = p == 1 ? Ink : label.ForeColor;
                string[] pieces = (parts[p] ?? "").Split('\n');
                for (int n = 0; n < pieces.Length; n++)
                {
                    if (n > 0) { lines.Add(new List<Tuple<string, Font, Color, int>>()); x = 0; }
                    foreach (string word in System.Text.RegularExpressions.Regex.Split(pieces[n], @"(?<= )"))
                    {
                        if (word.Length == 0) continue;
                        int full = TextRenderer.MeasureText(g, word, font, huge, flags).Width;
                        int ink = TextRenderer.MeasureText(g, word.TrimEnd(), font, huge, flags).Width;
                        if (x > 0 && x + ink > width && lines[lines.Count - 1].Count > 0 && word.Trim().Length > 0) { lines.Add(new List<Tuple<string, Font, Color, int>>()); x = 0; }
                        lines[lines.Count - 1].Add(Tuple.Create(word, font, color, x));
                        x += full;
                    }
                }
            }
            int top = Math.Max(0, (label.ClientSize.Height - lines.Count * lineHeight) / 2);
            for (int l = 0; l < lines.Count; l++)
                foreach (Tuple<string, Font, Color, int> word in lines[l])
                    TextRenderer.DrawText(g, word.Item1, word.Item2, new Rectangle(word.Item4, top + l * lineHeight, Math.Max(0, width - word.Item4), lineHeight), word.Item3, flags);
        }

        // The width a one-line control needs to show its text, in device pixels, before an ⓘ placed after it.
        internal static int TextWidth(Control control, int insetLogical)
        {
            float scale = Scale(control);
            const TextFormatFlags flags = TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix;
            int width = (int)Math.Ceiling(insetLogical * scale);
            string[] parts = control.Tag as string[];
            if (parts != null && parts.Length == 3)
                using (Font strong = new Font(control.Font, FontStyle.Bold))
                {
                    width += TextRenderer.MeasureText(parts[0], control.Font, new Size(int.MaxValue, int.MaxValue), flags).Width;
                    width += TextRenderer.MeasureText(parts[1], strong, new Size(int.MaxValue, int.MaxValue), flags).Width;
                    width += TextRenderer.MeasureText(parts[2], control.Font, new Size(int.MaxValue, int.MaxValue), flags).Width;
                }
            else width += TextRenderer.MeasureText(control.Text ?? "", control.Font, new Size(int.MaxValue, int.MaxValue), flags).Width;
            // A label drawn by GDI+ (a window built before SetCompatibleTextRenderingDefault, as in the previews) needs a little more.
            System.Windows.Forms.Label label = control as System.Windows.Forms.Label;      // a link is one too
            if (label != null && label.UseCompatibleTextRendering && parts == null)
                using (Bitmap bitmap = new Bitmap(1, 1))
                using (Graphics g = Graphics.FromImage(bitmap))
                    width = Math.Max(width, (int)Math.Ceiling(insetLogical * scale + g.MeasureString(control.Text ?? "", control.Font).Width));
            return width;
        }

        // Status label drawn as a rounded pill with a coloured dot. Semantic colour follows the status text automatically.
        internal static Color StatusColor(string text)
        {
            string upper = (text ?? "").Trim().ToUpperInvariant();
            if (upper == "CHECK REQUIRED" || upper == "NEEDS CHECKING" || upper == "INPUT UNAVAILABLE" || upper.Contains("ERROR") || upper.Contains("FAILED"))
                return Danger;
            if (upper == "TAKING BACK" || upper == "STOPPING" || upper == "STARTING" || upper == "PAIRING" ||
                upper == "RECENTERING" || upper == "RESTORING" || upper == "POWER MODE" ||
                upper == "SWITCH OFF CONTROLLERS" || upper == "EXPERIMENTAL")
                return Warning;
            return Good;
        }

        internal static void Pill(Label label)
        {
            label.BackColor = Page;
            label.ForeColor = StatusColor(label.Text);
            label.UseMnemonic = false;
            label.Paint += delegate(object sender, PaintEventArgs e)
            {
                Graphics g = e.Graphics;
                float scale = Scale(label);
                Quality(g);
                using (SolidBrush behind = new SolidBrush(Page)) g.FillRectangle(behind, label.ClientRectangle);
                RectangleF area = new RectangleF(0.5F, 0.5F, label.ClientSize.Width - 1F, label.ClientSize.Height - 1F);
                using (GraphicsPath path = Rounded(area, area.Height / 2F))
                using (SolidBrush fill = new SolidBrush(Surface)) g.FillPath(fill, path);
                float dot = 8F * scale;
                using (SolidBrush brush = new SolidBrush(label.ForeColor)) g.FillEllipse(brush, 13F * scale, (label.ClientSize.Height - dot) / 2F, dot, dot);
                Rectangle text = new Rectangle((int)(26 * scale), 0, label.ClientSize.Width - (int)(36 * scale), label.ClientSize.Height);
                TextRenderer.DrawText(g, label.Text, label.Font, text, Ink, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
            };
            label.TextChanged += delegate
            {
                Color semantic = StatusColor(label.Text);
                if (label.ForeColor != semantic) label.ForeColor = semantic;
                label.Invalidate();
            };
            label.ForeColorChanged += delegate { label.Invalidate(); };
        }

        // Thin outline around the lists and number fields inside a container, drawn by the container.
        private static void Outline(Control field)
        {
            Control parent = field.Parent;
            if (parent == null || !outlined.Add(parent)) return;
            parent.Disposed += delegate { outlined.Remove(parent); };
            parent.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (Pen pen = new Pen(Line, 1F))
                    foreach (Control child in parent.Controls)
                        if ((child.Visible || !ParentShown(parent)) && (child is ComboBox || child is NumericUpDown))
                            e.Graphics.DrawRectangle(pen, child.Left - 1, child.Top - 1, child.Width + 1, child.Height + 1);
            };
        }

        // A group box drawn as a card with its caption as the card title.
        internal static void Section(GroupBox box)
        {
            box.BackColor = Surface;
            box.ForeColor = Ink;
            foreach (Control child in box.Controls) if (child is System.Windows.Forms.Label) child.BackColor = Color.Transparent;
            box.Paint += delegate(object sender, PaintEventArgs e)
            {
                using (SolidBrush brush = new SolidBrush(Surface)) e.Graphics.FillRectangle(brush, box.ClientRectangle);
                PaintCard(box, e.Graphics, box.Text);
            };
            box.Resize += delegate { box.Invalidate(); };
        }

        // Sliders: Windows asks before drawing each part, and the theme draws the track and the thumb itself.
        [StructLayout(LayoutKind.Sequential)] private struct NotifyHeader { public IntPtr From; public IntPtr Id; public int Code; }
        [StructLayout(LayoutKind.Sequential)] private struct CustomDraw { public NotifyHeader Header; public int Stage; public IntPtr Hdc; public int Left, Top, Right, Bottom; public IntPtr Item; public int State; public IntPtr Param; }
        [StructLayout(LayoutKind.Sequential)] private struct NativeRect { public int Left, Top, Right, Bottom; }
        [DllImport("user32.dll")] private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, ref NativeRect rect);

        private sealed class SliderPainter : NativeWindow
        {
            private readonly TrackBar bar;

            internal SliderPainter(TrackBar bar)
            {
                this.bar = bar;
                if (bar.IsHandleCreated) AssignHandle(bar.Handle);
                bar.HandleCreated += delegate { if (Handle == IntPtr.Zero) AssignHandle(bar.Handle); };
                bar.HandleDestroyed += delegate { ReleaseHandle(); };
                bar.EnabledChanged += delegate { bar.Invalidate(); };
            }

            protected override void WndProc(ref Message m)
            {
                // The parent reflects the custom-draw notification back to the slider (WM_REFLECT + WM_NOTIFY).
                if (m.Msg == 0x204E)
                {
                    CustomDraw draw = (CustomDraw)Marshal.PtrToStructure(m.LParam, typeof(CustomDraw));
                    if (draw.Header.Code == -12)
                    {
                        if (draw.Stage == 1) { m.Result = (IntPtr)0x20; return; }
                        if (draw.Stage == 0x10001) { Paint(draw); m.Result = (IntPtr)4; return; }
                    }
                }
                base.WndProc(ref m);
            }

            private void Paint(CustomDraw draw)
            {
                int part = draw.Item.ToInt32();
                if (part != 2 && part != 3) return;   // ticks are left out: the labels under the slider give the scale
                NativeRect thumb = new NativeRect();
                SendMessage(bar.Handle, 0x0419, IntPtr.Zero, ref thumb);
                float scale = Scale(bar), middle = (thumb.Left + thumb.Right) / 2F;
                using (Graphics g = Graphics.FromHdc(draw.Hdc))
                {
                    Quality(g);
                    if (part == 3)
                    {
                        float height = 4F * scale, y = (draw.Top + draw.Bottom) / 2F - height / 2F;
                        RectangleF track = new RectangleF(draw.Left, y, draw.Right - draw.Left, height);
                        using (GraphicsPath path = Rounded(track, height / 2F))
                        using (SolidBrush brush = new SolidBrush(Hover)) g.FillPath(brush, path);
                        RectangleF done = new RectangleF(track.X, y, Math.Max(height, middle - track.X), height);
                        using (GraphicsPath path = Rounded(done, height / 2F))
                            if (bar.Enabled) using (LinearGradientBrush brush = Gradient(track)) g.FillPath(brush, path);
                            else using (SolidBrush brush = new SolidBrush(Edge)) g.FillPath(brush, path);
                    }
                    else
                    {
                        float size = 16F * scale, y = (thumb.Top + thumb.Bottom) / 2F - size / 2F;
                        RectangleF knob = new RectangleF(middle - size / 2F, y, size, size);
                        using (SolidBrush brush = new SolidBrush(bar.Enabled ? Ink : DisabledText)) g.FillEllipse(brush, knob);
                        using (Pen pen = new Pen(bar.BackColor, 2F * scale)) g.DrawEllipse(pen, knob);
                    }
                }
            }
        }

        private static readonly HashSet<TrackBar> sliders = new HashSet<TrackBar>();

        internal static void Slider(TrackBar bar)
        {
            if (!sliders.Add(bar)) return;
            bar.Disposed += delegate { sliders.Remove(bar); };
            new SliderPainter(bar);
            // Windows repaints only the old and new thumb rectangles; the filled track and the larger knob are drawn
            // here, so a moved value repaints the whole slider (clicks left remnants on the fps bar).
            bar.ValueChanged += delegate { bar.Invalidate(); };
        }

        // Dark pop-up menus.
        private sealed class MenuColors : ProfessionalColorTable
        {
            public override Color ToolStripDropDownBackground { get { return Raised; } }
            public override Color ImageMarginGradientBegin { get { return Raised; } }
            public override Color ImageMarginGradientMiddle { get { return Raised; } }
            public override Color ImageMarginGradientEnd { get { return Raised; } }
            public override Color MenuBorder { get { return Line; } }
            public override Color MenuItemBorder { get { return Hover; } }
            public override Color MenuItemSelected { get { return Hover; } }
            // The "Manager ▾" items under the mouse were light blue with light grey letters
            // (the default selected gradient); the tray menu already set these.
            public override Color MenuItemSelectedGradientBegin { get { return Hover; } }
            public override Color MenuItemSelectedGradientEnd { get { return Hover; } }
            public override Color MenuItemPressedGradientBegin { get { return Pressed; } }
            public override Color MenuItemPressedGradientMiddle { get { return Pressed; } }
            public override Color MenuItemPressedGradientEnd { get { return Pressed; } }
            public override Color ButtonSelectedHighlight { get { return Hover; } }
            public override Color ButtonSelectedGradientBegin { get { return Hover; } }
            public override Color ButtonSelectedGradientMiddle { get { return Hover; } }
            public override Color ButtonSelectedGradientEnd { get { return Hover; } }
            public override Color CheckBackground { get { return Pressed; } }
            public override Color CheckSelectedBackground { get { return Pressed; } }
            public override Color SeparatorDark { get { return Line; } }
            public override Color SeparatorLight { get { return Line; } }
        }

        private sealed class MenuRenderer : ToolStripProfessionalRenderer
        {
            internal MenuRenderer() : base(new MenuColors()) { }
            protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
            {
                e.TextColor = e.Item.Enabled ? Ink : DisabledText;
                base.OnRenderItemText(e);
            }
        }

        internal static void Menu(ToolStrip menu)
        {
            menu.Renderer = new MenuRenderer();
            menu.BackColor = Raised;
            menu.ForeColor = Ink;
        }

        // Dark hover explanations.
        internal static void Tip(ToolTip tip)
        {
            tip.OwnerDraw = true;
            tip.BackColor = Raised;
            tip.ForeColor = Ink;
            tip.Popup += delegate(object sender, PopupEventArgs e)
            {
                // A menu's help already has its place and size (HoverHelp.MenuTips).
                e.ToolTipSize = tip.Tag is Rectangle ? ((Rectangle)tip.Tag).Size :
                    TipSize(tip.GetToolTip(e.AssociatedControl), e.AssociatedControl, Screen.FromControl(e.AssociatedControl).WorkingArea.Width - 20);
            };
            tip.Draw += delegate(object sender, DrawToolTipEventArgs e)
            {
                PlaceTip(e.Graphics, tip.Tag as Rectangle?, e.AssociatedControl);
                using (SolidBrush brush = new SolidBrush(Raised)) e.Graphics.FillRectangle(brush, e.Bounds);
                using (Font font = Font(9.5F * FontScale(e.AssociatedControl), FontStyle.Regular))
                    TextRenderer.DrawText(e.Graphics, e.ToolTipText, font, Rectangle.Inflate(e.Bounds, -10, -7), Ink, TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
            };
        }

        [DllImport("user32.dll")] private static extern IntPtr WindowFromDC(IntPtr dc);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out TipRect rect);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
        [StructLayout(LayoutKind.Sequential)] private struct TipRect { public int Left, Top, Right, Bottom; }

        // Pixels for a help text: a menu has no window of its own to ask, so it counts from 100 % by itself.
        private static float TipScale(Control control) { return control.FindForm() == null ? control.DeviceDpi / 96F * TextZoom(control) : Scale(control); }

        // The size of a help text broken into lines, never wider than the room there is for it.
        internal static Size TipSize(string text, Control control, int room)
        {
            using (Font font = Font(9.5F * FontScale(control), FontStyle.Regular))
            {
                Size size = TextRenderer.MeasureText(text, font, new Size(Math.Min((int)(460 * TipScale(control)), room - 20), 0), TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
                return new Size(size.Width + 20, size.Height + 14);
            }
        }

        // Windows places a tip as if its text were one line. A long text near the right edge was cut ("...for an app opened f"),
        // or was pushed to the far left of the screen, away from its button (1920 x 1080 at 150 %).
        // Once its real size is known: beside the mouse, inside the screen, and never under the mouse
        // (a tip under the mouse goes away and comes back).
        private static void PlaceTip(Graphics graphics, Rectangle? chosen, Control control)
        {
            IntPtr window;
            IntPtr dc = graphics.GetHdc();
            try { window = WindowFromDC(dc); } finally { graphics.ReleaseHdc(dc); }
            TipRect r;
            if (window == IntPtr.Zero || !GetWindowRect(window, out r)) return;
            Rectangle tip = Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom);
            Rectangle owner = control.RectangleToScreen(control.ClientRectangle);
            Point at = chosen.HasValue ? chosen.Value.Location :
                TipPlace(tip, owner, Cursor.Position, Screen.FromPoint(owner.Contains(Cursor.Position) ? Cursor.Position : tip.Location).WorkingArea);
            if (at != tip.Location) SetWindowPos(window, IntPtr.Zero, at.X, at.Y, 0, 0, 0x0001 | 0x0004 | 0x0010 | 0x0200); // no size, z-order, activation, owner z-order
        }

        internal static Point TipPlace(Rectangle tip, Rectangle control, Point mouse, Rectangle area)
        {
            // Shown from the keyboard, or after a click on an ⓘ, the mouse may be elsewhere: then the control counts.
            bool hovered = control.Contains(mouse);
            int beside = hovered ? mouse.X : control.Left;
            int x = Math.Max(area.Left, Math.Min(tip.Right <= beside ? beside : tip.Left, area.Right - tip.Width));
            int y = Math.Max(area.Top, Math.Min(tip.Top, area.Bottom - tip.Height));
            if (hovered && new Rectangle(x, y, tip.Width, tip.Height).Contains(mouse))
                y = mouse.Y - tip.Height - 6 >= area.Top ? mouse.Y - tip.Height - 6 : Math.Min(mouse.Y + 24, area.Bottom - tip.Height);
            return new Point(x, y);
        }

        // The help of a menu entry: beside the menu, on the side with more room when it does not fit on the right.
        // Empty when neither side has room for a readable text.
        internal static Rectangle TipBesideMenu(Rectangle menu, int entryTop, string text, Control control, Rectangle area)
        {
            int gap = (int)(6 * TipScale(control)), right = area.Right - menu.Right - gap, left = menu.Left - area.Left - gap;
            Size wanted = TipSize(text, control, Int32.MaxValue);
            bool onRight = wanted.Width <= right || right >= left;
            int room = onRight ? right : left;
            if (room < 160 * TipScale(control)) return Rectangle.Empty;
            Size size = TipSize(text, control, room);
            return new Rectangle(onRight ? menu.Right + gap : menu.Left - gap - size.Width,
                Math.Max(area.Top, Math.Min(entryTop, area.Bottom - size.Height)), size.Width, size.Height);
        }

        // Lists: the flat Windows list keeps a light frame and a light arrow box. Both are painted over in the theme.
        // DropDown combos also host a child Edit HWND that Windows paints white when disabled; handle WM_CTLCOLOR* to keep it dark.
        [DllImport("gdi32.dll")] private static extern IntPtr CreateSolidBrush(int colorRef);
        [DllImport("gdi32.dll")] private static extern bool DeleteObject(IntPtr handle);
        [DllImport("gdi32.dll")] private static extern int SetBkColor(IntPtr hdc, int colorRef);
        [DllImport("gdi32.dll")] private static extern int SetTextColor(IntPtr hdc, int colorRef);

        private sealed class ComboPainter : NativeWindow
        {
            private readonly ComboBox combo;
            private IntPtr raisedBrush = IntPtr.Zero;
            private IntPtr disabledBrush = IntPtr.Zero;
            private static int ColorRef(Color c) { return c.R | (c.G << 8) | (c.B << 16); }

            internal ComboPainter(ComboBox combo)
            {
                this.combo = combo;
                raisedBrush = CreateSolidBrush(ColorRef(Raised));
                disabledBrush = CreateSolidBrush(ColorRef(Disabled));
                if (combo.IsHandleCreated) AssignHandle(combo.Handle);
                combo.HandleCreated += delegate { AssignHandle(combo.Handle); };
                combo.HandleDestroyed += delegate { ReleaseHandle(); };
                combo.Disposed += delegate
                {
                    if (raisedBrush != IntPtr.Zero) { DeleteObject(raisedBrush); raisedBrush = IntPtr.Zero; }
                    if (disabledBrush != IntPtr.Zero) { DeleteObject(disabledBrush); disabledBrush = IntPtr.Zero; }
                };
                // Widening the window left the old arrow in place and a white frame on the new part until the mouse passed over it
                // (in PC VR Direct): Windows repaints only the new strip.
                combo.SizeChanged += delegate { combo.Invalidate(true); };
                combo.EnabledChanged += delegate
                {
                    combo.BackColor = combo.Enabled ? Raised : Disabled;
                    combo.Invalidate(true);
                };
            }

            protected override void WndProc(ref Message m)
            {
                // WM_CTLCOLOREDIT (0x0133) & WM_CTLCOLORSTATIC (0x0138): keep DropDown inner edit dark even when disabled.
                if ((m.Msg == 0x0133 || m.Msg == 0x0138) && !combo.IsDisposed)
                {
                    Color back = combo.Enabled ? Raised : Disabled;
                    Color text = combo.Enabled ? Ink : DisabledText;
                    SetBkColor(m.WParam, ColorRef(back));
                    SetTextColor(m.WParam, ColorRef(text));
                    m.Result = combo.Enabled ? raisedBrush : disabledBrush;
                    return;
                }
                base.WndProc(ref m);
                if (m.Msg != 0x000F || combo.IsDisposed) return;
                try
                {
                    using (Graphics g = Graphics.FromHwnd(Handle))
                    {
                        Rectangle r = combo.ClientRectangle;
                        int box = (int)Math.Ceiling(17F * combo.DeviceDpi / 96F) + 2;
                        Color bg = combo.Enabled ? Raised : Disabled;
                        using (SolidBrush fill = new SolidBrush(bg)) g.FillRectangle(fill, r.Right - box - 1, 0, box + 1, r.Height);
                        // Cover all three native outer/inner border rings (0, 1, 2) so disabled DropDownList never shows a 1-px light frame.
                        using (Pen frame = new Pen(bg, 1F))
                        {
                            if (r.Width > 1 && r.Height > 1) g.DrawRectangle(frame, 0, 0, r.Width - 1, r.Height - 1);
                            if (r.Width > 3 && r.Height > 3) g.DrawRectangle(frame, 1, 1, r.Width - 3, r.Height - 3);
                            if (r.Width > 5 && r.Height > 5) g.DrawRectangle(frame, 2, 2, r.Width - 5, r.Height - 5);
                        }
                        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                        float half = Math.Max(3F, r.Height / 9F), cx = r.Right - box / 2F - 1, cy = r.Height / 2F;
                        using (SolidBrush arrow = new SolidBrush(combo.Enabled ? Muted : DisabledText))
                            g.FillPolygon(arrow, new PointF[] { new PointF(cx - half, cy - half / 2), new PointF(cx + half, cy - half / 2), new PointF(cx, cy + half / 2 + 1) });
                    }
                }
                catch (Exception) { }
            }
        }

        private static readonly HashSet<ComboBox> paintedCombos = new HashSet<ComboBox>();

        // Gives the standard controls under root the common look. Buttons listed in primary are filled.
        internal static void Apply(Control root, params Button[] primary)
        {
            List<Button> filled = new List<Button>(primary);
            Walk(root, delegate(Control control)
            {
                Button button = control as Button;
                ComboBox combo = control as ComboBox;
                if (button != null) { if (filled.Contains(button)) Button(button, Kind.Primary); else if (!buttons.ContainsKey(button)) Button(button, Kind.Secondary); }
                else if (combo != null)
                {
                    combo.FlatStyle = FlatStyle.Flat; combo.BackColor = Raised; combo.ForeColor = Ink; Outline(combo);
                    if (paintedCombos.Add(combo))
                    {
                        ComboBox tracked = combo;
                        tracked.Disposed += delegate { paintedCombos.Remove(tracked); };
                        new ComboPainter(tracked);
                    }
                }
                else if (control is NumericUpDown) { NumericUpDown number = (NumericUpDown)control; number.BorderStyle = BorderStyle.None; number.BackColor = Raised; number.ForeColor = Ink; Outline(control); Arrows(number); }
                else if (control is GroupBox) Section((GroupBox)control);
                else if (control is CheckBox || control is RadioButton) Mark((ButtonBase)control);
                else if (control is TrackBar) { control.BackColor = Behind(control); Slider((TrackBar)control); }
                else if (control is System.Windows.Forms.ListBox || control is TextBoxBase) { control.BackColor = control is TextBoxBase && ((TextBoxBase)control).ReadOnly ? Behind(control) : Raised; control.ForeColor = Ink; DarkScroll(control); }
                else if (control is ScrollableControl && ((ScrollableControl)control).AutoScroll) DarkScroll(control);
                // A status line with "Apply Wi-Fi & video" lost its & (Windows took it as a shortcut letter).
                else if (control is System.Windows.Forms.Label) ((System.Windows.Forms.Label)control).UseMnemonic = false;
            });
        }

        private static void Walk(Control root, Action<Control> visit)
        {
            visit(root);
            foreach (Control child in root.Controls) Walk(child, visit);
        }
    }

    // The "working…" bar in the Manager's colours: a rounded track with an orange piece going across. The Windows
    // progress bar stayed light green on the dark windows.
    internal sealed class Marquee : Control
    {
        private readonly Timer timer = new Timer { Interval = 33 };
        private float phase;

        internal Marquee()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
            AccessibleRole = AccessibleRole.ProgressBar;
            timer.Tick += delegate { phase = (phase + 0.015F) % 1.35F; Invalidate(); };
        }

        protected override void OnVisibleChanged(EventArgs e)
        {
            base.OnVisibleChanged(e);
            timer.Enabled = Visible;
            if (!Visible) phase = 0F;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            using (SolidBrush back = new SolidBrush(Parent != null ? Parent.BackColor : Theme.Surface)) g.FillRectangle(back, ClientRectangle);
            RectangleF track = new RectangleF(0.5F, 0.5F, Math.Max(4F, ClientSize.Width - 1F), Math.Max(4F, ClientSize.Height - 1F));
            float radius = track.Height / 2F;
            using (GraphicsPath path = Theme.Rounded(track, radius))
            {
                using (SolidBrush brush = new SolidBrush(Theme.Raised)) g.FillPath(brush, path);
                float width = track.Width * 0.35F, left = track.X + (phase - 0.35F) * track.Width;
                RectangleF piece = RectangleF.Intersect(new RectangleF(left, track.Y, width, track.Height), track);
                if (piece.Width > 1F)
                {
                    using (Region clip = g.Clip)
                    {
                        g.SetClip(path);
                        using (GraphicsPath piecePath = Theme.Rounded(piece, Math.Min(radius, piece.Width / 2F)))
                        using (LinearGradientBrush brush = Theme.Gradient(piece)) g.FillPath(brush, piecePath);
                        g.Clip = clip;
                    }
                }
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) timer.Dispose();
            base.Dispose(disposing);
        }
    }
    // The small grey ⓘ: the longer explanations leave the window and show when the
    // mouse rests on it, through the same HoverHelp tips as the buttons. Help may change while the Manager runs.
    internal sealed class InfoMark : Control
    {
        // The ring keeps its size and place, and the area that answers the mouse is a
        // little larger (Pad on every side), so the help shows without aiming at a 15-pixel circle.
        internal const int RingLogical = 15, Pad = 3;
        private string help = "";
        private bool over, shownByClick, warning;

        // A warning mark (PC VR Direct): the same ⓘ in the accent colour, for a limit the person should know about.
        internal bool Warning { get { return warning; } set { warning = value; Invalidate(); } }

        internal InfoMark(string help)
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor | ControlStyles.ResizeRedraw, true);
            SetStyle(ControlStyles.Selectable, false);
            BackColor = Color.Transparent;
            TabStop = false;
            Cursor = Cursors.Help;
            AccessibleRole = AccessibleRole.HelpBalloon;
            AccessibleName = "More information";
            Size = new Size(RingLogical + 2 * Pad, RingLogical + 2 * Pad);
            Help = help;
        }

        internal string Help
        {
            get { return help; }
            set { help = value ?? ""; AccessibleDescription = help; HoverHelp.Set(this, help); }
        }

        // Places the mark so that its ring starts at ringLeft and is centred on a row; the hover area goes Pad around it.
        // The mark is brought in front of the text before it, which may reach under its hover area.
        internal void PlaceRing(int ringLeft, int rowTop, int rowHeight)
        {
            float scale = Theme.Scale(this);
            int ring = (int)Math.Round(RingLogical * scale), pad = (int)Math.Round(Pad * scale), box = ring + 2 * pad;
            // Never taller than its row, so nothing of it is hidden; the ring stays centred on the row.
            int high = Math.Max(ring, Math.Min(box, rowHeight));
            SetBounds(ringLeft - pad, rowTop + (rowHeight - high) / 2, box, high);
            if (Parent != null && Parent.Controls.GetChildIndex(this) != 0) BringToFront();
        }

        protected override void OnMouseEnter(EventArgs e) { over = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e)
        {
            over = false; Invalidate();
            if (shownByClick) { shownByClick = false; HoverHelp.HideNow(this); }
            base.OnMouseLeave(e);
        }

        // People click an ⓘ. A click hides a Windows tip and keeps it hidden until the mouse leaves, so a click shows it now.
        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button == MouseButtons.Left) shownByClick = HoverHelp.ShowNow(this, help);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            float scale = Theme.Scale(this);
            Color back = Theme.Page;
            for (Control parent = Parent; parent != null; parent = parent.Parent) if (parent.BackColor != Color.Transparent) { back = parent.BackColor; break; }
            using (SolidBrush behind = new SolidBrush(back)) g.FillRectangle(behind, ClientRectangle);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            float size = (RingLogical - 2F) * scale;
            RectangleF ring = new RectangleF((ClientSize.Width - size) / 2F, (ClientSize.Height - size) / 2F, size, size);
            Color ink = Warning ? Theme.Accent : over ? Theme.Ink : Theme.Muted;
            using (Pen pen = new Pen(Warning ? (over ? Theme.Accent : Color.FromArgb(190, Theme.Accent)) : over ? Theme.Muted : Theme.DisabledText, 1.3F * scale)) g.DrawEllipse(pen, ring);
            using (SolidBrush brush = new SolidBrush(ink))
            {
                float stem = Math.Max(1.2F, 1.5F * scale), cx = ring.X + ring.Width / 2F;
                g.FillEllipse(brush, cx - stem * 0.65F, ring.Y + ring.Height * 0.22F, stem * 1.3F, stem * 1.3F);
                g.FillRectangle(brush, cx - stem / 2F, ring.Y + ring.Height * 0.42F, stem, ring.Height * 0.36F);
            }
        }
    }

    // One line that ends in an ⓘ: a label, heading or tick box, then the mark right after its text.
    // The line keeps its natural width (plus a little room, so the text never ends in "…" at other scales).
    internal sealed class InfoRow : Panel
    {
        internal readonly Control Lead;
        internal readonly InfoMark Info;
        private readonly int inset;

        internal InfoRow(Control lead, string help, int insetLogical)
        {
            Lead = lead; Info = new InfoMark(help); inset = insetLogical;
            BackColor = Color.Transparent; Margin = new Padding(0); Padding = new Padding(0);
            lead.Dock = DockStyle.None; lead.Margin = new Padding(0);
            Controls.Add(Info); Controls.Add(lead);
            Info.BringToFront();
            Layout += delegate { Arrange(); };
            lead.TextChanged += delegate { Arrange(); };
        }

        // Device pixels this line needs: the text, the room after it, and the mark.
        internal int Needed
        {
            get { float scale = Theme.Scale(this); return Theme.TextWidth(Lead, inset) + (int)Math.Ceiling(12F * scale) + (int)Math.Round(20F * scale); }
        }

        private void Arrange()
        {
            float scale = Theme.Scale(this);
            int mark = (int)Math.Round(InfoMark.RingLogical * scale), gap = (int)Math.Round(7F * scale);
            int text = Theme.TextWidth(Lead, inset);
            int width = Math.Max(0, Math.Min(ClientSize.Width - mark - gap, text + (int)Math.Ceiling(12F * scale)));
            Lead.SetBounds(0, 0, width, ClientSize.Height);
            Info.PlaceRing(Math.Min(text + gap, Math.Max(0, ClientSize.Width - mark)), 0, ClientSize.Height);
        }
    }
}
