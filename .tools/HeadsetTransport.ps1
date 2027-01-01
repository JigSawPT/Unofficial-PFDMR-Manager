function Start-HeadsetAdbServer {
    # The first adb command on a PC starts adb's background server, and that server keeps the output pipe of the
    # command that started it. Whoever reads this script's output would then wait for as long as the server lives.
    # So the server is started apart, through the shell, where it is handed no pipe.
    $listening = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -eq 5037 }
    if ($listening) { return }
    try {
        $server = Start-Process -FilePath $adbPath -ArgumentList 'start-server' -WindowStyle Hidden -PassThru
        [void]$server.WaitForExit(10000)
    } catch { }
}

function Invoke-HeadsetAdb {
    param([string[]]$AdbArguments, [int]$TimeoutMs = 10000)
    Start-HeadsetAdbServer
    $nativeArguments = foreach ($argument in $AdbArguments) {
        if ($argument -ne '' -and $argument -notmatch '[\s"]') { $argument }
        else {
            $escaped = [regex]::Replace($argument, '(\\*)"', '$1$1\"')
            $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
            '"' + $escaped + '"'
        }
    }
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $adbPath
    $startInfo.Arguments = $nativeArguments -join ' '
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $nativeProcess = New-Object System.Diagnostics.Process
    $nativeProcess.StartInfo = $startInfo
    try {
        if (-not $nativeProcess.Start()) { throw 'ADB could not be started.' }
        $stdoutTask = $nativeProcess.StandardOutput.ReadToEndAsync()
        $stderrTask = $nativeProcess.StandardError.ReadToEndAsync()
        if (-not $nativeProcess.WaitForExit($TimeoutMs)) {
            try { $nativeProcess.Kill() } catch { }  # it may have ended by itself in this moment
            $nativeProcess.WaitForExit()
            return [PSCustomObject]@{ Code = 124; Output = 'The connection to the headset timed out.' }
        }
        $nativeProcess.WaitForExit()
        [PSCustomObject]@{
            Code = $nativeProcess.ExitCode
            Output = (($stdoutTask.Result + "`n" + $stderrTask.Result).Trim())
        }
    }
    finally { $nativeProcess.Dispose() }
}

function Test-HeadsetIdentity {
    param([string]$Connection, [int]$TimeoutMs = 4000, [System.Collections.Generic.List[string]]$Failures)
    if ($TimeoutMs -lt 1 -or [string]::IsNullOrWhiteSpace($expectedSerial)) { return $false }
    $identity = Invoke-HeadsetAdb @('-s', $Connection, 'shell', 'getprop', 'ro.serialno') $TimeoutMs
    if ($identity.Code -ne 0 -and $null -ne $Failures) { $Failures.Add($identity.Output) }
    return ($identity.Code -eq 0 -and $identity.Output.Trim() -eq $expectedSerial)
}

function Save-HeadsetWifiEndpoint {
    param([string]$Endpoint)
    # Only a changed endpoint is written: rewriting UpdatedUtc on every connect made read-only checks write the cache.
    try {
        $saved = Get-Content -LiteralPath $wifiConfigPath -Raw -ErrorAction Stop | ConvertFrom-Json
        if ($saved.Serial -eq $expectedSerial -and $saved.Endpoint -eq $Endpoint) { return }
    } catch { }
    $configuration = [PSCustomObject]@{
        Serial = $expectedSerial
        Endpoint = $Endpoint
        UpdatedUtc = [DateTime]::UtcNow.ToString('o')
    }
    $temporaryConfig = $wifiConfigPath + '.tmp'
    $configuration | ConvertTo-Json | Set-Content -LiteralPath $temporaryConfig -Encoding UTF8
    Move-Item -LiteralPath $temporaryConfig -Destination $wifiConfigPath -Force
}

function Connect-HeadsetWifiEndpoint {
    param([string]$Endpoint, [int]$TimeoutMs = 10000, [System.Collections.Generic.List[string]]$Failures, [switch]$NoCacheWrite)
    if ([string]::IsNullOrWhiteSpace($expectedSerial)) { return $false }
    if ($Endpoint -notmatch '^(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})$') { return $false }
    $endpointAddress = $null
    if (-not [System.Net.IPAddress]::TryParse($Matches[1], [ref]$endpointAddress)) { return $false }
    if ([int]$Matches[2] -lt 1 -or [int]$Matches[2] -gt 65535) { return $false }
    if ($TimeoutMs -lt 1) { return $false }
    $connectionTimer = [System.Diagnostics.Stopwatch]::StartNew()
    $connected = Invoke-HeadsetAdb @('connect', $Endpoint) ([Math]::Min(6000, $TimeoutMs))
    if ($null -ne $Failures) { $Failures.Add($connected.Output) }
    if ($connected.Code -ne 0) {
        return $false
    }
    $identityBudget = [int][Math]::Min(4000, $TimeoutMs - $connectionTimer.ElapsedMilliseconds)
    if (-not (Test-HeadsetIdentity $Endpoint $identityBudget $Failures)) {
        $null = Invoke-HeadsetAdb @('disconnect', $Endpoint) 2000
        return $false
    }
    if (-not $NoCacheWrite) { Save-HeadsetWifiEndpoint $Endpoint }
    return $true
}

function Get-AdbPortOwner {
    # The program that listens on adb's port (its path), or nothing. Another tool's older adb can be the one that answers.
    try {
        $listener = Get-NetTCPConnection -LocalPort 5037 -State Listen -ErrorAction Stop | Select-Object -First 1
        (Get-Process -Id $listener.OwningProcess -ErrorAction Stop).Path
    } catch { }
}

function Get-HeadsetCableProblem {
    # What to do when the cable is in but adb cannot use it; nothing when that is not the case.
    param([string]$DevicesOutput)
    if ($DevicesOutput -notmatch ('(?m)^' + [regex]::Escape($expectedSerial) + '\s+(?<State>unauthorized|offline)\s*$')) { return }
    if ($Matches['State'] -eq 'unauthorized') {
        'The headset is on the USB cable, but this PC is not allowed yet. In the headset, accept "Allow USB debugging" (always allow this PC), then try again.'
    } else {
        'The headset is on the USB cable but does not answer over it. Unplug the cable, plug it in again and try again.'
    }
}

function Get-HeadsetMdnsEndpoints {
    param([string]$ServicesOutput)
    if ([string]::IsNullOrWhiteSpace($expectedSerial)) { return }
    $instancePattern = '^(?:adb-)?' + [regex]::Escape($expectedSerial) + '(?:[-._].*)?$'
    foreach ($line in ($ServicesOutput -split "`r?`n")) {
        if ($line -notmatch '^\s*(?<Instance>\S.*?)\s+(?<Service>_adb(?:-tls-connect)?\._tcp)\.?\s+(?<Endpoint>\d{1,3}(?:\.\d{1,3}){3}:\d{1,5})\s*$') { continue }
        $instance = $Matches['Instance']
        $endpoint = $Matches['Endpoint']
        $service = $Matches['Service']
        if ($instance -notmatch $instancePattern) { continue }
        [PSCustomObject]@{ Endpoint = $endpoint; Service = $service }
    }
}

function Resolve-HeadsetConnection {
    param(
        [ValidateSet('USB', 'WiFi')][string]$ConnectionMode,
        [ValidateRange(1, 45)][int]$WifiWaitSeconds = 42,
        # No longer does anything: the plain-TCP USB bootstrap (adb tcpip 5555) was removed. Kept so callers that pass it still work.
        [switch]$DisableUsbBootstrap,
        [switch]$NoCacheWrite,
        [string]$PreferredEndpoint
    )
    if ([string]::IsNullOrWhiteSpace($expectedSerial)) {
        throw 'Expected headset serial number is missing.'
    }
    $wifiTimer = [System.Diagnostics.Stopwatch]::StartNew()
    $wifiBudgetMs = $WifiWaitSeconds * 1000
    $devices = Invoke-HeadsetAdb @('devices') 4000
    if ($devices.Code -ne 0 -and $ConnectionMode -eq 'USB') { throw $devices.Output }
    $serialPattern = [regex]::Escape($expectedSerial)
    $usbAvailable = $devices.Output -match "(?m)^$serialPattern\s+device\s*$"
    if ($ConnectionMode -eq 'USB') {
        if (-not $usbAvailable -or -not (Test-HeadsetIdentity $expectedSerial)) {
            $cable = Get-HeadsetCableProblem $devices.Output
            if ($cable) { throw $cable }
            throw 'Connect the headset to this PC with a USB data cable, or choose Wi-Fi in Unofficial PFDMR Manager if it is on the charger.'
        }
        return [PSCustomObject]@{ Serial = $expectedSerial; Kind = 'USB' }
    }

    $cachedEndpoint = $null
    if (Test-Path -LiteralPath $wifiConfigPath) {
        # A file cut short or emptied by a power cut is no saved address: the next connection writes it again.
        $saved = Get-Content -LiteralPath $wifiConfigPath -Raw
        $configuration = $null
        if ($saved) { try { $configuration = $saved | ConvertFrom-Json } catch [ArgumentException], [InvalidOperationException] { } }
        if ($configuration -and $configuration.Serial) {
            if ($configuration.Serial -ne $expectedSerial) { throw 'The saved Wi-Fi configuration belongs to another headset.' }
            if ($configuration.Endpoint) { $cachedEndpoint = [string]$configuration.Endpoint }
        }
    }
    $lastAttempts = @{}
    $failures = New-Object 'System.Collections.Generic.List[string]'
    $pass = 0
    $announced = $false
    $tlsTransportPattern = '^adb-' + $serialPattern + '[-.].*\._adb-tls-connect\._tcp\.?$'
    while ($wifiTimer.ElapsedMilliseconds -lt $wifiBudgetMs) {
        $remaining = [int]($wifiBudgetMs - $wifiTimer.ElapsedMilliseconds)
        if ($pass -gt 0) {
            $devices = Invoke-HeadsetAdb @('devices') ([Math]::Min(3000, $remaining))
        }
        $usbAvailable = $devices.Output -match "(?m)^$serialPattern\s+device\s*$"
        $remaining = [int]($wifiBudgetMs - $wifiTimer.ElapsedMilliseconds)
        if ($remaining -lt 1) { break }
        $discovery = Invoke-HeadsetAdb @('mdns', 'services') ([Math]::Min(2500, $remaining))
        $endpoints = New-Object 'System.Collections.Generic.List[string]'
        if ($discovery.Code -eq 0) {
            # Fresh TLS advertisements take priority over the cached port, which changes after boot.
            $records = @(Get-HeadsetMdnsEndpoints $discovery.Output)
            if ($discovery.Output -match '_adb') { $announced = $true }
            foreach ($record in ($records | Sort-Object @{ Expression = { if ($_.Service -eq '_adb-tls-connect._tcp') { 0 } else { 1 } } })) {
                if (-not $endpoints.Contains($record.Endpoint)) { $endpoints.Add($record.Endpoint) }
            }
        }
        if ($PreferredEndpoint -and -not $endpoints.Contains($PreferredEndpoint)) { $endpoints.Add($PreferredEndpoint) }
        if ($cachedEndpoint -and -not $endpoints.Contains($cachedEndpoint)) { $endpoints.Add($cachedEndpoint) }
        $tlsTransports = New-Object 'System.Collections.Generic.List[string]'
        foreach ($line in ($devices.Output -split "`r?`n")) {
            if ($line -notmatch '^\s*(?<Transport>\S.*?)\s+device\s*$') { continue }
            $transport = $Matches['Transport']
            if ($transport -match '^\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}$') {
                # Somebody else's connection until its serial says otherwise (a phone, another headset, an emulator):
                # it is only read below, never connected or disconnected.
                if (-not $endpoints.Contains($transport)) { $tlsTransports.Add($transport) }
            }
            elseif ($transport -match $tlsTransportPattern) { $tlsTransports.Add($transport) }
        }
        $attemptsThisPass = 0
        foreach ($endpoint in $endpoints) {
            $remaining = [int]($wifiBudgetMs - $wifiTimer.ElapsedMilliseconds)
            if ($remaining -lt 1 -or $attemptsThisPass -ge 2) { break }
            if ($lastAttempts.ContainsKey($endpoint) -and ($wifiTimer.ElapsedMilliseconds - $lastAttempts[$endpoint]) -lt 8000) { continue }
            $lastAttempts[$endpoint] = $wifiTimer.ElapsedMilliseconds
            $attemptsThisPass++
            if (Connect-HeadsetWifiEndpoint $endpoint ([Math]::Min(7000, $remaining)) $failures -NoCacheWrite:$NoCacheWrite) {
                return [PSCustomObject]@{ Serial = $endpoint; Kind = 'Wi-Fi' }
            }
        }
        # ADB may already be connected to the headset, under its mDNS name or an address that nothing announced.
        # Prefer a discovered IP above, but still verify the exact serial before using one of these.
        foreach ($transport in $tlsTransports) {
            $remaining = [int]($wifiBudgetMs - $wifiTimer.ElapsedMilliseconds)
            if ($remaining -lt 1) { break }
            if (Test-HeadsetIdentity $transport ([Math]::Min(2500, $remaining))) {
                if (-not $NoCacheWrite -and $transport -match '^[\d.]+:\d+$') { Save-HeadsetWifiEndpoint $transport }
                return [PSCustomObject]@{ Serial = $transport; Kind = 'Wi-Fi' }
            }
        }
        $remaining = [int]($wifiBudgetMs - $wifiTimer.ElapsedMilliseconds)
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(1000, $remaining)) }
        $pass++
    }
    $cable = Get-HeadsetCableProblem $devices.Output
    if ($cable) { throw $cable }
    if ($devices.Code -ne 0 -and $devices.Code -ne 124) {
        throw ("The program that talks to the headset (adb) did not start on this PC, so the Manager cannot look for the headset. Restart the PC and try again. It said: " + $devices.Output)
    }
    $said = ($failures -join ' ')
    # Nothing answered at all (for example with the headset switched off): say that first, in plain words. A
    # refusal, an authorisation failure or an offline device are answers; a timeout or an unreachable host is not.
    if ($said -notmatch '(?i)refused|10061|unauthorized|authentication|authenticate|certificate|certificado|offline|already connected') {
        $other = if (-not $announced) { Get-AdbPortOwner }
        $hint = if ($other -and $other -ne $adbPath) {
            ' If the headset is on: another program''s adb is running on this PC (' + $other + ') and may not see it. Close that program, end adb.exe in Task Manager and try again.'
        }
        throw ('The headset is not answering. Switch it on, or wake it, and check that it is on the same Wi-Fi as this PC, then try again. After hours asleep the headset switches itself off unless changed in Headset settings. If the headset uses a network cable, unplug it: with the cable in, it turns Wi-Fi debugging off and the Manager cannot reach it. If it still does not connect, plug in the USB cable and press the "Pair Wi-Fi by USB" button, or use the "Pair by code" button.' + $hint)
    }
    $detail = if ($said -match '(?i)unauthorized|authentication|authenticate|certificate|certificado') {
        'The headset refused wireless debugging authorisation. '
    } else {
        'The headset is on the network, but the Manager could not connect to it. '
    }
    throw ($detail + 'Put it on and accept the question from this PC, if there is one. If the headset uses a network cable, unplug it: with the cable in, it turns Wi-Fi debugging off and the Manager cannot reach it. If it still does not connect, connect a USB data cable once and press the "Pair Wi-Fi by USB" button, or use the "Pair by code" button.')
}
