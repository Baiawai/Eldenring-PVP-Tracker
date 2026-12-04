"""Exercise real process_game_text with synthetic messages and isolated state."""
import html
import os
from pathlib import Path
import sys
import time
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
module.__dict__['__name__'] = 'isolated_hunter_notice_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

from application import functions as f, player_sightings
from application.locale_catalog import messages
from application.overlay_peer_roles import RoleTracker

PEER = {'id': '76561198000000001', 'name': 'SyntheticHunter'}
real_handle_invasion = f.handle_invasion


def reset(locale):
    f.game_locale = locale
    f.langue_select = 'fra' if locale == 'frafr' else 'eng'
    f.mode_select, f.mode_detected, f.fight = 'Defense', True, True
    f.invasion_phase, f.time_start = 'fight', time.time() - 20
    f.run_monitor, f.monitor_ready, f.monitor_error = True, True, False
    f.opponent_name = ''
    f.hunter_assistance_last_seen = None
    f.hunter_assistance_last_kind = None
    f.sighting_tracker = player_sightings.SightingTracker()
    f.overlay_invasion_tracker = player_sightings.SightingTracker()
    roles = RoleTracker()
    roles.update_peers('active', [PEER])
    f.overlay_peer_roles = roles
    return roles


with ExitStack() as stack:
    recorded = stack.enter_context(patch.object(f, 'record_sighting', return_value=True))
    emitted = stack.enter_context(patch.object(f, 'emit_tracking_event'))
    stack.enter_context(patch.object(f, '_capture_live_defense_roles'))
    stack.enter_context(patch.object(f, '_bump_sightings_revision'))
    stack.enter_context(patch.object(f, 'handle_invasion', return_value=True))
    stack.enter_context(patch.object(f.sound_notifications, 'notify'))
    # Both automatic-assistance settings are observable system notices. A
    # switch must never be swallowed by the repeat-suppression timer.
    for locale, catalog in messages().items():
        reset(locale)
        f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
        f.invasion_phase = None
        emitted.reset_mock()
        recorded.reset_mock()
        for notice in (catalog['2120200'], catalog['2120200'],
                       catalog['2120201'], catalog['2120201'], catalog['2120200']):
            f.process_game_text(notice, str(images / 'unused.jpg'), None, notification_text=notice)
        rendered = [html.unescape(call.args[0].replace('<br>', '\n'))
                    for call in emitted.call_args_list if call.args]
        assert rendered == [catalog['2120200'], catalog['2120201'], catalog['2120200']], (locale, rendered)
        assert not recorded.called and not f.fight, locale

        # Contradictory independent readings cannot establish setting order.
        reset(locale)
        f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
        f.invasion_phase = None
        emitted.reset_mock()
        f.process_game_text(catalog['2120200'], str(images / 'unused.jpg'), None,
                            notification_text=catalog['2120201'])
        assert not emitted.called and (f.mode_select, f.mode_detected, f.fight) == ('Arena', False, False), locale

    for notice in ('Les Chasseur s ne seron plus invoqués automatiquement.',):
        reset('frafr')
        f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
        f.invasion_phase = None
        emitted.reset_mock()
        recorded.reset_mock()
        f.process_game_text(notice, str(images / 'unused.jpg'), None)
        rendered = [html.unescape(call.args[0].replace('<br>', '\n'))
                    for call in emitted.call_args_list if call.args]
        assert rendered == [messages()['frafr']['2120201']], rendered
        assert not recorded.called and (f.mode_select, f.mode_detected, f.fight) == ('Arena', False, False)

    for locale, catalog in messages().items():
        notices = [catalog['2120201']]
        if locale == 'frafr':
            notices.extend(('Les Chasseur s ne seron plus invoqués automatiquement.',
                            'Chasseur s ne seron plus invoqués automatiquement.'))
        for notice in notices:
            roles = reset(locale)
            recorded.reset_mock()
            emitted.reset_mock()
            for _ in range(2):
                f.process_game_text(notice, str(images / 'unused.jpg'), None, notification_text=notice)
            assert recorded.call_count == 0, (locale, notice, 'false sighting')
            assert roles.annotate([PEER])[0].get('role') != 'hunter', (locale, notice, 'false role')
            assert not any('Chasseur arrivé' in str(call) for call in emitted.call_args_list), locale

    # A separate real notification in the same OCR frame must remain usable.
    for notice in ('Les Chasseur s ne seron plus invoqués automatiquement.\nChasseur 9527 invoqué.',
                   'Chasseur 9527 invoqué.\nLes Chasseurs ne seront plus invoqués automatiquement.'):
        reset('frafr')
        recorded.reset_mock()
        emitted.reset_mock()
        for _ in range(2):
            f.process_game_text(notice, str(images / 'unused.jpg'), None, notification_text=notice)
            if recorded.called:
                break
        assert [call.args[0]['name'] for call in recorded.call_args_list] == ['9527'], recorded.call_args_list

    for locale in ('frafr', 'engus'):
        # A hunter-automatic activation is not a player joining. Test the
        # original message and, for French, the synthetic OCR degradation
        # that reproduces the reported bogus player name.
        activation = messages()[locale]['2120200']
        samples = [activation]
        if locale == 'frafr':
            samples.append("Des Chasseur s d'autres mondes seront automatiquement invoqué\n"
                           "pour vous secourir en cas d'invasion.")
        for notice in samples:
            for primary, alternate in ((notice, notice), (notice, ''), ('', notice)):
                roles = reset(locale)
                recorded.reset_mock()
                emitted.reset_mock()
                for _ in range(2):
                    f.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=alternate)
                assert recorded.call_count == 0, (locale, notice, 'false sighting')
                assert not any('Chasseur arrivé' in str(call) for call in emitted.call_args_list), locale
                assert roles.annotate([PEER])[0].get('role') != 'hunter', (locale, notice, 'false role')
                rendered = [html.unescape(call.args[0].replace('<br>', '\n'))
                            for call in emitted.call_args_list if call.args]
                if notice == activation:
                    assert rendered == [activation], (locale, 'activation', rendered)
                else:
                    assert not rendered, (locale, 'incomplete activation', rendered)
        if locale == 'frafr':
            # A same-frame confirmation must not stage the fragment as a
            # hunter either, even if a canonicalized OCR candidate is fed in.
            roles = reset(locale)
            recorded.reset_mock()
            emitted.reset_mock()
            candidate = "Invocation du Chasseur s d'autres mondes seront automatiquement."
            f.process_game_text(samples[-1], str(images / 'unused.jpg'), None,
                                role_confirmation=(candidate, candidate))
            assert recorded.call_count == 0
            assert roles.annotate([PEER])[0].get('role') != 'hunter'
            assert not any('Chasseur arrivé' in str(call) for call in emitted.call_args_list)

        # Each actual arrival must report the original game message, not the
        # adapter's French placeholder or a fabricated generic arrival.
        for identifier in ('2600304', '2602304', '2602354'):
            notice = messages()[locale][identifier].replace('<?joinName?>', PEER['name'])
            for primary, alternate in ((notice, notice), (notice, ''), ('', notice)):
                reset(locale)
                recorded.reset_mock()
                emitted.reset_mock()
                for _ in range(2):
                    f.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=alternate)
                    if recorded.called:
                        break
                assert recorded.call_count == 1, (locale, identifier, primary, alternate, recorded.call_count)
                sighting = recorded.call_args.args[0]
                assert (sighting['role'], sighting['event'], sighting['name']) == ('hunter', 'joined', PEER['name'])
                calls = [call.args[0] for call in emitted.call_args_list if call.args]
                rendered = [html.unescape(text.replace('<br>', '\n')) for text in calls]
                assert notice in rendered, (locale, identifier, notice, rendered)
                # The event queue/history applies this localization layer
                # after emit_tracking_event; the game wording must survive.
                original_html = html.escape(notice, quote=False).replace('\n', '<br>')
                for ui_language in ('fra', 'eng'):
                    stored = f.localize_counter(original_html, ui_language)
                    assert html.unescape(stored.replace('<br>', '\n')) == notice, (
                        locale, identifier, ui_language, stored)

    # A fully recognized assistance notice establishes defense only before
    # any mode/combat has been identified. This works independently for each
    # source reading and must never manufacture a scored combat.
    with patch.object(f, 'apply_score') as score, \
         patch.object(f, '_begin_pvp_encounter') as begin:
        for locale, catalog in messages().items():
            for primary, alternate in ((catalog['2120200'], ''), ('', catalog['2120200'])):
                reset(locale)
                f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
                f.invasion_phase = None
                emitted.reset_mock()
                score.reset_mock()
                begin.reset_mock()
                f.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=alternate)
                assert (f.mode_select, f.mode_detected, f.fight) == ('Defense', True, False), (locale, primary, alternate)
                assert emitted.call_count == 1, (locale, emitted.call_args_list)
                assert not score.called and not begin.called, locale
                # Repeated OCR does not duplicate the original notice.
                f.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=alternate)
                assert emitted.call_count == 1, (locale, emitted.call_args_list)
            # The opposite hunter setting never establishes a mode.
            reset(locale)
            f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
            f.invasion_phase = None
            f.process_game_text(catalog['2120201'], str(images / 'unused.jpg'), None)
            assert (f.mode_select, f.mode_detected, f.fight) == ('Arena', False, False), locale

        for selected in ('Arena', 'Invasion', 'Defense'):
            reset('frafr')
            f.mode_select, f.mode_detected, f.fight = selected, True, False
            f.invasion_phase = None
            f.process_game_text(messages()['frafr']['2120200'], str(images / 'unused.jpg'), None)
            assert (f.mode_select, f.mode_detected, f.fight) == (selected, True, False), selected
        reset('frafr')
        f.mode_select, f.mode_detected, f.fight = 'Arena', False, True
        f.invasion_phase = None
        f.process_game_text(messages()['frafr']['2120200'], str(images / 'unused.jpg'), None)
        assert (f.mode_select, f.mode_detected, f.fight) == ('Arena', False, True)
        for phase in ('search', 'search_absent', 'loading', 'fight'):
            reset('frafr')
            f.mode_select, f.mode_detected, f.fight = 'Invasion', False, False
            f.invasion_phase = phase
            f.process_game_text(messages()['frafr']['2120200'], str(images / 'unused.jpg'), None)
            assert (f.mode_select, f.mode_detected, f.fight) == ('Invasion', False, False), phase
        reset('frafr')
        f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
        f.invasion_phase = None
        f.process_game_text("Des Chasseur s d'autres mondes seront automatiquement invoqué\n"
                            "pour vous secourir en cas d'invasion.", str(images / 'unused.jpg'), None)
        assert (f.mode_select, f.mode_detected, f.fight) == ('Arena', False, False)

        # A late frame after stop, an unready monitor or an error cannot
        # initialize a mode in a tracking session that is not running.
        for flag, value in (('run_monitor', False), ('monitor_ready', False), ('monitor_error', True)):
            reset('frafr')
            f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
            f.invasion_phase = None
            setattr(f, flag, value)
            f.process_game_text(messages()['frafr']['2120200'], str(images / 'unused.jpg'), None)
            assert (f.mode_select, f.mode_detected) == ('Arena', False), flag

        # A stronger simultaneous notification must not transiently label
        # this setting as Defense or override the activity it establishes.
        notice = messages()['frafr']['2120200']
        for identifier, expected in (('2331200', 'Invasion'), ('2301200', 'Invasion'),
                                     ('2411200', 'Invasion'), ('2311413', 'Arena')):
            for primary, alternate in ((notice, messages()['frafr'][identifier]),
                                       (messages()['frafr'][identifier], notice)):
                reset('frafr')
                f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
                f.invasion_phase = None
                f.invasion_failure_last_seen = None
                f.invasion_search_visibility.reset()
                observed = []
                emitted.side_effect = lambda text, *a, **k: observed.append((text, f.mode_select, f.mode_detected))
                try:
                    with patch.object(f, 'handle_invasion', side_effect=real_handle_invasion):
                        f.process_game_text(primary, str(images / 'unused.jpg'), None, notification_text=alternate)
                finally:
                    emitted.side_effect = None
                assert (f.mode_select, f.mode_detected) == (expected, True), (identifier, primary, alternate, f.mode_select)
                hunter = next(item for item in observed if 'Chasseurs' in item[0])
                assert hunter[2] is False, (identifier, hunter)

        # Result/return notices do not necessarily establish a new mode on
        # their own, but must prevent an unrelated provisional Defense label.
        for identifier in ('arena:88000', 'arena:88050', 'arena:88051', 'arena:88052',
                           '2631200', '2712200', '2601200', '2341413'):
            reset('frafr')
            f.mode_select, f.mode_detected, f.fight = 'Arena', False, False
            f.invasion_phase = None
            other = messages()['frafr'][identifier].replace('<?deadName?>', 'Alpha') \
                .replace('<?hostName?>', 'Alpha').replace('<?matchDuel_TotalTime?>', '90') \
                .replace('<?matchRemainingCount?>', '1')
            observed = []
            emitted.side_effect = lambda text, *a, **k: observed.append((text, f.mode_select, f.mode_detected))
            try:
                f.process_game_text(notice, str(images / 'unused.jpg'), None, notification_text=other)
            finally:
                emitted.side_effect = None
            hunter = next(item for item in observed if 'Chasseurs' in item[0])
            assert hunter[2] is False, (identifier, hunter)

    # A complete original message may be followed by a noisier reading that
    # confirms only the same player's arrival. Preserve the wording proven by
    # the first frame; do not fabricate the second frame's wording.
    reset('frafr')
    recorded.reset_mock()
    emitted.reset_mock()
    f.process_game_text('Chasseur Alpha invoqué.', str(images / 'unused.jpg'), None, notification_text='')
    assert not recorded.called and not emitted.called
    f.process_game_text('Chasseur Alpha a rejoint votre monde.', str(images / 'unused.jpg'), None, notification_text='')
    assert recorded.call_count == 1 and recorded.call_args.args[0]['name'] == 'Alpha'
    assert [call.args[0] for call in emitted.call_args_list if call.args] == ['Chasseur Alpha invoqué.']

    # A different player in the next frame cannot confirm Alpha or steal his
    # template; Alpha can only be confirmed by his own subsequent reading.
    reset('frafr')
    recorded.reset_mock()
    emitted.reset_mock()
    f.process_game_text('Chasseur Alpha invoqué.', str(images / 'unused.jpg'), None, notification_text='')
    f.process_game_text('Chasseur Beta a rejoint votre monde.', str(images / 'unused.jpg'), None, notification_text='')
    assert not recorded.called and not emitted.called
    f.process_game_text('Chasseur Alpha a rejoint votre monde.', str(images / 'unused.jpg'), None, notification_text='')
    assert recorded.call_count == 1 and recorded.call_args.args[0]['name'] == 'Alpha'
    assert [call.args[0] for call in emitted.call_args_list if call.args] == ['Chasseur Alpha invoqué.']

    # Two distinct recognized original templates for the same name are
    # genuinely ambiguous; never select one arbitrarily.
    reset('frafr')
    recorded.reset_mock()
    emitted.reset_mock()
    f.process_game_text('Chasseur Alpha invoqué.', str(images / 'unused.jpg'), None, notification_text='')
    f.process_game_text('Invocation du Chasseur Alpha.', str(images / 'unused.jpg'), None, notification_text='')
    assert not recorded.called and not emitted.called

    # Two separate hunters in the same OCR reading remain distinct.
    reset('frafr')
    recorded.reset_mock()
    emitted.reset_mock()
    pair = 'Chasseur Alpha invoqué. Chasseur Beta invoqué.'
    f.process_game_text(pair, str(images / 'unused.jpg'), None, notification_text=pair)
    assert [call.args[0]['name'] for call in recorded.call_args_list] == ['Alpha', 'Beta']
    assert [call.args[0] for call in emitted.call_args_list if call.args] == [
        'Chasseur Alpha invoqué.', 'Chasseur Beta invoqué.']

    # A world transition invalidates pending template and confirmation.
    roles = reset('frafr')
    recorded.reset_mock()
    emitted.reset_mock()
    f.process_game_text('Chasseur Alpha invoqué.', str(images / 'unused.jpg'), None, notification_text='')
    roles.begin_invasion()
    f.mode_select = 'Invasion'
    f.process_game_text('Chasseur Alpha a rejoint votre monde.', str(images / 'unused.jpg'), None, notification_text='')
    assert not recorded.called and not emitted.called

print('Hunter notice integration: OK')
