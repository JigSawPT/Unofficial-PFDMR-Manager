// Where the Manager's windows open: one switch for arranging them around one another, and
// for each kind of window the monitor and the place it opens in. Saved on this PC only, in state/window-layout.json.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset
{
    internal sealed class WindowKind
    {
        internal readonly string Key, Label, Note, Short;
        private WindowKind(string key, string label, string note, string shortLabel) { Key = key; Label = label; Note = note; Short = shortLabel; }

        internal static readonly WindowKind Main = new WindowKind("main", "Main window", "This window.", "Main");
        internal static readonly WindowKind Control = new WindowKind("control", "Control window", "The headset picture in Cursor mode and Motion controllers mode.", "Control");
        internal static readonly WindowKind Controllers = new WindowKind("controllers", "SteamVR virtual controllers", "The controller panel of PC VR Direct.", "Controllers");
        internal static readonly WindowKind Pcvr = new WindowKind("pcvr", "PC VR Direct", "Connecting to Steam Link or Virtual Desktop.", "PC VR");
        internal static readonly WindowKind Sos = new WindowKind("sos", "SOS · recovery controls", "The recovery panel.", "SOS");
        internal static readonly WindowKind[] All = { Main, Control, Controllers, Pcvr, Sos };

        // Which kind a window title belongs to; null for a title that is not one of these.
        internal static WindowKind Of(string title)
        {
            if (title == WindowArranger.TitlePrefix) return Main;
            if (title.StartsWith(WindowArranger.TitlePrefix + " · Control") || title.StartsWith(WindowArranger.TitlePrefix + " · Mirror")) return Control;
            if (title.Contains("SteamVR virtual controllers")) return Controllers;
            if (title == WindowArranger.TitlePrefix + " - PC VR Direct") return Pcvr;
            if (title.StartsWith("SOS · ")) return Sos;
            return null;
        }
    }

    internal static class WindowPlace
    {
        internal const string Arrange = "arrange", Remember = "remember", Centre = "centre", Left = "left", Right = "right", Top = "top", Bottom = "bottom",
            TopLeft = "top-left", TopRight = "top-right", BottomLeft = "bottom-left", BottomRight = "bottom-right";
        // "Where you left it" comes first; it is the place of a window with no saved choice.
        internal static readonly string[] All = { Remember, Arrange, Centre, Left, Right, Top, Bottom, TopLeft, TopRight, BottomLeft, BottomRight };

        internal static string Label(string place)
        {
            switch (place)
            {
                case Arrange: return "Arranged with the others";
                case Remember: return "Where you left it";
                case Centre: return "Centre";
                case Left: return "Left half";
                case Right: return "Right half";
                case Top: return "Top half";
                case Bottom: return "Bottom half";
                case TopLeft: return "Top-left quarter";
                case TopRight: return "Top-right quarter";
                case BottomLeft: return "Bottom-left quarter";
                case BottomRight: return "Bottom-right quarter";
            }
            return place;
        }

        // The part of the work area a fixed place stands for; the whole area for the centre.
        internal static Rectangle Slot(Rectangle work, string place)
        {
            int halfW = work.Width / 2, halfH = work.Height / 2;
            switch (place)
            {
                case Left: return new Rectangle(work.Left, work.Top, halfW, work.Height);
                case Right: return new Rectangle(work.Left + halfW, work.Top, work.Width - halfW, work.Height);
                case Top: return new Rectangle(work.Left, work.Top, work.Width, halfH);
                case Bottom: return new Rectangle(work.Left, work.Top + halfH, work.Width, work.Height - halfH);
                case TopLeft: return new Rectangle(work.Left, work.Top, halfW, halfH);
                case TopRight: return new Rectangle(work.Left + halfW, work.Top, work.Width - halfW, halfH);
                case BottomLeft: return new Rectangle(work.Left, work.Top + halfH, halfW, work.Height - halfH);
                case BottomRight: return new Rectangle(work.Left + halfW, work.Top + halfH, work.Width - halfW, work.Height - halfH);
            }
            return work;
        }
    }

    internal sealed class WindowChoice
    {
        internal string Monitor = "";            // "" = the main window's monitor; otherwise a monitor's device name
        // The program remembers the monitor, the size and the position of the windows.
        // A window with no saved choice goes back where it was left; a saved choice stays as the person made it.
        internal string Place = WindowPlace.Remember;
        internal Rectangle? Last;               // for "Where you left it": the window's normal (not maximized) bounds
        internal bool Maximized;                // for "Where you left it": the window was maximized when it was last seen
    }

    internal sealed class WindowLayout
    {
        internal bool ArrangeTogether = true;
        internal readonly Dictionary<string, WindowChoice> Choices = new Dictionary<string, WindowChoice>();

        internal static string File(string appFolder) { return Path.Combine(appFolder, "state", "window-layout.json"); }

        internal WindowChoice For(WindowKind kind)
        {
            WindowChoice choice;
            // A window of the Manager that is none of these kinds is arranged with the others, as before.
            if (kind == null) return new WindowChoice { Place = WindowPlace.Arrange };
            if (!Choices.TryGetValue(kind.Key, out choice)) Choices[kind.Key] = choice = new WindowChoice();
            return choice;
        }

        // The layout file and the Tk windows use the original 96 DPI units.
        // Keep monitor origins fixed, including displays left of the primary.
        [DllImport("user32.dll")] private static extern IntPtr MonitorFromPoint(Point point, uint flags);
        [DllImport("shcore.dll")] private static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint x, out uint y);

        internal static int MonitorDpi(Rectangle area)
        {
            if (Application.HighDpiMode != HighDpiMode.PerMonitorV2) return 96;
            IntPtr handle = MonitorFromPoint(new Point(area.Left + area.Width / 2, area.Top + area.Height / 2), 2);
            return GetDpiForMonitor(handle, 0, out uint dpi, out _) == 0 && dpi > 0 ? (int)dpi : 96;
        }

        internal static Rectangle ConvertBounds(Rectangle r, Point origin, int from, int to)
        {
            Size offset = Theme.AtDpi(new Size(r.X - origin.X, r.Y - origin.Y), from, to);
            return new Rectangle(origin + offset, Theme.AtDpi(r.Size, from, to));
        }

        private static Rectangle StoredBounds(Rectangle r, string monitor, bool writing)
        {
            if (Application.HighDpiMode != HighDpiMode.PerMonitorV2) return r;
            Screen screen = Monitor(monitor);
            if (screen == null) return r;
            int dpi = MonitorDpi(screen.Bounds);
            return ConvertBounds(r, screen.Bounds.Location, writing ? dpi : 96, writing ? 96 : dpi);
        }

        internal static WindowLayout Load(string appFolder)
        {
            WindowLayout layout = new WindowLayout();
            try
            {
                string path = File(appFolder);
                if (!System.IO.File.Exists(path)) return layout;
                Dictionary<string, object> data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(System.IO.File.ReadAllText(path, Encoding.UTF8));
                object value;
                if (data.TryGetValue("arrange_together", out value) && value is bool) layout.ArrangeTogether = (bool)value;
                Dictionary<string, object> windows = data.TryGetValue("windows", out value) ? value as Dictionary<string, object> : null;
                if (windows != null)
                    foreach (WindowKind kind in WindowKind.All)
                    {
                        Dictionary<string, object> item = windows.TryGetValue(kind.Key, out value) ? value as Dictionary<string, object> : null;
                        if (item == null) continue;
                        WindowChoice choice = layout.For(kind);
                        if (item.TryGetValue("monitor", out value) && value is string) choice.Monitor = (string)value;
                        if (item.TryGetValue("place", out value) && value is string && Array.IndexOf(WindowPlace.All, (string)value) >= 0) choice.Place = (string)value;
                        object[] last = item.TryGetValue("last", out value) ? value as object[] : null;
                        if (last == null && value is System.Collections.ArrayList) last = ((System.Collections.ArrayList)value).ToArray();
                        if (last != null && last.Length == 4) choice.Last = StoredBounds(new Rectangle(Convert.ToInt32(last[0]), Convert.ToInt32(last[1]), Convert.ToInt32(last[2]), Convert.ToInt32(last[3])), choice.Monitor, false);
                        if (item.TryGetValue("maximized", out value) && value is bool) choice.Maximized = (bool)value;
                    }
            }
            catch (Exception) { return new WindowLayout(); }   // a damaged file gives the defaults, never a failure
            return layout;
        }

        internal void Save(string appFolder)
        {
            Dictionary<string, object> windows = new Dictionary<string, object>();
            foreach (KeyValuePair<string, WindowChoice> pair in Choices)
            {
                Dictionary<string, object> item = new Dictionary<string, object> { { "monitor", pair.Value.Monitor }, { "place", pair.Value.Place } };
                if (pair.Value.Last.HasValue) { Rectangle r = StoredBounds(pair.Value.Last.Value, pair.Value.Monitor, true); item["last"] = new[] { r.X, r.Y, r.Width, r.Height }; }
                if (pair.Value.Maximized) item["maximized"] = true;
                windows[pair.Key] = item;
            }
            Dictionary<string, object> data = new Dictionary<string, object> { { "schema", 1 }, { "arrange_together", ArrangeTogether }, { "windows", windows } };
            string path = File(appFolder);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temporary = path + ".tmp";
            System.IO.File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(data), new UTF8Encoding(false));
            if (System.IO.File.Exists(path)) System.IO.File.Replace(temporary, path, null); else System.IO.File.Move(temporary, path);
        }

        // Each connected monitor's working area, under the names a choice may hold for it (its own path and its display name).
        internal static Dictionary<string, Rectangle> Monitors()
        {
            Dictionary<string, Rectangle> areas = new Dictionary<string, Rectangle>(StringComparer.OrdinalIgnoreCase);
            Dictionary<string, string> ids = MonitorNames.Ids();
            foreach (Screen screen in Screen.AllScreens) { areas[MonitorNames.Id(screen, ids)] = screen.WorkingArea; areas[screen.DeviceName] = screen.WorkingArea; }
            return areas;
        }

        // Where a window that goes back where it was left opens: its last bounds, when the monitor it was on is still
        // connected and its title bar is on a screen; its size never larger than that screen. Null otherwise: the window then
        // opens centred on the main window's monitor. The window's own minimum size still applies when it is placed.
        internal static Rectangle? Restore(WindowChoice choice, IDictionary<string, Rectangle> monitors)
        {
            if (choice == null || !choice.Last.HasValue) return null;
            if (!String.IsNullOrEmpty(choice.Monitor) && !monitors.ContainsKey(choice.Monitor)) return null;
            Rectangle last = choice.Last.Value;
            if (last.Width <= 0 || last.Height <= 0) return null;
            Rectangle bar = new Rectangle(last.X, last.Y, last.Width, Math.Min(last.Height, 32));
            foreach (Rectangle work in monitors.Values)
            {
                Rectangle seen = Rectangle.Intersect(work, bar);
                if (seen.Width < Math.Min(120, last.Width) || seen.Height < Math.Min(8, bar.Height)) continue;
                return new Rectangle(last.X, last.Y, Math.Min(last.Width, work.Width), Math.Min(last.Height, work.Height));
            }
            return null;
        }

        // The monitor a choice names, or null when it is the main window's or that monitor is not connected now.
        // A choice keeps the monitor's own identity (its EDID path), which stays the same when Windows renumbers its
        // displays; an older choice may hold a display name such as \\.\DISPLAY1.
        internal static Screen Monitor(string chosen)
        {
            if (String.IsNullOrEmpty(chosen)) return null;
            Dictionary<string, string> ids = MonitorNames.Ids();
            foreach (Screen screen in Screen.AllScreens)
            {
                string id;
                if ((ids.TryGetValue(screen.DeviceName, out id) && String.Equals(id, chosen, StringComparison.OrdinalIgnoreCase)) || screen.DeviceName == chosen) return screen;
            }
            return null;
        }
    }

    // The names people know their monitors by ("Odyssey G8"), from Windows' display configuration.
    internal static class MonitorNames
    {
        internal static Dictionary<string, string> Read() { return Query(false); }

        // Display name -> the monitor's own path (manufacturer, product and connection), stable across renumbering.
        internal static Dictionary<string, string> Ids() { return Query(true); }

        // What a choice saves for this monitor: its own path, or its display name when Windows gives no path.
        internal static string Id(Screen screen, Dictionary<string, string> ids)
        {
            string id;
            return ids.TryGetValue(screen.DeviceName, out id) && !String.IsNullOrEmpty(id) ? id : screen.DeviceName;
        }

        private static Dictionary<string, string> Query(bool wantPaths)
        {
            Dictionary<string, string> names = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            try
            {
                uint paths, modes;
                if (GetDisplayConfigBufferSizes(2, out paths, out modes) != 0) return names;   // QDC_ONLY_ACTIVE_PATHS
                PathInfo[] pathArray = new PathInfo[paths];
                ModeInfo[] modeArray = new ModeInfo[modes];
                if (QueryDisplayConfig(2, ref paths, pathArray, ref modes, modeArray, IntPtr.Zero) != 0) return names;
                for (int i = 0; i < paths; i++)
                {
                    SourceName source = new SourceName();
                    source.header.type = 1; source.header.size = (uint)Marshal.SizeOf(typeof(SourceName));
                    source.header.adapterId = pathArray[i].sourceAdapter; source.header.id = pathArray[i].sourceId;
                    TargetName target = new TargetName();
                    target.header.type = 2; target.header.size = (uint)Marshal.SizeOf(typeof(TargetName));
                    target.header.adapterId = pathArray[i].targetAdapter; target.header.id = pathArray[i].targetId;
                    if (DisplayConfigGetDeviceInfo(ref source) != 0 || DisplayConfigGetDeviceInfo(ref target) != 0) continue;
                    string value = wantPaths ? target.monitorDevicePath : target.monitorFriendlyDeviceName;
                    if (!String.IsNullOrEmpty(value)) names[source.viewGdiDeviceName] = value;
                }
            }
            catch (Exception) { }
            return names;
        }

        internal static string Name(Screen screen, Dictionary<string, string> names)
        {
            string name;
            return names.TryGetValue(screen.DeviceName, out name) ? name : screen.DeviceName.Replace(@"\\.\", "").Replace("DISPLAY", "Display ");
        }

        internal static string Size(Screen screen) { return screen.Bounds.Width + " × " + screen.Bounds.Height + (screen.Primary ? " · main display" : ""); }

        internal static string Describe(Screen screen, Dictionary<string, string> names) { return Name(screen, names) + " · " + Size(screen); }

        [StructLayout(LayoutKind.Sequential)] private struct Luid { public uint Low; public int High; }
        [StructLayout(LayoutKind.Sequential)] private struct PathInfo
        {
            public Luid sourceAdapter; public uint sourceId, sourceModeIndex, sourceStatus;
            public Luid targetAdapter; public uint targetId, targetModeIndex, outputTechnology, rotation, scaling;
            public uint refreshNumerator, refreshDenominator, scanLineOrdering; public int targetAvailable; public uint targetStatus, flags;
        }
        [StructLayout(LayoutKind.Explicit, Size = 64)] private struct ModeInfo { [FieldOffset(0)] public uint infoType; }
        [StructLayout(LayoutKind.Sequential)] private struct Header { public uint type, size; public Luid adapterId; public uint id; }
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] private struct SourceName
        {
            public Header header; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string viewGdiDeviceName;
        }
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] private struct TargetName
        {
            public Header header; public uint flags, outputTechnology; public ushort edidManufactureId, edidProductCodeId; public uint connectorInstance;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string monitorFriendlyDeviceName;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string monitorDevicePath;
        }
        [DllImport("user32.dll")] private static extern int GetDisplayConfigBufferSizes(uint flags, out uint paths, out uint modes);
        [DllImport("user32.dll")] private static extern int QueryDisplayConfig(uint flags, ref uint paths, [Out] PathInfo[] pathArray, ref uint modes, [Out] ModeInfo[] modeArray, IntPtr topology);
        [DllImport("user32.dll")] private static extern int DisplayConfigGetDeviceInfo(ref SourceName request);
        [DllImport("user32.dll")] private static extern int DisplayConfigGetDeviceInfo(ref TargetName request);
    }
}
