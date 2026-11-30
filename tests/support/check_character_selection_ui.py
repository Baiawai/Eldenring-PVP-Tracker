"""Exercise character-picker states with synthetic data only."""
import os
import base64
import io
import json
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def check_three_visible(browser, width, height):
    """Three cards are visible at once and their content can be scrolled."""
    page = browser.new_page(viewport={'width': width, 'height': height})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        # The application stylesheet adds padding to every h2; the picker
        # title deliberately overrides it.
        page.add_style_tag(content='h2 { padding-top: 30px; }')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            const state = {state:'ready', requires_selection:true, legacy_association_required:true,
                characters:Array.from({length:10}, (_, i) => ({slot_index:i, name:'Personnage ' + (i+1),
                    level:150, starting_class:'vagabond', candidates:[]}))};
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => state}});
        }''')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 10")
        assert page.locator('#character-dialog-title').evaluate("node => getComputedStyle(node).paddingTop") == '0px'
        dialog = page.locator('.character-dialog').bounding_box()
        assert abs(dialog['width'] - width * .9) <= 1, (width, dialog)
        assert abs(dialog['height'] - height * .9) <= 1, (height, dialog)
        assert page.locator('.character-list').evaluate('''node => {
            const container = node.parentElement, style = getComputedStyle(container);
            const width = container.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
            return Math.abs(node.getBoundingClientRect().width - width) <= 1;
        }''')
        assert page.locator('.character-list').evaluate('''node => {
            const parent = node.parentElement, style = getComputedStyle(parent);
            const height = parent.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
            return node.getBoundingClientRect().height >= height - 1;
        }''')
        content = page.locator('.character-dialog-content').bounding_box()
        cards = [page.locator('.character-card').nth(i).bounding_box() for i in range(3)]
        assert content and all(cards), (width, height, content, cards)
        for card in cards:
            assert card['x'] >= content['x'] - 1 and card['x'] + card['width'] <= content['x'] + content['width'] + 1, (width, card, content)
            assert card['y'] >= content['y'] - 1 and card['y'] < content['y'] + content['height'], (height, card, content)
        assert max(card['y'] for card in cards) - min(card['y'] for card in cards) < 1
        assert page.locator('.character-dialog-actions button').last.is_visible()
        assert page.locator('.character-card-detail').first.evaluate("node => parseFloat(getComputedStyle(node).fontSize)") >= 18
        if width == 1280:
            page.screenshot(path=str(Path(tempfile.gettempdir()) / 'tracker-character-picker-three.png'))
    finally:
        page.close()


def check_short_viewport(browser):
    page = browser.new_page(viewport={'width': 320, 'height': 360})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            window.state = {state:'ready',requires_selection:true,legacy_association_required:true,
                legacy_error:'legacy_name_mismatch',characters:[{slot_index:0,name:'Joueur',level:42}]};
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => window.state}});
        }''')
        page.wait_for_selector('.character-card')
        dialog = page.locator('.character-dialog').bounding_box()
        content = page.locator('.character-dialog-content').bounding_box()
        footer = page.locator('.character-dialog-actions').bounding_box()
        assert abs(dialog['width'] - 288) <= 1 and abs(dialog['height'] - 324) <= 1, dialog
        assert content['height'] >= 35, (dialog, content, footer, page.locator('.character-dialog-heading').bounding_box(), page.locator('.character-dialog-status').bounding_box())
        assert footer['y'] + footer['height'] <= dialog['y'] + dialog['height'] + 1, (dialog, footer)
        assert page.locator('.character-dialog-actions button').last.is_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        page.close()


def check_card_stats(browser, width):
    """Tracker summaries show measured values only and cards fill their row."""
    page = browser.new_page(viewport={'width': width, 'height': 800})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            window.lang = 'fra'; window.uiCurrentLanguage = () => window.lang;
            const english = {character_tracker_summary:'Tracker activity',character_tracker_time:'Time used',
                character_ranking_participation:'Leaderboard',character_tracker_fights:'Fights tracked',
                character_tracker_yes:'Yes',character_tracker_no:'No'};
            window.uiT = (key, fallback) => window.lang === 'eng' ? english[key] || fallback : fallback;
            const state = {state:'ready', requires_selection:true, characters:[
                {slot_index:0,name:'Fictif',level:42,seconds_played:7200,ranking_consent:true,tracker_summary:{tracker_seconds:3660,leaderboard:null,combats:15}},
                {slot_index:1,name:'Sans statistiques',level:40,starting_class:'idus_knight',ranking_consent:false,tracker_summary:{tracker_seconds:null,leaderboard:true,combats:null}},
                {slot_index:2,name:'Chiffres invalides',level:41,seconds_played:-1,ranking_consent:null,tracker_summary:{tracker_seconds:-1,leaderboard:true,combats:-1}}
            ]};
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => state}});
        }''')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 3")
        cards = page.locator('.character-card')
        stats = cards.first.locator('.character-card-summary')
        assert stats.is_visible()
        assert 'Chevalier d’Idus' in cards.nth(1).text_content()
        rows = stats.locator('.character-card-summary-row')
        assert rows.count() == 3
        assert rows.nth(0).text_content().startswith('Temps d’utilisation')
        assert rows.nth(1).text_content() == 'ClassementⓘOui'
        ranking_help = rows.nth(1).locator('.character-card-summary-help')
        assert 'Accord propre à ce personnage' in ranking_help.get_attribute('aria-label')
        ranking_help.focus()
        assert ranking_help.evaluate("node => getComputedStyle(node, '::after').visibility") == 'visible'
        assert rows.nth(2).text_content() == 'Combats suivis15'
        tooltip = rows.first.locator('.character-card-summary-help')
        assert 'Les anciennes sessions peuvent être associées' in tooltip.get_attribute('aria-label')
        tooltip.focus()
        assert tooltip.evaluate("node => getComputedStyle(node, '::after').visibility") == 'visible'
        assert '2' in cards.first.locator('.character-card-detail').nth(3).text_content()
        assert cards.nth(1).locator('.character-card-summary-row strong').all_text_contents() == ['Indisponible', 'Non', 'Indisponible']
        assert cards.nth(2).locator('.character-card-summary-row strong').all_text_contents() == ['Indisponible', 'Indisponible', 'Indisponible']
        assert cards.nth(1).locator('.character-card-summary-row').nth(1).locator('.character-card-summary-help').count() == 0
        assert cards.nth(2).locator('.character-card-summary-row').nth(1).locator('.character-card-summary-help').count() == 0
        assert cards.nth(2).locator('.character-card-detail').nth(3).text_content().endswith('Indisponible')
        assert 'Arène' not in stats.text_content() and 'Invasion' not in stats.text_content()
        heights = [cards.nth(i).bounding_box()['height'] for i in range(3)]
        if width > 900:
            assert max(heights) - min(heights) < 1, heights
        assert cards.first.evaluate('node => node.scrollHeight <= node.clientHeight + 1')
        assert rows.first.evaluate('node => parseFloat(getComputedStyle(node).fontSize)') >= 18
        page.evaluate("window.lang='eng'; document.documentElement.lang='en'; document.dispatchEvent(new Event('ui-language-change'))")
        assert cards.first.locator('.character-card-summary-title').text_content() == 'Tracker activity'
        assert cards.first.locator('.character-card-summary-row').nth(1).text_content() == 'LeaderboardⓘYes'
        assert cards.first.locator('.character-card-summary-row').nth(2).text_content() == 'Fights tracked15'
        assert cards.nth(1).locator('.character-card-summary-row').nth(1).text_content() == 'LeaderboardNo'
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(Path(tempfile.gettempdir()) / f'tracker-character-card-stats-{width}.png'))
    finally:
        page.close()


def check_automatic_existing_association(browser):
    """A unique compatible profile is reused; ambiguous choices stay explicit."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            window.selectCalls = [];
            window.state = {state:'ready', account_id:'76561198000000000', snapshot_token:'synthetic',
                requires_selection:true, legacy_association_required:false, characters:[
                    {slot_index:0,name:'Unique',level:40,ranking_consent:true,candidates:[{id:'unique',match:'consistent_unverified'}]},
                    {slot_index:1,name:'Ambigu',level:41,candidates:[{id:'ambiguous',match:'ambiguous'}]},
                    {slot_index:2,name:'Plusieurs',level:42,candidates:[{id:'first',match:'consistent_unverified'},
                                                                         {id:'second',match:'ambiguous'}]}
                ]};
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => structuredClone(window.state),
                select:async value => {window.selectCalls.push(value); return {success:true};}}});
        }''')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 3")
        page.locator('.character-card input').nth(0).check()
        assert page.locator('.character-identity select').count() == 0
        assert page.locator('#character-confirm-identity').count() == 0
        assert page.locator('.character-dialog-submit').is_enabled()
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.selectCalls.length === 1')
        assert page.evaluate('window.selectCalls[0]') == {
            'account_id': '76561198000000000', 'slot_index': 0,
            'existing_id': 'unique', 'confirm_ambiguous': False,
            'associate_legacy': False, 'snapshot_token': 'synthetic'}

        page.evaluate('window.picker.open()')
        page.wait_for_selector('.character-card')
        page.locator('.character-card input').nth(1).check()
        assert page.locator('.character-identity select').is_visible()
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('.character-identity select').select_option('ambiguous')
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('#character-confirm-identity').check()
        assert page.locator('.character-dialog-submit').is_enabled()

        page.locator('.character-card input').nth(2).check()
        assert page.locator('.character-identity select').is_visible()
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('.character-identity select').select_option('first')
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('#character-confirm-identity').check()
        assert page.locator('.character-dialog-submit').is_enabled()

        page.evaluate('''() => {window.state.change_blocked = true; window.picker.open();}''')
        page.wait_for_function("document.querySelector('.character-card input').disabled")
        assert page.locator('.character-dialog-submit').is_disabled()
    finally:
        page.close()


def check_ranking_refresh_on_open(browser):
    """Reopening the picker reflects the latest server-side participation."""
    page = browser.new_page()
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            window.ranking = null;
            window.picker = TrackerCharacterSelection.mount({autoLoad:false, api:{status:async () => ({
                state:'ready', requires_selection:false, characters:[{slot_index:0,name:'Fictif',level:10,
                    ranking_consent:window.ranking, tracker_summary:{leaderboard:null}}]
            })}});
        }''')
        page.evaluate('window.picker.open()')
        row = page.locator('.character-card-summary-row').nth(1)
        assert row.inner_text() == 'Classement\nIndisponible'
        page.locator('.character-dialog-actions button').nth(1).click()
        page.evaluate('window.ranking = true; window.picker.open()')
        page.wait_for_function("document.querySelectorAll('.character-card-summary-row')[1]?.innerText.includes('Oui')")
        assert 'Oui' in row.inner_text()
        page.locator('.character-dialog-actions button').nth(1).click()
        page.evaluate('window.ranking = false; window.picker.open()')
        page.wait_for_function("document.querySelectorAll('.character-card-summary-row')[1]?.innerText.includes('Non')")
        assert 'Non' in row.inner_text()
    finally:
        page.close()


def check_selection_without_ranking_question(browser, width):
    """Choosing a character never grants or asks for leaderboard consent."""
    page = browser.new_page(viewport={'width': width, 'height': 800})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            const character = {slot_index:0, name:'Fictif', level:42, ranking_consent:null,
                candidates:[{id:'already-selected',match:'consistent_unverified'}]};
            window.state = {state:'ready', account_id:'76561198000000000',snapshot_token:'synthetic',
                requires_selection:false, selected:{id:'already-selected',ranking_consent:null},
                characters:[character]};
            window.calls = [];
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => structuredClone(window.state),
                select:async payload => {window.calls.push(payload); return {success:true};}}});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'already-selected'")
        assert page.locator('.character-dialog').is_hidden()
        page.evaluate('window.picker.open()')
        page.wait_for_selector('.character-dialog[open]')
        assert page.locator('.character-card input').is_checked()
        assert page.locator('.character-ranking-consent').count() == 0
        assert page.locator('.character-dialog-submit').is_enabled()
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.calls.length === 1')
        assert page.evaluate("!Object.hasOwn(window.calls[0], 'ranking_consent')")
        assert page.evaluate('window.calls[0].existing_id') == 'already-selected'
        assert page.locator('.character-dialog').is_hidden()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        page.close()


def check_many_character_selection(browser, width, height):
    """Ten characters remain selectable without a ranking prompt."""
    page = browser.new_page(viewport={'width': width, 'height': height})
    try:
        page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
        page.add_style_tag(content=read('static/character-selection.css'))
        page.add_script_tag(content=read('static/character-selection.js'))
        page.evaluate('''() => {
            const chars = Array.from({length:10}, (_, i) => ({slot_index:i, name:'Fictif ' + i,
                level:40+i, ranking_consent:null, candidates:[]}));
            window.state = {state:'ready',account_id:'76561198000000000',snapshot_token:'synthetic',
                requires_selection:true,characters:chars};
            window.calls = [];
            window.picker = TrackerCharacterSelection.mount({api:{status:async () => structuredClone(window.state),
                select:async payload => {window.calls.push(payload); return {success:true};}}});
        }''')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 10")
        page.locator('.character-card input').first.check()
        assert page.locator('.character-card input').first.is_checked()
        assert page.locator('.character-dialog-actions').is_visible()
        assert page.locator('.character-ranking-consent').count() == 0
        assert page.locator('.character-dialog-submit').is_enabled()
        page.keyboard.press('ArrowRight')
        assert page.locator('.character-card input').nth(1).is_checked()
        assert page.locator('.character-card input').nth(1).evaluate('node => node === document.activeElement')
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.calls.length === 1')
        assert page.evaluate('window.calls[0].slot_index') == 1
        assert page.evaluate("!Object.hasOwn(window.calls[0], 'ranking_consent')")
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        page.close()


def check_centered_cards(browser, width):
    """Short lists are centered without changing the usual card width."""
    reference_width = None
    for count in (4, 1, 2, 3, 10):
        page = browser.new_page(viewport={'width': width, 'height': 900})
        try:
            page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
            page.add_style_tag(content=read('static/character-selection.css'))
            page.add_script_tag(content=read('static/character-selection.js'))
            page.evaluate('''count => {
                const characters = Array.from({length:count}, (_, i) => ({slot_index:i,
                    name:'Personnage fictif au nom très long ' + (i+1), level:713,
                    starting_class:'samurai', main_weapon_labels:{eng:'A long example weapon name'}, candidates:[]}));
                TrackerCharacterSelection.mount({api:{status:async () => ({state:'ready', requires_selection:true, characters})}});
            }''', count)
            page.wait_for_function('n => document.querySelectorAll(".character-card").length === n', arg=count)
            bounds = page.locator('.character-list').bounding_box()
            cards = [page.locator('.character-card').nth(i).bounding_box() for i in range(count)]
            assert bounds and all(cards)
            if count == 4:
                reference_width = cards[0]['width']
            assert all(abs(card['width'] - reference_width) < 1 for card in cards), (width, count, cards)
            for card in cards:
                assert card['x'] >= bounds['x'] - 1 and card['x'] + card['width'] <= bounds['x'] + bounds['width'] + 1
            # Hidden tooltip pseudo-elements affect scrollWidth even when
            # invisible; check the actual rendered text fragments instead.
            assert page.locator('.character-card').evaluate_all('''nodes => nodes.every(card => {
                const bounds = card.getBoundingClientRect();
                const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
                while (walker.nextNode()) {
                    const node = walker.currentNode;
                    if (!node.textContent.trim()) continue;
                    const range = document.createRange(); range.selectNodeContents(node);
                    if ([...range.getClientRects()].some(r => r.left < bounds.left - 1 || r.right > bounds.right + 1)) return false;
                }
                return true;
            })'''), (width, count)
            if count < 4:
                rows = {}
                for card in cards:
                    rows.setdefault(round(card['y']), []).append(card)
                for row in rows.values():
                    left = min(card['x'] for card in row)
                    right = max(card['x'] + card['width'] for card in row)
                    assert abs((left + right) / 2 - (bounds['x'] + bounds['width'] / 2)) < 1, (width, count, row, bounds)
            else:
                assert abs(cards[0]['x'] - bounds['x']) < 1, (width, count, cards[0], bounds)
        finally:
            page.close()


def check_explanatory_legend(browser, packs):
    """The translated group explanation wraps and keeps the picker usable."""
    for width, height, lang, rtl in ((1280, 720, 'fr', False), (390, 844, 'fr', False),
                                     (320, 360, 'fr', False), (390, 844, 'ara', True),
                                     (320, 360, 'ara', True)):
        page = browser.new_page(viewport={'width': width, 'height': height})
        try:
            html_lang = 'ar' if rtl else 'fr'
            direction = 'rtl' if rtl else 'ltr'
            page.set_content(f'<!doctype html><html lang="{html_lang}" dir="{direction}"><body><div class="app-header"></div></body></html>')
            page.add_style_tag(content=read('static/character-selection.css'))
            page.add_script_tag(content=read('static/character-selection.js'))
            translation = packs['ara']['modern']['character_select_choose'] if rtl else None
            page.evaluate('''translation => {
                window.uiT = (key, fallback) => key === 'character_select_choose' && translation ? translation : fallback;
                const characters = Array.from({length:3}, (_, i) => ({slot_index:i, name:'Personnage fictif ' + i,
                    level:42, candidates:[]}));
                window.picker = TrackerCharacterSelection.mount({api:{status:async () => ({state:'ready',
                    requires_selection:true, legacy_association_required:false, characters})}});
            }''', translation)
            page.wait_for_function("document.querySelectorAll('.character-card').length === 3")
            legend = page.locator('.character-list legend')
            message = legend.inner_text()
            if rtl:
                assert message == translation
            else:
                assert 'statistique' in message.lower() and 'classement' in message.lower(), message
            assert page.get_by_role('group', name=message, exact=True).count() == 1
            assert legend.evaluate('''n => {
                const r = n.getBoundingClientRect(), c = n.closest('.character-dialog-content').getBoundingClientRect();
                return r.left >= c.left - 1 && r.right <= c.right + 1 && n.scrollWidth <= n.clientWidth + 1;
            }'''), (width, height, lang)
            assert legend.evaluate('''n => [...n.parentElement.querySelectorAll('.character-card')]
                .every(card => card.getBoundingClientRect().top >= n.getBoundingClientRect().bottom - 1)''')
            if width == 1280:
                assert page.locator('.character-card').evaluate_all('''nodes => {
                    const c = nodes[0].closest('.character-dialog-content').getBoundingClientRect();
                    return nodes.every(node => node.getBoundingClientRect().top < c.bottom);
                }''')
            radio = page.locator('.character-card input').first
            radio.scroll_into_view_if_needed()
            radio.focus()
            page.keyboard.press('Space')
            assert radio.is_checked()
            assert page.locator('.character-dialog-submit').is_enabled()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        finally:
            page.close()


def main():
    packs = json.loads(read('application/locales/ui_packs.json'))
    for language, pack in packs.items():
        assert all(pack['modern'].get(key) for key in ('character_tracker_summary', 'character_tracker_time',
                                                      'character_ranking_participation', 'character_tracker_fights',
                                                      'character_tracker_yes', 'character_tracker_no', 'character_tracker_time_hint',
                                                      'character_ranking_participation_hint',
                                                      'character_select_playtime', 'character_select_character',
                                                      'character_select_ranking_question', 'character_select_ranking_help',
                                                      'character_select_ranking_stop', 'character_select_ranking_yes',
                                                      'character_select_ranking_no', 'character_select_ranking_required')), language
    avatar_image = io.BytesIO()
    Image.new('RGB', (16, 9), (90, 80, 65)).save(avatar_image, format='JPEG')
    avatar = base64.b64encode(avatar_image.getvalue()).decode('ascii')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            for width in (390, 1440):
                page = browser.new_page(viewport={'width': width, 'height': 800})
                page.route('http://tracker-ui.test/default-profile-silhouette.png', lambda route: route.fulfill(path=str(ROOT / 'static/default-profile-silhouette.png'), content_type='image/png'))
                page.set_content('<!doctype html><html lang="fr"><head><base href="http://tracker-ui.test/"></head><body><div class="app-header"><ul class="main-menu"><li>Accueil</li></ul></div></body></html>')
                page.add_style_tag(content=read('static/character-selection.css'))
                page.add_script_tag(content=read('static/character-selection.js'))
                # The code is dormant until the integration explicitly mounts it.
                assert page.locator('.character-menu').count() == 0
                page.evaluate('''avatar => {
                    window.selectCalls = []; window.refreshCalls = [];
                    window.fixture = {state:'ready', account_id:'76561198000000000', requires_selection:true,
                      legacy_association_required:true, characters:[
                        {slot_index:0,name:'<img src=x onerror=alert(1)>',level:150,starting_class:'vagabond',main_weapon_labels:{fra:'Arme fictive',eng:'Fictional weapon'},avatar,
                         candidates:[{id:'1c12d988-b39c-49b1-b592-1a06989862a8',match:'ambiguous'}]},
                        {slot_index:2,name:'Personnage fictif',level:40,candidates:[]}
                      ]};
                    window.mockLanguage = 'fra'; window.uiCurrentLanguage = () => window.mockLanguage;
                    window.mockApi = {status:async () => structuredClone(window.fixture),
                        refresh:async id => { window.refreshCalls.push(id); return structuredClone(window.fixture); },
                        select:async value => {
                            if (window.fixture.selectError) {const error = new Error('test'); error.code = window.fixture.selectError; throw error;}
                            window.selectCalls.push(value); return {success:true}; }};
                    window.picker = TrackerCharacterSelection.mount({api:window.mockApi});
                }''', avatar)
                dialog = page.locator('.character-dialog')
                assert dialog.is_visible()
                box = dialog.bounding_box()
                assert abs(box['width'] - width * .9) <= 1, (width, box)
                assert abs(box['height'] - 800 * .9) <= 1, (width, box)
                assert page.locator('.character-card').count() == 2
                if width == 1440:
                    assert page.locator('.character-list').evaluate('''node => {
                        const parent = node.parentElement, style = getComputedStyle(parent);
                        const height = parent.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
                        return node.getBoundingClientRect().height >= height - 1;
                    }''')
                assert page.locator('.character-card-name').first.inner_text() == '<img src=x onerror=alert(1)>'
                assert page.locator('.character-card-name img').count() == 0
                assert page.locator('.character-card-portrait img').count() == 1
                page.wait_for_function("document.querySelector('.character-card-portrait img').naturalWidth === 16")
                assert page.locator('.character-card').first.locator('.character-card-detail').nth(2).locator('strong').inner_text() == 'Arme fictive'
                page.evaluate("window.mockLanguage='tur'; document.dispatchEvent(new Event('ui-language-change'))")
                assert page.locator('.character-card').first.locator('.character-card-detail').nth(2).locator('strong').inner_text() == 'Fictional weapon'
                page.evaluate("window.mockLanguage='fra'; document.dispatchEvent(new Event('ui-language-change'))")
                assert 'default-profile-silhouette.png' in page.locator('.character-card-portrait').nth(1).evaluate('node => getComputedStyle(node).backgroundImage')
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.locator('#character-confirm-legacy').is_disabled()
                # Capture a normal fictitious profile after validating that
                # untrusted names are rendered as text, not markup.
                page.evaluate("window.fixture.characters[0].name='Sami le Sage'; window.picker.open()")
                page.wait_for_function("document.querySelector('.character-card-name').textContent === 'Sami le Sage'")
                assert page.locator('.character-dialog-content').evaluate('node => node.scrollTop') == 0
                assert page.locator('.character-legacy-help').is_visible()
                assert page.locator('.character-card').first.is_visible()
                # The first enabled radio gets a visible focus indicator even
                # when confirmation controls and submit are disabled.
                page.locator('.character-card input').first.focus()
                assert page.locator('.character-card input').first.evaluate("node => node.matches(':focus-visible')")
                assert page.locator('.character-card input').first.evaluate("node => getComputedStyle(node).outlineStyle") != 'none'
                assert dialog.evaluate('node => node.scrollTop') == 0
                assert page.locator('.character-dialog-heading').bounding_box()['y'] >= dialog.bounding_box()['y']
                page.screenshot(path=str(Path(tempfile.gettempdir()) / f'tracker-character-picker-initial-{width}.png'))
                page.locator('.character-card input').first.check()
                assert page.locator('.character-identity select').is_visible()
                assert page.locator('.character-dialog-submit').is_disabled()
                page.locator('.character-identity select').select_option('1c12d988-b39c-49b1-b592-1a06989862a8')
                assert page.locator('.character-dialog-submit').is_disabled()
                page.locator('#character-confirm-identity').check()
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.evaluate('window.selectCalls.length') == 0
                page.locator('#character-confirm-legacy').check()
                assert page.locator('.character-dialog-submit').is_enabled()
                # Language updates do not silently reset confirmation state.
                page.evaluate("document.dispatchEvent(new Event('ui-language-change'))")
                assert page.locator('#character-confirm-legacy').is_checked()
                assert page.locator('#character-confirm-identity').is_checked()
                assert page.locator('.character-dialog-submit').is_enabled()
                page.locator('.character-dialog-content').evaluate('node => { node.scrollTop = 0; }')
                page.screenshot(path=str(Path(tempfile.gettempdir()) / f'tracker-character-picker-{width}.png'))
                for code, message in (
                    ('legacy_name_mismatch', 'Le pseudo du profil existant ne correspond pas à ce personnage. Choisissez le personnage correspondant.'),
                    ('legacy_name_missing', 'Impossible d’associer les anciennes données : aucun pseudo vérifiable n’est disponible.'),
                    ('legacy_profile_unreadable', 'Impossible de vérifier les données du profil existant. Aucune association n’a été effectuée.'),
                ):
                    page.evaluate('(code) => { window.fixture.selectError = code; }', code)
                    page.locator('.character-dialog-submit').click()
                    assert page.locator('.character-dialog-status').inner_text() == message
                    assert dialog.is_visible()
                    assert page.evaluate('window.selectCalls.length') == 0
                page.evaluate('delete window.fixture.selectError')
                # All mutation controls remain disabled while the server is
                # processing a selection, including the close action.
                page.evaluate('''() => {
                    const original = window.mockApi.select;
                    window.mockApi.select = value => new Promise(resolve => {window.finishSelection = () => resolve(original(value));});
                }''')
                page.locator('.character-dialog-submit').click()
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.locator('.character-dialog-actions button').first.is_disabled()
                assert page.locator('.character-dialog-actions button').nth(1).is_disabled()
                assert page.locator('.character-card input').first.is_disabled()
                assert page.locator('#character-confirm-legacy').is_disabled()
                page.evaluate('window.finishSelection()')
                page.wait_for_function("!document.querySelector('.character-dialog').open")
                assert not dialog.is_visible()
                assert page.evaluate('window.selectCalls') == [{
                    'account_id': '76561198000000000', 'slot_index': 0,
                    'existing_id': '1c12d988-b39c-49b1-b592-1a06989862a8',
                    'confirm_ambiguous': True, 'associate_legacy': True,
                }]
                page.locator('.character-menu-trigger').click()
                assert page.locator('.character-dialog').is_visible()
                page.wait_for_function("!document.querySelector('.character-dialog-actions button:nth-child(2)').disabled")
                page.keyboard.press('Escape')
                assert page.locator('.character-dialog').is_hidden()
                assert page.evaluate("document.activeElement.matches('.character-menu-trigger')")
                page.evaluate("window.fixture={state:'account_selection_required',accounts:['76561198000000001','76561198000000002'],requires_selection:true}")
                page.evaluate('window.picker.open()')
                page.wait_for_selector('.character-account select')
                assert page.locator('.character-dialog-actions button').first.is_disabled()
                page.locator('.character-account select').select_option('76561198000000002')
                assert page.locator('.character-dialog-actions button').first.is_enabled()
                page.locator('.character-dialog-actions button').first.click()
                page.wait_for_function('window.refreshCalls.length === 1')
                assert page.evaluate('window.refreshCalls[0]') == '76561198000000002'
                page.evaluate("window.fixture={state:'ready',active_combat:true,characters:[{slot_index:1,name:'A',level:5}]}")
                page.evaluate('window.picker.open()')
                page.wait_for_selector('.character-card')
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.locator('.character-card input').is_disabled()
                assert 'suivi' in page.locator('.character-dialog-status').inner_text()
                page.evaluate("window.fixture={state:'unsupported_save',requires_selection:true}")
                page.evaluate('window.picker.open()')
                page.wait_for_function("document.querySelector('.character-dialog-status').textContent.includes('ne peut pas')")
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.evaluate('window.selectCalls.length') == 1
                # Ten occupied slots are browsed vertically, with the action
                # buttons kept in view and each card portrait above its name.
                page.evaluate('''() => {
                    window.fixture = {state:'ready',requires_selection:true,legacy_association_required:true,characters:
                        Array.from({length:10}, (_, i) => ({slot_index:i,name:'Personnage ' + i,level:100 + i,
                            avatar:i === 0 ? 'not-base64!' : i === 1 ? 'AA==' : ''}))};
                    window.picker.open();
                }''')
                page.wait_for_function("document.querySelectorAll('.character-card').length === 10")
                page.wait_for_function("document.querySelectorAll('.character-card-portrait img').length === 0")
                assert page.locator('.character-dialog-content').evaluate('node => node.scrollHeight > node.clientHeight')
                assert page.locator('.character-card').first.evaluate("node => node.querySelector('.character-card-portrait').getBoundingClientRect().bottom <= node.querySelector('.character-card-name').getBoundingClientRect().top")
                page.locator('.character-dialog-content').evaluate('node => { node.scrollTop = node.scrollHeight; }')
                assert page.locator('.character-card').last.is_visible()
                assert page.locator('.character-dialog-submit').is_visible()
                assert page.locator('.character-card').last.evaluate("node => {const a=node.getBoundingClientRect(), b=node.closest('.character-dialog-content').getBoundingClientRect(); return a.top < b.bottom && a.bottom > b.top;}")
                page.locator('.character-card input').last.check()
                assert page.locator('.character-card input').last.is_checked()
                assert page.locator('.character-dialog-content').evaluate('node => node.scrollTop > 0')
                assert page.locator('#character-confirm-legacy').evaluate('''node => {
                    const last = document.querySelector('.character-card:last-child').getBoundingClientRect();
                    return node.closest('.character-confirm').getBoundingClientRect().top >= last.bottom;
                }''')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                # An already migrated but incompatible profile must explain
                # the problem immediately, while keeping choices accessible.
                for code, message in (
                    ('legacy_name_mismatch', 'Le pseudo du profil existant ne correspond pas à ce personnage. Choisissez le personnage correspondant.'),
                    ('legacy_name_missing', 'Impossible d’associer les anciennes données : aucun pseudo vérifiable n’est disponible.'),
                    ('legacy_profile_unreadable', 'Impossible de vérifier les données du profil existant. Aucune association n’a été effectuée.'),
                ):
                    page.evaluate('''code => {
                        window.fixture = {state:'ready', requires_selection:true, legacy_error:code,
                            characters:[{slot_index:2, name:'Personnage fictif', level:40, candidates:[]}]};
                    }''', code)
                    page.evaluate('window.picker.open()')
                    assert page.locator('.character-dialog-status').inner_text() == message
                    assert page.locator('.character-card').count() == 1
                    page.locator('.character-card input').check()
                    assert page.locator('.character-dialog-submit').is_enabled()
                # The startup copy can still be running when the page opens.
                # Poll it a bounded number of times until the result is ready.
                page.evaluate('''() => {
                    window.statusCalls = 0;
                    window.mockApi.status = async () => ++window.statusCalls < 3
                        ? {state:'loading',requires_selection:true}
                        : {state:'ready',requires_selection:true,characters:[{slot_index:0,name:'Fictif'}]};
                    window.picker.open();
                }''')
                page.wait_for_function("document.querySelector('.character-dialog-status').textContent.includes('Lecture')")
                assert page.locator('.character-dialog-actions button').first.is_disabled()
                page.wait_for_selector('.character-card')
                assert page.evaluate('window.statusCalls') == 3
                assert page.locator('.character-dialog-submit').is_disabled()
                page.close()
            for viewport in ((1280, 720), (1366, 768), (1024, 768)):
                check_three_visible(browser, *viewport)
            check_short_viewport(browser)
            for width in (1280, 390):
                check_card_stats(browser, width)
            for width in (1280, 800, 390):
                check_centered_cards(browser, width)
            for width in (1280, 390):
                check_selection_without_ranking_question(browser, width)
            for viewport in ((1280, 720), (390, 844), (320, 360)):
                check_many_character_selection(browser, *viewport)
            check_explanatory_legend(browser, packs)
            check_ranking_refresh_on_open(browser)
            check_automatic_existing_association(browser)
            page = browser.new_page()
            page.set_content('<!doctype html><html lang="fr"><body data-store-build="false"><div class="app-header"></div></body></html>')
            page.evaluate('''() => {
                window.fetch = async () => ({ok:true,json:async () => ({state:'ready',selected:{starting_class:'samurai'},requires_selection:false,characters:[]})});
            }''')
            # Production templates and older cached templates both use the
            # explicit script attribute to request one automatic mount.
            page.evaluate('''source => {
                const script = document.createElement('script');
                script.dataset.characterSelection = 'true'; script.textContent = source;
                document.body.append(script);
            }''', read('static/character-selection.js'))
            page.wait_for_function("window.trackerCharacterPicker && window.trackerSelectedCharacter && window.trackerSelectedCharacter.starting_class === 'samurai'")
            assert page.locator('.character-menu').count() == 1
            page.close()
            print('Character selection UI: synthetic state, identity confirmation and responsive layout verified.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
