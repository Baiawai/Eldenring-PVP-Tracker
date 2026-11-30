"""Exercise Steam ownership and consent races using isolated databases."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class SteamConsentRaceTests(unittest.TestCase):
    def test_creation_and_updates_keep_the_frozen_consent_and_owner(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-consent-race-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run(
                [sys.executable, str(ROOT / 'tests/support/exercise_steam_consent_race.py')],
                cwd=ROOT, env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
