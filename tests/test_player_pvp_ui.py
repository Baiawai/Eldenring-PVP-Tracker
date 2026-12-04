import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PlayerPvpUiTests(unittest.TestCase):
    def test_synthetic_browser_events_and_history_pagination(self):
        with tempfile.TemporaryDirectory(prefix='tracker-player-ui-') as folder:
            env = dict(os.environ, APPDATA=folder, LOCALAPPDATA=folder, TEMP=folder, TMP=folder)
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/check_player_pvp_events.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
