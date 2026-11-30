"""Exercise scoped online settings using only synthetic SQLite files."""
from service_contract_fixture import contract_patch
_service_contract_patch = contract_patch()
_service_contract_patch.start()
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flask import Flask
app = Flask(__name__)

from application import online_leaderboard as online
from application import character_consent, character_enriched_export, character_enriched_sync, character_rich_consent, leaderboard_characters
from application.leaderboard_namespaces import LeaderboardNamespace


class OnlineOriginScopingTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='online-origin-')
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.settings = str(root / 'settings.db')
        self.user = str(root / 'user.db')
        with closing(sqlite3.connect(self.user)):
            pass
        self.prod = LeaderboardNamespace.production()
        self.local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other = LeaderboardNamespace.development('http://localhost:8000')
        for name, value in (('database_setting', self.settings), ('database_user', self.user)):
            p = patch.object(online.init, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(online, 'active_namespace', return_value=self.local)
        p.start()
        self.addCleanup(p.stop)
        with closing(online._db(namespace=self.prod)) as db, db:
            db.execute("UPDATE online_leaderboard SET enabled=1,uuid='public-id',token=X'01',server_url='https://eldenringpvp.com',event_permission=1 WHERE id=1")

    def test_dev_identity_is_in_user_db_and_settings_connection_is_read_only(self):
        with closing(online._db(namespace=self.local)) as db:
            self.assertEqual(online._settings(namespace=self.local, connection=db), (False, None, None, False, None))
            db.execute('BEGIN IMMEDIATE')
            before = db.total_changes
            self.assertEqual(online.settings_on_connection(db, namespace=self.local), (False, None, None, False, None))
            self.assertEqual(db.total_changes, before)
            db.rollback()
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertEqual(db.execute('SELECT uuid,server_url FROM online_leaderboard').fetchone(), ('public-id', 'https://eldenringpvp.com'))
        with closing(sqlite3.connect(self.user)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='online_leaderboard'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (self.local.table('online_leaderboard'),)).fetchone())

    def test_enriched_publication_does_not_block_its_own_consent_reads(self):
        ident = '123e4567-e89b-42d3-a456-426614174000'
        installation = 'fictional-installation'
        for journal in ('DELETE', 'WAL'):
            with self.subTest(journal=journal):
                with closing(online._db(namespace=self.local)) as db, db:
                    db.execute('UPDATE ' + self.local.quoted('online_leaderboard') + ' SET enabled=1,event_permission=1 WHERE id=1')
                    db.execute('CREATE TABLE IF NOT EXISTS tracker_characters (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
                    db.execute('INSERT OR REPLACE INTO tracker_characters VALUES (?,?)', (ident, b'fictional'))
                    character_consent.set_decision(db, ident, True, namespace=self.local)
                    character_rich_consent.set_decision(db, ident, True, self.local.origin, installation,
                                                        namespace=self.local, encrypt=lambda value: value.encode('ascii'))
                with closing(sqlite3.connect(self.user)) as db:
                    self.assertEqual(db.execute('PRAGMA journal_mode=' + journal).fetchone()[0].upper(), journal)
                sent = []
                def send(method, route, payload, token, *, root):
                    sent.append(method)
                    return {'ok': True}
                def permitted():
                    enabled, _, _, pending, _ = online._settings(namespace=self.local)
                    return enabled and not pending and online._event_permission(namespace=self.local)
                # A regression should fail promptly, not wait the production 10 seconds.
                connect = sqlite3.connect
                def short_connect(*args, **kwargs):
                    kwargs['timeout'] = 0.2
                    return connect(*args, **kwargs)
                with patch.object(sqlite3, 'connect', side_effect=short_connect), \
                     patch.object(character_enriched_export, '_configured_origin', return_value=self.local.origin), \
                     patch.object(character_enriched_export.character_profiles, '_decode', return_value={'level': 45}):
                    confirmed = character_enriched_sync.publish(
                        self.user, self.local.origin, installation, 'fixture', ['character_enriched_profile_v1'],
                        namespace=self.local, send=send, decrypt=lambda value: value,
                        encrypt=lambda value: value.encode('utf-8'), permitted=permitted)
                self.assertEqual(confirmed, [ident])
                self.assertIn('POST', sent)
                if journal == 'DELETE':
                    self.assertIn('PUT', sent)
                    with closing(sqlite3.connect(self.user)) as db:
                        pending, digest = db.execute('SELECT pending_payload,confirmed_digest FROM ' +
                            self.local.quoted('character_rich_upload_state') + ' WHERE character_id=?', (ident,)).fetchone()
                    self.assertIsNone(pending)
                    self.assertTrue(digest)
                with closing(sqlite3.connect(self.user)) as db, db:
                    db.execute('UPDATE ' + self.local.quoted('online_leaderboard') + ' SET event_permission=0 WHERE id=1')
                sent.clear()
                self.assertEqual(character_enriched_sync.publish(
                    self.user, self.local.origin, installation, 'fixture', ['character_enriched_profile_v1'],
                    namespace=self.local, send=send, decrypt=lambda value: value,
                    encrypt=lambda value: value.encode('utf-8'), permitted=permitted), [])
                self.assertEqual(sent, [])

    def test_initialization_and_migration_are_safe_for_concurrent_readers(self):
        table = self.local.quoted('online_leaderboard')
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE ' + table + ' (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0, uuid TEXT, token BLOB)')
            db.execute("INSERT INTO " + table + " (id,enabled,uuid) VALUES (1,1,'legacy-id')")
        def read_settings(_):
            with closing(online._db(namespace=self.local)) as db:
                return online.settings_on_connection(db, namespace=self.local)
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(read_settings, range(24)))
        self.assertTrue(all(row[:2] == (True, 'legacy-id') for row in results))
        with closing(sqlite3.connect(self.user)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 1)
            db.execute('DELETE FROM ' + table)
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(read_settings, range(24)))
        self.assertTrue(all(row == (False, None, None, False, None) for row in results))
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 1)

    def test_status_exposes_only_the_fixed_origin(self):
        for namespace in (self.prod, self.local, LeaderboardNamespace.offline()):
            with self.subTest(origin=namespace.origin), \
                 patch.object(online, 'active_namespace', return_value=namespace), app.test_request_context():
                response = online.online_leaderboard_status().get_json()
                self.assertEqual(response, {'state': online._STATUS['state'], 'namespace_origin': namespace.origin})

    def test_changed_configuration_is_rejected_before_any_transport(self):
        with patch.object(online, '_base_url', return_value=self.other.origin), patch.object(online, 'build_opener') as opener:
            with self.assertRaisesRegex(RuntimeError, 'server_changed'):
                online._call('GET', 'remote:steam_status', token='local-secret', root=self.other.origin)
            with self.assertRaisesRegex(RuntimeError, 'server_changed'):
                online._call('GET', 'remote:steam_status', token='local-secret', root=self.local.origin)
            opener.assert_not_called()
        with patch.object(online, '_call') as call:
            with self.assertRaisesRegex(RuntimeError, 'server_changed'):
                online._stored_token(self.other.origin, namespace=self.local)
            call.assert_not_called()

    def test_missing_shared_character_database_is_never_created_by_dev_identity(self):
        Path(self.user).unlink()
        with self.assertRaises(sqlite3.OperationalError):
            online._db(namespace=self.local)
        self.assertFalse(Path(self.user).exists())
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertEqual(db.execute('SELECT uuid FROM online_leaderboard').fetchone(), ('public-id',))

    def test_disable_local_queues_only_local_rich_withdrawals(self):
        with closing(online._db(namespace=self.local)) as db, db:
            db.execute('UPDATE ' + self.local.quoted('online_leaderboard') + ' SET enabled=1 WHERE id=1')
            for ns in (self.local, self.prod):
                db.execute('CREATE TABLE ' + ns.quoted('character_rich_consent') + ' (allowed INTEGER, delete_pending INTEGER)')
                db.execute('INSERT INTO ' + ns.quoted('character_rich_consent') + ' VALUES (1,0)')
        with patch.object(online, 'start_sync', return_value='pending'):
            with app.test_request_context('/online-leaderboard/settings', method='POST', json={'enabled': False, 'remove': False}):
                response = online._online_leaderboard_settings_impl()
                self.assertEqual(response.status_code, 200)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute('SELECT allowed,delete_pending FROM ' + self.local.quoted('character_rich_consent')).fetchone(), (0, 1))
            self.assertEqual(db.execute('SELECT allowed,delete_pending FROM character_rich_consent').fetchone(), (1, 0))
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertEqual(db.execute('SELECT enabled,uuid FROM online_leaderboard').fetchone(), (1, 'public-id'))

    def test_offline_namespace_never_authorizes_requests_or_event_sharing(self):
        offline = LeaderboardNamespace.offline()
        with patch.object(online, 'active_namespace', return_value=offline), patch.object(online, '_base_url', return_value=self.local.origin), patch.object(online, 'build_opener') as opener:
            self.assertFalse(online._event_permission(namespace=offline))
            with self.assertRaisesRegex(RuntimeError, 'not_configured'):
                online._call('GET', 'remote:steam_status', root=self.local.origin)
            opener.assert_not_called()

    def test_offline_worker_and_settings_never_create_network_tables(self):
        offline = LeaderboardNamespace.offline()
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('CREATE TABLE shared_scores (value TEXT)')
            db.execute("INSERT INTO shared_scores VALUES ('preserved')")
            db.commit()
        before = Path(self.user).read_bytes()
        with patch.object(online, 'active_namespace', return_value=offline), \
             patch.object(online, '_base_url', return_value=self.local.origin), \
             patch.object(online, 'build_opener') as opener, \
             patch.object(online.threading, 'Thread') as thread:
            self.assertEqual(online._sync_impl(), 'not_configured')
            self.assertEqual(online.start_sync(), 'not_configured')
            online.start_periodic_sync()
            thread.assert_not_called()
            with app.test_request_context('/online-leaderboard/settings', method='GET'):
                value = online._online_leaderboard_settings_impl().get_json()
                self.assertFalse(value['enabled'])
                self.assertFalse(value['configured'])
            with app.test_request_context('/online-leaderboard/settings', method='POST', json={'enabled': False, 'remove': False}):
                response, status = online._online_leaderboard_settings_impl()
                self.assertEqual(status, 409)
                self.assertEqual(response.get_json()['error'], 'not_configured')
            opener.assert_not_called()
        self.assertEqual(Path(self.user).read_bytes(), before)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [('shared_scores',)])

    def test_local_settings_activation_and_registration_never_use_public_token(self):
        with patch.object(online, '_base_url', return_value=self.local.origin):
            with app.test_request_context('/online-leaderboard/settings', method='POST', json={
                    'enabled': True, 'consent': True, 'event_consent': True, 'language_consent': False}):
                response = online._online_leaderboard_settings_impl()
                self.assertEqual(response.status_code, 200)
            sent = []
            def fake_server(method, route, payload=None, token=None, *, root=None, **kwargs):
                sent.append((method, route, payload, token, root))
                self.assertEqual(root, self.local.origin)
                self.assertIsNone(token)
                return {'uuid': payload['uuid'], 'token': 'local-token'}
            with patch.object(online, '_call', side_effect=fake_server), \
                 patch.object(online.win32crypt, 'CryptProtectData', return_value=b'local-cipher'):
                self.assertEqual(online._credentials(self.local.origin), 'local-token')
            self.assertEqual(len(sent), 1)
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertEqual(db.execute('SELECT uuid,token,server_url FROM online_leaderboard').fetchone(),
                             ('public-id', b'\x01', 'https://eldenringpvp.com'))

    def test_local_acknowledgement_deletes_only_local_outbox(self):
        ident = '123e4567-e89b-42d3-a456-426614174000'
        event_id = '123e4567-e89b-42d3-a456-426614174001'
        match_id = '123e4567-e89b-42d3-a456-426614174002'
        with closing(online._db(namespace=self.local)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (ident, b'profile'))
            character_consent.set_decision(db, ident, True, namespace=self.local)
            for ns, mode in ((self.prod, b'Defense'), (self.local, b'Arena')):
                leaderboard_characters._schema(db, namespace=ns)
                db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') +
                           " VALUES(1,?,'adopted','import',X'01',?,?)", (ident, ns.origin or 'https://eldenringpvp.com', 'installation'))
                db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') +
                           ' VALUES (?,?,?,?,?)', (event_id, match_id, mode, b'start', b'2026-01-01T00:00:00Z'))
                db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_legacy_events') + ' VALUES (?)', (event_id,))
            db.execute('UPDATE ' + self.local.quoted('online_leaderboard') + ' SET enabled=1,event_permission=1 WHERE id=1')
        def fake_server(method, route, payload=None, token=None, *, root=None, **kwargs):
            self.assertEqual((root, token), (self.local.origin, 'local-token'))
            self.assertEqual(payload['events'][0]['mode'], 'Arena')
            return {'accepted': [event_id]}
        with patch.object(online, '_call', side_effect=fake_server), patch.object(online, 'decrypt_value', side_effect=lambda value: value):
            online._send_events(self.local.origin, 'local-token', namespace=self.local)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [(event_id,)])
            self.assertEqual(db.execute('SELECT event_id FROM ' + self.local.quoted('leaderboard_event_outbox')).fetchall(), [])

    def test_local_withdrawal_keeps_public_identity_and_queue(self):
        with closing(online._db(namespace=self.local)) as db, db:
            db.execute('UPDATE ' + self.local.quoted('online_leaderboard') +
                       " SET enabled=0,uuid='local-id',token=X'02',server_url=?,delete_pending=1 WHERE id=1", (self.local.origin,))
            for ns in (self.prod, self.local):
                leaderboard_characters._schema(db, namespace=ns)
                db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') + " VALUES ('event','match',X'01',X'02',X'03')")
        calls = []
        def fake_server(method, route, payload=None, token=None, *, root=None, **kwargs):
            calls.append((method, route, token, root))
            return {'ok': True}
        with patch.object(online, '_base_url', return_value=self.local.origin), \
             patch.object(online, '_call', side_effect=fake_server), \
             patch.object(online.win32crypt, 'CryptUnprotectData', return_value=(None, b'local-token')):
            self.assertEqual(online._sync_impl(), 'deleted')
        self.assertEqual(calls, [('DELETE', 'remote:profile', 'local-token', self.local.origin)])
        with closing(sqlite3.connect(self.user)) as db:
            self.assertEqual(db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('event',)])
            self.assertEqual(db.execute('SELECT event_id FROM ' + self.local.quoted('leaderboard_event_outbox')).fetchall(), [])
            self.assertIsNone(db.execute('SELECT token FROM ' + self.local.quoted('online_leaderboard')).fetchone()[0])
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertEqual(db.execute('SELECT uuid,token FROM online_leaderboard').fetchone(), ('public-id', b'\x01'))


if __name__ == '__main__':
    unittest.main()
