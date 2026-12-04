"""Steam-owner proof may resolve an initially ambiguous invasion host name."""
import unittest

from application.overlay_peer_roles import RoleTracker


class InvasionHostGameNameTests(unittest.TestCase):
    def setUp(self):
        self.tracker = RoleTracker()
        self.host = {'id': '76561198000000001', 'name': 'Steam host'}
        self.other = {'id': '76561198000000002', 'name': 'Steam visitor'}
        self.tracker.begin_invasion()
        self.token = self.tracker.update_peers('active', [self.host, self.other])

    def cards(self):
        return self.tracker.annotate([self.host, self.other])

    def prove_host(self, peer=None, token=None):
        self.tracker.set_invasion_steam_host(peer or self.host['id'], token or self.token)

    def test_owner_proof_resolves_ambiguous_snapshot_and_preserves_no_name(self):
        self.tracker.observe_host('NO NAME')
        self.assertTrue(all('game_name' not in card for card in self.cards()))
        self.prove_host()
        self.tracker.observe_host('NO NAME')
        host, other = self.cards()
        self.assertEqual((host['role'], host['game_name']), ('host', 'NO NAME'))
        self.assertNotIn('game_name', other)

    def test_first_peer_can_be_an_ally_before_the_verified_host_joins(self):
        self.tracker.clear()
        self.tracker.begin_invasion()
        self.token = self.tracker.update_peers('active', [self.other])
        self.tracker.observe_host('NO NAME')
        self.assertNotIn('game_name', self.tracker.annotate([self.other])[0])
        self.token = self.tracker.update_peers('active', [self.other, self.host])
        self.prove_host()
        self.tracker.observe_host('NO NAME')
        other, host = self.tracker.annotate([self.other, self.host])
        self.assertNotEqual(other.get('role'), 'host')
        self.assertNotIn('game_name', other)
        self.assertEqual((host['role'], host['game_name']), ('host', 'NO NAME'))

    def test_owner_proof_resolves_after_provisional_peer_leaves(self):
        self.tracker.clear()
        self.tracker.begin_invasion()
        self.token = self.tracker.update_peers('active', [self.other])
        self.tracker.observe_host('Game host')
        self.token = self.tracker.update_peers('active', [self.host])
        self.prove_host()
        self.tracker.observe_host('Game host')
        host = self.tracker.annotate([self.host])[0]
        self.assertEqual((host['role'], host['game_name']), ('host', 'Game host'))

    def test_owner_proof_resolves_after_provisional_peer_conflicts_with_ally(self):
        self.tracker.clear()
        self.tracker.begin_invasion()
        self.token = self.tracker.update_peers('active', [self.other])
        self.tracker.observe_host('Game host')
        self.tracker.observe({'name': self.other['name'], 'role': 'cooperator',
                              'event': 'joined', 'mode': 'Invasion', 'relation': 'opponent'})
        self.token = self.tracker.update_peers('active', [self.other, self.host])
        self.prove_host()
        self.tracker.observe_host('Game host')
        other, host = self.tracker.annotate([self.other, self.host])
        self.assertNotEqual(other.get('role'), 'host')
        self.assertNotEqual(other.get('game_name'), 'Game host')
        self.assertEqual((host['role'], host['game_name']), ('host', 'Game host'))

    def test_stale_snapshot_or_missing_owner_never_resolves(self):
        self.tracker.observe_host('Game host')
        old_token = self.token
        self.token = self.tracker.update_peers('active', [self.host, self.other])
        self.prove_host(token=old_token)
        self.tracker.observe_host('Game host')
        self.assertTrue(all('game_name' not in card for card in self.cards()))
        self.tracker.set_invasion_steam_host('', self.token)
        self.tracker.observe_host('Game host')
        self.assertTrue(all('game_name' not in card for card in self.cards()))

    def test_other_role_conflict_does_not_make_host_or_copy_game_name(self):
        self.tracker.observe({'name': 'Steam host', 'role': 'cooperator',
                              'event': 'joined', 'mode': 'Invasion', 'relation': 'opponent'})
        self.tracker.observe_host('Game host')
        self.prove_host()
        self.tracker.observe_host('Game host')
        host, _ = self.cards()
        self.assertNotEqual(host.get('role'), 'host')
        self.assertNotEqual(host.get('game_name'), 'Game host')

    def test_no_transfer_after_original_host_leaves_or_changes_name(self):
        self.tracker.observe_host('Game host')
        self.prove_host()
        self.tracker.observe_host('Game host')
        self.assertEqual(self.cards()[0]['game_name'], 'Game host')
        self.token = self.tracker.update_peers('active', [self.other])
        self.prove_host(peer=self.other['id'])
        self.tracker.observe_host('Game host')
        self.assertNotIn('game_name', self.tracker.annotate([self.other])[0])

        self.setUp()
        self.tracker.observe_host('Game host')
        self.prove_host()
        self.tracker.observe_host('Game host')
        changed = dict(self.host, name='Changed Steam name')
        self.token = self.tracker.update_peers('active', [changed, self.other])
        self.prove_host()
        self.tracker.observe_host('Game host')
        self.assertNotIn('game_name', self.tracker.annotate([changed])[0])

    def test_new_invasion_clears_previous_host_name(self):
        self.tracker.observe_host('Old host')
        self.prove_host()
        self.tracker.observe_host('Old host')
        self.tracker.end_invasion()
        self.tracker.begin_invasion()
        self.assertTrue(all('game_name' not in card for card in self.cards()))


if __name__ == '__main__':
    unittest.main()
