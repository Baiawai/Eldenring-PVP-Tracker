import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from application import steam_name_consent_sync as consent
from application.leaderboard_namespaces import LeaderboardNamespace


class SteamNameConsentSyncTests(unittest.TestCase):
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
            db.execute('CREATE TABLE steam_game_name_authorizations (namespace TEXT,owner TEXT,token TEXT,PRIMARY KEY(namespace,owner))')
            db.executemany('INSERT INTO steam_game_name_authorizations VALUES (?,?,?)', [(self.namespace.prefix, '*', self.global_epoch), (self.namespace.prefix, self.owner, self.character_epoch)])

    def db(self):
        return sqlite3.connect(self.path)

    @staticmethod
    def accept(payload):
        return {'game_names_supported': True, 'game_name_consent': payload['game_name_consent']}

    def test_acknowledgement_is_required_and_scoped_to_exact_tokens(self):
        with closing(self.db()) as db:
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}), {})
            calls = []
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                   lambda payload: (calls.append(payload) or self.accept(payload)), lambda: True)
            self.assertEqual([x['game_name_consent']['action'] for x in calls], ['grant_global', 'grant_character'])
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
            db.execute('UPDATE steam_game_name_authorizations SET token=? WHERE namespace=? AND owner=?',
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
            self.assertEqual([x['game_name_consent']['action'] for x in sent], ['revoke_character', 'grant_character'])
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (self.global_epoch, new_epoch)})

    def test_failed_or_malformed_ack_is_not_recorded(self):
        with closing(self.db()) as db:
            with self.assertRaises(ValueError):
                consent.prepare_grants(db, self.namespace, self.installation, {self.owner},
                                       lambda payload: {'game_names_supported': True}, lambda: True)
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
            db.executemany('INSERT INTO steam_game_name_authorizations VALUES (?,?,?)',
                           [(self.namespace.prefix, owner, str(uuid.uuid4())) for owner in others])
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
            self.assertEqual(sent[0]['game_name_consent']['action'], 'revoke_character')

    def test_timeout_after_server_grant_is_revoked_before_regrant(self):
        tombstones, sent = set(), []
        def server(payload, *, lose_ack=False):
            data = payload['game_name_consent']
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
            db.execute('UPDATE steam_game_name_authorizations SET token=? WHERE namespace=? AND owner=?',
                       (new_epoch, self.namespace.prefix, '*'))
            db.commit()
        with closing(self.db()) as db:
            self.assertTrue(consent.drain_revocations(db, self.namespace, self.installation, server))
            consent.prepare_grants(db, self.namespace, self.installation, {self.owner}, server, lambda: True)
            self.assertEqual(consent.acknowledged(db, self.namespace, self.installation, {self.owner}),
                             {self.owner: (new_epoch, self.character_epoch)})
            with self.assertRaises(ValueError):
                server({'game_name_consent': {'action': 'grant_global', 'global_epoch': self.global_epoch}})
        self.assertEqual(sent[:4], ['grant_global', 'revoke_global', 'grant_global', 'grant_character'])


if __name__ == '__main__':
    unittest.main()
