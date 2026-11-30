"""Run the dashboard route with disposable synthetic captures only."""
from pathlib import Path
import sqlite3
import tempfile
import uuid
from contextlib import closing
from unittest.mock import patch
from flask import Flask

app = Flask(__name__)
from application import character_data_scope, detection_history, players, init
from application.secur import encrypt_value


with tempfile.TemporaryDirectory(prefix='dashboard-captures-') as directory:
    path = Path(directory) / 'captures.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE tabel_captures (id INTEGER PRIMARY KEY, victory BLOB, defeat BLOB, '
                   'egality BLOB, time BLOB, date BLOB, mode BLOB)')
        db.execute('CREATE TABLE capture_character_owner (capture_id INTEGER PRIMARY KEY, character_id TEXT)')
        def capture(ident, owner, mode, flags):
            db.execute('INSERT INTO tabel_captures VALUES (?,?,?,?,?,?,?)',
                       (ident, *(encrypt_value(value) for value in (*flags, '42', '2000-01-01 10:00:00', mode))))
            db.execute('INSERT INTO capture_character_owner VALUES (?,?)', (ident, owner))
        capture(1, 'first', 'Arena', ('1', '0', '0'))
        capture(2, 'second', 'Arena', ('0', '1', '0'))
        capture(3, 'first', 'Defense', ('0', '1', '0'))
    with patch.object(players, 'database_capture', str(path)), \
         patch.object(character_data_scope, 'current_character', return_value='first'), \
         patch.object(detection_history, 'read_dominance_history', return_value=[]) as history:
        client = app.test_client()
        response = client.get('/api/statistics/dashboard?mode=Arena&period=all')
        assert response.status_code == 200, response.data
        data = response.get_json()
        assert data['character_id'] == 'first' and data['sample_count'] == 1, data
        assert data['outcomes']['victory'] == 1 and data['outcomes']['defeat'] == 0, data
        assert data['recent'][0]['id'] == 1, data
        assert data['dominance'] == {'dominated': 0, 'dominant': 0}, data
        assert data['dominance_players'] == {'dominated': [], 'dominant': []}, data
        assert data['rivals'] == [], data
        defense = client.get('/api/statistics/dashboard?mode=Defense&period=all').get_json()
        assert defense['rivals'] == [] and defense['dominance_players'] == {'dominated': [], 'dominant': []}
        assert history.call_count == 1
        assert client.get('/api/statistics/dashboard?mode=Arena&period=invalid').status_code == 400
        with patch.object(character_data_scope, 'current_character', side_effect=['first', 'second']):
            assert client.get('/api/statistics/dashboard?mode=Arena&period=all').status_code == 409
        with patch.object(character_data_scope, 'current_character', return_value=None):
            assert client.get('/api/statistics/dashboard?mode=Arena&period=all').status_code == 409
        synthetic = [{'id': 20, 'date': '2000-01-01', 'mode': 'Arena',
                      'steam': {'id': '76561198000000001', 'name': 'Adversaire fictif',
                                'outcome': 'victory', 'result_scope': 'tracker_encounter_v1'}}]
        with patch.object(detection_history, 'read_dominance_history', return_value=synthetic) as scoped_history:
            response = client.get('/api/statistics/dashboard?mode=Arena&period=all')
            assert response.status_code == 200
            data = response.get_json()
            scoped_history.assert_called_once_with('first')
            assert data['dominance'] == {'dominated': 1, 'dominant': 0}
            assert data['dominance_players']['dominated'][0]['name'] == 'Adversaire fictif'
            assert data['dominance_players']['dominant'] == []
            assert data['rivals'] == []  # A single duel is still a dominance relationship.

    # Last-mode fallback and persisted combat data stay bound to one UUID.
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    user_path = Path(directory) / 'user.sqlite'
    with closing(sqlite3.connect(user_path)) as db, db:
        db.execute('CREATE TABLE tracker_character_last_mode (character_id TEXT PRIMARY KEY, mode TEXT NOT NULL)')
        db.execute('INSERT INTO tracker_character_last_mode VALUES (?,?)', (second, 'Invasion'))
    with closing(sqlite3.connect(path)) as db, db:
        capture(4, first, 'Defense', ('1', '0', '0'))
        capture(5, second, 'Arena', ('1', '0', '0'))
    with patch.object(players, 'database_capture', str(path)), patch.object(init, 'database_user', str(user_path)), \
         patch.object(character_data_scope, 'current_character', return_value=first):
        client = app.test_client()
        response = client.get('/api/statistics/last-mode')
        assert response.status_code == 200 and response.get_json() == {'character_id':first, 'mode':'Defense', 'source':'capture'}
        with patch.object(character_data_scope, 'current_character', return_value=second):
            response = client.get('/api/statistics/last-mode')
            assert response.get_json() == {'character_id':second, 'mode':'Invasion', 'source':'combat'}
        with patch.object(character_data_scope, 'current_character', return_value=str(uuid.uuid4())):
            assert client.get('/api/statistics/last-mode').get_json()['source'] == 'default'
        with patch.object(character_data_scope, 'current_character', side_effect=[first, second]):
            assert client.get('/api/statistics/last-mode').status_code == 409
        with patch.object(character_data_scope, 'current_character', return_value=None):
            assert client.get('/api/statistics/last-mode').status_code == 409
