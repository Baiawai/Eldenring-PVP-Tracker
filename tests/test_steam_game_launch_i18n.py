import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SteamGameLaunchTranslationsTest(unittest.TestCase):
    def test_all_supported_languages_include_launch_setting_and_status_messages(self):
        packs = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
        browser_source = (ROOT / 'static/ui-packs.js').read_text(encoding='utf-8')
        self.assertTrue(browser_source.startswith('window.ELDEN_UI_PACKS = '))
        browser_packs = json.loads(browser_source.removeprefix('window.ELDEN_UI_PACKS = ').strip().removesuffix(';'))
        self.assertEqual(packs, browser_packs)
        keys = ('steam_game_launch', 'steam_game_launch_help', 'steam_game_launch_steam_open',
                'steam_game_launch_incompatible', 'steam_game_launch_error',
                'steam_game_launch_retry_hint', 'online_steam_retry', 'online_steam_status_unavailable',
                'game_launcher_help', 'game_launcher_windows_blocked')
        for language, pack in packs.items():
            with self.subTest(language=language):
                for key in keys:
                    self.assertIsInstance(pack['modern'].get(key), str)
                    self.assertTrue(pack['modern'][key].strip())


if __name__ == '__main__':
    unittest.main()
