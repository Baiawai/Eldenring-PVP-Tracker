"""Synthetic OCR → Steam correlation → participant events; no real data."""
import importlib.util
from datetime import datetime
from pathlib import Path
import sys
import types
import unittest
import uuid
from unittest.mock import patch

from application.overlay_peer_roles import RoleTracker


class LivePvpDeathPipelineTests(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.next_id = 0
        def record(message, mode, kind, metadata, **kwargs):
            self.next_id += 1
            self.rows[self.next_id] = dict(metadata)
            return self.next_id
        def update(ident, message, mode=None, metadata=None):
            self.rows[ident] = dict(metadata)
            return True
        def append(provenance, records, *, subject_ref=None, host_ref=None):
            local = '_local_character' in provenance
            field = 'local_pvp_events' if local else 'pvp_events'
            updated = {}
            for record in records:
                ident, item = record['event_id'], dict(self.rows[record['event_id']])
                values = [entry for entry in item.get(field, [])
                          if entry['event_id'] != record['result']['event_id']]
                item[field] = values + [dict(record['result'])]
                self.rows[ident] = item
                updated[ident] = item
            return updated
        def revoke(provenance, records):
            field = 'local_pvp_events' if '_local_character' in provenance else 'pvp_events'
            updated = {}
            for record in records:
                ident, item = record['event_id'], dict(self.rows[record['event_id']])
                item[field] = [entry for entry in item.get(field, [])
                               if entry['event_id'] != record['pvp_event_id']]
                self.rows[ident] = item
                updated[ident] = item
            return updated
        def mark(provenance, ident, steam_id, *, promote_mode=None):
            item = dict(self.rows[ident])
            if item.get('id') != steam_id or any(item.get(k) != v for k, v in provenance.items()):
                return None
            item.setdefault('pvp_events', [])
            item.setdefault('_pvp_events_scope', 'pvp_event_v1')
            self.rows[ident] = item
            return item
        detection = types.ModuleType('application.detection_history')
        detection.record_detection, detection.update_detection = record, update
        detection.append_pvp_events = append
        detection.revoke_pvp_events = revoke
        detection.mark_pvp_observation = mark
        spec = importlib.util.spec_from_file_location('application._test_live_pvp_history',
                    Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        self.history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(self.history)
        self.namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        self.proof = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.history._directory_metadata = lambda namespace: dict(self.proof)
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.invader = {'id': '76561198000000001', 'name': 'Different Steam Name'}
        self.ally = {'id': '76561198000000002', 'name': 'Friend'}
        self.death = {'name': 'Different Game Name', 'role': 'invader', 'event': 'died',
                      'mode': 'Defense', 'relation': 'opponent'}

    def setup_world(self, peers):
        self.roles.update_peers('active', peers)
        self.history.observe('active', peers, 'Defense', namespace=self.namespace)
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)

    def capture(self):
        token = self.history.defense_death_token()
        event_id = str(uuid.uuid4())
        now = __import__('time').time()
        reference = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        frozen = {}
        def callback(snapshot):
            frozen.update(snapshot)
            return self.history.record_pvp_death(token, snapshot, sighting=self.death,
                        sighting_reference=reference, event_id=event_id, occurred_at=now)
        self.assertTrue(self.roles.with_pvp_death_snapshot(self.death, callback))
        return event_id, frozen

    def test_new_observation_does_not_inherit_local_results_or_previous_world_time(self):
        self.setup_world([self.invader])
        ident = self.invader['id']
        old = self.history._known[ident]
        old['first_seen_at'] = 1.0
        old['steam'].update({'local_pvp_events': [{'event_id': 'old'}],
                             '_local_pvp_events_scope': 'local',
                             '_local_pvp_event_subject_refs': {'old': 1},
                             '_local_pvp_event_host_refs': {'old': 1},
                             '_pvp_managed': True})
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        current = self.history._known[ident]
        for field in ('local_pvp_events', '_local_pvp_events_scope',
                      '_local_pvp_event_subject_refs', '_local_pvp_event_host_refs', '_pvp_managed'):
            self.assertNotIn(field, current['steam'])
        self.assertGreater(current['first_seen_at'], 1.0)

    def test_pvp_marker_follows_unknown_transition_and_a_reconnection(self):
        ident = self.invader['id']
        self.history.observe('active', [self.invader], 'Unknown', namespace=self.namespace)
        first = self.history._known[ident]
        self.assertNotIn('pvp_events', self.rows[first['id']])
        self.history.observe('active', [self.invader], 'Defense', namespace=self.namespace)
        self.assertEqual(self.rows[first['id']]['pvp_events'], [])
        self.history.observe('active', [], 'Defense', namespace=self.namespace)
        self.history.observe('active', [self.invader], 'Defense', namespace=self.namespace)
        second = self.history._known[ident]
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(self.rows[second['id']]['pvp_events'], [])
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        third = self.history._known[ident]
        self.assertNotEqual(second['id'], third['id'])
        self.assertEqual(self.rows[third['id']]['pvp_events'], [])

    def test_initial_pvp_observation_contains_marker_at_record_time(self):
        observed_at_creation = []
        original_record = self.history.record_detection
        def capture_record(message, mode, kind, metadata, **kwargs):
            observed_at_creation.append(dict(metadata))
            return original_record(message, mode, kind, metadata, **kwargs)
        self.history.record_detection = capture_record
        self.history.observe('active', [self.invader], 'Defense', namespace=self.namespace)
        self.assertEqual(observed_at_creation[0]['pvp_events'], [])
        self.assertEqual(observed_at_creation[0]['_pvp_events_scope'], 'pvp_event_v1')

    def test_pvp_start_promotes_unknown_peer_before_next_snapshot(self):
        for mode in ('Defense', 'Invasion'):
            with self.subTest(mode=mode):
                self.setUp()
                self.history.observe('active', [self.invader], 'Unknown', namespace=self.namespace)
                initial = self.history._known[self.invader['id']]['id']
                self.history.begin_pvp_encounter(mode, namespace=self.namespace)
                state = self.history._known[self.invader['id']]
                self.assertEqual(state['id'], initial)
                self.assertEqual(state['mode'], mode)
                self.assertEqual(self.rows[initial]['pvp_events'], [])

    def test_failed_authorized_marker_does_not_promote_or_publish_fallback(self):
        for transition in ('observe', 'begin'):
            with self.subTest(transition=transition):
                self.setUp()
                self.history.observe('active', [self.invader], 'Unknown', namespace=self.namespace)
                with patch.object(self.history, 'mark_pvp_observation', return_value=None), \
                     patch.object(self.history, 'update_detection', wraps=self.history.update_detection) as update:
                    if transition == 'observe':
                        self.history.observe('active', [self.invader], 'Defense', namespace=self.namespace)
                    else:
                        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
                    self.assertEqual(self.history._known[self.invader['id']]['mode'], 'Unknown')
                    update.assert_not_called()

    def test_marker_exception_preserves_tracking_without_promoting(self):
        self.history.observe('active', [self.invader], 'Unknown', namespace=self.namespace)
        with patch.object(self.history, 'mark_pvp_observation', side_effect=RuntimeError('synthetic')):
            with self.assertLogs(self.history.__name__, level='ERROR'):
                self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        self.assertEqual(self.history._known[self.invader['id']]['mode'], 'Unknown')

    def test_defense_new_fight_preserves_time_within_same_world(self):
        self.setup_world([self.invader])
        ident = self.invader['id']
        self.history._known[ident]['first_seen_at'] = 123.0
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        self.assertEqual(self.history._known[ident]['first_seen_at'], 123.0)

    def test_unidentified_death_rejects_stale_steam_snapshot(self):
        self.setup_world([self.invader])
        self.now += 6
        self.assertFalse(self.roles.stage_unidentified_death(self.death, str(uuid.uuid4()),
                         expected_peers=frozenset({self.invader['id']})))

    def test_unknown_victim_is_enriched_on_same_uuid_after_unique_departure(self):
        # Both history and RoleTracker use the same progressing monotonic
        # clock; the finalizer must still be valid at the 20-second boundary.
        with patch.object(self.history.time, 'monotonic', side_effect=lambda: self.now):
            self.setup_world([self.invader])
            event_id, snapshot = self.capture()
            event_row = self.history._known[self.invader['id']]['id']
            initial = self.rows[event_row]['pvp_events'][0]
            self.assertEqual((initial['participant_role'], initial['outcome'], initial['reporter_outcome']),
                             ('unknown', None, None))
            self.assertTrue(self.roles.stage_unidentified_death(self.death, event_id,
                                                                expected_peers=snapshot['peers']))
            self.roles.observe(self.death)
            for i in range(1, 21):
                self.now += 1
                self.roles.update_peers('active', [])
                self.history.observe('active', [], 'Defense', namespace=self.namespace)
            matches = self.roles.take_death_correlations()
            self.assertEqual(len(matches), 1)
            self.assertTrue(self.history.resolve_pvp_death_correlation(matches[0]))
            event = self.rows[event_row]['pvp_events'][0]
            self.assertEqual((event['event_id'], event['subject_steam_id'], event['outcome'],
                              event['reporter_outcome']), (event_id, self.invader['id'], 'defeat', 'victory'))
            self.assertEqual(len(self.rows[event_row]['pvp_events']), 1)
            self.assertEqual(len(self.rows[event_row]['local_pvp_events']), 1)

    def test_known_ally_gets_victory_before_invader_is_identified(self):
        self.setup_world([self.invader, self.ally])
        self.roles.observe({'name': 'Friend', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        event_id, _ = self.capture()
        ally_row = self.history._known[self.ally['id']]['id']
        result = self.rows[ally_row]['pvp_events'][0]
        self.assertEqual((result['event_id'], result['outcome'], result['subject_steam_id'],
                          result['reporter_outcome']), (event_id, 'victory', None, None))

    def test_previously_bound_invader_can_disconnect_before_death_ocr(self):
        with patch.object(self.history.time, 'monotonic', side_effect=lambda: self.now):
            self.setup_world([self.invader])
            self.history.observe('active', [self.invader], 'Defense', namespace=self.namespace)
            self.roles.observe({'name': self.death['name'], 'role': 'invader', 'event': 'invaded',
                                'mode': 'Defense', 'relation': 'opponent'})
            self.roles.update_peers('active', [])
            self.history.observe('active', [], 'Defense', namespace=self.namespace)
            event_id, snapshot = self.capture()
            self.assertEqual(snapshot['subject_steam_id'], self.invader['id'])
            row = self.rows[self.history._defense_finalizing['world']['participants'][self.invader['id']]['id']]
            self.assertEqual((row['pvp_events'][0]['event_id'], row['pvp_events'][0]['outcome']),
                             (event_id, 'defeat'))

    def test_incomplete_or_old_snapshot_refuses_event(self):
        self.setup_world([self.invader])
        token = self.history.defense_death_token()
        snapshot = {'peers': frozenset(), 'roles': {}, 'host_id': None, 'subject_steam_id': None}
        reference = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        self.assertFalse(self.history.record_pvp_death(token, snapshot, sighting=self.death,
                         sighting_reference=reference, event_id=str(uuid.uuid4()),
                         occurred_at=__import__('time').time()))

    def test_old_correlation_cannot_cross_into_new_world(self):
        self.setup_world([self.invader])
        event_id, snapshot = self.capture()
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        match = {'receipt': event_id, 'steam_id': self.invader['id'], 'role': 'invader',
                 'death_peers': snapshot['peers']}
        self.assertFalse(self.history.resolve_pvp_death_correlation(match))

    def test_local_event_does_not_require_network_consent(self):
        self.history._namespace = lambda _namespace: None
        self.history._directory_metadata = lambda _namespace: {'_directory_character': False}
        self.roles.update_peers('active', [self.invader])
        self.history.observe('active', [self.invader], 'Defense')
        self.history.begin_pvp_encounter('Defense')
        event_id, _ = self.capture()
        row = self.rows[self.history._known[self.invader['id']]['id']]
        self.assertEqual(row['local_pvp_events'][0]['event_id'], event_id)
        self.assertNotIn('pvp_events', row)

    def test_invasion_death_can_resolve_after_own_fight_ends_but_not_new_world(self):
        host = {'id': '76561198000000003', 'name': 'Host Steam'}
        hunter_death = {'name': 'Hunter Game', 'role': 'hunter', 'event': 'died',
                        'mode': 'Invasion', 'relation': 'opponent'}
        with patch.object(self.history.time, 'monotonic', side_effect=lambda: self.now):
            self.roles.begin_invasion()
            self.roles.update_peers('active', [host, self.invader])
            self.history.observe('active', [host, self.invader], 'Invasion', namespace=self.namespace)
            self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
            session = self.history._pvp_encounter
            session['host_evidence'] = types.SimpleNamespace(
                invalid=False, departed=False, expired=False, kind='peer', peer_id=host['id'],
                peer_event_id=self.history._known[host['id']]['id'], seen_at=__import__('time').time(),
                last_revision=None)
            token = self.roles.update_peers('active', [host, self.invader])
            self.roles.set_invasion_steam_host(host['id'], token)
            event_id = str(uuid.uuid4())
            reference = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
            frozen = {}
            def callback(snapshot):
                frozen.update(snapshot)
                return self.history.record_pvp_death(session['role_token'], snapshot, sighting=hunter_death,
                            sighting_reference=reference, event_id=event_id, occurred_at=__import__('time').time())
            self.assertTrue(self.roles.with_pvp_death_snapshot(hunter_death, callback))
            self.assertTrue(self.roles.stage_unidentified_death(hunter_death, event_id,
                                                               expected_peers=frozen['peers']))
            self.roles.observe(hunter_death)
            self.history.finish_pvp_encounter('no_result', '2026-12-03 12:00:00', 'Invasion')
            self.roles.end_invasion()
            for _ in range(20):
                self.now += 1
                self.roles.update_peers('active', [host])
                self.history.observe('active', [host], 'Invasion', namespace=self.namespace)
            matches = self.roles.take_death_correlations()
            self.assertEqual(len(matches), 1)
            self.assertTrue(self.history.resolve_pvp_death_correlation(matches[0]))
            row = self.rows[session['participants'][self.invader['id']]['id']]
            self.assertEqual((row['pvp_events'][0]['subject_steam_id'], row['pvp_events'][0]['outcome']),
                             (self.invader['id'], 'defeat'))

    def test_invasion_bound_ally_disconnects_before_ocr_without_losing_result(self):
        host = {'id': '76561198000000003', 'name': 'Host Steam'}
        with patch.object(self.history.time, 'monotonic', side_effect=lambda: self.now):
            self.roles.begin_invasion()
            self.roles.update_peers('active', [host, self.ally])
            self.history.observe('active', [host, self.ally], 'Invasion', namespace=self.namespace)
            self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
            session = self.history._pvp_encounter
            session['host_evidence'] = types.SimpleNamespace(
                invalid=False, departed=False, expired=False, kind='peer', peer_id=host['id'],
                peer_event_id=self.history._known[host['id']]['id'], seen_at=__import__('time').time(),
                last_revision=None, mode='Invasion', observe=lambda *_a, **_kw: None)
            token = self.roles.update_peers('active', [host, self.ally])
            self.roles.set_invasion_steam_host(host['id'], token)
            self.roles.observe({'name': 'Friend', 'role': 'cooperator', 'event': 'joined',
                                'mode': 'Invasion', 'relation': 'opponent'})
            self.now += 1
            token = self.roles.update_peers('active', [host])
            self.history.observe('active', [host], 'Invasion', namespace=self.namespace)
            self.roles.set_invasion_steam_host(host['id'], token)
            death = {'name': 'Friend', 'role': 'cooperator', 'event': 'died',
                     'mode': 'Invasion', 'relation': 'opponent'}
            reference = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
            event_id = str(uuid.uuid4())
            self.assertTrue(self.roles.with_pvp_death_snapshot(death,
                lambda snapshot: self.history.record_pvp_death(session['role_token'], snapshot, sighting=death,
                    sighting_reference=reference, event_id=event_id, occurred_at=__import__('time').time())))
            row = self.rows[session['participants'][self.ally['id']]['id']]
            self.assertEqual((row['pvp_events'][0]['subject_steam_id'], row['pvp_events'][0]['outcome']),
                             (self.ally['id'], 'defeat'))

    def test_invalid_host_revokes_dependent_event_and_guards_failed_retry(self):
        host = {'id': '76561198000000003', 'name': 'Host Steam'}
        self.roles.begin_invasion()
        self.roles.update_peers('active', [host, self.invader])
        self.history.observe('active', [host, self.invader], 'Invasion', namespace=self.namespace)
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        session = self.history._pvp_encounter
        session['host_evidence'] = types.SimpleNamespace(
            invalid=False, departed=False, expired=False, kind='peer', peer_id=host['id'],
            peer_event_id=self.history._known[host['id']]['id'], seen_at=__import__('time').time(),
            last_revision=None)
        token = self.roles.update_peers('active', [host, self.invader])
        self.roles.set_invasion_steam_host(host['id'], token)
        death = {'name': 'Hunter Game', 'role': 'hunter', 'event': 'died',
                 'mode': 'Invasion', 'relation': 'opponent'}
        reference = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        event_id = str(uuid.uuid4())
        self.assertTrue(self.roles.with_pvp_death_snapshot(death,
            lambda snapshot: self.history.record_pvp_death(session['role_token'], snapshot, sighting=death,
                sighting_reference=reference, event_id=event_id, occurred_at=__import__('time').time())))
        row_id = self.history._known[self.invader['id']]['id']
        self.assertEqual(self.rows[row_id]['pvp_events'][0]['event_id'], event_id)
        session['host_evidence'].invalid = True
        original_revoke = self.history.revoke_pvp_events
        self.history.revoke_pvp_events = lambda *_a, **_kw: None
        with self.history._lock:
            self.history._invalidate_invasion_death_hosts(session)
        self.assertTrue(self.history.pending_pvp_revocation(self.rows[row_id], 'character-a', row_id))
        self.history.revoke_pvp_events = original_revoke
        with self.history._lock:
            self.history._retry_pending_pvp_revocations()
        self.assertFalse(self.history.pending_pvp_revocation(self.rows[row_id], 'character-a', row_id))
        self.assertEqual(self.rows[row_id]['pvp_events'], [])
        self.assertEqual(self.rows[row_id]['local_pvp_events'], [])


if __name__ == '__main__':
    unittest.main()
