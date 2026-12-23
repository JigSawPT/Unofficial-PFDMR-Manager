@echo off
rem Rebuilds package\pfdm_hidmaestro\bin\win64\driver_pfdm_hidmaestro.dll from source\ with the MSVC x64 tools.
rem Set VCVARS to your vcvars64.bat if it is not in the default Build Tools place. Update artifacts.json afterwards.
if "%VCVARS%"=="" set VCVARS=C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat
call "%VCVARS%" >nul
cd /d %~dp0
cl.exe /nologo /LD /MD /O2 /EHsc /std:c++17 /DNOMINMAX /Isource\third_party\openvr /Isource\src source\src\controller_device.cpp source\src\device_provider.cpp source\src\driver_log.cpp source\src\hmd_driver_factory.cpp source\src\vr_transport.cpp /Fe:package\pfdm_hidmaestro\bin\win64\driver_pfdm_hidmaestro.dll /link /INCREMENTAL:NO > build.log 2>&1
echo rc=%errorlevel%
del *.obj package\pfdm_hidmaestro\bin\win64\*.lib package\pfdm_hidmaestro\bin\win64\*.exp 2>nul
