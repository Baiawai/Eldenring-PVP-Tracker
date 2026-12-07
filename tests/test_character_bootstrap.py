import sqlite3
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import character_bootstrap, character_recovery
from application.leaderboard_namespaces import LeaderboardNamespace, register_namespace


class CharacterBootstrapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # Recovery failures are intentional in these tests and must never
        # write diagnostics to the user's real APPDATA or contact the site.
        reporter = patch('application.diagnostic_hooks.report_recovery_exception')
        self.report_recovery = reporter.start()
        self.addCleanup(reporter.stop)
        self.path = Path(folder.name) / 'user.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE sample (value INTEGER)')
        self.tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False, user=None)
        self.ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                             _LOCK=threading.RLock(), _RUNNING=False)
        self.addCleanup(lambda: character_recovery.finish_startup(success=True))

    def test_commits_recovery_before_opening_gate(self):
        def recover(db, _):
            self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
            db.execute('INSERT INTO sample VALUES(1)')
            return 1
        with patch.object(character_recovery, 'recover_interrupted', side_effect=recover):
            self.assertTrue(character_bootstrap.recover_before_workers(self.tracking, self.ranking, self.path, 'settings', lambda: [['profile']]))
        self.assertIsNone(character_recovery.startup_error())
        self.assertEqual(self.tracking.user, ['profile'])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchall(), [(1,)])

    def test_failure_rolls_back_and_keeps_gate_closed(self):
        def fail(db, _):
            db.execute('INSERT INTO sample VALUES(1)')
            raise ValueError('conflict')
        with patch.object(character_recovery, 'recover_interrupted', side_effect=fail):
            self.assertFalse(character_bootstrap.recover_before_workers(self.tracking, self.ranking, self.path, 'settings', lambda: []))
        self.assertIsInstance(self.report_recovery.call_args.args[0], ValueError)
        self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchall(), [])

    def test_stopped_worker_recovers_before_monitor_lock_is_released(self):
        self.tracking.fight = True
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        def recover(db, _):
            self.assertTrue(self.tracking.monitor_lock.locked())
            self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
            db.execute('INSERT INTO sample VALUES(2)')
            return 1
        with patch.object(character_recovery, 'recover_interrupted', side_effect=recover):
            self.assertTrue(character_bootstrap.recover_after_monitor(self.tracking, self.ranking, self.path, 'settings', lambda: [['updated']]))
            self.assertFalse(self.tracking.fight)
            self.assertEqual(self.tracking.user, ['updated'])
            self.assertIsNone(character_recovery.startup_error())
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchall(), [(2,)])

    def test_stopped_worker_failure_rolls_back_and_blocks_restart(self):
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        def fail(db, _):
            db.execute('INSERT INTO sample VALUES(2)')
            raise RuntimeError('failed')
        with patch.object(character_recovery, 'recover_interrupted', side_effect=fail):
            self.assertFalse(character_bootstrap.recover_after_monitor(self.tracking, self.ranking, self.path, 'settings', lambda: []))
        self.assertIsInstance(self.report_recovery.call_args.args[0], RuntimeError)
        self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchall(), [])

    def test_running_worker_is_never_recovered(self):
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        self.tracking.run_monitor = True
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(character_bootstrap.recover_after_monitor(self.tracking, self.ranking, self.path, 'settings', lambda: []))
            recover.assert_not_called()

    def _register(self, namespace):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            register_namespace(db, namespace)

    def _active(self, namespace, match='match-1', mode='Arena'):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE ' + namespace.quoted('tracker_character_match_state') +
                       ' (mode TEXT, active_character_id TEXT, last_no_result_character_id TEXT)')
            db.execute('INSERT INTO ' + namespace.quoted('tracker_character_match_state') +
                       ' VALUES (?, ?, NULL)', (mode, 'character'))
            if match is not None:
                db.execute('CREATE TABLE ' + namespace.quoted('leaderboard_event_state') +
                           ' (mode TEXT, active_match TEXT, last_no_result TEXT)')
                db.execute('INSERT INTO ' + namespace.quoted('leaderboard_event_state') +
                           ' VALUES (?, ?, NULL)', (mode, match))

    def _before(self, **kwargs):
        return character_bootstrap.recover_before_workers(self.tracking, self.ranking, self.path,
                                                          'settings', lambda: [['profile']], **kwargs)

    def test_all_origins_commit_once_after_all_recoveries(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self._active(LeaderboardNamespace.production(), 'public')
        self._active(local, 'local')
        seen = []
        def recover(db, _, *, namespace):
            self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
            seen.append(namespace)
            db.execute('INSERT INTO sample VALUES(?)', (len(seen),))
            return 1
        with patch.object(character_recovery, 'recover_interrupted', side_effect=recover):
            self.assertTrue(self._before(recover_all_origins=True))
        self.assertEqual(seen, [LeaderboardNamespace.production(), local])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT value FROM sample').fetchall(), [(1,), (2,)])

    def test_later_origin_failure_rolls_back_earlier_recovery(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        def recover(db, _, *, namespace):
            db.execute('INSERT INTO sample VALUES(1)')
            if namespace == local:
                raise ValueError('failed')
            return 1
        with patch.object(character_recovery, 'recover_interrupted', side_effect=recover):
            self.assertFalse(self._before(recover_all_origins=True))
        self.assertEqual(character_recovery.startup_error(), 'character_recovery_error')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT * FROM sample').fetchall(), [])

    def test_unknown_origin_and_duplicate_identity_block_all_recovery(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._active(local)
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(self._before(recover_all_origins=True))
            recover.assert_not_called()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT active_character_id FROM ' +
                                        local.quoted('tracker_character_match_state')).fetchone(), ('character',))

    def test_duplicate_match_ids_block_all_recovery(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self._active(LeaderboardNamespace.production(), 'duplicate')
        self._active(local, 'duplicate')
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(self._before(recover_all_origins=True))
            recover.assert_not_called()

    def test_unidentified_match_with_another_active_scope_blocks_recovery(self):
        local = LeaderboardNamespace.offline()
        self._register(local)
        self._active(LeaderboardNamespace.production(), 'public')
        self._active(local, None)
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(self._before(recover_all_origins=True))
            recover.assert_not_called()

    def test_event_without_matching_character_blocks_recovery(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self._active(local)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM ' + local.quoted('tracker_character_match_state'))
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(self._before(recover_all_origins=True))
            recover.assert_not_called()

    def test_unmigrated_historical_active_match_is_never_recovered_as_public(self):
        self._active(LeaderboardNamespace.production(), 'old-local-match')
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(self._before(recover_all_origins=True, reject_historical_active=True))
            recover.assert_not_called()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT active_match FROM leaderboard_event_state').fetchone(),
                             ('old-local-match',))

    def test_store_refuses_foreign_active_match_even_in_default_mode(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self._active(local)
        with patch.object(character_bootstrap.sys, 'frozen', True, create=True):
            with patch.object(character_recovery, 'recover_interrupted') as recover:
                self.assertFalse(self._before())
                recover.assert_not_called()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT active_match FROM ' +
                                        local.quoted('leaderboard_event_state')).fetchone(), ('match-1',))

    def test_store_recovers_only_production_without_foreign_active_match(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        with patch.object(character_bootstrap.sys, 'frozen', True, create=True):
            with patch.object(character_recovery, 'recover_interrupted', return_value=0) as recover:
                self.assertTrue(self._before(recover_all_origins=True))
                self.assertEqual(recover.call_count, 1)
                self.assertEqual(recover.call_args.kwargs, {})

    def test_stopped_worker_recovers_only_explicit_registered_origin(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        with patch.object(character_recovery, 'recover_interrupted', return_value=0) as recover:
            self.assertTrue(character_bootstrap.recover_after_monitor(
                self.tracking, self.ranking, self.path, 'settings', lambda: [], namespace=local))
            self.assertEqual(recover.call_count, 1)
            self.assertEqual(recover.call_args.kwargs, {'namespace': local})
        foreign = LeaderboardNamespace.development('http://localhost:8000')
        with patch.object(character_recovery, 'recover_interrupted') as recover:
            self.assertFalse(character_bootstrap.recover_after_monitor(
                self.tracking, self.ranking, self.path, 'settings', lambda: [], namespace=foreign))
            recover.assert_not_called()

    def test_store_worker_never_recovers_registered_local_origin(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        with patch.object(character_bootstrap.sys, 'frozen', True, create=True):
            with patch.object(character_recovery, 'recover_interrupted') as recover:
                self.assertFalse(character_bootstrap.recover_after_monitor(
                    self.tracking, self.ranking, self.path, 'settings', lambda: [], namespace=local))
                recover.assert_not_called()

    def test_stopped_worker_uses_active_origin_when_not_explicit(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self._register(local)
        self.tracking.monitor_lock.acquire()
        self.addCleanup(self.tracking.monitor_lock.release)
        with patch.object(character_bootstrap, 'active_namespace', return_value=local):
            with patch.object(character_recovery, 'recover_interrupted', return_value=0) as recover:
                self.assertTrue(character_bootstrap.recover_after_monitor(
                    self.tracking, self.ranking, self.path, 'settings', lambda: []))
                self.assertEqual(recover.call_args.kwargs, {'namespace': local})


if __name__ == '__main__':
    unittest.main()
