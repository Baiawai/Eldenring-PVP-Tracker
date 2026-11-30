"""Account-switch rejection reaches both local Steam confirmation routes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class SteamAccountConflictTests(unittest.TestCase):
    def test_remote_conflict_is_propagated_without_rotating_credentials(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='tracker-steam-conflict-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, ELDEN_TRACKER_LOCAL_TEST='0')
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_steam_account_conflict.py')],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
