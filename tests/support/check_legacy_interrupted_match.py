"""Exercise first character selection using isolated synthetic legacy data."""
import os
import sqlite3
import sys
import threading
import types
from pathlib import Path
from flask import Flask

app = Flask(__name__)
root = Path(os.environ['TRACKER_LEGACY_FLOW_TEST_ROOT'])
if root.resolve() != Path(os.environ['APPDATA']).resolve():
    raise RuntimeError('This test requires an isolated APPDATA')
from application import runtime_paths
runtime_paths.image_dir = lambda: root / 'images'
from application import init, character_profiles, character_stats, elden_save_snapshot, leaderboard_events
from application.character_service import CharacterService, register_routes
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.elden_save_snapshot import SnapshotError
from application.secur import encrypt_value

scenario = sys.argv[1]
init.create_tables()
database = Path(init.database_user)
account = '76561197960265729'
match = '8d09101a-1b1e-4dc1-8036-27be86270603'
fields = ('name','victory','defeat','egality','language','base64','ratio','macId','combats',
          'noResult','fight_exit','abandon','maxVictory','maxDefeat','ratioTime','score',
          'connexionError','gameExit','userLevel')
has_scores = scenario != 'no_scores'
values = ('Ancien fictif', '3' if has_scores else '0', '2' if has_scores else '0',
          '0','fr','','0','','6' if has_scores else '0','0','0','1' if has_scores else '0',
          '1' if has_scores else '0','0','0','0','0','0','42')
with sqlite3.connect(database) as db:
    db.execute('INSERT INTO tabel_user(id,' + ','.join(fields) + ') VALUES(1,' +
               ','.join('?' for _ in fields) + ')', tuple(encrypt_value(value) for value in values))
    leaderboard_events._schema(db)
    db.execute('INSERT INTO leaderboard_event_state VALUES(?,?,NULL)', ('Arena',match))
    db.execute('INSERT INTO leaderboard_event_outbox VALUES(?,?,?,?,?)',
               ('synthetic-event',match,encrypt_value('Arena'),encrypt_value('start'),encrypt_value('2000-01-01')))
    if scenario == 'bound':
        db.execute('INSERT INTO leaderboard_character_matches VALUES(?,?,1)',
                   (match,'6ba7b810-9dad-41d1-80b4-00c04fd430c8'))
    elif scenario == 'no_state':
        db.execute('DROP TABLE leaderboard_event_state')
    elif scenario == 'no_active':
        db.execute('UPDATE leaderboard_event_state SET active_match=NULL')
    old_user = db.execute('SELECT * FROM tabel_user').fetchall()
    old_queue = db.execute('SELECT * FROM leaderboard_event_outbox').fetchall()
    old_links = db.execute('SELECT * FROM leaderboard_character_matches').fetchall()

source = root / 'source'
target = root / 'target'
save = source / account / 'ER0000.sl2'
save.parent.mkdir(parents=True)
save.write_bytes(b'isolated synthetic save')
summary = SaveSummary(int(account),(CharacterSummary(0,'Ancien fictif',42,'samurai',300),))

class SnapshotFixture:
    SnapshotError = SnapshotError
    def accounts(self):
        return elden_save_snapshot.accounts(source_root=source)
    def snapshot(self, account_id=None):
        return elden_save_snapshot.snapshot(account_id, source_root=source, tracker_root=target)
    def _has_link_component(self,path):
        return elden_save_snapshot._has_link_component(path)

tracking = types.SimpleNamespace(monitor_lock=threading.Lock(),run_monitor=False,fight=False)
ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(),_START_LOCK=threading.Lock(),
                                _LOCK=threading.RLock(),_RUNNING=False,_RECOVERY_GRANT=None)
service = CharacterService(database,tracking,ranking,snapshot_module=SnapshotFixture(),parse=lambda _:summary)
# This fixture exercises an explicit first choice even if the historical
# profile is an exact match and could otherwise be selected automatically.
service._auto_associate_legacy = lambda current: None
register_routes(app,service)
client = app.test_client()
status = client.post('/characters/refresh',json={}).get_json()
assert status['state'] == 'ready'
request = {'account_id':account,'slot_index':0,'existing_id':None,'confirm_ambiguous':False,
           'associate_legacy':True,'snapshot_token':status['snapshot_token']}
if scenario == 'running':
    tracking.run_monitor = True
if scenario == 'fail_after_park':
    service._prepare_selected_scoped = lambda db, ident: (_ for _ in ()).throw(ValueError('synthetic_failure'))
response = client.post('/characters/select',json=request)
if scenario in ('scores','no_scores','no_state','no_active'):
    assert response.status_code == 200 and response.get_json()['success'] is True, response.get_json()
    selected = character_profiles.selected(database)
    assert selected and selected['name'] == 'Ancien fictif'
    with sqlite3.connect(database) as db:
        if scenario in ('no_state','no_active'):
            assert not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_legacy_interrupted_matches'").fetchone()
        else:
            assert db.execute('SELECT * FROM tracker_legacy_interrupted_matches').fetchall() == [(match,'Arena',None)]
            assert db.execute('SELECT active_match FROM leaderboard_event_state').fetchone() == (None,)
        assert db.execute('SELECT * FROM tabel_user').fetchall() == old_user
        assert db.execute('SELECT * FROM leaderboard_event_outbox').fetchall() == old_queue
        assert db.execute('SELECT * FROM leaderboard_character_matches').fetchall() == old_links
        totals = character_stats.snapshot(db,selected['id'])['Arena']
        assert (totals['victory'],totals['defeat'],totals['combats']) == ((3,2,6) if has_scores else (0,0,0))
else:
    assert response.status_code == 409, response.get_json()
    assert character_profiles.selected(database) is None
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT active_match FROM leaderboard_event_state').fetchone() == (match,)
        assert db.execute('SELECT * FROM tabel_user').fetchall() == old_user
        assert db.execute('SELECT * FROM leaderboard_event_outbox').fetchall() == old_queue
        assert db.execute('SELECT * FROM leaderboard_character_matches').fetchall() == old_links
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_legacy_interrupted_matches'").fetchone()
