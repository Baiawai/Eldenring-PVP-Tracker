import unittest

from application.overlay_peer_roles import RoleTracker


class PeerRoleDisplayRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tracker = RoleTracker()
        self.peer = {'id': '76561198000000001', 'name': 'Alice'}
        self.tracker.update_peers('active', [self.peer])

    def role(self):
        return self.tracker.annotate([self.peer])[0]['role']

    def notice(self, role, event, mode='Defense'):
        return {'name': 'Alice', 'role': role, 'event': event, 'mode': mode,
                'relation': 'opponent' if role in ('invader', 'cooperator') or mode == 'Invasion' else 'ally'}

    def test_death_keeps_colour_without_leaving_active_role_evidence(self):
        for role, start, mode in (('ally', 'joined', 'Defense'),
                                  ('invader', 'invaded', 'Defense'),
                                  ('cooperator', 'joined', 'Invasion'),
                                  ('hunter', 'joined', 'Invasion')):
            with self.subTest(role=role):
                tracker = self.tracker = RoleTracker()
                tracker.update_peers('active', [self.peer])
                tracker.observe(self.notice(role, start, mode))
                self.assertEqual(self.role(), role)
                tracker.observe(self.notice(role, 'died', mode))
                self.assertEqual(self.role(), role)
                self.assertNotIn(self.peer['id'], tracker._bindings)
                self.assertNotIn(self.peer['id'], tracker.defense_invader_snapshot()['invaders'])
                self.assertIsNone(tracker.with_defense_death_snapshot(self.notice(role, 'died', mode), lambda value: value))

    def test_departure_keeps_only_the_display_until_steam_disconnects(self):
        self.tracker.observe(self.notice('ally', 'joined'))
        self.tracker.observe(self.notice('ally', 'left'))
        self.assertEqual(self.role(), 'ally')
        self.assertNotIn(self.peer['id'], self.tracker._bindings)
        self.tracker.update_peers('active', [])
        self.tracker.update_peers('active', [self.peer])
        self.assertIsNone(self.role())

    def test_defense_result_keeps_invader_and_hunter_labels_only_for_display(self):
        invader = self.peer
        hunter = {'id': '76561198000000002', 'name': 'Bob'}
        self.tracker.observe(self.notice('invader', 'invaded'))
        self.tracker.update_peers('active', [invader, hunter])
        self.tracker.observe({'name': 'Bob', 'role': 'hunter', 'event': 'joined',
                              'mode': 'Defense', 'relation': 'ally'})
        self.tracker.end_defense('Alice')
        self.assertEqual([entry['role'] for entry in self.tracker.annotate([invader, hunter])],
                         ['invader', 'hunter'])
        self.assertEqual(self.tracker.defense_invader_snapshot()['invaders'], frozenset())
        self.assertIsNone(self.tracker.with_defense_death_snapshot(
            self.notice('invader', 'died'), lambda value: value))

    def test_world_end_preserves_only_non_host_roles(self):
        self.tracker.begin_invasion()
        self.tracker.observe(self.notice('cooperator', 'joined', 'Invasion'))
        self.tracker.end_invasion()
        self.assertEqual(self.role(), 'cooperator')
        self.assertIsNone(self.tracker.with_invasion_cooperator_death_snapshot(
            self.notice('cooperator', 'died', 'Invasion'), lambda value: value))

    def test_world_end_does_not_retain_host_without_live_steam_proof(self):
        self.tracker.begin_invasion()
        self.tracker.observe_host('Game host')
        self.assertEqual(self.role(), 'host')
        self.tracker.end_invasion()
        self.assertIsNone(self.role())

    def test_remembered_duelist_is_discarded_on_ambiguity_or_conflicting_proof(self):
        self.tracker.begin_arena()
        self.tracker.remember_arena_duelist_verified(lambda: self.peer['id'])
        self.assertEqual(self.tracker.display_arena_duelist_id(), self.peer['id'])
        self.tracker.update_peers('active', [self.peer, {'id': '76561198000000002', 'name': 'Bob'}])
        self.tracker.update_peers('active', [self.peer])
        self.assertEqual(self.tracker.display_arena_duelist_id(), '')
        self.tracker.remember_arena_duelist_verified(lambda: self.peer['id'])
        self.tracker.remember_arena_duelist_verified(lambda: '')
        self.assertEqual(self.tracker.display_arena_duelist_id(), '')

    def test_disconnect_rename_gap_or_new_world_removes_cached_role(self):
        for case in ('disconnect', 'rename', 'incomplete', 'unavailable', 'invasion', 'arena', 'defense'):
            with self.subTest(case=case):
                self.setUp()
                self.tracker.observe(self.notice('ally', 'joined'))
                self.tracker.observe(self.notice('ally', 'died'))
                self.assertEqual(self.role(), 'ally')
                if case == 'disconnect':
                    self.tracker.update_peers('active', [])
                    self.tracker.update_peers('active', [self.peer])
                elif case == 'rename':
                    self.tracker.update_peers('active', [{**self.peer, 'name': 'Different'}])
                elif case == 'incomplete':
                    self.tracker.update_peers('active', [self.peer, {}])
                elif case == 'unavailable':
                    self.tracker.update_peers('helper_error', [])
                    self.tracker.update_peers('active', [self.peer])
                elif case == 'invasion':
                    self.tracker.begin_invasion()
                elif case == 'arena':
                    self.tracker.begin_arena()
                else:
                    self.tracker.begin_defense_display()
                self.assertIsNone(self.role())


if __name__ == '__main__':
    unittest.main()
