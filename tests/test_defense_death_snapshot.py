"""Synthetic checks for the exact participant snapshot at an invader death."""
import threading
import unittest

from application.overlay_peer_roles import RoleTracker


class DefenseDeathSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.tracker = RoleTracker(clock=lambda: self.now)
        self.invader = {'id': '76561198000000001', 'name': 'Steam One'}
        self.ally = {'id': '76561198000000002', 'name': 'Steam Two'}
        self.hunter = {'id': '76561198000000003', 'name': 'Steam Three'}
        self.other = {'id': '76561198000000004', 'name': 'Steam Four'}
        self.invader_arrival = {'name': 'Invader Character', 'role': 'invader', 'event': 'invaded',
                                'mode': 'Defense', 'relation': 'opponent'}
        self.ally_arrival = {'name': 'Ally Character', 'role': 'ally', 'event': 'joined',
                             'mode': 'Defense', 'relation': 'ally'}
        self.hunter_arrival = {'name': 'Hunter Character', 'role': 'hunter', 'event': 'joined',
                               'mode': 'Defense', 'relation': 'ally'}
        self.death = {**self.invader_arrival, 'event': 'died'}

    def bind_participants(self):
        self.tracker.update_peers('active', [self.invader])
        self.tracker.observe(self.invader_arrival)
        self.tracker.update_peers('active', [self.invader, self.ally])
        self.tracker.observe(self.ally_arrival)
        self.tracker.update_peers('active', [self.invader, self.ally, self.hunter])
        self.tracker.observe(self.hunter_arrival)

    def snapshot(self, sighting=None):
        return self.tracker.with_defense_death_snapshot(sighting or self.death, lambda evidence: evidence)

    def test_only_the_linked_invader_and_present_allies_are_returned(self):
        self.bind_participants()
        self.tracker.update_peers('active', [self.invader, self.ally, self.hunter, self.other])
        result = self.snapshot()
        self.assertEqual(result['invader_id'], self.invader['id'])
        self.assertIs(result['departed'], False)
        self.assertEqual(result['peers'], frozenset(p['id'] for p in (self.invader, self.ally, self.hunter, self.other)))
        self.assertEqual(result['allies'], ((self.ally['id'], 'ally'), (self.hunter['id'], 'hunter')))
        self.assertNotIn('Character', repr(result))
        self.assertNotIn(self.other['id'], [ident for ident, _ in result['allies']])

    def test_unknown_ocr_context_can_only_use_a_preexisting_defense_binding(self):
        self.bind_participants()
        after_individual_fight = {**self.death, 'mode': 'Unknown', 'relation': 'unknown'}
        self.assertEqual(self.snapshot(after_individual_fight)['invader_id'], self.invader['id'])
        self.assertIsNone(self.snapshot({**after_individual_fight, 'name': 'Unlinked Character'}))
        self.assertIsNone(self.snapshot({**after_individual_fight, 'relation': 'coinvader'}))
        self.assertIsNone(self.snapshot({**after_individual_fight, 'mode': 'Invasion'}))

    def test_steam_name_without_role_binding_is_not_a_death_association(self):
        self.tracker.update_peers('active', [self.invader])
        same_as_steam = {**self.death, 'name': self.invader['name']}
        self.assertIsNone(self.snapshot(same_as_steam))

    def test_departed_or_disconnected_players_are_not_counted_as_allies(self):
        self.bind_participants()
        self.tracker.observe({**self.ally_arrival, 'event': 'left'})
        self.tracker.update_peers('active', [self.invader, self.ally])
        result = self.snapshot()
        self.assertEqual(result['invader_id'], self.invader['id'])
        self.assertEqual(result['allies'], ())
        self.tracker.update_peers('active', [self.ally])
        after_disconnect = self.snapshot()
        self.assertIs(after_disconnect['departed'], True)
        self.assertEqual(after_disconnect['allies'], ())

    def test_incomplete_or_conflicting_peer_snapshot_fails_closed(self):
        self.bind_participants()
        duplicate = {'id': self.other['id'], 'name': self.invader['name']}
        self.tracker.update_peers('active', [self.invader, self.ally, self.hunter, duplicate])
        self.assertIsNone(self.snapshot())
        self.tracker.update_peers('starting', [])
        self.assertIsNone(self.snapshot())

    def test_retired_namesake_still_connected_makes_death_ambiguous(self):
        self.tracker.update_peers('active', [self.invader])
        self.tracker.observe(self.invader_arrival)
        self.tracker.observe(self.death)
        namesake = {**self.ally, 'name': self.invader_arrival['name']}
        self.tracker.update_peers('active', [self.invader, namesake])
        self.tracker.observe(self.invader_arrival)
        self.assertEqual(self.tracker.annotate([namesake])[0]['role'], 'invader')
        self.assertIsNone(self.snapshot())

    def test_two_bindings_to_same_game_ally_do_not_claim_two_winners(self):
        self.tracker.update_peers('active', [self.invader])
        self.tracker.observe(self.invader_arrival)
        self.tracker.update_peers('active', [self.invader, self.ally])
        self.tracker.observe(self.ally_arrival)
        namesake = {**self.hunter, 'name': self.ally_arrival['name']}
        self.tracker.update_peers('active', [self.invader, self.ally, namesake])
        self.tracker.observe(self.ally_arrival)
        self.assertEqual([x['role'] for x in self.tracker.annotate([self.ally, namesake])], ['ally', 'ally'])
        self.assertEqual(self.snapshot()['allies'], ())

    def test_snapshot_callback_holds_role_lock_until_history_checks_complete(self):
        self.bind_participants()
        entered, release, updated = threading.Event(), threading.Event(), threading.Event()
        results = []

        def capture():
            def callback(evidence):
                results.append(evidence)
                entered.set()
                self.assertTrue(release.wait(2))
            self.tracker.with_defense_death_snapshot(self.death, callback)

        def update():
            self.tracker.update_peers('active', [self.ally])
            updated.set()

        first = threading.Thread(target=capture)
        second = threading.Thread(target=update)
        first.start()
        self.assertTrue(entered.wait(2))
        second.start()
        self.assertFalse(updated.wait(.05))
        release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertTrue(updated.is_set())
        self.assertEqual(results[0]['invader_id'], self.invader['id'])

    def test_disconnect_before_ocr_retains_only_previously_bound_present_allies(self):
        self.bind_participants()
        self.now += 1
        self.tracker.update_peers('active', [self.ally, self.hunter])
        result = self.snapshot({**self.death, 'mode': 'Unknown', 'relation': 'unknown'})
        self.assertIs(result['departed'], True)
        self.assertEqual(result['invader_id'], self.invader['id'])
        self.assertEqual(result['departed_at'], self.now)
        self.assertEqual(result['previous_peers'], frozenset(p['id'] for p in (self.invader, self.ally, self.hunter)))
        self.assertEqual(result['peers'], frozenset((self.ally['id'], self.hunter['id'])))
        self.assertEqual(result['allies'], ((self.ally['id'], 'ally'), (self.hunter['id'], 'hunter')))
        self.assertNotIn('Character', repr(result))

    def test_last_peer_can_be_identified_for_short_result_finalization(self):
        self.tracker.update_peers('active', [self.invader])
        self.tracker.observe(self.invader_arrival)
        self.tracker.update_peers('active', [])
        result = self.snapshot()
        self.assertIs(result['departed'], True)
        self.assertEqual(result['peers'], frozenset())
        self.assertEqual(result['allies'], ())
        self.now += 15
        self.assertIsNotNone(self.snapshot())
        self.now += .01
        self.assertIsNone(self.snapshot())

    def test_witness_is_invalidated_by_reconnect_new_peer_or_observation_gap(self):
        for change in ('reconnect', 'new_peer', 'starting', 'disabled', 'incomplete', 'arena', 'invasion'):
            with self.subTest(change=change):
                self.setUp()
                self.bind_participants()
                self.tracker.update_peers('active', [self.ally, self.hunter])
                self.assertIsNotNone(self.snapshot())
                if change == 'reconnect':
                    self.tracker.update_peers('active', [self.invader, self.ally, self.hunter])
                elif change == 'new_peer':
                    self.tracker.update_peers('active', [self.ally, self.hunter, self.other])
                elif change == 'starting':
                    self.tracker.update_peers('starting', [])
                elif change == 'disabled':
                    self.tracker.update_peers('disabled', [])
                elif change == 'incomplete':
                    self.tracker.update_peers('active', [self.ally, dict(self.hunter, name=self.ally['name'])])
                elif change == 'arena':
                    self.tracker.begin_arena()
                else:
                    self.tracker.begin_invasion()
                result = self.snapshot()
                self.assertTrue(result is None or result['invader_id'] is None)
                self.assertIsNone(self.snapshot({**self.death, 'mode': 'Unknown', 'relation': 'unknown'}))

    def test_departed_ally_is_not_counted_even_if_steam_connection_remains(self):
        self.bind_participants()
        self.tracker.update_peers('active', [self.ally, self.hunter])
        self.tracker.observe({**self.ally_arrival, 'event': 'left'})
        self.tracker.observe({**self.hunter_arrival, 'event': 'completed'})
        result = self.snapshot()
        self.assertIs(result['departed'], True)
        self.assertEqual(result['allies'], ())

    def test_new_role_binding_after_invader_departure_is_not_counted(self):
        self.tracker.update_peers('active', [self.invader])
        self.tracker.observe(self.invader_arrival)
        self.tracker.update_peers('active', [self.invader, self.ally])
        self.tracker.update_peers('active', [self.ally])
        self.tracker.observe({**self.ally_arrival, 'name': self.ally['name']})
        result = self.snapshot()
        self.assertIs(result['departed'], True)
        self.assertEqual(result['allies'], ())

    def test_death_or_new_arrival_for_same_game_name_consumes_witness(self):
        for event in ('died', 'invaded'):
            with self.subTest(event=event):
                self.setUp()
                self.bind_participants()
                self.tracker.update_peers('active', [self.ally, self.hunter])
                self.assertIsNotNone(self.snapshot())
                self.tracker.observe({**self.invader_arrival, 'event': event})
                result = self.snapshot()
                self.assertTrue(result is None or result['invader_id'] is None)
                self.assertIsNone(self.snapshot({**self.death, 'mode': 'Unknown', 'relation': 'unknown'}))

    def test_explicit_defense_death_can_keep_allies_without_naming_an_ambiguous_invader(self):
        self.bind_participants()
        result = self.snapshot({**self.death, 'name': 'Unidentified Character'})
        self.assertIsNone(result['invader_id'])
        self.assertIs(result['unidentified'], True)
        self.assertEqual(result['allies'], ((self.ally['id'], 'ally'), (self.hunter['id'], 'hunter')))
        self.assertNotIn('Character', repr(result))
        self.assertIsNone(self.snapshot({**self.death, 'name': 'Unidentified Character', 'mode': 'Unknown', 'relation': 'unknown'}))
        self.assertIsNone(self.snapshot({**self.death, 'name': 'Unidentified Character', 'mode': 'Invasion', 'relation': 'coinvader'}))

    def test_unidentified_target_namesake_is_not_counted_as_an_ally(self):
        self.bind_participants()
        result = self.snapshot({**self.death, 'name': self.ally_arrival['name']})
        self.assertIsNone(result['invader_id'])
        self.assertEqual(result['allies'], ((self.hunter['id'], 'hunter'),))


if __name__ == '__main__':
    unittest.main()
