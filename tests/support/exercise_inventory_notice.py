"""Real process_game_text routing with synthetic messages and isolated state."""
import html
import os
from pathlib import Path
import sys
import types
import webbrowser
from contextlib import ExitStack
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from application import runtime_paths

images = Path(os.environ['APPDATA']) / 'test-runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
webbrowser.open_new = lambda *args, **kwargs: True
module = types.ModuleType('__main__')
module.__file__ = str(ROOT / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_inventory_notice_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as tracker, player_sightings
from application.locale_catalog import messages
from application.overlay_peer_roles import RoleTracker

ITEM = 'SyntheticRune'
WARN = '<span class="inventory-warning">'


def reset(locale):
    tracker.game_locale = locale
    tracker.langue_select = 'fra' if locale == 'frafr' else 'eng'
    tracker.mode_select, tracker.mode_detected, tracker.fight = 'Defense', True, False
    tracker.invasion_phase = None
    tracker.run_monitor, tracker.monitor_ready, tracker.monitor_error = True, True, False
    tracker.inventory_warning_seen.clear()
    tracker.hunter_assistance_last_seen = tracker.hunter_assistance_last_kind = None
    tracker.sighting_tracker = player_sightings.SightingTracker()
    tracker.overlay_invasion_tracker = player_sightings.SightingTracker()
    tracker.overlay_peer_roles = RoleTracker()


def route(primary='', secondary=''):
    tracker.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=secondary)


def game_notice(catalog, ident, item=ITEM):
    return catalog[ident].replace('<?itemName?>', item)


with ExitStack() as stack:
    emitted = stack.enter_context(patch.object(tracker, 'emit_tracking_event'))
    score = stack.enter_context(patch.object(tracker, 'apply_score'))
    finish = stack.enter_context(patch.object(tracker, '_finish_pvp_result'))
    stack.enter_context(patch.object(tracker, '_capture_live_defense_roles'))
    stack.enter_context(patch.object(tracker, '_stage_defense_arrivals'))
    stack.enter_context(patch.object(tracker, 'handle_invasion', return_value=True))
    stack.enter_context(patch.object(tracker.sound_notifications, 'notify'))

    # Each OCR source independently supports all three original messages in
    # each catalog language. Partial acquisition must remain distinct.
    for locale, catalog in messages().items():
        for ident in ('dialogue:334510', 'dialogue:334511', 'dialogue:334520'):
            source = game_notice(catalog, ident)
            for primary, secondary in ((source, ''), ('', source)):
                reset(locale)
                emitted.reset_mock(); score.reset_mock(); finish.reset_mock()
                route(primary, secondary)
                assert emitted.call_count == 1, (locale, ident, emitted.call_args_list)
                rendered = emitted.call_args.args[0]
                if ident == 'dialogue:334520':
                    expected = html.escape(messages()['frafr'][ident], quote=False).replace('\n', '<br>')
                    assert rendered == expected and ITEM not in rendered, (locale, ident, rendered)
                else:
                    assert ITEM in rendered and WARN in rendered, (locale, ident, rendered)
                    assert (' en totalité' in rendered) == (ident == 'dialogue:334511'), (locale, ident, rendered)
                assert not score.called and not finish.called, (locale, ident)

    # The limit explanation is required; two fragments from different OCR
    # readings cannot be combined into an invented notice.
    reset('frafr'); emitted.reset_mock()
    route("Impossible d'acquérir SyntheticRune.")
    assert not emitted.called
    route("Impossible d'acquérir SyntheticRune.",
          "La quantité obtenue dépasserait la limite d'inventaire et de stockage.")
    assert not emitted.called

    # If two sources report different items or different game message types,
    # neither one may be silently chosen.
    catalog = messages()['frafr']
    for first, second in ((game_notice(catalog, 'dialogue:334510', 'RuneA'),
                           game_notice(catalog, 'dialogue:334510', 'RuneB')),
                          (game_notice(catalog, 'dialogue:334510'),
                           game_notice(catalog, 'dialogue:334511')),
                          (game_notice(catalog, 'dialogue:334510'),
                           game_notice(catalog, 'dialogue:334520'))):
        reset('frafr'); emitted.reset_mock()
        route(first, second)
        assert not emitted.called, (first, second, emitted.call_args_list)

    # Identical notices repeat without spam, whereas partial/full/generic
    # variants of one item each remain observable inside the same interval.
    reset('frafr'); emitted.reset_mock()
    with patch.object(tracker.time, 'monotonic', return_value=100):
        for ident in ('dialogue:334510', 'dialogue:334510', 'dialogue:334511',
                      'dialogue:334511', 'dialogue:334520', 'dialogue:334520'):
            route(game_notice(catalog, ident))
    assert emitted.call_count == 3, emitted.call_args_list
    texts = [call.args[0] for call in emitted.call_args_list]
    assert ITEM in texts[0] and ' en totalité' not in texts[0]
    assert ITEM in texts[1] and ' en totalité' in texts[1]
    assert ITEM not in texts[2]

    # An OCR-derived item is displayed as text, never interpreted as markup.
    reset('frafr'); emitted.reset_mock()
    route(game_notice(catalog, 'dialogue:334510', '<b>Rune</b>'))
    assert emitted.call_count == 1, emitted.call_args_list
    rendered = emitted.call_args.args[0]
    assert '&lt;b&gt;Rune&lt;/b&gt;' in rendered and '<b>Rune</b>' not in rendered, rendered

    # A connection-error notice and an inventory-limit notice may appear in
    # the same image, including in separate OCR readings. Closing the pending
    # invasion must not swallow the inventory notice, create a fight or score.
    begin = stack.enter_context(patch.object(tracker, '_begin_pvp_encounter'))
    steam_finish = stack.enter_context(patch.object(tracker.steam_history, 'finish_pvp_encounter'))
    for locale, catalog in messages().items():
        connection = catalog['2701200']
        for ident in ('dialogue:334510', 'dialogue:334511', 'dialogue:334520'):
            inventory = game_notice(catalog, ident)
            sources = ((inventory + '\n' + connection, ''),
                       (connection + '\n' + inventory, ''),
                       (inventory, connection), (connection, inventory))
            for primary, secondary in sources:
                reset(locale)
                tracker.mode_select, tracker.mode_detected = 'Invasion', True
                tracker.fight, tracker.invasion_phase = False, 'loading'
                tracker.invasion_roles_prepared = True
                tracker.recent_invasion_no_result = None
                tracker.invasion_connection_last_seen = None
                emitted.reset_mock(); score.reset_mock(); finish.reset_mock()
                begin.reset_mock(); steam_finish.reset_mock()
                route(primary, secondary)
                assert emitted.call_count == 2, (locale, ident, emitted.call_args_list)
                rendered = [call.args[0] for call in emitted.call_args_list]
                assert sum('erreur de connexion' in text for text in rendered) == 1, (locale, ident, rendered)
                assert sum('acquérir' in text for text in rendered) == 1, (locale, ident, rendered)
                assert (tracker.mode_select, tracker.mode_detected, tracker.fight, tracker.invasion_phase) == (
                    'Arena', False, False, None), (locale, ident)
                assert not score.called and not finish.called and not begin.called and not steam_finish.called, (
                    locale, ident)
