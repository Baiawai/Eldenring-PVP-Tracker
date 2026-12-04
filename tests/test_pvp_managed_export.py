"""Synthetic export tests for reporter-result deduplication."""
import json
import sqlite3
import unittest
import uuid
from unittest.mock import patch

from application import steam_observation_export as export


class PvpManagedExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB)')
        self.event_id = str(uuid.uuid4())
        self.peer = '76561198000000002'
        self.event = {'event_id': self.event_id, 'event_type': 'death',
                      'occurred_at': '2026-12-03T11:00:00Z', 'participant_role': 'unknown',
                      'outcome': None, 'duration_seconds': 42, 'reporter_role': 'host',
                      'reporter_outcome': None, 'reporter_duration_seconds': 50,
                      'subject_role': 'invader', 'subject_steam_id': None,
                      'subject_is_reporter': False, 'reason': None}
        self.metadata = {'id': self.peer, 'name': 'synthetic', 'outcome': 'victory',
                         'result_scope': 'tracker_encounter_v1', '_pvp_managed': True,
                         'pvp_events': [self.event], '_pvp_events_scope': 'pvp_event_v1'}

    def page(self, *, mode='Defense'):
        self.db.execute('DELETE FROM detection_history')
        self.db.execute('INSERT INTO detection_history VALUES (1, ?, ?, ?, ?)',
                        ('2026-12-03 11:00:00', mode, 'steam_encounter', json.dumps(self.metadata).encode()))
        rows, _, _ = export.page(self.db, decrypt=lambda x: x, include_outcomes=True)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_managed_host_result_is_not_leaked_before_invader_identity(self):
        row = self.page()
        self.assertIsNone(row['outcome'])
        self.assertNotIn('tracker_outcome', row)
        self.assertEqual(row['pvp_events'], [self.event])
        self.assertNotIn('_pvp_managed', row)

    def test_managed_shared_tracker_result_is_never_exported_as_legacy(self):
        self.metadata.pop('outcome')
        self.metadata.pop('result_scope')
        self.metadata.update(tracker_outcome='victory', tracker_outcome_scope='observed_during_fight_v1')
        row = self.page()
        self.assertIsNone(row['outcome'])
        self.assertNotIn('tracker_outcome', row)
        self.assertEqual(row['pvp_events'], [self.event])

    def test_old_unmarked_results_and_arena_remain_unchanged(self):
        self.metadata.pop('_pvp_managed')
        self.assertEqual(self.page()['outcome'], 'victory')
        self.metadata['_pvp_managed'] = True
        self.metadata.pop('pvp_events')
        self.metadata.pop('_pvp_events_scope')
        self.assertEqual(self.page(mode='Arena')['outcome'], 'victory')

    def test_unscoped_host_death_is_recovered_only_from_complete_matching_event_witness(self):
        event = dict(self.event, participant_role='host', outcome='defeat',
                     reporter_role='invader', reporter_outcome='victory',
                     subject_role='host', subject_steam_id=self.peer)
        self.metadata.update(pvp_events=[event], local_pvp_events=[dict(event)],
            _local_pvp_events_scope='local_pvp_event_v1',
            _pvp_event_subject_refs={self.event_id: 1},
            _local_pvp_event_subject_refs={self.event_id: 1},
            _local_pvp_event_host_refs={self.event_id: {'event_id': 1, 'steam_id': self.peer}},
            session_host='peer', session_host_basis='steam_lobby_v1',
            session_host_peer_id=self.peer, _session_host_peer_event_id=1)
        self.metadata.pop('outcome')
        self.metadata.pop('result_scope')
        before = json.dumps(self.metadata, sort_keys=True)
        row = self.page(mode='Invasion')
        self.assertEqual(row.get('session_host'), 'peer')
        self.assertEqual(row.get('session_host_peer_id'), self.peer)
        self.assertEqual(json.dumps(self.metadata, sort_keys=True), before)

        for field, altered in (
                ('_pvp_managed', False), ('_local_pvp_events_scope', None),
                ('local_pvp_events', [dict(event, reporter_outcome='defeat')]),
                ('_local_pvp_event_subject_refs', {}), ('_local_pvp_event_host_refs', {}),
                ('_session_host_peer_event_id', 2), ('session_host_peer_id', None),
                ('_session_host_scope', 'unrelated_scope')):
            with self.subTest(field=field):
                original = self.metadata[field] if field in self.metadata else None
                self.metadata[field] = altered
                self.assertNotIn('session_host', self.page(mode='Invasion'))
                if field == '_session_host_scope':
                    self.metadata.pop(field)
                else:
                    self.metadata[field] = original

        extra = dict(event, event_id=str(uuid.uuid4()))
        self.metadata['pvp_events'] = [event, extra]
        self.metadata['local_pvp_events'] = [dict(event), dict(extra)]
        self.metadata['_pvp_event_subject_refs'][extra['event_id']] = 1
        self.assertNotIn('session_host', self.page(mode='Invasion'))

    def test_existing_unscoped_host_death_is_resent_once_through_normal_sync(self):
        event = dict(self.event, participant_role='host', outcome='defeat',
                     reporter_role='invader', reporter_outcome='victory',
                     subject_role='host', subject_steam_id=self.peer)
        self.metadata.update(pvp_events=[event], local_pvp_events=[dict(event)],
            _local_pvp_events_scope='local_pvp_event_v1',
            _pvp_event_subject_refs={self.event_id: 1},
            _local_pvp_event_subject_refs={self.event_id: 1},
            _local_pvp_event_host_refs={self.event_id: {'event_id': 1, 'steam_id': self.peer}},
            session_host='peer', session_host_basis='steam_lobby_v1',
            session_host_peer_id=self.peer, _session_host_peer_event_id=1)
        self.page(mode='Invasion')  # Populate the isolated synthetic database.
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def send(rows):
            batches.append(rows)
            return {'accepted': [row['event_id'] for row in rows],
                    'session_host_supported': True, 'pvp_events_supported': True}
        def sync(**kwargs):
            return export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x,
                                    include_outcomes=True, send=send, allowed=lambda: True, **kwargs)
        # Simulate the digest acknowledged by the previous version.
        with patch.object(export, '_unscoped_host_death_witness', return_value=False):
            sync()
        self.assertNotIn('session_host', batches[-1][0])
        # A pending revocation blocks the recovery, even when it would match.
        sync(pending_pvp_revocation=lambda *_: True)
        self.assertEqual(len(batches), 1)
        sync()
        self.assertEqual(batches[-1][0]['session_host_peer_id'], self.peer)
        self.assertEqual(len(batches), 2)
        sync()
        self.assertEqual(len(batches), 2)


if __name__ == '__main__':
    unittest.main()
