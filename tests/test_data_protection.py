import hashlib
import errno
import hmac
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken

from application import data_protection as protection
from application import runtime_paths
from application import secur
from application.leaderboard_namespaces import LeaderboardNamespace


class DataProtectionTests(unittest.TestCase):
    def test_namespaced_ranking_fields_are_reencrypted_for_each_origin(self):
        with tempfile.TemporaryDirectory(prefix='tracker-origin-key-') as temporary:
            path = Path(temporary) / 'copy.db'
            legacy = Fernet(protection.LEGACY_KEY)
            key = Fernet.generate_key()
            namespaces = [LeaderboardNamespace.development('http://127.0.0.1:8000'),
                          LeaderboardNamespace.development('http://127.0.0.1:8001')]
            with closing(sqlite3.connect(path)) as db, db:
                for ns in namespaces:
                    events = ns.quoted('leaderboard_event_outbox')
                    consent = ns.quoted('character_rich_consent')
                    queue = ns.quoted('character_rich_upload_state')
                    db.execute(f'CREATE TABLE {events} (mode BLOB, kind BLOB, occurred_at BLOB)')
                    db.execute(f'INSERT INTO {events} VALUES (?,?,?)',
                               tuple(legacy.encrypt(v) for v in (b'Arena', b'victory', b'time')))
                    db.execute(f'CREATE TABLE {consent} (token BLOB)')
                    db.execute(f'INSERT INTO {consent} VALUES (?)', (legacy.encrypt(b'token'),))
                    db.execute(f'CREATE TABLE {queue} (pending_payload BLOB)')
                    db.execute(f'INSERT INTO {queue} VALUES (?)', (legacy.encrypt(b'payload'),))
            protection._migrate_db(path, key)
            with closing(sqlite3.connect(path)) as db:
                for ns in namespaces:
                    row = db.execute(f'SELECT mode,kind,occurred_at FROM {ns.quoted("leaderboard_event_outbox")}').fetchone()
                    self.assertEqual([Fernet(key).decrypt(v[3:]) for v in row], [b'Arena', b'victory', b'time'])
                    token = db.execute(f'SELECT token FROM {ns.quoted("character_rich_consent")}').fetchone()[0]
                    payload = db.execute(f'SELECT pending_payload FROM {ns.quoted("character_rich_upload_state")}').fetchone()[0]
                    self.assertEqual(Fernet(key).decrypt(token[3:]), b'token')
                    self.assertEqual(Fernet(key).decrypt(payload[3:]), b'payload')

    def test_enriched_profile_secrets_survive_protected_copy_without_touching_dpapi(self):
        with tempfile.TemporaryDirectory(prefix='tracker-enriched-key-') as temporary:
            root = Path(temporary)
            source = root / 'original'
            source.mkdir()
            destination = root / 'protected'
            legacy = Fernet(protection.LEGACY_KEY)
            token_a = legacy.encrypt(b'a' * 64)
            token_b = legacy.encrypt(b'b' * 64).decode('ascii')
            payload_a = legacy.encrypt(b'{"revision":1,"level":100}')
            payload_b = legacy.encrypt(b'{"revision":2,"level":101}').decode('ascii')
            # Installation tokens use Windows DPAPI, not the application's
            # Fernet key, and must be copied byte-for-byte.
            dpapi_token = protection.win32crypt.CryptProtectData(b'synthetic-installation-token', 'test', None, None, None, 0)
            with closing(sqlite3.connect(source / 'database_user.db')) as db, db:
                db.execute('CREATE TABLE character_rich_consent (character_id TEXT PRIMARY KEY, token BLOB, allowed INTEGER, server TEXT)')
                db.executemany('INSERT INTO character_rich_consent VALUES (?,?,?,?)', [
                    ('first', token_a, 1, 'http://127.0.0.1:8000'),
                    ('second', token_b, 0, 'https://example.invalid'),
                    ('empty', None, 0, None),
                ])
                db.execute('CREATE TABLE character_rich_upload_state (character_id TEXT PRIMARY KEY, pending_payload BLOB, revision INTEGER, pending_digest TEXT)')
                db.executemany('INSERT INTO character_rich_upload_state VALUES (?,?,?,?)', [
                    ('first', payload_a, 1, 'digest-a'),
                    ('second', payload_b, 2, 'digest-b'),
                    ('empty', None, 0, None),
                ])
            with closing(sqlite3.connect(source / 'database_setting.db')) as db, db:
                db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, token BLOB, rotation_token BLOB, recovery_payload BLOB)')
                db.execute('INSERT INTO online_leaderboard VALUES (1,?,?,?)', (dpapi_token, dpapi_token, dpapi_token))
            with patch.object(protection, '_tracker_running', return_value=False):
                protection.prepare_copy(source, destination, 'mot de passe robuste')
            key = protection.recover_key((destination / protection.RECOVERY_FILE).read_bytes(), 'mot de passe robuste')
            with closing(sqlite3.connect(destination / 'database_user.db')) as db:
                consents = db.execute('SELECT character_id,token,allowed,server FROM character_rich_consent ORDER BY character_id').fetchall()
                uploads = db.execute('SELECT character_id,pending_payload,revision,pending_digest FROM character_rich_upload_state ORDER BY character_id').fetchall()
            self.assertEqual(consents[0], ('empty', None, 0, None))
            self.assertEqual(uploads[0], ('empty', None, 0, None))
            with patch.object(secur, 'active_data_key', return_value=key):
                self.assertEqual(secur.decrypt_value(consents[1][1]), b'a' * 64)
                self.assertEqual(secur.decrypt_value(consents[2][1]), b'b' * 64)
                self.assertEqual(secur.decrypt_value(uploads[1][1]), b'{"revision":1,"level":100}')
                self.assertEqual(secur.decrypt_value(uploads[2][1]), b'{"revision":2,"level":101}')
            self.assertEqual([(r[0], r[2], r[3]) for r in consents[1:]], [
                ('first', 1, 'http://127.0.0.1:8000'), ('second', 0, 'https://example.invalid')])
            self.assertEqual([(r[0], r[2], r[3]) for r in uploads[1:]], [('first', 1, 'digest-a'), ('second', 2, 'digest-b')])
            with closing(sqlite3.connect(destination / 'database_setting.db')) as db:
                self.assertEqual(db.execute('SELECT token,rotation_token,recovery_payload FROM online_leaderboard').fetchone(), (dpapi_token,) * 3)
            self.assertEqual(protection.win32crypt.CryptUnprotectData(dpapi_token, None, None, None, 0)[1], b'synthetic-installation-token')
            with closing(sqlite3.connect(source / 'database_user.db')) as db:
                self.assertEqual(db.execute('SELECT token FROM character_rich_consent WHERE character_id=?', ('first',)).fetchone()[0], token_a)
                self.assertEqual(db.execute('SELECT token FROM character_rich_consent WHERE character_id=?', ('second',)).fetchone()[0], token_b)
                self.assertEqual(db.execute('SELECT pending_payload FROM character_rich_upload_state WHERE character_id=?', ('first',)).fetchone()[0], payload_a)
                self.assertEqual(db.execute('SELECT pending_payload FROM character_rich_upload_state WHERE character_id=?', ('second',)).fetchone()[0], payload_b)

    def test_enriched_profile_corrupt_ciphertext_fails_without_changing_source(self):
        with tempfile.TemporaryDirectory(prefix='tracker-enriched-invalid-') as temporary:
            source = Path(temporary) / 'original'
            source.mkdir()
            destination = Path(temporary) / 'protected'
            original = Fernet(protection.LEGACY_KEY).encrypt(b'synthetic-token')
            with closing(sqlite3.connect(source / 'database_user.db')) as db, db:
                db.execute('CREATE TABLE character_rich_consent (character_id TEXT PRIMARY KEY, token BLOB)')
                db.execute('INSERT INTO character_rich_consent VALUES (?,?)', ('first', original))
                db.execute('CREATE TABLE character_rich_upload_state (character_id TEXT PRIMARY KEY, pending_payload BLOB)')
                db.execute('INSERT INTO character_rich_upload_state VALUES (?,?)', ('first', b'gAAAA-corrupt'))
            with patch.object(protection, '_tracker_running', return_value=False):
                with self.assertRaisesRegex(ValueError, 'character_rich_upload_state'):
                    protection.prepare_copy(source, destination, 'mot de passe robuste')
            self.assertTrue((destination / protection.INCOMPLETE_FILE).exists())
            with closing(sqlite3.connect(source / 'database_user.db')) as db:
                self.assertEqual(db.execute('SELECT token FROM character_rich_consent').fetchone()[0], original)
                self.assertEqual(db.execute('SELECT pending_payload FROM character_rich_upload_state').fetchone()[0], b'gAAAA-corrupt')

    def test_character_profiles_are_reencrypted_on_a_copy(self):
        with tempfile.TemporaryDirectory(prefix='tracker-character-key-') as temporary:
            original = Path(temporary) / 'original.db'
            migrated = Path(temporary) / 'migrated.db'
            legacy = Fernet(protection.LEGACY_KEY)
            original_payload = legacy.encrypt(b'{"name":"Synthetic character"}')
            with closing(sqlite3.connect(original)) as db, db:
                db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB NOT NULL)')
                db.execute('INSERT INTO tracker_characters VALUES (?, ?)', ('synthetic-id', original_payload))
            shutil.copy2(original, migrated)
            new_key = Fernet.generate_key()
            protection._migrate_db(migrated, new_key)
            with closing(sqlite3.connect(migrated)) as db:
                value = db.execute('SELECT payload FROM tracker_characters').fetchone()[0]
            self.assertTrue(value.startswith(b'v2:'))
            self.assertEqual(Fernet(new_key).decrypt(value[3:]), b'{"name":"Synthetic character"}')
            with closing(sqlite3.connect(original)) as db:
                self.assertEqual(db.execute('SELECT payload FROM tracker_characters').fetchone()[0], original_payload)

    def test_legacy_rename_proof_is_reencrypted_without_changing_source(self):
        with tempfile.TemporaryDirectory(prefix='tracker-rename-key-') as temporary:
            original = Path(temporary) / 'original.db'
            migrated = Path(temporary) / 'migrated.db'
            proof = Fernet(protection.LEGACY_KEY).encrypt(b'{"legacy_name":"Synthetic"}')
            with closing(sqlite3.connect(original)) as db, db:
                db.execute('CREATE TABLE tracker_character_legacy_renames (character_id TEXT PRIMARY KEY, proof BLOB NOT NULL)')
                db.execute('INSERT INTO tracker_character_legacy_renames VALUES (?,?)', ('synthetic-id', proof))
            shutil.copy2(original, migrated)
            key = Fernet.generate_key()
            protection._migrate_db(migrated, key)
            with closing(sqlite3.connect(migrated)) as db:
                encrypted = db.execute('SELECT proof FROM tracker_character_legacy_renames').fetchone()[0]
                self.assertTrue(encrypted.startswith(b'v2:'))
                self.assertEqual(Fernet(key).decrypt(encrypted[3:]), b'{"legacy_name":"Synthetic"}')
            with closing(sqlite3.connect(original)) as db:
                self.assertEqual(db.execute('SELECT proof FROM tracker_character_legacy_renames').fetchone()[0], proof)

    def test_leaderboard_baselines_are_reencrypted_without_changing_source(self):
        with tempfile.TemporaryDirectory(prefix='tracker-baseline-key-') as temporary:
            original = Path(temporary) / 'original.db'
            migrated = Path(temporary) / 'migrated.db'
            tables = ('leaderboard_baseline_state', 'leaderboard_character_protocol',
                      'leaderboard_character_baselines')
            proof = Fernet(protection.LEGACY_KEY).encrypt(b'{"modes":{"Arena":{}}}')
            with closing(sqlite3.connect(original)) as db, db:
                for table in tables:
                    db.execute('CREATE TABLE ' + table + ' (id INTEGER PRIMARY KEY, payload BLOB NOT NULL)')
                    db.execute('INSERT INTO ' + table + ' VALUES (1,?)', (proof,))
            shutil.copy2(original, migrated)
            key = Fernet.generate_key()
            protection._migrate_db(migrated, key)
            with closing(sqlite3.connect(migrated)) as db:
                for table in tables:
                    value = db.execute('SELECT payload FROM ' + table).fetchone()[0]
                    self.assertTrue(value.startswith(b'v2:'))
                    self.assertEqual(Fernet(key).decrypt(value[3:]), b'{"modes":{"Arena":{}}}')
            with closing(sqlite3.connect(original)) as db:
                for table in tables:
                    self.assertEqual(db.execute('SELECT payload FROM ' + table).fetchone()[0], proof)

    def test_private_profile_key_and_active_folder_protection(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.dict('os.environ', {'APPDATA': str(Path(temp) / 'roaming'), 'LOCALAPPDATA': str(Path(temp) / 'local')}), \
             patch.object(runtime_paths, 'package_family_name', return_value='Example.Tracker_family'), \
             patch.object(protection, '_unprotect', return_value=b'test-key') as unprotect, \
             patch.object(protection, '_tracker_running', return_value=True):
            private = runtime_paths._private_data_dir()
            private.mkdir(parents=True)
            (private / 'database_user.db').write_bytes(b'profile')
            (private / protection.KEY_FILE).write_bytes(b'key')
            self.assertEqual(protection.active_data_key(), b'test-key')
            self.assertEqual(unprotect.call_args.args[0], str(private / protection.KEY_FILE))
            with self.assertRaises(RuntimeError):
                protection.restore_key(private, 'unused password')
            with self.assertRaises(RuntimeError):
                protection.prepare_copy(private, Path(temp) / 'copy', 'unused password')
            (private / protection.INCOMPLETE_FILE).write_bytes(b'incomplete')
            with self.assertRaises(RuntimeError):
                protection.active_data_key()

    def test_migrated_copy_preserves_original_and_can_restore_the_key(self):
        with tempfile.TemporaryDirectory(prefix='tracker-key-test-') as temporary:
            root = Path(temporary)
            source = root / 'original'
            source.mkdir()
            destination = root / 'Elden Ring PvP Tracker'
            legacy = Fernet(protection.LEGACY_KEY)
            with closing(sqlite3.connect(source / 'database_capture.db')) as db, db:
                db.execute('CREATE TABLE player_sightings (id INTEGER PRIMARY KEY, name BLOB, name_key TEXT)')
                db.execute('INSERT INTO player_sightings VALUES (1, ?, ?)', (legacy.encrypt('Joueur'.encode()), 'ancien'))
                db.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, message BLOB, metadata BLOB)')
                db.execute('INSERT INTO detection_history VALUES (1, ?, ?)', (legacy.encrypt(b'Victoire'), None))
                db.executemany('INSERT INTO detection_history VALUES (?, ?, NULL)', [(number, legacy.encrypt(str(number).encode())) for number in range(2, 47)])
                db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, message BLOB, metadata BLOB, PRIMARY KEY (archive_id,original_id))')
                db.execute('INSERT INTO history_archive_events VALUES (1, 1, ?, ?)', (legacy.encrypt(b'Archive'), None))
                db.execute('CREATE TABLE steam_avatars (steam_key TEXT PRIMARY KEY, avatar BLOB, digest TEXT, updated_at INTEGER)')
                db.execute('INSERT INTO steam_avatars VALUES (?, ?, ?, ?)', ('key', legacy.encrypt(b'avatar-base64'), 'digest', 1))
            with closing(sqlite3.connect(source / 'database_user.db')) as db, db:
                db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, name TEXT)')
                db.execute('INSERT INTO tabel_user VALUES (1, ?)', (legacy.encrypt(b'Personnage').decode('ascii'),))
            (source / 'autre.txt').write_text('conservé', encoding='utf-8')
            with patch.dict(os.environ, {'APPDATA':temporary}), patch.object(protection, '_tracker_running', return_value=False):
                protection.prepare_copy(source, destination, 'mot de passe robuste')
                key = protection.active_data_key()
                self.assertEqual(protection.recover_key((destination / protection.RECOVERY_FILE).read_bytes(), 'mot de passe robuste'), key)
                with self.assertRaises(InvalidToken):
                    protection.recover_key((destination / protection.RECOVERY_FILE).read_bytes(), 'mauvais mot de passe')
                with closing(sqlite3.connect(destination / 'database_capture.db')) as db:
                    name, name_key = db.execute('SELECT name,name_key FROM player_sightings').fetchone()
                    message = db.execute('SELECT message FROM detection_history').fetchone()[0]
                    messages = db.execute('SELECT id,message FROM detection_history ORDER BY id').fetchall()
                    archive = db.execute('SELECT message FROM history_archive_events').fetchone()[0]
                    avatar = db.execute('SELECT avatar FROM steam_avatars').fetchone()[0]
                self.assertEqual(Fernet(key).decrypt(name[3:]).decode(), 'Joueur')
                with self.assertRaises(InvalidToken):
                    legacy.decrypt(name[3:])
                self.assertEqual(name_key, hmac.new(key, b'joueur', hashlib.sha256).hexdigest())
                self.assertEqual(Fernet(key).decrypt(message[3:]), b'Victoire')
                self.assertEqual([Fernet(key).decrypt(value[3:]) for ident, value in messages[1:]], [str(number).encode() for number in range(2, 47)])
                self.assertEqual(Fernet(key).decrypt(archive[3:]), b'Archive')
                self.assertEqual(Fernet(key).decrypt(avatar[3:]), b'avatar-base64')
                with closing(sqlite3.connect(destination / 'database_user.db')) as db:
                    name_text = db.execute('SELECT name FROM tabel_user').fetchone()[0]
                self.assertEqual(Fernet(key).decrypt(name_text[3:].encode()), b'Personnage')
                with closing(sqlite3.connect(source / 'database_user.db')) as db:
                    original = db.execute('SELECT name FROM tabel_user').fetchone()[0]
                self.assertEqual(legacy.decrypt(original.encode()), b'Personnage')
                self.assertEqual((destination / 'autre.txt').read_text(encoding='utf-8'), 'conservé')
                check = "from flask import Flask; app=Flask(__name__); from application import secur; from cryptography.fernet import Fernet; old=Fernet(secur.key).encrypt(b'ancien'); assert secur.decrypt_value(old)==b'ancien'; token=secur.encrypt_value('nouveau'); assert token.startswith(b'v2:') and secur.decrypt_value(token)==b'nouveau'"
                result = subprocess.run([sys.executable, '-c', check], env=os.environ.copy(), capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                (destination / protection.KEY_FILE).write_bytes(b'not available on this PC')
                with self.assertRaises(InvalidToken):
                    protection.restore_key(destination, 'mauvais mot de passe')
                self.assertEqual((destination / protection.KEY_FILE).read_bytes(), b'not available on this PC')
                self.assertFalse((destination / (protection.KEY_FILE + '.previous')).exists())
                with patch.object(protection.os, 'replace', side_effect=OSError(errno.EXDEV, 'cross-device link')):
                    protection.restore_key(destination, 'mot de passe robuste')
                self.assertEqual(protection.active_data_key(), key)
                self.assertEqual((destination / (protection.KEY_FILE + '.previous')).read_bytes(), b'not available on this PC')
                self.assertFalse((destination / (protection.KEY_FILE + '.new')).exists())

    def test_refuses_existing_or_nested_destination(self):
        with tempfile.TemporaryDirectory(prefix='tracker-key-test-') as temporary:
            root = Path(temporary)
            source = root / 'source'
            source.mkdir()
            with self.assertRaises(ValueError):
                protection.prepare_copy(source, source / 'nested', 'mot de passe robuste')
            with self.assertRaises(ValueError):
                protection.prepare_copy(source, source, 'mot de passe robuste')

    def test_incomplete_copy_cannot_be_used_after_a_migration_error(self):
        with tempfile.TemporaryDirectory(prefix='tracker-key-test-') as temporary:
            root = Path(temporary)
            source = root / 'original'
            source.mkdir()
            destination = root / 'Elden Ring PvP Tracker'
            with closing(sqlite3.connect(source / 'database_user.db')) as db, db:
                db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, name BLOB)')
                db.execute('INSERT INTO tabel_user VALUES (1, ?)', (b'gAAAA-corrupt',))
            with patch.dict(os.environ, {'APPDATA':temporary}), patch.object(protection, '_tracker_running', return_value=False):
                with self.assertRaises(ValueError):
                    protection.prepare_copy(source, destination, 'mot de passe robuste')
                self.assertTrue((destination / protection.INCOMPLETE_FILE).exists())
                with self.assertRaises(RuntimeError):
                    protection.active_data_key()
                with closing(sqlite3.connect(source / 'database_user.db')) as db:
                    self.assertEqual(db.execute('SELECT name FROM tabel_user').fetchone()[0], b'gAAAA-corrupt')

    def test_real_isolated_fixture_remains_readable_after_migration(self):
        project = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='tracker-migration-fixture-') as temporary:
            root = Path(temporary)
            original_home = root / 'original'
            migrated_home = root / 'migrated'
            original_home.mkdir()
            migrated_home.mkdir()
            environment = os.environ.copy()
            environment['APPDATA'] = str(original_home)
            result = subprocess.run([sys.executable, str(project / 'tests/support/exercise_app.py')], cwd=project, env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            inspect = "import hashlib,json; from flask import Flask; app=Flask(__name__); from application import init,notification_sample; u=init.load_user(); s=notification_sample.load(); print(json.dumps({'user':u,'sample':hashlib.sha256(s['image'].encode()).hexdigest() if s else None},sort_keys=True))"
            before = subprocess.run([sys.executable, '-c', inspect], cwd=project, env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
            self.assertEqual(before.returncode, 0, before.stderr)
            with patch.dict(os.environ, {'APPDATA':str(original_home)}), patch.object(protection, '_tracker_running', return_value=False):
                protection.prepare_copy(original_home / 'Elden Ring PvP Tracker', migrated_home / 'Elden Ring PvP Tracker', 'mot de passe robuste')
            environment['APPDATA'] = str(migrated_home)
            after = subprocess.run([sys.executable, '-c', inspect], cwd=project, env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
            self.assertEqual(after.returncode, 0, after.stderr)
            self.assertEqual(after.stdout, before.stdout)


if __name__ == '__main__':
    unittest.main()
