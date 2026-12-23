param([switch]$SkipSelfCheck, [string]$OutputPath)
$ErrorActionPreference = 'Stop'
$dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source
if (-not $dotnet) { throw 'The .NET 8+ SDK (dotnet) was not found. Install a .NET 8+ SDK to build PFDMHeadset.exe.' }
if ([string]::IsNullOrWhiteSpace($OutputPath)) { $OutputPath = Join-Path $PSScriptRoot 'PFDMHeadset.exe' }
$output = [System.IO.Path]::GetFullPath($OutputPath)
$outputFolder = Split-Path -Parent $output
[System.IO.Directory]::CreateDirectory($outputFolder) | Out-Null
$stem = [IO.Path]::GetFileNameWithoutExtension($output)
$iconPath = Join-Path $outputFolder ($stem + '.ico')

# Application icon: the headset visor drawn in the accent gradient on a transparent background, one image per size.
Add-Type -AssemblyName System.Drawing
function New-VisorPng([int]$size) {
    $bitmap = New-Object System.Drawing.Bitmap $size, $size, ([System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bitmap)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $g.Clear([System.Drawing.Color]::Transparent)
    $stroke = [Math]::Max(1.6, $size * 0.085)
    $w = $size - $stroke - $size * 0.04; $h = $w * 0.6
    $x = ($size - $w) / 2; $y = ($size - $h) / 2
    $area = New-Object System.Drawing.RectangleF ($x - 1), $y, ($w + 2), $h
    $brush = New-Object System.Drawing.Drawing2D.LinearGradientBrush $area, ([System.Drawing.Color]::FromArgb(246, 196, 112)), ([System.Drawing.Color]::FromArgb(236, 104, 98)), ([System.Drawing.Drawing2D.LinearGradientMode]::Horizontal)
    $pen = New-Object System.Drawing.Pen $brush, $stroke
    $pen.LineJoin = [System.Drawing.Drawing2D.LineJoin]::Round
    $path = New-Object System.Drawing.Drawing2D.GraphicsPath
    $d = $h
    $path.AddArc($x, $y, $d, $d, 90, 180); $path.AddArc($x + $w - $d, $y, $d, $d, 270, 180); $path.CloseFigure()
    $g.DrawPath($pen, $path)
    $lens = $w * 0.2; $lensY = $y + ($h - $lens) / 2
    $g.DrawEllipse($pen, $x + $w * 0.2, $lensY, $lens, $lens)
    $g.DrawEllipse($pen, $x + $w * 0.6, $lensY, $lens, $lens)
    $stream = New-Object System.IO.MemoryStream
    if ($size -ge 256) {
        $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
    } else {
        # Small sizes as classic 32-bit bitmaps: every Windows and .NET icon reader accepts them.
        $out = New-Object System.IO.BinaryWriter $stream
        $out.Write([UInt32]40); $out.Write([Int32]$size); $out.Write([Int32]($size * 2)); $out.Write([UInt16]1); $out.Write([UInt16]32)
        $out.Write([UInt32]0); $out.Write([UInt32]($size * $size * 4)); $out.Write([Int32]0); $out.Write([Int32]0); $out.Write([UInt32]0); $out.Write([UInt32]0)
        for ($row = $size - 1; $row -ge 0; $row--) { for ($col = 0; $col -lt $size; $col++) { $c = $bitmap.GetPixel($col, $row); $out.Write([byte]$c.B); $out.Write([byte]$c.G); $out.Write([byte]$c.R); $out.Write([byte]$c.A) } }
        $maskRow = [int]([Math]::Ceiling($size / 32.0) * 4)
        $out.Write((New-Object byte[] ($maskRow * $size)))
        $out.Flush()
    }
    $path.Dispose(); $pen.Dispose(); $brush.Dispose(); $g.Dispose(); $bitmap.Dispose()
    return ,$stream.ToArray()
}
$sizes = @(16, 20, 24, 32, 40, 48, 64, 256)
$images = @(); foreach ($s in $sizes) { $images += ,(New-VisorPng $s) }
$iconStream = [System.IO.File]::Create($iconPath)
$writer = New-Object System.IO.BinaryWriter $iconStream
try {
    $writer.Write([UInt16]0); $writer.Write([UInt16]1); $writer.Write([UInt16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    for ($i = 0; $i -lt $sizes.Count; $i++) {
        $s = $sizes[$i]; $dim = if ($s -ge 256) { 0 } else { $s }
        $writer.Write([byte]$dim); $writer.Write([byte]$dim); $writer.Write([byte]0); $writer.Write([byte]0)
        $writer.Write([UInt16]1); $writer.Write([UInt16]32); $writer.Write([UInt32]$images[$i].Length); $writer.Write([UInt32]$offset)
        $offset += $images[$i].Length
    }
    foreach ($image in $images) { $writer.Write($image) }
} finally { $writer.Dispose(); $iconStream.Dispose() }

$project = Join-Path $PSScriptRoot 'PFDMHeadset.csproj'
$staging = Join-Path $env:TEMP ('pfdm-build-' + [Guid]::NewGuid().ToString('N'))
$objDir = (Join-Path $staging 'obj') + '\'
$binDir = (Join-Path $staging 'bin') + '\'
try {
    & $dotnet build $project -c Release --nologo -v minimal `
        "-p:AssemblyName=$stem" `
        "-p:IconPath=$iconPath" `
        "-p:BaseIntermediateOutputPath=$objDir" `
        "-p:BaseOutputPath=$binDir" `
        "-p:DebugType=None" `
        "-p:DebugSymbols=false"
    if ($LASTEXITCODE -ne 0) { throw "The build failed: $LASTEXITCODE" }
    $builtDir = Join-Path $binDir 'Release\net8.0-windows'
    foreach ($ext in @('.exe', '.dll', '.deps.json', '.runtimeconfig.json')) {
        $srcFile = Join-Path $builtDir ($stem + $ext)
        if (-not (Test-Path -LiteralPath $srcFile)) { throw "Expected build output missing: $srcFile" }
        Copy-Item -LiteralPath $srcFile -Destination (Join-Path $outputFolder ($stem + $ext)) -Force
    }
} finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue }
}

if (-not $SkipSelfCheck) {
    $checkInfo = New-Object System.Diagnostics.ProcessStartInfo
    $checkInfo.FileName = $output
    $checkInfo.Arguments = '--self-check'
    $checkInfo.UseShellExecute = $false
    $checkInfo.CreateNoWindow = $true
    $checkInfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $check = [System.Diagnostics.Process]::Start($checkInfo)
    $check.WaitForExit()
    if ($check.ExitCode -ne 0) { throw "The headless self-check failed: $($check.ExitCode)" }
    $check.Dispose()
}
Get-Item -LiteralPath $output | Select-Object FullName, Length, LastWriteTime
