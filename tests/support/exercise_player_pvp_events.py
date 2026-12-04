"""Exercise local player event projection and pagination on isolated data."""
import sqlite3
from unittest.mock import patch
from flask import Flask

app = Flask(__name__)
from application import players

ally = '76561198000000001'
host = '76561198000000002'
invader = '76561198000000003'
events = []
for index in range(25):
    events.append({
        'event_id': f'123e4567-e89b-42d3-a456-{index:012d}',
        'event_type': 'death', 'occurred_at': f'2026-12-03T11:00:{index:02}Z',
        'participant_role': 'ally', 'reporter_role': 'host', 'outcome': 'victory',
        'reporter_outcome': 'victory', 'reporter_duration_seconds': index, 'subject_role': 'invader',
        'subject_steam_id': invader, 'subject_is_reporter': False,
        'duration_seconds': index, 'reason': None,
    })
observations = [
    {'id': 42, 'mode': 'Defense', 'date': '2026-12-03 11:00:00', 'event': 'steam_encounter',
     'steam': {'id': ally, 'name': 'Synthetic ally', 'pvp_events': events,
               'session_host': 'reporter', 'session_host_basis': 'defense_world_v1',
               'outcome': 'defeat', 'match_date': '2026-12-03 12:00:00',
               'result_scope': 'tracker_encounter_v1'}},
    {'id': 43, 'mode': 'Defense', 'date': '2026-12-03 10:50:00', 'event': 'steam_encounter',
     'steam': {'id': invader, 'name': 'Synthetic invader'}},
]
with sqlite3.connect(players.database_capture) as db:
    db.execute('CREATE TABLE IF NOT EXISTS tabel_captures '
               '(id INTEGER PRIMARY KEY, name TEXT, victory TEXT, defeat TEXT, egality TEXT, '
               'time TEXT, date TEXT, mode TEXT)')

client = app.test_client()
with patch.object(players.capture_ownership, 'clause', return_value=('1=1', ())), \
     patch.object(players, 'decrypt_rows', side_effect=lambda rows: rows), \
     patch.object(players, 'read_sightings', return_value=[]), \
     patch.object(players, 'read_steam_history', return_value=observations), \
     patch.object(players.steam_game_names, 'read_names', return_value={ally: ['Chevalier lunaire', 'Ancien nom']}), \
     patch.object(players.steam_friendships, 'known_relationships', return_value={}), \
     patch.object(players.steam_avatar_store, 'available', return_value=set()), \
     patch.object(players.player_tags, 'annotate', side_effect=lambda entries, owner: entries), \
     patch.object(players, '_with_tracker_members', side_effect=lambda entries, **kwargs: (entries, False, 0, True, True)), \
     patch.object(players, '_tracker_members', return_value=({}, False, 0, True, True)), \
     patch.object(players, '_tracker_revision', return_value=0), \
     patch.object(players, '_owner', return_value='synthetic-character'):
    built, _ = players._build_players('synthetic-character')
    entry = next(player for player in built if player.get('steam', {}).get('id') == ally)
    assert entry['steam']['game_names'] == ['Chevalier lunaire', 'Ancien nom']
    assert next(player for player in built if player.get('steam', {}).get('id') == invader)['steam'].get('game_names') is None
    assert len(entry['history']) == 26
    assert entry['victories'] == entry['defeats'] == 0  # legacy arena counters stay separate
    assert 'ally' in entry['roles'] and 'ally' in entry['relations']
    assert sum(item['kind'] == 'participant_event' for item in entry['history']) == 25
    assert next(item for item in entry['history'] if item['kind'] == 'steam')['outcome_perspective'] == 'tracker'
    steam = observations[0]['steam']
    steam['_pvp_managed'] = True
    steam['_pvp_outcome_event_id'] = events[0]['event_id']
    steam['outcome'] = 'victory'
    linked, _ = players._build_players('synthetic-character')
    linked_entry = next(player for player in linked if player.get('steam', {}).get('id') == ally)
    assert len(linked_entry['history']) == 25  # The exact result is already represented.
    steam['outcome'] = 'defeat'
    conflicting, _ = players._build_players('synthetic-character')
    conflicting_entry = next(player for player in conflicting if player.get('steam', {}).get('id') == ally)
    assert len(conflicting_entry['history']) == 26  # Keep a contradictory legacy score.
    steam.pop('outcome')
    steam['tracker_outcome'] = 'victory'
    steam['tracker_outcome_scope'] = 'observed_during_fight_v1'
    linked_shared, _ = players._build_players('synthetic-character')
    linked_shared_entry = next(player for player in linked_shared if player.get('steam', {}).get('id') == ally)
    assert len(linked_shared_entry['history']) == 25  # The exact shared tracker result is represented.
    steam.pop('_pvp_outcome_event_id')
    unlinked_shared, _ = players._build_players('synthetic-character')
    unlinked_entry = next(player for player in unlinked_shared if player.get('steam', {}).get('id') == ally)
    shared = next(item for item in unlinked_entry['history'] if item['kind'] == 'steam')
    assert shared['outcome'] == 'victory' and shared['outcome_perspective'] == 'tracker'
    steam['tracker_outcome_scope'] = 'untrusted'
    untrusted, _ = players._build_players('synthetic-character')
    untrusted_entry = next(player for player in untrusted if player.get('steam', {}).get('id') == ally)
    assert next(item for item in untrusted_entry['history'] if item['kind'] == 'steam')['outcome'] is None
    steam.pop('tracker_outcome')
    steam.pop('tracker_outcome_scope')
    steam['outcome'] = 'defeat'
    steam.pop('_pvp_managed')
    first = client.get('/players?limit=30&offset=0').get_json()
    alias_search = client.get('/players', query_string={'limit': 30, 'q': 'chevalier lunaire'}).get_json()
    assert alias_search['filtered_count'] == 1 and alias_search['players'][0]['steam']['id'] == ally
    sent = next(player for player in first['players'] if player.get('steam', {}).get('id') == ally)
    assert len(sent['history']) == 20 and sent['history_has_more'] and sent['history_total'] == 26
    response = client.get(f'/players/steam/{ally}/history', query_string={
        'snapshot': first['snapshot'], 'offset': 20,
    })
    assert response.status_code == 200
    page = response.get_json()
    assert len(page['history']) == 6 and not page['has_more'] and page['next_offset'] == 26
    assert len({item['event_id'] for item in sent['history'] + page['history']
                if item['kind'] == 'participant_event'}) == 25
    assert client.get(f'/players/steam/{ally}/history?snapshot=bad&offset=20').status_code == 409
    assert client.get(f'/players/steam/{ally}/history', query_string={
        'snapshot': first['snapshot'], 'offset': -1,
    }).status_code == 400
    assert client.get('/players/steam/bad/history?snapshot=x').status_code == 400
    with patch.object(players, '_owner', return_value='different-character'):
        assert client.get(f'/players/steam/{ally}/history', query_string={
            'snapshot': first['snapshot'], 'offset': 20,
        }).status_code == 409

print('Participant results, history pagination and character isolation OK.')
