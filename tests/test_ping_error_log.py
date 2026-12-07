"""Local ping diagnostics are bounded and contain no peer information."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from application import error_log
from tests.test_store_ping import load_peer_tracking


class PingErrorLogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'tracker-errors.log'
        error_log._PING_LOG_RECENT.clear()
        error_log._PING_LOG_COUNT = 0
        self.addCleanup(error_log._PING_LOG_RECENT.clear)
        self.addCleanup(setattr, error_log, '_PING_LOG_COUNT', 0)
        selection = patch.object(error_log, 'selected_log', return_value=(self.path, False))
        selection.start()
        self.addCleanup(selection.stop)

    def test_fixed_fields_are_logged_and_repeated_failure_is_throttled(self):
        with patch.object(error_log.time, 'monotonic', side_effect=(1, 2, 602)):
            error_log.record_ping_failure('helper_stream', 'timeout')
            error_log.record_ping_failure('helper_stream', 'timeout')
            error_log.record_ping_failure('helper_stream', 'timeout')
        lines = self.path.read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all('stage=helper_stream reason=timeout' in line for line in lines))

    def test_unrecognized_fields_and_sensitive_code_are_not_written(self):
        error_log.record_ping_failure('name with private data', 'failed', 5)
        error_log.record_ping_failure('helper_stream', 'sensitive reason', 5)
        self.assertFalse(self.path.exists())
        error_log.record_ping_failure('etw_start', 'failed', 'private path')
        line = self.path.read_text(encoding='utf-8')
        self.assertIn('stage=etw_start reason=failed', line)
        self.assertNotIn('private path', line)
        self.assertNotIn('code=', line)

    def test_numeric_code_is_included_and_existing_large_log_is_preserved(self):
        original = b'old diagnostics\n' * 150000
        self.path.write_bytes(original)
        error_log.record_ping_failure('etw_start', 'failed', 5)
        result = self.path.read_bytes()
        self.assertTrue(result.startswith(original))
        self.assertIn(b'code=5', result[len(original):])

    def test_run_quota_limits_repeated_distinct_failures(self):
        with patch.object(error_log, '_PING_LOG_MAX_PER_RUN', 2):
            for code in (1, 2, 3):
                error_log.record_ping_failure('etw_start', 'failed', code)
        self.assertEqual(len(self.path.read_text(encoding='utf-8').splitlines()), 2)

    def test_checkpoint_is_bounded_and_unrecognized_content_is_discarded(self):
        error_log.record_ping_failure('helper_stream', 'timeout', progress='before_chat',
                                      event_thread='event_thread_returned')
        error_log.record_ping_failure('helper_stream', 'timeout', progress='private name',
                                      event_thread='private thread')
        lines = self.path.read_text(encoding='utf-8').splitlines()
        self.assertIn('progress=before_chat', lines[0])
        self.assertIn('event_thread=event_thread_returned', lines[0])
        self.assertNotIn('private name', '\n'.join(lines))
        self.assertNotIn('private thread', '\n'.join(lines))

    def test_unavailable_primary_uses_temporary_fallback(self):
        self.path.mkdir()
        with patch.object(error_log.tempfile, 'gettempdir', return_value=str(self.path.parent)):
            error_log.record_ping_failure('helper_stream', 'timeout')
        fallback = self.path.parent / 'Elden Ring PvP Tracker' / 'tracker-errors.log'
        self.assertIn('reason=timeout', fallback.read_text(encoding='utf-8'))

    def test_unavailable_destination_does_not_raise(self):
        with patch.object(error_log, 'selected_log', side_effect=OSError('private')), \
             patch.object(error_log.tempfile, 'gettempdir', side_effect=OSError('private')):
            error_log.record_ping_failure('helper_stream', 'failed')

    def test_failed_elevation_thread_start_is_persisted_without_exception_text(self):
        peers = load_peer_tracking()
        attempt = peers._ElevationAttempt(Path('synthetic-log'), [])
        with patch.object(attempt._thread, 'start', side_effect=RuntimeError('private detail')):
            with self.assertRaises(RuntimeError):
                attempt.start()
        self.assertNotIn(attempt, peers._active_ping_attempts)
        self.assertEqual(peers._diagnostic()['ping_detail']['stage'], 'start_thread')
        line = self.path.read_text(encoding='utf-8')
        self.assertIn('stage=start_thread reason=failed', line)
        self.assertNotIn('private detail', line)

    def test_failed_helper_cleanup_is_persisted_without_replacing_ping_error(self):
        peers = load_peer_tracking()
        process, commands = Mock(), Mock()
        peers._ping_diagnostic = {'stage': 'helper_stream', 'reason': 'timeout', 'code': None}
        denied = peers.pywintypes.error(5, 'TerminateProcess', 'private detail')
        with patch.object(peers.win32file, 'WriteFile'), \
             patch.object(peers.win32event, 'WaitForSingleObject', return_value=peers.win32event.WAIT_TIMEOUT), \
             patch.object(peers.win32process, 'TerminateProcess', side_effect=denied), \
             patch.object(peers, '_defer_ping_process_cleanup') as defer:
            peers._stop_elevated_helper(process, commands)
        defer.assert_called_once_with(process)
        self.assertEqual(peers._diagnostic()['ping_detail']['stage'], 'helper_stream')
        line = self.path.read_text(encoding='utf-8')
        self.assertIn('stage=helper_cleanup reason=failed code=5', line)
        self.assertNotIn('private detail', line)

    def test_unconfirmed_helper_exit_is_logged_as_timeout_and_deferred(self):
        peers = load_peer_tracking()
        process = Mock()
        with patch.object(peers.win32event, 'WaitForSingleObject', return_value=peers.win32event.WAIT_TIMEOUT), \
             patch.object(peers.win32process, 'TerminateProcess'), \
             patch.object(peers, '_defer_ping_process_cleanup') as defer:
            peers._stop_elevated_helper(process, None)
        defer.assert_called_once_with(process)
        self.assertIn('stage=helper_cleanup reason=timeout', self.path.read_text(encoding='utf-8'))

    def test_confirmed_helper_exit_does_not_log_a_cleanup_failure(self):
        peers = load_peer_tracking()
        process = Mock()
        with patch.object(peers.win32event, 'WaitForSingleObject', return_value=peers.win32event.WAIT_OBJECT_0), \
             patch.object(peers, '_defer_ping_process_cleanup') as defer:
            peers._stop_elevated_helper(process, None)
        defer.assert_not_called()
        process.Close.assert_called_once()
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()
