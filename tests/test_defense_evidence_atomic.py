import json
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
from unittest.mock import patch

from flask import Flask


class DefenseEvidenceAtomicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = tempfile.TemporaryDirectory(prefix='defense-evidence-env-')
        cls.env_patch = patch.dict(os.environ, {'APPDATA': cls.environment.name, 'LOCALAPPDATA': cls.environment.name})
        cls.env_patch.start()
        import __main__
        cls.main_patch = patch.object(__main__, 'app', getattr(__main__, 'app', Flask('defense-evidence-tests')), create=True)
        cls.main_patch.start()
        from application import detection_history
        cls.history = detection_history

    @classmethod
    def tearDownClass(cls):
        cls.main_patch.stop()
        cls.env_patch.stop()
        cls.environment.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='defense-evidence-db-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'history.sqlite'
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
            con.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, kind TEXT, metadata BLOB, character_id TEXT)')
        self.provenance = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.notifications = []
        self.patches = [
            patch.object(self.history, '_connect', side_effect=lambda: sqlite3.connect(self.path)),
            patch.object(self.history, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')),
            patch.object(self.history, 'decrypt_value', side_effect=lambda value: value),
        ]
        import application
        self.sync_patch = patch.object(application, 'steam_observation_sync', SimpleNamespace(notify=self.notifications.append), create=True)
        self.patches.append(self.sync_patch)
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def metadata(self, ident):
        return {'id': ident, **self.provenance, 'country_code': 'FR', 'session_duration_seconds': 42,
                'outcome': 'victory', 'participant_results': [{'event_id': 'existing'}]}

    def insert(self, ident, metadata, *, owner='character-a', archive=None, mode='Defense'):
        blob = json.dumps(metadata).encode('utf-8')
        with closing(sqlite3.connect(self.path)) as con, con:
            if archive is None:
                con.execute('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?)',
                            (ident, 'steam_encounter', mode, blob, owner))
            else:
                con.execute('INSERT INTO history_archive_events VALUES (?, ?, ?, ?, ?)',
                            (archive, ident, 'steam_encounter', blob, owner))

    def read(self, ident, archive=None):
        with closing(sqlite3.connect(self.path)) as con, con:
            if archive is None:
                row = con.execute('SELECT metadata FROM detection_history WHERE id=?', (ident,)).fetchone()
            else:
                row = con.execute('SELECT metadata FROM history_archive_events WHERE original_id=? AND archive_id=?', (ident, archive)).fetchone()
        return json.loads(row[0])

    def result(self, ident, steam_id, role, death_id):
        return {'event_id': ident, 'steam_id': steam_id, 'result': {
            'event_id': death_id, 'role': role, 'outcome': 'defeat' if role == 'invader' else 'victory',
            'basis': 'defense_death_inference_v1', 'occurred_at': '2026-12-03T11:00:00Z'}}

    def test_invasion_death_requires_same_owner_and_revokes_host_only(self):
        host, peer = '76561198000000001', '76561198000000002'
        self.insert(1, self.metadata(host), mode='Invasion')
        self.insert(2, self.metadata(peer), mode='Invasion')
        result = {'event_id': str(uuid.uuid4()), 'role': 'cooperator', 'outcome': 'defeat',
                  'basis': 'invasion_cooperator_death_v1', 'occurred_at': '2026-12-03T11:00:00Z'}
        record = {'event_id': 2, 'steam_id': peer, 'host_id': host, 'host_event_id': 1, 'result': result}
        bad = {**record, 'host_id': '76561198000000003'}
        self.assertIsNone(self.history.append_invasion_cooperator_death(self.provenance, bad))
        self.assertEqual(self.read(2), self.metadata(peer))
        self.assertIsNotNone(self.history.append_invasion_cooperator_death(self.provenance, record))
        self.assertIsNotNone(self.history.append_invasion_cooperator_death(self.provenance, record))
        actual = self.read(2)
        self.assertEqual(actual['invasion_participant_results'], [result])
        self.assertEqual(actual['session_host_peer_id'], host)
        self.assertIsNotNone(self.history.revoke_invasion_death_host(self.provenance, 2, peer))
        actual = self.read(2)
        self.assertNotIn('session_host', actual)
        self.assertEqual(actual['invasion_participant_results'], [result])

    def test_unscoped_host_revocation_is_durable_and_clears_remote_dependencies(self):
        from application import steam_observation_export as export
        peer = '76561198000000002'
        event_id = str(uuid.uuid4())
        event = {'event_id': event_id, 'event_type': 'death',
                 'occurred_at': '2026-12-03T11:00:00Z', 'participant_role': 'host',
                 'outcome': 'victory', 'duration_seconds': 42, 'reporter_role': 'invader',
                 'reporter_outcome': 'defeat', 'reporter_duration_seconds': 50,
                 'subject_role': 'invader', 'subject_steam_id': None,
                 'subject_is_reporter': False, 'reason': None}
        metadata = {**self.metadata(peer), 'name': 'synthetic', '_pvp_managed': True,
                    '_pvp_events_scope': 'pvp_event_v1', 'pvp_events': [event],
                    '_pvp_event_subject_refs': {}, '_local_pvp_events_scope': 'local_pvp_event_v1',
                    'local_pvp_events': [dict(event)],
                    '_local_pvp_event_host_refs': {event_id: {'event_id': 1, 'steam_id': peer}},
                    'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1',
                    'session_host_peer_id': peer, '_session_host_peer_event_id': 1}
        self.insert(1, metadata, mode='Invasion')
        self.insert(1, metadata, mode='Invasion', archive=1)
        with closing(sqlite3.connect(self.path)) as history, sqlite3.connect(':memory:') as state:
            history.execute('ALTER TABLE detection_history ADD COLUMN recorded_at TEXT')
            history.execute('ALTER TABLE detection_history ADD COLUMN message BLOB')
            history.execute('ALTER TABLE history_archive_events ADD COLUMN recorded_at TEXT')
            history.execute('ALTER TABLE history_archive_events ADD COLUMN mode TEXT')
            history.execute("UPDATE detection_history SET recorded_at='2026-12-03 11:00:00'")
            history.commit()
            batches = []
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': True, 'pvp_events_supported': True}
            def sync():
                export.sync_page(history, state, 'synthetic', 0, decrypt=lambda x: x,
                                 include_outcomes=True, send=send, allowed=lambda: True)
            sync()
            self.assertEqual(batches[-1][0]['session_host_peer_id'], peer)
            self.assertIsNotNone(self.history.revoke_invasion_death_host(self.provenance, 1, peer))
            revoked = self.read(1)
            self.assertTrue(revoked['_session_host_revoked'])
            self.assertNotIn('session_host', revoked)
            archived = self.read(1, archive=1)
            self.assertTrue(archived['_session_host_revoked'])
            self.assertNotIn('session_host', archived)
            # A stale Steam refresh cannot discard the durable revocation.
            self.assertTrue(self.history.update_detection(1, 'synthetic', 'Invasion', metadata))
            self.assertTrue(self.read(1)['_session_host_revoked'])
            sync()
            self.assertEqual(batches[-1][0]['session_host_action'], 'clear')
            self.assertEqual(batches[-1][0]['pvp_events'], [])
            self.assertNotIn('session_host', batches[-1][0])
            sync()
            self.assertNotIn('session_host', batches[-1][0])

    def test_unscoped_host_revocation_refuses_ambiguous_archive_atomically(self):
        peer = '76561198000000002'
        metadata = {**self.metadata(peer), 'session_host': 'peer',
                    'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': peer,
                    '_session_host_peer_event_id': 1}
        self.insert(1, metadata, mode='Invasion')
        self.insert(1, {**metadata, '_directory_origin': 'another-origin'}, mode='Invasion', archive=1)
        self.assertIsNone(self.history.revoke_invasion_death_host(self.provenance, 1, peer))
        self.assertEqual(self.read(1), metadata)
        self.assertNotIn('_session_host_revoked', self.read(1, archive=1))

    def test_revocation_marks_old_archive_even_if_active_has_already_lost_host(self):
        peer = '76561198000000002'
        metadata = self.metadata(peer)
        self.insert(1, metadata, mode='Invasion')
        archived = {**metadata, 'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1',
                    'session_host_peer_id': peer, '_session_host_peer_event_id': 1}
        self.insert(1, archived, mode='Invasion', archive=1)
        self.assertIsNotNone(self.history.revoke_invasion_death_host(self.provenance, 1, peer))
        self.assertTrue(self.read(1)['_session_host_revoked'])
        self.assertTrue(self.read(1, archive=1)['_session_host_revoked'])
        self.assertNotIn('session_host', self.read(1, archive=1))

    def test_revocation_keeps_guard_for_unrecognized_scope(self):
        peer = '76561198000000002'
        metadata = {**self.metadata(peer), '_session_host_scope': 'unrelated_scope'}
        self.insert(1, metadata, mode='Invasion')
        archived = {**self.metadata(peer), 'session_host': 'peer',
                    'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': peer,
                    '_session_host_peer_event_id': 1}
        self.insert(1, archived, mode='Invasion', archive=1)
        self.assertIsNone(self.history.revoke_invasion_death_host(self.provenance, 1, peer))
        self.assertEqual(self.read(1), metadata)
        self.assertEqual(self.read(1, archive=1), archived)

    def test_revocation_keeps_guard_for_conflicting_archived_hosts(self):
        peer = '76561198000000002'
        metadata = self.metadata(peer)
        self.insert(1, metadata, mode='Invasion')
        first = {**metadata, 'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1',
                 'session_host_peer_id': peer, '_session_host_peer_event_id': 1}
        second = {**first, 'session_host_peer_id': '76561198000000003', '_session_host_peer_event_id': 2}
        self.insert(1, first, mode='Invasion', archive=1)
        self.insert(1, second, mode='Invasion', archive=2)
        self.assertIsNone(self.history.revoke_invasion_death_host(self.provenance, 1, peer))
        self.assertEqual(self.read(1), metadata)
        self.assertEqual(self.read(1, archive=1), first)
        self.assertEqual(self.read(1, archive=2), second)
    def test_append_atomic_and_idempotent_for_all_participants(self):
        a, b = '76561198000000001', '76561198000000002'
        self.insert(1, self.metadata(a))
        self.insert(2, self.metadata(b))
        death_id = str(uuid.uuid4())
        records = [self.result(1, a, 'invader', death_id), self.result(2, b, 'ally', death_id)]
        bad = [records[0], self.result(2, '76561198000000003', 'ally', death_id)]
        self.assertIsNone(self.history.append_defense_participant_results(self.provenance, bad))
        self.assertEqual(self.read(1), self.metadata(a))
        self.assertEqual(self.read(2), self.metadata(b))
        self.assertIsNotNone(self.history.append_defense_participant_results(self.provenance, records))
        for ident, steam_id, role in [(1, a, 'invader'), (2, b, 'ally')]:
            actual = self.read(ident)
            self.assertEqual(actual['participant_results'][-1], self.result(ident, steam_id, role, death_id)['result'])
            self.assertEqual((actual['outcome'], actual['session_duration_seconds'], actual['country_code']), ('victory', 42, 'FR'))
        self.assertIsNotNone(self.history.append_defense_participant_results(self.provenance, records))
        self.assertEqual(len(self.read(1)['participant_results']), 2)
        self.assertEqual(len(self.read(2)['participant_results']), 2)

    def test_unidentified_invader_can_record_only_allied_victories(self):
        a, b = '76561198000000001', '76561198000000002'
        self.insert(1, self.metadata(a))
        self.insert(2, self.metadata(b))
        death_id = str(uuid.uuid4())
        records = [self.result(1, a, 'ally', death_id), self.result(2, b, 'hunter', death_id)]
        self.assertIsNotNone(self.history.append_defense_participant_results(self.provenance, records))
        self.assertEqual(self.read(1)['participant_results'][-1]['outcome'], 'victory')
        self.assertEqual(self.read(2)['participant_results'][-1]['outcome'], 'victory')

    def test_append_rejects_missing_or_mismatched_character_and_origin(self):
        a, b = '76561198000000001', '76561198000000002'
        self.insert(1, self.metadata(a))
        foreign = dict(self.metadata(b), _directory_origin='other')
        self.insert(2, foreign)
        death_id = str(uuid.uuid4())
        records = [self.result(1, a, 'invader', death_id), self.result(2, b, 'ally', death_id)]
        for provenance in (self.provenance, {'_directory_character': 'character-a'},
                           {'_directory_character': 'other', '_directory_origin': 'origin-a'}):
            self.assertIsNone(self.history.append_defense_participant_results(provenance, records))
            self.assertEqual(self.read(1), self.metadata(a))
            self.assertEqual(self.read(2), foreign)

    def test_revocation_removes_only_live_evidence_from_active_and_archived_copies(self):
        base = dict(self.metadata('76561198000000001'), peer_role='invader', peer_role_basis='session_inference_v1',
                    _peer_role_scope='observed_during_defense_v1', session_host='reporter',
                    session_host_basis='defense_world_v1', _session_host_scope='observed_during_defense_v1')
        self.insert(1, base)
        self.insert(1, base, archive=1)
        manual = dict(base, peer_role_basis='operator_confirmed_v1')
        self.insert(1, manual, archive=2)
        success, _ = self.history.revoke_live_defense_evidence(1, self.provenance, host=True, role=True)
        self.assertTrue(success)
        for archive in (None, 1, 2):
            actual = self.read(1, archive)
            self.assertEqual((actual['outcome'], actual['session_duration_seconds'], actual['country_code'], actual['participant_results']),
                             ('victory', 42, 'FR', [{'event_id': 'existing'}]))
            self.assertNotIn('session_host', actual)
            if archive == 2:
                self.assertEqual((actual['peer_role'], actual['peer_role_basis']), ('invader', 'operator_confirmed_v1'))
            else:
                self.assertNotIn('peer_role', actual)

    def test_revocation_fails_atomically_for_foreign_archived_copy(self):
        base = dict(self.metadata('76561198000000001'), peer_role='invader', peer_role_basis='session_inference_v1',
                    _peer_role_scope='observed_during_defense_v1')
        self.insert(1, base)
        self.insert(1, base, archive=1, owner='other')
        self.assertEqual(self.history.revoke_live_defense_evidence(1, self.provenance, role=True), (False, None))
        self.assertEqual(self.read(1), base)
        self.assertEqual(self.read(1, 1), base)


class IsolatedDefenseEvidenceTest(unittest.TestCase):
    def test_isolated_sqlite_evidence(self):
        with tempfile.TemporaryDirectory(prefix='defense-evidence-process-') as directory:
            environment = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory,
                               DEFENSE_EVIDENCE_ATOMIC_WORKER='1')
            result = subprocess.run(
                [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p',
                 'test_defense_evidence_atomic.py'],
                cwd=Path(__file__).resolve().parent.parent, env=environment,
                capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    # Importing detection_history initializes application paths. Keep those
    # module globals and all environment changes out of the parent test run.
    case = DefenseEvidenceAtomicTest if os.environ.get('DEFENSE_EVIDENCE_ATOMIC_WORKER') == '1' else IsolatedDefenseEvidenceTest
    return loader.loadTestsFromTestCase(case)


if __name__ == '__main__':
    unittest.main()
