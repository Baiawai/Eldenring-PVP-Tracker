"""Verify the direct character action with synthetic local state only."""
import os
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def source(name):
    return (ROOT / 'static' / name).read_text(encoding='utf-8')


def check(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    page.set_content('''<!doctype html><html lang="fr"><head></head><body>
      <div class="app-header" style="opacity:1"><img class="app-logo" alt="Tracker" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='180' height='60'%3E%3Ctext x='90' y='33' text-anchor='middle' fill='%23d3b77b' font-size='15'%3EELDEN PVP TRACKER%3C/text%3E%3C/svg%3E">
        <ul class="main-menu"><li class="active">Suivi</li><li>Captures</li><li>Classement</li>
          <li>Statistiques</li><li>Joueurs</li><li>Historique</li><li>Configuration</li><li>Informations</li></ul>
      </div><main class="app-content"><button id="outside">Zone principale</button></main>
    </body></html>''')
    for filename in ('style.css', 'stats-page.css', 'app-typography.css', 'character-selection.css'):
        page.add_style_tag(content=source(filename))
    page.add_style_tag(content='.app-header .app-logo { content:normal !important; }')
    page.add_script_tag(content=source('character-selection.js'))
    page.evaluate('''() => {
        window.fixture = {state:'ready', requires_selection:false, tracking_active:false,
            characters:[{slot_index:0, name:'Fictif', level:42, candidates:[]}]};
        window.statusCalls = 0;
        window.picker = TrackerCharacterSelection.mount({autoLoad:false, api:{
            status:async () => { window.statusCalls++; return structuredClone(window.fixture); }
        }});
    }''')
    trigger = page.locator('.character-menu-trigger')
    assert trigger.count() == 1
    assert trigger.evaluate("node => node === document.querySelector('.main-menu > li:last-child')")
    assert trigger.get_attribute('aria-label') == 'Personnage'
    assert trigger.get_attribute('role') == 'button' and trigger.get_attribute('tabindex') == '0'
    assert trigger.get_attribute('aria-haspopup') == 'dialog' and trigger.get_attribute('aria-controls') == 'character-dialog'
    assert trigger.get_attribute('aria-expanded') == 'false'
    assert page.locator('.character-menu-popup').count() == 0
    assert trigger.evaluate("node => getComputedStyle(node).textTransform") == 'uppercase'
    # The shared menu animates style changes when the stylesheet is injected;
    # compare the settled appearance rather than an intermediate transition.
    page.wait_for_function('''() => {
        const node = document.querySelector('.character-menu-trigger');
        const a = getComputedStyle(node), b = getComputedStyle(node.previousElementSibling);
        return ['fontFamily','fontSize','paddingTop','paddingLeft','backgroundColor'].every(k => a[k] === b[k]);
    }''')
    trigger.scroll_into_view_if_needed()
    trigger.click()
    dialog = page.locator('.character-dialog')
    page.wait_for_selector('.character-card')
    assert dialog.is_visible() and trigger.get_attribute('aria-expanded') == 'true'
    assert page.locator('.main-menu li.active').text_content() == 'Suivi'
    assert page.evaluate('window.statusCalls') == 1
    page.keyboard.press('Escape')
    assert dialog.is_hidden() and trigger.get_attribute('aria-expanded') == 'false'
    assert trigger.evaluate('node => node === document.activeElement')
    for key in ('Enter', 'Space'):
        trigger.focus()
        page.keyboard.press(key)
        page.wait_for_selector('.character-card')
        assert dialog.is_visible()
        assert page.locator('#character-dialog-help').is_hidden()
        page.keyboard.press('Escape')
        assert dialog.is_hidden() and trigger.evaluate('node => node === document.activeElement')
    page.evaluate('window.fixture.tracking_active = true')
    trigger.click()
    # Previewing another character is allowed while tracking. Saving is locked.
    page.wait_for_function("window.statusCalls === 4")
    assert dialog.is_visible() and page.locator('.character-card input').is_enabled()
    assert page.locator('.character-dialog-submit').is_disabled()
    page.keyboard.press('Escape')
    assert dialog.is_hidden()
    page.evaluate("window.fixture = {state:'loading', requires_selection:true}")
    trigger.click()
    page.wait_for_function("window.statusCalls === 5")
    page.keyboard.press('Escape')
    page.evaluate("window.fixture = {state:'no_save', requires_selection:true}")
    page.wait_for_function("window.statusCalls === 6")
    assert dialog.is_hidden() and trigger.evaluate('node => node === document.activeElement')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    path = Path(tempfile.gettempdir()) / f'eldentracker-character-menu-{width}.png'
    page.screenshot(path=str(path))
    return path


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page()
            for size in ((1366, 768), (390, 844), (320, 360)):
                print(check(page, *size))
        finally:
            browser.close()


if __name__ == '__main__':
    main()
