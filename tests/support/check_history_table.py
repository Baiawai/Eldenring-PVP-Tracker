"""History table, responsive layout and interaction checks with synthetic events."""
import mimetypes
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from application.history_summary import HistorySummary
OUT = Path(os.environ['TEMP']) / 'tracker-history-redesign'
OUT.mkdir(exist_ok=True)
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (ROOT / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
html = re.sub(r"\{\{\s*url_for\('static', filename='([^']+)'\)\s*\}\}", r'/static/\1', html)
examples = [
    ('Arena', 'detection', 'Vous remportez la victoire contre Chevalier des cendres !\nTime: 01:42', {'opponent': 'Chevalier des cendres', 'outcome': 'victory'}),
    ('Invasion', 'detection', 'Un adversaire a envahi votre monde.', {}),
    ('Arena', 'steam_encounter', 'Rencontre Steam', {'name': 'Lame de lune', 'id': '76561198000000001', 'outcome': 'victory', 'country_code': 'CN'}),
    ('Arena', 'detection', 'Vous avez perdu contre Veilleur du colisée.\nTime: 02:16', {'opponent': 'Veilleur du colisée', 'outcome': 'defeat'}),
    ('System', 'monitor_start', 'Suivi démarré', {}),
    ('Arena', 'detection', 'Le combat s’achève par une égalité avec Voyageur.\nTime: 03:00', {'opponent': 'Voyageur', 'outcome': 'draw'}),
    ('Arena', 'detection', 'Vous remportez la victoire contre Ancien joueur !\nTime: 00:50', {}),
    ('Arena', 'detection', 'Vous remportez la victoire contre victoire !\nTime: 00:30', {'opponent': 'victoire', 'outcome': 'victory'}),
]
events = [dict(id=90-i, date=f'2026-11-30 20:{59-i//2:02}:00', mode=item[0], kind=item[1], message=item[2], metadata=item[3])
          for i, item in ((i, examples[i % len(examples)]) for i in range(90))]
# Return notices from old histories remain stored in the game language. The
# optional server key is a display-only classification, never a text rewrite.
for index, key, original in (
    (8, 'tracking_return_world', 'Returning to your world'),
    (9, 'tracking_host_objective_return', 'The Host of Fingers has accomplished their objective.\nReturning to your world.'),
    (10, 'tracking_host_objective_far_return', 'The Host of Fingers accomplished their objective in a distant location.\nReturning to your world.'),
    (11, '__proto__', 'Joueur arbitraire : texte conservé !'),
):
    events[index].update(mode='Invasion', kind='detection', message=original, metadata={}, return_notice_key=key)
state = {'fail': False, 'hold': False}
held = []
calls = []

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width': 1440, 'height': 1000}, locale='fr-FR')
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
        elif url.path == '/detection-history':
            calls.append(query)
            if state['fail']:
                state['fail'] = False
                route.fulfill(status=503, body='Unavailable')
                return
            before = int(query.get('before', ['0'])[0])
            mode = query.get('mode', ['all'])[0]
            event_type = query.get('type', ['all'])[0]
            text = query.get('q', [''])[0].casefold()
            from_date = query.get('from_date', [''])[0]
            to_date = query.get('to_date', [''])[0]
            def matches(e):
                kind = e['kind']
                return ((mode == 'all' or e['mode'] == mode)
                        and (event_type == 'all' or kind == event_type or kind.startswith(event_type + '_'))
                        and (not from_date or e['date'][:10] >= from_date)
                        and (not to_date or e['date'][:10] <= to_date)
                        and (not text or text in (e['message'] + ' ' + str(e['metadata'])).casefold()))
            filtered = [e for e in events if matches(e)]
            selected = [e for e in filtered if not before or e['id'] < before]
            payload = {'events': selected[:30], 'has_more': len(selected) > 30}
            if query.get('summary') == ['1']:
                summary = HistorySummary()
                for event in filtered:
                    summary.add(event['id'], event['date'], event['mode'], event['kind'].split('_')[0])
                payload['summary'] = summary.result()
            if state['hold']:
                state['hold'] = False
                held.append((route, payload))
            else:
                route.fulfill(json=payload)
        elif url.path == '/history-storage':
            route.fulfill(json={'history': {'bytes': 0, 'estimated': False, 'events': len(events)}, 'archives': [], 'monitor_running': False})
        else:
            route.abort()

    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
    page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
    page.evaluate("document.body.classList.remove('profile-sidebar-open'); document.querySelector('.app-header').style.opacity = 1; document.querySelector('.sidebar-toggle').hidden = true")
    page.add_script_tag(url='http://tracker.test/static/ui-packs.js')
    page.evaluate('''() => {
        window.language = 'fra';
        window.uiCurrentLanguage = () => window.language;
        window.uiT = (key, fallback) => window.ELDEN_UI_PACKS[window.language]?.modern?.[key] || fallback;
        window.uiSetStatus = (node, key, fallback) => { if (node) node.textContent = fallback || ''; };
        window.openEncounteredPlayer = (...args) => { window.openedPlayer = args; };
        window.appendIpCountry = (node, code) => { node.textContent = code === 'CN' ? 'Chine' : code; };
    }''')
    page.add_script_tag(url='http://tracker.test/static/history.js')
    page.locator('#menu_button_history').evaluate('(node) => node.click()')
    page.wait_for_function("document.querySelectorAll('#history_list .history-entry').length === 30")
    page.evaluate('document.fonts.ready')
    page.wait_for_timeout(750)
    page.screenshot(path=str(OUT / 'history-desktop.png'))
    assert 'pvp-history.png' in page.locator('.history-header').evaluate('el => getComputedStyle(el).backgroundImage')
    assert page.locator('#history_list table thead th[scope=col]').all_text_contents() == ['Date', 'Événement', 'Catégorie', 'Type', 'Résultat', 'Joueur']
    assert page.locator('#history_list tbody tr.history-entry').count() == 30
    assert calls == [{'mode':['all'], 'summary':['1']}]
    assert page.locator('.history-ring').inner_text() == '90'
    assert page.locator('#history_count').inner_text() == '90 événements'
    assert page.locator('.history-metrics strong').all_text_contents() == ['69', '10', '11']
    assert page.locator('.history-legend button:visible strong').all_text_contents() == ['64', '15', '11']
    assert page.locator('.history-bar').count() == 9
    assert page.locator('.history-axis span').all_text_contents() == ['20:15', '20:59']
    # Reach an unloaded event with one cursor request, without fetching the middle pages.
    page.locator('.history-bar').first.click()
    page.wait_for_function("document.activeElement.dataset.historyId === '10'")
    assert calls[-1]['before'] == ['11'] and 'summary' not in calls[-1]
    assert page.locator('.history-ring').inner_text() == '90'
    assert page.locator('#history_list .history-entry').count() == 10
    page.locator('.history-jump button').click()
    page.wait_for_function("document.querySelector('.history-entry')?.dataset.historyId === '90'")
    assert page.locator('.history-jump').is_hidden()
    # The legend changes the existing category filter. The quick reset clears it.
    page.locator('.history-legend [data-mode="Invasion"]').click()
    page.wait_for_function("document.querySelector('.history-ring').textContent === '15'")
    assert calls[-1]['mode'] == ['Invasion']
    assert page.locator('#history_mode').input_value() == 'Invasion'
    assert page.locator('.history-legend [aria-pressed=true]').inner_text().startswith('Invasions')
    assert page.locator('.history-applied').is_visible()
    page.locator('.history-applied button').click()
    page.wait_for_function("document.querySelector('.history-ring').textContent === '90'")
    assert calls[-1]['mode'] == ['all'] and page.locator('.history-applied').is_hidden()
    assert page.locator('#history_list tr.history-entry').first.locator('td').count() == 6
    assert page.locator('#history_list [data-history-id="90"] .history-message').inner_text() == 'Vous remportez la victoire !\nDurée de votre duel : 01:42'
    assert page.locator('#history_list [data-history-id="90"] .history-result').inner_text() == 'Victoire'
    assert page.locator('#history_list [data-history-id="90"] .history-player').inner_text() == 'Chevalier des cendres'
    assert page.locator('#history_list [data-history-id="88"] .history-message').inner_text() == 'Joueur Steam rencontré\nChine'
    assert page.locator('#history_list [data-history-id="88"] .history-result').inner_text() == 'Victoire'
    assert page.locator('#history_list [data-history-id="88"] .history-player').inner_text() == 'Lame de lune'
    assert page.locator('#history_list [data-history-id="84"] .history-message').inner_text() == 'Vous remportez la victoire contre Ancien joueur !\nDurée de votre duel : 00:50'
    assert page.locator('#history_list [data-history-id="84"] .history-result').inner_text() == '—'
    assert page.locator('#history_list [data-history-id="84"] .history-player').inner_text() == '—'
    assert page.locator('#history_list [data-history-id="83"] .history-message .encounter-player-link').count() == 0
    assert page.locator('#history_list [data-history-id="89"] .history-message').inner_text() == 'Un adversaire a envahi votre monde.'
    assert page.locator('#history_list [data-history-id="82"] .history-message').inner_text() == 'Retour dans votre monde…'
    assert page.locator('#history_list [data-history-id="81"] .history-message').inner_text() == 'L’Hôte des Doigts a accompli son objectif. Retour dans votre monde.'
    assert page.locator('#history_list [data-history-id="80"] .history-message').inner_text() == 'L’Hôte des Doigts a accompli son objectif à distance. Retour dans votre monde.'
    assert page.locator('#history_list [data-history-id="79"] .history-message').inner_text() == 'Joueur arbitraire : texte conservé !'
    for language in page.evaluate('Object.keys(window.ELDEN_UI_PACKS)'):
        page.evaluate("code => { window.language = code; document.dispatchEvent(new Event('ui-language-change')); }", language)
        for ident, key in ((82, 'tracking_return_world'), (81, 'tracking_host_objective_return'), (80, 'tracking_host_objective_far_return')):
            expected = page.evaluate('([code, key]) => window.ELDEN_UI_PACKS[code].modern[key]', [language, key])
            assert page.locator(f'#history_list [data-history-id="{ident}"] .history-message').inner_text() == expected
        assert page.locator('#history_list [data-history-id="79"] .history-message').inner_text() == 'Joueur arbitraire : texte conservé !'
    page.evaluate("window.language = 'fra'; document.dispatchEvent(new Event('ui-language-change'))")
    page.locator('#history_list .encounter-player-link').first.click()
    assert page.evaluate('window.openedPlayer[0]') == 'Chevalier des cendres'
    page.evaluate("window.firstHistoryRow = document.querySelector('.history-entry')")
    page.evaluate("window.historyFocusedLink = document.activeElement")
    page.locator('#history_list').evaluate('(node) => node.scrollTop = node.scrollHeight')
    page.wait_for_function("document.querySelectorAll('#history_list .history-entry').length >= 60")
    assert page.evaluate("window.firstHistoryRow === document.querySelector('.history-entry')")
    assert page.evaluate("window.historyFocusedLink === document.activeElement")
    assert page.locator('.history-ring').inner_text() == '90'
    assert sum(map(int, page.locator('.history-legend button:visible strong').all_text_contents())) == 90
    assert page.locator('.history-axis span').all_text_contents() == ['20:15', '20:59']
    assert page.locator('#history_list thead').evaluate('(node) => Math.abs(node.getBoundingClientRect().top - node.closest(".history-list").getBoundingClientRect().top) < 3')
    # Select a five-minute interval with the keyboard. Its most recent entry
    # should receive focus below the sticky table heading, without another fetch.
    calls_before_jump = len(calls)
    page.locator('.history-bar').last.focus()
    page.keyboard.press('ArrowLeft')
    assert '20:50' in page.locator('.history-readout').inner_text()
    page.keyboard.press('Enter')
    assert page.evaluate("document.activeElement.dataset.historyId === '80'")
    assert page.locator('.history-entry:focus').evaluate("""row => {
        const top = row.getBoundingClientRect().top;
        const header = row.closest('table').tHead.getBoundingClientRect();
        return top >= header.bottom - 1 && top < innerHeight;
    }""")
    assert not any('before' in query for query in calls[calls_before_jump:])
    # Drawer opens from the toolbar, traps focus as a modal and restores it on close.
    toggle = page.locator('.history-filter-toggle')
    dialog = page.locator('#history-filter-dialog')
    assert toggle.is_visible() and not dialog.is_visible()
    toggle.click()
    assert dialog.is_visible() and toggle.get_attribute('aria-expanded') == 'true'
    assert page.locator('.history-filter-dialog-close').evaluate('(node) => document.activeElement === node')
    assert dialog.locator('.players-filter-dialog-actions').count() == 0
    close = dialog.locator('.history-filter-dialog-close')
    close.hover()
    assert close.evaluate("node => { const s = getComputedStyle(node); return s.backgroundImage === 'none' && s.backgroundColor === 'rgba(0, 0, 0, 0)' && s.borderTopWidth === '0px'; }")
    page.mouse.click(10, 500)
    assert not dialog.is_visible()
    assert toggle.evaluate('(node) => document.activeElement === node')
    toggle.click()
    # The filters are sent to the server, including when loading later pages.
    page.locator('#history_type_filter').select_option('steam')
    page.wait_for_function("document.querySelector('#history_list .history-entry')?.textContent.includes('Rencontre Steam')")
    assert calls[-1]['type'] == ['steam']
    assert toggle.locator('.players-filter-count').inner_text() == '1'
    assert page.locator('#history_list tbody tr').first.locator('td').nth(4).inner_text() == 'Victoire'
    assert page.locator('#history_list tbody tr').first.locator('td').nth(5).inner_text() == 'Lame de lune'
    page.locator('#history_search').fill('Lame')
    page.wait_for_function("document.querySelector('#history_list').getAttribute('aria-busy') === 'false'")
    page.wait_for_timeout(500)
    assert calls[-1]['q'] == ['Lame'] and calls[-1]['type'] == ['steam']
    page.locator('#history_from_date').fill('2026-11-30')
    page.locator('#history_to_date').fill('2026-11-30')
    page.wait_for_timeout(200)
    assert calls[-1]['from_date'] == ['2026-11-30'] and calls[-1]['to_date'] == ['2026-11-30']
    page.locator('#history_from_date').fill('2026-12-01')
    assert 'date de début' in page.locator('.history-filter-status').inner_text()
    assert page.locator('#history_from_date').get_attribute('aria-invalid') == 'true'
    page.locator('.history-filter-reset').click()
    page.wait_for_function("document.querySelectorAll('#history_list .history-entry').length === 30")
    assert page.locator('#history_search').input_value() == ''
    assert page.locator('#history_type_filter').input_value() == 'all'
    assert toggle.locator('.players-filter-count').is_hidden()
    page.locator('#history_mode').select_option('Unknown')
    page.wait_for_function("document.querySelector('#history_list .history-empty') !== null")
    assert page.locator('.history-overview').is_hidden() and page.locator('.history-metrics').is_hidden()
    assert not page.locator('.history-bar').count()
    assert page.locator('#history_list tbody td.history-empty').get_attribute('colspan') == '6'
    page.screenshot(path=str(OUT / 'history-empty.png'))
    state['fail'] = True
    page.locator('#history_mode').select_option('Defense')
    page.wait_for_function("document.querySelector('#history_list .history-empty')?.textContent.includes('Impossible')")
    assert page.locator('#history_list thead th').count() == 6
    state['hold'] = True
    page.locator('#history_mode').select_option('all')
    page.wait_for_function("document.querySelector('#history_list').getAttribute('aria-busy') === 'true'")
    page.wait_for_timeout(100)
    assert held
    assert 'Chargement' in page.locator('#history_list .history-empty').inner_text()
    route, payload = held.pop()
    route.fulfill(json=payload)
    page.wait_for_function("document.querySelector('#history_list').getAttribute('aria-busy') === 'false'")
    page.keyboard.press('Escape')
    assert not dialog.is_visible() and toggle.get_attribute('aria-expanded') == 'false'
    assert toggle.evaluate('(node) => document.activeElement === node')
    page.evaluate("window.language = 'eng'; document.dispatchEvent(new Event('ui-language-change'))")
    for index, key in ((82, 'tracking_return_world'), (81, 'tracking_host_objective_return'), (80, 'tracking_host_objective_far_return')):
        assert page.locator(f'#history_list [data-history-id="{index}"] .history-message').inner_text() == page.evaluate('(key) => window.ELDEN_UI_PACKS.eng.modern[key]', key)
    assert page.locator('#history_list [data-history-id="79"] .history-message').inner_text() == 'Joueur arbitraire : texte conservé !'
    assert page.locator('#history_list thead th').all_text_contents() == ['Date', 'Event', 'Category', 'Type', 'Result', 'Player']
    assert page.locator('.history-metrics span').first.inner_text() == 'Detections'
    assert page.locator('.history-bar').first.get_attribute('aria-label').startswith('Show these events')
    assert page.locator('#history_list [data-history-id="90"] .history-message').inner_text().startswith(page.evaluate("window.ELDEN_UI_PACKS.eng.backend[10]"))
    assert 'Chevalier des cendres' not in page.locator('#history_list [data-history-id="90"] .history-message').inner_text()
    assert page.locator('#history_list [data-history-id="88"] .history-message').inner_text().startswith(page.evaluate("window.ELDEN_UI_PACKS.eng.modern.steam_history_encounter"))
    page.evaluate("window.language = 'fra'; document.dispatchEvent(new Event('ui-language-change'))")
    for width in (1024, 390):
        page.set_viewport_size({'width': width, 'height': 844})
        page.wait_for_timeout(750)  # Let the existing app drawer width transition settle.
        page.locator('#history_panel').evaluate('(node) => node.scrollTop = 0')
        page.screenshot(path=str(OUT / f'history-{width}.png'))
        assert page.locator('#history_panel').evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
        assert toggle.is_visible()
        assert page.locator('#history_list td.history-message').first.evaluate('(node) => parseFloat(getComputedStyle(node).fontSize) >= 18')
    toggle.click()
    assert dialog.is_visible()
    page.screenshot(path=str(OUT / 'history-drawer-mobile.png'))
    page.locator('#history_mode').focus()
    assert page.locator('#history_mode').evaluate('(node) => getComputedStyle(node).outlineStyle !== "none"')
    page.locator('.history-filter-dialog-close').click()
    assert not dialog.is_visible()
    assert page.locator('#history_list').evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
    assert page.locator('.history-entry').first.evaluate("""row => {
        const [date, message, category, type, result, player] = [...row.cells].map(cell => cell.getBoundingClientRect());
        return category.bottom <= type.top && date.bottom <= message.top &&
            message.bottom <= player.top && result.right <= player.left;
    }""")
    # Leaving the page also dismisses the modal drawer.
    toggle.click()
    assert dialog.is_visible()
    page.locator('#menu_button_players').evaluate('(node) => node.click()')
    assert not dialog.is_visible()
    page.locator('#menu_button_history').evaluate('(node) => node.click()')
    page.wait_for_function("document.querySelectorAll('#history_list .history-entry').length === 30")
    # A running server may still serve the previous template until restarted.
    page.reload()
    page.evaluate('''() => {
        for (const selector of ['.history-footer', '.history-toolbar', '.history-journal']) {
            const wrapper = document.querySelector(selector);
            wrapper.replaceWith(...wrapper.childNodes);
        }
        const list = document.querySelector('#history_list');
        list.removeAttribute('role');
        list.setAttribute('aria-live', 'polite');
        document.querySelector('.sprit').remove();
        document.querySelector('#profile_sidebar').style.display = 'none';
        window.appendIpCountry = (node, code) => { node.textContent = code === 'CN' ? 'Chine' : code; };
    }''')
    page.add_script_tag(url='http://tracker.test/static/history.js')
    page.locator('#menu_button_history').evaluate('(node) => node.click()')
    page.wait_for_function("document.querySelectorAll('#history_list tbody .history-entry').length === 30")
    assert page.locator('.history-filter-dialog #history_mode').count() == 1
    assert page.locator('.history-filter-dialog #history_search').count() == 1
    assert page.locator('.history-journal .history-toolbar .history-filter-toggle').count() == 1
    assert page.locator('.history-overview .history-ring').inner_text() == '90'
    assert page.locator('.history-journal .history-footer #history_more').count() == 1
    assert page.locator('#history_list thead th').all_text_contents() == ['Date', 'Événement', 'Catégorie', 'Type', 'Résultat', 'Joueur']
    # Crossing midnight must preserve the dates and the quiet minutes.
    events[:] = events[:3]
    events[0]['date'] = events[1]['date'] = '2026-12-01 00:00:00'
    events[2]['date'] = '2026-11-30 23:56:00'
    page.locator('#history_mode').dispatch_event('change')
    page.wait_for_function("document.querySelector('.history-ring').textContent === '3'")
    assert page.locator('.history-scale span').all_text_contents() == ['2', '0']
    assert page.locator('.history-axis span').all_text_contents() == ['30/11/2026 · 23:56', '01/12/2026 · 00:00']
    assert page.locator('.history-gap').count() == 3
    assert page.locator('.history-bar').count() == 2
    page.locator('.history-bar').first.click()
    assert page.evaluate("document.activeElement.dataset.historyId === '88'")
    assert not errors, errors
    browser.close()

print('History table: layout, paging, focus, links, translations, loading/error/empty and responsive states OK.')
print('Previews:', OUT)
