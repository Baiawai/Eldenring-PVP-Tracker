"""Exercise shared help in a scrolling dialog on keyboard and touch, with fake data."""
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
chrome = r'C:\Program Files\Google\Chrome\Application\chrome.exe'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=chrome, headless=True)
    try:
        for width, height, touch in ((1024, 768, False), (320, 640, True)):
            context = browser.new_context(viewport={'width': width, 'height': height}, has_touch=touch)
            page = context.new_page()
            page.set_content('''<dialog class="leaderboard-player-dialog"><div class="leaderboard-player-card">
                <div style="height:300px"></div><div id="host"></div><div style="height:300px"></div>
                </div></dialog>''')
            page.add_style_tag(path=str(root / 'static/players.css'))
            page.add_style_tag(path=str(root / 'static/leaderboard.css'))
            page.add_script_tag(path=str(root / 'static/ui-i18n.js'))
            page.evaluate('''() => {
                const button = window.createTrackerInfoButton(() => 'Explication fictive sans données personnelles.', () => 'Score');
                document.querySelector('#host').append(button);
                document.querySelector('dialog').showModal();
            }''')
            button = page.locator('.tracker-info-button')
            button.scroll_into_view_if_needed()
            if touch:
                button.tap()
            else:
                button.focus()
            tooltip = page.locator('#tracker-info-tooltip')
            assert tooltip.is_visible()
            assert tooltip.inner_text() == 'Explication fictive sans données personnelles.'
            assert button.get_attribute('aria-describedby') == 'tracker-info-tooltip'
            assert 'Score' in button.get_attribute('aria-label')
            box = tooltip.bounding_box()
            assert box['x'] >= 0 and box['y'] >= 0 and box['x'] + box['width'] <= width + 1 and box['y'] + box['height'] <= height + 1
            page.keyboard.press('Escape')
            assert not tooltip.is_visible() and page.locator('dialog').evaluate('(dialog) => dialog.open')
            context.close()
        print('Tooltip keyboard, touch, modal scrolling and viewport verified.')
    finally:
        browser.close()
