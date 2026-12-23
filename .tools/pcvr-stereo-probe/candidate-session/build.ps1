$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$compilerVersion = '14.44.35207'
$sdkVersion = '10.0.26100.0'
$compilerRoot = Join-Path 'C:\BuildTools\VC\Tools\MSVC' $compilerVersion
$sdkRoot = 'C:\Program Files (x86)\Windows Kits\10'
$compiler = Join-Path $compilerRoot 'bin\Hostx64\x64\cl.exe'
$header = Join-Path $taskRoot 'third_party/openvr/openvr_capi.h'
$expectedHeaderHash = '3D32D8EB5BCBE2E250610123AEE8142C68F0E7D4DA823F87513B6A2A333078D7'
if ((Get-FileHash -LiteralPath $header -Algorithm SHA256).Hash -ne $expectedHeaderHash) { throw 'Pinned OpenVR C header hash mismatch' }
$includes = @((Join-Path $compilerRoot 'include')) + @('ucrt','shared','um','winrt') | ForEach-Object { if ($_ -match '^[A-Za-z]:') { $_ } else { Join-Path $sdkRoot "Include\$sdkVersion\$_" } }
$libraries = @((Join-Path $compilerRoot 'lib\x64'), (Join-Path $sdkRoot "Lib\$sdkVersion\ucrt\x64"), (Join-Path $sdkRoot "Lib\$sdkVersion\um\x64"))
foreach ($path in @($compiler,$header)+$includes+$libraries) { if (-not (Test-Path -LiteralPath $path)) { throw "Required installed toolchain path missing: $path" } }
$outputRoot = Join-Path $taskRoot 'build'
New-Item -ItemType Directory -Path $outputRoot -Force | Out-Null
$previousPath = $env:PATH
try {
    Push-Location -LiteralPath $outputRoot
    $env:PATH = (Join-Path $compilerRoot 'bin\Hostx64\x64') + ';' + $previousPath
    $arguments = @('/nologo','/std:c++17','/EHsc','/W4','/WX','/O2','/MT','/DUNICODE','/D_UNICODE','/DWINVER=0x0A00','/D_WIN32_WINNT=0x0A00')
    $arguments += $includes | ForEach-Object { '/I' + $_ }
    $arguments += @((Join-Path $taskRoot 'stereo-probe.cpp'), ('/Fo' + (Join-Path $outputRoot 'stereo-probe.obj')), ('/Fe' + (Join-Path $outputRoot 'stereo-probe.exe')), '/link', '/INCREMENTAL:NO', '/DYNAMICBASE', '/NXCOMPAT', '/Brepro')
    $arguments += $libraries | ForEach-Object { '/LIBPATH:' + $_ }
    $arguments += @('d3d11.lib','dxgi.lib','d3dcompiler.lib','kernel32.lib','wintrust.lib','crypt32.lib')
    $log = & $compiler @arguments 2>&1
    $result = $LASTEXITCODE
    $log | Set-Content -LiteralPath (Join-Path $outputRoot 'build.log') -Encoding UTF8
    $log | Write-Output
    if ($result -ne 0) { throw "MSVC build failed: $result" }
    Get-FileHash -LiteralPath (Join-Path $outputRoot 'stereo-probe.exe') -Algorithm SHA256
} finally { Pop-Location; $env:PATH = $previousPath }
