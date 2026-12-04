import unittest

from application.invasion_host_window import InvasionHostWindow
from application.steam_lobby_owner import annotate_lobby_owner, pending_invasion_owner


PEER = '76561198000000001'


class InvasionHostWindowTests(unittest.TestCase):
    def setUp(self):
        self.window = InvasionHostWindow()

    def test_search_owner_before_combat_is_current_evidence(self):
        self.window.search(100)
        self.window.loading(110, 'Invasion', 'search')
        self.window.fight(120, 'Invasion', 'loading')
        floor = self.window.floor(120)
        self.assertEqual(floor, 100)
        cards = [{'id': PEER, 'role': None, 'lobby_owner': True}]
        options = dict(mode='Invasion', active=True, fight=True,
                       owner_observed=True, owner_seen_at=105,
                       session_started_at=floor, now=121)
        self.assertEqual(annotate_lobby_owner(cards, **options)[0]['role'], 'host')

    def test_loading_without_search_never_inherits_a_previous_attempt(self):
        self.window.search(100)
        self.window.loading(200, 'Arena', 'search')
        self.window.fight(210, 'Invasion', 'loading')
        self.assertEqual(self.window.floor(210), 200)
        result = annotate_lobby_owner([{'id': PEER, 'lobby_owner': True}],
            mode='Invasion', active=True, fight=True, owner_observed=True,
            owner_seen_at=150, session_started_at=self.window.floor(210), now=210)
        self.assertIsNone(result[0].get('role'))

    def test_direct_fight_and_cancelled_search_use_fight_boundary(self):
        self.window.search(100)
        self.window.reset()
        self.window.fight(200, 'Invasion', None)
        self.assertEqual(self.window.floor(200), 200)

    def test_new_search_replaces_old_floor_and_repeats_are_not_implied(self):
        self.window.search(100)
        self.window.reset()
        self.window.search(200)
        self.window.fight(210, 'Invasion', 'search')
        self.assertEqual(self.window.floor(210), 200)

    def test_unrecognized_phase_mismatch_never_reuses_old_floor(self):
        self.window.search(100)
        self.window.fight(200, 'Invasion', 'loading')
        self.assertEqual(self.window.floor(200), 200)
        self.window.reset()
        self.assertEqual(self.window.floor(300), 300)

    def test_clock_rollback_discards_a_later_search(self):
        self.window.search(200)
        self.window.fight(100, 'Invasion', 'search')
        self.assertEqual(self.window.floor(100), 100)

    def test_pending_boundary_requires_the_same_search_or_loading(self):
        self.window.search(100)
        self.assertEqual(self.window.pending_floor('search', 101), 100)
        self.assertIsNone(self.window.pending_floor('loading', 101))
        self.assertIsNone(self.window.pending_floor('search', 99))
        self.window.loading(110, 'Invasion', 'search')
        self.assertEqual(self.window.pending_floor('loading', 111), 100)
        self.window.reset()
        self.assertIsNone(self.window.pending_floor('loading', 111))

    def test_pending_owner_requires_a_response_since_the_current_search(self):
        self.window.search(100)
        floor = self.window.pending_floor('search', 101)
        card = {'id': PEER, 'role': None, 'lobby_owner': True}
        options = dict(mode='Invasion', active=True, fight=True,
                       owner_observed=True, session_started_at=floor, now=101)
        self.assertTrue(annotate_lobby_owner([card], owner_seen_at=100, **options)[0]['lobby_host'])
        self.assertNotIn('lobby_host', annotate_lobby_owner([card], owner_seen_at=99, **options)[0])

    def test_pending_owner_requires_new_session_and_remote_identity(self):
        snapshot = {'status': 'active', 'lobby_owner_observed': True,
                    'lobby_owner_is_local': False, 'lobby_owner_revision': 4,
                    'lobby_owner_seen_at': 101, '_first_peer_observed_at': 102}
        self.assertTrue(pending_invasion_owner(snapshot, 100, 3))
        self.assertFalse(pending_invasion_owner(snapshot, 100, 4))
        for change in ({'status': 'helper_error'}, {'lobby_owner_observed': False},
                       {'lobby_owner_is_local': True}, {'lobby_owner_revision': None},
                       {'lobby_owner_seen_at': 99}, {'_first_peer_observed_at': 99},
                       {'_first_peer_observed_at': None}):
            self.assertFalse(pending_invasion_owner(dict(snapshot, **change), 100, 3))


if __name__ == '__main__':
    unittest.main()
