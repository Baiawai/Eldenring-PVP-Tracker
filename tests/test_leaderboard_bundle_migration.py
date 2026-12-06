import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class BundleMigrationTests(unittest.TestCase):
    def test_isolated_migration(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests' / 'support' / 'exercise_leaderboard_bundle_migration.py')], env=env, cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
