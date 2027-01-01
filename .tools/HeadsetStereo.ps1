# Windows PowerShell 5.1 compatible. Loading this file starts no process.

function ConvertTo-HeadsetStereoNativeArguments {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string[]]$ArgumentList)

    $quotedArguments = foreach ($argument in $ArgumentList) {
        if ($argument -ne '' -and $argument -notmatch '[\s"]') { $argument }
        else {
            $escaped = [regex]::Replace($argument, '(\\*)"', '$1$1\"')
            $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
            '"' + $escaped + '"'
        }
    }
    return ($quotedArguments -join ' ')
}

function Get-HeadsetStereoFilter {
    param(
        [Parameter(Mandatory = $true)][ValidateRange(2, 16384)][int]$EyeWidth,
        [Parameter(Mandatory = $true)][ValidateRange(2, 16384)][int]$EyeHeight,
        # Fraction of each upright eye removed on its outer side so that the main content has ~zero parallax
        # on the monitor. The headset eyes are rendered around each lens centre: shown as they are, the right
        # eye content sat ~10% of the eye width left of the left eye (DeoVR), and the 3D monitor showed
        # that parallax as a ghost next to every object. 0.10 left ~7 px of disparity.
        [ValidateRange(0.0, 0.3)][double]$Convergence = 0.10
    )

    # The native eyes are turned counterclockwise, then fitted into independent
    # 16:9 canvases BEFORE horizontal compression. Reset SAR after compression:
    # the resulting 1920x1080 frame deliberately carries anamorphic Half SBS.
    $uprightAspect = [double]$EyeHeight * (1.0 - $Convergence) / [double]$EyeWidth
    if ($uprightAspect -gt (1920.0 / 1080.0)) {
        $fitWidth = 1920
        $fitHeight = [Math]::Max(2, [int]([Math]::Floor(1920.0 / $uprightAspect / 2.0) * 2))
    }
    else {
        $fitHeight = 1080
        $fitWidth = [Math]::Max(2, [int]([Math]::Floor(1080.0 * $uprightAspect / 2.0) * 2))
    }
    # One scaling step per eye, straight to its Half SBS width (two bilinear steps softened the edges).
    $halfWidth = [Math]::Max(2, [int]([Math]::Floor($fitWidth / 4.0) * 2))
    $keep = (1.0 - $Convergence).ToString('0.####', [Globalization.CultureInfo]::InvariantCulture)
    $cut = $Convergence.ToString('0.####', [Globalization.CultureInfo]::InvariantCulture)
    $eyeScale = 'scale={0}:{1}:flags=lanczos,setsar=1,pad=960:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1' -f $halfWidth, $fitHeight
    $leftEye = 'transpose=cclock,crop=trunc(iw*{0}/2)*2:ih:trunc(iw*{1}/2)*2:0,{2}' -f $keep, $cut, $eyeScale
    $rightEye = 'transpose=cclock,crop=trunc(iw*{0}/2)*2:ih:0:0,{1}' -f $keep, $eyeScale

    # Use the encoded dimensions for the split, so scrcpy --max-size may reduce
    # the source without invalidating the native eye geometry supplied above.
    return ('[in]split=2[rawLeft][rawRight];' +
        '[rawLeft]crop=iw/2:ih:0:0,' + $leftEye + '[left];' +
        '[rawRight]crop=iw/2:ih:iw/2:0,' + $rightEye + '[right];' +
        # setpts=0: show each frame as soon as it is decoded. With the stream timestamps a backlog formed at start-up
        # (Wi-Fi, connection) stayed forever: 320 to 490 ms between runs, stable within each run (clock test).
        '[left][right]hstack=inputs=2,setsar=1,setpts=0[out]')
}

function Start-HeadsetStereoView {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string[]]$CaptureArguments,
        [Parameter(Mandatory = $true)][string]$ScrcpyPath,
        [Parameter(Mandatory = $true)][string]$LogFolder,
        [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+$')][string]$LogStamp,
        [Parameter(Mandatory = $true)][string]$WindowTitle,
        [Parameter(Mandatory = $true)][ValidateRange(2, 16384)][int]$EyeWidth,
        [Parameter(Mandatory = $true)][ValidateRange(2, 16384)][int]$EyeHeight,
        [scriptblock]$SessionCheck
    )

    $captureProcess = $null
    $viewerProcess = $null
    $pipe = $null
    $viewerErrorStream = $null
    $viewerErrorTask = $null
    $connectTask = $null
    $pumpTask = $null

    try {
        foreach ($argument in $CaptureArguments) {
            if ($argument -match '^(--crop|--display-orientation|--capture-orientation|--orientation|--angle|--record|--record-format|--window-title|--window-x|--window-y|--window-width|--window-height|--no-window|--no-playback|--no-video-playback)(=|$)' -or $argument -eq '-r') {
                throw '3D capture arguments must not include crop, rotation, recording or window options.'
            }
        }
        if ($null -ne $SessionCheck) { & $SessionCheck }
        $scrcpyCommand = Get-Command -Name $ScrcpyPath -CommandType Application -ErrorAction Stop | Select-Object -First 1
        $ownFfplay = Join-Path $PSScriptRoot 'ffmpeg\bin\ffplay.exe'
        $ffplayCommand = Get-Command -Name $(if (Test-Path -LiteralPath $ownFfplay) { $ownFfplay } else { 'ffplay.exe' }) -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $ffplayCommand) { throw 'The 3D view needs FFmpeg, which is not on this PC yet. Open the Manager, press the "Start mirroring" button and choose Yes to download it.' }
        $scrcpyExecutable = $scrcpyCommand.Source
        $ffplayExecutable = $ffplayCommand.Source
        if (-not (Test-Path -LiteralPath $LogFolder -PathType Container)) {
            New-Item -ItemType Directory -Path $LogFolder -Force -ErrorAction Stop | Out-Null
        }
        if ($null -ne $SessionCheck) { & $SessionCheck }
        $stdoutPath = Join-Path $LogFolder ("scrcpy-stereo-$LogStamp.out.log")
        $stderrPath = Join-Path $LogFolder ("scrcpy-stereo-$LogStamp.err.log")
        $viewerErrorPath = Join-Path $LogFolder ("ffplay-stereo-$LogStamp.err.log")
        $videoFilter = Get-HeadsetStereoFilter -EyeWidth $EyeWidth -EyeHeight $EyeHeight

        # scrcpy 5.0.1 prefixes recorder destinations with file:, so a tcp://
        # recorder URL cannot work. A Windows named pipe is a file destination;
        # this server relays its Matroska bytes into ffplay's redirected stdin.
        $pipeName = 'PFDM-Stereo-' + [Guid]::NewGuid().ToString('N')
        $pipePath = '\\.\pipe\' + $pipeName
        $pipe = [System.IO.Pipes.NamedPipeServerStream]::new(
            $pipeName, [System.IO.Pipes.PipeDirection]::In, 1,
            [System.IO.Pipes.PipeTransmissionMode]::Byte,
            [System.IO.Pipes.PipeOptions]::Asynchronous, 65536, 65536)
        $connectTask = $pipe.WaitForConnectionAsync()

        $viewerArguments = @(
            '-hide_banner', '-loglevel', 'warning', '-nostats',
            '-an', '-sn', '-autoexit', '-framedrop', '-sync', 'video',
            '-flags', 'low_delay', '-fflags', 'nobuffer', '-probesize', '32768', '-analyzeduration', '1',
            '-f', 'matroska', '-vf', $videoFilter,
            '-window_title', $WindowTitle, '-x', '1280', '-y', '720',
            '-i', 'pipe:0'
        )
        $viewerStart = New-Object System.Diagnostics.ProcessStartInfo
        $viewerStart.FileName = $ffplayExecutable
        $viewerStart.Arguments = ConvertTo-HeadsetStereoNativeArguments -ArgumentList $viewerArguments
        $viewerStart.WorkingDirectory = Split-Path -Parent $ffplayExecutable
        $viewerStart.UseShellExecute = $false
        $viewerStart.CreateNoWindow = $true
        $viewerStart.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $viewerStart.RedirectStandardInput = $true
        $viewerStart.RedirectStandardError = $true
        $viewerProcess = New-Object System.Diagnostics.Process
        $viewerProcess.StartInfo = $viewerStart
        $viewerErrorStream = [System.IO.FileStream]::new(
            $viewerErrorPath, [System.IO.FileMode]::Create,
            [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite, 1, $true)
        if ($null -ne $SessionCheck) { & $SessionCheck }
        if (-not $viewerProcess.Start()) { throw 'Could not start the ffplay 3D viewer.' }
        $viewerErrorTask = $viewerProcess.StandardError.BaseStream.CopyToAsync($viewerErrorStream)

        $recordArguments = @($CaptureArguments) + @('--no-window', '--record-format=mkv', ('--record=' + $pipePath))
        if ($null -ne $SessionCheck) { & $SessionCheck }
        $captureProcess = Start-Process -FilePath $scrcpyExecutable `
            -ArgumentList (ConvertTo-HeadsetStereoNativeArguments -ArgumentList $recordArguments) `
            -WorkingDirectory (Split-Path -Parent $scrcpyExecutable) `
            -WindowStyle Hidden -RedirectStandardOutput $stdoutPath `
            -RedirectStandardError $stderrPath -PassThru -ErrorAction Stop

        $startupClock = [System.Diagnostics.Stopwatch]::StartNew()
        while (-not $connectTask.Wait(100)) {
            if ($null -ne $SessionCheck) { & $SessionCheck }
            $captureProcess.Refresh()
            $viewerProcess.Refresh()
            if ($captureProcess.HasExited) {
                throw "3D capture ended before opening the pipe. See $stderrPath"
            }
            if ($viewerProcess.HasExited) {
                throw "The 3D viewer ended before receiving the image. See $viewerErrorPath"
            }
            if ($startupClock.ElapsedMilliseconds -ge 15000) {
                throw "3D capture did not open the pipe within 15 seconds. See $stderrPath"
            }
        }
        if ($null -ne $SessionCheck) { & $SessionCheck }
        $startupClock.Stop()
        $pumpTask = $pipe.CopyToAsync($viewerProcess.StandardInput.BaseStream, 65536)

        # The caller owns these resources after a successful return. Its finally
        # must kill/wait for its two processes, dispose Pipe and the stdin stream,
        # wait briefly for ViewerErrorTask, then dispose ViewerErrorStream.
        return [PSCustomObject]@{
            CaptureProcess = $captureProcess
            ViewerProcess = $viewerProcess
            StdoutPath = $stdoutPath
            StderrPath = $stderrPath
            ViewerErrorPath = $viewerErrorPath
            Pipe = $pipe
            PumpTask = $pumpTask
            ConnectTask = $connectTask
            ViewerErrorTask = $viewerErrorTask
            ViewerErrorStream = $viewerErrorStream
            Filter = $videoFilter
            Format = 'HSBS'
            OutputWidth = 1920
            OutputHeight = 1080
        }
    }
    catch {
        # Never leave an ffplay window or capture owned by this failed start.
        foreach ($ownedProcess in @($captureProcess, $viewerProcess)) {
            if ($null -ne $ownedProcess) {
                try {
                    $ownedProcess.Refresh()
                    if (-not $ownedProcess.HasExited) { $ownedProcess.Kill() }
                    $null = $ownedProcess.WaitForExit(1500)
                }
                catch { }
            }
        }
        if ($null -ne $pipe) { try { $pipe.Dispose() } catch { } }
        if ($null -ne $viewerErrorTask) { try { $null = $viewerErrorTask.Wait(1500) } catch { } }
        if ($null -ne $viewerErrorStream) { try { $viewerErrorStream.Dispose() } catch { } }
        foreach ($ownedProcess in @($captureProcess, $viewerProcess)) {
            if ($null -ne $ownedProcess) { try { $ownedProcess.Dispose() } catch { } }
        }
        throw
    }
}
