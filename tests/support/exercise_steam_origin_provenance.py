"""Use real history and archive code on private, synthetic data only."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import types
import uuid

from flask import Flask

app = Flask(__name__)
from application import runtime_paths  # noqa: E402
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA']) / 'test-runtime-images'
runtime_paths.data_dir().mkdir(parents=True, exist_ok=True)
from application import init, detection_history, steam_history, steam_observation_sync  # noqa: E402
from application.leaderboard_namespaces import LeaderboardNamespace  # noqa: E402
from application.secur import decrypt_value, encrypt_value  # noqa: E402

online = types.ModuleType('application.online_leaderboard')
online._CHARACTER_SELECTION_LOCK = threading.Lock()
online._LOCK = threading.Lock()
sys.modules['application.online_leaderboard'] = online
steam_observation_sync.notify = lambda event_id: None
owner = str(uuid.uuid4())
first, second = LeaderboardNamespace.development('http://127.0.0.1:8000'), LeaderboardNamespace.development('http://localhost:8000')
installations = {first: str(uuid.uuid4()), second: str(uuid.uuid4())}

with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (owner,))
    db.execute('CREATE TABLE tracker_character_selection '
               '(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (owner,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
    for ns in (first, second):
        db.execute('CREATE TABLE ' + ns.quoted('online_leaderboard') +
                   '(id INTEGER PRIMARY KEY,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER,'
                   'uuid TEXT,token BLOB,server_url TEXT,server_consent_url TEXT)')
        db.execute('INSERT INTO ' + ns.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
                   (installations[ns], b'secret-fixture', ns.origin, ns.origin))
        db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_protocol') +
                   '(id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT,legacy_character_id TEXT)')
        db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') + " VALUES(1,'adopted',?,?,?)",
                   (ns.origin, installations[ns], owner))
        db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_consent') +
                   '(character_id TEXT PRIMARY KEY,allowed INTEGER)')
        db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_consent') + ' VALUES(?,1)', (owner,))


def stored(event_id, table='detection_history'):
    key = 'id' if table == 'detection_history' else 'original_id'
    with closing(sqlite3.connect(init.database_capture)) as db:
        row = db.execute('SELECT character_id,metadata FROM ' + table + ' WHERE ' + key + '=?', (event_id,)).fetchone()
    return row[0], json.loads(decrypt_value(row[1]).decode('utf-8'))


peer = {'id': '76561198000000001', 'name': 'Fixture'}
assert steam_history.observe('active', [peer], 'Arena', namespace=first) == 1
event_first = steam_history._known[peer['id']]['id']
first_proof = steam_observation_sync._origin_key(first.origin, installations[first])
assert stored(event_first)[0] == owner
assert stored(event_first)[1]['_directory_character'] == owner
assert stored(event_first)[1]['_directory_origin'] == first_proof
assert installations[first] not in json.dumps(stored(event_first)[1])
assert 'secret-fixture' not in json.dumps(stored(event_first)[1])

# The same peer and character observed by another installation are a new row.
assert steam_history.observe('active', [peer], 'Arena', namespace=second) == 1
event_second = steam_history._known[peer['id']]['id']
assert event_second != event_first
second_proof = steam_observation_sync._origin_key(second.origin, installations[second])
assert stored(event_second)[1]['_directory_origin'] == second_proof
assert stored(event_first)[1]['_directory_origin'] == first_proof

# A new installation at the same origin must not inherit the prior marker.
new_installation = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE ' + second.quoted('online_leaderboard') + ' SET uuid=?', (new_installation,))
    db.execute('UPDATE ' + second.quoted('leaderboard_character_protocol') + ' SET installation=?', (new_installation,))
assert steam_history.observe('active', [peer], 'Arena', namespace=second) == 1
event_third = steam_history._known[peer['id']]['id']
third_proof = steam_observation_sync._origin_key(second.origin, new_installation)
assert event_third not in (event_first, event_second)
assert stored(event_third)[1]['_directory_origin'] == third_proof

# Ordinary tracker call sites do not pass a namespace. Once activation is fixed,
# those calls must still capture the selected local origin and never consult
# the historical public settings or token.
from application.leaderboard_namespaces import activate  # noqa: E402
activate(first)
online._settings = lambda: (_ for _ in ()).throw(AssertionError('public settings read'))
online._base_url = lambda: first.origin
online._stored_token = lambda root, *, namespace=None: (_ for _ in ()).throw(AssertionError('token read while starting'))
steam_history.character_changed()
assert steam_observation_sync.capture_character() == owner
assert steam_history.observe('active', [peer], 'Arena') == 1
implicit_id = steam_history._known[peer['id']]['id']
assert stored(implicit_id)[1]['_directory_origin'] == first_proof
assert steam_history._known[peer['id']]['namespace'] == first
steam_history.begin_arena()
assert steam_history._arena['participants'][peer['id']]['namespace'] == first
steam_history.cancel_arena()
steam_history.begin_pvp_encounter('Invasion')
assert steam_history._pvp_encounter['participants'][peer['id']]['namespace'] == first
steam_history.cancel_pvp_encounter()
threads = []
class FakeThread:
    def __init__(self, **kwargs):
        threads.append(kwargs)
    def start(self):
        pass
steam_observation_sync.threading.Thread = FakeThread
assert steam_observation_sync.start()
assert threads[0]['kwargs']['namespace'] == first

# A live probable role is frozen only onto its same defense observation, with
# the already-authorized character/origin and never onto an earlier fight.
from application.overlay_peer_roles import RoleTracker  # noqa: E402
steam_history.character_changed()
assert steam_history.observe('active', [peer], 'Defense', namespace=first) == 1
roles = RoleTracker()
roles.update_peers('active', [peer])
roles.observe({'name': 'Different game name', 'role': 'invader', 'event': 'invaded',
               'mode': 'Defense', 'relation': 'opponent'})
steam_history.begin_pvp_encounter('Defense', namespace=first)
role_event = steam_history._pvp_encounter['participants'][peer['id']]['id']
token = steam_history.pvp_role_token()
steam_history.capture_pvp_invaders(token, roles.defense_invader_snapshot())
live_role_data = stored(role_event)[1]
assert live_role_data['peer_role'] == 'invader' and live_role_data['peer_role_basis'] == 'session_inference_v1'
assert live_role_data['_directory_character'] == owner and live_role_data['_directory_origin'] == first_proof
roles.observe({'name': 'Different game name', 'role': 'invader', 'event': 'died',
               'mode': 'Defense', 'relation': 'opponent'})
steam_history.capture_pvp_invaders(token, roles.defense_invader_snapshot())
steam_history.finish_pvp_encounter('victory', '2026-11-30 22:00:00', 'Defense')
role_data = stored(role_event)[1]
assert role_data['peer_role'] == 'invader' and role_data['peer_role_basis'] == 'session_inference_v1'
assert role_data['_directory_character'] == owner and role_data['_directory_origin'] == first_proof
assert 'peer_role' not in stored(implicit_id)[1]
steam_history.observe('active', [peer], 'Defense', namespace=first)
assert stored(role_event)[1]['peer_role'] == 'invader'
steam_history.begin_pvp_encounter('Defense', namespace=first)
next_role_event = steam_history._pvp_encounter['participants'][peer['id']]['id']
assert next_role_event != role_event and 'peer_role' not in stored(next_role_event)[1]
steam_history.cancel_pvp_encounter()

# An update may change details, but may not replace or add frozen provenance.
assert detection_history.update_detection(event_first, 'Updated', metadata=dict(peer, _directory_character=owner, _directory_origin=third_proof))
assert stored(event_first)[1]['_directory_origin'] == first_proof
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('UPDATE detection_history SET metadata=? WHERE id=?', (encrypt_value(json.dumps(peer)), event_first))
assert detection_history.update_detection(event_first, 'Updated again', metadata=dict(peer, _directory_character=owner, _directory_origin=third_proof))
assert '_directory_origin' not in stored(event_first)[1]

# The exact capture-time choice is rechecked under both nonblocking locks.
candidate = steam_observation_sync.capture_provenance(second)
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE ' + second.quoted('leaderboard_character_consent') + ' SET allowed=0')
event_refused = detection_history.record_detection('Fixture', 'Arena', 'steam_encounter',
    dict(peer, _directory_character=owner, _directory_origin=candidate['origin_key']), namespace=second)
assert stored(event_refused)[1]['_directory_character'] is False
assert stored(event_refused)[1]['_directory_origin'] is False
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('UPDATE ' + second.quoted('leaderboard_character_consent') + ' SET allowed=1')
online._LOCK.acquire()
try:
    event_busy = detection_history.record_detection('Fixture', 'Arena', 'steam_encounter',
        dict(peer, _directory_character=owner, _directory_origin=candidate['origin_key']), namespace=second)
finally:
    online._LOCK.release()
assert stored(event_busy)[1]['_directory_character'] is False
assert stored(event_busy)[1]['_directory_origin'] is False

# Use the actual archive and restore routes; both must preserve the ciphertext.
fake_functions = types.ModuleType('application.functions')
fake_functions.run_monitor = False
fake_functions.monitor_lock = threading.Lock()
fake_functions.invasion_search_history_id = None
sys.modules['application.functions'] = fake_functions
import application
application.functions = fake_functions
application.online_leaderboard = online
from application import history_archives  # noqa: E402,F401
client = app.test_client()
response = client.post('/history-archives?expected_character=' + owner)
assert response.status_code == 200, response.get_data(as_text=True)
with closing(sqlite3.connect(init.database_capture)) as db:
    archive_id = db.execute('SELECT id FROM history_archives ORDER BY id DESC LIMIT 1').fetchone()[0]
assert stored(event_second, 'history_archive_events')[1]['_directory_origin'] == second_proof
assert stored(event_third, 'history_archive_events')[1]['_directory_origin'] == third_proof
response = client.post('/history-archives/' + str(archive_id) + '/restore?expected_character=' + owner)
assert response.status_code == 200, response.get_data(as_text=True)
assert stored(event_second)[1]['_directory_origin'] == second_proof
assert stored(event_third)[1]['_directory_origin'] == third_proof
