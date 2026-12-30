"""Isolated checks for exception hooks; never use the user's diagnostics."""
import logging
import sys
import types
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from flask import Flask, got_request_exception

from application import diagnostic_hooks


class DiagnosticHookTests(unittest.TestCase):
    def test_install_registers_one_handler_and_preserves_existing_hooks(self):
        root = logging.getLogger()
        original_sys, original_thread = Mock(), Mock()
        with patch.object(diagnostic_hooks, '_handler', None), \
             patch.object(diagnostic_hooks, '_previous_sys_hook', None), \
             patch.object(diagnostic_hooks, '_previous_thread_hook', None), \
             patch('sys.excepthook', original_sys), \
             patch('threading.excepthook', original_thread), \
             patch('application.error_log.record_diagnostic') as record:
            try:
                diagnostic_hooks.install()
                installed = diagnostic_hooks._handler
                diagnostic_hooks.install()
                self.assertEqual(root.handlers.count(installed), 1)
                logging.getLogger('application.synthetic').error('secret %s', 'personal')
                self.assertEqual(record.call_count, 1)
                self.assertEqual(record.call_args.args, ('application', 'logging_error'))
                self.assertNotIn('secret', repr(record.call_args))
                self.assertNotIn('personal', repr(record.call_args))
                self.assertIs(diagnostic_hooks._previous_sys_hook, original_sys)
                self.assertIs(diagnostic_hooks._previous_thread_hook, original_thread)
            finally:
                root.removeHandler(diagnostic_hooks._handler)

    def test_request_exception_records_only_allowlisted_metadata(self):
        try:
            exec(compile("raise ValueError('secret pseudo http://example.invalid')",
                         'C:/synthetic/functions.py', 'exec'))
        except ValueError as error:
            with patch('application.error_log.record_diagnostic') as record:
                diagnostic_hooks.report_request_exception(None, error)
        self.assertEqual(record.call_args.args, ('application', 'request_exception'))
        self.assertEqual(record.call_args.kwargs['exception'], 'ValueError')
        self.assertEqual(record.call_args.kwargs['source'], 'functions.py')
        self.assertEqual(record.call_args.kwargs['line'], 1)
        self.assertNotIn('secret', repr(record.call_args))
        self.assertNotIn('example.invalid', repr(record.call_args))

    def test_flask_500_is_reported_once_and_default_logging_is_not_duplicated(self):
        app = Flask('synthetic-diagnostics')
        app.config['PROPAGATE_EXCEPTIONS'] = False
        diagnostic_hooks.register_flask_logger(app.logger.name)
        handler = diagnostic_hooks.DiagnosticLogHandler()
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(diagnostic_hooks._app_logger_names.discard, app.logger.name)
        got_request_exception.connect(diagnostic_hooks.report_request_exception, app, weak=False)
        self.addCleanup(got_request_exception.disconnect, diagnostic_hooks.report_request_exception, app)

        @app.route('/test')
        def fail():
            raise RuntimeError('private request payload')

        with patch('application.error_log.record_diagnostic') as record:
            response = app.test_client().get('/test')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(record.call_count, 1)
        self.assertEqual(record.call_args.args, ('application', 'request_exception'))
        self.assertNotIn('private request payload', repr(record.call_args))

    def test_app_logger_captures_site_without_log_message_and_skips_duplicate_marker(self):
        handler = diagnostic_hooks.DiagnosticLogHandler()
        info = logging.LogRecord('application.steam_history', logging.ERROR,
                                 'C:/Users/private/steam_history.py', 123,
                                 'Private name %s', ('secret',), None, 'persist')
        with patch('application.error_log.record_diagnostic') as record:
            handler.handle(info)
            info.tracker_diagnostic_handled = True
            handler.handle(info)
        self.assertEqual(record.call_count, 1)
        self.assertEqual(record.call_args.args, ('application', 'logging_error'))
        self.assertEqual(record.call_args.kwargs['source'], 'steam_history.py')
        self.assertEqual(record.call_args.kwargs['line'], 123)
        self.assertNotIn('private', repr(record.call_args).lower())
        self.assertNotIn('secret', repr(record.call_args).lower())

    def test_diagnostic_failure_does_not_reenter_logging_or_escape(self):
        handler = diagnostic_hooks.DiagnosticLogHandler()
        info = logging.LogRecord('application.steam_history', logging.ERROR,
                                 'C:/synthetic/steam_history.py', 123,
                                 'synthetic', (), None, 'persist')
        with patch('application.error_log.record_diagnostic', side_effect=OSError('synthetic')):
            handler.handle(info)

    def test_logged_exception_uses_allowlisted_trace_source_without_private_data(self):
        handler = diagnostic_hooks.DiagnosticLogHandler()
        try:
            exec(compile("raise ValueError('private player and path')",
                         'C:/private/steam_history.py', 'exec'))
        except ValueError:
            info = logging.LogRecord('application.synthetic', logging.ERROR,
                                     'C:/private/unlisted.py', 123,
                                     'private log %s', ('secret',), sys.exc_info())
            with patch('application.error_log.record_diagnostic') as record:
                handler.handle(info)
        self.assertEqual(record.call_args.kwargs['source'], 'steam_history.py')
        self.assertEqual(record.call_args.kwargs['line'], 1)
        self.assertEqual(record.call_args.kwargs['exception'], 'ValueError')
        self.assertNotIn('private', repr(record.call_args).lower())
        self.assertNotIn('secret', repr(record.call_args).lower())

    def test_logged_http_exception_records_only_its_numeric_status(self):
        handler = diagnostic_hooks.DiagnosticLogHandler()
        try:
            failure = HTTPError('https://private.invalid/private-token', 409, 'private user', {}, None)
            failure.tracker_observation_reason = 'observation_consent_unavailable'
            raise failure
        except HTTPError as error:
            info = logging.LogRecord('application.synthetic', logging.ERROR,
                                     'C:/private/online_leaderboard.py', 123,
                                     'secret %s', ('private',), sys.exc_info())
            with patch('application.error_log.record_diagnostic') as record:
                handler.handle(info)
            error.close()
        self.assertEqual(record.call_args.kwargs['category'], 'http')
        self.assertEqual(record.call_args.kwargs['exception'], 'HTTPError')
        self.assertEqual(record.call_args.kwargs['http_status'], 409)
        self.assertEqual(record.call_args.kwargs['remote_reason'], 'observation_consent_unavailable')
        self.assertNotIn('private', repr(record.call_args).lower())
        self.assertNotIn('secret', repr(record.call_args).lower())

    def test_scoped_store_error_keeps_fixed_source_without_message(self):
        for source in ('steam_observation_store_scope.py', 'store_observation_policy.py'):
            with self.subTest(source=source):
                try:
                    exec(compile("raise RuntimeError('private user and token')",
                                 'C:/private/' + source, 'exec'))
                except RuntimeError as error:
                    with patch('application.error_log.record_diagnostic') as record:
                        diagnostic_hooks.report_request_exception(None, error)
                self.assertEqual(record.call_args.kwargs['source'], source)
                self.assertEqual(record.call_args.kwargs['line'], 1)
                self.assertNotIn('private', repr(record.call_args).lower())

    def test_exception_hooks_preserve_prior_hooks_and_do_not_repeat_startup_report(self):
        old_sys, old_thread = Mock(), Mock()
        args = types.SimpleNamespace(exc_type=RuntimeError, exc_value=RuntimeError('sensitive'),
                                     exc_traceback=None, thread=types.SimpleNamespace(name='worker'))
        with patch.object(diagnostic_hooks, '_previous_sys_hook', old_sys), \
             patch.object(diagnostic_hooks, '_previous_thread_hook', old_thread), \
             patch.object(diagnostic_hooks, '_already_reported', args.exc_value), \
             patch('application.error_log.record_diagnostic') as record:
            diagnostic_hooks._sys_exception_hook(RuntimeError, args.exc_value, None)
            self.assertFalse(record.called)
            diagnostic_hooks._thread_exception_hook(args)
        old_sys.assert_called_once_with(RuntimeError, args.exc_value, None)
        old_thread.assert_called_once_with(args)
        self.assertEqual(record.call_args.args, ('application', 'thread_exception'))
        self.assertNotIn('sensitive', repr(record.call_args))

    def test_report_worker_exception_is_local_only_to_avoid_recursion(self):
        args = types.SimpleNamespace(exc_type=RuntimeError, exc_value=RuntimeError('sensitive'),
                                     exc_traceback=None, thread=types.SimpleNamespace(name='error-reports'))
        with patch.object(diagnostic_hooks, '_previous_thread_hook', None), \
             patch('application.error_log.record_diagnostic') as record:
            diagnostic_hooks._thread_exception_hook(args)
        self.assertFalse(record.call_args.kwargs['report'])


if __name__ == '__main__':
    unittest.main()
