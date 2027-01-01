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
from check_online_profile_notice import CHROME, LANGUAGES, ROOT, scenario


def check_diagnostic_copy(page, width, report):
    # Keep the user's Windows clipboard untouched, including on failure.
    page.evaluate("""() => {
        window.copies = [];
        Object.defineProperty(navigator, 'clipboard', {value: {
          writeText: async text => {
            if (window.denyCopy) throw new DOMException('Denied', 'NotAllowedError');
            window.copies.push(text);
          }
        }});
    }""")
    row = page.locator('.online-participation-report')
    copy = row.locator('.online-copy-diagnostic')
    manual = row.locator('.online-copy-manual')
    assert copy.inner_text() == 'Copier le diagnostic'
    assert page.evaluate('window.copies.length') == 0
    copy.click()
    row.locator('[data-online="online_diagnostic_copied"]').wait_for(state='visible')
    assert row.locator('.online-copy-status').evaluate(
        'el => el.getBoundingClientRect().bottom <= window.innerHeight'), width
    assert page.evaluate('window.copies') == [report.strip()]
    assert manual.is_hidden()
    # Check every translation in one task so the six-second feedback timer
    # cannot expire between two languages on busy machines.
    failures = row.evaluate("""(row, languages) => {
        return languages.filter(language => {
            launchLanguages(language);
            const button = row.querySelector('button.online-copy-diagnostic');
            const message = row.querySelector('.online-copy-status');
            const pack = language === 'fra' ? null : ELDEN_UI_PACKS[language].modern;
            return !((!pack || (button.textContent === pack.online_diagnostic_copy &&
                    message.textContent === pack.online_diagnostic_copied)) &&
                [button, message].every(el => el.clientWidth && el.scrollWidth <= el.clientWidth + 1 &&
                    el.scrollHeight <= el.clientHeight + 1));
        });
    }""", [*LANGUAGES, 'fra'])
    assert not failures, (failures, width)
    page.evaluate('window.denyCopy = true')
    copy.click()
    manual.wait_for(state='visible')
    assert manual.evaluate("""el => el.readOnly && document.activeElement === el &&
        el.selectionStart === 0 && el.selectionEnd === el.value.length""")
    assert manual.input_value() == report.strip()
    assert 'Ctrl+C' in row.locator('.online-copy-status').inner_text()
    page.evaluate('window.denyCopy = false')
    for status, mime in ((403, 'text/plain'), (200, 'text/html'), (200, 'text/plain')):
        page.route('**/diagnostics/participation', lambda route: route.fulfill(
            status=status, content_type=mime, body='private error details'), times=1)
        copy.click()
        page.wait_for_function("() => !document.querySelector('.online-participation-report button').disabled")
        assert row.locator('.online-copy-status').get_attribute('data-online') == 'online_diagnostic_unavailable'
        assert manual.is_hidden() and not manual.input_value()
        assert page.evaluate('window.copies') == [report.strip()]
    copy.click()
    row.locator('[data-online="online_diagnostic_copied"]').wait_for(state='visible')
    assert page.evaluate('window.copies') == [report.strip()] * 2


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
        context.route('**/stop-for-consent', stop)
        context.route('**/stop', lambda route: (stop_calls.append('unguarded'), route.abort()))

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
        # Open the shareable text at the same origin even in a dedicated
        # browser with an ephemeral port. The settings tab must stay open.
        report_link = page.locator('#participation_report_link')
        assert report_link.is_visible()
        assert report_link.get_attribute('href') == '/diagnostics/participation'
        assert page.locator('#participation_report_label').inner_text() == 'Diagnostic'
        assert report_link.inner_text() == 'Consulter'
        with context.expect_page() as opened:
            report_link.click()
        report = opened.value
        report.wait_for_load_state('load')
        assert report.url == url + '/diagnostics/participation'
        text = report.locator('body').inner_text()
        assert 'character_state=' in text and 'sync=' in text, text
        assert report.evaluate('window.opener === null')
        report.keyboard.press('Control+a')
        assert report.evaluate('window.getSelection().toString().trim()') == text.strip()
        report.close()
        check_diagnostic_copy(page, width, text)
        assert not calls and not stop_calls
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
        # Inspecting the consent dialog never stops a fight. A retry after
        # the fight offers an explicit stop before it can enable a grant.
        selected['ranking_consent'] = True
        state.update(tracking_active=True, active_combat=True, change_blocked=True, snapshot_token='')
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.wait_for_function("() => document.querySelector('#online_enabled').checked && !document.querySelector('#online_enabled').disabled")
        toggle.click()
        dialog.wait_for(state='visible')
        retry = dialog.locator('[data-character-retry]')
        assert 'fin du combat' in dialog.locator('.online-character-error').inner_text()
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_enabled()
        assert not stop_calls and len(calls) == 2
        state['active_combat'] = False
        retry.click()
        page.wait_for_function("() => document.querySelector('[data-character-retry]').textContent === 'Arrêter le suivi'")
        assert not stop_calls
        retry.click()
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
        state.update(tracking_active=True, active_combat=False, change_blocked=True, snapshot_token='')
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        toggle.click()
        dialog.wait_for(state='visible')
        assert stop_calls == ['POST']
        retry.click()
        page.wait_for_function("() => document.querySelector('.online-character-error').textContent.includes('Impossible')")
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
        selected['account_id'] = 'synthetic-account'
        updates = []
        def refresh(route):
            assert route.request.method == 'POST'
            assert route.request.post_data_json == {'account_id': 'synthetic-account'}
            updates.append(True)
            if len(updates) == 2:
                state.update(state='ready', snapshot_token='fresh-test-token')
            elif len(updates) == 3:
                state.update(state='ready', snapshot_token='after-autosave')
            route.fulfill(json=state)
        context.route('**/characters/refresh', refresh)
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        toggle.click()
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-retry]').wait_for(state='visible')
        assert len(updates) == 1
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_enabled()
        assert stop_calls == ['POST', 'POST'], stop_calls
        # A late error previously pushed the last button below the dialog.
        for language in [*LANGUAGES, 'fra']:
            visible = dialog.evaluate("""(d, language) => {
                launchLanguages(language);
                const pack = language === 'fra' ? null : ELDEN_UI_PACKS[language].modern;
                const translated = !pack || (
                  document.getElementById('participation_report_label').textContent === pack.diagnostics_title &&
                  document.getElementById('participation_report_link').textContent === pack.online_conditions_review &&
                  d.querySelector('[data-character-retry]').textContent === pack.character_select_refresh &&
                  d.querySelector('.online-character-error').textContent === pack.online_character_snapshot_unavailable &&
                  d.querySelector('.online-character-diagnostic summary').textContent === pack.diagnostics_title &&
                  d.querySelector('[data-sharing-title]').textContent === pack.online_sharing_details &&
                  d.querySelector('[data-withdraw-title]').textContent === pack.online_withdraw_details &&
                  d.querySelector('[data-character-sharing]').textContent === pack.online_encounters_summary &&
                  d.querySelector('[data-character-yes]').textContent === pack.character_select_ranking_yes);
                return translated && d.scrollWidth <= d.clientWidth &&
                    [...d.querySelectorAll('.online-dialog-actions button, [data-character-retry]:not([hidden])')].every(b => {
                    const r = b.getBoundingClientRect(), box = d.getBoundingClientRect();
                    return r.bottom <= box.bottom && r.top >= box.top && r.left >= box.left && r.right <= box.right;
                });
            }""", language)
            assert visible, (language, width)
        diagnostic = dialog.locator('.online-character-diagnostic pre')
        assert 'snapshot_ready=no' in diagnostic.text_content()
        assert all(value not in diagnostic.text_content() for value in [selected['id'], selected['name'], selected['account_id']])
        dialog.locator('.online-character-diagnostic summary').click()
        dialog.locator('.online-copy-diagnostic').click()
        dialog.locator('[data-online="online_diagnostic_copied"]').wait_for(state='visible')
        copied = page.evaluate('window.copies.at(-1)')
        assert copied.startswith(text.strip() + '\n') and 'can_allow=no' in copied
        assert all(value not in copied for value in [selected['id'], selected['name'], selected['account_id']])
        assert len(calls) == 3 and len(stop_calls) == 2 and len(updates) == 1
        dialog.locator('.online-character-diagnostic summary').click()
        dialog.locator('[data-character-retry]').click()
        page.wait_for_function("() => !document.querySelector('[data-character-yes]').disabled")
        assert len(updates) == 2 and len(calls) == 3
        assert 'fresh-test-token' not in diagnostic.text_content()
        def autosave(route):
            assert route.request.post_data_json['snapshot_token'] == 'fresh-test-token'
            calls.append(route.request.post_data_json)
            route.fulfill(status=409, json={'error': 'stale_snapshot'})
        context.route('**/characters/consent', autosave, times=1)
        dialog.locator('[data-character-yes]').click()
        page.wait_for_function("""() => !document.querySelector('[data-character-yes]').disabled &&
            document.querySelector('.online-character-diagnostic pre').textContent.includes('consent_error=stale_snapshot')""")
        assert dialog.is_visible() and len(updates) == 3 and len(calls) == 4
        dialog.locator('.online-character-diagnostic summary').click()
        dialog.locator('.online-copy-diagnostic').click()
        page.wait_for_function("() => window.copies.at(-1).includes('consent_error=stale_snapshot')")
        assert 'after-autosave' not in page.evaluate('window.copies.at(-1)')
        dialog.locator('[data-character-yes]').click()
        dialog.wait_for(state='hidden')
        assert len(calls) == 5 and calls[-1]['snapshot_token'] == 'after-autosave'
        state.update(state='copy_error', snapshot_token='')
        def replace(route):
            state.update(state='ready', selected=dict(selected, id='other-id'), snapshot_token='other-token')
            route.fulfill(json=state)
        context.route('**/characters/refresh', replace, times=1)
        toggle.click()
        page.wait_for_function("() => document.querySelector('.online-character-error').textContent.includes('personnage sélectionné a changé')")
        assert dialog.locator('[data-character-yes]').is_disabled()
        assert dialog.locator('[data-character-no]').is_disabled()
        assert len(calls) == 5
        dialog.locator('[data-character-close]').click()
        state.update(selected=selected, snapshot_token='test-token')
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
                 'characters': [], 'tracking_active': True, 'active_combat': False, 'change_blocked': True}
        stop_calls, consent_calls = [], []
        context.route('**/characters/status', lambda route: route.fulfill(json=state))

        def stop(route):
            stop_calls.append(route.request.method)
            # Simulate another tab choosing a different character before the
            # stop completes and the dialog refreshes its status.
            state.update(selected=second, tracking_active=False, active_combat=False,
                         change_blocked=False, snapshot_token='second-token')
            route.fulfill(json={'request': 'success'})
        context.route('**/stop-for-consent', stop)
        context.route('**/characters/consent', lambda route: (consent_calls.append(route.request.post_data_json),
                                                             route.fulfill(json={'success': True, 'status': state})))
        page.evaluate("() => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').disabled")
        page.locator('#online_enabled').locator('..').locator('.yes-no-control button').first.click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        dialog.wait_for(state='visible')
        assert not stop_calls
        dialog.locator('[data-character-retry]').click()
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
        page.locator('.carde_info[info="online-leaderboard"]').click()
        dialog = page.locator('dialog[aria-labelledby="online_character_dialog_title"]')
        assert page.locator('.online-character-dialog').count() == 1
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-yes]').click()
        page.locator('.online-dialog').wait_for(state='visible')
        page.locator('#online_cancel').click()
        assert page.locator('#online_enabled').is_checked()
        assert len(calls) == 1 and calls[0]['consent'] is True
        # Cancelling the terms must leave a direct way to complete activation
        # without requiring the same grant, even with no visible sidebar.
        step = page.locator('.online-participation-step')
        assert 'Steam' in step.inner_text()
        step.locator('button[data-action="terms"]').click()
        page.locator('.online-dialog').wait_for(state='visible')
        page.locator('#online_cancel').click()
        assert len(calls) == 1
        toggle.click()
        dialog.wait_for(state='visible')
        dialog.locator('[data-character-no]').click()
        page.wait_for_function("() => !document.querySelector('#online_enabled').checked")
        assert len(calls) == 2 and calls[-1]['consent'] is False, calls
        assert step.is_hidden()
        state.update(selected=None, requires_selection=True)
        page.evaluate("window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:null}))")
        step.locator('button[data-action="pick"]').click()
        page.locator('#character-dialog').wait_for(state='visible')
        assert page.locator('#online_enabled').is_disabled()
        assert len(calls) == 2
        page.keyboard.press('Escape')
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
        all_characters = page.locator('.online-disable-all')
        assert 'Tous les personnages' in all_characters.inner_text()
        all_characters.locator('button').click()
        assert page.locator('.online-dialog').get_attribute('data-disabling') == '1'
        assert page.locator('#online_keep').is_visible() and page.locator('#online_accept').is_visible()
        page.locator('#online_cancel').click()
        assert page.locator('#online_enabled').is_checked() and not calls
        assert not errors, errors
    finally:
        context.close()


def check_recovery_cancellation(browser, url):
    context, page, _, errors = scenario(browser, url, state='idle')
    writes, observations = [], []
    linked = True

    def request(route):
        action = route.request.url.split('/')[-1].split('?')[0]
        if route.request.method != 'GET':
            writes.append(action)
        if action == 'steam-status':
            observations.append(route.request.url)
            route.fulfill(json={'connected': linked, 'confirmation_pending': False})
        elif action == 'settings':
            route.fulfill(json={'enabled': True, 'configured': True, 'state': 'idle',
                                'steam_status_observe': True, 'steam_consent': True})
        elif action == 'steam-login':
            route.fulfill(json={'automatic': False, 'url': 'https://example.invalid/'})
        else:
            route.fulfill(json={})

    def wait_for_step(step):
        page.locator(f'.online-dialog[open][data-step="{step}"]').wait_for(timeout=7000)

    def cancel(escape=False):
        with page.expect_response('**/online-leaderboard/steam-status?observe=1'):
            if escape:
                page.keyboard.press('Escape')
            else:
                page.locator('#online_cancel').click()
        page.locator('.online-dialog').wait_for(state='hidden')
        assert page.evaluate('() => window.steamPopup.closed')
        page.wait_for_function('state => document.querySelector("#online_steam_state").dataset.state === state',
                               arg='connected' if linked else 'disconnected')
        assert page.locator('#online_steam').is_checked()
        assert page.locator('#online_steam_login_button').is_hidden() == linked

    try:
        for action in ('settings', 'steam-status**', 'steam-login', 'steam-cancel',
                       'steam-confirm', 'steam-recovery', 'steam-consent'):
            context.route('**/online-leaderboard/' + action, request)
        page.reload(wait_until='load')
        page.wait_for_function("() => document.querySelector('#online_steam_state').dataset.state === 'connected'")
        page.evaluate("""() => {
            window.open = () => window.steamPopup = {closed: false, location: {}, close() {this.closed = true;}};
            const fetch = window.fetch;
            window.fetch = (url, opts) => {
                if (url === '/online-leaderboard/steam-recovery' && (!opts || !opts.method || opts.method === 'GET')) {
                    return new Promise(resolve => {
                        window.finishList = () => resolve(Response.json({installations: [{uuid:'old', name:'Test'}]}));
                    });
                }
                return fetch(url, opts);
            };
        }""")
        page.locator('#menu_button_settings').click()
        page.locator('.btn_menu_settings[menu="7"]').click()
        recover = page.locator('#online_recover')
        # Cancelling before the first status response must not start a login.
        with page.expect_response('**/online-leaderboard/steam-status?observe=1'):
            recover.evaluate("""button => {
                button.click();
                document.getElementById('online_cancel').click();
            }""")
        assert not writes
        assert page.evaluate('() => window.steamPopup.closed')
        assert page.locator('#online_steam_state').get_attribute('data-state') == 'connected'
        recover.click()
        wait_for_step('waiting')
        assert page.locator('.online-recovery-status').is_visible()
        for language in [*LANGUAGES, 'fra']:
            page.evaluate('language => launchLanguages(language)', language)
            expected = page.evaluate("""language => ELDEN_UI_PACKS[language]?.modern.online_recovery_code
                || 'Pour confirmer la récupération, saisissez le code à 8 chiffres affiché dans la fenêtre Steam.'""", language)
            assert page.locator('#online_dialog_text').text_content() == expected
            assert page.locator('#online_accept').is_disabled()
        page.evaluate('() => window.steamPopup.close()')
        wait_for_step('closed')
        assert 'nouvelle confirmation' in page.locator('#online_dialog_text').inner_text()
        assert page.locator('#online_steam_state').get_attribute('data-state') == 'connected'
        cancel()
        assert writes == ['steam-login', 'steam-cancel']

        # A late list from a cancelled request must not populate a new dialog.
        recover.click()
        wait_for_step('waiting')
        page.locator('#online_steam_code').fill('12345678')
        page.locator('#online_accept').click()
        page.wait_for_function("() => typeof window.finishList === 'function'")
        cancel(escape=True)
        recover.click()
        wait_for_step('waiting')
        page.evaluate('() => window.finishList()')
        page.wait_for_timeout(100)
        assert page.locator('.online-dialog').get_attribute('data-step') == 'waiting'
        assert not page.locator('#online_recovery_select option').count()
        assert not page.locator('#online_steam_code').input_value()
        page.evaluate('() => { delete window.finishList; }')
        page.locator('#online_steam_code').fill('12345678')
        page.locator('#online_accept').click()
        page.wait_for_function("() => typeof window.finishList === 'function'")
        page.evaluate('() => window.finishList()')
        wait_for_step('recovery_choose')
        assert page.locator('#online_accept').is_disabled()
        page.locator('#online_recovery_select').select_option('old')
        assert page.locator('#online_accept').is_enabled()
        cancel()

        # Preserve a real disconnection, too.
        linked = False
        recover.click()
        wait_for_step('waiting')
        assert page.locator('.online-recovery-status').is_hidden()
        cancel(escape=True)
        assert writes.count('steam-cancel') == writes.count('steam-login') == 4
        assert set(writes) == {'steam-login', 'steam-cancel', 'steam-confirm'}, writes
        assert all(url.endswith('?observe=1') for url in observations)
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
        env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port), TRACKER_TEST_NO_STEAM='1')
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
                    check_recovery_cancellation(browser, url)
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
