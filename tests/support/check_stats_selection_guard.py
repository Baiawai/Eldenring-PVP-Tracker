"""Exercise the actual legacy statistics guards on a synthetic page."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
source = (ROOT / 'static/app.js').read_text(encoding='utf-8')
guards = source[source.index('function selectedStatsCharacterId()'):source.index('// Other tabs use the same selected character.')]
refresh = source[source.index('function refreshInfoStats()'):source.index("$('#stats_mode_choice').on('change'")]
render = source[source.index('function renderInfoStats(user)'):source.index('function updateStatsModeVisibility()')]
period_controls = source[source.index('mode_chart = "30j";'):source.index('var chart_loaded = false;')]


def check(page):
    page.set_content('''<html><body><section id="stats_panel"><span class="victory_count">999</span>
      <div class="chart-canvas-container"><canvas></canvas></div><p id="stats_mode_error"></p></section></body></html>''')
    page.add_script_tag(path=str(ROOT / 'static/jquery.js'))
    page.evaluate('''() => {
      window.selected_stats_mode = 'Arena'; window.stats_request_version = 0;
      window.chart_request_version = 0; window.stats_last_chart_snapshot = null;
      window.myChart = {destroy:() => {window.destroyed = true;}};
      window.trackerDataScope = {refresh:() => {window.refreshed = true;}};
      window.trackerSelectedCharacter = null;
      window.requests = []; window.invalidated = 0;
      addEventListener('tracker-stats-identity-invalid', () => window.invalidated++);
      $.get = (url, params, success) => { const item = {url, params, success}; window.requests.push(item); return {fail:fn => {item.fail = fn;}}; };
      window.renderInfoStats = user => {document.querySelector('#stats_panel .victory_count').textContent = user[2];};
      window.appStatus = () => {};
    }''')
    page.add_script_tag(content=guards + '\n' + refresh)
    page.evaluate('refreshInfoStats()')
    assert page.evaluate('requests.length') == 0
    assert page.locator('#stats_panel .victory_count').text_content() == '—'
    assert page.locator('.chart-canvas-container canvas').count() == 0
    page.evaluate('''() => {
      window.trackerSelectedCharacter = {id:'A'}; refreshInfoStats();
      window.trackerSelectedCharacter = {id:'B'}; invalidateDisplayedStats(); refreshInfoStats();
      requests[0].success({request:'success', character_id:'A', user:[null,null,111]});
    }''')
    assert page.locator('#stats_panel .victory_count').text_content() == '—'
    page.evaluate("requests[1].success({request:'success',character_id:'A',user:[null,null,222]})")
    assert page.locator('#stats_panel .victory_count').text_content() == '—'
    assert page.evaluate('invalidated') == 1
    page.evaluate("refreshInfoStats(); requests[2].success({request:'success',character_id:'B',user:[null,null,3]})")
    assert page.locator('#stats_panel .victory_count').text_content() == '3'
    page.evaluate("window.trackerSelectedCharacter = null; invalidateDisplayedStats()")
    assert page.locator('#stats_panel .victory_count').text_content() == '—'


def check_live_updates(page):
    page.set_content('''<section id="stats_panel"><div class="stats-overview"><b class="victory_count">8</b>
      <b class="egality_count">3</b><b class="ratio_count">55</b></div>
      <div class="stats-details"><b class="egality_count">0</b><b class="score_count">0</b></div>
      <p id="stats_mode_error"></p></section>''')
    page.add_script_tag(path=str(ROOT / 'static/jquery.js'))
    page.evaluate('''() => {
      window.selected_stats_mode = 'Arena'; window.stats_last_chart_snapshot = null;
      window.mode_chart = '7j'; window.mode_window = 1; window.events = 0;
      window.launchChart = () => {}; window.appStatus = () => {};
      addEventListener('tracker-stats-updated', () => window.events++);
    }''')
    page.add_script_tag(content=render)
    page.evaluate('''() => {
      const user = Array(20).fill(0); user[2] = 100; user[4] = 30; user[16] = 77;
      renderInfoStats(user); renderInfoStats(user);
      user[10] = 1; renderInfoStats(user);
    }''')
    assert page.locator('.stats-overview .victory_count').text_content() == '8'
    assert page.locator('.stats-overview .egality_count').text_content() == '3'
    assert page.locator('.stats-overview .ratio_count').text_content() == '55'
    assert page.locator('.stats-details .egality_count').text_content() == '30'
    assert page.locator('.stats-details .score_count').text_content() == '77'
    assert page.evaluate('events') == 1


def check_default_period_with_cached_template(page):
    # A previously loaded template can still mark 7 days as active.
    page.set_content('''<div class="btn-chart"><button mode="7j" class="active">7j</button>
      <button mode="30j">30j</button><button mode="all">Tout</button></div>''')
    page.add_script_tag(path=str(ROOT / 'static/jquery.js'))
    page.evaluate("window.launchChart = period => { window.lastChartPeriod = period; }")
    page.add_script_tag(content=period_controls)
    assert page.evaluate('mode_chart') == '30j'
    assert page.locator('.btn-chart button.active').get_attribute('mode') == '30j'
    page.locator('.btn-chart button[mode="7j"]').click()
    assert page.evaluate('mode_chart') == '7j'
    assert page.evaluate('lastChartPeriod') == '7j'
    assert page.locator('.btn-chart button.active').get_attribute('mode') == '7j'


if __name__ == '__main__':
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(CHROME) if CHROME.exists() else None)
        try:
            check(browser.new_page())
            check_live_updates(browser.new_page())
            check_default_period_with_cached_template(browser.new_page())
        finally:
            browser.close()
    print('Statistiques : identité requise et anciennes réponses rejetées.')
