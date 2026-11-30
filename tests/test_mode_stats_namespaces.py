"""Exercise real score transactions against synthetic databases only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ModeStatsNamespaceTests(unittest.TestCase):
    def test_offline_runtime_tracks_without_public_identity_or_network(self):
        with tempfile.TemporaryDirectory(prefix='tracker-offline-runtime-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'support' / 'exercise_offline_runtime.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_score_and_correction_transactions_remain_origin_isolated(self):
        with tempfile.TemporaryDirectory(prefix='tracker-origin-mode-stats-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'support' / 'exercise_mode_stats_namespaces.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_real_arena_score_transaction_respects_the_explicit_origin(self):
        with tempfile.TemporaryDirectory(prefix='tracker-origin-arena-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'support' / 'exercise_arena_stats_namespaces.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
