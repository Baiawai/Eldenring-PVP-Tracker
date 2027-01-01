"""Player category visibility and saved multi-selection with isolated fake responses."""
from pathlib import Path
import re
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (root / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
state = {'custom': [], 'assigned': ['friend'], 'posts': [], 'unnamed': 0, 'fail': False, 'steam': True}
legacy = {'id': 'friend', 'name': 'Ami', 'builtin': False, 'former_default': True, 'color': '#69c37b'}
automatic = {'id': 'steam_friend', 'builtin': True, 'automatic': True, 'color': '#3b8db7'}


def serve(route):
    url = urlparse(route.request.url)
    if url.path == '/':
        route.fulfill(content_type='text/html', body=html)
    elif url.path == '/players/categories' and route.request.method == 'GET':
        route.fulfill(json={'categories': [automatic, legacy] + state['custom'], 'counts': {'friend': 1}, 'multi_category': True})
    elif url.path == '/players/categories' and route.request.method == 'POST':
        payload = route.request.post_data_json
        category = {'id': 'custom' + str(len(state['custom']) + 1), 'name': payload['name'], 'color': payload['color'], 'builtin': False}
        state['custom'].append(category)
        route.fulfill(json={'category': category})
    elif url.path.startswith('/players/categories/') and route.request.method == 'DELETE':
        category_id = url.path.rsplit('/', 1)[1]
        state['custom'] = [item for item in state['custom'] if item['id'] != category_id]
        state['assigned'] = [item for item in state['assigned'] if item != category_id]
        route.fulfill(json={'request': 'success'})
    elif url.path == '/players/preferences':
        state['assigned'] = route.request.post_data_json['categories'][:]
        state['posts'].append(state['assigned'][:])
        route.fulfill(json={'request': 'success'})
    elif url.path == '/players':
        if state['fail']:
            route.fulfill(status=500)
            return
        player = {'name': 'Joueur fictif', 'total': 1, 'victories': 1, 'defeats': 0, 'draws': 0,
                  'sightings': 0, 'roles': ['opponent'], 'relations': ['opponent'], 'last_seen': '2026-01-01',
                  'history': [], 'capture_refs': [], 'categories': state['assigned'][:], 'favourite': False}
        if state['steam']:
            player = {**player, 'name': 'Profil Steam fictif', 'categories': ['steam_friend'],
                      'steam': {'id': '76561198000000001'}}
        route.fulfill(json={'request': 'success', 'players': [player], 'snapshot': 'synthetic', 'next_offset': 1,
                            'has_more': False, 'filtered_count': 1, 'count': 1, 'victories': 1, 'defeats': 0,
                            'unnamed_captures': state['unnamed'], 'has_summoning': True, 'has_steam': True,
                            'exact_match': False, 'countries': []})
    else:
        route.abort()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    try:
        page = browser.new_page(viewport={'width': 1400, 'height': 1000})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', serve)
        page.goto('http://tracker.test/')
        page.evaluate("document.documentElement.lang = 'fr'")
        page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
        for filename in ('style.css', 'selects.css', 'players.css', 'app-typography.css'):
            page.add_style_tag(path=str(root / 'static' / filename))
        page.add_script_tag(path=str(root / 'static/jquery.js'))
        page.evaluate("window.trackerDataScope={get:()=> 'current'}; window.trackerSelectedCharacter={id:'first'}; window.uiSetStatus=()=>{}; window.appendIpCountry=()=>{}")
        page.add_script_tag(path=str(root / 'static/ui-i18n.js'))
        page.add_script_tag(path=str(root / 'static/country.js'))
        page.add_script_tag(path=str(root / 'static/players.js'))
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.wait_for_selector('#players_list .player-card')
        card = page.locator('#players_list .player-card').first
        card.locator(':scope > summary').focus()
        page.keyboard.press('Enter')
        assert card.evaluate('(el) => el.open')
        # A Steam profile has a visible details panel even without custom categories.
        assert card.locator('.player-details-meta').is_visible()
        steam_setting = card.locator('.player-category-setting')
        assert steam_setting.evaluate('(el) => el.hidden && getComputedStyle(el).display === "none"')
        assert not steam_setting.is_visible()
        state['steam'] = False
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Joueur fictif'")
        card = page.locator('#players_list .player-card').first
        card.locator(':scope > summary').focus()
        page.keyboard.press('Enter')
        assert card.evaluate('(el) => el.open')
        assert not card.locator('.player-category-setting').is_visible()
        assert not card.locator('.player-details-meta').is_visible()
        assert card.locator('.player-custom-category').inner_text() == 'Ami'
        assert not state['posts'] and state['assigned'] == ['friend']
        assert page.locator('#players_notice').inner_text() == ''

        for name in ('Équipe', 'Rivalité'):
            page.locator('.player-category-toggle').click()
            page.locator('.player-category-form input[type=text]').fill(name)
            page.locator('.player-category-form button[type=submit]').click()
            page.wait_for_function('(n) => [...document.querySelectorAll(".player-category-tag")].some(x => x.textContent.includes(n))', arg=name)
            page.wait_for_function('document.querySelector(".player-card")?.open === true')
        card = page.locator('#players_list .player-card').first
        page.wait_for_function('document.querySelectorAll("#players_list .player-card:first-child .player-category-option").length === 3')
        assert card.locator('.player-category-setting').is_visible()
        assert card.locator('.player-category-label').inner_text() == 'Assigner une catégorie'
        trigger = card.locator('.player-category-trigger')
        trigger.focus()
        page.keyboard.press('Enter')
        assert card.locator('.player-category-multiselect').evaluate('(el) => el.open')
        card.locator('.player-category-option').filter(has_text='Équipe').click()
        page.wait_for_function('document.querySelector(".player-category-trigger").textContent.includes("Équipe")')
        card.locator('.player-category-option').filter(has_text='Rivalité').click()
        page.wait_for_timeout(400)
        assert state['assigned'] == ['friend', 'custom1', 'custom2']
        assert state['posts'][-1] == state['assigned']
        page.keyboard.press('Escape')
        assert not card.locator('.player-category-multiselect').evaluate('(el) => el.open')

        for name in ('Équipe', 'Rivalité'):
            pill = page.locator('.player-category-pill').filter(has_text=name)
            pill.locator('.player-category-remove').click()
            dialog = page.locator('.tracker-dialog[open][data-section="players"]')
            assert name in dialog.inner_text()
            dialog.locator('.tracker-cancel').click()
            assert pill.is_visible()
            pill.locator('.player-category-remove').click()
            dialog.locator('.tracker-accept').click()
            page.wait_for_function('(n) => ![...document.querySelectorAll(".player-category-tag")].some(x => x.textContent.includes(n))', arg=name)
            page.wait_for_timeout(250)
        card = page.locator('#players_list .player-card').first
        page.wait_for_function('document.querySelector(".player-category-setting")?.hidden === true')
        assert not card.locator('.player-category-setting').is_visible()
        assert card.locator('.player-custom-category').inner_text() == 'Ami'
        assert state['assigned'] == ['friend']
        state['steam'] = True
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Profil Steam fictif'")
        card = page.locator('#players_list .player-card').first
        card.evaluate('(el) => { el.open = true; }')
        assert card.locator('.player-details-meta').is_visible()
        assert card.locator('.player-category-setting').evaluate('(el) => el.hidden && getComputedStyle(el).display === "none"')
        assert not card.locator('.player-category-setting').is_visible()
        state['unnamed'] = 2
        page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'second'}}))")
        page.wait_for_function("document.querySelector('#players_notice').textContent.includes('2 captures sans pseudo')")
        assert 'Bilan établi' not in page.locator('#players_notice').inner_text()
        state['fail'] = True
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.locator('#menu_button_players').evaluate('(el) => el.click()')
        page.wait_for_function("document.querySelector('#players_list').textContent.includes('Impossible de charger les joueurs')")
        assert not errors, errors
        print('Player categories: visibility, creation, multi-selection, legacy badges, deletion and notices OK.')
    finally:
        browser.close()
