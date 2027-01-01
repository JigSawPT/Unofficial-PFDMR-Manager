using System;
using System.Collections.Generic;
using System.IO;
using System.Web.Script.Serialization;

namespace PFDMHeadset {
    internal enum FirstUseStopResult { Pending, Restored, Unconfirmed }
    // The launcher callback keeps observing its own session. The guide only polls the task;
    // closing a modal guide must never await a helper or discard its unfinished cleanup.
    internal sealed class FirstUseStopCheck {
        readonly Func<System.Threading.Tasks.Task<bool>> stop;
        System.Threading.Tasks.Task<bool> pending;
        bool attempted;
        internal FirstUseStopCheck(Func<System.Threading.Tasks.Task<bool>> callback) {stop=callback;}
        internal FirstUseStopResult Observe() {
            if(!attempted) {
                attempted=true;
                try {pending=stop();}
                catch(Exception) {return FirstUseStopResult.Unconfirmed;}
            }
            if(pending==null)return FirstUseStopResult.Unconfirmed;
            if(!pending.IsCompleted)return FirstUseStopResult.Pending;
            if(pending.IsFaulted) {pending.Exception.Handle(delegate {return true;});return FirstUseStopResult.Unconfirmed;}
            if(pending.IsCanceled)return FirstUseStopResult.Unconfirmed;
            return pending.Result?FirstUseStopResult.Restored:FirstUseStopResult.Unconfirmed;
        }
    }

    // Pure state/text model. No Forms, processes, transport, input or device calls.
    internal sealed class FirstUseModel {
        internal readonly Dictionary<string,object> Content;
        internal readonly Stack<string> History=new Stack<string>();
        internal Dictionary<string,object> Facts=new Dictionary<string,object>();
        internal string Screen="welcome", Choice, Issue, Detail;
        internal bool ImagePainted, Restored, MirrorStarted;
        internal bool Another;   // the person is setting up a headset other than the one this Manager knows
        internal FirstUseModel(string path) { Content=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(path)); }
        internal static Dictionary<string,object> Map(object value) { return value as Dictionary<string,object>; }
        internal static string Text(Dictionary<string,object> value,string key) { object result;return value!=null&&value.TryGetValue(key,out result)?Convert.ToString(result):""; }
        internal static bool Flag(Dictionary<string,object> value,string key) { object result;return value!=null&&value.TryGetValue(key,out result)&&result is bool&&(bool)result; }
        internal string Serial { get { string configured=Text(Facts,"configured_serial");return configured.Length>0?configured:Text(Facts,"serial"); } }
        // A firmware this build was not tested on is still set up: setup uses no VR runtime contract.
        internal bool FirmwareRead { get { return Flag(Facts,"supported_firmware")||Flag(Facts,"untested_firmware"); } }
        internal bool UsbVerified { get { return Flag(Facts,"usb_serial_confirmed")&&FirmwareRead; } }
        internal bool WifiVerified { get { return Flag(Facts,"wifi_confirmed")&&FirmwareRead&&Serial.Length>0; } }
        internal bool OtherDevice { get { object value;return Facts.TryGetValue("looks_like_headset",out value)&&value is bool&&!(bool)value; } }
        internal bool UsbAbsent { get { return Text(Facts,"usb")=="absent"; } }
        internal void Go(string screen) { if(Screen!=screen) { History.Push(Screen);Screen=screen; } }
        internal void Choose(string choice) { if(choice!="yes"&&choice!="no"&&choice!="unsure")throw new ArgumentException("Unknown first-use choice.");Another=false;Choice=choice;Go(choice=="no"?"developer":"checking"); }
        internal void Apply(Dictionary<string,object> facts) {
            Facts=facts;Detail=null;
            string code=Text(facts,"code");
            // Wi-Fi has confirmed the configured headset and its own cable is away: another device on a cable is not this
            // headset's business. The USB path still refuses a different headset.
            bool wifiPath=code=="wrong_usb"&&WifiVerified&&Text(facts,"configured_serial").Length>0&&UsbAbsent;
            if(!wifiPath&&(code=="multiple_usb"||code=="wrong_usb"||code=="unsupported_firmware"||code=="identity_failed")) { Fail(code,null);return; }
            if(Screen=="issue"&&CheckIssue(Issue))LeaveIssue();   // what the check complained about is gone: go on where it stopped
            if(Screen=="checking") {
                if(WifiVerified&&Text(Facts,"configured_serial").Length>0)Go(UsbAbsent?"image":"disconnect");
                else if(UsbVerified)Go("serial");
                else if(Text(Facts,"usb")=="unauthorized")Go("authorization");
                else Go("developer");
            }
            // "Yes" in a copy that does not know its headset yet (a new folder) went to the cable
            // steps with no word. Say why, and name the way without a cable. Nothing is matched to a headset without a check.
            if(Screen=="developer"&&Choice=="yes"&&Text(Facts,"configured_serial").Length==0&&UsbAbsent)Detail=Common("new_copy","en");
        }
        // Another headset is on the cable: from here on it is looked at as in a new copy. Nothing is saved before the person confirms its serial.
        internal bool CanUseAnother { get { return Screen=="issue"&&Issue=="wrong_usb"; } }
        internal void UseAnother() {
            if(!CanUseAnother)throw new InvalidOperationException("No other headset is on the cable.");
            Another=true;Issue=null;Detail=null;Facts=new Dictionary<string,object>();
            History.Clear();History.Push("welcome");Screen="checking";
        }
        internal void Fail(string issue,string detail) { Issue=issue;Detail=detail;Go("issue"); }
        static bool CheckIssue(string issue) { return issue=="multiple_usb"||issue=="wrong_usb"||issue=="unsupported_firmware"||issue=="identity_failed"||issue=="probe_failed"; }
        /// <summary>Back to the page the problem interrupted, as Check again promises.</summary>
        internal void LeaveIssue() {
            if(Screen!="issue")return;
            Issue=null;Detail=null;Screen=History.Count>0?History.Pop():"checking";
        }
        internal void ObservePicture(bool painted) { ImagePainted=ImagePainted||painted; }
        internal bool CanContinue {
            get {
                switch(Screen) {
                    case "developer":return true; // Human action; never reported as a detected preference.
                    case "usb":return Text(Facts,"usb")!="absent"&&Text(Facts,"usb").Length>0;
                    case "authorization":case "serial":return UsbVerified;
                    case "wifi":return WifiVerified;
                    case "disconnect":case "wifi_check":return UsbAbsent&&WifiVerified;
                    case "image":return ImagePainted;
                    case "finish":return Restored;
                    default:return false;
                }
            }
        }
        internal void Next() {
            if(!CanContinue)throw new InvalidOperationException("This screen has not been confirmed.");
            switch(Screen) {
                case "developer":Go("usb");break;
                case "usb":Go(UsbVerified?"serial":"authorization");break;
                case "authorization":Go("serial");break;
                case "serial":Go("wifi");break;
                case "wifi":Go("disconnect");break;
                case "disconnect":Go("wifi_check");break;
                case "wifi_check":Go("image");break;
                case "image":if(!Restored)throw new InvalidOperationException("Close the owned test first.");Go("finish");break;
            }
        }
        internal void Back() {
            // Initial checking is automatic, not a human step. Re-entering it
            // from Back would immediately route to the same fallback again.
            if(History.Count>0)Screen=History.Pop();
            if(Screen=="checking"&&History.Count>0)Screen=History.Pop();
        }
        internal string Common(string key,string language) { return Text(Map(Map(Content["common"])[key]),language); }
        internal string Fill(string text,string language) {
            string issue="";object value;
            if(Issue!=null&&Map(Content["issues"]).TryGetValue(Issue,out value))issue=Text(Map(value),language);
            return text.Replace("{issue}",issue).Replace("{serial}",Serial.Length>0?Serial:"—")
                .Replace("{firmware}",Text(Facts,"firmware")).Replace("{endpoint}",Text(Facts,"wifi_endpoint"))
                .Replace("{model}",Text(Facts,"model").Length>0?Text(Facts,"model"):"—");
        }
        // The cable works and the headset has shown its question for a while, and nobody answered: say where it is and how to get it again.
        internal bool AskedInVain(bool delayed) { return Screen=="authorization"&&delayed&&!CanContinue&&Text(Facts,"usb")=="unauthorized"; }
        internal string Status(string language,bool delayed) {
            if(Detail!=null)return Detail;
            if(Screen=="welcome"||Screen=="issue")return "";
            if(Screen=="developer")return Common("developer_gap",language);
            // A phone allowed on this PC was taken for the headset with a check mark. It is only said: the person decides.
            if((Screen=="usb"||Screen=="serial")&&OtherDevice)return Fill(Common("other_device",language),language);
            if(CanContinue)return Common("verified",language);
            if(Screen=="image")return Common("image_waiting",language);
            if(Screen=="wifi"&&UsbVerified)return Common("wifi_waiting",language);
            // These two pages come after the cable has done its work: what can be missing here is Wi-Fi, or unplugging the cable.
            if(Screen=="disconnect"||Screen=="wifi_check")return Common(WifiVerified?"disconnect_waiting":"wifi_not_detected",language);
            // The headset is on the cable and its question is open inside it: the cable is fine.
            if(AskedInVain(delayed))return Common("authorization_missing",language);
            if(Screen=="authorization"&&(!delayed||Text(Facts,"usb")=="unauthorized"))return Common("authorization_waiting",language);
            return Common(delayed?"not_detected":"waiting",language);
        }
        // The line while a check goes on for long. Only the cable page is about the cable.
        internal string LongCheck(string language) { return Common(Screen=="usb"?"not_detected":"still_checking",language); }
        internal string Progress(string language) {
            return Common(Screen=="issue"?"progress_issue":"progress",language).Replace("{step}",Text(Map(Content["stages"]),Screen));
        }
        internal Dictionary<string,object> View(string language) {
            var page=Map(Map(Map(Content["screens"])[Screen])[language]);
            var lines=new List<string>();foreach(object line in (System.Collections.IEnumerable)page["lines"])lines.Add(Fill(Convert.ToString(line),language));
            return new Dictionary<string,object>{{"screen",Screen},{"title",page["title"]},{"lines",lines.ToArray()},
                {"can_continue",CanContinue},{"can_back",History.Count>0},{"choice",Choice},{"issue",Issue},
                {"developer_path_verified",Text(Facts,"firmware")=="D3_4.7.0.191"},{"detail",Detail??""},{"status",Status(language,true)},{"progress",Progress(language)},
                {"note",Common(Screen=="developer"||Screen=="finish"?"developer_gap":"permission_note",language)}};
        }
    }

    internal static class FirstUseEvidence {
        internal static bool Painted(Dictionary<string,object> report,string serial) {
            if(report==null||String.IsNullOrWhiteSpace(serial))return false;
            object value;
            var connection=report.TryGetValue("transport",out value)?FirstUseModel.Map(value):null;
            var paint=report.TryGetValue("window_paint",out value)?FirstUseModel.Map(value):null;
            int count;string kind=FirstUseModel.Text(connection,"kind");
            return FirstUseModel.Text(connection,"serial")==serial&&
                (kind=="Wi-Fi"||kind=="WiFi")&&FirstUseModel.Text(connection,"endpoint").Length>0&&
                Int32.TryParse(FirstUseModel.Text(paint,"painted"),out count)&&count>0;
        }
    }

    internal static class FirstUseState {
        internal static string Marker(string appFolder) { return Path.Combine(appFolder,@"state\first-use.json"); }
        // Shared read with brief retries so a transient AV/concurrent read on startup does not falsely reopen the setup guide.
        private static string ReadAllTextShared(string path) {
            for(int attempt=0;;attempt++) {
                try {
                    using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
                    using(var reader=new StreamReader(stream,System.Text.Encoding.UTF8,true))
                        return reader.ReadToEnd();
                } catch(FileNotFoundException) { throw; }
                  catch(DirectoryNotFoundException) { throw; }
                  catch(IOException) { if(attempt>=3)throw; System.Threading.Thread.Sleep(50); }
                  catch(UnauthorizedAccessException) { if(attempt>=3)throw; System.Threading.Thread.Sleep(50); }
            }
        }
        internal static bool Needs(string appFolder,bool testMode) {
            if(testMode)return false;
            try {
                var json=new JavaScriptSerializer();var marker=json.Deserialize<Dictionary<string,object>>(ReadAllTextShared(Marker(appFolder)));
                var profile=json.Deserialize<Dictionary<string,object>>(ReadAllTextShared(Path.Combine(appFolder,@"..\local\config.json")));
                return FirstUseModel.Text(marker,"schema")!="1"||FirstUseModel.Text(profile,"SchemaVersion")!="1"||
                    !FirstUseModel.Flag(marker,"completed")||!FirstUseModel.Flag(marker,"image_painted")||!FirstUseModel.Flag(marker,"restoration_confirmed")||
                    !System.Text.RegularExpressions.Regex.IsMatch(FirstUseModel.Text(marker,"serial"),@"^[A-Za-z0-9._-]{1,80}$")||
                    FirstUseModel.Text(marker,"serial")!=FirstUseModel.Text(profile,"HeadsetSerial");
            }catch(Exception){return true;}
        }
        internal static void Complete(string appFolder,FirstUseModel model) {
            if(model.Screen!="finish"||!model.ImagePainted||!model.Restored||!model.WifiVerified)throw new InvalidOperationException("First-use checks are incomplete.");
            string path=Marker(appFolder);Directory.CreateDirectory(Path.GetDirectoryName(path));
            string payload=new JavaScriptSerializer().Serialize(new {schema=1,completed=true,serial=model.Serial,image_painted=true,restoration_confirmed=true,utc=DateTime.UtcNow.ToString("o")});
            string tmp=path+".tmp";
            File.WriteAllText(tmp,payload,new System.Text.UTF8Encoding(false));
            if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path);
        }
    }
}
