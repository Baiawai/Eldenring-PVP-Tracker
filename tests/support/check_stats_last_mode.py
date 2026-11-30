"""Check the actual last-mode UI logic without running the tracker."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
source = (ROOT / 'static/app.js').read_text(encoding='utf-8')
guard = source[source.index("var selected_stats_mode = 'Arena';"):source.index('// Other tabs use the same selected character.')]
picker = source[source.index('function initializeLastPlayedStatsMode()'):source.index('\nfunction intervall(){')]


def check(page):
    page.set_content('''<section id="stats_panel" aria-labelledby="stats_title"><header class="stats-header">
      <h1 id="stats_title">Statistiques</h1><div class="stats-character-summary">Ancienne carte</div><label class="stats-mode-picker"><select id="stats_mode_choice">
      <option value="auto">Auto</option><option value="Arena">Arène</option>
      <option value="Invasion">Invasion</option><option value="Defense">Défense</option></select></label></header>
      <nav><button data-stats-mode="auto">Auto</button></nav><button class="chartResize">Zoom</button>
      <div class="modal_chart"></div><p id="stats_mode_error"></p><span class="victory_count">999</span></section>''')
    page.add_script_tag(path=str(ROOT / 'static/jquery.js'))
    page.evaluate('''() => {
      window.trackerSelectedCharacter = {id:'A'};
      window.requests = [];
      window.fetch = url => new Promise((resolve, reject) => requests.push({url, resolve, reject}));
      window.reply = (index, data, ok=true) => requests[index].resolve({ok, json:() => Promise.resolve(data)});
      window.chart_request_version = 0; window.myChart = 0;
      window.mode_chart = '7j'; window.mode_window = 1;
      window.statsUpdates = [];
      window.refreshInfoStats = () => statsUpdates.push('stats:' + selected_stats_mode);
      window.updateStatsModeVisibility = () => {};
      window.launchChart = () => statsUpdates.push('chart:' + selected_stats_mode);
      window.appStatus = () => {};
    }''')
    page.add_script_tag(content=guard + '\n' + picker)
    assert page.locator('.stats-header').count() == 0
    assert page.locator('#stats_mode_choice').count() == 1
    assert page.locator('#stats_panel').get_attribute('aria-label') == 'Statistiques'
    assert page.locator('#stats_mode_choice option[value="auto"]').count() == 0
    assert page.locator('[data-stats-mode="auto"], .chartResize, .modal_chart').count() == 0

    page.evaluate('initializeLastPlayedStatsMode()')
    assert page.evaluate('statsModePending') is True
    assert page.locator('.victory_count').text_content() == '—'
    page.evaluate("reply(0, {character_id:'A', mode:'Invasion'})")
    page.wait_for_function("selected_stats_mode === 'Invasion'")
    assert page.locator('#stats_mode_choice').input_value() == 'Invasion'
    assert page.evaluate('statsUpdates') == ['stats:Invasion', 'chart:Invasion']

    # A click during the request wins over a late server response.
    page.evaluate('initializeLastPlayedStatsMode()')
    page.select_option('#stats_mode_choice', 'Defense')
    page.evaluate("reply(1, {character_id:'A', mode:'Arena'})")
    page.wait_for_timeout(50)
    assert page.evaluate('selected_stats_mode') == 'Defense'
    assert page.evaluate('statsModePending') is False

    # Switching characters invalidates the previous request and its result.
    page.evaluate('''() => {
      initializeLastPlayedStatsMode();
      window.trackerSelectedCharacter = {id:'B'};
      initializeLastPlayedStatsMode();
      reply(2, {character_id:'A', mode:'Arena'});
      reply(3, {character_id:'B', mode:'Invasion'});
    }''')
    page.wait_for_function("selected_stats_mode === 'Invasion' && !statsModePending")
    assert page.locator('#stats_mode_choice').input_value() == 'Invasion'

    # An unavailable endpoint cannot silently pretend to know the last mode.
    page.evaluate("initializeLastPlayedStatsMode(); reply(4, {}, false)")
    page.wait_for_function('statsModeUnavailable === true')
    page.select_option('#stats_mode_choice', 'Arena')
    assert page.evaluate('statsModeUnavailable') is False
    assert page.evaluate('selected_stats_mode') == 'Arena'


if __name__ == '__main__':
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(CHROME) if CHROME.exists() else None)
        try:
            check(browser.new_page())
        finally:
            browser.close()
    print('Mode des statistiques : dernier mode, clic manuel et changements de personnage vérifiés.')
