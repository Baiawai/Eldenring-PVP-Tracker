"""Exercise scoped history and archive browsing with synthetic browser data."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
chrome = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=str(chrome), headless=True)
    try:
        page = browser.new_page(viewport={'width': 900, 'height': 800})
        page.set_content('''<button id="menu_button_history">History</button>
          <button id="menu_button_captures"></button><button id="menu_button_multi"></button>
          <button id="menu_button_settings"></button><button id="menu_button_players"></button>
          <button id="menu_button_info"></button><button id="start"></button>
          <section id="history_panel" hidden><label for="history_mode">Category</label>
          <select id="history_mode"><option value="all">All</option></select>
          <span id="history_count"></span><div id="history_list"></div><button id="history_more"></button></section>
          <div class="settings-panel"><div class="contente_settings" setting="9">
            <div class="history-storage-controls"><span id="history_storage_size"></span>
              <button id="history_purge"></button><button id="history_archive"></button></div>
            <p id="history_storage_note"></p><p id="history_monitor_note"></p><p id="history_action_status"></p>
            <section class="history-archives"><div id="history_archives_list"></div></section>
          </div></div>''')
        page.add_script_tag(path=str(root / 'static/ui-i18n.js'))
        page.evaluate('''() => {
          window.scope = 'current'; window.requests = [];
          window.trackerDataScope = {get:() => window.scope};
          window.uiT = (key, fallback) => fallback;
          window.uiSetStatus = (node, key, fallback) => { node.textContent = fallback || ''; node.dataset.status = key || ''; };
          window.fetch = async (path, options={}) => {
            const url = new URL(path, 'http://tracker.test'); window.requests.push(url.pathname + url.search);
            if (url.pathname.endsWith('/restore')) return {ok:false, json:async()=>({reason:'archive_id_conflict'})};
            const unassigned = url.searchParams.get('scope') === 'unassigned';
            const event = {id:1,date:'2020-01-01 00:00:00',mode:'Arena',kind:'detection',metadata:null,
              message:url.searchParams.has('archive_id') ? 'Archive non attribuée' : unassigned ? 'Ancien événement' : 'Combat du personnage'};
            const data = url.pathname === '/history-storage' ? {request:'success',character_id:unassigned ? null : 'owner',
              history:{events:1,bytes:50,estimated:true}, monitor_running:false,
              archives:[{id:7,created_at:'2020-01-01 00:00:00',events:1,bytes:50}]} :
              {request:'success', events:[event], has_more:false};
            return {ok:true,json:async()=>data};
          };
        }''')
        page.add_script_tag(path=str(root / 'static/history.js'))
        page.locator('#menu_button_history').click()
        page.wait_for_selector('.history-entry')
        assert 'Combat du personnage' in page.locator('#history_list').inner_text()
        page.evaluate("window.scope='unassigned'; window.dispatchEvent(new Event('tracker-data-scope-change'))")
        page.wait_for_function("document.querySelector('#history_list').textContent.includes('Ancien événement')")
        assert page.locator('#history_purge').is_disabled() and page.locator('#history_archive').is_disabled()
        view = page.locator('#history_archives_list button')
        view.wait_for(state='visible')
        assert view.count() == 1 and view.inner_text() == 'Consulter'
        view.click()
        page.wait_for_function("document.querySelector('#history_list').textContent.includes('Archive non attribuée')")
        assert page.locator('.history-archive-view').is_visible()
        page.locator('.history-archive-view button').click()
        page.wait_for_function("document.querySelector('#history_list').textContent.includes('Ancien événement')")
        page.evaluate("window.scope='current'; window.dispatchEvent(new Event('tracker-data-scope-change'))")
        page.wait_for_function("document.querySelector('#history_list').textContent.includes('Combat du personnage')")
        assert page.locator('#history_archives_list button').count() == 2
        page.locator('#history_archives_list button').last.click()
        assert page.locator('.tracker-destructive .tracker-cancel').evaluate('el => document.activeElement === el')
        page.keyboard.press('Escape')
        assert not page.evaluate("window.requests.some(url => url.includes('/delete'))")
        page.locator('#history_archives_list button').first.click()
        page.locator('.tracker-dialog[data-section="history"] .tracker-accept').click()
        page.wait_for_function("document.querySelector('#history_action_status').dataset.status === 'history_archive_id_conflict'")
        assert 'archive et l’historique sont conservés' in page.locator('#history_action_status').inner_text()
        print('Scoped history: selection, browsing, return and archive collision verified.')
    finally:
        browser.close()
