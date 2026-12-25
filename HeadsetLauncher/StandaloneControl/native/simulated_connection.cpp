#include <dlfcn.h>
#include "controller_charge.h"
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
#include <signal.h>
#include <sys/wait.h>
#include <sys/system_properties.h>
#include <memory>
#include <unordered_map>
#include <string.h>
#include <time.h>
#include <stdlib.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <string>
static double last_client=0;static std::string commands;
static volatile sig_atomic_t done=0;static void sig(int){done=1;}static double now(){timespec t;clock_gettime(CLOCK_BOOTTIME,&t);return t.tv_sec+t.tv_nsec*1e-9;}
// The peer must keep its owned pipe alive. A lost PC, panel, or transport
// stops the connection independently of Python identity and cleanup paths.
static bool client_alive(){
 pollfd input={0,POLLIN,0};int n=poll(&input,1,0);
 if(n>0){char b[256];ssize_t got=::read(0,b,sizeof b);
  if(got<=0)return false;last_client=now();commands.append(b,(size_t)got);
  size_t e;while((e=commands.find('\n'))!=std::string::npos){auto line=commands.substr(0,e);commands.erase(0,e+1);if(line=="STOP"){return false;}}
  if(commands.size()>512)return false;
 }
 return now()-last_client<8;
}
static int execute(const char*path,const char*a=nullptr,const char*b=nullptr,const char*c=nullptr,const char*d=nullptr,const char*e=nullptr){
 pid_t child=fork();if(child==0){signal(SIGALRM,SIG_DFL);signal(SIGTERM,SIG_DFL);alarm(5);execl(path,path,a,b,c,d,e,(char*)0);_exit(127);}
 if(child<0)return-1;int status;while(waitpid(child,&status,0)<0)if(errno!=EINTR)return-2;
 return WIFEXITED(status)?WEXITSTATUS(status):128+WTERMSIG(status);
}
using Map=std::unordered_map<int,std::unique_ptr<unsigned char>>;
static unsigned char*find(Map&m,int k){auto i=m.find(k);return i==m.end()||!i->second?nullptr:*reinterpret_cast<unsigned char**>(i->second.get()+8);}
static bool read_once(Map&m,unsigned*ends,unsigned char*conn){int ix=0;for(int key:{1,2,4,5}){auto d=find(m,key);if(!d)return false;unsigned a=__atomic_load_n((unsigned*)(d+8),__ATOMIC_ACQUIRE),e=__atomic_load_n((unsigned*)(d+12),__ATOMIC_ACQUIRE);if(e-a>(key<=2?128u:8u))return false;ends[ix++]=e;}auto d=find(m,3);if(!d)return false;unsigned a=__atomic_load_n((unsigned*)(d+8),__ATOMIC_ACQUIRE),e=__atomic_load_n((unsigned*)(d+12),__ATOMIC_ACQUIRE);if(!e||e-a>8)return false;memcpy(conn,d+16+((e-1)&7)*8,8);return true;}
// An adopted controller may commit between the two index loads; one consistent reading is enough.
static bool read(Map&m,unsigned*ends,unsigned char*conn){for(int attempt=0;attempt<8;attempt++){if(read_once(m,ends,conn))return true;usleep(200);}return false;}
static int call(const char*action,const char*side="right"){pid_t p=fork();if(p==0){alarm(5);execl("/system/bin/dumpsys","dumpsys","android.yvr.trackingservice","-m","dataset","simulate",action,side,(char*)0);_exit(127);}if(p<0)return-1;int status=0;while(waitpid(p,&status,0)<0){if(errno!=EINTR)return -2;if(done)kill(p,SIGTERM);}return WIFEXITED(status)?WEXITSTATUS(status):128+WTERMSIG(status);}
static int orphan_cleanup(const char*exe,const char*stop,const char*serial,const char*hands){
int cleanup_rc=0;
{
 // Executing a fresh process avoids using inherited Binder threads after fork.
 int hr=execute(exe,"--restore-hands",hands,serial,"owned");
 int sr=execute("/system/bin/settings","put","system","xr_tracking_hand_enabled",hands);
 printf("ORPHAN_HANDS api_rc=%d setting_rc=%d target=%s\n",hr,sr,hands);cleanup_rc=hr||sr;
 const char*prefix="/data/local/tmp/pfdm-simulated-connection-";
 if(!strncmp(exe,prefix,strlen(prefix))){
  std::string id=exe+strlen(prefix);std::string marker="/data/local/tmp/pfdm-system-dialog-"+id+".owned";
  if(access(marker.c_str(),F_OK)==0){int ur=execute("/system/bin/pm","uninstall","pt.pfdm.systemdialogs");printf("ORPHAN_DIALOG_UNINSTALL rc=%d\n",ur);cleanup_rc|=ur;unlink(marker.c_str());}
  for(auto stem:{"pfdm-simulated-payload-","pfdm-simulated-payload-left-","pfdm-simulated-probe-"})unlink((std::string("/data/local/tmp/")+stem+id).c_str());
  unlink("/data/local/tmp/pfdm-standalone-controller");unlink(stop);unlink(exe);
 }
}
return cleanup_rc;
}
struct Cleanup{const char*exe,*stop,*serial,*hands;bool ran=false;int run(){if(ran)return 0;ran=true;return orphan_cleanup(exe,stop,serial,hands);}~Cleanup(){run();}};
// A controller resting on its charger may commit an occasional pose; the payload writer
// replaces those samples. Any active physical pose stream (e.g. a controller replugged while still
// awake, ~350 Hz) is rejected/aborted so simulated-payload never fights physical poses.
static bool moved(Map&m,const unsigned*at,unsigned*original,const unsigned*adopted,bool charge_known,PoseActivity*activity){
 for(int side=0;side<2;side++){
  if(!adopted[side]&&at[side]!=original[side])return true;
  if(adopted[side]&&adopted_pose_active(at[side],original[side],activity[side]))return true;
  if(state_moved(find(m,4+side),at[2+side],original[2+side],charge_known&&adopted[side]))return true;
 }
 return false;
}
int main(int argc,char**argv){setbuf(stdout,0);
 if(argc==5&&!strcmp(argv[1],"--restore-hands")){
  alarm(5);char serial[PROP_VALUE_MAX];__system_property_get("ro.serialno",serial);
  if(getuid()!=2000||strcmp(serial,argv[3])||(strcmp(argv[2],"0")&&strcmp(argv[2],"1")))return 2;
  void*lib=dlopen("/system/lib64/libtrackingclient.so",RTLD_NOW);auto hands=lib?(int(*)(bool,bool))dlsym(lib,"_Z21SetHandTrackingEnablebb"):nullptr;
  return hands?hands(!strcmp(argv[2],"1"),false):3;
 }
 if((argc!=5&&argc!=6)||(strcmp(argv[4],"0")&&strcmp(argv[4],"1")))return 2;bool both=argc==6&&!strcmp(argv[5],"both");if(argc==6&&!both)return 2;last_client=now();char*end=nullptr;long seconds=strtol(argv[2],&end,10);if(!end||*end||(seconds!=0&&(seconds<10||seconds>7200)))return 2;/* 0: no end by the clock. It still ends 8 s after the PC goes quiet, and the alarm, set again while it runs, ends a stuck one. */alarm(seconds?(unsigned)seconds+15:30);signal(SIGTERM,sig);signal(SIGINT,sig);signal(SIGALRM,sig);signal(SIGHUP,sig);signal(SIGPIPE,SIG_IGN);char ser[PROP_VALUE_MAX];__system_property_get("ro.serialno",ser);if(getuid()!=2000||strcmp(ser,argv[3]))return 2;Cleanup cleanup={argv[0],argv[1],argv[3],argv[4]};void*l=dlopen("/system/lib64/libtrackingclient.so",RTLD_NOW);if(!l)return 3;auto c=(int(*)(void*))dlsym(l,"_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_");auto ring=(unsigned char*)dlsym(l,"_ZZN12TrackingRing4instEvE9sInstance");unsigned char ci[64]={};if(!c||!ring||c(ci)||!(ring[0x50]&1))return 4;auto&m=*reinterpret_cast<Map*>(ring+0x28);unsigned original[4],at[4];unsigned char con[8];/* A physical controller changing state on its charger made one comparison fail; retry for 2 s. */bool consistent=false;for(int tries=0;tries<20&&!consistent;tries++){if(tries){usleep(100000);memset(ci,0,sizeof ci);if(c(ci))continue;}consistent=read(m,original,con)&&con[0]<=1&&con[1]<=1&&con[0]==ci[0]&&con[1]==ci[1];}if(!consistent){puts("REFUSED initial connection could not be read consistently");return 5;}
// A controller that is already connected (resting on its charger) is adopted, never disconnected here.
char firmware[PROP_VALUE_MAX]={};
__system_property_get("ro.build.display.id",firmware);
const bool charge_known=!strcmp(firmware,"D3_4.7.0.191");
const unsigned initial[2]={con[0],con[1]},expected[2]={con[0]||both?1u:0u,1u};const bool own_right=!initial[1],own_left=both&&!initial[0];printf("INITIAL conn=%u/%u\n",initial[0],initial[1]);
// Controller pose/state commit indices must remain still before service simulation: 0.5 s, and 0.5 s after the connect: a physical controller that is on commits
// poses many times a second, so a second of stillness already shows it is not writing.
PoseActivity pose_activity[2]={};
for(int i=0;i<10&&!done;i++){usleep(50000);if(!read(m,at,con)||con[0]!=initial[0]||con[1]!=initial[1]||moved(m,at,original,initial,charge_known,pose_activity)){printf("WRITER_ACTIVE sample=%d conn=%u/%u Lpose=%u>%u Rpose=%u>%u Lstate=%u>%u Rstate=%u>%u\n",i,con[0],con[1],original[0],at[0],original[1],at[1],original[2],at[2],original[3],at[3]);puts("REFUSED native controller writer/connection active");return 6;}}
if(done||!client_alive())return 7;printf("QUIET_CONFIRMED t=%.9f Lpose=%u Rpose=%u Lstate=%u Rstate=%u\n",now(),at[0],at[1],at[2],at[3]);int rc=0;if(own_right)rc|=call("connect");if(own_left)rc|=call("connect","left");printf("CONNECT_REQUEST t=%.9f rc=%d\n",now(),rc);bool quiet=read(m,original,con);double began=now();
// Simulation may commit one initial pose. There must not be a continuing physical writer afterwards.
usleep(200000);bool initial_valid=read(m,original,con);quiet=initial_valid&&con[0]==expected[0]&&con[1]==expected[1];
pose_activity[0].reset();pose_activity[1].reset();
printf("POST_CONNECT_BASELINE valid=%d conn=%u/%u expected=%u/1 Lpose=%u Rpose=%u Lstate=%u Rstate=%u\n",initial_valid,con[0],con[1],expected[0],original[0],original[1],original[2],original[3]);
for(int i=0;i<10&&quiet&&!done;i++){
 usleep(50000);bool valid=read(m,at,con);quiet=valid&&con[0]==expected[0]&&con[1]==expected[1]&&!moved(m,at,original,initial,charge_known,pose_activity);
 if(!quiet)printf("POST_CONNECT_REJECT sample=%d valid=%d conn=%u/%u expected=%u/1 Lpose=%u Rpose=%u Lstate=%u Rstate=%u\n",i,valid,con[0],con[1],expected[0],at[0],at[1],at[2],at[3]);
}
if(quiet&&!done){
// Notify already-running clients only after the service reports the simulated
// connection and the native writer is quiet. The subsequent app focus cycle
// belongs to the caller, so this helper never changes activities.
struct DeviceEvent{uint32_t type,pad;uint64_t time,reserved,device;};auto notify=(int(*)(void*,unsigned))dlsym(l,"_Z11NotifyEventP14EventHeaderTA_j");DeviceEvent event={2,0,(uint64_t)(now()*1e9),0,1};int nr=notify?notify(&event,sizeof event):-1;printf("INPUT_DEVICE_NOTIFICATION rc=%d device=1\n",nr);if(nr)quiet=false;
if(quiet)printf("READY_SIMULATED t=%.9f no_continuing_pose_state_writer=1\n",now());else puts("REJECTED input-device notification failed");while(quiet&&!done&&(!seconds||now()-began<seconds)){if(!seconds)alarm(30);if(!client_alive())break;if(access(argv[1],F_OK)==0)break;if(!read(m,at,con)||con[0]!=expected[0]||con[1]!=expected[1]||moved(m,at,original,initial,charge_known,pose_activity)){puts("WRITER_OR_CONNECTION_CHANGED abort simulation");quiet=false;break;}usleep(50000);}}else puts("REJECTED_AFTER_CONNECT writer resumed or connection differs; no publisher permitted");
int stopfd=open(argv[1],O_CREAT|O_WRONLY,0600);if(stopfd>=0)close(stopfd);int dr=0;if(own_right)dr|=call("disconnect");if(own_left)dr|=call("disconnect","left");printf("DISCONNECT_REQUEST t=%.9f rc=%d\n",now(),dr);usleep(200000);
int cleanup_rc=cleanup.run();
bool valid=read(m,at,con);printf("FINAL t=%.9f valid=%d conn=%u/%u\n",now(),valid,con[0],con[1]);return quiet&&dr==0&&!cleanup_rc&&valid&&con[0]==initial[0]&&con[1]==initial[1]?0:8;}
