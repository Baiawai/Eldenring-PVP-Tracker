"""Exercise the character picker with synthetic state; no running tracker is used."""
import base64
import io
import json
import os
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def page_for(browser, width=1280, height=800, rtl=False):
    page = browser.new_page(viewport={'width': width, 'height': height})
    page.route('http://tracker-ui.test/default-profile-silhouette.png', lambda route: route.fulfill(
        path=str(ROOT / 'static/default-profile-silhouette.png'), content_type='image/png'))
    page.route('http://tracker-ui.test/Colesseum.jpg', lambda route: route.fulfill(
        path=str(ROOT / 'static/Colesseum.jpg'), content_type='image/jpeg'))
    page.route('http://tracker-ui.test/pvp-*.png', lambda route: route.fulfill(
        path=ROOT / 'static' / Path(route.request.url).name, content_type='image/png'))
    page.set_content('<!doctype html><html lang="%s" dir="%s"><head><base href="http://tracker-ui.test/"></head><body><div class="app-header"></div></body></html>' %
                     ('ar' if rtl else 'fr', 'rtl' if rtl else 'ltr'))
    page.add_style_tag(content='h2 { padding-top: 30px; }')
    page.add_style_tag(content=read('static/character-selection.css'))
    if rtl:
        page.add_script_tag(content=read('static/ui-packs.js'))
        page.evaluate("window.uiT = (key, fallback) => window.ELDEN_UI_PACKS.ara.modern[key] || fallback")
    page.add_script_tag(content=read('static/character-selection.js'))
    return page


def check_layout_and_preview(browser, width, height, rtl=False):
    page = page_for(browser, width, height, rtl)
    try:
        page.evaluate('''() => {
            window.selectCalls = [];
            const stats = n => ({Arena:{victory:n,defeat:2,egality:1},
                                  Invasion:{victory:3,defeat:4,egality:0},
                                  Defense:{victory:5,defeat:6,egality:0}});
            window.state = {state:'ready', account_id:'76561198000000000', snapshot_token:'fixture',
                requires_selection:false, selected:{id:'profile-0'},
                characters:Array.from({length:10}, (_,i) => ({slot_index:i,
                    name:'Personnage ' + i,
                    level:100+i, starting_class:'vagabond', seconds_played:3600,
                    candidates:[{id:'profile-'+i,match:'consistent_unverified'}], stats:stats(i+1)}))};
            window.picker = TrackerCharacterSelection.mount({api:{
                status:async () => structuredClone(window.state),
                select:async payload => {window.selectCalls.push(payload); return {success:true};}
            }});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile-0'")
        page.evaluate('window.picker.open()')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 10")
        dialog = page.locator('.character-dialog')
        assert dialog.is_visible()
        assert page.locator('#character-dialog-title').evaluate("n => getComputedStyle(n).paddingTop") == '0px'
        assert page.locator('.character-card input').first.is_checked()
        assert page.locator('.character-card-active').count() == 1
        assert page.locator('.character-detail-active').count() == 1
        assert page.locator('.character-detail-name').inner_text() == 'Personnage 0'
        header = page.locator('.character-detail-header')
        background = 'node => getComputedStyle(node).backgroundImage'
        assert 'pvp-phantoms.png' in header.evaluate(background)
        if not rtl:
            assert page.locator('.character-pvp-value').all_inner_texts() == ['9', '12', '1']
        assert page.locator('.character-dialog-status').inner_text() == ''
        assert page.locator('.character-dialog-submit').is_visible()
        assert page.locator('.character-card-rate').count() == 10
        assert page.locator('.character-pvp-mode').count() == 3
        for selector in ('.character-dialog-content', '.character-list', '.character-detail', '.character-pvp-stats'):
            assert page.locator(selector).evaluate('n => n.scrollWidth <= n.clientWidth + 1'), (width, rtl, selector)
        # The list has no visible heading but retains a localized accessible name.
        list_name = (page.evaluate("window.ELDEN_UI_PACKS.ara.modern.character_select_character")
                     if rtl else 'Personnage')
        assert page.get_by_role('group', name=list_name, exact=True).count() == 1
        assert page.locator('.character-list > legend:visible').count() == 0
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        # The selection diamond must not cover the avatar in either writing direction.
        assert page.locator('.character-card').first.evaluate('''card => {
            const marker = card.querySelector('input').getBoundingClientRect();
            const avatar = card.querySelector('.character-card-portrait').getBoundingClientRect();
            return marker.right <= avatar.left || avatar.right <= marker.left ||
                   marker.bottom <= avatar.top || avatar.bottom <= marker.top;
        }'''), ('selection marker overlaps the portrait', width, rtl)
        if width == 390 and not rtl:
            page.screenshot(path=str(Path(tempfile.gettempdir()) / 'tracker-character-picker-mobile.png'))
            page.locator('.character-dialog-content').evaluate('n => {n.scrollTop = n.scrollHeight;}')
            page.screenshot(path=str(Path(tempfile.gettempdir()) / 'tracker-character-picker-mobile-stats.png'))
            page.locator('.character-dialog-content').evaluate('n => {n.scrollTop = 0;}')
        if width >= 1000:
            left = page.locator('.character-list').bounding_box()
            detail = page.locator('.character-detail').bounding_box()
            assert left and detail and left['x'] + left['width'] <= detail['x'] + 2, (left, detail)
            cards = [page.locator('.character-card').nth(i).bounding_box() for i in range(3)]
            assert cards[0]['y'] < cards[1]['y'] < cards[2]['y'], cards
        page.evaluate('''() => {window.state.characters[1].name='<img src=x onerror=alert(1)>';
                                 return window.picker.open();}''')
        page.locator('.character-card input').nth(1).check()
        assert page.locator('.character-detail-name').inner_text() == '<img src=x onerror=alert(1)>'
        assert 'Colesseum.jpg' in header.evaluate(background)
        assert page.locator('.character-detail-name img').count() == 0
        if not rtl:
            assert page.locator('.character-pvp-value').all_inner_texts() == ['10', '12', '1']
        assert page.locator('.character-card-active').count() == 1
        assert page.locator('.character-detail-active').count() == 0
        assert page.evaluate('window.selectCalls.length') == 0
        # Unknown data must never be shown as zero or as another profile's data.
        page.evaluate('''() => {window.state.characters[2].stats = null; return window.picker.open();}''')
        page.wait_for_function("document.querySelectorAll('.character-card').length === 10")
        page.locator('.character-card input').nth(2).check()
        assert 'pvp-ambush.png' in header.evaluate(background)
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
        assert page.evaluate('window.selectCalls.length') == 0
        assert page.locator('.character-list').evaluate('n => n.scrollHeight > n.clientHeight')
        page.locator('.character-card input').last.check()
        assert page.locator('.character-detail-name').inner_text() == 'Personnage 9'
        assert page.locator('.character-list').evaluate('n => n.scrollTop > 0')
        assert page.locator('.character-dialog-submit').is_visible()
        page.locator('.character-card input').first.check()
        page.locator('.character-card input').first.focus()
        page.keyboard.press('ArrowDown')
        assert page.locator('.character-card input').nth(1).is_checked()
        assert page.locator('.character-card input').nth(1).evaluate('n => n === document.activeElement')
        assert page.evaluate('window.selectCalls.length') == 0
        if width == 1280 and not rtl:
            page.screenshot(path=str(Path(tempfile.gettempdir()) / 'tracker-character-picker-preview.png'))
    finally:
        page.close()


def check_character_help(browser, width, height, rtl=False):
    page = page_for(browser, width, height, rtl)
    try:
        page.evaluate('''() => {
            window.state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                requires_selection:false,selected:{id:'profile'},characters:[
                    {slot_index:0,name:'Personnage',level:42,candidates:[{id:'profile',match:'consistent_unverified'}]}
                ]};
            window.picker=TrackerCharacterSelection.mount({api:{status:async()=>structuredClone(window.state)}});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile'")
        page.evaluate('window.picker.open()')
        dialog = page.locator('.character-dialog')
        button = page.locator('.character-dialog-help-button')
        panel = page.locator('#character-dialog-help')
        assert dialog.is_visible() and button.is_visible()
        assert button.get_attribute('aria-controls') == 'character-dialog-help'
        assert button.get_attribute('aria-expanded') == 'false' and panel.is_hidden()
        assert button.get_attribute('aria-label')

        # A keyboard user can open and dismiss the help without closing the picker.
        button.focus()
        page.keyboard.press('Enter')
        assert panel.is_visible() and button.get_attribute('aria-expanded') == 'true'
        if not rtl:
            text = panel.inner_text().casefold()
            assert 'en haut à droite' in text and 'actualiser les personnages' in text
            assert 'anciens scores' in text and 'même personnage' in text
            if (width, height) in ((1280, 720), (390, 844)):
                suffix = 'desktop' if width == 1280 else 'mobile'
                page.screenshot(path=str(Path(tempfile.gettempdir()) / ('tracker-character-help-' + suffix + '.png')))
        page.keyboard.press('Tab')
        assert panel.evaluate('node => node === document.activeElement')
        if (width, height) in ((320, 360), (390, 260)):
            assert panel.evaluate('node => node.scrollHeight > node.clientHeight')
            page.keyboard.press('End')
            page.wait_for_function("document.querySelector('#character-dialog-help').scrollTop > 0")
            page.wait_for_function('''() => {
                const panel=document.querySelector('#character-dialog-help');
                return panel.querySelector('p:last-child').getBoundingClientRect().bottom
                    <= panel.getBoundingClientRect().bottom + 1;
            }''')
        page.keyboard.press('Escape')
        assert panel.is_hidden() and dialog.is_visible()
        assert button.get_attribute('aria-expanded') == 'false'
        assert button.evaluate('node => node === document.activeElement')

        # Touch/click operation and language changes remain available while open.
        button.click()
        assert panel.is_visible() and button.get_attribute('aria-expanded') == 'true'
        page.evaluate('''() => {
            window.uiT=(key,fallback)=>key === 'character_select_help_title' ? 'Titre traduit fictif' :
                key === 'character_select_character' ? 'Liste traduite fictive' : fallback;
            document.dispatchEvent(new Event('ui-language-change'));
        }''')
        assert page.locator('#character-dialog-help-title').inner_text() == 'Titre traduit fictif'
        assert page.get_by_role('group', name='Liste traduite fictive', exact=True).count() == 1
        assert page.locator('.character-list > legend:visible').count() == 0
        assert panel.is_visible()
        bounds = page.evaluate('''() => {
            const rect = node => {const r=node.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
            return {dialog:rect(document.querySelector('.character-dialog')),
                    button:rect(document.querySelector('.character-dialog-help-button')),
                    panel:rect(document.querySelector('#character-dialog-help')),
                    actions:rect(document.querySelector('.character-dialog-actions')),
                    title:rect(document.querySelector('#character-dialog-title'))};
        }''')
        for name in ('button', 'panel'):
            item, outer = bounds[name], bounds['dialog']
            assert item['left'] >= outer['left'] - 1 and item['right'] <= outer['right'] + 1, (name, bounds)
            assert item['top'] >= outer['top'] - 1 and item['bottom'] <= outer['bottom'] + 1, (name, bounds)
        assert 0 <= bounds['dialog']['right'] - bounds['button']['right'] <= 35, bounds
        assert bounds['panel']['bottom'] <= bounds['actions']['top'] + 1, bounds
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.locator('#character-dialog-title').click()
        assert panel.is_hidden() and dialog.is_visible()
        button.click()
        assert panel.is_visible()
        button.click()
        assert panel.is_hidden()
        page.keyboard.press('Escape')
        assert dialog.is_hidden()
        assert page.evaluate("document.activeElement.matches('.character-menu-trigger')")
    finally:
        page.close()


def check_lock_and_explicit_association(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            window.calls=[];
            window.state={state:'ready', account_id:'76561198000000000', snapshot_token:'fixture',
                requires_selection:false, selected:{id:'active'}, tracking_active:true,
                characters:[
                    {slot_index:0,name:'Actif',level:40,candidates:[{id:'active',match:'consistent_unverified'}]},
                    {slot_index:1,name:'Ambigu',level:41,candidates:[{id:'ambiguous',match:'ambiguous'}]}
                ]};
            window.picker=TrackerCharacterSelection.mount({api:{status:async()=>structuredClone(window.state),
                select:async value=>{window.calls.push(value);return {success:true};}}});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'active'")
        page.evaluate('window.picker.open()')
        page.wait_for_selector('.character-card')
        assert page.locator('.character-dialog-status').inner_text() == ''
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('.character-card input').nth(1).check()
        assert page.locator('.character-detail-name').inner_text() == 'Ambigu'
        assert page.locator('.character-dialog-submit').is_disabled()
        assert page.locator('.character-identity select').is_disabled()
        assert 'suivi' in page.locator('.character-dialog-status').inner_text().lower()
        assert page.evaluate('window.calls.length') == 0
        page.evaluate('''() => {window.state.tracking_active=false; window.state.requires_selection=true;
                              window.state.legacy_association_required=true; return window.picker.open();}''')
        page.wait_for_function("!document.querySelector('.character-card input').disabled")
        page.locator('.character-card input').nth(1).check()
        assert page.locator('.character-dialog-status').inner_text() == ''
        assert page.locator('.character-identity select').is_enabled()
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('.character-identity select').select_option('ambiguous')
        page.locator('#character-confirm-identity').check()
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('#character-confirm-legacy').check()
        assert page.locator('.character-dialog-submit').is_enabled()
        page.evaluate("document.dispatchEvent(new Event('ui-language-change'))")
        assert page.locator('#character-confirm-identity').is_checked()
        assert page.locator('#character-confirm-legacy').is_checked()
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.calls.length === 1')
        assert page.evaluate('window.calls[0]') == {'account_id':'76561198000000000', 'slot_index':1,
            'existing_id':'ambiguous', 'confirm_ambiguous':True, 'associate_legacy':True,
            'snapshot_token':'fixture'}
    finally:
        page.close()


def check_pvp_results(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            const stats = {Arena:{victory:8,defeat:1,egality:1},Invasion:{victory:1,defeat:3,egality:8},
                           Defense:{victory:0,defeat:0,egality:0}};
            const zero = {victory:0,defeat:0,egality:0};
            const profile = (slot,results,match='consistent_unverified') => ({
                slot_index:slot, name:'Profil '+slot, candidates:[{id:'p'+slot,match}], stats:results,
                ranking_consent:true, tracker_summary:{combats:19, tracker_seconds:631}
            });
            window.state={state:'ready',selected:{id:'p0'},account_id:'76561198000000000',snapshot_token:'demo',
                characters:[profile(0,stats),profile(1,stats,'ambiguous'),
                    profile(2,{Arena:zero,Invasion:zero,Defense:zero}),
                    profile(3,{...stats,Arena:{...stats.Arena,victory:-1}})]};
            window.calls=[];
            window.picker=TrackerCharacterSelection.mount({autoLoad:false,api:{
                status:async()=>structuredClone(window.state),select:async data=>window.calls.push(data)
            }});
            return window.picker.open();
        }''')
        # Nine wins out of fourteen known results, despite nineteen tracked
        # fights. Only arena draws count, including with older inconsistent data.
        assert page.locator('.character-card-rate').all_inner_texts() == ['64,29 %']
        assert page.locator('.character-pvp-dial strong').inner_text() == '64,29 %'
        assert page.locator('.character-pvp-value').all_inner_texts() == ['9', '4', '1']
        assert page.locator('.character-card-summary-row strong').last.inner_text() == '19'
        assert page.locator('.character-mode-rate').all_inner_texts() == ['80 %', '25 %', '—']
        assert page.locator('.character-mode-count').all_inner_texts() == ['8','1','1','1','3','—','0','0','—']
        assert page.locator('.character-pvp-mode .character-result-bar').first.evaluate(
            "el => el.style.getPropertyValue('--wins-end') === '80%' && el.style.getPropertyValue('--losses-end') === '90%'")
        assert page.locator('.character-result-ring').evaluate("el => getComputedStyle(el).backgroundImage.includes('conic-gradient')")
        assert page.locator('.character-pvp-mode .character-result-bar.is-empty').count() == 1
        inputs = page.locator('.character-card input')
        inputs.nth(1).check()
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—'] * 3
        assert page.locator('.character-card-summary-row').count() == 0
        assert page.locator('.character-dialog-submit').is_disabled()
        inputs.nth(2).check()
        assert page.locator('.character-pvp-value').all_inner_texts() == ['0'] * 3
        assert page.locator('.character-pvp-dial strong').inner_text() == '—'
        assert page.locator('.character-pvp-mode').count() == 0
        inputs.nth(3).check()
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—'] * 3
        assert page.evaluate('window.calls.length') == 0
    finally:
        page.close()


def check_delayed_preview(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            const stats = n => ({Arena:{victory:n,defeat:0,egality:0},
                Invasion:{victory:0,defeat:0,egality:0},Defense:{victory:0,defeat:0,egality:0}});
            window.state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                requires_selection:true,characters:[
                    {slot_index:0,name:'Alpha',candidates:[{id:'a',match:'consistent_unverified'}],stats:stats(1)},
                    {slot_index:1,name:'Beta',candidates:[{id:'b',match:'consistent_unverified'}],stats:stats(2)}]};
            window.pending=[]; window.calls=[]; let first=true;
            window.picker=TrackerCharacterSelection.mount({api:{
                status:()=>first ? (first=false,Promise.resolve(structuredClone(window.state))) :
                    new Promise(resolve=>window.pending.push(resolve)),
                select:async value=>{window.calls.push(value);return {success:true};}
            }});
            window.reply = (index,slot,value) => {const result=structuredClone(window.state);
                result.characters[slot].stats=stats(value); window.pending[index](result);};
        }''')
        page.wait_for_selector('.character-card')
        page.locator('.character-card input').nth(0).check()
        page.locator('.character-card input').nth(1).check()
        page.wait_for_function('window.pending.length === 2')
        assert page.locator('.character-detail-name').inner_text() == 'Beta'
        assert page.locator('.character-pvp-value').first.inner_text() == '2'
        page.evaluate('window.reply(1,1,77)')
        page.wait_for_function("document.querySelector('.character-pvp-value')?.textContent === '77'")
        page.evaluate('window.reply(0,0,99)')
        page.wait_for_timeout(100)
        assert page.locator('.character-detail-name').inner_text() == 'Beta'
        assert page.locator('.character-pvp-value').first.inner_text() == '77'
        assert page.locator('.character-mode-count').first.inner_text() == '77'
        assert page.locator('.character-card-rate').count() == 2
        assert page.evaluate('window.calls.length') == 0
        # A newer save snapshot invalidates previews and prevents selection.
        page.locator('.character-card input').nth(0).check()
        page.wait_for_function('window.pending.length === 3')
        page.evaluate('''() => {const result=structuredClone(window.state);
            result.snapshot_token='different'; window.pending[2](result);}''')
        page.wait_for_function("document.querySelector('.character-dialog-status').textContent.includes('sauvegarde')")
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
        assert page.locator('.character-card-rate, .character-pvp-mode, .character-result-bar').count() == 0
        assert page.locator('.character-result-ring.is-empty').count() == 1
        assert page.locator('.character-dialog-submit').is_disabled()
        page.locator('.character-card input').nth(1).check()
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
        assert page.locator('.character-dialog-submit').is_disabled()
        assert page.evaluate('window.calls.length') == 0
    finally:
        page.close()


def check_automatic_association_and_busy(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            window.calls=[];
            const state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                requires_selection:true,characters:[{slot_index:0,name:'Unique',level:40,
                    candidates:[{id:'profile-unique',match:'consistent_unverified'}]}]};
            window.picker=TrackerCharacterSelection.mount({api:{status:async()=>structuredClone(state),
                select:value=>new Promise(resolve=>{window.calls.push(value);window.finish=()=>resolve({success:true});})}});
        }''')
        page.wait_for_selector('.character-card')
        page.locator('.character-card input').check()
        assert page.locator('.character-identity select').count() == 0
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.calls.length === 1')
        assert page.locator('.character-dialog-submit').is_disabled()
        assert page.locator('.character-dialog-actions button').first.is_disabled()
        assert page.locator('.character-dialog-actions button').nth(1).is_disabled()
        assert page.locator('.character-card input').is_disabled()
        payload = page.evaluate('window.calls[0]')
        assert payload == {'account_id':'76561198000000000', 'slot_index':0,
            'existing_id':'profile-unique', 'confirm_ambiguous':False,
            'associate_legacy':False, 'snapshot_token':'fixture'}
        assert 'ranking_consent' not in payload
        page.evaluate('window.finish()')
        page.wait_for_function("!document.querySelector('.character-dialog').open")
    finally:
        page.close()


def check_active_profile_changed_elsewhere(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            const stats={Arena:{victory:5,defeat:0,egality:0},
                Invasion:{victory:0,defeat:0,egality:0},Defense:{victory:0,defeat:0,egality:0}};
            window.state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                requires_selection:true,selected:{id:'profile-a'},characters:[
                    {slot_index:0,name:'Alpha',candidates:[{id:'profile-a',match:'consistent_unverified'}],stats},
                    {slot_index:1,name:'Beta',candidates:[{id:'profile-b',match:'consistent_unverified'}],stats}]};
            window.calls=[]; let first=true;
            window.picker=TrackerCharacterSelection.mount({api:{
                status:()=>first ? (first=false,Promise.resolve(structuredClone(window.state))) :
                    new Promise(resolve=>{window.finishStatus=resolve;}),
                select:async value=>{window.calls.push(value);return {success:true};}}});
        }''')
        page.wait_for_selector('.character-card')
        page.locator('.character-card input').first.check()
        page.wait_for_function("typeof window.finishStatus === 'function'")
        page.evaluate('''() => {const result=structuredClone(window.state);
            result.selected={id:'profile-b'}; window.finishStatus(result);}''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile-b'")
        # The snapshot remains untrusted until the picker is reloaded.
        assert page.locator('.character-card-active').count() == 0
        assert page.locator('.character-detail-active').count() == 0
        assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
        assert page.locator('.character-dialog-submit').is_disabled()
        assert page.evaluate('window.calls.length') == 0
    finally:
        page.close()


def check_stale_and_unavailable_status(browser):
    for kind in ('ambiguous', 'tracking_started', 'unavailable'):
        page = page_for(browser)
        try:
            page.evaluate('''kind => {
                const stats={Arena:{victory:5,defeat:0,egality:0},
                    Invasion:{victory:0,defeat:0,egality:0},Defense:{victory:0,defeat:0,egality:0}};
                const candidates=kind === 'tracking_started' ? [] : [{id:'profile-a',match:'consistent_unverified'}];
                window.state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                    requires_selection:true,selected:kind === 'tracking_started' ? null : {id:'profile-a'},
                    characters:[{slot_index:0,name:'Alpha',candidates,stats},
                                {slot_index:1,name:'Beta',candidates:[],stats:null}]};
                window.calls=[]; let first=true;
                window.picker=TrackerCharacterSelection.mount({api:{
                    status:()=>first ? (first=false,Promise.resolve(structuredClone(window.state))) :
                        new Promise((resolve,reject)=>{window.finishStatus=resolve;window.rejectStatus=reject;}),
                    select:async value=>{window.calls.push(value);return {success:true};}}});
            }''', kind)
            page.wait_for_selector('.character-card')
            page.locator('.character-card input').first.check()
            page.wait_for_function("typeof window.finishStatus === 'function'")
            if kind == 'unavailable':
                page.evaluate("window.rejectStatus(new Error('offline'))")
                page.wait_for_function("document.querySelector('.character-dialog-status').textContent.includes('indisponibles')")
            else:
                page.evaluate('''kind => {const result=structuredClone(window.state);
                    if (kind === 'ambiguous') result.characters[0].candidates.push({id:'other',match:'ambiguous'});
                    else result.tracking_active=true;
                    window.finishStatus(result);}''', kind)
                expected = 'sauvegarde' if kind == 'ambiguous' else 'suivi'
                page.wait_for_function("expected => document.querySelector('.character-dialog-status').textContent.includes(expected)", arg=expected)
            assert page.locator('.character-dialog-submit').is_disabled()
            if kind != 'tracking_started':
                assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
                assert page.locator('.character-card-active').count() == 0
                assert page.locator('.character-detail-active').count() == 0
                page.locator('.character-card input').nth(1).check()
                assert page.locator('.character-pvp-value').all_inner_texts() == ['—', '—', '—']
                assert page.locator('.character-dialog-submit').is_disabled()
                assert page.locator('.character-card-active').count() == 0
            assert page.evaluate('window.calls.length') == 0
        finally:
            page.close()


def check_empty_slots(browser, width, height):
    page = page_for(browser, width, height)
    try:
        page.evaluate('''() => {
            window.statusCalls=0; window.calls=[];
            window.longName='Nom vraiment très long '.repeat(8);
            window.state={state:'ready',account_id:'76561198000000000',snapshot_token:'fixture',
                requires_selection:true,characters:[]};
            window.picker=TrackerCharacterSelection.mount({api:{
                status:async()=>{window.statusCalls++;return structuredClone(window.state);},
                select:async value=>{window.calls.push(value);return {success:true};}}});
        }''')
        page.wait_for_function("document.querySelectorAll('.character-card-empty').length === 10")
        assert page.locator('.character-list-empty-message').is_visible()
        assert page.locator('.character-card input').count() == 0
        assert page.locator('.character-dialog-submit').is_disabled()
        before = page.evaluate('window.statusCalls')
        page.locator('.character-card-empty').first.click()
        assert page.evaluate('window.statusCalls') == before
        assert page.evaluate('window.calls.length') == 0
        page.evaluate('''() => {
            window.state.characters=[{slot_index:2,name:window.longName,level:99,candidates:[]},
                                     {slot_index:0,name:'Premier',level:42,candidates:[]}];
            return window.picker.open();
        }''')
        assert page.locator('.character-card').count() == 10
        assert page.locator('.character-card-empty').count() == 8
        assert page.locator('.character-card input').count() == 2
        slots = page.locator('.character-card')
        assert [slots.nth(i).get_attribute('data-slot-index') for i in range(10)] == [str(i) for i in range(10)]
        assert slots.nth(1).get_attribute('aria-disabled') == 'true'
        assert slots.nth(1).locator('input,button,[tabindex]').count() == 0
        dimensions = [slots.nth(i).bounding_box() for i in range(10)]
        assert all(abs(item['height'] - dimensions[0]['height']) <= 1 for item in dimensions), dimensions
        assert all(abs(item['width'] - dimensions[0]['width']) <= 1 for item in dimensions), dimensions
        before = page.evaluate('window.statusCalls')
        slots.nth(1).click()
        assert page.evaluate('window.statusCalls') == before
        assert page.locator('.character-dialog-submit').is_disabled()
        assert slots.nth(2).get_attribute('title') == page.evaluate('window.longName')
        slots.nth(2).locator('input').check()
        assert page.locator('.character-detail-name').text_content() == page.evaluate('window.longName')
        assert page.evaluate('window.calls.length') == 0
        assert page.locator('.character-dialog-submit').is_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        page.close()


def check_account_and_loading(browser):
    page = page_for(browser)
    try:
        page.evaluate('''() => {
            window.refreshCalls=[]; window.statusCalls=0;
            window.state={state:'account_selection_required', requires_selection:true,
                accounts:['76561198000000001','76561198000000002']};
            window.picker=TrackerCharacterSelection.mount({api:{status:async()=>structuredClone(window.state),
                refresh:async value=>{window.refreshCalls.push(value);return structuredClone(window.state);}}});
        }''')
        page.wait_for_selector('.character-account select')
        assert page.locator('.character-dialog-actions button').first.is_disabled()
        page.locator('.character-account select').select_option('76561198000000002')
        page.locator('.character-dialog-actions button').first.click()
        page.wait_for_function('window.refreshCalls.length === 1')
        assert page.evaluate('window.refreshCalls[0]') == '76561198000000002'
        page.evaluate('''() => {window.state={state:'unsupported_save',requires_selection:true};return window.picker.open();}''')
        page.wait_for_function("document.querySelector('.character-dialog-status').textContent.includes('ne peut pas')")
        assert page.locator('.character-dialog-submit').is_disabled()
        page.keyboard.press('Escape')
        assert page.locator('.character-dialog').is_hidden()
        assert page.evaluate("document.activeElement.matches('.character-menu-trigger')")
    finally:
        page.close()


def check_switch_account_without_restarting(browser, width=1280, height=800, rtl=False):
    page = page_for(browser, width, height, rtl)
    try:
        page.evaluate('''() => {
            window.accountA='76561198000000001'; window.accountB='76561198000000002';
            window.accounts=[window.accountA,window.accountB];
            window.refreshCalls=[]; window.selectCalls=[]; window.failB=false;
            window.active={id:'profile-a',account_id:window.accountA};
            window.makeState=account => ({state:'ready',accounts:window.accounts,account_id:account,
                snapshot_token:'snapshot-'+account,selected:structuredClone(window.active),
                requires_selection:false,
                characters:account===window.accountA
                    ? [{slot_index:0,name:'Alpha',candidates:[{id:'profile-a',match:'consistent_unverified'}]}]
                    : [{slot_index:3,name:'Beta',candidates:[]}]});
            window.state=window.makeState(window.accountA);
            window.picker=TrackerCharacterSelection.mount({api:{
                status:async()=>structuredClone(window.state),
                refresh:async account=>{
                    window.refreshCalls.push(account);
                    window.state=window.failB && account===window.accountB
                        ? {state:'copy_error',accounts:window.accounts,selected:structuredClone(window.active),
                           requires_selection:false}
                        : window.makeState(account);
                    return structuredClone(window.state);
                },
                select:async payload=>{
                    window.selectCalls.push(payload);
                    window.active={id:'profile-b',account_id:window.accountB};
                    window.state=window.makeState(window.accountB);
                    return {success:true,status:structuredClone(window.state)};
                }
            }});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile-a'")
        page.evaluate('window.picker.open()')
        account = page.locator('.character-account select')
        page.wait_for_selector('.character-account select')
        assert account.input_value() == page.evaluate('window.accountA')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

        # Browsing the other account changes neither the active profile nor data.
        account.select_option(page.evaluate('window.accountB'))
        page.wait_for_function("window.refreshCalls.length === 1 && document.querySelector('.character-card-name')?.textContent === 'Beta'")
        assert page.locator('.character-card input').count() == 1
        assert page.evaluate("window.trackerSelectedCharacter?.id") == 'profile-a'
        assert page.evaluate('window.selectCalls.length') == 0
        assert not page.locator('.character-card input').is_checked()
        page.locator('.character-card input').focus()
        page.keyboard.press('Space')
        page.wait_for_function("!document.querySelector('.character-dialog-submit').disabled")
        assert page.evaluate('window.selectCalls.length') == 0
        page.keyboard.press('Escape')
        assert page.locator('.character-dialog').is_hidden()
        assert page.evaluate("window.trackerSelectedCharacter?.id") == 'profile-a'
        page.evaluate('window.picker.open()')
        page.wait_for_function("document.querySelector('.character-card-name')?.textContent === 'Beta'")

        # Return to A without confirming B; closing keeps A selected.
        account.select_option(page.evaluate('window.accountA'))
        page.wait_for_function("window.refreshCalls.length === 2 && document.querySelector('.character-card-name')?.textContent === 'Alpha'")
        assert page.evaluate("window.trackerSelectedCharacter?.id") == 'profile-a'
        assert page.evaluate('window.selectCalls.length') == 0
        page.locator('.character-dialog-actions button').nth(1).click()
        assert page.locator('.character-dialog').is_hidden()
        page.evaluate('window.picker.open()')
        page.wait_for_selector('.character-account select')

        # An unreadable B must leave an accessible account choice for recovery.
        page.evaluate('window.failB=true')
        account.select_option(page.evaluate('window.accountB'))
        page.wait_for_function("window.refreshCalls.length === 3 && window.state.state === 'copy_error'")
        assert page.locator('.character-card').count() == 0
        assert page.evaluate("window.trackerSelectedCharacter?.id") == 'profile-a'
        assert page.evaluate('window.selectCalls.length') == 0
        assert account.is_visible()
        account.select_option(page.evaluate('window.accountA'))
        page.wait_for_function("window.refreshCalls.length === 4 && document.querySelector('.character-card-name')?.textContent === 'Alpha'")

        # Only an explicit confirmation selects B with B's snapshot and slot.
        page.evaluate('window.failB=false')
        account.select_option(page.evaluate('window.accountB'))
        page.wait_for_function("window.refreshCalls.length === 5 && document.querySelector('.character-card-name')?.textContent === 'Beta'")
        page.locator('.character-card input').focus()
        page.keyboard.press('Space')
        page.locator('.character-dialog-submit').click()
        page.wait_for_function('window.selectCalls.length === 1')
        assert page.evaluate('window.selectCalls[0]') == {
            'account_id':'76561198000000002', 'slot_index':3, 'existing_id':None,
            'confirm_ambiguous':False, 'associate_legacy':False,
            'snapshot_token':'snapshot-76561198000000002'}
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile-b'")
    finally:
        page.close()


def check_account_preview_does_not_force_dialog(browser):
    page = page_for(browser)
    try:
        # A fresh UI can receive a B preview while A remains the valid active profile.
        page.evaluate('''() => {
            window.selectCalls=[];
            window.state={state:'ready',accounts:['76561198000000001','76561198000000002'],
                account_id:'76561198000000002',snapshot_token:'snapshot-b',
                selected:{id:'profile-a',account_id:'76561198000000001'},
                requires_selection:false,legacy_association_required:false,
                characters:[{slot_index:3,name:'Beta',candidates:[]}]};
            window.picker=TrackerCharacterSelection.mount({api:{
                status:async()=>structuredClone(window.state),
                select:async payload=>{window.selectCalls.push(payload);return {success:true};}
            }});
        }''')
        page.wait_for_function("window.trackerSelectedCharacter?.id === 'profile-a'")
        assert page.locator('.character-dialog').is_hidden()
        assert not page.evaluate('window.picker.requiresSelection()')
        assert page.evaluate('window.selectCalls.length') == 0
        page.evaluate('window.picker.open()')
        page.wait_for_function("document.querySelector('.character-card-name')?.textContent === 'Beta'")
        assert page.locator('.character-dialog').is_visible()
        assert page.locator('.character-account select').input_value() == '76561198000000002'
        assert not page.locator('.character-card input').is_checked()
        assert page.evaluate("window.trackerSelectedCharacter?.id") == 'profile-a'
        assert page.evaluate('window.selectCalls.length') == 0
    finally:
        page.close()


def main():
    packs = json.loads(read('application/locales/ui_packs.json'))
    for language, pack in packs.items():
        assert all(pack['modern'].get(key) for key in ('character_tracker_summary', 'character_tracker_time',
            'character_ranking_participation', 'character_tracker_fights', 'character_select_playtime',
            'character_select_character', 'character_preview_selected', 'character_profile_active',
            'character_slot_empty', 'victories', 'defeats', 'draw', 'character_select_help_label',
            'character_select_help_title', 'character_select_help_rename', 'character_select_help_selection',
            'character_select_help_association', 'stats_win_rate', 'all_modes', 'arena', 'invasion', 'defense')), language
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            for width, height, rtl in ((1280,720,False),(390,844,False),(320,360,False),(390,844,True)):
                check_layout_and_preview(browser, width, height, rtl)
                check_character_help(browser, width, height, rtl)
            check_character_help(browser, 390, 260)
            check_lock_and_explicit_association(browser)
            check_pvp_results(browser)
            check_delayed_preview(browser)
            check_automatic_association_and_busy(browser)
            check_active_profile_changed_elsewhere(browser)
            check_stale_and_unavailable_status(browser)
            for width, height in ((1280,720), (390,844), (320,360)):
                check_empty_slots(browser, width, height)
            check_account_and_loading(browser)
            check_switch_account_without_restarting(browser)
            check_switch_account_without_restarting(browser, 390, 844, True)
            check_account_preview_does_not_force_dialog(browser)
        finally:
            browser.close()
    print('Character picker: previews, races, identity, lock and responsive layout verified.')


if __name__ == '__main__':
    main()
