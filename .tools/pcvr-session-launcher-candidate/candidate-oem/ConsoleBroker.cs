using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

// Start ONLY with CREATE_NEW_CONSOLE and STARTF_USESHOWWINDOW/SW_HIDE.
// Never AttachConsole, send a broadcast signal, use a Job, or terminate a foreign PID.
class ConsoleBroker {
    const uint Sync=0x100000, Query=0x1000, NewGroup=0x200, UnicodeEnv=0x400;
    const uint WaitObject=0, WaitTimeout=258, Invalid=0xffffffff;
    static IntPtr Bad=new IntPtr(-1);
    [StructLayout(LayoutKind.Sequential)] struct FT { public uint low,high; }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct SI {
        public uint cb; public string reserved,desktop,title;
        public uint x,y,xSize,ySize,xCount,yCount,fill,flags;
        public ushort show,reserved2; public IntPtr reservedPtr,stdin,stdout,stderr;
    }
    [StructLayout(LayoutKind.Sequential)] struct PI { public IntPtr process,thread; public uint pid,tid; }
    [StructLayout(LayoutKind.Sequential)] struct SA { public int size;public IntPtr descriptor;public int inherit; }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct PE {
        public uint size,usage,pid; public UIntPtr heap; public uint module,threads,parent;
        public int priority; public uint flags; [MarshalAs(UnmanagedType.ByValTStr,SizeConst=260)] public string name;
    }
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint GetConsoleProcessList([Out] uint[] ids,uint n);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GenerateConsoleCtrlEvent(uint type,uint group);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetProcessTimes(IntPtr h,out FT c,out FT e,out FT k,out FT u);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool QueryFullProcessImageName(IntPtr h,uint flags,StringBuilder text,ref uint length);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr OpenEvent(uint access,bool inherit,string name);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr h,uint ms);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr h,out uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateProcess(IntPtr h,uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr CreateToolhelp32Snapshot(uint flags,uint pid);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool Process32First(IntPtr h,ref PE value);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool Process32Next(IntPtr h,ref PE value);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern IntPtr CreateFile(string path,uint access,uint share,ref SA sa,uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcess(string app,StringBuilder command,IntPtr processSa,IntPtr threadSa,bool inherit,uint flags,IntPtr env,string cwd,ref SI si,out PI pi);

    static string Quote(string value) {
        var b=new StringBuilder("\"");int slashes=0;
        foreach(char c in value) {
            if(c=='\\') { slashes++;continue; }
            if(c=='\"') { b.Append('\\',slashes*2+1);b.Append(c);slashes=0;continue; }
            b.Append('\\',slashes);slashes=0;b.Append(c);
        }
        b.Append('\\',slashes*2);b.Append('"');return b.ToString();
    }
    static string J(string s) { return "\""+s.Replace("\\","\\\\").Replace("\"","\\\"").Replace("\r","\\r").Replace("\n","\\n")+"\""; }
    static long Created(IntPtr h) { FT c,e,k,u;if(!GetProcessTimes(h,out c,out e,out k,out u))throw new Exception("GetProcessTimes:"+Marshal.GetLastWin32Error());return ((long)c.high<<32)|c.low; }
    static string Image(IntPtr h) { uint n=32768;var b=new StringBuilder((int)n);if(!QueryFullProcessImageName(h,0,b,ref n))throw new Exception("QueryImage:"+Marshal.GetLastWin32Error());return Path.GetFullPath(b.ToString()); }
    static string Sha(Stream stream) { using(var hash=SHA256.Create())return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-",""); }
    static uint[] ConsoleIds() { var ids=new uint[64];uint n=GetConsoleProcessList(ids,(uint)ids.Length);if(n==0||n>ids.Length)throw new Exception("Unknown console process list");Array.Resize(ref ids,(int)n);return ids; }
    static bool OnlyOwnConsole(uint self,uint child) { foreach(uint id in ConsoleIds())if(id!=self&&id!=child)return false;return true; }
    static Dictionary<uint,uint> Parents() {
        IntPtr snapshot=CreateToolhelp32Snapshot(2,0);if(snapshot==Bad)throw new Exception("Process snapshot:"+Marshal.GetLastWin32Error());
        try {
            var parents=new Dictionary<uint,uint>();var pe=new PE{size=(uint)Marshal.SizeOf(typeof(PE))};
            if(!Process32First(snapshot,ref pe))throw new Exception("Process32First:"+Marshal.GetLastWin32Error());
            do { parents.Add(pe.pid,pe.parent);pe.size=(uint)Marshal.SizeOf(typeof(PE)); }while(Process32Next(snapshot,ref pe));
            if(Marshal.GetLastWin32Error()!=18)throw new Exception("Process32Next:"+Marshal.GetLastWin32Error());
            return parents;
        } finally { CloseHandle(snapshot); }
    }
    static void ValidateConsole(uint self,PI child,long childCreated,string exe,string adb,List<IntPtr> retained,List<string> inventory) {
        if(WaitForSingleObject(child.process,0)!=WaitTimeout||Created(child.process)!=childCreated||!String.Equals(Image(child.process),exe,StringComparison.OrdinalIgnoreCase))throw new Exception("Own child identity changed before console inventory");
        uint[] ids=ConsoleIds();var observed=new HashSet<uint>(ids);bool rejected=false;
        var handles=new Dictionary<uint,IntPtr>();var generations=new Dictionary<uint,long>();var images=new Dictionary<uint,string>();
        foreach(uint id in ids) {
            IntPtr handle=OpenProcess(Sync|Query,false,id);if(handle==IntPtr.Zero)throw new Exception("Console PID cannot be pinned:"+id+":"+Marshal.GetLastWin32Error());
            retained.Add(handle);handles.Add(id,handle);generations.Add(id,Created(handle));images.Add(id,Image(handle));
            if(WaitForSingleObject(handle,0)!=WaitTimeout)throw new Exception("Console member exited while pinning:"+id);
        }
        // Read paternity only after retaining the actual generations; a stale pre-open PID snapshot must never authorize a replacement generation.
        var parents=Parents();
        foreach(uint id in ids) {
            uint parent;if(!parents.TryGetValue(id,out parent))throw new Exception("Pinned console PID absent from process snapshot:"+id);
            IntPtr handle=handles[id];long created=generations[id];string image=images[id];
            string kind=id==self?"broker":id==child.pid?"own_child":"unknown";
            if(kind=="unknown"&&adb!=null&&parent==child.pid&&created>=childCreated&&String.Equals(image,adb,StringComparison.OrdinalIgnoreCase))kind="pinned_direct_adb_client";
            bool alive=WaitForSingleObject(handle,0)==WaitTimeout;
            inventory.Add("{\"pid\":"+id+",\"parent_pid\":"+parent+",\"filetime\":"+created+",\"image\":"+J(image)+",\"classification\":"+J(kind)+",\"alive\":"+(alive?"true":"false")+"}");
            if(!alive||kind=="unknown")rejected=true;
        }
        uint[] again=ConsoleIds();if(again.Length!=ids.Length)throw new Exception("Console inventory changed before CtrlBreak");
        foreach(uint id in again)if(!observed.Contains(id))throw new Exception("New console PID before CtrlBreak:"+id);
        foreach(IntPtr handle in retained)if(WaitForSingleObject(handle,0)!=WaitTimeout)throw new Exception("Pinned console member exited before CtrlBreak");
        if(WaitForSingleObject(child.process,0)!=WaitTimeout||Created(child.process)!=childCreated||!String.Equals(Image(child.process),exe,StringComparison.OrdinalIgnoreCase))throw new Exception("Own child identity changed after console inventory");
        if(rejected)throw new Exception("Console includes an unknown/dead process; CtrlBreak refused");
    }
    static IntPtr ChildFile(string path,bool input) {
        var sa=new SA{size=Marshal.SizeOf(typeof(SA)),inherit=1};
        IntPtr h=CreateFile(path,input?0x80000000u:0x40000000u,3,ref sa,input?3u:1u,0x80,IntPtr.Zero);
        if(h==Bad)throw new Exception("Create own child stream:"+Marshal.GetLastWin32Error());return h;
    }
    static int Main(string[] args) {
        if(args.Length==0) { Console.WriteLine("Offline prototype. Requires --execute and named owner/child/stop/output arguments. No console/device action performed.");return 0; }
        var o=new Dictionary<string,string>();var childArgs=new List<string>();
        for(int i=0;i<args.Length;i++) {
            if(args[i]=="--") { for(i++;i<args.Length;i++)childArgs.Add(args[i]);break; }
            if(args[i]=="--execute") { o[args[i]]="true";continue; }
            if(!args[i].StartsWith("--")||i+1>=args.Length||o.ContainsKey(args[i]))return 1;
            o[args[i]]=args[++i];
        }
        IntPtr owner=IntPtr.Zero,stop=IntPtr.Zero,input=IntPtr.Zero,stdout=IntPtr.Zero,stderr=IntPtr.Zero;
        PI child=new PI();string folder=null,reason="refused",error=null;bool sent=false,forced=false,outputApproved=false;uint exit=Invalid;
        FileStream imagePin=null,adbPin=null;var consoleHandles=new List<IntPtr>();var inventory=new List<string>();
        var timer=Stopwatch.StartNew();
        try {
            string[] required={"--execute","--session","--stop-event","--owner-pid","--owner-filetime","--owner-image","--child","--child-sha256","--output"};
            foreach(string key in required)if(!o.ContainsKey(key))throw new Exception("Missing "+key);
            foreach(string key in o.Keys)if(Array.IndexOf(required,key)<0&&key!="--adb-image"&&key!="--adb-sha256")throw new Exception("Unknown option "+key);
            if(o.ContainsKey("--adb-image")!=o.ContainsKey("--adb-sha256"))throw new Exception("ADB image and SHA256 must be supplied together");
            Guid session;string token=o["--session"];string format=token.Length==36?"D":"N";if(!Guid.TryParseExact(token,format,out session)||token!=session.ToString(format))throw new Exception("Session must be a canonical lowercase D36 or N32 GUID");
            if(o["--stop-event"]!="Local\\PFDM.PCVR."+token+".stop")throw new Exception("Unexpected Stop event name");
            folder=Path.GetFullPath(o["--output"]);if(!Path.IsPathRooted(o["--output"])||!Directory.Exists(folder)||File.Exists(Path.Combine(folder,"broker-result.json")))throw new Exception("Fresh absolute output folder required");
            outputApproved=true;
            string exe=Path.GetFullPath(o["--child"]);if(!Path.IsPathRooted(o["--child"]))throw new Exception("Absolute child image required");
            // Hold against write/delete from hashing through child exit, closing the hash/spawn gap.
            imagePin=new FileStream(exe,FileMode.Open,FileAccess.Read,FileShare.Read);
            if(!String.Equals(Sha(imagePin),o["--child-sha256"],StringComparison.OrdinalIgnoreCase))throw new Exception("Child identity/hash refused");
            string adb=null;
            if(o.ContainsKey("--adb-image")) {
                if(!Path.IsPathRooted(o["--adb-image"]))throw new Exception("Absolute ADB image required");adb=Path.GetFullPath(o["--adb-image"]);
                adbPin=new FileStream(adb,FileMode.Open,FileAccess.Read,FileShare.Read);
                if(!String.Equals(Sha(adbPin),o["--adb-sha256"],StringComparison.OrdinalIgnoreCase))throw new Exception("ADB identity/hash refused");
                if(!String.Equals(Environment.GetEnvironmentVariable("ADB"),adb,StringComparison.OrdinalIgnoreCase))throw new Exception("ADB environment does not equal pinned client image");
            }
            IntPtr window=GetConsoleWindow();uint self=(uint)Process.GetCurrentProcess().Id;
            if(window==IntPtr.Zero||IsWindowVisible(window)||!OnlyOwnConsole(self,0))throw new Exception("Broker must begin in its own new HIDDEN console, without any other console process");
            uint ownerPid=uint.Parse(o["--owner-pid"]);if(ownerPid==self||ownerPid==0)throw new Exception("Invalid owner");
            owner=OpenProcess(Sync|Query,false,ownerPid);if(owner==IntPtr.Zero)throw new Exception("Owner unavailable");
            if(Created(owner)!=long.Parse(o["--owner-filetime"])||!String.Equals(Image(owner),Path.GetFullPath(o["--owner-image"]),StringComparison.OrdinalIgnoreCase)||WaitForSingleObject(owner,0)!=WaitTimeout)throw new Exception("Owner pin mismatch/dead");
            stop=OpenEvent(Sync,false,o["--stop-event"]);if(stop==IntPtr.Zero||WaitForSingleObject(stop,0)!=WaitTimeout)throw new Exception("Stop event absent/already set");
            input=ChildFile("NUL",true);stdout=ChildFile(Path.Combine(folder,"child.stdout.log"),false);stderr=ChildFile(Path.Combine(folder,"child.stderr.log"),false);
            var command=new StringBuilder(Quote(exe));foreach(string a in childArgs)command.Append(" ").Append(Quote(a));
            var si=new SI{cb=(uint)Marshal.SizeOf(typeof(SI)),flags=0x101,show=0,stdin=input,stdout=stdout,stderr=stderr};
            // No Job: in particular do not capture any ADB daemon launched by child internals.
            if(!CreateProcess(exe,command,IntPtr.Zero,IntPtr.Zero,true,NewGroup|UnicodeEnv,IntPtr.Zero,Path.GetDirectoryName(exe),ref si,out child))throw new Exception("Create own child:"+Marshal.GetLastWin32Error());
            CloseHandle(child.thread);child.thread=IntPtr.Zero;
            if(!String.Equals(Image(child.process),exe,StringComparison.OrdinalIgnoreCase))throw new Exception("Created child image mismatch");
            long childCreated=Created(child.process);
            Console.WriteLine("{\"phase\":\"child_started\",\"pid\":"+child.pid+",\"filetime\":"+childCreated+",\"image\":"+J(exe)+"}");Console.Out.Flush();
            while(true) {
                uint done=WaitForSingleObject(child.process,0);if(done==WaitObject) { reason="child_exited";break; }if(done!=WaitTimeout)throw new Exception("Own child wait failed");
                uint ownerWait=WaitForSingleObject(owner,0);uint stopWait=WaitForSingleObject(stop,100);
                if(ownerWait!=WaitTimeout) { reason="owner_exited";break; }
                if(stopWait==WaitObject) { reason="stop_event";break; }if(stopWait!=WaitTimeout)throw new Exception("Stop wait failed");
                // This broker refuses unbounded child logs rather than hiding storage growth.
                if(new FileInfo(Path.Combine(folder,"child.stdout.log")).Length>2*1024*1024||new FileInfo(Path.Combine(folder,"child.stderr.log")).Length>2*1024*1024) { reason="child_log_budget";break; }
            }
            if(WaitForSingleObject(child.process,0)==WaitTimeout) {
                try { ValidateConsole(self,child,childCreated,exe,adb,consoleHandles,inventory);sent=GenerateConsoleCtrlEvent(1,child.pid);if(!sent)error="CtrlBreak request failed:"+Marshal.GetLastWin32Error(); }
                catch(Exception e) { error=e.ToString(); }
                if(!sent||WaitForSingleObject(child.process,3000)!=WaitObject) {
                    forced=true;if(!TerminateProcess(child.process,2))throw new Exception("Terminate own handle failed:"+Marshal.GetLastWin32Error());
                    if(WaitForSingleObject(child.process,1000)!=WaitObject)throw new Exception("Own process did not exit after forced stop");
                }
            }
            if(!GetExitCodeProcess(child.process,out exit))throw new Exception("Read own exit failed");
        } catch(Exception e) {
            error=e.ToString();
            if(child.process!=IntPtr.Zero&&WaitForSingleObject(child.process,0)==WaitTimeout) { forced=true;TerminateProcess(child.process,2);WaitForSingleObject(child.process,1000);GetExitCodeProcess(child.process,out exit); }
        } finally {
            foreach(IntPtr h in new[]{child.thread,child.process,input,stdout,stderr,owner,stop})if(h!=IntPtr.Zero&&h!=Bad)CloseHandle(h);
            foreach(IntPtr h in consoleHandles)CloseHandle(h);
            if(imagePin!=null)imagePin.Dispose();
            if(adbPin!=null)adbPin.Dispose();
        }
        string result="{\"reason\":"+J(reason)+",\"ctrl_break_sent\":"+(sent?"true":"false")+",\"own_child_forced\":"+(forced?"true":"false")+",\"child_exit_code\":"+exit+",\"error\":"+(error==null?"null":J(error))+",\"console_inventory\":["+String.Join(",",inventory.ToArray())+"],\"elapsed_seconds\":"+timer.Elapsed.TotalSeconds.ToString("R",System.Globalization.CultureInfo.InvariantCulture)+"}";
        Console.WriteLine(result);Console.Out.Flush();
        if(outputApproved)try { using(var f=new FileStream(Path.Combine(folder,"broker-result.json"),FileMode.CreateNew,FileAccess.Write,FileShare.Read))using(var w=new StreamWriter(f,new UTF8Encoding(false)))w.Write(result); }catch { return 2; }
        return error==null&&!forced&&exit==0?0:2;
    }
}
