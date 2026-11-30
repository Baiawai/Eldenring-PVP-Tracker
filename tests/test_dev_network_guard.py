"""Development localhost must never send private state to the public site."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import error_reports, local_test, tracker_presence


class DevelopmentNetworkGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='tracker-network-guard-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / 'project-config.json'
        self.data = self.root / 'data'
        self.data.mkdir()
        self.data_config = self.data / 'leaderboard-config.json'

    @staticmethod
    def write_config(path, url):
        path.write_text(json.dumps({'environment': 'selected', 'urls': {'selected': url}}), encoding='utf-8')

    def test_project_config_precedes_data_and_invalid_project_never_falls_back(self):
        self.write_config(self.data_config, 'https://eldenringpvp.com')
        self.write_config(self.project, 'http://127.0.0.1:8000')
        self.assertEqual(local_test.development_origin(self.project, self.data), 'http://127.0.0.1:8000')
        self.project.write_text('{invalid', encoding='utf-8')
        self.assertIsNone(local_test.development_origin(self.project, self.data))
        self.project.unlink()
        self.assertIsNone(local_test.development_origin(self.project, self.data))
        self.write_config(self.data_config, 'http://localhost:8000')
        self.assertEqual(local_test.development_origin(self.project, self.data), 'http://localhost:8000')
        self.data_config.unlink()
        self.assertIsNone(local_test.development_origin(self.project, self.data))
        self.assertIsNone(local_test.development_origin(self.project, self.data, isolated=True))

    def test_only_store_package_may_use_public_background_transport(self):
        from application import runtime_paths
        for frozen, store, blocked in ((False, False, True), (False, True, True),
                                       (True, False, True), (True, True, False)):
            with self.subTest(frozen=frozen, store=store), \
                 patch.object(local_test.sys, 'frozen', frozen, create=True), \
                 patch.object(runtime_paths, 'STORE_BUILD', store):
                self.assertEqual(local_test.public_transport_blocked(), blocked)

    def test_malformed_urls_do_not_authorize_public_or_fallback(self):
        for url in ('http://localhost:bad', 'http://user@localhost:8000',
                    'http://localhost:8000?token=fixture', 'http://external.example', ''):
            with self.subTest(url=url):
                self.write_config(self.project, url)
                self.assertIsNone(local_test.development_origin(self.project, self.data))
        self.project.write_text('[]', encoding='utf-8')
        self.assertIsNone(local_test.development_origin(self.project, self.data))

    def test_local_mode_starts_activity_worker_but_not_public_transports(self):
        with patch.object(local_test, 'public_transport_blocked', return_value=True), \
             patch.object(tracker_presence, 'installation_id') as ident, \
             patch.object(tracker_presence, 'build_opener') as presence, \
             patch.object(error_reports, '_connect') as reports_db, \
             patch.object(error_reports, 'build_opener') as reports, \
             patch.object(tracker_presence, '_started', False), patch.object(tracker_presence, '_is_tracking'), \
             patch.object(error_reports.threading, 'Thread') as thread:
            self.assertFalse(tracker_presence.send_heartbeat(True))
            tracker_presence.start()
            error_reports.start()
            error_reports.report('application')
            error_reports._send_pending()
            ident.assert_not_called()
            presence.assert_not_called()
            reports_db.assert_not_called()
            reports.assert_not_called()
            thread.assert_called_once()
            self.assertEqual(thread.call_args.kwargs['name'], 'tracker-presence')
            thread.return_value.start.assert_called_once()

    def test_existing_error_queue_is_preserved_when_mode_becomes_local(self):
        database = self.root / 'reports.db'
        with patch.object(error_reports, 'database_path', return_value=database):
            error_reports._enqueue(error_reports._payload('application', 'other', None))
            with patch.object(local_test, 'public_transport_blocked', return_value=True), \
                 patch.object(error_reports, 'build_opener') as opener:
                error_reports._send_pending()
                opener.assert_not_called()
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 1)

    def test_heartbeat_rechecks_when_configuration_changes_before_send(self):
        with patch.object(local_test, 'public_transport_blocked', side_effect=[False, True]), \
             patch.object(tracker_presence, 'installation_id', return_value='fixture'), \
             patch.object(tracker_presence, 'build_opener') as opener:
            self.assertFalse(tracker_presence.send_heartbeat(True))
            opener.assert_not_called()

    def test_recheck_blocks_already_queued_report_before_opening_network(self):
        database = self.root / 'reports.db'
        with patch.object(error_reports, 'database_path', return_value=database):
            error_reports._enqueue(error_reports._payload('application', 'other', None))
            with patch.object(local_test, 'public_transport_blocked', side_effect=[False, True]), \
                 patch.object(error_reports, 'build_opener') as opener:
                error_reports._send_pending()
                opener.assert_not_called()
            with closing(sqlite3.connect(database)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
