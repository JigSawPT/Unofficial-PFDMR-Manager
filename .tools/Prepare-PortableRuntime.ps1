param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [switch]$Offline
)
# Pure extraction: no installer, pip, registry, PATH, driver or device changes.
# JSON lines are intended for the first-use guide's progress callback.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Set by other programs on some PCs: Java writes a line about them that Windows PowerShell takes for a failure, and
# Python would look for its library elsewhere. Cleared for this process only, never in Windows.
foreach ($name in 'PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP', 'PYTHONSAFEPATH', 'TCL_LIBRARY', 'TK_LIBRARY', 'JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS') {
    [Environment]::SetEnvironmentVariable($name, $null, 'Process')
}

# With 'Stop', the first line Python writes about an error ends the preparation, and that line never says what went wrong.
function Invoke-PortablePythonCheck($Python, $Check) {
    $ErrorActionPreference = 'Continue'
    & $Python -E -s -B -c $Check 2>&1 | ForEach-Object { "$_" } | Where-Object { $_.Trim() }
}

function Write-PortableProgress($Stage, $Name, $Completed, $Total, $Bytes = 0) {
    $line = [ordered]@{stage=$Stage; name=$Name; completed=$Completed; total=$Total; bytes=$Bytes} |
        ConvertTo-Json -Compress
    [Console]::Out.WriteLine($line)
}

function Resolve-PortablePath([string]$Base, [string]$Relative) {
    if ([string]::IsNullOrWhiteSpace($Relative) -or [IO.Path]::IsPathRooted($Relative) -or
        $Relative.Contains(':') -or $Relative -match '(^|[\\/])\.\.([\\/]|$)') {
        throw ('Unsafe portable path: ' + $Relative)
    }
    $baseFull = [IO.Path]::GetFullPath($Base).TrimEnd('\', '/')
    $full = [IO.Path]::GetFullPath((Join-Path $baseFull $Relative))
    if (-not $full.StartsWith($baseFull + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw ('Path leaves the application folder: ' + $Relative)
    }
    # Reject junctions/symlinks in every existing component, including the target.
    $part = $full
    while ($part.Length -ge $baseFull.Length) {
        if (Test-Path -LiteralPath $part) {
            $item = Get-Item -LiteralPath $part -Force
            # Only a real link: OneDrive puts the same mark on every folder and file it keeps, and Documents and the Desktop
            # are usually there.
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $item.LinkType -in 'Junction', 'SymbolicLink') {
                throw ('Portable paths cannot cross a link: ' + $part)
            }
        }
        if ($part -eq $baseFull) { break }
        $part = [IO.Path]::GetDirectoryName($part)
    }
    return $full
}

function Get-PortableHash([string]$Path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-', '').ToLowerInvariant() }
    finally { $stream.Dispose(); $algorithm.Dispose() }
}

function Assert-PortableManifest($Manifest, [string]$Base) {
    if ($Manifest.schema -ne 1 -or $Manifest.platform -ne 'windows-x64' -or -not $Manifest.archives) {
        throw 'Unsupported portable runtime manifest.'
    }
    $names = @{}
    foreach ($item in $Manifest.archives) {
        if ($item.name -notmatch '^[a-z][a-z0-9-]*$' -or $names.ContainsKey($item.name) -or
            $item.version -notmatch '^[0-9][a-zA-Z0-9.+_-]*$' -or $item.sha256 -notmatch '^[a-f0-9]{64}$') {
            throw 'Invalid or duplicate portable archive identity.'
        }
        $names[$item.name] = $true
        if ($item.cache_name -and $item.cache_name -notmatch '^[a-z][a-z0-9.+_-]*$') { throw 'Invalid portable cache name.' }
        $uri = [Uri]$item.url
        $official = $uri.Scheme -eq 'https' -and -not $uri.UserInfo -and -not $uri.Query -and -not $uri.Fragment -and (
            ($uri.Host -eq 'www.python.org' -and $uri.AbsolutePath.StartsWith('/ftp/python/')) -or
            ($uri.Host -eq 'files.pythonhosted.org' -and $uri.AbsolutePath.StartsWith('/packages/')) -or
            ($uri.Host -eq 'dl.google.com' -and $uri.AbsolutePath.StartsWith('/android/repository/')) -or
            ($uri.Host -eq 'www.gyan.dev' -and $uri.AbsolutePath.StartsWith('/ffmpeg/builds/packages/')) -or
            ($uri.Host -eq 'github.com' -and ($uri.AbsolutePath.StartsWith('/Genymobile/scrcpy/releases/download/') -or
                $uri.AbsolutePath.StartsWith('/adoptium/temurin17-binaries/releases/download/'))))
        if (-not $official) { throw ('Not an official archive URL: ' + $item.url) }
        if ($item.destination -notmatch '^\.tools/') { throw 'Runtime destinations must be inside .tools.' }
        $null = Resolve-PortablePath $Base $item.destination
        if (-not $item.required) { throw ('Missing required-file list: ' + $item.name) }
        foreach ($relative in @($item.required) + @($item.include)) {
            if ($relative) { $null = Resolve-PortablePath (Join-Path $Base '.tools') $relative }
        }
        if ($item.prefix) { $null = Resolve-PortablePath (Join-Path $Base '.tools') $item.prefix.TrimEnd('/') }
    }
}

function Test-PortableInstalled($Base, $Item, $Receipt) {
    if (-not $Receipt -or $Receipt.name -ne $Item.name -or $Receipt.sha256 -ne $Item.sha256 -or
        $Receipt.version -ne $Item.version -or -not $Receipt.files) {
        return $false
    }
    $seen = @{}
    foreach ($file in $Receipt.files) {
        if (-not $file.path.StartsWith($Item.destination + '/', [StringComparison]::Ordinal) -or $seen.ContainsKey($file.path)) {
            return $false
        }
        $seen[$file.path] = $true
        $path = Resolve-PortablePath $Base $file.path
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or
            (Get-Item -LiteralPath $path).Length -ne $file.bytes -or (Get-PortableHash $path) -ne $file.sha256) {
            return $false
        }
    }
    foreach ($required in $Item.required) {
        if (-not $seen.ContainsKey($Item.destination + '/' + $required)) {
            return $false
        }
    }
    return $true
}

function Expand-PortableArchive([string]$Archive, [string]$Stage, $Item) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $entries = @()
        $names = @{}
        # Validate every entry, including entries not selected for extraction.
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName.Replace('\', '/')
            $null = Resolve-PortablePath $Stage $name.TrimEnd('/')
            if ((([int64]$entry.ExternalAttributes -shr 16) -band 61440) -eq 40960) { throw 'Archive links are not supported.' }
            if ($name.EndsWith('/')) { continue }
            if ($Item.prefix) {
                if (-not $name.StartsWith($Item.prefix, [StringComparison]::Ordinal)) { continue }
                $name = $name.Substring($Item.prefix.Length)
            }
            if ($Item.include -and $name -cnotin $Item.include) { continue }
            if ($names.ContainsKey($name)) { throw ('Duplicate archive target: ' + $name) }
            $names[$name] = $true
            $entries += ,@($entry, $name)
        }
        foreach ($required in $Item.required) {
            if (-not $names.ContainsKey($required)) { throw ('Archive is missing expected file: ' + $required) }
        }
        foreach ($pair in $entries) {
            $path = Resolve-PortablePath $Stage $pair[1]
            $null = New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($path))
            $source = $pair[0].Open()
            $output = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try { $source.CopyTo($output) } finally { $output.Dispose(); $source.Dispose() }
        }
    } finally { $zip.Dispose() }
}

# The components marked download_on_first_use in portable-runtime.json (PyAV, FFmpeg and Android APK tools) are not in the
# offline package: PyAV and FFmpeg are GPL programs and apk-tools come from Google under the Android SDK terms. They come
# from their own publishers, with the same pinned hash and the same code as the rest, on first setup or first use. This needs internet once.
function Get-PortableFirstUseDownloadText($Item, [string]$Reason) {
    return ('Could not download ' + $Item.name + ' (' + $Reason + '). It is not in this package: it is downloaded once from its publisher, ' +
        'so this PC needs internet once. Connect, then press the "Prepare tools" button again; or tick "Work offline" to open the Manager without it for now.')
}

function Test-PortableArchiveCached([string]$Base, $Item) {
    $cacheName = if ($Item.cache_name) { $Item.cache_name } else { $Item.name + '-' + $Item.version }
    $cache = Resolve-PortablePath $Base ('.tools/portable-cache/' + $cacheName + '.zip')
    return ((Test-Path -LiteralPath $cache -PathType Leaf) -and (Get-PortableHash $cache) -eq $Item.sha256)
}

# Working offline, a first-use component that is not already in the cache is skipped, not an error.
function Test-PortableSkipOffline([string]$Base, $Item, [switch]$NoNetwork) {
    return ([bool]$Item.download_on_first_use -and $NoNetwork.IsPresent -and -not (Test-PortableArchiveCached $Base $Item))
}

# A publisher's server can refuse one request and serve the next: www.gyan.dev answered
# 503 to the first one or two requests for FFmpeg, then 200, several times in a row. So a failed download is tried
# again a few times, a few seconds apart, before the person is told; the file is checked by its hash either way.
$script:PortableDownloadPauses = @(3, 8, 15)

function Set-PortableDownloadDefaults {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor ([Net.SecurityProtocolType]12288)
    } catch {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    }
    if ([Net.WebRequest]::DefaultWebProxy) { [Net.WebRequest]::DefaultWebProxy.Credentials = [Net.CredentialCache]::DefaultCredentials }
}

function Receive-PortableArchive([string]$Url, [string]$Destination) {
    Set-PortableDownloadDefaults
    $attempt = 0
    while ($true) {
        try { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Destination; return }
        catch {
            if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Force }
            if ($attempt -ge $script:PortableDownloadPauses.Count -or -not (Test-PortableDownloadRetryable $_.Exception)) { throw }
            Start-Sleep -Seconds $script:PortableDownloadPauses[$attempt]
            $attempt++
        }
    }
}

# www.gyan.dev can refuse FFmpeg even after the tries above. Gyan
# publishes the same file (same size and SHA-256, checked as always) in its GitHub releases, so that copy is tried next.
# Keyed by the archive's SHA-256: a second source only ever stands in for those exact bytes.
$script:PortableMirrors = @{
    '60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba' = @('https://github.com/GyanD/codexffmpeg/releases/download/9.0.2/ffmpeg-9.0.2-essentials_build.zip')
}

function Receive-PortableArchiveFromSources($Item, [string]$Destination) {
    $first = $null
    foreach ($source in @($Item.url) + @($script:PortableMirrors[[string]$Item.sha256] | Where-Object { $_ })) {
        try {
            Receive-PortableArchive $source $Destination
            if ((Get-PortableHash $Destination) -eq $Item.sha256) { return }
            Remove-Item -LiteralPath $Destination -Force
            if (-not $first) { $first = 'Download checksum mismatch: ' + $Item.name }
        }
        catch { if (-not $first) { $first = $_ } }
    }
    throw $first
}

# Worth another try: a server or gateway that is busy (408, 429, 500, 502, 503, 504), a timeout or a dropped connection.
# A wrong address, a missing file (404) or no network at all (the name does not resolve) fail at once.
function Test-PortableDownloadRetryable($Exception) {
    $current = $Exception
    while ($null -ne $current) {
        if ($current -is [Net.WebException]) {
            if ($current.Response -and $current.Response.StatusCode) { return ([int]$current.Response.StatusCode) -in 408, 429, 500, 502, 503, 504 }
            return $current.Status -in [Net.WebExceptionStatus]::Timeout, [Net.WebExceptionStatus]::ConnectionClosed,
                [Net.WebExceptionStatus]::ConnectFailure, [Net.WebExceptionStatus]::ReceiveFailure,
                [Net.WebExceptionStatus]::KeepAliveFailure, [Net.WebExceptionStatus]::PipelineFailure,
                [Net.WebExceptionStatus]::SendFailure
        }
        $current = $current.InnerException
    }
    return $false
}

# Upgrades from platform-tools 37.0.1 already have the exact three binaries from scrcpy 5.0.1.
# Check the installed bytes against the archive's file hashes, independent of any previous receipt.
$script:ScrcpyAdbHashes = [pscustomobject]@{
    'adb.exe' = 'b4a6b455702684652cccf7b46258b29e653538904359a58fd4931cf3ef286b3f'
    'AdbWinApi.dll' = 'c1d653030b4bde65d3e07e4d0b0979e17be56df1436cdd15528630f27808050d'
    'AdbWinUsbApi.dll' = '0710e894d9b40f71a670c13c694079d564c92c1279da382cfe4850983aaebe1b'
}

function Get-PortableAdbReceipt($Base, $Item) {
    if ($Item.name -ne 'adb' -or $Item.sha256 -ne 'b12a2c4ee8be317422451fc7dcf8ee20a71b5ea7ef9ad73ddd825a25316227a5' -or
        $Item.version -ne '37.0.1' -or $Item.destination -ne '.tools/android/platform-tools') { return }
    $files = @()
    foreach ($pin in $script:ScrcpyAdbHashes.PSObject.Properties) {
        $relative = $Item.destination + '/' + $pin.Name
        $path = Resolve-PortablePath $Base $relative
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or (Get-PortableHash $path) -ne $pin.Value) { return }
        $files += [ordered]@{path=$relative; bytes=(Get-Item -LiteralPath $path).Length; sha256=$pin.Value}
    }
    return [ordered]@{name=$Item.name; version=$Item.version; sha256=$Item.sha256; files=$files}
}

# $Previous: the receipt of the version of this component already in the folder; $Others: the receipts of the other components.
function Install-PortableArchive([string]$Base, $Item, [switch]$NoNetwork, $Previous, $Others) {
    # A component taken from another component's archive names that archive's cache file, so it is downloaded once.
    $cacheName = if ($Item.cache_name) { $Item.cache_name } else { $Item.name + '-' + $Item.version }
    $cache = Resolve-PortablePath $Base ('.tools/portable-cache/' + $cacheName + '.zip')
    $null = New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($cache))
    if (-not (Test-Path -LiteralPath $cache -PathType Leaf) -or (Get-PortableHash $cache) -ne $Item.sha256) {
        $installed = Get-PortableAdbReceipt $Base $Item
        if ($installed) { return $installed }
        # Plain words: Work offline ticked in the small package, which has no tools inside yet.
        if ($NoNetwork) { throw ($Item.name + ' is not available offline: it is not in this folder yet. Untick Work offline and connect this PC to the internet to download it, or use the offline package, which has it inside.') }
        $download = $cache + '.' + [Guid]::NewGuid().ToString('N') + '.download'
        try {
            Write-PortableProgress 'download' $Item.name 0 1
            try { Receive-PortableArchiveFromSources $Item $download }
            catch {
                # A component that is not in the offline package is fetched on first use: say what it needs.
                if ($Item.download_on_first_use) { throw (Get-PortableFirstUseDownloadText $Item $_.Exception.Message) }
                throw
            }
            if ((Get-PortableHash $download) -ne $Item.sha256) { throw ('Download checksum mismatch: ' + $Item.name) }
            if (Test-Path -LiteralPath $cache) { Remove-Item -LiteralPath $cache }
            [IO.File]::Move($download, $cache)
        } finally { if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download } }
    }
    $stageRelative = '.tools/portable-stage/' + [Guid]::NewGuid().ToString('N')
    $stage = Resolve-PortablePath $Base $stageRelative
    $null = New-Item -ItemType Directory -Path $stage
    try {
        Write-PortableProgress 'extract' $Item.name 0 1
        Expand-PortableArchive $cache $stage $Item
        $destination = Resolve-PortablePath $Base $Item.destination
        $files = @()
        # A new version of the Manager can bring a new version of a component. Files that are still as the Manager put them
        # give way to the new ones; anything else in the way is not lost, it is kept in .tools/portable-kept.
        $ours = @{}
        foreach ($file in @($Previous.files)) { if ($file) { $ours[$file.path] = $file.sha256 } }
        $aside = @()
        foreach ($file in Get-ChildItem -LiteralPath $stage -File -Recurse) {
            $relative = $file.FullName.Substring($stage.Length + 1).Replace('\', '/')
            $target = Resolve-PortablePath $destination $relative
            $hash = Get-PortableHash $file.FullName
            $path = $Item.destination + '/' + $relative
            if (Test-Path -LiteralPath $target) {
                if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
                    throw ('A folder is where a file has to be; use a new application folder: ' + $target)
                }
                $found = Get-PortableHash $target
                if ($found -ne $hash) { $aside += [pscustomobject]@{path=$path; ours=($ours[$path] -eq $found)} }
            }
            $files += [ordered]@{path=$path; bytes=$file.Length; sha256=$hash}
        }
        # What the older version had and the new one does not. A file of another component stays.
        $wanted = @{}
        foreach ($file in $files) { $wanted[$file.path] = $true }
        foreach ($receipt in @($Others)) { foreach ($file in @($receipt.files)) { if ($file) { $wanted[$file.path] = $true } } }
        foreach ($path in @($ours.Keys)) {
            if ($wanted.ContainsKey($path)) { continue }
            $target = Resolve-PortablePath $Base $path
            if ((Test-Path -LiteralPath $target -PathType Leaf) -and (Get-PortableHash $target) -eq $ours[$path]) {
                $aside += [pscustomobject]@{path=$path; ours=$true}
            }
        }
        # Everything is checked before the first installed file is written; a failure puts back what was there.
        Move-PortableFiles $Base $stage $Item $files $aside
        return [ordered]@{name=$Item.name; version=$Item.version; sha256=$Item.sha256; files=$files}
    } finally {
        $checkedStage = Resolve-PortablePath $Base $stageRelative
        if (Test-Path -LiteralPath $checkedStage) { Remove-Item -LiteralPath $checkedStage -Recurse -Force }
        # The folder that held it goes too when nothing else is in it: a failed preparation left
        # .tools/portable-stage behind, empty. A preparation running beside this one keeps its own folder in it, and then it stays.
        $stageFolder = Resolve-PortablePath $Base '.tools/portable-stage'
        try { if (Test-Path -LiteralPath $stageFolder -PathType Container) { [IO.Directory]::Delete($stageFolder) } } catch [IO.IOException] { }
    }
}

function Move-PortableFiles([string]$Base, [string]$Stage, $Item, $Files, $Aside) {
    $id = [Guid]::NewGuid().ToString('N').Substring(0, 12)
    $old = '.tools/portable-old/' + $id
    $kept = '.tools/portable-kept/' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + $id
    $moved = @()
    $placed = @()
    $list = @()
    try {
        foreach ($entry in $Aside) {
            # Renamed inside the same folder, which Windows allows even for a program that is running.
            $folder = if ($entry.ours) { $old } else { $kept }
            $from = Resolve-PortablePath $Base $entry.path
            $name = '{0:d4}-{1}' -f $moved.Count, [IO.Path]::GetFileName($from)
            $null = New-Item -ItemType Directory -Force -Path (Resolve-PortablePath $Base $folder)
            $to = Resolve-PortablePath $Base ($folder + '/' + $name)
            [IO.File]::Move($from, $to)
            $moved += [pscustomobject]@{from=$from; to=$to}
            if (-not $entry.ours) { $list += ($name + '  ' + $entry.path) }
        }
        foreach ($file in $Files) {
            $target = Resolve-PortablePath $Base $file.path
            if (Test-Path -LiteralPath $target) { continue }
            $relative = $file.path.Substring($Item.destination.Length + 1)
            $null = New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($target))
            [IO.File]::Move((Resolve-PortablePath $Stage $relative), $target)
            $placed += $target
        }
        if ($list) { [IO.File]::WriteAllLines((Resolve-PortablePath $Base ($kept + '/where-they-were.txt')), [string[]]$list) }
    } catch {
        foreach ($target in $placed) { [IO.File]::Delete($target) }
        foreach ($entry in $moved) { [IO.File]::Move($entry.to, $entry.from) }
        Remove-PortableEmptyFolders $Base @($old, $kept)
        throw
    }
    $left = @($moved | ForEach-Object { [IO.Path]::GetDirectoryName($_.from).Substring([IO.Path]::GetFullPath($Base).TrimEnd('\', '/').Length + 1) } | Sort-Object -Unique)
    Remove-PortableOld $Base
    Remove-PortableEmptyFolders $Base $left
}

# The files an update replaced. One that is still running cannot be deleted yet: it goes at the next preparation.
function Remove-PortableOld([string]$Base) {
    $folder = Resolve-PortablePath $Base '.tools/portable-old'
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) { return }
    foreach ($file in @(Get-ChildItem -LiteralPath $folder -File -Recurse)) {
        try { $file.IsReadOnly = $false; $file.Delete() } catch [IO.IOException] { } catch [UnauthorizedAccessException] { }
    }
    Remove-PortableEmptyFolders $Base @(Get-ChildItem -LiteralPath $folder -Directory | ForEach-Object { '.tools/portable-old/' + $_.Name })
}

# Each folder and those above it, up to .tools, while they are empty.
function Remove-PortableEmptyFolders([string]$Base, $Folders) {
    $stop = Resolve-PortablePath $Base '.tools'
    foreach ($relative in @($Folders)) {
        if (-not $relative) { continue }
        $folder = Resolve-PortablePath $Base $relative
        while ($folder.Length -gt $stop.Length -and $folder.StartsWith($stop, [StringComparison]::OrdinalIgnoreCase)) {
            if (Test-Path -LiteralPath $folder -PathType Container) {
                if (@([IO.Directory]::GetFileSystemEntries($folder)).Count) { break }
                try { [IO.Directory]::Delete($folder) } catch [IO.IOException] { break }
            }
            $folder = [IO.Path]::GetDirectoryName($folder)
        }
    }
}

function Save-PortableState([string]$Base, $State) {
    $path = Resolve-PortablePath $Base '.tools/portable-runtime-state.json'
    $temporary = $path + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    $previous = $path + '.' + [Guid]::NewGuid().ToString('N') + '.previous'
    try {
        [IO.File]::WriteAllText($temporary, ($State | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
        if (Test-Path -LiteralPath $path) { [IO.File]::Replace($temporary, $path, $previous) }
        else { [IO.File]::Move($temporary, $path) }
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary }
        if (Test-Path -LiteralPath $previous) { Remove-Item -LiteralPath $previous }
    }
}

# Separate from the archives above: the .NET 8 Desktop Runtime is a Windows component, not an
# app-local tool. The JSON text matches .tools/build_portable.py (DOTNET_DESKTOP_JSON).
$script:DotNetDesktopSpec = '{"version":"8.0.34","file":"windowsdesktop-runtime-8.0.34-win-x64.exe","url":"https://builds.dotnet.microsoft.com/dotnet/WindowsDesktop/8.0.34/windowsdesktop-runtime-8.0.34-win-x64.exe","sha256":"37aa8a02acc1973ddd7e3de993a02007ccef26b48fa35b09d087fa8ab4602795","sha512":"e5d9049668425fdf88029005b33b563cd4793d5afc6841c9b9e1622119a06466536a60cb09708e0b6d58457c1c0c49ac415decba47ec7a06ebdf828aff903f62"}'

function Get-PortableDotNetDesktopSpec {
    $script:DotNetDesktopSpec | ConvertFrom-Json
}

function Test-PortableDotNetDesktopVersion([string]$Name) {
    try { $version = [Version]$Name } catch { return $false }
    return $version -ge [Version]'8.0.0'
}

function Test-PortableDotNetDesktopInstalled([string]$SharedRoot) {
    if (-not $SharedRoot) {
        $programs = if ($env:ProgramW6432) { $env:ProgramW6432 } else { $env:ProgramFiles }
        $SharedRoot = Join-Path $programs 'dotnet\shared\Microsoft.WindowsDesktop.App'
    }
    if (-not (Test-Path -LiteralPath $SharedRoot -PathType Container)) { return $false }
    $dirs = @(Get-ChildItem -LiteralPath $SharedRoot -Directory -ErrorAction SilentlyContinue)
    foreach ($dir in $dirs) {
        if ($null -ne $dir -and (Test-PortableDotNetDesktopVersion $dir.Name)) { return $true }
    }
    return $false
}

function Assert-PortableDotNetDesktopUrl($Spec) {
    $uri = [Uri]$Spec.url
    $expected = '/dotnet/WindowsDesktop/8.0.34/' + $Spec.file
    $official = $uri.Scheme -eq 'https' -and -not $uri.UserInfo -and -not $uri.Query -and -not $uri.Fragment -and
        $uri.Host -eq 'builds.dotnet.microsoft.com' -and $uri.AbsolutePath -eq $expected
    if (-not $official -or $Spec.sha256 -notmatch '^[a-f0-9]{64}$') {
        throw ('Not an official .NET installer URL: ' + $Spec.url)
    }
}

# Every message to the person goes through this one function, so a test can capture it
# ($script:PortableDialogHook) and nothing important is written only to a hidden console.
$script:PortableDialogHook = $null
$script:DotNetLicenseUrl = 'https://dotnet.microsoft.com/dotnet_library_license.htm'

# The test suite sets PFDM_FORBID_REAL_WINDOWS=1: then any code path that would open a real window
# (this dialog or the waiting window) stops with an error instead, so a test never leaves one on the screen.
function Assert-PortableRealWindowAllowed([string]$What) {
    if ($env:PFDM_FORBID_REAL_WINDOWS -eq '1') { throw ('Tests forbid real windows, but one was requested: ' + $What) }
}

function Show-PortableDialog {
    param([string]$Text, [string]$Title = 'PFDM Manager',
        [ValidateSet('OK', 'YesNo')][string]$Buttons = 'OK',
        [ValidateSet('None', 'Information', 'Warning', 'Error')][string]$Icon = 'None')
    if ($script:PortableDialogHook) { return (& $script:PortableDialogHook $Text $Title $Buttons $Icon) }
    Assert-PortableRealWindowAllowed ('dialog: ' + $Title)
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    # An ordinary message box with an invisible topmost owner, so it shows above other windows although this PowerShell
    # has no window of its own. Not MessageBoxOptions.DefaultDesktopOnly: that goes through Windows' hard-error path,
    # which returns "No" at once without showing anything once the thread's error mode is set, and PowerShell sets it
    # in Get-ChildItem (the .NET check does that). In Windows Sandbox the Smart App Control
    # window never appeared, and on a PC with an older .NET the install question would have answered No by itself.
    $owner = New-Object Windows.Forms.Form
    $owner.TopMost = $true; $owner.ShowInTaskbar = $false; $owner.FormBorderStyle = 'None'; $owner.Opacity = 0
    $owner.StartPosition = 'CenterScreen'; $owner.Size = New-Object Drawing.Size 1, 1
    try {
        $owner.Show(); $owner.Activate()
        $result = [Windows.Forms.MessageBox]::Show($owner, $Text, $Title,
            [Windows.Forms.MessageBoxButtons]$Buttons, [Windows.Forms.MessageBoxIcon]$Icon,
            [Windows.Forms.MessageBoxDefaultButton]::Button1)
    } finally { $owner.Dispose() }
    return $result.ToString()
}

function Get-PortableDotNetQuestion {
    $nl = [Environment]::NewLine
    return ('PFDM Manager needs the Microsoft .NET 8 Desktop Runtime to open, and this PC does not have it yet.' + $nl + $nl +
        'Install it now? It takes a few minutes, and Windows will ask your permission to make changes.' + $nl + $nl +
        'By choosing Yes you accept Microsoft''s terms for .NET: ' + $script:DotNetLicenseUrl)
}

function Request-PortableDotNetDesktop {
    $answer = Show-PortableDialog (Get-PortableDotNetQuestion) 'PFDM Manager' 'YesNo' 'None'
    return $answer -eq 'Yes'
}

# An error that knows which plain-English message the person should see (Get-PortableFailureText).
function New-PortableError([string]$Kind, [string]$Message, $Inner = $null) {
    $e = if ($Inner) { New-Object Exception $Message, $Inner } else { New-Object Exception $Message }
    $e.Data['pfdm'] = $Kind
    return $e
}

function Get-PortableInstallingText {
    return ('Installing the Microsoft .NET 8 Desktop Runtime. This takes a few minutes, and the screen may look idle.' +
        [Environment]::NewLine + 'Please wait: PFDM Manager opens by itself when it is done.')
}

function Get-PortableFailureText($Exception) {
    $nl = [Environment]::NewLine
    $kind = $null
    $current = $Exception
    while ($null -ne $current -and -not $kind) {
        if ($current.Data -and $current.Data['pfdm']) { $kind = [string]$current.Data['pfdm'] }
        $current = $current.InnerException
    }
    $link = 'https://dotnet.microsoft.com/download/dotnet/8.0'
    if (Test-ApplicationControlBlock $Exception) { return (Get-PortableSmartAppControlText) }
    switch ($kind) {
        'declined' { return ('PFDM Manager cannot open without the Microsoft .NET 8 Desktop Runtime, and you chose not to install it. Nothing was installed or changed on this PC.' + $nl + $nl + 'To try again, open PFDM Manager again and choose Yes.') }
        'uac' { return ('Windows asked for permission to install .NET, and it was not given. Nothing was installed.' + $nl + $nl + 'Open PFDM Manager again, choose Yes, and press Yes when Windows asks for permission.') }
        'installer-code' {
            $code = if ($Exception.Data['code']) { ' (code ' + $Exception.Data['code'] + ')' } else { '' }
            return ('The .NET installer stopped before it finished' + $code + ', so .NET is not installed and PFDM Manager cannot open yet.' + $nl + $nl +
                'Please try again. If it stops again, install the .NET 8 Desktop Runtime (x64) yourself from ' + $link + ' and then open PFDM Manager.')
        }
        'checksum' { return ('The .NET installer file did not pass its safety check (it is damaged or was changed), so it was not run. Nothing was installed.' + $nl + $nl + 'Download PFDM Manager again and try once more.') }
        'missing-offline' { return ('This offline package does not contain the .NET installer it needs, so .NET was not installed.' + $nl + $nl + 'Download the offline ZIP again, or use the small ZIP while this PC is connected to the internet.') }
        'download' { return ('PFDM Manager could not download the .NET installer from Microsoft. Nothing was installed.' + $nl + $nl + 'Check that this PC is connected to the internet and open PFDM Manager again.' + $nl + $nl + 'Details: ' + $Exception.Message) }
    }
    return ('PFDM Manager could not open.' + $nl + $nl + $Exception.Message)
}

# A small window with a moving bar, for work that would otherwise look like nothing is happening.
# $script:PortableWaitHook lets a test watch it open, change and close without showing anything.
$script:PortableWaitHook = $null

function Open-PortableWaitWindow([string]$Text) {
    if ($script:PortableWaitHook) { & $script:PortableWaitHook 'open' $Text; return $null }
    Assert-PortableRealWindowAllowed 'waiting window'
    try {
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $form = New-Object Windows.Forms.Form
        $form.Text = 'PFDM Manager'
        $form.StartPosition = 'CenterScreen'
        $form.FormBorderStyle = 'FixedDialog'
        $form.ControlBox = $false
        $form.TopMost = $true
        $form.ClientSize = New-Object Drawing.Size 440, 120
        $label = New-Object Windows.Forms.Label
        $label.Left = 16; $label.Top = 14; $label.Width = 408; $label.Height = 60; $label.Text = $Text
        $bar = New-Object Windows.Forms.ProgressBar
        $bar.Style = 'Marquee'; $bar.Left = 16; $bar.Top = 84; $bar.Width = 408; $bar.Height = 18
        $form.Controls.Add($label); $form.Controls.Add($bar)
        $form.Show()
        [Windows.Forms.Application]::DoEvents()
        return [pscustomobject]@{Form = $form; Label = $label}
    } catch { return $null }
}

function Update-PortableWaitWindow($Handle, [string]$Text) {
    if ($script:PortableWaitHook) { & $script:PortableWaitHook 'update' $Text; return }
    if ($Handle) { $Handle.Label.Text = $Text; [Windows.Forms.Application]::DoEvents() }
}

function Close-PortableWaitWindow($Handle) {
    if ($script:PortableWaitHook) { & $script:PortableWaitHook 'close' ''; return }
    if ($Handle) { try { $Handle.Form.Close(); $Handle.Form.Dispose() } catch { } }
}

function Wait-PortableProcess($Process, [string]$Text) {
    $handle = Open-PortableWaitWindow $Text
    try {
        while (-not $Process.HasExited) {
            if ($handle) { [Windows.Forms.Application]::DoEvents() }
            Start-Sleep -Milliseconds 200
        }
        $Process.WaitForExit()
    } finally { Close-PortableWaitWindow $handle }
}

# With no new byte for this long the download is given up. The window that waits for it has no close button.
$script:PortableStallSeconds = 60

function Receive-PortableFile([string]$Url, [string]$Destination, [string]$Text) {
    Set-PortableDownloadDefaults
    $client = New-Object Net.WebClient
    $handle = Open-PortableWaitWindow $Text
    try {
        $client.Proxy = [Net.WebRequest]::GetSystemWebProxy()
        $client.Proxy.Credentials = [Net.CredentialCache]::DefaultCredentials
        $task = $client.DownloadFileTaskAsync($Url, $Destination)
        $size = 0L; $grew = [Diagnostics.Stopwatch]::StartNew()
        while (-not $task.IsCompleted) {
            if (Test-Path -LiteralPath $Destination) {
                $now = (Get-Item -LiteralPath $Destination).Length
                if ($now -ne $size) { $size = $now; $grew.Restart() }
                Update-PortableWaitWindow $handle ($Text + [Environment]::NewLine + ([int]($now / 1MB)) + ' MB downloaded so far.')
            }
            if ($grew.Elapsed.TotalSeconds -ge $script:PortableStallSeconds) {
                $client.CancelAsync()
                try { $null = $task.Wait(5000) } catch { }
                if ([IO.File]::Exists($Destination)) { try { [IO.File]::Delete($Destination) } catch { } }
                throw 'The download stopped: nothing arrived for a minute.'
            }
            if ($handle) { [Windows.Forms.Application]::DoEvents() }
            Start-Sleep -Milliseconds 200
        }
        $null = $task.GetAwaiter().GetResult()
    } finally { $client.Dispose(); Close-PortableWaitWindow $handle }
}

function Test-PortableUacCancelled($Exception) {
    $current = $Exception
    while ($null -ne $current) {
        if ($current -is [ComponentModel.Win32Exception] -and $current.NativeErrorCode -eq 1223) { return $true }
        # Windows PowerShell 5.1 can discard the native exception. Its wrapper ends with
        # the system's localized message for ERROR_CANCELLED and an extra period.
        if ($current -is [InvalidOperationException] -and $null -eq $current.InnerException) {
            $cancel = [ComponentModel.Win32Exception]::new(1223).Message
            if ($current.Message.EndsWith($cancel + '.', [StringComparison]::Ordinal)) { return $true }
        }
        $current = $current.InnerException
    }
    return $false
}

# True only for Windows' own "blocked by policy" error (Win32 4551 / 0x800711C7, whose text is
# "An Application Control policy has blocked this file") or for this project's own Smart App Control
# check (Test-PfdmInstallationSecurity), which starts with "Smart App Control is On.". Nothing broader.
function Test-ApplicationControlBlock($Exception) {
    $current = $Exception
    while ($null -ne $current) {
        if ($current -is [ComponentModel.Win32Exception] -and $current.NativeErrorCode -eq 4551) { return $true }
        if ([int]$current.HResult -eq [int]0x800711C7) { return $true }
        if ($current.Message -match 'An Application Control policy has blocked this file') { return $true }
        if ($current.Message -match '^Smart App Control is On\.') { return $true }
        $current = $current.InnerException
    }
    return $false
}

# The Manager is not signed, so Smart App Control stops it. The person is told what is happening,
# what they can do, and the real cost of doing it. No setting is changed by this program.
function Get-PortableSmartAppControlText {
    $nl = [Environment]::NewLine
    return ('Windows is blocking PFDM Manager (Smart App Control).' + $nl + $nl +
        'Smart App Control only lets programs run when they are signed by a company that Microsoft trusts. PFDM Manager is free software and is not signed, so Windows stops it. Nothing on this PC was changed, and nothing is wrong with your PC.' + $nl + $nl +
        'What you can do: open Windows Security > App & browser control > Smart App Control settings, and choose Off. Then open PFDM Manager again.' + $nl + $nl +
        'This is your choice, and please think about it first. On Windows 11 kept up to date, you can turn it back on later in the same place. On older versions, once it is off it cannot be turned back on unless Windows is reinstalled (reset). If you would rather keep it on, PFDM Manager cannot run on this PC.')
}

function Save-PortableDotNetDesktopInstaller {
    param([string]$Base, [switch]$NoNetwork, $Spec, [scriptblock]$Download)
    if (-not $Spec) { $Spec = Get-PortableDotNetDesktopSpec }
    Assert-PortableDotNetDesktopUrl $Spec
    $bundled = Resolve-PortablePath $Base ('.tools/dotnet/' + $Spec.file)
    if ((Test-Path -LiteralPath $bundled -PathType Leaf) -and (Get-PortableHash $bundled) -eq $Spec.sha256) { return $bundled }
    if (Test-Path -LiteralPath $bundled -PathType Leaf) { throw (New-PortableError 'checksum' 'Download checksum mismatch: dotnet-desktop') }
    if ($NoNetwork) { throw (New-PortableError 'missing-offline' 'Verified .NET installer is not available offline.') }
    $cache = Resolve-PortablePath $Base ('.tools/portable-cache/' + $Spec.file)
    if ((Test-Path -LiteralPath $cache -PathType Leaf) -and (Get-PortableHash $cache) -eq $Spec.sha256) { return $cache }
    $null = New-Item -ItemType Directory -Force -Path ([IO.Path]::GetDirectoryName($cache))
    $partial = $cache + '.' + [Guid]::NewGuid().ToString('N') + '.download'
    try {
        Write-PortableProgress 'download' 'dotnet-desktop' 0 1
        try {
            if ($Download) { & $Download $Spec.url $partial }
            else { Receive-PortableFile $Spec.url $partial 'Downloading the Microsoft .NET 8 Desktop Runtime (about 58 MB). Please wait.' }
        } catch { throw (New-PortableError 'download' ('Could not download the .NET installer: ' + $_.Exception.Message) $_.Exception) }
        if ((Get-PortableHash $partial) -ne $Spec.sha256) { throw (New-PortableError 'checksum' 'Download checksum mismatch: dotnet-desktop') }
        if (Test-Path -LiteralPath $cache) { Remove-Item -LiteralPath $cache -Force }
        [IO.File]::Move($partial, $cache)
        return $cache
    } finally {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
    }
}

# Runs the installer elevated, but only the exact pinned file: the SHA-256 is read again here, right before
# the launch, from a handle that stays open (no writing, renaming or deleting) until the installer has ended.
$script:PortableBeforeRunHook = $null

function Invoke-PortableDotNetDesktopInstaller {
    param([string]$Installer, $Spec, [string]$Verb = 'RunAs', [string[]]$ArgumentList = @('/install', '/quiet', '/norestart'),
        [scriptblock]$TestInstalled)
    if (-not $Spec) { $Spec = Get-PortableDotNetDesktopSpec }
    if (-not $TestInstalled) { $TestInstalled = { Test-PortableDotNetDesktopInstalled } }
    if (-not (Test-Path -LiteralPath $Installer -PathType Leaf)) { throw (New-PortableError 'missing-offline' 'The .NET installer is missing.') }
    $lock = [IO.File]::Open($Installer, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $algorithm = [Security.Cryptography.SHA256]::Create()
        try { $hash = ([BitConverter]::ToString($algorithm.ComputeHash($lock))).Replace('-', '').ToLowerInvariant() }
        finally { $algorithm.Dispose() }
        if ($hash -ne $Spec.sha256) { throw (New-PortableError 'checksum' 'Download checksum mismatch: dotnet-desktop') }
        if ($script:PortableBeforeRunHook) { & $script:PortableBeforeRunHook }
        $start = @{FilePath = $Installer; ArgumentList = $ArgumentList; PassThru = $true}
        if ($Verb) { $start.Verb = $Verb }
        try { $proc = Start-Process @start }
        catch {
            if (Test-PortableUacCancelled $_.Exception) {
                throw (New-PortableError 'uac' 'Administrator permission for the .NET installer was refused.' $_.Exception)
            }
            throw
        }
        Wait-PortableProcess $proc (Get-PortableInstallingText)
    } finally { $lock.Dispose() }
    $code = $proc.ExitCode
    if ($null -eq $code -or ($code -notin 0, 3010, 1638)) {
        $e = New-PortableError 'installer-code' ('The .NET installer stopped with code ' + $code + '.')
        $e.Data['code'] = $code
        throw $e
    }
    if (-not (& $TestInstalled)) {
        throw 'The .NET 8 Desktop Runtime is still missing after installation.'
    }
}

function Install-PortableDotNetDesktop {
    param(
        [string]$Base, [switch]$NoNetwork, [scriptblock]$Ask, [scriptblock]$TestInstalled,
        [scriptblock]$RunInstaller, [scriptblock]$Download, $Spec)
    if (-not $TestInstalled) { $TestInstalled = { Test-PortableDotNetDesktopInstalled } }
    if (& $TestInstalled) { return [ordered]@{installed=$true; asked=$false; ran=$false} }
    $installer = $null
    if ($NoNetwork) { $installer = Save-PortableDotNetDesktopInstaller -Base $Base -NoNetwork -Spec $Spec -Download $Download }
    if (-not $Ask) { $Ask = { Request-PortableDotNetDesktop } }
    if (-not (& $Ask)) { throw (New-PortableError 'declined' 'The .NET 8 Desktop Runtime is required before PFDM Manager can open.') }
    if (-not $installer) { $installer = Save-PortableDotNetDesktopInstaller -Base $Base -Spec $Spec -Download $Download }
    if (-not $RunInstaller) { $RunInstaller = { param($Path) Invoke-PortableDotNetDesktopInstaller $Path -Spec $Spec } }
    & $RunInstaller $installer
    return [ordered]@{installed=$true; asked=$true; ran=$true; installer=$installer}
}

# The Manager keeps its tools and its settings in its own folder, so a folder such as Program Files cannot hold it.
function Assert-PortableFolderWritable([string]$Base) {
    $probe = Join-Path $Base ('.write-check-' + [Guid]::NewGuid().ToString('N'))
    try { [IO.File]::WriteAllText($probe, '') }
    catch { throw ('PFDM Manager cannot save anything in the folder it is in:' + [Environment]::NewLine + $Base + [Environment]::NewLine + [Environment]::NewLine +
        'Move the whole folder to a place of yours, such as Documents, and open it again from there.') }
    finally { if ([IO.File]::Exists($probe)) { [IO.File]::Delete($probe) } }
}

# Java and the reader of APK files take a folder name in this PC's Windows alphabet only. In a folder with other letters (Polish or
# Cyrillic ones on an English Windows, for example) the preparation downloaded everything and then failed at the end, every time.
function Assert-PortableFolderLetters([string]$Base) {
    $ansi = [Text.Encoding]::Default
    if ($ansi.GetString($ansi.GetBytes($Base)) -ceq $Base) { return }
    throw ('One of the tools the Manager needs cannot run from this folder, because its name has letters that this Windows does not use:' +
        [Environment]::NewLine + $Base + [Environment]::NewLine + [Environment]::NewLine +
        'Move the whole folder to a place with a plain name, such as C:\PFDM, and open it again from there.')
}

# What a cancelled preparation or a power cut left: unpacked folders and half downloads, up to a few hundred MB each time. Only what
# nobody touched for an hour, so that another preparation still at work keeps its own.
function Remove-PortableLeftovers([string]$Base) {
    $before = [DateTime]::UtcNow.AddHours(-1)
    $stage = Resolve-PortablePath $Base '.tools/portable-stage'
    if (Test-Path -LiteralPath $stage -PathType Container) {
        foreach ($folder in @(Get-ChildItem -LiteralPath $stage -Directory -Force)) {
            $recent = @($folder) + @(Get-ChildItem -LiteralPath $folder.FullName -Recurse -Force -ErrorAction SilentlyContinue) |
                Where-Object { $_.LastWriteTimeUtc -gt $before -or $_.CreationTimeUtc -gt $before } | Select-Object -First 1
            if ($recent -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
            try { Remove-Item -LiteralPath $folder.FullName -Recurse -Force -ErrorAction Stop } catch { }
        }
        Remove-PortableEmptyFolders $Base @('.tools/portable-stage')
    }
    $cache = Resolve-PortablePath $Base '.tools/portable-cache'
    if (Test-Path -LiteralPath $cache -PathType Container) {
        foreach ($file in @(Get-ChildItem -LiteralPath $cache -File -Filter '*.download' | Where-Object { $_.LastWriteTimeUtc -le $before })) {
            try { $file.Delete() } catch [IO.IOException] { } catch [UnauthorizedAccessException] { }
        }
    }
}

function Invoke-PortableStartup {
    param([string]$Root, [switch]$Offline, [switch]$PrepareOnly,
        [scriptblock]$CheckSecurity, [scriptblock]$EnsureDotNet, [scriptblock]$Prepare, [scriptblock]$Launch)
    try {
        if (-not $CheckSecurity) { $CheckSecurity = { . (Join-Path $Root '.tools/InstallationSecurity.ps1'); Test-PfdmInstallationSecurity } }
        if (-not $EnsureDotNet) { $EnsureDotNet = { Install-PortableDotNetDesktop -Base $Root -NoNetwork:$Offline } }
        if (-not $Prepare) { $Prepare = { Initialize-PortableRuntime $Root -NoNetwork:$Offline } }
        if (-not $Launch) { $Launch = { Start-PortableManager $Root } }
        Assert-PortableFolderWritable $Root
        Assert-PortableFolderLetters $Root
        # Smart App Control first: on a PC where Windows would block the Manager, the
        # person is told before .NET is downloaded and installed, not after.
        $null = & $CheckSecurity
        $null = & $EnsureDotNet
        # The Manager prepares its tools in its own first-use window (the list, Prepare tools, Work offline, progress).
        # Preparing here instead ran every download with no window at all, the Manager never showed that window, and
        # with no internet it did not open, telling the person to tick a Work offline box they never saw.
        if ($PrepareOnly) { $null = & $Prepare } else { $null = & $Launch }
        return 0
    } catch {
        $text = Get-PortableFailureText $_.Exception
        [Console]::Error.WriteLine($text)
        $null = Show-PortableDialog $text 'PFDM Manager' 'OK' 'Warning'
        return 1
    }
}

# One attempt, with the Manager's own program. When Windows refuses it (Smart App Control or another
# application-control policy) the error goes up as it is and the person is told; the program is never
# started another way, such as through Microsoft's .NET host, because that would be going round the policy.
function Start-PortableManager([string]$Base, [scriptblock]$Start) {
    if (-not $Start) { $Start = { param($Info) [Diagnostics.Process]::Start($Info) } }
    return (& $Start (New-PortableLauncherStartInfo $Base))
}

function Initialize-PortableRuntime([string]$Base, [switch]$NoNetwork) {
    $Base = [IO.Path]::GetFullPath($Base)
    Assert-PortableFolderLetters $Base
    # A failed or interrupted repair must not retain an earlier success marker.
    $readyPath = Resolve-PortablePath $Base '.tools/portable-runtime-ready.json'
    if (Test-Path -LiteralPath $readyPath) { Remove-Item -LiteralPath $readyPath }
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'This portable runtime requires 64-bit Windows.' }
    . (Join-Path $Base '.tools/InstallationSecurity.ps1')
    # Its note about Evaluation mode is not the reason of a failure, and stood in front of the real one. A block still stops here.
    Test-PfdmInstallationSecurity 3>$null
    $manifest = Get-Content -LiteralPath (Join-Path $Base '.tools/portable-runtime.json') -Raw | ConvertFrom-Json
    Assert-PortableManifest $manifest $Base
    $statePath = Resolve-PortablePath $Base '.tools/portable-runtime-state.json'
    $state = [ordered]@{schema=1; archives=@(); replaced=@()}
    if (Test-Path -LiteralPath $statePath) {
        # A record cut short or emptied by a power cut is no record: every tool is checked again, and what is right stays.
        $text = Get-Content -LiteralPath $statePath -Raw
        $old = $null
        if ($text) { try { $old = $text | ConvertFrom-Json } catch { } }
        if ($old -and $null -ne $old.schema) {
            if ($old.schema -ne 1) { throw 'Unsupported installed runtime receipt.' }
            $state.archives = @($old.archives)
            # Older versions still in the folder whose new one was not downloaded because the person worked offline.
            $state.replaced = @($old.replaced | Where-Object { $_ })
        }
    }
    Remove-PortableOld $Base
    Remove-PortableLeftovers $Base
    $done = 0
    $skipped = @()
    # A first-use download can fail and offer Work offline. Have every required tool ready by then.
    $required = @($manifest.archives | Where-Object { -not $_.download_on_first_use })
    $firstUse = @($manifest.archives | Where-Object { $_.download_on_first_use })
    foreach ($item in ($required + $firstUse)) {
        Write-PortableProgress 'verify' $item.name $done $manifest.archives.Count
        $previous = @($state.archives | Where-Object { $_.name -eq $item.name }) | Select-Object -First 1
        if (-not (Test-PortableInstalled $Base $item $previous)) {
            if (Test-PortableSkipOffline $Base $item -NoNetwork:$NoNetwork) {
                # Working offline: the Manager opens without this component; the features that need it say so and offer the download.
                $skipped += $item.name
                $state.archives = @($state.archives | Where-Object { $_.name -ne $item.name })
                if ($previous) { $state.replaced = @($state.replaced | Where-Object { $_.name -ne $item.name }) + @($previous) }
                Save-PortableState $Base $state
                $done++
                Write-PortableProgress 'skipped' $item.name $done $manifest.archives.Count
                continue
            }
            if (-not $previous) { $previous = @($state.replaced | Where-Object { $_.name -eq $item.name }) | Select-Object -First 1 }
            $others = @($state.archives | Where-Object { $_.name -ne $item.name })
            $receipt = Install-PortableArchive $Base $item -NoNetwork:$NoNetwork -Previous $previous -Others $others
            $state.archives = $others + @($receipt)
            $state.replaced = @($state.replaced | Where-Object { $_.name -ne $item.name })
            Save-PortableState $Base $state
        }
        $done++
        Write-PortableProgress 'ready' $item.name $done $manifest.archives.Count
    }
    $python = Resolve-PortablePath $Base $manifest.python
    $modules = if ($skipped -contains 'av') { 'tkinter,PIL.ImageTk,numpy' } else { 'tkinter,PIL.ImageTk,av,numpy' }
    $checked = if ($skipped -contains 'av') { 'tkinter,PIL,numpy' } else { 'tkinter,PIL,av,numpy' }
    $check = "import pathlib,sys,$modules; root=pathlib.Path(sys.executable).resolve().parent; assert pathlib.Path(sys.base_prefix).resolve()==root; assert all(pathlib.Path(m.__file__).resolve().is_relative_to(root) for m in ($checked)); assert tkinter.Tcl().eval('info patchlevel'); print('PRIVATE_RUNTIME_OK')"
    $output = Invoke-PortablePythonCheck $python $check
    if ($LASTEXITCODE -ne 0 -or 'PRIVATE_RUNTIME_OK' -notin $output) { throw ('Private Python check failed: ' + ($output | Select-Object -Last 1)) }
    $java = Resolve-PortablePath $Base '.tools/cpu-lease/toolchain/jdk-17.0.20.1+1/bin/java.exe'
    $modules = & $java --list-modules 2>&1
    if ($LASTEXITCODE -ne 0 -or -not ($modules -match '^jdk\.jdi@')) { throw 'Private Java runtime is missing jdk.jdi.' }
    if ($skipped -notcontains 'apk-tools') {
        $signer = Resolve-PortablePath $Base '.tools/wifi-auto/sdk/build-tools/android-14/lib/apksigner.jar'
        $hostApk = Resolve-PortablePath $Base 'HeadsetLauncher/StandaloneControl/build/host.apk'
        $signature = & $java -jar $signer verify --print-certs $hostApk 2>&1
        if ($LASTEXITCODE -ne 0 -or -not ($signature -match '^Signer #1 certificate SHA-256 digest:')) {
            throw 'The included controller helper APK signature could not be verified.'
        }
        $aapt = Resolve-PortablePath $Base '.tools/wifi-auto/sdk/build-tools/android-14/aapt2.exe'
        $badging = & $aapt dump badging $hostApk 2>&1
        if ($LASTEXITCODE -ne 0 -or -not ($badging -match "^package: name='pt\.pfdm\.standaloneinput'")) {
            throw 'The private APK reader did not identify the included controller helper.'
        }
    }
    # These installation-specific pins contain no device identity and contact no device.
    $reference = Resolve-PortablePath $Base '.tools/pcvr-session-launcher-candidate/candidate-oem/write-oem-reference.py'
    $referenceOutput = & $python -E -s -B $reference 2>&1
    if ($LASTEXITCODE -ne 0) { throw ('Private runtime reference failed: ' + ($referenceOutput -join [Environment]::NewLine)) }
    $ready = [ordered]@{schema=1; root=$Base; manifest_sha256=(Get-PortableHash (Join-Path $Base '.tools/portable-runtime.json')); state_sha256=(Get-PortableHash $statePath)}
    [IO.File]::WriteAllText($readyPath, ($ready | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
    Write-PortableProgress 'complete' 'runtime' $done $manifest.archives.Count
}

function New-PortableLauncherStartInfo([string]$Base) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = Resolve-PortablePath $Base 'HeadsetLauncher/PFDMHeadset.exe'
    $start.WorkingDirectory = [IO.Path]::GetDirectoryName($start.FileName)
    $start.UseShellExecute = $false
    $privatePaths = @('.tools/python', '.tools/ffmpeg/bin', '.tools/android/platform-tools', '.tools/scrcpy-win64-v5.0.1') |
        ForEach-Object { Resolve-PortablePath $Base $_ }
    $start.EnvironmentVariables['PATH'] = ($privatePaths -join ';') + ';' + $env:PATH
    return $start
}

if ($MyInvocation.InvocationName -ne '.') {
    [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false     # as the Manager reads it: the reason was unreadable in some languages
    try { Initialize-PortableRuntime $Root -NoNetwork:$Offline }
    catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
}
