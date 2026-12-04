"""Exercise the real tracker routing against temporary data only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DefenseInvasionTransitionTests(unittest.TestCase):
    def test_defense_to_invasion(self):
        with tempfile.TemporaryDirectory(prefix='defense-transition-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory,
                       TEMP=directory, TMP=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_defense_invasion_transition.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
