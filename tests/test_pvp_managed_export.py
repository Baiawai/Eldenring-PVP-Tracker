"""Synthetic export tests for reporter-result deduplication."""
import json
import sqlite3
import unittest
import uuid
from urllib.error import HTTPError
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

    def page(self, *, mode='Defense', allow_missing=False):
        self.db.execute('DELETE FROM detection_history')
        self.db.execute('INSERT INTO detection_history VALUES (1, ?, ?, ?, ?)',
                        ('2026-12-03 11:00:00', mode, 'steam_encounter', json.dumps(self.metadata).encode()))
        rows, _, _ = export.page(self.db, decrypt=lambda x: x, include_outcomes=True)
        if allow_missing and not rows:
            return {}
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
                self.assertNotIn('session_host', self.page(mode='Invasion', allow_missing=True))
                if field == '_session_host_scope':
                    self.metadata.pop(field)
                else:
                    self.metadata[field] = original

        extra = dict(event, event_id=str(uuid.uuid4()))
        self.metadata['pvp_events'] = [event, extra]
        self.metadata['local_pvp_events'] = [dict(event), dict(extra)]
        self.metadata['_pvp_event_subject_refs'][extra['event_id']] = 1
        self.assertNotIn('session_host', self.page(mode='Invasion', allow_missing=True))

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
        # A previously shared host must not be cleared if the proof is unreadable.
        state.execute('CREATE TABLE observation_host_ack (origin TEXT, event_id INTEGER, PRIMARY KEY(origin,event_id))')
        state.execute('INSERT INTO observation_host_ack VALUES (?, ?)', ('synthetic', 1))
        with patch.object(export, '_unscoped_host_death_witness', return_value=False), \
             patch.object(export, '_unscoped_host_participant_witness', return_value=False):
            sync()
        self.assertEqual(batches, [])
        # A pending revocation blocks the recovery, even when it would match.
        sync(pending_pvp_revocation=lambda *_: True)
        self.assertEqual(len(batches), 0)
        sync()
        self.assertEqual(batches[-1][0]['session_host_peer_id'], self.peer)
        self.assertEqual(len(batches), 1)
        sync()
        self.assertEqual(len(batches), 1)

    def test_multiple_unscoped_events_require_all_matching_host_witnesses(self):
        for count in (2, 3, 4, 6):
            with self.subTest(count=count):
                events = [dict(self.event, event_id=str(uuid.uuid4()), participant_role='host',
                               outcome='victory', reporter_role='invader', reporter_outcome='defeat')
                          for _ in range(count)]
                if count == 4:
                    events[-1] = dict(events[-1], participant_role='unknown', outcome='neutral',
                                      subject_role='host', subject_steam_id=None)
                self.metadata.update(pvp_events=events, local_pvp_events=[dict(item) for item in events],
                    _local_pvp_events_scope='local_pvp_event_v1', _pvp_event_subject_refs={},
                    _local_pvp_event_host_refs={item['event_id']: {'event_id': 1, 'steam_id': self.peer}
                                                for item in events},
                    session_host='peer', session_host_basis='steam_lobby_v1',
                    session_host_peer_id=self.peer, _session_host_peer_event_id=1)
                row = self.page(mode='Invasion')
                self.assertEqual(row['session_host_peer_id'], self.peer)
                self.assertEqual(row['pvp_events'], events)
                # Exercise the full retry path with an earlier rejected digest
                # and a host that the server had already acknowledged.
                state = sqlite3.connect(':memory:')
                self.addCleanup(state.close)
                state.execute('CREATE TABLE observation_host_ack (origin TEXT, event_id INTEGER, PRIMARY KEY(origin,event_id))')
                state.execute('INSERT INTO observation_host_ack VALUES (?, ?)', ('synthetic', 1))
                state.execute('CREATE TABLE observation_conflict (origin TEXT, event_id INTEGER, digest TEXT, retry_at REAL, PRIMARY KEY(origin,event_id))')
                state.execute('INSERT INTO observation_conflict VALUES (?, ?, ?, ?)', ('synthetic', 1, 'old-digest', 9999999999))
                batches = []
                def send(rows):
                    batches.append(rows)
                    return {'accepted': [item['event_id'] for item in rows],
                            'session_host_supported': True, 'pvp_events_supported': True}
                export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x,
                                 include_outcomes=True, send=send, allowed=lambda: True, now=100)
                self.assertEqual(batches[0][0]['session_host_peer_id'], self.peer)
                self.assertNotIn('session_host_action', batches[0][0])
                self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 0)
                refs = self.metadata['_local_pvp_event_host_refs']
                if count == 4:
                    refs.pop(events[-1]['event_id'])
                    self.assertNotIn('session_host', self.page(mode='Invasion', allow_missing=True))
                    refs[events[-1]['event_id']] = {'event_id': 1, 'steam_id': self.peer}
                    only_unknown = [dict(item, participant_role='unknown', outcome='neutral') for item in events]
                    self.metadata['pvp_events'] = only_unknown
                    self.metadata['local_pvp_events'] = [dict(item) for item in only_unknown]
                    self.assertNotIn('session_host', self.page(mode='Invasion', allow_missing=True))
                    contradictory = [dict(item) for item in events]
                    contradictory[-1] = dict(contradictory[-1], subject_is_reporter=True)
                    self.metadata['pvp_events'] = contradictory
                    self.metadata['local_pvp_events'] = [dict(item) for item in contradictory]
                    self.assertEqual(self.page(mode='Invasion', allow_missing=True), {})
                    self.metadata['pvp_events'] = events
                    self.metadata['local_pvp_events'] = [dict(item) for item in events]
                refs[events[0]['event_id']] = {'event_id': 1, 'steam_id': '76561198000000003'}
                self.assertEqual(self.page(mode='Invasion', allow_missing=True), {})
                refs[events[0]['event_id']] = {'event_id': 2, 'steam_id': self.peer}
                self.assertEqual(self.page(mode='Invasion', allow_missing=True), {})

    def test_explicit_host_revocation_retracts_dependent_pvp_events(self):
        event = dict(self.event, participant_role='host', outcome='victory',
                     reporter_role='invader', reporter_outcome='defeat')
        self.metadata.update(pvp_events=[event], local_pvp_events=[dict(event)],
            _local_pvp_events_scope='local_pvp_event_v1', _pvp_event_subject_refs={},
            _local_pvp_event_host_refs={self.event_id: {'event_id': 1, 'steam_id': self.peer}},
            session_host='peer', session_host_basis='steam_lobby_v1',
            session_host_peer_id=self.peer, _session_host_peer_event_id=1)
        self.page(mode='Invasion')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def send(rows):
            batches.append(rows)
            return {'accepted': [row['event_id'] for row in rows],
                    'session_host_supported': True, 'pvp_events_supported': True}
        def sync(blocked):
            export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x,
                             include_outcomes=True, send=send, allowed=lambda: True,
                             pending_revocation=lambda *_: (blocked, False))
        sync(False)
        self.assertEqual(batches[-1][0]['session_host_peer_id'], self.peer)
        sync(True)
        self.assertEqual(batches[-1][0]['session_host_action'], 'clear')
        self.assertEqual(batches[-1][0]['pvp_events'], [])

    def test_revocation_after_page_read_prevents_stale_host_send(self):
        event = dict(self.event, participant_role='host', outcome='victory',
                     reporter_role='invader', reporter_outcome='defeat')
        self.metadata.update(pvp_events=[event], local_pvp_events=[dict(event)],
            _local_pvp_events_scope='local_pvp_event_v1', _pvp_event_subject_refs={},
            _local_pvp_event_host_refs={self.event_id: {'event_id': 1, 'steam_id': self.peer}},
            session_host='peer', session_host_basis='steam_lobby_v1',
            session_host_peer_id=self.peer, _session_host_peer_event_id=1)
        self.page(mode='Invasion')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        calls, batches = [], []
        def guard(*_):
            calls.append(True)
            return (len(calls) > 1, False)
        from application.steam_observation_export import ObservationStateChanged
        with self.assertRaisesRegex(ObservationStateChanged, 'steam_observation_evidence_changed'):
            export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x,
                             include_outcomes=True, send=lambda rows: batches.append(rows),
                             allowed=lambda: True, pending_revocation=guard)
        self.assertEqual(batches, [])

    def test_unknown_host_scope_negotiates_without_blocking_others(self):
        host = dict(self.event, participant_role='host', outcome='victory',
                    reporter_role='invader', reporter_outcome='defeat')
        unknown = dict(host, event_id=str(uuid.uuid4()), participant_role='unknown', outcome='neutral',
                       subject_role='host', subject_steam_id=None)
        events = [host, unknown]
        self.metadata.update(pvp_events=events, local_pvp_events=[dict(item) for item in events],
            _local_pvp_events_scope='local_pvp_event_v1', _pvp_event_subject_refs={},
            _local_pvp_event_host_refs={self.event_id: {'event_id': 1, 'steam_id': self.peer}},
            session_host='peer', session_host_basis='steam_lobby_v1',
            session_host_peer_id=self.peer, _session_host_peer_event_id=1)
        self.assertEqual(self.page(mode='Invasion', allow_missing=True), {})
        self.db.execute('INSERT INTO detection_history VALUES (2, ?, ?, ?, ?)',
                        ('2026-12-03 11:00:00', 'Arena', 'steam_encounter',
                         json.dumps({'id': '76561198000000003', 'name': 'other'}).encode()))
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        state.execute('CREATE TABLE observation_conflict (origin TEXT, event_id INTEGER, digest TEXT, retry_at REAL, PRIMARY KEY(origin,event_id))')
        state.execute('INSERT INTO observation_conflict VALUES (?, 1, ?, 0)', ('synthetic', 'old'))
        batches = []
        def old_server(rows):
            batches.append(rows)
            if any(any('host_scope_guard' in event for event in row.get('pvp_events', [])) for row in rows):
                raise HTTPError('https://example.invalid/', 422, 'validation', {}, None)
            return {'accepted': [row['event_id'] for row in rows], 'pvp_event_host_scope_supported': True}
        export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x, include_outcomes=True,
                         send=old_server, allowed=lambda: True)
        self.assertEqual([batch[0]['event_id'] for batch in batches], [2, 1])
        self.assertEqual(batches[1][0]['pvp_events'][1]['host_scope_guard'], 'event_v1')
        self.assertIsNotNone(state.execute('SELECT 1 FROM observation_ack WHERE event_id=2').fetchone())
        self.assertIsNotNone(state.execute('SELECT 1 FROM observation_conflict WHERE event_id=1').fetchone())
        batches.clear()
        export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x, include_outcomes=True,
                         send=old_server, allowed=lambda: True)
        self.assertEqual([batch[0]['event_id'] for batch in batches], [1])
        self.assertIsNotNone(state.execute('SELECT 1 FROM observation_conflict WHERE event_id=1').fetchone())
        # A compatible server can accept the pending event on the next pass,
        # even if no other observation changes to advertise its capability.
        accepted = []
        def new_server(rows):
            accepted.extend(rows)
            return {'accepted': [row['event_id'] for row in rows], 'session_host_supported': True,
                    'pvp_events_supported': True, 'pvp_event_host_scope_supported': True}
        export.sync_page(self.db, state, 'synthetic', 0, decrypt=lambda x: x, include_outcomes=True,
                         send=new_server, allowed=lambda: True)
        self.assertEqual(accepted[0]['session_host_peer_id'], self.peer)
        self.assertEqual(accepted[0]['pvp_events'][1]['host_scope_guard'], 'event_v1')
        self.assertIsNone(state.execute('SELECT 1 FROM observation_conflict WHERE event_id=1').fetchone())
        # A first ever sync with only the ambiguous observation also works.
        only_state = sqlite3.connect(':memory:')
        self.addCleanup(only_state.close)
        self.db.execute('DELETE FROM detection_history WHERE id=2')
        accepted.clear()
        export.sync_page(self.db, only_state, 'synthetic', 0, decrypt=lambda x: x, include_outcomes=True,
                         send=new_server, allowed=lambda: True)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]['pvp_events'][1]['host_scope_guard'], 'event_v1')
        unconfirmed = sqlite3.connect(':memory:')
        self.addCleanup(unconfirmed.close)
        def server_without_confirmation(rows):
            return {'accepted': [row['event_id'] for row in rows], 'session_host_supported': True,
                    'pvp_events_supported': True}
        export.sync_page(self.db, unconfirmed, 'synthetic', 0, decrypt=lambda x: x, include_outcomes=True,
                         send=server_without_confirmation, allowed=lambda: True)
        self.assertEqual(unconfirmed.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(unconfirmed.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 0)
        self.assertEqual(unconfirmed.execute('SELECT COUNT(*) FROM observation_pvp_events_ack').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
