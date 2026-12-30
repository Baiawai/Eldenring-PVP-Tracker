import json
import sqlite3
import sys
import types
import unittest
import uuid
from unittest.mock import patch

from application import character_stats as stats
from application.leaderboard_namespaces import LeaderboardNamespace, registered_namespaces


class CharacterStatsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.ident = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.encrypt = patch.object(stats, '_encrypt', side_effect=lambda value: value.encode('utf-8'))
        self.decrypt = patch.object(stats, '_decrypt', side_effect=lambda value: value)
        self.encrypt.start()
        self.decrypt.start()
        self.addCleanup(self.encrypt.stop)
        self.addCleanup(self.decrypt.stop)

    def begin(self):
        self.db.execute('BEGIN IMMEDIATE')

    def test_separates_characters_and_modes_and_rolls_back(self):
        self.begin()
        stats.record_delta(self.db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        stats.record_delta(self.db, self.ident, 'Arena', (1, 0, 0, 0, 0, 0, 0, 0, 0))
        stats.record_delta(self.db, self.other, 'Defense', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        self.db.commit()
        self.assertEqual(stats.snapshot(self.db, self.ident)['Arena']['victory'], 1)
        self.assertEqual(stats.snapshot(self.db, self.ident)['Defense']['combats'], 0)
        self.assertEqual(stats.snapshot(self.db, self.other)['Defense']['combats'], 1)
        self.begin()
        stats.record_delta(self.db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        self.db.rollback()
        self.assertEqual(stats.snapshot(self.db, self.ident)['Arena']['combats'], 1)

    def test_only_a_repeated_same_character_arena_start_can_resume(self):
        begin = (0, 0, 0, 1, 0, 0, 1, 0, 0)
        self.begin()
        stats.record_delta(self.db, self.ident, 'Arena', begin)
        self.db.commit()
        self.begin()
        with self.assertRaises(stats.ArenaMatchAlreadyActive):
            stats.record_delta(self.db, self.ident, 'Arena', begin)
        self.db.rollback()
        self.begin()
        with self.assertRaisesRegex(ValueError, 'character_match_active') as conflict:
            stats.record_delta(self.db, self.other, 'Arena', begin)
        self.assertNotIsInstance(conflict.exception, stats.ArenaMatchAlreadyActive)
        self.db.rollback()
        self.begin()
        stats.record_delta(self.db, self.ident, 'Arena', (1, 0, 0, 0, 0, 0, 0, 0, 0))
        self.db.commit()
        arena = stats.snapshot(self.db, self.ident)['Arena']
        self.assertEqual((arena['combats'], arena['victory']), (1, 1))

    def test_last_played_mode_tracks_confirmed_starts_per_character_atomically(self):
        self.assertIsNone(stats.last_played_mode(self.db, self.ident))
        self.begin()
        stats.record_delta(self.db, self.ident, 'Invasion', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        stats.record_delta(self.db, self.ident, 'Invasion', (1, 0, 0, 0, 0, 0, 0, 0, 0))
        stats.record_delta(self.db, self.other, 'Defense', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        self.db.commit()
        self.assertEqual(stats.last_played_mode(self.db, self.ident), 'Invasion')
        self.assertEqual(stats.last_played_mode(self.db, self.other), 'Defense')
        self.begin()
        stats.record_delta(self.db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        self.db.rollback()
        self.assertEqual(stats.last_played_mode(self.db, self.ident), 'Invasion')
        self.assertEqual(stats.last_played_mode(self.db, self.other), 'Defense')

    def test_last_played_mode_rejects_corrupt_values(self):
        self.db.execute('CREATE TABLE tracker_character_last_mode (character_id TEXT PRIMARY KEY, mode TEXT NOT NULL)')
        self.db.execute('INSERT INTO tracker_character_last_mode VALUES (?,?)', (self.ident, 'Invalid'))
        with self.assertRaisesRegex(ValueError, 'invalid_last_played_mode'):
            stats.last_played_mode(self.db, self.ident)

    def test_match_registers_local_origin_atomically_with_shared_statistics(self):
        for namespace in (LeaderboardNamespace.development('http://127.0.0.1:8000'),
                          LeaderboardNamespace.offline()):
            with self.subTest(origin=namespace.origin):
                db = sqlite3.connect(':memory:')
                try:
                    db.execute('BEGIN IMMEDIATE')
                    stats.record_delta(db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), namespace=namespace)
                    self.assertIn(namespace, registered_namespaces(db))
                    self.assertEqual(stats.snapshot(db, self.ident)['Arena']['combats'], 1)
                    db.rollback()
                    self.assertEqual(registered_namespaces(db), (LeaderboardNamespace.production(),))
                    self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                                 (namespace.table('tracker_character_match_state'),)).fetchone())
                    db.execute('BEGIN IMMEDIATE')
                    stats.record_delta(db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), namespace=namespace)
                    db.commit()
                    self.assertIn(namespace, registered_namespaces(db))
                    self.assertEqual(stats.snapshot(db, self.ident)['Arena']['combats'], 1)
                    self.assertEqual(db.execute('SELECT active_character_id FROM ' +
                                                namespace.quoted('tracker_character_match_state') +
                                                " WHERE mode='Arena'").fetchone()[0], self.ident)
                finally:
                    db.close()

    def test_reclassifies_only_a_recorded_invasion(self):
        self.begin()
        stats.record_delta(self.db, self.ident, 'Invasion', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        stats.record_delta(self.db, self.ident, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0))
        stats.record_connection_correction(self.db, self.ident, 'Invasion')
        self.db.commit()
        values = stats.snapshot(self.db, self.ident)['Invasion']
        self.assertEqual((values['combats'], values['noResult'], values['connexionError']), (1, 0, 1))
        self.begin()
        with self.assertRaises(ValueError):
            stats.record_connection_correction(self.db, self.ident, 'Invasion')
        self.db.rollback()

    def test_legacy_totals_are_attached_once_without_touching_legacy_data(self):
        initial = {mode: stats._values({'victory': 4, 'combats': 7}) for mode in stats.MODES}
        fixture = types.ModuleType('application.leaderboard_baseline')
        fixture._snapshot = lambda db: initial
        with patch.dict(sys.modules, {'application.leaderboard_baseline': fixture}):
            self.begin()
            self.assertTrue(stats.legacy_snapshot(self.db, self.ident))
            self.assertFalse(stats.legacy_snapshot(self.db, self.ident))
            with self.assertRaisesRegex(ValueError, 'legacy_already_associated'):
                stats.legacy_snapshot(self.db, self.other)
            self.db.commit()
        self.assertEqual(stats.snapshot(self.db, self.ident), initial)
        self.assertEqual(stats.snapshot(self.db, self.other)['Arena']['victory'], 0)

    def test_refuses_writes_outside_a_transaction_and_invalid_events(self):
        with self.assertRaisesRegex(ValueError, 'write_transaction_required'):
            stats.record_delta(self.db, self.ident, 'Arena', (0,) * 9)
        self.begin()
        with self.assertRaises(ValueError):
            stats.record_delta(self.db, self.ident, 'Arena', (1, 0, 0, 1, 0, 0, 0, 0, 0), independent_victory=True)
        self.db.rollback()

    def test_partially_staged_selection_fails_closed(self):
        self.db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_selection VALUES(1,?)', (self.ident,))
        self.db.commit()
        self.begin()
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.record_selected_delta(self.db, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        self.db.rollback()

    def test_late_correction_stays_with_the_original_character(self):
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT)')
        self.db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, phase TEXT, legacy_character_id TEXT)')
        self.db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.ident,), (self.other,)])
        self.db.execute('INSERT INTO tracker_character_selection VALUES(1,?)', (self.ident,))
        self.db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending',?)", (self.ident,))
        self.db.commit()
        self.begin()
        stats.record_selected_delta(self.db, 'Invasion', (0, 0, 0, 1, 0, 0, 1, 0, 0))
        stats.record_selected_delta(self.db, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0))
        self.db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.other,))
        self.assertEqual(stats.record_selected_connection_correction(self.db, 'Invasion'), self.ident)
        self.db.commit()
        self.assertEqual(stats.snapshot(self.db, self.ident)['Invasion']['connexionError'], 1)
        self.assertEqual(stats.snapshot(self.db, self.other)['Invasion']['connexionError'], 0)

    def test_offline_selection_uses_verified_gameplay_binding_without_network_protocol(self):
        offline = LeaderboardNamespace.offline()
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
        self.db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.ident,), (self.other,)])
        self.db.execute('CREATE TABLE tracker_character_selection '
                        '(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
        self.db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (self.ident,))
        self.db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
        self.db.commit()
        self.begin()
        self.assertEqual(stats.selected_character(self.db, namespace=offline), self.ident)
        stats.record_selected_delta(self.db, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), namespace=offline)
        stats.record_selected_delta(self.db, 'Arena', (1, 0, 0, 0, 0, 0, 0, 0, 0), namespace=offline)
        self.db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.other,))
        self.assertEqual(stats.selected_character(self.db, namespace=offline), self.other)
        stats.record_selected_delta(self.db, 'Defense', (0, 0, 0, 1, 0, 0, 0, 0, 0), namespace=offline)
        self.assertEqual(stats.snapshot(self.db, self.ident)['Arena']['victory'], 1)
        self.assertEqual(stats.snapshot(self.db, self.other)['Defense']['combats'], 1)
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_protocol'").fetchone())
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                         (offline.table('leaderboard_character_protocol'),)).fetchone())
        self.db.commit()

    def test_offline_selection_refuses_missing_or_conflicting_binding(self):
        offline = LeaderboardNamespace.offline()
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
        self.db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.ident,), (self.other,)])
        self.db.execute('CREATE TABLE tracker_character_selection '
                        '(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
        self.db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (self.ident, self.ident))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.selected_character(self.db, namespace=offline)
        self.db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.other,))
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.selected_character(self.db, namespace=offline)

    def test_local_fallback_requires_complete_consistent_historical_binding(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
        self.db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.ident,), (self.other,)])
        self.db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
        self.db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (self.other, self.ident))
        self.db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,phase TEXT,legacy_character_id TEXT)')
        self.db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending',?)", (self.ident,))
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.selected_character(self.db, namespace=local)
        self.db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
        self.assertEqual(stats.selected_character(self.db, namespace=local), self.other)
        self.db.execute('UPDATE leaderboard_character_protocol SET legacy_character_id=?', (self.other,))
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.selected_character(self.db, namespace=local)
        self.db.execute('UPDATE leaderboard_character_protocol SET legacy_character_id=?', (self.ident,))
        self.db.execute('UPDATE tracker_character_selection SET legacy_character_id=?', (self.other,))
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            stats.selected_character(self.db, namespace=local)


if __name__ == '__main__':
    unittest.main()
