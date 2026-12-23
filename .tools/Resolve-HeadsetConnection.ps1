param(
    [Parameter(Mandatory=$true)][string]$ExpectedSerial,
    [string]$PreferredEndpoint,
    [switch]$NoCacheWrite,
    [ValidateRange(1,45)][int]$WifiWaitSeconds=42,
    [ValidateSet('USB','WiFi')][string]$ConnectionMode='WiFi'
)
# JSON entry point for non-PowerShell callers. Discovery, identity pinning and
# cache writes remain exclusively in HeadsetTransport.ps1.
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$adbPath=Join-Path $PSScriptRoot 'android/platform-tools/adb.exe'
$wifiConfigPath=Join-Path $PSScriptRoot 'headset-wifi.json'
try {
    . (Join-Path $PSScriptRoot 'HeadsetTransport.ps1')
    $connection=Resolve-HeadsetConnection $ConnectionMode -DisableUsbBootstrap -WifiWaitSeconds $WifiWaitSeconds -PreferredEndpoint $PreferredEndpoint -NoCacheWrite:$NoCacheWrite
    @{success=$true;serial=$ExpectedSerial;endpoint=$connection.Serial;kind=$connection.Kind}|ConvertTo-Json -Compress
    exit 0
} catch {
    @{success=$false;error=$_.Exception.Message}|ConvertTo-Json -Compress
    exit 1
}
