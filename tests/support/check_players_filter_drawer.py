"""Exercise the filter drawer and disappearing legacy category with fake data."""
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright


root = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (root / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
state = {'assigned': True}
queries = []


def serve(route):
    url = urlparse(route.request.url)
    query = parse_qs(url.query)
    if url.path == '/':
        route.fulfill(content_type='text/html', body=html)
    elif url.path == '/players/categories':
        categories = [{'id': 'friend', 'former_default': True, 'builtin': False, 'color': '#69c37b'}] if state['assigned'] else []
        categories.append({'id': 'custom', 'name': 'Équipe', 'builtin': False, 'color': '#c9a96b'})
        route.fulfill(json={'categories': categories, 'counts': {'friend': int(state['assigned']), 'custom': 0}, 'multi_category': True})
    elif url.path == '/players/preferences':
        state['assigned'] = 'friend' in route.request.post_data_json['categories']
        route.fulfill(json={'request': 'success'})
    elif url.path == '/players':
        queries.append(query)
        if query.get('category') == ['friend'] and not state['assigned']:
            route.fulfill(status=400, json={'error': 'invalid_category'})
            return
        player = {'name': 'Joueur fictif', 'total': 1, 'victories': 1, 'defeats': 0, 'draws': 0,
                  'sightings': 0, 'roles': ['opponent'], 'relations': ['opponent'], 'last_seen': '2026-01-01',
                  'history': [], 'capture_refs': [], 'categories': ['friend'] if state['assigned'] else [],
                  'favourite': False}
        route.fulfill(json={'request': 'success', 'players': [player], 'snapshot': 'synthetic', 'next_offset': 1,
                            'has_more': False, 'filtered_count': 1, 'count': 1, 'victories': 1, 'defeats': 0,
                            'unnamed_captures': 0, 'has_summoning': False, 'has_steam': False, 'exact_match': False,
                            'countries': ['FR', 'US']})
    else:
        route.abort()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    try:
        page = browser.new_page(viewport={'width': 1000, 'height': 750})
        page.route('**/*', serve)
        page.goto('http://tracker.test/')
        page.evaluate("document.documentElement.lang = 'fr'")
        page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
        page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
        for filename in ('style.css', 'selects.css', 'players.css', 'history.css', 'stats-page.css', 'app-typography.css'):
            page.add_style_tag(path=str(root / 'static' / filename))
        page.add_script_tag(path=str(root / 'static/jquery.js'))
        page.evaluate('''() => {
            window.trackerDataScope = {get:() => 'current'};
            window.trackerSelectedCharacter = {id:'first'};
            window.uiSetStatus = () => {}; window.appendIpCountry = () => {};
            const originalFetch = window.fetch;
            let holdCategories = true;
            let releaseCategories;
            const gate = new Promise(resolve => { releaseCategories = resolve; });
            window.releaseCategories = releaseCategories;
            window.fetch = async (...args) => {
                const response = await originalFetch(...args);
                if (holdCategories && String(args[0]).includes('/players/categories')) {
                    holdCategories = false;
                    window.categoriesResponseHeld = true;
                    await gate;
                }
                return response;
            };
        }''')
        page.add_script_tag(path=str(root / 'static/ui-i18n.js'))
        page.add_script_tag(path=str(root / 'static/country.js'))
        page.add_script_tag(path=str(root / 'static/players.js'))
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.wait_for_function('window.categoriesResponseHeld === true')
        page.locator('.players-filter-toggle').click()
        drawer = page.locator('#players-filter-dialog')
        assert drawer.locator('.players-filter-dialog-actions').count() == 0
        close = drawer.locator('.players-filter-dialog-close')
        close.hover()
        assert close.evaluate("node => { const s = getComputedStyle(node); return s.backgroundImage === 'none' && s.backgroundColor === 'rgba(0, 0, 0, 0)' && s.borderTopWidth === '0px'; }")
        close.focus()
        page.keyboard.press('Tab')
        page.keyboard.press('Shift+Tab')
        assert close.evaluate("node => { const s = getComputedStyle(node); return node.matches(':focus-visible') && s.outlineStyle === 'none' && s.textDecorationLine.includes('underline'); }")
        select = page.locator('.players-category-filter select')
        select.focus()
        page.evaluate("document.querySelector('.players-category-filter select option').dataset.original = 'yes'")
        page.evaluate('window.releaseCategories()')
        page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Joueur fictif'")
        assert select.locator('option').count() == 1
        assert select.locator('option').first.get_attribute('data-original') == 'yes'
        assert select.evaluate('(el) => document.activeElement === el')
        page.locator('.players-filter-dialog-close').focus()
        assert select.locator('option').count() == 3
        # A later response removes a category while its old option is still in
        # a focused select. Selecting that stale option must not query it.
        select.focus()
        state['assigned'] = False
        page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'second'}}))")
        page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Joueur fictif'")
        assert select.locator('option').count() == 3
        before_stale_selection = len(queries)
        select.select_option('friend')
        page.wait_for_timeout(300)
        assert select.input_value() == ''
        assert len(queries) > before_stale_selection
        assert all('category' not in query for query in queries[before_stale_selection:])
        state['assigned'] = True
        page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'first'}}))")
        page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Joueur fictif'")
        page.locator('.players-filter-dialog-close').focus()
        assert select.locator('option').count() == 3
        page.locator('.players-category-filter select').select_option('friend')
        page.wait_for_function("document.querySelector('.players-filter-count')?.textContent === '1'")
        page.locator('.players-filter-dialog-close').click()
        page.locator('#players_list .player-card').evaluate('(card) => { card.open = true; }')
        page.locator('.player-category-multiselect summary').click()
        page.locator('.player-category-option').filter(has_text='Ami').click()
        page.wait_for_function("document.querySelector('.players-filter-count')?.hidden === true")
        page.wait_for_timeout(400)
        assert not state['assigned']
        assert queries and 'category' not in queries[-1]
        assert page.locator('#players_list .player-name').inner_text() == 'Joueur fictif'
        page.locator('.players-filter-toggle').click()
        drawer = page.locator('#players-filter-dialog')
        assert drawer.locator('#players_search').count() == 1
        assert drawer.locator('#players_sort').count() == 1
        assert drawer.locator('.players-country-filter').count() == 1
        drawer.locator('#players_search').fill('Joueur')
        page.wait_for_function("document.querySelector('.players-filter-count')?.textContent === '1'")
        drawer.locator('#players_sort').select_option('name')
        drawer.locator('.country-filter summary').click()
        drawer.locator('.country-filter-options button[data-country="FR"]').click()
        drawer.locator('.players-filter[data-filter="victory"]').click()
        page.wait_for_function("document.querySelector('.players-filter-count')?.textContent === '3'")
        page.wait_for_timeout(400)
        assert queries[-1].get('country') == ['FR']
        drawer.locator('.players-filter-reset').click()
        page.wait_for_function("document.querySelector('.players-filter-count')?.hidden === true")
        assert drawer.locator('#players_search').input_value() == ''
        assert drawer.locator('#players_sort').input_value() == 'name'
        assert drawer.locator('.players-filter[data-filter="all"]').get_attribute('aria-pressed') == 'true'
        page.wait_for_timeout(400)
        assert 'country' not in queries[-1] and 'category' not in queries[-1]
        page.keyboard.press('Escape')
        assert not drawer.evaluate('(el) => el.open')
        page.set_viewport_size({'width':390, 'height':844})
        page.locator('.players-filter-toggle').click()
        assert drawer.locator('#players_search').is_visible()
        assert drawer.locator('.players-country-filter').is_visible()
        page.screenshot(path=str(Path(__import__('os').environ['TEMP']) / 'tracker-players-drawer.png'))
        print('Filter drawer: delayed categories preserve a focused selector; disappearing category resets query and indicator.')
    finally:
        browser.close()
