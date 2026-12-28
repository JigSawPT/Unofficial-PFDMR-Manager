using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal static class HumanReset {
        [DllImport("user32.dll",SetLastError=true)] static extern bool ClipCursor(IntPtr rectangle);
        // The last session ended without putting everything back and left no reservation (its own close ran but
        // reported problems, or it never finished): reopening the Manager says so once.
        // A successful Take back after it, or a session older than a day, needs no warning.
        // Every session of the last day is looked at, newest first, not only the newest one;
        // an older session that left something changed was forgotten as soon as a later one ended cleanly.
        static bool SessionRecovered(string folder) {
            string path=Path.Combine(folder,"takeback-recovered.json");
            if(!File.Exists(path))return false;
            try {
                var marker=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(path));
                if(marker==null)return false;
                object pending;
                if(marker.TryGetValue("pending",out pending)&&pending is System.Collections.ArrayList&&((System.Collections.ArrayList)pending).Count>0)return false;
                return true;
            } catch(IOException) { return false; } catch(UnauthorizedAccessException) { return false; } catch(ArgumentException) { return false; } catch(InvalidOperationException) { return false; }
        }
        internal const double LeftoverHours=24*14;
        // reset_control.nothing_left: earlier versions also said this after an ordinary stop on a low battery.
        private static bool NothingLeft(System.Collections.ArrayList errors) {
            foreach(object e in errors)if(!Convert.ToString(e).StartsWith("Owner restoration is unconfirmed",StringComparison.Ordinal))return false;
            return true;
        }
        internal static string UnfinishedSession(string folder) {
            try {
                string state=Path.Combine(folder,"state");
                if(!Directory.Exists(state)||File.Exists(Path.Combine(state,"headset-reserva.json")))return null;
                var sessions=new List<DirectoryInfo>();
                // A view-only mirror of PC VR that was killed left its port and helper on the headset
                // and the Manager reopened READY; Take back already cleans guest-mirror-* (reset_control.py), so the warning looks there too.
                foreach(string pattern in new[]{"standalone-*","guest-mirror-*"})foreach(DirectoryInfo d in new DirectoryInfo(state).GetDirectories(pattern))if(File.Exists(Path.Combine(d.FullName,"session.json")))sessions.Add(d);
                sessions.Sort(delegate(DirectoryInfo x,DirectoryInfo y){return y.LastWriteTimeUtc.CompareTo(x.LastWriteTimeUtc);});
                var takenBack=new List<DateTime>();
                foreach(string reset in Directory.GetFiles(state,"reset-*.json")){
                    try{
                        var r=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(reset));object ok;
                        if(r!=null&&r.TryGetValue("success",out ok)&&ok is bool&&(bool)ok)takenBack.Add(File.GetLastWriteTimeUtc(reset));
                    } catch(ArgumentException) {} catch(InvalidOperationException) {}
                }
                foreach(DirectoryInfo last in sessions){
                    try{
                        string report=Path.Combine(last.FullName,"session.json");DateTime written=File.GetLastWriteTimeUtc(report);
                        double hours=(DateTime.UtcNow-written).TotalHours;
                        if(hours>LeftoverHours)continue;       // reset_control.unconfirmed_sessions
                        bool done=false;foreach(DateTime when in takenBack)if(when>=written){done=true;break;}
                        if(done||SessionRecovered(last.FullName))continue;
                        var s=new JavaScriptSerializer{MaxJsonLength=int.MaxValue}.Deserialize<Dictionary<string,object>>(File.ReadAllText(report));object value;
                        if(s==null)continue;
                        if(!s.ContainsKey("ended"))return "The last session did not finish.";
                        if(s.TryGetValue("cleanup_errors",out value)&&value is System.Collections.ArrayList&&((System.Collections.ArrayList)value).Count>0&&(hours<=24||!NothingLeft((System.Collections.ArrayList)value)))return "The last session ended with a problem: "+Convert.ToString(((System.Collections.ArrayList)value)[0]);
                    } catch(ArgumentException) {} catch(InvalidOperationException) {}
                }
            } catch(IOException) {} catch(UnauthorizedAccessException) {} catch(ArgumentException) {} catch(InvalidOperationException) {}
            return null;
        }
        internal static bool UnfinishedSessionCheck() {
            string root=Path.Combine(Path.GetTempPath(),"pfdm-unfinished-"+Guid.NewGuid().ToString("N"));string state=Path.Combine(root,"state");
            try {
                Directory.CreateDirectory(Path.Combine(state,"standalone-a"));string report=Path.Combine(state,"standalone-a","session.json");
                File.WriteAllText(report,"{\"ended\":\"x\",\"cleanup_errors\":[]}");bool clean=UnfinishedSession(root)==null;
                File.WriteAllText(report,"{\"started\":\"x\"}");bool unfinished=UnfinishedSession(root)=="The last session did not finish.";
                File.WriteAllText(report,"{\"ended\":\"x\",\"cleanup_errors\":[\"hands: lost\"]}");bool problem=UnfinishedSession(root)=="The last session ended with a problem: hands: lost";
                File.WriteAllText(Path.Combine(state,"headset-reserva.json"),"{}");bool held=UnfinishedSession(root)==null;File.Delete(Path.Combine(state,"headset-reserva.json"));
                // Days later: still told, except the owner's own exit alone.
                File.SetLastWriteTimeUtc(report,DateTime.UtcNow.AddDays(-5));bool daysLater=UnfinishedSession(root)!=null;
                File.WriteAllText(report,"{\"ended\":\"x\",\"cleanup_errors\":[\"Owner restoration is unconfirmed; inspect owner/result.json.\"]}");File.SetLastWriteTimeUtc(report,DateTime.UtcNow.AddDays(-5));bool ownerOnly=UnfinishedSession(root)==null;
                File.WriteAllText(report,"{\"started\":\"x\"}");File.SetLastWriteTimeUtc(report,DateTime.UtcNow.AddDays(-15));bool tooOld=UnfinishedSession(root)==null;
                if(!daysLater||!ownerOnly||!tooOld)return false;
                File.WriteAllText(report,"{\"ended\":\"x\",\"cleanup_errors\":[\"hands: lost\"]}");
                System.Threading.Thread.Sleep(20);File.WriteAllText(Path.Combine(state,"reset-a.json"),"{\"success\":true}");bool takenBack=UnfinishedSession(root)==null;
                // An older session that did not finish still warns when a newer one ended cleanly.
                File.Delete(Path.Combine(state,"reset-a.json"));File.WriteAllText(report,"{\"started\":\"x\"}");
                System.Threading.Thread.Sleep(20);Directory.CreateDirectory(Path.Combine(state,"standalone-b"));
                File.WriteAllText(Path.Combine(state,"standalone-b","session.json"),"{\"ended\":\"x\",\"cleanup_errors\":[]}");
                bool older=UnfinishedSession(root)=="The last session did not finish.";
                string marker=Path.Combine(state,"standalone-a","takeback-recovered.json");
                File.WriteAllText(marker,"{\"utc\":\"x\",\"pending\":[\"hands\"]}");
                bool stillPending=UnfinishedSession(root)=="The last session did not finish.";
                File.WriteAllText(marker,"{\"utc\":\"x\",\"pending\":[]}");
                bool autoRecovered=UnfinishedSession(root)==null;
                System.Threading.Thread.Sleep(20);Directory.CreateDirectory(Path.Combine(state,"guest-mirror-a"));File.WriteAllText(Path.Combine(state,"guest-mirror-a","session.json"),"{\"started\":\"x\",\"guest_mirror\":true}");
                bool guest=UnfinishedSession(root)=="The last session did not finish.";
                return clean&&unfinished&&problem&&held&&takenBack&&older&&stillPending&&autoRecovered&&guest;
            } catch(Exception) { return false; } finally { try { Directory.Delete(root,true); } catch(Exception) {} }
        }
        internal static string InterruptedSession(string folder) {
            string state=Path.Combine(folder,"state");
            string reservation=Path.Combine(state,"headset-reserva.json");
            if(!File.Exists(reservation))return null;
            try {
                var record=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(reservation));
                object project,name;
                if(record!=null && record.TryGetValue("projeto",out project) && "PDFM_MANAGER".Equals(project) &&
                   record.TryGetValue("sessao",out name) && name is string && Regex.IsMatch((string)name,@"\Astandalone-[0-9a-f]{32}\z") &&
                   File.Exists(Path.Combine(state,(string)name,"owner","parent-exited.json"))) return (string)name;
            } catch(IOException) {} catch(UnauthorizedAccessException) {} catch(ArgumentException) {} catch(InvalidOperationException) {}
            return null;
        }
        // quiet: put back only what a dead session changed, without waking the headset or opening Home.
        internal static string Request(string folder,string stopFile,string runFolder,string interrupted=null,bool usbSelected=false,bool quiet=false) {
            if(interrupted==null && !ClipCursor(IntPtr.Zero))throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            if(interrupted==null)interrupted=InterruptedSession(folder);
            string result=Path.Combine(folder,"state","reset-"+Guid.NewGuid().ToString("N")+".json");
            Directory.CreateDirectory(Path.GetDirectoryName(result));
            string args="-B "+LauncherForm.Quote(Path.Combine(folder,"StandaloneControl","reset_control.py"))+" --result-file "+LauncherForm.Quote(result);
            if(!String.IsNullOrEmpty(stopFile))args+=" --stop-file "+LauncherForm.Quote(stopFile);
            if(!String.IsNullOrEmpty(runFolder))args+=" --run-folder "+LauncherForm.Quote(runFolder);
            if(interrupted!=null)args+=" --recover-session "+LauncherForm.Quote(interrupted);
            if(quiet)args+=" --quiet";
            ProcessStartInfo info=new ProcessStartInfo { FileName=RuntimePaths.RecoveryPythonExecutable,Arguments=args,
                WorkingDirectory=folder,UseShellExecute=false,CreateNoWindow=true };
            // After an interrupted session the buttons that change the connection are blocked, so the cable is used when it is in.
            ConnectionEnv.Apply(info,usbSelected||interrupted!=null);
            using(Process.Start(info)) {}
            return result;
        }
    }

    // A dedicated message pump keeps the emergency shortcut independent of
    // both the Play window and a blocked launcher UI thread.
    internal sealed class ResetHotKey : IDisposable {
        [StructLayout(LayoutKind.Sequential)] struct Point { public int X,Y; }
        [StructLayout(LayoutKind.Sequential)] struct Message { public IntPtr Hwnd;public uint Id;public UIntPtr WParam;public IntPtr LParam;public uint Time;public Point Point;public uint Private; }
        [DllImport("user32.dll",SetLastError=true)] static extern bool RegisterHotKey(IntPtr hwnd,int id,uint modifiers,uint key);
        [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr hwnd,int id);
        [DllImport("user32.dll")] static extern int GetMessage(out Message message,IntPtr hwnd,uint min,uint max);
        [DllImport("user32.dll")] static extern bool PostThreadMessage(uint thread,uint message,UIntPtr wp,IntPtr lp);
        [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
        readonly System.Threading.Thread thread;uint threadId;readonly Action reset;readonly Action<bool> registered;
        internal ResetHotKey(Action action,Action<bool> ready) {reset=action;registered=ready;thread=new System.Threading.Thread(Run);thread.IsBackground=true;thread.Start();}
        void Run() {
            threadId=GetCurrentThreadId();bool ok=RegisterHotKey(IntPtr.Zero,0x5046,0x4003,0x79);registered(ok);
            try {Message message;while(GetMessage(out message,IntPtr.Zero,0,0)>0)if(message.Id==0x312 && message.WParam.ToUInt64()==0x5046)try{reset();}catch { }}
            finally {if(ok)UnregisterHotKey(IntPtr.Zero,0x5046);}
        }
        public void Dispose(){if(threadId!=0)PostThreadMessage(threadId,0x12,UIntPtr.Zero,IntPtr.Zero);}
    }

    internal sealed class RecoveryPanel : PFDMHeadset.Shown.Form {
        [DllImport("user32.dll",SetLastError=true)] static extern bool ClipCursor(IntPtr rectangle);
        readonly string folder;
        readonly Func<string> stopSignal,runFolder;
        readonly Func<bool> preferUsb;
        readonly Label status=new Label();
        readonly JavaScriptSerializer json=new JavaScriptSerializer();
        readonly Timer monitor=new Timer { Interval=500 };
        string waitingRun;
        string resetResult;
        bool busy;

        readonly Func<Size,int,Size> fitPage;
        internal Size FitPage(Size page,int available) => fitPage(page,available);

        internal RecoveryPanel(string appFolder,Func<string> currentStop,Func<string> currentRun)
            : this(appFolder,currentStop,currentRun,null) { }

        internal RecoveryPanel(string appFolder,Func<string> currentStop,Func<string> currentRun,Func<bool> preferUsb) {
            folder=appFolder;stopSignal=currentStop;runFolder=currentRun;this.preferUsb=preferUsb;
            Text="SOS · Unofficial PFDMR Manager";StartPosition=FormStartPosition.CenterParent;
            ClientSize=new Size(820,330);MinimumSize=new Size(720,360);Font=Theme.Font(10F, FontStyle.Regular);
            BackColor=Theme.Page;Theme.Minimizable(this);MaximizeBox=false;
            TableLayoutPanel layout=new TableLayoutPanel { Dock=DockStyle.Fill,Padding=new Padding(18),ColumnCount=1,RowCount=3 };
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,62));layout.RowStyles.Add(new RowStyle(SizeType.Absolute,156));layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            Label help=new Label { Dock=DockStyle.Fill,Text="Recovery controls work even if the control window is stuck.\nTake back headset control ends anything still running from this PC and asks the headset to open Home. Stop and restore everything ends only this Manager's session.",ForeColor=Theme.Ink };
            TableLayoutPanel actions=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=3,RowCount=3 };
            for(int column=0;column<3;column++)actions.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100F/3));
            for(int row=0;row<3;row++)actions.RowStyles.Add(new RowStyle(SizeType.Percent,100F/3));
            Button reset=Add(actions,"Take back headset control",delegate { ResetControl(); });actions.SetColumnSpan(reset,3);
            Add(actions,"Release mouse",delegate { ReleaseMouse();bool active=!String.IsNullOrEmpty(stopSignal());status.Text=active ? "Mouse released in Windows. The session stays connected." : "Mouse released in Windows. No Manager session is active."; });
            Add(actions,"Back",async delegate { await Run("back"); });
            Add(actions,"Home",async delegate { await Run("home"); });
            Add(actions,"Recenter headset view",async delegate { await Run("recenter"); });
            Add(actions,"Close current app",async delegate { await Run("close-app"); });
            Add(actions,"Stop and restore everything",delegate { StopSession(); });
            // Keep the emergency action in full view even at the largest text size.
            fitPage=(page,available)=>{
                float scale=Theme.Scale(this);
                bool narrow=available<page.Width;
                int columns=narrow?2:3;
                actions.SuspendLayout();
                actions.SetColumnSpan(reset,columns);
                actions.ColumnCount=columns;
                actions.RowCount=1+6/columns;
                actions.ColumnStyles.Clear();
                actions.RowStyles.Clear();
                for(int i=0;i<columns;i++)actions.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100F/columns));
                for(int i=0;i<actions.RowCount;i++)actions.RowStyles.Add(new RowStyle(SizeType.Percent,100F/actions.RowCount));
                actions.ResumeLayout(true);
                layout.RowStyles[0].Height=(narrow?110:62)*scale;
                layout.RowStyles[1].Height=actions.RowCount*52*scale;
                return narrow ? new Size(Math.Max(available,(int)Math.Ceiling(520*scale)),(int)Math.Ceiling(448*scale)) : page;
            };
            status.Dock=DockStyle.Fill;status.Text="Choose an action.";
            layout.Controls.Add(help,0,0);layout.Controls.Add(actions,0,1);layout.Controls.Add(status,0,2);Controls.Add(layout);
            Theme.Window(this);Theme.Apply(this);Theme.Button(reset,Theme.Kind.Danger);status.ForeColor=Theme.Muted;HoverHelp.Apply(this);
            monitor.Tick+=delegate { CheckStop(); };monitor.Start();
            FormClosed+=delegate { monitor.Stop();monitor.Dispose(); };
        }
        Button Add(Control target,string text,EventHandler click) {
            Button button=new Button { Text=text,Dock=DockStyle.Fill,Margin=new Padding(0,0,10,8) };
            button.Click+=delegate(object sender,EventArgs args) { try {click(sender,args);} catch(Exception ex) {status.Text="SOS failed: "+ex.Message;} };target.Controls.Add(button);return button;
        }
        void ResetControl() {resetResult=HumanReset.Request(folder,stopSignal(),runFolder(),null,preferUsb!=null && preferUsb());status.Text="Mouse released. Take back headset control is stopping helpers and restoring normal headset control…";}
        void ReleaseMouse() {
            if(!ClipCursor(IntPtr.Zero))throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        }
        void StopSession() {
            try {
                ReleaseMouse();string path=stopSignal();
                if(String.IsNullOrEmpty(path)){status.Text="Mouse released. This launcher has no active session to stop.";return;}
                waitingRun=runFolder();File.WriteAllText(path,DateTimeOffset.UtcNow.ToString("o"),Encoding.UTF8);
                status.Text="Stop requested and mouse released. Waiting for restoration confirmation…";
            } catch(Exception ex) { status.Text="Could not request shutdown: "+ex.Message; }
        }
        void CheckStop() {
            if(!String.IsNullOrEmpty(resetResult) && File.Exists(resetResult)) {
                try {
                    var report=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(File.ReadAllText(resetResult,Encoding.UTF8));
                    object ended;if(report.TryGetValue("ended",out ended)) {
                        status.Text=Convert.ToBoolean(report["success"]) ?
                            (report.ContainsKey("interrupted_session") ? "Previous headset settings restored." : "Headset control taken back: tracking and the presence sensor are back on, hand tracking is as it was before, and Home was requested.") :
                            "Taking back headset control needs checking. See "+resetResult;
                        resetResult=null;
                    }
                } catch(IOException) {} catch(ArgumentException) {}
            }
            if(String.IsNullOrEmpty(waitingRun))return;
            string path=Path.Combine(waitingRun,"result.json");if(!File.Exists(path))return;
            try {
                var report=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(File.ReadAllText(path,Encoding.UTF8));
                object clean;bool restored=report.TryGetValue("clean",out clean) && Convert.ToBoolean(clean);
                status.Text=restored ? "Session ended; restoration confirmed by the report." : "Session ended with restoration unconfirmed. See the session log.";
                waitingRun=null;
            } catch(IOException) { } catch(ArgumentException) { }
        }
        async Task Run(string action) {
            if(busy){status.Text="Waiting for the previous SOS command. Release mouse and Stop remain available.";return;}
            busy=true;
            try {
                ReleaseMouse();status.Text="Sending command to the headset…";
                bool usb=preferUsb!=null && preferUsb();
                string output=await Task.Run(delegate {
                    ProcessStartInfo info=new ProcessStartInfo {
                        FileName=RuntimePaths.RecoveryPythonExecutable,
                        Arguments="-B "+LauncherForm.Quote(Path.Combine(folder,"StandaloneControl","recovery.py"))+" --action "+action,
                        WorkingDirectory=folder,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
                        StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
                    };
                    ConnectionEnv.Apply(info,usb);
                    using(Process process=Process.Start(info)) {
                        Task<string> stdout=process.StandardOutput.ReadToEndAsync(),stderr=process.StandardError.ReadToEndAsync();
                        if(!process.WaitForExit(75000)){process.Kill();throw new IOException("The SOS command timed out.");}
                        string result=stdout.Result;
                        Directory.CreateDirectory(Path.Combine(folder,"state"));
                        File.WriteAllText(Path.Combine(folder,"state","sos-last-result.json"),json.Serialize(new { action=action,utc=DateTimeOffset.UtcNow.ToString("o"),exit_code=process.ExitCode,output=result,error=stderr.Result }),Encoding.UTF8);
                        return result;
                    }
                });
                var reply=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(output);
                if(!(bool)reply["success"]) {
                    // A short reason from the helper is what the person needs; anything long or technical stays in the SOS log.
                    object why;string reason=reply.TryGetValue("error",out why) ? Convert.ToString(why).Trim() : "";
                    status.Text=reason.Length>0 && reason.Length<=140 && reason.IndexOf('\n')<0 ? reason : "The headset did not confirm the command. Check the connection; details are in the SOS log.";return;
                }
                bool hasSession=!String.IsNullOrEmpty(stopSignal());
                status.Text=action=="close-app" ? "App closure confirmed." :
                    action=="home" ? "Home pressed in the headset." : action=="back" ? "Back pressed in the headset." :
                    hasSession ? "Sent to the headset." : "Sent to the headset (no picture window is open to see it).";
            } catch(Exception ex) { status.Text="SOS failed: "+ex.Message; }
            finally {busy=false;}
        }
    }
}
