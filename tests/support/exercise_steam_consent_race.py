"""Integration fixture: never reads or writes the user's real data."""
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import sys
import threading
import types
import uuid
from unittest.mock import patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
app = Flask(__name__)
from application import runtime_paths

runtime_paths.image_dir = lambda: Path(os.environ['APPDATA']) / 'test-images'
runtime_paths.data_dir().mkdir(parents=True, exist_ok=True)
from application import init, detection_history, steam_observation_sync, steam_history
from application.secur import decrypt_value, encrypt_value

online = types.ModuleType('application.online_leaderboard')
online._CHARACTER_SELECTION_LOCK = threading.Lock()
sys.modules['application.online_leaderboard'] = online
steam_observation_sync.notify = lambda event_id: None
first, second = str(uuid.uuid4()), str(uuid.uuid4())

with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.executemany('INSERT INTO tracker_characters(id) VALUES(?)', [(first,), (second,)])
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (first,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
    db.execute('CREATE TABLE leaderboard_character_consent(character_id TEXT PRIMARY KEY, allowed INTEGER)')
    db.executemany('INSERT INTO leaderboard_character_consent VALUES(?,1)', [(first,), (second,)])
with closing(sqlite3.connect(init.database_setting)) as db, db:
    db.execute('CREATE TABLE online_leaderboard(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
    db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')


def select(character):
    with closing(sqlite3.connect(init.database_user)) as db, db:
        db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (character,))


def stored(event_id):
    with closing(sqlite3.connect(init.database_capture)) as db:
        owner, encrypted = db.execute('SELECT character_id,metadata FROM detection_history WHERE id=?', (event_id,)).fetchone()
    return owner, json.loads(decrypt_value(encrypted).decode('utf-8'))


peer = {'id': '76561198000000001', 'name': 'Fixture'}
capture = steam_observation_sync.capture_character


def guarded_capture():
    assert online._CHARACTER_SELECTION_LOCK.locked(), 'Consent must be captured while the owner is locked'
    return capture()


with patch.object(steam_observation_sync, 'capture_character', side_effect=guarded_capture):
    authorized = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter', peer)
assert stored(authorized)[0] == first and stored(authorized)[1]['_directory_character'] == first

# Never block a Steam reader when selection is already in progress.
online._CHARACTER_SELECTION_LOCK.acquire()
try:
    unassigned = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter',
                                                     dict(peer, _directory_character=first))
finally:
    online._CHARACTER_SELECTION_LOCK.release()
assert stored(unassigned)[0] is None and stored(unassigned)[1]['_directory_character'] is False

# A stale caller snapshot must not authorize the now-selected second character.
select(second)
stale = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter',
                                           dict(peer, _directory_character=first))
assert stored(stale)[0] == second and stored(stale)[1]['_directory_character'] is False
assert detection_history.update_detection(stale, 'Steam changed', 'Arena',
                                           dict(peer, name='Changed', _directory_character=second))
assert stored(stale)[1]['_directory_character'] is False and stored(stale)[1]['name'] == 'Changed'

with patch.object(steam_observation_sync, 'capture_character', return_value=first):
    inconsistent = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter', peer)
assert stored(inconsistent)[0] == second and stored(inconsistent)[1]['_directory_character'] is False
with patch.object(steam_observation_sync, 'capture_character', side_effect=RuntimeError('fixture')):
    inaccessible = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter', peer)
assert stored(inaccessible)[1]['_directory_character'] is False

# A negative decision made before the guarded write must not become positive.
refused = detection_history.record_detection('Steam fixture', 'Arena', 'steam_encounter',
                                             dict(peer, _directory_character=False))
assert stored(refused)[1]['_directory_character'] is False
assert detection_history.update_detection(refused, 'Steam changed', metadata=dict(peer, _directory_character=second))
assert stored(refused)[1]['_directory_character'] is False

# Updates preserve a previously positive provenance as well as an old absent
# marker; current withdrawal is checked separately by the sync worker.
assert detection_history.update_detection(authorized, 'Steam changed', metadata=dict(peer, _directory_character=False))
assert stored(authorized)[1]['_directory_character'] == first
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('UPDATE detection_history SET metadata=? WHERE id=?', (encrypt_value(json.dumps(peer)), authorized))
assert detection_history.update_detection(authorized, 'Steam changed', metadata=dict(peer, _directory_character=second))
assert '_directory_character' not in stored(authorized)[1]

# Real Steam-history updates must not restore the earlier in-memory decision.
steam_history._known.clear()
with patch.object(steam_history, '_directory_character', return_value=first):
    assert steam_history.observe('active', [peer], 'Arena') == 1
    event_id = steam_history._known[peer['id']]['id']
    assert stored(event_id)[0] == second and stored(event_id)[1]['_directory_character'] is False
    assert steam_history.observe('active', [dict(peer, name='Updated')], 'Arena') == 1
    assert stored(event_id)[1]['_directory_character'] is False
    steam_history.begin_arena()
    assert steam_history.finish_arena('victory', '2026-11-28 12:00:00')
    assert stored(event_id)[1]['_directory_character'] is False
    assert stored(event_id)[1]['outcome'] == 'victory'

# Corrupt legacy metadata is never overwritten or replaced by a claimed consent.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('UPDATE detection_history SET metadata=? WHERE id=?', (b'bad-ciphertext', refused))
assert not detection_history.update_detection(refused, 'Do not replace', metadata=dict(peer, _directory_character=second))
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT metadata FROM detection_history WHERE id=?', (refused,)).fetchone()[0] == b'bad-ciphertext'

print('Guarded Steam ownership, provenance preservation and stale updates verified.')
