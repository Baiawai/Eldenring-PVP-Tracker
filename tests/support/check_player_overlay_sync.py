"""Playwright checks: player-card visibility follows saved overlay options.

The server uses private APPDATA and redirected runtime images. Steam peers,
avatars and profile actions are synthetic, and external requests are blocked.
"""
import os
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
LANGUAGES = ['fra', *json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))]
FIELDS = {
    'show_avatars': '.steam-peer-avatar',
    'show_player_name': '.steam-peer-name',
    'show_tracker_user': '.steam-peer-tracker-user',
    'show_steam_id': '.steam-peer-id',
    'show_country': '.steam-peer-country',
    'show_ping': '.steam-peer-ping',
    'show_ping_average': '.steam-peer-ping-detail',
    'show_jitter': '.steam-peer-jitter',
    'show_latency_risk': '.steam-peer-latency-risk',
    'show_stability': '.steam-peer-stability',
    'show_ping_spikes': '.steam-peer-ping-spikes',
    'show_packet_delivery': '.steam-peer-packet-delivery',
    'show_duration': '.steam-peer-duration',
    'show_player_stats': '.steam-peer-encounters',
}
ALWAYS_VISIBLE = {'show_player_name', 'show_country', 'show_ping'}


def options(page):
    return page.evaluate("async () => (await (await fetch('/overlay-settings')).json()).options")


def set_option(page, name, value):
    page.locator('#overlay_custom_' + name).evaluate('''(node, value) => {
        node.checked = value;
        node.dispatchEvent(new Event('change', {bubbles:true}));
    }''', value)
    page.wait_for_function('''async ([name, value]) =>
        (await (await fetch('/overlay-settings', {cache:'no-store'})).json()).options[name] === value''',
        arg=[name, value])


def field_is_visible(card, selector):
    """Respect visibility up to the card, even while its page panel is inactive."""
    node = card.locator(selector)
    assert node.count() == 1, (selector, node.count())
    return node.evaluate("""element => {
        const card = element.closest('.steam-peer-item');
        for (let node = element; node && node !== card.parentElement; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (node.hidden || style.display === 'none' || style.visibility === 'hidden') return false;
        }
        return true;
    }""")


def run(browser, base, width, height):
    context = browser.new_context(viewport={'width': width, 'height': height})
    external = []
    def restrict(route):
        if route.request.url.startswith(base + '/'):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()
    context.route('**/*', restrict)
    peer_id = '76561198000000001'
    peer = {'id': peer_id, 'name': 'Player Test', 'ping': 42, 'average_ping': 47,
            'network': {'risk': 1, 'stability': 1, 'spikes': 1, 'samples': 10, 'delivery': 98.5},
            'jitter': 4, 'quality': .93, 'connected_seconds': 123, 'avatar_available': False,
            'country_code': 'FR', 'role': 'hunter', 'tracker_member': True, 'encounters': 8}
    calls = {'profile': [], 'peer': dict(peer)}
    def steam(route):
        route.fulfill(json={'status': 'active', 'enabled': True, 'ping_mode': 'steam_only',
                            'mode_id': 'Arena', 'world_host': None, 'peers': [calls['peer']]})
    def profile(route):
        calls['profile'].append(route.request.post_data)
        route.fulfill(json={'request': 'success'})
    context.route('**/steam-peers', steam)
    context.route('**/steam-profile', profile)
    context.route('**/characters/status', lambda route: route.fulfill(json={
        'state': 'ready', 'requires_selection': False, 'selected': None, 'characters': []
    }))
    # Serve a cached older template containing the removed P2P controls while
    # loading current scripts, as can happen without a tracker restart.
    def cached_template(route):
        response = route.fetch()
        html = response.text()
        anchor = '<div class="form_single"><label class="form_single_left" for="steam_peer_enabled"'
        assert anchor in html
        old_rows = ''.join('<div class="form_single"><label for="{0}">old</label>'
                           '<input type="checkbox" id="{0}"></div>'.format(name)
                           for name in ('steam_show_name', 'steam_show_country', 'steam_show_ping'))
        route.fulfill(response=response, body=html.replace(anchor, old_rows + anchor, 1))
    context.route(base + '/', cached_template)
    page = context.new_page()
    page.add_init_script("""localStorage.setItem('trackerSteamDisplayPreferences',
        JSON.stringify({showName:false, showCountry:false, showPing:false}));""")
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(base, wait_until='load')
        page.wait_for_selector('.sprit', state='detached', timeout=30000)
        for name in ('steam_show_name', 'steam_show_country', 'steam_show_ping'):
            assert page.locator('#' + name).count() == 0
        page.evaluate("""() => {
            document.querySelector('.presentation').style.display = 'none';
            document.querySelector('.live').style.display = 'block';
            launchLanguages('fra');
        }""")
        page.wait_for_selector('.steam-peer-item', state='attached')
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="8"]').click()
        page.wait_for_function("() => !document.querySelector('#overlay_custom_show_avatars').disabled")
        page.locator('.overlay-custom-group').evaluate_all('(groups) => groups.forEach(group => group.open = true)')
        card = page.locator('.steam-peer-item').first
        assert page.locator('#overlay_custom_show_rank').count() == 0
        assert page.locator('#overlay_custom_show_quality').count() == 0
        # An old saved choice or stale options event cannot restore this field.
        page.evaluate("""() => document.dispatchEvent(new CustomEvent('tracker-overlay-options-change',
            {detail:{...window.trackerOverlayOptions, show_quality:true}}))""")
        assert card.locator('.steam-peer-quality').count() == 0
        for name in ALWAYS_VISIBLE:
            assert page.locator('#overlay_custom_' + name).count() == 1
        assert card.locator('.steam-peer-rank').count() == 0
        # The full synthetic peer must make every configurable field available.
        for name in FIELDS:
            set_option(page, name, True)
        for name, selector in FIELDS.items():
            assert field_is_visible(card, selector), (width, name, 'not shown')
        set_option(page, 'show_role', True)
        assert card.get_attribute('data-peer-role') == 'hunter'
        assert card.locator('.steam-peer-role').count() == 0
        # Both interfaces should present the same data in this sequence. Keep
        # the expectations literal so a changed translation or format cannot
        # silently mask a divergence from the overlay.
        expected_fields = [
            ('.steam-peer-name', 'Player Test'),
            ('.steam-peer-ping', '42 ms'),
            ('.steam-peer-tracker-user', 'Utilisateur du tracker'),
            ('.steam-peer-id', 'SteamID : ' + peer_id),
            ('.steam-peer-duration', 'Connexion : 00:02:03'),
            ('.steam-peer-ping-detail', 'Ping moyen : 47 ms'),
            ('.steam-peer-jitter', 'Variation du ping : 4 ms'),
            ('.steam-peer-latency-risk', 'Risque de latence · Modéré'),
            ('.steam-peer-stability', 'Stabilité · Variable'),
            ('.steam-peer-ping-spikes', 'Pics de latence · 1/10'),
            ('.steam-peer-packet-delivery', 'Paquets reçus dans l’ordre · 98,5 %'),
            ('.steam-peer-encounters', 'Nombre de rencontres : 8'),
            ('.steam-peer-country', 'France'),
        ]
        for selector, expected in expected_fields:
            actual = card.locator(selector).text_content().strip()
            assert actual == expected, (width, selector, actual, expected)
        for language in LANGUAGES:
            page.evaluate('(language) => uiApplyLanguage(language)', language)
            expected = page.evaluate('''language => {
                const words = ELDEN_UI_PACKS[language]?.modern || {
                    hunter:'Chasseur', tracker_user_badge:'Utilisateur du tracker', steam_peer_duration:'Connexion',
                    steam_peer_ping_average:'Ping moyen', steam_peer_jitter:'Variation du ping',
                    network_risk:'Risque de latence', network_risk_1:'Modéré', network_stability:'Stabilité',
                    network_stability_1:'Variable', network_spikes:'Pics de latence', network_delivery:'Paquets reçus dans l’ordre',
                    overlay_encounter_count:'Nombre de rencontres'};
                return {'.steam-peer-tracker-user':words.tracker_user_badge,
                    '.steam-peer-latency-risk':words.network_risk + ' · ' + words.network_risk_1,
                    '.steam-peer-stability':words.network_stability + ' · ' + words.network_stability_1,
                    '.steam-peer-ping-spikes':words.network_spikes + ' · 1/10',
                    '.steam-peer-packet-delivery':words.network_delivery + ' · ' + (98.5).toLocaleString(document.documentElement.lang) + ' %',
                    '.steam-peer-duration':words.steam_peer_duration + ' : 00:02:03',
                    '.steam-peer-ping-detail':words.steam_peer_ping_average + ' : 47 ms',
                    '.steam-peer-jitter':words.steam_peer_jitter + ' : 4 ms',
                    '.steam-peer-encounters':words.overlay_encounter_count + ' : 8'};
            }''', language)
            for selector, value in expected.items():
                assert card.locator(selector).text_content().strip() == value, (width, language, selector)
        page.evaluate("() => uiApplyLanguage('fra')")
        for (previous, _), (following, _) in zip(expected_fields, expected_fields[1:]):
            ordered = card.evaluate('''(card, [previous, following]) =>
                !!(card.querySelector(previous).compareDocumentPosition(card.querySelector(following))
                   & Node.DOCUMENT_POSITION_FOLLOWING)''', [previous, following])
            assert ordered, (width, previous, following, 'unexpected field order')
        initial = options(page)
        # General overlay visibility and enabling it are separate settings:
        # neither should suppress player details in the application.
        set_option(page, 'show_peers', False)
        assert all(field_is_visible(card, selector) for selector in FIELDS.values())
        set_option(page, 'show_peers', True)
        page.locator('#game_overlay_enabled').evaluate('''node => {
            node.checked = false; node.dispatchEvent(new Event('change', {bubbles:true}));
        }''')
        page.wait_for_function("async () => !(await (await fetch('/overlay-settings')).json()).enabled")
        assert all(field_is_visible(card, selector) for selector in FIELDS.values())
        page.locator('#game_overlay_enabled').evaluate('''node => {
            node.checked = true; node.dispatchEvent(new Event('change', {bubbles:true}));
        }''')
        page.wait_for_function("async () => (await (await fetch('/overlay-settings')).json()).enabled")
        # Each setting controls only its field, and the change is persisted.
        for name, selector in FIELDS.items():
            set_option(page, name, False)
            assert field_is_visible(card, selector) == (name in ALWAYS_VISIBLE), (width, name)
            for other, other_selector in FIELDS.items():
                if other != name:
                    assert field_is_visible(card, other_selector), (width, name, 'also hid', other)
            set_option(page, name, True)
            assert field_is_visible(card, selector), (width, name, 'not restored')

        # Legacy classes and stale option events cannot hide the mandatory fields.
        for body_class, selector in [('hide-steam-name', '.steam-peer-name'),
                                     ('hide-steam-ping', '.steam-peer-ping'),
                                     ('hide-steam-country', '.steam-peer-country')]:
            page.evaluate('(name) => document.body.classList.add(name)', body_class)
            assert field_is_visible(card, selector), (width, body_class)
            page.evaluate('(name) => document.body.classList.remove(name)', body_class)
            assert field_is_visible(card, selector), (width, body_class)
        page.evaluate("""() => document.dispatchEvent(new CustomEvent('tracker-overlay-options-change',
            {detail:{...window.trackerOverlayOptions, show_player_name:false, show_country:false, show_ping:false}}))""")
        for name in ALWAYS_VISIBLE:
            assert field_is_visible(card, FIELDS[name]), (width, name, 'hidden by a stale event')

        # Changes are reflected immediately, before the server confirms the save.
        page.evaluate('''() => {
            window.__originalTestFetch = window.fetch;
            window.__releaseTestSave = null;
            window.fetch = async function(input, init) {
                if (input === '/overlay-settings' && init?.method === 'POST' && init?.headers?.['Content-Type'] === 'application/json') {
                    await new Promise(resolve => { window.__releaseTestSave = resolve; });
                }
                return window.__originalTestFetch.call(this, input, init);
            };
        }''')
        page.locator('#overlay_custom_show_role').evaluate('''node => {
            node.checked = false; node.dispatchEvent(new Event('change', {bubbles:true}));
        }''')
        page.wait_for_function('() => window.__releaseTestSave !== null')
        assert card.get_attribute('data-peer-role') is None, (width, 'not applied before save')
        assert options(page)['show_role'] is True
        page.evaluate('() => window.__releaseTestSave()')
        page.wait_for_function("async () => !(await (await fetch('/overlay-settings')).json()).options.show_role")
        page.evaluate('() => { window.fetch = window.__originalTestFetch; }')
        set_option(page, 'show_role', True)
        assert card.get_attribute('data-peer-role') == 'hunter'

        # A failed save restores both the control and the player card.
        page.evaluate('''() => {
            window.__originalTestFetch = window.fetch;
            window.fetch = async function(input, init) {
                if (input === '/overlay-settings' && init?.method === 'POST' && init?.headers?.['Content-Type'] === 'application/json') {
                    return new Response('{}', {status:503, headers:{'Content-Type':'application/json'}});
                }
                return window.__originalTestFetch.call(this, input, init);
            };
        }''')
        page.locator('#overlay_custom_show_ping').evaluate('''node => {
            node.checked = false; node.dispatchEvent(new Event('change', {bubbles:true}));
        }''')
        page.wait_for_function("() => document.querySelector('.overlay-custom-status').textContent.length > 0")
        assert page.locator('#overlay_custom_show_ping').is_checked()
        assert field_is_visible(card, FIELDS['show_ping'])
        assert options(page)['show_ping'] is True
        page.evaluate('() => { window.fetch = window.__originalTestFetch; }')

        # A persisted mixture is restored on reload, not reset by the peer poll.
        for name in ('show_avatars', 'show_player_name', 'show_country', 'show_ping', 'show_jitter', 'show_player_stats'):
            set_option(page, name, False)
        saved = options(page)
        page.reload(wait_until='load')
        page.wait_for_selector('.sprit', state='detached', timeout=30000)
        page.wait_for_selector('.steam-peer-item', state='attached')
        page.wait_for_function("() => !document.querySelector('#overlay_custom_show_avatars').disabled")
        card = page.locator('.steam-peer-item').first
        for name, selector in FIELDS.items():
            assert field_is_visible(card, selector) == (saved[name] or name in ALWAYS_VISIBLE), (width, name, 'reload')
        assert options(page) == saved
        assert all(initial[key] == saved[key] for key in initial if key not in
                   ('show_avatars', 'show_player_name', 'show_country', 'show_ping', 'show_jitter', 'show_player_stats'))

        # An unavailable observation must never fabricate values. Role is
        # omitted and the encounter count indicates it is unavailable.
        calls['peer'] = {'id': peer_id, 'name': 'Player Test', 'ping': None,
                         'network': {'samples': 0, 'risk': None, 'stability': None, 'spikes': None, 'delivery': None},
                         'average_ping': None, 'jitter': None, 'quality': None,
                         'connected_seconds': None, 'avatar_available': False, 'country_code': None}
        page.reload(wait_until='load')
        page.wait_for_selector('.steam-peer-item', state='attached')
        page.wait_for_function("() => !document.querySelector('#overlay_custom_show_avatars').disabled")
        card = page.locator('.steam-peer-item').first
        assert card.get_attribute('data-peer-role') is None
        assert card.locator('.steam-peer-latency-risk').get_attribute('data-level') == 'unknown'
        for field in ('show_stability', 'show_ping_spikes', 'show_packet_delivery'):
            assert not field_is_visible(card, FIELDS[field])
        assert not field_is_visible(card, FIELDS['show_tracker_user'])
        assert card.locator('.steam-peer-rank').count() == 0
        assert card.locator('.steam-peer-quality').count() == 0
        assert not field_is_visible(card, FIELDS['show_player_stats'])  # saved as off above
        set_option(page, 'show_player_stats', True)
        assert field_is_visible(card, FIELDS['show_player_stats'])
        count_label = page.evaluate("() => window.uiT('overlay_encounter_count', 'Nombre de rencontres')")
        assert card.locator(FIELDS['show_player_stats']).text_content() == count_label + ' : —'
        # Zero is a known value and must not be treated as unavailable.
        calls['peer']['encounters'] = 0
        page.reload(wait_until='load')
        page.wait_for_selector('.steam-peer-item', state='attached')
        page.wait_for_function("() => !document.querySelector('#overlay_custom_show_avatars').disabled")
        card = page.locator('.steam-peer-item').first
        assert field_is_visible(card, FIELDS['show_player_stats'])
        assert card.locator(FIELDS['show_player_stats']).text_content() == count_label + ' : 0'
        assert not errors, errors
        assert not external, external
        print('Player overlay settings passed:', width, flush=True)
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = 'http://127.0.0.1:' + str(port)
    with tempfile.TemporaryDirectory(prefix='tracker-player-options-', ignore_cleanup_errors=True) as directory:
        environment = os.environ.copy()
        environment.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port))
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')], cwd=ROOT,
                                  env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(base, timeout=1).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError('isolated server exited')
                    time.sleep(.1)
            else:
                raise RuntimeError('isolated server failed')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
                try:
                    for width, height in ((1440, 900), (390, 844)):
                        run(browser, base, width, height)
                finally:
                    browser.close()
        finally:
            subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
            server.wait(timeout=10)


if __name__ == '__main__':
    main()
