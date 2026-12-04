"""Exercise the correlation with the real RoleTracker snapshot lifecycle."""
import unittest

from application.overlay_peer_roles import RoleTracker


class RoleCorrelationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.player = {'id': '76561198000000001', 'name': 'Different Steam Name'}
        self.death = {'name': 'Game Character', 'role': 'invader', 'event': 'died',
                      'relation': 'opponent', 'mode': 'Defense'}
        self.roles.update_peers('active', [self.player])

    def step(self, peers, seconds=1):
        self.now += seconds
        self.roles.update_peers('active', peers)

    def test_confirmed_ocr_then_one_exit_is_queued_only_after_window(self):
        receipt = ('event', 3)
        self.assertTrue(self.roles.stage_unidentified_death(self.death, receipt))
        self.roles.observe(self.death)
        self.step([], 2)
        self.assertEqual(self.roles.take_death_correlations(), [])
        for _ in range(18):
            self.step([])
        result = self.roles.take_death_correlations()
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]['receipt'], result[0]['steam_id'], result[0]['role']),
                         (receipt, self.player['id'], 'invader'))
        self.assertEqual(self.roles.take_death_correlations(), [])

    def test_new_world_cancels_pending_death(self):
        self.assertTrue(self.roles.stage_unidentified_death(self.death, 1))
        self.roles.begin_invasion()
        self.step([])
        for _ in range(21):
            self.step([])
        self.assertEqual(self.roles.take_death_correlations(), [])

    def test_non_active_peer_tracking_cancels_pending_death(self):
        self.assertTrue(self.roles.stage_unidentified_death(self.death, 1))
        self.roles.update_peers('starting', [])
        for _ in range(21):
            self.step([])
        self.assertEqual(self.roles.take_death_correlations(), [])

    def test_unrelated_or_unconfirmed_deaths_do_not_start_correlation(self):
        self.assertFalse(self.roles.stage_unidentified_death({**self.death, 'mode': 'Unknown'}, 1))
        self.assertFalse(self.roles.stage_unidentified_death({**self.death, 'event': 'invaded'}, 1))
        self.assertFalse(self.roles.stage_unidentified_death({**self.death, 'name': ''}, 1))

    def test_retired_player_remains_carrier_not_eligible_winner(self):
        friend = {'id': '76561198000000002', 'name': 'Friend'}
        self.roles.update_peers('active', [self.player, friend])
        self.roles.observe({'name': 'Friend', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.observe({'name': 'Friend', 'role': 'ally', 'event': 'died',
                            'mode': 'Defense', 'relation': 'ally'})
        evidence = self.roles.with_pvp_death_snapshot(self.death, lambda snapshot: snapshot)
        self.assertEqual(evidence['roles'][friend['id']]['role'], 'unknown')
        self.assertIn(friend['id'], evidence['peers'])

    def test_two_bindings_with_the_same_game_name_are_not_associated(self):
        other = {'id': '76561198000000002', 'name': 'Other Steam'}
        self.roles.update_peers('active', [self.player, other])
        self.roles._bindings[self.player['id']] = ('different steam name', 'invader', 'same', 'Same')
        self.roles._bindings[other['id']] = ('other steam', 'ally', 'same', 'Same')
        self.assertFalse(self.roles.with_pvp_death_snapshot({**self.death, 'name': 'Same'}, lambda _x: True))


if __name__ == '__main__':
    unittest.main()
