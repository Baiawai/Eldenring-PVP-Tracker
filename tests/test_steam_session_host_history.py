"""Capture Steam lobby ownership per fight without real history or Steam."""
import importlib.util
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch


A = {'id': '76561198000000001', 'name': 'Host', 'lobby_owner': True}
B = {'id': '76561198000000002', 'name': 'Other', 'lobby_owner': False}


class SessionHostHistoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.next_id = 0
        def record(message, mode, kind, metadata, **kwargs):
            self.next_id += 1
            self.rows[self.next_id] = dict(metadata)
            return self.next_id
        def update(ident, message, mode=None, metadata=None):
            if ident not in self.rows:
                return False
            self.rows[ident] = dict(metadata)
            return True
        detection = types.ModuleType('application.detection_history')
        detection.record_detection, detection.update_detection = record, update
        spec = importlib.util.spec_from_file_location('application._session_host_history_test',
                 Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        self.history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(self.history)
        self.namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        self.provenance = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.history._directory_metadata = lambda namespace: dict(self.provenance)
        self.now = time.time()

    def begin(self, mode, peers):
        self.history.observe('active', peers, mode, namespace=self.namespace)
        if mode == 'Arena':
            self.history.begin_arena(namespace=self.namespace)
            return self.history._arena
        self.history.begin_pvp_encounter(mode, namespace=self.namespace)
        return self.history._pvp_encounter

    def observe(self, mode, peers, *, local=False, revision=1, seen_at=None, status='active'):
        owner = {'observed': True, 'is_local': local, 'revision': revision,
                 'seen_at': self.now if seen_at is None else seen_at}
        self.history.observe(status, peers, mode, namespace=self.namespace,
                             owner_observation=owner, host_since=self.now - 10)

    def finish(self, mode):
        if mode == 'Arena':
            return self.history.finish_arena('victory', '2026-12-03 10:00:00')
        return self.history.finish_pvp_encounter('victory', '2026-12-03 10:00:00', mode)

    def test_seed_current_invasion_snapshot_bridges_search_to_fight(self):
        session = self.begin('Invasion', [A])
        snapshot = {'status': 'active', 'peers': [A], 'lobby_owner_observed': True,
                    'lobby_owner_is_local': False, 'lobby_owner_revision': 5,
                    'lobby_owner_seen_at': self.now, '_first_peer_observed_at': self.now}
        self.assertEqual(self.history.active_session_host_id('Invasion'), '')
        self.history.seed_invasion_owner(snapshot, self.now - 1)
        self.assertEqual(self.history.active_session_host_id_for_snapshot('Invasion', 5, self.now), A['id'])
        self.assertFalse(session['host_evidence'].invalid)

    def test_seed_rejects_reused_generation_gaps_and_prior_peer_transition(self):
        for scenario in ('reused', 'gap', 'prior_peer', 'local'):
            with self.subTest(scenario=scenario):
                self.setUp()
                if scenario == 'reused':
                    self.history._last_finished_owner_revision = 5
                session = self.begin('Invasion', [A])
                snapshot = {'status': 'active', 'peers': [A], 'lobby_owner_observed': True,
                            'lobby_owner_is_local': False, 'lobby_owner_revision': 5,
                            'lobby_owner_seen_at': self.now, '_first_peer_observed_at': self.now}
                if scenario == 'gap':
                    session['observation_gap'] = True
                elif scenario == 'prior_peer':
                    snapshot['_first_peer_observed_at'] = self.now - 2
                elif scenario == 'local':
                    snapshot['lobby_owner_is_local'] = True
                self.history.seed_invasion_owner(snapshot, self.now - 1)
                self.assertEqual(self.history.active_session_host_id('Invasion'), '')

    def test_explicit_host_departure_keeps_same_fight_and_event(self):
        for mode, remaining in (('Arena', []), ('Invasion', [B])):
            with self.subTest(mode=mode):
                self.setUp()
                session = self.begin(mode, [A] + remaining)
                host_event = session['participants'][A['id']]['id']
                self.observe(mode, [A] + remaining, revision=3)
                self.assertEqual(self.history.active_session_host_id(mode), A['id'])
                self.history.observe('active', remaining, mode, namespace=self.namespace,
                    owner_observation={'observed': False, 'departed_revision': 3,
                                       'departed_at': self.now}, host_since=self.now - 10)
                self.assertEqual(self.history.active_session_host_id(mode), '')
                self.finish(mode)
                for state in session['participants'].values():
                    item = self.rows[state['id']]
                    self.assertEqual(item['session_host'], 'peer')
                    self.assertEqual(item['session_host_peer_id'], A['id'])
                    self.assertEqual(item['_session_host_peer_event_id'], host_event)

    def test_same_lobby_generation_requires_new_fight_observation(self):
        first = self.begin('Arena', [A])
        self.observe('Arena', [A], revision=3)
        self.finish('Arena')
        second = self.begin('Arena', [A])
        event = second['participants'][A['id']]['id']
        start = time.time()
        old = {'observed': True, 'is_local': False, 'revision': 3, 'seen_at': start - 1}
        self.history.observe('active', [A], 'Arena', namespace=self.namespace,
                             owner_observation=old, host_since=start)
        self.assertIsNone(second['host_evidence'].kind)
        self.assertEqual(self.history.active_session_host_id('Arena'), '')
        fresh = dict(old, seen_at=start)
        self.history.observe('active', [A], 'Arena', namespace=self.namespace,
                             owner_observation=fresh, host_since=start)
        self.assertEqual(self.history.active_session_host_id('Arena'), A['id'])
        self.finish('Arena')
        self.assertEqual(self.rows[event]['session_host_peer_id'], A['id'])
        self.assertNotEqual(first['participants'][A['id']]['id'], event)

    def test_helper_restart_invalidates_fight_without_poisoning_next_generation(self):
        first = self.begin('Arena', [A])
        first_event = first['participants'][A['id']]['id']
        self.observe('Arena', [A], revision=1)
        self.history.observe('starting', [], 'Arena', namespace=self.namespace)
        self.assertTrue(first['host_evidence'].invalid)
        self.finish('Arena')
        self.assertNotIn('session_host', self.rows[first_event])
        self.assertIsNone(self.history._last_finished_owner_revision)
        second = self.begin('Arena', [A])
        second_event = second['participants'][A['id']]['id']
        # A new helper's first generation is independent of the old one.
        self.observe('Arena', [A], revision=1)
        self.finish('Arena')
        self.assertEqual(self.rows[second_event]['session_host_peer_id'], A['id'])

    def test_expired_same_lobby_cannot_reuse_pre_start_owner_in_next_fight(self):
        first = self.begin('Arena', [A])
        self.observe('Arena', [A], revision=3)
        with patch.object(self.history.time, 'time', return_value=self.now + 121):
            self.history.observe('active', [dict(A, lobby_owner=False)], 'Arena', namespace=self.namespace,
                owner_observation={'observed': False, 'expired_revision': 3, 'expired_at': self.now + 121},
                host_since=self.now - 10)
            self.finish('Arena')
        self.assertEqual(self.history._last_finished_owner_revision, 3)
        with patch.object(self.history.time, 'time', return_value=self.now + 131):
            second = self.begin('Arena', [A])
            old = {'observed': True, 'is_local': False, 'revision': 3, 'seen_at': self.now + 125}
            self.history.observe('active', [A], 'Arena', namespace=self.namespace,
                                 owner_observation=old, host_since=self.now + 130)
            self.assertIsNone(second['host_evidence'].kind)
            fresh = dict(old, seen_at=self.now + 131)
            self.history.observe('active', [A], 'Arena', namespace=self.namespace,
                                 owner_observation=fresh, host_since=self.now + 130)
            self.finish('Arena')
        self.assertEqual(self.rows[second['participants'][A['id']]['id']]['session_host_peer_id'], A['id'])

    def test_expired_owner_remains_observed_for_the_same_unchanged_fight(self):
        for mode, local in (('Arena', False), ('Arena', True), ('Invasion', False)):
            with self.subTest(mode=mode, local=local):
                self.setUp()
                original = dict(A, lobby_owner=not local)
                peers = [original, B] if mode == 'Invasion' else [original]
                session = self.begin(mode, peers)
                event = session['participants'][A['id']]['id']
                self.observe(mode, peers, local=local, revision=3)
                expired_peers = [dict(p, lobby_owner=False) for p in peers]
                with patch.object(self.history.time, 'time', return_value=self.now + 121):
                    self.history.observe('active', expired_peers, mode, namespace=self.namespace,
                        owner_observation={'observed': False, 'expired_revision': 3,
                                           'expired_at': self.now + 121}, host_since=self.now - 10)
                    self.assertTrue(session['host_evidence'].expired)
                    self.assertEqual(self.history.active_session_host_id(mode), '')
                    self.finish(mode)
                self.assertEqual(self.rows[event]['session_host'], 'reporter' if local else 'peer')

    def test_result_freezes_owner_before_capture_and_lobby_teardown(self):
        for reason in ('waiting_log', 'new_owner', 'starting', 'departure'):
            for local in (False, True):
                with self.subTest(reason=reason, local=local):
                    self.setUp()
                    peer = dict(A, lobby_owner=not local)
                    session = self.begin('Arena', [peer])
                    event = session['participants'][A['id']]['id']
                    self.observe('Arena', [peer], revision=3, local=local)
                    self.history.seal_arena_participant()
                    if reason in ('waiting_log', 'starting'):
                        self.history.observe(reason, [], 'Arena', namespace=self.namespace)
                    elif reason == 'new_owner':
                        self.observe('Arena', [dict(A, lobby_owner=False), dict(B, lobby_owner=True)], revision=4)
                    else:
                        self.history.observe('active', [], 'Arena', namespace=self.namespace,
                            owner_observation={'observed': False}, host_since=self.now - 10)
                    self.finish('Arena')
                    self.assertEqual(self.rows[event]['session_host'], 'reporter' if local else 'peer')
                    if reason == 'starting':
                        self.assertIsNone(self.history._last_finished_owner_revision)

    def test_long_duel_retains_only_the_previously_proved_owner(self):
        for outcome in ('victory', 'defeat', 'draw'):
            for local in (False, True):
                with self.subTest(outcome=outcome, local=local):
                    self.setUp()
                    peer = dict(A, lobby_owner=not local)
                    session = self.begin('Arena', [peer])
                    event = session['participants'][A['id']]['id']
                    self.observe('Arena', [peer], revision=3, local=local)
                    with patch.object(self.history.time, 'time', return_value=self.now + 150):
                        self.observe('Arena', [peer], revision=3, local=local)
                        self.assertFalse(session['host_evidence'].invalid)
                        self.assertEqual(self.history.active_session_host_id('Arena'), '' if local else A['id'])
                        exact = self.history.active_session_host_id_for_snapshot('Arena', 3, self.now)
                        self.assertEqual(exact, '' if local else A['id'])
                        self.assertEqual(self.history.active_session_host_id_for_snapshot('Arena', 4, self.now), '')
                        self.assertEqual(self.history.active_session_host_id_for_snapshot('Arena', 3, self.now + 1), '')
                        self.history.seal_arena_participant()
                        self.history.finish_arena(outcome, '2026-12-03 10:00:00')
                    item = self.rows[event]
                    self.assertEqual(item['session_host'], 'reporter' if local else 'peer')
                    self.assertEqual(item['session_host_basis'], 'steam_lobby_v1')
                    self.assertEqual(item.get('session_host_peer_id'), None if local else A['id'])

    def test_consent_change_after_result_still_blocks_sealed_owner(self):
        session = self.begin('Arena', [A])
        event = session['participants'][A['id']]['id']
        self.observe('Arena', [A], revision=3)
        self.history.seal_arena_participant()
        self.provenance['_directory_character'] = 'another-character'
        self.finish('Arena')
        self.assertNotIn('session_host', self.rows[event])

    def test_arena_lobby_teardown_before_ocr_retains_proved_owner(self):
        for local in (False, True):
            for outcome in ('victory', 'defeat', 'draw'):
                with self.subTest(local=local, outcome=outcome):
                    self.setUp()
                    peer = dict(A, lobby_owner=not local)
                    session = self.begin('Arena', [peer])
                    event = session['participants'][A['id']]['id']
                    self.observe('Arena', [peer], revision=3, local=local)
                    with patch.object(self.history.time, 'time', return_value=self.now + 150):
                        self.observe('Arena', [peer], revision=3, local=local)
                        self.history.observe('active', [], 'Arena', namespace=self.namespace,
                            owner_observation={'observed': False}, host_since=self.now - 10)
                        self.assertEqual(self.history.active_session_host_id('Arena'), '')
                        self.history.seal_arena_participant()
                        self.history.finish_arena(outcome, '2026-12-03 10:00:00')
                    self.assertEqual(self.rows[event]['session_host'], 'reporter' if local else 'peer')

    def test_teardown_does_not_invent_or_transfer_arena_ownership(self):
        for scenario in ('unproved', 'reconnected', 'mode_change', 'gap'):
            with self.subTest(scenario=scenario):
                self.setUp()
                session = self.begin('Arena', [A])
                event = session['participants'][A['id']]['id']
                if scenario != 'unproved':
                    self.observe('Arena', [A], revision=3)
                empty = {'observed': False}
                self.history.observe('active', [], 'Arena', namespace=self.namespace,
                                     owner_observation=empty, host_since=self.now - 10)
                if scenario == 'reconnected':
                    self.observe('Arena', [A], revision=3)
                elif scenario == 'mode_change':
                    self.history.observe('active', [], 'Defense', namespace=self.namespace,
                                         owner_observation=empty, host_since=self.now - 10)
                elif scenario == 'gap':
                    self.history.observe('waiting_log', [], 'Arena', namespace=self.namespace)
                self.history.seal_arena_participant()
                self.finish('Arena')
                self.assertNotIn('session_host', self.rows[event])

    def test_arena_peer_and_reporter_have_no_local_steam_id(self):
        for local in (False, True):
            with self.subTest(local=local):
                self.setUp()
                peer = dict(A, lobby_owner=not local)
                session = self.begin('Arena', [peer])
                event = session['participants'][A['id']]['id']
                self.observe('Arena', [peer], local=local)
                self.finish('Arena')
                item = self.rows[event]
                self.assertEqual(item['session_host'], 'reporter' if local else 'peer')
                self.assertEqual(item['session_host_basis'], 'steam_lobby_v1')
                self.assertEqual(item.get('session_host_peer_id'), None if local else A['id'])
                self.assertEqual(item.get('_session_host_peer_event_id'), None if local else event)
                self.assertNotIn('local_steam_id', item)

    def test_invasion_owner_is_shared_across_only_same_session_participants(self):
        session = self.begin('Invasion', [A, B])
        ids = {sid: state['id'] for sid, state in session['participants'].items()}
        self.observe('Invasion', [A, B])
        self.finish('Invasion')
        for event in ids.values():
            self.assertEqual(self.rows[event]['session_host'], 'peer')
            self.assertEqual(self.rows[event]['session_host_peer_id'], A['id'])
            self.assertEqual(self.rows[event]['_session_host_peer_event_id'], ids[A['id']])

    def test_defense_reporter_is_supported_by_game_mode_and_result(self):
        session = self.begin('Defense', [A])
        event = session['participants'][A['id']]['id']
        self.finish('Defense')
        self.assertEqual((self.rows[event]['session_host'], self.rows[event]['session_host_basis']),
                         ('reporter', 'defense_world_v1'))
        self.assertNotIn('session_host_peer_id', self.rows[event])

    def test_gaps_changes_owner_absent_and_consent_revocation_fail_closed(self):
        for scenario in ('gap', 'rotation', 'changed_owner', 'owner_absent', 'changed_provenance', 'old_owner'):
            with self.subTest(scenario=scenario):
                self.setUp()
                peers = [A, B]
                session = self.begin('Invasion', peers)
                ids = [s['id'] for s in session['participants'].values()]
                if scenario != 'owner_absent':
                    self.observe('Invasion', peers)
                if scenario == 'gap':
                    self.history.observe('waiting_log', [], 'Invasion', namespace=self.namespace,
                                         owner_observation={}, host_since=self.now - 10)
                elif scenario == 'rotation':
                    self.observe('Invasion', peers, revision=2)
                elif scenario == 'changed_owner':
                    self.observe('Invasion', [dict(A, lobby_owner=False), dict(B, lobby_owner=True)])
                elif scenario == 'owner_absent':
                    self.observe('Invasion', [dict(A, lobby_owner=False), B])
                elif scenario == 'changed_provenance':
                    self.provenance['_directory_character'] = 'other-character'
                elif scenario == 'old_owner':
                    self.observe('Invasion', peers, seen_at=self.now - 30)
                self.finish('Invasion')
                for event in ids:
                    self.assertNotIn('session_host', self.rows[event])

    def test_owner_revision_from_finished_fight_is_not_reused(self):
        first = self.begin('Arena', [A])
        event1 = first['participants'][A['id']]['id']
        self.observe('Arena', [A], revision=7)
        self.finish('Arena')
        self.assertEqual(self.rows[event1]['session_host'], 'peer')
        second = self.begin('Arena', [A])
        event2 = second['participants'][A['id']]['id']
        self.assertNotEqual(event1, event2)
        # A previous fight's observation predates the new start.
        self.history.observe('active', [A], 'Arena', namespace=self.namespace,
            owner_observation={'observed': True, 'is_local': False, 'revision': 7,
                               'seen_at': self.now}, host_since=self.now + 1)
        self.finish('Arena')
        self.assertNotIn('session_host', self.rows[event2])

    def test_duration_is_frozen_at_recognized_result_for_each_mode(self):
        for mode, expected in (('Arena', 16), ('Invasion', 21), ('Defense', 21)):
            with self.subTest(mode=mode):
                self.setUp()
                with patch.object(self.history.time, 'monotonic', side_effect=[100.0, 120.2]):
                    session = self.begin(mode, [A])
                    event = session['participants'][A['id']]['id']
                    if mode == 'Arena':
                        self.history.seal_arena_participant()
                    else:
                        self.history.seal_pvp_duration()
                # Time spent processing the screenshot after recognition must
                # not be included in the already-frozen duration.
                self.finish(mode)
                self.assertEqual(self.rows[event]['session_duration_seconds'], expected)
                self.assertEqual(self.rows[event]['_session_duration_scope'], 'tracker_ocr_v1')

    def test_multi_peer_fight_has_one_duration_without_assigning_roles(self):
        with patch.object(self.history.time, 'monotonic', side_effect=[100, 145]):
            session = self.begin('Defense', [A, B])
            events = [state['id'] for state in session['participants'].values()]
            self.history.seal_pvp_duration()
        self.finish('Defense')
        self.assertEqual([self.rows[event]['session_duration_seconds'] for event in events], [45, 45])

    def test_uncertain_end_or_missing_start_never_invents_duration(self):
        for outcome, seal, corrupt in (('no_result', True, False), ('game_closed', True, False),
                                       ('victory', False, False), ('victory', True, True)):
            with self.subTest(outcome=outcome, seal=seal, corrupt=corrupt):
                self.setUp()
                session = self.begin('Arena', [A])
                event = session['participants'][A['id']]['id']
                if seal:
                    self.history.seal_arena_participant()
                if corrupt:
                    session['duration_started'] = float('nan')
                self.history.finish_arena(outcome, '2026-12-03 10:00:00')
                self.assertNotIn('session_duration_seconds', self.rows[event])

    def test_duration_does_not_follow_peer_into_next_fight(self):
        with patch.object(self.history.time, 'monotonic', side_effect=[100, 120, 130]):
            first = self.begin('Arena', [A])
            first_event = first['participants'][A['id']]['id']
            self.history.seal_arena_participant()
            self.finish('Arena')
            second = self.begin('Arena', [A])
            second_event = second['participants'][A['id']]['id']
        self.assertIn('session_duration_seconds', self.rows[first_event])
        self.history.finish_arena('victory', '2026-12-03 10:00:00')
        self.assertNotIn('session_duration_seconds', self.rows[second_event])


if __name__ == '__main__':
    unittest.main()
