"""Synthetic migration of the global event scope, never live tracker data."""
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flask import Flask
app = Flask(__name__)
from application import online_leaderboard as ranking, steam_observation_consent as observation
from application.leaderboard_namespaces import LeaderboardNamespace


class ExistingParticipationEventsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = Path(self.temp.name) / 'settings.db'
        self.user = Path(self.temp.name) / 'user.db'
        self.ns = LeaderboardNamespace.production()
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, event_permission INTEGER, delete_pending INTEGER, steam_login_cancel_pending INTEGER, uuid TEXT, token BLOB, server_url TEXT, server_transition_nonce TEXT)')
            db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,0,0,?,?,?,NULL)', ('550e8400-e29b-41d4-a716-446655440000', b'token', 'https://eldenringpvp.com'))
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            observation._schema(db)
            observation.ensure_initial_epochs(db, self.ns, '550e8400-e29b-41d4-a716-446655440001')
        self.patches = [patch.object(ranking, '_db', side_effect=lambda: sqlite3.connect(self.settings, uri=True)),
                        patch.object(ranking, '_base_url', return_value='https://eldenringpvp.com'),
                        patch.object(ranking, 'FROZEN', True), patch.object(ranking, 'STORE_BUILD', True),
                        patch.object(ranking.init, 'database_user', str(self.user)),
                        patch.object(ranking, '_CHARACTER_SELECTION_LOCK', threading.Lock()),
                        patch.object(ranking, '_LOCK', threading.Lock()),
                        patch('application.steam_game_names.rotate_share_token') ,
                        patch('application.steam_game_names.wake_sync')]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def setting(self, sql, args=()):
        with closing(sqlite3.connect(self.settings)) as db, db:
            return db.execute(sql, args).fetchone()

    def epoch(self):
        with closing(sqlite3.connect(self.user)) as db:
            return db.execute("SELECT token FROM steam_observation_authorizations WHERE owner='*'").fetchone()[0]

    def test_existing_enabled_scope_rotates_and_is_not_repeated(self):
        old = self.epoch()
        self.assertTrue(ranking._enable_existing_participation_events(self.ns))
        self.assertNotEqual(old, self.epoch())
        self.assertEqual(self.setting('SELECT event_permission FROM online_leaderboard')[0], 1)
        self.assertFalse(ranking._enable_existing_participation_events(self.ns))

    def test_disabled_missing_identity_mismatch_and_pending_are_not_migrated(self):
        original = self.epoch()
        for update in ("enabled=0", "uuid=NULL", "token=NULL", "server_url='https://different.invalid'", "delete_pending=1", "steam_login_cancel_pending=1", "server_transition_nonce='nonce'"):
            with closing(sqlite3.connect(self.settings)) as db, db:
                db.execute("UPDATE online_leaderboard SET enabled=1, uuid='550e8400-e29b-41d4-a716-446655440000', token=X'01', server_url='https://eldenringpvp.com', delete_pending=0, steam_login_cancel_pending=0, server_transition_nonce=NULL")
                db.execute('UPDATE online_leaderboard SET ' + update)
            self.assertFalse(ranking._enable_existing_participation_events(self.ns), update)
            self.assertEqual(self.setting('SELECT event_permission FROM online_leaderboard')[0], 0)
            self.assertEqual(self.epoch(), original)

    def test_pending_global_withdrawal_blocks_migration(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('INSERT INTO steam_observation_global_withdrawal VALUES (?,1)', ('store:production',))
        old = self.epoch()
        self.assertFalse(ranking._enable_existing_participation_events(self.ns))
        self.assertEqual(old, self.epoch())
        self.assertEqual(self.setting('SELECT event_permission FROM online_leaderboard')[0], 0)


if __name__ == '__main__':
    unittest.main()
