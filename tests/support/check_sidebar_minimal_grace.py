"""Exercise the sidebar using a local synthetic DOM, without tracker data."""
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def contents(path):
    return (ROOT / path).read_text(encoding='utf-8')


HTML = '''<!doctype html><html lang="fr"><head></head>
<body class="profile-sidebar-open"><div class="app-content"></div>
<button id="sidebar_toggle">toggle</button><button id="menu_button_info">stats</button>
<div id="stats_panel" hidden></div><div id="menu_button_settings"></div>
<div class="contente_settings hide" setting="6"><div id="diagnostics_content" hidden><strong id="diag_ping">—</strong></div></div>
<p id="steam_peer_status">Connexion à Steam…</p>
<aside id="profile_sidebar" class="profile-sidebar"><div class="cadreInfo">
<div class="profile-card"><div class="profile-card-header"><img class="user_img_carde" width="200" height="100" alt="" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='200' height='100'%3E%3Crect width='200' height='100' fill='%23bca46a'/%3E%3C/svg%3E">
<h5><span class="sidebar-profile-name">Joueur fictif</span><span class="sidebar-profile-level"><span class="sidebar-profile-level-label">Niveau : </span><span class="sidebar-profile-level-value">150</span></span></h5></div>
<p id="sidebar_legend" class="sidebar-legend">Une légende fictive</p>
<div class="scoreboard sidebar-scoreboard" hidden><ul>
<li><span>Victoires</span><span class="victory_count">2</span></li><li><span>Défaites</span><span class="defeat_count">1</span></li><li><span>Égalités</span><span class="egality_count">1</span></li></ul></div>
<section class="sidebar-last" aria-labelledby="sidebar_last_title" hidden><h2 id="sidebar_last_title">Dernier combat</h2><p id="sidebar_last_combat">Aucun combat enregistré.</p></section>
<div class="sidebar-summary" hidden><div class="sidebar-summary-row"><span>Suivi</span><strong id="sidebar_tracking">Détection désactivée</strong></div><div class="sidebar-summary-row"><span data-i18n="mode" data-i18n-fr="Mode">Mode</span><strong id="sidebar_mode">Arène</strong></div></div></div>
<div class="sidebar-guidance"><div class="carde_info" info="profile" hidden>Profil</div></div>
<button type="button" class="onboarding-card" hidden>Tutoriel</button>
</div></aside></body></html>'''


def check(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    page.set_content(HTML)
    for stylesheet in ('static/style.css', 'static/stats-page.css', 'static/app-typography.css'):
        page.add_style_tag(content=contents(stylesheet))
    before = page.locator('.user_img_carde').bounding_box()
    page.add_style_tag(content=contents('static/sidebar-minimal-grace.css'))
    page.add_script_tag(content=contents('static/ui-packs.js'))
    page.add_script_tag(content=contents('static/stats-calculations.js'))
    page.evaluate('''() => {
      window.currentLocale = 'fra'; window.detected_stats_mode = 'Arena';
      window.uiCurrentLanguage = () => window.currentLocale;
      window.uiT = (key, fallback) => window.ELDEN_UI_PACKS[window.currentLocale]?.modern?.[key] || fallback;
      window.closeCalls = 0; window.statsCalls = 0;
      document.getElementById('sidebar_toggle').addEventListener('click', () => window.closeCalls++);
      document.getElementById('menu_button_info').addEventListener('click', () => {window.statsCalls++; document.getElementById('stats_panel').hidden = false;});
      document.getElementById('profile_sidebar').insertAdjacentHTML('beforeend', '<footer class="sidebar-drawer-footer"><button>Ancien pied</button></footer>');
    }''')
    page.add_script_tag(content=contents('static/sidebar-minimal-grace.js'))
    after = page.locator('.user_img_carde').bounding_box()
    assert (before['width'], before['height']) == (after['width'], after['height']), (width, before, after)
    assert page.locator('.sidebar-profile-level').is_hidden()
    assert page.locator('.profile-card-header .sidebar-rank').count() == 0
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').first.locator('strong').text_content() == '150'
    page.locator('.sidebar-profile-level-value').evaluate("node => node.textContent = '713'")
    page.wait_for_function("document.querySelector('.sidebar-drawer-accordion .sidebar-drawer-info-row:first-child strong').textContent === '713'")
    assert page.locator('.sidebar-drawer-header, .sidebar-drawer-close').count() == 0
    assert page.locator('.cadreInfo').evaluate("node => node.firstElementChild.classList.contains('profile-card')")
    assert page.locator('.sidebar-drawer-accordion').count() == 4
    assert page.locator('.sidebar-scoreboard li').count() == 4
    assert page.locator('#sidebar_mode').count() == 1
    assert page.locator('.sidebar-summary #sidebar_mode').count() == 0
    assert page.locator('.sidebar-scoreboard > .sidebar-drawer-mode #sidebar_mode').count() == 1
    assert page.locator('.sidebar-scoreboard').evaluate("node => node.firstElementChild.classList.contains('sidebar-drawer-mode')")
    assert page.locator('.sidebar-drawer-mode').is_hidden()
    assert page.locator('.sidebar-drawer-rate').is_hidden()
    page.evaluate("document.querySelector('.sidebar-scoreboard').hidden=false")
    assert page.locator('.sidebar-drawer-mode').is_visible()
    # A visible action card replaces all statistics/details but leaves the
    # identity, legend and notice visible; changes can arrive asynchronously.
    page.locator('.carde_info[info="profile"]').evaluate('node => node.hidden = false')
    page.wait_for_function("document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    for selector in ('.sidebar-scoreboard', '.sidebar-drawer-rate', '.sidebar-drawer-accordions'):
        assert page.locator(selector).is_hidden(), selector
    for selector in ('.user_img_carde', '.sidebar-profile-name', '#sidebar_legend', '.carde_info[info="profile"]'):
        assert page.locator(selector).is_visible(), selector
    page.locator('.sidebar-guidance').evaluate('''node => {
        const card = document.createElement('div');
        card.className = 'carde_info'; card.setAttribute('info', 'online-leaderboard');
        card.textContent = 'Classement'; node.appendChild(card);
    }''')
    page.locator('.carde_info[info="profile"]').evaluate('node => node.remove()')
    assert page.locator('.sidebar-scoreboard').is_hidden()
    page.locator('.carde_info[info="online-leaderboard"]').evaluate("node => node.style.display = 'none'")
    page.wait_for_function("!document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    assert page.locator('.sidebar-scoreboard').is_visible()
    assert page.locator('.sidebar-drawer-accordions').is_visible()
    page.locator('.onboarding-card').evaluate('node => node.hidden = false')
    page.wait_for_function("document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    assert page.locator('.sidebar-scoreboard').is_hidden()
    page.locator('.onboarding-card').evaluate('node => node.hidden = true')
    page.wait_for_function("!document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    assert page.locator('.sidebar-scoreboard').is_visible()
    # A notice can arrive while the drawer is closed; opening it must still
    # hide the details even though visibility is inherited from the body.
    page.evaluate("document.body.classList.remove('profile-sidebar-open')")
    page.wait_for_timeout(600)
    page.locator('.onboarding-card').evaluate('node => node.hidden = false')
    # Reopening during the closing transition must allow immediate keyboard focus.
    assert page.locator('.onboarding-card').evaluate('''node => {
        document.body.classList.add('profile-sidebar-open');
        node.focus();
        return document.activeElement === node;
    }''')
    page.wait_for_function("document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    assert page.locator('.sidebar-scoreboard').is_hidden()
    page.locator('.onboarding-card').evaluate('node => node.hidden = true')
    page.wait_for_function("!document.getElementById('profile_sidebar').classList.contains('sidebar-has-notice')")
    assert page.locator('.sidebar-drawer-mode').bounding_box()['y'] < page.locator('.sidebar-scoreboard ul').bounding_box()['y']
    # The four values must stay compact and readable at every sidebar width.
    metrics = page.locator('.sidebar-scoreboard li')
    for metric in metrics.all():
        box = metric.bounding_box()
        assert box and box['height'] <= 78, (width, box)
        assert metric.locator('span').first.evaluate("node => parseFloat(getComputedStyle(node).fontSize)") >= 18
        assert metric.evaluate("node => node.scrollWidth <= node.clientWidth")
    # The decorative edge was removed from the sidebar.
    assert page.locator('.profile-sidebar').evaluate("node => getComputedStyle(node, '::before').content") == 'none'
    assert page.locator('.sidebar-drawer-rate-heading strong').text_content() == '50 %'
    chart = page.locator('.sidebar-drawer-rate-track')
    header = page.locator('.profile-card-header')
    scene = "node => getComputedStyle(node, '::before').backgroundImage"
    assert 'pvp-duel.webp' in header.evaluate(scene)
    assert chart.get_attribute('aria-valuenow') == '50'
    assert chart.evaluate("n => getComputedStyle(n).backgroundImage.startsWith('conic-gradient')")
    assert chart.evaluate("n => [n.style.getPropertyValue('--win-end'), n.style.getPropertyValue('--loss-end')]") == ['50%', '75%']
    assert abs(chart.bounding_box()['width'] - chart.bounding_box()['height']) < 1
    page.evaluate("window.detected_stats_mode='Defense'; document.getElementById('sidebar_mode').textContent='Défense'")
    page.wait_for_function("document.querySelector('.sidebar-drawer-rate-track').getAttribute('aria-valuenow') === '66.67'")
    assert page.locator('.sidebar-drawer-mode #sidebar_mode').text_content() == 'Défense'
    assert 'pvp-rings.png' in header.evaluate(scene)
    assert chart.evaluate("n => n.style.getPropertyValue('--loss-end')") == '100%'
    assert page.locator('.egality_count').is_hidden()
    page.evaluate("window.detected_stats_mode='Invasion'; document.getElementById('sidebar_mode').textContent='Invasions'")
    assert 'pvp-hall.png' in header.evaluate(scene)
    assert page.locator('.egality_count').is_hidden()
    page.evaluate("document.querySelector('.victory_count').textContent='0'")
    assert chart.get_attribute('aria-valuenow') == '0'
    page.evaluate("document.querySelector('.defeat_count').textContent='0'")
    assert chart.get_attribute('aria-valuenow') is None
    assert chart.evaluate("n => getComputedStyle(n).backgroundImage") == 'none'
    assert page.locator('.sidebar-drawer-rate-heading strong').text_content() == '—'
    page.evaluate("window.detected_stats_mode='Arena'; document.getElementById('sidebar_mode').textContent='Arène'")
    assert page.locator('.egality_count').is_visible()
    assert chart.get_attribute('aria-valuenow') == '0'  # One draw, no wins or losses
    assert chart.evaluate("n => n.style.getPropertyValue('--loss-end')") == '0%'
    page.evaluate("document.querySelector('.sidebar-scoreboard .victory_count').textContent='—'")
    page.wait_for_function("!document.querySelector('.sidebar-drawer-rate-track').hasAttribute('aria-valuenow')")
    page.evaluate("document.querySelector('.sidebar-scoreboard .combats_count').textContent='9'; document.querySelector('.sidebar-profile-name').textContent='Autre joueur'; document.querySelector('.sidebar-last').hidden=false")
    assert page.locator('.sidebar-profile-name').text_content() == 'Autre joueur'
    assert 'Autre joueur' not in page.locator('.sidebar-drawer-accordions').text_content()
    assert page.locator('.sidebar-scoreboard .combats_count').text_content() == '9'
    assert page.locator('#sidebar_last_title').count() == 1
    assert page.locator('.sidebar-last').get_attribute('aria-labelledby') == 'sidebar_last_title'
    assert page.locator('.sidebar-drawer-accordions').text_content().count('Indisponible') >= 4
    assert page.locator('.sidebar-drawer-footer').count() == 0
    # A selected character supplies a translated starting class, while a
    # missing/unknown selection must never reuse the previous class.
    page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{starting_class:'samurai',main_weapon_label:'Épée fictive'}}))")
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(1).locator('strong').text_content() == 'Samouraï'
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(2).locator('strong').text_content() == 'Épée fictive'
    page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{starting_class:'samurai',main_weapon_labels:{fra:'Épée',eng:'Sword'}}})); window.currentLocale='tur'; document.dispatchEvent(new Event('ui-language-change'))")
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(2).locator('strong').text_content() == 'Sword'
    page.evaluate("window.currentLocale='fra'; document.dispatchEvent(new Event('ui-language-change'))")
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(2).locator('strong').text_content() == 'Épée'
    page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(1).locator('strong').text_content() == 'Indisponible'
    assert page.locator('.sidebar-drawer-accordion').first.locator('.sidebar-drawer-info-row').nth(2).locator('strong').text_content() == 'Indisponible'
    # Existing navigation remains usable after removing the duplicate controls.
    page.locator('#menu_button_info').dispatch_event('click')
    page.locator('#sidebar_toggle').dispatch_event('click')
    assert page.evaluate('[window.statsCalls, window.closeCalls]') == [1, 1]
    page.evaluate('''() => {
       window.currentLocale = 'eng';
       document.querySelectorAll('[data-i18n]').forEach(node => node.textContent = uiT(node.dataset.i18n, node.dataset.i18nFr));
       document.dispatchEvent(new CustomEvent('ui-language-change'));
    }''')
    assert page.locator('.sidebar-drawer-accordion').first.locator('summary').inner_text() == 'Character profile'
    assert page.locator('.profile-card-header .sidebar-rank').count() == 0
    for language in page.evaluate('Object.keys(window.ELDEN_UI_PACKS)'):
        page.evaluate('''locale => {
          window.currentLocale = locale;
          document.documentElement.lang = ELDEN_UI_PACKS[locale].html_lang;
          document.querySelectorAll('[data-i18n]').forEach(node => node.textContent = uiT(node.dataset.i18n, node.dataset.i18nFr));
          document.dispatchEvent(new CustomEvent('ui-language-change'));
        }''', language)
        expected = page.evaluate('ELDEN_UI_PACKS[window.currentLocale].modern.sidebar_dominance')
        assert page.locator('.sidebar-drawer-accordion').nth(3).locator('summary').inner_text() == expected, language
        assert page.locator('.sidebar-drawer-mode [data-i18n="mode"]').text_content() == page.evaluate('ELDEN_UI_PACKS[window.currentLocale].modern.mode'), language
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def check_fight_count_race(page):
    # Execute the real callback statements with a small jQuery text() stand-in.
    source = contents('static/app.js')
    for selector in ('.combats_count', '.scoreboard .combats_count'):
        exclusion = '.not(\'#stats_panel .combats_count\')' if selector == '.combats_count' else ''
        statements = ('window.trackerSidebarFightCount = combats;\n'
                      f'            $("{selector}"){exclusion}.text(combats);')
        assert statements in source
        for data_first in (True, False):
            page.set_content(HTML)
            page.add_script_tag(content=contents('static/stats-calculations.js'))
            page.evaluate("delete window.trackerSidebarFightCount; window.detected_stats_mode='Arena'; window.uiT=(key, fallback)=>fallback")
            callback = '''value => {
                let combats = value;
                const $ = selector => ({text: value => document.querySelectorAll(selector).forEach(node => node.textContent = value),
                    not: exclusion => ({text: value => document.querySelectorAll(selector).forEach(node => {if (!node.matches(exclusion)) node.textContent = value;})})});
                STATEMENTS
            }'''.replace('STATEMENTS', statements)
            if data_first:
                page.evaluate(callback, 9)
            page.add_script_tag(content=contents('static/sidebar-minimal-grace.js'))
            if not data_first:
                page.evaluate(callback, 9)
            assert page.locator('.sidebar-scoreboard .combats_count').text_content() == '9'
            page.evaluate("document.querySelector('.sidebar-scoreboard').hidden=false")
            assert page.locator('.sidebar-drawer-rate-track').get_attribute('aria-valuenow') == '50'
            page.evaluate("window.detected_stats_mode='Defense'; document.getElementById('sidebar_mode').textContent='Défense'")
            page.wait_for_function("document.querySelector('.sidebar-drawer-rate-track').getAttribute('aria-valuenow') === '66.67'")


def check_dominance(page):
    page.set_content(HTML)
    page.add_style_tag(content=contents('static/sidebar-minimal-grace.css'))
    page.evaluate('''() => {
        window.uiT = (key, fallback) => fallback;
        window.trackerSelectedCharacter = {id:'first'};
        window.pendingDominance = [];
        window.fetch = (url) => new Promise(resolve => window.pendingDominance.push({url, resolve}));
        window.jQuery = () => ({ajaxSuccess: handler => { window.dominanceAjaxHandler = handler; }});
        window.completeDominance = (index, body, ok=true) =>
            window.pendingDominance[index].resolve({ok, json:() => Promise.resolve(body)});
    }''')
    page.add_script_tag(content=contents('static/sidebar-minimal-grace.js'))
    section = page.locator('.sidebar-drawer-accordion').nth(3)
    values = section.locator('.sidebar-drawer-info-row strong')
    bar = section.locator('.sidebar-dominance-bar')
    assert bar.is_hidden()
    section.locator('summary').click()
    assert section.locator('p').count() == 0
    page.wait_for_function('pendingDominance.length === 1')
    assert page.evaluate('pendingDominance[0].url') == '/api/dominance?scope=current'
    page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'second'}}))")
    page.wait_for_function('pendingDominance.length === 2')
    page.evaluate("completeDominance(1, {character_id:'second', dominated:4, dominant:2})")
    page.wait_for_function("document.querySelectorAll('.sidebar-drawer-accordion')[3].querySelector('strong').textContent === '4'")
    page.evaluate("completeDominance(0, {character_id:'first', dominated:9, dominant:9})")
    assert values.all_text_contents() == ['4', '2']
    assert bar.is_visible()
    assert round(bar.evaluate("n => parseFloat(n.style.getPropertyValue('--dominated-share'))"), 2) == 66.67
    page.locator('.victory_count').evaluate("node => node.textContent = '3'")
    page.wait_for_function('pendingDominance.length === 3')
    page.evaluate("completeDominance(2, {character_id:'second', dominated:5, dominant:1})")
    page.wait_for_function("document.querySelectorAll('.sidebar-drawer-accordion')[3].querySelector('strong').textContent === '5'")
    page.evaluate("document.body.classList.remove('profile-sidebar-open')")
    page.evaluate("document.body.classList.add('profile-sidebar-open')")
    page.wait_for_function('pendingDominance.length === 4')
    page.evaluate("completeDominance(3, {character_id:'first', dominated:8, dominant:8})")
    page.wait_for_function("document.querySelectorAll('.sidebar-drawer-accordion')[3].querySelector('strong').textContent === 'Indisponible'")
    assert values.all_text_contents() == ['Indisponible', 'Indisponible']
    assert bar.is_hidden()
    assert not bar.evaluate("n => n.style.getPropertyValue('--dominated-share')")
    page.evaluate("dominanceAjaxHandler(null, {responseJSON:{sightings_revision:3}}, {url:'/interval'})")
    page.evaluate("dominanceAjaxHandler(null, {responseJSON:{sightings_revision:4}}, {url:'/interval'})")
    page.wait_for_function('pendingDominance.length === 5')
    page.evaluate("completeDominance(4, {character_id:'second', dominated:6, dominant:1})")
    page.wait_for_function("document.querySelectorAll('.sidebar-drawer-accordion')[3].querySelector('strong').textContent === '6'")
    assert bar.is_visible()
    page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'third'}}))")
    assert bar.is_hidden()
    page.wait_for_function('pendingDominance.length === 6')
    page.evaluate("completeDominance(5, {character_id:'third', dominated:0, dominant:0})")
    assert values.all_text_contents() == ['0', '0']
    assert bar.is_hidden()


def main():
    packs = json.loads(contents('application/locales/ui_packs.json'))
    keys = ('sidebar_character_class', 'sidebar_main_weapon', 'sidebar_technical_details',
            'sidebar_dominance', 'sidebar_dominated_opponents', 'sidebar_dominant_opponents', 'opponent')
    for language, pack in packs.items():
        assert all(pack['modern'].get(key, '').strip() for key in keys), language
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page()
            for viewport in ((1920, 1080), (1366, 768), (390, 844)):
                check(page, *viewport)
            check_fight_count_race(page)
            check_dominance(page)
            print('Sidebar Minimal Grace: données fictives, modes, actions et 30 langues vérifiés.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
