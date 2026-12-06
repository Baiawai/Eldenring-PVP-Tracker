"""Exercise the live card renderer using only synthetic browser data."""
import os
import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ROOT = Path(__file__).resolve().parents[1]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


@unittest.skipUnless(CHROME.is_file() and sync_playwright, 'Google Chrome or Playwright is not installed')
class SteamCardGameNameTests(unittest.TestCase):
    def test_only_the_associated_card_shows_the_game_name_in_white(self):
        markup = '''<div class="steam-peer-card"><p id="steam_peer_status"></p>
            <ul id="steam_peer_list"></ul></div><p id="steam_profile_status"></p>
            <p id="steam_settings_status"></p><select id="steam_peer_enabled"></select>
            <p id="steam_ping_status"></p><button id="steam_ping_activate"></button>
            <p id="steam_ping_help"></p><code id="steam_command"></code>
            <button id="steam_copy_command"></button>'''
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
            for width in (320, 768, 1440):
                with self.subTest(width=width):
                    page = browser.new_page(viewport={'width': width, 'height': 850})
                    try:
                        page.set_content(markup)
                        page.add_style_tag(path=str(ROOT / 'static/style.css'))
                        page.evaluate('''() => {
                            window.trackerOverlayOptions = {show_player_name:true};
                            window.appendIpCountry = () => {};
                            window.uiSetStatus = () => {};
                            window.__peers = {status:'active', enabled:true, ping_mode:'active',
                                world_host:{peer_id:'76561198000000001', name:'NO NAME'}, peers:[
                                    {id:'76561198000000001', name:'Steam One', role:'host',
                                     lobby_host:true, game_name:'NO NAME'},
                                    {id:'76561198000000002', name:'Steam Two', role:'hunter'}]};
                            window.fetch = async () => ({ok:true, json:async () => window.__peers});
                            window.setInterval = fn => { window.__refreshPeers = fn; return 1; };
                        }''')
                        page.add_script_tag(path=str(ROOT / 'static/steam-peers.js'))
                        page.wait_for_selector('.steam-peer-item')
                        cards = page.locator('.steam-peer-item')
                        self.assertEqual(cards.count(), 2)
                        name = cards.nth(0).locator('.steam-peer-game-name')
                        self.assertTrue(name.is_visible())
                        self.assertEqual(name.inner_text(), 'NO NAME')
                        self.assertEqual(name.evaluate('node => getComputedStyle(node).color'), 'rgb(255, 255, 255)')
                        self.assertTrue(cards.nth(1).locator('.steam-peer-game-name').is_hidden())
                        self.assertEqual(page.locator('.steam-world-host').count(), 0)
                        page.evaluate('''async () => {
                            window.__peers.peers[0].game_name = '';
                            await window.__refreshPeers();
                        }''')
                        self.assertTrue(name.is_hidden())
                        # The same Steam/game name is still a valid identified game name.
                        page.evaluate('''async () => {
                            window.__peers.peers[0].game_name = 'Steam One';
                            await window.__refreshPeers();
                        }''')
                        self.assertTrue(name.is_visible())
                        self.assertEqual(name.inner_text(), 'Steam One')
                        # Every role uses the same literal game-name field,
                        # even when Steam and game spelling differ only by case.
                        for role in ('ally', 'hunter', 'invader', 'cooperator', 'duelist', 'host'):
                            page.evaluate('''async role => {
                                const peer = window.__peers.peers[0];
                                peer.role = role; peer.lobby_host = role === 'host';
                                peer.game_name = 'steam one';
                                await window.__refreshPeers();
                            }''', role)
                            self.assertTrue(name.is_visible(), role)
                            self.assertEqual(name.inner_text(), 'steam one', role)
                            self.assertEqual(name.evaluate('node => getComputedStyle(node).color'), 'rgb(255, 255, 255)', role)
                        page.evaluate('''async () => {
                            delete window.__peers.peers[0].game_name;
                            await window.__refreshPeers();
                        }''')
                        self.assertTrue(name.is_hidden())
                        page.evaluate('''async () => {
                            window.__peers.peers[0].possible_game_name = '<Ancien personnage>';
                            await window.__refreshPeers();
                        }''')
                        self.assertEqual(name.inner_text(), '≈ <Ancien personnage>')
                        self.assertEqual(name.locator('ancien').count(), 0)
                        page.evaluate('''async () => {
                            window.__peers.peers[0].game_name = '<b>Nom en jeu</b>';
                            await window.__refreshPeers();
                        }''')
                        self.assertEqual(name.inner_text(), '<b>Nom en jeu</b>')
                        self.assertEqual(name.locator('b').count(), 0)
                        # The overlay setting does not hide essential names on
                        # the tracker card, including a cached false setting.
                        page.evaluate("document.dispatchEvent(new CustomEvent('tracker-overlay-options-change', {detail:{show_player_name:false}}))")
                        self.assertTrue(name.is_visible())
                        self.assertEqual(name.inner_text(), '<b>Nom en jeu</b>')
                    finally:
                        page.close()
            browser.close()


if __name__ == '__main__':
    unittest.main()
