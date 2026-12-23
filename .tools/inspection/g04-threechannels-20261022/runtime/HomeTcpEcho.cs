// Neutral TCP echo only. No IUIInteractor, input, settings or provider mutations.
using System;
using System.IO;
using System.Reflection;
using System.Net.Sockets;
using System.Text;

namespace Pdfm.Pointer.Ead06388 {
 public sealed class HomeTcpEcho : IDisposable {
  public const string Nonce="90d85dfc2ad2c3c523a028cedc3d337f";
  public const int Port=29741;
  public const string Firmware="D3_4.7.0.190";
  public static string Serial {get{return DeviceSerial();}}
  public static string DeviceSerial() {
   Type cls=Type.GetType("UnityEngine.AndroidJavaClass, UnityEngine.AndroidJNIModule",true);
   object properties=Activator.CreateInstance(cls,new object[]{"android.os.SystemProperties"});
   try {
    foreach(MethodInfo method in cls.GetMethods()) {
     ParameterInfo[] args=method.GetParameters();
     if(method.Name!="CallStatic"||!method.IsGenericMethodDefinition||method.GetGenericArguments().Length!=1||
        args.Length!=2||args[0].ParameterType!=typeof(string)||args[1].ParameterType!=typeof(object[]))continue;
     string value=(string)method.MakeGenericMethod(typeof(string)).Invoke(properties,new object[]{"get",new object[]{"ro.serialno"}});
     if(String.IsNullOrEmpty(value))throw new IOException("Home device identity unavailable");
     return value;
    }
    throw new MissingMethodException("Android properties getter");
   } finally {var disposable=properties as IDisposable;if(disposable!=null)disposable.Dispose();}
  }

  readonly byte[] pending=new byte[512],chunk=new byte[512];
  readonly Action<string> log;
  TcpClient client;NetworkStream stream;IAsyncResult connecting;
  float started;int used,pid,lastSequence;string boot;
  public bool Finished{get;private set;}public bool Connected{get;private set;}
  public int Echoes{get;private set;}public int Rejected{get;private set;}
  public string Failure{get;private set;}
  public HomeTcpEcho(Action<string> logger){log=logger;}
  static string Proc(string path,int cap){
   byte[] bytes=new byte[cap+1];int count=0,n;
   using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)){
    while(count<bytes.Length&&(n=f.Read(bytes,count,bytes.Length-count))>0)count+=n;
   }
   if(count==0||count>cap)throw new IOException("Proc identity empty or exceeds bound");
   char[] chars=new char[count];for(int i=0;i<count;i++){if(bytes[i]>127)throw new IOException("Proc identity not ASCII");chars[i]=(char)bytes[i];}
   return new string(chars);
  }
  static bool Number(string s,out int value){
   value=0;if(s==null||s.Length<1||s.Length>9)return false;
   for(int i=0;i<s.Length;i++){int d=s[i]-'0';if(d<0||d>9)return false;value=value*10+d;}return value>0;
  }
  public static int ActualHomePid(){
   string raw=Proc("/proc/self/stat",4096);int space=raw.IndexOf(' '),value;
   if(space<=0||!Number(raw.Substring(0,space),out value))throw new IOException("Native process PID unavailable");
   string cmd=Proc("/proc/self/cmdline",256);int zero=cmd.IndexOf('\0');if(zero>=0)cmd=cmd.Substring(0,zero);
   if(cmd!="com.yvr.spatialhome")throw new IOException("TCP probe must execute inside exact Home process");return value;
  }
  public void Begin(float now){
   if(client!=null||Finished)throw new InvalidOperationException("One probe connection only");
   pid=ActualHomePid();started=now;
   try{client=new TcpClient();client.NoDelay=true;connecting=client.BeginConnect("127.0.0.1",Port,null,null);log("CONNECTING");log(pid.ToString());}
   catch(Exception error){Fail(error);}
  }
  public void Poll(float now){
   if(Finished)return;
   try{
    if(now<started||now-started>=10f){log("BUDGET_EXPIRED");Dispose();return;}
    if(!Connected){
     if(connecting==null)throw new IOException("Probe was not begun");
     if(!connecting.IsCompleted){if(now-started>=2f)throw new IOException("Connect deadline2s");return;}
     client.EndConnect(connecting);connecting=null;stream=client.GetStream();
     stream.ReadTimeout=100;stream.WriteTimeout=100;Connected=true;log("CONNECTED");
    }
    int admitted=0;
    while(admitted<4096&&stream.DataAvailable){
     int n=stream.Read(chunk,0,Math.Min(chunk.Length,4096-admitted));
     if(n==0)throw new IOException("EOF");admitted+=n;
     for(int i=0;i<n;i++){
      byte b=chunk[i];if(b==10){if(used>0)Line();used=0;continue;}
      if(b<32||b>126||used>=511)throw new IOException("ASCII line cap511 exceeded or invalid control byte");
      pending[used++]=b;
     }
    }
   }catch(Exception error){Fail(error);}
  }
  void Line(){
   byte[] echo;
   string reason;
   if(!Validate(pending,used,pid,boot,lastSequence,out echo,out reason)){
    Rejected++;if(Rejected<=3)log("REJECTED "+reason);return;
   }
   // Validate all fields before latching; never retry an uncertain Write.
   string line=Ascii(pending,used);string[] fields=line.Split('|');int seq;Number(fields[7],out seq);
   lastSequence=seq;if(boot==null)boot=fields[4];
   stream.Write(echo,0,echo.Length);Echoes++;log("ECHO");log(seq.ToString());log(echo.Length.ToString());
  }
  static string Ascii(byte[] data,int count){char[] chars=new char[count];for(int i=0;i<count;i++)chars[i]=(char)data[i];return new string(chars);}
  public static bool Validate(byte[] data,int count,int actualPid,string boundBoot,int lastSequence,out byte[] echo,out string reason){
   echo=null;reason="shape";
   if(data==null||count<1||count>511||count>data.Length)return false;
   for(int i=0;i<count;i++)if(data[i]<32||data[i]>126)return false;
   string[] f=Ascii(data,count).Split('|');int boot,pid,seq;
   if(f.Length!=8||f[0]!="PFDM_TCP_ECHO1"||f[1]!=Nonce||f[2]!=Serial||f[3]!=Firmware){reason="nonce-or-declared-device-context";return false;}
   if(!Number(f[4],out boot)||!Number(f[5],out pid)||pid!=actualPid||(boundBoot!=null&&boundBoot!=f[4])){reason="boot-or-native-Home-PID";return false;}
   if(!Number(f[7],out seq)||seq!=lastSequence+1||seq>32){reason="sequence";return false;}
   if(f[6].Length<1||f[6].Length>32){reason="host-tick-shape";return false;}
   int dots=0,digits=0;for(int i=0;i<f[6].Length;i++){char c=f[6][i];if(c=='.'){if(++dots>1)return false;}else if(c<'0'||c>'9')return false;else digits++;}if(digits==0)return false;
   echo=new byte[count+1];for(int i=0;i<count;i++)echo[i]=data[i];echo[count]=10;reason=null;return true;
  }
  void Fail(Exception error){if(Failure==null)Failure=error.ToString();log("ERROR "+error.GetType().FullName+" "+error.Message);Dispose();}
  public void Dispose(){
   if(Finished)return;Finished=true;bool closed=false;
   Exception problem=null;
   try{if(stream!=null)stream.Close();}catch(Exception e){problem=e;}
   try{if(client!=null)client.Close();}catch(Exception e){if(problem==null)problem=e;}
   closed=problem==null;if(problem!=null&&Failure==null)Failure=problem.ToString();
   stream=null;client=null;connecting=null;log("CLOSED");log(closed?"True":"False");log("ECHO_COUNT");log(Echoes.ToString());log("REJECTED_COUNT");log(Rejected.ToString());
  }
 }
}
