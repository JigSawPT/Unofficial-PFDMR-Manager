// Live code is inert unless the CLI explicitly selects --supervise-live --execute.
#include <bcrypt.h>
#include <map>
#include <cmath>
#include <tlhelp32.h>
#pragma comment(lib,"bcrypt.lib")
// Only for --verify-installed-files, a check by hand. A session uses the SteamVR that is running, wherever its library is.
static constexpr wchar_t kUsualOpenVrDll[] = L"C:\\Program Files (x86)\\Steam\\steamapps\\common\\SteamVR\\bin\\win64\\openvr_api.dll";
static constexpr char kHeaderHash[] = "3D32D8EB5BCBE2E250610123AEE8142C68F0E7D4DA823F87513B6A2A333078D7";
static constexpr char kCppHeaderHash[] = "1E6ED57199896CC1F7C5484E50FA18955E97BE15BE690BEB28D998C877EAD7FD";
static constexpr uint64_t kFreshPinTicks = 120ULL*10000000ULL;
struct Handle {
  HANDLE value=nullptr;
  Handle()=default; explicit Handle(HANDLE h):value(h){}
  ~Handle(){if(value&&value!=INVALID_HANDLE_VALUE)CloseHandle(value);}
  Handle(const Handle&)=delete; Handle& operator=(const Handle&)=delete;
};
static uint64_t ftValue(const FILETIME& f){return(uint64_t(f.dwHighDateTime)<<32)|f.dwLowDateTime;}
static uint64_t utcFileTime(){FILETIME f{};GetSystemTimeAsFileTime(&f);return ftValue(f);}
static uint64_t decimal(const std::wstring& text) {
  if(text.empty()||text.size()>20)throw std::runtime_error("Invalid unsigned decimal integer");
  uint64_t n=0;
  for(wchar_t c:text){if(c<L'0'||c>L'9'||n>(UINT64_MAX-uint64_t(c-L'0'))/10)throw std::runtime_error("Invalid/overflow decimal integer");n=n*10+uint64_t(c-L'0');}
  return n;
}
static std::wstring wideUtf8(const std::string& text){
  if(text.empty())return L"";
  int n=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text.data(),int(text.size()),nullptr,0);
  if(n<=0)throw std::runtime_error("Invalid UTF-8 input");
  std::wstring w(size_t(n),L'\0');MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,text.data(),int(text.size()),w.data(),n);return w;
}
static std::string hashBytes(const uint8_t* data,size_t size){
  BCRYPT_ALG_HANDLE alg=nullptr;BCRYPT_HASH_HANDLE hash=nullptr;
  if(BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0)throw std::runtime_error("BCryptOpenAlgorithmProvider failed");
  struct Guard{BCRYPT_ALG_HANDLE* a;BCRYPT_HASH_HANDLE* h;~Guard(){if(*h)BCryptDestroyHash(*h);if(*a)BCryptCloseAlgorithmProvider(*a,0);}}guard{&alg,&hash};
  DWORD length=0,written=0;
  if(BCryptGetProperty(alg,BCRYPT_OBJECT_LENGTH,reinterpret_cast<PUCHAR>(&length),sizeof(length),&written,0)<0)throw std::runtime_error("BCrypt property failed");
  std::vector<uint8_t> object(length);std::array<uint8_t,32> digest{};
  if(BCryptCreateHash(alg,&hash,object.data(),length,nullptr,0,0)<0)throw std::runtime_error("BCryptCreateHash failed");
  while(size){ULONG chunk=ULONG(std::min<size_t>(size,1ULL<<30));if(BCryptHashData(hash,const_cast<PUCHAR>(data),chunk,0)<0)throw std::runtime_error("BCryptHashData failed");data+=chunk;size-=chunk;}
  if(BCryptFinishHash(hash,digest.data(),DWORD(digest.size()),0)<0)throw std::runtime_error("BCryptFinishHash failed");
  std::ostringstream s;s<<std::hex<<std::uppercase<<std::setfill('0');for(auto b:digest)s<<std::setw(2)<<unsigned(b);return s.str();
}
static std::string hashFile(const fs::path& p){
  std::ifstream in(p,std::ios::binary|std::ios::ate);if(!in)throw std::runtime_error("Cannot open pinned file for hash: "+utf8(p.c_str()));
  auto length=in.tellg();if(length<0||length>64*1024*1024)throw std::runtime_error("Pinned file outside 64 MiB bound");
  std::vector<uint8_t> data(static_cast<size_t>(length));in.seekg(0);in.read(reinterpret_cast<char*>(data.data()),std::streamsize(data.size()));
  if(!in)throw std::runtime_error("Incomplete pinned file read");return hashBytes(data.data(),data.size());
}
static fs::path ownImage(){std::array<wchar_t,32768>b{};DWORD n=GetModuleFileNameW(nullptr,b.data(),DWORD(b.size()));if(!n||n>=b.size())throw std::runtime_error("Cannot resolve own image");return fs::path(b.data());}
static void deadlineCheck(ULONGLONG deadline){if(GetTickCount64()>=deadline)throw std::runtime_error("Absolute live deadline reached");}
static void createFreshDirectory(const fs::path& path){
  if(!path.is_absolute())throw std::runtime_error("Output directory must be absolute");
  fs::create_directories(path.parent_path());
  if(!fs::create_directory(path))throw std::runtime_error("Output directory exists; atomic creation refused");
}
struct Pin{DWORD pid=0;uint64_t creation=0;std::wstring image;};
struct Pins{uint64_t captured=0;Pin server,compositor,game;};
static Pins parsePins(const std::string& text){
  if(text.size()>32768||text.find('\0')!=std::string::npos)throw std::runtime_error("Pin file excessive or contains NUL");
  std::map<std::string,std::wstring> values;std::istringstream lines(text);std::string line;
  while(std::getline(lines,line)){
    if(!line.empty()&&line.back()=='\r')line.pop_back();if(line.empty())continue;
    auto equal=line.find('=');if(equal==std::string::npos||equal==0||equal+1==line.size())throw std::runtime_error("Invalid pin line");
    std::string key=line.substr(0,equal);if(!values.emplace(key,wideUtf8(line.substr(equal+1))).second)throw std::runtime_error("Duplicate pin key");
  }
  if(values.size()!=10)throw std::runtime_error("Pin file requires exactly ten keys");
  auto get=[&](const std::string& key){auto i=values.find(key);if(i==values.end())throw std::runtime_error("Missing pin key "+key);return i->second;};
  Pins p;p.captured=decimal(get("captured_filetime"));
  auto read=[&](const std::string& prefix){
    Pin pin;uint64_t pid=decimal(get(prefix+".pid"));if(!pid||pid>MAXDWORD)throw std::runtime_error("PID outside valid range");
    pin.pid=DWORD(pid);pin.creation=decimal(get(prefix+".creation_filetime"));pin.image=get(prefix+".image");
    fs::path image(pin.image);if(!pin.creation||!image.is_absolute()||pin.image.rfind(L"\\\\",0)==0||image.extension()!=L".exe")throw std::runtime_error("Pin image/creation is invalid");
    return pin;
  };
  p.server=read("vrserver");p.compositor=read("vrcompositor");p.game=read("game");
  if(p.server.pid==p.compositor.pid||p.server.pid==p.game.pid||p.compositor.pid==p.game.pid)throw std::runtime_error("Process pins must have distinct PIDs");
  fs::path server(p.server.image),compositor(p.compositor.image),bin=server.parent_path();
  if(_wcsicmp(server.filename().c_str(),L"vrserver.exe")||_wcsicmp(compositor.filename().c_str(),L"vrcompositor.exe")||
     _wcsicmp(compositor.parent_path().c_str(),bin.c_str())||_wcsicmp(bin.filename().c_str(),L"win64")||
     _wcsicmp(bin.parent_path().filename().c_str(),L"bin"))throw std::runtime_error("SteamVR's server and compositor are not in one SteamVR bin/win64 folder");
  return p;
}
// The OpenVR library of the SteamVR the pins name. It is loaded only after Valve's signature on it is checked.
static fs::path openVrLibrary(const Pins& p){return fs::path(p.server.image).parent_path()/L"openvr_api.dll";}
static void validateFresh(const Pins& p,uint64_t now){if(!p.captured||p.captured>now||now-p.captured>kFreshPinTicks)throw std::runtime_error("Pins stale (>120 s), zero, or future-dated");}
static Pins loadPins(const fs::path& path){
  std::ifstream in(path,std::ios::binary|std::ios::ate);if(!in)throw std::runtime_error("Cannot open pin file");auto length=in.tellg();
  if(length<0||length>32768)throw std::runtime_error("Pin file exceeds limit");in.seekg(0);std::string text((std::istreambuf_iterator<char>(in)),{});
  Pins p=parsePins(text);validateFresh(p,utcFileTime());return p;
}
static uint64_t processCreation(HANDLE h){FILETIME c{},e{},k{},u{};if(!GetProcessTimes(h,&c,&e,&k,&u))throw std::runtime_error("GetProcessTimes failed");return ftValue(c);}
static DWORD actualParentPid(){
  Handle snapshot(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS,0));
  if(snapshot.value==INVALID_HANDLE_VALUE)throw std::runtime_error("Cannot query own actual parent");
  PROCESSENTRY32W entry{};entry.dwSize=sizeof(entry);
  if(Process32FirstW(snapshot.value,&entry))do{if(entry.th32ProcessID==GetCurrentProcessId())return entry.th32ParentProcessID;}while(Process32NextW(snapshot.value,&entry));
  throw std::runtime_error("Own process absent from parent snapshot");
}
static std::wstring processImage(HANDLE h){std::array<wchar_t,32768>b{};DWORD n=DWORD(b.size());if(!QueryFullProcessImageNameW(h,0,b.data(),&n))throw std::runtime_error("QueryFullProcessImageNameW failed");return std::wstring(b.data(),n);}
static void validateProcess(HANDLE h,const Pin& p){
  if(WaitForSingleObject(h,0)!=WAIT_TIMEOUT||processCreation(h)!=p.creation||_wcsicmp(processImage(h).c_str(),p.image.c_str()))throw std::runtime_error("Process pin changed/exited or image differs");
}
struct ProcessPins{
  Handle server,compositor,game;Pins values;
  explicit ProcessPins(const Pins& p):server(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,p.server.pid)),compositor(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,p.compositor.pid)),game(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,p.game.pid)),values(p){
    if(!server.value||!compositor.value||!game.value)throw std::runtime_error("Cannot open process pins read-only");validate();
  }
  void validate(){validateProcess(server.value,values.server);validateProcess(compositor.value,values.compositor);validateProcess(game.value,values.game);}
};
#include "openvr-library-trust.inl"
static void checkPinnedFiles(const std::string& expectedSelf,const fs::path& library){
  fs::path image=ownImage();fs::path header=image.parent_path().parent_path()/L"third_party"/L"openvr"/L"openvr_capi.h";
  if(hashFile(header)!=kHeaderHash||hashFile(header.parent_path()/L"openvr.h")!=kCppHeaderHash)throw std::runtime_error("Pinned OpenVR header SHA256 mismatch");
  verifyValveLibrary(library,library.parent_path().parent_path().parent_path());
  if(hashFile(image)!=expectedSelf)throw std::runtime_error("Worker self-image SHA256 differs from supervisor pin");
}
struct Journal{
  std::ofstream out;fs::path path;uint64_t bytes=0;
  explicit Journal(const fs::path& p):out(p,std::ios::binary),path(p){if(!out)throw std::runtime_error("Cannot create journal");}
  void write(const std::string& stage,const std::string& fields=""){
    std::string line="{\"tick_ms\":"+std::to_string(GetTickCount64())+",\"stage\":"+json(stage)+(fields.empty()?"":","+fields)+"}\n";
    if(line.size()>65536)throw std::runtime_error("Journal record exceeds64KiB");
    if(bytes+line.size()>2*1024*1024){
      out.close();fs::path previous=path;previous+=L".previous";if(fs::exists(previous))fs::remove(previous);fs::rename(path,previous);
      out.open(path,std::ios::binary);if(!out)throw std::runtime_error("Cannot rotate owned journal");bytes=0;
    }
    out<<line;out.flush();if(!out)throw std::runtime_error("Journal write failed");bytes+=line.size();
  }
};
static std::string descJson(const D3D11_TEXTURE2D_DESC& d,const D3D11_SHADER_RESOURCE_VIEW_DESC& s){
  std::ostringstream o;o<<"{\"width\":"<<d.Width<<",\"height\":"<<d.Height<<",\"texture_format\":"<<d.Format<<",\"mips\":"<<d.MipLevels<<",\"array\":"<<d.ArraySize<<",\"samples\":"<<d.SampleDesc.Count<<",\"sample_quality\":"<<d.SampleDesc.Quality<<",\"srv_format\":"<<s.Format<<",\"srv_dimension\":"<<s.ViewDimension<<",\"srv_most_mip\":"<<s.Texture2D.MostDetailedMip<<",\"srv_mips\":"<<s.Texture2D.MipLevels<<'}';return o.str();
}
static void validateTextureDesc(const D3D11_TEXTURE2D_DESC& d,const D3D11_SHADER_RESOURCE_VIEW_DESC& s){
  if(!d.Width||!d.Height||d.Width>8192||d.Height>8192||uint64_t(d.Width)*d.Height*8>512ULL*1024*1024)throw std::runtime_error("Mirror dimensions exceed limits");
  if(d.MipLevels!=1||d.ArraySize!=1||d.SampleDesc.Count!=1||d.SampleDesc.Quality!=0||s.ViewDimension!=D3D11_SRV_DIMENSION_TEXTURE2D||s.Texture2D.MostDetailedMip!=0||s.Texture2D.MipLevels!=1)throw std::runtime_error("Unsupported mirror array/MSAA/mip/SRV dimension");
  bool exactUnorm=(s.Format==DXGI_FORMAT_R8G8B8A8_UNORM||s.Format==DXGI_FORMAT_B8G8R8A8_UNORM)&&d.Format==s.Format;
  bool exactObservedSrgb=d.Format==DXGI_FORMAT_R8G8B8A8_TYPELESS&&s.Format==DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
  if(!exactUnorm&&!exactObservedSrgb)throw std::runtime_error("Format pair refused; only exact RGBA8/BGRA8 UNORM or observed texture27/SRV29 accepted");
}
static D3D11_TEXTURE2D_DESC inspectMirror(ID3D11ShaderResourceView* srv,Journal& journal,int eye){
  D3D11_SHADER_RESOURCE_VIEW_DESC sd{};srv->GetDesc(&sd);ComPtr<ID3D11Resource> resource;srv->GetResource(&resource);
  if(!resource)throw std::runtime_error("SRV GetResource returned null");ComPtr<ID3D11Texture2D> tex;HRESULT hr=resource.As(&tex);
  if(FAILED(hr)){journal.write("mirror_desc_rejected","\"eye\":"+std::to_string(eye)+",\"srv_dimension\":"+std::to_string(sd.ViewDimension));check(hr,"Mirror resource is not Texture2D");}
  D3D11_TEXTURE2D_DESC d{};tex->GetDesc(&d);journal.write("mirror_desc","\"eye\":"+std::to_string(eye)+",\"desc\":"+descJson(d,sd));validateTextureDesc(d,sd);return d;
}
struct Runtime{
  HMODULE dll=nullptr;bool initialized=false,shutdownCompleted=false;VR_IVRCompositor_FnTable* compositor=nullptr;
  using Shutdown=void(__cdecl*)();Shutdown shutdown=nullptr;
  std::array<ID3D11ShaderResourceView*,2> mirrors{nullptr,nullptr};unsigned released=0;
  void cleanup(){
    if(compositor)for(auto& srv:mirrors)if(srv){compositor->ReleaseMirrorTextureD3D11(srv);srv=nullptr;released++;}
    if(initialized){shutdown();initialized=false;shutdownCompleted=true;}if(dll){FreeLibrary(dll);dll=nullptr;}
  }
  ~Runtime(){cleanup();}
};
static void gpuCompleteLive(ID3D11DeviceContext* context,ID3D11Query* query,ULONGLONG deadline){
  context->End(query);context->Flush();ULONGLONG localDeadline=std::min(deadline,GetTickCount64()+1500);
  for(;;){BOOL done=FALSE;HRESULT hr=context->GetData(query,&done,sizeof(done),D3D11_ASYNC_GETDATA_DONOTFLUSH);check(hr,"Live own EVENT query");if(hr==S_OK&&done)return;deadlineCheck(localDeadline);Sleep(1);}
}
static std::string timingJson(VR_IVRCompositor_FnTable* c,DWORD game){
  uint32_t focus=c->GetCurrentSceneFocusProcess(),renderer=c->GetLastFrameRenderer();
  if(focus!=game||renderer!=game)throw std::runtime_error("Scene focus/last renderer differs from pinned game PID (focus="+std::to_string(focus)+", renderer="+std::to_string(renderer)+")");
  Compositor_FrameTiming t{};t.m_nSize=sizeof(t);if(!c->GetFrameTiming(&t,0))throw std::runtime_error("GetFrameTiming failed");
  if(!std::isfinite(t.m_flSystemTimeInSeconds))throw std::runtime_error("Non-finite frame timing");
  std::ostringstream o;o<<std::setprecision(17)<<"{\"focus_pid\":"<<focus<<",\"renderer_pid\":"<<renderer<<",\"frame_index\":"<<t.m_nFrameIndex<<",\"system_time_seconds\":"<<t.m_flSystemTimeInSeconds<<",\"num_frame_presents\":"<<t.m_nNumFramePresents<<",\"num_dropped\":"<<t.m_nNumDroppedFrames<<",\"num_mispresented\":"<<t.m_nNumMisPresented<<",\"struct_bytes\":"<<sizeof(t)<<'}';return o.str();
}
template<size_t Rows,size_t Cols>static std::string matrixJson(const float(&m)[Rows][Cols]){
  std::ostringstream o;o<<std::setprecision(9)<<'[';for(size_t r=0;r<Rows;r++){if(r)o<<',';o<<'[';for(size_t c=0;c<Cols;c++){if(!std::isfinite(m[r][c]))throw std::runtime_error("Non-finite matrix element");if(c)o<<',';o<<m[r][c];}o<<']';}o<<']';return o.str();
}
static std::string projectionJson(VR_IVRSystem_FnTable* system){
  std::ostringstream o;o<<std::setprecision(9)<<'[';for(int eye=0;eye<2;eye++){
    if(eye)o<<',';float l=0,r=0,t=0,b=0;system->GetProjectionRaw(EVREye(eye),&l,&r,&t,&b);if(!std::isfinite(l)||!std::isfinite(r)||!std::isfinite(t)||!std::isfinite(b))throw std::runtime_error("Non-finite raw projection");
    auto m=system->GetProjectionMatrix(EVREye(eye),0.1f,100.f);auto e=system->GetEyeToHeadTransform(EVREye(eye));o<<"{\"eye\":"<<eye<<",\"raw\":["<<l<<','<<r<<','<<t<<','<<b<<"],\"near\":0.1,\"far\":100,\"projection\":"<<matrixJson(m.m)<<",\"eye_to_head\":"<<matrixJson(e.m)<<'}';
  }o<<']';return o.str();
}
struct LiveOptions{fs::path pins,output;unsigned seconds=10;bool execute=false;std::string selfHash;DWORD parentPid=0;uint64_t parentCreation=0;ULONGLONG deadline=0;};
static std::wstring quoteArg(const std::wstring& text){
  std::wstring o=L"\"";size_t slashes=0;for(wchar_t c:text){if(c==L'\\'){slashes++;continue;}if(c==L'\"'){o.append(slashes*2+1,L'\\');o+=c;slashes=0;continue;}o.append(slashes,L'\\');slashes=0;o+=c;}o.append(slashes*2,L'\\');return o+L'\"';
}
static void verifySupervisorIdentity(DWORD parentPid,uint64_t parentCreation){
  BOOL inJob=FALSE;if(!IsProcessInJob(GetCurrentProcess(),nullptr,&inJob)||!inJob)throw std::runtime_error("Worker requires native supervisor job");
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION jobLimits{};
  if(!QueryInformationJobObject(nullptr,JobObjectExtendedLimitInformation,&jobLimits,sizeof(jobLimits),nullptr)||
     (jobLimits.BasicLimitInformation.LimitFlags&(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_ACTIVE_PROCESS))!=(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_ACTIVE_PROCESS)||
     jobLimits.BasicLimitInformation.ActiveProcessLimit!=1)throw std::runtime_error("Worker job limits differ from native supervisor contract");
  if(actualParentPid()!=parentPid)throw std::runtime_error("Worker actual parent differs from supervisor pin");
  Handle parent(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,parentPid));
  if(!parent.value)throw std::runtime_error("Cannot open supervisor identity");
  validateProcess(parent.value,Pin{parentPid,parentCreation,ownImage().wstring()});
}
static int superviseOwnWorker(std::wstring command,const fs::path& output,Journal& journal,ULONGLONG entryTick,ULONGLONG deadline){
  Handle job(CreateJobObjectW(nullptr,nullptr));if(!job.value)throw std::runtime_error("Cannot create own-worker job");
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
  limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
  limits.BasicLimitInformation.ActiveProcessLimit=1;
  if(!SetInformationJobObject(job.value,JobObjectExtendedLimitInformation,&limits,sizeof(limits)))throw std::runtime_error("Cannot configure own-worker job");
  STARTUPINFOW si{};si.cb=sizeof(si);PROCESS_INFORMATION pi{};
  deadlineCheck(deadline);
  if(!CreateProcessW(ownImage().c_str(),command.data(),nullptr,nullptr,FALSE,CREATE_NO_WINDOW|CREATE_SUSPENDED,
       nullptr,ownImage().parent_path().c_str(),&si,&pi))throw std::runtime_error("Cannot create own suspended worker");
  Handle child(pi.hProcess),thread(pi.hThread);
  Pin identity{pi.dwProcessId,processCreation(child.value),ownImage().wstring()};
  if(!AssignProcessToJobObject(job.value,child.value)){
    TerminateProcess(child.value,126);throw std::runtime_error("Own worker could not join isolated job; terminated before resume");
  }
  journal.write("worker_created","\"pid\":"+std::to_string(identity.pid)+",\"creation_filetime\":"+json(std::to_string(identity.creation))+
    ",\"image\":"+json(utf8(identity.image.c_str())));
  if(ResumeThread(thread.value)==DWORD(-1)){TerminateProcess(child.value,125);throw std::runtime_error("Cannot resume own worker");}
  ULONGLONG now=GetTickCount64();DWORD wait=WaitForSingleObject(child.value,now<deadline?DWORD(deadline-now):0);
  bool killed=false;
  if(wait==WAIT_TIMEOUT){
    validateProcess(child.value,identity);journal.write("hard_timeout","\"cleanup_confirmed\":false");
    if(!TerminateProcess(child.value,124))throw std::runtime_error("Hard timeout could not terminate own verified worker");
    killed=true;WaitForSingleObject(child.value,1000);
  }else if(wait!=WAIT_OBJECT_0)throw std::runtime_error("Own worker wait failed");
  DWORD exitCode=STILL_ACTIVE;if(!GetExitCodeProcess(child.value,&exitCode))throw std::runtime_error("Cannot read own worker exit status");
  std::ofstream out(output/L"supervisor.json",std::ios::binary);
  out<<"{\"worker_pid\":"<<identity.pid<<",\"worker_creation_filetime\":"<<json(std::to_string(identity.creation))
    <<",\"entry_tick\":"<<entryTick<<",\"deadline_tick\":"<<deadline<<",\"end_tick\":"<<GetTickCount64()
    <<",\"hard_timeout\":"<<(killed?"true":"false")<<",\"cleanup_confirmed\":"<<(killed?"false":"null")
    <<",\"cleanup_evidence\":\"worker/worker.json if normal; unknown after hard kill\",\"worker_exit_code\":"<<exitCode<<"}\n";
  out.close();if(!out)throw std::runtime_error("Cannot write supervisor evidence");return killed?124:int(exitCode);
}
static int offlineWatchdogTest(const fs::path& output){
  createFreshDirectory(output);Journal journal(output/L"supervisor-events.jsonl");
  ULONGLONG start=GetTickCount64(),deadline=start+300;
  std::wstring command=quoteArg(ownImage().wstring())+L" --offline-watchdog-sleeper --parent-pid "+std::to_wstring(GetCurrentProcessId())+
    L" --parent-creation "+std::to_wstring(processCreation(GetCurrentProcess()))+L" --status-file "+quoteArg((output/L"worker-guard.jsonl").wstring());
  int status=superviseOwnWorker(command,output,journal,start,deadline);
  if(status!=124)throw std::runtime_error("Offline watchdog did not terminate own sleeping helper as expected");
  std::ifstream guardFile(output/L"worker-guard.jsonl");std::string guard((std::istreambuf_iterator<char>(guardFile)),{});
  if(guard.find("supervisor_guard_pass")==std::string::npos)throw std::runtime_error("Sleeping helper did not confirm actual-parent/job guards");
  std::cout<<"{\"passed\":true,\"worker_exit_code\":124,\"scope\":\"own sleeping helper with actual-parent/job guards; no OpenVR, target pins or GPU\",\"budget_ms\":300}\n";return 0;
}
static int liveContractTests(){
  unsigned count=0;
  auto expect=[&](bool v,const char*name){if(!v)throw std::runtime_error(std::string("Offline contract check failed: ")+name);count++;};
  auto rejects=[&](auto fn){try{fn();return false;}catch(const std::exception&){return true;}};
  const std::string base="captured_filetime=10000000000\nvrserver.pid=10\nvrserver.creation_filetime=1\n"
    "vrserver.image=C:\\Program Files (x86)\\Steam\\steamapps\\common\\SteamVR\\bin\\win64\\vrserver.exe\n"
    "vrcompositor.pid=11\nvrcompositor.creation_filetime=2\n"
    "vrcompositor.image=C:\\Program Files (x86)\\Steam\\steamapps\\common\\SteamVR\\bin\\win64\\vrcompositor.exe\n"
    "game.pid=12\ngame.creation_filetime=3\ngame.image=C:\\OfflineFixture\\game.exe\n";
  Pins p=parsePins(base);validateFresh(p,10000000001ULL);expect(p.game.pid==12,"valid pin parser");
  expect(rejects([&]{parsePins(base+"game.pid=12\n");}),"duplicate pin");
  expect(rejects([&]{parsePins(base+"unknown=1\n");}),"unknown key");
  auto moved=[&](std::string text,const std::string& from,const std::string& to){for(size_t at=0;(at=text.find(from,at))!=std::string::npos;at+=to.size())text.replace(at,from.size(),to);return text;};
  const std::string usual="C:\\Program Files (x86)\\Steam\\steamapps";
  Pins other=parsePins(moved(base,usual,"D:\\SteamLibrary\\steamapps"));
  expect(openVrLibrary(other)==fs::path(L"D:\\SteamLibrary\\steamapps\\common\\SteamVR\\bin\\win64\\openvr_api.dll"),"SteamVR in another library");
  expect(rejects([&]{parsePins(moved(base,usual+"\\common\\SteamVR\\bin\\win64\\vrcompositor.exe","D:\\Other\\bin\\win64\\vrcompositor.exe"));}),"server and compositor in different folders");
  expect(rejects([&]{parsePins(moved(base,"vrserver.exe","server.exe"));}),"another program as the server");
  expect(rejects([&]{parsePins(moved(base,"\\bin\\win64\\vr","\\vr"));}),"not a SteamVR bin/win64 folder");
  expect(rejects([&]{validateFresh(p,p.captured-1);}),"future pin");
  expect(rejects([&]{validateFresh(p,p.captured+kFreshPinTicks+1);}),"stale pin");
  expect(rejects([&]{decimal(L"18446744073709551616");}),"uint64 overflow");
  expect(rejects([&]{decimal(L"-1");}),"negative decimal");
  expect(rejects([&]{decimal(L"1.0");}),"fraction decimal");
  expect(decimal(L"18446744073709551615")==UINT64_MAX,"uint64 max");
  D3D11_TEXTURE2D_DESC d{};d.Width=1920;d.Height=1080;d.MipLevels=1;d.ArraySize=1;
  d.SampleDesc.Count=1;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
  D3D11_SHADER_RESOURCE_VIEW_DESC s{};s.Format=d.Format;s.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2D;s.Texture2D.MipLevels=1;
  validateTextureDesc(d,s);count++;d.Format=DXGI_FORMAT_B8G8R8A8_UNORM;s.Format=d.Format;validateTextureDesc(d,s);count++;
  d.Format=DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;s.Format=d.Format;expect(rejects([&]{validateTextureDesc(d,s);}),"sRGB rejected");
  d.Format=DXGI_FORMAT_R8G8B8A8_TYPELESS;s.Format=DXGI_FORMAT_R8G8B8A8_UNORM;expect(rejects([&]{validateTextureDesc(d,s);}),"typeless rejected");
  s.Format=DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;validateTextureDesc(d,s);count++;
  d.Width=6912;d.Height=6336;validateTextureDesc(d,s);count++;
  d.Width=1920;d.Height=1080;d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
  expect(rejects([&]{validateTextureDesc(d,s);}),"UNORM texture/SRGB view rejected");
  d.Format=DXGI_FORMAT_B8G8R8A8_TYPELESS;s.Format=DXGI_FORMAT_B8G8R8A8_UNORM_SRGB;
  expect(rejects([&]{validateTextureDesc(d,s);}),"BGRA typeless/SRGB view rejected");
  d.Format=DXGI_FORMAT_R16G16B16A16_FLOAT;s.Format=d.Format;
  expect(rejects([&]{validateTextureDesc(d,s);}),"arbitrary float format rejected");
  d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;s.Format=d.Format;
  d.Format=DXGI_FORMAT_R8G8B8A8_UNORM;d.SampleDesc.Count=2;expect(rejects([&]{validateTextureDesc(d,s);}),"MSAA rejected");
  d.SampleDesc.Count=1;d.ArraySize=2;expect(rejects([&]{validateTextureDesc(d,s);}),"array rejected");
  d.ArraySize=1;d.MipLevels=2;expect(rejects([&]{validateTextureDesc(d,s);}),"mips rejected");
  d.MipLevels=1;d.Width=8193;expect(rejects([&]{validateTextureDesc(d,s);}),"oversize rejected");
  d.Width=1920;s.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2DARRAY;expect(rejects([&]{validateTextureDesc(d,s);}),"array SRV rejected");
  expect(quoteArg(L"C:\\path with spaces\\")==L"\"C:\\path with spaces\\\\\"","trailing slash quote");
  std::cout<<"{\"passed\":true,\"checks\":"<<count<<",\"scope\":\"pure pin/decimal/format/quoting logic; no target process/file/runtime/GPU query\"}\n";
  return 0;
}
