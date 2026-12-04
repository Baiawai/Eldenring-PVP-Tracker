"""Synthetic OCR and Steam snapshots; never uses live data or runtime images."""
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
module.__dict__['__name__'] = 'isolated_defense_transition_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as f, player_sightings
from application.locale_catalog import messages
from application.overlay_peer_roles import RoleTracker
from application.defense_peer_absence import DefensePeerAbsence


def reset(locale='frafr'):
    f.game_locale = locale
    f.langue_select = 'fra' if locale == 'frafr' else 'eng'
    f.mode_select, f.mode_detected, f.fight = 'Defense', True, True
    f.invasion_phase, f.time_start = 'fight', time.time() - 20
    f.run_monitor, f.monitor_ready, f.monitor_error = True, True, False
    f.opponent_name = 'Synthetic Invader'
    f.sighting_tracker = player_sightings.SightingTracker()
    f.overlay_invasion_tracker = player_sightings.SightingTracker()
    f.overlay_peer_roles = RoleTracker()
    f.defense_peer_absence = DefensePeerAbsence()
    f.fighter_find = f.fighters_exit = f.fighter_exit = False
    f.error = f.want_annul = f.wait_fighter = f.connexion_error = False
    f.mod_launch = 0


def frame(first, second=''):
    f.process_game_text(first, str(image), np.zeros((12, 12), dtype=np.uint8), notification_text=second)


def peer_observations(status, peers):
    now = time.monotonic()
    for offset in range(6, -1, -1):
        f.defense_peer_absence.observe(f.time_start, status, peers, now=now - offset)


with ExitStack() as stack:
    score = stack.enter_context(patch.object(f, 'apply_score'))
    finished = stack.enter_context(patch.object(f, '_finish_pvp_result', return_value=('', None, None)))
    stack.enter_context(patch.object(f, '_begin_pvp_encounter'))
    stack.enter_context(patch.object(f, '_capture_live_defense_roles'))
    stack.enter_context(patch.object(f, '_stage_defense_arrivals'))
    stack.enter_context(patch.object(f, 'emit_tracking_event'))
    stack.enter_context(patch.object(f.sound_notifications, 'notify'))
    stack.enter_context(patch.object(f.cv2, 'imread', return_value=np.zeros((12, 12, 3), dtype=np.uint8)))
    stack.enter_context(patch.object(f.cv2, 'imwrite', return_value=True))
    stack.enter_context(patch.object(f, 'add_capture', return_value=1))
    stack.enter_context(patch.object(f.steam_history, 'seal_pvp_duration'))
    stack.enter_context(patch.object(f, '_pvp_steam_display_name', return_value=''))
    # An empty observation by itself never decides the result.
    reset()
    peer_observations('active', [])
    frame('texte sans notification de combat')
    assert f.fight and f.mode_select == 'Defense' and not finished.called

    # One missing poll is not enough to turn a stale search into a new one.
    reset(); score.reset_mock(); finished.reset_mock()
    f.defense_peer_absence.observe(f.time_start, 'active', [], now=time.monotonic())
    frame(messages()['frafr']['2331200'])
    assert f.fight and f.mode_select == 'Defense' and not finished.called

    for locale, catalog in messages().items():
        # A fresh healthy empty snapshot and a complete search unlock it.
        reset(locale); score.reset_mock(); finished.reset_mock()
        peer_observations('active', [])
        frame(catalog['2331200'])
        assert not f.fight and f.mode_select == 'Invasion' and f.invasion_phase == 'search', locale
        assert [c.args[0] for c in finished.call_args_list] == ['no_result'], locale
        frame(catalog['2331200'])
        assert len(finished.call_args_list) == 1, locale

        # Active peers, disabled or broken Steam cannot establish absence.
        for state in (('active', [{'id': 'synthetic'}]), ('disabled', []),
                      ('helper_error', []), ('waiting_log', [])):
            reset(locale); score.reset_mock(); finished.reset_mock()
            peer_observations(*state)
            frame(catalog['2331200'])
            assert f.fight and f.mode_select == 'Defense' and not finished.called, (locale, state)

        # Loading is stronger: new-world peers may already have connected.
        reset(locale); score.reset_mock(); finished.reset_mock()
        peer_observations('active', [{'id': 'synthetic'}])
        frame(catalog['2301200'])
        assert not f.fight and f.mode_select == 'Invasion' and f.invasion_phase == 'loading', locale
        assert [c.args[0] for c in finished.call_args_list] == ['no_result'], locale

        # A started invasion works when the Steam reader is unavailable.
        reset(locale); score.reset_mock(); finished.reset_mock()
        peer_observations('disabled', [])
        frame(catalog['2601200'].replace('<?hostName?>', 'Synthetic Host'))
        assert f.fight and f.mode_select == 'Invasion', locale
        assert [c.args[0] for c in finished.call_args_list] == ['no_result'], locale
        assert score.call_args_list[-1].args[3] == 1, locale

    # Confirmed result takes precedence, then the other reading starts the
    # invasion even when the previous Steam peer is still visible.
    for first, second in (("VOUS AVEZ PÉRI", "Invasion d'un autre monde…"),
                          ("Invasion d'un autre monde…", "VOUS AVEZ PÉRI")):
        reset(); score.reset_mock(); finished.reset_mock()
        peer_observations('active', [{'id': 'synthetic'}])
        frame(first, second)
        assert [c.args[0] for c in finished.call_args_list] == ['defeat'], (first, second, finished.call_args_list)
        assert f.mode_select == 'Invasion' and f.invasion_phase == 'loading' and not f.fight, (first, second, f.mode_select, f.invasion_phase, f.fight)

    # Another invader dying does not resolve the tracked invader, but the
    # new world's explicit loading still closes that old fight neutrally.
    for first, second in (("Le Doigt sanglant Different est mort.", "Invasion d'un autre monde…"),
                          ("Invasion d'un autre monde…", "Le Doigt sanglant Different est mort.")):
        reset(); score.reset_mock(); finished.reset_mock()
        frame(first, second)
        assert [c.args[0] for c in finished.call_args_list] == ['no_result'], (first, second, finished.call_args_list)
        assert f.mode_select == 'Invasion' and f.invasion_phase == 'loading' and not f.fight
