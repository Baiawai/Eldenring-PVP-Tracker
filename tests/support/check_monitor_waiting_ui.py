"""Exercise game-waiting status with synthetic data, without launching Steam."""
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def read(relative):
    return (ROOT / relative).read_text(encoding='utf-8')


def main():
    packs = json.loads(read('application/locales/ui_packs.json'))
    for language, pack in packs.items():
        for key in ('monitor_waiting_launch_hint', 'monitor_game_closed_hint', 'monitor_game_resumed_hint', 'monitor_tracking_active', 'monitor_launch_game'):
            assert pack['modern'].get(key, '').strip(), (language, key)
    source = read('static/app.js')
    function = source.split('// The profile drawer is independent from the statistics page.', 1)[1].split('\nfunction renderSidebar()', 1)[0]
    html = '<!doctype html><html lang="fr"><body><div class="cadreStats"><p class="elden-on simple monitor-status monitor-starting">Initialisation</p></div></body></html>'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            for width in (390, 1024):
                page = browser.new_page(viewport={'width': width, 'height': 800})
                page.set_content(html)
                for stylesheet in ('static/style.css', 'static/stats-page.css', 'static/app-typography.css', 'static/event-banners.css'):
                    page.add_style_tag(content=read(stylesheet))
                page.add_style_tag(content='.cadreStats {display:block; position:static; width:100%; height:auto;}')
                page.add_script_tag(content=read('static/jquery.js'))
                page.add_script_tag(content=read('static/ui-packs.js'))
                page.add_script_tag(content='''
                    var text_active = ['', '', '', '', 'Initialisation'];
                    var currentLanguage = 'fra';
                    function appT(key, fallback) { return window.ELDEN_UI_PACKS[currentLanguage]?.modern?.[key] || fallback; }
                ''' + function)
                page.evaluate('sidebarTracking=true; resetGameSessionNotice(true); renderMonitorStatus()')
                status = page.locator('.monitor-status')
                assert 'monitor-game-checking' in status.get_attribute('class')
                assert page.locator('.monitor-launch-game').count() == 0
                page.evaluate('sidebarMonitorReady=true; sidebarGameRunning=false; renderMonitorStatus()')
                assert 'monitor-game-waiting' in status.get_attribute('class')
                page.wait_for_function("getComputedStyle(document.querySelector('.monitor-status')).color === 'rgb(217, 149, 131)'")
                assert page.locator('.monitor-waiting-title').inner_text() == 'En attente du jeu'
                assert page.locator('.monitor-waiting-hint').inner_text() == 'Lancez le jeu pour commencer à tracker vos rencontres avec les autres joueurs'
                link = page.locator('.monitor-launch-game')
                assert link.inner_text() == 'Lancer le jeu Elden Ring'
                assert link.get_attribute('href') == 'steam://run/1245620'
                assert link.evaluate('(el) => getComputedStyle(el).cursor') == 'pointer'
                if width == 1024:
                    status.screenshot(path=str(Path(os.environ['TEMP']) / 'tracker-game-waiting.png'))
                link.focus()
                page.evaluate('renderMonitorStatus()')
                assert page.evaluate("document.activeElement === document.querySelector('.monitor-launch-game')")
                page.evaluate("currentLanguage='eng'; renderMonitorStatus()")
                assert page.locator('.monitor-launch-game').inner_text() == packs['eng']['modern']['monitor_launch_game']
                assert page.evaluate("document.activeElement === document.querySelector('.monitor-launch-game')")
                for language in packs:
                    page.evaluate('(language) => { currentLanguage=language; renderMonitorStatus(); }', language)
                    assert page.locator('.monitor-launch-game').inner_text() == packs[language]['modern']['monitor_launch_game']
                    assert page.locator('.monitor-waiting-hint').inner_text() == packs[language]['modern']['monitor_waiting_launch_hint']
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.evaluate('sidebarGameRunning=true; renderMonitorStatus()')
                assert 'monitor-game-waiting' not in status.get_attribute('class')
                assert 'monitor-game-checking' not in status.get_attribute('class')
                page.wait_for_function("getComputedStyle(document.querySelector('.monitor-status')).color === 'rgb(233, 203, 130)'")
                assert page.locator('.monitor-launch-game').count() == 0
                page.evaluate('sidebarGameRunning=null; renderMonitorStatus()')
                assert 'monitor-game-checking' in status.get_attribute('class')
                assert page.locator('.monitor-launch-game').count() == 0
                # Seeing a window without any tracking events does not report closure.
                page.evaluate('''() => {
                    currentLanguage='fra'; resetGameSessionNotice(true);
                    rememberGameSessionActivity({monitor_running:true,game_running:true,datas:{text:"Let's gooo ! [ 12:00 ]"}});
                    sidebarGameRunning=false; renderMonitorStatus(); syncGameClosedNotice(true);
                }''')
                assert page.locator('.monitor-waiting-hint').count() == 1
                assert page.locator('#monitor_game_closed').count() == 0
                # Event and absent window in the same response, as when a tab attaches.
                page.evaluate('''() => {
                    resetGameSessionNotice(false);
                    rememberGameSessionActivity({monitor_running:true,game_running:false,datas:{text:'Joueur détecté [ 12:01 ]'},session_summary:{combats:0}});
                    sidebarGameRunning=false; renderMonitorStatus();
                    document.querySelector('.cadreStats').insertAdjacentHTML('beforeend','<p id="fixture_event">Joueur détecté</p>');
                    syncGameClosedNotice(true);
                }''')
                assert status.inner_text() == 'En attente du jeu'
                notice = page.locator('#monitor_game_closed')
                assert notice.count() == 1
                assert notice.locator('.monitor-game-closed-hint').inner_text() == 'Nous ne détectons plus la fenêtre du jeu. S’il est fermé, relancez-le pour continuer à tracker vos rencontres avec les autres joueurs'
                assert notice.locator('a').get_attribute('href') == 'steam://run/1245620'
                assert page.evaluate("document.querySelector('.cadreStats').lastElementChild.id") == 'monitor_game_closed'
                notice.locator('a').focus()
                page.evaluate('renderMonitorStatus(); syncGameClosedNotice(true); syncGameClosedNotice(true)')
                assert notice.count() == 1
                assert page.evaluate("document.activeElement === document.querySelector('#monitor_game_closed a')")
                # The existing notice keeps its place and focus while later
                # feed items are appended after it.
                page.evaluate('''() => {
                    document.querySelector('.cadreStats').insertAdjacentHTML('beforeend','<p class="simple_victory" id="fixture_result">Victoire</p>');
                    syncGameClosedNotice(true);
                }''')
                assert page.evaluate("document.querySelector('#monitor_game_closed').nextElementSibling.id") == 'fixture_result'
                assert page.evaluate("document.activeElement === document.querySelector('#monitor_game_closed a')")
                for language in packs:
                    page.evaluate('(language) => {currentLanguage=language; renderMonitorStatus();}', language)
                    assert notice.locator('.monitor-game-closed-hint').inner_text() == packs[language]['modern']['monitor_game_closed_hint']
                page.evaluate("currentLanguage='fra'; sidebarGameRunning=true; renderMonitorStatus()")
                assert notice.count() == 1
                assert 'monitor-game-resumed' in notice.get_attribute('class')
                assert page.locator('.monitor-game-closed').count() == 2
                assert page.locator('.monitor-game-closed').first.locator('a').is_hidden()
                assert page.evaluate("document.querySelector('#fixture_result').nextElementSibling.id") == 'monitor_game_closed'
                assert notice.locator('.monitor-game-closed-hint').inner_text() == 'Fenêtre du jeu détectée : le suivi de vos rencontres peut reprendre'
                assert notice.locator('a').is_hidden()
                assert status.inner_text() == 'Suivi actif'
                page.wait_for_function("getComputedStyle(document.querySelector('#monitor_game_closed')).color === 'rgb(233, 203, 130)'")
                for language in packs:
                    page.evaluate('(language) => {currentLanguage=language; renderMonitorStatus();}', language)
                    assert notice.locator('.monitor-game-closed-hint').inner_text() == packs[language]['modern']['monitor_game_resumed_hint']
                    assert page.locator('.monitor-game-closed').first.locator('.monitor-game-closed-hint').inner_text() == packs[language]['modern']['monitor_game_closed_hint']
                    assert status.inner_text() == packs[language]['modern']['monitor_tracking_active']
                page.evaluate('sidebarGameRunning=null; renderMonitorStatus(); syncGameClosedNotice(true)')
                assert 'monitor-game-resumed' in notice.get_attribute('class')
                # Without an intervening event, the same current notice changes
                # state in place, even over repeated polls.
                page.evaluate('sidebarGameRunning=false; renderMonitorStatus(); syncGameClosedNotice(true)')
                assert notice.count() == 1
                assert page.locator('.monitor-game-closed').count() == 2
                assert 'monitor-game-resumed' not in notice.get_attribute('class')
                assert notice.locator('a').is_visible()
                page.wait_for_function("getComputedStyle(document.querySelector('#monitor_game_closed')).color === 'rgb(217, 149, 131)'")
                page.evaluate('sidebarGameRunning=true; renderMonitorStatus(); syncGameClosedNotice(true)')
                page.evaluate("document.querySelector('.cadreStats').insertAdjacentHTML('beforeend', '<p id=\"second_event\">Autre événement</p>')")
                page.evaluate('sidebarGameRunning=false; renderMonitorStatus(); syncGameClosedNotice(true); renderMonitorStatus(); syncGameClosedNotice(true)')
                assert page.locator('.monitor-game-closed').count() == 3
                assert page.evaluate("document.querySelector('#second_event').nextElementSibling.id") == 'monitor_game_closed'
                assert page.locator('.monitor-game-closed').nth(1).get_attribute('class').find('monitor-game-resumed') != -1
                # Unknown state and previous-session summary cannot invent activity.
                page.evaluate('''() => {
                    resetGameSessionNotice(false); sidebarGameRunning=null;
                    rememberGameSessionActivity({monitor_running:true,game_running:null,datas:{text:''},session_summary:{combats:0,last:'ancien combat'}});
                    renderMonitorStatus(); syncGameClosedNotice(true);
                }''')
                assert notice.count() == 0
                page.evaluate('''() => {
                    sidebarGameRunning=false;
                    rememberGameSessionActivity({monitor_running:true,game_running:false,datas:{text:''},session_summary:{combats:1}});
                    renderMonitorStatus(); syncGameClosedNotice(true);
                }''')
                assert notice.count() == 1
                history_count = page.locator('.monitor-game-closed').count()
                page.evaluate('sidebarTracking=false; renderMonitorStatus(); syncGameClosedNotice(true)')
                assert notice.count() == 0
                assert page.locator('.monitor-game-closed').count() == history_count
                assert page.locator('.monitor-game-closed a:visible').count() == 0
                page.evaluate("currentLanguage='eng'; translateGameStatusNotices()")
                assert page.locator('.monitor-game-closed').first.locator('.monitor-game-closed-hint').inner_text() == packs['eng']['modern']['monitor_game_closed_hint']
                page.close()
            print('Game waiting UI: transitions, focus, localisation and Steam link verified.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
