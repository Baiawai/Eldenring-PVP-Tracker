"""Exercise real OCR message routing without touching the live tracker."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class HunterNoticeIntegrationTests(unittest.TestCase):
    def test_game_notifications_and_false_hunter_ocr(self):
        with tempfile.TemporaryDirectory(prefix='hunter-notice-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory,
                       TEMP=directory, TMP=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_hunter_notice.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
