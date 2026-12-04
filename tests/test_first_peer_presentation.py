"""The first-peer presentation wait must never delay Steam observations."""
import unittest
from unittest.mock import patch

from test_store_ping import load_peer_tracking

peer_tracking = load_peer_tracking()


PEER = {'id': '76561198000000001', 'name': 'Peer'}


class FirstPeerPresentationTests(unittest.TestCase):
    def test_wait_starts_once_and_resets_after_zero_or_interruption(self):
        published = []
        with patch.object(peer_tracking, '_snapshot', {'status': 'active', 'peers': []}), \
             patch.object(peer_tracking, '_last_snapshot_at', None), \
             patch.object(peer_tracking, '_first_peer_wait_until', None), \
             patch.object(peer_tracking, '_first_peer_observed_at', None), \
             patch.object(peer_tracking, '_peer_cache') as cache, \
             patch.object(peer_tracking, '_observer', lambda status, peers, owner: published.append((status, list(peers)))), \
             patch.object(peer_tracking.time, 'monotonic', side_effect=[10, 10.1, 10.5, 10.6, 11, 11.1, 12, 12.1, 13, 13.1]):
            cache.update.side_effect = lambda peers: peers
            peer_tracking._publish('active', [PEER])
            first = dict(peer_tracking._snapshot)
            self.assertEqual(len(published[0][1]), 1)
            self.assertTrue(peer_tracking.hold_first_peer_cards(first, [PEER], enabled=True, now=10.2))
            peer_tracking._publish('active', [PEER])
            self.assertEqual(peer_tracking._snapshot['_first_peer_wait_until'], first['_first_peer_wait_until'])
            peer_tracking._publish('active', [])
            self.assertIsNone(peer_tracking._snapshot['_first_peer_wait_until'])
            peer_tracking._publish('active', [PEER])
            self.assertGreater(peer_tracking._snapshot['_first_peer_wait_until'], first['_first_peer_wait_until'])
            peer_tracking._publish('helper_error', [])
            self.assertIsNone(peer_tracking._snapshot['_first_peer_wait_until'])

    def test_wait_is_bounded_and_releases_confirmed_owner_or_local_host(self):
        snapshot = {'status': 'active', '_first_peer_wait_until': 11.5}
        self.assertTrue(peer_tracking.hold_first_peer_cards(snapshot, [PEER], enabled=True, now=10))
        self.assertFalse(peer_tracking.hold_first_peer_cards(snapshot, [PEER], enabled=False, now=10))
        self.assertFalse(peer_tracking.hold_first_peer_cards(snapshot, [], enabled=True, now=10))
        self.assertFalse(peer_tracking.hold_first_peer_cards(snapshot, [PEER], enabled=True, now=11.5))
        self.assertFalse(peer_tracking.hold_first_peer_cards(snapshot, [dict(PEER, lobby_host=True)], enabled=True, now=10))
        self.assertFalse(peer_tracking.hold_first_peer_cards(dict(snapshot, lobby_owner_observed=True,
                            lobby_owner_is_local=True), [PEER], enabled=True, now=10))
        self.assertTrue(peer_tracking.hold_first_peer_cards(dict(snapshot, lobby_owner_observed=False,
                           lobby_owner_is_local=True), [PEER], enabled=True, now=10))


if __name__ == '__main__':
    unittest.main()
