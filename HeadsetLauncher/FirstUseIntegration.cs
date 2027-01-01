using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace PFDMHeadset {
    internal sealed partial class LauncherForm {
        FirstUseDialog firstUseDialog;
        bool firstUseWaiting;
        async void OpenFirstUse() {
            if(firstUseDialog!=null||firstUseWaiting)return;
            if(batteryBusy&&session==null&&settingsDialog==null&&pcDialog==null) {
                // The reading of the headset that runs by itself (up to 20 s with no headset connected) is not a session to
                // finish: the guide waits for it and opens.
                const string reading="Reading the headset first. The setup guide opens in a moment.";
                string before=detail.Text;detail.Text=reading;firstUseWaiting=true;
                try {while(batteryBusy&&!closing&&!IsDisposed)await Task.Delay(100);}finally {firstUseWaiting=false;}
                if(closing||IsDisposed||firstUseDialog!=null)return;
                if(detail.Text==reading)detail.Text=before;
            }
            if(session!=null||closing||batteryBusy||recenterBusy||pairBusy||settingsDialog!=null||pcDialog!=null||RecoveryBlocked) {
                detail.Text=new FirstUseModel(Path.Combine(appFolder,@"FirstUse\content.json")).Common("busy","en");return;
            }
            Process owned=null;string ownedRun=null;
            int savedConnection=connection.SelectedIndex;
            bool savedFlat=flatView.Checked,savedPanels=headsetScreenOff.Checked,savedSandbox=sandboxControl.Checked;
            Action restoreSelections=delegate {
                connection.SelectedIndex=savedConnection;flatView.Checked=savedFlat;stereoView.Checked=!savedFlat;
                headsetScreenOff.Checked=savedPanels;sandboxControl.Checked=savedSandbox;connectionDuringTest=null;
            };
            Action startTest=delegate {
                if(session!=null)throw new InvalidOperationException("Another session is already running.");
                connectionDuringTest=savedConnection;
                connection.SelectedIndex=1;flatView.Checked=true;headsetScreenOff.Checked=false;sandboxControl.Checked=false;
                StartMirroring();owned=session;ownedRun=mouseRun;
                if(owned==null) {
                    restoreSelections();
                    throw new InvalidOperationException(MissingVideoComponents(PortableRuntime.Root(appFolder)).IndexOf("av")>=0?
                        "The picture needs the video decoder, which is not on this PC yet. Connect this PC to the internet, open the mirror again and choose Yes to download it.":
                        "The Wi-Fi mirror did not start.");
                }
            };
            Func<string,bool> painted=delegate(string serial) {
                try {
                    if(owned==null||(session!=null&&!Object.ReferenceEquals(session,owned)))return false;
                    var status=ReadAndroidJson(Path.Combine(ownedRun,"status.json"));
                    string backend=FirstUseModel.Text(status,"session");
                    if(!Regex.IsMatch(backend,@"^standalone-[a-f0-9]{32}$"))return false;
                    return FirstUseEvidence.Painted(status,serial);
                }catch(IOException){return false;}catch(ArgumentException){return false;}catch(InvalidOperationException){return false;}
            };
            Func<Task<bool>> stopTest=async delegate {
                if(owned==null)return false;
                if(Object.ReferenceEquals(session,owned)) {
                    if(!RequestStop("setup guide Wi-Fi test"))return false;
                    while(Object.ReferenceEquals(session,owned))await Task.Delay(150);
                }
                // The normal lifetime finishes first. Read its exact run, never a process name or a different session.
                bool clean=false;
                try {clean=FirstUseModel.Flag(ReadAndroidJson(Path.Combine(ownedRun,"result.json")),"clean");}catch(IOException){}catch(ArgumentException){}
                if(!clean){commonRecoveryGate.Demand();if(!IsDisposed&&!Disposing)SetActive(session!=null);return false;}
                if(!IsDisposed&&!Disposing)restoreSelections();owned=null;return true;
            };
            using(var guide=new FirstUseDialog(appFolder,
                progress=>Task.Run(()=>RunPairing(Path.Combine(appFolder,@"StandaloneControl\wifi_pairing.py"),progress)),
                startTest,painted,stopTest,
                // The pairing-by-code window that already exists, over the guide; true when it paired.
                owner=>{using(var pairing=new WifiCodePairingDialog(appFolder))return pairing.ShowDialog(owner)==DialogResult.OK;},
                owner=>SteamLinkCheckDialog.Open(owner,appFolder,usbPreferred))) {
                firstUseDialog=guide;SyncPanelsOffGuard();Exception showFailure=null;
                try {guide.ShowDialog(this);}catch(Exception error){showFailure=error;}
                await FinishFirstUse(guide);
                SyncPanelsOffGuard();
                if(showFailure!=null)System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(showFailure).Throw();
            }
            // With the connection set up, show once what the Manager looks after while it stays open.
            if(!IsDisposed&&!testInput&&!FirstUseState.Needs(appFolder,testInput)&&!CompanionState.Seen(appFolder))OpenCompanion();
        }
        async Task FinishFirstUse(FirstUseDialog guide) {
            Task pending=guide.PendingOperation;
            bool waiting=pending!=null&&!pending.IsCompleted;
            try {
                if(!waiting)return;
                pairBusy=true;SetActive(session!=null);
                statusBadge.Text="CHECKING";status.Text="Finishing first-use checks…";
                detail.Text="The guide is closed. Waiting for its current operation to finish.";
                if(guide.LastOperation=="pair")StopPairWait();
                string failure=null;
                try {await pending;}catch(Exception error){failure=error.Message;}
                var reply=guide.LastOperationReply;
                if(failure==null)failure=guide.LastOperationFailure;
                bool success=failure==null&&FirstUseModel.Flag(reply,"success");
                AppendLogAt(Path.Combine(stateFolder,"first-use-pending.log"),new JavaScriptSerializer().Serialize(new {
                    operation=guide.LastOperation,success=success,reply=reply,error=failure}),!success);
                if(IsDisposed||Disposing)return;
                if(guide.LastOperation=="pair")SetPairFeedback(success?"ready":FirstUseModel.Text(reply,"reason"));
                statusBadge.Text=success?"READY":"CHECK REQUIRED";
                status.Text=success?"First-use operation finished.":"Setup did not finish. Press the \"Setup guide\" button to try again.";
                detail.Text=success?"The guide was closed. Connection setup was not marked complete.":
                    failure??FirstUseModel.Text(reply,"error");
            }finally {
                if(waiting)pairBusy=false;
                firstUseDialog=null;
                if(!IsDisposed&&!Disposing)SetActive(session!=null);
            }
        }
    }
}
