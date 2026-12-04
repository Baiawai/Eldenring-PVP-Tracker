"""Recognize confirmed ally departures without guessing Steam identities."""
import unittest

from application.locale_catalog import messages, tracker_notifications
from application.overlay_peer_roles import RoleTracker
from test_coinvader_sightings import load_sightings


class AllyDepartureSightingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sightings = load_sightings()

    def test_catalog_departures_cover_all_game_languages_and_contexts(self):
        for language, catalog in messages().items():
            for ident, event in (('2630000', 'left'), ('2632000', 'left'),
                                 ('2640000', 'dismissed'), ('2642000', 'dismissed')):
                text = catalog[ident].replace('<?leaveName?>', 'TestAlly')
                adapted = text if language == 'frafr' else '\n'.join(tracker_notifications(text, language))
                for mode, known, combat, role, relation, expected_mode in (
                    ('Defense', True, True, 'ally', 'ally', 'Defense'),
                    ('Defense', True, False, 'ally', 'ally', 'Defense'),
                    ('Invasion', True, True, 'cooperator', 'opponent', 'Invasion'),
                ):
                    with self.subTest(language=language, ident=ident, mode=mode, combat=combat):
                        observations = self.sightings.parse_sightings(adapted, mode, known, in_combat=combat)
                        self.assertEqual(observations, [{'name': 'TestAlly', 'role': role,
                            'relation': relation, 'mode': expected_mode, 'event': event}])

    def test_confirmed_departure_retains_colour_but_retires_only_ally_evidence(self):
        roles = RoleTracker()
        ally = {'id': '76561198000000001', 'name': 'SteamName'}
        other = {'id': '76561198000000002', 'name': 'Other'}
        roles.update_peers('active', [ally])
        roles.observe({'name': 'TestAlly', 'role': 'ally', 'event': 'joined',
                       'mode': 'Defense', 'relation': 'ally'})
        roles.update_peers('active', [ally, other])
        roles.observe({'name': 'Other', 'role': 'ally', 'event': 'joined',
                       'mode': 'Defense', 'relation': 'ally'})
        tracker = self.sightings.SightingTracker()
        text = 'Le Doigt crochu TestAlly est retourné dans son monde.'
        self.assertEqual(tracker.observe(text, '', 'Defense', True, now=1, in_combat=False), [])
        self.assertEqual([x['role'] for x in roles.annotate([ally, other])], ['ally', 'ally'])
        observations = tracker.observe(text, '', 'Defense', True, now=2, in_combat=False)
        self.assertEqual(len(observations), 1)
        roles.observe(observations[0])
        self.assertEqual([x['role'] for x in roles.annotate([ally, other])], ['ally', 'ally'])
        snapshot = roles.with_pvp_terminal_snapshot('Defense', lambda evidence: evidence)
        self.assertEqual(snapshot['roles'][ally['id']]['role'], 'unknown')
        self.assertEqual(snapshot['roles'][other['id']]['role'], 'ally')
        self.assertNotIn(ally['id'], roles._bindings)
        self.assertIn(other['id'], roles._bindings)


if __name__ == '__main__':
    unittest.main()
