"""Exercise the real settings UI with synthetic startup state; never register with Windows."""
import check_online_profile_notice as harness


def check(browser, url):
    for width in (1440, 390):
        context = browser.new_context(viewport={'width': width, 'height': 900})
        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        context.route('**/characters/status', lambda route: route.fulfill(json={
            'state': 'ready', 'requires_selection': False, 'legacy_association_required': False,
            'selected': {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'starting_class': 'samurai'},
            'characters': []}))
        context.route('**/character-data-scope-status', lambda route: route.fulfill(json={'supported': False}))
        def init(route):
            response = route.fetch()
            body = response.json()
            if response.ok and 'character_id' in body:
                body['character_id'] = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'
            route.fulfill(response=response, json=body)
        context.route('**/init?**', init)
        state = {'enabled': False, 'running': False, 'startup_state': 'disabled', 'reason': None}
        writes = []
        def setting(route):
            if route.request.method == 'POST':
                writes.append(route.request.post_data_json)
                state.update(enabled=route.request.post_data_json['enabled'], reason=None)
            route.fulfill(json={'request': 'success', **state})
        context.route('**/game-launcher', setting)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            page.goto(url, wait_until='load')
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="0"]').click()
            row = page.locator('#steam_game_launch_row')
            row.wait_for(state='visible')
            page.wait_for_function("() => !document.querySelector('#steam_game_launch').disabled")
            assert not writes
            for language in harness.LANGUAGES:
                page.evaluate('(code) => launchLanguages(code)', language)
                expected = page.evaluate("code => code === 'fra' ? 'Un petit lanceur démarre avec Windows. « Quitter » reste valable jusqu’à la prochaine ouverture du jeu.' : ELDEN_UI_PACKS[code].modern.game_launcher_help", language)
                assert page.locator('#steam_game_launch_retry_hint').text_content() == expected
            page.evaluate("() => launchLanguages('fra')")
            row.locator('.yes-no-control button').last.click()
            page.wait_for_function("() => document.querySelector('#steam_game_launch').checked && !document.querySelector('#steam_game_launch').disabled")
            assert writes == [{'enabled': True}]
            row.locator('.yes-no-control button').first.focus()
            page.keyboard.press('Enter')
            page.wait_for_function("() => !document.querySelector('#steam_game_launch').checked")
            assert writes[-1] == {'enabled': False}
            # Only our synthetic response changes; the real registry is untouched.
            state.update(enabled=True, reason='disabled_by_user')
            page.reload(wait_until='load')
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="0"]').click()
            page.wait_for_function("() => document.querySelector('#steam_game_launch_status').textContent.includes('Windows')")
            assert page.locator('#steam_game_launch_retry').is_visible()
            assert page.locator('#steam_game_launch').is_enabled()
            assert row.evaluate('(node) => node.getBoundingClientRect().right <= window.innerWidth + 1')
            row.scroll_into_view_if_needed()
            page.screenshot(path=str(harness.ROOT / 'build/game-launcher' / ('settings-' + str(width) + '.png')))
            assert not errors, errors
        finally:
            context.close()


if __name__ == '__main__':
    harness.check = check
    harness.main()
    print('Game launcher settings passed at desktop/mobile sizes in all 30 interface languages.')
