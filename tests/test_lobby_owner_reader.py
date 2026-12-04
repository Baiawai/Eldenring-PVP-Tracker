"""Exercise the C# owner parser and log replay on synthetic files only."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework')
class LobbyOwnerReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='tracker-lobby-owner-test-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.exe = Path(cls.temp.name) / 'lobby-test.exe'
        result = subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(cls.exe),
                                 str(ROOT / 'application/steam_peers/SteamLogTail.cs'),
                                 str(ROOT / 'tests/support/lobby_owner_harness.cs')],
                                capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def run_harness(self, scenario):
        with tempfile.TemporaryDirectory(prefix='tracker-lobby-log-') as folder:
            result = subprocess.run([str(self.exe), scenario, str(Path(folder) / 'ipc.log')],
                                    capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_owner_lifecycle_and_ambiguous_lobbies(self):
        self.run_harness('parse')

    def test_replay_and_rotation_never_revive_old_owners(self):
        self.run_harness('replay')

    def test_owner_timestamp_is_fresh_and_never_ambiguous(self):
        self.run_harness('timestamp')


if __name__ == '__main__':
    unittest.main()
