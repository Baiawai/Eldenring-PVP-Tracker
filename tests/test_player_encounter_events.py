"""Local player cards must reflect only individually recorded PvP results."""
import unittest

from application.player_encounter_events import project_steam_events


class PlayerEncounterEventsTests(unittest.TestCase):
    def setUp(self):
        self.ally = '76561198000000001'
        self.host = '76561198000000002'
        self.invader = '76561198000000003'
        self.event = {
            'event_id': '123e4567-e89b-42d3-a456-426614174000',
            'event_type': 'death', 'occurred_at': '2026-12-03T11:00:00Z',
            'participant_role': 'ally', 'outcome': 'victory',
            'subject_role': 'invader', 'subject_steam_id': self.invader,
            'subject_is_reporter': False, 'duration_seconds': 31,
            'reporter_outcome': 'victory', 'reporter_role': 'host',
            'reporter_duration_seconds': 31, 'reason': None,
        }

    def obs(self, ident, name, events=None, **extra):
        steam = {'id': ident, 'name': name, **extra}
        if events is not None:
            steam['pvp_events'] = events
        return {'id': 42, 'mode': 'Defense', 'date': '2026-12-03 12:00:00', 'steam': steam}

    def test_personal_role_result_subject_and_host_are_taken_from_separate_ids(self):
        rows = [self.obs(self.ally, 'Ally Steam', [self.event], session_host='peer',
                         session_host_basis='steam_lobby_v1', session_host_peer_id=self.host),
                self.obs(self.host, 'Host Steam'), self.obs(self.invader, 'Enemy Steam')]
        event = project_steam_events(rows)[self.ally][0]
        self.assertEqual((event['mode'], event['outcome'], event['subject_name'], event['host_name']),
                         ('Ally', 'victory', 'Enemy Steam', 'Host Steam'))
        self.assertEqual(event['duration_seconds'], 31)
        self.assertEqual(event['kind'], 'participant_event')

    def test_unknown_subject_never_uses_game_name_or_raw_id(self):
        raw = {**self.event, 'subject_steam_id': None}
        event = project_steam_events([self.obs(self.ally, 'Ally Steam', [raw])])[self.ally][0]
        self.assertIsNone(event['subject_name'])
        self.assertNotIn('game_name', event)
        self.assertNotIn('subject_steam_id', event)
        self.assertEqual(project_steam_events([self.obs(self.ally, 'Ally Steam', [{**raw, 'game_name': 'Game-only name'}])]), {})

    def test_reporter_subject_is_not_relabelled_as_an_unknown_steam_id(self):
        raw = {**self.event, 'subject_steam_id': None, 'subject_is_reporter': True}
        event = project_steam_events([self.obs(self.ally, 'Ally Steam', [raw])])[self.ally][0]
        self.assertTrue(event['subject_is_reporter'])
        self.assertIsNone(event['subject_name'])
        invalid = {**raw, 'subject_steam_id': self.invader}
        self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [invalid])]), {})

    def test_identical_copies_are_counted_once_and_late_identity_can_enrich(self):
        unknown = {**self.event, 'subject_steam_id': None}
        rows = [self.obs(self.ally, 'A', [self.event]), self.obs(self.ally, 'A', [unknown]),
                self.obs(self.invader, 'Enemy Steam')]
        events = project_steam_events(rows)[self.ally]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['subject_name'], 'Enemy Steam')

    def test_conflicting_copies_are_not_presented_as_proven(self):
        other = {**self.event, 'outcome': 'defeat'}
        self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [self.event, other])]), {})
        other = {**self.event, 'subject_steam_id': self.host}
        self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [self.event, other])]), {})

    def test_invalid_or_non_neutral_departure_never_becomes_a_personal_result(self):
        for bad in ({**self.event, 'event_type': 'departure'},
                    {**self.event, 'event_id': 'bad'},
                    {**self.event, 'participant_role': 'cooperator'},
                    {**self.event, 'duration_seconds': -1},
                    {**self.event, 'occurred_at': '2026-99-03T11:00:00Z'}):
            with self.subTest(bad=bad):
                self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [bad])]), {})

    def test_departure_reason_is_only_kept_when_recorded(self):
        raw = {**self.event, 'event_type': 'departure', 'outcome': 'neutral', 'reporter_outcome': 'neutral',
               'reason': 'dismissed'}
        event = project_steam_events([self.obs(self.ally, 'A', [raw])])[self.ally][0]
        self.assertEqual((event['event_type'], event['outcome'], event['reason']),
                         ('departure', 'neutral', 'dismissed'))
        self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [{**raw, 'reason': 'made-up'}])]), {})
        self.assertEqual(project_steam_events([self.obs(self.ally, 'A', [{**self.event, 'reason': 'left'}])]), {})

    def test_local_and_network_copies_share_one_event_and_validate_local_references(self):
        event_id = self.event['event_id']
        event = {**self.event, 'reporter_role': 'invader', 'reporter_outcome': 'neutral'}
        local = self.obs(self.ally, 'Ally Steam', local_pvp_events=[event],
                         _local_pvp_event_subject_refs={event_id: 23},
                         _local_pvp_event_host_refs={event_id: {'event_id': 24, 'steam_id': self.host}})
        local['mode'] = 'Invasion'
        enemy = {**self.obs(self.invader, 'Enemy Steam'), 'id': 23}
        host = {**self.obs(self.host, 'Host Steam'), 'id': 24}
        network = self.obs(self.ally, 'Ally Steam', [event], session_host='peer',
                           session_host_basis='steam_lobby_v1', session_host_peer_id=self.host)
        network['mode'] = 'Invasion'
        events = project_steam_events([local, network, enemy, host])[self.ally]
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['subject_name'], events[0]['host_name']), ('Enemy Steam', 'Host Steam'))
        # A reference outside the character's scoped events cannot establish
        # a participant identity, even when the name is present elsewhere.
        local['steam']['_local_pvp_event_subject_refs'][event_id] = 999
        self.assertEqual(project_steam_events([local, enemy, host]), {})

    def test_local_host_reference_requires_the_same_observed_account(self):
        event_id = self.event['event_id']
        event = {**self.event, 'reporter_role': 'invader', 'reporter_outcome': 'neutral'}
        local = self.obs(self.ally, 'Ally Steam', local_pvp_events=[event],
                         _local_pvp_event_subject_refs={event_id: 23},
                         _local_pvp_event_host_refs={event_id: {'event_id': 24, 'steam_id': self.invader}})
        local['mode'] = 'Invasion'
        enemy = {**self.obs(self.invader, 'Enemy Steam'), 'id': 23}
        host = {**self.obs(self.host, 'Host Steam'), 'id': 24}
        projected = project_steam_events([local, enemy, host])[self.ally][0]
        self.assertEqual(projected['subject_name'], 'Enemy Steam')
        self.assertIsNone(projected['host_name'])

    def test_local_host_never_uses_general_metadata_without_event_reference(self):
        event_id = self.event['event_id']
        event = {**self.event, 'reporter_role': 'invader', 'reporter_outcome': 'neutral'}
        local = self.obs(self.ally, 'Ally Steam', local_pvp_events=[event],
                         _local_pvp_event_subject_refs={event_id: 23}, session_host='peer',
                         session_host_basis='steam_lobby_v1', session_host_peer_id=self.host)
        local['mode'] = 'Invasion'
        enemy = {**self.obs(self.invader, 'Enemy Steam'), 'id': 23}
        host = {**self.obs(self.host, 'Host Steam'), 'id': 24}
        self.assertIsNone(project_steam_events([local, enemy, host])[self.ally][0]['host_name'])
        local['steam']['_local_pvp_event_host_refs'] = {
            event_id: {'event_id': 24, 'steam_id': self.invader}}
        self.assertIsNone(project_steam_events([local, enemy, host])[self.ally][0]['host_name'])
        local['steam']['_local_pvp_event_host_refs'][event_id]['steam_id'] = self.host
        self.assertEqual(project_steam_events([local, enemy, host])[self.ally][0]['host_name'], 'Host Steam')

    def test_scoped_legacy_result_is_retained_and_enriched_by_new_event(self):
        legacy = {'event_id': self.event['event_id'], 'role': 'ally', 'outcome': 'victory',
                  'basis': 'defense_death_inference_v1', 'occurred_at': self.event['occurred_at']}
        old = self.obs(self.ally, 'Ally Steam', participant_results=[legacy],
                       _participant_results_scope='defense_death_inference_v1')
        latest = self.obs(self.ally, 'Ally Steam', [self.event], session_host='reporter',
                          session_host_basis='defense_world_v1')
        enemy = self.obs(self.invader, 'Enemy Steam')
        projected = project_steam_events([latest, old, enemy])[self.ally]
        self.assertEqual(len(projected), 1)
        self.assertEqual(projected[0]['subject_name'], 'Enemy Steam')
        self.assertTrue(projected[0]['host_is_reporter'])
        self.assertEqual(projected[0]['reporter_outcome'], 'victory')
        old['steam'].pop('_participant_results_scope')
        self.assertEqual(project_steam_events([old, enemy]), {})

    def test_legacy_invasion_cooperator_is_an_ally_with_a_personal_defeat(self):
        legacy = {'event_id': self.event['event_id'], 'role': 'cooperator', 'outcome': 'defeat',
                  'basis': 'invasion_cooperator_death_v1', 'occurred_at': self.event['occurred_at']}
        old = self.obs(self.ally, 'Ally Steam', invasion_participant_results=[legacy],
                       _invasion_participant_results_scope='invasion_cooperator_death_v1')
        old['mode'] = 'Invasion'
        event = project_steam_events([old])[self.ally][0]
        self.assertEqual((event['mode'], event['outcome'], event['subject_name']),
                         ('Ally', 'defeat', 'Ally Steam'))


if __name__ == '__main__':
    unittest.main()
