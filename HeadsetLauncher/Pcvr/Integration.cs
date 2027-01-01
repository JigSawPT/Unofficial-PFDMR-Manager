using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

namespace Pfdm.PcvrCandidate {
 internal static class Integration {
  internal const string WakeHelperSha256="FF33E7F9274723693B9FA4153BAEE07F80394099EA7FEAD3123EA45E0E26CEC7";
  [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)]
  private static extern bool TerminateProcess(IntPtr process,uint exitCode);
  internal static bool TerminateOwnedWake(IntPtr retainedOwnHandle) {
   if(retainedOwnHandle==IntPtr.Zero)throw new ArgumentException("Helper handle missing");
   return TerminateProcess(retainedOwnHandle,124);
  }
  internal static async Task WaitForWakeExit(Func<bool> finished,Func<double> elapsed,Func<Task> pause) {
   // Cancellation belongs to the GUI action, not to the helper's resource cleanup.
   // Once started, let the finite helper reach its own finally and produce JSON.
   while(!finished()){if(elapsed()>=13)throw new TimeoutException("Headset preparation exceeded 13 s; resource cleanup unknown");await pause();}
  }
  internal static string AssetRoot(string workspace) {
   return Path.Combine(Protocol.LocalPath(workspace),@".tools\pcvr-session-launcher-candidate\candidate-oem");
  }
  internal static string WakeHelper(string workspace) {
   return Path.Combine(Protocol.LocalPath(workspace),@"HeadsetLauncher\Pcvr\PrepareHeadset.ps1");
  }
  internal static bool SessionSucceeded(bool operationPassed,bool cleanupConfirmed,bool pcStarted,bool readyObserved) {
   return operationPassed&&cleanupConfirmed&&pcStarted&&readyObserved;
  }
  internal static string ExpectedSerial(string workspace) {
   // The authorized serial belongs to this installation's configuration (see Configure-Installation.ps1).
   string config=Path.Combine(Protocol.LocalPath(workspace),"local","config.json");
   Dictionary<string,object> values;
   if(!File.Exists(config))throw new InvalidOperationException("Headset setup is missing: no headset is set up on this PC yet. Press the \"Setup guide\" button in the Manager window to connect one.");
   try{values=new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(config));}
   catch(Exception error){throw new InvalidOperationException("Cannot read local/config.json. Correct the installation configuration.",error);}
   object schema,serial;
   if(values==null||!values.TryGetValue("SchemaVersion",out schema)||!(schema is int)||(int)schema!=1)throw new InvalidOperationException("local/config.json requires SchemaVersion 1.");
   if(!values.TryGetValue("HeadsetSerial",out serial)||!(serial is string)||!System.Text.RegularExpressions.Regex.IsMatch((string)serial,@"\A[A-Za-z0-9._-]{1,80}\z"))
    throw new InvalidOperationException("HeadsetSerial must be the authorized headset serial, without spaces or an endpoint.");
   return (string)serial;
  }
  internal static FinalStatus EvaluateWake(int exitCode,Dictionary<string,object> reply,string expectedSerial) {
   bool cleanup=reply!=null&&Protocol.True(reply,"CleanupConfirmed");
   bool passed=exitCode==0&&WakeSucceeded(reply,expectedSerial);
   object message;string text=reply!=null&&reply.TryGetValue("Message",out message)?Convert.ToString(message,CultureInfo.InvariantCulture):"Preparation reply missing";
   return new FinalStatus{Passed=passed,CleanupConfirmed=cleanup,Clean=passed&&cleanup,Message=text};
  }
  internal static bool WakeSucceeded(Dictionary<string,object> reply,string expectedSerial) {
   object serial,firmware,after,boot;
   return !String.IsNullOrEmpty(expectedSerial) && reply!=null && Protocol.True(reply,"CleanupConfirmed") && Protocol.True(reply,"Success") && reply.TryGetValue("Serial",out serial) && serial is string && (string)serial==expectedSerial &&
    reply.TryGetValue("Firmware",out firmware) && firmware is string && System.Text.RegularExpressions.Regex.IsMatch((string)firmware,@"\A[A-Za-z0-9._-]{1,80}\z") &&
    reply.TryGetValue("BootCount",out boot) && boot is string && System.Text.RegularExpressions.Regex.IsMatch((string)boot,@"\A[0-9]+\z") &&
    reply.TryGetValue("After",out after) && after is string && (string)after=="On";
  }
 }
}
