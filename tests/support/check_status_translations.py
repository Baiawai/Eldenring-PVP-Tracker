"""Exercise translated temporary statuses with simulated local responses.

The browser server uses private APPDATA and runtime images. Requests that
would change settings, test OCR, or purge history are fulfilled by Playwright.
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

from check_online_profile_notice import CHROME, ROOT, scenario

LANGUAGES = ['fra', *json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))]


def check(browser, url):
    context, page, _, errors = scenario(browser, url)
    try:
        page.evaluate("() => uiApplyLanguage('fra')")

        def check_status(selector, key, french):
            node = page.locator(selector)
            page.wait_for_function("([selector, key]) => document.querySelector(selector).dataset.i18n === key", arg=[selector, key])
            assert node.text_content() == french, (selector, node.text_content())
            for language in LANGUAGES[1:]:
                page.evaluate('(language) => uiApplyLanguage(language)', language)
                expected = page.evaluate('([language, key]) => ELDEN_UI_PACKS[language].modern[key]', [language, key])
                assert node.text_content() == expected, (language, selector, node.text_content(), expected)
            page.evaluate("() => uiApplyLanguage('fra')")
            assert node.text_content() == french, (selector, node.text_content())

        # Opening and cancelling a pending profile capture must translate and
        # then clear its status without making another real capture request.
        page.evaluate("() => document.getElementById('profile_capture_start').click()")
        check_status('#profile_capture_status', 'profile_capture_wait',
                     'Laisse le jeu au premier plan sur cet écran pendant la lecture.')
        page.evaluate("() => document.getElementById('profile_capture_cancel').click()")
        page.evaluate("() => uiApplyLanguage('eng')")
        assert page.locator('#profile_capture_status').text_content() == ''
        assert page.locator('#profile_capture_status').get_attribute('data-i18n') is None
        page.evaluate("() => uiApplyLanguage('fra')")

        # The recognized OCR text is user/game data, not interface copy.
        raw_ocr = 'Texte OCR personnalisé : テスト'
        page.route('**/notification-region', lambda route: route.fulfill(json={
            'manual': False, 'locked': False, 'can_lock': True, 'top': .4, 'bottom': 1,
            'preview': 'AA==', 'preview_id': 'fixture'}))
        page.route('**/notification-ocr-test', lambda route: route.fulfill(json={
            'matched': True, 'text': raw_ocr}))
        page.evaluate('() => window.initNotificationRegion()')
        page.wait_for_function("() => !document.getElementById('notification_ocr_test').disabled")
        page.evaluate("() => document.getElementById('notification_ocr_test').click()")
        check_status('#notification_ocr_status', 'notification_ocr_matched',
                     'Message reconnu comme événement de suivi.')
        assert page.locator('#notification_ocr_result').text_content() == raw_ocr

        assert page.locator('#capture_speed').count() == 0

        page.route('**/auto-game-start', lambda route: route.fulfill(status=503, json={'error': 'fixture'}))
        page.evaluate("() => document.getElementById('auto_game_start').dispatchEvent(new Event('change'))")
        check_status('#auto_game_start_status', 'auto_game_start_error', 'Impossible d’enregistrer ce réglage.')

        page.route('**/tracking-notifications', lambda route: route.fulfill(status=503, json={'error': 'fixture'}))
        page.evaluate("() => document.getElementById('notify_monitor_error').dispatchEvent(new Event('change'))")
        check_status('#tracking_notifications_status', 'notification_settings_error', 'Impossible de modifier les notifications.')

        page.route('**/steam-log-auto', lambda route: route.fulfill(status=503, json={'error': 'fixture'}))
        page.evaluate("() => document.getElementById('steam_log_auto').dispatchEvent(new Event('change'))")
        check_status('#steam_log_auto_status', 'auto_game_start_error', 'Impossible d’enregistrer ce réglage.')

        page.route('**/retention-settings', lambda route: route.fulfill(json={'settings': {'captures': 0, 'steam': 0}}))
        page.evaluate("() => document.getElementById('retention_captures').dispatchEvent(new Event('change'))")
        check_status('#retention_captures_status', 'retention_saved', 'Réglage enregistré.')

        # Purge is only a simulated response on the private browser session.
        page.route('**/history-storage', lambda route: route.fulfill(json={
            'request': 'success', 'history': {'events': 1, 'bytes': 100, 'estimated': False},
            'archives': [], 'monitor_running': False}))
        page.route('**/detection-history?**', lambda route: route.fulfill(json={
            'request': 'success', 'events': [], 'has_more': False}))
        page.route('**/history-purge', lambda route: route.fulfill(json={'request': 'success'}))
        page.evaluate('''() => {
            if (!document.querySelector('.settings-panel').getClientRects().length) document.getElementById('menu_button_settings').click();
            document.querySelector('.btn_menu_settings[menu="9"]').click();
        }''')
        page.wait_for_function("() => !document.getElementById('history_purge').disabled")
        page.evaluate("() => document.getElementById('history_purge').click()")
        page.locator('dialog.tracker-dialog[open][data-section="history"] .tracker-accept').click()
        check_status('#history_action_status', 'history_purge_done', 'Historique actif purgé.')

        # Player records use numeric columns; both their visible column
        # headings and their per-cell accessible names must follow the UI language.
        page.route(re.compile(r'/players(?:\?.*)?$'), lambda route: route.fulfill(json={
            'players': [{'name': 'Fixture', 'steam': None, 'relations': ['opponent'],
                         'roles': [], 'total': 3, 'victories': 1, 'defeats': 1,
                         'draws': 1, 'sightings': 0, 'last_seen': '2026-01-01',
                         'history': [{'mode': 'Arena', 'outcome': 'draw', 'date': '2026-01-01'}]}],
            'unnamed_captures': 0}))
        page.evaluate("() => document.getElementById('menu_button_players').click()")
        page.wait_for_selector('.player-record .draw')
        for language in LANGUAGES:
            page.evaluate('(language) => uiApplyLanguage(language)', language)
            expected = page.evaluate('''language => {
                const words = ELDEN_UI_PACKS[language]?.modern;
                return [words?.victories || 'Victoires', words?.defeats || 'Défaites', words?.draw || 'Égalités'];
            }''', language)
            cells = page.locator('.player-record > span')
            assert cells.all_text_contents() == ['1', '1', '1'], language
            assert cells.evaluate_all("nodes => nodes.map(node => node.getAttribute('aria-label'))") == [label + ' : 1' for label in expected], language
            assert page.locator('.players-column-heading > span').all_text_contents()[2:5] == expected, language

        # A failed category save remains translated when the interface language
        # changes, and cancelling clears the retained translation key.
        page.evaluate("() => uiApplyLanguage('fra')")
        page.route('**/players/categories', lambda route: route.fulfill(status=503, json={'error':'fixture'})
                   if route.request.method == 'POST' else route.continue_())
        page.locator('.player-category-toggle').click()
        page.locator('.player-category-form input[type=text]').fill('Fixture')
        page.locator('.player-category-form button[type=submit]').click()
        check_status('.player-category-tools > .player-category-status', 'history_action_error', 'L’opération a échoué. Réessayez.')
        page.locator('.player-category-cancel').click()
        page.evaluate("() => uiApplyLanguage('eng')")
        assert page.locator('.player-category-tools > .player-category-status').text_content() == ''
        assert page.locator('.player-category-tools > .player-category-status').get_attribute('data-i18n') is None

        # Recognized recorded messages follow the current language while names
        # and arbitrary OCR/user text remain unchanged. All data is synthetic.
        waiting_packs = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
        waiting_history = [
            {'id': 100 + index, 'date':'2026-01-01 12:00:00', 'mode':'Arena', 'kind':'detection', 'message':label, 'metadata':None}
            for index, label in enumerate(['En attente de joueur(s)', 'Veuillez attendre que tous les combattants soient rassemblés.'] +
                                          [pack['modern']['arena_waiting_legacy'] for pack in waiting_packs.values()] +
                                          [pack['backend'][4] for pack in waiting_packs.values()])
        ]
        duration_history = [
            {'id':300 + index, 'date':'2026-01-01 12:00:00', 'mode':mode, 'kind':'detection',
             'message':'Vous remportez la victoire !\nTime: 26 s', 'metadata':None}
            for index, mode in enumerate(('Arena', 'Invasion', 'Defense', 'Unknown'))
        ]
        unexpected_history = [
            {'id':400, 'date':'2026-01-01 12:00:00', 'mode':'Arena', 'kind':'detection',
             'message':'Le combattant a quitté le combat\nFin du combat\nTime: 37 s', 'metadata':None},
            {'id':401, 'date':'2026-01-01 12:00:00', 'mode':'Invasion', 'kind':'detection',
             'message':waiting_packs['eng']['backend'][3].split('<br>')[0].strip() + '\nTime: 12 s', 'metadata':None},
            {'id':402, 'date':'2026-01-01 12:00:00', 'mode':'Defense', 'kind':'detection',
             'message':'Retour sans résultat\nTime: 18 s', 'metadata':{'event_type':'unexpected_end'}},
        ]
        legacy_formality_history = [
            {'id':500, 'date':'2026-01-01 12:00:00', 'mode':'Defense', 'kind':'detection',
             'message':'A & B ist in deine Welt eingedrungen.', 'metadata':None},
            {'id':501, 'date':'2026-01-01 12:00:00', 'mode':'Defense', 'kind':'detection',
             'message':'A & B invadiu o teu mundo.', 'metadata':None},
            {'id':502, 'date':'2026-01-01 12:00:00', 'mode':'Arena', 'kind':'detection',
             'message':'Ancienne victoire contre Test & Player !', 'metadata':None},
        ]
        page.evaluate("ELDEN_UI_PACKS.deu.modern.history_legacy_victory_against = 'Ancienne victoire contre {opponent} !'")
        page.route(re.compile(r'/detection-history(?:\?.*)?$'), lambda route: route.fulfill(json={
            'request':'success', 'has_more':False, 'events':[
                {'id':5,'date':'2026-01-01 12:00:00','mode':'Arena','kind':'detection','message':'Commencing combat','metadata':None},
                {'id':4,'date':'2026-01-01 12:00:00','mode':'Defense','kind':'detection','message':'Chasseur arrivé : Test Hunter','metadata':None},
                {'id':3,'date':'2026-01-01 12:00:00','mode':'Arena','kind':'detection','message':'You defeated Test & Player!','metadata':{'opponent':'Test & Player','opponent_source':'game'}},
                {'id':2,'date':'2026-01-01 12:00:00','mode':'Defense','kind':'detection','message':'Test Invader invaded your world.','metadata':None},
                {'id':1,'date':'2026-01-01 12:00:00','mode':'Unknown','kind':'detection','message':'Texte OCR personnel 42','metadata':None}] + waiting_history + duration_history + unexpected_history + legacy_formality_history}))
        page.evaluate("() => document.getElementById('menu_button_history').click()")
        page.wait_for_function("expected => document.querySelectorAll('#history_list .history-entry').length === expected", arg=5 + len(waiting_history) + len(duration_history) + len(unexpected_history) + len(legacy_formality_history))
        for language in LANGUAGES:
            page.evaluate('(language) => uiApplyLanguage(language)', language)
            words = page.evaluate('''language => ELDEN_UI_PACKS[language]?.modern || {
                hunter_arrived:'Chasseur arrivé', victory_against:'Vous remportez la victoire contre {opponent} !',
                tracking_defending_against:'{name} a envahi votre monde'}''', language)
            messages = page.locator('#history_list .history-message').all_text_contents()
            combat = page.evaluate("language => language === 'fra' ? 'Début du combat' : ELDEN_UI_PACKS[language].backend[9].trim()", language)
            assert messages[0] == combat, (language, messages)
            assert messages[1] == words['hunter_arrived'] + ' : Test Hunter', (language, messages)
            # Named results now keep the name in the separate player column;
            # the event itself displays the translated generic victory label.
            victory = page.evaluate(r"language => language === 'fra' ? 'Vous remportez la victoire !' : ELDEN_UI_PACKS[language].backend[10].replace(/<br\s*\/?\s*>/gi, ' ').trim()", language)
            assert messages[2] == victory, (language, messages[2], victory)
            assert page.locator('#history_list [data-history-id="3"] .history-player').inner_text() == 'Test & Player', language
            assert messages[3] == words['tracking_defending_against'].replace('{name}', 'Test Invader'), (language, messages)
            assert messages[4] == 'Texte OCR personnel 42', (language, messages)
            waiting = ('Veuillez attendre que tous les combattants soient rassemblés.' if language == 'fra'
                       else waiting_packs[language]['backend'][4])
            assert messages[5:5 + len(waiting_history)] == [waiting] * len(waiting_history), (language, messages)
            duration_labels = (['Durée de votre duel', 'Durée de l’invasion', 'Durée de présence de l’envahisseur', 'Temps']
                               if language == 'fra' else [waiting_packs[language]['modern'][key]
                                   for key in ('duration_arena', 'duration_invasion', 'duration_defense', 'time')])
            duration_results = messages[5 + len(waiting_history):]
            for index, label in enumerate(duration_labels):
                separator = ': ' if index == 3 else ' : '
                assert duration_results[index].endswith(label + separator + '26 s'), (language, duration_results)
            unexpected_results = duration_results[len(duration_history):]
            for index, (label, seconds) in enumerate(zip(duration_labels, (37, 12, 18))):
                assert unexpected_results[index].endswith(label + ' : ' + str(seconds) + ' s'), (language, unexpected_results)
            assert page.locator('#history_list .history-entry.history-unexpected').count() == 0
            expected_legacy = words['tracking_defending_against'].replace('{name}', 'A & B')
            assert messages[-3:-1] == [expected_legacy, expected_legacy], (language, messages[-3:-1])
            assert messages[-1] == words['victory_against'].replace('{opponent}', 'Test & Player'), (language, messages[-1])

        assert page.locator('#notification_ocr_result').text_content() == raw_ocr
        assert not errors, errors
    finally:
        context.close()


def main():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='tracker-status-i18n-', ignore_cleanup_errors=True) as directory:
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
                    check(browser, url)
                finally:
                    browser.close()
            print('Temporary status translations and OCR preservation passed.')
        finally:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(server.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == '__main__':
    main()
