import unittest
from unittest.mock import patch

from application import steam_name_hints


class SteamNameHintsTests(unittest.TestCase):
    def test_remembered_name_is_only_a_presentation_hint(self):
        peers = [
            {'id': '1', 'role': 'host', 'game_name': 'Current', 'possible_game_name': 'stale'},
            {'id': '2', 'role': 'ally'},
            {'id': '3', 'role': None, 'possible_game_name': 'stale'},
        ]
        with patch('application.steam_game_names.snapshot', return_value={
                '1': ['Previous'], '2': ['  Older  name  ', 'Another']}):
            result = steam_name_hints.annotate(peers, owner='owner')
        self.assertNotIn('possible_game_name', result[0])
        self.assertEqual(result[0]['game_name'], 'Current')
        self.assertEqual(result[1]['possible_game_name'], 'Older name')
        self.assertNotIn('game_name', result[1])
        self.assertEqual(result[1]['role'], 'ally')
        self.assertNotIn('possible_game_name', result[2])


if __name__ == '__main__':
    unittest.main()
