"""Steam lobby ownership is a session-only, conditional presentation hint."""
import io
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from application.steam_lobby_owner import annotate_lobby_owner, retain_session_host
from application.steam_peer_enrichment import PeerCache
from application.tracker_overlay_scene import cards as overlay_cards
from tests.test_store_ping import load_peer_tracking
from tests.test_steam_log_auto import load_module


PEER_A = '76561198000000001'
PEER_B = '76561198000000002'


def present(cards, mode='Invasion', active=True, fight=True, owner_observed=True,
            owner_seen_at=200, session_started_at=100, now=200):
    return annotate_lobby_owner(cards, mode=mode, active=active, fight=fight,
                                owner_observed=owner_observed, owner_seen_at=owner_seen_at,
                                session_started_at=session_started_at, now=now)


class LobbyOwnerPresentationTests(unittest.TestCase):
    def test_badge_requires_the_same_owner_retained_for_this_fight(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': 'duelist'}
        marked = present([peer], mode='Arena', owner_seen_at=95,
                         session_started_at=100, now=110)
        self.assertTrue(marked[0]['lobby_host'])
        self.assertNotIn('lobby_host', retain_session_host(marked, '')[0])
        marked = present([peer], mode='Arena', owner_seen_at=100,
                         session_started_at=100, now=110)
        self.assertTrue(retain_session_host(marked, PEER_A)[0]['lobby_host'])

    def test_owner_is_attached_to_the_matching_steam_peer(self):
        peers = [{'id': PEER_A, 'lobby_owner': False, 'role': 'invader'},
                 {'id': PEER_B, 'lobby_owner': True, 'role': None}]
        result = present(peers)
        self.assertEqual([peer['role'] for peer in result], ['invader', 'host'])
        self.assertEqual([peer.get('lobby_host') for peer in result], [None, True])
        self.assertIsNone(peers[1]['role'])

    def test_mode_session_and_fight_gate_new_identity(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': None}
        for kwargs in ({'mode': 'Arena'}, {'mode': 'Defense'}, {'mode': ''},
                       {'active': False}, {'fight': False}):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(present([peer], **kwargs)[0]['role'])

    def test_ocr_and_steam_conflict_clear_host_without_changing_other_roles(self):
        peers = [{'id': PEER_A, 'role': 'host', 'game_name': 'Character'},
                 {'id': PEER_B, 'role': 'hunter', 'lobby_owner': True}]
        result = present(peers)
        self.assertEqual([peer['role'] for peer in result], [None, 'hunter'])
        self.assertFalse(any(peer.get('lobby_host') for peer in result))
        self.assertNotIn('game_name', result[0])
        self.assertEqual(peers[0]['game_name'], 'Character')

    def test_owner_agreeing_with_ocr_preserves_character_association(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': 'host', 'game_name': 'Character'}
        result = present([peer])[0]
        self.assertEqual(result['game_name'], 'Character')
        self.assertIs(result['lobby_host'], True)

    def test_multiple_owners_or_duplicate_ids_cannot_establish_host(self):
        for peers in ([{'id': PEER_A, 'lobby_owner': True}, {'id': PEER_B, 'lobby_owner': True}],
                      [{'id': PEER_A, 'lobby_owner': True}, {'id': PEER_A, 'role': 'host'}],
                      [{'id': [], 'lobby_owner': True}]):
            with self.subTest(peers=peers):
                result = present(peers)
                self.assertFalse(any(peer.get('role') == 'host' for peer in result))
                self.assertFalse(any(peer.get('lobby_host') for peer in result))

    def test_unobserved_owner_preserves_ocr_and_ignores_flags(self):
        for value in (1, 'true', [], None, False):
            with self.subTest(value=value):
                peer = {'id': PEER_A, 'lobby_owner': value, 'role': 'host', 'lobby_host': True}
                result = present([peer], owner_observed=False)[0]
                self.assertEqual(result['role'], 'host')
                self.assertNotIn('lobby_host', result)

    def test_ocr_host_does_not_authorize_badge_without_current_steam_evidence(self):
        peer = {'id': PEER_A, 'role': 'host', 'game_name': 'Character',
                'lobby_owner': True, 'lobby_host': True}
        for overrides in ({'owner_observed': False}, {'owner_seen_at': None},
                          {'owner_seen_at': 99}, {'owner_seen_at': 79, 'now': 200},
                          {'active': False}, {'fight': False}, {'mode': 'Defense'}):
            with self.subTest(overrides=overrides):
                result = present([peer], **overrides)[0]
                self.assertEqual(result['role'], 'host')
                self.assertEqual(result['game_name'], 'Character')
                self.assertNotIn('lobby_host', result)

    def test_observed_owner_absent_from_peers_suppresses_ocr_host(self):
        peers = [{'id': PEER_A, 'role': 'host', 'game_name': 'Character'},
                 {'id': PEER_B, 'role': 'hunter'}]
        result = present(peers)
        self.assertEqual([peer['role'] for peer in result], [None, 'hunter'])
        self.assertFalse(any(peer.get('lobby_host') for peer in result))
        self.assertNotIn('game_name', result[0])

    def test_owner_does_not_survive_absence_from_new_snapshot(self):
        cache = PeerCache()
        self.assertTrue(cache.update([{'id': PEER_A, 'lobby_owner': True}], now=1)[0]['lobby_owner'])
        self.assertFalse(cache.update([{'id': PEER_A}], now=2)[0]['lobby_owner'])
        self.assertFalse(cache.update([{'id': PEER_A, 'lobby_owner': 1}], now=3)[0]['lobby_owner'])

    def test_owner_change_and_loss_do_not_leave_a_stale_tag(self):
        first = [{'id': PEER_A, 'lobby_owner': True}, {'id': PEER_B}]
        second = [{'id': PEER_A}, {'id': PEER_B, 'lobby_owner': True}]
        self.assertEqual([p.get('role') for p in present(first)], ['host', None])
        self.assertEqual([p.get('role') for p in present(second)], [None, 'host'])
        self.assertEqual([p.get('lobby_host') for p in present(first)], [True, None])
        self.assertEqual([p.get('lobby_host') for p in present(second)], [None, True])
        self.assertFalse(any(p.get('role') == 'host' for p in present(second, active=False)))

    def test_owner_observation_must_belong_to_current_session(self):
        peers = [{'id': PEER_A, 'lobby_owner': True}, {'id': PEER_B, 'role': 'host'}]
        for value in (99, None, False, '200', float('nan'), float('inf'), 10**400):
            with self.subTest(value=value):
                result = present(peers, owner_seen_at=value)
                self.assertEqual([p.get('role') for p in result], [None, 'host'])
        result = present([{'id': PEER_A, 'lobby_owner': True}], owner_seen_at=100)
        self.assertEqual(result[0]['role'], 'host')

    def test_expired_or_future_invasion_snapshot_never_overrides_ocr(self):
        peers = [{'id': PEER_A, 'role': 'host'},
                 {'id': PEER_B, 'lobby_owner': True}]
        for owner_seen_at, now in ((200, 321), (206, 200)):
            with self.subTest(owner_seen_at=owner_seen_at, now=now):
                result = present(peers, owner_seen_at=owner_seen_at, now=now)
                self.assertEqual([p.get('role') for p in result], ['host', None])

    def test_overlay_cards_preserve_only_strict_boolean(self):
        for value, expected in ((True, True), (False, False), (1, False), ('true', False)):
            with self.subTest(value=value):
                raw = {'status': 'active', 'peers': [{'id': PEER_A, 'lobby_owner': value}]}
                card = overlay_cards(raw, {})[0]
                self.assertIs(card['lobby_owner'], expected)
                self.assertEqual(present([card])[0]['role'], 'host' if expected else None)

    def test_arena_owner_badge_preserves_independent_duelist_role(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': 'duelist', 'name': 'Alice'}
        # A matchmaking observation can precede the OCR start notification.
        result = present([peer], mode='Arena', owner_seen_at=95,
                         session_started_at=100, now=110)
        self.assertIs(result[0]['lobby_host'], True)
        self.assertEqual(result[0]['role'], 'duelist')
        self.assertEqual(result[0]['name'], 'Alice')
        self.assertNotIn('lobby_host', peer)

    def test_arena_owner_badge_requires_live_unambiguous_duelist(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': 'duelist', 'lobby_host': True}
        cases = [
            ([peer], {'active': False}), ([peer], {'fight': False}),
            ([peer], {'owner_observed': False}), ([peer], {'owner_seen_at': None}),
            ([peer], {'session_started_at': None}),
            ([peer], {'owner_seen_at': 79, 'session_started_at': 100, 'now': 200}),
            ([peer], {'owner_seen_at': 206, 'session_started_at': 100, 'now': 200}),
            ([dict(peer, lobby_owner=False)], {}),
            ([dict(peer, lobby_owner=1)], {}),
            ([dict(peer, role=None)], {}),
            ([dict(peer, role='invader')], {}),
            ([dict(peer, id='invalid')], {}),
            ([peer, {'id': PEER_B, 'role': 'duelist'}], {}),
        ]
        for peers, overrides in cases:
            with self.subTest(peers=peers, overrides=overrides):
                kwargs = {'mode': 'Arena', 'owner_seen_at': 100,
                          'session_started_at': 100, 'now': 200}
                kwargs.update(overrides)
                result = present(peers, **kwargs)
                self.assertFalse(any(card.get('lobby_host') for card in result))

    def test_arena_no_badge_for_local_or_unobserved_owner(self):
        peer = {'id': PEER_A, 'lobby_owner': False, 'role': 'duelist'}
        for owner_observed in (True, False):
            result = present([peer], mode='Arena', owner_observed=owner_observed,
                             owner_seen_at=100, session_started_at=100, now=120)
            self.assertNotIn('lobby_host', result[0])
            self.assertEqual(result[0]['role'], 'duelist')

    def test_long_arena_badge_requires_exact_previously_validated_owner(self):
        peer = {'id': PEER_A, 'lobby_owner': True, 'role': 'duelist'}
        kwargs = dict(mode='Arena', active=True, fight=True, owner_observed=True,
                      owner_seen_at=100, session_started_at=100, now=250)
        for validated, expected in ((PEER_A, True), ('', False), (PEER_B, False)):
            with self.subTest(validated=validated):
                result = annotate_lobby_owner([peer], validated_host_peer_id=validated, **kwargs)
                self.assertEqual(bool(result[0].get('lobby_host')), expected)
        result = annotate_lobby_owner([dict(peer, lobby_owner=False)],
                                      validated_host_peer_id=PEER_A, **kwargs)
        self.assertNotIn('lobby_host', result[0])


class LobbyOwnerTransportTests(unittest.TestCase):
    def test_logging_filter_keeps_prior_methods_and_adds_owner(self):
        steam_auto = load_module('unused.db')
        self.assertEqual(set(steam_auto.COMMAND_FILTER.split(',')), {
            'BeginAuthSession', 'EndAuthSession', 'LeaveLobby',
            'SendClanChatMessage', 'GetLobbyOwner'})

    def test_helper_snapshot_transports_boolean_for_store_before_elevation(self):
        tracking = load_peer_tracking()
        stream = io.StringIO('{"status":"active","ping_mode":"admin_required",'
                             '"lobby_owner_observed":true,"lobby_owner_seen_at":200,"peers":['
                             '{"id":"76561198000000001","name":"A","lobby_owner":true},'
                             '{"id":"76561198000000002","name":"B","lobby_owner":1}]}\n')
        process = Mock(stdout=stream)
        process.poll.return_value = 0
        with patch.object(tracking, 'STORE_BUILD', True), patch.object(tracking, 'enabled', return_value=True), \
             patch.object(tracking.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(tracking, '_steam_path', return_value=Path('.')), \
             patch.object(tracking, '_observe_log'), \
             patch.object(tracking.subprocess, 'Popen', return_value=process), \
             patch.object(tracking, 'country_code', return_value=None), \
             patch.object(tracking.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                tracking._worker()
        self.assertEqual(tracking._snapshot['ping_mode'], 'admin_required')
        self.assertIs(tracking._snapshot['lobby_owner_observed'], True)
        self.assertEqual(tracking._snapshot['lobby_owner_seen_at'], 200)
        self.assertEqual([peer['lobby_owner'] for peer in tracking._snapshot['peers']], [True, False])

    def test_bad_future_or_inactive_timestamps_are_never_proof(self):
        tracking = load_peer_tracking()
        for value in (None, True, '100', -1, float('nan'), float('inf'), 10**400, 200):
            with self.subTest(value=value), patch.object(tracking.time, 'time', return_value=100):
                tracking._publish('active', [], lobby_owner_observed=True, lobby_owner_seen_at=value)
                self.assertIsNone(tracking._snapshot['lobby_owner_seen_at'])
        with patch.object(tracking.time, 'time', return_value=100):
            tracking._publish('waiting_log', [], lobby_owner_observed=True, lobby_owner_seen_at=90)
        self.assertFalse(tracking._snapshot['lobby_owner_observed'])
        self.assertIsNone(tracking._snapshot['lobby_owner_seen_at'])

    def test_owner_departure_transport_rejects_bad_or_contradictory_evidence(self):
        tracking = load_peer_tracking()
        received = []
        with patch.object(tracking, '_observer', lambda status, peers, owner: received.append(owner)), \
             patch.object(tracking.time, 'time', return_value=100):
            tracking._publish('active', [], lobby_owner_departed_revision=5, lobby_owner_departed_at=99)
            self.assertEqual(received[-1]['departed_revision'], 5)
            self.assertEqual(received[-1]['departed_at'], 99)
            tracking._publish('active', [], lobby_owner_expired_revision=5, lobby_owner_expired_at=99)
            self.assertEqual(received[-1]['expired_revision'], 5)
            self.assertEqual(received[-1]['expired_at'], 99)
            tracking._publish('active', [], lobby_owner_departed_revision=5, lobby_owner_departed_at=99,
                              lobby_owner_expired_revision=5, lobby_owner_expired_at=99)
            self.assertIsNone(received[-1]['departed_revision'])
            self.assertIsNone(received[-1]['expired_revision'])
            for status, observed, revision, at in (
                    ('waiting_log', False, 5, 99), ('active', True, 5, 99),
                    ('active', False, True, 99), ('active', False, 5, 200),
                    ('active', False, 5, float('nan'))):
                tracking._publish(status, [], lobby_owner_observed=observed,
                                  lobby_owner_departed_revision=revision, lobby_owner_departed_at=at)
                self.assertIsNone(received[-1]['departed_revision'])
                self.assertIsNone(received[-1]['departed_at'])


if __name__ == '__main__':
    unittest.main()
