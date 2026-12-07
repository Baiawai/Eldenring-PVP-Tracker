"""Exercise per-character consent in settings without live data or network."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright
from check_online_profile_notice import CHROME, ROOT, scenario


def check(browser, url, width):
    context, page, _, errors = scenario(browser, url, state='idle', viewport={'width': width, 'height': 800})
    try:
        page.evaluate("() => launchLanguages('fra')")
        selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif', 'ranking_consent': None}
        state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token',
                 'characters': [], 'tracking_active': False, 'change_blocked': False}
        calls = []
        stop_calls = []
        stop_failure = {'enabled': False}
        release = {'remaining': 0, 'transient_seen': 0}

        def character_status(route):
            if release['remaining']:
                release['remaining'] -= 1
                release['transient_seen'] += 1
                if not release['remaining']:
                    state.update(change_blocked=False, snapshot_token='test-token')
            route.fulfill(json=state)
        context.route('**/characters/status', character_status)

        def stop(route):
            stop_calls.append(route.request.method)
            if stop_failure['enabled']:
                route.fulfill(status=500, json={'request': 'error'})
                return
            state.update(tracking_active=False, active_combat=False, change_blocked=True, snapshot_token='')
            release['remaining'] = 3  # The worker releases its lock asynchronously.
            route.fulfill(json={'request': 'success'})
        context.route('**/stop', stop)

        def save(route):
            body = route.request.post_data_json
            calls.append(body)
            expected = {'character_id': selected['id'], 'consent': body['consent'],
                        'snapshot_token': state.get('snapshot_token') or ''}
            assert body == expected
            selected['ranking_consent'] = body['consent']
            route.fulfill(json={'success': True, 'status': state})
        context.route('**/characters/consent', save)
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        # Participation is the sole choice for the selected character.
        assert page.locator('.online-character-row [data-online="character_select_ranking_question"]').count() == 0
        assert page.locator('[data-online="rich_data_label"]').count() == 0
        assert page.locator('[data-online="observation_data_label"]').count() == 0
        toggle = page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        assert not page.locator('#online_enabled').is_checked()
        toggle.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert page.locator('.online-character-dialog').count() == 1
        dialog.wait_for(state='visible')
        assert 'Fictif' in dialog.inner_text()
        assert 'Steam' in dialog.inner_text() and 'publiée peut rester en ligne' in dialog.inner_text()
        dialog.locator('[data-character-yes]').click()
        dialog.wait_for(state='hidden')
        page.wait_for_function("() => document.querySelector('#online_enabled').checked")
        assert calls[-1]['consent'] is True
        toggle.click()
        dialog.wait_for(state='visible')
        assert dialog.locator('[data-character-yes]').get_attribute('aria-pressed') == 'true'
        dialog.locator('[data-character-no]').click()
        dialog.wait_for(state='hidden')
        assert calls[-1]['consent'] is False
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        # Opening the consent dialog stops active tracking and waits for the
        # released character status before allowing a decision.
        selected['ranking_consent'] = True
        state.update(tracking_active=True, active_combat=True, change_blocked=True, snapshot_token='')
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.wait_for_function("() => document.querySelector('#online_enabled').checked && !document.querySelector('#online_enabled').disabled")
        toggle.click()
        dialog.wait_for(state='visible')
        page.wait_for_function("() => !document.querySelector('[data-character-yes]').disabled")
        assert stop_calls == ['POST'], stop_calls
        assert release['transient_seen'] >= 3, release
        assert dialog.locator('[data-character-yes]').is_enabled()
        assert dialog.locator('[data-character-no]').is_enabled()
        assert dialog.locator('.online-character-error').inner_text() == 'Le suivi a été arrêté.'
        dialog.locator('[data-character-no]').click()
        dialog.wait_for(state='hidden')
        assert calls[-1] == {'character_id': selected['id'], 'consent': False, 'snapshot_token': 'test-token'}
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        # Failure must not pretend tracking stopped or grant consent, and the
        # user can still close the dialog or refuse participation.
        stop_failure['enabled'] = True
        state.update(tracking_active=True, active_combat=True, change_blocked=True, snapshot_token='')
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        toggle.click()
        dialog.wait_for(state='visible')
        page.wait_for_function("() => document.querySelector('.online-character-error').textContent.trim().length > 0")
        assert stop_calls == ['POST', 'POST'], stop_calls
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_enabled()
        assert dialog.locator('.online-character-error').inner_text().strip()
        assert len(calls) == 3, calls
        dialog.locator('[data-character-close]').click()
        stop_failure['enabled'] = False
        state['tracking_active'] = False
        state['active_combat'] = False
        state['change_blocked'] = False
        state['snapshot_token'] = ''
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        toggle.click()
        dialog.wait_for(state='visible')
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_enabled()
        assert stop_calls == ['POST', 'POST'], stop_calls
        dialog.locator('[data-character-close]').click()
        state['snapshot_token'] = 'test-token'
        selected.update(id='ab4a1553-3f22-4ea0-8721-af56d74b5678', name='Autre', ranking_consent=None)
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        toggle.click()
        dialog.wait_for(state='visible')
        assert 'Autre' in dialog.inner_text()
        dialog.locator('[data-character-close]').click()
        assert not errors, errors
    finally:
        context.close()


def check_selection_changes_while_stopping(browser, url):
    context, page, _, errors = scenario(browser, url, state='idle')
    try:
        page.evaluate("() => launchLanguages('fra')")
        first = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Premier', 'ranking_consent': None}
        second = {'id': 'ab4a1553-3f22-4ea0-8721-af56d74b5678', 'name': 'Deuxième', 'ranking_consent': None}
        state = {'state': 'ready', 'selected': first, 'snapshot_token': 'test-token',
                 'characters': [], 'tracking_active': True, 'active_combat': True, 'change_blocked': True}
        stop_calls, consent_calls = [], []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))

        def stop(route):
            stop_calls.append(route.request.method)
            # Simulate another tab choosing a different character before the
            # stop completes and the dialog refreshes its status.
            state.update(selected=second, tracking_active=False, active_combat=False,
                         change_blocked=False, snapshot_token='second-token')
            route.fulfill(json={'request': 'success'})
        context.route('**/stop', stop)
        context.route('**/characters/consent', lambda route: (consent_calls.append(route.request.post_data_json),
                                                             route.fulfill(json={'success': True, 'status': state})))
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        dialog.wait_for(state='visible')
        page.wait_for_function("() => document.querySelector('.online-character-error').textContent.includes('personnage sélectionné a changé')")
        assert stop_calls == ['POST'], stop_calls
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_disabled()
        assert not consent_calls
        dialog.locator('[data-character-close]').click()
        assert not errors, errors
    finally:
        context.close()


def check_first_activation(browser, url):
    context, page, _, errors = scenario(browser, url, state='idle')
    try:
        selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif', 'ranking_consent': None}
        state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token', 'characters': [],
                 'tracking_active': False, 'change_blocked': False}
        calls = []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))
        def save(route):
            body = route.request.post_data_json
            calls.append(body)
            selected['ranking_consent'] = body['consent']
            route.fulfill(json={'success': True, 'status': state})
        context.route('**/characters/consent', save)
        context.route('**/online-leaderboard/settings', lambda route: route.fulfill(json={
            'enabled': False, 'configured': True, 'state': 'idle', 'steam_consent': False}))
        page.reload(wait_until='load')
        page.wait_for_function("() => document.querySelector('.online-main-status') !== null")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        toggle = page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first
        toggle.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert page.locator('.online-character-dialog').count() == 1
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-yes]').click()
        page.locator('.online-dialog').wait_for(state='visible')
        page.locator('#online_cancel').click()
        assert page.locator('#online_enabled').is_checked()
        assert len(calls) == 1 and calls[0]['consent'] is True
        toggle.click()
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-no]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        assert len(calls) == 2 and calls[-1]['consent'] is False, calls
        assert not errors, errors
    finally:
        context.close()


def check_existing_participation_no_reconsent(browser, url, width):
    context, page, _, errors = scenario(browser, url, state='idle', viewport={'width': width, 'height': 800})
    try:
        page.evaluate("() => launchLanguages('fra')")
        selected = {'id': '5a2f5355-3ff2-4b20-85a6-3f12742384c1', 'name': 'Fictif',
                    'ranking_consent': True, 'ranking_consent_update_required': True,
                    'ranking_bundle_pending': True,
                    'observation_consent': {'available': True, 'allowed': False, 'decided': True, 'delete_pending': False},
                    'rich_consent': {'allowed': False, 'decided': True, 'delete_pending': False}}
        state = {'state': 'ready', 'selected': selected, 'snapshot_token': 'test-token',
                 'characters': [], 'tracking_active': False, 'change_blocked': False}
        calls = []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))
        context.route('**/characters/consent', lambda route: (calls.append(route.request.post_data_json), route.fulfill(json={'success': True, 'status': state})))
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.wait_for_timeout(1600)
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert not dialog.is_visible(), 'Existing participation must not request new consent'
        assert not calls
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => document.querySelector('#online_enabled').checked")
        notice = page.locator('.online-sharing-notice')
        notice.wait_for(state='visible')
        assert 'attente de synchronisation' in notice.inner_text()
        assert page.locator('[data-online="rich_data_label"]').count() == 0
        assert page.locator('[data-online="observation_data_label"]').count() == 0
        assert not errors, errors
    finally:
        context.close()


def check_observation_identity_conflicts(browser, url):
    context, page, _, errors = scenario(browser, url, state='idle')
    try:
        page.evaluate("() => { launchLanguages('fra'); window.open = () => ({closed: false, close() { this.closed = true; }, location: {href: ''}}); }")
        current = {'error': 'observation_identity_in_use', 'login_blocked': True, 'status_calls': 0}
        context.route('**/online-leaderboard/steam-status**', lambda route: route.fulfill(json={
            'connected': False, 'confirmation_pending': not current['login_blocked'] and current['status_calls'] > 0}))
        def login(route):
            current['status_calls'] += 1
            if current['login_blocked']:
                route.fulfill(status=409, json={'error': current['error']})
            else:
                route.fulfill(json={'automatic': True, 'url': 'https://example.invalid/'})
        context.route('**/online-leaderboard/steam-login', login)
        context.route('**/online-leaderboard/steam-auto-confirm', lambda route: route.fulfill(json={}))
        context.route('**/online-leaderboard/steam-cancel', lambda route: route.fulfill(json={}))
        def recovery(route):
            if route.request.method == 'GET':
                route.fulfill(json={'installations': [{'uuid': 'synthetic', 'name': 'Fictive'}]})
            else:
                route.fulfill(status=409, json={'error': current['error']})
        context.route('**/online-leaderboard/steam-recovery', recovery)
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        dialog = page.locator('.online-dialog')
        for error, expected in (
            ('observation_identity_in_use', 'désactivez la participation au classement'),
            ('observation_withdrawal_pending', 'Retrait en attente'),
        ):
            current.update(error=error, login_blocked=True, status_calls=0)
            page.locator('#online_steam_login_button').click()
            dialog.wait_for(state='visible')
            try:
                page.wait_for_function('(s) => document.querySelector("#online_dialog_text").textContent.includes(s)', arg=expected, timeout=6000)
            except Exception as exc:
                raise AssertionError((error, dialog.inner_text(), dialog.get_attribute('data-step'))) from exc
            if error == 'observation_identity_in_use':
                page.evaluate("() => launchLanguages('eng')")
                assert 'disable leaderboard participation' in dialog.inner_text()
                page.evaluate("() => launchLanguages('fra')")
            page.locator('#online_cancel').click()
            dialog.wait_for(state='hidden')
            current.update(login_blocked=False, status_calls=0)
            page.locator('#online_recover').click()
            page.wait_for_function("() => document.querySelector('.online-dialog').dataset.step === 'recovery_choose'")
            page.locator('#online_recovery_select').select_option('synthetic')
            page.locator('#online_accept').click()
            page.wait_for_function('(s) => document.querySelector("#online_dialog_text").textContent.includes(s)', arg=expected)
            page.locator('#online_cancel').click()
            dialog.wait_for(state='hidden')
            page.reload(wait_until='load')
            page.wait_for_timeout(1800)
            page.evaluate("() => { launchLanguages('fra'); window.open = () => ({closed: false, close() { this.closed = true; }, location: {href: ''}}); }")
            page.locator('#menu_button_settings').click()
            page.locator('.btn_menu_settings[menu="7"]').click()
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-character-settings-', ignore_cleanup_errors=True) as directory:
        env = os.environ.copy()
        env.update(APPDATA=directory, TRACKER_TEST_PORT=str(port))
        server = subprocess.Popen([sys.executable, str(ROOT / 'tests/support/browser_server.py')],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        url = 'http://127.0.0.1:' + str(port)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url, timeout=1).close()
                    break
                except OSError:
                    if server.poll() is not None:
                        raise RuntimeError('Isolated browser server exited')
                    time.sleep(.1)
            else:
                raise RuntimeError('Isolated browser server did not start')
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
                try:
                    for width in (1440, 390, 320):
                        check(browser, url, width)
                        check_existing_participation_no_reconsent(browser, url, width)
                    check_selection_changes_while_stopping(browser, url)
                    check_first_activation(browser, url)
                    check_observation_identity_conflicts(browser, url)
                finally:
                    browser.close()
            print('Character consent settings browser checks passed.')
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == '__main__':
    main()
