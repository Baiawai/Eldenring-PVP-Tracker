"""Exercise Arena scoring against private temporary databases only."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import uuid
from unittest.mock import patch

from flask import Flask

app = Flask(__name__)
from application import runtime_paths  # noqa: E402
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA']) / 'test-runtime-images'
from application import init, character_consent, character_stats, leaderboard_events  # noqa: E402
from application.leaderboard_namespaces import LeaderboardNamespace  # noqa: E402

public = LeaderboardNamespace.production()
local = LeaderboardNamespace.development('http://127.0.0.1:8000')
character = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_setting)) as db, db:
    db.execute('CREATE TABLE online_leaderboard '
               '(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
    db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('INSERT INTO tabel_user VALUES(' + ','.join('?' for _ in range(20)) + ')',
               [1, b'fixture'] + [b'0'] * 18)
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (character,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT)')
    db.execute('INSERT INTO tracker_character_selection VALUES(1,?)', (character,))
    db.execute('CREATE TABLE ' + local.quoted('online_leaderboard') +
               '(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER, '
               'uuid TEXT, token BLOB, server_url TEXT, server_consent_url TEXT)')
    db.execute('INSERT INTO ' + local.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
               ('fake-installation', b'fake-token', local.origin, local.origin))
    for ns in (public, local):
        db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_protocol') +
                   '(id INTEGER PRIMARY KEY, phase TEXT NOT NULL, server TEXT, installation TEXT)')
        db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') + "(id,phase) VALUES(1,'pending')")
        character_consent.set_decision(db, character, True, namespace=ns)
        leaderboard_events._schema(db, namespace=ns)


def decode_rows(rows):
    return [[value.decode('utf-8') if isinstance(value, bytes) else value for value in row] for row in rows]


def rows(ns):
    with closing(sqlite3.connect(init.database_user)) as db:
        return [(match, kind.decode('utf-8')) for match, kind in db.execute(
            'SELECT match_id,kind FROM ' + ns.quoted('leaderboard_event_outbox') + ' ORDER BY rowid')]


def totals():
    with closing(sqlite3.connect(init.database_user)) as db:
        values = db.execute('SELECT victory,defeat,combats FROM tabel_user WHERE id=1').fetchone()
    return tuple(int(value) for value in values)


with patch.object(init, 'encrypt_value', side_effect=lambda value: str(value).encode('utf-8')), \
        patch.object(init, 'decrypt_rows', side_effect=decode_rows), \
        patch.object(character_stats, '_encrypt', side_effect=lambda value: value.encode('utf-8')), \
        patch.object(character_stats, '_decrypt', side_effect=lambda value: value), \
        patch.object(leaderboard_events, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')):
    # A previously persisted score is reprojected immediately, before any
    # new combat, without rewriting old encrypted data.
    with closing(sqlite3.connect(init.database_user)) as db, db:
        db.execute('UPDATE tabel_user SET victory=?,defeat=?,egality=?,noResult=?,abandon=?,score=? WHERE id=1',
                   (b'20', b'12', b'2', b'6', b'1', b'0.93'))
    assert float(init.load_user()[0][16]) == 1.27
    with closing(sqlite3.connect(init.database_user)) as db, db:
        assert db.execute('SELECT score FROM tabel_user WHERE id=1').fetchone()[0] == b'0.93'
        db.execute('UPDATE tabel_user SET victory=?,defeat=?,egality=?,noResult=?,abandon=?,score=? WHERE id=1',
                   (b'0', b'0', b'0', b'0', b'0', b'0'))
    init.apply_score(0,0,0,1,0,0,0,0,0, namespace=local)
    init.apply_score(1,0,0,0,0,0,0,0,0, namespace=local)
    local_rows = rows(local)
    assert [kind for _, kind in local_rows] == ['start', 'victory']
    assert len({match for match, _ in local_rows}) == 1
    assert rows(public) == []
    assert totals() == (1, 0, 1)

    # The pre-existing signature continues to use the historical namespace.
    init.apply_score(0,0,0,1,0,0,0,0,0)
    init.apply_score(0,1,0,0,0,0,0,0,0)
    assert [kind for _, kind in rows(public)] == ['start', 'defeat']
    assert rows(local) == local_rows
    assert totals() == (1, 1, 2)

    with closing(sqlite3.connect(init.database_user)) as db:
        before = character_stats.snapshot(db, character)
    before_public = rows(public)
    with patch.object(leaderboard_events, '_append', side_effect=sqlite3.OperationalError('fixture failure')):
        try:
            init.apply_score(0,0,0,1,0,0,0,0,0, namespace=local)
        except sqlite3.OperationalError:
            pass
        else:
            raise AssertionError('the outbox failure must propagate')
    assert totals() == (1, 1, 2)
    with closing(sqlite3.connect(init.database_user)) as db:
        assert character_stats.snapshot(db, character) == before
    assert rows(local) == local_rows and rows(public) == before_public

    from application.leaderboard_namespaces import activate
    activate(local)
    init.apply_score(0,0,0,1,0,0,0,0,0)
    init.apply_score(1,0,0,0,0,0,0,0,0)
    assert [kind for _, kind in rows(local)[-2:]] == ['start', 'victory']
    assert rows(public) == before_public
    assert totals() == (2, 1, 3)
    with patch.object(leaderboard_events, '_append', side_effect=sqlite3.OperationalError('fixture failure')):
        try:
            init.apply_score(0,0,0,1,0,0,0,0,0)
        except sqlite3.OperationalError:
            pass
        else:
            raise AssertionError('implicit namespace queue failure must roll back')
    assert totals() == (2, 1, 3)
