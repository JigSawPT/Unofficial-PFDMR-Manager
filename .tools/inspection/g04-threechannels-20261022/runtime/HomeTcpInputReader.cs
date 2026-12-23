using System;
using System.Net.Sockets;
namespace Pdfm.Pointer.Ead06388 {
 public sealed class HomeTcpInputReader:IDisposable {
  public static HomeTcpInputReader Current;
  public const string RuntimeNonce="4f41c211e3a5459aa553d4f29602985d";
  const string Firmware="D3_4.7.0.190";
  static string Serial {get{return HomeTcpEcho.Serial;}}
  readonly PassiveBootstrapV2 owner;readonly byte[] chunk=new byte[4096],line=new byte[512];
  readonly string[] output=new string[16];int outHead,outCount,position,length,used,pid;
  string deferredInput;
  string boot,ack,life,lifeNonce;int ackLeft;bool dropping;float started,lastRx;
  TcpClient client;NetworkStream stream;IAsyncResult connecting;
  public bool Finished{get;private set;}public bool Bound{get;private set;}
  public string Failure{get;private set;}
  public HomeTcpInputReader(PassiveBootstrapV2 value){owner=value;}
  public void Begin(float now){
   if(client!=null||Finished)throw new InvalidOperationException("TCP Begin once");
   started=lastRx=now;pid=HomeTcpEcho.ActualHomePid();Current=this;
   try{client=new TcpClient();client.NoDelay=true;connecting=client.BeginConnect("127.0.0.1",29741,null,null);}
   catch(Exception e){Fail(e);}
  }
  public void Poll(float now){
   if(Finished)return;
   try{
    if(now<started)throw new InvalidOperationException("TCP global budget");
    if(stream==null){
     if(connecting==null)throw new InvalidOperationException("Not connecting");
     if(!connecting.IsCompleted){if(now-started>=2f)throw new InvalidOperationException("Connect deadline");return;}
     client.EndConnect(connecting);connecting=null;stream=client.GetStream();stream.ReadTimeout=100;stream.WriteTimeout=100;
    }
    // Stop must reach the owner even if the UI cannot finish an outstanding
    // gesture. Keep at most one ordinary message ahead of the UI.
    if(deferredInput!=null&&!owner.InputBusy){
     string next=deferredInput;deferredInput=null;Handle(next,now);
    }
    int budget=4096;
    while(budget>0&&deferredInput==null){
     if(position==length){if(!stream.DataAvailable)break;length=stream.Read(chunk,0,chunk.Length);position=0;if(length==0)throw new InvalidOperationException("TCP EOF");}
     byte b=chunk[position++];budget--;
     if(b==10){
      if(!dropping&&used>0){char[] chars=new char[used];for(int j=0;j<used;j++)chars[j]=(char)line[j];string next=new string(chars);
       if(owner.InputBusy&&!next.StartsWith("PFDM_END1|",StringComparison.Ordinal))deferredInput=next;
       else Handle(next,now);}
      used=0;dropping=false;if(Finished)return;continue;
     }
     if(b<32||b>126||used>=511){dropping=true;used=0;continue;}
     if(!dropping)line[used++]=b;
    }
    Flush();
    if(!Bound&&now-started>2f)throw new InvalidOperationException("Bind deadline");
    // Between cycles no input is active. Active-session heartbeat is enforced by Mailbox.
   }catch(Exception error){Fail(error);}
  }
  static bool Nonce(string s){if(s.Length!=32)return false;for(int i=0;i<s.Length;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
  static bool Number(string s){if(s.Length<1||s.Length>9)return false;for(int i=0;i<s.Length;i++)if(s[i]<'0'||s[i]>'9')return false;return s!="0";}
  void Handle(string text,float now){
   string[] fields=text.Split(new char[]{'|'});
   if(!Bound){
    if(fields.Length!=6||fields[0]!="PFDM_TCP_BIND1"||fields[1]!=RuntimeNonce||fields[2]!=Serial||fields[3]!=Firmware||!Number(fields[4])||fields[5]!=pid.ToString())throw new InvalidOperationException("TCP identity bind");
    boot=fields[4];Bound=true;lastRx=now;Send("PFDM_TCP_READY1|"+RuntimeNonce+"|"+Serial+"|"+Firmware+"|"+boot+"|"+pid.ToString());return;
   }
   if(fields[0]=="PFDM_CLOSE1"){
    if(fields.Length!=2||fields[1]!=RuntimeNonce)throw new InvalidOperationException("Close identity");
    owner.CloseCarrier();return;
   }
   if(fields[0]=="PFDM_BEGIN1"||fields[0]=="PFDM_END1"){
    if(fields.Length!=3||fields[1]!=RuntimeNonce||!Nonce(fields[2]))throw new InvalidOperationException("Control identity");
    if(fields[0]=="PFDM_BEGIN1")owner.BeginSession(fields[2]);else owner.EndSession(fields[2]);
    lastRx=now;return;
   }
   owner.Receive(text,now);
  }
  public void Send(string text){
   if(Finished||outCount==output.Length||text.Length>1023)throw new InvalidOperationException("TCP output bound");
   output[(outHead+outCount)%output.Length]=text;outCount++;
  }
  void Flush(){
   while(outCount>0){string text=output[outHead];byte[] bytes=new byte[text.Length+1];for(int i=0;i<text.Length;i++){if(text[i]<32||text[i]>126)throw new InvalidOperationException("ACK ASCII");bytes[i]=(byte)text[i];}bytes[text.Length]=10;
    // Uncertain writes are never retried; terminate connection and cancel active input.
    stream.Write(bytes,0,bytes.Length);output[outHead]=null;outHead=(outHead+1)%output.Length;outCount--;
   }
  }
  public static void Record(string text){
   HomeTcpInputReader self=Current;if(self==null||self.Finished||!self.Bound)return;
   try{self.RecordOwn(text);}catch(Exception e){self.Fail(e);}
  }
  void RecordOwn(string text){
   const string prefix="PFDM_HOME_V14 ";
   if(text.Length>=prefix.Length&&text.Substring(0,prefix.Length)==prefix){
    string marker=text.Substring(prefix.Length);int count=0;
    if(marker=="PAUSED"||marker=="RESUMED"){life=marker;lifeNonce=null;return;}
    if(marker=="DOWN_APPLIED"||marker=="UP_APPLIED"||marker=="OEM_PROVIDER_READ_DOWN"||marker=="OEM_PROVIDER_READ_UP")count=6;
    else if(marker=="SCROLL_APPLIED"||marker=="OEM_WHEEL_DISPATCH_QUEUED"||marker=="OEM_WHEEL_PROVIDER_READ")count=10;
    else if(marker=="PAIR_REJECTED"||marker=="EXPIRED_UNSUBMITTED")count=9;
    if(count>0){if(ackLeft!=0)throw new InvalidOperationException("Interrupted native ACK");ack="PFDM_ACK1|"+marker;ackLeft=count;}
    return;
   }
   if(life!=null){if(lifeNonce==null){if(!Nonce(text))throw new InvalidOperationException("Lifecycle nonce");lifeNonce=text;}else{Send("PFDM_"+life+"1|"+RuntimeNonce+"|"+lifeNonce);life=null;lifeNonce=null;}return;}
   if(ackLeft>0){if(text.IndexOf('|')>=0)throw new InvalidOperationException("Native ACK separator");ack=ack+"|"+text;ackLeft--;if(ackLeft==0){Send(ack);ack=null;}}
  }
  void Fail(Exception e){if(Failure==null)Failure=e.ToString();Dispose();}
  public void Dispose(){
   if(Finished)return;Finished=true;if(Current==this)Current=null;
   try{if(stream!=null)stream.Close();}catch(Exception e){if(Failure==null)Failure=e.ToString();}
   try{if(client!=null)client.Close();}catch(Exception e){if(Failure==null)Failure=e.ToString();}
   stream=null;client=null;connecting=null;
  }
 }
}
