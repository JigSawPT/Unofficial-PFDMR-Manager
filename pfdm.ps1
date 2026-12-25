<#
.SYNOPSIS
    Unified command-line interface for Unofficial PFDMR Manager.
.DESCRIPTION
    Single entry point for reading headset state, mirroring, control sessions,
    rendering profile, Home refresh rate, power modes, headset options, app
    management, and SOS recovery. Automatically detects USB vs Wi-Fi transport
    unless -Mode is specified, formats human-readable output by default, supports
    -Json for scripting, and exits non-zero on error.
.PARAMETER Command
    Action group: status, render, freq, power, options, apps, mirror, control,
    pcvr, recover, advanced, hub, care, fixes, pair, logs, uninstall, ui, or help.
.PARAMETER Subcommand
    Optional sub-action for the chosen command (e.g., inspect, eco, 4k, 72, 80,
    list, refresh, open, install, remove, steamlink, back, home, recenter).
.PARAMETER Target
    Optional target value (package/component, APK path, option key=value, etc.).
.PARAMETER Mode
    Connection transport for PowerShell helpers: Auto (default), WiFi, or USB.
.PARAMETER Json
    Print the raw JSON reply from the underlying backend instead of formatted text.
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 status
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 render inspect
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 freq inspect -Json
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 power status
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 apps list
#>
param(
    [Parameter(Position = 0)][string]$Command = 'help',
    [Parameter(Position = 1)][string]$Subcommand = '',
    [Parameter(Position = 2)][string]$Target = '',
    [ValidateSet('Auto', 'WiFi', 'USB')][string]$Mode = 'Auto',
    [ValidateRange(30, 90)][int]$Fps = 30,
    [ValidateSet(720, 1080, 1440)][int]$CaptureSize = 1080,
    [ValidateSet('2D', '3D')][string]$ViewMode = '2D',
    [ValidateSet('3DoF', '6DoF')][string]$TrackingMode = '3DoF',
    [switch]$HeadsetScreenOff,
    [switch]$AllowReboot,
    [switch]$AllowHomeRestart,
    [switch]$AllowWake,
    [switch]$Fresh,
    [switch]$CloseCurrent,
    [switch]$WithoutControllers,
    [switch]$VirtualControllers,
    [switch]$NoBackup,
    [int]$Minutes = 0,
    [switch]$WithPanels,
    [switch]$Offline,
    # pfdm.ps1 uninstall: -List only shows what the Manager added to this PC; -RemoveDriver also removes the USB driver (it stays otherwise); -AcceptOpenXrPath puts the
    # OpenXR runtime from before back although its file is not in Program Files or a Steam library.
    [switch]$List,
    [switch]$RemoveDriver,
    [switch]$AcceptOpenXrPath,
    [switch]$Json,
    [switch]$Help,
    # Text piped into the script: 'pfdm.ps1 pair code <ip:port>' takes the pairing code from here.
    [Parameter(ValueFromPipeline = $true)][string]$PipelineInput,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ExtraArgs
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Variables other programs set for their own Python or Java; cleared for this process only (PortableRuntime.cs does the same).
foreach ($name in 'PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP', 'PYTHONSAFEPATH', 'TCL_LIBRARY', 'TK_LIBRARY', 'JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS') {
    [Environment]::SetEnvironmentVariable($name, $null, 'Process')
}
$env:PYTHONNOUSERSITE = '1'     # and never the packages the person installed for their own Python
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

$root = $PSScriptRoot
$toolsRoot = Join-Path $root '.tools'
$standaloneRoot = Join-Path $root 'HeadsetLauncher\StandaloneControl'
$stateRoot = Join-Path $root 'HeadsetLauncher\state'
$adbPath = Join-Path $toolsRoot 'android\platform-tools\adb.exe'
$launcherExe = Join-Path $root 'HeadsetLauncher\PFDMHeadset.exe'
$psExe = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Show-Usage {
    param([string]$Topic = '')
    $t = $Topic.ToLowerInvariant()
    switch ($t) {
        'render' {
            Write-Output 'Usage: pfdm.ps1 render [inspect | eco (or reduced) | 4k] [-Mode Auto|WiFi|USB] [-AllowReboot] [-Json]'
            Write-Output '  inspect  Read current 4K / Reduced render profile (default, read-only).'
            Write-Output '  eco      Apply Reduced (2880x2664/eye) profile (requires -AllowReboot).'
            Write-Output '  4k       Apply 4K (3840x3552/eye) profile (requires -AllowReboot).'
            return
        }
        'freq' {
            Write-Output 'Usage: pfdm.ps1 freq [inspect | 72 | 80 | 90] [-Mode Auto|WiFi|USB] [-AllowHomeRestart] [-AllowWake] [-Json]'
            Write-Output '  inspect  Read current Home and physical panel refresh rate (default, read-only).'
            Write-Output '  72|80|90 Apply Home refresh rate (requires -AllowHomeRestart; 90 Hz requires Reduced render profile).'
            return
        }
        'power' {
            Write-Output 'Usage: pfdm.ps1 power [status (or read) | default | eco | ultra_eco] [-Json]'
            Write-Output '  status     Read current CPU/GPU power mode (default, read-only).'
            Write-Output '  default    Apply Default full-speed profile.'
            Write-Output '  eco        Apply Eco profile (for PC VR).'
            Write-Output '  ultra_eco  Apply Ultra eco profile (for 2D apps).'
            return
        }
        'options' {
            Write-Output 'Usage: pfdm.ps1 options [read | set key=value ... | volume-up | volume-down] [-Json]'
            Write-Output '  read         Read headset options and media volume (default, read-only).'
            Write-Output '  set k=v ...  Apply one or more integer options (e.g. brightness=180 charge_limit=80).'
            Write-Output '  volume-up    Step headset media volume up.'
            Write-Output '  volume-down  Step headset media volume down.'
            return
        }
        'apps' {
            Write-Output 'Usage: pfdm.ps1 apps [list | refresh | open <pkg|component> | install <apk> | remove <pkg> | steamlink] [-Fresh] [-CloseCurrent] [-WithoutControllers] [-NoBackup] [-Json]'
            Write-Output '  list          Show locally cached headset apps (read-only, does not wake headset).'
            Write-Output '  refresh       Read installed launchable apps from the headset and update the cache.'
            Write-Output '  open <name>   Open an app by package name or component (-Fresh closes & reopens; -CloseCurrent closes the immersive app that is open, since the headset runs one at a time; -WithoutControllers opens an app made for controllers when none is on).'
            Write-Output '  install <apk> Inspect and install/update one APK (backs up existing APK unless -NoBackup).'
            Write-Output '  remove <pkg>  Remove a third-party app (backs up APK unless -NoBackup).'
            Write-Output '  steamlink     Compare Steam Link on the headset with SteamVR on this PC.'
            return
        }
        'recover' {
            Write-Output 'Usage: pfdm.ps1 recover [back | home | recenter | close-app | restore-box-discovery | stop-session | release-mouse | take-back] [-Mode Auto|WiFi|USB] [-Json]'
            Write-Output '  back / home / recenter / close-app / restore-box-discovery  Send one direct SOS command to the headset.'
            Write-Output '  recenter       Direct SOS recenter (works with or without a mirroring session; contrasts with HeadsetRecenter.ps1).'
            Write-Output '  stop-session   Stop the active CLI control session (or the active Manager session if started from the GUI).'
            Write-Output '  release-mouse  Release the captured PC mouse in the active CLI control or Manager session without ending it.'
            Write-Output '  take-back      Clear a stale session lock and restore normal headset control (reset_control.py).'
            return
        }
        'mirror' {
            Write-Output 'Usage: pfdm.ps1 mirror [-Mode Auto|WiFi|USB] [-Fps 30..90] [-CaptureSize 720|1080|1440] [-ViewMode 2D|3D] [-TrackingMode 3DoF|6DoF] [-HeadsetScreenOff]'
            Write-Output '  Refuses to start if a previous session did not finish; run pfdm.ps1 recover take-back first.'
            return
        }
        'control' {
            Write-Output 'Usage: pfdm.ps1 control [view | cursor | controllers] [-Mode Auto|WiFi|USB] [-Fps 30..90] [-CaptureSize 720|1080|1440] [-ViewMode 2D|3D] [-TrackingMode 3DoF|6DoF] [-HeadsetScreenOff]'
            Write-Output '  Stop an active CLI control session with: pfdm.ps1 recover stop-session'
            Write-Output '  Release a captured mouse without ending the session: pfdm.ps1 recover release-mouse'
            Write-Output '  Refuses to start if a previous session did not finish; run pfdm.ps1 recover take-back first.'
            return
        }
        'pcvr' {
            Write-Output 'Usage: pfdm.ps1 pcvr [status | connect [steamlink | virtualdesktop] | picture <file.png> | disconnect] [-VirtualControllers] [-Minutes N] [-Mode Auto|WiFi|USB] [-Json]'
            Write-Output '  status      Is a PC VR connection open, and does the headset show its picture now? (default, read-only)'
            Write-Output '  connect     Open Steam Link (or Virtual Desktop) as PC VR Direct does, and wait until it is connected. It stays open'
            Write-Output '              when the command ends. -VirtualControllers also opens the window that plays SteamVR''s two controllers with'
            Write-Output '              this PC''s mouse and keyboard. -Minutes N closes the connection by itself after N minutes.'
            Write-Output '  picture     Save what one eye of the headset shows now to a .png or .jpg file (read-only).'
            Write-Output '  disconnect  Close the connection opened by connect and put the headset back as it was.'
            Write-Output '  "Connected" does not mean the headset shows a picture now: read picture_now (yes, no or unknown) and why.'
            Write-Output '  Refuses to start if a previous session did not finish; run pfdm.ps1 recover take-back first.'
            return
        }
        'advanced' {
            Write-Output 'Usage: pfdm.ps1 advanced [state | limits | read-home | profiles] [-Json]'
            return
        }
        'hub' {
            Write-Output 'Usage: pfdm.ps1 hub [status | install | start | stop | remove] [-Mode Auto|WiFi|USB] [-Json]'
            Write-Output '  status    Is the PFDM Manager app installed in the headset, and is its helper running? (read only)'
            Write-Output '  install   Install or update the app and copy its helper. Changes no setting.'
            Write-Output '  start     Start the helper the app needs to change settings (again after each headset restart).'
            Write-Output '  stop      Stop the helper.'
            Write-Output '  remove    Stop the helper, uninstall the app and delete the helper files.'
            return
        }
        'care' {
            Write-Output 'Usage: pfdm.ps1 care [status | warmup | panels-off <on|off> | always-on <on|off>] [-Minutes N] [-WithPanels] [-Offline] [-Mode Auto|WiFi|USB] [-Json]'
            Write-Output '  status              Read saved Headset Care settings and live thermals/panels/sleep state (add -Offline to skip headset).'
            Write-Output '  warmup              Anti-fog warm-up (default 3 min, OLED panels OFF; pass -Minutes 1..10, optional -WithPanels max 8 min).'
            Write-Output '  panels-off on|off   Turn the screens off sooner (~20 s) when the headset wakes up on its charger and nobody is wearing it (also in Headset settings -> General & Sessions).'
            Write-Output '  always-on on|off    Enable or disable Overnight Always-On (Never shut down + keep this PC allowed + Wi-Fi ready all night).'
            return
        }
        'fixes' {
            Write-Output 'Usage: pfdm.ps1 fixes [list | on <name> | off <name> | all-off | my-choices | recommended] [-Json]'
            Write-Output '  list           The Manager''s fixes for faults of the headset, Steam Link, SteamVR and Virtual Desktop, on or off (read only).'
            Write-Output '  on <name>      Switch one fix on (the name from the list).'
            Write-Output '  off <name>     Switch one fix off: the Manager then behaves as without it.'
            Write-Output '  all-off        Switch every fix off, to try a new version; those that change the headset for good stay as they are.'
            Write-Output '  my-choices     Every fix back to what you had before the last all-off, your own choices included.'
            Write-Output '  recommended    Every fix back to the recommended choice; those that change the headset for good stay as they are.'
            return
        }
        'logs' {
            Write-Output 'Usage: pfdm.ps1 logs <file.zip> [-Json]'
            Write-Output '  Saves the logs of the last three days in one ZIP, for a problem report. The serial number, network addresses,'
            Write-Output '  Wi-Fi name, Windows user name and the names of your headset apps are taken out. Nothing is sent.'
            return
        }
        'uninstall' {
            Write-Output 'Usage: pfdm.ps1 uninstall [-List] [-RemoveDriver] [-AcceptOpenXrPath] [-Json]'
            Write-Output '  Removes everything the Manager added to this PC outside its folder: the Steam Link firewall rule, the'
            Write-Output '  OpenXR setting it changed (only while it is still the Manager''s), the startup shortcut,'
            Write-Output '  its SteamVR add-on and hand tracking change, and its own ADB server. Windows asks once for permission.'
            Write-Output '  Run it before deleting the Manager''s folder. Refused while the Manager or a session is open.'
            Write-Output '  -List        Only show what is there and what would be done (changes nothing).'
            Write-Output '  -RemoveDriver  Also remove the USB driver. It stays unless you ask: other Android tools may use it.'
            Write-Output '  -AcceptOpenXrPath  Put the OpenXR runtime from before back although its file is not in Program Files or a Steam'
            Write-Output '               library; without it the path is shown and nothing is written.'
            return
        }
        'pair' {
            Write-Output 'Usage: pfdm.ps1 pair [status | usb | discover | code <ip:port>] [-Json]'
            Write-Output '  status                 Check USB and Wi-Fi ADB pairing status (default, read-only).'
            Write-Output '  usb                    Pair Wi-Fi through the connected USB cable (wifi_pairing.py --action pair).'
            Write-Output '  discover               Scan mDNS for an open Android Wireless debugging pairing dialog (_adb-tls-pairing._tcp).'
            Write-Output '  code <ip:port>        Advanced wireless pairing by 6-digit code without a USB cable (asks for the code).'
            return
        }
        default {
            Write-Output 'Unofficial PFDMR Manager CLI (pfdm.ps1)'
            Write-Output ''
            Write-Output 'Usage: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 <command> [subcommand] [options]'
            Write-Output ''
            Write-Output 'Commands:'
            Write-Output '  status      Read headset CPU, Wi-Fi, ping, immersion, battery, temperature, and lock state'
            Write-Output '  render      Inspect or switch 4K / Reduced (Eco) rendering profile'
            Write-Output '  freq        Inspect or change Home refresh rate (72 / 80 / 90 Hz)'
            Write-Output '  power       Read or apply power mode (default / eco / ultra_eco)'
            Write-Output '  options     Read or change headset options and media volume'
            Write-Output '  apps        List, refresh, open, install/update, remove apps, or check Steam Link'
            Write-Output '  mirror      Start standalone mirroring (Open-HeadsetMirror.ps1)'
            Write-Output '  control     Open Control window in view, cursor, or controllers mode'
            Write-Output '  pcvr        Connect Steam Link or Virtual Desktop, see if the headset shows the picture now, disconnect'
            Write-Output '  recover     Send SOS recovery actions (recenter, back, home, close-app, stop-session)'
            Write-Output '  advanced    Query advanced state, limits, Home GPU/eye resolution, or profiles'
            Write-Output '  hub         PFDM Manager app inside the headset: install, start its helper, status'
            Write-Output '  care        Anti-fog warm-up, overnight always-on, and charger screen-off option (panels-off)'
            Write-Output '  fixes       The Manager''s fixes, each with its own switch: list, on, off, all-off, my-choices, recommended'
            Write-Output '  pair        Wi-Fi pairing by USB or 6-digit code, and mDNS discovery'
            Write-Output '  logs        Save the last days'' logs in one ZIP for a problem report, with personal details taken out'
            Write-Output '  uninstall   Remove everything the Manager added to this PC (-List only shows it)'
            Write-Output '  ui          Open the Manager graphical window'
            Write-Output '  help        Show this help (or: pfdm.ps1 <command> --help)'
            Write-Output ''
            Write-Output 'Global options:'
            Write-Output '  -Mode Auto|WiFi|USB   Transport mode (default: Auto detects USB first, then Wi-Fi)'
            Write-Output '  -Json                 Output raw backend JSON for automation'
            Write-Output ''
            Write-Output 'AI agents: read docs\ai-quickstart.md first.'
        }
    }
}

function Resolve-PfdmPython {
    $candidates = @(
        (Join-Path $toolsRoot 'portable\python\python.exe'),
        (Join-Path $toolsRoot 'python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $cmd) { return $cmd.Source }
    throw 'Python executable was not found. Install Python 3.12 or run portable setup from the Manager.'
}

function Resolve-PfdmMode {
    param([string]$Requested)
    if ($Requested -ne 'Auto') { return $Requested }
    $expectedSerial = $null
    $configHelper = Join-Path $toolsRoot 'InstallationConfig.ps1'
    if (Test-Path -LiteralPath $configHelper -PathType Leaf) {
        try {
            . $configHelper
            $expectedSerial = (Get-PFDMInstallationConfig -Root $root).HeadsetSerial
        } catch { $expectedSerial = $null }
    }
    if ((Test-Path -LiteralPath $adbPath -PathType Leaf) -and -not [string]::IsNullOrWhiteSpace($expectedSerial)) {
        try {
            $devices = & $adbPath devices 2>$null
            foreach ($line in @($devices)) {
                if ($line -match ('^' + [regex]::Escape($expectedSerial) + '\s+device\s*$')) {
                    return 'USB'
                }
            }
        } catch { }
    }
    return 'WiFi'
}

function Quote-NativeArg {
    param([string]$Value)
    if ($null -eq $Value) { return '""' }
    if ($Value.Length -eq 0) { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    foreach ($ch in $Value.ToCharArray()) {
        if ($ch -eq '\') {
            $backslashes++
        } elseif ($ch -eq '"') {
            [void]$sb.Append('\', $backslashes * 2 + 1)
            [void]$sb.Append('"')
            $backslashes = 0
        } else {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes)
                $backslashes = 0
            }
            [void]$sb.Append($ch)
        }
    }
    if ($backslashes -gt 0) { [void]$sb.Append('\', $backslashes * 2) }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Invoke-JsonProcess {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$WorkingDir = $root,
        [string]$TransportMode = '',
        [string]$StdinText = $null
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Executable
    $psi.Arguments = (@($Arguments | ForEach-Object { Quote-NativeArg $_ }) -join ' ')
    $psi.WorkingDirectory = $WorkingDir
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    # Only redirect stdin when there is something to send; other commands keep the console's stdin.
    $psi.RedirectStandardInput = ($null -ne $StdinText -and $StdinText.Length -gt 0)
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    if (-not [string]::IsNullOrWhiteSpace($TransportMode)) {
        $psi.EnvironmentVariables['PFDM_CONNECTION'] = $TransportMode
    }
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    if ($psi.RedirectStandardInput) {
        # Raw UTF-8 bytes with no BOM: Windows PowerShell 5.1 would otherwise prefix one with a UTF-8 console.
        $stdinBytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($StdinText)
        $proc.StandardInput.BaseStream.Write($stdinBytes, 0, $stdinBytes.Length)
        $proc.StandardInput.BaseStream.Flush()
        $proc.StandardInput.Close()
    }
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $stdout = $proc.StandardOutput.ReadToEnd()
    $proc.WaitForExit()
    $stderr = $stderrTask.GetAwaiter().GetResult()
    $code = $proc.ExitCode
    $proc.Dispose()

    $textLines = New-Object 'System.Collections.Generic.List[string]'
    foreach ($chunk in @($stdout, $stderr)) {
        if ([string]::IsNullOrEmpty($chunk)) { continue }
        foreach ($line in ($chunk -split "`r?`n")) {
            if ($line.Length -gt 0) { $textLines.Add($line) }
        }
    }
    $raw = ($textLines -join "`n").Trim()
    $jsonLine = ''
    $parsed = $null
    for ($i = $textLines.Count - 1; $i -ge 0; $i--) {
        $candidate = $textLines[$i].Trim()
        if ($candidate.StartsWith('{') -and $candidate.EndsWith('}')) {
            try {
                $parsed = $candidate | ConvertFrom-Json
                if ($null -ne $parsed) {
                    $jsonLine = $candidate
                    break
                }
            } catch {
                $parsed = $null
            }
        }
    }
    return [PSCustomObject]@{
        ExitCode = $code
        Raw = $raw
        JsonLine = $jsonLine
        Data = $parsed
    }
}

function Get-PfdmLeftoverRefusal {
    # Starting a session while "The last session did not finish" is still on is refused here
    # with the same sentence; the Manager window asks instead (a box with a third choice, Start anyway). Returns the sentence or $null.
    # Failing to ask never blocks a start: the check only refuses when it answered that something is left.
    try {
        $python = Resolve-PfdmPython
        $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', (Join-Path $standaloneRoot 'leftover_check.py')) -WorkingDir $standaloneRoot
        if ($res.ExitCode -eq 0 -and $null -ne $res.Data -and $res.Data.unfinished) { return [string]$res.Data.message }
    } catch { }
    return $null
}

function Write-FailureAndExit {
    param([string]$Message, [string]$RawJson = '', [int]$Code = 1)
    if ($Json -and $RawJson.Length -gt 0) {
        Write-Output $RawJson
    } elseif ($Json) {
        Write-Output (@{ success = $false; error = $Message } | ConvertTo-Json -Compress)
    } else {
        [Console]::Error.WriteLine('Error: ' + $Message)
    }
    exit $Code
}

function Clear-WindowsCursorClip {
    try {
        if (-not ('PfdmCliNative' -as [type])) {
            Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class PfdmCliNative { [DllImport("user32.dll")] public static extern bool ClipCursor(IntPtr rect); }' -ErrorAction Stop
        }
        [void][PfdmCliNative]::ClipCursor([IntPtr]::Zero)
    } catch { }
}

function Resolve-ActiveCliControlSession {
    param([string]$StateDir)
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    $sessionsDir = Join-Path $StateDir 'cli-control-sessions'
    if (Test-Path -LiteralPath $sessionsDir -PathType Container) {
        foreach ($f in (Get-ChildItem -LiteralPath $sessionsDir -Filter '*.json' -File -ErrorAction SilentlyContinue)) {
            $candidates.Add($f.FullName)
        }
    }
    $legacy = Join-Path $StateDir 'cli-control-active.json'
    if (Test-Path -LiteralPath $legacy -PathType Leaf) { $candidates.Add($legacy) }
    if ($candidates.Count -eq 0) { return $null }

    $reservaSessao = ''
    $reservaPath = Join-Path $StateDir 'headset-reserva.json'
    if (Test-Path -LiteralPath $reservaPath -PathType Leaf) {
        try {
            $resObj = Get-Content -LiteralPath $reservaPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($resObj -and $resObj.sessao) { $reservaSessao = [string]$resObj.sessao }
        } catch { }
    }

    $live = New-Object 'System.Collections.Generic.List[object]'
    foreach ($file in $candidates) {
        try {
            $marker = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($null -eq $marker -or -not $marker.pid) {
                Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
                continue
            }
            $alive = $false
            $actualTicks = [long]::MaxValue
            try {
                $p = Get-Process -Id ([int]$marker.pid) -ErrorAction Stop
                if (-not $p.HasExited) {
                    $actualTicks = $p.StartTime.ToUniversalTime().Ticks
                    if ($marker.start_ticks -and [long]$marker.start_ticks -gt 0) {
                        $alive = ($actualTicks -eq [long]$marker.start_ticks)
                    } else {
                        $alive = $true
                    }
                }
            } catch { $alive = $false }
            if (-not $alive) {
                Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
                continue
            }
            $statusPhase = ''
            $statusSessionId = ''
            $runDir = if ($marker.run_folder) { [string]$marker.run_folder } else { Join-Path $root ('HeadsetLauncher\Mouse\runs\' + [string]$marker.session) }
            $statusPath = Join-Path $runDir 'status.json'
            if (Test-Path -LiteralPath $statusPath -PathType Leaf) {
                try {
                    $st = Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8 | ConvertFrom-Json
                    if ($st -and $st.phase) { $statusPhase = [string]$st.phase }
                    if ($st -and $st.session_id) { $statusSessionId = [string]$st.session_id }
                } catch { }
            }
            $ownsReservation = $false
            if ($reservaSessao.Length -gt 0) {
                if ($statusSessionId -eq $reservaSessao -or [string]$marker.session -eq $reservaSessao -or ('standalone-' + [string]$marker.session) -eq $reservaSessao) {
                    $ownsReservation = $true
                }
            }
            $live.Add([PSCustomObject]@{
                marker = $marker
                owns = $ownsReservation
                failed = ($statusPhase -in @('error', 'failed', 'stopped'))
                ticks = if ($marker.start_ticks -and [long]$marker.start_ticks -gt 0) { [long]$marker.start_ticks } else { $actualTicks }
            })
        } catch {
            Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        }
    }
    if ($live.Count -eq 0) { return $null }
    $owner = $live | Where-Object { $_.owns } | Sort-Object ticks | Select-Object -First 1
    if ($null -ne $owner) { return $owner.marker }
    $healthy = $live | Where-Object { -not $_.failed } | Sort-Object ticks | Select-Object -First 1
    if ($null -ne $healthy) { return $healthy.marker }
    return $null
}

function Assert-NoExtraArgs {
    param([string]$Context, [switch]$AllowTarget)
    if (-not $AllowTarget -and -not [string]::IsNullOrWhiteSpace($Target)) {
        Write-FailureAndExit -Message "Unexpected argument '$Target' for '$Context'."
    }
    if ($null -ne $ExtraArgs -and $ExtraArgs.Count -gt 0) {
        Write-FailureAndExit -Message "Unexpected argument '$($ExtraArgs[0])' for '$Context'."
    }
}

$helpFlags = @('-h', '--help', '/?', 'help')
$wantSubHelp = $Help -or ($helpFlags -contains $Subcommand.ToLowerInvariant()) -or ($helpFlags -contains $Target.ToLowerInvariant()) -or ($null -ne $ExtraArgs -and (@($ExtraArgs | Where-Object { $helpFlags -contains $_.ToLowerInvariant() }).Count -gt 0))
$cmd = $Command.ToLowerInvariant()

if ($cmd -in @('', 'help', '-h', '--help', '/?')) {
    Show-Usage $Subcommand
    exit 0
}
if ($wantSubHelp) {
    Show-Usage $cmd
    exit 0
}

try {
    switch ($cmd) {
        'ui' {
            if (-not [string]::IsNullOrWhiteSpace($Subcommand) -or -not [string]::IsNullOrWhiteSpace($Target) -or ($null -ne $ExtraArgs -and $ExtraArgs.Count -gt 0)) {
                Write-FailureAndExit -Message "Unexpected argument for 'ui'. Usage: pfdm.ps1 ui [-Json]"
            }
            if (-not (Test-Path -LiteralPath $launcherExe -PathType Leaf)) {
                throw "Manager executable not found at $launcherExe. Run HeadsetLauncher\Build.ps1 first."
            }
            Start-Process -FilePath $launcherExe -WorkingDirectory (Split-Path -Parent $launcherExe)
            if ($Json) { Write-Output (@{ success = $true; launched = $launcherExe } | ConvertTo-Json -Compress) }
            else { Write-Output 'Opened Unofficial PFDMR Manager.' }
            exit 0
        }

        'status' {
            if (-not [string]::IsNullOrWhiteSpace($Subcommand)) {
                Write-FailureAndExit -Message "Unexpected argument '$Subcommand' for 'status'. Usage: pfdm.ps1 status [-Mode Auto|WiFi|USB] [-Json]"
            }
            Assert-NoExtraArgs -Context 'status'
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'advanced_cli.py'
            $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', 'state') -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            $reservaPath = Join-Path $stateRoot 'headset-reserva.json'
            $reserved = Test-Path -LiteralPath $reservaPath -PathType Leaf
            $lockSession = $null
            if ($reserved) {
                try { $lockSession = [string]((Get-Content -LiteralPath $reservaPath -Raw -Encoding UTF8 | ConvertFrom-Json).sessao) } catch {}
            }
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Could not read headset status.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) {
                $lockInfo = [ordered]@{ reserved = $reserved; session = $lockSession }
                $res.Data | Add-Member -NotePropertyName 'session_lock' -NotePropertyValue $lockInfo -Force
                Write-Output ($res.Data | ConvertTo-Json -Depth 10 -Compress)
                exit 0
            }
            $st = $res.Data.result
            $cpuMHz = @($st.cpu_max_khz | ForEach-Object { [math]::Round([double]$_ / 1000.0) } | Select-Object -Unique) -join ' / '
            $wifiLabel = if ($null -ne $st.wifi -and $st.wifi.low_latency) { 'Low latency' } else { 'Normal' }
            $pingLabel = if ($null -ne $st.ping -and $st.ping.answered -gt 0) { "$($st.ping.median_ms) ms median (worst $($st.ping.max_ms) ms)" } elseif ($st.ping.needs_wifi) { 'needs Wi-Fi' } else { 'No answer' }
            $powerLabel = if ($null -ne $st.battery -and $st.battery.on_external_power) { 'on power' } else { 'on battery' }
            $battLabel = if ($null -ne $st.battery -and $null -ne $st.battery.level) { "$($st.battery.level)% ($powerLabel)" } else { 'Unknown' }
            $tempLabel = if ($null -ne $st.battery -and $null -ne $st.battery.temperature_c) { ('{0:0.0} C' -f [double]$st.battery.temperature_c) } else { 'Unknown' }
            $immLabel = if ($null -ne $st.immersion) { [string]$st.immersion } elseif ($st.immersion_unset) { 'not chosen yet' } else { 'Unknown' }
            Write-Output "Headset status ($resolvedMode):"
            Write-Output "  Battery:        $battLabel"
            Write-Output "  Temperature:    $tempLabel"
            Write-Output "  CPU max:        $cpuMHz MHz"
            Write-Output "  Wi-Fi mode:     $wifiLabel"
            Write-Output "  Ping:           $pingLabel"
            Write-Output "  Home immersion: $immLabel"
            Write-Output ("  Session lock:   " + $(if ($reserved) { 'Active (headset reserved)' } else { 'Free' }))
            exit 0
        }

        'render' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'inspect' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "render $sub"
            $resolvedMode = Resolve-PfdmMode $Mode
            $helper = Join-Path $toolsRoot 'HeadsetPower.ps1'
            $argsList = @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $helper, '-Mode', $resolvedMode)
            if ($sub -eq 'inspect') {
                $argsList += @('-Action', 'Inspect')
            } elseif ($sub -in @('eco', 'reduced', '4k')) {
                $targetMode = if ($sub -eq '4k') { '4K' } else { 'Eco' }
                if (-not $AllowReboot) {
                    Write-FailureAndExit -Message "Changing rendering mode to $targetMode can restart the headset. Re-run with -AllowReboot to confirm."
                }
                $argsList += @('-Action', 'Apply', '-RenderMode', $targetMode, '-AllowReboot')
            } else {
                Write-FailureAndExit -Message "Unknown render subcommand '$Subcommand'. Use: inspect, eco, or 4k."
            }
            $res = Invoke-JsonProcess -Executable $psExe -Arguments $argsList
            if ($null -eq $res.Data) {
                $err = if ($res.Raw) { $res.Raw } else { 'Render helper returned no readable JSON output.' }
                Write-FailureAndExit -Message $err
            }
            if ($res.ExitCode -ne 0 -or -not $res.Data.Success) {
                $err = if ($res.Data.Message) { [string]$res.Data.Message } elseif ($res.Raw) { $res.Raw } else { 'Render request failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) {
                Write-Output $res.JsonLine
                exit 0
            }
            $d = $res.Data
            $effective = if ($d.RuntimeRenderType -eq '0') { '4K (3840x3552/eye)' } elseif ($d.RuntimeRenderType -eq '1') { 'Reduced / Eco (2880x2664/eye)' } else { 'Unknown' }
            Write-Output "Headset rendering ($resolvedMode):"
            Write-Output "  Effective mode: $effective"
            Write-Output "  Saved setting:  $($d.RenderMode)"
            Write-Output "  Firmware:       $($d.Firmware)"
            if ($d.NeedsReboot) { Write-Output '  Note:           A restart is needed for the saved setting to take effect.' }
            if ($d.Message) { Write-Output "  Detail:         $($d.Message)" }
            exit 0
        }

        'freq' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'inspect' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "freq $sub"
            $resolvedMode = Resolve-PfdmMode $Mode
            $helper = Join-Path $toolsRoot 'HeadsetFrequency.ps1'
            $argsList = @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $helper, '-Mode', $resolvedMode)
            if ($sub -eq 'inspect') {
                $argsList += @('-Action', 'Inspect')
            } elseif ($sub -in @('72', '80', '90')) {
                if (-not $AllowHomeRestart) {
                    Write-FailureAndExit -Message "Applying $sub Hz restarts Home. Re-run with -AllowHomeRestart (and optionally -AllowWake) to confirm."
                }
                $argsList += @('-Action', 'Apply', '-FrequencyHz', $sub, '-AllowHomeRestart')
                if ($AllowWake) { $argsList += '-AllowWake' }
            } else {
                Write-FailureAndExit -Message "Unknown freq subcommand '$Subcommand'. Use: inspect, 72, 80, or 90."
            }
            $res = Invoke-JsonProcess -Executable $psExe -Arguments $argsList
            if ($null -eq $res.Data) {
                $err = if ($res.Raw) { $res.Raw } else { 'Frequency helper returned no readable JSON output.' }
                Write-FailureAndExit -Message $err
            }
            if ($res.ExitCode -ne 0 -or -not $res.Data.Success) {
                $err = if ($res.Data.Message) { [string]$res.Data.Message } elseif ($res.Raw) { $res.Raw } else { 'Refresh-rate request failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) {
                Write-Output $res.JsonLine
                exit 0
            }
            $d = $res.Data
            Write-Output "Home refresh rate ($resolvedMode):"
            Write-Output "  Saved:          $($d.ConfiguredHz) Hz"
            Write-Output "  Home active:    $($d.HomeHz) Hz"
            Write-Output "  Physical panel: $($d.PhysicalHz) Hz"
            Write-Output ("  Available:      " + (@($d.AvailableHz) -join ', ') + ' Hz')
            if (-not $d.Frequency90Available -and $d.Frequency90Reason) { Write-Output "  90 Hz note:     $($d.Frequency90Reason)" }
            if ($d.Message) { Write-Output "  Detail:         $($d.Message)" }
            exit 0
        }

        'power' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'status' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "power $sub"
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'energy_profile.py'
            if ($sub -in @('status', 'read')) {
                $argsList = @('-B', $script, '--action', 'read')
            } elseif ($sub -in @('default', 'eco', 'ultra_eco')) {
                $argsList = @('-B', $script, '--action', 'apply', '--profile', $sub)
            } else {
                Write-FailureAndExit -Message "Unknown power subcommand '$Subcommand'. Use: status, default, eco, or ultra_eco."
            }
            $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Power mode request failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            Write-Output "Power mode ($resolvedMode):"
            if ($r.profile) { Write-Output "  Profile:        $($r.profile)" }
            if ($null -ne $r.cpu_max_khz) {
                $cpuStr = (@($r.cpu_max_khz) | ForEach-Object { [math]::Round([double]$_ / 1000.0) } | Select-Object -Unique) -join ' / '
                Write-Output "  CPU max:        $cpuStr MHz"
            }
            if ($null -ne $r.gpu_max_hz -and $r.gpu_max_hz -match '^\d+$') {
                Write-Output ("  GPU max:        " + [math]::Round([double]$r.gpu_max_hz / 1000000.0) + ' MHz')
            } elseif ($r.gpu_max_hz -eq 'unknown') {
                Write-Output "  GPU max:        read through the Home: pfdm.ps1 advanced read-home"
            } elseif ($r.gpu_max_hz) {
                Write-Output "  GPU max:        $($r.gpu_max_hz)"
            }
            if ($null -ne $r.cpu_level -or $null -ne $r.gpu_level) {
                Write-Output "  Levels:         CPU $($r.cpu_level) / GPU $($r.gpu_level)"
            }
            if ($r.companion_hint) { Write-Output "  Note:           $($r.companion_hint)" }
            exit 0
        }

        'options' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'read' } else { $Subcommand.ToLowerInvariant() }
            if ($sub -ne 'set') { Assert-NoExtraArgs -Context "options $sub" }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'headset_options.py'
            if ($sub -eq 'read') {
                $argsList = @('-B', $script, '--action', 'read')
            } elseif ($sub -in @('volume-up', 'volume-down')) {
                $argsList = @('-B', $script, '--action', $sub)
            } elseif ($sub -eq 'set') {
                $pairs = @()
                if (-not [string]::IsNullOrWhiteSpace($Target)) { $pairs += $Target }
                if ($null -ne $ExtraArgs) { $pairs += $ExtraArgs }
                if ($pairs.Count -eq 0) {
                    Write-FailureAndExit -Message 'Provide at least one key=value pair (e.g. powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 options set brightness=180).'
                }
                $wanted = @{}
                foreach ($pair in $pairs) {
                    if ($pair -notmatch '^([A-Za-z0-9_]+)=(-?\d+)$') {
                        Write-FailureAndExit -Message "Invalid option assignment '$pair'. Expected key=integer (e.g. brightness=180)."
                    }
                    $wanted[$Matches[1]] = [int]$Matches[2]
                }
                $jsonValues = $wanted | ConvertTo-Json -Compress
                $argsList = @('-B', $script, '--action', 'apply', '--values', $jsonValues)
            } else {
                Write-FailureAndExit -Message "Unknown options subcommand '$Subcommand'. Use: read, set, volume-up, or volume-down."
            }
            $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Options request failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            if ($r.values) {
                Write-Output "Headset settings ($resolvedMode):"
                foreach ($prop in $r.values.PSObject.Properties) {
                    Write-Output ("  {0,-22} {1}" -f ($prop.Name + ':'), $prop.Value)
                }
            }
            if ($r.media_volume) {
                if ($r.media_volume.available) {
                    Write-Output ("  {0,-22} {1} / {2}" -f 'media_volume:', $r.media_volume.value, $r.media_volume.maximum)
                } else {
                    Write-Output ("  {0,-22} unavailable" -f 'media_volume:')
                }
            }
            exit 0
        }

        'apps' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'list' } else { $Subcommand.ToLowerInvariant() }
            if ($sub -in @('list', 'refresh', 'steamlink')) { Assert-NoExtraArgs -Context "apps $sub" }
            else { Assert-NoExtraArgs -Context "apps $sub" -AllowTarget }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'app_catalog.py'
            $cachePath = Join-Path $stateRoot 'app-catalog.json'
            if ($sub -eq 'list') {
                if (-not (Test-Path -LiteralPath $cachePath -PathType Leaf)) {
                    Write-FailureAndExit -Message 'No cached app list yet. Run: powershell -NoProfile -ExecutionPolicy Bypass -File pfdm.ps1 apps refresh'
                }
                $rawCache = Get-Content -LiteralPath $cachePath -Raw -Encoding UTF8
                if ($Json) { Write-Output $rawCache.Trim(); exit 0 }
                $cat = $rawCache | ConvertFrom-Json
                Write-Output "Cached headset apps ($($cat.apps.Count), updated $($cat.updated_utc)):"
                foreach ($app in $cat.apps) {
                    Write-Output ("  {0,-32} {1}" -f $app.label, $app.package)
                }
                exit 0
            } elseif ($sub -eq 'refresh') {
                $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', 'refresh') -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            } elseif ($sub -eq 'steamlink') {
                $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', 'check-steamlink') -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            } elseif ($sub -eq 'open') {
                if ([string]::IsNullOrWhiteSpace($Target)) { Write-FailureAndExit -Message 'Provide a package or component to open (e.g. pfdm.ps1 apps open com.yvr.appstore).' }
                $component = $Target
                if ($component -notmatch '/' -and (Test-Path -LiteralPath $cachePath -PathType Leaf)) {
                    $cat = Get-Content -LiteralPath $cachePath -Raw -Encoding UTF8 | ConvertFrom-Json
                    $hit = @($cat.apps | Where-Object { $_.package -eq $Target -or $_.label -ieq $Target })
                    if ($hit.Count -eq 1) { $component = $hit[0].component }
                }
                $argsList = @('-B', $script, '--action', 'launch', '--component', $component)
                if ($Fresh) { $argsList += '--fresh' }
                if ($CloseCurrent) { $argsList += '--close-other' }
                if ($WithoutControllers) { $argsList += '--without-controllers' }
                $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            } elseif ($sub -eq 'install') {
                if ([string]::IsNullOrWhiteSpace($Target)) { Write-FailureAndExit -Message 'Provide an APK file path (e.g. pfdm.ps1 apps install app.apk).' }
                $apkFull = (Resolve-Path -LiteralPath $Target).Path
                $argsList = @('-B', $script, '--action', 'install-apk', '--apk', $apkFull)
                if (-not $NoBackup) { $argsList += '--require-backup' }
                $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            } elseif ($sub -eq 'remove') {
                if ([string]::IsNullOrWhiteSpace($Target)) { Write-FailureAndExit -Message 'Provide a package name to remove (e.g. pfdm.ps1 apps remove com.example.app).' }
                $argsList = @('-B', $script, '--action', 'remove-app', '--package', $Target)
                if (-not $NoBackup) { $argsList += '--require-backup' }
                $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            } else {
                Write-FailureAndExit -Message "Unknown apps subcommand '$Subcommand'. Use: list, refresh, open, install, remove, or steamlink."
            }
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'App catalog request failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            if ($sub -eq 'refresh') { Write-Output "Refreshed $($r.apps.Count) apps for headset $($r.serial)." }
            elseif ($sub -eq 'steamlink') {
                Write-Output "Steam Link status: $($r.state)"
                if ($r.installed_version) { Write-Output "  On headset: $($r.installed_version) (build $($r.installed_version_code))" }
                if ($r.apk_version) { Write-Output "  In SteamVR: $($r.apk_version) (build $($r.apk_version_code))" }
            } elseif ($sub -eq 'open') {
                if ($r.needs_close) {
                    Write-Output "$($r.other_label) is open in the headset, which runs one immersive app at a time. Nothing was opened."
                    Write-Output "Run again with -CloseCurrent to close it and open $($r.label)."
                    exit 2
                }
                if ($r.needs_controllers) {
                    Write-Output "$($r.label) needs the headset's controllers. Switch them on, or start Motion controllers mode to use this PC's mouse instead. Nothing was opened."
                    Write-Output "Run again with -WithoutControllers to open it anyway."
                    exit 2
                }
                if ($r.closed_other) { Write-Output "Closed $($r.closed_other)." }
                Write-Output "Opened $($r.component)."
                if ($r.already_open) { Write-Output 'Note: app was already open; pass -Fresh to close and reopen it.' }
            } elseif ($sub -eq 'install') {
                Write-Output "Installed $($r.incoming.package) version $($r.after.version_name)."
            } elseif ($sub -eq 'remove') {
                Write-Output "Removed $($r.package). Receipt: $($r.backup)"
            }
            exit 0
        }

        'recover' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { '' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "recover $sub"
            if ($sub -in @('stop-session', 'release-mouse')) {
                $activeCli = Resolve-ActiveCliControlSession -StateDir $stateRoot
                if ($null -ne $activeCli) {
                    if ($sub -eq 'stop-session' -and $activeCli.stop_file) {
                        $stopDir = Split-Path -Parent ([string]$activeCli.stop_file)
                        if (-not (Test-Path -LiteralPath $stopDir)) { New-Item -ItemType Directory -Path $stopDir -Force | Out-Null }
                        [System.IO.File]::WriteAllText([string]$activeCli.stop_file, 'stop', (New-Object System.Text.UTF8Encoding($false)))
                        $reply = @{ success = $true; handled = $true; active = $true; source = 'cli-control'; session = [string]$activeCli.session; action = 'stop-session'; message = 'Stop requested for the active CLI control session.' }
                        if ($Json) { Write-Output ($reply | ConvertTo-Json -Compress) }
                        else { Write-Output $reply.message }
                        exit 0
                    }
                    if ($sub -eq 'release-mouse') {
                        Clear-WindowsCursorClip
                        $runDir = if ($activeCli.run_folder) { [string]$activeCli.run_folder } else { Join-Path $root ('HeadsetLauncher\Mouse\runs\' + [string]$activeCli.session) }
                        if (-not (Test-Path -LiteralPath $runDir)) { New-Item -ItemType Directory -Path $runDir -Force | Out-Null }
                        $releaseFile = Join-Path $runDir 'release-mouse.request'
                        [System.IO.File]::WriteAllText($releaseFile, 'Release mouse', (New-Object System.Text.UTF8Encoding($false)))
                        $reply = @{ success = $true; handled = $true; active = $true; source = 'cli-control'; session = [string]$activeCli.session; release_file = $releaseFile; action = 'release-mouse'; message = 'Mouse release requested for the active CLI control session.' }
                        if ($Json) { Write-Output ($reply | ConvertTo-Json -Compress) }
                        else { Write-Output $reply.message }
                        exit 0
                    }
                }
                if ($sub -eq 'stop-session') {
                    $reservaPath = Join-Path $stateRoot 'headset-reserva.json'
                    $careSessionId = $null
                    $careMode = $null
                    $careDir = $null
                    if (Test-Path -LiteralPath $reservaPath -PathType Leaf) {
                        try {
                            $resObj = Get-Content -LiteralPath $reservaPath -Raw -Encoding UTF8 | ConvertFrom-Json
                            $resId = if ($resObj -and $resObj.sessao) { [string]$resObj.sessao } else { '' }
                            if ($resId -match '^standalone-[0-9a-f]{32}$') {
                                $candidateDir = Join-Path $stateRoot $resId
                                $metaPath = Join-Path $candidateDir 'session.json'
                                if (Test-Path -LiteralPath $metaPath -PathType Leaf) {
                                    $careMeta = Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
                                    if ($careMeta -and ($careMeta.mode -in @('warmup', 'panels_on')) -and ($null -eq $careMeta.ended)) {
                                        $careSessionId = $resId
                                        $careMode = [string]$careMeta.mode
                                        $careDir = $candidateDir
                                    }
                                }
                            }
                        } catch { }
                    }
                    if ($null -ne $careSessionId) {
                        $stopReq = Join-Path $careDir 'stop.request'
                        [System.IO.File]::WriteAllText($stopReq, 'stop', (New-Object System.Text.UTF8Encoding($false)))
                        $deadline = [DateTime]::UtcNow.AddSeconds(45)
                        $cleared = $false
                        while ([DateTime]::UtcNow -lt $deadline) {
                            if (-not (Test-Path -LiteralPath $reservaPath -PathType Leaf)) {
                                $cleared = $true
                                break
                            }
                            try {
                                $curObj = Get-Content -LiteralPath $reservaPath -Raw -Encoding UTF8 | ConvertFrom-Json
                                if (-not $curObj -or [string]$curObj.sessao -ne $careSessionId) {
                                    $cleared = $true
                                    break
                                }
                            } catch { }
                            Start-Sleep -Milliseconds 250
                        }
                        if (-not $cleared) {
                            Write-FailureAndExit -Message "Stop requested for Headset Care session $careSessionId, but the reservation did not clear within 45 s. Run: pfdm.ps1 recover take-back"
                        }
                        $reply = @{ success = $true; handled = $true; active = $true; source = 'care-timed'; session = $careSessionId; mode = $careMode; action = 'stop-session'; message = "Stopped Headset Care session $careSessionId ($careMode)." }
                        if ($Json) { Write-Output ($reply | ConvertTo-Json -Compress) }
                        else { Write-Output $reply.message }
                        exit 0
                    }
                }
                if (-not (Test-Path -LiteralPath $launcherExe -PathType Leaf)) {
                    Write-FailureAndExit -Message "Manager executable not found at $launcherExe."
                }
                $flag = '--' + $sub
                $res = Invoke-JsonProcess -Executable $launcherExe -Arguments @($flag) -WorkingDir (Split-Path -Parent $launcherExe)
                if ($res.ExitCode -ne 0) {
                    $err = if ($null -ne $res.Data -and $res.Data.message) { [string]$res.Data.message } elseif ($res.Raw) { $res.Raw } else { "Failed to request $sub." }
                    Write-FailureAndExit -Message $err -RawJson $res.JsonLine -Code $res.ExitCode
                }
                if ($Json) {
                    if ($res.JsonLine) { Write-Output $res.JsonLine }
                    else { Write-Output (@{ success = $true; action = $sub; output = $res.Raw } | ConvertTo-Json -Compress) }
                } elseif ($null -ne $res.Data -and $res.Data.message) {
                    Write-Output ([string]$res.Data.message)
                } elseif ($res.Raw) {
                    Write-Output $res.Raw
                } else {
                    Write-Output "Requested $sub."
                }
                exit 0
            }
            if ($sub -eq 'take-back') {
                $resolvedMode = Resolve-PfdmMode $Mode
                $python = Resolve-PfdmPython
                $script = Join-Path $standaloneRoot 'reset_control.py'
                if (-not (Test-Path -LiteralPath $stateRoot)) { New-Item -ItemType Directory -Path $stateRoot -Force | Out-Null }
                $resultFile = Join-Path $stateRoot ('reset-cli-' + [guid]::NewGuid().ToString('N') + '.json')
                try {
                    $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--result-file', $resultFile) -WorkingDir $standaloneRoot -TransportMode $resolvedMode
                    $report = $res.Data
                    if ($null -eq $report -and (Test-Path -LiteralPath $resultFile -PathType Leaf)) {
                        try { $report = Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
                    }
                    if ($res.ExitCode -ne 0 -or $null -eq $report -or -not $report.success) {
                        $err = if ($null -ne $report -and $report.errors -and $report.errors.Count -gt 0) { ($report.errors -join '; ') } elseif ($res.Raw) { $res.Raw } else { 'Take back headset control did not complete cleanly.' }
                        Write-FailureAndExit -Message $err -RawJson $res.JsonLine -Code $(if ($res.ExitCode -ne 0) { $res.ExitCode } else { 1 })
                    }
                    if ($Json) {
                        Write-Output ($report | ConvertTo-Json -Depth 10 -Compress)
                    } else {
                        $sn = if ($report.normal_control -and $report.normal_control.identity) { [string]$report.normal_control.identity.serial } else { 'headset' }
                        Write-Output "Headset control restored on $sn."
                        if ($report.dead_reservation_cleared) { Write-Output "  Cleared stale lock: $($report.dead_reservation_cleared)" }
                    }
                    exit 0
                } finally {
                    # A successful result stays in state\: the main window reads reset-*.json to know the last session was put
                    # right, and otherwise kept asking for Take back.
                    if (-not ($null -ne $report -and $report.success)) { Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue }
                }
            }
            if ($sub -notin @('back', 'home', 'recenter', 'close-app', 'restore-box-discovery')) {
                Write-FailureAndExit -Message "Unknown recover action '$Subcommand'. Use: back, home, recenter, close-app, restore-box-discovery, stop-session, release-mouse, or take-back."
            }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'recovery.py'
            $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', $sub) -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Recovery command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            Write-Output "SOS '$sub' sent to headset $($res.Data.result.identity.serial)."
            exit 0
        }

        'advanced' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'state' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "advanced $sub"
            if ($sub -notin @('state', 'limits', 'read-home', 'profiles')) {
                Write-FailureAndExit -Message "Unknown advanced subcommand '$Subcommand'. Use: state, limits, read-home, or profiles."
            }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'advanced_cli.py'
            $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', $sub) -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Advanced query failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            if ($sub -eq 'profiles') {
                $names = @($r.names)
                if ($names.Count -eq 0) { Write-Output 'No saved advanced profiles.' }
                else { Write-Output ('Saved profiles: ' + ($names -join ', ')) }
            } elseif ($sub -eq 'read-home') {
                $gpuOut = if ($null -ne $r.gpu_max_hz -and $r.gpu_max_hz -match '^\d+$') { "$([math]::Round([double]$r.gpu_max_hz / 1000000.0)) MHz" } else { 'Unknown' }
                Write-Output "GPU max:        $gpuOut"
                # The Home reports 0x0 while the headset sleeps.
                Write-Output ("Eye resolution: " + $(if ($r.eye -and $r.eye -ne '0x0') { $r.eye } else { 'not available while the headset sleeps' }))
            } elseif ($sub -eq 'state') {
                $cpuText = if ($r.cpu_max_khz) { ((@($r.cpu_max_khz) | ForEach-Object { [string]$_ }) -join ' / ') + ' kHz' } else { 'Unknown' }
                $immText = if ($null -ne $r.immersion) { [string]$r.immersion } elseif ($r.immersion_unset) { 'not chosen yet' } else { 'Unknown' }
                $wifiText = if ($null -ne $r.wifi) {
                    if ($r.wifi.held_by_manager) {
                        $locks = if ($null -ne $r.wifi.manager_locks) { [int]$r.wifi.manager_locks } else { 1 }
                        if ($r.wifi.background_hold -and $locks -gt 1) { 'low-latency (held while Manager is open + session)' }
                        elseif ($r.wifi.background_hold) { 'low-latency (held while Manager is open)' }
                        else { 'low-latency (held by Manager session)' }
                    }
                    elseif ($r.wifi.low_latency) { 'low-latency (active)' }
                    else { 'normal' }
                } else { 'Unknown' }
                $batParts = @()
                if ($null -ne $r.battery) {
                    if ($null -ne $r.battery.level) { $batParts += "$($r.battery.level)%" }
                    if ($null -ne $r.battery.temperature_c) { $batParts += "$($r.battery.temperature_c) C" }
                    if ($null -ne $r.battery.on_external_power) { $batParts += $(if ($r.battery.on_external_power) { 'external power' } else { 'battery only' }) }
                }
                $batText = if ($batParts.Count -gt 0) { $batParts -join ', ' } else { 'Unknown' }
                Write-Output "CPU max:        $cpuText"
                Write-Output "Immersion:      $immText"
                Write-Output "Wi-Fi:          $wifiText"
                Write-Output "Battery:        $batText"
                if ($null -ne $r.ping) {
                    if ($r.ping.answered -gt 0) {
                        Write-Output "Ping:           $($r.ping.median_ms) ms median, $($r.ping.worst_one_in_ten_ms) ms worst 1-in-10 ($($r.ping.answered)/$($r.ping.sent) answered)"
                    } elseif ($r.ping.needs_wifi) {
                        Write-Output 'Ping:           needs Wi-Fi'
                    } else {
                        Write-Output "Ping:           no reply (0/$($r.ping.sent) answered)"
                    }
                }
            } elseif ($sub -eq 'limits') {
                $cpuSteps = if ($r.cpu_steps_khz) { (@($r.cpu_steps_khz) | ForEach-Object { [string]$_ }) -join ', ' } else { 'Unknown' }
                $gpuSteps = if ($r.gpu_steps_hz) { (@($r.gpu_steps_hz) | ForEach-Object { "$([math]::Round([double]$_ / 1000000.0))" }) -join ', ' } else { 'Unknown' }
                Write-Output "CPU steps (kHz): $cpuSteps"
                Write-Output "GPU steps (MHz): $gpuSteps"
                if ($null -ne $r.current) {
                    $cur = $r.current
                    $curGpu = if ($null -ne $cur.gpu_max_hz) { "$([math]::Round([double]$cur.gpu_max_hz / 1000000.0)) MHz" } else { 'Unknown' }
                    Write-Output "Saved CPU:       $($cur.cpu_max_khz) kHz (level $($cur.cpu_level))"
                    Write-Output "Saved GPU:       $curGpu (level $($cur.gpu_level))"
                    Write-Output "Saved Home:      render scale $($cur.render_scale)%, immersion $($cur.immersion)"
                    $wifiLabel = switch ([string]$cur.wifi) {
                        'normal'       { 'Normal (the headset decides)' }
                        'session'      { 'Low latency while a session is open' }
                        'session_pcvr' { 'Low latency in control and PC VR sessions' }
                        'always'       { 'Low latency whenever the Manager is open' }
                        default        { [string]$cur.wifi }
                    }
                    $queueLabel = switch ([string]$cur.picture_queue) {
                        'all'    { 'Show every picture, in order' }
                        'two'    { 'Show the two newest' }
                        'newest' { 'Show only the newest' }
                        default  { [string]$cur.picture_queue }
                    }
                    Write-Output "Saved Wi-Fi:     $wifiLabel, pause Dream Box discovery: $(if ($cur.pause_box_discovery) { 'yes' } else { 'no' })"
                    Write-Output "Saved stream:    $($cur.video_bit_rate_mbit) Mbit/s, picture queue: $queueLabel"
                }
                Write-Output 'Use -Json for full defaults and tried combinations.'
            } else {
                Write-Output ($r | ConvertTo-Json -Depth 6)
            }
            exit 0
        }

        'hub' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'status' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "hub $sub"
            if ($sub -notin @('status', 'install', 'start', 'stop', 'remove')) {
                Write-FailureAndExit -Message "Unknown hub subcommand '$Subcommand'. Use: status, install, start, stop, or remove."
            }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'hub_control.py'
            $res = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', $sub) -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'The hub command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($sub -eq 'install') {
                # Installing stops the old helper. An open Manager starts the new one within a minute; here nobody would.
                $started = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', 'start') -WorkingDir $standaloneRoot -TransportMode $resolvedMode
                if ($null -eq $started.Data -or -not $started.Data.success) {        # an open Manager may be starting it at this moment
                    $started = Invoke-JsonProcess -Executable $python -Arguments @('-B', $script, '--action', 'status') -WorkingDir $standaloneRoot -TransportMode $resolvedMode
                }
                $running = $null -ne $started.Data -and $started.Data.success -and [bool]$started.Data.result.ready
                $res.Data.result | Add-Member -NotePropertyName ready -NotePropertyValue $running -Force
                $res.JsonLine = $res.Data | ConvertTo-Json -Compress -Depth 8
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            Write-Output ("App in the headset: " + $(if ($r.installed_version) { "installed ($($r.installed_version))" } else { 'not installed' }))
            Write-Output ("Helper:             " + $(if ($r.ready) { 'running' } else { 'not running' }))
            exit 0
        }

        'logs' {
            if ([string]::IsNullOrWhiteSpace($Subcommand)) { Write-FailureAndExit -Message 'Usage: pfdm.ps1 logs <file.zip>' }
            Assert-NoExtraArgs -Context 'logs'
            $file = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Subcommand)
            $res = Invoke-JsonProcess -Executable (Resolve-PfdmPython) -Arguments @('-B', (Join-Path $standaloneRoot 'support_log.py'), '--out', $file) -WorkingDir $standaloneRoot
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'The logs were not saved.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            Write-Output "Saved: $($res.Data.result.file) ($($res.Data.result.files) files). Look through it before you send it."
            exit 0
        }

        'pcvr' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'status' } else { $Subcommand.ToLowerInvariant() }
            if ($sub -notin @('status', 'connect', 'picture', 'disconnect')) {
                Write-FailureAndExit -Message "Unknown pcvr subcommand '$Subcommand'. Use: status, connect, picture, or disconnect."
            }
            $argsList = @('-B', (Join-Path $standaloneRoot 'pcvr_cli.py'), '--action', $sub)
            if ($sub -eq 'connect') {
                Assert-NoExtraArgs -Context 'pcvr connect' -AllowTarget
                $backend = if ([string]::IsNullOrWhiteSpace($Target)) { 'steamlink' } else { $Target.ToLowerInvariant() }
                if ($backend -notin @('steamlink', 'virtualdesktop')) {
                    Write-FailureAndExit -Message "Unknown connection '$Target'. Use: steamlink or virtualdesktop."
                }
                if ($Minutes -lt 0 -or $Minutes -gt 1440) { Write-FailureAndExit -Message '-Minutes goes from 1 to 1440 (24 hours).' }
                $leftover = Get-PfdmLeftoverRefusal
                if ($leftover) { Write-FailureAndExit -Message $leftover }
                $argsList += @('--backend', $backend, '--minutes', [string]$Minutes)
                if ($VirtualControllers) { $argsList += '--virtual-controllers' }
                if (-not $Json) { Write-Output 'Connecting. This can take a few minutes the first time.' }
            } elseif ($sub -eq 'picture') {
                Assert-NoExtraArgs -Context 'pcvr picture' -AllowTarget
                if ([string]::IsNullOrWhiteSpace($Target)) { Write-FailureAndExit -Message 'Usage: pfdm.ps1 pcvr picture <file.png>' }
                $argsList += @('--file', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Target))
            } else {
                Assert-NoExtraArgs -Context "pcvr $sub"
            }
            $res = Invoke-JsonProcess -Executable (Resolve-PfdmPython) -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode (Resolve-PfdmMode $Mode)
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'The PC VR command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $r = $res.Data.result
            if ($sub -eq 'disconnect') { Write-Output ([string]$r.message); exit 0 }
            if ($sub -eq 'picture') { Write-Output ('Saved: ' + $r.file); exit 0 }
            Write-Output ('Connection:      ' + $(if ($r.connection) { "$($r.connection), $($r.phase) (opened from the $($r.opened_by))" } else { 'none' }))
            Write-Output ('Picture now:     ' + $r.picture_now + $(if ($r.why) { '. ' + $r.why } else { '' }))
            exit 0
        }

        'fixes' {
            # The same list and switches as Manager functions and fixes (StandaloneControl/workarounds.py).
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'list' } else { $Subcommand.ToLowerInvariant() }
            if ($sub -notin @('list', 'on', 'off', 'all-off', 'my-choices', 'recommended')) {
                Write-FailureAndExit -Message "Unknown fixes subcommand '$Subcommand'. Use: list, on <name>, off <name>, all-off, my-choices, or recommended."
            }
            if ($sub -in @('on', 'off')) {
                Assert-NoExtraArgs -Context "fixes $sub" -AllowTarget
                if ($Target -notmatch '^[a-z0-9_]+$') { Write-FailureAndExit -Message "Name the fix (e.g. pfdm.ps1 fixes $sub pcvr_retry); pfdm.ps1 fixes list shows the names." }
                $argsList = @('--set', $Target, $sub)
            } else {
                Assert-NoExtraArgs -Context "fixes $sub"
                $argsList = @('--' + $sub)
            }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'workarounds.py'
            $res = Invoke-JsonProcess -Executable $python -Arguments (@('-B', $script) + $argsList) -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'The fixes command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) { Write-Output $res.JsonLine; exit 0 }
            $group = ''
            foreach ($fix in $res.Data.fixes) {
                if (-not $fix.available) { continue }
                if ($fix.group -ne $group) { $group = $fix.group; Write-Output ''; Write-Output $group }
                $mark = if ($fix.on) { 'on ' } else { 'off' }
                $note = if ($fix.permanent) { '  (changes the headset for good)' } else { '' }
                Write-Output ("  [{0}] {1,-36} {2}{3}" -f $mark, $fix.name, $fix.title, $note)
            }
            if ($res.Data.left -and @($res.Data.left).Count -gt 0) { Write-Output ''; Write-Output ('Left as they are: ' + (@($res.Data.left) -join ', ')) }
            if ($res.Data.errors) { foreach ($p in $res.Data.errors.PSObject.Properties) { Write-Output ('Not done for ' + $p.Name + ': ' + ($p.Value | ConvertTo-Json -Compress)) } }
            exit 0
        }

        'uninstall' {
            # The same finding and removal as Manager -> Remove everything the Manager added
            # to this PC (StandaloneControl/pc_traces.py). It reads nothing from the headset.
            if (-not [string]::IsNullOrWhiteSpace($Subcommand)) {
                Write-FailureAndExit -Message "Unexpected argument '$Subcommand' for 'uninstall'. Usage: pfdm.ps1 uninstall [-List] [-RemoveDriver] [-AcceptOpenXrPath] [-Json]"
            }
            Assert-NoExtraArgs -Context 'uninstall'
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'pc_traces.py'
            $argsList = @('-B', $script, $(if ($List) { '--list' } else { '--remove' }))
            if ($RemoveDriver) { $argsList += '--remove-driver' }
            if ($AcceptOpenXrPath) { $argsList += '--accept-openxr-path' }
            $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'The uninstall command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            $r = $res.Data.result
            $left = (-not $List) -and ([string]$r.summary).StartsWith('Some')
            # A list only reads, so an open Manager is a note for it, not a failure.
            if ($Json) { Write-Output $res.JsonLine; if (($r.blocked -and -not $List) -or $left) { exit 1 }; exit 0 }
            Write-Output 'Remove everything the Manager added to this PC'
            foreach ($item in @($r.items)) { Write-Output ('  ' + [string]$item.line) }
            if ($r.blocked -and -not $List) { Write-Output ([string]$r.blocked); exit 1 }
            $asking = @($r.items | Where-Object { $_.ask })
            if ($asking.Count -and -not $AcceptOpenXrPath) { Write-Output ('To put the OpenXR runtime back to ' + [string]$asking[0].ask + ', run it again with -AcceptOpenXrPath.') }
            if ($List) { Write-Output ('Nothing was changed. ' + $(if ($r.blocked) { 'To remove these: ' + [string]$r.blocked } else { 'Run pfdm.ps1 uninstall without -List to remove these.' })) }
            else { Write-Output ([string]$r.summary) }
            Write-Output ([string]$r.not_touched)
            if ($left) { exit 1 }
            exit 0
        }

        'care' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'status' } else { $Subcommand.ToLowerInvariant() }
            $hasMinutes = $PSBoundParameters.ContainsKey('Minutes')
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'headset_care.py'
            if ($sub -eq 'status') {
                Assert-NoExtraArgs -Context 'care status'
                if ($hasMinutes -or $WithPanels) {
                    Write-FailureAndExit -Message "-Minutes and -WithPanels are not valid with 'care status'."
                }
                $argsList = @('-B', $script, '--action', 'status')
                if ($Offline) { $argsList += '--offline' }
            } elseif ($sub -eq 'warmup') {
                if ($Offline) { Write-FailureAndExit -Message "-Offline is only valid with 'care status'." }
                if (-not [string]::IsNullOrWhiteSpace($Target)) {
                    if ($Target -match '^-?\d+$') {
                        Write-FailureAndExit -Message "Unexpected positional argument '$Target' for 'care warmup'. Use -Minutes $Target."
                    }
                    Write-FailureAndExit -Message "Unexpected argument '$Target' for 'care warmup'. Use -Minutes N."
                }
                Assert-NoExtraArgs -Context 'care warmup' -AllowTarget
                if ($hasMinutes -and $Minutes -le 0) {
                    Write-FailureAndExit -Message 'Warm-up duration must be a positive whole number of minutes (1..10).'
                }
                $argsList = @('-B', $script, '--action', 'warmup')
                if ($hasMinutes) { $argsList += @('--minutes', [string]$Minutes) }
                if ($WithPanels) { $argsList += '--with-panels' }
            } elseif ($sub -eq 'panels-off') {
                if ($Offline) { Write-FailureAndExit -Message "-Offline is only valid with 'care status'." }
                if ($hasMinutes -or $WithPanels) { Write-FailureAndExit -Message "-Minutes and -WithPanels are not valid with 'care panels-off'." }
                Assert-NoExtraArgs -Context 'care panels-off' -AllowTarget
                $val = $Target.ToLowerInvariant()
                if ($val -notin @('on', 'off', 'true', 'false')) {
                    Write-FailureAndExit -Message "Specify 'on' or 'off' (e.g. pfdm.ps1 care panels-off on)."
                }
                $enabled = if ($val -in @('on', 'true')) { 'true' } else { 'false' }
                $argsList = @('-B', $script, '--action', 'set-panels-off', '--enabled', $enabled)
            } elseif ($sub -eq 'always-on') {
                if ($Offline) { Write-FailureAndExit -Message "-Offline is only valid with 'care status'." }
                if ($hasMinutes -or $WithPanels) { Write-FailureAndExit -Message "-Minutes and -WithPanels are not valid with 'care always-on'." }
                Assert-NoExtraArgs -Context 'care always-on' -AllowTarget
                $val = $Target.ToLowerInvariant()
                if ($val -notin @('on', 'off', 'true', 'false')) {
                    Write-FailureAndExit -Message "Specify 'on' or 'off' (e.g. pfdm.ps1 care always-on on)."
                }
                $enabled = if ($val -in @('on', 'true')) { 'true' } else { 'false' }
                $argsList = @('-B', $script, '--action', 'set-always-on', '--enabled', $enabled)
            } else {
                Write-FailureAndExit -Message "Unknown care subcommand '$Subcommand'. Use: status, warmup, panels-off or always-on."
            }
            $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Headset Care command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            $r = $res.Data.result
            $managerRunning = $null
            if ($sub -in @('always-on', 'panels-off')) {
                $managerRunning = @(Get-Process -Name 'PFDMHeadset' -ErrorAction SilentlyContinue).Count -gt 0
                $r | Add-Member -NotePropertyName 'manager_running' -NotePropertyValue $managerRunning -Force
            }
            if ($Json) {
                if ($sub -in @('always-on', 'panels-off')) {
                    Write-Output ($res.Data | ConvertTo-Json -Depth 10 -Compress)
                } else {
                    Write-Output $res.JsonLine
                }
                exit 0
            }
            if ($sub -eq 'status') {
                Write-Output "Headset Care settings:"
                Write-Output ("  Panels always off:  " + $(if ($r.config.panels_always_off) { 'Enabled' } else { 'Disabled' }))
                Write-Output ("  Overnight AlwaysOn: " + $(if ($r.config.always_on) { 'Enabled' } else { 'Disabled' }))
                if ($r.needs_attention) {
                    Write-Output "  Attention:          Overnight always-on needs attention — re-apply or retry."
                }
                Write-Output ("  Warm-up default:    $($r.config.warmup_minutes) min (OLED panels " + $(if ($r.config.warmup_with_panels) { 'ON' } else { 'OFF' }) + ")")
                if ($r.headset_reachable -and $null -ne $r.live) {
                    Write-Output ("  Front visor:        $($r.live.thermals.visor_c) C  (CPU $($r.live.thermals.cpu_c) C / GPU $($r.live.thermals.gpu_c) C)")
                    Write-Output ("  OLED panels:        $($r.live.power_mode) ($($r.live.wakefulness))")
                    Write-Output ("  Shut down in sleep: $($r.live.sleep_shutdown_s) s")
                } elseif (-not $Offline) {
                    Write-Output ("  Headset live state: Offline ($($r.live_error))")
                }
            } else {
                Write-Output ($r | ConvertTo-Json -Depth 6)
                if (($sub -in @('always-on', 'panels-off')) -and (-not $managerRunning)) {
                    Write-Output 'Note: The Manager is not open: the Wi-Fi hold and the panel guard start when you open it.'
                }
            }
            exit 0
        }

        'mirror' {
            if (-not [string]::IsNullOrWhiteSpace($Subcommand)) {
                Write-FailureAndExit -Message "Unexpected argument '$Subcommand' for 'mirror'. Usage: pfdm.ps1 mirror [-Mode Auto|WiFi|USB] ..."
            }
            Assert-NoExtraArgs -Context 'mirror'
            $leftover = Get-PfdmLeftoverRefusal
            if ($leftover) { Write-FailureAndExit -Message $leftover }
            $resolvedMode = Resolve-PfdmMode $Mode
            $mirrorScript = Join-Path $root 'Open-HeadsetMirror.ps1'
            $argsList = @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $mirrorScript,
                          '-Mode', $resolvedMode, '-Fps', [string]$Fps, '-CaptureSize', [string]$CaptureSize,
                          '-ViewMode', $ViewMode, '-TrackingMode', $TrackingMode)
            if ($HeadsetScreenOff) { $argsList += '-HeadsetScreenOff' }
            & $psExe @argsList
            exit $LASTEXITCODE
        }

        'control' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'view' } else { $Subcommand.ToLowerInvariant() }
            Assert-NoExtraArgs -Context "control $sub"
            if ($sub -notin @('view', 'cursor', 'controllers')) {
                Write-FailureAndExit -Message "Unknown control mode '$Subcommand'. Use: view, cursor, or controllers."
            }
            $leftover = Get-PfdmLeftoverRefusal
            if ($leftover) { Write-FailureAndExit -Message $leftover }
            $reservaPath = Join-Path $stateRoot 'headset-reserva.json'
            if (Test-Path -LiteralPath $reservaPath -PathType Leaf) {
                Write-FailureAndExit -Message 'The headset is in use by another session; nothing was changed.'
            }
            $resolvedMode = Resolve-PfdmMode $Mode
            $python = Resolve-PfdmPython
            $script = Join-Path $standaloneRoot 'unified_mouse.py'
            $sessionId = [guid]::NewGuid().ToString('N')
            if (-not (Test-Path -LiteralPath $stateRoot)) { New-Item -ItemType Directory -Path $stateRoot -Force | Out-Null }
            $sessionsDir = Join-Path $stateRoot 'cli-control-sessions'
            if (-not (Test-Path -LiteralPath $sessionsDir)) { New-Item -ItemType Directory -Path $sessionsDir -Force | Out-Null }
            $stopFile = Join-Path $stateRoot ('mouse-stop-' + $sessionId)
            $runFolder = Join-Path $root ('HeadsetLauncher\Mouse\runs\' + $sessionId)
            $sessionMarker = Join-Path $sessionsDir ($sessionId + '.json')
            $argsList = @('-B', $script, '--execute', '--live', '--mode', $sub,
                          '--session', $sessionId, '--stop-file', $stopFile,
                          '--max-fps', [string]$Fps, '--max-size', [string]$CaptureSize,
                          '--tracking', $TrackingMode.ToLowerInvariant())
            if ($resolvedMode -eq 'USB') { $argsList += @('--connection', 'usb') }
            if ($HeadsetScreenOff) { $argsList += '--panels-off' }
            if ($ViewMode -eq '3D') { $argsList += @('--video-view', 'half_sbs') }
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $python
            $psi.Arguments = (@($argsList | ForEach-Object { Quote-NativeArg $_ }) -join ' ')
            $psi.WorkingDirectory = $standaloneRoot
            $psi.UseShellExecute = $false
            $psi.EnvironmentVariables['PFDM_CONNECTION'] = $resolvedMode
            if ($Json) { $psi.EnvironmentVariables['PFDM_FAIL_FAST'] = '1' }
            $proc = New-Object System.Diagnostics.Process
            $proc.StartInfo = $psi
            try {
                [void]$proc.Start()
                $startTicks = 0L
                try { $startTicks = $proc.StartTime.ToUniversalTime().Ticks } catch { $startTicks = [DateTime]::UtcNow.Ticks }
                $markerObj = @{
                    session = $sessionId
                    stop_file = $stopFile
                    run_folder = $runFolder
                    pid = $proc.Id
                    start_ticks = $startTicks
                    mode = $sub
                    connection = $resolvedMode
                }
                [System.IO.File]::WriteAllText($sessionMarker, ($markerObj | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
                $proc.WaitForExit()
                $exitCode = $proc.ExitCode
                if ($Json) {
                    if ($exitCode -ne 0) {
                        $errMsg = 'Control session failed.'
                        $stPath = Join-Path $runFolder 'status.json'
                        if (Test-Path -LiteralPath $stPath -PathType Leaf) {
                            try {
                                $stObj = Get-Content -LiteralPath $stPath -Raw -Encoding UTF8 | ConvertFrom-Json
                                if ($stObj -and $stObj.error) { $errMsg = [string]$stObj.error }
                                elseif ($stObj -and $stObj.detail) { $errMsg = [string]$stObj.detail }
                            } catch { }
                        }
                        Write-FailureAndExit -Message $errMsg -Code $exitCode
                    }
                    Write-Output (@{ success = $true; session = $sessionId; mode = $sub } | ConvertTo-Json -Compress)
                }
                exit $exitCode
            } finally {
                # Only remove this invocation's own marker and stop file; never clobber another active CLI session.
                Remove-Item -LiteralPath $sessionMarker -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $stopFile -Force -ErrorAction SilentlyContinue
                $proc.Dispose()
            }
        }

        'pair' {
            $sub = if ([string]::IsNullOrWhiteSpace($Subcommand)) { 'status' } else { $Subcommand.ToLowerInvariant() }
            $python = Resolve-PfdmPython
            $pairScript = Join-Path $standaloneRoot 'wifi_pairing.py'
            $resolvedMode = Resolve-PfdmMode $Mode
            $stdinText = $null
            if ($sub -eq 'status') {
                Assert-NoExtraArgs -Context 'pair status'
                $argsList = @('-B', $pairScript, '--action', 'status')
            } elseif ($sub -eq 'usb') {
                Assert-NoExtraArgs -Context 'pair usb'
                $argsList = @('-B', $pairScript, '--action', 'pair')
                # The answers are printed only at the end, and the first time on a network the headset waits for the person.
                if (-not $Json) { Write-Host 'If the headset asks about this Wi-Fi network, put it on and choose Always allow on this network. This can take up to three minutes.' }
            } elseif ($sub -eq 'discover') {
                Assert-NoExtraArgs -Context 'pair discover'
                $argsList = @('-B', $pairScript, '--action', 'discover-pairing')
            } elseif ($sub -eq 'code') {
                if ([string]::IsNullOrWhiteSpace($Target) -or ($null -ne $ExtraArgs -and $ExtraArgs.Count -gt 1)) {
                    Write-FailureAndExit -Message 'Usage: pfdm.ps1 pair code <ip:port> [-Json] (the 6-digit code is asked for, or read from the pipeline)'
                }
                # The code goes to Python on stdin, never on a command line. An old-style third argument
                # is still accepted for scripts, but it is moved to stdin as well.
                $pairCode = if ($null -ne $ExtraArgs -and $ExtraArgs.Count -eq 1) { [string]$ExtraArgs[0] }
                            elseif (-not [string]::IsNullOrWhiteSpace($PipelineInput)) { $PipelineInput }
                            elseif ([Console]::IsInputRedirected) { [string]([Console]::In.ReadLine()) }
                            else { Read-Host -Prompt 'Wi-Fi pairing code shown on the headset (6 digits)' }
                $argsList = @('-B', $pairScript, '--action', 'pair-code', '--endpoint', $Target, '--code-stdin')
                if ($null -eq $pairCode) { $pairCode = '' }
                $stdinText = ($pairCode.Trim() + "`n")
            } else {
                Write-FailureAndExit -Message "Unknown pair subcommand '$Subcommand'. Use: status, usb, discover or code."
            }
            $res = Invoke-JsonProcess -Executable $python -Arguments $argsList -WorkingDir $standaloneRoot -TransportMode $resolvedMode -StdinText $stdinText
            if ($res.ExitCode -ne 0 -or $null -eq $res.Data -or -not $res.Data.success) {
                $err = if ($null -ne $res.Data -and $res.Data.error) { [string]$res.Data.error } elseif ($res.Raw) { $res.Raw } else { 'Wi-Fi pairing command failed.' }
                Write-FailureAndExit -Message $err -RawJson $res.JsonLine
            }
            if ($Json) {
                Write-Output $res.JsonLine
                exit 0
            }
            $r = $res.Data.result
            if ($r.message) { Write-Output ([string]$r.message) }
            else { Write-Output ($r | ConvertTo-Json -Depth 6) }
            exit 0
        }

        default {
            Write-FailureAndExit -Message "Unknown command '$Command'. Run 'pfdm.ps1 --help' to see available commands."
        }
    }
} catch {
    Write-FailureAndExit -Message $_.Exception.Message
}
