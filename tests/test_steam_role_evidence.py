"""Session-scoped role evidence without databases, credentials or network."""
import importlib.util
from datetime import datetime, timedelta
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from application.overlay_peer_roles import RoleTracker


class SteamRoleEvidenceTests(unittest.TestCase):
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
        spec = importlib.util.spec_from_file_location('application._steam_role_evidence_test',
                 Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        self.history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(self.history)
        self.namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        self.provenance = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.history._directory_metadata = lambda namespace: dict(self.provenance)
        self.peer = {'id': '76561198000000001', 'name': 'Steam Player'}
        self.ally = {'id': '76561198000000002', 'name': 'Ally'}
        self.roles = RoleTracker()

    def begin(self, peers=None):
        peers = peers if peers is not None else [self.peer]
        self.history.observe('active', peers, 'Defense', namespace=self.namespace)
        self.roles.update_peers('active', peers)
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)

    def capture(self):
        self.history.capture_pvp_invaders(self.history.pvp_role_token(), self.roles.defense_invader_snapshot())

    def observe_invader(self):
        self.roles.observe({'name': 'Game Character', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.capture()

    def finish(self):
        return self.history.finish_pvp_encounter('victory', '2026-11-30 22:00:00', 'Defense')

    def test_role_is_scoped_to_the_live_event_and_survives_confirmed_death(self):
        self.begin()
        self.observe_invader()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.assertEqual(self.rows[event]['peer_role'], 'invader')
        self.assertEqual(self.rows[event]['session_host'], 'reporter')
        self.assertNotIn('outcome', self.rows[event])
        self.assertNotIn('tracker_outcome', self.rows[event])
        self.roles.observe({'name': 'Game Character', 'role': 'invader', 'event': 'died',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.capture()
        self.finish()
        self.assertEqual(self.rows[event]['peer_role'], 'invader')
        self.assertEqual(self.rows[event]['peer_role_basis'], 'session_inference_v1')
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        self.assertEqual(self.rows[event]['peer_role'], 'invader')
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        next_event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.assertNotEqual(event, next_event)
        self.assertNotIn('peer_role', self.rows[next_event])

    def test_persisted_host_revocation_is_not_copied_to_next_encounter(self):
        self.begin()
        state = self.history._known[self.peer['id']]
        first_id = state['id']
        state['steam']['_session_host_revoked'] = True
        self.rows[first_id]['_session_host_revoked'] = True
        self.history._fight_state(self.peer['id'], state, 'Defense', self.namespace)
        replacement = self.history._known[self.peer['id']]
        self.assertNotEqual(first_id, replacement['id'])
        self.assertTrue(self.rows[first_id]['_session_host_revoked'])
        self.assertNotIn('_session_host_revoked', replacement['steam'])
        self.assertNotIn('_session_host_revoked', self.rows[replacement['id']])

    def test_shared_fight_only_marks_confirmed_invader_not_all_peers(self):
        self.begin()
        self.observe_invader()
        self.roles.update_peers('active', [self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        self.capture()
        ids = {sid: state['id'] for sid, state in self.history._pvp_encounter['participants'].items()}
        self.finish()
        self.assertEqual(self.rows[ids[self.peer['id']]]['peer_role'], 'invader')
        self.assertNotIn('peer_role', self.rows[ids[self.ally['id']]])
        self.assertEqual(self.rows[ids[self.ally['id']]]['tracker_outcome'], 'victory')

    def test_unavailable_changed_consent_conflict_and_stale_session_fail_closed(self):
        for case in ('unavailable', 'changed_provenance', 'conflict', 'stale_token'):
            with self.subTest(case=case):
                self.setUp()
                self.begin()
                token = self.history.pvp_role_token()
                self.observe_invader()
                event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
                if case == 'unavailable':
                    self.history.capture_pvp_invaders(token, None)
                elif case == 'changed_provenance':
                    self.provenance['_directory_character'] = 'character-b'
                elif case == 'conflict':
                    self.history.capture_pvp_invaders(token, {'complete': True, 'peers': {self.peer['id']},
                        'invaders': set(), 'retired': set(), 'conflicts': {self.peer['id']}})
                else:
                    self.history.cancel_pvp_encounter()
                    self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
                    self.history.capture_pvp_invaders(token, self.roles.defense_invader_snapshot())
                    event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
                self.finish()
                self.assertNotIn('peer_role', self.rows[event])

    def test_same_id_reconnected_with_new_event_cannot_inherit_evidence(self):
        self.begin()
        self.observe_invader()
        self.roles.update_peers('active', [])
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.capture()
        self.roles.update_peers('active', [self.peer])
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        self.capture()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.finish()
        self.assertNotIn('peer_role', self.rows[event])

    def test_defense_host_requires_an_observation_in_a_confirmed_defense(self):
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        event = self.history._known[self.peer['id']]['id']
        self.assertNotIn('session_host', self.rows[event])
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        self.assertNotIn('session_host', self.rows[event])
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        self.assertEqual(self.rows[event]['session_host'], 'reporter')
        self.assertEqual(self.rows[event]['_session_host_scope'], 'observed_during_defense_v1')
        self.assertNotIn('outcome', self.rows[event])
        # A normal departure and an unrecognized result do not erase the
        # already observed defense; they must not invent an outcome either.
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.history.cancel_pvp_encounter()
        self.assertEqual(self.rows[event]['session_host'], 'reporter')
        self.assertNotIn('outcome', self.rows[event])

    def test_gap_or_namespace_change_revokes_tentative_evidence(self):
        for case in ('waiting_log', 'steam_unavailable', 'namespace', 'provenance'):
            with self.subTest(case=case):
                self.setUp()
                self.begin()
                self.observe_invader()
                event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
                # A subsequent identical snapshot must preserve the markers
                # needed for an eventual explicit revocation.
                self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
                self.assertIn('_peer_role_scope', self.rows[event])
                self.assertIn('_session_host_scope', self.rows[event])
                if case == 'namespace':
                    other = types.SimpleNamespace(origin='http://127.0.0.1:8001')
                    self.history.observe('active', [self.peer], 'Defense', namespace=other)
                elif case == 'provenance':
                    self.provenance['_directory_character'] = 'character-b'
                    self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
                    # Do not rewrite an event while another character is
                    # selected; suppress it from export until the original
                    # provenance is restored and the revocation can retry.
                    self.assertEqual(self.rows[event]['session_host'], 'reporter')
                    self.assertEqual(self.history.pending_defense_revocation(
                        self.rows[event], 'character-a', event), (True, True))
                    self.assertEqual(self.history.pending_defense_revocation(
                        self.rows[event], 'character-b', event), (False, False))
                    self.provenance['_directory_character'] = 'character-a'
                    self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
                else:
                    self.history.observe(case, [], 'Defense', namespace=self.namespace)
                self.assertNotIn('session_host', self.rows[event])
                self.assertNotIn('_session_host_scope', self.rows[event])
                self.assertNotIn('peer_role', self.rows[event])
                self.assertNotIn('_peer_role_scope', self.rows[event])

    def test_role_conflict_revokes_role_without_erasing_confirmed_defense_host(self):
        self.begin()
        self.observe_invader()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.history.capture_pvp_invaders(self.history.pvp_role_token(), {
            'complete': True, 'peers': {self.peer['id']}, 'invaders': set(),
            'retired': set(), 'conflicts': {self.peer['id']},
        })
        self.assertNotIn('peer_role', self.rows[event])
        self.assertNotIn('_peer_role_scope', self.rows[event])
        self.assertEqual(self.rows[event]['session_host'], 'reporter')

    def test_failed_live_revocation_is_retried_on_the_next_snapshot(self):
        for case in ('gap', 'conflict'):
            with self.subTest(case=case):
                self.setUp()
                self.begin()
                self.observe_invader()
                event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
                original_update = self.history.update_detection
                self.history.update_detection = lambda *args, **kwargs: False
                if case == 'gap':
                    self.history.observe('waiting_log', [], 'Defense', namespace=self.namespace)
                else:
                    self.history.capture_pvp_invaders(self.history.pvp_role_token(), {
                        'complete': True, 'peers': {self.peer['id']}, 'invaders': set(),
                        'retired': set(), 'conflicts': {self.peer['id']},
                    })
                self.assertEqual(self.rows[event]['peer_role'], 'invader')
                self.history.update_detection = original_update
                self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
                self.assertNotIn('peer_role', self.rows[event])
                if case == 'gap':
                    self.assertNotIn('session_host', self.rows[event])
                else:
                    self.assertEqual(self.rows[event]['session_host'], 'reporter')

    def test_reconnection_cannot_transfer_old_role_and_next_fight_has_no_old_scope(self):
        self.begin()
        self.observe_invader()
        first = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        # Another peer remains, so this is a reconnect in the same world.
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        self.history.observe('active', [self.ally], 'Defense', namespace=self.namespace)
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        second = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.assertNotEqual(first, second)
        self.assertNotIn('session_host', self.rows[first])
        self.assertNotIn('peer_role', self.rows[first])
        self.assertEqual(self.rows[second]['session_host'], 'reporter')
        self.assertNotIn('peer_role', self.rows[second])
        self.history.cancel_pvp_encounter()
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        third = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.assertNotEqual(second, third)
        self.assertNotIn('_session_host_scope', self.rows[third])
        self.assertNotIn('_peer_role_scope', self.rows[third])

    def test_defense_world_survives_individual_result_and_collects_new_peer(self):
        third = {'id': '76561198000000003', 'name': 'Third'}
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.history.capture_pvp_invaders(token, {'complete': True,
            'peers': {self.peer['id'], self.ally['id']}, 'invaders': {self.peer['id'], self.ally['id']},
            'retired': set(), 'conflicts': set()})
        original = {sid: state['id'] for sid, state in self.history._pvp_encounter['participants'].items()}
        self.finish()
        self.assertIsNone(self.history._pvp_encounter)
        self.assertIs(self.history.pvp_role_token(), token)
        self.assertEqual(self.rows[original[self.peer['id']]]['tracker_outcome'], 'victory')
        self.history.observe('active', [self.ally], 'Defense', namespace=self.namespace)
        self.assertIs(self.history.pvp_role_token(), token)
        self.history.observe('active', [self.ally, third], 'Defense', namespace=self.namespace)
        self.history.capture_pvp_invaders(token, {'complete': True,
            'peers': {self.ally['id'], third['id']}, 'invaders': {self.ally['id'], third['id']},
            'retired': {self.peer['id']}, 'conflicts': set()})
        event = self.history._defense_world['participants'][third['id']]['id']
        self.assertEqual(self.rows[event]['session_host'], 'reporter')
        self.assertEqual(self.rows[event]['peer_role'], 'invader')
        self.assertNotIn('outcome', self.rows[event])
        self.assertNotIn('tracker_outcome', self.rows[event])
        # A complete active empty snapshot ends the world but leaves the
        # already-published proof intact for historical observations.
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())
        self.assertEqual(self.rows[event]['peer_role'], 'invader')
        self.assertEqual(self.rows[event]['session_host'], 'reporter')

    def test_empty_snapshot_before_any_peer_or_reader_loss_is_not_world_end(self):
        self.begin([])
        token = self.history.pvp_role_token()
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.assertIs(self.history.pvp_role_token(), token)
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        self.history.observe('waiting_log', [], 'Defense', namespace=self.namespace)
        self.assertIs(self.history.pvp_role_token(), token)
        # A gap is never proof of a player's departure and invalidates only
        # the evidence collected through the blind interval.
        self.assertTrue(self.history._defense_world['observation_gap'])
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())

    def test_last_peer_leaving_keeps_individual_combat_for_later_result(self):
        self.begin()
        self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())
        self.assertIsNotNone(self.history._pvp_encounter)
        self.finish()
        self.assertEqual(self.rows[event]['outcome'], 'victory')
        self.assertEqual(self.rows[event]['session_host'], 'reporter')

    def test_next_combat_in_same_world_has_new_event_and_no_old_result_or_duration(self):
        self.begin()
        self.observe_invader()
        token = self.history.pvp_role_token()
        first = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.finish()
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        second = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.assertIs(self.history.pvp_role_token(), token)
        self.assertNotEqual(first, second)
        self.assertEqual(self.rows[first]['outcome'], 'victory')
        self.assertNotIn('outcome', self.rows[second])
        self.assertNotIn('tracker_outcome', self.rows[second])
        self.assertNotIn('session_duration_seconds', self.rows[second])

    def test_mode_change_closes_world_without_erasing_confirmed_event(self):
        self.begin()
        self.observe_invader()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.history.observe('active', [self.peer], 'Invasion', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())
        self.assertEqual(self.rows[event]['session_host'], 'reporter')
        self.assertEqual(self.rows[event]['peer_role'], 'invader')

    def test_complete_empty_snapshot_closes_world_even_if_mode_is_temporarily_unknown(self):
        self.begin()
        self.observe_invader()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.history.observe('active', [], 'Unknown', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())
        self.assertIsNotNone(self.history._pvp_encounter)
        self.assertEqual(self.rows[event]['session_host'], 'reporter')

    def install_result_writer(self):
        def append(provenance, records):
            self.assertEqual(provenance, self.provenance)
            result = {}
            for record in records:
                ident = record['event_id']
                self.assertEqual(self.rows[ident]['id'], record['steam_id'])
                self.rows[ident].setdefault('participant_results', []).append(dict(record['result']))
                self.rows[ident]['_participant_results_scope'] = 'defense_death_inference_v1'
                result[ident] = dict(self.rows[ident])
            return result
        self.history.append_defense_participant_results = append

    def reference(self, ident, owner='character-a', previous=None):
        stamp = (datetime.now() + timedelta(seconds=2)).strftime('%Y-%m-%d %H:%M:%S')
        return ident, owner, previous, stamp

    def test_confirmed_death_records_one_defeat_and_present_ally_victory(self):
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.history.capture_pvp_invaders(token, {'complete': True,
            'peers': {self.peer['id'], self.ally['id']}, 'invaders': {self.peer['id']},
            'retired': set(), 'conflicts': set()})
        self.install_result_writer()
        evidence = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': self.peer['id'],
                    'allies': ((self.ally['id'], 'ally'),), 'departed': False}
        self.assertTrue(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
        ids = {sid: state['id'] for sid, state in self.history._defense_world['participants'].items()}
        defeat = self.rows[ids[self.peer['id']]]['participant_results'][0]
        victory = self.rows[ids[self.ally['id']]]['participant_results'][0]
        self.assertEqual((defeat['role'], defeat['outcome']), ('invader', 'defeat'))
        self.assertEqual((victory['role'], victory['outcome']), ('ally', 'victory'))
        self.assertEqual((defeat['event_id'], defeat['occurred_at']), (victory['event_id'], victory['occurred_at']))
        self.assertNotIn('outcome', self.rows[ids[self.peer['id']]])
        self.assertFalse(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
        self.assertEqual(len(self.rows[ids[self.ally['id']]]['participant_results']), 1)

    def test_defense_legacy_result_accepts_exact_shared_pvp_event_id(self):
        import uuid
        import time
        self.begin()
        self.observe_invader()
        self.install_result_writer()
        token = self.history.pvp_role_token()
        evidence = {'peers': frozenset((self.peer['id'],)), 'invader_id': self.peer['id'],
                    'allies': (), 'departed': False}
        event_id, occurred_at = str(uuid.uuid4()), time.time()
        self.assertTrue(self.history.record_defense_death(token, evidence,
                        sighting_reference=self.reference(1), event_id=event_id, occurred_at=occurred_at))
        row = self.rows[self.history._defense_world['participants'][self.peer['id']]['id']]
        self.assertEqual(row['participant_results'][0]['event_id'], event_id)

    def test_death_time_within_first_second_requires_actual_order(self):
        self.begin()
        self.observe_invader()
        self.install_result_writer()
        token = self.history.pvp_role_token()
        evidence = {'peers': frozenset((self.peer['id'],)), 'invader_id': self.peer['id'],
                    'allies': (), 'departed': False}
        second = datetime.now().replace(microsecond=0)
        self.history._defense_world['world_started_at'] = (second + timedelta(microseconds=100000)).timestamp()
        earlier = (second + timedelta(microseconds=50000)).strftime('%Y-%m-%d %H:%M:%S.%f')
        later = (second + timedelta(microseconds=200000)).strftime('%Y-%m-%d %H:%M:%S.%f')
        old_row = second.strftime('%Y-%m-%d %H:%M:%S')
        self.assertFalse(self.history.record_defense_death(token, evidence,
                         sighting_reference=(1, 'character-a', None, earlier)))
        # A previous SQLite row's subsecond order is unknown; fail closed.
        self.assertFalse(self.history.record_defense_death(token, evidence,
                         sighting_reference=(2, 'character-a', None, old_row)))
        self.assertTrue(self.history.record_defense_death(token, evidence,
                        sighting_reference=(3, 'character-a', None, later)))

    def test_death_evidence_rejects_gaps_unknown_peers_wrong_context_and_ally_roles(self):
        for case in ('peers', 'role', 'provenance', 'gap', 'token'):
            with self.subTest(case=case):
                self.setUp()
                self.begin([self.peer, self.ally])
                self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
                token = self.history.pvp_role_token()
                self.history.capture_pvp_invaders(token, {'complete': True,
                    'peers': {self.peer['id'], self.ally['id']}, 'invaders': {self.peer['id']},
                    'retired': set(), 'conflicts': set()})
                self.install_result_writer()
                evidence = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': self.peer['id'],
                            'allies': ((self.ally['id'], 'hunter'),), 'departed': False}
                if case == 'peers':
                    evidence['peers'] = frozenset((self.peer['id'],))
                elif case == 'role':
                    evidence['allies'] = ((self.ally['id'], 'cooperator'),)
                elif case == 'provenance':
                    self.provenance['_directory_character'] = 'other-character'
                elif case == 'gap':
                    self.history.observe('waiting_log', [], 'Defense', namespace=self.namespace)
                else:
                    token = object()
                self.assertFalse(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
                self.assertTrue(all('participant_results' not in row for row in self.rows.values()))

    def test_departed_last_invader_has_bounded_finalization_without_new_world(self):
        self.begin()
        self.observe_invader()
        self.install_result_writer()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        token = self.history.defense_death_token()
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.assertIsNone(self.history.pvp_role_token())
        self.assertIs(self.history.defense_death_token(), token)
        now = self.history.time.monotonic()
        evidence = {'peers': frozenset(), 'invader_id': self.peer['id'], 'allies': (),
                    'departed': True, 'departed_at': now, 'previous_peers': frozenset((self.peer['id'],))}
        self.assertTrue(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
        self.assertEqual(self.rows[event]['participant_results'][0]['outcome'], 'defeat')

    def test_departed_invader_and_still_present_hunter_are_recorded(self):
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.history.capture_pvp_invaders(token, {'complete': True,
            'peers': {self.peer['id'], self.ally['id']}, 'invaders': {self.peer['id']},
            'retired': set(), 'conflicts': set()})
        self.install_result_writer()
        ids = {sid: state['id'] for sid, state in self.history._defense_world['participants'].items()}
        self.history.observe('active', [self.ally], 'Defense', namespace=self.namespace)
        evidence = {'peers': frozenset((self.ally['id'],)), 'invader_id': self.peer['id'],
                    'allies': ((self.ally['id'], 'hunter'),), 'departed': True,
                    'departed_at': self.history.time.monotonic(),
                    'previous_peers': frozenset((self.peer['id'], self.ally['id']))}
        self.assertTrue(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
        self.assertEqual(self.rows[ids[self.peer['id']]]['participant_results'][0]['outcome'], 'defeat')
        self.assertEqual(self.rows[ids[self.ally['id']]]['participant_results'][0]['role'], 'hunter')
        self.assertEqual(self.rows[ids[self.ally['id']]]['participant_results'][0]['outcome'], 'victory')

    def test_two_distinct_deaths_accumulate_for_the_same_present_ally(self):
        third = {'id': '76561198000000003', 'name': 'Third'}
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        def capture(invader, peers):
            self.history.capture_pvp_invaders(token, {'complete': True, 'peers': set(peers),
                'invaders': {invader}, 'retired': set(), 'conflicts': set()})
        capture(self.peer['id'], (self.peer['id'], self.ally['id']))
        self.install_result_writer()
        ally_event = self.history._defense_world['participants'][self.ally['id']]['id']
        first = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': self.peer['id'],
                 'allies': ((self.ally['id'], 'ally'),), 'departed': False}
        self.assertTrue(self.history.record_defense_death(token, first, sighting_reference=self.reference(1)))
        self.finish()
        self.history.observe('active', [self.ally, third], 'Defense', namespace=self.namespace)
        capture(third['id'], (self.ally['id'], third['id']))
        second = {'peers': frozenset((self.ally['id'], third['id'])), 'invader_id': third['id'],
                  'allies': ((self.ally['id'], 'ally'),), 'departed': False}
        self.assertTrue(self.history.record_defense_death(token, second, sighting_reference=self.reference(2)))
        results = self.rows[ally_event]['participant_results']
        self.assertEqual([entry['outcome'] for entry in results], ['victory', 'victory'])
        self.assertNotEqual(results[0]['event_id'], results[1]['event_id'])

    def test_explicit_death_without_identified_invader_counts_only_proven_allies(self):
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.install_result_writer()
        evidence = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': None,
                    'allies': ((self.ally['id'], 'ally'),), 'unidentified': True, 'departed': False}
        sighting = {'name': 'Same game name', 'role': 'invader', 'event': 'died',
                    'mode': 'Defense', 'relation': 'opponent'}
        first = self.reference(41)
        self.assertTrue(self.history.record_defense_death(token, evidence, sighting=sighting, sighting_reference=first))
        self.assertFalse(self.history.record_defense_death(token, evidence, sighting=sighting, sighting_reference=first))
        # A visible OCR message can outlive the 45-second dedup window.
        # Its new rows remain aliases until a confirmed new arrival.
        self.assertFalse(self.history.record_defense_death(token, evidence, sighting=sighting,
                                                            sighting_reference=self.reference(42, previous=41)))
        self.assertFalse(self.history.record_defense_death(token, evidence, sighting=sighting,
                                                            sighting_reference=self.reference(43, previous=42)))
        self.assertTrue(self.history.record_defense_death(token, evidence, sighting=sighting,
                                                           sighting_reference=self.reference(44)))
        ids = {sid: state['id'] for sid, state in self.history._defense_world['participants'].items()}
        self.assertNotIn('participant_results', self.rows[ids[self.peer['id']]])
        results = self.rows[ids[self.ally['id']]]['participant_results']
        self.assertEqual([(entry['role'], entry['outcome']) for entry in results],
                         [('ally', 'victory'), ('ally', 'victory')])
        self.assertNotEqual(results[0]['event_id'], results[1]['event_id'])
        self.assertTrue(all('name' not in entry for entry in results))

    def test_unidentified_death_requires_explicit_mode_and_matching_character(self):
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.install_result_writer()
        evidence = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': None,
                    'allies': ((self.ally['id'], 'hunter'),), 'unidentified': True, 'departed': False}
        explicit = {'name': 'Invader', 'role': 'invader', 'event': 'died',
                    'mode': 'Defense', 'relation': 'opponent'}
        for sighting, reference in ((dict(explicit, mode='Unknown', relation='unknown'), self.reference(1)),
                                    (explicit, self.reference(2, owner='other-character')), (explicit, self.reference(3, owner=None)),
                                    (explicit, None)):
            with self.subTest(sighting=sighting, reference=reference):
                self.assertFalse(self.history.record_defense_death(token, evidence, sighting=sighting,
                                                                    sighting_reference=reference))
        self.assertTrue(all('participant_results' not in row for row in self.rows.values()))

    def test_death_reference_must_belong_to_current_defense_world(self):
        self.begin([self.peer, self.ally])
        self.history.observe('active', [self.peer, self.ally], 'Defense', namespace=self.namespace)
        token = self.history.pvp_role_token()
        self.install_result_writer()
        evidence = {'peers': frozenset((self.peer['id'], self.ally['id'])), 'invader_id': None,
                    'allies': ((self.ally['id'], 'ally'),), 'unidentified': True, 'departed': False}
        sighting = {'name': 'Invader', 'role': 'invader', 'event': 'died',
                    'mode': 'Defense', 'relation': 'opponent'}
        old = (datetime.now() - timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')
        future = (datetime.now() + timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')
        for stamp in (old, future):
            self.assertFalse(self.history.record_defense_death(
                token, evidence, sighting=sighting, sighting_reference=(1, 'character-a', None, stamp)))
        self.assertFalse(self.history.record_defense_death(
            token, evidence, sighting=sighting, sighting_reference=self.reference(2, previous=99)))
        self.assertFalse(self.history.record_defense_death(
            token, evidence, sighting=sighting, sighting_reference=self.reference(3, previous=2)))
        self.assertTrue(self.history.record_defense_death(
            token, evidence, sighting=sighting, sighting_reference=self.reference(1)))

    def test_departed_death_rejected_after_timeout_reconnect_or_mode_change(self):
        for case in ('timeout', 'reconnect', 'mode'):
            with self.subTest(case=case):
                self.setUp()
                self.begin()
                self.observe_invader()
                self.install_result_writer()
                token = self.history.defense_death_token()
                self.history.observe('active', [], 'Defense', namespace=self.namespace)
                now = self.history.time.monotonic()
                evidence = {'peers': frozenset(), 'invader_id': self.peer['id'], 'allies': (),
                            'departed': True, 'departed_at': now, 'previous_peers': frozenset((self.peer['id'],))}
                if case == 'timeout':
                    evidence['departed_at'] = now - 16
                elif case == 'reconnect':
                    self.history.observe('active', [self.peer], 'Defense', namespace=self.namespace)
                else:
                    self.history.observe('active', [], 'Arena', namespace=self.namespace)
                self.assertFalse(self.history.record_defense_death(token, evidence, sighting_reference=self.reference(1)))
                self.assertTrue(all('participant_results' not in row for row in self.rows.values()))

    def test_pending_revocation_survives_cancel_and_preserves_newer_metadata(self):
        from application.defense_live_evidence import without_revoked_evidence
        self.begin()
        self.observe_invader()
        event = self.history._pvp_encounter['participants'][self.peer['id']]['id']
        self.history.revoke_live_defense_evidence = lambda *args, **kwargs: (False, None)
        self.history.observe('waiting_log', [], 'Defense', namespace=self.namespace)
        self.history.cancel_pvp_encounter()
        self.assertEqual(self.history.pending_defense_revocation(self.rows[event], 'character-a', event), (True, True))
        self.rows[event].update(outcome='victory', result_scope='tracker_encounter_v1',
                                session_duration_seconds=47, country_code='FR')
        def atomic(event_id, provenance, *, host, role):
            self.assertEqual(provenance, self.provenance)
            self.rows[event_id] = without_revoked_evidence(self.rows[event_id], host=host, role=role)
            return True, dict(self.rows[event_id])
        self.history.revoke_live_defense_evidence = atomic
        self.history.observe('active', [], 'Unknown', namespace=self.namespace)
        self.assertNotIn('session_host', self.rows[event])
        self.assertNotIn('peer_role', self.rows[event])
        self.assertEqual(self.rows[event]['outcome'], 'victory')
        self.assertEqual(self.rows[event]['session_duration_seconds'], 47)
        self.assertEqual(self.rows[event]['country_code'], 'FR')
        self.assertEqual(self.history.pending_defense_revocation(self.rows[event], 'character-a', event), (False, False))


if __name__ == '__main__':
    unittest.main()
