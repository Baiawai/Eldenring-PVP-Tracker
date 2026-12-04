"""Synthetic correlation tests: no game, Steam, database or user data."""
import unittest

from application.pvp_death_correlation import DeathCorrelation

E = '76561198000000001'
A = '76561198000000002'
H = '76561198000000003'


class DeathCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.world = object()
        self.matcher = DeathCorrelation(clock=lambda: self.now)
        self.peers = {E: {'role': None}, A: {'role': 'ally', 'game_name': 'Friend'}, H: {'role': 'host'}}
        self.snapshot(self.peers)

    def snapshot(self, peers, status='active', world=None, complete=True):
        return self.matcher.snapshot(self.world if world is None else world, status, peers, complete=complete)

    def death(self, receipt=1, role='invader', name='Enemy'):
        return self.matcher.death(self.world, receipt=receipt, role=role, game_name=name)

    def advance(self, seconds, peers):
        result = None
        while seconds:
            step = min(4, seconds)
            self.now += step
            seconds -= step
            result = self.snapshot(peers)
        return result

    def test_one_compatible_exit_correlates_only_after_entire_window(self):
        self.assertTrue(self.death())
        self.assertIsNone(self.advance(8, self.peers))
        self.now += 4
        self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))
        self.assertIsNone(self.advance(7, {A: self.peers[A], H: self.peers[H]}))
        self.now += 1
        result = self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.assertEqual((result['receipt'], result['steam_id'], result['role']), (1, E, 'invader'))
        self.assertEqual(result['death_peers'], frozenset((E, A, H)))
        self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))

    def test_multiple_departures_or_arrival_cancel(self):
        for transition in ({H: self.peers[H]}, {**self.peers, '76561198000000004': {'role': None}}):
            with self.subTest(transition=transition):
                self.setUp()
                self.assertTrue(self.death())
                self.now += 3
                self.assertIsNone(self.snapshot(transition))
                self.now += 25
                self.assertIsNone(self.snapshot(transition))

    def test_compatible_death_followed_by_second_exit_is_ambiguous(self):
        self.assertTrue(self.death())
        self.now += 3
        self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.now += 3
        self.snapshot({H: self.peers[H]})
        self.now += 20
        self.assertIsNone(self.snapshot({H: self.peers[H]}))

    def test_already_bound_other_role_or_host_cannot_be_victim(self):
        self.assertTrue(self.death())
        self.now += 1
        self.snapshot({E: self.peers[E], H: self.peers[H]})
        self.now += 21
        self.assertIsNone(self.snapshot({E: self.peers[E], H: self.peers[H]}))

    def test_concurrent_distinct_deaths_do_not_claim_departure(self):
        self.assertTrue(self.death())
        self.assertFalse(self.death(receipt=2, role='ally', name='Friend'))
        self.assertFalse(self.death(receipt=3, role='hunter', name='Third'))
        self.now += 2
        self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.now += 20
        self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))

    def test_repeated_receipt_does_not_cancel(self):
        self.assertTrue(self.death())
        self.assertFalse(self.death())
        self.now += 3
        self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.assertEqual(self.advance(18, {A: self.peers[A], H: self.peers[H]})['steam_id'], E)

    def test_silent_snapshot_gap_invalidates_pending_correlation(self):
        self.assertTrue(self.death())
        self.now += 3
        self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.now += 6
        self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))
        self.assertIsNone(self.advance(15, {A: self.peers[A], H: self.peers[H]}))

    def test_gap_incomplete_or_world_change_clears(self):
        for case in ('gap', 'incomplete', 'world'):
            with self.subTest(case=case):
                self.setUp()
                self.assertTrue(self.death())
                self.now += 3
                if case == 'gap':
                    self.snapshot({}, status='starting')
                elif case == 'incomplete':
                    self.snapshot({}, complete=False)
                else:
                    self.snapshot(self.peers, world=object())
                self.now += 20
                self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))

    def test_first_exit_seen_after_deadline_is_not_attributed(self):
        self.assertTrue(self.death())
        self.now += 21
        self.assertIsNone(self.snapshot({A: self.peers[A], H: self.peers[H]}))

    def test_reconnect_before_deadline_cancels(self):
        self.assertTrue(self.death())
        self.now += 3
        self.snapshot({A: self.peers[A], H: self.peers[H]})
        self.now += 2
        self.snapshot(self.peers)
        self.now += 20
        self.assertIsNone(self.snapshot(self.peers))


if __name__ == '__main__':
    unittest.main()
