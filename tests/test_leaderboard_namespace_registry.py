import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import leaderboard_namespaces as namespaces


class LeaderboardNamespaceRegistryTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('BEGIN IMMEDIATE')
        self.public = namespaces.LeaderboardNamespace.production()
        self.local = namespaces.LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other = namespaces.LeaderboardNamespace.development('http://localhost:8000')
        self.offline = namespaces.LeaderboardNamespace.offline()

    def has_registry(self):
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_namespace_registry'").fetchone())

    def test_production_is_implicit_and_registration_is_idempotent(self):
        self.assertEqual(namespaces.registered_namespaces(self.db), (self.public,))
        self.assertFalse(namespaces.register_namespace(self.db, self.public))
        self.assertFalse(self.has_registry())
        self.assertTrue(namespaces.register_namespace(self.db, self.local))
        self.assertFalse(namespaces.register_namespace(self.db, self.local))
        self.assertTrue(namespaces.register_namespace(self.db, self.other))
        self.assertTrue(namespaces.register_namespace(self.db, self.offline))
        self.assertEqual(set(namespaces.registered_namespaces(self.db)), {self.public, self.local, self.other, self.offline})

    def test_rollback_leaves_no_partial_registry(self):
        namespaces.register_namespace(self.db, self.local)
        self.db.rollback()
        self.assertFalse(self.has_registry())
        self.assertEqual(namespaces.registered_namespaces(self.db), (self.public,))

    def test_persistent_registry_survives_reopen_and_keeps_other_files(self):
        with tempfile.TemporaryDirectory(prefix='namespace-registry-') as directory:
            path = Path(directory) / 'synthetic.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE tracker_characters (value TEXT)')
                db.execute("INSERT INTO tracker_characters VALUES ('preserved')")
                namespaces.register_namespace(db, self.local)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(namespaces.registered_namespaces(db), (self.public, self.local))
                self.assertEqual(db.execute('SELECT value FROM tracker_characters').fetchone(), ('preserved',))

    def test_unknown_active_match_blocks_enumeration_and_registration(self):
        table = self.other.quoted('tracker_character_match_state')
        self.db.execute('CREATE TABLE ' + table + ' (active_character_id TEXT, last_no_result_character_id TEXT)')
        self.db.execute('INSERT INTO ' + table + " VALUES ('unresolved',NULL)")
        before = self.db.total_changes
        with self.assertRaisesRegex(ValueError, 'unknown_pending_match_origin'):
            namespaces.registered_namespaces(self.db)
        with self.assertRaisesRegex(ValueError, 'unknown_pending_match_origin'):
            namespaces.register_namespace(self.db, self.local)
        self.assertEqual(self.db.total_changes, before)
        self.assertFalse(self.has_registry())
        self.assertEqual(self.db.execute('SELECT active_character_id FROM ' + table).fetchone(), ('unresolved',))

    def test_unknown_empty_state_is_not_deleted_or_assigned(self):
        table = self.other.quoted('leaderboard_event_state')
        self.db.execute('CREATE TABLE ' + table + ' (active_match TEXT, last_no_result TEXT)')
        self.db.execute('INSERT INTO ' + table + ' VALUES (NULL,NULL)')
        self.assertTrue(namespaces.register_namespace(self.db, self.local))
        self.assertEqual(namespaces.registered_namespaces(self.db), (self.public, self.local))
        self.assertEqual(self.db.execute('SELECT active_match,last_no_result FROM ' + table).fetchone(), (None, None))

    def test_unknown_truly_empty_table_without_columns_is_tolerated(self):
        table = self.other.quoted('tracker_character_match_state')
        self.db.execute('CREATE TABLE ' + table + ' (placeholder TEXT)')
        self.assertEqual(namespaces.registered_namespaces(self.db), (self.public,))
        self.assertTrue(namespaces.register_namespace(self.db, self.local))
        self.assertEqual(self.db.execute('SELECT count(*) FROM ' + table).fetchone(), (0,))

    def test_unknown_corrections_in_either_match_table_block_without_mutation(self):
        for table_name, columns, value in (
            ('leaderboard_event_state', 'active_match TEXT, last_no_result TEXT', 'public-correction'),
            ('tracker_character_match_state', 'active_character_id TEXT, last_no_result_character_id TEXT', 'character-correction'),
        ):
            with self.subTest(table=table_name):
                table = self.other.quoted(table_name)
                self.db.execute('CREATE TABLE ' + table + ' (' + columns + ')')
                self.db.execute('INSERT INTO ' + table + ' VALUES (NULL,?)', (value,))
                before = self.db.total_changes
                with self.assertRaisesRegex(ValueError, 'unknown_pending_match_origin'):
                    namespaces.registered_namespaces(self.db)
                self.assertEqual(self.db.total_changes, before)
                self.assertEqual(self.db.execute('SELECT * FROM ' + table).fetchone(), (None, value))
                self.db.execute('DROP TABLE ' + table)

    def test_known_active_state_is_enumerated_for_recovery(self):
        namespaces.register_namespace(self.db, self.local)
        table = self.local.quoted('leaderboard_event_state')
        self.db.execute('CREATE TABLE ' + table + ' (active_match TEXT)')
        self.db.execute('INSERT INTO ' + table + " VALUES ('unfinished')")
        self.assertEqual(namespaces.registered_namespaces(self.db), (self.public, self.local))

    def test_malformed_or_inconsistent_registry_fails_closed(self):
        self.db.execute('CREATE TABLE leaderboard_namespace_registry (origin TEXT, prefix TEXT, format_version INTEGER)')
        self.db.execute('INSERT INTO leaderboard_namespace_registry VALUES (?,?,?)', (self.local.origin, self.other.prefix, 1))
        before = self.db.total_changes
        with self.assertRaisesRegex(ValueError, 'invalid_namespace_registry'):
            namespaces.registered_namespaces(self.db)
        with self.assertRaisesRegex(ValueError, 'invalid_namespace_registry'):
            namespaces.register_namespace(self.db, self.other)
        self.assertEqual(self.db.total_changes, before)

    def test_wrong_registry_version_and_duplicate_are_rejected(self):
        self.db.execute('CREATE TABLE leaderboard_namespace_registry (origin TEXT, prefix TEXT, format_version INTEGER)')
        self.db.execute('INSERT INTO leaderboard_namespace_registry VALUES (?,?,?)', (self.local.origin, self.local.prefix, 2))
        with self.assertRaisesRegex(ValueError, 'invalid_namespace_registry'):
            namespaces.registered_namespaces(self.db)
        self.db.execute('UPDATE leaderboard_namespace_registry SET format_version=1')
        self.db.execute('INSERT INTO leaderboard_namespace_registry VALUES (?,?,?)', (self.local.origin, self.local.prefix, 1))
        with self.assertRaisesRegex(ValueError, 'invalid_namespace_registry'):
            namespaces.registered_namespaces(self.db)

    def test_malformed_scoped_match_table_fails_closed(self):
        self.db.execute('CREATE TABLE dev_invalid_tracker_character_match_state (active_character_id TEXT)')
        with self.assertRaisesRegex(ValueError, 'invalid_scoped_match_state'):
            namespaces.registered_namespaces(self.db)

    def test_compiled_build_cannot_register_local_context(self):
        with patch.object(namespaces.sys, 'frozen', True, create=True):
            with self.assertRaisesRegex(ValueError, 'local_namespace_forbidden_in_frozen_build'):
                namespaces.register_namespace(self.db, self.local)
            self.assertFalse(namespaces.register_namespace(self.db, self.public))

    def test_transaction_is_mandatory(self):
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'write_transaction_required'):
            namespaces.register_namespace(self.db, self.local)
        self.assertFalse(self.has_registry())


if __name__ == '__main__':
    unittest.main()
