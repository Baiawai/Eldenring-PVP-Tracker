"""Arena role inference uses only current, unambiguous synthetic peers."""
import importlib.util
import itertools
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from application.overlay_peer_roles import RoleTracker, annotate_arena_duelist


def load_history():
    history = types.ModuleType('application.detection_history')
    identifiers = itertools.count(1)
    history.record_detection = Mock(side_effect=lambda *args: next(identifiers))
    history.update_detection = Mock(return_value=True)
    path = Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py'
    spec = importlib.util.spec_from_file_location('application._arena_history_test', path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'application.detection_history': history}):
        spec.loader.exec_module(module)
    return module, history


class ArenaOverlayRolesTests(unittest.TestCase):
    def setUp(self):
        self.history, self.storage = load_history()
        self.peer = {'id': '76561198000000001', 'name': 'Player'}
        self.other = {'id': '76561198000000002', 'name': 'Other'}

    def test_current_unique_participant_is_read_without_side_effects(self):
        self.assertEqual(self.history.active_arena_participant_id(), '')
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        before = self.storage.record_detection.call_count
        self.assertEqual(self.history.active_arena_participant_id(), self.peer['id'])
        self.assertEqual(self.storage.record_detection.call_count, before)
        self.history.seal_arena_participant()
        self.assertEqual(self.history.active_arena_participant_id(), '')

    def test_disconnect_and_reconnect_cannot_revive_stale_participant(self):
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        self.history.observe('active', [], 'Arena')
        self.assertEqual(self.history.active_arena_participant_id(), '')
        self.history.observe('active', [self.peer], 'Arena')
        self.assertEqual(self.history.active_arena_participant_id(), '')
        self.history.cancel_arena()
        self.assertEqual(self.history.active_arena_participant_id(), '')

    def test_more_than_one_peer_remains_ambiguous_for_the_encounter(self):
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        self.history.observe('active', [self.peer, self.other], 'Arena')
        self.assertEqual(self.history.active_arena_participant_id(), '')
        self.history.observe('active', [self.peer], 'Arena')
        self.assertEqual(self.history.active_arena_participant_id(), '')

    def test_arena_annotation_requires_active_tracking_and_matching_unique_peer(self):
        card = dict(self.peer, role='invader')
        flags = dict(mode='Arena', mode_detected=True, running=True, ready=True,
                     error=False, fight=True, participant_id=self.peer['id'])
        self.assertEqual(annotate_arena_duelist([card], **flags)[0]['role'], 'duelist')
        for key, value in [('running', False), ('ready', False), ('error', True),
                           ('participant_id', ''),
                           ('participant_id', self.other['id'])]:
            with self.subTest(key=key, value=value):
                self.assertIsNone(annotate_arena_duelist([card], **dict(flags, **{key: value}))[0]['role'])
        self.assertEqual(annotate_arena_duelist([card], **dict(flags, fight=False))[0]['role'], 'duelist')
        both = annotate_arena_duelist([card, self.other], **flags)
        self.assertTrue(all(item['role'] is None for item in both))
        self.assertEqual(annotate_arena_duelist([card], **dict(flags, mode='Defense'))[0]['role'], 'invader')
        self.assertEqual(card['role'], 'invader')

    def test_confirmed_ally_remains_visible_after_arena_while_no_fight_is_active(self):
        tracker = RoleTracker()
        tracker.update_peers('active', [self.peer])
        tracker.observe({'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                         'mode': 'Defense', 'relation': 'ally'})
        ally = tracker.annotate([self.peer])[0]
        stale = dict(self.other, role='invader', game_name='Ancien envahisseur')
        flags = dict(mode='Arena', mode_detected=True, running=True, ready=True,
                     error=False, fight=False, participant_id='')
        cards = annotate_arena_duelist([ally, stale], **flags)
        self.assertEqual((cards[0]['role'], cards[0]['game_name']), ('ally', 'Nom en jeu'))
        self.assertIsNone(cards[1]['role'])
        self.assertNotIn('game_name', cards[1])
        self.assertEqual(stale['role'], 'invader')
        for key, value in [('fight', True), ('running', False), ('ready', False), ('error', True)]:
            with self.subTest(key=key):
                card = annotate_arena_duelist([ally], **dict(flags, **{key: value}))[0]
                self.assertIsNone(card['role'])
                self.assertNotIn('game_name', card)

    def test_completed_duel_keeps_color_only_for_connected_observed_opponent(self):
        tracker = RoleTracker()
        tracker.update_peers('active', [self.peer])
        self.history.observe('active', [self.peer], 'Arena')
        self.history.begin_arena()
        tracker.remember_arena_duelist_verified(self.history.active_arena_participant_id)
        self.history.seal_arena_participant()
        self.assertEqual(self.history.active_arena_participant_id(), '')
        self.history.finish_arena('victory', '2026-12-03 15:00:00')
        flags = dict(mode='Arena', mode_detected=True, running=True, ready=True,
                     error=False, fight=False, participant_id=tracker.display_arena_duelist_id())
        cards = annotate_arena_duelist(tracker.annotate([self.peer]), **flags)
        self.assertEqual(cards[0]['role'], 'duelist')
        # A visual memory is never a new active arena participant/result.
        self.assertEqual(self.history.active_arena_participant_id(), '')
        tracker.update_peers('active', [])
        tracker.update_peers('active', [self.peer])
        self.assertEqual(tracker.display_arena_duelist_id(), '')
        self.assertIsNone(annotate_arena_duelist(tracker.annotate([self.peer]),
                          **dict(flags, participant_id=''))[0]['role'])

    def test_new_world_or_new_confirmed_role_replaces_old_arena_color(self):
        for transition in ('arena', 'invasion', 'defense', 'new_role'):
            with self.subTest(transition=transition):
                tracker = RoleTracker()
                tracker.update_peers('active', [self.peer])
                tracker.remember_arena_duelist_verified(lambda: self.peer['id'])
                if transition == 'arena':
                    tracker.begin_arena()
                elif transition == 'invasion':
                    tracker.begin_invasion()
                elif transition == 'defense':
                    tracker.begin_defense_display()
                else:
                    tracker.observe({'name': 'Player', 'role': 'ally', 'event': 'joined',
                                     'mode': 'Defense', 'relation': 'ally'})
                self.assertEqual(tracker.display_arena_duelist_id(), '')

    def test_retained_duelist_survives_initial_steam_name_resolution_only(self):
        tracker = RoleTracker()
        unresolved = {'id': self.peer['id'], 'name': self.peer['id']}
        tracker.update_peers('active', [unresolved])
        tracker.remember_arena_duelist_verified(lambda: self.peer['id'])
        self.assertEqual(tracker.annotate([unresolved])[0]['role'], 'duelist')
        tracker.update_peers('active', [self.peer])
        self.assertEqual(tracker.display_arena_duelist_id(), self.peer['id'])
        self.assertEqual(tracker.annotate([self.peer])[0]['role'], 'duelist')
        changed = dict(self.peer, name='Changed after resolution')
        tracker.update_peers('active', [changed])
        self.assertEqual(tracker.display_arena_duelist_id(), '')
        self.assertIsNone(tracker.annotate([changed])[0]['role'])


if __name__ == '__main__':
    unittest.main()
