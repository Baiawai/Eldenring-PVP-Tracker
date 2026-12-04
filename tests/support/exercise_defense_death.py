"""Synthetic defense and isolated application data, without a real game."""
import os
from pathlib import Path
import sys
import time
import types
import webbrowser
from contextlib import ExitStack
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from application import runtime_paths

images = Path(os.environ['APPDATA']) / 'test-runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(ROOT / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_defense_death_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as f
from application.defense_death_ocr import WAITING_DEFENSE

image_path = images / 'frame.jpg'
image = Image.new('RGB', (40, 40))
image.save(image_path)
grey = np.zeros((40, 40), dtype=np.uint8)

def reset(mode='Defense'):
    f.mode_select, f.mode_detected, f.fight = mode, True, True
    f.run_monitor, f.monitor_ready, f.monitor_error = True, True, False
    f.time_start = time.time() - 10
    f.invasion_phase = 'fight'
    f.opponent_name = 'Synthetic Invader'
    f.game_locale = 'frafr'

with ExitStack() as stack:
    score = stack.enter_context(patch.object(f, 'apply_score'))
    finished = stack.enter_context(patch.object(f, '_finish_pvp_result', return_value=('', None, None)))
    stack.enter_context(patch.object(f.steam_history, 'seal_pvp_duration'))
    stack.enter_context(patch.object(f, '_pvp_steam_display_name', return_value=''))
    stack.enter_context(patch.object(f, 'add_capture', return_value=1))
    emitted = stack.enter_context(patch.object(f, 'emit_tracking_event'))
    stack.enter_context(patch.object(f.cv2, 'imwrite', return_value=True))

    # A confirmed central banner uses the same scoring and closing code.
    reset()
    observer = Mock()
    observer.update.return_value = True
    session = f.time_start
    f._observe_defense_death(observer, image, session, 'fra', str(image_path), grey)
    assert not f.fight and finished.call_args.args[0] == 'defeat'
    assert score.call_args.args[:3] == (0, 1, 0)
    f._observe_defense_death(observer, image, session, 'fra', str(image_path), grey)
    assert finished.call_count == 1 and score.call_count == 1

    # A result already handled from a notification has priority over the
    # delayed banner; no defeat is added to a completed victory.
    reset(); score.reset_mock(); finished.reset_mock()
    f.handle_invasion('Le Doigt sanglant Synthetic Invader est mort.', str(image_path), grey)
    assert not f.fight and finished.call_args.args[0] == 'victory'
    f._observe_defense_death(observer, image, f.time_start, 'fra', str(image_path), grey)
    assert finished.call_count == 1 and score.call_args.args[:3] == (1, 0, 0)

    # A decision scheduled before notification OCR must still yield to a
    # victory recognized in that same frame, without applying a defeat.
    reset(); score.reset_mock(); finished.reset_mock(); observer.reset_mock()
    observer.update.return_value = True
    session = f.time_start
    decision = observer.update(image, session, 'frafr', 'fra')
    f.handle_invasion('Le Doigt sanglant Synthetic Invader est mort.', str(image_path), grey)
    f._observe_defense_death(observer, image, session, 'fra', str(image_path), grey, detected=decision)
    assert finished.call_count == 1 and score.call_args.args[:3] == (1, 0, 0)
    assert observer.update.call_count == 1

    # A decision scheduled before a slow notification read must not be
    # committed if its source frame expired during that read.
    reset(); score.reset_mock(); finished.reset_mock(); observer.reset_mock()
    observer.confirmation_fresh.return_value = False
    f._observe_defense_death(observer, image, f.time_start, 'fra', str(image_path), grey, detected=True)
    assert not finished.called and not score.called and observer.suspend.called
    observer.confirmation_fresh.return_value = True

    for mode in ('Arena', 'Invasion'):
        reset(mode); finished.reset_mock(); score.reset_mock(); observer.reset_mock()
        f._observe_defense_death(observer, image, f.time_start, 'fra', str(image_path), grey)
        assert not observer.update.called and observer.suspend.called and not finished.called

    # A missing WGC frame is tolerated briefly only while the same defense
    # is live; overlay and unavailable/uncertain capture cancel immediately.
    reset()
    observer.reset_mock()
    f._missing_defense_frame(observer, {'reason': 'no_frame'}, False)
    observer.missing_frame.assert_called_once_with(f.time_start, 'frafr')
    assert not observer.suspend.called
    for reason, overlay in (('overlay', False), ('window_unavailable', False),
                            ('helper_error', False), ('no_frame', True)):
        observer.reset_mock()
        f._missing_defense_frame(observer, {'reason': reason}, overlay)
        if overlay or reason == 'overlay':
            observer.suspend.assert_called_once_with(reason='overlay')
        else:
            observer.suspend.assert_called_once_with()
        assert not observer.missing_frame.called
    reset('Invasion'); observer.reset_mock()
    f._missing_defense_frame(observer, {'reason': 'no_frame'}, False)
    observer.suspend.assert_called_once_with()
    observer.reset_mock()
    f._missing_defense_frame(observer, {'reason': 'overlay'}, True)
    observer.suspend.assert_called_once_with()

    # If the session ends while the observer returns, the late result is lost.
    reset(); finished.reset_mock(); observer.reset_mock()
    def end_during_read(*args):
        f.fight = False
        return True
    observer.update.side_effect = end_during_read
    f._observe_defense_death(observer, image, f.time_start, 'fra', str(image_path), grey)
    assert not finished.called

    # A cooperator can be present without an invader: recognize the death as
    # a neutral game event, never a PvP fight, defeat, or Steam result.
    reset(); f.fight = False
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); observer.reset_mock()
    observer.update.side_effect = None
    observer.update.return_value = True
    observer.confirmation_fresh.return_value = True
    assert f._defense_death_session() == WAITING_DEFENSE
    f._observe_defense_death(observer, image, WAITING_DEFENSE, 'fra', str(image_path), grey)
    assert emitted.call_count == 1 and emitted.call_args.args[0] == 'VOUS AVEZ PÉRI'
    assert emitted.call_args.kwargs == {'mode_override': 'Defense'}
    assert not score.called and not finished.called and not f.fight

    # Real routing: summoning an ally selects Defense without starting a
    # combat. The following confirmed banner must still reach the neutral
    # event path, with no synthetic invader or score.
    reset('Arena'); f.fight = False; f.mode_detected = False
    f.ally_summoning_last_seen = None
    emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); observer.reset_mock()
    observer.update.return_value = True
    observer.confirmation_fresh.return_value = True
    f.process_game_text('Invocation de l’allié…', str(image_path), grey)
    assert f.mode_select == 'Defense' and f.mode_detected and not f.fight
    emitted.reset_mock()
    f._observe_defense_death(observer, image, f._defense_death_session(), 'fra', str(image_path), grey)
    assert emitted.call_count == 1 and emitted.call_args.args[0] == 'VOUS AVEZ PÉRI'
    assert not score.called and not finished.called

    # An idle reading is invalid once an invader starts a real defense.
    reset(); emitted.reset_mock(); score.reset_mock(); finished.reset_mock(); observer.reset_mock()
    f._observe_defense_death(observer, image, WAITING_DEFENSE, 'fra', str(image_path), grey, detected=True)
    assert observer.suspend.called and not emitted.called and not score.called and not finished.called

    # After an actual defeat, retain a banner latch before watching an idle
    # world. A victory does not latch a banner that never appeared.
    reset(); observer.reset_mock()
    previous_session = f.time_start
    f.fight = False
    f._observe_defense_death(observer, image, previous_session, 'fra', str(image_path), grey,
                             detected=False, known_death=True)
    observer.combat_finished.assert_called_once()
    reset(); observer.reset_mock()
    previous_session = f.time_start
    f.fight = False
    f._observe_defense_death(observer, image, previous_session, 'fra', str(image_path), grey,
                             detected=False, known_death=False)
    assert not observer.combat_finished.called and observer.suspend.called

    # A temporary missing frame remains bound to the waiting-world context.
    reset(); f.fight = False; observer.reset_mock()
    f._missing_defense_frame(observer, {'reason': 'no_frame'}, False)
    observer.missing_frame.assert_called_once_with(WAITING_DEFENSE, 'frafr')
