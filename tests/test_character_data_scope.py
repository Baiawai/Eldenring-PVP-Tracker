import sqlite3
from contextlib import closing
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from application import character_data_scope as scope
from application.leaderboard_namespaces import LeaderboardNamespace


class CharacterDataScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'profile.db'
        self.ident = str(uuid.uuid4())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')

    def select(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO tracker_characters VALUES (?)', (self.ident,))
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (self.ident,))
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")

    def test_current_unassigned_and_legacy_views(self):
        self.assertIsNone(scope.view_character(database_path=self.path))
        self.assertIsNone(scope.require_writable(database_path=self.path))
        self.select()
        self.assertEqual(scope.view_character('current', self.path), self.ident)
        self.assertIsNone(scope.view_character('unassigned', self.path))
        with self.assertRaises(scope.ScopeUnavailable):
            scope.require_writable('unassigned', self.path)
        with self.assertRaises(scope.ScopeUnavailable):
            scope.view_character('all', self.path)

    def test_inconsistent_or_missing_profile_is_not_treated_as_legacy(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (self.ident,))
        for path in (self.path, self.path.parent / 'missing.db'):
            with self.subTest(path=path), self.assertRaises(scope.ScopeUnavailable):
                scope.view_character('unassigned', path)

    def test_attached_transaction_uses_qualified_profile(self):
        self.select()
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('ATTACH DATABASE ? AS character_scope', (str(self.path),))
            with self.assertRaises(scope.ScopeUnavailable):
                scope.current_character_on_connection(db, 'character_scope')
            db.execute('BEGIN')
            self.assertEqual(scope.current_character_on_connection(db, 'character_scope'), self.ident)
            with self.assertRaises(scope.ScopeUnavailable):
                scope.current_character_on_connection(db, 'invalid;drop')

    def test_scope_checks_the_requested_origin_without_changing_public_scope(self):
        self.select()
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        other = LeaderboardNamespace.development('http://127.0.0.1:8001')
        with self.assertRaises(scope.ScopeUnavailable):
            scope.current_character(self.path, namespace=local)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
            db.execute('ALTER TABLE leaderboard_character_protocol ADD COLUMN legacy_character_id TEXT')
            db.execute('UPDATE leaderboard_character_protocol SET legacy_character_id=? WHERE id=1', (self.ident,))
        # A verified historical selection can still own gameplay before a
        # local ranking protocol is staged; this does not grant consent.
        self.assertEqual(scope.current_character(self.path, namespace=local), self.ident)
        self.assertEqual(scope.current_character(self.path), self.ident)
        with patch.object(scope, 'active_namespace', return_value=local):
            self.assertEqual(scope.current_character(self.path), self.ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f'CREATE TABLE {local.quoted("leaderboard_character_protocol")} (id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT)')
            db.execute(f'INSERT INTO {local.quoted("leaderboard_character_protocol")} VALUES(1,?,NULL,NULL)', ('pending',))
            db.execute(f'CREATE TABLE {local.quoted("online_leaderboard")} (id INTEGER PRIMARY KEY,uuid TEXT,token BLOB,server_url TEXT)')
            db.execute(f'INSERT INTO {local.quoted("online_leaderboard")} VALUES(1,?,?,?)', ('local-id', b'token', local.origin))
            db.execute(f'UPDATE {local.quoted("leaderboard_character_protocol")} SET phase=?,server=?,installation=? WHERE id=1',
                       ('adopted', local.origin, 'local-id'))
        self.assertEqual(scope.current_character(self.path, namespace=local), self.ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f'UPDATE {local.quoted("leaderboard_character_protocol")} SET server=? WHERE id=1', (other.origin,))
        with self.assertRaises(scope.ScopeUnavailable):
            scope.current_character(self.path, namespace=local)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f'UPDATE {local.quoted("leaderboard_character_protocol")} SET server=? WHERE id=1', (local.origin,))
        self.assertEqual(scope.current_character(self.path, namespace=local), self.ident)
        self.assertEqual(scope.current_character(self.path), self.ident)
        self.assertEqual(scope.current_character(self.path, namespace=other), self.ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f'CREATE TABLE {other.quoted("leaderboard_character_protocol")} (id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT)')
            db.execute(f'INSERT INTO {other.quoted("leaderboard_character_protocol")} VALUES(1,?,NULL,NULL)', ('invalid',))
        with self.assertRaises(scope.ScopeUnavailable):
            scope.current_character(self.path, namespace=other)
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('ATTACH DATABASE ? AS character_scope', (str(self.path),))
            db.execute('BEGIN')
            self.assertEqual(scope.current_character_on_connection(db, 'character_scope', namespace=local), self.ident)

    def test_offline_scope_requires_durable_local_character_binding(self):
        self.select()
        offline = LeaderboardNamespace.offline()
        with self.assertRaises(scope.ScopeUnavailable):
            scope.current_character(self.path, namespace=offline)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
        self.assertEqual(scope.current_character(self.path, namespace=offline), self.ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE tracker_character_selection SET legacy_state='associated',legacy_character_id=?", (str(uuid.uuid4()),))
        with self.assertRaises(scope.ScopeUnavailable):
            scope.current_character(self.path, namespace=offline)

    def test_legacy_owner_is_frozen_and_must_be_consistent(self):
        self.select()
        other = str(uuid.uuid4())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO tracker_characters VALUES (?)', (other,))
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
            db.execute("UPDATE tracker_character_selection SET selected_id=?, legacy_state='associated', legacy_character_id=? WHERE id=1", (other, self.ident))
        self.assertEqual(scope.current_character(self.path), other)
        self.assertEqual(scope.legacy_character(self.path), self.ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tracker_character_legacy_stats SET character_id=? WHERE id=1', (other,))
        with self.assertRaises(scope.ScopeUnavailable):
            scope.legacy_character(self.path)


if __name__ == '__main__':
    unittest.main()
