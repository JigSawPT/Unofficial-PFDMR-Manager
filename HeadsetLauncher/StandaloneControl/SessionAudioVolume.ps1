# One explicit MTA operation on an exact process/session. No startup action on import.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    Add-Type -LiteralPath (Join-Path $PSScriptRoot 'ProcessSessionVolume.cs')
    if ($request.action -eq 'read') {
        $rows = [Pfdm.AudioComparison.ProcessSessionVolume]::Read([int]$request.process_id, $request.endpoint_id)
    } elseif ($request.action -eq 'set') {
        $expected = New-Object Pfdm.AudioComparison.SessionState
        $expected.ProcessId = [int]$request.expected.ProcessId
        $expected.EndpointId = [string]$request.expected.EndpointId
        $expected.InstanceId = [string]$request.expected.InstanceId
        $volume = if ($null -eq $request.volume) { $null } else { [single]$request.volume }
        $mute = if ($null -eq $request.mute) { $null } else { [bool]$request.mute }
        $rows = [Pfdm.AudioComparison.ProcessSessionVolume]::Set($expected, $volume, $mute)
    } else {
        throw 'Unknown session audio operation.'
    }
    [ordered]@{ success = $true; sessions = @($rows) } | ConvertTo-Json -Depth 5 -Compress
} catch {
    [ordered]@{ success = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
    exit 1
}
