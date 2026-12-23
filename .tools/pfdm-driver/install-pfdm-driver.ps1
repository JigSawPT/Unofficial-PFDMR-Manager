$ErrorActionPreference = 'Stop'

# Installing a driver needs administrator rights. Started without them (double-click or "Run with PowerShell"),
# ask Windows to run this same script elevated and wait for it.
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $elevated = Start-Process -FilePath (Get-Process -Id $PID).Path `
        -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"')) `
        -Verb RunAs -Wait -PassThru
    exit $elevated.ExitCode
}

$driverInf = Join-Path $PSScriptRoot 'extracted\PFDM adb driver\yvr_winusb.inf'
$installLog = Join-Path $PSScriptRoot 'install-result.log'

if (-not (Test-Path -LiteralPath $driverInf)) {
    throw "PFDM driver INF not found: $driverInf"
}

# The folder may be writable by other programs of this user: install only the files this version ships
# (SHA-256, text files with LF line endings). The Manager checks the same list before it asks for administrator rights.
$shipped = [ordered]@{
    'yvr_winusb.inf' = 'd20ffa96ff1ea4ed83f62f2c1ff28c8a2ae0874578e901ff1b75613f312611cf'
    'yvrwinusba64.cat' = '9a10a2f58bfb0db86e17db1e3568e3282ca808044489f851de7cdd65b10ede07'
    'amd64\WdfCoInstaller01009.dll' = '77a911e2fa3312dd0b2d0325a68a0c22ff4c205aea9d7d42866a6c3dfa2a2f92'
    'amd64\winusbcoinstaller2.dll' = '9a6f6248a973b8866f861247ecb89873065e0f463dd4fab3e9aab4cb2af96e78'
}
$packageFolder = Split-Path -Parent $driverInf
foreach ($name in $shipped.Keys) {
    $bytes = [IO.File]::ReadAllBytes((Join-Path $packageFolder $name))
    if ($name -like '*.inf') { $bytes = [Text.Encoding]::GetEncoding(28591).GetBytes(([Text.Encoding]::GetEncoding(28591).GetString($bytes)).Replace("`r`n", "`n")) }
    $hash = (-join ([Security.Cryptography.SHA256]::Create().ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') }))
    if ($hash -ne $shipped[$name]) { throw "PFDM driver file is not the one this version ships: $name" }
}

$output = & "$env:SystemRoot\System32\pnputil.exe" /add-driver $driverInf /install 2>&1
$exitCode = $LASTEXITCODE
$logLines = @($output) + @("pnputil exit code: $exitCode")
if ($exitCode -eq 3010) {
    $logLines += 'Status: succeeded (restart required to finish installing the driver).'
    $logLines | Set-Content -LiteralPath $installLog -Encoding utf8
    Write-Warning "PFDM USB driver installed; restart Windows to finish. See $installLog"
    exit 0
}
if ($exitCode -eq 259) {
    $logLines += 'Status: succeeded (driver added to the Driver Store; no matching device was plugged in).'
    $logLines | Set-Content -LiteralPath $installLog -Encoding utf8
    exit 0
}
$logLines | Set-Content -LiteralPath $installLog -Encoding utf8
if ($exitCode -ne 0) {
    throw "PFDM driver installation failed with exit code $exitCode. See $installLog"
}
exit 0
