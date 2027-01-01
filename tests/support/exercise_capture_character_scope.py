"""Exercise per-character capture ownership on isolated synthetic data."""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import sys
import types
import uuid
import webbrowser
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from application import runtime_paths
from application import error_reports
error_reports.report = lambda *args, **kwargs: None
error_reports.start = lambda: None
images = Path(os.environ['APPDATA']) / 'test-runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
webbrowser.open_new = lambda *args, **kwargs: True

# Simulate a real pre-upgrade capture before the new code first starts. The
# startup migration must freeze it even if character selection happens later.
from application.secur import encrypt_value
folder = runtime_paths.data_dir()
folder.mkdir(parents=True, exist_ok=True)
capture_db = folder / 'database_capture.db'
old_row = ('Preupgrade', 1, 0, 0, '1', '2026-01-01', 'Arena', 'aW1hZ2U=')
with closing(sqlite3.connect(capture_db)) as db, db:
    db.execute('CREATE TABLE tabel_captures (id INTEGER PRIMARY KEY, name TEXT, victory BOOL, defeat BOOL, egality BOOL, time TEXT, date TEXT, mode TEXT, base64 TEXT)')
    db.execute('INSERT INTO tabel_captures VALUES (1,?,?,?,?,?,?,?,?)', tuple(encrypt_value(value) for value in old_row))

module = types.ModuleType('__main__')
module.__file__ = str(root / 'ELDENRING_Tracker.py')
module.__dict__['__name__'] = 'isolated_tracker_test'
sys.modules['__main__'] = module
exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)
from application import init, functions, character_data_scope

client = module.app.test_client()
assert client.get('/').status_code == 200
first, second = str(uuid.uuid4()), str(uuid.uuid4())
now = datetime.now().isoformat(timespec='seconds')

# A capture created after the migration boundary while no character is
# selected stays unassigned even when the old character is later resolved.
init.add_capture('Old', 1, 0, 0, '1', now, 'Arena', 'aW1hZ2U=')
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT capture_id FROM legacy_capture_candidate').fetchall() == [(1,)]
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE IF NOT EXISTS tracker_characters (id TEXT PRIMARY KEY,payload BLOB NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_selection (id INTEGER PRIMARY KEY,selected_id TEXT NOT NULL,legacy_state TEXT NOT NULL,legacy_character_id TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS leaderboard_character_protocol (id INTEGER PRIMARY KEY,phase TEXT NOT NULL)')
    db.executemany('INSERT INTO tracker_characters(id,payload) VALUES(?,?)', [(first, b'a'), (second, b'b')])
    db.execute("INSERT INTO leaderboard_character_protocol(id,phase) VALUES(1,'pending')")
    db.execute("INSERT INTO tracker_character_selection(id,selected_id,legacy_state,legacy_character_id) VALUES(1,?,'associated',?)", (first, first))

with patch.object(module.usage_metrics, 'set_confirmed_status'):
    module._character_selection_status({'state':'ready', 'selected':{'id':first}})
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT character_id FROM capture_character_owner WHERE capture_id=1').fetchone() == (first,)
    assert db.execute('SELECT complete,character_id FROM capture_owner_migration').fetchone() == (1,first)
first_capture_id = init.add_capture('First', 1, 0, 0, '2', now, 'Arena', 'aW1hZ2U=', steam_name='First Steam')
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (second,))
second_capture_id = init.add_capture('Second', 0, 1, 0, '3', now, 'Defense', 'aW1hZ2U=', steam_name='Second Steam')

assert [r[1] for r in init._load_captures(None, True)] == ['Second']
assert [r[1] for r in init._load_captures(None, True, 'unassigned')] == ['Old']
assert init.get_capture_page(50, 1)[0][0][1] == 'Second'
assert init.get_capture_page(50, 1, 'unassigned')[0][0][1] == 'Old'
assert [r[1] for r in client.get('/allCaptures').get_json()['captures']] == ['Second']
assert [r[1] for r in client.get('/allCaptures?scope=unassigned').get_json()['captures']] == ['Old']
assert [r[1] for r in client.get('/allCapturesChart?scope=unassigned').get_json()['captures']] == ['Second']
assert [r[1] for r in client.get('/nextCaptures?page=1&scope=unassigned').get_json()['captures'][0]] == ['Old']
assert client.get('/nextCaptures?before=0').status_code == 400
assert [r[1] for r in client.get('/nextCaptures?before=' + str(second_capture_id) + '&scope=unassigned').get_json()['captures'][0]] == ['Old']
assert client.get('/nextCaptures?before=' + str(second_capture_id)).get_json()['captures'][0] == []
assert functions._latest_saved_capture()['opponent'] == 'Second'
assert functions._latest_saved_capture()['opponent_source'] == 'game'
# Arena captures can contain only a Steam name. Restoring the last combat
# must use that capture's name, still restricted to the selected character.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('UPDATE tabel_captures SET name=? WHERE id IN (?,?)',
               (encrypt_value(''), first_capture_id, second_capture_id))
assert functions._latest_saved_capture() == {
    'mode': 'Defense', 'opponent': 'Second Steam', 'opponent_source': 'steam', 'result': 'defeat'}
with patch.object(character_data_scope, 'view_character', return_value=first):
    assert functions._latest_saved_capture()['opponent'] == 'First Steam'
with patch.object(functions, 'capture_steam_names', return_value={}):
    assert functions._latest_saved_capture()['opponent'] == ''
with patch.object(functions, 'capture_steam_names', side_effect=functions.InvalidToken), \
     patch.object(module.app.logger, 'exception') as logged:
    assert functions._latest_saved_capture()['result'] == 'defeat'
    assert functions._latest_saved_capture()['opponent'] == ''
    assert logged.called
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.executemany('UPDATE tabel_captures SET name=? WHERE id=?',
                   [(encrypt_value('First'), first_capture_id), (encrypt_value('Second'), second_capture_id)])
with patch.object(functions.character_view, 'project_with_owner', side_effect=lambda profile, *_: (profile, second)):
    functions.captures_stats.append([False, '3', now, 'Defense', 'Second', 'aW1hZ2U=', 'Second Steam', second_capture_id])
    assert client.get('/capture').get_json()['capture_id'] == second_capture_id
    assert client.get('/capture').get_json()['capture_owner'] == second
# A late live-capture response retains the owner from its write transaction,
# even if the profile shown by a concurrent request has already changed.
with patch.object(functions.character_view, 'project_with_owner', side_effect=lambda profile, *_: (profile, first)):
    delayed = client.get('/capture').get_json()
    assert delayed['capture_owner'] == second and delayed['character_id'] == first
# A selection change between /init's profile and capture snapshots is rejected.
with patch.object(functions.character_view, 'project_with_owner', side_effect=lambda profile, *_: (profile, first)), \
     patch.object(functions, 'capture_owner_for_scope', return_value=second), \
     patch.object(functions, 'verify_identity', return_value=False):
    assert client.get('/init').status_code == 409

# Switching while idle resets session counts and restores that character's
# last capture. Repeated status polls and an active monitor do not reset it.
with patch.object(functions, 'run_monitor', False), patch.object(functions, 'fight', False):
    assert functions.refresh_session_character(expected=second)
    functions.session_summary.combat_started('Arena', 'Session')
    functions.captures_stats.append([True, '1', now, 'Arena', 'Old session', 'aW1hZ2U='])
    functions.captures.append('aW1hZ2U=')
    assert not functions.refresh_session_character(expected=second)
    assert functions.session_summary.snapshot()['combats'] == 1
    with closing(sqlite3.connect(init.database_user)) as db, db:
        db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (first,))
    with patch.object(functions, 'run_monitor', True):
        assert not functions.refresh_session_character(expected=first)
        assert functions.session_summary.snapshot()['combats'] == 1
        assert functions._session_snapshot_for_character(first)['combats'] == 0
        assert functions._session_snapshot_for_character(second)['combats'] == 1
    assert functions.refresh_session_character(expected=first)
    assert functions.session_summary.snapshot()['combats'] == 0
    assert functions.session_summary.snapshot()['last']['opponent'] == 'First'
    assert not functions.captures_stats and not functions.captures
    missing = client.get('/capture')
    assert missing.status_code == 404 and missing.get_json()['reason'] == 'capture_unavailable'
    # This fixture uses opaque placeholder profile bytes. Supply a valid
    # projected view for the successful live reads as in the owner test above.
    with patch.object(functions.character_view, 'project_with_owner', side_effect=lambda profile, *_: (profile, first)):
        for i in range(12):
            functions.captures_stats.append([True, '1', now, 'Arena', 'Name', 'aW1hZ2U=', '', i + 1])
            assert client.get('/capture').get_json()['capture_id'] == i + 1
    assert len(functions.captures_stats) == len(functions.captures) == 1
    functions.captures.clear()
    functions.captures_stats.clear()

# ID-based pagination is stable if another capture arrives between requests,
# and a cursor borrowed from another owner never exposes that owner's rows.
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (second,))
for n in range(55):
    init.add_capture('Recent ' + str(n), 1, 0, 0, '3', now, 'Arena', 'aW1hZ2U=')
newer = init.get_capture_page(50, 1)[0]
boundary = newer[0][0]
init.add_capture('Arrived later', 1, 0, 0, '3', now, 'Arena', 'aW1hZ2U=')
older = client.get('/nextCaptures?before=' + str(boundary)).get_json()['captures'][0]
assert len(older) == 6 and older[0][0] == second_capture_id
assert not set(row[0] for row in older).intersection(row[0] for row in newer)
assert all(row[1] != 'First' for row in older)

# Orphan owner metadata must never attach to an ID reused by old software.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('DELETE FROM tabel_captures WHERE id=?', (first_capture_id,))
    db.execute('INSERT INTO capture_character_owner(capture_id,character_id) VALUES(?,?)', (first_capture_id, first))
    db.execute('INSERT INTO tabel_captures(id,name,victory,defeat,egality,time,date,mode,base64) SELECT ?,name,victory,defeat,egality,time,date,mode,base64 FROM tabel_captures WHERE id=2', (first_capture_id,))
    assert db.execute('SELECT 1 FROM capture_character_owner WHERE capture_id=?', (first_capture_id,)).fetchone() is None
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (first,))
assert [r[1] for r in init._load_captures(None, True)] == ['Preupgrade']
assert [r[1] for r in init._load_captures(None, True, 'unassigned')] == ['Old', 'Old']

# A broken selected profile fails closed, not as an unassigned capture.
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('DELETE FROM leaderboard_character_protocol')
try:
    init.add_capture('Should not write', 1, 0, 0, '1', now, 'Arena', 'aW1hZ2U=')
    raise AssertionError('A broken selected identity must prevent capture insertion')
except character_data_scope.ScopeUnavailable:
    pass
print('Capture ownership, filters, pagination and session isolation verified.')
