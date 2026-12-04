"""A confirmed game name remains visible even when it equals the Steam name."""
import unittest

from application.overlay_peer_roles import RoleTracker


class SameNameRoleCardTests(unittest.TestCase):
    def setUp(self):
        self.tracker = RoleTracker()
        self.host = {'id': '76561198000000001', 'name': 'Host'}
        self.invader = {'id': '76561198000000002', 'name': 'Invader'}
        self.ally = {'id': '76561198000000003', 'name': 'Ally'}
        self.hunter = {'id': '76561198000000004', 'name': 'Hunter'}

    def sight(self, peer, role, event, mode, relation):
        self.tracker.observe({'name': peer['name'], 'role': role, 'event': event,
                              'mode': mode, 'relation': relation})

    def assert_card(self, peer, role):
        card = self.tracker.annotate([peer])[0]
        self.assertEqual((card['role'], card.get('game_name')), (role, peer['name']))

    def test_defense_ally_invader_and_hunter_keep_equal_names(self):
        self.tracker.begin_defense_display()
        self.tracker.update_peers('active', [self.invader, self.ally, self.hunter])
        self.sight(self.invader, 'invader', 'invaded', 'Defense', 'opponent')
        self.sight(self.ally, 'ally', 'joined', 'Defense', 'ally')
        self.sight(self.hunter, 'hunter', 'joined', 'Defense', 'ally')
        for peer, role in ((self.invader, 'invader'), (self.ally, 'ally'), (self.hunter, 'hunter')):
            with self.subTest(role=role):
                self.assert_card(peer, role)

    def test_invasion_host_ally_hunter_and_coinvader_keep_equal_names(self):
        for role, event, relation in (('cooperator', 'joined', 'opponent'),
                                       ('hunter', 'joined', 'opponent'),
                                       ('invader', 'invaded', 'coinvader')):
            with self.subTest(role=role):
                self.tracker.clear()
                self.tracker.begin_invasion()
                token = self.tracker.update_peers('active', [self.host])
                self.tracker.set_invasion_steam_host(self.host['id'], token)
                self.tracker.observe_host(self.host['name'])
                self.assert_card(self.host, 'host')
                target = dict(self.ally, name='EqualName')
                token = self.tracker.update_peers('active', [self.host, target])
                self.tracker.set_invasion_steam_host(self.host['id'], token)
                self.sight(target, role, event, 'Invasion', relation)
                self.assert_card(target, role)

    def test_duplicated_steam_names_remain_ambiguous(self):
        namesake = dict(self.hunter, name=self.ally['name'])
        self.tracker.update_peers('active', [self.ally, namesake])
        self.sight(self.ally, 'ally', 'joined', 'Defense', 'ally')
        self.assertTrue(all(not card.get('game_name') for card in self.tracker.annotate([self.ally, namesake])))

    def test_equal_name_with_different_case_preserves_the_read_game_spelling(self):
        self.tracker.update_peers('active', [self.ally, self.hunter])
        self.tracker.observe({'name': 'aLLY', 'role': 'ally', 'event': 'joined',
                              'mode': 'Defense', 'relation': 'ally'})
        card = self.tracker.annotate([self.ally])[0]
        self.assertEqual((card['role'], card.get('game_name')), ('ally', 'aLLY'))

    def test_a_missing_game_name_is_not_invented_from_the_steam_name(self):
        self.tracker.update_peers('active', [self.ally])
        self.tracker.observe({'name': '', 'role': 'ally', 'event': 'joined',
                              'mode': 'Defense', 'relation': 'ally'})
        self.assertNotIn('game_name', self.tracker.annotate([self.ally])[0])


if __name__ == '__main__':
    unittest.main()
