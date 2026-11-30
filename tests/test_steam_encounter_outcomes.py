"""Results belong to the tracked fight, never to an inferred Steam identity."""
import importlib.util
import itertools
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


def load_history():
    storage = types.ModuleType('application.detection_history')
    identifiers = itertools.count(1)
    storage.record_detection = Mock(side_effect=lambda *args, **kwargs: next(identifiers))
    storage.update_detection = Mock(return_value=True)
    path = Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py'
    spec = importlib.util.spec_from_file_location('application._encounter_outcome_test', path)
    history = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'application.detection_history': storage}):
        spec.loader.exec_module(history)
    history._directory_character = lambda: 'consented-owner'
    return history, storage


class SteamEncounterOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.history, self.storage = load_history()
        self.peer = {'id': '76561198000000001', 'name': 'Player'}
        self.other = {'id': '76561198000000002', 'name': 'Other'}
        self.date = '2026-11-28 12:00:00'

    def test_unique_arena_interruption_is_recorded_on_same_observation(self):
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        self.assertTrue(self.history.finish_arena('opponent_left', self.date))
        event_id, _, mode, metadata = self.storage.update_detection.call_args.args
        self.assertEqual((event_id, mode, metadata['outcome'], metadata['match_date']),
                         (1, 'Arena', 'opponent_left', self.date))
        self.assertEqual(metadata['_directory_character'], 'consented-owner')
        self.assertRegex(metadata['match_at_utc'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')

    def test_unique_invasion_result_is_tracker_result_not_peer_role(self):
        self.history.observe('active', [self.peer], 'Invasion')
        self.history.begin_pvp_encounter('Invasion')
        self.assertEqual(self.history.pvp_participant_name(), 'Player')
        name, ident, metadata = self.history.finish_pvp_encounter('victory', self.date, 'Invasion')
        self.assertEqual((name, ident), ('Player', 1))
        self.assertEqual((metadata['outcome'], metadata['result_scope']), ('victory', 'tracker_encounter_v1'))
        self.assertRegex(metadata['match_at_utc'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertNotIn('role', metadata)

    def test_multiple_peers_get_only_the_trackers_result(self):
        self.history.observe('active', [self.peer], 'Defense')
        self.history.begin_pvp_encounter('Defense')
        self.history.observe('active', [self.peer, self.other], 'Defense')
        self.history.observe('active', [self.peer], 'Defense')
        self.assertEqual(self.history.finish_pvp_encounter('defeat', self.date, 'Defense'), ('', None, None))
        self.assertEqual(self.storage.update_detection.call_count, 2)
        for call in self.storage.update_detection.call_args_list:
            metadata = call.args[3]
            self.assertEqual(metadata['tracker_outcome'], 'defeat')
            self.assertEqual(metadata['tracker_outcome_scope'], 'observed_during_fight_v1')
            self.assertNotIn('outcome', metadata)
            self.assertNotIn('role', metadata)
        self.history.character_changed()
        self.assertEqual(self.history.finish_arena('game_closed', self.date), False)

    def test_disconnect_and_reconnect_never_assigns_result_to_another_peer(self):
        self.history.observe('active', [self.peer], 'Defense')
        self.history.begin_pvp_encounter('Defense')
        self.history.observe('active', [], 'Defense')
        self.history.observe('active', [self.other], 'Defense')
        self.assertEqual(self.history.finish_pvp_encounter('connection_error', self.date, 'Defense'), ('', None, None))
        self.assertEqual(self.storage.update_detection.call_count, 2)
        self.assertTrue(all(call.args[3].get('tracker_outcome') == 'connection_error' and
                            'outcome' not in call.args[3] for call in self.storage.update_detection.call_args_list))

    def test_unavailable_or_disabled_detection_keeps_encounter_ambiguous_after_resume(self):
        for mode in ('Arena', 'Invasion', 'Defense'):
            for status in ('steam_unavailable', 'disabled'):
                with self.subTest(mode=mode, status=status):
                    history, storage = load_history()
                    history.observe('active', [self.peer], mode)
                    if mode == 'Arena':
                        history.begin_arena()
                    else:
                        history.begin_pvp_encounter(mode)
                    history.observe(status, [], mode)
                    history.observe('active', [self.peer], mode)
                    if mode == 'Arena':
                        self.assertFalse(history.finish_arena('victory', self.date))
                    else:
                        self.assertEqual(history.finish_pvp_encounter('victory', self.date, mode), ('', None, None))
                    storage.update_detection.assert_not_called()

    def test_encounter_started_without_reliable_detection_stays_ambiguous(self):
        for mode in ('Arena', 'Invasion', 'Defense'):
            for initial in (None, 'steam_unavailable', 'disabled'):
                with self.subTest(mode=mode, initial=initial):
                    history, storage = load_history()
                    if initial is not None:
                        history.observe(initial, [], mode)
                    if mode == 'Arena':
                        history.begin_arena()
                    else:
                        history.begin_pvp_encounter(mode)
                    history.observe('active', [self.peer], mode)
                    if mode == 'Arena':
                        self.assertFalse(history.finish_arena('victory', self.date))
                    else:
                        self.assertEqual(history.finish_pvp_encounter('victory', self.date, mode), ('', None, None))
                    storage.update_detection.assert_not_called()

    def test_game_closure_can_be_recorded_without_a_detection_gap(self):
        for mode in ('Arena', 'Invasion', 'Defense'):
            with self.subTest(mode=mode):
                history, storage = load_history()
                history.observe('active', [self.peer], mode)
                if mode == 'Arena':
                    history.begin_arena()
                else:
                    history.begin_pvp_encounter(mode)
                history.observe('game_closed', [], mode)
                if mode == 'Arena':
                    self.assertTrue(history.finish_arena('game_closed', self.date))
                else:
                    self.assertEqual(history.finish_pvp_encounter('game_closed', self.date, mode)[1], 1)
                self.assertEqual(storage.update_detection.call_args.args[3]['outcome'], 'game_closed')

    def test_enabling_consent_later_does_not_retroactively_authorize_observation(self):
        history, storage = load_history()
        history._directory_character = lambda: False
        history.observe('active', [self.peer], 'Arena')
        history.begin_arena()
        history._directory_character = lambda: 'consented-owner'
        history.observe('active', [self.peer], 'Arena')
        self.assertTrue(history.finish_arena('victory', self.date))
        self.assertIs(storage.update_detection.call_args.args[3]['_directory_character'], False)

    def test_character_change_cancels_pvp_encounter(self):
        self.history.observe('active', [self.peer], 'Invasion')
        self.history.begin_pvp_encounter('Invasion')
        self.history.character_changed()
        self.assertEqual(self.history.finish_pvp_encounter('victory', self.date, 'Invasion'), ('', None, None))
        self.storage.update_detection.assert_not_called()

    def test_character_change_requires_a_fresh_steam_observation_before_fight(self):
        self.history.observe('active', [self.peer], 'Invasion')
        self.history.character_changed()
        self.history.begin_pvp_encounter('Invasion')
        self.history.observe('active', [self.peer], 'Invasion')
        self.assertEqual(self.history.finish_pvp_encounter('victory', self.date, 'Invasion'), ('', None, None))
        self.storage.update_detection.assert_not_called()

    def test_history_clear_requires_a_fresh_steam_observation_before_fight(self):
        self.history.observe('active', [self.peer], 'Arena')
        self.assertTrue(self.history.clear_history_transaction(lambda: True))
        self.history.begin_arena()
        self.history.observe('active', [self.peer], 'Arena')
        self.assertFalse(self.history.finish_arena('victory', self.date))
        self.storage.update_detection.assert_not_called()

    def test_later_fight_creates_a_new_observation_even_if_earlier_result_was_ambiguous(self):
        self.history.observe('active', [self.peer, self.other], 'Arena')
        self.history.begin_arena()
        self.assertTrue(self.history.finish_arena('victory', self.date))
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        self.assertTrue(self.history.finish_arena('defeat', self.date))
        self.assertEqual(self.storage.update_detection.call_args.args[0], 3)

    def test_multi_peer_invasion_no_result_is_not_frozen_before_later_correction(self):
        self.history.observe('active', [self.peer, self.other], 'Invasion')
        self.history.begin_pvp_encounter('Invasion')
        self.assertEqual(self.history.finish_pvp_encounter('no_result', self.date, 'Invasion'), ('', None, None))
        self.storage.update_detection.assert_not_called()

    def test_shared_results_do_not_cross_provenance_or_reuse_an_old_event(self):
        history, storage = self.history, self.storage
        history.observe('active', [self.peer, self.other], 'Arena')
        history.begin_arena()
        history._arena['participants'][self.other['id']]['steam']['_directory_character'] = 'different-owner'
        self.assertTrue(history.finish_arena('victory', self.date))
        self.assertEqual(storage.update_detection.call_count, 1)
        self.assertEqual(storage.update_detection.call_args.args[0], 1)
        history.observe('active', [self.peer], 'Arena')
        history.begin_arena()
        self.assertTrue(history.finish_arena('defeat', self.date))
        self.assertNotEqual(storage.update_detection.call_args.args[0], 1)

    def test_sealed_multi_peer_arena_keeps_namespace_and_provenance(self):
        namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        self.history._directory_metadata = lambda _: {'_directory_character':'owner', '_directory_origin':'local'}
        self.history.observe('active', [self.peer, self.other], 'Arena', namespace=namespace)
        self.history.begin_arena(namespace=namespace)
        self.assertEqual(self.history.seal_arena_participant(), '')
        self.assertTrue(self.history.finish_arena('victory', self.date))
        self.assertEqual(self.storage.update_detection.call_count, 2)
        self.assertTrue(all(call.args[3].get('tracker_outcome') == 'victory' and
                            'outcome' not in call.args[3] for call in self.storage.update_detection.call_args_list))

    def test_reconnected_peer_gets_new_event_and_no_individual_result(self):
        self.history.observe('active', [self.peer, self.other], 'Invasion')
        self.history.begin_pvp_encounter('Invasion')
        self.history.observe('active', [], 'Invasion')
        self.history.observe('active', [self.peer], 'Invasion')
        self.history.finish_pvp_encounter('victory', self.date, 'Invasion')
        self.assertEqual({call.args[0] for call in self.storage.update_detection.call_args_list}, {2, 3})
        self.assertTrue(all('outcome' not in call.args[3] for call in self.storage.update_detection.call_args_list))

    def test_namespace_change_during_fight_never_rebinds_shared_result(self):
        local = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        other = types.SimpleNamespace(origin='http://127.0.0.1:8001')
        self.history._directory_metadata = lambda ns: {'_directory_character':'owner', '_directory_origin':ns.origin}
        self.history.observe('active', [self.peer, self.other], 'Defense', namespace=local)
        self.history.begin_pvp_encounter('Defense', namespace=local)
        self.history.observe('active', [self.peer, self.other], 'Defense', namespace=other)
        self.assertEqual(self.history.finish_pvp_encounter('defeat', self.date, 'Defense'), ('', None, None))
        self.storage.update_detection.assert_not_called()

    def test_failed_result_write_is_not_attributed_to_a_later_fight(self):
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        self.storage.update_detection.side_effect = [False, True]
        self.assertFalse(self.history.finish_arena('victory', self.date))
        self.history.begin_arena()
        self.assertTrue(self.history.finish_arena('defeat', self.date))
        first, second = self.storage.update_detection.call_args_list
        self.assertEqual((first.args[0], first.args[3]['outcome']), (1, 'victory'))
        self.assertEqual((second.args[0], second.args[3]['outcome']), (2, 'defeat'))

    def test_later_connection_correction_updates_same_observation(self):
        self.history.observe('active', [self.peer], 'Invasion')
        self.history.begin_pvp_encounter('Invasion')
        _, event_id, metadata = self.history.finish_pvp_encounter('no_result', self.date, 'Invasion')
        self.history.observe('active', [], 'Invasion')
        self.assertTrue(self.history.correct_pvp_no_result(event_id, metadata, 'Invasion'))
        self.assertEqual(self.storage.update_detection.call_args.args[0], event_id)
        self.assertEqual(self.storage.update_detection.call_args.args[3]['outcome'], 'connection_error')
        self.assertFalse(self.history.correct_pvp_no_result(event_id, dict(metadata, outcome='victory'), 'Invasion'))

    def test_invalid_result_does_not_touch_observation(self):
        self.history.observe('active', [self.peer], 'Defense')
        self.history.begin_pvp_encounter('Defense')
        with self.assertRaises(ValueError):
            self.history.finish_pvp_encounter('draw', self.date, 'Defense')
        self.storage.update_detection.assert_not_called()


if __name__ == '__main__':
    unittest.main()
