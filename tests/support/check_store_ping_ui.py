"""Check Store ping UI on a temporary server, with no Steam or real data."""
import os
import re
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


def check(browser, url, store):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())

    def document(route):
        response = route.fetch()
        html = re.sub(r'data-store-build="(?:true|false)"',
                      'data-store-build="' + str(store).lower() + '"', response.text())
        route.fulfill(response=response, body=html)

    context.route(url + '/', document)
    ping = {'mode': 'admin_required'}
    context.route('**/steam-peers', lambda route: route.fulfill(json={
        'status': 'active', 'enabled': True, 'ping_mode': ping['mode'], 'peers': []}))
    context.route('**/steam-ping', lambda route: route.fulfill(json={'request': 'success'}))
    context.route('**/characters/status', lambda route: route.fulfill(json={
        'state': 'ready', 'selected': {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif'},
        'characters': [], 'requires_selection': False, 'legacy_association_required': False,
        'tracking_active': False, 'change_blocked': False}))
    context.route('**/character-data-scope-status', lambda route: route.fulfill(json={'supported': False}))
    def init(route):
        response = route.fetch()
        body = response.json()
        if response.ok and 'character_id' in body:
            body['character_id'] = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'
        route.fulfill(response=response, json=body)
    context.route('**/init?**', init)
    page = context.new_page()
    try:
        page.goto(url, wait_until='load')
        page.wait_for_selector('.sprit', state='detached', timeout=30000)
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="5"]').click()
        button = page.locator('#steam_ping_activate')
        help_text = page.locator('#steam_ping_help')
        status = page.locator('#steam_ping_status')
        assert button.is_visible()
        assert help_text.get_attribute('hidden') is None
        button.click()
        page.wait_for_function("() => document.querySelector('#steam_ping_status').textContent === window.uiT('steam_ping_requesting', 'Confirme la demande administrateur Windows.')")
        # If elevation is denied the UI keeps a retry control and reports the
        # fallback rather than hiding the status in the Store build.
        ping['mode'] = 'denied'
        page.wait_for_function("() => document.querySelector('#steam_ping_status').textContent === window.uiT('steam_ping_denied', 'Autorisation administrateur refusée ou mesure indisponible.')", timeout=10000)
        assert button.is_visible()
        print('Store ping UI:' if store else 'Development ping UI:', 'passed')
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = 'http://127.0.0.1:' + str(port)
    with tempfile.TemporaryDirectory(prefix='tracker-store-ping-', ignore_cleanup_errors=True) as directory:
        env = os.environ.copy()
        env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port))
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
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
                try:
                    check(browser, url, True)
                    check(browser, url, False)
                finally:
                    browser.close()
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                server.terminate()
            server.wait(timeout=10)


if __name__ == '__main__':
    main()
