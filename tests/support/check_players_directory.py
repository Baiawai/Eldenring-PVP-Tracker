"""Encounter directory layout and interactions with synthetic browser data only."""
import mimetypes
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(os.environ['TEMP']) / 'tracker-players-redesign'
OUT.mkdir(exist_ok=True)
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (ROOT / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
html = re.sub(r"\{\{\s*url_for\('static', filename='([^']+)'\)\s*\}\}", r'/static/\1', html)
names = ['Chevalier des cendres', 'Lame de lune', 'Veilleur du colisée', 'Voyageur sans nom', 'Éclat de grâce', 'Chasseur du crépuscule']
players = []
for index in range(70):
    observed = index % 6 in (3, 5)
    player = {'name': names[index % 6] + (f' {index + 1}' if index >= 6 else ''),
              'total': 0 if observed else 8, 'victories': 0 if observed else 5,
              'defeats': 0 if observed else 2, 'draws': 0 if observed else 1,
              'sightings': 6 if observed else 0,
              'roles': ['hunter'] if observed else ['opponent'],
              'relations': ['ally'] if observed else ['opponent'],
              'last_seen': '2026-11-30 20:42:00',
              'history': [{'date': '2026-11-30 20:42:00', 'mode': 'Arena', 'outcome': 'victory', 'capture_id': 1}],
              'capture_refs': [{'id': 1}], 'categories': ['duels'] if index % 3 == 0 else [], 'favourite': index % 4 == 0}
    if index % 2 == 0:
        player['steam'] = {'id': str(76561198000000000 + index), 'avatar_available': False, 'mode': 'Arena', 'country_code': 'FR' if index == 0 else 'DE' if index == 68 else None}
    player['activity_modes'] = {'Invasion': 4, 'Defense': 2} if observed else {'Arena': 8}
    players.append(player)
players[0]['activity_modes']['Invasion'] = 1
players[0]['history'].extend([
    {'kind': 'steam', 'mode': 'Invasion', 'outcome': 'defeat', 'outcome_perspective': 'tracker', 'date': '2026-11-29'},
    {'kind': 'steam', 'mode': 'Arena', 'outcome': 'draw', 'date': '2026-11-28'},
    {'kind': 'steam', 'mode': 'Arena', 'outcome': 'defeat', 'date': '2026-11-27'},
])
players[0]['recent_results'] = [players[0]['history'][i] for i in [0, 2, 3]] + [
    {'mode': 'Arena', 'outcome': 'victory', 'date': '2026-10-10'}]
categories = [{'id': 'duels', 'name': 'Duellistes', 'color': '#c6a05b', 'builtin': False}]
state = {'fail': False, 'hold': False, 'legacy': False}
held = []
posts = []

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width': 1600, 'height': 1100}, locale='fr-FR')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def serve(route):
        url = urlparse(route.request.url)
        query = parse_qs(url.query)
        if url.netloc != 'tracker.test':
            route.abort()
        elif url.path == '/':
            route.fulfill(content_type='text/html', body=html)
        elif url.path.startswith('/static/'):
            path = (ROOT / unquote(url.path).lstrip('/')).resolve()
            if path.is_relative_to(ROOT / 'static') and path.is_file():
                route.fulfill(path=str(path), content_type=mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
            else:
                route.abort()
        elif url.path == '/players/categories':
            route.fulfill(json={'categories': categories, 'counts': {'duels': 24}, 'multi_category': True, 'category_colors': True})
        elif url.path == '/players/preferences':
            payload = route.request.post_data_json
            posts.append(payload)
            player = next(p for p in players if (p.get('steam', {}).get('id') if payload['source'] == 'steam' else p['name']) == payload['identity'])
            player['favourite'] = payload['favourite']
            player['categories'] = payload.get('categories', [])
            route.fulfill(json={'request': 'success'})
        elif url.path == '/steam-profile':
            posts.append({'steam_profile': route.request.post_data})
            route.fulfill(json={'request': 'success'})
        elif url.path == '/players':
            if state['legacy'] and 'limit' not in query:
                route.fulfill(json={'players': players, 'unnamed_captures': 0})
                return
            if state['fail']:
                state['fail'] = False
                route.fulfill(status=503, body='Unavailable')
                return
            selected = [p for p in players if query.get('q', [''])[0].casefold() in p['name'].casefold()]
            category = query.get('category', [''])[0]
            if category:
                selected = [p for p in selected if category in p['categories']]
            if query.get('filter') == ['favourite']:
                selected = [p for p in selected if p['favourite']]
            if query.get('country', [''])[0] and not state['legacy']:
                selected = [p for p in selected if p.get('steam', {}).get('country_code') == query['country'][0]]
            if query.get('sort') == ['name']:
                selected = sorted(selected, key=lambda p: p['name'])
            offset = int(query.get('offset', ['0'])[0])
            payload = {'players': selected[offset:offset + 30], 'snapshot': 'synthetic',
                       'next_offset': offset + min(30, len(selected) - offset), 'has_more': offset + 30 < len(selected),
                       'count': len(players), 'filtered_count': len(selected), 'victories': 235,
                       'defeats': 94, 'unnamed_captures': 0, 'has_steam': True, 'has_summoning': False, 'exact_match': False}
            if not state['legacy']:
                payload['countries'] = ['FR', 'DE']
                modes = {}
                for player in selected:
                    for mode, count in player['activity_modes'].items():
                        modes[mode] = modes.get(mode, 0) + count
                payload['summary'] = dict(count=len(selected), activity_modes=modes,
                    **{key:sum(p[key] for p in selected) for key in ('victories', 'defeats', 'draws')})
            if state['hold']:
                state['hold'] = False
                held.append((route, payload))
            else:
                route.fulfill(json=payload)
        else:
            route.abort()

    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate('(node) => node.remove()')
    page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
    page.evaluate("document.body.classList.remove('profile-sidebar-open'); document.querySelector('.app-header').style.opacity = 1; document.querySelector('.sidebar-toggle').style.display = 'none'")
    page.add_script_tag(url='http://tracker.test/static/jquery.js')
    page.add_script_tag(url='http://tracker.test/static/ui-packs.js')
    page.add_script_tag(url='http://tracker.test/static/country.js')
    page.evaluate("document.documentElement.lang = 'fr'")
    page.evaluate('''() => {
        window.language = 'fra';
        window.uiCurrentLanguage = () => window.language;
        window.uiT = (key, fallback) => window.ELDEN_UI_PACKS[window.language]?.modern?.[key] || fallback;
        window.uiSetStatus = () => {};
        window.openPlayerCapture = (...args) => { window.openedCapture = args; };
    }''')
    page.add_script_tag(url='http://tracker.test/static/players.js')
    page.locator('#menu_button_players').evaluate('(node) => node.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 30")
    page.evaluate('document.fonts.ready')
    page.wait_for_timeout(750)
    page.screenshot(path=str(OUT / 'players-desktop.png'))
    assert page.locator('#players_list .player-card').count() == 30
    assert page.locator('#players_panel .players-metric strong').all_text_contents() == ['70', '235', '94', '47']
    assert page.locator('.players-rate').inner_text() == '62,5 %'
    assert page.locator('.players-mode-bars strong').all_text_contents() == ['376', '93', '46']
    page.evaluate("window.originalPlayersChart = document.querySelector('.players-rate')")
    assert page.locator('.players-column-heading > span').all_text_contents() == ['Pseudo', 'Pays', 'Victoires', 'Défaites', 'Égalités', 'Dernière rencontre']
    first = page.locator('#players_list .player-card').first
    assert first.locator('.player-country').inner_text() == 'France'
    assert first.locator('.player-country img').get_attribute('src') == '/static/flags/fr.svg'
    assert page.locator('#players_list .player-card').nth(1).locator('.player-country').inner_text() == '—'
    assert first.locator('.player-record > span').all_text_contents() == ['5', '2', '1']
    assert page.locator('#players_list .player-card').nth(3).locator('.player-record > span').all_text_contents() == ['—', '—', '—']
    assert first.locator('.player-last-seen').inner_text() == '30/11/2026\n20:42'
    # A Steam name is a direct browser link, independent of row disclosure.
    name_link = first.locator('.player-profile-button')
    assert name_link.get_attribute('href') == 'https://steamcommunity.com/profiles/' + players[0]['steam']['id']
    assert name_link.get_attribute('target') == '_blank'
    assert name_link.get_attribute('rel') == 'noopener noreferrer'
    assert page.locator('#players_list .player-card').nth(1).locator('.player-profile-button').count() == 0
    assert not first.evaluate('(node) => node.open')
    with page.expect_popup() as popup_info:
        name_link.click()
    popup_info.value.close()
    assert not first.evaluate('(node) => node.open')
    name_link.focus()
    with page.expect_popup() as popup_info:
        page.keyboard.press('Enter')
    popup_info.value.close()
    assert not first.evaluate('(node) => node.open')
    # Native disclosure and favourite controls stay independently keyboard usable.
    first.locator('summary').first.focus()
    page.keyboard.press('Enter')
    assert first.evaluate('(node) => node.open')
    # The rate uses the whole record, including the draw, not the visible history.
    assert first.locator('.encounter-rate strong').inner_text() == '62,5 %'
    assert first.locator('.encounter-figures strong').all_text_contents() == ['8', '5', '2', '1']
    assert first.locator('.encounter-trend li').evaluate_all(
        'items => items.map(item => item.className)') == ['victory', 'defeat', 'draw', 'victory']
    assert first.evaluate("el => el.style.getPropertyValue('--won') === '62.5%' && el.style.getPropertyValue('--decided') === '87.5%'")
    # Opening another row closes the previous details, with mouse or keyboard.
    second = page.locator('#players_list .player-card').nth(1)
    second.locator(':scope > summary .player-record').click()
    assert second.evaluate('(node) => node.open')
    assert not first.evaluate('(node) => node.open')
    assert page.locator('#players_list .player-card[open]').count() == 1
    second.locator(':scope > summary .player-expand').click()
    assert page.locator('#players_list .player-card[open]').count() == 0
    second.locator(':scope > summary').focus()
    page.keyboard.press('Enter')
    first.locator(':scope > summary').focus()
    page.keyboard.press('Enter')
    assert first.evaluate('(node) => node.open')
    assert not second.evaluate('(node) => node.open')
    assert page.locator('#players_list .player-card[open]').count() == 1
    first.locator('.player-capture-link').click()
    assert page.evaluate('window.openedCapture[1]') == 1
    favourite = first.locator('.player-favourite')
    favourite.click()
    page.wait_for_function("document.querySelector('.player-favourite').getAttribute('aria-pressed') === 'false'")
    assert first.evaluate('(node) => node.open')
    assert posts[-1]['source'] == 'steam' and posts[-1]['identity'] == players[0]['steam']['id']
    steam_link = first.locator('.player-profile-web')
    website_link = first.locator('.player-profile-site')
    assert steam_link.inner_text().strip() == 'Profil Steam'
    assert steam_link.get_attribute('href') == 'https://steamcommunity.com/profiles/' + players[0]['steam']['id']
    assert steam_link.locator('img').get_attribute('src') == '/static/icon-steam-metal-bronze.png'
    assert website_link.inner_text().strip() == 'Page du joueur'
    assert website_link.get_attribute('href') == '/players/steam/' + players[0]['steam']['id'] + '/website'
    for link in (steam_link, website_link):
        assert link.get_attribute('target') == '_blank'
        assert link.get_attribute('rel') == 'noopener noreferrer'
    assert page.locator('#players_list .player-card').nth(1).locator('.player-profile-site').count() == 0
    name_link = first.locator('.player-profile-button')
    assert name_link.evaluate('(node) => node.tagName') == 'A'
    assert name_link.get_attribute('href') == steam_link.get_attribute('href')
    assert name_link.get_attribute('target') == '_blank'
    assert name_link.get_attribute('rel') == 'noopener noreferrer'
    posts_before = len(posts)
    with page.expect_popup() as popup_info:
        name_link.click()
    popup_info.value.close()
    assert first.evaluate('(node) => node.open')
    assert len(posts) == posts_before
    assert first.locator('.player-profile-status').count() == 0
    page.screenshot(path=str(OUT / 'players-expanded.png'))
    first.locator('summary').first.focus()
    page.keyboard.press('Enter')
    # The list can be taller than the portion visible in the page viewport.
    # Use the natural CSS size: its own bottom is then below the window.
    page.set_viewport_size({'width': 1600, 'height': 900})
    page.locator('#players_panel').evaluate('(node) => node.scrollTop = 0')
    page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop = 0')
    first_summary = first.locator(':scope > summary')
    assert first_summary.evaluate('(node) => node.getBoundingClientRect().bottom < window.innerHeight')
    assert page.locator('.players-list-scroll').evaluate('(node) => node.getBoundingClientRect().bottom > window.innerHeight')
    first_summary.click()
    page.wait_for_function("document.querySelector('#players_list .player-card').open")
    page.wait_for_timeout(150)
    assert first.evaluate("""node => {
        const area = node.closest('.players-list-scroll');
        const header = area.querySelector('.players-column-heading').getBoundingClientRect();
        const row = node.querySelector(':scope > summary').getBoundingClientRect();
        const card = node.getBoundingClientRect();
        return row.top >= header.bottom - 2 && row.top >= 0 &&
            card.bottom <= Math.min(window.innerHeight, area.getBoundingClientRect().bottom) + 2;
    }""")
    first_summary.click()
    # A narrow screen stacks the columns and clips the list vertically. Use a
    # real mouse click in its visible part without automatic browser scrolling.
    page.set_viewport_size({'width': 390, 'height': 900})
    page.locator('#players_panel').evaluate('(node) => node.scrollTop = 0')
    page.locator('.players-list-scroll').evaluate('(node) => { node.scrollTop = 0; node.scrollLeft = 0; }')
    first_summary.evaluate("""node => {
        const panel = node.closest('#players_panel');
        panel.scrollTop += Math.max(0, node.getBoundingClientRect().bottom - window.innerHeight + 20);
    }""")
    mobile_before = page.locator('#players_panel').evaluate('(node) => node.scrollTop')
    point = first_summary.evaluate("""node => {
        const bounds = node.getBoundingClientRect();
        return {x: bounds.left + 75, y: bounds.top + 15};
    }""")
    page.mouse.click(point['x'], point['y'])
    page.wait_for_function("document.querySelector('#players_list .player-card').open")
    page.wait_for_timeout(150)
    assert page.locator('#players_panel').evaluate('(node) => node.scrollTop') > mobile_before
    assert page.locator('.players-list-scroll').evaluate('(node) => node.scrollLeft') == 0
    assert first.evaluate("""node => {
        const area = node.closest('.players-list-scroll');
        const header = area.querySelector('.players-column-heading').getBoundingClientRect();
        const row = node.querySelector(':scope > summary').getBoundingClientRect();
        return row.top >= header.bottom - 2 && row.top >= 0 && row.bottom <= window.innerHeight;
    }""")
    point = first_summary.evaluate("""node => {
        const bounds = node.getBoundingClientRect();
        return {x: bounds.left + 75, y: bounds.top + 15};
    }""")
    page.mouse.click(point['x'], point['y'])
    # The standard desktop viewport is also clipped when the list is taller
    # than the screen. A row that fits must stay entirely visible.
    page.set_viewport_size({'width': 1600, 'height': 1100})
    # Let resize and layout observers finish before setting scroll positions.
    page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    page.locator('#players_panel').evaluate('(node) => node.scrollTop = 0')
    page.locator('.players-list-scroll').evaluate('(node) => { node.scrollTop = 0; node.scrollLeft = 0; }')
    first_summary.click()
    page.wait_for_function("document.querySelector('#players_list .player-card').open")
    page.wait_for_timeout(150)
    assert first.evaluate("""node => {
        const area = node.closest('.players-list-scroll');
        const header = area.querySelector('.players-column-heading').getBoundingClientRect();
        const row = node.querySelector(':scope > summary').getBoundingClientRect();
        const card = node.getBoundingClientRect();
        return row.top >= header.bottom - 2 && row.top >= 0 &&
            card.bottom <= Math.min(window.innerHeight, area.getBoundingClientRect().bottom) + 2;
    }""")
    first_summary.click()
    # Opening a row reveals its details below the sticky header, without
    # moving horizontal position or moving the list when a child is activated.
    scroller = page.locator('.players-list-scroll')
    scroller.evaluate("(node) => { node.style.maxHeight = '650px'; node.style.width = '1000px'; node.style.maxWidth = '100%'; }")
    scroller.scroll_into_view_if_needed()
    row = page.locator('#players_list .player-card').nth(8)
    summary = row.locator(':scope > summary')
    summary.evaluate("""node => {
        const area = node.closest('.players-list-scroll');
        area.scrollTop += node.getBoundingClientRect().top - area.getBoundingClientRect().top - area.clientHeight + node.offsetHeight + 12;
        area.scrollLeft = 50;
    }""")
    before = scroller.evaluate('(node) => ({top: node.scrollTop, left: node.scrollLeft})')
    point = summary.evaluate("""node => {
        const bounds = node.getBoundingClientRect();
        return {x: bounds.left + 160, y: bounds.top + 15};
    }""")
    page.mouse.click(point['x'], point['y'])
    page.wait_for_function("document.querySelectorAll('#players_list .player-card')[8].open")
    page.wait_for_timeout(150)
    after = scroller.evaluate('(node) => ({top: node.scrollTop, left: node.scrollLeft})')
    assert after['top'] > before['top'] and after['left'] == before['left'], (before, after)
    assert row.evaluate("""node => {
        const area = node.closest('.players-list-scroll'), header = area.querySelector('.players-column-heading');
        return node.querySelector(':scope > summary').getBoundingClientRect().top >= header.getBoundingClientRect().bottom - 2 &&
            node.getBoundingClientRect().bottom <= area.getBoundingClientRect().top + area.clientHeight + 2;
    }""")
    before_left = after['left']
    before = scroller.evaluate('(node) => node.scrollTop')
    row.locator('.player-capture-link').click()
    page.wait_for_timeout(100)
    assert abs(scroller.evaluate('(node) => node.scrollTop') - before) < 2
    summary.click()
    page.wait_for_timeout(100)
    assert not row.evaluate('(node) => node.open')
    assert abs(scroller.evaluate('(node) => node.scrollTop') - before) < 2
    # A tall detail panel cannot fit: keyboard opening places its beginning
    # just below the heading instead of skipping the player's summary.
    row.locator('.player-history').evaluate("node => node.style.minHeight = '1100px'")
    summary.focus()
    page.keyboard.press('Enter')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card')[8].open")
    page.wait_for_timeout(150)
    assert row.evaluate("""node => {
        const area = node.closest('.players-list-scroll'), header = area.querySelector('.players-column-heading');
        return Math.abs(node.querySelector(':scope > summary').getBoundingClientRect().top - header.getBoundingClientRect().bottom) < 3;
    }""")
    assert scroller.evaluate('(node) => node.scrollLeft') == before_left
    page.keyboard.press('Enter')
    row.locator('.player-history').evaluate("node => node.style.minHeight = ''")
    # Restoring open state in code must not cause a scroll jump.
    before = scroller.evaluate('(node) => node.scrollTop')
    row.evaluate('(node) => node.open = true')
    page.wait_for_timeout(100)
    assert abs(scroller.evaluate('(node) => node.scrollTop') - before) < 2
    row.evaluate('(node) => node.open = false')
    scroller.evaluate("(node) => { node.style.maxHeight = ''; node.style.width = ''; node.style.maxWidth = ''; node.scrollLeft = 0; }")
    page.evaluate("window.originalPlayerRow = document.querySelector('.player-card'); window.originalPlayerFocus = document.activeElement")
    page.locator('.players-list-scroll').evaluate('(node) => node.scrollTop = node.scrollHeight')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length >= 60")
    assert page.evaluate("window.originalPlayersChart === document.querySelector('.players-rate')")
    assert page.locator('.players-mode-bars strong').all_text_contents() == ['376', '93', '46']
    assert page.evaluate("window.originalPlayerRow === document.querySelector('.player-card') && window.originalPlayerFocus === document.activeElement")
    assert page.locator('.players-column-heading').evaluate('(node) => Math.abs(node.getBoundingClientRect().top - node.parentElement.getBoundingClientRect().top) < 3')
    page.locator('.players-filter-toggle').click()
    page.locator('#players_search').fill('no-match')
    page.wait_for_function("document.querySelector('#players_list .players-empty')?.textContent.includes('Aucun joueur')")
    assert page.locator('.players-column-heading').is_visible()
    assert page.locator('.players-charts').is_hidden()
    assert page.locator('#players_count').inner_text() == '0'
    page.locator('.players-filter-dialog-close').click()
    page.screenshot(path=str(OUT / 'players-empty.png'))
    page.locator('.players-filter-toggle').click()
    state['fail'] = True
    page.locator('#players_search').fill('unavailable')
    page.wait_for_function("document.querySelector('#players_list .players-empty')?.textContent.includes('Impossible')")
    # Rendering the loading message can precede Playwright intercepting the request.
    page.expose_function('playersRequestHeld', lambda: bool(held))
    state['hold'] = True
    page.locator('#players_search').fill('')
    page.wait_for_function("document.querySelector('#players_list .players-empty')?.textContent.includes('Chargement')")
    page.wait_for_function("window.playersRequestHeld()", timeout=5000)
    assert page.locator('.players-list-scroll').get_attribute('aria-busy') == 'true'
    assert page.locator('.players-charts').is_hidden()
    route, payload = held.pop()
    route.fulfill(json=payload)
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 30")
    page.locator('.players-filter-dialog-close').click()
    page.evaluate("window.language = 'eng'; document.dispatchEvent(new Event('ui-language-change'))")
    assert page.locator('.players-activity > span').inner_text() == 'Activity by mode · 515'
    assert page.locator('.players-column-heading > span').all_text_contents() == ['Player name', 'Country', 'Victories', 'Defeats', 'Draw', 'Last seen']
    page.evaluate("window.language = 'fra'; document.dispatchEvent(new Event('ui-language-change'))")
    for width in (1024, 390):
        page.set_viewport_size({'width': width, 'height': 900})
        page.wait_for_timeout(750)
        page.locator('#players_panel').evaluate('(node) => node.scrollTop = 0')
        assert page.locator('#players_panel').evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
        page.screenshot(path=str(OUT / f'players-{width}.png'))
        page.locator('.players-filter-toggle').click()
        assert page.locator('.players-filter-dialog').is_visible()
        assert page.locator('.players-filter-dialog').evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
        page.keyboard.press('Escape')
        page.wait_for_function("document.activeElement.matches('.players-filter-toggle')")
        page.locator('.players-list-scroll').scroll_into_view_if_needed()
        page.screenshot(path=str(OUT / f'players-rows-{width}.png'))
    page.locator('.players-list-scroll').evaluate('(node) => node.scrollLeft = node.scrollWidth')
    assert page.locator('.players-list-scroll').evaluate('(node) => node.scrollLeft === 0 && node.scrollWidth <= node.clientWidth + 1')
    # Country choices cover the entire snapshot, including the last unloaded page.
    page.locator('.players-filter-toggle').click()
    picker = page.locator('.players-country-filter')
    picker.locator('summary').click()
    assert picker.locator('[data-country]').count() == 3
    assert picker.locator('[data-country="DE"] img').get_attribute('src') == '/static/flags/de.svg'
    picker.locator('[data-country="DE"]').click()
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 1")
    assert page.locator('#players_list .player-country').inner_text() == 'Allemagne'
    assert page.locator('#players_panel .players-metric strong').all_text_contents() == ['1', '5', '2', '1']
    assert page.locator('.players-mode-bars strong').all_text_contents() == ['8']
    picker.locator('summary').focus()
    page.keyboard.press('ArrowDown')
    assert picker.locator('details').evaluate('(node) => node.open')
    page.keyboard.press('Escape')
    assert picker.locator('summary').evaluate('(node) => node === document.activeElement')
    assert not picker.locator('details').evaluate('(node) => node.open')
    # An already running backend without country support uses its full legacy list.
    state['legacy'] = True
    picker.locator('summary').click()
    picker.locator('[data-country="FR"]').click()
    page.wait_for_function("document.querySelector('#players_list .player-country')?.textContent === 'France'")
    assert page.locator('#players_list .player-card').count() == 1
    picker.locator('summary').click()
    picker.locator('[data-country=""]').click()
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 30")
    assert not errors, errors
    browser.close()

print('Player directory: visuals, disclosures, favourites, captures, pagination, filters, translations and responsive states OK.')
print('Previews:', OUT)
