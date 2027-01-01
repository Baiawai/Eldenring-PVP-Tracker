"""Exercise real interval rendering with synthetic responses, without a server."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def main():
    source = read('static/app.js')
    state = source.split('// The profile drawer is independent from the statistics page.', 1)[1].split('\nfunction renderSidebar()', 1)[0]
    attach = source.split('function attachRunningMonitor() {', 1)[1].split('\nfunction refreshMonitorStatus()', 1)[0]
    interval = source.split('function intervall(){', 1)[1].split('\nvar status_capture', 1)[0]
    html = '''<!doctype html><html><body><div class="cadreStats">
        <p class="elden-on simple monitor-status">Initialisation</p></div>
        <div class="live"><i><span class="live-timer-value"></span></i></div>
        <div class="scoreboard"><span class="victory_count"></span></div>
        <div id="stats_panel" hidden></div>
        <select id="stats_mode_choice"><option value="auto">Auto</option></select><button id="start"></button>
        </body></html>'''
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page()
            page.route('**/*', lambda route: route.abort())
            page.set_content(html)
            page.add_script_tag(content=read('static/jquery.js'))
            page.add_script_tag(content='''
                var text_active=['Start','Arrêt','Stop','Suivi actif','Initialisation','','',
                    'Début du combat','Vous remportez la victoire !','Vous avez perdu',
                    'Victory','Defeat','Égalité','Equality'];
                function appT(key, fallback) { return fallback; }
                function characterResponseMatches() { return true; }
                function renderSidebar() {} function renderSessionSummary() {}
                function statsModeLabel() { return ''; } function updateStatsModeVisibility() {}
                function launchChart() {} function renderInfoStats() {} function refreshInfoStats() {}
                function renderGameDetection() {}
                function loadProfileLegend() {} function startPreviewPolling() {}
                window.captureCalls = [];
                function getCapture(kind, text) { window.captureCalls.push({kind, text}); }
                window.initSettingCalls = 0;
                function initSetting() { window.initSettingCalls++; }
                let trackingPollInFlight=false, previewStatusVersion=0, trackingEventsCursor=0, trackingEventsReplaying=false;
                const TRACKING_POLL_INTERVAL_MS=1000;
                let detected_stats_mode=null, selected_stats_mode='Arena', stats_request_version=0;
                let game_detection_state=false, steam_overlay_state=false;
                let start_ready=true, runApp=null, monitorStatusGeneration=0;
                const trackingFavicon={setDetection(){}, setRunning(){}};
                $.ajax = function(options) {
                    if (options.url !== '/interval') throw new Error('Unexpected request');
                    options.success(window.fixtureResponse);
                    options.complete();
                };
            ''' + state + '\nfunction attachRunningMonitor() {' + attach + '\nfunction intervall(){' + interval + '''
                sidebarTracking=true; sidebarMonitorReady=true;
                resetGameSessionNotice(true);
                window.respond = function(game, text) {
                    window.fixtureResponse={monitor_running:true, monitor_ready:true,
                        game_running:game, gameDetected:false, steamOverlay:false,
                        time_actuel:0, fight:false, mode_detected:false,
                        datas:{text:text}, user:Array(20).fill(0), notif_base64:'example', size_notification:[1,2,3,4],
                        session_summary:{combats:0}, events_cursor:trackingEventsCursor+1};
                    intervall();
                };
            ''')

            # The first response after attaching is a replay, even if it contains
            # only one event. New single events animate; batches do not.
            page.evaluate('''() => {
                const originalInterval=window.setInterval;
                window.setInterval=() => 1;
                attachRunningMonitor();
                window.setInterval=originalInterval;
                respond(true, 'Événement précédent');
            }''')
            assert page.locator('.cadreStats p.animation_simple').count() == 0
            page.evaluate("respond(true, 'Premier événement en direct')")
            assert page.locator('.cadreStats p.animation_simple').count() == 1
            page.evaluate("respond(true, 'Événement groupé un,Événement groupé deux')")
            assert page.locator('.cadreStats p').nth(-2).evaluate("el => !el.classList.contains('animation_simple')")
            assert page.locator('.cadreStats p').last.evaluate("el => !el.classList.contains('animation_simple')")
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                trackingEventsReplaying=true;
                respond(true, 'Ancien un,Ancien deux');
            }''')
            assert page.locator('.cadreStats p.animation_simple').count() == 0
            # An empty first replay still enables animation for later events.
            page.evaluate("trackingEventsReplaying=true; respond(true, ''); respond(true, 'Nouvelle notification')")
            assert page.locator('.cadreStats p').last.evaluate("el => el.classList.contains('animation_simple')")
            # A prior timer must not remove the class from a later notification.
            page.evaluate('''() => {
                window.animationTimers=[];
                window.originalTimeout=window.setTimeout;
                window.setTimeout=(callback, delay, ...args) => delay === 3000
                    ? animationTimers.push(() => callback(...args))
                    : originalTimeout(callback, delay, ...args);
                respond(true, 'Première animation');
                respond(true, 'Deuxième animation');
                animationTimers[0]();
                window.setTimeout=window.originalTimeout;
            }''')
            assert page.locator('.cadreStats p').nth(-2).evaluate("el => !el.classList.contains('animation_simple')")
            assert page.locator('.cadreStats p').last.evaluate("el => el.classList.contains('animation_simple')")
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                resetGameSessionNotice(true); sidebarGameRunning=null;
            }''')

            # An ordinary event proves activity; closing creates a red notice.
            page.evaluate("respond(true, 'Joueur détecté')")
            page.evaluate("respond(false, '')")
            notices = page.locator('.monitor-game-closed')
            assert notices.count() == 1
            assert 'monitor-game-resumed' not in notices.nth(0).get_attribute('class')
            page.evaluate("respond(false, '')")
            assert notices.count() == 1

            # When the notice is last, a return updates it in place.
            page.evaluate("window.firstNotice=document.querySelector('.monitor-game-closed'); respond(true, '')")
            assert notices.count() == 1
            assert page.evaluate("window.firstNotice === document.querySelector('.monitor-game-closed')")
            assert 'monitor-game-resumed' in notices.nth(0).get_attribute('class')
            assert notices.nth(0).locator('a').is_hidden()

            # New game events are rendered below the green notice, with their styles.
            page.evaluate("respond(true, 'Vous remportez la victoire !')")
            assert page.evaluate("document.querySelector('.monitor-game-closed').nextElementSibling.classList.contains('simple_victory')")
            page.evaluate("respond(true, 'Vous avez perdu')")
            assert page.locator('.cadreStats p.simple_defeat').count() == 1

            # The next change follows those events instead of rewriting history.
            page.evaluate("respond(false, '')")
            assert notices.count() == 2
            assert 'monitor-game-resumed' in notices.nth(0).get_attribute('class')
            assert 'monitor-game-resumed' not in notices.nth(1).get_attribute('class')
            assert page.evaluate("document.querySelector('.cadreStats').lastElementChild === document.querySelectorAll('.monitor-game-closed')[1]")
            page.evaluate("respond(false, '')")
            assert notices.count() == 2

            # A return without a later event reuses the latest node.
            page.evaluate("window.secondNotice=document.querySelectorAll('.monitor-game-closed')[1]; respond(true, '')")
            assert notices.count() == 2
            assert page.evaluate("window.secondNotice === document.querySelectorAll('.monitor-game-closed')[1]")
            assert 'monitor-game-resumed' in notices.nth(1).get_attribute('class')

            # Incremental search updates after the boundary update the new entry.
            page.evaluate("respond(true, '<!--search-start-->Recherche en cours')")
            page.evaluate("respond(true, '<!--search-update-->Recherche mise à jour')")
            assert page.locator('.invasion-search-entry').count() == 1
            assert page.locator('.invasion-search-entry').inner_text() == 'Recherche mise à jour'
            assert page.evaluate("document.querySelectorAll('.monitor-game-closed')[1].nextElementSibling.classList.contains('invasion-search-entry')")

            # An intervening event requires a distinct red notice; no duplicate on polls.
            page.evaluate("respond(false, '')")
            assert notices.count() == 3
            page.evaluate("respond(false, '')")
            assert notices.count() == 3

            # If another entry intervenes while waiting, reopening creates a green
            # notice before events delivered in that same polling response.
            page.evaluate("respond(false, 'Événement reçu pendant l’attente')")
            page.evaluate("respond(true, 'Début du combat')")
            assert notices.count() == 4
            assert 'monitor-game-resumed' not in notices.nth(2).get_attribute('class')
            assert 'monitor-game-resumed' in notices.nth(3).get_attribute('class')
            assert page.evaluate("document.querySelectorAll('.monitor-game-closed')[3].nextElementSibling.textContent") == 'Début du combat'
            page.evaluate("respond(true, 'Nouvelle rencontre')")
            assert page.evaluate("document.querySelectorAll('.monitor-game-closed')[3].nextElementSibling.textContent") == 'Début du combat'
            assert page.evaluate("document.querySelectorAll('.monitor-game-closed')[3].nextElementSibling.nextElementSibling.textContent") == 'Nouvelle rencontre'

            # Events delivered together with disappearance precede its red notice.
            page.evaluate("respond(false, 'Dernier événement avant fermeture')")
            assert notices.count() == 5
            assert 'monitor-game-resumed' not in notices.nth(4).get_attribute('class')
            assert page.evaluate("document.querySelectorAll('.monitor-game-closed')[4].previousElementSibling.textContent") == 'Dernier événement avant fermeture'
            assert page.evaluate("document.querySelector('.cadreStats').lastElementChild === document.querySelectorAll('.monitor-game-closed')[4]")

            # A fight start and its named result stay separate both during
            # successive polls and when the same queue is replayed together.
            victory = '<!--Vous remportez la victoire !--><span class="combat-result-text">Vous remportez la victoire contre Joueur !</span><br> Time: 38 s'
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                resetGameSessionNotice(true); sidebarGameRunning=true;
                document.body.insertAdjacentHTML('beforeend', '<div class="notif_notReady"></div>');
            }''')
            page.evaluate("respond(true, 'Début du combat')")
            page.evaluate('(result) => respond(true, result)', victory)
            live = page.locator('.cadreStats p').all_inner_texts()
            assert live[-2:] == ['Début du combat', 'Vous remportez la victoire contre Joueur !\nTemps: 38 s']
            assert page.locator('.cadreStats p.simple_victory').count() == 1
            assert page.evaluate("captureCalls.at(-1).kind") == 'Victory'
            assert page.evaluate("initSettingCalls") == 1
            assert page.locator('.notif_notReady').count() == 0
            # Each result keeps the mode it had when emitted, even if several
            # modes are replayed together and the current mode has since changed.
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                trackingEventsReplaying=true;
                respond(true, '<!--duration-mode:Arena-->Vous remportez la victoire !<br> Time: 26 s,' +
                    '<!--duration-mode:Invasion-->Vous avez perdu<br> Time: 21 s,' +
                    '<!--duration-mode:Defense-->Vous remportez la victoire !<br> Time: —,' +
                    'Vous remportez la victoire !<br> Time: 13 s');
            }''')
            messages = page.locator('.cadreStats p').all_inner_texts()
            assert messages[-4:] == ['Vous remportez la victoire !\nDurée de votre duel : 26 s',
                                    'Vous avez perdu\nDurée de l’invasion : 21 s',
                                    'Vous remportez la victoire !\nDurée de présence de l’envahisseur : —',
                                    'Vous remportez la victoire !\nTemps: 13 s']
            assert page.evaluate("captureCalls.at(-1).text.includes('Temps:')")
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                resetGameSessionNotice(true); sidebarGameRunning=true;
            }''')
            page.evaluate('(result) => respond(true, "Début du combat," + result)', victory)
            assert page.locator('.cadreStats p').all_inner_texts() == live
            assert page.locator('.cadreStats p.simple_victory').count() == 1
            assert page.evaluate("captureCalls.at(-1).kind") == 'Victory'
            for message, css_class, capture_kind in (
                ('Vous avez perdu<br> Time: 21 s', 'simple_defeat', 'Defeat'),
                ('Égalité<br> Time: 30 s', 'simple_egality', 'Egality'),
            ):
                page.evaluate('''() => {
                    document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                    resetGameSessionNotice(true); sidebarGameRunning=true;
                }''')
                page.evaluate("respond(true, 'Début du combat')")
                page.evaluate('(result) => respond(true, result)', message)
                assert page.locator('.cadreStats p').nth(-2).inner_text() == 'Début du combat'
                assert page.locator('.cadreStats p').last.get_attribute('class').find(css_class) >= 0
                assert page.evaluate("captureCalls.at(-1).kind") == capture_kind

            # Localized result words must never be used as storage/filter
            # identifiers. Exercise all packs with the real interval renderer.
            page.add_script_tag(content=read('static/ui-packs.js'))
            for language in page.evaluate('Object.keys(window.ELDEN_UI_PACKS)'):
                for index, expected in ((8, 'Victory'), (9, 'Defeat'), (12, 'Egality')):
                    result = page.evaluate("""([language, index]) => {
                        text_active = window.ELDEN_UI_PACKS[language].counter.slice();
                        document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                        window.captureCalls = [];
                        resetGameSessionNotice(true); sidebarGameRunning = true;
                        respond(true, text_active[index] + '<br> Time: 30 s');
                        return window.captureCalls.map(call => call.kind);
                    }""", [language, index])
                    assert result == [expected], (language, index, result)
            page.evaluate("""() => { text_active=['Start','Arrêt','Stop','Suivi actif','Initialisation','','',
                'Début du combat','Vous remportez la victoire !','Vous avez perdu','Victory','Defeat','Égalité','Equality']; }""")

            # A single unexpected ending uses the orange banner and its own
            # mode's duration, including when replayed after a later mode.
            page.add_style_tag(content=read('static/event-banners.css'))
            page.add_style_tag(content='body { background:#111; color:white } .cadreStats { width:600px }')
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                trackingEventsReplaying=true;
                respond(true, '<!--unexpected-end--><!--duration-mode:Arena-->Le combattant a quitté le combat<br> Fin du combat<br> Time: 37 s,' +
                    '<!--unexpected-end--><!--duration-mode:Invasion-->Une erreur de connexion est survenue<br> Time: 12 s,' +
                    '<!--unexpected-end--><!--duration-mode:Defense-->Fin du combat<br> Time: 18 s');
            }''')
            endings = page.locator('.cadreStats p.simple_unexpected')
            assert endings.count() == 3
            assert endings.nth(0).inner_text() == 'Le combattant a quitté le combat\nFin du combat\nDurée de votre duel : 37 s'
            assert endings.nth(1).inner_text().endswith('Durée de l’invasion : 12 s')
            assert endings.nth(2).inner_text().endswith('Durée de présence de l’envahisseur : 18 s')
            assert endings.nth(0).evaluate("el => getComputedStyle(el).color") == 'rgb(223, 155, 89)'
            endings.nth(0).screenshot(path=str(Path(os.environ['TEMP']) / 'tracker-unexpected-ending.png'))
            # Existing invasion corrections retain their placement and orange
            # styling, with no duplicate entries.
            page.evaluate('''() => {
                document.querySelector('.cadreStats').innerHTML = '<p class="monitor-status">Suivi actif</p>';
                resetGameSessionNotice(true); sidebarGameRunning=true;
                respond(true, '<!--invasion-no-result--><!--unexpected-end-->Retour sans résultat');
                respond(true, '<!--connection-correction--><!--unexpected-end-->Connexion perdue');
            }''')
            assert page.locator('.invasion-no-result-entry').count() == 1
            assert page.locator('.invasion-no-result-entry.simple_unexpected').inner_text() == 'Connexion perdue'
            print('Synthetic interval feed: ordering, transitions, event styles and search update verified.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
