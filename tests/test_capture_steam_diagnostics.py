"""Capture and Steam diagnostics use fixed fields without recording game data."""
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from application import capture_backend, error_log, game_ocr
from tests.test_steam_log_auto import load_module
from tests.test_store_ping import load_peer_tracking


class CaptureDiagnosticsTests(unittest.TestCase):
    def test_wgc_timeout_is_reported_once_and_foreground_fallback_remains_available(self):
        clock = Mock(return_value=10.0)
        worker = Mock()
        worker.frame.side_effect = OSError('capture_frame_timeout')
        session = capture_backend.CaptureSession(worker_factory=Mock(return_value=worker), clock=clock)
        state = {'pid': 22, 'client': [10, 20, 110, 100]}
        display = {'x': 0, 'y': 0, 'width': 200, 'height': 160}
        screen = Image.new('RGB', (200, 160), 'red')
        with patch.object(capture_backend.capture_display, 'window_state', return_value=state), \
             patch.object(capture_backend.capture_display, 'overlay_blocks', return_value=False), \
             patch.object(capture_backend.capture_display, 'foreground_game', return_value=True), \
             patch.object(capture_backend.capture_display, 'capture', return_value=screen), \
             patch.object(capture_backend.capture_display, 'game_geometry', return_value=['screen']), \
             patch.object(error_log, 'record_diagnostic') as record:
            self.assertEqual(session.capture(42, display).backend, 'screen')
            self.assertEqual(session.capture(42, display).backend, 'screen')
        record.assert_called_once_with('capture_wgc', 'timeout', category='timeout', code=None)
        worker.close.assert_called_once()

    def test_screen_capture_only_reports_a_continuous_long_failure(self):
        clock = Mock(side_effect=[0, 29, 30, 31, 32, 33, 63])
        session = capture_backend.CaptureSession(mode='screen', clock=clock)
        state = {'pid': 22, 'client': [10, 20, 110, 100]}
        display = {'x': 0, 'y': 0, 'width': 200, 'height': 160}
        failure = OSError('private window title must never be reported')
        with patch.object(capture_backend.capture_display, 'window_state', return_value=state), \
             patch.object(capture_backend.capture_display, 'overlay_blocks', return_value=False), \
             patch.object(capture_backend.capture_display, 'foreground_game', return_value=True), \
             patch.object(capture_backend.capture_display, 'capture', side_effect=failure), \
             patch.object(error_log, 'record_diagnostic') as record:
            for _ in range(5):
                self.assertIsNone(session.capture(42, display))
            self.assertEqual(record.call_count, 1)
            record.assert_called_once_with('capture_screen', 'io_error', code=None)
            # Opening the Steam overlay ends this failure episode; a new one
            # must persist for the full threshold before it is reported.
            self.assertIsNone(session.capture(42, display, overlay_blocked=True))
            self.assertIsNone(session.capture(42, display))
            self.assertIsNone(session.capture(42, display))
            self.assertEqual(record.call_count, 2)

    def test_ocr_worker_timeout_preserves_same_frame_fallback_without_private_text(self):
        worker = Mock()
        worker.recognize.side_effect = OSError('ocr_worker_timeout')
        session = game_ocr.GameOcrSession(worker_factory=Mock(return_value=worker))
        image = np.zeros((20, 40), dtype=np.uint8)
        fake_os = SimpleNamespace(name='nt', environ=os.environ)
        with patch.object(game_ocr, 'os', fake_os), \
             patch.object(game_ocr.ocr_runner, 'image_to_data', return_value={'text': ['fallback']}) as cli, \
             patch.object(error_log, 'record_diagnostic') as record:
            self.assertEqual(session.image_to_data(image, lang='fra', config='--psm 6 --oem 1'), {'text': ['fallback']})
            self.assertEqual(session.image_to_data(image, lang='fra', config='--psm 6 --oem 1'), {'text': ['fallback']})
        self.assertEqual(cli.call_count, 2)
        record.assert_called_once_with('capture_ocr', 'timeout', category='timeout', code=None)
        worker.close.assert_called_once()

    def test_optional_ocr_failure_reports_only_fixed_fields(self):
        worker = Mock()
        worker.recognize.side_effect = TimeoutError('private player name')
        session = game_ocr.GameOcrSession()
        session.worker, session.model = worker, 'fra'
        with patch.object(error_log, 'record_diagnostic') as record:
            self.assertIsNone(session.confirmation_image_to_data(np.zeros((10, 10), dtype=np.uint8),
                                                                 lang='fra', config='--psm 6 --oem 1'))
        record.assert_called_once_with('capture_ocr_confirm', 'timeout', category='timeout', code=None)
        self.assertNotIn('private', repr(record.call_args))


class SteamDiagnosticsTests(unittest.TestCase):
    def test_log_activation_does_not_report_user_refusal_or_success(self):
        with tempfile.TemporaryDirectory() as directory:
            module = load_module(Path(directory) / 'settings.db')
            with patch.object(error_log, 'record_diagnostic') as record:
                module._record_detail('elevation', 'refused', OSError(1223, 'private'))
                module._record_detail('elevation', 'sent')
                record.assert_not_called()
                module._record_detail('elevation', 'timeout')
                record.assert_called_once_with('steam_log_elevation', 'timeout', category='timeout', code=None)

    def _run_helper(self, lines, exit_code=0):
        module = load_peer_tracking()
        process = Mock()
        process.stdout = io.StringIO(lines)
        process.wait.return_value = exit_code
        process.poll.return_value = exit_code
        helper = Mock()
        helper.exists.return_value = True
        helper.parent = Path('.')
        with patch.object(module, 'HELPER', helper), \
             patch.object(module, 'enabled', return_value=True), \
             patch.object(module.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(module, '_steam_path', return_value=Path('synthetic')), \
             patch.object(module, '_observe_log'), \
             patch.object(module, '_publish'), \
             patch.object(module.subprocess, 'Popen', return_value=process), \
             patch.object(module.time, 'sleep', side_effect=StopIteration), \
             patch.object(error_log, 'record_diagnostic') as record:
            with self.assertRaises(StopIteration):
                module._worker()
        return record

    def test_helper_errors_and_malformed_payload_are_reported_without_payload(self):
        record = self._run_helper('{"status":"helper_error"}\nnot-json-private-player\n')
        self.assertIn(('steam_helper', 'failed'), [item.args for item in record.call_args_list])
        self.assertIn(('steam_helper', 'invalid_data'), [item.args for item in record.call_args_list])
        self.assertNotIn('private-player', repr(record.call_args_list))

    def test_helper_expected_close_is_not_reported_as_failure(self):
        record = self._run_helper('{"status":"game_closed"}\n', exit_code=1)
        record.assert_not_called()

    def test_unexpected_helper_process_exit_is_reported_with_fixed_code(self):
        record = self._run_helper('{"status":"active","peers":[]}\n', exit_code=7)
        record.assert_called_once_with('steam_helper', 'stopped', code=7)

    def test_helper_launch_failure_keeps_private_exception_out_of_diagnostic(self):
        module = load_peer_tracking()
        helper = Mock()
        helper.exists.return_value = True
        helper.parent = Path('.')
        with patch.object(module, 'HELPER', helper), \
             patch.object(module, 'enabled', return_value=True), \
             patch.object(module.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(module, '_steam_path', return_value=Path('synthetic')), \
             patch.object(module, '_observe_log'), \
             patch.object(module, '_publish'), \
             patch.object(module.subprocess, 'Popen', side_effect=OSError('private path or player')), \
             patch.object(module.time, 'sleep', side_effect=StopIteration), \
             patch.object(error_log, 'record_diagnostic') as record:
            with self.assertRaises(StopIteration):
                module._worker()
        record.assert_called_once_with('steam_helper', 'failed', category='other', code=None)
        self.assertNotIn('private', repr(record.call_args))

    def test_missing_steam_is_normal_but_missing_packaged_helper_is_reported(self):
        module = load_peer_tracking()
        helper = Mock()
        helper.exists.return_value = False
        with patch.object(module, 'HELPER', helper), \
             patch.object(module, 'enabled', return_value=True), \
             patch.object(module.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(module, '_steam_path', side_effect=[None, Path('synthetic')]), \
             patch.object(module, '_publish'), \
             patch.object(module.time, 'sleep', side_effect=[None, StopIteration]), \
             patch.object(error_log, 'record_diagnostic') as record:
            with self.assertRaises(StopIteration):
                module._worker()
        record.assert_called_once_with('steam_helper', 'unavailable')

    def test_active_helper_expiry_is_recorded_only_on_transition(self):
        module = load_peer_tracking()
        module._snapshot = {'status': 'active', 'ping_mode': 'admin_required', 'peers': []}
        module._last_snapshot_at = 1.0
        with patch.object(module, '_publish_locked') as publish, \
             patch.object(error_log, 'record_diagnostic') as record:
            self.assertFalse(module._expire_stale_snapshot(2.0))
            self.assertTrue(module._expire_stale_snapshot(40.0))
        publish.assert_called_once()
        record.assert_called_once_with('steam_helper', 'timeout', category='timeout')


if __name__ == '__main__':
    unittest.main()
