// Session policy and owned-process supervision. No OpenVR calls in this file.
enum class LeasePhase { Starting, Running, Stopping };
static const char* phaseName(LeasePhase p){return p==LeasePhase::Starting?"Starting":p==LeasePhase::Running?"Running":"Stopping";}
struct LeaseModel {
  LeasePhase phase=LeasePhase::Starting;ULONGLONG startingDeadline=0,lastGui=0,lastProgress=0,stopDeadline=0;
  bool failure=false;std::string reason;
  explicit LeaseModel(ULONGLONG entry):startingDeadline(entry+15000),lastGui(entry){}
  void stop(ULONGLONG now,const std::string& why,bool failed){
    failure=failure||failed;if(phase==LeasePhase::Stopping)return;
    phase=LeasePhase::Stopping;stopDeadline=now+3000;reason=why;
  }
  void poll(ULONGLONG now,bool guiAlive,bool heartbeat,bool ready,bool progress,bool stopSignal){
    if(phase==LeasePhase::Stopping)return;
    if(!guiAlive){stop(now,"gui_exited_or_identity_changed",true);return;}
    if(now-lastGui>=5000){stop(now,"gui_heartbeat_expired_5s",true);return;}
    if(heartbeat)lastGui=now;
    if(stopSignal){stop(now,"stop_event",false);return;}
    if(phase==LeasePhase::Starting){
      if(now>=startingDeadline){stop(now,"startup_deadline_15s",true);return;}
      if(ready){phase=LeasePhase::Running;lastProgress=now;}
    }
    if(phase==LeasePhase::Running){
      if(now-lastProgress>=5000){stop(now,"worker_progress_expired_5s",true);return;}
      if(progress)lastProgress=now;
    }
  }
  bool hardExpired(ULONGLONG now)const{return phase==LeasePhase::Stopping&&now>=stopDeadline;}
};
static bool eventSignaled(HANDLE event){
  DWORD s=WaitForSingleObject(event,0);if(s==WAIT_OBJECT_0)return true;if(s==WAIT_TIMEOUT)return false;
  throw std::runtime_error("Event wait failed");
}
static void signalEvent(HANDLE event){if(!SetEvent(event))throw std::runtime_error("Session event signal failed");}
struct SessionChannels {
  Handle heartbeat,stop,progress,ready,fullscreen,gui;Pin guiPin;
  explicit SessionChannels(const RealtimeOptions& o,bool supervisor):guiPin(o.gui){
    if(o.policy!=RunPolicy::SessionLease)throw std::runtime_error("Session channels require session policy");
    auto open=[&](Handle& h,const wchar_t* leaf){h.value=OpenEventW(SYNCHRONIZE|EVENT_MODIFY_STATE,FALSE,eventName(o.token,leaf).c_str());if(!h.value)throw std::runtime_error("GUI session event missing or access refused");};
    open(heartbeat,L"heartbeat");open(stop,L"stop");open(progress,L"progress");open(ready,L"ready");
    // Older session hosts have no presentation command. Their stop/identity/
    // heartbeat contract stays mandatory; only this new feature is optional.
    fullscreen.value=OpenEventW(SYNCHRONIZE|EVENT_MODIFY_STATE,FALSE,eventName(o.token,L"fullscreen").c_str());
    if(!fullscreen.value&&GetLastError()!=ERROR_FILE_NOT_FOUND)throw std::runtime_error("Presentation event access refused");
    gui.value=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,guiPin.pid);
    if(!gui.value)throw std::runtime_error("Cannot open GUI identity");validateGui();
    DWORD ownSession=MAXDWORD,guiSession=MAXDWORD;
    if(!ProcessIdToSessionId(GetCurrentProcessId(),&ownSession)||!ProcessIdToSessionId(guiPin.pid,&guiSession)||ownSession!=guiSession)
      throw std::runtime_error("GUI must be in the same Windows session");
    if(supervisor){
      if(actualParentPid()!=guiPin.pid)throw std::runtime_error("Session supervisor must be the direct child of the pinned GUI");
      if(eventSignaled(ready.value)||eventSignaled(progress.value)||eventSignaled(stop.value))throw std::runtime_error("Session control event already signalled; new token/objects required");
    }
  }
  void validateGui(){validateProcess(gui.value,guiPin);}
};
struct RealtimeNormalStop { const char* reason; };
struct RunControl {
  const RealtimeOptions& options;std::unique_ptr<SessionChannels> channels;
  LeasePhase phase=LeasePhase::Starting;ULONGLONG stopDeadline=0,lastProgress=0,lastAdvance=0;bool ready=false;
  explicit RunControl(const RealtimeOptions& o):options(o){if(session())channels=std::make_unique<SessionChannels>(o,false);}
  bool session()const{return options.policy==RunPolicy::SessionLease;}
  ULONGLONG deadline()const{
    if(phase==LeasePhase::Stopping)return stopDeadline;
    if(session()&&phase==LeasePhase::Running)return lastProgress+5000;
    return options.deadline;
  }
  void budget(unsigned reserve=0)const{ULONGLONG now=GetTickCount64(),end=deadline();if(now>=end||end-now<=reserve)throw std::runtime_error("RunPolicy stage budget expired");}
  void beginStop(const char* reason){
    (void)reason;if(phase==LeasePhase::Stopping)return;
    ULONGLONG now=GetTickCount64();phase=LeasePhase::Stopping;stopDeadline=now+3000;
    if(!session())stopDeadline=std::min(stopDeadline,options.deadline);
    if(channels)signalEvent(channels->stop.value);
  }
  const char* requestedStop(){
    if(channels&&eventSignaled(channels->stop.value))return "stop_event";
    if(stopRequested(options.stopFile))return "stop_file";
    if(!session()&&GetTickCount64()+1500>=options.deadline)return "normal_deadline_reserving_snapshot_and_cleanup";
    return nullptr;
  }
  void checkpoint(){if(auto reason=requestedStop()){beginStop(reason);throw RealtimeNormalStop{reason};}budget(500);}
  void madeReady(){
    if(ready)return;budget(500);ready=true;phase=LeasePhase::Running;lastProgress=lastAdvance=GetTickCount64();
    if(channels){signalEvent(channels->ready.value);signalEvent(channels->progress.value);}
  }
  void madeProgress(){
    if(!channels||!ready||phase!=LeasePhase::Running)return;ULONGLONG now=GetTickCount64();
    if(now-lastProgress>=500){signalEvent(channels->progress.value);lastProgress=now;}
  }
  void observedSource(bool advanced){
    if(!session()||!ready)return;ULONGLONG now=GetTickCount64();
    if(advanced)lastAdvance=now;
    else if(now-lastAdvance>=5000)throw std::runtime_error("source_frame_index_stale_5s: pinned VR source did not advance; physical HMD state unproven");
  }
};
static bool confirmedWorkerResult(const fs::path& path){
  std::ifstream f(path,std::ios::binary|std::ios::ate);if(!f)return false;auto n=f.tellg();if(n<=0||n>65536)return false;
  f.seekg(0);std::string text((std::istreambuf_iterator<char>(f)),{});
  return text.rfind("{\"passed\":",0)==0&&text.find("\"cleanup_confirmed\":true")!=std::string::npos;
}
static std::wstring sessionArguments(const RealtimeOptions& o){
  if(o.policy!=RunPolicy::SessionLease)return L" --run-policy preview";
  return L" --run-policy session --session-token "+o.token+L" --gui-pid "+std::to_wstring(o.gui.pid)+
    L" --gui-creation "+std::to_wstring(o.gui.creation)+L" --gui-image "+quoteArg(o.gui.image);
}
static int superviseSessionWorker(std::wstring command,const RealtimeOptions& options,Journal& journal,ULONGLONG entryTick,SessionChannels& channels){
  LeaseModel lease(entryTick);Handle job(CreateJobObjectW(nullptr,nullptr));if(!job.value)throw std::runtime_error("Cannot create own session job");
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_ACTIVE_PROCESS;limits.BasicLimitInformation.ActiveProcessLimit=1;
  if(!SetInformationJobObject(job.value,JobObjectExtendedLimitInformation,&limits,sizeof(limits)))throw std::runtime_error("Cannot configure own session job");
  deadlineCheck(lease.startingDeadline);STARTUPINFOW si{};si.cb=sizeof(si);PROCESS_INFORMATION pi{};
  if(!CreateProcessW(ownImage().c_str(),command.data(),nullptr,nullptr,FALSE,CREATE_NO_WINDOW|CREATE_SUSPENDED,nullptr,ownImage().parent_path().c_str(),&si,&pi))throw std::runtime_error("Cannot create own session worker");
  Handle child(pi.hProcess),thread(pi.hThread);Pin identity{pi.dwProcessId,processCreation(child.value),ownImage().wstring()};
  if(!AssignProcessToJobObject(job.value,child.value)){TerminateProcess(child.value,126);throw std::runtime_error("Session child could not join isolated job; terminated before resume");}
  journal.write("worker_created","\"pid\":"+std::to_string(identity.pid)+",\"creation_filetime\":"+json(std::to_string(identity.creation)));
  if(ResumeThread(thread.value)==DWORD(-1)){TerminateProcess(child.value,125);throw std::runtime_error("Cannot resume own session worker");}
  bool killed=false;ULONGLONG nextGuiCheck=0;bool guiAlive=true;LeasePhase logged=LeasePhase::Starting;
  for(;;){
    DWORD wait=WaitForSingleObject(child.value,50);if(wait==WAIT_OBJECT_0)break;if(wait!=WAIT_TIMEOUT)throw std::runtime_error("Session child wait failed");
    ULONGLONG now=GetTickCount64();
    if(now>=nextGuiCheck){try{channels.validateGui();}catch(const std::exception&){guiAlive=false;}nextGuiCheck=now+500;}
    bool hb=eventSignaled(channels.heartbeat.value),progress=eventSignaled(channels.progress.value);
    bool stop=eventSignaled(channels.stop.value)||stopRequested(options.stopFile);
    lease.poll(now,guiAlive,hb,eventSignaled(channels.ready.value),progress,stop);
    if(lease.phase!=logged){journal.write("session_state","\"state\":"+json(phaseName(lease.phase))+",\"reason\":"+json(lease.reason)+",\"stop_deadline_tick\":"+std::to_string(lease.stopDeadline));logged=lease.phase;}
    if(lease.phase==LeasePhase::Stopping)signalEvent(channels.stop.value);
    if(lease.hardExpired(now)){
      validateProcess(child.value,identity);journal.write("hard_timeout","\"cleanup_confirmed\":false,\"reason\":"+json(lease.reason));
      if(!TerminateProcess(child.value,124))throw std::runtime_error("Cannot terminate own verified blocked session worker");
      killed=true;WaitForSingleObject(child.value,1000);break;
    }
  }
  DWORD code=STILL_ACTIVE;if(!GetExitCodeProcess(child.value,&code))throw std::runtime_error("Cannot read own session worker exit");
  if(lease.reason.empty())lease.reason=code?"worker_failure":eventSignaled(channels.stop.value)?"stop_event":"worker_exit";
  bool cleanup=!killed&&code!=STILL_ACTIVE&&confirmedWorkerResult(options.output/L"worker"/L"worker.json");
  bool passed=!lease.failure&&!killed&&code==0&&cleanup;
  std::ofstream out(options.output/L"supervisor.json",std::ios::binary);
  out<<"{\"passed\":"<<(passed?"true":"false")<<",\"run_policy\":\"session\",\"worker_pid\":"<<identity.pid<<",\"worker_creation_filetime\":"<<json(std::to_string(identity.creation))
    <<",\"entry_tick\":"<<entryTick<<",\"end_tick\":"<<GetTickCount64()<<",\"hard_timeout\":"<<(killed?"true":"false")<<",\"cleanup_confirmed\":"<<(cleanup?"true":"false")
    <<",\"stop_reason\":"<<json(lease.reason)<<",\"worker_exit_code\":"<<code<<",\"gui_lease_ms\":5000,\"worker_progress_lease_ms\":5000,\"startup_budget_ms\":15000,\"stop_grace_ms\":3000}\n";
  out.close();if(!out)throw std::runtime_error("Cannot write session supervisor result");return passed?0:killed?124:1;
}
