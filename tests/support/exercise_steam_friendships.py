"""Exercise automatic Steam categories with an isolated data directory."""
from unittest.mock import patch
from contextlib import nullcontext
import sqlite3
from flask import Flask

app = Flask(__name__)
from application import players, steam_history, steam_friendships, player_tags, overlay_player_tags, tracker_overlay_scene
from application.detection_history import record_detection, read_steam_history

sid = '76561198000000001'
other = '76561198000000002'
peer = {'id': sid, 'name': 'Same name', 'steam_friend': True}
record_detection('Synthetic Steam encounter', 'Defense', 'steam_encounter', peer)
assert read_steam_history()[0]['steam']['steam_friend'] is True
with patch.object(steam_history, 'record_detection', return_value=1) as record, \
     patch.object(steam_history, 'update_detection', return_value=True) as update:
    assert steam_history.observe('active', [peer]) == 1
    assert record.call_args.args[3]['steam_friend'] is True
    assert steam_history.observe('active', [dict(peer, steam_friend=None)]) == 0
    assert steam_history.observe('active', [dict(peer, steam_friend=1)]) == 0
    assert steam_history.observe('active', [dict(peer, steam_friend=False)]) == 1
    assert update.call_args.args[3]['steam_friend'] is False
    assert steam_history.observe('active', [dict(peer, steam_friend=None)]) == 0
    steam_history.observe('disabled', [])

def event(number, ident, friend):
    return {'id':number, 'date':f'2026-01-01 12:00:{number:02}', 'mode':'Defense',
            'event':'steam_encounter', 'steam':{'id':ident, 'name':'Same name', 'steam_friend':friend}}

events = [event(5, sid, None), event(4, other, False), event(3, sid, True), event(2, other, True)]
assert steam_friendships.known_relationships(events) == {sid:True, other:False}
separate = player_tags.annotate([{'name':'Same name', 'steam_friend':True},
                                 {'name':'Same name', 'steam':{'id':sid}, 'steam_friend':True}])
assert separate[0]['categories'] == [] and separate[1]['categories'] == ['steam_friend']
with patch.object(players, 'read_steam_history', return_value=events), \
     patch.object(players, 'read_sightings', return_value=[]), \
     patch.object(players.steam_avatar_store, 'available', return_value=set()):
    client = app.test_client()
    response = client.get('/players/categories').get_json()
    assert [c['id'] for c in response['categories']] == ['steam_friend', 'tracker_user']
    assert response['counts']['steam_friend'] == 1
    tagged = client.get('/players?limit=30&category=steam_friend').get_json()
    assert tagged['filtered_count'] == 1 and tagged['players'][0]['steam']['id'] == sid
    assert tagged['players'][0]['categories'] == ['steam_friend']
    token = tagged['snapshot']
    # Simulate categories already used by an older installation on a
    # different character, without adding those defaults to fresh profiles.
    from application.secur import encrypt_value
    with sqlite3.connect(player_tags.database_setting) as db, db:
        db.executemany('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,0,?)', [
            (encrypt_value('game:legacy-friend'), 'friend', 'legacy-test-character'),
            (encrypt_value('game:legacy-rival'), 'rival', 'legacy-test-character'),
        ])
    retired = {c['id']:c for c in client.get('/players/categories').get_json()['categories']}
    assert all(retired[key]['former_default'] for key in ('friend', 'rival'))
    assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['friend'],'favourite':True}).status_code == 200
    result = client.get('/players', query_string={'limit':30, 'snapshot':token})
    assert result.status_code == 200 and result.get_json()['players'][0]['categories'] == ['steam_friend','friend']
    assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['steam_friend'],'favourite':True}).status_code == 400
    assert client.delete('/players/categories/steam_friend').status_code == 403
    # The overlay uses the Steam ID, never an identical character name, and
    # sees a preference edit immediately even while its cache is warm.
    with patch.object(overlay_player_tags, 'read_steam_history', return_value=events):
        cards = tracker_overlay_scene.cards({'status':'active','peers':[dict(peer, steam_friend=None)]}, {})
        overlay_player_tags.annotate(cards, {}, 'fra')
        assert cards[0]['favourite'] and [tag['name'] for tag in cards[0]['tags']] == ['Ami Steam','Ami']
        assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['rival'],'favourite':False}).status_code == 200
        cards = tracker_overlay_scene.cards({'status':'active','peers':[peer]}, {})
        overlay_player_tags.annotate(cards, {}, 'eng')
        assert not cards[0]['favourite'] and [tag['name'] for tag in cards[0]['tags']] == ['Steam friend','Rival']
        hidden = tracker_overlay_scene.cards({'status':'active','peers':[peer]}, {})
        overlay_player_tags.annotate(hidden, {'show_player_tags':False,'show_player_favourite':True}, 'fra')
        assert 'tags' not in hidden[0]
        assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['friend'],'favourite':True}).status_code == 200
        hidden = tracker_overlay_scene.cards({'status':'active','peers':[peer]}, {})
        overlay_player_tags.annotate(hidden, {'show_player_tags':True,'show_player_favourite':False}, 'fra')
        assert not hidden[0]['favourite'] and [tag['name'] for tag in hidden[0]['tags']] == ['Ami Steam','Ami']
    cards = tracker_overlay_scene.cards({'status':'active','peers':[dict(peer, id=other, steam_friend=False)]}, {})
    overlay_player_tags.annotate(cards, {}, 'fra')
    assert not cards[0]['favourite'] and cards[0]['tags'] == []
    assert player_tags.read_preferences().get('steam:' + other) is None
    # A newer confirmed revocation removes the automatic tag, not the manual one.
    events.insert(0, event(6, sid, False))
    tagged = client.get('/players?limit=30&category=steam_friend').get_json()
    assert tagged['filtered_count'] == 0
    manual = client.get('/players?limit=30&category=friend').get_json()['players']
    assert len(manual) == 1 and manual[0]['categories'] == ['friend']

    # A confirmed tracker participant is a separate, automatic Steam tag.
    # The category count only reads the cache; loading the player page is the
    # sole trigger for asynchronous lookups. No actual network is used here.
    from application import player_tracker_members
    character = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'
    player_tags.set_preference('steam', sid, ['friend'], True, character_id=character)
    state = {'matches':{sid:True}, 'revision':1, 'pending':True, 'complete':False, 'available':True, 'calls':[]}
    def snapshot(ids, *, scope, enabled=True, schedule=True):
        assert scope == character
        state['calls'].append((set(ids), schedule))
        return {ident:True for ident in ids if state['matches'].get(ident) is True}
    with patch.object(players, '_owner', return_value=character), \
         patch.object(players, '_selection_write', side_effect=nullcontext), \
         patch.object(player_tracker_members, 'snapshot', side_effect=snapshot), \
         patch.object(player_tracker_members, 'pending', side_effect=lambda ids, **kwargs: state['pending']) as pending_lookup, \
         patch.object(player_tracker_members, 'complete', side_effect=lambda ids, **kwargs: state['complete']), \
         patch.object(player_tracker_members, 'available', side_effect=lambda ids, **kwargs: state['available']), \
         patch.object(player_tracker_members, 'revision', side_effect=lambda: state['revision']):
        response = client.get('/players/categories').get_json()
        assert response['counts']['tracker_user'] == 1
        assert response['tracker_user_pending'] is True and response['tracker_user_revision'] == 1
        assert response['tracker_user_complete'] is False and response['tracker_user_available'] is True
        assert state['calls'] and all(not schedule for _, schedule in state['calls'])
        assert pending_lookup.call_args.kwargs['scope'] == character and pending_lookup.call_args.kwargs['renew'] is False
        client.get('/players/categories?watch_tracker_members=1')
        assert pending_lookup.call_args.kwargs['renew'] is True
        assert all(not schedule for _, schedule in state['calls'])
        tagged = client.get('/players?limit=30&category=tracker_user').get_json()
        assert tagged['filtered_count'] == 1 and tagged['players'][0]['steam']['id'] == sid
        assert tagged['players'][0]['categories'] == ['tracker_user', 'friend']
        assert any(schedule and ids == {sid, other} for ids, schedule in state['calls'])
        token = tagged['snapshot']
        assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['friend','rival'],'favourite':True,'character_id':character}).status_code == 200
        result = client.get('/players', query_string={'limit':30, 'snapshot':token})
        assert result.status_code == 200 and result.get_json()['players'][0]['categories'] == ['tracker_user','friend','rival']
        before = len(state['calls'])
        with patch.object(players, '_owner', return_value='e0c43af2-e13e-4f8f-983b-4292eb03dbea'):
            assert client.get('/players', query_string={'limit':30, 'snapshot':token}).status_code == 409
        assert len(state['calls']) == before  # Never consult another character's saved list.
        assert client.post('/players/preferences', json={'source':'steam','identity':sid,'categories':['tracker_user'],'favourite':True,'character_id':character}).status_code == 400
        assert client.delete('/players/categories/tracker_user', headers={'X-Tracker-Character':character}).status_code == 403
        state.update(matches={other:True}, revision=2, pending=False, complete=True)
        assert client.get('/players', query_string={'limit':30, 'snapshot':token}).status_code == 409
        tagged = client.get('/players?limit=30&category=tracker_user').get_json()
        assert tagged['filtered_count'] == 1 and tagged['players'][0]['steam']['id'] == other
        assert tagged['tracker_user_pending'] is False
        assert tagged['tracker_user_complete'] is True and tagged['tracker_user_available'] is True
        assert player_tags.read_preferences(character)['steam:' + sid]['categories'] == ['friend','rival']
        state.update(matches={}, revision=3, complete=False, available=False)
        response = client.get('/players/categories').get_json()
        assert response['tracker_user_complete'] is False and response['tracker_user_available'] is False
        assert response['counts'].get('tracker_user', 0) == 0

    # Unattributed records and a missing character must never start a lookup,
    # even if another character's membership was previously cached.
    state['calls'].clear()
    with patch.object(players, '_owner', return_value=None), \
         patch.object(player_tracker_members, 'snapshot', side_effect=snapshot):
        unknown = client.get('/players?limit=30&scope=unassigned').get_json()
        assert not state['calls']
        assert unknown['tracker_user_available'] is False and unknown['tracker_user_complete'] is False
        assert all('tracker_user' not in player['categories'] for player in unknown['players'])
        unknown_counts = client.get('/players/categories?scope=unassigned').get_json()
        assert not state['calls'] and unknown_counts['tracker_user_available'] is False

    # A lookup can finish between the snapshot and its status. The response
    # must not report a completed empty result while a positive is available.
    race = {'revision':10, 'calls':0}
    def race_snapshot(ids, *, scope, enabled=True, schedule=True):
        race['calls'] += 1
        if race['calls'] == 1:
            race['revision'] = 11
            return {}
        return {sid:True}
    with patch.object(player_tracker_members, 'snapshot', side_effect=race_snapshot), \
         patch.object(player_tracker_members, 'pending', return_value=False), \
         patch.object(player_tracker_members, 'complete', return_value=True), \
         patch.object(player_tracker_members, 'available', return_value=True), \
         patch.object(player_tracker_members, 'revision', side_effect=lambda: race['revision']):
        found, pending, revision, complete, available = players._tracker_members([sid], schedule=True, scope=character)
        assert found == {sid:True} and not pending and complete and available and revision == 11

print('Steam friend detection, persistence, filtering and preferences: OK')
