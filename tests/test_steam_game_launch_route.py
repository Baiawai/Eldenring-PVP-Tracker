"""Local Steam-launch route tests run in a separate data environment."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SteamGameLaunchRouteTests(unittest.TestCase):
    def test_route_contract_and_origin_security_with_fake_backend(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-launch-route-') as directory:
            env = os.environ.copy()
            env['APPDATA'] = directory
            env['LOCALAPPDATA'] = directory
            env.pop('ELDEN_TRACKER_LOCAL_TEST', None)
            result = subprocess.run(
                [sys.executable, str(ROOT / 'tests/support/exercise_steam_game_launch_route.py')],
                cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8',
                errors='replace', timeout=45,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
