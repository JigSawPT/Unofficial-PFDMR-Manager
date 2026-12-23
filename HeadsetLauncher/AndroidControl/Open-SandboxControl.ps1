<#
.SYNOPSIS
    Open the Windows Sandbox guest control window for an active isolated control session.
.DESCRIPTION
    Runs inside the Windows Sandbox guest environment only (no ADB or native Python).
    Communicates with the host control session over the mapped shared folder.
.PARAMETER SharedFolder
    Path to the mapped shared IPC folder inside the sandbox.
.PARAMETER SessionId
    32-character hexadecimal session identifier.
.PARAMETER CompileOnly
    Compile and verify the C# guest UI without opening a window.
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File HeadsetLauncher\AndroidControl\Open-SandboxControl.ps1 -CompileOnly
#>
# Runs only in the guest, launched by the Manager's built-in Windows Sandbox launcher. No ADB or native Python modules.
[CmdletBinding()]
param([string]$SharedFolder,
      [ValidatePattern('^[a-f0-9]{32}$')][string]$SessionId,
      [switch]$CompileOnly)
$ErrorActionPreference='Stop'
if(-not $CompileOnly -and (-not $SharedFolder -or -not $SessionId)){throw 'SharedFolder and SessionId are required to open the guest control window.'}
Add-Type -AssemblyName System.Windows.Forms,System.Drawing,System.Web.Extensions
$client = @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public static class PfdmSandboxDpi {
    [System.Runtime.InteropServices.DllImport("user32.dll",SetLastError=true)]
    static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [System.Runtime.InteropServices.DllImport("user32.dll",SetLastError=true)]
    static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern uint GetDpiForWindow(IntPtr hwnd);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern uint GetDpiForSystem();
    public static void Enable() {
        IntPtr context=new IntPtr(-4); // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if(!SetProcessDpiAwarenessContext(context)) {
            int error=System.Runtime.InteropServices.Marshal.GetLastWin32Error();
            if(error!=5)throw new System.ComponentModel.Win32Exception(error); // Process default already fixed.
        }
        // All client Forms belong to this dedicated STA thread, including
        // when PowerShell has already fixed its process DPI default.
        if(SetThreadDpiAwarenessContext(context)==IntPtr.Zero)
            throw new System.ComponentModel.Win32Exception(System.Runtime.InteropServices.Marshal.GetLastWin32Error());
    }
    public static int EffectiveDpi(IntPtr hwnd) {
        try {
            uint dpi=hwnd!=IntPtr.Zero?GetDpiForWindow(hwnd):0;
            if(dpi<96)dpi=GetDpiForSystem();
            return dpi>=96?(int)dpi:96;
        } catch { return 96; }
    }
    public static float ScaleForDpi(int dpi) {
        return Math.Max(1.0f,(dpi>=96?dpi:96)/96.0f);
    }
    public static int ScalePx(int px,int dpi) {
        return (int)Math.Round(px*ScaleForDpi(dpi));
    }
    public static float FontPixels(float pt,int dpi) {
        return (float)Math.Round(pt*(dpi>=96?dpi:96)/72.0);
    }
}

public static class PfdmSandboxProtocol {
    public static Dictionary<string,object> Part(Dictionary<string,object> ready,string name) {
        object all,part;
        var ui=ready!=null&&ready.TryGetValue("ui",out all)?all as Dictionary<string,object>:null;
        return ui!=null&&ui.TryGetValue(name,out part)?part as Dictionary<string,object>:null;
    }
    public static bool RelativeControllerMode(Dictionary<string,object> ready) {
        var aim=Part(ready,"aim");object mode,control;
        bool absolute=aim!=null&&(Convert.ToBoolean(aim["active"])||Convert.ToBoolean(aim["mapped"]));
        return ready!=null&&ready.TryGetValue("mode",out mode)&&ready.TryGetValue("control",out control)&&
            Convert.ToString(mode)=="hand"&&Convert.ToString(control)=="controllers"&&!absolute;
    }
    public static double[] ImagePoint(int width,int height,int imageWidth,int imageHeight,int x,int y) {
        if(width<=0||height<=0||imageWidth<=0||imageHeight<=0)return null;
        double scale=Math.Min((double)width/imageWidth,(double)height/imageHeight);
        double px=(x-(width-imageWidth*scale)/2)/scale,py=(y-(height-imageHeight*scale)/2)/scale;
        return px<0||py<0||px>=imageWidth||py>=imageHeight?null:new double[]{px,py};
    }
    public static string Help(Dictionary<string,object> config,string key) {
        object all,value;
        var help=config.TryGetValue("help",out all)?all as Dictionary<string,object>:null;
        if(help==null||!help.TryGetValue(key,out value)||String.IsNullOrWhiteSpace(Convert.ToString(value)))throw new InvalidDataException("Missing common hover help: "+key);
        return Convert.ToString(value);
    }
    public static bool OffersShortcut(Dictionary<string,object> config,string key) {
        object all;if(!config.TryGetValue("shortcuts",out all))return false;
        foreach(object item in (System.Collections.IEnumerable)all)if(Convert.ToString(((Dictionary<string,object>)item)["key"])==key)return true;
        return false;
    }
    public static bool DirectTyping(Dictionary<string,object> ready) {
        var features=Part(ready,"features");object value;
        return features!=null&&features.TryGetValue("direct_typing",out value)&&Convert.ToBoolean(value);
    }
    public static bool ViewControls(Dictionary<string,object> ready) {
        var features=Part(ready,"features");object value;
        return features!=null&&features.TryGetValue("view_controls",out value)&&Convert.ToBoolean(value);
    }
    public static Dictionary<string,object> Gamepad(Dictionary<string,object> ready) {
        object value;return ready!=null&&ready.TryGetValue("gamepad",out value)?value as Dictionary<string,object>:null;
    }
    public static bool ToggleValue(Dictionary<string,object> ready,string key) {
        var state=key=="F9"?Gamepad(ready):Part(ready,"features");object value;
        return state!=null&&state.TryGetValue(key=="F9"?"enabled":"mouse_turns_view",out value)&&Convert.ToBoolean(value);
    }
    public static int[] FitWindowSize(int width,int height,int areaWidth,int areaHeight) {
        if(areaWidth<=0||areaHeight<=0)return new int[]{width,height};
        return new int[]{Math.Min(width,Math.Max(320,areaWidth)),Math.Min(height,Math.Max(320,areaHeight))};
    }
    public static string ControlStatus(Dictionary<string,object> ready) {
        object error;
        string status=Convert.ToString(ready["status"]);
        if(ready.TryGetValue("cursor_start_error",out error) && !String.IsNullOrWhiteSpace(Convert.ToString(error))
                && !status.Contains(Convert.ToString(error)))status=Convert.ToString(error)+" "+status;
        return "Control: "+Convert.ToString(ready["control"])+" · "+status;
    }
    public static bool HasStartError(Dictionary<string,object> ready) {
        object err;
        if(ready==null)return false;
        if(ready.TryGetValue("cursor_start_error",out err)&&!String.IsNullOrWhiteSpace(Convert.ToString(err)))return true;
        if(ready.TryGetValue("failure",out err)&&!String.IsNullOrWhiteSpace(Convert.ToString(err)))return true;
        return false;
    }
    public static string ControlTarget(Dictionary<string,object> ready,string target) {
        if(ready==null)return null;
        object currentObj;
        string current=ready.TryGetValue("control",out currentObj)?Convert.ToString(currentObj):"";
        // A refused Cursor start can leave working motion controllers in the foreground app.
        object failure;
        if(target=="cursor" && HasStartError(ready))return target;
        if(ready.TryGetValue("failure",out failure)&&!String.IsNullOrWhiteSpace(Convert.ToString(failure)))return target;
        return current==target?"view":target;
    }
}

public sealed class PfdmSandboxControl : Form {
    // Same soft graphite palette as HeadsetLauncher/Theme.cs.
    static readonly Color ThemePage = Color.FromArgb(21,23,27);
    static readonly Color ThemeSurface = Color.FromArgb(29,32,37);
    static readonly Color ThemeRaised = Color.FromArgb(39,43,50);
    static readonly Color ThemeHover = Color.FromArgb(49,54,62);
    static readonly Color ThemePressed = Color.FromArgb(58,64,73);
    static readonly Color ThemeEdge = Color.FromArgb(56,61,70);
    static readonly Color ThemeInk = Color.FromArgb(226,229,234);
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
    static void EnableDarkTitleBar(Form form) {
        Action apply = delegate {
            if(!form.IsHandleCreated)return;
            int on=1;
            try { if(DwmSetWindowAttribute(form.Handle,20,ref on,4)!=0)DwmSetWindowAttribute(form.Handle,19,ref on,4); } catch {}
        };
        if(form.IsHandleCreated)apply();
        form.HandleCreated+=delegate { apply(); };
    }
    static void StyleButton(Button b) {
        b.FlatStyle=FlatStyle.Flat;b.BackColor=ThemeRaised;b.ForeColor=ThemeInk;b.Cursor=Cursors.Hand;
        b.FlatAppearance.BorderColor=ThemeEdge;b.FlatAppearance.BorderSize=1;
        b.FlatAppearance.MouseOverBackColor=ThemeHover;b.FlatAppearance.MouseDownBackColor=ThemePressed;
        b.UseVisualStyleBackColor=false;
    }
    static void ApplyDarkTheme(Control root) {
        var form=root as Form;
        if(form!=null) { form.BackColor=ThemePage;form.ForeColor=ThemeInk;EnableDarkTitleBar(form); }
        foreach(Control c in root.Controls) {
            if(c is Button)StyleButton((Button)c);
            else if(c is FlowLayoutPanel) { c.BackColor=ThemeSurface;c.ForeColor=ThemeInk; }
            else if(c is TextBox) { c.BackColor=ThemeRaised;c.ForeColor=ThemeInk;((TextBox)c).BorderStyle=BorderStyle.FixedSingle; }
            else if(c is ListBox) { c.BackColor=ThemeRaised;c.ForeColor=ThemeInk;((ListBox)c).BorderStyle=BorderStyle.FixedSingle; }
            else if(c is CheckBox) { c.BackColor=Color.Transparent;c.ForeColor=ThemeInk; }
            else if(c is Label) { c.ForeColor=ThemeInk; }
            if(c.HasChildren)ApplyDarkTheme(c);
        }
    }
    const float UiFontPt = 10.5f;
    const float StatusFontPt = 11.0f;
    const float MonoFontPt = 10.5f;
    const int WmDpiChanged = 0x02E0;
    int currentDpi = 96;
    Font uiFont, statusFont, monoFont;
    readonly List<Font> ownedFonts = new List<Font>();
    FlowLayoutPanel actions, controllerActions;
    Button typeText;
    readonly List<Button> styledButtons = new List<Button>();
    readonly List<CheckBox> actionChecks = new List<CheckBox>();
    readonly string folder, session;
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly Dictionary<string,object> config;
    readonly ToolTip tips = new ToolTip { InitialDelay=600,ReshowDelay=100,AutoPopDelay=15000,ShowAlways=true };
    readonly List<Control> viewControls = new List<Control>();
    CheckBox turnsView, gamepadChoice;
    readonly PictureBox picture = new PictureBox { Dock=DockStyle.Fill, SizeMode=PictureBoxSizeMode.Zoom, BackColor=Color.FromArgb(14,16,20) };
    readonly Label status = new Label { Dock=DockStyle.Bottom, Height=52, BackColor=ThemeSurface, ForeColor=ThemeInk, Padding=new Padding(12,8,12,8), TextAlign=ContentAlignment.MiddleLeft, UseMnemonic=false, Text="Preparing the host control session…" };
    readonly TextBox keysText = new TextBox { Multiline=true,ReadOnly=true,Dock=DockStyle.Bottom,Height=220,ScrollBars=ScrollBars.Both,WordWrap=false,Visible=false,BackColor=ThemePage,ForeColor=ThemeInk,BorderStyle=BorderStyle.FixedSingle };
    readonly Timer timer = new Timer { Interval=20 };
    readonly Queue<Dictionary<string,object>> queue = new Queue<Dictionary<string,object>>();
    readonly HashSet<string> keys = new HashSet<string>();
    Dictionary<string,object> ready;
    string previousMode;
    string localError;
    bool dialogOpen;
    Dictionary<string,object> pendingTextContext;
    bool awaitingSystem, awaitingApps;
    long systemVersion, appsVersion;
    long sequence, pending, frameSequence=-1, lastPainted=-1, painted, heartbeat;
    DateTime firstPaint, lastHeartbeat=DateTime.MinValue, lastReceipt=DateTime.UtcNow;
    int imageWidth, imageHeight;
    Point? lastPoint;
    bool ending;
    int S(int px) { return PfdmSandboxDpi.ScalePx(px,currentDpi); }
    static Font MakeFont(string family,float pt,int dpi) {
        return new Font(family,PfdmSandboxDpi.FontPixels(pt,dpi),FontStyle.Regular,GraphicsUnit.Pixel);
    }
    void SetStatusText(string text) {
        if(status.Text==text)return;
        status.Text=text;
        UpdateStatusHeight();
    }
    void UpdateStatusHeight() {
        if(statusFont==null)return;
        int availWidth=Math.Max(S(240),status.ClientSize.Width-status.Padding.Horizontal);
        int measured=TextRenderer.MeasureText(status.Text??"",statusFont,new Size(availWidth,0),TextFormatFlags.WordBreak|TextFormatFlags.NoPrefix).Height;
        int target=Math.Max(S(48),Math.Min(S(144),measured+status.Padding.Vertical+S(8)));
        if(status.Height!=target)status.Height=target;
    }
    void ApplyDpi(int dpi) {
        dpi=dpi>=96?dpi:96;
        bool needFonts=uiFont==null||dpi!=currentDpi;
        currentDpi=dpi;
        if(needFonts) {
            uiFont=MakeFont("Segoe UI",UiFontPt,dpi);
            statusFont=MakeFont("Segoe UI",StatusFontPt,dpi);
            monoFont=MakeFont("Consolas",MonoFontPt,dpi);
            ownedFonts.Add(uiFont);ownedFonts.Add(statusFont);ownedFonts.Add(monoFont);
        }
        SuspendLayout();
        if(actions!=null)actions.SuspendLayout();
        if(controllerActions!=null)controllerActions.SuspendLayout();
        Font=uiFont;
        status.Font=statusFont;
        status.Padding=new Padding(S(12),S(8),S(12),S(8));
        keysText.Font=monoFont;
        keysText.Height=S(220);
        if(actions!=null) {
            actions.Font=uiFont;
            actions.Padding=new Padding(S(8),S(6),S(8),S(6));
            actions.Height=S(124);
        }
        if(controllerActions!=null) {
            controllerActions.Font=uiFont;
            controllerActions.Padding=new Padding(S(8),S(6),S(8),S(6));
            controllerActions.Height=S(84);
        }
        foreach(Button b in styledButtons) {
            b.Font=uiFont;
            b.AutoSize=true;
            b.AutoSizeMode=AutoSizeMode.GrowAndShrink;
            b.MinimumSize=new Size(0,S(34));
            b.Padding=new Padding(S(8),S(3),S(8),S(3));
            b.Margin=new Padding(S(4),S(4),S(4),S(4));
        }
        foreach(CheckBox c in actionChecks) {
            c.Font=uiFont;
            c.Margin=new Padding(S(6),S(9),S(6),S(4));
        }
        UpdateStatusHeight();
        if(controllerActions!=null)controllerActions.ResumeLayout(true);
        if(actions!=null)actions.ResumeLayout(true);
        ResumeLayout(true);
        FitBars();
    }
    // FlowLayoutPanel wraps at the client width. Leave room for the picture on short screens.
    void FitBars() {
        if(!Visible || ClientSize.Width<=0 || WindowState==FormWindowState.Minimized)return;
        int available=Math.Max(0,ClientSize.Height-status.Height-(keysText.Visible?keysText.Height:0));
        foreach(FlowLayoutPanel bar in new[]{actions,controllerActions}) {
            int need=bar.GetPreferredSize(new Size(ClientSize.Width,0)).Height;
            int height=Math.Min(need,Math.Max(S(62),available/3));
            if(bar.Height!=height)bar.Height=height;
        }
    }
    protected override void WndProc(ref Message m) {
        base.WndProc(ref m);
        if(m.Msg==WmDpiChanged) {
            int nextDpi=(int)((long)m.WParam&0xFFFF);
            if(nextDpi>=96&&nextDpi!=currentDpi)ApplyDpi(nextDpi);
        }
    }
    public PfdmSandboxControl(string shared, string id) {
        folder=Path.GetFullPath(shared);session=id;
        if(Path.GetFileName(folder)!=session || !Directory.Exists(folder))throw new IOException("Wrong session IPC folder.");
        using(var r=new StreamReader(Path.Combine(folder,"client-config.json"),Encoding.UTF8))config=json.Deserialize<Dictionary<string,object>>(r.ReadToEnd());
        if(Convert.ToString(config["session"])!=session)throw new IOException("Wrong controller-button session.");
        keysText.Text=Convert.ToString(config["keys"]).Replace("\n",Environment.NewLine);SetHelp(keysText,"keysTable");
        currentDpi=PfdmSandboxDpi.EffectiveDpi(IntPtr.Zero);
        Text="Unofficial PFDMR Manager · Sandbox control";ClientSize=new Size(S(1100),S(820));MinimumSize=new Size(S(720),S(550));KeyPreview=true;
        BackColor=ThemePage;ForeColor=ThemeInk;EnableDarkTitleBar(this);
        actions=new FlowLayoutPanel { Dock=DockStyle.Top,Height=S(124),AutoScroll=true,BackColor=ThemeSurface,ForeColor=ThemeInk,Padding=new Padding(S(8),S(6),S(8),S(6)) };
        AddButton(actions,"Cursor mode",delegate { ControlMode("cursor"); });
        AddButton(actions,"Motion controllers mode",delegate { ControlMode("controllers"); });
        // Since 17/11 window commands are Right Ctrl + a letter: F8 does nothing and the help is keyed by the new labels.
        // The two mode buttons above switch the control mode, as in the control window.
        AddButton(actions,"Home",delegate { KeyTap("F1"); },"Home (RCtrl+H)");
        AddButton(actions,"Reset controllers (Z)",delegate { KeyTap("z"); });
        AddButton(actions,"Stop session",delegate { RequestStop(); });
        typeText=AddButton(actions,"Type text",delegate { Ui("prepare_text"); });
        AddButton(actions,"Read system dialog",delegate { Ui("system_dialog"); });
        AddButton(actions,"Align aim (experimental)",delegate { Ui("align_aim"); });
        AddButton(actions,"Select headset apps",delegate { Ui("refresh_apps"); });
        AddButton(actions,"Keys",delegate { keysText.Visible=!keysText.Visible; });
        foreach(object item in (System.Collections.IEnumerable)config["shortcuts"]) {
            var shortcut=(Dictionary<string,object>)item;string key=Convert.ToString(shortcut["key"]),label=Convert.ToString(shortcut["label"]);
            Control control;
            if(Convert.ToBoolean(shortcut["toggle"])) {
                var choice=new CheckBox { Text=label,AutoSize=true,AutoCheck=false,ForeColor=ThemeInk,BackColor=Color.Transparent,Margin=new Padding(S(6),S(9),S(6),S(4)) };
                choice.Click+=delegate { KeyTap(key); };SetHelp(choice,Convert.ToString(shortcut["help_key"]));actions.Controls.Add(choice);actionChecks.Add(choice);control=choice;
                if(key=="M")turnsView=choice;
                if(key=="F9")gamepadChoice=choice;
            } else control=AddButton(actions,label,delegate { KeyTap(key); },Convert.ToString(shortcut["help_key"]));
            if(Convert.ToBoolean(shortcut["requires_view"])) { viewControls.Add(control);control.Visible=false; }
            if(key=="F9")control.Visible=false;
        }
        // The image is also the input surface. Keep first-use help away from the target.
        string pictureHelp=PfdmSandboxProtocol.Help(config,"playCanvas");
        bool pictureHelpShown=false;
        picture.MouseHover+=delegate {
            if(pictureHelpShown || Control.MouseButtons!=MouseButtons.None)return;
            var at=picture.PointToClient(Control.MousePosition);
            if(!picture.ClientRectangle.Contains(at))return;
            int width=Math.Min(S(340),Math.Max(1,picture.Width-S(24)));
            var text=new StringBuilder();
            string line="";
            foreach(string word in pictureHelp.Split(' ')) {
                string next=line.Length==0?word:line+" "+word;
                if(line.Length!=0 && TextRenderer.MeasureText(next,SystemFonts.StatusFont).Width>width) {
                    text.AppendLine(line);line=word;
                } else line=next;
            }
            text.Append(line);
            var size=TextRenderer.MeasureText(text.ToString(),SystemFonts.StatusFont);
            int y=at.Y<picture.Height/2?picture.Height-size.Height-S(20):S(6);
            tips.Show(text.ToString(),picture,Math.Max(0,(picture.Width-size.Width)/2),Math.Max(0,y),5000);
            pictureHelpShown=true;
        };
        picture.MouseLeave+=delegate { tips.Hide(picture); };
        picture.MouseDown+=delegate { tips.Hide(picture); };
        picture.MouseWheel+=delegate { tips.Hide(picture); };
        Controls.Add(picture);Controls.Add(status);Controls.Add(actions);Controls.Add(keysText);
        controllerActions=new FlowLayoutPanel { Dock=DockStyle.Bottom,Height=S(84),AutoScroll=true,BackColor=ThemeSurface,ForeColor=ThemeInk,Padding=new Padding(S(8),S(6),S(8),S(6)) };
        {
            foreach(var item in (System.Collections.IEnumerable)config["buttons"]) {
                var row=(Dictionary<string,object>)item;object input=row["control"];
                var b=new Button { Text=Convert.ToString(row["side"])+" · "+Convert.ToString(row["label"]),AutoSize=true,AutoSizeMode=AutoSizeMode.GrowAndShrink,MinimumSize=new Size(0,S(34)),Padding=new Padding(S(8),S(3),S(8),S(3)) };StyleButton(b);styledButtons.Add(b);
                b.MouseDown+=delegate { if(input is string)Enqueue("key","keysym",(string)input,"down",true);else Enqueue("raw_button","number",Convert.ToInt32(input),"down",true); };
                b.MouseUp+=delegate { if(input is string)Enqueue("key","keysym",(string)input,"down",false);else Enqueue("raw_button","number",Convert.ToInt32(input),"down",false); };
                SetHelp(b,Convert.ToString(row["help_key"]));
                controllerActions.Controls.Add(b);
            }
        }
        Controls.Add(controllerActions);
        ApplyDpi(currentDpi);
        Shown+=delegate { FitBars(); };
        Resize+=delegate { UpdateStatusHeight();FitBars(); };
        keysText.VisibleChanged+=delegate { FitBars(); };
        status.SizeChanged+=delegate { FitBars(); };
        foreach(Control item in actions.Controls)item.VisibleChanged+=delegate { FitBars(); };
        picture.MouseMove+=delegate(object sender,MouseEventArgs e) { PointAt(e.X,e.Y); };
        picture.MouseLeave+=delegate { lastPoint=null; };
        picture.MouseDown+=delegate(object sender,MouseEventArgs e) { if(PointAt(e.X,e.Y))Enqueue(ControllerMode()?"raw_button":"button","number",Number(e.Button),"down",true); };
        picture.MouseUp+=delegate(object sender,MouseEventArgs e) { Enqueue(ControllerMode()?"raw_button":"button","number",Number(e.Button),"down",false); };
        picture.MouseWheel+=delegate(object sender,MouseEventArgs e) { Enqueue(ControllerMode()?"raw_wheel":"wheel","delta",ControllerMode()?e.Delta/120:e.Delta); };
        picture.Paint+=delegate { RecordPaint(); };
        KeyDown+=delegate(object sender,KeyEventArgs e) {
            string k=KeyName(e.KeyCode);
            if(k=="F9"&&!PfdmSandboxProtocol.OffersShortcut(config,k)) { e.SuppressKeyPress=true;return; }
            if(ready!=null&&Convert.ToString(ready["mode"])=="cursor"&&
               k!="F1"&&k!="F8"&&k!="Escape"&&k!="Return"&&k!="BackSpace"&&k!="Tab"&&k!="Left"&&k!="Right"&&k!="Up"&&k!="Down"&&
               !(k!=null&&k.Length>1&&PfdmSandboxProtocol.OffersShortcut(config,k)))return;
            if(k!=null&&keys.Add(k))Enqueue("key","keysym",k,"down",true);e.SuppressKeyPress=true;
        };
        KeyPress+=delegate(object sender,KeyPressEventArgs e) { if(ready!=null&&Convert.ToString(ready["mode"])=="cursor"&&!Char.IsControl(e.KeyChar)) { Enqueue("key","keysym",e.KeyChar.ToString(),"char",e.KeyChar.ToString(),"down",true);e.Handled=true; } };
        KeyUp+=delegate(object sender,KeyEventArgs e) { string k=KeyName(e.KeyCode);if(k!=null&&keys.Remove(k))Enqueue("key","keysym",k,"down",false);e.SuppressKeyPress=true; };
        Deactivate+=delegate { foreach(string k in keys)Enqueue("key","keysym",k,"down",false);keys.Clear();foreach(int n in new int[]{1,2,3})Enqueue(ControllerMode()?"raw_button":"button","number",n,"down",false);Enqueue("key","keysym","Escape","down",true);lastPoint=null; };
        Load+=delegate {
            int dpi=PfdmSandboxDpi.EffectiveDpi(Handle);
            if(dpi!=currentDpi)ApplyDpi(dpi);
            Rectangle area=Screen.FromControl(this).WorkingArea;
            int[] minFit=PfdmSandboxProtocol.FitWindowSize(S(720),S(550),area.Width,area.Height);
            MinimumSize=new Size(minFit[0],minFit[1]);
            int[] fit=PfdmSandboxProtocol.FitWindowSize(S(1100),S(820),area.Width,area.Height);
            ClientSize=new Size(fit[0],fit[1]);
            int[] outerFit=PfdmSandboxProtocol.FitWindowSize(Width,Height,area.Width,area.Height);
            Size=new Size(outerFit[0],outerFit[1]);
            Left=Math.Max(area.Left,Math.Min(Left,area.Right-Width));
            Top=Math.Max(area.Top,Math.Min(Top,area.Bottom-Height));
            UpdateStatusHeight();
        };
        Shown+=delegate { Write("client-ready.json",new { session=session,pid=System.Diagnostics.Process.GetCurrentProcess().Id,via="via Windows Sandbox",dpi=currentDpi });timer.Start(); };
        FormClosing+=delegate { RequestStop();timer.Stop();Write("client-closed.json",new { session=session,painted=painted,seconds=painted>1?(DateTime.UtcNow-firstPaint).TotalSeconds:0 });if(picture.Image!=null)picture.Image.Dispose(); };
        FormClosed+=delegate { tips.Dispose();foreach(Font f in ownedFonts)f.Dispose();ownedFonts.Clear(); };
        timer.Tick+=delegate { Poll(); };
    }
    void SetHelp(Control control,string key) { tips.SetToolTip(control,PfdmSandboxProtocol.Help(config,key)); }
    Button AddButton(FlowLayoutPanel parent,string text,Action action,string helpKey=null) { var b=new Button { Text=text,AutoSize=true,AutoSizeMode=AutoSizeMode.GrowAndShrink,MinimumSize=new Size(0,S(34)),Padding=new Padding(S(8),S(3),S(8),S(3)),Margin=new Padding(S(4),S(4),S(4),S(4)) };if(uiFont!=null)b.Font=uiFont;StyleButton(b);b.Click+=delegate { action(); };SetHelp(b,helpKey??text);parent.Controls.Add(b);if(parent==actions||parent==controllerActions)styledButtons.Add(b);return b; }
    static int Number(MouseButtons button) { return button==MouseButtons.Right?3:button==MouseButtons.Middle?2:1; }
    static string KeyName(Keys key) {
        if(key>=Keys.A&&key<=Keys.Z)return key.ToString().ToLowerInvariant();
        if(key>=Keys.F1&&key<=Keys.F12)return key.ToString();
        switch(key) { case Keys.Space:return "space";case Keys.Escape:return "Escape";case Keys.Return:return "Return";case Keys.Back:return "BackSpace";case Keys.Tab:return "Tab";case Keys.ShiftKey:return "Shift_L";case Keys.ControlKey:return "Control_L";case Keys.Menu:return "Alt_L";case Keys.Home:return "Home";case Keys.Left:return "Left";case Keys.Right:return "Right";case Keys.Up:return "Up";case Keys.Down:return "Down";default:return null; }
    }
    void KeyTap(string key) { Enqueue("key","keysym",key,"down",true);Enqueue("key","keysym",key,"down",false); }
    Dictionary<string,object> UiState(string name) {
        return PfdmSandboxProtocol.Part(ready,name);
    }
    bool ControllerMode() {
        return PfdmSandboxProtocol.RelativeControllerMode(ready);
    }
    void ControlMode(string target) {
        string next=PfdmSandboxProtocol.ControlTarget(ready,target);
        if(next==null)return;
        Enqueue("control","control",next);
    }
    void UpdateShortcutControls() {
        typeText.Visible=!PfdmSandboxProtocol.DirectTyping(ready);
        bool view=PfdmSandboxProtocol.ViewControls(ready);
        foreach(Control control in viewControls)control.Visible=view;
        if(turnsView!=null)turnsView.Checked=PfdmSandboxProtocol.ToggleValue(ready,"M");
        if(gamepadChoice!=null) { gamepadChoice.Visible=PfdmSandboxProtocol.Gamepad(ready)!=null;gamepadChoice.Checked=PfdmSandboxProtocol.ToggleValue(ready,"F9"); }
    }
    void Ui(string action,params object[] fields) {
        if(ready==null)return;
        if(action=="system_dialog"&&fields.Length==0) { var current=UiState("system_dialog");systemVersion=current==null?0:Convert.ToInt64(current["version"]);awaitingSystem=true; }
        if(action=="refresh_apps") { var current=UiState("apps");appsVersion=current==null?0:Convert.ToInt64(current["version"]);awaitingApps=true; }
        var values=new List<object>{"action",action};values.AddRange(fields);Enqueue("ui",values.ToArray());
    }
    void TextDialog(Dictionary<string,object> context) {
        using(var dialog=new Form { Text="Type in headset app",Font=uiFont,ClientSize=new Size(S(560),S(196)),StartPosition=FormStartPosition.CenterParent,MinimizeBox=false,MaximizeBox=false }) {
            var help=new Label { Text="First focus a field with the VR ray. Sending text does not submit the form.",Dock=DockStyle.Top,Height=S(48),Padding=new Padding(S(8),S(6),S(8),S(4)) };
            var text=new TextBox { Dock=DockStyle.Top,MaxLength=4096 };
            var hardware=new CheckBox { Text="Use a temporary hardware keyboard",Checked=Convert.ToBoolean(context["hardware"]),Dock=DockStyle.Top,Height=S(34),Padding=new Padding(S(8),S(4),S(8),S(4)) };
            SetHelp(text,"textEntry");SetHelp(hardware,"hardwareKeyboard");
            var buttons=new FlowLayoutPanel { Dock=DockStyle.Bottom,Height=S(48),Padding=new Padding(S(6),S(4),S(6),S(4)) };
            AddButton(buttons,"Send text",delegate { if(text.Text.Length==0)return;Ui("send_text","text",text.Text,"hardware",hardware.Checked,"generation",context["generation"],"package",context["package"]);dialog.Close(); });
            AddButton(buttons,"Cancel",delegate { dialog.Close(); });
            dialog.Controls.Add(hardware);dialog.Controls.Add(text);dialog.Controls.Add(help);dialog.Controls.Add(buttons);dialog.Shown+=delegate { text.Focus(); };ShowGuestDialog(dialog);
        }
    }
    void SystemDialog(Dictionary<string,object> prompt) {
        using(var dialog=new Form { Text="Android system dialog",Font=uiFont,ClientSize=new Size(S(700),S(260)),StartPosition=FormStartPosition.CenterParent,MinimizeBox=false,MaximizeBox=false }) {
            var message=new Label { Text=Convert.ToString(prompt["message"]),Dock=DockStyle.Fill,Padding=new Padding(S(12)) };
            var buttons=new FlowLayoutPanel { Dock=DockStyle.Bottom,Height=S(96),AutoScroll=true,Padding=new Padding(S(6),S(4),S(6),S(4)) };
            foreach(object value in (System.Collections.IEnumerable)prompt["buttons"]) {
                var option=(Dictionary<string,object>)value;
                AddButton(buttons,Convert.ToString(option["label"]),delegate { Ui("system_dialog","resource",option["id"],"dialog_token",prompt["token"]);dialog.Close(); },"systemAction");
            }
            AddButton(buttons,"Refresh system dialog",delegate { Ui("system_dialog");dialog.Close(); });
            AddButton(buttons,"Close",delegate { dialog.Close(); });
            dialog.Controls.Add(message);dialog.Controls.Add(buttons);ShowGuestDialog(dialog);
        }
    }
    void AppsDialog(Dictionary<string,object> catalog) {
        using(var dialog=new Form { Text="Select headset apps",Font=uiFont,ClientSize=new Size(S(680),S(480)),StartPosition=FormStartPosition.CenterParent,MinimizeBox=false,MaximizeBox=false }) {
            var list=new ListBox { Dock=DockStyle.Fill,HorizontalScrollbar=true,IntegralHeight=false };
            SetHelp(list,"appPickerList");
            var rows=new List<Dictionary<string,object>>();
            foreach(object value in (System.Collections.IEnumerable)catalog["items"]) { var row=(Dictionary<string,object>)value;rows.Add(row);list.Items.Add(Convert.ToString(row["label"])+" · "+Convert.ToString(row["package"])); }
            var message=new Label { Text=Convert.ToString(catalog["error"]),Dock=DockStyle.Top,Height=S(40),Padding=new Padding(S(8),S(6),S(8),S(4)) };
            var buttons=new FlowLayoutPanel { Dock=DockStyle.Bottom,Height=S(48),Padding=new Padding(S(6),S(4),S(6),S(4)) };
            AddButton(buttons,"Open on headset",delegate { if(list.SelectedIndex<0)return;Ui("open_app","component",rows[list.SelectedIndex]["component"]);dialog.Close(); });
            AddButton(buttons,"Refresh list",delegate { Ui("refresh_apps");dialog.Close(); });
            AddButton(buttons,"Close",delegate { dialog.Close(); });
            dialog.Controls.Add(list);dialog.Controls.Add(message);dialog.Controls.Add(buttons);ShowGuestDialog(dialog);
        }
    }
    void ShowGuestDialog(Form dialog) {
        Rectangle area=Screen.FromControl(this).WorkingArea;
        int[] fit=PfdmSandboxProtocol.FitWindowSize(dialog.ClientSize.Width,dialog.ClientSize.Height,area.Width,area.Height);
        dialog.ClientSize=new Size(fit[0],fit[1]);
        ApplyDarkTheme(dialog);dialogOpen=true;try { dialog.ShowDialog(this); }finally { dialogOpen=false; }
    }
    void UiUpdates() {
        if(dialogOpen)return;
        if(pendingTextContext!=null) { var context=pendingTextContext;pendingTextContext=null;TextDialog(context);return; }
        var system=UiState("system_dialog");var apps=UiState("apps");
        if(awaitingSystem&&system!=null&&!Convert.ToBoolean(system["pending"])&&Convert.ToInt64(system["version"])>systemVersion) { awaitingSystem=false;SystemDialog(system); }
        if(awaitingApps&&apps!=null&&!Convert.ToBoolean(apps["pending"])&&Convert.ToInt64(apps["version"])>appsVersion) { awaitingApps=false;AppsDialog(apps); }
    }
    bool PointAt(int x,int y) {
        if(ready==null||Convert.ToString(ready["control"])=="view")return false;
        var point=PfdmSandboxProtocol.ImagePoint(picture.ClientSize.Width,picture.ClientSize.Height,imageWidth,imageHeight,x,y);
        if(point==null) { lastPoint=null;return false; }
        if(ControllerMode()) {
            if(lastPoint.HasValue)Enqueue("raw_motion","dx",x-lastPoint.Value.X,"dy",y-lastPoint.Value.Y);
            lastPoint=new Point(x,y);
        } else { lastPoint=null;Enqueue("move","x",point[0],"y",point[1]); }
        return true;
    }
    void Enqueue(string kind,params object[] fields) {
        if(ending||ready==null)return;
        if(kind=="ui"||kind=="control"||kind=="key")localError=null;
        var command=new Dictionary<string,object>{{"kind",kind}};
        for(int i=0;i<fields.Length;i+=2)command[(string)fields[i]]=fields[i+1];
        // Keep only the newest unsent hover. Button/key edges are never coalesced.
        if((kind=="move"||kind=="raw_motion")&&queue.Count>0) {
            var rows=queue.ToArray();var last=rows[rows.Length-1];
            if((string)last["kind"]==kind) {
                if(kind=="raw_motion") { command["dx"]=Convert.ToDouble(command["dx"])+Convert.ToDouble(last["dx"]);command["dy"]=Convert.ToDouble(command["dy"])+Convert.ToDouble(last["dy"]); }
                queue.Clear();for(int i=0;i<rows.Length-1;i++)queue.Enqueue(rows[i]);
            }
        }
        if(queue.Count>=128) { RequestStop();SetStatusText("Input queue full. Stopping and restoring the session…");return; }
        queue.Enqueue(command);
    }
    Dictionary<string,object> Read(string name) { using(var f=new FileStream(Path.Combine(folder,"sandbox-input",name),FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))using(var r=new StreamReader(f,Encoding.UTF8))return json.Deserialize<Dictionary<string,object>>(r.ReadToEnd()); }
    void RecordPaint() {
        if(frameSequence<0||lastPainted==frameSequence)return;lastPainted=frameSequence;
        if(painted++==0)firstPaint=DateTime.UtcNow;
        if(painted%30==0) {
            // A shared reader may briefly deny replacement. Drop only this telemetry publication.
            try { Write("client-metrics.json",new { session=session,painted=painted,seconds=(DateTime.UtcNow-firstPaint).TotalSeconds,painted_fps=(painted-1)/Math.Max(.001,(DateTime.UtcNow-firstPaint).TotalSeconds),frame=frameSequence,via="via Windows Sandbox" }); }
            catch(IOException) { }
        }
    }
    void Write(string name,object data) { string path=Path.Combine(folder,name),tmp=path+".next";File.WriteAllText(tmp,json.Serialize(data),new UTF8Encoding(false));if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path); }
    void RequestStop() { if(ending)return;ending=true;File.WriteAllText(Path.Combine(folder,"stop.request"),"Stop session",new UTF8Encoding(false));SetStatusText("Stopping the host session and restoring the headset…"); }
    void Poll() {
        try {
            if((DateTime.UtcNow-lastHeartbeat).TotalSeconds>=1) { Write("client-live.json",new { session=session,sequence=++heartbeat });lastHeartbeat=DateTime.UtcNow; }
            if(File.Exists(Path.Combine(folder,"host-closed.json"))) { ending=true;Close();return; }
            ready=Read("ready.json");
            if(Convert.ToString(ready["session"])!=session||Convert.ToString(ready["via"])!="via Windows Sandbox")throw new IOException("Wrong host session.");
            UpdateShortcutControls();
            string mode=Convert.ToString(ready["mode"])+":"+Convert.ToString(ready["control"]);if(mode!=previousMode)lastPoint=null;previousMode=mode;
            if(Convert.ToBoolean(ready["closed"])) { ending=true;Close();return; }
            if(pending!=0) {
                var result=Read("result.json");
                if(Convert.ToInt64(result["sequence"])==pending) {
                    pending=0;lastReceipt=DateTime.UtcNow;
                    if(result.ContainsKey("rejected")) { awaitingSystem=awaitingApps=false;localError="Input refused: "+Convert.ToString(result["error"]); }
                    else if(result.ContainsKey("action")&&Convert.ToString(result["action"])=="prepare_text")pendingTextContext=(Dictionary<string,object>)result["ui_result"];
                }
            }
            if(!ending&&pending==0&&queue.Count>0) {
                var c=queue.Dequeue();c["pid"]=ready["pid"];c["session"]=session;c["token"]=ready["token"];c["sequence"]=++sequence;
                string path=Path.Combine(folder,"sandbox-input","command.json"),tmp=path+".next";File.WriteAllText(tmp,json.Serialize(c),new UTF8Encoding(false));
                // Consume before the atomic publication. Never replay an uncertain edge.
                pending=sequence;if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path);
            }
            if(pending!=0&&(DateTime.UtcNow-lastReceipt).TotalSeconds>10)SetStatusText("Waiting for the host. Stop session remains available.");
            UiUpdates();
            if(!ending&&pending==0)SetStatusText(localError??PfdmSandboxProtocol.ControlStatus(ready));
            var info=Read("frame-info.json");long next=Convert.ToInt64(info["sequence"]);
            if(next!=frameSequence) {
                byte[] bytes;using(var f=new FileStream(Path.Combine(folder,"sandbox-input","frame.jpg"),FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))using(var m=new MemoryStream()) { f.CopyTo(m);bytes=m.ToArray(); }
                using(var sha=SHA256.Create())if(BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","").ToLowerInvariant()!=Convert.ToString(info["sha256"]))return;
                Image image;using(var m=new MemoryStream(bytes))using(var decoded=Image.FromStream(m))image=new Bitmap(decoded);
                imageWidth=image.Width;imageHeight=image.Height;var old=picture.Image;picture.Image=image;if(old!=null)old.Dispose();frameSequence=next;
            }
        } catch(FileNotFoundException) { } catch(IOException) { } catch(ArgumentException) { } catch(Exception error) { localError=error.Message;SetStatusText(localError); }
    }
}
'@
Add-Type -TypeDefinition $client -ReferencedAssemblies System.dll,System.Core.dll,System.Windows.Forms.dll,System.Drawing.dll,System.Web.Extensions.dll
if($CompileOnly){[PSCustomObject]@{compiled=$true;gui_opened=$false;headset_accessed=$false;client='PowerShell/WinForms'}|ConvertTo-Json -Compress;return}
[PfdmSandboxDpi]::Enable()
[Windows.Forms.Application]::EnableVisualStyles()
[Windows.Forms.Application]::Run([PfdmSandboxControl]::new($SharedFolder,$SessionId))
