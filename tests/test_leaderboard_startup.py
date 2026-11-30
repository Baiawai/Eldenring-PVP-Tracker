"""Runtime origin selection does not touch databases or contact a server."""
import ast
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application.leaderboard_startup import namespace_for_runtime, legacy_local_migration_pending
from application import leaderboard_namespaces, leaderboard_startup, runtime_paths


class LeaderboardStartupTests(unittest.TestCase):
    def test_source_uses_only_valid_local_configuration(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST':'0'}, clear=False):
            root = Path(temporary) / 'project'
            data = Path(temporary) / 'data'
            root.mkdir()
            data.mkdir()
            self.assertFalse(namespace_for_runtime(root, data, frozen=False).network_allowed)
            config = root / 'leaderboard-config.json'
            config.write_text(json.dumps({'environment':'dev','urls':{'dev':'http://127.0.0.1:8000'}}), encoding='utf-8')
            self.assertEqual(namespace_for_runtime(root, data, frozen=False).origin, 'http://127.0.0.1:8000')
            with patch.dict(os.environ, {'ELDEN_TRACKER_OFFLINE':'1'}):
                self.assertFalse(namespace_for_runtime(root, data, frozen=False).network_allowed)
            config.write_text(json.dumps({'environment':'dev','urls':{'dev':'https://example.com'}}), encoding='utf-8')
            self.assertFalse(namespace_for_runtime(root, data, frozen=False).network_allowed)
            self.assertIsNone(namespace_for_runtime(root, data, frozen=True).origin)

    def test_isolated_mode_only_uses_its_own_configuration(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST':'0'}, clear=False):
            root = Path(temporary) / 'project'
            data = Path(temporary) / 'data'
            root.mkdir()
            data.mkdir()
            (root / 'leaderboard-config.json').write_text(json.dumps({'environment':'dev','urls':{'dev':'http://127.0.0.1:8000'}}), encoding='utf-8')
            self.assertFalse(namespace_for_runtime(root, data, frozen=False, isolated=True).network_allowed)
            (data / 'leaderboard-config.json').write_text(json.dumps({'environment':'dev','urls':{'dev':'http://127.0.0.1:8001'}}), encoding='utf-8')
            self.assertEqual(namespace_for_runtime(root, data, frozen=False, isolated=True).origin, 'http://127.0.0.1:8001')

    def test_legacy_local_identity_is_detected_without_modifying_source_wal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / 'settings.db'
            with closing(sqlite3.connect(database)) as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('CREATE TABLE online_leaderboard (server_url TEXT, server_consent_url TEXT, token BLOB)')
                db.execute('INSERT INTO online_leaderboard VALUES (?, ?, ?)',
                           ('http://localhost:8000', None, b'legacy-token'))
                db.commit()
                original = {path: path.read_bytes() for path in root.iterdir()}
                self.assertTrue(legacy_local_migration_pending(database))
                self.assertEqual(original, {path: path.read_bytes() for path in root.iterdir()})

    def test_bound_public_identity_ignores_discordant_local_consent(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / 'settings.db'
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('CREATE TABLE online_leaderboard (server_url TEXT, server_consent_url TEXT, uuid TEXT, token BLOB)')
                db.execute('INSERT INTO online_leaderboard VALUES (?,?,?,?)',
                           ('https://eldenringpvp.com', 'http://localhost:8000', 'public-id', b'public-token'))
            original = database.read_bytes()
            self.assertFalse(legacy_local_migration_pending(database))
            self.assertEqual(database.read_bytes(), original)
            self.assertFalse(legacy_local_migration_pending(database.parent / 'absent.db'))
            self.assertFalse((database.parent / 'absent.db').exists())

    def test_ambiguous_or_local_identity_is_never_treated_as_public(self):
        cases = [
            (None, None, 'unknown-id', b'unknown-token'),
            (None, None, None, b'unknown-token'),
            ('https://eldenringpvp.com', None, 'partial-id', None),
            ('https://eldenringpvp.com', None, None, b'partial-token'),
            ('http://localhost:8000', 'https://eldenringpvp.com', 'local-id', b'local-token'),
            ('https://example.invalid', None, 'unknown-id', b'unknown-token'),
            (None, 'http://localhost:8000', None, None),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / 'settings.db'
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('CREATE TABLE online_leaderboard (server_url TEXT, server_consent_url TEXT, uuid TEXT, token BLOB)')
            for row in cases:
                with self.subTest(row=row):
                    with closing(sqlite3.connect(database)) as db, db:
                        db.execute('DELETE FROM online_leaderboard')
                        db.execute('INSERT INTO online_leaderboard VALUES (?,?,?,?)', row)
                    original = database.read_bytes()
                    self.assertTrue(legacy_local_migration_pending(database))
                    self.assertEqual(database.read_bytes(), original)

    def test_invalid_legacy_database_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / 'settings.db'
            database.write_bytes(b'not sqlite')
            with self.assertRaisesRegex(ValueError, 'legacy_local_migration_unverifiable'):
                legacy_local_migration_pending(database)

    @patch('application.game_launcher.acquire_tracker_instance', return_value=True)
    def test_entrypoint_freezes_correct_context_before_application_initialization(self, instance):
        prefix = (Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py').read_text(encoding='utf-8').split(
            '# Give visual feedback before importing Flask')[0]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, data = root / 'project', root / 'data'
            project.mkdir()
            data.mkdir()
            (project / 'leaderboard-config.json').write_text(json.dumps({
                'environment': 'dev', 'urls': {'dev': 'http://127.0.0.1:8000'}}), encoding='utf-8')
            settings = data / 'database_setting.db'
            with closing(sqlite3.connect(settings)) as db, db:
                db.execute('CREATE TABLE online_leaderboard (server_url TEXT, uuid TEXT, token BLOB)')
                db.execute('INSERT INTO online_leaderboard VALUES (?,?,?)', ('https://eldenringpvp.com', 'public-id', b'public'))
            cases = [(False, '__main__', 'http://127.0.0.1:8000', None),
                     (True, '__main__', None, None),
                     (False, 'imported_entry', None, None)]
            for frozen, entry_name, expected, status in cases:
                with self.subTest(frozen=frozen, entry=entry_name), \
                     patch.object(sys, 'frozen', frozen, create=True), \
                     patch.object(leaderboard_namespaces, '_active_namespace', None), \
                     patch.object(runtime_paths, 'data_dir', return_value=data), \
                     patch.object(runtime_paths, 'database_path', side_effect=lambda name: data / name), \
                     patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '0', 'ELDEN_TRACKER_OFFLINE': '0'}):
                    scope = {'__name__': entry_name, '__file__': str(project / 'ELDENRING_Tracker.py')}
                    exec(compile(prefix, scope['__file__'], 'exec'), scope)
                    self.assertEqual(scope['_LEADERBOARD_STARTUP_STATUS'], status)
                    self.assertEqual(leaderboard_namespaces.active_namespace().origin, expected)
                    if entry_name != '__main__':
                        self.assertIsNone(leaderboard_namespaces._active_namespace)
            with closing(sqlite3.connect(settings)) as db, db:
                db.execute('UPDATE online_leaderboard SET server_url=?', ('http://localhost:8000',))
            original = settings.read_bytes()
            with patch.object(sys, 'frozen', False, create=True), \
                 patch.object(leaderboard_namespaces, '_active_namespace', None), \
                 patch.object(runtime_paths, 'data_dir', return_value=data), \
                 patch.object(runtime_paths, 'database_path', side_effect=lambda name: data / name), \
                 patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '0', 'ELDEN_TRACKER_OFFLINE': '0'}):
                scope = {'__name__': '__main__', '__file__': str(project / 'ELDENRING_Tracker.py')}
                exec(compile(prefix, scope['__file__'], 'exec'), scope)
                self.assertEqual(scope['_LEADERBOARD_STARTUP_STATUS'], 'legacy_local_migration_pending')
                self.assertFalse(leaderboard_namespaces.active_namespace().network_allowed)
                self.assertEqual(settings.read_bytes(), original)

    @patch('application.game_launcher.acquire_tracker_instance', return_value=True)
    def test_entrypoint_uses_offline_for_unverifiable_legacy_without_recovering_it(self, instance):
        source = (Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
        prefix = source.split('# Give visual feedback before importing Flask')[0]
        module = ast.parse(source)
        calls = [node for node in ast.walk(module) if isinstance(node, ast.Call) and
                 isinstance(node.func, ast.Attribute) and node.func.attr == 'recover_before_workers']
        self.assertEqual(len(calls), 1)
        keywords = {item.arg: item.value for item in calls[0].keywords}
        reject = compile(ast.Expression(body=keywords['reject_historical_active']), '<recovery-gate>', 'eval')
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary)
            settings = data / 'database_setting.db'
            settings.write_bytes(b'fixture bytes remain unchanged')
            original = settings.read_bytes()
            for error in (ValueError('unverifiable'), OSError('unreadable')):
                with self.subTest(error=type(error).__name__), \
                     patch.object(sys, 'frozen', False, create=True), \
                     patch.object(leaderboard_namespaces, '_active_namespace', None), \
                     patch.object(runtime_paths, 'data_dir', return_value=data), \
                     patch.object(runtime_paths, 'database_path', side_effect=lambda name: data / name), \
                     patch.object(leaderboard_startup, 'legacy_local_migration_pending', side_effect=error), \
                     patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '0', 'ELDEN_TRACKER_OFFLINE': '0'}):
                    scope = {'__name__': '__main__', '__file__': str(data / 'ELDENRING_Tracker.py')}
                    exec(compile(prefix, scope['__file__'], 'exec'), scope)
                    self.assertEqual(scope['_LEADERBOARD_STARTUP_STATUS'], 'legacy_local_migration_unverifiable')
                    self.assertFalse(leaderboard_namespaces.active_namespace().network_allowed)
                    self.assertTrue(eval(reject, scope))
                    self.assertEqual(settings.read_bytes(), original)
            self.assertTrue(eval(reject, {'_LEADERBOARD_STARTUP_STATUS': 'legacy_local_migration_pending'}))
            self.assertFalse(eval(reject, {'_LEADERBOARD_STARTUP_STATUS': None}))

    def test_unreadable_legacy_database_or_sidecar_is_not_treated_as_absent(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / 'settings.db'
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('CREATE TABLE fixture(id INTEGER)')
            real_stat = Path.stat
            for denied in (database, Path(str(database) + '-wal')):
                def guarded(path, *args, **kwargs):
                    if path == denied:
                        raise PermissionError('fixture permission denied')
                    return real_stat(path, *args, **kwargs)
                with self.subTest(denied=denied.name), patch.object(Path, 'stat', new=guarded):
                    with self.assertRaises(PermissionError):
                        legacy_local_migration_pending(database)


if __name__ == '__main__':
    unittest.main()
