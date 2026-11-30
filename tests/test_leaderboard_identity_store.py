"""Run identity-store tests under an isolated application data directory."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class IdentityStoreIsolatedTests(unittest.TestCase):
    def test_namespaced_identity_state(self):
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='tracker-identity-store-') as directory:
            environment = os.environ.copy()
            environment['APPDATA'] = str(Path(directory) / 'roaming')
            environment['LOCALAPPDATA'] = str(Path(directory) / 'local')
            environment['PYTHONPATH'] = str(project)
            result = subprocess.run([sys.executable, str(project / 'tests/support/exercise_leaderboard_identity_store.py')],
                                    cwd=project, env=environment, capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
