import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from application import character_consent, character_enriched_export, character_enriched_sync, character_rich_consent
from application.leaderboard_namespaces import LeaderboardNamespace


class CharacterEnrichedSyncTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'user.db'
        self.ident = '123e4567-e89b-42d3-a456-426614174000'
        self.root = 'http://127.0.0.1:8000'
        self.installation = 'fictional-installation'
        self.calls = []
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (self.ident, b'fictional'))
            character_consent.set_decision(db, self.ident, True)
            character_rich_consent.set_decision(db, self.ident, True, self.root, self.installation,
                                                encrypt=lambda value: value.encode('ascii'))
        origin = mock.patch.object(character_enriched_export, '_configured_origin', return_value=self.root)
        origin.start()
        self.addCleanup(origin.stop)
        decoder = mock.patch.object(character_enriched_export.character_profiles, '_decode', return_value={
            'starting_class': 'samurai', 'level': 45, 'seconds_played': 900, 'main_weapon': 1000,
            'account_id': 'never sent',
        })
        decoder.start()
        self.addCleanup(decoder.stop)

    def send(self, method, route, payload, token, *, root):
        self.calls.append((method, route, payload, token, root))
        return {'ok': True}

    def test_publication_requires_capability_and_both_permissions(self):
        kwargs = {'send': self.send, 'decrypt': lambda value: value,
                  'encrypt': lambda value: value.encode('utf-8'), 'permitted': lambda: True}
        self.assertEqual(character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture', [], **kwargs), [])
        self.assertEqual(self.calls, [])
        self.assertEqual(character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                                        ['character_enriched_profile_v1'], **kwargs), [self.ident])
        self.assertEqual([call[0] for call in self.calls], ['POST', 'PUT'])
        self.assertNotIn('account_id', self.calls[1][2])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, self.ident, False)
        self.calls.clear()
        self.assertEqual(character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                                        ['character_enriched_profile_v1'], **kwargs), [])
        self.assertEqual(self.calls, [])

    def test_failed_revoke_retains_token_and_retry_clears_only_after_ack(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.set_decision(db, self.ident, False)
        self.assertTrue(character_enriched_sync.has_pending(self.path))
        def fail(*args, **kwargs):
            raise OSError('simulated offline')
        with self.assertRaises(OSError):
            character_enriched_sync.withdraw_pending(self.path, self.root, self.installation, 'fixture',
                                                    send=fail, decrypt=lambda value: value)
        self.assertTrue(character_enriched_sync.has_pending(self.path))
        character_enriched_sync.withdraw_pending(self.path, self.root, self.installation, 'fixture',
                                                send=self.send, decrypt=lambda value: value)
        self.assertFalse(character_enriched_sync.has_pending(self.path))
        self.assertEqual(self.calls[0][0], 'DELETE')
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT token,delete_pending FROM character_rich_consent WHERE character_id=?', (self.ident,)).fetchone()
        self.assertEqual(row, (None, 0))

    def test_foreign_installation_cannot_ack_or_transfer_pending_token(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.set_decision(db, self.ident, False)
        with self.assertRaises(ValueError):
            character_enriched_sync.withdraw_pending(self.path, self.root, 'another-installation', 'fixture',
                                                    send=self.send, decrypt=lambda value: value)
        self.assertTrue(character_enriched_sync.has_pending(self.path))
        self.assertEqual(self.calls, [])

    def test_local_namespace_requires_its_own_decision_and_never_reuses_public_token(self):
        namespace = LeaderboardNamespace.development(self.root)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            public = db.execute('SELECT token FROM character_rich_consent WHERE character_id=?', (self.ident,)).fetchone()[0]
            self.assertFalse(character_rich_consent.decision(db, self.ident, namespace=namespace)['decided'])
            with self.assertRaisesRegex(ValueError, 'character_consent_required'):
                character_rich_consent.set_decision(db, self.ident, True, self.root, self.installation,
                                                    namespace=namespace, encrypt=lambda value: value.encode('ascii'))
            character_consent.set_decision(db, self.ident, True, namespace=namespace)
            with self.assertRaisesRegex(ValueError, 'rich_server_changed'):
                character_rich_consent.set_decision(db, self.ident, True, 'http://localhost:8000', self.installation,
                                                    namespace=namespace, encrypt=lambda value: value.encode('ascii'))
            character_rich_consent.set_decision(db, self.ident, True, self.root, self.installation,
                                                namespace=namespace, encrypt=lambda value: value.encode('ascii'))
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?)', (self.ident,))
            local = db.execute('SELECT token FROM ' + namespace.quoted('character_rich_consent') + ' WHERE character_id=?', (self.ident,)).fetchone()[0]
            self.assertNotEqual(local, public)
            self.assertTrue(character_rich_consent.allowed(db, self.ident, self.root, self.installation, namespace=namespace))
            self.assertFalse(character_rich_consent.allowed(db, self.ident, 'http://localhost:8000', self.installation, namespace=namespace))
        self.assertTrue(character_enriched_sync.has_active(self.path, namespace=namespace))
        self.assertEqual(character_enriched_sync.selected_active(self.path, namespace=namespace), self.ident)
        self.assertEqual(character_enriched_sync.selected_active(self.path), self.ident)

    def test_pending_upload_and_withdrawal_are_isolated_between_origins(self):
        namespace = LeaderboardNamespace.development(self.root)
        kwargs = {'send': self.send, 'decrypt': lambda value: value,
                  'encrypt': lambda value: value.encode('utf-8'), 'permitted': lambda: True}
        character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                        ['character_enriched_profile_v1'], **kwargs)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            public = db.execute('SELECT generation,revision,confirmed_digest FROM character_rich_upload_state').fetchone()
            character_consent.set_decision(db, self.ident, True, namespace=namespace)
            character_rich_consent.set_decision(db, self.ident, True, self.root, self.installation,
                                                namespace=namespace, encrypt=lambda value: value.encode('ascii'))
        def fail_after_commit(method, route, payload, token, *, root):
            if method == 'PUT':
                raise OSError('synthetic lost acknowledgement')
            return {'ok': True}
        local_kwargs = dict(kwargs, send=fail_after_commit, namespace=namespace)
        with self.assertRaises(OSError):
            character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                            ['character_enriched_profile_v1'], **local_kwargs)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(db.execute('SELECT generation,revision,confirmed_digest FROM character_rich_upload_state').fetchone(), public)
            local = db.execute('SELECT generation,revision,pending_payload FROM ' + namespace.quoted('character_rich_upload_state')).fetchone()
            self.assertEqual(local[1], 1)
            self.assertIsNotNone(local[2])
            character_rich_consent.set_decision(db, self.ident, False, namespace=namespace)
        self.assertTrue(character_enriched_sync.has_pending(self.path, namespace=namespace))
        self.assertFalse(character_enriched_sync.has_pending(self.path))
        with self.assertRaisesRegex(ValueError, 'rich_server_changed'):
            character_enriched_sync.withdraw_pending(self.path, 'http://localhost:8000', self.installation, 'fixture',
                                                       send=self.send, decrypt=lambda value: value, namespace=namespace)
        self.assertTrue(character_enriched_sync.has_pending(self.path, namespace=namespace))
        character_enriched_sync.withdraw_pending(self.path, self.root, self.installation, 'fixture',
                                                 send=self.send, decrypt=lambda value: value, namespace=namespace)
        self.assertFalse(character_enriched_sync.has_pending(self.path, namespace=namespace))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT generation,revision,confirmed_digest FROM character_rich_upload_state').fetchone(), public)
            self.assertTrue(character_rich_consent.decision(db, self.ident)['allowed'])

    def test_lost_ack_retries_same_revision_and_payload_before_sending_newer_snapshot(self):
        profile = {'starting_class': 'samurai', 'level': 45, 'seconds_played': 900, 'main_weapon': 1000}
        requests = []
        def encrypt(value):
            return b'cipher:' + value.encode('utf-8')
        def decrypt(value):
            return value[7:] if value.startswith(b'cipher:') else value
        def flaky(method, route, payload, token, *, root):
            if method == 'PUT':
                requests.append(dict(payload))
                raise OSError('response lost after server commit')
            return {'ok': True}
        kwargs = {'send': flaky, 'decrypt': decrypt, 'encrypt': encrypt, 'permitted': lambda: True}
        with mock.patch.object(character_enriched_export.character_profiles, '_decode', side_effect=lambda _: dict(profile)):
            with self.assertRaises(OSError):
                character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                               ['character_enriched_profile_v1'], **kwargs)
            self.assertEqual(requests[0]['revision'], 1)
            with closing(sqlite3.connect(self.path)) as db:
                queued = db.execute('SELECT revision,pending_payload FROM character_rich_upload_state WHERE character_id=?',
                                    (self.ident,)).fetchone()
            self.assertEqual(queued[0], 1)
            self.assertTrue(queued[1].startswith(b'cipher:'))
            profile['level'] = 46
            def acknowledge(method, route, payload, token, *, root):
                if method == 'PUT':
                    requests.append(dict(payload))
                return {'ok': True}
            kwargs['send'] = acknowledge
            self.assertEqual(character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                                            ['character_enriched_profile_v1'], **kwargs), [self.ident])
            self.assertEqual(requests[0], requests[1])
            self.assertEqual((requests[2]['revision'], requests[2]['level']), (2, 46))
            character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                           ['character_enriched_profile_v1'], **kwargs)
            self.assertEqual(len(requests), 3, 'unchanged snapshot should not cause another PUT')

    def test_new_consent_generation_restarts_revision_after_confirmed_withdrawal(self):
        kwargs = {'send': self.send, 'decrypt': lambda value: value,
                  'encrypt': lambda value: value.encode('utf-8'), 'permitted': lambda: True}
        character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                       ['character_enriched_profile_v1'], **kwargs)
        self.assertEqual(self.calls[-1][2]['revision'], 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.set_decision(db, self.ident, False)
        character_enriched_sync.withdraw_pending(self.path, self.root, self.installation, 'fixture',
                                                send=self.send, decrypt=lambda value: value)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.set_decision(db, self.ident, True, self.root, self.installation,
                                                encrypt=lambda value: value.encode('ascii'))
        character_enriched_sync.publish(self.path, self.root, self.installation, 'fixture',
                                       ['character_enriched_profile_v1'], **kwargs)
        self.assertEqual(self.calls[-1][2]['revision'], 1)
        self.assertNotEqual(self.calls[1][2]['consent_token'], self.calls[-1][2]['consent_token'])


if __name__ == '__main__':
    unittest.main()
