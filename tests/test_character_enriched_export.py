import sqlite3
import unittest
from unittest import mock

from application import character_enriched_export as export


class CharacterEnrichedExportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.ident = '123e4567-e89b-42d3-a456-426614174000'
        self.token = 'a' * 64
        patch = mock.patch.object(export, '_configured_origin', return_value='http://127.0.0.1:8000')
        patch.start()
        self.addCleanup(patch.stop)
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        self.db.execute('INSERT INTO tracker_characters VALUES (?,?)', (self.ident, b'fictional'))
        self.profile = {'level': 45, 'starting_class': 'samurai', 'main_weapon': 1234567,
                        'seconds_played': 3600, 'account_id': 'private', 'slot_index': 1,
                        'ip_address': 'private', 'name': 'private', 'avatar': 'private'}
        self.sent = []

    def decode(self, _blob):
        return self.profile

    def send(self, method, path, payload, token, *, root):
        self.sent.append((method, path, payload, token, root))
        return {'ok': True}

    def test_snapshot_uses_only_allowlisted_game_and_technical_fields(self):
        data = export.snapshot(self.db, self.ident, permitted=lambda: True, decode=self.decode)
        self.assertEqual(data, {'schema_version': 1, 'level': 45, 'starting_class': 'samurai',
                                'main_weapon': 1234567, 'seconds_played': 3600,
                                'tracker_version': export.APP_VERSION, 'build_type': 'development'})

    def test_optional_fields_are_nullable_but_invalid_values_fail_closed(self):
        self.profile = {}
        data = export.snapshot(self.db, self.ident, permitted=lambda: True, decode=self.decode)
        for field in ('level', 'starting_class', 'main_weapon', 'seconds_played'):
            self.assertIsNone(data[field])
        for field, value in [('level', True), ('level', 714), ('main_weapon', 0),
                             ('seconds_played', -1), ('starting_class', 'invented')]:
            with self.subTest(field=field, value=value):
                self.profile = {field: value}
                with self.assertRaises(ValueError):
                    export.snapshot(self.db, self.ident, permitted=lambda: True, decode=self.decode)

    def test_no_profile_read_without_consent_or_for_unknown_character(self):
        with self.assertRaises(ValueError):
            export.snapshot(self.db, self.ident, permitted=lambda: False, decode=self.decode)
        with self.assertRaises(ValueError):
            export.snapshot(self.db, '223e4567-e89b-42d3-a456-426614174000',
                            permitted=lambda: True, decode=self.decode)

    def test_grant_upload_and_withdraw_use_distinct_authorization_checks(self):
        kwargs = {'installation_token': 'fixture', 'send': self.send}
        root = 'http://127.0.0.1:8000'
        self.assertTrue(export.grant(root, self.ident, self.token, permitted=lambda: True, **kwargs))
        self.assertTrue(export.upload(root, self.ident, self.token, self.db,
                                      revision=1, permitted=lambda: True, decode=self.decode, **kwargs))
        self.assertTrue(export.withdraw(root, self.ident, self.token, pending=lambda: True, **kwargs))
        self.assertEqual([x[0] for x in self.sent], ['POST', 'PUT', 'DELETE'])
        self.assertEqual(self.sent[0][2], {'consent_version': 'game-data-1', 'consent_token': self.token})
        self.assertEqual(self.sent[2][2], {'consent_token': self.token})
        self.assertNotIn('account_id', self.sent[1][2])
        self.assertNotIn('ip_address', self.sent[1][2])
        with self.assertRaises(ValueError):
            export.withdraw(root, self.ident, self.token, pending=lambda: False, **kwargs)
        self.assertEqual(len(self.sent), 3)

    def test_destinations_follow_store_and_development_policy(self):
        kwargs = {'installation_token': 'fixture', 'send': self.send, 'permitted': lambda: True}
        for root in ('https://eldenringpvp.com', 'http://example.com', 'http://user@localhost',
                     'http://localhost/other', 'http://localhost?x=1'):
            with self.subTest(root=root), self.assertRaises(ValueError):
                export.grant(root, self.ident, self.token, **kwargs)
        with mock.patch.object(export, 'FROZEN', True), self.assertRaises(ValueError):
            export.grant('http://127.0.0.1:8000', self.ident, self.token, **kwargs)
        self.assertEqual(self.sent, [])
        with mock.patch.object(export, 'FROZEN', True), mock.patch.object(export, 'STORE_BUILD', True), \
                mock.patch.object(export, '_configured_origin', return_value='https://eldenringpvp.com'):
            self.assertTrue(export.grant('https://eldenringpvp.com', self.ident, self.token, **kwargs))
        self.assertEqual(len(self.sent), 1)

    def test_refused_or_invalid_acknowledgement_never_signals_success(self):
        kwargs = {'installation_token': 'fixture', 'send': lambda *a, **k: {'ok': False}}
        with self.assertRaises(ValueError):
            export.withdraw('http://127.0.0.1:8000', self.ident, self.token, pending=lambda: True, **kwargs)
        with self.assertRaises(ValueError):
            export.grant('http://127.0.0.1:8000', self.ident, 'bad-token', permitted=lambda: True, **kwargs)

    def test_consent_revoked_during_snapshot_prevents_upload(self):
        decisions = iter([True, True, False])
        with self.assertRaises(ValueError):
            export.upload('http://127.0.0.1:8000', self.ident, self.token, self.db,
                          revision=1,
                          installation_token='fixture', send=self.send,
                          permitted=lambda: next(decisions), decode=self.decode)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
