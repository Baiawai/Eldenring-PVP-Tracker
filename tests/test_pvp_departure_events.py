import unittest

from application.pvp_departure_events import DepartureBuffer


A, B, C = ('76561198000000001', '76561198000000002', '76561198000000003')


class Clock:
    now = 0
    def __call__(self):
        return self.now


class History:
    def __init__(self):
        self.token = object()
        self.staged = {}
        self.saved = []
        self.cancelled = []
    def pvp_departure_token(self, mode):
        return self.token
    def stage_pvp_terminal_event(self, token, snapshot, **event):
        self.staged[event['event_id']] = event
        return True
    def commit_pvp_terminal_event(self, event_id, *, reason=None):
        event = self.staged.pop(event_id)
        event['reason'] = reason
        self.saved.append(event)
        return True
    def cancel_pvp_terminal_event(self, event_id):
        self.cancelled.append(self.staged.pop(event_id, None))


class Roles:
    def __init__(self, peers):
        self.peers = frozenset(peers)
    def with_pvp_terminal_snapshot(self, mode, callback):
        return callback({'peers': self.peers, 'roles': {
            peer: {'role': 'invader', 'survives_subject': True} for peer in self.peers},
            'host_id': None})
    def with_pvp_departure_snapshot(self, sighting, callback):
        return callback({'peers': self.peers, 'roles': {
            peer: {'role': 'ally', 'survives_subject': True} for peer in self.peers},
            'host_id': None, 'subject_steam_id': A})


class DepartureTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.history = History()
        self.roles = Roles([A, B])
        self.buffer = DepartureBuffer(clock=self.clock, wall_clock=self.clock)
    def observe(self, peers, status='active', enabled=True):
        self.buffer.observe_before_update(self.history, self.roles, 'Defense', status,
                                          [{'id': ident} for ident in peers], enabled=enabled)
        self.roles.peers = frozenset(peers)
    def test_departure_is_neutral_and_delayed(self):
        self.observe([B])
        self.assertEqual(len(self.history.staged), 1)
        self.clock.now = 20
        self.observe([B])
        self.assertFalse(self.history.saved)
        self.clock.now = 21
        self.observe([B])
        self.assertEqual(len(self.history.saved), 1)
        self.assertEqual(self.history.saved[0]['subject_steam_id'], A)
        self.assertEqual(self.history.saved[0]['event_type'], 'departure')
        self.assertIsNone(self.history.saved[0]['reason'])
        self.observe([B])
        self.assertEqual(len(self.history.saved), 1)
    def test_last_peer_can_depart(self):
        self.roles.peers = frozenset([A])
        self.observe([])
        self.clock.now = 21
        self.observe([])
        self.assertEqual(self.history.saved[0]['subject_steam_id'], A)
    def test_death_before_departure_and_reverse_order(self):
        marker = self.buffer.begin_death()
        self.buffer.finish_death(self.history, marker, A)
        self.clock.now = 10
        self.observe([B])
        self.assertFalse(self.history.staged)
        self.setUp()
        self.observe([B])
        self.clock.now = 10
        marker = self.buffer.begin_death()
        self.buffer.finish_death(self.history, marker, A)
        self.clock.now = 21
        self.observe([B])
        self.assertFalse(self.history.saved)
        self.assertEqual(len(self.history.cancelled), 1)
    def test_unknown_death_suppresses_ambiguous_nearby_departure(self):
        self.observe([B])
        self.clock.now = 10
        marker = self.buffer.begin_death()
        self.buffer.finish_death(self.history, marker)
        self.clock.now = 21
        self.observe([B])
        self.assertFalse(self.history.saved)
    def test_different_identified_death_does_not_cancel(self):
        self.observe([B])
        self.clock.now = 10
        marker = self.buffer.begin_death()
        self.buffer.finish_death(self.history, marker, B)
        self.clock.now = 21
        self.observe([B])
        self.assertEqual(len(self.history.saved), 1)
    def test_ambiguous_simultaneous_changes_are_not_projected(self):
        self.observe([C])
        self.clock.now = 25
        self.observe([C])
        self.assertFalse(self.history.saved)
        self.assertFalse(self.history.staged)
    def test_observation_gap_cancels_pending(self):
        self.observe([B])
        self.clock.now = 10
        self.observe([], status='unavailable')
        self.clock.now = 30
        self.observe([])
        self.assertFalse(self.history.saved)
    def test_session_end_cancels_only_unresolved_recent_exit(self):
        self.observe([B])
        self.clock.now = 10
        self.buffer.finish_session(self.history)
        self.assertFalse(self.history.saved)
        self.assertFalse(self.history.staged)
    def test_known_departure_deduplicates(self):
        self.observe([B])
        self.clock.now = 5
        self.buffer.note_known_departure(self.history, A)
        self.clock.now = 21
        self.observe([B])
        self.assertFalse(self.history.saved)
    def test_explicit_dismissal_is_staged_and_deduplicated_against_steam(self):
        sighting = {'event': 'dismissed', 'role': 'ally', 'mode': 'Defense'}
        self.assertTrue(self.buffer.stage_confirmed(self.history, self.roles, 'Defense', sighting))
        self.observe([B])
        self.assertEqual(len(self.history.staged), 1)
        self.clock.now = 21
        self.observe([B])
        self.assertEqual(len(self.history.saved), 1)
        self.assertEqual(self.history.saved[0]['reason'], 'dismissed')
    def test_confirmed_departure_near_death_does_not_duplicate(self):
        sighting = {'event': 'left', 'role': 'ally', 'mode': 'Defense'}
        self.assertTrue(self.buffer.stage_confirmed(self.history, self.roles, 'Defense', sighting))
        self.clock.now = 5
        marker = self.buffer.begin_death()
        self.buffer.finish_death(self.history, marker, A)
        self.clock.now = 25
        self.observe([B])
        self.assertFalse(self.history.saved)


if __name__ == '__main__':
    unittest.main()
