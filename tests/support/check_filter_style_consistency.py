"""Compare the two filter drawers with the application's actual styles and synthetic data."""
import mimetypes
from pathlib import Path
import re
from urllib.parse import unquote, urlparse
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (ROOT / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
html = re.sub(r"\{\{\s*url_for\('static', filename='([^']+)'\)\s*\}\}", r'/static/\1', html).replace('lang="{{lang}}"', 'lang="fr"')


def serve(route):
    url = urlparse(route.request.url)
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
        route.fulfill(json={'categories': [], 'counts': {}, 'multi_category': True})
    elif url.path == '/players':
        route.fulfill(json={'request': 'success', 'players': [], 'snapshot': 'synthetic', 'next_offset': 0,
                            'has_more': False, 'filtered_count': 0, 'count': 0, 'victories': 0, 'defeats': 0,
                            'unnamed_captures': 0, 'has_summoning': False, 'has_steam': False, 'countries': ['FR', 'US']})
    elif url.path == '/detection-history':
        route.fulfill(json={'request': 'success', 'events': [], 'has_more': False})
    elif url.path == '/history-storage':
        route.fulfill(json={'history': {'bytes': 0, 'estimated': False, 'events': 0}, 'archives': [], 'monitor_running': False})
    else:
        route.abort()


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width': 1440, 'height': 1000}, locale='fr-FR')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
    page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
    page.evaluate("document.body.classList.remove('profile-sidebar-open'); document.querySelector('.app-header').style.opacity = 1; document.querySelector('.sidebar-toggle').hidden = true")
    for script in ('jquery.js', 'ui-packs.js', 'country.js'):
        page.add_script_tag(url='http://tracker.test/static/' + script)
    page.evaluate('''() => {
        window.uiCurrentLanguage = () => 'fra';
        window.uiT = (key, fallback) => window.ELDEN_UI_PACKS.fra?.modern?.[key] || fallback;
        window.uiSetStatus = (node, key, fallback) => { if (node) node.textContent = fallback || ''; };
        window.trackerDataScope = {get: () => 'current'};
        window.trackerSelectedCharacter = {id:'first'};
    }''')
    for script in ('players.js', 'history.js'):
        page.add_script_tag(url='http://tracker.test/static/' + script)
    page.evaluate('document.fonts.ready')

    props = ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'color', 'backgroundColor', 'backgroundImage',
             'borderTopWidth', 'borderTopStyle', 'borderTopColor', 'borderRadius', 'boxSizing', 'minHeight',
             'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft']
    def style(selector):
        return page.locator(selector).evaluate('(node, keys) => { const s = getComputedStyle(node); return Object.fromEntries(keys.map(k => [k, s[k]])); }', props)

    def snapshot(panel):
        page.evaluate("""panel => {
            document.querySelector('#players_panel').hidden = panel !== 'players';
            document.querySelector('#history_panel').hidden = panel !== 'history';
        }""", panel)
        trigger = '#players_panel .players-filter-toggle' if panel == 'players' else '#history_panel .history-filter-toggle'
        page.locator(trigger).hover()
        page.wait_for_timeout(500)
        trigger_hover = style(trigger)
        trigger_hover_match = page.locator(trigger).evaluate("node => node.matches(':hover')")
        page.locator(trigger).click()
        drawer = '#players-filter-dialog' if panel == 'players' else '#history-filter-dialog'
        page.locator(drawer).wait_for(state='visible')
        if panel == 'players':
            controls = {'trigger':trigger, 'search':'#players_search', 'select':'#players_sort',
                        'category':'#players-filter-dialog .players-category-filter select',
                        'country':'#players-filter-dialog .country-filter > summary',
                        'reset':'#players-filter-dialog .players-filter-reset', 'close':'#players-filter-dialog .players-filter-dialog-close',
                        'label':'#players-filter-dialog .players-search > span'}
        else:
            controls = {'trigger':trigger, 'search':'#history_search', 'select':'#history_mode',
                        'category':'#history_type_filter', 'reset':'#history-filter-dialog .history-filter-reset',
                        'close':'#history-filter-dialog .history-filter-dialog-close', 'label':'#history-filter-dialog label[for=history_search]'}
        page.mouse.move(2, 2)
        page.wait_for_timeout(500)
        values = {name:style(selector) for name, selector in controls.items()}
        values['alignment'] = page.locator(trigger).evaluate('''node => {
            const toolbar=node.closest('.players-directory-toolbar, .history-toolbar');
            const b=node.getBoundingClientRect(), t=toolbar.getBoundingClientRect(), s=getComputedStyle(toolbar);
            return {height:b.height, right:t.right - parseFloat(s.paddingRight) - b.right, width:b.width, toolbar:t.width};
        }''')
        assert page.locator(drawer).evaluate('node => node.scrollWidth <= node.clientWidth + 1')
        page.keyboard.press('Tab')
        page.locator(controls['close']).focus()
        values['close_focus'] = page.locator(controls['close']).evaluate("node => {const s=getComputedStyle(node); return {visible:node.matches(':focus-visible'), outlineStyle:s.outlineStyle, textDecorationLine:s.textDecorationLine};}")
        page.locator(controls['search']).focus()
        values['focus'] = page.locator(controls['search']).evaluate("node => {const s=getComputedStyle(node); return {visible:node.matches(':focus-visible'), outlineStyle:s.outlineStyle, outlineColor:s.outlineColor, outlineWidth:s.outlineWidth, outlineOffset:s.outlineOffset};}")
        page.mouse.move(2, 2)
        page.locator(controls['select']).hover()
        page.wait_for_timeout(500)
        values['hover'] = style(controls['select'])
        values['hover_match'] = page.locator(controls['select']).evaluate("node => node.matches(':hover')")
        values['trigger_hover'] = trigger_hover
        values['trigger_hover_match'] = trigger_hover_match
        for name in ('search', 'reset'):
            page.locator(controls[name]).hover()
            page.wait_for_timeout(500)
            values[name + '_hover'] = style(controls[name])
        if panel == 'players':
            page.locator(controls['country']).hover()
            page.wait_for_timeout(500)
            values['country_hover'] = style(controls['country'])
        page.locator(controls['close']).click()
        return values

    for width in (1440, 390):
        page.set_viewport_size({'width':width, 'height':844})
        players = snapshot('players')
        history = snapshot('history')
        for name in ('trigger', 'search', 'select', 'category', 'reset', 'close', 'label',
                     'trigger_hover', 'search_hover', 'reset_hover', 'hover'):
            assert players[name] == history[name], (width, name, players[name], history[name])
        assert players['country'] == history['select'], (width, 'country')
        assert players['country_hover'] == history['hover'], (width, 'country hover')
        assert players['focus'] == history['focus'] and players['focus']['visible']
        assert players['focus']['outlineStyle'] == 'solid'
        assert players['close_focus'] == history['close_focus'] and players['close_focus']['visible']
        assert players['close_focus']['outlineStyle'] == 'none'
        assert 'underline' in players['close_focus']['textDecorationLine']
        assert players['hover_match'] and history['hover_match']
        assert players['trigger_hover_match'] and history['trigger_hover_match']
        for alignment in (players['alignment'], history['alignment']):
            assert abs(alignment['right']) <= 1, (width, alignment)
        assert players['alignment']['height'] == history['alignment']['height']
        assert players['alignment']['width'] == history['alignment']['width']
        assert players['close']['backgroundImage'] == 'none'
        assert players['close']['backgroundColor'] == 'rgba(0, 0, 0, 0)'
        assert players['close']['borderTopWidth'] == '0px'
    assert not errors, errors
    print('Filter styles: consistency, hover, focus, layout and responsive states OK.')
    browser.close()
