"""Separate a confirmed new invasion from repeated OCR frames."""
import tempfile
import unittest
from pathlib import Path

from test_coinvader_sightings import load_sightings


class DefenseReentrySightingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sightings = load_sightings()
        self.sightings.database_capture = str(Path(self.directory.name) / 'sightings.sqlite')

    def record(self, event, name='Invader', mode='Defense', relation='opponent'):
        return self.sightings.record_sighting({
            'name': name, 'role': 'invader', 'relation': relation,
            'mode': mode, 'event': event,
        }, observed_at='2026-01-01 12:00:00')

    def test_confirmed_death_and_reentry_open_a_new_cycle_even_in_same_second(self):
        self.assertTrue(self.record('invaded'))
        self.assertFalse(self.record('invaded'))
        self.assertTrue(self.record('died'))
        self.assertFalse(self.record('died'))
        self.assertTrue(self.record('invaded'))
        self.assertFalse(self.record('invaded'))
        self.assertTrue(self.record('died'))
        self.assertFalse(self.record('died'))

    def test_other_players_or_modes_cannot_open_a_defense_cycle(self):
        self.assertTrue(self.record('invaded'))
        self.assertTrue(self.record('died', name='Other'))
        self.assertFalse(self.record('invaded'))
        self.assertTrue(self.record('died', mode='Invasion', relation='coinvader'))
        self.assertFalse(self.record('invaded'))

    def test_death_identity_tracks_a_repeated_message_until_new_arrival(self):
        def capture(event, stamp):
            self.assertTrue(self.sightings.record_sighting({
                'name': 'Invader', 'role': 'invader', 'relation': 'opponent',
                'mode': 'Defense', 'event': event,
            }, observed_at=stamp))
            return self.sightings.recorded_sighting_identity()
        first = capture('died', '2026-01-01 12:00:00')
        second = capture('died', '2026-01-01 12:00:46')
        third = capture('died', '2026-01-01 12:01:32')
        self.assertIsNone(first[2])
        self.assertEqual(second[2], first[0])
        self.assertEqual(third[2], second[0])
        capture('invaded', '2026-01-01 12:01:33')
        fourth = capture('died', '2026-01-01 12:01:34')
        self.assertIsNone(fourth[2])

    def test_upgrading_unknown_death_keeps_the_same_opaque_identity(self):
        self.assertTrue(self.record('died', mode='Unknown', relation='unknown'))
        unknown = self.sightings.recorded_sighting_identity()
        self.assertTrue(self.record('died', mode='Defense', relation='opponent'))
        upgraded = self.sightings.recorded_sighting_identity()
        self.assertEqual(upgraded[0], unknown[0])
        self.assertEqual(upgraded[2], unknown[0])

    def test_new_receipt_keeps_subseconds_but_upgrade_uses_original_row_time(self):
        sighting = {'name': 'Invader', 'role': 'invader', 'relation': 'unknown',
                    'mode': 'Unknown', 'event': 'died'}
        self.assertTrue(self.sightings.record_sighting(sighting, observed_at='2026-01-01 12:00:00.456789'))
        first = self.sightings.recorded_sighting_identity()
        self.assertEqual(first[3], '2026-01-01 12:00:00.456789')
        sighting.update(mode='Defense', relation='opponent')
        self.assertTrue(self.sightings.record_sighting(sighting, observed_at='2026-01-01 12:00:00.987654'))
        upgraded = self.sightings.recorded_sighting_identity()
        self.assertEqual(upgraded[0], first[0])
        self.assertEqual(upgraded[3], '2026-01-01 12:00:00')


if __name__ == '__main__':
    unittest.main()
