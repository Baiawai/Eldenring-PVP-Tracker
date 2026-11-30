"""Check dominance names against the real application button cascade."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
STYLES = (
    'font.css', 'datatables.min.css', 'style.css', 'statistique.css',
    'selects.css', 'players.css', 'history.css', 'stats-page.css',
    'leaderboard.css', 'information.css', 'app-typography.css',
    'sidebar-notifications.css', 'event-banners.css',
    'sidebar-minimal-grace.css', 'character-selection.css',
)


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(CHROME))
        page = browser.new_page()
        page.set_content('''<!doctype html><html><body><div class="app-content">
          <section id="stats_panel" class="stats-page">
            <div class="stats-dominance-group"><div class="stats-dominance-players">
              <table class="stats-dominance-table"><tbody><tr><td>
                <div class="stats-dominance-identity"><button type="button"
                 class="stats-dominance-player-name" onclick="window.clicked=true">Joueur fictif</button></div>
              </td></tr></tbody></table>
            </div></div><button class="test-ordinary">Autre bouton</button>
          </section></div></body></html>''')
        for name in STYLES:
            page.add_style_tag(content=(ROOT / 'static' / name).read_text(encoding='utf-8'))
        player = page.locator('.stats-dominance-player-name')
        def assert_transparent():
            style = player.evaluate('el => { const s = getComputedStyle(el); return [s.backgroundColor, s.backgroundImage, s.boxShadow, s.filter]; }')
            assert style == ['rgba(0, 0, 0, 0)', 'none', 'none', 'none'], style
        assert 'linear-gradient' in page.locator('.test-ordinary').evaluate('el => getComputedStyle(el).backgroundImage')
        assert_transparent()
        player.hover()
        assert_transparent()
        page.keyboard.press('Tab')
        assert player.evaluate('el => el.matches(":focus-visible")')
        assert player.evaluate('el => getComputedStyle(el).outlineStyle') != 'none'
        assert_transparent()
        page.keyboard.press('Enter')
        assert page.evaluate('window.clicked === true')
        browser.close()


if __name__ == '__main__':
    main()
