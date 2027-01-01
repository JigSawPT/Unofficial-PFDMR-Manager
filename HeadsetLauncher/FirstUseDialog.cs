using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal sealed class FirstUseDialog : PFDMHeadset.Shown.Form {
        readonly string appFolder;
        readonly FirstUseModel model;
        readonly Func<Action<string>,Task<Dictionary<string,object>>> pair;
        readonly Func<IWin32Window,bool> pairByCode;
        readonly Action<IWin32Window> checkSteamLink;
        readonly Action beginMirror;
        readonly Func<string,bool> mirrorPainted;
        readonly Func<Task<bool>> closeMirror;
        FirstUseStopCheck mirrorStop;
        FirstUseStopResult lastStop;
        string stopDestination;
        readonly Label title=new Label(), progress=new Label(), body=new Label(), state=new Label(), note=new Label();
        readonly FlowLayoutPanel actions=new FlowLayoutPanel();
        readonly RowStyle actionRow;
        readonly int actionHeight;

        internal Size FitPage(Size page,int available) {
            float scale=Theme.Scale(this);
            bool narrow=available<page.Width;
            actions.WrapContents=narrow;
            actionRow.Height=(float)Math.Round(actionHeight*scale*(narrow?2:1));
            if(!narrow)return page;
            // Keep the three answers together and allow pairing by code below.
            return new Size(Math.Max(available,(int)Math.Ceiling(550*scale)),
                page.Height+(int)Math.Ceiling(actionHeight*scale));
        }
        readonly Button back=new Button(), check=new Button(), next=new Button();
        readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer {Interval=1500};
        readonly ToolTip tips=new ToolTip();
        bool busy,allowClose,reading;
        internal Task PendingOperation {get;private set;}
        internal string LastOperation {get;private set;}
        internal Dictionary<string,object> LastOperationReply {get;private set;}
        internal string LastOperationFailure {get;private set;}
        string actionsScreen;
        DateTime waitingSince=DateTime.UtcNow;
        internal FirstUseDialog(string folder,Func<Action<string>,Task<Dictionary<string,object>>> pairing,
                Action startTest,Func<string,bool> painted,Func<Task<bool>> stopTest) : this(folder,pairing,startTest,painted,stopTest,null) {}
        // pairingByCode: opens the Wi-Fi pairing-by-code window over this guide and says whether it paired; null leaves the button out.
        internal FirstUseDialog(string folder,Func<Action<string>,Task<Dictionary<string,object>>> pairing,
                Action startTest,Func<string,bool> painted,Func<Task<bool>> stopTest,Func<IWin32Window,bool> pairingByCode) : this(folder,pairing,startTest,painted,stopTest,pairingByCode,null) {}
        // steamLinkCheck: opens "Check Steam Link" over the last page; null leaves the button out.
        internal FirstUseDialog(string folder,Func<Action<string>,Task<Dictionary<string,object>>> pairing,
                Action startTest,Func<string,bool> painted,Func<Task<bool>> stopTest,Func<IWin32Window,bool> pairingByCode,Action<IWin32Window> steamLinkCheck) {
            checkSteamLink=steamLinkCheck;appFolder=folder;model=new FirstUseModel(Path.Combine(folder,@"FirstUse\content.json"));
            pair=pairing;pairByCode=pairingByCode;beginMirror=startTest;mirrorPainted=painted;closeMirror=stopTest;
            mirrorStop=new FirstUseStopCheck(closeMirror);
            var layout=FirstUseModel.Map(model.Content["layout"]);
            Text=model.Common("window","en");ClientSize=new Size(Convert.ToInt32(layout["width"]),Convert.ToInt32(layout["height"]));MinimumSize=Size;MaximizeBox=false;Theme.Minimizable(this);
            StartPosition=FormStartPosition.CenterParent;AutoScaleMode=AutoScaleMode.Dpi;Theme.Window(this);
            var table=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=7,Padding=new Padding(Convert.ToInt32(layout["padding"]))};
            foreach(string key in new[]{"title","progress","body","status","actions","note","footer"})table.RowStyles.Add(new RowStyle(SizeType.Absolute,Convert.ToInt32(layout[key])));
            title.Font=Theme.Font(20,FontStyle.Bold);progress.ForeColor=Theme.Muted;body.Font=Theme.Font(12,FontStyle.Regular);
            state.ForeColor=Theme.Good;note.ForeColor=Theme.Muted;note.Font=Theme.Font(9,FontStyle.Regular);
            int row=0;foreach(Control control in new Control[]{title,progress,body,state,actions,note}) {control.Dock=DockStyle.Fill;table.Controls.Add(control,0,row++);}
            actionRow=table.RowStyles[table.GetRow(actions)];
            actionHeight=Convert.ToInt32(layout["actions"]);
            actions.WrapContents=false;
            var footer=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=3};footer.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,160));footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));footer.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,180));
            foreach(Button button in new[]{back,check,next}) {button.Dock=DockStyle.Fill;button.Margin=new Padding(4,4,4,4);}
            back.Text=model.Common("back","en");check.Text=model.Common("check","en");next.Text=model.Common("continue","en");
            footer.Controls.Add(back,0,0);footer.Controls.Add(check,1,0);footer.Controls.Add(next,2,0);table.Controls.Add(footer,0,6);Controls.Add(table);
            Theme.Button(next,Theme.Kind.Primary);Theme.Button(back,Theme.Kind.Secondary);Theme.Button(check,Theme.Kind.Secondary);Theme.Apply(this);
            Theme.Tip(tips);
            SetHelp(back,model.Common("back_help","en"));
            SetHelp(check,model.Common("check_help","en"));
            SetHelp(next,model.Common("continue_help","en"));
            back.Click+=async delegate {if(busy||stopDestination!=null)return;if(!StopFor("back"))return;model.Back();waitingSince=DateTime.UtcNow;Render();await Check();};
            check.Click+=async delegate {if(busy||stopDestination!=null)return;if(!model.CanUseAnother)model.LeaveIssue();await Check();};next.Click+=async delegate {await Continue();};
            timer.Tick+=async delegate {if(busy||reading) {if(busy&&reading&&DateTime.UtcNow-waitingSince>TimeSpan.FromSeconds(12))state.Text=model.LongCheck("en");return;}await Check(true);};Shown+=delegate {Render();timer.Start();};
            FormClosing+=delegate(object sender,FormClosingEventArgs e) {
                if(allowClose)return;timer.Stop();
                // Cancellation never marks setup complete. The launcher retains its session and RESET/SOS,
                // including an unresolved stop/restoration, so a modal guide must not trap recovery.
                StopTest();allowClose=true;
            };
            FormClosed+=delegate {timer.Dispose();tips.Dispose();};Render();
        }
        // For --interface-preview: the page of one screen, without a headset.
        internal void PreviewScreen(string screen) {model.Go(screen);actionsScreen=null;Render();}
        void Render() {
            var view=model.View("en");title.Text=Convert.ToString(view["title"]);progress.Text=Convert.ToString(view["progress"]);
            body.Text=String.Join(Environment.NewLine,(string[])view["lines"]);
            state.Text=model.Status("en",DateTime.UtcNow-waitingSince>TimeSpan.FromSeconds(12));
            state.ForeColor=model.Screen=="issue"||model.Screen=="developer"||model.AskedInVain(DateTime.UtcNow-waitingSince>TimeSpan.FromSeconds(12))?Theme.Accent:model.CanContinue?Theme.Good:Theme.Muted;
            note.Text=model.Common(model.Screen=="developer"||model.Screen=="finish"?"developer_gap":"permission_note","en");  // no "put the headset on" once setup is done
            back.Enabled=!busy&&stopDestination==null&&model.History.Count>0;check.Enabled=!busy&&stopDestination==null&&model.Screen!="welcome"&&model.Screen!="finish";
            next.Enabled=!busy&&stopDestination==null&&model.CanContinue;
            string actionKey=model.Screen+(model.MirrorStarted?"-started":"")+(model.CanUseAnother?"-another":"");
            if(actionsScreen!=actionKey) {
            actionsScreen=actionKey;while(actions.Controls.Count>0)actions.Controls[0].Dispose();
            if(model.Screen=="welcome") {
                foreach(string choice in new[]{"yes","no","unsure"}) {
                    string value=choice;AddAction(model.Common(choice,"en"),async delegate {model.Choose(value);waitingSince=DateTime.UtcNow;Render();await Check();},model.Common("choice_help","en"));
                }
                // A person with no cable need not leave the guide to pair by code.
                if(pairByCode!=null)AddAction(model.Common("pair_code","en"),async delegate {await PairByCode();},model.Common("pair_code_help","en"));
            }
            else if(model.Screen=="usb")AddAction(model.Common("driver","en"),delegate {InstallDriver();},model.Common("driver_help","en"));
            else if(model.Screen=="authorization")AddAction(model.Common("ask_again","en"),async delegate {await AskAgain();},model.Common("ask_again_help","en"));
            else if(model.Screen=="finish"&&checkSteamLink!=null)AddAction(model.Common("steam_link","en"),delegate {checkSteamLink(this);},model.Common("steam_link_help","en"));
            else if(model.CanUseAnother)AddAction(model.Common("another","en"),async delegate {model.UseAnother();waitingSince=DateTime.UtcNow;Render();await Check();},model.Common("another_help","en"));
            else if(model.Screen=="wifi")AddAction(model.Common("pair","en"),async delegate {await Pair();},model.Common("pair_help","en"));
            else if(model.Screen=="image"&&!model.MirrorStarted)AddAction(model.Common("mirror","en"),delegate {
                try {model.ImagePainted=false;model.Restored=false;beginMirror();mirrorStop=new FirstUseStopCheck(closeMirror);model.MirrorStarted=true;Render();}catch(Exception error){model.Fail("probe_failed",error.Message);Render();}
            },model.Common("mirror_help","en"));
            }
            foreach(Control control in actions.Controls)control.Enabled=!busy;
            if(driverNote!=null&&model.Screen=="usb"&&!model.CanContinue&&!busy)state.Text=driverNote;
        }
        // "No cable? Pair by code" opens the pairing-by-code window that already exists, over this guide. When it paired, the guide goes on
        // as if the person had answered "Not sure": it checks the connection, and the picture comes next. Cancelled, the first question stays.
        async Task PairByCode() {
            if(allowClose||IsDisposed||busy||model.Screen!="welcome"||pairByCode==null)return;
            busy=true;Render();bool paired=false;
            try {paired=pairByCode(this);}
            catch(Exception error) {busy=false;if(!allowClose&&!IsDisposed){model.Fail("wifi_failed",error.Message);Render();}return;}
            busy=false;
            if(allowClose||IsDisposed)return;
            if(!paired) {Render();return;}
            model.Choose("unsure");waitingSince=DateTime.UtcNow;Render();await Check();
        }
        // The question may have been dismissed, or gone with the screen. Asking the cable to start over makes the headset show it again.
        async Task AskAgain() {
            if(allowClose||IsDisposed||busy||model.Screen!="authorization")return;
            busy=true;Render();state.Text=model.Common("asking_again","en");state.ForeColor=Theme.Accent;
            await Settle();
            if(allowClose||IsDisposed)return;
            try {await TrackOperation(Task.Run(delegate {return RunHelper("ask",null,false);}),"ask");}
            catch(Exception) {}      // the check below says how the cable is
            busy=false;
            if(allowClose||IsDisposed)return;
            waitingSince=DateTime.UtcNow;await Check();
        }
        string driverNote;
        // The manufacturer's USB driver ships with the app. Windows itself asks for administrator permission.
        void InstallDriver() {
            try {
                string root=Path.GetFullPath(Path.Combine(appFolder,".."));
                string script=Path.GetFullPath(Path.Combine(root,DriverIntegrity.Script));
                if(!File.Exists(script))throw new FileNotFoundException(script);
                // The folder may be writable by any program of this user: Windows is asked for administrator permission only for the shipped files.
                string changed=DriverIntegrity.FirstMismatch(root);
                if(changed!=null) {
                    try{File.AppendAllText(Path.Combine(appFolder,"state","driver-install.log"),DateTime.UtcNow.ToString("o")+" refused: "+changed+" is not the file this version ships"+Environment.NewLine);}catch(Exception){}
                    driverNote=model.Common("driver_changed","en");waitingSince=DateTime.UtcNow;Render();return;
                }
                Process.Start(new ProcessStartInfo {FileName=Path.Combine(Environment.SystemDirectory,@"WindowsPowerShell\v1.0\powershell.exe"),
                    Arguments="-NoProfile -ExecutionPolicy Bypass -File \""+script+"\"",Verb="runas",UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden});
                driverNote=model.Common("driver_started","en");
            }catch(Exception){driverNote=model.Common("driver_failed","en");}
            waitingSince=DateTime.UtcNow;Render();
        }
        void SetHelp(Control control,string help) {tips.SetToolTip(control,help);HoverHelp.Text["FirstUseDialog/"+HoverHelp.Key(control)]=help;}
        // With the fourth button on the first page the three answers are narrower, so the four fit the guide's width.
        void AddAction(string text,Action action,string help) {var button=new Button {Text=text,Width=model.Screen=="welcome"?(pairByCode==null?220:text==model.Common("pair_code","en")?260:140):300,Height=44,Margin=new Padding(4)};button.Click+=delegate {action();};SetHelp(button,help);Theme.Button(button,Theme.Kind.Secondary);
            float zoom=Theme.Scale(this);
            if(zoom>1F) button.Scale(new SizeF(zoom,zoom));
            actions.Controls.Add(button);
            // The new child adopts this monitor's DPI as it joins the panel.
            // Copy the already scaled font only after that transition.
            button.Font=next.Font;}
        // A check started by the timer runs behind the page: the buttons stay usable and the line keeps its text.
        // With the cable, each Wi-Fi check takes about 3 s and repeats 1.5 s later; while it greyed the buttons,
        // Pair Wi-Fi by USB took 14 clicks to be pressed. A press waits for the check under way.
        async Task Settle() {while(reading&&!allowClose&&!IsDisposed)await Task.Delay(100);}
        async Task Check(bool background=false) {
            if(allowClose||IsDisposed)return;
            if(stopDestination!=null) {
                string destination=stopDestination;
                if(StopTest()) {
                    stopDestination=null;if(destination=="back")model.Back();else model.Next();
                    waitingSince=DateTime.UtcNow;Render();await Check();
                }else {if(lastStop!=FirstUseStopResult.Pending)stopDestination=null;Render();}
                return;
            }
            if(busy||model.Screen=="welcome"||model.Screen=="developer"||model.Screen=="finish")return;
            if(model.Screen=="image") {if(model.MirrorStarted)model.ObservePicture(mirrorPainted(model.Serial));Render();return;}
            if(background&&reading)return;
            if(!background) {
                busy=true;Render();state.Text=model.Common("checking","en");await Settle();
                if(allowClose||IsDisposed){busy=false;return;}
            }
            reading=true;
            // A check started by the timer leaves the buttons usable, so the person may have moved to another page
            // before it answers. Its answer then belongs to the page it started on and is dropped; the next tick asks again.
            string asked=model.Screen;
            try {
                bool wifi=model.Screen=="checking"||model.Screen=="wifi"||model.Screen=="disconnect"||model.Screen=="wifi_check";
                var reply=await TrackOperation(Task.Run(delegate {return RunHelper("probe",null,wifi);}),"probe");
                if(!allowClose&&model.Screen==asked)model.Apply(Result(reply));
            }catch(Exception error){if(!allowClose&&model.Screen==asked)model.Fail("probe_failed",error.Message);}
            finally{reading=false;if(!background)busy=false;if(!allowClose&&!IsDisposed)Render();}
        }
        // How wifi_pairing.py begins the one line that asks for something now (ASKING); it stands out until the answer comes.
        internal const string HeadsetAsks="The headset is asking";
        void ShowStep(string message) {state.Text=message;state.ForeColor=message.StartsWith(HeadsetAsks,StringComparison.Ordinal)?Theme.Accent:Theme.Muted;}
        async Task Pair() {
            if(allowClose||IsDisposed||busy||!model.UsbVerified)return;busy=true;Render();
            await Settle();
            if(allowClose||IsDisposed)return;
            try {
                var reply=await TrackOperation(pair(delegate(string message){try{BeginInvoke((Action)delegate {if(!allowClose&&!IsDisposed)ShowStep(message);});}catch(InvalidOperationException){}}),"pair");
                if(allowClose)return;
                var result=Result(reply);
                if(FirstUseModel.Text(result,"serial")!=model.Serial||FirstUseModel.Text(result,"endpoint").Length==0)throw new InvalidOperationException("Wi-Fi did not confirm the expected serial.");
                model.Facts["wifi_confirmed"]=true;model.Facts["wifi_endpoint"]=result["endpoint"];
            }catch(Exception error){if(!allowClose)model.Fail("wifi_failed",error.Message);}
            finally{busy=false;if(!allowClose&&!IsDisposed)Render();}
        }
        async Task Continue() {
            if(allowClose||IsDisposed||busy||stopDestination!=null||!model.CanContinue)return;
            if(model.Screen=="finish") {
                try {FirstUseState.Complete(appFolder,model);allowClose=true;Close();}
                catch(Exception error){model.Fail("config_failed",error.Message);Render();}return;
            }
            if(model.Screen=="image"&&!StopFor("next"))return;
            if(model.Screen=="serial") {
                busy=true;Render();await Settle();
                if(allowClose||IsDisposed)return;
                try {var reply=await TrackOperation(Task.Run(delegate {return RunHelper("confirm",model.Serial,false);}),"confirm");if(!allowClose){model.Another=false;model.Apply(Result(reply));}}
                catch(Exception error){if(!allowClose)model.Fail("config_failed",error.Message);}
                finally{busy=false;}
                if(allowClose)return;
                if(model.Screen=="issue"){Render();return;}
            }
            model.Next();waitingSince=DateTime.UtcNow;Render();await Check();
        }
        Task<Dictionary<string,object>> TrackOperation(Task<Dictionary<string,object>> work,string kind) {
            LastOperation=kind;LastOperationReply=null;LastOperationFailure=null;
            var tracked=ObserveOperation(work);PendingOperation=tracked;return tracked;
        }
        async Task<Dictionary<string,object>> ObserveOperation(Task<Dictionary<string,object>> work) {
            try {var reply=await work;LastOperationReply=reply;return reply;}
            catch(Exception error){LastOperationFailure=error.Message;throw;}
        }
        bool StopFor(string destination) {
            if(StopTest())return true;
            if(lastStop==FirstUseStopResult.Pending)stopDestination=destination;
            Render();return false;
        }
        bool StopTest() {
            if(!model.MirrorStarted)return true;
            FirstUseStopResult result=lastStop=mirrorStop.Observe();
            model.Restored=result==FirstUseStopResult.Restored;
            if(model.Restored){model.MirrorStarted=false;model.Detail=null;}
            else model.Detail=model.Common(result==FirstUseStopResult.Pending?"restoring":"restore_failed","en");
            if(!IsDisposed)Render();return model.Restored;
        }
        static Dictionary<string,object> Result(Dictionary<string,object> reply) {
            if(reply==null||!FirstUseModel.Flag(reply,"success"))throw new InvalidOperationException(FirstUseModel.Text(reply,"error"));
            var result=reply.ContainsKey("result")?FirstUseModel.Map(reply["result"]):null;if(result==null)throw new InvalidDataException("The setup helper returned no facts.");return result;
        }
        internal static ProcessStartInfo BuildHelperStartInfo(string appFolder,string action,string serial,bool wifi) {
            string script=Path.Combine(appFolder,@"StandaloneControl\first_use.py");
            var info=new ProcessStartInfo {FileName=RuntimePaths.PythonExecutable,
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
            info.ArgumentList.Add("-B");
            info.ArgumentList.Add(script);
            info.ArgumentList.Add("--execute");
            info.ArgumentList.Add("--action");
            info.ArgumentList.Add(action);
            if(serial!=null){info.ArgumentList.Add("--serial");info.ArgumentList.Add(serial);}
            if(wifi)info.ArgumentList.Add("--wifi");
            return info;
        }
        internal const int DefaultHelperTimeoutMs=120000;
        internal static Dictionary<string,object> RunHelperProcess(ProcessStartInfo info,int timeoutMs=DefaultHelperTimeoutMs) {
            using(var process=Process.Start(info)) {
                Task<string> errors=process.StandardError.ReadToEndAsync();
                Task<string> output=process.StandardOutput.ReadToEndAsync();
                if(timeoutMs>0&&!process.WaitForExit(timeoutMs)) {
                    try{process.Kill(true);}catch(Exception){}
                    throw new TimeoutException("The setup helper did not answer in time.");
                }
                process.WaitForExit();
                errors.Wait(2000);output.Wait(2000);
                string outText=output.IsCompleted?output.Result:"";
                string errText=errors.IsCompleted?errors.Result:"";
                if(process.ExitCode!=0&&String.IsNullOrWhiteSpace(outText))throw new InvalidOperationException(errText);
                return new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(outText);
            }
        }
        Dictionary<string,object> RunHelper(string action,string serial,bool wifi) {
            ProcessStartInfo info=BuildHelperStartInfo(appFolder,action,serial,wifi);
            if(model.Another)info.ArgumentList.Add("--another");
            return RunHelperProcess(info);
        }
    }
}
