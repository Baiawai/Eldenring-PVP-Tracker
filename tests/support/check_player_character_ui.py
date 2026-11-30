"""Check scoped player pages with synthetic browser responses, not user data."""
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
html = re.sub(r'<script\b[^>]*>.*?</script>', '', (root / 'templates/index.html').read_text(encoding='utf-8'), flags=re.S | re.I)
state = {'selected':'first'}
calls = []

def player(name):
    return {'name':name, 'total':1, 'victories':1, 'defeats':0, 'draws':0, 'sightings':0,
            'roles':['opponent'], 'relations':['opponent'], 'last_seen':'2026-01-01',
            'history':[{'kind':'steam','date':'2026-01-01 12:00:00','mode':'Invasion','outcome':'opponent_left'},
                       {'kind':'steam','date':'2026-01-01 11:55:00','mode':'Invasion','outcome':None}],
            'capture_refs':[], 'categories':[], 'favourite':False}

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    page = browser.new_page(viewport={'width':1000, 'height':750})
    def serve(route):
        url = urlparse(route.request.url)
        query = parse_qs(url.query)
        if url.path == '/':
            route.fulfill(content_type='text/html', body=html)
        elif url.path == '/players/categories':
            calls.append(('categories', query))
            route.fulfill(json={'categories':[{'id':'friend','builtin':True,'color':'#69c37b'},
                                              {'id':'custom','name':'Custom','builtin':False,'color':'#aabbcc'}],
                                'counts':{}, 'multi_category':True})
        elif url.path == '/players':
            calls.append(('players', query))
            name = 'Unassigned' if query.get('scope') == ['unassigned'] else ('Alpha' if state['selected'] == 'first' else 'Beta')
            route.fulfill(json={'request':'success','players':[player(name)], 'snapshot':name, 'next_offset':1,
                                'has_more':False, 'filtered_count':1, 'count':1, 'victories':1,
                                'defeats':0, 'unnamed_captures':0, 'has_summoning':False,
                                'has_steam':False, 'exact_match':False})
        elif url.path == '/players/preferences':
            calls.append(('preference', route.request.post_data_json, query))
            route.fulfill(json={'request':'success'})
        else:
            route.abort()
    page.route('**/*', serve)
    page.goto('http://tracker.test/')
    page.locator('.sprit').evaluate_all('(nodes) => nodes.forEach(node => node.remove())')
    for filename in ('style.css', 'selects.css', 'players.css', 'app-typography.css'):
        page.add_style_tag(path=str(root / 'static' / filename))
    page.add_script_tag(path=str(root / 'static/jquery.js'))
    page.evaluate('''() => {
        window.scope = 'current';
        window.trackerDataScope = {get:() => window.scope};
        window.trackerSelectedCharacter = {id:'first'};
        window.uiSetStatus = () => {}; window.appendIpCountry = () => {};
    }''')
    page.add_script_tag(path=str(root / 'static/ui-i18n.js'))
    page.add_script_tag(path=str(root / 'static/country.js'))
    page.add_script_tag(path=str(root / 'static/players.js'))
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Alpha'")

    # Filter controls move into an accessible drawer, but keep the original
    # query semantics, immediate updates and current selections when closed.
    toggle = page.locator('.players-filter-toggle')
    drawer = page.locator('#players-filter-dialog')
    toggle.click()
    assert drawer.is_visible() and toggle.get_attribute('aria-expanded') == 'true'
    assert page.evaluate("document.activeElement.matches('.players-filter-dialog-close')")
    assert 'immédiatement' in drawer.locator('.players-filter-dialog-hint').inner_text()
    with page.expect_request(lambda request: '/players?' in request.url and 'filter=opponent' in request.url):
        drawer.locator('[data-filter="opponent"]').click()
    with page.expect_request(lambda request: '/players?' in request.url and 'category=custom' in request.url):
        drawer.locator('.players-category-filter select').select_option('custom')
    assert toggle.locator('.players-filter-count').inner_text() == '2'
    page.keyboard.press('Escape')
    page.wait_for_function("!document.querySelector('#players-filter-dialog').open && document.activeElement.matches('.players-filter-toggle')")
    toggle.click()
    assert drawer.locator('[data-filter="opponent"]').get_attribute('aria-pressed') == 'true'
    assert drawer.locator('.players-category-filter select').input_value() == 'custom'
    drawer.locator('[data-filter="all"]').click()
    drawer.locator('.players-category-filter select').select_option('')
    assert toggle.locator('.players-filter-count').is_hidden()
    drawer.locator('.players-filter-dialog-close').click()
    page.wait_for_function("!document.querySelector('#players-filter-dialog').open")

    page.locator('#players_list .player-card').evaluate('(card) => { card.open = true; }')
    rows = page.locator('#players_list .player-match')
    assert rows.nth(0).locator('.player-outcome').inner_text().startswith('Adversaires partis')
    assert page.locator('#players_list .tracker-info-button').count() == 0
    assert 'Joueur Steam rencontré' in rows.nth(1).inner_text()
    page.locator('#players_list .player-favourite').click()
    page.wait_for_function("document.querySelector('#players_list .player-favourite')?.getAttribute('aria-pressed') === 'true'")
    assert any(call[0] == 'preference' and call[1]['character_id'] == 'first' for call in calls)
    page.evaluate("window.scope='unassigned'; window.dispatchEvent(new Event('tracker-data-scope-change'))")
    page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Unassigned'")
    assert page.locator('.player-category-toggle').is_hidden()
    assert page.locator('#players_list .player-favourite').is_disabled()
    assert page.locator('.player-category-remove').count() == 0
    assert any(call[0] == 'players' and call[1].get('scope') == ['unassigned'] for call in calls)
    state['selected'] = 'second'
    page.evaluate("window.scope='current'; window.dispatchEvent(new Event('tracker-data-scope-change')); window.dispatchEvent(new CustomEvent('tracker-character-selection',{detail:{id:'second'}}))")
    page.wait_for_function("document.querySelector('#players_list .player-name')?.textContent === 'Beta'")
    assert not page.locator('#players_list .player-favourite').is_disabled()
    page.locator('#players_list .player-favourite').click()
    page.wait_for_function("document.querySelector('#players_list .player-favourite')?.getAttribute('aria-pressed') === 'true'")
    assert any(call[0] == 'preference' and call[1]['character_id'] == 'second' for call in calls)
    # Resolve the older character's delayed response after a newer response;
    # only the selected character may remain visible.
    page.evaluate('''() => {
        const original = window.fetch; let count = 0;
        window.fetch = function(url, options) {
            if (typeof url !== 'string' || !url.startsWith('/players?')) return original.apply(this, arguments);
            const n = ++count;
            const name = n === 1 ? 'Stale Alpha' : 'Beta';
            const payload = {request:'success',players:[{name,total:1,victories:1,defeats:0,draws:0,sightings:0,
                roles:['opponent'],relations:['opponent'],last_seen:'2026',history:[],capture_refs:[],categories:[],favourite:false}],
                snapshot:name,next_offset:1,has_more:false,filtered_count:1,count:1,victories:1,defeats:0,
                unnamed_captures:0,has_summoning:false,has_steam:false,exact_match:false};
            return new Promise(resolve => setTimeout(() => resolve(new Response(JSON.stringify(payload),
                {status:200,headers:{'Content-Type':'application/json'}})), n === 1 ? 600 : 20));
        };
        window.dispatchEvent(new CustomEvent('tracker-character-selection',{detail:{id:'old-choice'}}));
        setTimeout(() => window.dispatchEvent(new CustomEvent('tracker-character-selection',{detail:{id:'second'}})), 100);
        setTimeout(() => { window.fetch = original; }, 1000);
    }''')
    page.wait_for_timeout(1200)
    assert page.locator('#players_list .player-name').inner_text() == 'Beta'

    # Membership is resolved asynchronously. The automatic tag is visible and
    # filterable but never becomes a user-editable category or preference.
    page.evaluate('''() => {
        const originalFetch = window.fetch;
        const originalTimeout = window.setTimeout;
        window.setTimeout = (fn, delay, ...args) => originalTimeout(fn, delay === 10000 ? 80 : delay, ...args);
        window.trackerFixture = {ready:false, disabled:false, stale:false, revision:1, categoryReads:0, watchReads:0, preference:null};
        window.fetch = function(url, options) {
            if (typeof url !== 'string') return originalFetch.apply(this, arguments);
            const fixture = window.trackerFixture;
            const json = value => Promise.resolve(new Response(JSON.stringify(value), {status:200, headers:{'Content-Type':'application/json'}}));
            if (url.startsWith('/players/categories?')) {
                fixture.categoryReads++;
                if (new URL(url, location.href).searchParams.get('watch_tracker_members') === '1') fixture.watchReads++;
                return json({categories:[
                    {id:'tracker_user',builtin:true,automatic:true,color:'#c9a96b'},
                    {id:'friend',builtin:true,automatic:false,color:'#69c37b'}],
                    counts:{tracker_user:fixture.ready || fixture.stale ? 1 : 0, friend:20},multi_category:true,
                    tracker_user_pending:!fixture.ready && !fixture.disabled,tracker_user_complete:fixture.ready,
                    tracker_user_available:fixture.ready,
                    tracker_user_revision:fixture.revision});
            }
            if (url.startsWith('/players?')) {
                const players = Array.from({length:20},(_,index) => ({
                    name:'Player '+index,total:1,victories:1,defeats:0,draws:0,sightings:0,
                    roles:['opponent'],relations:['opponent'],last_seen:'2026-01-01',history:[],capture_refs:[],
                    categories:index === 0 && fixture.ready ? ['friend','tracker_user'] : ['friend'],favourite:false,
                    steam:{id:String(76561198000000000n + BigInt(index)),mode:'Arena'}}));
                const selected = new URL(url, location.href).searchParams.get('category');
                const visible = selected === 'tracker_user' ? players.filter(player => player.categories.includes('tracker_user')) : players;
                return json({request:'success',players:visible,snapshot:'synthetic',next_offset:visible.length,has_more:false,
                    filtered_count:visible.length,count:20,victories:20,defeats:0,unnamed_captures:0,
                    has_summoning:false,has_steam:true,exact_match:false,countries:[],
                    tracker_user_pending:!fixture.ready && !fixture.disabled,tracker_user_complete:fixture.ready,
                    tracker_user_available:fixture.ready,
                    tracker_user_revision:fixture.revision});
            }
            if (url.startsWith('/players/preferences?')) {
                fixture.preference=JSON.parse(options.body); return json({request:'success'});
            }
            return originalFetch.apply(this, arguments);
        };
    }''')
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 20")
    tag = page.locator('.player-category-tag[data-category-id="tracker_user"]')
    assert 'Utilisateur du tracker' in tag.inner_text()
    assert tag.locator('.player-category-count').inner_text() == 'Vérification…'
    assert tag.get_attribute('title') == 'Vérification…'
    assert tag.get_attribute('aria-busy') == 'true'
    page.set_viewport_size({'width':390, 'height':844})
    assert tag.evaluate('(el) => el.getBoundingClientRect().right <= window.innerWidth')
    page.set_viewport_size({'width':1000, 'height':750})
    assert page.locator('.player-category-remove[data-category-id="tracker_user"]').count() == 0
    page.locator('.players-filter-toggle').click()
    page.locator('.players-category-filter select').select_option('friend')
    page.locator('.players-filter-dialog-close').click()
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 20")
    third = page.locator('#players_list .player-card').nth(2)
    third.evaluate('(card) => { card.open = true; }')
    assert third.locator('.player-category-option input[value="tracker_user"]').count() == 0
    page.locator('.player-category-tag[data-category-id="friend"]').focus()
    page.evaluate("document.querySelector('.players-list-scroll').scrollTop=200")
    before_scroll = page.locator('.players-list-scroll').evaluate('(el) => el.scrollTop')
    page.evaluate('window.trackerFixture.ready = true; window.trackerFixture.revision = 2')
    page.wait_for_function("document.querySelector('#players_list .player-custom-category')?.textContent === 'Utilisateur du tracker'")
    assert page.locator('.players-category-filter select').input_value() == 'friend'
    assert page.evaluate('window.trackerFixture.watchReads') > 0
    assert page.evaluate("document.activeElement.matches('.player-category-tag[data-category-id=friend]')")
    assert page.locator('#players_list .player-card').nth(2).evaluate('(card) => card.open')
    assert abs(page.locator('.players-list-scroll').evaluate('(el) => el.scrollTop') - before_scroll) <= 1
    first = page.locator('#players_list .player-card').first
    first.locator('.player-favourite').evaluate('(el) => el.click()')
    page.wait_for_function('window.trackerFixture.preference !== null')
    assert 'tracker_user' not in page.evaluate('window.trackerFixture.preference.categories')
    assert first.locator('.player-custom-category').count() == 2

    # Keep the lookup lease alive while a card remains focused, without
    # replacing the card or applying the incoming revision mid-interaction.
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.evaluate('window.trackerFixture.ready = false; window.trackerFixture.revision = 3; window.trackerFixture.watchReads = 0')
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 20")
    focused = page.locator('#players_list .player-card').first
    focused.evaluate('(card) => { card.open = true; window.focusedTrackerCard = card; }')
    focused.locator('.player-favourite').focus()
    page.wait_for_function('window.trackerFixture.watchReads >= 2')
    assert page.evaluate("document.activeElement.matches('.player-favourite') && window.focusedTrackerCard === document.querySelector('#players_list .player-card')")
    observed_reads = page.evaluate('window.trackerFixture.watchReads')
    page.evaluate('window.trackerFixture.ready = true; window.trackerFixture.revision = 4')
    page.wait_for_function('(previous) => window.trackerFixture.watchReads > previous', arg=observed_reads)
    assert page.evaluate("document.activeElement.matches('.player-favourite') && window.focusedTrackerCard === document.querySelector('#players_list .player-card')")
    assert focused.locator('.player-custom-category').count() == 1
    page.evaluate('document.activeElement.blur()')
    page.wait_for_function("document.querySelector('#players_list .player-custom-category')?.textContent === 'Utilisateur du tracker'")
    assert page.locator('#players_list .player-card').first.evaluate('(card) => card.open')

    # A server that cannot complete a lookup must not leave an endless poll.
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.evaluate('window.trackerFixture.ready = false; window.trackerFixture.revision = 5; window.trackerFixture.categoryReads = 0')
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 20")
    page.locator('#players_list .player-favourite').first.focus()
    page.wait_for_timeout(1800)
    reads = page.evaluate('window.trackerFixture.categoryReads')
    page.wait_for_timeout(500)
    assert page.evaluate('window.trackerFixture.categoryReads') == reads and reads <= 15, reads
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_timeout(300)
    assert page.evaluate('window.trackerFixture.categoryReads') == reads
    page.evaluate('window.trackerFixture.disabled = true; window.trackerFixture.stale = true; window.trackerFixture.categoryReads = 0')
    page.locator('#menu_button_players').evaluate('(el) => el.click()')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 20")
    assert page.locator('.player-category-tag[data-category-id="tracker_user"] .player-category-count').inner_text() == '–'
    reads = page.evaluate('window.trackerFixture.categoryReads')
    page.wait_for_timeout(400)
    assert page.evaluate('window.trackerFixture.categoryReads') == reads
    page.locator('.players-filter-toggle').click()
    page.locator('.players-category-filter select').select_option('tracker_user')
    page.wait_for_function("document.querySelector('#players_list .players-empty')?.textContent === 'Indisponible'")
    page.evaluate('window.trackerFixture.disabled = false; window.trackerFixture.stale = false; window.trackerFixture.revision = 6')
    page.locator('.players-category-filter select').select_option('')
    page.locator('.players-category-filter select').select_option('tracker_user')
    page.wait_for_function("document.querySelector('#players_list .players-empty')?.textContent === 'Vérification…'")
    page.locator('.players-filter-dialog-close').click()
    page.evaluate('window.trackerFixture.ready = true; window.trackerFixture.revision = 7')
    page.wait_for_function("document.querySelectorAll('#players_list .player-card').length === 1")
    assert page.locator('#players_list .player-custom-category').first.inner_text() == 'Utilisateur du tracker'
    print('Player scope switches, read-only controls and character-bound writes: OK')
    browser.close()
