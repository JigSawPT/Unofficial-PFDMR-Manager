// Inert unless --supervise-realtime --execute is explicitly selected.
#include <shellscalingapi.h>
#include <functional>
#include <climits>
#include <memory>
#pragma comment(lib,"user32.lib")
#pragma comment(lib,"shcore.lib")
struct DisplayBounds { LONG x=0,y=0,width=0,height=0; };
static bool sameRect(const RECT& a,const RECT& b){return a.left==b.left&&a.top==b.top&&a.right==b.right&&a.bottom==b.bottom;}
static LONG signedDecimal32(const std::wstring& s){
  bool negative=!s.empty()&&s[0]==L'-';std::wstring digits=negative?s.substr(1):s;
  uint64_t n=decimal(digits),limit=negative?2147483648ULL:2147483647ULL;
  if(n>limit)throw std::runtime_error("Signed bounds overflow");
  return LONG(negative?-int64_t(n):int64_t(n));
}
static DisplayBounds parseDisplayBounds(const std::wstring& s){
  std::array<LONG,4> values{};size_t start=0;
  for(size_t i=0;i<4;i++){
    size_t end=s.find(L',',start);
    if((i<3&&end==std::wstring::npos)||(i==3&&end!=std::wstring::npos))throw std::runtime_error("Bounds require exactly x,y,width,height");
    values[i]=signedDecimal32(s.substr(start,end==std::wstring::npos?end:end-start));start=end+1;
  }
  if(values[2]<=0||values[3]<=0||int64_t(values[0])+values[2]>LONG_MAX||int64_t(values[1])+values[3]>LONG_MAX)
    throw std::runtime_error("Bounds empty or right/bottom overflow");
  return DisplayBounds{values[0],values[1],values[2],values[3]};
}
static RECT boundsRect(const DisplayBounds& b){return RECT{b.x,b.y,LONG(int64_t(b.x)+b.width),LONG(int64_t(b.y)+b.height)};}
static std::wstring boundsText(const DisplayBounds& b){return std::to_wstring(b.x)+L","+std::to_wstring(b.y)+L","+std::to_wstring(b.width)+L","+std::to_wstring(b.height);}
static bool rectInside(const RECT& inner,const RECT& outer){return inner.left>=outer.left&&inner.top>=outer.top&&inner.right<=outer.right&&inner.bottom<=outer.bottom;}
static RECT fitOuterRect(const DisplayBounds& bounds,LONG width,LONG height){
  if(width<=0||height<=0||width>bounds.width||height>bounds.height)throw std::runtime_error("1280x720 client and decorations do not fit specified monitor");
  LONG x=LONG(int64_t(bounds.x)+(bounds.width-width)/2),y=LONG(int64_t(bounds.y)+(bounds.height-height)/2);
  return RECT{x,y,LONG(int64_t(x)+width),LONG(int64_t(y)+height)};
}
enum class RunPolicy { PreviewFinite, SessionLease };
struct RealtimeOptions:LiveOptions {
  fs::path stopFile;DisplayBounds bounds;bool fullscreen=false,mono=false;unsigned maxFps=60;
  RunPolicy policy=RunPolicy::PreviewFinite;std::wstring token;Pin gui;
};
static bool validSessionToken(const std::wstring& s){
  if(s.size()!=36)return false;for(size_t i=0;i<s.size();i++){
    bool dash=i==8||i==13||i==18||i==23;if(dash?s[i]!=L'-':(s[i]<L'0'||s[i]>L'9')&&(s[i]<L'a'||s[i]>L'f'))return false;
  }return true;
}
static std::wstring eventName(const std::wstring& token,const wchar_t* suffix){
  if(!validSessionToken(token))throw std::runtime_error("Invalid canonical lowercase session GUID");
  return L"Local\\PFDM.PCVR."+token+L"."+suffix;
}
static void validateStopPath(const fs::path& output,const fs::path& stop,bool worker){
  if(!output.is_absolute()||!stop.is_absolute())throw std::runtime_error("Output/stop paths must be absolute");
  fs::path parent=worker?output.parent_path():output;
  if(worker&&output.filename()!=L"worker")throw std::runtime_error("Worker output leaf must be worker");
  if(stop.filename()!=L"stop.request"||stop.parent_path().lexically_normal()!=parent.lexically_normal())
    throw std::runtime_error("Stop file must be exactly new-output/stop.request");
}
static RealtimeOptions parseRealtimeOptions(int argc,wchar_t** argv,bool worker){
  RealtimeOptions o;o.seconds=30;std::map<std::wstring,std::wstring> v;
  for(int i=2;i<argc;i++){
    std::wstring key=argv[i];if(key==L"--execute"){if(o.execute)throw std::runtime_error("Duplicate execute");o.execute=true;continue;}
    if(key==L"--fullscreen-borderless"){if(o.fullscreen)throw std::runtime_error("Duplicate fullscreen flag");o.fullscreen=true;continue;}
    if(i+1>=argc||!v.emplace(key,argv[++i]).second)throw std::runtime_error("Missing/duplicate realtime option value");
  }
  const std::vector<std::wstring> common{L"--pins",L"--output",L"--stop-file",L"--display-bounds"};
  auto allowed=common;
  allowed.push_back(L"--max-fps");
  allowed.push_back(L"--view-mode");
  for(auto key:{L"--run-policy",L"--session-token",L"--gui-pid",L"--gui-creation",L"--gui-image"})allowed.push_back(key);
  if(worker)for(auto key:{L"--self-sha256",L"--parent-pid",L"--parent-creation",L"--deadline-tick"})allowed.push_back(key);
  else allowed.push_back(L"--seconds");
  for(auto& p:v)if(std::find(allowed.begin(),allowed.end(),p.first)==allowed.end())throw std::runtime_error("Unknown realtime option");
  if(!o.execute)throw std::runtime_error("Realtime requires explicit --execute");
  for(const auto& key:common)if(!v.count(key))throw std::runtime_error("Realtime requires pins/output/stop-file/display-bounds");
  o.pins=fs::absolute(v[L"--pins"]).lexically_normal();o.output=fs::absolute(v[L"--output"]).lexically_normal();
  o.stopFile=fs::path(v[L"--stop-file"]).lexically_normal();o.bounds=parseDisplayBounds(v[L"--display-bounds"]);
  validateStopPath(o.output,o.stopFile,worker);
  if(v.count(L"--max-fps")){uint64_t fps=decimal(v[L"--max-fps"]);if(fps<30||fps>90)throw std::runtime_error("max-fps must be 30..90");o.maxFps=unsigned(fps);}
  if(v.count(L"--view-mode")){
    if(v[L"--view-mode"]==L"2D")o.mono=true;
    else if(v[L"--view-mode"]!=L"3D")throw std::runtime_error("view-mode must be exactly 2D or 3D");
  }
  if(v.count(L"--run-policy")){
    if(v[L"--run-policy"]==L"session")o.policy=RunPolicy::SessionLease;
    else if(v[L"--run-policy"]!=L"preview")throw std::runtime_error("run-policy must be preview or session");
  }
  if(o.policy==RunPolicy::SessionLease){
    for(auto key:{L"--session-token",L"--gui-pid",L"--gui-creation",L"--gui-image"})if(!v.count(key))throw std::runtime_error("Session requires GUI identity and token");
    if(v.count(L"--seconds"))throw std::runtime_error("Session has no --seconds option; leases govern Running");
    o.token=v[L"--session-token"];if(!validSessionToken(o.token))throw std::runtime_error("Invalid canonical session token");
    uint64_t pid=decimal(v[L"--gui-pid"]);if(!pid||pid>MAXDWORD)throw std::runtime_error("Invalid GUI PID");
    o.gui=Pin{DWORD(pid),decimal(v[L"--gui-creation"]),v[L"--gui-image"]};
    fs::path image(o.gui.image);if(!o.gui.creation||!image.is_absolute()||o.gui.image.rfind(L"\\\\",0)==0||image.extension()!=L".exe")throw std::runtime_error("Invalid GUI image/FILETIME");
  }else for(auto key:{L"--session-token",L"--gui-pid",L"--gui-creation",L"--gui-image"})if(v.count(key))throw std::runtime_error("GUI lease options require session policy");
  if(worker){
    for(auto key:{L"--self-sha256",L"--parent-pid",L"--parent-creation",L"--deadline-tick"})if(!v.count(key))throw std::runtime_error("Realtime worker requires supervisor identity");
    o.selfHash=utf8(v[L"--self-sha256"].c_str());if(o.selfHash.size()!=64||o.selfHash.find_first_not_of("0123456789ABCDEF")!=std::string::npos)throw std::runtime_error("Invalid realtime worker self hash");
    uint64_t pid=decimal(v[L"--parent-pid"]);if(!pid||pid>MAXDWORD)throw std::runtime_error("Invalid realtime parent PID");
    o.parentPid=DWORD(pid);o.parentCreation=decimal(v[L"--parent-creation"]);o.deadline=decimal(v[L"--deadline-tick"]);
  }else if(v.count(L"--seconds")){uint64_t n=decimal(v[L"--seconds"]);if(n<3||n>90)throw std::runtime_error("Realtime duration must be 3..90 seconds");o.seconds=unsigned(n);}
  return o;
}
struct MonitorMatch { RECT wanted{};HMONITOR handle=nullptr;unsigned matches=0; };
static BOOL CALLBACK findMonitor(HMONITOR monitor,HDC,LPRECT rect,LPARAM data){
  auto& match=*reinterpret_cast<MonitorMatch*>(data);if(sameRect(*rect,match.wanted)){match.handle=monitor;match.matches++;}return TRUE;
}
static HMONITOR exactMonitor(const DisplayBounds& bounds){
  MonitorMatch match{boundsRect(bounds),nullptr,0};
  if(!EnumDisplayMonitors(nullptr,nullptr,findMonitor,reinterpret_cast<LPARAM>(&match))||match.matches!=1)
    throw std::runtime_error("Specified bounds do not identify exactly one current physical monitor");
  return match.handle;
}
static void enablePhysicalDpi(){
  if(!SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)||
    !AreDpiAwarenessContextsEqual(GetThreadDpiAwarenessContext(),DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
    throw std::runtime_error("Per-monitor-v2 physical-pixel DPI awareness could not be established");
}
struct WindowState { bool closeRequested=false,minimized=false,invalidSize=false,invalidDpi=false,destroyed=false,changingPresentation=false;UINT width=1280,height=720; };
// SetWindowLongPtrW(GWL_STYLE, WS_POPUP) during a requested
// fullscreen switch synchronously dispatches WM_WINDOWPOSCHANGED -> WM_SIZE with the old outer frame size (e.g.
// 1296x759) before SetWindowPos resizes to the monitor. Ignore transient size/DPI messages inside toggleFullscreen;
// validate() immediately enforces exact client size, monitor bounds, DPI and WS_EX_NOACTIVATE afterwards.
static void handleWindowSize(WindowState& state,WPARAM wp,LPARAM lp){
  state.minimized=wp==SIZE_MINIMIZED;
  if(!state.minimized&&!state.changingPresentation&&(LOWORD(lp)!=state.width||HIWORD(lp)!=state.height)){state.invalidSize=true;state.closeRequested=true;}
}
static void handleWindowDpiChanged(WindowState& state){
  if(!state.changingPresentation){state.invalidDpi=true;state.closeRequested=true;}
}
static LRESULT CALLBACK realtimeWindowProc(HWND hwnd,UINT message,WPARAM wp,LPARAM lp){
  auto state=reinterpret_cast<WindowState*>(GetWindowLongPtrW(hwnd,GWLP_USERDATA));
  if(message==WM_NCCREATE){state=static_cast<WindowState*>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams);SetWindowLongPtrW(hwnd,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(state));}
  if(message==WM_MOUSEACTIVATE)return MA_NOACTIVATE;
  if(state){
    if(message==WM_CLOSE){state->closeRequested=true;return 0;}
    if(message==WM_DPICHANGED){handleWindowDpiChanged(*state);return 0;}
    if(message==WM_SIZE){handleWindowSize(*state,wp,lp);return 0;}
    if(message==WM_DESTROY){state->destroyed=true;state->closeRequested=true;return 0;}
    if(message==WM_NCDESTROY)SetWindowLongPtrW(hwnd,GWLP_USERDATA,0);
  }
  return DefWindowProcW(hwnd,message,wp,lp);
}
static std::string rectJson(const RECT& r){return "["+std::to_string(r.left)+","+std::to_string(r.top)+","+std::to_string(r.right)+","+std::to_string(r.bottom)+"]";}
struct PresentationGeometry { RECT outer{};UINT width=0,height=0; };
struct PresentationPlacement { HWND after;UINT flags;DWORD extended; };
struct ZWindow { HWND hwnd=nullptr;DWORD pid=0;bool manager=false; };
struct ZOrderDecision { bool change=false;HWND after=nullptr; };
static bool rectsIntersect(const RECT& a,const RECT& b){
  return a.left<b.right&&a.right>b.left&&a.top<b.bottom&&a.bottom>b.top;
}
// Deterministic Z-order within the normal (non-topmost) band.
// Rule: presentation sits ABOVE the VR game window (gamePid), NEVER above Manager / Virtual Controllers windows
// or any non-game window the user brought in front of the game, and NEVER sets WS_EX_TOPMOST.
static ZOrderDecision decidePresentationZOrder(const std::vector<ZWindow>& topToBottom,HWND ownHwnd,DWORD gamePid,bool initialShow){
  int ownIndex=-1,gameIndex=-1;
  for(int i=0;i<int(topToBottom.size());i++){
    if(topToBottom[i].hwnd==ownHwnd&&ownIndex<0)ownIndex=i;
    if(gamePid!=0&&topToBottom[i].pid==gamePid&&topToBottom[i].hwnd!=ownHwnd&&gameIndex<0)gameIndex=i;
  }
  if(gameIndex>=0){
    if(!initialShow&&ownIndex>=0&&ownIndex<gameIndex)return {false,nullptr};
    HWND anchor=HWND_TOP;
    for(int i=gameIndex-1;i>=0;i--){
      if(topToBottom[i].hwnd!=ownHwnd){anchor=topToBottom[i].hwnd;break;}
    }
    return {true,anchor};
  }
  if(!initialShow)return {false,nullptr};
  HWND lowestManager=nullptr;
  for(int i=0;i<int(topToBottom.size());i++){
    if(topToBottom[i].hwnd!=ownHwnd&&topToBottom[i].manager)lowestManager=topToBottom[i].hwnd;
  }
  return {true,lowestManager?lowestManager:HWND_TOP};
}
static bool isManagerControllersWindow(HWND hwnd){
  wchar_t title[128]{};
  int n=GetWindowTextW(hwnd,title,128);
  if(n<=0)return false;
  static constexpr wchar_t kPadPrefix[]=L"Unofficial PFDMR Manager - SteamVR virtual controllers";
  constexpr size_t kLen=(sizeof(kPadPrefix)/sizeof(kPadPrefix[0]))-1;
  return size_t(n)>=kLen&&wcsncmp(title,kPadPrefix,kLen)==0;
}
static std::vector<ZWindow> collectMonitorZOrder(const DisplayBounds& bounds,DWORD guiPid){
  std::vector<ZWindow> list;RECT target=boundsRect(bounds);
  for(HWND w=GetTopWindow(nullptr);w;w=GetWindow(w,GW_HWNDNEXT)){
    if(list.size()>=4096)break;
    LONG_PTR ex=GetWindowLongPtrW(w,GWL_EXSTYLE);
    if((ex&WS_EX_TOPMOST)!=0)continue;
    if(!IsWindowVisible(w)||IsIconic(w))continue;
    RECT r{};if(!GetWindowRect(w,&r)||r.right<=r.left||r.bottom<=r.top||!rectsIntersect(r,target))continue;
    DWORD pid=0;GetWindowThreadProcessId(w,&pid);
    bool mgr=(guiPid!=0&&pid==guiPid)||isManagerControllersWindow(w);
    list.push_back(ZWindow{w,pid,mgr});
  }
  return list;
}
static PresentationPlacement presentationPlacement(bool){
  // Never use HWND_TOPMOST or WS_EX_TOPMOST so the presentation window stays
  // in the normal z-order band and cannot sit above the Manager or fight for focus/order.
  // Keep SWP_NOZORDER by default and only adjust non-topmost z-order explicitly
  // via decidePresentationZOrder (never HWND_TOPMOST, never activating).
  return {HWND_NOTOPMOST,SWP_NOACTIVATE|SWP_FRAMECHANGED|SWP_SHOWWINDOW|SWP_NOZORDER,DWORD(WS_EX_NOACTIVATE)};
}
static PresentationGeometry presentationGeometry(const DisplayBounds& bounds,bool fullscreen,const RECT& saved,UINT savedWidth,UINT savedHeight){
  return fullscreen?PresentationGeometry{boundsRect(bounds),UINT(bounds.width),UINT(bounds.height)}:PresentationGeometry{saved,savedWidth,savedHeight};
}
// A non-activating picture cannot count on Explorer hiding the taskbar.
static DisplayBounds usableBounds(const DisplayBounds& monitor,const RECT& work){
  if(!rectInside(work,boundsRect(monitor))||work.right<=work.left||work.bottom<=work.top)
    throw std::runtime_error("Invalid monitor work area");
  return {work.left,work.top,work.right-work.left,work.bottom-work.top};
}
struct RealtimeWindow {
  WindowState state;HWND hwnd=nullptr;std::wstring className;HINSTANCE instance=GetModuleHandleW(nullptr);DisplayBounds bounds;UINT dpi=0;bool fullscreen=false;
  RECT windowedRect{};UINT windowedWidth=1280,windowedHeight=720;
  explicit RealtimeWindow(const DisplayBounds& b,bool borderless,Journal& journal):bounds(b),fullscreen(borderless){
    HMONITOR monitor=exactMonitor(b);
    MONITORINFO info{};info.cbSize=sizeof(info);
    if(!GetMonitorInfoW(monitor,&info))throw std::runtime_error("Cannot read monitor work area");
    bounds=usableBounds(b,info.rcWork);
    UINT dx=0,dy=0;check(GetDpiForMonitor(monitor,MDT_EFFECTIVE_DPI,&dx,&dy),"Get monitor effective DPI");
    if(!dx||dx!=dy)throw std::runtime_error("Invalid/asymmetric monitor DPI");dpi=dx;
    state.width=fullscreen?UINT(bounds.width):1280;state.height=fullscreen?UINT(bounds.height):720;
    DWORD style=fullscreen?WS_POPUP:(WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX);
    DWORD extended=presentationPlacement(fullscreen).extended;
    RECT windowedDecorations{0,0,1280,720};
    constexpr DWORD windowedStyle=WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX;
    if(!AdjustWindowRectExForDpi(&windowedDecorations,windowedStyle,FALSE,extended,dpi))throw std::runtime_error("Cannot calculate windowed presentation rectangle");
    windowedWidth=UINT(std::max<LONG>(1,std::min<LONG>(1280,bounds.width-(windowedDecorations.right-windowedDecorations.left-1280))));
    windowedHeight=UINT(std::max<LONG>(1,std::min<LONG>(720,bounds.height-(windowedDecorations.bottom-windowedDecorations.top-720))));
    windowedDecorations=RECT{0,0,LONG(windowedWidth),LONG(windowedHeight)};
    if(!AdjustWindowRectExForDpi(&windowedDecorations,windowedStyle,FALSE,extended,dpi))throw std::runtime_error("Cannot fit windowed presentation rectangle");
    windowedRect=fitOuterRect(bounds,windowedDecorations.right-windowedDecorations.left,windowedDecorations.bottom-windowedDecorations.top);
    if(!fullscreen){state.width=windowedWidth;state.height=windowedHeight;}
    RECT decorations{0,0,LONG(state.width),LONG(state.height)};if(!AdjustWindowRectExForDpi(&decorations,style,FALSE,extended,dpi))throw std::runtime_error("Cannot calculate DPI-aware non-client rectangle");
    RECT placed=fullscreen?boundsRect(bounds):windowedRect;
    className=L"PFDM_OWN_REALTIME_SBS_"+std::to_wstring(GetCurrentProcessId());
    WNDCLASSEXW wc{};wc.cbSize=sizeof(wc);wc.lpfnWndProc=realtimeWindowProc;wc.hInstance=instance;wc.lpszClassName=className.c_str();wc.hCursor=LoadCursorW(nullptr,IDC_ARROW);
    if(!RegisterClassExW(&wc))throw std::runtime_error("Register own realtime window class failed");
    hwnd=CreateWindowExW(extended,className.c_str(),L"Unofficial PFDMR Manager - PC VR game",style,placed.left,placed.top,
      placed.right-placed.left,placed.bottom-placed.top,nullptr,nullptr,instance,&state);
    if(!hwnd){UnregisterClassW(className.c_str(),instance);throw std::runtime_error("Create own non-activating realtime window failed");}
    try{validate();journal.write("window_created","\"requested_monitor_bounds\":"+rectJson(boundsRect(b))+",\"work_area\":"+rectJson(boundsRect(bounds))+",\"dpi\":"+std::to_string(dpi)+",\"physical_client_pixels\":["+std::to_string(state.width)+","+std::to_string(state.height)+"],\"style_noactivate\":true,\"fullscreen_borderless_windowed\":"+(fullscreen?"true":"false"));}
    catch(...){DestroyWindow(hwnd);hwnd=nullptr;UnregisterClassW(className.c_str(),instance);throw;}
  }
  void validate(){
    RECT client{},outer{};if(!hwnd||!GetClientRect(hwnd,&client)||!GetWindowRect(hwnd,&outer)||
      client.left!=0||client.top!=0||client.right!=LONG(state.width)||client.bottom!=LONG(state.height)||!rectInside(outer,boundsRect(bounds))||(fullscreen&&!sameRect(outer,boundsRect(bounds)))||
      GetDpiForWindow(hwnd)!=dpi||(GetWindowLongPtrW(hwnd,GWL_EXSTYLE)&WS_EX_NOACTIVATE)==0||(GetWindowLongPtrW(hwnd,GWL_EXSTYLE)&WS_EX_TOPMOST)!=0)
      throw std::runtime_error("Realtime physical client/monitor/DPI/noactivate guard changed");
  }
  void ensureZOrder(DWORD guiPid,DWORD gamePid,bool initialShow,Journal& journal){
    auto zOrder=collectMonitorZOrder(bounds,guiPid);
    auto decision=decidePresentationZOrder(zOrder,hwnd,gamePid,initialShow);
    if(!decision.change)return;
    // A real topmost neighbour is NOT a synonym for HWND_TOP. Windows can
    // promote us into its band. Never insert after a topmost window.
    HWND after=decision.after;
    if(after&&(GetWindowLongPtrW(after,GWL_EXSTYLE)&WS_EX_TOPMOST))return;
    constexpr UINT flags=SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE|SWP_NOOWNERZORDER;
    BOOL ok=SetWindowPos(hwnd,after,0,0,0,0,flags);
    // Windows can return success but leave a background window just below
    // the foreground game. Swap that pair without changing the keyboard focus.
    for(const auto& item:collectMonitorZOrder(bounds,guiPid)){
      if(item.hwnd==hwnd)break;
      if(item.pid==gamePid&&item.hwnd==GetForegroundWindow()){
        ok=SetWindowPos(item.hwnd,hwnd,0,0,0,0,flags|SWP_ASYNCWINDOWPOS);
        break;
      }
    }
    journal.write("zorder_placed","\"initial\":"+std::string(initialShow?"true":"false")+",\"anchor_top\":"+std::string(decision.after==HWND_TOP?"true":"false")+",\"ok\":"+std::string(ok?"true":"false"));
    if(GetForegroundWindow()==hwnd)throw std::runtime_error("Own noactivate window became foreground during z-order update");
    validate();
  }
  void show(Journal& journal,DWORD guiPid,DWORD gamePid){
    HWND before=GetForegroundWindow();DWORD beforePid=0;GetWindowThreadProcessId(before,&beforePid);
    ShowWindow(hwnd,SW_SHOWNOACTIVATE);
    ensureZOrder(guiPid,gamePid,true,journal);
    HWND after=GetForegroundWindow();DWORD afterPid=0;GetWindowThreadProcessId(after,&afterPid);
    RECT outer{},client{};GetWindowRect(hwnd,&outer);GetClientRect(hwnd,&client);POINT origin{0,0};if(!ClientToScreen(hwnd,&origin))throw std::runtime_error("ClientToScreen failed");
    journal.write("window_shown_noactivate","\"own_hwnd\":"+json(std::to_string(reinterpret_cast<uintptr_t>(hwnd)))+
      ",\"foreground_before_hwnd\":"+json(std::to_string(reinterpret_cast<uintptr_t>(before)))+",\"foreground_before_pid\":"+std::to_string(beforePid)+
      ",\"foreground_after_hwnd\":"+json(std::to_string(reinterpret_cast<uintptr_t>(after)))+",\"foreground_after_pid\":"+std::to_string(afterPid)+
      ",\"actual_outer_physical_rect\":"+rectJson(outer)+",\"actual_client_rect\":"+rectJson(client)+",\"client_screen_origin\":["+std::to_string(origin.x)+","+std::to_string(origin.y)+"],\"actual_dpi\":"+std::to_string(GetDpiForWindow(hwnd)));
    if(after==hwnd)throw std::runtime_error("Own noactivate window unexpectedly became foreground; refusing focus recovery");validate();
  }
  void pump(){MSG message{};while(PeekMessageW(&message,nullptr,0,0,PM_REMOVE)){if(message.message==WM_QUIT){state.closeRequested=true;break;}TranslateMessage(&message);DispatchMessageW(&message);}}
  void toggleFullscreen(Journal& journal,DWORD guiPid,DWORD gamePid){
    struct TransitionGuard { bool& flag; explicit TransitionGuard(bool& f):flag(f){flag=true;} ~TransitionGuard(){flag=false;} };
    HWND before=GetForegroundWindow();RECT old{};if(!GetWindowRect(hwnd,&old))throw std::runtime_error("Cannot read own presentation rectangle");
    if(!fullscreen){windowedRect=old;windowedWidth=state.width;windowedHeight=state.height;}
    fullscreen=!fullscreen;auto geometry=presentationGeometry(bounds,fullscreen,windowedRect,windowedWidth,windowedHeight);RECT target=geometry.outer;
    {
      TransitionGuard transitioning(state.changingPresentation);
      state.width=geometry.width;state.height=geometry.height;
      DWORD visible=DWORD(GetWindowLongPtrW(hwnd,GWL_STYLE)&WS_VISIBLE);
      DWORD style=visible|(fullscreen?WS_POPUP:(WS_OVERLAPPED|WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX));
      SetLastError(ERROR_SUCCESS);if(!SetWindowLongPtrW(hwnd,GWL_STYLE,style)&&GetLastError()!=ERROR_SUCCESS)throw std::runtime_error("Cannot change own presentation style");
      auto placement=presentationPlacement(fullscreen);
      if(!SetWindowPos(hwnd,placement.after,target.left,target.top,target.right-target.left,target.bottom-target.top,placement.flags))throw std::runtime_error("Cannot change own presentation rectangle");
    }
    ensureZOrder(guiPid,gamePid,false,journal);
    validate();HWND after=GetForegroundWindow();if(after==hwnd)throw std::runtime_error("Own presentation change unexpectedly took focus");
    journal.write("fullscreen_changed","\"fullscreen\":"+std::string(fullscreen?"true":"false")+",\"physical_client_pixels\":["+std::to_string(state.width)+","+std::to_string(state.height)+"],\"before_outer_rect\":"+rectJson(old)+",\"after_outer_rect\":"+rectJson(target)+",\"foreground_before_hwnd\":"+json(std::to_string(reinterpret_cast<uintptr_t>(before)))+",\"foreground_after_hwnd\":"+json(std::to_string(reinterpret_cast<uintptr_t>(after)))+",\"set_foreground_calls\":0");
  }
  ~RealtimeWindow(){if(hwnd&&IsWindow(hwnd))DestroyWindow(hwnd);if(!className.empty())UnregisterClassW(className.c_str(),instance);}
  RealtimeWindow(const RealtimeWindow&)=delete;RealtimeWindow& operator=(const RealtimeWindow&)=delete;
};
struct FrameCap {
  LONGLONG period=0,next=0;
  FrameCap(LONGLONG frequency,unsigned fps,LONGLONG start):next(start){if(frequency<=0||frequency>LLONG_MAX-90||fps<30||fps>90)throw std::runtime_error("Invalid QPC/FPS cap");period=(frequency+fps-1)/fps;}
  bool due(LONGLONG now)const{return now>=next;}
  void advance(LONGLONG now){if(now>LLONG_MAX-period)throw std::runtime_error("QPC scheduling overflow");next=now+period;}
};
struct CpuStage {
  uint64_t calls=0;LONGLONG totalTicks=0,maxTicks=0;
  void add(LONGLONG elapsed){if(elapsed<0)throw std::runtime_error("Negative QPC stage duration");calls++;totalTicks+=elapsed;maxTicks=std::max(maxTicks,elapsed);}
};
static LONGLONG clockQpc(){LARGE_INTEGER q{};if(!QueryPerformanceCounter(&q))throw std::runtime_error("QPC unavailable");return q.QuadPart;}
static std::string stageJson(const CpuStage& s){return "{\"calls\":"+std::to_string(s.calls)+",\"total_qpc_ticks\":"+std::to_string(s.totalTicks)+",\"max_qpc_ticks\":"+std::to_string(s.maxTicks)+"}";}
static LONGLONG relativeTimer100ns(LONGLONG remaining,LONGLONG frequency){
  if(remaining<=0||frequency<=0)throw std::runtime_error("Invalid remaining QPC timer interval");
  long double ticks=std::ceil(static_cast<long double>(remaining)*10000000.0L/static_cast<long double>(frequency));
  if(ticks<1||ticks>1000000)throw std::runtime_error("Cap timer interval exceeds100ms bounded wait");return LONGLONG(ticks);
}
struct PrivateHighResWait {
  Handle timer;
  PrivateHighResWait():timer(CreateWaitableTimerExW(nullptr,nullptr,CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,TIMER_MODIFY_STATE|SYNCHRONIZE)){
    if(!timer.value)throw std::runtime_error("Private high-resolution waitable timer unavailable; no Sleep fallback");
  }
  void wait(LONGLONG target,LONGLONG frequency,ULONGLONG absoluteDeadline,bool ownWindowMessages){
    LONGLONG now=clockQpc();if(now>=target)return;deadlineCheck(absoluteDeadline);
    LARGE_INTEGER due{};due.QuadPart=-relativeTimer100ns(target-now,frequency);
    if(!SetWaitableTimerEx(timer.value,&due,0,nullptr,nullptr,nullptr,0))throw std::runtime_error("Set private high-resolution timer failed");
    ULONGLONG tickNow=GetTickCount64();if(tickNow>=absoluteDeadline)throw std::runtime_error("Private timer deadline elapsed");
    DWORD timeout=DWORD(std::min<ULONGLONG>(50,absoluteDeadline-tickNow));
    DWORD status=ownWindowMessages?MsgWaitForMultipleObjectsEx(1,&timer.value,timeout,QS_ALLINPUT,MWMO_INPUTAVAILABLE):WaitForSingleObject(timer.value,timeout);
    if(status==WAIT_FAILED)throw std::runtime_error("Private timer/message wait failed");
    if(status!=WAIT_OBJECT_0&&status!=WAIT_TIMEOUT&&!(ownWindowMessages&&status==WAIT_OBJECT_0+1))throw std::runtime_error("Unexpected private timer wait status");
  }
  ~PrivateHighResWait(){if(timer.value)CancelWaitableTimer(timer.value);}
};
struct FrameIndices {
  bool seen=false;uint32_t last=0;uint64_t observations=0,repeats=0,forwardGaps=0,wrapForward=0,backwardOrReset=0,forwardTransitions=0;
  bool observe(uint32_t current){observations++;
    if(!seen){seen=true;last=current;return true;}uint32_t delta=current-last;if(!delta){repeats++;return false;}
    if(delta>=0x80000000U){backwardOrReset++;throw std::runtime_error("Frame index moved backward/reset or ambiguous half-range; refusing draw");}
    forwardGaps+=uint64_t(delta)-1;if(current<last)wrapForward++;last=current;forwardTransitions++;return true;
  }
};
static void validateOutputBudget(const D3D11_TEXTURE2D_DESC& source,UINT width,UINT height,bool mono=false){
  if(!width||!height||(!mono&&width%2)||width>8192||height>8192)throw std::runtime_error("Output HSBS dimensions invalid/excessive");
  uint64_t sourceBytes=uint64_t(source.Width)*source.Height*8;
  // Two swapchain buffers + retained last draw + staging, each RGBA8.
  if(sourceBytes+uint64_t(width)*height*16>512ULL*1024*1024)throw std::runtime_error("Source pair plus owned output exceeds 512MiB described-texture budget");
}
struct RealtimeStats {
  uint64_t draws=0,presentAttempts=0,presentSuccess=0,presentOccluded=0,presentErrors=0;
  LONGLONG startQpc=0,endQpc=0,qpcFrequency=0;std::string reason;
  FrameIndices indices;unsigned maxFps=60;
  CpuStage capWait,getFrameTiming,drawApi,copyApi,snapshotApi,presentApi;
  LONGLONG firstDrawQpc=0,lastDrawQpc=0,minDrawInterval=LLONG_MAX,maxDrawInterval=0;
};
struct SnapshotEvidence { bool differ=false,inconclusive=true; };
static SnapshotEvidence snapshotEvidence(const std::string& first,const std::string& last){
  bool complete=!first.empty()&&!last.empty();return SnapshotEvidence{complete&&first!=last,!complete||first==last};
}
static std::string statsJson(const RealtimeStats& s){
  LONGLONG end=s.endQpc;if(!end&&s.startQpc){LARGE_INTEGER q{};if(!QueryPerformanceCounter(&q))throw std::runtime_error("QPC unavailable for counters");end=q.QuadPart;}
  double elapsed=s.qpcFrequency?double(end-s.startQpc)/double(s.qpcFrequency):0;
  std::ostringstream o;o<<std::setprecision(17)<<"{\"draws\":"<<s.draws<<",\"present_attempts\":"<<s.presentAttempts<<",\"present_s_ok\":"<<s.presentSuccess<<",\"present_occluded\":"<<s.presentOccluded<<",\"present_errors\":"<<s.presentErrors<<",\"max_fps_cap\":"<<s.maxFps<<",\"forward_index_transitions\":"<<s.indices.forwardTransitions<<",\"index_observations\":"<<s.indices.observations<<",\"repeats_skipped\":"<<s.indices.repeats<<",\"unsigned_forward_index_gaps\":"<<s.indices.forwardGaps<<",\"forward_wrap_observations\":"<<s.indices.wrapForward<<",\"backward_or_reset_ambiguous\":"<<s.indices.backwardOrReset<<",\"qpc_start\":"<<s.startQpc<<",\"qpc_end\":"<<s.endQpc<<",\"qpc_frequency\":"<<s.qpcFrequency<<",\"render_loop_elapsed_seconds\":"<<elapsed<<",\"stop_reason\":"<<json(s.reason)<<",\"cpu_stage_qpc\":{\"cap_wait\":"<<stageJson(s.capWait)<<",\"get_frame_timing\":"<<stageJson(s.getFrameTiming)<<",\"draw_api\":"<<stageJson(s.drawApi)<<",\"copy_api\":"<<stageJson(s.copyApi)<<",\"snapshot_readback_and_io\":"<<stageJson(s.snapshotApi)<<",\"present_api\":"<<stageJson(s.presentApi)<<"},\"draw_qpc\":{\"first\":"<<s.firstDrawQpc<<",\"last\":"<<s.lastDrawQpc<<",\"min_interval\":"<<(s.minDrawInterval==LLONG_MAX?0:s.minDrawInterval)<<",\"max_interval\":"<<s.maxDrawInterval<<"},\"physical_fps_measured\":false}";return o.str();
}
static bool stopRequested(const fs::path& path){
  DWORD attributes=GetFileAttributesW(path.c_str());if(attributes==INVALID_FILE_ATTRIBUTES){DWORD e=GetLastError();if(e==ERROR_FILE_NOT_FOUND||e==ERROR_PATH_NOT_FOUND)return false;throw std::runtime_error("Cannot inspect stop-file state");}
  if(attributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))throw std::runtime_error("Stop marker must be a regular file, not directory/reparse point");return true;
}
#include "session-policy.inl"
static std::string aspectJson(double displayAspect){
  if(displayAspect<=0.0||!std::isfinite(displayAspect))return "null";
  std::ostringstream o;o<<std::setprecision(9)<<displayAspect;return o.str();
}
static bool isOpenVrQuitEvent(uint32_t eventType){return eventType==EVREventType_VREvent_Quit;}
static bool skipPostLoopPinCheck(const std::string& reason){return reason=="openvr_quit";}
static void realtimeLoop(ID3D11Device* device,ID3D11DeviceContext* context,IDXGIFactory1* factory,
  const Runtime& runtime,VR_IVRSystem_FnTable* system,DWORD gamePid,const D3D11_TEXTURE2D_DESC& source,double displayAspect,const RealtimeOptions& options,Journal& journal,
  const std::function<void()>& guards,RunControl& control,RealtimeStats& stats,std::string& firstHash,std::string& lastHash){
  control.budget(2000);
  RealtimeWindow window(options.bounds,options.fullscreen,journal);UINT ow=window.state.width,oh=window.state.height;
  validateOutputBudget(source,ow,oh,options.mono);guards();control.budget();
  DXGI_SWAP_CHAIN_DESC sd{};sd.BufferDesc.Width=ow;sd.BufferDesc.Height=oh;sd.BufferDesc.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
  sd.SampleDesc.Count=1;sd.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;sd.BufferCount=2;sd.OutputWindow=window.hwnd;sd.Windowed=TRUE;sd.SwapEffect=DXGI_SWAP_EFFECT_DISCARD;
  ComPtr<IDXGISwapChain> chain;check(factory->CreateSwapChain(device,&sd,&chain),"Create own windowed swapchain UNORM28");
  check(factory->MakeWindowAssociation(window.hwnd,DXGI_MWA_NO_ALT_ENTER|DXGI_MWA_NO_WINDOW_CHANGES),"Disable automatic fullscreen/window changes");
  ComPtr<ID3D11Texture2D> backbuffer,staging,lastDraw;check(chain->GetBuffer(0,IID_PPV_ARGS(&backbuffer)),"Get own swapchain backbuffer");
  D3D11_TEXTURE2D_DESC bd{};backbuffer->GetDesc(&bd);
  bool srgb=source.Format==DXGI_FORMAT_R8G8B8A8_TYPELESS;
  D3D11_RENDER_TARGET_VIEW_DESC rd{};rd.ViewDimension=D3D11_RTV_DIMENSION_TEXTURE2D;rd.Format=srgb?DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:DXGI_FORMAT_R8G8B8A8_UNORM;
  ComPtr<ID3D11RenderTargetView> rtv;check(device->CreateRenderTargetView(backbuffer.Get(),&rd,&rtv),"Create own backbuffer RTV with exact color encoding");
  D3D11_RENDER_TARGET_VIEW_DESC actualRtv{};rtv->GetDesc(&actualRtv);
  if(bd.Width!=ow||bd.Height!=oh||bd.Format!=DXGI_FORMAT_R8G8B8A8_UNORM||bd.SampleDesc.Count!=1||bd.ArraySize!=1||bd.MipLevels!=1||actualRtv.Format!=rd.Format||actualRtv.ViewDimension!=rd.ViewDimension)
    throw std::runtime_error("Own backbuffer/RTV actual desc differs from explicit color/geometry contract");
  journal.write("swapchain_color_contract","\"backbuffer_format\":28,\"rtv_format\":"+std::to_string(actualRtv.Format)+",\"srgb_decode_encode\":"+(srgb?"true":"false")+",\"swap_effect\":0,\"windowed\":true,\"resize_enabled\":\"session fullscreen command only\"");
  bd.Usage=D3D11_USAGE_DEFAULT;bd.BindFlags=0;bd.CPUAccessFlags=0;bd.MiscFlags=0;check(device->CreateTexture2D(&bd,nullptr,&lastDraw),"Create retained last-draw texture before DISCARD Present");
  bd.Usage=D3D11_USAGE_STAGING;bd.BindFlags=0;bd.CPUAccessFlags=D3D11_CPU_ACCESS_READ;bd.MiscFlags=0;check(device->CreateTexture2D(&bd,nullptr,&staging),"Create own first/last snapshot staging");
  Layout layout=options.mono?makeMonoLayout(source.Width,source.Height,ow,oh,displayAspect):makeLayout(source.Width,source.Height,ow,oh,true,displayAspect);
  journal.write("view_geometry","\"view_mode\":"+json(options.mono?"2D-left":"3D-HSBS")+
    ",\"output_pixels\":["+std::to_string(ow)+","+std::to_string(oh)+"],\"content_rect\":["+std::to_string(layout.contentX)+","+std::to_string(layout.contentY)+","+std::to_string(layout.contentWidth)+","+std::to_string(layout.contentHeight)+"],\"horizontal_sbs_expansion\":"+(options.mono?"false":"true")+",\"display_aspect\":"+aspectJson(displayAspect));
  auto vsCode=compile("VS","vs_5_0"),psCode=compile(options.mono?"PSMono":"PS","ps_5_0");ComPtr<ID3D11VertexShader> vs;ComPtr<ID3D11PixelShader> ps;
  check(device->CreateVertexShader(vsCode->GetBufferPointer(),vsCode->GetBufferSize(),nullptr,&vs),"Create realtime VS");check(device->CreatePixelShader(psCode->GetBufferPointer(),psCode->GetBufferSize(),nullptr,&ps),"Create realtime PS");
  D3D11_BUFFER_DESC cd{};cd.ByteWidth=sizeof(Layout);cd.Usage=D3D11_USAGE_DEFAULT;cd.BindFlags=D3D11_BIND_CONSTANT_BUFFER;D3D11_SUBRESOURCE_DATA initial{&layout,0,0};ComPtr<ID3D11Buffer> cb;check(device->CreateBuffer(&cd,&initial,&cb),"Create realtime geometry");
  bool surfaceDrawn=false;
  auto resizeSurface=[&]{
    context->OMSetRenderTargets(0,nullptr,nullptr);rtv.Reset();backbuffer.Reset();staging.Reset();lastDraw.Reset();
    ow=window.state.width;oh=window.state.height;validateOutputBudget(source,ow,oh,options.mono);
    check(chain->ResizeBuffers(2,ow,oh,DXGI_FORMAT_R8G8B8A8_UNORM,0),"Resize own presentation buffers");
    check(chain->GetBuffer(0,IID_PPV_ARGS(&backbuffer)),"Get resized own backbuffer");backbuffer->GetDesc(&bd);
    if(bd.Width!=ow||bd.Height!=oh||bd.Format!=DXGI_FORMAT_R8G8B8A8_UNORM||bd.SampleDesc.Count!=1||bd.ArraySize!=1||bd.MipLevels!=1)throw std::runtime_error("Resized backbuffer differs from presentation geometry");
    check(device->CreateRenderTargetView(backbuffer.Get(),&rd,&rtv),"Create resized own RTV");
    bd.Usage=D3D11_USAGE_DEFAULT;bd.BindFlags=0;bd.CPUAccessFlags=0;bd.MiscFlags=0;check(device->CreateTexture2D(&bd,nullptr,&lastDraw),"Create resized retained draw");
    bd.Usage=D3D11_USAGE_STAGING;bd.CPUAccessFlags=D3D11_CPU_ACCESS_READ;check(device->CreateTexture2D(&bd,nullptr,&staging),"Create resized snapshot staging");
    layout=options.mono?makeMonoLayout(source.Width,source.Height,ow,oh,displayAspect):makeLayout(source.Width,source.Height,ow,oh,true,displayAspect);
    context->UpdateSubresource(cb.Get(),0,nullptr,&layout,0,0);surfaceDrawn=false;
    journal.write("presentation_geometry","\"fullscreen\":"+std::string(window.fullscreen?"true":"false")+",\"output_pixels\":["+std::to_string(ow)+","+std::to_string(oh)+"],\"content_rect\":["+std::to_string(layout.contentX)+","+std::to_string(layout.contentY)+","+std::to_string(layout.contentWidth)+","+std::to_string(layout.contentHeight)+"],\"display_aspect\":"+aspectJson(displayAspect)+",\"runtime_reopened\":false");
  };
  D3D11_QUERY_DESC qd{D3D11_QUERY_EVENT,0};ComPtr<ID3D11Query> query;check(device->CreateQuery(&qd,&query),"Create first/last GPU completion query");
  auto draw=[&]{auto rawRtv=rtv.Get();auto rawCb=cb.Get();D3D11_VIEWPORT vp{0,0,float(ow),float(oh),0,1};context->RSSetViewports(1,&vp);context->OMSetRenderTargets(1,&rawRtv,nullptr);context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);context->VSSetShader(vs.Get(),nullptr,0);context->PSSetShader(ps.Get(),nullptr,0);context->PSSetConstantBuffers(0,1,&rawCb);context->PSSetShaderResources(0,2,runtime.mirrors.data());context->Draw(3,0);stats.draws++;
    std::array<ID3D11ShaderResourceView*,2> none{nullptr,nullptr};context->PSSetShaderResources(0,2,none.data());context->OMSetRenderTargets(0,nullptr,nullptr);};
  auto snapshot=[&](const fs::path& path){LONGLONG begin=clockQpc();control.budget(500);context->CopyResource(staging.Get(),lastDraw.Get());gpuCompleteLive(context,query.Get(),control.deadline()-500);D3D11_MAPPED_SUBRESOURCE m{};check(context->Map(staging.Get(),0,D3D11_MAP_READ,0,&m),"Map own snapshot");std::vector<Pixel> pixels(size_t(ow)*oh);for(UINT y=0;y<oh;y++)memcpy(pixels.data()+size_t(y)*ow,static_cast<const char*>(m.pData)+size_t(y)*m.RowPitch,size_t(ow)*sizeof(Pixel));context->Unmap(staging.Get(),0);control.budget(500);savePpm(path,pixels,ow,oh);auto h=hashFile(path);stats.snapshotApi.add(clockQpc()-begin);return h;};
  LARGE_INTEGER qpc{},frequency{};if(!QueryPerformanceFrequency(&frequency)||!QueryPerformanceCounter(&qpc))throw std::runtime_error("QPC unavailable");stats.startQpc=qpc.QuadPart;stats.qpcFrequency=frequency.QuadPart;
  stats.maxFps=options.maxFps;FrameCap cap(frequency.QuadPart,options.maxFps,qpc.QuadPart);
  PrivateHighResWait capWait;
  journal.write("cap_wait_policy","\"private_high_resolution_timer\":true,\"global_timeBeginPeriod\":false,\"qpc_due_guard_unchanged\":true");
  window.show(journal,options.gui.pid,gamePid);ULONGLONG nextGuard=0;bool first=true;
  try{
    for(;;){
      window.pump();ULONGLONG now=GetTickCount64();
      if(window.state.invalidSize||window.state.invalidDpi||window.state.destroyed)throw std::runtime_error(std::string("Own window geometry/DPI/destroyed guard failed (size=")+(window.state.invalidSize?"1":"0")+", dpi="+(window.state.invalidDpi?"1":"0")+", destroyed="+(window.state.destroyed?"1":"0")+")");
      if(window.state.closeRequested){stats.reason="WM_CLOSE";control.beginStop("WM_CLOSE");break;}
      if(auto reason=control.requestedStop()){stats.reason=reason;control.beginStop(reason);break;}
      if(system&&system->PollNextEvent){
        VREvent_t vrEvent{};bool openVrQuit=false;
        while(system->PollNextEvent(&vrEvent,sizeof(vrEvent))){
          if(isOpenVrQuitEvent(vrEvent.eventType)){
            journal.write("openvr_quit","\"event_type\":700,\"acknowledged\":"+(system->AcknowledgeQuit_Exiting?std::string("true"):std::string("false")));
            if(system->AcknowledgeQuit_Exiting)system->AcknowledgeQuit_Exiting();
            stats.reason="openvr_quit";control.beginStop("openvr_quit");openVrQuit=true;break;
          }
        }
        if(openVrQuit)break;
      }
      if(control.channels&&control.channels->fullscreen.value&&eventSignaled(control.channels->fullscreen.value)){window.toggleFullscreen(journal,options.gui.pid,gamePid);resizeSurface();}
      control.budget(500);
      if(now>=nextGuard){guards();window.ensureZOrder(options.gui.pid,gamePid,false,journal);window.validate();exactMonitor(options.bounds);if(GetForegroundWindow()==window.hwnd)throw std::runtime_error("Own noactivate window became foreground");journal.write("observation","\"timing\":"+timingJson(runtime.compositor,gamePid)+",\"counters\":"+statsJson(stats));control.madeProgress();nextGuard=GetTickCount64()+500;}
      if(!QueryPerformanceCounter(&qpc))throw std::runtime_error("QPC unavailable in cap scheduler");
      if(!cap.due(qpc.QuadPart)){LONGLONG begin=clockQpc();capWait.wait(cap.next,frequency.QuadPart,control.deadline()-500,true);stats.capWait.add(clockQpc()-begin);continue;}
      LONGLONG getterBegin=clockQpc();Compositor_FrameTiming frame{};frame.m_nSize=sizeof(frame);bool gotFrame=runtime.compositor->GetFrameTiming(&frame,0);stats.getFrameTiming.add(clockQpc()-getterBegin);if(!gotFrame)throw std::runtime_error("GetFrameTiming for cap/dedup failed");
      bool advanced=stats.indices.observe(frame.m_nFrameIndex);control.observedSource(advanced);
      if(!advanced||window.state.minimized){
        if(!QueryPerformanceCounter(&qpc))throw std::runtime_error("QPC unavailable after duplicate-index getter");cap.advance(qpc.QuadPart);continue;
      }
      LONGLONG drawBegin=clockQpc();draw();
      // Anchor the next draw to the ACTUAL completed Draw call. A slow getter
      // must not leave an expired pre-getter deadline allowing a 1ms burst.
      if(!QueryPerformanceCounter(&qpc))throw std::runtime_error("QPC unavailable after actual Draw");stats.drawApi.add(qpc.QuadPart-drawBegin);if(stats.lastDrawQpc){LONGLONG dt=qpc.QuadPart-stats.lastDrawQpc;stats.minDrawInterval=std::min(stats.minDrawInterval,dt);stats.maxDrawInterval=std::max(stats.maxDrawInterval,dt);}else stats.firstDrawQpc=qpc.QuadPart;stats.lastDrawQpc=qpc.QuadPart;cap.advance(qpc.QuadPart);
      LONGLONG copyBegin=clockQpc();context->CopyResource(lastDraw.Get(),backbuffer.Get());surfaceDrawn=true;stats.copyApi.add(clockQpc()-copyBegin);if(first){firstHash=snapshot(options.output/(options.mono?L"first-2d-left.ppm":L"first-half-sbs.ppm"));first=false;}
      stats.presentAttempts++;LONGLONG presentBegin=clockQpc();HRESULT hr=chain->Present(1,0);stats.presentApi.add(clockQpc()-presentBegin);
      if(hr==DXGI_STATUS_OCCLUDED){stats.presentOccluded++;Sleep(16);}
      else if(hr==S_OK){stats.presentSuccess++;bool wasReady=control.ready;control.madeReady();if(!wasReady)journal.write("ready","\"state\":\"Running\",\"first_s_ok_present\":true");}
      else {stats.presentErrors++;check(hr,"Own swapchain Present");throw std::runtime_error("Unexpected non-S_OK Present status");}
    }
    if(!skipPostLoopPinCheck(stats.reason))guards();
    control.budget(500);
    if(firstHash.empty())throw std::runtime_error("Realtime ended before first snapshot/presentation; no uninitialized last-draw snapshot saved");
    if(surfaceDrawn)lastHash=snapshot(options.output/(options.mono?L"last-2d-left.ppm":L"last-half-sbs.ppm"));
    else journal.write("last_snapshot_unavailable","\"reason\":\"No draw after the last presentation change; no uninitialized pixels retained\"");
    if(stats.presentSuccess==0)throw std::runtime_error("No S_OK Present observed; preview remains unconfirmed");
  }catch(...){control.beginStop("render_loop_failure");QueryPerformanceCounter(&qpc);stats.endQpc=qpc.QuadPart;context->ClearState();context->Flush();throw;}
  QueryPerformanceCounter(&qpc);stats.endQpc=qpc.QuadPart;context->ClearState();context->Flush();
  journal.write("render_loop_finished","\"counters\":"+statsJson(stats));
}

static int realtimeWorker(const RealtimeOptions& options){
  ULONGLONG deadline=options.deadline;deadlineCheck(deadline);
  if(deadline-GetTickCount64()>(options.policy==RunPolicy::SessionLease?15000ULL:90000ULL))throw std::runtime_error("Realtime worker startup/preview deadline exceeds policy");
  verifySupervisorIdentity(options.parentPid,options.parentCreation);
  Handle parent(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,options.parentPid));
  Pin parentPin{options.parentPid,options.parentCreation,ownImage().wstring()};
  if(!parent.value)throw std::runtime_error("Cannot open supervisor identity");validateProcess(parent.value,parentPin);
  Pins pinValues=loadPins(options.pins);ProcessPins pins(pinValues);const fs::path library=openVrLibrary(pinValues);checkPinnedFiles(options.selfHash,library);deadlineCheck(deadline);
  createFreshDirectory(options.output);Journal journal(options.output/L"events.jsonl");
  RunControl control(options);
  journal.write("pins_and_hashes_validated","\"deadline_tick\":"+std::to_string(deadline)+",\"captured_filetime\":"+json(std::to_string(pinValues.captured)));
  Runtime runtime;ComPtr<ID3D11Device> device;ComPtr<ID3D11DeviceContext> context;
  bool ok=false;std::string error,firstHash,lastHash;unsigned acquired=0;RealtimeStats stats;stats.maxFps=options.maxFps;
  try{
    enablePhysicalDpi();exactMonitor(options.bounds);control.checkpoint();
    pins.validate();validateFresh(pinValues,utcFileTime());checkPinnedFiles(options.selfHash,library);deadlineCheck(deadline);
    runtime.dll=LoadLibraryExW(library.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
    if(!runtime.dll)throw std::runtime_error("LoadLibraryEx pinned DLL failed");
    using Init=uint32_t(__cdecl*)(EVRInitError*,EVRApplicationType);
    using Get=void*(__cdecl*)(const char*,EVRInitError*);
    auto init=reinterpret_cast<Init>(GetProcAddress(runtime.dll,"VR_InitInternal"));
    auto get=reinterpret_cast<Get>(GetProcAddress(runtime.dll,"VR_GetGenericInterface"));
    runtime.shutdown=reinterpret_cast<Runtime::Shutdown>(GetProcAddress(runtime.dll,"VR_ShutdownInternal"));
    if(!init||!get||!runtime.shutdown)throw std::runtime_error("Required exact OpenVR export absent");
    control.checkpoint();pins.validate();
    EVRInitError initError=EVRInitError_VRInitError_None;
    init(&initError,EVRApplicationType_VRApplication_Background);
    runtime.initialized=initError==EVRInitError_VRInitError_None;
    journal.write("vr_init","\"application_type\":3,\"error\":"+std::to_string(initError));
    if(initError!=EVRInitError_VRInitError_None)throw std::runtime_error("Background VR_Init failed error "+std::to_string(initError));
    control.checkpoint();pins.validate();
    EVRInitError interfaceError=EVRInitError_VRInitError_None;
    auto system=reinterpret_cast<VR_IVRSystem_FnTable*>(get("FnTable:IVRSystem_026",&interfaceError));
    if(!system||interfaceError)throw std::runtime_error("IVRSystem_026 unavailable error "+std::to_string(interfaceError));
    runtime.compositor=reinterpret_cast<VR_IVRCompositor_FnTable*>(get("FnTable:IVRCompositor_029",&interfaceError));
    if(!runtime.compositor||interfaceError)throw std::runtime_error("IVRCompositor_029 unavailable error "+std::to_string(interfaceError));
    if(!runtime.compositor->GetMirrorTextureD3D11||!runtime.compositor->ReleaseMirrorTextureD3D11||
       !runtime.compositor->GetFrameTiming||!runtime.compositor->GetCurrentSceneFocusProcess||
       !runtime.compositor->GetLastFrameRenderer||!system->GetDXGIOutputInfo||!system->GetOutputDevice||
       !system->GetProjectionRaw||!system->GetProjectionMatrix||!system->GetEyeToHeadTransform||!system->PollNextEvent)
      throw std::runtime_error("Required function pointer absent");
    journal.write("projection","\"eyes\":"+projectionJson(system));control.checkpoint();pins.validate();
    std::array<float,4> leftRaw{},rightRaw{};
    system->GetProjectionRaw(EVREye_Eye_Left,&leftRaw[0],&leftRaw[1],&leftRaw[2],&leftRaw[3]);
    system->GetProjectionRaw(EVREye_Eye_Right,&rightRaw[0],&rightRaw[1],&rightRaw[2],&rightRaw[3]);
    double displayAspect=stereoFovAspect(leftRaw,rightRaw,options.mono);
    journal.write("timing_before_acquire","\"timing\":"+timingJson(runtime.compositor,pinValues.game.pid));
    int32_t index=-1;uint64_t wantedLuid=0;
    system->GetDXGIOutputInfo(&index);system->GetOutputDevice(&wantedLuid,ETextureType_TextureType_DirectX,nullptr);
    if(index<0||wantedLuid==0)throw std::runtime_error("Runtime GPU index/LUID unavailable");
    ComPtr<IDXGIFactory1> factory;check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"Create live DXGI factory");
    ComPtr<IDXGIAdapter1> adapter;check(factory->EnumAdapters1(UINT(index),&adapter),"Runtime adapter index unavailable");
    DXGI_ADAPTER_DESC1 ad{};check(adapter->GetDesc1(&ad),"Runtime adapter description");
    uint64_t actualLuid=(uint64_t(uint32_t(ad.AdapterLuid.HighPart))<<32)|ad.AdapterLuid.LowPart;
    journal.write("adapter","\"index\":"+std::to_string(index)+",\"runtime_luid\":"+json(std::to_string(wantedLuid))+
      ",\"actual_luid\":"+json(std::to_string(actualLuid))+",\"description\":"+json(utf8(ad.Description))+
      ",\"software\":"+std::string((ad.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)?"true":"false"));
    if(actualLuid!=wantedLuid||(ad.Flags&DXGI_ADAPTER_FLAG_SOFTWARE))throw std::runtime_error("Runtime index/LUID mismatch or software GPU");
    D3D_FEATURE_LEVEL actualLevel{};const D3D_FEATURE_LEVEL levels[]{D3D_FEATURE_LEVEL_11_1,D3D_FEATURE_LEVEL_11_0};
    check(D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
      levels,2,D3D11_SDK_VERSION,&device,&actualLevel,&context),"Create compositor GPU D3D11 device");
    control.checkpoint();pins.validate();
    std::array<D3D11_TEXTURE2D_DESC,2> descriptions{};
    for(int eye=0;eye<2;eye++){
      control.checkpoint();pins.validate();void* raw=nullptr;
      EVRCompositorError e=runtime.compositor->GetMirrorTextureD3D11(EVREye(eye),device.Get(),&raw);
      runtime.mirrors[eye]=static_cast<ID3D11ShaderResourceView*>(raw);if(raw)acquired++;
      journal.write("mirror_acquire","\"eye\":"+std::to_string(eye)+",\"error\":"+std::to_string(e)+",\"nonnull\":"+(raw?"true":"false"));
      if(e!=EVRCompositorError_VRCompositorError_None||!raw)throw std::runtime_error("Mirror acquisition rejected or null, eye "+std::to_string(eye));
      descriptions[eye]=inspectMirror(runtime.mirrors[eye],journal,eye);
    }
    if(descriptions[0].Width!=descriptions[1].Width||descriptions[0].Height!=descriptions[1].Height||
       descriptions[0].Format!=descriptions[1].Format)throw std::runtime_error("Eye descriptions differ; no geometry guess");
    journal.write("capture_color_contract",descriptions[0].Format==DXGI_FORMAT_R8G8B8A8_TYPELESS?
      "\"source_texture_format\":27,\"source_srv_format\":29,\"output_texture_format\":28,\"output_rtv_format\":29,\"srgb_decode_encode\":true,\"ppm_rgb_codes\":\"sRGB\"":
      "\"srgb_decode_encode\":false,\"output_texture_format\":28,\"output_rtv_format\":28,\"ppm_rgb_codes\":\"source UNORM preserved\"");
    ULONGLONG nextFileHashCheck=0;
    // The loop consumes stop.request itself. Its final identity/hash guard must
    // not rethrow that already-consumed signal before the last snapshot.
    auto guards=[&]{control.budget(500);pins.validate();validateProcess(parent.value,parentPin);if(control.channels)control.channels->validateGui();if(!control.session())validateFresh(pinValues,utcFileTime());
      ULONGLONG now=GetTickCount64();if(now>=nextFileHashCheck){checkPinnedFiles(options.selfHash,library);nextFileHashCheck=now+1000;}};
    guards();journal.write("timing_before_window","\"timing\":"+timingJson(runtime.compositor,pinValues.game.pid));
    realtimeLoop(device.Get(),context.Get(),factory.Get(),runtime,system,pinValues.game.pid,descriptions[0],displayAspect,options,journal,guards,control,stats,firstHash,lastHash);
    if(!skipPostLoopPinCheck(stats.reason))pins.validate();
    ok=true;

  }catch(const RealtimeNormalStop& stopped){ok=true;stats.reason=stopped.reason;journal.write("normal_early_stop","\"reason\":"+json(stats.reason));}
  catch(const std::exception& e){control.beginStop("worker_failure");error=e.what();journal.write("failure","\"message\":"+json(error));}
  control.beginStop(ok?"normal_worker_stop":"worker_failure");
  if(context){context->ClearState();context->Flush();}
  journal.write("cleanup_begin","\"acquired_nonnull\":"+std::to_string(acquired));
  runtime.cleanup();context.Reset();device.Reset();
  journal.write("cleanup_end","\"mirror_api_releases\":"+std::to_string(runtime.released)+",\"runtime_shutdown_completed\":"+(runtime.shutdownCompleted?"true":"false"));
  std::ofstream result(options.output/L"worker.json",std::ios::binary);
  auto evidence=snapshotEvidence(firstHash,lastHash);
  result<<"{\"passed\":"<<(ok?"true":"false")<<",\"error\":"<<json(error)
    <<",\"run_policy\":"<<json(control.session()?"session":"preview")
    <<",\"cleanup_confirmed\":true,\"acquired_nonnull\":"<<acquired<<",\"mirror_api_releases\":"<<runtime.released
    <<",\"view_mode\":"<<json(options.mono?"2D-left":"3D-HSBS")
    <<",\"first_image_sha256\":"<<json(firstHash)<<",\"last_image_sha256\":"<<json(lastHash)
    <<",\"first_sbs_sha256\":"<<(options.mono?"null":json(firstHash))<<",\"last_sbs_sha256\":"<<(options.mono?"null":json(lastHash))
    <<",\"hashes_differ\":"<<(evidence.differ?"true":"false")
    <<",\"unchanged_or_inconclusive\":"<<(evidence.inconclusive?"true":"false")
    <<",\"preview_api_present_observed\":"<<(stats.presentSuccess?"true":"false")
    <<",\"pair_atomicity_proven\":false,\"semantic_freshness_proven\":false,\"energy_measured\":false"
    <<",\"realtime_counters\":"<<statsJson(stats)<<",\"deadline_tick\":"<<control.deadline()<<",\"end_tick\":"<<GetTickCount64()<<"}\n";
  result.close();if(!result)throw std::runtime_error("Cannot write worker result");return ok?0:1;
}
static int realtimeSupervisor(const RealtimeOptions& options,ULONGLONG entryTick){
  bool session=options.policy==RunPolicy::SessionLease;
  ULONGLONG deadline=entryTick+(session?15000:options.seconds*1000ULL);deadlineCheck(deadline);
  if(stopRequested(options.stopFile))throw std::runtime_error("Stop marker must be absent before session start");
  std::unique_ptr<SessionChannels> channels;if(session)channels=std::make_unique<SessionChannels>(options,true);
  Pins pins=loadPins(options.pins);ProcessPins processPins(pins);std::string selfHash=hashFile(ownImage());
  checkPinnedFiles(selfHash,openVrLibrary(pins));deadlineCheck(deadline);createFreshDirectory(options.output);
  Journal journal(options.output/L"supervisor-events.jsonl");
  journal.write("realtime_start","\"entry_tick\":"+std::to_string(entryTick)+",\"deadline_tick\":"+std::to_string(deadline)+",\"worker_sha256\":"+json(selfHash)+",\"stop_file\":"+json(utf8(options.stopFile.c_str()))+",\"requested_bounds\":"+rectJson(boundsRect(options.bounds))+",\"default_or_requested_seconds\":"+std::to_string(options.seconds));
  uint64_t parentCreation=processCreation(GetCurrentProcess());
  std::wstring command=quoteArg(ownImage().wstring())+L" --worker-realtime --execute --pins "+quoteArg(options.pins.wstring())+
    L" --output "+quoteArg((options.output/L"worker").wstring())+L" --stop-file "+quoteArg(options.stopFile.wstring())+
    L" --display-bounds "+quoteArg(boundsText(options.bounds))+L" --max-fps "+std::to_wstring(options.maxFps)+L" --view-mode "+(options.mono?L"2D":L"3D")+(options.fullscreen?L" --fullscreen-borderless":L"")+L" --self-sha256 "+wideUtf8(selfHash)+
    L" --parent-pid "+std::to_wstring(GetCurrentProcessId())+L" --parent-creation "+std::to_wstring(parentCreation)+
    L" --deadline-tick "+std::to_wstring(deadline)+sessionArguments(options);
  deadlineCheck(deadline);processPins.validate();
  if(channels)return superviseSessionWorker(command,options,journal,entryTick,*channels);
  return superviseOwnWorker(command,options.output,journal,entryTick,deadline);
}
static int realtimeContractTests(){
  unsigned count=0;auto expect=[&](bool v,const char* name){if(!v)throw std::runtime_error(std::string("Realtime pure check failed: ")+name);count++;};
  auto rejects=[&](auto fn){try{fn();return false;}catch(const std::exception&){return true;}};
  auto b=parseDisplayBounds(L"-3840,2323,3840,2160");expect(b.x==-3840&&b.y==2323&&b.width==3840&&b.height==2160,"signed physical bounds");
  RECT r=fitOuterRect(b,1300,800);expect(sameRect(r,RECT{-2570,3003,-1270,3803}),"independent centered rectangle");
  expect(rectInside(r,boundsRect(b)),"fitted rect inside monitor");
  expect(rejects([&]{parseDisplayBounds(L"0,0,0,720");}),"zero width");
  expect(rejects([&]{parseDisplayBounds(L"0,0,1280,-1");}),"negative height");
  expect(rejects([&]{parseDisplayBounds(L"2147483647,0,1,720");}),"right overflow");
  expect(rejects([&]{parseDisplayBounds(L"0,2147483647,1280,1");}),"bottom overflow");
  expect(rejects([&]{parseDisplayBounds(L"-2147483649,0,1280,720");}),"signed underflow");
  expect(rejects([&]{parseDisplayBounds(L"0,0,1280,720,1");}),"extra coordinate");
  expect(rejects([&]{parseDisplayBounds(L"0,0,1280");}),"missing coordinate");
  expect(rejects([&]{parseDisplayBounds(L"0,0,1280.0,720");}),"fraction coordinate");
  expect(rejects([&]{fitOuterRect(DisplayBounds{0,0,1280,720},1300,800);}),"client decorations cannot fit");
  expect(sameRect(fitOuterRect(DisplayBounds{-100,-100,1300,800},1300,800),RECT{-100,-100,1200,700}),"exact fit");
  validateStopPath(fs::path(L"C:\\OfflineFixture\\new"),fs::path(L"C:\\OfflineFixture\\new\\stop.request"),false);count++;
  expect(rejects([&]{validateStopPath(fs::path(L"C:\\OfflineFixture\\new"),fs::path(L"C:\\OfflineFixture\\other\\stop.request"),false);}),"foreign stop parent");
  expect(rejects([&]{validateStopPath(fs::path(L"C:\\OfflineFixture\\new"),fs::path(L"C:\\OfflineFixture\\new\\other.txt"),false);}),"unsafe stop leaf");
  expect(rejects([&]{validateStopPath(fs::path(L"C:\\OfflineFixture\\new"),fs::path(L"relative\\stop.request"),false);}),"relative stop");
  validateStopPath(fs::path(L"C:\\OfflineFixture\\new\\worker"),fs::path(L"C:\\OfflineFixture\\new\\stop.request"),true);count++;
  auto parse=[&](std::vector<std::wstring> args){std::vector<wchar_t*> ptrs;for(auto& a:args)ptrs.push_back(a.data());return parseRealtimeOptions(int(ptrs.size()),ptrs.data(),false);};
  std::vector<std::wstring> args{L"probe",L"--supervise-realtime",L"--execute",L"--pins",L"C:\\OfflineFixture\\pins.txt",L"--output",L"C:\\OfflineFixture\\new",L"--stop-file",L"C:\\OfflineFixture\\new\\stop.request",L"--display-bounds",L"-3840,2323,3840,2160"};
  expect(parse(args).seconds==30,"default30s");args.push_back(L"--seconds");args.push_back(L"90");expect(parse(args).seconds==90,"maximum90s");
  args.back()=L"91";expect(rejects([&]{parse(args);}),"over90 refused");args.back()=L"2";expect(rejects([&]{parse(args);}),"under3 refused");
  args.back()=L"3";expect(parse(args).seconds==3,"minimum3s");args.erase(args.begin()+2);expect(rejects([&]{parse(args);}),"missing execute");
  args.insert(args.begin()+2,L"--execute");args.push_back(L"--unknown");args.push_back(L"x");expect(rejects([&]{parse(args);}),"unknown flag");args.pop_back();args.pop_back();args.push_back(L"--execute");expect(rejects([&]{parse(args);}),"duplicate execute");
  RealtimeStats stats;stats.startQpc=100;stats.endQpc=1100;stats.qpcFrequency=1000;expect(statsJson(stats).find("render_loop_elapsed_seconds\":1,")!=std::string::npos,"completed positive elapsed");
  LARGE_INTEGER now{},freq{};if(!QueryPerformanceCounter(&now)||!QueryPerformanceFrequency(&freq))throw std::runtime_error("QPC unavailable in pure stats fixture");stats.startQpc=now.QuadPart;stats.endQpc=0;stats.qpcFrequency=freq.QuadPart;
  expect(statsJson(stats).find("render_loop_elapsed_seconds\":-")==std::string::npos,"live observation end0 never negative");
  expect(!snapshotEvidence("first","").differ&&snapshotEvidence("first","").inconclusive,"missing last never fresh");
  expect(!snapshotEvidence("","last").differ&&snapshotEvidence("","last").inconclusive,"missing first never fresh");
  expect(!snapshotEvidence("same","same").differ&&snapshotEvidence("same","same").inconclusive,"unchanged snapshots inconclusive");
  expect(snapshotEvidence("first","last").differ&&!snapshotEvidence("first","last").inconclusive,"both different snapshots complete");
  FrameCap cap(10000000,60,0);expect(cap.period==166667&&cap.due(0),"60fps exact QPC ceil period");cap.advance(0);
  expect(!cap.due(166666)&&cap.due(166667),"cap cannot draw early");cap.advance(900000);
  expect(cap.next==1066667&&!cap.due(900001),"late cap no catchup burst");
  FrameCap getterLag(10000000,60,0);expect(getterLag.due(0),"getter begins at eligible time");getterLag.advance(500000);
  expect(!getterLag.due(510000)&&getterLag.due(666667),"50ms getter lag cannot cause 1ms draw burst");
  FrameCap cap30(10000000,30,0),cap90(10000000,90,0);expect(cap30.period==333334&&cap90.period==111112,"cap endpoint periods");
  expect(rejects([&]{FrameCap invalid(0,60,0);}),"zero QPC frequency");
  expect(rejects([&]{FrameCap invalid(1000,29,0);}),"fps below minimum");
  expect(rejects([&]{FrameCap invalid(1000,91,0);}),"fps above maximum");
  expect(rejects([&]{cap.advance(LLONG_MAX);}),"cap tick overflow");
  FrameIndices indices;expect(indices.observe(100),"first index draws");expect(!indices.observe(100)&&indices.repeats==1,"same index skips");
  expect(indices.observe(103)&&indices.forwardGaps==2&&indices.forwardTransitions==1,"forward gap not submit claim");
  FrameIndices wrap;wrap.observe(0xfffffffeU);expect(wrap.observe(1)&&wrap.wrapForward==1&&wrap.forwardGaps==2,"unsigned forward wrap");
  FrameIndices reset;reset.observe(100);expect(rejects([&]{reset.observe(99);})&&reset.backwardOrReset==1,"backward/reset ambiguous refuses");
  FrameIndices half;half.observe(0);expect(rejects([&]{half.observe(0x80000000U);}),"half range ambiguity refuses");
  D3D11_TEXTURE2D_DESC source{};source.Width=6912;source.Height=6336;validateOutputBudget(source,3840,2160);count++;
  expect(rejects([&]{validateOutputBudget(source,7680,4320);}),"combined source/output budget excessive");
  expect(rejects([&]{validateOutputBudget(source,3839,2160);}),"odd HSBS width refuses");
  auto baseArgs=args;baseArgs.pop_back();
  expect(parse(baseArgs).maxFps==60&&!parse(baseArgs).fullscreen,"default cap60 caption");
  baseArgs.push_back(L"--fullscreen-borderless");baseArgs.push_back(L"--max-fps");baseArgs.push_back(L"90");
  expect(parse(baseArgs).fullscreen&&parse(baseArgs).maxFps==90,"fullscreen flag cap90");
  baseArgs.back()=L"29";expect(rejects([&]{parse(baseArgs);}),"CLI low cap refuses");baseArgs.back()=L"91";expect(rejects([&]{parse(baseArgs);}),"CLI high cap refuses");
  baseArgs.back()=L"30";baseArgs.push_back(L"--fullscreen-borderless");expect(rejects([&]{parse(baseArgs);}),"duplicate fullscreen flag refuses");
  auto rectOf=[](const Layout& l){return std::array<UINT,4>{l.contentX,l.contentY,l.contentWidth,l.contentHeight};};
  DisplayBounds toggleBounds{-3840,2323,3840,2160};RECT saved{-3000,2500,-1680,3330};
  auto fullGeometry=presentationGeometry(toggleBounds,true,saved,1280,720);
  expect(sameRect(fullGeometry.outer,boundsRect(toggleBounds))&&fullGeometry.width==3840&&fullGeometry.height==2160,"fullscreen uses exact physical monitor and client");
  auto work=usableBounds(toggleBounds,RECT{-3840,2323,0,4339});
  auto usable=presentationGeometry(work,true,saved,1280,720);
  expect(usable.height==2016&&usable.width==3840&&usable.outer.bottom==4339,"300 percent taskbar does not cover the picture");
  expect(usableBounds(toggleBounds,RECT{-3768,2323,0,4483}).x==-3768,"left taskbar offsets the picture");
  expect(rejects([&]{usableBounds(toggleBounds,RECT{0,0,1920,1080});}),"other monitor work area refused");
  auto restoredGeometry=presentationGeometry(toggleBounds,false,saved,1280,720);
  expect(sameRect(restoredGeometry.outer,saved)&&restoredGeometry.width==1280&&restoredGeometry.height==720,"windowed position and client restored independently of monitor origin");
  auto fullPlacement=presentationPlacement(true),normalPlacement=presentationPlacement(false);
  expect(fullPlacement.after==HWND_NOTOPMOST&&normalPlacement.after==HWND_NOTOPMOST,"fullscreen and windowed stay out of topmost band");
  for(auto placement:{fullPlacement,normalPlacement}){
    expect(placement.after!=HWND_TOPMOST,"presentation never requests HWND_TOPMOST");
    expect((placement.flags&SWP_NOACTIVATE)!=0&&(placement.flags&SWP_NOZORDER)!=0,"presentation preserves z-order by default without activation");
    expect((placement.extended&WS_EX_NOACTIVATE)!=0,"all presentation windows remain non-activating");
    expect((placement.extended&WS_EX_TOPMOST)==0,"presentation never sets WS_EX_TOPMOST");
  }
  // Pure Z-order placement rule (above game, never above Manager/instructions or user foreground window).
  {
    HWND hOwn=reinterpret_cast<HWND>(uintptr_t(0x1001)),hGame=reinterpret_cast<HWND>(uintptr_t(0x2002));
    HWND hMgr=reinterpret_cast<HWND>(uintptr_t(0x3003)),hPad=reinterpret_cast<HWND>(uintptr_t(0x4004)),hSteam=reinterpret_cast<HWND>(uintptr_t(0x5005));
    expect(rectsIntersect(RECT{0,0,1920,1080},RECT{100,100,500,500}),"overlapping rects intersect");
    expect(!rectsIntersect(RECT{0,0,1920,1080},RECT{1920,0,3840,1080}),"adjacent monitors do not intersect");
    // Startup: game at top above Manager -> promote own window to HWND_TOP (above game).
    auto d1=decidePresentationZOrder({{hGame,20,false},{hMgr,10,true},{hPad,11,true}},hOwn,20,true);
    expect(d1.change&&d1.after==HWND_TOP,"B2 startup places presentation above top game window");
    // 2nd monitor startup with no Manager/game on target monitor -> HWND_TOP.
    auto d2=decidePresentationZOrder({},hOwn,20,true);
    expect(d2.change&&d2.after==HWND_TOP,"second monitor startup places presentation at normal top");
    // 2nd monitor startup with a Manager dialog on target monitor -> strictly below that Manager dialog.
    auto d3=decidePresentationZOrder({{hMgr,10,true},{hPad,11,true}},hOwn,20,true);
    expect(d3.change&&d3.after==hPad,"startup with Manager on target monitor places presentation below lowest Manager window");
    // Steady state on 1 monitor [Pad, Mgr, Own, Game] -> no Z-order change (keeps Manager in front, Own above Game).
    auto d4=decidePresentationZOrder({{hPad,11,true},{hMgr,10,true},{hOwn,30,false},{hGame,20,false}},hOwn,20,false);
    expect(!d4.change,"steady state [Pad, Mgr, Own, Game] needs no Z-order change");
    // Case [Pad, Game, Own] -> slide Own directly below Pad and above Game.
    auto d5=decidePresentationZOrder({{hPad,11,true},{hGame,20,false},{hOwn,30,false}},hOwn,20,false);
    expect(d5.change&&d5.after==hPad,"B-cap1 slides presentation below Pad and above Game");
    // SteamVR Status above Game [SteamVR, Game, Own] -> slide Own below SteamVR and above Game.
    auto d6=decidePresentationZOrder({{hSteam,40,false},{hGame,20,false},{hOwn,30,false}},hOwn,20,false);
    expect(d6.change&&d6.after==hSteam,"slides presentation below SteamVR Status and above Game");
    // After RCtrl+M SendBehind [Own, Game, Pad, Mgr] -> stays at top above Game.
    auto d7=decidePresentationZOrder({{hOwn,30,false},{hGame,20,false},{hPad,11,true},{hMgr,10,true}},hOwn,20,false);
    expect(!d7.change,"after RCtrl+M hide Manager, presentation stays cleanly at top");
    // Game jumped above Own at index 0 [Game, Own, Pad] -> slide Own to HWND_TOP above Game.
    auto d8=decidePresentationZOrder({{hGame,20,false},{hOwn,30,false},{hPad,11,true}},hOwn,20,false);
    expect(d8.change&&d8.after==HWND_TOP,"game jumping to index 0 triggers slide to HWND_TOP above game");
  }
  expect(rectOf(makeMonoLayout(384,352,1280,720))==std::array<UINT,4>{247,0,785,720},"mono 12x11 full eye720");
  expect(rectOf(makeMonoLayout(384,352,3840,2160))==std::array<UINT,4>{742,0,2356,2160},"mono 12x11 full eye4k");
  expect(rectOf(makeMonoLayout(640,360,1024,768))==std::array<UINT,4>{0,96,1024,576},"mono wide letterbox");
  expect(rectOf(makeMonoLayout(360,640,1280,720))==std::array<UINT,4>{437,0,405,720},"mono portrait pillarbox");
  expect(rectOf(makeMonoLayout(384,352,1281,721))==std::array<UINT,4>{247,0,786,721},"mono accepts odd output width");
  expect(rejects([&]{makeMonoLayout(0,352,1280,720);}),"mono zero source refuses");
  expect(rejects([&]{makeMonoLayout(384,352,8193,720);}),"mono excessive output refuses");
  // Fit each eye to the HMD FOV aspect ratio (~1.1106:1) without cropping.
  std::array<float,4> pfdmRaw{-1.11061263f,1.11061263f,-1.0f,1.0f};
  double pfdmAspect=stereoFovAspect(pfdmRaw,pfdmRaw,false);
  expect(std::fabs(pfdmAspect-1.11061263)<1e-6,"PFD MR FOV aspect from GetProjectionRaw");
  expect(std::fabs(stereoFovAspect(pfdmRaw,pfdmRaw,true)-1.11061263)<1e-6,"mono left-eye FOV aspect");
  expect(rectOf(makeMonoLayout(4096,4076,3840,2160,pfdmAspect))==std::array<UINT,4>{720,0,2399,2160},"2D 4K FOV aspect 1.1106 uncropped with pillarbox");
  expect(rectOf(makeLayout(4096,4076,3840,2160,true,pfdmAspect))==std::array<UINT,4>{360,0,1199,2160},"3D HSBS 4K FOV aspect 1.1106 symmetric halves");
  expect(rectOf(makeMonoLayout(4096,4076,1920,1080,pfdmAspect))==std::array<UINT,4>{360,0,1199,1080},"2D 1080p FOV aspect");
  expect(rectOf(makeLayout(4096,4076,1920,1080,true,pfdmAspect))==std::array<UINT,4>{180,0,600,1080},"3D HSBS 1080p FOV aspect");
  expect(rectOf(makeMonoLayout(4096,4076,1280,720,pfdmAspect))==std::array<UINT,4>{240,0,800,720},"2D 720p FOV aspect");
  expect(rectOf(makeLayout(4096,4076,1280,720,true,pfdmAspect))==std::array<UINT,4>{120,0,400,720},"3D HSBS 720p FOV aspect");
  expect(rectOf(makeMonoLayout(4096,4076,1024,1024,pfdmAspect))==std::array<UINT,4>{0,51,1024,922},"2D narrow monitor letterbox with FOV aspect");
  expect(rectOf(makeLayout(4096,4076,1024,1024,true,pfdmAspect))==std::array<UINT,4>{0,51,512,922},"3D HSBS narrow monitor letterbox with FOV aspect");
  expect(eyeFovAspect(0,0,-1,1)==0.0,"degenerate FOV falls back cleanly");
  expect(rejects([&]{makeMonoLayout(4096,4076,1280,720,9.0);}),"extreme mono FOV aspect refused");
  expect(rejects([&]{makeLayout(4096,4076,1280,720,true,9.0);}),"extreme stereo FOV aspect refused");
  validateOutputBudget(source,3839,2160,true);count++;
  std::vector<std::wstring> monoArgs{L"probe",L"--supervise-realtime",L"--execute",L"--pins",L"C:\\OfflineFixture\\pins.txt",L"--output",L"C:\\OfflineFixture\\new",L"--stop-file",L"C:\\OfflineFixture\\new\\stop.request",L"--display-bounds",L"-3840,2323,3840,2160"};
  expect(!parse(monoArgs).mono,"view default remains3D");
  monoArgs.push_back(L"--view-mode");monoArgs.push_back(L"2D");expect(parse(monoArgs).mono,"view2D selects left eye");
  monoArgs.back()=L"3D";expect(!parse(monoArgs).mono,"explicit3D remains HSBS");
  monoArgs.back()=L"both";expect(rejects([&]{parse(monoArgs);}),"unknown view refuses");
  expect(relativeTimer100ns(166667,10000000)==166667,"exact100ns timer conversion");
  expect(relativeTimer100ns(1,30000000)==1,"ceil sub100ns conversion");
  expect(rejects([&]{relativeTimer100ns(1,0);}),"zero timer frequency refused");
  expect(rejects([&]{relativeTimer100ns(1000001,10000000);}),"over100ms timer interval refused");
  // Transient WM_SIZE/WM_DPICHANGED during a requested fullscreen toggle must not trip the guard;
  // unexpected external size/DPI changes outside a toggle still trip it.
  {
    WindowState ws{};ws.width=1920;ws.height=1080;ws.changingPresentation=true;
    handleWindowSize(ws,SIZE_RESTORED,MAKELPARAM(1296,759));
    handleWindowDpiChanged(ws);
    expect(!ws.invalidSize&&!ws.invalidDpi&&!ws.closeRequested,"transient size/DPI during fullscreen toggle ignored");
    ws.changingPresentation=false;
    handleWindowSize(ws,SIZE_RESTORED,MAKELPARAM(1920,1080));
    expect(!ws.invalidSize&&!ws.closeRequested,"exact size after toggle accepted");
    handleWindowSize(ws,SIZE_MINIMIZED,MAKELPARAM(0,0));
    expect(ws.minimized&&!ws.invalidSize&&!ws.closeRequested,"minimize allowed");
    handleWindowSize(ws,SIZE_RESTORED,MAKELPARAM(1296,759));
    expect(ws.invalidSize&&ws.closeRequested,"unexpected size outside toggle still trips guard");
    WindowState wd{};wd.width=1920;wd.height=1080;
    handleWindowDpiChanged(wd);
    expect(wd.invalidDpi&&wd.closeRequested,"unexpected DPI change outside toggle still trips guard");
    expect(isOpenVrQuitEvent(EVREventType_VREvent_Quit)&&!isOpenVrQuitEvent(0),"OpenVR quit event detection");
    expect(skipPostLoopPinCheck("openvr_quit")&&!skipPostLoopPinCheck("stop_event"),"OpenVR quit skips post-loop pin guard");
  }
  std::cout<<"{\"passed\":true,\"checks\":"<<count<<",\"fullscreen_transition_guard\":true,\"non_topmost_presentation\":true,\"openvr_quit_clean_stop\":true,\"zorder_above_game_below_manager\":true,\"scope\":\"pure bounds/geometry/stop-path/options/QPC logic; no window/monitor/runtime/GPU/process query\"}\n";return 0;
}
static int capWaitCpuTest(const fs::path& output){
  createFreshDirectory(output);LARGE_INTEGER frequency{};if(!QueryPerformanceFrequency(&frequency))throw std::runtime_error("QPC frequency unavailable");
  ULONGLONG deadline=GetTickCount64()+9000;std::ostringstream report;
  report<<std::setprecision(17)<<"{\"passed\":true,\"scope\":\"CPU clock and private timer only; no window/message queue/monitor/GPU/OpenVR/headset/process query\",\"global_timer_resolution_changed\":false,\"qpc_frequency\":"<<frequency.QuadPart<<",\"observed_filetime\":"<<json(std::to_string(utcFileTime()))<<",\"modes\":[";
  for(unsigned mode=0;mode<2;mode++){
    std::unique_ptr<PrivateHighResWait> timer;if(mode)timer=std::make_unique<PrivateHighResWait>();
    std::vector<LONGLONG> draws,waits;FrameCap cap(frequency.QuadPart,60,clockQpc());
    while(draws.size()<120){deadlineCheck(deadline);LONGLONG now=clockQpc();
      if(!cap.due(now)){LONGLONG begin=now;if(mode)timer->wait(cap.next,frequency.QuadPart,deadline,false);else Sleep(1);waits.push_back(clockQpc()-begin);continue;}
      draws.push_back(now);cap.advance(now);
    }
    std::vector<LONGLONG> intervals;for(size_t i=1;i<draws.size();i++)intervals.push_back(draws[i]-draws[i-1]);
    bool strict=std::all_of(intervals.begin(),intervals.end(),[&](LONGLONG dt){return dt>=cap.period;});if(!strict)throw std::runtime_error("CPU fixture violated rigorous QPC cap");
    auto summary=[&](std::vector<LONGLONG> values){if(values.empty())return std::string("{\"count\":0}");std::sort(values.begin(),values.end());auto ms=[&](LONGLONG n){return double(n)*1000.0/double(frequency.QuadPart);};std::ostringstream s;s<<std::setprecision(17)<<"{\"count\":"<<values.size()<<",\"minimum_ms\":"<<ms(values.front())<<",\"median_ms\":"<<ms(values[values.size()/2])<<",\"p95_ms\":"<<ms(values[(values.size()-1)*95/100])<<",\"maximum_ms\":"<<ms(values.back())<<'}';return s.str();};
    double elapsed=double(draws.back()-draws.front())/double(frequency.QuadPart);
    if(mode)report<<',';report<<"{\"wait\":"<<json(mode?"private_high_resolution_waitable_timer":"legacy_Sleep_1")<<",\"draw_opportunities\":"<<draws.size()<<",\"elapsed_first_to_last_seconds\":"<<elapsed<<",\"interval_rate_per_second\":"<<double(draws.size()-1)/elapsed<<",\"strict_qpc_cap_preserved\":true,\"draw_intervals\":"<<summary(intervals)<<",\"wait_durations\":"<<summary(waits)<<'}';
  }
  report<<"]}\n";std::ofstream f(output/L"cpu-cap-wait.json",std::ios::binary);f<<report.str();f.close();if(!f)throw std::runtime_error("Cannot write CPU timer evidence");std::cout<<report.str();return 0;
}
