using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal sealed class PortableSetupDialog:PFDMHeadset.Shown.Form {
        readonly string root;readonly Label status=new Label();readonly ProgressBar progress=new ProgressBar();
        readonly Button prepare=new Button(),cancel=new Button();readonly CheckBox offline=new CheckBox();
        readonly ToolTip details=new ToolTip();
        PortablePreparation operation;Task running;bool closing;
        const string Introduction="The Manager downloads the tools below by itself, each from its own publisher, and checks every file before using it. "+
                "You do not need to visit any site. Everything stays in this app folder; Windows settings are unchanged.";
        readonly Label body;
        readonly RowStyle description;
        const int ShortIntroductionHeight=78;
        readonly int bodyHeight;

        internal Size FitPage(Size page,int available) {
            float scale=Theme.Scale(this);
            int width=Math.Min(page.Width,Math.Max(available,(int)Math.Ceiling(550*scale)));
            int normal=(int)Math.Round(bodyHeight*scale);
            int height=normal;
            if(width<page.Width) {
                int line=width-body.Parent.Padding.Horizontal-body.Margin.Horizontal;
                height=Math.Max(normal,body.GetPreferredSize(new Size(Math.Max(1,line),0)).Height+body.Margin.Vertical);
            }
            description.Height=height;
            return new Size(width,page.Height+height-normal);
        }
        internal PortableSetupDialog(string folder) {
            var tools=Tools(folder);
            var firstUse=FirstUseDownloads(tools);
            root=folder;Text="First-use setup";ClientSize=new Size(860,firstUse.Length>0?632:600);MaximizeBox=false;Theme.Minimizable(this);
            AutoScaleMode=AutoScaleMode.Dpi;StartPosition=FormStartPosition.CenterScreen;Theme.Window(this);
            var layout=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=7,Padding=new Padding(24)};
            // The introduction needs all its lines, so it has a height of its own; the tool list scrolls.
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,54));
            bodyHeight=firstUse.Length>0?192:ShortIntroductionHeight;
            description=new RowStyle(SizeType.Absolute,bodyHeight);
            layout.RowStyles.Add(description);
            layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            foreach(int height in new[]{30,66,34,48})layout.RowStyles.Add(new RowStyle(SizeType.Absolute,height));
            var title=new Label {Text="Prepare the app tools",Dock=DockStyle.Fill,Font=Theme.Font(20,FontStyle.Bold)};
            body=new Label {Text=Introduction+firstUse,Dock=DockStyle.Fill,Font=Theme.Font(11,FontStyle.Regular)};
            progress.Dock=DockStyle.Fill;progress.Margin=new Padding(0,4,0,8);progress.Maximum=100;
            int complete=tools.FindAll(tool=>tool.Present).Count;
            status.Text=tools.Exists(tool=>tool.Partial) || (complete>0 && complete<tools.Count)
                ? complete+" of "+tools.Count+" tools have all their files. Press the \"Prepare tools\" button to check the files and finish setup."
                : "Ready to prepare. Headset setup comes next.";status.Dock=DockStyle.Fill;status.AutoEllipsis=true;
            offline.Text="Work offline: use only files already in this folder";offline.Dock=DockStyle.Fill;
            var actions=new FlowLayoutPanel {Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft,WrapContents=false,Margin=Padding.Empty};
            prepare.Text="Prepare tools";cancel.Text="Cancel";foreach(var button in new[]{prepare,cancel}){button.Size=new Size(160,40);actions.Controls.Add(button);}
            HoverHelp.Text["PortableSetupDialog/Prepare tools"]="Verifies app-local tools and obtains missing archives from their publishers. Windows settings are unchanged.";
            HoverHelp.Text["PortableSetupDialog/Cancel"]="Stops only this app-tools preparation and its child processes; the headset is not changed.";
            HoverHelp.Text["PortableSetupDialog/Work offline: use only files already in this folder"]="Uses only verified tool files and archives already in the app folder, without downloading.";
            layout.Controls.Add(title,0,0);layout.Controls.Add(body,0,1);layout.Controls.Add(ToolList(tools),0,2);layout.Controls.Add(progress,0,3);layout.Controls.Add(status,0,4);layout.Controls.Add(offline,0,5);layout.Controls.Add(actions,0,6);Controls.Add(layout);
            Theme.Apply(this);Theme.Button(prepare,Theme.Kind.Primary);Theme.Button(cancel,Theme.Kind.Secondary);HoverHelp.Apply(this);
            prepare.Click+=async delegate {await Prepare();};cancel.Click+=delegate {if(running!=null&&!running.IsCompleted){closing=true;if(operation!=null)operation.Cancel();status.Text="Stopping setup…";cancel.Enabled=false;}else Close();};
            FormClosing+=delegate(object sender,FormClosingEventArgs e){if(running!=null&&!running.IsCompleted){e.Cancel=true;closing=true;if(operation!=null)operation.Cancel();status.Text="Stopping setup…";cancel.Enabled=false;}};
            FormClosed+=delegate {details.Dispose();};
        }
        // What each tool is for, in the words a user needs; and its download size.
        static readonly Dictionary<string,string> Purposes=new Dictionary<string,string> {
            {"python","Runs the Manager's helpers"},{"pillow","Draws the headset picture"},{"av","Decodes the headset video"},
            {"numpy","Picture processing"},{"adb","Talks to the headset (comes with scrcpy)"},{"scrcpy","Shows the headset picture on this PC"},
            {"ffmpeg","Video playback and recording"},{"java","Builds the small helpers placed on the headset"},{"apk-tools","Checks and signs app packages"}};
        static readonly Dictionary<string,double> Megabytes=new Dictionary<string,double> {
            {"python",30.9},{"pillow",6.9},{"av",26.3},{"numpy",11.8},{"adb",0},{"scrcpy",10.7},{"ffmpeg",109.5},{"java",182.0},{"apk-tools",55.6}};

        internal sealed class Tool {
            internal string Name,Version,Purpose,Host;
            internal double Megabytes;
            internal bool Present,Partial,FirstUse;
            internal string DisplayName => Name=="av"?"PyAV":Name=="ffmpeg"?"FFmpeg":Name=="apk-tools"?"Android APK tools":Name;
        }

        // "PyAV 18.0.0 (26 MB, from files.pythonhosted.org)" for each first-use component not in this folder, and their total size.
        internal static List<string> MissingFirstUse(List<Tool> tools,out double megabytes) {
            var names=new List<string>();megabytes=0;
            foreach(var tool in tools)if(tool.FirstUse&&!tool.Present){
                names.Add(tool.DisplayName+" "+tool.Version+" ("+tool.Megabytes.ToString("0")+" MB, from "+tool.Host+")");megabytes+=tool.Megabytes;
            }
            return names;
        }
        internal static string JoinNames(List<string> names) {
            if(names==null||names.Count==0)return "";
            if(names.Count==1)return names[0];
            return String.Join(", ",names.GetRange(0,names.Count-1).ToArray())+" and "+names[names.Count-1];
        }

        // Both entry points open the same setup, which prepares every missing first-use tool.
        internal static string DownloadOffer(List<Tool> tools) {
            double megabytes;
            string names=JoinNames(MissingFirstUse(tools,out megabytes));
            return "Setup will offer to download "+names+".\n\nThe total is about "+megabytes.ToString("0")+
                " MB. Each file is checked before use. You need an internet connection for the download.\n\nOpen setup?";
        }

        // What the person is told when a few components are not in this package (the offline one) and are downloaded from
        // their publishers: which, how big, and that this needs internet once. Empty when all of them are here, and in the
        // program package, where every tool is downloaded anyway and the table says so.
        internal static string FirstUseDownloads(List<Tool> tools) {
            double megabytes;bool packaged=false;
            foreach(var tool in tools)if(!tool.FirstUse&&tool.Present)packaged=true;
            var names=MissingFirstUse(tools,out megabytes);
            if(names.Count==0||!packaged)return "";
            if(tools.Exists(tool=>!tool.FirstUse&&!tool.Present))
                return "\n\nPress the \"Prepare tools\" button to finish installing the required tools. Stay online unless you have all the required files in this folder. "+
                    "Additional downloads for mirroring, video recording or APK install include "+JoinNames(names)+".";
            return "\n\nThe Manager still needs "+JoinNames(names)+". The one-time download totals about "+megabytes.ToString("0")+
                " MB. If you have no internet connection now, select \"Work offline\". You can download the missing files later when you use mirroring, video recording or APK install.";
        }

        // The tools listed in .tools/portable-runtime.json, with where each comes from and whether it is already here.
        internal static List<Tool> Tools(string folder) {
            var tools=new List<Tool>();
            try {
                string manifest=Path.Combine(folder,".tools","portable-runtime.json");
                if(!File.Exists(manifest))manifest=Path.Combine(folder,"..",".tools","portable-runtime.json");
                var data=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(manifest));
                string appRoot=Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(manifest)));
                foreach(object item in (System.Collections.ArrayList)data["archives"]) {
                    var archive=(Dictionary<string,object>)item;string name=Convert.ToString(archive["name"]);
                    var required=archive.ContainsKey("required")?archive["required"] as System.Collections.ArrayList:null;
                    string destination=Convert.ToString(archive["destination"]).Replace('/',Path.DirectorySeparatorChar);
                    // An interrupted extraction can leave only the first file. Presence here
                    // is a count, not the integrity check performed by Prepare tools.
                    int found=0;
                    int expected=required?.Count ?? 0;
                    if(expected>0)foreach(string file in required)
                        if(File.Exists(Path.Combine(appRoot,destination,file.Replace('/',Path.DirectorySeparatorChar))))found++;
                    string purpose,host;double size;
                    try{host=new Uri(Convert.ToString(archive["url"])).Host;}catch(UriFormatException){host="";}
                    tools.Add(new Tool{Name=name,Version=Convert.ToString(archive["version"]),Purpose=Purposes.TryGetValue(name,out purpose)?purpose:"",
                        Host=host,Megabytes=Megabytes.TryGetValue(name,out size)?size:0,FirstUse=PortableRuntime.DownloadOnFirstUse(archive),
                        Present=found>0&&found==expected,Partial=found>0&&found<expected});
                }
            } catch(Exception) { }
            return tools;
        }

        // A table of the tools, and the amount still to download.
        static Control ToolList(List<Tool> tools) {
            var table=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=4,AutoScroll=true,Margin=new Padding(0,4,0,4),BackColor=Theme.Surface,Padding=new Padding(10,6,10,6)};
            foreach(float width in new float[]{22,38,24,16})table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,width));
            Action<string,string,string,string,bool> row=delegate(string a,string b,string c,string d,bool head){
                foreach(string text in new[]{a,b,c,d})table.Controls.Add(new Label{Text=text,AutoSize=true,Margin=new Padding(0,3,6,3),
                    ForeColor=head?Theme.Muted:Theme.Ink,Font=Theme.Font(head?9F:10F,head?FontStyle.Bold:FontStyle.Regular)});
            };
            row("Tool","What it is for","Downloaded from","Size",true);
            double missing=0;var hosts=new HashSet<string>();
            foreach(var tool in tools){
                row(tool.DisplayName+" "+tool.Version,tool.Purpose,tool.Host,tool.Present?"already here":tool.Partial?"incomplete":tool.Megabytes==0?"with scrcpy":tool.Megabytes.ToString("0")+" MB",false);
                if(!tool.Present){missing+=tool.Megabytes;hosts.Add(tool.Host);}
            }
            string summary=tools.Count==0?"The list of tools could not be read. Preparation still checks each file.":
                hosts.Count==0?"All required files are here. Preparation will verify them.":
                missing==0?"The missing files come with scrcpy. Prepare tools will check them.":
                "The remaining downloads total about "+missing.ToString("0")+" MB from "+hosts.Count+(hosts.Count==1?" publisher.":" publishers.");
            var box=new TableLayoutPanel{Dock=DockStyle.Fill,ColumnCount=1,RowCount=2,Margin=new Padding(0)};
            box.RowStyles.Add(new RowStyle(SizeType.Percent,100));box.RowStyles.Add(new RowStyle(SizeType.Absolute,30));
            box.Controls.Add(table,0,0);box.Controls.Add(new Label{Text=summary,Dock=DockStyle.Fill,TextAlign=ContentAlignment.MiddleLeft,ForeColor=Theme.Muted},0,1);
            return box;
        }

        void ShowSetupError(string error) {
            // Other tools may have finished before this failure. Refresh both totals before retry.
            var tools=Tools(root);
            var layout=(TableLayoutPanel)body.Parent;
            layout.SuspendLayout();
            try {
                body.Text=Introduction+(bodyHeight>ShortIntroductionHeight?FirstUseDownloads(tools):"");
                layout.GetControlFromPosition(0,2).Dispose();
                var list=ToolList(tools);
                layout.Controls.Add(list,0,2);
                Theme.Apply(list);
            } finally {layout.ResumeLayout(true);}
            string full="Setup did not finish. "+error;
            status.Text=full;
            // PowerShell warnings can fill the label before the first-use download error.
            foreach(string line in error.Split('\n')){
                if(!line.StartsWith("Could not download ",StringComparison.Ordinal) ||
                   !line.Contains("It is not in this package"))continue;
                int reason=line.IndexOf(" (",StringComparison.Ordinal);
                if(reason>0)status.Text=line.Substring(0,reason)+". Try the \"Prepare tools\" button again or select \"Work offline\" and press the \"Prepare tools\" button to continue without it.";
                break;
            }
            details.SetToolTip(status,full);
        }
        async Task Prepare() {
            closing=false;details.SetToolTip(status,null);prepare.Enabled=false;offline.Enabled=false;operation=new PortablePreparation();progress.Style=ProgressBarStyle.Marquee;status.Text="Checking and preparing app tools…";
            bool noNetwork=offline.Checked;
            running=Task.Run(delegate {operation.Run(root,noNetwork,delegate(Dictionary<string,object> message){
                try {BeginInvoke((Action)delegate {if(IsDisposed)return;string stage=Convert.ToString(message["stage"]),name=Convert.ToString(message["name"]);
                    status.Text=(stage=="skipped"?"Not downloaded (offline): ":stage=="download"?"Downloading ":stage=="extract"?"Extracting ":stage=="ready"?"Ready: ":"Checking ")+name;
                    int total=Convert.ToInt32(message["total"]),done=Convert.ToInt32(message["completed"]);
                    // After the last tool the window could stay on "Ready: apk-tools" for over a minute and look stuck.
                    if(stage=="ready"&&total>0&&done>=total)status.Text="Finishing the setup. This can take a minute or two\u2026";
                    if(stage=="download"||stage=="extract")progress.Style=ProgressBarStyle.Marquee;
                    else if(total>0){progress.Style=ProgressBarStyle.Continuous;progress.Value=Math.Max(0,Math.Min(100,done*100/total));}
                });}catch(InvalidOperationException){}
            });});
            try {await running;operation=null;running=null;if(closing){Close();return;}PortableRuntime.ConfigureEnvironment(root);DialogResult=DialogResult.OK;Close();}
            catch(OperationCanceledException){operation=null;running=null;Close();}
            catch(Exception error){operation=null;running=null;if(closing){Close();return;}ShowSetupError(error.Message);progress.Style=ProgressBarStyle.Continuous;prepare.Enabled=offline.Enabled=true;}
        }
    }
}
