"""Monitor detection and capture geometry without reading the real screen."""
from unittest import TestCase
from unittest.mock import patch
from io import BytesIO
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
from PIL import Image
import cv2
from application import capture_display


class CaptureDisplayTests(TestCase):
    def test_profile_captures_the_game_client_for_both_window_titles(self):
        frame = Image.new('RGB', (1280, 720))
        state = {'pid': 31, 'client': [-1500, 139, -220, 859]}
        for title in ('ELDEN RING', 'ELDEN RING™'):
            with self.subTest(title=title), \
                    patch.object(capture_display.win32gui, 'GetForegroundWindow', return_value=42), \
                    patch.object(capture_display.win32gui, 'GetWindowText', return_value=title), \
                    patch.object(capture_display, 'window_state', return_value=state), \
                    patch.object(capture_display.ImageGrab, 'grab', return_value=frame) as grab:
                self.assertIs(capture_display.capture_profile_frame(), frame)
                grab.assert_called_once_with(bbox=tuple(state['client']), all_screens=True)

    def test_profile_ignores_other_windows_and_unavailable_clients(self):
        for title in ('ELDEN RING - Browser', 'ELDEN RING™'):
            with self.subTest(title=title), \
                    patch.object(capture_display.win32gui, 'GetForegroundWindow', return_value=42), \
                    patch.object(capture_display.win32gui, 'GetWindowText', return_value=title), \
                    patch.object(capture_display, 'window_state', return_value=None) as state, \
                    patch.object(capture_display.ImageGrab, 'grab') as grab:
                self.assertIsNone(capture_display.capture_profile_frame())
                if title.endswith('Browser'):
                    state.assert_not_called()
                grab.assert_not_called()

    def test_profile_discards_frames_when_focus_or_geometry_changes(self):
        initial = {'pid': 31, 'client': [1, 39, 1281, 759]}
        moved = {'pid': 31, 'client': [5, 39, 1285, 759]}
        for foreground, after in ((99, initial), (42, moved), (42, None)):
            with self.subTest(foreground=foreground, after=after), \
                    patch.object(capture_display.win32gui, 'GetForegroundWindow', side_effect=[42, foreground]), \
                    patch.object(capture_display.win32gui, 'GetWindowText', return_value='ELDEN RING'), \
                    patch.object(capture_display, 'window_state', side_effect=[initial, after]), \
                    patch.object(capture_display.ImageGrab, 'grab') as grab:
                self.assertIsNone(capture_display.capture_profile_frame())
                grab.assert_called_once()

    def test_fullscreen_calibration_survives_backend_switch_in_both_directions(self):
        for x, y in ((0, 0), (-1920, 20)):
            for style in (0, capture_display.win32con.WS_POPUP, -2147483648):
                with self.subTest(origin=(x, y), style=style):
                    screen = ['DISPLAY1', x, y, 1920, 1080, x, y, x + 1920, y + 1080, style]
                    wgc = ['wgc', 42, 7, x, y, x + 1920, y + 1080]
                    self.assertTrue(capture_display.compatible_capture_geometry(screen, wgc))
                    self.assertTrue(capture_display.compatible_capture_geometry(wgc, screen))

    def test_different_capture_framing_invalidates_calibration(self):
        wgc = ['wgc', 42, 7, 0, 0, 1920, 1080]
        for screen in (
                ['DISPLAY1', 0, 0, 2560, 1440, 0, 0, 1920, 1080, 0],
                ['DISPLAY1', 0, 0, 1920, 1080, 10, 10, 1910, 1070, 0],
                ['DISPLAY1', 1920, 0, 1920, 1080, 1920, 0, 3840, 1080, 0],
                ['DISPLAY1', 0, 0, 1920, 1080, 0, 0, 1920, 1080, capture_display.win32con.WS_CAPTION],
                ['DISPLAY1', 0, 0, 1920, 1080, 0, 0, 1920, 1080, capture_display.win32con.WS_THICKFRAME]):
            with self.subTest(screen=screen):
                self.assertFalse(capture_display.compatible_capture_geometry(screen, wgc))
                self.assertFalse(capture_display.compatible_capture_geometry(wgc, screen))

    def test_same_backend_keeps_existing_context_change_detection(self):
        wgc = ['wgc', 42, 7, 0, 0, 1920, 1080]
        screen = ['DISPLAY1', 0, 0, 1920, 1080, 0, 0, 1920, 1080, 0]
        for geometry in (wgc, screen):
            self.assertTrue(capture_display.compatible_capture_geometry(geometry, list(geometry)))
        for changed in (['wgc', 43, 7, 0, 0, 1920, 1080], ['wgc', 42, 8, 0, 0, 1920, 1080],
                        ['wgc', 42, 7, 0, 0, 1280, 720]):
            self.assertFalse(capture_display.compatible_capture_geometry(wgc, changed))
        self.assertFalse(capture_display.compatible_capture_geometry(screen, ['DISPLAY2', *screen[1:]]))

    def test_unknown_or_malformed_context_cannot_reuse_other_backend_calibration(self):
        wgc = ['wgc', 42, 7, 0, 0, 1920, 1080]
        for unknown in (None, [], ['screen'], 'screen', {},
                        ['DISPLAY1', 0, 0, '1920', 1080, 0, 0, 1920, 1080, 0],
                        ['DISPLAY1', False, 0, 1920, 1080, 0, 0, 1920, 1080, 0],
                        ['DISPLAY1', 0, 0, 0, 1080, 0, 0, 1920, 1080, 0]):
            with self.subTest(context=unknown):
                self.assertFalse(capture_display.compatible_capture_geometry(unknown, wgc))
                self.assertFalse(capture_display.compatible_capture_geometry(wgc, unknown))

    def test_frame_bytes_match_saved_file_and_previous_decoded_pixels(self):
        image = Image.fromarray(np.random.default_rng(42).integers(0, 256, (120, 200, 3), dtype=np.uint8))
        previous = BytesIO()
        image.save(previous, 'JPEG', optimize=True, quality=95)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'frame.jpg'
            encoded = capture_display.write_tracker_frame(image, path)
            self.assertEqual(path.read_bytes(), encoded)
            old_pixels = cv2.imdecode(np.frombuffer(previous.getvalue(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            new_pixels = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            np.testing.assert_array_equal(old_pixels, new_pixels)

    def test_steam_probe_stays_inside_displays_of_different_heights(self):
        for width, height in ((1366, 768), (1600, 900), (1920, 1080), (3840, 2160), (2, 1)):
            with self.subTest(size=(width, height)):
                region = capture_display.steam_detection_region(width, height)
                left, top, region_width, region_height = region
                self.assertGreater(region_width, 0)
                self.assertGreater(region_height, 0)
                self.assertLessEqual(left + region_width, width)
                self.assertLessEqual(top + region_height, height)
                with patch.object(capture_display.ImageGrab, 'grab', return_value=Image.new('RGB', (1, 1))) as grab:
                    capture_display.capture({'x': -100, 'y': 20, 'width': width, 'height': height}, region=region)
                    grab.assert_called_once()
        self.assertEqual(capture_display.steam_detection_region(1920, 1080), (0, 972, 600, 100))

    def test_steam_probe_rejects_invalid_display_dimensions(self):
        with self.assertRaises(ValueError):
            capture_display.steam_detection_region(1920, 0)

    def test_tracker_crop_matches_the_previous_disk_jpeg_pipeline(self):
        rng = np.random.default_rng(17)
        for width, height in ((333, 201), (1920, 1080)):
            with self.subTest(size=(width, height)), TemporaryDirectory() as directory:
                screenshot = Image.fromarray(rng.integers(0, 256, (height, width, 3), dtype=np.uint8))
                path = Path(directory) / 'frame.jpg'
                screenshot.save(path)
                with Image.open(path) as original:
                    expected = original.crop((int(width / 3.2), int(height / 5),
                                              int(width - width / 3.2), int(height - height / 20)))
                actual = capture_display.tracker_crop(screenshot)
                self.assertEqual(actual.size, expected.size)
                self.assertEqual(actual.tobytes(), expected.tobytes())
                old_bytes, new_bytes = BytesIO(), BytesIO()
                expected.save(old_bytes, 'JPEG', optimize=True, quality=95)
                actual.save(new_bytes, 'JPEG', optimize=True, quality=95)
                self.assertEqual(old_bytes.getvalue(), new_bytes.getvalue())

    def test_detects_game_monitor_in_virtual_desktop_coordinates(self):
        with patch.object(capture_display.win32gui, 'FindWindow', return_value=42), \
             patch.object(capture_display.win32gui, 'IsIconic', return_value=False), \
             patch.object(capture_display.win32api, 'MonitorFromWindow', return_value=99), \
             patch.object(capture_display.win32api, 'GetMonitorInfo', return_value={
                 'Monitor':(-1920, 20, 0, 1100), 'Device':'DISPLAY2'}):
            self.assertEqual(capture_display.game_display(),
                             {'name':'DISPLAY2', 'x':-1920, 'y':20, 'width':1920, 'height':1080})

    def test_game_absent_or_minimized_has_no_display(self):
        with patch.object(capture_display.win32gui, 'FindWindow', return_value=0):
            self.assertIsNone(capture_display.game_display())
        with patch.object(capture_display.win32gui, 'FindWindow', return_value=42), \
             patch.object(capture_display.win32gui, 'IsIconic', return_value=True):
            self.assertIsNone(capture_display.game_display())

    def test_monitor_disappearing_has_no_display(self):
        with patch.object(capture_display.win32gui, 'FindWindow', return_value=42), \
             patch.object(capture_display.win32gui, 'IsIconic', return_value=False), \
             patch.object(capture_display.win32api, 'MonitorFromWindow', return_value=0):
            self.assertIsNone(capture_display.game_display())

    def test_selected_display_and_subregion_use_virtual_desktop_coordinates(self):
        display = {'x':-100, 'y':20, 'width':100, 'height':80}
        with patch.object(capture_display.ImageGrab, 'grab', return_value=Image.new('RGB', (20, 10))) as grab:
            capture_display.capture(display, region=(10, 5, 20, 10))
            grab.assert_called_once_with(bbox=(-90, 25, -70, 35), all_screens=True)
            with self.assertRaises(ValueError):
                capture_display.capture(display, region=(90, 0, 20, 10))
