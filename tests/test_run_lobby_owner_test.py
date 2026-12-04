import ast
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from application.tools import run_lobby_owner_test as runner


class RequestTests(unittest.TestCase):
    def test_test_and_restore_filters_match_tracker_without_duplicates(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'application/steam_log_auto.py').read_text(encoding='utf-8'))
        values = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == 'COMMAND_FILTER' for target in node.targets)
                  and isinstance(node.value, ast.Constant)]
        self.assertEqual(values, [runner.BASE_FILTER])
        self.assertEqual(runner.TEST_FILTER, runner.BASE_FILTER)
        names = runner.BASE_FILTER.split(',')
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(names.count('GetLobbyOwner'), 1)

    def test_refuses_to_launch_when_steam_session_cannot_be_verified(self):
        session = (42, 'start', Path('steam.exe'))
        with patch.object(runner, 'steam_session', return_value=None), \
             patch.object(runner.subprocess, 'Popen') as launch:
            result = runner.request_filter(session, runner.TEST_FILTER)
        self.assertEqual(result, 'skipped_session_unavailable_or_changed')
        launch.assert_not_called()

    def test_refuses_to_launch_for_a_restarted_session(self):
        session = (42, 'start', Path('steam.exe'))
        with patch.object(runner, 'steam_session', return_value=(42, 'new-start', Path('steam.exe'))), \
             patch.object(runner.subprocess, 'Popen') as launch:
            self.assertEqual(runner.request_filter(session, runner.BASE_FILTER),
                             'skipped_session_unavailable_or_changed')
        launch.assert_not_called()

    def test_requests_filter_without_claiming_steam_confirmed_it(self):
        session = (42, 'start', Path('steam.exe'))
        child = Mock()
        child.wait.return_value = 0
        with patch.object(runner, 'steam_session', return_value=session), \
             patch.object(runner.subprocess, 'Popen', return_value=child) as launch:
            result = runner.request_filter(session, runner.TEST_FILTER)
        self.assertEqual(result, 'launcher_exit_zero')
        self.assertEqual(launch.call_args.args[0], ['steam.exe', '-console', '+log_ipc', runner.TEST_FILTER])

    def test_timeout_remains_uncertain(self):
        session = (42, 'start', Path('steam.exe'))
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired('steam.exe', 15)
        with patch.object(runner, 'steam_session', return_value=session), \
             patch.object(runner.subprocess, 'Popen', return_value=child):
            self.assertEqual(runner.request_filter(session, runner.TEST_FILTER), 'delivery_uncertain')

    def test_elevation_required_is_reported_without_elevation_by_default(self):
        session = (42, 'start', Path('steam.exe'))
        error = OSError('private executable path must not be reported')
        error.winerror = 740
        with patch.object(runner, 'steam_session', return_value=session), \
             patch.object(runner.subprocess, 'Popen', side_effect=error), \
             patch.object(runner, 'request_elevated') as elevated:
            self.assertEqual(runner.request_filter(session, runner.TEST_FILTER), 'not_started_os_error_740')
        elevated.assert_not_called()

    def test_elevation_fallback_requires_opt_in(self):
        session = (42, 'start', Path('steam.exe'))
        error = OSError('not displayed')
        error.winerror = 740
        with patch.object(runner, 'steam_session', return_value=session), \
             patch.object(runner.subprocess, 'Popen', side_effect=error), \
             patch.object(runner, 'request_elevated', return_value='launcher_exit_zero_elevated') as elevated:
            self.assertEqual(runner.request_filter(session, runner.TEST_FILTER, allow_elevation=True),
                             'launcher_exit_zero_elevated')
        elevated.assert_called_once_with(session, runner.TEST_FILTER)

    def test_elevation_rechecks_steam_session_before_shell(self):
        from win32com.shell import shell
        session = (42, 'start', Path('steam.exe'))
        with patch.object(runner, 'steam_session', return_value=None), \
             patch.object(shell, 'ShellExecuteEx') as launch:
            self.assertEqual(runner.request_elevated(session, runner.TEST_FILTER),
                             'skipped_session_unavailable_or_changed')
        launch.assert_not_called()

    def test_user_refusing_uac_is_distinct(self):
        from win32com.shell import shell
        session = (42, 'start', Path('steam.exe'))
        error = OSError('not displayed')
        error.winerror = 1223
        with patch.object(runner, 'steam_session', return_value=session), \
             patch.object(shell, 'ShellExecuteEx', side_effect=error):
            self.assertEqual(runner.request_elevated(session, runner.TEST_FILTER), 'elevation_refused')


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.log = self.folder / 'ipc.log'
        self.output = self.folder / 'report.json'
        self.log.write_text('', encoding='utf-8')
        self.session = (42, 'start', Path('steam.exe'))

    def report(self):
        return json.loads(self.output.read_text(encoding='utf-8'))

    def test_closed_steam_creates_no_report_and_sends_no_request(self):
        with patch.object(runner, 'steam_session', return_value=None), \
             patch.object(runner, 'request_filter') as request:
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 2)
        request.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_missing_log_does_not_change_filter(self):
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter') as request:
            self.assertEqual(runner.run_capture(self.folder / 'missing', self.output, 1), 1)
        request.assert_not_called()
        self.assertEqual(self.report()['capture_error'], 'log_unavailable_before_request')

    def test_ctrl_c_requests_restoration_and_writes_report(self):
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter', side_effect=['launcher_exit_zero', 'launcher_exit_zero']) as request, \
             patch.object(runner.time, 'sleep', side_effect=KeyboardInterrupt):
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 0)
        self.assertEqual([x.args[1] for x in request.call_args_list], [runner.TEST_FILTER, runner.BASE_FILTER])
        self.assertTrue(self.report()['interrupted'])
        self.assertEqual(self.report()['restore_request'], 'launcher_exit_zero')

    def test_uncertain_filter_request_still_attempts_restoration(self):
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter', side_effect=['delivery_uncertain', 'launcher_exit_zero']) as request:
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 1)
        self.assertEqual([x.args[1] for x in request.call_args_list], [runner.TEST_FILTER, runner.BASE_FILTER])
        self.assertEqual(self.report()['filter_request'], 'delivery_uncertain')

    def test_ctrl_c_during_filter_request_still_attempts_restoration(self):
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter', side_effect=[KeyboardInterrupt(), 'launcher_exit_zero']) as request:
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 1)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(self.report()['filter_request'], 'delivery_uncertain')
        self.assertTrue(self.report()['interrupted'])

    def test_failed_restoration_is_an_error(self):
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter', side_effect=['launcher_exit_zero', 'skipped_session_unavailable_or_changed']), \
             patch.object(runner.time, 'sleep', side_effect=KeyboardInterrupt):
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 1)
        self.assertEqual(self.report()['restore_request'], 'skipped_session_unavailable_or_changed')

    def test_runtime_log_error_is_reported_even_if_restoration_requested(self):
        calls = []
        def fake_request(session, filter_text, allow_elevation=False):
            calls.append(filter_text)
            if len(calls) == 1:
                self.log.unlink()
            return 'launcher_exit_zero'
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter', side_effect=fake_request), \
             patch.object(runner.time, 'sleep', side_effect=KeyboardInterrupt):
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 1)
        self.assertEqual(self.report()['capture_error'], 'log_read_errors')

    def test_owner_is_compared_to_local_account_without_exporting_its_id(self):
        calls = []
        def fake_request(session, filter_text, allow_elevation=False):
            calls.append(filter_text)
            if len(calls) == 1:
                with self.log.open('a', encoding='utf-8') as stream:
                    stream.write('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:123]) = [U:1:456]\n')
            return 'launcher_exit_zero'
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner.diagnostic, 'read_local_user', return_value=456), \
             patch.object(runner, 'request_filter', side_effect=fake_request), \
             patch.object(runner.time, 'sleep', side_effect=KeyboardInterrupt):
            self.assertEqual(runner.run_capture(self.log, self.output, 1), 0)
        result = self.report()
        self.assertEqual(result['local_user_comparison'], 'available')
        self.assertTrue(result['events'][0]['owner_is_local'])
        self.assertNotIn(str(runner.diagnostic.STEAM_BASE + 456), json.dumps(result))

    def test_existing_report_is_not_overwritten(self):
        self.output.write_text('private data', encoding='utf-8')
        with patch.object(runner, 'steam_session', return_value=self.session), \
             patch.object(runner, 'request_filter') as request:
            with self.assertRaises(Exception):
                runner.run_capture(self.log, self.output, 1)
        request.assert_not_called()
        self.assertEqual(self.output.read_text(encoding='utf-8'), 'private data')


if __name__ == '__main__':
    unittest.main()
