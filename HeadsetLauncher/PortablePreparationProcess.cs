using System;
using System.ComponentModel;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;

namespace PFDMHeadset {
    // Created atomically in its own non-inherited Job. Setup starts no ADB server;
    // its Python/Java checks remain in this Job and end on Cancel or parent exit.
    internal sealed class PortablePreparationProcess : IDisposable {
        IntPtr job, process;
        AnonymousPipeServerStream output;
        internal int Id { get; private set; }
        internal StreamReader Reader { get; private set; }
        internal PortablePreparationProcess(string executable, string[] arguments, string directory) {
            IntPtr attributes=IntPtr.Zero, handles=IntPtr.Zero, jobs=IntPtr.Zero, input=IntPtr.Zero;
            bool initialized=false;
            try {
                job=Check(CreateJobObjectW(IntPtr.Zero,null));
                var limits=new ExtendedLimits();limits.Basic.Flags=0x2000; // KILL_ON_JOB_CLOSE; no breakaway.
                int length=Marshal.SizeOf(typeof(ExtendedLimits));IntPtr data=Marshal.AllocHGlobal(length);
                try {Marshal.StructureToPtr(limits,data,false);Check(SetInformationJobObject(job,9,data,(uint)length));}
                finally {Marshal.FreeHGlobal(data);}
                output=new AnonymousPipeServerStream(PipeDirection.In,HandleInheritability.Inheritable);
                var security=new SecurityAttributes {Length=Marshal.SizeOf(typeof(SecurityAttributes)),Inherit=1};
                input=CreateFileW("NUL",0x80000000,3,ref security,3,0,IntPtr.Zero);
                if(input==new IntPtr(-1))throw new Win32Exception(Marshal.GetLastWin32Error());
                UIntPtr size=UIntPtr.Zero;InitializeProcThreadAttributeList(IntPtr.Zero,2,0,ref size);
                attributes=Marshal.AllocHGlobal(checked((int)size.ToUInt64()));
                Check(InitializeProcThreadAttributeList(attributes,2,0,ref size));initialized=true;
                handles=Marshal.AllocHGlobal(IntPtr.Size*2);Marshal.WriteIntPtr(handles,input);Marshal.WriteIntPtr(handles,IntPtr.Size,output.ClientSafePipeHandle.DangerousGetHandle());
                jobs=Marshal.AllocHGlobal(IntPtr.Size);Marshal.WriteIntPtr(jobs,job);
                Check(UpdateProcThreadAttribute(attributes,0,new UIntPtr(0x20002),handles,new UIntPtr((uint)(IntPtr.Size*2)),IntPtr.Zero,IntPtr.Zero));
                Check(UpdateProcThreadAttribute(attributes,0,new UIntPtr(0x2000d),jobs,new UIntPtr((uint)IntPtr.Size),IntPtr.Zero,IntPtr.Zero));
                var startup=new StartupEx();startup.Startup.Size=(uint)Marshal.SizeOf(typeof(StartupEx));startup.Startup.Flags=0x101;
                startup.Startup.Input=input;startup.Startup.Output=startup.Startup.Error=output.ClientSafePipeHandle.DangerousGetHandle();startup.Attributes=attributes;
                var command=new StringBuilder(Quote(executable));foreach(string argument in arguments)command.Append(" ").Append(Quote(argument));
                ProcessInfo info;
                Check(CreateProcessW(executable,command,IntPtr.Zero,IntPtr.Zero,true,0x08080000,IntPtr.Zero,directory,ref startup,out info));
                process=info.Process;Id=(int)info.Pid;CloseHandle(info.Thread);
                output.DisposeLocalCopyOfClientHandle();
                Reader=new StreamReader(output,new UTF8Encoding(false,false));
            } catch {Dispose();throw;}
            finally {
                if(initialized)DeleteProcThreadAttributeList(attributes);
                if(attributes!=IntPtr.Zero)Marshal.FreeHGlobal(attributes);
                if(handles!=IntPtr.Zero)Marshal.FreeHGlobal(handles);
                if(jobs!=IntPtr.Zero)Marshal.FreeHGlobal(jobs);
                if(input!=IntPtr.Zero&&input!=new IntPtr(-1))CloseHandle(input);
            }
        }
        internal int Wait() {
            if(WaitForSingleObject(process,0xffffffff)!=0)throw new Win32Exception(Marshal.GetLastWin32Error());
            uint code;Check(GetExitCodeProcess(process,out code));return unchecked((int)code);
        }
        internal void Cancel() {if(job!=IntPtr.Zero){CloseHandle(job);job=IntPtr.Zero;}}
        public void Dispose() {
            Cancel();if(Reader!=null){Reader.Dispose();Reader=null;output=null;}
            if(output!=null){output.Dispose();output=null;}
            if(process!=IntPtr.Zero){CloseHandle(process);process=IntPtr.Zero;}
        }
        internal static string Quote(string value) {
            var result=new StringBuilder("\"");int slashes=0;
            foreach(char c in value) {
                if(c=='\\'){slashes++;continue;}
                if(c=='\"'){result.Append('\\',slashes*2+1).Append(c);slashes=0;continue;}
                result.Append('\\',slashes).Append(c);slashes=0;
            }
            return result.Append('\\',slashes*2).Append('"').ToString();
        }
        static IntPtr Check(IntPtr handle) {if(handle==IntPtr.Zero)throw new Win32Exception(Marshal.GetLastWin32Error());return handle;}
        static void Check(bool success) {if(!success)throw new Win32Exception(Marshal.GetLastWin32Error());}
        [StructLayout(LayoutKind.Sequential)]struct SecurityAttributes {internal int Length;internal IntPtr Descriptor;internal int Inherit;}
        [StructLayout(LayoutKind.Sequential)]struct BasicLimits {internal long ProcessTime,JobTime;internal uint Flags;internal UIntPtr Minimum,Maximum;internal uint Active;internal UIntPtr Affinity;internal uint Priority,Scheduling;}
        [StructLayout(LayoutKind.Sequential)]struct IoCounters {internal ulong ReadOps,WriteOps,OtherOps,ReadBytes,WriteBytes,OtherBytes;}
        [StructLayout(LayoutKind.Sequential)]struct ExtendedLimits {internal BasicLimits Basic;internal IoCounters Io;internal UIntPtr ProcessMemory,JobMemory,PeakProcess,PeakJob;}
        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]struct StartupInfo {internal uint Size;internal string Reserved,Desktop,Title;internal uint X,Y,Width,Height,CharsX,CharsY,Fill,Flags;internal ushort Show,ReservedBytes;internal IntPtr ReservedData,Input,Output,Error;}
        [StructLayout(LayoutKind.Sequential)]struct StartupEx {internal StartupInfo Startup;internal IntPtr Attributes;}
        [StructLayout(LayoutKind.Sequential)]struct ProcessInfo {internal IntPtr Process,Thread;internal uint Pid,Tid;}
        [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]static extern IntPtr CreateJobObjectW(IntPtr security,string name);
        [DllImport("kernel32",SetLastError=true)]static extern bool SetInformationJobObject(IntPtr job,int kind,IntPtr data,uint length);
        [DllImport("kernel32",SetLastError=true)]static extern bool InitializeProcThreadAttributeList(IntPtr list,int count,int flags,ref UIntPtr size);
        [DllImport("kernel32",SetLastError=true)]static extern bool UpdateProcThreadAttribute(IntPtr list,uint flags,UIntPtr attribute,IntPtr value,UIntPtr length,IntPtr previous,IntPtr returned);
        [DllImport("kernel32")]static extern void DeleteProcThreadAttributeList(IntPtr list);
        [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]static extern IntPtr CreateFileW(string name,uint access,uint share,ref SecurityAttributes security,uint disposition,uint flags,IntPtr template);
        [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]static extern bool CreateProcessW(string application,StringBuilder command,IntPtr processSecurity,IntPtr threadSecurity,bool inherit,uint flags,IntPtr environment,string directory,ref StartupEx startup,out ProcessInfo result);
        [DllImport("kernel32",SetLastError=true)]static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
        [DllImport("kernel32",SetLastError=true)]static extern bool GetExitCodeProcess(IntPtr process,out uint code);
        [DllImport("kernel32",SetLastError=true)]static extern bool CloseHandle(IntPtr handle);
    }
}
