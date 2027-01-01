using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace PFDMHeadset {
    // Windows shutting down, or the person logging off,
    // with a session, PC VR connection, extreme saving, Wi-Fi hold or Steam Link guard running.
    // The active work is stopped cleanly at once (OnFormClosing does that), and Windows is told why it must wait, so the
    // "this app is preventing shutdown" screen says something. If the person chooses Shut down anyway before the headset
    // is put back, WM_ENDSESSION finds it still running and the log says so; the headset then relies on its own
    // keep-awake lease (~15 s) and on Take back headset control at the next start.
    // Not verified in a real Windows shutdown: (1) when the Manager is hidden in the notification area (HideToTray
    // calls Hide()), whether Windows displays ShutdownBlockReasonCreate for that hidden main window Handle; (2) the
    // child python.exe helpers (steamlink.py, unified_mouse.py, owner.py) install no CTRL_SHUTDOWN_EVENT /
    // CTRL_LOGOFF_EVENT handler, so whether Windows ends them before their finally blocks run is not yet verified.
    internal sealed class ShutdownGuard {
        internal const int QueryEndSession = 0x0011, EndSession = 0x0016;
        internal const string Reason = "Putting the headset back as it was. This can take up to a minute.";

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool ShutdownBlockReasonCreate(IntPtr hwnd, string reason);
        [DllImport("user32.dll", SetLastError = true)] static extern bool ShutdownBlockReasonDestroy(IntPtr hwnd);

        readonly Func<IntPtr, string, bool> create;
        readonly Func<IntPtr, bool> destroy;
        IntPtr handle;
        DateTime began;
        bool blocked;

        internal ShutdownGuard() : this(ShutdownBlockReasonCreate, ShutdownBlockReasonDestroy) { }
        internal ShutdownGuard(Func<IntPtr, string, bool> create, Func<IntPtr, bool> destroy) { this.create = create; this.destroy = destroy; }

        internal bool Waiting { get { return blocked; } }

        // Something is running that has to be put back: a control or mirror session, the PC VR window, extreme saving's limits,
        // the Wi-Fi hold, the Steam Link guard, or a live PC VR connection started outside the PC VR window.
        internal static bool Needed(bool session, bool pcvrWindow, bool extremeSaving, bool wifiHold, bool steamLinkGuard, bool externalPcvr)
        {
            return session || pcvrWindow || extremeSaving || wifiHold || steamLinkGuard || externalPcvr;
        }

        // A Steam Link or Virtual Desktop connection started outside the PC VR window holds headset-reserva.json
        // with its connection note and live backend/owner process. Stale or non-PC VR reservations return false.
        internal static bool ExternalPcvrActive(string stateFolder)
        {
            if (String.IsNullOrEmpty(stateFolder)) return false;
            try
            {
                string lockFile = Path.Combine(stateFolder, "headset-reserva.json");
                if (!File.Exists(lockFile)) return false;
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                Dictionary<string, object> data = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(lockFile, Encoding.UTF8));
                if (data == null) return false;
                object projObj, sidObj, noteObj;
                if (!data.TryGetValue("projeto", out projObj) || !"PDFM_MANAGER".Equals(projObj)) return false;
                if (!data.TryGetValue("sessao", out sidObj) || !(sidObj is string)) return false;
                string sid = (string)sidObj;
                if (!Regex.IsMatch(sid, @"\Astandalone-[0-9a-f]{32}\z")) return false;
                if (!data.TryGetValue("o_que_vai_mudar", out noteObj) || !(noteObj is string)) return false;
                string note = (string)noteObj;
                if (!note.StartsWith("Steam Link connection:", StringComparison.OrdinalIgnoreCase)
                    && !note.StartsWith("Virtual Desktop connection:", StringComparison.OrdinalIgnoreCase))
                    return false;
                long pidLong, createdTicks;
                if (LauncherForm.TryGetInt64(data, "pid", out pidLong) && LauncherForm.TryGetInt64(data, "created_ticks", out createdTicks)
                    && pidLong > 0 && pidLong <= int.MaxValue && createdTicks > 0
                    && LauncherForm.IsProcessInstanceAlive((int)pidLong, createdTicks))
                    return true;
                string ownerReady = Path.Combine(stateFolder, sid, "owner", "ready.json");
                if (File.Exists(ownerReady))
                {
                    Dictionary<string, object> ownerData = serializer.Deserialize<Dictionary<string, object>>(File.ReadAllText(ownerReady, Encoding.UTF8));
                    long ownerPid, ownerCreated;
                    if (LauncherForm.TryGetInt64(ownerData, "owner_pid", out ownerPid) && LauncherForm.TryGetInt64(ownerData, "owner_created_ticks", out ownerCreated)
                        && ownerPid > 0 && ownerPid <= int.MaxValue && ownerCreated > 0
                        && LauncherForm.IsProcessInstanceAlive((int)ownerPid, ownerCreated))
                        return true;
                }
                return false;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (ArgumentException) { return false; }
            catch (InvalidOperationException) { return false; }
        }

        // Called while Windows asks whether it may shut down. Returns the log line to write, or null when nothing is waiting.
        internal string Begin(IntPtr window, bool needed, DateTime now) {
            if (!needed || blocked) return null;
            began = now;
            handle = window;
            try { blocked = create(window, Reason); } catch (Exception) { blocked = false; }
            return "Windows is shutting down: stopping the session first" + (blocked ? "." : " (Windows could not be told to wait).");
        }

        // Windows ended its shutdown question: wParam true means the session is really ending now, false means it was cancelled.
        // Returns the log line to write, or null.
        internal string Ended(bool ending, bool stillRunning, DateTime now) {
            if (!blocked) return null;
            if (!ending) { Release(); return "Windows cancelled the shutdown; the session is stopping anyway."; }
            if (!stillRunning) return null;
            return "Windows ended the session after " + Math.Round((now - began).TotalSeconds) + " seconds, before the headset was put back. " +
                "The headset puts its tracking back by itself within about 15 seconds; at the next start use the \"Take back headset control\" button for the rest.";
        }

        internal void Release() {
            if (!blocked) return;
            blocked = false;
            try { destroy(handle); } catch (Exception) { }
        }
    }
}
