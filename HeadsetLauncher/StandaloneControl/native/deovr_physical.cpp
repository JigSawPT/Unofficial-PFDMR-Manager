// Experimental DeoVR backend, firmware190. Only committed controller payloads; no ring-index writes.
#include <dlfcn.h>
#include "controller_state.h"
#include "controller_charge.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <signal.h>
#include <poll.h>
#include <memory>
#include <unordered_map>
#include <sys/system_properties.h>
#include <time.h>
#include <math.h>
#include "ring_repair.h"
struct Pose{float q[4],p[3],angular[3],linear[3],aa[3],la[3];uint32_t pad;uint64_t time;uint32_t flags,pad2;};
struct Relative{Pose pose;unsigned char extra[184];};
static_assert(sizeof(Relative)==280,"pose ABI");
static double now(){timespec t;clock_gettime(CLOCK_BOOTTIME,&t);return t.tv_sec+t.tv_nsec*1e-9;}
static void mul(const float*a,const float*b,float*q){float t[4]={a[3]*b[0]+a[0]*b[3]+a[1]*b[2]-a[2]*b[1],a[3]*b[1]-a[0]*b[2]+a[1]*b[3]+a[2]*b[0],a[3]*b[2]+a[0]*b[1]-a[1]*b[0]+a[2]*b[3],a[3]*b[3]-a[0]*b[0]-a[1]*b[1]-a[2]*b[2]};memcpy(q,t,16);}
static bool unit(float*q){float n=0;for(int i=0;i<4;i++)n+=q[i]*q[i];if(!isfinite(n)||n<.5||n>1.5)return false;n=sqrtf(n);for(int i=0;i<4;i++)q[i]/=n;return true;}
static void rot(const float*q,const float*p,float*out){float v[4]={p[0],p[1],p[2],0},qi[4]={-q[0],-q[1],-q[2],q[3]},t[4],w[4];mul(q,v,t);mul(t,qi,w);memcpy(out,w,12);}
static unsigned char *data=nullptr,*states=nullptr,*misc=nullptr;
static unsigned char misc_before[8][176],misc_last[8][176];static bool misc_changed[8]={};static int misc_side=0,misc_original_active=0;
static unsigned char before[128][280],last[128][280],state_before[8][24],state_last[8][24];
static bool changed[128]={},state_changed[8]={};
static void restore(){if(data)for(unsigned i=0;i<128;i++)if(changed[i]){changed[i]=false;auto slot=data+16+i*280;if(!memcmp(slot,last[i],280))memcpy(slot,before[i],280);}if(states)for(unsigned i=0;i<8;i++)if(state_changed[i]){state_changed[i]=false;auto slot=states+16+i*24;if(!memcmp(slot,state_last[i],24))memcpy(slot,state_before[i],24);}if(misc)for(unsigned i=0;i<8;i++)if(misc_changed[i]){misc_changed[i]=false;auto slot=misc+16+i*176;
 // Only this owned byte was changed. A concurrent update to another status
 // field must neither be rolled back nor prevent release of our active flag.
 if(slot[16+misc_side]==1)slot[16+misc_side]=(unsigned char)misc_original_active;}}
static void interrupted(int){restore();_exit(124);}
struct SpacePose{float q[4],p[3];};
static int(*pure_raw)(void*,int,void*);static void*pure_ring;
static int(*pure_recenter)(void*);static SpacePose(*pure_space)(void*);
static void(*pure_adjust)(void*,int,SpacePose&,SpacePose&,Pose&);
static int pure_eval(int side,const Pose&source,Pose&out){SpacePose rec={};if(pure_recenter(&rec))return -1;SpacePose sp=pure_space(nullptr);if(!unit(rec.q)||!unit(sp.q))return -2;out=source;pure_adjust(nullptr,side,rec,sp,out);return 0;}
static int pure_pred(int side,uint64_t,void*out){Relative r={};if(pure_raw(pure_ring,side,&r))return -1;return pure_eval(side,r.pose,*(Pose*)out);}
int main(int argc,char**argv){setbuf(stdout,nullptr);signal(SIGALRM,interrupted);signal(SIGTERM,interrupted);signal(SIGINT,interrupted);signal(SIGHUP,interrupted);signal(SIGPIPE,SIG_IGN);
 bool probe=argc==4&&!strcmp(argv[1],"--probe")&&!strcmp(argv[2],"--serial");long seconds=7200;char*tail=nullptr;if(!probe){if(argc!=5||strcmp(argv[1],"--run")||strcmp(argv[3],"--serial"))return 2;seconds=strtol(argv[2],&tail,10);if(!tail||*tail||seconds<10||seconds>7200)return 2;}const char*expected_serial=argv[probe?3:4];size_t serial_length=strlen(expected_serial);if(!serial_length||serial_length>80||strspn(expected_serial,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")!=serial_length)return 2;alarm((unsigned)seconds+5);int side=1;float yaw=0,pitch=0;bool activate=true,pulse=true;
 if(side!=1)return 2;
 unsigned wanted_buttons=0;float wanted_trigger=0,wanted_sx=0,wanted_sy=0;int sequence=-1;
 char serial[PROP_VALUE_MAX];__system_property_get("ro.serialno",serial);if(getuid()!=2000||strcmp(serial,expected_serial))return 2;
 void*l=dlopen("/system/lib64/libtrackingclient.so",RTLD_NOW);if(!l)return 3;
 auto conn=(int(*)(void*))dlsym(l,"_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_");
 auto raw=(int(*)(void*,int,void*))dlsym(l,"_ZN12TrackingRing17getControllerPoseE17ControllerNodeTA_P20PoseStateRelativeTA_");
 auto pred=pure_pred;
 auto head=(int(*)(uint64_t,void*,int))dlsym(l,"_Z21GetCalculatedHeadPosemP12PoseStateTA_b");

 auto getstate=(int(*)(int,void*))dlsym(l,"_Z18GetControllerState17ControllerNodeTA_P18ControllerStateTA_");
 auto active=(int(*)())dlsym(l,side?"_ZN7android3yvr4misc29isRightControllerButtonActiveEv":"_ZN7android3yvr4misc28isLeftControllerButtonActiveEv");
 auto ring=(unsigned char*)dlsym(l,"_ZZN12TrackingRing4instEvE9sInstance");if(!conn||!raw||!pred||!head||!ring)return 3;
 pure_raw=raw;pure_ring=ring;pure_recenter=(int(*)(void*))dlsym(l,"_Z15GetRecenterPoseP9yvrPosef_");pure_space=(SpacePose(*)(void*))dlsym(l,"_ZN7android3yvr25TrackingManagerClientImpl20getTrackingSpacePoseEv");pure_adjust=(void(*)(void*,int,SpacePose&,SpacePose&,Pose&))dlsym(l,"_ZN7android3yvr17AlgPoseCalculator48AdjustCtrlPoseStateBasedRecenterAndTrackingSpaceE17ControllerNodeTA_R9yvrPosef_S4_R12PoseStateTA_");if(!pure_recenter||!pure_space||!pure_adjust)return 3;puts("CALIBRATION local firmware adjustment; reference matched cached getter in3samples; no focus-filtered cache");
 unsigned char connected[64]={};if(conn(connected)||!(ring[0x50]&1)||(!probe&&!connected[side])){puts("REFUSED physical right controller disconnected");return 4;}
 for(int s=0;s<2;s++)if(pfdm_repair_pose_slot(ring,s)==1)printf("RING_REPAIRED side=%d\n",s);
 using Map=std::unordered_map<int,std::unique_ptr<unsigned char>>;auto&m=*reinterpret_cast<Map*>(ring+0x28);
 auto find=[&](int key){auto it=m.find(key);return it==m.end()||!it->second?nullptr:*reinterpret_cast<unsigned char**>(it->second.get()+8);};
 data=find(side+1);states=find(side+4);if(!data||!states)return 4;
 unsigned char* left_data=find(1);
 unsigned first_end=__atomic_load_n((unsigned*)(data+12),__ATOMIC_ACQUIRE),left_first=left_data?__atomic_load_n((unsigned*)(left_data+12),__ATOMIC_ACQUIRE):0;
 usleep(250000);
 unsigned second_end=__atomic_load_n((unsigned*)(data+12),__ATOMIC_ACQUIRE),left_second=left_data?__atomic_load_n((unsigned*)(left_data+12),__ATOMIC_ACQUIRE):0;
 Relative physical={};int physical_rc=raw(ring,side,&physical);bool awake=connected[1]&&second_end!=first_end&&!physical_rc&&(physical.pose.flags&3)==3;
 if(probe){
  char firmware[PROP_VALUE_MAX]={};
  __system_property_get("ro.build.display.id",firmware);
  bool known=!strcmp(firmware,"D3_4.7.0.191");
  printf("PROBE {\"left_connected\":%s,\"right_connected\":%s,\"right_awake\":%s,\"right_pose_flags\":%u,\"pose_commits\":%u,\"left_pose_commits\":%u,\"payloads_written\":0,\"left_charging\":%s,\"right_charging\":%s}\n",
         connected[0]?"true":"false",connected[1]?"true":"false",awake?"true":"false",physical.pose.flags,second_end-first_end,left_data?(left_second-left_first):0u,
         known&&connected[0]&&controller_charging(find(4))?"true":"false",
         known&&connected[1]&&controller_charging(states)?"true":"false");
  return 0;
 }
 if(!awake){puts("REFUSED physical right controller has no active pose stream; no payloads written");return 5;}

 printf("BUTTON_POLICY baseline_active=%d requested_patch=%d\n",active?active():-999,activate);
 if(activate){misc=find(26);misc_side=side;if(!misc||!active)return 4;misc_original_active=active();if(misc_original_active!=0&&misc_original_active!=1)return 4;}
 struct Cleanup{~Cleanup(){restore();}} cleanup;
 Relative original={};Pose output={},h={};if(raw(ring,side,&original)||head(0,&h,1)||!unit(h.q))return 5;
 if((original.pose.flags&3)!=3||pure_eval(side,original.pose,output)||!unit(original.pose.q)||!unit(output.q)){puts("REFUSED physical right controller pose unavailable");return 5;}
 float ci[4]={-.5f,side?-.5f:.5f,side?-.5f:.5f,.5f},ri[4]={-original.pose.q[0],-original.pose.q[1],-original.pose.q[2],original.pose.q[3]},a[4],A[4],Ai[4];mul(output.q,ci,a);mul(a,ri,A);if(!unit(A))return 5;for(int k=0;k<4;k++)Ai[k]=k==3?A[k]:-A[k];
 float yq[4]={0,sinf(yaw*.00872664626f),0,cosf(yaw*.00872664626f)},xq[4]={sinf(pitch*.00872664626f),0,0,cosf(pitch*.00872664626f)},delta[4],desired[4],tmp[4],targetq[4],targetp[3],wp[3],off[3]={side?.15f:-.15f,-.15f,-.4f},offw[3],wanted[3];
 mul(yq,xq,delta);mul(h.q,delta,desired);mul(Ai,desired,tmp);mul(tmp,ci,targetq);if(!unit(targetq))return 5;
 rot(A,original.pose.p,wp);rot(h.q,off,offw);for(int k=0;k<3;k++)wanted[k]=h.p[k]+offw[k]-(output.p[k]-wp[k]);rot(Ai,wanted,targetp);for(float v:targetp)if(!isfinite(v)||fabsf(v)>20)return 5;
 printf("POSE_READY side=%d yaw=%g pitch=%g raw_q=%g,%g,%g,%g raw_p=%g,%g,%g output_q=%g,%g,%g,%g pulse=%d history=32 counters_untouched=1\n",side,yaw,pitch,targetq[0],targetq[1],targetq[2],targetq[3],targetp[0],targetp[1],targetp[2],desired[0],desired[1],desired[2],desired[3],pulse);
 puts("LIVE right=1 payloads_only=1 counters_untouched=1 right_only=1");
 unsigned writes=0,skips=0,statewrites=0;double began=now();bool edge=false,readback=false;bool stable_head_captured=false;
 unsigned last_native_end=second_end;double last_native_change=began,next_connection_check=began;
 while(now()-began<seconds){
  if(now()>=next_connection_check){next_connection_check=now()+.25;if(conn(connected)||!connected[1]){puts("PHYSICAL_UNAVAILABLE right disconnected");break;}}
  double t=now()-began;
  static double next_command=0;
  if(t>=next_command){next_command=t+.002;pollfd input={0,POLLIN,0};
   if(poll(&input,1,0)>0){if(input.revents&(POLLHUP|POLLERR))break;char line[512];if(!fgets(line,sizeof line,stdin))break;if(!strncmp(line,"stop",4))break;
    int seq=sequence+1;float y,p,x,oy,z,tr,sx,sy,ly,lp,lt,lsx,lsy,lx,loy,lz,vy=0,vp=0;unsigned bt,lb;
    int n=sscanf(line,"duo %f %f %f %u %f %f %f %f %f %f %f %f %u %f %f %f %f %f %f %f",&ly,&lp,&lt,&lb,&lsx,&lsy,&lx,&loy,&lz,&y,&p,&tr,&bt,&sx,&sy,&x,&oy,&z,&vy,&vp);
    int count=n==18||n==20?10:0;
    if(!count){puts("INVALID duo");continue;}
    if(tr>=.5f)bt|=128;
    if(count==10&&seq!=sequence&&isfinite(y)&&isfinite(p)&&fabs(y)<=180&&fabs(p)<=120&&fabs(x)<=2&&fabs(oy)<=2&&fabs(z)<=2&&bt<=4095&&tr>=0&&tr<=1&&fabs(sx)<=1&&fabs(sy)<=1){
     bool pose_changed=yaw!=y||pitch!=p||off[0]!=x||off[1]!=oy||off[2]!=z;
     if(pose_changed){Relative fresh={};Pose measured={};
      if(raw(ring,side,&fresh)||pure_eval(side,fresh.pose,measured)||(!stable_head_captured&&head(0,&h,1))||!unit(fresh.pose.q)||!unit(measured.q)||!unit(h.q))break;
      if(!stable_head_captured){stable_head_captured=true;printf("HEAD_REFERENCE_LATCHED q=%g,%g,%g,%g p=%g,%g,%g\n",h.q[0],h.q[1],h.q[2],h.q[3],h.p[0],h.p[1],h.p[2]);}
      for(int k=0;k<4;k++)ri[k]=k==3?fresh.pose.q[k]:-fresh.pose.q[k];mul(measured.q,ci,a);mul(a,ri,A);if(!unit(A))break;for(int k=0;k<4;k++)Ai[k]=k==3?A[k]:-A[k];
      original=fresh;output=measured;rot(A,original.pose.p,wp);
      printf("CALIB_PAIRED head=%g,%g,%g,%g measured=%g,%g,%g,%g A=%g,%g,%g,%g\n",h.q[0],h.q[1],h.q[2],h.q[3],output.q[0],output.q[1],output.q[2],output.q[3],A[0],A[1],A[2],A[3]);
     }
     yaw=y;pitch=p;off[0]=x;off[1]=oy;off[2]=z;wanted_buttons=bt;wanted_trigger=tr;wanted_sx=sx;wanted_sy=sy;sequence=seq;
     if(pose_changed){yq[1]=sinf(yaw*.00872664626f);yq[3]=cosf(yaw*.00872664626f);xq[0]=sinf(pitch*.00872664626f);xq[3]=cosf(pitch*.00872664626f);
     mul(yq,xq,delta);mul(h.q,delta,desired);mul(Ai,desired,tmp);mul(tmp,ci,targetq);
     if(!unit(targetq))break;rot(h.q,off,offw);for(int k=0;k<3;k++)wanted[k]=h.p[k]+offw[k]-(output.p[k]-wp[k]);rot(Ai,wanted,targetp);}
     printf("COMMAND duo seq=%d yaw=%g pitch=%g p=%g,%g,%g buttons=%u trigger=%g stick=%g,%g\n",sequence,yaw,pitch,x,oy,z,bt,tr,sx,sy);
    }
   }
  }
  unsigned start=__atomic_load_n((unsigned*)(data+8),__ATOMIC_ACQUIRE),end=__atomic_load_n((unsigned*)(data+12),__ATOMIC_ACQUIRE);
  if(end!=last_native_end){last_native_end=end;last_native_change=now();}if(now()-last_native_change>3){puts("PHYSICAL_UNAVAILABLE native physical pose stream stopped");break;}
  if(misc){unsigned me=__atomic_load_n((unsigned*)(misc+12),__ATOMIC_ACQUIRE),ms=__atomic_load_n((unsigned*)(misc+8),__ATOMIC_ACQUIRE);if(me&&me-ms<=8){unsigned i=(me-1)&7;auto slot=misc+16+i*176;unsigned char sample[176];memcpy(sample,slot,176);if(!misc_changed[i]||memcmp(sample,misc_last[i],176))memcpy(misc_before[i],sample,176);sample[16+side]=1;if(__atomic_load_n((unsigned*)(misc+12),__ATOMIC_ACQUIRE)==me){slot[16+side]=1;memcpy(misc_last[i],sample,176);misc_changed[i]=true;}}}
  if(end-start>128||end-start<32){skips++;usleep(500);continue;}
  for(unsigned back=1;back<=32;back++){unsigned index=(end-back)&127;auto slot=data+16+index*280;Relative sample;memcpy(&sample,slot,280);
   if(!changed[index]||memcmp(&sample,last[index],280))memcpy(before[index],&sample,280);
   memcpy(sample.pose.q,targetq,16);memcpy(sample.pose.p,targetp,12);memset(sample.pose.angular,0,48);sample.pose.flags=31;memset(sample.extra,0,sizeof sample.extra);
   if(__atomic_load_n((unsigned*)(data+12),__ATOMIC_ACQUIRE)!=end)continue;
   memcpy(slot,&sample,280);memcpy(last[index],&sample,280);changed[index]=true;writes++;
  }
  // One finite trigger pulse; full latched pose stays unchanged for both edges.
  bool pressed=wanted_buttons||wanted_trigger>0;
  if(pulse){unsigned se=__atomic_load_n((unsigned*)(states+12),__ATOMIC_ACQUIRE),ss=__atomic_load_n((unsigned*)(states+8),__ATOMIC_ACQUIRE);
   if(se&&se-ss<=8){unsigned i=(se-1)&7;auto slot=states+16+i*24;unsigned char sample[24];memcpy(sample,slot,24);
    if(!state_changed[i]||memcmp(sample,state_last[i],24)){memcpy(state_before[i],sample,24);memset(state_before[i],0,20);}
    pfdm_controller_state(sample, side, wanted_buttons, wanted_trigger, wanted_sx, wanted_sy, 0);
    if(__atomic_load_n((unsigned*)(states+12),__ATOMIC_ACQUIRE)==se){memcpy(slot,sample,24);memcpy(state_last[i],sample,24);state_changed[i]=true;statewrites++;}
   }
  }
  if(pressed!=edge){readback=false;printf("TRIGGER_EDGE t=%.6f pressed=%d\n",t,pressed);edge=pressed;}
  if(pulse&&pressed&&!readback&&getstate){unsigned char value[64]={};int rc=getstate(side,value);printf("STATE_READBACK side=%d rc=%d buttons=%u touches=%u trigger=%g active=%d\n",side,rc,*(unsigned*)value,*(unsigned*)(value+4),*(float*)(value+8),active?active():-999);readback=true;}
  if(activate&&!pulse&&!readback&&t>3.1){printf("ACTIVE_READBACK active=%d no_state_writes=1\n",active?active():-999);readback=true;}
  usleep(100);
 }
 restore();printf("PAYLOAD_RESTORED writes=%u state_writes=%u skipped=%u counters_untouched=1\n",writes,statewrites,skips);if(activate){int final=active();printf("POLICY_AFTER active=%d baseline=%d\n",final,misc_original_active);if(final!=misc_original_active)return 6;}alarm(0);puts("RESTORED");return 0;
}
