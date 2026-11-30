"""Prospective per-character usage with isolated paths and a fake clock."""
import tempfile
from contextlib import closing
import unittest
from pathlib import Path
from unittest.mock import patch

from application import usage_metrics as metrics


FIRST = '12345678-1234-4234-8234-123456789abc'
SECOND = 'abcdefab-cdef-4def-8def-abcdefabcdef'


class CharacterUsageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'usage.db'
        self.now = 100.0
        for name, value in (('DB', self.db), ('_session', None), ('_started', None),
                            ('_character', None), ('_character_since', None)):
            mock = patch.object(metrics, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        clock = patch.object(metrics.time, 'monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        thread = patch.object(metrics.threading, 'Thread')
        thread.start()
        self.addCleanup(thread.stop)

    def test_no_historical_usage_is_assumed_and_reads_do_not_write(self):
        self.assertIsNone(metrics.character_seconds(FIRST))
        self.assertFalse(self.db.exists())
        metrics.start()
        self.now += 50
        metrics.checkpoint()
        self.assertIsNone(metrics.character_seconds(FIRST))

    def test_checkpoint_switch_and_normal_exit_are_attributed_separately(self):
        metrics.set_character(FIRST)  # Selection may complete before startup.
        self.now += 20
        metrics.start()
        self.now += 30
        self.assertEqual(metrics.character_seconds(FIRST), 30)
        metrics.checkpoint()
        self.now += 25
        metrics.set_character(SECOND)
        self.assertEqual(metrics.character_seconds(FIRST), 55)
        self.now += 10
        metrics.finish()
        self.assertEqual(metrics.character_seconds(FIRST), 55)
        self.assertEqual(metrics.character_seconds(SECOND), 10)
        self.now += 20
        self.assertEqual(metrics.character_seconds(SECOND), 10)

    def test_unknown_selection_is_not_attributed(self):
        metrics.start()
        metrics.set_character(FIRST)
        self.now += 10
        metrics.set_character(None)
        self.now += 20
        metrics.set_character(SECOND)
        self.now += 5
        metrics.checkpoint()
        self.assertEqual(metrics.character_seconds(FIRST), 10)
        self.assertEqual(metrics.character_seconds(SECOND), 5)

    def test_only_unique_consistent_confirmed_profile_can_accrue_time(self):
        metrics.start()
        status = {'state': 'ready', 'requires_selection': False, 'selected': {'id': FIRST},
                  'characters': [{'candidates': [{'id': FIRST, 'match': 'consistent_unverified'}]}]}
        metrics.set_confirmed_status(status)
        self.now += 10
        status['characters'][0]['candidates'].append({'id': SECOND, 'match': 'ambiguous'})
        metrics.set_confirmed_status(status)
        self.now += 30
        metrics.checkpoint()
        self.assertEqual(metrics.character_seconds(FIRST), 10)
        self.assertIsNone(metrics.character_seconds(SECOND))
        status['characters'][0]['candidates'].pop()
        status['requires_selection'] = True
        metrics.set_confirmed_status(status)
        self.now += 5
        metrics.checkpoint()
        self.assertEqual(metrics.character_seconds(FIRST), 10)

    def test_failed_switch_discards_old_interval_instead_of_misattributing(self):
        metrics.start()
        metrics.set_character(FIRST)
        self.now += 10
        with patch.object(metrics, '_connect', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                metrics.set_character(SECOND)
        self.now += 5
        metrics.checkpoint()
        self.assertIsNone(metrics.character_seconds(FIRST))
        self.assertEqual(metrics.character_seconds(SECOND), 5)

    def test_legacy_sessions_are_migrated_once_excluding_current_session(self):
        with closing(metrics._connect()) as db, db:
            db.executemany('INSERT INTO sessions(id,started,seconds) VALUES(?,?,?)',
                           [('old-1', '2024-01-01', 100.5), ('old-2', '2024-01-02', 50)])
            db.execute("INSERT INTO features VALUES('history', 3)")
        metrics.start()
        self.now += 10
        metrics.checkpoint()
        self.assertTrue(metrics.migrate_legacy_usage(FIRST))
        self.assertEqual(metrics.character_seconds(FIRST), 150)
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        self.assertFalse(metrics.migrate_legacy_usage(SECOND))
        metrics.set_character(FIRST)
        self.now += 20
        metrics.finish()
        self.assertEqual(metrics.character_seconds(FIRST), 170)
        with closing(metrics._connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT visits FROM features WHERE name='history'").fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT status, seconds FROM legacy_character_usage_migration').fetchone(),
                             ('migrated', 150.5))

    def test_existing_character_usage_prevents_unreliable_double_attribution(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('mixed','2025-01-01',100)")
            db.execute('INSERT INTO character_usage VALUES(?,?)', (SECOND, 50))
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        self.assertIsNone(metrics.character_seconds(FIRST))
        self.assertEqual(metrics.character_seconds(SECOND), 50)
        with closing(metrics._connect()) as db, db:
            self.assertEqual(db.execute('SELECT status FROM legacy_character_usage_migration').fetchone()[0], 'existing_usage')
            db.execute('DELETE FROM character_usage')
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        self.assertIsNone(metrics.character_seconds(FIRST))

    def test_existing_same_character_reconciles_to_global_once_without_doubling(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('old','2024-01-01',100)")
            db.execute("INSERT INTO sessions VALUES('previous','2025-01-01',60)")
            db.execute('INSERT INTO character_usage VALUES(?,?)', (FIRST, 50))
        metrics.start()
        metrics.set_character(FIRST)
        self.now += 10
        self.assertTrue(metrics.migrate_legacy_usage(FIRST))
        # Global total is 170, including this session; the 60 seconds already
        # counted for the character are not added a second time.
        self.assertEqual(metrics.character_seconds(FIRST), 170)
        self.now += 7
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        metrics.finish()
        self.assertEqual(metrics.character_seconds(FIRST), 177)

    def test_more_than_one_recorded_character_is_not_migrated(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('old','2024-01-01',100)")
            db.executemany('INSERT INTO character_usage VALUES(?,?)', [(FIRST, 20), (SECOND, 30)])
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        self.assertEqual(metrics.character_seconds(FIRST), 20)
        self.assertEqual(metrics.character_seconds(SECOND), 30)

    def test_incomplete_global_total_does_not_reduce_character_usage(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('old','2024-01-01',10)")
            db.execute('INSERT INTO character_usage VALUES(?,?)', (FIRST, 20))
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))
        self.assertEqual(metrics.character_seconds(FIRST), 20)

    def test_empty_legacy_history_is_marked_once(self):
        self.assertTrue(metrics.migrate_legacy_usage(FIRST))
        self.assertEqual(metrics.character_seconds(FIRST), 0)
        self.assertFalse(metrics.migrate_legacy_usage(FIRST))

    def test_migration_failure_rolls_back_both_marker_and_total(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('old','2024-01-01',75)")
            db.execute('CREATE TABLE legacy_character_usage_migration '
                       '(id INTEGER PRIMARY KEY, character_id TEXT, status TEXT, seconds REAL)')
            db.execute("CREATE TRIGGER fail_legacy BEFORE INSERT ON legacy_character_usage_migration "
                       "BEGIN SELECT RAISE(ABORT, 'test'); END")
        with self.assertRaises(Exception):
            metrics.migrate_legacy_usage(FIRST)
        self.assertIsNone(metrics.character_seconds(FIRST))
        with closing(metrics._connect()) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM legacy_character_usage_migration').fetchone()[0], 0)
            db.execute('DROP TRIGGER fail_legacy')
        self.assertTrue(metrics.migrate_legacy_usage(FIRST))
        self.assertEqual(metrics.character_seconds(FIRST), 75)

    def test_bad_legacy_usage_is_never_attributed(self):
        with closing(metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions VALUES('bad','2024-01-01',-1)")
        with self.assertRaisesRegex(ValueError, 'invalid_legacy_usage'):
            metrics.migrate_legacy_usage(FIRST)
        self.assertIsNone(metrics.character_seconds(FIRST))
        for bad in (None, 'bad', 'abcdefab-cdef-4def-8def-ABCDEFABCDEF'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'invalid_character'):
                metrics.migrate_legacy_usage(bad)


if __name__ == '__main__':
    unittest.main()
