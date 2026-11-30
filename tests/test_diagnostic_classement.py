import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from application.tools import diagnostic_classement as diagnostic
from application.leaderboard_namespaces import LeaderboardNamespace


class ClassementDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.data = Path(self.temp.name) / 'data'
        self.root.mkdir()
        self.data.mkdir()

    def config(self, directory, url):
        (directory / 'leaderboard-config.json').write_text(json.dumps({
            'environment':'development', 'urls':{'development':url}
        }), encoding='utf-8')

    def database(self):
        path = self.data / 'database_setting.db'
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, server_url TEXT, event_permission INTEGER, delete_pending INTEGER)')
            db.execute('INSERT INTO online_leaderboard VALUES(1,1,?,?,?,?,0)',
                       ('private-uuid', b'private-token', 'http://localhost:8000', 1))
        return path

    @patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST':'0'})
    def test_configuration_precedence_and_invalid_urls(self):
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'aucune'))
        self.config(self.data, 'http://localhost:8000')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), ('http://localhost:8000', 'données'))
        self.config(self.root, 'http://127.0.0.1:8000/')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), ('http://127.0.0.1:8000', 'projet'))
        self.config(self.root, 'http://user:private@localhost:8000')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'projet'))
        self.config(self.root, 'http://example.com')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'projet'))
        self.config(self.root, 'https://eldenringpvp.com')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'projet'))

    @patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST':'1'})
    def test_isolated_mode_uses_data_config_only_and_requires_loopback_port(self):
        self.config(self.root, 'http://127.0.0.1:8000')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'aucune'))
        self.config(self.data, 'http://localhost')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), (None, 'données'))
        self.config(self.data, 'http://localhost:8000')
        self.assertEqual(diagnostic.configured_url(self.root, self.data), ('http://localhost:8000', 'données'))

    def test_only_safe_origins_are_displayed(self):
        self.assertEqual(diagnostic.describe_url('http://127.0.0.1:8000'), 'http://127.0.0.1:8000')
        self.assertEqual(diagnostic.describe_url('http://localhost:8000/path'), 'http://localhost:8000 (chemin masqué)')
        for value in ('http://user:secret@localhost:8000', 'https://private.example/path', 'http://localhost/?token=secret'):
            result = diagnostic.describe_url(value)
            self.assertNotIn('secret', result)
            self.assertNotIn('private', result)

    def test_read_settings_is_immutable_and_refuses_a_live_journal(self):
        path = self.database()
        before = path.read_bytes()
        files = {entry.name for entry in self.data.iterdir()}
        settings, error = diagnostic.read_settings(path)
        self.assertIsNone(error)
        self.assertEqual(settings['server'], 'http://localhost:8000')
        self.assertTrue(settings['identity'] and settings['token_present'])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual({entry.name for entry in self.data.iterdir()}, files)
        for suffix in ('-wal', '-journal'):
            journal = Path(str(path) + suffix)
            journal.write_bytes(b'')
            settings, error = diagnostic.read_settings(path)
            self.assertIsNone(settings)
            self.assertIn('journal', error)
            journal.unlink()

    def test_diagnostic_output_contains_no_secrets_or_personal_paths(self):
        parent = Path(self.temp.name) / 'private-user-name'
        parent.mkdir()
        appdata = parent / diagnostic.DATA_FOLDER
        appdata.mkdir()
        self.data = appdata
        self.database()
        self.config(self.root, 'http://127.0.0.1:8000')
        output = io.StringIO()
        with patch.object(diagnostic, 'ROOT', self.root), patch.dict(os.environ, {'APPDATA':str(parent)}), \
                patch.object(diagnostic, 'local_tracker', return_value={'state':'server_changed','sizes':None}), \
                contextlib.redirect_stdout(output):
            diagnostic.main()
        rendered = output.getvalue()
        self.assertIn('Adresses exactement identiques : non', rendered)
        self.assertIn('server_changed', rendered)
        for private in ('private-uuid', 'private-token', 'private-user-name'):
            self.assertNotIn(private, rendered)

    def test_tracker_failure_is_nonfatal(self):
        with patch.object(diagnostic, 'HTTPConnection', side_effect=OSError('private')):
            self.assertIsNone(diagnostic.local_tracker())

    def test_scoped_diagnostic_reads_only_the_active_identity_without_revealing_tokens(self):
        parent = Path(self.temp.name) / 'profile'
        data = parent / diagnostic.DATA_FOLDER
        data.mkdir(parents=True)
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        with contextlib.closing(sqlite3.connect(data / 'database_user.db')) as db, db:
            db.execute(f'CREATE TABLE {local.quoted("online_leaderboard")} (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, server_url TEXT, event_permission INTEGER, delete_pending INTEGER)')
            db.execute(f'INSERT INTO {local.quoted("online_leaderboard")} VALUES(1,1,?,?,?,?,0)',
                       ('private-local-uuid', b'private-local-token', local.origin, 1))
        self.config(self.root, local.origin)
        output = io.StringIO()
        with patch.object(diagnostic, 'ROOT', self.root), patch.dict(os.environ, {'APPDATA':str(parent)}), \
                patch.object(diagnostic, 'local_tracker', return_value={'state':'success','sizes':None,'namespace_origin':local.origin}), \
                contextlib.redirect_stdout(output):
            diagnostic.main()
        rendered = output.getvalue()
        self.assertIn('Contexte actif : développement local', rendered)
        self.assertIn('Adresses exactement identiques : oui', rendered)
        self.assertNotIn('private-local-token', rendered)
        self.assertNotIn('private-local-uuid', rendered)

    @unittest.skipUnless(os.name == 'nt', 'Le lanceur .bat nécessite Windows')
    def test_batch_launcher_runs_module_from_another_directory_without_network(self):
        project = self.root
        source = Path(__file__).resolve().parents[1]
        venv = source / '.venv'
        if not (venv / 'Scripts' / 'python.exe').is_file() or not (venv / 'pyvenv.cfg').is_file():
            self.skipTest('Environnement virtuel du projet indisponible')

        tools = project / 'application' / 'tools'
        tools.mkdir(parents=True)
        shutil.copy2(source / 'Diagnostic classement.bat', project)
        shutil.copy2(source / 'application' / 'local_test.py', project / 'application')
        shutil.copy2(source / 'application' / 'leaderboard_namespaces.py', project / 'application')
        shutil.copy2(source / 'application' / 'tools' / 'diagnostic_classement.py', tools)
        (project / '.venv' / 'Scripts').mkdir(parents=True)
        shutil.copy2(venv / 'Scripts' / 'python.exe', project / '.venv' / 'Scripts')
        shutil.copy2(venv / 'pyvenv.cfg', project / '.venv')
        packages = project / '.venv' / 'Lib' / 'site-packages'
        packages.mkdir(parents=True)
        (packages / 'sitecustomize.py').write_text(
            'import http.client\n'
            'class BlockedConnection:\n'
            '    def __init__(self, *args, **kwargs):\n'
            '        print("NETWORK_BLOCKED_BY_TEST")\n'
            '        raise OSError("network disabled")\n'
            'http.client.HTTPConnection = BlockedConnection\n', encoding='utf-8')

        env = os.environ.copy()
        env['APPDATA'] = str(self.data)
        env['LOCALAPPDATA'] = str(self.data)
        env['ELDEN_TRACKER_LOCAL_TEST'] = '0'
        env.pop('PYTHONPATH', None)
        env.pop('PYTHONHOME', None)
        launcher = project / 'Diagnostic classement.bat'
        result = subprocess.run([os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c', 'call', str(launcher)],
                                cwd=self.temp.name, env=env, input='\n', capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('DIAGNOSTIC LOCAL DU CLASSEMENT', result.stdout)
        self.assertIn('NETWORK_BLOCKED_BY_TEST', result.stdout)
        self.assertIn('Tracker en cours : statut indisponible', result.stdout)
        self.assertNotIn('ModuleNotFoundError', result.stderr)

    def test_tracker_queries_use_only_local_read_only_endpoints(self):
        class Response:
            def __init__(self, body, cookie=''):
                self.body = body
                self.cookie = cookie
                self.status = 200
            def getheader(self, name):
                return self.cookie if name == 'Set-Cookie' else None
            def read(self, limit):
                return self.body[:limit]
        class Connection:
            def __init__(self):
                self.requests = []
                self.responses = iter((
                    Response(b'', 'tracker_session=private-cookie; HttpOnly'),
                    Response(b'{"state":"server_changed"}'),
                    Response(b'{"storage":{"databases":[]},"environment":{"data_path":"private-path"}}'),
                ))
                self.closed = False
            def request(self, method, path, **kwargs):
                self.requests.append((method, path))
            def getresponse(self):
                return next(self.responses)
            def close(self):
                self.closed = True
        connection = Connection()
        with patch.object(diagnostic, 'HTTPConnection', return_value=connection) as constructor:
            result = diagnostic.local_tracker()
        constructor.assert_called_once_with('127.0.0.1', 5000, timeout=8)
        self.assertEqual(connection.requests, [('GET', '/'), ('GET', '/online-leaderboard/status'), ('GET', '/system-details')])
        self.assertEqual(result, {'state':'server_changed', 'sizes':{}})
        self.assertTrue(connection.closed)


if __name__ == '__main__':
    unittest.main()
