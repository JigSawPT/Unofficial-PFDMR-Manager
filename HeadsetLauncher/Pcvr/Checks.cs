using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
namespace Pfdm.PcvrCandidate {
    internal static class Checks {
        private static int count;
        private static void Require(bool condition,string name) { if(!condition) throw new InvalidOperationException(name); count++; }
        private static void Rejected(Action action,string name) { try { action(); } catch(ArgumentException) { count++; return; } throw new InvalidOperationException("Accepted "+name); }
        private static ProcessPin SelectionPin(uint pid,string file,ulong generation=1) { return new ProcessPin{Pid=pid,Creation=generation,Image=@"C:\Steam\steamapps\common\Game\"+file}; }
        private static GameWindow SelectionWindow(uint pid) { return new GameWindow{Pid=pid,Visible=true,Width=1280,Height=720}; }
        private static void CheckGameChoices() {
   ProcessPin crash=SelectionPin(10,"crashpad_handler.exe"),earth=SelectionPin(20,"Earth.exe"),talos=SelectionPin(30,"Talos.exe");
   var candidates=new[]{crash,earth,talos};
   ProcessPin overlay=SelectionPin(18588,"fpsVR.exe");
   overlay.Image=@"D:\SteamLibrary\steamapps\common\fpsVR\fpsVR.exe";
   Require(GameChoices.Select(new[]{overlay},new[]{SelectionWindow(18588)},18588).Count==0,"fpsVR overlay startup window is not a game");
   Require(GameChoices.Select(new[]{overlay,earth},new[]{SelectionWindow(18588),SelectionWindow(20)},18588).Single().Same(earth),"fpsVR must not displace a running game");
   var onlyEarth=GameChoices.Select(candidates,new[]{SelectionWindow(20)},0);
   Require(onlyEarth.Count==1&&onlyEarth[0].Same(earth),"a helper in the game directory is not a game without a real window");
   GameWindow tool=SelectionWindow(10);tool.ToolWindow=true;
   Require(GameChoices.Select(candidates,new[]{tool,SelectionWindow(20)},10).Single().Same(earth),"foreground tool window does not displace the game");
   GameWindow owned=SelectionWindow(10);owned.Owned=true;
   Require(GameChoices.Select(candidates,new[]{owned,SelectionWindow(20)},10).Single().Same(earth),"owned helper dialog is not the running game");
   GameWindow hidden=SelectionWindow(10);hidden.Visible=false;
   Require(GameChoices.Select(candidates,new[]{hidden,SelectionWindow(20)},10).Single().Same(earth),"hidden helper window is not a running game");
   GameWindow zero=SelectionWindow(10);zero.Width=0;
   Require(GameChoices.Select(candidates,new[]{zero,SelectionWindow(20)},10).Single().Same(earth),"zero-area window is not a game preview");
   var both=GameChoices.Select(candidates,new[]{SelectionWindow(20),SelectionWindow(30)},30);
   Require(both[0].Same(talos)&&both[1].Same(earth),"actual foreground game takes priority over alphabetical order");
   var normal=GameChoices.Select(candidates,new[]{SelectionWindow(20),SelectionWindow(30)},999);
   Require(normal[0].Same(earth)&&normal[1].Same(talos),"unrelated foreground does not prefer any game");
   Require(GameChoices.SelectedIndex(both,earth)==1,"refresh preserves the exact previously selected process pin");
   Require(GameChoices.SelectedIndex(both,SelectionPin(20,"Earth.exe",2))==0,"PID reuse is not mistaken for the old selection");
   Require(GameChoices.SelectedIndex(both,null)==0,"first refresh chooses the ranked game");
   var none=GameChoices.Select(candidates,new GameWindow[0],0);
   Require(none.Count==0&&GameChoices.SelectedIndex(none,earth)==-1,"no real game window leaves no default helper");
   Require(GameChoices.Select(new[]{earth},new[]{SelectionWindow(10)},10).Count==0,"a window alone does not grant game-library candidacy");
        }
        // OpenXR runtime: every outside read is replaced; nothing here reads or writes the real registry.
        private const string XrSteam=@"C:\Steam\steamapps\common\SteamVR\steamxr_win64.json",XrDesktop=@"C:\Program Files\Virtual Desktop Streamer\OpenXR\virtualdesktop-openxr.json",XrOther=@"C:\Other\other_runtime.json";
        private static Dictionary<string,string> XrFiles() {
            return new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase){
                {XrSteam,"{\"file_format_version\":\"1.0.0\",\"runtime\":{\"library_path\":\"bin\\\\vrclient_x64.dll\",\"name\":\"SteamVR\",\"VALVE_runtime_is_steamvr\":true}}"},
                {XrDesktop,"{\"file_format_version\":\"1.0.0\",\"runtime\":{\"library_path\":\".\\\\virtualdesktop-openxr.dll\",\"name\":\"VirtualDesktopXR (Bundled)\"}}"},
                {XrOther,"{\"runtime\":{\"library_path\":\"x.dll\",\"name\":\"Example XR\"}}"}};
        }
        private static OpenXrSources XrSources(string active,Dictionary<string,string> files,string envScope=null,string envValue=null,bool registryFails=false) {
            return new OpenXrSources{
                ActiveRuntime=()=>{if(registryFails)throw new System.Security.SecurityException("Access denied");return active;},
                AvailableRuntimes=()=>new List<string>(),
                Environment=scope=>scope==envScope?envValue:null,
                FileExists=path=>files.ContainsKey(path),
                ReadText=path=>files[path],
                OpenVrPaths=()=>"{\"runtime\":[\"C:\\\\Steam\\\\steamapps\\\\common\\\\SteamVR\",\"c:\\\\steam\\\\steamapps\\\\common\\\\steamvr\"],\"version\":1}",
                SteamPath=()=>null,
                StreamerFolder=()=>@"C:\Program Files\Virtual Desktop Streamer\",
                ProgramFiles=()=>@"C:\Program Files"};
        }
        private static void CheckOpenXr() {
            Dictionary<string,string> files=XrFiles();
            OpenXrSources sources=XrSources(XrDesktop,files);
            Require(OpenXrRuntime.Same(OpenXrRuntime.FindSteamVr(sources),XrSteam),"SteamVR manifest from SteamVR's own path record");
            Require(OpenXrRuntime.Same(OpenXrRuntime.FindVirtualDesktop(sources),XrDesktop),"Virtual Desktop manifest from the Streamer's install folder");
            sources.OpenVrPaths=()=>null;sources.SteamPath=()=>"c:/steam";Require(OpenXrRuntime.Same(OpenXrRuntime.FindSteamVr(sources),XrSteam),"SteamVR manifest from Steam's registry path when the record is missing");
            sources.SteamPath=()=>{throw new System.Security.SecurityException("denied");};sources.AvailableRuntimes=()=>new List<string>{XrOther,XrSteam};Require(OpenXrRuntime.Same(OpenXrRuntime.FindSteamVr(sources),XrSteam),"SteamVR manifest from the OpenXR list as the last source");
            sources.StreamerFolder=()=>null;sources.AvailableRuntimes=()=>new List<string>();Require(OpenXrRuntime.Same(OpenXrRuntime.FindVirtualDesktop(sources),XrDesktop),"Virtual Desktop manifest from the default folder without an uninstall entry");
            sources.OpenVrPaths=()=>"not json";sources.SteamPath=()=>null;sources.ProgramFiles=()=>@"D:\Elsewhere";Require(OpenXrRuntime.FindSteamVr(sources)==null&&OpenXrRuntime.FindVirtualDesktop(sources)==null,"no manifest is invented when no source names an existing file");
            Dictionary<string,string> noSteam=XrFiles();noSteam.Remove(XrSteam);Require(OpenXrRuntime.FindSteamVr(XrSources(null,noSteam))==null,"a recorded SteamVR folder without its manifest is not offered");

            OpenXrState state=OpenXrRuntime.Read(XrSources(XrDesktop,files));
            Require(state.Kind==OpenXrKind.VirtualDesktop&&state.Name=="Virtual Desktop (VDXR)"&&state.Override==null&&state.RegistryValue==XrDesktop,"Virtual Desktop runtime recognised");
            state=OpenXrRuntime.Read(XrSources(XrSteam,files));Require(state.Kind==OpenXrKind.SteamVR&&state.Name=="SteamVR","SteamVR runtime recognised");
            state=OpenXrRuntime.Read(XrSources(XrOther,files));Require(state.Kind==OpenXrKind.Other&&state.Name=="Example XR","another runtime shows its own name");
            Dictionary<string,string> copied=XrFiles();copied[@"C:\Copy\steamxr_win64.json"]=copied[XrSteam];state=OpenXrRuntime.Read(XrSources(@"C:\Copy\steamxr_win64.json",copied));Require(state.Kind==OpenXrKind.SteamVR,"SteamVR recognised by its own manifest flag at another path");
            Dictionary<string,string> unnamed=XrFiles();unnamed[XrOther]="{\"runtime\":{\"library_path\":\"x.dll\"}}";state=OpenXrRuntime.Read(XrSources(XrOther,unnamed));Require(state.Kind==OpenXrKind.Other&&state.Name=="other_runtime.json","an unnamed runtime shows its file name");
            foreach(string none in new string[]{null,"","  "}){state=OpenXrRuntime.Read(XrSources(none,files));Require(state.Kind==OpenXrKind.NoneSet&&state.Name=="none set","no runtime set");}
            state=OpenXrRuntime.Read(XrSources(@"C:\Gone\gone.json",files));Require(state.Kind==OpenXrKind.Unreadable&&state.Error.Contains("missing"),"a missing runtime file is not taken for a runtime");
            Dictionary<string,string> broken=XrFiles();broken[XrOther]="{";state=OpenXrRuntime.Read(XrSources(XrOther,broken));Require(state.Kind==OpenXrKind.Unreadable,"a broken runtime file is unreadable");
            broken[XrOther]="{\"runtime\":\"x\"}";Require(OpenXrRuntime.Read(XrSources(XrOther,broken)).Kind==OpenXrKind.Unreadable,"a runtime file without a runtime entry is unreadable");
            Require(OpenXrRuntime.Read(XrSources(@"relative\steamxr_win64.json",files)).Kind==OpenXrKind.Unreadable,"a relative setting is unreadable");
            state=OpenXrRuntime.Read(XrSources(XrDesktop,files,registryFails:true));Require(state.Kind==OpenXrKind.Unreadable&&state.Name=="unknown"&&state.SteamVrManifest!=null,"an unreadable registry is reported, discovery still runs");
            state=OpenXrRuntime.Read(XrSources(XrDesktop,files,"User",XrSteam));Require(state.Kind==OpenXrKind.SteamVR&&state.Override=="User"&&state.RegistryValue==XrDesktop,"XR_RUNTIME_JSON overrides the registry");
            state=OpenXrRuntime.Read(XrSources(XrDesktop,files,"Machine",XrSteam,true));Require(state.Kind==OpenXrKind.SteamVR&&state.Override=="Machine","XR_RUNTIME_JSON still applies when the registry cannot be read");
            OpenXrSources layered=XrSources(XrSteam,files);layered.Environment=scope=>scope=="Process"?XrOther:scope=="User"?XrDesktop:null;state=OpenXrRuntime.Read(layered);Require(state.Kind==OpenXrKind.Other&&state.Override=="Process","the process value of XR_RUNTIME_JSON comes first");

            // The line shows only a warning or the button's result; the button's help names the runtime in use.
            Require(!OpenXrRuntime.LineShown(new OpenXrAdvice{Line="x",Notice="y"},null)&&OpenXrRuntime.LineShown(new OpenXrAdvice{Line="x",Warn=true},null)&&OpenXrRuntime.LineShown(new OpenXrAdvice{Line="x"},"Changed."),"the line shows only a warning or what the button did");
            Require(OpenXrRuntime.SteamVrHelp(OpenXrRuntime.Read(XrSources(XrDesktop,files))).Contains("open in Virtual Desktop (VDXR) now")&&OpenXrRuntime.SteamVrHelp(OpenXrRuntime.Read(XrSources(null,files))).Contains("do not reach the headset now"),"the button's help names the runtime in use");
            // Decision table: connection x active runtime -> notice and the one button offered.
            foreach(string active in new string[]{XrSteam,XrDesktop,XrOther,null,@"C:\Gone\gone.json"})foreach(bool desktop in new bool[]{false,true}){
                state=OpenXrRuntime.Read(XrSources(active,files));OpenXrAdvice advice=OpenXrRuntime.Advise(state,desktop);
                Require(advice.Line.StartsWith("OpenXR games on this PC use: ")&&advice.Line.EndsWith("."),"the line names OpenXR games only");
                bool steam=state.Kind==OpenXrKind.SteamVR,vd=state.Kind==OpenXrKind.VirtualDesktop;
                if(!desktop)Require(!advice.Warning&&advice.Offer==(steam?null:OpenXrRuntime.SteamVrChoice)&&(advice.Notice!=null)==!steam,"Steam Link: muted note and SteamVR button unless SteamVR is active");
                else Require(!advice.Warning&&advice.Offer==(steam||vd?null:OpenXrRuntime.VirtualDesktopChoice),"Virtual Desktop: no warning; VDXR and SteamVR both valid; one button otherwise");
            }
            Require(OpenXrRuntime.Advise(OpenXrRuntime.Read(XrSources(XrDesktop,files)),false).Notice=="Games you start from Steam use SteamVR anyway. The button is for OpenXR games you start outside Steam.","Steam Link note text");
            state=OpenXrRuntime.Read(XrSources(XrDesktop,noSteam));Require(OpenXrRuntime.Advise(state,false).Warning&&OpenXrRuntime.Advise(state,false).Offer==null,"no SteamVR button without SteamVR's manifest");
            Dictionary<string,string> noDesktop=XrFiles();noDesktop.Remove(XrDesktop);OpenXrSources withoutDesktop=XrSources(XrOther,noDesktop);withoutDesktop.ProgramFiles=()=>@"D:\Elsewhere";withoutDesktop.StreamerFolder=()=>null;
            Require(OpenXrRuntime.Advise(OpenXrRuntime.Read(withoutDesktop),true).Offer==null,"no Virtual Desktop button without its manifest");
            state=OpenXrRuntime.Read(XrSources(XrSteam,files,"User",XrDesktop));OpenXrAdvice overridden=OpenXrRuntime.Advise(state,false);
            Require(overridden.Warning&&overridden.Offer==null&&overridden.Line.Contains("(set by XR_RUNTIME_JSON)"),"no button when XR_RUNTIME_JSON overrides the registry");

            // A runtime file is written without asking only from Program Files or a Steam library.
            List<string> trusted=new List<string>{@"C:\Program Files",@"C:\Program Files (x86)",@"D:\SteamLibrary\steamapps"};
            Require(OpenXrRuntime.Trusted(@"C:\Program Files\Virtual Desktop Streamer\OpenXR\virtualdesktop-openxr.json",trusted)&&OpenXrRuntime.Trusted(@"d:/steamlibrary/steamapps/common/SteamVR/steamxr_win64.json",trusted)&&OpenXrRuntime.Trusted(@"c:\program files (x86)\steam\steamapps\common\steamvr\steamxr_win64.json",trusted),"Program Files and a Steam library are trusted");
            foreach(string elsewhere in new string[]{@"C:\Downloads\Someone\runtime.json",@"C:\Program Files\..\Temp\x\evil.json",@"D:\SteamLibrary\other\x.json",@"D:\SteamLibrary\steamapps2\x.json",@"C:\Program Files2\x.json",@"\\server\share\x.json",@"relative.json","  ",null})Require(!OpenXrRuntime.Trusted(elsewhere,trusted),"not trusted: "+elsewhere);
            Require(!OpenXrRuntime.Trusted(@"C:\Program Files\x.json",null)&&!OpenXrRuntime.Trusted(@"C:\Program Files\x.json",new List<string>()),"no roots, nothing is trusted");
            Require(OpenXrRuntime.AskText(@"C:\x\runtime.json").Contains(@"C:\x\runtime.json")&&OpenXrRuntime.AskPutBackText(@"C:\x\runtime.json").Contains(@"C:\x\runtime.json"),"the question shows the path");

            // Helper arguments: only the discovered manifest of the named runtime, and only while it exists.
            state=OpenXrRuntime.Read(XrSources(XrDesktop,files));
            Require(OpenXrRuntime.Same(OpenXrRuntime.Validate("steamvr",XrSteam,state,files.ContainsKey),XrSteam),"helper accepts SteamVR's discovered manifest");
            // Over-the-Shoulder UAC runs the helper under an Admin profile without the user's openvrpaths.vrpath or HKCU SteamPath.
            OpenXrSources adminProfile=XrSources(XrDesktop,files);adminProfile.OpenVrPaths=()=>null;adminProfile.SteamPath=()=>null;adminProfile.AvailableRuntimes=()=>new List<string>{XrSteam};
            Require(OpenXrRuntime.Same(OpenXrRuntime.Validate("steamvr",XrSteam,OpenXrRuntime.Read(adminProfile),files.ContainsKey),XrSteam),"Admin profile finds SteamVR via HKLM AvailableRuntimes");
            adminProfile.AvailableRuntimes=()=>new List<string>();adminProfile.SteamVrFolder=()=>@"C:\Steam\steamapps\common\SteamVR";
            Require(OpenXrRuntime.Same(OpenXrRuntime.Validate("steamvr",XrSteam,OpenXrRuntime.Read(adminProfile),files.ContainsKey),XrSteam),"Admin profile finds SteamVR via machine-wide SteamVrFolder");
            string receiptDir=Path.Combine(Path.GetTempPath(),"pfdm-sec03-"+Guid.NewGuid().ToString("N"));
            try{
                string receiptFile=Path.Combine(receiptDir,"PFDM Manager","pc-changes.json");
                bool uacCancelled;
                int rcOk=OpenXrRuntime.ExecuteWithUserReceipt(receiptFile,true,true,XrDesktop,XrSteam,()=>OpenXrRuntime.Changed,out uacCancelled);
                Require(rcOk==OpenXrRuntime.Changed&&!uacCancelled&&File.Exists(receiptFile),"unelevated caller writes OpenXR receipt into user folder on Changed");
                var saved=PFDMHeadset.PcChanges.Read(receiptFile);var entry=saved["openxr"] as Dictionary<string,object>;
                Require(entry!=null&&OpenXrRuntime.Same(entry["previous"] as string,XrDesktop)&&OpenXrRuntime.Same(entry["written"] as string,XrSteam),"receipt records previous and written runtimes");
                // Declining a second change restores the original receipt bytes intact.
                string beforeSecond=File.ReadAllText(receiptFile);
                int rcDeclined2=OpenXrRuntime.ExecuteWithUserReceipt(receiptFile,true,true,XrSteam,XrDesktop,()=>{throw new System.ComponentModel.Win32Exception(1223);},out uacCancelled);
                Require(uacCancelled&&File.ReadAllText(receiptFile)==beforeSecond,"UAC cancel restores prior OpenXR receipt bytes");
                // Declining a first change (no prior file) removes the temporary receipt cleanly.
                string freshFile=Path.Combine(receiptDir,"Fresh","pc-changes.json");
                int rcDeclined1=OpenXrRuntime.ExecuteWithUserReceipt(freshFile,true,true,XrDesktop,XrSteam,()=>{throw new System.ComponentModel.Win32Exception(1223);},out uacCancelled);
                Require(uacCancelled&&!File.Exists(freshFile),"UAC cancel removes newly created OpenXR receipt");
                // Unwritable user receipt path refuses before elevation (no UAC prompt).
                string blocker=Path.Combine(receiptDir,"blocked-as-file");Directory.CreateDirectory(receiptDir);File.WriteAllText(blocker,"x");
                bool elevatedCalled=false;
                int rcBlocked=OpenXrRuntime.ExecuteWithUserReceipt(Path.Combine(blocker,"pc-changes.json"),true,true,XrDesktop,XrSteam,()=>{elevatedCalled=true;return OpenXrRuntime.Changed;},out uacCancelled);
                Require(rcBlocked==OpenXrRuntime.NotRecorded&&!elevatedCalled&&!uacCancelled,"unwritable receipt refuses before elevation with no UAC prompt");
            }finally{try{if(Directory.Exists(receiptDir))Directory.Delete(receiptDir,true);}catch(Exception){}}
            Require(OpenXrRuntime.Same(OpenXrRuntime.Validate("virtualdesktop",XrDesktop.ToLowerInvariant(),state,files.ContainsKey),XrDesktop),"helper accepts Virtual Desktop's discovered manifest");
            Rejected(()=>OpenXrRuntime.Validate("steamvr",XrOther,state,files.ContainsKey),"another path for SteamVR");
            Rejected(()=>OpenXrRuntime.Validate("steamvr",XrDesktop,state,files.ContainsKey),"Virtual Desktop's path for SteamVR");
            Rejected(()=>OpenXrRuntime.Validate("virtualdesktop",XrSteam,state,files.ContainsKey),"SteamVR's path for Virtual Desktop");
            Rejected(()=>OpenXrRuntime.Validate("steamvr",@"SteamVR\steamxr_win64.json",state,files.ContainsKey),"relative path");
            Rejected(()=>OpenXrRuntime.Validate("steamvr","",state,files.ContainsKey),"empty path");
            Rejected(()=>OpenXrRuntime.Validate("other",XrOther,state,files.ContainsKey),"unknown runtime choice");
            Rejected(()=>OpenXrRuntime.Validate("SteamVR",XrSteam,state,files.ContainsKey),"choice in another spelling");
            Rejected(()=>OpenXrRuntime.Validate("steamvr",XrSteam,state,path=>false),"manifest missing at write time");
            Rejected(()=>OpenXrRuntime.Validate("steamvr",XrSteam,OpenXrRuntime.Read(XrSources(XrDesktop,noSteam)),noSteam.ContainsKey),"SteamVR not discovered");
            OpenXrState renamed=new OpenXrState{SteamVrManifest=@"C:\Steam\other.json"};Rejected(()=>OpenXrRuntime.Validate("steamvr",@"C:\Steam\other.json",renamed,path=>true),"unexpected manifest file name");

            // Result wording after the button: only a confirmed change says Changed.
            Require(SessionForm.OpenXrNote(true,-1,false)=="Windows did not get administrator permission. Nothing was changed.","UAC cancel leaves everything unchanged");
            Require(SessionForm.OpenXrNote(false,OpenXrRuntime.Changed,true).StartsWith("Changed."),"confirmed change");
            Require(SessionForm.OpenXrNote(false,OpenXrRuntime.Changed,false).StartsWith("The change could not be confirmed"),"exit 0 without the new runtime read back is not a change");
            foreach(int code in new int[]{OpenXrRuntime.Refused,OpenXrRuntime.NotRecorded,OpenXrRuntime.WriteFailed})Require(SessionForm.OpenXrNote(false,code,false).EndsWith("Nothing was changed."),"refusals say nothing was changed");
            Require(SessionForm.OpenXrNote(false,OpenXrRuntime.NotConfirmed,true).StartsWith("The change could not be confirmed"),"unconfirmed write is not called a change");
        }
        // Steam and SteamVR location: the registry, other libraries, the old folder last. Nothing real is read.
        private static SteamSources SteamFake(string user,string machine,string vdf,params string[] folders) {
            HashSet<string> exist=new HashSet<string>(folders,StringComparer.OrdinalIgnoreCase);
            return new SteamSources{UserSteamPath=()=>user,MachineInstallPath=()=>machine,DirectoryExists=p=>exist.Contains(p.TrimEnd('\\')),
                ReadText=p=>p.EndsWith("libraryfolders.vdf",StringComparison.OrdinalIgnoreCase)?vdf:null,Fallback=@"C:\Program Files (x86)\Steam"};
        }
        private static void CheckSteamLocation() {
            string vdf="\"libraryfolders\"\n{\n\"0\"\n{\n\"path\"\t\t\"D:\\\\Steam\"\n}\n\"1\"\n{\n\"path\"\t\t\"E:\\\\Games\\\\SteamLibrary\"\n}\n\"2\"\n{\n\"path\"\t\t\"Z:\\\\Gone\"\n}\n}\n";
            SteamSources moved=SteamFake("D:/Steam",null,vdf,@"D:\Steam",@"E:\Games\SteamLibrary",@"E:\Games\SteamLibrary\steamapps\common\SteamVR");
            Require(SteamLocation.Root(moved)==@"D:\Steam","Steam is found from the user's registry value, with its slashes");
            List<string> libraries=SteamLocation.Libraries(SteamLocation.Root(moved),moved);
            Require(libraries.Count==2&&libraries[0]==@"D:\Steam"&&libraries[1]==@"E:\Games\SteamLibrary","libraries that exist are listed once, the missing one is dropped");
            Require(SteamLocation.SteamVr(SteamLocation.Root(moved),moved)==@"E:\Games\SteamLibrary\steamapps\common\SteamVR","SteamVR is found in another library");
            SteamSources left=SteamFake("D:/Steam",null,vdf,@"D:\Steam",@"D:\Steam\steamapps\common\SteamVR",@"E:\Games\SteamLibrary",@"E:\Games\SteamLibrary\steamapps\common\SteamVR");
            Require(SteamLocation.SteamVr(@"D:\Steam",left)==@"D:\Steam\steamapps\common\SteamVR","with nothing known about the files, the first folder by name is the answer");
            left.FileExists=file=>file==@"E:\Games\SteamLibrary\steamapps\common\SteamVR\bin\win64\vrserver.exe";
            Require(SteamLocation.SteamVr(@"D:\Steam",left)==@"E:\Games\SteamLibrary\steamapps\common\SteamVR","an old SteamVR folder left behind by a move is passed over");
            Require(SessionForm.CloseSteamVrLine("{\"success\":true,\"result\":{\"closed\":false,\"left\":[\"vrserver.exe\"]}}").Contains("Task Manager"),"SteamVR without its window is not sent to a menu that is not there");
            Require(SessionForm.CloseSteamVrLine("{\"success\":true,\"result\":{\"closed\":false,\"left\":[\"vrmonitor.exe\",\"vrserver.exe\"]}}").Contains("own menu"),"SteamVR with its window is closed from its menu");
            SteamSources machineOnly=SteamFake(null,@"F:\Steam",null,@"F:\Steam");
            Require(SteamLocation.Root(machineOnly)==@"F:\Steam"&&SteamLocation.SteamVr(@"F:\Steam",machineOnly)==@"F:\Steam\steamapps\common\SteamVR","the machine registry value is the second answer; SteamVR defaults under Steam");
            SteamSources stale=SteamFake(@"Q:\Gone",null,null,@"C:\Program Files (x86)\Steam");
            Require(SteamLocation.Root(stale)==@"C:\Program Files (x86)\Steam","a registry value that points nowhere falls back to the old folder");
            SteamSources none=SteamFake(null,null,null);
            Require(SteamLocation.Root(none)==@"C:\Program Files (x86)\Steam"&&SteamLocation.SteamVr(SteamLocation.Root(none),none).EndsWith(@"steamapps\common\SteamVR"),"no Steam at all still answers the old folder");
            SteamSources broken=SteamFake("not a path",null,null);broken.MachineInstallPath=()=>{throw new System.Security.SecurityException("denied");};
            Require(SteamLocation.Root(broken)==@"C:\Program Files (x86)\Steam","an unreadable registry is not an error");
        }
        internal static int Run() {
            try {
                CheckGameChoices();
                CheckOpenXr();
                CheckSteamLocation();
                Require(Integration.AssetRoot(@"C:\PDFM_MANAGER")==@"C:\PDFM_MANAGER\.tools\pcvr-session-launcher-candidate\candidate-oem","fixed asset root independent from executable directory");
                Require(Integration.WakeHelper(@"C:\PDFM_MANAGER")==@"C:\PDFM_MANAGER\HeadsetLauncher\Pcvr\PrepareHeadset.ps1","own wake helper only");
                Dictionary<string,object> wake=Protocol.ParseJson("{\"Success\":true,\"CleanupConfirmed\":true,\"Serial\":\"TEST-HEADSET\",\"Firmware\":\"D3_4.7.0.190\",\"BootCount\":\"205\",\"After\":\"On\"}");
                Require(Integration.WakeSucceeded(wake,"TEST-HEADSET"),"wake exact identity and On");
                Dictionary<string,object> wake191=new Dictionary<string,object>(wake);wake191["Firmware"]="D3_4.7.0.191";
                Require(Integration.WakeSucceeded(wake191,"TEST-HEADSET"),"wake191 retains actual authorized firmware");
                wake191["Firmware"]="D3_4.7.0.192";Require(Integration.WakeSucceeded(wake191,"TEST-HEADSET"),"untested firmware may be woken: waking uses no VR runtime contract");
                wake191["Firmware"]="";Require(!Integration.WakeSucceeded(wake191,"TEST-HEADSET"),"wake refused without a firmware version");
                Require(!Integration.WakeSucceeded(null,"TEST-HEADSET"),"missing wake response refused");Require(!Integration.WakeSucceeded(wake,null)&&!Integration.WakeSucceeded(wake,"OTHER-HEADSET"),"wake refused without the configured serial");
                foreach(string key in new string[]{"Success","CleanupConfirmed","Serial","Firmware","After"}){Dictionary<string,object> missing=new Dictionary<string,object>(wake);missing.Remove(key);Require(!Integration.WakeSucceeded(missing,"TEST-HEADSET"),"wake missing "+key);}
                foreach(string key in new string[]{"Serial","Firmware","After"}){Dictionary<string,object> changed=new Dictionary<string,object>(wake);changed[key]=key=="Firmware"?"not a version":"wrong";Require(!Integration.WakeSucceeded(changed,"TEST-HEADSET"),"wake wrong "+key);}
                Dictionary<string,object> falseWake=new Dictionary<string,object>(wake);falseWake["Success"]="true";Require(!Integration.WakeSucceeded(falseWake,"TEST-HEADSET"),"wake string success refused");falseWake["Success"]=false;Require(!Integration.WakeSucceeded(falseWake,"TEST-HEADSET"),"wake failed response refused");
                FinalStatus wakeOk=Integration.EvaluateWake(0,wake,"TEST-HEADSET");Require(wakeOk.Clean&&wakeOk.Passed&&wakeOk.CleanupConfirmed,"wake success and cleanup independent flags");
                Require(!Integration.EvaluateWake(1,wake,"TEST-HEADSET").Passed&&Integration.EvaluateWake(1,wake,"TEST-HEADSET").CleanupConfirmed,"wake nonzero exit cannot become passed despite success payload");
                Dictionary<string,object> refusedWake=new Dictionary<string,object>(wake);refusedWake["Success"]=false;FinalStatus refused=Integration.EvaluateWake(1,refusedWake,"TEST-HEADSET");Require(!refused.Passed&&refused.CleanupConfirmed&&!refused.Clean,"clean wake refusal remains attention without quarantine");
                foreach(object badFlag in new object[]{false,"true",1,null}){Dictionary<string,object> bad=new Dictionary<string,object>(wake);bad["CleanupConfirmed"]=badFlag;Require(!Integration.EvaluateWake(0,bad,"TEST-HEADSET").CleanupConfirmed&&!Integration.EvaluateWake(0,bad,"TEST-HEADSET").Passed,"wake cleanup evidence strict boolean");}
                Dictionary<string,object> missingWake=new Dictionary<string,object>(wake);missingWake.Remove("CleanupConfirmed");Require(!Integration.EvaluateWake(0,missingWake,"TEST-HEADSET").CleanupConfirmed,"missing wake cleanup unknown");Require(!Integration.EvaluateWake(0,null,"TEST-HEADSET").CleanupConfirmed,"missing wake report unknown");
                using(CancellationTokenSource wakeCancel=new CancellationTokenSource()){
                    int observations=0,pauses=0;Integration.WaitForWakeExit(()=>++observations>=3,()=>0,()=>{pauses++;wakeCancel.Cancel();return Task.FromResult(0);}).GetAwaiter().GetResult();
                    Require(wakeCancel.IsCancellationRequested&&pauses==2&&observations==3,"normal Cancel permits finite helper to exit before caller observes cancellation");
                }
                bool wakeTimedOut=false;try{Integration.WaitForWakeExit(()=>false,()=>13,()=>Task.FromResult(0)).GetAwaiter().GetResult();}catch(TimeoutException){wakeTimedOut=true;}Require(wakeTimedOut,"wake hard deadline remains13s independent of cancellation");
                Integration.WaitForWakeExit(()=>true,()=>99,()=>{throw new InvalidOperationException("No pause after own helper exit");}).GetAwaiter().GetResult();Require(true,"natural helper exit needs no forced termination");
                Require(!Integration.SessionSucceeded(true,true,false,false),"clean pre-native exit cannot claim a presented PC session");
                Require(!Integration.SessionSucceeded(true,true,true,false),"native spawn without Ready cannot claim presentation");
                Require(Integration.SessionSucceeded(true,true,true,true),"passed session with Ready and cleanup succeeds");
                Require(!Integration.SessionSucceeded(false,true,true,true)&&!Integration.SessionSucceeded(true,false,true,true),"presentation cannot hide failure or unknown cleanup");
                Require(System.Runtime.InteropServices.Marshal.SizeOf(typeof(Native.DisplayDevice))==840&&System.Runtime.InteropServices.Marshal.OffsetOf(typeof(Native.DisplayDevice),"DeviceId").ToInt32()==328,"DISPLAY_DEVICEW ABI size and monitor ID offset");
                DisplayChoice selectedMonitor=new DisplayChoice{Name=@"\\.\DISPLAY2",InterfaceId=@"\\?\DISPLAY#SHIFT#stable",X=-2560,Y=2323,Width=1280,Height=720};
                DisplayChoice changedMonitor=new DisplayChoice{Name=@"\\.\DISPLAY2",InterfaceId=@"\\?\DISPLAY#SHIFT#stable",X=-3840,Y=2323,Width=3840,Height=2160};
                DisplayChoice resolvedMonitor=DisplayChoice.ResolveSame(selectedMonitor,new[]{changedMonitor});Require(Object.ReferenceEquals(resolvedMonitor,changedMonitor)&&resolvedMonitor.Bounds=="-3840,2323,3840,2160","same monitor identity resolves current bounds after wake");
                string problemReadingGames;
                Discovery withoutSteam=Discovery.ForList(()=>{throw new InvalidOperationException("closed");},out problemReadingGames);
                Require(withoutSteam.Games.Count==0 && problemReadingGames=="closed","monitor list can refresh while SteamVR is closed without stale games");
                Discovery availableGames=new Discovery();
                Require(Discovery.ForList(()=>availableGames,out problemReadingGames)==availableGames && problemReadingGames==null,"game list retains a good discovery");
                var otherMonitor=new DisplayChoice{Name="other",InterfaceId="other"};
                var monitors=new[]{otherMonitor,changedMonitor};
                Require(DisplayChoice.AfterRefresh(null,monitors)==otherMonitor && DisplayChoice.AfterRefresh(selectedMonitor,monitors)==changedMonitor,"refresh keeps the selected physical monitor and updates its bounds");
                Require(DisplayChoice.AfterRefresh(selectedMonitor,new[]{otherMonitor})==null && DisplayChoice.AfterRefresh(selectedMonitor,new[]{changedMonitor,changedMonitor})==null,"refresh never substitutes a missing or ambiguous monitor");
                bool refusedMonitor=false;try{DisplayChoice.ResolveSame(selectedMonitor,new[]{new DisplayChoice{Name=selectedMonitor.Name,InterfaceId="other"}});}catch(InvalidOperationException){refusedMonitor=true;}Require(refusedMonitor,"same display name with different monitor ID refused");
                refusedMonitor=false;try{DisplayChoice.ResolveSame(selectedMonitor,new[]{new DisplayChoice{Name="other",InterfaceId=selectedMonitor.InterfaceId}});}catch(InvalidOperationException){refusedMonitor=true;}Require(refusedMonitor,"same interface under changed name is not silently rebound");
                refusedMonitor=false;try{DisplayChoice.ResolveSame(selectedMonitor,new[]{changedMonitor,changedMonitor});}catch(InvalidOperationException){refusedMonitor=true;}Require(refusedMonitor,"ambiguous monitor identity refused");
                Rejected(()=>DisplayChoice.ResolveSame(new DisplayChoice{Name=selectedMonitor.Name},new[]{changedMonitor}),"missing monitor interface ID");
                Require(System.Runtime.InteropServices.Marshal.SizeOf(typeof(Native.CurrentDisplayMode))==220&&System.Runtime.InteropServices.Marshal.OffsetOf(typeof(Native.CurrentDisplayMode),"Size").ToInt32()==68&&System.Runtime.InteropServices.Marshal.OffsetOf(typeof(Native.CurrentDisplayMode),"Width").ToInt32()==172&&System.Runtime.InteropServices.Marshal.OffsetOf(typeof(Native.CurrentDisplayMode),"Height").ToInt32()==176,"DEVMODEW public ABI fields match SDK");
                byte[] currentModeBytes=new byte[220];Array.Copy(BitConverter.GetBytes((ushort)220),0,currentModeBytes,68,2);Array.Copy(BitConverter.GetBytes((uint)0x180020),0,currentModeBytes,72,4);Array.Copy(BitConverter.GetBytes(-3840),0,currentModeBytes,76,4);Array.Copy(BitConverter.GetBytes(2323),0,currentModeBytes,80,4);Array.Copy(BitConverter.GetBytes((uint)3840),0,currentModeBytes,172,4);Array.Copy(BitConverter.GetBytes((uint)2160),0,currentModeBytes,176,4);
                System.Runtime.InteropServices.GCHandle currentModePin=System.Runtime.InteropServices.GCHandle.Alloc(currentModeBytes,System.Runtime.InteropServices.GCHandleType.Pinned);Native.CurrentDisplayMode currentMode;
                try{currentMode=(Native.CurrentDisplayMode)System.Runtime.InteropServices.Marshal.PtrToStructure(currentModePin.AddrOfPinnedObject(),typeof(Native.CurrentDisplayMode));}finally{currentModePin.Free();}
                DisplayChoice dpiMonitor=new DisplayChoice{Name=@"\\.\DISPLAY2",InterfaceId="stable",X=-1280,Y=774,Width=1280,Height=720};DisplayChoice.ApplyCurrentPhysical(dpiMonitor,currentMode);Require(dpiMonitor.Bounds=="-3840,2323,3840,2160","physical DEVMODE replaces all virtualized rectangle fields without DPI multiplication");
                Require(dpiMonitor.InterfaceId=="stable"&&dpiMonitor.Name==@"\\.\DISPLAY2","physical bounds do not rebind monitor identity");
                bool physicalRefused=false;Native.CurrentDisplayMode badMode=currentMode;badMode.Fields=0;try{DisplayChoice.ApplyCurrentPhysical(dpiMonitor,badMode);}catch(InvalidOperationException){physicalRefused=true;}Require(physicalRefused,"physical mode missing required fields refused");
                physicalRefused=false;badMode=currentMode;badMode.Width=0;try{DisplayChoice.ApplyCurrentPhysical(dpiMonitor,badMode);}catch(InvalidOperationException){physicalRefused=true;}Require(physicalRefused,"zero physical extent refused");
                physicalRefused=false;badMode=currentMode;badMode.Width=8193;try{DisplayChoice.ApplyCurrentPhysical(dpiMonitor,badMode);}catch(InvalidOperationException){physicalRefused=true;}Require(physicalRefused,"oversized physical extent refused");
                physicalRefused=false;badMode=currentMode;badMode.X=Int32.MaxValue;try{DisplayChoice.ApplyCurrentPhysical(dpiMonitor,badMode);}catch(InvalidOperationException){physicalRefused=true;}Require(physicalRefused,"physical rectangle integer overflow refused");
                string[] inputs={"", "abc", "a b", "a\"b", @"C:\dir with spaces\", @"C:\x\\\", "\\\"", "çã漢字"};
                foreach(string value in inputs) {
                    int argc; IntPtr vector=Native.CommandLineToArgvW("dummy.exe "+Protocol.Quote(value),out argc);
                    try { Require(vector!=IntPtr.Zero && argc==2 && MarshalString(vector,1)==value,"Windows argv roundtrip"); } finally { if(vector!=IntPtr.Zero) Native.LocalFree(vector); }
                }
                Rejected(()=>Protocol.Quote("a\0b"),"NUL");
                string token="01234567-89ab-cdef-0123-456789abcdef";
                Require(Protocol.EventName(token,"heartbeat")==@"Local\PFDM.PCVR."+token+".heartbeat","event name");
                Require(Protocol.EventName(token,"fullscreen")==@"Local\PFDM.PCVR."+token+".fullscreen","presentation event is session-local");
                // The connection line says each thing once; Virtual Desktop adds the SteamVR panel line.
                Require(SessionForm.LinkLine("Steam Link","connected","Steam Link is connected. SteamVR is running with the headset.",false)=="Steam Link is connected. SteamVR is running with the headset.","connected line not repeated");
                Require(SessionForm.LinkLine("Steam Link","preparing the headset","",false)=="Steam Link - preparing the headset","phase alone without detail");
                {
                    string journal=System.IO.Path.Combine(System.IO.Path.GetTempPath(),"pfdm-fullscreen-"+Guid.NewGuid().ToString("N")+".jsonl");
                    try{
                        Require(SessionForm.LastFullscreen(journal)==null,"no journal, no fullscreen state");
                        System.IO.File.WriteAllText(journal,"{\"tick_ms\":1,\"stage\":\"window_created\"}\n{\"tick_ms\":2,\"stage\":\"fullscreen_changed\",\"fullscreen\":true,\"physical_client_pixels\":[1,1]}\n");
                        Require(SessionForm.LastFullscreen(journal)==true,"fullscreen read from the journal");
                        System.IO.File.AppendAllText(journal,"{\"tick_ms\":3,\"stage\":\"fullscreen_changed\",\"fullscreen\":false}\n");
                        Require(SessionForm.LastFullscreen(journal)==false,"the last change wins");
                    } finally { if(System.IO.File.Exists(journal)) System.IO.File.Delete(journal); }
                }
                Require(SessionForm.LinkLine("Virtual Desktop","connected","SteamVR is running.",true)=="Virtual Desktop - connected"+Environment.NewLine+"SteamVR is running."+Environment.NewLine+SessionForm.SteamVrMenuText,"SteamVR menu line, Virtual Desktop");Require(SessionForm.LinkLine("Steam Link","connected","Steam Link is connected.",true)=="Steam Link is connected."+Environment.NewLine+SessionForm.SteamVrMenuText,"SteamVR menu line, Steam Link");
                Rejected(()=>Protocol.EventName(token.ToUpperInvariant(),"ready"),"uppercase token"); Require(Protocol.EventName(token,"oem.heartbeat")==@"Local\PFDM.PCVR."+token+".oem.heartbeat","OEM separate heartbeat"); Rejected(()=>Protocol.EventName(token,"oem.stop"),"no second stop");
                Require(Protocol.Under(@"C:\Steam\steamapps\common\Game\g.exe",@"C:\Steam\steamapps\common"),"common child");
                Require(!Protocol.Under(@"C:\Steam\steamapps\common-other\g.exe",@"C:\Steam\steamapps\common"),"prefix sibling refused");
                Rejected(()=>Protocol.LocalPath(@"\\host\share\g.exe"),"UNC"); Rejected(()=>Protocol.LocalPath(@"C:g.exe"),"drive relative"); Rejected(()=>Protocol.LocalPath("C:\\a\nb.exe"),"newline");
                Dictionary<string,object> goodS=new Dictionary<string,object> { {"passed",true},{"cleanup_confirmed",true},{"hard_timeout",false},{"stop_reason","stop_event"} };
                Dictionary<string,object> goodW=new Dictionary<string,object> { {"passed",true},{"cleanup_confirmed",true},{"acquired_nonnull",2},{"mirror_api_releases",2} };
                Require(Protocol.Evaluate(0,goodS,goodW).Clean,"confirmed result");
                Require(!Protocol.Evaluate(1,goodS,goodW).Clean,"exit nonzero");
                foreach(string key in new string[] {"passed","cleanup_confirmed","hard_timeout"}) { Dictionary<string,object> bad=new Dictionary<string,object>(goodS); bad.Remove(key); Require(!Protocol.Evaluate(0,bad,goodW).Clean,"missing supervisor "+key); }
                Dictionary<string,object> falseW=new Dictionary<string,object>(goodW); falseW["passed"]=false; Require(!Protocol.Evaluate(0,goodS,falseW).Clean,"worker failed");
                Dictionary<string,object> stringW=new Dictionary<string,object>(goodW); stringW["cleanup_confirmed"]="true"; Require(!Protocol.Evaluate(0,goodS,stringW).Clean,"string boolean refused");
                Dictionary<string,object> hard=new Dictionary<string,object>(goodS); hard["hard_timeout"]=true; Require(!Protocol.Evaluate(0,hard,goodW).Clean,"hard timeout");
                Require(Protocol.Evaluate(0,goodS,goodW).Passed && Protocol.Evaluate(0,goodS,goodW).CleanupConfirmed,"success and cleanup independently confirmed");
                Dictionary<string,object> failedS=new Dictionary<string,object>(goodS);failedS["passed"]=false;Dictionary<string,object> failedW=new Dictionary<string,object>(goodW);failedW["passed"]=false;failedW["error"]="Process pin changed/exited or image differs";
                FinalStatus sourceExit=Protocol.Evaluate(1,failedS,failedW);Require(!sourceExit.Passed && !sourceExit.Clean && sourceExit.CleanupConfirmed,"SourceExit failed operation with cleanup proven");
                string sourceText=Protocol.CompletionText(false,sourceExit.CleanupConfirmed,true);Require(sourceText.StartsWith("WARNING") && sourceText.Contains("headset settings restored and resources released") && !sourceText.Contains("DONE"),"SourceExit text attention with restored state");
                Require(sourceExit.Message.Contains("Process pin changed"),"SourceExit reports worker reason");
                foreach(string key in new string[]{"cleanup_confirmed","acquired_nonnull","mirror_api_releases"}){Dictionary<string,object> bad=new Dictionary<string,object>(goodW);bad.Remove(key);Require(!Protocol.Evaluate(0,goodS,bad).CleanupConfirmed,"missing PC cleanup evidence "+key);}
                Dictionary<string,object> unequal=new Dictionary<string,object>(goodW);unequal["mirror_api_releases"]=1;Require(!Protocol.Evaluate(0,goodS,unequal).CleanupConfirmed,"unequal acquired/released unknown");
                Dictionary<string,object> stringRelease=new Dictionary<string,object>(goodW);stringRelease["mirror_api_releases"]="2";Require(!Protocol.Evaluate(0,goodS,stringRelease).CleanupConfirmed,"release string rejected");
                Dictionary<string,object> stringCleanup=new Dictionary<string,object>(goodW);stringCleanup["cleanup_confirmed"]="true";Require(!Protocol.Evaluate(0,goodS,stringCleanup).CleanupConfirmed,"cleanup string rejected");
                Dictionary<string,object> stringSupervisor=new Dictionary<string,object>(goodS);stringSupervisor["cleanup_confirmed"]="true";Require(!Protocol.Evaluate(0,stringSupervisor,goodW).CleanupConfirmed,"supervisor cleanup string rejected");
                Require(!Protocol.Evaluate(0,hard,goodW).CleanupConfirmed,"hard timeout cannot confirm cleanup");
                Dictionary<string,object> noAcquire=new Dictionary<string,object>(goodW);noAcquire["acquired_nonnull"]=0;noAcquire["mirror_api_releases"]=0;Require(Protocol.Evaluate(0,goodS,noAcquire).CleanupConfirmed,"zero acquire cancel confirms zero release");
                Require(Protocol.CompletionText(false,false,true).Contains("could not confirm that all PC resources were released"),"PC unknown remains unknown");
                Require(Protocol.CompletionText(false,true,false).Contains("could not confirm that the headset settings were restored"),"OEM unknown remains unknown");
                Require(Protocol.CompletionText(false,false,false).StartsWith("WARNING") && !Protocol.CompletionText(false,false,false).Contains("DONE"),"both unknown never ready");
                ProcessPin a=new ProcessPin {Pid=1,Creation=ulong.MaxValue,Image=@"C:\a.exe"}, b=new ProcessPin {Pid=2,Creation=2,Image=@"C:\b.exe"}, c=new ProcessPin {Pid=3,Creation=3,Image=@"C:\c.exe"};
                string pins=Protocol.PinText(a,b,c,4); Require(pins.Contains("vrserver.creation_filetime=18446744073709551615\n"),"FILETIME exact integer"); Require(!pins.Contains("\r"),"pin LF");
                Rejected(()=>Protocol.PinText(a,b,a,4),"duplicate PIDs");
                Require(a.Same(new ProcessPin {Pid=1,Creation=ulong.MaxValue,Image=@"c:\A.exe"}),"pin case insensitive"); Require(!a.Same(new ProcessPin {Pid=1,Creation=4,Image=@"C:\a.exe"}),"PID reuse");
                DisplayChoice screen=new DisplayChoice {X=-3840,Y=2323,Width=3840,Height=2160};
                List<string> args=Protocol.Arguments(@"C:\new\pins.txt",@"C:\new\native",screen,60,"2D",true,token,a);
                Require(args.Contains("session") && !args.Contains("--seconds"),"continuous no hidden seconds");
                Require(args.Contains("-3840,2323,3840,2160") && args.Contains("--fullscreen-borderless"),"physical bounds forwarding");
                Require(args.Contains("18446744073709551615"),"GUI FILETIME exact forwarding");
                Require(args[args.IndexOf("--stop-file")+1]==@"C:\new\native\stop.request","stop path owned output");
                Rejected(()=>Protocol.Arguments(@"C:\pins",@"C:\out",screen,29,"2D",false,token,a),"fps below30");
                Rejected(()=>Protocol.Arguments(@"C:\pins",@"C:\out",screen,91,"2D",false,token,a),"fps above90");
                Rejected(()=>Protocol.Arguments(@"C:\pins",@"C:\out",screen,60,"SBS",false,token,a),"unknown view");
                Require(!Protocol.Arguments(@"C:\pins",@"C:\out",screen,90,"3D",false,token,a).Contains("--fullscreen-borderless"),"windowed mode");
                using(SessionRun unstarted=new SessionRun()) { unstarted.Stop(); long deadline=unstarted.StopAt; Require(unstarted.Stopping && deadline>0,"Stop before native spawn"); unstarted.Stop(); Require(unstarted.StopAt==deadline,"Stop absolute origin not renewed"); }
                using(SessionEvents ipc=new SessionEvents()) {
                    Require(!ipc.Fullscreen.WaitOne(0),"fullscreen is inert until requested");ipc.Fullscreen.Set();Require(ipc.Fullscreen.WaitOne(0)&&!ipc.Fullscreen.WaitOne(0),"one fullscreen request is consumed once");
                    Require(!ipc.Ready.WaitOne(0) && !ipc.Stop.WaitOne(0) && !ipc.Progress.WaitOne(0),"events initially false");
                    ipc.Beat(); Require(ipc.Heartbeat.WaitOne(0) && !ipc.Heartbeat.WaitOne(0),"heartbeat autoreset single consumer");
                    Require(ipc.OemHeartbeat.WaitOne(0) && !ipc.OemHeartbeat.WaitOne(0),"OEM heartbeat independent consumer");
                    Require(!ipc.OemReady.WaitOne(0) && !ipc.OemProgress.WaitOne(0),"OEM events initially false");
                    ipc.OemReady.Set(); Require(ipc.OemReady.WaitOne(0) && ipc.OemReady.WaitOne(0) && !ipc.Ready.WaitOne(0),"OEMReady manual separate from PCReady");
                    ipc.Ready.Set(); Require(ipc.Ready.WaitOne(0) && ipc.Ready.WaitOne(0),"ready manual broadcast");
                    ipc.RequestStop(); Require(ipc.Stop.WaitOne(0) && ipc.Stop.WaitOne(0),"stop manual broadcast");
                }
                Dictionary<string,object> goodOem=new Dictionary<string,object>{{"exit_code",0},{"forced_worker",false},{"cleanup_confirmed",true},{"no_worker_started",false}};
                Dictionary<string,object> goodOemWorker=new Dictionary<string,object>{{"exit_code",0},{"cleanup_confirmed",true}};
                Require(Protocol.EvaluateOem(0,goodOem,goodOemWorker).Clean,"OEM confirmed cleanup");
                Require(!Protocol.EvaluateOem(2,goodOem,goodOemWorker).Clean,"OEM process failure");
                foreach(string key in new string[]{"exit_code","forced_worker","cleanup_confirmed"}){Dictionary<string,object> bad=new Dictionary<string,object>(goodOem);bad.Remove(key);Require(!Protocol.EvaluateOem(0,bad,goodOemWorker).Clean,"OEM missing field "+key);}
                Dictionary<string,object> forced=new Dictionary<string,object>(goodOem);forced["forced_worker"]=true;Require(!Protocol.EvaluateOem(0,forced,goodOemWorker).Clean,"OEM forced exit rejected");
                Dictionary<string,object> unclean=new Dictionary<string,object>(goodOemWorker);unclean["cleanup_confirmed"]=false;Require(!Protocol.EvaluateOem(0,goodOem,unclean).Clean,"OEM worker cleanup false");
                Dictionary<string,object> noWorker=new Dictionary<string,object>(goodOem);noWorker["no_worker_started"]=true;Require(Protocol.EvaluateOem(0,noWorker,null).Clean,"OEM cancellation before worker is verified no-op");Require(!Protocol.EvaluateOem(0,goodOem,null).Clean,"missing worker cannot imply cleanup");
                Dictionary<string,object> failedOemSup=new Dictionary<string,object>(goodOem);failedOemSup["exit_code"]=1;Dictionary<string,object> failedOemWorker=new Dictionary<string,object>(goodOemWorker);failedOemWorker["exit_code"]=1;FinalStatus oemFault=Protocol.EvaluateOem(1,failedOemSup,failedOemWorker);Require(!oemFault.Passed&&!oemFault.Clean&&oemFault.CleanupConfirmed,"OEM fault with confirmed cleanup stays attention without recovery");
                Require(!Protocol.EvaluateOem(1,failedOemSup,unclean).CleanupConfirmed,"OEM fault unknown cleanup");
                foreach(string key in new string[]{"cleanup_confirmed","forced_worker","no_worker_started"}){Dictionary<string,object> bad=new Dictionary<string,object>(goodOem);bad.Remove(key);Require(!Protocol.EvaluateOem(0,bad,goodOemWorker).CleanupConfirmed,"OEM cleanup missing strict evidence "+key);}
                Dictionary<string,object> oemString=new Dictionary<string,object>(goodOem);oemString["cleanup_confirmed"]="true";Require(!Protocol.EvaluateOem(0,oemString,goodOemWorker).CleanupConfirmed,"OEM cleanup string rejected");oemString=new Dictionary<string,object>(goodOem);oemString["forced_worker"]="false";Require(!Protocol.EvaluateOem(0,oemString,goodOemWorker).CleanupConfirmed,"OEM forced string rejected");
                Dictionary<string,object> workerString=new Dictionary<string,object>(goodOemWorker);workerString["cleanup_confirmed"]="true";Require(!Protocol.EvaluateOem(0,goodOem,workerString).CleanupConfirmed,"OEM worker cleanup string rejected");
                Require(!Protocol.EvaluateOem(0,forced,goodOemWorker).CleanupConfirmed,"OEM forced worker never confirms cleanup");
                RecoveryGate gate=new RecoveryGate();Require(gate.CanStart(false,false),"new recovery gate permits Start");Require(!gate.CanStart(true,false)&&!gate.CanStart(false,true),"persisted recovery or active intent block Start");gate.Demand();Require(!gate.CanStart(false,false),"failed marker IO cannot reenable Start in memory");
                Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed=true,checks=count,scope="argv/path/result/pin/owned private events, pre-spawn Stop and the OpenXR runtime table with injected readers only; no Form/monitor/process enumeration/runtime/headset" })); return 0;
            } catch(Exception error) { Console.WriteLine(new JavaScriptSerializer().Serialize(new { passed=false,checks=count,error=error.Message })); return 1; }
        }
        private static string MarshalString(IntPtr args,int index) { return System.Runtime.InteropServices.Marshal.PtrToStringUni(System.Runtime.InteropServices.Marshal.ReadIntPtr(args,index*IntPtr.Size)); }
    }
}
