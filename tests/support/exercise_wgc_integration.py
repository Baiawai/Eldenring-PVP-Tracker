"""Exercise capture settings and OCR handoff with isolated data and fake frames."""
import os
from pathlib import Path
import sys
import types
import webbrowser
from contextlib import ExitStack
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
diagnostic = f.DefenseDeathObserver()
with patch.object(f, 'death_observer_diagnostic', diagnostic):
    status = client.get('/capture-backend').get_json()['death_ocr']
    assert status['reads_started'] == 0 and status['frames'] == 0
    assert all(type(value) in (int, bool) for value in status.values())
diagnostic.close()
assert client.post('/capture-backend', data={'mode': 'screen'}, headers={'Origin': 'http://example.com'}).status_code == 403

session = Mock()
session.status = {'backend': 'wgc', 'reason': ''}
frame = capture_backend.CapturedFrame(Image.new('RGB', (1280, 720), 'red'), ['wgc', 42, 7, 0, 0, 1280, 720], 'wgc')
session.capture.return_value = frame
overlay = Mock(capture_blocked=False)
overlay.update.return_value = False
observed = []
death_observer = Mock()
death_observer.update.return_value = False
f.mode_select, f.mode_detected = 'Defense', True

def read_frame(*args, **kwargs):
    # A waiting browser can already receive the fresh image while recognition
    # is still running. No result/event has been processed at this point.
    preview = client.get('/live-preview').get_json()
    assert preview['capture'] and preview['notification'] is None
    assert observed == []
    # Even the first recovered frame must schedule central OCR before the
    # ordinary notification read; no real screenshots or OCR workers run.
    assert death_observer.update.called
    return 'synthetic event', {}

def recognized(text, path, grey, *, role_confirmation=None, search_absence_reliable=True):
    # An ordinary frame contains no participant notification, so it must not
    # trigger an additional OCR read or receive a synthetic confirmation.
    assert role_confirmation is None
    assert search_absence_reliable is False
    observed.append((text, grey.shape))
    f.run_monitor = False

def check_visibility_notifications():
    # A black foreground fallback must skip OCR without triggering a
    # hidden-game notification. A genuine loss of visibility still does.
    for reasons in (['screen_blank'], ['window_unavailable'],
                    ['screen_blank', 'window_unavailable', 'window_unavailable']):
        tracking = Mock()
        def capture_then_wait(*args):
            if tracking.capture.call_count == 1:
                tracking.status = {'backend': 'wgc', 'reason': ''}
                return frame
            index = tracking.capture.call_count - 2
            tracking.status = {'backend': 'waiting', 'reason': reasons[index]}
            if index == len(reasons) - 1:
                f.run_monitor = False
            return None
        tracking.capture.side_effect = capture_then_wait
        with patch.object(f.capture_backend, 'CaptureSession', return_value=tracking), \
             patch.object(f, 'get_foreground_window', return_value=42), \
             patch.object(f, 'get_window_text', return_value='ELDEN RING™'), \
             patch.object(f, 'recognize_game_frame', return_value=('', {})) as ocr, \
             patch.object(f, 'process_game_text'), \
             patch.object(f.tracker_notifications, 'notify') as notify:
            f.run_monitor = True
            f.monitor(None)
            ocr.assert_called_once()
            if 'window_unavailable' not in reasons:
                notify.assert_not_called()
            else:
                notify.assert_called_once_with('game_hidden')

with patch.object(f.capture_backend, 'CaptureSession', return_value=session), \
     patch.object(f, 'run_monitor', True), patch.object(f, 'game_detected', False), \
     patch.object(f, 'fight', True), patch.object(f, 'count', 0), \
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
     patch.object(f, 'recognize_game_frame', side_effect=read_frame) as primary_ocr, \
     patch.object(f, 'classify', return_value=[]), \
     patch.object(f, 'process_game_text', side_effect=recognized):
    # Exercise the actual monitor loop and its image-to-OCR path.
    f.monitor(None, death_observer)
    primary_ocr.assert_called_once()
    assert observed == [('synthetic event', (540, 480))], observed
    assert f.capture_available is True
    session.capture.assert_called_once()

    check_visibility_notifications()

# Confirm a named notification from the same frame during an invasion, while
# preserving the distinct Defense and Arena capture paths. The actual monitor
# invokes the real participant verifier; the OCR images and Steam peers are
# synthetic, and a different second reading must never confirm the first.
for mode, primary, secondary, expected_role, expected_confirmation in (
        ('Invasion', 'Doigt crochu allié Alice invoqué.', 'Doigt crochu allié Alice invoqué.', 'cooperator', True),
        ('Invasion', 'Invocation du Chasseur Bob.', 'Invocation du Chasseur Bob.', 'hunter', True),
        ('Invasion', 'Doigt crochu allié Alice invoqué.', 'Doigt crochu allié Alicia invoqué.', 'cooperator', False),
        ('Defense', 'Doigt crochu allié Alice invoqué.', 'Doigt crochu allié Alice invoqué.', 'ally', True),
        ('Arena', 'Doigt crochu allié Alice invoqué.', 'Doigt crochu allié Alice invoqué.', None, False)):
    calls = []
    confirmed = []
    def role_read(_image, _model, _config, reader=None, *, optional=False):
        calls.append('secondary' if optional else 'primary')
        if optional and mode == 'Invasion':
            assert calls[:2] == ['primary', 'stage'], calls
        return (secondary if optional else primary), {}
    def stage_invasion(sightings):
        calls.append('stage')
        assert all(item['mode'] == 'Invasion' for item in sightings)
    def finish_role_frame(text, _path, _grey, *, role_confirmation=None, search_absence_reliable=True):
        if role_confirmation:
            detected = f.SightingTracker().observe(*role_confirmation, mode, True, now=1, in_combat=True)
            confirmed.extend(detected)
        f.run_monitor = False
    patches = [
        patch.object(f.capture_backend, 'CaptureSession', return_value=session),
        patch.object(f, 'run_monitor', True), patch.object(f, 'game_detected', True),
        patch.object(f, 'fight', True), patch.object(f, 'mode_detected', True),
        patch.object(f, 'mode_select', mode), patch.object(f, 'game_locale', 'frafr'),
        patch.object(f, 'time_start', f.time.time()), patch.object(f, 'count', 0),
        patch.object(f, 'monitor_user_img', False), patch.object(f, 'monitor_user_lvl', False),
        patch.object(f, '_stop_for_pending_store_update', return_value=False),
        patch.object(f, 'update_game_display'),
        patch.object(f.pygetwindow, 'getAllWindows', return_value=[types.SimpleNamespace(title='ELDEN RING™', _hWnd=42)]),
        patch.object(f, 'get_foreground_window', return_value=42),
        patch.object(f, 'get_window_text', return_value='ELDEN RING™'),
        patch.object(f.steam_overlay, 'OverlayDetector', return_value=overlay),
        patch.object(f, 'game_ocr_data_config', return_value=''),
        patch.object(f, 'notification_manual_mode', True),
        patch.object(f, 'locate_notification_crop', return_value=None),
        patch.object(f, 'recognize_game_frame', side_effect=role_read),
        patch.object(f.overlay_peer_roles, 'stage_arrivals', side_effect=stage_invasion),
        patch.object(f, 'process_game_text', side_effect=finish_role_frame),
    ]
    with ExitStack() as stack:
        for context in patches:
            stack.enter_context(context)
        stage_defense = stack.enter_context(patch.object(f, '_stage_defense_arrivals'))
        f.monitor(None)
    assert bool(confirmed) is expected_confirmation, (mode, primary, secondary, calls, confirmed)
    if expected_confirmation:
        assert len(confirmed) == 1 and confirmed[0]['role'] == expected_role and confirmed[0]['event'] == 'joined'
    assert stage_defense.called is (mode == 'Defense')
    assert ('secondary' in calls) is (mode != 'Arena')

# Losing foreground invalidates a search absence even when the capture
# backend supplies no frame at all. The user's real data and screen are not
# involved: all paths and windows are isolated fakes.
f.invasion_search_visibility.reset()
f.invasion_search_visibility.observe(True, True, 0)
f.invasion_search_visibility.observe(True, False, 1)
f.invasion_search_visibility.observe(True, False, 3)
host_window = f.InvasionHostWindow()
host_window.search(100)
no_frame_session = Mock()
no_frame_session.status = {'backend': 'wgc', 'reason': ''}
no_frame_session.capture.return_value = None
def stop_without_frame(_):
    f.run_monitor = False
with patch.object(f.capture_backend, 'CaptureSession', return_value=no_frame_session), \
     patch.object(f, 'run_monitor', True), patch.object(f, 'fight', False), \
     patch.object(f, 'invasion_phase', 'search'), patch.object(f, 'count', 0), \
     patch.object(f, 'invasion_host_window', host_window), \
     patch.object(f, 'monitor_user_img', False), patch.object(f, 'monitor_user_lvl', False), \
     patch.object(f, 'game_detected', False), patch.object(f, '_stop_for_pending_store_update', return_value=False), \
     patch.object(f, 'update_game_display'), \
     patch.object(f.pygetwindow, 'getAllWindows', return_value=[types.SimpleNamespace(title='ELDEN RING™', _hWnd=42)]), \
     patch.object(f, 'get_foreground_window', return_value=99), patch.object(f, 'get_window_text', return_value='Browser'), \
     patch.object(f.steam_overlay, 'OverlayDetector', return_value=overlay), \
     patch.object(f.steam_overlay, 'is_steam_overlay_window', return_value=False), \
     patch.object(f.time, 'sleep', side_effect=stop_without_frame), \
     patch.object(f, 'process_game_text') as no_ocr:
    f.monitor(None)
    no_ocr.assert_not_called()
assert f.invasion_search_visibility.awaiting_visible
assert f.invasion_search_visibility.missing_since is None
host_window.loading(110, 'Invasion', 'search')
host_window.fight(120, 'Invasion', 'loading')
assert host_window.floor(120) == 110  # focus loss invalidated the old search boundary
f.invasion_search_visibility.reset()

# Geometry from native client frames invalidates only incompatible locks.
with patch.object(f.notification_region, 'set_locked_bounds') as clear:
    f.notification_locked_bounds = (.1, .9)
    f.notification_lock_context = frame.geometry
    f._use_capture_geometry(frame)
    clear.assert_not_called()
    f._use_capture_geometry(capture_backend.CapturedFrame(frame.image, ['screen'], 'screen'))
    clear.assert_called_once_with(None)
# A two-line calibration remains fixed through fallback/WGC transitions and
# later one-line messages. These are real persistence calls in isolated APPDATA.
screen_geometry = ['DISPLAY1', 0, 0, 1280, 720, 0, 0, 1280, 720, -2147483648]
screen_frame = capture_backend.CapturedFrame(frame.image, screen_geometry, 'screen')
display = {'name': 'DISPLAY1', 'x': 0, 'y': 0, 'width': 1280, 'height': 720}
with patch.object(f, 'notification_manual_mode', False):
    for initial_frame in (screen_frame, frame):
        f.notification_region.set_locked_bounds(None)
        f.notification_locked_bounds = None
        f.notification_lock_context = None
        f._use_capture_geometry(initial_frame)
        assert not f._auto_lock_notification({'bounds': (.3, .95), 'lines': 1}, True)
        assert not f._auto_lock_notification({'bounds': (.62, .74), 'lines': 2}, False)
        assert f._auto_lock_notification({'bounds': (.62, .74), 'lines': 2}, True)
        for next_frame in (screen_frame, frame, screen_frame, frame):
            f._use_capture_geometry(next_frame)
            # A large one-line detection cannot enlarge the existing zone.
            assert not f._auto_lock_notification({'bounds': (.3, .95), 'lines': 1}, True)
            assert not f._auto_lock_notification({'bounds': (.5, .8), 'lines': 2}, True)
            assert f.notification_locked_bounds == (.62, .74)
            assert f.notification_region.load_locked_bounds() == (.62, .74)
            assert f.notification_region.load_lock_context() == initial_frame.geometry
            settings = client.get('/notification-region').get_json()
            assert settings['locked'] and (settings['top'], settings['bottom']) == (.62, .74)
        with patch.object(f.capture_display, 'game_display', return_value=display), \
             patch.object(f.capture_display, 'game_geometry', return_value=screen_geometry):
            f.update_game_display()
            assert f.notification_locked_bounds == (.62, .74)
        # A real resolution change must still invalidate the old calibration.
        resized = capture_backend.CapturedFrame(Image.new('RGB', (1600, 900)),
                                                ['wgc', 42, 7, 0, 0, 1600, 900], 'wgc')
        f._use_capture_geometry(resized)
        assert f.notification_locked_bounds is None
        assert f.notification_region.load_locked_bounds() is None
        assert f.notification_region.load_lock_context() is None
        assert not f._auto_lock_notification({'bounds': (.3, .95), 'lines': 1}, True)
        assert f._auto_lock_notification({'bounds': (.6, .75), 'lines': 2}, True)
        assert f.notification_region.load_lock_context() == resized.geometry
print('Capture backend routes, origin protection, stable two-line calibration and geometry checks passed.')
