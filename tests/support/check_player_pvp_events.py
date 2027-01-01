"""Synthetic browser test for personal event rows and history pagination."""
import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '',
              (ROOT / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
html = re.sub(r"\{\{\s*url_for\('static', filename='([^']+)'\)\s*\}\}", r'/static/\1', html)
steam_id = '76561198000000001'
first_event = {
    'kind': 'participant_event', 'date': '2026-12-03 12:00:00', 'mode': 'Ally',
    'event_type': 'death', 'outcome': 'victory', 'participant_role': 'ally',
    'subject_role': 'invader', 'subject_name': 'Enemy <script>invalid()</script>',
    'subject_is_reporter': False, 'host_name': None, 'host_is_reporter': True,
    'duration_seconds': 42, 'reporter_outcome': 'defeat',
}
neutral_event = {**first_event, 'outcome': 'neutral', 'mode': 'Invasion',
                 'subject_name': None, 'host_is_reporter': False, 'duration_seconds': None,
                 'reporter_outcome': None}
legacy_event = {'kind': 'steam', 'date': '2026-12-03 11:58:00', 'mode': 'Defense',
                'outcome': 'victory', 'outcome_perspective': 'tracker'}
unclassified_event = {**legacy_event, 'outcome': 'abandon'}
first_history = [first_event, neutral_event, legacy_event, unclassified_event] + [first_event] * 16
more_history = [{**first_event, 'mode': 'Hunter', 'participant_role': 'hunter',
                 'outcome': 'defeat', 'subject_role': 'hunter', 'subject_is_reporter': True,
                 'subject_name': None, 'reporter_outcome': None}] * 3
player = {'name': 'Synthetic player', 'total': 0, 'victories': 0, 'defeats': 0,
          'draws': 0, 'sightings': 0, 'roles': ['steam', 'ally'], 'relations': ['ally'],
          'last_seen': '2026-12-03 12:00:00', 'history': first_history,
          'history_has_more': True, 'history_total': 23, 'capture_refs': [],
          'activity_modes': {'Ally': 17, 'Invasion': 1, 'Defense': 2, 'Hunter': 3},
          'recent_results': [],
          'categories': [], 'favourite': False,
          'steam': {'id': steam_id, 'name': 'Synthetic player', 'mode': 'Defense',
                    'avatar_available': False, 'country_code': None,
                    'game_names': ['Chevalier lunaire', '<script>ignored()</script>']}}
requests = []

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width': 1400, 'height': 1000}, locale='fr-FR')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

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
            route.fulfill(json={'categories': [], 'counts': {}, 'multi_category': True, 'category_colors': True})
        elif url.path == '/players':
            route.fulfill(json={'players': [player], 'snapshot': 'synthetic', 'next_offset': 1,
                                'has_more': False, 'filtered_count': 1, 'count': 1,
                                'victories': 0, 'defeats': 0, 'unnamed_captures': 0,
                                'has_summoning': False, 'has_steam': True, 'countries': []})
        elif url.path == f'/players/steam/{steam_id}/history':
            query = parse_qs(url.query)
            requests.append(query)
            route.fulfill(json={'history': more_history, 'next_offset': 23, 'has_more': False})
        elif url.path == '/players/steam-avatar/request':
            route.fulfill(json={'state': 'unavailable'})
        else:
            route.abort()

    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate('(node) => node.remove()')
    page.locator('#profile_sidebar').evaluate('(node) => node.style.display = "none"')
    page.evaluate('document.body.classList.remove("profile-sidebar-open"); document.querySelector(".app-header").style.opacity = 1')
    page.evaluate('''() => {
        window.uiCurrentLanguage = () => 'fra';
        window.uiT = (key, fallback) => fallback;
        window.uiSetStatus = () => {};
    }''')
    page.add_script_tag(url='http://tracker.test/static/jquery.js')
    page.add_script_tag(url='http://tracker.test/static/country.js')
    page.add_script_tag(url='http://tracker.test/static/players.js')
    page.locator('#menu_button_players').evaluate('(node) => node.click()')
    try:
        page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 1", timeout=5000)
    except Exception:
        raise AssertionError(f'Page did not load synthetic player: errors={errors!r}; '
                             f'text={page.locator("#players_list").inner_text()!r}')
    card = page.locator('#players_list .player-card').first
    aliases = card.locator('.player-game-names')
    assert 'Pseudos en jeu possibles' in aliases.inner_text()
    assert 'Chevalier lunaire' in aliases.inner_text()
    assert '<script>ignored()</script>' in aliases.inner_text()
    assert aliases.locator('script').count() == 0
    page.set_viewport_size({'width': 390, 'height': 850})
    assert aliases.evaluate('(node) => node.scrollWidth <= node.clientWidth')
    page.set_viewport_size({'width': 1400, 'height': 1000})
    card.locator(':scope > summary').evaluate('(node) => node.click()')
    assert not card.locator('.encounter-rate').count()
    assert card.locator('.encounter-modes strong').all_text_contents() == ['17', '1', '2', '3']
    assert not requests
    assert card.locator('.encounter-modes [data-mode="Hunter"] i').evaluate('el => Math.abs(parseFloat(el.style.width) - 300/23) < 0.001')
    first = card.locator('.player-match').first
    assert 'Victoire' in first.inner_text()
    assert 'Envahisseur mort' in first.inner_text()
    assert 'Enemy <script>invalid()</script>' in first.inner_text()
    assert 'Résultat du tracker : Défaite' in first.inner_text()
    assert 'Allié de l’hôte' in first.inner_text()
    assert '42 s' in first.inner_text()
    assert card.locator('.player-match script').count() == 0
    assert 'Joueur inconnu' in card.locator('.player-match').nth(1).inner_text()
    assert 'Résultat du tracker : Victoire' in card.locator('.player-match').nth(2).inner_text()
    assert 'Résultat du tracker : Combat non classé' in card.locator('.player-match').nth(3).inner_text()
    card.locator('.player-history-more').click()
    page.wait_for_function("document.querySelectorAll('#players_list .player-match').length === 23")
    assert card.locator('.player-history-more').count() == 0
    assert card.locator('.encounter-modes strong').all_text_contents() == ['17', '1', '2', '3']
    assert 'Chasseur' in card.locator('.player-match').last.inner_text()
    assert requests == [{'snapshot': ['synthetic'], 'offset': ['20'], 'scope': ['current']}]
    assert not errors, errors

    translations = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
    page.evaluate('''translations => {
        window.uiCurrentLanguage = () => 'eng';
        window.uiT = (key, fallback) => translations[key] || fallback;
        document.dispatchEvent(new Event('ui-language-change'));
    }''', translations['eng']['modern'])
    card = page.locator('#players_list .player-card').first
    card.locator(':scope > summary').evaluate('(node) => node.click()')
    assert 'Unclassified fight' in card.locator('.player-match').nth(3).inner_text()
    assert not errors, errors
    browser.close()

print('Player PvP event rendering and paginated history OK.')
