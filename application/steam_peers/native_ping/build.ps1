param(
    [Parameter(Mandatory=$true)][string]$ZigArchive,
    [Parameter(Mandatory=$true)][string]$OutputPath,
    [switch]$PingDiagnosticFlight
)
$ErrorActionPreference = 'Stop'

# The official Zig 0.15.2 x64 Windows archive is a build-only dependency.
# No network download, system installation or compiler files enter the package.
$expected = '3A0ED1E8799A2F8CE2A6E6290A9FF22E6906F8227865911FB7DDEDC3CC14CB0C'
$archive = (Resolve-Path -LiteralPath $ZigArchive).Path
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expected) {
    throw 'The Zig archive does not match the pinned official SHA-256.'
}
$output = [IO.Path]::GetFullPath($OutputPath)
$outputDir = [IO.Path]::GetDirectoryName($output)
if (-not (Test-Path -LiteralPath $outputDir -PathType Container)) { throw 'Output directory is missing.' }
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$work = [IO.Path]::GetFullPath((Join-Path $tempRoot ('tracker-native-build-' + [guid]::NewGuid().ToString('N'))))
if (-not $work.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid build directory.' }
New-Item -ItemType Directory -Path $work | Out-Null
$oldGlobal = $env:ZIG_GLOBAL_CACHE_DIR
$oldLocal = $env:ZIG_LOCAL_CACHE_DIR
try {
    # Verify a private copy before extraction so a changed source archive is
    # never silently accepted after the first hash check.
    $copy = Join-Path $work 'zig.zip'
    Copy-Item -LiteralPath $archive -Destination $copy
    if ((Get-FileHash -LiteralPath $copy -Algorithm SHA256).Hash -ne $expected) { throw 'Zig archive changed.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($copy, $work)
    $zigRoot = Join-Path $work 'zig-x86_64-windows-0.15.2'
    $zig = Join-Path $zigRoot 'zig.exe'
    $env:ZIG_GLOBAL_CACHE_DIR = Join-Path $work 'global-cache'
    $env:ZIG_LOCAL_CACHE_DIR = Join-Path $work 'local-cache'
    $exe = Join-Path $work 'TrackerPingNative.exe'
    [string[]]$diagnosticFlags = @()
    if ($PingDiagnosticFlight) { $diagnosticFlags += '-DPING_FLIGHT_DIAGNOSTIC=1' }
    & $zig cc -target x86_64-windows-gnu -O2 -nostdlib -g0 @diagnosticFlags `
        -isystem (Join-Path $zigRoot 'lib\libc\include\x86_64-windows-gnu') `
        -isystem (Join-Path $zigRoot 'lib\libc\include\any-windows-any') `
        '-Wl,-e,WinMainCRTStartup' '-Wl,--subsystem,windows' `
        (Join-Path $PSScriptRoot 'collector.c') -lkernel32 -ladvapi32 -lbcrypt -o $exe
    if ($LASTEXITCODE -ne 0) { throw 'Native collector compilation failed.' }
    Copy-Item -LiteralPath $exe -Destination $output -Force
    Get-FileHash -LiteralPath $output -Algorithm SHA256 | Select-Object Path,Hash
} finally {
    $env:ZIG_GLOBAL_CACHE_DIR = $oldGlobal
    $env:ZIG_LOCAL_CACHE_DIR = $oldLocal
    if (-not ([IO.Path]::GetFullPath($work)).StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing to remove a build directory outside the temporary directory.'
    }
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
