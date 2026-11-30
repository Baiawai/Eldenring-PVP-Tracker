"""Exercise the real guide with simulated character changes and responses."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
source = (root / 'static/app.js').read_text(encoding='utf-8')
start = source.index('// Introductory guide:')
end = source.index('// Upgrade the sidebar even when', start)
guide = source[start:end]
chrome = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=str(chrome), headless=True)
    try:
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        page.set_content('''<div class="profile-sidebar"><div class="cadreInfo">
            <div class="sidebar-scoreboard"></div><div class="sidebar-last"></div>
            <div class="sidebar-summary"></div></div></div><ul class="main-menu"><li id="start">Start</li></ul>''')
        page.evaluate('''() => {
            window.text_active = ['Start'];
            window.answer = {first_capture:true, first_event:true};
            window.replies = [];
            window.fetch = () => {
                const next = window.replies.shift() || {state:{...window.answer}, delay:0};
                return new Promise(resolve => setTimeout(() => resolve({ok:true, status:200,
                    json:() => Promise.resolve(next.state)}), next.delay));
            };
        }''')
        page.add_script_tag(content=guide)
        card = page.locator('.onboarding-card')
        page.wait_for_function("document.querySelector('.onboarding-card').hidden === true")

        page.evaluate('''() => {
            window.answer = {first_capture:false, first_event:true};
            window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'new-character'}}));
        }''')
        page.wait_for_function("document.querySelector('.onboarding-card').hidden === false")
        assert page.locator('.sidebar-scoreboard').get_attribute('hidden') is None
        card.click()
        assert page.locator('.onboarding-dialog').is_visible()
        page.locator('.onboarding-close').click()
        assert not card.is_hidden()

        page.evaluate('''() => {
            window.answer = {first_capture:null, first_event:true};
            window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'unknown-character'}}));
        }''')
        page.wait_for_function("document.querySelector('.onboarding-card').hidden === true")
        assert page.locator('.sidebar-scoreboard').get_attribute('hidden') is None

        # The slower response for the old character must not affect the new one.
        page.evaluate('''() => {
            window.replies.push({state:{first_capture:true,first_event:true},delay:500});
            window.replies.push({state:{first_capture:false,first_event:true},delay:20});
            window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:'old-character'}}));
            setTimeout(() => window.dispatchEvent(new CustomEvent('tracker-character-selection',
                {detail:{id:'latest-character'}})), 30);
        }''')
        page.wait_for_function("document.querySelector('.onboarding-card').hidden === false")
        page.wait_for_timeout(650)
        assert not card.is_hidden(), 'A stale response overwrote the selected character'
        print('Character guide: visibility, unknown data, dialog, selection and stale responses verified.')
    finally:
        browser.close()
