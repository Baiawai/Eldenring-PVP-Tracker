"""A finished host label is presentation-only and tied to the same Steam peer."""
import threading
import unittest

from application.overlay_peer_roles import RoleTracker
from application.steam_lobby_owner import retain_finished_invasion_host


class FinishedInvasionHostTests(unittest.TestCase):
    def setUp(self):
        self.tracker = RoleTracker()
        self.host = {'id': '76561198000000001', 'name': 'Host', 'lobby_owner': True}
        self.other = {'id': '76561198000000002', 'name': 'Other', 'lobby_owner': False}
        self.owner = {'observed': True, 'is_local': False, 'revision': 7, 'seen_at': 100.0}
        self.tracker.begin_invasion()
        self.token = self.tracker.update_peers('active', [self.host, self.other], owner_observation=self.owner)

    def prove(self):
        self.tracker.set_invasion_steam_host(self.host['id'], self.token)

    def cards(self, *, fight=False):
        cards = self.tracker.annotate([self.host, self.other])
        return retain_finished_invasion_host(cards, self.tracker.display_finished_invasion_host_id(),
                                             mode='Invasion', active=True, fight=fight)

    def finish(self):
        self.tracker.freeze_finished_invasion_host()
        self.tracker.end_invasion()

    def test_badge_and_game_name_survive_finished_world_without_active_evidence(self):
        self.prove()
        self.tracker.observe_host('Game host')
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')
        self.finish()
        host, other = self.cards()
        self.assertEqual((host['role'], host['game_name'], host['lobby_host']), ('host', 'Game host', True))
        self.assertNotIn('lobby_host', other)
        after = self.tracker.with_pvp_terminal_snapshot('Invasion', lambda snapshot: snapshot)
        self.assertIsNone(after['host_id'])
        self.assertTrue(all(item['role'] != 'host' for item in after['roles'].values()))

    def test_badge_survives_without_ocr_name(self):
        self.prove()
        self.finish()
        host, other = self.cards()
        self.assertTrue(host['lobby_host'])
        self.assertNotIn('game_name', host)
        self.assertNotIn('lobby_host', other)

    def test_owner_transfer_after_result_does_not_relabel_survivor(self):
        self.prove()
        self.tracker.freeze_finished_invasion_host()
        self.tracker.end_invasion()
        peers = [dict(self.host, lobby_owner=False), dict(self.other, lobby_owner=True)]
        owner = dict(self.owner, revision=8, seen_at=101.0)
        self.tracker.update_peers('active', peers, owner_observation=owner)
        host, other = self.cards()
        self.assertTrue(host['lobby_host'])
        self.assertNotIn('lobby_host', other)

    def test_owner_transfer_while_the_confirmed_result_is_being_recorded(self):
        self.prove()
        self.tracker.observe_host('Game host')
        self.tracker.freeze_finished_invasion_host()
        peers = [dict(self.host, lobby_owner=False), dict(self.other, lobby_owner=True)]
        self.tracker.update_peers('active', peers, owner_observation=dict(self.owner, revision=8))
        self.tracker.end_invasion()
        host, other = self.cards()
        self.assertEqual((host['role'], host['game_name'], host['lobby_host']), ('host', 'Game host', True))
        self.assertNotIn('lobby_host', other)

    def test_terminal_snapshot_and_display_freeze_are_atomic(self):
        self.prove()
        entered, finished = threading.Event(), threading.Event()
        peers = [dict(self.host, lobby_owner=False), dict(self.other, lobby_owner=True)]

        def transfer():
            entered.set()
            self.tracker.update_peers('active', peers, owner_observation=dict(self.owner, revision=8))
            finished.set()

        worker = threading.Thread(target=transfer)

        def capture(snapshot):
            self.assertEqual(snapshot['host_id'], self.host['id'])
            worker.start()
            self.assertTrue(entered.wait(1))
            self.assertFalse(finished.wait(.05))
            return True

        self.assertTrue(self.tracker.with_pvp_terminal_snapshot('Invasion', capture,
                                                               freeze_host_for_display=True))
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.tracker.end_invasion()
        self.assertTrue(self.cards()[0]['lobby_host'])

    def test_owner_conflict_before_result_never_retains_old_host(self):
        self.prove()
        peers = [dict(self.host, lobby_owner=False), dict(self.other, lobby_owner=True)]
        self.tracker.update_peers('active', peers, owner_observation=dict(self.owner, revision=8))
        self.finish()
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')
        self.assertTrue(all('lobby_host' not in card for card in self.cards()))

    def test_disconnect_or_new_world_removes_label_and_cannot_transfer(self):
        self.prove()
        self.finish()
        self.tracker.update_peers('active', [self.other])
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')
        self.tracker.update_peers('active', [self.host, self.other], owner_observation=self.owner)
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')
        self.tracker.begin_invasion()
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')

    def test_equal_steam_names_do_not_transfer_or_erase_the_known_host_id(self):
        self.prove()
        self.finish()
        namesake = dict(self.other, name=self.host['name'])
        self.tracker.update_peers('active', [self.host, namesake], owner_observation=self.owner)
        cards = self.tracker.annotate([self.host, namesake])
        retain_finished_invasion_host(cards, self.tracker.display_finished_invasion_host_id(),
                                       mode='Invasion', active=True, fight=False)
        self.assertTrue(cards[0]['lobby_host'])
        self.assertNotIn('lobby_host', cards[1])

    def test_unverified_or_conflicting_peer_is_never_given_the_badge(self):
        self.tracker.end_invasion()
        self.assertTrue(all('lobby_host' not in card for card in self.cards()))
        card = {'id': self.host['id'], 'role': 'ally'}
        retain_finished_invasion_host([card], self.host['id'], mode='Invasion', active=True, fight=False)
        self.assertNotIn('lobby_host', card)

    def test_existing_role_conflict_cannot_be_saved_as_a_finished_host(self):
        self.tracker.observe({'name': 'Host', 'role': 'cooperator', 'event': 'joined',
                              'mode': 'Invasion', 'relation': 'opponent'})
        self.prove()
        self.finish()
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')
        self.assertTrue(all('lobby_host' not in card for card in self.cards()))

    def test_unconfirmed_cancellation_does_not_create_finished_label(self):
        self.prove()
        self.tracker.end_invasion()
        self.assertEqual(self.tracker.display_finished_invasion_host_id(), '')


if __name__ == '__main__':
    unittest.main()
