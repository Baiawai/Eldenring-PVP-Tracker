"""Keep encounter rows visible while paginated snapshots refresh; synthetic data only."""
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (ROOT / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
players = [{'name': f'Player {i:03}', 'total': 1, 'victories': 1, 'defeats': 0,
            'draws': 0, 'sightings': 0, 'roles': ['opponent'], 'relations': ['opponent'],
            'last_seen': '2026-01-01', 'history': []} for i in range(90)]
state = {'expire': False, 'fail_offset': None, 'version': 0}
calls = []

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width': 1200, 'height': 800})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def serve(route):
        url = urlparse(route.request.url)
        query = parse_qs(url.query)
        if url.path == '/':
            route.fulfill(content_type='text/html', body=html)
        elif url.path == '/players/categories':
            route.fulfill(json={'categories': [], 'counts': {}, 'multi_category': True})
        elif url.path == '/players':
            offset = int(query.get('offset', ['0'])[0])
            calls.append(offset)
            if state['expire'] and query.get('snapshot'):
                state['expire'] = False
                state['version'] += 1
                route.fulfill(status=409, json={'error': 'snapshot_expired'})
                return
            if state['fail_offset'] == offset:
                state['fail_offset'] = None
                route.fulfill(status=503, body='unavailable')
                return
            selected = [player for player in players if query.get('q', [''])[0] in player['name']]
            batch = selected[offset:offset + 30]
            wins = sum(p['victories'] for p in selected)
            route.fulfill(json={'players': batch, 'snapshot': str(state['version']),
                                'summary': dict(count=len(selected), victories=wins, defeats=0, draws=0,
                                                activity_modes={'Arena': wins}), 'countries': [],
                                'next_offset': offset + len(batch), 'has_more': offset + len(batch) < len(selected),
                                'count': len(players), 'filtered_count': len(selected), 'victories': len(players),
                                'defeats': 0, 'unnamed_captures': 0, 'has_steam': False,
                                'has_summoning': False, 'exact_match': False})
        else:
            route.abort()

    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
    page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
    for filename in ('style.css', 'selects.css', 'players.css', 'app-typography.css'):
        page.add_style_tag(path=str(ROOT / 'static' / filename))
    page.add_script_tag(path=str(ROOT / 'static/jquery.js'))
    page.evaluate("document.documentElement.lang = 'fr'; window.uiSetStatus = () => {}")
    page.add_script_tag(path=str(ROOT / 'static/country.js'))
    page.add_script_tag(path=str(ROOT / 'static/players.js'))
    page.locator('#menu_button_players').evaluate('(node) => node.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 30")
    page.evaluate("window.firstCard = document.querySelector('#players_list .player-card')")

    def hold_refresh():
        page.evaluate('''() => {
            const original = window.fetch.bind(window);
            let hold = true;
            window.refreshHeld = false;
            window.fetch = (url, options) => {
                if (hold && url.startsWith('/players?') && !new URL(url, location.href).searchParams.has('snapshot')) {
                    hold = false;
                    window.refreshHeld = true;
                    return new Promise(resolve => { window.releaseRefresh = () => resolve(original(url, options)); });
                }
                return original(url, options);
            };
        }''')

    # An expired snapshot discovered at the bottom must not empty the list.
    state['expire'] = True
    hold_refresh()
    page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop = node.scrollHeight')
    page.wait_for_function('window.refreshHeld')
    assert page.locator('#players_list .player-card').count() == 30, 'Snapshot recovery cleared visible rows'
    assert page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop') > 0
    page.evaluate('window.releaseRefresh()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 60")
    assert page.evaluate("window.firstCard === document.querySelector('#players_list .player-card')")
    page.locator('#players_list .player-card').nth(40).evaluate('(node) => node.open = true')
    page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop = 1400')
    position = page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop')

    # Background encounter updates use the same recovery path. A failed later
    # page leaves the complete visible view intact, and the next update retries.
    hold_refresh()
    state['fail_offset'] = 30
    players[-1] = {**players[-1], 'total': 4, 'victories': 4}
    page.evaluate("$(document).trigger('ajaxSuccess', [{}, {url: '/capture'}])")
    page.wait_for_function('window.refreshHeld')
    assert page.locator('#players_list .player-card').count() == 60
    page.evaluate('window.releaseRefresh()')
    page.wait_for_timeout(500)
    assert state['fail_offset'] is None
    assert page.locator('#players_victories').inner_text() == '90'
    assert page.locator('.players-mode-bars strong').inner_text() == '90'
    assert page.locator('#players_list .player-card').count() == 60
    assert page.evaluate("window.firstCard === document.querySelector('#players_list .player-card')")
    assert abs(page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop') - position) <= 2
    page.evaluate("$(document).trigger('ajaxSuccess', [{}, {url: '/capture'}])")
    before = len(calls)
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 60")
    page.wait_for_timeout(700)
    assert len(calls) >= before + 2
    assert page.locator('#players_victories').inner_text() == '93'
    assert page.locator('.players-mode-bars strong').inner_text() == '93'
    assert page.locator('#players_list .player-card[open] .player-name').inner_text() == 'Player 040'
    assert page.evaluate("window.firstCard === document.querySelector('#players_list .player-card')")
    assert abs(page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop') - position) <= 2
    # Inserting a newer encounter keeps the visible player at the same height;
    # unchanged controls keep their identity and keyboard focus.
    anchor = page.locator('#players_list .player-card').nth(40)
    anchor.evaluate('(node) => node.scrollIntoView({block: "start"})')
    anchor.locator('summary').first.evaluate('(node) => node.focus({preventScroll: true})')
    page.evaluate("window.focusedSummary = document.activeElement")
    before_top = anchor.evaluate('(node) => node.getBoundingClientRect().top')
    players.insert(0, {**players[0], 'name': 'New encounter'})
    players[5] = {**players[5], 'total': 2, 'victories': 2}
    page.evaluate("$(document).trigger('ajaxSuccess', [{}, {url: '/capture'}])")
    page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'New encounter'")
    assert page.locator('#players_count').inner_text() == '91'
    assert page.locator('.players-mode-bars strong').inner_text() == '95'
    assert page.evaluate("window.firstCard === document.querySelectorAll('#players_list .player-card')[1]")
    assert page.evaluate('document.activeElement === window.focusedSummary')
    assert '2 combats' in page.locator('#players_list .player-card').nth(5).locator('.player-meta').inner_text()
    after_top = page.locator('#players_list .player-card[open]').evaluate('(node) => node.getBoundingClientRect().top')
    assert abs(after_top - before_top) <= 2, (before_top, after_top)
    # An ongoing server invalidation stops after bounded retries instead of
    # clearing the rows or spinning forever while the user is reading.
    page.evaluate('''() => {
        const original = window.fetch.bind(window);
        window.conflicts = 0;
        window.fetch = (url, options) => {
            if (url.startsWith('/players?') && new URL(url, location.href).searchParams.has('snapshot')) {
                window.conflicts++;
                return Promise.resolve(new Response('{}', {status: 409}));
            }
            return original(url, options);
        };
    }''')
    page.evaluate("$(document).trigger('ajaxSuccess', [{}, {url: '/capture'}])")
    page.wait_for_function("document.querySelector('#players_notice').textContent.includes('Impossible')")
    conflicts = page.evaluate('window.conflicts')
    page.wait_for_timeout(350)
    assert page.evaluate('window.conflicts') == conflicts == 2
    assert page.locator('#players_list .player-card').count() >= 60
    assert not errors, errors
    browser.close()

print('Player refresh: expired snapshots, visible rows, open cards, scroll and failed recovery OK.')
