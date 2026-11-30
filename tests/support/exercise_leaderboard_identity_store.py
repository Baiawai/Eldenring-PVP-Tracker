"""Exercise the dormant origin-scoped identity store against synthetic databases."""
from contextlib import closing
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from flask import Flask
app = Flask(__name__)
from application.leaderboard_namespaces import LeaderboardNamespace
from application.online_leaderboard import LeaderboardIdentityStore


class LeaderboardIdentityStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='identity-origin-test-')
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'synthetic.db'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.public_origin = 'https://eldenringpvp.com'
        self.local_origin = 'http://127.0.0.1:8000'
        self.other_origin = 'http://localhost:8000'
        self.public = LeaderboardIdentityStore(self.db, LeaderboardNamespace.production())
        self.local = LeaderboardIdentityStore(self.db, LeaderboardNamespace.development(self.local_origin))
        self.other = LeaderboardIdentityStore(self.db, LeaderboardNamespace.development(self.other_origin))
        self.public_id, self.local_id = str(uuid.uuid4()), str(uuid.uuid4())

    def initialize(self, store):
        self.db.execute('BEGIN IMMEDIATE')
        store.initialize()
        self.db.commit()

    def register(self, store, origin, identity, token):
        self.db.execute('BEGIN IMMEDIATE')
        store.grant_participation(origin, consent=True, event_consent=True, language_consent=False)
        store.bind_registration(origin, registration_origin=origin, installation_id=identity, encrypted_token=token)
        self.db.commit()

    def test_local_is_fresh_and_public_identity_remains_byte_for_byte(self):
        self.initialize(self.public)
        self.register(self.public, self.public_origin, self.public_id, b'public-ciphertext')
        original = self.public.load()
        self.initialize(self.local)
        local = self.local.load()
        self.assertEqual((local['enabled'], local['event_permission'], local['language_permission']), (0, 0, 0))
        self.assertEqual((local['uuid'], local['token'], local['server_url'], local['server_consent_url']), (None, None, None, None))
        with self.assertRaisesRegex(ValueError, 'identity_unavailable'):
            self.local.encrypted_token_for(self.local_origin)
        self.assertEqual(self.public.load(), original)
        self.assertEqual(self.public.encrypted_token_for(self.public_origin), b'public-ciphertext')

    def test_registration_checks_exact_origin_provenance_and_rejects_conflicts(self):
        self.initialize(self.public)
        self.register(self.public, self.public_origin, self.public_id, b'public-ciphertext')
        self.initialize(self.local)
        self.db.execute('BEGIN IMMEDIATE')
        self.local.grant_participation(self.local_origin, consent=True, event_consent=True, language_consent=True)
        with self.assertRaisesRegex(ValueError, 'server_changed'):
            self.local.bind_registration(self.local_origin, registration_origin=self.public_origin,
                                         installation_id=self.public_id, encrypted_token=b'public-ciphertext')
        with self.assertRaisesRegex(ValueError, 'server_changed'):
            self.local.bind_registration(self.other_origin, registration_origin=self.other_origin,
                                         installation_id=self.local_id, encrypted_token=b'local-ciphertext')
        self.assertIsNone(self.local.load()['token'])
        self.local.bind_registration(self.local_origin, registration_origin=self.local_origin,
                                     installation_id=self.local_id, encrypted_token=b'local-ciphertext')
        self.local.bind_registration(self.local_origin, registration_origin=self.local_origin,
                                     installation_id=self.local_id, encrypted_token=b'local-ciphertext')
        with self.assertRaisesRegex(ValueError, 'identity_conflict'):
            self.local.bind_registration(self.local_origin, registration_origin=self.local_origin,
                                         installation_id=str(uuid.uuid4()), encrypted_token=b'another-token')
        self.db.commit()
        self.assertEqual(self.public.encrypted_token_for(self.public_origin), b'public-ciphertext')
        self.assertEqual(self.local.encrypted_token_for(self.local_origin), b'local-ciphertext')
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'consent_change_requires_action'):
            self.local.grant_participation(self.local_origin, consent=True, event_consent=True, language_consent=False)
        self.db.rollback()
        self.assertEqual(self.local.load()['language_permission'], 1)
        with self.assertRaisesRegex(ValueError, 'server_changed'):
            self.local.encrypted_token_for(self.public_origin)

    def test_namespace_and_registration_creation_are_rolled_back_together(self):
        self.initialize(self.public)
        self.register(self.public, self.public_origin, self.public_id, b'public-ciphertext')
        self.db.execute('BEGIN IMMEDIATE')
        self.local.initialize()
        self.local.grant_participation(self.local_origin, consent=True, event_consent=True, language_consent=False)
        self.local.bind_registration(self.local_origin, registration_origin=self.local_origin,
                                     installation_id=self.local_id, encrypted_token=b'local-ciphertext')
        self.db.rollback()
        with self.assertRaisesRegex(ValueError, 'identity_unavailable'):
            self.local.load()
        self.assertEqual(self.public.encrypted_token_for(self.public_origin), b'public-ciphertext')

    def test_reopen_retains_origin_and_pending_withdrawal_without_exposing_other_token(self):
        self.initialize(self.public)
        self.register(self.public, self.public_origin, self.public_id, b'public-ciphertext')
        self.initialize(self.local)
        self.register(self.local, self.local_origin, self.local_id, b'local-ciphertext')
        self.initialize(self.other)
        self.db.execute('BEGIN IMMEDIATE')
        self.local.request_withdrawal(self.local_origin)
        self.db.commit()
        with closing(sqlite3.connect(self.path)) as reopened:
            local = LeaderboardIdentityStore(reopened, LeaderboardNamespace.development(self.local_origin))
            other = LeaderboardIdentityStore(reopened, LeaderboardNamespace.development(self.other_origin))
            public = LeaderboardIdentityStore(reopened, LeaderboardNamespace.production())
            self.assertTrue(local.load()['delete_pending'])
            self.assertEqual(local.encrypted_token_for(self.local_origin, withdrawal=True), b'local-ciphertext')
            with self.assertRaisesRegex(ValueError, 'identity_unavailable'):
                local.encrypted_token_for(self.local_origin)
            with self.assertRaisesRegex(ValueError, 'identity_unavailable'):
                other.encrypted_token_for(self.other_origin)
            self.assertEqual(public.encrypted_token_for(self.public_origin), b'public-ciphertext')

    def test_fresh_consent_and_nonce_required_and_old_settings_not_replaced(self):
        self.initialize(self.local)
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'fresh_consent_required'):
            self.local.bind_registration(self.local_origin, registration_origin=self.local_origin,
                                         installation_id=self.local_id, encrypted_token=b'local-ciphertext')
        with self.assertRaisesRegex(ValueError, 'invalid_consent'):
            self.local.grant_participation(self.local_origin, consent=False, event_consent=True, language_consent=True)
        self.db.execute('UPDATE ' + self.local.table + ' SET server_transition_nonce=? WHERE id=1', ('fresh-nonce',))
        with self.assertRaisesRegex(ValueError, 'fresh_consent_required'):
            self.local.grant_participation(self.local_origin, consent=True, event_consent=True, language_consent=False)
        self.local.grant_participation(self.local_origin, consent=True, event_consent=False, language_consent=False, transition_nonce='fresh-nonce')
        self.db.commit()
        self.assertEqual(self.local.load()['event_permission'], 0)

    def test_writes_require_caller_owned_transaction(self):
        with self.assertRaisesRegex(ValueError, 'write_transaction_required'):
            self.local.initialize()


if __name__ == '__main__':
    unittest.main()
