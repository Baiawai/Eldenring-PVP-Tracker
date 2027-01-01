import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def run_static_surface():
    """Use the real child process and pipes, with a synthetic WGC source."""
    from types import SimpleNamespace
    import numpy as np
    from application import wgc_border, wgc_worker
    directory = Path(sys.argv[1])

    class Surface:
        def __init__(self, **options):
            (directory / 'ready').touch()

        def event(self, handler):
            setattr(self, handler.__name__, handler)
            return handler

        def paint(self, bgr):
            frame = SimpleNamespace(width=100, height=80, timespan=int(time.perf_counter() * 10_000_000),
                                    frame_buffer=np.full((80, 100, 3), bgr, dtype=np.uint8))
            self.on_frame_arrived(frame, None)

        def start(self):
            # A static window paints exactly once until rendering resumes.
            self.paint((255, 0, 0))
            while not (directory / 'resume').exists():
                time.sleep(.01)
            self.paint((0, 255, 0))
            time.sleep(10)

    sys.modules['windows_capture'] = SimpleNamespace(WindowsCapture=Surface)
    sys.modules['win32gui'] = SimpleNamespace(IsWindow=lambda h: True, IsIconic=lambda h: False)
    sys.modules['win32process'] = SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 22))
    wgc_border.request_borderless_access = lambda: 'unsupported'
    wgc_worker.client_crop = lambda h, w, height: (0, 0, w, height)
    sys.exit(wgc_worker.run(['42', '22', '--border-status']))


class WgcIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows capture pipes')
    def test_static_first_frame_and_resume_over_real_worker_pipes(self):
        from PIL import Image
        from application import capture_backend as backend, wgc_capture
        state = {'pid': 22, 'client': [0, 0, 100, 80]}
        display = {'x': 0, 'y': 0, 'width': 100, 'height': 80}
        with tempfile.TemporaryDirectory(prefix='tracker-wgc-static-') as tmp, \
             patch.dict(os.environ, APPDATA=tmp, LOCALAPPDATA=tmp), \
             patch.object(backend, '_wgc_disabled_by_windows_version', return_value=False), \
             patch.object(backend.capture_display, 'window_state', return_value=state), \
             patch.object(backend.capture_display, 'overlay_blocks', return_value=False), \
             patch.object(backend.capture_display, 'foreground_game', return_value=True), \
             patch.object(backend.capture_display, 'capture', return_value=Image.new('RGB', (100, 80), 'blue')), \
             patch.object(backend.capture_display, 'game_geometry', return_value=['screen']), \
             patch.object(backend.error_log, 'record_diagnostic') as record, \
             patch.object(wgc_capture, 'worker_command', return_value=[
                 sys.executable, '-c', 'from tests.test_wgc_integration import run_static_surface; run_static_surface()', tmp
             ]) as command:
            worker = wgc_capture.WindowCaptureWorker(42, 22)
            session = backend.CaptureSession(worker_factory=lambda *_: worker)
            try:
                deadline = time.monotonic() + 8
                while not (Path(tmp) / 'ready').exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue((Path(tmp) / 'ready').exists())
                time.sleep(.15)  # Deliberately issue the first request after native initialization.
                frame = session.capture(42, display)
                self.assertEqual((frame.backend, frame.image.getpixel((0, 0))), ('wgc', (0, 0, 255)))
                self.assertEqual(session.capture(42, display).backend, 'screen')
                time.sleep(1.55)
                self.assertEqual(session.capture(42, display).backend, 'screen')
                self.assertIsNone(worker._process.poll())
                (Path(tmp) / 'resume').touch()
                frame = session.capture(42, display)
                self.assertEqual((frame.backend, frame.image.getpixel((0, 0))), ('wgc', (0, 255, 0)))
                command.assert_called_once()
                record.assert_not_called()
            finally:
                session.close()
                if not worker._closed:
                    worker.close()

    def test_isolated_routes_and_capture_handoff(self):
        with tempfile.TemporaryDirectory(prefix='tracker-wgc-integration-') as directory:
            env = os.environ.copy()
            env['APPDATA'] = env['LOCALAPPDATA'] = directory
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_wgc_integration.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
