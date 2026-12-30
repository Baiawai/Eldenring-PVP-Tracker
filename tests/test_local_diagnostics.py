"""Local and remote diagnostic bridging without real user data or networking."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from application import error_log, error_reports, local_test


class LocalDiagnosticTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = self.root / 'data' / 'tracker-errors.log'
        error_log._DIAGNOSTIC_RECENT.clear()
        error_log._DIAGNOSTIC_COUNT = 0
        error_log._PING_LOG_RECENT.clear()
        error_log._PING_LOG_COUNT = 0
        error_log._PING_REPORT_COUNT = 0
        self.addCleanup(error_log._DIAGNOSTIC_RECENT.clear)
        self.addCleanup(error_log._PING_LOG_RECENT.clear)
        self.addCleanup(setattr, error_log, '_DIAGNOSTIC_COUNT', 0)
        self.addCleanup(setattr, error_log, '_PING_LOG_COUNT', 0)
        self.addCleanup(setattr, error_log, '_PING_REPORT_COUNT', 0)
        selection = patch.object(error_log, 'selected_log', return_value=(self.log, False))
        selection.start()
        self.addCleanup(selection.stop)
        temporary_dir = patch.object(error_log.tempfile, 'gettempdir', return_value=str(self.root))
        temporary_dir.start()
        self.addCleanup(temporary_dir.stop)
        reporting = patch('application.error_reports.report')
        self.report = reporting.start()
        self.addCleanup(reporting.stop)

    def test_allowed_browser_fields_are_recorded_and_reported_without_free_text(self):
        self.assertTrue(error_log.record_diagnostic(
            'browser', 'uncaught', category='browser', source='app.js', line=123,
            exception='ReferenceError'))
        value = self.log.read_text(encoding='utf-8')
        self.assertIn('diagnostic=browser:uncaught', value)
        self.assertIn('source=app.js line=123 exception=ReferenceError', value)
        self.report.assert_called_once()
        stage, category, detail = self.report.call_args.args
        self.assertEqual((stage, category), ('application', 'browser'))
        self.assertEqual(str(detail), 'diagnostic=browser:uncaught source=app.js line=123 exception=ReferenceError')

    def test_lock_contention_keeps_its_bounded_exception_type(self):
        self.assertTrue(error_log.record_diagnostic(
            'application', 'logging_error', source='steam_history.py', line=210,
            exception='BlockingIOError'))
        detail = str(self.report.call_args.args[2])
        self.assertIn('source=steam_history.py line=210 exception=BlockingIOError', detail)
        self.assertIn('exception=BlockingIOError', self.log.read_text(encoding='utf-8'))

    def test_untrusted_fields_cannot_enter_either_destination(self):
        self.assertTrue(error_log.record_diagnostic(
            'application', 'thread_exception', category='secret player name',
            source='C:/private/secret.js', line=123, exception='secret user', code='secret address'))
        value = self.log.read_text(encoding='utf-8')
        self.assertNotIn('secret', value)
        self.assertNotIn('source=', value)
        self.assertNotIn('line=', value)
        self.assertNotIn('winerror=', value)
        self.assertNotIn('exception=', value)
        self.assertEqual(self.report.call_args.args[1], 'other')
        self.assertNotIn('secret', str(self.report.call_args.args[2]))
        self.assertFalse(error_log.record_diagnostic('private name', 'failed'))
        self.assertFalse(error_log.record_diagnostic('browser', 'private name'))
        self.assertEqual(self.report.call_count, 1)

    def test_http_status_is_bounded_and_distinguishes_reports(self):
        for status in (409, 503):
            self.assertTrue(error_log.record_diagnostic(
                'application', 'logging_error', category='http',
                source='online_leaderboard.py', line=574, exception='HTTPError',
                http_status=status))
        self.assertEqual([call.args[3] for call in self.report.call_args_list], [409, 503])
        for status in (True, 600, 'private'):
            error_log._DIAGNOSTIC_RECENT.clear()
            self.assertTrue(error_log.record_diagnostic(
                'application', 'logging_error', category='http',
                exception='HTTPError', http_status=status))
            self.assertEqual(len(self.report.call_args.args), 3)
        self.assertNotIn('private', self.log.read_text(encoding='utf-8'))

    def test_http_remote_reason_accepts_only_fixed_409_observation_labels(self):
        self.assertTrue(error_log.record_diagnostic(
            'application', 'logging_error', category='http', exception='HTTPError',
            http_status=409, remote_reason='observation_consent_unavailable'))
        call = self.report.call_args.args
        self.assertEqual(call[3], 409)
        self.assertIn('remote_reason=observation_consent_unavailable', str(call[2]))
        for reason, status in (('private-user', 409), ('participation_changed', 503)):
            self.assertTrue(error_log.record_diagnostic(
                'application', 'logging_error', category='http', exception='HTTPError',
                http_status=status, remote_reason=reason))
            self.assertNotIn('remote_reason=', str(self.report.call_args.args[2]))
        self.assertNotIn('private-user', self.log.read_text(encoding='utf-8'))

    def test_capture_fallback_is_bounded_and_never_accepts_arbitrary_text(self):
        self.assertTrue(error_log.record_diagnostic('capture_wgc', 'blank_frame', fallback='screen'))
        self.assertEqual(str(self.report.call_args.args[2]), 'diagnostic=capture_wgc:blank_frame fallback=screen')
        self.assertTrue(error_log.record_diagnostic('capture_wgc', 'blank_frame', fallback='private user'))
        self.assertNotIn('private user', self.log.read_text(encoding='utf-8'))
        self.assertNotIn('private user', str(self.report.call_args.args[2]))
        self.assertTrue(error_log.record_diagnostic('capture_ocr', 'failed', fallback='screen'))
        self.assertNotIn('fallback=', str(self.report.call_args.args[2]))

    def test_helper_timeout_phase_is_bounded_and_distinguishes_reports(self):
        for phase in ('snapshot', 'shutdown'):
            self.assertTrue(error_log.record_diagnostic(
                'steam_helper', 'timeout', category='timeout', helper_phase=phase))
            self.assertIn('helper_phase=' + phase, str(self.report.call_args.args[2]))
        self.assertEqual(self.report.call_count, 2)
        self.assertTrue(error_log.record_diagnostic(
            'steam_helper', 'timeout', category='timeout', helper_phase='private-user'))
        self.assertNotIn('helper_phase=', str(self.report.call_args.args[2]))
        self.assertNotIn('private-user', self.log.read_text(encoding='utf-8'))
        self.assertTrue(error_log.record_diagnostic(
            'steam_helper', 'failed', helper_phase='snapshot'))
        self.assertNotIn('helper_phase=', str(self.report.call_args.args[2]))

    def test_repeated_and_concurrent_events_are_bounded(self):
        def emit(_):
            return error_log.record_diagnostic('capture_wgc', 'failed')
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(emit, range(32)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(self.log.read_text(encoding='utf-8').splitlines()), 1)
        self.assertEqual(self.report.call_count, 1)
        with patch.object(error_log, '_DIAGNOSTIC_MAX_PER_RUN', 1):
            self.assertFalse(error_log.record_diagnostic('capture_ocr', 'failed'))
        self.assertEqual(self.report.call_count, 1)

    def test_temporary_fallback_and_remote_reporting_when_local_unavailable(self):
        self.log.mkdir(parents=True)
        self.assertTrue(error_log.record_diagnostic('steam_helper', 'failed'))
        fallback = self.root / 'Elden Ring PvP Tracker' / 'tracker-errors.log'
        self.assertIn('diagnostic=steam_helper:failed', fallback.read_text(encoding='utf-8'))
        self.assertEqual(self.report.call_args.args[:2], ('steam_status', 'other'))
        fallback.unlink()
        fallback.mkdir()
        self.assertFalse(error_log.record_diagnostic('capture_ocr', 'timeout', category='timeout'))
        self.assertEqual(self.report.call_args.args[:2], ('capture', 'timeout'))

    def test_disabled_report_does_not_send_and_reporting_failure_never_escapes(self):
        self.assertTrue(error_log.record_diagnostic('browser', 'unhandled_rejection', report=False))
        self.report.assert_not_called()
        self.report.side_effect = RuntimeError('private exception')
        self.assertTrue(error_log.record_diagnostic('application', 'thread_exception'))
        self.assertNotIn('private exception', self.log.read_text(encoding='utf-8'))

    def test_existing_traceback_is_kept_local_and_uses_fallback_without_appdata(self):
        with patch.object(error_log, 'selected_log', side_effect=KeyError('APPDATA')):
            path = error_log.append_local_details('synthetic private trace', label='initialization')
        fallback = self.root / 'Elden Ring PvP Tracker' / 'tracker-errors.log'
        self.assertEqual(path, fallback)
        self.assertIn('initialization\nsynthetic private trace', fallback.read_text(encoding='utf-8'))
        self.report.assert_not_called()
        self.assertIsNone(error_log.append_local_details('details', label='untrusted label'))

    def test_existing_ping_diagnostic_also_reports_without_private_details(self):
        error_log.record_ping_failure('helper_stream', 'timeout', 5,
                                      progress='before_chat', event_thread='event_thread_failed')
        value = self.log.read_text(encoding='utf-8')
        self.assertIn('Steam ping stage=helper_stream reason=timeout code=5', value)
        self.assertEqual(len(value.splitlines()), 1)
        stage, category, detail = self.report.call_args.args
        self.assertEqual((stage, category), ('steam_status', 'timeout'))
        self.assertEqual(str(detail), 'diagnostic=steam_ping:timeout ping_stage=helper_stream winerror=5 '
                                      'progress=before_chat event_thread=event_thread_failed')
        error_log.record_ping_failure('helper_stream', 'timeout', 5,
                                      progress='before_chat', event_thread='event_thread_failed')
        self.assertEqual(self.report.call_count, 1)
        error_log.record_ping_failure('launch', 'refused')
        self.assertEqual(self.report.call_count, 1)

    def test_ping_reports_even_when_neither_log_is_writable_but_deduplicates(self):
        self.log.mkdir(parents=True)
        fallback = self.root / 'Elden Ring PvP Tracker' / 'tracker-errors.log'
        fallback.mkdir(parents=True)
        with patch.object(error_log.time, 'monotonic', side_effect=(1, 2)):
            error_log.record_ping_failure('helper_stream', 'failed')
            error_log.record_ping_failure('helper_stream', 'failed')
        self.assertEqual(self.report.call_count, 1)
        self.assertEqual(error_log._PING_LOG_COUNT, 0)
        self.assertEqual(self.report.call_args.args[:2], ('steam_status', 'other'))
        # A temporary disk failure must not stop a later local retry.
        self.log.rmdir()
        error_log.record_ping_failure('helper_stream', 'failed')
        self.assertIn('Steam ping stage=helper_stream reason=failed', self.log.read_text(encoding='utf-8'))

    def test_ping_remote_quota_is_independent_from_local_quota(self):
        with patch.object(error_log, '_PING_LOG_MAX_PER_RUN', 1):
            error_log.record_ping_failure('launch', 'refused')
            error_log.record_ping_failure('helper_stream', 'failed')
            error_log.record_ping_failure('helper_stream', 'timeout')
        self.assertEqual(len(self.log.read_text(encoding='utf-8').splitlines()), 1)
        self.assertEqual(self.report.call_count, 1)


class DiagnosticReportConsentTests(unittest.TestCase):
    def test_existing_opt_out_prevents_send_but_keeps_local_log(self):
        class ImmediateThread:
            def __init__(self, *, target, **_):
                self.target = target

            def start(self):
                self.target()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'tracker-errors.log'
            database = root / 'reports.db'
            fake_init = ModuleType('application.init')
            fake_init.get_selected_language = lambda: 'eng'
            error_log._DIAGNOSTIC_RECENT.clear()
            error_log._DIAGNOSTIC_COUNT = 0
            self.addCleanup(error_log._DIAGNOSTIC_RECENT.clear)
            self.addCleanup(setattr, error_log, '_DIAGNOSTIC_COUNT', 0)
            with patch.object(error_log, 'selected_log', return_value=(path, False)), \
                 patch.object(error_reports, 'database_path', return_value=database), \
                 patch.object(local_test, 'public_transport_blocked', return_value=False), \
                 patch.dict(sys.modules, {'application.init': fake_init}), \
                 patch.object(error_reports.threading, 'Thread', ImmediateThread), \
                 patch.object(error_reports, 'start', side_effect=error_reports._send_pending), \
                 patch.object(error_reports.service_contract, 'public_url', return_value='https://invalid.example/fixture'), \
                 patch.object(error_reports, 'build_opener') as opener:
                opener.return_value.open.return_value.__enter__.return_value.status = 204
                error_reports.set_enabled(False)
                self.assertTrue(error_log.record_diagnostic('browser', 'uncaught', category='browser'))
                self.assertIn('diagnostic=browser:uncaught', path.read_text(encoding='utf-8'))
                opener.assert_not_called()
                with closing(sqlite3.connect(database)) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 0)

                error_reports.set_enabled(True)
                self.assertTrue(error_log.record_diagnostic('browser', 'unhandled_rejection', category='browser'))
                opener.assert_called_once()
                request = opener.return_value.open.call_args.args[0]
                payload = json.loads(request.data)
                self.assertEqual(payload['stage'], 'application')
                self.assertEqual(payload['category'], 'browser')
                self.assertIn('diagnostic=browser:unhandled_rejection', payload['details'])
                with closing(sqlite3.connect(database)) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM pending').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
