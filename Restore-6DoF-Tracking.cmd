@echo off
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0Open-HeadsetMirror.ps1" -Mode WiFi -Restore6DoF
exit /b %ERRORLEVEL%
