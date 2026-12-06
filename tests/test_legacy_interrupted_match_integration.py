"""Run legacy interrupted-match selection in isolated processes and databases."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LegacyInterruptedMatchIntegrationTests(unittest.TestCase):
    def test_explicit_choice_preserves_events_and_refuses_ambiguous_states(self):
        project = Path(__file__).resolve().parents[1]
        script = project / 'tests' / 'support' / 'check_legacy_interrupted_match.py'
        for scenario in ('scores', 'no_scores', 'no_state', 'no_active', 'bound', 'running', 'fail_after_park'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory(prefix='tracker-match-recovery-') as root:
                env = os.environ.copy()
                env.update(APPDATA=root, LOCALAPPDATA=root, TRACKER_LEGACY_FLOW_TEST_ROOT=root,
                           TRACKER_TEST_NO_STEAM='1', PYTHONPATH=str(project))
                result = subprocess.run([sys.executable,str(script),scenario], cwd=project, env=env,
                                        capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
