"""Exercise account-conflict propagation with synthetic responses and data."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from service_contract_fixture import contract_patch
_service_contract_patch = contract_patch()
_service_contract_patch.start()
import io
import json
import os
from unittest.mock import patch
from urllib.error import HTTPError

from flask import Flask, jsonify

app = Flask(__name__)
from application import runtime_paths

images = Path(os.environ['APPDATA']) / 'runtime-images'
images.mkdir(parents=True, exist_ok=True)
runtime_paths.image_dir = lambda: images
from application import online_leaderboard as online


def remote_error(code):
    data = json.dumps({'error': code}).encode('utf-8')
    return HTTPError('http://127.0.0.1:8000/fixture', 409, 'Conflict', {}, io.BytesIO(data))


client = app.test_client()
with patch.object(online, '_base_url', return_value='http://127.0.0.1:8000'), \
     patch.object(online, '_credentials', return_value='synthetic-token'), \
     patch.object(online, '_rotate_token') as rotate, \
     patch.object(online, 'build_opener') as opener, \
     patch.object(online, '_steam_failure', side_effect=lambda _stage, _error: (jsonify(error='unavailable'), 503)):
    for method in ('auto', 'manual'):
        opener.return_value.open.side_effect = remote_error('steam_account_history_conflict')
        online._AUTO_LOGIN_PROOF = 'a' * 64
        route = '/online-leaderboard/steam-auto-confirm' if method == 'auto' else '/online-leaderboard/steam-confirm'
        response = client.post(route, json={} if method == 'auto' else {'code': '12345678'})
        assert response.status_code == 409, (method, response.status_code)
        assert response.get_json() == {'error': 'steam_account_history_conflict'}
    # An unrelated conflict must not be mislabelled as an account change.
    opener.return_value.open.side_effect = remote_error('other_conflict')
    response = client.post('/online-leaderboard/steam-confirm', json={'code': '12345678'})
    assert response.status_code == 503 and response.get_json()['error'] == 'unavailable'
    rotate.assert_not_called()

# Only the current development installation's anonymous conflict count reaches
# settings; no Steam IDs or event identifiers are returned to the interface.
from application import steam_observation_sync
identity = '123e4567-e89b-42d3-a456-426614174000'
root = 'http://127.0.0.1:8000'
with patch.object(online, '_base_url', return_value=root), \
     patch.object(online, '_settings', return_value=(True, identity, b'fixture', False, root)), \
     patch.object(online, '_language_permission', return_value=0), \
     patch.object(online, '_language_remove_pending', return_value=False), \
     patch.object(online, '_steam_settings', return_value=(False, False)), \
     patch.object(online, 'FROZEN', False), \
     patch.object(steam_observation_sync, 'conflict_count', return_value=2) as count:
    response = client.get('/online-leaderboard/settings')
    assert response.status_code == 200
    assert response.get_json()['steam_observation_conflicts'] == 2
    count.assert_called_once_with((root, identity))
    count.reset_mock()
    with patch.object(online, '_settings', return_value=(False, identity, b'fixture', False, root)):
        assert client.get('/online-leaderboard/settings').get_json()['steam_observation_conflicts'] == 0
        count.assert_not_called()
    with patch.object(online, 'FROZEN', True):
        assert client.get('/online-leaderboard/settings').get_json()['steam_observation_conflicts'] == 0
        count.assert_not_called()

# The transport must expose only an explicit, well-formed observation conflict;
# older servers and unrelated 409s remain failures and do not start isolation.
from application.steam_observation_export import ObservationConflict
from application import service_contract
service_contract._load_contract()[1]['remote:observations_scoped'] = '/fixture/scoped_observations'
with patch.object(online, '_base_url', return_value='http://127.0.0.1:8000'), \
     patch.object(online, 'build_opener') as opener:
    def send_conflict(payload, path='remote:observations', method='POST', status=409):
        data = json.dumps(payload).encode('utf-8')
        error = HTTPError('http://127.0.0.1:8000/fixture', status, 'Conflict', {}, io.BytesIO(data))
        opener.return_value.open.side_effect = error
        try:
            online._call(method, path, {'observations': []}, root='http://127.0.0.1:8000')
        except Exception as result:
            error.close()
            return result
        raise AssertionError('conflict accepted')

    result = send_conflict({'error': 'steam_observation_conflict', 'event_ids': [1, 2]})
    assert isinstance(result, ObservationConflict) and result.event_ids == [1, 2]
    result = send_conflict({'error': 'steam_observation_conflict', 'event_ids': [1, 2]}, 'remote:observations_scoped')
    assert isinstance(result, ObservationConflict) and result.event_ids == [1, 2]
    for ids in (None, [], [True], [1, 1], ['1'], [0]):
        result = send_conflict({'error': 'steam_observation_conflict', 'event_ids': ids})
        assert isinstance(result, HTTPError) and result.tracker_observation_reason == 'observation_conflict'
    assert isinstance(send_conflict({'error': 'other', 'event_ids': [1]}), HTTPError)
    assert isinstance(send_conflict({'error': 'steam_observation_conflict', 'event_ids': [1]}, 'remote:metadata'), HTTPError)

    # Diagnostics retain only known fixed categories on the observation POST;
    # free text, event data, other operations and HTTP statuses never enter it.
    for field, value, expected in (
            ('message', 'Observation authorization unavailable or revoked.', 'observation_authorization'),
            ('message', 'Game name authorization unavailable or revoked.', 'game_name_authorization'),
            ('message', 'Participation changed.', 'participation_changed'),
            ('error', 'observation_consent_unavailable', 'observation_consent_unavailable')):
        for path in ('remote:observations', 'remote:observations_scoped'):
            result = send_conflict({field: value, 'sensitive': 'private response content'}, path)
            assert isinstance(result, HTTPError) and result.tracker_observation_reason == expected
            assert 'private' not in result.tracker_observation_reason
    for payload, path, method, status in (
            ({'message': 'private response content'}, 'remote:observations', 'POST', 409),
            ({'message': ['Participation changed.']}, 'remote:observations', 'POST', 409),
            ({'error': {'nested': 'private'}}, 'remote:observations', 'POST', 409),
            ({'message': 'Participation changed.'}, 'remote:metadata', 'POST', 409),
            ({'message': 'Participation changed.'}, 'remote:observations', 'GET', 409),
            ({'message': 'Participation changed.'}, 'remote:observations', 'POST', 503)):
        result = send_conflict(payload, path, method, status)
        assert isinstance(result, HTTPError) and not hasattr(result, 'tracker_observation_reason')
