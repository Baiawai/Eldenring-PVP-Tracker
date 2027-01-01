"""Isolated browser check for capture scope, pagination and stale responses."""
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[2]
chrome = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'
first, second = str(uuid.uuid4()), str(uuid.uuid4())
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
with tempfile.TemporaryDirectory(prefix='tracker-capture-owner-ui-', ignore_cleanup_errors=True) as directory:
    env = os.environ.copy()
    env.update(APPDATA=directory, LOCALAPPDATA=directory, TRACKER_TEST_PORT=str(port),
               TRACKER_TEST_NO_STEAM='1', TEST_FIRST=first, TEST_SECOND=second)
    seed = r'''import os,sqlite3
from contextlib import closing
from flask import Flask
app=Flask(__name__)
from application import init, character_profiles, character_stats
from application.secur import encrypt_value
first,second=os.environ['TEST_FIRST'],os.environ['TEST_SECOND']
with closing(sqlite3.connect(init.database_user)) as db, db:
 cols='name,victory,defeat,egality,language,base64,ratio,macId,combats,noResult,fight_exit,abandon,maxVictory,maxDefeat,ratioTime,score,connexionError,gameExit,userLevel'
 vals=['',0,0,0,'eng','',0,'fixture',0,0,0,0,0,0,0,0,0,0,0]
 db.execute('INSERT INTO tabel_user('+cols+') VALUES('+','.join('?' for _ in vals)+')',tuple(encrypt_value(x) for x in vals))
init.add_capture('Legacy Only',1,0,0,1,'2026-01-01','Arena','aW1hZ2U=')
with closing(sqlite3.connect(init.database_user)) as db, db:
 character_profiles._schema(db); character_stats._schema(db)
 db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,phase TEXT NOT NULL)')
 db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
 for ident,name in ((first,'Alpha'),(second,'Beta')):
  db.execute('INSERT INTO tracker_characters VALUES(?,?)',(ident,character_profiles._encode({'name':name,'level':10,'account_id':'123','slot_index':0})))
 db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)",(first,))
for n in range(72): init.add_capture('Alpha '+str(n),1,0,0,1,'2026-01-01','Arena','aW1hZ2U=')
with closing(sqlite3.connect(init.database_user)) as db, db: db.execute('UPDATE tracker_character_selection SET selected_id=?',(second,))
for n in range(4): init.add_capture('Beta '+str(n),1,0,0,1,'2026-01-01','Arena','aW1hZ2U=')
with closing(sqlite3.connect(init.database_user)) as db, db: db.execute('UPDATE tracker_character_selection SET selected_id=?',(first,))
'''
    subprocess.run([sys.executable, '-c', seed], cwd=root, env=env, check=True, capture_output=True)
    server = subprocess.Popen([sys.executable, str(root / 'tests/support/browser_server.py')],
                              cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f'http://127.0.0.1:{port}'
        for _ in range(100):
            try:
                urllib.request.urlopen(url, timeout=1).close()
                break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('Isolated server did not start')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(chrome), headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            state = {'id': first, 'name': 'Alpha'}
            def character_status(route):
                route.fulfill(json={'state':'ready','selected':{'id':state['id'], 'name':state['name'], 'level':10},
                                    'characters':[],'accounts':[],'requires_selection':False,
                                    'legacy_association_required':False,'tracking_active':False,
                                    'active_combat':False,'change_blocked':False})
            page.route('**/characters/status', character_status)
            errors, next_urls = [], []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('request', lambda req: next_urls.append(req.url) if '/nextCaptures' in req.url else None)
            page.goto(url, wait_until='load')
            page.wait_for_function('window.trackerDataScope && window.trackerDataScope.supported()', timeout=15000)
            page.wait_for_function("document.querySelectorAll('.capture-scroll .para_capture').length === 50", timeout=15000)
            page.evaluate("document.getElementById('menu_button_captures').click()")
            page.wait_for_function("getComputedStyle(document.querySelector('.capture-toolbar')).display !== 'none'")
            assert all('Alpha' in text for text in page.locator('.capture-scroll .para_capture b').all_inner_texts())
            def unavailable(route):
                if 'before=' in route.request.url:
                    route.fulfill(status=503, json={'request':'error'})
                else:
                    route.continue_()
            page.route('**/nextCaptures?**', unavailable)
            page.locator('.capture-scroll').evaluate('(el) => { el.scrollTop=el.scrollHeight; el.dispatchEvent(new Event("scroll")); }')
            retry = page.locator('.capture-load-error button')
            retry.wait_for(state='visible')
            assert page.locator('.capture-scroll .para_capture').count() == 50
            assert not page.locator('.next_captures_loader').count()
            page.unroute('**/nextCaptures?**', unavailable)
            retry.click()
            page.wait_for_function("document.querySelectorAll('.capture-scroll .para_capture').length === 72", timeout=10000)
            assert not page.locator('.capture-load-error').count()
            ids = page.locator('.capture-scroll .para_capture .posted').all_inner_texts()
            assert len(ids) == len(set(ids)) == 72 and any('before=' in value for value in next_urls)
            assert page.locator('.capture-toolbar .character-data-scope select, #players_panel .character-data-scope select, #history_panel .character-data-scope select, .history-archives .character-data-scope select').count() == 0
            page.evaluate("window.trackerDataScope.set('unassigned')")
            assert page.evaluate("window.trackerDataScope.get()") == 'current'
            assert all('Alpha' in text for text in page.locator('.capture-scroll .para_capture b').all_inner_texts())
            # Change the selected profile in this temporary fixture only.
            with sqlite3.connect(Path(directory) / 'Elden Ring PvP Tracker' / 'database_user.db') as db:
                db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (second,))
            state.update(id=second, name='Beta')
            page.evaluate("id => window.dispatchEvent(new CustomEvent('tracker-character-selection', {detail:{id:id,name:'Beta',level:10}}))", second)
            page.wait_for_function("document.querySelectorAll('.capture-scroll .para_capture').length === 4 && [...document.querySelectorAll('.capture-scroll .para_capture b')].every(n => n.textContent.includes('Beta'))")
            page.evaluate("window.trackerDataScope.set('unassigned')")
            assert page.evaluate("window.trackerDataScope.get()") == 'current'
            assert all('Beta' in text for text in page.locator('.capture-scroll .para_capture b').all_inner_texts())
            with page.expect_request(lambda request: '/players?' in request.url) as players_request:
                page.locator('#menu_button_players').evaluate('(element) => element.click()')
            assert 'scope=current' in players_request.value.url
            with page.expect_request(lambda request: '/detection-history?' in request.url) as history_request:
                page.locator('#menu_button_history').evaluate('(element) => element.click()')
            assert 'scope=unassigned' not in history_request.value.url
            assert not errors, errors
            print('Selected character, pagination and removal of data filters verified.')
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
