"""Verify tracking-feed scrolling with synthetic DOM changes, without a server."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def settle_scroll(page):
    """Wait for observer/animation frames, including asynchronous wheel input."""
    page.evaluate('window.scrollSample = null; window.scrollStableFrames = 0')
    page.wait_for_function('''() => {
        const sample = [feed.scrollTop, feed.scrollHeight, feed.clientHeight].join(',');
        window.scrollStableFrames = sample === window.scrollSample ? window.scrollStableFrames + 1 : 0;
        window.scrollSample = sample;
        return window.scrollStableFrames >= 4;
    }''')


def main():
    source = (ROOT / 'static/app.js').read_text(encoding='utf-8')
    scroll_code = source.split('function setupTrackingFeedScroll(feed) {', 1)[1].split('\n$(function() { setupTrackingFeedScroll', 1)[0]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page(viewport={'width': 900, 'height': 700})
            page.route('**/*', lambda route: route.abort())
            page.set_content('''<!doctype html><style>
                .cadreStats { height: 250px; width: 500px; overflow-y: auto; }
                .cadreStats p { height: 60px; margin: 0; }
                .cadreStats p.expanded { height: 180px; }
                </style><div class="cadreStats"></div>''')
            page.add_script_tag(content='function setupTrackingFeedScroll(feed) {' + scroll_code + '''
                const feed = document.querySelector('.cadreStats');
                for (let i=0; i<20; i++) feed.insertAdjacentHTML('beforeend', `<p>Event ${i}</p>`);
                setupTrackingFeedScroll(feed);
                feed.scrollTop = feed.scrollHeight;
            ''')
            settle_scroll(page)
            distance = "feed.scrollHeight - feed.clientHeight - feed.scrollTop"
            assert page.evaluate(distance) <= 1
            page.evaluate("feed.insertAdjacentHTML('beforeend', '<p>New event</p>')")
            settle_scroll(page)
            assert page.evaluate(distance) <= 1, 'new events should follow at the bottom'

            # Wheel scrolling up opts out even when updates continue to arrive.
            page.locator('.cadreStats').hover()
            page.mouse.wheel(0, -460)
            settle_scroll(page)
            before = page.evaluate('feed.scrollTop')
            assert page.evaluate(distance) > 32
            page.evaluate("feed.insertAdjacentHTML('beforeend', '<p>Another event</p>')")
            settle_scroll(page)
            assert page.evaluate('feed.scrollTop') == before

            # A changing state above the viewport preserves the visible anchor.
            anchor_before = page.evaluate('''() => {
                const rect = feed.getBoundingClientRect();
                const item = [...feed.children].find(p => p.getBoundingClientRect().bottom > rect.top);
                window.anchor = item;
                return item.getBoundingClientRect().top - rect.top;
            }''')
            page.evaluate("feed.firstElementChild.classList.add('expanded')")
            settle_scroll(page)
            anchor_after = page.evaluate('anchor.getBoundingClientRect().top - feed.getBoundingClientRect().top')
            assert abs(anchor_after - anchor_before) <= 1, (anchor_before, anchor_after)
            assert page.evaluate(distance) > 32

            # A delayed update cannot undo an intervening manual scroll.
            page.evaluate("setTimeout(() => feed.insertAdjacentHTML('beforeend', '<p>Delayed update</p>'), 80)")
            page.mouse.wheel(0, -120)
            page.wait_for_function("feed.lastElementChild.textContent === 'Delayed update'")
            settle_scroll(page)
            assert page.evaluate(distance) > 32

            # Returning to the bottom re-enables following, including resizing.
            page.evaluate('feed.scrollTop = feed.scrollHeight')
            settle_scroll(page)
            page.evaluate("feed.insertAdjacentHTML('beforeend', '<p>Resumed</p>')")
            settle_scroll(page)
            assert page.evaluate(distance) <= 1
            page.evaluate("feed.lastElementChild.classList.add('expanded')")
            settle_scroll(page)
            assert page.evaluate(distance) <= 1, 'status height changes should remain visible'
            page.evaluate("feed.style.height = '180px'")
            settle_scroll(page)
            assert page.evaluate(distance) <= 1, 'panel resize should preserve bottom following'
            # A scroll made after the DOM update but before the scheduled frame
            # still belongs to the reader, not to the auto-follow callback.
            page.evaluate("feed.insertAdjacentHTML('beforeend', '<p>Pending frame</p>'); feed.scrollTop -= 160")
            settle_scroll(page)
            assert page.evaluate(distance) > 32, 'a pending automatic scroll must not override user scrolling'
            print('Tracking feed scroll: reading position, new events and following verified.')
        finally:
            browser.close()


if __name__ == '__main__':
    main()
