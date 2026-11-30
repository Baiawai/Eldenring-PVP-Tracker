"""Exercise baseline isolation in a subprocess without tracker data."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


class OriginBaselineTests(unittest.TestCase):
    def test_capture_and_acknowledgement_only_use_the_requested_origin(self):
        project = Path(__file__).resolve().parents[1]
        script = textwrap.dedent('''
            import sqlite3, sys, tempfile, types
            from contextlib import closing
            from pathlib import Path
            from unittest.mock import patch
            sys.modules['application.init'] = types.ModuleType('application.init')
            sys.modules['application.mode_stats'] = types.ModuleType('application.mode_stats')
            from application import leaderboard_baseline
            from application.leaderboard_namespaces import LeaderboardNamespace
            local = LeaderboardNamespace.development('http://127.0.0.1:8000')
            other = LeaderboardNamespace.development('http://127.0.0.1:8001')
            production = LeaderboardNamespace.production()
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'user.db'
                with closing(sqlite3.connect(path)) as db, db:
                    for ns, event in ((local, 'local'), (other, 'other'), (production, 'public')):
                        leaderboard_baseline._schema(db, ns)
                        db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') + ' VALUES(?,?,?,?,?)',
                                   (event, 'match', 'mode', 'kind', 'time'))
                with patch.object(leaderboard_baseline, '_snapshot', return_value={'Arena': {}}), \\
                        patch.object(leaderboard_baseline, 'encrypt_value', side_effect=lambda value: value.encode()), \\
                        patch.object(leaderboard_baseline, 'decrypt_value', side_effect=lambda value: value):
                    baseline = leaderboard_baseline.capture(path, local.origin, 'installation', namespace=local)
                    assert leaderboard_baseline.capture(path, local.origin, 'installation', namespace=local) == baseline
                    with closing(sqlite3.connect(path)) as db, db:
                        for ns, expected in ((local, [('local',)]), (other, []), (production, [])):
                            assert db.execute('SELECT event_id FROM ' + ns.quoted('leaderboard_baseline_events')).fetchall() == expected
                        try:
                            leaderboard_baseline.complete(path, local.origin, 'installation', baseline['import_id'], namespace=local)
                        except ValueError:
                            pass
                        else:
                            raise AssertionError('acknowledged an undrained local baseline')
                        db.execute('DELETE FROM ' + local.quoted('leaderboard_baseline_events'))
                    leaderboard_baseline.complete(path, local.origin, 'installation', baseline['import_id'], namespace=local)
                    try:
                        leaderboard_baseline.capture(path, other.origin, 'installation', namespace=local)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('accepted the wrong origin')
                    with closing(sqlite3.connect(path)) as db:
                        assert db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall() == [('public',)]
                        assert db.execute('SELECT event_id FROM ' + other.quoted('leaderboard_event_outbox')).fetchall() == [('other',)]
        ''')
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            env['APPDATA'] = env['LOCALAPPDATA'] = directory
            result = subprocess.run([sys.executable, '-c', script], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
