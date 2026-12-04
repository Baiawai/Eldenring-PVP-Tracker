"""Run the Steam observer integration test without touching user data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class InvasionHostObserverTests(unittest.TestCase):
    def test_owner_proof_associates_the_previously_observed_game_name(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='host-observer-test-') as folder:
            env = dict(os.environ, APPDATA=folder, LOCALAPPDATA=folder, TEMP=folder,
                       TMP=folder, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_invasion_host_observer.py')],
                                    cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
