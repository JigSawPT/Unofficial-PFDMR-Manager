using System;
using System.Diagnostics;
using System.Drawing;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal sealed class HelperInstallDialog : PFDMHeadset.Shown.Form {
        // Offered for Steam Link (helper_install.REASONS), the first line says why in Steam Link's words.
        internal const string SteamLinkReason = "Steam Link needs a small helper on the headset, so it can connect again safely.";
        // For Manager functions and fixes, "Find the headset again" (StandaloneControl/wifi_reconnect.py).
        internal const string WifiReason = "The Manager can find the headset again by itself after its Wi-Fi drops or it restarts.\nFor that it needs a small helper on the headset. Back leaves this off; you can switch it on later under Manager functions and fixes.";
        internal static bool Known(string reason) {return reason==null||reason=="steamlink"||reason=="wifi";}
        internal HelperInstallDialog() : this(null) {}
        internal HelperInstallDialog(string reason) {
            Text="Install Manager's headset helper";ClientSize=new Size(640,280);
            AutoScaleMode=AutoScaleMode.Dpi;FormBorderStyle=FormBorderStyle.FixedDialog;
            MaximizeBox=false;Theme.Minimizable(this);StartPosition=FormStartPosition.CenterScreen;Theme.Window(this);
            var layout=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=2,Padding=new Padding(24)};
            layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));layout.RowStyles.Add(new RowStyle(SizeType.Absolute,48));
            var body=new Label {Dock=DockStyle.Fill,Font=Theme.Font(11,FontStyle.Regular),
                Text=(reason=="wifi"?WifiReason+"\nIt also supports virtual controllers and headset settings.":reason=="steamlink"?SteamLinkReason+"\nIt also supports virtual controllers and headset settings.":"This action needs a small helper on the headset.\nIt supports virtual controllers and headset settings.")+"\nPackage: pt.pfdm.standaloneinput.\nContinue installs the helper and resumes this action.\nSteam Link is installed again over itself once; its data stays.\nYour other apps are not changed or removed."};
            var buttons=new FlowLayoutPanel {Dock=DockStyle.Fill,FlowDirection=FlowDirection.RightToLeft,WrapContents=false,Margin=Padding.Empty};
            var next=new Button {Text="Continue",DialogResult=DialogResult.OK,Width=160,Height=40};
            var back=new Button {Text="Back",DialogResult=DialogResult.Cancel,Width=160,Height=40};
            buttons.Controls.Add(next);buttons.Controls.Add(back);layout.Controls.Add(body,0,0);layout.Controls.Add(buttons,0,1);Controls.Add(layout);
            HoverHelp.Text["HelperInstallDialog/Continue"]="Continue installs the helper and resumes this action.";
            HoverHelp.Text["HelperInstallDialog/Back"]="Goes back one screen.";
            AcceptButton=next;CancelButton=back;Theme.Apply(this,next);HoverHelp.Apply(this);
        }
        static Process RetainParent(int id) {
            Process parent=null;
            try {
                parent=Process.GetProcessById(id);
                using(var self=Process.GetCurrentProcess())
                    if(parent.HasExited||parent.StartTime>self.StartTime){parent.Dispose();return null;}
                return parent;
            } catch(ArgumentException) {if(parent!=null)parent.Dispose();return null;}
            catch(InvalidOperationException) {if(parent!=null)parent.Dispose();return null;}
            catch(System.ComponentModel.Win32Exception) {if(parent!=null)parent.Dispose();return null;}
        }
        internal static int Run(string serial,string boot,string parentId) {return RunFor(serial,boot,parentId,null);}
        internal static int RunFor(string serial,string boot,string parentId,string reason) {
            int id;if(!Int32.TryParse(parentId,out id)||id<=0)return 2;
            Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            using(var parent=RetainParent(id)) {
            if(parent==null)return 2;
            if(!Known(reason))return 2;
            using(var dialog=new HelperInstallDialog(reason))
            using(var timer=new System.Windows.Forms.Timer {Interval=250}) {
                if(parent.HasExited)return 2;
                timer.Tick+=delegate {if(parent.HasExited){timer.Stop();dialog.DialogResult=DialogResult.Cancel;dialog.Close();}};
                dialog.Shown+=delegate {timer.Start();};
                bool accepted=dialog.ShowDialog()==DialogResult.OK;
                Console.WriteLine(new JavaScriptSerializer().Serialize(new {approved=accepted,serial=serial,boot=boot}));
                return accepted?0:2;
            }
            }
        }
    }
}
