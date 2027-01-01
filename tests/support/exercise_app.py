"""Exercise the real Flask application without opening a browser or using user data."""
import sys
import types
import html
import webbrowser
import sqlite3
import os
import tempfile
from contextlib import closing, nullcontext, ExitStack
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
import numpy as np
import base64
from itertools import count
from io import BytesIO
from PIL import Image

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from application import runtime_paths
from application import error_reports
error_reports.report = lambda *args, **kwargs: None
error_reports.start = lambda: None
test_images = Path(os.environ['APPDATA']) / 'test-runtime-images'
test_images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: test_images
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(root / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_tracker_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

# Exercise an actual unexpected local request failure in this isolated app.
# No request contents or exception message are allowed into the diagnostic.
@module.app.route('/diagnostic-test-only')
def diagnostic_test_only():
    raise RuntimeError('synthetic private request data')

with patch('application.error_log.record_diagnostic') as record_diagnostic:
    isolated_client = module.app.test_client()
    isolated_client.set_cookie(module._LOCAL_COOKIE, module._LOCAL_SESSION)
    assert isolated_client.get('/diagnostic-test-only').status_code == 500
    assert record_diagnostic.call_count == 1
    assert record_diagnostic.call_args.args == ('application', 'request_exception')
    assert record_diagnostic.call_args.kwargs['exception'] == 'RuntimeError'
    assert 'synthetic private request data' not in repr(record_diagnostic.call_args)

from application import functions, init, multi, player_sightings, secur, mode_stats
from application import tracker_overlay
from application import tracker_overlay_event, peer_rankings
from application.version import APP_VERSION
from cryptography.fernet import Fernet
client = module.app.test_client()

# Character selection endpoints are registered on the real app, remain
# session/origin protected, and do not copy a save merely by importing it.
character_client = module.app.test_client()
assert character_client.get('/characters/status').status_code == 403
assert character_client.get('/', headers={'Accept-Language': 'fr'}).status_code == 200
with patch.object(module.character_service_instance, 'status', return_value={'state': 'loading'}) as character_status:
    assert character_client.get('/characters/status').get_json() == {'state': 'loading'}
    character_status.assert_called_once_with()
assert character_client.post('/characters/refresh', json={}, headers={'Origin':'https://example.com'}).status_code == 403

# Support diagnostics use the same local-session and origin checks as the
# rest of the app. A synthetic log keeps this integration check independent
# from both the user's log and any Store fallback directory.
diagnostic_paths = ('/diagnostics/characters', '/diagnostics/participation', '/diagnostics/log', '/diagnostics/log/raw')
diagnostic_client = module.app.test_client()
for path in diagnostic_paths:
    assert diagnostic_client.get(path).status_code == 403, path
assert diagnostic_client.get('/').status_code == 200
for path in diagnostic_paths:
    assert diagnostic_client.get(path, headers={'Origin': 'https://example.com'}).status_code == 403, path
    assert diagnostic_client.get(path, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403, path
synthetic_log = Path(os.environ['APPDATA']) / 'synthetic-support.log'
synthetic_log.write_text('fixture private log entry\n', encoding='utf-8')
with patch('application.error_log.selected_log', return_value=(synthetic_log, True)), \
     patch.object(module.character_service_instance, 'diagnostic_status', return_value={
         'state': 'copy_error', 'stage': 'snapshot', 'reason': 'source_changed',
         'private_name': 'fixture player name'}):
    for path in diagnostic_paths:
        response = diagnostic_client.get(path)
        assert response.status_code == 200, (path, response.status_code)
        assert response.mimetype == 'text/plain', path
        assert 'no-store' in response.headers.get('Cache-Control', ''), path
    assert 'fixture private log entry' in diagnostic_client.get('/diagnostics/log/raw').get_data(as_text=True)
    assert 'fixture private log entry' not in diagnostic_client.get('/diagnostics/log').get_data(as_text=True)
    character_report = diagnostic_client.get('/diagnostics/characters').get_data(as_text=True)
    assert 'character_state=copy_error' in character_report
    assert 'character_stage=snapshot' in character_report
    assert 'character_reason=source_changed' in character_report
    assert 'fixture player name' not in character_report
    for site in ('none', 'same-origin'):
        report = diagnostic_client.get('/diagnostics/participation', headers={'Sec-Fetch-Site': site})
        assert report.status_code == 200 and 'character_state=copy_error' in report.get_data(as_text=True)
        assert 'fixture player name' not in report.get_data(as_text=True)

# A copy still loading, an unconfirmed character, or failed recovery must
# never start the capture worker (including starts requested by the tray).
from application import character_recovery
import threading
gate_lock = threading.Lock()
operation_lock = threading.Lock()
gate_status = {'state': 'loading', 'requires_selection': True, 'selected': None}
def simulated_character_status():
    assert operation_lock.locked()
    return gate_status.copy()
character_gate = types.SimpleNamespace(_operation=operation_lock, _status_locked=simulated_character_status,
                                       _tracking_status_locked=simulated_character_status)
with module.app.app_context(), \
     patch.object(functions, 'character_service', character_gate), \
     patch.object(functions, 'monitor_lock', gate_lock), \
     patch.object(functions, 'run_monitor', False), \
     patch.object(functions.store_update, 'is_pending', return_value=False), \
     patch.object(functions.store_update, 'is_required', return_value=False), \
     patch.object(functions.peer_tracking, 'passive_snapshot', return_value={}), \
     patch.object(functions.peer_tracking, 'request_auto_ping'), \
     patch('application.tracker_presence.notify_tracking'), \
     patch.object(functions.threading, 'Thread') as capture_thread:
    for state in ({'state': 'loading', 'requires_selection': True, 'selected': None},
                  {'state': 'ready', 'requires_selection': True, 'selected': None}):
        gate_status.update(state)
        response, code = functions.start()
        assert code == 409 and response.get_json()['error'] == 'character_selection_required'
        assert not gate_lock.locked() and not operation_lock.locked()
        capture_thread.assert_not_called()
    gate_status.update(state='ready', requires_selection=False, selected={'id': 'fixture-character'})
    with patch.object(character_recovery, 'startup_error', side_effect=[None, 'character_recovery_error']):
        response, code = functions.start()
        assert code == 409 and response.get_json()['error'] == 'character_recovery_error'
        assert not gate_lock.locked() and not operation_lock.locked()
        capture_thread.assert_not_called()
    with patch.object(character_recovery, 'startup_error', return_value=None):
        assert functions.start().get_json()['request'] == 'success'
        assert gate_lock.locked() and not operation_lock.locked()
        capture_thread.assert_called_once()
        gate_lock.release()  # The mocked worker cannot release this lock.

# Historical-avatar routes cannot be accessed by other pages or local clients
# lacking the tracker session, and unknown Steam IDs never trigger a request.
avatar_guard = module.app.test_client()
assert avatar_guard.get('/players/steam-avatar/76561198000000001').status_code == 403
assert avatar_guard.post('/players/steam-avatar/request', data={'steam_id':'76561198000000001'}).status_code == 403
assert avatar_guard.get('/', headers={'Accept-Language':'fr'}).status_code == 200
assert avatar_guard.post('/players/steam-avatar/request', data={'steam_id':'76561198000000001'},
                         headers={'Origin':'https://example.com'}).status_code == 403
assert avatar_guard.post('/players/steam-avatar/request', data={'steam_id':'76561198000000001'}).status_code == 404

# Explicit Steam logging retries use the same local-session and origin guard
# as other configuration changes; no real Steam process is started here.
with patch.object(functions.steam_log_auto, 'request_retry', return_value={'state': 'queued'}) as retry:
    retry_client = module.app.test_client()
    assert retry_client.post('/steam-log-auto/retry').status_code == 403
    assert retry_client.get('/', headers={'Accept-Language': 'fr'}).status_code == 200
    assert retry_client.post('/steam-log-auto/retry', headers={'Origin': 'https://example.com'}).status_code == 403
    retry.assert_not_called()
    response = retry_client.post('/steam-log-auto/retry')
    assert response.status_code == 200
    assert response.get_json() == {'request': 'success', 'state': 'queued'}
    retry.assert_called_once_with(functions.peer_tracking.enabled)

# The display-only Store version status remains protected by the local
# session, stays readable after the gate, and never starts a network lookup.
with patch.object(module.store_update, '_REQUIRED', True), \
     patch.object(module.store_update, '_AVAILABLE_VERSION', '1.0.12.0'), \
     patch.object(module.store_update, '_AVAILABLE_VERSION_SOURCE', 'site'), \
     patch.object(module.store_update, '_METADATA_LOOKUP_PENDING', False), \
     patch.object(module.store_update, '_query_store_update') as store_query, \
     patch.object(module.store_update, '_start_indicative_version_lookup') as metadata_query:
    status_client = module.app.test_client()
    assert status_client.get('/store-update-status').status_code == 403
    assert status_client.get('/').status_code == 200  # Establishes local session cookie.
    result = status_client.get('/store-update-status')
    assert result.status_code == 200
    assert result.get_json() == {'available_version': '1.0.12.0', 'version_source': 'site', 'lookup_pending': False}
    assert status_client.post('/start').status_code == 423
    store_query.assert_not_called()
    metadata_query.assert_not_called()

# A pending Store update must not interrupt a fight or permit the automatic
# game detector to start another monitor. Once the fight finishes the real
# monitor loop stops itself at its next iteration, before another capture.
with module.app.app_context():
    for pending, required in ((True, False), (False, True)):
        with patch.object(functions.store_update, 'is_pending', return_value=pending), \
             patch.object(functions.store_update, 'is_required', return_value=required), \
             patch.object(functions.threading, 'Thread') as monitor_thread:
            response, status = functions.start()
            assert status == 423 and response.get_json()['error'] == 'store_update_required'
            monitor_thread.assert_not_called()

with patch.object(functions.store_update, 'is_pending', return_value=True), \
     patch.object(functions, 'run_monitor', True), patch.object(functions, 'fight', True), \
     patch.object(functions, 'monitor_ready', False), patch.object(functions, 'tampo_text', ''), \
     patch.object(functions, 'stop', wraps=functions.stop) as monitor_stop, \
     patch.object(functions.peer_tracking, 'cancel_auto_ping'), \
     patch.object(functions, 'reset_monitor_state'), \
     patch.object(functions, 'emit_tracking_event'), \
     patch.object(functions.cv2, 'imread', return_value=None), \
     patch.object(functions.steam_overlay, 'OverlayDetector'):
    assert functions._stop_for_pending_store_update() is False
    assert functions.run_monitor is True
    monitor_stop.assert_not_called()
    functions.fight = False
    functions.monitor(None)
    assert functions.run_monitor is False
    monitor_stop.assert_called_once_with()

# Ranking settings only stop at an idle frame boundary. Simulate a fight
# starting between the HTTP request and the monitor reading its next frame.
def request_idle_stop():
    with module.app.test_request_context('/stop-for-consent', method='POST'):
        return functions.stop_for_consent()


with patch.object(functions, 'run_monitor', True), patch.object(functions, 'fight', True), \
     patch.object(functions, 'stop') as stop_monitor, \
     patch.object(functions, '_consent_stop_request', None):
    response, status = request_idle_stop()
    assert status == 409 and response.get_json()['error'] == 'active_combat'
    assert functions._consent_stop_request is None
    with ThreadPoolExecutor(max_workers=1) as pool:
        for starts_fight in (True, False):
            functions.fight = False
            ready = functions.threading.Event()
            from concurrent.futures import Future
            class RegisteredRequest(Future):
                def result(self, *args, **kwargs):
                    ready.set()
                    return super().result(*args, **kwargs)
            with patch('concurrent.futures.Future', RegisteredRequest):
                result = pool.submit(request_idle_stop)
                assert ready.wait(2)
                response, status = request_idle_stop()
                assert status == 409 and response.get_json()['error'] == 'busy'
                functions.fight = starts_fight
                assert functions._finish_consent_stop() is (not starts_fight)
                if starts_fight:
                    response, status = result.result(timeout=2)
                    assert status == 409 and response.get_json()['error'] == 'active_combat'
                    stop_monitor.assert_not_called()
                else:
                    assert result.result(timeout=2).get_json() == {'request':'success'}
                    stop_monitor.assert_called_once_with()
                assert functions._consent_stop_request is None
    with patch('concurrent.futures.Future.result', side_effect=TimeoutError):
        response, status = request_idle_stop()
        assert status == 409 and response.get_json()['error'] == 'busy'
        assert functions._consent_stop_request is None
        assert functions._finish_consent_stop() is False
        stop_monitor.assert_called_once_with()

# Exercise the overlay coordinator without starting a real Windows window or
# reading the user's tracker state. The queue used by /interval is untouched.
class OverlayTestWindow:
    error = None
    def __init__(self, provider):
        self.provider = provider
        self.started = self.stopped = False
    def start(self):
        self.started = True
    def stop(self):
        self.stopped = True

overlay_windows, overlay_states = [], []
def make_overlay(provider):
    result = OverlayTestWindow(provider)
    overlay_windows.append(result)
    return result

class OverlayTestWait:
    def wait(self, _):
        overlay_states.append((tracker_overlay.status(), tracker_overlay._read_content(fake_tracking)))
        if len(overlay_states) == 4:
            raise StopIteration

fake_tracking = types.SimpleNamespace(
    langue_select='eng', run_monitor=True, monitor_ready=True, monitor_error=False,
    game_running=True, game_detected=True, capture_available=True, fight=True, mode_select='Arena', mode_detected=True,
    capture_session=types.SimpleNamespace(status={'backend': 'screen'}), steam_overlay_open=False,
    capture_display=types.SimpleNamespace(overlay_blocks=lambda hwnd: fake_tracking.steam_overlay.has_overlay_indicators(hwnd)),
    get_foreground_window=lambda: 123,
    get_window_text=lambda hwnd: 'ELDEN RING™' if hwnd == 123 else '',
    steam_overlay=types.SimpleNamespace(has_overlay_indicators=lambda hwnd: False),
    session_summary=types.SimpleNamespace(snapshot=lambda: {'last': {'result': 'victory', 'mode': 'Arena', 'opponent': 'A'}}),
    overlay_peer_roles=functions.overlay_peer_roles,
    peer_tracking=types.SimpleNamespace(passive_snapshot=lambda: {'status': 'active', 'enabled': True,
                                                                  'peers': [{'name': 'B', 'ping': 32}]}))

# Exercise the actual OCR recognizer and Steam observer together, then inspect
# the view published by the overlay worker. Everything here is synthetic.
peer_id = '76561198000000001'
peer_data = [{'id': peer_id, 'name': 'TestHunter', 'ping': 42, 'country_code': 'DE'}]
fake_roles = type(functions.overlay_peer_roles)()
role_tracking = types.SimpleNamespace(**vars(fake_tracking))
role_tracking.overlay_peer_roles = fake_roles
role_tracking.mode_select = 'Defense'
role_tracking.langue_select = 'fra'
role_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: {
    'status': 'active', 'enabled': True, 'peers': peer_data})
# Load the notification worker before replacing threading.Event globally for
# the overlay's single-cycle fixture; its wake event must stay a real event.
from application import steam_observation_sync
class OneOverlayCycle:
    def wait(self, _):
        raise StopIteration

# Result recognition clears fight before history and screenshots finish. A
# Steam snapshot in that interval must retain the current fight boundary.
with patch.object(functions, 'run_monitor', True), patch.object(functions, 'monitor_ready', True), \
     patch.object(functions, 'monitor_error', False), patch.object(functions, 'fight', False), \
     patch.object(functions, 'mode_detected', True), patch.object(functions, 'mode_select', 'Arena'), \
     patch.object(functions, 'time_start', 12345.0), \
     patch.object(functions.steam_history, 'observe', return_value=0) as observed, \
     patch.object(functions.steam_history, 'persist_avatars'), \
     patch.object(functions, '_capture_live_defense_roles'):
    functions._observe_steam_peers('active', [], {'observed': False})
    assert observed.call_args.kwargs['host_since'] == 12345.0
    with patch.object(functions, 'run_monitor', False):
        functions._observe_steam_peers('active', [], {'observed': False})
        assert observed.call_args.kwargs['host_since'] is None

with patch.object(functions, 'overlay_peer_roles', fake_roles), \
     patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()), \
     patch.object(functions, 'run_monitor', True), patch.object(functions, 'fight', True), \
     patch.object(functions, 'mode_select', 'Defense'), patch.object(functions, 'mode_detected', True), \
     patch.object(functions, 'game_locale', 'frafr'), \
     patch.object(functions.steam_history, 'observe', return_value=False), \
     patch.object(functions.steam_history, 'cancel_arena'), \
     patch.object(functions, '_cancel_pvp_encounter'), \
     patch.object(functions, 'record_sighting', return_value=False), \
     patch.object(functions, 'emit_tracking_event'):
    defense_invader = {'id': '76561198000000009', 'name': 'DefenseInvader', 'ping': 45}
    functions._observe_steam_peers('active', [defense_invader])
    fake_roles.observe({'name': 'DefenseInvader', 'role': 'invader', 'event': 'invaded',
                        'mode': 'Defense', 'relation': 'opponent'})
    functions._observe_steam_peers('active', [defense_invader, *peer_data])
    role_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: {
        'status': 'active', 'enabled': True, 'peers': [defense_invader, *peer_data]})
    text = 'Chasseur TestHunter invoqué.'
    functions.process_game_text(text, None, None, notification_text=text)
    assert fake_roles.annotate(peer_data)[0]['role'] == 'hunter'
    opts = dict(tracker_overlay.overlay_settings.DEFAULT_OPTIONS, show_avatars=False, show_rank=False,
                show_player_stats=False)
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(role_tracking)
        except StopIteration:
            pass
    assert tracker_overlay._view['cards'][1]['role'] == 'hunter'
    assert tracker_overlay._view['cards'][1]['country_name'] == 'Allemagne'
    functions._observe_steam_peers('active', [])
    functions._observe_steam_peers('active', [defense_invader])
    assert fake_roles.annotate(peer_data)[0]['role'] is None
    fake_roles.observe({'name': 'DefenseInvader', 'role': 'invader', 'event': 'invaded',
                        'mode': 'Defense', 'relation': 'opponent'})
    functions._observe_steam_peers('active', [defense_invader, *peer_data])
    functions.process_game_text(text, None, None, notification_text=text)
    assert fake_roles.annotate(peer_data)[0]['role'] == 'hunter'
    functions.reset_monitor_state()
    assert fake_roles.annotate(peer_data)[0]['role'] is None

    # The first explicit invasion may arrive before a mode is detected. Its
    # separate overlay-only recognizer still requires confirmation, and does
    # not itself alter the monitor's mode or combat state.
    functions.run_monitor = True
    functions.mode_detected = False
    invader = [{'id': '76561198000000002', 'name': 'TestInvader', 'ping': 50}]
    functions._observe_steam_peers('active', invader)
    text = 'Le Doigt sanglant TestInvader a envahi votre monde !'
    with patch.object(functions, 'overlay_invasion_tracker', player_sightings.SightingTracker()), \
         patch.object(functions, 'handle_invasion', return_value=True):
        functions.process_game_text(text, None, None, notification_text='')
        assert fake_roles.annotate(invader)[0]['role'] is None
        # Mode detection can happen between two successive OCR readings.
        functions.mode_detected = True
        functions.mode_select = 'Defense'
        functions.process_game_text(text, None, None, notification_text='')
        assert fake_roles.annotate(invader)[0]['role'] == 'invader'
        assert functions.mode_detected is True and functions.fight is False
    functions.reset_monitor_state()
    assert fake_roles.annotate(invader)[0]['role'] is None

# A unique connected Steam peer can represent the character in a confirmed
# ally or invader notification even when the two names differ. Exercise both
# presentation surfaces without persisting an identity link.
inferred_roles = type(functions.overlay_peer_roles)()
steam_peer = {'id': '76561198000000771', 'name': 'DifferentSteamName', 'ping': 28}
other_peer = {'id': '76561198000000772', 'name': 'OtherSteamName', 'ping': 45}
inferred_snapshot = {'status': 'active', 'enabled': True, 'ping_mode': 'active', 'peers': [steam_peer]}
inferred_tracking = types.SimpleNamespace(**vars(fake_tracking))
inferred_tracking.overlay_peer_roles = inferred_roles
inferred_tracking.mode_select = 'Defense'
inferred_tracking.langue_select = 'fra'
inferred_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: inferred_snapshot)
# Optional role collection must never prevent a normal fight result, even if
# the snapshot or persistence of evidence fails.
for fail_stage in ('snapshot', 'capture'):
    token = object()
    roles_for_failure = type(functions.overlay_peer_roles)()
    with patch.object(functions, 'overlay_peer_roles', roles_for_failure), \
         patch.object(functions, 'mode_select', 'Defense'), \
         patch.object(functions.steam_history, 'pvp_role_token', return_value=token), \
         patch.object(functions.steam_history, 'capture_pvp_invaders', side_effect=RuntimeError('test') if fail_stage == 'capture' else None), \
         patch.object(functions.steam_history, 'invalidate_pvp_role_evidence') as invalidate, \
         patch.object(functions.steam_history, 'finish_pvp_encounter', return_value=('', None, None)) as finish, \
         patch.object(roles_for_failure, 'with_defense_invader_snapshot', side_effect=RuntimeError('test') if fail_stage == 'snapshot' else roles_for_failure.with_defense_invader_snapshot), \
         patch.object(functions.app.logger, 'exception'):
        assert functions._finish_pvp_result('victory', '2026-11-30 22:00:00') == ('', None, None)
        invalidate.assert_called_once_with(token)
        finish.assert_called_once_with('victory', '2026-11-30 22:00:00', 'Defense')
with ExitStack() as role_patches:
    role_patches.enter_context(patch.object(functions, 'overlay_peer_roles', inferred_roles))
    role_patches.enter_context(patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()))
    role_patches.enter_context(patch.object(functions, 'overlay_invasion_tracker', player_sightings.SightingTracker()))
    role_patches.enter_context(patch.object(functions, 'run_monitor', True))
    role_patches.enter_context(patch.object(functions, 'monitor_ready', True))
    role_patches.enter_context(patch.object(functions, 'monitor_error', False))
    role_patches.enter_context(patch.object(functions, 'fight', True))
    role_patches.enter_context(patch.object(functions, 'mode_select', 'Defense'))
    role_patches.enter_context(patch.object(functions, 'mode_detected', True))
    role_patches.enter_context(patch.object(functions, 'game_locale', 'frafr'))
    role_patches.enter_context(patch.object(functions, 'handle_invasion', return_value=True))
    role_patches.enter_context(patch.object(functions.steam_history, 'observe', return_value=False))
    role_patches.enter_context(patch.object(functions.steam_history, 'persist_avatars'))
    role_token = object()
    role_patches.enter_context(patch.object(functions.steam_history, 'pvp_role_token', return_value=role_token))
    role_capture = role_patches.enter_context(patch.object(functions.steam_history, 'capture_pvp_invaders'))
    role_patches.enter_context(patch.object(functions, 'record_sighting', return_value=False))
    role_patches.enter_context(patch.object(functions, 'emit_tracking_event'))
    role_patches.enter_context(patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(inferred_snapshot)))
    role_patches.enter_context(patch.object(functions.overlay_settings, 'options', return_value=opts))
    role_patches.enter_context(patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}))
    role_patches.enter_context(patch.object(peer_rankings, 'tracker_members', return_value={}))
    for notice, expected_role, character_name in (
        ('Doigt crochu allié PersonnageAllie invoqué.', 'ally', 'PersonnageAllie'),
        ('Le Doigt sanglant PersonnageEnvahisseur a envahi votre monde !', 'invader', 'PersonnageEnvahisseur'),
    ):
        inferred_roles.clear()
        functions.sighting_tracker = player_sightings.SightingTracker()
        functions.overlay_invasion_tracker = player_sightings.SightingTracker()
        inferred_snapshot['peers'] = [steam_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        functions.process_game_text(notice, None, None, notification_text=notice)
        functions.process_game_text(notice, None, None, notification_text=notice)
        if expected_role == 'invader':
            assert any(call.args[0] is role_token and steam_peer['id'] in call.args[1]['invaders']
                       for call in role_capture.call_args_list if call.args[1] is not None)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert len(current) == 1 and current[0]['name'] == 'DifferentSteamName'
        assert current[0]['role'] == expected_role and current[0]['game_name'] == character_name
        with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
             patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
             patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
             patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
            try:
                tracker_overlay._worker(inferred_tracking)
            except StopIteration:
                pass
        card = tracker_overlay._view['cards'][0]
        assert card['name'] == 'DifferentSteamName' and card['role'] == expected_role
        assert card['game_name'] == character_name
        # A disconnect invalidates the association and a reconnect alone does
        # not transfer the earlier character name to the new Steam encounter.
        functions._observe_steam_peers('active', [])
        functions._observe_steam_peers('active', [steam_peer])
        cleared = inferred_roles.annotate([steam_peer])[0]
        assert cleared.get('role') is None and not cleared.get('game_name')

        # More than one connected peer leaves a different-name arrival
        # unassociated; the exact matching role path is tested separately.
        inferred_roles.clear()
        functions.sighting_tracker = player_sightings.SightingTracker()
        functions.overlay_invasion_tracker = player_sightings.SightingTracker()
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        functions.process_game_text(notice, None, None, notification_text=notice)
        functions.process_game_text(notice, None, None, notification_text=notice)
        ambiguous = character_client.get('/steam-peers').get_json()['peers']
        assert all(item.get('role') is None and not item.get('game_name') for item in ambiguous)

    # A confirmed hunter can be associated with the only new, still-unassigned
    # Steam connection after the defending player has identified the invader.
    # This association is transient and must never reassign the invader.
    third_peer = {'id': '76561198000000773', 'name': 'ThirdSteamName', 'ping': 61}
    invader_notice = 'Le Doigt sanglant PersonnageEnvahisseur a envahi votre monde !'
    hunter_call = 'Invocation du Chasseur PersonnageChasseur.'
    hunter_arrival = 'Chasseur PersonnageChasseur invoqué.'

    def reset_hunter_scenario(peers):
        inferred_roles.clear()
        functions.sighting_tracker = player_sightings.SightingTracker()
        functions.overlay_invasion_tracker = player_sightings.SightingTracker()
        inferred_snapshot['peers'] = peers
        functions._observe_steam_peers('active', peers)

    def notify_twice(notice):
        functions.process_game_text(notice, None, None, notification_text=notice)
        functions.process_game_text(notice, None, None, notification_text=notice)

    # An invader already identified in our world may be followed by one
    # newly connected ally. Once that ally departs, a different new Steam
    # connection may identify a second invader, without changing the first.
    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    summoned_ally = 'Doigt crochu allié PersonnageAllie invoqué.'
    notify_twice(summoned_ally)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [(item['id'], item['role'], item.get('game_name')) for item in current] == [
        (steam_peer['id'], 'invader', 'PersonnageEnvahisseur'),
        (other_peer['id'], 'ally', 'PersonnageAllie')]
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(inferred_tracking)
        except StopIteration:
            pass
    assert [(item['id'], item['role'], item.get('game_name')) for item in tracker_overlay._view['cards']] == [
        (steam_peer['id'], 'invader', 'PersonnageEnvahisseur'),
        (other_peer['id'], 'ally', 'PersonnageAllie')]

    notify_twice('Le Doigt crochu PersonnageAllie est retourné dans son monde.')
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [item['role'] for item in current] == ['invader', 'ally']
    assert current[1].get('game_name') == 'PersonnageAllie'
    inferred_snapshot['peers'] = [steam_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    inferred_snapshot['peers'] = [steam_peer, third_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    second_invader = 'Le Doigt sanglant DeuxiemeEnvahisseur a envahi votre monde !'
    notify_twice(second_invader)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [(item['id'], item['role'], item.get('game_name')) for item in current] == [
        (steam_peer['id'], 'invader', 'PersonnageEnvahisseur'),
        (third_peer['id'], 'invader', 'DeuxiemeEnvahisseur')]
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(inferred_tracking)
        except StopIteration:
            pass
    assert [(item['role'], item.get('game_name')) for item in tracker_overlay._view['cards']] == [
        ('invader', 'PersonnageEnvahisseur'), ('invader', 'DeuxiemeEnvahisseur')]

    # A hunter already identified after the first invader is another known
    # participant, and must remain a hunter when a third Steam peer invades.
    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_arrival)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [item['role'] for item in current] == ['invader', 'hunter']
    inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(second_invader)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [(item['role'], item.get('game_name')) for item in current] == [
        ('invader', 'PersonnageEnvahisseur'),
        ('hunter', 'PersonnageChasseur'),
        ('invader', 'DeuxiemeEnvahisseur')]
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(inferred_tracking)
        except StopIteration:
            pass
    assert [(item['role'], item.get('game_name')) for item in tracker_overlay._view['cards']] == [
        ('invader', 'PersonnageEnvahisseur'),
        ('hunter', 'PersonnageChasseur'),
        ('invader', 'DeuxiemeEnvahisseur')]

    # A confirmed departure can exclude that already identified Steam peer
    # while Steam briefly still reports it. Two unknown arrivals remain
    # ambiguous and must never be guessed.
    for retain_departed in (False, True):
        reset_hunter_scenario([steam_peer])
        notify_twice(invader_notice)
        if retain_departed:
            inferred_snapshot['peers'] = [steam_peer, other_peer]
            functions._observe_steam_peers('active', inferred_snapshot['peers'])
            notify_twice(summoned_ally)
            notify_twice('Le Doigt crochu PersonnageAllie est retourné dans son monde.')
        inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        notify_twice(second_invader)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert current[0]['role'] == 'invader'
        if retain_departed:
            assert (current[1]['role'], current[1].get('game_name')) == ('ally', 'PersonnageAllie')
            assert (current[2]['role'], current[2].get('game_name')) == ('invader', 'DeuxiemeEnvahisseur')
        else:
            assert all(item['role'] is None and not item.get('game_name') for item in current[1:])

    # A departure with no established Steam association cannot exclude an
    # already-present unknown player to make a later new arrival unique.
    reset_hunter_scenario([steam_peer, other_peer])
    notify_twice('Le Doigt sanglant DifferentSteamName a envahi votre monde !')
    notify_twice('Le Doigt crochu PersonnageInconnu est retourné dans son monde.')
    inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(second_invader)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert current[0]['role'] == 'invader'
    assert all(item['role'] is None and not item.get('game_name') for item in current[1:])

    # Two independent readings from one image can confirm the participant
    # roles, without adding any scoring operation or combat transition.
    reset_hunter_scenario([steam_peer])
    ally_notice = 'Doigt crochu allié PersonnageAllie invoqué.'
    ally_departure = 'Le Doigt crochu PersonnageAllie est retourné dans son monde.'
    with patch.object(functions, 'apply_score') as score:
        functions.process_game_text(ally_notice, None, None,
                                    role_confirmation=(ally_notice, ally_notice))
        current = character_client.get('/steam-peers').get_json()['peers']
        assert current[0]['role'] == 'ally' and current[0]['game_name'] == 'PersonnageAllie'
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        functions.process_game_text(invader_notice, None, None,
                                    role_confirmation=(invader_notice, invader_notice))
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [item['role'] for item in current] == ['ally', 'invader']
        functions.process_game_text(ally_departure, None, None,
                                    role_confirmation=(ally_departure, ally_departure))
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [item['role'] for item in current] == ['ally', 'invader']
        score.assert_not_called()

    # Keep the first readable ally notification's candidates even when the
    # invader connects and is confirmed before the ally's second OCR reading.
    # A later second invader must not be blocked by the earlier arrivals.
    arrival_clock = [1000.0]
    with patch.object(inferred_roles, '_clock', side_effect=lambda: arrival_clock[0]), \
         patch.object(functions, 'apply_score') as score:
        reset_hunter_scenario([steam_peer])
        functions.process_game_text(ally_notice, None, None)
        assert inferred_roles.annotate([steam_peer])[0]['role'] is None
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        notify_twice(invader_notice)
        assert all(card['role'] is None for card in inferred_roles.annotate(inferred_snapshot['peers']))
        functions.process_game_text(ally_notice, None, None)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [item['role'] for item in current] == ['ally', 'invader']
        arrival_clock[0] += 12
        inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        notify_twice(second_invader)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [(item['role'], item.get('game_name')) for item in current] == [
            ('ally', 'PersonnageAllie'), ('invader', 'PersonnageEnvahisseur'), ('invader', 'DeuxiemeEnvahisseur')]
        with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
             patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
             patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
             patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
            try:
                tracker_overlay._worker(inferred_tracking)
            except StopIteration:
                pass
        assert [item['role'] for item in tracker_overlay._view['cards']] == ['ally', 'invader', 'invader']
        score.assert_not_called()

        # A Steam arrival during the optional second reading must not change
        # the candidates recorded just before that reading started.
        reset_hunter_scenario([steam_peer])
        functions._stage_defense_arrivals(ally_notice)
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        functions.process_game_text(ally_notice, None, None,
                                    role_confirmation=(ally_notice, ally_notice))
        notify_twice(invader_notice)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [item['role'] for item in current] == ['ally', 'invader']
        score.assert_not_called()

        # If both Steam peers were already present before either notification,
        # their identities stay unknown. Two confirmed, distinct arrivals can
        # nevertheless exclude that pair from a later third arrival.
        reset_hunter_scenario([steam_peer])
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        notify_twice(ally_notice)
        notify_twice(invader_notice)
        assert all(card['role'] is None for card in inferred_roles.annotate(inferred_snapshot['peers']))
        arrival_clock[0] += 12
        inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        notify_twice(second_invader)
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [item['role'] for item in current] == [None, None, 'invader']
        assert all(not item.get('game_name') for item in current[:2])
        score.assert_not_called()

    # Keep the summoned ally, then identify the one new invader regardless of
    # whether its confirmed OCR notification or Steam snapshot arrives first.
    for steam_first in (True, False):
        reset_hunter_scenario([steam_peer])
        notify_twice('Doigt crochu allié PersonnageAllie invoqué.')
        assert inferred_roles.annotate([steam_peer])[0]['role'] == 'ally'
        if not steam_first:
            notify_twice(invader_notice)
            assert inferred_roles.annotate([steam_peer])[0]['role'] == 'ally'
        inferred_snapshot['peers'] = [steam_peer, other_peer]
        functions._observe_steam_peers('active', inferred_snapshot['peers'])
        if steam_first:
            notify_twice(invader_notice)
        expected = [(steam_peer['id'], 'ally', 'PersonnageAllie'),
                    (other_peer['id'], 'invader', 'PersonnageEnvahisseur')]
        current = character_client.get('/steam-peers').get_json()['peers']
        assert [(item['id'], item['role'], item.get('game_name')) for item in current] == expected
        with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
             patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
             patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
             patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
            try:
                tracker_overlay._worker(inferred_tracking)
            except StopIteration:
                pass
        assert [(item['id'], item['role'], item.get('game_name'))
                for item in tracker_overlay._view['cards']] == expected

    # Two newly observed Steam peers cannot both be the one invader. Losing
    # one later must not retroactively transfer that earlier notification.
    reset_hunter_scenario([steam_peer])
    notify_twice('Doigt crochu allié PersonnageAllie invoqué.')
    inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(invader_notice)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [item['role'] for item in current] == ['ally', None, None]
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [item['role'] for item in current] == ['ally', None]

    # Losing and reconnecting an invader must not restore its previous game
    # identity without a new confirmed event; the ally remains associated.
    reset_hunter_scenario([steam_peer])
    notify_twice('Doigt crochu allié PersonnageAllie invoqué.')
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(invader_notice)
    assert [item['role'] for item in inferred_roles.annotate(inferred_snapshot['peers'])] == ['ally', 'invader']
    inferred_snapshot['peers'] = [steam_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [item['role'] for item in current] == ['ally', None]
    assert not current[1].get('game_name')

    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    identified = inferred_roles.annotate([steam_peer])[0]
    assert identified['role'] == 'invader' and identified['game_name'] == 'PersonnageEnvahisseur'
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_call)
    current = character_client.get('/steam-peers').get_json()['peers']
    assert [(item['id'], item['role'], item.get('game_name')) for item in current] == [
        (steam_peer['id'], 'invader', 'PersonnageEnvahisseur'),
        (other_peer['id'], 'hunter', 'PersonnageChasseur')]
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(inferred_tracking)
        except StopIteration:
            pass
    assert [(item['id'], item['role'], item.get('game_name')) for item in tracker_overlay._view['cards']] == [
        (steam_peer['id'], 'invader', 'PersonnageEnvahisseur'),
        (other_peer['id'], 'hunter', 'PersonnageChasseur')]

    # A sole invader is not converted into a hunter, even after an actual
    # hunter arrival notification; the second Steam peer must be present.
    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    notify_twice(hunter_arrival)
    assert inferred_roles.annotate([steam_peer])[0]['role'] == 'invader'

    # Without a preceding invader association a unique, differently named
    # peer is not identified as a hunter from arrival text alone.
    reset_hunter_scenario([other_peer])
    notify_twice(hunter_arrival)
    assert inferred_roles.annotate([other_peer])[0]['role'] is None

    # Two new candidates remain ambiguous even when the invader is known.
    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    inferred_snapshot['peers'] = [steam_peer, other_peer, third_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_arrival)
    roles = [item['role'] for item in inferred_roles.annotate(inferred_snapshot['peers'])]
    assert roles == ['invader', None, None]

    # Even a matching display name cannot disambiguate two Steam peers that
    # carry the same name as the confirmed game character.
    reset_hunter_scenario([steam_peer])
    notify_twice(invader_notice)
    namesake_one = dict(other_peer, name='PersonnageChasseur')
    namesake_two = dict(third_peer, name='PersonnageChasseur')
    inferred_snapshot['peers'] = [steam_peer, namesake_one, namesake_two]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_arrival)
    roles = [item['role'] for item in inferred_roles.annotate(inferred_snapshot['peers'])]
    assert roles == ['invader', None, None]

    # A peer already present before the invader was identified could be an
    # ally; it is not evidence that the peer is the later-arriving hunter.
    reset_hunter_scenario([steam_peer, other_peer])
    notify_twice('Le Doigt sanglant DifferentSteamName a envahi votre monde !')
    assert inferred_roles.annotate([steam_peer, other_peer])[0]['role'] == 'invader'
    notify_twice(hunter_arrival)
    roles = [item['role'] for item in inferred_roles.annotate([steam_peer, other_peer])]
    assert roles == ['invader', None]

    # A co-invader cannot be matched to a Steam peer before the host is known;
    # it also cannot establish the premise used by defense hunter inference.
    reset_hunter_scenario([steam_peer])
    inferred_roles.observe({'name': 'DifferentSteamName', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Invasion', 'relation': 'coinvader'})
    assert inferred_roles.annotate([steam_peer])[0]['role'] is None
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_arrival)
    roles = [item['role'] for item in inferred_roles.annotate(inferred_snapshot['peers'])]
    assert roles == [None, None]

    # Exercise the real OCR path: without an identified host, a co-invader
    # notification does not assign that role to the host's Steam profile.
    reset_hunter_scenario([steam_peer])
    functions.mode_select = 'Invasion'
    notify_twice('Le Doigt sanglant DifferentSteamName a envahi votre monde !')
    assert inferred_roles.annotate([steam_peer])[0]['role'] is None
    functions.mode_select = 'Defense'
    inferred_snapshot['peers'] = [steam_peer, other_peer]
    functions._observe_steam_peers('active', inferred_snapshot['peers'])
    notify_twice(hunter_arrival)
    roles = [item['role'] for item in inferred_roles.annotate(inferred_snapshot['peers'])]
    assert roles == [None, None]

    # Early recognition is valid in our own world before a defense begins,
    # even while searching for an invasion. Once loading into another world
    # or fighting there, the same wording cannot establish a defense invader.
    for mode, detected, fighting, phase, should_observe in (
        ('Arena', False, False, None, True),
        ('Invasion', True, False, 'search', True),
        ('Invasion', True, False, 'loading', False),
        ('Invasion', True, True, 'fight', False),
        ('Arena', True, True, None, False),
    ):
        with patch.object(functions, 'mode_select', mode), \
             patch.object(functions, 'mode_detected', detected), \
             patch.object(functions, 'fight', fighting), \
             patch.object(functions, 'invasion_phase', phase), \
             patch.object(functions.overlay_invasion_tracker, 'observe', return_value=[]) as early, \
             patch.object(functions.sighting_tracker, 'observe', return_value=[]):
            functions.process_game_text(invader_notice, None, None, notification_text=invader_notice)
            assert bool(early.call_count) is should_observe, (mode, fighting, phase)

# Ending a defense retires the defeated invader's active association, while
# preserving its visual role and all other connected participants' roles.
remaining_roles = type(functions.overlay_peer_roles)()
participants = [
    {'id': '76561198000000781', 'name': 'FirstInvader'},
    {'id': '76561198000000782', 'name': 'SecondInvader'},
    {'id': '76561198000000783', 'name': 'FriendlyAlly'},
]
remaining_roles.update_peers('active', participants)
for participant, role in zip(participants, ('invader', 'invader', 'ally')):
    remaining_roles.observe({'name': participant['name'], 'role': role,
                             'event': 'joined' if role == 'ally' else 'invaded',
                             'mode': 'Defense', 'relation': 'ally' if role == 'ally' else 'opponent'})
assert [item['role'] for item in remaining_roles.annotate(participants)] == ['invader', 'invader', 'ally']
with patch.object(functions, 'overlay_peer_roles', remaining_roles), \
     patch.object(functions, 'mode_select', 'Defense'), \
     patch.object(functions, 'opponent_name', 'FirstInvader'), \
     patch.object(functions.steam_history, 'finish_pvp_encounter', return_value=('', None, None)):
    functions._finish_pvp_result('victory', '2026-01-01 12:00:00')
assert [item['role'] for item in remaining_roles.annotate(participants)] == ['invader', 'invader', 'ally']
assert participants[0]['id'] not in remaining_roles._bindings

# A defense start already announces the invader. The following confirmed OCR
# still records the sighting and updates the overlay role, without announcing
# the same arrival twice. Different players and independent arrivals remain.

# A join failure is an event rather than a fight. Repeated OCR is suppressed,
# and a new search re-arms it even if it happens within the debounce window.
for failure_language in ('frafr', 'engus'):
    failure_catalog = functions.game_messages()[failure_language]
    for failure_id in ('2411200', '2411210', '2521200', '2521210'):
        for failure_source in ('primary', 'secondary'):
            with ExitStack() as failure_patches:
                for field, value in (('game_locale', failure_language), ('mode_select', 'Invasion'),
                                     ('mode_detected', True), ('fight', False), ('invasion_phase', 'search'),
                                     ('invasion_failure_last_seen', None), ('invasion_search_extent', None),
                                     ('invasion_search_history_id', None), ('invasion_roles_prepared', False),
                                     ('invasion_search_visibility', functions.SearchVisibility())):
                    failure_patches.enter_context(patch.object(functions, field, value))
                failure_patches.enter_context(patch.object(functions.invasion_host_window, 'reset'))
                failure_patches.enter_context(patch.object(functions.invasion_host_window, 'search'))
                failure_patches.enter_context(patch.object(functions.sighting_tracker, 'observe', return_value=[]))
                failure_patches.enter_context(patch.object(functions.overlay_invasion_tracker, 'observe', return_value=[]))
                event = failure_patches.enter_context(patch.object(functions, 'emit_tracking_event'))
                score = failure_patches.enter_context(patch.object(functions, 'apply_score'))
                capture = failure_patches.enter_context(patch.object(functions, 'add_capture'))
                begin = failure_patches.enter_context(patch.object(functions, '_begin_pvp_encounter'))
                finish = failure_patches.enter_context(patch.object(functions, '_finish_pvp_result'))
                monotonic = failure_patches.enter_context(patch.object(functions.time, 'monotonic', return_value=100.0))
                notice = failure_catalog[failure_id]
                primary = notice if failure_source == 'primary' else ''
                secondary = notice if failure_source == 'secondary' else None
                functions.process_game_text(primary, None, None, notification_text=secondary)
                functions.process_game_text(primary, None, None, notification_text=secondary)
                failures = lambda: [call for call in event.call_args_list
                                    if call.args and call.args[0].startswith("Échec de l'invasion.")]
                assert len(failures()) == 1, (failure_language, failure_id, failure_source)
                assert functions.invasion_phase is None and not functions.fight
                monotonic.return_value = 101.0
                functions.process_game_text(failure_catalog['2331200'], None, None)
                assert functions.invasion_phase == 'search', (failure_language, failure_id)
                monotonic.return_value = 102.0
                functions.process_game_text(primary, None, None, notification_text=secondary)
                assert len(failures()) == 2, (failure_language, failure_id, failure_source)
                score.assert_not_called()
                capture.assert_not_called()
                begin.assert_not_called()
                finish.assert_not_called()

defense_roles = type(functions.overlay_peer_roles)()
defense_peer = {'id': '76561198000000999', 'name': 'DuplicateTest', 'ping': 50}
defense_roles.update_peers('active', [defense_peer])
from datetime import datetime as test_datetime
real_record_sighting = functions.record_sighting
def record_sighting_at_test_time(sighting):
    observed_at = test_datetime.fromtimestamp(1700000000 + clock.return_value).isoformat()
    return real_record_sighting(sighting, observed_at=observed_at)
with patch.object(functions, 'overlay_peer_roles', defense_roles), \
     patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()), \
     patch.object(functions, 'overlay_invasion_tracker', player_sightings.SightingTracker()), \
     patch.object(functions, 'run_monitor', True), patch.object(functions, 'fight', False), \
     patch.object(functions, 'mode_select', 'Arena'), patch.object(functions, 'mode_detected', False), \
     patch.object(functions, 'game_locale', 'frafr'), patch.object(functions, 'time_start', 0), \
     patch.object(functions, 'opponent_name', ''), patch.object(functions, 'invasion_phase', None), \
     patch.object(functions, '_begin_pvp_encounter'), patch.object(functions, 'apply_score'), \
     patch.object(functions.cv2, 'imread', return_value=np.zeros((30, 30, 3), dtype=np.uint8)), \
     patch.object(functions.cv2, 'imwrite', return_value=True), \
     patch.object(functions, 'record_sighting', side_effect=record_sighting_at_test_time) as record, \
     patch.object(functions, 'emit_tracking_event') as event, \
     patch.object(functions.sound_notifications, 'notify') as sound, \
     patch.object(functions.time, 'time', return_value=1000) as clock:
    arrival = 'Le Doigt sanglant DuplicateTest a envahi votre monde !'
    functions.process_game_text(arrival, 'unused-test-image', None, notification_text=arrival)
    functions.process_game_text(arrival, 'unused-test-image', None, notification_text=arrival)
    assert [call.args[0] for call in event.call_args_list] == ['DuplicateTest a envahi votre monde']
    sound.assert_called_once_with('defense_invader')
    assert record.call_count >= 1
    recorded = player_sightings.read_sightings()
    assert any(item['name'] == 'DuplicateTest' and item['role'] == 'invader' and
               item['relation'] == 'opponent' and item['event'] == 'invaded' for item in recorded)
    assert defense_roles.annotate([defense_peer])[0]['role'] == 'invader'

    other = 'Le Doigt sanglant OtherTest a envahi votre monde !'
    functions.process_game_text(other, 'unused-test-image', None, notification_text=other)
    assert event.call_args.args[0] == 'OtherTest a envahi votre monde'
    assert sound.call_count == 2
    functions.process_game_text(other, 'unused-test-image', None, notification_text=other)
    assert sound.call_count == 2

    # A later independent arrival of the same name is not hidden indefinitely.
    clock.return_value = 1046
    functions.process_game_text(arrival, 'unused-test-image', None, notification_text=arrival)
    assert event.call_args.args[0] == 'DuplicateTest a envahi votre monde'
    assert sound.call_count == 3

    # A game name is never interpreted as markup in the matching notification.
    unsafe = 'Le Doigt sanglant Other<Test>& a envahi votre monde !'
    functions.process_game_text(unsafe, 'unused-test-image', None, notification_text=unsafe)
    assert event.call_args.args[0] == 'Other&lt;Test&gt;&amp; a envahi votre monde'
    assert sound.call_count == 4

    # The same observed name is a co-invader in Invasion, not a Defense start.
    functions.mode_select = 'Invasion'
    functions.process_game_text(arrival, 'unused-test-image', None, notification_text=arrival)
    assert event.call_args.args[0] == 'Autre envahisseur arrivé : DuplicateTest'
    assert sound.call_count == 4

# The overlay can use the unique, currently connected arena participant that
# the existing history tracker observed, without reading or writing real data.
arena_tracking = types.SimpleNamespace(**vars(fake_tracking))
arena_tracking.overlay_peer_roles = type(functions.overlay_peer_roles)()
arena_tracking.steam_history = functions.steam_history
arena_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: {
    'status': 'active', 'enabled': True, 'peers': peer_data})
with patch.object(functions.steam_history, '_known', {}), \
     patch.object(functions.steam_history, '_arena', None), \
     patch.object(functions.steam_history, 'record_detection', return_value=42), \
     patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
    functions.steam_history.observe('active', peer_data, 'Arena')
    functions.steam_history.begin_arena()
    try:
        tracker_overlay._worker(arena_tracking)
    except StopIteration:
        pass
    assert tracker_overlay._view['cards'][0]['role'] == 'duelist'
    assert tracker_overlay._view['status_kind'] == 'fight'
    arena_tracking.fight = False
    try:
        tracker_overlay._worker(arena_tracking)
    except StopIteration:
        pass
    assert tracker_overlay._view['cards'][0]['role'] is None

# No OS window or monitor is started. The overlay provider must return no text
# as soon as monitoring is stopped, starting, errored or unable to capture,
# including when focus changes before the monitor has processed a new frame.
overlay_window_fixtures = ExitStack()
overlay_window_fixtures.enter_context(patch.object(tracker_overlay.win32gui, 'FindWindow', return_value=123))
overlay_window_fixtures.enter_context(patch.object(tracker_overlay.win32gui, 'IsWindowVisible', side_effect=lambda hwnd: hwnd == 123))
overlay_window_fixtures.enter_context(patch.object(tracker_overlay.win32gui, 'IsIconic', return_value=False))
tracker_overlay._set_state(('test overlay',), 'running', options={'visibility_mode': 'capture'})
assert tracker_overlay._read_content(fake_tracking) == ('test overlay',)
assert tracker_overlay._window_content(fake_tracking) == {'lines': ('test overlay',), 'capture_active': True, 'options': {'visibility_mode': 'capture'}, 'view': None}
for attribute, unavailable in (('run_monitor', False), ('monitor_ready', False),
                               ('monitor_error', True), ('capture_available', False)):
    with patch.object(fake_tracking, attribute, unavailable):
        assert tracker_overlay._read_content(fake_tracking) == (), attribute
        assert tracker_overlay._window_content(fake_tracking) == [], attribute
with patch.object(fake_tracking, 'get_foreground_window', return_value=456):
    assert tracker_overlay._read_content(fake_tracking) == ()
with patch.object(fake_tracking, 'get_foreground_window', return_value=0):
    assert tracker_overlay._read_content(fake_tracking) == ()
with patch.object(fake_tracking.steam_overlay, 'has_overlay_indicators', return_value=True):
    assert tracker_overlay._read_content(fake_tracking) == ()
with patch.object(fake_tracking, 'get_foreground_window', side_effect=OSError('unavailable')):
    assert tracker_overlay._read_content(fake_tracking) == ()
with patch.object(fake_tracking.steam_overlay, 'has_overlay_indicators', side_effect=OSError('unavailable')):
    assert tracker_overlay._read_content(fake_tracking) == ()
assert tracker_overlay._read_content(fake_tracking) == ('test overlay',)

# Display policy uses independent foreground, window visibility and capture
# signals. These are all mocked: no real window is opened or inspected.
display_view = {'status': 'Running', 'status_kind': 'tracking', 'labels': {'tracking': 'Tracker', 'capture_paused': 'Capture paused'}}
def set_display_policy(mode):
    tracker_overlay._set_state(('Mode : Arena',), 'running',
                               options={'visibility_mode': mode, 'show_status': True}, view=display_view)

with patch.object(tracker_overlay.win32gui, 'FindWindow', return_value=123), \
     patch.object(tracker_overlay.win32gui, 'IsWindowVisible', return_value=True), \
     patch.object(tracker_overlay.win32gui, 'IsIconic', return_value=False):
    for policy in ('capture', 'capture_background', 'game_foreground', 'game_visible', 'tracking', 'always'):
        set_display_policy(policy)
        content = tracker_overlay._window_content(fake_tracking)
        assert content['capture_active'] is True and content['view']['status'] == 'Running', policy
        assert tracker_overlay._read_content(fake_tracking) == content['lines']
    # Screen capture cannot continue after losing focus; WGC can.
    with patch.object(fake_tracking, 'get_foreground_window', return_value=456):
        set_display_policy('capture')
        assert tracker_overlay._window_content(fake_tracking) == []
        for policy in ('game_visible', 'always'):
            set_display_policy(policy)
            content = tracker_overlay._window_content(fake_tracking)
            assert content['capture_active'] is False and content['view']['status'] == 'Capture paused', policy
            assert content['view']['status_kind'] == 'capture_paused'
            assert content['lines'][0] == 'Mode : Arena'
            assert display_view['status'] == 'Running' and display_view['status_kind'] == 'tracking'  # shared state was not changed
        for policy in ('capture', 'capture_background', 'game_foreground'):
            set_display_policy(policy)
            assert tracker_overlay._window_content(fake_tracking) == [], policy
        for policy in ('game_visible', 'tracking', 'always'):
            set_display_policy(policy)
            assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False, policy
        with patch.object(fake_tracking.capture_session, 'status', {'backend': 'wgc'}):
            for policy in ('capture', 'game_foreground'):
                set_display_policy(policy)
                assert tracker_overlay._window_content(fake_tracking) == [], policy
            for policy in ('capture_background', 'game_visible', 'tracking', 'always'):
                set_display_policy(policy)
                content = tracker_overlay._window_content(fake_tracking)
                assert content['capture_active'] is True and content['view']['status'] == 'Running', policy
    # Steam overlay or stale/paused capture must turn the indicator red even
    # if Windows still considers the game window to be in the foreground.
    for context in (patch.object(fake_tracking.steam_overlay, 'has_overlay_indicators', return_value=True),
                    patch.object(fake_tracking, 'capture_available', False),
                    patch.object(fake_tracking, 'steam_overlay_open', True),
                    patch.object(fake_tracking.capture_display, 'overlay_blocks', side_effect=OSError('unavailable')),
                    patch.object(fake_tracking.capture_session, 'status', {'backend': 'waiting'}),
                    patch.object(fake_tracking, 'capture_session', None)):
        with context:
            for policy in ('capture', 'capture_background'):
                set_display_policy(policy)
                assert tracker_overlay._window_content(fake_tracking) == []
            for policy in ('game_foreground', 'game_visible', 'tracking', 'always'):
                set_display_policy(policy)
                assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False
    # Minimized or invisible game cannot produce capture, even if the last
    # foreground/capture readings are stale.
    for context in (patch.object(tracker_overlay.win32gui, 'IsWindowVisible', return_value=False),
                    patch.object(tracker_overlay.win32gui, 'IsIconic', return_value=True)):
        with context:
            for policy in ('capture', 'capture_background', 'game_foreground', 'game_visible'):
                set_display_policy(policy)
                assert tracker_overlay._window_content(fake_tracking) == []
            set_display_policy('always')
            assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False
    # A stopped, initialising or failed monitor may still be shown outside the
    # capture-only policy but cannot show a green indicator.
    for attribute, value in (('run_monitor', False), ('monitor_ready', False), ('monitor_error', True)):
        with patch.object(fake_tracking, attribute, value):
            set_display_policy('capture')
            assert tracker_overlay._window_content(fake_tracking) == []
            for policy in ('game_visible', 'always'):
                set_display_policy(policy)
                assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False
            set_display_policy('tracking')
            assert bool(tracker_overlay._window_content(fake_tracking)) is (attribute != 'run_monitor')
    # A missing/unknown game is not a paused capture, and specific startup,
    # error and waiting messages must survive asynchronous state changes.
    for game_running in (False, None):
        with patch.object(fake_tracking, 'game_running', game_running), \
             patch.object(fake_tracking, 'capture_available', False):
            set_display_policy('tracking')
            content = tracker_overlay._window_content(fake_tracking)
            assert content['capture_active'] is False
            assert content['view']['status'] == 'Running' and content['view']['status_kind'] == 'tracking'
    for kind in ('stopped', 'starting', 'error', 'waiting_game'):
        specific = {'status': 'Specific state', 'status_kind': kind,
                    'labels': {'capture_paused': 'Capture paused'}}
        tracker_overlay._set_state(('Specific state',), 'running',
                                   options={'visibility_mode': 'tracking', 'show_status': True}, view=specific)
        with patch.object(fake_tracking, 'capture_available', False):
            content = tracker_overlay._window_content(fake_tracking)
            assert content['view']['status'] == 'Specific state' and content['view']['status_kind'] == kind
            assert content['lines'] == ('Specific state',)
    with patch.object(fake_tracking, 'game_running', True), patch.object(fake_tracking, 'capture_available', False):
        set_display_policy('tracking')
        assert tracker_overlay._window_content(fake_tracking)['view']['status_kind'] == 'capture_paused'
    with patch.object(fake_tracking, 'get_foreground_window', side_effect=OSError('unavailable')):
        set_display_policy('capture')
        assert tracker_overlay._window_content(fake_tracking) == []
        set_display_policy('always')
        assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False

for changes in ({'FindWindow': 0}, {'IsWindowVisible': False}, {'IsIconic': True}):
    with ExitStack() as contexts:
        contexts.enter_context(patch.object(tracker_overlay.win32gui, 'FindWindow', return_value=changes.get('FindWindow', 123)))
        contexts.enter_context(patch.object(tracker_overlay.win32gui, 'IsWindowVisible', return_value=changes.get('IsWindowVisible', True)))
        contexts.enter_context(patch.object(tracker_overlay.win32gui, 'IsIconic', return_value=changes.get('IsIconic', False)))
        contexts.enter_context(patch.object(fake_tracking, 'get_foreground_window', return_value=456))
        set_display_policy('game_visible')
        assert tracker_overlay._window_content(fake_tracking) == [], changes
        set_display_policy('always')
        assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False, changes

with patch.object(tracker_overlay.win32gui, 'FindWindow', side_effect=OSError('unavailable')):
    set_display_policy('game_visible')
    assert tracker_overlay._window_content(fake_tracking) == []
    set_display_policy('always')
    assert tracker_overlay._window_content(fake_tracking)['capture_active'] is False
set_display_policy('unknown')
assert tracker_overlay._window_content(fake_tracking) == []
tracker_overlay._set_state((), 'disabled', options={'visibility_mode': 'always'})
assert tracker_overlay._window_content(fake_tracking) == []
tracker_overlay._set_state(('test overlay',), 'running', options={'visibility_mode': 'capture'})
snapshot = tracker_overlay.tracker_overlay_data.build_snapshot(
    language='eng', mode='Arena',
    session={'last': {'result': 'victory', 'mode': 'Arena', 'opponent': 'OLD_RESULT_OPPONENT'}},
    peers={'status': 'active', 'enabled': True,
           'peers': [{'name': f'Peer_{i:02}', 'ping': i * 10} for i in range(16)]})
message = 'detected event ' + 'message ' * 7
formatted = tracker_overlay._format(snapshot, message)
assert snapshot['status_text'] not in formatted
assert snapshot['mode_text'] in formatted[0]
assert all(any(f'Peer_{i:02} · {i * 10} ms' == line for line in formatted) for i in range(16))
assert all('OLD_RESULT_OPPONENT' not in line for line in formatted)
assert snapshot['labels']['peers'] not in formatted
assert snapshot['labels']['last_event'] not in formatted
assert len(formatted[formatted.index('Peer_15 · 150 ms') + 1:]) == 2
assert 'detected event' in formatted[-2]
unknown_mode = tracker_overlay.tracker_overlay_data.build_snapshot(language='eng', mode='')
formatted_empty = tracker_overlay._format(unknown_mode, '')
assert unknown_mode['mode_text'] in formatted_empty[0]
assert unknown_mode['labels']['peers'] not in formatted_empty
assert unknown_mode['labels']['last_event'] not in formatted_empty
assert formatted_empty[-1] == unknown_mode['labels']['no_event']
for peer_status, peer_list, expected in [
        ('active', [], 0), ('active', [{'name': 'One'}, {'name': 'Two'}], 2),
        ('starting', [], None), ('disabled', [], None), ('game_closed', [], None),
        ('steam_unavailable', [], None), ('waiting_log', [], None), ('helper_error', [], None)]:
    count_snapshot = tracker_overlay.tracker_overlay_data.build_snapshot(
        language='eng', peers={'status': peer_status, 'enabled': peer_status != 'disabled', 'peers': peer_list})
    assert tracker_overlay._player_count(count_snapshot) == expected, peer_status
    count_lines = tracker_overlay._format(count_snapshot, '',
        {'show_status': False, 'show_mode': False, 'show_peers': False,
         'show_event': False, 'show_player_count': True})
    assert count_lines == [count_snapshot['labels']['player_count'] + ' : ' +
                           (str(expected) if expected is not None else '—')], peer_status
for peer_status, enabled in [('disabled', False), ('game_closed', True), ('starting', True),
                             ('helper_error', True), ('unexpected', True), ('active', False)]:
    stale = tracker_overlay.tracker_overlay_data.build_snapshot(language='eng', peers={
        'status': peer_status, 'enabled': enabled, 'peers': [{'name': 'Old'}]})
    assert tracker_overlay._player_count(stale) is None, (peer_status, enabled)
hidden = {'show_status': False, 'show_mode': False, 'show_peers': False, 'show_event': False}
assert tracker_overlay._format(snapshot, message, hidden) == []
assert tracker_overlay._format(snapshot, message, dict(hidden, show_status=True)) == []
for key, expected in [('show_mode', snapshot['mode_text']),
                      ('show_peers', 'Peer_00 · 0 ms'), ('show_event', 'detected event')]:
    only = dict(hidden, **{key: True})
    lines = tracker_overlay._format(snapshot, message, only)
    assert any(expected in line for line in lines), key
for language in ('fra', *tracker_overlay.tracker_overlay_data._packs()):
    localized = tracker_overlay.tracker_overlay_data.build_snapshot(language=language, running=True,
        ready=True, game_running=True, game_detected=True, fight=True)
    lines = tracker_overlay._format(localized, '', {'show_status': True})
    assert localized['status_text'] not in lines, language
    assert localized['mode_text'] in lines[0], language
# A small monitor still retains the most recent event at the bottom and makes
# omitted lines explicit rather than silently losing the event.
small_display = tracker_overlay.tracker_overlay_window._fit_lines(tuple(formatted), (0, 0, 800, 180))
assert small_display[-2:] == tuple(formatted[-2:])
assert any(line.startswith('… (+') for line in small_display)
with patch.dict(functions.array_stats, {'text': 'pending-event'}):
    tracker_overlay._read_content(fake_tracking)
    assert functions.array_stats['text'] == 'pending-event'
tracker_overlay_event.publish_html('Envahisseur arrivé')
with patch.object(tracker_overlay.overlay_settings, 'enabled', side_effect=[False, True, True, False]), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=dict(tracker_overlay.overlay_settings.DEFAULT_OPTIONS, visibility_mode='capture')), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(fake_tracking)
    except StopIteration:
        pass
assert len(overlay_windows) == 1 and overlay_windows[0].started and overlay_windows[0].stopped
assert overlay_states[0] == ('disabled', ()) and overlay_states[-1] == ('disabled', ())
assert overlay_states[1][0] == 'running' and any('32 ms' in line for line in overlay_states[1][1])
assert any('Envahisseur arrivé' in line for line in overlay_states[1][1])
assert all('A' != line for line in overlay_states[1][1])
overlay_states.clear()
with patch.object(tracker_overlay.overlay_settings, 'enabled', side_effect=[True, True, True, False]), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=dict(hidden)), \
     patch.object(fake_tracking.peer_tracking, 'passive_snapshot', side_effect=AssertionError('unexpected Steam read')), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(fake_tracking)
    except StopIteration:
        pass
assert overlay_states[0] == ('running', ())
overlay_states.clear()
class UnavailableOverlay(OverlayTestWindow):
    error = 'capture_exclusion_unavailable'
with patch.object(tracker_overlay.overlay_settings, 'enabled', side_effect=[True, True, False, False]), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', UnavailableOverlay), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(fake_tracking)
    except StopIteration:
        pass
assert overlay_states[0] == ('capture_exclusion_unavailable', ())
assert overlay_states[-1] == ('disabled', ())
overlay_states.clear()
counted_peer = '76561198000000000'
count_options = dict(tracker_overlay.overlay_settings.DEFAULT_OPTIONS)
count_tracking = types.SimpleNamespace(**vars(fake_tracking))
count_tracking.peer_tracking = types.SimpleNamespace(
    passive_snapshot=lambda: {'status': 'active', 'enabled': True,
                              'peers': [{'id': counted_peer, 'name': 'Peer', 'ping': 42}]})
count_options['show_avatars'] = False
count_options['show_rank'] = False  # An obsolete saved rank value does not hide counts.
count_options['show_player_stats'] = True  # Preserve the legacy option name.
count_options['show_tracker_user'] = False  # Unrelated count tests make no member lookup.
with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=count_options), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(peer_rankings, 'locally_permitted', side_effect=AssertionError('ranking permission consulted')), \
     patch.object(peer_rankings, 'snapshot', side_effect=AssertionError('ranking requested')), \
     patch.object(tracker_overlay.steam_encounter_counts, 'snapshot', return_value={counted_peer: 9}) as lookup, \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(count_tracking)
    except StopIteration:
        pass
    assert lookup.call_args.args == ([counted_peer],)
    assert lookup.call_args.kwargs['enabled'] is True
    assert 'rank' not in tracker_overlay._view['cards'][0]
    assert tracker_overlay._view['cards'][0]['encounters'] == 9
    assert 'wins' not in tracker_overlay._view['cards'][0]
tracker_overlay._set_state((), 'disabled')
overlay_states.clear()
with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=dict(count_options, show_rank=True, show_player_stats=False)), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(peer_rankings, 'locally_permitted', side_effect=AssertionError('ranking permission consulted')), \
     patch.object(peer_rankings, 'snapshot', side_effect=AssertionError('ranking requested')), \
     patch.object(tracker_overlay.steam_encounter_counts, 'snapshot', return_value={}) as lookup, \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(count_tracking)
    except StopIteration:
        pass
    assert lookup.call_args.kwargs['enabled'] is False
    assert 'rank' not in tracker_overlay._view['cards'][0]
    assert 'wins' not in tracker_overlay._view['cards'][0]
tracker_overlay._set_state((), 'disabled')
overlay_states.clear()
count_options['visibility_mode'] = 'always'
with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=count_options), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(count_tracking, 'get_foreground_window', return_value=456), \
     patch.object(peer_rankings, 'locally_permitted', side_effect=AssertionError('ranking permission consulted')), \
     patch.object(peer_rankings, 'snapshot', side_effect=AssertionError('ranking requested')), \
     patch.object(tracker_overlay.steam_encounter_counts, 'snapshot', return_value={counted_peer: 0}) as lookup, \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(count_tracking)
    except StopIteration:
        pass
    assert lookup.call_args.kwargs['enabled'] is True
    assert tracker_overlay._view['cards'][0]['encounters'] == 0
tracker_overlay._set_state((), 'disabled')
overlay_states.clear()
with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=dict(count_options, show_tracker_user=True)), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', side_effect=make_overlay), \
     patch.object(peer_rankings, 'tracker_members', return_value={counted_peer: True}) as members, \
     patch.object(tracker_overlay.steam_encounter_counts, 'snapshot', return_value={counted_peer: 0}), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OverlayTestWait()):
    try:
        tracker_overlay._worker(count_tracking)
    except StopIteration:
        pass
    assert tracker_overlay._view['cards'][0]['tracker_member'] is True
    members.assert_called_with([counted_peer], enabled=True)
tracker_overlay._set_state((), 'disabled')
overlay_window_fixtures.close()
with tempfile.TemporaryDirectory() as overlay_temp, \
     patch.object(functions.peer_tracking, 'database_setting', str(Path(overlay_temp) / 'settings.db')), \
     patch.object(functions.peer_tracking, '_snapshot', {'status': 'active', 'peers': [{'name': 'B', 'ping': 32}]}), \
     patch.object(functions.peer_tracking.threading, 'Thread', side_effect=AssertionError('Steam supervisor started')):
    assert functions.peer_tracking.passive_snapshot()['peers'][0]['name'] == 'B'
    with closing(sqlite3.connect(functions.peer_tracking.database_setting)) as db, db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='steam_peers_setting'").fetchone() is None
        db.execute('CREATE TABLE steam_peers_setting (id INTEGER PRIMARY KEY, enabled INTEGER)')
        db.execute('INSERT INTO steam_peers_setting VALUES (1,0)')
    passive = functions.peer_tracking.passive_snapshot()
    assert passive['enabled'] is False and passive['status'] == 'disabled' and passive['peers'] == []

response = client.get('/', headers={'Accept-Language':'fr-FR,fr;q=0.9'})
assert response.status_code == 200

# App cards use observed roles and the shared local count, independently of
# overlay visibility. Neither card path may consult the remote ranking service.
peer_a = {'id': '76561198000000001', 'name': 'TestHunter', 'ping': 42,
          'average_ping': 48, 'quality': None, 'country_code': 'FR'}
peer_b = {'id': '76561198000000002', 'name': 'Other', 'ping': 88}
peer_snapshot = {'status': 'active', 'enabled': True, 'ping_mode': 'active', 'peers': [peer_a, peer_b]}

# The two card surfaces consume the real membership union without waiting for
# network work. An unknown stays unbadged until an exact public match arrives.
member_options = dict(tracker_overlay.overlay_settings.DEFAULT_OPTIONS,
                      show_avatars=False, show_player_stats=False, show_tracker_user=True)
with patch.object(peer_rankings, 'locally_permitted', return_value=True), \
     patch.object(peer_rankings._MEMBER_CACHE, 'snapshot', return_value={}), \
     patch.object(peer_rankings, '_public_tracker_members', return_value={}) as public_members, \
     patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(peer_snapshot)), \
     patch.object(fake_tracking.peer_tracking, 'passive_snapshot', side_effect=lambda: dict(peer_snapshot)), \
     patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=member_options), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
     patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
    for confirmed in (False, True):
        public_members.return_value = {peer_a['id']: True, '76561198000000003': True} if confirmed else {}
        try:
            tracker_overlay._worker(fake_tracking)
        except StopIteration:
            pass
        overlay_cards = tracker_overlay._view['cards']
        app_cards = client.get('/steam-peers').get_json()['peers']
        assert bool(overlay_cards[0].get('tracker_member')) is confirmed
        assert bool(app_cards[0].get('tracker_member')) is confirmed
        assert 'tracker_member' not in overlay_cards[1] and 'tracker_member' not in app_cards[1]
        assert 'tracker_member' not in peer_a and 'tracker_member' not in peer_b

roles_for_app = type(functions.overlay_peer_roles)()
roles_for_app.update_peers('active', peer_snapshot['peers'])
roles_for_app.observe({'name': 'TestHunter', 'role': 'hunter', 'event': 'joined'})
with patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(peer_snapshot)), \
     patch.object(functions, 'overlay_peer_roles', roles_for_app), \
     patch.object(functions, 'run_monitor', True), patch.object(functions, 'monitor_ready', True), \
     patch.object(functions, 'monitor_error', False), patch.object(functions, 'mode_detected', True), \
     patch.object(functions, 'mode_select', 'Defense'), patch.object(functions, 'fight', False), \
     patch.object(tracker_overlay, '_status', 'running'), \
     patch.object(functions.overlay_settings, 'options', return_value={'show_player_stats': True, 'show_tracker_user': False}), \
     patch.object(peer_rankings, 'locally_permitted', side_effect=AssertionError('ranking permission consulted')), \
     patch.object(peer_rankings, 'snapshot', side_effect=AssertionError('ranking requested')), \
     patch.object(functions.steam_encounter_counts, 'snapshot', return_value={peer_a['id']: 0, peer_b['id']: None}) as lookup:
    result = client.get('/steam-peers').get_json()
    assert result['mode_id'] == 'Defense' and len(result['peers']) == 2
    first, second = result['peers']
    assert (first['name'], first['ping'], first['country_code'], first['role']) == ('TestHunter', 42, 'FR', 'hunter')
    assert 'rank' not in first
    assert first['encounters'] == 0 and 'wins' not in first
    assert 'history_unverified' not in first and 'avatar' not in first
    assert second['role'] is None and 'rank' not in second and 'wins' not in second
    assert second['encounters'] is None
    assert 'role' not in peer_a and 'rank' not in peer_a
    lookup.assert_called_with([peer_a['id'], peer_b['id']], enabled=True)
    with patch.object(functions.overlay_settings, 'options', return_value={'show_player_stats': False, 'show_tracker_user': False}), \
         patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}) as hidden_lookup:
        hidden = client.get('/steam-peers').get_json()['peers'][0]
        assert hidden['role'] == 'hunter' and hidden['encounters'] is None
        hidden_lookup.assert_called_once_with([peer_a['id'], peer_b['id']], enabled=False)
    with patch.object(functions, 'mode_select', 'Invasion'):
        changed = client.get('/steam-peers').get_json()
        assert changed['mode_id'] == 'Invasion' and 'rank' not in changed['peers'][0]
    with patch.object(functions, 'run_monitor', False):
        stopped = client.get('/steam-peers').get_json()
        assert stopped['mode_id'] == '' and all(peer['role'] is None for peer in stopped['peers'])
        assert all('rank' not in peer for peer in stopped['peers'])
    with patch.object(tracker_overlay, '_status', 'disabled'):
        no_overlay = client.get('/steam-peers').get_json()['peers'][0]
        assert no_overlay['role'] == 'hunter' and no_overlay['encounters'] == 0
    with patch.object(functions, 'mode_select', 'Arena'), patch.object(functions, 'fight', True), \
         patch.object(functions.steam_history, 'active_arena_participant_id', return_value=peer_a['id']):
        # A single matching peer can be the probable duelist; multiple peers cannot.
        multiple = client.get('/steam-peers').get_json()
        assert multiple['mode_id'] == 'Arena' and all(peer['role'] is None for peer in multiple['peers'])
        with patch.object(functions.peer_tracking, 'snapshot', return_value=dict(peer_snapshot, peers=[peer_a])):
            single = client.get('/steam-peers').get_json()
            assert single['peers'][0]['role'] == 'duelist'

# A badge is only attached to a positively matched SteamID, even when no mode
# has been detected. The source snapshot is not modified.
with patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(peer_snapshot)), \
     patch.object(functions.overlay_settings, 'options', return_value={'show_player_stats': False, 'show_tracker_user': True}), \
     patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}), \
     patch.object(peer_rankings, 'tracker_members', return_value={peer_a['id']: True}) as lookup, \
     patch.object(functions, 'mode_detected', False):
    result = client.get('/steam-peers').get_json()
    assert result['mode_id'] == ''
    assert result['peers'][0]['tracker_member'] is True
    assert 'tracker_member' not in result['peers'][1]
    assert 'tracker_member' not in peer_a
    lookup.assert_called_once_with([peer_a['id'], peer_b['id']], enabled=True)

with patch.object(functions.peer_tracking, 'enabled', return_value=True), \
     patch.object(functions.peer_tracking, 'avatar_png', return_value=b'fake-png') as avatar_reader:
    response_avatar = client.get('/steam-peer-avatar/76561198000000001')
    assert response_avatar.status_code == 200 and response_avatar.mimetype == 'image/png'
    assert response_avatar.headers['Cache-Control'] == 'no-store'
    assert client.get('/steam-peer-avatar/not-an-id').status_code == 404
    avatar_reader.assert_called_once_with('76561198000000001')
    assert module.app.test_client().get('/steam-peer-avatar/76561198000000001').status_code == 403
with patch.object(functions.peer_tracking, 'enabled', return_value=False), \
     patch.object(functions.peer_tracking, 'avatar_png') as avatar_reader:
    assert client.get('/steam-peer-avatar/76561198000000001').status_code == 404
    avatar_reader.assert_not_called()
tracker_overlay_event.clear()
with patch.dict(functions.array_stats, {'text': ''}), \
     patch.object(functions, 'record_detection', return_value=1), \
     patch.object(functions, 'localize_counter', side_effect=lambda text, language: text):
    functions.emit_tracking_event('<!--search-start-->Envahisseur arrivé : &lt;Joueur&gt;')
    assert tracker_overlay_event.latest() == 'Envahisseur arrivé : <Joueur>'
    assert '<!--search-start-->' in functions.array_stats['text']
    functions.emit_tracking_event('message technique', show_in_overlay=False)
    assert tracker_overlay_event.latest() == 'Envahisseur arrivé : <Joueur>'
    assert 'message technique' in functions.array_stats['text']
    functions.emit_tracking_event('Victoire<br> Time: 12 s', opponent='A & B', opponent_source='game', outcome='victory')
    assert 'A & B' in tracker_overlay_event.latest()
    assert tracker_overlay_event.snapshot().get('opponent') == 'A & B'
    assert 'Temps: 12 s' in tracker_overlay_event.latest(), repr(tracker_overlay_event.latest())
tracker_overlay_event.clear()
with patch.dict(functions.array_stats, {'text': ''}), \
     patch.object(functions, 'langue_select', 'fra'), \
     patch.object(functions, 'correspondly_active', functions.correspondly_fr), \
     patch.object(functions, 'mode_detected', True), \
     patch.object(functions, 'record_detection', return_value=1) as record:
    for mode, label in (('Arena', 'Durée de votre duel'), ('Invasion', 'Durée de l’invasion'),
                        ('Defense', 'Durée de présence de l’envahisseur')):
        with patch.object(functions, 'mode_select', mode):
            functions.emit_tracking_event(functions.correspondly_fr[0] + '<br> Time: 37 s', unexpected=True)
            queued = functions.tracking_events[-1][1]
            assert queued.startswith('<!--unexpected-end--><!--duration-mode:' + mode + '-->'), queued
            assert tracker_overlay_event.snapshot()['kind'] == 'unexpected'
            assert label + ': 37 s' in tracker_overlay_event.latest(), tracker_overlay_event.latest()
            assert record.call_args.kwargs['metadata']['event_type'] == 'unexpected_end'
    with patch.object(functions, 'mode_select', 'Invasion'):
        functions.emit_tracking_event('<!--connection-correction-->Une erreur de connexion est survenue.', unexpected=True)
        assert functions.tracking_events[-1][1].startswith('<!--connection-correction--><!--unexpected-end-->')
        functions.emit_tracking_event('<!--invasion-no-result-->Retour dans votre monde…', unexpected=True)
        assert functions.tracking_events[-1][1].startswith('<!--invasion-no-result--><!--unexpected-end-->')
        functions.emit_tracking_event(functions.correspondly_fr[2])
        assert '<!--unexpected-end-->' not in functions.tracking_events[-1][1]
        assert tracker_overlay_event.snapshot()['kind'] == 'default'
# Only future results with a known outcome receive structured result metadata.
with patch.dict(functions.array_stats, {'text': ''}), \
     patch.object(functions, 'correspondly_active', functions.correspondly_fr), \
     patch.object(functions, 'record_detection', return_value=1) as record:
    for index, outcome in ((10, 'victory'), (12, 'defeat'), (20, 'draw')):
        functions.emit_tracking_event(functions.correspondly_fr[index], show_in_overlay=False)
        assert record.call_args.kwargs['metadata'] == {'outcome': outcome}
        functions.emit_tracking_event('résultat', opponent='Exemple', opponent_source='game',
                                      outcome=outcome, show_in_overlay=False)
        assert record.call_args.kwargs['metadata'] == {
            'opponent': 'Exemple', 'opponent_source': 'game', 'outcome': outcome}
    functions.emit_tracking_event('événement ordinaire', show_in_overlay=False)
    assert record.call_args.kwargs['metadata'] is None
    functions.emit_tracking_event(functions.correspondly_fr[10], unexpected=True, show_in_overlay=False)
    assert record.call_args.kwargs['metadata'] == {'event_type': 'unexpected_end'}
    functions.emit_tracking_event('résultat', outcome='victory', unexpected=True, show_in_overlay=False)
    assert record.call_args.kwargs['metadata'] == {'event_type': 'unexpected_end'}

tracker_overlay_event.clear()
assert init.get_selected_language() == 'fra'
with patch.object(functions, 'langue_select', 'eng'), \
     patch.dict(functions.array_stats, {'text': ''}), \
     patch.object(functions, 'record_detection', return_value=1):
    functions.emit_tracking_event('Invocation de l’allié…')
    assert tracker_overlay_event.latest() == tracker_overlay_event._plain_text(
        functions.localize_counter('Invocation de l’allié…', 'eng'))
    assert tracker_overlay_event.latest() != 'Invocation de l’allié…'
    for language in ('fra', *functions.ui_packs()):
        assert tracker_overlay_event.latest(language) == tracker_overlay_event._plain_text(
            functions.localize_counter('Invocation de l’allié…', language)), language
    functions.emit_tracking_event('Victoire<br> Time: 12 s', opponent='A & B', opponent_source='game', outcome='victory')
    for language in ('fra', *functions.ui_packs()):
        value = tracker_overlay_event.latest(language)
        assert 'A & B' in value
        expected = 'Temps' if language == 'fra' else functions.ui_packs()[language]['modern']['time']
        assert expected + ': 12 s' in value, (language, value)
    with patch.object(functions, 'correspondly_active', functions.ui_packs()['eng']['backend']):
        functions.emit_tracking_event(functions.ui_packs()['eng']['backend'][9])
        for language in ('fra', *functions.ui_packs()):
            backend = functions.correspondly_fr if language == 'fra' else functions.ui_packs()[language]['backend']
            assert tracker_overlay_event.latest(language) == tracker_overlay_event._plain_text(backend[9]), language
tracker_overlay_event.clear()
assert functions.game_locale in functions.game_language.LANGUAGES
original_game = functions.game_locale
assert client.post('/interface-language', data={'language':'eng'}).status_code == 200
assert functions.game_locale == original_game
assert client.post('/game-language', data={'language':'frafr'}).status_code == 200
assert init.get_selected_language() == 'eng'
assert client.get('/game-language').json['language'] == 'frafr'
assert client.get('/interface-language').json['language'] == 'eng'
assert client.post('/interface-language', data={'language':'unknown'}).status_code == 400
assert client.post('/game-language', data={'language':'nld'}).status_code == 400
assert client.get('/', headers={'Accept-Language':'de-DE'}).status_code == 200
assert init.get_selected_language() == 'eng'
assert functions.game_language.selected('eng') == 'frafr'
with patch.object(functions, 'fight', True):
    assert client.post('/game-language', data={'language':'engus'}).status_code == 409
    assert client.post('/interface-language', data={'language':'fra'}).status_code == 200
    assert functions.game_locale == 'frafr'
assert client.post('/interface-language', data={'language':'eng'}).status_code == 200
new_ui_languages = {'ukr', 'ces', 'ron', 'hun', 'ell', 'swe', 'dan', 'nor', 'fin', 'ind', 'vie', 'hin', 'ptpt'}
assert new_ui_languages.issubset({item['id'] for item in client.get('/interface-language').json['languages']})
for language in new_ui_languages:
    assert client.post('/interface-language', data={'language':language}).status_code == 200
    assert client.get('/interface-language').json['language'] == language
    assert functions.game_locale == 'frafr'
assert client.post('/interface-language', data={'language':'eng'}).status_code == 200
with patch.object(module, 'accessible_data_directories', return_value=[Path('first'), Path('second')]), \
     patch.object(module.os, 'startfile') as open_folder:
    module.open_data_folder(None, None)
    assert [call.args[0] for call in open_folder.call_args_list] == [Path('first'), Path('second')]
assert b'data-store-build="false"' in response.data
assert ('data-i18n-title="environment_tracker">' + APP_VERSION + '</h5>').encode() in response.data
assert client.get('/', headers={'Host':'127.0.0.1:5000', 'Origin':'http://127.0.0.1:5000', 'Sec-Fetch-Site':'same-origin'}).status_code == 200
assert client.get('/exit', headers={'Origin':'https://example.com', 'Sec-Fetch-Site':'cross-site'}).status_code == 403
assert client.get('/start', headers={'Referer':'http://localhost:1234/'}).status_code == 403
assert client.get('/', headers={'Host':'attacker.example:5000'}).status_code == 403
assert client.get('/', headers={'Host':'elden-tracker.localhost', 'Sec-Fetch-Site':'none'}).status_code == 200
with patch.object(module, 'interface_url', 'http://elden-tracker.localhost/'):
    redirected = client.get('/', headers={'Host':'localhost:5000'})
    assert redirected.status_code == 302 and redirected.headers['Location'] == 'http://elden-tracker.localhost/'
assert client.post('/interface-mode', headers={'Host':'elden-tracker.localhost', 'Origin':'https://attacker.example', 'Sec-Fetch-Site':'cross-site'}, data={'mode':'window'}).status_code == 403
assert client.get('/preference-migration', headers={'Host':'localhost:5000'}).status_code == 403
frame = client.get('/preference-migration', headers={'Host':'localhost:5000', 'Sec-Fetch-Dest':'iframe'})
assert frame.status_code == 200 and 'frame-ancestors http://elden-tracker.localhost' in frame.headers['Content-Security-Policy']
assert client.get('/interface-mode').get_json()['mode'] == 'browser'
assert client.post('/interface-mode', data={'mode':'unknown'}).status_code == 400
with patch.object(module.interface_mode, 'open_interface') as launch, patch.object(module.icon, 'update_menu'):
    assert client.post('/interface-mode', data={'mode':'window'}).get_json()['mode'] == 'window'
    launch.assert_called_once_with(module.interface_url, 'window')
    assert client.get('/interface-mode').get_json()['mode'] == 'window'
    launch.side_effect = RuntimeError('unavailable')
    assert client.post('/interface-mode', data={'mode':'browser'}).status_code == 503
    assert module.interface_mode.get_mode() == 'window'
    module.interface_mode.set_mode('browser')
with patch.object(module.interface_mode, 'browser_executable', return_value='C:/test/chrome.exe'), \
     patch.object(module.interface_mode, '_app_windows', return_value=set()), \
     patch.object(module.interface_mode.threading, 'Thread') as worker, \
     patch.object(module.interface_mode.subprocess, 'Popen') as process:
    module.interface_mode.open_interface('http://elden-tracker.localhost/', 'window')
    assert process.call_args.args[0] == ['C:/test/chrome.exe', '--start-maximized', '--app=http://elden-tracker.localhost/']
    worker.return_value.start.assert_called_once()
with patch.object(module.interface_mode, 'browser_executable', return_value=None):
    try:
        module.interface_mode.open_interface('http://elden-tracker.localhost/', 'window')
        raise AssertionError('A missing browser must be reported')
    except RuntimeError:
        pass
anonymous = module.app.test_client(use_cookies=False)
assert anonymous.get('/modeStats').status_code == 403
assert anonymous.post('/history-purge').status_code == 403
assert anonymous.post('/initialization-notice').status_code == 403
assert anonymous.post('/initialization-error-log').status_code == 403
assert anonymous.post('/error-log/open').status_code == 403
assert anonymous.post('/tracker-presence/active').status_code == 403
with patch('application.tracker_presence.notify_browser') as pulse:
    assert client.post('/tracker-presence/active').status_code == 204
    pulse.assert_called_once()
with patch('application.error_log.open_log', return_value=True) as opened:
    assert client.post('/error-log/open').get_json()['opened'] is True
    opened.assert_called_once()
with patch('application.error_log.open_log', return_value=False):
    assert client.post('/error-log/open').status_code == 404
with patch.object(module.first_run, 'claim', return_value={'state':'ready', 'log_available':False}):
    assert client.post('/initialization-notice').get_json()['notice']['state'] == 'ready'
with patch.object(module.first_run, 'open_log', return_value=True) as opened:
    assert client.post('/initialization-error-log').get_json()['opened'] is True
    opened.assert_called_once()
if module.first_run.read_status().get('state') == 'pending':
    with closing(module.usage_metrics._connect()):
        pass
    module.first_run.finish()
    assert client.post('/initialization-notice').get_json()['notice'] == {'state':'ready', 'log_available':False}
    assert client.post('/initialization-notice').get_json()['notice'] is None
assert anonymous.get('/monitor-status').status_code == 200
cookie_response = anonymous.get('/')
assert 'HttpOnly' in cookie_response.headers['Set-Cookie'] and 'SameSite=Strict' in cookie_response.headers['Set-Cookie']
for path in ('/start', '/stop', '/stop-for-consent', '/exit', '/interval', '/capture', '/nextCaptures'):
    assert client.head(path).status_code == 405
for path in ('/start', '/stop', '/stop-for-consent', '/exit'):
    assert client.get(path).status_code == 405
assert client.get('/monitor-status').get_json()['running'] is False
with patch.object(functions, 'fight', True):
    protected_stop = client.post('/stop-for-consent')
    assert protected_stop.status_code == 409 and protected_stop.get_json()['error'] == 'active_combat'
    assert functions.fight is True
with tempfile.TemporaryDirectory() as tmp_preview, patch.object(functions, 'base_dir', tmp_preview):
    preview = Path(tmp_preview) / 'template_notif.jpg'
    preview.write_bytes(b'incomplete')
    broken = client.get('/init').get_json()
    assert broken['request'] == 'success' and broken['notif'] == '' and 'size_notification' not in broken
    assert preview.read_bytes() == b'incomplete'
    Image.new('RGB', (32, 16), 'white').save(preview)
    healthy = client.get('/init').get_json()
    assert healthy['notif'] and healthy['size_notification'] == [0, 0, 32, 16, 16, 32]
assert client.get('/monitor-status').get_json()['instance'] == module.app.config['TRACKER_INSTANCE_ID']
security_response = client.get('/monitor-status')
assert security_response.headers['Cache-Control'] == 'no-store'
assert security_response.headers['X-Frame-Options'] == 'DENY'
assert security_response.headers['X-Content-Type-Options'] == 'nosniff'
assert client.post('/profile-legend', data=b'x' * (2 * 1024 * 1024 + 1), content_type='application/json').status_code == 413
for store_build in (False, True):
    with patch.object(functions, 'STORE_BUILD', store_build):
        response = client.get('/init')
        assert response.status_code == 200
        assert response.get_json()['development_build'] is (not store_build)
state = client.get('/interval').get_json()
assert state['fight'] is False and state['monitor_running'] is False

# A failed character recovery must stop tracking before acquiring its lock or
# changing session state, even when automatic game detection calls start itself.
from application import character_recovery
with patch.object(character_recovery, 'startup_error', return_value='character_recovery_error'):
    response = client.post('/start')
    assert response.status_code == 409 and response.get_json()['error'] == 'character_recovery_error'
    assert functions.run_monitor is False and not functions.monitor_lock.locked()
    with module.app.app_context():
        response, status = functions.start()
        assert status == 409 and response.get_json()['error'] == 'character_recovery_error'

# Starting has to wait for a confirmed capture, and stopping hides it again.
with patch.object(functions.peer_tracking, 'request_auto_ping'), \
     patch.object(functions.peer_tracking, 'cancel_auto_ping'), \
     patch.object(functions.threading, 'Thread') as monitor_thread, \
     patch('application.tracker_presence.notify_tracking'):
    functions.capture_available = True
    assert client.post('/start').get_json()['request'] == 'success'
    assert functions.capture_available is False
    monitor_thread.return_value.start.assert_called_once()
    functions.capture_available = True
    assert client.post('/stop').get_json()['request'] == 'success'
    assert functions.capture_available is False
    functions.monitor_lock.release()  # The mocked monitor does not run its finally block.

with patch.object(functions, 'capture', 'synthetic-preview'):
    assert client.get('/interval').get_json()['capture'] == 'synthetic-preview'
    assert client.get('/interval', headers={'X-Tracker-Light':'1'}).get_json()['capture'] == ''

# Separate pages must not steal one another's live messages, and two identical
# events are distinct even when no different message appears in between.
with patch.object(functions, 'tracking_events', functions.deque(maxlen=512)), \
     patch.object(functions, 'tracking_event_sequence', 0), \
     patch.object(functions, 'array_stats', dict(functions.array_stats, text='')), \
     patch.object(functions, 'tampo_text', ''), \
     patch.object(functions, 'record_detection', return_value=1), \
     patch.object(functions.tracker_overlay_event, 'publish_html'):
    second_client = module.app.test_client()
    assert second_client.get('/').status_code == 200
    functions.emit_tracking_event('synthetic-event')
    first = client.get('/interval', headers={'X-Tracker-Events-After':'0'}).get_json()
    second = second_client.get('/interval', headers={'X-Tracker-Events-After':'0'}).get_json()
    assert first['datas']['text'] == second['datas']['text'] == 'synthetic-event'
    assert first['events_cursor'] == second['events_cursor'] == 1
    assert client.get('/interval', headers={'X-Tracker-Events-After':'1'}).get_json()['datas']['text'] == ''
    functions.emit_tracking_event('synthetic-event')
    assert client.get('/interval', headers={'X-Tracker-Events-After':'1'}).get_json()['datas']['text'] == 'synthetic-event'
    assert second_client.get('/interval', headers={'X-Tracker-Events-After':'1'}).get_json()['datas']['text'] == 'synthetic-event'
    assert client.get('/interval', headers={'X-Tracker-Events-After':'-1'}).status_code == 400
    assert client.get('/interval', headers={'X-Tracker-Events-After':'invalid'}).status_code == 400
    with patch.object(functions, 'mode_detected', True), patch.object(functions, 'mode_select', 'Arena'):
        for mode in ('Arena', 'Invasion', 'Defense'):
            functions.emit_tracking_event(functions.correspondly_active[10] + '<br> Time: 26 s', mode_override=mode)
        functions.emit_tracking_event(functions.correspondly_active[10] + '<br> Time: 26 s', mode_override='Unknown')
        mixed = client.get('/interval', headers={'X-Tracker-Events-After':'2'}).get_json()['datas']['text']
        for mode in ('Arena', 'Invasion', 'Defense'):
            assert '<!--duration-mode:' + mode + '-->' in mixed
        assert '<!--duration-mode:Unknown-->' not in mixed
        # Canonical history and legacy buffers keep the Time marker unchanged.
        assert '<!--duration-mode:' not in functions.record_detection.call_args.args[0]
        assert '<!--duration-mode:' not in functions.array_stats['text']

# Screen rollback keeps the original foreground/Steam policy. Only synthetic
# pixels are used; interrupt the first OCR attempt without touching the screen.
for foreground, blocked, expected in ((True, False, True), (False, False, False), (True, True, False)):
    detector = types.SimpleNamespace(capture_blocked=blocked, update=lambda *a, **kw: blocked)
    game_window = types.SimpleNamespace(title='ELDEN RING™', _hWnd=123)
    window_id = 123 if foreground else 456
    with ExitStack() as stack:
        for key, value in (('run_monitor', True), ('monitor_ready', False), ('game_running', None),
                           ('game_detected', True), ('steam_overlay_open', False), ('capture_available', False),
                           ('count', 0), ('cout_total', 0), ('fight', False),
                           ('width_screen', 1366), ('height_screen', 768)):
            stack.enter_context(patch.object(functions, key, value))
        for mocked in (
                patch.object(functions, 'emit_tracking_event'),
                patch.object(functions, 'update_game_display', side_effect=[None, functions._CaptureStopped()]),
                patch.object(functions.pygetwindow, 'getAllWindows', return_value=[game_window]),
                patch.object(functions, 'get_foreground_window', return_value=window_id),
                patch.object(functions, 'get_window_text', return_value='ELDEN RING™' if foreground else 'Other'),
                patch.object(functions.steam_overlay, 'OverlayDetector', return_value=detector),
                patch.object(functions.capture_backend, 'load', return_value='screen'),
                patch.object(functions, 'active_capture_display', {'x':0, 'y':0, 'width':1366, 'height':768}),
                patch.object(functions.capture_display, 'window_state', return_value={'pid':7, 'client':[0,0,1366,768]}),
                patch.object(functions.capture_display, 'foreground_game', return_value=foreground),
                patch.object(functions.capture_display, 'overlay_blocks', return_value=blocked),
                patch.object(functions.capture_display, 'game_geometry', return_value=['test-screen']),
                patch.object(functions.capture_display, 'tracker_crop', side_effect=functions._CaptureStopped()),
                patch.object(functions.steam_overlay, 'is_steam_overlay_window', return_value=False)):
            stack.enter_context(mocked)
        screenshot = stack.enter_context(patch.object(functions.capture_display, 'capture', return_value=Image.new('RGB',(1366,768),'red')))
        try:
            functions.monitor(None)
        except functions._CaptureStopped:
            pass
        else:
            raise AssertionError('Expected synthetic capture interruption')
        assert functions.capture_available is expected, (foreground, blocked)
        assert screenshot.call_count == int(expected), (foreground, blocked, screenshot.call_count)

# A blocked secure desktop must never cause a false game-closed result.
with ExitStack() as stack:
    for key, value in (('run_monitor', True), ('fight', True), ('mode_select', 'Invasion'),
                       ('game_detected', True), ('count', 0)):
        stack.enter_context(patch.object(functions, key, value))
    for mocked in (patch.object(functions, 'emit_tracking_event'), patch.object(functions, 'update_game_display'),
                   patch.object(functions.pygetwindow, 'getAllWindows', return_value=[]),
                   patch.object(functions, 'screenshot_with_retry', side_effect=functions._CaptureStopped())):
        stack.enter_context(mocked)
    score = stack.enter_context(patch.object(functions, 'apply_score'))
    try:
        functions.monitor(None)
    except functions._CaptureStopped:
        pass
    else:
        raise AssertionError('Expected blocked screen capture')
    score.assert_not_called()
    assert functions.fight is True

# Windows may restore the game while the secure-desktop probe waits.
game_window = types.SimpleNamespace(title='ELDEN RING™', _hWnd=123)
with ExitStack() as stack:
    for key, value in (('run_monitor', True), ('fight', True), ('mode_select', 'Invasion'),
                       ('game_detected', True), ('count', 0)):
        stack.enter_context(patch.object(functions, key, value))
    for mocked in (patch.object(functions, 'emit_tracking_event'),
                   patch.object(functions, 'update_game_display', side_effect=[None, functions._CaptureStopped()]),
                   patch.object(functions.pygetwindow, 'getAllWindows', side_effect=[[], [game_window]]),
                   patch.object(functions, 'screenshot_with_retry', return_value=Image.new('RGB', (1, 1))),
                   patch.object(functions, 'get_foreground_window', return_value=456),
                   patch.object(functions, 'get_window_text', return_value='Other'),
                   patch.object(functions.steam_overlay, 'OverlayDetector', return_value=types.SimpleNamespace(capture_blocked=False, update=lambda *a, **kw: False)),
                   patch.object(functions.steam_overlay, 'is_steam_overlay_window', return_value=False)):
        stack.enter_context(mocked)
    score = stack.enter_context(patch.object(functions, 'apply_score'))
    try:
        functions.monitor(None)
    except functions._CaptureStopped:
        pass
    else:
        raise AssertionError('Expected synthetic iteration interruption')
    score.assert_not_called()
    assert functions.fight is True and functions.game_running is True

# When the screen is accessible and the game remains absent, record closure.
with ExitStack() as stack:
    for key, value in (('run_monitor', True), ('fight', True), ('mode_select', 'Invasion'),
                       ('game_detected', False), ('count', 0)):
        stack.enter_context(patch.object(functions, key, value))
    for mocked in (patch.object(functions, 'emit_tracking_event'), patch.object(functions, '_seal_pvp_participant'),
                   patch.object(functions, 'update_game_display', side_effect=[None, functions._CaptureStopped()]),
                   patch.object(functions.pygetwindow, 'getAllWindows', return_value=[]),
                   patch.object(functions, 'screenshot_with_retry', return_value=Image.new('RGB', (1, 1))),
                   patch.object(functions, 'get_foreground_window', return_value=456),
                   patch.object(functions.steam_overlay, 'OverlayDetector', return_value=types.SimpleNamespace(capture_blocked=False, update=lambda *a, **kw: False))):
        stack.enter_context(mocked)
    score = stack.enter_context(patch.object(functions, 'apply_score'))
    try:
        functions.monitor(None)
    except functions._CaptureStopped:
        pass
    else:
        raise AssertionError('Expected synthetic iteration interruption')
    score.assert_called_once_with(0, 0, 0, 0, 0, 0, 0, 0, 1)
    assert functions.fight is False and functions.game_running is False

# A monitor error remains visible even when its log cannot be written.
from application import character_bootstrap
for stopped in (functions._CaptureStopped(), RuntimeError('synthetic monitor error')):
    observed = []
    def recover_stopped(tracking, ranking, database_path, settings_path, reload_profile):
        observed.append((tracking.monitor_lock.locked(), tracking.run_monitor, tracking.recent_invasion_no_result))
        return True
    def stop_with_last_event(*args):
        # The worker can finish an event after /stop has already cleared the
        # prior pointer, or fail before the normal stop handler is invoked.
        functions.recent_invasion_no_result = {'id': 'fixture-event', 'deadline': float('inf')}
        raise stopped
    with patch.object(functions, 'monitor', side_effect=stop_with_last_event), \
         patch.object(character_bootstrap, 'recover_after_monitor', side_effect=recover_stopped), \
         patch.object(functions.peer_tracking, 'cancel_auto_ping') as cancel_ping, \
         patch.object(functions, 'record_detection'), \
         patch.object(functions, 'correct_invasion_no_result') as correction, \
         patch.object(functions.tracker_notifications, 'notify'), \
         patch.object(functions, 'data_dir', return_value=Path(os.environ['APPDATA'])):
        assert functions.monitor_lock.acquire(blocking=False)
        functions.run_monitor = True
        functions.monitor_error = False
        functions._run_monitor()
        cancel_ping.assert_called_once_with()
        assert observed == [(True, False, None)]
        assert functions.recent_invasion_no_result is None
        correction.assert_not_called()
        assert not functions.monitor_lock.locked()
functions.monitor_error = False
functions.monitor_error_detail = ''

with tempfile.TemporaryDirectory(dir=os.environ['APPDATA']) as directory:
    blocked_parent = Path(directory) / 'not-a-directory'
    blocked_parent.write_text('fixture', encoding='utf-8')
    with patch.object(functions, 'monitor', side_effect=RuntimeError('<capture> failed')), \
         patch.object(functions, 'data_dir', return_value=blocked_parent / 'logs'), \
         patch.object(functions, 'record_detection'), \
         patch.object(functions.tracker_notifications, 'notify') as notify:
        assert functions.monitor_lock.acquire(blocking=False)
        functions.run_monitor = True
        functions.capture_available = True
        functions._run_monitor()
        assert functions.capture_available is False
        error_state = client.get('/interval').get_json()
        assert error_state['monitor_error'] is True
        assert error_state['monitor_error_detail'] == 'RuntimeError: <capture> failed'
        notify.assert_called_once_with('monitor_error', 'RuntimeError: <capture> failed')
    functions.monitor_error = False
    functions.monitor_error_detail = ''
assert client.get('/game-language').status_code == 200
assert client.get('/steam-log-auto').get_json()['enabled'] is True
assert client.post('/steam-log-auto', data={'enabled':'nope'}).status_code == 400
assert client.post('/steam-log-auto', data={'enabled':'false'}).get_json()['enabled'] is False
assert client.post('/steam-log-auto', data={'enabled':'true'}).get_json()['enabled'] is True
notifications = client.get('/tracking-notifications').get_json()['settings']
assert notifications == {'monitor_error':False, 'game_hidden':False, 'monitor_stop':False}
assert client.post('/tracking-notifications', data={'kind':'game_hidden','enabled':'true'}).get_json()['settings']['game_hidden'] is True
assert client.post('/tracking-notifications', data={'kind':'other','enabled':'true'}).status_code == 400
assert client.post('/tracking-notifications', data={'kind':'game_hidden','enabled':'false'}).get_json()['settings']['game_hidden'] is False
assert client.get('/retention-settings').get_json()['settings'] == {'captures':0, 'steam':0}
with patch.object(functions, 'run_monitor', True):
    assert client.post('/retention-settings', data={'kind':'captures','days':'30'}).status_code == 409
assert client.post('/retention-settings', data={'kind':'captures','days':'1'}).status_code == 400
assert client.post('/retention-settings', data={'kind':'captures','days':'30'}).get_json()['settings']['captures'] == 30
assert client.post('/retention-settings', data={'kind':'captures','days':'0'}).get_json()['settings']['captures'] == 0
display = {'name':'FAKE-DISPLAY', 'x':-100, 'y':0, 'width':100, 'height':80, 'primary':False}
with patch.object(functions, 'active_capture_display', None), \
     patch.object(functions, 'width_screen', 0), patch.object(functions, 'height_screen', 0), \
     patch.object(functions.capture_display, 'game_display', side_effect=[display, None, dict(display, x=0, width=200)]):
    functions.update_game_display()
    assert (functions.active_capture_display['x'], functions.width_screen, functions.height_screen) == (-100, 100, 80)
    functions.update_game_display()
    assert functions.active_capture_display['x'] == -100
    functions.update_game_display()
    assert (functions.active_capture_display['x'], functions.width_screen) == (0, 200)
with patch.object(functions, 'run_monitor', True), patch.object(functions, 'active_capture_display', display), \
     patch.object(functions.capture_display, 'capture', return_value='fake') as grabbed:
    assert functions.screenshot_with_retry('fake.jpg', region=(1, 2, 3, 4)) == 'fake'
    assert grabbed.call_args.kwargs['region'] == (1, 2, 3, 4)
with patch.object(functions, 'run_monitor', True), patch.object(functions, 'active_capture_display', display), \
     patch.object(functions, 'capture_available', True), \
     patch.object(functions.capture_display, 'capture', side_effect=[OSError('screen grab failed'), 'fake']), \
     patch.object(functions.time, 'sleep', side_effect=lambda _: None):
    assert functions.screenshot_with_retry('fake.jpg') == 'fake'
    assert functions.capture_available is False
assert client.get('/auto-game-start').get_json()['enabled'] is False
# An OCR host name must stay unassociated until the Steam owner is confirmed;
# never assign it to the first peer or a later survivor without that proof.
host_roles = type(functions.overlay_peer_roles)()
host_peer = {'id': '76561198000000661', 'name': 'HostSteam', 'ping': 28}
host_other = {'id': '76561198000000662', 'name': 'AnotherSteam', 'ping': 50}
host_snapshot = {'status': 'active', 'peers': [host_peer], 'enabled': True}
host_tracking = types.SimpleNamespace(**vars(fake_tracking))
host_tracking.overlay_peer_roles = host_roles
host_tracking.mode_select = 'Invasion'
host_tracking.langue_select = 'fra'
host_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: host_snapshot)
with ExitStack() as role_patches:
    role_patches.enter_context(patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(host_snapshot)))
    role_patches.enter_context(patch.object(functions, 'overlay_peer_roles', host_roles))
    role_patches.enter_context(patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()))
    role_patches.enter_context(patch.object(functions, 'overlay_invasion_tracker', player_sightings.SightingTracker()))
    role_patches.enter_context(patch.object(functions, 'run_monitor', True))
    role_patches.enter_context(patch.object(functions, 'monitor_ready', True))
    role_patches.enter_context(patch.object(functions, 'monitor_error', False))
    role_patches.enter_context(patch.object(functions, 'fight', False))
    role_patches.enter_context(patch.object(functions, 'mode_select', 'Arena'))
    role_patches.enter_context(patch.object(functions, 'mode_detected', False))
    role_patches.enter_context(patch.object(functions, 'opponent_name', ''))
    role_patches.enter_context(patch.object(functions, 'invasion_phase', None))
    role_patches.enter_context(patch.object(functions, 'game_locale', 'frafr'))
    role_patches.enter_context(patch.object(functions.steam_history, 'observe', return_value=False))
    role_patches.enter_context(patch.object(functions.steam_history, 'persist_avatars'))
    role_patches.enter_context(patch.object(functions, '_begin_pvp_encounter'))
    role_patches.enter_context(patch.object(functions, 'apply_score'))
    role_patches.enter_context(patch.object(functions.cv2, 'imread', return_value=np.zeros((30, 30, 3), dtype=np.uint8)))
    role_patches.enter_context(patch.object(functions.cv2, 'imwrite', return_value=True))
    role_patches.enter_context(patch.object(functions, 'record_sighting', return_value=False))
    role_patches.enter_context(patch.object(functions, 'emit_tracking_event'))
    role_patches.enter_context(patch.object(functions.sound_notifications, 'notify'))
    role_patches.enter_context(patch.object(functions.overlay_settings, 'options', return_value=opts))
    role_patches.enter_context(patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}))
    role_patches.enter_context(patch.object(peer_rankings, 'tracker_members', return_value={}))
    host_notice = "Invasion d'un autre monde. Terrassez HoteJeu, Hôte des Doigts."
    functions._observe_steam_peers('active', host_snapshot['peers'])
    functions.process_game_text(host_notice, 'unused-test-image', None, notification_text=host_notice)
    host_result = client.get('/steam-peers').get_json()
    assert host_result['world_host'] == {'name': 'HoteJeu', 'peer_id': host_peer['id']}, host_result
    assert host_result['peers'][0]['name'] == 'HostSteam'
    assert host_result['peers'][0]['role'] == 'host'
    assert 'game_name' not in host_result['peers'][0], host_result
    # Once the same snapshot proves the owner, the name appears on that card.
    assert not host_result['peers'][0].get('lobby_host')
    owner_peer = dict(host_peer, lobby_owner=True)
    owner_time = functions.time.time()
    host_snapshot.update(peers=[owner_peer], lobby_owner_observed=True,
                         lobby_owner_seen_at=owner_time, lobby_owner_revision=17)
    owner_observation = {'observed': True, 'is_local': False, 'seen_at': owner_time,
                         'revision': 17}
    with patch.object(functions.steam_history, 'active_session_host_id', return_value=host_peer['id']), \
         patch.object(functions.steam_history, 'active_session_host_id_for_snapshot', return_value=host_peer['id']):
        functions._observe_steam_peers('active', host_snapshot['peers'], owner_observation)
        confirmed_host = client.get('/steam-peers').get_json()
        assert confirmed_host['peers'][0]['game_name'] == 'HoteJeu', confirmed_host
        assert confirmed_host['peers'][0].get('lobby_host') is True, confirmed_host
    host_snapshot.pop('lobby_owner_seen_at')
    host_snapshot.pop('lobby_owner_observed')
    host_snapshot.pop('lobby_owner_revision')
    host_snapshot['peers'] = [host_peer]
    # The OCR host name remains useful even when Steam detection is paused.
    host_snapshot.update(status='waiting_log', peers=[])
    assert client.get('/steam-peers').get_json()['world_host'] == {'name': 'HoteJeu', 'peer_id': None}
    host_snapshot.update(status='active', peers=[host_peer])

    # Only current-session Steam evidence may challenge an OCR host. The web
    # endpoint and window must suppress both conflicting host identities.
    host_snapshot.update(peers=[host_peer, dict(host_other, lobby_owner=True)],
                         lobby_owner_observed=True, lobby_owner_seen_at=functions.time_start - 1)
    old_host = client.get('/steam-peers').get_json()
    assert old_host['world_host']['peer_id'] == host_peer['id'], old_host
    assert not any(peer.get('lobby_host') for peer in old_host['peers']), old_host
    host_snapshot['lobby_owner_seen_at'] = functions.time_start + 1
    conflicted = client.get('/steam-peers').get_json()
    assert conflicted['world_host']['peer_id'] is None, conflicted
    assert not any(peer.get('role') == 'host' for peer in conflicted['peers']), conflicted
    assert not any(peer.get('lobby_host') for peer in conflicted['peers']), conflicted
    host_tracking.time_start = functions.time_start
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(host_tracking)
        except StopIteration:
            pass
    assert not any(card.get('role') == 'host' for card in tracker_overlay._view['cards'])
    assert not any(card.get('lobby_host') for card in tracker_overlay._view['cards'])
    host_snapshot.pop('lobby_owner_seen_at')
    host_snapshot.pop('lobby_owner_observed')
    host_snapshot['peers'] = [host_peer]
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(host_tracking)
        except StopIteration:
            pass
    host_card = tracker_overlay._view['cards'][0]
    assert host_card['name'] == 'HostSteam' and host_card['role'] == 'host'
    assert host_card['game_name'] == 'HoteJeu'
    assert not host_card.get('lobby_host')
    # Ending the session clears an established host. A later invasion may
    # establish its own role from a fresh notification and live snapshot.
    with patch.object(functions.steam_history, 'cancel_pvp_encounter'):
        functions._cancel_pvp_encounter()
    cleared_host = host_roles.annotate([host_peer])[0]
    assert cleared_host.get('role') is None and not cleared_host.get('game_name')
    functions.fight = False
    functions.mode_select = 'Arena'
    functions.mode_detected = False
    functions.opponent_name = ''
    functions.invasion_phase = None
    functions.process_game_text(host_notice, 'unused-test-image', None, notification_text=host_notice)
    assert client.get('/steam-peers').get_json()['world_host']['peer_id'] == host_peer['id']
    # Subsequent peers do not change a known host; disconnect clears it and
    # must not promote the sole remaining player into the host role.
    host_snapshot['peers'] = [host_peer, host_other]
    functions._observe_steam_peers('active', host_snapshot['peers'])
    assert client.get('/steam-peers').get_json()['world_host']['peer_id'] == host_peer['id']
    host_snapshot['peers'] = [host_other]
    functions._observe_steam_peers('active', host_snapshot['peers'])
    assert client.get('/steam-peers').get_json()['world_host']['peer_id'] is None

    # Starting with two Steam players cannot identify a host, including after
    # one leaves. An unrelated first item is not proof of being the host.
    functions.fight = False
    functions.mode_select = 'Arena'
    functions.mode_detected = False
    functions.opponent_name = ''
    functions.invasion_phase = None
    host_roles.clear()
    host_snapshot['peers'] = [host_peer, host_other]
    functions._observe_steam_peers('active', host_snapshot['peers'])
    functions.process_game_text(host_notice, 'unused-test-image', None, notification_text=host_notice)
    assert client.get('/steam-peers').get_json()['world_host']['peer_id'] is None
    host_snapshot['peers'] = [host_other]
    functions._observe_steam_peers('active', host_snapshot['peers'])
    assert client.get('/steam-peers').get_json()['world_host']['peer_id'] is None
    with patch.object(functions, 'mode_select', 'Defense'):
        assert client.get('/steam-peers').get_json()['world_host'] is None
    with patch.object(functions, 'fight', False):
        assert client.get('/steam-peers').get_json()['world_host'] is None

# Arena keeps the duelist role while adding a separate Steam lobby-owner
# badge. Exercise the real endpoint and overlay worker on the same isolated
# snapshots, including pre-combat matchmaking, local owner and fight end.
arena_started = functions.time.time()
arena_roles = type(functions.overlay_peer_roles)()
arena_peer = {'id': '76561198000000663', 'name': 'ArenaPeer', 'lobby_owner': True}
arena_roles.update_peers('active', [arena_peer])
arena_snapshot = {'status': 'active', 'enabled': True, 'peers': [arena_peer],
                  'lobby_owner_observed': True, 'lobby_owner_seen_at': arena_started - 2}
arena_tracking = types.SimpleNamespace(**vars(fake_tracking))
arena_tracking.overlay_peer_roles = arena_roles
arena_tracking.mode_select = 'Arena'
arena_tracking.mode_detected = True
arena_tracking.fight = True
arena_tracking.time_start = arena_started
arena_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: arena_snapshot)
arena_tracking.steam_history = types.SimpleNamespace(active_arena_participant_id=lambda: arena_peer['id'],
                                                     active_session_host_id=lambda mode: arena_peer['id'])

def arena_overlay_cards():
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(arena_tracking)
        except StopIteration:
            pass
    return tracker_overlay._view['cards']

with patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(arena_snapshot)), \
     patch.object(functions, 'overlay_peer_roles', arena_roles), \
     patch.object(functions, 'run_monitor', True), patch.object(functions, 'monitor_ready', True), \
     patch.object(functions, 'monitor_error', False), patch.object(functions, 'fight', True), \
     patch.object(functions, 'mode_select', 'Arena'), patch.object(functions, 'mode_detected', True), \
     patch.object(functions, 'time_start', arena_started), \
     patch.object(functions.steam_history, 'active_arena_participant_id', return_value=arena_peer['id']), \
     patch.object(functions.steam_history, 'active_session_host_id', return_value=arena_peer['id']), \
     patch.object(functions.overlay_settings, 'options', return_value=opts), \
     patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}), \
     patch.object(peer_rankings, 'tracker_members', return_value={}):
    web_card = client.get('/steam-peers').get_json()['peers'][0]
    overlay_card = arena_overlay_cards()[0]
    assert web_card['role'] == overlay_card['role'] == 'duelist'
    assert web_card['lobby_host'] is overlay_card['lobby_host'] is True

    # A cached pre-fight owner that is not tied to this fight cannot be
    # advertised as a badge on either surface.
    arena_tracking.steam_history.active_session_host_id = lambda mode: ''
    with patch.object(functions.steam_history, 'active_session_host_id', return_value=''):
        assert not client.get('/steam-peers').get_json()['peers'][0].get('lobby_host')
        assert not arena_overlay_cards()[0].get('lobby_host')
    arena_tracking.steam_history.active_session_host_id = lambda mode: arena_peer['id']

    # An owner outside the displayed peers, including the local account,
    # cannot be attached to the opponent's card.
    arena_snapshot['peers'] = [dict(arena_peer, lobby_owner=False)]
    assert not client.get('/steam-peers').get_json()['peers'][0].get('lobby_host')
    assert not arena_overlay_cards()[0].get('lobby_host')
    arena_snapshot['peers'] = [dict(arena_peer, lobby_host=True)]
    arena_snapshot['lobby_owner_observed'] = False
    assert not client.get('/steam-peers').get_json()['peers'][0].get('lobby_host')
    assert not arena_overlay_cards()[0].get('lobby_host')
    arena_snapshot['peers'] = [arena_peer]
    arena_snapshot['lobby_owner_observed'] = True
    arena_roles.remember_arena_duelist_verified(lambda: arena_peer['id'])
    functions.fight = arena_tracking.fight = False
    web_card = client.get('/steam-peers').get_json()['peers'][0]
    overlay_card = arena_overlay_cards()[0]
    assert web_card['role'] == overlay_card['role'] == 'duelist'
    assert not web_card.get('lobby_host') and not overlay_card.get('lobby_host')

assert client.post('/auto-game-start', data={'enabled':'true'}).get_json()['enabled'] is True
assert client.post('/auto-game-start', data={'enabled':'invalid'}).status_code == 400
assert client.post('/auto-game-start', data={'enabled':'false'}).get_json()['enabled'] is False
from application import tracker_overlay
with patch.object(tracker_overlay, 'status', return_value='capture_exclusion_unavailable'):
    overlay = client.get('/overlay-settings').get_json()
    original_overlay_enabled = overlay['enabled']
    assert overlay['status'] == 'capture_exclusion_unavailable'
    assert client.post('/overlay-settings', data={'enabled':'true'}).get_json()['enabled'] is True
    assert client.post('/overlay-settings', data={'enabled':'invalid'}).status_code == 400
    assert client.get('/overlay-settings').get_json()['enabled'] is True
    assert client.post('/overlay-settings', data={'enabled':'false'}).get_json()['enabled'] is False
    assert client.get('/overlay-settings').get_json()['enabled'] is False
    assert client.post('/overlay-settings', data={'enabled':str(original_overlay_enabled).lower()}).get_json()['enabled'] is original_overlay_enabled
    original_options = overlay['options']
    for show_border in (False, True, False):
        saved = client.post('/overlay-settings', json={'options': {'show_overlay_border': show_border}})
        assert saved.status_code == 200 and saved.json['options']['show_overlay_border'] is show_border
        assert client.get('/overlay-settings').json['options']['show_overlay_border'] is show_border
    invalid = client.post('/overlay-settings', json={'options': {'show_overlay_border': 'false', 'font_size': 12}})
    assert invalid.status_code == 400
    assert client.get('/overlay-settings').json['options']['show_overlay_border'] is False
    assert client.get('/overlay-settings').json['options']['font_size'] == original_options['font_size']
    for width in (60, 75, 100):
        saved_width = client.post('/overlay-settings', json={'options': {'width_percent': width}})
        assert saved_width.status_code == 200 and saved_width.json['options']['width_percent'] == width
        assert client.get('/overlay-settings').json['options']['width_percent'] == width
    for invalid_width in (59, 101, True, 75.5, '75'):
        invalid = client.post('/overlay-settings', json={'options': {'width_percent': invalid_width, 'font_size': 12}})
        assert invalid.status_code == 400
        assert client.get('/overlay-settings').json['options']['width_percent'] == 100
        assert client.get('/overlay-settings').json['options']['font_size'] == original_options['font_size']
    patch_options = {'font_size': 24, 'background_opacity': 25, 'show_mode': False, 'text_color': '#c0ffee',
                     'text_opacity': 32, 'border_radius': 30, 'border_color': '#123456'}
    response = client.post('/overlay-settings', json={'options': patch_options})
    assert response.status_code == 200
    assert all(response.json['options'][key] == value for key, value in patch_options.items())
    invalid = client.post('/overlay-settings', json={'options': {'font_size': 100, 'show_mode': True}})
    assert invalid.status_code == 400
    assert client.get('/overlay-settings').json['options']['show_mode'] is False
    invalid_border = client.post('/overlay-settings', json={'options': {'border_radius': 31, 'border_color': '#abcdef'}})
    assert invalid_border.status_code == 400
    saved_border = client.get('/overlay-settings').json['options']
    assert saved_border['border_radius'] == 30 and saved_border['border_color'] == '#123456'
    invalid_opacity = client.post('/overlay-settings', json={'options': {'text_opacity': 101, 'border_radius': 0}})
    assert invalid_opacity.status_code == 400
    assert client.get('/overlay-settings').json['options']['text_opacity'] == 32
    assert client.get('/overlay-settings').json['options']['border_radius'] == 30
    for visibility in ('capture', 'capture_background', 'game_foreground', 'game_visible', 'tracking', 'always'):
        result = client.post('/overlay-settings', json={'options': {'visibility_mode': visibility}})
        assert result.status_code == 200 and result.json['options']['visibility_mode'] == visibility
        assert client.get('/overlay-settings').json['options']['visibility_mode'] == visibility
        assert result.json['options']['show_mode'] is False
    invalid = client.post('/overlay-settings', json={'options': {'visibility_mode': 'unknown', 'show_mode': True}})
    assert invalid.status_code == 400
    saved = client.get('/overlay-settings').json['options']
    assert saved['visibility_mode'] == 'always' and saved['show_mode'] is False
    assert client.post('/overlay-settings', json={'options': original_options}).status_code == 200
with patch.dict(functions.array_stats, {'text':'pending-event'}):
    assert client.get('/monitor-status').get_json()['running'] is False
    assert functions.array_stats['text'] == 'pending-event'
# A legacy saved interval must not slow down this version or be writable by old UI.
with closing(sqlite3.connect(init.database_setting)) as db, db:
    db.execute('CREATE TABLE IF NOT EXISTS capture_speed (id INTEGER PRIMARY KEY, interval_seconds REAL NOT NULL)')
    db.execute('INSERT OR REPLACE INTO capture_speed(id,interval_seconds) VALUES(1,5)')
from application import capture_speed
assert capture_speed.load() == 0.0
assert client.get('/capture-speed').get_json()['intervals'] == [0.0]
assert client.post('/capture-speed', data={'interval': '0'}).get_json()['interval'] == 0.0
for invalid in ('0.5', '1', '2', '3', '5', '999', '-1', 'nan', 'inf', ''):
    assert client.post('/capture-speed', data={'interval': invalid}).status_code == 400
    assert client.get('/capture-speed').get_json()['interval'] == 0.0
# Publish each preview frame and its own detected box atomically; changing
# images must never consume tracking events or retain an old rectangle.
with patch.object(functions, 'run_monitor', True), patch.object(functions, 'game_detected', True), \
     patch.object(functions, 'capture_revision', 90), patch.object(functions, 'capture', 'fake-frame'), \
     patch.object(functions, 'preview_notification_box', None), patch.object(functions, 'preview_notification_version', 3):
    assert functions._publish_preview_frame('next-frame', (.1, .2, .8, .4))
    before = dict(functions.array_stats)
    preview = client.get('/live-preview?after=90&boxAfter=3&wait=1').get_json()
    assert preview['capture'] == 'next-frame' and preview['boxVersion'] == 4
    assert preview['notification'] == {'frame':91, 'box':[.1, .2, .8, .4]}
    assert functions.array_stats == before
    assert functions._publish_preview_frame('following-frame', None)
    assert client.get('/live-preview?after=91').get_json()['notification'] is None
    # Late OCR attaches to the existing revision without resending image data.
    assert functions._publish_preview_box(92, (.1, .2, .8, .4))
    annotated = client.get('/live-preview?after=92').get_json()
    assert annotated['capture'] is None
    assert annotated['notification'] == {'frame':92, 'box':[.1, .2, .8, .4]}
    version = annotated['boxVersion']
    assert functions._publish_preview_box(92, (.1, .2, .8, .4))
    assert functions.preview_notification_version == version
    assert not functions._publish_preview_box(91, (.1, .3, .8, .5))
    assert not functions._publish_preview_box(False, (.1, .3, .8, .5))
    with patch.object(functions, 'game_detected', False):
        assert not functions._publish_preview_box(92, (.1, .2, .8, .4))
        assert not functions._publish_preview_frame('hidden-frame', (.1, .2, .8, .4))
        assert client.get('/live-preview?after=90').get_json()['notification'] is None
    with patch.object(functions, 'run_monitor', False):
        assert not functions._publish_preview_box(92, (.1, .2, .8, .4))
        assert not functions._publish_preview_frame('stopped-frame', (.1, .2, .8, .4))
        assert client.get('/live-preview?after=90').get_json()['notification'] is None
assert client.get('/live-preview?boxAfter=invalid').status_code == 400
with patch.object(functions, 'run_monitor', True), patch.object(functions, 'monitor_ready', False), \
     patch.object(functions, 'game_running', None):
    status = client.get('/live-preview').get_json()
    assert status['monitorRunning'] is True and status['monitorReady'] is False
    assert status['gameRunning'] is None
    with patch.object(functions, 'monitor_ready', True), patch.object(functions, 'game_running', False):
        status = client.get('/live-preview?after=' + str(status['revision']) + '&wait=1&ready=0').get_json()
        assert status['monitorReady'] is True and status['gameRunning'] is False
synthetic_frame = np.zeros((100, 200), dtype=np.uint8)
synthetic_box = (.2, .3, .6, .5)
sampled_pixels = functions._preview_box_pixels(synthetic_frame, synthetic_box)
synthetic_frame[0, 0] = 255
assert np.array_equal(sampled_pixels, functions._preview_box_pixels(synthetic_frame, synthetic_box))
synthetic_frame[35, 50] = 255
assert not np.array_equal(sampled_pixels, functions._preview_box_pixels(synthetic_frame, synthetic_box))
assert client.get('/notification-region').get_json()['manual'] is False
assert client.post('/notification-region', data={'locked':'true', 'preview_id':'0'}).get_json()['reason'] == 'no_lockable_preview'
assert client.post('/notification-region', data={'top': '.3', 'bottom': '.8'}).status_code == 409
assert client.post('/notification-region', data={'manual':'true'}).status_code == 200
assert client.post('/notification-region', data={'top': '.3', 'bottom': '.8'}).status_code == 200
assert client.post('/notification-region', data={'top': '.9', 'bottom': '.2'}).status_code == 400
assert client.get('/notification-region').get_json()['manual'] is True
assert client.post('/notification-region', data={'manual':'invalid'}).status_code == 400
assert client.post('/notification-region', data={'manual':'false'}).get_json()['manual'] is False
assert client.post('/notification-region', data={'top':'.2', 'bottom':'.9'}).status_code == 409
assert client.get('/notification-region').get_json()['top'] == 0.0
assert client.post('/notification-region', data={'manual':'true'}).get_json()['top'] == .3
from application.locale_catalog import messages
with patch.object(functions, 'capture', 'live-non-event'), \
     patch.object(functions, 'notification_event_sample', None), \
     patch.object(functions, 'notification_sample_revision', 0):
    assert client.get('/notification-region').get_json()['preview'] == ''
    assert client.post('/notification-ocr-test').status_code == 409
    preview_bytes = BytesIO()
    Image.new('RGB', (100, 100), 'white').save(preview_bytes, format='JPEG')
    sample_image = base64.b64encode(preview_bytes.getvalue()).decode()
    assert not functions._remember_notification_event(sample_image, 'unrelated game frame', 'frafr')
    event_text = messages()['frafr']['2341413'].replace('<?matchRemainingCount?>', '1')
    assert not functions._remember_notification_event(sample_image, event_text, 'frafr', lines=1)
    assert functions._remember_notification_event(sample_image, event_text, 'frafr', bounds=(.2,.7), lines=2)
    assert not functions._remember_notification_event(sample_image, event_text, 'frafr', bounds=(.2,.7), lines=2)
    events = functions.classify(event_text, 'frafr')
    assert not functions._notification_localization_needed([], 'frafr', False, None)
    assert functions._notification_localization_needed(events, 'frafr', False, None)
    assert not functions._notification_localization_needed(events, 'frafr', True, None)
    assert not functions._notification_localization_needed(events, 'frafr', False, (.2, .7))
    changed_events = functions.classify(messages()['frafr']['2341413'].replace('<?matchRemainingCount?>', '2'), 'frafr')
    assert functions._notification_localization_needed(changed_events, 'frafr', False, (.2, .7))
    assert functions._notification_localization_needed(events, 'engus', False, (.2, .7))
    with patch.object(functions, 'notification_event_sample', {'identity':None}):
        assert functions._notification_localization_needed(events, 'frafr', False, (.2, .7))
    assert not functions._remember_notification_event(sample_image, messages()['frafr']['2301200'], 'frafr', bounds=(.2,.9), lines=1)
    assert client.get('/notification-region').get_json()['preview_id'] == 1
    assert functions.flush_notification_sample(timeout=5)
    assert functions.notification_sample.load()['image'] == sample_image
    assert functions.notification_sample.load()['lines'] == 2
    with closing(sqlite3.connect(init.database_setting)) as db:
        encrypted_image = db.execute('SELECT image FROM notification_example WHERE id=1').fetchone()[0]
        assert sample_image.encode() not in encrypted_image
    sample = client.get('/notification-region').get_json()
    assert sample['preview'] == sample_image and sample['preview_id'] == 1
    assert client.post('/notification-ocr-test', data={'preview_id':'0'}).get_json()['reason'] == 'preview_changed'
    with patch.object(functions.pytesseract, 'image_to_string', return_value=event_text) as ocr:
        result = client.post('/notification-ocr-test', data={'preview_id':'1'}).get_json()
        assert result['text'] == event_text and result['matched'] is True
        assert ocr.call_args.args[0].shape == (50, 100)
    with patch.object(functions.pytesseract, 'image_to_string', return_value='unrelated'):
        assert client.post('/notification-ocr-test', data={'preview_id':'1'}).get_json()['matched'] is False
    assert client.post('/notification-region', data={'locked':'true', 'preview_id':'1'}).get_json()['reason'] == 'manual_mode'
    assert client.post('/notification-region', data={'manual':'false'}).get_json()['manual'] is False
    assert client.post('/notification-region', data={'locked':'true', 'preview_id':'0'}).get_json()['reason'] == 'preview_changed'
    locked = client.post('/notification-region', data={'locked':'true', 'preview_id':'1'}).get_json()
    assert locked['locked'] and (locked['top'], locked['bottom']) == (.2, .7)
    assert functions.notification_region.load_locked_bounds() == (.2, .7)
    next_text = messages()['frafr']['2341413'].replace('<?matchRemainingCount?>', '2')
    assert functions._remember_notification_event(sample_image, next_text, 'frafr', bounds=(.1,.9), lines=2)
    updated = client.get('/notification-region').get_json()
    assert updated['preview_id'] == 2 and (updated['top'], updated['bottom']) == (.2, .7)
    with patch.object(functions.pytesseract, 'image_to_string', return_value=next_text) as ocr:
        assert client.post('/notification-ocr-test', data={'preview_id':'2'}).get_json()['matched']
        assert ocr.call_args.args[0].shape == (50, 100)
    manual = client.post('/notification-region', data={'manual':'true'}).get_json()
    assert (manual['top'], manual['bottom']) == (.3,.8) and manual['locked']
    auto = client.post('/notification-region', data={'manual':'false'}).get_json()
    assert (auto['top'], auto['bottom']) == (.2,.7) and auto['locked']
    unlocked = client.post('/notification-region', data={'locked':'false'}).get_json()
    assert not unlocked['locked'] and (unlocked['top'], unlocked['bottom']) == (0.0,1.0)
    relocked = client.post('/notification-region', data={'locked':'true', 'preview_id':'2'}).get_json()
    assert relocked['locked'] and (relocked['top'], relocked['bottom']) == (.1,.9)
    # A two-line, readable event is required; temporary window loss must not
    # discard the lock, while a real window or display change must do so.
    functions.notification_region.set_locked_bounds(None)
    functions.notification_locked_bounds = None
    geometry = ['DISPLAY1', 0, 0, 1920, 1080, 0, 0, 1920, 1080, 0]
    functions.current_game_geometry = geometry
    assert not functions._auto_lock_notification({'bounds':(.2,.7), 'lines':1}, True)
    assert not functions._auto_lock_notification({'bounds':(.2,.7), 'lines':2}, False)
    assert functions._auto_lock_notification({'bounds':(.2,.7), 'lines':2}, True)
    assert functions.notification_region.load_lock_context() == geometry
    display = {'name':'DISPLAY1','x':0,'y':0,'width':1920,'height':1080}
    with patch.object(functions.capture_display, 'game_display', side_effect=[None, display, display]), \
         patch.object(functions.capture_display, 'game_geometry', side_effect=[geometry, geometry[:-1] + [1]]):
        functions.update_game_display()
        assert functions.notification_locked_bounds == (.2,.7)
        functions.update_game_display()
        assert functions.notification_locked_bounds == (.2,.7)
        functions.update_game_display()
        assert functions.notification_locked_bounds is None
        assert functions.notification_region.load_locked_bounds() is None
    # Keep the existing persistence assertion for the encrypted sample.
    functions.notification_region.set_locked_bounds((.1,.9))
    functions.notification_locked_bounds = (.1,.9)
    assert functions.flush_notification_sample(timeout=5)
# Positioned game messages localize the zone; missing or malformed OCR is safe.
for locale, catalog in messages().items():
    words = catalog['2301200'].split()
    data = {'text':words, 'conf':['95'] * len(words), 'top':[500] * len(words), 'height':[40] * len(words),
            'block_num':[1] * len(words), 'par_num':[1] * len(words), 'line_num':[1] * len(words)}
    detected = functions.notification_region.analyze_notification(data, 1000, locale)
    assert detected and detected['lines'] == 1, locale
    assert detected['bounds'][0] < .5 and detected['bounds'][1] > .54, locale
    assert detected['bounds'][1] - detected['bounds'][0] >= .16, locale
    two_lines = catalog['2341413'].replace('<?matchRemainingCount?>', '1').splitlines()
    positioned = {'text':[], 'conf':[], 'top':[], 'height':[], 'block_num':[], 'par_num':[], 'line_num':[]}
    for line_id, line in enumerate(two_lines, 1):
        for word in line.split():
            for key, value in [('text',word), ('conf','95'), ('top',480 + line_id * 40), ('height',25),
                               ('block_num',1), ('par_num',1), ('line_num',line_id)]:
                positioned[key].append(value)
    detected = functions.notification_region.analyze_notification(positioned, 1000, locale)
    assert detected and detected['lines'] == 2, (locale, detected)
    assert detected['bounds'][0] <= .52 and detected['bounds'][1] >= .585, locale
    positioned['left'] = [100 + 12 * i for i in range(len(positioned['text']))]
    positioned['width'] = [10] * len(positioned['text'])
    detected_box = functions.notification_region.analyze_notification(positioned, 1000, locale, image_width=1500)
    assert detected_box and len(detected_box['box']) == 4, locale
    left, top, right, bottom = detected_box['box']
    assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1, locale
    assert left <= 100 / 1500 and top < .52 and bottom > .585, locale
    # In a narrow locked crop, the original frame height still determines
    # whether two recognized lines are close enough to form one message.
    cropped = dict(positioned, top=[value - 505 for value in positioned['top']])
    crop_image = np.full((120, 1500), 128, dtype=np.uint8)
    localized = functions.locate_notification_crop(cropped, crop_image, 1000, 505, locale)
    assert localized and localized['lines'] == 2 and localized.get('box'), locale
    assert localized['box'][1] < .52 and localized['box'][3] > .585, locale
# A dark two-line strip is detected close to its edges; a one-line strip
# still receives enough height to fit a two-line message.
two_line_text = messages()['frafr']['2341413'].replace('<?matchRemainingCount?>', '1').splitlines()
def positioned_words(lines, heights):
    data = {'text':[], 'conf':[], 'top':[], 'height':[], 'block_num':[], 'par_num':[], 'line_num':[]}
    for line_id, (line, y) in enumerate(zip(lines, heights), 1):
        for word in line.split():
            for key, value in [('text',word), ('conf','95'), ('top',y), ('height',24),
                               ('block_num',1), ('par_num',1), ('line_num',line_id)]:
                data[key].append(value)
    return data
frame = np.full((810, 720), 180, dtype=np.uint8)
frame[505:600, :] = 35
auto = functions.notification_region.analyze_notification(positioned_words(two_line_text, [527,561]), 810, 'frafr', frame)
assert auto and auto['lines'] == 2
assert abs(auto['bounds'][0] * 810 - 505) <= 8 and abs(auto['bounds'][1] * 810 - 600) <= 8
frame[:] = 180
frame[526:577, :] = 35
single = functions.notification_region.analyze_notification(positioned_words([messages()['frafr']['arena:88050']], [546]), 810, 'frafr', frame)
assert single and single['lines'] == 1
assert (single['bounds'][1] - single['bounds'][0]) >= (auto['bounds'][1] - auto['bounds'][0])
assert functions.notification_region.detected_bounds({'text':['nothing']}, 1000, 'frafr') == (0.0, 1.0)
assert functions.notification_region.detected_bounds({}, 1000, 'frafr') == (0.0, 1.0)
assert client.post('/notification-ocr-test', headers={'Origin':'https://example.com'}).status_code == 403
assert client.get('/modeStats?mode=Invasion').status_code == 409
from application import character_data_scope
with patch.object(functions.character_view, 'project_with_owner', return_value=(['0'] * 20, 'first')), \
     patch.object(character_data_scope, 'current_character', return_value='first'):
    response = client.get('/modeStats?mode=Invasion')
    assert response.status_code == 200 and response.get_json()['character_id'] == 'first'
with patch.object(functions.character_view, 'project_with_owner', return_value=(['0'] * 20, 'first')), \
     patch.object(character_data_scope, 'current_character', return_value='second'):
    assert client.get('/modeStats?mode=Invasion').status_code == 409
with patch.object(init, 'capture_owner_for_scope', return_value=None), \
     patch.object(init, '_load_captures') as capture_reader:
    assert client.get('/allCapturesChart?character_required=1').status_code == 409
    capture_reader.assert_not_called()
with patch.object(init, 'capture_owner_for_scope', side_effect=['first', 'second']), \
     patch.object(init, '_load_captures', return_value=[[1]]):
    assert client.get('/allCapturesChart?character_required=1').status_code == 409
with patch.object(init, 'capture_owner_for_scope', side_effect=['first', 'first']), \
     patch.object(init, '_load_captures', return_value=[[1]]):
    response = client.get('/allCapturesChart?character_required=1')
    assert response.status_code == 200 and response.get_json()['capture_owner'] == 'first'
for removed in ('/character-profiles', '/close-behavior', '/dependency-status', '/data-restore-status'):
    assert client.get(removed).status_code == 404

# Usage and diagnostics stay in the isolated APPDATA and reject unknown features.
from application import usage_metrics
with patch.object(usage_metrics.threading.Thread, 'start'):
    usage_metrics.start()
    usage_metrics.start()  # A process has just one session.
assert client.post('/usage-visit', data={'feature':'statistics'}).status_code == 200
assert client.post('/usage-visit', data={'feature':'invalid'}).status_code == 400
usage = client.get('/usage-metrics').get_json()['usage']
assert usage['sessions'] == 1 and usage['streak_days'] == 1
assert usage['features']['statistics'] == 1 and usage['total_seconds'] >= 0
assert len(usage['recent_sessions']) == 1
with patch.object(usage_metrics.threading.Thread, 'start'):
    usage_metrics._session = None
    usage_metrics.start()
assert client.get('/usage-metrics').get_json()['usage']['sessions'] == 2
assert str(usage_metrics.DB).startswith(os.environ['APPDATA'])
with patch.object(functions.ocr_runner, 'image_to_string', return_value='ok'):
    assert functions.measured_game_ocr(None) == 'ok'
with patch.object(functions.ocr_runner, 'image_to_string', side_effect=RuntimeError('ocr')):
    try:
        functions.measured_game_ocr(None)
        assert False
    except RuntimeError:
        pass
assert client.get('/syncMulti').status_code == 404
system = client.get('/system-metrics').get_json()['system']
assert system['version'] == APP_VERSION
assert system['ocr_count'] == 2 and system['ocr_errors'] == 1
assert system['sync_ok'] == 0 and system['sync_failed'] == 0
assert system['steam_ping_ms'] is None
assert client.post('/usage-visit', data={'feature':'statistics'}, headers={'Origin':'https://example.com'}).status_code == 403

# Preferences and previews are session-protected and never play real audio here.
assert anonymous.post('/sound-notifications/preview', json={'sound': 'bell'}).status_code == 403
sounds = client.get('/sound-notifications').get_json()['settings']
assert sounds == {'defense_invader': False, 'arena_assembled': False, 'invasion_started': False, 'sound': 'bell'}
assert client.post('/sound-notifications', json={'name':'arena_assembled', 'value':True}).get_json()['settings']['arena_assembled']
assert client.post('/sound-notifications', json={'name':'sound', 'value':'chime'}).get_json()['settings']['sound'] == 'chime'
assert client.post('/sound-notifications', json={'name':'sound', 'value':'../../file'}).status_code == 400
assert client.post('/sound-notifications/preview', json={'sound':'../../file'}).status_code == 400
with patch.object(functions.sound_notifications, 'play') as preview:
    assert client.post('/sound-notifications/preview', json={'sound':'chime'}).status_code == 200
    preview.assert_called_once_with('chime')
assert client.post('/sound-notifications', json={'name':'arena_assembled', 'value':False}).status_code == 200

# Count a complete synchronization once, regardless of its API request count.
# The network executor is mocked and the databases above are isolated.
from application import online_leaderboard as leaderboard
from application import leaderboard_characters, leaderboard_characters_sync
local_site = 'http://127.0.0.1:8000'
with ExitStack() as stack:
    stack.enter_context(patch.dict(leaderboard._STATUS, {'state': 'idle'}, clear=True))
    settings = stack.enter_context(patch.object(leaderboard, '_settings', return_value=(True, 'test-installation', 'test-cipher', False, local_site)))
    for name, value in (('_login_cancel_pending', False), ('_language_remove_pending', False),
                        ('_steam_settings', (False, False)), ('_event_permission', True),
                        ('_base_url', local_site), ('_credentials', 'test-token'),
                        ('_verified_steam', 'test-steam-id'), ('_language_permission', 0),
                        ('_profile', {'name': 'test', 'language': None})):
        stack.enter_context(patch.object(leaderboard, name, return_value=value))
    for name in ('_ensure_event_consent', '_ensure_baseline', '_send_events'):
        stack.enter_context(patch.object(leaderboard, name))
    stack.enter_context(patch.object(leaderboard_characters, 'state', return_value={'phase': 'adopted'}))
    stack.enter_context(patch.object(leaderboard, '_remote_steam_status', return_value={
        'connected': True, 'steam_id': 'test-steam-id', 'capabilities': []}))
    execute = stack.enter_context(patch.object(leaderboard.network_retry, 'execute', return_value={}))
    def simulated_character_sync(*args, **kwargs):
        leaderboard._call('GET', '/simulated', root=local_site)
        leaderboard._call('GET', '/simulated', root=local_site)
    stack.enter_context(patch.object(leaderboard_characters_sync, 'synchronize', side_effect=simulated_character_sync))
    leaderboard._sync()
    system = client.get('/system-metrics').get_json()['system']
    assert (system['sync_ok'], system['sync_failed']) == (1, 0)
    assert system['sync_seconds'] >= 0
    execute.side_effect = OSError('simulated network error')
    leaderboard._sync()
    system = client.get('/system-metrics').get_json()['system']
    assert (system['sync_ok'], system['sync_failed']) == (1, 1)
    settings.return_value = (False, None, None, False, local_site)
    leaderboard._sync()
    system = client.get('/system-metrics').get_json()['system']
    assert (system['sync_ok'], system['sync_failed']) == (1, 1)
    assert execute.call_count == 3

# A single OCR invocation supplies both text and positions for the chosen zone.
words = {'text':['Vous', 'avez', 'gagné', 'Deuxième', 'ligne'],
         'block_num':[1, 1, 1, 1, 1], 'par_num':[1, 1, 1, 1, 1], 'line_num':[1, 1, 1, 2, 2]}
with patch.object(functions.ocr_runner, 'image_to_data', return_value=words) as read:
    text, data = functions.recognize_game_frame('notification crop', 'fra', '')
    assert text == 'Vous avez gagné\nDeuxième ligne' and data is words
    read.assert_called_once_with('notification crop', lang='fra', config='--psm 6 --oem 1')
with patch.object(functions.ocr_runner, 'image_to_data', side_effect=RuntimeError('OCR failed')):
    try:
        functions.recognize_game_frame('notification crop', 'fra', '')
        assert False, 'OCR error was lost'
    except RuntimeError as error:
        assert str(error) == 'OCR failed'
with patch.object(functions.notification_region, 'analyze_notification',
                  return_value={'bounds':(.2, .6), 'box':(.1, .25, .9, .5), 'lines':2}):
    located = functions.locate_notification_crop({}, np.zeros((200, 300), dtype=np.uint8), 500, 100, 'frafr')
    assert located['bounds'] == (.28, .44)
    assert located['box'] == (.1, .3, .9, .4)

# Real Tesseract reads the selected synthetic notification with one pass.
from PIL import ImageDraw, ImageFont
font_path = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'arial.ttf'
if Path(runtime_paths.tesseract_path()).is_file() and font_path.is_file():
    for locale, model in [('frafr', 'fra'), ('engus', 'eng')]:
        if not (root / 'application' / 'locales' / 'tessdata' / (model + '.traineddata')).is_file():
            continue
        picture = Image.new('RGB', (1000, 240), 'white')
        ImageDraw.Draw(picture).text((20, 80), messages()[locale]['arena:88050'],
                                     fill='black', font=ImageFont.truetype(str(font_path), 48))
        gray = functions.cv2.cvtColor(np.array(picture), functions.cv2.COLOR_RGB2GRAY)
        text, data = functions.recognize_game_frame(gray[60:180], model, '')
        assert any(event['event'] == 'arena_victory' for event in functions.classify(text, locale))
        assert functions.locate_notification_crop(data, gray[60:180], gray.shape[0], 60, locale)
        two_lines = messages()[locale]['2341413'].replace('<?matchRemainingCount?>', '1').splitlines()
        picture = Image.new('RGB', (1800, 140), 'white')
        draw = ImageDraw.Draw(picture)
        font = ImageFont.truetype(str(font_path), 30)
        for index, line in enumerate(two_lines):
            draw.text((20, 10 + index * 48), line, fill='black', font=font)
        gray = functions.cv2.cvtColor(np.array(picture), functions.cv2.COLOR_RGB2GRAY)
        text, data = functions.recognize_game_frame(gray, model, '')
        located = functions.locate_notification_crop(data, gray, 1000, 400, locale)
        assert located and located['lines'] == 2 and located.get('box'), (locale, text, located)

# System details are read from the isolated APPDATA and do not require Tesseract.
with patch('application.system_details.tesseract_version', return_value=None):
    details = client.get('/system-details').get_json()
assert details['request'] == 'success'
assert details['environment']['tracker'] == APP_VERSION
assert details['environment']['data_path'].startswith(os.environ['APPDATA'])
assert details['environment']['tesseract'] is None
assert details['storage']['database_bytes'] >= 0
assert any(item['name'] == 'database_capture.db' for item in details['storage']['databases'])

# Base-table initialization is idempotent, including partially missing databases.
init.add_capture('ArenaPlayer', 1, 0, 0, '1', '2026-01-01', 'Arena', 'image1')
init.add_capture('Invader', 0, 1, 0, '2', '2026-01-02', 'Invasion', 'image2')
init.add_capture('Defender', 1, 0, 0, '3', '2026-01-03', 'Defense', 'image3')
assert [row[1] for row in init.get_capture_page(2, 1)[0]] == ['Invader', 'Defender']
assert [row[1] for row in init.get_capture_page(2, 2)[0]] == ['ArenaPlayer']
for route in ('/allCaptures', '/allCapturesChart'):
    all_rows = client.get(route).get_json()['captures']
    assert [row[1] for row in all_rows] == ['ArenaPlayer', 'Invader', 'Defender']
    for mode, expected in [('Arena', 'ArenaPlayer'), ('Invasion', 'Invader'), ('Defense', 'Defender')]:
        rows = client.get(route, query_string={'mode': mode}).get_json()['captures']
        assert [row[1] for row in rows] == [expected]
        assert len(rows[0]) == (9 if route == '/allCaptures' else 8)
    assert client.get(route, query_string={'mode':'unknown'}).get_json()['captures'] == all_rows
with patch.object(init, 'decrypt_rows', wraps=init.decrypt_rows) as decrypt:
    rows = client.get('/allCaptures?mode=Defense').get_json()['captures']
    assert rows[0][8] == 'image3'
    assert sum(len(call.args[0][0]) == 9 for call in decrypt.call_args_list) == 1
with closing(player_sightings._connect()) as db:
    plan = db.execute('EXPLAIN QUERY PLAN SELECT id FROM player_sightings WHERE name_key=? AND role=? AND event=? AND observed_at<=? ORDER BY observed_at DESC LIMIT 1', ('key', 'ally', 'joined', '2026')).fetchall()
    assert any('player_sightings_event_lookup' in row[3] for row in plan)

legacy_fernet = Fernet(secur.encryption_key())
def check_cipher(value):
    token = secur.encrypt_value(value)
    assert legacy_fernet.decrypt(token).decode() == value
    assert secur.decrypt_value(legacy_fernet.encrypt(value.encode())).decode() == value
with ThreadPoolExecutor(max_workers=8) as pool:
    list(pool.map(check_cipher, [str(i) for i in range(100)]))

for endpoint in ('allCaptures', 'allCapturesChart', 'addUser', 'nextCaptures', 'autoStart', 'updateNotify'):
    assert endpoint in module.app.view_functions

# Real catalog messages: search is not a fight, repeated frames must not
# count a combat twice, and a return without a result is counted once.
image_path = Path(os.environ['APPDATA']) / 'isolated-frame.jpg'
image_path.write_bytes(b'isolated frame')
frame = np.zeros((30, 30, 3), dtype=np.uint8)
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'emit_tracking_event', return_value=123) as event, \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions.sound_notifications, 'notify') as play_sound, \
     patch.object(functions.cv2, 'imread', return_value=frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True):
    functions.fight = False
    functions.mode_select = 'Arena'
    functions.invasion_phase = ''
    search = "Vous tentez d'envahir un autre monde… (Étendue : proches uniquement)"
    start = "Invasion d'un autre monde.\nTerrassez Test, Hôte des Doigts !"
    win = 'Hôte des Doigts vaincu.\nRetour dans votre monde.'
    assert functions.handle_invasion(search, str(image_path), frame) and not functions.fight
    functions.handle_invasion(search, str(image_path), frame)
    assert event.call_count == 1 and score.call_count == 0
    functions.handle_invasion(start, str(image_path), frame)
    functions.handle_invasion(start, str(image_path), frame)
    assert functions.fight and functions.mode_select == 'Invasion' and score.call_count == 1
    assert [call.args[0] for call in play_sound.call_args_list] == ['invasion_started']
    functions.handle_invasion(win, str(image_path), frame)
    functions.handle_invasion(win, str(image_path), frame)
    assert not functions.fight and capture.call_count == 1 and score.call_count == 2

    functions.handle_invasion(start, str(image_path), frame)
    with patch.object(functions.time, 'monotonic', side_effect=[100, 100, 105, 105]):
        functions.handle_invasion('Retour dans votre monde…', str(image_path), frame)
        functions.handle_invasion('Retour dans votre monde…', str(image_path), frame)
    assert not functions.fight and score.call_args.args[4] == 1
    score_count = score.call_count
    functions.handle_invasion('Retour dans votre monde…', str(image_path), frame)
    assert score.call_count == score_count

    functions.handle_invasion('Le Doigt sanglant Test a envahi votre monde !', str(image_path), frame)
    assert functions.fight and functions.mode_select == 'Defense'
    assert [call.args[0] for call in play_sound.call_args_list].count('defense_invader') == 1
    assert event.call_args.args[0] == 'Test a envahi votre monde'
    functions.handle_invasion('Le Doigt sanglant Autre est mort.', str(image_path), frame)
    assert functions.fight
    functions.handle_invasion('Le Doigt sanglant Test est mort.', str(image_path), frame)
    assert not functions.fight and capture.call_args.args[6] == 'Defense'
    score_count = score.call_count
    functions.handle_invasion('Le Doigt sanglant Test est mort.', str(image_path), frame)
    assert score.call_count == score_count

    functions.game_locale = 'frafr'
    functions.fight = False
    functions.mode_select = 'Arena'
    functions.stape = 1
    with patch.object(functions, 'path_start_fight', str(image_path)), \
         patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
         patch.object(functions.steam_history, 'begin_arena'), \
         patch.object(functions.steam_history, 'finish_arena', return_value=False):
        functions.invasion_phase = None
        functions.invasion_search_visibility.reset()
        event.reset_mock()
        curly_search = 'Vous tentez d’envahir un autre monde… (Étendue : proches uniquement)'
        with patch.object(functions.time, 'monotonic') as clock:
            for now, text in [(0, curly_search), (1, curly_search), (2, ''), (4, ''), (7, ''), (8, curly_search), (9, curly_search)]:
                clock.return_value = now
                functions.process_game_text(text, str(image_path), frame)
        # A long OCR absence alone cannot establish that a search was stopped
        # and restarted; a single continuous search still produces one entry.
        assert event.call_count == 1 and not functions.fight
        assert event.call_args.args[0].startswith('<!--search-start-->')

        # A focus loss may occur either before or after the 5-second OCR
        # absence. The next visible message still belongs to the same
        # search, including when WGC reads a changed extent in background.
        # A later reliable foreground absence cannot establish a new search.
        other_extent = 'Vous tentez d’envahir un autre monde… (Étendue : proches/distants)'
        for lose_focus_after_absence in (False, True):
            functions.invasion_search_visibility.reset()
            functions.invasion_phase = None
            functions.invasion_search_extent = None
            functions.invasion_search_history_id = None
            functions.mode_select = 'Arena'
            event.reset_mock()
            with patch.object(functions.time, 'monotonic') as clock:
                def process_at(now, text, *, reliable=True):
                    clock.return_value = now
                    functions.process_game_text(text, str(image_path), frame,
                                                search_absence_reliable=reliable)
                process_at(0, curly_search)
                functions.invasion_search_history_id = 123
                process_at(1, '')
                process_at(3, '')
                if lose_focus_after_absence:
                    process_at(7, '')
                    assert functions.invasion_phase == 'search_absent'
                # The monitor does this on lost focus, even without a frame.
                functions.invasion_search_visibility.suspend()
                process_at(8, other_extent, reliable=False)
                process_at(9, other_extent, reliable=False)
                for now in (16, 18, 21):
                    process_at(now, '')
                assert functions.invasion_phase == 'search_absent'
                process_at(22, other_extent)
                assert functions.invasion_phase == 'search'
                assert functions.invasion_search_history_id == 123
                assert event.call_count == 2
                assert event.call_args_list[0].args[0].startswith('<!--search-start-->')
                assert event.call_args_list[1].args[0].startswith('<!--search-update-->')
                for now in (23, 25, 28):
                    process_at(now, '')
                assert functions.invasion_phase == 'search_absent'
                process_at(29, other_extent)
                assert event.call_count == 2
                assert functions.invasion_search_history_id == 123

        # A positive boundary still permits a distinct subsequent attempt.
        # Failure and loading are actual game notices, unlike an OCR gap.
        for boundary in (functions.game_messages()['frafr']['2411200'],
                         "Invasion d'un autre monde…"):
            functions.invasion_search_visibility.reset()
            functions.invasion_phase = None
            functions.mode_select = 'Arena'
            functions.invasion_failure_last_seen = None
            event.reset_mock()
            functions.process_game_text(curly_search, str(image_path), frame)
            functions.process_game_text(boundary, str(image_path), frame)
            functions.process_game_text(curly_search, str(image_path), frame)
            starts = [call for call in event.call_args_list
                      if call.args[0].startswith('<!--search-start-->')]
            assert len(starts) == 2, (boundary, event.call_args_list)

        # Entering an arena ends even a still-visible invasion search; a new
        # invasion search after that has its own entry.
        functions.invasion_search_visibility.reset()
        functions.invasion_phase = None
        functions.mode_select = 'Arena'
        functions.fighter_find = False
        event.reset_mock()
        functions.process_game_text(curly_search, str(image_path), frame)
        arena_notice = functions.game_messages()['frafr']['2311413']
        functions.process_game_text(arena_notice, str(image_path), frame)
        assert functions.invasion_phase is None
        functions.process_game_text(curly_search, str(image_path), frame)
        starts = [call for call in event.call_args_list
                  if call.args[0].startswith('<!--search-start-->')]
        assert len(starts) == 2, event.call_args_list

        # Simultaneous conflicting OCR readings do not establish that the
        # search ended and do not erase its history identity.
        functions.invasion_search_history_id = 123
        functions.process_game_text(curly_search, str(image_path), frame,
                                    notification_text=arena_notice)
        assert functions.invasion_phase == 'search'
        assert functions.invasion_search_history_id == 123

        # An actually ended search must not block an independently observed
        # defense victory. No real capture or statistics are touched.
        for lost_focus in (False, True):
            functions.invasion_search_visibility.reset()
            functions.invasion_phase = None
            functions.mode_select = 'Arena'
            with patch.object(functions.time, 'monotonic') as clock:
                clock.return_value = 0
                functions.process_game_text(curly_search, str(image_path), frame)
                if lost_focus:
                    functions.invasion_search_visibility.suspend()
                for now in (1, 3, 7):
                    clock.return_value = now
                    functions.process_game_text('', str(image_path), frame)
                assert functions.invasion_phase == 'search_absent'
                with patch.object(functions, '_recent_saved_defense_victory', return_value=False), \
                     patch.object(functions, 'recent_defense_victories', {}), \
                     patch.object(functions, 'recent_defense_reentries', {}), \
                     patch.object(functions, 'add_mode_score') as independent, \
                     patch.object(functions, 'session_summary'), patch.object(functions, 'captures_stats', []):
                    assert functions._untracked_defense_victory({'name': 'SyntheticDefender'}, str(image_path))
                    independent.assert_called_once()
                    assert functions.invasion_phase == 'finished'

        # Lobby evidence seen before a focus loss cannot be reused. A WGC
        # search message in the background does not restore its time bound;
        # a later foreground search can establish a new, conservative one.
        from application.steam_lobby_owner import annotate_lobby_owner
        for absent_first, foreground_resume in ((False, False), (False, True), (True, True)):
            functions.invasion_search_visibility.reset()
            functions.invasion_host_window.reset()
            functions.invasion_phase = None
            functions.mode_select = 'Arena'
            functions.fight = False
            event.reset_mock()
            with patch.object(functions.time, 'monotonic') as clock, \
                 patch.object(functions.time, 'time') as wall:
                def host_step(now, text, *, reliable=True):
                    clock.return_value = now
                    wall.return_value = 100 + now
                    functions.process_game_text(text, str(image_path), frame,
                                                search_absence_reliable=reliable)
                host_step(0, curly_search)
                if absent_first:
                    for now in (1, 3, 7):
                        host_step(now, '')
                    assert functions.invasion_phase == 'search_absent'
                # The monitor performs both operations when focus is lost.
                functions.invasion_search_visibility.suspend()
                functions.invasion_host_window.reset()
                host_step(8, curly_search, reliable=False)
                if foreground_resume:
                    host_step(9, curly_search)
                host_step(10, "Invasion d'un autre monde…")
                host_step(11, start)
                assert functions.fight
                floor = functions.lobby_host_session_started_at()
                assert floor == (109 if foreground_resume else 110), (floor, absent_first, foreground_resume)
                cards = [{'id': '76561198000000911', 'lobby_owner': True}]
                options = dict(mode='Invasion', active=True, fight=True, owner_observed=True,
                               session_started_at=floor, now=111)
                old = annotate_lobby_owner(cards, owner_seen_at=floor - 1, **options)
                current = annotate_lobby_owner(cards, owner_seen_at=floor, **options)
                assert old[0].get('role') is None and current[0]['role'] == 'host'

        # A recognized arena activity also discards the remembered search.
        functions.invasion_search_visibility.reset()
        functions.invasion_host_window.reset()
        functions.fight = False
        functions.invasion_phase = None
        functions.mode_select = 'Invasion'
        with patch.object(functions.time, 'monotonic') as clock:
            for now, text in ((0, curly_search), (1, ''), (3, ''), (7, '')):
                clock.return_value = now
                functions.process_game_text(text, str(image_path), frame)
            functions.invasion_search_history_id = 123
            assert functions.invasion_phase == 'search_absent'
            clock.return_value = 8
            functions.process_game_text(functions.detect_text_active[3], str(image_path), frame)
            assert functions.invasion_phase is None
            assert functions.invasion_search_history_id is None

        functions.invasion_search_visibility.reset()
        functions.invasion_phase = None
        functions.mode_select = 'Arena'
        functions.stape = 1
        functions.fighter_find = False
        play_sound.reset_mock()
        functions.process_game_text(functions.detect_text_active[3], str(image_path), frame)
        functions.process_game_text(functions.detect_text_active[3], str(image_path), frame)
        play_sound.assert_called_once_with('arena_assembled')
        functions.process_game_text(functions.detect_text_active[0], str(image_path), frame)
        assert functions.fight and functions.mode_select == 'Arena'
        play_sound.assert_called_once_with('arena_assembled')
        functions.process_game_text(functions.detect_text_active[15], str(image_path), frame)
        assert not functions.fight and capture.call_args.args[3] == 1
        score_count = score.call_count
        functions.process_game_text(functions.detect_text_active[15], str(image_path), frame)
        assert score.call_count == score_count
        play_sound.reset_mock()
        functions.fighter_find = False
        functions.process_game_text(functions.detect_text_active[0], str(image_path), frame)
        play_sound.assert_called_once_with('arena_assembled')
        functions.fight = False
# An invader death can be observed even when its arrival was missed. A
# repeated OCR frame must not add another sighting or victory.
with patch.object(functions, 'game_locale', 'frafr'), \
     patch.object(functions, 'fight', False), patch.object(functions, 'mode_select', 'Arena'), \
     patch.object(functions, 'mode_detected', False), patch.object(functions, 'invasion_phase', None), \
     patch.object(functions, 'sighting_tracker', type(functions.sighting_tracker)()), \
     patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'add_mode_score') as inferred_score, \
     patch.object(functions, 'session_summary'), \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions, 'emit_tracking_event') as event:
    death = 'Le Réfractaire MissingArrivalTest a péri.'
    functions.process_game_text(death, str(image_path), frame, death)
    functions.process_game_text(death, str(image_path), frame, death)
    assert event.call_count == 2 and event.call_args.kwargs['mode_override'] == 'Defense'
    assert 'MissingArrivalTest' in event.call_args.kwargs['opponent']
    assert not score.called and capture.call_count == 1 and inferred_score.call_count == 1 and not functions.fight
# Failed ally summons produce one history event per notification, never a combat.
import html
from application.locale_catalog import messages as game_messages
for ui_language, locale in functions.game_language.UI_TO_GAME.items():
    expected = game_messages()[locale]['2490000']
    if ui_language != 'fra':
        expected = html.escape(functions.display_game_text(expected), quote=False)
    assert functions.localize_counter("Impossible d'invoquer l'allié.", ui_language) == expected

# Arena menu and matchmaking cancellation must not create events or terminate
# an active fight, even when the broad discovery region contains the menu.
with patch.object(functions, 'emit_tracking_event') as event, \
     patch.object(functions, 'apply_score') as score, \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]):
    functions.langue_select = 'fra'
    functions.game_locale = 'frafr'
    functions.detect_text_active = functions.detect_text_fr
    functions.detect_mod_active = functions.detect_mod_fr
    functions.mode_select = 'Arena'
    functions.fight = True
    functions.mod_launch = 0
    for menu_text in ('Annuler le matchmaking', 'Matchmaking annulé', 'Le matchmaking a été annulé',
                      'Duel 2 combattants Interdit'):
        functions.process_game_text(menu_text, str(image_path), frame)
        assert functions.fight, menu_text
    event.assert_not_called()
    score.assert_not_called()
    functions.fight = False

# Exercise the live multilingual adapter, not only the catalog in isolation.
# Repeated frames must not start or score an invasion twice. All images and
# scoring are isolated.
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'emit_tracking_event', return_value=123), \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions, 'path_start_fight', str(image_path)), \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.steam_history, 'begin_arena'), \
     patch.object(functions.steam_history, 'finish_arena', return_value=False), \
     patch.object(functions.cv2, 'imread', return_value=frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True):
    for locale, entries in game_messages().items():
        if locale == 'frafr':
            continue
        functions.game_locale = locale
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.invasion_return_pending = None
        functions.recent_invasion_no_result = None
        functions.invasion_search_visibility.reset()
        score.reset_mock(); capture.reset_mock()
        search = entries['2331200']
        start = entries['2601200'].replace('<?hostName?>', 'TestPlayer')
        win = entries['2611200']
        for text in (search, search):
            functions.process_game_text(text, str(image_path), frame, text)
        assert not functions.fight and functions.mode_select == 'Invasion', locale
        for text in (start, start):
            functions.process_game_text(text, str(image_path), frame, text)
        assert functions.fight and functions.mode_select == 'Invasion', locale
        assert score.call_count == 1, (locale, score.call_args_list)
        for text in (win, win):
            functions.process_game_text(text, str(image_path), frame, text)
        assert not functions.fight and score.call_count == 2, (locale, score.call_args_list)
        assert capture.call_count == 1 and capture.call_args.args[1:4] == (1, 0, 0), locale
        assert base64.b64decode(capture.call_args.args[7]) == image_path.read_bytes(), locale

        # A return without a recognized result is counted once, not as a win
        # or a loss, including when both OCR readings contain the same text.
        score.reset_mock(); capture.reset_mock()
        with patch.object(functions.time, 'monotonic', return_value=100) as clock:
            functions.process_game_text(start, str(image_path), frame, start)
            returned = entries['2631200']
            functions.process_game_text(returned, str(image_path), frame, returned)
            assert functions.fight, locale
            clock.return_value = 105
            functions.process_game_text(returned, str(image_path), frame, returned)
            functions.process_game_text(returned, str(image_path), frame, returned)
        assert not functions.fight and score.call_count == 2, (locale, score.call_args_list)
        assert score.call_args.args[4] == 1 and not capture.called, locale

        # Defense is a separate mode; only the invading opponent's death
        # finishes the encounter, and a repeated notification is ignored.
        score.reset_mock(); capture.reset_mock()
        defense = entries['2600200'].replace('<?joinName?>', 'TestPlayer')
        died = entries['2620200'].replace('<?deadName?>', 'TestPlayer')
        for text in (defense, defense):
            functions.process_game_text(text, str(image_path), frame, text)
        assert functions.fight and functions.mode_select == 'Defense', locale
        for text in (died, died):
            functions.process_game_text(text, str(image_path), frame, text)
        assert not functions.fight and score.call_count == 2, (locale, score.call_args_list)
        assert capture.call_count == 1 and capture.call_args.args[6] == 'Defense', locale
        assert base64.b64decode(capture.call_args.args[7]) == image_path.read_bytes(), locale

        # Arena recognition uses the game's selected language while the French
        # adapter and original OCR coexist. Score each repeated victory once.
        score.reset_mock(); capture.reset_mock()
        functions.detect_text_active = functions.detect_text_en if locale == 'engus' else functions.detect_text_fr
        functions.detect_mod_active = functions.detect_mod_en if locale == 'engus' else functions.detect_mod_fr
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.stape = 0
        arena_start = entries['arena:88000'].replace('<?matchDuel_TotalTime?>', '180')
        arena_win = entries['arena:88050']
        with patch.object(functions.time, 'time', return_value=100) as clock:
            for text in (arena_start, arena_start):
                functions.process_game_text(text, str(image_path), frame, text)
            assert functions.fight and functions.mode_select == 'Arena', locale
            clock.return_value = 110
            for text in (arena_win, arena_win):
                functions.process_game_text(text, str(image_path), frame, text)
        assert not functions.fight and score.call_count == 2, (locale, score.call_args_list)
        assert capture.call_count == 1 and capture.call_args.args[1:4] == (1, 0, 0), locale

        # Victory, defeat and draw are distinct arena outcomes.
        for message_id, expected_outcome in [('arena:88052', (0, 1, 0)), ('arena:88051', (0, 0, 1))]:
            score.reset_mock(); capture.reset_mock()
            functions.fight = False
            functions.mode_select = 'Arena'
            functions.mode_detected = False
            functions.invasion_phase = None
            functions.stape = 1
            result_text = entries[message_id]
            with patch.object(functions.time, 'time', return_value=200) as clock:
                functions.process_game_text(arena_start, str(image_path), frame, arena_start)
                assert functions.fight and functions.mode_select == 'Arena', (locale, message_id)
                clock.return_value = 210
                for text in (result_text, result_text):
                    functions.process_game_text(text, str(image_path), frame, text)
            assert not functions.fight and score.call_count == 2, (locale, message_id, score.call_args_list)
            assert capture.call_count == 1 and capture.call_args.args[1:4] == expected_outcome, (locale, message_id)

functions.detect_text_active = functions.detect_text_fr
functions.detect_mod_active = functions.detect_mod_fr

# A confirmed invader death without an observed arrival is a Defense win.
# Repeated frames and fights in other modes must not add duplicates, while a
# different invader can die during an already active Defense encounter.
with patch.object(functions, 'add_capture') as missing_capture, \
     patch.object(functions, 'add_mode_score') as missing_score, \
     patch.object(functions, 'session_summary') as missing_session, \
     patch.object(functions, 'record_sighting', return_value=True), \
     patch.object(functions, '_recent_saved_defense_victory', return_value=False), \
     patch.object(functions, 'emit_tracking_event'), \
     patch.object(functions, 'captures_stats', []):
    for locale, entries in game_messages().items():
        functions.game_locale = locale
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.recent_defense_victories.clear()
        functions.sighting_tracker.pending.clear()
        missing_capture.reset_mock(); missing_score.reset_mock(); missing_session.reset_mock()
        death = entries['2620200'].replace('<?deadName?>', 'TestPlayer')
        for _ in range(5):
            functions.process_game_text(death, str(image_path), frame)
        assert missing_capture.call_count == 1, (locale, missing_capture.call_args_list)
        assert missing_capture.call_args.args[1:7] == (1, 0, 0, '—', missing_capture.call_args.args[5], 'Defense'), locale
        missing_score.assert_called_once_with('Defense', 1, 0, 0, 1, 0, 0, 0, 0, 0, independent_victory=True)
        missing_session.independent_victory.assert_called_once_with('Defense', 'TestPlayer')
        assert not functions.fight and functions.mode_select == 'Defense', locale
    for mode in ('Arena', 'Invasion', 'Defense'):
        functions.fight = True
        functions.mode_select = mode
        functions.invasion_phase = 'fight'
        functions.opponent_name = 'OtherPlayer'
        functions.sighting_tracker.pending.clear()
        functions.recent_defense_victories.clear()
        missing_score.reset_mock()
        for _ in range(3):
            functions.process_game_text('Le Doigt sanglant TestPlayer est mort.', str(image_path), frame)
        assert missing_score.call_count == (1 if mode == 'Defense' else 0), (mode, missing_score.call_args_list)
        assert functions.fight, mode
        assert functions.opponent_name == 'OtherPlayer', mode
    # A second invader's catalogued death must be recognized regardless of
    # the game's selected language; the principal invader remains active.
    for locale, entries in game_messages().items():
        functions.game_locale = locale
        functions.fight = True
        functions.mode_select = 'Defense'
        functions.mode_detected = True
        functions.invasion_phase = 'fight'
        functions.opponent_name = 'PrimaryPlayer'
        functions.sighting_tracker = player_sightings.SightingTracker()
        functions.recent_defense_victories.clear()
        missing_score.reset_mock()
        death = entries['2620210'].replace('<?deadName?>', 'SecondaryPlayer')
        for _ in range(3):
            functions.process_game_text(death, str(image_path), frame, death)
        assert missing_score.call_count == 1, (locale, missing_score.call_args_list)
        assert functions.fight and functions.opponent_name == 'PrimaryPlayer', locale
        # A hunter's defeat must not be reclassified as a Defense victory.
        hunter_death = entries['2620304'].replace('<?deadName?>', 'FriendlyHunter')
        for _ in range(3):
            functions.process_game_text(hunter_death, str(image_path), frame, hunter_death)
        assert missing_score.call_count == 1, (locale, missing_score.call_args_list)
        assert functions.fight and functions.opponent_name == 'PrimaryPlayer', locale
    functions.fight = False
    functions.invasion_phase = None
    functions.game_locale = 'frafr'

# A recently saved victory also suppresses a repeated notification after restart.
with tempfile.TemporaryDirectory() as temporary:
    recent_db = Path(temporary) / 'captures.db'
    with closing(sqlite3.connect(recent_db)) as db, db:
        db.execute('CREATE TABLE tabel_captures(id INTEGER PRIMARY KEY, name BLOB, victory BLOB, mode BLOB, date BLOB)')
        db.execute('INSERT INTO tabel_captures VALUES(1,?,?,?,?)', tuple(secur.encrypt_value(value) for value in
                   ('TestPlayer', '1', 'Defense', functions.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))))
    with patch.object(init, 'database_capture', str(recent_db)):
        assert functions._recent_saved_defense_victory(functions._defense_name_key('TestPlayer'))
        assert not functions._recent_saved_defense_victory(functions._defense_name_key('OtherPlayer'))

# Exercise actual isolated capture, mode counters and online outbox together.
# These scenarios model an explicitly authorized character, not an implicit
# installation-wide permission. All tables are in each temporary fixture.
def allow_fixture_character(path):
    from application import character_consent
    ident = 'a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
        db.execute('INSERT INTO tracker_characters VALUES (?)', (ident,))
        db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT)')
        db.execute('INSERT INTO tracker_character_selection VALUES (1,?)', (ident,))
        db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, phase TEXT)')
        db.execute("INSERT INTO leaderboard_character_protocol VALUES (1,'pending')")
        character_consent.set_decision(db, ident, True)

with tempfile.TemporaryDirectory() as temporary:
    tmp = Path(temporary)
    captures_db, user_db, settings_db = tmp / 'captures.db', tmp / 'user.db', tmp / 'settings.db'
    with closing(sqlite3.connect(captures_db)) as db, db:
        db.execute('CREATE TABLE tabel_captures(id INTEGER PRIMARY KEY, name BLOB, victory BLOB, defeat BLOB, egality BLOB, time BLOB, date BLOB, mode BLOB, base64 BLOB)')
        db.execute('CREATE TABLE capture_steam_names(id INTEGER, steam_name BLOB)')
        db.execute('CREATE TABLE tracker_first_game_event(id INTEGER PRIMARY KEY)')
        db.execute('CREATE TABLE tracker_onboarding(id INTEGER PRIMARY KEY, first_capture INTEGER)')
    with closing(sqlite3.connect(settings_db)) as db, db:
        db.execute('CREATE TABLE online_leaderboard(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
        db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')
    allow_fixture_character(user_db)
    with patch.object(init, 'database_capture', str(captures_db)), \
         patch.object(mode_stats, 'DATABASE', str(user_db)), \
         patch.object(mode_stats, 'database_setting', str(settings_db)), \
         patch.object(functions, 'captures_stats', []), \
         patch.object(functions, 'session_summary', functions.SessionSummary()), \
         patch.object(functions, 'fight', False), patch.object(functions, 'invasion_phase', None), \
         patch.object(functions, 'emit_tracking_event'):
        functions.recent_defense_victories.clear()
        item = {'name':'SavedInvader', 'role':'invader', 'event':'died', 'relation':'unknown', 'mode':'Unknown'}
        assert functions._untracked_defense_victory(item, str(image_path))
        assert not functions._untracked_defense_victory(item, str(image_path))
        functions.recent_defense_victories.clear()
        assert not functions._untracked_defense_victory(item, str(image_path))
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats FROM mode_stats WHERE mode='Defense'").fetchone() == (1, 1)
            rows = db.execute('SELECT match_id,kind FROM leaderboard_event_outbox ORDER BY rowid').fetchall()
            assert rows[0][0] == rows[1][0]
            assert [secur.decrypt_value(row[1]).decode() for row in rows] == ['start', 'victory']
        with closing(sqlite3.connect(captures_db)) as db:
            row = db.execute('SELECT name,time,mode FROM tabel_captures').fetchone()
            assert [secur.decrypt_value(value).decode() for value in row] == ['SavedInvader', '—', 'Defense']
        assert functions.session_summary.snapshot()['victories'] == 1

# Several invaders can be defeated while the first one is still present.
# Exercise real isolated captures, Defense counters, session state and the
# leaderboard outbox, including duplicate/reordered OCR and non-invaders.
with tempfile.TemporaryDirectory() as temporary:
    tmp = Path(temporary)
    captures_db, user_db, settings_db = tmp / 'captures.db', tmp / 'user.db', tmp / 'settings.db'
    with closing(sqlite3.connect(captures_db)) as db, db:
        db.execute('CREATE TABLE tabel_captures(id INTEGER PRIMARY KEY, name BLOB, victory BLOB, defeat BLOB, egality BLOB, time BLOB, date BLOB, mode BLOB, base64 BLOB)')
        db.execute('CREATE TABLE capture_steam_names(id INTEGER, steam_name BLOB)')
        db.execute('CREATE TABLE tracker_first_game_event(id INTEGER PRIMARY KEY)')
        db.execute('CREATE TABLE tracker_onboarding(id INTEGER PRIMARY KEY, first_capture INTEGER)')
    with closing(sqlite3.connect(settings_db)) as db, db:
        db.execute('CREATE TABLE online_leaderboard(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
        db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')
    allow_fixture_character(user_db)
    with ExitStack() as patches:
        for change in (
            patch.object(init, 'database_capture', str(captures_db)),
            patch.object(player_sightings, 'database_capture', str(captures_db)),
            patch.object(mode_stats, 'DATABASE', str(user_db)),
            patch.object(mode_stats, 'database_setting', str(settings_db)),
            patch.object(functions, 'captures_stats', []),
            patch.object(functions, 'session_summary', functions.SessionSummary()),
            patch.object(functions, 'recent_defense_victories', {}),
            patch.object(functions, 'recent_defense_reentries', {}),
            patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()),
            patch.object(functions, 'fight', False), patch.object(functions, 'run_monitor', False),
            patch.object(functions, 'mode_select', 'Arena'), patch.object(functions, 'mode_detected', False),
            patch.object(functions, 'invasion_phase', None), patch.object(functions, 'opponent_name', ''),
            patch.object(functions, 'game_locale', 'frafr'), patch.object(functions, 'langue_select', 'fra'),
            patch.object(functions, 'path_start_fight', str(tmp / 'start.jpg')),
            patch.object(functions, '_begin_pvp_encounter'), patch.object(functions, '_seal_pvp_participant', return_value=''),
            patch.object(functions, 'emit_tracking_event'),
            patch.object(functions.cv2, 'imread', return_value=frame), patch.object(functions.cv2, 'imwrite', return_value=True),
        ):
            patches.enter_context(change)
        def observe_french(message):
            for _ in range(3):
                functions.process_game_text(message, str(image_path), frame, message)

        observe_french('Le Réfractaire Alpha a envahi votre monde !')
        assert functions.fight and functions.mode_select == 'Defense' and functions.opponent_name == 'Alpha'
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats,abandon FROM mode_stats WHERE mode='Defense'").fetchone() == (0, 1, 0)
            primary = db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Defense'").fetchone()[0]
            assert primary

        observe_french('Le Réfractaire Bravo a envahi votre monde !')
        observe_french('Le Réfractaire Bravo a péri.')
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats,abandon FROM mode_stats WHERE mode='Defense'").fetchone() == (1, 2, 0)
            assert db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Defense'").fetchone()[0] == primary
        assert functions.fight and functions.opponent_name == 'Alpha'
        assert functions.session_summary.snapshot()['victories'] == 1

        # An allied hunter and summoned ally are not invading opponents.
        observe_french('Le Chasseur Helper est mort.')
        observe_french('Le Doigt crochu Friend est mort.')
        observe_french('Le Doigt sanglant Charlie a envahi votre monde !')
        observe_french('Le Doigt sanglant Charlie est mort.')
        # A previously read death may reappear after a different notification.
        observe_french('Le Réfractaire Bravo a péri.')
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats,abandon FROM mode_stats WHERE mode='Defense'").fetchone() == (2, 3, 0)
            assert db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Defense'").fetchone()[0] == primary
        assert functions.fight and functions.opponent_name == 'Alpha'
        assert functions.session_summary.snapshot()['victories'] == 2

        # The same invader can genuinely return and be defeated again before
        # 45 seconds have elapsed; repeated OCR frames must still count once.
        observe_french('Le Réfractaire Bravo a envahi votre monde !')
        observe_french('Le Réfractaire Bravo a péri.')
        observe_french('Le Réfractaire Bravo a péri.')
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats,abandon FROM mode_stats WHERE mode='Defense'").fetchone() == (3, 4, 0)
            assert db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Defense'").fetchone()[0] == primary
        assert functions.fight and functions.opponent_name == 'Alpha'
        assert functions.session_summary.snapshot()['victories'] == 3

        observe_french('Le Réfractaire Alpha a péri.')
        observe_french('Le Réfractaire Alpha a péri.')
        assert not functions.fight
        with closing(sqlite3.connect(user_db)) as db:
            assert db.execute("SELECT victory,combats,abandon FROM mode_stats WHERE mode='Defense'").fetchone() == (4, 4, 0)
            assert db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Defense'").fetchone()[0] is None
            outbox = [(match, secur.decrypt_value(kind).decode()) for match, kind in db.execute('SELECT match_id,kind FROM leaderboard_event_outbox ORDER BY rowid')]
        assert [kind for _, kind in outbox] == ['start', 'defense_extra_victory', 'defense_extra_victory', 'defense_extra_victory', 'victory']
        assert outbox[0][0] == outbox[-1][0] == primary
        assert outbox[1][0] != primary
        assert outbox[2][0] not in (primary, outbox[1][0])
        assert outbox[3][0] not in (primary, outbox[1][0], outbox[2][0])
        with closing(sqlite3.connect(captures_db)) as db:
            captures = [secur.decrypt_value(row[0]).decode() for row in db.execute('SELECT name FROM tabel_captures ORDER BY id')]
        assert captures == ['Bravo', 'Charlie', 'Bravo', 'Alpha'], captures
        assert functions.session_summary.snapshot()['victories'] == 4

# Arena captures retain the start frame and keep an optional, explicitly
# separate Steam name. Exercise real participant disambiguation with fake peers;
# the capture, scoring, Steam history and image writes remain isolated/mocked.
arena_start_image = Path(os.environ['APPDATA']) / 'isolated-arena-start.jpg'
arena_start_image.write_bytes(b'frame from beginning of duel')
result_image = image_path.read_bytes()
start_image = arena_start_image.read_bytes()
assert start_image != result_image
one_peer = {'id':'76561198000000001', 'name':'SteamTestPlayer'}
other_peer = {'id':'76561198000000002', 'name':'OtherSteamPlayer'}
id_only_peer = {'id':'76561198000000003'}
arena_cases = [
    ('victory', 1, [one_peer], 'SteamTestPlayer', (1, 0, 0)),
    ('defeat', 9, [], '', (0, 1, 0)),
    ('draw', 15, [one_peer, other_peer], '', (0, 0, 1)),
    ('id-only', 1, [id_only_peer], '', (1, 0, 0)),
    ('late-peer', 1, [one_peer], 'SteamTestPlayer', (1, 0, 0)),
    ('steam-unavailable', 1, [one_peer], '', (1, 0, 0)),
]
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'emit_tracking_event', return_value=123), \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions, 'captures', []), \
     patch.object(functions, 'path_start_fight', str(arena_start_image)), \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.steam_history, '_known', {}), \
     patch.object(functions.steam_history, '_arena', None), \
     patch.object(functions.steam_history, 'record_detection', side_effect=count(100)), \
     patch.object(functions.steam_history, 'update_detection', return_value=True) as steam_update, \
     patch.object(functions.cv2, 'imread', return_value=frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True):
    for label, outcome_index, peers, expected_steam, expected_result in arena_cases:
        functions.steam_history._known.clear()
        functions.steam_history._arena = None
        functions.steam_history.observe('active', peers, 'Arena')
        initial_id = functions.steam_history._known[one_peer['id']]['id'] if one_peer in peers else None
        functions.game_locale = 'frafr'
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.invasion_return_pending = None
        functions.stape = 1
        score.reset_mock(); capture.reset_mock(); steam_update.reset_mock(); functions.captures_stats.clear()
        original_seal = functions.steam_history.seal_arena_participant
        def seal_then_arrival():
            result = original_seal()
            functions.steam_history.observe('active', [one_peer, other_peer], 'Arena')
            return result
        if label == 'steam-unavailable':
            seal = patch.object(functions.steam_history, 'seal_arena_participant', side_effect=RuntimeError('Steam unavailable'))
        elif label == 'late-peer':
            seal = patch.object(functions.steam_history, 'seal_arena_participant', side_effect=seal_then_arrival)
        else:
            seal = nullcontext()
        with seal, patch.object(functions.time, 'time', return_value=300) as clock:
            functions.process_game_text(functions.detect_text_active[0], str(image_path), frame)
            assert functions.fight and functions.mode_select == 'Arena', label
            clock.return_value = 310
            for _ in range(2):
                functions.process_game_text(functions.detect_text_active[outcome_index], str(image_path), frame)
        assert not functions.fight and score.call_count == 2 and capture.call_count == 1, label
        args, kwargs = capture.call_args
        assert args[0] == '' and args[1:4] == expected_result and args[6] == 'Arena', label
        assert base64.b64decode(args[7]) == start_image, label
        assert kwargs.get('steam_name', '') == expected_steam, (label, kwargs)
        recent = client.get('/capture').get_json()
        assert base64.b64decode(recent['datas']) == start_image, label
        assert recent['mode'] == 'Arena' and recent['opponent'] == '', label
        assert recent.get('steam_name', '') == expected_steam, label
        if label == 'late-peer':
            assert steam_update.call_count == 1 and steam_update.call_args.args[0] == initial_id, (label, steam_update.call_args_list)
arena_start_image.unlink()

# Arena screenshots must contain the entire frame seen at the beginning of
# the duel, rather than a cropped section or the later result frame. Use real
# JPEG reads/writes in the private image directory so cropping is observable.
arena_source = test_images / 'arena-full-frame-source.jpg'
arena_start = test_images / 'arena-full-frame-start.jpg'
arena_finish = test_images / 'arena-full-frame-finish.jpg'
full_start_frame = np.empty((80, 120, 3), dtype=np.uint8)
full_start_frame[:] = (0, 0, 220)
full_start_frame[40:, 60:] = (0, 220, 0)
full_result_frame = np.full((80, 120, 3), (220, 0, 0), dtype=np.uint8)
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'emit_tracking_event', return_value=123), \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions, 'captures', []), \
     patch.object(functions, 'path_start_fight', str(arena_start)), \
     patch.object(functions, 'path_finish_fight', str(arena_finish)), \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.steam_history, 'begin_arena'), \
     patch.object(functions.steam_history, 'seal_arena_participant', return_value=''), \
     patch.object(functions.steam_history, 'finish_arena', return_value=False):
    for label, outcome_index, expected_result in [
        ('victory', 1, (1, 0, 0)),
        ('defeat', 9, (0, 1, 0)),
        ('draw', 15, (0, 0, 1)),
    ]:
        assert functions.cv2.imwrite(str(arena_source), full_start_frame)
        functions.game_locale = 'frafr'
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.invasion_return_pending = None
        functions.stape = 1
        score.reset_mock(); capture.reset_mock(); functions.captures_stats.clear()
        with patch.object(functions.time, 'time', return_value=400) as clock:
            functions.process_game_text(functions.detect_text_fr[0], str(arena_source), full_start_frame)
            assert functions.fight, label
            assert functions.cv2.imwrite(str(arena_source), full_result_frame)
            clock.return_value = 410
            functions.process_game_text(functions.detect_text_fr[outcome_index], str(arena_source), full_result_frame)
        assert capture.call_count == 1 and capture.call_args.args[1:4] == expected_result, label
        stored = base64.b64decode(capture.call_args.args[7])
        decoded = functions.cv2.imdecode(np.frombuffer(stored, dtype=np.uint8), functions.cv2.IMREAD_COLOR)
        assert decoded.shape == full_start_frame.shape, (label, decoded.shape)
        assert np.max(np.abs(decoded[15, 15].astype(int) - full_start_frame[15, 15])) < 25, label
        assert np.max(np.abs(decoded[65, 105].astype(int) - full_start_frame[65, 105])) < 25, label
        assert base64.b64decode(client.get('/capture').get_json()['datas']) == stored, label

# Victory notifications use game names first and a unique Steam profile only
# as a fallback. Inspect the public event queue and isolated history rather
# than only the implementation's calls; no real Steam or game is involved.
game_name = 'Ocr<Name>, & Hero'
steam_name = 'Steam<Name>, & Hero'
named_peer = {'id':'76561198000000011', 'name':steam_name}
second_peer = {'id':'76561198000000012', 'name':'AnotherSteam'}
victory_cases = [
    ('arena-steam', 'Arena', 'fra', [named_peer], 'contre', steam_name, 'win'),
    ('arena-none', 'Arena', 'fra', [], '', '', 'win'),
    ('arena-ambiguous', 'Arena', 'fra', [named_peer, second_peer], '', '', 'win'),
    ('arena-defeat', 'Arena', 'fra', [named_peer], 'contre', steam_name, 'loss'),
    ('arena-draw', 'Arena', 'fra', [named_peer], 'égalité avec', steam_name, 'draw'),
    ('arena-draw-unknown', 'Arena', 'fra', [], '', '', 'draw'),
    ('arena-draw-ambiguous', 'Arena', 'fra', [named_peer, second_peer], '', '', 'draw'),
    ('invasion-game', 'Invasion', 'fra', [named_peer], 'contre', game_name, 'win'),
    ('invasion-loss', 'Invasion', 'fra', [named_peer], 'contre', game_name, 'loss'),
    ('invasion-steam', 'Invasion', 'fra', [named_peer], 'contre', steam_name, 'win'),
    ('invasion-no-peer', 'Invasion', 'fra', [], '', '', 'win'),
    ('invasion-id-only', 'Invasion', 'fra', [id_only_peer], '', '', 'win'),
    ('invasion-ambiguous', 'Invasion', 'fra', [named_peer, second_peer], '', '', 'win'),
    ('invasion-peer-joins', 'Invasion', 'fra', [named_peer], '', '', 'win'),
    ('invasion-peer-leaves', 'Invasion', 'fra', [named_peer], 'contre', steam_name, 'win'),
    ('invasion-ambiguous-then-leaves', 'Invasion', 'fra', [named_peer], '', '', 'win'),
    ('defense-game', 'Defense', 'fra', [named_peer], 'contre', game_name, 'win'),
    ('defense-loss', 'Defense', 'fra', [named_peer], 'contre', game_name, 'loss'),
    ('arena-english', 'Arena', 'eng', [named_peer], 'defeated', steam_name, 'win'),
]
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'add_capture') as capture, \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions, 'array_stats', dict(functions.array_stats)), \
     patch.object(functions, 'tampo_text', ''), \
     patch.object(functions, 'path_start_fight', str(image_path)), \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.steam_history, '_known', {}), \
     patch.object(functions.steam_history, '_arena', None), \
     patch.object(functions.steam_history, '_pvp_encounter', None), \
     patch.object(functions.steam_history, 'record_detection', side_effect=count(1000)), \
     patch.object(functions.steam_history, 'update_detection', return_value=True), \
     patch.object(functions.cv2, 'imread', return_value=frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True):
    for label, combat_mode, language, peers, expected_label, expected_name, outcome in victory_cases:
        functions.steam_history._known.clear()
        functions.steam_history._arena = None
        functions.steam_history._pvp_encounter = None
        functions.steam_history.observe('active', peers, combat_mode)
        functions.game_locale = 'engus' if language == 'eng' else 'frafr'
        functions.langue_select = language
        functions.detect_text_active = functions.detect_text_en if language == 'eng' else functions.detect_text_fr
        functions.detect_mod_active = functions.detect_mod_en if language == 'eng' else functions.detect_mod_fr
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.invasion_return_pending = None
        functions.recent_invasion_no_result = None
        functions.stape = 1
        functions.array_stats['text'] = ''
        functions.tampo_text = ''
        score.reset_mock(); capture.reset_mock(); functions.captures_stats.clear()
        if combat_mode == 'Arena':
            start_text = functions.detect_text_active[0]
            result_text = functions.detect_text_active[9 if outcome == 'loss' else 15 if outcome == 'draw' else 1]
        elif combat_mode == 'Invasion':
            host = game_name if label in ('invasion-game', 'invasion-loss') else ' '
            start_text = "Invasion d'un autre monde.\nTerrassez " + host + ', Hôte des Doigts !'
            result_text = ('Vous avez péri.\nRetour dans votre monde.' if outcome == 'loss' else
                           'Hôte des Doigts vaincu.\nRetour dans votre monde.')
        else:
            start_text = 'Le Doigt sanglant ' + game_name + ' a envahi votre monde !'
            result_text = 'Vous avez péri.' if outcome == 'loss' else 'Le Doigt sanglant ' + game_name + ' est mort.'
        with patch.object(functions.time, 'time', return_value=400) as clock:
            functions.process_game_text(start_text, str(image_path), frame, start_text)
            assert functions.fight and functions.mode_select == combat_mode, label
            if label == 'invasion-peer-joins':
                functions.steam_history.observe('active', [named_peer, second_peer], combat_mode)
            if label == 'invasion-peer-leaves':
                functions.steam_history.observe('active', [], combat_mode)
            if label == 'invasion-ambiguous-then-leaves':
                functions.steam_history.observe('active', [named_peer, second_peer], combat_mode)
                functions.steam_history.observe('active', [named_peer], combat_mode)
            clock.return_value = 410
            for _ in range(2):
                functions.process_game_text(result_text, str(image_path), frame, result_text)
        assert not functions.fight and capture.call_count == 1 and score.call_count == 2, label
        queue = client.get('/interval').get_json()['datas']['text']
        if expected_name:
            encoded = html.escape(expected_name, quote=False).replace(',', '&#44;')
            fragment = expected_label + ' ' + encoded
            assert queue.count('combat-result-text') == 1 and fragment in queue, (label, queue)
            assert 'victory-opponent-detail' not in queue and 'Profil Steam :' not in queue, (label, queue)
            assert expected_name not in queue and '<Name>' not in queue, (label, queue)
            events = client.get('/detection-history', query_string={'mode':combat_mode}).get_json()['events']
            matching = [entry for entry in events if expected_label + ' ' + expected_name in entry['message']]
            assert matching, label
            assert matching[0]['metadata'] == {'opponent': expected_name, 'opponent_source': 'game' if expected_name == game_name else 'steam', 'outcome': {'win':'victory', 'loss':'defeat', 'draw':'draw'}[outcome]}, label
        else:
            assert 'combat-result-text' not in queue and 'victory-opponent-detail' not in queue, (label, queue)
functions.detect_text_active = functions.detect_text_fr
functions.detect_mod_active = functions.detect_mod_fr

# Every translated sentence must preserve the result marker used by live
# capture detection and safely include the participant in the same sentence.
with patch.object(functions, 'array_stats', dict(functions.array_stats)), \
     patch.object(functions, 'record_detection', return_value=1):
    for language, pack in functions.ui_packs().items():
        for outcome, idx in (('victory', 8), ('defeat', 9), ('draw', 12)):
            functions.langue_select = language
            functions.array_stats['text'] = ''
            functions.emit_tracking_event('result<br> Time: 17 s', opponent='A<B>, C', opponent_source='steam', outcome=outcome)
            queue = functions.array_stats['text']
            assert pack['counter'][idx] in queue, (language, outcome)
            assert 'A&lt;B&gt;&#44; C' in queue and '<B>' not in queue, (language, outcome)
            assert 'combat-result-text' in queue and 'Time: 17 s' in queue, (language, outcome)
            assert '{opponent}' not in queue, (language, outcome)

# Preserve the recognized game notification after it disappears from the frame.
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'emit_tracking_event', return_value=123) as event, \
     patch.object(functions, 'add_capture'), \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.cv2, 'imread', return_value=frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True), \
     patch.object(functions, 'correct_invasion_no_result', return_value=True) as correct:
    for locale, entries in game_messages().items():
        functions.game_locale = locale
        functions.fight = False
        functions.mode_select = 'Arena'
        functions.mode_detected = False
        functions.invasion_phase = None
        functions.invasion_return_pending = None
        functions.invasion_return_message = None
        functions.recent_invasion_no_result = None
        score.reset_mock(); event.reset_mock(); correct.reset_mock()
        start = entries['2601200'].replace('<?hostName?>', 'TestPlayer')
        goal = entries['2661210']
        with patch.object(functions.time, 'monotonic', return_value=100) as clock:
            functions.process_game_text(start, str(image_path), frame, start)
            functions.process_game_text(goal, str(image_path), frame, goal)
            assert functions.fight, locale
            clock.return_value = 105
            functions.process_game_text('', str(image_path), frame, '')
        assert not functions.fight and score.call_count == 2, locale
        assert score.call_args.args[4] == 1, locale
        shown = event.call_args.args[0]
        assert shown.startswith('<!--invasion-no-result-->'), (locale, shown)
        assert event.call_args.kwargs.get('unexpected', False) is False, locale
        display_goal = functions.localize_return_notice(goal, functions.langue_select, source_locale=locale)
        assert functions.message_text(shown) == display_goal, (locale, shown, display_goal)
        with patch.object(functions.time, 'monotonic', return_value=110):
            functions.handle_invasion('Une erreur de connexion est survenue.', str(image_path), frame)
        assert correct.call_args.args[1] == display_goal, locale

# Thai game-font glyphs are converted for both the live event and persistent
# history, without changing the catalog used for OCR.
thai_goal = game_messages()['thath']['2661210']
thai_display = functions.display_game_text(thai_goal)
assert thai_goal != thai_display
with patch.object(functions, 'apply_score'), \
     patch.object(functions, 'array_stats', dict(functions.array_stats, text='')), \
     patch.object(functions, 'tampo_text', ''), \
     patch.object(functions, 'game_locale', 'thath'), \
     patch.object(functions, 'langue_select', 'tha'), \
     patch.object(functions, 'fight', True), \
     patch.object(functions, 'mode_select', 'Invasion'), \
     patch.object(functions, 'mode_detected', True), \
     patch.object(functions, 'invasion_return_pending', 100), \
     patch.object(functions, 'invasion_return_message', thai_goal), \
     patch.object(functions, 'time_start', 90), \
     patch.object(functions.time, 'monotonic', return_value=105):
    functions.handle_invasion('', str(image_path), frame)
    assert tracker_overlay_event.snapshot()['kind'] == 'default'
    assert functions.tracking_events[-1][1].startswith('<!--invasion-no-result-->')
    assert '<!--unexpected-end-->' not in functions.tracking_events[-1][1]
    visible = client.get('/interval').get_json()['datas']['text']
    assert functions.message_text(visible) == thai_display
    recent = client.get('/detection-history?mode=Invasion').get_json()['events']
    assert any(entry['message'] == thai_display for entry in recent)
    assert game_messages()['thath']['2661210'] == thai_goal

functions.fight = False
functions.mode_select = 'Defense'
functions.mode_detected = True
functions.invasion_phase = None
functions.game_locale = 'frafr'
functions.langue_select = 'fra'
functions.ally_summon_failure_last_seen = None
functions.invasion_search_visibility.reset()
with patch.object(functions, 'apply_score') as score, \
     patch.object(functions, 'record_detection', wraps=functions.record_detection) as record, \
     patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
     patch.object(functions.time, 'monotonic') as clock:
    for now, text in [(100, "Impossible d'invoquer l'allié."),
                      (101, "Impossible d'invoquer l'allié."),
                      (102, "Impossible d'invoquer l'allié.\nDélai expiré."),
                      (112, "Impossible d'invoquer l'allié.")]:
        clock.return_value = now
        functions.process_game_text(text, str(image_path), frame)
    assert record.call_count == 2 and score.call_count == 0 and not functions.fight
    recent = client.get('/detection-history?mode=Defense').get_json()['events']
    assert sum(event['message'] == "Impossible d'invoquer l'allié." for event in recent) >= 2
image_path.unlink()
before = init.load_user()
init.create_tables()
assert init.load_user() == before and init.get_capture_page(10, 1)[2][0] == 3
missing_settings = Path(os.environ['APPDATA']) / 'isolated-missing-settings.db'
with patch.object(init, 'database_setting', str(missing_settings)):
    try:
        init.create_tables()
        with closing(sqlite3.connect(missing_settings)) as db:
            assert db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='table_setting'").fetchone()[0] == 1
    finally:
        missing_settings.unlink(missing_ok=True)

# A capture is only written after confirming its one-time token, in isolated APPDATA.
before_profile = init.load_user()[0]
fake_profile = {'name':'勇者', 'level':150, 'avatar':'image-test'}
with patch.object(functions.capture_display, 'capture_profile_frame', side_effect=[None, 'image']), \
     patch.object(functions.profile_capture, 'read', return_value=fake_profile) as reader:
    assert client.post('/profile-capture', data={'action':'read'}).get_json() == {'request':'waiting'}
    reader.assert_not_called()
    captured = client.post('/profile-capture', data={'action':'read'}).get_json()
    assert reader.call_args.kwargs['expected_name'] is None
    assert captured['profile'] == fake_profile and init.load_user()[0] == before_profile
    assert client.post('/profile-capture', data={'action':'save','token':'invalid'}).status_code == 400
    assert init.load_user()[0] == before_profile
    assert client.post('/profile-capture', data={'action':'save','token':captured['token']}).status_code == 200
    assert client.post('/profile-capture', data={'action':'save','token':captured['token']}).status_code == 400
    saved_user = init.load_user()[0]
    assert saved_user[1] == '勇者' and saved_user[6] == 'image-test' and saved_user[19] == '150'

# A confirmed profile capture belongs only to the selected character. Use a
# separate copied database so later tests and the original profile stay intact.
from application import character_profiles
from application.elden_save_reader import CharacterSummary, SaveSummary
avatar_database = Path(os.environ['APPDATA']) / 'isolated-character-avatar.db'
with closing(sqlite3.connect(init.database_user)) as original, closing(sqlite3.connect(avatar_database)) as copied:
    original.backup(copied)
    # The previous capture test uses an intentionally fake image and a
    # different name. This independent fixture represents the selected
    # character's legacy profile and has no historical avatar.
    with copied:
        copied.execute('UPDATE tabel_user SET name=?,base64=? WHERE id=1',
                       (secur.encrypt_value('Test Avatar'), secur.encrypt_value('')))
fake_save = SaveSummary(76561197960265730, (CharacterSummary(0, 'Test Avatar', 150, 'samurai', 100),
                                           CharacterSummary(1, 'Autre personnage', 80, 'hero', 100)))
# Existing totals in this disposable copy are associated explicitly.
first_id = character_profiles.select(avatar_database, fake_save, 0, associate_legacy=True)
avatar_out = BytesIO()
Image.new('RGB', (3, 3), (60, 70, 80)).save(avatar_out, format='JPEG')
encoded_avatar = base64.b64encode(avatar_out.getvalue()).decode('ascii')
correct_profile = {'name':'Test Avatar', 'level':150, 'avatar':encoded_avatar}
with patch.object(init, 'database_user', str(avatar_database)), \
     patch.object(functions.capture_display, 'capture_profile_frame', return_value='image'), \
     patch.object(functions, 'game_locale', 'jpnjp'), \
     patch.object(functions.profile_capture, 'read', return_value={**correct_profile, 'name':'Autre personnage'}) as reader:
    original_profile = init.load_user()[0]
    mismatch = client.post('/profile-capture', data={'action':'read'}).get_json()
    reader.assert_called_once_with('image', 'jpn', expected_name='Test Avatar')
    response = client.post('/profile-capture', data={'action':'save', 'token':mismatch['token']})
    assert response.status_code == 409 and response.get_json()['reason'] == 'captured_character_mismatch'
    assert init.load_user()[0] == original_profile
    with closing(sqlite3.connect(avatar_database)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_avatars'").fetchone()
    reader.return_value = correct_profile
    stale = client.post('/profile-capture', data={'action':'read'}).get_json()
    second_id = character_profiles.select(avatar_database, fake_save, 1)
    response = client.post('/profile-capture', data={'action':'save', 'token':stale['token']})
    assert response.status_code == 409 and response.get_json()['reason'] == 'character_selection_changed'
    character_profiles.select(avatar_database, fake_save, 0, existing_id=first_id)
    accepted = client.post('/profile-capture', data={'action':'read'}).get_json()
    assert client.post('/profile-capture', data={'action':'save', 'token':accepted['token']}).status_code == 200
    assert client.post('/profile-capture', data={'action':'save', 'token':accepted['token']}).status_code == 400
    assert init.load_user()[0] == original_profile
    # Re-selecting and refreshing the character rewrites metadata but must not
    # lose its capture or show it for another character.
    character_profiles.select(avatar_database, fake_save, 0, existing_id=first_id)
    with closing(sqlite3.connect(avatar_database)) as db:
        assert character_profiles.avatar_for(db, first_id) == encoded_avatar
        assert character_profiles.avatar_for(db, second_id) == ''
        raw = db.execute('SELECT avatar FROM tracker_character_avatars WHERE character_id=?', (first_id,)).fetchone()[0]
        assert encoded_avatar.encode('ascii') not in raw
    assert client.post('/monitor_user', data={'mode':'img_avatar'}).status_code == 409
# The containing temporary APPDATA is removed after this test process exits.

# Archive, purge and restore only the isolated history; capture and user data survive.
from application import detection_history, steam_history
before_user = init.load_user()
before_captures = init.get_capture_page(10, 1)
first_id = detection_history.record_detection('Événement de test', 'Arena')
steam_id = detection_history.record_detection('Joueur Steam rencontré : Test', 'Arena', 'steam_encounter',
                                               {'id':'76561198000000000','name':'Test','ip':'192.0.2.1','relay':False})
initial = client.get('/history-storage').get_json()
assert initial['history']['events'] > 1 and initial['history']['bytes'] > 0
with patch.object(functions, 'run_monitor', True):
    assert client.post('/history-archives').status_code == 409
    assert client.post('/history-purge').status_code == 409
assert functions.monitor_lock.acquire(blocking=False)
try:
    assert client.post('/history-purge').status_code == 409
finally:
    functions.monitor_lock.release()
with closing(detection_history._connect()) as db:
    db.execute("CREATE TRIGGER reject_history_delete BEFORE DELETE ON detection_history BEGIN SELECT RAISE(ABORT, 'blocked'); END")
    db.commit()
assert client.post('/history-archives').status_code == 500
assert client.get('/history-storage').get_json()['history']['events'] == initial['history']['events']
assert client.get('/history-storage').get_json()['archives'] == []
with closing(detection_history._connect()) as db:
    db.execute('DROP TRIGGER reject_history_delete')
    db.commit()
archived = client.post('/history-archives').get_json()
assert archived['request'] == 'success' and archived['archived'] == initial['history']['events']
status = client.get('/history-storage').get_json()
assert status['history']['events'] == 0 and len(status['archives']) == 1
archive_id = status['archives'][0]['id']
with closing(detection_history._connect()) as db:
    saved = db.execute('SELECT message,metadata FROM history_archive_events WHERE archive_id=? AND original_id=?', (archive_id,steam_id)).fetchone()
    assert saved and b'192.0.2.1' not in saved[1] and b'Test' not in saved[0]
assert detection_history.read_steam_history() == []
new_id = detection_history.record_detection('Nouvel événement', 'Invasion')
assert new_id > steam_id
# Simulate an old archive containing an IP, then run the one-time privacy migration.
from application.secur import encrypt_value, decrypt_value
import json
with closing(detection_history._connect()) as db:
    legacy = {'id':'76561198000000000', 'name':'Test', 'ip':'8.8.8.8', 'relay':False}
    db.execute('UPDATE history_archive_events SET metadata=? WHERE archive_id=? AND original_id=?',
               (encrypt_value(json.dumps(legacy)), archive_id, steam_id))
    db.execute("UPDATE detection_history SET kind='steam_encounter',metadata=? WHERE id=?", (encrypt_value(json.dumps(legacy)), new_id))
    db.execute("DELETE FROM detection_history_migrations WHERE name='steam_country_without_ip_v1'")
    db.commit()
with patch.object(detection_history, 'country_code', return_value='US'):
    with closing(detection_history._connect()) as db:
        encrypted = db.execute('SELECT metadata FROM history_archive_events WHERE archive_id=? AND original_id=?', (archive_id, steam_id)).fetchone()[0]
        migrated = json.loads(decrypt_value(encrypted).decode('utf-8'))
        active = json.loads(decrypt_value(db.execute('SELECT metadata FROM detection_history WHERE id=?', (new_id,)).fetchone()[0]).decode('utf-8'))
assert active['country_code'] == 'US' and 'ip' not in active
assert migrated['country_code'] == 'US' and 'ip' not in migrated and 'relay' not in migrated
restored = client.post(f'/history-archives/{archive_id}/restore').get_json()
assert restored['restored'] == initial['history']['events']
assert client.post(f'/history-archives/{archive_id}/restore').get_json()['restored'] == 0
assert all(item['steam']['country_code'] == 'US' and 'ip' not in item['steam'] for item in detection_history.read_steam_history())
assert client.post('/history-archives/999999/restore').status_code == 404
assert client.post('/history-purge').get_json()['removed'] == initial['history']['events'] + 1
assert client.get('/history-storage').get_json()['history']['events'] == 0
assert client.post(f'/history-archives/{archive_id}/restore').get_json()['restored'] == initial['history']['events']
assert detection_history.record_detection('Après restauration', 'Arena') > new_id
with ThreadPoolExecutor(max_workers=4) as executor:
    ids = list(executor.map(lambda i: detection_history.record_detection('Concurrent ' + str(i), 'Arena'), range(12)))
assert len(set(ids)) == 12 and min(ids) > new_id
assert init.load_user() == before_user and init.get_capture_page(10, 1) == before_captures

# A hunter completing their objective is a departure observation, not a PvP
# result for this tracker. Exercise both OCR readings, persistence, the live
# overlay role, and the history on the isolated application database.
from application.locale_catalog import messages as game_messages
for hunter_mode, detected, in_fight, hunter_relation, hunter_name, hunter_language, ui_language in (
        ('Defense', True, True, 'ally', 'ObjectiveHunterDefense', 'frafr', 'fra'),
        ('Invasion', True, True, 'opponent', 'ObjectiveHunterInvasion', 'frafr', 'fra'),
        ('Invasion', True, True, 'opponent', 'ObjectiveHunterEnglish', 'engus', 'eng'),
        ('Defense', True, True, 'ally', 'ObjectiveHunter, & Co', 'engus', 'fra'),
        ('Defense', True, True, 'ally', 'ObjectiveHunterFrenchGame', 'frafr', 'eng'),
        ('Arena', False, False, 'unknown', 'ObjectiveHunterUnknown', 'frafr', 'fra')):
    hunter_peer = {'id': '76561198000000888', 'name': hunter_name, 'ping': 50}
    hunter_roles = type(functions.overlay_peer_roles)()
    hunter_roles.update_peers('active', [hunter_peer])
    hunter_roles.observe({'name': hunter_name, 'role': 'hunter', 'event': 'joined'})
    assert hunter_roles.annotate([hunter_peer])[0]['role'] == 'hunter'
    hunter_notice = game_messages()[hunter_language]['2610304'].replace('<?leaveName?>', hunter_name)
    ui_game_language = 'frafr' if ui_language == 'fra' else 'engus'
    expected_message = game_messages()[ui_game_language]['2610304'].replace('<?leaveName?>', hunter_name)
    expected_html = html.escape(expected_message, quote=False).replace('\n', '<br>').replace(',', '&#44;')
    expected_overlay = '\n'.join(' '.join(line.split()) for line in expected_message.splitlines() if line.strip())
    expected_mode = hunter_mode if detected and in_fight else 'Unknown'
    with closing(mode_stats._connect()) as db:
        scores_before = db.execute('SELECT * FROM mode_stats ORDER BY mode').fetchall()
    with patch.object(functions, 'overlay_peer_roles', hunter_roles), \
         patch.object(functions, 'sighting_tracker', player_sightings.SightingTracker()), \
         patch.object(functions, 'run_monitor', True), patch.object(functions, 'fight', in_fight), \
         patch.object(functions, 'mode_select', hunter_mode), patch.object(functions, 'mode_detected', detected), \
         patch.object(functions, 'game_locale', hunter_language), patch.object(functions, 'langue_select', ui_language), \
         patch.object(functions, 'array_stats', dict(functions.array_stats, text='')), \
         patch.object(functions, 'sightings_revision', functions.sightings_revision), \
         patch.object(tracker_overlay_event, 'publish_html', wraps=tracker_overlay_event.publish_html) as publish, \
         patch.object(functions, 'apply_score', side_effect=AssertionError('hunter departure changed score')), \
         patch.object(functions, 'add_mode_score', side_effect=AssertionError('hunter departure changed score')):
        functions.process_game_text(hunter_notice, 'unused-test-image', None, notification_text=hunter_notice)
        functions.process_game_text(hunter_notice, 'unused-test-image', None, notification_text=hunter_notice)
        assert functions.array_stats['text'] == expected_html, repr(functions.array_stats['text'])
        assert functions.fight is in_fight and functions.mode_select == hunter_mode
        assert publish.call_count == 1 and publish.call_args.args == (expected_html,)
        assert publish.call_args.kwargs['language'] == ui_language and callable(publish.call_args.kwargs['renderer'])
        assert tracker_overlay_event.latest() == expected_overlay, tracker_overlay_event.latest()
        assert hunter_roles.annotate([hunter_peer])[0]['role'] == 'hunter'
        assert hunter_peer['id'] not in hunter_roles._bindings
    rows = [item for item in player_sightings.read_sightings() if item['name'].startswith(hunter_name)]
    assert len(rows) == 1 and rows[0]['name'] == hunter_name and rows[0]['role'] == 'hunter' and rows[0]['event'] == 'completed'
    assert rows[0]['relation'] == hunter_relation and rows[0]['mode'] == expected_mode
    events = client.get('/detection-history', query_string={'mode': expected_mode}).get_json()['events']
    assert sum(item['message'] == expected_message for item in events) == 1
    with closing(mode_stats._connect()) as db:
        assert db.execute('SELECT * FROM mode_stats ORDER BY mode').fetchall() == scores_before

# Previously recorded hunter observations with incomplete context become
# consistent in the Players API when another event identifies that episode.
for name, mode, relation in (('ContextAlly', 'Defense', 'ally'), ('ContextEnemy', 'Invasion', 'opponent')):
    player_sightings.record_sighting({'name':name, 'role':'hunter', 'event':'joined', 'mode':mode, 'relation':relation},
                                     observed_at='2026-06-01 12:00:00')
    player_sightings.record_sighting({'name':name, 'role':'hunter', 'event':'completed', 'mode':'Unknown', 'relation':'unknown'},
                                     observed_at='2026-06-01 12:02:00')
    response = client.get('/players', query_string={'limit':30, 'q':name}).get_json()
    player = next(p for p in response['players'] if p['name'] == name)
    assert player['relations'] == [relation]
    assert {entry['mode'] for entry in player['history']} == {mode}
    assert {entry['relation'] for entry in player['history']} == {relation}
    assert client.get('/players', query_string={'limit':30, 'q':name, 'filter':relation}).get_json()['filtered_count'] == 1

# Trace synthetic events from the tracker publisher through the overlay worker.
# Only in-memory queues are changed; no real game, window, data or network is used.
from collections import deque
class StopAfterOverlayCycle:
    def wait(self, _seconds):
        raise StopIteration

test_tracking = types.SimpleNamespace(**vars(fake_tracking))
test_tracking.langue_select = 'fra'
test_tracking.fight = False
test_tracking.overlay_peer_roles = types.SimpleNamespace(annotate=lambda cards: cards)
test_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: {})
test_options = dict(tracker_overlay.overlay_settings.DEFAULT_OPTIONS,
                    show_event=True, show_peers=False, show_player_count=False,
                    show_player_stats=False, show_tracker_user=False)
with patch.object(functions, 'array_stats', {'text': ''}), \
     patch.object(functions, 'tracking_events', deque(maxlen=512)), \
     patch.object(functions, 'tracking_event_sequence', 0), \
     patch.object(functions, 'record_detection', return_value=None), \
     patch.object(functions, 'langue_select', 'fra'), \
     patch.object(functions, 'correspondly_active', functions.correspondly_fr), \
     patch.object(functions, 'mode_select', 'Arena'), \
     patch.object(functions, 'mode_detected', True), \
     patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
     patch.object(tracker_overlay.overlay_settings, 'options', return_value=test_options), \
     patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
     patch.object(tracker_overlay.overlay_player_tags, 'annotate'), \
     patch.object(tracker_overlay.steam_encounter_counts, 'snapshot', return_value={}), \
     patch.object(tracker_overlay.peer_rankings, 'tracker_members', return_value={}), \
     patch.object(tracker_overlay.threading, 'Event', return_value=StopAfterOverlayCycle()), \
     patch.object(tracker_overlay, '_set_state') as state:
    long_opponent = 'Joueur' * 50
    for outcome, index in (('victory', 10), ('defeat', 12), ('draw', 20)):
        tracker_overlay_event.clear()
        functions.emit_tracking_event(functions.correspondly_fr[index] + '<br> Time: 42 s',
                                      opponent=long_opponent, opponent_source='game', outcome=outcome)
        expected = tracker_overlay_event.snapshot('fra')
        assert expected['kind'] == outcome
        assert long_opponent in expected['text'] and '\n' in expected['text'], expected
        assert len(expected['text']) > 240
        translated = tracker_overlay_event.snapshot('eng')
        assert translated['kind'] == outcome and long_opponent in translated['text'] and '\n' in translated['text']
        state.reset_mock()
        try:
            tracker_overlay._worker(test_tracking)
        except StopIteration:
            pass
        view = state.call_args.args[3]
        assert view['event'] == expected['text'], view
        assert view['event_kind'] == outcome, view
    tracker_overlay_event.clear()
    long_system_event = 'Message du système ' + ('information ' * 30) + '<br>Suite de la notification'
    functions.emit_tracking_event(long_system_event)
    expected = tracker_overlay_event.snapshot('fra')
    assert expected['kind'] == 'default' and '\n' in expected['text'] and len(expected['text']) > 240
    state.reset_mock()
    try:
        tracker_overlay._worker(test_tracking)
    except StopIteration:
        pass
    view = state.call_args.args[3]
    assert view['event'] == expected['text'] and view['event_kind'] == 'default', view
    tracker_overlay_event.clear()

# A genuine transition into an invaded world must drop the previous world's
# roles before Steam reports the host. A search alone is still in our world.
transition_roles = type(functions.overlay_peer_roles)()
host_peer = {'id': '76561198000000911', 'name': 'Host Steam'}
other_peer = {'id': '76561198000000912', 'name': 'Other Steam'}
old_invader = {'name': 'Ancien envahisseur', 'role': 'invader', 'event': 'invaded',
               'mode': 'Defense', 'relation': 'opponent'}
search_text = "Vous tentez d'envahir un autre monde… (Étendue : proches uniquement)"
loading_text = "Invasion d'un autre monde…"
started_text = "Invasion d'un autre monde.\nTerrassez Hote, Hôte des Doigts !"
test_frame = np.zeros((30, 30, 3), dtype=np.uint8)
with patch.object(functions, 'overlay_peer_roles', transition_roles), \
     patch.object(functions, 'overlay_invasion_tracker', player_sightings.SightingTracker()), \
     patch.object(functions, 'fight', False), patch.object(functions, 'mode_select', 'Defense'), \
     patch.object(functions, 'mode_detected', True), patch.object(functions, 'invasion_phase', None), \
     patch.object(functions, 'invasion_roles_prepared', False), \
     patch.object(functions, 'opponent_name', ''), patch.object(functions, 'stape', 0), \
     patch.object(functions, 'emit_tracking_event'), patch.object(functions, 'apply_score'), \
     patch.object(functions, '_begin_pvp_encounter'), \
     patch.object(functions.sound_notifications, 'notify'), \
     patch.object(functions.cv2, 'imread', return_value=test_frame), \
     patch.object(functions.cv2, 'imwrite', return_value=True), \
     patch.object(transition_roles, 'begin_invasion', wraps=transition_roles.begin_invasion) as begin_world:
    transition_roles.update_peers('active', [host_peer])
    transition_roles.observe(old_invader)
    assert transition_roles.annotate([host_peer])[0]['role'] == 'invader'
    functions.handle_invasion(search_text, None, test_frame)
    assert transition_roles.annotate([host_peer])[0]['role'] == 'invader'
    begin_world.assert_not_called()
    functions.handle_invasion(loading_text, None, test_frame)
    functions.handle_invasion(loading_text, None, test_frame)
    assert transition_roles.annotate([host_peer])[0]['role'] is None
    begin_world.assert_called_once()
    functions.handle_invasion(started_text, None, test_frame)
    assert functions.fight and functions.mode_select == 'Invasion'
    assert transition_roles.annotate([host_peer])[0]['role'] == 'host'
    begin_world.assert_called_once()  # confirmation does not reset a second time
    transition_roles.update_peers('active', [host_peer, other_peer])
    transition_roles.observe({'name': other_peer['name'], 'role': 'invader', 'event': 'invaded',
                              'mode': 'Invasion', 'relation': 'coinvader'})
    assert [card['role'] for card in transition_roles.annotate([host_peer, other_peer])] == ['host', 'invader']

    # Missing loading OCR still resets the old role when invasion is confirmed.
    functions.fight, functions.mode_select, functions.invasion_phase = False, 'Defense', None
    transition_roles.clear()
    transition_roles.update_peers('active', [host_peer])
    transition_roles.observe(old_invader)
    begin_world.reset_mock()
    functions.handle_invasion(started_text, None, test_frame)
    assert transition_roles.annotate([host_peer])[0]['role'] == 'host'
    begin_world.assert_called_once()

    # A failed reset during loading must be retried on the confirmed start.
    from unittest.mock import DEFAULT
    functions.fight, functions.mode_select, functions.invasion_phase = False, 'Defense', None
    transition_roles.clear()
    transition_roles.update_peers('active', [host_peer])
    transition_roles.observe(old_invader)
    begin_world.reset_mock()
    begin_world.side_effect = [RuntimeError('synthetic reset failure'), DEFAULT]
    functions.handle_invasion(loading_text, None, test_frame)
    assert not functions.invasion_roles_prepared
    functions.handle_invasion(started_text, None, test_frame)
    assert begin_world.call_count == 2
    assert transition_roles.annotate([host_peer])[0]['role'] == 'host'
    begin_world.side_effect = None

    # More than one peer does not identify a host by position or after one
    # peer leaves; a loading notice also cannot interrupt an active defense.
    functions.fight, functions.mode_select, functions.invasion_phase = False, 'Defense', None
    transition_roles.clear()
    transition_roles.update_peers('active', [host_peer, other_peer])
    functions.handle_invasion(loading_text, None, test_frame)
    functions.handle_invasion(started_text, None, test_frame)
    assert all(card['role'] is None for card in transition_roles.annotate([host_peer, other_peer]))
    transition_roles.update_peers('active', [host_peer])
    transition_roles.observe_host('Hote')
    assert transition_roles.annotate([host_peer])[0]['role'] is None
    functions.fight, functions.mode_select, functions.invasion_phase = True, 'Defense', 'fight'
    transition_roles.clear()
    transition_roles.update_peers('active', [host_peer])
    transition_roles.observe(old_invader)
    begin_world.reset_mock()
    functions.handle_invasion(loading_text, None, test_frame)
    begin_world.assert_not_called()
    assert transition_roles.annotate([host_peer])[0]['role'] == 'invader'

# Steam can report a lobby owner during an identified invasion search before
# the game displays the combat-start message. The endpoint and overlay must
# use the same search boundary while preserving unrelated OCR role evidence.
host_window_roles = type(functions.overlay_peer_roles)()
host_window_peer = {'id': '76561198000000661', 'name': 'HostSteam', 'lobby_owner': True}
host_window_other = {'id': '76561198000000662', 'name': 'OtherSteam', 'lobby_owner': False}
host_window_snapshot = {'status': 'active', 'enabled': True,
                        'peers': [host_window_peer, host_window_other],
                        'lobby_owner_observed': True, 'lobby_owner_revision': 7}
def validated_window_host(mode, revision, seen_at):
    return (host_window_peer['id'] if mode == 'Invasion' and revision == 7
            and seen_at == host_window_snapshot.get('lobby_owner_seen_at') else '')
host_window_tracking = types.SimpleNamespace(**vars(fake_tracking))
host_window_tracking.overlay_peer_roles = host_window_roles
host_window_tracking.mode_select = 'Invasion'
host_window_tracking.peer_tracking = types.SimpleNamespace(passive_snapshot=lambda: host_window_snapshot)
host_window_tracking.lobby_host_session_started_at = functions.lobby_host_session_started_at
host_window_tracking.steam_history = types.SimpleNamespace(
    active_session_host_id=lambda mode: host_window_peer['id'],
    active_session_host_id_for_snapshot=validated_window_host)
with ExitStack() as host_window_patches:
    host_window_patches.enter_context(patch.object(functions, 'invasion_host_window', functions.InvasionHostWindow()))
    host_window_patches.enter_context(patch.object(functions, 'overlay_peer_roles', host_window_roles))
    host_window_patches.enter_context(patch.object(functions.peer_tracking, 'snapshot', side_effect=lambda: dict(host_window_snapshot)))
    for key, value in (('run_monitor', True), ('monitor_ready', True), ('monitor_error', False),
                       ('fight', False), ('mode_select', 'Arena'), ('mode_detected', False),
                       ('invasion_phase', None), ('invasion_roles_prepared', False), ('opponent_name', '')):
        host_window_patches.enter_context(patch.object(functions, key, value))
    host_window_patches.enter_context(patch.object(functions, 'emit_tracking_event'))
    host_window_patches.enter_context(patch.object(functions, 'apply_score'))
    host_window_patches.enter_context(patch.object(functions, '_begin_pvp_encounter'))
    host_window_patches.enter_context(patch.object(functions.sound_notifications, 'notify'))
    host_window_patches.enter_context(patch.object(functions.cv2, 'imread', return_value=test_frame))
    host_window_patches.enter_context(patch.object(functions.cv2, 'imwrite', return_value=True))
    host_window_patches.enter_context(patch.object(functions.overlay_settings, 'options', return_value=opts))
    host_window_patches.enter_context(patch.object(functions.steam_encounter_counts, 'snapshot', return_value={}))
    host_window_patches.enter_context(patch.object(peer_rankings, 'tracker_members', return_value={}))
    host_window_patches.enter_context(patch.object(functions.steam_history, 'active_session_host_id', return_value=host_window_peer['id']))
    host_window_patches.enter_context(patch.object(functions.steam_history, 'active_session_host_id_for_snapshot', side_effect=validated_window_host))
    host_window_roles.update_peers('active', host_window_snapshot['peers'])
    functions.handle_invasion(search_text, None, test_frame)
    functions.time.sleep(.02)
    host_window_snapshot['lobby_owner_seen_at'] = functions.time.time()
    functions.handle_invasion(loading_text, None, test_frame)
    functions.time.sleep(.02)
    functions.handle_invasion(started_text, None, test_frame)
    assert functions.lobby_host_session_started_at() <= host_window_snapshot['lobby_owner_seen_at'] < functions.time_start
    result = client.get('/steam-peers').get_json()
    assert result['peers'][0]['role'] == 'host' and result['world_host']['peer_id'] == host_window_peer['id'], result
    assert result['peers'][0].get('lobby_host') is True, result
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(host_window_tracking)
        except StopIteration:
            pass
    assert tracker_overlay._view['cards'][0]['role'] == 'host'
    assert tracker_overlay._view['cards'][0].get('lobby_host') is True
    # A peer snapshot arriving after the history snapshot has changed must
    # not briefly display the previous owner's badge in either interface.
    host_window_snapshot['lobby_owner_revision'] = 8
    assert not any(peer.get('lobby_host') for peer in client.get('/steam-peers').get_json()['peers'])
    with patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(host_window_tracking)
        except StopIteration:
            pass
    assert not any(card.get('lobby_host') for card in tracker_overlay._view['cards'])
    host_window_snapshot['lobby_owner_revision'] = 7
    # A previously proved host keeps its badge on the same visible card after
    # the result, even if Steam transfers the lobby in the meantime. It is
    # never presented as the new owner's badge or an active event proof.
    token = host_window_roles.update_peers('active', host_window_snapshot['peers'], owner_observation={
        'observed': True, 'is_local': False, 'revision': 7,
        'seen_at': host_window_snapshot['lobby_owner_seen_at']})
    host_window_roles.set_invasion_steam_host(host_window_peer['id'], token)
    host_window_roles.observe_host('Hote')
    host_window_roles.freeze_finished_invasion_host()
    host_window_roles.end_invasion()
    functions.fight = False
    transferred = [dict(host_window_peer, lobby_owner=False), dict(host_window_other, lobby_owner=True)]
    host_window_snapshot.update(peers=transferred, lobby_owner_revision=8)
    host_window_roles.update_peers('active', transferred, owner_observation={
        'observed': True, 'is_local': False, 'revision': 8, 'seen_at': functions.time.time()})
    cards = client.get('/steam-peers').get_json()['peers']
    assert [card.get('lobby_host', False) for card in cards] == [True, False], cards
    with patch.object(host_window_tracking, 'fight', False), \
         patch.object(tracker_overlay.overlay_settings, 'enabled', return_value=True), \
         patch.object(tracker_overlay.overlay_settings, 'options', return_value=opts), \
         patch.object(tracker_overlay.tracker_overlay_window, 'OverlayWindow', OverlayTestWindow), \
         patch.object(tracker_overlay.threading, 'Event', return_value=OneOverlayCycle()):
        try:
            tracker_overlay._worker(host_window_tracking)
        except StopIteration:
            pass
    assert [card.get('lobby_host', False) for card in tracker_overlay._view['cards']] == [True, False]
    host_window_snapshot['peers'] = [dict(host_window_other, lobby_owner=True)]
    host_window_roles.update_peers('active', host_window_snapshot['peers'])
    assert not any(card.get('lobby_host') for card in client.get('/steam-peers').get_json()['peers'])
    host_window_snapshot.update(peers=[host_window_peer, host_window_other], lobby_owner_revision=7)
    # A search seen after a long OCR gap gets a fresh lobby-evidence window;
    # an owner observed before it must not attach to the later invasion.
    functions.fight = False
    functions.mode_select = 'Invasion'
    functions.invasion_phase = 'search'
    functions.invasion_host_window.search(functions.time.time() - 5)
    host_window_roles.clear()
    host_window_roles.update_peers('active', host_window_snapshot['peers'])
    with patch.object(functions.invasion_search_visibility, 'observe', return_value=True), \
         patch.object(functions.sighting_tracker, 'observe', return_value=[]), \
         patch.object(functions, 'record_sighting', return_value=False):
        functions.process_game_text(search_text, None, test_frame, notification_text='')
    assert functions.invasion_phase == 'search'
    resumed_at = functions.invasion_host_window._floor
    functions.time.sleep(.02)
    functions.handle_invasion(started_text, None, test_frame)
    assert functions.lobby_host_session_started_at() == resumed_at
    result = client.get('/steam-peers').get_json()
    assert result['world_host']['peer_id'] is None, result
    assert not any(peer.get('role') == 'host' for peer in result['peers']), result
    assert not any(peer.get('lobby_host') for peer in result['peers']), result

# Catalogued return/result notifications remain actionable when OCR joins
# their words. The generic return waits four seconds for a specific result.
return_frame = Path(os.environ['APPDATA']) / 'isolated-return-frame.jpg'
return_frame.write_bytes(b'isolated return frame')
with patch.object(functions, 'apply_score') as return_score, \
     patch.object(functions, '_finish_pvp_result', return_value=(False, None, None)) as finish_return, \
     patch.object(functions, 'emit_tracking_event', return_value=123), \
     patch.object(functions, 'add_capture', return_value=1), \
     patch.object(functions.steam_history, 'seal_pvp_duration'), \
     patch.object(functions, '_pvp_steam_display_name', return_value=''), \
     patch.object(functions.cv2, 'imwrite', return_value=True), \
     patch.object(functions, 'captures_stats', []), \
     patch.object(functions.time, 'time', return_value=150), \
     patch.object(functions.time, 'monotonic', return_value=100) as return_clock:
    def reset_return_case(locale):
        functions.game_locale = locale
        functions.fight = True
        functions.mode_select = 'Invasion'
        functions.mode_detected = True
        functions.invasion_phase = 'fight'
        functions.invasion_return_pending = None
        functions.invasion_return_message = None
        functions.recent_invasion_no_result = None
        functions.opponent_name = ''
        functions.time_start = 100
        return_clock.return_value = 100
        return_score.reset_mock()
        finish_return.reset_mock()

    for locale, notice in [('frafr', 'Retourdansvotremonde…'),
                           ('engus', 'Returningtoyourworld')]:
        reset_return_case(locale)
        # Exercise the actual frame-processing path, including the French and
        # translated catalogs, rather than only the isolated handler.
        with patch.object(functions, 'run_monitor', False), \
             patch.object(functions.sighting_tracker, 'observe', return_value=[]):
            functions.process_game_text(notice, str(return_frame), frame)
        assert functions.fight and functions.invasion_return_pending == 100
        return_clock.return_value = 103
        functions.handle_invasion('', str(return_frame), frame)
        assert functions.fight and not finish_return.called
        return_clock.return_value = 105
        functions.handle_invasion('', str(return_frame), frame)
        assert not functions.fight and finish_return.call_args.args[0] == 'no_result'

    reset_return_case('frafr')
    functions.handle_invasion('Retourdansvotremonde', str(return_frame), frame)
    return_clock.return_value = 102
    functions.handle_invasion('HôtedesDoigtsvaincu.Retourdansvotremonde.', str(return_frame), frame)
    assert not functions.fight and finish_return.call_args.args[0] == 'victory'
    assert return_score.call_args.args[:2] == (1, 0)

    # A host may transfer Steam lobby ownership during a slow capture write.
    # Seal the result first, with no second UUID, and do not invent a local
    # capture or counter if the capture cannot actually be read.
    reset_return_case('frafr')
    functions.add_capture.reset_mock()
    with patch.object(functions, 'open', side_effect=OSError('synthetic capture failure'), create=True):
        try:
            functions.handle_invasion('HôtedesDoigtsvaincu.Retourdansvotremonde.', str(return_frame), frame)
        except OSError:
            pass
        else:
            raise AssertionError('Expected isolated capture failure')
    finish_return.assert_called_once()
    assert finish_return.call_args.args[0] == 'victory'
    assert not functions.fight and functions.invasion_phase == 'finished'
    functions.add_capture.assert_not_called()
    return_score.assert_not_called()

    for notice, outcome in [('Vousavezpéri.Retourdansvotremonde.', 'defeat'),
                            ('Uneerreurdeconnexionestsurvenue.Retourdansvotremonde…', 'connection_error')]:
        reset_return_case('frafr')
        functions.handle_invasion(notice, str(return_frame), frame)
        assert not functions.fight and finish_return.call_args.args[0] == outcome

    reset_return_case('engus')
    functions.handle_invasion('HostofFingersdefeated.Returningtoyourworld.', str(return_frame), frame)
    assert not functions.fight and finish_return.call_args.args[0] == 'victory'

    reset_return_case('frafr')
    functions.handle_invasion('HôtedesDoigtsvaincu.Retourdansvotremonde.\nVousavezpéri.Retourdansvotremonde.',
                              str(return_frame), frame)
    assert functions.fight and not finish_return.called and not return_score.called
    functions.handle_invasion('Le Chasseur Test est retourné dans son monde.', str(return_frame), frame)
    assert functions.fight and functions.invasion_return_pending is None

    # A primary and alternate OCR read are separate evidence: fragments may
    # not be stitched into a victory, defeat, or connection error.
    for fragment in ('HôtedesDoigtsvaincu.', 'Vousavezpéri.',
                     'Uneerreurdeconnexionestsurvenue.', 'Hôte des Doigts vaincu.',
                     'Vous avez péri.'):
        reset_return_case('frafr')
        with patch.object(functions, 'run_monitor', False), \
             patch.object(functions.sighting_tracker, 'observe', return_value=[]):
            functions.process_game_text(fragment, str(return_frame), frame,
                                        notification_text='Retour dans votre monde…')
        assert functions.fight and not finish_return.called and not return_score.called
        assert functions.invasion_return_pending == 100

    # Even complete but contradictory readings cannot decide an outcome.
    for other in ('Vousavezpéri.Retourdansvotremonde.',
                  'Uneerreurdeconnexionestsurvenue.Retourdansvotremonde…'):
        reset_return_case('frafr')
        functions.handle_invasion('HôtedesDoigtsvaincu.Retourdansvotremonde.',
                                  str(return_frame), frame, secondary_text=other)
        assert functions.fight and not finish_return.called and not return_score.called

    # One complete specific result overrides a generic return, regardless of
    # which independent read saw it, as long as they do not conflict.
    for primary, secondary in [('Retour dans votre monde…', 'HôtedesDoigtsvaincu.Retourdansvotremonde.'),
                               ('HôtedesDoigtsvaincu.Retourdansvotremonde.', 'Retour dans votre monde…')]:
        reset_return_case('frafr')
        with patch.object(functions, 'run_monitor', False), \
             patch.object(functions.sighting_tracker, 'observe', return_value=[]):
            functions.process_game_text(primary, str(return_frame), frame, notification_text=secondary)
        assert not functions.fight and finish_return.call_args.args[0] == 'victory'
