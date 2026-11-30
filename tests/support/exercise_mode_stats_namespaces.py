"""Run actual mode score code with fake databases and deterministic encryption."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import types
import uuid
from unittest.mock import patch


folder = Path(os.environ['APPDATA'])
init = types.ModuleType('application.init')
init.database_user = str(folder / 'fake-user.sqlite')
init.database_setting = str(folder / 'fake-settings.sqlite')
init.database_capture = str(folder / 'fake-captures.sqlite')
sys.modules['application.init'] = init

from application import character_consent, character_stats, leaderboard_events, mode_stats  # noqa: E402
from application.leaderboard_namespaces import LeaderboardNamespace  # noqa: E402

public = LeaderboardNamespace.production()
local = LeaderboardNamespace.development('http://127.0.0.1:8000')
character = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_setting)) as db, db:
    db.execute('CREATE TABLE online_leaderboard '
               '(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
    db.execute('INSERT INTO online_leaderboard VALUES(1,1,0,1)')
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE ' + local.quoted('online_leaderboard') +
               '(id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER, '
               'uuid TEXT, token BLOB, server_url TEXT, server_consent_url TEXT)')
    db.execute('INSERT INTO ' + local.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
               ('fake-installation', b'fake-token', local.origin, local.origin))
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (character,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (character, character))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (character,))
    for ns in (public, local):
        db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_protocol') +
                   '(id INTEGER PRIMARY KEY, phase TEXT NOT NULL, server TEXT, installation TEXT, legacy_character_id TEXT)')
        db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') + "(id,phase,legacy_character_id) VALUES(1,'pending',?)", (character,))
        character_consent.set_decision(db, character, True, namespace=ns)
        leaderboard_events._schema(db, namespace=ns)
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, mode TEXT, message BLOB)')
    db.execute('INSERT INTO detection_history VALUES(1,?,?)', ('Invasion', b'old notification'))


def rows(ns):
    with closing(sqlite3.connect(init.database_user)) as db:
        return [(match, kind.decode('utf-8')) for match, kind in db.execute(
            'SELECT match_id,kind FROM ' + ns.quoted('leaderboard_event_outbox') + ' ORDER BY rowid')]


def score(mode):
    with closing(sqlite3.connect(init.database_user)) as db:
        return db.execute('SELECT victory,combats,noResult,connexionError FROM mode_stats WHERE mode=?',
                          (mode,)).fetchone()


with patch.object(character_stats, '_encrypt', side_effect=lambda value: value.encode('utf-8')), \
        patch.object(character_stats, '_decrypt', side_effect=lambda value: value), \
        patch.object(leaderboard_events, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')), \
        patch('application.secur.encrypt_value', side_effect=lambda value: value.encode('utf-8')), \
        patch('application.secur.decrypt_value', side_effect=lambda value: value):
    # Reproject historical stored scores without altering the source record.
    with closing(mode_stats._connect()) as db, db:
        db.execute('INSERT INTO mode_stats (mode,victory,defeat,egality,noResult,abandon,score) VALUES(?,?,?,?,?,?,?)',
                   ('Invasion', 20, 12, 2, 6, 1, .93))
    assert float(mode_stats.mode_user(['0'] * 20, 'Invasion')[16]) == 1.27
    with closing(sqlite3.connect(init.database_user)) as db, db:
        assert db.execute("SELECT score FROM mode_stats WHERE mode='Invasion'").fetchone()[0] == .93
        db.execute("DELETE FROM mode_stats WHERE mode='Invasion'")
    # Local fight: start, no result and correction go only to its own queue.
    mode_stats.add_mode_score('Invasion', 0, 0, 0, 1, 0, 0, 0, 0, 0, namespace=local)
    mode_stats.add_mode_score('Invasion', 0, 0, 0, 0, 1, 0, 0, 0, 0, namespace=local)
    with closing(sqlite3.connect(init.database_user)) as db:
        assert db.execute("SELECT score FROM mode_stats WHERE mode='Invasion'").fetchone()[0] == 0
    assert mode_stats.correct_invasion_no_result(1, 'old notification', 'new notification', namespace=local)
    local_rows = rows(local)
    assert [kind for _, kind in local_rows] == ['start', 'no_result', 'correct_connection_error']
    assert len({match for match, _ in local_rows}) == 1
    assert rows(public) == []
    assert score('Invasion') == (0.0, 1.0, 0.0, 1.0)
    with closing(sqlite3.connect(init.database_capture)) as db:
        assert db.execute('SELECT message FROM detection_history WHERE id=1').fetchone()[0] == b'new notification'

    # The old signature still writes to the original public namespace.
    mode_stats.add_mode_score('Defense', 0, 0, 0, 1, 0, 0, 0, 0, 0)
    mode_stats.add_mode_score('Defense', 1, 0, 0, 0, 0, 0, 0, 0, 0)
    assert [kind for _, kind in rows(public)] == ['start', 'victory']
    assert rows(local) == local_rows
    assert score('Defense') == (1.0, 1.0, 0.0, 0.0)

    # A queue error rolls back real aggregate scores and character totals.
    with closing(sqlite3.connect(init.database_user)) as db:
        before_stats = character_stats.snapshot(db, character)
    before_public = rows(public)
    with patch.object(leaderboard_events, '_append', side_effect=sqlite3.OperationalError('fixture failure')):
        try:
            mode_stats.add_mode_score('Defense', 0, 0, 0, 1, 0, 0, 0, 0, 0, namespace=local)
        except sqlite3.OperationalError:
            pass
        else:
            raise AssertionError('the outbox failure must propagate')
    assert score('Defense') == (1.0, 1.0, 0.0, 0.0)
    with closing(sqlite3.connect(init.database_user)) as db:
        assert character_stats.snapshot(db, character) == before_stats
    assert rows(public) == before_public and rows(local) == local_rows

    # Runtime callers omit the argument; the fixed namespace must control
    # both the start and the subsequent correction.
    from application.leaderboard_namespaces import activate
    activate(local)
    with closing(sqlite3.connect(init.database_capture)) as db, db:
        db.execute('INSERT INTO detection_history VALUES(2,?,?)', ('Invasion', b'old notification'))
    mode_stats.add_mode_score('Invasion', 0, 0, 0, 1, 0, 0, 0, 0, 0)
    mode_stats.add_mode_score('Invasion', 0, 0, 0, 0, 1, 0, 0, 0, 0)
    assert mode_stats.correct_invasion_no_result(2, 'old notification', 'new notification')
    assert [kind for _, kind in rows(local)[-3:]] == ['start', 'no_result', 'correct_connection_error']
    assert rows(public) == before_public
    local_rows = rows(local)

    # A selected player without a local network protocol still tracks locally.
    with closing(sqlite3.connect(init.database_user)) as db, db:
        db.execute('DROP TABLE ' + local.quoted('leaderboard_character_protocol'))
    mode_stats.add_mode_score('Defense', 0, 0, 0, 1, 0, 0, 0, 0, 0, namespace=local)
    assert score('Defense') == (1.0, 2.0, 0.0, 0.0)

    # Runtime call sites omit the argument. Activation must select local state
    # even when the public namespace has its own existing active data.
    mode_stats.add_mode_score('Invasion', 0, 0, 0, 1, 0, 0, 0, 0, 0)
    mode_stats.add_mode_score('Invasion', 1, 0, 0, 0, 0, 0, 0, 0, 0)
    # This fixture deliberately removed its local protocol above, so tracking
    # remains local without writing to either origin's outbox.
    assert rows(public) == before_public and rows(local) == local_rows
    with closing(sqlite3.connect(init.database_user)) as db:
        assert db.execute('SELECT active_character_id FROM ' + local.quoted('tracker_character_match_state') +
                          " WHERE mode='Invasion'").fetchone()[0] is None
    assert rows(public) == before_public and rows(local) == local_rows

    # Invalid namespaces fail before any transaction is written.
    try:
        mode_stats.add_mode_score('Defense', 1, 0, 0, 0, 0, 0, 0, 0, 0, namespace='bad')
    except ValueError:
        pass
    else:
        raise AssertionError('an invalid namespace must be rejected')
    assert score('Defense') == (1.0, 2.0, 0.0, 0.0)
