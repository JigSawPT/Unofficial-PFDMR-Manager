using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace PFDMHeadset {
    internal sealed class PortablePreparation {
        readonly object sync=new object();PortablePreparationProcess owned;bool cancelled;
        internal void Cancel(){lock(sync){cancelled=true;if(owned!=null)owned.Cancel();}}
        internal void Run(string root,bool offline,Action<Dictionary<string,object>> progress) {
            string shell=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),@"WindowsPowerShell\v1.0\powershell.exe");
            var args=new List<string>{"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",Path.Combine(root,@".tools\Prepare-PortableRuntime.ps1"),"-Root",root};if(offline)args.Add("-Offline");
            using(var child=new PortablePreparationProcess(shell,args.ToArray(),root)) {
                lock(sync){owned=child;if(cancelled)child.Cancel();}
                var errors=new StringBuilder();var json=new JavaScriptSerializer();string line;
                try {
                    while((line=child.Reader.ReadLine())!=null) {
                        Dictionary<string,object> message=null;
                        try {message=json.Deserialize<Dictionary<string,object>>(line);}catch(ArgumentException){}
                        if(message!=null&&message.ContainsKey("stage")){if(progress!=null)progress(message);}
                        else errors.AppendLine(line);
                    }
                    int code=child.Wait();lock(sync){if(cancelled)throw new OperationCanceledException();}
                    if(code!=0)throw new InvalidOperationException(errors.Length>0?errors.ToString().Trim():"App tools could not be prepared. Check the connection and try again.");
                    if(!PortableRuntime.Prepared(root))throw new InvalidOperationException("Some app tools are damaged. Press the \"Prepare tools\" button to repair them.");
                }finally{lock(sync){owned=null;}}
            }
        }
    }
    internal static class PortableRuntime {
        internal static string Root(string appFolder){return Path.GetFullPath(Path.Combine(appFolder,".."));}
        internal static string Hash(string path){using(var file=File.OpenRead(path))using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();}
        internal static bool Prepared(string root) {
            try {
                var json=new JavaScriptSerializer {MaxJsonLength=32*1024*1024};
                var ready=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime-ready.json")));
                if(ready==null)return false;
                if(!String.Equals(Convert.ToString(ready["root"]),Path.GetFullPath(root),StringComparison.OrdinalIgnoreCase)||Convert.ToString(ready["manifest_sha256"])!=Hash(Path.Combine(root,@".tools\portable-runtime.json")))return false;
                if(Convert.ToString(ready["schema"])!="1"||Convert.ToString(ready["state_sha256"])!=Hash(Path.Combine(root,@".tools\portable-runtime-state.json")))return false;
                var manifest=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime.json")));
                var state=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime-state.json")));
                if(manifest==null||state==null)return false;
                var receipts=new Dictionary<string,Dictionary<string,object>>();
                foreach(Dictionary<string,object> item in (IEnumerable)state["archives"])receipts.Add(Convert.ToString(item["name"]),item);
                foreach(Dictionary<string,object> item in (IEnumerable)manifest["archives"]) {
                    Dictionary<string,object> receipt;
                    // A component that is downloaded on first use (PyAV, FFmpeg, apk-tools) may be absent: the Manager opens without it and the
                    // features that need it say so. A receipt that exists is still checked in full.
                    if(!receipts.TryGetValue(Convert.ToString(item["name"]),out receipt)){if(DownloadOnFirstUse(item))continue;return false;}
                    if(Convert.ToString(item["sha256"])!=Convert.ToString(receipt["sha256"])||Convert.ToString(item["version"])!=Convert.ToString(receipt["version"]))return false;
                    var files=new Dictionary<string,Dictionary<string,object>>(StringComparer.OrdinalIgnoreCase);
                    foreach(Dictionary<string,object> file in (IEnumerable)receipt["files"]) {
                        string relative=Convert.ToString(file["path"]),path=Path.GetFullPath(Path.Combine(root,relative));
                        if(!path.StartsWith(Path.GetFullPath(root)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)||!File.Exists(path)||new FileInfo(path).Length!=Convert.ToInt64(file["bytes"]))return false;
                        files.Add(relative,file);
                    }
                    foreach(string required in (IEnumerable)item["required"]) {
                        string relative=Convert.ToString(item["destination"])+"/"+required;Dictionary<string,object> file;
                        if(!files.TryGetValue(relative,out file)||!String.Equals(Hash(Path.Combine(root,relative)),Convert.ToString(file["sha256"]),StringComparison.OrdinalIgnoreCase))return false;
                    }
                }
                return RuntimePaths.VerifiedPrivatePython(root)!=null&&File.Exists(Path.Combine(root,@".tools\pcvr-session-launcher-candidate\candidate-oem\oem-reference.json"));
            }catch(IOException){return false;}catch(ArgumentException){return false;}catch(InvalidOperationException){return false;}catch(KeyNotFoundException){return false;}catch(InvalidCastException){return false;}catch(FormatException){return false;}
        }
        // A new version unzipped over the old one changes files that PC VR Direct checks against the list made at the first
        // preparation ("A program file is not the one this installation was set up with"). The list is made again once for
        // each version of the Manager; a file changed at any other time is still refused.
        internal static bool RefreshAfterUpdate(string root) {return RefreshAfterUpdate(root,RuntimePaths.VerifiedPrivatePython(root));}
        internal static bool RefreshAfterUpdate(string root,string python) {
            try {
                string app=Path.Combine(root,@"HeadsetLauncher\PFDMHeadset.dll"),mark=Path.Combine(root,@".tools\portable-runtime-ready.json");
                string script=Path.Combine(root,@".tools\pcvr-session-launcher-candidate\candidate-oem\write-oem-reference.py");
                if(python==null||!File.Exists(app)||!File.Exists(script))return false;
                var json=new JavaScriptSerializer();var ready=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(mark));
                if(ready==null)return false;
                string now=Hash(app);object before;
                if(ready.TryGetValue("app_sha256",out before)&&Convert.ToString(before)==now)return false;
                using(var child=new PortablePreparationProcess(python,new[]{"-E","-s","-B",script},root)) {
                    while(child.Reader.ReadLine()!=null){}
                    if(child.Wait()!=0)return false;
                }
                ready["app_sha256"]=now;
                string whole=mark+"."+Guid.NewGuid().ToString("N")+".tmp";
                try {File.WriteAllText(whole,json.Serialize(ready),new UTF8Encoding(false));File.Replace(whole,mark,null);}finally {File.Delete(whole);}
                return true;
            }catch(IOException){return false;}catch(UnauthorizedAccessException){return false;}catch(ArgumentException){return false;}
            catch(InvalidOperationException){return false;}catch(System.ComponentModel.Win32Exception){return false;}
        }
        // portable-runtime.json marks PyAV, FFmpeg and apk-tools download_on_first_use: the offline package does not carry them.
        internal static bool DownloadOnFirstUse(Dictionary<string,object> item){
            object flag;return item.TryGetValue("download_on_first_use",out flag)&&flag is bool&&(bool)flag;
        }
        // The names of the first-use components whose files are not in this folder (empty when all are here).
        internal static List<string> MissingFirstUse(string root) {
            var missing=new List<string>();
            try {
                var manifest=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime.json")));
                foreach(Dictionary<string,object> item in (IEnumerable)manifest["archives"]) {
                    if(!DownloadOnFirstUse(item))continue;
                    var required=(ArrayList)item["required"];
                    string dest=Convert.ToString(item["destination"]).Replace('/',Path.DirectorySeparatorChar);
                    bool absent=required.Count==0;
                    foreach(string req in required)if(!File.Exists(Path.Combine(root,dest,req.Replace('/',Path.DirectorySeparatorChar)))){absent=true;break;}
                    if(absent)missing.Add(Convert.ToString(item["name"]));
                }
            }catch(IOException){}catch(ArgumentException){}catch(KeyNotFoundException){}catch(InvalidCastException){}catch(FormatException){}
            return missing;
        }
        // Set by other programs on some PCs: they would point the private Python at another one, or make Java write an
        // extra line that reads as an error. Cleared for this Manager and what it starts, never in Windows.
        internal static readonly string[] OtherProgramsVariables={"PYTHONHOME","PYTHONPATH","PYTHONSTARTUP","PYTHONSAFEPATH","TCL_LIBRARY","TK_LIBRARY","JAVA_TOOL_OPTIONS","_JAVA_OPTIONS","JDK_JAVA_OPTIONS"};
        internal static void ConfigureEnvironment(string root) {
            if(RuntimePaths.VerifiedPrivatePython(root)==null)throw new InvalidOperationException("Some app tools are damaged. Press the \"Prepare tools\" button to repair them.");
            foreach(string name in OtherProgramsVariables)Environment.SetEnvironmentVariable(name,null,EnvironmentVariableTarget.Process);
            // The person's own Python of the same version keeps its packages where the private one also looks, and first.
            Environment.SetEnvironmentVariable("PYTHONNOUSERSITE","1",EnvironmentVariableTarget.Process);
            string prefix=String.Join(";",new[]{Path.Combine(root,@".tools\python"),Path.Combine(root,@".tools\ffmpeg\bin"),Path.Combine(root,@".tools\android\platform-tools"),Path.Combine(root,@".tools\scrcpy-win64-v5.0.1")})+";";
            string current=Environment.GetEnvironmentVariable("PATH")??"";
            if(!current.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))Environment.SetEnvironmentVariable("PATH",prefix+current,EnvironmentVariableTarget.Process);
        }
        internal static int PrepareHeadless(string appFolder,bool offline) {
            string root=Root(appFolder);
            try {
                new PortablePreparation().Run(root,offline,delegate(Dictionary<string,object> message){Console.WriteLine(new JavaScriptSerializer().Serialize(message));});
                ConfigureEnvironment(root);Console.WriteLine("{\"prepared\":true,\"device_calls\":0,\"window_created\":false}");return 0;
            }catch(Exception error){Console.Error.WriteLine(error.Message);return 1;}
        }
    }
}
