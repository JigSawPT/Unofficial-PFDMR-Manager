<#
.SYNOPSIS
    Inspect or change the Play For Dream MR headset's 4K/Eco rendering profile.
.DESCRIPTION
    Reads or applies the headset's xr_display_4k_mode setting over ADB (USB or Wi-Fi)
    with firmware-contract verification, battery guards, and automatic rollback on error.
    Outputs a single JSON line to stdout and exits 0 on success or 1 on failure.
.PARAMETER Mode
    Transport mode: Auto (default, detects USB first then Wi-Fi), USB, or WiFi.
.PARAMETER Action
    Inspect (read-only, default) or Apply (requires -AllowReboot to complete a mode change).
.PARAMETER RenderMode
    Target rendering profile for Apply: 4K (3840x3552/eye) or Eco (2880x2664/eye).
.PARAMETER AllowReboot
    Required with -Action Apply to permit rebooting the headset into the new profile.
.PARAMETER ExpectedFirmware
    Expected headset firmware build (Auto, D3_4.7.0.190, or D3_4.7.0.191).
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .tools\HeadsetPower.ps1 -Action Inspect
#>
param(
    [ValidateSet('Auto', 'USB', 'WiFi')][string]$Mode = 'Auto',
    [ValidateSet('Inspect', 'Apply')][string]$Action = 'Inspect',
    [ValidateSet('Eco', '4K')][string]$RenderMode = '4K',
    [switch]$AllowReboot,
    [ValidateSet('Auto', 'D3_4.7.0.190', 'D3_4.7.0.191')][string]$ExpectedFirmware = 'Auto'
)

# JSON is the only success-stream output. Never switch the device's ADB mode.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$expectedSerial = $null # Read from the installation configuration before any headset contact.
# The fw190 ABI/proofs stay immutable; fw191 is carried forward.
$sessionFirmware = $null
$projectRoot = Split-Path -Parent $PSScriptRoot
$toolsRoot = Join-Path $projectRoot '.tools'
$adbPath = Join-Path $toolsRoot 'android\platform-tools\adb.exe'
$wifiConfigPath = Join-Path $toolsRoot 'headset-wifi.json'
$deviceSerial = $null
$mutex = $null
$ownsMutex = $false
$baseline = $null
$mutationStarted = $false
$rebootRequested = $false
$reconnectClock = $null
$reconnectBudgetMs = 160000
$coupledProperties = @('persist.yvr.4k_mode', 'persist.yvr.override_displayid', 'persist.yvr.etfr_enabled', 'persist.yvr.last_render_type')
$batteryGuards = New-Object 'System.Collections.Generic.List[object]'
$result = [ordered]@{
    Success = $false
    RenderMode = 'Unknown'
    RuntimeRenderType = ''
    NeedsReboot = $false
    Rebooted = $false
    Reconnected = $false
    Message = ''
    BackupPath = ''
    RebootRequested = $false
    BatteryGuards = $batteryGuards
    Firmware = ''
    ReviewedFirmware = 'D3_4.7.0.190'
}

function Get-PowerSha256 {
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

function Assert-PowerFirmwarePins {
    # The authorized headset serial comes from the installation configuration (see Configure-Installation.ps1).
    . (Join-Path $toolsRoot 'InstallationConfig.ps1')
    $script:expectedSerial = (Get-PFDMInstallationConfig -Root $projectRoot).HeadsetSerial
    $pins = @(
        @('.tools\HeadsetTransport.ps1', '78695B328C7BAFFF878D7D1A6D0F46B11249BD6F6934CE485B333E46A434D53B'),
        @('.tools\android\platform-tools\adb.exe', 'B4A6B455702684652CCCF7B46258B29E653538904359A58FD4931CF3EF286B3F'),
        @('.tools\firmware-contracts\fw190\contract.json', '72EACE6DF57D601404BD5387A664CA47A35C543375BBF868C8C3A1071E16A5F0')
    )
    foreach ($pin in $pins) {
        $path = Join-Path $projectRoot $pin[0]
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or
            (Get-PowerSha256 $path) -cne $pin[1]) {
            throw ('A reviewed dependency changed or is missing: ' + $pin[0])
        }
    }
    $review = Get-Content -LiteralPath (Join-Path $projectRoot '.tools\firmware-contracts\fw190\contract.json') -Raw | ConvertFrom-Json
    if ($review.firmware -cne 'D3_4.7.0.190' -or $review.schema -ne 2 -or $review.scope -cne 'firmware-abi' -or
        $review.static_contract_validated -isnot [bool] -or -not $review.static_contract_validated -or
        $review.system_jar_bytes_equal_to_reviewed_old_cache -isnot [bool] -or -not $review.system_jar_bytes_equal_to_reviewed_old_cache) {
        throw 'The static firmware 190 contract was not validated for this device.'
    }
    if ($Action -eq 'Apply') {
        # This is a distinct gate: the4K observer is in VrCore, NOT services.jar.
        $consumerPath = Join-Path $toolsRoot 'firmware-contracts\fw190\consumer190-contract.json'
        if (-not (Test-Path -LiteralPath $consumerPath -PathType Leaf)) {
            throw 'Apply blocked: the current VrCore 190 4K consumer is not yet proven.'
        }
        if ((Get-PowerSha256 $consumerPath) -cne 'E99EFBAD7BF72DEBF7A22FE18653739C8355BD5948415AEBF5E9E20C772A9002') {
            throw 'Apply blocked: the firmware 190 4K consumer proof changed.'
        }
        $consumer = Get-Content -LiteralPath $consumerPath -Raw | ConvertFrom-Json
        if ($consumer.firmware -cne 'D3_4.7.0.190' -or $consumer.schema -ne 2 -or $consumer.scope -cne 'firmware-abi' -or
            $consumer.current_consumer_validated -isnot [bool] -or -not $consumer.current_consumer_validated -or
            $consumer.classes_dex_equal -isnot [bool] -or -not $consumer.classes_dex_equal -or
            $consumer.target_native_render_mapping_validated -isnot [bool] -or -not $consumer.target_native_render_mapping_validated -or
            $consumer.setting -cne 'xr_display_4k_mode' -or $consumer.namespace -cne 'system') {
            throw 'Apply blocked: the VrCore 190 4K consumer is not proven.'
        }
    }
}

function Get-PowerTimeout {
    param([int]$Maximum = 5000)
    if ($null -eq $reconnectClock) { return $Maximum }
    $remaining = [int]($reconnectBudgetMs - $reconnectClock.ElapsedMilliseconds)
    if ($remaining -le 0) { throw 'The 160-second wait after the restart request expired.' }
    return [Math]::Min($Maximum, $remaining)
}

function Read-PowerValue {
    param([string[]]$Arguments, [int]$MaximumTimeoutMs = 5000)
    $reply = Invoke-HeadsetAdb (@('-s', $deviceSerial, 'shell') + $Arguments) (Get-PowerTimeout $MaximumTimeoutMs)
    if ($reply.Code -ne 0) { throw $reply.Output }
    return $reply.Output.Trim()
}

function Assert-PowerFirmware {
    $firmware = Read-PowerValue @('getprop', 'ro.build.display.id')
    if (@('D3_4.7.0.190', 'D3_4.7.0.191') -cnotcontains $firmware -or
        ($ExpectedFirmware -cne 'Auto' -and $firmware -cne $ExpectedFirmware) -or
        ($null -ne $script:sessionFirmware -and $firmware -cne $script:sessionFirmware)) {
        throw 'The firmware changed or is unsupported; no further render changes were sent.'
    }
    if ($null -eq $script:sessionFirmware) { $script:sessionFirmware = $firmware }
    $result.Firmware = $firmware
}

function Read-RenderState {
    $flag = Read-PowerValue @('settings', 'get', 'system', 'xr_display_4k_mode')
    $runtime = Read-PowerValue @('getprop', 'persist.yvr.last_render_type')
    # Never changed on this headset: there is no saved choice yet, and the render in use is the choice.
    if ($flag -eq 'null' -and $runtime -match '^[01]$') { $flag = if ($runtime -eq '0') { '1' } else { '0' } }
    $observed = if ($flag -eq '0') { 'Eco' } elseif ($flag -eq '1') { '4K' } else { 'Unknown' }
    $result.RenderMode = $observed
    $result.RuntimeRenderType = $runtime
    if ($flag -notmatch '^[01]$' -or $runtime -notmatch '^[01]$') {
        throw 'The render state was not recognised.'
    }
    $consistent = (($flag -eq '1' -and $runtime -eq '0') -or ($flag -eq '0' -and $runtime -eq '1'))
    return [PSCustomObject]@{ Flag = $flag; Runtime = $runtime; Consistent = $consistent }
}

function Assert-PowerSafety {
    param([string]$Phase)
    $observation = [ordered]@{ Phase = $Phase; StartedUtc = [DateTime]::UtcNow.ToString('o'); ServiceRaw = ''; CapacityRaw = ''; ServiceLevel = $null; HalCapacity = $null; GuardLevel = $null; TemperatureTenthsC = $null; SourcePresent = $false; Passed = $false; Error = '' }
    $batteryGuards.Add($observation)
    try {
        $raw = Read-PowerValue @('dumpsys', 'battery')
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
        $capacityRaw = Read-PowerValue @('service', 'call', 'batteryproperties', '1', 'i32', '4')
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

function Restore-PowerBaseline {
    # Each key is restored even if restoration of the other fails, but never on another headset, firmware or boot.
    $problems = New-Object 'System.Collections.Generic.List[string]'
    if (-not (Test-HeadsetIdentity $deviceSerial 4000)) {
        $problems.Add('The headset identity could not be confirmed; restoration writes were skipped.')
        return @($problems.ToArray())
    }
    try {
        Assert-PowerFirmware
        $bootNow = Read-PowerValue @('settings', 'get', 'global', 'boot_count') 4000
        if ($bootNow -cne [string]$baseline.BootCount) {
            $problems.Add('The headset boot count changed; restoration writes were skipped.')
            return @($problems.ToArray())
        }
    } catch {
        $problems.Add('Identity/boot check failed before restoration: ' + $_.Exception.Message)
        return @($problems.ToArray())
    }
    foreach ($key in @('xr_display_4k_mode', 'xr_etfr_screen_enabled')) {
        try {
            $value = [string]$baseline.Settings[$key]
            $arguments = if ($value -eq 'null') {
                @('-s', $deviceSerial, 'shell', 'settings', 'delete', 'system', $key)
            } else {
                @('-s', $deviceSerial, 'shell', 'settings', 'put', 'system', $key, $value)
            }
            $restore = Invoke-HeadsetAdb $arguments 5000
            if ($restore.Code -ne 0) { $problems.Add("${key}: $($restore.Output)") }
        } catch { $problems.Add("${key}: $($_.Exception.Message)") }
    }
    foreach ($key in @('xr_display_4k_mode', 'xr_etfr_screen_enabled')) {
        try {
            $check = Invoke-HeadsetAdb @('-s', $deviceSerial, 'shell', 'settings', 'get', 'system', $key) 5000
            if ($check.Code -ne 0 -or $check.Output.Trim() -ne [string]$baseline.Settings[$key]) {
                $problems.Add("${key}: the original value was not confirmed.")
            }
        } catch { $problems.Add("${key}: $($_.Exception.Message)") }
    }
    # Public settings observers restore these properties; never set properties directly.
    $settle = [System.Diagnostics.Stopwatch]::StartNew()
    $propertyChecks = @{}
    do {
        foreach ($property in $coupledProperties) {
            $remaining = [int](3000 - $settle.ElapsedMilliseconds)
            if ($remaining -le 0) { break }
            try {
                $check = Invoke-HeadsetAdb @('-s', $deviceSerial, 'shell', 'getprop', $property) ([Math]::Min(1000, $remaining))
                $propertyChecks[$property] = ($check.Code -eq 0 -and $check.Output.Trim() -eq [string]$baseline.Props[$property])
            } catch { $propertyChecks[$property] = $false }
        }
        $allRestored = $true
        foreach ($property in $coupledProperties) {
            if (-not $propertyChecks.ContainsKey($property) -or -not $propertyChecks[$property]) { $allRestored = $false }
        }
        if ($allRestored) { break }
        $remaining = [int](3000 - $settle.ElapsedMilliseconds)
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(250, $remaining)) }
    } while ($settle.ElapsedMilliseconds -lt 3000)
    foreach ($property in $coupledProperties) {
        if (-not $propertyChecks.ContainsKey($property) -or -not $propertyChecks[$property]) {
            $problems.Add("${property}: the coupled property did not return to the confirmed original value.")
        }
    }
    return @($problems.ToArray())
}

function Assert-PowerWifi {
    # The restart goes ahead over Wi-Fi only with wireless debugging on: with it off the headset could not be found again.
    if ((Read-PowerValue @('settings', 'get', 'global', 'adb_wifi_enabled')) -ne '1') {
        throw 'Wireless debugging is off in the headset, so it could not be found again after restarting. Nothing was changed. Connect the USB cable and press the "Pair Wi-Fi by USB" button, or use the "Pair by code" button.'
    }
}

try {
    Assert-PowerFirmwarePins
    if (-not (Test-Path -LiteralPath $adbPath)) { throw 'The local ADB tool is missing.' }
    . (Join-Path $toolsRoot 'HeadsetTransport.ps1')
    if ($Action -eq 'Apply') {
        $mutex = New-Object System.Threading.Mutex($false, 'Local\PFDM_MR_Screen_USB')
        try { $ownsMutex = $mutex.WaitOne(0) }
        catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true; throw 'The previous session ended unexpectedly and abandoned the mutex. Confirm the headset state before changing the render profile.' }
        if (-not $ownsMutex) {
            throw 'Close mirroring before applying a render profile.'
        }
    }
    if ($Mode -eq 'Auto') {
        $probe = Invoke-HeadsetAdb @('devices') 4000
        $Mode = if ($probe.Code -eq 0 -and $probe.Output -match ('(?m)^' + [regex]::Escape($expectedSerial) + '\s+device\s*$')) { 'USB' } else { 'WiFi' }
    }
    $connection = Resolve-HeadsetConnection -ConnectionMode $Mode -DisableUsbBootstrap -NoCacheWrite:($Action -eq 'Inspect')
    $deviceSerial = $connection.Serial
    Assert-PowerFirmware
    $state = Read-RenderState
    $result.NeedsReboot = -not $state.Consistent
    if ($Action -eq 'Inspect') {
        $result.Success = $true
        $result.Message = if ($state.Consistent) {
            'Render state confirmed. This profile changes the per-eye resolution; it does not guarantee lower power use.'
        } else {
            'The configured profile and the active render differ; a restart is needed to apply the configured profile.'
        }
    } else {
        $targetFlag = if ($RenderMode -eq 'Eco') { '0' } else { '1' }
        $targetRuntime = if ($RenderMode -eq 'Eco') { '1' } else { '0' }
        if ($state.Flag -eq $targetFlag -and $state.Runtime -eq $targetRuntime) {
            $result.Success = $true
            $result.NeedsReboot = $false
            $result.Message = 'The requested profile is already configured and active. No change or restart was needed.'
        } elseif (-not $AllowReboot) {
            $result.NeedsReboot = $true
            $result.Message = 'The change requires restarting the headset. Nothing was changed; use the explicit restart confirmation.'
        } else {
            if ($Mode -eq 'WiFi') { Assert-PowerWifi }
            Assert-PowerSafety 'BeforeMutation'
            $etfr = Read-PowerValue @('settings', 'get', 'system', 'xr_etfr_screen_enabled')
            $bootBefore = Read-PowerValue @('settings', 'get', 'global', 'boot_count')
            if ($etfr -notmatch '^(0|1|null)$' -or $bootBefore -notmatch '^\d+$') {
                throw 'The original state was not recognised. Nothing was changed.'
            }
            $propertyBaseline = [ordered]@{}
            foreach ($property in $coupledProperties) {
                $propertyBaseline[$property] = Read-PowerValue @('getprop', $property)
            }
            $baselineOverride = if ($state.Flag -eq '1') { '2' } else { '3' }
            # The headset writes these two only when the rendering changes: still empty on one where it never did.
            if ($propertyBaseline['persist.yvr.4k_mode'] -eq '') { $propertyBaseline['persist.yvr.4k_mode'] = $state.Flag }
            if ($propertyBaseline['persist.yvr.override_displayid'] -eq '') { $propertyBaseline['persist.yvr.override_displayid'] = $baselineOverride }
            if ($propertyBaseline['persist.yvr.4k_mode'] -ne $state.Flag -or
                $propertyBaseline['persist.yvr.override_displayid'] -ne $baselineOverride -or
                $propertyBaseline['persist.yvr.last_render_type'] -ne $state.Runtime -or
                $propertyBaseline['persist.yvr.etfr_enabled'] -notmatch '^[01]$') {
                throw 'The coupled properties do not match the expected original state. Nothing was changed.'
            }
            $baseline = [ordered]@{
                CreatedUtc = [DateTime]::UtcNow.ToString('o')
                Serial = $expectedSerial
                Connection = $deviceSerial
                Firmware = $sessionFirmware
                Mode = $Mode
                BootCount = $bootBefore
                RuntimeRenderType = $state.Runtime
                RequestedRenderMode = $RenderMode
                Settings = [ordered]@{ xr_display_4k_mode = $state.Flag; xr_etfr_screen_enabled = $etfr }
                Props = $propertyBaseline
                BatteryGuardBeforeMutation = $batteryGuards[0]
            }
            $backupFolder = Join-Path $projectRoot '.backups'
            [void][System.IO.Directory]::CreateDirectory($backupFolder)
            $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
            $backupPath = Join-Path $backupFolder ("headset-render-$stamp-$([Guid]::NewGuid().ToString('N').Substring(0, 8)).json")
            [System.IO.File]::WriteAllText($backupPath, ($baseline | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
            $result.BackupPath = $backupPath
            if ($state.Flag -ne $targetFlag) {
                $mutationStarted = $true
                $write = Invoke-HeadsetAdb @('-s', $deviceSerial, 'shell', 'settings', 'put', 'system', 'xr_display_4k_mode', $targetFlag) 5000
                if ($write.Code -ne 0) { throw $write.Output }
            }
            $confirmed = Read-PowerValue @('settings', 'get', 'system', 'xr_display_4k_mode')
            if ($confirmed -ne $targetFlag) { throw 'The headset did not confirm the configured profile; no restart was requested.' }
            $expectedOverride = if ($targetFlag -eq '1') { '2' } else { '3' }
            $observerClock = [System.Diagnostics.Stopwatch]::StartNew()
            $observerConfirmed = $false
            do {
                $remaining = [int](3000 - $observerClock.ElapsedMilliseconds)
                if ($remaining -le 0) { break }
                $modeProperty = Read-PowerValue @('getprop', 'persist.yvr.4k_mode') ([Math]::Min(1000, $remaining))
                $remaining = [int](3000 - $observerClock.ElapsedMilliseconds)
                if ($remaining -le 0) { break }
                $overrideProperty = Read-PowerValue @('getprop', 'persist.yvr.override_displayid') ([Math]::Min(1000, $remaining))
                if ($modeProperty -eq $targetFlag -and $overrideProperty -eq $expectedOverride) {
                    $observerConfirmed = $true
                    break
                }
                $remaining = [int](3000 - $observerClock.ElapsedMilliseconds)
                if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(250, $remaining)) }
            } while ($observerClock.ElapsedMilliseconds -lt 3000)
            if (-not $observerConfirmed) { throw 'The system observer did not confirm the 4K and displayid properties; no restart was requested.' }
            Assert-PowerSafety 'BeforeReboot'
            $result.NeedsReboot = $true
            # From this point the reboot may already be in progress even if ADB times out.
            # Never try settings rollback or issue a second reboot after this boundary.
            $rebootRequested = $true
            $result.RebootRequested = $true
            $reconnectClock = [System.Diagnostics.Stopwatch]::StartNew()
            $rebootReply = Invoke-HeadsetAdb @('-s', $deviceSerial, 'reboot') 12000
            $lastReconnectError = if ($rebootReply.Code -ne 0) { $rebootReply.Output } else { '' }
            while ($reconnectClock.ElapsedMilliseconds -lt $reconnectBudgetMs) {
                try {
                    $remainingMs = [int]($reconnectBudgetMs - $reconnectClock.ElapsedMilliseconds)
                    if ($remainingMs -lt 2000) { break }
                    if ($Mode -eq 'USB') {
                        if (-not (Test-HeadsetIdentity $expectedSerial (Get-PowerTimeout 3000))) {
                            throw 'The headset has not come back over USB yet.'
                        }
                        $connection = [PSCustomObject]@{ Serial = $expectedSerial; Kind = 'USB' }
                    } elseif ($remainingMs -ge 4500) {
                        $batchSeconds = [int][Math]::Min(42, [Math]::Max(1, [Math]::Floor($remainingMs / 1000)))
                        $connection = Resolve-HeadsetConnection -ConnectionMode $Mode -WifiWaitSeconds $batchSeconds -DisableUsbBootstrap
                    } else {
                        # Reserve the final short budget for a pinned transport already found.
                        if (-not (Test-HeadsetIdentity $deviceSerial (Get-PowerTimeout 1500))) {
                            throw 'The headset has not come back over Wi-Fi yet.'
                        }
                        $connection = [PSCustomObject]@{ Serial = $deviceSerial; Kind = 'Wi-Fi' }
                    }
                    $deviceSerial = $connection.Serial
                    Assert-PowerFirmware
                    $bootComplete = Read-PowerValue @('getprop', 'sys.boot_completed')
                    $bootAfter = Read-PowerValue @('settings', 'get', 'global', 'boot_count')
                    if ($bootAfter -match '^\d+$' -and [long]$bootAfter -gt [long]$bootBefore) {
                        $result.Rebooted = $true
                    }
                    if ($bootComplete -eq '1' -and $result.Rebooted) {
                        $result.Reconnected = $true
                        $after = Read-RenderState
                        if ($after.Flag -eq $targetFlag -and $after.Runtime -eq $targetRuntime) {
                            $result.Success = $true
                            $result.NeedsReboot = $false
                            $result.Message = 'Configured profile and active render confirmed after the restart. The resolution changes quality; it does not guarantee lower power use.'
                            break
                        }
                        $lastReconnectError = 'The headset came back, but the configured profile and active render do not match the request yet.'
                    }
                } catch { $lastReconnectError = $_.Exception.Message }
                $remainingMs = [int]($reconnectBudgetMs - $reconnectClock.ElapsedMilliseconds)
                if ($remainingMs -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(1500, $remainingMs)) }
            }
            if (-not $result.Success) {
                $wayBack = if ($Mode -eq 'WiFi' -and -not $result.Reconnected) { ' If the headset is on and is not found over Wi-Fi, connect the USB cable and press the "Pair Wi-Fi by USB" button, or use the "Pair by code" button.' } else { '' }
                throw "Could not confirm the profile within 160 seconds of the restart request. $lastReconnectError$wayBack"
            }
        }
    }
} catch {
    $result.Success = $false
    $failure = $_.Exception.Message
    if ($mutationStarted -and -not $rebootRequested -and $null -ne $baseline) {
        $restoreProblems = @(Restore-PowerBaseline)
        if ($restoreProblems.Count -eq 0) {
            $failure += ' The original 4K and ETFR values and the four coupled properties were restored and verified.'
            try { $null = Read-RenderState } catch { }
        } else {
            $failure += ' The restoration needs checking: ' + ($restoreProblems -join ' ')
        }
    }
    if ($rebootRequested) {
        $failure += ' The backup was kept. No further restart was requested and no automatic restoration was applied after the restart request.'
    }
    if ($result.BackupPath) { $failure += ' Backup: ' + $result.BackupPath }
    $result.Message = $failure
} finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}

$result | ConvertTo-Json -Compress -Depth 6
if (-not $result.Success) { exit 1 }
