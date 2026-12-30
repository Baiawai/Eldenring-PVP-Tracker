"""Exercise the prepared Store worker without starting threads or real network."""
import sqlite3
import hashlib
import json
import tempfile
import threading
import types
import unittest
import uuid
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import application
from application import runtime_paths, steam_observation_consent as consent
from application.leaderboard_namespaces import LeaderboardNamespace
from store import store_runtime_observations_v2 as worker


class StoreObservationWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.user, self.settings = root / 'user.db', root / 'settings.db'
        self.owner, self.installation = str(uuid.uuid4()), str(uuid.uuid4())
        self.ns = LeaderboardNamespace.production()
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER, phase TEXT,server TEXT,installation TEXT,legacy_character_id TEXT)')
            db.execute('INSERT INTO leaderboard_character_protocol VALUES(1,?,?,?,?)', ('adopted', 'https://eldenringpvp.com', self.installation, self.owner))
            db.execute('CREATE TABLE leaderboard_character_consent(character_id TEXT,allowed INTEGER)')
            db.execute('INSERT INTO leaderboard_character_consent VALUES(?,1)', (self.owner,))
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES(1,?,?,?)', (self.owner, 'associated', self.owner))
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, True)
            self.epochs = consent.ensure_initial_epochs(db, self.ns, self.owner)
            db.commit()
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard(id INTEGER,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER,uuid TEXT,token TEXT,server_url TEXT,server_consent_url TEXT)')
            db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1,?,?,?,?)',
                       (self.installation, 'synthetic-token', 'https://eldenringpvp.com', 'https://eldenringpvp.com'))
        self.enabled = True
        self.actions = []
        def call(method, operation, payload, token, root):
            self.assertEqual((method, operation, root), ('POST', 'remote:observations_scoped', 'https://eldenringpvp.com'))
            if 'observations' in payload:
                return {'observation_consent_supported': True,
                        'expected_steam_id': payload.get('expected_steam_id'),
                        'accepted': [item['event_id'] for item in payload['observations']]}
            if 'game_name_consent' in payload:
                return {'game_names_supported': True, 'game_name_consent': payload['game_name_consent'],
                        'expected_steam_id': payload.get('expected_steam_id')}
            command = payload['observation_consent']
            self.actions.append(command['action'])
            return {'observation_consent_supported': True, 'observation_consent': command,
                    'expected_steam_id': payload.get('expected_steam_id')}
        self.online = types.SimpleNamespace(_base_url=lambda: 'https://eldenringpvp.com',
            _settings=lambda: (self.enabled, self.installation, b'token', False, 'https://eldenringpvp.com'),
            _event_permission=lambda: True, _stored_token=lambda *_, **__: 'synthetic-token',
            _verified_steam=lambda *_: '76561198000000001',
            _call=Mock(side_effect=call), _CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock())
        fake_init = types.SimpleNamespace(database_user=str(self.user), database_setting=str(self.settings))
        patches = [patch.object(runtime_paths, 'FROZEN', True), patch.object(runtime_paths, 'STORE_BUILD', True),
                   patch.object(worker, 'TRANSPORT_ENABLED', True), patch.object(application, 'init', fake_init, create=True),
                   patch.object(application, 'online_leaderboard', self.online, create=True),
                   patch('application.character_profiles.get_character', return_value={'account_id': '76561198000000001'}),
                   patch('application.character_data_scope.current_character_on_connection', return_value=self.owner),
                   patch('application.steam_observation_store_scope.active_namespace', return_value=self.ns)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_scoped_consent_and_revocation_continue_after_global_disable(self):
        proof = worker.capture_provenance(self.ns)
        self.assertEqual(proof['character_id'], self.owner)
        context = worker._context()
        self.assertEqual(worker._consent_cycle(context), {self.owner: self.epochs})
        self.assertEqual(self.actions, ['grant_global', 'grant_character'])
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, False)
            db.commit()
        self.enabled = False
        self.assertEqual(worker._consent_cycle(None), {})
        self.assertEqual(self.actions[-1], 'revoke_character')
        with closing(sqlite3.connect(self.user)) as db:
            self.assertFalse(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])

    def test_scoped_consent_retries_after_selection_guard_becomes_available(self):
        from application import steam_observation_store_scope as scope
        context = worker._context()
        with self.online._CHARACTER_SELECTION_LOCK:
            with self.assertRaises(scope.CharacterSelectionBusy):
                worker._consent_cycle(context)
            self.assertEqual(self.actions, [])
        self.assertEqual(worker._consent_cycle(context), {self.owner: self.epochs})
        self.assertEqual(self.actions, ['grant_global', 'grant_character'])

    def test_worker_retries_busy_guard_but_reports_unexpected_runtime_error(self):
        from application import steam_observation_store_scope as scope
        class StopWorker(BaseException):
            pass
        clock = [100.0]
        waits = []
        wake = Mock()
        def wait(seconds):
            waits.append(seconds)
            # Simulate frequent notifications waking the worker before the
            # retry deadline: no additional attempt may occur until then.
            clock[0] += min(seconds, 1)
        wake.wait.side_effect = wait
        logger = Mock()
        with patch.object(worker, '_context', return_value=None), \
             patch.object(worker, '_consent_cycle', side_effect=[scope.CharacterSelectionBusy(),
                          worker.export.ObservationStateChanged('steam_observation_evidence_changed'),
                          RuntimeError('unexpected'), StopWorker()]), \
             patch.object(worker, '_wake', wake), \
             patch.object(worker.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(worker.logging, 'getLogger', return_value=logger):
            with self.assertRaises(StopWorker):
                worker._run()
        self.assertEqual(waits, [5, 4, 3, 2, 1] * 2 + [60])
        logger.exception.assert_called_once_with('Unable to synchronize scoped Steam observations')

    def test_real_history_record_retains_provenance_only_while_consent_is_current(self):
        # Use a separate capture DB and the real record_detection transaction;
        # the policy and encryption are synthetic and never touch user data.
        from flask import Flask
        import __main__
        capture = self.root / 'capture.db'
        fake_init = types.SimpleNamespace(database_user=str(self.user), database_capture=str(capture),
                                          database_setting=str(self.settings))
        with closing(sqlite3.connect(capture)) as db, db:
            db.execute('CREATE TABLE tracker_first_game_event(id INTEGER PRIMARY KEY)')
        already_loaded = 'application.detection_history' in sys.modules
        with patch.object(__main__, 'app', Flask('synthetic-store-history'), create=True), \
             patch.dict(sys.modules, {'application.init': fake_init}):
            from application import detection_history
        if not already_loaded:
            def unload_synthetic_history():
                sys.modules.pop('application.detection_history', None)
                if getattr(application, 'detection_history', None) is detection_history:
                    delattr(application, 'detection_history')
            self.addCleanup(unload_synthetic_history)
        patches = [patch.object(detection_history, 'database_capture', str(capture)),
                   patch.object(detection_history, 'database_user', str(self.user)),
                   patch.object(detection_history, 'encrypt_value', side_effect=lambda text: text.encode()),
                   patch.object(detection_history, 'decrypt_value', side_effect=lambda value: value),
                   patch.object(application, 'steam_observation_sync', worker, create=True),
                   patch.dict(sys.modules, {'application.steam_observation_sync': worker,
                                            'application.online_leaderboard': self.online})]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        context = worker._context()
        grants = worker._consent_cycle(context)
        proof = worker.capture_provenance(self.ns)
        peer = {'id': '76561198000000002', 'name': 'Synthetic peer',
                '_directory_character': proof['character_id'], '_directory_origin': proof['origin_key']}
        event = detection_history.record_detection('Synthetic encounter', 'Arena', 'steam_encounter', peer,
                                                   namespace=self.ns)
        with closing(sqlite3.connect(capture)) as db:
            metadata = json.loads(db.execute('SELECT metadata FROM detection_history WHERE id=?', (event,)).fetchone()[0])
        self.assertEqual(metadata['_directory_character'], self.owner)
        self.assertEqual(metadata['_directory_origin'], proof['origin_key'])
        from application import steam_observation_export as export, steam_observation_store_scope as scope
        def epochs(meta, owner, ident):
            return scope.scope_for_metadata(self.ns, self.installation, meta, owner, grants)
        def send(items):
            return scope.send_guarded(items, selection_lock=self.online._CHARACTER_SELECTION_LOCK,
                                      synchronization_lock=self.online._LOCK, context=context,
                                      current_context=worker._context, acknowledged_grants=lambda: grants,
                                      send_scoped_v2=lambda batch: scope.request_scoped_v2(
                                          {'observations': batch}, expected_steam_id=worker._require_verified_characters(
                                              context, {item['observation_character_id'] for item in batch})))
        with closing(sqlite3.connect(capture)) as history, closing(sqlite3.connect(':memory:')) as state:
            export.sync_page(history, state, 'synthetic', 0, decrypt=lambda x: x, send=send,
                             allowed=lambda: True, allow_observation=lambda m, o, i: bool(epochs(m, o, i)),
                             observation_scope=epochs)
        sent = [call.args[2] for call in self.online._call.call_args_list if 'observations' in call.args[2]]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]['observations'][0]['event_id'], event)
        self.assertEqual(sent[0]['observations'][0]['observation_character_id'], self.owner)
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, False)
            db.commit()
        stale = detection_history.record_detection('Synthetic encounter', 'Arena', 'steam_encounter', peer,
                                                   namespace=self.ns)
        with closing(sqlite3.connect(capture)) as db:
            metadata = json.loads(db.execute('SELECT metadata FROM detection_history WHERE id=?', (stale,)).fetchone()[0])
        self.assertFalse(metadata['_directory_character'])
        self.assertFalse(metadata['_directory_origin'])

    def test_old_server_response_never_acks_or_falls_back(self):
        self.online._call.side_effect = HTTPError('https://invalid.example', 404, 'not found', None, None)
        with self.assertRaises(HTTPError):
            worker._consent_cycle(worker._context())
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(consent.acknowledged(db, self.ns, self.installation, {self.owner}), {})
        self.assertEqual(self.online._call.call_args.args[1], 'remote:observations_scoped')

    def test_inconsistent_legacy_association_blocks_all_context(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('UPDATE tracker_character_selection SET legacy_character_id=?', (str(uuid.uuid4()),))
        self.assertIsNone(worker._context())
        self.assertEqual(worker._consent_cycle(None), {})
        self.assertEqual(self.actions, [])

    def test_mismatched_verified_steam_blocks_grants(self):
        self.online._verified_steam = lambda *_: '76561198000000002'
        with self.assertRaisesRegex(ValueError, 'character_account_mismatch'):
            worker._consent_cycle(worker._context())
        self.assertEqual(self.actions, [])

    def test_identity_change_drains_only_acknowledged_withdrawals_without_selection_lock(self):
        worker._consent_cycle(worker._context())
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, False)
            db.commit()
        original_call = self.online._call.side_effect
        self.online._call.side_effect = ValueError('synthetic_server_unavailable')
        with self.online._LOCK, self.online._CHARACTER_SELECTION_LOCK:
            with self.assertRaisesRegex(ValueError, 'synthetic_server_unavailable'):
                worker.drain_for_identity_change()
        with closing(sqlite3.connect(self.user)) as db:
            self.assertTrue(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])
        self.online._call.side_effect = original_call
        with self.online._LOCK, self.online._CHARACTER_SELECTION_LOCK:
            self.assertTrue(worker.drain_for_identity_change())
        with closing(sqlite3.connect(self.user)) as db:
            self.assertFalse(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])

    def test_identity_change_fails_closed_for_another_installations_pending_withdrawal(self):
        worker._consent_cycle(worker._context())
        other = str(uuid.uuid4())
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, False)
            db.execute('UPDATE steam_observation_consent_revocations SET installation=?', (other,))
            db.commit()
        self.online._call.reset_mock()
        with self.online._LOCK:
            self.assertFalse(worker.drain_for_identity_change())
        self.online._call.assert_not_called()
        with closing(sqlite3.connect(self.user)) as db:
            self.assertIn(other, consent.pending_installations(db, self.ns))

    def test_conflict_count_is_scoped_and_exposes_only_count(self):
        key = hashlib.sha256(('https://eldenringpvp.com\0' + self.installation).encode()).hexdigest()
        path = self.root / 'steam-observation-sync.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE observation_conflict(origin TEXT,event_id INTEGER,digest TEXT,retry_at REAL)')
            db.executemany('INSERT INTO observation_conflict VALUES(?,?,?,?)',
                           [(key, 1, 'synthetic', 0), (key, 2, 'synthetic', 0), ('other', 3, 'synthetic', 0)])
        with patch.object(runtime_paths, 'data_dir', return_value=self.root):
            self.assertEqual(worker.conflict_count(('https://eldenringpvp.com', self.installation)), 2)
            self.assertIsNone(worker.conflict_count(('https://invalid.example', self.installation)))

    def test_conflict_count_excludes_only_proven_purged_history(self):
        key = hashlib.sha256(('https://eldenringpvp.com\0' + self.installation).encode()).hexdigest()
        history = self.root / 'capture.db'
        state = self.root / 'steam-observation-sync.db'
        with closing(sqlite3.connect(history)) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER,kind TEXT)')
            db.execute('CREATE TABLE history_archive_events(original_id INTEGER,kind TEXT)')
            db.execute("INSERT INTO detection_history VALUES(1,'steam_encounter')")
            db.execute("INSERT INTO history_archive_events VALUES(2,'steam_encounter')")
        with closing(sqlite3.connect(state)) as db, db:
            db.execute('CREATE TABLE observation_conflict(origin TEXT,event_id INTEGER,digest TEXT,retry_at REAL)')
            db.executemany('INSERT INTO observation_conflict VALUES(?,?,?,?)',
                           [(key, ident, 'synthetic', 0) for ident in (1, 2, 3)])
        with patch.object(runtime_paths, 'data_dir', return_value=self.root), \
             patch.object(application.init, 'database_capture', str(history), create=True):
            self.assertEqual(worker.conflict_count(('https://eldenringpvp.com', self.installation)), 2)
        with closing(sqlite3.connect(state)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 3)


if __name__ == '__main__':
    unittest.main()
