"""Exercise the selected-character leaderboard reminder with fake local data.

Run in a project copy: the server has isolated APPDATA and runtime images and
all external requests are blocked. No real tracker or save is accessed.
"""
import json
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
NOTICE = '.sidebar-guidance .carde_info[info="online-leaderboard"]'
LANGUAGES = ['fra', *json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))]


def check(browser, url):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    context.route('**/*', lambda route: route.continue_()
                  if route.request.url.startswith(url + '/') else route.abort())
    settings = {'enabled': True, 'configured': True, 'state': 'idle',
                'steam_status_observe': False, 'steam_consent': False}
    posts = []

    def leaderboard_settings(route):
        if route.request.method == 'POST':
            posts.append(route.request.post_data_json)
        route.fulfill(json=settings)

    context.route('**/online-leaderboard/settings', leaderboard_settings)
    context.route('**/online-leaderboard/steam-status**',
                  lambda route: route.fulfill(json={'connected': True, 'confirmation_pending': False}))
    selected_character(context)
    context.route('**/characters/status', lambda route: route.fulfill(json={
        'state': 'ready', 'requires_selection': False, 'legacy_association_required': False,
        'selected': {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif',
                     'ranking_consent': None, 'starting_class': 'samurai'},
        'characters': []}))
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url, wait_until='load')
    try:
        card = page.locator(NOTICE)
        card.wait_for(state='visible')
        # The isolated app's startup can apply its language asynchronously.
        page.wait_for_timeout(1800)
        assert card.get_attribute('role') == 'button' and card.get_attribute('tabindex') == '0'
        assert page.locator('#profile_sidebar .profile-card').is_visible()
        assert page.locator('#profile_sidebar .profile-card-header').is_visible()
        assert page.locator('#profile_sidebar .sidebar-profile-name').is_visible()
        question = card.locator('[data-online="character_select_ranking_question"]')
        for language in LANGUAGES:
            page.evaluate('(code) => launchLanguages(code)', language)
            expected = page.evaluate('''code => code === 'fra'
                ? 'Autorisez-vous ce personnage à participer au classement ?'
                : ELDEN_UI_PACKS[code].modern.character_select_ranking_question''', language)
            assert question.inner_text() == expected, (language, question.inner_text(), expected)
        page.evaluate("() => launchLanguages('fra')")

        def select(consent, ident='5a2f5355-3ff2-4b20-85a6-3f12742384c1'):
            page.evaluate('''({consent, ident}) => {
                window.trackerSelectedCharacter = {id:ident,
                    name:'Fictif', ranking_consent:consent};
                window.dispatchEvent(new CustomEvent('tracker-character-selection',
                    {detail:window.trackerSelectedCharacter}));
            }''', {'consent': consent, 'ident': ident})

        select(True)
        card.wait_for(state='hidden')
        page.evaluate('''() => {
            window.trackerSelectedCharacter = null;
            window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}));
        }''')
        assert card.is_hidden(), 'An absent selection must not prompt for an unspecified character'
        # Changing characters in the running interface updates the reminder
        # immediately; the other character's agreement must not carry over.
        select(None, 'a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11')
        card.wait_for(state='visible')
        select(False, 'a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11')
        card.wait_for(state='visible')
        card.focus()
        page.keyboard.press('Enter')
        page.locator('.settings-panel').wait_for(state='visible')
        assert page.locator('.online-ranking-tab').evaluate("node => node.classList.contains('active_setting')")
        assert not page.locator('.online-dialog:not(.online-character-dialog)').is_visible(), 'Global consent dialog reopened for an already-enabled installation'
        assert page.locator('#online_enabled').locator('..').locator('.yes-no-control').is_visible()
        assert not posts, 'Opening the reminder must not change consent'
        select(True)
        card.wait_for(state='hidden')
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-character-reminder-', ignore_cleanup_errors=True) as directory:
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
                    check(browser, url)
                finally:
                    browser.close()
            print('Character leaderboard reminder: translations, selection changes and keyboard navigation passed.')
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == '__main__':
    main()
