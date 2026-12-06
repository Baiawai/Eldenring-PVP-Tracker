"""Exercise the complete first-choice transaction using only synthetic data."""
import os
import sqlite3
import threading
import types
from pathlib import Path

from flask import Flask

app = Flask(__name__)  # application.init registers routes on __main__.app

root_text = os.environ.get('TRACKER_LEGACY_FLOW_TEST_ROOT')
if not root_text or Path(root_text).resolve() != Path(os.environ.get('APPDATA', '')).resolve():
    raise RuntimeError('This test requires an isolated APPDATA')
root = Path(root_text)
from application import runtime_paths
runtime_paths.image_dir = lambda: root / 'images'
from application import init, character_profiles, character_stats, elden_save_snapshot
from application.character_service import CharacterService, register_routes
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.elden_save_snapshot import SnapshotError
from application.secur import encrypt_value

init.create_tables()
database = Path(init.database_user)
fields = ('name', 'victory', 'defeat', 'egality', 'language', 'base64', 'ratio', 'macId',
          'combats', 'noResult', 'fight_exit', 'abandon', 'maxVictory', 'maxDefeat',
          'ratioTime', 'score', 'connexionError', 'gameExit', 'userLevel')
values = ('Ancien fictif', '3', '2', '0', 'fr', '', '0', '', '5', '0', '0', '0',
          '1', '1', '0', '0', '0', '0', '42')
with sqlite3.connect(database) as db:
    db.execute('INSERT INTO tabel_user(id,' + ','.join(fields) + ') VALUES(1,' +
               ','.join('?' for _ in fields) + ')', tuple(encrypt_value(value) for value in values))
    original = db.execute('SELECT * FROM tabel_user').fetchone()

account = '76561197960265729'
source = root / 'fixture-saves'
target = root / 'fixture-tracker'
save = source / account / 'ER0000.sl2'
save.parent.mkdir(parents=True)
save.write_bytes(b'synthetic save')
backup = save.parent / 'ER0000.sl2.bak'
backup.write_bytes(b'old backup')
summary = SaveSummary(int(account), (CharacterSummary(0, 'Nouveau fictif', 42, 'samurai', 300),))


class SnapshotFixture:
    SnapshotError = SnapshotError

    def accounts(self):
        return elden_save_snapshot.accounts(source_root=source)

    def snapshot(self, account_id=None):
        return elden_save_snapshot.snapshot(account_id, source_root=source, tracker_root=target)

    def _has_link_component(self, path):
        return elden_save_snapshot._has_link_component(path)


tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None)
service = CharacterService(database, tracking, ranking, snapshot_module=SnapshotFixture(), parse=lambda _: summary)
register_routes(app, service)
client = app.test_client()
status = client.post('/characters/refresh', json={}).get_json()
assert status['state'] == 'ready' and status['legacy_association_required']
request = {'account_id': account, 'slot_index': 0, 'existing_id': None, 'confirm_ambiguous': False,
           'associate_legacy': True, 'snapshot_token': status['snapshot_token']}
response = client.post('/characters/select', json=request)
assert response.status_code == 409 and response.get_json() == {
    'error': 'legacy_name_mismatch', 'legacy_name': 'Ancien fictif'}
assert character_profiles.selected(database) is None
# A changing unrelated backup does not invalidate the unchanged main save.
backup.write_bytes(b'new backup')
request.update(confirm_legacy_rename=True, legacy_name_confirmation='Mauvais nom')
response = client.post('/characters/select', json=request)
assert response.status_code == 409 and response.get_json()['error'] == 'legacy_name_mismatch'
assert character_profiles.selected(database) is None
request['legacy_name_confirmation'] = 'Ancien fictif'
response = client.post('/characters/select', json=request)
assert response.status_code == 200 and response.get_json()['success'] is True
selected = character_profiles.selected(database)
assert selected and selected['name'] == 'Nouveau fictif' and selected['legacy_state'] == 'associated'
with sqlite3.connect(database) as db:
    assert db.execute('SELECT * FROM tabel_user').fetchone() == original
    totals = character_stats.snapshot(db, selected['id'])['Arena']
    assert (totals['victory'], totals['defeat'], totals['combats']) == (3, 2, 5)
assert service.status()['requires_selection'] is False
