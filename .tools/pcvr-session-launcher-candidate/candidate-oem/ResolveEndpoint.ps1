param([ValidateSet('USB','WiFi')][string]$Mode='WiFi')
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding($false)
$OutputEncoding=[Console]::OutputEncoding
$projectRoot=Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
$toolRoot=Join-Path $projectRoot '.tools'
$adbPath=Join-Path $toolRoot 'android\platform-tools\adb.exe'
$expectedSerial=$null # Read from the installation configuration before any headset contact.
$wifiConfigPath=Join-Path $toolRoot 'headset-wifi.json'
try {
    . (Join-Path $toolRoot 'InstallationConfig.ps1')
    $expectedSerial=(Get-PFDMInstallationConfig -Root $projectRoot).HeadsetSerial
    . (Join-Path $toolRoot 'HeadsetTransport.ps1')
    $connection=Resolve-HeadsetConnection -ConnectionMode $Mode -WifiWaitSeconds 8 -DisableUsbBootstrap
    [pscustomobject]@{Success=$true;Serial=[string]$connection.Serial;Kind=[string]$connection.Kind;Message=''} | ConvertTo-Json -Compress
    exit 0
} catch {
    [pscustomobject]@{Success=$false;Serial=$null;Kind=$null;Message=$_.Exception.Message} | ConvertTo-Json -Compress
    exit 1
}
