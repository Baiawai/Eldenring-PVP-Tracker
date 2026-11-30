import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class OnlineOriginScopingSubprocessTest(unittest.TestCase):
    def test_origin_scoped_settings_and_transport(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='online-origin-data-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_online_origin_scoping.py')],
                                    cwd=root, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
