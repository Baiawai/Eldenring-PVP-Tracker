import importlib.util
import io
import json
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
import uuid
from urllib.error import HTTPError
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock, patch
from cryptography.fernet import InvalidToken
from application.leaderboard_namespaces import LeaderboardNamespace


class SteamObservationSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.character = str(uuid.uuid4())
        self.user = str(Path(self.temp.name) / 'user.db')
        self.setting = str(Path(self.temp.name) / 'setting.db')
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES(1,?,?,?)', (self.character, 'associated', self.character))
            db.execute('CREATE TABLE leaderboard_character_consent(character_id TEXT, allowed INTEGER)')
            db.execute('INSERT INTO leaderboard_character_consent VALUES(?,1)', (self.character,))
        with closing(sqlite3.connect(self.setting)) as db, db:
            db.execute('CREATE TABLE online_leaderboard(id INTEGER,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER)')
            db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')
        self.init = types.ModuleType('application.init')
        self.init.database_user = self.user
        self.init.database_setting = self.setting
        self.secur = types.ModuleType('application.secur')
        self.secur.decrypt_value = lambda value: value
        path = Path(__file__).resolve().parents[1] / 'application' / 'steam_observation_sync.py'
        spec = importlib.util.spec_from_file_location('application._steam_observation_sync_test', path)
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.init': self.init, 'application.secur': self.secur}):
            spec.loader.exec_module(self.module)
        self.module.init = self.init

    def test_capture_requires_current_character_consent(self):
        self.assertEqual(self.module.capture_character(), self.character)
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0')
        self.assertFalse(self.module.capture_character())

    def test_retry_capture_distinguishes_revoked_consent_from_busy_database(self):
        self.assertEqual(self.module.capture_character_for_retry(), self.character)
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0')
        self.assertFalse(self.module.capture_character_for_retry())
        with patch.object(self.module.sqlite3, 'connect', side_effect=sqlite3.OperationalError('database is locked')):
            with self.assertRaises(sqlite3.OperationalError):
                self.module.capture_character_for_retry()

    def test_conflict_count_reads_only_current_origin_and_never_creates_storage(self):
        installation = str(uuid.uuid4())
        context = ('http://127.0.0.1:8000', installation)
        other = ('http://127.0.0.1:8001', installation)
        db_path = Path(self.temp.name) / 'steam-observation-sync.db'
        with patch.object(self.module, 'data_dir', return_value=Path(self.temp.name)):
            self.assertEqual(self.module.conflict_count(context), 0)
            self.assertFalse(db_path.exists())
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(self.module.conflict_count(context), 0)
                db.execute('CREATE TABLE observation_conflict(origin TEXT,event_id INTEGER,digest TEXT,retry_at REAL)')
                db.execute('INSERT INTO observation_conflict VALUES(?,?,?,?)',
                           (self.module._origin_key(*context), 1, 'digest', 1))
                db.commit()
            self.assertEqual(self.module.conflict_count(context), 1)
            self.assertEqual(self.module.conflict_count(other), 0)
            self.assertIsNone(self.module.conflict_count(('https://example.com', installation)))

    def test_conflict_count_excludes_only_proven_purged_history(self):
        installation = str(uuid.uuid4())
        context = ('http://127.0.0.1:8000', installation)
        history = Path(self.temp.name) / 'capture.db'
        state = Path(self.temp.name) / 'steam-observation-sync.db'
        with closing(sqlite3.connect(history)) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER,kind TEXT)')
            db.execute('CREATE TABLE history_archive_events(original_id INTEGER,kind TEXT)')
            db.execute("INSERT INTO detection_history VALUES(1,'steam_encounter')")
            db.execute("INSERT INTO history_archive_events VALUES(2,'steam_encounter')")
        with closing(sqlite3.connect(state)) as db, db:
            db.execute('CREATE TABLE observation_conflict(origin TEXT,event_id INTEGER,digest TEXT,retry_at REAL)')
            db.executemany('INSERT INTO observation_conflict VALUES(?,?,?,?)',
                           [(self.module._origin_key(*context), ident, 'digest', 1) for ident in (1, 2, 3)])
        with patch.object(self.module, 'data_dir', return_value=Path(self.temp.name)), \
             patch.object(self.init, 'database_capture', str(history), create=True):
            self.assertEqual(self.module.conflict_count(context), 2)
        with closing(sqlite3.connect(state)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 3)

    def _prepare_local_provenance(self):
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        installation = str(uuid.uuid4())
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES(?)', (self.character,))
            db.execute('CREATE TABLE ' + ns.quoted('online_leaderboard') +
                       '(id INTEGER PRIMARY KEY,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER,'
                       'uuid TEXT,token BLOB,server_url TEXT,server_consent_url TEXT)')
            db.execute('INSERT INTO ' + ns.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
                       (installation, b'private-token', ns.origin, ns.origin))
            db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_protocol') +
                       '(id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT,legacy_character_id TEXT)')
            db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') + " VALUES(1,'adopted',?,?,?)",
                       (ns.origin, installation, self.character))
            db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_consent') +
                       '(character_id TEXT PRIMARY KEY,allowed INTEGER)')
            db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_consent') + ' VALUES(?,1)', (self.character,))
        return ns, installation

    def test_name_revocation_is_sent_even_when_participation_is_disabled(self):
        from application import steam_name_consent_sync as consent
        ns, installation = self._prepare_local_provenance()
        old_global, old_character = str(uuid.uuid4()), str(uuid.uuid4())
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE steam_game_name_authorizations (namespace TEXT,owner TEXT,token TEXT,PRIMARY KEY(namespace,owner))')
            db.executemany('INSERT INTO steam_game_name_authorizations VALUES (?,?,?)',
                           [(ns.prefix, '*', old_global), (ns.prefix, self.character, old_character)])
            consent.enqueue_rotation(db, ns, self.character)
            db.execute('UPDATE ' + ns.quoted('online_leaderboard') + ' SET enabled=0,event_permission=0')
        sent = []
        online = types.SimpleNamespace(
            _CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock(),
            _base_url=lambda: ns.origin,
            _settings=lambda **kw: (False, installation, b'test', False, ns.origin),
            _stored_token=lambda root, **kw: 'synthetic',
            _call=lambda method, operation, payload, *args, **kw:
                (sent.append((method, operation, payload)) or
                 {'game_names_supported': True, 'game_name_consent': payload['game_name_consent']}))
        import application
        with patch.object(application, 'online_leaderboard', online, create=True), patch.object(self.module, 'FROZEN', False):
            self.assertEqual(self.module._game_name_consent_cycle(ns, None), {})
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2]['game_name_consent'], {'action': 'revoke_character',
            'global_epoch': old_global, 'character_id': self.character, 'character_epoch': old_character})
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM steam_name_consent_revocations').fetchone()[0], 0)

    def test_changed_evidence_rebuilds_after_delay_even_on_early_wake(self):
        class StopWorker(BaseException):
            pass
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        changed = self.module.steam_observation_export.ObservationStateChanged('character_selection_busy')
        wake = Mock()
        wake.wait.side_effect = [None, StopWorker()]
        with patch.object(self.module, '_context', return_value=None), \
             patch.object(self.module, '_game_name_consent_cycle', side_effect=changed) as cycle, \
             patch.object(self.module, '_wake', wake), \
             patch.object(self.module.time, 'monotonic', side_effect=[100, 100, 101]), \
             self.assertNoLogs(self.module.__name__, level='ERROR'):
            with self.assertRaises(StopWorker):
                self.module._run(namespace=ns)
        cycle.assert_called_once_with(ns, None)
        self.assertEqual([call.args[0] for call in wake.wait.call_args_list], [5, 4])

    def test_name_revocation_respects_retry_after_while_disabled(self):
        class StopWorker(BaseException):
            pass
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        error = HTTPError(ns.origin, 429, 'rate limited', {'Retry-After': '75'}, io.BytesIO())
        self.addCleanup(error.close)
        wait = Mock(side_effect=StopWorker())
        wake = types.SimpleNamespace(wait=wait, clear=Mock())
        with patch.object(self.module, '_context', return_value=None), \
             patch.object(self.module, '_game_name_consent_cycle', side_effect=error) as cycle, \
             patch.object(self.module, '_wake', wake), \
             patch.object(self.module.time, 'monotonic', return_value=100), \
             self.assertLogs(self.module.__name__, level='ERROR'):
            with self.assertRaises(StopWorker):
                self.module._run(namespace=ns)
        cycle.assert_called_once_with(ns, None)
        wait.assert_called_once_with(60)

    def test_existing_retry_after_is_checked_before_name_revocation(self):
        class StopWorker(BaseException):
            pass
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        limiter = self.module._RateLimit()
        error = HTTPError(ns.origin, 429, 'rate limited', {'Retry-After': '50'}, io.BytesIO())
        self.addCleanup(error.close)
        limiter.defer((ns.origin,), error, 100)
        wait = Mock(side_effect=StopWorker())
        wake = types.SimpleNamespace(wait=wait, clear=Mock())
        with patch.object(self.module, '_context', return_value=None), \
             patch.object(self.module, '_RateLimit', return_value=limiter), \
             patch.object(self.module, '_game_name_consent_cycle') as cycle, \
             patch.object(self.module, '_wake', wake), \
             patch.object(self.module.time, 'monotonic', return_value=110):
            with self.assertRaises(StopWorker):
                self.module._run(namespace=ns)
        cycle.assert_not_called()
        wait.assert_called_once_with(40)

    def test_local_provenance_freezes_exact_origin_installation_and_character(self):
        ns, installation = self._prepare_local_provenance()
        proof = self.module.capture_provenance(ns)
        self.assertEqual(proof, {'character_id': self.character,
                                 'origin_key': self.module._origin_key(ns.origin, installation)})
        self.assertNotIn(installation, str(proof))
        self.assertNotIn('private-token', str(proof))
        other = LeaderboardNamespace.development('http://localhost:8000')
        self.assertIsNone(self.module.capture_provenance(other))
        with patch.object(self.module, 'FROZEN', True):
            self.assertIsNone(self.module.capture_provenance(ns))

    def test_local_provenance_rejects_stale_identity_and_withdrawn_consent(self):
        ns, installation = self._prepare_local_provenance()
        cases = [
            ('event consent', 'event_permission', 0),
            ('pending deletion', 'delete_pending', 1),
            ('missing token', 'token', None),
            ('different server', 'server_url', 'http://localhost:8000'),
            ('different consent', 'server_consent_url', 'http://localhost:8000'),
            ('missing consent origin', 'server_consent_url', None),
            ('different installation', 'uuid', str(uuid.uuid4())),
        ]
        for label, field, value in cases:
            with self.subTest(label=label):
                with closing(sqlite3.connect(self.user)) as db, db:
                    original = db.execute('SELECT ' + field + ' FROM ' + ns.quoted('online_leaderboard')).fetchone()[0]
                    db.execute('UPDATE ' + ns.quoted('online_leaderboard') + ' SET ' + field + '=?', (value,))
                self.assertIsNone(self.module.capture_provenance(ns))
                with closing(sqlite3.connect(self.user)) as db, db:
                    db.execute('UPDATE ' + ns.quoted('online_leaderboard') + ' SET ' + field + '=?', (original,))
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('UPDATE ' + ns.quoted('leaderboard_character_consent') + ' SET allowed=0')
        self.assertIsNone(self.module.capture_provenance(ns))

    def test_local_sync_context_matches_the_exact_origin_and_installation(self):
        ns, installation = self._prepare_local_provenance()
        fake = types.SimpleNamespace(_base_url=lambda: ns.origin)
        with patch.dict(sys.modules, {'application.online_leaderboard': fake}), \
                patch('application.online_leaderboard', fake, create=True):
            self.assertEqual(self.module._context(namespace=ns),
                             (ns.origin, installation, self.character, {self.character}))
            fake._base_url = lambda: 'http://localhost:8000'
            self.assertIsNone(self.module._context(namespace=ns))
            fake._base_url = lambda: ns.origin
            with patch.object(self.module, 'FROZEN', True):
                self.assertIsNone(self.module._context(namespace=ns))

    def test_local_sync_allows_an_approved_character_when_the_legacy_character_refused(self):
        ns, installation = self._prepare_local_provenance()
        other = str(uuid.uuid4())
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('INSERT INTO tracker_characters VALUES(?)', (other,))
            db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (other,))
            db.execute('UPDATE ' + ns.quoted('leaderboard_character_consent') + ' SET allowed=0')
            db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_consent') + ' VALUES(?,1)', (other,))
        fake = types.SimpleNamespace(_base_url=lambda: ns.origin)
        with patch.dict(sys.modules, {'application.online_leaderboard': fake}), \
                patch('application.online_leaderboard', fake, create=True):
            self.assertEqual(self.module._context(namespace=ns),
                             (ns.origin, installation, self.character, {other}))

    def test_local_worker_refuses_an_unscoped_token_accessor(self):
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        fake = types.SimpleNamespace(_base_url=lambda: ns.origin, _stored_token=lambda root: 'private')
        with patch.dict(sys.modules, {'application.online_leaderboard': fake}), \
                patch('application.online_leaderboard', fake, create=True), \
                patch.object(self.module.threading, 'Thread') as thread:
            self.assertFalse(self.module.start(namespace=ns))
            thread.assert_not_called()
            self.assertFalse(self.module.start(namespace=LeaderboardNamespace.offline()))
            del fake._stored_token
            self.assertFalse(self.module.start(namespace=ns))
            thread.assert_not_called()

    def test_worker_refuses_production_and_packaged_builds(self):
        fake = types.SimpleNamespace(_base_url=lambda: 'https://eldenringpvp.com')
        with patch.dict(sys.modules, {'application.online_leaderboard': fake}):
            with patch('application.online_leaderboard', fake, create=True):
                self.assertFalse(self.module.start())
                fake._base_url = lambda: 'http://127.0.0.1:8000'
                with patch.object(self.module, 'FROZEN', True):
                    self.assertFalse(self.module.start())

    def test_test_history_boundary_is_fail_closed_and_applies_to_priority(self):
        with patch.object(self.module.local_test, 'enabled', return_value=True), \
             patch.object(self.module, 'data_dir', return_value=Path(self.temp.name)):
            self.assertIsNone(self.module._history_floor())
            marker = Path(self.temp.name) / 'local-test-steam-min-id.txt'
            marker.write_text('invalid', encoding='ascii')
            self.assertIsNone(self.module._history_floor())
            marker.write_text('123', encoding='ascii')
            self.assertEqual(self.module._history_floor(), 123)
            self.assertEqual(self.module._bounded_cursor(0, None, 123), 123)
            self.assertEqual(self.module._bounded_cursor(200, 4, 123), 123)
            self.assertEqual(self.module._bounded_cursor(200, 150, 123), 149)

    def test_copied_active_and_archived_observations_are_not_uploaded(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB)')
        history.execute('CREATE TABLE history_archive_events(archive_id INTEGER, original_id INTEGER, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB)')
        metadata = json.dumps({'id': '76561197960265729', 'name': 'player', '_directory_character': self.character}).encode()
        history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
        history.execute("INSERT INTO history_archive_events VALUES(1,3,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
        history.execute("INSERT INTO detection_history VALUES(6,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
        sent = []
        def send(items):
            sent.extend(item['event_id'] for item in items)
            return {'accepted': [item['event_id'] for item in items]}
        # An old priority wake and a subsequent reset to zero must respect the
        # persisted boundary, including events restored from an archive.
        floor = 5
        for priority in (1, None):
            cursor = self.module._bounded_cursor(0, priority, floor)
            self.module.steam_observation_export.sync_page(history, state, 'origin', cursor,
                decrypt=lambda value: value, send=send, allowed=lambda: True,
                allow_metadata=lambda value: value.get('_directory_character') == self.character)
        self.assertEqual(sent, [6])

    def test_incremental_scan_preserves_backlog_and_periodically_finds_unannounced_changes(self):
        history = sqlite3.connect(':memory:')
        state = sqlite3.connect(':memory:')
        self.addCleanup(history.close)
        self.addCleanup(state.close)
        history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB,character_id TEXT)')
        metadata = json.dumps({'id': '76561197960265729', 'name': 'player', '_directory_character': self.character}).encode()
        history.executemany("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)",
                            [(i, metadata, self.character) for i in range(1, 206)])
        sent = []
        def send(items):
            sent.extend(items)
            return {'accepted': [item['event_id'] for item in items]}
        progress = self.module._ScanProgress()
        policy = ('local', 'installation', 0, None, self.character, frozenset({self.character}))
        def scan(now, priority=None, current_policy=policy):
            cursor = progress.prepare(current_policy, 0, priority, now)
            cursor, more = self.module.steam_observation_export.sync_page(
                history, state, 'origin', cursor, decrypt=lambda value: value,
                send=send, allowed=lambda: True, include_outcomes=True,
                allow_observation=lambda data, owner, event_id: owner == self.character)
            progress.complete(cursor, more, now)
            return cursor, more

        self.assertEqual(scan(0), (100, True))
        # A notification newer than the current page must not skip 101..199.
        self.assertEqual(scan(1, priority=200), (200, True))
        self.assertEqual(scan(2), (205, False))
        self.assertEqual([item['event_id'] for item in sent], list(range(1, 206)))
        self.assertEqual(scan(60), (205, False))
        self.assertEqual(len(sent), 205)

        # A change without an in-process notification is eventually recovered.
        changed = json.dumps({'id': '76561197960265729', 'name': 'renamed', '_directory_character': self.character}).encode()
        history.execute('UPDATE detection_history SET metadata=? WHERE id=2', (changed,))
        self.assertEqual(scan(899), (205, False))
        self.assertEqual(len(sent), 205)
        self.assertEqual(scan(902), (100, True))
        self.assertEqual((sent[-1]['event_id'], sent[-1]['name']), (2, 'renamed'))

    def test_scan_rewinds_for_old_notification_consent_change_and_failed_page(self):
        progress = self.module._ScanProgress()
        first_policy = ('local', 'installation', 0, None, self.character, frozenset())
        consent_policy = ('local', 'installation', 0, None, self.character, frozenset({self.character}))
        self.assertEqual(progress.prepare(first_policy, 0, None, 0), 0)
        progress.complete(200, False, 1)
        self.assertEqual(progress.prepare(first_policy, 0, 17, 2), 16)
        progress.complete(200, False, 3)
        # Granting consent can make previously skipped observations eligible.
        self.assertEqual(progress.prepare(consent_policy, 0, None, 4), 0)
        progress.complete(100, True, 5)
        progress.failed()
        self.assertEqual(progress.prepare(consent_policy, 0, None, 6), 0)

    def test_failed_rate_limit_or_server_error_does_not_acknowledge_or_skip_observations(self):
        for code in (429, 500):
            with self.subTest(code=code), closing(sqlite3.connect(':memory:')) as history, closing(sqlite3.connect(':memory:')) as state:
                history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB)')
                metadata = json.dumps({'id': '76561197960265729', 'name': 'player'}).encode()
                history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
                progress = self.module._ScanProgress()
                cursor = progress.prepare(('local', 'installation'), 0, None, 0)
                def failed_send(_items):
                    raise HTTPError('http://127.0.0.1:8000', code, 'fixture', {}, io.BytesIO())
                with self.assertRaises(HTTPError) as error:
                    self.module.steam_observation_export.sync_page(history, state, 'origin', cursor,
                        decrypt=lambda value: value, send=failed_send, allowed=lambda: True)
                error.exception.close()
                self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
                progress.failed()
                cursor = progress.prepare(('local', 'installation'), 0, None, 60)
                sent = []
                def retry(items):
                    sent.extend(items)
                    return {'accepted': [item['event_id'] for item in items]}
                cursor, more = self.module.steam_observation_export.sync_page(history, state, 'origin', cursor,
                    decrypt=lambda value: value, send=retry, allowed=lambda: True)
                progress.complete(cursor, more, 60)
                self.assertEqual([item['event_id'] for item in sent], [1])
                self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 1)

    def test_response_lost_after_remote_save_retries_same_observation(self):
        # A timeout can occur after the server commits, before the client gets
        # its acknowledgement. Retrying must preserve the observation's ID
        # and payload so the server can apply its idempotent upsert.
        with closing(sqlite3.connect(':memory:')) as history, closing(sqlite3.connect(':memory:')) as state:
            history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB)')
            metadata = json.dumps({'id': '76561197960265729', 'name': 'player'}).encode()
            history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (metadata,))
            attempts = []

            def lost_response(items):
                attempts.append(items)
                raise TimeoutError('response lost after server commit')

            with self.assertRaises(TimeoutError):
                self.module.steam_observation_export.sync_page(history, state, 'origin', 0,
                    decrypt=lambda value: value, send=lost_response, allowed=lambda: True)
            self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)

            def retry(items):
                attempts.append(items)
                return {'accepted': [item['event_id'] for item in items]}

            self.module.steam_observation_export.sync_page(history, state, 'origin', 0,
                decrypt=lambda value: value, send=retry, allowed=lambda: True)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0], attempts[1])
            self.assertEqual([item['event_id'] for item in attempts[1]], [1])
            self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 1)

    def test_rate_limit_remains_in_force_for_origin_but_not_a_different_local_site(self):
        limiter = self.module._RateLimit()
        local = ('http://127.0.0.1:8000', 'installation')
        other = ('http://127.0.0.1:8001', 'installation')
        with closing(HTTPError('http://127.0.0.1:8000', 429, 'fixture', {'Retry-After': '300'}, io.BytesIO())) as error:
            limiter.defer(local, error, 10)
        self.assertEqual(limiter.remaining(local, 70), 240)
        self.assertEqual(limiter.remaining(other, 70), 0)
        self.assertEqual(limiter.remaining(local, 310), 0)

    def test_corrupt_observation_does_not_block_following_records_and_repair_is_retried(self):
        with closing(sqlite3.connect(':memory:')) as history, closing(sqlite3.connect(':memory:')) as state:
            history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB,character_id TEXT)')
            valid = json.dumps({'id': '76561197960265729', 'name': 'player', '_directory_character': self.character}).encode()
            history.executemany("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?,?)",
                                [(1, b'corrupt', self.character), (2, valid, self.character)])
            def decrypt(value):
                if value == b'corrupt':
                    raise InvalidToken
                return value
            sent = []
            def send(items):
                sent.extend(items)
                return {'accepted': [item['event_id'] for item in items]}
            progress = self.module._ScanProgress()
            policy = ('local', 'installation', 0, None, self.character, frozenset({self.character}))
            def scan(now):
                cursor = progress.prepare(policy, 0, None, now)
                cursor, more = self.module.steam_observation_export.sync_page(history, state, 'origin', cursor,
                    decrypt=decrypt, send=send, allowed=lambda: True,
                    allow_observation=lambda data, owner, event_id: data.get('_directory_character') == owner == self.character)
                progress.complete(cursor, more, now)
            scan(0)
            self.assertEqual([item['event_id'] for item in sent], [2])
            self.assertEqual(state.execute('SELECT event_id FROM observation_ack').fetchall(), [(2,)])
            history.execute('UPDATE detection_history SET metadata=? WHERE id=1', (valid,))
            scan(self.module._FULL_RESCAN_SECONDS)
            self.assertEqual([item['event_id'] for item in sent], [2, 1])

    def test_missing_or_unavailable_global_data_key_fails_the_page_closed(self):
        with closing(sqlite3.connect(':memory:')) as history:
            history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB)')
            history.execute("INSERT INTO detection_history VALUES(1,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (b'encrypted',))
            def unavailable_key(_value):
                raise RuntimeError('data key unavailable')
            with self.assertRaisesRegex(RuntimeError, 'data key unavailable'):
                self.module.steam_observation_export.page(history, decrypt=unavailable_key)

    def test_entire_unreadable_encryption_format_does_not_acknowledge_the_page(self):
        with closing(sqlite3.connect(':memory:')) as history, closing(sqlite3.connect(':memory:')) as state:
            history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,kind TEXT,recorded_at TEXT,mode TEXT,metadata BLOB)')
            valid = json.dumps({'id': '76561197960265729', 'name': 'player'}).encode()
            history.executemany("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?)", [(1, valid), (2, b'v2:wrong-key')])
            def decrypt(value):
                if value.startswith(b'v2:'):
                    raise InvalidToken
                return value
            with self.assertRaisesRegex(RuntimeError, 'steam_observations_unreadable'):
                self.module.steam_observation_export.sync_page(history, state, 'origin', 0,
                    decrypt=decrypt, send=lambda _: self.fail('must not transmit a partially unreadable page'),
                    allowed=lambda: True)
            table = state.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_ack'").fetchone()
            self.assertIsNone(table)


if __name__ == '__main__':
    unittest.main()
