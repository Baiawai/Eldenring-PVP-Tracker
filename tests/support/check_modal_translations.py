"""Check guide and leaderboard dialog translations in an isolated browser."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

from check_online_profile_notice import CHROME, ROOT

LANGUAGES = ['fra', *json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))]
CONSENT_PARAGRAPHS = [
    ['online_consent_summary'], ['online_steam_login_required', 'online_steam_identity_consent'],
    ['online_conditions_label'], ['online_consent_text'], ['online_event_notice'],
    ['online_event_new_only'], ['online_presence_notice'],
    ['tracker_member_privacy'], ['online_sharing_details'], ['rich_data_details'],
    ['observation_data_details', 'observation_data_future_only'], ['online_player_content_risk'],
]


def check_decision_layout(dialog, language):
    assert dialog.evaluate('''dialog => {
        const text = dialog.querySelector('#online_dialog_text');
        const actions = dialog.querySelector('.online-dialog-actions');
        const visible = el => {
            const rect = el.getBoundingClientRect();
            return rect.width && rect.height && rect.top >= 0 && rect.bottom <= innerHeight &&
                rect.left >= 0 && rect.right <= innerWidth && el.scrollWidth <= el.clientWidth + 1;
        };
        return visible(text) && text.getBoundingClientRect().bottom <= actions.getBoundingClientRect().top &&
            [...actions.querySelectorAll('button:not([hidden])')].every(visible);
    }'''), language


def mock_character(context):
    character_id = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'
    context.route('**/characters/status', lambda route: route.fulfill(json={
        'state': 'ready', 'snapshot_token': 'fixture', 'requires_selection': False,
        'legacy_association_required': False,
        'selected': {'id': character_id, 'name': 'Fixture', 'starting_class': 'samurai', 'ranking_consent': True},
        'characters': []}))
    context.route('**/character-data-scope-status', lambda route: route.fulfill(json={'supported': False}))
    context.route('**/local-migration-status', lambda route: route.fulfill(json={'state': None}))

    def init(route):
        response = route.fetch()
        body = response.json()
        if response.ok and 'character_id' in body:
            body['character_id'] = character_id
        route.fulfill(response=response, json=body)

    context.route('**/init?**', init)


def change_language(page, language):
    page.evaluate('''async language => {
        launchLanguages(language);
        await new Promise(resolve => setTimeout(resolve, 10));
    }''', language)


def check_retention(page):
    writes = []
    def save(route):
        writes.append(route.request.post_data)
        route.fulfill(json={'settings': {'captures': 30, 'steam': 0}})

    page.route('**/retention-settings', save)
    dialog = page.locator('dialog.tracker-destructive[open]')
    for kind in ('steam', 'captures'):
        field = page.locator('#retention_' + kind)
        assert field.input_value() == '0'
        field.evaluate("e => { e.value = '30'; e.dispatchEvent(new Event('change')); }")
        dialog.wait_for(state='visible')
        assert dialog.locator('.tracker-cancel').evaluate('el => document.activeElement === el')
        for language in LANGUAGES:
            change_language(page, language)
            words = page.evaluate('''kind => [uiT('retention_' + kind, document.querySelector('label[for="retention_' + kind + '"]').textContent),
                uiT('retention_confirm', 'Les données plus anciennes seront supprimées au prochain démarrage. Continuer ?')]''', kind)
            assert dialog.locator('h2').text_content() == words[0], language
            assert words[1] in dialog.locator('p').text_content(), language
            assert dialog.evaluate('d => d.scrollWidth <= d.clientWidth && d.scrollHeight <= d.clientHeight'), language
        page.keyboard.press('Escape')
        page.wait_for_function('kind => document.getElementById("retention_" + kind).value === "0"', arg=kind)
        assert not writes
    change_language(page, 'fra')
    field.evaluate("e => { e.value = '30'; e.dispatchEvent(new Event('change')); }")
    with page.expect_response('**/retention-settings'):
        dialog.locator('.tracker-accept').click()
    page.wait_for_function("() => !document.getElementById('retention_captures').disabled")
    assert writes == ['kind=captures&days=30']
    assert field.input_value() == '30'


def check_consent(page):
    # This character has already agreed. The invitation resumes at the terms.
    page.wait_for_function('''() => {
        const invitation = document.querySelector('.carde_info[info="online-leaderboard"]');
        return invitation && !invitation.hidden;
    }''')
    # The sidebar is collapsed at the mobile test viewport.
    page.evaluate('() => document.querySelector(\'.carde_info[info="online-leaderboard"]\').click()')
    dialog = page.locator('.online-dialog')
    dialog.wait_for(state='visible')
    assert dialog.get_attribute('data-action') == 'participation'
    terms = dialog.locator('[data-terms]:not([hidden])')
    assert dialog.locator('details[open]').count() == 0
    dialog.locator('[data-terms="sharing"]').click()
    assert dialog.locator('[data-terms="encounters"]').is_visible()
    french = {
        'title': page.locator('#online_dialog_title').text_content(),
        'body': terms.all_text_contents(),
        'cancel': page.locator('#online_cancel').text_content(),
        'accept': page.locator('#online_accept').text_content(),
    }
    # Simulate an in-flight action and a retained code: translation must not
    # reset them, reopen the dialog, or change its action or nonce.
    page.evaluate('''() => {
        document.getElementById('online_accept').disabled = true;
        document.getElementById('online_steam_code').value = '12345678';
        document.querySelector('.online-dialog').dataset.transitionNonce = 'fixture';
    }''')
    for language in LANGUAGES:
        change_language(page, language)
        actual = [page.locator('#online_dialog_title').text_content(),
                  terms.all_text_contents(),
                  page.locator('#online_cancel').text_content(),
                  page.locator('#online_accept').text_content()]
        if language == 'fra':
            expected = [french['title'], french['body'], french['cancel'], french['accept']]
        else:
            expected = page.evaluate(r'''([language, paragraphs]) => {
                const words = ELDEN_UI_PACKS[language].modern;
                const text = paragraphs.map(keys => keys.map(key => words[key]).join(' '));
                return [words.online_consent_title, text,
                        words.online_cancel, words.online_accept];
            }''', [language, CONSENT_PARAGRAPHS])
        assert actual == expected, (language, actual, expected)
        assert dialog.locator('[data-terms="encounters"]').is_visible()
        check_decision_layout(dialog, language)
        assert dialog.is_visible() and dialog.get_attribute('data-action') == 'participation'
        assert dialog.get_attribute('data-transition-nonce') == 'fixture'
        assert page.locator('#online_accept').is_disabled()
        assert page.locator('#online_steam_code').input_value() == '12345678'

    # Revalidation uses the same consent copy but a different action.
    page.evaluate("() => document.querySelector('.online-dialog').dataset.action = 'revalidate'")
    change_language(page, 'eng')
    assert dialog.get_attribute('data-action') == 'revalidate'
    assert page.locator('#online_dialog_title').text_content() == page.evaluate("ELDEN_UI_PACKS.eng.modern.online_consent_title")
    assert page.locator('#online_accept').is_disabled()

    # Exercise the recovery rendering branch without contacting Steam.  The
    # selected installation, typed code and disabled state must survive.
    page.evaluate('''() => {
        const dialog = document.querySelector('.online-dialog');
        dialog.dataset.action = 'steam'; dialog.dataset.step = 'recovery_choose';
        const select = document.getElementById('online_recovery_select');
        select.hidden = false;
        select.replaceChildren(new Option('Choisir une installation', ''), new Option('Fixture', 'one'));
        select.value = 'one';
    }''')
    for language in LANGUAGES:
        change_language(page, language)
        select = page.locator('#online_recovery_select')
        label = page.evaluate('''language => ELDEN_UI_PACKS[language]?.modern.online_recovery_placeholder
                                    || 'Choisir une installation' ''', language)
        assert select.get_attribute('aria-label') == label, language
        assert select.locator('option[value=""]').text_content() == label, language
        assert select.input_value() == 'one'
        assert page.locator('#online_steam_code').input_value() == '12345678'
        assert page.locator('#online_accept').is_disabled()
    page.evaluate("() => document.querySelector('.online-dialog').close()")


def check_disabling(page):
    page.wait_for_selector('#online_steam_login_button:not([hidden])', state='attached')
    change_language(page, 'fra')
    # Exercise the retained disable-rendering branch without starting a real
    # Steam login: a blocked popup keeps the connection attempt synchronous.
    page.evaluate("() => { window.open = () => null; document.getElementById('online_steam_login_button').click(); }")
    page.locator('.online-dialog').wait_for(state='visible')
    page.evaluate("() => document.getElementById('online_keep').click()")
    dialog = page.locator('.online-dialog')
    dialog.wait_for(state='visible')
    assert dialog.get_attribute('data-disabling') == '1'
    french = [page.locator('#online_dialog_title').text_content(),
              page.locator('#online_dialog_text').text_content(),
              page.locator('#online_cancel').text_content(),
              page.locator('#online_keep').text_content(),
              page.locator('#online_accept').text_content()]
    page.evaluate("() => document.getElementById('online_accept').disabled = true")
    for language in LANGUAGES:
        change_language(page, language)
        actual = [page.locator('#online_dialog_title').text_content(),
                  page.locator('#online_dialog_text').text_content(),
                  page.locator('#online_cancel').text_content(),
                  page.locator('#online_keep').text_content(),
                  page.locator('#online_accept').text_content()]
        expected = french if language == 'fra' else page.evaluate('''language => {
            const words = ELDEN_UI_PACKS[language].modern;
            return [words.online_disable_title, words.online_disable_text, words.online_cancel,
                    words.online_keep, words.online_remove];
        }''', language)
        assert actual == expected, (language, actual, expected)
        assert dialog.is_visible() and dialog.get_attribute('data-disabling') == '1'
        check_decision_layout(dialog, language)
        assert page.locator('#online_accept').is_disabled()
        assert not page.locator('#online_keep').is_hidden()
    page.evaluate("() => document.querySelector('.online-dialog').close()")


def check_guide(page):
    change_language(page, 'fra')
    page.wait_for_selector('.onboarding-card:not([hidden])', state='attached')
    page.evaluate("() => document.querySelector('.onboarding-card').click()")
    dialog = page.locator('.onboarding-dialog')
    dialog.wait_for(state='visible')
    keys = ['onboarding_profile', 'onboarding_steam', 'onboarding_duel']
    titles = ['profile_capture_title', 'online_title', 'arena']
    for index, key in enumerate(keys):
        change_language(page, 'fra')
        french = {
            'description': dialog.locator('.onboarding-description').text_content(),
            'title': dialog.locator('h3').text_content(),
            'previous': dialog.locator('.onboarding-previous').text_content(),
            'next': dialog.locator('.onboarding-next').text_content(),
            'close': dialog.locator('.onboarding-close').get_attribute('aria-label'),
        }
        for language in LANGUAGES:
            change_language(page, language)
            actual = [dialog.locator('.onboarding-description').text_content(),
                      dialog.locator('h3').text_content(),
                      dialog.locator('.onboarding-previous').text_content(),
                      dialog.locator('.onboarding-next').text_content(),
                      dialog.locator('.onboarding-close').get_attribute('aria-label')]
            if language == 'fra':
                expected = list(french.values())
            else:
                expected = page.evaluate('''([language, key, title, last]) => {
                    const words = ELDEN_UI_PACKS[language].modern;
                    return [words[key], words[title], words.online_previous,
                            words[last ? 'initialization_close' : 'online_next'], words.initialization_close];
                }''', [language, key, titles[index], index == 2])
            assert actual == expected, (index, language, actual, expected)
            assert dialog.is_visible()
            assert dialog.get_attribute('dir') == ('rtl' if language == 'ara' else 'ltr')
        if index < 2:
            page.evaluate("() => document.querySelector('.onboarding-next').click()")
    page.evaluate("() => document.querySelector('.onboarding-close').click()")


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-modal-i18n-', ignore_cleanup_errors=True) as directory:
        env = os.environ.copy()
        env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port))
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
                    for width, height in [(1440, 900), (390, 844)]:
                        context = browser.new_context(viewport={'width': width, 'height': height})
                        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
                        context.route('**/onboarding-status', lambda route: route.fulfill(json={'first_capture': False, 'first_event': False}))
                        context.route('**/retention-settings', lambda route: route.fulfill(json={'settings': {'captures': 0, 'steam': 0}}))
                        context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={'enabled': False, 'configured': True, 'state': 'idle', 'steam_status_observe': False}))
                        mock_character(context)
                        page = context.new_page()
                        errors = []
                        page.on('pageerror', lambda error: errors.append(str(error)))
                        page.goto(url, wait_until='load')
                        page.wait_for_selector('.onboarding-card:not([hidden])', state='attached', timeout=10000)
                        page.wait_for_selector('.sprit', state='detached', timeout=30000)
                        change_language(page, 'fra')
                        check_retention(page)
                        check_consent(page)
                        check_guide(page)
                        assert not errors, errors
                        print(f'{width}x{height}: consent and guide translated in all {len(LANGUAGES)} languages')
                        context.close()

                        context = browser.new_context(viewport={'width': width, 'height': height})
                        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
                        context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={'enabled': True, 'configured': True, 'state': 'idle', 'steam_status_observe': False}))
                        mock_character(context)
                        page = context.new_page()
                        page.goto(url, wait_until='load')
                        page.wait_for_selector('.sprit', state='detached', timeout=30000)
                        check_disabling(page)
                        print(f'{width}x{height}: disable dialog translated in all {len(LANGUAGES)} languages')
                        context.close()
                finally:
                    browser.close()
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
