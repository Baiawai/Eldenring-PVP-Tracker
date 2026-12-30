from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import os
import sqlite3

from PIL import Image
from application import capture_backend as backend

STATE = {'pid': 22, 'client': [10, 20, 110, 100]}
DISPLAY = {'x': 0, 'y': 0, 'width': 200, 'height': 160}


class CaptureBackendTests(TestCase):
    def setUp(self):
        patch.object(backend, '_wgc_disabled_by_windows_version', return_value=False).start()
        self.worker = Mock()
        self.worker.frame.return_value = Image.new('RGB', (100, 80), 'red')
        self.factory = Mock(return_value=self.worker)
        self.session = backend.CaptureSession(worker_factory=self.factory, clock=lambda: 10)
        self.state = patch.object(backend.capture_display, 'window_state', return_value=STATE).start()
        self.foreground = patch.object(backend.capture_display, 'foreground_game', return_value=False).start()
        self.overlay = patch.object(backend.capture_display, 'overlay_blocks', return_value=False).start()
        self.screen = patch.object(backend.capture_display, 'capture', return_value=Image.new('RGB', (200, 160))).start()
        patch.object(backend.capture_display, 'game_geometry', return_value=['screen']).start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.session.close)

    def test_background_window_uses_only_wgc(self):
        frame = self.session.capture(42, DISPLAY)
        self.assertEqual(frame.backend, 'wgc')
        self.assertEqual(frame.image.size, (100, 80))
        self.screen.assert_not_called()

    def test_failure_falls_back_only_when_foreground(self):
        self.worker.frame.side_effect = OSError('unavailable')
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.screen.assert_not_called()
        self.foreground.return_value = True
        self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
        self.assertEqual(self.session.status['reason'], 'wgc_unavailable')
        self.factory.assert_called_once()

    def test_manual_rollback_never_starts_native_worker(self):
        self.session.mode = 'screen'
        self.foreground.return_value = True
        self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
        self.factory.assert_not_called()

    def test_lost_worker_retries_with_backoff_and_resets_for_a_new_game(self):
        now = [0]
        self.session._clock = lambda: now[0]
        self.worker.frame.side_effect = [OSError('stale_capture_frame'), OSError('capture_frame_timeout'),
                                         OSError('capture_worker_unavailable'), self.worker.frame.return_value]
        with patch.object(backend.error_log, 'record_diagnostic'):
            for now[0] in (0, 1, 2, 6, 7, 8):
                self.assertIsNone(self.session.capture(42, DISPLAY))
            self.assertEqual(self.factory.call_count, 3)
            self.assertEqual(self.session.capture(55, DISPLAY).backend, 'wgc')
        self.screen.assert_not_called()
        self.assertEqual(self.session._retry_index, 0)

    def test_overlay_suspends_both_backends(self):
        self.foreground.return_value = True
        self.assertIsNone(self.session.capture(42, DISPLAY, overlay_blocked=True))
        self.factory.assert_not_called()
        self.screen.assert_not_called()

    def test_minimized_or_closed_window_suspends_capture(self):
        self.session.capture(42, DISPLAY)
        self.state.return_value = None
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.worker.close.assert_called_once()
        self.screen.assert_not_called()

    def test_overlay_opening_during_native_capture_discards_frame(self):
        self.overlay.side_effect = [False, True]
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.screen.assert_not_called()

    def test_known_steam_overlay_stays_blocked_after_alt_tab_until_verified_closed(self):
        self.assertIsNone(self.session.capture(42, DISPLAY, overlay_blocked=True))
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.foreground.return_value = True
        self.assertEqual(self.session.capture(42, DISPLAY).backend, 'wgc')

    def test_no_fresh_frame_in_background_is_not_capture(self):
        self.worker.frame.return_value = None
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.screen.assert_not_called()

    def test_resize_during_capture_discards_frame(self):
        self.state.side_effect = [STATE, dict(STATE, client=[10, 20, 120, 110])]
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.worker.close.assert_called_once()

    def test_black_or_wrong_sized_frame_falls_back(self):
        self.foreground.return_value = True
        for image in (Image.new('RGB', (100, 80)), Image.new('RGB', (80, 80), 'red')):
            with self.subTest(size=image.size):
                self.session._retry_at = 0
                self.worker.frame.return_value = image
                self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')

    def test_one_black_frame_uses_screen_then_immediately_recovers_wgc(self):
        now = [10.0]
        self.session._clock = lambda: now[0]
        self.foreground.return_value = True
        self.worker.frame.side_effect = [Image.new('RGB', (100, 80)), Image.new('RGB', (100, 80), 'red')]
        with patch.object(backend.error_log, 'record_diagnostic') as record:
            fallback = self.session.capture(42, DISPLAY)
            self.assertEqual(fallback.backend, 'screen')
            self.assertIs(fallback.image, self.screen.return_value)
            self.assertEqual(self.session.status, {'backend': 'screen', 'reason': 'no_frame'})
            self.worker.close.assert_not_called()
            now[0] += .1
            captured = self.session.capture(42, DISPLAY)
            self.assertEqual(captured.backend, 'wgc')
            self.assertEqual(captured.image.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(self.session.status, {'backend': 'wgc', 'reason': ''})
            self.assertEqual(self.worker.frame.call_count, 2)
            self.assertIsNone(self.session._blank_since)
            record.assert_not_called()

    def test_persistent_black_frames_report_once_and_retry_after_cooldown(self):
        now = [10.0]
        self.session._clock = lambda: now[0]
        self.foreground.return_value = True
        self.worker.frame.return_value = Image.new('RGB', (100, 80))
        with patch.object(backend.error_log, 'record_diagnostic') as record:
            self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
            now[0] += .9
            self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
            self.worker.close.assert_not_called()
            now[0] = 11.0
            self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
            self.worker.close.assert_called_once()
            self.assertEqual(self.session.status, {'backend': 'screen', 'reason': 'wgc_unavailable'})
            record.assert_called_once_with('capture_wgc', 'blank_frame', category='other', code=None, fallback='screen')
            now[0] += .1
            self.assertEqual(self.session.capture(42, DISPLAY).backend, 'screen')
            self.assertEqual(self.worker.frame.call_count, 3)
            self.assertEqual(record.call_count, 1)

    def test_black_frame_in_background_never_uses_screen_and_can_recover(self):
        self.worker.frame.side_effect = [Image.new('RGB', (100, 80)), Image.new('RGB', (100, 80), 'red')]
        with patch.object(backend.error_log, 'record_diagnostic') as record:
            self.assertIsNone(self.session.capture(42, DISPLAY))
            self.assertEqual(self.session.status, {'backend': 'waiting', 'reason': 'no_frame'})
            self.screen.assert_not_called()
            self.assertEqual(self.session.capture(42, DISPLAY).backend, 'wgc')
            self.worker.close.assert_not_called()
            record.assert_not_called()

    def test_black_frame_grace_resets_on_overlay_or_window_replacement(self):
        now = [10.0]
        self.session._clock = lambda: now[0]
        self.worker.frame.return_value = Image.new('RGB', (100, 80))
        with patch.object(backend.error_log, 'record_diagnostic') as record:
            self.assertIsNone(self.session.capture(42, None))
            now[0] = 12.0
            self.assertIsNone(self.session.capture(42, None, overlay_blocked=True))
            self.assertIsNone(self.session._blank_since)
            self.foreground.return_value = True
            self.assertIsNone(self.session.capture(42, None))
            self.assertEqual(self.session._blank_since, 12.0)
            now[0] = 14.0
            self.state.return_value = dict(STATE, pid=23)
            self.assertIsNone(self.session.capture(42, None))
            self.assertEqual(self.session._blank_since, 14.0)
            self.assertEqual(self.session.status, {'backend': 'waiting', 'reason': 'no_frame'})
            record.assert_not_called()

    def test_explicit_close_resets_black_frame_grace(self):
        now = [10.0]
        self.session._clock = lambda: now[0]
        self.worker.frame.return_value = Image.new('RGB', (100, 80))
        with patch.object(backend.error_log, 'record_diagnostic') as record:
            self.assertIsNone(self.session.capture(42, None))
            self.session.close()
            self.assertIsNone(self.session._blank_since)
            now[0] = 12.0
            self.assertIsNone(self.session.capture(42, None))
            self.assertEqual(self.session._blank_since, 12.0)
            record.assert_not_called()

    def test_alt_tab_during_desktop_fallback_discards_frame(self):
        self.session.mode = 'screen'
        self.foreground.side_effect = [True, False]
        self.assertIsNone(self.session.capture(42, DISPLAY))

    def test_screen_failure_does_not_stop_monitor(self):
        self.session.mode = 'screen'
        self.foreground.return_value = True
        self.screen.side_effect = OSError('screen grab failed')
        self.assertIsNone(self.session.capture(42, DISPLAY))
        self.assertEqual(self.session.status['reason'], 'screen_unavailable')

    def test_retired_screen_preference_is_ignored_without_rewriting_it(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {'ELDEN_TRACKER_CAPTURE_BACKEND': ''}):
            db = Path(directory) / 'settings.db'
            self.assertEqual(backend.load(db), 'auto')
            self.assertFalse(db.exists())
            with sqlite3.connect(db) as connection:
                connection.execute('CREATE TABLE capture_backend (id INTEGER PRIMARY KEY, mode TEXT)')
                connection.execute("INSERT INTO capture_backend VALUES(1, 'screen')")
            connection.close()
            previous = db.read_bytes()
            self.assertEqual(backend.load(db), 'auto')
            with patch.dict(os.environ, {'ELDEN_TRACKER_CAPTURE_BACKEND': 'screen'}):
                self.assertEqual(backend.load(db), 'screen')
            self.assertEqual(backend.load(db), 'auto')
            self.assertEqual(db.read_bytes(), previous)


class WindowsCaptureSelectionTests(TestCase):
    def test_windows_10_and_11_are_identified_by_actual_client_build(self):
        cases = (
            ((10, 0, 19045), 1, True),
            ((10, 0, 21999), 1, True),
            ((10, 0, 22000), 1, False),
            ((10, 0, 26100), 1, False),
            ((10, 0, 20348), 3, False),  # Windows Server
            ((6, 3, 9600), 1, False),
        )
        for actual, product_type, expected in cases:
            with self.subTest(actual=actual, product_type=product_type):
                # The ordinary Python API may report an emulated build under
                # compatibility settings; use the native OS result instead.
                with patch.object(backend.sys, 'platform', 'win32'), \
                     patch.object(backend, '_windows_version_info', return_value=(*actual, product_type)), \
                     patch.object(backend.sys, 'getwindowsversion', side_effect=AssertionError('emulated version used'), create=True):
                    self.assertEqual(backend._wgc_disabled_by_windows_version(), expected)

    def test_windows_10_always_uses_foreground_screen_capture(self):
        factory = Mock()
        screen = Image.new('RGB', (200, 160), 'blue')
        with patch.object(backend, '_wgc_disabled_by_windows_version', return_value=True), \
             patch.dict(os.environ, {'ELDEN_TRACKER_CAPTURE_BACKEND': ''}), \
             patch.object(backend.capture_display, 'window_state', return_value=STATE), \
             patch.object(backend.capture_display, 'overlay_blocks', return_value=False) as overlay, \
             patch.object(backend.capture_display, 'foreground_game', return_value=True) as foreground, \
             patch.object(backend.capture_display, 'capture', return_value=screen) as capture, \
             patch.object(backend.capture_display, 'game_geometry', return_value=['screen']):
            self.assertEqual(backend.load(), 'screen')
            session = backend.CaptureSession(mode='auto', worker_factory=factory)
            self.addCleanup(session.close)
            frame = session.capture(42, DISPLAY)
            self.assertEqual(frame.backend, 'screen')
            factory.assert_not_called()
            overlay.return_value = True
            self.assertIsNone(session.capture(42, DISPLAY))
            self.assertEqual(capture.call_count, 1)
            overlay.return_value = False
            # Even a direct later mode change cannot turn WGC back on.
            session.mode = 'auto'
            foreground.return_value = False
            self.assertIsNone(session.capture(42, DISPLAY))
            self.assertEqual(capture.call_count, 1)
            factory.assert_not_called()

    def test_unknown_windows_version_prefers_screen_capture(self):
        with patch.object(backend.sys, 'platform', 'win32'), \
             patch.object(backend, '_windows_version_info', side_effect=OSError('unavailable')), \
             patch.dict(os.environ, {'ELDEN_TRACKER_CAPTURE_BACKEND': ''}):
            self.assertTrue(backend._wgc_disabled_by_windows_version())
            self.assertEqual(backend.load(), 'screen')
            self.assertEqual(backend.CaptureSession(worker_factory=Mock()).mode, 'screen')
        for value in (None, (), (10, 0), ('10', '0', '19045', 1)):
            with self.subTest(value=value), patch.object(backend.sys, 'platform', 'win32'), \
                 patch.object(backend, '_windows_version_info', return_value=value):
                self.assertTrue(backend._wgc_disabled_by_windows_version())

    def test_non_windows_unknown_version_keeps_existing_selection(self):
        with patch.object(backend.sys, 'platform', 'linux'), \
             patch.object(backend, '_windows_version_info', side_effect=AssertionError('unexpected OS query')):
            self.assertFalse(backend._wgc_disabled_by_windows_version())

    def test_native_version_query_on_windows(self):
        if backend.sys.platform != 'win32':
            self.skipTest('Windows API is unavailable')
        major, minor, build, product_type = backend._windows_version_info()
        self.assertGreaterEqual(major, 6)
        self.assertGreater(build, 0)
        self.assertIn(product_type, (1, 2, 3))

    def test_windows_11_keeps_automatic_wgc_selection(self):
        with patch.object(backend, '_wgc_disabled_by_windows_version', return_value=False), \
             patch.dict(os.environ, {'ELDEN_TRACKER_CAPTURE_BACKEND': ''}):
            self.assertEqual(backend.load(), 'auto')
            session = backend.CaptureSession(mode='auto', worker_factory=Mock())
            self.addCleanup(session.close)
            self.assertEqual(session.mode, 'auto')
