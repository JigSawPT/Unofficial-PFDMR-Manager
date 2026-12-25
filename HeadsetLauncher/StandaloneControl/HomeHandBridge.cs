using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.XR.Interaction.Toolkit.UI;

namespace Pdfm.Pointer.Ead06388 {
 // Packaged only in our temporary widget. The generated cursor adapter adds
 // this Boot call and measures its cleanup window while Home's UI is active.
 public static class HomeHandBridge {
  static bool identityLogged;
  static string DeviceSerial() {
   string value=HomeTcpEcho.Serial;
   if(!identityLogged) {OwnLog.Write("PFDM_HOME_HAND DEVICE_IDENTITY_READ");identityLogged=true;}
   return value;
  }
  public const string Config="/sdcard/Download/pfdm-home-input-mode.txt";
  static string bridgeLibrary;
  static object bridgeLoader,bridgeInstance;
  static bool IsValidLibraryPath(string path) {
   if(String.IsNullOrEmpty(path)||path.Contains("..")||path.Contains("\\"))return false;
   return System.Text.RegularExpressions.Regex.IsMatch(path,@"^/data/app/[A-Za-z0-9_~=+-]+/pt\.pfdm\.standaloneinput-[A-Za-z0-9_~=+-]+/lib/arm64/libpfdm_standalone\.so$");
  }
  static object CallJava(object target,string name,Type result,params object[] args) {
   foreach(MethodInfo method in target.GetType().GetMethods())
    if(method.Name=="Call"&&method.IsGenericMethodDefinition&&method.GetParameters().Length==2&&
       method.GetParameters()[0].ParameterType==typeof(string)&&method.GetParameters()[1].ParameterType==typeof(object[]))
     return method.MakeGenericMethod(result).Invoke(target,new object[]{name,args});
   throw new MissingMethodException("Unity AndroidJavaObject.Call");
  }
  static object JavaStatic(object target,string name,Type result) {
   foreach(MethodInfo method in target.GetType().GetMethods())
    if(method.Name=="GetStatic"&&method.IsGenericMethodDefinition&&method.GetParameters().Length==1&&
       method.GetParameters()[0].ParameterType==typeof(string))
     return method.MakeGenericMethod(result).Invoke(target,new object[]{name});
   throw new MissingMethodException("Unity AndroidJavaObject.GetStatic");
  }
  static void DisposeJava(object value) {
   IDisposable disposable=value as IDisposable;if(disposable!=null)disposable.Dispose();
  }
  static object[] CreateJavaBridge(string library) {
   if(!IsValidLibraryPath(library))throw new IOException("Home mode library path");
   Type cls=Type.GetType("UnityEngine.AndroidJavaClass, UnityEngine.AndroidJNIModule",true);
   Type obj=Type.GetType("UnityEngine.AndroidJavaObject, UnityEngine.AndroidJNIModule",true);
   const string suffix="/lib/arm64/libpfdm_standalone.so";
   // Prepare validated this exact own-package native path before entering here.
   string apk=library.Substring(0,library.Length-suffix.Length)+"/base.apk";
   object player=null,activity=null,parent=null,cache=null,javaClass=null,loader=null,instance=null;
   try {
    player=Activator.CreateInstance(cls,new object[]{"com.unity3d.player.UnityPlayer"});
    activity=JavaStatic(player,"currentActivity",obj);
    parent=CallJava(activity,"getClassLoader",obj);
    cache=CallJava(activity,"getCodeCacheDir",obj);
    string cachePath=(string)CallJava(cache,"getAbsolutePath",typeof(string));
    loader=Activator.CreateInstance(obj,new object[]{"dalvik.system.DexClassLoader",
       new object[]{apk,cachePath,library.Substring(0,library.LastIndexOf('/')),parent}});
    javaClass=CallJava(loader,"loadClass",obj,"pt.pfdm.standaloneinput.HomeBridge");
    instance=CallJava(javaClass,"newInstance",obj);
    object[] result={loader,instance};loader=instance=null;return result;
   } finally {
    DisposeJava(instance);DisposeJava(loader);DisposeJava(javaClass);
    DisposeJava(cache);DisposeJava(parent);DisposeJava(activity);DisposeJava(player);
   }
  }
  static void StartNativeBridge(string library,string selected) {
   if(bridgeInstance==null||bridgeLibrary!=library) {
    object[] created=CreateJavaBridge(library);
    DisposeJava(bridgeInstance);DisposeJava(bridgeLoader);
    bridgeLoader=created[0];bridgeInstance=created[1];bridgeLibrary=library;
   }
   // The own DEX retains its one System.load binding and calls the JNI export
   // on every activation, including after its previous worker restored/exited.
   if((int)CallJava(bridgeInstance,"enable",typeof(int),library,selected=="hand"?1:0)!=0)
    throw new IOException("Own Home native bridge activation failed");
   OwnLog.Write("PFDM_HOME_HAND JAVA_ENABLE mode="+selected);
  }
  static string mode;
  static GameObject ownedRoot;
  static HomeModePoll supervisor;
  static string focus;
  static string textToken;
  static long textSequence;
  // Optional held CPU level (mode file field 7). The pair read before our
  // first request is restored once with Home's own paired SDK call.
  static int perfRequested=-1;
  static bool perfHeld;
  static int perfCpu,perfGpu;
  static object perfPlugin;
  static MethodInfo perfRestore;
  static string[] ReadBoundedConfig() {
   using(var input=new FileStream(Config,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)) {
    if(input.Length<1||input.Length>1024)throw new IOException("Home mode configuration size");
    using(var reader=new StreamReader(input))return reader.ReadToEnd().Trim().Split('|');
   }
  }
  public static void PollText() {
   string[] context=ReadBoundedConfig();
   if((context.Length!=6&&context.Length!=7)||context[0]!=DeviceSerial()||context[1]!="D3_4.7.0.190"||context[4]!="cursor")return;
   string token=context[3];
   if(!Regex.IsMatch(token,"^[0-9a-f]{32}$"))return;
   if(textToken!=token){textToken=token;textSequence=0;}
   string path="/sdcard/Download/pfdm-home-text-"+token;
   if(!File.Exists(path+".cmd"))return;
   if(new FileInfo(path+".cmd").Length>16384){File.Delete(path+".cmd");return;}
   string[] lines=File.ReadAllLines(path+".cmd");
   File.Delete(path+".cmd");
   if(lines.Length<2||lines.Length>17)return;
   string[] header=lines[0].Split('|');long sequence;
   if(header.Length!=3||header[0]!="PFDM_HOME_TEXT1"||header[1]!=token||!long.TryParse(header[2],out sequence)||sequence<=textSequence)return;
   textSequence=sequence;string result="ERROR";
   try {
    Type type=Type.GetType("YVR.UIKit.UITextField, YVR.UIKit.Runtime",true);
    UnityEngine.Object selected=null;
    foreach(UnityEngine.Object item in UnityEngine.Object.FindObjectsOfType(type,false)) {
     Behaviour field=item as Behaviour;
     FieldInfo focused=type.GetField("m_IsFocused",BindingFlags.Instance|BindingFlags.NonPublic);
     if(field!=null&&field.isActiveAndEnabled&&focused!=null&&(bool)focused.GetValue(item)) {
      if(selected!=null)throw new IOException("Ambiguous Home text focus");selected=item;
     }
    }
    if(selected==null)result="NO_FOCUS";
    else {
     MethodInfo input=type.GetMethod("InputText",new Type[]{typeof(string)});
     MethodInfo key=type.GetMethod("InputKeyCode");
     object[] values=new object[lines.Length-1];bool[] keys=new bool[values.Length];
     for(int i=1;i<lines.Length;i++) {
      string[] op=lines[i].Split('|');if(op.Length!=2)throw new IOException("Invalid Home text operation");
      if(op[0]=="text") {
       string text=System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(op[1]));
       if(text.Length>256)throw new IOException("Invalid Home text");
       foreach(char character in text)if(char.IsControl(character))throw new IOException("Invalid Home text");
       values[i-1]=text;
      } else if(op[0]=="key") {
       int code;if(!int.TryParse(op[1],out code)||(code!=8&&code!=9&&code!=13&&code!=127))throw new IOException("Invalid Home editing key");
       keys[i-1]=true;values[i-1]=Enum.ToObject(key.GetParameters()[0].ParameterType,code);
      } else throw new IOException("Unknown Home text operation");
     }
     for(int i=0;i<values.Length;i++)(keys[i]?key:input).Invoke(selected,new object[]{values[i]});
     result="APPLIED";
    }
   } catch(Exception) {result="ERROR";}
   string ack=String.Concat("PFDM_HOME_TEXT_ACK1|",token);
   ack=String.Concat(ack,"|");ack=String.Concat(ack,sequence.ToString());
   ack=String.Concat(ack,"|");ack=String.Concat(ack,result);
   ack=String.Concat(ack,"|");ack=String.Concat(ack,Time.frameCount.ToString());
   File.WriteAllText(path+".ack",String.Concat(ack,"\n"));
  }
  public static bool Prepare(GameObject root) {
   if(root!=null) {
    if(root.name!="PdfmPointerBootstrap_ead063888d4d4573a211f11de849b289"&&root.name!="PdfmPointerBootstrap_ead063888d4d4573a211f11de849b289(Clone)")
     throw new IOException("Own widget root required");
    ownedRoot=root;
    if(supervisor==null)supervisor=(HomeModePoll)new GameObject("PfdmHomeInputMode").AddComponent(typeof(HomeModePoll));
   }
   string[] f=ReadBoundedConfig();
   if((f.Length!=6&&f.Length!=7)||f[0]!=DeviceSerial()||f[1]!="D3_4.7.0.190"||
      !Regex.IsMatch(f[2],"^[0-9]+$")||!Regex.IsMatch(f[3],"^[0-9a-f]{32}$")||
      (f[4]!="hand"&&f[4]!="cursor"&&f[4]!="idle")||
      !IsValidLibraryPath(f[5])||
      (f.Length==7&&f[6]!="?"&&!Regex.IsMatch(f[6],"^i([0-9]|max)$")&&!Regex.IsMatch(f[6],"^[0-4](g[0-5])?(@(691200|960000|1094400|1228800|1382400|1516800|1651200|1920000|2054400|2208000|2361600))?(~[0-9]{8,10})?(\\*([5-9][0-9]|100))?!?$")))
    throw new IOException("Home mode configuration context");
   HomeTcpEcho.ActualHomePid();
   if(root!=null)StartNativeBridge(f[5],f[4]);
   bool cursor=f[4]=="cursor";
   if(mode!=f[4]) {
    mode=f[4];OwnLog.Write("PFDM_HOME_HAND MODE "+mode+" session="+f[3]);
   }
   if(f.Length==7&&f[6]=="?")ReadState(f[3]);
   else if(f.Length==7&&f[6].Length>1&&f[6][0]=='i')SetImmersion(f[6].Substring(1),f[3]);
   else if(f.Length==7) {
    // level [g gpuLevel] [@ cpuMaximumKHz] [~ gpuMaximumHz] [* renderScalePercent]
    // A trailing "!" leaves the profile applied when the session ends: the headset is then used normally with it.
    string spec=f[6];int at=1,gpuLevel=-1,cap=-1,render=-1;long gpuCap=-1;
    perfKeep=spec.EndsWith("!");
    if(perfKeep)spec=spec.Substring(0,spec.Length-1);
    int star=spec.IndexOf('*');
    if(star>=0) {render=Int32.Parse(spec.Substring(star+1));spec=spec.Substring(0,star);}
    if(at<spec.Length&&spec[at]=='g') {gpuLevel=spec[at+1]-'0';at+=2;}
    if(at<spec.Length&&spec[at]=='@') {
     int end=spec.IndexOf('~',at);if(end<0)end=spec.Length;
     cap=Int32.Parse(spec.Substring(at+1,end-at-1));at=end;
    }
    if(at<spec.Length&&spec[at]=='~')gpuCap=Int64.Parse(spec.Substring(at+1));
    HoldCpuLevel(spec[0]-'0',gpuLevel,f[3]);
    if(cap>=0)HoldCpuCap(cap,f[3]);else RestoreCpuCap("cap_cleared");
    if(gpuCap>=0)HoldGpuCap(gpuCap,f[3]);else RestoreGpuCap("gpu_cap_cleared");
    if(render>=0)HoldRenderScale(render,f[3]);else RestoreRenderScale("render_cleared");
   }
   else RestorePerformance("cleared");
   return cursor;
  }
  static void HoldCpuLevel(int level,int gpuLevel,string session) {
   int wanted=level*10+gpuLevel+1;
   if(wanted==perfRequested)return;
   // One request per new value: a failed request is logged, never repeated.
   perfRequested=wanted;
   try {
    Type manager=Type.GetType("YVR.Core.YVRPerformanceManager, YVR.Core.Runtime",true);
    PropertyInfo cpu=manager.GetProperty("cpuLevel",BindingFlags.Public|BindingFlags.Static);
    PropertyInfo gpu=manager.GetProperty("gpuLevel",BindingFlags.Public|BindingFlags.Static);
    if(cpu==null||gpu==null||!cpu.CanWrite)throw new MissingMemberException("YVRPerformanceManager levels");
    if(!perfHeld) {
     Type pluginType=Type.GetType("YVR.Core.YVRPlugin, YVR.Core.Runtime",true);
     PropertyInfo instance=pluginType.GetProperty("Instance",BindingFlags.Public|BindingFlags.Static);
     MethodInfo restore=pluginType.GetMethod("SetPerformanceLevel",BindingFlags.Public|BindingFlags.Instance,null,new Type[]{typeof(int),typeof(int)},null);
     object plugin=instance==null?null:instance.GetValue(null,null);
     if(plugin==null||restore==null)throw new MissingMemberException("YVRPlugin.SetPerformanceLevel");
     perfCpu=(int)cpu.GetValue(null,null);perfGpu=(int)gpu.GetValue(null,null);
     perfPlugin=plugin;perfRestore=restore;
     OwnLog.Write("PFDM_HOME_PERF BASELINE cpu="+perfCpu.ToString()+" gpu="+perfGpu.ToString()+" session="+session);
     // Held before dispatch: even a throwing request reaches one restore.
     perfHeld=true;
     GpuProbe();
     RenderProbe();
    }
    OwnLog.Write("PFDM_HOME_PERF APPLY cpu="+level.ToString()+" session="+session);
    cpu.SetValue(null,level,null);
    if(gpuLevel>=0) {
     if(!gpu.CanWrite)throw new MissingMemberException("YVRPerformanceManager.gpuLevel is read-only");
     OwnLog.Write("PFDM_HOME_PERF APPLY gpu="+gpuLevel.ToString()+" session="+session);
     gpu.SetValue(null,gpuLevel,null);
    }
    GpuState("before_level");
    OwnLog.Write("PFDM_HOME_PERF APPLIED cpu="+((int)cpu.GetValue(null,null)).ToString()+" gpu="+((int)gpu.GetValue(null,null)).ToString());
    GpuState("after_level");
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF ERROR "+(e.InnerException??e).Message);}
  }
  // Home runs as the system user, which owns scaling_max_freq.
  // One write per new value; the two original maximums are read first and written back exactly once.
  static readonly string[] CapPaths={"/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq","/sys/devices/system/cpu/cpufreq/policy2/scaling_max_freq"};
  static string[] capOriginal;
  static int capRequested=-1;
  static string CapRead() {
   string text="";
   foreach(string path in CapPaths)text+=(text.Length>0?",":"")+File.ReadAllText(path).Trim();
   return text;
  }
  static void HoldCpuCap(int khz,string session) {
   if(khz==capRequested)return;
   capRequested=khz;
   try {
    if(capOriginal==null) {
     string[] original=new string[CapPaths.Length];
     for(int i=0;i<CapPaths.Length;i++) {
      original[i]=File.ReadAllText(CapPaths[i]).Trim();
      if(!Regex.IsMatch(original[i],"^[0-9]{6,7}$"))throw new IOException("CPU maximum unreadable");
     }
     OwnLog.Write("PFDM_HOME_PERF CAP_BASELINE max="+String.Join(",",original)+" session="+session);
     // Held before the first write: even a failing write reaches one restore.
     capOriginal=original;
    }
    OwnLog.Write("PFDM_HOME_PERF CAP_APPLY max="+khz.ToString()+" session="+session);
    foreach(string path in CapPaths)File.WriteAllText(path,khz.ToString());
    OwnLog.Write("PFDM_HOME_PERF CAP_APPLIED max="+CapRead());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF CAP_ERROR "+e.GetType().Name+" "+e.Message);}
  }
  // What the GPU files show and allow from inside Home; read-only, logged once per Home process.
  const string GpuRoot="/sys/class/kgsl/kgsl-3d0/";
  static bool gpuProbed;
  static void GpuProbe() {
   if(gpuProbed)return;
   gpuProbed=true;
   foreach(string name in new string[]{"gpuclk","max_gpuclk","min_pwrlevel","max_pwrlevel","thermal_pwrlevel","num_pwrlevels","default_pwrlevel",
     "gpu_available_frequencies","gpu_busy_percentage","devfreq/cur_freq","devfreq/min_freq","devfreq/max_freq","devfreq/governor","devfreq/available_frequencies"}) {
    string value,write;
    try {value=File.ReadAllText(GpuRoot+name).Trim().Replace("\n"," ");if(value.Length>150)value=value.Substring(0,150);}
    catch(Exception e) {value="!"+e.GetType().Name;}
    // Opening for writing sends nothing to the file; it only shows whether a write would be allowed.
    try {using(new FileStream(GpuRoot+name,FileMode.Open,FileAccess.Write,FileShare.ReadWrite)) {} write="writable";}
    catch(Exception) {write="not-writable";}
    OwnLog.Write("PFDM_HOME_PERF GPU_PROBE "+name+"="+value+" "+write);
   }
  }
  static void GpuState(string when) {
   string text="";
   foreach(string name in new string[]{"devfreq/min_freq","devfreq/max_freq","devfreq/cur_freq","gpu_busy_percentage"}) {
    string value;
    try {value=File.ReadAllText(GpuRoot+name).Trim();} catch(Exception e) {value="!"+e.GetType().Name;}
    text+=" "+name.Replace("devfreq/","")+"="+value.Replace(" ","");
   }
   OwnLog.Write("PFDM_HOME_PERF GPU_STATE "+when+text);
  }
  // The real GPU clock during a session. Home runs as the system user and may read devfreq; the
  // shell may not. Two samples a second; the last eight stay in a small per-session file that the
  // PC telemetry reads and removes with the session's other receipts.
  static float nextGpuSample;
  static string gpuToken;
  static bool gpuSampleFailed;
  static readonly System.Collections.Generic.List<string> gpuSamples=new System.Collections.Generic.List<string>();
  static string GpuValue(string name) {
   try {return File.ReadAllText(GpuRoot+name).Trim().Replace(" ","").Replace("%","");}
   catch(Exception e) {return "!"+e.GetType().Name;}
  }
  public static void SampleGpu() {
   float now=Time.realtimeSinceStartup;
   if(now<nextGpuSample)return;
   // Home polls every 0.2 s: keep a 0.5 s grid on average instead of drifting to 0.6 s.
   nextGpuSample=Math.Max(nextGpuSample+.5f,now+.25f);
   try {
    string[] f=ReadBoundedConfig();
    if((f.Length!=6&&f.Length!=7)||f[0]!=DeviceSerial()||f[1]!="D3_4.7.0.190"||!Regex.IsMatch(f[3],"^[0-9a-f]{32}$"))return;
    if(gpuToken!=f[3]) {gpuToken=f[3];gpuSamples.Clear();}
    long ms=(long)(Time.realtimeSinceStartup*1000f);
    gpuSamples.Add(ms.ToString()+","+GpuValue("devfreq/cur_freq")+","+GpuValue("gpu_busy_percentage"));
    if(gpuSamples.Count>8)gpuSamples.RemoveAt(0);
    File.WriteAllText("/sdcard/Download/pfdm-home-gpu-"+f[3]+".txt","PFDM_HOME_GPU1|"+f[3]+"|"+String.Join(";",gpuSamples.ToArray())+"|end"+"\n");
   } catch(Exception e) {
    if(!gpuSampleFailed) {gpuSampleFailed=true;OwnLog.Write("PFDM_HOME_PERF GPU_SAMPLE_ERROR "+e.GetType().Name+" "+e.Message);}
   }
  }
  const string GpuCapPath=GpuRoot+"devfreq/max_freq";
  static string gpuCapOriginal;
  static long gpuCapRequested=-1;
  static void HoldGpuCap(long hz,string session) {
   if(hz==gpuCapRequested)return;
   gpuCapRequested=hz;
   try {
    if(gpuCapOriginal==null) {
     string original=File.ReadAllText(GpuCapPath).Trim();
     if(!Regex.IsMatch(original,"^[0-9]{8,10}$"))throw new IOException("GPU maximum unreadable");
     OwnLog.Write("PFDM_HOME_PERF GPU_CAP_BASELINE max="+original+" session="+session);
     gpuCapOriginal=original;
    }
    OwnLog.Write("PFDM_HOME_PERF GPU_CAP_APPLY max="+hz.ToString()+" session="+session);
    File.WriteAllText(GpuCapPath,hz.ToString());
    OwnLog.Write("PFDM_HOME_PERF GPU_CAP_APPLIED max="+File.ReadAllText(GpuCapPath).Trim());
    GpuState("after_cap");
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF GPU_CAP_ERROR "+e.GetType().Name+" "+e.Message);}
  }
  static void RestoreGpuCap(string reason) {
   gpuCapRequested=-1;
   if(gpuCapOriginal==null)return;
   string original=gpuCapOriginal;gpuCapOriginal=null;
   OwnLog.Write("PFDM_HOME_PERF GPU_CAP_RESTORE max="+original+" reason="+reason);
   try {
    File.WriteAllText(GpuCapPath,original);
    OwnLog.Write("PFDM_HOME_PERF GPU_CAP_RESTORED max="+File.ReadAllText(GpuCapPath).Trim());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF GPU_CAP_ERROR "+e.GetType().Name+" "+e.Message);}
  }
  static void RestoreCpuCap(string reason) {
   capRequested=-1;
   if(capOriginal==null)return;
   string[] original=capOriginal;capOriginal=null;
   OwnLog.Write("PFDM_HOME_PERF CAP_RESTORE max="+String.Join(",",original)+" reason="+reason);
   try {
    for(int i=0;i<CapPaths.Length;i++)File.WriteAllText(CapPaths[i],original[i]);
    OwnLog.Write("PFDM_HOME_PERF CAP_RESTORED max="+CapRead());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF CAP_ERROR "+e.GetType().Name+" "+e.Message);}
  }
  // A read request ("?" as the 7th field): the GPU limits and Home's eye picture; nothing is applied. Said again every two
  // seconds, six times at most: right after Home starts, the headset's log loses lines, and one lost line was a minute's wait.
  static string readSession;
  static int readCount;
  static float readNext;
  static void ReadState(string session) {
   if(readSession!=session) {readSession=session;readCount=0;readNext=0f;}
   if(readCount>=6||Time.realtimeSinceStartup<readNext)return;
   readCount++;readNext=Time.realtimeSinceStartup+2f;
   string text="";
   foreach(string name in new string[]{"devfreq/max_freq","devfreq/min_freq","devfreq/cur_freq"}) {
    string value;
    try {value=File.ReadAllText(GpuRoot+name).Trim();} catch(Exception e) {value="!"+e.GetType().Name;}
    text+=" gpu_"+name.Replace("devfreq/","").Replace("_freq","")+"="+value.Replace(" ","");
   }
   string scale;
   scale=PipelineText();
   OwnLog.Write("PFDM_HOME_PERF READ"+text+" scale="+scale+" eye="+EyeSize()+" session="+session+" full="+(renderFull>0f?Scale(renderFull):scale));
  }
  // Immersion Adjustment set the way the headset's own control does: Home's EnvironmentSystem
  // SetImmersiveLevel(level, onLevelSwitched, immediately, isForce), reached through the immersion presenter in the
  // scene. No Home restart. "max" means Home's own maximum. Logged once per session:
  //   PFDM_HOME_IMMERSION SET before=<n> target=<n> max=<n> after=<n> session=<s>   or   PFDM_HOME_IMMERSION ERROR <why>
  // Only two-part string joins and no Convert/Assembly.GetType: Home's interpreter lacks them.
  static string immersionSession;
  static void Log2(string a,string b) {OwnLog.Write(a+b);}
  static string Str(object value) {return value==null?"null":value.ToString();}
  static void SetImmersion(string target,string session) {
   if(immersionSession==session)return;
   immersionSession=session;
   try {
    Type presenter=null,model=null;
    foreach(Assembly assembly in AppDomain.CurrentDomain.GetAssemblies()) {
     Type[] types;
     try {types=assembly.GetTypes();} catch(ReflectionTypeLoadException e) {types=e.Types;} catch(Exception) {continue;}
     foreach(Type candidate in types) {
      if(candidate==null)continue;
      string name=candidate.FullName;
      if(name=="YVR.SpatialHome.Environment.EnvironmentImmersionInterpolatorPresenter")presenter=candidate;
      else if(name=="YVR.SpatialHome.Environment.EnvironmentRModel")model=candidate;
     }
    }
    if(presenter==null||model==null)throw new InvalidOperationException("Home immersion types not found");
    UnityEngine.Object[] found=UnityEngine.Object.FindObjectsOfType(presenter,true);
    if(found.Length==0)throw new InvalidOperationException("Home immersion presenter not in the scene");
    BindingFlags any=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance;
    object system=presenter.GetProperty("system",any).GetValue(found[0],null);
    object rModel=presenter.GetProperty("rModel",any).GetValue(found[0],null);
    PropertyInfo levelProperty=model.GetProperty("immersiveLevel",any);
    int before=(int)levelProperty.GetValue(rModel,null);
    int max=(int)model.GetProperty("immersiveMaxLevel",any).GetValue(rModel,null);
    int level=target=="max"?max:Int32.Parse(target);
    if(level<0||level>max)throw new InvalidOperationException("Immersion level out of range");
    MethodInfo set=null,record=null;
    foreach(MethodInfo m in system.GetType().GetMethods(any)) {
     if(m.Name=="SetImmersiveLevel"&&m.GetParameters().Length==4)set=m;
     else if(m.Name=="RecordImmersionLevel"&&m.GetParameters().Length==0)record=m;
    }
    if(set==null)throw new InvalidOperationException("SetImmersiveLevel not found");
    // Forced, and then recorded: while our widget is open Home holds a recorded level and puts it back.
    set.Invoke(system,new object[]{level,null,true,true});
    if(record!=null)record.Invoke(system,null);
    string line="PFDM_HOME_IMMERSION SET before="+before.ToString();
    line=line+" target=";line=line+level.ToString();
    line=line+" max=";line=line+max.ToString();
    line=line+" after=";line=line+Str(levelProperty.GetValue(rModel,null));
    line=line+" session=";line=line+session;
    OwnLog.Write(line);
   } catch(Exception e) {Log2("PFDM_HOME_IMMERSION ERROR ",(e.InnerException??e).Message);}
  }
  // What Home's Unity side shows about the render resolution: three values, logged once per Home process.
  // An earlier version also listed about ninety SDK members in the same frame; the headset log
  // then dropped the confirmation lines that followed, so the listing was removed.
  const string XrSettings="UnityEngine.XR.XRSettings, UnityEngine.VRModule";
  static bool renderProbed;
  static string Failure(Exception e) {return "!"+(e.InnerException??e).GetType().Name;}
  static void RenderProbe() {
   if(renderProbed)return;
   renderProbed=true;
   string text="";
   foreach(string name in new string[]{"eyeTextureResolutionScale","eyeTextureWidth","eyeTextureHeight"}) {
    string value;
    try {
     object read=Type.GetType(XrSettings,true).GetProperty(name).GetValue(null,null);
     value=read is float?((float)read).ToString("0.####",CultureInfo.InvariantCulture):read.ToString();
    } catch(Exception e) {value=Failure(e);}
    text+=" "+name+"="+value;
   }
   OwnLog.Write("PFDM_HOME_PERF RENDER_PROBE"+text);
  }
  // The scale Home draws at, held like the other values.
  // The value read before our first write is written back exactly once.
  static float renderOriginal;
  static bool renderHeld;
  static int renderRequested=-1;
  // Home draws at the render scale of its graphics pipeline, which writes the XR value again in every picture (seen on the
  // headset: a size written there was gone a fifth of a second later). So the size is held where Home itself keeps it.
  static object pipelineAsset;
  static PropertyInfo PipelineScale() {
   Type pipeline=Type.GetType("UnityEngine.Rendering.Universal.UniversalRenderPipeline, Unity.RenderPipelines.Universal.Runtime",true);
   PropertyInfo current=pipeline.GetProperty("asset",BindingFlags.Public|BindingFlags.Static);
   pipelineAsset=current==null?null:current.GetValue(null,null);
   if(pipelineAsset==null)throw new MissingMemberException("UniversalRenderPipeline.asset");
   PropertyInfo scale=pipelineAsset.GetType().GetProperty("renderScale",BindingFlags.Public|BindingFlags.Instance);
   if(scale==null||!scale.CanRead||!scale.CanWrite)throw new MissingMemberException("UniversalRenderPipelineAsset.renderScale");
   return scale;
  }
  static string PipelineText() {
   try {return Scale((float)PipelineScale().GetValue(pipelineAsset,null));} catch(Exception e) {return Failure(e);}
  }
  static string Scale(float value) {return value.ToString("0.###",CultureInfo.InvariantCulture);}
  static string EyeSize() {
   try {
    Type xr=Type.GetType(XrSettings,true);
    return xr.GetProperty("eyeTextureWidth",BindingFlags.Public|BindingFlags.Static).GetValue(null,null).ToString()+"x"+
           xr.GetProperty("eyeTextureHeight",BindingFlags.Public|BindingFlags.Static).GetValue(null,null).ToString();
   } catch(Exception e) {return Failure(e);}
  }
  // Home's own scale before the first size of this Home process (1.333 in 4K, 1 in Reduced): 100 % is this, not 1.
  static float renderFull;
  static string renderEyeBefore;
  static int renderChecks;
  static float renderCheckAt;
  static void HoldRenderScale(int percent,string session) {
   if(percent==renderRequested) {
    // The picture follows some frames later. Reported when its size changed, or after three seconds; and twice more, two
    // seconds apart, as the headset's log can lose a line.
    if(renderChecks>0&&(Time.realtimeSinceStartup>=renderCheckAt||(renderChecks==3&&EyeSize()!=renderEyeBefore))) {
     renderChecks--;renderCheckAt=Time.realtimeSinceStartup+2f;
     OwnLog.Write("PFDM_HOME_PERF RENDER_STATE scale="+PipelineText()+" eye="+EyeSize());
    }
    return;
   }
   renderRequested=percent;
   try {
    PropertyInfo scale=PipelineScale();
    if(!renderHeld) {
     renderOriginal=(float)scale.GetValue(pipelineAsset,null);
     if(renderFull<=0f)renderFull=renderOriginal;
     OwnLog.Write("PFDM_HOME_PERF RENDER_BASELINE scale="+Scale(renderOriginal)+" eye="+EyeSize()+" session="+session+" full="+Scale(renderFull));
     // Held before the write: even a failing write reaches one restore.
     renderHeld=true;
    }
    float wanted=renderFull*percent/100f;
    renderEyeBefore=EyeSize();renderCheckAt=Time.realtimeSinceStartup+3f;
    OwnLog.Write("PFDM_HOME_PERF RENDER_APPLY scale="+Scale(wanted)+" session="+session);
    scale.SetValue(pipelineAsset,wanted,null);
    renderChecks=3;
    OwnLog.Write("PFDM_HOME_PERF RENDER_APPLIED scale="+Scale((float)scale.GetValue(pipelineAsset,null))+" eye="+EyeSize());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF RENDER_ERROR "+(e.InnerException??e).GetType().Name+" "+(e.InnerException??e).Message);}
  }
  static void RestoreRenderScale(string reason) {
   renderRequested=-1;renderChecks=0;
   if(!renderHeld)return;
   renderHeld=false;
   float original=renderOriginal;
   OwnLog.Write("PFDM_HOME_PERF RENDER_RESTORE scale="+Scale(original)+" reason="+reason);
   try {
    PropertyInfo scale=PipelineScale();
    scale.SetValue(pipelineAsset,original,null);
    OwnLog.Write("PFDM_HOME_PERF RENDER_RESTORED scale="+Scale((float)scale.GetValue(pipelineAsset,null))+" eye="+EyeSize());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF RENDER_ERROR "+(e.InnerException??e).GetType().Name+" "+(e.InnerException??e).Message);}
  }
  static bool perfKeep;
  public static void RestorePerformance(string reason) {
   if(perfKeep) {
    // Leave everything as applied; forget the remembered originals so nothing is written back later.
    perfKeep=false;
    if(perfHeld||capOriginal!=null||gpuCapOriginal!=null||renderHeld)OwnLog.Write("PFDM_HOME_PERF KEPT reason="+reason);
    perfRequested=-1;perfHeld=false;perfPlugin=null;perfRestore=null;
    capRequested=-1;capOriginal=null;gpuCapRequested=-1;gpuCapOriginal=null;
    renderRequested=-1;renderHeld=false;renderChecks=0;
    return;
   }
   RestoreCpuCap(reason);
   RestoreGpuCap(reason);
   RestoreRenderScale(reason);
   perfRequested=-1;
   if(!perfHeld)return;
   perfHeld=false;
   object plugin=perfPlugin;MethodInfo restore=perfRestore;perfPlugin=null;perfRestore=null;
   OwnLog.Write("PFDM_HOME_PERF RESTORE cpu="+perfCpu.ToString()+" gpu="+perfGpu.ToString()+" reason="+reason);
   try {
    restore.Invoke(plugin,new object[]{perfCpu,perfGpu});
    OwnLog.Write("PFDM_HOME_PERF RESTORED cpu="+perfCpu.ToString()+" gpu="+perfGpu.ToString());
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_PERF ERROR "+(e.InnerException??e).Message);}
  }
  public static void Poll() {
   string previous=mode;
   if(Prepare(null)&&previous!=mode&&ownedRoot!=null)PassiveBootstrapV2.Boot(ownedRoot);
  }
  public static void Retire() {
   // Home retains the prefab after REMOVE_WIDGET. In a hand-only session no
   // cursor carrier exists to deactivate it. A later OPEN_WIDGET needs an
   // OnEnable edge to boot this same resident assembly with its new token.
   RestorePerformance("retire");
   if(ownedRoot!=null&&ownedRoot.activeSelf)ownedRoot.SetActive(false);
   ownedRoot=null;supervisor=null;mode=null;
  }
  // Read the XR nodes exposed to this Home widget through Unity's public API.
  // A connected controller can still have no tracked pose.
  static System.Collections.IList xrNodes;
  static MethodInfo getXRNodes, getXRPosition, getXRRotation;
  static PropertyInfo xrNodeType, xrTracked;
  static string lastXRHands;
  static float nextXRSample;
  static bool xrReaderUnavailable;
  static void SampleXRHands() {
   if(xrReaderUnavailable || Time.realtimeSinceStartup < nextXRSample)return;
   nextXRSample=Time.realtimeSinceStartup+1f;
   try {
    if(xrNodes==null) {
     Type node=Type.GetType("UnityEngine.XR.XRNodeState, UnityEngine.XRModule",true);
     Type tracking=Type.GetType("UnityEngine.XR.InputTracking, UnityEngine.XRModule",true);
     Type list=typeof(System.Collections.Generic.List<>).MakeGenericType(node);
     xrNodes=(System.Collections.IList)Activator.CreateInstance(list);
     getXRNodes=tracking.GetMethod("GetNodeStates",new Type[]{list});
     xrNodeType=node.GetProperty("nodeType");
     xrTracked=node.GetProperty("tracked");
     getXRPosition=node.GetMethod("TryGetPosition");
     getXRRotation=node.GetMethod("TryGetRotation");
    }
    xrNodes.Clear();
    getXRNodes.Invoke(null,new object[]{xrNodes});
    string[] hands={"side=0 absent","side=1 absent"};
    foreach(object node in xrNodes) {
     string kind=xrNodeType.GetValue(node,null).ToString();
     if(kind!="LeftHand" && kind!="RightHand")continue;
     int side=kind=="LeftHand"?0:1;
     object[] position={null}, rotation={null};
     bool hasPosition=(bool)getXRPosition.Invoke(node,position);
     bool hasRotation=(bool)getXRRotation.Invoke(node,rotation);
     string sample=String.Concat("side=",side.ToString());
     sample=String.Concat(sample," tracked=");
     sample=String.Concat(sample,xrTracked.GetValue(node,null).ToString());
     sample=String.Concat(sample," position=");
     sample=String.Concat(sample,hasPosition?position[0].ToString():"unavailable");
     sample=String.Concat(sample," rotation=");
     hands[side]=String.Concat(sample,hasRotation?rotation[0].ToString():"unavailable");
    }
    string both=String.Concat(String.Concat(hands[0]," / "),hands[1]);
    if(lastXRHands!=both) {lastXRHands=both;OwnLog.Write("PFDM_HOME_XR_HANDS "+both);}
   } catch(Exception e) {
    xrReaderUnavailable=true;
    lastXRHands="unavailable "+(e.InnerException??e).GetType().Name;
    OwnLog.Write("PFDM_HOME_XR_HANDS "+lastXRHands);
   }
  }
  public static void SampleFocus() {
   SampleXRHands();
   try {
    string[] f=ReadBoundedConfig();
    if((f.Length!=6&&f.Length!=7)||f[0]!=DeviceSerial()||f[1]!="D3_4.7.0.190"||!Regex.IsMatch(f[3],"^[0-9a-f]{32}$"))return;
    string path="/sdcard/Download/pfdm-home-focus-"+f[3]+".ack";
    EventSystem es=EventSystem.current;
    XRUIInputModule ui=es==null?null:es.currentInputModule as XRUIInputModule;
    string state=ui!=null&&ui.isActiveAndEnabled&&ui.enableXRInput&&ui.uiCamera!=null&&ui.uiCamera.isActiveAndEnabled?"active":"paused";
    string text=String.Concat("PFDM_HOME_FOCUS1|",f[3]);
    text=String.Concat(text,"|");text=String.Concat(text,HomeTcpEcho.ActualHomePid().ToString());
    text=String.Concat(text,"|");text=String.Concat(text,state);
    text=String.Concat(text,"|");text=String.Concat(text,Time.frameCount.ToString());
    text=String.Concat(text,"|");text=String.Concat(text,(ui==null||ui.uiCamera==null?0:ui.uiCamera.pixelWidth).ToString());
    text=String.Concat(text,"|");text=String.Concat(text,(ui==null||ui.uiCamera==null?0:ui.uiCamera.pixelHeight).ToString());
    text=String.Concat(text,"|");text=String.Concat(text,lastXRHands??"awaiting XR sample");
    text=String.Concat(text,"\n");
    File.WriteAllText(path,text);
    if(focus!=state){focus=state;OwnLog.Write("PFDM_HOME_HAND UI "+text.Trim());}
   } catch(Exception e) {OwnLog.Write("PFDM_HOME_HAND PAUSE_ERROR "+e.Message);}
  }
 }
 public sealed class HomeModePoll:MonoBehaviour {
  float next;
  void Update() {
   if(Time.realtimeSinceStartup<next)return;next=Time.realtimeSinceStartup+.2f;
   try {HomeHandBridge.Poll();HomeHandBridge.SampleFocus();HomeHandBridge.SampleGpu();HomeHandBridge.PollText();}
   catch(Exception e) {OwnLog.Write("PFDM_HOME_HAND POLL_STOP "+e.Message);HomeHandBridge.Retire();UnityEngine.Object.Destroy(gameObject);}
  }
  // A held level must not outlive its poller; RestorePerformance acts once.
  void OnDisable() {HomeHandBridge.RestorePerformance("poll_disabled");}
  void OnDestroy() {HomeHandBridge.RestorePerformance("poll_destroyed");}
 }
}
