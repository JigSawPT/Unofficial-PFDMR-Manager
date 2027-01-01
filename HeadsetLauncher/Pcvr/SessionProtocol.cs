using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

namespace Pfdm.PcvrCandidate {
    internal sealed class KernelHandle : SafeHandleZeroOrMinusOneIsInvalid {
        public KernelHandle() : base(true) { }
        protected override bool ReleaseHandle() { return Native.CloseHandle(handle); }
    }
    internal static class Native {
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern KernelHandle OpenProcess(uint access, bool inherit, uint pid);
        [DllImport("kernel32.dll", SetLastError=true)] [return: MarshalAs(UnmanagedType.Bool)] internal static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] internal static extern bool QueryFullProcessImageName(KernelHandle process, uint flags, StringBuilder image, ref uint size);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern bool GetProcessTimes(KernelHandle process, out long created, out long exited, out long kernel, out long user);
        [DllImport("kernel32.dll", SetLastError=true)] internal static extern bool GetExitCodeProcess(KernelHandle process, out uint code);
        [DllImport("shell32.dll", CharSet=CharSet.Unicode, SetLastError=true)] internal static extern IntPtr CommandLineToArgvW(string text, out int count);
        [DllImport("kernel32.dll")] internal static extern IntPtr LocalFree(IntPtr data);
        [StructLayout(LayoutKind.Sequential)] internal struct Rect { internal int Left, Top, Right, Bottom; }
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] internal struct MonitorInfo {
            internal int Size; internal Rect Monitor, Work; internal uint Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] internal string Device;
        }
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] internal struct DisplayDevice {
            internal uint Size;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] internal string Name;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] internal string Description;
            internal uint StateFlags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] internal string DeviceId;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] internal string Key;
        }
        [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)]
        internal static extern bool EnumDisplayDevices(string device,uint index,ref DisplayDevice display,uint flags);
        // DEVMODEW public structure; only display fields are read. DriverExtra remains zero.
        [StructLayout(LayoutKind.Explicit,Size=220)] internal struct CurrentDisplayMode {
            [FieldOffset(68)] internal ushort Size;
            [FieldOffset(70)] internal ushort DriverExtra;
            [FieldOffset(72)] internal uint Fields;
            [FieldOffset(76)] internal int X;
            [FieldOffset(80)] internal int Y;
            [FieldOffset(172)] internal uint Width;
            [FieldOffset(176)] internal uint Height;
        }
        [DllImport("user32.dll",EntryPoint="EnumDisplaySettingsExW",CharSet=CharSet.Unicode,ExactSpelling=true,SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)]
        internal static extern bool EnumDisplaySettingsEx(string device,uint mode,ref CurrentDisplayMode display,uint flags);
        internal delegate bool MonitorCallback(IntPtr monitor, IntPtr hdc, ref Rect rect, IntPtr data);
        [DllImport("user32.dll")] internal static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorCallback callback, IntPtr data);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)] internal static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
    }
    internal sealed class ProcessPin {
        internal uint Pid; internal ulong Creation; internal string Image;
        internal static ProcessPin Read(uint pid) {
            using (KernelHandle handle = Native.OpenProcess(0x00101000, false, pid)) {
                if (handle.IsInvalid) throw new InvalidOperationException("Could not verify process " + pid);
                uint exit; long created, exited, kernel, user;
                if (!Native.GetExitCodeProcess(handle, out exit) || exit != 259 || !Native.GetProcessTimes(handle, out created, out exited, out kernel, out user)) throw new InvalidOperationException("The process has ended: " + pid);
                StringBuilder image = new StringBuilder(32768); uint length = (uint)image.Capacity;
                if (!Native.QueryFullProcessImageName(handle, 0, image, ref length)) throw new InvalidOperationException("Process path unavailable: " + pid);
                string path = Protocol.LocalPath(image.ToString());
                if (path.IndexOfAny(new char[] {'\r','\n'}) >= 0) throw new InvalidOperationException("Invalid process path");
                return new ProcessPin { Pid=pid, Creation=unchecked((ulong)created), Image=path };
            }
        }
        internal bool Same(ProcessPin other) { return other != null && Pid == other.Pid && Creation == other.Creation && String.Equals(Image, other.Image, StringComparison.OrdinalIgnoreCase); }
        public override string ToString() { return Path.GetFileNameWithoutExtension(Image) + " — PID " + Pid; }
    }
    internal sealed class DisplayChoice {
        internal int X, Y, Width, Height; internal string Name, InterfaceId;
        internal string Bounds { get { return String.Join(",", new int[] {X,Y,Width,Height}.Select(v => v.ToString(CultureInfo.InvariantCulture))); } }
        public override string ToString() { return Name + " — " + Width + " × " + Height + " (" + X + ", " + Y + ")"; }
        internal static DisplayChoice ResolveSame(DisplayChoice selected,IEnumerable<DisplayChoice> fresh) {
            if(selected==null||String.IsNullOrWhiteSpace(selected.Name)||String.IsNullOrWhiteSpace(selected.InterfaceId))throw new ArgumentException("Monitor identity missing; refresh the list.");
            DisplayChoice[] matches=fresh.Where(d=>String.Equals(d.Name,selected.Name,StringComparison.OrdinalIgnoreCase)&&String.Equals(d.InterfaceId,selected.InterfaceId,StringComparison.OrdinalIgnoreCase)).ToArray();
            if(matches.Length!=1)throw new InvalidOperationException("The chosen monitor disappeared or became ambiguous; refresh the list.");
            return matches[0];
        }
        // The first list defaults to the first display. An updated list must
        // not silently move a user's choice to a different physical monitor.
        internal static DisplayChoice AfterRefresh(DisplayChoice selected, IList<DisplayChoice> fresh) {
            if(selected==null)return fresh.FirstOrDefault();
            try { return ResolveSame(selected,fresh); }
            catch(InvalidOperationException) { return null; }
            catch(ArgumentException) { return null; }
        }
        // With the displays duplicated in Windows, one display has two or more monitors: together they are its identity.
        internal static string SharedIdentity(IEnumerable<string> monitors) {
            return String.Join("|",monitors.OrderBy(id=>id,StringComparer.OrdinalIgnoreCase));
        }
        private static string MonitorInterface(string name) {
            List<string> active=new List<string>();bool exhausted=false;
            for(uint index=0;index<32;index++){
                Native.DisplayDevice monitor=new Native.DisplayDevice();monitor.Size=(uint)Marshal.SizeOf(typeof(Native.DisplayDevice));
                if(!Native.EnumDisplayDevices(name,index,ref monitor,1)){exhausted=true;break;} // EDD_GET_DEVICE_INTERFACE_NAME; lpDevice is this monitor's GDI display name.
                if((monitor.StateFlags&1)==0)continue; // DISPLAY_DEVICE_ACTIVE, applied to monitor children, never the adapter.
                if(String.IsNullOrWhiteSpace(monitor.DeviceId))throw new InvalidOperationException("Monitor interface unavailable: "+name);
                active.Add(monitor.DeviceId);
            }
            if(!exhausted||active.Count==0)throw new InvalidOperationException("Monitor identity missing or ambiguous: "+name);
            return SharedIdentity(active);
        }
        internal static void ApplyCurrentPhysical(DisplayChoice display,Native.CurrentDisplayMode mode) {
            const uint required=0x00000020|0x00080000|0x00100000; // DM_POSITION | DM_PELSWIDTH | DM_PELSHEIGHT
            if((mode.Fields&required)!=required||mode.Width==0||mode.Height==0||mode.Width>8192||mode.Height>8192||(long)mode.X+mode.Width>Int32.MaxValue||(long)mode.Y+mode.Height>Int32.MaxValue)
                throw new InvalidOperationException("Current physical display mode unavailable or out of range: "+display.Name);
            display.X=mode.X;display.Y=mode.Y;display.Width=(int)mode.Width;display.Height=(int)mode.Height;
        }
        private static void ReadCurrentPhysical(DisplayChoice display) {
            Native.CurrentDisplayMode mode=new Native.CurrentDisplayMode();mode.Size=(ushort)Marshal.SizeOf(typeof(Native.CurrentDisplayMode));
            if(!Native.EnumDisplaySettingsEx(display.Name,0xffffffff,ref mode,0))throw new InvalidOperationException("Could not read the current physical display mode: "+display.Name);
            ApplyCurrentPhysical(display,mode);
        }
        internal static List<DisplayChoice> Read() {
            List<DisplayChoice> list = new List<DisplayChoice>();
            Native.MonitorCallback callback = delegate(IntPtr monitor, IntPtr hdc, ref Native.Rect rect, IntPtr data) {
                Native.MonitorInfo info = new Native.MonitorInfo(); info.Size=Marshal.SizeOf(typeof(Native.MonitorInfo));
                if (!Native.GetMonitorInfo(monitor, ref info)) return false;
                // Use GetMonitorInfo only for the GDI device name. Its rectangle may be DPI-virtualized.
                list.Add(new DisplayChoice { Name=info.Device }); return true;
            };
            if (!Native.EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, callback, IntPtr.Zero)) throw new InvalidOperationException("Could not enumerate the physical monitors");
            if (list.Count==0) throw new InvalidOperationException("No compatible monitor");
            foreach(DisplayChoice display in list){display.InterfaceId=MonitorInterface(display.Name);ReadCurrentPhysical(display);}
            return list;
        }
    }
    // Read-only window facts; pure selection is exercised without enumerating the desktop.
    internal sealed class GameWindow {
        internal uint Pid; internal bool Visible, Owned, ToolWindow; internal int Width, Height;
        internal bool IsGameWindow { get { return Pid != 0 && Visible && !Owned && !ToolWindow && Width > 0 && Height > 0; } }
    }
    internal static class GameChoices {
        internal static List<ProcessPin> Select(IEnumerable<ProcessPin> candidates, IEnumerable<GameWindow> windows, uint foregroundPid) {
            HashSet<uint> shown=new HashSet<uint>(windows.Where(w=>w.IsGameWindow).Select(w=>w.Pid));
            // fpsVR briefly has a visible top-level window before its SteamVR overlay starts.
            return candidates.Where(p=>shown.Contains(p.Pid) &&
                    !p.Image.EndsWith(@"\steamapps\common\fpsVR\fpsVR.exe",StringComparison.OrdinalIgnoreCase))
                .OrderByDescending(p=>p.Pid==foregroundPid)
                .ThenBy(p=>Path.GetFileName(p.Image),StringComparer.OrdinalIgnoreCase).ThenBy(p=>p.Pid).ToList();
        }
        internal static int SelectedIndex(IList<ProcessPin> games, ProcessPin previous) {
            if(previous!=null)for(int i=0;i<games.Count;i++)if(games[i].Same(previous))return i;
            return games.Count==0?-1:0;
        }
    }
    internal static class GameWindows {
        private delegate bool WindowCallback(IntPtr window,IntPtr data);
        [DllImport("user32.dll")] private static extern bool EnumWindows(WindowCallback callback,IntPtr data);
        [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window,out uint pid);
        [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr window,uint command);
        [DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")] private static extern IntPtr GetWindowLongPtr(IntPtr window,int index);
        [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr window,out Native.Rect rect);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        internal static List<GameWindow> Read(CancellationToken cancel,out uint foregroundPid) {
            List<GameWindow> windows=new List<GameWindow>();
            WindowCallback callback=delegate(IntPtr window,IntPtr data){
                if(cancel.IsCancellationRequested)return false;
                uint pid;Native.Rect client;
                if(GetWindowThreadProcessId(window,out pid)!=0 && IsWindowVisible(window) && GetClientRect(window,out client))
                    windows.Add(new GameWindow{Pid=pid,Visible=true,Owned=GetWindow(window,4)!=IntPtr.Zero,
                        ToolWindow=(GetWindowLongPtr(window,-20).ToInt64()&0x80)!=0,Width=client.Right-client.Left,Height=client.Bottom-client.Top});
                return true;
            };
            bool read=EnumWindows(callback,IntPtr.Zero);cancel.ThrowIfCancellationRequested();
            if(!read)throw new InvalidOperationException("Could not read the running game windows.");
            uint current=0;IntPtr foreground=GetForegroundWindow();if(foreground!=IntPtr.Zero)GetWindowThreadProcessId(foreground,out current);
            foregroundPid=current;return windows;
        }
    }
    internal sealed class Discovery {
        internal const string ClosedText="SteamVR was closed at the last check. Press the \"Refresh\" button to check again.";
        internal const string MissingText="SteamVR was not found on this PC. Install it from Steam, then press the \"Refresh\" button.";
        internal ProcessPin Server, Compositor; internal List<ProcessPin> Games=new List<ProcessPin>();
        // The window can still list physical displays before SteamVR starts.
        // Keep the failure visible and remove any game from a previous scan.
        // Starting a session always uses Read directly and requires a live pair.
        internal static Discovery ForList(Func<Discovery> read, out string problem) {
            problem=null;
            try { return read(); }
            catch(OperationCanceledException) { throw; }
            catch(Exception error) { problem=error.Message; return new Discovery(); }
        }
        internal static Discovery Read(CancellationToken cancel) {
            SteamSources sources=SteamLocation.Live();
            string steam=SteamLocation.Root(sources),steamVr=SteamLocation.SteamVr(steam,sources);
            string server=Path.Combine(steamVr,@"bin\win64\vrserver.exe");
            string compositor=Path.Combine(steamVr,@"bin\win64\vrcompositor.exe");
            List<string> common=new List<string>();
            foreach (string library in SteamLocation.Libraries(steam,sources)) common.Add(Path.Combine(library,@"steamapps\common"));
            Discovery result=new Discovery(); List<ProcessPin> servers=new List<ProcessPin>(), compositors=new List<ProcessPin>();
            Process[] processes=Process.GetProcesses();
            try {
                if (processes.Length>8192) throw new InvalidOperationException("Process inventory exceeded the limit");
                foreach (Process process in processes) {
                    cancel.ThrowIfCancellationRequested(); ProcessPin pin;
                    try { pin=ProcessPin.Read((uint)process.Id); } catch (InvalidOperationException) { continue; }
                    catch (ArgumentException) { continue; }   // a program running from a network folder has no drive letter
                    if (String.Equals(pin.Image,server,StringComparison.OrdinalIgnoreCase)) servers.Add(pin);
                    else if (String.Equals(pin.Image,compositor,StringComparison.OrdinalIgnoreCase)) compositors.Add(pin);
                    else if (common.Any(root => Protocol.Under(pin.Image,root)) && !Protocol.Under(pin.Image,steamVr)) result.Games.Add(pin);
                }
            } finally { foreach (Process process in processes) process.Dispose(); }
            if (servers.Count!=1 || compositors.Count!=1) throw new InvalidOperationException(servers.Count==0 && compositors.Count==0 ? (File.Exists(server) ? ClosedText : MissingText) : "SteamVR was not ready at the last check. Press the \"Refresh\" button once SteamVR is running.");
            result.Server=servers[0]; result.Compositor=compositors[0];
            uint foregroundPid;List<GameWindow> windows=GameWindows.Read(cancel,out foregroundPid);
            result.Games=GameChoices.Select(result.Games,windows,foregroundPid);return result;
        }
    }
    internal sealed class SessionEvents : IDisposable {
        internal readonly string Token=Guid.NewGuid().ToString("D");
        internal EventWaitHandle Heartbeat, Stop, Progress, Ready, Fullscreen, OemHeartbeat, OemProgress, OemReady;
        internal SessionEvents() {
            try { Heartbeat=Create("heartbeat",EventResetMode.AutoReset); Stop=Create("stop",EventResetMode.ManualReset); Progress=Create("progress",EventResetMode.AutoReset); Ready=Create("ready",EventResetMode.ManualReset); Fullscreen=Create("fullscreen",EventResetMode.AutoReset); OemHeartbeat=Create("oem.heartbeat",EventResetMode.AutoReset); OemProgress=Create("oem.progress",EventResetMode.AutoReset); OemReady=Create("oem.ready",EventResetMode.ManualReset); }
            catch { Dispose(); throw; }
        }
        private EventWaitHandle Create(string suffix, EventResetMode mode) {
            EventWaitHandleSecurity security=new EventWaitHandleSecurity(); security.SetAccessRuleProtection(true,false);
            SecurityIdentifier user=WindowsIdentity.GetCurrent().User;
            if (user==null) throw new InvalidOperationException("Windows identity unavailable");
            security.AddAccessRule(new EventWaitHandleAccessRule(user,EventWaitHandleRights.FullControl,AccessControlType.Allow));
            security.AddAccessRule(new EventWaitHandleAccessRule(new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null),EventWaitHandleRights.FullControl,AccessControlType.Allow));
            bool created;
#if NET
            EventWaitHandle handle=EventWaitHandleAcl.Create(false,mode,Protocol.EventName(Token,suffix),out created,security);
#else
            EventWaitHandle handle=new EventWaitHandle(false,mode,Protocol.EventName(Token,suffix),out created,security);
#endif
            if (!created) { handle.Dispose(); throw new InvalidOperationException("The session token already exists"); } return handle;
        }
        internal void Beat() { Heartbeat.Set(); OemHeartbeat.Set(); }
        internal void RequestStop() { Stop.Set(); }
        public void Dispose() { foreach (EventWaitHandle handle in new EventWaitHandle[] {Heartbeat,Stop,Progress,Ready,Fullscreen,OemHeartbeat,OemProgress,OemReady}) if(handle!=null) handle.Dispose(); }
    }
    internal sealed class FinalStatus { internal bool Clean, Passed, CleanupConfirmed; internal string Message; }
    internal sealed class RecoveryGate {
        internal bool Required { get; private set; }
        internal void Demand() { Required=true; }
        // Only after Take back said everything is back: this used to last until the Manager was restarted.
        internal void Clear() { Required=false; }
        internal bool CanStart(bool recoveryMarker,bool activeMarker) { return !Required&&!recoveryMarker&&!activeMarker; }
    }
    internal static class Protocol {
        internal static string LocalPath(string path) {
            if (String.IsNullOrWhiteSpace(path) || !Regex.IsMatch(path,@"^[A-Za-z]:\\") || path.StartsWith(@"\\",StringComparison.Ordinal) || path.IndexOfAny(new char[] {'\r','\n','\0'})>=0) throw new ArgumentException("An absolute local path is required");
            return Path.GetFullPath(path);
        }
        internal static bool Under(string file,string directory) { return LocalPath(file).StartsWith(LocalPath(directory).TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase); }
        internal static string Workspace(string executable) {
            DirectoryInfo cursor=new FileInfo(executable).Directory;
            for(int n=0;n<8 && cursor!=null;n++,cursor=cursor.Parent) if(File.Exists(Path.Combine(cursor.FullName,@"HeadsetLauncher\PFDMHeadset.exe")) && File.Exists(Path.Combine(cursor.FullName,"Open-HeadsetMirror.ps1"))) return cursor.FullName;
            throw new InvalidOperationException("This component must stay inside the PDFM Manager installation folder");
        }
        internal static string Hash(string path) { using (FileStream stream=File.OpenRead(path)) return Hash(stream); }
        internal static string Hash(Stream stream) { using (SHA256 sha=SHA256.Create()) { stream.Position=0; string value=BitConverter.ToString(sha.ComputeHash(stream)).Replace("-",""); stream.Position=0; return value; } }
        internal static string Quote(string argument) {
            if(argument==null || argument.IndexOf('\0')>=0) throw new ArgumentException("Invalid argument");
            StringBuilder result=new StringBuilder("\""); int slashes=0;
            foreach(char ch in argument) { if(ch=='\\') { slashes++; continue; } if(ch=='\"') { result.Append('\\',slashes*2+1); result.Append(ch); } else { result.Append('\\',slashes); result.Append(ch); } slashes=0; }
            result.Append('\\',slashes*2); result.Append('"'); return result.ToString();
        }
        internal static string EventName(string token,string suffix) {
            if(!Regex.IsMatch(token,@"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z") || !new string[] {"heartbeat","stop","progress","ready","fullscreen","oem.heartbeat","oem.progress","oem.ready"}.Contains(suffix)) throw new ArgumentException("Invalid event name");
            return @"Local\PFDM.PCVR."+token+"."+suffix;
        }
        internal static Dictionary<string,object> Json(string path,int maxBytes=65536) {
            FileInfo info=new FileInfo(path); if(!info.Exists || info.Length==0 || info.Length>maxBytes || maxBytes>1024*1024) throw new InvalidOperationException("Result missing or too large: "+path);
            Dictionary<string,object> value=ParseJson(File.ReadAllText(path),maxBytes);
            if(value==null) throw new InvalidOperationException("Invalid JSON result"); return value;
        }
        internal static Dictionary<string,object> ParseJson(string text,int maximum=65536) { JavaScriptSerializer serializer=new JavaScriptSerializer(); serializer.MaxJsonLength=maximum; Dictionary<string,object> value=serializer.DeserializeObject(text) as Dictionary<string,object>; if(value==null) throw new InvalidOperationException("Invalid JSON"); return value; }
        internal static bool ExactFalse(Dictionary<string,object> value,string key) { object item; return value.TryGetValue(key,out item) && item is bool && !(bool)item; }
        internal static bool Zero(Dictionary<string,object> value,string key) { object item; return value.TryGetValue(key,out item) && item is int && (int)item==0; }
        internal static FinalStatus EvaluateOem(int exit,Dictionary<string,object> supervisor,Dictionary<string,object> worker) {
            bool noWorker=True(supervisor,"no_worker_started") && worker==null,hasWorker=ExactFalse(supervisor,"no_worker_started") && worker!=null;
            bool passed=exit==0 && Zero(supervisor,"exit_code") && (noWorker || (hasWorker && Zero(worker,"exit_code")));
            bool cleanup=ExactFalse(supervisor,"forced_worker") && True(supervisor,"cleanup_confirmed") && (noWorker || (hasWorker && True(worker,"cleanup_confirmed")));
            object reason; supervisor.TryGetValue("reason",out reason);
            return new FinalStatus { Passed=passed, CleanupConfirmed=cleanup, Clean=passed&&cleanup, Message="Reason: "+Convert.ToString(reason,CultureInfo.InvariantCulture)+"; exit code "+exit+"." };
        }
        internal static bool True(Dictionary<string,object> value,string key) { object item; return value.TryGetValue(key,out item) && item is bool && (bool)item; }
        internal static bool PcCleanup(Dictionary<string,object> supervisor,Dictionary<string,object> worker) {
            object acquired,released;
            return True(supervisor,"cleanup_confirmed") && True(worker,"cleanup_confirmed") && ExactFalse(supervisor,"hard_timeout")
                && worker.TryGetValue("acquired_nonnull",out acquired) && acquired is int && (int)acquired>=0 && (int)acquired<=2
                && worker.TryGetValue("mirror_api_releases",out released) && released is int && (int)released==(int)acquired;
        }
        internal static string CompletionText(bool passed,bool pcCleanup,bool oemCleanup) {
            if(passed && pcCleanup && oemCleanup) return "DONE - mirroring finished; headset settings restored and resources released.";
            if(pcCleanup && oemCleanup) return "WARNING - mirroring interrupted; headset settings restored and resources released.";
            if(oemCleanup) return "WARNING - headset settings restored; could not confirm that all PC resources were released.";
            if(pcCleanup) return "WARNING - PC resources released; could not confirm that the headset settings were restored.";
            return "WARNING - could not confirm that the headset settings were restored or that all PC resources were released.";
        }
        internal static FinalStatus Evaluate(int exit,Dictionary<string,object> supervisor,Dictionary<string,object> worker) {
            bool passed=exit==0 && True(supervisor,"passed") && True(worker,"passed"),cleanup=PcCleanup(supervisor,worker);
            object reason; worker.TryGetValue("error",out reason); if(String.IsNullOrEmpty(Convert.ToString(reason,CultureInfo.InvariantCulture))) supervisor.TryGetValue("stop_reason",out reason);
            return new FinalStatus { Clean=passed&&cleanup, Passed=passed, CleanupConfirmed=cleanup, Message=passed&&cleanup?"PC session completed.":"Reason: "+Convert.ToString(reason,CultureInfo.InvariantCulture)+"; exit code "+exit+"." };
        }
        internal static void WriteNew(string path,string text) { using(FileStream stream=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.Read)) { byte[] bytes=new UTF8Encoding(false).GetBytes(text); stream.Write(bytes,0,bytes.Length); } }
        internal static string PinText(ProcessPin server,ProcessPin compositor,ProcessPin game,ulong captured) {
            if(server.Pid==compositor.Pid || server.Pid==game.Pid || compositor.Pid==game.Pid) throw new ArgumentException("The three processes must be distinct");
            StringBuilder text=new StringBuilder("captured_filetime="+captured+"\n");
            ProcessPin[] pins={server,compositor,game}; string[] names={"vrserver","vrcompositor","game"};
            for(int n=0;n<pins.Length;n++) { ProcessPin pin=pins[n]; if(pin.Pid==0 || pin.Creation==0 || LocalPath(pin.Image).IndexOfAny(new char[] {'\r','\n'})>=0) throw new ArgumentException("Invalid pin"); text.Append(names[n]+".pid="+pin.Pid+"\n"+names[n]+".creation_filetime="+pin.Creation+"\n"+names[n]+".image="+pin.Image+"\n"); } return text.ToString();
        }
        internal static List<string> Arguments(string pins,string output,DisplayChoice display,int fps,string view,bool fullscreen,string token,ProcessPin gui) {
            if(fps<30 || fps>90 || (view!="2D" && view!="3D")) throw new ArgumentException("Invalid image settings");
            EventName(token,"heartbeat");
            if(gui.Pid==0 || gui.Creation==0 || display.Width<=0 || display.Height<=0 || display.Width>8192 || display.Height>8192 || (long)display.X+display.Width>Int32.MaxValue || (long)display.Y+display.Height>Int32.MaxValue) throw new ArgumentException("Invalid identity or monitor");
            LocalPath(pins); LocalPath(output); LocalPath(gui.Image);
            List<string> args=new List<string> {"--supervise-realtime","--execute","--run-policy","session","--pins",pins,"--output",output,"--stop-file",Path.Combine(output,"stop.request"),"--display-bounds",display.Bounds,"--max-fps",fps.ToString(CultureInfo.InvariantCulture),"--view-mode",view,"--session-token",token,"--gui-pid",gui.Pid.ToString(CultureInfo.InvariantCulture),"--gui-creation",gui.Creation.ToString(CultureInfo.InvariantCulture),"--gui-image",gui.Image};
            if(fullscreen) args.Add("--fullscreen-borderless"); return args;
        }
    }
    internal sealed class ReferencePins : IDisposable {
        internal string Python, Sidecar; private readonly List<FileStream> streams=new List<FileStream>();
        private readonly Dictionary<string,string> known=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        internal void Add(string path,string expected) {
            path=Protocol.LocalPath(path); if(!Regex.IsMatch(expected??"",@"\A[0-9A-Fa-f]{64}\z")) throw new InvalidOperationException("Invalid hash reference");
            string previous; if(known.TryGetValue(path,out previous)) { if(!String.Equals(previous,expected,StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Contradictory hashes"); return; }
            FileStream stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);
            try { if(!String.Equals(Protocol.Hash(stream),expected,StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("A program file is not the one this installation was set up with: "+Path.GetFileName(path)+"."); streams.Add(stream); known.Add(path,expected); } catch { stream.Dispose(); throw; }
        }
        private string Item(Dictionary<string,object> value,string name) {
            object item; Dictionary<string,object> entry; if(!value.TryGetValue(name,out item) || (entry=item as Dictionary<string,object>)==null) throw new InvalidOperationException("Incomplete OEM reference: "+name);
            string path=Convert.ToString(entry["path"],CultureInfo.InvariantCulture); Add(path,Convert.ToString(entry["sha256"],CultureInfo.InvariantCulture)); return Protocol.LocalPath(path);
        }
        internal static ReferencePins Open(string candidate,string workspace,string native) {
            ReferencePins result=new ReferencePins();
            try {
                Dictionary<string,object> reference=Protocol.Json(Path.Combine(candidate,"oem-reference.json"));
                result.Python=result.Item(reference,"python"); result.Sidecar=result.Item(reference,"sidecar");
                if(!String.Equals(result.Sidecar,Path.Combine(candidate,"oem-sidecar.py"),StringComparison.OrdinalIgnoreCase) || !String.Equals(Path.GetFileName(result.Python),"python.exe",StringComparison.OrdinalIgnoreCase)) throw new InvalidOperationException("Unexpected OEM paths");
                object raw; object[] files; if(!reference.TryGetValue("files",out raw) || (files=raw as object[])==null || files.Length==0 || files.Length>64) throw new InvalidOperationException("Invalid OEM dependency list");
                foreach(object file in files) { Dictionary<string,object> entry=file as Dictionary<string,object>; if(entry==null) throw new InvalidOperationException("Invalid OEM dependency"); result.Add(Convert.ToString(entry["path"],CultureInfo.InvariantCulture),Convert.ToString(entry["sha256"],CultureInfo.InvariantCulture)); }
                foreach(string required in new string[] { Path.Combine(candidate,"ConsoleBroker.exe"),Path.Combine(candidate,"ResolveEndpoint.ps1"),Path.Combine(workspace,@".tools\HeadsetTransport.ps1"),Path.Combine(workspace,@".tools\android\platform-tools\adb.exe") }) if(!result.known.ContainsKey(required)) throw new InvalidOperationException("Required dependency not pinned: "+required);
                Dictionary<string,object> pc=Protocol.Json(Path.Combine(candidate,"backend-reference.json")); result.Add(native,Convert.ToString(pc["sha256"],CultureInfo.InvariantCulture));
                return result;
            } catch { result.Dispose(); throw; }
        }
        public void Dispose() { foreach(FileStream stream in streams) stream.Dispose(); streams.Clear(); }
    }
}
