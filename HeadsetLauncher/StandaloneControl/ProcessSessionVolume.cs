using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace Pfdm.AudioComparison {
    public sealed class SessionState {
        public int ProcessId;
        public string EndpointId, InstanceId;
        public float Volume;
        public bool Muted;
    }

    // No static initializer creates COM/audio objects.
    public static class ProcessSessionVolume {
        static readonly Guid Context = new Guid("a86c47f0-55bc-4475-b802-dff525f46cd7");
        [DllImport("ole32.dll")] static extern int CoInitializeEx(IntPtr reserved, uint flags);
        [DllImport("ole32.dll")] static extern void CoUninitialize();
        static void Check(int hr) { Marshal.ThrowExceptionForHR(hr); }
        static void Release(object value) { if (value != null && Marshal.IsComObject(value)) Marshal.ReleaseComObject(value); }

        internal static void ValidateLevel(float? value) {
            if (value.HasValue && (float.IsNaN(value.Value) || float.IsInfinity(value.Value) || value < 0 || value > 1))
                throw new ArgumentOutOfRangeException("value", "Core Audio session volume is 0..1, not PCM gain up to 200%.");
        }
        internal static bool Select(int processHr, uint actualPid, int wantedPid, string actualInstance, string wantedInstance) {
            // AUDCLNT_S_NO_SINGLE_PROCESS is positive; S_OK, not merely SUCCEEDED, is required.
            return processHr == 0 && actualPid == (uint)wantedPid &&
                (wantedInstance == null || String.Equals(actualInstance, wantedInstance, StringComparison.Ordinal));
        }
        public static SessionState[] Read(int processId, string endpointId) {
            return Visit(processId, endpointId, null, null, null);
        }
        public static SessionState[] Set(SessionState expected, float? volume, bool? mute) {
            if (expected == null || String.IsNullOrEmpty(expected.InstanceId)) throw new ArgumentException("Read and select an exact session first.");
            return Visit(expected.ProcessId, expected.EndpointId, expected.InstanceId, volume, mute);
        }

        static SessionState[] Visit(int pid, string endpointId, string instanceId, float? level, bool? mute) {
            if (pid <= 0) throw new ArgumentOutOfRangeException("pid");
            ValidateLevel(level);
            // Explicit call only, on an MTA worker. S_OK and S_FALSE both require matching CoUninitialize.
            Check(CoInitializeEx(IntPtr.Zero, 0));
            object enumeratorObject = null, managerObject = null;
            IMMDevice device = null;
            IAudioSessionEnumerator sessions = null;
            try {
                enumeratorObject = new MMDeviceEnumerator();
                IMMDeviceEnumerator enumerator = (IMMDeviceEnumerator)enumeratorObject;
                if (String.IsNullOrEmpty(endpointId)) Check(enumerator.GetDefaultAudioEndpoint(0, 0, out device));
                else Check(enumerator.GetDevice(endpointId, out device));
                string actualEndpoint; Check(device.GetId(out actualEndpoint));
                Guid iid = typeof(IAudioSessionManager2).GUID;
                Check(device.Activate(ref iid, 23, IntPtr.Zero, out managerObject));
                Check(((IAudioSessionManager2)managerObject).GetSessionEnumerator(out sessions));
                int count; Check(sessions.GetCount(out count));
                List<SessionState> result = new List<SessionState>();
                for (int index = 0; index < count; ++index) {
                    IAudioSessionControl control = null;
                    try {
                        Check(sessions.GetSession(index, out control));
                        // Both casts are QueryInterface on the same RCW. Release that RCW once below.
                        IAudioSessionControl2 control2 = (IAudioSessionControl2)control;
                        uint actualPid; int hr = control2.GetProcessId(out actualPid);
                        if (hr < 0) Check(hr);
                        if (!Select(hr, actualPid, pid, null, null)) continue;
                        string actualInstance; Check(control2.GetSessionInstanceIdentifier(out actualInstance));
                        if (!Select(hr, actualPid, pid, actualInstance, instanceId)) continue;
                        ISimpleAudioVolume volume = (ISimpleAudioVolume)control;
                        Guid context = Context;
                        if (level.HasValue) Check(volume.SetMasterVolume(level.Value, ref context));
                        if (mute.HasValue) Check(volume.SetMute(mute.Value, ref context));
                        float observed; bool muted;
                        Check(volume.GetMasterVolume(out observed)); Check(volume.GetMute(out muted));
                        result.Add(new SessionState { ProcessId = pid, EndpointId = actualEndpoint,
                            InstanceId = actualInstance, Volume = observed, Muted = muted });
                    } finally { Release(control); }
                }
                return result.ToArray(); // Empty means not found; no retry, no fallback to another PID/session.
            } finally {
                Release(sessions); Release(managerObject); Release(device); Release(enumeratorObject);
                CoUninitialize();
            }
        }

        // Exact SDK vtable prefixes through the last used method; unused trailing slots are omitted.
        [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMMDeviceEnumerator {
            [PreserveSig] int EnumAudioEndpoints(int flow, uint mask, out IntPtr collection);
            [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice device);
            [PreserveSig] int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice device);
        }
        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IMMDevice {
            [PreserveSig] int Activate(ref Guid iid, uint context, IntPtr parameters, [MarshalAs(UnmanagedType.IUnknown)] out object value);
            [PreserveSig] int OpenPropertyStore(uint access, out IntPtr store);
            [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
        }
        [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioSessionManager2 {
            [PreserveSig] int GetAudioSessionControl(IntPtr guid, uint flags, out IntPtr control);
            [PreserveSig] int GetSimpleAudioVolume(IntPtr guid, uint flags, out IntPtr volume);
            [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
        }
        [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioSessionEnumerator {
            [PreserveSig] int GetCount(out int count);
            [PreserveSig] int GetSession(int index, out IAudioSessionControl control);
        }
        [ComImport, Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioSessionControl {
            [PreserveSig] int GetState(out int state);
            [PreserveSig] int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            [PreserveSig] int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string name, ref Guid context);
            [PreserveSig] int GetIconPath([MarshalAs(UnmanagedType.LPWStr)] out string name);
            [PreserveSig] int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string name, ref Guid context);
            [PreserveSig] int GetGroupingParam(out Guid grouping);
            [PreserveSig] int SetGroupingParam(ref Guid grouping, ref Guid context);
            [PreserveSig] int RegisterAudioSessionNotification(IntPtr callback);
            [PreserveSig] int UnregisterAudioSessionNotification(IntPtr callback);
        }
        [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioSessionControl2 {
            [PreserveSig] int GetState(out int state);
            [PreserveSig] int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            [PreserveSig] int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string name, ref Guid context);
            [PreserveSig] int GetIconPath([MarshalAs(UnmanagedType.LPWStr)] out string name);
            [PreserveSig] int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string name, ref Guid context);
            [PreserveSig] int GetGroupingParam(out Guid grouping);
            [PreserveSig] int SetGroupingParam(ref Guid grouping, ref Guid context);
            [PreserveSig] int RegisterAudioSessionNotification(IntPtr callback);
            [PreserveSig] int UnregisterAudioSessionNotification(IntPtr callback);
            [PreserveSig] int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
            [PreserveSig] int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
            [PreserveSig] int GetProcessId(out uint pid);
        }
        [ComImport, Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface ISimpleAudioVolume {
            [PreserveSig] int SetMasterVolume(float level, ref Guid context);
            [PreserveSig] int GetMasterVolume(out float level);
            [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid context);
            [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
        }
    }
}
