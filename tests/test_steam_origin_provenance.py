"""Exercise observation provenance without user databases or live network."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SteamOriginProvenanceTests(unittest.TestCase):
    def test_origins_are_frozen_through_updates_and_archive(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-origins-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'support' / 'exercise_steam_origin_provenance.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
