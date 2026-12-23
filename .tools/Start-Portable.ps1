param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [switch]$Offline,
    [switch]$PrepareOnly
)
# Checks that Smart App Control will not block the Manager, installs the .NET 8 Desktop Runtime when this PC does not
# already have 8 or later, then opens the Manager, which prepares its own tools in its first-use window.
# -PrepareOnly prepares the tools here instead, with no window, and does not open the Manager.
# Whatever goes wrong is shown to the person in a window (Invoke-PortableStartup), never only on this console.
# PATH below belongs only to the new launcher process, never Windows settings.
$ErrorActionPreference = 'Stop'
try { . (Join-Path $PSScriptRoot 'Prepare-PortableRuntime.ps1') -Root $Root }
catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
exit (Invoke-PortableStartup -Root $Root -Offline:$Offline -PrepareOnly:$PrepareOnly)
