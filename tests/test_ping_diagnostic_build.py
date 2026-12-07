"""Verify checkpoints are compiled out unless explicitly requested."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PEERS = ROOT / 'application' / 'steam_peers'
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework compiler')
class PingDiagnosticBuildTests(unittest.TestCase):
    def test_only_explicit_diagnostic_build_contains_checkpoint_calls(self):
        sources = [PEERS / name for name in (
            'TrackerSteamPeers.cs', 'ETWPingMonitor.cs', 'SteamLogTail.cs',
            'SteamAvatarRequests.cs', 'SteamPeerCommandLoop.cs', 'NativeSteamPipes.cs', 'TrackerJson.cs')]
        libraries = [PEERS / name for name in (
            'Steamworks.NET.dll', 'Microsoft.Diagnostics.Tracing.TraceEvent.dll',
            'Microsoft.Diagnostics.FastSerialization.dll', 'OSExtensions.dll')]
        with tempfile.TemporaryDirectory(prefix='tracker-ping-build-test-') as directory:
            directory = Path(directory)
            for library in libraries:
                shutil.copy2(library, directory / library.name)
            harness = directory / 'inspect.exe'
            self.compile(['/target:exe', '/platform:x64', '/out:' + str(harness),
                          str(ROOT / 'tests' / 'support' / 'steam_ping_diagnostic_il_harness.cs')])
            # The helper no longer needs System.Web.Extensions. Compiling without
            # that reference catches accidental reintroduction of its serializer.
            common = ['/target:exe', '/platform:x64', '/optimize+', '/reference:System.Drawing.dll']
            common += ['/reference:' + str(library) for library in libraries]
            for mode in ('normal', 'diagnostic'):
                with self.subTest(mode=mode):
                    output = directory / (mode + '.exe')
                    flags = ['/define:PING_DIAGNOSTICS'] if mode == 'diagnostic' else []
                    self.compile(common + flags + ['/out:' + str(output)] + [str(s) for s in sources])
                    result = subprocess.run([str(harness), str(output), mode], capture_output=True,
                                            text=True, errors='replace', timeout=20)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def compile(self, arguments):
        result = subprocess.run([str(CSC), '/nologo'] + arguments, capture_output=True,
                                text=True, errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
