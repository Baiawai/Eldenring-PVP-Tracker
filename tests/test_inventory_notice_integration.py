"""Exercise inventory notices through the real tracker routing in isolation."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InventoryNoticeIntegrationTests(unittest.TestCase):
    def test_inventory_notices_across_game_languages(self):
        with tempfile.TemporaryDirectory(prefix='inventory-notice-') as directory:
            environment = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory,
                               TEMP=directory, TMP=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run(
                [sys.executable, str(ROOT / 'tests/support/exercise_inventory_notice.py')],
                cwd=ROOT, env=environment, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
