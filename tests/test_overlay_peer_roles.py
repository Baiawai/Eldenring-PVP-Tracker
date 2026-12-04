import threading
import unittest

from application.overlay_peer_roles import RoleTracker, annotate_arena_duelist


class OverlayPeerRolesTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.roles = RoleTracker(clock=lambda: self.now)
        self.alice = {'id': '76561198000000001', 'name': 'Alice'}
        self.bob = {'id': '76561198000000002', 'name': 'Bob'}
        self.roles.update_peers('active', [self.alice, self.bob])

    def observe(self, name='Alice', role='invader', event='invaded'):
        self.roles.observe({'name': name, 'role': role, 'event': event})

    def annotated(self, *cards):
        # These legacy tests exercise live role evidence and its invalidation.
        # A separate suite verifies the intentionally retained display labels.
        result = self.roles.annotate(list(cards))
        for card in result:
            if card.get('id') not in self.roles._bindings:
                card['role'] = None
                card.pop('game_name', None)
        return result

    def test_names_match_exactly_after_unicode_case_and_space_normalization(self):
        self.observe('  ALICE  ')
        self.assertEqual(self.annotated(self.alice, self.bob)[0]['role'], 'invader')
        self.assertIsNone(self.annotated(self.alice, self.bob)[1]['role'])
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.observe('Alice2')
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.assertNotIn('role', self.alice)

    def test_ignores_invocation_not_yet_confirmed_and_unknown_events(self):
        for event in ('summoning', 'observed', 'unknown'):
            with self.subTest(event=event):
                self.observe(role='hunter', event=event)
                self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.observe(role='hunter', event='joined')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'hunter')

    def test_departures_and_death_clear_the_role(self):
        for event in ('left', 'dismissed', 'died'):
            with self.subTest(event=event):
                self.observe()
                self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')
                self.observe(event=event)
                self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_disconnect_reconnect_rename_and_ambiguous_names_remove_binding(self):
        for peers in ([self.bob], [dict(self.alice, name='Other')],
                      [self.alice, dict(self.bob, name='alice')]):
            with self.subTest(peers=peers):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.observe()
                self.roles.update_peers('active', peers)
                self.roles.update_peers('active', [self.alice])
                self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_pending_arrival_matches_only_for_a_short_time(self):
        self.observe('Carol', role='hunter', event='joined')
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.now += 9
        self.roles.update_peers('active', [self.alice, carol])
        self.assertEqual(self.annotated(carol)[0]['role'], 'hunter')
        self.roles.update_peers('active', [self.alice])
        self.observe('Carol', role='hunter', event='joined')
        self.now += 11
        self.roles.update_peers('active', [self.alice, carol])
        self.assertIsNone(self.annotated(carol)[0]['role'])

    def test_confirmed_arrival_during_startup_is_matched_only_when_active(self):
        self.roles.update_peers('starting', [])
        self.observe(role='invader', event='invaded')
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        # Repeated startup snapshots must not discard a still-fresh arrival.
        self.now += 4
        self.roles.update_peers('starting', [])
        self.now += 5
        self.roles.update_peers('active', [self.alice])
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')

        # The helper may become active one update before the peer appears.
        self.roles.update_peers('starting', [])
        self.observe(role='hunter', event='joined')
        self.roles.update_peers('active', [])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.update_peers('active', [self.alice])
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'hunter')

    def test_startup_arrival_expires_and_is_cleared_on_failure_or_stop(self):
        for status in ('helper_error', 'disabled', 'game_closed', 'stopped'):
            with self.subTest(status=status):
                self.roles.update_peers('starting', [])
                self.observe()
                self.roles.update_peers(status, [])
                self.roles.update_peers('active', [self.alice])
                self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.update_peers('starting', [])
        self.observe()
        self.now += 11
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

        self.roles.update_peers('starting', [])
        self.observe()
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_startup_requires_unique_matching_peer_and_clears_previous_binding(self):
        self.observe()
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')
        self.roles.update_peers('starting', [])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.observe()
        namesake = dict(self.bob, name='ALICE')
        self.roles.update_peers('active', [self.alice, namesake])
        self.assertTrue(all(item['role'] is None for item in self.annotated(self.alice, namesake)))
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

        self.roles.update_peers('starting', [])
        self.observe('Carol')
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_pending_is_cleared_when_peer_set_becomes_empty_or_status_fails(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        for status, peers in (('active', []), ('helper_error', []), ('disabled', [])):
            with self.subTest(status=status):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.observe('Carol', role='hunter', event='joined')
                self.roles.update_peers(status, peers)
                self.roles.update_peers('active', [carol])
                self.assertIsNone(self.annotated(carol)[0]['role'])

    def test_duplicate_names_and_conflicting_roles_never_guess(self):
        same_name = dict(self.bob, name='ALICE')
        self.roles.update_peers('active', [self.alice, same_name])
        self.observe()
        self.assertTrue(all(item['role'] is None for item in self.annotated(self.alice, same_name)))
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.observe()
        self.observe(role='hunter', event='joined')
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.update_peers('active', [])
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.observe(role='hunter', event='joined')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'hunter')

    def test_caller_cannot_supply_a_role_and_stop_clears_everything(self):
        untrusted = dict(self.alice, role='hunter')
        self.assertIsNone(self.annotated(untrusted)[0]['role'])
        self.observe()
        self.roles.clear()
        self.observe()
        self.assertIsNone(self.annotated(untrusted)[0]['role'])

    def test_one_peer_can_receive_a_different_confirmed_game_name(self):
        for role, event, relation in (('ally', 'joined', 'ally'), ('invader', 'invaded', 'opponent')):
            with self.subTest(role=role):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                sighting = {'name': 'Nom en jeu', 'role': role, 'event': event,
                            'mode': 'Defense', 'relation': relation}
                self.roles.observe(sighting)
                card = self.annotated(self.alice)[0]
                self.assertEqual((card['name'], card['game_name'], card['role']), ('Alice', 'Nom en jeu', role))
                self.assertNotIn('game_name', self.alice)
                self.roles.observe({**sighting, 'event': 'left'})
                self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_unique_fallback_never_guesses_with_other_or_incomplete_peers(self):
        sighting = {'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                    'mode': 'Defense', 'relation': 'ally'}
        for peers in ([self.alice, self.bob], [self.alice, {'name': 'Unknown'}],
                      [self.alice, dict(self.alice)], [self.alice] * 17):
            with self.subTest(peers=peers):
                self.roles.clear()
                self.roles.update_peers('active', peers)
                self.roles.observe(sighting)
                self.assertIsNone(self.annotated(self.alice)[0]['role'])
        # A later single peer must not turn a previous ambiguous OCR event into
        # a positional guess; pending observations may only match by name.
        self.roles.update_peers('active', [self.alice])
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_single_steam_id_can_be_matched_before_its_name_is_available(self):
        unnamed = {'id': self.alice['id'], 'name': ''}
        self.roles.clear()
        self.roles.update_peers('active', [unnamed])
        self.roles.observe({'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        card = self.annotated(unnamed)[0]
        self.assertEqual((card['role'], card['game_name']), ('ally', 'Nom en jeu'))
        self.roles.update_peers('active', [self.alice])
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'ally')
        self.roles.update_peers('active', [dict(self.alice, name='Changed')])
        self.assertIsNone(self.annotated(dict(self.alice, name='Changed'))[0]['role'])

    def test_host_can_use_steam_id_before_steam_name_is_available(self):
        unnamed = {'id': self.alice['id'], 'name': ''}
        self.roles.begin_invasion()
        self.roles.update_peers('active', [unnamed])
        self.roles.observe_host('Hôte')
        self.assertEqual(self.annotated(unnamed)[0]['role'], 'host')
        self.roles.update_peers('active', [self.alice])
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'host')

    def test_numeric_steam_id_placeholder_can_resolve_without_losing_role(self):
        placeholder = {'id': self.alice['id'], 'name': self.alice['id']}
        for role in ('ally', 'host'):
            with self.subTest(role=role):
                self.roles.clear()
                self.roles.update_peers('active', [placeholder])
                if role == 'host':
                    self.roles.begin_invasion()
                    token = self.roles.update_peers('active', [placeholder])
                    self.roles.set_invasion_steam_host(placeholder['id'], token)
                    self.roles.observe_host('Nom en jeu')
                else:
                    self.roles.observe({'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                                        'mode': 'Defense', 'relation': 'ally'})
                self.assertEqual(self.annotated(placeholder)[0]['role'], role)
                self.roles.update_peers('active', [self.alice])
                self.assertEqual((self.annotated(self.alice)[0]['role'],
                                  self.annotated(self.alice)[0]['game_name']), (role, 'Nom en jeu'))
                renamed = dict(self.alice, name='Changed')
                self.roles.update_peers('active', [renamed])
                self.assertIsNone(self.annotated(renamed)[0]['role'])

    def test_numeric_placeholders_do_not_hide_ambiguous_multiple_peers(self):
        self.roles.clear()
        first = {'id': self.alice['id'], 'name': self.alice['id']}
        second = {'id': self.bob['id'], 'name': self.bob['id']}
        self.roles.update_peers('active', [first, second])
        self.roles.observe({'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.assertTrue(all(card['role'] is None for card in self.annotated(first, second)))
        self.roles.begin_invasion()
        self.roles.observe_host('Hôte')
        self.assertTrue(all(card['role'] is None for card in self.annotated(first, second)))

    def test_host_is_not_reassigned_after_steam_name_changes(self):
        self.roles.begin_invasion()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe_host('Hôte')
        changed = dict(self.alice, name='Changed')
        self.roles.update_peers('active', [changed])
        self.roles.observe_host('Hôte')
        self.assertIsNone(self.annotated(changed)[0]['role'])

    def test_unique_fallback_is_limited_to_confirmed_defense_events(self):
        self.roles.update_peers('active', [self.alice])
        base = {'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        for change in ({'event': 'summoning'}, {'mode': 'Invasion'}, {'relation': 'unknown'},
                       {'role': 'hunter'}, {'role': 'invader', 'event': 'invaded', 'relation': 'coinvader'}):
            with self.subTest(change=change):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe({**base, **change})
                self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_fallback_is_removed_on_disconnect_rename_and_contradiction(self):
        sighting = {'name': 'Nom en jeu', 'role': 'ally', 'event': 'joined',
                    'mode': 'Defense', 'relation': 'ally'}
        for peers in ([], [dict(self.alice, name='Changed')]):
            with self.subTest(peers=peers):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(sighting)
                self.roles.update_peers('active', peers)
                self.roles.update_peers('active', [self.alice])
                self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(sighting)
        self.roles.observe({**sighting, 'role': 'invader', 'event': 'invaded', 'relation': 'opponent'})
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.observe(sighting)
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_host_is_stable_when_others_arrive_and_is_not_reassigned(self):
        self.roles.begin_invasion()
        token = self.roles.update_peers('active', [self.alice])
        self.roles.set_invasion_steam_host(self.alice['id'], token)
        self.roles.observe_host('')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'host')
        self.assertNotIn('game_name', self.annotated(self.alice)[0])
        self.roles.observe_host('Hôte en jeu')
        self.assertEqual(self.annotated(self.alice)[0]['game_name'], 'Hôte en jeu')
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe_host('Hôte en jeu')
        self.assertEqual([x['role'] for x in self.annotated(self.alice, self.bob)], ['host', None])
        self.roles.update_peers('active', [self.bob])
        self.roles.observe_host('Hôte en jeu')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.update_peers('active', [self.alice])
        self.roles.observe_host('Hôte en jeu')
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_ambiguous_host_never_becomes_a_guess_after_one_peer_leaves(self):
        for peers in ([self.alice, self.bob], [self.alice, {'id': None}], [{'id': None}]):
            with self.subTest(peers=peers):
                self.roles.begin_invasion()
                self.roles.update_peers('active', peers)
                self.roles.observe_host('Hôte en jeu')
                self.roles.update_peers('active', [self.alice])
                self.roles.observe_host('Hôte en jeu')
                self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_host_lookup_waits_for_peer_but_reader_restart_invalidates_binding(self):
        self.roles.begin_invasion()
        self.roles.update_peers('starting', [])
        self.roles.observe_host('Hôte')
        self.roles.update_peers('active', [])
        self.roles.observe_host('Hôte')
        self.roles.update_peers('active', [self.alice])
        self.roles.observe_host('Hôte')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'host')
        self.roles.update_peers('starting', [])
        self.roles.update_peers('active', [self.bob])
        self.roles.observe_host('Hôte')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.end_invasion()
        self.roles.begin_invasion()
        self.roles.observe_host('Autre hôte')
        self.assertEqual(self.annotated(self.bob)[0]['role'], 'host')

    def test_coinvader_before_first_steam_snapshot_cannot_claim_host(self):
        self.roles.clear()
        self.roles.update_peers('active', [])
        self.roles.begin_invasion()
        self.roles.observe_host('Hôte en jeu')
        notice = {'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                  'mode': 'Invasion', 'relation': 'coinvader'}
        self.roles.observe(notice)
        self.roles.update_peers('active', [self.alice])
        # Another thread can inspect cards before the host callback runs.
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.observe_host('Hôte en jeu')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'host')
        self.roles.observe(notice)
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'host')

    def test_coinvader_never_claims_peer_when_host_was_ambiguous(self):
        self.roles.begin_invasion()
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe_host('Hôte en jeu')
        self.roles.update_peers('active', [self.alice])
        self.roles.observe_host('Hôte en jeu')
        self.roles.observe({'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Invasion', 'relation': 'coinvader'})
        self.assertIsNone(self.annotated(self.alice)[0]['role'])
        self.roles.observe_host('Hôte en jeu')
        self.assertIsNone(self.annotated(self.alice)[0]['role'])

    def test_coinvader_can_match_a_distinct_peer_after_host_is_known(self):
        for before_steam in (False, True):
            with self.subTest(before_steam=before_steam):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.begin_invasion()
                self.roles.observe_host('Hôte en jeu')
                notice = {'name': 'Bob', 'role': 'invader', 'event': 'invaded',
                          'mode': 'Invasion', 'relation': 'coinvader'}
                if before_steam:
                    self.roles.observe(notice)
                self.roles.update_peers('active', [self.alice, self.bob])
                if not before_steam:
                    self.roles.observe(notice)
                self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob)],
                                 ['host', 'invader'])

    def test_coinvader_pending_cannot_claim_a_replacement_after_host_disconnects(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.begin_invasion()
        self.roles.observe_host('Hôte en jeu')
        self.roles.observe({'name': 'Bob', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Invasion', 'relation': 'coinvader'})
        self.roles.update_peers('active', [self.bob])
        self.roles.observe_host('Hôte en jeu')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_pending_coinvader_expires_without_host_confirmation(self):
        self.roles.clear()
        self.roles.update_peers('active', [])
        self.roles.begin_invasion()
        self.roles.observe({'name': 'Bob', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Invasion', 'relation': 'coinvader'})
        self.now += 11
        self.roles.update_peers('active', [self.alice])
        self.roles.observe_host('Hôte en jeu')
        self.roles.update_peers('active', [self.alice, self.bob])
        self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob)],
                         ['host', None])

    def test_arena_never_reuses_previous_world_character_name(self):
        card = dict(self.alice, role='host', game_name='Ancien hôte')
        for fight, participant_id, expected_role in ((True, self.alice['id'], 'duelist'),
                                                      (False, self.alice['id'], 'duelist'),
                                                      (True, '', None)):
            with self.subTest(fight=fight, participant_id=participant_id):
                result = annotate_arena_duelist([card], mode='Arena', mode_detected=True,
                    running=True, ready=True, error=False, fight=fight, participant_id=participant_id)
                self.assertEqual(result[0]['role'], expected_role)
                self.assertNotIn('game_name', result[0])
                self.assertEqual(result[0]['name'], 'Alice')
                self.assertEqual(card['game_name'], 'Ancien hôte')

    def test_defense_end_removes_invader_but_retains_resident_ally(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({'name': 'Bob', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.end_defense()
        first, second = self.annotated(self.alice, self.bob)
        self.assertEqual((first['role'], first['game_name']), ('ally', 'Allié en jeu'))
        self.assertIsNone(second['role'])
        self.assertNotIn('game_name', second)
        # A new defense can associate a fresh event with the same Steam peer.
        self.roles.observe({'name': 'Bob', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.assertEqual(self.annotated(self.bob)[0]['role'], 'invader')

    def test_arena_start_clears_previous_world_roles_without_losing_peers(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.begin_arena()
        card = self.annotated(self.alice)[0]
        self.assertIsNone(card['role'])
        self.assertNotIn('game_name', card)
        # The Steam snapshot remains available for a later confirmed event.
        self.roles.observe({'name': 'Autre nom', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')

    def test_defense_end_removes_only_the_named_invader(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        for name in ('Bob', 'Carol'):
            self.roles.observe({'name': name, 'role': 'invader', 'event': 'invaded',
                                'mode': 'Defense', 'relation': 'opponent'})
        self.roles.end_defense(' bOb ')
        ally, defeated, remaining = self.annotated(self.alice, self.bob, carol)
        self.assertEqual((ally['role'], defeated['role'], remaining['role']), ('ally', None, 'invader'))
        self.assertEqual(remaining['game_name'], 'Carol')
        # A missing game name cannot safely identify which invader left.
        self.roles.end_defense('')
        self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob, carol)],
                         ['ally', None, None])

    def test_defense_hunter_is_linked_after_confirmed_invader_and_new_peer(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        invader = {'name': 'Nom envahisseur', 'role': 'invader', 'event': 'invaded',
                   'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Nom chasseur', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        self.roles.observe(invader)
        self.roles.update_peers('active', [self.alice, self.bob])
        # A second OCR reading must not discard the arrival order evidence.
        self.roles.observe(invader)
        self.roles.observe(hunter)
        first, second = self.annotated(self.alice, self.bob)
        self.assertEqual((first['role'], first['game_name']), ('invader', 'Nom envahisseur'))
        self.assertEqual((second['role'], second['game_name']), ('hunter', 'Nom chasseur'))
        self.assertEqual((first['name'], second['name']), ('Alice', 'Bob'))

    def test_defense_hunter_requires_prior_defense_invader_even_for_exact_name(self):
        hunter = {'name': 'Bob', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        for preceding in (None, {'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                                 'mode': 'Invasion', 'relation': 'coinvader'}):
            with self.subTest(preceding=preceding):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice, self.bob])
                if preceding:
                    self.roles.observe(preceding)
                self.roles.observe(hunter)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_hunter_early_observation_does_not_bind_after_invader_or_reconnect(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        hunter = {'name': 'Bob', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        self.roles.observe(hunter)
        self.roles.observe({'name': 'Nom envahisseur', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.update_peers('active', [self.alice, self.bob])
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.update_peers('active', [])
        self.roles.update_peers('active', [self.bob])
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_hunter_never_replaces_invader_even_if_name_matches_steam(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Nom envahisseur', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.observe({'name': 'Alice', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        card = self.annotated(self.alice)[0]
        self.assertEqual((card['role'], card['game_name']), ('invader', 'Nom envahisseur'))

    def test_exact_hunter_name_can_disambiguate_after_invader_confirmation(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe({'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.observe({'name': 'Bob', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        first, second, third = self.annotated(self.alice, self.bob, carol)
        self.assertEqual((first['role'], second['role'], third['role']), ('invader', 'hunter', None))

    def test_exact_hunter_name_still_requires_a_complete_snapshot(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.update_peers('active', [self.alice, self.bob, {'id': None, 'name': 'Bob'}])
        self.roles.observe({'name': 'Bob', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_hunter_fallback_refuses_old_or_ambiguous_peers(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        invader = {'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                   'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Nom chasseur', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        # Bob was already present when the invader was identified.
        self.roles.clear()
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(invader)
        self.roles.observe(hunter)
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        # Two new candidates, an invalid participant, or an older unidentified
        # participant prevent guessing which Steam ID belongs to the hunter.
        for previous, current in (([self.alice], [self.alice, self.bob, carol]),
                                  ([self.alice], [self.alice, self.bob, {'id': None}]),
                                  ([self.alice, self.bob], [self.alice, self.bob, carol])):
            with self.subTest(current=current):
                self.roles.clear()
                self.roles.update_peers('active', previous)
                self.roles.observe(invader)
                self.roles.update_peers('active', current)
                self.roles.observe(hunter)
                self.assertTrue(all(card['role'] is None for card in self.annotated(self.bob, carol)))

    def test_hunter_observation_must_be_arrival_in_defense(self):
        invader = {'name': 'Nom envahisseur', 'role': 'invader', 'event': 'invaded',
                   'mode': 'Defense', 'relation': 'opponent'}
        base = {'name': 'Nom chasseur', 'role': 'hunter', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        for change in ({'event': 'summoning'}, {'relation': 'unknown'}, {'mode': 'Invasion'}):
            with self.subTest(change=change):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(invader)
                self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe({**base, **change})
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_hunter_binding_is_cleared_if_invader_leaves_or_defense_ends(self):
        invader = {'name': 'Nom envahisseur', 'role': 'invader', 'event': 'invaded',
                   'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Nom chasseur', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        for clear in ('disconnect', 'departure', 'end', 'reader_restart'):
            with self.subTest(clear=clear):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(invader)
                self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe(hunter)
                self.assertEqual(self.annotated(self.bob)[0]['role'], 'hunter')
                if clear == 'disconnect':
                    self.roles.update_peers('active', [self.bob])
                elif clear == 'departure':
                    self.roles.observe({**invader, 'event': 'left'})
                elif clear == 'end':
                    self.roles.end_defense('Nom envahisseur')
                else:
                    self.roles.update_peers('starting', [])
                    self.roles.update_peers('active', [self.alice, self.bob])
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_identified_second_invader_is_not_recycled_as_hunter(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        first = {'name': 'Alice', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        second = {**first, 'name': 'Bob'}
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(second)
        self.roles.observe({**second, 'event': 'died'})
        self.roles.observe({'name': 'Nom chasseur', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def identified_ally(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        return {'name': 'Envahisseur en jeu', 'role': 'invader', 'event': 'invaded',
                'mode': 'Defense', 'relation': 'opponent'}

    def test_defense_invader_after_identified_ally_uses_only_the_new_peer(self):
        invader = self.identified_ally()
        self.roles.update_peers('active', [self.bob, self.alice])
        self.roles.observe(invader)
        ally, enemy = self.annotated(self.alice, self.bob)
        self.assertEqual((ally['role'], ally['game_name']), ('ally', 'Allié en jeu'))
        self.assertEqual((enemy['role'], enemy['game_name']), ('invader', 'Envahisseur en jeu'))
        self.assertEqual(enemy['name'], 'Bob')
        self.roles.observe(invader)
        self.assertEqual(self.annotated(self.bob)[0]['role'], 'invader')
        self.roles.end_defense('Envahisseur en jeu')
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'ally')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_invader_notification_before_steam_arrival_preserves_the_known_ally(self):
        invader = self.identified_ally()
        self.roles.observe(invader)
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'ally')
        self.now += 3
        self.roles.update_peers('active', [self.alice])
        self.roles.update_peers('active', [self.alice, self.bob])
        self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob)], ['ally', 'invader'])
        self.assertEqual(self.annotated(self.bob)[0]['game_name'], 'Envahisseur en jeu')

    def test_multiple_known_allies_can_exclude_a_single_new_invader(self):
        invader = self.identified_ally()
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.update_peers('active', [self.alice, carol])
        self.roles.observe({'name': 'Carol', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.update_peers('active', [carol, self.bob, self.alice])
        self.roles.observe(invader)
        self.assertEqual([card['role'] for card in self.annotated(self.alice, carol, self.bob)],
                         ['ally', 'ally', 'invader'])

    def test_invader_exclusion_refuses_existing_unknown_and_ambiguous_snapshots(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        for peers in ([self.alice, self.bob, carol], [self.alice, self.bob, {'id': None}],
                      [self.alice, self.bob, dict(self.bob)], [self.alice, self.bob] * 9):
            with self.subTest(peers=peers):
                invader = self.identified_ally()
                self.roles.update_peers('active', peers)
                self.roles.observe(invader)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])
                # Removing the ambiguity later must not invent an arrival.
                self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe(invader)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.clear()
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({'name': 'Alice', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.observe(invader)
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_unknown_departure_cannot_make_a_simultaneous_new_peer_an_invader(self):
        invader = self.identified_ally()
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.update_peers('active', [self.alice, carol])
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(invader)
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_invader_exclusion_does_not_recycle_a_departed_role_or_old_arrival(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                invader = self.identified_ally()
                self.roles.update_peers('active', [self.alice, self.bob])
                if expired:
                    self.now += 61
                else:
                    other_ally = {'name': 'Bob', 'role': 'ally', 'event': 'joined',
                                  'mode': 'Defense', 'relation': 'ally'}
                    self.roles.observe(other_ally)
                    self.roles.observe({**other_ally, 'event': 'left'})
                self.roles.observe(invader)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_new_invader_candidate_has_its_own_sixty_second_window(self):
        for delay, expected in ((10, 'invader'), (30, 'invader'), (60, 'invader'),
                                (60.01, None), (90, None)):
            with self.subTest(delay=delay):
                invader = self.identified_ally()
                self.roles.update_peers('active', [self.alice, self.bob])
                self.now += delay
                # Repeated identical snapshots must not extend the deadline.
                self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe(invader)
                self.assertEqual(self.annotated(self.bob)[0]['role'], expected)
                self.assertEqual(self.annotated(self.alice)[0]['role'], 'ally')

    def test_pending_invader_exclusion_is_cancelled_by_uncertainty_or_departure(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        for reason in ('timeout', 'restart', 'rename', 'ally_left', 'invader_left', 'two_arrivals', 'conflicting_notifications'):
            with self.subTest(reason=reason):
                invader = self.identified_ally()
                self.roles.observe(invader)
                if reason == 'timeout':
                    self.now += 11
                elif reason == 'restart':
                    self.roles.update_peers('starting', [])
                elif reason == 'rename':
                    self.roles.update_peers('active', [dict(self.alice, name='Changed')])
                elif reason == 'ally_left':
                    self.roles.observe({'name': 'Allié en jeu', 'role': 'ally', 'event': 'left'})
                elif reason == 'invader_left':
                    self.roles.observe({**invader, 'event': 'left'})
                elif reason == 'two_arrivals':
                    self.roles.update_peers('active', [self.alice, self.bob, carol])
                else:
                    self.roles.observe({**invader, 'name': 'Autre envahisseur'})
                self.roles.update_peers('active', [self.alice, self.bob])
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_invader_after_ally_can_then_anchor_a_new_hunter(self):
        invader = self.identified_ally()
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(invader)
        self.roles.update_peers('active', [carol, self.alice, self.bob])
        self.roles.observe({'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob, carol)],
                         ['ally', 'invader', 'hunter'])

    def test_invader_from_pending_arrival_is_not_later_recycled_as_a_hunter(self):
        invader = self.identified_ally()
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        self.roles.observe(invader)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe({**invader, 'name': 'Carol'})
        self.roles.observe({**invader, 'event': 'died'})
        self.roles.observe({'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.assertEqual(self.annotated(carol)[0]['role'], 'invader')

    def test_defense_end_discards_an_unmatched_network_arrival(self):
        invader = self.identified_ally()
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.end_defense('Envahisseur en jeu')
        self.roles.observe(invader)
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'ally')
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_invader_exclusion_does_not_apply_to_other_modes_or_unconfirmed_events(self):
        for change in ({'mode': 'Invasion'}, {'relation': 'coinvader'}, {'event': 'summoning'},
                       {'mode': 'Unknown'}, {'relation': 'unknown'}):
            with self.subTest(change=change):
                invader = self.identified_ally()
                self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe({**invader, **change})
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_ally_identified_from_a_pending_exact_name_can_anchor_the_invader(self):
        self.roles.clear()
        self.roles.update_peers('starting', [])
        self.roles.observe({'name': 'Alice', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.update_peers('active', [self.alice])
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({'name': 'Envahisseur en jeu', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.assertEqual([card['role'] for card in self.annotated(self.alice, self.bob)], ['ally', 'invader'])

    def test_ally_and_second_invader_follow_an_identified_invader(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        first = {'name': 'Premier envahisseur', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        second = {**first, 'name': 'Second envahisseur'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob)], ['invader', 'ally'])
        self.assertEqual(self.annotated(self.bob)[0]['game_name'], 'Allié en jeu')
        self.roles.observe({**ally, 'event': 'left'})
        self.roles.update_peers('active', [self.alice])
        self.roles.update_peers('active', [self.alice, carol])
        self.roles.observe(second)
        self.assertEqual([c['role'] for c in self.annotated(self.alice, carol)], ['invader', 'invader'])
        self.assertEqual(self.annotated(carol)[0]['game_name'], 'Second envahisseur')

    def test_second_invader_after_identified_hunter_keeps_prior_roles(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe({**first, 'name': 'Second en jeu'})
        cards = self.annotated(self.alice, self.bob, carol)
        self.assertEqual([c['role'] for c in cards], ['invader', 'hunter', 'invader'])
        self.assertEqual([c['game_name'] for c in cards], ['Premier en jeu', 'Chasseur en jeu', 'Second en jeu'])

    def test_confirmed_hunter_before_steam_then_later_invader(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.stage_arrivals([hunter])
        self.roles.observe(hunter)
        self.now += 3
        self.roles.update_peers('active', [self.alice, self.bob])
        self.now += 12
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe({**first, 'name': 'Second en jeu'})
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob, carol)],
                         ['invader', 'hunter', 'invader'])

    def test_hunter_before_steam_never_guesses_with_conflicting_arrivals(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        second = {**first, 'name': 'Second en jeu'}
        for grouped, hunter_first in ((False, True), (True, True), (False, False), (True, False)):
            with self.subTest(grouped=grouped, hunter_first=hunter_first):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(first)
                for sighting in ((hunter, second) if hunter_first else (second, hunter)):
                    self.roles.observe(sighting)
                self.roles.update_peers('active', [self.alice, self.bob, carol] if grouped else [self.alice, self.bob])
                if not grouped:
                    self.roles.update_peers('active', [self.alice, self.bob, carol])
                self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob, carol)],
                                 ['invader', None, None])

    def test_hunter_before_steam_expires_or_is_cancelled(self):
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        hunter = {'name': 'Chasseur en jeu', 'role': 'hunter', 'event': 'joined',
                  'mode': 'Defense', 'relation': 'ally'}
        for scenario in ('expired', 'status', 'departure', 'invader_departure', 'multiple', 'invalid', 'summoning'):
            with self.subTest(scenario=scenario):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(first)
                observation = {**hunter, 'event': 'summoning'} if scenario == 'summoning' else hunter
                self.roles.stage_arrivals([observation])
                self.roles.observe(observation)
                if scenario == 'expired':
                    self.now += 11
                elif scenario == 'status':
                    self.roles.update_peers('helper_error', [])
                    self.roles.update_peers('active', [self.alice])
                    self.roles.observe(first)
                elif scenario == 'departure':
                    self.roles.observe({**hunter, 'event': 'left'})
                elif scenario == 'invader_departure':
                    self.roles.observe({**first, 'event': 'died'})
                peers = [self.alice, self.bob]
                if scenario == 'multiple':
                    peers.append({'id': '76561198000000003', 'name': 'Carol'})
                elif scenario == 'invalid':
                    peers.append({'id': None, 'name': 'Joueur inconnu'})
                self.roles.update_peers('active', peers)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_ally_after_invader_refuses_ambiguous_stale_or_invalid_candidates(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        enemy = {'name': 'Envahisseur', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        for scenario in ('multiple', 'invalid', 'expired', 'restart', 'old_unknown', 'summoning'):
            with self.subTest(scenario=scenario):
                self.roles.clear()
                self.roles.update_peers('active', [self.alice])
                self.roles.observe(enemy)
                if scenario == 'old_unknown':
                    self.roles.update_peers('active', [self.alice, carol])
                    self.roles.update_peers('active', [self.alice, carol, self.bob])
                elif scenario == 'multiple':
                    self.roles.update_peers('active', [self.alice, self.bob, carol])
                elif scenario == 'invalid':
                    self.roles.update_peers('active', [self.alice, self.bob, {'id': None}])
                else:
                    self.roles.update_peers('active', [self.alice, self.bob])
                if scenario == 'expired':
                    self.now += 61
                elif scenario == 'restart':
                    self.roles.update_peers('starting', [])
                    self.roles.update_peers('active', [self.alice, self.bob])
                self.roles.observe({**ally, 'event': 'summoning'} if scenario == 'summoning' else ally)
                self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_arrival_name_collision_does_not_replace_an_identified_opponent(self):
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe({'name': 'Personnage adverse', 'role': 'invader', 'event': 'invaded',
                            'mode': 'Defense', 'relation': 'opponent'})
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({'name': 'Alice', 'role': 'ally', 'event': 'joined',
                            'mode': 'Defense', 'relation': 'ally'})
        first, second = self.annotated(self.alice, self.bob)
        self.assertEqual((first['role'], first['game_name']), ('invader', 'Personnage adverse'))
        self.assertIsNone(second['role'])

    def test_second_invader_notification_before_peer_can_use_known_opponent(self):
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.observe({**first, 'name': 'Deuxième en jeu'})
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')
        self.now += 3
        self.roles.update_peers('active', [self.alice, self.bob])
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob)], ['invader', 'invader'])

    def test_confirmed_ally_departure_quarantines_steam_until_disconnected(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        first = {'name': 'Premier envahisseur', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        second = {**first, 'name': 'Second envahisseur'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**ally, 'event': 'left'})
        # The departed ally is still visible to Steam but cannot be inferred
        # as an invader. A distinct newly detected ID remains usable.
        self.roles.observe(second)
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob, carol)],
                         ['invader', None, 'invader'])
        self.assertEqual(self.annotated(carol)[0]['game_name'], 'Second envahisseur')
        # An actually disconnected and reconnected ID is eligible as a new
        # connection, but only after another confirmed arrival notification.
        self.roles.update_peers('active', [self.alice, carol])
        self.roles.update_peers('active', [self.alice, carol, self.bob])
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.observe({**ally, 'name': 'Nouvel allié'})
        self.assertEqual(self.annotated(self.bob)[0]['role'], 'ally')

    def test_incomplete_snapshot_does_not_end_departed_peer_quarantine(self):
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**ally, 'event': 'left'})
        self.roles.update_peers('active', [self.alice, {'id': None}])
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({**first, 'name': 'Autre envahisseur'})
        self.assertIsNone(self.annotated(self.bob)[0]['role'])

    def test_departed_ally_disconnect_and_new_invader_can_share_one_snapshot(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        enemy = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(enemy)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**ally, 'event': 'left'})
        # A single Steam refresh can contain both the confirmed ally's
        # disconnect and a genuinely new Steam connection.
        self.roles.update_peers('active', [self.alice, carol])
        self.roles.observe({**enemy, 'name': 'Second en jeu'})
        self.assertEqual([c['role'] for c in self.annotated(self.alice, carol)], ['invader', 'invader'])

    def test_multiple_retired_allies_with_same_game_name_remain_ambiguous(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        enemy = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Nom partagé', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(enemy)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe(ally)
        self.assertEqual([c['role'] for c in self.annotated(self.bob, carol)], ['ally', 'ally'])
        self.roles.observe({**ally, 'event': 'left'})
        self.roles.observe(ally)
        self.assertEqual([c['role'] for c in self.annotated(self.bob, carol)], [None, None])

    def test_confirmed_ally_can_return_before_steam_disconnect(self):
        enemy = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Nom en jeu distinct', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(enemy)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**ally, 'event': 'left'})
        self.assertIsNone(self.annotated(self.bob)[0]['role'])
        self.roles.observe(ally)
        card = self.annotated(self.bob)[0]
        self.assertEqual((card['name'], card['role'], card['game_name']),
                         ('Bob', 'ally', 'Nom en jeu distinct'))
        self.assertEqual(self.annotated(self.alice)[0]['role'], 'invader')

    def test_returning_ally_does_not_override_an_ambiguous_new_connection(self):
        carol = {'id': '76561198000000003', 'name': 'Carol'}
        enemy = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Nom en jeu distinct', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(enemy)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**ally, 'event': 'left'})
        self.roles.update_peers('active', [self.alice, self.bob, carol])
        self.roles.observe(ally)
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob, carol)],
                         ['invader', None, None])

    def test_confirmed_invader_departure_is_not_a_new_ally_or_invader(self):
        first = {'name': 'Premier en jeu', 'role': 'invader', 'event': 'invaded',
                 'mode': 'Defense', 'relation': 'opponent'}
        ally = {'name': 'Allié en jeu', 'role': 'ally', 'event': 'joined',
                'mode': 'Defense', 'relation': 'ally'}
        self.roles.clear()
        self.roles.update_peers('active', [self.alice])
        self.roles.observe(first)
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe(ally)
        self.roles.observe({**first, 'event': 'died'})
        self.roles.observe({**first, 'name': 'Autre envahisseur'})
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob)], [None, 'ally'])
        # A complete disconnect removes quarantine; only a new notification
        # can then re-establish a role for this Steam ID.
        self.roles.update_peers('active', [self.bob])
        self.roles.update_peers('active', [self.alice, self.bob])
        self.roles.observe({**first, 'name': 'Autre envahisseur'})
        self.assertEqual([c['role'] for c in self.annotated(self.alice, self.bob)], ['invader', 'ally'])

    def test_concurrent_updates_observations_and_reads_are_safe(self):
        errors = []
        def work():
            try:
                for _ in range(200):
                    self.roles.update_peers('active', [self.alice])
                    self.observe()
                    self.annotated(self.alice)
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=work) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertFalse(errors)


if __name__ == '__main__':
    unittest.main()
