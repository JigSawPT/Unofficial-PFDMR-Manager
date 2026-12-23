// The Manager's windows place themselves around one another: the main window alone sits in
// the middle of its monitor; with two windows they stand side by side; with three or four they take the quadrants.
// The control window takes the main window's size, and windows are never
// shrunk to share a monitor. When they do not fit side by side at that size, they are all maximized on the monitor and
// the person switches between them (Alt+Tab).
// Windows are arranged only when the set of open windows changes, so a window the person moves afterwards stays put.
// The main window cannot shrink below its minimum size: on a small screen the windows keep to the outer edges of
// their slots and overlap as little as they can.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class WindowArranger : IDisposable
    {
        internal const string TitlePrefix = "Unofficial PFDMR Manager";
        // The PC VR game picture belongs to the monitor the person chose for it.
        internal const string GamePictureTitle = "Unofficial PFDMR Manager - PC VR game";

        private readonly Form main;
        private readonly string appFolder;
        private readonly Timer timer;
        private readonly List<IntPtr> order = new List<IntPtr>();
        private readonly Dictionary<IntPtr, WindowKind> kinds = new Dictionary<IntPtr, WindowKind>();
        private readonly HashSet<IntPtr> seen = new HashSet<IntPtr>();
        private WindowLayout layout;
        private string arranged = "";

        internal WindowArranger(Form main, string appFolder)
        {
            this.main = main;
            this.appFolder = appFolder;
            layout = WindowLayout.Load(appFolder);
            timer = new Timer { Interval = 1000 };
            // Position the launcher before its queued startup dialogs use the
            // owner's monitor. Otherwise the first timer tick moves it alone.
            main.Shown += delegate { Tick(); };
            timer.Tick += delegate { Tick(); };
            timer.Start();
        }

        public void Dispose() { timer.Stop(); timer.Dispose(); try { Remember(); } catch (Exception) { } }

        // After the settings window saves: the new choices apply to windows that open from now on, and the windows
        // that are arranged together are arranged again.
        internal void Reload() { layout = WindowLayout.Load(appFolder); arranged = ""; }

        // Slots for n windows in a work area: 1 centre, 2 halves side by side, 3 or 4 quadrants. Null above four.
        // With rows set, the windows are stacked from top to bottom instead.
        internal static Rectangle[] Slots(Rectangle work, int count, bool rows = false)
        {
            if (count < 1 || count > 4) return null;
            if (count == 1) return new[] { work };
            if (rows)
            {
                Rectangle[] stacked = new Rectangle[count];
                for (int i = 0; i < count; i++)
                {
                    int top = work.Top + work.Height * i / count, bottom = work.Top + work.Height * (i + 1) / count;
                    stacked[i] = new Rectangle(work.Left, top, work.Width, bottom - top);
                }
                return stacked;
            }
            int halfW = work.Width / 2, halfH = work.Height / 2;
            if (count == 2) return new[] { new Rectangle(work.Left, work.Top, halfW, work.Height), new Rectangle(work.Left + halfW, work.Top, work.Width - halfW, work.Height) };
            return new[] {
                new Rectangle(work.Left, work.Top, halfW, halfH), new Rectangle(work.Left + halfW, work.Top, work.Width - halfW, halfH),
                new Rectangle(work.Left, work.Top + halfH, halfW, work.Height - halfH), new Rectangle(work.Left + halfW, work.Top + halfH, work.Width - halfW, work.Height - halfH) };
        }

        // The usual layout unless a window cannot shrink into its slot (the main window has a minimum size) and the
        // same windows would fit stacked from top to bottom, as on a monitor stood upright.
        internal static bool UseRows(Rectangle work, IList<Size> smallest)
        {
            int count = smallest.Count;
            if (count < 2 || count > 4) return false;
            Rectangle[] usual = Slots(work, count), stacked = Slots(work, count, true);
            bool usualFits = true, stackedFits = true;
            for (int i = 0; i < count; i++)
            {
                usualFits &= smallest[i].Width <= usual[i].Width && smallest[i].Height <= usual[i].Height;
                stackedFits &= smallest[i].Width <= stacked[i].Width && smallest[i].Height <= stacked[i].Height;
            }
            return !usualFits && stackedFits;
        }

        // Where a window of this size goes in its slot: centred when it fits; when it is wider or taller than the slot,
        // pushed to the slot's outer edge so neighbours overlap as little as possible; always inside the work area.
        internal static Point Place(Rectangle slot, Size size, Rectangle work)
        {
            int x = slot.Left + (slot.Width - size.Width) / 2, y = slot.Top + (slot.Height - size.Height) / 2;
            if (size.Width > slot.Width) x = slot.Left == work.Left ? work.Left : slot.Right - size.Width;
            if (size.Height > slot.Height) y = slot.Top == work.Top ? work.Top : slot.Bottom - size.Height;
            x = Math.Max(work.Left, Math.Min(x, work.Right - size.Width));
            y = Math.Max(work.Top, Math.Min(y, work.Bottom - size.Height));
            return new Point(x, y);
        }

        // The size a window gets: no larger than its slot (the window's own minimum still applies), never enlarged.
        internal static Size Fit(Rectangle slot, Size size, int count)
        {
            if (count == 1) return size;
            return new Size(Math.Min(size.Width, slot.Width), Math.Min(size.Height, slot.Height));
        }

        // Every window at its wanted size fits its slot.
        internal static bool AllFit(Rectangle[] slots, IList<Size> wanted)
        {
            for (int i = 0; i < wanted.Count; i++) if (wanted[i].Width > slots[i].Width || wanted[i].Height > slots[i].Height) return false;
            return true;
        }

        private void Tick()
        {
            if (main.IsDisposed || !main.Visible || main.WindowState == FormWindowState.Minimized) return;
            if ((Control.MouseButtons & MouseButtons.Left) != 0) return;   // never while something is being dragged
            if (main.WindowState == FormWindowState.Maximized)
            {
                // The windows did not fit side by side: one that opens now (a control window) is maximized there too.
                // A window with a place of its own (fixed, or where it was last left) still goes to that place.
                foreach (KeyValuePair<IntPtr, string> window in Ours())
                {
                    if (window.Key == main.Handle || seen.Contains(window.Key)) continue;
                    WindowKind kind = WindowKind.Of(window.Value);
                    seen.Add(window.Key);   // once: a window the person restores afterwards stays as they left it
                    kinds[window.Key] = kind;
                    if (OpenInChosenPlace(window.Key, kind)) continue;
                    Screen screen = WindowLayout.Monitor(layout.For(kind).Monitor) ?? Screen.FromHandle(main.Handle);
                    if (kind == WindowKind.Control && screen.WorkingArea.Width * 96 < 1600 * WindowLayout.MonitorDpi(screen.WorkingArea))
                        Maximize(window.Key, screen.WorkingArea);
                    else
                        Put(window.Key, screen.WorkingArea, screen.WorkingArea, true);
                }
                Remember();
                return;
            }
            Dictionary<IntPtr, string> found = Ours();
            // A maximized or minimized window is not in the list above. One that goes back where it was left stays known, so
            // that its maximized state is kept and it is not placed again when it is restored.
            foreach (IntPtr gone in new List<IntPtr>(seen)) if (!found.ContainsKey(gone) && !KeptAway(gone)) { seen.Remove(gone); kinds.Remove(gone); }
            order.RemoveAll(handle => !found.ContainsKey(handle));
            foreach (KeyValuePair<IntPtr, string> window in found)
            {
                if (seen.Contains(window.Key)) continue;
                seen.Add(window.Key);
                WindowKind kind = window.Key == main.Handle ? WindowKind.Main : WindowKind.Of(window.Value);
                kinds[window.Key] = kind;
                if (!OpenInChosenPlace(window.Key, kind) && !order.Contains(window.Key)) order.Add(window.Key);
            }
            Remember();
            if (order.Remove(main.Handle)) order.Insert(0, main.Handle);   // the main window always comes first
            string key = String.Join(",", order.ConvertAll(handle => handle.ToString()).ToArray());
            if (key == arranged) return;
            arranged = key;
            if (!layout.ArrangeTogether) return;
            // Each group is arranged on its own monitor: the one chosen for it, or the main window's.
            Dictionary<string, List<IntPtr>> groups = new Dictionary<string, List<IntPtr>>();
            foreach (IntPtr handle in order)
            {
                Screen screen = WindowLayout.Monitor(layout.For(Kind(handle)).Monitor) ?? Screen.FromHandle(main.Handle);
                if (!groups.ContainsKey(screen.DeviceName)) groups[screen.DeviceName] = new List<IntPtr>();
                groups[screen.DeviceName].Add(handle);
            }
            foreach (KeyValuePair<string, List<IntPtr>> group in groups)
            {
                Screen screen = WindowLayout.Monitor(group.Key) ?? Screen.FromHandle(main.Handle);
                Arrange(group.Value, screen.WorkingArea);
            }
        }

        private WindowKind Kind(IntPtr handle) { WindowKind kind; return kinds.TryGetValue(handle, out kind) ? kind : null; }

        // A window with a fixed place, or one that goes back where it was left, is placed once when it opens and then
        // left to the person. Returns false for a window that is arranged with the others.
        private readonly HashSet<IntPtr> placedControls = new HashSet<IntPtr>();
        [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr handle, uint command);

        private bool OpenInChosenPlace(IntPtr handle, WindowKind kind)
        {
            // Tk replaces the captioned wrapper on both fullscreen transitions.
            // Its client survives. Replaying saved bounds on that client races
            // the restore to maximized and can move a window the user just moved.
            if (kind == WindowKind.Control)
            {
                placedControls.RemoveWhere(client => !IsWindow(client));
                IntPtr clientWindow = GetWindow(handle, 5); // GW_CHILD
                if (clientWindow != IntPtr.Zero && !placedControls.Add(clientWindow)) return true;
            }
            WindowChoice choice = layout.For(kind);
            if (choice.Place == WindowPlace.Arrange)
            {
                // Not arranged together, but a monitor was chosen: open centred there.
                Screen chosen = WindowLayout.Monitor(choice.Monitor);
                if (!layout.ArrangeTogether && chosen != null) Put(handle, chosen.WorkingArea, chosen.WorkingArea, true);
                return !layout.ArrangeTogether;
            }
            if (choice.Place == WindowPlace.Remember)
            {
                // The monitor, position, size and maximized state it had; on the main window's
                // monitor, centred, when that monitor is gone or the window would be off every screen.
                Rectangle? r = WindowLayout.Restore(choice, WindowLayout.Monitors());
                if (r.HasValue)
                {
                    Rectangle b = r.Value;
                    RestoreBounds(handle, b);
                    if (choice.Maximized && (GetWindowLongPtr(handle, -16).ToInt64() & MaximizeBoxStyle) != 0) ShowWindow(handle, 3);
                }
                else if (handle != main.Handle)
                {
                    Screen mainScreen = Screen.FromHandle(main.Handle);
                    Put(handle, mainScreen.WorkingArea, mainScreen.WorkingArea, true);
                }
                return true;
            }
            Screen screen = WindowLayout.Monitor(choice.Monitor) ?? Screen.FromHandle(main.Handle);
            Put(handle, WindowPlace.Slot(screen.WorkingArea, choice.Place), screen.WorkingArea, choice.Place == WindowPlace.Centre);
            return true;
        }

        internal static Rectangle FitRestoredWindow(Rectangle saved, Size minimum, Rectangle area)
        {
            saved.Size = new Size(Math.Max(saved.Width, minimum.Width), Math.Max(saved.Height, minimum.Height));
            return LauncherForm.FitBounds(saved, area);
        }

        private static void RestoreBounds(IntPtr handle, Rectangle b)
        {
            // Moving to a monitor with another scale can resize the window on the way.
            Rectangle area = Screen.FromRectangle(b).WorkingArea;
            if (Control.FromHandle(handle) is Form form)
                b = FitRestoredWindow(b, form.MinimumSize, area);
            SetWindowPos(handle, IntPtr.Zero, b.X, b.Y, b.Width, b.Height, NoZOrder | NoActivate);
            SetWindowPos(handle, IntPtr.Zero, b.X, b.Y, b.Width, b.Height, NoZOrder | NoActivate);
            // The new minimum (e.g. larger text) may override the saved size.
            // Clamp the position using the size the window actually accepted.
            if (!GetWindowRect(handle, out RECT r)) return;
            Rectangle actual = Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom);
            Rectangle fitted = LauncherForm.FitBounds(actual, area);
            if (actual.Location != fitted.Location)
                SetWindowPos(handle, IntPtr.Zero, fitted.X, fitted.Y, 0, 0, NoSize | NoZOrder | NoActivate);
        }

        // The main window goes back where it was left before it shows (called from its Load), so it does not jump a second
        // later. Its own start, centred on its monitor, stays when there is nothing to restore.
        internal void RestoreMain()
        {
            WindowChoice choice = layout.For(WindowKind.Main);
            if (choice.Place != WindowPlace.Remember) return;
            seen.Add(main.Handle);
            kinds[main.Handle] = WindowKind.Main;
            Rectangle? r = WindowLayout.Restore(choice, WindowLayout.Monitors());
            if (!r.HasValue) return;
            main.StartPosition = FormStartPosition.Manual;
            main.Bounds = r.Value;
            main.Bounds = r.Value;   // again after a move to a monitor with another scale
            if (choice.Maximized) main.WindowState = FormWindowState.Maximized;
        }

        private bool KeptAway(IntPtr handle)
        {
            WindowKind kind = Kind(handle);
            return kind != null && layout.For(kind).Place == WindowPlace.Remember && IsWindow(handle) && (IsZoomed(handle) || IsIconic(handle));
        }

        // Where you left it: the monitor, the place, the size and whether the window is maximized are kept as the person moves
        // it (the timer skips while a mouse button is held, so this is when it stops moving) and before the Manager closes.
        internal void Remember()
        {
            bool changed = false;
            Dictionary<string, string> ids = null;
            foreach (KeyValuePair<IntPtr, WindowKind> pair in new List<KeyValuePair<IntPtr, WindowKind>>(kinds))
            {
                if (pair.Value == null) continue;
                WindowChoice choice = layout.For(pair.Value);
                if (choice.Place != WindowPlace.Remember || !IsWindow(pair.Key) || !IsWindowVisible(pair.Key) || IsIconic(pair.Key)) continue;
                if (ids == null) ids = MonitorNames.Ids();
                string monitor = MonitorNames.Id(Screen.FromHandle(pair.Key), ids);
                if (IsZoomed(pair.Key))
                {
                    // The bounds stay those it had before it was maximized.
                    if (choice.Maximized && choice.Monitor == monitor) continue;
                    choice.Maximized = true; choice.Monitor = monitor; changed = true;
                    continue;
                }
                RECT r;
                if (!GetWindowRect(pair.Key, out r)) continue;
                Rectangle now = new Rectangle(r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top);
                if (choice.Last.HasValue && choice.Last.Value == now && !choice.Maximized && choice.Monitor == monitor) continue;
                choice.Last = now; choice.Maximized = false; choice.Monitor = monitor; changed = true;
            }
            if (changed) try { layout.Save(appFolder); } catch (Exception) { }
        }

        // Size the window to its slot (never larger, never enlarged; its own minimum still applies) and place it.
        private static void Put(IntPtr handle, Rectangle slot, Rectangle work, bool keepSize)
        {
            RECT r;
            if (!GetWindowRect(handle, out r)) return;
            Size size = keepSize ? new Size(r.Right - r.Left, r.Bottom - r.Top) : Fit(slot, new Size(r.Right - r.Left, r.Bottom - r.Top), 2);
            if (!keepSize) SetWindowPos(handle, IntPtr.Zero, 0, 0, size.Width, size.Height, NoMove | NoZOrder | NoActivate);
            if (GetWindowRect(handle, out r)) size = new Size(r.Right - r.Left, r.Bottom - r.Top);
            Point at = Place(slot, size, work);
            SetWindowPos(handle, IntPtr.Zero, at.X, at.Y, 0, 0, NoSize | NoZOrder | NoActivate);
        }

        private void Arrange(List<IntPtr> windows, Rectangle work)
        {
            if (windows.Count < 1 || windows.Count > 4) return;
            if (windows.Count == 1) { Put(windows[0], work, work, true); return; }
            // The size each window keeps: the control window the main window's, the others their own.
            RECT m;
            Size mainSize = GetWindowRect(main.Handle, out m) ? new Size(m.Right - m.Left, m.Bottom - m.Top) : main.Size;
            List<Size> wanted = new List<Size>();
            foreach (IntPtr handle in windows)
            {
                RECT r;
                Size now = GetWindowRect(handle, out r) ? new Size(r.Right - r.Left, r.Bottom - r.Top) : Size.Empty;
                wanted.Add(handle == main.Handle ? mainSize : Kind(handle) == WindowKind.Control ? mainSize : now);
            }
            Rectangle[] slots = Slots(work, windows.Count, UseRows(work, wanted));
            if (!AllFit(slots, wanted))
            {
                bool onlyMainAndControl = windows.Count == 2 && windows.TrueForAll(h => h == main.Handle || Kind(h) == WindowKind.Control);
                if (onlyMainAndControl && work.Width * 96 < 1600 * WindowLayout.MonitorDpi(work))
                {
                    foreach (IntPtr handle in windows) Maximize(handle, work);
                }
                else
                {
                    // On 1080p and wider displays, or whenever utility windows (SOS, PC VR Direct) are open,
                    // keep natural sizes in a clean gentle cascade instead of stretching them to empty full-screen frames.
                    for (int i = 0; i < windows.Count; i++)
                    {
                        int offset = i * 36;
                        Rectangle target = new Rectangle(
                            work.Left + Math.Min(offset, Math.Max(0, work.Width / 4)),
                            work.Top + Math.Min(offset, Math.Max(0, work.Height / 4)),
                            Math.Max(1, work.Width - Math.Min(offset, Math.Max(0, work.Width / 4))),
                            Math.Max(1, work.Height - Math.Min(offset, Math.Max(0, work.Height / 4))));
                        Put(windows[i], target, work, true);
                    }
                }
                return;
            }
            for (int i = 0; i < windows.Count; i++)
            {
                SetWindowPos(windows[i], IntPtr.Zero, 0, 0, wanted[i].Width, wanted[i].Height, NoMove | NoZOrder | NoActivate);
                Point at = Place(slots[i], wanted[i], work);
                SetWindowPos(windows[i], IntPtr.Zero, at.X, at.Y, 0, 0, NoSize | NoZOrder | NoActivate);
            }
        }

        // Maximized on this monitor when the window supports maximizing; compact utility dialogs with MaximizeBox=false
        // (such as SOS) stay centred at their natural size instead of stretching into an empty full-screen frame.
        private static void Maximize(IntPtr handle, Rectangle work)
        {
            long style = GetWindowLongPtr(handle, -16).ToInt64();
            if ((style & MaximizeBoxStyle) == 0)
            {
                Put(handle, work, work, true);
                return;
            }
            SetWindowPos(handle, IntPtr.Zero, work.Left, work.Top, 0, 0, NoSize | NoZOrder | NoActivate);
            ShowWindow(handle, 3);
        }

        // Visible, normal, captioned top-level windows titled as this program's, except the game picture.
        private static Dictionary<IntPtr, string> Ours()
        {
            Dictionary<IntPtr, string> result = new Dictionary<IntPtr, string>();
            EnumWindows(delegate (IntPtr handle, IntPtr unused) {
                if (!IsWindowVisible(handle) || IsIconic(handle) || IsZoomed(handle)) return true;
                long style = GetWindowLongPtr(handle, -16).ToInt64();
                if ((style & Caption) != Caption) return true;
                StringBuilder text = new StringBuilder(256);
                GetWindowText(handle, text, text.Capacity);
                string title = text.ToString();
                if ((title.StartsWith(TitlePrefix) || title.EndsWith("\u00b7 " + TitlePrefix)) && !title.StartsWith(GamePictureTitle)) result[handle] = title;
                return true;
            }, IntPtr.Zero);
            return result;
        }

        internal static bool SelfCheck()
        {
            Rectangle work = new Rectangle(0, 0, 2000, 1000);
            Rectangle[] two = Slots(work, 2), four = Slots(work, 4);
            bool slots = Slots(work, 1)[0] == work && two[0] == new Rectangle(0, 0, 1000, 1000) && two[1] == new Rectangle(1000, 0, 1000, 1000) &&
                four[3] == new Rectangle(1000, 500, 1000, 500) && Slots(work, 3).Length == 4 && Slots(work, 5) == null;
            bool centred = Place(work, new Size(800, 400), work) == new Point(600, 300);
            // Too wide for the right half: kept to the right edge, inside the work area.
            bool edge = Place(two[1], new Size(1200, 600), work) == new Point(800, 200) && Place(two[0], new Size(1200, 600), work) == new Point(0, 200);
            bool fit = Fit(two[0], new Size(1400, 600), 2) == new Size(1000, 600) && Fit(work, new Size(1400, 600), 1) == new Size(1400, 600);
            // An upright monitor: the main window (minimum 1280 wide) does not fit a half, so the two are stacked.
            Rectangle upright = new Rectangle(0, 0, 1440, 2512);
            bool rows = UseRows(upright, new[] { new Size(1280, 671), new Size(720, 369) }) && !UseRows(work, new[] { new Size(800, 400), new Size(700, 369) }) &&
                Slots(upright, 2, true)[1] == new Rectangle(0, 1256, 1440, 1256);
            bool places = WindowPlace.Slot(work, WindowPlace.BottomRight) == new Rectangle(1000, 500, 1000, 500) && WindowPlace.Slot(work, WindowPlace.Top) == new Rectangle(0, 0, 2000, 500) &&
                WindowKind.Of("Unofficial PFDMR Manager \u00b7 Control \u00b7 image 0.20s old") == WindowKind.Control && WindowKind.Of("SOS \u00b7 Unofficial PFDMR Manager") == WindowKind.Sos &&
                WindowKind.Of("Unofficial PFDMR Manager - SteamVR virtual controllers (Steam Link)") == WindowKind.Controllers && WindowKind.Of("Notepad") == null;
            // Two windows of the main window's size on the Shift at 300 % (1280 x 672): they do not fit, so both are
            // maximized; on a 2560-wide monitor two 1200-wide windows fit side by side.
            bool maximize = !AllFit(Slots(new Rectangle(0, 0, 1280, 672), 2), new[] { new Size(1296, 688), new Size(1296, 688) }) &&
                AllFit(Slots(new Rectangle(0, 0, 2560, 1392), 2), new[] { new Size(1200, 688), new Size(1200, 688) });
            // Where a window was left. Restored on its monitor; null (centred on the main
            // window's monitor) when that monitor is gone or the window would be off every screen; never larger than the screen.
            Dictionary<string, Rectangle> areas = new Dictionary<string, Rectangle>(StringComparer.OrdinalIgnoreCase) {
                { "A", new Rectangle(0, 0, 1920, 1040) }, { "B", new Rectangle(1920, 0, 2560, 1400) } };
            Rectangle left = new Rectangle(2100, 200, 1296, 688);
            bool restore = WindowLayout.Restore(new WindowChoice { Monitor = "B", Last = left }, areas) == left &&
                WindowLayout.Restore(new WindowChoice { Monitor = "C", Last = left }, areas) == null &&
                WindowLayout.Restore(new WindowChoice { Last = new Rectangle(6000, 200, 1296, 688) }, areas) == null &&
                WindowLayout.Restore(new WindowChoice { Last = new Rectangle(100, -600, 800, 400) }, areas) == null &&
                WindowLayout.Restore(new WindowChoice { Monitor = "A", Last = new Rectangle(10, 10, 3000, 1300) }, areas) == new Rectangle(10, 10, 1920, 1040) &&
                WindowLayout.Restore(new WindowChoice { Maximized = true }, areas) == null;
            // Saved and read back, maximized included. A window with no saved choice goes back where it was left; a saved
            // choice stays (the main window keeps "arranged"); a window of no known kind is still arranged.
            bool saved = false;
            string folder = Path.Combine(Path.GetTempPath(), "pfdm-window-layout-check-" + Guid.NewGuid().ToString("N"));
            try
            {
                WindowLayout written = new WindowLayout();
                written.Choices[WindowKind.Main.Key] = new WindowChoice { Place = WindowPlace.Arrange, Monitor = "A" };
                WindowChoice control = written.For(WindowKind.Control);
                control.Monitor = "B"; control.Last = left; control.Maximized = true;
                written.Save(folder);
                WindowLayout read = WindowLayout.Load(folder);
                WindowChoice back = read.For(WindowKind.Control);
                saved = back.Place == WindowPlace.Remember && back.Last == left && back.Maximized && back.Monitor == "B" &&
                    read.For(WindowKind.Main).Place == WindowPlace.Arrange && read.For(WindowKind.Main).Monitor == "A" &&
                    read.For(WindowKind.Pcvr).Place == WindowPlace.Remember && !read.For(WindowKind.Pcvr).Maximized &&
                    new WindowLayout().For(null).Place == WindowPlace.Arrange && WindowPlace.All[0] == WindowPlace.Remember &&
                    WindowPlace.Label(WindowPlace.Remember) == "Where you left it";
            }
            catch (Exception) { saved = false; }
            finally { try { Directory.Delete(folder, true); } catch (Exception) { } }
            return slots && centred && edge && fit && rows && places && maximize && restore && saved;
        }

        private const long Caption = 0x00C00000L;
        private const long MaximizeBoxStyle = 0x00010000L;
        private const uint NoSize = 0x0001, NoMove = 0x0002, NoZOrder = 0x0004, NoActivate = 0x0010;
        private delegate bool EnumProc(IntPtr handle, IntPtr parameter);
        [StructLayout(LayoutKind.Sequential)] private struct RECT { public int Left, Top, Right, Bottom; }
        [DllImport("user32.dll")] private static extern bool EnumWindows(EnumProc callback, IntPtr parameter);
        [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr handle);
        [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr handle);
        [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr handle);
        [DllImport("user32.dll")] private static extern bool IsZoomed(IntPtr handle);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetWindowText(IntPtr handle, StringBuilder text, int count);
        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] private static extern IntPtr GetWindowLongPtr(IntPtr handle, int index);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr handle, out RECT rect);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr handle, IntPtr after, int x, int y, int width, int height, uint flags);
        [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr handle, int command);
    }
}
