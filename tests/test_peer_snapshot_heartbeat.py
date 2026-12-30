"""A live Steam owner is tied to a live helper, not a recently repeated API call."""
import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

from test_store_ping import load_peer_tracking


class PeerSnapshotHeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.peers = load_peer_tracking()
        self.peers._started = True
        self.observed = []
        self.peers.set_observer(lambda status, peers, owner: self.observed.append((status, peers, owner)))
        self.peer = {'id': '76561198000000001', 'name': 'synthetic', 'lobby_owner': True}

    def test_raw_active_snapshot_requires_valid_peer_ids(self):
        valid = self.peers._valid_active_peer_list
        self.assertTrue(valid([]))
        self.assertTrue(valid([self.peer]))
        for peers in (None, {}, [None], [{}], [{'id': ''}], [{'id': 'bad'}],
                      [self.peer, {'id': ''}]):
            self.assertFalse(valid(peers), peers)

    def publish(self, monotonic, seen_at=1000):
        with patch.object(self.peers.time, 'monotonic', return_value=monotonic), \
             patch.object(self.peers.time, 'time', return_value=1000):
            self.peers._publish('active', [self.peer], lobby_owner_observed=True,
                                lobby_owner_seen_at=seen_at, lobby_owner_is_local=False,
                                lobby_owner_revision=5)

    def snapshot(self, monotonic):
        with patch.object(self.peers.time, 'monotonic', return_value=monotonic), \
             patch.object(self.peers, 'enabled', return_value=True), \
             patch.object(self.peers, '_diagnostic', return_value={}):
            return self.peers.snapshot()

    def passive_snapshot(self, monotonic):
        # A fresh in-memory connection makes the status read completely isolated.
        db = sqlite3.connect(':memory:')
        with patch.object(self.peers.sqlite3, 'connect', return_value=db), \
             patch.object(self.peers.time, 'monotonic', return_value=monotonic), \
             patch.object(self.peers, '_diagnostic', return_value={}):
            return self.peers.passive_snapshot()

    def test_both_displays_share_one_estimate_and_history_receives_no_network_window(self):
        self.peer.update(ping=45, quality=.995, remote_quality=.965)
        for index in range(5):
            self.peer['ping_sample'] = index + 1
            self.publish(100 + index)
        expected = dict(risk=2, stability=0, spikes=0, samples=5, delivery=96.5)
        for result in (self.snapshot(105), self.passive_snapshot(105)):
            self.assertEqual(result['peers'][0]['network'], expected)
            result['peers'][0]['network']['samples'] = 0
        self.assertEqual(self.snapshot(106)['peers'][0]['network'], expected)
        for _, peers, _ in self.observed:
            self.assertFalse({'network', 'ping_sample', 'remote_quality'} & peers[0].keys())
        self.assertIsNone(self.passive_snapshot(115)['peers'][0]['network']['risk'])
        self.assertIsNone(self.snapshot(115)['peers'][0]['network']['delivery'])

    def test_owner_time_is_unchanged_while_helper_heartbeats_continue(self):
        self.publish(100)
        self.publish(125, seen_at=1000)
        self.publish(150, seen_at=1000)
        for result in (self.snapshot(179), self.passive_snapshot(179)):
            self.assertEqual(result['status'], 'active')
            self.assertEqual(result['lobby_owner_seen_at'], 1000)
            self.assertTrue(result['lobby_owner_observed'])
            self.assertEqual(len(result['peers']), 1)
        self.assertEqual([status for status, _, _ in self.observed], ['active'] * 3)

    def test_stalled_helper_is_hidden_and_history_is_notified_once(self):
        self.publish(100)
        for result in (self.snapshot(131), self.passive_snapshot(131)):
            self.assertEqual(result['status'], 'helper_error')
            self.assertEqual(result['peers'], [])
            self.assertFalse(result['lobby_owner_observed'])
            self.assertIsNone(result['lobby_owner_seen_at'])
        with patch.object(self.peers.time, 'monotonic', return_value=131):
            self.assertTrue(self.peers._expire_stale_snapshot())
            self.assertFalse(self.peers._expire_stale_snapshot())
        self.assertEqual([status for status, _, _ in self.observed], ['active', 'helper_error'])
        self.assertEqual(self.observed[-1][1], [])
        self.assertFalse(self.observed[-1][2]['observed'])
        self.publish(132, seen_at=1000)
        self.assertEqual(self.snapshot(133)['status'], 'active')
        self.assertEqual(self.snapshot(133)['lobby_owner_seen_at'], 1000)
        self.assertEqual([status for status, _, _ in self.observed], ['active', 'helper_error', 'active'])

    def test_watchdog_rechecks_before_overwriting_a_newer_publication(self):
        self.publish(100)
        done = threading.Event()
        result = []
        with self.peers._publish_lock:
            def expire():
                result.append(self.peers._expire_stale_snapshot(now=131))
                done.set()
            thread = threading.Thread(target=expire)
            thread.start()
            # The watchdog is waiting for the publication lock. A new helper
            # snapshot wins first and must not be overwritten as stale.
            self.publish(130)
        thread.join(timeout=3)
        self.assertTrue(done.is_set())
        self.assertEqual(result, [False])
        self.assertEqual([status for status, _, _ in self.observed], ['active', 'active'])

    def test_resumed_stream_cannot_hide_a_gap_when_watchdog_has_not_run(self):
        self.publish(100)
        self.publish(131)
        self.assertEqual([status for status, _, _ in self.observed],
                         ['active', 'helper_error', 'active'])
        self.assertEqual(self.snapshot(132)['lobby_owner_seen_at'], 1000)

    def test_stalled_observer_cannot_expose_an_old_active_snapshot_to_ui(self):
        entered, release = threading.Event(), threading.Event()
        callbacks = []
        def delayed(status, *_):
            callbacks.append(status)
            if status == 'active':
                entered.set()
                release.wait(3)
        self.peers.set_observer(delayed)
        with patch.object(self.peers.time, 'monotonic', return_value=100), \
             patch.object(self.peers.time, 'time', return_value=1000):
            worker = threading.Thread(target=lambda: self.peers._publish(
                'active', [self.peer], lobby_owner_observed=True,
                lobby_owner_seen_at=1000, lobby_owner_is_local=False, lobby_owner_revision=5))
            worker.start()
            self.assertTrue(entered.wait(2))
        expiry = threading.Thread(target=lambda: self.peers._expire_stale_snapshot(now=131))
        expiry.start()
        try:
            self.assertEqual(self.snapshot(131)['status'], 'helper_error')
            self.assertEqual(self.passive_snapshot(131)['peers'], [])
        finally:
            release.set()
            worker.join(timeout=3)
            expiry.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(expiry.is_alive())
        self.assertEqual(callbacks, ['active', 'helper_error'])

    def test_watchdog_loop_invokes_expiry(self):
        with patch.object(self.peers.time, 'sleep', side_effect=[None, StopIteration]), \
             patch.object(self.peers, '_expire_stale_snapshot', Mock()) as expire:
            with self.assertRaises(StopIteration):
                self.peers._snapshot_watchdog()
        expire.assert_called_once_with()

    def test_only_a_blocked_read_can_restart_the_current_unprivileged_reader(self):
        p = self.peers
        process = p._process = Mock()
        process.poll.return_value = None
        job = p._upgrade_job = Mock()
        clock = [1]
        def lines():
            clock[0] += 1
            self.assertFalse(p._restart_silent_reader())
            yield 'healthy'
            clock[0] += 32
            p._process = Mock()
            self.assertFalse(p._restart_silent_reader())
            p._process = process
            self.assertTrue(p._restart_silent_reader())
            self.assertFalse(p._restart_silent_reader())
            yield 'too late'
        process.stdout = lines()
        with patch.object(p.time, 'monotonic', side_effect=lambda: clock[0]):
            reader = iter(p._SteamReader(process))
            self.assertEqual(next(reader), 'healthy')
            clock[0] += 120
            self.assertFalse(p._restart_silent_reader())
            self.assertEqual(list(reader), [])
        self.assertIsNone(p._waiting_reader)
        process.kill.assert_called_once()
        job.cancel.assert_not_called()


if __name__ == '__main__':
    unittest.main()
