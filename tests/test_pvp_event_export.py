"""Synthetic export capability and privacy tests, entirely in memory."""
import json
import sqlite3
import unittest
import uuid

from application import steam_observation_export as export


PEER = '76561198000000002'


class PvpEventExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.state = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.addCleanup(self.state.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB)')
        self.event = {'event_id': str(uuid.uuid4()), 'event_type': 'death',
                      'occurred_at': '2026-12-03T11:00:00Z', 'participant_role': 'invader',
                      'outcome': 'defeat', 'duration_seconds': 42, 'reporter_role': 'host',
                      'reporter_outcome': 'victory', 'reporter_duration_seconds': 50,
                      'subject_role': 'invader', 'subject_steam_id': PEER,
                      'subject_is_reporter': False, 'reason': None}
        self.metadata = {'id': PEER, 'name': 'synthetic', '_pvp_events_scope': 'pvp_event_v1',
                         'pvp_events': [self.event], '_pvp_event_subject_refs': {self.event['event_id']: 1}}
        self.db.execute('INSERT INTO detection_history VALUES (1, ?, ?, ?, ?)',
                        ('2026-12-03 11:00:00', 'Defense', 'steam_encounter', json.dumps(self.metadata).encode()))

    def update(self):
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(self.metadata).encode(),))

    def page(self, include=True):
        return export.page(self.db, decrypt=lambda x: x, include_outcomes=include)[0]

    def sync(self, supported, batches):
        def send(rows):
            batches.append(rows)
            return {'accepted': [row['event_id'] for row in rows], 'pvp_events_supported': supported}
        return export.sync_page(self.db, self.state, 'synthetic', 0, decrypt=lambda x: x,
                                include_outcomes=True, send=send, allowed=lambda: True)

    def test_requires_result_permission_and_valid_subject_reference(self):
        self.assertNotIn('pvp_events', self.page(False)[0])
        self.assertEqual(self.page()[0]['pvp_events'], [self.event])
        self.metadata['_pvp_event_subject_refs'] = {}
        self.update()
        self.assertEqual(self.page(), [])

    def test_older_server_does_not_ack_event_and_clears_are_explicit(self):
        batches = []
        self.sync(False, batches)
        self.assertIsNone(self.state.execute('SELECT digest FROM observation_ack').fetchone())
        self.sync(True, batches)
        self.assertIsNotNone(self.state.execute('SELECT digest FROM observation_ack').fetchone())
        self.metadata.pop('pvp_events')
        self.metadata.pop('_pvp_events_scope')
        self.update()
        self.sync(True, batches)
        self.assertEqual(batches[-1][0]['pvp_events'], [])
        self.assertIsNone(self.state.execute('SELECT event_id FROM observation_pvp_events_ack').fetchone())

    def test_invalid_or_duplicate_array_never_clears_previous_events(self):
        batches = []
        self.sync(True, batches)
        self.metadata['pvp_events'] = [self.event, self.event]
        self.update()
        self.sync(True, batches)
        self.assertEqual(len(batches), 1)
        self.assertIsNotNone(self.state.execute('SELECT event_id FROM observation_pvp_events_ack').fetchone())

    def test_pending_revocation_blocks_entire_stale_observation(self):
        batches = []
        self.sync(True, batches)
        export.sync_page(self.db, self.state, 'synthetic', 0, decrypt=lambda x: x,
                         include_outcomes=True, allowed=lambda: True,
                         pending_pvp_revocation=lambda *_: True,
                         send=lambda rows: batches.append(rows))
        self.assertEqual(len(batches), 1)
        self.assertIsNotNone(self.state.execute('SELECT event_id FROM observation_pvp_events_ack').fetchone())


if __name__ == '__main__':
    unittest.main()
