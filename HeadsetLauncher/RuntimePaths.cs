using System;
using System.Collections.Generic;
using System.IO;
using System.Collections;
using System.Security.Cryptography;
using System.Web.Script.Serialization;

namespace PFDMHeadset
{
    internal static class RuntimePaths
    {
        internal static string AppFolder {
            get { return Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory); }
        }

        internal static string PythonExecutable {
            get {
                string root = Path.GetFullPath(Path.Combine(AppFolder, ".."));
                string config = Path.Combine(root, "local", "config.json");
                if (File.Exists(config)) {
                    Dictionary<string, object> values;
                    try {
                        values = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(config));
                    } catch (Exception error) {
                        throw new InvalidOperationException("Cannot read local/config.json. Correct the local configuration before starting headset control.", error);
                    }
                    object configured;
                    if (values != null && values.TryGetValue("PythonExecutable", out configured)) {
                        string portable = VerifiedPrivatePython(root);
                        if (portable != null) return portable;
                        string executable = configured as string;
                        if (String.IsNullOrWhiteSpace(executable) || !Path.IsPathRooted(executable) || !File.Exists(executable))
                            throw new InvalidOperationException("PythonExecutable in local/config.json must name an existing Python executable using an absolute path.");
                        return Path.GetFullPath(executable);
                    }
                }
                return DefaultPythonExecutable;
            }
        }

        // The verified app-local interpreter wins over an old absolute config
        // path after moving the folder. This never rewrites identity/config.
        internal static string VerifiedPrivatePython(string root) {
            try {
                var json=new JavaScriptSerializer {MaxJsonLength=32*1024*1024};
                var manifest=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime.json")));
                var state=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,@".tools\portable-runtime-state.json")));
                Dictionary<string,object> expected=null,receipt=null;
                foreach(Dictionary<string,object> item in (IEnumerable)manifest["archives"])if(Convert.ToString(item["name"])=="python")expected=item;
                foreach(Dictionary<string,object> item in (IEnumerable)state["archives"])if(Convert.ToString(item["name"])=="python")receipt=item;
                if(expected==null||receipt==null||Convert.ToString(expected["sha256"])!=Convert.ToString(receipt["sha256"])||Convert.ToString(expected["version"])!=Convert.ToString(receipt["version"]))return null;
                foreach(string relative in new[]{".tools/python/python.exe",".tools/python/python312.dll"}) {
                    Dictionary<string,object> match=null;
                    foreach(Dictionary<string,object> file in (IEnumerable)receipt["files"])if(Convert.ToString(file["path"])==relative)match=file;
                    if(match==null)return null;
                    string path=Path.Combine(root,relative.Replace('/',Path.DirectorySeparatorChar));
                    if(!File.Exists(path)||new FileInfo(path).Length!=Convert.ToInt64(match["bytes"]))return null;
                    using(var stream=File.OpenRead(path))using(var sha=SHA256.Create())
                        if(!String.Equals(BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", ""),Convert.ToString(match["sha256"]),StringComparison.OrdinalIgnoreCase))return null;
                }
                return Path.GetFullPath(Path.Combine(root,@".tools\python\python.exe"));
            }catch(IOException){return null;}catch(ArgumentException){return null;}catch(InvalidOperationException){return null;}catch(KeyNotFoundException){return null;}catch(InvalidCastException){return null;}catch(FormatException){return null;}
        }

        internal static string RecoveryPythonExecutable {
            get {
                // RESET must retain a working fallback if optional setup is malformed.
                try { return PythonExecutable; }
                catch (InvalidOperationException) { return DefaultPythonExecutable; }
            }
        }

        internal static string DefaultPythonExecutable {
            get {
                string root = Path.GetFullPath(Path.Combine(AppFolder, ".."));
                var candidates = new List<string>();
                candidates.Add(Path.Combine(root, ".tools", "python", "python.exe"));
                candidates.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                            "Programs", "Python", "Python312", "python.exe"));
                foreach (string entry in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)) {
                    string folder = entry.Trim().Trim('"');
                    if (folder.Length == 0 || !Path.IsPathRooted(folder)) continue;
                    // Store aliases can open a Windows prompt instead of Python.
                    if (String.Equals(Path.GetFileName(folder.TrimEnd(Path.DirectorySeparatorChar)), "WindowsApps", StringComparison.OrdinalIgnoreCase)) continue;
                    try { candidates.Add(Path.Combine(folder, "python.exe")); }
                    catch (ArgumentException) { continue; }
                }
                foreach (string candidate in candidates) if (File.Exists(candidate)) return Path.GetFullPath(candidate);
                throw new FileNotFoundException("Python was not found. Install Python 3.12 or set PythonExecutable in local/config.json.");
            }
        }
    }
}
