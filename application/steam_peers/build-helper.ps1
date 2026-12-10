param([string]$OutputPath = '', [switch]$PingDiagnosticFlight)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Le compilateur .NET Framework x64 est introuvable.' }
$peerDir = $PSScriptRoot
if (!$OutputPath) { $OutputPath = Join-Path $peerDir 'TrackerSteamPeersV9.exe' }
$sources = @((Join-Path $peerDir 'TrackerSteamPeers.cs'), (Join-Path $peerDir 'ETWPingMonitor.cs'),
    (Join-Path $peerDir 'SteamLogTail.cs'), (Join-Path $peerDir 'SteamAvatarRequests.cs'),
    (Join-Path $peerDir 'SteamPeerCommandLoop.cs'), (Join-Path $peerDir 'NativeSteamPipes.cs'),
    (Join-Path $peerDir 'TrackerJson.cs'))
$references = @('Steamworks.NET.dll', 'Microsoft.Diagnostics.Tracing.TraceEvent.dll',
    'Microsoft.Diagnostics.FastSerialization.dll', 'OSExtensions.dll') | ForEach-Object { '/reference:' + (Join-Path $peerDir $_) }
$arguments = @('/nologo', '/target:exe', '/platform:x64', '/optimize+',
    ('/out:' + $OutputPath),
    '/reference:System.Drawing.dll') + $references + $sources
if ($PingDiagnosticFlight) { $arguments += '/define:PING_FLIGHT_DIAGNOSTIC' }
& $compiler @arguments
if ($LASTEXITCODE -ne 0) { throw "La compilation du lecteur Steam a échoué ($LASTEXITCODE)." }
