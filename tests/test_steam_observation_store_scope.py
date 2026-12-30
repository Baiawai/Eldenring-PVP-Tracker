import sqlite3
import threading
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch

import application
from application import runtime_paths, steam_observation_consent, steam_observation_store_scope
from application.leaderboard_namespaces import LeaderboardNamespace


class StoreObservationScopeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.owner, self.installation = str(uuid.uuid4()), str(uuid.uuid4())
        self.ns = LeaderboardNamespace.production()
        self.db.execute('CREATE TABLE online_leaderboard (id INTEGER,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER,uuid TEXT,token TEXT,server_url TEXT,server_consent_url TEXT)')
        self.db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1,?,?,?,?)',
                        (self.installation, 'synthetic-token', 'https://eldenringpvp.com', 'https://eldenringpvp.com'))
        self.db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER,phase TEXT,server TEXT,installation TEXT)')
        self.db.execute('INSERT INTO leaderboard_character_protocol VALUES(1,?,?,?)',
                        ('adopted', 'https://eldenringpvp.com', self.installation))
        self.db.execute('CREATE TABLE leaderboard_character_consent (character_id TEXT,allowed INTEGER)')
        self.db.execute('INSERT INTO leaderboard_character_consent VALUES (?,1)', (self.owner,))
        self.db.commit()
        self.db.execute('BEGIN IMMEDIATE')
        steam_observation_consent.set_publication_consent(self.db, self.ns, self.owner, True)
        self.epochs = steam_observation_consent.ensure_initial_epochs(self.db, self.ns, self.owner)
        self.db.commit()
        self.db.execute('BEGIN')
        self.patches = [patch.object(runtime_paths, 'FROZEN', True), patch.object(runtime_paths, 'STORE_BUILD', True),
                        patch('application.character_data_scope.current_character_on_connection', return_value=self.owner)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_requires_exact_store_runtime_origin_and_consent(self):
        result = steam_observation_store_scope.capture_on_connection(self.db, self.ns)
        self.assertEqual(result['character_id'], self.owner)
        self.assertEqual(result['epochs'], self.epochs)
        self.assertEqual(result['origin_key'], steam_observation_consent.provenance_key(self.ns, self.installation, self.owner, self.epochs))
        for column, value in (('event_permission', 0), ('event_permission', 2), ('enabled', 0), ('enabled', 2),
                              ('delete_pending', 1), ('delete_pending', None),
                              ('server_url', 'https://invalid.example'), ('server_consent_url', None)):
            self.db.execute('SAVEPOINT modified')
            self.db.execute('UPDATE online_leaderboard SET ' + column + '=?', (value,))
            self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
            self.db.execute('ROLLBACK TO modified')
            self.db.execute('RELEASE modified')
        self.db.execute('UPDATE leaderboard_character_consent SET allowed=0')
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))

    def test_rejects_non_store_runtime_old_identity_and_missing_epochs(self):
        with patch.object(runtime_paths, 'STORE_BUILD', False):
            self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(
            self.db, LeaderboardNamespace.development('http://127.0.0.1:8000')))
        self.db.execute('UPDATE leaderboard_character_protocol SET installation=?', (str(uuid.uuid4()),))
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.db.execute('UPDATE leaderboard_character_protocol SET installation=?', (self.installation,))
        self.db.execute('DELETE FROM steam_observation_authorizations WHERE owner=?', (self.owner,))
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))

    def test_reads_separate_attached_settings_database_in_same_transaction(self):
        self.db.rollback()
        self.db.execute("ATTACH DATABASE ':memory:' AS store_settings")
        self.db.execute('CREATE TABLE store_settings.online_leaderboard AS SELECT * FROM main.online_leaderboard')
        self.db.execute('DROP TABLE main.online_leaderboard')
        self.db.commit()
        self.db.execute('BEGIN')
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        captured = steam_observation_store_scope.capture_on_connection(self.db, self.ns, settings_schema='store_settings')
        self.assertEqual(captured['character_id'], self.owner)
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns, settings_schema='bad;schema'))

    def test_bundle_consent_never_transfers_to_another_installation(self):
        # A standalone legacy consent has no bundle row and remains valid.
        self.assertIsNotNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.db.execute('CREATE TABLE leaderboard_character_bundle '
                        '(character_id TEXT PRIMARY KEY, version TEXT, server TEXT, installation TEXT)')
        self.db.execute('INSERT INTO leaderboard_character_bundle VALUES (?,?,?,?)',
                        (self.owner, 'ranking-bundle-v1', 'https://eldenringpvp.com', None))
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.db.execute('UPDATE leaderboard_character_bundle SET installation=?', (str(uuid.uuid4()),))
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.db.execute('UPDATE leaderboard_character_bundle SET installation=?', (self.installation,))
        self.assertIsNotNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
        self.db.execute("UPDATE leaderboard_character_bundle SET version='unknown'")
        self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))

    def test_temporary_database_failure_is_retryable_without_inventing_consent(self):
        with patch('application.character_data_scope.current_character_on_connection',
                   side_effect=sqlite3.OperationalError('database is locked')):
            self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
            with self.assertRaises(sqlite3.OperationalError):
                steam_observation_store_scope.capture_on_connection(self.db, self.ns, retry_database_errors=True)
        with patch('application.character_bundle_consent.allows_identity',
                   side_effect=sqlite3.OperationalError('database is locked')):
            self.assertIsNone(steam_observation_store_scope.capture_on_connection(self.db, self.ns))
            with self.assertRaises(sqlite3.OperationalError):
                steam_observation_store_scope.capture_on_connection(self.db, self.ns, retry_database_errors=True)

    def test_reauthorization_does_not_make_an_old_observation_shareable(self):
        captured = steam_observation_store_scope.capture_on_connection(self.db, self.ns)
        metadata = {'_directory_character': self.owner, '_directory_origin': captured['origin_key']}
        grants = {self.owner: self.epochs}
        self.assertEqual(steam_observation_store_scope.scope_for_metadata(
            self.ns, self.installation, metadata, self.owner, grants), self.epochs)
        wire = [{'observation_character_id': self.owner, 'observation_global_epoch': self.epochs[0],
                 'observation_character_epoch': self.epochs[1]}]
        self.assertTrue(steam_observation_store_scope.batch_uses_acknowledged_epochs(wire, grants))
        names = dict(wire[0], game_names=['Synthetic'], game_names_character_id=self.owner,
                     game_names_global_epoch=self.epochs[0], game_names_character_epoch=self.epochs[1])
        self.assertTrue(steam_observation_store_scope.batch_uses_acknowledged_epochs([names], grants))
        names['game_names_character_epoch'] = str(uuid.uuid4())
        self.assertFalse(steam_observation_store_scope.batch_uses_acknowledged_epochs([names], grants))
        new_grants = {self.owner: (self.epochs[0], str(uuid.uuid4()))}
        self.assertIsNone(steam_observation_store_scope.scope_for_metadata(
            self.ns, self.installation, metadata, self.owner, new_grants))
        self.assertFalse(steam_observation_store_scope.batch_uses_acknowledged_epochs(wire, new_grants))
        self.assertIsNone(steam_observation_store_scope.scope_for_metadata(
            self.ns, str(uuid.uuid4()), metadata, self.owner, grants))
        metadata['_directory_origin'] = 'é' * 64
        self.assertIsNone(steam_observation_store_scope.scope_for_metadata(
            self.ns, self.installation, metadata, self.owner, grants))

    def test_scoped_send_rechecks_context_and_epochs_under_guards(self):
        sent = []
        selection, sync_lock = threading.Lock(), threading.RLock()
        wire = [{'observation_character_id': self.owner, 'observation_global_epoch': self.epochs[0],
                 'observation_character_epoch': self.epochs[1]}]
        kwargs = {'selection_lock': selection, 'synchronization_lock': sync_lock,
                  'context': ('synthetic',), 'current_context': lambda: ('synthetic',),
                  'acknowledged_grants': lambda: {self.owner: self.epochs},
                  'send_scoped_v2': lambda items: (sent.append(items) or {'observation_consent_supported': True})}
        steam_observation_store_scope.send_guarded(wire, **kwargs)
        self.assertEqual(len(sent), 1)
        stale = dict(kwargs, acknowledged_grants=lambda: {self.owner: (self.epochs[0], str(uuid.uuid4()))})
        with self.assertRaisesRegex(ValueError, 'observation_consent_changed'):
            steam_observation_store_scope.send_guarded(wire, **stale)
        changed_context = dict(kwargs, current_context=lambda: None)
        with self.assertRaisesRegex(ValueError, 'participation_changed'):
            steam_observation_store_scope.send_guarded(wire, **changed_context)
        self.assertEqual(len(sent), 1)
        self.assertTrue(selection.acquire(blocking=False))
        selection.release()

    def test_scoped_send_defers_when_selection_lock_is_busy_without_sending(self):
        sent = []
        selection = threading.Lock()
        wire = [{'observation_character_id': self.owner, 'observation_global_epoch': self.epochs[0],
                 'observation_character_epoch': self.epochs[1]}]
        kwargs = {'selection_lock': selection, 'synchronization_lock': threading.RLock(),
                  'context': ('synthetic',), 'current_context': lambda: ('synthetic',),
                  'acknowledged_grants': lambda: {self.owner: self.epochs},
                  'send_scoped_v2': lambda items: (sent.append(items) or {'observation_consent_supported': True})}
        with selection:
            with self.assertRaises(steam_observation_store_scope.CharacterSelectionBusy):
                steam_observation_store_scope.send_guarded(wire, **kwargs)
            self.assertEqual(sent, [])
        steam_observation_store_scope.send_guarded(wire, **kwargs)
        self.assertEqual(sent, [wire])

    def test_scoped_transport_uses_fixed_store_origin_and_no_old_fallback(self):
        steam_id = '76561198000000001'
        online = SimpleNamespace(_base_url=Mock(return_value='https://eldenringpvp.com'),
                                 _stored_token=Mock(return_value='synthetic-token'),
                                 _call=Mock(return_value={'observation_consent_supported': True, 'expected_steam_id': steam_id}))
        payload = {'observations': [{'observation_character_id': self.owner,
                                    'observation_global_epoch': self.epochs[0],
                                    'observation_character_epoch': self.epochs[1]}]}
        with patch.object(application, 'online_leaderboard', online, create=True):
            steam_observation_store_scope.request_scoped_v2(payload, expected_steam_id=steam_id)
            online._call.assert_called_once_with('POST', 'remote:observations_scoped', dict(payload, expected_steam_id=steam_id), 'synthetic-token',
                                                 root='https://eldenringpvp.com')
            with patch.object(runtime_paths, 'FROZEN', False):
                with self.assertRaisesRegex(ValueError, 'transport_unavailable'):
                    steam_observation_store_scope.request_scoped_v2(payload, expected_steam_id=steam_id)
            with patch.object(online, '_base_url', return_value='https://invalid.example'):
                with self.assertRaisesRegex(ValueError, 'server_not_allowed'):
                    steam_observation_store_scope.request_scoped_v2(payload, expected_steam_id=steam_id)
            with self.assertRaisesRegex(ValueError, 'invalid_observation_payload'):
                steam_observation_store_scope.request_scoped_v2({'observations': [{}]})
            self.assertEqual(online._call.call_count, 1)
            name_consent = {'game_name_consent': {'action': 'grant_character', 'global_epoch': self.epochs[0],
                                                 'character_id': self.owner, 'character_epoch': self.epochs[1]}}
            steam_observation_store_scope.request_scoped_v2(name_consent, expected_steam_id=steam_id)
            self.assertEqual(online._call.call_args.args[1:3], ('remote:observations_scoped', dict(name_consent, expected_steam_id=steam_id)))
            with self.assertRaisesRegex(ValueError, 'steam_identity_unavailable'):
                steam_observation_store_scope.request_scoped_v2(payload)
            online._call.return_value = {'observation_consent_supported': True}
            with self.assertRaisesRegex(ValueError, 'steam_identity_not_confirmed'):
                steam_observation_store_scope.request_scoped_v2(payload, expected_steam_id=steam_id)
            revoke = {'observation_consent': {'action': 'revoke_global', 'global_epoch': self.epochs[0]}}
            steam_observation_store_scope.request_scoped_v2(revoke)
            self.assertEqual(online._call.call_args.args[2], revoke)


if __name__ == '__main__':
    unittest.main()
