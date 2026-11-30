import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application import elden_save_snapshot, local_security, local_test, tracker_presence, error_reports


class LocalTestModeTests(unittest.TestCase):
    def test_only_explicit_development_mode_is_enabled(self):
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}):
            with patch.object(local_test.sys, 'frozen', False, create=True):
                self.assertTrue(local_test.enabled())
            with patch.object(local_test.sys, 'frozen', True, create=True):
                self.assertFalse(local_test.enabled())
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '0'}):
            self.assertFalse(local_test.enabled())

    def test_strict_loopback_origin(self):
        for url in ('http://localhost:8000', 'http://127.0.0.1:8000', 'http://[::1]:8000'):
            self.assertTrue(local_test.is_loopback_url(url), url)
        for url in ('https://eldenringpvp.com', 'http://localhost.evil.test:8000',
                    'http://127.0.0.1:8000/path', 'http://user@localhost:8000',
                    'http://localhost:8000?x=1', 'http://localhost:bad'):
            self.assertFalse(local_test.is_loopback_url(url), url)

    def test_test_browser_origin_is_isolated(self):
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}), patch.object(local_test.sys, 'frozen', False, create=True):
            self.assertTrue(local_security.is_allowed_request('elden-tracker-test.localhost:5000', 'http://elden-tracker-test.localhost:5000'))
            self.assertFalse(local_security.is_allowed_request('localhost:5000'))
            self.assertFalse(local_security.is_allowed_request('elden-tracker.localhost:5000'))
            self.assertFalse(local_security.is_allowed_request('elden-tracker-test.localhost:5000', 'http://localhost:5000'))

    def test_public_workers_are_inert(self):
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}), patch.object(local_test.sys, 'frozen', False, create=True), \
             patch.object(local_test, 'development_origin', return_value=None), \
             patch.object(tracker_presence, 'build_opener') as presence, patch.object(error_reports, 'build_opener') as reports, \
             patch.object(error_reports, '_connect') as database, \
             patch.object(tracker_presence, '_started', False), patch.object(tracker_presence, '_is_tracking'), \
             patch.object(tracker_presence.threading, 'Thread'):
            self.assertFalse(tracker_presence.send_heartbeat())
            tracker_presence.start()
            error_reports.report('application')
            error_reports.start()
            error_reports._send_pending()
            presence.assert_not_called()
            reports.assert_not_called()
            database.assert_not_called()

    def test_game_save_override_is_test_only(self):
        with tempfile.TemporaryDirectory() as temp:
            source = str(Path(temp) / 'real-save')
            env = {'APPDATA': temp, 'ELDEN_TRACKER_GAME_SAVE_SOURCE': source, 'ELDEN_TRACKER_LOCAL_TEST': '1'}
            with patch.dict(os.environ, env), patch.object(local_test.sys, 'frozen', False, create=True):
                self.assertEqual(elden_save_snapshot._source_root(), Path(source))
            with patch.dict(os.environ, {**env, 'ELDEN_TRACKER_LOCAL_TEST': '0'}):
                self.assertEqual(elden_save_snapshot._source_root(), Path(temp) / 'EldenRing')
            with patch.dict(os.environ, {**env, 'ELDEN_TRACKER_GAME_SAVE_SOURCE': 'relative'}), patch.object(local_test.sys, 'frozen', False, create=True):
                with self.assertRaises(elden_save_snapshot.SnapshotError):
                    elden_save_snapshot._source_root()
