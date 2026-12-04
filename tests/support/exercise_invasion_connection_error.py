"""Real game-text routing using synthetic frames and isolated runtime paths."""
import os
from pathlib import Path
import sys
import time
import types
import webbrowser
from contextlib import ExitStack
from unittest.mock import patch

import numpy as np


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from application import runtime_paths

images = Path(os.environ['APPDATA']) / 'test-runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
image = images / 'frame.jpg'
image.write_bytes(b'synthetic')
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(ROOT / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_invasion_connection_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as f, player_sightings
from application.locale_catalog import messages
from application.overlay_peer_roles import RoleTracker

grey = np.zeros((12, 12), dtype=np.uint8)


def reset(locale='frafr', *, mode='Invasion', detected=True, fight=False, phase='loading'):
    f.game_locale = locale
    f.langue_select = 'fra' if locale == 'frafr' else 'eng'
    f.mode_select, f.mode_detected, f.fight = mode, detected, fight
    f.invasion_phase, f.time_start = phase, time.time() - 15
    f.run_monitor, f.monitor_ready, f.monitor_error = True, True, False
    f.invasion_roles_prepared = phase == 'loading'
    f.invasion_search_extent = 'proches uniquement'
    f.invasion_search_history_id = 123
    f.invasion_return_pending = f.invasion_return_message = None
    f.invasion_return_stage = f.recent_invasion_no_result = None
    f.invasion_failure_last_seen = f.invasion_connection_last_seen = None
    f.sighting_tracker = player_sightings.SightingTracker()
    f.overlay_invasion_tracker = player_sightings.SightingTracker()
    f.overlay_peer_roles = RoleTracker()
    f.invasion_search_visibility.reset()


def frame(first, second=''):
    f.process_game_text(first, str(image), grey, notification_text=second)


with ExitStack() as stack:
    score = stack.enter_context(patch.object(f, 'apply_score'))
    finished = stack.enter_context(patch.object(f, '_finish_pvp_result', return_value=('', None, None)))
    begin = stack.enter_context(patch.object(f, '_begin_pvp_encounter'))
    emitted = stack.enter_context(patch.object(f, 'emit_tracking_event'))
    correct = stack.enter_context(patch.object(f, 'correct_invasion_no_result', return_value=True))
    stack.enter_context(patch.object(f.pvp_terminal_events, 'correct_return'))
    stack.enter_context(patch.object(f.steam_history, 'correct_pvp_no_result', return_value=False))
    stack.enter_context(patch.object(f.session_summary, 'correct_connection_error'))
    stack.enter_context(patch.object(f, '_capture_live_defense_roles'))
    stack.enter_context(patch.object(f, '_stage_defense_arrivals'))

    for locale, catalog in messages().items():
        for phase in ('search', 'search_absent', 'loading'):
            for primary, secondary in ((catalog['2701200'], ''), ('', catalog['2701200'])):
                reset(locale, phase=phase)
                emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); begin.reset_mock()
                frame(primary, secondary)
                assert emitted.call_count == 1, (locale, phase, emitted.call_args_list)
                assert emitted.call_args.kwargs.get('mode_override') == 'Invasion', (locale, phase)
                assert not score.called and not finished.called and not begin.called, (locale, phase)
                assert (f.mode_select, f.mode_detected, f.fight, f.invasion_phase) == ('Arena', False, False, None)
                assert f.invasion_search_extent is None and f.invasion_search_history_id is None
                frame(primary, secondary)
                assert emitted.call_count == 1, (locale, phase, 'duplicate')
                assert (f.mode_select, f.mode_detected, f.invasion_phase) == ('Arena', False, None)

        # A proven combat is finalized in its original mode before reset.
        reset(locale, fight=True, phase='fight')
        emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
        at_finish, at_event = [], []
        finished.side_effect = lambda *a, **k: (at_finish.append((a[0], f.mode_select, f.mode_detected)) or ('', None, None))
        emitted.side_effect = lambda *a, **k: at_event.append((a[0], f.mode_select, f.mode_detected))
        frame(catalog['2701200'])
        finished.side_effect = emitted.side_effect = None
        assert at_finish == [('connection_error', 'Invasion', True)], (locale, at_finish)
        assert len(at_event) == 1 and at_event[0][1:] == ('Invasion', True), (locale, at_event)
        assert score.call_count == 1 and score.call_args.args[7] == 1, locale
        assert (f.mode_select, f.mode_detected, f.fight, f.invasion_phase) == ('Arena', False, False, None), locale
        frame(catalog['2701200'])
        assert emitted.call_count == 1 and score.call_count == 1, (locale, 'repeat after combat')

    # No proven mode: display an unknown-mode notice without any combat.
    reset(mode='Arena', detected=False, phase=None)
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
    frame(messages()['frafr']['2701200'])
    assert emitted.call_count == 1 and emitted.call_args.kwargs.get('mode_override') == 'Unknown'
    assert not score.called and not finished.called and (f.mode_select, f.mode_detected) == ('Arena', False)

    # A different established mode must not be erased by an uncertain return.
    reset(mode='Defense', detected=True, phase=None)
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
    frame(messages()['frafr']['2701200'])
    assert emitted.call_count == 1 and emitted.call_args.kwargs.get('mode_override') == 'Unknown'
    assert not score.called and not finished.called and (f.mode_select, f.mode_detected) == ('Defense', True)

    # Separate incomplete readings cannot be combined into an invented notice.
    reset()
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
    frame('Une erreur de connexion est survenue.', 'Retour dans votre monde…')
    assert not emitted.called and not score.called and not finished.called
    assert (f.mode_select, f.mode_detected, f.invasion_phase) == ('Invasion', True, 'loading')

    # Conflicting same-frame OCR must not guess an order or start/end a fight.
    error = messages()['frafr']['2701200']
    start = messages()['frafr']['2601200'].replace('<?hostName?>', 'Synthetic Host')
    defense = messages()['frafr']['2600200'].replace('<?joinName?>', 'Synthetic Invader')
    for other in (messages()['frafr']['2331200'], messages()['frafr']['2301200'], start,
                  messages()['frafr']['2611200'], messages()['frafr']['2621200'],
                  messages()['frafr']['2311413'], defense):
        for first, second in ((error, other), (other, error)):
            reset()
            emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); begin.reset_mock()
            frame(first, second)
            assert not emitted.called and not score.called and not finished.called and not begin.called, (first, second)
            assert (f.mode_select, f.mode_detected, f.fight, f.invasion_phase) == ('Invasion', True, False, 'loading')
            frame(error)
            assert emitted.call_count == 1 and not score.called and not finished.called
            assert (f.mode_select, f.mode_detected, f.fight, f.invasion_phase) == ('Arena', False, False, None)

    # The existing active-combat contradiction guard still avoids a result.
    reset(fight=True, phase='fight')
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
    frame(messages()['frafr']['2611200'], error)
    assert f.fight and not emitted.called and not score.called and not finished.called

    # A fresh search re-arms the notification even inside the dedup interval.
    reset()
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock()
    notice = messages()['frafr']['2701200']
    with patch.object(f.time, 'monotonic', return_value=100):
        frame(notice)
        frame(messages()['frafr']['2331200'])
        frame(notice)
    errors = [call for call in emitted.call_args_list if 'erreur de connexion' in call.args[0]]
    assert len(errors) == 2, emitted.call_args_list
    assert not score.called and not finished.called

    # Preserve the existing correction of an earlier unclassified return.
    reset(phase='finished')
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); correct.reset_mock()
    f.recent_invasion_no_result = {'id': 42, 'deadline': 130, 'message': 'earlier return',
                                   'steam_event_id': None, 'steam': None, 'pvp_terminal_event_id': None}
    with patch.object(f.time, 'monotonic', return_value=100):
        frame(notice)
    assert correct.call_count == 1 and emitted.call_count == 1
    assert emitted.call_args.args[0].startswith('<!--connection-correction-->')
    assert not score.called and not finished.called and (f.mode_select, f.mode_detected) == ('Arena', False)
