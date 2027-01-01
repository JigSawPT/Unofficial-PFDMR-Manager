using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    // Which list an app belongs in. The same rules are in StandaloneControl/app_groups.py and in the headset app's
    // AppsTab.java; a test fails when the three differ.
    internal static class AppGroups {
        internal const string Window = "window", Vr = "vr", Sys = "system";
        internal static readonly string[] SystemPrefixes = { "com.yvr.", "com.pfdm.", "com.android.", "android." };
        internal static readonly HashSet<string> SystemPackages = new HashSet<string>(StringComparer.Ordinal) { "pt.pfdm.hub", "pt.pfdm.standaloneinput", "pt.pfdm.wifiauto" };
        internal static readonly HashSet<string> PcVrStreaming = new HashSet<string>(StringComparer.Ordinal) { "com.valvesoftware.steamlinkvr", "VirtualDesktop.Android" };
        // Parts of the headset's own software that are listed but not opened from here: it does nothing useful or disturbs the headset.
        internal static readonly HashSet<string> NotOpened = new HashSet<string>(StringComparer.Ordinal) { "com.yvr.spatialhome", "com.yvr.main", "com.yvr.framework2d", "com.sohu.inputmethod.sogou.car", "com.sohu.inputmethod.sogou.vr", "pt.pfdm.standaloneinput", "com.yvr.eyecalibration", "com.yvr.handcalibration", "com.yvr.spacesetup", "com.yvr.roomsetting", "com.yvr.guardian", "com.yvr.yvrfactorytest" };
        internal const string UnknownNote = "A system part of the headset.";
        internal static readonly Dictionary<string,string> SystemNotes = new Dictionary<string,string>(StringComparer.Ordinal) {
            {"com.yvr.appstore", "Find and install apps and games on the headset."},
            {"com.yvr.spatialhome", "The headset's Home, where your apps and windows are placed. Opening it from here does nothing."},
            {"com.yvr.main", "The headset's base screen behind the Home when no app is open. Opening it from here does nothing."},
            {"com.yvr.framework2d", "The headset's 2D window service: it gives 2D apps their windows in the Home."},
            {"com.yvr.picturebrowser", "Album: the photos and videos taken on the headset."},
            {"com.yvr.guardian", "The play-area boundary (Guardian) settings."},
            {"com.yvr.eyecalibration", "Sets the headset up for your eyes."},
            {"com.yvr.handcalibration", "Calibrates hand tracking."},
            {"com.yvr.roomsetting", "Room settings."},
            {"com.yvr.spacesetup", "Sets up your play space."},
            {"com.yvr.account", "Your Play For Dream account sign-in."},
            {"com.yvr.feedback", "Sends feedback to Play For Dream."},
            {"com.yvr.boxmanager", "Dream Box, a Play For Dream app."},
            {"com.yvr.launcher2d", "YVR Cinema: the headset's own video player."},
            {"com.yvr.yvrfactorytest", "The headset's factory test. Not for everyday use."},
            {"alvr.client.yvr", "PCVR Assistant: the headset's own PC streaming app."},
            {"com.android.settings", "Android settings of the headset."},
            {"com.android.documentsui", "Files: browse the files on the headset."},
            {"com.android.healthconnect.controller", "Android Health Connect: lets apps share health data."},
            {"org.chromium.chrome", "Browser: the headset's built-in web browser."},
            {"com.sohu.inputmethod.sogou.car", "Sogou keyboard: types text on the headset."},
            {"com.sohu.inputmethod.sogou.vr", "Sogou keyboard: types text on the headset."},
            {"pt.pfdm.hub", "This Manager's own app on the headset."},
            {"pt.pfdm.standaloneinput", "The Manager's helper on the headset: virtual controllers and input."},
            {"pt.pfdm.wifiauto", "The Manager's helper on the headset: keeps Wi-Fi debugging on."},
        };
        internal static bool? KindIsVr(string kind) {
            if(kind==null)return null;
            if(kind.StartsWith("VR app",StringComparison.Ordinal))return true;
            return kind=="2D window" ? (bool?)false : null;
        }
        internal static string Classify(string package,bool? vr,bool system) {
            package=package ?? "";
            if(PcVrStreaming.Contains(package))return Vr;
            if(system || SystemPackages.Contains(package))return Sys;
            foreach(string prefix in SystemPrefixes)if(package.StartsWith(prefix,StringComparison.Ordinal))return Sys;
            return vr==true ? Vr : Window;
        }
        internal static string Title(string group) {
            return group==Vr ? "VR games and apps" : group==Sys ? "System apps" : "2D apps in their own window";
        }
        internal static string Note(string package) {
            string found;return SystemNotes.TryGetValue(package ?? "",out found) ? found : UnknownNote;
        }
    }
    internal sealed class HeadsetApp {
        public string package { get; set; }
        public string component { get; set; }
        public string label { get; set; }
        public string control { get; set; }
        public bool debuggable { get; set; }
        public bool system { get; set; }
        public string group { get; set; }  // written by Refresh list; the Manager works it out itself for older saved lists
        internal string Group { get { string kind; Kinds.TryGetValue(package ?? "", out kind); return AppGroups.Classify(package, AppGroups.KindIsVr(kind), system); } }
        internal bool CanOpen { get { return !AppGroups.NotOpened.Contains(package ?? ""); } }
        public string removable { get; set; }
        private static readonly HashSet<string> ProtectedPackages = new HashSet<string>(StringComparer.Ordinal) {
            "com.valvesoftware.steamlinkvr", "VirtualDesktop.Android",
            "pt.pfdm.standaloneinput", "pt.pfdm.wifiauto", "pt.pfdm.hub",
            "com.yvr.appstore", "com.yvr.spatialhome", "com.yvr.setting"
        };
        internal string RemovalState { get {
            string pkg = package ?? "";
            if (system || removable == "protected" || ProtectedPackages.Contains(pkg) || pkg.StartsWith("com.yvr.", StringComparison.Ordinal))
                return "protected";
            if (removable == "removable")
                return "removable";
            return "unverified";
        } }
        internal bool IsProtected { get { return RemovalState != "removable"; } }
        // Only the labels this version writes: a list saved by an older one shows none until it is refreshed.
        static readonly HashSet<string> ControlLabels = new HashSet<string>(StringComparer.Ordinal) { "Motion controllers / Cursor", "Motion controllers", "Home cursor", "Motion controllers (likely)" };
        public string ControlLabel { get { return ControlLabels.Contains(control ?? "") ? control : ""; } }
        // The list shows every app by the name the headset gives it, with what kind it is when known.
        internal static Dictionary<string,string> Kinds = new Dictionary<string,string>(StringComparer.Ordinal);
        public override string ToString() {
            string kind; Kinds.TryGetValue(package ?? "", out kind);
            string control = ControlLabel, text = label;
            if (kind == "2D window" && control == "Motion controllers (likely)") control = "";  // a 2D app (Termux) is not a game
            if (Group == AppGroups.Sys) kind = "System app";
            if (!string.IsNullOrEmpty(kind)) text += " · " + kind;
            if (!string.IsNullOrEmpty(control)) text += " · " + control;
            return text;
        }
    }
    // A line between groups in the app list; it cannot be chosen.
    internal sealed class AppListSeparator {
        readonly string text;
        internal AppListSeparator(string text) { this.text = text; }
        public override string ToString() { return text; }
    }
    internal sealed class AppCatalogData {
        public string serial { get; set; }
        public string updated_utc { get; set; }
        public HeadsetApp[] apps { get; set; }
    }
    // The dialog edits its own selection. Changing pages never saves or launches an app.
    internal sealed class AppPickerPages {
        readonly HeadsetApp[] apps;
        HeadsetApp[] matches;
        readonly HashSet<string> selected = new HashSet<string>(StringComparer.Ordinal);
        internal int Capacity { get; private set; }
        internal int PageIndex { get; private set; }
        internal int PageCount { get { return Math.Max(1,(matches.Length+Capacity-1)/Capacity); } }
        internal AppPickerPages(HeadsetApp[] items,IEnumerable<string> chosen) {
            apps=items==null?new HeadsetApp[0]:(HeadsetApp[])items.Clone();matches=apps;Capacity=1;
            // Grouped like the main list: 2D apps in their own window, VR games and apps, then system apps; each by name.
            Array.Sort(apps,delegate(HeadsetApp x,HeadsetApp y) {
                int byGroup=GroupRank(x).CompareTo(GroupRank(y));
                if(byGroup!=0)return byGroup;
                int byName=string.Compare(x.label,y.label,StringComparison.CurrentCultureIgnoreCase);
                return byName!=0?byName:string.CompareOrdinal(x.package,y.package);
            });matches=apps;
            HashSet<string> initial=new HashSet<string>(chosen??new string[0],StringComparer.Ordinal);
            foreach(HeadsetApp app in apps)if(initial.Contains(app.package))selected.Add(app.package);
        }
        static int GroupRank(HeadsetApp app) { string g=app.Group;return g==AppGroups.Window?0:g==AppGroups.Vr?1:2; }
        internal void ResizePage(int capacity) {
            int first=PageIndex*Capacity;Capacity=Math.Max(1,capacity);
            PageIndex=Math.Min(PageCount-1,first/Capacity);
        }
        internal void Move(int direction) { PageIndex=Math.Max(0,Math.Min(PageCount-1,PageIndex+direction)); }
        internal void Filter(string query) {
            query=query.Trim();
            matches=query.Length==0 ? apps : Array.FindAll(apps,delegate(HeadsetApp app) {
                return (app.label??"").IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0;
            });
            PageIndex=0;
        }
        internal IEnumerable<HeadsetApp> VisibleApps() {
            int end=Math.Min(matches.Length,(PageIndex+1)*Capacity);
            for(int i=PageIndex*Capacity;i<end;i++)yield return matches[i];
        }
        internal bool IsChecked(HeadsetApp app) { return selected.Contains(app.package); }
        internal void SetChecked(HeadsetApp app,bool value) { if(value)selected.Add(app.package);else selected.Remove(app.package); }
        internal HashSet<string> Selection() { return new HashSet<string>(selected,StringComparer.Ordinal); }
    }
    // The app list with the same orange check boxes as the rest of the Manager (the plain Windows ones looked out of
    // place on the dark window).
    internal sealed class ThemedCheckedListBox : CheckedListBox {
        protected override void OnDrawItem(DrawItemEventArgs e) {
            if(e.Index<0||e.Index>=Items.Count) { base.OnDrawItem(e);return; }
            Graphics g=e.Graphics;g.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            using(SolidBrush back=new SolidBrush(BackColor))g.FillRectangle(back,e.Bounds);
            float scale=Theme.Scale(this),size=Math.Min(14F*scale,e.Bounds.Height-2F);
            RectangleF box=new RectangleF(e.Bounds.Left+3F*scale,e.Bounds.Top+(e.Bounds.Height-size)/2F,size,size);
            Theme.PaintMark(g,box,GetItemChecked(e.Index),Enabled,scale,false);
            int left=(int)(box.Right+6F*scale);
            TextRenderer.DrawText(g,GetItemText(Items[e.Index]),Font,new Rectangle(left,e.Bounds.Top,Math.Max(0,e.Bounds.Right-left),e.Bounds.Height),
                Enabled?ForeColor:Theme.DisabledText,TextFormatFlags.Left|TextFormatFlags.VerticalCenter|TextFormatFlags.EndEllipsis|TextFormatFlags.NoPrefix);
        }
    }
    internal sealed class AppPickerDialog : PFDMHeadset.Shown.Form {
        readonly AppPickerPages pages;
        readonly CheckedListBox list;
        readonly Button previous,next;
        readonly Label page;
        bool painting;
        internal AppPickerDialog(HeadsetApp[] apps,IEnumerable<string> chosen) {
            Text="Favourite apps";StartPosition=FormStartPosition.CenterParent;
            Size=new Size(760,560);MinimumSize=new Size(600,400);Theme.Minimizable(this);MaximizeBox=false;
            Theme.Window(this);pages=new AppPickerPages(apps,chosen);
            TableLayoutPanel layout=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=1,RowCount=4,Padding=new Padding(8),Margin=new Padding(0) };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,36));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            layout.RowStyles.Add(new RowStyle(SizeType.Absolute,44));layout.RowStyles.Add(new RowStyle(SizeType.Absolute,44));
            list=new ThemedCheckedListBox { Name="appPickerList",Dock=DockStyle.Fill,CheckOnClick=true,
                IntegralHeight=false,HorizontalScrollbar=false,ScrollAlwaysVisible=false,BorderStyle=BorderStyle.None,
                Font=Theme.Font(9F,FontStyle.Regular),Margin=new Padding(0) };
            TableLayoutPanel navigation=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=3,RowCount=1,Margin=new Padding(0,4,0,4) };
            navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,140));
            navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));navigation.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,140));
            previous=new Button { Name="appPickerPrevious",Text="Previous page",Dock=DockStyle.Fill,Margin=new Padding(0,0,4,0) };
            next=new Button { Name="appPickerNext",Text="Next page",Dock=DockStyle.Fill,Margin=new Padding(4,0,0,0) };
            page=new Label { Name="appPickerPage",Dock=DockStyle.Fill,TextAlign=ContentAlignment.MiddleCenter,Margin=new Padding(0) };
            navigation.Controls.Add(previous,0,0);navigation.Controls.Add(page,1,0);navigation.Controls.Add(next,2,0);
            Button save=new Button { Name="appPickerSave",Text="Save selected apps",Dock=DockStyle.Fill,DialogResult=DialogResult.OK,Margin=new Padding(0,4,0,0) };
            TableLayoutPanel filter=new TableLayoutPanel { Dock=DockStyle.Fill,RowCount=1,ColumnCount=2,Margin=new Padding(0) };
            filter.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            filter.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
            filter.Controls.Add(new Label { Text="Search apps",AutoSize=true,Anchor=AnchorStyles.Left },0,0);
            TextBox search=new TextBox { Name="appPickerSearch",AccessibleName="Search apps",Dock=DockStyle.Fill };
            filter.Controls.Add(search,1,0);
            layout.Controls.Add(filter,0,0);layout.Controls.Add(list,0,1);layout.Controls.Add(navigation,0,2);layout.Controls.Add(save,0,3);
            Controls.Add(layout);AcceptButton=save;Theme.Apply(this,save);HoverHelp.Apply(this);
            list.ItemCheck+=delegate(object sender,ItemCheckEventArgs e) {
                if(!painting)pages.SetChecked((HeadsetApp)list.Items[e.Index],e.NewValue==CheckState.Checked);
            };
            previous.Click+=delegate { pages.Move(-1);PaintPage(); };
            next.Click+=delegate { pages.Move(1);PaintPage(); };
            search.TextChanged+=delegate { pages.Filter(search.Text);PaintPage(); };
            // During a DPI change WinForms can resize the list inside OnHandleCreated,
            // while it is copying Items into the native control. Let that copy finish
            // before rebuilding the page, or the next index can disappear under it.
            bool pending=false;
            void ScheduleFit() {
                if(painting||pending)return;
                if(!IsHandleCreated){FitPage();return;}
                pending=true;
                BeginInvoke((Action)delegate { pending=false;if(!IsDisposed)FitPage(); });
            }
            list.ClientSizeChanged+=delegate { ScheduleFit(); };
            list.FontChanged+=delegate { ScheduleFit(); };
            Shown+=delegate { FitPage(); };
            FitPage();
        }
        void FitPage() {
            if(painting)return;
            pages.ResizePage(Math.Max(1,list.ClientSize.Height/Math.Max(1,list.ItemHeight)));
            PaintPage();
        }
        void PaintPage() {
            painting=true;list.BeginUpdate();
            try {
                list.Items.Clear();
                foreach(HeadsetApp app in pages.VisibleApps())list.Items.Add(app,pages.IsChecked(app));
                page.Text=list.Items.Count==0 ? "No apps found" : "Page "+(pages.PageIndex+1)+" of "+pages.PageCount;
                previous.Enabled=pages.PageIndex>0;next.Enabled=pages.PageIndex+1<pages.PageCount;
            } finally { list.EndUpdate();painting=false; }
        }
        internal HashSet<string> SelectedPackages { get { return pages.Selection(); } }
    }
    // Data only. The visual marker/help can subscribe without changing
    // the background read or the explicit two-press installation path.
    internal sealed class SteamLinkUpdateState {
        Dictionary<string,object> key, known;
        bool connected;
        internal event EventHandler Changed;
        internal Dictionary<string,object> Current { get { return connected ? known : null; } }
        internal bool Available { get { return Current!=null && Convert.ToString(Current["state"])=="update_available" && !FromBeta(Current); } }
        // The Steam Link shipped with the SteamVR beta (2.0.25 build 5002610) did not connect; the release build did.
        internal static bool FromBeta(Dictionary<string,object> found) { object branch; return found!=null && found.TryGetValue("steamvr_branch",out branch) && !String.IsNullOrWhiteSpace(branch as string); }
        internal void Observe(Dictionary<string,object> check) {
            if(check==null) { connected=false;Notify();return; }
            Dictionary<string,object> next=(Dictionary<string,object>)check["key"];
            bool same=key!=null;
            foreach(string part in new string[]{"launcher_session","serial","boot"})
                same=same && Convert.ToString(key[part])==Convert.ToString(next[part]);
            // The heartbeat is cached. An explicit later comparison/update wins
            // over this same session's old background result.
            if(key==null) { key=next;if(known==null)known=check; }
            else if(!same) { key=next;known=check; }
            connected=true;Notify();
        }
        internal void Compared(Dictionary<string,object> result) { known=result;connected=true;Notify(); }
        void Notify() { if(Changed!=null)Changed(this,EventArgs.Empty); }
    }
    internal static class ApkDropFlow {
        internal const string Hint="Drop one APK here to install, open and control.";
        internal static string Choose(string[] files) {
            if(files==null||files.Length!=1)return null;
            try {return String.Equals(Path.GetExtension(files[0]),".apk",StringComparison.OrdinalIgnoreCase)&&File.Exists(files[0])?Path.GetFullPath(files[0]):null;}
            catch(ArgumentException){return null;}catch(NotSupportedException){return null;}
        }
        // Installed is not opened. When the launch only asked (another VR app in front, controllers
        // needed), `answer` asks the person and opens it without installing again; it returns the launch that went ahead, or
        // null when nothing was opened, and then nothing is handed to control.
        internal static async Task<Dictionary<string,object>> Run(string file,
                Func<string,Task<Dictionary<string,object>>> installOpen,
                Func<Dictionary<string,object>,Task<Dictionary<string,object>>> answer,Action<Dictionary<string,object>> beginControl) {
            string chosen=Choose(new[]{file});
            if(chosen==null||beginControl==null)throw new InvalidOperationException(Hint);
            Dictionary<string,object> result=await installOpen(chosen);
            if(!Ready(result)) {
                object value;Dictionary<string,object> launch=result!=null&&result.TryGetValue("launch",out value)?value as Dictionary<string,object>:null;
                bool asked=launch!=null&&(launch.ContainsKey("needs_close")||launch.ContainsKey("needs_controllers")||launch.ContainsKey("headset_question"));
                if(!asked||answer==null)throw new InvalidOperationException("The app operation could not be confirmed. See the app log.");
                Dictionary<string,object> opened=await answer(result);
                object requested;if(opened==null||!opened.TryGetValue("requested",out requested)||!(requested is bool)||!(bool)requested)return result;
                result["launch"]=opened;result["control_handoff_ready"]=true;
            }
            beginControl(result);return result;
        }
        internal static bool Ready(Dictionary<string,object> result) {
            object ready;return result!=null&&result.TryGetValue("control_handoff_ready",out ready)&&ready is bool&&(bool)ready;
        }
    }
    internal sealed class AppCatalogPanel : UserControl {
        internal readonly SteamLinkUpdateState SteamLinkUpdate = new SteamLinkUpdateState();
        readonly string folder, cache, pins;
        readonly Func<string> liveRun;
        readonly Func<bool> blocked;
        readonly Action<Dictionary<string,object>> beginDroppedControl;
        readonly TableLayoutPanel layout;
        readonly ComboBox selected = new ComboBox();
        readonly Label message = new Label();
        readonly LinkLabel showPreviousApk = new LinkLabel { Name="showPreviousApk",Text="Show previous APK",Visible=false,AutoSize=false,Dock=DockStyle.Fill,TextAlign=ContentAlignment.TopRight,Margin=new Padding(8,2,0,0),BackColor=Color.Transparent,LinkBehavior=LinkBehavior.HoverUnderline };
        string previousApkPath;
        Dictionary<string,object> previousApkResult;
        internal Action<string> OpenBackupInExplorer = null;
        readonly CheckBox requireBackup = new CheckBox { Text="Require backup",Dock=DockStyle.Fill,Checked=true };
        readonly Button add = new Button(), refresh = new Button(), open = new Button(), install = new Button(), steamLink = new Button(), remove = new Button();
        // An app this section opened is closed here too, not only from SOS. Only an app
        // opened here (Open on headset or a dropped APK) gets the button; one the person opened another way is left alone.
        readonly Button closeApp = new Button();
        // Package → the process this section opened (null when the headset did not say): the same app closed and opened again
        // in the headset is another process, and Close leaves it open.
        readonly Dictionary<string,string> openedHere = new Dictionary<string,string>(StringComparer.Ordinal);
        readonly JavaScriptSerializer json = new JavaScriptSerializer();
        AppCatalogData catalog;
        HashSet<string> chosen = new HashSet<string>(StringComparer.Ordinal);
        string preferredPackage;
        bool busy;
        string steamLinkOffer, removeOffer, reopenOffer;

        readonly Func<bool> preferUsb;
        // Starts Motion controllers mode (or switches the running session to it), and says when it is live.
        readonly Action startControllers;
        readonly Func<bool> controllersLive;

        internal AppCatalogPanel(string appFolder, Func<string> currentLiveRun, Func<bool> isBlocked,
                Action<Dictionary<string,object>> controlAfterDrop=null)
            : this(appFolder, currentLiveRun, isBlocked, controlAfterDrop, null) { }

        internal AppCatalogPanel(string appFolder, Func<string> currentLiveRun, Func<bool> isBlocked,
                Action<Dictionary<string,object>> controlAfterDrop, Func<bool> preferUsb)
            : this(appFolder, currentLiveRun, isBlocked, controlAfterDrop, preferUsb, null, null) { }

        internal AppCatalogPanel(string appFolder, Func<string> currentLiveRun, Func<bool> isBlocked,
                Action<Dictionary<string,object>> controlAfterDrop, Func<bool> preferUsb, Action startControllers, Func<bool> controllersLive) {
            // This nested container must rescale its own table at the current
            // DPI even after the accessibility zoom has scaled the parent.
            AutoScaleDimensions = new SizeF(Theme.StartDpi, Theme.StartDpi);
            AutoScaleMode = AutoScaleMode.Dpi;
            folder=appFolder; liveRun=currentLiveRun; blocked=isBlocked;
            this.startControllers=startControllers; this.controllersLive=controllersLive;
            beginDroppedControl=controlAfterDrop;
            this.preferUsb=preferUsb;
            cache=Path.Combine(folder,"state","app-catalog.json"); pins=Path.Combine(folder,"state","app-pins.json");
            Dock=DockStyle.Fill;AutoScroll=false;Padding=new Padding(16,8,16,0);Theme.Card(this);
            layout=new TableLayoutPanel {Name="catalogLayout",Dock=DockStyle.Fill,ColumnCount=3,RowCount=6,Margin=new Padding(0)};
            foreach(float share in new float[]{36,24,40}) layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,share));
            foreach(int height in new int[]{28,40,40,34,40,48}) layout.RowStyles.Add(new RowStyle(SizeType.Absolute,height));
            // A symbol instead of the number 4; what Require backup keeps moved to the ⓘ.
            InfoRow heading=new InfoRow(Theme.Heading(Theme.Glyph.Apps,"Apps on the headset"),
                "Require backup keeps only the app file. For app data, split APKs and batch backups, use other software.",Theme.HeadingInset);
            heading.Name="appsTitle";heading.Dock=DockStyle.Left;
            heading.Layout+=delegate {int wanted=heading.Needed;if(heading.Width!=wanted)heading.Width=wanted;};
            selected.Name="appList";selected.AccessibleName="Headset app";selected.DropDownStyle=ComboBoxStyle.DropDownList;selected.Dock=DockStyle.Fill;selected.Margin=new Padding(0,3,8,3);
            selected.SelectedIndexChanged+=delegate {
                if(selected.SelectedItem is AppListSeparator) {
                    int next=selected.SelectedIndex+1<selected.Items.Count ? selected.SelectedIndex+1 : selected.SelectedIndex-1;
                    if(next>=0 && next!=selected.SelectedIndex) { selected.SelectedIndex=next;return; }
                }
                DisarmRemove();UpdateActionButtons();ShowIdleStatus();
            };
            selected.SelectionChangeCommitted+=delegate {
                HeadsetApp app=selected.SelectedItem as HeadsetApp;
                if(app==null || app.package==preferredPackage)return;
                try { SaveChoices(chosen,app.package); }
                catch(IOException) { message.Text="Could not save the selected app for next time."; }
                catch(UnauthorizedAccessException) { message.Text="Could not save the selected app for next time."; }
            };
            requireBackup.CheckedChanged+=delegate {DisarmRemove();};
            add.Text="Favourite apps";refresh.Text="Refresh list";open.Text=OpenText;install.Text="Install or update APK";
            remove.Name="removeApp";remove.Text="Remove app";
            steamLink.Name="steamLinkUpdate";steamLink.Text="Update Steam Link";
            foreach(Button button in new Button[]{add,refresh,open,install,remove,steamLink,closeApp}) {
                button.Dock=DockStyle.Fill;button.Margin=new Padding(4,3,4,3);Theme.Button(button,Theme.Kind.Secondary);button.Font=Theme.Font(10F,FontStyle.Bold);
            }
            open.Margin=new Padding(0,3,0,3);install.Margin=new Padding(4,3,0,3);add.Margin=new Padding(0,3,4,3);steamLink.Margin=new Padding(4,3,0,3);
            Panel headingRow=new Panel {Dock=DockStyle.Fill,Margin=new Padding(0),BackColor=Color.Transparent};headingRow.Controls.Add(heading);
            layout.Controls.Add(headingRow,0,0);layout.SetColumnSpan(headingRow,3);
            layout.Controls.Add(selected,0,1);layout.SetColumnSpan(selected,2);
            closeApp.Name="closeApp";closeApp.Text="Close";closeApp.Visible=false;closeApp.Margin=new Padding(6,3,0,3);closeApp.MinimumSize=new Size(84,0);
            TableLayoutPanel openRow=new TableLayoutPanel {Name="openRow",Dock=DockStyle.Fill,ColumnCount=2,RowCount=1,Margin=new Padding(0),BackColor=Color.Transparent};
            openRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));openRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            openRow.Controls.Add(open,0,0);openRow.Controls.Add(closeApp,1,0);layout.Controls.Add(openRow,2,1);
            layout.Controls.Add(add,0,2);layout.Controls.Add(refresh,1,2);layout.Controls.Add(install,2,2);
            Label drop=new Label {Name="apkDropProposal",Text=ApkDropFlow.Hint,AllowDrop=true,Dock=DockStyle.Fill,Margin=new Padding(0,3,0,3),TextAlign=ContentAlignment.MiddleCenter,ForeColor=Theme.Muted,BackColor=Color.Transparent,Font=Theme.Font(9F,FontStyle.Regular),AccessibleDescription=ApkDropFlow.Hint};
            drop.DragEnter+=delegate(object sender,DragEventArgs e) {
                e.Effect=!busy&&!blocked()&&e.Data.GetDataPresent(DataFormats.FileDrop)&&ApkDropFlow.Choose(e.Data.GetData(DataFormats.FileDrop) as string[])!=null?DragDropEffects.Copy:DragDropEffects.None;
            };
            drop.DragDrop+=async delegate(object sender,DragEventArgs e) {
                if(busy||blocked()||!e.Data.GetDataPresent(DataFormats.FileDrop))return;
                string file=ApkDropFlow.Choose(e.Data.GetData(DataFormats.FileDrop) as string[]);
                if(file!=null)await InstallDroppedApk(file);
            };
            drop.Paint+=delegate(object sender,PaintEventArgs e) {using(Pen border=new Pen(Theme.Line,1F) {DashStyle=System.Drawing.Drawing2D.DashStyle.Dash}) e.Graphics.DrawRectangle(border,0,0,drop.Width-1,drop.Height-1);};
            ToolTip proposalTip=new ToolTip();Theme.Tip(proposalTip);proposalTip.SetToolTip(drop,drop.AccessibleDescription);
            message.TextChanged+=delegate {
                // A second press confirms only the offer still explained on this line.
                if(steamLinkOffer!=null) { steamLinkOffer=null;steamLink.Text="Update Steam Link"; }
                message.AccessibleDescription=message.Text;proposalTip.SetToolTip(message,message.Text);
            };
            Disposed+=delegate {proposalTip.Dispose();};
            layout.Controls.Add(drop,0,3);layout.SetColumnSpan(drop,3);
            requireBackup.Font=Theme.Font(10F,FontStyle.Regular);requireBackup.Margin=new Padding(0,3,4,3);layout.Controls.Add(requireBackup,0,4);layout.Controls.Add(remove,1,4);layout.Controls.Add(steamLink,2,4);
            message.Name="appCatalogStatus";message.Dock=DockStyle.Fill;message.TextAlign=ContentAlignment.TopLeft;message.Margin=new Padding(0,2,0,0);message.Font=Theme.Font(9F,FontStyle.Regular);layout.Controls.Add(message,0,5);layout.SetColumnSpan(message,3);
            showPreviousApk.Font=Theme.Font(9F,FontStyle.Bold);showPreviousApk.LinkColor=Theme.Accent;showPreviousApk.ActiveLinkColor=Theme.AccentStart;showPreviousApk.VisitedLinkColor=Theme.Accent;
            showPreviousApk.AccessibleDescription="Opens this PC's folder with the previous APK selected. App file only. Your data isn't in this copy.";
            proposalTip.SetToolTip(showPreviousApk,showPreviousApk.AccessibleDescription);
            showPreviousApk.LinkClicked+=delegate { RevealPreviousApk(); };
            layout.Controls.Add(showPreviousApk,2,5);
            // This is only a view of the existing read-only comparison. No extra check, download or installation.
            Label updateDot=new Label {Name="steamLinkUpdateDot",Visible=false,BackColor=Theme.Raised,AccessibleName="Steam Link update available"};
            ToolTip updateTip=new ToolTip {AutoPopDelay=20000};Theme.Tip(updateTip);
            updateDot.Paint+=delegate(object sender,PaintEventArgs e) {e.Graphics.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;using(Brush fill=new SolidBrush(Theme.Accent)) e.Graphics.FillEllipse(fill,1,1,updateDot.Width-2,updateDot.Height-2);};
            updateDot.Click+=delegate {steamLink.PerformClick();}; // The marker does not create a dead corner on the existing button.
            steamLink.Controls.Add(updateDot);
            steamLink.Resize+=delegate {float scale=Theme.Scale(steamLink);int size=(int)Math.Round(9*scale);updateDot.SetBounds(steamLink.Width-size-(int)Math.Round(5*scale),(int)Math.Round(3*scale),size,size);};
            SteamLinkUpdate.Changed+=delegate {
                updateDot.Visible=SteamLinkUpdate.Available;
                Dictionary<string,object> current=SteamLinkUpdate.Current;
                string help=current==null ? "" : "Steam Link on headset: "+(current.ContainsKey("installed_version")?Convert.ToString(current["installed_version"]):"not installed")+". Available with SteamVR: "+(current.ContainsKey("apk_version")?Convert.ToString(current["apk_version"]):"unknown")+".";
                updateDot.AccessibleDescription=help;updateTip.SetToolTip(updateDot,help);
            };
            Disposed+=delegate {updateTip.Dispose();};
            Controls.Add(layout);
            add.Click+=async delegate { DisarmRemove();await AddApps(); };
            steamLink.Click+=async delegate { DisarmRemove();await UpdateSteamLink(); };
            refresh.Click+=async delegate { DisarmRemove();await RefreshApps(); };
            open.Click+=async delegate { await OpenApp(reopenOffer); };
            install.Click+=async delegate { DisarmRemove();await InstallApk(); };
            remove.Click+=async delegate { await RemoveApp(); };
            closeApp.Click+=async delegate { DisarmRemove();await CloseOpenedApp(); };
            try {
                if(File.Exists(pins)) {
                    string[] saved=json.Deserialize<string[]>(File.ReadAllText(pins,Encoding.UTF8));
                    chosen=new HashSet<string>(saved,StringComparer.Ordinal);
                    if(saved.Length>0)preferredPackage=saved[0];
                }
                LoadCache();
            } catch(Exception ex) { message.Text="Could not read the saved app list: "+ex.Message; }
            message.ForeColor=Theme.Muted;selected.Font=Theme.Font(10F,FontStyle.Regular);Theme.Apply(this);
            UpdateChoices();
        }
        // LauncherForm sets AcceptButton = start ("Switch to mirror only" during a live session).
        // Pressing Enter inside Section 4 (e.g. on the app ComboBox or while Open on headset is busy) must never
        // bubble up and silently switch an active control session to mirror-only.
        // Enter on the Section 4 app list opens the selected openable app;
        // without one it does nothing and stays swallowed so it never fires LauncherForm.AcceptButton.
        internal bool HandleEnter(bool listFocused, bool listDroppedDown, bool buttonActive, Action triggerOpen = null) {
            if (listFocused && listDroppedDown) return false;
            if (buttonActive) return false;
            if (listFocused && open.Enabled && selected.SelectedItem is HeadsetApp) {
                if (triggerOpen != null) triggerOpen();
                else open.PerformClick();
            }
            return true;
        }
        protected override bool ProcessCmdKey(ref Message msg, Keys keyData) {
            if ((keyData & Keys.KeyCode) == Keys.Return) {
                if (!HandleEnter(selected.Focused || selected.ContainsFocus, selected.DroppedDown, ActiveControl is Button))
                    return base.ProcessCmdKey(ref msg, keyData);
                return true;
            }
            return base.ProcessCmdKey(ref msg, keyData);
        }
        void LoadCache() {
            if(File.Exists(cache)) catalog=json.Deserialize<AppCatalogData>(File.ReadAllText(cache,Encoding.UTF8));
        }
        // Favourites first, then one section for each kind of app, each by name: 2D apps in their own window, VR games and
        // apps, and the headset's system apps. The sections are never mixed, and no app is left out.
        internal static List<object> ListItems(HeadsetApp[] apps,ICollection<string> favourites) {
            List<object> items=new List<object>();
            if(apps==null)return items;
            List<HeadsetApp> shown=new List<HeadsetApp>();
            foreach(HeadsetApp app in apps) if(app!=null) shown.Add(app);
            shown.Sort((a,b)=>string.Compare(a.label,b.label,StringComparison.CurrentCultureIgnoreCase));
            List<HeadsetApp> mine=shown.FindAll(a=>favourites.Contains(a.package));
            if(mine.Count>0) { items.Add(new AppListSeparator("──────── Favourite apps ────────"));items.AddRange(mine); }
            foreach(string group in new string[]{AppGroups.Window,AppGroups.Vr,AppGroups.Sys}) {
                List<HeadsetApp> section=shown.FindAll(a=>!favourites.Contains(a.package) && a.Group==group);
                if(section.Count==0)continue;
                items.Add(new AppListSeparator("──────── "+AppGroups.Title(group)+" ────────"));
                items.AddRange(section);
            }
            return items;
        }
        void LoadKinds() {
            try {
                string path=Path.Combine(folder,"state","app-kinds.json");
                if(File.Exists(path)) HeadsetApp.Kinds=json.Deserialize<Dictionary<string,string>>(File.ReadAllText(path,Encoding.UTF8)) ?? new Dictionary<string,string>(StringComparer.Ordinal);
            } catch(Exception) { }
        }
        // Read again (Refresh list, a dropped APK), the list keeps the app that is chosen: only favourites are saved for the next
        // start, so it jumped to the first favourite. `show` chooses another one: the app just dropped.
        void UpdateChoices(string show=null) {
            HeadsetApp current=selected.SelectedItem as HeadsetApp;
            string previous=show ?? (current!=null ? current.package : preferredPackage);
            selected.Items.Clear();
            LoadKinds();
            foreach(object item in ListItems(catalog==null?null:catalog.apps,chosen)) selected.Items.Add(item);
            if(selected.Items.Count>0) {
                int first=-1;
                for(int i=0;i<selected.Items.Count;i++) {
                    HeadsetApp app=selected.Items[i] as HeadsetApp;
                    if(app==null)continue;
                    if(first<0)first=i;
                    if(app.package==previous){first=i;break;}
                }
                if(first>=0)selected.SelectedIndex=first;
            }
            UpdateActionButtons();
            ShowIdleStatus();
        }
        static string RemovalNote(HeadsetApp app) {
            if(app==null) return "";
            if(app.RemovalState=="protected") return "Remove app is disabled ("+app.label+" is protected or a system app).";
            if(app.RemovalState=="unverified") return "Refresh list to verify whether "+app.label+" can be removed.";
            return "";
        }
        void ShowIdleStatus() {
            if(catalog==null) { message.Text="Refresh list reads the apps installed in the headset the first time."; return; }
            DateTimeOffset updated;
            string stamp=DateTimeOffset.TryParse(catalog.updated_utc,out updated) ? updated.ToLocalTime().ToString("dd/MM HH:mm") : catalog.updated_utc;
            HeadsetApp current=selected.SelectedItem as HeadsetApp;
            string note=RemovalNote(current);
            if(current!=null && current.Group==AppGroups.Sys) {
                message.Text=current.label+": "+AppGroups.Note(current.package)+(current.CanOpen ? "" : " Listed here, not opened from here.");return;
            }
            message.Text=String.IsNullOrEmpty(note)
                ? "List saved at "+stamp+" · you can also open apps in the headset."
                : "List saved at "+stamp+" · "+note;
        }
        void UpdateActionButtons() {
            HeadsetApp app=selected.SelectedItem as HeadsetApp;
            open.Enabled=!busy && app!=null && app.CanOpen;
            remove.Enabled=!busy && app!=null && app.RemovalState=="removable";
            closeApp.Visible=app!=null && openedHere.ContainsKey(app.package);closeApp.Enabled=!busy;
            string note=RemovalNote(app);
            remove.AccessibleDescription=String.IsNullOrEmpty(note) ? "Remove app" : note;
        }
        void SetBusy(bool value) { busy=value;requireBackup.Enabled=!value;add.Enabled=refresh.Enabled=selected.Enabled=install.Enabled=steamLink.Enabled=!value;UpdateActionButtons(); }
        void DisarmRemove() { if(removeOffer!=null && message.Text.StartsWith("This removes")) message.Text="";removeOffer=null;remove.Text="Remove app";reopenOffer=null;open.Text=OpenText; }
        async Task<Dictionary<string,object>> Run(string action,string component,string apk=null,string sha256=null,bool backupRequired=false,string package=null,Action<string> progress=null,bool fresh=false,bool closeOther=false,bool withoutControllers=false,string pid=null) {
            if(blocked()) throw new InvalidOperationException("Finish the other headset operation before opening, updating or removing apps.");
            string active=liveRun();
            bool usb=preferUsb!=null && preferUsb();
            return await Task.Run(delegate {
                string script=Path.Combine(folder,"StandaloneControl","app_catalog.py");
                ProcessStartInfo info=new ProcessStartInfo {
                    FileName=RuntimePaths.PythonExecutable,
                    Arguments="-B "+LauncherForm.Quote(script)+" --action "+action+
                        (component==null?"":" --component "+LauncherForm.Quote(component))+
                        (package==null?"":" --package "+LauncherForm.Quote(package))+
                        (apk==null?"":" --apk "+LauncherForm.Quote(apk))+
                        (sha256==null?"":" --sha256 "+LauncherForm.Quote(sha256))+(backupRequired?" --require-backup":"")+(fresh?" --fresh":"")+(closeOther?" --close-other":"")+(withoutControllers?" --without-controllers":"")+(pid==null?"":" --pid "+LauncherForm.Quote(pid))+
                        (active==null?"":" --live-run "+LauncherForm.Quote(active)),
                    UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
                    StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=folder
                };
                ConnectionEnv.Apply(info,usb);
                using(Process process=Process.Start(info)) {
                    Task<string> stderr=process.StandardError.ReadToEndAsync();
                    string output=null,line;StringBuilder completeOutput=new StringBuilder();
                    while((line=process.StandardOutput.ReadLine())!=null) {
                        completeOutput.AppendLine(line);
                        if(action=="install-open"&&line.StartsWith("PFDM_APK_PROGRESS ",StringComparison.Ordinal)) {
                            var update=json.Deserialize<Dictionary<string,object>>(line.Substring("PFDM_APK_PROGRESS ".Length));
                            if(progress!=null)progress(Convert.ToString(update["stage"]));
                        }else output=line;
                    }
                    process.WaitForExit();string error=stderr.Result;
                    File.WriteAllText(Path.Combine(folder,"state","app-catalog-last-result.json"),
                        json.Serialize(new { action=action,component=component,utc=DateTimeOffset.UtcNow.ToString("o"),exit_code=process.ExitCode,output=completeOutput.ToString(),error=error }),Encoding.UTF8);
                    Dictionary<string,object> reply=json.Deserialize<Dictionary<string,object>>(output);
                    if(process.ExitCode!=0 || !(bool)reply["success"]) throw new InvalidOperationException(
                        reply.ContainsKey("error") ? Convert.ToString(reply["error"]) : "The app operation could not be confirmed. See the app log.");
                    return (Dictionary<string,object>)reply["result"];
                }
            });
        }
        void DropProgress(string stage) {
            if(IsDisposed||Disposing)return;
            if(InvokeRequired){BeginInvoke((Action)delegate {DropProgress(stage);});return;}
            if(stage=="backup")message.Text="Backing up the installed APK…";
            else if(stage=="install")message.Text="Installing APK…";
            else if(stage=="open")message.Text="Opening the app…";
        }
        // The last line after a dropped APK: the app is open and the control window takes over.
        internal static string DroppedOpenLine(Dictionary<string,object> result) {
            return DroppedLabel(result)+" is open on the headset. Use the control window to control it.";
        }
        internal static string DroppedLabel(Dictionary<string,object> result) {
            object label;string name=result!=null&&result.TryGetValue("label",out label)?(label as string):null;
            return String.IsNullOrWhiteSpace(name)?"The app":name.Trim();
        }
        // A line that names the control window or a question in the
        // headset follows what happens next. "Use the control window" waits until that window exists; when the session ends
        // the line says the app is still open; a question answered in the headset takes its line away.
        internal Func<bool> ControlWindowOpen;
        string windowLineApp,windowLinePackage;
        const string QuestionLineStart="The headset is asking \"";
        bool WindowLineShown() { return windowLineApp!=null && message.Text.StartsWith(windowLineApp+" is open on the headset.",StringComparison.Ordinal); }
        internal void ControlWindowShown() { if(WindowLineShown()) message.Text=windowLineApp+" is open on the headset. Use the control window to control it."; }
        const string LookAtControl=" Look at the control window.";
        int closedWindowsRead;
        internal void ClosedFromControl(System.Collections.IList packages) {
            // Status is read repeatedly. Consume each completed close only once, even after a reopen.
            while(closedWindowsRead<packages.Count) {
                string package=packages[closedWindowsRead++] as string;
                if(String.IsNullOrEmpty(package))continue;
                bool owned=openedHere.Remove(package);
                bool closedLine=package==windowLinePackage && WindowLineShown();
                if(package==windowLinePackage) {
                    if(closedLine)message.Text=windowLineApp+" closed in the headset.";
                    windowLineApp=windowLinePackage=null;
                }
                var app=selected.SelectedItem as HeadsetApp;
                if(app==null || app.package!=package)continue;
                if(!owned && reopenOffer!=package && !closedLine)continue;
                if(reopenOffer==package) { reopenOffer=null;open.Text=OpenText; }
                UpdateActionButtons();
                if(!busy && removeOffer==null && !closedLine && !WindowLineShown()) {
                    message.Text=app.label+" closed in the headset.";
                }
            }
        }
        internal void SessionEnded() {
            closedWindowsRead=0;
            if(WindowLineShown()) message.Text=windowLineApp+" is still open on the headset.";
            else if(message.Text.EndsWith(LookAtControl,StringComparison.Ordinal))
                message.Text=message.Text.Substring(0,message.Text.Length-LookAtControl.Length);
            windowLineApp=windowLinePackage=null;
        }
        internal Action RefreshHeadsetQuestion;
        const string ControllerSteps="Dismiss it, start Motion controllers mode, then press the \"Open on headset\" button.";
        const string AfterDismiss="Start Motion controllers mode, then press the \"Open on headset\" button.";
        internal void HeadsetQuestionShown(string title) {
            if(busy) return;
            if(title!=null && message.Text==AfterDismiss) ShowIdleStatus();
            if(!message.Text.StartsWith(QuestionLineStart,StringComparison.Ordinal)) return;
            if(title==null && message.Text.EndsWith(ControllerSteps,StringComparison.Ordinal)) {
                message.Text=AfterDismiss;
                return;
            }
            if(title==null || !message.Text.StartsWith(QuestionLineStart+title+"\"",StringComparison.Ordinal)) ShowIdleStatus();
        }
        // apk-tools (aapt2, apksigner, dll) are not in the offline ZIP and are downloaded from Google on first use.
        internal static bool ApkToolsNeeded(string appFolder) {
            string portableRoot=PortableRuntime.Root(appFolder);
            if(RuntimePaths.VerifiedPrivatePython(portableRoot)==null)return false;
            return PortableRuntime.MissingFirstUse(portableRoot).IndexOf("apk-tools")>=0;
        }
        internal Func<string,bool> OfferApkToolsDownload = null;
        bool EnsureApkTools() {
            if(!ApkToolsNeeded(folder))return true;
            string portableRoot=PortableRuntime.Root(folder);
            if(OfferApkToolsDownload!=null) {
                if(OfferApkToolsDownload(portableRoot))return true;
                message.Text="Not started: Android APK tools are not on this PC yet.";return false;
            }
            if(Environment.GetEnvironmentVariable("PFDM_FORBID_REAL_WINDOWS")=="1")return true;
            DialogResult answer=MessageBox.Show(FindForm(),
                "Installing or checking an APK requires Android APK tools.\n\n"+
                PortableSetupDialog.DownloadOffer(PortableSetupDialog.Tools(portableRoot)),
                "PFDM Manager",MessageBoxButtons.YesNo,MessageBoxIcon.Information);
            if(answer!=DialogResult.Yes) { message.Text="Not started: Android APK tools are not on this PC yet.";return false; }
            using(PortableSetupDialog preparation=new PortableSetupDialog(portableRoot))
                if(preparation.ShowDialog(FindForm())!=DialogResult.OK||ApkToolsNeeded(folder)) { message.Text="Not started: Android APK tools are not on this PC yet.";return false; }
            return true;
        }
        async Task InstallDroppedApk(string file) {
            if(busy)return;
            if(!EnsureApkTools())return;
            DisarmRemove();UpdatePreviousApk(null);SetBusy(true);message.Text="Inspecting APK signature and version…";
            try {
                await ApkDropFlow.Run(file,
                    async path=>{ Dictionary<string,object> installed=await Run("install-open",null,path,null,true,null,DropProgress);UpdatePreviousApk(installed);return installed; },
                    AnswerDroppedLaunch,
                    delegate(Dictionary<string,object> result) {LoadCache();UpdateChoices(TextOf(result,"package"));message.Text="Opening the app…";beginDroppedControl(result);windowLineApp=DroppedLabel(result);windowLinePackage=TextOf(result,"package");
                        message.Text=ControlWindowOpen==null||ControlWindowOpen()?DroppedOpenLine(result):windowLineApp+" is open on the headset. The control window is opening…";
                        object package;if(result!=null&&result.TryGetValue("package",out package)&&package is string) {object launch;openedHere[(string)package]=Pid(result.TryGetValue("launch",out launch)?launch as Dictionary<string,object>:null);UpdateActionButtons();}});
            } catch(Exception error) {message.Text=error.Message;}
            finally {
                SetBusy(false);
                if(message.Text.StartsWith(QuestionLineStart,StringComparison.Ordinal)) RefreshHeadsetQuestion?.Invoke();
            }
        }
        async Task InstallApk() {
            if(busy)return;
            using(OpenFileDialog picker=new OpenFileDialog { Title=Language.Show("Select an APK to install or update on the headset"),Filter="Android package (*.apk)|*.apk",CheckFileExists=true,Multiselect=false }) {
                if(picker.ShowDialog(FindForm())!=DialogResult.OK)return;
                await InstallFile(picker.FileName);
            }
        }
        // Inspects one unchanged APK file and installs it in place, keeping the app's data.
        internal static string InstallConfirmation(Dictionary<string,object> result) {
            var after=(Dictionary<string,object>)result["after"];
            string installed="Version "+after["version_name"]+" is installed on the headset.";
            // "before" is empty only when the headset's own package list confirmed the app was absent.
            if(result["before"]==null)return installed+" It was not on the headset before, so there was nothing to back up.";
            object hash;
            bool saved=result.TryGetValue("backup_sha256",out hash) && !String.IsNullOrWhiteSpace(hash as string);
            return installed+(saved?" A copy of the previous APK was saved. App file only. Your data isn't in this copy.":" The previous APK could not be backed up.");
        }
        static bool IsHex64(string value) {
            if(value==null||value.Length!=64)return false;
            for(int i=0;i<value.Length;i++) { char c=value[i]; if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')||(c>='A'&&c<='F')))return false; }
            return true;
        }
        static string Sha256File(string path) {
            using(FileStream stream=File.OpenRead(path))
            using(SHA256 sha=SHA256.Create()) {
                byte[] digest=sha.ComputeHash(stream);
                StringBuilder sb=new StringBuilder(digest.Length*2);
                foreach(byte b in digest)sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }
        // Verify before.apk stays strictly inside the APK update backup folder and matches backup_sha256.
        internal static string ResolvePreviousApk(string appFolder,Dictionary<string,object> result) {
            if(String.IsNullOrWhiteSpace(appFolder)||result==null)return null;
            object beforeVal,backupVal,hashVal;
            if(!result.TryGetValue("before",out beforeVal)||beforeVal==null)return null;
            string backupDir=result.TryGetValue("backup",out backupVal)?(backupVal as string):null;
            string expectedHash=result.TryGetValue("backup_sha256",out hashVal)?(hashVal as string):null;
            if(String.IsNullOrWhiteSpace(backupDir)||!IsHex64(expectedHash))return null;
            try {
                string root=Path.GetFullPath(Path.Combine(appFolder,"..",".backups","apk-updates"));
                string prefix=root.EndsWith(Path.DirectorySeparatorChar.ToString(),StringComparison.Ordinal)?root:root+Path.DirectorySeparatorChar;
                string fullDir=Path.GetFullPath(backupDir);
                if(!fullDir.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))return null;
                if(!Directory.Exists(fullDir)||new DirectoryInfo(fullDir).LinkTarget!=null)return null;
                string apkPath=Path.GetFullPath(Path.Combine(fullDir,"before.apk"));
                if(!apkPath.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))return null;
                if(!string.Equals(Path.GetFileName(apkPath),"before.apk",StringComparison.OrdinalIgnoreCase))return null;
                if(!File.Exists(apkPath)||new FileInfo(apkPath).LinkTarget!=null)return null;
                if(apkPath.IndexOf('"')>=0)return null;
                if(!string.Equals(Sha256File(apkPath),expectedHash,StringComparison.OrdinalIgnoreCase))return null;
                return apkPath;
            } catch(Exception) { return null; }
        }
        internal static string ExplorerSelectArguments(string apkPath) {
            if(String.IsNullOrWhiteSpace(apkPath)||apkPath.IndexOf('"')>=0)throw new ArgumentException("Invalid APK path.");
            return "/select,\""+apkPath+"\"";
        }
        internal void UpdatePreviousApk(Dictionary<string,object> result) {
            string resolved=ResolvePreviousApk(folder,result);
            previousApkPath=resolved;previousApkResult=resolved!=null?result:null;
            showPreviousApk.Visible=resolved!=null;
            layout.SetColumnSpan(message,resolved!=null?2:3);
        }
        internal void RevealPreviousApk() {
            if(previousApkResult==null||previousApkPath==null)return;
            string verified=ResolvePreviousApk(folder,previousApkResult);
            if(verified==null) { UpdatePreviousApk(null);message.Text="The saved copy of the previous APK is no longer available.";return; }
            try {
                if(OpenBackupInExplorer!=null) OpenBackupInExplorer(verified);
                else Process.Start(new ProcessStartInfo { FileName="explorer.exe",Arguments=ExplorerSelectArguments(verified),UseShellExecute=true });
            } catch(Exception ex) { message.Text="Could not open the backup folder: "+ex.Message; }
        }
        async Task InstallFile(string file) {
            if(!EnsureApkTools())return;
            UpdatePreviousApk(null);SetBusy(true);message.Text="Inspecting APK signature and version…";
            try {
                Dictionary<string,object> metadata=await Run("inspect-apk",null,file);
                message.Text="Installing version "+metadata["version_name"]+" and keeping existing app data…";
                Dictionary<string,object> result=await Run("install-apk",null,file,Convert.ToString(metadata["sha256"]),requireBackup.Checked);
                Dictionary<string,object> after=(Dictionary<string,object>)result["after"];
                if(Convert.ToString(metadata["package"])=="com.valvesoftware.steamlinkvr")
                    SteamLinkUpdate.Compared(new Dictionary<string,object> { {"state","up_to_date"},{"installed_version",after["version_name"]},{"installed_version_code",after["version_code"]},{"apk_version",metadata["version_name"]},{"apk_version_code",metadata["version_code"]} });
                UpdatePreviousApk(result);
                message.Text=InstallConfirmation(result);
            } catch(Exception ex) { message.Text=ex.Message; }
            finally { SetBusy(false); }
        }
        async Task UpdateSteamLink() {
            if(busy)return;
            if(!EnsureApkTools())return;
            string confirmed=steamLinkOffer;
            SetBusy(true);message.Text="Comparing Steam Link on the headset with the one that ships with SteamVR…";
            Dictionary<string,object> found=null;
            try { found=await Run("check-steamlink",null); }
            catch(Exception ex) { message.Text=ex.Message; }
            finally { SetBusy(false); }
            if(found==null)return;
            SteamLinkUpdate.Compared(found);
            string state=Convert.ToString(found["state"]);
            if(state=="apk_not_found" && Convert.ToString(found["source_state"])=="steamvr_not_found") { message.Text="SteamVR was not found on this PC. Install or run SteamVR, then check again.";return; }
            if(state=="apk_not_found") { message.Text="SteamVR was found, but the Steam Link APK is not in the expected folder. Repair or update SteamVR, then check again.";return; }
            // The folder SteamVR keeps the APK in is not shown: it took two of the three lines and cut what the person has to read.
            string source="";
            string shipped=Convert.ToString(found["apk_version"]),installed=Convert.ToString(found["installed_version"]);
            string installedBuild=Convert.ToString(found["installed_version_code"]);
            string newer="Steam Link build "+installedBuild+" on the headset is newer than build "+Convert.ToString(found["apk_version_code"])+" from SteamVR.";
            // A saved older build need not be the direct predecessor. When the new one does not connect (a
            // SteamVR beta), the same button puts that build back: first press says so, second does it.
            object previousValue;
            Dictionary<string,object> previous=found.TryGetValue("previous",out previousValue)?previousValue as Dictionary<string,object>:null;
            if((state=="up_to_date"||state=="installed_is_newer") && previous!=null) {
                string build=Convert.ToString(previous["version_code"]);
                string restore="restore:"+installedBuild+":"+build+":"+Convert.ToString(previous["sha256"]);
                if(confirmed!=restore) {
                    message.Text=(state=="installed_is_newer"?newer:"The headset and SteamVR both have Steam Link build "+installedBuild+".")+
                        " If it does not connect, press the \"Put back Steam Link\" button to install saved build "+build+". The app's data is kept.";
                    steamLinkOffer=restore;steamLink.Text="Put back Steam Link";
                    return;
                }
                SetBusy(true);message.Text="Putting the earlier Steam Link back on the headset…";
                try {
                    await Run("restore-steamlink",null,null,null,false,"com.valvesoftware.steamlinkvr");
                    message.Text="Steam Link build "+build+" is back on the headset.";
                } catch(Exception ex) { message.Text=ex.Message; }
                finally { SetBusy(false); }
                return;
            }
            if(state=="up_to_date") { message.Text=source+"Steam Link "+installed+" on the headset is the one that ships with SteamVR. Nothing to update.";return; }
            if(state=="installed_is_newer") { message.Text=newer+" Nothing was changed.";return; }
            // No question box: the first press reports what was found and arms the button; the second press installs.
            string offer=state+":"+installedBuild+":"+Convert.ToString(found["apk_sha256"]);
            if(confirmed!=offer) {
                bool sameName=state!="not_installed" && shipped==installed;
                string action=(state=="not_installed"?"Install":"Update")+" Steam Link "+shipped;
                string beta=SteamLinkUpdateState.FromBeta(found)?" SteamVR on this PC is a beta version, and its Steam Link may not connect to the headset.":"";
                // Valve ships new builds under the same version number: say "newer build", or the offer looks like the same version again.
                message.Text=source+(state=="not_installed"?"Steam Link is not installed on the headset. SteamVR ships "+shipped+".":
                    sameName?"SteamVR ships a newer build of Steam Link "+shipped+" than the one on the headset.":"Steam Link "+installed+" is on the headset. SteamVR ships "+shipped+".")+
                    beta+" Press "+action+" to "+(state=="not_installed"?"install it.":"update it. The app's data is kept.");
                steamLinkOffer=offer;steamLink.Text=action;
                return;
            }
            await InstallFile(Convert.ToString(found["apk"]));
        }
        // No question box: the first press says what will be removed and arms the button; a second press with the same app removes it.
        async Task RemoveApp() {
            HeadsetApp app=selected.SelectedItem as HeadsetApp;if(app==null || busy)return;
            if(removeOffer!=app.package) {
                removeOffer=app.package;remove.Text="Confirm";  // the name is in the line below; on the button it did not fit, nor did "Confirm removal"
                message.Text="This removes "+app.label+" ("+app.package+") from the headset, with its data. "+
                    (requireBackup.Checked?"The app file is copied to this PC first. ":"No copy is made first. ")+"Press the \"Confirm\" button to remove it.";
                return;
            }
            DisarmRemove();UpdatePreviousApk(null);
            SetBusy(true);message.Text=requireBackup.Checked?"Copying "+app.label+" to this PC, then removing it…":"Removing "+app.label+"…";
            try {
                Dictionary<string,object> result=await Run("remove-app",null,null,null,requireBackup.Checked,app.package);
                LoadCache();UpdateChoices();
                message.Text=app.label+" was removed. The headset no longer lists it. Receipt: "+result["backup"];
            } catch(Exception ex) { message.Text=ex.Message; }
            finally { SetBusy(false); }
        }
        async Task RefreshApps() {
            if(busy)return;SetBusy(true);message.Text="Refreshing the installed app list…";
            try { await Run("refresh",null);LoadCache();UpdateChoices(); }
            catch(Exception ex) { message.Text=ex.Message; }
            finally { SetBusy(false); }
        }
        void SaveChoices(HashSet<string> packages,string preferred) {
            List<string> ordered=new List<string>(packages);
            if(ordered.Remove(preferred))ordered.Insert(0,preferred);
            Directory.CreateDirectory(Path.GetDirectoryName(pins));
            string temp=pins+"."+Guid.NewGuid().ToString("N")+".tmp";
            try {
                File.WriteAllText(temp,json.Serialize(ordered),Encoding.UTF8);
                if(File.Exists(pins))File.Replace(temp,pins,null);else File.Move(temp,pins);
            } finally { if(File.Exists(temp))File.Delete(temp); }
            chosen=packages;
            preferredPackage=ordered.Count==0 ? null : ordered[0];
        }
        async Task AddApps() {
            if(busy)return;
            if(catalog==null) await RefreshApps();
            if(catalog==null)return;
            using(AppPickerDialog picker=new AppPickerDialog(catalog.apps,chosen)) {
                if(picker.ShowDialog(FindForm())==DialogResult.OK) {
                    HashSet<string> result=picker.SelectedPackages;
                    HeadsetApp current=selected.SelectedItem as HeadsetApp;
                    SaveChoices(result,current==null ? null : current.package);UpdateChoices();
                }
            }
        }
        internal const string OpenText="Open on headset",ReopenText="Close and reopen";
        // A window in the headset Home stays where it was put, so an app that is already open may be out of view.
        // The first press says so and the button offers to close it and open it again, in front of the person.
        static string LaunchLine(string label,Dictionary<string,object> result) {
            object other;
            if(result.TryGetValue("closed_other",out other)&&other is string)
                return "Closed "+Convert.ToString(result.TryGetValue("other_label",out other)&&other is string?other:result["closed_other"])+" and asked the headset to open "+label+".";
            if(Flag(result,"reopened"))return "Closed "+label+" and asked the headset to open it again.";
            return Flag(result,"woke")?"Woke the headset and asked it to open "+label+".":"Asked the headset to open "+label+".";
        }
        internal Func<Action,bool> AllowLaunch;
        async Task OpenApp(string again=null) {
            HeadsetApp app=selected.SelectedItem as HeadsetApp;if(app==null || busy)return;
            // The recovery box is modeless. Never start a different app or
            // turn an old Open request into Close and reopen while it is up.
            if(liveRun()==null && AllowLaunch!=null && !AllowLaunch(async delegate {
                if(!IsDisposed && !blocked() && selected.SelectedItem==app && again==reopenOffer)
                    await OpenApp(again);
            }))return;
            DisarmRemove();
            bool fresh=again==app.package;
            SetBusy(true);message.Text=(fresh?"Closing and reopening ":"Opening ")+app.label+" in the headset…";
            try {
                Dictionary<string,object> result=await AnswerLaunchQuestions(app.label,app.component,await Run("launch",app.component,fresh:fresh),fresh,false);
                if(result==null)return;
                string where=liveRun()!=null?LookAtControl:" Start mirroring or a control mode to see it on this PC.";
                if(!Flag(result,"already_open")&&!Flag(result,"already_running")) openedHere[app.package]=Pid(result);
                if(Flag(result,"already_open")) {
                    reopenOffer=app.package;open.Text=ReopenText;
                    message.Text=app.label+" was already open in the headset, where it was left. Not in view? Press "+ReopenText+".";
                }
                else message.Text=LaunchLine(app.label,result)+where;
            }
            catch(Exception ex) { message.Text=ex.Message; }
            finally {
                SetBusy(false);
                if(message.Text.StartsWith(QuestionLineStart,StringComparison.Ordinal)) RefreshHeadsetQuestion?.Invoke();
            }
        }
        // The questions a launch can come back with, asked the same way for the app list and for a dropped APK:
        // another VR app in front, or controllers needed and none on. Returns the launch that went ahead, or null
        // when nothing was opened (the line says why; after a drop it also says the app is installed).
        async Task<Dictionary<string,object>> AnswerLaunchQuestions(string label,string component,Dictionary<string,object> result,bool fresh,bool installed) {
            string notOpened=installed?label+" was installed but not opened.":"Nothing was opened.";
            object other;
            if(result!=null&&result.TryGetValue("needs_close",out other)&&other is string) {
                object otherLabel;string openLabel=result.TryGetValue("other_label",out otherLabel)&&otherLabel is string?(string)otherLabel:(string)other;
                using(CloseImmersiveDialog ask=new CloseImmersiveDialog(openLabel,label))
                    if(ask.ShowDialog(FindForm())!=DialogResult.Yes) { message.Text=openLabel+" stays open in the headset. "+(installed?notOpened:"Nothing was changed.");return null; }
                message.Text="Closing "+openLabel+" and opening "+label+" in the headset…";
                result=await Run("launch",component,fresh:fresh,closeOther:true);
            }
            if(Flag(result,"needs_controllers")) {
                DialogResult answer;
                using(CloseImmersiveDialog ask=new CloseImmersiveDialog("Controllers needed",CloseImmersiveDialog.ControllersQuestion(label),
                        CloseImmersiveDialog.VirtualControllers,CloseImmersiveDialog.ControllersOn))
                    answer=ask.ShowDialog(FindForm());
                if(answer==DialogResult.Yes) {
                    // With the Manager's virtual controllers on, the headset does not ask and the app opens.
                    message.Text="Starting virtual controllers for "+label+"…";
                    if(!await StartVirtualControllers()) { message.Text="The virtual controllers did not start, so "+label+" was not opened."+(installed?" It is installed.":"")+" Try Motion controllers mode, under See or control the headset.";return null; }
                    message.Text="Opening "+label+" with virtual controllers…";
                    result=await Run("launch",component,fresh:fresh,closeOther:true,withoutControllers:true);
                }
                else if(answer==DialogResult.No) {
                    message.Text="Opening "+label+" in the headset…";
                    result=await Run("launch",component,fresh:fresh,closeOther:true);
                    if(Flag(result,"needs_controllers")) { message.Text="The headset still sees no controllers. Switch them on, or choose "+CloseImmersiveDialog.VirtualControllers+"."+(installed?" "+notOpened:"");return null; }
                }
                else { message.Text=notOpened;return null; }
            }
            string question=TextOf(result,"headset_question");
            if(!String.IsNullOrEmpty(question)) {
                // FW191 can ask even for a sideloaded VR app it lists as controllerType 0.
                if(Flag(result,"controller_question")) {
                    message.Text=QuestionLineStart+question+"\". "+(installed?"App installed. ":"")+
                        ControllerSteps;
                    return null;
                }
                message.Text=QuestionLineStart+question+"\". "+notOpened+
                    (liveRun()==null?" Answer in the headset or when the buttons appear above.":" Answer in the control window.");
                return null;
            }
            if(!Flag(result,"requested")) { message.Text=notOpened;return null; }
            return result;
        }
        async Task<Dictionary<string,object>> AnswerDroppedLaunch(Dictionary<string,object> installed) {
            LoadCache();UpdateChoices(TextOf(installed,"package"));
            object value;string label=installed.TryGetValue("label",out value)&&value is string?((string)value).Trim():"The app";
            string component=installed.TryGetValue("component",out value)?value as string:null;
            Dictionary<string,object> launch=installed.TryGetValue("launch",out value)?value as Dictionary<string,object>:null;
            if(component==null||launch==null) { message.Text=label+" was installed but not opened.";return null; }
            return await AnswerLaunchQuestions(label,component,launch,false,true);
        }
        async Task CloseOpenedApp() {
            HeadsetApp app=selected.SelectedItem as HeadsetApp;if(app==null || busy || !openedHere.ContainsKey(app.package))return;
            SetBusy(true);message.Text="Closing "+app.label+" in the headset…";
            try {
                Dictionary<string,object> result=await Run("close-app",null,package:app.package,pid:openedHere[app.package]);
                openedHere.Remove(app.package);
                message.Text=Flag(result,"opened_again")?app.label+" was left open: it was opened again in the headset.":
                    Flag(result,"was_running")?app.label+" closed in the headset.":app.label+" was no longer open in the headset.";
            }
            catch(Exception ex) { message.Text=ex.Message; }
            finally { SetBusy(false); }
        }
        // Up to a minute for the control window to report Motion controllers mode live.
        async Task<bool> StartVirtualControllers() {
            if(startControllers==null || controllersLive==null)return false;
            if(controllersLive())return true;
            startControllers();
            for(int i=0;i<120;i++) { await Task.Delay(500); if(controllersLive())return true; }
            return false;
        }
        static string TextOf(Dictionary<string,object> result,string name) { object value;return result!=null && result.TryGetValue(name,out value) ? value as string : null; }
        static string Pid(Dictionary<string,object> result) { object value;return result!=null && result.TryGetValue("pid",out value) && value is string ? (string)value : null; }
        static bool Flag(Dictionary<string,object> result,string name) { object value;return result!=null && result.TryGetValue(name,out value) && value is bool && (bool)value; }
    }
}
