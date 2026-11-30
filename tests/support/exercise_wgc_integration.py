"""Exercise capture settings and OCR handoff with isolated data and fake frames."""
import os
from pathlib import Path
import sys
import types
import webbrowser
from unittest.mock import Mock, patch
from PIL import Image

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from application import runtime_paths, error_reports
images = Path(os.environ['APPDATA']) / 'images'
images.mkdir()
runtime_paths.image_dir = lambda: images
error_reports.report = lambda *args, **kwargs: None
error_reports.start = lambda: None
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(root / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_tracker_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)
from application import functions as f, capture_backend

client = module.app.test_client()
assert client.get('/').status_code == 200
assert client.get('/capture-backend').get_json()['mode'] == 'auto'
assert client.post('/capture-backend', data={'mode': 'invalid'}).status_code == 405
assert client.post('/capture-backend', data={'mode': 'screen'}).status_code == 405
assert client.post('/capture-backend', data={'mode': 'auto'}).status_code == 405
with f.monitor_lock:
    assert client.post('/capture-backend', data={'mode': 'screen'}).status_code == 405
assert client.get('/capture-backend').get_json()['mode'] == 'auto'
assert client.post('/capture-backend', data={'mode': 'screen'}, headers={'Origin': 'http://example.com'}).status_code == 403

session = Mock()
session.status = {'backend': 'wgc', 'reason': ''}
frame = capture_backend.CapturedFrame(Image.new('RGB', (1280, 720), 'red'), ['wgc', 42, 7, 0, 0, 1280, 720], 'wgc')
session.capture.return_value = frame
overlay = Mock(capture_blocked=False)
overlay.update.return_value = False
observed = []

def read_frame(*args, **kwargs):
    # A waiting browser can already receive the fresh image while recognition
    # is still running. No result/event has been processed at this point.
    preview = client.get('/live-preview').get_json()
    assert preview['capture'] and preview['notification'] is None
    assert observed == []
    return 'synthetic event', {}

def recognized(text, path, grey):
    observed.append((text, grey.shape))
    f.run_monitor = False

with patch.object(f.capture_backend, 'CaptureSession', return_value=session), \
     patch.object(f, 'run_monitor', True), patch.object(f, 'game_detected', True), \
     patch.object(f, 'fight', False), patch.object(f, 'count', 0), \
     patch.object(f, 'monitor_user_img', False), patch.object(f, 'monitor_user_lvl', False), \
     patch.object(f, '_stop_for_pending_store_update', return_value=False), \
     patch.object(f, 'update_game_display'), \
     patch.object(f.pygetwindow, 'getAllWindows', return_value=[types.SimpleNamespace(title='ELDEN RING™', _hWnd=42)]), \
     patch.object(f, 'get_foreground_window', return_value=99), \
     patch.object(f, 'get_window_text', return_value='Browser'), \
     patch.object(f.steam_overlay, 'OverlayDetector', return_value=overlay), \
     patch.object(f.steam_overlay, 'is_steam_overlay_window', return_value=False), \
     patch.object(f, 'screenshot_with_retry', side_effect=AssertionError('Desktop capture must not be used')), \
     patch.object(f, 'game_ocr_data_config', return_value=None), \
     patch.object(f, 'notification_manual_mode', False), patch.object(f, 'notification_locked_bounds', None), \
     patch.object(f, 'recognize_game_frame', side_effect=read_frame), \
     patch.object(f, 'classify', return_value=[]), \
     patch.object(f, 'process_game_text', side_effect=recognized):
    # Exercise the actual monitor loop and its image-to-OCR path.
    f.monitor(None)
assert observed == [('synthetic event', (540, 480))], observed
assert f.capture_available is True
session.capture.assert_called_once()

# Geometry from native client frames invalidates only incompatible locks.
with patch.object(f.notification_region, 'set_locked_bounds') as clear:
    f.notification_locked_bounds = (.1, .9)
    f.notification_lock_context = frame.geometry
    f._use_capture_geometry(frame)
    clear.assert_not_called()
    f._use_capture_geometry(capture_backend.CapturedFrame(frame.image, ['screen'], 'screen'))
    clear.assert_called_once_with(None)
print('Capture backend routes, rollback, origin protection and geometry checks passed.')
