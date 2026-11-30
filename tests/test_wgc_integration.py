import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WgcIntegrationTests(unittest.TestCase):
    def test_isolated_routes_and_capture_handoff(self):
        with tempfile.TemporaryDirectory(prefix='tracker-wgc-integration-') as directory:
            env = os.environ.copy()
            env['APPDATA'] = env['LOCALAPPDATA'] = directory
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_wgc_integration.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
