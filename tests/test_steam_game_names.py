import json
import importlib.util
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

import application
from application import steam_game_names as names

A = '76561198000000001'
B = '76561198000000002'
TOKENS = ('11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222')


def encoded(sid, values=None):
    value = {'id': sid}
    if values is not None:
        value.update(game_names=values, game_names_scope=names.SCOPE)
    return json.dumps(value, ensure_ascii=False).encode('utf-8')


def decode(value):
    return json.loads(value.decode('utf-8'))


class SteamGameNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'history.db'
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('''
                CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, metadata BLOB, character_id TEXT);
                CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, kind TEXT, metadata BLOB, character_id TEXT);
            ''')

    def add(self, table, values):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('INSERT INTO ' + table + ' VALUES (' + ','.join('?' for _ in values) + ')', values)
            db.commit()

    def read(self, owner):
        with closing(sqlite3.connect(self.path)) as db:
            return names._read_connection(db, owner, decrypt=decode)

    def test_scoped_archive_restore_and_recency(self):
        self.add('detection_history', (1, 'steam_encounter', encoded(A, ['Ancien']), 'c1'))
        self.add('history_archive_events', (1, 1, 'steam_encounter', encoded(A, ['Ancien']), 'c1'))
        self.add('history_archive_events', (2, 2, 'steam_encounter', encoded(A, ['Nouveau']), 'c1'))
        self.add('detection_history', (3, 'steam_encounter', encoded(B, ['Autre']), 'c2'))
        self.assertEqual(self.read('c1'), {A: ['Nouveau', 'Ancien']})
        self.assertEqual(self.read('c2'), {B: ['Autre']})
        self.assertEqual(self.read(None), {})
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('DELETE FROM detection_history WHERE id=1')
            db.execute('DELETE FROM history_archive_events WHERE original_id=2')
            db.commit()
        self.assertEqual(self.read('c1'), {A: ['Ancien']})

    def test_conflicting_or_corrupt_copies_do_not_establish_a_name(self):
        self.add('detection_history', (1, 'steam_encounter', encoded(A, ['Joueur']), 'c1'))
        self.add('history_archive_events', (1, 1, 'steam_encounter', encoded(B, ['Joueur']), 'c2'))
        self.add('detection_history', (2, 'steam_encounter', encoded(A, ['Sûr']), 'c1'))
        self.add('history_archive_events', (1, 2, 'steam_encounter', b'not-json', 'c1'))
        self.assertEqual(self.read('c1'), {})
        self.assertEqual(self.read('c2'), {})

    def test_name_validation_and_limits(self):
        self.assertEqual(names.clean_name('  Nom   du joueur  '), 'Nom du joueur')
        for value in ('', ' ', '\nName', A, 'x' * 101, object()):
            self.assertEqual(names.clean_name(value), '')
        self.assertEqual(names._names({'game_names_scope': names.SCOPE, 'game_names': ['Nom', 'nom']}), [])
        self.assertEqual(names._names({'game_names_scope': 'old', 'game_names': ['Nom']}), [])

    def test_atomic_save_checks_owner_and_peer_and_preserves_existing_fields(self):
        self.add('detection_history', (1, 'steam_encounter', encoded(A), 'c1'))
        detection = types.SimpleNamespace(_connect=lambda: sqlite3.connect(self.path))
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'), decrypt_value=lambda value: value)
        sync = types.SimpleNamespace(notify=lambda ident: None)
        with patch.object(application, 'detection_history', detection, create=True), \
             patch.dict(sys.modules, {'application.secur': secur}), \
             patch.object(application, 'steam_observation_sync', sync, create=True), \
             patch.object(names, '_decode', side_effect=decode):
            self.assertFalse(names.store_name(1, A, 'c2', 'Nom'))
            self.assertFalse(names.store_name(1, B, 'c1', 'Nom'))
            self.assertTrue(names.store_name(1, A, 'c1', 'Nom'))
            self.assertTrue(names.store_name(1, A, 'c1', 'Autre'))
        self.assertEqual(self.read('c1'), {A: ['Autre', 'Nom']})

    def test_role_snapshot_contains_only_current_unique_ocr_bindings(self):
        from application.overlay_peer_roles import RoleTracker
        tracker = RoleTracker()
        tracker._active = True
        tracker._peers = {A: 'steam a', B: 'steam b'}
        tracker._peer_count = 2
        tracker._bindings = {A: ('steam a', 'ally', 'nom a', 'Nom A'),
                             B: ('steam b', 'invader', 'nom b', 'Nom B')}
        self.assertEqual(tracker.with_live_game_names(lambda value: value), {A: ('Nom A', None), B: ('Nom B', None)})
        tracker._retired_peers.add(B)
        self.assertEqual(tracker.with_live_game_names(lambda value: value), {A: ('Nom A', None)})
        tracker._bindings[B] = ('steam b', 'invader', 'nom a', 'Nom A')
        self.assertEqual(tracker.with_live_game_names(lambda value: value), {})

    def test_live_ocr_binding_worker_and_export_use_the_same_owned_event(self):
        from application.overlay_peer_roles import RoleTracker
        from application import steam_observation_export as export
        names.invalidate(clear_observations=True)
        lock = threading.Lock()
        notifications = []
        def record(_message, _mode, _kind, metadata, **_kwargs):
            self.add('detection_history', (1, 'steam_encounter', json.dumps(metadata).encode(), 'c1'))
            return 1
        detection = types.ModuleType('application.detection_history')
        detection.record_detection = record
        detection.update_detection = lambda *a, **k: True
        detection._connect = lambda: sqlite3.connect(self.path)
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'), decrypt_value=lambda value: value)
        scope = types.SimpleNamespace(current_character=lambda: 'c1')
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=lock, _LOCK=threading.RLock())
        sync = types.SimpleNamespace(notify=notifications.append)
        module = importlib.util.spec_from_file_location('application._test_game_name_history',
                    Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        history = importlib.util.module_from_spec(module)
        with patch.dict(sys.modules, {'application.detection_history': detection, 'application.secur': secur,
                                    'application.character_data_scope': scope, 'application.online_leaderboard': online}), \
             patch.object(application, 'detection_history', detection, create=True), \
             patch.object(application, 'steam_observation_sync', sync, create=True), \
             patch.object(names, '_decode', side_effect=decode):
            module.loader.exec_module(history)
            provenance = {'_directory_character': 'c1', '_directory_origin': 'origin'}
            history._directory_metadata = lambda _: provenance
            history._ping_current_provenance = lambda _: provenance
            peer = {'id': A, 'name': 'Alice'}
            namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
            history.observe('active', [peer], 'Defense', namespace=namespace)
            roles = RoleTracker()
            roles.update_peers('active', [peer])
            with patch.dict(sys.modules, {'application.steam_history': history}), \
                 patch.object(names, '_share_tokens', return_value=TOKENS):
                roles.observe({'name': 'Alice', 'role': 'invader', 'event': 'invaded'})
                candidates = roles.with_live_game_names(history.live_game_name_candidates)
                self.assertEqual(candidates[0][:3], (1, A, 'Alice'))
                names.submit_candidates(candidates)
                names._queue.join()
            self.assertEqual(self.read('c1'), {A: ['Alice']})
            self.assertEqual(notifications, [1])
            with closing(sqlite3.connect(self.path)) as db:
                metadata = db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0]
            with closing(sqlite3.connect(':memory:')) as db:
                db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
                db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
                db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)', (1, '2026-12-03 10:00:00', 'Defense', 'steam_encounter', metadata, 'c1'))
                entries = export.page(db, decrypt=lambda x: x, include_outcomes=True,
                    allow_observation=lambda data, owner, ident: owner == 'c1' and data.get('_directory_origin') == 'origin',
                    require_consistent_provenance=True, allow_game_names=lambda data, owner, ident: TOKENS)[0]
                self.assertEqual(entries[0]['game_names'], ['Alice'])

    def test_queued_worker_does_not_cross_selection_guard(self):
        names.invalidate(clear_observations=True)
        self.add('detection_history', (1, 'steam_encounter', encoded(A), 'c1'))
        lock = threading.Lock()
        scope = types.SimpleNamespace(current_character=lambda: 'c2')
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=lock)
        detection = types.SimpleNamespace(_connect=lambda: sqlite3.connect(self.path))
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'))
        with patch.dict(sys.modules, {'application.secur': secur, 'application.character_data_scope': scope,
                                    'application.online_leaderboard': online}), \
             patch.object(application, 'detection_history', detection, create=True), \
             patch.object(names, '_decode', side_effect=decode):
            names.submit_candidates([(1, A, 'Alice', None, None, {})])
            names._queue.join()
        self.assertEqual(self.read('c1'), {})
        self.assertEqual(self.read('c2'), {})

    def test_purge_or_selection_guard_drops_queued_evidence(self):
        names.invalidate(clear_observations=True)
        self.add('detection_history', (1, 'steam_encounter', encoded(A), 'c1'))
        lock = threading.Lock()
        scope = types.SimpleNamespace(current_character=lambda: 'c1')
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=lock)
        detection = types.SimpleNamespace(_connect=lambda: sqlite3.connect(self.path))
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'))
        with patch.dict(sys.modules, {'application.secur': secur, 'application.character_data_scope': scope,
                                    'application.online_leaderboard': online}), \
             patch.object(application, 'detection_history', detection, create=True), \
             patch.object(names, '_decode', side_effect=decode):
            lock.acquire()
            try:
                names.submit_candidates([(1, A, 'Alice', None, None, {})])
                names.invalidate(clear_observations=True)
                names._queue.join()
            finally:
                lock.release()
        self.assertEqual(self.read('c1'), {})

    def test_worker_waiting_for_history_write_cannot_cross_restore(self):
        names.invalidate(clear_observations=True)
        self.add('detection_history', (1, 'steam_encounter', encoded(A), 'c1'))
        waiting = threading.Event()
        def connect():
            db = sqlite3.connect(self.path, timeout=5)
            waiting.set()
            return db
        scope = types.SimpleNamespace(current_character=lambda: 'c1')
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock())
        detection = types.SimpleNamespace(_connect=connect)
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'))
        with patch.dict(sys.modules, {'application.secur': secur, 'application.character_data_scope': scope,
                                    'application.online_leaderboard': online}), \
             patch.object(application, 'detection_history', detection, create=True), \
             patch.object(names, '_decode', side_effect=decode), \
             closing(sqlite3.connect(self.path)) as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            names.submit_candidates([(1, A, 'Alice', None, None, {})])
            self.assertTrue(waiting.wait(3))
            names.invalidate(clear_observations=True)
            blocker.execute('DELETE FROM detection_history WHERE id=1')
            blocker.execute('INSERT INTO detection_history VALUES (?,?,?,?)', (1, 'steam_encounter', encoded(A), 'c1'))
            blocker.commit()
            names._queue.join()
        self.assertEqual(self.read('c1'), {})

    def test_worker_stores_local_name_but_never_grants_a_later_consent(self):
        names.invalidate(clear_observations=True)
        provenance = {'_directory_character': 'c1', '_directory_origin': 'origin'}
        data = {'id': A, **provenance}
        self.add('detection_history', (1, 'steam_encounter', json.dumps(data).encode(), 'c1'))
        scope = types.SimpleNamespace(current_character=lambda: 'c1')
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock())
        history = types.SimpleNamespace(_current_ping_epoch=lambda: 2, _ping_current_provenance=lambda _: provenance)
        detection = types.SimpleNamespace(_connect=lambda: sqlite3.connect(self.path))
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode('utf-8'))
        sync = types.SimpleNamespace(notify=lambda ident: None)
        with patch.dict(sys.modules, {'application.secur': secur, 'application.character_data_scope': scope,
                                    'application.online_leaderboard': online, 'application.steam_history': history}), \
             patch.object(application, 'detection_history', detection, create=True), \
             patch.object(application, 'steam_observation_sync', sync, create=True), \
             patch.object(names, '_decode', side_effect=decode), \
             patch.object(names, '_share_tokens', return_value=TOKENS):
            names.submit_candidates([(1, A, 'Alice', 1, object(), provenance)])
            names._queue.join()
        with closing(sqlite3.connect(self.path)) as db:
            stored = decode(db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0])
        self.assertEqual(names._names(stored), ['Alice'])
        self.assertEqual(names.shareable_names(stored, TOKENS), [])

    def test_repeated_ocr_does_not_upgrade_epoch_after_consent_change(self):
        from application.overlay_peer_roles import RoleTracker
        epoch = [1]
        history = types.SimpleNamespace(_current_ping_epoch=lambda: epoch[0])
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock())
        with patch.dict(sys.modules, {'application.steam_history': history, 'application.online_leaderboard': online}):
            roles = RoleTracker()
            roles.update_peers('active', [{'id': A, 'name': 'Alice'}])
            sighting = {'name': 'Alice', 'role': 'invader', 'event': 'invaded'}
            roles.observe(sighting)
            epoch[0] = 2
            roles.observe(sighting)
            self.assertEqual(roles.with_live_game_names(lambda value: value)[A], ('Alice', 1))

    def test_delayed_host_binding_keeps_ocr_epoch_through_steam_polls(self):
        from application.overlay_peer_roles import RoleTracker
        epoch = [1]
        history = types.SimpleNamespace(_current_ping_epoch=lambda: epoch[0])
        online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock())
        peer = {'id': A, 'name': 'Alice'}
        with patch.dict(sys.modules, {'application.steam_history': history, 'application.online_leaderboard': online}):
            roles = RoleTracker()
            roles.begin_invasion()
            roles.update_peers('active', [peer])
            roles.observe_host('Nom du monde', observed=True)
            epoch[0] = 2
            roles.observe_host('Nom du monde')
            token = roles.update_peers('active', [peer])
            roles.set_invasion_steam_host(A, token)
            roles.observe_host('Nom du monde')
            self.assertEqual(roles.with_live_game_names(lambda value: value)[A], ('Nom du monde', 1))

    def test_scoped_tokens_share_user_database_and_rollback_preserves_other_owner(self):
        from application.leaderboard_namespaces import LeaderboardNamespace
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        owner1, owner2 = str(uuid.uuid4()), str(uuid.uuid4())
        settings_path = Path(self.temp.name) / 'settings.db'
        with closing(sqlite3.connect(settings_path)) as settings:
            settings.execute('CREATE TABLE unrelated_settings (id INTEGER PRIMARY KEY)')
            settings.commit()
        original_settings = settings_path.read_bytes()
        init = types.SimpleNamespace(database_user=str(self.path))
        with patch.dict(sys.modules, {'application.init': init}):
            initial1 = names._share_tokens(namespace, owner1, create=True)
            initial2 = names._share_tokens(namespace, owner2, create=True)
            self.assertEqual(initial1[0], initial2[0])
            with closing(sqlite3.connect(self.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                names.rotate_share_token(db, namespace, owner1)
                db.rollback()
            self.assertEqual(names._share_tokens(namespace, owner1), initial1)
            with closing(sqlite3.connect(self.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                names.rotate_share_token(db, namespace, owner1)
                db.commit()
            changed = names._share_tokens(namespace, owner1)
            self.assertEqual(changed[0], initial1[0])
            self.assertNotEqual(changed[1], initial1[1])
            self.assertEqual(names._share_tokens(namespace, owner2), initial2)
            metadata = {'game_names': ['Alice'], 'game_names_scope': names.SCOPE,
                        '_shared_game_names': ['Alice'], '_shared_game_names_scope': names.SCOPE,
                        '_shared_game_names_tokens': list(initial1)}
            self.assertEqual(names.shareable_names(metadata, initial1), ['Alice'])
            self.assertEqual(names.shareable_names(metadata, changed), [])
            with closing(sqlite3.connect(self.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                names.rotate_share_token(db, namespace)
                db.commit()
            self.assertNotEqual(names._share_tokens(namespace, owner2)[0], initial2[0])
            self.assertEqual(settings_path.read_bytes(), original_settings)


class SteamGameNamesExportTests(unittest.TestCase):
    def setUp(self):
        from application import steam_observation_export
        self.export = steam_observation_export
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        self.db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        self.data = {'id': A, 'name': 'Synthetic', '_directory_character': 'c', '_directory_origin': 'o',
                     'game_names': ['Nom du jeu'], 'game_names_scope': names.SCOPE,
                     '_shared_game_names': ['Nom du jeu'], '_shared_game_names_scope': names.SCOPE,
                     '_shared_game_names_tokens': list(TOKENS)}
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)',
                        (1, '2026-12-03 10:00:00', 'Unknown', 'steam_encounter', json.dumps(self.data).encode(), 'c'))

    @staticmethod
    def allowed(metadata, character, ident):
        return character == 'c' and metadata.get('_directory_character') == 'c' and metadata.get('_directory_origin') == 'o'

    def write(self):
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(self.data).encode(),))

    def page(self, *, enabled=True, allow=True):
        return self.export.page(self.db, decrypt=lambda x: x, include_outcomes=enabled,
                                allow_observation=self.allowed if allow else None,
                                require_consistent_provenance=allow,
                                allow_game_names=(lambda data, owner, ident: TOKENS) if allow else None)[0]

    def test_scoped_valid_names_only_and_no_consent_no_transmission(self):
        self.assertEqual(self.page()[0]['game_names'], ['Nom du jeu'])
        self.assertEqual(self.page()[0]['game_names_scope'], names.SCOPE)
        self.assertNotIn('game_names', self.page(enabled=False)[0])
        self.assertNotIn('game_names', self.page(allow=False)[0])
        for invalid in ([A], ['Valid', ' valid '], ['Bad\nname'], ['x' * 101], []):
            self.data['game_names'] = invalid
            self.write()
            self.assertNotIn('game_names', self.page()[0])

    def test_server_acknowledgement_and_no_individual_clear(self):
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows], 'game_names_supported': support}
            self.export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                                  allowed=lambda: True, include_outcomes=True,
                                  allow_observation=self.allowed, require_consistent_provenance=True,
                                  allow_game_names=lambda data, owner, ident: TOKENS)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(len(batches), 2)
        del self.data['game_names']
        self.write()
        run(True)
        self.assertNotIn('game_names_action', batches[-1][0])


if __name__ == '__main__':
    unittest.main()
