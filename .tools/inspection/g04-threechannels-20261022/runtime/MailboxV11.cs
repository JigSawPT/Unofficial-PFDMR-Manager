using System;
using System.IO;
using UnityEngine;
namespace Pdfm.Pointer.Ead06388 {
 public sealed class MailboxV11 {
  // Maximum age of the image a gesture was made on (PC capture to Home application). 1000 ms (was 750) covers the
  // measured Wi-Fi stream stalls (0.25-0.6 s); must match tcp-input.py MAX_AGE_MS and the producer.
  public const float MaxAgeMs=1000f;
  public const string PathName="/sdcard/Download/org.pdfm.pointer.3ae3a2bed5074e33b478e177b8a43bcb_v12.mailbox";
  public const string GeometryToken="D2_7104x3840_C3552x3840_T2_L_H43_EXPERIMENTAL";
  public bool Valid {get;private set;} public float U {get;private set;} public float V {get;private set;}
  public float LastFresh {get;private set;} public long Sequence {get;private set;}
  public string Session {get{return session;}} public string Event {get;private set;}
  public long EdgeSequence {get;private set;} public bool Held {get;private set;}
  public int ScrollDelta120 {get;private set;}
  private string session,lastEnvelope; private readonly string excludedSession; private readonly bool hoverOnly;
  private float nextRead,pairReceived; private int rejects,receipts; private bool terminal,pairActive,wheelActive;
  private Packet pendingUp; private long pairDown,pairUp,currentAge;
  public bool CurrentEdgeFresh {get{
   if(!pairActive&&!wheelActive)return true;float waiting=Time.realtimeSinceStartup-pairReceived;
   return waiting>=0f&&currentAge+waiting*1000f<=MaxAgeMs&&(pendingUp==null||pendingUp.age+waiting*1000f<=MaxAgeMs);
  }}
  public bool ResumeSampleFresh {get{float waiting=Time.realtimeSinceStartup-LastFresh;return waiting>=0f&&currentAge+waiting*1000f<=MaxAgeMs;}}
  public float WheelOriginalDeadline {get{return pairReceived+MaxAgeMs/1000f-(float)currentAge/1000f;}}
  private sealed class Packet {public string line,nonce,action;public long sequence,edge,u,v,age;public bool held;public int scroll;}
  public MailboxV11(string excluded,bool onlyHover){excludedSession=excluded;hoverOnly=onlyHover;}
  private void Reject(string reason){Valid=false;if(session!=null||expectedNonce!=null)terminal=true;if(rejects<12)OwnLog.Write("PFDM_HOME_V14 REJECT "+reason);rejects++;}
  private string expectedNonce;
  public bool InputPending {get{return pairActive||wheelActive;}}
  public bool Terminal {get{return terminal;}}
  public void BindNonce(string nonce){if(session!=null||!Nonce(nonce))throw new InvalidOperationException("Nonce bind");expectedNonce=nonce;}
  public void Receive(string envelope,float now){Consume(envelope,now);}
  public void Poll(){ /* Silence pauses the interactor; it never invalidates or retires a session. */ }
  private void Discard(string reason){if(rejects<12)OwnLog.Write("PFDM_HOME_V14 TRANSIENT_DISCARD "+reason);rejects++;}
  private void Consume(string envelope,float now){
   if(terminal)return;
   if(envelope==lastEnvelope)return;
   if(pairActive||wheelActive){Reject("ACTIVE_INPUT_OVERWRITE");return;}
   string[] lines=envelope.Split(new char[]{'~'});
   if(lines.Length<1||lines.Length>2){Discard("FIFO_SIZE");return;}
   for(int li=0;li<lines.Length;li++){string[] g=lines[li].Split(new char[]{'|'});if(g.Length>=12&&(g[0]=="PFDM12"||g[0]=="PFDMW1"||g[0]=="PFDMN1")&&g[11]!=GeometryToken){Reject("GEOMETRY");return;}}
   Packet first=Decode(lines[0]);if(first==null){Discard("PACKET");return;}
   if(first.nonce==excludedSession)return;if(expectedNonce!=null&&first.nonce!=expectedNonce){Reject("NONCE_CHANGE");return;}
   if(session==null&&first.action!="move"&&first.action!="heartbeat"&&first.action!="pause"){Discard("FIRST_MOVE_REQUIRED");return;}
   if(session!=null&&first.nonce!=session){Reject("NONCE_CHANGE");return;}
   if(first.sequence<=Sequence){Discard("SEQ_REUSE_OR_REGRESSION");return;}
   if(lines.Length==1){
    if(first.action=="wheel"||first.action=="back"||first.action=="home"){
     if(hoverOnly){Reject("WHEEL_IN_HOVER_ONLY");return;}
     wheelActive=true;pairReceived=now;
    }else if(first.action!="move"&&first.action!="heartbeat"&&first.action!="pause"&&first.action!="stop"){Reject("EDGE_REQUIRES_PAIR");return;}
   }else{
    Packet second=Decode(lines[1]);
    if(hoverOnly||second==null||first.action!="down"||second.action!="up"||second.nonce!=first.nonce||second.sequence!=first.sequence+1||second.edge<=first.edge||second.u!=first.u||second.v!=first.v){Discard("PAIR_CONTRACT");return;}
    pendingUp=second;pairDown=first.sequence;pairUp=second.sequence;pairActive=true;pairReceived=now;
   }
   if(lines.Length==1&&(first.action=="move"||first.action=="heartbeat")&&first.age>MaxAgeMs){Discard("STALE_NEUTRAL");return;}
   lastEnvelope=envelope;Apply(first,now);
  }
  private void Apply(Packet p,float received){
   if(receipts>=400000){Reject("RECEIPT_LIMIT");return;}
   session=p.nonce;Sequence=p.sequence;LastFresh=received;U=(float)p.u/1000000f;V=(float)p.v/1000000f;Valid=true;Event=p.action;EdgeSequence=p.edge;Held=p.held;ScrollDelta120=p.scroll;currentAge=p.age;receipts++;
   if(receipts==1||p.action=="stop"||p.action=="down"||p.action=="up"||p.action=="wheel")OwnLog.Write("PFDM_HOME_V14 RECEIPT "+p.line);
  }
  public bool AdvanceOriginalUp(long acceptedDown){
   if(terminal||!Valid||!pairActive||pendingUp==null||acceptedDown!=pairDown||Sequence!=pairDown){Reject("PAIR_ADVANCE");return false;}
   // Caller reaches this only AFTER actual normal UI callback or native provider
   // read of the already-admitted DOWN. Admission checked BOTH original frames.
   // A release ages with that transaction; no new gesture or timestamp is made.
   if(Time.realtimeSinceStartup<pairReceived){Reject("PAIR_CLOCK_REGRESSION");return false;}
   Packet next=pendingUp;pendingUp=null;Apply(next,pairReceived);return Valid;
  }
  public bool RejectOriginalPairUnapplied(out long rejectedUp,out long rejectedEdge){
   rejectedUp=0;rejectedEdge=0;
   if(terminal||!Valid||!pairActive||pendingUp==null||Sequence!=pairDown||Event!="down"||!Held||!CurrentEdgeFresh)return false;
   float waiting=Time.realtimeSinceStartup-pairReceived;
   if(waiting<0f||pendingUp.age+waiting*1000f>MaxAgeMs)return false;
   Packet next=pendingUp;rejectedUp=next.sequence;rejectedEdge=next.edge;pendingUp=null;Apply(next,pairReceived);
   if(!Valid)return false;pairActive=false;return true;
  }
  // Only the caller can prove that no input has been submitted. This method
  // consumes the exact retained originals, never their freshness timestamps.
  public bool ExpireOriginalUnsubmitted(out long lastWire,out long lastEdge){
   lastWire=0;lastEdge=0;
   if(terminal||!Valid||CurrentEdgeFresh||Time.realtimeSinceStartup<pairReceived)return false;
   if(pairActive&&pendingUp!=null&&Sequence==pairDown&&Event=="down"&&Held){
    Packet up=pendingUp;pendingUp=null;pairActive=false;
    Sequence=up.sequence;EdgeSequence=up.edge;Event=up.action;Held=false;currentAge=up.age;
   }else if(wheelActive&&!pairActive&&(Event=="wheel"||Event=="back"||Event=="home")&&!Held){wheelActive=false;}
   else return false;
   lastWire=Sequence;lastEdge=EdgeSequence;return true;
  }
  // Gesture cancelled by the interactor: consume the retained originals (a pending UP is taken as received) and
  // leave the session valid. Never applies input; the caller has already released the press.
  public bool AbandonActive(out long lastWire,out long lastEdge){
   lastWire=Sequence;lastEdge=EdgeSequence;
   if(terminal||!Valid)return false;
   if(pairActive&&pendingUp!=null){Packet up=pendingUp;pendingUp=null;Sequence=up.sequence;EdgeSequence=up.edge;Event=up.action;Held=false;currentAge=up.age;}
   pairActive=false;wheelActive=false;Held=false;
   lastWire=Sequence;lastEdge=EdgeSequence;return true;
  }
  public bool CompleteOriginalPair(long acceptedUp){
   if(terminal||!Valid||!pairActive||pendingUp!=null||acceptedUp!=pairUp||Sequence!=pairUp){Reject("PAIR_COMPLETION");return false;}
   pairActive=false;return true;
  }
  public bool CompleteWheel(long acceptedWire){
   if(terminal||!Valid||pairActive||!wheelActive||(Event!="wheel"&&Event!="back"&&Event!="home")||acceptedWire!=Sequence){Reject("WHEEL_COMPLETION");return false;}
   wheelActive=false;return true;
  }
  private static Packet Decode(string line){
   string[] f=line.Split(new char[]{'|'});
   if(f.Length>0&&f[0]=="PFDMC1"){
    string[] control=f;long controlSequence;
    if(control.Length!=5||!Nonce(control[1])||!Number(control[2],out controlSequence)||controlSequence<=0||(control[3]!="pause"&&control[3]!="stop")||control[4]!=GeometryToken)return null;
    return new Packet{line=line,nonce=control[1],sequence=controlSequence,edge=0,action=control[3],u=0,v=0,age=0,held=false,scroll=0};
   }
   bool wheel=f.Length==16&&f[0]=="PFDMW1",nav=f.Length==16&&f[0]=="PFDMN1";
   if((!wheel&&!nav&&(f.Length!=15||f[0]!="PFDM12"))||!Nonce(f[1]))return null;
   long seq,u,v,frame,width,height,age,edge;
   if(!Number(f[2],out seq)||seq<=0)return null;
   if(nav?(f[3]!="back"&&f[3]!="home"):wheel?f[3]!="wheel":(f[3]!="move"&&f[3]!="heartbeat"&&f[3]!="down"&&f[3]!="up"))return null;
   if(f[4]!="1"||(f[5]!="0"&&f[5]!="1"))return null;
   if(!Number(f[14],out edge)||((nav||wheel||f[3]=="down"||f[3]=="up")?edge<=0:edge!=0))return null;
   int scroll=0;if(nav){if(f[5]!="0"||f[15]!=(f[3]=="back"?"4":"3"))return null;scroll=f[3]=="back"?4:3;}if(wheel&&(!SignedWheel(f[15],out scroll)||f[5]!="0"))return null;
   if((f[3]=="down"&&f[5]!="1")||(f[3]=="up"&&f[5]!="0")||((f[3]=="move"||f[3]=="heartbeat")&&f[5]!="0"))return null;
   if(!Number(f[6],out u)||!Number(f[7],out v)||u>=1000000||v>=1000000)return null;
   if(!Number(f[8],out frame)||frame<=0||!Number(f[9],out width)||!Number(f[10],out height)||width!=1280||height!=1184)return null;
   if(f[11]!=GeometryToken||f[12]!="1"||!Number(f[13],out age)||age>1000000)return null;
   return new Packet{line=line,nonce=f[1],sequence=seq,edge=edge,action=f[3],u=u,v=v,age=age,held=f[5]=="1",scroll=scroll};
  }
  private static bool SignedWheel(string s,out int value){
   value=0;if(s.Length==0||s.Length>6)return false;bool negative=s[0]=='-';string digits=negative?s.Substring(1):s;long n;
   if(!Number(digits,out n)||n==0||n>(negative?32768L:32767L))return false;value=negative?-(int)n:(int)n;return true;
  }
  private static bool Nonce(string s){if(s.Length!=32)return false;for(int i=0;i<s.Length;i++)if(!((s[i]>='0'&&s[i]<='9')||(s[i]>='a'&&s[i]<='f')))return false;return true;}
  private static bool Number(string s,out long value){value=0;if(s.Length==0||s.Length>19)return false;for(int i=0;i<s.Length;i++){int digit=s[i]-'0';if(digit<0||digit>9||value>(9223372036854775807L-digit)/10)return false;value=value*10+digit;}return true;}
 }
}
