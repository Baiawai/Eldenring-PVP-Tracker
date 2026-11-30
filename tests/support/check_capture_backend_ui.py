"""The retired capture switch stays absent, including cached HTML and mobile."""
import check_online_profile_notice as harness
from selected_character_fixture import selected_character


def check(browser, url):
    for width in (1440, 390):
        context = browser.new_context(viewport={'width': width, 'height': 900})
        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
        selected_character(context)
        requests = []
        def obsolete_endpoint(route):
            requests.append(route.request.method)
            route.fulfill(json={'mode': 'screen', 'running': False, 'status': {'backend': 'waiting', 'reason': ''}})
        context.route('**/capture-backend', obsolete_endpoint)
        if width == 390:
            def cached_html(route):
                response = route.fetch()
                html = response.text()
                marker = '<script src="/static/capture-backend.js">'
                assert marker in html
                html = html.replace(marker, '<div class="capture-backend-settings"><input id="capture_background" type="checkbox"></div>' + marker)
                route.fulfill(response=response, body=html)
            context.route(url + '/', cached_html)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            page.goto(url, wait_until='load')
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="2"]').click()
            page.locator('#notification_manual').locator('..').wait_for(state='visible')
            for language in harness.LANGUAGES:
                page.evaluate('(code) => launchLanguages(code)', language)
                assert page.locator('#capture_background').count() == 0
                assert page.locator('.capture-backend-settings').count() == 0
            assert requests == [], requests
            assert not errors, errors
        finally:
            context.close()


if __name__ == '__main__':
    harness.check = check
    harness.main()
