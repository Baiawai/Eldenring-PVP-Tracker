"""Synthetic, side-effect-free tests for per-player PvP event projections."""
import unittest
import uuid

from application.pvp_event_rules import project_event


HOST = '76561198000000001'
INVADER = '76561198000000002'
OTHER = '76561198000000003'
ALLY = '76561198000000004'
HUNTER = '76561198000000005'


def peer(ident, role, **extra):
    return {'steam_id': ident, 'role': role, 'since': 100, **extra}


class PvpEventRulesTests(unittest.TestCase):
    def event(self, reporter_role, peers, subject_role, subject=None, **extra):
        return project_event(event_id=str(uuid.uuid4()), event_type='death', occurred_at=120,
                             reporter={'role': reporter_role, 'since': 90}, peers=peers,
                             subject_role=subject_role, subject_steam_id=subject, **extra)

    def test_defense_invader_death_projects_victory_and_defeat_separately(self):
        result = self.event('host', [peer(INVADER, 'invader'), peer(ALLY, 'ally'),
                                     peer(HUNTER, 'hunter')], 'invader', INVADER)
        self.assertEqual([result[x]['outcome'] for x in (INVADER, ALLY, HUNTER)],
                         ['defeat', 'victory', 'victory'])
        self.assertEqual({row['reporter_outcome'] for row in result.values()}, {'victory'})
        self.assertEqual({row['duration_seconds'] for row in result.values()}, {20})
        self.assertEqual({row['reporter_duration_seconds'] for row in result.values()}, {30})

    def test_other_invader_receives_neutral_not_victory(self):
        result = self.event('host', [peer(INVADER, 'invader'), peer(OTHER, 'invader')],
                            'invader', INVADER)
        self.assertEqual(result[OTHER]['outcome'], 'neutral')
        self.assertEqual(result[INVADER]['outcome'], 'defeat')

    def test_unknown_invader_holds_reporter_host_but_not_allies(self):
        result = self.event('host', [peer(ALLY, 'ally'), peer(HUNTER, 'hunter'),
                                     peer(OTHER, 'invader', survives_subject=True)], 'invader')
        self.assertEqual([result[x]['outcome'] for x in (ALLY, HUNTER, OTHER)],
                         ['victory', 'victory', 'neutral'])
        self.assertEqual({row['reporter_outcome'] for row in result.values()}, {None})
        self.assertTrue(all(row['subject_steam_id'] is None for row in result.values()))

    def test_unknown_invader_never_assumes_other_invader_survived(self):
        result = self.event('host', [peer(OTHER, 'invader')], 'invader')
        self.assertEqual((result[OTHER]['participant_role'], result[OTHER]['outcome']), ('unknown', None))

    def test_ally_death_in_invasion_projects_neutrals_and_enemy_win(self):
        result = self.event('invader', [peer(HOST, 'host'), peer(ALLY, 'ally'),
                                        peer(HUNTER, 'hunter')], 'ally', ALLY)
        self.assertEqual([result[x]['outcome'] for x in (HOST, ALLY, HUNTER)],
                         ['neutral', 'defeat', 'neutral'])
        self.assertEqual({row['reporter_outcome'] for row in result.values()}, {'victory'})

    def test_hunter_death_and_host_death_follow_approved_roles(self):
        result = self.event('invader', [peer(HOST, 'host'), peer(ALLY, 'ally'),
                                        peer(HUNTER, 'hunter')], 'hunter', HUNTER)
        self.assertEqual([result[x]['outcome'] for x in (HOST, ALLY, HUNTER)],
                         ['neutral', 'neutral', 'defeat'])
        result = self.event('invader', [peer(HOST, 'host'), peer(ALLY, 'ally'),
                                        peer(OTHER, 'invader')], 'host', HOST)
        self.assertEqual([result[x]['outcome'] for x in (HOST, ALLY, OTHER)],
                         ['defeat', 'defeat', 'victory'])
        self.assertEqual({row['reporter_outcome'] for row in result.values()}, {'victory'})

    def test_host_death_without_invader_is_not_a_pvp_result(self):
        self.assertEqual(self.event('host', [peer(ALLY, 'ally')], 'host',
                                    subject_is_reporter=True), {})

    def test_unknown_host_still_gives_identified_players_their_results(self):
        result = self.event('invader', [peer(ALLY, 'ally'), peer(OTHER, 'invader')], 'host')
        self.assertEqual(result[ALLY]['outcome'], 'defeat')
        self.assertEqual(result[OTHER]['outcome'], 'victory')

    def test_departure_is_neutral_for_all_and_unrelated_to_scores(self):
        result = project_event(event_id=str(uuid.uuid4()), event_type='departure', occurred_at=120,
                               reporter={'role': 'host', 'since': 100},
                               peers=[peer(INVADER, 'invader'), peer(ALLY, 'ally')],
                               subject_role='invader', subject_steam_id=INVADER)
        self.assertEqual({row['outcome'] for row in result.values()}, {'neutral'})
        self.assertEqual({row['reporter_outcome'] for row in result.values()}, {'neutral'})

    def test_invalid_or_incompatible_identity_fails_closed(self):
        with self.assertRaises(ValueError):
            self.event('host', [peer(INVADER, 'invader')], 'ally', INVADER)
        with self.assertRaises(ValueError):
            self.event('host', [peer(INVADER, 'invader')], 'ally', ALLY)
        self.assertEqual(self.event('host', [peer(INVADER, 'invader')], 'unknown'), {})


if __name__ == '__main__':
    unittest.main()
