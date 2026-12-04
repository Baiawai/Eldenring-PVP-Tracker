import json
import sqlite3
import unittest
import uuid

from application import steam_observation_export as export


class ObservationExportScopeTests(unittest.TestCase):
    def setUp(self):
        self.history = sqlite3.connect(':memory:')
        self.state = sqlite3.connect(':memory:')
        self.addCleanup(self.history.close)
        self.addCleanup(self.state.close)
        self.owner = str(uuid.uuid4())
        self.epochs = (str(uuid.uuid4()), str(uuid.uuid4()))
        self.history.execute('CREATE TABLE detection_history (id INTEGER,recorded_at TEXT,mode TEXT,kind TEXT,metadata BLOB,character_id TEXT)')
        data = {'id': '76561198000000002', 'name': 'Synthetic peer', 'outcome': 'victory'}
        self.history.execute('INSERT INTO detection_history VALUES (1,?,?,?,?,?)',
                             ('2026-01-01 10:00:00', 'Arena', 'steam_encounter', json.dumps(data).encode(), self.owner))

    def test_scoped_payload_contains_all_three_fields_for_the_bound_character(self):
        rows, _, _ = export.page(self.history, decrypt=lambda x: x, include_outcomes=True,
                                 allow_observation=lambda *_: True,
                                 observation_scope=lambda *_: self.epochs)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['observation_character_id'], rows[0]['observation_global_epoch'],
                          rows[0]['observation_character_epoch']), (self.owner, *self.epochs))

    def test_scope_requires_authorization_and_rejects_missing_or_invalid_epochs(self):
        with self.assertRaisesRegex(ValueError, 'requires_authorization'):
            export.page(self.history, decrypt=lambda x: x, observation_scope=lambda *_: self.epochs)
        for value in (None, (), ('bad', self.epochs[1]), list(self.epochs)):
            rows, _, _ = export.page(self.history, decrypt=lambda x: x, allow_observation=lambda *_: True,
                                     observation_scope=lambda *_, value=value: value)
            self.assertEqual(rows, [])

    def test_missing_server_capability_does_not_acknowledge_scoped_observation(self):
        def send(items):
            return {'accepted': [item['event_id'] for item in items]}
        with self.assertRaisesRegex(ValueError, 'capability_missing'):
            export.sync_page(self.history, self.state, 'synthetic', 0, decrypt=lambda x: x, send=send,
                             allowed=lambda: True, allow_observation=lambda *_: True,
                             observation_scope=lambda *_: self.epochs)
        self.assertEqual(self.state.execute('SELECT count(*) FROM observation_ack').fetchone()[0], 0)
        export.sync_page(self.history, self.state, 'synthetic', 0, decrypt=lambda x: x,
                         send=lambda items: {'accepted': [item['event_id'] for item in items],
                                             'observation_consent_supported': True},
                         allowed=lambda: True, allow_observation=lambda *_: True,
                         observation_scope=lambda *_: self.epochs)
        self.assertEqual(self.state.execute('SELECT count(*) FROM observation_ack').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
