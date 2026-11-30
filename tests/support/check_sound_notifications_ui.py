"""Check translated settings and preview without playing real sound."""
import check_online_profile_notice as harness
from selected_character_fixture import selected_character


def check(browser, url):
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    selected_character(context)
    state = {'defense_invader': False, 'arena_assembled': False, 'invasion_started': False, 'sound': 'bell'}
    previews = []
    def settings(route):
        if route.request.method == 'POST':
            data = route.request.post_data_json
            state[data['name']] = data['value']
        route.fulfill(json={'request': 'success', 'settings': state})
    def preview(route):
        previews.append(route.request.post_data_json['sound'])
        route.fulfill(json={'request': 'success'})
    context.route('**/sound-notifications', settings)
    context.route('**/sound-notifications/preview', preview)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(url, wait_until='load')
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="0"]').click()
        select = page.locator('#sound_effect')
        select.wait_for(state='visible')
        page.wait_for_function("() => !document.querySelector('#sound_effect').disabled")
        assert previews == []
        for language in harness.LANGUAGES:
            page.evaluate('(code) => launchLanguages(code)', language)
            expected = page.evaluate("code => code === 'fra' ? 'Alertes sonores' : ELDEN_UI_PACKS[code].modern.sound_notifications_title", language)
            assert page.locator('.sound-settings-title').inner_text() == expected
        page.evaluate("() => launchLanguages('fra')")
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
        page.locator('.btn_menu_settings[menu="0"]').click()
        page.locator('#sound_effect').wait_for(state='visible')
        assert page.locator('.sound-settings-title').is_visible()
        assert page.locator('#sound_effect').evaluate('e => e.getBoundingClientRect().width > 0')
    finally:
        context.close()


if __name__ == '__main__':
    harness.check = check
    harness.main()
    print('Sound settings and preview passed in all interface languages.')
