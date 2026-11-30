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
