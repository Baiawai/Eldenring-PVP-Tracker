"""Exercise the elevated reader's pipe transport without Steam or elevation."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework compiler')
class SteamNativePipeTests(unittest.TestCase):
    def test_pipe_protocol_and_failure_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='tracker-native-pipe-test-') as folder:
            executable = Path(folder) / 'native-pipe-contract.exe'
            result = subprocess.run([
                str(CSC), '/nologo', '/target:exe', '/platform:x64', '/optimize+',
                '/out:' + str(executable),
                str(ROOT / 'application' / 'steam_peers' / 'NativeSteamPipes.cs'),
                str(ROOT / 'tests' / 'support' / 'steam_native_pipes_harness.cs'),
            ], capture_output=True, text=True, errors='replace', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(executable)], capture_output=True, text=True,
                                    errors='replace', timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('PASS', result.stdout)


if __name__ == '__main__':
    unittest.main()
