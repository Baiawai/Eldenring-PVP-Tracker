"""v2 synchronization with simulated transport and temporary databases only."""
import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from application import character_consent, leaderboard_characters as protocol
from application import leaderboard_characters_sync as sync
from application.leaderboard_namespaces import LeaderboardNamespace


class CharacterSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='character-sync-')
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / 'user.db')
        self.first, self.other = str(uuid.uuid4()), str(uuid.uuid4())
        self.steam = '76561197960265730'
        self.modes = {mode: {'combats': 2, 'victory': 1} for mode in ('Arena', 'Invasion', 'Defense')}
        self.patches = [patch.object(protocol, '_encrypt', side_effect=lambda s: s.encode()),
                        patch.object(protocol, '_decrypt', side_effect=lambda b: b),
                        patch.object(protocol.character_stats, 'snapshot', return_value=self.modes),
                        patch.object(sync, '_decrypt', side_effect=lambda b: b),
                        patch.object(sync.character_profiles, 'get_character', side_effect=self.profile),
                        patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value=None)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (self.first, 'associated', self.first))
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.executemany('INSERT INTO tracker_characters VALUES (?)', [(self.first,), (self.other,)])
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)', (self.first,))
            character_consent._schema(db)
            db.executemany('INSERT INTO leaderboard_character_consent(character_id,allowed) VALUES (?,1)',
                           [(self.first,), (self.other,)])
            protocol._schema(db)
            db.execute('INSERT INTO leaderboard_event_outbox VALUES (?,?,?,?,?)', (str(uuid.uuid4()), str(uuid.uuid4()), b'Arena', b'start', b'2026-01-01T00:00:00Z'))
            db.execute('INSERT INTO leaderboard_event_outbox VALUES (?,?,?,?,?)', ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', b'Invasion', b'no_result', b'2026-01-01T00:00:01Z'))
            db.execute('INSERT INTO leaderboard_character_events VALUES (?,?)', ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', self.other))
            db.execute('INSERT INTO leaderboard_character_matches VALUES (?,?,1)', ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', self.other))
            db.execute('CREATE TABLE tracker_character_stats(character_id TEXT, mode TEXT, payload BLOB)')
            db.execute('INSERT INTO tracker_character_stats VALUES (?,?,?)', (self.other, 'Invasion', b'dummy'))
            db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)', [(self.first, mode, b'dummy') for mode in ('Arena', 'Invasion', 'Defense')])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            protocol.stage(db, self.first)
        self.calls = []
        self.fail_adopt = False
        self.fail_events = False
        self.remote_adopted = False
        self.remote_deferred = False
        self.remote_pending = None
        self.advertise_deferred = False
        self.advertise_close = False
        self.fail_close = False
        self.deferred_drains = []
        self.fail_initialize = False
        self.fail_deferred_adopt = False
        self.remote_legacy = self.first
        self.remote_name = 'Test'
        self.remote_prepare_error = None

    def profile(self, path, ident):
        return {'id': ident, 'account_id': self.steam, 'name': 'Test', 'level': 50}

    def ensure_legacy(self, root, token):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM leaderboard_event_outbox WHERE NOT EXISTS (SELECT 1 FROM leaderboard_character_events c WHERE c.event_id=leaderboard_event_outbox.event_id)')
            db.execute('DELETE FROM leaderboard_baseline_events')
            db.execute('UPDATE leaderboard_baseline_state SET complete=1')

    def drain_legacy(self, root, token):
        pass

    def ensure_deferred(self, root, token):
        self.deferred_drains.append('baseline')
        self.ensure_legacy(root, token)

    def drain_deferred(self, root, token):
        self.deferred_drains.append('events')

    def call(self, method, route, payload, token, *, root):
        self.calls.append((method, route, payload))
        if route == 'remote:characters' and method == 'GET':
            result = {'adopted': self.remote_adopted or self.remote_deferred,
                      'characters': [{'uuid': self.remote_legacy, 'legacy': True, 'name': self.remote_name}] if self.remote_adopted else []}
            if self.advertise_deferred:
                result.update(legacy_deferred=self.remote_deferred, legacy_pending_character=self.remote_pending)
            return result
        if route == 'remote:characters_initialize':
            self.remote_deferred = True
            if self.fail_initialize:
                self.fail_initialize = False
                raise URLError('synthetic lost initialization reply')
            return {'initialized':True, 'legacy_deferred':True}
        if route == 'remote:deferred_prepare':
            self.remote_pending = payload['character_id']
            return {'ok':True, 'character_id':payload['character_id']}
        if route == 'remote:deferred_adopt':
            self.remote_deferred = False
            self.remote_pending = None
            self.remote_adopted = True
            if self.fail_deferred_adopt:
                self.fail_deferred_adopt = False
                raise URLError('synthetic lost adoption reply')
            return {'character_id':payload['character_id'], 'adopted':True}
        if route == 'remote:adoption_prepare' and self.remote_prepare_error:
            raise ValueError(self.remote_prepare_error)
        if route == 'remote:adopt':
            self.remote_adopted = True
            if self.fail_adopt:
                self.fail_adopt = False
                raise URLError('synthetic timeout')
            return {'character_id': payload['character_id'], 'adopted': True}
        if route == 'remote:withdrawn_close':
            if self.fail_close:
                self.fail_close = False
                raise URLError('synthetic lost closure reply')
            return {'ok':True}
        if route == 'remote:character_events':
            if self.fail_events:
                self.fail_events = False
                raise URLError('synthetic timeout')
            return {'accepted': [event['event_id'] for event in payload['events']]}
        if route == 'remote:character_baseline':
            return {'import_id': payload['import_id']}
        return {'ok': True}

    def run_sync(self, **kwargs):
        options = dict(call=self.call, allowed=lambda: True, ensure_legacy_baseline=self.ensure_legacy, send_legacy_events=self.drain_legacy,
                       ensure_deferred_baseline=self.ensure_deferred, send_deferred_events=self.drain_deferred)
        options.update(kwargs)
        capabilities = ['character_leaderboard_v2', 'character_legacy_name_guard']
        if self.advertise_deferred:
            capabilities.append('character_deferred_legacy_v1')
        if self.advertise_close:
            capabilities.append('character_withdrawn_match_close_v1')
        return sync.synchronize(self.path, 'https://server.test', 'installation', 'token', self.steam,
                                capabilities, **options)

    def _prepare_local_namespace(self):
        root = 'http://127.0.0.1:8000'
        namespace = LeaderboardNamespace.development(root)
        event_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
        match_id = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            protocol._schema(db, namespace=namespace)
            character_consent.set_decision(db, self.first, True, namespace=namespace)
            character_consent.set_decision(db, self.other, True, namespace=namespace)
            db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)',
                           [(self.other, mode, b'dummy') for mode in ('Arena', 'Defense')])
            payload = {'import_id': str(uuid.uuid4()), 'modes': self.modes}
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_protocol') +
                       "(id,legacy_character_id,phase,import_id,payload) VALUES(1,?,'pending',?,?)",
                       (self.first, payload['import_id'], protocol._encode(payload)))
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_event_outbox') + ' VALUES (?,?,?,?,?)',
                       (event_id, match_id, b'Invasion', b'no_result', b'2026-01-01T00:00:01Z'))
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_events') + ' VALUES (?,?)',
                       (event_id, self.other))
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_matches') + ' VALUES (?,?,1)',
                       (match_id, self.other))
        return root, namespace

    def _local_callbacks(self):
        def baseline(root, token, *, namespace):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE ' + namespace.quoted('leaderboard_baseline_state') + ' SET complete=1')
        def events(root, token, *, namespace):
            pass
        return baseline, events

    def test_local_sync_keeps_same_event_id_in_public_queue_and_consent_separate(self):
        root, namespace = self._prepare_local_namespace()
        baseline, events = self._local_callbacks()
        with closing(sqlite3.connect(self.path)) as db:
            before = db.execute('SELECT event_id FROM leaderboard_event_outbox ORDER BY event_id').fetchall()
            public_protocol = db.execute('SELECT legacy_character_id,phase,server,installation FROM leaderboard_character_protocol').fetchone()
        result = sync.synchronize(self.path, root, 'local-installation', 'local-token', self.steam,
                                  ['character_leaderboard_v2', 'character_legacy_name_guard'],
                                  call=self.call, allowed=lambda: True, ensure_legacy_baseline=baseline,
                                  send_legacy_events=events, namespace=namespace)
        self.assertTrue(result)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT event_id FROM leaderboard_event_outbox ORDER BY event_id').fetchall(), before)
            self.assertEqual(db.execute('SELECT legacy_character_id,phase,server,installation FROM leaderboard_character_protocol').fetchone(), public_protocol)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ' + namespace.quoted('leaderboard_event_outbox')).fetchone()[0], 0)
            self.assertTrue(character_consent.allowed(db, self.other))
            self.assertTrue(character_consent.allowed(db, self.other, namespace=namespace))

    def test_development_scope_rejects_other_origin_and_unscoped_callbacks_before_network(self):
        root, namespace = self._prepare_local_namespace()
        baseline, events = self._local_callbacks()
        options = dict(call=self.call, allowed=lambda: True, ensure_legacy_baseline=baseline,
                       send_legacy_events=events, namespace=namespace)
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            sync.synchronize(self.path, 'http://localhost:8000', 'local-installation', 'token', self.steam,
                             ['character_leaderboard_v2', 'character_legacy_name_guard'], **options)
        options['ensure_legacy_baseline'] = self.ensure_legacy
        with self.assertRaisesRegex(ValueError, 'scoped_callback_required'):
            sync.synchronize(self.path, root, 'local-installation', 'token', self.steam,
                             ['character_leaderboard_v2', 'character_legacy_name_guard'], **options)
        self.assertEqual(self.calls, [])

    def test_development_scope_never_uses_public_character_consent(self):
        root, namespace = self._prepare_local_namespace()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, self.first, False, namespace=namespace)
            character_consent.set_decision(db, self.other, False, namespace=namespace)
            self.assertTrue(character_consent.allowed(db, self.first))
        baseline, events = self._local_callbacks()
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            sync.synchronize(self.path, root, 'local-installation', 'token', self.steam,
                             ['character_leaderboard_v2', 'character_legacy_name_guard'],
                             call=self.call, allowed=lambda: True, ensure_legacy_baseline=baseline,
                             send_legacy_events=events, namespace=namespace)
        self.assertEqual(self.calls, [])

    def test_scoped_refused_legacy_proof_does_not_block_another_allowed_character(self):
        root, namespace = self._prepare_local_namespace()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, self.first, False, namespace=namespace)
            db.execute('UPDATE ' + namespace.quoted('leaderboard_character_protocol') +
                       " SET phase='adopted',server=?,installation=? WHERE id=1",
                       (root, 'local-installation'))
        baseline, events = self._local_callbacks()
        self.remote_adopted = True
        self.remote_name = 'Unrelated legacy name (dev)'
        with patch.object(sync.character_profiles, 'checked_legacy_rename_proof',
                          side_effect=sync.character_profiles.CharacterProfileError('legacy_profile_unreadable')) as proof:
            self.assertTrue(sync.synchronize(self.path, root, 'local-installation', 'token', self.steam,
                            ['character_leaderboard_v2', 'character_legacy_name_guard'], call=self.call,
                            allowed=lambda: True, ensure_legacy_baseline=baseline, send_legacy_events=events,
                            namespace=namespace, development=True))
        proof.assert_not_called()
        updates = [item for item in self.calls if item[0] == 'PUT']
        self.assertEqual([item[1] for item in updates], ['remote:character/' + self.other])

    def test_local_lost_event_ack_retries_same_id_without_touching_public_queue(self):
        root, namespace = self._prepare_local_namespace()
        baseline, events = self._local_callbacks()
        options = dict(call=self.call, allowed=lambda: True, ensure_legacy_baseline=baseline,
                       send_legacy_events=events, namespace=namespace)
        caps = ['character_leaderboard_v2', 'character_legacy_name_guard']
        self.fail_events = True
        with self.assertRaises(URLError):
            sync.synchronize(self.path, root, 'local-installation', 'token', self.steam, caps, **options)
        with closing(sqlite3.connect(self.path)) as db:
            public_before = db.execute('SELECT event_id FROM leaderboard_event_outbox ORDER BY event_id').fetchall()
            local_before = db.execute('SELECT event_id FROM ' + namespace.quoted('leaderboard_event_outbox')).fetchall()
            import_before = db.execute('SELECT import_id FROM ' + namespace.quoted('leaderboard_character_baselines') +
                                       ' WHERE character_id=?', (self.other,)).fetchone()[0]
        self.assertEqual(local_before, [('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',)])
        self.assertTrue(sync.synchronize(self.path, root, 'local-installation', 'token', self.steam, caps, **options))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT event_id FROM leaderboard_event_outbox ORDER BY event_id').fetchall(), public_before)
            self.assertFalse(db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_event_outbox')).fetchone())
        sent = [call[2]['events'][0]['event_id'] for call in self.calls if call[1] == 'remote:character_events']
        self.assertEqual(sent, [local_before[0][0], local_before[0][0]])
        imports = [call[2]['import_id'] for call in self.calls if call[1] == 'remote:character_baseline' and call[2]['character_id'] == self.other]
        self.assertEqual(imports, [import_before])

    def test_transitions_and_imports_offline_character_once(self):
        self.assertTrue(self.run_sync())
        self.assertEqual([c[1] for c in self.calls[:3]], ['remote:characters', 'remote:adoption_prepare', 'remote:adopt'])
        self.assertEqual({c[1] for c in self.calls if c[0] == 'PUT'},
                         {'remote:character/' + self.first, 'remote:character/' + self.other})
        self.assertEqual(sum(c[1] == 'remote:character_baseline' for c in self.calls), 2)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(protocol.state(db)['phase'], 'adopted')
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)
        self.calls.clear()
        self.assertTrue(self.run_sync())
        self.assertFalse(any(c[1] == 'remote:character_baseline' for c in self.calls))

    def test_denied_character_is_not_published_or_sent(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.other,))
        avatar_calls = []
        self.assertTrue(self.run_sync(character_avatar=lambda path, ident: avatar_calls.append(ident)))
        self.assertEqual(avatar_calls, [self.first])
        self.assertEqual({call[1] for call in self.calls if call[0] == 'PUT'}, {'remote:character/' + self.first})
        self.assertFalse(any(call[1] == 'remote:character_events' and
                             any(event['character_id'] == self.other for event in call[2]['events'])
                             for call in self.calls))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_character_events WHERE character_id=?', (self.other,)).fetchone()[0], 1)

    def test_denied_historical_profile_blocks_adoption_without_network(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        with self.assertRaisesRegex(ValueError, 'legacy_character_consent_required'):
            self.run_sync()
        self.assertEqual(self.calls, [])

    def test_denied_previously_adopted_legacy_rename_does_not_block_another_character(self):
        self.run_sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        self.remote_name = 'Previously published name'
        self.calls.clear()
        self.assertTrue(self.run_sync())
        self.assertEqual({c[1] for c in self.calls if c[0] == 'PUT'}, {'remote:character/' + self.other})

    def test_no_authorized_character_stops_before_network(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0')
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            self.run_sync()
        self.assertEqual(self.calls, [])

    def test_deferred_initialization_then_explicit_legacy_adoption(self):
        self.advertise_deferred = True
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        self.assertTrue(self.run_sync())
        self.assertEqual([c[1] for c in self.calls[:2]], ['remote:characters', 'remote:characters_initialize'])
        self.assertEqual({c[1] for c in self.calls if c[0] == 'PUT'}, {'remote:character/' + self.other})
        self.assertFalse(any('legacy' in call[1] or 'adopt' in call[1] for call in self.calls))
        self.assertEqual(self.deferred_drains, [])
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(protocol.state(db)['phase'], 'pending')
            self.assertEqual(db.execute('SELECT server,installation FROM leaderboard_character_deferred_state').fetchone(),
                             ('https://server.test', 'installation'))
            db.execute('UPDATE leaderboard_character_consent SET allowed=1 WHERE character_id=?', (self.first,))
        self.calls.clear()
        self.assertTrue(self.run_sync())
        self.assertEqual(self.deferred_drains, ['baseline','events'])
        self.assertTrue(any(c[1] == 'remote:deferred_prepare' for c in self.calls))
        self.assertTrue(any(c[1] == 'remote:deferred_adopt' for c in self.calls))
        self.assertFalse(any(c[1] in ('remote:adoption_prepare','remote:adopt') for c in self.calls))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(protocol.state(db)['phase'], 'adopted')
            self.assertFalse(db.execute('SELECT 1 FROM leaderboard_character_deferred_state').fetchone())

    def test_lost_initialization_reply_recovers_without_sending_legacy(self):
        self.advertise_deferred = True
        self.fail_initialize = True
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        with self.assertRaises(URLError):
            self.run_sync()
        self.calls.clear()
        self.assertTrue(self.run_sync())
        self.assertFalse(any('adopt' in call[1] or 'legacy' in call[1] for call in self.calls))
        self.assertEqual({c[1] for c in self.calls if c[0] == 'PUT'}, {'remote:character/' + self.other})

    def test_lost_deferred_adoption_reply_reconciles_idempotently(self):
        self.advertise_deferred = True
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        self.run_sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=1 WHERE character_id=?', (self.first,))
        self.fail_deferred_adopt = True
        with self.assertRaises(URLError):
            self.run_sync()
        self.calls.clear()
        self.assertTrue(self.run_sync())
        self.assertFalse(any('adopt-deferred' in c[1] for c in self.calls))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(protocol.state(db)['phase'], 'adopted')

    def test_revoked_queued_events_remain_local_after_reacceptance(self):
        event_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, self.other, False)
            character_consent.set_decision(db, self.other, True)
            db.commit()
        self.assertTrue(self.run_sync())
        self.assertFalse(any(call[1] == 'remote:character_events' and
                             any(item['event_id'] == event_id for item in call[2]['events'])
                             for call in self.calls))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertTrue(db.execute('SELECT 1 FROM leaderboard_event_outbox WHERE event_id=?', (event_id,)).fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM leaderboard_character_baseline_events WHERE event_id=?', (event_id,)).fetchone())

    def test_withdrawal_during_avatar_preparation_prevents_profile_upload(self):
        self.run_sync()
        self.calls.clear()
        def avatar(path, ident):
            if ident == self.first:
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (ident,))
            return 'data:image/jpeg;base64,c3ludGhldGlj'
        with self.assertRaisesRegex(ValueError, 'event_consent_required'):
            self.run_sync(character_avatar=avatar)
        self.assertFalse(any(call[0] == 'PUT' and call[1].endswith(self.first) for call in self.calls))

    def test_network_failure_after_adoption_request_retries_same_identity(self):
        self.fail_adopt = True
        with self.assertRaises(URLError):
            self.run_sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(protocol.state(db)['phase'], 'pending')
        self.assertTrue(self.run_sync())
        adopts = [c[2] for c in self.calls if c[1] == 'remote:adopt']
        self.assertEqual(adopts, [{'character_id': self.first, 'name': 'Test'}])

    def test_mismatching_remote_name_blocks_before_any_legacy_upload(self):
        self.remote_prepare_error = 'legacy_remote_name_mismatch'
        avatar_calls = []
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            self.run_sync(character_avatar=lambda path, ident: avatar_calls.append(ident))
        self.assertEqual([c[1] for c in self.calls], ['remote:characters', 'remote:adoption_prepare'])
        self.assertEqual(avatar_calls, [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(protocol.state(db)['phase'], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 2)

    def test_development_compares_the_same_published_suffix_as_legacy(self):
        self.assertTrue(self.run_sync(development=True))
        prepare = next(call[2] for call in self.calls if call[1] == 'remote:adoption_prepare')
        adopt = next(call[2] for call in self.calls if call[1] == 'remote:adopt')
        self.assertEqual(prepare['name'], 'Test (dev)')
        self.assertEqual(adopt['name'], 'Test (dev)')

    def test_character_avatar_is_sent_only_for_its_own_profile_and_never_cleared_if_missing(self):
        image = 'data:image/jpeg;base64,c3ludGhldGlj'
        self.assertTrue(self.run_sync(character_avatar=lambda path, ident: image if ident == self.first else None))
        profiles = {call[1]: call[2] for call in self.calls if call[0] == 'PUT'}
        self.assertEqual(profiles['remote:character/' + self.first]['avatar'], image)
        self.assertNotIn('avatar', profiles['remote:character/' + self.other])

    def test_consent_withdrawn_while_preparing_avatar_prevents_sending_it(self):
        allowed = [True]
        def avatar(path, ident):
            allowed[0] = False
            return 'data:image/jpeg;base64,c3ludGhldGlj'
        with self.assertRaisesRegex(ValueError, 'event_consent_required'):
            self.run_sync(allowed=lambda: allowed[0], character_avatar=avatar)
        self.assertFalse(any(call[0] == 'PUT' for call in self.calls))

    def test_event_timeout_keeps_original_id_and_frozen_baseline_for_retry(self):
        self.fail_events = True
        with self.assertRaises(URLError):
            self.run_sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            pending = db.execute('SELECT o.event_id FROM leaderboard_event_outbox o JOIN leaderboard_character_events c ON c.event_id=o.event_id WHERE c.character_id=?', (self.other,)).fetchall()
            initial = db.execute('SELECT import_id FROM leaderboard_character_baselines WHERE character_id=?', (self.other,)).fetchone()[0]
        self.assertEqual(pending, [('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',)])
        self.assertTrue(self.run_sync())
        imports = [c[2]['import_id'] for c in self.calls if c[1] == 'remote:character_baseline' and c[2]['character_id'] == self.other]
        self.assertEqual(imports, [initial])
        sent = [c[2]['events'][0]['event_id'] for c in self.calls if c[1] == 'remote:character_events']
        self.assertEqual(sent, [pending[0][0], pending[0][0]])

    def test_withdrawn_character_match_closes_only_after_reconsent_and_retries_lost_ack(self):
        self.run_sync()
        match = str(uuid.uuid4())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.record_submitted_starts(db, self.other, 'character', [{'kind':'start', 'match_id':match}])
            character_consent.set_decision(db, self.other, False)
        self.calls.clear()
        self.run_sync()
        self.assertFalse(any(c[1] == 'remote:withdrawn_close' for c in self.calls))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, self.other, True)
        with self.assertRaisesRegex(ValueError, 'server_update_required'):
            self.run_sync()
        self.advertise_close = True
        self.fail_close = True
        with self.assertRaises(URLError):
            self.run_sync()
        self.run_sync()
        closures = [c[2] for c in self.calls if c[1] == 'remote:withdrawn_close']
        self.assertEqual(closures, [{'character_id':self.other, 'source':'character', 'match_ids':[match]}] * 2)
        self.assertEqual(sync._withdrawn_matches(self.path, self.other, 'character'), [])

    def test_withdrawn_legacy_match_closes_after_deferred_prepare_before_adoption(self):
        match = str(uuid.uuid4())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.record_submitted_starts(db, self.first, 'deferred_legacy', [{'kind':'start', 'match_id':match}])
            character_consent.set_decision(db, self.first, False)
            character_consent.set_decision(db, self.first, True)
        with self.assertRaisesRegex(ValueError, 'server_update_required'):
            self.run_sync()
        self.advertise_deferred = self.advertise_close = True
        self.calls.clear()
        self.assertTrue(self.run_sync())
        routes = [c[1] for c in self.calls]
        self.assertLess(routes.index('remote:deferred_prepare'), routes.index('remote:withdrawn_close'))
        self.assertLess(routes.index('remote:withdrawn_close'), routes.index('remote:deferred_adopt'))
        payload = next(c[2] for c in self.calls if c[1] == 'remote:withdrawn_close')
        self.assertEqual(payload, {'character_id':self.first, 'source':'deferred_legacy', 'match_ids':[match]})

    def test_no_capability_or_wrong_steam_account_never_transmits_or_deletes(self):
        with self.assertRaisesRegex(ValueError, 'server_update_required'):
            sync.synchronize(self.path, 'https://server.test', 'installation', 'token', self.steam, [],
                             call=self.call, allowed=lambda: True, ensure_legacy_baseline=self.ensure_legacy, send_legacy_events=self.drain_legacy)
        with self.assertRaisesRegex(ValueError, 'character_account_mismatch'):
            sync.synchronize(self.path, 'https://server.test', 'installation', 'token', '76561197960265731', ['character_leaderboard_v2', 'character_legacy_name_guard'],
                             call=self.call, allowed=lambda: True, ensure_legacy_baseline=self.ensure_legacy, send_legacy_events=self.drain_legacy)
        self.assertEqual(self.calls, [])
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(protocol.state(db)['phase'], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 2)

    def test_recovered_server_with_different_legacy_id_never_reassigns_data(self):
        self.remote_adopted = True
        self.remote_legacy = str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            self.run_sync()
        self.assertEqual([item[1] for item in self.calls], ['remote:characters'])
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(protocol.state(db)['phase'], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 2)

    def test_already_adopted_server_name_mismatch_blocks_before_any_update(self):
        self.remote_adopted = True
        self.remote_name = 'Another character'
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            self.run_sync()
        self.assertEqual([item[1] for item in self.calls], ['remote:characters'])

    def test_confirmed_legacy_rename_updates_only_the_existing_adopted_character(self):
        self.run_sync()
        self.calls.clear()
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'New name'
            return value
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}) as proof:
            self.assertTrue(self.run_sync())
        proof.assert_called_once_with(self.path, self.first, self.steam, 'New name')
        updates = [item for item in self.calls if item[0] == 'PUT' and item[1] == 'remote:character/' + self.first]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][2]['name'], 'New name')
        self.assertFalse(any('adopt' in item[1] for item in self.calls))
        # After an acknowledgement was lost, the current name is already on
        # the server and the ordinary idempotent path needs no old-name proof.
        self.remote_name = 'New name'
        self.calls.clear()
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}) as proof:
            self.assertTrue(self.run_sync())
        proof.assert_called_once_with(self.path, self.first, self.steam, 'New name')

    def test_confirmed_rename_requires_exact_remote_reference_and_bound_origin(self):
        self.run_sync()
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'New name'
            return value
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed):
            for reference in (None, 'Another name'):
                with self.subTest(reference=reference):
                    self.calls.clear()
                    marker = None if reference is None else {'legacy_name': reference, 'previous_names': ()}
                    with patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value=marker):
                        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
                            self.run_sync()
                    self.assertEqual([item[1] for item in self.calls], ['remote:characters'])
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE leaderboard_character_protocol SET server='https://other.test'")
            self.calls.clear()
            with patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}) as proof:
                with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                    self.run_sync()
            self.assertEqual(self.calls, [])
            proof.assert_not_called()

    def test_confirmed_rename_never_bypasses_the_pending_adoption_guard(self):
        self.remote_adopted = True
        self.remote_name = 'Previous name'
        with patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Previous name','previous_names':()}) as proof:
            with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                self.run_sync()
        proof.assert_called_once_with(self.path, self.first, self.steam, 'Test')
        self.assertEqual([item[1] for item in self.calls], ['remote:characters'])

    def test_initial_rename_adopts_only_under_the_confirmed_old_name_then_updates_new_name(self):
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'New name'
            return value
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}):
            self.assertTrue(self.run_sync())
        self.assertEqual(next(item[2] for item in self.calls if item[1] == 'remote:adoption_prepare'), {'name': 'Test'})
        self.assertEqual(next(item[2] for item in self.calls if item[1] == 'remote:adopt'),
                         {'character_id': self.first, 'name': 'Test'})
        update = next(item for item in self.calls if item[0] == 'PUT' and item[1] == 'remote:character/' + self.first)
        self.assertEqual(update[2]['name'], 'New name')

    def test_initial_rename_recovers_lost_adoption_ack_without_reimport(self):
        self.fail_adopt = True
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'New name'
            return value
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}):
            with self.assertRaises(URLError):
                self.run_sync()
            self.calls.clear()
            self.assertTrue(self.run_sync())
        self.assertFalse(any('adopt' in item[1] for item in self.calls))
        self.assertTrue(any(item[0] == 'PUT' and item[1] == 'remote:character/' + self.first for item in self.calls))

    def test_confirmed_rename_uses_the_development_suffix_for_remote_proof(self):
        self.run_sync()
        self.remote_name = 'Test (dev)'
        self.calls.clear()
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'New name'
            return value
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value={'legacy_name':'Test','previous_names':()}):
            self.assertTrue(self.run_sync(development=True))
        update = next(item for item in self.calls if item[0] == 'PUT' and item[1] == 'remote:character/' + self.first)
        self.assertEqual(update[2]['name'], 'New name (dev)')

    def test_successive_confirmed_names_allow_old_or_intermediate_remote_name(self):
        self.run_sync()
        def renamed(path, ident):
            value = self.profile(path, ident)
            if ident == self.first:
                value['name'] = 'Name C'
            return value
        proof = {'legacy_name': 'Test', 'previous_names': ('Name B',)}
        with patch.object(sync.character_profiles, 'get_character', side_effect=renamed), \
             patch.object(sync.character_profiles, 'checked_legacy_rename_proof', return_value=proof):
            for remote in ('Test', 'Name B'):
                with self.subTest(remote=remote):
                    self.remote_name = remote
                    self.calls.clear()
                    self.assertTrue(self.run_sync())
                    update = next(item for item in self.calls if item[0] == 'PUT' and item[1] == 'remote:character/' + self.first)
                    self.assertEqual(update[2]['name'], 'Name C')
            self.remote_name = 'Unconfirmed name'
            self.calls.clear()
            with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
                self.run_sync()
            self.assertFalse(any(item[0] == 'PUT' for item in self.calls))

    def test_invalid_rename_proof_blocks_even_when_remote_name_already_matches(self):
        self.run_sync()
        self.calls.clear()
        with patch.object(sync.character_profiles, 'checked_legacy_rename_proof',
                          side_effect=sync.character_profiles.CharacterProfileError('legacy_profile_unreadable')):
            with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                self.run_sync()
        self.assertEqual(self.calls, [])

    def test_invalid_refused_legacy_proof_does_not_block_another_allowed_character(self):
        self.run_sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_consent SET allowed=0 WHERE character_id=?', (self.first,))
        self.calls.clear()
        with patch.object(sync.character_profiles, 'checked_legacy_rename_proof',
                          side_effect=sync.character_profiles.CharacterProfileError('legacy_profile_unreadable')) as proof:
            self.assertTrue(self.run_sync())
        proof.assert_not_called()
        self.assertEqual({item[1] for item in self.calls if item[0] == 'PUT'}, {'remote:character/' + self.other})

    def test_already_adopted_missing_remote_name_blocks_before_any_update(self):
        self.remote_adopted = True
        self.remote_name = None
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_missing'):
            self.run_sync()
        self.assertEqual([item[1] for item in self.calls], ['remote:characters'])


if __name__ == '__main__':
    unittest.main()
