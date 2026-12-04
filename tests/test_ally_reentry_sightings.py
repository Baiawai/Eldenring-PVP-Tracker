"""Independent ally returns are not discarded as repeated OCR frames."""
import tempfile
import unittest
from pathlib import Path

from test_coinvader_sightings import load_sightings


class AllyReentrySightingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sightings = load_sightings()
        self.sightings.database_capture = str(Path(self.directory.name) / 'sightings.sqlite')

    def record(self, event, second, *, name='Ally', role='ally', relation='ally', mode='Defense'):
        return self.sightings.record_sighting({
            'name': name, 'role': role, 'relation': relation, 'mode': mode, 'event': event,
        }, observed_at=f'2026-01-01 12:00:{second:02d}')

    def test_confirmed_departure_allows_a_new_arrival_and_departure(self):
        for terminal in ('left', 'dismissed', 'died'):
            with self.subTest(terminal=terminal):
                # Each name is isolated from other cases, as in real observations.
                name = 'Ally-' + terminal
                self.assertTrue(self.record('joined', 0, name=name))
                self.assertFalse(self.record('joined', 1, name=name))
                self.assertTrue(self.record(terminal, 2, name=name))
                self.assertTrue(self.record('joined', 3, name=name))
                self.assertFalse(self.record('joined', 4, name=name))
                self.assertTrue(self.record(terminal, 5, name=name))
                self.assertFalse(self.record(terminal, 6, name=name))

    def test_other_players_or_sides_do_not_open_a_new_cycle(self):
        self.assertTrue(self.record('joined', 0))
        self.assertTrue(self.record('left', 1, name='Other'))
        self.assertTrue(self.record('left', 2, role='cooperator', relation='opponent', mode='Invasion'))
        self.assertFalse(self.record('joined', 3))

    def test_opponent_cooperator_reentry_stays_in_its_own_mode(self):
        params = dict(role='cooperator', relation='opponent', mode='Invasion')
        self.assertTrue(self.record('joined', 0, **params))
        self.assertTrue(self.record('left', 1, **params))
        self.assertTrue(self.record('joined', 2, **params))
        self.assertFalse(self.record('joined', 3, **params))


if __name__ == '__main__':
    unittest.main()
