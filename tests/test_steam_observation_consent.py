import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from application import steam_observation_consent as consent
from application.leaderboard_namespaces import LeaderboardNamespace


class SteamObservationConsentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'consent.db'
        self.namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other = LeaderboardNamespace.development('http://127.0.0.1:8001')
        self.installation, self.owner = str(uuid.uuid4()), str(uuid.uuid4())
        self.global_epoch, self.character_epoch = str(uuid.uuid4()), str(uuid.uuid4())
        with closing(self.db()) as db, db:
            db.execute('CREATE TABLE ' + self.namespace.quoted('online_leaderboard') + ' (id INTEGER PRIMARY KEY,uuid TEXT,server_url TEXT)')
            db.execute('INSERT INTO ' + self.namespace.quoted('online_leaderboard') + ' VALUES (1,?,?)', (self.installation, self.namespace.origin))
            db.execute('CREATE TABLE steam_observation_authorizations (namespace TEXT,owner TEXT,token TEXT,PRIMARY KEY(namespace,owner))')
            db.executemany('INSERT INTO steam_observation_authorizations VALUES (?,?,?)', [(self.namespace.prefix, '*', self.global_epoch), (self.namespace.prefix, self.owner, self.character_epoch)])
            consent._schema(db)
            db.execute('INSERT INTO steam_observation_publication_consent VALUES (?,?,1)', (self.namespace.prefix, self.owner))

    def db(self):
        return sqlite3.connect(self.path)

    @staticmethod
    def accept(payload):
        return {'observation_consent_supported': True, 'observation_consent': payload['observation_consent']}

    def test_acknowledgement_is_required_and_scoped_to_exact_tokens(self):
        with closing(self.db()) as db:
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})
            calls = []
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                   lambda payload: (calls.append(payload) or self.accept(payload)), lambda: True)
            self.assertEqual([x['observation_consent']['action'] for x in calls], ['grant_global', 'grant_character'])
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (self.global_epoch, self.character_epoch)})
            self.assertEqual(consent.acknowledged(db, self.other, self.installation, {self.owner}), {})
            self.assertEqual(consent.acknowledged(db, self.namespace, 'different installation', {self.owner}), {})

    def test_revocation_is_transactional_persistent_and_precedes_new_grants(self):
        with closing(self.db()) as db:
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('BEGIN IMMEDIATE')
            consent.enqueue_rotation(db, self.namespace, self.owner)
            db.rollback()
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (self.global_epoch, self.character_epoch)})
            db.execute('BEGIN IMMEDIATE')
            consent.enqueue_rotation(db, self.namespace, self.owner)
            new_epoch = str(uuid.uuid4())
            db.execute('UPDATE steam_observation_authorizations SET token=? WHERE namespace=? AND owner=?',
                       (new_epoch, self.namespace.prefix, self.owner))
            db.commit()
        with closing(self.db()) as db:
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})
            sent = []
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                   lambda payload: sent.append(payload), lambda: True)
            self.assertEqual(sent, [])
            with self.assertRaises(RuntimeError):
                consent.drain_revocations(db, self.namespace, self.installation,
                                          lambda payload: (_ for _ in ()).throw(RuntimeError('offline')))
        with closing(self.db()) as db:
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation,
                lambda payload: (sent.append(payload) or self.accept(payload))))
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                   lambda payload: (sent.append(payload) or self.accept(payload)), lambda: True)
            self.assertEqual([x['observation_consent']['action'] for x in sent], ['revoke_character', 'grant_character'])
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (self.global_epoch, new_epoch)})

    def test_failed_or_malformed_ack_is_not_recorded(self):
        with closing(self.db()) as db:
            with self.assertRaises(ValueError):
                consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                       lambda payload: {'observation_consent_supported': True}, lambda: True)
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})

    def test_different_origin_or_missing_installation_does_not_invent_a_revocation(self):
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.enqueue_rotation(db, self.other, '*')
            db.commit()
            self.assertTrue(consent.drain_revocations(db, self.other, self.installation, self.accept))

    def test_many_characters_eventually_receive_grants(self):
        others = [str(uuid.uuid4()) for _ in range(24)]
        with closing(self.db()) as db:
            db.executemany('INSERT INTO steam_observation_authorizations VALUES (?,?,?)',
                           [(self.namespace.prefix, owner, str(uuid.uuid4())) for owner in others])
            db.executemany('INSERT INTO steam_observation_publication_consent VALUES (?,?,1)',
                           [(self.namespace.prefix, owner) for owner in others])
            db.commit()
            owners = set(others + [self.owner])
            self.assertTrue(consent.prepare_grants(db, self.namespace, self.installation, owners, self.accept, lambda: True, limit=8))
            self.assertEqual(len(consent.acknowledged(db, self.namespace, self.installation, owners)), 8)
            for _ in range(3):
                consent.prepare_grants(db, self.namespace, self.installation, owners, self.accept, lambda: True, limit=8)
            self.assertEqual(len(consent.acknowledged(db, self.namespace, self.installation, owners)), len(owners))

    def test_lost_server_binding_does_not_forget_acknowledged_withdrawal(self):
        with closing(self.db()) as db:
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('UPDATE ' + self.namespace.quoted('online_leaderboard') + ' SET server_url=NULL')
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            consent.enqueue_rotation(db, self.namespace, self.owner)
            db.commit()
            sent = []
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation,
                lambda payload: (sent.append(payload) or self.accept(payload))))
            self.assertEqual(sent[0]['observation_consent']['action'], 'revoke_character')

    def test_timeout_after_server_grant_is_revoked_before_regrant(self):
        tombstones, sent = set(), []
        def server(payload, *, lose_ack=False):
            data = payload['observation_consent']
            sent.append(data['action'])
            epoch = data['global_epoch']
            if data['action'] == 'revoke_global':
                tombstones.add(epoch)
            if data['action'] == 'grant_global' and epoch in tombstones:
                raise ValueError('revoked')
            if lose_ack:
                raise TimeoutError('synthetic lost acknowledgement')
            return self.accept(payload)
        with closing(self.db()) as db:
            with self.assertRaises(TimeoutError):
                consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                       lambda payload: server(payload, lose_ack=True), lambda: True)
            db.execute('BEGIN IMMEDIATE')
            consent.enqueue_rotation(db, self.namespace, '*')
            new_epoch = str(uuid.uuid4())
            db.execute('UPDATE steam_observation_authorizations SET token=? WHERE namespace=? AND owner=?',
                       (new_epoch, self.namespace.prefix, '*'))
            db.commit()
        with closing(self.db()) as db:
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation, server))
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner}, server, lambda: True)
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (new_epoch, self.character_epoch)})
            with self.assertRaises(ValueError):
                server({'observation_consent': {'action': 'grant_global', 'global_epoch': self.global_epoch}})
        self.assertEqual(sent[:4], ['grant_global', 'revoke_global', 'grant_global', 'grant_character'])

    def test_store_namespace_uses_fixed_origin_and_isolated_epochs(self):
        production = LeaderboardNamespace.production()
        with closing(self.db()) as db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY,uuid TEXT,server_url TEXT)')
            db.execute('INSERT INTO online_leaderboard VALUES (1,?,?)',
                       (self.installation, 'https://eldenringpvp.com'))
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, True)
            global_epoch, character_epoch = consent.ensure_initial_epochs(db, production, self.owner)
            db.commit()
            consent.prepare_grants(db, production, self.installation, {self.owner}, self.accept, lambda: True)
            self.assertEqual(consent.acknowledged(db, production, self.installation, {self.owner}),
                             {self.owner: (global_epoch, character_epoch)})
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})
            db.execute('BEGIN IMMEDIATE')
            consent.rotate_authorization(db, production, self.owner)
            db.commit()
            sent = []
            self.assertTrue(consent.drain_revocations(db, production, self.installation,
                lambda payload: (sent.append(payload) or self.accept(payload))))
            self.assertEqual(sent[0]['observation_consent'], {'action': 'revoke_character',
                'global_epoch': global_epoch, 'character_id': self.owner, 'character_epoch': character_epoch})

    def test_epoch_rotation_requires_transaction_and_rolls_back(self):
        with closing(self.db()) as db:
            with self.assertRaisesRegex(ValueError, 'write_transaction_required'):
                consent.rotate_authorization(db, self.namespace, self.owner)
            db.execute('BEGIN IMMEDIATE')
            rotated = consent.rotate_authorization(db, self.namespace, self.owner)
            self.assertNotEqual(rotated, self.character_epoch)
            db.rollback()
            current = db.execute('SELECT token FROM steam_observation_authorizations WHERE namespace=? AND owner=?',
                                 (self.namespace.prefix, self.owner)).fetchone()[0]
            self.assertEqual(current, self.character_epoch)

    def test_offline_namespace_cannot_create_or_grant_an_epoch(self):
        offline = LeaderboardNamespace.offline()
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'invalid_observation_authorization'):
                consent.rotate_authorization(db, offline, self.owner)
            db.rollback()
            sent = []
            self.assertFalse(consent.prepare_grants(db, offline, self.installation, {self.owner},
                                                   sent.append, lambda: True))
            self.assertEqual(sent, [])

    def test_existing_epochs_are_stable_and_rotation_changes_provenance(self):
        production = LeaderboardNamespace.production()
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            old = consent.ensure_initial_epochs(db, production, self.owner)
            self.assertEqual(consent.ensure_initial_epochs(db, production, self.owner), old)
            original = consent.provenance_key(production, self.installation, self.owner, old)
            consent.rotate_authorization(db, production, self.owner)
            new = consent.ensure_initial_epochs(db, production, self.owner)
            db.commit()
            self.assertNotEqual(consent.provenance_key(production, self.installation, self.owner, new), original)
            self.assertNotEqual(consent.provenance_key(self.namespace, self.installation, self.owner, old), original)
            self.assertNotEqual(consent.provenance_key(production, self.installation, str(uuid.uuid4()), old), original)
            with self.assertRaisesRegex(ValueError, 'invalid_observation_provenance'):
                consent.provenance_key(production, self.installation, self.owner, (old[0], 'bad-epoch'))

    def test_lost_grant_ack_is_revoked_even_if_settings_are_missing(self):
        with closing(self.db()) as db:
            with self.assertRaises(TimeoutError):
                consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                    lambda _: (_ for _ in ()).throw(TimeoutError('acknowledgement lost')), lambda: True)
            db.execute('DROP TABLE ' + self.namespace.quoted('online_leaderboard'))
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            consent.rotate_authorization(db, self.namespace, '*')
            db.commit()
            sent = []
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation,
                lambda payload: (sent.append(payload) or self.accept(payload))))
            self.assertEqual(sent[0]['observation_consent'],
                             {'action': 'revoke_global', 'global_epoch': self.global_epoch})

    def test_epoch_changed_before_reservation_never_sends_stale_grant(self):
        reserve = consent._reserve_or_ack
        rotated = False
        def intervene(*args, **kwargs):
            nonlocal rotated
            if not rotated:
                rotated = True
                with closing(self.db()) as concurrent:
                    concurrent.execute('BEGIN IMMEDIATE')
                    consent.rotate_authorization(concurrent, self.namespace, '*')
                    concurrent.commit()
            return reserve(*args, **kwargs)
        sent = []
        with closing(self.db()) as db, patch.object(consent, '_reserve_or_ack', side_effect=intervene):
            self.assertFalse(consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                                    sent.append, lambda: True))
        self.assertEqual(sent, [])

    def test_rotation_rejects_missing_or_corrupted_old_epoch(self):
        with closing(self.db()) as db:
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('DELETE FROM steam_observation_authorizations WHERE namespace=? AND owner=?',
                       (self.namespace.prefix, '*'))
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'missing_observation_epoch'):
                consent.rotate_authorization(db, self.namespace, '*')
            db.rollback()
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'missing_observation_epoch'):
                consent.ensure_initial_epochs(db, self.namespace, self.owner)
            db.rollback()
            self.assertIsNone(db.execute('SELECT token FROM steam_observation_authorizations WHERE namespace=? AND owner=?',
                                         (self.namespace.prefix, '*')).fetchone())

    def test_rotation_during_grant_queues_revoke_and_never_acks_old_epoch(self):
        sent = []
        def send_and_rotate(payload):
            sent.append(payload)
            with closing(self.db()) as concurrent:
                concurrent.execute('BEGIN IMMEDIATE')
                consent.rotate_authorization(concurrent, self.namespace, '*')
                concurrent.commit()
            return self.accept(payload)
        with closing(self.db()) as db:
            self.assertFalse(consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                                    send_and_rotate, lambda: True))
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})
            revocations = []
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation,
                lambda payload: (revocations.append(payload) or self.accept(payload))))
            self.assertEqual(revocations[0]['observation_consent'],
                             {'action': 'revoke_global', 'global_epoch': self.global_epoch})
        self.assertEqual(sent[0]['observation_consent']['action'], 'grant_global')

    def test_attached_user_rotation_is_atomic_with_store_settings(self):
        production = LeaderboardNamespace.production()
        with closing(self.db()) as user:
            user.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(user, production, self.owner, True)
            old = consent.ensure_initial_epochs(user, production, self.owner)
            user.commit()
            consent.prepare_grants(user, production, self.installation, {self.owner}, self.accept, lambda: True)
        with closing(sqlite3.connect(':memory:')) as settings:
            settings.execute('CREATE TABLE online_leaderboard(id INTEGER,uuid TEXT,server_url TEXT,enabled INTEGER)')
            settings.execute('INSERT INTO online_leaderboard VALUES(1,?,?,1)', (self.installation, 'https://eldenringpvp.com'))
            settings.commit()
            settings.execute('ATTACH DATABASE ? AS tracker_user', (str(self.path),))
            settings.execute('BEGIN IMMEDIATE')
            consent.rotate_authorization(settings, production, '*', schema='tracker_user')
            settings.execute('UPDATE online_leaderboard SET enabled=0')
            settings.rollback()
            self.assertEqual(settings.execute('SELECT enabled FROM online_leaderboard').fetchone()[0], 1)
            self.assertEqual(settings.execute('SELECT token FROM tracker_user.steam_observation_authorizations WHERE namespace=? AND owner=?',
                                              ('store:production', '*')).fetchone()[0], old[0])
            settings.execute('BEGIN IMMEDIATE')
            consent.rotate_authorization(settings, production, '*', schema='tracker_user')
            settings.execute('UPDATE online_leaderboard SET enabled=0')
            settings.commit()
            self.assertEqual(settings.execute('SELECT enabled FROM online_leaderboard').fetchone()[0], 0)
            self.assertEqual(settings.execute('SELECT count(*) FROM tracker_user.steam_observation_consent_revocations WHERE namespace=? AND installation=?',
                                              ('store:production', self.installation)).fetchone()[0], 1)

    def test_explicit_opt_in_is_per_character_and_defaults_to_refusal(self):
        production = LeaderboardNamespace.production()
        other = str(uuid.uuid4())
        with closing(self.db()) as db:
            self.assertEqual(consent.publication_decision(db, production, self.owner),
                             {'allowed': False, 'decided': False, 'delete_pending': False})
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, True)
            db.commit()
            self.assertTrue(consent.publication_allowed(db, production, self.owner))
            self.assertFalse(consent.publication_allowed(db, production, other))
            consent.prepare_grants(db, production, self.installation, {self.owner, other}, self.accept, lambda: True)
            self.assertEqual(set(consent.acknowledged(db, production, self.installation, {self.owner, other})), {self.owner})
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, False)
            db.commit()
            self.assertEqual(consent.publication_decision(db, production, self.owner),
                             {'allowed': False, 'decided': True, 'delete_pending': True})
            self.assertEqual(consent.acknowledged(db, production, self.installation, {self.owner}), {})

    def test_global_withdrawal_survives_restart_and_requires_disabled_confirmation(self):
        production = LeaderboardNamespace.production()
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, True)
            db.commit()
            consent.prepare_grants(db, production, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('BEGIN IMMEDIATE')
            consent.begin_global_withdrawal(db, production)
            db.commit()
        with closing(self.db()) as db:
            self.assertFalse(consent.publication_allowed(db, production, self.owner))
            self.assertTrue(consent.publication_decision(db, production, self.owner)['delete_pending'])
            self.assertFalse(consent.prepare_grants(db, production, self.installation, {self.owner}, self.accept, lambda: True))
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'not_confirmed'):
                consent.finish_global_withdrawal(db, production, participation_disabled=False)
            db.rollback()
            db.execute('BEGIN IMMEDIATE')
            consent.finish_global_withdrawal(db, production, participation_disabled=True)
            db.commit()
            self.assertTrue(consent.publication_decision(db, production, self.owner)['delete_pending'])
            self.assertTrue(consent.drain_revocations(db, production, self.installation, self.accept))
            self.assertFalse(consent.publication_decision(db, production, self.owner)['delete_pending'])

    def test_old_installation_withdrawal_blocks_new_installation_until_acknowledged(self):
        production = LeaderboardNamespace.production()
        new_installation = str(uuid.uuid4())
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, True)
            db.commit()
            consent.prepare_grants(db, production, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, False)
            db.commit()
            self.assertEqual(consent.pending_installations(db, production), {self.installation})
            self.assertTrue(consent.publication_decision(db, production, self.owner,
                                                         current_installation=new_installation)['reconnect_required'])
            self.assertFalse(consent.publication_decision(db, production, self.owner,
                                                          current_installation=self.installation)['reconnect_required'])
            self.assertTrue(consent.drain_revocations(db, production, new_installation, self.accept))
            self.assertEqual(consent.pending_installations(db, production), {self.installation})
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'withdrawal_pending'):
                consent.set_publication_consent(db, production, self.owner, True)
            db.rollback()
            self.assertFalse(consent.prepare_grants(db, production, new_installation, {self.owner}, self.accept, lambda: True))
            self.assertTrue(consent.drain_revocations(db, production, self.installation, self.accept))
            self.assertEqual(consent.pending_installations(db, production), frozenset())

    def test_auth_failure_during_withdrawal_is_visible_and_retryable(self):
        production = LeaderboardNamespace.production()
        with closing(self.db()) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, True)
            db.commit()
            consent.prepare_grants(db, production, self.installation, {self.owner}, self.accept, lambda: True)
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, production, self.owner, False)
            db.commit()
            failure = HTTPError('https://invalid.example', 401, 'Unauthorized', None, None)
            self.addCleanup(failure.close)
            with self.assertRaises(HTTPError):
                consent.drain_revocations(db, production, self.installation, lambda _: (_ for _ in ()).throw(failure))
            self.assertTrue(consent.publication_decision(db, production, self.owner,
                                                        current_installation=self.installation)['reconnect_required'])
            self.assertTrue(consent.drain_revocations(db, production, self.installation, self.accept))
            self.assertFalse(consent.publication_decision(db, production, self.owner,
                                                         current_installation=self.installation)['reconnect_required'])

    def test_write_ahead_withdrawal_is_safe_across_wal_database_crash_points(self):
        production = LeaderboardNamespace.production()
        settings_path = Path(self.temp.name) / 'settings.db'
        with closing(sqlite3.connect(settings_path)) as settings:
            settings.execute('PRAGMA journal_mode=WAL')
            settings.execute('CREATE TABLE settings(enabled INTEGER)')
            settings.execute('INSERT INTO settings VALUES(1)')
            settings.commit()
        with closing(self.db()) as user:
            user.execute('PRAGMA journal_mode=WAL')
            user.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(user, production, self.owner, True)
            user.commit()
            consent.prepare_grants(user, production, self.installation, {self.owner}, self.accept, lambda: True)
            # First durable transaction: if the process dies here, settings
            # still say enabled but the user's pending marker blocks grants.
            user.execute('BEGIN IMMEDIATE')
            consent.begin_global_withdrawal(user, production)
            user.commit()
        with closing(sqlite3.connect(settings_path)) as settings, closing(self.db()) as user:
            self.assertEqual(settings.execute('SELECT enabled FROM settings').fetchone()[0], 1)
            self.assertFalse(consent.publication_allowed(user, production, self.owner))
            self.assertTrue(consent.publication_decision(user, production, self.owner)['delete_pending'])
            self.assertFalse(consent.prepare_grants(user, production, self.installation, {self.owner}, self.accept, lambda: True))
            # Second durable transaction: a later restart can verify the
            # disabled setting, clear the marker and still retain the queue.
            settings.execute('UPDATE settings SET enabled=0')
            settings.commit()
        with closing(sqlite3.connect(settings_path)) as settings, closing(self.db()) as user:
            self.assertEqual(settings.execute('SELECT enabled FROM settings').fetchone()[0], 0)
            user.execute('BEGIN IMMEDIATE')
            consent.finish_global_withdrawal(user, production, participation_disabled=True)
            user.commit()
            self.assertTrue(consent.publication_decision(user, production, self.owner)['delete_pending'])


if __name__ == '__main__':
    unittest.main()
