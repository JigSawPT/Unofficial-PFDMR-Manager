using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace Pfdm.PcvrCandidate {
 internal sealed class SessionRun:IDisposable {
  internal SessionEvents Events;internal Process Native,Oem;internal ReferencePins Files;
  internal string Folder,Output,OemOutput,Failure;internal bool Preparing=true,Stopping,OemReady,PcReady,ResultRead,OwnsIntent,WakeCleanupUnknown,Linked;
  internal string PresentationMarker;internal bool PresentationPublished;internal ProcessPin GamePin;internal string TargetMonitor;internal bool InitialZOrderApplied;
  internal long Started=Stopwatch.GetTimestamp(),StopAt;private readonly object logLock=new object();private long logBytes;
  internal static double Age(long stamp){return(double)(Stopwatch.GetTimestamp()-stamp)/Stopwatch.Frequency;}
  internal static bool Exited(Process process){return process==null||process.HasExited;}
  internal void Log(string kind,string value){if(String.IsNullOrEmpty(Folder))return;lock(logLock){string line=DateTime.UtcNow.ToString("O",CultureInfo.InvariantCulture)+" "+kind+" "+value+Environment.NewLine;int size=Encoding.UTF8.GetByteCount(line);if(logBytes+size>1024*1024)return;try{File.AppendAllText(Path.Combine(Folder,"gui.log"),line,new UTF8Encoding(false));logBytes+=size;}catch(IOException){}catch(UnauthorizedAccessException){}}}
  internal void Stop(string failure=null){if(failure!=null&&Failure==null){Failure=failure;Log("failure",failure);}if(!Stopping){Stopping=true;StopAt=Stopwatch.GetTimestamp();Log("stop","requested");}if(Events!=null)Events.RequestStop();if(Directory.Exists(Output)){string marker=Path.Combine(Output,"stop.request");try{if(!File.Exists(marker))Protocol.WriteNew(marker,"GUI requested normal generation Stop\n");}catch(IOException){}}}
  private FileStream presentationLock;
  internal void ReservePresentation(string path,string intent){
   if(!Linked){Protocol.WriteNew(path,intent);OwnsIntent=true;return;}
   // The existing connection owns headset recovery. Exclude another presentation
   // while this one runs, but a killed GUI must not leave a fictitious OEM session.
   presentationLock=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.Read,4096,FileOptions.DeleteOnClose);
   presentationLock.Write(Encoding.UTF8.GetBytes(intent));
   presentationLock.Flush();
  }
  public void Dispose(){
   if(presentationLock!=null)presentationLock.Dispose();
   if(PresentationMarker!=null)try{if(File.Exists(PresentationMarker)){Dictionary<string,object> marker=Protocol.Json(PresentationMarker);if(Convert.ToString(marker["native_session"],CultureInfo.InvariantCulture)==Events.Token)File.Delete(PresentationMarker);else Log("presentation.marker_changed","Marker retained because its session changed.");}}catch(Exception e){Log("presentation.marker_cleanup",e.Message);}
   if(Native!=null)Native.Dispose();if(Oem!=null)Oem.Dispose();if(Events!=null)Events.Dispose();if(Files!=null)Files.Dispose();}
 }
 // Persisted PC VR Direct window options (HeadsetLauncher/state/pcvr-options.json).
 // Virtual controllers are off by default so physical controllers work without unticking;
 // any choice the person already saved stays as they left it.
 internal static class PcvrOptions {
  internal static string File(string workspaceRoot){return Path.Combine(workspaceRoot,"HeadsetLauncher","state","pcvr-options.json");}
  internal static bool LoadVirtualControllers(string workspaceRoot){
   try{
    string path=File(workspaceRoot);
    if(!System.IO.File.Exists(path))return false;
    Dictionary<string,object> data=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(System.IO.File.ReadAllText(path,Encoding.UTF8));
    object value;
    return data!=null&&data.TryGetValue("virtual_controllers",out value)&&value is bool&&(bool)value;
   }catch(Exception){return false;}
  }
  internal static void SaveVirtualControllers(string workspaceRoot,bool enabled){
   try{
    string path=File(workspaceRoot);
    Directory.CreateDirectory(Path.GetDirectoryName(path));
    Dictionary<string,object> data=null;
    try{if(System.IO.File.Exists(path))data=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(System.IO.File.ReadAllText(path,Encoding.UTF8));}catch(Exception){}
    if(data==null)data=new Dictionary<string,object>();
    data["virtual_controllers"]=enabled;
    string tmp=path+"."+Process.GetCurrentProcess().Id+"."+Guid.NewGuid().ToString("N").Substring(0,8)+".tmp";
    try{
     System.IO.File.WriteAllText(tmp,new JavaScriptSerializer().Serialize(data),new UTF8Encoding(false));
     if(System.IO.File.Exists(path))System.IO.File.Replace(tmp,path,null);else System.IO.File.Move(tmp,path);
    }finally{try{if(System.IO.File.Exists(tmp))System.IO.File.Delete(tmp);}catch(Exception){}}
   }catch(Exception){}
  }
 }
 // What section 1 of the main window chose; the PC VR window no longer asks for these again.
 internal sealed class SessionSettings { public bool Wifi=true,SixDof,Stereo,PanelsOff=true; public int Fps=60;
  internal string Summary(){return (Wifi?"Wi-Fi":"USB")+" \u00b7 "+(SixDof?"6DoF":"3DoF")+" \u00b7 "+(Stereo?"3D Half SBS":"2D left eye")+" \u00b7 "+Fps+" fps \u00b7 headset displays "+(PanelsOff?"off":"on");} }
 internal sealed class SessionForm:PFDMHeadset.Shown.Form {
  private readonly string workspace,candidate,recovery,activeMarker;private readonly bool testInput;private readonly RecoveryGate recoveryGate=new RecoveryGate();private string recoveryWriteFailure;
  private readonly ComboBox games=new ComboBox(),displays=new ComboBox(),views=new ComboBox(),connection=new ComboBox(),tracking=new ComboBox();
  private readonly NumericUpDown fps=new NumericUpDown();private readonly TrackBar fpsSlider=new TrackBar();private readonly CheckBox fullscreen=new CheckBox(),panelsOff=new CheckBox();
  private readonly Button refresh=new Button(),start=new Button(),stop=new Button();private readonly Label status=new Label(),settingsLine=new Label(),shortcutsLine=new Label();
  private bool fullscreenKeyDown,managerKeyDown,fullscreenSyncing;private long fullscreenSentAt;
  // An empty list says so instead of staying blank.
  internal const string NoGame="No game running",NoMonitor="No monitor found";
  // The status line says the next step.
  internal const string ChooseText="Choose the game and the monitor, then press the \"Show game on monitor\" button.",NoGameText="No game is running in SteamVR yet. Start one, then press the \"Refresh\" button.",NoMonitorText="No monitor found. Connect one, then press the \"Refresh\" button.",EndedText="The game has closed. Start a game in SteamVR, then press the \"Refresh\" button.";
  // On the headset the SteamVR menu stays in front of
  // a game when the game itself starts SteamVR, or for an OpenXR game started outside Steam, through Steam Link and Virtual Desktop.
  internal const bool ShowSteamVrMenuLine=true;
  internal const string SteamVrMenuText="The SteamVR menu can stay in front of a game. Choose Resume Game, or press the controller's System button.";
  // Basic keys, as implemented in SessionLauncher.GlobalFullscreenKey, confined_mouse.py, pcvr_pad.py and PFDMHeadset.cs.
  internal const string ShortcutsText="Keys: RCtrl+F fullscreen / window \u00b7 RCtrl+M Manager / instructions \u00b7 RCtrl+Esc release mouse \u00b7 Ctrl+Alt+F10 take back headset control";
  internal const string ShortcutsTextNoRecoveryKey="Keys: RCtrl+F fullscreen / window \u00b7 RCtrl+M Manager / instructions \u00b7 RCtrl+Esc release mouse";
  private readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();private CancellationTokenSource preparation;private SessionRun run;private bool closing,busy,forceClose;
  // Connection of the headset to this PC (Steam Link or Virtual Desktop). Independent of the mirror below.
  private readonly RadioButton linkSteam=new RadioButton(),linkDesktop=new RadioButton();private readonly Button linkButton=new Button();private readonly Label linkStatus=new Label();
  // Optional: this PC's mouse and keyboard act as the two VR controllers (own SteamVR driver, registered only while connected).
  private readonly CheckBox linkControllers=new CheckBox();
  // Profile 8M of the image study, Steam Link only, off unless ticked; StandaloneControl/stream_picture.py
  // writes SteamVR's stream settings before SteamVR starts and puts them back after Disconnect.
  private readonly CheckBox linkPicture=new CheckBox();
  internal const string SharperPictureText="Sharper picture through Steam Link";
  // Which OpenXR runtime Windows gives OpenXR games (OpenVR games do not use it). Read only; the button starts the elevated helper.
  private readonly Button checkSteamLink=new Button();private readonly Button closeSteamVr=new Button();private bool closingSteamVr;
  private readonly Label openXrLine=new Label();private readonly Button openXrSteamVr=new Button(),openXrDesktop=new Button();private OpenXrState openXrState;private bool openXrBusy;private string openXrNote,openXrNoteValue;
  private Process link;private string linkName,linkRun,linkLog,linkFile,linkWaitKey;private long linkWaitStart;private volatile string linkStop;private bool linkStopping,pendingLinkStop,linkStoppingNotified,keepWarningStatus;private List<ProcessPin> pendingCloseGames;private readonly object linkLogLock=new object();
  protected override bool ShowWithoutActivation { get { return testInput; } }
  protected override CreateParams CreateParams { get { CreateParams value=base.CreateParams;if(testInput)value.ExStyle|=0x08000000;return value; } }
  internal SessionForm(string workspaceRoot,string assetRoot,bool testInput,SessionSettings settings):this(workspaceRoot,assetRoot,testInput,settings,null){}
  internal SessionForm(string workspaceRoot,string assetRoot,bool testInput=false,SessionSettings settings=null,Func<SessionSettings> settingsSource=null){
   this.settingsSource=settingsSource;
   this.testInput=testInput;if(settings==null)settings=new SessionSettings();
   workspace=Protocol.LocalPath(workspaceRoot);candidate=Protocol.LocalPath(assetRoot);if(!String.Equals(candidate,Integration.AssetRoot(workspace),StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("Unexpected PC VR asset folder");recovery=Path.Combine(candidate,"recovery-required.json");activeMarker=Path.Combine(candidate,"active-oem-session.json");
   Text="Unofficial PFDMR Manager - PC VR Direct";AutoScaleMode=AutoScaleMode.Dpi;ClientSize=new Size(1000,LinkHeight+34+ViewTop+ViewTable);MinimumSize=new Size(740,300);StartPosition=FormStartPosition.CenterScreen;
   // Two cards with a symbol each. "View on this PC" names the main window's options in use,
   // the view-only Peek and the game on a monitor. The upper card is added by BuildLink.
   Panel monitorHost=new Panel{Dock=DockStyle.Fill,Padding=new Padding(18,8,18,10),AutoScroll=true};Panel monitorBox=new Panel{Name="pcViewCard",Dock=DockStyle.Fill,Padding=new Padding(18,10,18,6)};PFDMHeadset.Theme.Card(monitorBox);
   TableLayoutPanel table=new TableLayoutPanel{Dock=DockStyle.Fill,Padding=new Padding(0),ColumnCount=3,RowCount=5,BackColor=Color.Transparent};table.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,140));table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));table.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));monitorBox.Controls.Add(table);monitorBox.Controls.Add(shortcutsLine);monitorBox.Controls.Add(BuildViewTop());monitorHost.Controls.Add(monitorBox);Controls.Add(monitorHost);
   foreach(ComboBox box in new ComboBox[]{games,displays,views,connection,tracking})box.DropDownStyle=ComboBoxStyle.DropDownList;
   connection.Items.AddRange(new object[]{"Wi-Fi","USB"});connection.SelectedIndex=settings.Wifi?0:1;tracking.Items.AddRange(new object[]{"3DoF · rotation only","6DoF · rotation and position"});tracking.SelectedIndex=settings.SixDof?1:0;views.Items.AddRange(new object[]{"2D - left eye","3D - Half SBS"});views.SelectedIndex=settings.Stereo?1:0;fps.Minimum=30;fps.Maximum=90;fps.Value=Math.Max(30,Math.Min(90,settings.Fps));fps.Width=90;
   fullscreen.Text="Fullscreen on that monitor, without taking focus from the game";fullscreen.Checked=true;fullscreen.AutoSize=true;panelsOff.Text="Turn off the headset panels while mirroring to the PC";panelsOff.Checked=settings.PanelsOff;panelsOff.AutoSize=true;
   AddRow(table,0,"Running game",games);AddRow(table,1,"Target monitor",displays);table.Controls.Add(fullscreen,1,2);
   // Refresh is a small button next to the lists; Show game on monitor is the main button; the Fullscreen
   // button left (the box above also switches during the session, and RCtrl+F stays).
   refresh.Text="Refresh";refresh.Name="pcRefresh";refresh.Anchor=AnchorStyles.Left|AnchorStyles.Top;table.Controls.Add(refresh,2,0);
   FlowLayoutPanel buttons=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Fill,Margin=new Padding(0)};start.Text="Show game on monitor";stop.Text="Stop showing";stop.Enabled=false;buttons.Controls.AddRange(new Control[]{start,stop});table.Controls.Add(buttons,1,3);
   // What the main window chose, at the top of View on this PC, before the buttons that use it.
   settingsLine.Text=SettingsText(settings);
   // One status line that says the next step; the old instructions moved to the hover help of their buttons.
   status.Name="pcStatus";status.AutoSize=false;status.Dock=DockStyle.Fill;status.AutoEllipsis=true;status.Margin=new Padding(0,2,0,2);status.Text=!CanStart()?"WARNING - a previous session or restoration still needs checking; see the recovery markers and results.":ChooseText;table.Controls.Add(status,0,4);table.SetColumnSpan(status,3);
   shortcutsLine.Name="pcShortcuts";shortcutsLine.Dock=DockStyle.Bottom;shortcutsLine.AutoSize=false;shortcutsLine.Height=20;shortcutsLine.TextAlign=ContentAlignment.MiddleLeft;shortcutsLine.BackColor=Color.Transparent;shortcutsLine.UseMnemonic=false;UpdateShortcutsText();for(int row=0;row<4;row++)table.RowStyles.Add(new RowStyle(SizeType.AutoSize));table.RowStyles.Add(new RowStyle(SizeType.Percent,100));
   refresh.Click+=async delegate{await RefreshChoices();};start.Click+=async delegate{await StartSession();};stop.Click+=delegate{RequestStop();};games.SelectedIndexChanged+=delegate{UpdateStartEnabled();};displays.SelectedIndexChanged+=delegate{UpdateStartEnabled();};timer.Interval=1000;timer.Tick+=delegate{TickSession();TickLink();PruneEndedGames();};timer.Start();Shown+=async delegate{await RefreshChoices();};Microsoft.Win32.SystemEvents.DisplaySettingsChanged+=DisplaysChanged;FormClosed+=delegate{Microsoft.Win32.SystemEvents.DisplaySettingsChanged-=DisplaysChanged;};FormClosing+=OnClosing;SetBusy(false);
   fullscreen.CheckedChanged+=delegate{if(fullscreenSyncing)return;SessionRun current=run;if(current!=null&&current.PcReady&&!current.Stopping)SignalFullscreen(current,"box");};KeyPreview=true;FormClosed+=delegate{fullscreenHook.Stop();};
   KeyDown+=delegate(object sender,KeyEventArgs e){if(e.KeyCode==Keys.F&&(fullscreenKeyDown||RightControlDown())){if(!fullscreenKeyDown)RequestFullscreen();fullscreenKeyDown=true;e.Handled=e.SuppressKeyPress=true;}else if(e.KeyCode==Keys.M&&(managerKeyDown||RightControlDown())){if(!managerKeyDown)ToggleManagerOverPresentation();managerKeyDown=true;e.Handled=e.SuppressKeyPress=true;}};
   KeyUp+=delegate(object sender,KeyEventArgs e){if(e.KeyCode==Keys.F&&fullscreenKeyDown){fullscreenKeyDown=false;e.Handled=e.SuppressKeyPress=true;}else if(e.KeyCode==Keys.M&&managerKeyDown){managerKeyDown=false;e.Handled=e.SuppressKeyPress=true;}};
   ShowPlaceholders();BuildLink(monitorHost);MinimumSize=Size;
   arrangeView=delegate(bool narrow,float scale){
    table.SuspendLayout();
    foreach(Control item in new Control[]{fullscreen,buttons}){
     table.SetColumn(item,narrow?0:1);
     table.SetColumnSpan(item,narrow?3:1);
    }
    shortcutsLine.Height=(int)Math.Round((narrow?44:20)*scale);
    var top=monitorBox.Controls["pcViewTop"];
    top.Height=(int)Math.Round((narrow?270:ViewTop)*scale);
    top.PerformLayout();
    table.ResumeLayout(true);
   };
   timer.Tick+=delegate{UpdatePeek(!UpdateCloseSteamVr());};UpdatePeek();
   games.Name="pcGame";displays.Name="pcMonitor";views.Name="pcImage";connection.Name="pcConnection";tracking.Name="pcTracking";fps.Name="pcFps";fpsSlider.Name="pcFpsSlider";linkButton.Name="pcLink";
   refresh.Size=new Size(110,30);refresh.Margin=new Padding(8,2,0,2);start.Size=new Size(210,36);stop.Size=new Size(140,36);foreach(Button button in new Button[]{start,stop})button.Margin=new Padding(0,4,8,4);
   PFDMHeadset.Theme.Window(this);PFDMHeadset.Theme.Apply(this,start);UpdateLinkControls();settingsLine.ForeColor=SummaryInk;settingsLine.BackColor=PFDMHeadset.Theme.Raised;shortcutsLine.Font=PFDMHeadset.Theme.Font(9F,FontStyle.Regular);shortcutsLine.ForeColor=SummaryInk;
   PFDMHeadset.HoverHelp.Apply(this);
  }
  // Heights of the layout, in logical pixels: the upper card, and the top of View on this PC before the game lists.
  private const int LinkHeight=240,ViewTop=156,ViewTable=200;
  private static readonly Color SummaryInk=Color.FromArgb(201,204,210);
  internal const string TogetherText="For now, PC VR and Control can't run together.";
  // Why, without the mechanism.
  internal const string TogetherHelp="Each needs the headset to itself: Control restarts the headset's Home, which closes Steam Link or Virtual Desktop. Choosing Cursor or Motion controllers while connected asks first, then disconnects.";
  // What the guest mirror is (PcvrCoexistence: Raw, GuestMaxFps 30, 1080 in 2D, 720 in 3D).
  internal const string PeekNote="The headset's view in a window: Raw picture, up to 30 fps.";
  internal const string PeekHelp="Its size follows Quality in the main window, up to 1080 in 2D and 720 in 3D. Raw does not show some games' start screens.";
  private readonly Button peek=new Button(),checkMain=new Button();private readonly Label peekNote=new Label();
  // Set by the main window: the view-only mirror starts there (null, or the sentence that says why it cannot start now),
  // its button there decides whether this one may be pressed and what it says, and Check in main window brings it forward.
  internal Func<string> PeekRequested;internal Func<bool> PeekAvailable;internal Func<string> PeekCaption;internal Action ShowMainRequested;internal Func<bool> RecoveryShortcutAvailable;
  internal void UpdateShortcutsText(){string wanted=(RecoveryShortcutAvailable==null||RecoveryShortcutAvailable())?ShortcutsText:ShortcutsTextNoRecoveryKey;if(shortcutsLine.Text!=wanted)shortcutsLine.Text=wanted;}
  internal static string SettingsText(SessionSettings s){return "Main window options now: "+s.Summary();}
  private Control BuildViewTop(){
   Panel top=new Panel{Name="pcViewTop",Dock=DockStyle.Top,Height=ViewTop,BackColor=Color.Transparent};
   Label heading=PFDMHeadset.Theme.Heading(PFDMHeadset.Theme.Glyph.Monitor,"View on this PC");heading.Dock=DockStyle.None;
   settingsLine.Name="pcSettingsLine";settingsLine.AutoSize=false;settingsLine.AutoEllipsis=true;settingsLine.TextAlign=ContentAlignment.MiddleLeft;settingsLine.Padding=new Padding(8,0,8,0);settingsLine.Font=PFDMHeadset.Theme.Font(9F,FontStyle.Regular);
   checkMain.Name="pcCheckMain";checkMain.Text="Check in main window \u2197";checkMain.Font=PFDMHeadset.Theme.Font(9F,FontStyle.Bold);checkMain.Click+=delegate{Action show=ShowMainRequested;if(show!=null)show();};
   Panel line1=new Panel{BackColor=PFDMHeadset.Theme.Line},line2=new Panel{BackColor=PFDMHeadset.Theme.Line};
   PFDMHeadset.InfoRow peekTitle=new PFDMHeadset.InfoRow(new Label{Text="Peek at the headset",Font=PFDMHeadset.Theme.Font(10F,FontStyle.Bold),BackColor=Color.Transparent,AutoEllipsis=true},
    PeekHelp,0);
   peekTitle.Name="pcPeekTitle";
   peekNote.Name="pcPeekNote";peekNote.Text=PeekNote;peekNote.AutoEllipsis=true;peekNote.Font=PFDMHeadset.Theme.Font(9F,FontStyle.Regular);peekNote.ForeColor=PFDMHeadset.Theme.Muted;peekNote.BackColor=Color.Transparent;
   peek.Name="pcPeek";peek.Text="Start mirroring";peek.Font=PFDMHeadset.Theme.Font(10F,FontStyle.Bold);peek.Click+=delegate{
    Func<string> request=PeekRequested;string why=request==null?null:request();
    peekNote.Text=why??PeekNote;peekNote.ForeColor=why==null?PFDMHeadset.Theme.Muted:PFDMHeadset.Theme.Accent;UpdatePeek();};
   PFDMHeadset.InfoRow monitorTitle=new PFDMHeadset.InfoRow(new Label{Text="Show the PC VR game on a monitor (2D/3D)",Font=PFDMHeadset.Theme.Font(10F,FontStyle.Bold),BackColor=Color.Transparent,AutoEllipsis=true},
    "In 2D or Half SBS 3D, as chosen in the main window. Right Ctrl+F switches fullscreen while the game shows.",0);
   monitorTitle.Name="pcMonitorTitle";
   Label monitorNote=new Label{Name="pcMonitorNote",Text="Play or watch the game, in full quality, on a monitor, 2D or 3D.",AutoEllipsis=true,Font=PFDMHeadset.Theme.Font(9F,FontStyle.Regular),ForeColor=PFDMHeadset.Theme.Muted,BackColor=Color.Transparent};
   top.Controls.AddRange(new Control[]{heading,settingsLine,checkMain,line1,peekTitle,peekNote,peek,line2,monitorTitle,monitorNote});
   top.Layout+=delegate{
    float s=PFDMHeadset.Theme.Scale(top);Func<int,int> u=delegate(int v){return (int)Math.Round(v*s);};int width=top.ClientSize.Width,button=u(210);
    heading.SetBounds(0,0,width,u(28));
    if(compact){
     settingsLine.SetBounds(0,u(32),width,u(42));checkMain.SetBounds(0,u(78),button,u(30));
     line1.SetBounds(0,u(114),width,1);
     peekTitle.SetBounds(0,u(120),Math.Min(width,peekTitle.Needed),u(22));
     peekNote.SetBounds(0,u(142),width,u(24));peek.SetBounds(0,u(170),button,u(34));
     line2.SetBounds(0,u(210),width,1);
     monitorTitle.SetBounds(0,u(216),Math.Min(width,monitorTitle.Needed),u(22));monitorNote.SetBounds(0,u(238),width,u(32));
     return;
    }
    settingsLine.SetBounds(0,u(32),Math.Max(0,width-button-u(12)),u(28));checkMain.SetBounds(width-button,u(31),button,u(30));
    line1.SetBounds(0,u(64),width,1);
    peekTitle.SetBounds(0,u(68),Math.Min(width-button-u(12),peekTitle.Needed),u(22));peekNote.SetBounds(0,u(90),Math.Max(0,width-button-u(12)),u(18));peek.SetBounds(width-button,u(70),button,u(34));
    line2.SetBounds(0,u(112),width,1);
    monitorTitle.SetBounds(0,u(116),Math.Min(width,monitorTitle.Needed),u(22));monitorNote.SetBounds(0,u(138),width,u(18));
   };
   return top;
  }
  // The Peek button follows Start mirroring of the main window, and works only while this window's connection is up.
  private void UpdatePeek(bool steamVrAbsent=false){
   bool linked=LinkConnected();
   // Steam Link needs SteamVR. During a restart let the backend decide whether the session has ended.
   if(linked&&linkSteam.Checked&&steamVrAbsent){
    linkStatus.Text="SteamVR is not running. Checking the Steam Link connection…";
    linked=false;
   }
   Func<bool> available=PeekAvailable;Func<string> caption=PeekCaption;
   string text=caption==null?"Start mirroring":caption();if(!String.IsNullOrEmpty(text)&&peek.Text!=text)peek.Text=text;
   peek.Enabled=!closing&&linked&&available!=null&&available();
   if(!linked&&peekNote.Text!=PeekNote){peekNote.Text=PeekNote;peekNote.ForeColor=PFDMHeadset.Theme.Muted;}
  }
  private void BuildLink(Panel monitorHost){
   // Docked above View on this PC.
   const int height=LinkHeight;
   Panel host=new Panel{Dock=DockStyle.Top,Height=height,Padding=new Padding(18,8,18,0)};Panel box=new Panel{Name="pcLinkCard",Dock=DockStyle.Fill,Padding=new Padding(18,10,18,6)};PFDMHeadset.Theme.Card(box);
   Panel inner=new Panel{Dock=DockStyle.Fill,BackColor=Color.Transparent};box.Controls.Add(inner);
   // The orange sentence "For now, PC VR and Control can't run together." is one orange ⓘ
   // beside the title; its help is that sentence and why.
   PFDMHeadset.InfoRow linkHeading=new PFDMHeadset.InfoRow(PFDMHeadset.Theme.Heading(PFDMHeadset.Theme.Glyph.Link,"Connect the headset to this PC"),
    TogetherText+" "+TogetherHelp,PFDMHeadset.Theme.HeadingInset);
   togetherMark=linkHeading.Info;togetherMark.Warning=true;togetherMark.AccessibleName=TogetherText;
   linkHeading.Name="pcLinkTitle";linkHeading.Location=new Point(0,0);linkHeading.Size=new Size(400,28);
   linkHeading.Layout+=delegate{int w=linkHeading.Needed;if(linkHeading.Width!=w)linkHeading.Width=w;};
   linkSteam.Text="Steam Link";linkSteam.Location=new Point(0,37);linkSteam.Size=new Size(120,26);linkSteam.Checked=true;linkDesktop.Text="Virtual Desktop";linkDesktop.Location=new Point(128,37);linkDesktop.Size=new Size(150,26);
   linkButton.Text="Connect";linkButton.Location=new Point(294,32);linkButton.Size=new Size(140,36);linkButton.Click+=delegate{if(link!=null)DisconnectPressed();else StartLink();};
   linkControllers.Name="pcControllers";linkControllers.Checked=PcvrOptions.LoadVirtualControllers(workspace);linkControllers.Text="Use this PC's mouse and keyboard as SteamVR virtual controllers";linkControllers.Location=new Point(0,70);linkControllers.Size=new Size(700,24);linkControllers.CheckedChanged+=delegate{PcvrOptions.SaveVirtualControllers(workspace,linkControllers.Checked);};
   linkPicture.Name="pcSharperPicture";linkPicture.Checked=false;linkPicture.Text=SharperPictureText;linkPicture.Location=new Point(0,93);linkPicture.Size=new Size(700,24);
   linkStatus.Name="pcLinkStatus";linkStatus.Location=new Point(0,118);linkStatus.Size=new Size(920,56);linkStatus.AutoEllipsis=true;linkStatus.Text=IdleLinkText;
   // Two lines: the Steam Link note does not fit on one. Three for the connection line:
   // a long Virtual Desktop detail plus the line about the SteamVR panel.
   openXrLine.Name="pcOpenXrLine";openXrLine.Location=new Point(0,176);openXrLine.Size=new Size(920,40);openXrLine.AutoEllipsis=true;
   openXrSteamVr.Name="pcOpenXrSteamVR";openXrSteamVr.Text="Make SteamVR the OpenXR runtime";openXrDesktop.Name="pcOpenXrVirtualDesktop";openXrDesktop.Text="Make Virtual Desktop the OpenXR runtime";
   // On the Connect row, so the section grows by one text line only.
   openXrSteamVr.Location=openXrDesktop.Location=new Point(450,32);openXrSteamVr.Size=new Size(280,36);openXrDesktop.Size=new Size(330,36);openXrSteamVr.Visible=openXrDesktop.Visible=false;
   openXrSteamVr.Click+=async delegate{await ChangeOpenXr(OpenXrRuntime.SteamVrChoice);};openXrDesktop.Click+=async delegate{await ChangeOpenXr(OpenXrRuntime.VirtualDesktopChoice);};
   linkSteam.CheckedChanged+=delegate{openXrNote=null;RefreshOpenXr();UpdateLinkControls();};Activated+=delegate{ReadMainSettings();UpdateShortcutsText();};Activated+=delegate{RefreshOpenXr();};
   // SteamVR does not close by itself when Steam Link leaves, so it can be closed here, on the right of
   // the two option lines (the OpenXR buttons keep the Connect row).
   closeSteamVr.Name="pcCloseSteamVR";closeSteamVr.Text="Close SteamVR";closeSteamVr.Size=new Size(150,36);closeSteamVr.Enabled=false;closeSteamVr.Anchor=AnchorStyles.Top|AnchorStyles.Right;
   closeSteamVr.AccessibleDescription=PFDMHeadset.HoverHelp.Text["Close SteamVR"];closeSteamVr.Click+=async delegate{await CloseSteamVrPressed();};
   PFDMHeadset.Theme.Button(closeSteamVr,PFDMHeadset.Theme.Kind.Secondary);
   // On the title's line, free at every width: what to press when Steam Link shows error 450.
   checkSteamLink.Name="pcCheckSteamLink";checkSteamLink.Text="Check Steam Link";checkSteamLink.Size=new Size(170,30);checkSteamLink.Anchor=AnchorStyles.Top|AnchorStyles.Right;
   checkSteamLink.Click+=delegate{if(link!=null||closing)return;PFDMHeadset.SteamLinkCheckDialog.Open(this,Path.Combine(workspace,"HeadsetLauncher"),false);};
   PFDMHeadset.Theme.Button(checkSteamLink,PFDMHeadset.Theme.Kind.Secondary);
   inner.Layout+=delegate{
    int width=inner.ClientSize.Width;
    checkSteamLink.Location=new Point(Math.Max(0,width-checkSteamLink.Width),0);
    if(compact){
     int gap=(int)Math.Round(8*PFDMHeadset.Theme.Scale(inner));
     closeSteamVr.Location=new Point(width-closeSteamVr.Width,openXrSteamVr.Top);
     openXrSteamVr.Width=openXrDesktop.Width=Math.Max(0,closeSteamVr.Left-gap);
     linkControllers.Width=linkPicture.Width=linkStatus.Width=openXrLine.Width=width;
     return;
    }
    var at=new Point(Math.Max(0,width-closeSteamVr.Width),(linkControllers.Top+linkPicture.Bottom-closeSteamVr.Height)/2);
    if(closeSteamVr.Location!=at)closeSteamVr.Location=at;
    int space=Math.Max(0,at.X-(int)Math.Ceiling(8*PFDMHeadset.Theme.Scale(inner)));
    linkControllers.Width=linkPicture.Width=space;
    linkStatus.Width=openXrLine.Width=width;
    openXrDesktop.Width=Math.Max(0,Math.Min((int)Math.Round(330*PFDMHeadset.Theme.Scale(inner)),width-openXrDesktop.Left));
   };
   inner.Controls.AddRange(new Control[]{linkHeading,linkSteam,linkDesktop,linkButton,linkControllers,linkPicture,linkStatus,openXrLine,openXrSteamVr,openXrDesktop,closeSteamVr,checkSteamLink});host.Controls.Add(box);Controls.Add(host);host.SendToBack();monitorHost.BringToFront();linkHost=host;UpdateLinkControls();RefreshOpenXr();
  }
  // The connection card ends under the last line it shows, so no empty band stays when the
  // OpenXR line is hidden; the window grows or shrinks by the same amount, unless it is maximized.
  private bool compact;
  private readonly Action<bool,float> arrangeView;

  // Keep the connection controls and the view controls in their original
  // groups. Move the secondary actions below their text on narrow screens.
  internal Size FitPage(Size page,int available){
   float scale=PFDMHeadset.Theme.Scale(this);
   int U(int px)=>(int)Math.Round(px*scale);
   bool narrow=available<U(820);
   // Reserve only the minimum line width. Docked cards fill the viewport
   // even when an OpenXR note brings up the vertical scrollbar.
   page.Width=Math.Min(page.Width,U(narrow?550:820));
   if(!narrow&&!compact)return page;
   compact=narrow;
   var inner=linkButton.Parent;
   inner.SuspendLayout();
   openXrSteamVr.SetBounds(U(narrow?0:450),U(narrow?74:32),U(280),U(36));
   openXrDesktop.SetBounds(openXrSteamVr.Left,openXrSteamVr.Top,U(330),U(36));
   linkControllers.Top=U(narrow?116:70);
   linkPicture.Top=U(narrow?140:93);
   linkStatus.Top=U(narrow?166:118);
   linkStatus.Height=U(narrow?90:56);
   openXrLine.Top=U(narrow?258:176);
   openXrLine.Height=U(narrow?64:40);
   inner.ResumeLayout(true);
   arrangeView(narrow,scale);
   linkHost.Height=U(24)+(openXrShown?openXrLine.Bottom:linkStatus.Bottom);
   if(!narrow)return page;
   return new Size(page.Width,linkHost.Height+U(34+270+256));
  }

  private Panel linkHost;private bool openXrShown;private PFDMHeadset.InfoMark togetherMark;
  internal const string IdleLinkText="Choose Steam Link or Virtual Desktop, then press the \"Connect\" button.";
  private void ShowOpenXrLine(bool shown){openXrShown=shown;openXrLine.Visible=shown;FitLinkCard();}
  private void FitLinkCard(){
   if(linkHost==null||linkHost.Controls.Count==0)return;Control box=linkHost.Controls[0];
   int bottom=openXrShown?openXrLine.Bottom:linkStatus.Bottom;int wanted=linkHost.Padding.Top+box.Padding.Top+bottom+box.Padding.Bottom,delta=wanted-linkHost.Height;
   if(delta==0)return;
   linkHost.Height=wanted;
   // The accessibility layout already has a page larger than its viewport.
   // Change the page with the OpenXR line, keeping the outer frame on screen.
   if(!AutoScrollMinSize.IsEmpty){
    AutoScrollMinSize=new Size(AutoScrollMinSize.Width,AutoScrollMinSize.Height+delta);
    return;
   }
   if(WindowState!=FormWindowState.Normal)return;
   if(delta<0){MinimumSize=new Size(MinimumSize.Width,Math.Max(0,MinimumSize.Height+delta));Height+=delta;}
   else{Height+=delta;if(MinimumSize.Height>0)MinimumSize=new Size(MinimumSize.Width,MinimumSize.Height+delta);}
   if(IsHandleCreated){
    Rectangle area=Screen.FromControl(this).WorkingArea;
    if(Height>area.Height){
     AutoScroll=true;
     AutoScrollMinSize=ClientSize;
     MinimumSize=PFDMHeadset.LauncherForm.LimitToArea(MinimumSize,area);
    }
    Rectangle fitted=PFDMHeadset.LauncherForm.FitBounds(Bounds,area);
    if(fitted!=Bounds)Bounds=fitted;
   }
  }
  // Fresh read each time: when the window gets focus, when the connection choice changes and after the button.
  private void RefreshOpenXr(){
   if(openXrBusy)return;OpenXrState state;
   try{state=OpenXrRuntime.ReadSystem();}catch(Exception error){state=new OpenXrState{Kind=OpenXrKind.Unreadable,Name="unknown",Error=error.Message};}
   openXrState=state;if(openXrNote!=null&&!String.Equals(openXrNoteValue,state.RegistryValue,StringComparison.OrdinalIgnoreCase))openXrNote=null;
   OpenXrAdvice advice=OpenXrRuntime.Advise(state,linkDesktop.Checked);string extra=openXrNote??advice.Notice;
   openXrLine.Text=advice.Line+(extra==null?"":" "+extra);openXrLine.ForeColor=advice.Warning?PFDMHeadset.Theme.Accent:PFDMHeadset.Theme.Muted;
   ShowOpenXrLine(OpenXrRuntime.LineShown(advice,openXrNote));
   if(advice.Offer==OpenXrRuntime.SteamVrChoice)PFDMHeadset.HoverHelp.Set(openXrSteamVr,OpenXrRuntime.SteamVrHelp(state));
   openXrSteamVr.Visible=advice.Offer==OpenXrRuntime.SteamVrChoice;openXrDesktop.Visible=advice.Offer==OpenXrRuntime.VirtualDesktopChoice;openXrSteamVr.Enabled=openXrDesktop.Enabled=true;
  }
  // The question of a runtime file outside Program Files and the Steam libraries; the self-checks replace it.
  internal static Func<IWin32Window,string,bool> ConfirmOpenXr=delegate(IWin32Window owner,string path){
   return PFDMHeadset.OpenXrPathDialog.Ask(owner,OpenXrRuntime.AskText(path));
  };
  // Windows shows its own administrator prompt for the helper; this window stays unelevated and never changes the runtime by itself.
  private async Task ChangeOpenXr(string choice){
   if(openXrBusy||openXrState==null)return;string target;try{target=OpenXrRuntime.Target(choice,openXrState);}catch(ArgumentException){target=null;}
   if(target==null){RefreshOpenXr();return;}
   // A file outside Program Files and the Steam libraries is shown to the person first.
   bool asked=false;
   if(!OpenXrRuntime.Trusted(target,OpenXrRuntime.TrustedRoots())){
    if(!ConfirmOpenXr(this,target)){openXrNote="Nothing was changed: you did not confirm that file.";openXrNoteValue=openXrState.RegistryValue;RefreshOpenXr();return;}
    asked=true;
   }
   bool keyExisted,valueExisted;string previous;
   try{OpenXrRuntime.ReadPresence(out keyExisted,out valueExisted,out previous);}catch(Exception){openXrNote=OpenXrNote(false,OpenXrRuntime.Refused,false);openXrNoteValue=openXrState.RegistryValue;RefreshOpenXr();return;}
   openXrBusy=true;openXrSteamVr.Enabled=openXrDesktop.Enabled=false;openXrLine.Text="Waiting for Windows to ask for administrator permission\u2026";ShowOpenXrLine(true);
   bool cancelled=false;string arguments="--set-openxr-runtime "+Protocol.Quote(choice)+" "+Protocol.Quote(target)+(asked?" --confirmed":"");
   int code=await Task.Run(delegate{
    bool wasCancelled;
    int result=OpenXrRuntime.ExecuteWithUserReceipt(PFDMHeadset.PcChanges.File,keyExisted,valueExisted,previous,target,delegate{
     using(Process helper=Process.Start(new ProcessStartInfo{FileName=Application.ExecutablePath,Arguments=arguments,Verb="runas",UseShellExecute=true,WindowStyle=ProcessWindowStyle.Hidden})){if(helper==null)return -1;if(!helper.WaitForExit(60000))return -2;return helper.ExitCode;}
    },out wasCancelled);
    cancelled=wasCancelled;return result;
   });
   openXrBusy=false;OpenXrState after;try{after=OpenXrRuntime.ReadSystem();}catch(Exception){after=null;}
   OpenXrKind wanted=choice==OpenXrRuntime.SteamVrChoice?OpenXrKind.SteamVR:OpenXrKind.VirtualDesktop;
   openXrNote=OpenXrNote(cancelled,code,after!=null&&after.Kind==wanted);openXrNoteValue=after==null?null:after.RegistryValue;RefreshOpenXr();
  }
  internal static string OpenXrNote(bool cancelled,int code,bool nowActive){
   if(cancelled)return "Windows did not get administrator permission. Nothing was changed.";
   if(code==OpenXrRuntime.Changed&&nowActive)return "Changed. This stays on your PC until you press \"Remove everything the Manager added to this PC\", in the Manager menu.";
   if(code==OpenXrRuntime.Refused)return "The change was refused. Nothing was changed.";
   if(code==OpenXrRuntime.NotRecorded)return "The previous setting could not be saved first. Nothing was changed.";
   if(code==OpenXrRuntime.WriteFailed)return "Windows did not accept the change. Nothing was changed.";
   return "The change could not be confirmed. See openxr-runtime-changes.log in the state folder.";
  }
  // Close SteamVR: active only while a SteamVR runs on this PC; with a connection or a game on a monitor it
  // asks first, with the same words as switching from PC VR to Control. SteamVR is closed by its own Quit (steamvr_keep_open.py
  // --close-steamvr, the way a connection closes its own); a running connection then sees SteamVR gone and ends by itself, cleanly.
  internal const string CloseSteamVrQuestion="This disconnects PC VR. SteamVR and the game close on this PC, and anything not saved in the game is lost.\n\nClose SteamVR now?";
  internal const string CloseSteamVrGameQuestion="SteamVR and any game running in it close on this PC, and anything not saved in the game is lost.\n\nClose SteamVR now?";
  internal static Func<IWin32Window,string,bool> ConfirmCloseSteamVr=delegate(IWin32Window owner,string question){
   return PFDMHeadset.Theme.ConfirmPcVrExit(owner,"Close SteamVR",question);
  };
  internal static bool SteamVrRunning(){
   foreach(string name in new[]{"vrserver","vrmonitor","vrcompositor"}){Process[] found=Process.GetProcessesByName(name);bool any=found.Length>0;foreach(Process item in found)item.Dispose();if(any)return true;}
   return false;
  }
  private bool UpdateCloseSteamVr(){
   bool running=SteamVrRunning();
   ShowSteamVrState(running);
   return running;
  }
  private void ShowSteamVrState(bool running){
   bool on=!closing&&!closingSteamVr&&running;if(closeSteamVr.Enabled!=on)closeSteamVr.Enabled=on;
   if(!running&&!keepWarningStatus&&(status.Text==NoGameText||status.Text==EndedText))
    status.Text=Discovery.ClosedText;
  }
  private async Task CloseSteamVrPressed(){
   if(closingSteamVr||closing)return;
   bool loses=LinkRunning||run!=null||preparation!=null;
   if(!ConfirmCloseSteamVr(this,loses?CloseSteamVrQuestion:CloseSteamVrGameQuestion))return;
   closingSteamVr=true;closeSteamVr.Enabled=false;
   Process originalLink=link;
   List<ProcessPin> pinned=ConfirmedGame(run);
   if(run!=null||preparation!=null){
    RequestStop();
    if(!LinkRunning){linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text="Stopping the game mirror first, then closing SteamVR…";}
    long waited=Stopwatch.GetTimestamp();
    while((run!=null||preparation!=null)&&!IsDisposed&&SessionRun.Age(waited)<15)await Task.Delay(50);
    if(IsDisposed)return;
   }
   if(link!=originalLink||run!=null||preparation!=null){closingSteamVr=false;UpdateCloseSteamVr();return;}
   if(pinned.Count>0&&ClosePinnedGames!=null){
    if(!LinkRunning){linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text="Closing the game, then closing SteamVR…";}
    try{await ClosePinnedGames(pinned);}catch(Exception){}
    if(IsDisposed)return;
   }
   if(link!=originalLink){closingSteamVr=false;UpdateCloseSteamVr();return;}
   if(!LinkRunning){linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text="Closing SteamVR…";}
   string answer=await Task.Run(delegate{
    try{
     string script=Path.Combine(workspace,"HeadsetLauncher","StandaloneControl","steamvr_keep_open.py");
     using(Process helper=Process.Start(new ProcessStartInfo{FileName=PFDMHeadset.RuntimePaths.PythonExecutable,Arguments="-B "+Protocol.Quote(script)+" --close-steamvr",WorkingDirectory=Path.GetDirectoryName(script),UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8})){
      Task<string> output=helper.StandardOutput.ReadToEndAsync();helper.StandardError.ReadToEndAsync();
      if(!helper.WaitForExit(90000))return "SteamVR did not confirm that it closed.";
      return output.Wait(2000)?CloseSteamVrLine(output.Result):"SteamVR did not confirm that it closed.";
     }
    }catch(Exception error){return "SteamVR could not be closed: "+error.Message;}
   });
   closingSteamVr=false;if(IsDisposed)return;
   if(!LinkRunning||answer!="SteamVR closed."){linkStatus.ForeColor=answer=="SteamVR closed."?PFDMHeadset.Theme.Ink:PFDMHeadset.Theme.Danger;linkStatus.Text=answer;}
   UpdateCloseSteamVr();
  }
  // The helper's one-line JSON answer, in the person's words.
  internal static string CloseSteamVrLine(string json){
   try{
    Dictionary<string,object> reply=new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Dictionary<string,object>>(json.Trim());object value;
    if(reply==null||!reply.TryGetValue("success",out value)||!(value is bool)||!(bool)value)return "SteamVR could not be closed"+(reply!=null&&reply.TryGetValue("error",out value)?": "+Convert.ToString(value,CultureInfo.InvariantCulture):".");
    Dictionary<string,object> result=reply["result"] as Dictionary<string,object>;
    if(result!=null&&result.TryGetValue("closed",out value)&&value is bool&&(bool)value)return "SteamVR closed.";
    System.Collections.IEnumerable left=result!=null&&result.TryGetValue("left",out value)?value as System.Collections.IEnumerable:null;
    bool any=false,window=false;if(left!=null&&!(left is string))foreach(object name in left){any=true;window|=String.Equals(Convert.ToString(name,CultureInfo.InvariantCulture),"vrmonitor.exe",StringComparison.OrdinalIgnoreCase);}
    return any&&!window?"SteamVR is stuck without its window. End vrserver.exe in Task Manager, then press the \"Connect\" button again.":"SteamVR did not close. Close it from SteamVR's own menu.";
   }catch(Exception){return "SteamVR did not confirm that it closed.";}
  }
  internal string ConnectionStopFile { get { return linkStop; } }
  internal string ConnectionRunFolder { get { return linkRun; } }
  internal string ConnectionBackendName { get { return linkName; } }
  internal bool IsLinkRunning { get { return LinkRunning; } }
  internal bool IsLinkStopping { get { return linkStopping; } }
  internal bool IsLinkConnected { get { return LinkConnected(); } }
  internal bool HasGameMirrorOperation { get { return run!=null||preparation!=null; } }
  internal event Action LinkStopping;
  private bool LinkRunning { get { Process current=link;if(current==null)return false;try{return !current.HasExited;}catch(InvalidOperationException){return false;} } }
  private void UpdateLinkControls(){checkSteamLink.Enabled=link==null&&!closing;linkSteam.Enabled=linkDesktop.Enabled=link==null&&!closing;linkControllers.Enabled=link==null&&!closing;linkPicture.Enabled=link==null&&!closing&&linkSteam.Checked;linkButton.Text=link==null?"Connect":"Disconnect";linkButton.Enabled=link==null?!closing&&CanStart():!linkStopping;
   // Only Connect has the main-button colour.
   PFDMHeadset.Theme.Button(linkButton,link==null?PFDMHeadset.Theme.Kind.Primary:PFDMHeadset.Theme.Kind.Secondary);}
  private void LinkLog(string path,string line,bool error){if(line==null||String.IsNullOrEmpty(path))return;try{lock(linkLogLock)File.AppendAllText(path,DateTime.Now.ToString("HH:mm:ss",CultureInfo.InvariantCulture)+" "+(error?"[error] ":"")+line+Environment.NewLine,Encoding.UTF8);}catch(IOException){}catch(UnauthorizedAccessException){}}
  // Connect failures (for example the headset held by another session) open a visible warning, not only the quiet status line.
  internal static Action<IWin32Window,string,string,string> ShowLinkWarning=PFDMHeadset.SessionWarning.Display;
  private void ShowLinkFailure(string title,string message,string log){
   linkStatus.Text=message;linkStatus.ForeColor=PFDMHeadset.Theme.Danger;
   if(!closing&&!testInput&&ShowLinkWarning!=null)ShowLinkWarning(this,title,message,log);
  }
  private void StartLink(){
   if(link!=null||closing||closingSteamVr)return;if(!CanStart()){ShowLinkFailure("Connect is blocked","A previous restoration needs checking. Connect is blocked.",null);return;}
   bool desktop=linkDesktop.Checked;string name=desktop?"Virtual Desktop":"Steam Link",file=desktop?"virtualdesktop":"steamlink";Process process=null;
   try{
    // Same shape as Mouse control in the main window: child process, stop file and log in state, run folder under Mouse\runs.
    string launcher=Path.Combine(workspace,"HeadsetLauncher"),script=Path.Combine(launcher,"StandaloneControl",file+".py"),state=Path.Combine(launcher,"state"),id=Guid.NewGuid().ToString("N");
    if(!File.Exists(script))throw new FileNotFoundException("The connection backend is missing: "+script);Directory.CreateDirectory(state);
    string runFolder=Path.Combine(launcher,"Mouse","runs",id),stopFile=Path.Combine(state,"pcvr-stop-"+id),log=Path.Combine(state,file+"-"+id+".log");
    process=new Process{EnableRaisingEvents=true,StartInfo=new ProcessStartInfo{FileName=PFDMHeadset.RuntimePaths.PythonExecutable,Arguments="-B "+Protocol.Quote(script)+" --execute --stop-file "+Protocol.Quote(stopFile)+" --run-folder "+Protocol.Quote(runFolder)+(linkControllers.Checked?" --emulated-controllers":"")+(!desktop&&linkPicture.Checked?" --sharper-picture":"")+(testInput?" --test-input":""),WorkingDirectory=Path.GetDirectoryName(script),UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8}};
    process.OutputDataReceived+=delegate(object sender,DataReceivedEventArgs e){LinkLog(log,e.Data,false);};process.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs e){LinkLog(log,e.Data,true);};
    LinkLog(log,name+" connection requested from the PC VR window. Run: "+runFolder,false);if(!process.Start())throw new InvalidOperationException("The connection backend did not start.");
    link=process;linkName=name;linkFile=file;linkWaitKey=null;linkRun=runFolder;linkLog=log;linkStop=stopFile;linkStopping=false;pendingLinkStop=false;linkStoppingNotified=false;pendingCloseGames=null;process.BeginOutputReadLine();process.BeginErrorReadLine();
    linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=name+" - starting"+Environment.NewLine+"Disconnect closes what this connection opened and restores the headset.";
   }catch(Exception error){if(process!=null&&link!=process)process.Dispose();if(link==process&&link!=null)RequestLinkStop();ShowLinkFailure(name+" could not start",name+" could not start."+Environment.NewLine+error.Message,linkLog);}
   UpdateLinkControls();
  }
   // Disconnect closes SteamVR and the game on this PC; ask first while either is open,
   // following SwitchFromPcvr in PFDMHeadset.cs with Cancel as the default button.
   internal const string DisconnectQuestion="This disconnects PC VR. SteamVR and the game close on this PC, and anything not saved in the game is lost.\n\nDisconnect now?";
   internal static Func<IWin32Window,string,bool> ConfirmDisconnect=delegate(IWin32Window owner,string question){
    return PFDMHeadset.Theme.ConfirmPcVrExit(owner,"Disconnect PC VR",question);
   };
   internal static Func<bool> IsSteamVrRunning=SteamVrRunning;
   internal bool ShouldConfirmDisconnect(){return link!=null&&!linkStopping&&(IsSteamVrRunning()||GameCount()>0||run!=null);}
   private void DisconnectPressed(){
    if(link==null||linkStopping)return;
    if(ShouldConfirmDisconnect()&&!ConfirmDisconnect(this,DisconnectQuestion))return;
    RequestLinkStop();
   }
   // Ask verified pinned SteamVR game(s) to close cleanly (CloseMainWindow, exact PID + Creation + Image
   // check as in SteamVrRestart; never force-kills) before vrmonitor://quit runs, so SteamVR does not kill the game after 5 s.
   internal static Func<IList<ProcessPin>,Task> ClosePinnedGames=ClosePinnedGamesGracefullyAsync;
   private static Task ClosePinnedGamesGracefullyAsync(IList<ProcessPin> pins){
    if(pins==null||pins.Count==0)return Task.CompletedTask;
    List<ProcessPin> copy=new List<ProcessPin>(pins);
    return Task.Run(delegate{
     uint ownPid=unchecked((uint)Process.GetCurrentProcess().Id);
     List<Process> closingGames=new List<Process>();
     foreach(ProcessPin pin in copy){
      if(pin==null||pin.Pid==0||pin.Pid==ownPid)continue;
      try{
       if(!pin.Same(ProcessPin.Read(pin.Pid)))continue;
       Process p=Process.GetProcessById((int)pin.Pid);
       if(p.HasExited){p.Dispose();continue;}
       if(!pin.Same(ProcessPin.Read(pin.Pid))){p.Dispose();continue;}
       p.CloseMainWindow();
       closingGames.Add(p);
      }catch(Exception){}
     }
     long began=Stopwatch.GetTimestamp();
     try{
      while(closingGames.Count>0&&SessionRun.Age(began)<5.0){
       bool anyAlive=false;
       foreach(Process p in closingGames){try{if(!p.HasExited){anyAlive=true;break;}}catch(Exception){}}
       if(!anyAlive)break;
       Thread.Sleep(100);
      }
     }finally{foreach(Process p in closingGames){try{p.Dispose();}catch(Exception){}}}
    });
   }
   // Discovery includes flat Steam applications too. Only Ready certifies that
   // the pinned process was both OpenVR scene focus and last frame renderer.
   private static List<ProcessPin> ConfirmedGame(SessionRun mirror){
    if(mirror==null||!mirror.PcReady||mirror.GamePin==null)return new List<ProcessPin>();
    return new List<ProcessPin>{mirror.GamePin};
   }
   private void NotifyLinkStoppingOnce(){
    if(linkStoppingNotified)return;linkStoppingNotified=true;
    Action stopping=LinkStopping;if(stopping!=null)try{stopping();}catch(Exception){}
   }
   private void CompletePendingLinkStop(){
    if(!pendingLinkStop)return;
    if(pendingCloseGames!=null&&pendingCloseGames.Count>0){Task ignored=FinishPendingLinkStopAsync();return;}
    pendingLinkStop=false;
    WriteLinkStopNow();
   }
   private async Task FinishPendingLinkStopAsync(){
    Process originalLink=link;string originalStop=linkStop;
    List<ProcessPin> toClose=pendingCloseGames;pendingCloseGames=null;
    if(toClose!=null&&toClose.Count>0&&ClosePinnedGames!=null){
     LinkLog(linkLog,"Asking pinned game(s) to close cleanly before SteamVR quit.",false);
     try{await ClosePinnedGames(toClose);}catch(Exception){}
    }
    if(IsDisposed||link!=originalLink||linkStop!=originalStop||!pendingLinkStop)return;
    pendingLinkStop=false;
    WriteLinkStopNow();
   }
   private void WriteLinkStopNow(){
    if(link==null||String.IsNullOrEmpty(linkStop)){pendingLinkStop=false;UpdateLinkControls();return;}
    try{if(!File.Exists(linkStop))File.WriteAllText(linkStop,DateTimeOffset.Now.ToString("o",CultureInfo.InvariantCulture),Encoding.UTF8);LinkLog(linkLog,"Stop requested.",false);linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=linkName+" - disconnecting"+Environment.NewLine+"Closing what this connection opened and restoring the headset. This can take up to a minute.";}
    catch(Exception error){linkStopping=false;linkStoppingNotified=false;linkStatus.ForeColor=PFDMHeadset.Theme.Danger;linkStatus.Text="Could not send the stop request to "+linkName+"."+Environment.NewLine+error.Message;}
    UpdateLinkControls();
   }
   private void RequestLinkStop(){
   if(link==null||linkStopping)return;
   linkStopping=true;NotifyLinkStoppingOnce();pendingCloseGames=ConfirmedGame(run);
   if(run!=null||preparation!=null){pendingLinkStop=true;LinkLog(linkLog,"Stopping the PC game mirror first before disconnecting.",false);linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=linkName+" - disconnecting"+Environment.NewLine+"Stopping the game mirror first, then closing SteamVR and restoring the headset.";RequestStop();UpdateLinkControls();return;}
   WriteLinkStopNow();
  }
  private static string LinkPhase(string phase){switch(phase){case "preparing":return "preparing the headset";case "connecting":return "connecting";case "recovering":return "retrying the connection";case "connected":return "connected";case "failed":return "not connected";case "disconnecting":return "disconnecting";case "stopped":return "disconnected";case "restore_failed":return "restoration needs checking";default:return "starting";}}
  // True while the connection made by this window is up. Its backend already holds the headset awake in 6DoF,
  // so a mirror started now must not prepare the headset again (a second owner is refused).
  private bool LinkConnected(){if(link==null||linkStopping||linkRun==null)return false;try{if(link.HasExited)return false;Dictionary<string,object> info=Protocol.Json(Path.Combine(linkRun,"status.json"));object value;return info.TryGetValue("phase",out value)&&Convert.ToString(value,CultureInfo.InvariantCulture)=="connected";}catch(Exception){return false;}}
  private static bool OemExited(SessionRun current){return current.Oem!=null&&current.Oem.HasExited;}
  internal static string TakeoffNotice(string state,string session){
   const string prefix="standalone-";
   Guid id;
   if(session==null||!session.StartsWith(prefix,StringComparison.Ordinal)||!Guid.TryParseExact(session.Substring(prefix.Length),"N",out id))return "";
   try{
    string owner=Path.Combine(state,prefix+id.ToString("N"),"owner");
    string live=Path.Combine(owner,"live.json");
    // The owner samples every ten seconds. Drop the message if it stopped reporting.
    if(File.Exists(Path.Combine(owner,"result.json"))||DateTime.UtcNow-File.GetLastWriteTimeUtc(live)>TimeSpan.FromSeconds(20))return "";
    object value;
    if(Protocol.Json(live).TryGetValue("off_head_displays_on",out value)&&true.Equals(value))
     return " Headset off your head. The displays are still on.";
   }catch(Exception){ /* A missing or incomplete sample says nothing about wear. */ }
   return "";
  }
  private void TickLink(){
   Process current=link;if(current==null)return;bool exited;try{exited=current.HasExited;}catch(InvalidOperationException){exited=true;}
   string phase=null,text="";int attempt=0,attempts=0;try{Dictionary<string,object> info=Protocol.Json(Path.Combine(linkRun,"status.json"));object value;if(info.TryGetValue("phase",out value))phase=Convert.ToString(value,CultureInfo.InvariantCulture);if(info.TryGetValue("detail",out value))text=Convert.ToString(value,CultureInfo.InvariantCulture);if(info.TryGetValue("attempt",out value))Int32.TryParse(Convert.ToString(value,CultureInfo.InvariantCulture),NumberStyles.Integer,CultureInfo.InvariantCulture,out attempt);if(info.TryGetValue("attempts",out value))Int32.TryParse(Convert.ToString(value,CultureInfo.InvariantCulture),NumberStyles.Integer,CultureInfo.InvariantCulture,out attempts);
    if(!exited&&!linkStopping&&phase=="connected"&&info.TryGetValue("session",out value))
     text+=TakeoffNotice(Path.Combine(workspace,"HeadsetLauncher","state"),value as string);
   }catch(Exception){}
   if(!exited&&!linkStopping&&phase=="disconnecting"){
    linkStopping=true;UpdateLinkControls();
    linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=LinkLine(linkName,LinkPhase(phase),text,false);
   }
   if(!exited){if(!linkStopping&&phase!=null){linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=LinkLine(linkName,LinkPhase(phase),text,ShowSteamVrMenuLine&&phase=="connected",WaitingNote(phase,attempt,attempts));}if(!linkStopping&&phase=="connected")QuietRefresh();return;}
   int code=-1;try{code=current.ExitCode;}catch(InvalidOperationException){}
   string endedName=linkName,endedLog=linkLog,warnTitle=null,warnBody=null;
   LinkLog(linkLog,"Backend ended. Exit code: "+code,false);
   Action linkEnded=LinkStopping;if(linkEnded!=null)try{linkEnded();}catch(Exception){}
   if(code==0&&phase=="stopped"){linkStatus.ForeColor=PFDMHeadset.Theme.Ink;linkStatus.Text=endedName+" - disconnected"+Environment.NewLine+text;}
   else if(code==1&&phase=="failed"){warnTitle=endedName+" could not connect";warnBody=endedName+" - not connected"+Environment.NewLine+text;linkStatus.ForeColor=PFDMHeadset.Theme.Danger;linkStatus.Text=warnBody;}
   else{warnTitle=phase=="restore_failed"?endedName+" restoration needs checking":endedName+" ended unexpectedly";warnBody=endedName+" - "+(phase=="restore_failed"?"restoration needs checking":"ended with exit code "+code)+Environment.NewLine+(text.Length==0?"":text+" ")+"Log: "+endedLog;linkStatus.ForeColor=PFDMHeadset.Theme.Danger;linkStatus.Text=warnBody;}
   try{string receipt=PFDMHeadset.DisconnectSummary.FromRun(linkName,linkRun,linkFile+".json");if(DisconnectSummaryReady!=null)DisconnectSummaryReady(receipt);}catch(Exception){}
   try{if(File.Exists(linkStop))File.Delete(linkStop);}catch(IOException){}catch(UnauthorizedAccessException){}
   current.Dispose();link=null;linkStop=null;linkStopping=false;pendingLinkStop=false;linkStoppingNotified=false;pendingCloseGames=null;UpdateLinkControls();if(closing&&run==null&&preparation==null){Close();return;}
   if(warnBody!=null&&!closing&&!testInput&&ShowLinkWarning!=null)ShowLinkWarning(this,warnTitle,warnBody,endedLog);
  }
  // "Steam Link - connected" above "Steam Link is connected. ..." would say the same twice; the detail alone stays
  // when it already names the connection. A Virtual Desktop connection adds the line about the SteamVR panel.
  // The fullscreen state the picture window wrote last ("fullscreen_changed" in its journal), or null when it wrote none.
  internal static bool? LastFullscreen(string eventsPath){
   try{using(FileStream file=new FileStream(eventsPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
    long start=Math.Max(0,file.Length-65536);file.Seek(start,SeekOrigin.Begin);byte[] data=new byte[file.Length-start];int read=file.Read(data,0,data.Length);
    string text=Encoding.UTF8.GetString(data,0,read);int stage=text.LastIndexOf("\"stage\":\"fullscreen_changed\"",StringComparison.Ordinal);if(stage<0)return null;
    int value=text.IndexOf("\"fullscreen\":",stage,StringComparison.Ordinal);if(value<0)return null;value+=13;
    if(String.CompareOrdinal(text,value,"true",0,4)==0)return true;if(String.CompareOrdinal(text,value,"false",0,5)==0)return false;return null;
   }}catch(IOException){return null;}catch(UnauthorizedAccessException){return null;}
  }
  internal static string LinkLine(string name,string phase,string detail,bool connected){return LinkLine(name,phase,detail,connected,"");}
  // While a connection is being made the first line also says which attempt it is and how long it has waited
  // ("Steam Link - connecting · attempt 2 of 3 · 34 s"); the explanation of the step stays under it. No time left is guessed.
  internal static string LinkLine(string name,string phase,string detail,bool connected,string note){
   string headline=phase+(String.IsNullOrEmpty(note)?"":" · "+note);
   string text=String.IsNullOrEmpty(note)&&!String.IsNullOrEmpty(detail)&&detail.IndexOf(name,StringComparison.OrdinalIgnoreCase)>=0?detail:name+" - "+headline+(String.IsNullOrEmpty(detail)?"":Environment.NewLine+detail);
   return connected?text+Environment.NewLine+SteamVrMenuText:text;
  }
  // The note for the first line: "attempt 2 of 3 · 34 s" (just "34 s" when no second attempt is allowed). The wait starts again with each attempt.
  private string WaitingNote(string phase,int attempt,int attempts){
   if(phase!="connecting"&&phase!="recovering"){linkWaitKey=null;return "";}
   string key=phase+"/"+attempt;if(key!=linkWaitKey){linkWaitKey=key;linkWaitStart=Stopwatch.GetTimestamp();}
   return AttemptNote(attempt,attempts,SessionRun.Age(linkWaitStart));
  }
  internal static string AttemptNote(int attempt,int attempts,double seconds){
   string waited=Waited(seconds);
   return attempts>1&&attempt>=1&&attempt<=attempts?"attempt "+attempt+" of "+attempts+" · "+waited:waited;
  }
  internal static string Waited(double seconds){int whole=(int)Math.Max(0,seconds);return whole<60?whole.ToString(CultureInfo.InvariantCulture)+" s":(whole/60).ToString(CultureInfo.InvariantCulture)+" min "+(whole%60).ToString("00",CultureInfo.InvariantCulture)+" s";}
  private static void AddRow(TableLayoutPanel table,int row,string text,Control control){table.Controls.Add(new Label{Text=text,AutoSize=true,Anchor=AnchorStyles.Left,Margin=new Padding(0,6,8,6)},0,row);control.Dock=DockStyle.Top;control.Margin=new Padding(0,3,0,3);table.Controls.Add(control,1,row);}
  internal string LastRunFolder { get; private set; }
  internal bool HasPendingOperation { get { return run!=null||preparation!=null||LinkRunning; } }
  // While something made here is running, the close box sends the Manager to the notification area; Disconnect and Stop end it.
  internal event Action TrayRequested;
  // What the connection that just ended put back, read from its own receipt, for the icon's menu.
  internal event Action<string> DisconnectSummaryReady;
  internal string TrayLine { get { if(link==null)return run!=null?"Game on monitor running":"PC VR Direct open";string text=linkStatus.Text;int end=text.IndexOfAny(new[]{(char)13,(char)10});return end<0?text:text.Substring(0,end); } }
  protected override void WndProc(ref Message m){if(!testInput&&TrayRequested!=null&&HasPendingOperation&&!closing&&PFDMHeadset.TaskbarIdentity.IsCloseBox(ref m)){TrayRequested();return;}base.WndProc(ref m);}
  internal void TraceHost(string kind,object value){
   try{string text=new JavaScriptSerializer().Serialize(value);if(run!=null){run.Log(kind,text);return;}if(!String.IsNullOrEmpty(LastRunFolder)){string path=Path.Combine(LastRunFolder,"host.log");if(!File.Exists(path)||new FileInfo(path).Length<1024*1024)File.AppendAllText(path,DateTime.UtcNow.ToString("O")+" "+kind+" "+text+Environment.NewLine,new UTF8Encoding(false));}}catch(IOException){}catch(UnauthorizedAccessException){}
  }
  internal void RequestHostClose(){TraceHost("parent.premature_modal_return",new{pending=HasPendingOperation,visible=Visible,dialog_result=DialogResult.ToString()});if(run!=null)run.Stop("The PC VR window closed before the session finished.");Close();}
  internal bool RequiresRecovery { get { return !CanStart(); } }
  private bool CanStart(){return recoveryGate.CanStart(File.Exists(recovery),File.Exists(activeMarker));}
  private void UpdateStartEnabled(){start.Enabled=!busy&&CanStart()&&games.SelectedItem is ProcessPin&&displays.SelectedItem is DisplayChoice;}
  private int GameCount(){return games.Items.OfType<ProcessPin>().Count();}
  private int MonitorCount(){return displays.Items.OfType<DisplayChoice>().Count();}
  private void ShowPlaceholders(){if(games.Items.Count==0){games.Items.Add(NoGame);games.SelectedIndex=0;}if(displays.Items.Count==0){displays.Items.Add(NoMonitor);displays.SelectedIndex=0;}}
  private bool FullscreenSwitchable(){return run!=null&&run.PcReady&&!run.Stopping;}
  private void SetBusy(bool value){busy=value;foreach(Control item in new Control[]{games,displays,views,fps,fpsSlider,connection,tracking,panelsOff,refresh})item.Enabled=!value;fullscreen.Enabled=!value||FullscreenSwitchable();UpdateStartEnabled();stop.Enabled=value;if(!value)start.Text="Show game on monitor";UpdateLinkControls();}
  private void RefreshMonitors(){
   var fresh=DisplayChoice.Read();
   var selected=displays.SelectedIndex<0 && MonitorCount()>0 ? null
    : DisplayChoice.AfterRefresh(displays.SelectedItem as DisplayChoice,fresh);
   displays.Items.Clear();
   foreach(DisplayChoice display in fresh)displays.Items.Add(display);
   displays.SelectedItem=selected;
  }
  private void ShowChoices(Discovery found,bool readDisplays){ProcessPin previous=games.SelectedItem as ProcessPin;games.Items.Clear();foreach(ProcessPin pin in found.Games)games.Items.Add(pin);games.SelectedIndex=GameChoices.SelectedIndex(found.Games,previous);if(readDisplays||MonitorCount()==0)RefreshMonitors();ShowPlaceholders();UpdateStartEnabled();if(!keepWarningStatus)status.Text=!CanStart()?"The last PC VR session was not fully undone. Show game on monitor stays off until that is checked.":found.Games.Count==0?NoGameText:MonitorCount()==0?NoMonitorText:ChooseText;}
  // While a connection made here is up, SteamVR and the game start after this window opened: read them again
  // without blocking the controls until the game list has something to show.
  private bool quietRefreshing;private DateTime quietRefreshAt=DateTime.MinValue;
  // A game that has closed (after Disconnect, or quit in the headset) leaves the list at once instead of
  // staying as the running game until someone clicks Refresh.
  private void PruneEndedGames(){if(busy||run!=null||closing||games.DroppedDown||GameCount()==0)return;ProcessPin previous=games.SelectedItem as ProcessPin;List<ProcessPin> alive=new List<ProcessPin>();foreach(object item in games.Items){ProcessPin pin=item as ProcessPin;if(pin==null)continue;try{if(pin.Same(ProcessPin.Read(pin.Pid)))alive.Add(pin);}catch(InvalidOperationException){}}if(alive.Count==GameCount())return;games.Items.Clear();foreach(ProcessPin pin in alive)games.Items.Add(pin);games.SelectedIndex=alive.Count==0?-1:GameChoices.SelectedIndex(alive,previous);ShowPlaceholders();UpdateStartEnabled();if(alive.Count==0&&!keepWarningStatus)status.Text=EndedText;}
  private async void QuietRefresh(){if(quietRefreshing||busy||run!=null||closing||GameCount()>0||(DateTime.UtcNow-quietRefreshAt).TotalSeconds<5)return;quietRefreshing=true;quietRefreshAt=DateTime.UtcNow;try{Discovery found=await Task.Run(()=>Discovery.Read(CancellationToken.None));if(!busy&&run==null&&!closing&&GameCount()==0)ShowChoices(found,false);}catch(Exception error){if(!busy&&run==null&&!closing&&GameCount()==0&&!keepWarningStatus)status.Text=error.Message;}finally{quietRefreshing=false;}}
  // The monitor list follows the displays: a display program or a Virtual Desktop connection can change them.
  private void DisplaysChanged(object sender,EventArgs e){if(IsDisposed||closing||busy||run!=null)return;BeginInvoke(new Action(async delegate{await RefreshChoices();}));}
  private async Task RefreshChoices(){if(busy)return;keepWarningStatus=false;SetBusy(true);stop.Enabled=false;preparation=new CancellationTokenSource();try{CancellationToken token=preparation.Token;string problem=null;Discovery found=await Task.Run(()=>Discovery.ForList(()=>Discovery.Read(token),out problem),token);token.ThrowIfCancellationRequested();ShowChoices(found,true);if(problem!=null)status.Text=problem;}catch(OperationCanceledException){status.Text="Check cancelled.";}catch(Exception error){status.Text=error.Message;}finally{preparation.Dispose();preparation=null;SetBusy(false);if(pendingLinkStop&&run==null)CompletePendingLinkStop();if(closing&&link==null&&!pendingLinkStop)Close();}}
  private static async Task<string> ResolveEndpoint(string workspace,string candidate,string mode,CancellationToken token){
   string shell=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),@"System32\WindowsPowerShell\v1.0\powershell.exe");using(Process process=new Process()){
    List<string> args=new List<string>{"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",Path.Combine(candidate,"ResolveEndpoint.ps1"),"-Mode",mode};process.StartInfo=new ProcessStartInfo(shell,String.Join(" ",args.Select(Protocol.Quote))){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=workspace,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};if(!process.Start())throw new InvalidOperationException("Could not resolve the headset connection");Task<string> stdout=process.StandardOutput.ReadToEndAsync(),stderr=process.StandardError.ReadToEndAsync();long began=Stopwatch.GetTimestamp();
    try{while(!process.HasExited){token.ThrowIfCancellationRequested();if(SessionRun.Age(began)>=14)throw new TimeoutException("Headset connection lookup exceeded 14 s");await Task.Delay(50);}}catch{if(!process.HasExited){process.Kill();process.WaitForExit(1000);}throw;}
    string output=await stdout,errors=await stderr;if(output.Length>65536||errors.Length>65536)throw new InvalidOperationException("Transport reply too large");Dictionary<string,object> result=Protocol.ParseJson(output);if(process.ExitCode!=0||!Protocol.True(result,"Success"))throw new InvalidOperationException("Headset: "+Convert.ToString(result.ContainsKey("Message")?result["Message"]:errors,CultureInfo.InvariantCulture));string endpoint=Convert.ToString(result["Serial"],CultureInfo.InvariantCulture);if(!System.Text.RegularExpressions.Regex.IsMatch(endpoint??"",@"\A[A-Za-z0-9_.:-]+\z"))throw new InvalidOperationException("Invalid endpoint");return endpoint;
   }
  }
  private async Task PrepareHeadset(SessionRun current,string endpoint,ProcessPin owner,string guiHash,CancellationToken token){
   string shell=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),@"System32\WindowsPowerShell\v1.0\powershell.exe");
   string expectedSerial=Integration.ExpectedSerial(workspace);
   List<string> args=new List<string>{"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",Integration.WakeHelper(workspace),"-Endpoint",endpoint,"-ExpectedSerial",expectedSerial,"-OwnerPid",owner.Pid.ToString(CultureInfo.InvariantCulture),"-OwnerFileTime",owner.Creation.ToString(CultureInfo.InvariantCulture),"-OwnerImage",owner.Image,"-OwnerSha256",guiHash,"-DeadlineMilliseconds","11000"};
   using(Process process=new Process()){
    process.StartInfo=new ProcessStartInfo(shell,String.Join(" ",args.Select(Protocol.Quote))){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=workspace,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
    token.ThrowIfCancellationRequested();if(!process.Start())throw new InvalidOperationException("Could not start headset preparation");bool wakeCleanupKnown=false;try{IntPtr ownHandle=process.Handle;Task<string> stdout=process.StandardOutput.ReadToEndAsync(),stderr=process.StandardError.ReadToEndAsync();long began=Stopwatch.GetTimestamp();
    try{await Integration.WaitForWakeExit(()=>process.HasExited&&stdout.IsCompleted&&stderr.IsCompleted,()=>SessionRun.Age(began),()=>Task.Delay(50));}
    catch(TimeoutException){current.WakeCleanupUnknown=true;Recovery(current,"WakeCleanupUnknown: finite helper did not finish with output within13s");bool terminated=false,exited=process.HasExited;if(!exited){terminated=Integration.TerminateOwnedWake(ownHandle);exited=process.WaitForExit(1000);}current.Log("wake.hard_timeout",new JavaScriptSerializer().Serialize(new{phase="WakeCleanupUnknown",own_helper_termination_requested=terminated,own_helper_exit_confirmed=exited,adb_cleanup_confirmed=false}));throw;}
    string output,errors;Dictionary<string,object> reply;
    try{output=await stdout;errors=await stderr;if(output.Length>65536||errors.Length>65536)throw new InvalidOperationException("Preparation reply too large");reply=Protocol.ParseJson(output);}catch{current.WakeCleanupUnknown=true;Recovery(current,"WakeCleanupUnknown: helper final JSON could not be validated");throw;}
    FinalStatus wake=Integration.EvaluateWake(process.ExitCode,reply,expectedSerial);wakeCleanupKnown=wake.CleanupConfirmed;if(!wake.CleanupConfirmed){current.WakeCleanupUnknown=true;Recovery(current,"WakeCleanupUnknown: helper did not explicitly confirm cleanup");}
    Protocol.WriteNew(Path.Combine(current.Folder,"wake.json"),output);current.Log("headset.preparation.result",output);if(!wake.Clean)throw new InvalidOperationException("Headset preparation refused: "+wake.Message);token.ThrowIfCancellationRequested();
    }catch{if(!wakeCleanupKnown){current.WakeCleanupUnknown=true;Recovery(current,"WakeCleanupUnknown: final resource cleanup not confirmed");}throw;}
   }
  }
  private static Process Launch(SessionRun current,string executable,List<string> args,string label){
   Process process=new Process();process.StartInfo=new ProcessStartInfo(executable,String.Join(" ",args.Select(Protocol.Quote))){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Path.GetDirectoryName(executable),RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};process.OutputDataReceived+=delegate(object sender,DataReceivedEventArgs e){if(e.Data!=null)current.Log(label+".stdout",e.Data);};process.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs e){if(e.Data!=null)current.Log(label+".stderr",e.Data);};
   try{if(!process.Start())throw new InvalidOperationException("Could not start "+label);}catch{process.Dispose();throw;}
   try{process.BeginOutputReadLine();process.BeginErrorReadLine();}catch(Exception error){current.Stop("Reading the output of "+label+": "+error.Message);}return process;
  }
  // The main window's choices are read again here and on focus, because a change made there after this window
  // opened (2D to 3D, frame rate) would otherwise not be used.
  private readonly Func<SessionSettings> settingsSource;
  internal void ReadMainSettings(){if(settingsSource==null||busy)return;SessionSettings s;try{s=settingsSource();}catch(Exception){return;}if(s==null)return;
   connection.SelectedIndex=s.Wifi?0:1;tracking.SelectedIndex=s.SixDof?1:0;views.SelectedIndex=s.Stereo?1:0;fps.Value=Math.Max(fps.Minimum,Math.Min(fps.Maximum,s.Fps));panelsOff.Checked=s.PanelsOff;
   settingsLine.Text=SettingsText(s);}
  private async Task StartSession(){
   if(busy||closingSteamVr||linkStopping)return;
   ReadMainSettings();
   if(!CanStart()){status.Text="WARNING - a previous recovery still needs checking; Start is blocked.";return;}ProcessPin selected=games.SelectedItem as ProcessPin;DisplayChoice display=displays.SelectedItem as DisplayChoice;if(selected==null||display==null){status.Text="Refresh, then choose the game and monitor.";return;}
   int chosenFps=(int)fps.Value;string view=views.SelectedIndex==0?"2D":"3D",mode=connection.SelectedIndex==0?"WiFi":"USB",chosenTracking=tracking.SelectedIndex==0?"3":"6";bool full=fullscreen.Checked,off=panelsOff.Checked;bool linked=LinkConnected();keepWarningStatus=false;SetBusy(true);SessionRun pending=new SessionRun();pending.Linked=linked;pending.GamePin=selected;if(linked)pending.OemReady=true;run=pending;preparation=new CancellationTokenSource();status.Text="Starting - checking files and the headset connection…";
   try{
    pending.Folder=Path.Combine(candidate,"runs",DateTime.UtcNow.ToString("yyyyMMddTHHmmssfffffffZ",CultureInfo.InvariantCulture)+"-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(pending.Folder);LastRunFolder=pending.Folder;pending.Output=Path.Combine(pending.Folder,"native");pending.OemOutput=Path.Combine(pending.Folder,"oem");pending.Events=new SessionEvents();pending.Events.Beat();CancellationToken token=preparation.Token;string backend=Path.Combine(workspace,@".tools\pcvr-stereo-probe\candidate-session\build\stereo-probe.exe");
    await Task.Run(delegate{pending.Files=ReferencePins.Open(candidate,workspace,backend);pending.Files.Add(Integration.WakeHelper(workspace),Integration.WakeHelperSha256);token.ThrowIfCancellationRequested();},token);token.ThrowIfCancellationRequested();string endpoint=linked?"":await ResolveEndpoint(workspace,candidate,mode,token);token.ThrowIfCancellationRequested();if(pending.Stopping||closing||SessionRun.Age(pending.Started)>=45)throw new OperationCanceledException();ProcessPin owner=ProcessPin.Read((uint)Process.GetCurrentProcess().Id);string guiHash=Protocol.Hash(owner.Image);pending.Files.Add(owner.Image,guiHash);if(linked){pending.Log("headset.preparation.skipped","The connection made by this window already holds the headset.");}else{status.Text="Starting - confirming identity and waking the headset…";await PrepareHeadset(pending,endpoint,owner,guiHash,token);}token.ThrowIfCancellationRequested();if(pending.Stopping||closing||SessionRun.Age(pending.Started)>=45)throw new OperationCanceledException();
    List<string> oemArgs=new List<string>{pending.Files.Sidecar,"--execute","--session",pending.Events.Token,"--gui-pid",owner.Pid.ToString(CultureInfo.InvariantCulture),"--gui-filetime",owner.Creation.ToString(CultureInfo.InvariantCulture),"--gui-image",owner.Image,"--gui-sha256",guiHash,"--endpoint",endpoint,"--output",pending.OemOutput,"--tracking",chosenTracking,"--panels-off",off?"1":"0"};pending.Log("oem.launch",new JavaScriptSerializer().Serialize(oemArgs));if(pending.Stopping||closing)throw new OperationCanceledException();pending.ReservePresentation(activeMarker,new JavaScriptSerializer().Serialize(new{folder=pending.Folder,token=pending.Events.Token,utc=DateTime.UtcNow.ToString("O")}));if(!linked){pending.Oem=Launch(pending,pending.Files.Python,oemArgs,"oem");status.Text="Starting - waiting for headset keep-awake, tracking and panels…";}
    while(!linked&&!pending.Events.OemReady.WaitOne(0)){token.ThrowIfCancellationRequested();if(pending.Events.Stop.WaitOne(0)||pending.Oem.HasExited)throw new InvalidOperationException("The headset part of the session ended before it was ready; its settings are being put back.");if(SessionRun.Age(pending.Started)>=45)throw new TimeoutException("Preparing the headset took more than 45 s.");await Task.Delay(50);}
    token.ThrowIfCancellationRequested();if(pending.Stopping||pending.Events.Stop.WaitOne(0)||OemExited(pending)||closing)throw new OperationCanceledException();pending.OemReady=true;status.Text=linked?"Using this window's connection - reading fresh game and runtime pins…":"Headset ready - reading fresh game and runtime pins…";string pins=Path.Combine(pending.Folder,"pins.txt");
    await Task.Run(delegate{Discovery fresh=Discovery.Read(token);ProcessPin game=ProcessPin.Read(selected.Pid);if(!selected.Same(game)||!fresh.Games.Any(p=>p.Same(game)))throw new InvalidOperationException("The game process changed; refresh the list.");token.ThrowIfCancellationRequested();Protocol.WriteNew(pins,Protocol.PinText(fresh.Server,fresh.Compositor,game,unchecked((ulong)DateTime.UtcNow.ToFileTimeUtc())));},token);
    token.ThrowIfCancellationRequested();if(pending.Stopping||pending.Events.Stop.WaitOne(0)||OemExited(pending)||closing)throw new OperationCanceledException();DisplayChoice freshDisplay=DisplayChoice.ResolveSame(display,DisplayChoice.Read());pending.Log("display.resolve",new JavaScriptSerializer().Serialize(new{bounds_source="EnumDisplaySettingsExW/ENUM_CURRENT_SETTINGS",name=display.Name,monitor_interface_id=display.InterfaceId,before_bounds=display.Bounds,after_bounds=freshDisplay.Bounds,changed=display.Bounds!=freshDisplay.Bounds}));display=freshDisplay;pending.TargetMonitor=display.Name;List<string> pcArgs=Protocol.Arguments(pins,pending.Output,display,chosenFps,view,full,pending.Events.Token,owner);pending.Log("pc.launch",new JavaScriptSerializer().Serialize(pcArgs));pending.Events.Beat();using(GameActivation activation=GameActivation.Open(selected)){
     string activationError;if(!activation.TryActivate(out activationError))throw new InvalidOperationException(activationError);pending.Log("game.activation",new JavaScriptSerializer().Serialize(new{pid=selected.Pid,set_foreground_calls=activation.ForegroundCalls,set_foreground_returned=activation.ForegroundCallReturned}));await Task.Delay(250,token);
     token.ThrowIfCancellationRequested();if(pending.Stopping||pending.Events.Stop.WaitOne(0)||OemExited(pending)||closing)throw new OperationCanceledException();if(!activation.VerifyForeground(out activationError))throw new InvalidOperationException(activationError);pending.Events.Beat();pending.Native=Launch(pending,backend,pcArgs,"pc");
    }status.Text="Headset ready - waiting for the first PC frame; keep the game active…";
   }catch(OperationCanceledException){pending.Stop();status.Text="Stopping - startup cancelled; waiting for headset restoration…";}catch(Exception error){pending.Stop(error.Message);status.Text="Stopping - "+error.Message;}finally{pending.Preparing=false;preparation.Dispose();preparation=null;TickSession();}
  }
  private void RequestStop(){if(preparation!=null)preparation.Cancel();if(run!=null)run.Stop();status.Text="Stopping - waiting for the PC and headset restoration…";stop.Enabled=false;}
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern short GetKeyState(int key);
  private static bool RightControlDown(){return (GetKeyState(0xA3)&0x8000)!=0;}
  // RCtrl+F: the box follows, so it always says what the monitor shows.
  // RCtrl+F works while the game has focus, not only when this window is chosen. While the picture
  // runs, a keyboard hook hears it from any window; it takes only F pressed with Right Ctrl held and lets every other key through.
  private readonly GlobalFullscreenKey fullscreenHook=new GlobalFullscreenKey();
  private void SyncFullscreenHook(){if(FullscreenSwitchable()&&!closing&&IsHandleCreated)fullscreenHook.Start(this,RequestFullscreen,ToggleManagerOverPresentation);else fullscreenHook.Stop();}
  internal enum ManagerZAction { None, BringInFront, SendBehind }
  // Pure Z-order rule between Manager/Virtual Controllers windows and Show game.
  // - Startup (toggle=false): if any visible non-minimized Manager/instructions window shares the target monitor,
  //   keep Manager & instructions in front of Show game (without activating or stealing focus from the game);
  //   on a 2-monitor setup (no overlap), leave them untouched (None).
  // - RCtrl+M (toggle=true): if any visible Manager/instructions window on the target monitor is above Show game,
  //   send them behind Show game (clean fullscreen view); otherwise bring them back in front of Show game.
  internal static ManagerZAction DecideManagerZOrderAction(bool toggle,bool anyManagerOnMonitor,bool anyManagerAbovePresentationOnMonitor){
   if(!toggle)return anyManagerOnMonitor?ManagerZAction.BringInFront:ManagerZAction.None;
   return anyManagerAbovePresentationOnMonitor?ManagerZAction.SendBehind:ManagerZAction.BringInFront;
  }
  private void ToggleManagerOverPresentation(){
   SessionRun current=run;if(current==null||current.Stopping||!current.PcReady)return;
   ApplyManagerZOrder(current,true,"RCtrl+M");
  }
  // WinForms uses logical coordinates. A physical 4K rectangle also covers
  // other screens at mixed DPI, so match the display by its Windows name.
  internal static Rectangle PadLocation(Rectangle work,Size size,IList<Rectangle> avoid){
   int right=Math.Max(work.Left,work.Right-size.Width),bottom=Math.Max(work.Top,work.Bottom-size.Height);
   var corners=new[]{new Point(right,bottom),new Point(work.Left,bottom),new Point(right,work.Top),work.Location};
   return corners.Select(p=>new Rectangle(p,size)).OrderBy(r=>avoid.Sum(a=>{
    Rectangle overlap=Rectangle.Intersect(a,r);return (long)overlap.Width*overlap.Height;
   })).First();
  }
  private static void PlacePad(SessionRun current,IntPtr pad,List<IntPtr> windows){
   if(pad==IntPtr.Zero||SessionZOrder.IsIconic(pad))return;
   var others=Screen.AllScreens.Where(s=>s.DeviceName!=current.TargetMonitor).ToList();
   if(others.Count==0)return;
   Rectangle rect=SessionZOrder.Bounds(pad);
   if(rect.IsEmpty)return;
   var visible=windows.Where(w=>!SessionZOrder.IsIconic(w)).ToList();
   string source=Screen.FromHandle(pad).DeviceName;
   if(source!=current.TargetMonitor&&!visible.Any(w=>Screen.FromHandle(w).DeviceName==source&&SessionZOrder.Bounds(w).IntersectsWith(rect)))return;
   var screen=others.OrderBy(s=>visible.Count(w=>Screen.FromHandle(w).DeviceName==s.DeviceName)).First();
   var avoid=visible.Where(w=>Screen.FromHandle(w).DeviceName==screen.DeviceName).Select(SessionZOrder.Bounds).ToList();
   Rectangle target=PadLocation(screen.WorkingArea,rect.Size,avoid);
   bool sent=SessionZOrder.SetWindowPos(pad,IntPtr.Zero,target.X,target.Y,0,0,0x0011);
   current.Log("presentation.pad","monitor="+screen.DeviceName+" requested="+target+" sent="+sent);
  }
  private void ApplyManagerZOrder(SessionRun current,bool toggle,string from){
   if(current==null||!IsHandleCreated)return;
   try{
    uint ownPid=unchecked((uint)Process.GetCurrentProcess().Id);
    uint linkPid=LinkRunning?unchecked((uint)link.Id):0;
    IntPtr picture=IntPtr.Zero,pad=IntPtr.Zero;
    var windows=new List<IntPtr>();
    var above=new List<IntPtr>();
    int seen=0;
    for(IntPtr w=SessionZOrder.GetTopWindow(IntPtr.Zero);w!=IntPtr.Zero&&seen++<4096;w=SessionZOrder.GetWindow(w,2)){
     long ex=SessionZOrder.GetWindowLongPtr(w,-20).ToInt64();
     if((ex&0x8)!=0||!SessionZOrder.IsWindowVisible(w))continue;
     uint pid;SessionZOrder.GetWindowThreadProcessId(w,out pid);
     string title=SessionZOrder.Title(w);
     if(title==PFDMHeadset.WindowArranger.GamePictureTitle&&SessionZOrder.IsPicture(w)){picture=w;continue;}
     if(pid==ownPid&&(ex&0x80)==0)windows.Add(w);
     else if(linkPid!=0&&pid==linkPid&&title.StartsWith("Unofficial PFDMR Manager - SteamVR virtual controllers",StringComparison.Ordinal))pad=w;
     else continue;
     if(picture==IntPtr.Zero)above.Add(w);
    }
    if(picture==IntPtr.Zero)return;
    if(!toggle)PlacePad(current,pad,windows);
    // Keep other screens independent. On one screen the instructions are
    // foremost, PC VR Direct next, then the main window and the picture.
    var ordered=windows.OrderBy(w=>w==Handle?1:0).ToList();
    if(pad!=IntPtr.Zero)ordered.Add(pad);
    var shared=ordered.Where(w=>Screen.FromHandle(w).DeviceName==current.TargetMonitor&&!SessionZOrder.IsIconic(w)).ToList();
    var action=DecideManagerZOrderAction(toggle,shared.Count!=0,shared.Any(above.Contains));
    if(action==ManagerZAction.None)return;
    if(action==ManagerZAction.SendBehind){
     // Moving the two forms separately can leave PC VR Direct above the picture
     // even after both calls succeed. Move just the picture, without activating it.
     IntPtr first=above.First(shared.Contains);
     IntPtr previous=SessionZOrder.GetWindow(first,3); // GW_HWNDPREV
     if(previous!=IntPtr.Zero&&(SessionZOrder.GetWindowLongPtr(previous,-20).ToInt64()&8)!=0)previous=IntPtr.Zero;
     bool moved=SessionZOrder.SetWindowPos(picture,previous,0,0,0,0,0x0013);
     current.Log("presentation.zorder","manager_behind ("+from+"); picture moved="+moved);
     return;
    }
    // A background HWND_TOP request can succeed and still leave a window
    // under the game. Stack the tools just below our own normal picture,
    // then slide that picture under the group for "show". Keep this ordered:
    // an asynchronous pad move can otherwise arrive after the picture move.
    var targets=shared.Count==0?ordered:shared;
    int sent=0;
    IntPtr bottom=IntPtr.Zero;
    foreach(var w in targets){
     if(SessionZOrder.IsIconic(w)){if(!toggle)continue;SessionZOrder.ShowWindow(w,4);}
     if(SessionZOrder.SetWindowPos(w,picture,0,0,0,0,0x0013)){
      if(bottom==IntPtr.Zero)bottom=w;
      sent++;
     }
    }
    if(shared.Count>0&&bottom!=IntPtr.Zero&&(SessionZOrder.GetWindowLongPtr(bottom,-20).ToInt64()&8)==0)
     SessionZOrder.SetWindowPos(picture,bottom,0,0,0,0,0x0013);
    current.Log("presentation.zorder","manager_in_front ("+from+"); requested="+sent);
   }catch(Exception error){current.Log("presentation.zorder_error",error.Message);}
  }
  private static class SessionZOrder {
   internal static Rectangle Bounds(IntPtr window){
    Native.Rect r;return GetWindowRect(window,out r)?Rectangle.FromLTRB(r.Left,r.Top,r.Right,r.Bottom):Rectangle.Empty;
   }
   [System.Runtime.InteropServices.DllImport("user32.dll",CharSet=System.Runtime.InteropServices.CharSet.Unicode)] private static extern int GetClassNameW(IntPtr hwnd,StringBuilder name,int count);
   internal static bool IsPicture(IntPtr window){
    var name=new StringBuilder(96);uint pid;GetWindowThreadProcessId(window,out pid);
    return GetClassNameW(window,name,name.Capacity)>0&&name.ToString()=="PFDM_OWN_REALTIME_SBS_"+pid.ToString(CultureInfo.InvariantCulture);
   }
   [System.Runtime.InteropServices.DllImport("user32.dll")] internal static extern IntPtr GetTopWindow(IntPtr hwnd);
   [System.Runtime.InteropServices.DllImport("user32.dll")] internal static extern IntPtr GetWindow(IntPtr hwnd,uint cmd);
   [System.Runtime.InteropServices.DllImport("user32.dll")] [return:System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)] internal static extern bool IsWindowVisible(IntPtr hwnd);
   [System.Runtime.InteropServices.DllImport("user32.dll")] [return:System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)] internal static extern bool IsIconic(IntPtr hwnd);
   [System.Runtime.InteropServices.DllImport("user32.dll")] [return:System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)] internal static extern bool GetWindowRect(IntPtr hwnd,out Native.Rect rect);
   [System.Runtime.InteropServices.DllImport("user32.dll",EntryPoint="GetWindowLongPtrW")] internal static extern IntPtr GetWindowLongPtr(IntPtr hwnd,int index);
   [System.Runtime.InteropServices.DllImport("user32.dll")] internal static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
   [System.Runtime.InteropServices.DllImport("user32.dll",CharSet=System.Runtime.InteropServices.CharSet.Unicode)] private static extern int GetWindowTextW(IntPtr hwnd,StringBuilder text,int count);
   [System.Runtime.InteropServices.DllImport("user32.dll")] [return:System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)] internal static extern bool SetWindowPos(IntPtr hwnd,IntPtr after,int x,int y,int w,int h,uint flags);
   [System.Runtime.InteropServices.DllImport("user32.dll")] [return:System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Bool)] internal static extern bool ShowWindow(IntPtr hwnd,int cmd);
   internal static string Title(IntPtr hwnd){StringBuilder sb=new StringBuilder(256);int n=GetWindowTextW(hwnd,sb,sb.Capacity);return n>0?sb.ToString(0,n):"";}
  }
  private void RequestFullscreen(){SessionRun current=run;if(current==null||current.Stopping||!current.PcReady||current.Events==null)return;fullscreenSyncing=true;try{fullscreen.Checked=!fullscreen.Checked;}finally{fullscreenSyncing=false;}SignalFullscreen(current,"RCtrl+F");}
  private void SignalFullscreen(SessionRun current,string from){if(current.Events==null)return;fullscreenSentAt=Stopwatch.GetTimestamp();current.Events.Fullscreen.Set();current.Log("presentation.request","Fullscreen toggle requested ("+from+"); input and audio routes unchanged.");}
  private void PublishPresentation(SessionRun current){
   if(!current.Linked||current.PresentationPublished||linkRun==null||!LinkConnected())return;
   current.PresentationMarker=Path.Combine(linkRun,"pcvr-presentation.json");
   Protocol.WriteNew(current.PresentationMarker,new JavaScriptSerializer().Serialize(new{connection_session=Path.GetFileName(linkRun),native_session=current.Events.Token,native_output=current.Output}));
   current.PresentationPublished=true;current.Log("presentation.binding",current.PresentationMarker);
  }
  private void Recovery(SessionRun current,string reason){if(current.Oem==null&&!current.WakeCleanupUnknown)return;recoveryGate.Demand();try{if(!File.Exists(recovery))Protocol.WriteNew(recovery,new JavaScriptSerializer().Serialize(new{folder=current.Folder,reason=reason,phase=current.WakeCleanupUnknown?"WakeCleanupUnknown":"OemCleanupUnknown",utc=DateTime.UtcNow.ToString("O"),action="Root must verify/recover the saved baseline before explicitly removing both markers."}));}catch(Exception error){recoveryWriteFailure=error.Message;current.Log("recovery_marker_failed",error.Message);}}
  private void TickSession(){SessionRun current=run;if(current==null){fullscreenHook.Stop();return;}try{
   // Fullscreen checkbox and global RCtrl+F hook are synced right after Ready is checked below.
   // The virtual controllers window can switch fullscreen too (pcvr_pad.py, its own button and RCtrl+F): the box follows
   // what the picture window last wrote, except just after the box itself asked.
   if(FullscreenSwitchable()&&(fullscreenSentAt==0||SessionRun.Age(fullscreenSentAt)>=2)){bool? shown=LastFullscreen(Path.Combine(current.Output,"worker","events.jsonl"));if(shown.HasValue&&shown.Value!=fullscreen.Checked){fullscreenSyncing=true;try{fullscreen.Checked=shown.Value;}finally{fullscreenSyncing=false;}}}
   if(current.Events!=null){current.Events.Beat();if(current.Events.Stop.WaitOne(0)&&!current.Stopping){current.Stop();if(preparation!=null)preparation.Cancel();}}
   if(!current.Stopping){if(!current.OemReady&&SessionRun.Age(current.Started)>=45){current.Stop("Preparing the headset took more than 45 s.");if(preparation!=null)preparation.Cancel();}else if(current.Oem!=null&&current.Oem.HasExited){current.Stop("The headset part of the session ended unexpectedly.");if(preparation!=null)preparation.Cancel();}else if(current.Native!=null&&current.Native.HasExited)current.Stop("PC mirror ended unexpectedly");if(current.Events!=null&&current.Events.OemReady.WaitOne(0))current.OemReady=true;if(current.Native!=null&&current.Events.Ready.WaitOne(0))current.PcReady=true;if(current.OemReady&&current.PcReady)status.Text=current.Linked?"Running - PC VR game mirrored; the headset is held by this window's connection.":"Running - PC VR game; headset keep-awake and tracking active.";}
   fullscreen.Enabled=!busy||FullscreenSwitchable();SyncFullscreenHook();
   if(current.PcReady&&!current.Stopping){PublishPresentation(current);if(!current.InitialZOrderApplied){current.InitialZOrderApplied=true;ApplyManagerZOrder(current,false,"startup");}}
   if(!current.Preparing&&SessionRun.Exited(current.Native)&&SessionRun.Exited(current.Oem)){FinishSession(current);return;}
   if(closing&&current.Stopping&&SessionRun.Age(current.StopAt)>=35){Recovery(current,"GUI Close35s exceeded; cleanup unknown");current.Log("gui_close","35s cleanup wait expired; no game/runtime killed; cleanup unknown");if(pendingLinkStop){pendingLinkStop=false;WriteLinkStopNow();}timer.Stop();run=null;current.Dispose();forceClose=true;Close();}
  }catch(Exception error){current.Stop("Could not observe the session: "+error.Message);if(preparation!=null)preparation.Cancel();status.Text="WARNING - stopping after an observation failure.";}}
  private void FinishSession(SessionRun current){
   if(current.ResultRead)return;current.ResultRead=true;bool oemPassed=current.Oem==null&&!current.WakeCleanupUnknown,oemCleanup=current.Oem==null&&!current.WakeCleanupUnknown,pcPassed=false,pcCleanup=current.Native==null;string error=current.Failure;
   if(current.Oem!=null){try{Dictionary<string,object> sup=Protocol.Json(Path.Combine(current.OemOutput,"supervisor.json"),1024*1024),worker=null;if(!Protocol.True(sup,"no_worker_started"))worker=Protocol.Json(Path.Combine(current.OemOutput,@"worker\worker.json"),1024*1024);FinalStatus result=Protocol.EvaluateOem(current.Oem.ExitCode,sup,worker);oemPassed=result.Passed;oemCleanup=result.CleanupConfirmed;if(!result.Clean)error=(error??"")+" Headset: "+result.Message;}catch(Exception e){error=(error??"")+" Headset: "+e.Message;}}
   if(current.Native!=null){try{FinalStatus result=Protocol.Evaluate(current.Native.ExitCode,Protocol.Json(Path.Combine(current.Output,"supervisor.json")),Protocol.Json(Path.Combine(current.Output,@"worker\worker.json")));pcPassed=result.Passed;pcCleanup=result.CleanupConfirmed;if(!result.Clean)error=(error??"")+" PC: "+result.Message;}catch(Exception e){error=(error??"")+" PC: "+e.Message;}}
   if(oemCleanup&&current.OwnsIntent){try{Dictionary<string,object> intent=Protocol.Json(activeMarker);if(!String.Equals(Convert.ToString(intent["folder"],CultureInfo.InvariantCulture),current.Folder,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("The active marker belongs to another session");File.Delete(activeMarker);}catch(Exception e){recoveryGate.Demand();error=(error??"")+" The active marker was not removed: "+e.Message;}}
   bool pcStarted=current.Native!=null,pcReady=current.PcReady||(current.Events!=null&&current.Events.Ready.WaitOne(0));pcPassed=pcPassed&&pcStarted&&pcReady;if(!pcStarted||!pcReady)error=(error??"")+" PC: the session ended before the first confirmed frame.";
   bool clean=Integration.SessionSucceeded(oemPassed&&pcPassed,oemCleanup&&pcCleanup,pcStarted,pcReady)&&error==null;keepWarningStatus=!clean;if(!oemCleanup)Recovery(current,error??"OEM cleanup was not confirmed");status.Text=Protocol.CompletionText(clean,pcCleanup,oemCleanup)+(error==null?"":" "+error)+(recoveryWriteFailure==null?"":" The marker could not be saved; Start stays blocked in this window: "+recoveryWriteFailure);current.Log("result",status.Text+" Results: "+current.Folder);
   try{Protocol.WriteNew(Path.Combine(current.Folder,"gui-result.json"),new JavaScriptSerializer().Serialize(new{passed=clean,pc_started=pcStarted,pc_ready_observed=pcReady,pc_passed=pcPassed,oem_passed=oemPassed,oem_cleanup_confirmed=oemCleanup,pc_cleanup_confirmed=pcCleanup,wake_cleanup_confirmed=!current.WakeCleanupUnknown,phase=current.WakeCleanupUnknown?"WakeCleanupUnknown":"Completed",error=error,utc=DateTime.UtcNow.ToString("O")}));}catch(Exception e){current.Log("result_write_failed",e.Message);}current.Dispose();run=null;fullscreenHook.Stop();SetBusy(false);if(pendingLinkStop)CompletePendingLinkStop();if(closing&&link==null&&!pendingLinkStop)Close();
  }
  private void OnClosing(object sender,FormClosingEventArgs e){TraceHost("modal.closing",new{close_reason=e.CloseReason.ToString(),visible=Visible,dialog_result=DialogResult.ToString(),pending=HasPendingOperation,force_close=forceClose});
   // The connection made here ends with this window: same stop request as Disconnect, then wait for the backend.
   if(link!=null)RequestLinkStop();
   if(forceClose||(run==null&&preparation==null&&link==null)){timer.Stop();return;}e.Cancel=true;closing=true;UpdateLinkControls();if(run!=null||preparation!=null)RequestStop();}
 }
 // RCtrl+F from any window while the game is on the monitor. A low-level keyboard hook on a thread of its
 // own, so a busy window never slows the PC's keyboard. It takes F only while Right Ctrl is held (and the matching release); every
 // other key, Left Ctrl+F included, goes on to the game untouched. Nothing is activated: the game keeps focus.
 internal sealed class GlobalFullscreenKey {
  private const int KeyF=0x46,KeyM=0x4D,RightControl=0xA3,KeyboardLowLevel=13,Quit=0x12;
  private delegate IntPtr HookProc(int code,IntPtr wParam,IntPtr lParam);
  [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)] private struct Msg{public IntPtr Hwnd;public uint Message;public IntPtr WParam,LParam;public uint Time;public int X,Y;}
  [System.Runtime.InteropServices.DllImport("user32.dll",SetLastError=true)] private static extern IntPtr SetWindowsHookEx(int id,HookProc proc,IntPtr module,uint thread);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool UnhookWindowsHookEx(IntPtr hook);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern IntPtr CallNextHookEx(IntPtr hook,int code,IntPtr wParam,IntPtr lParam);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern int GetMessage(out Msg msg,IntPtr hwnd,uint min,uint max);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool PeekMessage(out Msg msg,IntPtr hwnd,uint min,uint max,uint remove);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern bool PostThreadMessage(uint thread,uint msg,IntPtr wParam,IntPtr lParam);
  [System.Runtime.InteropServices.DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
  [System.Runtime.InteropServices.DllImport("kernel32.dll")] private static extern uint GetCurrentThreadId();
  [System.Runtime.InteropServices.DllImport("kernel32.dll")] private static extern IntPtr GetModuleHandle(string name);
  private Thread thread;private uint threadId;private volatile bool installed;private HookProc proc;private Control owner;private Action action,managerAction;private bool held,heldM;
  internal bool Installed { get { return installed; } }
  // Pure decision, tested offline: true when this key event is taken (not passed on); toggle is set once per press.
  internal static bool DecideKey(int targetKey,int key,bool down,bool rightControl,ref bool held,out bool toggle){
   toggle=false;if(key!=targetKey)return false;
   if(down){if(held)return true;if(!rightControl)return false;held=true;toggle=true;return true;}
   if(!held)return false;held=false;return true;
  }
  internal static bool DecideManager(int key,bool down,bool rightControl,ref bool held,out bool toggle){
   return DecideKey(KeyM,key,down,rightControl,ref held,out toggle);
  }
  internal static bool Decide(int key,bool down,bool rightControl,ref bool held,out bool toggle){
   toggle=false;if(key!=KeyF)return false;
   if(down){if(held)return true;if(!rightControl)return false;held=true;toggle=true;return true;}
   if(!held)return false;held=false;return true;
  }
  internal void Start(Control target,Action request){Start(target,request,null);}
  internal void Start(Control target,Action request,Action onManagerToggle){
   if(thread!=null)return;owner=target;action=request;managerAction=onManagerToggle;held=false;heldM=false;
   using(ManualResetEvent ready=new ManualResetEvent(false)){thread=new Thread(()=>Run(ready)){IsBackground=true,Name="RCtrl+F/M"};thread.Start();ready.WaitOne(2000);}
  }
  internal void Stop(){
   Thread running=thread;if(running==null)return;thread=null;PostThreadMessage(threadId,Quit,IntPtr.Zero,IntPtr.Zero);if(running!=Thread.CurrentThread)running.Join(1000);
  }
  private void Run(ManualResetEvent ready){
   Msg msg;IntPtr hook=IntPtr.Zero;
   try{threadId=GetCurrentThreadId();PeekMessage(out msg,IntPtr.Zero,0,0,0);proc=Callback;hook=SetWindowsHookEx(KeyboardLowLevel,proc,GetModuleHandle(null),0);installed=hook!=IntPtr.Zero;}
   finally{ready.Set();}
   if(!installed)return;
   try{while(GetMessage(out msg,IntPtr.Zero,0,0)>0){}}finally{UnhookWindowsHookEx(hook);installed=false;}
  }
  private IntPtr Callback(int code,IntPtr wParam,IntPtr lParam){
   if(code>=0){int message=wParam.ToInt32();bool down=message==0x100||message==0x104,up=message==0x101||message==0x105;
    if(down||up){bool toggle;int key=System.Runtime.InteropServices.Marshal.ReadInt32(lParam);
     bool rctrl=(GetAsyncKeyState(RightControl)&0x8000)!=0;
     if(Decide(key,down,rctrl,ref held,out toggle)){if(toggle){try{owner.BeginInvoke(action);}catch(Exception){}}return (IntPtr)1;}
     if(managerAction!=null&&DecideManager(key,down,rctrl,ref heldM,out toggle)){if(toggle){try{owner.BeginInvoke(managerAction);}catch(Exception){}}return (IntPtr)1;}}}
   return CallNextHookEx(IntPtr.Zero,code,wParam,lParam);
  }
 }
}
