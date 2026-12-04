"""Synthetic long invasions: one Steam owner, UI and participant events.

No live Steam account, tracker process or application database is used.
"""
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from application.pvp_terminal_events import record_terminal
from application.steam_lobby_owner import annotate_lobby_owner, retain_session_host
import tests.test_live_pvp_death_pipeline as fixtures
import tests.test_pvp_event_atomic as atomic_fixtures


HOST = {'id': '76561198000000001', 'name': 'Host', 'lobby_owner': True}
ALLY = {'id': '76561198000000002', 'name': 'Ally', 'lobby_owner': False}
OTHER = {'id': '76561198000000003', 'name': 'Other', 'lobby_owner': False}


class LongInvasionHostTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LivePvpDeathPipelineTests(methodName='runTest')
        self.fixture.setUp()
        self.history = self.fixture.history
        self.roles = self.fixture.roles
        self.namespace = self.fixture.namespace
        self.clock = time.time()
        self.initial_clock = self.clock
        self.clock_patch = patch.object(self.history.time, 'time', side_effect=lambda: self.clock)
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
        self.append_calls = []
        real_append = self.history.append_pvp_events

        def append(provenance, records, *, subject_ref=None, host_ref=None):
            self.append_calls.append((dict(provenance), list(records), subject_ref, host_ref))
            return real_append(provenance, records, subject_ref=subject_ref, host_ref=host_ref)

        self.history.append_pvp_events = append
        self.roles.begin_invasion()
        self.history.observe('active', [HOST], 'Invasion', namespace=self.namespace)
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        self.owner = {'observed': True, 'is_local': False,
                      'seen_at': self.initial_clock, 'revision': 7}
        self.snapshot([HOST])

    def snapshot(self, peers, *, owner=None, status='active'):
        evidence = self.owner if owner is None else owner
        token = self.roles.update_peers(status, peers, owner_observation=evidence)
        self.history.observe(status, peers, 'Invasion', namespace=self.namespace,
                             owner_observation=evidence, host_since=self.initial_clock - 1)
        host_id = self.history.active_session_host_id('Invasion')
        self.roles.set_invasion_steam_host(host_id, token)
        return host_id

    def card_host(self, peers):
        active_id = self.history.active_session_host_id('Invasion')
        cards = annotate_lobby_owner(self.roles.annotate(peers), mode='Invasion', active=True,
            fight=True, owner_observed=True, owner_seen_at=self.initial_clock,
            session_started_at=self.initial_clock - 1, now=self.clock,
            validated_host_peer_id=active_id)
        return [card['id'] for card in retain_session_host(cards, active_id) if card.get('lobby_host')]

    def test_long_invasion_preserves_host_across_other_players_and_terminal_event(self):
        self.assertEqual(self.history.active_session_host_id('Invasion'), HOST['id'])
        self.assertEqual(self.card_host([HOST]), [HOST['id']])
        # Steam gives no further owner calls. Its validated lobby generation
        # remains the same while other players arrive and leave.
        for seconds, peers in ((121, [HOST, ALLY]), (901, [HOST, ALLY, OTHER]),
                               (1801, [HOST, OTHER]), (10801, [HOST, OTHER])):
            with self.subTest(seconds=seconds):
                self.clock = self.initial_clock + seconds
                self.fixture.now = 100.0 + seconds
                self.assertEqual(self.snapshot(peers), HOST['id'])
                self.assertEqual(self.card_host(peers), [HOST['id']])
        # A death in the middle of the same long invasion must carry the
        # same host witness to the per-player website event.
        joined = {'name': OTHER['name'], 'role': 'cooperator', 'event': 'joined',
                  'mode': 'Invasion', 'relation': 'opponent'}
        self.roles.observe(joined)
        death = {**joined, 'event': 'died'}
        death_id = str(uuid.uuid4())
        reference = (1, 'character-a', None,
                     datetime.fromtimestamp(self.clock).strftime('%Y-%m-%d %H:%M:%S.%f'))
        accepted = self.roles.with_pvp_death_snapshot(death, lambda snapshot:
            self.history.record_pvp_death(self.history.invasion_death_token(), snapshot,
                sighting=death, sighting_reference=reference, event_id=death_id, occurred_at=self.clock))
        self.assertTrue(accepted)
        intermediate = [call for call in self.append_calls if '_directory_character' in call[0]]
        self.assertTrue(intermediate)
        host_state = self.history._known[HOST['id']]
        self.assertEqual(intermediate[-1][3], (host_state['id'], HOST['id']))
        self.assertEqual(intermediate[-1][2], (self.history._known[OTHER['id']]['id'], OTHER['id']))
        self.assertEqual(next(entry['result']['participant_role'] for entry in intermediate[-1][1]
                              if entry['steam_id'] == HOST['id']), 'host')
        with patch('application.character_data_scope.current_character', return_value='character-a'):
            receipt = record_terminal('Invasion', 'victory', self.history, self.roles,
                                      clock=lambda: self.clock)
        self.assertIsNotNone(receipt)
        network = [call for call in self.append_calls if '_directory_character' in call[0]]
        self.assertTrue(network)
        _, records, subject_ref, host_ref = network[-1]
        host_state = self.history._known[HOST['id']]
        self.assertEqual(host_ref, (host_state['id'], HOST['id']))
        self.assertEqual(subject_ref, host_ref)
        events = [entry['result'] for entry in records]
        self.assertTrue(all(event['subject_steam_id'] == HOST['id'] for event in events))
        self.assertEqual(next(event for event in events if event['participant_role'] == 'host')['outcome'], 'defeat')
        self.assertTrue(all(event['reporter_outcome'] == 'victory' for event in events))

    def test_owner_contradiction_never_labels_the_new_peer_from_old_proof(self):
        self.clock += 900
        changed = {'observed': True, 'is_local': False, 'seen_at': self.clock, 'revision': 8}
        peers = [dict(HOST, lobby_owner=False), dict(ALLY, lobby_owner=True)]
        self.assertEqual(self.snapshot(peers, owner=changed), '')
        self.assertTrue(self.history._pvp_encounter['host_evidence'].invalid)
        self.assertEqual(self.card_host(peers), [])

    def test_long_lived_badge_rejects_an_interleaved_other_snapshot(self):
        self.clock += 7200
        self.fixture.now += 7200
        self.assertEqual(self.snapshot([HOST, ALLY]), HOST['id'])
        valid = self.history.active_session_host_id_for_snapshot
        self.assertEqual(valid('Invasion', 7, self.initial_clock), HOST['id'])
        for revision, seen_at in ((8, self.initial_clock), (None, self.initial_clock),
                                  (True, self.initial_clock), (7, self.initial_clock + 1),
                                  (7, None), (7, float('nan'))):
            with self.subTest(revision=revision, seen_at=seen_at):
                self.assertEqual(valid('Invasion', revision, seen_at), '')
                cards = annotate_lobby_owner(self.roles.annotate([HOST, ALLY]),
                    mode='Invasion', active=True, fight=True, owner_observed=True,
                    owner_seen_at=seen_at, session_started_at=self.initial_clock - 1,
                    now=self.clock, validated_host_peer_id=valid('Invasion', revision, seen_at))
                self.assertFalse(any(card.get('lobby_host') for card in cards))
        self.assertEqual(valid('Arena', 7, self.initial_clock), '')

    def test_host_departure_cannot_keep_live_badge(self):
        marker = {'observed': False, 'departed_revision': 7,
                  'departed_at': self.clock + 1}
        self.clock += 1
        self.assertEqual(self.snapshot([ALLY], owner=marker), '')
        self.assertEqual(self.card_host([ALLY]), [])

    def test_helper_restart_cannot_keep_live_badge(self):
        self.assertEqual(self.snapshot([], owner={}, status='starting'), '')
        self.assertEqual(self.card_host([ALLY]), [])

    def test_new_invasion_cannot_use_an_old_ownership_response(self):
        self.clock += 900
        self.history.cancel_pvp_encounter()
        self.roles.end_invasion()
        self.roles.begin_invasion()
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        # Same player and lobby generation are not sufficient: the response
        # must belong to this new search/invasion boundary.
        token = self.roles.update_peers('active', [HOST], owner_observation=self.owner)
        self.history.observe('active', [HOST], 'Invasion', namespace=self.namespace,
                             owner_observation=self.owner, host_since=self.clock)
        host_id = self.history.active_session_host_id('Invasion')
        self.roles.set_invasion_steam_host(host_id, token)
        self.assertEqual(host_id, '')


class LongInvasionAtomicStorageTests(atomic_fixtures.PvpEventAtomicTests):
    def test_long_invasion_terminal_publishes_same_host_to_site(self):
        """Use actual event transactions and export, in an isolated SQLite DB."""
        from application import steam_observation_export as export
        from application.overlay_peer_roles import RoleTracker

        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("ALTER TABLE detection_history ADD COLUMN recorded_at TEXT DEFAULT '2026-12-03 10:00:00'")
            con.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        sequence = [0]

        def record(message, mode, kind, metadata, **kwargs):
            sequence[0] += 1
            ident = sequence[0]
            with closing(sqlite3.connect(self.path)) as con, con:
                con.execute('INSERT INTO detection_history (id,kind,mode,metadata,character_id,message) VALUES (?,?,?,?,?,?)',
                            (ident, kind, mode, json.dumps(metadata).encode(), 'character-a', b'synthetic'))
            return ident

        detection = types.ModuleType('application.detection_history')
        detection.record_detection = record
        detection.update_detection = self.history.update_detection
        detection.mark_pvp_observation = self.history.mark_pvp_observation
        detection.append_pvp_events = self.history.append_pvp_events
        detection.revoke_pvp_events = self.history.revoke_pvp_events
        detection.append_invasion_cooperator_death = self.history.append_invasion_cooperator_death
        detection.revoke_invasion_death_host = self.history.revoke_invasion_death_host
        spec = importlib.util.spec_from_file_location('application._test_long_invasion_atomic_history',
                    Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(history)
        namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        history._directory_metadata = lambda _: dict(self.provenance)
        clock = [time.time()]
        started = clock[0]
        owner = {'observed': True, 'is_local': False, 'seen_at': started, 'revision': 7}
        roles = RoleTracker(clock=lambda: clock[0] - started)
        roles.begin_invasion()
        with patch.object(history.time, 'time', side_effect=lambda: clock[0]), \
             patch('application.character_data_scope.current_character', return_value='character-a'):
            history.observe('active', [HOST], 'Invasion', namespace=namespace)
            history.begin_pvp_encounter('Invasion', namespace=namespace)
            for age, peers in ((0, [HOST]), (121, [HOST, ALLY]), (10801, [HOST, ALLY])):
                clock[0] = started + age
                token = roles.update_peers('active', peers, owner_observation=owner)
                history.observe('active', peers, 'Invasion', namespace=namespace,
                                owner_observation=owner, host_since=started - 1)
                host_id = history.active_session_host_id('Invasion')
                roles.set_invasion_steam_host(host_id, token)
                self.assertEqual(host_id, HOST['id'])
            event_id = record_terminal('Invasion', 'victory', history, roles,
                                       clock=lambda: clock[0])
            self.assertIsNotNone(event_id)
        with closing(sqlite3.connect(self.path)) as con:
            rows, _, _ = export.page(con, decrypt=lambda x: x, include_outcomes=True,
                allow_observation=lambda metadata, character, ident: (
                    character == 'character-a' and all(metadata.get(k) == v for k, v in self.provenance.items())),
                require_consistent_provenance=True)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row['session_host'], 'peer')
            self.assertEqual(row['session_host_peer_id'], HOST['id'])
            event = next(item for item in row['pvp_events'] if item['event_id'] == event_id)
            self.assertEqual(event['subject_role'], 'host')
            self.assertEqual(event['subject_steam_id'], HOST['id'])
            self.assertEqual(event['reporter_outcome'], 'victory')
        # Sealing a multi-peer result must not remove the scoped proof written
        # atomically with the event: managed scores no longer export legacy
        # outcomes, so losing this scope silently hides the host on the site.
        with patch.object(history.time, 'time', side_effect=lambda: clock[0]):
            self.assertTrue(history._record_shared_tracker_result(
                history._pvp_encounter, 'victory',
                datetime.fromtimestamp(clock[0]).strftime('%Y-%m-%d %H:%M:%S'),
                'Invasion', pvp_result_event_id=event_id))
        with closing(sqlite3.connect(self.path)) as con:
            sealed_rows, _, _ = export.page(con, decrypt=lambda x: x, include_outcomes=True,
                allow_observation=lambda metadata, character, ident: (
                    character == 'character-a' and all(metadata.get(k) == v for k, v in self.provenance.items())),
                require_consistent_provenance=True)
        self.assertEqual(len(sealed_rows), 2)
        for row in sealed_rows:
            self.assertEqual(row.get('session_host'), 'peer')
            self.assertEqual(row.get('session_host_peer_id'), HOST['id'])
            self.assertEqual(next(item for item in row['pvp_events']
                                  if item['event_id'] == event_id)['subject_steam_id'], HOST['id'])
        # A genuinely contradictory owner invalidates the old witness and
        # revokes those exact event UUIDs; a later response must not restore
        # a contested historical association through the shared observation.
        clock[0] += 1
        changed_peers = [dict(HOST, lobby_owner=False), dict(ALLY, lobby_owner=True)]
        changed_owner = {'observed': True, 'is_local': False, 'seen_at': clock[0], 'revision': 8}
        with patch.object(history.time, 'time', side_effect=lambda: clock[0]):
            history.observe('active', changed_peers, 'Invasion', namespace=namespace,
                            owner_observation=changed_owner, host_since=started - 1)
            self.assertEqual(history.active_session_host_id('Invasion'), '')
            history.observe('active', changed_peers, 'Invasion', namespace=namespace,
                            owner_observation=changed_owner, host_since=started - 1)
        with closing(sqlite3.connect(self.path)) as con:
            rows, _, _ = export.page(con, decrypt=lambda x: x, include_outcomes=True,
                allow_observation=lambda metadata, character, ident: (
                    character == 'character-a' and all(metadata.get(k) == v for k, v in self.provenance.items())),
                require_consistent_provenance=True)
        for row in rows:
            self.assertNotIn('session_host', row)
            self.assertFalse(any(item['event_id'] == event_id for item in row.get('pvp_events', [])))


class IsolatedLongInvasionStorageTest(unittest.TestCase):
    def test_storage_and_export_in_separate_process(self):
        with tempfile.TemporaryDirectory(prefix='long-invasion-env-') as directory:
            environment = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory,
                               LONG_INVASION_ATOMIC_WORKER='1')
            result = subprocess.run([sys.executable, '-m', 'unittest', 'tests.test_invasion_host_persistence_e2e'],
                cwd=Path(__file__).resolve().parent.parent, env=environment,
                capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    if os.environ.get('LONG_INVASION_ATOMIC_WORKER') == '1':
        return unittest.TestSuite([LongInvasionAtomicStorageTests('test_long_invasion_terminal_publishes_same_host_to_site')])
    return unittest.TestSuite([loader.loadTestsFromTestCase(LongInvasionHostTests),
                               loader.loadTestsFromTestCase(IsolatedLongInvasionStorageTest)])


if __name__ == '__main__':
    unittest.main()
