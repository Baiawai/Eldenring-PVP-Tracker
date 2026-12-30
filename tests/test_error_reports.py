from tests.support.service_contract_fixture import contract_patch
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from urllib.error import URLError
from application import error_reports, local_test


class ErrorReportsTests(unittest.TestCase):
    def setUp(self):
        contract = contract_patch()
        contract.start()
        self.addCleanup(contract.stop)
        guard = patch.object(local_test, 'public_transport_blocked', return_value=False)
        guard.start()
        self.addCleanup(guard.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'reports.db'
        self.patch = patch.object(error_reports, 'database_path', return_value=self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_payload_excludes_sensitive_error_messages_and_paths(self):
        try:
            raise FileNotFoundError('C:/Users/secret/token=private player=SteamPlayer')
        except FileNotFoundError as error:
            payload = error_reports._payload('capture', 'storage', error)
        raw = json.dumps(payload)
        self.assertEqual(payload['exception'], 'FileNotFoundError')
        self.assertNotIn('secret', raw)
        self.assertNotIn('private', raw)
        self.assertNotIn('SteamPlayer', raw)
        self.assertNotIn('line', payload)  # Test paths are outside the approved application files.

    def test_detail_contains_a_redacted_trace_and_exception_chain(self):
        try:
            try:
                raise ValueError('token=secret HTTP request failed 2001:db8::1')
            except ValueError as cause:
                raise RuntimeError('Cannot open C:/Users/Alice/private.db email=test@example.com') from cause
        except RuntimeError as error:
            details = error_reports._payload('capture', 'other', error)['details']
        self.assertIn('ValueError', details)
        self.assertIn('RuntimeError', details)
        self.assertIn('Traceback', details)
        self.assertIn('HTTP request failed', details)
        self.assertNotIn('secret', details)
        self.assertNotIn('2001:db8::1', details)
        self.assertNotIn('Alice', details)
        self.assertNotIn('test@example.com', details)

    def test_deduplicates_bounds_and_deleting_pending_on_opt_out(self):
        payload = error_reports._payload('capture', 'other', ValueError('secret'))
        error_reports._enqueue(payload)
        error_reports._enqueue(error_reports._payload('capture', 'other', ValueError('another secret')))
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 1)
        error_reports.set_enabled(False)
        error_reports._enqueue(error_reports._payload('capture', 'other'))
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 0)
        self.assertFalse(error_reports.enabled())

    def test_fixed_diagnostics_keep_distinct_causes_without_changing_other_deduplication(self):
        for message in ('diagnostic=browser:uncaught source=app.js line=42',
                        'diagnostic=browser:uncaught source=app.js line=42',
                        'diagnostic=browser:unhandled_rejection',
                        'diagnostic=browser:uncaught source=app.js line=43'):
            error_reports._enqueue(error_reports._payload('application', 'browser', RuntimeError(message)))
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute('SELECT payload FROM pending').fetchall()
        self.assertEqual(len(rows), 3)
        details = [json.loads(row[0])['details'] for row in rows]
        self.assertTrue(any('browser:unhandled_rejection' in item for item in details))
        self.assertTrue(any('line=42' in item for item in details))
        self.assertTrue(any('line=43' in item for item in details))

    def test_capture_fallback_outcomes_are_distinct_and_bounded(self):
        for fallback in ('screen', 'screen', 'failed', 'waiting'):
            message = 'diagnostic=capture_wgc:blank_frame fallback=' + fallback
            error_reports._enqueue(error_reports._payload('capture', 'other', RuntimeError(message)))
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute('SELECT payload FROM pending').fetchall()
        self.assertEqual(len(rows), 3)
        details = [json.loads(row[0])['details'] for row in rows]
        self.assertTrue(all(any('fallback=' + value in item for item in details)
                            for value in ('screen', 'failed', 'waiting')))

    def test_helper_timeout_phases_remain_distinct_and_old_report_still_works(self):
        for phase in ('snapshot', 'shutdown', 'snapshot', None):
            detail = 'diagnostic=steam_helper:timeout' + (' helper_phase=' + phase if phase else '')
            error_reports._enqueue(error_reports._payload('steam_status', 'timeout', RuntimeError(detail)))
        with closing(sqlite3.connect(self.path)) as db:
            details = [json.loads(row[0])['details'] for row in db.execute('SELECT payload FROM pending')]
        self.assertEqual(len(details), 3)
        self.assertTrue(any('helper_phase=snapshot' in detail for detail in details))
        self.assertTrue(any('helper_phase=shutdown' in detail for detail in details))
        self.assertTrue(any(detail == 'RuntimeError: diagnostic=steam_helper:timeout' for detail in details))

    def test_scoped_http_conflict_reasons_keep_distinct_diagnostic_reports(self):
        for reason in ('participation_changed', 'observation_consent_unavailable', 'participation_changed'):
            message = 'diagnostic=application:logging_error exception=HTTPError remote_reason=' + reason
            error_reports._enqueue(error_reports._payload('application', 'http', RuntimeError(message), 409))
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute('SELECT payload FROM pending').fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(json.loads(row[0])['http_status'] == 409 for row in rows))

    def test_queue_is_bounded(self):
        for status in range(100, 100 + error_reports.MAX_PENDING + 5):
            error_reports._enqueue(error_reports._payload('steam_login', 'http', status=status))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], error_reports.MAX_PENDING)

    def test_failure_keeps_pending_and_expired_reports_are_deleted(self):
        error_reports._enqueue(error_reports._payload('steam_login', 'network'))
        with patch.object(error_reports, 'build_opener') as opener:
            opener.return_value.open.side_effect = URLError('unavailable')
            error_reports._send_pending()
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 1)
            db.execute('UPDATE pending SET created = ?', (int(time.time()) - error_reports.MAX_AGE - 1,))
        error_reports._send_pending()
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 0)
