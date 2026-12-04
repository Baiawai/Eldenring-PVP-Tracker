"""Atomic PvP enrichment tests, run in a separate isolated process."""
import json
import importlib.util
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import types
from unittest.mock import patch

from flask import Flask
from application.pvp_event_rules import project_event


HOST = '76561198000000001'
ALLY = '76561198000000002'
HUNTER = '76561198000000003'
INVADER = '76561198000000004'


class PvpEventAtomicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = tempfile.TemporaryDirectory(prefix='pvp-event-env-')
        cls.env_patch = patch.dict(os.environ, {'APPDATA': cls.environment.name, 'LOCALAPPDATA': cls.environment.name})
        cls.env_patch.start()
        import __main__
        cls.app_patch = patch.object(__main__, 'app', getattr(__main__, 'app', Flask('pvp-event-atomic')), create=True)
        cls.app_patch.start()
        from application import detection_history
        cls.history = detection_history

    @classmethod
    def tearDownClass(cls):
        cls.app_patch.stop()
        cls.env_patch.stop()
        cls.environment.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='pvp-event-db-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'history.sqlite'
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, mode TEXT, metadata BLOB, character_id TEXT, message BLOB)')
        self.provenance = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.notifications = []
        import application
        patches = [
            patch.object(self.history, '_connect', side_effect=lambda: sqlite3.connect(self.path)),
            patch.object(self.history, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')),
            patch.object(self.history, 'decrypt_value', side_effect=lambda value: value),
            patch.object(application, 'steam_observation_sync', SimpleNamespace(notify=self.notifications.append), create=True),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def insert(self, ident, steam, mode='Defense', **extra):
        metadata = {'id': steam, **self.provenance, 'name': 'Synthetic', 'country_code': 'FR',
                    'session_duration_seconds': 42, 'participant_results': [{'event_id': 'old'}], **extra}
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, ?)',
                        (ident, 'steam_encounter', mode, json.dumps(metadata).encode(), 'character-a', b'old'))
        return metadata

    def read(self, ident):
        with closing(sqlite3.connect(self.path)) as con:
            return json.loads(con.execute('SELECT metadata FROM detection_history WHERE id=?', (ident,)).fetchone()[0])

    def result(self, ident, steam, event):
        return {'event_id': ident, 'steam_id': steam, 'result': event}

    def project(self, event_id, reporter, peers, subject, *, mode='death', subject_id=None, reporter_is_subject=False):
        return project_event(event_id=event_id, event_type=mode, occurred_at=120,
                             reporter={'role': reporter, 'since': 90}, peers=peers,
                             subject_role=subject, subject_steam_id=subject_id,
                             subject_is_reporter=reporter_is_subject)

    def test_pvp_event_adds_missing_host_scope_without_overwriting_existing_scope(self):
        # A legacy/result path can establish the same host before a modern
        # event arrives, but omit its event scope.  A validated host_ref must
        # make the event's proof exportable even for that existing host.
        self.insert(1, HOST, mode='Invasion', session_host='peer',
                    session_host_basis='steam_lobby_v1', session_host_peer_id=HOST,
                    _session_host_peer_event_id=1)
        self.insert(2, ALLY, mode='Invasion', session_host='peer',
                    session_host_basis='steam_lobby_v1', session_host_peer_id=HOST,
                    _session_host_peer_event_id=1,
                    _session_host_scope='observed_during_invasion_death_v1')
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'invader', [
            {'steam_id': HOST, 'role': 'host', 'since': 100},
            {'steam_id': ALLY, 'role': 'ally', 'since': 101}],
            'host', subject_id=HOST)
        records = [self.result(1, HOST, events[HOST]), self.result(2, ALLY, events[ALLY])]
        self.assertIsNotNone(self.history.append_pvp_events(
            self.provenance, records, subject_ref=(1, HOST), host_ref=(1, HOST)))
        self.assertEqual(self.read(1)['_session_host_scope'], 'observed_during_pvp_event_v1')
        self.assertEqual(self.read(2)['_session_host_scope'], 'observed_during_invasion_death_v1')

    def test_pvp_marker_after_unknown_transition_is_authorized_and_never_erases_events(self):
        old = self.insert(1, INVADER, mode='Unknown')
        self.assertIsNone(self.history.mark_pvp_observation(self.provenance, 1, INVADER))
        self.assertTrue(self.history.update_detection(1, 'Synthetic', 'Defense', old))
        self.assertIsNone(self.history.mark_pvp_observation(
            {'_directory_character': 'character-a', '_directory_origin': 'foreign'}, 1, INVADER))
        self.assertIsNone(self.history.mark_pvp_observation({'_local_character': 'character-a'}, 1, INVADER))
        self.assertIsNone(self.history.mark_pvp_observation(self.provenance, 1, ALLY))
        marked = self.history.mark_pvp_observation(self.provenance, 1, INVADER)
        self.assertEqual(marked['pvp_events'], [])
        self.assertEqual(marked['_pvp_events_scope'], 'pvp_event_v1')
        self.assertTrue(self.history.update_detection(1, 'Refresh', 'Defense', old))
        self.assertEqual(self.read(1)['pvp_events'], [])
        event_id = str(uuid.uuid4())
        event = self.project(event_id, 'host', [{'steam_id': INVADER, 'role': 'invader', 'since': 100}],
                             'invader', subject_id=INVADER)[INVADER]
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance,
            [self.result(1, INVADER, event)], subject_ref=(1, INVADER)))
        self.assertEqual(self.history.mark_pvp_observation(self.provenance, 1, INVADER)['pvp_events'], [event])

    def test_unknown_promotion_and_empty_marker_commit_before_notification(self):
        self.insert(1, INVADER, mode='Unknown')
        seen = []
        def notified(ident):
            with closing(sqlite3.connect(self.path)) as con:
                row = con.execute('SELECT mode,metadata FROM detection_history WHERE id=?', (ident,)).fetchone()
            seen.append((row[0], json.loads(row[1])))
        import application
        with patch.object(application.steam_observation_sync, 'notify', side_effect=notified):
            result = self.history.mark_pvp_observation(self.provenance, 1, INVADER, promote_mode='Defense')
        self.assertEqual(result['pvp_events'], [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], 'Defense')
        self.assertEqual(seen[0][1]['_pvp_events_scope'], 'pvp_event_v1')
        self.assertEqual(seen[0][1]['pvp_events'], [])
        self.assertIsNone(self.history.mark_pvp_observation(self.provenance, 1, INVADER, promote_mode='Invasion'))

    def test_invasion_death_is_atomic_idempotent_and_preserves_metadata(self):
        self.insert(1, HOST, mode='Invasion')
        ally = self.insert(2, ALLY, mode='Invasion')
        hunter = self.insert(3, HUNTER, mode='Invasion')
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'invader', [
            {'steam_id': HOST, 'role': 'host', 'since': 100},
            {'steam_id': ALLY, 'role': 'ally', 'since': 101},
            {'steam_id': HUNTER, 'role': 'hunter', 'since': 102}], 'ally', subject_id=ALLY)
        records = [self.result(1, HOST, events[HOST]), self.result(2, ALLY, events[ALLY]),
                   self.result(3, HUNTER, events[HUNTER])]
        result = self.history.append_pvp_events(self.provenance, records, subject_ref=(2, ALLY), host_ref=(1, HOST))
        self.assertIsNotNone(result)
        for ident, steam, original in ((2, ALLY, ally), (3, HUNTER, hunter)):
            actual = self.read(ident)
            self.assertEqual(actual['pvp_events'], [events[steam]])
            self.assertEqual(actual['_pvp_event_subject_refs'][event_id], 2)
            self.assertEqual(actual['session_host_peer_id'], HOST)
            for key, value in original.items():
                self.assertEqual(actual[key], value)
        self.assertEqual(sorted(self.notifications), [1, 2, 3])
        self.notifications.clear()
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, records, subject_ref=(2, ALLY), host_ref=(1, HOST)))
        self.assertEqual(self.notifications, [])

    def test_late_identity_enriches_existing_uuid_and_releases_host_result(self):
        self.insert(1, ALLY)
        self.insert(2, INVADER)
        event_id = str(uuid.uuid4())
        ally = {'steam_id': ALLY, 'role': 'ally', 'since': 100}
        invader = {'steam_id': INVADER, 'role': 'invader', 'since': 101}
        first = self.project(event_id, 'host', [ally], 'invader')
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, [self.result(1, ALLY, first[ALLY])]))
        self.assertIsNone(self.read(1)['pvp_events'][0]['reporter_outcome'])
        enriched = self.project(event_id, 'host', [ally, invader], 'invader', subject_id=INVADER)
        records = [self.result(1, ALLY, enriched[ALLY]), self.result(2, INVADER, enriched[INVADER])]
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, records, subject_ref=(2, INVADER)))
        self.assertEqual(self.read(1)['pvp_events'], [enriched[ALLY]])
        self.assertEqual(self.read(2)['pvp_events'], [enriched[INVADER]])
        self.assertEqual(self.read(1)['_pvp_event_subject_refs'][event_id], 2)
        self.assertEqual(self.read(1)['pvp_events'][0]['reporter_outcome'], 'victory')

    def test_unknown_transport_enriches_to_identified_victim_without_duplicate(self):
        self.insert(1, INVADER)
        event_id = str(uuid.uuid4())
        unknown = self.project(event_id, 'host', [{'steam_id': INVADER, 'role': 'unknown', 'since': 100}],
                               'invader')[INVADER]
        self.assertIsNone(unknown['outcome'])
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, [self.result(1, INVADER, unknown)]))
        known = self.project(event_id, 'host', [{'steam_id': INVADER, 'role': 'invader', 'since': 100}],
                             'invader', subject_id=INVADER)[INVADER]
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, [self.result(1, INVADER, known)],
                                                             subject_ref=(1, INVADER)))
        self.assertEqual(self.read(1)['pvp_events'], [known])
        self.assertEqual((known['participant_role'], known['outcome'], known['reporter_outcome']),
                         ('invader', 'defeat', 'victory'))

    def test_any_wrong_identity_origin_or_subject_aborts_all_writes(self):
        original_a = self.insert(1, ALLY)
        original_b = self.insert(2, INVADER, _directory_origin='other')
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'host', [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                                                  {'steam_id': INVADER, 'role': 'invader', 'since': 101}],
                              'invader', subject_id=INVADER)
        records = [self.result(1, ALLY, events[ALLY]), self.result(2, INVADER, events[INVADER])]
        self.assertIsNone(self.history.append_pvp_events(self.provenance, records, subject_ref=(2, INVADER)))
        self.assertIsNone(self.history.append_pvp_events(self.provenance, records, subject_ref=(1, INVADER)))
        self.assertIsNone(self.history.append_pvp_events(self.provenance, records))
        self.assertEqual(self.read(1), original_a)
        self.assertEqual(self.read(2), original_b)
        self.assertEqual(self.notifications, [])

    def test_contradictory_replay_does_not_change_previous_events(self):
        self.insert(1, ALLY)
        self.insert(2, INVADER)
        event_id = str(uuid.uuid4())
        peers = [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                 {'steam_id': INVADER, 'role': 'invader', 'since': 101}]
        events = self.project(event_id, 'host', peers, 'invader', subject_id=INVADER)
        records = [self.result(1, ALLY, events[ALLY]), self.result(2, INVADER, events[INVADER])]
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, records, subject_ref=(2, INVADER)))
        original = self.read(1)
        changed = dict(events[ALLY], outcome='defeat')
        self.assertIsNone(self.history.append_pvp_events(self.provenance, [self.result(1, ALLY, changed)], subject_ref=(2, INVADER)))
        self.assertIsNone(self.history.append_pvp_events(self.provenance, [self.result(1, ALLY, dict(events[ALLY], subject_steam_id=None))]))
        self.assertEqual(self.read(1), original)

    def test_new_events_cannot_forge_scores_or_a_different_host(self):
        original = self.insert(1, ALLY)
        self.insert(2, INVADER)
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'host', [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                                                  {'steam_id': INVADER, 'role': 'invader', 'since': 101}],
                              'invader', subject_id=INVADER)
        forged = dict(events[ALLY], outcome='defeat')
        self.assertIsNone(self.history.append_pvp_events(self.provenance, [self.result(1, ALLY, forged)],
                                                         subject_ref=(2, INVADER)))
        forged_reporter = dict(events[ALLY], reporter_outcome='defeat')
        self.assertIsNone(self.history.append_pvp_events(self.provenance, [self.result(1, ALLY, forged_reporter)],
                                                         subject_ref=(2, INVADER)))
        self.assertEqual(self.read(1), original)

        self.insert(3, HOST, mode='Invasion')
        invasion_ally = self.insert(4, ALLY, mode='Invasion')
        events = self.project(str(uuid.uuid4()), 'invader', [
            {'steam_id': HOST, 'role': 'host', 'since': 100},
            {'steam_id': ALLY, 'role': 'ally', 'since': 101}], 'ally', subject_id=ALLY)
        self.assertIsNone(self.history.append_pvp_events(self.provenance,
            [self.result(3, HOST, events[HOST]), self.result(4, ALLY, events[ALLY])],
            subject_ref=(4, ALLY), host_ref=(4, ALLY)))
        self.assertEqual(self.read(4), invasion_ally)

    def test_stale_steam_refresh_cannot_erase_or_resurrect_pvp_events(self):
        old = self.insert(1, ALLY)
        self.insert(2, INVADER)
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'host', [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                                                  {'steam_id': INVADER, 'role': 'invader', 'since': 101}],
                              'invader', subject_id=INVADER)
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance,
            [self.result(1, ALLY, events[ALLY])], subject_ref=(2, INVADER)))
        self.assertTrue(self.history.update_detection(1, 'Synthetic changed', 'Defense', {**old, 'name': 'New Steam name'}))
        actual = self.read(1)
        self.assertEqual(actual['name'], 'New Steam name')
        self.assertEqual(actual['pvp_events'], [events[ALLY]])
        self.assertEqual(actual['_pvp_event_subject_refs'][event_id], 2)
        fresh = self.insert(3, HUNTER)
        fresh['pvp_events'] = [events[ALLY]]
        fresh['_pvp_events_scope'] = 'pvp_event_v1'
        self.assertTrue(self.history.update_detection(3, 'Synthetic changed', 'Defense', fresh))
        self.assertNotIn('pvp_events', self.read(3))

    def test_local_only_events_never_upgrade_frozen_network_consent(self):
        self.insert(1, ALLY, _directory_character=False, _directory_origin=False)
        self.insert(2, INVADER, _directory_character=False, _directory_origin=False)
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'host', [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                                                  {'steam_id': INVADER, 'role': 'invader', 'since': 101}],
                              'invader', subject_id=INVADER)
        records = [self.result(1, ALLY, events[ALLY]), self.result(2, INVADER, events[INVADER])]
        self.assertIsNotNone(self.history.append_pvp_events({'_local_character': 'character-a'}, records,
                                                             subject_ref=(2, INVADER)))
        actual = self.read(1)
        self.assertEqual(actual['local_pvp_events'], [events[ALLY]])
        self.assertEqual(actual['_local_pvp_event_subject_refs'][event_id], 2)
        self.assertNotIn('pvp_events', actual)
        self.assertEqual(self.notifications, [])
        # A later network-consent change cannot rewrite the original frozen
        # decision or turn the local-only result into a network event.
        stale = {**actual, **self.provenance, 'name': 'Changed'}
        self.assertTrue(self.history.update_detection(1, 'Synthetic changed', 'Defense', stale))
        actual = self.read(1)
        self.assertIs(actual['_directory_character'], False)
        self.assertIs(actual['_directory_origin'], False)
        self.assertEqual(actual['local_pvp_events'], [events[ALLY]])
        self.assertNotIn('pvp_events', actual)
        self.assertIsNone(self.history.append_pvp_events({'_local_character': 'other'}, records,
                                                          subject_ref=(2, INVADER)))

    def test_local_and_network_results_coexist_without_exposing_local_host_refs(self):
        self.insert(1, HOST, mode='Invasion')
        self.insert(2, ALLY, mode='Invasion')
        event_id = str(uuid.uuid4())
        events = self.project(event_id, 'invader', [{'steam_id': HOST, 'role': 'host', 'since': 100},
                                                     {'steam_id': ALLY, 'role': 'ally', 'since': 101}],
                              'ally', subject_id=ALLY)
        records = [self.result(1, HOST, events[HOST]), self.result(2, ALLY, events[ALLY])]
        self.assertIsNotNone(self.history.append_pvp_events({'_local_character': 'character-a'}, records,
                                                             subject_ref=(2, ALLY), host_ref=(1, HOST)))
        local = self.read(2)
        self.assertNotIn('session_host', local)
        self.assertEqual(local['_local_pvp_event_host_refs'][event_id], {'event_id': 1, 'steam_id': HOST})
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, records,
                                                             subject_ref=(2, ALLY), host_ref=(1, HOST)))
        both = self.read(2)
        self.assertEqual(both['local_pvp_events'], [events[ALLY]])
        self.assertEqual(both['pvp_events'], [events[ALLY]])
        self.assertEqual(both['_local_pvp_event_host_refs'], local['_local_pvp_event_host_refs'])
        self.assertEqual(both['session_host_peer_id'], HOST)
        self.assertEqual(both['_session_host_scope'], 'observed_during_pvp_event_v1')
        self.assertIsNotNone(self.history.revoke_invasion_death_host(self.provenance, 2, ALLY))
        revoked = self.read(2)
        self.assertNotIn('session_host', revoked)
        self.assertEqual(revoked['local_pvp_events'], [events[ALLY]])
        self.assertEqual(revoked['pvp_events'], [events[ALLY]])

    def test_targeted_revocation_preserves_other_events_and_local_scope(self):
        self.insert(1, ALLY)
        self.insert(2, INVADER)
        peers = [{'steam_id': ALLY, 'role': 'ally', 'since': 100},
                 {'steam_id': INVADER, 'role': 'invader', 'since': 101}]
        first_id, second_id = str(uuid.uuid4()), str(uuid.uuid4())
        first = self.project(first_id, 'host', peers, 'invader', subject_id=INVADER)[ALLY]
        second = self.project(second_id, 'host', peers, 'invader', subject_id=INVADER)[ALLY]
        for event in (first, second):
            record = [self.result(1, ALLY, event)]
            self.assertIsNotNone(self.history.append_pvp_events({'_local_character': 'character-a'}, record,
                                                                 subject_ref=(2, INVADER)))
            self.assertIsNotNone(self.history.append_pvp_events(self.provenance, record, subject_ref=(2, INVADER)))
        self.notifications.clear()
        revoke = [{'event_id': 1, 'steam_id': ALLY, 'pvp_event_id': first_id}]
        self.assertIsNotNone(self.history.revoke_pvp_events(self.provenance, revoke))
        actual = self.read(1)
        self.assertEqual(actual['pvp_events'], [second])
        self.assertEqual(actual['local_pvp_events'], [first, second])
        self.assertEqual(actual['_pvp_event_subject_refs'], {second_id: 2})
        self.assertEqual(self.notifications, [1])
        self.notifications.clear()
        self.assertIsNotNone(self.history.revoke_pvp_events(self.provenance, revoke))
        self.assertEqual(self.notifications, [])
        self.assertIsNone(self.history.revoke_pvp_events({'_local_character': 'other'}, revoke))
        self.assertIsNotNone(self.history.revoke_pvp_events({'_local_character': 'character-a'}, revoke))
        actual = self.read(1)
        self.assertEqual(actual['pvp_events'], [second])
        self.assertEqual(actual['local_pvp_events'], [second])
        self.assertEqual(self.notifications, [])
        self.assertIsNotNone(self.history.revoke_pvp_events(self.provenance,
            [{'event_id': 1, 'steam_id': ALLY, 'pvp_event_id': second_id}]))
        self.assertEqual(self.read(1)['pvp_events'], [])
        self.assertEqual(self.read(1)['_pvp_events_scope'], 'pvp_event_v1')

    def test_confirmed_connection_error_enriches_one_neutral_return(self):
        self.insert(1, INVADER)
        event_id = str(uuid.uuid4())
        result = self.project(event_id, 'host', [{'steam_id': INVADER, 'role': 'invader', 'since': 100}],
                              'invader', mode='return', subject_id=INVADER)[INVADER]
        record = [self.result(1, INVADER, result)]
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance, record, subject_ref=(1, INVADER)))
        updated = dict(result, reason='connection_error')
        self.assertIsNotNone(self.history.append_pvp_events(self.provenance,
            [self.result(1, INVADER, updated)], subject_ref=(1, INVADER)))
        self.assertEqual(self.read(1)['pvp_events'], [updated])
        self.assertIsNone(self.history.append_pvp_events(self.provenance, record, subject_ref=(1, INVADER)))
        self.assertIsNone(self.history.append_pvp_events(self.provenance,
            [self.result(1, INVADER, dict(result, reason='game_closed'))], subject_ref=(1, INVADER)))
        self.assertEqual(self.read(1)['pvp_events'], [updated])

    def test_live_death_correlation_uses_real_atomic_sqlite_storage(self):
        """One unknown Steam peer later becomes the same death, not two."""
        from datetime import datetime
        import time
        from application.overlay_peer_roles import RoleTracker

        sequence = [0]
        def record(message, mode, kind, metadata, **kwargs):
            sequence[0] += 1
            ident = sequence[0]
            with closing(sqlite3.connect(self.path)) as con, con:
                con.execute('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, ?)',
                            (ident, kind, mode, json.dumps(metadata).encode(), 'character-a', b'synthetic'))
            return ident

        detection = types.ModuleType('application.detection_history')
        detection.record_detection = record
        detection.update_detection = self.history.update_detection
        detection.append_pvp_events = self.history.append_pvp_events
        spec = importlib.util.spec_from_file_location('application._test_atomic_live_history',
                    Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(history)
        namespace = SimpleNamespace(origin='http://127.0.0.1:8000')
        history._directory_metadata = lambda _: dict(self.provenance)
        now = [100.0]
        roles = RoleTracker(clock=lambda: now[0])
        invader = {'id': INVADER, 'name': 'Different Steam Name'}
        sighting = {'name': 'Different Game Name', 'role': 'invader', 'event': 'died',
                    'mode': 'Defense', 'relation': 'opponent'}
        roles.update_peers('active', [invader])
        history.observe('active', [invader], 'Defense', namespace=namespace)
        history.begin_pvp_encounter('Defense', namespace=namespace)
        local_id = history._known[INVADER]['id']
        event_id, occurred_at = str(uuid.uuid4()), time.time()
        receipt = (1, 'character-a', None, datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'))
        evidence = {}
        def freeze(snapshot):
            evidence.update(snapshot)
            return history.record_pvp_death(history.defense_death_token(), snapshot, sighting=sighting,
                        sighting_reference=receipt, event_id=event_id, occurred_at=occurred_at)
        self.assertTrue(roles.with_pvp_death_snapshot(sighting, freeze))
        initial = self.read(local_id)
        self.assertEqual(initial['pvp_events'][0]['event_id'], event_id)
        self.assertIsNone(initial['pvp_events'][0]['reporter_outcome'])
        self.assertTrue(roles.stage_unidentified_death(sighting, event_id, expected_peers=evidence['peers']))
        roles.observe(sighting)
        history.finish_pvp_encounter('victory', datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                                     'Defense', pvp_result_event_id=event_id)
        stored = self.read(local_id)
        self.assertTrue(stored['_pvp_managed'])
        self.assertEqual(stored['_pvp_outcome_event_id'], event_id)
        self.assertIsNone(stored['pvp_events'][0]['reporter_outcome'])
        for _ in range(20):
            now[0] += 1
            roles.update_peers('active', [])
            history.observe('active', [], 'Defense', namespace=namespace)
        matches = roles.take_death_correlations()
        self.assertEqual(len(matches), 1)
        self.assertTrue(history.resolve_pvp_death_correlation(matches[0]))
        actual = self.read(local_id)
        for field in ('local_pvp_events', 'pvp_events'):
            self.assertEqual(len(actual[field]), 1)
            self.assertEqual(actual[field][0]['event_id'], event_id)
            self.assertEqual(actual[field][0]['subject_steam_id'], INVADER)
            self.assertEqual(actual[field][0]['outcome'], 'defeat')
            self.assertEqual(actual[field][0]['reporter_outcome'], 'victory')


class IsolatedPvpEventAtomicTest(unittest.TestCase):
    def test_isolated_sqlite_events(self):
        with tempfile.TemporaryDirectory(prefix='pvp-event-process-') as directory:
            environment = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PVP_EVENT_ATOMIC_WORKER='1')
            result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p',
                                     'test_pvp_event_atomic.py'], cwd=Path(__file__).resolve().parent.parent,
                                    env=environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    case = PvpEventAtomicTests if os.environ.get('PVP_EVENT_ATOMIC_WORKER') == '1' else IsolatedPvpEventAtomicTest
    return loader.loadTestsFromTestCase(case)


if __name__ == '__main__':
    unittest.main()
