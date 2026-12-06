"""Check session-only Steam/game name presentation on isolated fake data."""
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
    state = {
        'status': 'active', 'enabled': True, 'ping_mode': 'active',
        'world_host': {'peer_id': '76561198000000001', 'name': '<b>Nom en jeu</b>'},
        'peers': [{'id': '76561198000000001', 'name': 'Pseudo Steam',
                   'game_name': '<b>Nom en jeu</b>', 'role': 'host'}],
    }
    context.route('**/steam-peers', lambda route: route.fulfill(json=state))
    page = context.new_page()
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
        assert card.locator('.steam-peer-name').inner_text() == 'Pseudo Steam'
        game_name = card.locator('.steam-peer-game-name')
        assert game_name.inner_text() == '<b>Nom en jeu</b>'
        assert game_name.locator('b').count() == 0
        assert card.get_attribute('data-peer-role') is None
        assert card.locator('.steam-peer-host').is_hidden()
        assert card.get_attribute('aria-label') is None
        state['peers'][0]['lobby_host'] = True
        page.wait_for_function("() => document.querySelector('.steam-peer-item')?.dataset.peerRole === 'host'", timeout=8000)
        assert card.locator('.steam-peer-host').is_visible()
        state['peers'][0]['lobby_host'] = False
        page.wait_for_function("() => !document.querySelector('.steam-peer-item')?.dataset.peerRole", timeout=8000)
        assert card.locator('.steam-peer-host').is_hidden()
        if width == 1440:
            state['world_host'] = None
            colors = {'invader':'170, 45, 40', 'hunter':'40, 75, 170', 'ally':'178, 135, 52',
                      'cooperator':'165, 55, 105', 'duelist':'178, 135, 52'}
            for role, rgb in colors.items():
                state['peers'][0]['role'] = role
                page.wait_for_function("role => document.querySelector('.steam-peer-item')?.dataset.peerRole === role", arg=role, timeout=8000)
                assert rgb in card.evaluate('(node) => getComputedStyle(node).backgroundImage')
                assert card.locator('.steam-peer-role').count() == 0
            state['peers'][0]['role'] = None
            page.wait_for_function("() => !document.querySelector('.steam-peer-item')?.dataset.peerRole", timeout=8000)
            state['peers'][0]['role'] = 'hunter'
            page.wait_for_function("() => document.querySelector('.steam-peer-item')?.dataset.peerRole === 'hunter'", timeout=8000)
            page.evaluate("document.dispatchEvent(new CustomEvent('tracker-overlay-options-change', {detail:{show_role:false}}))")
            assert card.get_attribute('data-peer-role') is None
            page.evaluate("document.dispatchEvent(new CustomEvent('tracker-overlay-options-change', {detail:{show_role:true}}))")
            assert card.get_attribute('data-peer-role') == 'hunter'
        page.evaluate("launchLanguages('eng')")
        assert game_name.inner_text() == '<b>Nom en jeu</b>'
        page.evaluate("launchLanguages('fra')")
        assert game_name.inner_text() == '<b>Nom en jeu</b>'
        page.evaluate("document.body.classList.add('hide-steam-name')")
        assert game_name.is_visible()
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = 'http://127.0.0.1:' + str(port)
    with tempfile.TemporaryDirectory(prefix='tracker-peer-identity-', ignore_cleanup_errors=True) as directory:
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
