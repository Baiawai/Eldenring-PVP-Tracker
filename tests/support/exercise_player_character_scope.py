"""Exercise player isolation using only synthetic, temporary tracker databases."""
import base64
import sqlite3
import uuid
from contextlib import closing
from unittest.mock import patch

from flask import Flask

app = Flask(__name__)
from application import (init, players, player_sightings, detection_history, steam_observation_sync,
                         online_leaderboard, history_archive_schema, steam_encounter_counts, steam_history,
                         player_tags, character_data_scope, secur)

first, second = str(uuid.uuid4()), str(uuid.uuid4())
image = base64.b64encode(b'synthetic image').decode('ascii')
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE IF NOT EXISTS tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
    db.executemany('INSERT INTO tracker_characters VALUES(?)', [(first,), (second,)])

def select(ident):
    with closing(sqlite3.connect(init.database_user)) as db, db:
        if ident is None:
            db.execute('DELETE FROM tracker_character_selection')
        else:
            db.execute("INSERT OR REPLACE INTO tracker_character_selection VALUES(1,?,'none',NULL)", (ident,))

def capture(name):
    init.add_capture(name, 1, 0, 0, 12, '2026-01-01 12:00:00', 'Arena', image)

def sighting():
    return player_sightings.record_sighting({'name':'SameHunter', 'role':'hunter', 'event':'joined',
                                              'mode':'Defense', 'relation':'ally'},
                                             observed_at='2026-01-01 12:00:00')

select(None)
capture('Legacy')
select(first)
capture('FirstOpponent')
from application.character_data_scope import current_character_on_connection
from pathlib import Path
with closing(sqlite3.connect(init.database_capture, uri=True)) as db:
    db.execute('ATTACH DATABASE ? AS sighting_owner', (Path(init.database_user).resolve().as_uri() + '?mode=ro',))
    db.execute('BEGIN IMMEDIATE')
    assert current_character_on_connection(db, 'sighting_owner') == first
assert sighting()
select(second)
capture('SecondOpponent')
# Identical OCR evidence in another character must not be coalesced with first.
with closing(sqlite3.connect(init.database_capture)) as db:
    stored_owners = db.execute('SELECT character_id FROM player_sightings').fetchall()
assert stored_owners == [(first,)], stored_owners
assert sighting()
assert len(player_sightings.read_sightings(character_id=first)) == 1
assert len(player_sightings.read_sightings(character_id=second)) == 1
with patch.object(steam_observation_sync, 'notify'):
    detection_history.record_detection('Rencontre', 'Defense', 'steam_encounter',
                                       {'id':'76561198000000002', 'name':'SecondSteam'})
select(first)
with patch.object(steam_observation_sync, 'notify'):
    detection_history.record_detection('Rencontre', 'Defense', 'steam_encounter',
                                       {'id':'76561198000000001', 'name':'FirstSteam'})

# The same archived encounter may also remain active, or occur in several
# archives. It counts once and never appears under the other character.
with closing(sqlite3.connect(init.database_capture)) as db:
    history_archive_schema.ensure(db)
    with db:
        for archive_id in (1, 2):
            db.execute('INSERT INTO history_archives(id,created_at,event_count,payload_bytes) VALUES(?,?,?,?)',
                       (archive_id, '2026-01-01', 1, 0))
            db.execute('''INSERT INTO history_archive_events
                       (archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id)
                       SELECT ?,id,recorded_at,mode,message,kind,metadata,character_id
                       FROM detection_history WHERE character_id=? AND kind='steam_encounter' ''', (archive_id, first))
assert steam_encounter_counts._read_counts(init.database_capture, character_id=first) == {'76561198000000001':1}
assert steam_encounter_counts._read_counts(init.database_capture, character_id=second) == {'76561198000000002':1}
assert steam_encounter_counts._read_counts(init.database_capture, character_id=None) == {}

client = app.test_client()
def names(url='/players'):
    response = client.get(url)
    assert response.status_code == 200, response.data
    return {p['name'] for p in response.get_json()['players']}

observed = names()
assert observed == {'FirstOpponent', 'SameHunter', 'FirstSteam'}, observed
assert names('/players?scope=unassigned') == {'Legacy'}
assert client.get('/players/capture/1').status_code == 404
assert client.get('/players/capture/2').status_code == 200
assert client.get('/players/capture/1?scope=unassigned').status_code == 200
assert client.get('/players/capture/2?scope=unassigned').status_code == 404
# A statistics viewer pins its character, independent of other pages' scope.
query = {'scope': 'current', 'character_id': first}
assert client.get('/players/capture/2', query_string=query).status_code == 200
assert client.get('/players/capture/2', query_string={'scope':'current', 'character_id':second}).status_code == 409
assert client.get('/players/capture/1', query_string={'scope':'unassigned', 'character_id':first}).status_code == 409
original_decrypt = players.decrypt_rows
def decrypt_after_selection_changes(rows):
    result = original_decrypt(rows)
    select(second)
    return result
with patch.object(players, 'decrypt_rows', side_effect=decrypt_after_selection_changes):
    assert client.get('/players/capture/2', query_string=query).status_code == 409
select(first)
# Seed preferences inherited from an older installation on a separate
# character; new installations no longer receive these two categories.
with closing(player_tags._connect()) as db, db:
    db.executemany('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,0,?)', [
        (secur.encrypt_value('game:legacy-friend'), 'friend', 'legacy-test-character'),
        (secur.encrypt_value('game:legacy-rival'), 'rival', 'legacy-test-character'),
    ])
pref = {'source':'game', 'identity':'SameHunter', 'categories':['friend'], 'favourite':True, 'character_id':first}
assert client.post('/players/preferences', json=pref).status_code == 200
assert client.post('/players/preferences?scope=unassigned', json=pref).status_code == 403
first_page = client.get('/players?limit=30').get_json()
assert client.get('/players?limit=30&filter=favourite').get_json()['filtered_count'] == 1
select(second)
assert names() == {'SecondOpponent', 'SameHunter', 'SecondSteam'}
assert client.get('/players?limit=30&filter=favourite').get_json()['filtered_count'] == 0
assert client.get('/players', query_string={'limit':30, 'snapshot':first_page['snapshot']}).status_code == 409
pref['categories'], pref['favourite'], pref['character_id'] = ['rival'], False, second
assert client.post('/players/preferences', json=pref).status_code == 200
assert client.get('/players/categories').get_json()['counts'] == {'rival':1}
select(first)
assert client.get('/players/categories').get_json()['counts'] == {'friend':1}
assert client.get('/players?scope=other').status_code == 400
# A delayed edit from the previous profile cannot affect the current one.
assert client.post('/players/preferences', json=pref).status_code == 409
assert client.post('/players/categories', json={'name':'Stale'}, headers={'X-Tracker-Character':second}).status_code == 409
custom = client.post('/players/categories', json={'name':'Shared category', 'color':'#112233'},
                     headers={'X-Tracker-Character':first}).get_json()['category']['id']
pref.update(categories=[custom], favourite=True, character_id=first)
assert client.post('/players/preferences', json=pref).status_code == 200
select(second)
pref.update(categories=[custom], favourite=False, character_id=second)
assert client.post('/players/preferences', json=pref).status_code == 200
select(first)
assert client.delete('/players/categories/' + custom, headers={'X-Tracker-Character':second}).status_code == 409
blocked = client.delete('/players/categories/' + custom, headers={'X-Tracker-Character':first})
assert blocked.status_code == 409 and blocked.get_json()['error'] == 'category_used_by_other_character'
select(second)
assert client.get('/players/categories').get_json()['counts'] == {custom:1}
pref.update(categories=[], favourite=False)
assert client.post('/players/preferences', json=pref).status_code == 200
select(first)
assert client.delete('/players/categories/' + custom, headers={'X-Tracker-Character':first}).status_code == 200

# A peer still connected across a selection is recorded again for the new
# profile, rather than having its previous encounter silently reused.
peer = {'id':'76561198000000003', 'name':'ConnectedPeer'}
with patch.object(steam_observation_sync, 'notify'):
    steam_history.character_changed()
    assert steam_history.observe('active', [peer], 'Arena') == 1
    select(second)
    steam_history.character_changed()
    assert steam_history.observe('active', [peer], 'Arena') == 1
assert any(event['steam']['id'] == peer['id'] for event in detection_history.read_steam_history(character_id=first))
assert any(event['steam']['id'] == peer['id'] for event in detection_history.read_steam_history(character_id=second))

# Contention with a character change never causes guessing the owner.
online_leaderboard._CHARACTER_SELECTION_LOCK.acquire()
try:
    assert player_sightings.record_sighting({'name':'UnknownOwner', 'role':'hunter', 'event':'joined',
                                             'mode':'Defense', 'relation':'ally'},
                                            observed_at='2026-01-01 12:00:00')
finally:
    online_leaderboard._CHARACTER_SELECTION_LOCK.release()
assert [item['name'] for item in player_sightings.read_sightings(character_id=None)] == ['UnknownOwner']

# Freeze the exact old rows before recording anything new. If association is
# not resolved yet, later ownerless entries must remain unassigned forever.
legacy_sightings = str(Path(init.database_capture).with_name('old-sightings.db'))
legacy_settings = str(Path(init.database_setting).with_name('old-settings.db'))
with closing(sqlite3.connect(legacy_sightings)) as db, db:
    db.execute('''CREATE TABLE player_sightings(id INTEGER PRIMARY KEY,name BLOB,name_key TEXT,
        role TEXT,relation TEXT,mode TEXT,event TEXT,observed_at TEXT)''')
    db.execute('INSERT INTO player_sightings VALUES(1,?,?,?,?,?,?,?)',
               (secur.encrypt_value('OldHunter'), 'old', 'hunter', 'ally', 'Defense', 'joined', '2026-01-01 00:00:00'))
with closing(sqlite3.connect(legacy_settings)) as db, db:
    db.execute('CREATE TABLE player_preferences(id INTEGER PRIMARY KEY, identity BLOB, category TEXT, favourite INTEGER NOT NULL DEFAULT 0)')
    db.execute('INSERT INTO player_preferences VALUES(1,?,?,?)', (secur.encrypt_value('game:oldhunter'), 'friend', 1))
    db.execute('INSERT INTO player_preferences VALUES(2,?,?,?)', (secur.encrypt_value('game:conflict'), 'friend', 1))
with patch.object(player_sightings, 'database_capture', legacy_sightings), \
     patch.object(player_tags, 'database_setting', legacy_settings), \
     patch.object(character_data_scope, 'legacy_character', return_value=None):
    with closing(player_sightings._connect()), closing(player_tags._connect()):
        pass
    with closing(sqlite3.connect(legacy_sightings)) as db, db:
        db.execute('INSERT INTO player_sightings(name,name_key,role,relation,mode,event,observed_at) VALUES(?,?,?,?,?,?,?)',
                   (secur.encrypt_value('NewUnknown'), 'new', 'hunter', 'ally', 'Defense', 'joined', '2026-01-01 00:01:00'))
    with closing(sqlite3.connect(legacy_settings)) as db, db:
        db.execute('INSERT INTO player_preferences(identity,category,favourite) VALUES(?,?,?)',
                   (secur.encrypt_value('game:newunknown'), 'rival', 1))
        # A newer choice for the same identity must not be overwritten by
        # a delayed migration of the historical choice.
        db.execute('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,?,?)',
                   (secur.encrypt_value('game:oldhunter'), 'rival', 0, second))
        db.execute('INSERT INTO player_preferences(identity,category,favourite,character_id) VALUES(?,?,?,?)',
                   (secur.encrypt_value('game:conflict'), 'rival', 0, first))
    with patch.object(character_data_scope, 'legacy_character', return_value=first):
        assert [row['name'] for row in player_sightings.read_sightings(character_id=first)] == ['OldHunter']
        assert [row['name'] for row in player_sightings.read_sightings(character_id=None)] == ['NewUnknown']
        assert 'game:oldhunter' in player_tags.read_preferences(first)
        assert 'game:newunknown' in player_tags.read_preferences(None)
        assert player_tags.read_preferences(None)['game:conflict']['favourite'] is True
        assert player_tags.read_preferences(first)['game:conflict']['category'] == 'rival'
        assert player_tags.read_preferences(second)['game:oldhunter']['category'] == 'rival'
print('Player scopes, observations, preferences, captures and snapshot boundaries: OK')
