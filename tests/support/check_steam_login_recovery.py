"""Verify a failed status check still reaches explicit Steam login, without network access."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
with tempfile.TemporaryDirectory(prefix='tracker-steam-login-test-', ignore_cleanup_errors=True) as directory:
    env = os.environ.copy()
    env.update(APPDATA=directory, TRACKER_TEST_PORT=str(port))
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
            context = browser.new_context()
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            state = {'login': 0, 'status': 0, 'conflicts': 2, 'partial_identity': False, 'settings': 0}
            def settings(route):
                state['settings'] += 1
                route.fulfill(json={
                    'enabled': True, 'configured': True, 'state': 'steam_login_required',
                    'steam_status_observe': True, 'steam_consent': False,
                    'steam_observation_conflicts': state['conflicts'], 'partial_identity': state['partial_identity']})
            context.route('**/online-leaderboard/settings', settings)
            context.route('**/online-leaderboard/sync', lambda route: route.fulfill(json={'state':'success'}))
            def status(route):
                state['status'] += 1
                if state['login']:
                    route.fulfill(json={'connected': False, 'confirmation_pending': True})
                else:
                    route.fulfill(status=503, json={'error':'unavailable'})
            def login(route):
                state['login'] += 1
                route.fulfill(json={'url':'https://steamcommunity.com/openid/login?state=fixture'})
            context.route('**/online-leaderboard/steam-status?**', status)
            context.route('**/online-leaderboard/steam-login', login)
            page = context.new_page()
            page.add_init_script("window.open = () => ({closed:false, close(){this.closed=true}, location:{href:''}}); const showDialog=HTMLDialogElement.prototype.showModal; HTMLDialogElement.prototype.showModal=function(){if(this.id!=='character-dialog') showDialog.call(this)}")
            page.goto(url, wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'unavailable'", timeout=20000)
            assert state['login'] == 0
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.set_viewport_size({'width': 700, 'height': 850})
            notice = page.locator('.online-observation-conflict')
            assert notice.is_visible() and notice.get_attribute('role') == 'status'
            assert notice.get_attribute('aria-live') == 'polite'
            page.evaluate("() => launchLanguages('fra')")
            assert 'Elles restent conservées localement' in notice.inner_text()
            for language in page.evaluate('Object.keys(ELDEN_UI_PACKS)'):
                page.evaluate('(language) => launchLanguages(language)', language)
                expected = page.evaluate('ELDEN_UI_PACKS[uiCurrentLanguage()].modern.steam_observation_conflicts_notice')
                assert notice.inner_text() == expected, language
            page.set_viewport_size({'width': 320, 'height': 640})
            notice.scroll_into_view_if_needed()
            bounds = notice.bounding_box()
            assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= 321, bounds
            assert notice.evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
            page.set_viewport_size({'width': 700, 'height': 850})
            # A temporary inability to read the conflict count is not evidence
            # that an earlier warning has been resolved. Keep the last known
            # state when a fresh settings response contains null.
            state['conflicts'] = None
            previous_requests = state['settings']
            page.evaluate("() => { localStorage.removeItem('tracker.leaderboard.last-sync-at'); document.querySelector('#menu_button_multi').click(); }")
            for _ in range(100):
                if state['settings'] > previous_requests:
                    break
                page.wait_for_timeout(100)
            assert state['settings'] > previous_requests, state
            assert not notice.evaluate('(node) => node.hidden')
            state['conflicts'] = 0
            page.reload(wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'unavailable'", timeout=20000)
            assert notice.is_hidden()
            state['conflicts'] = 2
            state['partial_identity'] = True
            page.reload(wait_until='load')
            page.wait_for_function("() => document.querySelector('.online-observation-conflict') && !document.querySelector('.online-observation-conflict').hidden", timeout=20000)
            assert page.locator('.online-main-status').text_content().strip()
            state['partial_identity'] = False
            page.reload(wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'unavailable'", timeout=20000)
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.evaluate("() => launchLanguages('fra')")
            print('Observation conflicts remain visible independently of priority states and are translated in 29 languages.')
            button = page.locator('#online_steam_login_button')
            row = page.locator('.online-steam-state-row')
            assert button.is_visible() and button.is_enabled()
            bounds, row_bounds = button.bounding_box(), row.bounding_box()
            assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= 700, bounds
            assert bounds['y'] + bounds['height'] <= row_bounds['y'] + row_bounds['height'] + 1, (bounds, row_bounds)
            page.locator('#online_steam_login_button').evaluate('(button) => button.click()')
            page.locator('dialog.online-dialog[open]').wait_for(state='visible')
            page.wait_for_function("() => document.querySelector('dialog.online-dialog').dataset.step === 'code'", timeout=10000)
            assert state['status'] >= 2 and state['login'] == 1, state
            context.route('**/online-leaderboard/steam-confirm', lambda route: route.fulfill(status=409, json={'error':'steam_account_history_conflict'}))
            page.locator('#online_steam_code').fill('12345678')
            page.locator('#online_accept').click()
            page.wait_for_function("() => document.querySelector('dialog.online-dialog').dataset.step === 'steam_account_history_conflict'")
            page.evaluate("() => launchLanguages('fra')")
            assert 'Les rencontres sont conservées' in page.locator('#online_dialog_text').inner_text()
            for language in ('eng', 'deu', 'jap', 'ara'):
                page.evaluate('(language) => launchLanguages(language)', language)
                expected = page.evaluate("ELDEN_UI_PACKS[uiCurrentLanguage()].modern.steam_account_history_conflict")
                assert page.locator('#online_dialog_text').inner_text() == expected
            print('Failed status check reaches explicit login and code confirmation.')
            context.close()
            # A modern server confirms the local proof without asking for a code.
            context = browser.new_context()
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            state = {'login': 0, 'confirm': 0}
            context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
                'enabled': True, 'configured': True, 'state': 'steam_login_required',
                'steam_status_observe': True, 'steam_consent': False}))
            context.route('**/online-leaderboard/steam-status?**', lambda route: route.fulfill(json={
                'connected': False, 'confirmation_pending': bool(state['login'])}))
            def auto_login(route):
                state['login'] += 1
                route.fulfill(json={'url':'https://steamcommunity.com/openid/login?state=fixture', 'automatic':True})
            def auto_confirm(route):
                state['confirm'] += 1
                route.fulfill(json={'connected':True})
            context.route('**/online-leaderboard/steam-login', auto_login)
            context.route('**/online-leaderboard/steam-auto-confirm', auto_confirm)
            context.route('**/online-leaderboard/sync', lambda route: route.fulfill(json={'state':'success'}))
            page = context.new_page()
            page.add_init_script("window.open = () => ({closed:false, close(){this.closed=true}, location:{href:''}}); const showDialog=HTMLDialogElement.prototype.showModal; HTMLDialogElement.prototype.showModal=function(){if(this.id!=='character-dialog') showDialog.call(this)}")
            page.goto(url, wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'disconnected'", timeout=20000)
            assert state['login'] == 0
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.locator('#online_steam_login_button').evaluate('(button) => button.click()')
            page.locator('dialog.online-dialog[open]').wait_for(state='visible')
            page.wait_for_function("() => document.querySelector('dialog.online-dialog').dataset.step === 'success'", timeout=10000)
            assert state == {'login':1, 'confirm':1}, state
            assert page.locator('#online_steam_code').is_hidden()
            assert page.locator('#online_steam_login_button').is_hidden()
            print('Automatic confirmation completes without a code.')
            context.close()
            # A verified Steam account already linked to encounter history must
            # explain the conflict after automatic confirmation as well.
            context = browser.new_context()
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            state = {'login':0}
            context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
                'enabled':True, 'configured':True, 'state':'steam_login_required',
                'steam_status_observe':True, 'steam_consent':False}))
            context.route('**/online-leaderboard/steam-status?**', lambda route: route.fulfill(json={
                'connected':False, 'confirmation_pending':bool(state['login'])}))
            def conflict_login(route):
                state['login'] += 1
                route.fulfill(json={'url':'https://steamcommunity.com/openid/login?state=fixture', 'automatic':True})
            context.route('**/online-leaderboard/steam-login', conflict_login)
            context.route('**/online-leaderboard/steam-auto-confirm', lambda route: route.fulfill(status=409, json={'error':'steam_account_history_conflict'}))
            page = context.new_page()
            page.add_init_script("window.open = () => ({closed:false, close(){this.closed=true}, location:{href:''}}); const showDialog=HTMLDialogElement.prototype.showModal; HTMLDialogElement.prototype.showModal=function(){if(this.id!=='character-dialog') showDialog.call(this)}")
            page.goto(url, wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'disconnected'", timeout=20000)
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.locator('#online_steam_login_button').evaluate('(button) => button.click()')
            page.wait_for_function("() => document.querySelector('dialog.online-dialog').dataset.step === 'steam_account_history_conflict'", timeout=10000)
            page.evaluate("() => launchLanguages('fra')")
            assert 'Les rencontres sont conservées' in page.locator('#online_dialog_text').inner_text()
            print('Steam account conflict is explained for manual and automatic confirmation.')
            context.close()
            # Show the safe diagnostic returned by the tracker, in each language.
            context = browser.new_context()
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
                'enabled': True, 'configured': True, 'state': 'steam_login_required',
                'steam_status_observe': True, 'steam_consent': False}))
            context.route('**/online-leaderboard/steam-status?**', lambda route: route.fulfill(status=503, json={'error':'unavailable'}))
            context.route('**/online-leaderboard/steam-login', lambda route: route.fulfill(status=503, json={
                'error':'unavailable', 'stage':'login', 'reason':'http', 'http_status':502, 'log_saved':True, 'diagnostic':'2026-11-16 - Steam connection: stage=login, reason=http, exception=HTTPError, http_status=502 <unsafe>'}))
            page = context.new_page()
            page.add_init_script("window.open = () => ({closed:false, close(){this.closed=true}, location:{href:''}}); const showDialog=HTMLDialogElement.prototype.showModal; HTMLDialogElement.prototype.showModal=function(){if(this.id!=='character-dialog') showDialog.call(this)}")
            page.goto(url, wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_enabled') && document.querySelector('#online_steam_state').dataset.state === 'unavailable'", timeout=20000)
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.locator('#online_steam_login_button').evaluate('(button) => button.click()')
            page.wait_for_function("() => document.querySelector('dialog.online-dialog').dataset.step === 'offline'", timeout=10000)
            block = page.locator('#online_diagnostic')
            assert block.is_visible()
            assert block.locator('code').inner_text() == '2026-11-16 - Steam connection: stage=login, reason=http, exception=HTTPError, http_status=502 <unsafe>'
            assert block.locator('unsafe').count() == 0
            for language in ['fra','eng','deu','ita','spaes','spaar','por','pol','rus','jap','kor','chi','zht','tha','ara']:
                page.evaluate('(language) => launchLanguages(language)', language)
                page.wait_for_timeout(100)
                detail = page.locator('#online_dialog_text').text_content()
                assert 'HTTP 502' in detail and 'tracker-errors.log' in detail, (language, detail)
                if language != 'fra':
                    expected = page.evaluate("ELDEN_UI_PACKS[uiCurrentLanguage()].modern.steam_diag_stage_login")
                    assert expected in detail, (language, detail, expected)
            print('Safe diagnostic is visible in all 15 languages.')
            context.close()
            # Another tab may withdraw participation between the settings
            # response and the observation request. Do not start a login or
            # report a browser failure for this expected state transition.
            context = browser.new_context()
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
            state = {'pending': False, 'status': 0, 'login': 0, 'diagnostic': 0}
            def disabled_settings(route):
                # Even inconsistent old settings must stop the status check
                # when the server also declares a pending withdrawal.
                route.fulfill(json={'enabled': True, 'configured': True,
                                    'state': 'delete_pending' if state['pending'] else 'steam_login_required',
                                    'steam_status_observe': True, 'steam_consent': False})
            def disabled_status(route):
                state['status'] += 1
                if state['status'] == 1:
                    route.fulfill(json={'connected': False, 'confirmation_pending': False})
                else:
                    state['pending'] = True
                    route.fulfill(status=409, json={'error': 'participation_disabled'})
            def unexpected_login(route):
                state['login'] += 1
                route.fulfill(status=500, json={})
            def unexpected_diagnostic(route):
                state['diagnostic'] += 1
                route.fulfill(status=500, json={})
            context.route('**/online-leaderboard/settings', disabled_settings)
            context.route('**/online-leaderboard/steam-status?**', disabled_status)
            context.route('**/online-leaderboard/steam-login', unexpected_login)
            context.route('**/online-leaderboard/steam-browser-diagnostic', unexpected_diagnostic)
            page = context.new_page()
            page.add_init_script("window.open = () => ({closed:false, close(){this.closed=true}, location:{href:''}}); const showDialog=HTMLDialogElement.prototype.showModal; HTMLDialogElement.prototype.showModal=function(){if(this.id!=='character-dialog') showDialog.call(this)}")
            page.goto(url, wait_until='load')
            page.wait_for_function("() => document.querySelector('#online_steam_state') && document.querySelector('#online_steam_state').dataset.state === 'disconnected'", timeout=20000)
            page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close())")
            page.evaluate("() => { document.querySelector('.sprit').style.pointerEvents='none'; document.querySelector('#menu_button_settings').click(); document.querySelector('.online-ranking-tab').click(); }")
            page.locator('#online_steam_login_button').evaluate('(button) => button.click()')
            page.wait_for_function("() => document.querySelector('#online_steam_state').dataset.state === 'inactive'", timeout=10000)
            page.wait_for_timeout(500)
            assert state['status'] == 2 and state['login'] == 0 and state['diagnostic'] == 0, state
            assert page.locator('dialog.online-dialog').is_hidden()
            print('Disabling participation during a Steam check ends the flow without a false diagnostic.')
            context.close()
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
