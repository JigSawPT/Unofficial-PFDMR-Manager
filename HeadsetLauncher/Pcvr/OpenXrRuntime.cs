using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace Pfdm.PcvrCandidate {
 // OpenXR games ask Windows which runtime to load: HKLM\SOFTWARE\Khronos\OpenXR\1 "ActiveRuntime" (64-bit view),
 // unless XR_RUNTIME_JSON is set for the game's process. OpenVR games talk to SteamVR and never read this.
 internal enum OpenXrKind { SteamVR, VirtualDesktop, Other, NoneSet, Unreadable }
 // Every outside read goes through here, so the self-checks can replace each one.
 internal sealed class OpenXrSources {
  internal Func<string> ActiveRuntime;            // the registry value; null when absent; throws when it cannot be read
  internal Func<IList<string>> AvailableRuntimes;  // value names under ...\OpenXR\1\AvailableRuntimes
  internal Func<string,string> Environment;        // XR_RUNTIME_JSON for "Process", "User" or "Machine"
  internal Func<string,bool> FileExists;
  internal Func<string,string> ReadText;
  internal Func<string> OpenVrPaths;               // text of %LOCALAPPDATA%\openvr\openvrpaths.vrpath, or null
  internal Func<string> SteamPath;                 // HKCU\Software\Valve\Steam SteamPath, or null
  internal Func<string> SteamVrFolder;             // machine-wide SteamVR folder (HKLM/libraryfolders.vdf), or null
  internal Func<string> StreamerFolder;            // install folder of Virtual Desktop Streamer (uninstall entry), or null
  internal Func<string> ProgramFiles;
 }
 internal sealed class OpenXrState {
  internal OpenXrKind Kind;internal string Name,Manifest,RegistryValue,Override,Error,SteamVrManifest,VirtualDesktopManifest;
 }
 internal sealed class OpenXrAdvice { internal string Line,Notice,Offer;internal bool Warn;internal bool Warning { get { return Warn; } } }
 internal static class OpenXrRuntime {
  internal const string KeyPath=@"SOFTWARE\Khronos\OpenXR\1",ValueName="ActiveRuntime",Variable="XR_RUNTIME_JSON",SteamVrFile="steamxr_win64.json",VirtualDesktopFile="virtualdesktop-openxr.json",LogName="openxr-runtime-changes.log";
  internal const string SteamVrChoice="steamvr",VirtualDesktopChoice="virtualdesktop";
  // Exit codes of the elevated helper. Only Changed means the registry now holds the new value.
  internal const int Changed=0,Refused=2,NotRecorded=3,WriteFailed=4,NotConfirmed=5;

  internal static bool Same(string a,string b){
   if(String.IsNullOrWhiteSpace(a)||String.IsNullOrWhiteSpace(b))return false;
   try{return String.Equals(Path.GetFullPath(a.Trim()),Path.GetFullPath(b.Trim()),StringComparison.OrdinalIgnoreCase);}catch(Exception){return false;}
  }
  private static string Existing(OpenXrSources s,IEnumerable<string> candidates,string fileName){
   foreach(string candidate in candidates){
    if(String.IsNullOrWhiteSpace(candidate))continue;
    try{string full=Path.GetFullPath(candidate.Trim());if(Path.IsPathRooted(candidate.Trim())&&String.Equals(Path.GetFileName(full),fileName,StringComparison.OrdinalIgnoreCase)&&s.FileExists(full))return full;}catch(Exception){}
   }
   return null;
  }
  private static IList<string> Available(OpenXrSources s){try{return s.AvailableRuntimes()??new string[0];}catch(Exception){return new string[0];}}
  private static string Safe(Func<string> read){try{return read();}catch(Exception){return null;}}
  // SteamVR records its own folders in openvrpaths.vrpath (the Python side reads the same file); then Steam's registry entry; then the OpenXR list.
  internal static string FindSteamVr(OpenXrSources s){
   List<string> candidates=new List<string>();
   string record=Safe(s.OpenVrPaths);
   if(record!=null)try{Dictionary<string,object> paths=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(record);object runtime;
    if(paths!=null&&paths.TryGetValue("runtime",out runtime)&&runtime is System.Collections.IEnumerable&&!(runtime is string))foreach(object folder in (System.Collections.IEnumerable)runtime){string text=folder as string;if(!String.IsNullOrWhiteSpace(text))try{candidates.Add(Path.Combine(text.Trim(),SteamVrFile));}catch(ArgumentException){}}}catch(Exception){}
   string steam=Safe(s.SteamPath);if(!String.IsNullOrWhiteSpace(steam))try{candidates.Add(Path.Combine(steam.Trim().Replace('/','\\'),@"steamapps\common\SteamVR",SteamVrFile));}catch(ArgumentException){}
   string steamVrFolder=s.SteamVrFolder==null?null:Safe(s.SteamVrFolder);if(!String.IsNullOrWhiteSpace(steamVrFolder))try{candidates.Add(Path.Combine(steamVrFolder.Trim(),SteamVrFile));}catch(ArgumentException){}
   candidates.AddRange(Available(s));
   return Existing(s,candidates,SteamVrFile);
  }
  // The Streamer's uninstall entry gives its install folder; then the OpenXR list; then the default folder.
  internal static string FindVirtualDesktop(OpenXrSources s){
   List<string> candidates=new List<string>();
   string folder=Safe(s.StreamerFolder);if(!String.IsNullOrWhiteSpace(folder))try{candidates.Add(Path.Combine(folder.Trim(),"OpenXR",VirtualDesktopFile));}catch(ArgumentException){}
   candidates.AddRange(Available(s));
   string programs=Safe(s.ProgramFiles);if(!String.IsNullOrWhiteSpace(programs))try{candidates.Add(Path.Combine(programs.Trim(),"Virtual Desktop Streamer","OpenXR",VirtualDesktopFile));}catch(ArgumentException){}
   return Existing(s,candidates,VirtualDesktopFile);
  }
  internal static OpenXrState Read(OpenXrSources s){
   OpenXrState state=new OpenXrState{SteamVrManifest=FindSteamVr(s),VirtualDesktopManifest=FindVirtualDesktop(s)};
   string registryError=null;
   try{state.RegistryValue=s.ActiveRuntime();}catch(Exception error){registryError=error.Message;}
   string path=null;
   foreach(string scope in new[]{"Process","User","Machine"}){string value=null;try{value=s.Environment(scope);}catch(Exception){}if(!String.IsNullOrWhiteSpace(value)){state.Override=scope;path=value;break;}}
   if(state.Override==null){if(registryError!=null){state.Kind=OpenXrKind.Unreadable;state.Name="unknown";state.Error=registryError;return state;}path=state.RegistryValue;}
   Classify(state,path,s);return state;
  }
  private static void Classify(OpenXrState state,string path,OpenXrSources s){
   if(String.IsNullOrWhiteSpace(path)){state.Kind=OpenXrKind.NoneSet;state.Name="none set";return;}
   path=path.Trim().Trim('"');state.Manifest=path;string full;
   try{if(!Path.IsPathRooted(path))throw new ArgumentException("not a full path");full=Path.GetFullPath(path);}catch(Exception){state.Kind=OpenXrKind.Unreadable;state.Name="unknown";state.Error="The runtime setting is not a full file path: "+path;return;}
   bool exists=false;try{exists=s.FileExists(full);}catch(Exception){}
   if(!exists){state.Kind=OpenXrKind.Unreadable;state.Name="a runtime file that is missing";state.Error="The runtime file is missing: "+full;return;}
   string name=null;bool valveFlag=false;
   try{string text=s.ReadText(full);if(text==null||text.Length>65536)throw new InvalidDataException("unexpected size");
    Dictionary<string,object> manifest=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(text);object runtime;
    if(manifest==null||!manifest.TryGetValue("runtime",out runtime)||!(runtime is Dictionary<string,object>))throw new InvalidDataException("no runtime entry");
    Dictionary<string,object> entry=(Dictionary<string,object>)runtime;object value;
    if(entry.TryGetValue("name",out value))name=value as string;
    if(entry.TryGetValue("VALVE_runtime_is_steamvr",out value)&&value is bool)valveFlag=(bool)value;
   }catch(Exception error){state.Kind=OpenXrKind.Unreadable;state.Name="unknown";state.Error="The runtime file could not be read: "+full+" ("+error.Message+")";return;}
   if(Same(full,state.SteamVrManifest)||valveFlag||String.Equals(name,"SteamVR",StringComparison.OrdinalIgnoreCase)){state.Kind=OpenXrKind.SteamVR;state.Name="SteamVR";return;}
   if(Same(full,state.VirtualDesktopManifest)||(name!=null&&name.StartsWith("VirtualDesktopXR",StringComparison.OrdinalIgnoreCase))){state.Kind=OpenXrKind.VirtualDesktop;state.Name="Virtual Desktop (VDXR)";return;}
   state.Kind=OpenXrKind.Other;state.Name=Clean(String.IsNullOrWhiteSpace(name)?Path.GetFileName(full):name);
  }
  private static string Clean(string text){
   StringBuilder result=new StringBuilder();foreach(char c in text??"")if(!Char.IsControl(c))result.Append(c);
   string value=result.ToString().Trim();return value.Length==0?"an unnamed runtime":value.Length>40?value.Substring(0,37)+"...":value;
  }
  // The decision table: connection x active runtime -> line, warning and the one button offered (or none).
  internal static OpenXrAdvice Advise(OpenXrState state,bool virtualDesktop){
   OpenXrAdvice advice=new OpenXrAdvice{Line="OpenXR games on this PC use: "+state.Name+(state.Override!=null?" (set by "+Variable+")":"")+"."};
   bool canChange=state.Override==null;
   if(!virtualDesktop){
    if(state.Kind!=OpenXrKind.SteamVR){
     // Steam gives the games it starts XR_RUNTIME_JSON pointing at SteamVR, so a pure
     // OpenXR game (Ghost Town) reached the headset through Steam Link with VDXR left in the registry.
     // Only games started outside Steam still follow the registry; the button stays for them.
     if(canChange&&state.SteamVrManifest!=null){advice.Notice="Games you start from Steam use SteamVR anyway. The button is for OpenXR games you start outside Steam.";advice.Offer=SteamVrChoice;}
     else{advice.Notice="They need SteamVR to reach the headset through Steam Link.";advice.Warn=true;}
    }
   }else if(state.Kind!=OpenXrKind.SteamVR&&state.Kind!=OpenXrKind.VirtualDesktop){
    if(canChange&&state.VirtualDesktopManifest!=null)advice.Offer=VirtualDesktopChoice;
   }
   return advice;
  }
  // The line under the connection status shows only a warning or what the button did; what the
  // button is for goes in its own help, with the runtime in use now.
  internal static bool LineShown(OpenXrAdvice advice,string note){return note!=null||advice.Warning;}
  internal static string SteamVrHelp(OpenXrState state){
   string now=state==null||state.Kind==OpenXrKind.NoneSet||state.Kind==OpenXrKind.Unreadable?"do not reach the headset now":"open in "+state.Name+" now";
   return "Games you start from Steam already reach the headset through Steam Link. OpenXR games you start outside Steam "+now
    +": this makes them open in SteamVR, so they reach the headset too. Windows asks for administrator permission. "
    +"This stays on your PC until you press \"Remove everything the Manager added to this PC\", in the Manager menu.";
  }
  internal static string Target(string choice,OpenXrState state){
   if(choice==SteamVrChoice)return state.SteamVrManifest;if(choice==VirtualDesktopChoice)return state.VirtualDesktopManifest;
   throw new ArgumentException("Unknown OpenXR runtime choice.");
  }
  // The elevated helper writes only a manifest that it found itself, that the window asked for and that exists now.
  internal static string Validate(string choice,string requested,OpenXrState discovered,Func<string,bool> exists){
   string expected=Target(choice,discovered),label=choice==SteamVrChoice?"SteamVR":"Virtual Desktop";
   if(expected==null)throw new ArgumentException(label+"'s OpenXR runtime file was not found on this PC.");
   if(String.IsNullOrWhiteSpace(requested)||!Path.IsPathRooted(requested.Trim()))throw new ArgumentException("The requested runtime file is not a full path.");
   if(!Same(requested,expected))throw new ArgumentException("The requested file is not "+label+"'s OpenXR runtime file on this PC.");
   if(!String.Equals(Path.GetFileName(expected),choice==SteamVrChoice?SteamVrFile:VirtualDesktopFile,StringComparison.OrdinalIgnoreCase))throw new ArgumentException("Unexpected runtime file name.");
   if(!exists(expected))throw new ArgumentException(label+"'s OpenXR runtime file is missing: "+expected);
   return Path.GetFullPath(expected);
  }
  // A runtime file is written into HKLM without asking only when it is in %ProgramFiles%,
  // %ProgramFiles(x86)% or the steamapps folder of a Steam library (libraryfolders.vdf); anywhere else the window shows the path and asks first.
  internal static bool Trusted(string path,IEnumerable<string> roots){
   if(String.IsNullOrWhiteSpace(path)||roots==null)return false;
   try{
    string full=Path.GetFullPath(path.Trim().Trim('"').Replace('/','\\'));
    foreach(string root in roots){
     if(String.IsNullOrWhiteSpace(root))continue;
     string start=Path.GetFullPath(root.Trim().Replace('/','\\')).TrimEnd('\\')+"\\";
     if(full.StartsWith(start,StringComparison.OrdinalIgnoreCase))return true;
    }
   }catch(Exception){}
   return false;
  }
  internal static List<string> TrustedRoots(){
   List<string> roots=new List<string>();
   foreach(string folder in new[]{global::System.Environment.GetFolderPath(global::System.Environment.SpecialFolder.ProgramFiles),global::System.Environment.GetFolderPath(global::System.Environment.SpecialFolder.ProgramFilesX86),global::System.Environment.GetEnvironmentVariable("ProgramW6432")})
    if(!String.IsNullOrWhiteSpace(folder)&&!roots.Contains(folder))roots.Add(folder);
   try{SteamSources steam=SteamLocation.Live();foreach(string library in SteamLocation.Libraries(SteamLocation.Root(steam),steam))roots.Add(Path.Combine(library,"steamapps"));}catch(Exception){}
   return roots;
  }
  internal static string AskPutBackText(string path){
   return "The OpenXR runtime that was set before the Manager changed it is this file:"+global::System.Environment.NewLine+global::System.Environment.NewLine+path+global::System.Environment.NewLine+global::System.Environment.NewLine+
    "It is not in Program Files or in a Steam library. Windows will use it again for every program on this PC. Put it back?";
  }
  internal static string AskText(string path){
   return "Windows will use this file as the OpenXR runtime for every program on this PC:"+global::System.Environment.NewLine+global::System.Environment.NewLine+path+global::System.Environment.NewLine+global::System.Environment.NewLine+
    "It is not in Program Files or in a Steam library. Make it the OpenXR runtime?";
  }
  // Real readers. Reading only; the single write is in SetFromCommandLine.
  internal static OpenXrSources Live(){
   return new OpenXrSources{
    ActiveRuntime=delegate{using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))using(RegistryKey key=root.OpenSubKey(KeyPath)){return key==null?null:key.GetValue(ValueName) as string;}},
    AvailableRuntimes=delegate{using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))using(RegistryKey key=root.OpenSubKey(KeyPath+@"\AvailableRuntimes")){return key==null?(IList<string>)new string[0]:key.GetValueNames();}},
    Environment=delegate(string scope){return global::System.Environment.GetEnvironmentVariable(Variable,(EnvironmentVariableTarget)Enum.Parse(typeof(EnvironmentVariableTarget),scope));},
    FileExists=File.Exists,
    ReadText=delegate(string path){FileInfo info=new FileInfo(path);if(info.Length>65536)throw new InvalidDataException("Runtime file too large");return File.ReadAllText(path);},
    OpenVrPaths=delegate{string file=Path.Combine(global::System.Environment.GetFolderPath(global::System.Environment.SpecialFolder.LocalApplicationData),@"openvr\openvrpaths.vrpath");if(!File.Exists(file)||new FileInfo(file).Length>262144)return null;return File.ReadAllText(file);},
    SteamPath=delegate{using(RegistryKey key=Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam")){return key==null?null:key.GetValue("SteamPath") as string;}},
    SteamVrFolder=delegate{SteamSources steam=SteamLocation.Live();return SteamLocation.SteamVr(SteamLocation.Root(steam),steam);},
    StreamerFolder=delegate{
     using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))
      foreach(string list in new[]{@"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",@"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"})
       using(RegistryKey entries=root.OpenSubKey(list)){if(entries==null)continue;foreach(string id in entries.GetSubKeyNames())using(RegistryKey entry=entries.OpenSubKey(id)){if(entry!=null&&String.Equals(entry.GetValue("DisplayName") as string,"Virtual Desktop Streamer",StringComparison.OrdinalIgnoreCase)){string folder=entry.GetValue("InstallLocation") as string;if(!String.IsNullOrWhiteSpace(folder))return folder;}}}
     return null;},
    ProgramFiles=delegate{return global::System.Environment.GetFolderPath(global::System.Environment.SpecialFolder.ProgramFiles);}
   };
  }
  internal static OpenXrState ReadSystem(){return Read(Live());}
  // Whether the key and the value are there before the Manager writes (the removal deletes a key it created).
  internal static void ReadPresence(out bool keyExisted,out bool valueExisted,out string previous){
   using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))using(RegistryKey key=root.OpenSubKey(KeyPath)){keyExisted=key!=null;object raw=key==null?null:key.GetValue(ValueName);valueExisted=raw!=null;previous=raw as string;}
  }
  // Records the revert receipt in the unelevated user's %LOCALAPPDATA% (so standard accounts using Over-the-Shoulder UAC
  // keep their receipt visible to Remove everything), and rolls it back cleanly if elevation is declined or does not confirm.
  internal static int ExecuteWithUserReceipt(string changesFile,bool keyExisted,bool valueExisted,string previous,string target,Func<int> elevate,out bool cancelled){
   cancelled=false;
   bool hadFile=File.Exists(changesFile);byte[] priorBytes=null;
   try{if(hadFile)priorBytes=File.ReadAllBytes(changesFile);PFDMHeadset.PcChanges.RecordOpenXr(changesFile,keyExisted,valueExisted,previous,target);}
   catch(Exception){return NotRecorded;}
   int code=-1;
   try{code=elevate();}
   catch(System.ComponentModel.Win32Exception error){if(error.NativeErrorCode==1223)cancelled=true;}
   catch(Exception){}
   if(cancelled||code!=Changed){
    try{
     if(hadFile&&priorBytes!=null)File.WriteAllBytes(changesFile,priorBytes);
     else if(!hadFile&&File.Exists(changesFile)){
      File.Delete(changesFile);
      string dir=Path.GetDirectoryName(Path.GetFullPath(changesFile));
      if(!String.IsNullOrEmpty(dir)&&Directory.Exists(dir)&&Directory.GetFileSystemEntries(dir).Length==0)Directory.Delete(dir);
     }
    }catch(Exception){}
   }
   return code;
  }
  internal static string LogFile(string stateFolder){return Path.Combine(stateFolder,LogName);}
  private static void Record(string stateFolder,object entry){
   Directory.CreateDirectory(stateFolder);
   File.AppendAllText(LogFile(stateFolder),new JavaScriptSerializer().Serialize(entry)+Environment.NewLine,new UTF8Encoding(false));
  }
  private static void TryRecord(string stateFolder,object entry){try{Record(stateFolder,entry);}catch(Exception){}}
  private static string Now(){return DateTime.UtcNow.ToString("O",CultureInfo.InvariantCulture);}
  // PFDMHeadset.exe --set-openxr-runtime steamvr|virtualdesktop "<manifest>", started by the PC VR window with the "runas" verb.
  // Writes exactly one value: ActiveRuntime under HKLM\SOFTWARE\Khronos\OpenXR\1 (64-bit view). The previous value is saved in
  // the state folder's log here; %LOCALAPPDATA%\PFDM Manager\pc-changes.json is written by the unelevated caller (ExecuteWithUserReceipt).
  internal static int SetFromCommandLine(string choice,string requested,string stateFolder,bool askedAndConfirmed=false){
   OpenXrSources sources=Live();OpenXrState now=Read(sources);string target;
   try{target=Validate(choice,requested,now,sources.FileExists);}
   catch(ArgumentException error){TryRecord(stateFolder,new{utc=Now(),result="refused",choice=choice,requested=requested,reason=error.Message});return Refused;}
   // A file anywhere else is written only after the person was shown its path and said yes (the window passes --confirmed then).
   if(!askedAndConfirmed&&!Trusted(target,TrustedRoots())){TryRecord(stateFolder,new{utc=Now(),result="refused",choice=choice,requested=requested,reason="The file is not in Program Files or a Steam library and the person was not asked."});return Refused;}
   string previous;bool keyExisted,valueExisted;
   try{ReadPresence(out keyExisted,out valueExisted,out previous);}catch(Exception error){TryRecord(stateFolder,new{utc=Now(),result="refused",choice=choice,reason="The current setting could not be read: "+error.Message});return Refused;}
   try{Record(stateFolder,new{utc=Now(),result="about_to_write",key=@"HKLM\"+KeyPath,value=ValueName,previous=previous,target=target});}catch(Exception){return NotRecorded;}
   try{
    using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))
    using(RegistryKey key=root.CreateSubKey(KeyPath,RegistryKeyPermissionCheck.ReadWriteSubTree))key.SetValue(ValueName,target,RegistryValueKind.String);
   }catch(Exception error){TryRecord(stateFolder,new{utc=Now(),result="write_failed",previous=previous,target=target,reason=error.Message});return WriteFailed;}
   string after=Safe(sources.ActiveRuntime);bool confirmed=Same(after,target);
   TryRecord(stateFolder,new{utc=Now(),result=confirmed?"changed":"not_confirmed",previous=previous,now=after});
   return confirmed?Changed:NotConfirmed;
  }
 }
}
