"""Synthetic checks of event isolation; no live tracker data or network."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from application import character_stats, leaderboard_events
from application.leaderboard_namespaces import LeaderboardNamespace


class LeaderboardEventNamespaceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='tracker-origin-events-')
        self.addCleanup(folder.cleanup)
        self.settings = Path(folder.name) / 'settings.db'
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.character = str(uuid.uuid4())
        self.production = LeaderboardNamespace.production()
        self.local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other_local = LeaderboardNamespace.development('http://localhost:8000')
        self.db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
        self.db.execute('INSERT INTO tracker_characters VALUES (?)', (self.character,))
        self.db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_selection VALUES (1,?)', (self.character,))
        self.db.execute('CREATE TABLE tracker_character_stats_fixture(victory INTEGER NOT NULL)')
        self.db.execute('INSERT INTO tracker_character_stats_fixture VALUES(0)')
        for namespace in (self.production, self.local, self.other_local):
            self._create_namespace(namespace)
        self.db.commit()
        encryption = patch.object(leaderboard_events, 'encrypt_value', side_effect=lambda value: value.encode('utf-8'))
        encryption.start()
        self.addCleanup(encryption.stop)

    def _create_namespace(self, namespace):
        def setup(db):
            db.execute('CREATE TABLE ' + namespace.quoted('online_leaderboard') +
                       ' (id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER, '
                       'uuid TEXT,token BLOB,server_url TEXT,server_consent_url TEXT)')
            db.execute('INSERT INTO ' + namespace.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
                       ('fixture-installation', b'fixture-token', namespace.origin, namespace.origin))
        if namespace.origin is None:
            with closing(sqlite3.connect(self.settings)) as db, db:
                setup(db)
        else:
            setup(self.db)
        self.db.execute('CREATE TABLE ' + namespace.quoted('leaderboard_character_protocol') +
                        ' (id INTEGER PRIMARY KEY, phase TEXT NOT NULL, server TEXT, installation TEXT)')
        self.db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_protocol') + "(id,phase) VALUES(1,'pending')")
        self.db.execute('CREATE TABLE ' + namespace.quoted('leaderboard_character_consent') +
                        ' (character_id TEXT PRIMARY KEY, allowed INTEGER NOT NULL)')
        self.db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_consent') +
                        ' VALUES (?,1)', (self.character,))
        leaderboard_events._schema(self.db, namespace=namespace)

    def _outbox(self, namespace):
        rows = self.db.execute('SELECT match_id, kind FROM ' + namespace.quoted('leaderboard_event_outbox') +
                               ' ORDER BY rowid').fetchall()
        return [(match, kind.decode('utf-8')) for match, kind in rows]

    def _state(self, namespace, mode='Invasion'):
        return self.db.execute('SELECT active_match,last_no_result FROM ' +
                               namespace.quoted('leaderboard_event_state') + ' WHERE mode=?', (mode,)).fetchone()

    def _delta(self, namespace, args, mode='Invasion'):
        leaderboard_events.record_delta(self.db, mode, args, self.settings, namespace=namespace)

    def test_two_origins_keep_match_and_correction_histories_separate(self):
        start = (0, 0, 0, 1, 0, 0, 0, 0, 0)
        no_result = (0, 0, 0, 0, 1, 0, 0, 0, 0)
        victory = (1, 0, 0, 0, 0, 0, 0, 0, 0)
        self._delta(self.production, start)
        self._delta(self.local, start)
        public_match, local_match = self._state(self.production)[0], self._state(self.local)[0]
        self.assertNotEqual(public_match, local_match)
        self._delta(self.local, no_result)
        leaderboard_events.record_correction(self.db, 'Invasion', self.settings, namespace=self.local)
        self.assertEqual(self._state(self.production), (public_match, None))
        self.assertEqual(self._outbox(self.production), [(public_match, 'start')])
        self.assertEqual(self._outbox(self.local), [(local_match, 'start'), (local_match, 'no_result'),
                                                  (local_match, 'correct_connection_error')])
        self._delta(self.production, victory)
        self.assertEqual(self._outbox(self.production), [(public_match, 'start'), (public_match, 'victory')])
        self.assertEqual(self._outbox(self.other_local), [])

    def test_consent_is_per_origin_and_late_opt_in_cannot_publish_an_old_start(self):
        table = self.local.quoted('leaderboard_character_consent')
        self.db.execute('UPDATE ' + table + ' SET allowed=0 WHERE character_id=?', (self.character,))
        start = (0, 0, 0, 1, 0, 0, 0, 0, 0)
        self._delta(self.local, start)
        self._delta(self.production, start)
        self.db.execute('UPDATE ' + table + ' SET allowed=1 WHERE character_id=?', (self.character,))
        victory = (1, 0, 0, 0, 0, 0, 0, 0, 0)
        self._delta(self.local, victory)
        self._delta(self.production, victory)
        self.assertEqual(self._outbox(self.local), [])
        self.assertEqual([kind for _, kind in self._outbox(self.production)], ['start', 'victory'])

    def test_missing_local_settings_do_not_inherit_public_permission(self):
        self.db.execute('DROP TABLE ' + self.local.quoted('online_leaderboard'))
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self.assertEqual(self._outbox(self.local), [])
        self._delta(self.production, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self.assertEqual([kind for _, kind in self._outbox(self.production)], ['start'])

    def test_missing_settings_database_does_not_get_created_for_local_origin(self):
        missing = self.settings.with_name('nonexistent.db')
        leaderboard_events.record_delta(self.db, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0),
                                        missing, namespace=self.local)
        self.assertFalse(missing.exists())
        self.assertEqual([kind for _, kind in self._outbox(self.local)], ['start'])

    def test_missing_local_protocol_does_not_block_gameplay_statistics(self):
        self.db.execute('DROP TABLE ' + self.local.quoted('leaderboard_character_protocol'))
        self.db.execute('UPDATE tracker_character_stats_fixture SET victory=1')
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self._delta(self.local, (1, 0, 0, 0, 0, 0, 0, 0, 0))
        leaderboard_events.record_correction(self.db, 'Invasion', self.settings, namespace=self.local)
        leaderboard_events.record_independent_victory(self.db, 'Defense', self.settings, namespace=self.local)
        self.assertEqual(self.db.execute('SELECT victory FROM tracker_character_stats_fixture').fetchone()[0], 1)
        self.assertEqual(self._outbox(self.local), [])
        self.assertIsNone(self._state(self.local))
        self.assertEqual(self._outbox(self.production), [])

    def test_new_local_identity_can_queue_offline_only_after_its_own_consent(self):
        self.db.execute('UPDATE ' + self.local.quoted('online_leaderboard') +
                        ' SET uuid=NULL,token=NULL,server_url=NULL,server_consent_url=?', (self.local.origin,))
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self.assertEqual([kind for _, kind in self._outbox(self.local)], ['start'])
        self.assertEqual(self._outbox(self.production), [])

    def test_new_local_identity_needs_explicit_event_and_character_permissions(self):
        self.db.execute('UPDATE ' + self.local.quoted('online_leaderboard') +
                        ' SET uuid=NULL,token=NULL,server_url=NULL,server_consent_url=?,event_permission=0',
                        (self.local.origin,))
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self._delta(self.local, (1, 0, 0, 0, 0, 0, 0, 0, 0))
        self.assertEqual(self._outbox(self.local), [])
        self.db.execute('UPDATE ' + self.local.quoted('online_leaderboard') + ' SET event_permission=1')
        self.db.execute('DROP TABLE ' + self.local.quoted('leaderboard_character_consent'))
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self._delta(self.local, (1, 0, 0, 0, 0, 0, 0, 0, 0))
        self.assertEqual(self._outbox(self.local), [])
        self.assertEqual(self._outbox(self.production), [])

    def test_missing_or_foreign_local_authorization_cannot_use_public_identity(self):
        table = self.local.quoted('online_leaderboard')
        cases = [
            ('no explicit origin', None, None, None, None),
            ('different explicit origin', None, None, None, 'http://localhost:8000'),
            ('token only', None, b'token', None, self.local.origin),
            ('id only', 'fixture-id', None, None, self.local.origin),
            ('origin only', None, None, self.local.origin, self.local.origin),
            ('missing token', 'fixture-id', None, self.local.origin, self.local.origin),
            ('missing id', None, b'token', self.local.origin, self.local.origin),
            ('foreign server', 'fixture-id', b'token', 'https://eldenringpvp.com', self.local.origin),
            ('conflicting consent origin', 'fixture-id', b'token', self.local.origin, 'http://localhost:8000'),
            ('missing consent origin with identity', 'fixture-id', b'token', self.local.origin, None),
        ]
        for label, ident, token, server, consent_origin in cases:
            with self.subTest(label=label):
                self.db.execute('UPDATE ' + table + ' SET uuid=?,token=?,server_url=?,server_consent_url=?',
                                (ident, token, server, consent_origin))
                if any((ident, token, server)) and not (ident and token and server == self.local.origin):
                    with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
                        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
                else:
                    self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
                    self._delta(self.local, (1, 0, 0, 0, 0, 0, 0, 0, 0))
                self.assertEqual(self._outbox(self.local), [])
                self.assertEqual(self._outbox(self.production), [])

    def test_foreign_or_partial_protocol_cannot_enqueue_or_select_character(self):
        table = self.local.quoted('leaderboard_character_protocol')
        for phase, server, installation in (
                ('adopted', self.other_local.origin, 'fixture-installation'),
                ('adopted', self.local.origin, 'other-installation'),
                ('adopted', None, None),
                ('pending', self.local.origin, None),
                ('pending', None, 'fixture-installation')):
            with self.subTest(phase=phase, server=server, installation=installation):
                self.db.execute('UPDATE ' + table + ' SET phase=?,server=?,installation=?',
                                (phase, server, installation))
                with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
                    self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
                with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
                    character_stats.selected_character(self.db, namespace=self.local)
                self.assertEqual(self._outbox(self.local), [])
        self.db.execute('UPDATE ' + table + " SET phase='adopted',server=?,installation=?",
                        (self.local.origin, 'fixture-installation'))
        self.assertEqual(character_stats.selected_character(self.db, namespace=self.local), self.character)
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self.assertEqual([kind for _, kind in self._outbox(self.local)], ['start'])

    def test_failure_rolls_back_both_gameplay_stats_and_local_outbox(self):
        self._delta(self.production, (0, 0, 0, 1, 0, 0, 0, 0, 0))
        self.db.commit()
        before = self._outbox(self.production)
        self.db.execute('BEGIN')
        with patch.object(character_stats, '_encrypt', side_effect=lambda value: value.encode('utf-8')), \
                patch.object(character_stats, '_decrypt', side_effect=lambda value: value):
            character_stats.record_delta(self.db, self.character, 'Invasion', (0, 0, 0, 1, 0, 0, 0, 0, 0))
            with patch.object(leaderboard_events, '_append', side_effect=sqlite3.OperationalError('fixture failure')):
                with self.assertRaises(sqlite3.OperationalError):
                    self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0))
            self.db.rollback()
            self.assertEqual(character_stats.snapshot(self.db, self.character)['Invasion']['combats'], 0)
        self.assertEqual(self._outbox(self.local), [])
        self.assertIsNone(self._state(self.local))
        self.assertEqual(self._outbox(self.production), before)

    def test_inferred_defense_victory_does_not_touch_public_queue(self):
        leaderboard_events.record_independent_victory(self.db, 'Defense', self.settings,
                                                      active_match_pending=True, namespace=self.local)
        self.assertEqual([kind for _, kind in self._outbox(self.local)], ['defense_extra_victory'])
        self.assertEqual(self._outbox(self.production), [])

    def test_same_origin_requires_exact_namespace_including_hostname(self):
        self._delta(self.local, (0, 0, 0, 1, 0, 0, 0, 0, 0), mode='Arena')
        self.assertEqual([kind for _, kind in self._outbox(self.local)], ['start'])
        self.assertEqual(self._outbox(self.other_local), [])
        self.assertEqual(self._outbox(self.production), [])


if __name__ == '__main__':
    unittest.main()
