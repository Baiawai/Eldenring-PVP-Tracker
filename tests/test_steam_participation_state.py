"""Steam actions must distinguish disabled participation from actual failures."""
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import __main__
from flask import Flask
from application.leaderboard_namespaces import LeaderboardNamespace


class SteamParticipationStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_patch = patch.object(__main__, 'app', Flask('steam-participation-state'), create=True)
        cls.app_patch.start()
        path = Path(__file__).resolve().parents[1] / 'application' / 'online_leaderboard.py'
        spec = importlib.util.spec_from_file_location('application._online_participation_state_test', path)
        cls.online = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.online)

    @classmethod
    def tearDownClass(cls):
        cls.app_patch.stop()

    def test_participation_diagnostic_is_local_read_only_and_scoped(self):
        online = self.online
        origin = 'http://127.0.0.1:8000'
        local = LeaderboardNamespace.development(origin)
        store = LeaderboardNamespace.production()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture.db'
            with closing(sqlite3.connect(path)) as db, db:
                for namespace, enabled, server in ((local, 1, origin), (store, 0, 'https://fixture.invalid')):
                    table = namespace.quoted('online_leaderboard')
                    db.execute('CREATE TABLE ' + table + ' (id,enabled,uuid,token,delete_pending,server_url,'
                               'event_permission,server_consent_url,server_transition_nonce)')
                    db.execute('INSERT INTO ' + table + ' VALUES (1,?,?,?,?,?,0,?,?)',
                               (enabled, 'private-uuid', b'private-token', 0, server, server, 'private-nonce'))
            before = path.read_bytes()
            with patch.object(online, '_database', return_value=path), \
                 patch.object(online, '_STATUS', {'state': 'steam_login_required'}), \
                 patch.object(online, '_db', side_effect=AssertionError('write connection')), \
                 patch.object(online, '_call', side_effect=AssertionError('network')), \
                 patch.object(online, 'start_sync', side_effect=AssertionError('sync')):
                for namespace, enabled, server in ((local, True, origin), (store, False, 'https://fixture.invalid')):
                    with patch.object(online, 'active_namespace', return_value=namespace), \
                         patch.object(online, '_base_url', return_value=server):
                        status = online.participation_diagnostic()
                        self.assertIs(status['enabled'], enabled)
                        self.assertIs(status['event_consent_pending'], enabled)
                        self.assertEqual(status['identity'], 'bound')
                        self.assertEqual(status['sync'], 'steam_login_required')
                        self.assertNotIn('private-', repr(status))
                        self.assertNotIn(server, repr(status))
                self.assertEqual(path.read_bytes(), before)

    def test_participation_diagnostic_does_not_create_settings_or_read_other_origins(self):
        online = self.online
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.db'
            with patch.object(online, '_database', return_value=path) as database, \
                 patch.object(online, '_base_url', return_value='http://127.0.0.1:8000'):
                with patch.object(online, 'active_namespace', return_value=LeaderboardNamespace.offline()):
                    self.assertFalse(online.participation_diagnostic()['configured'])
                    database.assert_not_called()
                local = LeaderboardNamespace.development('http://127.0.0.1:8000')
                with patch.object(online, 'active_namespace', return_value=local):
                    self.assertNotIn('enabled', online.participation_diagnostic())
                    database.assert_called_once_with(namespace=local)
                    self.assertFalse(path.exists())

    def test_disabled_or_pending_participation_is_not_reported_as_steam_failure(self):
        online = self.online
        for enabled, pending in ((False, False), (False, True), (True, True)):
            for path, method, kwargs in (
                ('/online-leaderboard/steam-status?observe=1', 'get', {}),
                ('/online-leaderboard/steam-login', 'post', {}),
                ('/online-leaderboard/steam-auto-confirm', 'post', {}),
                ('/online-leaderboard/steam-confirm', 'post', {'json': {'code': '12345678'}}),
            ):
                with self.subTest(enabled=enabled, pending=pending, path=path):
                    with patch.object(online, '_base_url', return_value='https://fixture.invalid'), \
                         patch.object(online, 'active_namespace', return_value=SimpleNamespace(network_allowed=True, origin=None)), \
                         patch.object(online, '_settings', return_value=(enabled, None, None, pending, None)), \
                         patch.object(online, '_login_cancel_pending', return_value=False), \
                         patch.object(online, 'start_sync') as sync, \
                         patch.object(online, '_call') as remote, \
                         patch('application.error_reports.report') as report, \
                         patch.object(online, '_AUTO_LOGIN_PROOF', 'fixture-proof'):
                        response = getattr(__main__.app.test_client(), method)(path, **kwargs)
                        self.assertEqual(response.status_code, 409)
                        self.assertEqual(response.get_json(), {'error': 'participation_disabled'})
                        remote.assert_not_called()
                        report.assert_not_called()
                        if path.endswith('steam-login') and pending:
                            sync.assert_called_once()

    def test_other_runtime_failures_still_produce_a_report(self):
        online = self.online
        online._STEAM_FAILURES.clear()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(online, '_base_url', return_value='https://fixture.invalid'), \
             patch.object(online, '_credentials', side_effect=RuntimeError('unexpected')), \
             patch.object(online, 'data_dir', return_value=Path(directory)), \
             patch('application.error_reports.report') as report:
            response = __main__.app.test_client().get('/online-leaderboard/steam-status')
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.get_json()['error'], 'unavailable')
            report.assert_called_once()

    def test_withdrawal_started_during_login_does_not_return_steam_url(self):
        online = self.online
        state = {'pending': False}

        def settings():
            return True, None, None, state['pending'], None

        def remote(*args, **kwargs):
            state['pending'] = True
            return {'url': 'https://steamcommunity.com/openid/login?fixture=1'}

        with patch.object(online, '_base_url', return_value='https://fixture.invalid'), \
             patch.object(online, '_credentials', return_value='fixture-token'), \
             patch.object(online, '_settings', side_effect=settings), \
             patch.object(online, '_login_cancel_pending', return_value=False), \
             patch.object(online, '_language_permission', return_value=0), \
             patch.object(online.init, 'get_selected_language', return_value='eng'), \
             patch.object(online, 'start_sync') as sync, \
             patch.object(online, '_call', side_effect=remote), \
             patch('application.error_reports.report') as report:
            response = __main__.app.test_client().post('/online-leaderboard/steam-login')
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.get_json(), {'error': 'participation_disabled'})
            sync.assert_called_once()
            report.assert_not_called()


if __name__ == '__main__':
    unittest.main()
