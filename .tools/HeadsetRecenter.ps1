<#
.SYNOPSIS
    Send one momentary recenter request during an active mirroring session.
.DESCRIPTION
    Verifies the headset identity, Home foreground state, and the caller's active
    mirroring process before sending one recenter request. Outputs one JSON line
    and exits 0 on success or 1 on failure.

    This helper is called by the Manager while mirroring is active (start a
    mirror with: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 mirror).
    To send a direct SOS recenter from the command line without an active mirror,
    run: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 recover recenter
.PARAMETER Mode
    Transport mode: USB (default) or WiFi.
.PARAMETER SessionProcessId
    PID of the active mirroring session process.
.PARAMETER SessionStartTimeUtcTicks
    UTC creation ticks of the active mirroring session process.
.PARAMETER SessionPythonExecutable
    Full path to the Python executable owning the session, when not PowerShell.
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 mirror
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 recover recenter
#>
param(
    [ValidateSet('USB', 'WiFi')][string]$Mode = 'USB',
    [ValidateRange(1, 2147483647)][int]$SessionProcessId,
    [ValidateRange(1, 9223372036854775807)][long]$SessionStartTimeUtcTicks,
    [string]$SessionPythonExecutable
)

# WinPS5.1. One momentary request; no wake, lease, settings, restart or rollback.
# The caller supplies the existing backend identity, never a PID discovered by name.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$expectedSerial = $null # Read from the installation configuration before any headset contact.
$expectedFirmware = $null # Latch the actual190/191 firmware for this one request.
$projectRoot = Split-Path -Parent $PSScriptRoot
$adbPath = Join-Path $PSScriptRoot 'android\platform-tools\adb.exe'
$wifiConfigPath = Join-Path $PSScriptRoot 'headset-wifi.json'
$deviceSerial = $null
$mutex = $null
$ownsMutex = $false
$sessionGuard = $null
$requested = $false
$operationClock = [Diagnostics.Stopwatch]::StartNew()
$errorsFound = New-Object 'System.Collections.Generic.List[string]'
$result = [ordered]@{ Success = $false; Accepted = $false; Message = ''; Errors = @() }
$evidence = [ordered]@{ CreatedUtc = [DateTime]::UtcNow.ToString('o'); Mode = $Mode; ReviewedFirmware = 'D3_4.7.0.190'; Before = $null; Reply = $null; After = $null }
$evidencePath = $null

function Get-RecenterTimeout {
    param([int]$Maximum = 2500)
    $remaining = [int](25000 - $operationClock.ElapsedMilliseconds)
    if ($remaining -lt 1) { throw 'The 25-second recenter request deadline expired.' }
    return [Math]::Min($Maximum, $remaining)
}

function Assert-RecenterSession {
    if ($null -eq $sessionGuard -or $sessionGuard.HasExited -or
        $sessionGuard.StartTime.ToUniversalTime().Ticks -ne $SessionStartTimeUtcTicks) {
        throw 'The original mirroring session has already ended. No new request was sent.'
    }
}

function Assert-RecenterBackend {
    param([string]$Executable, [string]$PythonExecutable)
    $powerShell = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if ($Executable -ieq $powerShell) { return 'PowerShell' }
    # The launcher supplies the same resolved Python path it used to start
    # this particular backend. Do not accept another python.exe by name/PATH.
    if ([string]::IsNullOrWhiteSpace($PythonExecutable) -or
        -not [IO.Path]::IsPathRooted($PythonExecutable) -or
        -not (Test-Path -LiteralPath $PythonExecutable -PathType Leaf) -or
        $Executable -ine [IO.Path]::GetFullPath($PythonExecutable)) {
        throw 'The mirroring process was not recognised.'
    }
    return 'Python'
}

function Invoke-RecenterShell {
    param([string[]]$Arguments)
    $reply = Invoke-HeadsetAdb (@('-s', $deviceSerial, 'shell') + $Arguments) (Get-RecenterTimeout)
    if ($reply.Code -ne 0) { throw 'The headset connection did not confirm the operation.' }
    return $reply.Output.Trim()
}

function Test-RecenterAnswer {
    param([string]$Firmware)
    # As the SOS Recenter (StandaloneControl/firmware_identity.py, policy 'acknowledged'): a named dumpsys option,
    # no Binder number, on another firmware only after the user's Continue for exactly that firmware string.
    $saved = $null
    try { $saved = [IO.File]::ReadAllText((Join-Path $projectRoot 'HeadsetLauncher\state\untested-firmware.json')) | ConvertFrom-Json } catch { return $false }
    return ($Firmware -match '^[A-Za-z0-9._-]{1,80}$' -and $null -ne $saved -and $saved.firmware -is [string] -and $saved.firmware -ceq $Firmware)
}

function Assert-RecenterIdentity {
    $serial = Invoke-RecenterShell @('getprop', 'ro.serialno')
    $firmware = Invoke-RecenterShell @('getprop', 'ro.build.display.id')
    if ($serial -cne $expectedSerial -or (@('D3_4.7.0.190', 'D3_4.7.0.191') -cnotcontains $firmware -and -not (Test-RecenterAnswer $firmware)) -or
        ($null -ne $script:expectedFirmware -and $firmware -cne $script:expectedFirmware)) {
        throw 'The headset identity or firmware does not match the validated control.'
    }
    if ($null -eq $script:expectedFirmware) { $script:expectedFirmware = $firmware }
    $evidence.Serial = $serial
    $evidence.Firmware = $firmware
}

function ConvertFrom-RecenterNative {
    param([string]$Native, [string]$BootCount, [string]$ConfiguredHz, [string]$TrackingSetting)
    $homeMatch = [regex]::Matches($Native, '(?m)^Home pid:(\d+), VrMode:(\d+)[^\r\n]*?RefreshRate:([\d.]+)')
    $focus = [regex]::Matches($Native, '(?m)^\s*FocusApp:(\d+)\s+(\S+)\s*$')
    $tracking = [regex]::Matches($Native, '(?m)^\s*TrackingMode:\s*(\w+)\.')
    $loss = [regex]::Matches($Native, '(?m)^\s*TrackingLoss:\s*(\w+)\.')
    $ready = [regex]::Matches($Native, '(?m)^type:app\s*\|[^\r\n]*?ready:(yes|no)\b[^\r\n]*?submit:(\d+)')
    if ($homeMatch.Count -ne 1 -or $focus.Count -ne 1 -or $tracking.Count -ne 1 -or
        $loss.Count -ne 1 -or $ready.Count -ne 1 -or $BootCount -notmatch '^\d+$' -or
        $ConfiguredHz -notmatch '^(72|80|90|null)$' -or $TrackingSetting -notmatch '^(0|1)$') {
        throw 'The headset did not report its tracking state, so nothing was sent. Try again in a few seconds.'
    }
    # The tracking setting and the reported mode must agree: 0 with 3dof, 1 with 6dof.
    $expectedTracking = if ($TrackingSetting -eq '1') { '6dof' } else { '3dof' }
    $homeHz = 0.0
    $hzParsed = [double]::TryParse($homeMatch[0].Groups[3].Value, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$homeHz)
    $hzMatches = $hzParsed -and $(if ($ConfiguredHz -eq 'null') {
        [Math]::Abs($homeHz - 72) -lt 0.01 -or [Math]::Abs($homeHz - 80) -lt 0.01 -or [Math]::Abs($homeHz - 90) -lt 0.01
    } else {
        [Math]::Abs($homeHz - [int]$ConfiguredHz) -lt 0.01
    })
    if (-not $hzMatches -or $homeMatch[0].Groups[2].Value -ne '1' -or
        $focus[0].Groups[2].Value -ne 'com.yvr.spatialhome' -or
        $focus[0].Groups[1].Value -ne $homeMatch[0].Groups[1].Value -or
        $tracking[0].Groups[1].Value -ne $expectedTracking -or $loss[0].Groups[1].Value -ne 'no' -or
        $ready[0].Groups[1].Value -ne 'yes') {
        throw 'Recentering requires Home to be active, focused and without tracking loss.'
    }
    return [PSCustomObject]@{
        Utc = [DateTime]::UtcNow.ToString('o'); HomePid = $homeMatch[0].Groups[1].Value
        BootCount = $BootCount; HomeHz = $homeHz; ConfiguredHz = $ConfiguredHz
        TrackingSetting = $TrackingSetting; TrackingMode = $tracking[0].Groups[1].Value
        VrMode = $homeMatch[0].Groups[2].Value; FocusPid = $focus[0].Groups[1].Value
        Submit = $ready[0].Groups[2].Value; Native = $Native
    }
}

function Assert-RecenterAwake {
    # As the SOS Recenter (StandaloneControl/recovery.py): the runtime is read and asked to recenter
    # only with the headset awake and 15 s after it woke.
    # Not only with the displays on: a mirroring session with "Turn off headset
    # displays" (the default) keeps the headset awake with its displays off, so Recenter view would always fail with
    # "Wake the headset", which nobody could do. Recentering is safe with the headset
    # awake and settled, so only those two are checked.
    $power = Invoke-RecenterShell @('dumpsys', 'power')
    if ($power -notmatch '(?m)^\s*mWakefulness=Awake\s*$') { throw 'The headset is asleep. Wake it, wait a few seconds and press the "Recenter headset view" button again.' }
    $woke = [regex]::Match($power, 'mLastWakeTime=\d+ \((\d+) ms ago\)')
    if (-not $woke.Success -or [int64]$woke.Groups[1].Value -lt 15000) { throw 'The headset has only just woken up. Wait a few seconds and press the "Recenter headset view" button again.' }
}

function Read-RecenterState {
    param([string]$Phase)
    $boot = Invoke-RecenterShell @('settings', 'get', 'global', 'boot_count')
    $frequency = Invoke-RecenterShell @('settings', 'get', 'system', 'SpatialHome_SystemFrequencyMode')
    $trackingSetting = Invoke-RecenterShell @('settings', 'get', 'system', 'vr_tracking_enabled')
    $native = Invoke-RecenterShell @('dumpsys', 'vrruntimeservice_native', '-d')
    # Preserve the raw readback even if a context guard rejects its parsed state.
    $evidence[$Phase] = [ordered]@{ Utc = [DateTime]::UtcNow.ToString('o'); BootCount = $boot; ConfiguredHz = $frequency; TrackingSetting = $trackingSetting; Native = $native }
    return ConvertFrom-RecenterNative $native $boot $frequency $trackingSetting
}

function Assert-RecenterInvariants {
    param($Before, $After)
    if ([Math]::Abs([double]$Before.HomeHz - [double]$After.HomeHz) -ge 0.01) {
        throw 'The Home context changed during the request; the visual result was not confirmed.'
    }
    foreach ($property in @('HomePid', 'BootCount', 'ConfiguredHz', 'TrackingSetting', 'TrackingMode', 'VrMode', 'FocusPid')) {
        if ($Before.$property -ne $After.$property) {
            throw 'The Home context changed during the request; the visual result was not confirmed.'
        }
    }
}

try {
    if ($SessionProcessId -lt 1 -or $SessionStartTimeUtcTicks -lt 1) {
        throw 'Use Recenter view in an active mirroring session.'
    }
    if (-not (Test-Path -LiteralPath $adbPath)) { throw 'The local ADB tool is missing.' }
    # The authorized headset serial comes from the installation configuration (see Configure-Installation.ps1).
    . (Join-Path $PSScriptRoot 'InstallationConfig.ps1')
    $expectedSerial = (Get-PFDMInstallationConfig -Root $projectRoot).HeadsetSerial
    $sessionGuard = [Diagnostics.Process]::GetProcessById($SessionProcessId)
    $null = $sessionGuard.Handle # Retain the original process handle, avoiding PID reuse.
    $backend = Assert-RecenterBackend $sessionGuard.MainModule.FileName $SessionPythonExecutable
    Assert-RecenterSession
    $evidence.Backend = [ordered]@{ Kind = $backend; ProcessId = $SessionProcessId; StartTimeUtcTicks = $SessionStartTimeUtcTicks; Executable = $sessionGuard.MainModule.FileName }
    $mutex = New-Object Threading.Mutex($false, 'Local\PFDM_MR_Recenter')
    try { $ownsMutex = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $ownsMutex = $true; throw 'The previous recenter request ended unexpectedly. Wait a moment and try again.' }
    if (-not $ownsMutex) { throw 'A recenter request is already in progress.' }
    $logFolder = Join-Path $projectRoot 'HeadsetLauncher\state'
    [IO.Directory]::CreateDirectory($logFolder) | Out-Null
    $evidencePath = Join-Path $logFolder ('recenter-native-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '-' + [Guid]::NewGuid().ToString('N') + '.json')
    . (Join-Path $PSScriptRoot 'HeadsetTransport.ps1')
    # Clamp every transport subcall to the same finite operation budget.
    $transportInvoke = ${function:Invoke-HeadsetAdb}
    function Invoke-HeadsetAdb {
        param([string[]]$AdbArguments, [int]$TimeoutMs = 10000)
        & $transportInvoke $AdbArguments (Get-RecenterTimeout $TimeoutMs)
    }
    $connection = Resolve-HeadsetConnection -ConnectionMode $Mode -WifiWaitSeconds 8 -DisableUsbBootstrap
    $deviceSerial = $connection.Serial
    Assert-RecenterIdentity
    Assert-RecenterAwake
    $evidence.Before = Read-RecenterState 'Before'
    Assert-RecenterSession
    # Only this fixed, argument-free momentary operation is permitted here.
    $requested = $true
    $evidence.Reply = Invoke-RecenterShell @('dumpsys', 'vrruntimeservice_native', '--do_recenter')
    $result.Accepted = $true # ADB acknowledged the request; no visual effect is inferred.
    Assert-RecenterIdentity
    $evidence.After = Read-RecenterState 'After'
    Assert-RecenterInvariants $evidence.Before $evidence.After
    Assert-RecenterSession
    $result.Success = $true
    $result.Message = 'Recenter request sent. Check the framing in the headset image.'
} catch {
    $errorsFound.Add($_.Exception.Message)
    $result.Message = if ($requested) {
        'The request may have been sent, but the final state was not confirmed. Do not repeat it automatically.'
    } else { 'Recenter view was not sent.' }
} finally {
    $result.Errors = @($errorsFound.ToArray())
    if ($evidencePath) {
        try {
            $evidence.CompletedUtc = [DateTime]::UtcNow.ToString('o')
            $evidence.Result = $result
            [IO.File]::WriteAllText($evidencePath, ($evidence | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
        } catch {
            $result.Success = $false
            $result.Errors = @($result.Errors) + 'Could not save the local recenter log.'
            $result.Message = 'The request was not fully confirmed in the local log. Do not repeat it automatically.'
        }
    }
    if ($sessionGuard) { $sessionGuard.Dispose() }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
$result | ConvertTo-Json -Depth 5 -Compress
if (-not $result.Success) { exit 1 }
