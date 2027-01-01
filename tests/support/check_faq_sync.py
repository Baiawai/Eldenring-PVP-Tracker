"""Compare rendered FAQ copy in an isolated tracker and the local website."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright
from selected_character_fixture import selected_character

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def rendered(page, selector):
    return page.locator(selector).evaluate('''list => Object.fromEntries(
        Array.from(list.querySelectorAll('[data-i18n]'), node => [node.dataset.i18n, node.textContent.trim()]))''')


def check(browser, url, website):
    catalog = json.loads((ROOT / 'application/locales/faq.json').read_text(encoding='utf-8'))
    packs = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
    context = browser.new_context(viewport={'width': 1440, 'height': 1000})
    allowed = (url + '/', website + '/') if website else (url + '/',)
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(allowed) else route.abort())
    selected_character(context)

    def cached_template(route):
        response = route.fetch()
        html = re.sub(r'<details class="faq-item"><summary data-i18n="faq_q_(?:2[4-9]|3[0-3])".*?</details>', '', response.text(), flags=re.S)
        html = re.sub(r'(data-i18n="faq_a_06">)[^<]*', r'\1Obsolete interval setting.', html)
        html = re.sub(r'(data-i18n="faq_a_18">)[^<]*', r'\1Obsolete participation steps.', html)
        route.fulfill(response=response, body=html)

    context.route(url + '/', cached_template)
    app = context.new_page()
    site = context.new_page() if website else None
    pages = [(app, '#information_panel .faq-list')]
    if site:
        pages.append((site, '#faq .faq-list'))
    app.goto(url + '/', wait_until='load')
    # The first-run language is applied while the splash is still visible.
    # Wait for the same point at which a player can choose a language.
    app.wait_for_selector('.sprit', state='detached', timeout=30000)
    app.locator('#menu_button_information').evaluate('node => node.click()')
    app.wait_for_function("document.querySelectorAll('#information_panel .faq-item').length === 33")
    codes = {'fra': 'fr', 'chi': 'zh-cn', 'zht': 'zh-tw', 'spaar': 'es-mx'}
    for language, expected in catalog['languages'].items():
        app.evaluate('(code) => launchLanguages(code)', language)
        actual = rendered(app, '#information_panel .faq-list')
        assert actual == expected, ('tracker', language, {key: (actual.get(key), value) for key, value in expected.items() if actual.get(key) != value})
        if site:
            code = codes.get(language, packs.get(language, {}).get('html_lang', '')).lower()
            site.goto(website + '/?site_language=' + code + '#faq', wait_until='load')
            site.wait_for_function('expected => window.siteI18n?.texts?.faq_q_24 === expected', arg=expected['faq_q_24'])
            assert rendered(site, '#faq .faq-list') == expected, ('website', language)
        for page, selector in pages:
            order = page.locator(selector + ' summary').evaluate_all("nodes => nodes.map(node => node.dataset.i18n.slice(-2))")
            assert order == catalog['order'], (language, order)
        print(language, 'matches', flush=True)
    for page, selector in pages:
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator(selector + ' details').evaluate_all('items => items.forEach(item => item.open = true)')
        assert page.locator(selector + ' details').evaluate_all('items => items.every(item => item.scrollWidth <= item.clientWidth + 1)')
    answer = app.locator('#information_panel [data-i18n="faq_a_18"]')
    for language in catalog['languages']:
        app.evaluate('(code) => launchLanguages(code)', language)
        assert answer.evaluate('node => node.clientWidth > 0 && node.scrollWidth <= node.clientWidth + 1'), language
    context.unroute_all(behavior='wait')
    context.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--website', default='http://127.0.0.1:8000')
    parser.add_argument('--tracker-only', action='store_true', help='Check the local app against the catalog without a website.')
    args = parser.parse_args()
    if not re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):\d+', args.website):
        raise SystemExit('Use a local HTTP website')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-faq-ui-', ignore_cleanup_errors=True) as folder:
        env = dict(os.environ, APPDATA=folder, LOCALAPPDATA=folder, TRACKER_TEST_PORT=str(port), TRACKER_TEST_NO_STEAM='1')
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')], cwd=ROOT, env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        url = 'http://127.0.0.1:' + str(port)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url, timeout=1).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError('Isolated tracker stopped')
                    time.sleep(.1)
            else:
                raise RuntimeError('Isolated tracker did not start')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
                try:
                    check(browser, url, None if args.tracker_only else args.website)
                finally:
                    browser.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    print('33 FAQs match in all 30 languages, including cached app templates and narrow layouts.')


if __name__ == '__main__':
    main()
