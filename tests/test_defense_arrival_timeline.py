"""Arrival timing without game capture, network access or real user data."""
import unittest
from itertools import permutations

from application.defense_arrivals import _matching
from application.overlay_peer_roles import RoleTracker


class DefenseArrivalTimelineTests(unittest.TestCase):
    def test_assignment_uniqueness_agrees_with_exhaustive_small_graphs(self):
        # Compare with every possible bijection, independently of the matching
        # algorithm, including impossible and ambiguous candidate groups.
        for mask in range(1 << 9):
            options = {key: {ident for ident in range(3) if mask & (1 << (key * 3 + ident))}
                       for key in range(3)}
            possibilities = [values for values in permutations(range(3))
                             if all(ident in options[key] for key, ident in enumerate(values))]
            assignment = _matching(options)
            self.assertEqual(assignment is not None, bool(possibilities), options)
            if assignment is not None:
                for key, ident in assignment.items():
                    forced = all(values[key] == ident for values in possibilities)
                    self.assertEqual(_matching(options, forbidden=(key, ident)) is None, forced, options)

    def setUp(self):
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.peers = [{'id': f'7656119800000000{i}', 'name': f'Steam {i}'} for i in range(1, 4)]
        self.ally = dict(name='Allié en jeu', role='ally', event='joined', mode='Defense', relation='ally')
        self.first = dict(name='Envahisseur Un', role='invader', event='invaded', mode='Defense', relation='opponent')
        self.second = dict(self.first, name='Envahisseur Deux')
        self.roles.update_peers('active', [])

    def update(self, count):
        self.roles.update_peers('active', self.peers[:count])

    def notice(self, value):
        self.roles.stage_arrivals([value])
        self.roles.observe(value)

    def displayed(self):
        return [card['role'] for card in self.roles.annotate(self.peers)]

    def test_first_reading_preserves_ally_when_invader_precedes_confirmation(self):
        for invader_confirmed_first in (True, False):
            with self.subTest(invader_confirmed_first=invader_confirmed_first):
                self.setUp()
                self.update(1)
                self.roles.stage_arrivals([self.ally])
                self.assertEqual(self.displayed(), [None, None, None])
                self.now += 1
                self.update(2)
                if invader_confirmed_first:
                    self.notice(self.first)
                    self.assertEqual(self.displayed(), [None, None, None])
                self.roles.observe(self.ally)
                if not invader_confirmed_first:
                    self.notice(self.first)
                self.assertEqual(self.displayed(), ['ally', 'invader', None])
                self.now += 12
                self.update(3)
                self.notice(self.second)
                self.assertEqual(self.displayed(), ['ally', 'invader', 'invader'])
                self.assertEqual(self.roles.defense_invader_snapshot()['invaders'],
                                 frozenset(peer['id'] for peer in self.peers[1:]))

    def test_ocr_before_first_steam_peer_and_before_next_peer(self):
        self.notice(self.ally)
        self.now += 2
        self.update(1)
        self.assertEqual(self.displayed(), ['ally', None, None])
        self.notice(self.first)
        self.now += 2
        self.update(2)
        self.assertEqual(self.displayed(), ['ally', 'invader', None])

    def test_unresolved_pair_does_not_hide_independently_identifiable_third_arrival(self):
        self.update(1)
        self.now += 1
        self.update(2)
        self.notice(self.ally)
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])
        self.now += 12
        self.update(3)
        self.notice(self.second)
        self.assertEqual(self.displayed(), [None, None, 'invader'])
        self.assertEqual(self.roles.defense_invader_snapshot()['invaders'], frozenset([self.peers[2]['id']]))

    def test_new_unknown_peer_without_matching_notification_gets_no_role(self):
        self.update(1)
        self.notice(self.ally)
        self.update(2)
        self.notice(self.first)
        self.now += 12
        self.update(3)
        self.assertEqual(self.displayed(), ['ally', 'invader', None])

    def test_missing_old_notification_cannot_exclude_an_unknown_player(self):
        self.update(1)
        self.now += 1
        self.update(2)
        self.notice(self.ally)
        self.now += 12
        self.update(3)
        self.notice(self.second)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_repeated_frames_do_not_count_as_multiple_arrivals(self):
        self.update(1)
        self.now += 1
        self.update(2)
        for _ in range(5):
            self.notice(self.first)
        self.update(3)
        self.notice(self.second)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_reading_that_was_never_confirmed_cannot_resolve_another_role(self):
        self.update(1)
        self.roles.stage_arrivals([self.ally])
        self.update(2)
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])
        self.now += 16
        self.notice(self.ally)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_confirmation_does_not_steal_a_peer_from_a_competing_unconfirmed_reading(self):
        self.update(1)
        self.roles.stage_arrivals([self.ally])
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_loss_or_ambiguous_snapshot_never_narrows_candidates(self):
        for interrupted in ('disconnected', 'renamed', 'invalid', 'duplicate', 'starting', 'stopped', 'world'):
            with self.subTest(interrupted=interrupted):
                self.setUp()
                self.update(1)
                self.roles.stage_arrivals([self.ally])
                self.update(2)
                self.notice(self.first)
                if interrupted == 'disconnected':
                    self.roles.update_peers('active', [self.peers[1]])
                elif interrupted == 'renamed':
                    self.roles.update_peers('active', [dict(self.peers[0], name='Changed'), self.peers[1]])
                elif interrupted == 'invalid':
                    self.roles.update_peers('active', [self.peers[0], {'name': 'Unknown'}])
                elif interrupted == 'duplicate':
                    self.roles.update_peers('active', [self.peers[0], dict(self.peers[0])])
                elif interrupted == 'world':
                    self.roles.begin_arena()
                else:
                    self.roles.update_peers(interrupted, [])
                self.update(2)
                self.assertEqual(self.displayed(), [None, None, None])

    def test_placeholder_name_completion_can_resolve_the_pending_pair(self):
        self.peers[0]['name'] = self.peers[0]['id']
        self.update(1)
        self.update(2)
        self.notice(self.ally)
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])
        self.peers[0]['name'] = self.ally['name']
        self.update(2)
        self.assertEqual(self.displayed(), ['ally', 'invader', None])

    def test_pending_confirmations_are_bounded_and_do_not_extend_on_repeats(self):
        self.update(1)
        self.update(2)
        self.notice(self.ally)
        self.notice(self.first)
        self.now += 59
        self.notice(self.ally)
        self.notice(self.first)
        self.now += 2
        self.update(3)
        self.notice(self.second)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_old_connected_peer_is_not_reclassified_after_its_arrival_window(self):
        self.update(1)
        self.notice(self.ally)
        self.update(2)
        self.now += 61
        self.notice(self.first)
        self.assertEqual(self.displayed(), ['ally', None, None])

    def test_departure_before_confirmation_discards_the_first_reading(self):
        self.update(1)
        self.roles.stage_arrivals([self.ally])
        self.roles.observe(dict(self.ally, event='left'))
        self.update(2)
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_non_defense_and_unconfirmed_invocation_do_not_stage_roles(self):
        for changed in ({'event': 'summoning'}, {'mode': 'Invasion'}, {'relation': 'unknown'}):
            with self.subTest(changed=changed):
                self.setUp()
                self.update(1)
                self.notice(dict(self.ally, **changed))
                self.assertEqual(self.displayed(), [None, None, None])

    def test_conflicting_roles_for_one_unresolved_game_name_remain_unknown(self):
        self.update(1)
        self.roles.stage_arrivals([self.ally])
        self.update(2)
        self.notice(dict(self.first, name=self.ally['name']))
        self.roles.observe(self.ally)
        self.assertEqual(self.displayed(), [None, None, None])

    def test_candidate_limit_cannot_fall_back_to_assigning_the_only_peer(self):
        self.update(1)
        for number in range(17):
            self.roles.stage_arrivals([dict(self.ally, name=f'Unconfirmed {number}')])
        self.notice(self.first)
        self.assertEqual(self.displayed(), [None, None, None])
