<#
.SYNOPSIS
    Inspect or change the Play For Dream MR Home refresh rate (72, 80, or 90 Hz).
.DESCRIPTION
    Reads or applies SpatialHome_SystemFrequencyMode over ADB (USB or Wi-Fi) with
    firmware-contract verification, battery guards, and restoration on error.
    Outputs a single JSON line to stdout and exits 0 on success or 1 on failure.
.PARAMETER Mode
    Transport mode: Auto (default, detects USB first then Wi-Fi), USB, or WiFi.
.PARAMETER Action
    Inspect (read-only, default) or Apply (requires -AllowHomeRestart).
.PARAMETER FrequencyHz
    Target refresh rate in Hz: 72, 80 (default), or 90 (reduced render profile only).
.PARAMETER AllowHomeRestart
    Required with -Action Apply to permit restarting Home to apply the refresh rate.
.PARAMETER AllowWake
    Permits temporarily waking the physical display if asleep during Apply.
.PARAMETER ExpectedFirmware
    Expected headset firmware build (Auto, D3_4.7.0.190, or D3_4.7.0.191).
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .tools\HeadsetFrequency.ps1 -Action Inspect
#>
param(
    [ValidateSet('Auto', 'USB', 'WiFi')][string]$Mode = 'Auto',
    [ValidateSet('Inspect', 'Apply')][string]$Action = 'Inspect',
    [Alias('Hz')][ValidateSet(72, 80, 90)][int]$FrequencyHz = 80,
    [switch]$AllowHomeRestart,
    [switch]$AllowWake,
    [ValidateSet('Auto', 'D3_4.7.0.190', 'D3_4.7.0.191')][string]$ExpectedFirmware = 'Auto'
)

# WinPS5.1. Only this script's JSON result is written to stdout. No device reboot.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$expectedSerial = $null # Read from the installation configuration before any headset contact.
$projectRoot = Split-Path -Parent $PSScriptRoot
$toolsRoot = Join-Path $projectRoot '.tools'
$adbPath = Join-Path $toolsRoot 'android\platform-tools\adb.exe'
$wifiConfigPath = Join-Path $toolsRoot 'headset-wifi.json'
$latchedBootCount = $null
$sessionFirmware = $null # fw191 uses the unchanged fw190 review.
$batteryGuards = New-Object 'System.Collections.Generic.List[object]'
$frequencyKey = 'SpatialHome_SystemFrequencyMode'
$homeComponent = 'com.yvr.spatialhome/com.yvr.launchersdk.UnityPlayerActivity'
$deviceSerial = $null
$mutex = $null
$ownsMutex = $false
$baseline = $null
$frequencyTouched = $false
$wakeAttempted = $false
$cleanupPhase = $false
$operationClock = [System.Diagnostics.Stopwatch]::StartNew()
$runtimeClock = $null
$leaseProcess = $null
$leasePump = $null
$leaseReadyTask = $null
$leaseTailTask = $null
$leaseErrorTask = $null
$leaseReadyLine = ''
$leaseOutput = ''
$leaseErrorsText = ''
$errorsFound = New-Object 'System.Collections.Generic.List[string]'
$restoreErrors = New-Object 'System.Collections.Generic.List[string]'
$observations = New-Object 'System.Collections.Generic.List[object]'
$result = [ordered]@{
    Success = $false
    Frequency90Available = $false
    Frequency90Reason = '90 Hz not confirmed in the current profile.'
    AvailableHz = @(72, 80)
    ConfiguredHz = $null
    HomeHz = $null
    PhysicalHz = $null
    HomeRestarted = $false
    Changed = $false
    WakeRequested = $false
    PhysicalPowerOriginal = ''
    PhysicalPowerRestored = $null
    Message = ''
    BackupPath = ''
    Errors = @()
    RestoreErrors = @()
    BatteryGuards = $batteryGuards
    Firmware = ''
    ReviewedFirmware = 'D3_4.7.0.190'
}

function Get-FrequencySha256 {
    param([string]$Path)
    $stream = $null
    $hasher = $null
    try {
        $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        $hasher = [System.Security.Cryptography.SHA256]::Create()
        return ([System.BitConverter]::ToString($hasher.ComputeHash($stream))).Replace('-', '')
    } finally {
        if ($null -ne $hasher) { $hasher.Dispose() }
        if ($null -ne $stream) { $stream.Dispose() }
    }
}

function Assert-FrequencyFirmwarePins {
    # The authorized headset serial comes from the installation configuration (see Configure-Installation.ps1).
    . (Join-Path $toolsRoot 'InstallationConfig.ps1')
    $script:expectedSerial = (Get-PFDMInstallationConfig -Root $projectRoot).HeadsetSerial
    $pins = @(
        @('.tools\HeadsetTransport.ps1', 'AAAEE7C498F1ECDBDA08594CB5E2EBE03793D53415912BE7F180EC2E9F895E5C'),
        @('.tools\android\platform-tools\adb.exe', 'B4A6B455702684652CCCF7B46258B29E653538904359A58FD4931CF3EF286B3F'),
        @('.tools\firmware-contracts\fw190\contract.json', '72EACE6DF57D601404BD5387A664CA47A35C543375BBF868C8C3A1071E16A5F0'),
        @('.tools\firmware-contracts\fw190\frequency-contract.json', '70F05B1AE7A07D355A912AC5D142B7D0058D10716408ED0A062D922FDCBF40F5'),
        @('.tools\pfdm-awake-lease.sh', 'B89F04DDAED9F3C8E9331BB656E57CCCD04832600584F93581C91B871752BA83')
    )
    foreach ($pin in $pins) {
        $path = Join-Path $projectRoot $pin[0]
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or (Get-FrequencySha256 $path) -cne $pin[1]) { throw ('A reviewed dependency changed or is missing: ' + $pin[0]) }
    }
    $contract = Get-Content -LiteralPath (Join-Path $projectRoot '.tools\firmware-contracts\fw190\frequency-contract.json') -Raw | ConvertFrom-Json
    if ($contract.firmware -cne 'D3_4.7.0.190' -or $contract.schema -ne 2 -or $contract.scope -cne 'firmware-abi' -or
        $contract.current_frequency_chain_static_validated -isnot [bool] -or -not $contract.current_frequency_chain_static_validated -or
        $contract.setting -cne 'SpatialHome_SystemFrequencyMode' -or $contract.namespace -cne 'system' -or
        @($contract.supported_candidate_values).Count -ne 2 -or $contract.supported_candidate_values[0] -ne 72 -or $contract.supported_candidate_values[1] -ne 80) {
        throw 'The firmware 190 refresh rate contract was not recognised.'
    }
    if ($contract.enum_values.Hz90 -ne 90) { throw 'The 90 Hz enum is not yet proven in the current firmware 190 metadata.' }
}

function ConvertFrom-FrequencyPhysicalPower {
    param([string]$Raw)
    $modes = New-Object 'System.Collections.Generic.List[string]'
    # Virtual Display headings are boundaries too; their On state must never
    # be included in the preceding physical Internal display block.
    foreach ($block in [regex]::Split($Raw, '(?m)(?=^(?:Virtual )?Display \d+\s*$)')) {
        if ($block -notmatch '^Display \d+\s*\r?\n' -or $block -notmatch '(?m)^\s*connectionType=Internal\s*$') { continue }
        $hits = [regex]::Matches($block, '(?m)^\s*powerMode=(\w+)\s*$')
        if ($hits.Count -ne 1) { throw 'The physical panel state is ambiguous.' }
        $modes.Add($hits[0].Groups[1].Value)
    }
    if ($modes.Count -ne 1) { throw 'A single physical Internal display was not identified.' }
    return $modes[0]
}

function Read-FrequencyPhysicalPower {
    param([string]$Stage)
    $raw = Invoke-FrequencyShell @('dumpsys', 'SurfaceFlinger', '--displays')
    $entry = [PSCustomObject]@{ Stage = $Stage; Utc = [DateTime]::UtcNow.ToString('o'); Raw = $raw; PhysicalPower = 'Unknown' }
    $observations.Add($entry)
    $entry.PhysicalPower = ConvertFrom-FrequencyPhysicalPower $raw
    return $entry.PhysicalPower
}

function Assert-FrequencyPanelsOn {
    if ((Read-FrequencyPhysicalPower 'PhysicalPowerBeforeLease') -cne 'On') {
        throw 'The physical panel must be On before starting. Wake the headset normally, or use -AllowWake for this explicit change.'
    }
}

function Wait-FrequencyPhysicalPower {
    param([ValidateSet('On', 'Off')][string]$ExpectedPower, [string]$Stage)
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    do {
        $remaining = [int](5000 - $clock.ElapsedMilliseconds)
        if ($remaining -le 0) { break }
        $raw = Invoke-FrequencyShell @('dumpsys', 'SurfaceFlinger', '--displays') ([Math]::Min(1000, $remaining))
        $observed = ConvertFrom-FrequencyPhysicalPower $raw
        $observations.Add([PSCustomObject]@{ Stage = $Stage; Utc = [DateTime]::UtcNow.ToString('o'); Raw = $raw; PhysicalPower = $observed })
        if ($observed -ceq $ExpectedPower) { return }
        $remaining = [int](5000 - $clock.ElapsedMilliseconds)
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(200, $remaining)) }
    } while ($clock.ElapsedMilliseconds -lt 5000)
    throw "The physical panel did not confirm $ExpectedPower within 5 seconds."
}

function Assert-FrequencySafety {
    param([string]$Phase)
    $observation = [ordered]@{ Phase = $Phase; StartedUtc = [DateTime]::UtcNow.ToString('o'); ServiceRaw = ''; CapacityRaw = ''; ServiceLevel = $null; HalCapacity = $null; GuardLevel = $null; TemperatureTenthsC = $null; SourcePresent = $false; Passed = $false; Error = '' }
    $batteryGuards.Add($observation)
    try {
        $raw = Invoke-FrequencyShell @('dumpsys', 'battery')
        $observation.ServiceRaw = $raw
        if ($raw -match 'UPDATES STOPPED') { throw 'BatteryService telemetry is in simulation mode.' }
        $values = @{}
        foreach ($key in @('level', 'scale', 'temperature')) {
            $matchesForKey = [regex]::Matches($raw, '(?m)^\s*' + $key + ':\s*(-?\d+)\s*$')
            if ($matchesForKey.Count -ne 1) { throw ('Battery field missing or ambiguous: ' + $key) }
            $values[$key] = [int]$matchesForKey[0].Groups[1].Value
        }
        if ($values.scale -ne 100 -or $values.level -lt 0 -or $values.level -gt 100 -or $values.temperature -lt -500 -or $values.temperature -gt 1000) {
            throw 'The battery telemetry was not recognised.'
        }
        $sourcePresent = $false
        foreach ($key in @('AC powered', 'USB powered', 'Wireless powered')) {
            $matchesForKey = [regex]::Matches($raw, '(?m)^\s*' + [regex]::Escape($key) + ':\s*(true|false)\s*$')
            if ($matchesForKey.Count -ne 1) { throw ('Power supply field missing or ambiguous: ' + $key) }
            if ($matchesForKey[0].Groups[1].Value -ceq 'true') { $sourcePresent = $true }
        }
        $observation.ServiceLevel = $values.level
        $observation.TemperatureTenthsC = $values.temperature
        $observation.SourcePresent = $sourcePresent
        $capacityRaw = Invoke-FrequencyShell @('service', 'call', 'batteryproperties', '1', 'i32', '4')
        $observation.CapacityRaw = $capacityRaw
        $words = New-Object 'System.Collections.Generic.List[uint32]'
        foreach ($line in ($capacityRaw -split "`r?`n")) {
            if ($line -match "^\s*0x[0-9a-fA-F]+:\s*([^']*)") {
                foreach ($word in [regex]::Matches($Matches[1], '\b[0-9a-fA-F]{8}\b')) {
                    $words.Add([Convert]::ToUInt32($word.Value, 16))
                }
            }
        }
        if ($words.Count -ne 5 -or $words[0] -ne 0 -or $words[1] -ne 0 -or $words[2] -ne 1 -or $words[4] -ne 0 -or $words[3] -gt 100) {
            throw 'The HAL capacity was not recognised; no battery value will be assumed.'
        }
        $observation.HalCapacity = [int]$words[3]
        $observation.GuardLevel = [Math]::Min($values.level, [int]$words[3])
        if ($observation.GuardLevel -lt 30) { throw 'The headset battery is below 30%. Plug the headset into the charger and try again.' }
        if ($values.temperature -ge 450) { throw 'The headset battery is too warm (45 C or more). Let it cool down and try again.' }
        if (-not $sourcePresent) { throw 'This change needs the headset on its charger. Plug the headset into the charger and try again.' }
        $observation.Passed = $true
    } catch {
        $observation.Error = $_.Exception.Message
        throw
    }
}


function Assert-Frequency90ReducedProfile {
    # A supported90 mode alone is insufficient: the effective profile must be
    # non-ETFR Reduced, with the exact published normal5328x2880 mode table.
    $fourK = Invoke-FrequencyShell @('settings', 'get', 'system', 'xr_display_4k_mode')
    $etfr = Invoke-FrequencyShell @('settings', 'get', 'system', 'xr_etfr_screen_enabled')
    $props = @{}
    foreach ($key in @('persist.yvr.4k_mode','persist.yvr.etfr_enabled','persist.yvr.last_render_type','persist.yvr.override_displayid')) {
        $props[$key] = Invoke-FrequencyShell @('getprop', $key)
    }
    # On a headset where the rendering was never changed, the settings read null and the properties are empty; the
    # render in use (last_render_type) and the mode table below still say what it is.
    if (@('0', 'null') -cnotcontains $fourK -or @('0', 'null') -cnotcontains $etfr -or
        @('0', '') -cnotcontains $props['persist.yvr.4k_mode'] -or
        @('0', '') -cnotcontains $props['persist.yvr.etfr_enabled'] -or $props['persist.yvr.last_render_type'] -cne '1' -or
        @('3', '') -cnotcontains $props['persist.yvr.override_displayid']) {
        throw '90 Hz needs Reduced rendering. Choose Reduced in Headset rendering first.'
    }
    $sf = Invoke-FrequencyShell @('dumpsys', 'SurfaceFlinger', '--displays')
    $internal = @([regex]::Split($sf, '(?m)(?=^(?:Virtual )?Display \d+\s*$)') | Where-Object {
        $_ -match '^Display \d+\s*\r?\n' -and $_ -match '(?m)^\s*connectionType=Internal\s*$'
    })
    if ($internal.Count -ne 1) { throw '90 Hz refused: there is not exactly one current Internal panel.' }
    $modes = [regex]::Matches($internal[0], '(?m)^\s*\{id=(\d+), hwcId=\d+, resolution=(\d+)x(\d+), refreshRate=([\d.]+) Hz,')
    $normal90 = @($modes | Where-Object { $_.Groups[2].Value -ceq '5328' -and $_.Groups[3].Value -ceq '2880' -and
        (Test-FrequencyEqual (Convert-FrequencyNumber $_.Groups[4].Value) 90) })
    if ($normal90.Count -ne 1 -or $internal[0] -match 'resolution=7104x3840,') {
        throw '90 Hz refused: the current mode table does not unambiguously publish Reduced 5328x2880 at 90 Hz.'
    }
    $result['Profile90Evidence'] = [ordered]@{ Utc=[DateTime]::UtcNow.ToString('o'); FourK=$fourK; Etfr=$etfr; Properties=$props; SurfaceFlinger=$sf; Normal90ModeId=$normal90[0].Groups[1].Value }
}

function Update-FrequencyAvailability {
    $result.Frequency90Available = $false
    $result.Frequency90Reason = '90 Hz not confirmed in the current profile.'
    $result.AvailableHz = @(72, 80)
    $result['Profile90Evidence'] = $null
    try {
        Assert-Frequency90ReducedProfile
        $result.Frequency90Available = $true
        $result.Frequency90Reason = ''
        $result.AvailableHz = @(72, 80, 90)
    } catch {
        # Other profiles may still use72/80. A failed profile read never offers90.
        $result.Frequency90Reason = $_.Exception.Message
    }
    # Identity/boot failure is not merely an unavailable mode: fail the operation.
    try { Assert-FrequencyIdentity } catch {
        $result.Frequency90Available = $false
        $result.AvailableHz = @(72, 80)
        $result['Profile90Evidence'] = $null
        $result.Frequency90Reason = $_.Exception.Message
        throw
    }
}

function Get-FrequencyTimeout {
    param([int]$Maximum = 3000)
    # Leave time for one Home rollback, Android lease expiry and independent cleanup.
    $limit = if ($cleanupPhase) { 220000 } else { 120000 }
    $remaining = [int]($limit - $operationClock.ElapsedMilliseconds)
    if ($remaining -lt 1) { throw 'The deadline for this refresh rate operation expired.' }
    if ($null -ne $runtimeClock) {
        $runtimeRemaining = [int](30000 - $runtimeClock.ElapsedMilliseconds)
        if ($runtimeRemaining -lt 1) { throw 'The new Home did not confirm the effective refresh rate within 30 seconds.' }
        $remaining = [Math]::Min($remaining, $runtimeRemaining)
    }
    return [Math]::Min($Maximum, $remaining)
}

function Write-FrequencyPowerKey {
    # The power-key journal (.tools\PowerKeys.ps1, pinned here). Written after the key; a missing or changed journal
    # script, or any failure in it, only loses the line and never holds back the key.
    param([string]$Key, [string]$Reason, [string]$Result, [string]$SentUtc, [double]$Seconds)
    try {
        $bytes = [IO.File]::ReadAllBytes((Join-Path $projectRoot '.tools\PowerKeys.ps1'))
        $hasher = [Security.Cryptography.SHA256]::Create()
        try { $hash = ([BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace('-', '') } finally { $hasher.Dispose() }
        if ($hash -cne 'A83CC19B41254E4B3A793BADD4B8839583CDA1397051B5EA464239C6366D40FA') { return }
        . ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes)))
        Write-PfdmPowerKey -Root $projectRoot -Key $Key -Origin 'Display & Refresh' -Reason $Reason -Result $Result -Serial $script:expectedSerial -Boot $script:latchedBootCount -SentUtc $SentUtc -Seconds $Seconds
    } catch { }
}

function Invoke-FrequencyShell {
    param([string[]]$Arguments, [int]$TimeoutMs = 3000, [string]$PowerKeyReason)
    $isMutation = ($Arguments.Count -ge 2 -and (($Arguments[0] -eq 'settings' -and $Arguments[1] -in @('put', 'delete')) -or
        ($Arguments[0] -eq 'am' -and $Arguments[1] -eq 'start') -or
        ($Arguments[0] -eq 'input' -and $Arguments[1] -eq 'keyevent') -or
        ($Arguments.Count -ge 4 -and $Arguments[0] -eq 'service' -and $Arguments[1] -eq 'call' -and $Arguments[2] -eq 'yvr_runtime' -and $Arguments[3] -eq '13')))
    if ($isMutation) {
        Assert-FrequencyIdentity
        if (-not $cleanupPhase) { Assert-FrequencySafety ('BeforeMutation:' + ($Arguments -join ' ')) }
        if (-not $cleanupPhase -and $FrequencyHz -eq 90) { Assert-Frequency90ReducedProfile }
        # Cleanup safety is read/reported independently in finally. Same-boot
        # identity is still mandatory, but power loss must not strand sensor0.
    }
    if ($Arguments.Count -eq 3 -and $Arguments[0] -eq 'input' -and
        $Arguments[1] -eq 'keyevent' -and $Arguments[2] -eq 'KEYCODE_WAKEUP') {
        # Set after identity/source guards, before ADB: a failed reply may follow
        # an effective wake and must still restore the original physical Off.
        $script:wakeAttempted = $true
        $result.WakeRequested = $true
    }
    $sent = [DateTimeOffset]::UtcNow; $outcome = 'failed'
    try {
        $reply = Invoke-HeadsetAdb (@('-s', $deviceSerial, 'shell') + $Arguments) (Get-FrequencyTimeout $TimeoutMs)
        $outcome = if ($reply.Code -eq 0) { 'accepted' } elseif ($reply.Code -eq 124) { 'no reply' } else { 'failed' }
    } finally {
        if ($PowerKeyReason) { Write-FrequencyPowerKey $Arguments[2] $PowerKeyReason $outcome $sent.ToString('yyyy-MM-ddTHH:mm:ss.fffzzz') ([DateTimeOffset]::UtcNow - $sent).TotalSeconds }
    }
    if ($reply.Code -ne 0) { throw "ADB: $($reply.Output)" }
    return $reply.Output.Trim()
}

function Assert-FrequencyIdentity {
    if (-not (Test-HeadsetIdentity $deviceSerial (Get-FrequencyTimeout))) {
        throw 'The headset identity is no longer confirmed; no further change commands were sent.'
    }
    $firmware = Invoke-FrequencyShell @('getprop', 'ro.build.display.id')
    if (@('D3_4.7.0.190', 'D3_4.7.0.191') -cnotcontains $firmware -or
        ($ExpectedFirmware -cne 'Auto' -and $firmware -cne $ExpectedFirmware) -or
        ($null -ne $script:sessionFirmware -and $firmware -cne $script:sessionFirmware)) {
        throw 'The firmware changed or is unsupported; no further refresh rate changes were sent.'
    }
    if ($null -eq $script:sessionFirmware) { $script:sessionFirmware = $firmware }
    $result.Firmware = $firmware
    $boot = Invoke-FrequencyShell @('settings', 'get', 'global', 'boot_count')
    if ($boot -notmatch '^\d+$') { throw 'The current boot was not recognised.' }
    if ($null -eq $script:latchedBootCount) { $script:latchedBootCount = $boot }
    elseif ($boot -cne $script:latchedBootCount) { throw 'The boot changed; further changes and restoration in this context were refused.' }
}

function Convert-FrequencyNumber {
    param([string]$Value)
    $parsed = 0.0
    if (-not [double]::TryParse($Value, [Globalization.NumberStyles]::Float,
        [Globalization.CultureInfo]::InvariantCulture, [ref]$parsed)) { return $null }
    if ([double]::IsNaN($parsed) -or [double]::IsInfinity($parsed) -or $parsed -le 0) { return $null }
    return $parsed
}

function Test-FrequencyAwake {
    # The VR runtime dump is never read while the headset sleeps.
    $power = Invoke-FrequencyShell @('dumpsys', 'power')
    return ($power -match '(?m)^\s*mWakefulness=Awake\s*$')
}

function Read-FrequencyState {
    $configured = Invoke-FrequencyShell @('settings', 'get', 'system', $frequencyKey)
    $sf = Invoke-FrequencyShell @('dumpsys', 'SurfaceFlinger', '--displays')
    $awake = Test-FrequencyAwake
    $native = ''
    if ($awake) { $native = Invoke-FrequencyShell @('dumpsys', 'vrruntimeservice_native', '-d') }
    $homeMatches = [regex]::Matches($native, 'Home pid:(\d+), VrMode:(\d+)[^\r\n]*?RefreshRate:([\d.]+)')
    $homeHz = $null
    $homePid = ''
    $vrMode = ''
    if ($homeMatches.Count -eq 1) {
        $homePid = $homeMatches[0].Groups[1].Value
        $vrMode = $homeMatches[0].Groups[2].Value
        $homeHz = Convert-FrequencyNumber $homeMatches[0].Groups[3].Value
    }
    # Physical displays precede the virtual overlays in the tested firmware dump.
    $physicalPart = ($sf -split 'Virtual Display', 2)[0]
    $physicalMatches = [regex]::Matches($physicalPart, '\bactiveMode=([\d.]+) Hz')
    $physicalHz = $null
    if ($physicalMatches.Count -eq 1) {
        $physicalHz = Convert-FrequencyNumber $physicalMatches[0].Groups[1].Value
    }
    if (-not $awake) {
        # Asleep: no runtime dump. In the 34 recorded changes that started with the panel off
        # the panel's active mode always equalled the Home rate
        # read from the runtime, so the panel stands for Home until the headset is awake.
        $homeProcessId = Invoke-FrequencyShell @('pidof', 'com.yvr.spatialhome')
        if ($homeProcessId -match '^\d+$') { $homePid = $homeProcessId }
        $homeHz = $physicalHz
    }
    $configuredHz = $null
    if ($configured -match '^(72|80|90)$') { $configuredHz = [int]$configured }
    elseif ($configured -eq 'null') {
        # Never chosen on this headset: Home runs at its own rate, and that rate is the choice.
        foreach ($hz in @(72, 80, 90)) {
            if ((Test-FrequencyEqual $homeHz $hz) -and (Test-FrequencyEqual $physicalHz $hz)) { $configuredHz = $hz }
        }
    }
    $result.ConfiguredHz = $configuredHz
    $result.HomeHz = $homeHz
    $result['HomeHzSource'] = if ($awake) { 'runtime' } else { 'panel, headset asleep' }
    $result.PhysicalHz = $physicalHz
    return [PSCustomObject]@{
        ConfiguredText = $configured; ConfiguredHz = $configuredHz
        HomeHz = $homeHz; PhysicalHz = $physicalHz; Pid = $homePid; VrMode = $vrMode
        Native = $native; Awake = $awake
    }
}

function Test-FrequencyEqual {
    param($Actual, [int]$Expected)
    return ($null -ne $Actual -and [Math]::Abs([double]$Actual - $Expected) -lt 0.01)
}

function Read-HomePid {
    $homeProcessId = Invoke-FrequencyShell @('pidof', 'com.yvr.spatialhome')
    if ($homeProcessId -notmatch '^\d+$') { throw 'Could not identify a single Home process.' }
    return $homeProcessId
}

function Assert-HomeFocused {
    param([switch]$AllowInitializing)
    $activity = Invoke-FrequencyShell @('dumpsys', 'activity', 'activities')
    $focused = @($activity -split "`r?`n" | Where-Object { $_ -match 'mFocusedApp=' -and $_ -notmatch 'mFocusedApp=\s*null' })
    $homeFocused = $false
    foreach ($line in $focused) {
        if ($line.Contains($homeComponent)) { $homeFocused = $true }
        elseif ($line -notmatch 'com\.yvr\.main/') {
            # Name the app in front so the person knows what to close (package name when no label is known).
            $openApp = if ($line -match '\s([A-Za-z][\w.]+)/') { $Matches[1] } else { 'another app' }
            throw ('Close ' + $openApp + ' on the headset (and any windows in Home), then try changing the refresh rate again. Nothing was changed.')
        }
    }
    if (-not $homeFocused -and -not $AllowInitializing) {
        throw 'Home must be in front in the headset to change the refresh rate. Close the open app there and try again. Nothing was changed.'
    }
    if (-not (Test-FrequencyAwake)) {
        # Asleep: the Activity Manager check above is the whole check. The Apply
        # wakes the headset and repeats this check, runtime included, before any change.
        $observations.Add([PSCustomObject]@{ Stage = 'RuntimeFocusNotReadAsleep'; Utc = [DateTime]::UtcNow.ToString('o') })
        return
    }
    $native = Invoke-FrequencyShell @('dumpsys', 'vrruntimeservice_native', '-d')
    $focus = [regex]::Match($native, '(?m)^\s*FocusApp:\d+\s+(\S+)')
    if ($focus.Success -and $focus.Groups[1].Value -ne 'com.yvr.spatialhome') {
        throw 'Another app is in front in the headset. Close it there and try again. The Home refresh rate was not changed.'
    }
}

function Read-PresenceSensor {
    $reply = Invoke-FrequencyShell @('service', 'call', 'yvr_runtime', '14')
    if ($reply -notmatch '00000000\s+0000000([01])') {
        throw 'The presence sensor did not return a recognised state.'
    }
    return $Matches[1]
}

function Restore-FrequencySetting {
    param([string]$Namespace, [string]$Key, [string]$Value)
    $current = Invoke-FrequencyShell @('settings', 'get', $Namespace, $Key)
    if ($current -ne $Value) {
        if ($Value -eq 'null') { $null = Invoke-FrequencyShell @('settings', 'delete', $Namespace, $Key) }
        else { $null = Invoke-FrequencyShell @('settings', 'put', $Namespace, $Key, $Value) }
    }
    $confirmed = Invoke-FrequencyShell @('settings', 'get', $Namespace, $Key)
    if ($confirmed -ne $Value) { throw "${Key}: the original value was not confirmed." }
}

function Assert-FrequencyLease {
    if ($null -eq $leaseProcess -or $leaseProcess.HasExited -or $null -eq $leasePump -or $leasePump.Failure) {
        $detail = if ($null -ne $leasePump) { $leasePump.Failure } else { '' }
        throw "The temporary keep-awake session ended. $detail"
    }
}

function Start-FrequencyLease {
    Assert-FrequencyIdentity
    Assert-FrequencyPanelsOn
    Assert-FrequencySafety 'BeforeLease'
    $scriptPath = Join-Path $projectRoot '.tools\pfdm-awake-lease.sh'
    if (-not (Test-Path -LiteralPath $scriptPath)) { throw 'The local keep-awake helper is missing.' }
    $push = Invoke-HeadsetAdb @('-s', $deviceSerial, 'push', $scriptPath, '/data/local/tmp/pfdm-frequency-awake-fw190.sh') (Get-FrequencyTimeout 5000)
    if ($push.Code -ne 0) { throw 'Could not prepare the temporary keep-awake.' }
    if (-not ('PfdmFrequencyLeasePump190' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Threading;
public sealed class PfdmFrequencyLeasePump190 : IDisposable {
    private readonly Process process;
    private readonly object inputLock = new object();
    private readonly ManualResetEvent stop = new ManualResetEvent(false);
    private readonly Thread thread;
    private readonly int lifetimeMs;
    private bool released;
    public volatile string Failure;
    public PfdmFrequencyLeasePump190(Process child, int maximumLifetimeMs) {
        process = child; lifetimeMs = maximumLifetimeMs;
        thread = new Thread(Run); thread.IsBackground = true; thread.Start();
    }
    private void Release() {
        lock (inputLock) {
            if (released) return;
            released = true;
            try { if (!process.HasExited) { process.StandardInput.Write("RELEASE\n"); process.StandardInput.Flush(); } }
            catch (Exception ex) { if (Failure == null) Failure = ex.Message; }
            finally { try { process.StandardInput.Close(); } catch { } }
        }
    }
    private void Run() {
        Stopwatch clock = Stopwatch.StartNew();
        try {
            while (!stop.WaitOne(0)) {
                if (clock.ElapsedMilliseconds >= lifetimeMs) { Failure = "Maximum keep-awake time of 180 s reached."; break; }
                lock (inputLock) {
                    if (process.HasExited) { Failure = "The keep-awake ADB client exited."; break; }
                    process.StandardInput.Write("KEEPALIVE\n"); process.StandardInput.Flush();
                }
                int remaining = Math.Max(1, lifetimeMs - (int)clock.ElapsedMilliseconds);
                if (stop.WaitOne(Math.Min(3000, remaining))) break;
            }
        } catch (Exception ex) { Failure = ex.Message; }
        finally { Release(); }
    }
    public void Dispose() {
        stop.Set();
        if (!thread.Join(5000)) { Failure = "The keep-awake thread did not finish in time."; return; }
        Release(); stop.Dispose();
    }
}
'@ | Out-Null
    }
    $tracking = if ($baseline.Tracking -eq '1') { '1' } else { '0' }
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $adbPath
    # Serial is identity-pinned by HeadsetTransport; remote arguments are constants/0/1.
    $start.Arguments = "-s $deviceSerial shell -T sh /data/local/tmp/pfdm-frequency-awake-fw190.sh $tracking $sessionFirmware $expectedSerial $($baseline.BootCount)"
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $script:leaseProcess = New-Object System.Diagnostics.Process
    $leaseProcess.StartInfo = $start
    if (-not $leaseProcess.Start()) { throw 'Could not start the temporary keep-awake.' }
    $script:leaseErrorTask = $leaseProcess.StandardError.ReadToEndAsync()
    $script:leaseReadyTask = $leaseProcess.StandardOutput.ReadLineAsync()
    $script:leasePump = New-Object PfdmFrequencyLeasePump190($leaseProcess, 180000)
    if (-not $leaseReadyTask.Wait((Get-FrequencyTimeout 10000))) { throw 'The headset did not confirm keep-awake within 10 seconds.' }
    $script:leaseReadyLine = $leaseReadyTask.Result
    $script:leaseTailTask = $leaseProcess.StandardOutput.ReadToEndAsync()
    if ($leaseReadyLine -notmatch '^PFDM_AWAKE_READY previous=([01]) current=0 tracking_previous=(0|1|null) tracking_current=([01])$') {
        throw "Unexpected keep-awake reply: $leaseReadyLine"
    }
    if ($Matches[1] -ne $baseline.Sensor -or $Matches[2] -ne $baseline.Tracking -or $Matches[3] -ne $tracking) {
        throw 'The presence/tracking state changed between the backup and the start of keep-awake.'
    }
    Assert-FrequencyLease
}

function Stop-FrequencyLease {
    if ($null -eq $leaseProcess) { return }
    $tail = ''
    $stderr = ''
    $forcedClientExit = $false
    try {
        if ($null -ne $leasePump) {
            $leasePump.Dispose()
            if ($leasePump.Failure) { $restoreErrors.Add('Keepalive: ' + $leasePump.Failure) }
        }
        else { try { $leaseProcess.StandardInput.Close() } catch { } }
        if (-not $leaseProcess.WaitForExit(8000)) {
            $forcedClientExit = $true
            $leaseProcess.Kill()
            if (-not $leaseProcess.WaitForExit(3000)) { throw 'The keep-awake ADB client did not exit.' }
        }
        if ($null -ne $leaseReadyTask -and -not $leaseReadyTask.Wait(3000)) {
            throw 'Could not finish reading the keep-awake reply.'
        }
        if ($null -eq $leaseTailTask) { $script:leaseTailTask = $leaseProcess.StandardOutput.ReadToEndAsync() }
        if (-not $leaseTailTask.Wait(3000)) { throw 'The final keep-awake read did not finish.' }
        $tail = $leaseTailTask.Result
        if ($null -ne $leaseErrorTask -and $leaseErrorTask.Wait(3000)) { $stderr = $leaseErrorTask.Result }
        $script:leaseOutput = $leaseReadyLine + "`n" + $tail
        $script:leaseErrorsText = $stderr
        $pattern = '(?m)^PFDM_AWAKE_RESTORED sensor=' + [regex]::Escape([string]$baseline.Sensor) +
            ' tracking=' + [regex]::Escape([string]$baseline.Tracking) + '\s*$'
        if ($tail -notmatch $pattern -or $stderr -match 'PFDM_AWAKE_ERROR' -or $leaseProcess.ExitCode -ne 0) {
            throw "The keep-awake helper did not confirm a clean restoration. $stderr"
        }
    } catch {
        $restoreErrors.Add('Keep-awake: ' + $_.Exception.Message)
        # No fallback setter may race the Android loop. Its missing-heartbeat
        # watchdog is 20s; wait longer after stopping this client's keepalives.
        Start-Sleep -Milliseconds 22000
    } finally {
        if ($forcedClientExit) { $restoreErrors.Add('Only the local keep-awake ADB client had to be terminated.') }
        try { $leaseProcess.Dispose() } catch { }
    }
}

function Restart-FrequencyHome {
    param([int]$ExpectedHz, [string]$PreviousPid)
    Assert-FrequencyIdentity
    Assert-FrequencyLease
    $reply = Invoke-FrequencyShell @('am', 'start', '-W', '-S', '-n', $homeComponent) 25000
    if ($reply -match '(?im)^\s*Error:' -or $reply -notmatch '(?im)^\s*Status:\s*ok\s*$') {
        throw "The Home restart did not confirm Status: ok. $reply"
    }
    $script:runtimeClock = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        do {
            Assert-FrequencyLease
            $state = Read-FrequencyState
            $homeProcessId = ''
            try { $homeProcessId = Read-HomePid }
            catch {
                $observations.Add([PSCustomObject]@{ Stage = 'WaitingForHomePid'; Detail = $_.Exception.Message })
                $null = Get-FrequencyTimeout
            }
            $newPid = ($homeProcessId -ne $PreviousPid)
            if ($newPid) { $result.HomeRestarted = $true }
            $observations.Add([PSCustomObject]@{
                Utc = [DateTime]::UtcNow.ToString('o'); ExpectedHz = $ExpectedHz
                Pid = $homeProcessId; VrMode = $state.VrMode
                ConfiguredHz = $state.ConfiguredHz; HomeHz = $state.HomeHz; PhysicalHz = $state.PhysicalHz
            })
            if ($newPid -and $state.Pid -eq $homeProcessId -and $state.VrMode -eq '1' -and
                $state.ConfiguredHz -eq $ExpectedHz -and
                (Test-FrequencyEqual $state.HomeHz $ExpectedHz) -and
                (Test-FrequencyEqual $state.PhysicalHz $ExpectedHz)) {
                if ($ExpectedHz -eq 90 -and -not $cleanupPhase) { Assert-Frequency90ReducedProfile }
                return $state
            }
            if ($runtimeClock.ElapsedMilliseconds -ge 30000) { break }
            Start-Sleep -Milliseconds 300
        } while ($runtimeClock.ElapsedMilliseconds -lt 30000)
        throw "The new Home did not confirm $ExpectedHz Hz in Home and on the physical display within 30 seconds."
    } finally { $script:runtimeClock = $null }
}

try {
    Assert-FrequencyFirmwarePins
    if (-not (Test-Path -LiteralPath $adbPath)) { throw 'The local ADB tool is missing.' }
    . (Join-Path $toolsRoot 'HeadsetTransport.ps1')
    if ($Action -eq 'Apply') {
        $mutex = New-Object System.Threading.Mutex($false, 'Local\PFDM_MR_Screen_USB')
        try { $ownsMutex = $mutex.WaitOne(0) }
        catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true; throw 'The previous session ended unexpectedly and abandoned the mutex. Confirm the headset state before changing the refresh rate.' }
        if (-not $ownsMutex) { throw 'Close mirroring before changing the Home refresh rate.' }
    }
    if ($Mode -eq 'Auto') {
        $probe = Invoke-HeadsetAdb @('devices') 4000
        $Mode = if ($probe.Code -eq 0 -and $probe.Output -match ('(?m)^' + [regex]::Escape($expectedSerial) + '\s+device\s*$')) { 'USB' } else { 'WiFi' }
    }
    # Never enable legacy TCP/IP or change ADB device mode while inspecting/applying.
    $connection = Resolve-HeadsetConnection -ConnectionMode $Mode -DisableUsbBootstrap -NoCacheWrite:($Action -eq 'Inspect')
    $deviceSerial = $connection.Serial
    Assert-FrequencyIdentity
    $state = Read-FrequencyState
    Update-FrequencyAvailability
    if ($Action -eq 'Apply' -and $FrequencyHz -eq 90) { Assert-Frequency90ReducedProfile }
    if ($Action -eq 'Inspect') {
        $result.Success = $true
        $result.Message = 'Refresh rates read without waking the headset or restarting Home. 72 Hz can reduce rendering work; the battery saving is not quantified.'
    } elseif ($state.ConfiguredHz -eq $FrequencyHz -and
        (Test-FrequencyEqual $state.HomeHz $FrequencyHz) -and (Test-FrequencyEqual $state.PhysicalHz $FrequencyHz)) {
        if ($FrequencyHz -eq 90) { Assert-Frequency90ReducedProfile }
        $result.Success = $true
        $result.Message = "$FrequencyHz Hz is already configured and active. No change or restart was needed."
    } elseif (-not $AllowHomeRestart) {
        $result.Message = 'The change requires restarting Home only. Nothing was changed; use the explicit Apply and restart Home button.'
    } else {
        # For about 40 seconds after a headset restart, Home and the display run at 90 Hz before they take the saved
        # rate. Wait for them to settle instead of refusing the change.
        $settleClock = [Diagnostics.Stopwatch]::StartNew()
        while ($null -ne $state.ConfiguredHz -and $settleClock.ElapsedMilliseconds -lt 60000 -and
               (-not (Test-FrequencyEqual $state.HomeHz $state.ConfiguredHz) -or
                -not (Test-FrequencyEqual $state.PhysicalHz $state.ConfiguredHz))) {
            Start-Sleep -Seconds 5
            $state = Read-FrequencyState
        }
        if ($null -eq $state.ConfiguredHz -or
            -not (Test-FrequencyEqual $state.HomeHz $state.ConfiguredHz) -or
            -not (Test-FrequencyEqual $state.PhysicalHz $state.ConfiguredHz)) {
            throw 'The original setting and effective refresh rates do not agree on 72, 80 or 90 Hz. Nothing was changed; refresh the status before trying again.'
        }
        Assert-HomeFocused
        $sensor = Read-PresenceSensor
        $tracking = Invoke-FrequencyShell @('settings', 'get', 'system', 'vr_tracking_enabled')
        $stay = Invoke-FrequencyShell @('settings', 'get', 'global', 'stay_on_while_plugged_in')
        $boot = Invoke-FrequencyShell @('settings', 'get', 'global', 'boot_count')
        $homeProcessId = Read-HomePid
        $physicalPower = Read-FrequencyPhysicalPower 'BaselinePhysicalPower'
        if ($tracking -notmatch '^(0|1|null)$' -or $stay -notmatch '^([0-7]|null)$' -or $boot -notmatch '^\d+$' -or $homeProcessId -ne $state.Pid) {
            throw 'The original tracking, keep-awake, boot or Home process state was not recognised.'
        }
        if ($physicalPower -cnotin @('On', 'Off')) {
            throw 'The original physical panel state is neither On nor Off; nothing was changed.'
        }
        $result.PhysicalPowerOriginal = $physicalPower
        $baseline = [ordered]@{
            CreatedUtc = [DateTime]::UtcNow.ToString('o'); Serial = $expectedSerial
            Connection = $deviceSerial; Firmware = $sessionFirmware; Mode = $Mode
            RequestedHz = $FrequencyHz; Frequency = $state.ConfiguredText; ConfiguredHz = $state.ConfiguredHz
            HomeHz = $state.HomeHz; PhysicalHz = $state.PhysicalHz; Pid = $homeProcessId
            Sensor = $sensor; Tracking = $tracking; StayAwake = $stay; BootCount = $boot
            PhysicalPower = $physicalPower
        }
        $backupFolder = Join-Path $projectRoot '.backups'
        [void][System.IO.Directory]::CreateDirectory($backupFolder)
        $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
        $result.BackupPath = Join-Path $backupFolder ("headset-frequency-$stamp-$([Guid]::NewGuid().ToString('N').Substring(0, 8)).json")
        [IO.File]::WriteAllText($result.BackupPath, ($baseline | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding($false)))
        if ($baseline.PhysicalPower -ceq 'Off') {
            if (-not $AllowWake) {
                throw 'The physical panel must be On before starting. Wake the headset normally, or use -AllowWake for this explicit change.'
            }
            $null = Invoke-FrequencyShell @('input', 'keyevent', 'KEYCODE_WAKEUP') -PowerKeyReason 'wake the displays for the refresh-rate change'
            Wait-FrequencyPhysicalPower 'On' 'PhysicalPowerAfterExplicitWake'
        }
        Assert-FrequencyPanelsOn
        if ($FrequencyHz -eq 90) { Assert-Frequency90ReducedProfile }
        Start-FrequencyLease
        Assert-FrequencyIdentity
        Assert-HomeFocused
        $frequencyTouched = $true
        $result.Changed = $true
        $null = Invoke-FrequencyShell @('settings', 'put', 'system', $frequencyKey, ([string]$FrequencyHz))
        $confirmed = Invoke-FrequencyShell @('settings', 'get', 'system', $frequencyKey)
        if ($confirmed -ne [string]$FrequencyHz) { throw 'The requested refresh rate value was not saved.' }
        $null = Restart-FrequencyHome $FrequencyHz $homeProcessId
        $bootAfter = Invoke-FrequencyShell @('settings', 'get', 'global', 'boot_count')
        if ($bootAfter -ne $baseline.BootCount) { throw 'The boot count changed unexpectedly.' }
        if ($FrequencyHz -eq 90) { Assert-Frequency90ReducedProfile }
        $result.Success = $true
        $result.Message = "$FrequencyHz Hz confirmed in Home and on the physical display after restarting Home only. The headset was not restarted."
    }
} catch {
    $errorsFound.Add($_.Exception.Message)
    $result.Success = $false
    $result.Message = $_.Exception.Message
} finally {
    $cleanupPhase = $true
    if ($null -ne $baseline) {
        try { Assert-FrequencySafety 'BeforeCleanup' }
        catch { $restoreErrors.Add('Safety guard at exit (independent restoration kept): ' + $_.Exception.Message) }
    }
    if (-not $result.Success -and $frequencyTouched -and $null -ne $baseline) {
        try {
            Assert-FrequencyIdentity
            Restore-FrequencySetting 'system' $frequencyKey $baseline.Frequency
        } catch { $restoreErrors.Add('Refresh rate preference: ' + $_.Exception.Message) }
        # Runtime rollback is attempted independently of the preference readback.
        try {
            Assert-FrequencyIdentity
            Assert-HomeFocused -AllowInitializing
            $oldPid = $baseline.Pid
            try { $oldPid = Read-HomePid }
            catch { $observations.Add([PSCustomObject]@{ Stage = 'RollbackPreviousPidUnavailable'; Detail = $_.Exception.Message }) }
            $null = Restart-FrequencyHome ([int]$baseline.ConfiguredHz) $oldPid
        } catch { $restoreErrors.Add('Effective Home refresh rate: ' + $_.Exception.Message) }
    }
    Stop-FrequencyLease
    if ($null -ne $baseline -and $null -ne $leaseProcess) {
        $safeRestore = $false
        try { Assert-FrequencyIdentity; $safeRestore = $true }
        catch { $restoreErrors.Add('Identity before restoration: ' + $_.Exception.Message) }
        if ($safeRestore) {
            # Restore every independent value even when a different restoration fails.
            try { Restore-FrequencySetting 'system' 'vr_tracking_enabled' $baseline.Tracking }
            catch { $restoreErrors.Add('Tracking: ' + $_.Exception.Message) }
            try { Restore-FrequencySetting 'global' 'stay_on_while_plugged_in' $baseline.StayAwake }
            catch { $restoreErrors.Add('Android keep-awake: ' + $_.Exception.Message) }
            try {
                if ((Read-PresenceSensor) -ne $baseline.Sensor) {
                    $null = Invoke-FrequencyShell @('service', 'call', 'yvr_runtime', '13', 'i32', $baseline.Sensor)
                }
                if ((Read-PresenceSensor) -ne $baseline.Sensor) { throw 'The original sensor state was not confirmed.' }
            } catch { $restoreErrors.Add('Presence: ' + $_.Exception.Message) }
        }
        try {
            $finalState = Read-FrequencyState
            $finalExpectedHz = if ($result.Success) { $FrequencyHz } else { [int]$baseline.ConfiguredHz }
            if ($finalState.ConfiguredHz -ne $finalExpectedHz -or
                -not (Test-FrequencyEqual $finalState.HomeHz $finalExpectedHz) -or
                -not (Test-FrequencyEqual $finalState.PhysicalHz $finalExpectedHz)) {
                throw "The final read did not confirm $finalExpectedHz Hz as configured, in Home and on the physical display."
            }
            Update-FrequencyAvailability
            if ($result.Success -and $finalExpectedHz -eq 90) { Assert-Frequency90ReducedProfile }
            $bootAfter = Invoke-FrequencyShell @('settings', 'get', 'global', 'boot_count')
            if ($bootAfter -ne $baseline.BootCount) { throw 'The boot count changed unexpectedly.' }
        } catch { $restoreErrors.Add('Final read: ' + $_.Exception.Message) }
    }
    # Keep physical sleep independent of setting, lease and frequency failures.
    # Only the exact device/firmware/boot woken by this operation may be slept.
    if ($wakeAttempted -and $null -ne $baseline -and $baseline.PhysicalPower -ceq 'Off') {
        try {
            Assert-FrequencyIdentity
            $null = Invoke-FrequencyShell @('input', 'keyevent', 'KEYCODE_SLEEP') -PowerKeyReason 'put the displays back to sleep after the refresh-rate change'
            Wait-FrequencyPhysicalPower 'Off' 'PhysicalPowerRestored'
            $result.PhysicalPowerRestored = $true
        } catch {
            $result.PhysicalPowerRestored = $false
            $restoreErrors.Add('Original physical sleep state: ' + $_.Exception.Message)
        }
    }
    if ($restoreErrors.Count -gt 0) {
        $result.Success = $false
        $result.Message += ' The restoration or the final check needs attention: ' + ($restoreErrors.ToArray() -join ' ')
    } elseif (-not $result.Success -and $frequencyTouched) {
        $result.Message += ' The previous preference and effective refresh rate and the presence/tracking/keep-awake states were restored and verified.'
    }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}

$result.Errors = @($errorsFound.ToArray())
$result.RestoreErrors = @($restoreErrors.ToArray())
if ($result.BackupPath) {
    try {
        $audit = [ordered]@{
            FinishedUtc = [DateTime]::UtcNow.ToString('o'); Baseline = $baseline
            Result = $result; Observations = @($observations.ToArray())
            LeaseReady = $leaseReadyLine; LeaseOutput = $leaseOutput; LeaseStderr = $leaseErrorsText
        }
        [IO.File]::WriteAllText(($result.BackupPath -replace '\.json$', '.result.json'),
            ($audit | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
    } catch {
        $result.Success = $false
        $result.Message += ' Could not save the final log: ' + $_.Exception.Message
        $result.Errors += $_.Exception.Message
    }
}
$result | ConvertTo-Json -Compress -Depth 6
if (-not $result.Success) { exit 1 }
