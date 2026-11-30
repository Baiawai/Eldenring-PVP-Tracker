import os
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import uuid

from application.tools import prepare_local_test as prep
from application import leaderboard_characters as protocol
from application.leaderboard_namespaces import LeaderboardNamespace, register_namespace


class PrepareLocalTest(unittest.TestCase):
    def test_copies_wal_and_sanitizes_only_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, project, destination = root / 'source', root / 'project', root / 'test'
            source.mkdir()
            for name in ('application', 'static', 'templates', '.venv/Scripts'):
                (project / name).mkdir(parents=True)
            (project / 'ELDENRING_Tracker.py').write_text('', encoding='utf-8')
            (project / 'baia.ico').write_bytes(b'icon')
            (project / '.venv/Scripts/python.exe').write_bytes(b'python')
            (project / 'application/simple_1.jpg').write_bytes(b'private image')
            (project / 'application/ordinary.py').write_text('pass', encoding='utf-8')
            (source / 'data-key.dpapi').write_bytes(b'fixture key')
            (source / 'tracker-errors.log').write_text('private log', encoding='utf-8')
            for name in prep.DATABASES[:4]:
                with prep._db(source / name) as db:
                    db.execute('CREATE TABLE fixture (value TEXT)')
                    db.execute("INSERT INTO fixture VALUES ('preserved')")
            with prep._db(source / 'database_setting.db') as db:
                db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, token TEXT)')
                db.execute("INSERT INTO online_leaderboard VALUES (1, 'secret-token-test')")
                db.execute('CREATE TABLE online_leaderboard_archived_identities (id INTEGER PRIMARY KEY, token BLOB)')
                db.execute("INSERT INTO online_leaderboard_archived_identities VALUES (1, 'archived-token-test')")
                db.execute('CREATE TABLE table_setting (id INTEGER PRIMARY KEY, autoStart INTEGER)')
                db.execute('INSERT INTO table_setting VALUES (1,1)')
            with prep._db(source / 'database_user.db') as db:
                db.execute('CREATE TABLE leaderboard_character_consent (character_id TEXT, allowed INTEGER)')
                db.execute("INSERT INTO leaderboard_character_consent VALUES ('some-character',1)")
                ident = str(uuid.uuid4())
                db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB)')
                db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)', [(ident, mode, b'local-score') for mode in ('Arena', 'Invasion', 'Defense')])
                protocol._schema(db)
                db.execute("INSERT INTO leaderboard_character_protocol VALUES (1,?,'adopted','old-import',X'01','https://production.example','original-id')", (ident,))
                db.execute("INSERT INTO leaderboard_event_outbox VALUES ('event','match',X'41',X'42',X'43')")
                db.execute('CREATE TABLE character_rich_consent (character_id TEXT PRIMARY KEY, allowed INTEGER, server TEXT, token BLOB, delete_pending INTEGER)')
                db.executemany('INSERT INTO character_rich_consent VALUES (?,?,?,?,?)', [
                    (ident, 1, 'https://production.example', b'rich-consent-test', 0),
                    (str(uuid.uuid4()), 0, 'https://production.example', b'pending-consent-test', 1),
                ])
                db.execute('CREATE TABLE character_rich_upload_state (character_id TEXT PRIMARY KEY, pending_payload BLOB)')
                db.execute('INSERT INTO character_rich_upload_state VALUES (?,?)', (ident, b'queued-private-payload-test'))
                db.execute('BEGIN IMMEDIATE') if not db.in_transaction else None
                ns = LeaderboardNamespace.development('http://localhost:8000')
                register_namespace(db, ns)
                for name, value in (('online_leaderboard', b'local-secret-token'),
                                    ('leaderboard_event_outbox', b'local-queued-event'),
                                    ('character_rich_consent', b'local-consent-token')):
                    db.execute('CREATE TABLE ' + ns.quoted(name) + ' (secret BLOB)')
                    db.execute('INSERT INTO ' + ns.quoted(name) + ' VALUES (?)', (value,))
                db.execute('CREATE TABLE ' + ns.quoted('tracker_character_match_state') +
                           ' (active_character_id TEXT)')
                db.execute('INSERT INTO ' + ns.quoted('tracker_character_match_state') + ' VALUES (NULL)')
            with prep._db(source / 'database_setting.db') as db:
                db.execute('CREATE TABLE ' + ns.quoted('online_leaderboard') + ' (secret BLOB)')
                db.execute('INSERT INTO ' + ns.quoted('online_leaderboard') + ' VALUES (?)', (b'local-settings-secret',))
            wal = sqlite3.connect(source / 'database_capture.db')
            try:
                wal.execute('PRAGMA journal_mode=WAL')
                wal.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY)')
                wal.execute('INSERT INTO detection_history VALUES (3)')
                wal.execute('CREATE TABLE history_archive_events (original_id INTEGER)')
                wal.execute('INSERT INTO history_archive_events VALUES (20)')
                wal.execute('CREATE TABLE detection_history_sequence (last_id INTEGER)')
                wal.execute('INSERT INTO detection_history_sequence VALUES (25)')
                wal.commit()
                originals = {path: path.read_bytes() for path in source.iterdir() if path.is_file()}
                with patch.object(prep, '_tracker_listening', return_value=False), \
                     patch.object(protocol, '_encrypt', side_effect=lambda value: value.encode()), \
                     patch.object(protocol.character_stats, 'snapshot', return_value={'Arena': {'combats': 2}}), \
                     patch('application.data_protection.active_data_key', return_value=b'fixture-key'):
                    prep.prepare(source, destination, project)
                self.assertEqual(originals, {path: path.read_bytes() for path in source.iterdir() if path.is_file()})
                data = destination / 'appdata' / prep.FOLDER
                self.assertEqual((data / 'local-test-steam-min-id.txt').read_text(), '25')
                self.assertEqual((data / 'data-key.dpapi').read_bytes(), b'fixture key')
                self.assertFalse((data / 'tracker-errors.log').exists())
                self.assertFalse((destination / 'project/application/simple_1.jpg').exists())
                with prep._db(data / 'database_setting.db') as db:
                    self.assertEqual(db.execute('SELECT * FROM online_leaderboard').fetchall(), [])
                    self.assertEqual(db.execute('SELECT * FROM online_leaderboard_archived_identities').fetchall(), [])
                    self.assertEqual(db.execute('SELECT autoStart FROM table_setting').fetchone()[0], 0)
                    self.assertFalse(any(name.startswith('dev_') for name in prep._tables(db)))
                self.assertNotIn(b'secret-token-test', (data / 'database_setting.db').read_bytes())
                self.assertNotIn(b'archived-token-test', (data / 'database_setting.db').read_bytes())
                with prep._db(data / 'database_user.db') as db:
                    self.assertEqual(db.execute('SELECT * FROM leaderboard_character_consent').fetchall(), [])
                    self.assertEqual(db.execute('SELECT * FROM character_rich_consent').fetchall(), [])
                    self.assertEqual(db.execute('SELECT * FROM character_rich_upload_state').fetchall(), [])
                    self.assertEqual(db.execute('SELECT prior_global FROM leaderboard_character_consent_migration').fetchone()[0], 0)
                    self.assertEqual(db.execute('SELECT phase,server,installation FROM leaderboard_character_protocol').fetchone(), ('pending', None, None))
                    new_import, payload = db.execute('SELECT import_id,payload FROM leaderboard_character_protocol').fetchone()
                    self.assertNotEqual(new_import, 'old-import')
                    self.assertEqual(json.loads(payload)['modes'], {'Arena': {'combats': 2}})
                    self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)
                    self.assertEqual(db.execute('SELECT count(*) FROM tracker_character_stats').fetchone()[0], 3)
                    self.assertFalse(any(name.startswith('dev_') for name in prep._tables(db)))
                    self.assertNotIn('leaderboard_namespace_registry', prep._tables(db))
                for private_value in (b'rich-consent-test', b'pending-consent-test', b'queued-private-payload-test'):
                    self.assertNotIn(private_value, (data / 'database_user.db').read_bytes())
                for private_value in (b'local-secret-token', b'local-queued-event', b'local-consent-token'):
                    self.assertNotIn(private_value, (data / 'database_user.db').read_bytes())
                self.assertNotIn(b'local-settings-secret', (data / 'database_setting.db').read_bytes())
                with prep._db(source / 'database_setting.db') as db:
                    self.assertEqual(db.execute('SELECT token FROM online_leaderboard').fetchone()[0], 'secret-token-test')
                    self.assertEqual(db.execute('SELECT token FROM online_leaderboard_archived_identities').fetchone()[0], 'archived-token-test')
                    self.assertEqual(db.execute('SELECT autoStart FROM table_setting').fetchone()[0], 1)
                with prep._db(source / 'database_user.db') as db:
                    self.assertEqual(db.execute('SELECT phase,server FROM leaderboard_character_protocol').fetchone(), ('adopted', 'https://production.example'))
                    self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 1)
                    self.assertEqual(db.execute('SELECT count(*) FROM character_rich_consent').fetchone()[0], 2)
                    self.assertEqual(db.execute('SELECT pending_payload FROM character_rich_upload_state').fetchone()[0], b'queued-private-payload-test')
                self.assertTrue((data / 'local-test-isolated.marker').is_file())
                launcher = (destination / 'Lancer le test local.bat').read_text(encoding='utf-8')
                self.assertLess(launcher.index('ELDEN_TRACKER_GAME_SAVE_SOURCE'), launcher.index('set "APPDATA='))
            finally:
                wal.close()

    def test_refuses_running_tracker_and_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, project, destination = root / 'source', root / 'project', root / 'out'
            source.mkdir()
            project.mkdir()
            with patch.object(prep, '_tracker_listening', return_value=True):
                with self.assertRaises(ValueError):
                    prep.prepare(source, destination, project)
            self.assertFalse(destination.exists())
            destination.mkdir()
            (destination / 'untouched').write_text('ok')
            with self.assertRaises(ValueError):
                prep.prepare(source, destination, project)
            self.assertTrue((destination / 'untouched').is_file())

    def test_refuses_incomplete_character_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'user.db'
            with prep._db(database) as db:
                db.execute('CREATE TABLE tracker_character_match_state (mode TEXT, active_character_id TEXT)')
                db.execute("INSERT INTO tracker_character_match_state VALUES ('Arena','character')")
            with self.assertRaisesRegex(ValueError, 'combat'):
                prep._clean_user(database)
            with prep._db(database) as db:
                self.assertEqual(db.execute('SELECT active_character_id FROM tracker_character_match_state').fetchone()[0], 'character')

    def test_refuses_scoped_active_match_and_malformed_state_without_deleting_anything(self):
        ns = LeaderboardNamespace.development('http://localhost:8000')
        for table, column in (('tracker_character_match_state', 'active_character_id'),
                              ('leaderboard_event_state', 'active_match')):
            for malformed in (False, True):
                with self.subTest(table=table, malformed=malformed), tempfile.TemporaryDirectory() as tmp:
                    database = Path(tmp) / 'user.db'
                    with prep._db(database) as db:
                        db.execute('CREATE TABLE ' + ns.quoted(table) + ' (' +
                                   ('wrong_column' if malformed else column) + ' TEXT)')
                        db.execute('INSERT INTO ' + ns.quoted(table) + " VALUES ('active')")
                        db.execute('CREATE TABLE ' + ns.quoted('online_leaderboard') + ' (secret TEXT)')
                        db.execute('INSERT INTO ' + ns.quoted('online_leaderboard') + " VALUES ('secret')")
                    original = database.read_bytes()
                    with self.assertRaisesRegex(ValueError, 'combat'):
                        prep._clean_user(database)
                    self.assertEqual(database.read_bytes(), original)

    def test_other_databases_also_remove_scoped_secrets(self):
        ns = LeaderboardNamespace.offline()
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'capture.db'
            with prep._db(database) as db:
                db.execute('CREATE TABLE ' + ns.quoted('leaderboard_event_outbox') + ' (secret BLOB)')
                db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') + ' VALUES (?)', (b'extra-secret',))
                db.execute('CREATE TABLE fixture (value TEXT)')
                db.execute("INSERT INTO fixture VALUES ('preserved')")
            prep._clean_other_database(database)
            self.assertNotIn(b'extra-secret', database.read_bytes())
            with prep._db(database) as db:
                self.assertEqual(prep._tables(db), {'fixture'})
                self.assertEqual(db.execute('SELECT value FROM fixture').fetchone(), ('preserved',))

    def test_preserves_unrelated_development_gameplay_tables(self):
        ns = LeaderboardNamespace.offline()
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'capture.db'
            with prep._db(database) as db:
                db.execute('CREATE TABLE dev_gameplay (value TEXT)')
                db.execute("INSERT INTO dev_gameplay VALUES ('shared gameplay')")
                db.execute('CREATE TABLE "' + ns.prefix + 'gameplay" (value TEXT)')
                db.execute('INSERT INTO "' + ns.prefix + 'gameplay" VALUES (?)', ('other gameplay',))
                db.execute('CREATE TABLE ' + ns.quoted('leaderboard_event_outbox') + ' (secret BLOB)')
            prep._clean_other_database(database)
            with prep._db(database) as db:
                self.assertEqual(db.execute('SELECT value FROM dev_gameplay').fetchone(), ('shared gameplay',))
                self.assertEqual(db.execute('SELECT value FROM "' + ns.prefix + 'gameplay"').fetchone(), ('other gameplay',))
                self.assertNotIn(ns.table('leaderboard_event_outbox'), prep._tables(db))

    def test_refuses_ambiguous_prefixed_network_table_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / 'user.db'
            with prep._db(database) as db:
                db.execute('CREATE TABLE dev_invalid_leaderboard_event_state (active_match TEXT)')
                db.execute("INSERT INTO dev_invalid_leaderboard_event_state VALUES ('unknown')")
            original = database.read_bytes()
            with self.assertRaisesRegex(ValueError, 'ambigu'):
                prep._clean_user(database)
            self.assertEqual(database.read_bytes(), original)

    def test_prepare_with_scoped_active_match_leaves_no_destination_or_source_changes(self):
        ns = LeaderboardNamespace.development('http://localhost:8000')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, project, destination = root / 'source', root / 'project', root / 'destination'
            source.mkdir()
            project.mkdir()
            for name in prep.DATABASES[:4]:
                with prep._db(source / name) as db:
                    db.execute('CREATE TABLE fixture (value TEXT)')
            with prep._db(source / 'database_user.db') as db:
                db.execute('CREATE TABLE ' + ns.quoted('tracker_character_match_state') +
                           ' (active_character_id TEXT)')
                db.execute('INSERT INTO ' + ns.quoted('tracker_character_match_state') + " VALUES ('active')")
            originals = {path: path.read_bytes() for path in source.iterdir() if path.is_file()}
            with patch.object(prep, '_tracker_listening', return_value=False):
                with self.assertRaisesRegex(ValueError, 'combat'):
                    prep.prepare(source, destination, project)
            self.assertFalse(destination.exists())
            self.assertEqual(originals, {path: path.read_bytes() for path in source.iterdir() if path.is_file()})


if __name__ == '__main__':
    unittest.main()
