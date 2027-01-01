"""Check real control positions with CSS zoom, an isolated server and fake data."""

import check_online_profile_notice as harness


SIZES = (
    (1440, 900, 100), (1093, 505, 115), (1024, 580, 130), (800, 520, 115),
    (761, 475, 130), (390, 640, 130), (320, 620, 130), (640, 360, 130),
)


def resize(page, size, language='fra'):
    width, height, scale = size
    page.set_viewport_size({'width': width, 'height': height})
    page.evaluate("""async ([scale, language]) => {
        const select = document.getElementById('display_scale');
        if (select.value !== String(scale)) {
            select.value = String(scale);
            select.dispatchEvent(new Event('change'));
        }
        if (uiCurrentLanguage() !== language) launchLanguages(language);
        document.body.classList.add('reduce-motion');
        await document.fonts.ready;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""", [scale, language])
    assert page.evaluate('parseFloat(getComputedStyle(document.documentElement).zoom)') == scale / 100


def check_visible(locator, case, clickable=False):
    """Measure before Playwright scrolls a target into view on click."""
    failures = locator.evaluate_all("""(nodes, clickable) => {
        if (!nodes.length) return ['missing'];
        return nodes.flatMap(el => {
            const r = el.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            if (r.width > 0 && r.height > 0 && r.left >= -1 && r.top >= -1 &&
                r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1 &&
                (!clickable || (el.contains(hit) && !el.disabled))) return [];
            return [[el.id || el.className || el.textContent, r.toJSON(), hit?.className]];
        });
    }""", clickable)
    assert not failures, (case, failures)


def check_settings_fields(page, tabs, size):
    """Compare rendered controls across tabs, including expanded groups and compound fields."""
    resize(page, size)
    page.locator('.btn_menu_settings[menu="0"]').click()
    reference = page.locator('#game_language').bounding_box()
    assert reference and reference['width'] > 100, size
    for tab in tabs.all():
        tab.click()
        errors = page.locator('.contente_settings:not(.hide)').evaluate("""(section, ref) => {
            const details = [...section.querySelectorAll('details:not([open])')];
            details.forEach(el => el.open = true);
            const fields = section.querySelectorAll([
                '.form_single_right:not(.auto_start) > :is(select, input[type=text], input[type=color], button, a, .form_plain, .settings-range)',
                '.yes-no-control', '.auto_start', '.form_single_right:has(> input[type=range])',
                '.stat-detail-row > strong', '.environment-row > strong', '#online_steam_state',
                '.online-participation-step button', '.history-data-settings button',
                '.notification-actions button', '.steam-settings-actions > *', '.form_btn > button'
            ].join(','));
            const errors = [];
            if (section.scrollWidth > section.clientWidth + 1) errors.push('horizontal overflow');
            let visible = 0;
            for (const field of fields) {
                const {x, width} = field.getBoundingClientRect();
                if (!width || field.closest('.settings-info')) continue;
                visible++;
                const paired = field.matches('#close_nav, #notification_reset, .steam-settings-actions a');
                if (Math.abs(width - ref.width) > 1 || (!paired && Math.abs(x - ref.x) > 1))
                    errors.push([field.id || field.className || field.tagName, x, width]);
            }
            details.forEach(el => el.open = false);
            return visible ? errors : ['no controls'];
        }""", reference)
        assert not errors, (size, tab.get_attribute('menu'), reference, errors)


def check_settings(page):
    resize(page, SIZES[0])
    page.evaluate('setSidebarOpen(true)')
    page.locator('#menu_button_settings').click()
    tabs = page.locator('.contente_header_settings .btn_menu_settings')
    assert tabs.count() == 11
    for size in SIZES:
        resize(page, size, 'deu')
        check_visible(tabs, size, clickable=True)
        toggle = page.locator('.app-header .main-menu + #sidebar_toggle')
        check_visible(toggle, size, clickable=True)
        assert toggle.evaluate("""el => {
            const menu = el.previousElementSibling.getBoundingClientRect();
            const header = el.parentElement.getBoundingClientRect();
            const button = el.getBoundingClientRect();
            return header.bottom - button.bottom <= 30 && button.bottom <= header.bottom &&
                (button.top >= menu.bottom - 1 || button.right <=
                 Math.min(...Array.from(el.previousElementSibling.children, item => item.getBoundingClientRect().left)));
        }"""), size
        assert page.evaluate("""() => {
            const active = document.querySelector('.active_setting').getBoundingClientRect();
            const nav = document.querySelector('.contente_header_settings');
            const box = nav.getBoundingClientRect();
            const marker = parseFloat(getComputedStyle(nav).getPropertyValue('--settings-marker'));
            const title = document.querySelector('.settings-section-title').getBoundingClientRect();
            const heading = document.querySelector('.settings-panel h1').getBoundingClientRect();
            const body = document.querySelector('.contente_settings:not(.hide)');
            const toggle = document.getElementById('sidebar_toggle').getBoundingClientRect();
            return title.bottom <= box.top + 1 && (heading.width < 2 ||
                title.top >= heading.bottom - 1 || title.left >= heading.right - 1) &&
                body.clientHeight > 70 && body.scrollWidth <= body.clientWidth + 1 &&
                (body.getBoundingClientRect().left >= toggle.right - 1 ||
                 body.getBoundingClientRect().top >= toggle.bottom - 1) &&
                parseFloat(getComputedStyle(document.querySelector('.app-content')).borderRightWidth) === 0 &&
                Math.abs(marker - (active.left + active.width / 2 - box.left) * 100 / box.width) < .1;
        }"""), size
        help_button = page.locator('.contente_settings:not(.hide) .settings-info-trigger').first
        help_button.focus()
        check_visible(page.locator('.settings-info:focus-within .settings-info-tooltip'), size)
        help_button.blur()
    assert page.locator('#sidebar_toggle').get_attribute('aria-expanded') == 'false'
    assert page.evaluate("localStorage.getItem('trackerProfileSidebarOpen')") == '1'
    resize(page, SIZES[0])
    assert page.locator('#sidebar_toggle').get_attribute('aria-expanded') == 'true'
    for size in (SIZES[0], (1920, 1080, 100), (390, 844, 100), (320, 620, 130)):
        check_settings_fields(page, tabs, size)
    resize(page, (320, 620, 130))
    for tab in tabs.all():
        tab.click()
        assert tab.get_attribute('aria-pressed') == 'true'
        body = page.locator('.contente_settings:not(.hide)')
        assert body.get_attribute('setting') == tab.get_attribute('menu')
        assert body.evaluate("""el => {
            const r = el.getBoundingClientRect();
            el.scrollTop = el.scrollHeight;
            return el.clientHeight > 70 && el.scrollTop + el.clientHeight >= el.scrollHeight - 1 &&
                [...el.querySelectorAll('button, select')].every(b => {
                    const box = b.getBoundingClientRect();
                    return !box.width || (box.left >= r.left - 1 && box.right <= r.right + 1);
                });
        }"""), tab.get_attribute('menu')
    page.locator('.diagnostics-tab').click()
    value = page.locator('.diagnostics-settings .yes-no-control span')
    for language in harness.LANGUAGES:
        assert value.evaluate("""(node, code) => {
            launchLanguages(code);
            const text = document.createRange();
            text.selectNodeContents(node);
            return text.getClientRects().length === 1 && node.scrollWidth <= node.clientWidth + 1;
        }""", language), language


def check_consent(context, page):
    selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif', 'ranking_consent': None}
    state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token',
             'characters': [], 'tracking_active': False, 'change_blocked': False}
    choices = []

    def save(route):
        choice = route.request.post_data_json['consent']
        choices.append(choice)
        selected['ranking_consent'] = choice
        route.fulfill(json={'success': True, 'status': state})

    context.route('**/characters/status', lambda route: route.fulfill(json=state))
    context.route('**/characters/consent', save)
    # First activation also opens the separate general terms after character consent.
    context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
        'enabled': False, 'configured': True, 'state': 'idle', 'steam_consent': False}))
    resize(page, SIZES[0])
    page.reload(wait_until='load')
    page.locator('#menu_button_settings').click()
    page.locator('.online-ranking-tab').click()
    toggle = page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first
    toggle.click()
    dialog = page.locator('.online-character-dialog')
    dialog.wait_for(state='visible')
    buttons = dialog.locator('.online-dialog-actions button')
    assert buttons.count() == 3
    for size in SIZES:
        resize(page, size)
        check_visible(dialog, size)
        check_visible(buttons, size, clickable=True)
    for language in harness.LANGUAGES:
        page.evaluate('code => launchLanguages(code)', language)
        check_visible(buttons, language, clickable=True)
    resize(page, (390, 640, 130))
    for action in ('close', 'yes', 'no'):
        if action != 'close':
            toggle.click()
        dialog.locator('[data-character-' + action + ']').click()
        dialog.wait_for(state='hidden')
        if action == 'yes':
            terms = page.locator('.online-dialog[open]')
            terms.wait_for()
            for size in SIZES:
                resize(page, size)
                check_visible(terms, size)
                check_visible(terms.locator('.online-dialog-actions button:visible'), size, clickable=True)
            page.locator('#online_cancel').click()
    assert choices == [True, False], choices


def check_pages(page):
    for name in ('history', 'players'):
        page.locator('#menu_button_' + name).click()
        panel = page.locator('#' + name + '_panel')
        for size in ((800, 520, 115), (390, 640, 130)):
            resize(page, size, 'deu')
            assert panel.locator('.players-header h1').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
            panel.locator('.players-filter-toggle').click()
            check_visible(panel.locator('.players-filter-dialog[open]'), (name, size))
            panel.locator('.players-filter-dialog-close').click()
    page.locator('.character-menu-trigger').click()
    dialog = page.locator('.character-dialog[open]')
    dialog.wait_for()
    for size in SIZES:
        resize(page, size)
        check_visible(dialog, size)
        assert dialog.locator('.character-dialog-content').evaluate('el => el.clientHeight >= 80'), size
    for language in ('rus', 'ukr'):
        resize(page, (640, 360, 130), language)
        assert dialog.evaluate('el => el.scrollHeight <= el.clientHeight + 1'), language
    page.keyboard.press('Escape')
    page.locator('#menu_button_captures').click()
    assert page.locator('.gallery-split').get_attribute('aria-pressed') == 'false'
    assert page.locator('.app-content .cadre').first.is_hidden()
    for button, class_name in (('.gallery-split', 'gallery-shared'), ('.gallery-density', 'gallery-compact')):
        toggle = page.locator(button)
        toggle.click()
        assert toggle.get_attribute('aria-pressed') == 'true'
        assert page.locator('.captures-panel.' + class_name).is_visible()
        toggle.click()
        assert toggle.get_attribute('aria-pressed') == 'false'
    page.evaluate("""() => {
        const canvas = document.createElement('canvas');
        canvas.width = 1920;
        canvas.height = 1080;
        const list = document.querySelector('.capture-scroll');
        list.replaceChildren();
        for (let i = 1; i <= 2; i++) {
            const card = document.createElement('div');
            card.className = 'para_capture victory_text';
            card.innerHTML = '<div class="img"><img src="' + canvas.toDataURL() + '"></div>' +
                '<div class="posted">' + i + '</div>';
            list.appendChild(card);
        }
    }""")
    for size in SIZES:
        resize(page, size)
        check_visible(page.locator('.capture-toolbar select'), size, clickable=True)
        assert page.locator('.capture-scroll').evaluate('el => el.clientHeight >= 60'), size
        page.locator('.capture-scroll .para_capture').first.click()
        check_visible(page.locator('.capture-viewer-content button'), size)
        page.locator('.capture-viewer-next').click()
        assert page.locator('.capture-viewer-card .posted').inner_text() == '2'
        page.locator('.capture-viewer-close').click()


def check(browser, url):
    context, page, _, errors = harness.scenario(browser, url, state='idle')
    try:
        page.wait_for_selector('.sprit', state='detached')
        check_settings(page)
        check_consent(context, page)
        check_pages(page)
        assert not errors, errors
        print('Responsive layout, zoom and consent passed', len(SIZES), 'sizes and', len(harness.LANGUAGES), 'languages')
    finally:
        context.close()


if __name__ == '__main__':
    harness.check = check
    harness.main()
