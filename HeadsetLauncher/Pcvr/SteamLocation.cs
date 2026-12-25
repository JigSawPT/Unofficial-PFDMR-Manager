using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
using Microsoft.Win32;

namespace Pfdm.PcvrCandidate {
    // Where Steam and SteamVR are on this PC. Steam comes from the registry (HKCU SteamPath, then
    // HKLM WOW6432Node InstallPath); SteamVR from the libraries in steamapps\libraryfolders.vdf; the old fixed folder is the
    // last answer. Every outside read is a delegate so the self-checks replace it. The Python twin is
    // StandaloneControl/steam_location.py; keep the two in step.
    internal sealed class SteamSources {
        internal Func<string> UserSteamPath, MachineInstallPath;
        internal Func<string,bool> DirectoryExists;
        internal Func<string,bool> FileExists;   // null: not known
        internal Func<string,string> ReadText;   // null when the file is missing or too large
        internal string Fallback=@"C:\Program Files (x86)\Steam";
    }
    internal static class SteamLocation {
        private static string Safe(Func<string> read) { try { return read==null?null:read(); } catch(Exception) { return null; } }
        internal static SteamSources Live() {
            return new SteamSources {
                UserSteamPath=delegate{using(RegistryKey key=Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam")){return key==null?null:key.GetValue("SteamPath") as string;}},
                MachineInstallPath=delegate{using(RegistryKey root=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))using(RegistryKey key=root.OpenSubKey(@"SOFTWARE\WOW6432Node\Valve\Steam")){return key==null?null:key.GetValue("InstallPath") as string;}},
                DirectoryExists=Directory.Exists,
                FileExists=File.Exists,
                ReadText=delegate(string path){if(!File.Exists(path)||new FileInfo(path).Length>512000)return null;return File.ReadAllText(path);},
                Fallback=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),"Steam")
            };
        }
        private static string Usable(string text,SteamSources sources) {
            if(String.IsNullOrWhiteSpace(text))return null;
            try{string path=Protocol.LocalPath(text.Trim().Replace('/','\\'));return sources.DirectoryExists(path)?path:null;}catch(ArgumentException){return null;}
        }
        // The Steam folder: the registry's, else the old fixed folder (even when it is not there).
        internal static string Root(SteamSources sources) {
            string found=Usable(Safe(sources.UserSteamPath),sources)??Usable(Safe(sources.MachineInstallPath),sources)??Usable(sources.Fallback,sources);
            return found??Path.GetFullPath(sources.Fallback);
        }
        // The Steam folder first, then every library named in its libraryfolders.vdf that exists.
        internal static List<string> Libraries(string root,SteamSources sources) {
            List<string> found=new List<string>{root};
            string text=null;try{text=sources.ReadText(Path.Combine(root,@"steamapps\libraryfolders.vdf"));}catch(Exception){}
            if(text==null)return found;
            foreach(Match match in Regex.Matches(text,"\"path\"\\s+\"([^\"]+)\"")) {
                string path=Usable(match.Groups[1].Value.Replace(@"\\",@"\"),sources);
                if(path!=null&&!found.Exists(known=>String.Equals(known.TrimEnd('\\'),path.TrimEnd('\\'),StringComparison.OrdinalIgnoreCase)))found.Add(path);
            }
            return found;
        }
        // The SteamVR folder: the first library where SteamVR itself is, else the first with a folder of that name (a move to another
        // library can leave an old one behind), else the place under Steam itself.
        internal static string SteamVr(string root,SteamSources sources) {
            string named=null;
            foreach(string library in Libraries(root,sources)) {
                string candidate=Path.Combine(library,@"steamapps\common\SteamVR");
                if(!sources.DirectoryExists(candidate))continue;
                if(sources.FileExists!=null&&sources.FileExists(Path.Combine(candidate,@"bin\win64\vrserver.exe")))return candidate;
                named=named??candidate;
            }
            return named??Path.Combine(root,@"steamapps\common\SteamVR");
        }
    }
}
