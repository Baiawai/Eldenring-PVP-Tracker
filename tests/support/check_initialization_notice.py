"""Check first-run notices in a browser with isolated data and no game."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright
from selected_character_fixture import selected_character

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def check_startup_recovery(browser, url):
    """A failed /init must not trap the user or stop an existing monitor."""
    for running, failure in ((True, 'unavailable'), (False, 'selection')):
        page = browser.new_page(viewport={'width': 390, 'height': 650})
        errors, attempts, commands, polls = [], [], [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        selected_character(page)
        identity = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'

        def init_request(route):
            attempts.append(True)
            if failure == 'unavailable' and len(attempts) == 1:
                return route.fulfill(status=503, json={'request':'error'})
            if failure == 'selection' and len(attempts) <= 4:
                return route.fulfill(status=409, json={'request':'error', 'reason':'character_selection_changed'})
            result = route.fetch().json()
            result.update(character_id=identity, capture_owner=identity)
            result['settings'][6] = 'true'
            route.fulfill(json=result)

        def action(route):
            commands.append(route.request.url.split('/')[-1])
            route.fulfill(json={'request':'success'})

        def interval(route):
            polls.append(route.request.headers.get('x-tracker-events-after'))
            if len(polls) == 1:
                return route.fulfill(status=503, json={'request':'error'})
            result = route.fetch().json()
            result.update(character_id=identity, monitor_running=True, game_running=False)
            route.fulfill(json=result)

        for endpoint in ('start', 'stop', 'stop-for-consent'):
            page.route('**/' + endpoint, action)
        page.route('**/init?**', init_request)
        page.route('**/monitor-status', lambda route: route.fulfill(json={'request':'success', 'running':running}))
        page.route('**/interval', interval)
        page.goto(url, wait_until='load')
        retry = page.locator('.startup-retry button')
        retry.wait_for(state='visible', timeout=15000)
        assert not commands and len(attempts) == (1 if failure == 'unavailable' else 4)
        assert page.locator('.startup-retry [role="alert"]').inner_text().strip()
        assert retry.evaluate("b => b.getBoundingClientRect().right <= innerWidth")
        if running:
            page.evaluate("() => launchLanguages('fra')")
            page.evaluate("refreshMonitorStatus()")
            page.wait_for_selector('#start.active', state='attached')
        retry.click()
        page.wait_for_selector('.sprit', state='detached', timeout=15000)
        assert commands == ([] if running else ['start']), commands
        assert page.locator('#start.active').count() == 1
        page.wait_for_timeout(2400)
        assert len(polls) >= 2 and polls[0] == polls[1], polls
        assert page.locator('#start').get_attribute('aria-pressed') == 'true'
        if running:
            page.set_viewport_size({'width':1280, 'height':720})
            page.evaluate("() => launchLanguages('fra')")
            page.wait_for_function("() => document.querySelector('.character-menu-trigger').getBoundingClientRect().bottom <= innerHeight")
            for name in ('captures', 'multi', 'info', 'players', 'history', 'settings', 'information'):
                button = page.locator('#menu_button_' + name)
                assert button.get_attribute('role') == 'button' and button.get_attribute('tabindex') == '0'
                button.focus()
                page.keyboard.press('Enter')
                assert button.get_attribute('aria-expanded') == 'true', name
                button.focus()
                page.keyboard.press('Space')
                assert button.get_attribute('aria-expanded') == 'false', name
            # A failed write must not suggest automatic tracking is disabled.
            writes = []
            def save_auto_start(route):
                writes.append(route.request.post_data)
                if len(writes) == 1:
                    return route.fulfill(status=503, json={'request':'error'})
                return route.fulfill(json={'request':'success'})
            page.route('**/autoStart', save_auto_start)
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="0"]').click()
            auto = page.locator('.auto_start')
            value = auto.locator('span[auto_start]:not(.hide)')
            assert value.inner_text().strip() == 'Oui'
            auto.locator('button').first.click()
            message = auto.locator('[role=status]')
            message.wait_for(state='visible')
            assert 'enregistrer' in message.inner_text() and value.inner_text().strip() == 'Oui'
            assert 'Non' in auto.locator('button').last.get_attribute('aria-label')
            assert message.evaluate('n => n.scrollWidth <= n.clientWidth + 1')
            auto.locator('button').last.click()
            page.wait_for_selector('.auto_start span[auto_start="false"]:not(.hide)')
            assert message.is_hidden() and value.inner_text().strip() == 'Non'
            assert writes == ['auto_start=false', 'auto_start=false'], writes
            assert not commands
        assert not errors, errors
        page.unroute_all(behavior='wait')
        page.close()


with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
with tempfile.TemporaryDirectory(prefix='tracker-initial-notice-', ignore_cleanup_errors=True) as directory:
    env = os.environ.copy()
    env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_NO_STEAM='1', TRACKER_TEST_PORT=str(port))
    server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = 'http://127.0.0.1:' + str(port)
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
            check_startup_recovery(browser, url)
            page = browser.new_page(viewport={'width':1440, 'height':900})
            selected_character(page)
            page.route('**/initialization-notice', lambda route: route.fulfill(json={'notice':{'state':'ready', 'log_available':False}}))
            page.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={'enabled':True, 'configured':True, 'state':'profile_required'}))
            page.route('**/online-leaderboard/sync', lambda route: route.fulfill(json={'state':'profile_required'}))
            page.route('**/online-leaderboard/status', lambda route: route.fulfill(json={'state':'profile_required'}))
            def slow_init(route):
                time.sleep(6)  # A slow startup must not consume the notice behind the splash.
                route.fallback()
            page.route('**/init?**', slow_init)
            page.goto(url, wait_until='load')
            page.wait_for_selector('.sprit', state='detached', timeout=30000)
            page.wait_for_function("['initialization', 'initialisation'].some(word => (document.querySelector('.online-main-status')?.textContent || '').toLowerCase().includes(word))", timeout=10000)
            assert page.locator('.initialization-notice').count() == 0
            page.evaluate("launchLanguages('fra')")
            assert 'Initialisation terminée' in page.locator('.online-main-status').inner_text()
            assert page.locator('.online-main-status .online-profile-action').count() == 0
            page.evaluate('''() => {
                const node = document.querySelector('.online-main-status');
                window.initializationFaded = node.classList.contains('is-leaving');
                new MutationObserver(() => {
                    if (node.classList.contains('is-leaving')) window.initializationFaded = true;
                }).observe(node, {attributes:true, attributeFilter:['class']});
            }''')
            page.wait_for_function('window.initializationFaded === true', timeout=8000)
            page.wait_for_function("document.querySelector('.online-main-status .online-profile-action') !== null", timeout=3000)
            assert 'profil' in page.locator('.online-main-status').inner_text().lower()
            page.unroute_all(behavior='wait')
            page.close()

            page = browser.new_page(viewport={'width':1440, 'height':900})
            selected_character(page)
            page.route('**/initialization-notice', lambda route: route.fulfill(json={'notice':{'state':'failed', 'log_available':True}}))
            page.route('**/initialization-error-log', lambda route: route.fulfill(json={'opened':True}))
            page.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={'enabled':False, 'configured':True, 'state':'idle'}))
            page.goto(url, wait_until='load')
            panel = page.locator('.initialization-notice')
            panel.wait_for(state='visible', timeout=10000)
            assert panel.get_attribute('role') == 'alert'
            assert panel.locator('button').count() == 2
            with page.expect_response('**/initialization-error-log'):
                panel.locator('button').first.click()
            assert panel.is_visible()
            page.unroute_all(behavior='wait')
            page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
