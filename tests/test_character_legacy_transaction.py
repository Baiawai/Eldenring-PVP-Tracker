"""Run legacy choice against synthetic data in a separate isolated process."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LegacyCharacterTransactionTests(unittest.TestCase):
    def test_explicit_renamed_legacy_character_commits_only_after_confirmation(self):
        project = Path(__file__).resolve().parents[1]
        script = project / 'tests' / 'support' / 'check_legacy_character_transaction.py'
        with tempfile.TemporaryDirectory(prefix='tracker-legacy-selection-') as temporary:
            env = os.environ.copy()
            env.update(APPDATA=temporary, LOCALAPPDATA=temporary,
                       TRACKER_LEGACY_FLOW_TEST_ROOT=temporary, TRACKER_TEST_NO_STEAM='1')
            env['PYTHONPATH'] = str(project)
            result = subprocess.run([sys.executable, str(script)], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
