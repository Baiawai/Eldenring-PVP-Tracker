"""Check the actual leaderboard control with isolated data and responses."""
import base64
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright
from selected_character_fixture import selected_character

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def check_preload(browser, url):
    """Control the first response so a click can land during or after preloading."""
    for case in ('disabled', 'consent', 'migration', 'unconfigured', 'early', 'failed', 'stale', 'switch', 'retry_mode', 'revoked', 'paging'):
        context = browser.new_context()
        try:
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            selected_character(context)
            settings = {'enabled': case != 'disabled', 'configured': case != 'unconfigured',
                        'server_consent_required': case == 'consent', 'state': 'idle'}
            migration = 'legacy_local_migration_pending' if case == 'migration' else None
            context.route('**/local-migration-status', lambda route: route.fulfill(json={'state': migration}))
            context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json=settings))
            def sync(route):
                if case == 'revoked':
                    settings['enabled'] = False
                route.fulfill(json={'state': 'idle'})
            context.route('**/online-leaderboard/sync', sync)
            requests = []
            other_modes = []
            held = []

            def result(wins, mode='Arena'):
                return {'mode': mode, 'page': 1, 'per_page': 10, 'total': 1, 'filtered_total': 1,
                        'entries': [{'rank': 1, 'name': mode, 'stats': {'victory': wins, 'defeat': 1, 'egality': 0}}]}

            def batch(page, size):
                return {'mode': 'Arena', 'page': page, 'per_page': size, 'total': 25, 'filtered_total': 25,
                        'entries': [{'rank': n, 'name': f'P{n}', 'stats': {'victory': 1, 'defeat': 1, 'egality': 0}}
                                    for n in range((page - 1) * size + 1, min(25, page * size) + 1)]}

            def entries(route):
                params = parse_qs(urlsplit(route.request.url).query)
                mode = params['mode'][0]
                if mode != 'Arena':
                    other_modes.append(mode)
                    if mode == 'Invasion' and case in ('switch', 'revoked'):
                        held.append(route)
                    elif case == 'stale' and other_modes.count(mode) > 1:
                        route.fulfill(json=result(10, mode))
                    elif mode == 'Invasion' and case == 'retry_mode' and other_modes.count(mode) == 1:
                        route.fulfill(status=503, json={'error': 'unavailable'})
                    else:
                        route.fulfill(json=result(6 if mode == 'Invasion' else 8, mode))
                    return
                requests.append(route)
                if case == 'paging':
                    if params['page'] == ['1']:
                        route.fulfill(json=batch(1, 10))
                    return
                if (case == 'early' and len(requests) == 1) or (case == 'stale' and len(requests) == 2):
                    return  # Released below, after the page is opened.
                if case == 'failed' and len(requests) == 1:
                    route.fulfill(status=503, json={'error': 'unavailable'})
                else:
                    route.fulfill(json=result(4))

            context.route('**/online-leaderboard/entries?**', entries)
            page = context.new_page()
            page.set_default_timeout(8000)
            page.goto(url, wait_until='load')
            page.wait_for_selector('.sprit', state='detached')
            page.wait_for_timeout(300)
            if case in ('disabled', 'consent', 'migration', 'unconfigured'):
                assert not requests and not other_modes, case
                continue
            assert len(requests) == (2 if case == 'paging' else 1), (case, len(requests))
            wins = page.locator('.leaderboard-summary [data-ranking-stat="victories"]')
            if case == 'stale':
                assert wins.text_content() == '4'
                page.evaluate('() => { const now = Date.now; Date.now = () => now() + 301000; }')
            page.locator('#menu_button_multi').click()
            if case == 'paging':
                # Page 2 is already in flight. Its rows must be usable while
                # the final range and therefore the complete chart are pending.
                page.locator('#table_multi_next').click()
                requests[1].fulfill(json=batch(2, 10))
                page.wait_for_function("() => document.querySelector('.leaderboard-player-name')?.textContent === 'P11'")
                assert len(requests) == 3 and not other_modes and not wins.count()
                requests[2].fulfill(json=batch(2, 20))
                assert wins.text_content() == '25'
                for _ in range(60):
                    if len(other_modes) >= 2:
                        break
                    page.wait_for_timeout(50)
                assert other_modes == ['Invasion', 'Defense']
                assert len(requests) == 3
                continue
            if case == 'revoked':
                page.locator('#leaderboard_status').wait_for()
                # Settle the interrupted route and check that a late response
                # cannot repopulate the board after participation is withdrawn.
                held[0].fulfill(json=result(6, 'Invasion'))
                page.wait_for_timeout(100)
                assert other_modes == ['Invasion'] and wins.count() == 0
                assert page.locator('#table_multi tbody .leaderboard-player-name').count() == 0
                continue
            if case == 'early':
                assert not other_modes
                requests[0].fulfill(json=result(4))
            elif case == 'stale':
                assert wins.is_visible() and wins.text_content() == '4'
                page.wait_for_timeout(300)
                assert len(requests) == 2
                requests[1].fulfill(json=result(9))
                page.wait_for_function('() => document.querySelector("[data-ranking-stat=victories]")?.textContent === "9"')
            wins.wait_for()
            assert wins.text_content() == ('9' if case == 'stale' else '4')
            assert len(requests) == (2 if case in ('failed', 'stale') else 1), (case, len(requests))
            if case == 'stale':
                page.locator('[data-ranking-mode="Invasion"]').click()
                page.wait_for_function('() => document.querySelector("[data-ranking-stat=victories]")?.textContent === "10"')
                page.locator('[data-ranking-mode="Arena"]').click()
                assert wins.text_content() == '9'
                page.locator('[data-ranking-mode="Invasion"]').click()
                assert wins.text_content() == '10'
                assert other_modes == ['Invasion', 'Defense', 'Invasion'] and len(requests) == 2
            elif case == 'switch':
                assert other_modes == ['Invasion'], other_modes
                page.locator('[data-ranking-mode="Invasion"]').click()
                page.locator('[data-ranking-mode="Defense"]').click()
                assert wins.text_content() == '8'
                held[0].fulfill(json=result(6, 'Invasion'))
                page.wait_for_timeout(200)
                assert wins.text_content() == '8'
                assert page.locator('#table_multi tbody .leaderboard-player-name').inner_text() == 'Defense'
                page.locator('[data-ranking-mode="Invasion"]').click()
                assert wins.text_content() == '6'
                page.locator('[data-ranking-mode="Arena"]').click()
                assert wins.text_content() == '4'
                assert other_modes == ['Invasion', 'Defense'] and len(requests) == 1
            elif case == 'retry_mode':
                assert other_modes == ['Invasion', 'Defense'] and page.locator('#leaderboard_status').is_hidden()
                page.locator('[data-ranking-mode="Invasion"]').click()
                assert wins.text_content() == '6'
                assert other_modes == ['Invasion', 'Defense', 'Invasion']
        finally:
            context.close()


with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
with tempfile.TemporaryDirectory(prefix='tracker-ranking-pagination-', ignore_cleanup_errors=True) as directory:
    env = os.environ.copy()
    env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port), TRACKER_TEST_NO_STEAM='1')
    server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f'http://127.0.0.1:{port}'
        for _ in range(100):
            try:
                urllib.request.urlopen(url, timeout=1).close()
                break
            except OSError:
                if server.poll() is not None:
                    raise RuntimeError('Isolated server exited')
                time.sleep(.1)
        else:
            raise RuntimeError('Isolated server did not start')

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
            check_preload(browser, url)
            print('Leaderboard startup permissions, early opening, retry and stale refresh passed.')
            for width in (1440, 390):
                context = browser.new_context(viewport={'width': width, 'height': 900})
                context.add_init_script('''(() => {
                  const original = window.setTimeout;
                  window.setTimeout = function (callback, delay, ...args) {
                    if (delay === 300000 && String(callback).includes('rankingContentVisible')) {
                      window.__presenceTick = callback;
                      window.__presenceTimers = (window.__presenceTimers || 0) + 1;
                    }
                    return original.call(this, callback, delay, ...args);
                  };
                })()''')
                context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
                selected_character(context)
                context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={'enabled': True, 'configured': True, 'state': 'idle'}))
                syncs = []
                def sync(route):
                    syncs.append(route.request.method)
                    route.fulfill(json={'state': 'success'})
                context.route('**/online-leaderboard/sync', sync)
                requests = []
                mode_reads = []
                name_state = {'long': False}
                long_name = 'W' * 80 + '<test>'
                def entries(route):
                    params = parse_qs(urlsplit(route.request.url).query)
                    size, page = int(params['per_page'][0]), int(params['page'][0])
                    mode = params['mode'][0]
                    mode_reads.append((mode, size, page))
                    if mode == 'Arena':
                        requests.append((size, page))
                    players = [{'rank': rank, 'name': (long_name if name_state['long'] and rank == 1 else 'P' + str(rank)), 'level': 1, 'score': 1,
                                'stats': {'victory': rank if rank > 3 else 0, 'defeat': int(rank > 3), 'egality': 0}}
                               for rank in range(1, 26)]
                    players[0]['tracker_active'] = True
                    players[0]['stats'] = {'victory': 7, 'defeat': 2, 'egality': 1, 'combats': 10, 'ratio': 70}
                    if mode != 'Arena':
                        players[0]['name'] = mode
                        players[0]['stats'] = {'victory': 27 if mode == 'Invasion' else 47, 'defeat': 2, 'egality': 0}
                    players[0]['steam_id'] = '76561198000000000'
                    players[1]['tracker_active'] = False
                    players[2]['tracker_active'] = 'true'  # Never treat malformed or missing presence as active.
                    players[2]['steam_id'] = '76561198000000000?invalid'
                    players[3]['tracker_active'] = True
                    players[3]['steam_id'] = '76561198000000001'
                    players[3]['avatar'] = 'data:image/png;base64,' + base64.b64encode((ROOT / 'static/default-profile-silhouette.png').read_bytes()).decode('ascii')
                    search = params.get('search', [''])[0]
                    filtered = [p for p in players if search in p['name']]
                    if params['direction'] == ['desc']:
                        filtered.reverse()
                    if search == 'P' and page > 1:
                        route.fulfill(status=503, json={'error': 'unavailable'})
                        return
                    route.fulfill(json={'mode': params['mode'][0], 'entries': filtered[(page - 1) * size:page * size],
                                        'page': page, 'per_page': size, 'total': 25, 'filtered_total': len(filtered)})
                context.route('**/online-leaderboard/entries?**', entries)
                page = context.new_page()
                page.goto(url, wait_until='load')
                # The hidden board is ready before the first visit, with no upload.
                summary = page.locator('.leaderboard-summary')
                figures = summary.locator('[data-ranking-stat]')
                figures.first.wait_for(state='attached', timeout=8000)
                for _ in range(100):
                    if len(mode_reads) >= 9:
                        break
                    page.wait_for_timeout(50)
                assert mode_reads == [(mode, size, n) for mode in ('Arena', 'Invasion', 'Defense')
                                      for size, n in ((10, 1), (10, 2), (20, 2))], mode_reads
                assert summary.is_hidden() and not syncs
                assert figures.all_text_contents() == ['25', '326', '24', '1']
                assert requests == [(10, 1), (10, 2), (20, 2)], requests
                page.locator('#menu_button_info').click()
                page.evaluate("launchLanguages('fra')")
                page.wait_for_function("() => document.querySelectorAll('#table_multi tbody tr').length === 10")
                page.locator('#menu_button_multi').click()
                assert summary.locator('.players-rate').is_visible()
                page.wait_for_function("() => !document.querySelector('#leaderboard_refresh').disabled")
                assert syncs == ['POST']
                assert requests == [(10, 1), (10, 2), (20, 2)], requests
                assert page.evaluate('window.__presenceTimers >= 1'), 'A response must schedule the five-minute refresh'
                page.evaluate("uiApplyLanguage('fra')")
                assert page.evaluate("""() => ['left', 'right'].every(side =>
                    getComputedStyle(document.querySelector('.bg-fire-' + side))[side] === '0px')""")
                # All 25 entries, including players on the last page, before any scroll.
                assert figures.all_text_contents() == ['25', '326', '24', '1']
                assert summary.locator('.players-rate').inner_text() == '92,88 %'
                assert summary.locator('.player-distribution i').evaluate_all('nodes => nodes.map(n => n.style.flexGrow)') == ['326', '24', '1']
                assert summary.evaluate('el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight')
                loaded = len(requests)
                indicators = page.locator('#table_multi tbody .leaderboard-active-indicator')
                assert indicators.count() == 2
                assert indicators.first.locator('xpath=..').get_attribute('class') == 'leaderboard-avatar-frame'
                assert indicators.first.get_attribute('role') == 'img'
                assert indicators.first.get_attribute('aria-label') == 'Tracker actif récemment'
                assert indicators.first.get_attribute('title') == 'Tracker actif récemment'
                assert indicators.first.locator('xpath=..').locator('.fakeImageuser').count() == 1
                assert indicators.last.locator('xpath=..').locator('img').count() == 1
                for indicator in indicators.all():
                    geometry = indicator.evaluate('''node => {
                        const dot = node.getBoundingClientRect(), frame = node.parentElement.getBoundingClientRect();
                        const avatar = node.parentElement.querySelector('img, .fakeImageuser').getBoundingClientRect();
                        return {top: dot.top - avatar.top, right: avatar.right - dot.right,
                                width: dot.width, height: dot.height, frameWidth: frame.width, avatarWidth: avatar.width,
                                frameHeight: frame.height, avatarHeight: avatar.height};
                    }''')
                    assert abs(geometry['top'] + 3) < .1 and abs(geometry['right'] + 3) < .1, (width, geometry)
                    assert geometry['width'] == 10 and geometry['height'] == 10, (width, geometry)
                    assert geometry['frameWidth'] == geometry['avatarWidth'] == 98, (width, geometry)
                    assert geometry['frameHeight'] == 54 and geometry['avatarHeight'] == 54, (width, geometry)
                screenshot_dir = os.environ.get('TRACKER_RANKING_SCREENSHOT_DIR')
                if screenshot_dir:
                    page.locator('#table_multi').screenshot(path=str(Path(screenshot_dir) / ('ranking-presence-' + str(width) + '.png')))
                page.locator('#table_multi tbody tr').first.click()
                card = page.locator('#leaderboard_player_dialog')
                assert card.locator('h3').count() == 0
                assert card.locator('.leaderboard-player-stats').get_attribute('aria-label') == 'Statistiques'
                assert card.locator('.leaderboard-player-meta [data-player-stat="score"]').inner_text() == '1'
                assert card.locator('.leaderboard-player-grid [data-player-stat]').count() == 12
                assert card.locator('.tracker-info-button').count() == 13
                assert card.locator('.player-distribution').is_visible()
                assert card.locator('.player-distribution i').evaluate_all('nodes => nodes.map(n => n.style.flexGrow)') == ['7', '2', '1']
                assert card.locator('[data-player-stat="rate"]').inner_text() == '70 %'
                assert card.locator('.player-incidents[open]').count() == 1
                assert card.locator('[data-player-stat="game-closed"]').is_visible()
                card.locator('.player-incidents summary').click()
                assert card.locator('[data-player-stat="game-closed"]').is_hidden()
                card.locator('.player-incidents summary').click()
                portrait = card.locator('.leaderboard-player-portrait')
                assert card.locator('#leaderboard_player_no_avatar').is_visible()
                frame = portrait.bounding_box()
                assert abs(frame['width'] * 922 / 1706 - frame['height']) < 1
                assert portrait.evaluate("el => getComputedStyle(el).maskImage.includes('linear-gradient')")
                panel = card.locator('.leaderboard-player-card')
                assert panel.evaluate('el => el.scrollWidth <= el.clientWidth')
                assert panel.evaluate('el => el.scrollHeight <= el.clientHeight + 1'), width
                if width >= 1000:
                    assert panel.evaluate('el => el.scrollHeight < 700')
                links = card.locator('.leaderboard-profile-links a')
                assert links.all_inner_texts() == ['Profil Steam', 'Page du joueur']
                links.last.focus()
                for _ in range(2):
                    page.keyboard.press('ArrowRight')
                    assert card.locator('.leaderboard-steam-unavailable').is_visible()
                    assert card.locator('.player-distribution').is_hidden()
                    assert all(link.is_hidden() and link.get_attribute('href') is None for link in links.all())
                page.keyboard.press('ArrowRight')
                assert card.locator('[data-player-stat="rate"]').inner_text() == '80 %'
                assert links.last.get_attribute('href') == '/players/steam/76561198000000001/website'
                avatar = card.locator('#leaderboard_player_avatar')
                assert avatar.is_visible()
                image = avatar.bounding_box()
                assert all(abs(image[key] - frame[key]) < 1 for key in ('width', 'height'))
                for _ in range(3):
                    page.keyboard.press('ArrowLeft')
                assert links.last.get_attribute('href') == '/players/steam/76561198000000000/website'
                page.keyboard.press('Escape')
                assert len(requests) == loaded, 'Opening and navigating cards must not fetch further pages'
                selector = page.locator('.cadre_multi .dataTables_length select')
                scenes = set()
                def check_cached_sizes(size):
                    before = len(mode_reads)
                    for mode, victories in (('Invasion', '346'), ('Defense', '366'), ('Arena', '326')):
                        page.locator(f'[data-ranking-mode="{mode}"]').click()
                        scenes.add(page.locator('.leaderboard-header').evaluate("h => getComputedStyle(h, '::before').backgroundImage"))
                        assert summary.locator('[data-ranking-stat="victories"]').text_content() == victories
                        assert page.locator('#table_multi tbody tr').count() == size
                        assert page.locator('.leaderboard-player-name').last.text_content() == 'P' + str(size)
                        page.evaluate("$('#table_multi').DataTable().page('last').draw('page')")
                        assert page.locator('.leaderboard-player-name').all_text_contents() == [f'P{n}' for n in range(21, 26)]
                        page.locator('.leaderboard-player-name').last.click()
                        assert card.get_attribute('data-mode') == mode
                        assert card.locator('#leaderboard_player_name').text_content() == 'P25'
                        assert card.locator('[data-player-stat="victories"]').text_content() == '25'
                        page.keyboard.press('Escape')
                        page.evaluate("$('#table_multi').DataTable().page('first').draw('page')")
                        assert summary.locator('[data-ranking-stat="victories"]').text_content() == victories
                    assert len(mode_reads) == before, mode_reads[before:]
                assert selector.is_visible() and selector.input_value() == '10'
                assert selector.locator('option').all_text_contents() == ['5', '10', '20']
                assert (10, 1) in requests
                check_cached_sizes(10)
                assert len(scenes) == 3 and all('url(' in scene for scene in scenes)
                name_cell = page.locator('#table_multi tbody tr:first-child td:nth-child(3)')
                short_width = name_cell.bounding_box()['width']
                name_state['long'] = True
                scheduled_before_reload = page.evaluate('window.__presenceTimers')
                with page.expect_response(lambda response: '/online-leaderboard/entries?' in response.url):
                    page.evaluate("$('#table_multi').DataTable().ajax.reload()")
                page.wait_for_function("() => document.querySelector('#table_multi tbody tr:first-child td:nth-child(3) span')?.textContent.includes('<test>')")
                assert page.evaluate('window.__presenceTimers') > scheduled_before_reload, 'Each later response must rearm the full interval'
                long_width = name_cell.bounding_box()['width']
                name_span = name_cell.locator('.leaderboard-player-name')
                assert long_width > short_width and long_width <= 150.5, (width, short_width, long_width)
                assert name_span.text_content() == long_name and name_span.get_attribute('title') == long_name
                before = len(mode_reads)
                selector.select_option('5')
                page.wait_for_function("() => document.querySelectorAll('#table_multi tbody tr').length === 5")
                check_cached_sizes(5)
                assert name_span.text_content() == long_name, 'A server refresh must update the cached profile'
                page.locator('.cadre_multi .dataTables_paginate .next').click()
                page.wait_for_function("() => document.querySelector('#table_multi tbody').textContent.includes('P6')")
                assert len(mode_reads) == before, mode_reads[before:]
                assert figures.all_text_contents() == ['25', '326', '24', '1']
                page.wait_for_function("() => typeof window.__presenceTick === 'function' && !document.querySelector('#leaderboard_refresh').disabled")
                # A hidden window must not issue requests, but a stale table is
                # refreshed once on return, without changing the current page.
                page.evaluate('''() => {
                  window.__realNow = Date.now;
                  Date.now = () => window.__realNow() + 301000;
                  Object.defineProperty(document, 'hidden', {configurable:true, get:() => true});
                  window.__presenceTick();
                }''')
                before_return = len(requests)
                page.wait_for_timeout(300)
                assert len(requests) == before_return
                with page.expect_response(lambda response: '/online-leaderboard/entries?' in response.url and 'per_page=5' in response.url and 'page=2' in response.url):
                    page.evaluate('''() => {
                      Object.defineProperty(document, 'hidden', {configurable:true, get:() => false});
                      document.dispatchEvent(new Event('visibilitychange'));
                    }''')
                page.wait_for_function("() => document.querySelector('#table_multi tbody').textContent.includes('P6')")
                page.evaluate('''() => { Date.now = window.__realNow; delete document.hidden; }''')
                page.wait_for_timeout(300)
                assert len(requests) == before_return + 1
                before = len(mode_reads)
                selector.select_option('20')
                page.wait_for_function("() => document.querySelectorAll('#table_multi tbody tr').length === 20")
                assert len(mode_reads) == before, mode_reads[before:]
                assert figures.all_text_contents() == ['25', '326', '24', '1']
                check_cached_sizes(20)
                # A failed remaining page must never produce a first-page total.
                page.evaluate("$('#table_multi').DataTable().search('P').draw()")
                page.wait_for_function("() => document.querySelector('.leaderboard-summary').textContent === uiT('stats_unavailable', 'Statistiques indisponibles.')")
                assert not figures.count() and page.locator('#table_multi tbody tr').count() == 20
                page.evaluate("$('#table_multi').DataTable().search('P2').draw()")
                figures.first.wait_for()
                assert figures.all_text_contents() == ['7', '135', '6', '0']
                assert figures.first.get_attribute('data-of') == ' / 25'
                for mode in ('Defense', 'Arena'):
                    page.locator(f'[data-ranking-mode="{mode}"]').click()
                    figures.first.wait_for()
                    assert figures.first.text_content() == '7'
                    assert page.locator('#table_multi tbody tr').count() == 7
                before = len(mode_reads)
                selector.select_option('5')
                page.locator('#table_multi_next').click()
                assert page.locator('.leaderboard-player-name').all_text_contents() == ['P24', 'P25']
                assert len(mode_reads) == before, mode_reads[before:]
                page.evaluate("$('#table_multi').DataTable().order([0,'desc']).draw()")
                page.wait_for_function("() => document.querySelector('.leaderboard-player-name')?.textContent === 'P25'")
                figures.first.wait_for()
                before = len(mode_reads)
                page.locator('#table_multi_next').click()
                assert page.locator('.leaderboard-player-name').all_text_contents() == ['P20', 'P2']
                assert len(mode_reads) == before, mode_reads[before:]
                page.evaluate("$('#table_multi').DataTable().order([0,'asc'])")
                page.evaluate("$('#table_multi').DataTable().search('absent').draw()")
                figures.first.wait_for()
                assert figures.all_text_contents() == ['0', '0', '0', '0']
                assert summary.locator('.player-distribution').is_hidden()
                page.evaluate("$('#table_multi').DataTable().search('').draw()")
                figures.first.wait_for()
                page.evaluate("launchLanguages('deu')")
                page.wait_for_function("() => { const heading = document.querySelector('#table_multi th.tb-3'); return heading && heading.title === heading.textContent.trim(); }")
                page.wait_for_function("() => document.querySelector('#table_multi_length select')?.value === '10' && !document.querySelector('#leaderboard_refresh').disabled")
                assert indicators.count() == 2
                assert indicators.first.get_attribute('aria-label') == 'Tracker kürzlich aktiv'
                before_switch = len(mode_reads)
                for mode in ('Invasion', 'Defense', 'Invasion'):
                    page.locator(f'[data-ranking-mode="{mode}"]').click()
                    figures.first.wait_for()
                    assert figures.all_text_contents() == ['25', '346' if mode == 'Invasion' else '366', '24']
                    assert summary.locator('.player-distribution i').last.evaluate('node => node.style.flexGrow') == '0'
                    page.locator('#table_multi tbody tr').first.click()
                    assert card.get_attribute('data-mode') == mode
                    assert card.locator('#leaderboard_player_name').inner_text() == mode
                    assert card.locator('[data-player-stat="draws"]').is_hidden()
                    assert card.locator('.player-distribution i').last.evaluate('node => node.style.flexGrow') == '0'
                    assert panel.evaluate('el => el.scrollWidth <= el.clientWidth')
                    page.keyboard.press('Escape')
                assert len(mode_reads) == before_switch, mode_reads[before_switch:]
                page.close()
                context.unroute_all(behavior='wait')
                context.close()
            browser.close()
        print('Leaderboard pagination works with 5, 10 and 20 rows at desktop and mobile widths.')
    finally:
        subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        server.wait(timeout=10)
