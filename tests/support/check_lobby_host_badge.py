"""Exercise the arena lobby-owner badge in a private, fake peer session."""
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


def check(browser, url, width):
    context = browser.new_context(viewport={'width': width, 'height': 850})
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    state = {'status': 'active', 'enabled': True, 'ping_mode': 'active', 'world_host': None,
             'peers': [{'id': '76561198000000001', 'name': 'Faux joueur', 'role': 'duelist',
                        'lobby_host': True}]}
    context.route('**/steam-peers', lambda route: route.fulfill(json=state))
    page = context.new_page()
    page.add_init_script("""(() => { const schedule = window.setInterval.bind(window);
        window.setInterval = (callback, delay, ...args) => {
            if (delay === 1000 && String(callback).includes("'/steam-peers'")) window.__testPeerRefresh = callback;
            return schedule(callback, delay, ...args);
        };
    })();""")
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(url, wait_until='load')
        page.wait_for_selector('.sprit', state='detached', timeout=30000)
        page.evaluate("""() => {
            document.querySelector('.presentation').style.display = 'none';
            document.querySelector('.live').style.display = 'block';
            launchLanguages('fra');
        }""")
        card = page.locator('.steam-peer-item').first
        card.wait_for()
        badge = card.locator('.steam-peer-host')
        assert badge.count() == 1 and badge.is_visible() and badge.inner_text() == 'Hôte'
        assert card.get_attribute('data-peer-role') == 'duelist'
        assert 'Duelliste' in card.get_attribute('aria-label') and 'Hôte' in card.get_attribute('aria-label')
        background = card.evaluate('node => getComputedStyle(node).backgroundImage')
        assert background != 'none'
        assert badge.evaluate('node => parseFloat(getComputedStyle(node).borderTopWidth) > 0')
        assert badge.evaluate('node => node.getBoundingClientRect().right <= node.parentElement.getBoundingClientRect().right + 1')
        page.evaluate("document.dispatchEvent(new CustomEvent('tracker-overlay-options-change', {detail:{...window.trackerOverlayOptions, show_role:false}}))")
        assert badge.is_hidden() and card.get_attribute('aria-label') is None
        page.evaluate("document.dispatchEvent(new CustomEvent('tracker-overlay-options-change', {detail:{...window.trackerOverlayOptions, show_role:true}}))")
        assert badge.is_visible() and card.get_attribute('data-peer-role') == 'duelist'
        state['peers'][0]['role'] = 'host'
        page.evaluate('() => window.__testPeerRefresh()')
        page.wait_for_function("() => document.querySelector('.steam-peer-item')?.dataset.peerRole === 'host'")
        assert badge.count() == 1 and badge.is_visible()
        assert card.get_attribute('aria-label').count('Hôte') == 1
        # OCR's world-host association alone must not show a Steam-owner tag,
        # an accessibility label, or the host-coloured background.
        state['world_host'] = {'peer_id': state['peers'][0]['id'], 'name': 'Nom en jeu'}
        state['peers'][0]['lobby_host'] = False
        page.evaluate('() => window.__testPeerRefresh()')
        page.wait_for_function("() => !document.querySelector('.steam-peer-item')?.dataset.peerRole")
        assert badge.is_hidden() and card.get_attribute('aria-label') is None
        state['peers'][0]['lobby_host'] = True
        page.evaluate('() => window.__testPeerRefresh()')
        page.wait_for_function("() => document.querySelector('.steam-peer-item')?.dataset.peerRole === 'host'")
        assert badge.count() == 1 and badge.is_visible()
        state['world_host'] = None
        state['peers'][0].update(role='duelist', lobby_host=False)
        page.evaluate('() => window.__testPeerRefresh()')
        page.wait_for_function("() => document.querySelector('.steam-peer-item')?.dataset.peerRole === 'duelist'")
        assert badge.is_hidden()
        assert card.evaluate('node => getComputedStyle(node).backgroundImage') == background
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = 'http://127.0.0.1:' + str(port)
    with tempfile.TemporaryDirectory(prefix='tracker-lobby-badge-', ignore_cleanup_errors=True) as directory:
        env = os.environ.copy()
        env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port), TRACKER_TEST_NO_STEAM='1')
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')], cwd=ROOT,
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url, timeout=1).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError('isolated server exited')
                    time.sleep(.1)
            else:
                raise RuntimeError('isolated server failed')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
                try:
                    for width in (1440, 900, 390):
                        check(browser, url, width)
                finally:
                    browser.close()
        finally:
            subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
            server.wait(timeout=10)


if __name__ == '__main__':
    main()
