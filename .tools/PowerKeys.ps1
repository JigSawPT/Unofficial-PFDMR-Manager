# One line per wake or sleep key in HeadsetLauncher\state\headset-power-keys.jsonl, as StandaloneControl\power_keys.py
# writes it (same fields, same cap). Called after the key was sent; it never throws and never waits on a lock, so the
# journal can never hold back a key. PFDM_STATE_DIR moves the file, as in Python.
function Write-PfdmPowerKey {
    param([string]$Root, [string]$Key, [string]$Origin, [string]$Reason, [string]$Result,
          [string]$Serial, [string]$Boot, [string]$SentUtc, [double]$Seconds)
    try {
        # [IO.Path] rather than Join-Path: no PowerShell provider error for a missing drive.
        $folder = if ($env:PFDM_STATE_DIR) { $env:PFDM_STATE_DIR } else { [IO.Path]::Combine($Root, 'HeadsetLauncher', 'state') }
        $path = [IO.Path]::Combine($folder, 'headset-power-keys.jsonl')
        [void][IO.Directory]::CreateDirectory($folder)
        try {
            if ((Test-Path -LiteralPath $path) -and (Get-Item -LiteralPath $path).Length -ge 262144) {
                Move-Item -LiteralPath $path -Destination ($path + '.1') -Force
            }
        } catch { }
        $row = [ordered]@{
            utc = if ($SentUtc) { $SentUtc } else { [DateTimeOffset]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffzzz') }
            key = $Key; origin = $Origin; reason = $Reason
            serial = if ($Serial) { $Serial } else { $null }
            boot = if ($Boot) { $Boot } else { $null }
            result = $Result; seconds = [Math]::Round($Seconds, 3); pid = $PID
        }
        [IO.File]::AppendAllText($path, (($row | ConvertTo-Json -Compress) + "`n"), (New-Object Text.UTF8Encoding($false)))
    } catch { }
}
