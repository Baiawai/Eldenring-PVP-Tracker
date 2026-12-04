"""Exercise the unconnected Store protocol with synthetic local data only."""
import json
import sqlite3
import unittest
import uuid
from unittest.mock import patch

from application import runtime_paths, steam_observation_consent as consent
from application import steam_observation_export as export, steam_observation_store_scope as scope
from application.leaderboard_namespaces import LeaderboardNamespace


class StoreScopedObservationPipelineTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.history = sqlite3.connect(':memory:')
        self.state = sqlite3.connect(':memory:')
        for db in (self.db, self.history, self.state):
            self.addCleanup(db.close)
        self.owner, self.installation = str(uuid.uuid4()), str(uuid.uuid4())
        self.ns = LeaderboardNamespace.production()
        self.db.execute('CREATE TABLE online_leaderboard (id INTEGER,uuid TEXT,server_url TEXT)')
        self.db.execute('INSERT INTO online_leaderboard VALUES(1,?,?)', (self.installation, 'https://eldenringpvp.com'))
        self.db.commit()
        self.db.execute('BEGIN IMMEDIATE')
        consent.set_publication_consent(self.db, self.ns, self.owner, True)
        self.epochs = consent.ensure_initial_epochs(self.db, self.ns, self.owner)
        self.db.commit()
        self.history.execute('CREATE TABLE detection_history (id INTEGER,recorded_at TEXT,mode TEXT,kind TEXT,metadata BLOB,character_id TEXT)')
        self.active = set()
        self.revoked = set()
        self.published = {}
        for item in (patch.object(runtime_paths, 'FROZEN', True), patch.object(runtime_paths, 'STORE_BUILD', True)):
            item.start()
            self.addCleanup(item.stop)

    def exchange_consent(self, body):
        command = body['observation_consent']
        action, global_epoch = command['action'], command['global_epoch']
        key = (global_epoch, command.get('character_id', ''), command.get('character_epoch', ''))
        if action.startswith('revoke_'):
            self.revoked.add(key)
            self.active.discard(key)
            for ident, item in list(self.published.items()):
                if (item['observation_global_epoch'], item['observation_character_id'],
                        item['observation_character_epoch']) == key:
                    del self.published[ident]
        else:
            if key in self.revoked:
                raise ValueError('revoked')
            self.active.add(key)
        return {'observation_consent_supported': True, 'observation_consent': command}

    def current_grants(self):
        return consent.acknowledged(self.db, self.ns, self.installation, {self.owner})

    def send(self, items):
        grants = self.current_grants()
        if not scope.batch_uses_acknowledged_epochs(items, grants):
            raise ValueError('scope_changed')
        for item in items:
            key = (item['observation_global_epoch'], item['observation_character_id'], item['observation_character_epoch'])
            if key not in self.active or (key[0], '', '') not in self.active:
                raise ValueError('server_refused')
            self.published[item['event_id']] = dict(item)
        return {'accepted': [item['event_id'] for item in items], 'observation_consent_supported': True}

    def test_withdrawal_then_reauthorization_never_reexports_old_evidence(self):
        consent.prepare_grants(self.db, self.ns, self.installation, {self.owner}, self.exchange_consent, lambda: True)
        captured = consent.provenance_key(self.ns, self.installation, self.owner, self.epochs)
        metadata = {'id': '76561198000000002', 'name': 'Synthetic peer',
                    '_directory_character': self.owner, '_directory_origin': captured}
        self.history.execute('INSERT INTO detection_history VALUES (1,?,?,?,?,?)',
                             ('2026-01-01 10:00:00', 'Arena', 'steam_encounter', json.dumps(metadata).encode(), self.owner))
        def accepted(meta, owner, ident):
            return scope.scope_for_metadata(self.ns, self.installation, meta, owner, self.current_grants()) is not None
        def observation_scope(meta, owner, ident):
            return scope.scope_for_metadata(self.ns, self.installation, meta, owner, self.current_grants())
        def sync():
            return export.sync_page(self.history, self.state, 'synthetic', 0, decrypt=lambda x: x, send=self.send,
                                    allowed=lambda: True, allow_observation=accepted, observation_scope=observation_scope)
        sync()
        self.assertIn(1, self.published)
        stale = [dict(self.published[1])]
        self.db.execute('BEGIN IMMEDIATE')
        consent.rotate_authorization(self.db, self.ns, self.owner)
        self.db.commit()
        self.assertFalse(scope.batch_uses_acknowledged_epochs(stale, self.current_grants()))
        consent.drain_revocations(self.db, self.ns, self.installation, self.exchange_consent)
        self.assertNotIn(1, self.published)
        consent.prepare_grants(self.db, self.ns, self.installation, {self.owner}, self.exchange_consent, lambda: True)
        sync()
        self.assertNotIn(1, self.published)


if __name__ == '__main__':
    unittest.main()
