// Offline fixtures: no window, monitor, GPU, OpenVR DLL or target pins.
static std::vector<std::wstring> fixtureArgs(const fs::path& output,const std::wstring& token){
  return {L"probe",L"--supervise-realtime",L"--execute",L"--pins",L"C:\\OfflineFixture\\never-read.txt",L"--output",output.wstring(),L"--stop-file",(output/L"stop.request").wstring(),L"--display-bounds",L"0,0,1280,720",L"--run-policy",L"session",L"--session-token",token,L"--gui-pid",std::to_wstring(GetCurrentProcessId()),L"--gui-creation",std::to_wstring(processCreation(GetCurrentProcess())),L"--gui-image",ownImage().wstring()};
}
static RealtimeOptions parseFixtureArgs(std::vector<std::wstring> args,bool worker=false){std::vector<wchar_t*> ptrs;for(auto& a:args)ptrs.push_back(a.data());return parseRealtimeOptions(int(ptrs.size()),ptrs.data(),worker);}
static int sessionContractTests(){
  unsigned count=0;auto expect=[&](bool v,const char* name){if(!v)throw std::runtime_error(std::string("Session pure check failed: ")+name);count++;};
  auto rejects=[](auto fn){try{fn();return false;}catch(const std::exception&){return true;}};
  expect(validSessionToken(L"01234567-89ab-4cde-8fab-0123456789ab"),"canonical lowercase token");
  expect(!validSessionToken(L"01234567-89AB-4cde-8fab-0123456789ab"),"uppercase refused");
  expect(!validSessionToken(L"{01234567-89ab-4cde-8fab-0123456789ab}"),"braces refused");
  expect(!validSessionToken(L"0123456789ab-4cde-8fab-0123456789ab"),"missing dash refused");
  expect(eventName(L"01234567-89ab-4cde-8fab-0123456789ab",L"stop")==L"Local\\PFDM.PCVR.01234567-89ab-4cde-8fab-0123456789ab.stop","exact event name");
  LeaseModel start(100);start.poll(5000,true,true,false,false,false);expect(start.phase==LeasePhase::Starting,"startup not worker5s");
  start.poll(9900,true,true,false,false,false);start.poll(14700,true,true,false,false,false);start.poll(15100,true,false,true,true,false);
  expect(start.phase==LeasePhase::Stopping&&start.reason=="startup_deadline_15s","late READY cannot revive expired startup");
  LeaseModel running(0);running.poll(100,true,true,true,true,false);expect(running.phase==LeasePhase::Running&&running.lastProgress==100,"READY starts progress lease");
  for(ULONGLONG t=1000;t<=600000;t+=1000)running.poll(t,true,true,true,true,false);
  expect(running.phase==LeasePhase::Running,"healthy leases beyond120s and15s");
  running.poll(601000,true,true,true,false,false);running.poll(602000,true,true,true,false,false);running.poll(603000,true,true,true,false,false);running.poll(604000,true,true,true,false,false);
  running.poll(605000,true,true,true,true,false);expect(running.phase==LeasePhase::Stopping&&running.reason=="worker_progress_expired_5s","GUI cannot mask blocked worker; late pulse refused");
  ULONGLONG stopEnd=running.stopDeadline;running.poll(606000,true,true,true,true,false);running.stop(606500,"again",false);
  expect(running.stopDeadline==stopEnd&&!running.hardExpired(stopEnd-1)&&running.hardExpired(stopEnd),"absolute3s grace cannot extend");
  LeaseModel gui(0);gui.poll(5000,true,true,false,false,false);expect(gui.failure&&gui.reason=="gui_heartbeat_expired_5s","late old heartbeat cannot revive GUI lease");
  LeaseModel dead(0);dead.poll(1,false,true,true,true,false);expect(dead.failure&&dead.reason=="gui_exited_or_identity_changed","GUI death stops even queued heartbeat");
  LeaseModel normal(0);normal.poll(100,true,true,false,false,true);expect(!normal.failure&&normal.phase==LeasePhase::Stopping,"stop during Starting");
  normal.poll(200,true,true,true,true,false);expect(normal.phase==LeasePhase::Stopping&&normal.stopDeadline==3100,"READY after Stop ignored");
  FrameIndices indices;for(uint32_t i=0;i<100000;i++)expect(indices.observe(i),"forward O1 transition");
  expect(indices.forwardTransitions==99999&&indices.observations==100000&&sizeof(indices)<=80,"no10000 cap; bounded statistics");
  FrameIndices wrap;wrap.observe(0xfffffffeU);wrap.observe(1);expect(wrap.wrapForward==1&&wrap.forwardTransitions==1,"wrap transitions not global cardinality");
  // Parser fixtures use fixed synthetic identity values; never query a process.
  std::vector<std::wstring> args{L"probe",L"--supervise-realtime",L"--execute",L"--pins",L"C:\\OfflineFixture\\never-read.txt",L"--output",L"C:\\OfflineFixture\\new",L"--stop-file",L"C:\\OfflineFixture\\new\\stop.request",L"--display-bounds",L"0,0,1280,720",L"--run-policy",L"session",L"--session-token",L"01234567-89ab-4cde-8fab-0123456789ab",L"--gui-pid",L"123",L"--gui-creation",L"456",L"--gui-image",L"C:\\OfflineFixture\\gui.exe"};
  expect(parseFixtureArgs(args).policy==RunPolicy::SessionLease,"session parser");
  auto bad=args;bad.push_back(L"--seconds");bad.push_back(L"30");expect(rejects([&]{parseFixtureArgs(bad);}),"session seconds refused");
  bad=args;bad[12]=L"preview";expect(rejects([&]{parseFixtureArgs(bad);}),"preview with GUI opts refused");
  bad=args;bad[14]=L"old-token";expect(rejects([&]{parseFixtureArgs(bad);}),"invalid token refused");
  bad=args;bad[16]=L"0";expect(rejects([&]{parseFixtureArgs(bad);}),"zero GUI PID refused");
  bad=args;bad[18]=L"0";expect(rejects([&]{parseFixtureArgs(bad);}),"zero GUI FILETIME refused");
  bad=args;bad[20]=L"relative.exe";expect(rejects([&]{parseFixtureArgs(bad);}),"relative GUI image refused");
  std::cout<<"{\"passed\":true,\"checks\":"<<count<<",\"scope\":\"pure state/lease/options/index tests; no process/GUI/window/GPU/runtime queries\"}\n";return 0;
}
static std::wstring newOfflineToken(){
  std::array<uint8_t,16> b{};if(BCryptGenRandom(nullptr,b.data(),ULONG(b.size()),BCRYPT_USE_SYSTEM_PREFERRED_RNG)<0)throw std::runtime_error("Fixture random GUID failed");
  b[6]=uint8_t((b[6]&15)|0x40);b[8]=uint8_t((b[8]&63)|0x80);std::wostringstream s;s<<std::hex<<std::setfill(L'0');
  for(size_t i=0;i<b.size();i++){if(i==4||i==6||i==8||i==10)s<<L'-';s<<std::setw(2)<<unsigned(b[i]);}return s.str();
}
struct OfflineEvents {
  Handle heartbeat,stop,progress,ready,fullscreen;std::wstring token=newOfflineToken();
  explicit OfflineEvents(bool presentation=true){
    auto make=[&](Handle& h,const wchar_t* leaf,bool manual){h.value=CreateEventW(nullptr,manual,FALSE,eventName(token,leaf).c_str());DWORD error=GetLastError();if(!h.value||error==ERROR_ALREADY_EXISTS)throw std::runtime_error("Fixture event must be newly created");};
    make(heartbeat,L"heartbeat",false);make(stop,L"stop",true);make(progress,L"progress",false);make(ready,L"ready",true);if(presentation)make(fullscreen,L"fullscreen",false);
  }
};
static int presentationEventTests(){
  for(bool present:{false,true}){
    OfflineEvents events(present);auto o=parseFixtureArgs(fixtureArgs(fs::path(L"C:\\OfflineFixture\\unused"),events.token));SessionChannels channels(o,false);
    if(bool(channels.fullscreen.value)!=present)throw std::runtime_error("Optional presentation channel compatibility differs");
    if(present){signalEvent(events.fullscreen.value);if(!eventSignaled(channels.fullscreen.value)||eventSignaled(channels.fullscreen.value))throw std::runtime_error("Fullscreen request must be consumed once");}
  }
  std::cout<<"{\"passed\":true,\"legacy_host_without_presentation_event\":true,\"new_host_autoreset_event\":true,\"scope\":\"own process identity and local event objects only; no window/GPU/runtime/headset\"}\n";return 0;
}
static std::wstring commandOf(const std::vector<std::wstring>& args){std::wstring cmd;for(const auto& a:args){if(!cmd.empty())cmd+=L' ';cmd+=quoteArg(a);}return cmd;}
static int offlineSessionWorker(const RealtimeOptions& o,const std::wstring& mode){
  verifySupervisorIdentity(o.parentPid,o.parentCreation);if(hashFile(ownImage())!=o.selfHash)throw std::runtime_error("Offline helper self pin differs");
  createFreshDirectory(o.output);Journal journal(o.output/L"events.jsonl");journal.write("supervisor_guard_pass");RunControl control(o);bool ok=true;std::string error;
  try{
    control.checkpoint();if(mode==L"startup-blocked")Sleep(60000);
    control.madeReady();journal.write("offline_ready");
    if(mode==L"native-blocked")Sleep(60000);
    for(;;){control.checkpoint();control.madeProgress();if(mode==L"source-stale")control.observedSource(false);Sleep(10);}
  }catch(const RealtimeNormalStop&){control.beginStop("offline_stop");}
  catch(const std::exception& e){control.beginStop("offline_failure");ok=false;error=e.what();}
  if(mode==L"cleanup-blocked")Sleep(60000);
  std::ofstream f(o.output/L"worker.json",std::ios::binary);f<<"{\"passed\":"<<(ok?"true":"false")<<",\"error\":"<<json(error)<<",\"cleanup_confirmed\":true,\"scope\":\"own offline helper; no runtime/GPU/window\"}\n";f.close();if(!f)throw std::runtime_error("Fixture result write failed");return ok?0:1;
}
static int offlineSessionSupervisor(const RealtimeOptions& o,const std::wstring& mode,ULONGLONG entry){
  createFreshDirectory(o.output);Journal journal(o.output/L"supervisor-events.jsonl");SessionChannels channels(o,true);
  std::wstring cmd=quoteArg(ownImage().wstring())+L" --offline-session-worker --execute --pins "+quoteArg(o.pins.wstring())+L" --output "+quoteArg((o.output/L"worker").wstring())+
    L" --stop-file "+quoteArg(o.stopFile.wstring())+L" --display-bounds "+quoteArg(boundsText(o.bounds))+L" --self-sha256 "+wideUtf8(hashFile(ownImage()))+
    L" --parent-pid "+std::to_wstring(GetCurrentProcessId())+L" --parent-creation "+std::to_wstring(processCreation(GetCurrentProcess()))+L" --deadline-tick "+std::to_wstring(entry+15000)+sessionArguments(o)+L" --stub-mode "+mode;
  return superviseSessionWorker(cmd,o,journal,entry,channels);
}
static DWORD launchOfflineSupervisor(const fs::path& output,OfflineEvents& events,const std::wstring& mode,Handle& process){
  auto args=fixtureArgs(output,events.token);args[0]=ownImage().wstring();args[1]=L"--offline-session-supervisor";args.push_back(L"--stub-mode");args.push_back(mode);std::wstring cmd=commandOf(args);
  STARTUPINFOW si{};si.cb=sizeof(si);PROCESS_INFORMATION pi{};if(!CreateProcessW(ownImage().c_str(),cmd.data(),nullptr,nullptr,FALSE,CREATE_NO_WINDOW,nullptr,ownImage().parent_path().c_str(),&si,&pi))throw std::runtime_error("Cannot launch own offline supervisor");
  process.value=pi.hProcess;CloseHandle(pi.hThread);return pi.dwProcessId;
}
static int offlineFakeGuiExit(const fs::path& output){
  createFreshDirectory(output);OfflineEvents events;Handle supervisor;DWORD pid=launchOfflineSupervisor(output/L"supervisor",events,L"normal",supervisor);
  ULONGLONG start=GetTickCount64(),nextBeat=0;for(;;){
    if(eventSignaled(events.ready.value))break;ULONGLONG now=GetTickCount64();if(now-start>4000)throw std::runtime_error("Fake GUI READY timeout");
    if(now>=nextBeat){signalEvent(events.heartbeat.value);nextBeat=now+500;}Sleep(10);
  }
  std::ofstream handoff(output/L"own-supervisor.txt");handoff<<pid<<'\n'<<processCreation(supervisor.value)<<'\n';handoff.close();if(!handoff)throw std::runtime_error("Fake GUI handoff write failed");
  // Intentional GUI death without Stop; supervisor must notice its held GUI handle.
  return 0;
}
static int sessionSupervisionTests(const fs::path& output){
  createFreshDirectory(output);struct Case{const wchar_t* name;const wchar_t* mode;unsigned stopAt;unsigned heartbeatUntil;const char* reason;bool hard;bool pass;};
  const Case cases[]{
    {L"normal-stop",L"normal",1200,60000,"stop_event",false,true},
    {L"gui-heartbeat-lost",L"normal",60000,1200,"gui_heartbeat_expired_5s",false,false},
    {L"native-call-blocked",L"native-blocked",60000,60000,"worker_progress_expired_5s",true,false},
    {L"startup-blocked",L"startup-blocked",60000,60000,"startup_deadline_15s",true,false},
    {L"cleanup-blocked",L"cleanup-blocked",1200,60000,"stop_event",true,false},
    {L"source-stale",L"source-stale",60000,60000,"worker_failure",false,false}
  };
  std::ostringstream report;report<<"{\"passed\":true,\"scope\":\"owned fake GUI/events/supervisor/workers only; no target pins/window/GPU/OpenVR\",\"cases\":[";unsigned index=0;
  for(const auto& c:cases){
    OfflineEvents events;Handle supervisor;fs::path directory=output/c.name;launchOfflineSupervisor(directory,events,c.mode,supervisor);
    ULONGLONG start=GetTickCount64(),nextHeartbeat=0;bool stopped=false;
    for(;;){
      DWORD w=WaitForSingleObject(supervisor.value,20);if(w==WAIT_OBJECT_0)break;if(w!=WAIT_TIMEOUT)throw std::runtime_error("Fixture supervisor wait failed");
      ULONGLONG elapsed=GetTickCount64()-start;
      if(elapsed>=nextHeartbeat&&elapsed<c.heartbeatUntil){signalEvent(events.heartbeat.value);nextHeartbeat=elapsed+500;}
      if(!stopped&&elapsed>=c.stopAt){signalEvent(events.stop.value);stopped=true;}
      if(elapsed>22000){TerminateProcess(supervisor.value,127);WaitForSingleObject(supervisor.value,1000);throw std::runtime_error("Own fixture supervisor exceeded22s; job closes own child");}
    }
    DWORD code=STILL_ACTIVE;GetExitCodeProcess(supervisor.value,&code);std::ifstream f(directory/L"supervisor.json");std::string data((std::istreambuf_iterator<char>(f)),{});
    bool hard=data.find("\"hard_timeout\":true")!=std::string::npos,pass=data.rfind("{\"passed\":true,",0)==0;
    if(hard!=c.hard||pass!=c.pass||data.find(std::string("\"stop_reason\":\"")+c.reason+"\"")==std::string::npos||code!=DWORD(c.pass?0:c.hard?124:1))throw std::runtime_error("Offline session supervision result differs: "+utf8(c.name));
    if(index++)report<<',';report<<"{\"name\":"<<json(utf8(c.name))<<",\"exit_code\":"<<code<<",\"elapsed_ms\":"<<GetTickCount64()-start<<",\"hard_timeout\":"<<(hard?"true":"false")<<'}';
  }
  // Real current-process FILETIME mismatch and signalled stale objects are refused.
  OfflineEvents events;auto o=parseFixtureArgs(fixtureArgs(output/L"unused",events.token));bool rejected=false;
  o.gui.creation++;try{SessionChannels ch(o,false);}catch(const std::exception&){rejected=true;}if(!rejected)throw std::runtime_error("FILETIME reuse fixture accepted wrong owner");
  signalEvent(events.ready.value);Handle stale;launchOfflineSupervisor(output/L"stale-token",events,L"normal",stale);
  if(WaitForSingleObject(stale.value,4000)!=WAIT_OBJECT_0){TerminateProcess(stale.value,127);throw std::runtime_error("Stale-event fixture did not exit");}
  DWORD staleCode=0;GetExitCodeProcess(stale.value,&staleCode);if(staleCode==0||fs::exists(output/L"stale-token"/L"worker"))throw std::runtime_error("Stale READY/token accepted");
  fs::path deadDir=output/L"gui-death";std::wstring command=quoteArg(ownImage().wstring())+L" --offline-session-fake-gui --output "+quoteArg(deadDir.wstring());
  STARTUPINFOW si{};si.cb=sizeof(si);PROCESS_INFORMATION pi{};
  if(!CreateProcessW(ownImage().c_str(),command.data(),nullptr,nullptr,FALSE,CREATE_NO_WINDOW,nullptr,ownImage().parent_path().c_str(),&si,&pi))throw std::runtime_error("Cannot start owned fake GUI helper");
  Handle fakeGui(pi.hProcess),fakeThread(pi.hThread);
  if(WaitForSingleObject(fakeGui.value,6000)!=WAIT_OBJECT_0){TerminateProcess(fakeGui.value,127);throw std::runtime_error("Owned fake GUI helper timeout");}
  DWORD guiCode=1;GetExitCodeProcess(fakeGui.value,&guiCode);if(guiCode)throw std::runtime_error("Fake GUI helper failed before intentional exit");
  std::ifstream handoff(deadDir/L"own-supervisor.txt");DWORD supervisorPid=0;uint64_t creation=0;handoff>>supervisorPid>>creation;if(!handoff||!supervisorPid||!creation)throw std::runtime_error("Missing own supervisor handoff");
  Handle orphan(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|PROCESS_TERMINATE|SYNCHRONIZE,FALSE,supervisorPid));
  if(orphan.value){
    if(WaitForSingleObject(orphan.value,0)==WAIT_TIMEOUT){validateProcess(orphan.value,Pin{supervisorPid,creation,ownImage().wstring()});
      if(WaitForSingleObject(orphan.value,8000)!=WAIT_OBJECT_0){validateProcess(orphan.value,Pin{supervisorPid,creation,ownImage().wstring()});TerminateProcess(orphan.value,127);throw std::runtime_error("Own supervisor failed to stop after GUI death");}}
  }
  std::ifstream deadResult(deadDir/L"supervisor"/L"supervisor.json");std::string deadData((std::istreambuf_iterator<char>(deadResult)),{});
  if(deadData.find("\"stop_reason\":\"gui_exited_or_identity_changed\"")==std::string::npos||deadData.find("\"cleanup_confirmed\":true")==std::string::npos||deadData.rfind("{\"passed\":false,",0)!=0)throw std::runtime_error("GUI death did not produce expected stopped/cleanup evidence");
  report<<"],\"wrong_owner_filetime_refused\":true,\"stale_ready_token_refused_before_worker\":true,\"actual_gui_death_stopped_own_worker\":true}\n";std::ofstream f(output/L"session-supervision.json");f<<report.str();f.close();if(!f)throw std::runtime_error("Fixture report write failed");std::cout<<report.str();return 0;
}
