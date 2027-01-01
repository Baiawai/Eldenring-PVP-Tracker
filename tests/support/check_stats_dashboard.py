"""Check the statistics dashboard with fake responses and no tracker data."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
HTML = '''<!doctype html><html lang="fr"><body>
<section id="stats_panel">
<select id="stats_mode_choice"><option value="auto">auto</option><option value="Arena">arena</option><option value="Invasion">invasion</option><option value="Defense">defense</option></select>
<nav class="stats-mode-tabs" hidden><button data-stats-mode="Arena">Arena</button><button data-stats-mode="Defense">Defense</button></nav>
<p class="stats-kicker">Totaux cumulés</p>
<p class="stats-chart-note stats-overview-basis" data-i18n="stats_overview_capture_basis">Résultats des captures conservées pour la période.</p>
<div class="stats-overview"><div class="stat-card"><span>Victoires</span><strong class="victory_count">0</strong></div><div class="stat-card stat-card--losses"><span>Défaites</span><strong class="defeat_count">0</strong></div><div class="stat-card"><span>Combats</span><strong class="combats_count">0</strong></div><div class="stat-card"><span>Taux</span><strong class="ratio_count">0</strong></div></div>
<div class="stats-details"><h2>Détails</h2><div class="stat-detail-row arena-draw-row"><span data-i18n="draw">Égalité</span><strong class="egality_count">42</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_score">Score</span><strong class="score_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_current_win_streak">Série actuelle de victoires</span><strong class="serie_victory_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_current_loss_streak">Série actuelle de défaites</span><strong class="serie_defeat_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="no_result">Sans résultat</span><strong class="noResult_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_abandons">Combats non classés</span><strong class="abandons_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_opponent_left">Adversaires partis</span><strong class="fight_exit_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_connection_errors">Erreurs de connexion</span><strong class="connexionError_count">0</strong></div>
<div class="stat-detail-row"><span data-i18n="stats_game_closed">Jeu fermé en combat</span><strong class="gameExit_count">0</strong></div></div>
<div class="stats-graph"><div class="btn-chart"><button mode="7j" class="active">7j</button><button mode="30j">30j</button></div></div>
<p id="stats_dashboard_status" hidden></p>
<span id="stats_dashboard_sample"></span><canvas id="stats_dashboard_outcomes_chart"></canvas><canvas id="stats_dashboard_timeline_chart"></canvas>
<div id="stats_dashboard_outcomes_text"></div><div id="stats_dashboard_timeline_text"></div>
<section><h2 id="stats_dashboard_duration_title"></h2><div class="stat-detail-row"><span>Durée moyenne</span><strong id="stats_dashboard_duration_mean"></strong></div><div class="stat-detail-row"><span>Durée médiane</span><strong id="stats_dashboard_duration_median"></strong></div><div class="stat-detail-row"><span>Durées disponibles</span><strong id="stats_dashboard_duration_count"></strong></div></section>
<section aria-labelledby="stats_dashboard_activity_title"><h2 id="stats_dashboard_activity_title">Activité du personnage</h2><span id="stats_dashboard_tracker_time"></span><span id="stats_dashboard_game_time"></span></section>
<div id="stats_dashboard_dominance" hidden><span id="stats_dashboard_dominated"></span><span id="stats_dashboard_dominant"></span></div>
<div id="stats_dashboard_rivals_section" hidden><ul id="stats_dashboard_rivals"></ul></div>
<section class="stats-dashboard-recent"><h2>Derniers combats</h2><table><tbody id="stats_dashboard_recent"></tbody></table><p id="stats_dashboard_recent_empty" hidden></p></section>
</section></body></html>'''


def check(page):
    page.set_content(HTML)
    page.evaluate('''() => {
      window.uiT = (key, fallback) => fallback;
      window.selected_stats_mode = 'Arena';
      window.trackerSelectedCharacter = {id:'first',name:'First',level:12};
      window.trackerDataScope = {get:() => 'current'};
      window.requests = [];
      window.fetch = url => new Promise(resolve => window.requests.push({url,resolve}));
      window.reply = (index, data, ok=true) => window.requests[index].resolve({ok,json:()=>Promise.resolve(data)});
      window.Chart = function(canvas, options) { this.destroy = () => {}; };
      document.getElementById('stats_mode_choice').addEventListener('change', function() { window.selected_stats_mode = this.value === 'auto' ? 'Arena' : this.value; });
    }''')
    page.add_script_tag(content=(ROOT / 'static/stats-dashboard.js').read_text(encoding='utf-8'))
    page.wait_for_function('requests.length === 1')
    assert page.locator('.stats-dashboard-recent').count() == 0
    assert page.locator('.stats-mode-tabs').is_visible()
    assert page.locator('.arena-draw-overview').is_visible()
    assert page.locator('.stats-kicker').count() == 0
    assert page.locator('.stats-overview-basis').count() == 0
    assert page.locator('.stats-overview .victory_count').text_content() == '—'
    assert 'period=7d' in page.evaluate('requests[0].url')
    page.evaluate('''() => {
      window.trackerSelectedCharacter = {id:'second',name:'Second',level:40};
      dispatchEvent(new CustomEvent('tracker-character-selection', {detail:window.trackerSelectedCharacter}));
    }''')
    page.wait_for_function('requests.length === 2')
    data = {'character_id': 'second', 'mode': 'Arena', 'period': '7d', 'sample_count': 2,
            'timeline': [{'date': '2026-01-01', 'victory': 1, 'defeat': 0, 'draw': 0, 'unknown': 1}],
            'outcomes': {'victory': 1, 'defeat': 0, 'draw': 0, 'unknown': 1},
            'duration': {'count': 2, 'mean_seconds': 60, 'median_seconds': 60, 'min_seconds': 34, 'max_seconds': 86},
            'dominance': {'dominated': 1, 'dominant': 1},
            'dominance_players': {'dominated': [{'steam_id':'76561198000000001','name':'<Joueur dominé>','wins':2,'losses':1,'draws':0}],
                                  'dominant': [{'steam_id':'76561198000000002','name':'Joueur dominant','wins':1,'losses':3,'draws':1}]},
            'rivals': [{'steam_id': '76561198000000001', 'name': '<joueur>', 'wins': 1, 'losses': 1, 'draws': 0}]}
    page.evaluate('(data) => reply(1, data)', data)
    page.wait_for_function("document.getElementById('stats_dashboard_sample').textContent === '2'")
    assert page.locator('.stats-overview .victory_count').text_content() == '1'
    assert page.locator('.stats-overview .combats_count').text_content() == '2'
    assert page.locator('.stats-overview .ratio_count').text_content() == '100'
    assert page.locator('.stats-details .egality_count').count() == 0
    assert page.locator('.stats-details .stats-detail-scope').text_content().startswith('Données cumulées')
    assert page.locator('.stats-details .stats-detail-info').count() == 8
    assert page.locator('.stats-details .stats-detail-label').evaluate_all(
        "groups => groups.every(group => group.firstElementChild.classList.contains('stats-detail-info') && group.lastElementChild.matches('[data-i18n]'))"
    )
    assert page.locator('.stats-details [role="tooltip"]').count() == 8
    assert '3 × victoires' in page.locator('#stats_detail_tooltip_score_count').text_content()
    assert page.locator('.stats-details button[aria-describedby="stats_detail_tooltip_score_count"]').get_attribute('aria-labelledby') == 'stats_detail_label_score_count'
    assert page.locator('#stats_dashboard_dominated').text_content() == '1'
    assert page.locator('#stats_dashboard_dominated_players .stats-dominance-player-name').text_content() == '<Joueur dominé>'
    assert page.locator('#stats_dashboard_dominant_players .stats-dominance-player-name').text_content() == 'Joueur dominant'
    assert page.locator('#stats_dashboard_dominated_players th').all_text_contents() == ['Joueur Steam', 'Victoires', 'Défaites', 'Égalités']
    assert page.locator('#stats_dashboard_dominated_players tbody tr').count() == 1
    assert page.locator('#stats_dashboard_dominated_players tbody tr td').all_text_contents()[1:] == ['2', '1', '0']
    page.evaluate('''() => { window.navigationCalls = []; window.openDominancePlayer = (name, id) => navigationCalls.push([name, id]); }''')
    player = page.locator('#stats_dashboard_dominated_players .stats-dominance-player-name')
    player.click()
    player.focus(); page.keyboard.press('Enter')
    assert page.evaluate('navigationCalls') == [['<Joueur dominé>', '76561198000000001'], ['<Joueur dominé>', '76561198000000001']]
    assert page.locator('[aria-labelledby="stats_dashboard_activity_title"]').count() == 0
    assert page.locator('#stats_dashboard_rivals_section').count() == 0
    assert page.locator('.stats-dominance-rivals').count() == 0
    assert 'Résultat indéterminé' in page.locator('#stats_dashboard_outcomes_text').text_content()
    assert page.locator('.stats-overview .stat-card--unknown strong').inner_text() == '1'
    assert page.locator('#stats_dashboard_duration_mode').text_content() == 'Durée de votre duel'
    assert page.locator('#stats_dashboard_duration_min').text_content() == '34 s'
    assert page.locator('#stats_dashboard_duration_max').text_content() == '1 min 26 s'
    old = dict(data, character_id='first', sample_count=999)
    page.evaluate('(data) => reply(0, data)', old)
    assert page.locator('#stats_dashboard_sample').text_content() == '2'
    page.locator('[data-stats-mode="Defense"]').click()
    assert page.locator('.stats-overview .victory_count').text_content() == '—'
    assert page.locator('#stats_dashboard_duration_min').text_content() == '—'
    assert page.locator('#stats_dashboard_duration_max').text_content() == '—'
    page.wait_for_function('requests.length === 3')
    assert 'mode=Defense' in page.evaluate('requests[2].url')
    defense = dict(data, mode='Defense', sample_count=0, timeline=[], recent=[],
                   outcomes={'victory': 0, 'defeat': 0, 'draw': 0, 'unknown': 0},
                   duration={'count': 0, 'mean_seconds': None, 'median_seconds': None}, dominance=None, rivals=[])
    page.evaluate('(data) => reply(2, data)', defense)
    page.wait_for_function("document.getElementById('stats_dashboard_sample').textContent === '0'")
    assert page.locator('.stats-overview .victory_count').text_content() == '0'
    assert page.locator('.stats-overview .ratio_count').text_content() == '—'
    assert page.locator('#stats_dashboard_dominance').is_hidden()
    assert page.locator('.arena-draw-overview').is_hidden()
    assert page.locator('.stat-card--unknown').is_hidden()
    assert page.locator('#stats_dashboard_rivals_section').count() == 0
    assert 'Aucune capture' in page.locator('#stats_dashboard_timeline_text').text_content()
    assert page.locator('#stats_dashboard_duration_mode').text_content() == 'Durée de présence de l’envahisseur'
    assert page.locator('#stats_dashboard_duration_min').text_content() == 'Indisponible'
    assert page.locator('#stats_dashboard_duration_max').text_content() == 'Indisponible'
    page.locator('[data-stats-mode="Arena"]').click()
    page.wait_for_function('requests.length === 4')
    page.evaluate('() => reply(3, {}, false)')
    page.wait_for_function("!document.getElementById('stats_dashboard_status').hidden")
    assert page.locator('.stats-overview .combats_count').text_content() == '—'
    assert page.locator('#stats_dashboard_status').text_content() == 'Statistiques indisponibles.'
    # A selection change detected elsewhere must clear stale values immediately.
    page.evaluate('''() => {
      document.getElementById('stats_dashboard_sample').textContent = '999';
      dispatchEvent(new CustomEvent('tracker-stats-identity-invalid'));
    }''')
    assert page.locator('#stats_dashboard_sample').text_content() == '—'
    assert page.locator('#stats_dashboard_dominated_players tbody tr').count() == 0


def check_period_filters(page):
    page.set_content(HTML)
    page.evaluate('''() => {
      window.uiT = (key, fallback) => fallback;
      window.selected_stats_mode = 'Arena';
      window.trackerSelectedCharacter = {id:'first',name:'First',level:12};
      window.trackerDataScope = {get:() => 'current'};
      window.requests = [];
      window.fetch = url => new Promise(resolve => window.requests.push({url,resolve}));
      window.reply = (index, data) => window.requests[index].resolve({ok:true,json:()=>Promise.resolve(data)});
      window.Chart = function() { this.destroy = () => {}; };
      document.addEventListener('click', event => {
        const button = event.target.closest('.btn-chart button[mode]');
        if (!button) return;
        document.querySelectorAll('.btn-chart button[mode]').forEach(node => node.classList.toggle('active', node.getAttribute('mode') === button.getAttribute('mode')));
      });
    }''')
    page.add_script_tag(content=(ROOT / 'static/stats-dashboard.js').read_text(encoding='utf-8'))
    page.wait_for_function('requests.length === 1')
    base = {'character_id': 'first', 'mode': 'Arena', 'period': '7d', 'sample_count': 2,
            'timeline': [], 'outcomes': {'victory': 1, 'defeat': 1, 'draw': 0, 'unknown': 0},
            'duration': {'count': 0, 'mean_seconds': None, 'median_seconds': None},
            'dominance': {'dominated': 1, 'dominant': 0}, 'rivals': []}
    page.evaluate('(data) => reply(0, data)', base)
    page.wait_for_function("document.getElementById('stats_dashboard_sample').textContent === '2'")
    # Older backends do not provide the lists; do not present an empty list as fact.
    assert page.locator('#stats_dashboard_dominated_empty').text_content() == 'Indisponible'
    assert page.locator('.stats-dashboard-recent').count() == 0
    page.locator('[data-stats-period="30j"]').click()
    assert page.locator('.stats-overview .combats_count').text_content() == '—'
    page.wait_for_function('requests.length === 2')
    assert 'period=30d' in page.evaluate('requests[1].url')
    assert page.locator('[data-stats-period="30j"]').get_attribute('aria-pressed') == 'true'
    later = dict(base, period='30d', sample_count=4,
                 outcomes={'victory': 2, 'defeat': 1, 'draw': 1, 'unknown': 0},
                 duration={'count': 2, 'mean_seconds': 30, 'median_seconds': 30,
                           'min_seconds': 10, 'max_seconds': 50})
    page.evaluate('(data) => reply(1, data)', later)
    page.wait_for_function("document.querySelector('.stats-overview .combats_count').textContent === '4'")
    assert page.locator('.stats-overview .ratio_count').text_content() == '50'
    assert page.locator('#stats_dashboard_duration_min').text_content() == '10 s'
    assert page.locator('#stats_dashboard_duration_max').text_content() == '50 s'
    page.evaluate("dispatchEvent(new CustomEvent('tracker-stats-updated'))")
    page.wait_for_function('requests.length === 3')
    # A period change invalidates the in-flight refresh, even when it resolves late.
    page.locator('[data-stats-period="7j"]').click()
    assert page.locator('.stats-overview .combats_count').text_content() == '—'
    assert page.locator('#stats_dashboard_duration_min').text_content() == '—'
    assert page.locator('#stats_dashboard_duration_max').text_content() == '—'
    page.wait_for_function('requests.length === 4')
    page.evaluate('(data) => reply(2, data)', dict(later, sample_count=999))
    assert page.locator('.stats-overview .combats_count').text_content() == '—'
    page.evaluate('(data) => reply(3, data)', base)
    page.wait_for_function("document.querySelector('.stats-overview .combats_count').textContent === '2'")


def check_dominance_avatar_loading(page):
    pending = []
    page.route('http://tracker.test/players/steam-avatar/**', lambda route: pending.append(route))
    page.route('http://tracker.test/static/steam-default-avatar.jpg', lambda route: route.fulfill(path=str(ROOT / 'static/steam-default-avatar.jpg'), content_type='image/jpeg'))
    page.set_content(HTML.replace('<body>', '<head><base href="http://tracker.test/"></head><body>', 1))
    page.evaluate('''() => {
      window.uiT = (key, fallback) => fallback;
      window.selected_stats_mode = 'Arena';
      window.trackerSelectedCharacter = {id:'first',name:'First',level:12};
      window.requests = [];
      window.fetch = url => new Promise(resolve => window.requests.push({url,resolve}));
      window.reply = (index, data) => window.requests[index].resolve({ok:true,json:()=>Promise.resolve(data)});
      window.Chart = function() { this.destroy = () => {}; };
      window.observedAvatars = [];
      window.IntersectionObserver = class {
        constructor(callback) { window.notifyAvatars = callback; }
        observe(image) { window.observedAvatars.push(image); }
        unobserve() {}
      };
    }''')
    page.add_script_tag(content=(ROOT / 'static/stats-dashboard.js').read_text(encoding='utf-8'))
    page.wait_for_function('requests.length === 1')
    players = [{'steam_id': f'7656119800000000{i}', 'name': f'Joueur {i}', 'wins': 1, 'losses': 0, 'draws': 0}
               for i in range(1, 5)]
    data = {'character_id':'first', 'mode':'Arena', 'period':'7d', 'sample_count':0,
            'timeline':[], 'outcomes':{'victory':0,'defeat':0,'draw':0,'unknown':0},
            'duration':{'count':0,'mean_seconds':None,'median_seconds':None}, 'recent':[],
            'dominance':{'dominated':4,'dominant':0}, 'dominance_players':{'dominated':players,'dominant':[]}, 'rivals':[]}
    page.evaluate('(data) => reply(0, data)', data)
    page.wait_for_function('observedAvatars.length === 4')
    assert len(pending) == 0  # No avatar request until the rows become visible.
    page.evaluate('notifyAvatars(observedAvatars.map(target => ({target, isIntersecting:true})))')
    page.wait_for_timeout(250)
    assert len(pending) == 3  # At most three local cache reads at once.
    assert all('scope=current&character_id=first' in route.request.url for route in pending)
    pending[0].fulfill(status=404, body='')
    page.wait_for_timeout(250)
    assert len(pending) == 4
    for route in pending[1:]:
        route.fulfill(status=404, body='')
    page.wait_for_function("Array.from(document.querySelectorAll('#stats_dashboard_dominated_players img')).every(img => img.getAttribute('src') === '/static/steam-default-avatar.jpg' && img.complete && img.naturalWidth > 0)")
    page.unroute('http://tracker.test/players/steam-avatar/**')
    page.unroute('http://tracker.test/static/steam-default-avatar.jpg')


def check_pending_mode_tabs(page):
    page.set_content(HTML)
    page.evaluate('''() => {
      document.getElementById('stats_panel').hidden = true;
      window.uiT = (key, fallback) => fallback;
      window.trackerSelectedCharacter = {id:'first'};
      window.selected_stats_mode = 'Arena';
      window.statsModePending = true;
      window.statsModeUnavailable = false;
    }''')
    page.add_script_tag(content=(ROOT / 'static/stats-dashboard.js').read_text(encoding='utf-8'))
    assert page.locator('[data-stats-mode][aria-pressed="true"]').count() == 0
    page.evaluate('''() => {
      window.statsModePending = false;
      const choice = document.getElementById('stats_mode_choice');
      choice.value = 'Defense'; choice.dispatchEvent(new Event('change', {bubbles:true}));
    }''')
    assert page.locator('[data-stats-mode="Defense"]').get_attribute('aria-pressed') == 'true'
    page.evaluate("window.statsModeUnavailable = true; dispatchEvent(new Event('tracker-stats-identity-invalid'))")
    assert page.locator('[data-stats-mode][aria-pressed="true"]').count() == 0


def check_layout(page):
    """Exercise the shipped markup and both chart views without a running tracker."""
    template = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
    panel = template[template.index('<section id="stats_panel"'):template.index('<section class="history-panel"')]
    page.set_content(f'<!doctype html><html lang="fr"><body>{panel}</body></html>')
    for name in ('style.css', 'statistique.css', 'players.css', 'stats-page.css', 'app-typography.css'):
        page.add_style_tag(path=ROOT / 'static' / name)
    page.add_script_tag(path=ROOT / 'static/chart.min.js')
    page.evaluate('''() => {
        window.trackerSelectedCharacter = {id:'first'};
        window.selected_stats_mode = 'Arena';
        window.fetch = async () => ({ok:true, json:async () => ({
            mode:'Arena', period:'30d', character_id:'first', sample_count:4,
            outcomes:{victory:2,defeat:1,draw:1,unknown:0}, duration:{count:0},
            timeline:[{date:'2026-02-01',victory:2,defeat:1,draw:1,unknown:0}]
        })});
    }''')
    page.add_script_tag(path=ROOT / 'static/stats-dashboard.js')
    page.locator('#stats_panel').evaluate('el => el.hidden = false')
    page.wait_for_function("document.querySelector('.ratio_count').textContent === '50'")
    assert page.locator('.stats-overview #stats_dashboard_outcomes_chart').is_visible()
    assert page.locator('.stats-overview .stat-card--total .combats_count').inner_text() == '4'
    assert page.locator('.stats-overview .stat-card--unknown').is_hidden()
    for width in (360, 470, 890, 1280):
        page.set_viewport_size({'width':width, 'height':850})
        for selector in ('#stats_panel', '.stats-overview', '.stats-period-buttons'):
            assert page.locator(selector).evaluate('el => el.scrollWidth <= el.clientWidth + 1'), (width, selector)
        assert page.locator('.stats-overview').evaluate('''el => {
            const box = el.getBoundingClientRect();
            return [...el.querySelectorAll('.stat-card:not([hidden]) strong')].every(value => {
                const r = value.getBoundingClientRect();
                return r.width && r.left >= box.left && r.right <= box.right;
            });
        }'''), width
    daily = page.locator('button[aria-controls="stats_daily"]')
    daily.focus()
    page.keyboard.press('Enter')
    assert daily.get_attribute('aria-pressed') == 'true'
    assert page.locator('.stats-graph').is_hidden()
    page.wait_for_function("document.getElementById('stats_dashboard_timeline_chart').clientWidth > 0")
    page.locator('#stats_dashboard_timeline_text summary').click()
    assert page.locator('#stats_dashboard_timeline_text tbody td').all_text_contents()[1:] == ['2', '1', '1']
    page.locator('button[aria-controls="stats_trends"]').click()
    assert page.locator('.stats-graph').is_visible() and page.locator('.stats-dashboard-timeline').is_hidden()
    assert page.locator('.stats-detail-scope').is_visible()


if __name__ == '__main__':
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(CHROME) if CHROME.exists() else None)
        try:
            page = browser.new_page()
            check(page)
            check_period_filters(page)
            check_dominance_avatar_loading(page)
            check_pending_mode_tabs(page)
            check_layout(browser.new_page())
        finally:
            browser.close()
    print('Dashboard statistiques : filtres, sélection, graphiques et états vérifiés avec des données fictives.')
