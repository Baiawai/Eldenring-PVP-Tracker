param(
    [string]$Identity,
    [string]$Publisher,
    [string]$PublisherDisplay,
    [string]$Version = '1.0.17.0',
    [string]$TesseractDir = '',
    [string]$MakeAppx = '',
    [string]$OutputDir = '',
    [string]$WorkDir = '',
    [switch]$ExecutableOnly,
    [switch]$Diagnostic,
    [switch]$PingDiagnosticFlight
)

function Copy-TesseractRuntimeDlls {
    param([string]$Source, [string]$Destination)
    # These libraries are used by Tesseract training tools, which are not
    # packaged. Keep every other DLL and retain the complete license tree.
    $trainingOnly = @('libcommon_training.dll', 'libpango_training.dll', 'libunicharset_training.dll')
    Get-ChildItem -LiteralPath $Source -Filter '*.dll' -File |
        Where-Object { $_.Name -notin $trainingOnly } |
        Copy-Item -Destination $Destination
}
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if ($Diagnostic -and (!$ExecutableOnly -or !$OutputDir -or !$WorkDir)) {
    throw 'Diagnostic builds require -ExecutableOnly and separate explicit -OutputDir and -WorkDir.'
}
if ($Diagnostic -and ((Test-Path -LiteralPath $OutputDir) -or (Test-Path -LiteralPath $WorkDir))) {
    throw 'Diagnostic build directories must not already exist.'
}
if ($PingDiagnosticFlight -and (!$OutputDir -or !$WorkDir -or $Diagnostic)) {
    throw 'Ping diagnostic flights require explicit isolated -OutputDir and -WorkDir and cannot use -Diagnostic.'
}
if (!$OutputDir) { $OutputDir = Join-Path $root 'dist\store' }
if (!$WorkDir) { $WorkDir = Join-Path $root 'build\store' }
if (!$TesseractDir) {
    $localTesseract = Join-Path $root 'build\tesseract-5.5.4'
    $TesseractDir = if (Test-Path (Join-Path $localTesseract 'tesseract.exe')) { $localTesseract } else { 'C:\Program Files\Tesseract-OCR' }
}
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $python)) { throw 'Python environment missing: see README.md.' }
& $python (Join-Path $PSScriptRoot 'check_release_version.py') --version $Version
if ($LASTEXITCODE -ne 0) { throw 'Package version or executable version metadata is invalid or differs from application/version.py.' }
& $python (Join-Path $PSScriptRoot 'check_publication.py') --require-contract
if ($LASTEXITCODE -ne 0) { throw 'Private service contract missing or invalid: install it from the private website repository.' }
[string[]]$flightCheck = @()
if ($PingDiagnosticFlight) { $flightCheck += '--ping-diagnostic-flight' }
& $python (Join-Path $PSScriptRoot 'check_ping_flight_helpers.py') `
    (Join-Path $root 'application\steam_peers\TrackerSteamPeersV9.exe') `
    (Join-Path $root 'application\steam_peers\TrackerPingNative.exe') @flightCheck
if ($LASTEXITCODE -ne 0) { throw 'Steam and native ping helpers do not match the requested Store build mode.' }
if (!(Test-Path (Join-Path $TesseractDir 'tesseract.exe'))) { throw 'Tesseract executable not found.' }
if (!(Test-Path (Join-Path $TesseractDir 'doc\LICENSE'))) { throw 'Tesseract license not found.' }
if (-not $ExecutableOnly -and (!$Identity -or !$Publisher -or !$PublisherDisplay)) {
    throw 'Supply the exact Identity, Publisher and PublisherDisplay values from Partner Center.'
}
& $python -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Python dependencies are inconsistent.' }
$launcher = & (Join-Path $root 'application\game_launch_native\build-helper.ps1') -OutputDirectory (Join-Path $WorkDir 'game-launcher')
$env:TRACKER_BUILD_CONSOLE = '0'
$env:TRACKER_STORE_DIAGNOSTIC_BUILD = if ($Diagnostic) { '1' } else { '0' }
$env:TRACKER_STORE_PING_DIAGNOSTIC_FLIGHT = if ($PingDiagnosticFlight) { '1' } else { '0' }
& $python -m PyInstaller --noconfirm --clean --distpath $OutputDir --workpath $WorkDir (Join-Path $PSScriptRoot 'tracker.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
$packageDir = Join-Path $OutputDir 'EldenRingTracker'
Copy-Item -LiteralPath $launcher -Destination (Join-Path $packageDir 'EldenRingTrackerLauncher.exe')
$tessDest = Join-Path $packageDir 'tesseract'
New-Item -ItemType Directory -Force $tessDest | Out-Null
Copy-Item (Join-Path $TesseractDir 'tesseract.exe') $tessDest
Copy-TesseractRuntimeDlls -Source $TesseractDir -Destination $tessDest
Copy-Item (Join-Path $TesseractDir 'doc') (Join-Path $tessDest 'doc') -Recurse -Force
if (Test-Path (Join-Path $TesseractDir 'licenses')) {
    Copy-Item (Join-Path $TesseractDir 'licenses') (Join-Path $tessDest 'licenses') -Recurse -Force
}
if ($ExecutableOnly) { Write-Host "Executable prepared in $packageDir"; return }
& $python (Join-Path $PSScriptRoot 'create_manifest.py') --package-dir $packageDir --identity $Identity --publisher $Publisher --publisher-display $PublisherDisplay --version $Version --icon (Join-Path $root 'static\tracker-eye-ornament.ico')
if ($LASTEXITCODE -ne 0) { throw 'Manifest creation failed.' }
if (!$MakeAppx) {
    $localKit = Join-Path $root 'build\windows-sdk-buildtools\bin\10.0.26100.0\x64\makeappx.exe'
    if (Test-Path $localKit) { $MakeAppx = $localKit }
}
if (!$MakeAppx) {
    $kitBin = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    $candidate = Get-ChildItem $kitBin -Filter MakeAppx.exe -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq 'x64' } | Sort-Object FullName -Descending | Select-Object -First 1
    if ($candidate) { $MakeAppx = $candidate.FullName }
}
if (!$MakeAppx -or !(Test-Path $MakeAppx)) { throw 'MakeAppx.exe not found. Install the Windows SDK or specify -MakeAppx.' }
$output = Join-Path $OutputDir "EldenRingTracker_${Version}_x64.msix"
& $MakeAppx pack /d $packageDir /p $output /o
if ($LASTEXITCODE -ne 0) { throw 'MakeAppx failed.' }
Write-Host "MSIX generated: $output"
