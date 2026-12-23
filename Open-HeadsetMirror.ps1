<#
.SYNOPSIS
    Mirror the Play For Dream MR headset display onto this PC via scrcpy.
.DESCRIPTION
    Reserves the headset, starts the keep-awake lease, mirrors the headset screen
    in 2D or 3D Half-SBS, and restores tracking, sensor, and display state on exit.
.PARAMETER Mode
    Connection transport: USB (default) or WiFi.
.PARAMETER Fps
    Maximum mirror frame rate (30 to 90, default 30).
.PARAMETER CaptureSize
    Maximum capture size in pixels: 720, 1080, or 1440 (default).
.PARAMETER ViewMode
    Presentation mode: 2D (default) or 3D (Half-SBS).
.PARAMETER TrackingMode
    Tracking mode during mirroring: 3DoF (default) or 6DoF.
.PARAMETER HeadsetScreenOff
    Turn off the headset's internal displays while mirroring to save power.
.PARAMETER Restore6DoF
    Restore 6DoF tracking cleanly if a previous session left it in 3DoF.
.PARAMETER LauncherParent
    Process id of the installed Manager that started this mirror (passed only by the Manager, with -StopSignalPath).
    When that process is HeadsetLauncher\PFDMHeadset.exe and the parent of this script, the mirror ends and restores
    as for a stop request if the Manager disappears (killed, crashed, Windows ending the session).
.PARAMETER NoWindow
    Developer headless capture-test mode only (requires -RecordFolder inside the project's inspection folder).
.PARAMETER RecordFolder
    Destination folder inside the project's inspection folder when running with -NoWindow.
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File Open-HeadsetMirror.ps1 -Mode WiFi -Fps 60 -CaptureSize 1080 -HeadsetScreenOff
#>
param(
    [ValidateSet('USB', 'WiFi')][string]$Mode = 'USB',
    [ValidateRange(30, 90)][int]$Fps = 30,
    [ValidateSet(720, 1080, 1440)][int]$CaptureSize = 1440,
    [ValidateSet('2D', '3D')][string]$ViewMode = '2D',
    [ValidateSet('3DoF', '6DoF')][string]$TrackingMode = '3DoF',
    [string]$StopSignalPath = '',
    [int]$LauncherParent = 0,
    [string]$SessionPython = '',
    [switch]$HeadsetScreenOff,
    [switch]$Restore6DoF,
    [switch]$NoWindow,
    [ValidateRange(5, 25)][int]$TestSeconds = 20,
    [string]$RecordFolder = ''
)

$ErrorActionPreference = 'Stop'

$expectedSerial = $null # Read from the installation configuration before any headset contact.
$reviewedFirmware = 'D3_4.7.0.190' # The reviewed Binder ABI contract, retained for firmware 191.
$supportedFirmwares = @('D3_4.7.0.190', 'D3_4.7.0.191')
$expectedFirmware = $null # Latch the actual supported firmware on the first identity read.
$untestedFirmware = $null # Another firmware, accepted by the first identity read (Get-UntestedRuntime).
$acceptedRuntime = '' # The VR runtime identity that read accepted; the lease finds it again before any call.
$expectedBoot = $null
$deviceSerial = $null
$adbPath = Join-Path $PSScriptRoot '.tools\android\platform-tools\adb.exe'
$scrcpyFolder = Join-Path $PSScriptRoot '.tools\scrcpy-win64-v5.0.1'
$scrcpyPath = Join-Path $scrcpyFolder 'scrcpy.exe'
$logFolder = Join-Path $PSScriptRoot 'logs'
$connectionLabel = if ($Mode -eq 'WiFi') { 'Wi-Fi' } else { 'USB' }
$viewLabel = if ($ViewMode -eq '3D') { '3D HSBS' } else { '2D' }
$windowTitle = "Unofficial PFDMR Manager - Mirror - $viewLabel - $connectionLabel"
$lock = $null
$launcherWatch = $null # The installed Manager's process, kept open so its id cannot be reused.
$ownsLock = $false
$wifiSession = $null
$awakeLease = $null
$mirrorProcess = $null
$stereoSession = $null
$stopRequested = $false
$leaseReady = $false
$leaseReadyTask = $null
$leaseErrorsTask = $null
$leasePreviousSensor = $null
$leasePreviousTracking = $null
$keepaliveClock = $null
$leaseTailTask = $null
$leaseStarted = $false
$leaseClean = $false
$baseline = $null
$trackingValue = $null
$cleanupPhase = $false
$wakeAttempted = $false
$deviceMutationAttempted = $false
$sessionClock = [Diagnostics.Stopwatch]::StartNew()
$pinnedFiles = New-Object 'System.Collections.Generic.List[System.IO.FileStream]'
$remoteLease = '/data/local/tmp/pfdm-awake-lease-fw190.sh'
$recordPath = ''
$resultPath = ''
$physicalRestoredBeforeRelease = $null
$physicalRestoredAfterRelease = $null
$restoreMessages = @()
$launchFailed = $false
$launchErrorMessage = ''
$wifiConfigPath = Join-Path $PSScriptRoot '.tools\headset-wifi.json'

function Show-HeadsetMessage {
    param([string]$Message, [string]$Kind = 'Information')
    if ($StopSignalPath -or $NoWindow) {
        Write-Output $Message
        return
    }
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(
        $Message, 'Unofficial PFDMR Manager',
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::$Kind
    ) | Out-Null
}

function Assert-HeadsetBackendPins {
    # The authorized headset serial comes from the installation configuration (see Configure-Installation.ps1).
    . (Join-Path $PSScriptRoot '.tools\InstallationConfig.ps1')
    $script:expectedSerial = (Get-PFDMInstallationConfig -Root $PSScriptRoot).HeadsetSerial
    $script:deviceSerial = $script:expectedSerial
    # Retain read-only file handles, preventing hot replacement for this session.
    $pins = @(
        @('.tools\android\platform-tools\adb.exe', 'B4A6B455702684652CCCF7B46258B29E653538904359A58FD4931CF3EF286B3F'),
        @('.tools\HeadsetTransport.ps1', 'AAAEE7C498F1ECDBDA08594CB5E2EBE03793D53415912BE7F180EC2E9F895E5C'),
        @('.tools\pfdm-awake-lease.sh', 'B89F04DDAED9F3C8E9331BB656E57CCCD04832600584F93581C91B871752BA83'),
        @('.tools\firmware-contracts\fw190\contract.json', '72EACE6DF57D601404BD5387A664CA47A35C543375BBF868C8C3A1071E16A5F0'),
        @('.tools\scrcpy-win64-v5.0.1\scrcpy.exe', '64BCEE493D9243DAB1E84093928014348738E31F3225E67558210E6B6CFB9CD6'),
        @('.tools\scrcpy-win64-v5.0.1\scrcpy-server', '764EB6F79811D5211FE9DF341120882BA9994C7A61B897D7BF3FB662E53BC536')
    )
    if ($ViewMode -eq '3D') { $pins += ,@('.tools\HeadsetStereo.ps1', 'B316613C711CEDF3CC9B3E3D9B144FABF645D3D808133D9B27577E29C5D95619') }
    foreach ($pin in $pins) {
        $stream = $null
        $hasher = $null
        try {
            $stream = [IO.File]::Open((Join-Path $PSScriptRoot $pin[0]), [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
            $hasher = [Security.Cryptography.SHA256]::Create()
            $actual = ([BitConverter]::ToString($hasher.ComputeHash($stream))).Replace('-', '')
            if ($actual -cne $pin[1]) { throw ('A reviewed dependency changed: ' + $pin[0]) }
            $pinnedFiles.Add($stream)
            $stream = $null
        } finally {
            if ($null -ne $hasher) { $hasher.Dispose() }
            if ($null -ne $stream) { $stream.Dispose() }
        }
    }
    $contract = Get-Content -LiteralPath (Join-Path $PSScriptRoot '.tools\firmware-contracts\fw190\contract.json') -Raw | ConvertFrom-Json
    if ($contract.schema -ne 2 -or $contract.scope -cne 'firmware-abi' -or $contract.firmware -cne $reviewedFirmware -or
        $contract.static_contract_validated -isnot [bool] -or -not $contract.static_contract_validated -or
        $contract.system_jar_bytes_equal_to_reviewed_old_cache -isnot [bool] -or -not $contract.system_jar_bytes_equal_to_reviewed_old_cache -or
        $contract.get.transaction -ne 14 -or $contract.set.transaction -ne 13 -or
        @($contract.set.service_call_canonical_i32_values).Count -ne 2 -or
        $contract.set.service_call_canonical_i32_values[0] -ne 0 -or $contract.set.service_call_canonical_i32_values[1] -ne 1) {
        throw 'The firmware 190 Binder contract was not recognised.'
    }
}

function Get-BackendTimeout {
    param([int]$Maximum = 4000)
    if (-not $NoWindow) { return $Maximum }
    $limit = if ($cleanupPhase) { 120000 } else { 60000 }
    $remaining = [int]($limit - $sessionClock.ElapsedMilliseconds)
    if ($remaining -le 0) { throw 'The windowless capture test deadline expired.' }
    return [Math]::Min($Maximum, $remaining)
}

function Write-MirrorPowerKey {
    # The power-key journal (.tools\PowerKeys.ps1, pinned here). Written after the key; a missing or changed journal
    # script, or any failure in it, only loses the line and never holds back the key.
    param([string]$Key, [string]$Reason, [string]$Result, [string]$SentUtc, [double]$Seconds)
    try {
        $bytes = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot '.tools\PowerKeys.ps1'))
        $hasher = [Security.Cryptography.SHA256]::Create()
        try { $hash = ([BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace('-', '') } finally { $hasher.Dispose() }
        if ($hash -cne 'A83CC19B41254E4B3A793BADD4B8839583CDA1397051B5EA464239C6366D40FA') { return }
        . ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes)))
        Write-PfdmPowerKey -Root $PSScriptRoot -Key $Key -Origin 'headset mirror' -Reason $Reason -Result $Result -Serial $script:expectedSerial -Boot $script:expectedBoot -SentUtc $SentUtc -Seconds $Seconds
    } catch { }
}

function Invoke-BackendShell {
    param([string[]]$Arguments, [int]$TimeoutMs = 4000, [string]$PowerKeyReason)
    $mutating = (($Arguments.Count -ge 2 -and $Arguments[0] -eq 'settings' -and $Arguments[1] -in @('put', 'delete')) -or
        ($Arguments.Count -ge 2 -and $Arguments[0] -eq 'input' -and $Arguments[1] -eq 'keyevent') -or
        ($Arguments.Count -ge 4 -and ($Arguments[0..3] -join ' ') -eq 'service call yvr_runtime 13'))
    if ($mutating) {
        Assert-BackendIdentity
        $script:deviceMutationAttempted = $true
        if ($Arguments.Count -eq 3 -and ($Arguments -join ' ') -eq 'input keyevent KEYCODE_WAKEUP') { $script:wakeAttempted = $true }
    }
    if (-not $cleanupPhase) { Update-HeadsetSession }
    $sent = [DateTimeOffset]::UtcNow; $outcome = 'failed'
    try {
        $reply = Invoke-HeadsetAdb (@('-s', $deviceSerial, 'shell') + $Arguments) (Get-BackendTimeout $TimeoutMs)
        $outcome = if ($reply.Code -eq 0) { 'accepted' } elseif ($reply.Code -eq 124) { 'no reply' } else { 'failed' }
    } finally {
        if ($PowerKeyReason) { Write-MirrorPowerKey $Arguments[2] $PowerKeyReason $outcome $sent.ToString('yyyy-MM-ddTHH:mm:ss.fffzzz') ([DateTimeOffset]::UtcNow - $sent).TotalSeconds }
    }
    if ($reply.Code -ne 0) { throw ('ADB: ' + $reply.Output) }
    if (-not $cleanupPhase) { Update-HeadsetSession }
    return $reply.Output.Trim()
}

function Assert-BackendIdentity {
    $serial = Invoke-BackendShell @('getprop', 'ro.serialno')
    $firmware = Invoke-BackendShell @('getprop', 'ro.build.display.id')
    $boot = Invoke-BackendShell @('settings', 'get', 'global', 'boot_count')
    # The mirror keeps the headset awake through Binder transactions 13/14. Another firmware is decided at the
    # first read, before any change, by the launcher's rule (Get-UntestedRuntime).
    if ($null -eq $script:expectedFirmware -and $serial -ceq $expectedSerial -and $boot -match '^\d+$' -and
        $firmware -match '^[A-Za-z0-9._-]{1,80}$' -and $firmware -cnotin $supportedFirmwares) {
        $script:acceptedRuntime = Get-UntestedRuntime $firmware
        $script:untestedFirmware = $firmware
    }
    if ($serial -cne $expectedSerial -or ($firmware -cnotin $supportedFirmwares -and $firmware -cne $script:untestedFirmware) -or
        $boot -notmatch '^\d+$') {
        throw 'The headset identity, supported firmware 190/191 or boot was not confirmed.'
    }
    if ($null -eq $script:expectedFirmware) { $script:expectedFirmware = $firmware }
    elseif ($firmware -cne $script:expectedFirmware) { throw 'The headset firmware changed. Further setters or restorations were refused in this session.' }
    if ($null -eq $script:expectedBoot) { $script:expectedBoot = $boot }
    elseif ($boot -cne $script:expectedBoot) { throw 'The headset restarted. Further setters or restorations were refused in this session.' }
}

function Get-UntestedRuntime {
    param([string]$Firmware)
    # The rule and messages of HeadsetLauncher\StandaloneControl\firmware_identity.py (policy 'reviewed'): the
    # user's Continue for exactly this firmware; then the VR runtime identity, the SHA-256 of the two files that
    # define and serve transactions 13/14. Recorded in runtime-identities.json: try. Unreadable: try ('unread').
    # Different: only after the second Continue, saved for exactly this firmware and identity.
    $saved = $null
    try { $saved = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'HeadsetLauncher\state\untested-firmware.json')) | ConvertFrom-Json } catch { $saved = $null }
    if ($null -eq $saved -or $saved.firmware -isnot [string] -or $saved.firmware -cne $Firmware) {
        throw "Mirroring is not tested on headset firmware ${Firmware}. To try anyway, restart the Manager and choose Continue when it warns about the firmware. Nothing was changed."
    }
    $reply = Invoke-BackendShell @('sha256sum /system/framework/framework.jar /system/framework/services.jar 2>&1; echo PFDM_RC=$?') 30000
    if ($reply -notmatch '(?m)^PFDM_RC=\d+\s*$') { throw 'The headset did not answer the VR system check. Nothing was changed.' }
    $hashes = @{}
    foreach ($hit in [regex]::Matches($reply, '(?m)^([0-9a-f]{64})\s+\*?/system/framework/(framework\.jar|services\.jar)\s*$')) {
        $hashes[$hit.Groups[2].Value] = $hit.Groups[1].Value
    }
    if ($hashes.Count -ne 2 -or $reply -notmatch '(?m)^PFDM_RC=0\s*$') { return 'unread' }
    $identity = 'framework.jar:' + $hashes['framework.jar'] + ',services.jar:' + $hashes['services.jar']
    $known = $null
    try { $known = ([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'HeadsetLauncher\StandaloneControl\runtime-identities.json')) | ConvertFrom-Json).firmwares } catch { $known = $null }
    if ($null -ne $known) {
        foreach ($entry in $known.PSObject.Properties) {
            $recorded = 'framework.jar:' + $entry.Value.'framework.jar' + ',services.jar:' + $entry.Value.'services.jar'
            if ($recorded -cmatch '^framework\.jar:[0-9a-f]{64},services\.jar:[0-9a-f]{64}$' -and $recorded -ceq $identity) { return $identity }
        }
    }
    if ($saved.runtime_identity -is [string] -and $saved.runtime_identity -ceq $identity) { return $identity }
    throw "Mirroring: the headset's VR system on firmware ${Firmware} is not the one this Manager was tested with. To try anyway, restart the Manager and choose Continue when it warns about the VR system. Nothing was changed."
}

function Read-BackendSensor {
    $raw = Invoke-BackendShell @('service', 'call', 'yvr_runtime', '14')
    if ($raw -notmatch '00000000\s+0000000([01])') { throw 'The presence sensor did not return a recognised state.' }
    return $Matches[1]
}

function Read-BackendPhysicalPower {
    $raw = Invoke-BackendShell @('dumpsys', 'SurfaceFlinger', '--displays')
    $modes = @()
    foreach ($block in [regex]::Split($raw, '(?m)(?=^(?:Virtual )?Display \d+\s*$)')) {
        if ($block -notmatch '^Display \d+\s*\r?\n' -or $block -notmatch '(?m)^\s*connectionType=Internal\s*$') { continue }
        $hits = [regex]::Matches($block, '(?m)^\s*powerMode=(\w+)\s*$')
        if ($hits.Count -ne 1) { throw 'The physical panel state is ambiguous.' }
        $modes += $hits[0].Groups[1].Value
    }
    if ($modes.Count -ne 1 -or $modes[0] -cnotin @('On', 'Off')) { throw 'A single On/Off physical panel was not identified.' }
    return $modes[0]
}

function Wait-BackendPhysicalPower {
    param([ValidateSet('On', 'Off')][string]$Expected)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ((Read-BackendPhysicalPower) -ceq $Expected) { return }
        Start-Sleep -Milliseconds 200
    } while ($clock.ElapsedMilliseconds -lt 4000)
    throw ('The physical panel did not confirm ' + $Expected + '.')
}

function Restore-BackendSetting {
    param([string]$Namespace, [string]$Name, [string]$Value)
    Assert-BackendIdentity
    $current = Invoke-BackendShell @('settings', 'get', $Namespace, $Name)
    if ($current -cne $Value) {
        if ($Value -ceq 'null') { $null = Invoke-BackendShell @('settings', 'delete', $Namespace, $Name) }
        else { $null = Invoke-BackendShell @('settings', 'put', $Namespace, $Name, $Value) }
    }
    if ((Invoke-BackendShell @('settings', 'get', $Namespace, $Name)) -cne $Value) { throw ('The original value of ' + $Name + ' was not confirmed.') }
}

function Stop-BackendLease {
    if (-not $leaseStarted) { return }
    $forcedClient = $false
    $tail = ''
    $stderr = ''
    try {
        try {
            if (-not $awakeLease.HasExited) {
                $awakeLease.StandardInput.Write("RELEASE`n")
                $awakeLease.StandardInput.Flush()
            }
        } finally { try { $awakeLease.StandardInput.Close() } catch { } }
        if (-not $awakeLease.WaitForExit((Get-BackendTimeout 8000))) {
            $forcedClient = $true
            $awakeLease.Kill() # Retained own process handle; never the daemon or another ADB client.
            if (-not $awakeLease.WaitForExit(3000)) { throw 'The keep-awake ADB client did not exit.' }
        }
        if ($null -ne $leaseReadyTask -and -not $leaseReadyTask.Wait(3000)) { throw 'The initial keep-awake read did not finish.' }
        if ($null -eq $leaseTailTask) { $script:leaseTailTask = $awakeLease.StandardOutput.ReadToEndAsync() }
        if (-not $leaseTailTask.Wait(3000)) { throw 'The final keep-awake read did not finish.' }
        $tail = $leaseTailTask.Result
        if ($null -eq $leaseErrorsTask -or -not $leaseErrorsTask.Wait(3000)) { throw 'Reading the keep-awake errors did not finish.' }
        $stderr = $leaseErrorsTask.Result
        $pattern = '(?m)^PFDM_AWAKE_RESTORED sensor=' + [regex]::Escape([string]$leasePreviousSensor) +
            ' tracking=' + [regex]::Escape([string]$leasePreviousTracking) + '\s*$'
        if ($forcedClient -or $awakeLease.ExitCode -ne 0 -or $tail -notmatch $pattern -or $stderr -match 'PFDM_AWAKE_ERROR') {
            throw 'The keep-awake helper did not confirm a clean restoration.'
        }
        $script:leaseClean = $true
    } catch {
        $script:restoreMessages += ('Keep-awake: ' + $_.Exception.Message)
    } finally {
        if ($leaseLogPath) {
            try { ($tail + "`n" + $stderr) | Add-Content -LiteralPath $leaseLogPath -Encoding UTF8 }
            catch { $script:restoreMessages += ('Keep-awake log: ' + $_.Exception.Message) }
        }
        if (-not $leaseClean) {
            # Keepalives stop on entering finally. Wait beyond the remote20s
            # watchdog before any fallback setter can race the Android loop.
            try { $awakeLease.StandardInput.Close() } catch { }
            Start-Sleep -Milliseconds 22000
        }
        try { $awakeLease.Dispose() } catch { $script:restoreMessages += $_.Exception.Message }
    }
}


# The mirror watches the Manager that started it, like the control window and PC VR do.
# Only the Manager passes -LauncherParent. It is watched when that id is the parent of this script and its image is the
# installed HeadsetLauncher\PFDMHeadset.exe; any other caller (pfdm.ps1, a shortcut, a test) stays as it was.
function Open-LauncherWatch {
    param([int]$ProcessId, [string]$Root, [int]$OwnParent)
    if ($ProcessId -le 0 -or $ProcessId -ne $OwnParent) { return $null }
    $process = $null
    try {
        $process = [System.Diagnostics.Process]::GetProcessById($ProcessId)
        $image = [System.IO.Path]::GetFullPath($process.MainModule.FileName)
        $installed = [System.IO.Path]::GetFullPath((Join-Path $Root 'HeadsetLauncher\PFDMHeadset.exe'))
        if (-not [string]::Equals($image, $installed, [System.StringComparison]::OrdinalIgnoreCase)) { $process.Dispose(); return $null }
        $null = $process.Handle
        if ($process.HasExited) { $process.Dispose(); return $null }
        return $process
    } catch {
        if ($null -ne $process) { try { $process.Dispose() } catch { } }
        return $null
    }
}

# While the mirror runs, Windows is asked not to sleep (the system only, never the display). The request
# belongs to the calling thread and is cleared at the end of the session; Windows drops it by itself if this process dies.
$script:pcStayAwakeMaxSeconds = 6 * 3600
$script:pcStayAwakeHeld = $false
$script:pcStayAwakeClock = $null
function Set-PcStayAwake {
    param([bool]$On)
    try {
        if (-not ('Pfdm.MirrorPower' -as [type])) {
            Add-Type -Namespace Pfdm -Name MirrorPower -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
        }
        $flags = if ($On) { [uint32]2147483649 } else { [uint32]2147483648 }
        $ok = ([Pfdm.MirrorPower]::SetThreadExecutionState($flags) -ne 0)
        if ($On -and $ok) {
            $script:pcStayAwakeHeld = $true
            $script:pcStayAwakeClock = [System.Diagnostics.Stopwatch]::StartNew()
        } elseif (-not $On) {
            $script:pcStayAwakeHeld = $false
            $script:pcStayAwakeClock = $null
        }
        return $ok
    } catch { return $false }
}

# One session checkpoint covers cancellation and the existing lease heartbeat.
# Called around bounded startup steps and by the 3D connection wait loop.
function Update-HeadsetSession {
    param([switch]$ForceHeartbeat)
    $stayAwakeLimit = if ($script:pcStayAwakeMaxSeconds -gt 0) { $script:pcStayAwakeMaxSeconds } else { 21600 }
    if ($script:pcStayAwakeHeld -and $null -ne $script:pcStayAwakeClock -and $script:pcStayAwakeClock.Elapsed.TotalSeconds -ge $stayAwakeLimit) {
        $null = Set-PcStayAwake $false
    }
    if ($StopSignalPath -and (Test-Path -LiteralPath $StopSignalPath)) {
        throw (New-Object System.OperationCanceledException 'Stop request received.')
    }
    if ($null -ne $launcherWatch -and $launcherWatch.HasExited) {
        throw (New-Object System.OperationCanceledException 'The Manager that started this mirror has ended.')
    }
    if ($leaseReady) {
        if ($null -eq $awakeLease -or $awakeLease.HasExited) {
            throw 'The session that keeps the headset awake has ended. Open the shortcut again.'
        }
        if ($ForceHeartbeat -or $keepaliveClock.ElapsedMilliseconds -ge 3000) {
            $awakeLease.StandardInput.Write("KEEPALIVE`n")
            $awakeLease.StandardInput.Flush()
            $keepaliveClock.Restart()
        }
    }
}

try {
    if ($NoWindow) {
        if ($ViewMode -ne '2D' -or $Restore6DoF) { throw 'The windowless test allows 2D capture only; it cannot be combined with 3D or Restore6DoF.' }
        if (-not $RecordFolder) { throw 'The windowless test requires a RecordFolder inside .tools\inspection.' }
        $inspectionRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '.tools\inspection')) + [IO.Path]::DirectorySeparatorChar
        $RecordFolder = [IO.Path]::GetFullPath($RecordFolder)
        if (-not $RecordFolder.StartsWith($inspectionRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'RecordFolder must be inside this project''s .tools\inspection folder.' }
        $candidateResultPath = Join-Path $RecordFolder 'backend-result.json'
        if (Test-Path -LiteralPath $candidateResultPath) { throw 'The test folder already has a result. Use a new folder to preserve the evidence.' }
        $resultPath = $candidateResultPath
        [void][IO.Directory]::CreateDirectory($RecordFolder)
        $logFolder = $RecordFolder
    } elseif ($RecordFolder) { throw 'RecordFolder is only allowed in the explicit NoWindow test.' }
    Assert-HeadsetBackendPins
    . (Join-Path $PSScriptRoot '.tools\HeadsetTransport.ps1')
    $lock = New-Object System.Threading.Mutex($false, 'Local\PFDM_MR_Screen_USB')
    try { $ownsLock = $lock.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $ownsLock = $true; throw 'The previous session abandoned the mutex. Confirm the restoration before starting another.' }
    if (-not $ownsLock) {
        if ($NoWindow) { throw 'A headset mirroring or control session already exists.' }
        Show-HeadsetMessage 'The headset window is already open. Look for the "Unofficial PFDMR Manager - Mirror" window on the taskbar.'
        exit 0
    }

    if (-not (Test-Path -LiteralPath $adbPath) -or -not (Test-Path -LiteralPath $scrcpyPath)) {
        throw 'The local ADB or scrcpy tools are missing from the PDFM Manager folder.'
    }
    if ($StopSignalPath) {
        $stopFolder = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'HeadsetLauncher\state')) + [System.IO.Path]::DirectorySeparatorChar
        $StopSignalPath = [System.IO.Path]::GetFullPath($StopSignalPath)
        if (-not $StopSignalPath.StartsWith($stopFolder, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'The stop signal must be inside the state folder of this launcher.'
        }
        if (Test-Path -LiteralPath $StopSignalPath) {
            if ($NoWindow) { throw (New-Object System.OperationCanceledException 'Stop request received before startup.') }
            exit 0
        }
    }

    if ($LauncherParent -gt 0 -and $StopSignalPath) {
        try { $ownParent = [int](Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId=' + $PID)).ParentProcessId } catch { $ownParent = 0 }
        $script:launcherWatch = Open-LauncherWatch -ProcessId $LauncherParent -Root $PSScriptRoot -OwnParent $ownParent
        if ($null -eq $script:launcherWatch) { Write-Output 'The Manager could not be watched; the mirror ends with a stop request or when its window closes.' }
    }

    $null = Set-PcStayAwake $true

    $savedPreference = $ErrorActionPreference
    $connection = Resolve-HeadsetConnection -ConnectionMode $Mode -DisableUsbBootstrap
    $deviceSerial = $connection.Serial
    Update-HeadsetSession
    Assert-BackendIdentity
    if ($Restore6DoF) {
        $null = Invoke-BackendShell @('settings', 'put', 'system', 'vr_tracking_enabled', '1')
        if ((Invoke-BackendShell @('settings', 'get', 'system', 'vr_tracking_enabled')) -cne '1') {
            throw 'Could not restore 6DoF tracking.'
        }
        Show-HeadsetMessage '6DoF tracking restored for normal VR use. The mirroring shortcuts switch back to 3DoF when they are opened.'
        exit 0
    }

    Update-HeadsetSession
    if ($SessionPython) {
        $wifiBackend = Join-Path $PSScriptRoot 'HeadsetLauncher\StandaloneControl\box_discovery.py'
        $info = New-Object Diagnostics.ProcessStartInfo
        $info.FileName = $SessionPython
        $info.Arguments = '-B "' + $wifiBackend + '" --mirror ' + $deviceSerial + ' ' + $expectedSerial
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardInput = $true
        $info.RedirectStandardOutput = $true
        $wifiSession = [Diagnostics.Process]::Start($info)
        $ready = $wifiSession.StandardOutput.ReadLineAsync()
        if (-not $ready.Wait(30000) -or $ready.Result -ne 'READY') { throw 'The mirror Wi-Fi session did not confirm its settings.' }
    }
    $baseline = [ordered]@{
        Serial = $expectedSerial; Firmware = $expectedFirmware; Boot = $expectedBoot
        Sensor = Read-BackendSensor
        Tracking = Invoke-BackendShell @('settings', 'get', 'system', 'vr_tracking_enabled')
        Stay = Invoke-BackendShell @('settings', 'get', 'global', 'stay_on_while_plugged_in')
        PhysicalPower = Read-BackendPhysicalPower
    }
    if ($baseline.Tracking -notmatch '^(0|1|null)$' -or $baseline.Stay -notmatch '^([0-7]|null)$') { throw 'The original tracking or keep-awake state was not recognised.' }
    if ($NoWindow) { [IO.File]::WriteAllText((Join-Path $RecordFolder 'baseline.json'), ($baseline | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding($false))) }
    # The session's own mode for its length; the close puts back the headset's mode from before.
    # The explicit Restore6DoF command returns the headset to normal positional VR.
    $trackingValue = if ($TrackingMode -eq '6DoF') { '1' } else { '0' }
    $null = Invoke-BackendShell @('settings', 'put', 'system', 'vr_tracking_enabled', $trackingValue)
    if ((Invoke-BackendShell @('settings', 'get', 'system', 'vr_tracking_enabled')) -cne $trackingValue) { throw "Could not enable $TrackingMode mode." }
    $leasePreviousTracking = $trackingValue
    $leasePreviousSensor = $baseline.Sensor

    Update-HeadsetSession
    if ($baseline.PhysicalPower -ceq 'Off') { $null = Invoke-BackendShell @('input', 'keyevent', 'KEYCODE_WAKEUP') -PowerKeyReason 'wake the displays to start mirroring' }
    Wait-BackendPhysicalPower 'On'

    Update-HeadsetSession
    $leaseScriptPath = Join-Path $PSScriptRoot '.tools\pfdm-awake-lease.sh'
    if (-not (Test-Path -LiteralPath $leaseScriptPath)) {
        throw 'The local helper that keeps the PFDM headset awake is missing.'
    }
    Assert-BackendIdentity
    $leasePush = Invoke-HeadsetAdb @('-s', $deviceSerial, 'push', $leaseScriptPath, $remoteLease) (Get-BackendTimeout)
    if ($leasePush.Code -ne 0) { throw 'Could not prepare the session that keeps the headset awake.' }

    Update-HeadsetSession
    $leaseStart = New-Object System.Diagnostics.ProcessStartInfo
    $leaseStart.FileName = $adbPath
    Assert-BackendIdentity
    $leaseStart.Arguments = "-s $deviceSerial shell -T sh $remoteLease $trackingValue $expectedFirmware $expectedSerial $expectedBoot $acceptedRuntime"
    $leaseStart.UseShellExecute = $false
    $leaseStart.CreateNoWindow = $true
    $leaseStart.RedirectStandardInput = $true
    $leaseStart.RedirectStandardOutput = $true
    $leaseStart.RedirectStandardError = $true
    $awakeLease = New-Object System.Diagnostics.Process
    $awakeLease.StartInfo = $leaseStart
    $deviceMutationAttempted = $true
    if (-not $awakeLease.Start()) { throw 'Could not start the PFDM keep-awake session.' }
    $leaseStarted = $true
    $leaseErrorsTask = $awakeLease.StandardError.ReadToEndAsync()
    $leaseReadyTask = $awakeLease.StandardOutput.ReadLineAsync()
    if (-not $leaseReadyTask.Wait((Get-BackendTimeout 10000))) { throw 'The headset did not confirm the keep-awake session in time.' }
    $leaseMessage = $leaseReadyTask.Result
    $leaseTailTask = $awakeLease.StandardOutput.ReadToEndAsync()
    if ($leaseMessage -notmatch '^PFDM_AWAKE_READY previous=([01]) current=0 tracking_previous=(0|1|null) tracking_current=([01])$') {
        throw "Could not keep the headset awake: $leaseMessage"
    }
    if ($Matches[1] -cne $leasePreviousSensor -or $Matches[2] -cne $leasePreviousTracking -or $Matches[3] -cne $trackingValue) { throw 'The presence/tracking state changed between the backup and the start of keep-awake.' }
    $keepaliveClock = [System.Diagnostics.Stopwatch]::StartNew()
    $leaseReady = $true
    $awakeLease.StandardInput.AutoFlush = $true
    Update-HeadsetSession -ForceHeartbeat

    $displayText = Invoke-BackendShell @('dumpsys', 'display')
    Update-HeadsetSession
    $displayMatch = [regex]::Match($displayText, 'mBaseDisplayInfo=DisplayInfo\{"com\.yvr\.spatialhome", displayId (\d+),[^\r\n]*?\breal (\d+) x (\d+),')
    if (-not $displayMatch.Success) {
        throw 'The PFDM system display is not available yet. Let the headset finish starting up, then open the shortcut again.'
    }
    $displayId = $displayMatch.Groups[1].Value
    $pairWidth = [int]$displayMatch.Groups[2].Value
    $eyeHeight = [int]$displayMatch.Groups[3].Value
    if ($pairWidth -lt 4 -or $pairWidth -gt 32768 -or ($pairWidth % 2) -ne 0 -or $eyeHeight -lt 2 -or $eyeHeight -gt 16384) { throw 'The size of the two headset views was not recognised.' }
    $eyeWidth = $pairWidth / 2

    New-Item -ItemType Directory -Path $logFolder -Force | Out-Null
    $logStamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    $stdoutPath = Join-Path $logFolder "headset-$logStamp.stdout.log"
    $stderrPath = Join-Path $logFolder "headset-$logStamp.stderr.log"
    $leaseLogPath = Join-Path $logFolder "headset-$logStamp.awake.log"
    $leaseMessage | Set-Content -LiteralPath $leaseLogPath -Encoding UTF8
    $env:ADB = $adbPath
    $env:SCRCPY_SERVER_PATH = Join-Path $scrcpyFolder 'scrcpy-server'
    $scrcpyArgs = @(
        "--serial=$deviceSerial",
        "--display-id=$displayId",
        '--no-audio',
        '--stay-awake',
        # The displays were woken above, with a line in the power-key journal, only if they were off. scrcpy must not
        # wake them a second time by itself, outside the journal; every other scrcpy
        # use of the Manager already starts with power_on=false.
        '--no-power-on',
        '--no-clipboard-autosync',
        '--video-codec=h264',
        '--video-bit-rate=8M',
        "--max-fps=$Fps"
    )
    if (-not $NoWindow) { $scrcpyArgs += '--keep-active' }
    if ($HeadsetScreenOff) { $scrcpyArgs += '--turn-screen-off' }
    Update-HeadsetSession
    if ($ViewMode -eq '3D') {
        . (Join-Path $PSScriptRoot '.tools\HeadsetStereo.ps1')
        $stereoSession = Start-HeadsetStereoView -CaptureArguments ($scrcpyArgs + @("--max-size=$($CaptureSize * 2)", '--mouse=disabled', '--keyboard=disabled')) `
            -ScrcpyPath $scrcpyPath -LogFolder $logFolder -LogStamp $logStamp `
            -WindowTitle $windowTitle -EyeWidth $eyeWidth -EyeHeight $eyeHeight `
            -SessionCheck { Update-HeadsetSession }
        $mirrorProcess = $stereoSession.ViewerProcess
        $stderrPath = $stereoSession.ViewerErrorPath
    }
    elseif ($NoWindow) {
        $recordPath = Join-Path $RecordFolder ('capture-' + $logStamp + '.mkv')
        $scrcpyArgs += @("--crop=${eyeWidth}:${eyeHeight}:0:0", "--max-size=$CaptureSize",
            '--no-window', '--no-playback', '--keyboard=disabled', '--mouse=disabled', '--gamepad=disabled',
            '--no-terminal-title', "--time-limit=$TestSeconds", '--record-format=mkv', ('--record="' + $recordPath + '"'))
        [IO.File]::WriteAllText((Join-Path $RecordFolder 'capture-arguments.json'), ($scrcpyArgs | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
        $mirrorProcess = Start-Process -FilePath $scrcpyPath -ArgumentList $scrcpyArgs `
            -WorkingDirectory $scrcpyFolder -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
    }
    else {
        $scrcpyArgs += @("--crop=${eyeWidth}:${eyeHeight}:0:0", '--display-orientation=270',
            "--window-title=`"$windowTitle`"", "--max-size=$CaptureSize", '--window-height=900', '--mouse=sdk', '--print-fps')
        $mirrorProcess = Start-Process -FilePath $scrcpyPath -ArgumentList $scrcpyArgs `
            -WorkingDirectory $scrcpyFolder -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
    }
    $null = $mirrorProcess.Handle
    while (-not $mirrorProcess.WaitForExit(1000)) {
        $null = Get-BackendTimeout
        Update-HeadsetSession
        if ($null -ne $stereoSession -and $stereoSession.CaptureProcess.HasExited) {
            throw "The 3D capture ended. See $($stereoSession.StderrPath)"
        }
        if ($null -ne $stereoSession -and $stereoSession.PumpTask.IsFaulted) {
            throw "The 3D image transport ended. See $($stereoSession.ViewerErrorPath)"
        }
    }
    $mirrorExitCode = $mirrorProcess.ExitCode
    if (-not $stopRequested -and $null -ne $mirrorExitCode -and $mirrorExitCode -ne 0) {
        throw "The headset connection ended with an error. Check the connection and open the shortcut again.`n`nLog: $stderrPath"
    }
    if ($NoWindow -and (-not (Test-Path -LiteralPath $recordPath -PathType Leaf) -or (Get-Item -LiteralPath $recordPath).Length -eq 0)) {
        throw 'The windowless capture ended without producing a recording with data.'
    }
}
catch [System.OperationCanceledException] {
    $stopRequested = $true
    Write-Output 'Stop request received; releasing the headset session.'
}
catch {
    $launchFailed = $true
    $launchErrorMessage = $_.Exception.Message
    New-Item -ItemType Directory -Path $logFolder -Force | Out-Null
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $logFolder 'launcher-last-error.log') -Encoding UTF8
}
finally {
    $cleanupPhase = $true
    $null = Set-PcStayAwake $false
    if ($wifiSession) {
        try {
            $wifiSession.StandardInput.Close()
            if (-not $wifiSession.WaitForExit(35000) -or $wifiSession.ExitCode -ne 0) { throw 'Wi-Fi restoration was not confirmed.' }
        } catch { $restoreMessages += $_.Exception.Message }
    }
    $humanTakeover = $StopSignalPath -and (Test-Path -LiteralPath ($StopSignalPath + '.takeover'))
    if ($null -ne $stereoSession) {
        foreach ($ownedStereoProcess in @($stereoSession.CaptureProcess, $stereoSession.ViewerProcess)) {
            try {
                if (-not $ownedStereoProcess.HasExited) { $ownedStereoProcess.Kill() }
                if (-not $ownedStereoProcess.WaitForExit(3000)) { throw 'Our own 3D process did not exit.' }
            } catch { $restoreMessages += $_.Exception.Message }
        }
        try { $stereoSession.Pipe.Dispose() } catch { $restoreMessages += $_.Exception.Message }
        try { $stereoSession.ViewerProcess.StandardInput.Close() } catch { }
        try { $null = $stereoSession.PumpTask.Wait(1500) } catch { }
        try { $null = $stereoSession.ViewerErrorTask.Wait(1500) } catch { }
        try { $stereoSession.ViewerErrorStream.Dispose() } catch { }
    }
    if ($null -ne $mirrorProcess) {
        try {
            if (-not $mirrorProcess.HasExited) { $mirrorProcess.Kill() }
            if (-not $mirrorProcess.WaitForExit(5000)) { throw 'Our own capture did not exit.' }
        } catch { $restoreMessages += $_.Exception.Message }
    }
    # scrcpy restores normal display power before the sensor policy is released.
    if ($null -ne $mirrorProcess -and $HeadsetScreenOff) {
        try {
            Assert-BackendIdentity
            Wait-BackendPhysicalPower 'On'
            $physicalRestoredBeforeRelease = $true
        } catch {
            $physicalRestoredBeforeRelease = $false
            $restoreMessages += ('Panel before releasing keep-awake: ' + $_.Exception.Message)
        }
    }
    Stop-BackendLease
    if ($null -ne $baseline -and $deviceMutationAttempted) {
        # Each setting has its own identity guard and independent recovery path.
        # Source/temperature loss never prevents same-generation restoration.
        # A normal close puts back the tracking mode the headset had before, not the one
        # this session chose; the mirror no longer leaves the headset in 3DoF after the Manager closes.
        $restoreTracking = if ($humanTakeover) { '1' } else { $baseline.Tracking }
        try { Restore-BackendSetting 'system' 'vr_tracking_enabled' $restoreTracking }
        catch { $restoreMessages += ('Tracking: ' + $_.Exception.Message) }
        try { Restore-BackendSetting 'global' 'stay_on_while_plugged_in' $baseline.Stay }
        catch { $restoreMessages += ('Android keep-awake: ' + $_.Exception.Message) }
        try {
            Assert-BackendIdentity
            $restoreSensor = if ($humanTakeover) { '1' } else { $baseline.Sensor }
            if ((Read-BackendSensor) -cne $restoreSensor) {
                $null = Invoke-BackendShell @('service', 'call', 'yvr_runtime', '13', 'i32', $restoreSensor)
            }
            if ((Read-BackendSensor) -cne $restoreSensor) { throw 'The target sensor state was not confirmed.' }
            if ($humanTakeover) {
                $null = Invoke-BackendShell @('settings', 'put', 'system', 'xr_tracking_hand_enabled', '1')
                if ((Invoke-BackendShell @('settings', 'get', 'system', 'xr_tracking_hand_enabled')) -cne '1') { throw 'The target hand tracking state was not confirmed.' }
                $null = Invoke-BackendShell @('input', 'keyevent', 'KEYCODE_WAKEUP') -PowerKeyReason 'leave the displays on for the person who took the headset'
            }
        } catch { $restoreMessages += ('Presence: ' + $_.Exception.Message) }
    }
    # The finite test owns an explicit outer wake. Restore an originallyOff
    # panel even after a failed wake ACK, failed lease or other cleanup error.
    if (-not $humanTakeover -and $NoWindow -and $wakeAttempted -and $null -ne $baseline -and $baseline.PhysicalPower -ceq 'Off') {
        try {
            $null = Invoke-BackendShell @('input', 'keyevent', 'KEYCODE_SLEEP') -PowerKeyReason 'put the displays back to sleep after the windowless mirror'
            Wait-BackendPhysicalPower 'Off'
            $physicalRestoredAfterRelease = $true
        } catch {
            $physicalRestoredAfterRelease = $false
            $restoreMessages += ('Original physical sleep state: ' + $_.Exception.Message)
        }
    }
    if ($null -ne $mirrorProcess) { try { $mirrorProcess.Dispose() } catch { } }
    if ($ownsLock -and $null -ne $lock) { try { $lock.ReleaseMutex() } catch { $restoreMessages += $_.Exception.Message } }
    if ($null -ne $lock) { try { $lock.Dispose() } catch { $restoreMessages += $_.Exception.Message } }
    foreach ($pinnedFile in $pinnedFiles) { try { $pinnedFile.Dispose() } catch { $restoreMessages += $_.Exception.Message } }
    if ($humanTakeover) {
        try {
            [IO.File]::WriteAllText(($StopSignalPath + '.reset-cleanup.json'),
                (@{ success=($restoreMessages.Count -eq 0); human_takeover=$true; errors=@($restoreMessages); utc=[DateTime]::UtcNow.ToString('o') } | ConvertTo-Json -Depth 4),
                (New-Object Text.UTF8Encoding($false)))
        } catch { $restoreMessages += ('Take back receipt: ' + $_.Exception.Message) }
    }
}

if ($NoWindow -and $resultPath) {
    $report = [ordered]@{
        Firmware = $expectedFirmware; Serial = $expectedSerial; Boot = $expectedBoot; Connection = $deviceSerial; Mode = $Mode
        RequestedSeconds = $TestSeconds; FpsLimit = $Fps; ViewMode = $ViewMode
        ElapsedSeconds = $sessionClock.Elapsed.TotalSeconds; Baseline = $baseline
        Recording = $recordPath; RecordingPresent = ($recordPath -and (Test-Path -LiteralPath $recordPath -PathType Leaf))
        OperationPassed = (-not $launchFailed -and -not $stopRequested)
        StopRequested = $stopRequested; HumanTakeover = [bool]$humanTakeover; NoDeviceMutation = (-not $deviceMutationAttempted)
        LeaseClean = $leaseClean; CleanupConfirmed = ($restoreMessages.Count -eq 0)
        PhysicalOnBeforeLeaseRelease = $physicalRestoredBeforeRelease
        OriginalOffRestored = $physicalRestoredAfterRelease
        Error = $launchErrorMessage; RestoreErrors = @($restoreMessages)
    }
    try { [IO.File]::WriteAllText($resultPath, ($report | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding($false))) }
    catch { $restoreMessages += ('Could not save the result: ' + $_.Exception.Message) }
}

if ($restoreMessages.Count -gt 0) {
    Show-HeadsetMessage ($restoreMessages -join "`n`n") 'Warning'
}
if ($launchFailed) {
    Show-HeadsetMessage $launchErrorMessage 'Warning'
}
# An unconfirmed restore is a failed session even if the capture exited normally.
# The existing launcher treats nonzero exit codes as a warning instead of ready.
if ($restoreMessages.Count -gt 0) { exit 2 }
if ($launchFailed) { exit 1 }
exit 0
