"""Read-only, non-disclosing comparison of two synthetic tracker histories."""
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from application.data_protection import LEGACY_KEY
from application.tools import diagnostic_data_comparison as diagnostic


class DataComparisonDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='tracker-compare-fixtures-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.roaming = self.root / 'PRIVATE_USER_PATH' / 'roaming'
        self.profile = self.root / 'PRIVATE_PROFILE_PATH'
        self.source = self.roaming / 'Elden Ring PvP Tracker'
        self.copy = self.profile / 'Elden Ring PvP Tracker - Test local' / 'appdata' / 'Elden Ring PvP Tracker'
        self.source.mkdir(parents=True)
        self.copy.mkdir(parents=True)
        self.fernet = Fernet(LEGACY_KEY)
        self.character = '11111111-1111-4111-8111-111111111111'
        self.other_character = '22222222-2222-4222-8222-222222222222'
        self.private_name = 'PRIVATE_PLAYER_NAME'
        self.private_steam = '76561197960265729'
        for directory in (self.source, self.copy):
            self.create_user_db(directory)
            self.create_history_db(directory)

    def encrypt(self, value):
        return self.fernet.encrypt(json.dumps(value, ensure_ascii=False).encode('utf-8'))

    def create_user_db(self, directory):
        with contextlib.closing(sqlite3.connect(directory / 'database_user.db')) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY,payload BLOB NOT NULL)')
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
            db.execute('INSERT INTO tracker_characters VALUES(?,?)', (self.character, self.encrypt({
                'account_id': self.private_steam, 'slot_index': 0, 'name': self.private_name,
                'level': 90, 'starting_class': 'warrior'})))
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (self.character, self.character))
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.character,))
            # The diagnostic must not read or disclose unrelated private rows.
            db.execute('CREATE TABLE unrelated_fixture(secret TEXT)')
            db.execute("INSERT INTO unrelated_fixture VALUES('PRIVATE_TOKEN_VALUE')")

    def create_history_db(self, directory):
        with contextlib.closing(sqlite3.connect(directory / 'database_capture.db')) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY,recorded_at TEXT,mode TEXT,kind TEXT,metadata BLOB,character_id TEXT)')
            db.execute('CREATE TABLE history_archive_events(archive_id INTEGER,original_id INTEGER,recorded_at TEXT,mode TEXT,kind TEXT,metadata BLOB,character_id TEXT,PRIMARY KEY(archive_id,original_id))')
            db.execute("INSERT INTO detection_history VALUES(7,'2026-11-28 10:00:00','Arena','steam_encounter',?,?)", (
                self.encrypt({'id': self.private_steam, 'name': self.private_name, 'outcome': 'victory'}), self.character))

    @staticmethod
    def snapshot(directory):
        return {str(path.relative_to(directory)): path.read_bytes() for path in directory.rglob('*') if path.is_file()}

    def test_equal_plaintext_with_distinct_ciphertexts_compares_without_modifying_any_files(self):
        before_source, before_copy = self.snapshot(self.source), self.snapshot(self.copy)
        self.assertNotEqual(before_source['database_user.db'], before_copy['database_user.db'])
        result = diagnostic.compare_roots(self.source, self.copy)
        self.assertEqual(result['profiles'], {'source': 1, 'test': 1, 'shared': 1, 'source_only': 0,
                                               'test_only': 0, 'different': 0, 'unreadable': 0})
        self.assertTrue(result['selection_equal'])
        self.assertTrue(result['legacy_equal'])
        self.assertEqual(result['encounters']['shared'], 1)
        self.assertEqual(result['encounters']['different'], 0)
        self.assertEqual(result['encounters']['unreadable'], 0)
        self.assertEqual(result['encounters']['ambiguous'], 0)
        self.assertFalse(result['same_user_file'])
        self.assertFalse(result['same_capture_file'])
        self.assertEqual(self.snapshot(self.source), before_source)
        self.assertEqual(self.snapshot(self.copy), before_copy)

    def test_changed_shared_record_and_extra_character_are_reported_as_divergence(self):
        with contextlib.closing(sqlite3.connect(self.copy / 'database_user.db')) as db, db:
            db.execute('UPDATE tracker_characters SET payload=? WHERE id=?', (
                self.encrypt({'account_id': self.private_steam, 'slot_index': 0, 'name': 'PRIVATE_DIFFERENT_NAME', 'level': 91}), self.character))
            db.execute('INSERT INTO tracker_characters VALUES(?,?)', (self.other_character, self.encrypt({'name': 'PRIVATE_SECOND_CHARACTER'})))
            db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.other_character,))
        with contextlib.closing(sqlite3.connect(self.copy / 'database_capture.db')) as db, db:
            db.execute('UPDATE detection_history SET metadata=? WHERE id=7', (
                self.encrypt({'id': self.private_steam, 'name': self.private_name, 'outcome': 'defeat'}),))
            db.execute("INSERT INTO detection_history VALUES(8,'2026-11-28 10:01:00','Invasion','steam_encounter',?,?)", (
                self.encrypt({'id': self.private_steam, 'name': self.private_name}), self.other_character))
        result = diagnostic.compare_roots(self.source, self.copy)
        self.assertEqual(result['profiles']['shared'], 1)
        self.assertEqual(result['profiles']['test_only'], 1)
        self.assertEqual(result['profiles']['different'], 1)
        self.assertFalse(result['selection_equal'])
        self.assertTrue(result['legacy_equal'])
        self.assertEqual(result['encounters']['shared'], 1)
        self.assertEqual(result['encounters']['test_only'], 1)
        self.assertEqual(result['encounters']['different'], 1)

    def test_database_connections_are_read_only_and_immutable(self):
        real_connect = sqlite3.connect
        calls = []

        def checked_connect(database, *args, **kwargs):
            self.assertTrue(kwargs.get('uri'), 'SQLite URI mode is required')
            self.assertIn('mode=ro', str(database))
            self.assertIn('immutable=1', str(database))
            calls.append(database)
            return real_connect(database, *args, **kwargs)

        with patch.object(diagnostic.sqlite3, 'connect', side_effect=checked_connect):
            diagnostic.compare_roots(self.source, self.copy)
        self.assertGreaterEqual(len(calls), 4)

    def test_missing_database_is_uncertain_and_does_not_reveal_a_path(self):
        (self.copy / 'database_user.db').unlink()
        with self.assertRaises(diagnostic.DiagnosticUnavailable) as raised:
            diagnostic.compare_roots(self.source, self.copy)
        self.assertNotIn('PRIVATE_PROFILE_PATH', str(raised.exception))

    def test_unreadable_encrypted_profile_and_encounter_do_not_prove_equality(self):
        for directory in (self.source, self.copy):
            with contextlib.closing(sqlite3.connect(directory / 'database_user.db')) as db, db:
                db.execute('UPDATE tracker_characters SET payload=? WHERE id=?', (b'not-valid-ciphertext', self.character))
            with contextlib.closing(sqlite3.connect(directory / 'database_capture.db')) as db, db:
                db.execute('UPDATE detection_history SET metadata=? WHERE id=7', (b'not-valid-ciphertext',))
        result = diagnostic.compare_roots(self.source, self.copy)
        self.assertGreater(result['profiles']['unreadable'], 0)
        self.assertGreater(result['encounters']['unreadable'], 0)

    def test_distinct_dpapi_keys_compare_plaintext_and_inaccessible_key_remains_private(self):
        keys = {b'protected-source': Fernet.generate_key(), b'protected-copy': Fernet.generate_key()}
        for directory, protected in ((self.source, b'protected-source'), (self.copy, b'protected-copy')):
            (directory / 'data-key.dpapi').write_bytes(protected)
            cipher = Fernet(keys[protected])
            def encrypt_v2(value):
                return b'v2:' + cipher.encrypt(json.dumps(value).encode('utf-8'))
            with contextlib.closing(sqlite3.connect(directory / 'database_user.db')) as db, db:
                db.execute('UPDATE tracker_characters SET payload=? WHERE id=?',
                           (encrypt_v2({'account_id': self.private_steam, 'slot_index': 0,
                                        'name': self.private_name, 'level': 90}), self.character))
            with contextlib.closing(sqlite3.connect(directory / 'database_capture.db')) as db, db:
                db.execute('UPDATE detection_history SET metadata=? WHERE id=7',
                           (encrypt_v2({'id': self.private_steam}),))

        def unprotect(protected, *args):
            return ('', keys[protected])

        before_source, before_copy = self.snapshot(self.source), self.snapshot(self.copy)
        with patch.object(diagnostic.win32crypt, 'CryptUnprotectData', side_effect=unprotect):
            result = diagnostic.compare_roots(self.source, self.copy)
        self.assertEqual(result['profiles']['different'], 0)
        self.assertEqual(result['profiles']['unreadable'], 0)
        self.assertEqual(result['encounters']['different'], 0)
        self.assertEqual(result['encounters']['unreadable'], 0)

        def inaccessible(protected, *args):
            if protected == b'protected-copy':
                raise OSError('PRIVATE_KEY_ERROR PRIVATE_PROFILE_PATH')
            return unprotect(protected, *args)

        output = io.StringIO()
        with patch.object(diagnostic.win32crypt, 'CryptUnprotectData', side_effect=inaccessible), \
             patch.dict(os.environ, {'APPDATA': str(self.roaming), 'USERPROFILE': str(self.profile)}), \
             patch.object(diagnostic, '_port_busy', return_value=False), \
             contextlib.redirect_stdout(output):
            result = diagnostic.compare_roots(self.source, self.copy)
            diagnostic.main()
        self.assertGreater(result['profiles']['unreadable'], 0)
        self.assertGreater(result['encounters']['unreadable'], 0)
        for secret in ('PRIVATE_KEY_ERROR', 'PRIVATE_PROFILE_PATH', self.private_name, self.private_steam,
                       self.character, 'protected-copy', keys[b'protected-copy'].decode('ascii')):
            self.assertNotIn(secret, output.getvalue())
        self.assertEqual(self.snapshot(self.source), before_source)
        self.assertEqual(self.snapshot(self.copy), before_copy)

    def test_unassigned_encounters_and_incomplete_character_identity_are_not_proof(self):
        for directory in (self.source, self.copy):
            with contextlib.closing(sqlite3.connect(directory / 'database_user.db')) as db, db:
                db.execute('UPDATE tracker_characters SET payload=? WHERE id=?',
                           (self.encrypt({'name': self.private_name}), self.character))
            with contextlib.closing(sqlite3.connect(directory / 'database_capture.db')) as db, db:
                db.execute('UPDATE detection_history SET character_id=NULL WHERE id=7')
        result = diagnostic.compare_roots(self.source, self.copy)
        self.assertGreater(result['profiles']['unreadable'], 0)
        self.assertGreater(result['encounters']['ambiguous'], 0)

    def test_changed_inventory_aborts_without_writing(self):
        original_inventory = diagnostic._inventory
        calls = 0

        def changing_inventory(roots):
            nonlocal calls
            calls += 1
            result = original_inventory(roots)
            if calls == 2:
                key = next(iter(result))
                signature = result[key]
                result[key] = (signature[0] + 1,) + signature[1:]
            return result

        before_source, before_copy = self.snapshot(self.source), self.snapshot(self.copy)
        with patch.object(diagnostic, '_inventory', side_effect=changing_inventory):
            with self.assertRaises(diagnostic.DiagnosticUnavailable) as raised:
                diagnostic.compare_roots(self.source, self.copy)
        self.assertEqual(raised.exception.reason, 'data_changed')
        self.assertEqual(self.snapshot(self.source), before_source)
        self.assertEqual(self.snapshot(self.copy), before_copy)

    def test_conflicting_archived_ownership_is_reported_as_ambiguous(self):
        for directory in (self.source, self.copy):
            with contextlib.closing(sqlite3.connect(directory / 'database_capture.db')) as db, db:
                db.execute("INSERT INTO history_archive_events VALUES(1,7,'2026-11-28 10:00:00','Arena','steam_encounter',?,?)", (
                    self.encrypt({'id': self.private_steam, 'name': self.private_name, 'outcome': 'victory'}), self.other_character))
        result = diagnostic.compare_roots(self.source, self.copy)
        self.assertGreater(result['encounters']['ambiguous'], 0)

    def test_live_wal_and_rollback_journal_are_never_ignored_or_modified(self):
        path = self.source / 'database_capture.db'
        db = sqlite3.connect(path)
        try:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            db.execute("INSERT INTO detection_history VALUES(8,'2026-11-28 10:02:00','Arena','steam_encounter',?,?)", (
                self.encrypt({'id': self.private_steam, 'name': self.private_name}), self.character))
            db.commit()
            before = self.snapshot(self.source)
            with self.assertRaises(diagnostic.DiagnosticUnavailable) as raised:
                diagnostic.compare_roots(self.source, self.copy)
            self.assertEqual(raised.exception.reason, 'sqlite_journal')
            self.assertEqual(self.snapshot(self.source), before)
        finally:
            db.close()
        journal = Path(str(path) + '-journal')
        journal.write_bytes(b'fixture-hot-journal')
        before = self.snapshot(self.source)
        with self.assertRaises(diagnostic.DiagnosticUnavailable) as raised:
            diagnostic.compare_roots(self.source, self.copy)
        self.assertEqual(raised.exception.reason, 'sqlite_journal')
        self.assertEqual(self.snapshot(self.source), before)

    def test_main_does_not_print_names_identifiers_paths_ciphertexts_or_tokens(self):
        output = io.StringIO()
        with patch.dict(os.environ, {'APPDATA': str(self.roaming), 'USERPROFILE': str(self.profile)}), \
             patch.object(diagnostic, '_port_busy', return_value=False), \
             contextlib.redirect_stdout(output):
            diagnostic.main()
        rendered = output.getvalue()
        for secret in (self.private_name, self.private_steam, self.character,
                       'PRIVATE_TOKEN_VALUE', 'PRIVATE_USER_PATH', 'PRIVATE_PROFILE_PATH', 'gAAAA'):
            self.assertNotIn(secret, rendered)
        self.assertIn('Personnages', rendered)
        self.assertIn('Rencontres', rendered)

    def test_running_tracker_prevents_comparison_without_consuming_events(self):
        output = io.StringIO()
        before_source, before_copy = self.snapshot(self.source), self.snapshot(self.copy)
        with patch.dict(os.environ, {'APPDATA': str(self.roaming), 'USERPROFILE': str(self.profile)}), \
             patch.object(diagnostic, '_port_busy', return_value=True), \
             patch.object(diagnostic, 'compare_roots') as compare, \
             contextlib.redirect_stdout(output):
            diagnostic.main()
            compare.assert_not_called()
        self.assertEqual(self.snapshot(self.source), before_source)
        self.assertEqual(self.snapshot(self.copy), before_copy)


if __name__ == '__main__':
    unittest.main()
