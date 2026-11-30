"""Durable local outbox for consensual online combat events."""
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from application.secur import encrypt_value
from application import character_consent
from application.leaderboard_namespaces import LeaderboardNamespace, register_namespace


def _namespace(namespace):
    if namespace is None:
        return LeaderboardNamespace.production()
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _enabled(db, settings_path, namespace):
    try:
        if not namespace.network_allowed:
            return False
        if namespace.origin is None:
            with closing(sqlite3.connect(settings_path, timeout=2)) as settings:
                row = settings.execute('SELECT enabled,delete_pending,event_permission FROM ' +
                                       namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        else:
            row = db.execute('SELECT enabled,delete_pending,event_permission,uuid,token,server_url,server_consent_url FROM ' +
                             namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        if not (row and row[0] and not row[1] and row[2]):
            return False
        if namespace.origin is None:
            return True
        ident, token, server, consent_origin = row[3:]
        if consent_origin != namespace.origin:
            return False
        if not any((ident, token, server)):
            return consent_origin == namespace.origin
        return bool(ident and token and server == namespace.origin)
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return False


def _schema(db, namespace=None):
    namespace = _namespace(namespace)
    outbox = namespace.quoted('leaderboard_event_outbox')
    state = namespace.quoted('leaderboard_event_state')
    events = namespace.quoted('leaderboard_character_events')
    match_table = namespace.quoted('leaderboard_character_matches')
    db.execute('CREATE TABLE IF NOT EXISTS ' + outbox + ' (event_id TEXT PRIMARY KEY, match_id TEXT NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL, occurred_at TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + state + ' (mode TEXT PRIMARY KEY, active_match TEXT, last_no_result TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + events + ' (event_id TEXT PRIMARY KEY, character_id TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + match_table + ' (match_id TEXT PRIMARY KEY, character_id TEXT NOT NULL, consented INTEGER NOT NULL DEFAULT 1)')
    matches = {row[1] for row in db.execute('PRAGMA table_info(' + match_table + ')')}
    if 'consented' not in matches:
        db.execute('ALTER TABLE ' + match_table + ' ADD COLUMN consented INTEGER NOT NULL DEFAULT 1')


def _has_character_protocol(db, namespace):
    if namespace.origin is not None:
        if not namespace.network_allowed:
            return False
        from application.leaderboard_protocol_guard import validate
        return validate(db, namespace)
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (namespace.table('leaderboard_character_protocol'),)).fetchone()
    protocol = db.execute('SELECT phase FROM ' + namespace.quoted('leaderboard_character_protocol') +
                          ' WHERE id=1').fetchone() if exists else None
    if not protocol:
        selected = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_selection'").fetchone()
        if namespace.origin is None and selected and db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1 AND selected_id IS NOT NULL').fetchone():
            raise ValueError('character_protocol_not_ready')
        return False
    if protocol[0] not in ('pending', 'adopted'):
        raise ValueError('character_protocol_conflict')
    return True


def _bind_new_match(db, match, namespace, *, consented=True):
    """Freeze the selected character at the beginning of a v2 encounter.

    With no explicitly prepared character protocol the legacy queue remains
    byte-for-byte compatible: its rows carry a NULL character ID.
    """
    if not _has_character_protocol(db, namespace):
        return
    row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
    if not row or not row[0] or not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (row[0],)).fetchone():
        raise ValueError('character_selection_required')
    db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_matches') +
               '(match_id,character_id,consented) VALUES (?,?,?)', (match, row[0], int(consented)))


def _character_allowed(db, character_id, namespace):
    return character_consent.allowed(db, character_id, namespace=namespace)


def _match_consented(db, match, namespace):
    row = db.execute('SELECT character_id,consented FROM ' + namespace.quoted('leaderboard_character_matches') +
                     ' WHERE match_id=?', (match,)).fetchone()
    # A missing binding cannot prove an individual decision. Old events are
    # preserved, but no new result or correction is appended without one.
    return bool(row and row[1] and _character_allowed(db, row[0], namespace))


def _selected_consented(db, namespace):
    """An installation-wide opt-in alone never authorizes a character."""
    if not _has_character_protocol(db, namespace):
        return False
    row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
    if not row or not row[0] or not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (row[0],)).fetchone():
        raise ValueError('character_selection_required')
    return _character_allowed(db, row[0], namespace)


def _append(db, match, mode, kind, namespace=None):
    namespace = _namespace(namespace)
    event_id = str(uuid.uuid4())
    occurred_at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    bound = db.execute('SELECT character_id FROM ' + namespace.quoted('leaderboard_character_matches') +
                       ' WHERE match_id=?', (match,)).fetchone()
    db.execute('INSERT INTO ' + namespace.quoted('leaderboard_event_outbox') +
               '(event_id,match_id,mode,kind,occurred_at) VALUES(?,?,?,?,?)',
               (event_id, match, encrypt_value(mode), encrypt_value(kind), encrypt_value(occurred_at)))
    if bound:
        db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_events') +
                   '(event_id,character_id) VALUES (?,?)', (event_id, bound[0]))


def _record_delta(db, mode, args, settings_path, namespace):
    if not any(args):
        return
    if namespace.origin is not None and not _has_character_protocol(db, namespace):
        return
    if args[3] and namespace.origin is not None:
        register_namespace(db, namespace)
    _schema(db, namespace)
    enabled = _enabled(db, settings_path, namespace) and _selected_consented(db, namespace)
    state = namespace.quoted('leaderboard_event_state')
    db.execute('INSERT OR IGNORE INTO ' + state + '(mode) VALUES(?)', (mode,))
    active = db.execute('SELECT active_match FROM ' + state + ' WHERE mode=?', (mode,)).fetchone()[0]
    if args[3]:
        match = str(uuid.uuid4()) if enabled or _has_character_protocol(db, namespace) else None
        db.execute('UPDATE ' + state + ' SET active_match=?,last_no_result=NULL WHERE mode=?', (match, mode))
        if match:
            _bind_new_match(db, match, namespace, consented=enabled)
            if enabled:
                _append(db, match, mode, 'start', namespace)
        return
    kinds = ((0, 'victory'), (1, 'defeat'), (2, 'draw'), (4, 'no_result'), (5, 'opponent_left'), (7, 'connection_error'), (8, 'game_closed'))
    kind = next((name for index, name in kinds if args[index]), None)
    if kind:
        if _enabled(db, settings_path, namespace) and active and _match_consented(db, active, namespace):
            _append(db, active, mode, kind, namespace)
        keep_local = bool(active and _has_character_protocol(db, namespace))
        db.execute('UPDATE ' + state + ' SET active_match=NULL,last_no_result=? WHERE mode=?', (active if (enabled or keep_local) and kind == 'no_result' else None, mode))


def _record_correction(db, mode, settings_path, namespace):
    if namespace.origin is not None and not _has_character_protocol(db, namespace):
        return
    _schema(db, namespace)
    state = namespace.quoted('leaderboard_event_state')
    row = db.execute('SELECT last_no_result FROM ' + state + ' WHERE mode=?', (mode,)).fetchone()
    if row and row[0]:
        enabled = _enabled(db, settings_path, namespace)
        if enabled and _match_consented(db, row[0], namespace):
            _append(db, row[0], mode, 'correct_connection_error', namespace)
        if enabled or _has_character_protocol(db, namespace):
            db.execute('UPDATE ' + state + ' SET last_no_result=NULL WHERE mode=?', (mode,))


def _safely_record(db, action, *args):
    db.execute('SAVEPOINT leaderboard_outbox_write')
    try:
        action(db, *args)
        db.execute('RELEASE SAVEPOINT leaderboard_outbox_write')
    except Exception:
        db.execute('ROLLBACK TO SAVEPOINT leaderboard_outbox_write')
        db.execute('RELEASE SAVEPOINT leaderboard_outbox_write')
        raise


def record_delta(db, mode, args, settings_path, *, namespace=None):
    """Append atomically within the caller's statistics transaction."""
    _safely_record(db, _record_delta, mode, args, settings_path, _namespace(namespace))


def _record_independent_victory(db, mode, settings_path, namespace, active_match_pending=False):
    if namespace.origin is not None and not _has_character_protocol(db, namespace):
        return
    if namespace.origin is not None:
        register_namespace(db, namespace)
    _schema(db, namespace)
    if _enabled(db, settings_path, namespace) and _selected_consented(db, namespace):
        match = str(uuid.uuid4())
        _bind_new_match(db, match, namespace)
        if active_match_pending:
            # A separate start would make older servers abandon the still-open
            # primary defense. The server applies this as one atomic result.
            _append(db, match, mode, 'defense_extra_victory', namespace)
        else:
            _append(db, match, mode, 'start', namespace)
            _append(db, match, mode, 'victory', namespace)


def record_independent_victory(db, mode, settings_path, *, active_match_pending=False, namespace=None):
    """Queue a complete inferred encounter without replacing an active one."""
    _safely_record(db, _record_independent_victory, mode, settings_path, _namespace(namespace), active_match_pending)


def record_correction(db, mode, settings_path, *, namespace=None):
    _safely_record(db, _record_correction, mode, settings_path, _namespace(namespace))
