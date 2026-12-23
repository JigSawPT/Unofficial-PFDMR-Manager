// The installed runtime can update independently of this application. Trust its
// publisher and location, rather than pinning one Valve release's file bytes.
#include <wintrust.h>
#include <softpub.h>
#include <wincrypt.h>
#include <mutex>
#pragma comment(lib,"wintrust.lib")
#pragma comment(lib,"crypt32.lib")

static std::wstring certificateAttribute(PCCERT_CONTEXT certificate,const char* oid){
  DWORD size=CertGetNameStringW(certificate,CERT_NAME_ATTR_TYPE,0,const_cast<char*>(oid),nullptr,0);
  if(size<=1)throw std::runtime_error("OpenVR signer identity is unavailable");
  std::vector<wchar_t> value(size);
  if(CertGetNameStringW(certificate,CERT_NAME_ATTR_TYPE,0,const_cast<char*>(oid),value.data(),size)!=size)
    throw std::runtime_error("OpenVR signer identity could not be read");
  return std::wstring(value.data(),size-1);
}

static std::wstring verifyValveLibrary(const fs::path& candidate,const fs::path& steamVrRoot){
  if(!candidate.is_absolute()||!steamVrRoot.is_absolute())
    throw std::runtime_error("OpenVR library and SteamVR installation paths must be absolute");
  fs::path root=fs::canonical(steamVrRoot),actual=fs::canonical(candidate);
  fs::path expected=(root/L"bin"/L"win64"/L"openvr_api.dll").lexically_normal();
  if(_wcsicmp(actual.c_str(),expected.c_str()))
    throw std::runtime_error("OpenVR library is outside the installed SteamVR bin/win64 path");
  Handle file(CreateFileW(actual.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr));
  if(file.value==INVALID_HANDLE_VALUE)throw std::runtime_error("OpenVR library could not be opened for verification");
  BY_HANDLE_FILE_INFORMATION info{};
  if(!GetFileInformationByHandle(file.value,&info))throw std::runtime_error("OpenVR library identity is unavailable");
  std::array<DWORD,7> identity{info.dwVolumeSerialNumber,info.nFileIndexHigh,info.nFileIndexLow,
    info.nFileSizeHigh,info.nFileSizeLow,info.ftLastWriteTime.dwHighDateTime,info.ftLastWriteTime.dwLowDateTime};
  // The render loop checks the file every second. Reuse trust only while the
  // same file identity, size and write time remain; a SteamVR update revalidates.
  static std::mutex cacheMutex;
  static fs::path trustedPath;
  static std::array<DWORD,7> trustedIdentity{};
  std::lock_guard<std::mutex> lock(cacheMutex);
  if(actual==trustedPath&&identity==trustedIdentity)return L"Valve Corp.";

  WINTRUST_FILE_INFO subject{};subject.cbStruct=sizeof(subject);
  subject.pcwszFilePath=actual.c_str();subject.hFile=file.value;
  WINTRUST_DATA trust{};trust.cbStruct=sizeof(trust);trust.dwUIChoice=WTD_UI_NONE;
  trust.fdwRevocationChecks=WTD_REVOKE_NONE;trust.dwUnionChoice=WTD_CHOICE_FILE;
  trust.pFile=&subject;trust.dwStateAction=WTD_STATEACTION_VERIFY;
  trust.dwProvFlags=WTD_REVOCATION_CHECK_NONE|WTD_CACHE_ONLY_URL_RETRIEVAL;
  GUID policy=WINTRUST_ACTION_GENERIC_VERIFY_V2;
  struct TrustState{
    WINTRUST_DATA& data;GUID& policy;
    ~TrustState(){data.dwStateAction=WTD_STATEACTION_CLOSE;WinVerifyTrust(nullptr,&policy,&data);}
  }state{trust,policy};
  LONG status=WinVerifyTrust(nullptr,&policy,&trust);
  if(status!=ERROR_SUCCESS)
    throw std::runtime_error("OpenVR library signature is not trusted (WinVerifyTrust "+std::to_string(static_cast<unsigned long>(status))+")");
  auto provider=WTHelperProvDataFromStateData(trust.hWVTStateData);
  auto signer=provider?WTHelperGetProvSignerFromChain(provider,0,FALSE,0):nullptr;
  if(!signer||!signer->csCertChain||!signer->pasCertChain||!signer->pasCertChain[0].pCert)
    throw std::runtime_error("OpenVR verified signer is unavailable");
  std::wstring organization=certificateAttribute(signer->pasCertChain[0].pCert,szOID_ORGANIZATION_NAME);
  if(organization!=L"Valve Corp.")throw std::runtime_error("OpenVR library must be signed by Valve Corp.");
  trustedPath=actual;trustedIdentity=identity;
  return organization;
}
