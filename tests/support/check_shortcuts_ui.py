"""Exercise shortcut controls with a simulated endpoint and isolated app data."""
import check_online_profile_notice as harness


def check(browser, url):
    for width in (1440, 390):
        context, page, _, errors = harness.scenario(browser, url, viewport={'width': width, 'height': 844})
        requests = []
        responses = [
            (200, {'ok': True, 'status': 'created'}),
            (200, {'ok': True, 'status': 'already_available'}),
            (409, {'ok': False, 'error': 'already_exists'}),
            (500, {'ok': False, 'error': 'failed'}),
            (400, {'ok': False, 'error': 'unavailable'}),
        ]

        def shortcuts(route):
            requests.append(route.request.post_data_json)
            status, body = responses.pop(0)
            route.fulfill(status=status, json=body)

        context.route('**/shortcuts', shortcuts)
        try:
            page.evaluate("() => launchLanguages('fra')")
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="0"]').click()
            desktop, menu = page.locator('#shortcut_desktop'), page.locator('#shortcut_start_menu')
            desktop.wait_for(state='visible')
            desktop.focus()
            page.keyboard.press('Enter')
            page.wait_for_function("() => document.querySelector('#shortcut_desktop_status').textContent === 'Raccourci créé.'")
            menu.click()
            page.wait_for_function("() => document.querySelector('#shortcut_start_menu_status').textContent.includes('déjà disponible')")
            desktop.click()
            page.wait_for_function("() => document.querySelector('#shortcut_desktop_status').textContent.includes('existe déjà')")
            desktop.click()
            page.wait_for_function("() => document.querySelector('#shortcut_desktop_status').textContent.includes('Impossible')")
            desktop.click()
            page.wait_for_function("() => document.querySelector('#shortcut_desktop_status').textContent.includes('pas disponible')")
            assert requests == [{'target': 'desktop'}, {'target': 'start_menu'}, {'target': 'desktop'},
                                {'target': 'desktop'}, {'target': 'desktop'}]
            for button in (desktop, menu):
                assert button.is_enabled()
                assert button.evaluate('(el) => el.getBoundingClientRect().right <= innerWidth + 1')
                assert button.evaluate('(el) => !!el.getAttribute("aria-labelledby") && !!el.getAttribute("aria-describedby")')
            assert not errors, errors
        finally:
            context.close()


if __name__ == '__main__':
    harness.check = check
    harness.main()
    print('Shortcut settings passed with synthetic responses at desktop and mobile sizes.')
