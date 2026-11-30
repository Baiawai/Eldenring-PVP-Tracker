$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$root = Split-Path -Parent $PSScriptRoot
try {
    $packages = @(Get-AppxPackage -Name 'Baiawai.EldenRingPvPTracker' | Where-Object {
        $_.SignatureKind -eq 'Store' -and -not $_.IsDevelopmentMode -and $_.Version.ToString() -eq '1.0.11.0'
    })
    if ($packages.Count -ne 1) {
        throw "L'application Store 1.0.11.0 installée n'a pas été identifiée sans ambiguïté."
    }
    $executable = Join-Path $packages[0].InstallLocation 'EldenRingTracker.exe'
    & (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'simulate_store_upgrade.py') --baseline-exe $executable
    exit $LASTEXITCODE
} catch {
    Write-Error $_
    exit 1
}
