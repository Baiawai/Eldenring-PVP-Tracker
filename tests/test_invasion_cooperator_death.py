"""Synthetic invasion deaths; no live tracker or user data is accessed."""
import json
import sqlite3
import time
import unittest
import uuid
from datetime import datetime

from application import steam_observation_export as export
from application.overlay_peer_roles import RoleTracker
from tests.test_steam_session_host_history import SessionHostHistoryTests, A, B


class InvasionDeathSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.host = {'id': A['id'], 'name': 'Host'}
        self.other = {'id': B['id'], 'name': 'Steam ally'}
        self.notice = {'name': 'Game ally', 'role': 'cooperator', 'event': 'joined',
                       'mode': 'Invasion', 'relation': 'opponent'}
        self.death = {**self.notice, 'event': 'died'}
        self.roles.begin_invasion()
        self.snapshot(self.host)
        self.snapshot(self.host, self.other)
        self.roles.stage_arrivals([self.notice])
        self.roles.observe(self.notice)

    def snapshot(self, *peers, owner=None):
        token = self.roles.update_peers('active', list(peers))
        self.roles.set_invasion_steam_host(self.host['id'] if owner is None else owner, token)

    def evidence(self):
        return self.roles.with_invasion_cooperator_death_snapshot(self.death, lambda item: item)

    def test_existing_role_identifies_death_but_unknown_does_not(self):
        self.assertEqual(self.evidence()['cooperator_id'], self.other['id'])
        unknown = {**self.death, 'name': 'Unknown'}
        self.assertIsNone(self.roles.with_invasion_cooperator_death_snapshot(unknown, lambda item: item))
        self.snapshot(self.host, self.other, owner='')
        self.assertIsNone(self.evidence())

    def test_departure_before_ocr_has_bounded_witness(self):
        self.snapshot(self.host)
        evidence = self.evidence()
        self.assertTrue(evidence['departed'])
        self.assertEqual(evidence['cooperator_id'], self.other['id'])
        self.now += 16
        self.assertIsNone(self.evidence())

    def test_reconnect_or_new_player_invalidates_departure_witness(self):
        for extra in (self.other, {'id': '76561198000000003', 'name': 'New Steam'}):
            with self.subTest(extra=extra):
                self.setUp()
                self.snapshot(self.host)
                self.assertIsNotNone(self.evidence())
                self.snapshot(self.host, extra)
                self.assertIsNone(self.evidence())


class InvasionDeathHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = SessionHostHistoryTests('runTest')
        self.fixture.setUp()
        self.h = self.fixture.history
        self.session = self.fixture.begin('Invasion', [A, B])
        self.fixture.observe('Invasion', [A, B])
        self.writes = []
        def append(provenance, record):
            self.writes.append(record)
            item = dict(self.fixture.rows[record['event_id']])
            item['invasion_participant_results'] = [record['result']]
            item.update(session_host='peer', session_host_peer_id=record['host_id'])
            self.fixture.rows[record['event_id']] = item
            return item
        self.h.append_invasion_cooperator_death = append
        self.notice = {'name': 'Game ally', 'role': 'cooperator', 'event': 'died',
                       'mode': 'Invasion', 'relation': 'opponent'}
        self.reference = (11, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        self.evidence = {'peers': frozenset((A['id'], B['id'])), 'cooperator_id': B['id'],
                         'host_id': A['id'], 'departed': False, 'episode': 1}

    def record(self):
        return self.h.record_invasion_cooperator_death(self.h.invasion_death_token(), self.evidence,
                        sighting=self.notice, sighting_reference=self.reference)

    def test_write_once_no_local_score_and_correct_host(self):
        self.assertTrue(self.record())
        self.assertFalse(self.record())
        self.assertEqual(len(self.writes), 1)
        result = self.writes[0]
        self.assertEqual((result['steam_id'], result['host_id']), (B['id'], A['id']))
        self.assertEqual((result['result']['role'], result['result']['outcome']), ('cooperator', 'defeat'))

    def test_invasion_legacy_result_accepts_exact_shared_pvp_event_id(self):
        import uuid
        import time
        event_id = str(uuid.uuid4())
        self.assertTrue(self.h.record_invasion_cooperator_death(
            self.h.invasion_death_token(), self.evidence, sighting=self.notice,
            sighting_reference=self.reference, event_id=event_id, occurred_at=time.time()))
        self.assertEqual(self.writes[0]['result']['event_id'], event_id)

    def test_wrong_host_or_observation_gap_cannot_write(self):
        self.evidence['host_id'] = B['id']
        self.assertFalse(self.record())
        self.evidence['host_id'] = A['id']
        self.session['observation_gap'] = True
        self.assertFalse(self.record())
        self.assertEqual(self.writes, [])

    def test_new_role_episode_can_record_another_death(self):
        self.assertTrue(self.record())
        self.evidence['episode'] = 2
        self.reference = (12, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        self.assertTrue(self.record())
        self.assertEqual(len(self.writes), 2)

    def test_conflicting_host_revokes_display_proof_but_preserves_result(self):
        self.assertTrue(self.record())
        calls = []
        def revoke(provenance, event_id, steam_id):
            calls.append((event_id, steam_id))
            item = dict(self.fixture.rows[event_id])
            item.pop('session_host', None)
            item.pop('session_host_peer_id', None)
            return item
        self.h.revoke_invasion_death_host = revoke
        self.h.observe('starting', [], 'Invasion', namespace=self.fixture.namespace)
        self.assertEqual(calls, [(self.writes[0]['event_id'], B['id'])])
        state = self.session['participants'][B['id']]['steam']
        self.assertNotIn('session_host', state)
        self.assertEqual(state['invasion_participant_results'][0]['role'], 'cooperator')


class InvasionDeathExportTests(unittest.TestCase):
    def test_live_death_and_host_require_capability_and_consent(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        provenance = {'_directory_character': 'c', '_directory_origin': 'o'}
        result = {'event_id': str(uuid.uuid4()), 'role': 'cooperator', 'outcome': 'defeat',
                  'basis': 'invasion_cooperator_death_v1', 'occurred_at': '2026-12-03T11:00:00Z'}
        host = {'id': A['id'], 'name': 'Host', **provenance}
        peer = {'id': B['id'], 'name': 'Peer', **provenance, 'session_host': 'peer',
                'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': A['id'],
                '_session_host_peer_event_id': 1, '_session_host_scope': 'observed_during_invasion_death_v1',
                'invasion_participant_results': [result], '_invasion_participant_results_scope': 'invasion_cooperator_death_v1'}
        for ident, item in ((1, host), (2, peer)):
            history.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)',
                            (ident, '2026-12-03 10:00:00', 'Invasion', 'steam_encounter', json.dumps(item).encode(), 'c'))
        allow = lambda metadata, character, ident: character == 'c' and all(metadata.get(k) == v for k, v in provenance.items())
        rows = export.page(history, decrypt=lambda x: x, include_outcomes=True,
                           allow_observation=allow, require_consistent_provenance=True)[0]
        self.assertEqual(rows[1]['session_host_peer_id'], A['id'])
        self.assertEqual(rows[1]['invasion_participant_results'], [result])
        hidden = export.page(history, decrypt=lambda x: x, include_outcomes=False,
                             allow_observation=allow, require_consistent_provenance=True)[0]
        self.assertNotIn('invasion_participant_results', hidden[1])
        for supported in (False, True):
            def send(rows):
                return {'accepted': [row['event_id'] for row in rows], 'session_host_supported': True,
                        'invasion_participant_results_supported': supported}
            export.sync_page(history, state, 'origin', 0, decrypt=lambda x: x, send=send,
                             allowed=lambda: True, include_outcomes=True,
                             allow_observation=allow, require_consistent_provenance=True)
            acknowledged = state.execute('SELECT 1 FROM observation_ack WHERE event_id=2').fetchone()
            self.assertEqual(bool(acknowledged), supported)
