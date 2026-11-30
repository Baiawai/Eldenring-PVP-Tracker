import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from application.dominance import summarize


class DominanceTests(unittest.TestCase):
    def test_only_decisive_arena_results_for_valid_steam_ids_are_counted(self):
        sid = '76561198000000001'
        other = '76561198000000002'
        def event(ident, peer, outcome, mode='Arena', scope='tracker_encounter_v1'):
            return {'id': ident, 'mode': mode, 'steam': {'id': peer, 'outcome': outcome, 'result_scope': scope}}
        events = [event(1, sid, 'victory'), event(2, sid, 'defeat'), event(3, sid, 'draw'),
                  event(4, other, 'defeat', scope=None), event(5, sid, 'victory', 'Defense'),
                  event(6, sid, 'victory', scope='unknown'), event(7, 'invalid', 'victory'),
                  event(4, other, 'defeat', scope=None)]
        self.assertEqual(summarize(events), {'dominated': 0, 'dominant': 1})
        events.append(event(8, sid, 'victory'))
        self.assertEqual(summarize(events), {'dominated': 1, 'dominant': 1})

    def test_archives_and_route_use_isolated_fixture(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='tracker-dominance-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_dominance.py')],
                                    cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
