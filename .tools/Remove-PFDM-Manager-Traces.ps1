<#
.SYNOPSIS
    Removes what Unofficial PFDMR Manager added to this PC, for when the Manager's folder is already deleted.
.DESCRIPTION
    Needs nothing from the Manager's folder: each item is found by its fixed name.
      - the firewall rule PFDM-SteamLinkVR-UDP10400 (Steam Link)
      - the Windows Firewall rules Windows made for the Manager's adb.exe (it asks the first time adb starts) whose
        program, .tools\android\platform-tools\adb.exe or .tools\scrcpy-win64-v...\adb.exe, no longer exists
      - the startup shortcut "Unofficial PFDMR Manager.lnk"
      - only with -RemoveDriver: the USB driver package yvr_winusb.inf from Play For Dream Inc. (pnputil, without /force);
        it stays otherwise, because other Android tools may use it
      - SteamVR add-on entries named pfdm_hidmaestro in %LOCALAPPDATA%\openvr\openvrpaths.vrpath (only with SteamVR closed)
      - Steam Link's hand tracking setting recorded in %LOCALAPPDATA%\PFDM Manager\pcvr-controllers-pending.json (the virtual
        controllers): put back only while it still holds the false the Manager wrote, and only with SteamVR closed
      - SteamVR's Steam Link stream settings recorded in %LOCALAPPDATA%\PFDM Manager\steamvr-picture.json (Sharper
        picture through Steam Link): each one goes back only while it still holds the value the Manager wrote, and
        only with SteamVR closed; then the note is deleted
      - SteamVR's "On disconnect, exit SteamVR after" recorded in %LOCALAPPDATA%\PFDM Manager\steamvr-keep-open.json
        back as it was, only while it still holds the Never the Manager wrote, and only with SteamVR closed
      - the OpenXR setting recorded in %LOCALAPPDATA%\PFDM Manager\pc-changes.json: put back only while it is still
        the value the Manager wrote, then the record is deleted
    Windows asks once for administrator permission, and only when the firewall rule, the OpenXR setting or the USB
    driver needs it. Running it again on a PC with nothing left changes nothing.
    With the Manager's folder still there, use the Manager instead: Manager > Remove everything the Manager added to
    this PC.
.PARAMETER List
    Only show what is there. Nothing is changed.
.PARAMETER RemoveDriver
    Also remove the USB driver. Without it the driver stays (other Android tools that use it may need it).
.PARAMETER AcceptOpenXrPath
    Put the OpenXR runtime from before back although its file is not in Program Files or a Steam library (otherwise the path
    is shown and nothing is written until you confirm with this switch).
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File Remove-PFDM-Manager-Traces.ps1 -List
#>
param([switch]$List, [switch]$RemoveDriver, [switch]$AcceptOpenXrPath)

$RuleName = 'PFDM-SteamLinkVR-UDP10400'
$RuleNames = @('PFDM-SteamLinkVR-UDP10400', 'PFDM-SteamLinkVR-IPv6Disc-In', 'PFDM-SteamLinkVR-IPv6Disc-Out')
$ShortcutName = 'Unofficial PFDMR Manager.lnk'
$DriverInf = 'yvr_winusb.inf'
$DriverProvider = 'Play For Dream Inc.'
$AddOn = 'pfdm_hidmaestro'
$OpenXrKey = 'SOFTWARE\Khronos\OpenXR\1'
# The Manager's own copies of adb, as the folder held them; a rule is removed only once that file is gone.
$AdbProgram = '\\\.tools\\(android\\platform-tools|scrcpy-win64-v[0-9.]+)\\adb\.exe$'
# Windows always has application filters of its own: none at all means the firewall could not be read (Windows Sandbox).
$OrphanFilter = '$all = @(Get-NetFirewallApplicationFilter -ErrorAction Stop); if (-not $all.Count) { throw ''The firewall rules could not be read.'' }; $all | Where-Object { $_.Program -match ' + "'" + $AdbProgram + "'" + ' -and -not (Test-Path -LiteralPath $_.Program) }'

# Every read and change of this PC goes through here, so that a test can give fakes for each.
$script:Pc = @{
    Startup = { [Environment]::GetFolderPath('Startup') }
    LocalAppData = { [Environment]::GetFolderPath('LocalApplicationData') }
    # $true or $false; $null when the firewall cannot be read (in Windows Sandbox, and on a PC whose WMI is
    # broken, Get-NetFirewallRule fails, and this script used to print the error and then say "not found").
    FirewallRule = {
        $e = $null
        $found = @(Get-NetFirewallRule -Name $RuleNames -ErrorAction SilentlyContinue -ErrorVariable e)
        if (@($e | Where-Object { $_.CategoryInfo.Category -ne 'ObjectNotFound' }).Count) { $null } else { [bool]$found.Count }
    }
    # How many such rules for adb (Windows makes them, allow or block, when it first asks about the Manager's
    # adb); $null when the firewall cannot be read.
    ProgramRules = { try { @(Invoke-Expression $OrphanFilter -ErrorAction Stop).Count } catch { $null } }
    DriverList = { & (Join-Path $env:SystemRoot 'System32\pnputil.exe') /enum-drivers }
    OpenXr = {
        $root = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64')
        $key = $root.OpenSubKey($OpenXrKey)
        if ($key) { $value = $key.GetValue('ActiveRuntime'); $key.Close(); [string]$value } else { '' }
    }
    SteamVrOpen = { [bool](Get-Process -Name vrserver, vrmonitor, vrcompositor -ErrorAction SilentlyContinue) }
    OpenXrRoots = { Get-OpenXrRoots }
    Elevate = {
        param([string]$Script)
        $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Script))
        try {
            $p = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList '-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded
            $p.ExitCode
        } catch { 'declined' }
    }
}

# PowerShell closes a single-quoted string at ' and also at the typographic quotes U+2018, U+2019, U+201A and U+201B (a quote
# character followed by another one stays inside it), so every one of them is doubled.
function Quote([string]$Text) { "'" + [regex]::Replace($Text, '[''\u2018\u2019\u201A\u201B]', '$0$0') + "'" }

# The value recorded from before is a drive-letter path to a .json file, as an OpenXR runtime always is. The record is a
# file of this account, so anything else is not written into HKLM.
function Test-RuntimePath([string]$Path) { $Path.Trim() -match '^[A-Za-z]:\\[^<>"|?*\x00-\x1f]+\.json$' }

function Get-DriverPackages {
    # One block per package, separated by an empty line; only values are compared (Windows translates the labels).
    $found = @(); $block = @()
    foreach ($line in @(& $script:Pc.DriverList) + '') {
        if ([string]::IsNullOrWhiteSpace($line)) {
            $values = @($block | Where-Object { $_ -match ':' } | ForEach-Object { ($_ -split ':', 2)[1].Trim() })
            $oem = @($values | Where-Object { $_ -match '^oem[0-9]+\.inf$' })
            if ($oem.Count -and ($values -contains $DriverInf) -and ($values -contains $DriverProvider)) { $found += $oem[0] }
            $block = @()
        } else { $block += $line }
    }
    , $found
}

function Get-AddOnEntries([string]$PathsFile) {
    if (-not (Test-Path -LiteralPath $PathsFile)) { return , @() }
    try { $data = Get-Content -LiteralPath $PathsFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return , @() }
    , @(@($data.external_drivers) | Where-Object { $_ -and (Split-Path -Leaf ([string]$_).TrimEnd('\', '/')) -ieq $AddOn })
}

# The value still the one the Manager wrote: SteamVR may write a number back as int or float, with fewer digits; a
# switch stays a switch (stream_picture.same does the same).
function Test-Same($Now, $Written) {
    if ($Written -is [bool] -or $Now -is [bool]) { return ($Now -is [bool]) -and ($Written -is [bool]) -and ($Now -eq $Written) }
    $isNumber = { param($v) $v -is [int] -or $v -is [long] -or $v -is [double] -or $v -is [single] -or $v -is [decimal] }
    if ((& $isNumber $Now) -and (& $isNumber $Written)) { return [Math]::Abs([double]$Now - [double]$Written) -lt 0.0001 }
    $Now -eq $Written
}

function Restore-StreamPicture([string]$NoteFile) {
    $note = Get-Content -LiteralPath $NoteFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($note -isnot [pscustomobject]) { throw 'The note is not a table.' }
    $file = [string]$note.settings
    if ($file -and (Test-Path -LiteralPath $file)) {
        $data = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        $changed = $false
        $left = @()
        foreach ($item in @($note.keys)) {
            $name = [string]$item.section
            $section = $data.PSObject.Properties[$name]
            $value = if ($section -and ($section.Value -is [pscustomobject])) { $section.Value.PSObject.Properties[[string]$item.key] } else { $null }
            # Gone, and not there before: nothing to put back and nothing to say.
            if (-not $value -and -not $item.existed) { continue }
            if (-not $value -or -not (Test-Same $value.Value $item.written)) { $left += ($name + '.' + [string]$item.key); continue }
            if ($item.existed) { $value.Value = $item.previous } else { $section.Value.PSObject.Properties.Remove([string]$item.key) }
            if (-not @($section.Value.PSObject.Properties).Count -and -not (@($note.sections_before) -contains $name)) { $data.PSObject.Properties.Remove($name) }
            $changed = $true
        }
        if ($changed) { [IO.File]::WriteAllText($file, ($data | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false))) }
        if ($left.Count) { 'Sharper Steam Link picture: these settings were changed while SteamVR ran, so they were left as they are: ' + ($left -join ', ') }
    }
    Remove-Item -LiteralPath $NoteFile -Force
}

# SteamVR's "On disconnect, exit SteamVR after" back as it was (steamvr_keep_open.py). Byte for byte from the
# copy beside the note when the file is still the one the Manager wrote; otherwise only driver_vrlink.wirelessShutdownTimeout, and only
# while it still holds the 0 the Manager wrote.
function Restore-KeepOpen([string]$NoteFile) {
    $note = Get-Content -LiteralPath $NoteFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($note -isnot [pscustomobject]) { throw 'The note is not a table.' }
    $file = [string]$note.settings
    $backup = Join-Path (Split-Path -Parent $NoteFile) 'steamvr-keep-open.before'
    if ($file -and (Test-Path -LiteralPath $file)) {
        $now = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        $copy = if (Test-Path -LiteralPath $backup) { (Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash.ToLowerInvariant() } else { $null }
        if ($copy -and $note.after_sha256 -and $now -eq [string]$note.after_sha256 -and $copy -eq [string]$note.before_sha256) {
            Copy-Item -LiteralPath $backup -Destination $file -Force
        } else {
            $data = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
            $section = $data.PSObject.Properties['driver_vrlink']
            $value = if ($section -and ($section.Value -is [pscustomobject])) { $section.Value.PSObject.Properties['wirelessShutdownTimeout'] } else { $null }
            if ($value -and ($value.Value -isnot [bool]) -and (Test-Same $value.Value 0)) {
                if ($note.existed) { $value.Value = $note.previous } else { $section.Value.PSObject.Properties.Remove('wirelessShutdownTimeout') }
                if (-not @($section.Value.PSObject.Properties).Count -and -not $note.section_existed) { $data.PSObject.Properties.Remove('driver_vrlink') }
                [IO.File]::WriteAllText($file, ($data | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false)))
            } elseif ($value) {
                'SteamVR kept open when Steam Link leaves: you changed it in SteamVR since, so it was left as it is'
            }
        }
    }
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $NoteFile -Force
}

# The folder of the notes goes when nothing else is in it.
function Remove-EmptyFolder([string]$Folder) {
    if (-not (Get-ChildItem -LiteralPath $Folder -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $Folder -Force -ErrorAction SilentlyContinue }
}

# Steam Link's hand tracking setting (the virtual controllers switch it off): back to what it was while the file still holds the
# false the Manager wrote (the note is beside the other notes, outside the Manager's folder).
function Restore-HandTracking([string]$NoteFile) {
    $note = Get-Content -LiteralPath $NoteFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($note -isnot [pscustomobject]) { throw 'The note is not a table.' }
    $file = [string]$note.settings
    if ($note.setting_changed -and $file -and (Test-Path -LiteralPath $file)) {
        $data = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        $section = $data.PSObject.Properties['driver_vrlink']
        $value = if ($section -and ($section.Value -is [pscustomobject])) { $section.Value.PSObject.Properties['enableHandTracking'] } else { $null }
        if ($value -and ($value.Value -is [bool]) -and -not $value.Value) {
            if ($null -ne $note.hand_tracking_before) { $value.Value = $note.hand_tracking_before } else { $section.Value.PSObject.Properties.Remove('enableHandTracking') }
            $keepSection = $note.PSObject.Properties['section_existed_before'] -and [bool]$note.section_existed_before
            if (-not @($section.Value.PSObject.Properties).Count -and -not $keepSection) { $data.PSObject.Properties.Remove('driver_vrlink') }
            [IO.File]::WriteAllText($file, ($data | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false)))
        } elseif ($value) {
            'SteamVR hand tracking: changed while SteamVR ran, so it was left as it is'
        }
    } elseif ($note.setting_changed -and -not $file) {
        'SteamVR hand tracking: the note is from an older Manager and does not say which file it changed; switch it on in SteamVR if you want it'
    }
    Remove-Item -LiteralPath $NoteFile -Force
}

# Where an OpenXR runtime file may be written into HKLM from without asking: Program Files, Program Files (x86) and the steamapps folder
# of every Steam library named in libraryfolders.vdf.
function Get-OpenXrRoots {
    $roots = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramW6432) | Where-Object { $_ }
    $steam = @((Get-ItemProperty -Path 'HKCU:\Software\Valve\Steam' -ErrorAction SilentlyContinue).SteamPath,
               (Get-ItemProperty -Path 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam' -ErrorAction SilentlyContinue).InstallPath) | Where-Object { $_ }
    foreach ($folder in $steam) {
        $folder = ([string]$folder).Replace('/', '\')
        $roots += (Join-Path $folder 'steamapps')
        $vdf = Join-Path $folder 'steamapps\libraryfolders.vdf'
        if (Test-Path -LiteralPath $vdf) {
            foreach ($match in [regex]::Matches((Get-Content -LiteralPath $vdf -Raw -Encoding UTF8 -ErrorAction SilentlyContinue), '"path"\s+"([^"]+)"')) {
                $roots += (Join-Path $match.Groups[1].Value.Replace('\\', '\') 'steamapps')
            }
        }
    }
    @($roots | Select-Object -Unique)
}

function Test-TrustedPath([string]$Path, $Roots) {
    try {
        $full = [IO.Path]::GetFullPath($Path.Trim().Trim('"').Replace('/', '\'))
        foreach ($root in @($Roots)) {
            if ($root -and $full.StartsWith(([IO.Path]::GetFullPath(([string]$root).Replace('/', '\')).TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) { return $true }
        }
    } catch { }
    $false
}

function Find-Traces {
    $local = & $script:Pc.LocalAppData
    $record = Join-Path $local 'PFDM Manager\pc-changes.json'
    $change = $null
    if (Test-Path -LiteralPath $record) { try { $change = (Get-Content -LiteralPath $record -Raw -Encoding UTF8 | ConvertFrom-Json).openxr } catch { } }
    $current = [string](& $script:Pc.OpenXr)
    $written = [bool]($change -and $change.written -and $current.Trim().Trim('"') -ieq [string]$change.written)
    $badRecord = [bool]($change -and $change.value_existed -and $change.previous -and -not (Test-RuntimePath ([string]$change.previous)))
    $ask = $null
    if ($written -and -not $badRecord -and $change.value_existed -and $change.previous -and -not $AcceptOpenXrPath -and
        -not (Test-TrustedPath ([string]$change.previous) (& $script:Pc.OpenXrRoots))) { $ask = [string]$change.previous }
    [pscustomobject]@{
        Shortcut = Join-Path (& $script:Pc.Startup) $ShortcutName
        PathsFile = Join-Path $local 'openvr\openvrpaths.vrpath'
        Record = $record
        PictureNote = Join-Path $local 'PFDM Manager\steamvr-picture.json'
        KeepOpenNote = Join-Path $local 'PFDM Manager\steamvr-keep-open.json'
        HandsNote = Join-Path $local 'PFDM Manager\pcvr-controllers-pending.json'
        Change = $change
        OpenXrIsOurs = ($written -and -not $badRecord)
        OpenXrBadRecord = ($written -and $badRecord)
        OpenXrAsk = $ask
        Rule = & $script:Pc.FirewallRule
        AdbRules = & $script:Pc.ProgramRules
        Drivers = Get-DriverPackages
        AddOn = Get-AddOnEntries (Join-Path $local 'openvr\openvrpaths.vrpath')
        SteamVrOpen = [bool](& $script:Pc.SteamVrOpen)
    }
}

function Show-Traces($t) {
    "Firewall rule for Steam Link: " + $(if ($t.Rule) { 'found' } elseif ($null -eq $t.Rule) { 'could not be read; it is removed if it is there' } else { 'not found' })
    "Windows Firewall rules for the Manager's headset connection: " + $(if ($null -eq $t.AdbRules) { 'could not be read; they are removed if they are there' } elseif ($t.AdbRules) { 'found (' + $t.AdbRules + ')' } else { 'not found' })
    "OpenXR runtime: " + $(if ($t.OpenXrAsk) { 'set by the Manager; the value from before is ' + $t.OpenXrAsk + ', which is not in Program Files or a Steam library: it goes back only if you confirm' } elseif ($t.OpenXrIsOurs) { 'set by the Manager' } elseif ($t.OpenXrBadRecord) { 'set by the Manager, but the value recorded from before is not a runtime file path, left as it is' } elseif ($t.Change) { 'changed after the Manager set it, left as it is' } else { 'not changed by the Manager' })
    "USB driver: " + $(if ($t.Drivers.Count) { 'found (' + ($t.Drivers -join ', ') + ')' + $(if ($RemoveDriver) { '' } else { ', kept' }) } else { 'not found' })
    "Startup shortcut: " + $(if (Test-Path -LiteralPath $t.Shortcut) { 'found' } else { 'not found' })
    "SteamVR add-on for the virtual controllers: " + $(if ($t.AddOn.Count -and $t.SteamVrOpen) { 'found; close SteamVR, then run this again' } elseif ($t.AddOn.Count) { 'found' } else { 'not found' })
    "SteamVR hand tracking: " + $(if ((Test-Path -LiteralPath $t.HandsNote) -and $t.SteamVrOpen) { 'changed by the Manager; close SteamVR, then run this again' } elseif (Test-Path -LiteralPath $t.HandsNote) { 'changed by the Manager' } else { 'not changed by the Manager' })
    "Sharper Steam Link picture: " + $(if ((Test-Path -LiteralPath $t.PictureNote) -and $t.SteamVrOpen) { 'changed by the Manager; close SteamVR, then run this again' } elseif (Test-Path -LiteralPath $t.PictureNote) { 'changed by the Manager' } else { 'not changed by the Manager' })
    "SteamVR kept open when Steam Link leaves: " + $(if ((Test-Path -LiteralPath $t.KeepOpenNote) -and $t.SteamVrOpen) { 'changed by the Manager; close SteamVR, then run this again' } elseif (Test-Path -LiteralPath $t.KeepOpenNote) { 'changed by the Manager' } else { 'not changed by the Manager' })
    "The Manager's note of the OpenXR change: " + $(if (Test-Path -LiteralPath $t.Record) { 'found' } else { 'not found' })
}

function Get-ElevatedScript($t) {
    $parts = @('$failed = 0')
    if ($t.Rule -ne $false) {
        $quotedRules = ($RuleNames | ForEach-Object { Quote $_ }) -join ','
        $parts += 'try { Get-NetFirewallRule -Name ' + $quotedRules + ' -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction Stop } catch { $failed = $failed -bor 1 }'
    }
    if ($t.AdbRules -ne 0) { $parts += 'try { ' + $OrphanFilter + ' | Get-NetFirewallRule | Remove-NetFirewallRule -ErrorAction Stop } catch { $failed = $failed -bor 16 }' }
    if ($t.OpenXrIsOurs -and -not $t.OpenXrAsk) {
        $putBack = if ($t.Change.value_existed -and $t.Change.previous) { '$key.SetValue(''ActiveRuntime'', ' + (Quote ([string]$t.Change.previous)) + ', "String")' } else { '$key.DeleteValue(''ActiveRuntime'', $false)' }
        $dropKey = if ($t.Change.key_existed -eq $false) { ' if ($empty) { $root.DeleteSubKey(' + (Quote $OpenXrKey) + ', $false) }' } else { '' }
        $parts += 'try { $root = [Microsoft.Win32.RegistryKey]::OpenBaseKey("LocalMachine", "Registry64"); $key = $root.OpenSubKey(' + (Quote $OpenXrKey) + ', $true); if ($key) { $now = [string]$key.GetValue(''ActiveRuntime''); if ($now.Trim().Trim([char]34) -ieq ' + (Quote ([string]$t.Change.written)) + ') { ' + $putBack + ' }; $empty = ($key.ValueCount -eq 0 -and $key.SubKeyCount -eq 0); $key.Close();' + $dropKey + ' } } catch { $failed = $failed -bor 2 }'
    }
    if ($t.Drivers.Count -and $RemoveDriver) {
        foreach ($name in $t.Drivers) {
            if ($name -notmatch '^oem[0-9]+\.inf$') { continue }
            $parts += '& (Join-Path $env:SystemRoot "System32\pnputil.exe") /delete-driver ' + $name + ' /uninstall | Out-Null; if ($LASTEXITCODE -eq 3010) { $failed = $failed -bor 8 } elseif ($LASTEXITCODE -ne 0) { $failed = $failed -bor 4 }'
        }
    }
    if ($parts.Count -eq 1) { return $null }
    ($parts + 'exit $failed') -join '; '
}

function Invoke-TraceRemoval {
    $t = Find-Traces
    Show-Traces $t
    if ($List) { 'Nothing was changed.'; return 0 }
    # A part of SteamVR's files that cannot be read or written is said and left; the parts that need Windows' permission still
    # run (a note cut short must not end the script here, before the firewall rule, OpenXR and the driver).
    $left = $false
    if ($t.AddOn.Count -and -not $t.SteamVrOpen) {
        try {
            $data = Get-Content -LiteralPath $t.PathsFile -Raw -Encoding UTF8 | ConvertFrom-Json
            $kept = @(@($data.external_drivers) | Where-Object { $_ -and -not ((Split-Path -Leaf ([string]$_).TrimEnd('\', '/')) -ieq $AddOn) })
            # Assigned directly: an if-expression would turn a list of one into a single text.
            $data.external_drivers = $null
            if ($kept.Count) { $data.external_drivers = $kept }
            [IO.File]::WriteAllText($t.PathsFile, ($data | ConvertTo-Json -Depth 10), (New-Object Text.UTF8Encoding($false)))
        } catch {
            "SteamVR add-on for the virtual controllers: could not be taken out of " + $t.PathsFile + " (" + $_.Exception.Message + "); it is left as it is"
            $left = $true
        }
    }
    if ((Test-Path -LiteralPath $t.HandsNote) -and -not $t.SteamVrOpen) {
        try {
            Restore-HandTracking $t.HandsNote
        } catch {
            "SteamVR hand tracking: could not be put back (" + $_.Exception.Message + "). Switch it on in SteamVR if you want it, then delete " + $t.HandsNote
            $left = $true
        }
    }
    if ((Test-Path -LiteralPath $t.PictureNote) -and -not $t.SteamVrOpen) {
        try {
            Restore-StreamPicture $t.PictureNote
        } catch {
            "Sharper Steam Link picture: could not be put back (" + $_.Exception.Message + "). SteamVR's picture settings (driver_vrlink: streamFormatWidth, targetBandwidth, sharpening) may still be changed: check them in SteamVR, then delete " + $t.PictureNote
            $left = $true
        }
    }
    if ((Test-Path -LiteralPath $t.KeepOpenNote) -and -not $t.SteamVrOpen) {
        try {
            Restore-KeepOpen $t.KeepOpenNote
        } catch {
            "SteamVR kept open when Steam Link leaves: could not be put back (" + $_.Exception.Message + "). Check On disconnect, exit SteamVR after in SteamVR's Steam Link settings, then delete " + $t.KeepOpenNote
            $left = $true
        }
    }
    Remove-EmptyFolder (Split-Path -Parent $t.HandsNote)
    $elevated = Get-ElevatedScript $t
    $answer = 0
    if ($elevated) { $answer = & $script:Pc.Elevate $elevated }
    if (Test-Path -LiteralPath $t.Shortcut) { Remove-Item -LiteralPath $t.Shortcut -Force }
    $after = Find-Traces
    if ((Test-Path -LiteralPath $after.Record) -and -not $after.OpenXrIsOurs) {
        Remove-Item -LiteralPath $after.Record -Force
        $folder = Split-Path -Parent $after.Record
        if (-not (Get-ChildItem -LiteralPath $folder -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $folder -Force -ErrorAction SilentlyContinue }
    }
    ''
    'Read again after removing:'
    $final = Find-Traces
    Show-Traces $final
    if ($answer -eq 'declined') { 'Windows did not get administrator permission: the firewall rules, the OpenXR setting and the USB driver were left.'; return 1 }
    if ($answer -is [int] -and ($answer -band 8)) { 'Windows finishes removing the USB driver after a restart.' }
    if ($answer -is [int] -and ($answer -band 23)) { return 1 }
    if ($left) { return 1 }
    if ($final.OpenXrAsk) { 'OpenXR runtime: to put it back to ' + $final.OpenXrAsk + ', run this again with -AcceptOpenXrPath.'; return 1 }
    0
}

# Run when started as a script; a test dot-sources it and calls Invoke-TraceRemoval with fakes in $script:Pc.
if ($MyInvocation.InvocationName -ne '.') {
    $code = 0
    Invoke-TraceRemoval | ForEach-Object { if ($_ -is [int]) { $code = $_ } else { Write-Output $_ } }
    exit $code
}
