"""A fixed offline runtime must track locally without reading public credentials."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import types
import uuid
from unittest.mock import patch
from flask import Flask

app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA']) / 'test-runtime-images'

folder = Path(os.environ['APPDATA'])
init = types.ModuleType('application.init')
init.database_user = str(folder / 'user.sqlite')
init.database_setting = str(folder / 'settings-must-not-exist.sqlite')
init.database_capture = str(folder / 'capture.sqlite')
sys.modules['application.init'] = init
from application.leaderboard_namespaces import LeaderboardNamespace, activate, registered_namespaces
offline = activate(LeaderboardNamespace.offline())
from application import character_stats, mode_stats, steam_history, steam_observation_sync

ident = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (ident,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'none',NULL)", (ident,))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))

with patch.object(character_stats, '_encrypt', side_effect=lambda value: value.encode()), \
        patch.object(character_stats, '_decrypt', side_effect=lambda value: value):
    mode_stats.add_mode_score('Invasion', 0,0,0,1,0,0,0,0,0)
    mode_stats.add_mode_score('Invasion', 1,0,0,0,0,0,0,0,0)
    with closing(sqlite3.connect(init.database_user)) as db:
        assert character_stats.snapshot(db, ident)['Invasion']['victory'] == 1
        assert offline in registered_namespaces(db)
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='leaderboard_event_outbox'").fetchone() is None
        assert db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (offline.table('leaderboard_event_outbox'),)).fetchone() is None
assert not Path(init.database_setting).exists()

online = types.ModuleType('application.online_leaderboard')
online._base_url = lambda: 'http://127.0.0.1:8000'
online._settings = lambda: (_ for _ in ()).throw(AssertionError('public settings read'))
online._stored_token = lambda *a, **k: (_ for _ in ()).throw(AssertionError('public token read'))
sys.modules['application.online_leaderboard'] = online
assert steam_observation_sync.capture_character() is False
assert steam_observation_sync.capture_provenance() is None
assert steam_observation_sync.start() is False
seen = []
with patch.object(steam_history, '_record_peer', side_effect=lambda item, mode, namespace: seen.append((item, namespace)) or 1):
    assert steam_history.observe('active', [{'id':'76561198000000001','name':'fixture'}], 'Arena') == 1
    assert seen[0][1] == offline
    assert seen[0][0]['_directory_character'] is False and seen[0][0]['_directory_origin'] is False
    steam_history.begin_arena()
    assert steam_history._arena['participants']['76561198000000001']['namespace'] == offline
