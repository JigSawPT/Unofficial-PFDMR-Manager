@echo off
rem Double-click this file to open PFDM Manager.
rem The first time, if this PC has no .NET 8 Desktop Runtime, it asks once and installs it, then opens the Manager.
if not exist "%~dp0.tools\Start-Portable.ps1" (
  echo The other files of PFDM Manager are not here. This happens when it is opened from inside the ZIP.
  echo.
  echo Close this window, right-click the ZIP, choose Extract All, and open Start-PFDM-Manager in the new folder.
  echo.
  pause
  exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0.tools\Start-Portable.ps1"
exit /b %ERRORLEVEL%
