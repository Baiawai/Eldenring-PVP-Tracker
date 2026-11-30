"""Test profile-website redirects in an isolated data directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PlayerWebsiteTests(unittest.TestCase):
    def test_redirect_destinations(self):
        with tempfile.TemporaryDirectory(prefix='tracker-profile-website-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_player_website.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
