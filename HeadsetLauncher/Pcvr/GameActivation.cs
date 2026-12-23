using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Pfdm.PcvrCandidate {
    // Construct the real adapter only from an explicit Start action. Pure fixtures inject their own adapter.
    internal interface IGameActivationApi : IDisposable {
        uint OwnProcessId { get; }
        bool Matches(ProcessPin expected);
        IEnumerable<IntPtr> TopLevelWindows();
        uint WindowProcessId(IntPtr window);
        bool VisibleAndNotMinimized(IntPtr window);
        IntPtr ForegroundWindow();
        bool SetForeground(IntPtr window);
        void ReadbackPause();
    }

    internal sealed class GameActivation : IDisposable {
        private const string Advice = "Activate the game window and try again.";
        private readonly ProcessPin expected;
        private readonly IGameActivationApi api;
        private bool disposed, attempted;
        internal int ForegroundCalls { get; private set; }
        internal bool? ForegroundCallReturned { get; private set; }

        internal GameActivation(ProcessPin pin, IGameActivationApi adapter) {
            if (pin == null || pin.Pid == 0 || pin.Creation == 0 || String.IsNullOrWhiteSpace(pin.Image)) throw new ArgumentException("Incomplete game pin");
            if (adapter == null) throw new ArgumentNullException("adapter");
            expected = new ProcessPin { Pid = pin.Pid, Creation = pin.Creation, Image = Protocol.LocalPath(pin.Image) };
            api = adapter;
        }

        internal static GameActivation Open(ProcessPin pin) {
            if (pin == null || pin.Pid == 0 || pin.Creation == 0 || String.IsNullOrWhiteSpace(pin.Image)) throw new ArgumentException("Incomplete game pin");
            ProcessPin frozen = new ProcessPin { Pid = pin.Pid, Creation = pin.Creation, Image = Protocol.LocalPath(pin.Image) };
            RealApi adapter = new RealApi(frozen);
            try { return new GameActivation(frozen, adapter); } catch { adapter.Dispose(); throw; }
        }

        internal bool VerifyForeground(out string error) {
            try {
                if (disposed || expected.Pid == api.OwnProcessId || !api.Matches(expected)) { error = "The selected process ended or changed. " + Advice; return false; }
                IntPtr foreground = api.ForegroundWindow();
                if (foreground == IntPtr.Zero || api.WindowProcessId(foreground) != expected.Pid || !api.VisibleAndNotMinimized(foreground) || api.ForegroundWindow() != foreground || !api.Matches(expected)) {
                    error = "The selected game window is not in the foreground. " + Advice; return false;
                }
                error = null; return true;
            } catch (Exception failure) { error = "Could not confirm game focus: " + failure.Message + ". " + Advice; return false; }
        }

        internal bool TryActivate(out string error) {
            try {
                if (disposed || attempted) { error = "Activation for this session was already attempted or has ended. " + Advice; return false; }
                attempted = true;
                if (expected.Pid == api.OwnProcessId || !api.Matches(expected)) { error = "The selected process ended or changed. " + Advice; return false; }
                if (VerifyForeground(out error)) return true;
                HashSet<IntPtr> candidates = new HashSet<IntPtr>();
                int inspected = 0;
                foreach (IntPtr window in api.TopLevelWindows()) {
                    if (++inspected > 4096) throw new InvalidOperationException("Window inventory exceeded the limit");
                    if (window != IntPtr.Zero && api.WindowProcessId(window) == expected.Pid && api.VisibleAndNotMinimized(window)) candidates.Add(window);
                }
                if (candidates.Count != 1) { error = "The selected game does not have exactly one visible window. " + Advice; return false; }
                IntPtr target = IntPtr.Zero; foreach (IntPtr window in candidates) target = window;
                // A process HANDLE pins the process generation, not the lifetime of a foreign HWND.
                // Recheck ownership immediately; Win32 does not provide an atomic HWND pin+activation operation.
                if (!api.Matches(expected) || api.WindowProcessId(target) != expected.Pid || !api.VisibleAndNotMinimized(target)) {
                    error = "The selected window or process changed before activation. " + Advice; return false;
                }
                ForegroundCalls = 1;
                ForegroundCallReturned = api.SetForeground(target); // At most one directed request; never retries the setter.
                for (int observation = 0; observation <= 8; observation++) {
                    if (!api.Matches(expected) || api.WindowProcessId(target) != expected.Pid) { error = "The selected window or process ended during activation. " + Advice; return false; }
                    if (VerifyForeground(out error)) return true;
                    if (observation < 8) api.ReadbackPause(); // Getter-only settling, at most200ms with the real adapter.
                }
                error = "Windows did not confirm activation of the game window. " + Advice; return false;
            } catch (Exception failure) { error = "Could not activate the selected game: " + failure.Message + ". " + Advice; return false; }
        }

        public void Dispose() { if (!disposed) { disposed = true; api.Dispose(); } }

        private sealed class RealApi : IGameActivationApi {
            private readonly KernelHandle process;
            private readonly uint own, pid;
            private bool closed;
            internal RealApi(ProcessPin pin) {
                own = unchecked((uint)Process.GetCurrentProcess().Id);
                pid = pin.Pid;
                if (pin.Pid == own) throw new InvalidOperationException("The launcher window cannot be selected as the game");
                process = Native.OpenProcess(0x00101000, false, pin.Pid); // QUERY_LIMITED_INFORMATION | SYNCHRONIZE only.
                try { if (process.IsInvalid || !Matches(pin)) throw new InvalidOperationException("The game pin no longer matches the current process. " + Advice); }
                catch { process.Dispose(); throw; }
            }
            public uint OwnProcessId { get { return own; } }
            public bool Matches(ProcessPin pin) {
                if (closed || pin.Pid != pid || process.IsInvalid || ActivationNative.WaitForSingleObject(process, 0) != 258) return false;
                long created, exited, kernel, user;
                if (!Native.GetProcessTimes(process, out created, out exited, out kernel, out user) || unchecked((ulong)created) != pin.Creation) return false;
                StringBuilder image = new StringBuilder(32768); uint size = (uint)image.Capacity;
                return Native.QueryFullProcessImageName(process, 0, image, ref size)
                    && String.Equals(Protocol.LocalPath(image.ToString()), pin.Image, StringComparison.OrdinalIgnoreCase)
                    && ActivationNative.WaitForSingleObject(process, 0) == 258;
            }
            public IEnumerable<IntPtr> TopLevelWindows() {
                List<IntPtr> windows = new List<IntPtr>();
                ActivationNative.WindowCallback callback = delegate(IntPtr window, IntPtr data) { if (windows.Count >= 4096) return false; windows.Add(window); return true; };
                if (!ActivationNative.EnumWindows(callback, IntPtr.Zero)) throw new InvalidOperationException("Could not enumerate the windows");
                return windows;
            }
            public uint WindowProcessId(IntPtr window) { uint pid = 0; return ActivationNative.GetWindowThreadProcessId(window, out pid) == 0 ? 0 : pid; }
            public bool VisibleAndNotMinimized(IntPtr window) { return ActivationNative.IsWindowVisible(window) && !ActivationNative.IsIconic(window); }
            public IntPtr ForegroundWindow() { return ActivationNative.GetForegroundWindow(); }
            public bool SetForeground(IntPtr window) { return ActivationNative.SetForegroundWindow(window); }
            public void ReadbackPause() { Thread.Sleep(25); }
            public void Dispose() { if (!closed) { closed = true; process.Dispose(); } }
        }

        private static class ActivationNative {
            internal delegate bool WindowCallback(IntPtr window, IntPtr data);
            [DllImport("kernel32.dll", SetLastError = true)] internal static extern uint WaitForSingleObject(KernelHandle handle, uint milliseconds);
            [DllImport("user32.dll", SetLastError = true)] [return: MarshalAs(UnmanagedType.Bool)] internal static extern bool EnumWindows(WindowCallback callback, IntPtr data);
            [DllImport("user32.dll", SetLastError = true)] internal static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] internal static extern bool IsWindowVisible(IntPtr window);
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] internal static extern bool IsIconic(IntPtr window);
            [DllImport("user32.dll")] internal static extern IntPtr GetForegroundWindow();
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] internal static extern bool SetForegroundWindow(IntPtr window);
        }
    }
}
