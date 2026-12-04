"""Historical Steam imports are isolated, consent-bound and idempotent."""
import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import steam_observation_export
from application.leaderboard_namespaces import LeaderboardNamespace


class SteamObservationHistoryImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.allowed = str(uuid.uuid4())
        self.refused = str(uuid.uuid4())
        self.context = ('http://127.0.0.1:8000', 'test-installation', self.allowed, {self.allowed})
        self.origin = hashlib.sha256((self.context[0] + '\0' + self.context[1]).encode()).hexdigest()
        self.floor = self.root / 'local-test-steam-min-id.txt'
        self.marker = self.root / 'local-test-steam-history-opt-in.json'
        self.floor.write_text('5', encoding='ascii')

        # Load the worker without importing the live application's databases or
        # Windows encryption module. No server or monitoring thread is started.
        self.init = types.ModuleType('application.init')
        self.secur = types.ModuleType('application.secur')
        self.secur.decrypt_value = lambda value: value
        path = Path(__file__).resolve().parents[1] / 'application' / 'steam_observation_sync.py'
        spec = importlib.util.spec_from_file_location('application._steam_history_import_test', path)
        self.worker = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.init': self.init, 'application.secur': self.secur}):
            spec.loader.exec_module(self.worker)
        self.worker.init = self.init

    def marker_data(self):
        return {'version': 1, 'origin': self.origin, 'through_event_id': 5}

    def test_pending_revocation_guard_does_not_import_live_history(self):
        metadata = {'id': 'example'}
        with patch.dict(sys.modules, {'application.steam_history': None}):
            self.assertEqual(self.worker._pending_defense_revocation(metadata, 'owner', 3), (False, False))
        with patch.dict(sys.modules, {'application.steam_history': types.ModuleType('partial')}):
            self.assertEqual(self.worker._pending_defense_revocation(metadata, 'owner', 3), (True, True))
        history = types.SimpleNamespace(pending_defense_revocation=lambda item, owner, event: (True, False))
        with patch.dict(sys.modules, {'application.steam_history': history}):
            self.assertEqual(self.worker._pending_defense_revocation(metadata, 'owner', 3), (True, False))

    def write_marker(self, value):
        self.marker.write_text(json.dumps(value), encoding='utf-8')

    def policy(self, enabled=True):
        with patch.object(self.worker.local_test, 'enabled', return_value=enabled), \
             patch.object(self.worker, 'data_dir', return_value=self.root):
            return self.worker._history_policy(self.context)

    def test_opt_in_is_scoped_to_exact_origin_and_original_boundary(self):
        self.assertEqual(self.policy(), (5, None))
        self.write_marker(self.marker_data())
        self.assertEqual(self.policy(), (0, 5))
        # Consent can explicitly include encounters recorded since the copy
        # was created, but only up to the separately frozen authorization ID.
        self.write_marker({'version': 1, 'origin': self.origin, 'through_event_id': 9})
        self.assertEqual(self.policy(), (0, 9))
        for invalid in (
            {'version': 2, 'origin': self.origin, 'through_event_id': 5},
            {'version': 1, 'origin': 'a' * 64, 'through_event_id': 5},
            {'version': 1, 'origin': self.origin, 'through_event_id': 4},
            {'version': 1, 'origin': self.origin, 'through_event_id': True},
            {'version': 1, 'origin': self.origin, 'through_event_id': 9223372036854775808},
            {'version': True, 'origin': self.origin, 'through_event_id': 5},
            {'version': 1, 'origin': self.origin},
        ):
            with self.subTest(marker=invalid):
                self.write_marker(invalid)
                self.assertEqual(self.policy(), (5, None))
        self.marker.write_text('{', encoding='utf-8')
        self.assertEqual(self.policy(), (5, None))
        self.write_marker(self.marker_data())
        self.floor.write_text('invalid', encoding='ascii')
        self.assertEqual(self.policy(), (None, None))
        self.floor.unlink()
        self.assertEqual(self.policy(), (None, None))

    def test_historical_marker_is_ignored_outside_isolated_test(self):
        self.write_marker(self.marker_data())
        self.assertEqual(self.policy(enabled=False), (0, None))

    def test_production_and_store_do_not_start_observation_worker(self):
        online = types.SimpleNamespace(_base_url=lambda: 'https://eldenringpvp.com')
        with patch.dict(sys.modules, {'application.online_leaderboard': online}), \
             patch('application.online_leaderboard', online, create=True):
            with patch.object(self.worker, 'FROZEN', False):
                self.assertFalse(self.worker.start())
            online._base_url = lambda: 'http://127.0.0.1:8000'
            with patch.object(self.worker, 'FROZEN', True):
                self.assertFalse(self.worker.start())

    def test_old_observation_needs_explicitly_consented_reliable_owner(self):
        allow = self.worker._allow_observation
        params = {'historical_through': 5, 'legacy': self.allowed, 'permitted': {self.allowed}}
        self.assertTrue(allow({'_directory_character': False}, self.allowed, 1, **params))
        self.assertTrue(allow({}, self.allowed, 2, **params))
        self.assertTrue(allow({'_directory_character': self.allowed}, self.allowed, 3, **params))
        self.assertFalse(allow({'_directory_character': False}, self.refused, 1, **params))
        self.assertFalse(allow({'_directory_character': False}, None, 1, **params))
        self.assertFalse(allow({'_directory_character': None}, self.allowed, 1, **params))
        self.assertFalse(allow({'_directory_character': self.refused}, self.allowed, 1, **params))
        self.assertFalse(allow({'_directory_character': False}, self.allowed, 1,
                               historical_through=5, legacy=self.allowed, permitted=set()))

    def test_new_observations_keep_original_capture_time_consent_rule(self):
        allow = self.worker._allow_observation
        params = {'historical_through': 5, 'legacy': self.allowed, 'permitted': {self.allowed}}
        self.assertFalse(allow({'_directory_character': False}, self.allowed, 6, **params))
        self.assertTrue(allow({'_directory_character': self.allowed}, self.allowed, 7, **params))
        self.assertFalse(allow({'_directory_character': self.refused}, self.allowed, 8, **params))

    def test_nonhistorical_export_requires_matching_persisted_owner(self):
        allow = self.worker._allow_observation
        permitted = {self.allowed, self.refused}
        args = {'historical_through': None, 'legacy': self.allowed, 'permitted': permitted}
        self.assertTrue(allow({'_directory_character': self.allowed}, self.allowed, 9, **args))
        self.assertFalse(allow({'_directory_character': self.allowed}, self.refused, 9, **args))
        self.assertFalse(allow({'_directory_character': self.allowed}, None, 9, **args))
        self.assertFalse(allow({'_directory_character': False}, self.allowed, 9, **args))
        # A legacy row without a marker requires the actual, resolved owner.
        self.assertTrue(allow({}, self.allowed, 2, **args))
        self.assertFalse(allow({}, self.refused, 2, **args))
        self.assertFalse(allow({}, None, 2, **args))
        self.assertFalse(allow({}, self.allowed, 2, historical_through=None,
                               legacy=self.allowed, permitted=set()))

    def test_local_origin_requires_capture_time_character_and_installation(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        installation, other_installation = str(uuid.uuid4()), str(uuid.uuid4())
        key = self.worker._origin_key(namespace.origin, installation)
        args = {'historical_through': None, 'legacy': self.allowed, 'permitted': {self.allowed},
                'namespace': namespace, 'installation': installation}
        metadata = {'_directory_character': self.allowed, '_directory_origin': key}
        self.assertTrue(self.worker._allow_observation(metadata, self.allowed, 9, **args))
        self.assertFalse(self.worker._allow_observation(metadata, self.allowed, 9, **{**args, 'installation': other_installation}))
        self.assertFalse(self.worker._allow_observation(metadata, self.refused, 9, **args))
        self.assertFalse(self.worker._allow_observation({'_directory_character': self.allowed}, self.allowed, 9, **args))
        self.assertFalse(self.worker._allow_observation({'_directory_origin': key}, self.allowed, 9, **args))
        self.assertFalse(self.worker._allow_observation(metadata, self.allowed, 9, **{**args, 'permitted': set()}))
        self.assertFalse(self.worker._allow_observation(metadata, self.allowed, 9, **{**args, 'installation': 'not-an-id'}))
        other = LeaderboardNamespace.development('http://localhost:8000')
        self.assertFalse(self.worker._allow_observation(metadata, self.allowed, 9, **{**args, 'namespace': other}))

    def test_local_historical_opt_in_never_moves_a_foreign_marked_observation(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        installation, other_installation = str(uuid.uuid4()), str(uuid.uuid4())
        args = {'historical_through': 5, 'legacy': self.allowed, 'permitted': {self.allowed},
                'namespace': namespace, 'installation': installation}
        unmarked = {'_directory_character': self.allowed}
        self.assertTrue(self.worker._allow_observation(unmarked, self.allowed, 5, **args))
        self.assertFalse(self.worker._allow_observation(unmarked, self.allowed, 6, **args))
        foreign = dict(unmarked, _directory_origin=self.worker._origin_key(namespace.origin, other_installation))
        self.assertFalse(self.worker._allow_observation(foreign, self.allowed, 5, **args))
        self.assertFalse(self.worker._allow_observation({'_directory_character': self.refused}, self.allowed, 5, **args))

    def test_local_export_rejects_conflicting_provenance_across_archive_copies(self):
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        installation, other = str(uuid.uuid4()), str(uuid.uuid4())
        current = self.worker._origin_key(ns.origin, installation)
        foreign = self.worker._origin_key(ns.origin, other)
        history, state = sqlite3.connect(':memory:'), sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        history.execute('CREATE TABLE history_archive_events(archive_id INTEGER, original_id INTEGER, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        def encoded(marker, name='Fixture'):
            value = {'id': '76561197960265729', 'name': name, '_directory_character': self.allowed}
            if marker is not None:
                value['_directory_origin'] = marker
            return json.dumps(value).encode('utf-8')
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(current), self.allowed))
        history.execute("INSERT INTO history_archive_events VALUES(1,1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(foreign), self.allowed))
        history.execute("INSERT INTO history_archive_events VALUES(1,2,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(current), self.allowed))
        history.execute("INSERT INTO history_archive_events VALUES(2,2,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(current, 'Renamed'), self.allowed))
        history.execute("INSERT INTO detection_history VALUES(3,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(None), self.allowed))
        history.execute("INSERT INTO history_archive_events VALUES(1,3,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (encoded(None), self.allowed))
        sent = []
        def send(items):
            sent.extend(item['event_id'] for item in items)
            return {'accepted': [item['event_id'] for item in items]}
        steam_observation_export.sync_page(history, state, current, 0, decrypt=lambda value: value,
            send=send, allowed=lambda: True, require_consistent_provenance=True,
            allow_observation=lambda metadata, owner, event: self.worker._allow_observation(
                metadata, owner, event, historical_through=3, legacy=self.allowed,
                permitted={self.allowed}, namespace=ns, installation=installation))
        self.assertEqual(sent, [2, 3])

    def test_nonhistorical_export_rejects_conflicting_archives(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        history.execute('CREATE TABLE history_archive_events(archive_id INTEGER, original_id INTEGER, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': self.allowed}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (metadata, self.allowed))
        history.execute("INSERT INTO history_archive_events VALUES(1,1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (metadata, self.refused))
        results = []
        steam_observation_export.sync_page(history, state, 'origin', 0, decrypt=lambda value: value,
            send=lambda items: results.extend(items), allowed=lambda: True,
            allow_observation=lambda metadata, owner, event_id: self.worker._allow_observation(
                metadata, owner, event_id, historical_through=None, legacy=self.allowed,
                permitted={self.allowed, self.refused}))
        self.assertEqual(results, [])

    def test_database_without_owner_column_fails_closed_without_sending(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': self.allowed}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
        with self.assertRaises(sqlite3.OperationalError):
            steam_observation_export.sync_page(history, state, 'origin', 0, decrypt=lambda value: value,
                send=lambda items: self.fail('An old schema must not send without an owner'), allowed=lambda: True,
                allow_observation=lambda metadata, owner, event_id: True)
        self.assertIsNone(state.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_ack'").fetchone())

    def test_worker_checks_persisted_owner_before_sending_nonhistorical_observations(self):
        self.init.database_capture = str(self.root / 'history.db')
        with closing(sqlite3.connect(self.init.database_capture)) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
            def add(ident, owner, provenance):
                metadata = {'id': '76561197960265729', 'name': 'Fixture'}
                if provenance != 'missing':
                    metadata['_directory_character'] = provenance
                db.execute("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)",
                           (ident, json.dumps(metadata).encode(), owner))
            add(1, self.allowed, self.allowed)
            add(2, self.refused, self.allowed)
            add(3, self.allowed, 'missing')
            add(4, None, 'missing')
            add(5, self.refused, 'missing')
            add(6, self.allowed, False)
            add(7, self.refused, self.refused)
        context = (self.context[0], self.context[1], self.allowed, {self.allowed, self.refused})
        sent = []
        online = types.ModuleType('application.online_leaderboard')
        online._LOCK = threading.RLock()
        online._CHARACTER_SELECTION_LOCK = threading.Lock()
        online._stored_token = lambda root: 'fixture-token'
        def call(method, route, payload, token, root=None):
            self.assertEqual((method, route, root), ('POST', 'remote:observations', context[0]))
            sent.extend(item['event_id'] for item in payload['observations'])
            return {'accepted': [item['event_id'] for item in payload['observations']]}
        online._call = call
        class StopAfterOneCycle:
            def wait(self, delay):
                raise StopIteration
            def clear(self):
                pass
        with patch.dict(sys.modules, {'application.online_leaderboard': online}), \
             patch('application.online_leaderboard', online, create=True), \
             patch.object(self.worker, '_context', return_value=context), \
             patch.object(self.worker, '_history_policy', return_value=(0, None)), \
             patch.object(self.worker, 'data_dir', return_value=self.root), \
             patch.object(self.worker, 'decrypt_value', side_effect=lambda value: value), \
             patch.object(self.worker, '_wake', StopAfterOneCycle()):
            with self.assertRaises(StopIteration):
                self.worker._run()
        self.assertEqual(sent, [1, 3, 7])

    def test_import_includes_archives_deduplicates_restores_and_respects_consent(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        history.execute('CREATE TABLE history_archive_events(archive_id INTEGER, original_id INTEGER, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        def meta(value):
            return json.dumps({'id': '76561197960265729', 'name': 'Fixture', '_directory_character': value}).encode()
        def active(ident, owner, provenance):
            history.execute("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (ident, meta(provenance), owner))
        def archive(archive_id, ident, owner, provenance):
            history.execute("INSERT INTO history_archive_events VALUES(?,?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (archive_id, ident, meta(provenance), owner))
        active(1, self.allowed, False)
        archive(1, 1, self.allowed, False)  # restored: only the active row wins
        archive(1, 2, self.allowed, False)
        archive(2, 2, self.allowed, False)  # repeated archive is not a duplicate
        active(3, self.refused, False)
        active(4, None, False)
        active(5, self.allowed, self.refused)  # conflicting ownership
        active(6, self.allowed, False)  # after the boundary, no prior consent
        active(7, self.allowed, self.allowed)
        active(8, self.allowed, self.allowed)
        archive(1, 8, self.refused, self.refused)  # conflicting archived owner
        batches = []
        def send(items):
            batches.append([item['event_id'] for item in items])
            return {'accepted': [item['event_id'] for item in items]}
        def allowed(metadata, owner, event_id):
            return self.worker._allow_observation(metadata, owner, event_id,
                historical_through=5, legacy=self.allowed, permitted={self.allowed})
        for _ in range(2):
            steam_observation_export.sync_page(history, state, 'test-origin', 0,
                decrypt=lambda value: value, send=send, allowed=lambda: True,
                allow_observation=allowed)
        self.assertEqual(batches, [[1, 2, 7]])

    def test_withdrawal_before_export_does_not_send_or_ack(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': False}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (metadata, self.allowed))
        result = steam_observation_export.sync_page(history, state, 'test-origin', 0,
            decrypt=lambda value: value, send=lambda _: self.fail('unexpected send'),
            allowed=lambda: False,
            allow_observation=lambda data, owner, event: True)
        self.assertEqual(result, (0, False))
        self.assertIsNone(state.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_ack'").fetchone())

    def test_withdrawal_during_export_does_not_send_or_ack(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': False}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (metadata, self.allowed))
        decisions = iter((True, False))
        result = steam_observation_export.sync_page(history, state, 'test-origin', 0,
            decrypt=lambda value: value, send=lambda _: self.fail('unexpected send'),
            allowed=lambda: next(decisions),
            allow_observation=lambda data, owner, event: True)
        self.assertEqual(result, (0, False))
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)

    def test_large_historical_import_is_paged_and_resumes_without_duplicates(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': False}).encode()
        history.executemany("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)",
                            [(ident, metadata, self.allowed) for ident in range(1, 251)])
        batches = []
        def send(items):
            batches.append([item['event_id'] for item in items])
            return {'accepted': [item['event_id'] for item in items]}
        def allowed(metadata, owner, event_id):
            return self.worker._allow_observation(metadata, owner, event_id,
                historical_through=250, legacy=self.allowed, permitted={self.allowed})
        for _ in range(2):
            cursor, more = 0, True
            while more:
                cursor, more = steam_observation_export.sync_page(history, state, 'test-origin', cursor,
                    decrypt=lambda value: value, send=send, allowed=lambda: True,
                    allow_observation=allowed)
        self.assertEqual([len(batch) for batch in batches], [100, 100, 50])
        self.assertEqual([item for batch in batches for item in batch], list(range(1, 251)))

    def test_incomplete_acknowledgement_does_not_mark_history_as_sent(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': False}).encode()
        history.executemany("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)",
                            [(1, metadata, self.allowed), (2, metadata, self.allowed)])
        def allowed(metadata, owner, event_id):
            return self.worker._allow_observation(metadata, owner, event_id,
                historical_through=2, legacy=self.allowed, permitted={self.allowed})
        with self.assertRaises(ValueError):
            steam_observation_export.sync_page(history, state, 'test-origin', 0,
                decrypt=lambda value: value, send=lambda _: {'accepted': [1]},
                allowed=lambda: True, allow_observation=allowed)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)

    def test_historical_opt_in_revoked_during_page_prevents_sending(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB, character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', '_directory_character': False}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)", (metadata, self.allowed))
        self.write_marker(self.marker_data())
        with patch.object(self.worker.local_test, 'enabled', return_value=True), \
             patch.object(self.worker, 'data_dir', return_value=self.root), \
             patch.object(self.worker, '_context', return_value=self.context):
            policy = self.worker._history_policy(self.context)
            self.assertEqual(policy, (0, 5))
            calls = 0
            def allowed():
                nonlocal calls
                calls += 1
                if calls == 2:
                    self.marker.write_text('{', encoding='utf-8')
                return self.worker._context_allowed(self.context, policy)
            result = steam_observation_export.sync_page(history, state, 'test-origin', 0,
                decrypt=lambda value: value, send=lambda _: self.fail('unexpected send'),
                allowed=allowed, allow_observation=lambda data, owner, event: True)
        self.assertEqual(calls, 2)
        self.assertEqual(result, (0, False))
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
