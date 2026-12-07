"""Private endpoint protocol uses synthetic data and requires explicit opt-in."""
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
class SteamPrivateEndpointsTests(unittest.TestCase):
    def test_opt_in_and_synthetic_endpoint_records(self):
        with tempfile.TemporaryDirectory(prefix='tracker-private-endpoint-test-') as folder:
            directory = Path(folder)
            harness = directory / 'private-endpoint.exe'
            dependencies = ('Steamworks.NET.dll', 'Microsoft.Diagnostics.Tracing.TraceEvent.dll',
                            'Microsoft.Diagnostics.FastSerialization.dll', 'OSExtensions.dll')
            for name in dependencies:
                shutil.copyfile(PEERS / name, directory / name)
            sources = ('TrackerSteamPeers.cs', 'ETWPingMonitor.cs', 'SteamLogTail.cs',
                       'SteamAvatarRequests.cs', 'SteamPeerCommandLoop.cs', 'NativeSteamPipes.cs', 'TrackerJson.cs')
            command = [str(CSC), '/nologo', '/target:exe', '/platform:x64',
                       '/main:SteamPrivateEndpointsHarness', '/out:' + str(harness),
                       '/reference:System.Drawing.dll']
            command.extend('/reference:' + str(directory / name) for name in dependencies)
            command.extend(str(PEERS / name) for name in sources)
            command.append(str(ROOT / 'tests' / 'support' / 'steam_private_endpoints_harness.cs'))
            result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(harness)], capture_output=True, text=True, errors='replace', timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
