"""Per-character decisions and legacy import on disposable SQLite files."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import patch

from application import character_consent
from application.character_service import _global_participation
from application.leaderboard_namespaces import LeaderboardNamespace


LEGACY = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'


class CharacterConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'isolated.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY,payload BLOB)')
            db.executemany('INSERT INTO tracker_characters VALUES(?,?)', [(LEGACY, b'a'), (OTHER, b'b')])
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (LEGACY, LEGACY))
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (LEGACY,))
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,legacy_character_id TEXT,phase TEXT,server TEXT,installation TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending',NULL,NULL)", (LEGACY,))

    def test_no_decision_is_not_permission_and_reading_does_not_write(self):
        before = self.path.read_bytes()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(character_consent.decision(db, LEGACY))
            self.assertFalse(character_consent.allowed(db, LEGACY))
        self.assertEqual(before, self.path.read_bytes())

    def test_withdrawal_invalidates_pending_ping_authorization_even_if_regranted(self):
        invalidations = []
        history = types.SimpleNamespace(invalidate_peer_ping_authorization=lambda: invalidations.append(1))
        with patch.dict('sys.modules', {'application.steam_history': history}):
            with closing(sqlite3.connect(self.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                character_consent.set_decision(db, LEGACY, True)
                self.assertEqual(invalidations, [1])
                character_consent.set_decision(db, LEGACY, True)
                self.assertEqual(invalidations, [1])
                character_consent.set_decision(db, LEGACY, False)
                character_consent.set_decision(db, LEGACY, True)
                self.assertEqual(invalidations, [1, 1, 1])
                db.rollback()

    def test_namespaced_decisions_and_withdrawals_do_not_affect_other_origins(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        other = LeaderboardNamespace.development('http://127.0.0.1:8001')
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, LEGACY, True)
            character_consent.set_decision(db, LEGACY, True, namespace=local)
            character_consent.set_decision(db, LEGACY, False, namespace=other)
            self.assertIsNone(character_consent.decision(db, OTHER, namespace=local))
            self.assertTrue(character_consent.allowed(db, LEGACY))
            self.assertTrue(character_consent.allowed(db, LEGACY, namespace=local))
            self.assertFalse(character_consent.allowed(db, LEGACY, namespace=other))
            db.execute(f'CREATE TABLE {local.quoted("leaderboard_character_matches")} (match_id TEXT,character_id TEXT,consented INTEGER)')
            db.execute(f'INSERT INTO {local.quoted("leaderboard_character_matches")} VALUES(?,?,1)', ('match-local', LEGACY))
            db.execute('CREATE TABLE leaderboard_character_matches (match_id TEXT,character_id TEXT,consented INTEGER)')
            db.execute('INSERT INTO leaderboard_character_matches VALUES(?,?,1)', ('match-public', LEGACY))
            character_consent.set_decision(db, LEGACY, False, namespace=local)
            self.assertEqual(db.execute(f'SELECT consented FROM {local.quoted("leaderboard_character_matches")}').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT consented FROM leaderboard_character_matches').fetchone()[0], 1)
            self.assertTrue(character_consent.allowed(db, LEGACY))
            self.assertFalse(character_consent.allowed(db, LEGACY, namespace=local))
            db.rollback()
            self.assertIsNone(character_consent.decision(db, LEGACY))
            self.assertIsNone(character_consent.decision(db, LEGACY, namespace=local))

    def test_offline_namespace_cannot_grant_a_network_consent(self):
        offline = LeaderboardNamespace.offline()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'not_configured'):
                character_consent.set_decision(db, LEGACY, True, namespace=offline)
            self.assertFalse(character_consent.allowed(db, LEGACY, namespace=offline))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                        (offline.table('leaderboard_character_consent'),)).fetchone())
            db.rollback()

    def test_missing_settings_table_or_row_is_a_new_disabled_installation(self):
        settings = self.path.parent / 'settings.db'
        with closing(sqlite3.connect(settings)) as db:
            db.execute('CREATE TABLE unrelated(id INTEGER)')
        ranking = types.SimpleNamespace(_database=lambda: settings)
        before = settings.read_bytes()
        self.assertIs(_global_participation(ranking), False)
        self.assertEqual(settings.read_bytes(), before)
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard(id INTEGER PRIMARY KEY,enabled INTEGER,delete_pending INTEGER)')
        self.assertIs(_global_participation(ranking), False)
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('INSERT INTO online_leaderboard VALUES (2,1,0)')
        self.assertIsNone(_global_participation(ranking))
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('DELETE FROM online_leaderboard')
            db.execute('INSERT INTO online_leaderboard VALUES (1,2,0)')
        self.assertIsNone(_global_participation(ranking))
        self.assertIsNone(_global_participation(types.SimpleNamespace(_database=lambda: self.path.parent / 'missing.db')))

    def test_only_historical_profile_inherits_active_global_consent_once(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            self.assertTrue(character_consent.migrate_legacy(db, True))
            db.commit()
            self.assertTrue(character_consent.decision(db, LEGACY))
            self.assertIsNone(character_consent.decision(db, OTHER))
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, LEGACY, False)
            self.assertFalse(character_consent.migrate_legacy(db, True))
            db.commit()
            self.assertFalse(character_consent.allowed(db, LEGACY))

    def test_disabled_global_does_not_consent_after_later_opt_in(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            self.assertTrue(character_consent.migrate_legacy(db, False))
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            self.assertFalse(character_consent.migrate_legacy(db, True))
            db.commit()
            self.assertIsNone(character_consent.decision(db, LEGACY))

    def test_global_change_while_save_is_loading_cannot_create_consent(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM tracker_character_selection')
            self.assertFalse(character_consent.migrate_legacy(db, False))
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (LEGACY, LEGACY))
            self.assertTrue(character_consent.migrate_legacy(db, True))
            db.commit()
            self.assertIsNone(character_consent.decision(db, LEGACY))

    def test_conflicting_legacy_binding_cannot_inherit(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('UPDATE tracker_character_legacy_stats SET character_id=?', (OTHER,))
            with self.assertRaises(ValueError):
                character_consent.migrate_legacy(db, True)
            db.rollback()
            self.assertIsNone(character_consent.decision(db, LEGACY))

    def test_update_requires_real_uuid_boolean_and_transaction(self):
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(ValueError):
                character_consent.set_decision(db, LEGACY, True)
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(ValueError):
                character_consent.set_decision(db, LEGACY, 1)
            with self.assertRaises(ValueError):
                character_consent.set_decision(db, 'bad', True)
            with self.assertRaises(ValueError):
                character_consent.set_decision(db, '33333333-3333-4333-8333-333333333333', True)
            character_consent.set_decision(db, OTHER, True)
            db.rollback()
            self.assertIsNone(character_consent.decision(db, OTHER))

    def test_withdrawal_quarantines_tagged_and_bound_legacy_events_without_deleting_them(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE leaderboard_event_outbox(event_id TEXT PRIMARY KEY,match_id TEXT)')
            db.executemany('INSERT INTO leaderboard_event_outbox VALUES (?,?)',
                           [('own','m1'),('old','m2'),('other','m3'),('unbound','m4')])
            db.execute('CREATE TABLE leaderboard_character_events(event_id TEXT PRIMARY KEY,character_id TEXT)')
            db.executemany('INSERT INTO leaderboard_character_events VALUES (?,?)', [('own',LEGACY),('other',OTHER)])
            db.execute('CREATE TABLE leaderboard_character_legacy_events(event_id TEXT PRIMARY KEY)')
            db.execute("INSERT INTO leaderboard_character_legacy_events VALUES ('old')")
            db.execute('CREATE TABLE leaderboard_character_matches(match_id TEXT PRIMARY KEY,character_id TEXT,consented INTEGER)')
            db.execute("INSERT INTO leaderboard_character_matches VALUES ('m1',?,1)", (LEGACY,))
            db.execute('CREATE TABLE leaderboard_character_baseline_events(character_id TEXT,event_id TEXT)')
            db.execute('INSERT INTO leaderboard_character_baseline_events VALUES (?,?)', (LEGACY,'own'))
            db.execute('CREATE TABLE leaderboard_baseline_events(event_id TEXT PRIMARY KEY)')
            db.execute("INSERT INTO leaderboard_baseline_events VALUES ('old')")
            character_consent.set_decision(db, LEGACY, True)
            character_consent.set_decision(db, LEGACY, False)
            character_consent.set_decision(db, LEGACY, True)
            db.commit()
            self.assertEqual({r[0] for r in db.execute('SELECT event_id FROM leaderboard_character_withdrawn_events')}, {'own','old'})
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 4)
            self.assertEqual(db.execute('SELECT consented FROM leaderboard_character_matches').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_character_baseline_events').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_baseline_events').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
