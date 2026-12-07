"""Check translated settings and preview without playing real sound."""
import re

import check_online_profile_notice as harness
from selected_character_fixture import selected_character


def check(browser, url, cached_template=False):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    if cached_template:
        def old_template(route):
            response = route.fetch()
            body = response.text()
            body, buttons = re.subn(r'\s*<button[^>]*class="btn_menu_settings notifications-settings-tab"[^>]*>.*?</button>', '', body, count=1)
            body, panels = re.subn(r'\s*</div>\s*<div class="contente_settings notification-settings hide" setting="10"[^>]*>', '', body, count=1)
            assert buttons == panels == 1
            route.fulfill(response=response, body=body)
        context.route(url + '/', old_template)
    selected_character(context)
    state = {'defense_invader': False, 'arena_assembled': False, 'invasion_started': False, 'sound': 'bell'}
    tracking_state = {'monitor_error': False, 'game_hidden': False, 'monitor_stop': False}
    previews = []
    def settings(route):
        if route.request.method == 'POST':
            data = route.request.post_data_json
            state[data['name']] = data['value']
        route.fulfill(json={'request': 'success', 'settings': state})
    def preview(route):
        previews.append(route.request.post_data_json['sound'])
        route.fulfill(json={'request': 'success'})
    def tracking(route):
        if route.request.method == 'POST':
            from urllib.parse import parse_qs
            data = parse_qs(route.request.post_data)
            tracking_state[data['kind'][0]] = data['enabled'][0] == 'true'
        route.fulfill(json={'request': 'success', 'settings': tracking_state})
    context.route('**/sound-notifications', settings)
    context.route('**/sound-notifications/preview', preview)
    context.route('**/tracking-notifications', tracking)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(url, wait_until='load')
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="10"]').click()
        select = page.locator('#sound_effect')
        select.wait_for(state='visible')
        assert page.locator('.btn_menu_settings[menu="0"] + .btn_menu_settings[menu="10"]').count() == 1
        for field in ('notify_monitor_error', 'notify_game_hidden', 'notify_monitor_stop',
                      'sound_defense_invader', 'sound_arena_assembled', 'sound_invasion_started', 'sound_effect'):
            assert page.locator(f'.contente_settings[setting="10"] #{field}').count() == 1, field
            assert page.locator(f'.contente_settings[setting="0"] #{field}').count() == 0, field
        page.wait_for_function("() => !document.querySelector('#sound_effect').disabled")
        assert previews == []
        for language in harness.LANGUAGES:
            page.evaluate('(code) => launchLanguages(code)', language)
            expected = page.evaluate("code => code === 'fra' ? 'Alertes sonores' : ELDEN_UI_PACKS[code].modern.sound_notifications_title", language)
            assert page.locator('.sound-settings-title').inner_text() == expected
            expected_tab = page.evaluate("code => code === 'fra' ? 'Notifications' : ELDEN_UI_PACKS[code].modern.settings_tab_notifications", language)
            assert page.locator('.btn_menu_settings[menu="10"]').get_attribute('aria-label') == expected_tab
            assert page.locator('.settings-section-title').inner_text() == expected_tab
        page.evaluate("() => launchLanguages('fra')")
        page.wait_for_function("() => !document.querySelector('#notify_monitor_error').disabled")
        page.locator('#notify_monitor_error').locator('..').locator('.yes-no-control button').last.click()
        page.wait_for_function("() => document.querySelector('#notify_monitor_error').checked")
        assert tracking_state == {'monitor_error': True, 'game_hidden': False, 'monitor_stop': False}
        page.locator('#sound_defense_invader').locator('..').locator('.yes-no-control button').last.click()
        page.wait_for_function("() => document.querySelector('#sound_defense_invader').checked")
        assert state['defense_invader'] and not state['arena_assembled'] and not state['invasion_started']
        select.select_option('chime')
        page.wait_for_function("() => !document.querySelector('#sound_effect').disabled")
        assert state['sound'] == 'chime' and previews == ['chime']
        assert not errors, errors
    finally:
        context.close()

    context = browser.new_context(viewport={'width': 390, 'height': 844})
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    selected_character(context)
    context.route('**/sound-notifications', settings)
    page = context.new_page()
    try:
        page.goto(url, wait_until='load')
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="10"]').click()
        page.locator('#sound_effect').wait_for(state='visible')
        assert page.locator('.sound-settings-title').is_visible()
        assert page.locator('#sound_effect').evaluate('e => e.getBoundingClientRect().width > 0')
        assert page.locator('.contente_header_settings').evaluate('''nav => {
            const bounds = nav.getBoundingClientRect();
            return [...nav.querySelectorAll('.btn_menu_settings')].every(button => {
                const rect = button.getBoundingClientRect();
                return rect.width > 0 && rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1;
            });
        }''')
    finally:
        context.close()


if __name__ == '__main__':
    def check_both(browser, url):
        check(browser, url)
        check(browser, url, cached_template=True)
    harness.check = check_both
    harness.main()
    print('Sound settings and preview passed in all interface languages.')
