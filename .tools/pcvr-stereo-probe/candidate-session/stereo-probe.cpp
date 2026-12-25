#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <dxgi1_2.h>
#include <wrl/client.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#include "third_party/openvr/openvr_capi.h"

using Microsoft::WRL::ComPtr;
namespace fs = std::filesystem;
static_assert(sizeof(void*) == 8, "Only the inspected x64 ABI is supported");
static_assert(offsetof(VR_IVRCompositor_FnTable, GetMirrorTextureD3D11) == 280);
static_assert(offsetof(VR_IVRCompositor_FnTable, ReleaseMirrorTextureD3D11) == 288);
static_assert(offsetof(VR_IVRSystem_FnTable, GetDXGIOutputInfo) == 64);
static_assert(offsetof(VR_IVRSystem_FnTable, GetOutputDevice) == 72);
static_assert(EVREye_Eye_Left == 0 && EVREye_Eye_Right == 1);
static_assert(EVRApplicationType_VRApplication_Background == 3);

static const char* shader = R"HLSL(
cbuffer Layout : register(b0) {
  uint outputWidth; uint outputHeight; uint contentX; uint contentY;
  uint contentWidth; uint contentHeight; uint sourceWidth; uint sourceHeight;
};
Texture2D<float4> leftEye : register(t0);
Texture2D<float4> rightEye : register(t1);
float4 VS(uint vertex : SV_VertexID) : SV_Position {
  float2 p = float2((vertex << 1) & 2, vertex & 2);
  return float4(p * float2(2, -2) + float2(-1, 1), 0, 1);
}
float4 PS(float4 position : SV_Position) : SV_Target {
  uint x = uint(position.x); uint y = uint(position.y);
  uint halfWidth = outputWidth / 2;
  bool isRight = x >= halfWidth;
  uint ex = x - (isRight ? halfWidth : 0);
  if (ex < contentX || ex >= contentX + contentWidth ||
      y < contentY || y >= contentY + contentHeight) return float4(0,0,0,1);
  // Deliberately point-sampled, integer mapping: reproducible CPU/GPU oracle.
  uint sx = (ex - contentX) * sourceWidth / contentWidth;
  uint sy = (y - contentY) * sourceHeight / contentHeight;
  return isRight ? rightEye.Load(int3(sx,sy,0)) : leftEye.Load(int3(sx,sy,0));
}
// 2D is one complete left-eye image fitted without horizontal SBS compression.
// The right SRV remains retained for the unchanged ownership contract, unused here.
float4 PSMono(float4 position : SV_Position) : SV_Target {
  uint x = uint(position.x); uint y = uint(position.y);
  if (x < contentX || x >= contentX + contentWidth ||
      y < contentY || y >= contentY + contentHeight) return float4(0,0,0,1);
  uint sx = (x - contentX) * sourceWidth / contentWidth;
  uint sy = (y - contentY) * sourceHeight / contentHeight;
  return leftEye.Load(int3(sx,sy,0));
}
// Synthetic oracle test only: this is never selected by the live capture path.
float4 PSHalfLight(float4 position : SV_Position) : SV_Target {
  float4 value = PS(position);
  return float4(value.rgb * 0.5, value.a);
}
)HLSL";

struct Pixel { uint8_t r, g, b, a; };
static_assert(sizeof(Pixel) == 4);
struct Layout {
  UINT outputWidth, outputHeight, contentX, contentY;
  UINT contentWidth, contentHeight, sourceWidth, sourceHeight;
};
static_assert(sizeof(Layout) == 32);
struct CaseResult {
  std::string name; Layout layout{}; uint64_t pixels = 0, bad = 0;
  unsigned maxChannelError = 0; bool separated = false, bars = false;
  std::array<UINT,4> expectedContentRect{}; bool aspectLayoutValid = false;
  bool srgb = false, halfLight = false, srgbOutput = false, colorDescriptorsValid = false;
  uint64_t wrongMissingDecode = 0, wrongMissingEncode = 0, wrongBothMissing = 0;
  bool mono = false; uint64_t rightEyeDiscriminatingPixels = 0;
};
struct Report {
  std::string adapter, featureLevel; UINT vendor = 0, device = 0;
  DWORD luidLow = 0; LONG luidHigh = 0;
  bool debugLayer = false, software = false, queryCompleted = false;
  ULONG contextReferencesAfterRelease = ~0UL, deviceReferencesAfterRelease = ~0UL;
  std::vector<CaseResult> cases;
};

static std::string utf8(const wchar_t* text) {
  int n = WideCharToMultiByte(CP_UTF8, 0, text, -1, nullptr, 0, nullptr, nullptr);
  if (!n) return "";
  std::vector<char> buffer(static_cast<size_t>(n));
  WideCharToMultiByte(CP_UTF8, 0, text, -1, buffer.data(), n, nullptr, nullptr);
  return std::string(buffer.data());
}
static std::string json(const std::string& s) {
  std::ostringstream out; out << '"';
  for (unsigned char c : s) {
    if (c == '"' || c == '\\') out << '\\' << c;
    else if (c < 32) out << "\\u" << std::hex << std::setw(4) << std::setfill('0') << unsigned(c);
    else out << c;
  }
  out << '"'; return out.str();
}
static void check(HRESULT hr, const char* action) {
  if (FAILED(hr)) { std::ostringstream s; s << action << ": HRESULT 0x" << std::hex << uint32_t(hr); throw std::runtime_error(s.str()); }
}
static Pixel synthetic(UINT x, UINT y, UINT width, UINT height, bool right) {
  // Asymmetric eyes, horizontal and vertical gradients, orientation markers.
  if (x < width/8 && y < height/8) return right ? Pixel{0,255,255,255} : Pixel{255,255,0,255};
  if (x >= 7*width/8 && y >= 7*height/8) return right ? Pixel{255,0,255,255} : Pixel{255,255,255,255};
  if (right) return Pixel{13, uint8_t((x*5+y*11)&255), uint8_t(190+(x+y)%60), 255};
  return Pixel{uint8_t(190+x%60), uint8_t((x*17+y*3)&255), 17, 255};
}
static Pixel syntheticSrgb(UINT x, UINT y, UINT width, UINT height, bool right) {
  // Known low-code values around the sRGB knee, midtones and asymmetric eyes.
  static constexpr std::array<uint8_t,16> values{0,1,2,5,10,11,12,18,32,64,96,128,160,188,224,255};
  if(x<width/8&&y<height/8)return right?Pixel{255,128,10,255}:Pixel{10,128,255,255};
  if(x>=7*width/8&&y>=7*height/8)return right?Pixel{64,255,11,255}:Pixel{188,11,64,255};
  UINT p=(x+y*3)%16;
  return right?Pixel{values[(p+7)%16],values[(p+11)%16],values[(p+5)%16],255}:
    Pixel{values[p],values[(p+3)%16],values[(p+9)%16],255};
}
static double srgbDecodeCpu(uint8_t value) {
  double encoded=double(value)/255.0;
  return encoded<=0.04045?encoded/12.92:std::pow((encoded+0.055)/1.055,2.4);
}
static uint8_t srgbEncodeCpu(double linear) {
  double encoded=linear<=0.0031308?12.92*linear:1.055*std::pow(linear,1.0/2.4)-0.055;
  return uint8_t(std::clamp(std::lround(encoded*255.0),0L,255L));
}
static Pixel srgbExpectedCpu(Pixel source,bool halfLight,bool srgbOutput) {
  // Independent CPU IEC sRGB transfer oracle. No shader/RTV output is reused.
  double gain=halfLight?0.5:1.0;
  auto converted=[&](uint8_t v){double linear=srgbDecodeCpu(v)*gain;return srgbOutput?
    srgbEncodeCpu(linear):uint8_t(std::lround(linear*255.0));};
  return Pixel{converted(source.r),converted(source.g),converted(source.b),source.a};
}
struct OwnedTarget {
  ComPtr<ID3D11Texture2D> target,staging;
  ComPtr<ID3D11RenderTargetView> rtv;
};
static OwnedTarget createOwnedTarget(ID3D11Device* device,UINT width,UINT height,bool srgb) {
  // Shared by synthetic tests and live capture. The source path must
  // retain sRGB codes in PPM: SRV decodes to linear, RTV encodes back to sRGB.
  D3D11_TEXTURE2D_DESC d{};d.Width=width;d.Height=height;d.MipLevels=1;d.ArraySize=1;
  d.Format=srgb?DXGI_FORMAT_R8G8B8A8_TYPELESS:DXGI_FORMAT_R8G8B8A8_UNORM;
  d.SampleDesc.Count=1;d.Usage=D3D11_USAGE_DEFAULT;d.BindFlags=D3D11_BIND_RENDER_TARGET;
  OwnedTarget out;
  check(device->CreateTexture2D(&d,nullptr,&out.target),"Create owned output texture");
  D3D11_RENDER_TARGET_VIEW_DESC rd{};rd.Format=srgb?DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:DXGI_FORMAT_R8G8B8A8_UNORM;
  rd.ViewDimension=D3D11_RTV_DIMENSION_TEXTURE2D;
  check(device->CreateRenderTargetView(out.target.Get(),&rd,&out.rtv),"Create owned output RTV");
  d.Usage=D3D11_USAGE_STAGING;d.BindFlags=0;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
  check(device->CreateTexture2D(&d,nullptr,&out.staging),"Create owned staging texture");
  return out;
}
static double eyeFovAspect(float left, float right, float top, float bottom) {
  if (!std::isfinite(left) || !std::isfinite(right) || !std::isfinite(top) || !std::isfinite(bottom))
    throw std::runtime_error("Non-finite raw projection");
  double horizontal = std::fabs(double(right) - double(left));
  double vertical = std::fabs(double(bottom) - double(top));
  if (horizontal <= 1e-6 || vertical <= 1e-6) return 0.0;
  double aspect = horizontal / vertical;
  if (!std::isfinite(aspect) || aspect < 0.25 || aspect > 4.0) return 0.0;
  return aspect;
}
static double stereoFovAspect(const std::array<float,4>& leftRaw, const std::array<float,4>& rightRaw, bool mono) {
  double leftAspect = eyeFovAspect(leftRaw[0], leftRaw[1], leftRaw[2], leftRaw[3]);
  if (mono) return leftAspect;
  double rightAspect = eyeFovAspect(rightRaw[0], rightRaw[1], rightRaw[2], rightRaw[3]);
  if (leftAspect > 0.0 && rightAspect > 0.0) return 0.5 * (leftAspect + rightAspect);
  return leftAspect > 0.0 ? leftAspect : rightAspect;
}
static Layout makeLayout(UINT sw, UINT sh, UINT ow, UINT oh, bool halfSbs, double displayAspect = 0.0) {
  if (!sw || !sh || !ow || !oh || ow%2 || sw>8192 || sh>8192 || ow>16384 || oh>8192)
    throw std::runtime_error("Invalid or excessive layout dimensions");
  // Half-SBS uses display geometry with each stored half horizontally expanded x2.
  // Full-SBS uses each stored half directly. Fit first in that logical eye space.
  UINT logicalW = halfSbs ? ow : ow/2;
  UINT cw = 0, ch = 0;
  if (displayAspect > 0.0) {
    if (!std::isfinite(displayAspect) || displayAspect < 0.25 || displayAspect > 4.0)
      throw std::runtime_error("Invalid display aspect ratio");
    if (double(logicalW) <= double(oh) * displayAspect) {
      cw = halfSbs ? logicalW / 2 : logicalW;
      ch = UINT(std::clamp(std::lround(double(logicalW) / displayAspect), 1L, long(oh)));
    } else {
      ch = oh;
      double eyeW = double(oh) * displayAspect;
      cw = UINT(std::clamp(std::lround(halfSbs ? eyeW * 0.5 : eyeW), 1L, long(ow / 2)));
    }
  } else {
    double scale = std::min(double(logicalW)/sw, double(oh)/sh);
    cw = UINT(double(sw)*scale+0.000001); ch = UINT(double(sh)*scale+0.000001);
    if (halfSbs) cw /= 2;
  }
  UINT halfW = ow/2;
  if (!cw || !ch || cw>halfW || ch>oh) throw std::runtime_error("Empty or excessive content rectangle");
  return Layout{ow,oh,(halfW-cw)/2,(oh-ch)/2,cw,ch,sw,sh};
}
static Layout makeMonoLayout(UINT sw,UINT sh,UINT ow,UINT oh,double displayAspect=0.0) {
  if(!sw||!sh||!ow||!oh||sw>8192||sh>8192||ow>8192||oh>8192)
    throw std::runtime_error("Invalid or excessive mono dimensions");
  UINT cw=0,ch=0;
  if (displayAspect > 0.0) {
    if (!std::isfinite(displayAspect) || displayAspect < 0.25 || displayAspect > 4.0)
      throw std::runtime_error("Invalid mono display aspect ratio");
    if (double(ow) <= double(oh) * displayAspect) {
      cw = ow;
      ch = UINT(std::clamp(std::lround(double(ow) / displayAspect), 1L, long(oh)));
    } else {
      ch = oh;
      cw = UINT(std::clamp(std::lround(double(oh) * displayAspect), 1L, long(ow)));
    }
  } else {
    // Integer aspect fit; never stretch the eye into a half-width SBS rectangle.
    if(uint64_t(ow)*sh<=uint64_t(oh)*sw){cw=ow;ch=UINT(uint64_t(ow)*sh/sw);}
    else {ch=oh;cw=UINT(uint64_t(oh)*sw/sh);}
  }
  if(!cw||!ch||cw>ow||ch>oh)throw std::runtime_error("Empty or excessive mono content");
  return Layout{ow,oh,(ow-cw)/2,(oh-ch)/2,cw,ch,sw,sh};
}
static ComPtr<ID3DBlob> compile(const char* entry, const char* profile) {
  ComPtr<ID3DBlob> code, errors;
  HRESULT hr = D3DCompile(shader, strlen(shader), "embedded-sbs", nullptr, nullptr,
    entry, profile, D3DCOMPILE_ENABLE_STRICTNESS | D3DCOMPILE_OPTIMIZATION_LEVEL3, 0, &code, &errors);
  if (FAILED(hr)) {
    std::string message = errors ? std::string(static_cast<char*>(errors->GetBufferPointer()),errors->GetBufferSize()) : "Shader compiler supplied no detail";
    throw std::runtime_error(message);
  }
  return code;
}
static void gpuComplete(ID3D11DeviceContext* context, ID3D11Query* query) {
  context->End(query); context->Flush();
  ULONGLONG deadline = GetTickCount64()+3000;
  for (;;) {
    BOOL completed = FALSE;
    HRESULT hr = context->GetData(query, &completed, sizeof(completed), D3D11_ASYNC_GETDATA_DONOTFLUSH);
    check(hr, "GetData(EVENT)");
    if (hr == S_OK && completed) return;
    if (GetTickCount64() >= deadline) throw std::runtime_error("GPU completion exceeded 3000 ms");
    Sleep(1);
  }
}
static void savePpm(const fs::path& path, const std::vector<Pixel>& pixels, UINT width, UINT height) {
  std::ostringstream h;h<<"P6\n"<<width<<' '<<height<<"\n255\n";std::string header=h.str();
  std::vector<uint8_t> bytes(pixels.size()*3);
  for(size_t i=0;i<pixels.size();i++){bytes[i*3]=pixels[i].r;bytes[i*3+1]=pixels[i].g;bytes[i*3+2]=pixels[i].b;}
  HANDLE file=CreateFileW(path.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
  if(file==INVALID_HANDLE_VALUE)throw std::runtime_error("Cannot atomically create new PPM; existing files are never overwritten");
  struct Close{HANDLE h;~Close(){CloseHandle(h);}}close{file};
  auto write=[&](const void*data,size_t size){DWORD written=0;if(size>MAXDWORD||!WriteFile(file,data,DWORD(size),&written,nullptr)||written!=size)throw std::runtime_error("PPM write failed");};
  write(header.data(),header.size());write(bytes.data(),bytes.size());
}
static CaseResult runCase(ID3D11Device* device, ID3D11DeviceContext* context,
  ID3D11VertexShader* vs, ID3D11PixelShader* ps, const fs::path& directory,
  const char* name, UINT sw, UINT sh, UINT ow, UINT oh, bool halfSbs,
  const std::array<UINT,4>& expectedContentRect,bool srgb=false,bool halfLight=false,bool encodeSrgb=true,bool mono=false,double displayAspect=0.0) {
  Layout layout = mono?makeMonoLayout(sw,sh,ow,oh,displayAspect):makeLayout(sw,sh,ow,oh,halfSbs,displayAspect);
  std::array<ComPtr<ID3D11Texture2D>,2> eyes;
  std::array<ComPtr<ID3D11ShaderResourceView>,2> srvs;
  D3D11_TEXTURE2D_DESC eye{}; eye.Width=sw; eye.Height=sh; eye.MipLevels=1;
  eye.ArraySize=1; eye.Format=srgb?DXGI_FORMAT_R8G8B8A8_TYPELESS:DXGI_FORMAT_R8G8B8A8_UNORM; eye.SampleDesc.Count=1;
  eye.Usage=D3D11_USAGE_IMMUTABLE; eye.BindFlags=D3D11_BIND_SHADER_RESOURCE;
  for (UINT e=0;e<2;e++) {
    std::vector<Pixel> source(size_t(sw)*sh);
    for (UINT y=0;y<sh;y++) for(UINT x=0;x<sw;x++) source[size_t(y)*sw+x]=srgb?syntheticSrgb(x,y,sw,sh,e==1):synthetic(x,y,sw,sh,e==1);
    D3D11_SUBRESOURCE_DATA initial{source.data(),sw*sizeof(Pixel),0};
    check(device->CreateTexture2D(&eye,&initial,&eyes[e]),"Create synthetic eye");
    D3D11_SHADER_RESOURCE_VIEW_DESC sd{};sd.Format=srgb?DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.ViewDimension=D3D11_SRV_DIMENSION_TEXTURE2D;sd.Texture2D.MipLevels=1;
    check(device->CreateShaderResourceView(eyes[e].Get(),&sd,&srvs[e]),"Create eye SRV");
  }
  bool srgbOutput=srgb&&encodeSrgb;
  auto output=createOwnedTarget(device,ow,oh,srgbOutput);
  D3D11_BUFFER_DESC cb{}; cb.ByteWidth=sizeof(Layout); cb.Usage=D3D11_USAGE_IMMUTABLE; cb.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
  D3D11_SUBRESOURCE_DATA cbd{&layout,0,0};
  ComPtr<ID3D11Buffer> constants;
  check(device->CreateBuffer(&cb,&cbd,&constants),"Create layout constants");
  D3D11_QUERY_DESC qd{D3D11_QUERY_EVENT,0}; ComPtr<ID3D11Query> query;
  check(device->CreateQuery(&qd,&query),"Create completion query");
  auto rawRtv=output.rtv.Get(); auto rawCb=constants.Get();
  std::array<ID3D11ShaderResourceView*,2> rawSrv{srvs[0].Get(),srvs[1].Get()};
  D3D11_VIEWPORT viewport{0,0,float(ow),float(oh),0,1};
  context->RSSetViewports(1,&viewport); context->OMSetRenderTargets(1,&rawRtv,nullptr);
  context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
  context->VSSetShader(vs,nullptr,0); context->PSSetShader(ps,nullptr,0);
  context->PSSetConstantBuffers(0,1,&rawCb); context->PSSetShaderResources(0,2,rawSrv.data());
  context->Draw(3,0);
  // Unbind before copying; staging and query are ours, never compositor resources.
  std::array<ID3D11ShaderResourceView*,2> none{nullptr,nullptr};
  context->PSSetShaderResources(0,2,none.data()); context->OMSetRenderTargets(0,nullptr,nullptr);
  context->CopyResource(output.staging.Get(),output.target.Get()); gpuComplete(context,query.Get());
  D3D11_MAPPED_SUBRESOURCE mapped{};
  check(context->Map(output.staging.Get(),0,D3D11_MAP_READ,0,&mapped),"Map synthetic staging");
  std::vector<Pixel> pixels(size_t(ow)*oh);
  for(UINT y=0;y<oh;y++) memcpy(pixels.data()+size_t(y)*ow,static_cast<const char*>(mapped.pData)+size_t(y)*mapped.RowPitch,size_t(ow)*sizeof(Pixel));
  context->Unmap(output.staging.Get(),0);
  CaseResult result{name,layout,uint64_t(ow)*oh,0,0,true,true};
  result.srgb=srgb;result.halfLight=halfLight;result.srgbOutput=srgbOutput;result.mono=mono;
  // Independent actual-Desc assertions. This catches a coincidentally equal
  // roundtrip if source/view/target were accidentally all changed to UNORM.
  result.colorDescriptorsValid=true;
  for(UINT e=0;e<2;e++) {
    D3D11_TEXTURE2D_DESC td{};eyes[e]->GetDesc(&td);
    D3D11_SHADER_RESOURCE_VIEW_DESC sd{};srvs[e]->GetDesc(&sd);
    result.colorDescriptorsValid=result.colorDescriptorsValid&&
      td.Format==(srgb?DXGI_FORMAT_R8G8B8A8_TYPELESS:DXGI_FORMAT_R8G8B8A8_UNORM)&&
      sd.Format==(srgb?DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:DXGI_FORMAT_R8G8B8A8_UNORM)&&
      sd.ViewDimension==D3D11_SRV_DIMENSION_TEXTURE2D&&sd.Texture2D.MipLevels==1;
  }
  D3D11_TEXTURE2D_DESC td{},staged{};output.target->GetDesc(&td);output.staging->GetDesc(&staged);
  D3D11_RENDER_TARGET_VIEW_DESC rd{};output.rtv->GetDesc(&rd);
  result.colorDescriptorsValid=result.colorDescriptorsValid&&
    td.Format==(srgbOutput?DXGI_FORMAT_R8G8B8A8_TYPELESS:DXGI_FORMAT_R8G8B8A8_UNORM)&&
    staged.Format==td.Format&&rd.Format==(srgbOutput?DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:DXGI_FORMAT_R8G8B8A8_UNORM);
  // Independent fixed test expectations: not calculated by makeLayout().
  result.expectedContentRect=expectedContentRect;
  result.aspectLayoutValid=(std::array<UINT,4>{layout.contentX,layout.contentY,layout.contentWidth,layout.contentHeight}==expectedContentRect);
  uint64_t differentEyes=0;
  for(UINT y=0;y<oh;y++) for(UINT x=0;x<ow;x++) {
    UINT ex=mono?x:x%(ow/2); bool inside=ex>=layout.contentX && ex<layout.contentX+layout.contentWidth && y>=layout.contentY && y<layout.contentY+layout.contentHeight;
    Pixel expected{0,0,0,255};
    if (inside) {
      UINT sx=(ex-layout.contentX)*sw/layout.contentWidth,sy=(y-layout.contentY)*sh/layout.contentHeight;
      bool useRight=!mono&&x>=ow/2;
      expected=srgb?srgbExpectedCpu(syntheticSrgb(sx,sy,sw,sh,useRight),halfLight,srgbOutput):synthetic(sx,sy,sw,sh,useRight);
      if(mono){
        Pixel wrong=srgb?srgbExpectedCpu(syntheticSrgb(sx,sy,sw,sh,true),halfLight,srgbOutput):synthetic(sx,sy,sw,sh,true);
        if(std::abs(int(expected.r)-int(wrong.r))>1||std::abs(int(expected.g)-int(wrong.g))>1||std::abs(int(expected.b)-int(wrong.b))>1)
          result.rightEyeDiscriminatingPixels++;
      }
    }
    Pixel got=pixels[size_t(y)*ow+x];
    const uint8_t* a=reinterpret_cast<const uint8_t*>(&expected); const uint8_t* b=reinterpret_cast<const uint8_t*>(&got);
    unsigned error=0; for(int channel=0;channel<4;channel++) error=std::max(error,unsigned(abs(int(a[channel])-int(b[channel]))));
    result.maxChannelError=std::max(result.maxChannelError,error);
    if(error>1) { result.bad++; if(!inside)result.bars=false; }
    if(inside&&srgb&&srgbOutput&&halfLight) {
      Pixel original=syntheticSrgb((ex-layout.contentX)*sw/layout.contentWidth,(y-layout.contentY)*sh/layout.contentHeight,sw,sh,x>=ow/2);
      auto differs=[&](auto conversion){for(uint8_t v:{original.r,original.g,original.b}){
        uint8_t correct=srgbEncodeCpu(srgbDecodeCpu(v)*0.5);if(std::abs(int(correct)-int(conversion(v)))>1)return true;}return false;};
      if(differs([](uint8_t v){return srgbEncodeCpu(double(v)/255.0*0.5);}))result.wrongMissingDecode++;
      if(differs([](uint8_t v){return uint8_t(std::lround(srgbDecodeCpu(v)*0.5*255.0));}))result.wrongMissingEncode++;
      if(differs([](uint8_t v){return uint8_t(std::lround(double(v)*0.5));}))result.wrongBothMissing++;
    }
    if(x<ow/2) { Pixel other=pixels[size_t(y)*ow+x+ow/2]; if(memcmp(&got,&other,sizeof(Pixel)))differentEyes++; }
  }
  result.separated=(mono?result.rightEyeDiscriminatingPixels:differentEyes)>uint64_t(layout.contentWidth)*layout.contentHeight*9/10;
  savePpm(directory/(std::string(name)+".ppm"),pixels,ow,oh);
  context->ClearState(); context->Flush();
  return result;
}
static Report selfTest(const fs::path& directory) {
  Report report;
  if(std::lround(srgbDecodeCpu(128)*255.0)!=55||srgbEncodeCpu(0.5)!=188||
    srgbEncodeCpu(srgbDecodeCpu(128)*0.5)!=92||srgbEncodeCpu(0)!=0||srgbEncodeCpu(1)!=255)
    throw std::runtime_error("Independent sRGB CPU oracle known anchors failed");
  ComPtr<IDXGIFactory1> factory; check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)),"CreateDXGIFactory1");
  ComPtr<IDXGIAdapter1> adapter;
  // Self-test explicitly selects first non-software adapter. Live must instead
  // resolve the runtime adapter/LUID; this policy must never be reused silently.
  DXGI_ADAPTER_DESC1 desc{};
  for(UINT i=0;;i++) {
    ComPtr<IDXGIAdapter1> candidate;
    HRESULT hr=factory->EnumAdapters1(i,&candidate);
    if(hr==DXGI_ERROR_NOT_FOUND)break; check(hr,"EnumAdapters1");
    check(candidate->GetDesc1(&desc),"GetDesc1");
    if(!(desc.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)) { adapter=candidate; break; }
  }
  if(!adapter)throw std::runtime_error("No hardware adapter found; WARP fallback is forbidden");
  report.adapter=utf8(desc.Description); report.vendor=desc.VendorId; report.device=desc.DeviceId;
  report.luidLow=desc.AdapterLuid.LowPart; report.luidHigh=desc.AdapterLuid.HighPart;
  report.software=(desc.Flags&DXGI_ADAPTER_FLAG_SOFTWARE)!=0;
  ComPtr<ID3D11Device> device; ComPtr<ID3D11DeviceContext> context;
  D3D_FEATURE_LEVEL level{};
  const D3D_FEATURE_LEVEL levels[]{D3D_FEATURE_LEVEL_11_1,D3D_FEATURE_LEVEL_11_0};
  UINT flags=D3D11_CREATE_DEVICE_BGRA_SUPPORT|D3D11_CREATE_DEVICE_DEBUG;
  HRESULT hr=D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,flags,levels,2,D3D11_SDK_VERSION,&device,&level,&context);
  if(hr==DXGI_ERROR_SDK_COMPONENT_MISSING) {
    flags &= ~D3D11_CREATE_DEVICE_DEBUG;
    hr=D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,flags,levels,2,D3D11_SDK_VERSION,&device,&level,&context);
  }
  check(hr,"D3D11CreateDevice hardware"); report.debugLayer=(flags&D3D11_CREATE_DEVICE_DEBUG)!=0;
  report.featureLevel=level==D3D_FEATURE_LEVEL_11_1?"11.1":"11.0";
  {
    auto vsCode=compile("VS","vs_5_0"); auto psCode=compile("PS","ps_5_0");
    ComPtr<ID3D11VertexShader> vs; ComPtr<ID3D11PixelShader> ps;
    check(device->CreateVertexShader(vsCode->GetBufferPointer(),vsCode->GetBufferSize(),nullptr,&vs),"CreateVertexShader");
    check(device->CreatePixelShader(psCode->GetBufferPointer(),psCode->GetBufferSize(),nullptr,&ps),"CreatePixelShader");
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"full-sbs-16x9",640,360,1280,360,false,{0,0,640,360}));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"half-sbs-16x9",640,360,1280,720,true,{0,0,640,720}));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"half-sbs-square-letterbox",320,320,1280,720,true,{140,0,360,720}));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"srgb-roundtrip-square-letterbox",320,320,1280,720,true,{140,0,360,720},true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"srgb-roundtrip-runtime-aspect-12x11",384,352,1280,720,true,{124,0,392,720},true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"srgb-runtime-aspect-4k-hsbs",384,352,3840,2160,true,{371,0,1178,2160},true));
    // Fit near-square mirror textures (e.g. 4096x4076) to the HMD FOV aspect ratio (~1.1106:1) without cropping.
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"fov-aspect-4k-hsbs",320,318,3840,2160,true,{360,0,1199,2160},true,false,true,false,1.11061263));
    auto halfCode=compile("PSHalfLight","ps_5_0");ComPtr<ID3D11PixelShader> halfPs;
    check(device->CreatePixelShader(halfCode->GetBufferPointer(),halfCode->GetBufferSize(),nullptr,&halfPs),"Create synthetic half-light PS");
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),halfPs.Get(),directory,"srgb-half-light-square-letterbox",320,320,1280,720,true,{140,0,360,720},true,true));
    // Actual negative-encode control: SRGB SRV -> linear UNORM readback.
    // Input byte 128 should become about55, not128; never used by live capture.
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),ps.Get(),directory,"srgb-decode-only-control",320,320,1280,720,true,{140,0,360,720},true,false,false));
    auto monoCode=compile("PSMono","ps_5_0");ComPtr<ID3D11PixelShader> monoPs;
    check(device->CreatePixelShader(monoCode->GetBufferPointer(),monoCode->GetBufferSize(),nullptr,&monoPs),"Create mono left-eye PS");
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),monoPs.Get(),directory,"mono-unorm-16x9",640,360,1280,720,false,{0,0,1280,720},false,false,true,true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),monoPs.Get(),directory,"mono-srgb-12x11-720",384,352,1280,720,false,{247,0,785,720},true,false,true,true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),monoPs.Get(),directory,"mono-srgb-12x11-4k",384,352,3840,2160,false,{742,0,2356,2160},true,false,true,true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),monoPs.Get(),directory,"mono-srgb-wide-letterbox",640,360,1024,768,false,{0,96,1024,576},true,false,true,true));
    report.cases.push_back(runCase(device.Get(),context.Get(),vs.Get(),monoPs.Get(),directory,"fov-aspect-4k-mono",320,318,3840,2160,false,{720,0,2399,2160},true,false,true,true,1.11061263));
    report.queryCompleted=true;
  }
  context->ClearState(); context->Flush();
  // All owned texture/SRV/RTV/shader/query/blob/buffer objects left their scopes.
  // Return counts are observed COM cleanup evidence, not a VRAM/performance test.
  report.contextReferencesAfterRelease=context.Detach()->Release();
  report.deviceReferencesAfterRelease=device.Detach()->Release();
  return report;
}
static bool pass(const Report& r) {
  if(r.software || !r.queryCompleted || r.contextReferencesAfterRelease || r.deviceReferencesAfterRelease || r.cases.size()!=14)return false;
  for(const auto& c:r.cases) {
    if(c.bad || !c.separated || !c.bars || !c.aspectLayoutValid||!c.colorDescriptorsValid)return false;
    if(c.srgb&&c.srgbOutput&&c.halfLight&&(!c.wrongMissingDecode||!c.wrongMissingEncode||!c.wrongBothMissing))return false;
  }
  return true;
}
static std::string resultJson(const Report& r) {
  std::ostringstream s; s<<"{\n  \"schema\": 1,\n  \"mode\": \"synthetic-gpu-self-test\",\n  \"passed\": "<<(pass(r)?"true":"false")<<",\n"
  <<"  \"runtime_dll_loaded\": false,\n  \"openvr_calls\": 0,\n  \"windows_created\": 0,\n  \"live_mode_implemented\": true,\n"
  <<"  \"adapter\": {\"description\": "<<json(r.adapter)<<", \"vendor_id\": "<<r.vendor<<", \"device_id\": "<<r.device<<", \"luid_high\": "<<r.luidHigh<<", \"luid_low\": "<<r.luidLow<<", \"software\": "<<(r.software?"true":"false")<<"},\n"
  <<"  \"feature_level\": "<<json(r.featureLevel)<<",\n  \"debug_layer\": "<<(r.debugLayer?"true":"false")<<",\n  \"warp_fallback\": false,\n"
  <<"  \"gpu_event_query_completed\": "<<(r.queryCompleted?"true":"false")<<",\n  \"cleanup\": {\"context_final_release_count\": "<<r.contextReferencesAfterRelease<<", \"device_final_release_count\": "<<r.deviceReferencesAfterRelease<<"},\n  \"cases\": [\n";
  for(size_t i=0;i<r.cases.size();i++) {
    const auto& c=r.cases[i]; const auto& l=c.layout;
    s<<"    {\"name\": "<<json(c.name)<<", \"source_eye\": ["<<l.sourceWidth<<','<<l.sourceHeight<<"], \"output\": ["<<l.outputWidth<<','<<l.outputHeight<<"], \"stored_content_rect_per_eye\": ["<<l.contentX<<','<<l.contentY<<','<<l.contentWidth<<','<<l.contentHeight<<"], \"aspect_layout_expected\": ["<<c.expectedContentRect[0]<<','<<c.expectedContentRect[1]<<','<<c.expectedContentRect[2]<<','<<c.expectedContentRect[3]<<"], \"aspect_layout_valid\": "<<(c.aspectLayoutValid?"true":"false")<<", \"pixels_compared\": "<<c.pixels<<", \"bad_pixels_over_one_lsb\": "<<c.bad<<", \"max_channel_error\": "<<c.maxChannelError<<", \"view_mode\": "<<json(c.mono?"2D-left":"3D-SBS")<<", \"left_right_distinct\": "<<(!c.mono&&c.separated?"true":"false")<<", \"left_eye_source_verified\": "<<(c.mono&&c.separated?"true":"false")<<", \"right_eye_discriminating_pixels\": "<<c.rightEyeDiscriminatingPixels<<", \"letterbox_valid\": "<<(c.bars?"true":"false")<<", \"srgb_source_view\": "<<(c.srgb?"true":"false")<<", \"srgb_output_rtv\": "<<(c.srgbOutput?"true":"false")<<", \"half_linear_light\": "<<(c.halfLight?"true":"false")<<", \"color_descriptors_valid\": "<<(c.colorDescriptorsValid?"true":"false")<<", \"oracle_distinguishes_missing_decode_pixels\": "<<c.wrongMissingDecode<<", \"oracle_distinguishes_missing_encode_pixels\": "<<c.wrongMissingEncode<<", \"oracle_distinguishes_both_missing_pixels\": "<<c.wrongBothMissing<<'}'<<(i+1<r.cases.size()?",":"")<<'\n';
  }
  s<<"  ],\n  \"limits\": [\"Synthetic textures only\", \"No mirror/runtime/HMD observation\", \"No pair atomicity or freshness claim\", \"No energy, VRAM or FPS measurement\", \"COM return counts do not establish absence of driver caches\"]\n}\n";
  return s.str();
}
#include "live-probe.inl"
#include "realtime-probe.inl"
#include "session-tests.inl"
int wmain(int argc,wchar_t** argv) {
  ULONGLONG entryTick=GetTickCount64();
  bool liveSelected=argc>1&&(std::wstring(argv[1])==L"--supervise-realtime"||std::wstring(argv[1])==L"--worker-realtime");
  try {
    if(argc==1) {
      std::cout<<"{\"mode\":\"offline-default\",\"runtime_dll_loaded\":false,\"openvr_calls\":0,\"gpu_device_created\":false,\"windows_created\":0,\"live_mode_implemented\":true,\"live_requires_execute_and_supervisor\":true}\n";
      return 0;
    }
    if(argc==5&&std::wstring(argv[1])==L"--verify-openvr-library"&&std::wstring(argv[3])==L"--steamvr-root") {
      auto publisher=verifyValveLibrary(fs::path(argv[2]),fs::path(argv[4]));
      std::cout<<"{\"passed\":true,\"mode\":\"library-trust-check\",\"publisher\":"<<json(utf8(publisher.c_str()))<<",\"runtime_dll_loaded\":false}\n";return 0;
    }
    if(argc==3&&std::wstring(argv[1])==L"--verify-installed-files") {
      checkPinnedFiles(utf8(argv[2]),kUsualOpenVrDll);
      std::cout<<"{\"passed\":true,\"runtime_dll_loaded\":false,\"gpu_device_created\":false,\"windows_created\":0}\n";return 0;
    }
    if(argc==2&&std::wstring(argv[1])==L"--test-live-contracts")return liveContractTests();
    if(argc==2&&std::wstring(argv[1])==L"--test-realtime-contracts")return realtimeContractTests();
    if(argc==2&&std::wstring(argv[1])==L"--test-session-contracts")return sessionContractTests();
    if(argc==2&&std::wstring(argv[1])==L"--test-presentation-events")return presentationEventTests();
    if(argc==4&&std::wstring(argv[1])==L"--test-session-supervision"&&std::wstring(argv[2])==L"--output")return sessionSupervisionTests(fs::absolute(argv[3]));
    if(argc==4&&std::wstring(argv[1])==L"--offline-session-fake-gui"&&std::wstring(argv[2])==L"--output")return offlineFakeGuiExit(fs::absolute(argv[3]));
    if(argc>4&&(std::wstring(argv[1])==L"--offline-session-supervisor"||std::wstring(argv[1])==L"--offline-session-worker")&&std::wstring(argv[argc-2])==L"--stub-mode"){
      bool worker=std::wstring(argv[1])==L"--offline-session-worker";auto options=parseRealtimeOptions(argc-2,argv,worker);
      std::wstring mode=argv[argc-1];if(mode!=L"normal"&&mode!=L"startup-blocked"&&mode!=L"native-blocked"&&mode!=L"cleanup-blocked"&&mode!=L"source-stale")throw std::runtime_error("Unknown offline stub mode");
      if(options.policy!=RunPolicy::SessionLease)throw std::runtime_error("Offline stub requires session policy");
      return worker?offlineSessionWorker(options,mode):offlineSessionSupervisor(options,mode,entryTick);
    }
    if(argc==4&&std::wstring(argv[1])==L"--test-cap-wait"&&std::wstring(argv[2])==L"--output")return capWaitCpuTest(fs::absolute(argv[3]));
    if(argc==8&&std::wstring(argv[1])==L"--offline-watchdog-sleeper"&&std::wstring(argv[2])==L"--parent-pid"&&std::wstring(argv[4])==L"--parent-creation"&&std::wstring(argv[6])==L"--status-file"){
      uint64_t pid=decimal(argv[3]);if(!pid||pid>MAXDWORD)throw std::runtime_error("Invalid offline parent PID");
      verifySupervisorIdentity(DWORD(pid),decimal(argv[5]));Journal journal(fs::absolute(argv[7]));journal.write("supervisor_guard_pass");Sleep(5000);return 0;
    }
    if(argc==4&&std::wstring(argv[1])==L"--test-watchdog"&&std::wstring(argv[2])==L"--output")return offlineWatchdogTest(fs::absolute(argv[3]));
    if(liveSelected){
      bool worker=std::wstring(argv[1])==L"--worker-realtime";
      auto options=parseRealtimeOptions(argc,argv,worker);
      return worker?realtimeWorker(options):realtimeSupervisor(options,entryTick);
    }
    if(argc!=4 || std::wstring(argv[1])!=L"--self-test" || std::wstring(argv[2])!=L"--output") {
      std::cerr<<"Use offline default, --self-test --output <new-directory>, --test-live-contracts, or explicit --supervise-realtime --execute with fresh pins, stop-file and monitor bounds. Unknown options refused.\n"; return 2;
    }
    fs::path directory=fs::absolute(argv[3]);
    createFreshDirectory(directory);
    Report report=selfTest(directory); std::string result=resultJson(report);
    std::ofstream output(directory/L"self-test.json",std::ios::binary); output<<result; output.close();
    if(!output)throw std::runtime_error("Result JSON write failed");
    std::cout<<result; return pass(report)?0:1;
  } catch(const std::exception& e) {
    std::cerr<<"{\"passed\":false,\"error\":"<<json(e.what())<<",\"live_path_selected\":"<<(liveSelected?"true":"false")<<",\"runtime_state\":\"see live journal if any\"}\n"; return 1;
  }
}
