"""Exercise archive collision handling and the route with synthetic data only."""
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flask import Flask

app = Flask(__name__)
from application import character_data_scope, detection_history, players


def encrypted(tag, value):
    return (tag + '|' + value).encode('utf-8')


def decode(value):
    return value.split(b'|', 1)[1]


def metadata(sid, outcome):
    return json.dumps({'id': sid, 'outcome': outcome, 'result_scope': 'tracker_encounter_v1'})


with tempfile.TemporaryDirectory(prefix='dominance-fixture-') as directory:
    path = Path(directory) / 'history.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('''CREATE TABLE detection_history
          (id INTEGER PRIMARY KEY, recorded_at TEXT, mode TEXT, kind TEXT, message BLOB, metadata BLOB, character_id TEXT)''')
        db.execute('''CREATE TABLE history_archive_events
          (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, message BLOB, metadata BLOB, character_id TEXT)''')
        def insert(table, ident, owner, outcome, sid, tag, date='2026-01-01', mode='Arena'):
            data = (ident, date, mode, 'steam_encounter', encrypted(tag, 'event'),
                    encrypted(tag, metadata(sid, outcome)), owner)
            if table == 'detection_history':
                db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?,?)', data)
            else:
                db.execute('INSERT INTO history_archive_events VALUES (?,?,?,?,?,?,?,?)', (1, *data))
        sid, other = '76561198000000001', '76561198000000002'
        # Same result encrypted differently in active and archived data: once.
        insert('detection_history', 1, 'first', 'victory', sid, 'a')
        insert('history_archive_events', 1, 'first', 'victory', sid, 'b')
        db.execute('''INSERT INTO history_archive_events
                      SELECT 2,original_id,recorded_at,mode,kind,message,metadata,character_id
                      FROM history_archive_events WHERE original_id=1''')
        insert('history_archive_events', 2, 'first', 'defeat', other, 'a')
        # A colliding owner and contradictory copies are excluded altogether.
        insert('detection_history', 3, 'first', 'victory', sid, 'a')
        insert('history_archive_events', 3, 'second', 'victory', sid, 'b')
        insert('detection_history', 4, 'first', 'victory', sid, 'a')
        insert('history_archive_events', 4, 'first', 'defeat', sid, 'b')
        insert('detection_history', 5, 'second', 'victory', sid, 'a')
        insert('detection_history', 6, None, 'victory', sid, 'a')
        insert('detection_history', 7, 'first', 'victory', sid, 'a', mode='Defense')

    def owner(scope):
        if scope not in (None, '', 'current', 'unassigned'):
            raise character_data_scope.ScopeUnavailable('invalid_scope')
        return None if scope == 'unassigned' else 'first'

    with patch.object(detection_history, '_connect', side_effect=lambda: sqlite3.connect(path)), \
         patch.object(detection_history, 'decrypt_value', side_effect=decode), \
         patch.object(character_data_scope, 'view_character', side_effect=owner):
        client = app.test_client()
        response = client.get('/api/dominance')
        assert response.status_code == 200, response.data
        assert response.get_json() == {'character_id': 'first', 'selected': True, 'dominated': 1, 'dominant': 1}
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DELETE FROM detection_history WHERE id=1')
        assert client.get('/api/dominance').get_json()['dominated'] == 1
        unassigned = client.get('/api/dominance?scope=unassigned').get_json()
        assert unassigned == {'character_id': None, 'selected': False, 'dominated': 1, 'dominant': 0}
        assert client.get('/api/dominance?scope=other').status_code == 400
        with patch.object(character_data_scope, 'view_character', return_value=None):
            empty = client.get('/api/dominance').get_json()
            assert empty == {'character_id': None, 'selected': False, 'dominated': None, 'dominant': None}
        with patch.object(character_data_scope, 'view_character', side_effect=['first', 'second']):
            assert client.get('/api/dominance').status_code == 409
