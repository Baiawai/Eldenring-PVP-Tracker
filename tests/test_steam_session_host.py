"""Synthetic, session-only lobby-owner evidence; no Steam or user data."""
import unittest

from application.steam_session_host import SessionHost


A = '76561198000000001'
B = '76561198000000002'


def sample(*, local=False, seen_at=1000, revision=1, observed=True):
    return {'observed': observed, 'is_local': local, 'seen_at': seen_at, 'revision': revision}


def peer(ident=A, *, owner=False):
    return {'id': ident, 'lobby_owner': owner}


class SessionHostTests(unittest.TestCase):
    def observe(self, state, peers, owner=None, *, status='active', since=995,
                now=1000, participants=None):
        if participants is None:
            participants = {p['id']: {'id': index + 10} for index, p in enumerate(peers)}
        state.observe(status, peers, participants, owner, host_since=since, now=now)

    def test_arena_reporter_and_peer_are_independent_of_fight_start(self):
        for local in (True, False):
            with self.subTest(local=local):
                state = SessionHost('Arena')
                self.observe(state, [peer(owner=not local)], sample(local=local, seen_at=990), since=999)
                self.assertEqual(state.kind, 'reporter' if local else 'peer')
                self.assertEqual(state.peer_id, None if local else A)
                self.assertEqual(state.peer_event_id, None if local else 10)

    def test_invasion_accepts_only_observed_participant_after_search_boundary(self):
        state = SessionHost('Invasion')
        self.observe(state, [peer(A, owner=True), peer(B)], sample(), since=995)
        self.assertEqual((state.kind, state.peer_id, state.peer_event_id), ('peer', A, 10))
        other = SessionHost('Invasion')
        self.observe(other, [peer(A, owner=True)], sample(seen_at=994), since=995)
        self.assertIsNone(other.kind)
        local = SessionHost('Invasion')
        self.observe(local, [peer(A)], sample(local=True))
        self.assertTrue(local.invalid)

    def test_unavailable_unknown_and_malformed_owners_never_claim_a_player(self):
        cases = [None, sample(local=None), sample(observed=False), sample(revision=None),
                 sample(revision=True), sample(seen_at=float('nan')), sample(seen_at=879),
                 sample(seen_at=1006)]
        for owner in cases:
            with self.subTest(owner=owner):
                state = SessionHost('Arena')
                self.observe(state, [peer(owner=True)], owner)
                self.assertIsNone(state.kind)
        for peers in ([peer(A, owner=True), peer(B, owner=True)], [peer('bad', owner=True)],
                      [peer(A, owner=True), peer(A)]):
            state = SessionHost('Invasion')
            self.observe(state, peers, sample())
            self.assertTrue(state.invalid)

    def test_unknown_owner_can_be_identified_later_but_not_after_a_gap(self):
        state = SessionHost('Invasion')
        self.observe(state, [peer(A)], sample())  # owner not among current peers yet
        self.assertIsNone(state.kind)
        self.observe(state, [peer(A, owner=True)], sample())
        self.assertEqual(state.peer_id, A)
        self.observe(state, [peer(A)], sample(observed=False))
        self.assertTrue(state.invalid)
        self.observe(state, [peer(A, owner=True)], sample(revision=2))
        self.assertIsNone(state.kind)

    def test_change_rotation_reconnect_and_helper_failure_invalidate(self):
        for change in ('owner', 'revision', 'earlier_time', 'event', 'status'):
            with self.subTest(change=change):
                state = SessionHost('Invasion')
                self.observe(state, [peer(A, owner=True), peer(B)], sample(), since=990)
                if change == 'owner':
                    self.observe(state, [peer(A), peer(B, owner=True)], sample(), since=990)
                elif change == 'revision':
                    self.observe(state, [peer(A, owner=True), peer(B)], sample(revision=2), since=990)
                elif change == 'earlier_time':
                    self.observe(state, [peer(A, owner=True), peer(B)], sample(seen_at=999), since=990)
                elif change == 'event':
                    self.observe(state, [peer(A, owner=True), peer(B)], sample(), since=990,
                                 participants={A: {'id': 42}, B: {'id': 11}})
                else:
                    self.observe(state, [], None, status='waiting_log', since=990)
                self.assertTrue(state.invalid)

    def test_completed_fight_revision_cannot_be_reused(self):
        state = SessionHost('Arena', excluded_revision=4)
        self.observe(state, [peer(owner=True)], sample(revision=4, seen_at=994))
        self.assertIsNone(state.kind)
        # A fresh call in the new fight, plus its associated sole peer,
        # can establish the same lobby generation without guessing an owner.
        self.observe(state, [peer(owner=True)], sample(revision=4, seen_at=996))
        self.assertEqual(state.kind, 'peer')

    def test_long_arena_keeps_only_the_same_live_proof(self):
        for local in (False, True):
            for change in ('unchanged', 'owner', 'revision', 'event', 'gap'):
                with self.subTest(local=local, change=change):
                    state = SessionHost('Arena')
                    participants = {A: {'id': 10}}
                    self.observe(state, [peer(owner=not local)], sample(local=local, revision=4),
                                 participants=participants)
                    if change == 'gap':
                        self.observe(state, [], None, status='waiting_log', now=1150,
                                     participants=participants)
                    else:
                        observed = sample(local=not local if change == 'owner' else local,
                                          revision=5 if change == 'revision' else 4)
                        peers = [peer(owner=local if change == 'owner' else not local)]
                        if change == 'event':
                            participants = {A: {'id': 11}}
                        self.observe(state, peers, observed, now=1150, participants=participants)
                    if change == 'unchanged':
                        self.assertFalse(state.invalid)
                        self.assertEqual(state.kind, 'reporter' if local else 'peer')
                    else:
                        self.assertTrue(state.invalid)
        # A stale snapshot cannot establish a new fight's owner.
        state = SessionHost('Arena', excluded_revision=4)
        self.observe(state, [peer(owner=True)], sample(revision=4), since=1149, now=1150)
        self.assertIsNone(state.kind)

    def test_arena_quiet_teardown_keeps_only_a_prior_proved_duel(self):
        for local in (False, True):
            for change in ('unchanged', 'reconnected', 'different_peer', 'gap', 'marker_lost', 'event'):
                with self.subTest(local=local, change=change):
                    state = SessionHost('Arena')
                    participants = {A: {'id': 10}}
                    self.observe(state, [peer(owner=not local)], sample(local=local, revision=4),
                                 participants=participants)
                    empty = {'observed': False}
                    self.observe(state, [], empty, now=1150, participants=participants)
                    self.assertTrue(state.arena_quiet_end)
                    self.assertFalse(state.invalid)
                    if change == 'reconnected':
                        self.observe(state, [peer(owner=not local)], sample(local=local, revision=4),
                                     now=1151, participants=participants)
                    elif change == 'different_peer':
                        self.observe(state, [peer(B, owner=True)], sample(revision=5, seen_at=1151),
                                     now=1151, participants={A: {'id': 10}, B: {'id': 11}})
                    elif change == 'gap':
                        self.observe(state, [], None, status='waiting_log', now=1151, participants=participants)
                    elif change == 'marker_lost':
                        self.observe(state, [], None, now=1151, participants=participants)
                    elif change == 'event':
                        self.observe(state, [], empty, now=1151, participants={A: {'id': 11}})
                    else:
                        self.observe(state, [], empty, now=1151, participants=participants)
                    self.assertEqual(state.invalid, change != 'unchanged')
        unknown = SessionHost('Arena')
        self.observe(unknown, [], {'observed': False}, now=1150, participants={A: {'id': 10}})
        self.assertIsNone(unknown.kind)

    def test_explicit_departure_keeps_only_the_previous_observed_owner(self):
        state = SessionHost('Arena')
        participants = {A: {'id': 10}}
        self.observe(state, [peer(owner=True)], sample(revision=4), participants=participants)
        departure = {'observed': False, 'departed_revision': 4, 'departed_at': 1001}
        self.observe(state, [], departure, now=1001, participants=participants)
        self.assertEqual((state.kind, state.peer_id, state.peer_event_id, state.departed),
                         ('peer', A, 10, True))
        self.observe(state, [], departure, now=1002, participants=participants)
        self.assertFalse(state.invalid)
        self.observe(state, [], departure, now=1202, participants=participants)
        self.assertFalse(state.invalid)
        self.observe(state, [], departure, now=87402, participants=participants)
        self.assertTrue(state.invalid)

    def test_previous_departure_does_not_invalidate_a_new_fight(self):
        state = SessionHost('Arena', excluded_revision=4)
        departure = {'observed': False, 'departed_revision': 4, 'departed_at': 1000}
        self.observe(state, [], departure, since=1001, now=1001, participants={})
        self.assertFalse(state.invalid)
        self.assertIsNone(state.kind)
        self.observe(state, [peer(owner=True)], sample(revision=5, seen_at=1002),
                     since=1001, now=1002, participants={A: {'id': 10}})
        self.assertEqual(state.peer_id, A)

    def test_owner_expiry_is_not_assumed_to_be_an_explicit_departure(self):
        state = SessionHost('Arena')
        participants = {A: {'id': 10}}
        self.observe(state, [peer(owner=True)], sample(revision=4), participants=participants)
        # With no refreshed GetLobbyOwner response after two minutes, the
        # helper cannot prove that the owner stayed unchanged throughout.
        self.observe(state, [peer(A)], {'observed': False}, now=1121, participants=participants)
        self.assertTrue(state.invalid)
        self.assertIsNone(state.kind)

    def test_typed_expiry_preserves_observed_owner_until_a_contradiction(self):
        for local in (False, True):
            with self.subTest(local=local):
                state = SessionHost('Arena')
                participants = {A: {'id': 10}}
                self.observe(state, [peer(owner=not local)], sample(local=local, revision=4), participants=participants)
                expiry = {'observed': False, 'expired_revision': 4, 'expired_at': 1121}
                self.observe(state, [peer(A)], expiry, now=1121, participants=participants)
                self.assertEqual(state.kind, 'reporter' if local else 'peer')
                self.assertTrue(state.expired)
                self.observe(state, [peer(A)], expiry, now=1300, participants=participants)
                self.assertFalse(state.invalid)
                # The snapshot alone cannot rule out a different lobby,
                # owner, or a reconnect between expiry and this response.
                self.observe(state, [peer(owner=not local)], sample(local=local, revision=6, seen_at=1301),
                             now=1301, participants=participants)
                self.assertTrue(state.invalid)

    def test_typed_expiry_does_not_survive_gaps_changes_or_reconnection(self):
        expiry = {'observed': False, 'expired_revision': 4, 'expired_at': 1121}
        for change in ('wrong_revision', 'bad_time', 'owner_missing', 'owner_changed',
                       'participant_changed', 'marker_lost', 'gap', 'reconnected'):
            with self.subTest(change=change):
                state = SessionHost('Arena')
                participants = {A: {'id': 10}}
                self.observe(state, [peer(owner=True)], sample(revision=4), participants=participants)
                marker = dict(expiry)
                if change == 'wrong_revision':
                    marker['expired_revision'] = 5
                if change == 'bad_time':
                    marker['expired_at'] = 1119
                peers = [] if change == 'owner_missing' else [peer(A)]
                self.observe(state, peers, marker, now=1121, participants=participants)
                if change in ('wrong_revision', 'bad_time', 'owner_missing'):
                    self.assertTrue(state.invalid)
                    continue
                self.assertTrue(state.expired)
                if change == 'participant_changed':
                    participants = {A: {'id': 11}}
                if change == 'gap':
                    self.observe(state, [], None, status='waiting_log', now=1122, participants=participants)
                elif change == 'marker_lost' or change == 'reconnected':
                    self.observe(state, [peer(A)], {'observed': False}, now=1122, participants=participants)
                elif change == 'owner_changed':
                    self.observe(state, [peer(B, owner=True)], sample(revision=6, seen_at=1122),
                                 now=1122, participants={A: {'id': 10}, B: {'id': 11}})
                else:
                    self.observe(state, [peer(A)], expiry, now=1122, participants=participants)
                self.assertTrue(state.invalid)

    def test_expired_owner_departure_must_match_previous_generation(self):
        state = SessionHost('Arena')
        participants = {A: {'id': 10}}
        self.observe(state, [peer(owner=True)], sample(revision=4), participants=participants)
        self.observe(state, [peer(A)], {'observed': False, 'expired_revision': 4, 'expired_at': 1121},
                     now=1121, participants=participants)
        self.observe(state, [], {'observed': False, 'departed_revision': 4, 'departed_at': 1122},
                     now=1122, participants=participants)
        self.assertTrue(state.departed)
        self.assertEqual(state.peer_id, A)

    def test_departure_is_invalidated_by_uncertainty_or_reconnection(self):
        departure = {'observed': False, 'departed_revision': 4, 'departed_at': 1001}
        for change in ('wrong_revision', 'bad_time', 'owner_still_present', 'new_participant',
                       'reconnected', 'gap', 'marker_lost', 'owner_changed'):
            with self.subTest(change=change):
                state = SessionHost('Arena')
                participants = {A: {'id': 10}}
                self.observe(state, [peer(owner=True)], sample(revision=4), participants=participants)
                marker = dict(departure)
                if change == 'wrong_revision':
                    marker['departed_revision'] = 5
                if change == 'bad_time':
                    marker['departed_at'] = 999
                peers = [peer(A)] if change == 'owner_still_present' else []
                self.observe(state, peers, marker, now=1001, participants=participants)
                if change in ('wrong_revision', 'bad_time', 'owner_still_present'):
                    self.assertTrue(state.invalid)
                    continue
                self.assertTrue(state.departed)
                if change == 'new_participant':
                    participants = {A: {'id': 10}, B: {'id': 11}}
                if change == 'gap':
                    self.observe(state, [], None, status='waiting_log', now=1002, participants=participants)
                elif change == 'marker_lost':
                    self.observe(state, [], None, now=1002, participants=participants)
                elif change == 'owner_changed':
                    self.observe(state, [peer(B, owner=True)], sample(revision=5), now=1002, participants=participants)
                elif change == 'reconnected':
                    self.observe(state, [peer(A)], departure, now=1002, participants=participants)
                else:
                    self.observe(state, [], departure, now=1002, participants=participants)
                self.assertTrue(state.invalid)


if __name__ == '__main__':
    unittest.main()
