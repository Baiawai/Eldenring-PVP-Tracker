"""The Steam host badge survives ordinary new arrivals within one invasion."""
import unittest

from application.overlay_peer_roles import RoleTracker
from application.steam_lobby_owner import annotate_lobby_owner, retain_session_host
from application.steam_session_host import SessionHost


class InvasionHostBadgeArrivalsTests(unittest.TestCase):
    def test_owner_remains_host_when_two_other_peers_arrive(self):
        now = 1000.0
        host = {'id': '76561198000000001', 'name': 'Host Steam', 'lobby_owner': True}
        ally = {'id': '76561198000000002', 'name': 'Other Steam', 'lobby_owner': False}
        hunter = {'id': '76561198000000003', 'name': 'Third Steam', 'lobby_owner': False}
        owner = {'observed': True, 'is_local': False, 'seen_at': now, 'revision': 1}
        evidence = SessionHost('Invasion')
        roles = RoleTracker(clock=lambda: now)
        roles.begin_invasion()
        for peers in ([host], [host, ally], [host, ally, hunter]):
            with self.subTest(count=len(peers)):
                participants = {peer['id']: {'id': index + 10} for index, peer in enumerate(peers)}
                token = roles.update_peers('active', peers, owner_observation=owner)
                evidence.observe('active', peers, participants, owner, host_since=995, now=now)
                self.assertFalse(evidence.invalid)
                self.assertEqual(evidence.peer_id, host['id'])
                roles.set_invasion_steam_host(evidence.peer_id, token)
                cards = annotate_lobby_owner(roles.annotate(peers), mode='Invasion', active=True,
                    fight=True, owner_observed=True, owner_seen_at=now,
                    session_started_at=995, now=now)
                cards = retain_session_host(cards, evidence.peer_id)
                self.assertEqual([peer['id'] for peer in cards if peer.get('lobby_host')], [host['id']])
                self.assertEqual(cards[0]['role'], 'host')


if __name__ == '__main__':
    unittest.main()
