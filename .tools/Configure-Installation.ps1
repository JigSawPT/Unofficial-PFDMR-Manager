param(
    [Parameter(Mandatory=$true)][ValidatePattern('\A[A-Za-z0-9._-]{1,80}\z')][string]$ExpectedSerial,
    [string]$PythonExecutable
)
# First-use identity setup, through the same transport as the launcher.
# Does not enable debugging, change authorizations, start an owner or send input.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$path = Join-Path $root 'local/config.json'
$values = @{}
if (Test-Path -LiteralPath $path) {
    try { $existing = Get-Content -Raw -LiteralPath $path -Encoding UTF8 | ConvertFrom-Json }
    catch { throw 'Cannot read local/config.json. Preserve and correct it before setup.' }
    if ($existing -isnot [pscustomobject]) { throw 'local/config.json must contain an object.' }
    foreach ($property in $existing.PSObject.Properties) { $values[$property.Name] = $property.Value }
    if ($values.ContainsKey('HeadsetSerial') -and $values.HeadsetSerial -cne $ExpectedSerial) {
        throw 'local/config.json belongs to another headset. Preserve it and explicitly configure a separate installation.'
    }
}
$adbPath = Join-Path $PSScriptRoot 'android/platform-tools/adb.exe'
$wifiConfigPath = Join-Path $PSScriptRoot 'headset-wifi.json'
. (Join-Path $PSScriptRoot 'HeadsetTransport.ps1')
$connection = Resolve-HeadsetConnection WiFi -DisableUsbBootstrap
$identity = Invoke-HeadsetAdb @('-s', $connection.Serial, 'shell', 'getprop', 'ro.serialno')
$firmware = Invoke-HeadsetAdb @('-s', $connection.Serial, 'shell', 'getprop', 'ro.build.display.id')
if ($identity.Code -ne 0 -or $identity.Output.Trim() -cne $ExpectedSerial -or $firmware.Code -ne 0 -or [String]::IsNullOrWhiteSpace($firmware.Output)) {
    throw 'Fresh headset identity was not confirmed. Installation configuration was not written.'
}
$values.SchemaVersion = 1
if ($PythonExecutable) {
    if (-not [IO.Path]::IsPathRooted($PythonExecutable) -or -not (Test-Path -LiteralPath $PythonExecutable -PathType Leaf)) {
        throw 'PythonExecutable must be an existing absolute file path.'
    }
    $values.PythonExecutable = [IO.Path]::GetFullPath($PythonExecutable)
}
$values.HeadsetSerial = $ExpectedSerial
$values.VerifiedFirmware = $firmware.Output.Trim()
$values.IdentityVerifiedUtc = [DateTime]::UtcNow.ToString('o')
$directory = Split-Path -Parent $path
[IO.Directory]::CreateDirectory($directory) | Out-Null
$temporary = Join-Path $directory ('config-' + [Guid]::NewGuid().ToString('N') + '.tmp')
try {
    [IO.File]::WriteAllText($temporary, (($values | ConvertTo-Json -Depth 8) + "`n"), (New-Object Text.UTF8Encoding($false)))
    if (Test-Path -LiteralPath $path) {
        $backup = $path + '.' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '.bak'
        [IO.File]::Replace($temporary, $path, $backup)
    } else { [IO.File]::Move($temporary, $path) }
} finally {
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary }
}
Write-Output 'Installation identity verified and saved in local/config.json. Firmware input compatibility is checked separately; setup does not authorize an unsupported runtime.'
