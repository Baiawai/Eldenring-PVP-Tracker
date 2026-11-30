"""Exercise per-character consent in settings without live data or network."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright
from check_online_profile_notice import CHROME, ROOT, scenario


def check(browser, url, width):
    context, page, _, errors = scenario(browser, url, state='idle', viewport={'width': width, 'height': 800})
    try:
        page.evaluate("() => launchLanguages('fra')")
        selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif', 'ranking_consent': None}
        state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token',
                 'characters': [], 'tracking_active': False, 'change_blocked': False}
        calls = []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))

        def save(route):
            body = route.request.post_data_json
            calls.append(body)
            assert body == {'character_id': selected['id'], 'consent': body['consent'], 'snapshot_token': 'test-token'}
            selected['ranking_consent'] = body['consent']
            route.fulfill(json={'success': True, 'status': state})
        context.route('**/characters/consent', save)
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        # The old ranking-specific row stays absent; the new row is the
        # separate enriched-data setting, not a second ranking switch.
        assert page.locator('.online-character-row [data-online="character_select_ranking_question"]').count() == 0
        assert page.locator('.online-character-row [data-online="rich_data_label"]').count() == 1
        toggle = page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        assert not page.locator('#online_enabled').is_checked()
        toggle.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert page.locator('.online-character-dialog').count() == 2
        dialog.wait_for(state='visible')
        assert 'Fictif' in dialog.inner_text()
        assert 'Steam' in dialog.inner_text() and 'publiée peut rester en ligne' in dialog.inner_text()
        dialog.locator('[data-character-yes]').click()
        dialog.wait_for(state='hidden')
        page.wait_for_function("() => document.querySelector('#online_enabled').checked")
        assert calls[-1]['consent'] is True
        toggle.click()
        dialog.wait_for(state='visible')
        assert dialog.locator('[data-character-yes]').get_attribute('aria-pressed') == 'true'
        dialog.locator('[data-character-no]').click()
        dialog.wait_for(state='hidden')
        assert calls[-1]['consent'] is False
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        state['tracking_active'] = True
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => document.querySelector('#online_enabled').disabled")
        state['tracking_active'] = False
        selected.update(id='ab4a1553-3f22-4ea0-8721-af56d74b5678', name='Autre', ranking_consent=None)
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        toggle.click()
        dialog.wait_for(state='visible')
        assert 'Autre' in dialog.inner_text()
        dialog.locator('[data-character-close]').click()
        assert not errors, errors
    finally:
        context.close()


def check_first_activation(browser, url):
    context, page, _, errors = scenario(browser, url, state='idle')
    try:
        selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif', 'ranking_consent': None}
        state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token', 'characters': [],
                 'tracking_active': False, 'change_blocked': False}
        calls = []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))
        def save(route):
            body = route.request.post_data_json
            calls.append(body)
            selected['ranking_consent'] = body['consent']
            route.fulfill(json={'success': True, 'status': state})
        context.route('**/characters/consent', save)
        context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
            'enabled': False, 'configured': True, 'state': 'idle', 'steam_consent': False}))
        page.reload(wait_until='load')
        page.wait_for_function("() => document.querySelector('.online-main-status') !== null")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        toggle = page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first
        toggle.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert page.locator('.online-character-dialog').count() == 2
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-yes]').click()
        page.locator('.online-dialog').wait_for(state='visible')
        page.locator('#online_cancel').click()
        assert page.locator('#online_enabled').is_checked()
        assert len(calls) == 1 and calls[0]['consent'] is True
        toggle.click()
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-no]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        assert len(calls) == 2 and calls[-1]['consent'] is False, calls
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-character-settings-', ignore_cleanup_errors=True) as directory:
        env = os.environ.copy()
        env.update(APPDATA=directory, TRACKER_TEST_PORT=str(port))
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        url = 'http://127.0.0.1:' + str(port)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url, timeout=1).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError('Isolated browser server exited')
                    time.sleep(.1)
            else:
                raise RuntimeError('Isolated browser server did not start')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
                try:
                    for width in (1440, 390, 320):
                        check(browser, url, width)
                    check_first_activation(browser, url)
                finally:
                    browser.close()
            print('Character consent settings browser checks passed.')
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == '__main__':
    main()
