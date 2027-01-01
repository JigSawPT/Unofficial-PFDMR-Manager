# Configuration only: importing and reading this file never starts ADB.
function Get-PFDMInstallationConfig {
    param([Parameter(Mandatory=$true)][string]$Root)
    $path = Join-Path $Root 'local/config.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw 'Headset setup is missing: no headset is set up on this PC yet. Press the "Setup guide" button in the Manager window to connect one.'
    }
    try { $values = Get-Content -Raw -LiteralPath $path -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop }
    catch { throw 'Cannot read local/config.json. Correct the installation configuration.' }
    if ($values -isnot [pscustomobject] -or $null -eq $values.SchemaVersion -or
        ($values.SchemaVersion -isnot [int] -and $values.SchemaVersion -isnot [long]) -or $values.SchemaVersion -ne 1) {
        throw 'local/config.json requires SchemaVersion 1.'
    }
    if ($values.HeadsetSerial -isnot [string] -or $values.HeadsetSerial -cnotmatch '\A[A-Za-z0-9._-]{1,80}\z') {
        throw 'HeadsetSerial must be the authorized headset serial, without spaces or an endpoint.'
    }
    return $values
}
