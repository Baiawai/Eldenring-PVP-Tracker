"""Durable preparation for per-character leaderboard synchronization.

These primitives perform no network requests and are not connected to the
running tracker. Callers must serialize selection, tracking and synchronization
and use one SQLite write transaction for selection, legacy score association
and :func:`stage`. The original score tables and unacknowledged events are
never removed here.
"""
from __future__ import annotations

import json
import sqlite3
import uuid

from application import character_consent, character_stats, leaderboard_events
from application.leaderboard_namespaces import LeaderboardNamespace


def _encrypt(value):
    from application.secur import encrypt_value
    return encrypt_value(value)


def _decrypt(value):
    from application.secur import decrypt_value
    return decrypt_value(value)


def _write(db):
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')


def _id(value):
    try:
        parsed = uuid.UUID(value)
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError('invalid_character') from exc
    return value


def _namespace(namespace):
    if namespace is None:
        return LeaderboardNamespace.production()
    if type(namespace) is not LeaderboardNamespace:
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _exists(db, namespace, logical_name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                           (namespace.table(logical_name),)).fetchone())


def _check_origin(namespace, server):
    if namespace.origin is not None and server != namespace.origin:
        raise ValueError('character_sync_conflict')


def _schema(db, *, namespace=None):
    namespace = _namespace(namespace)
    leaderboard_events._schema(db, namespace=namespace)
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_protocol') + ' ('
               "id INTEGER PRIMARY KEY CHECK(id=1), legacy_character_id TEXT NOT NULL, "
               "phase TEXT NOT NULL CHECK(phase IN ('pending','adopted')), "
               'import_id TEXT NOT NULL, payload BLOB NOT NULL, server TEXT, installation TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_legacy_events') + ' '
               '(event_id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_baselines') + ' '
               '(character_id TEXT PRIMARY KEY, import_id TEXT NOT NULL, payload BLOB NOT NULL, '
               'complete INTEGER NOT NULL DEFAULT 0 CHECK(complete IN (0,1)))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_baseline_events') + ' '
               '(character_id TEXT NOT NULL, event_id TEXT NOT NULL, PRIMARY KEY(character_id,event_id))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_deferred_state') + ' '
               '(id INTEGER PRIMARY KEY CHECK(id=1), server TEXT NOT NULL, installation TEXT NOT NULL)')


def mark_deferred(db, server, installation, *, namespace=None):
    """Record a server-confirmed initialization that did not adopt legacy."""
    _write(db)
    if not isinstance(server, str) or not server or not isinstance(installation, str) or not installation:
        raise ValueError('character_sync_conflict')
    namespace = _namespace(namespace)
    _check_origin(namespace, server)
    _schema(db, namespace=namespace)
    current = state(db, namespace=namespace)
    if not current or current['phase'] != 'pending' or (current['server'] and current['server'] != server) or (current['installation'] and current['installation'] != installation):
        raise ValueError('character_sync_conflict')
    table = namespace.quoted('leaderboard_character_deferred_state')
    old = db.execute('SELECT server,installation FROM ' + table + ' WHERE id=1').fetchone()
    if old and old != (server, installation):
        raise ValueError('character_sync_conflict')
    db.execute('INSERT OR IGNORE INTO ' + table + '(id,server,installation) VALUES(1,?,?)', (server, installation))


def _encode(value):
    return _encrypt(json.dumps(value, ensure_ascii=False, separators=(',', ':')))


def _decode(value):
    try:
        raw = _decrypt(value)
        result = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except Exception as exc:
        raise ValueError('invalid_character_baseline') from exc


def stage(db, character_id, *, namespace=None):
    """Freeze the explicitly selected legacy profile and old queue once.

    Must run atomically with the character's legacy score association. An
    active legacy match blocks the transition; a no-result correction remains
    associated with the legacy character for a possible later v2 correction.
    """
    _write(db)
    ident = _id(character_id)
    namespace = _namespace(namespace)
    if namespace.origin is not None:
        raise ValueError('local_bootstrap_required')
    _schema(db, namespace=namespace)
    protocol = namespace.quoted('leaderboard_character_protocol')
    existing = db.execute('SELECT legacy_character_id FROM ' + protocol + ' WHERE id=1').fetchone()
    if existing:
        if existing[0] != ident:
            raise ValueError('legacy_already_associated')
        return False
    selected = db.execute('SELECT selected_id,legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
    if not selected or selected[0] != ident or (selected[1] == 'associated' and selected[2] != ident):
        raise ValueError('character_selection_required')
    associated = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
    if not associated or associated[0] != ident:
        raise ValueError('legacy_association_required')
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_stats'").fetchone() or db.execute('SELECT count(*) FROM tracker_character_stats WHERE character_id=?', (ident,)).fetchone()[0] != len(character_stats.MODES):
        raise ValueError('invalid_character_statistics')
    states = db.execute('SELECT active_match,last_no_result FROM ' + namespace.quoted('leaderboard_event_state')).fetchall()
    if any(active for active, _ in states):
        raise ValueError('active_match')
    for _, match in states:
        if match:
            matches = namespace.quoted('leaderboard_character_matches')
            db.execute('INSERT OR IGNORE INTO ' + matches + '(match_id,character_id) VALUES (?,?)', (match, ident))
            stored = db.execute('SELECT character_id FROM ' + matches + ' WHERE match_id=?', (match,)).fetchone()
            if stored[0] != ident:
                raise ValueError('character_event_conflict')
    import_id = str(uuid.uuid4())
    payload = {'import_id': import_id, 'modes': character_stats.snapshot(db, ident)}
    db.execute('INSERT INTO ' + protocol + "(id,legacy_character_id,phase,import_id,payload) VALUES(1,?,'pending',?,?)",
               (ident, import_id, _encode(payload)))
    db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_legacy_events') + '(event_id) '
               'SELECT o.event_id FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o '
               'WHERE NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_events') + ' c WHERE c.event_id=o.event_id)')
    return True


def state(db, *, namespace=None):
    """Read transition state without creating or changing any database."""
    namespace = _namespace(namespace)
    if not _exists(db, namespace, 'leaderboard_character_protocol'):
        return None
    row = db.execute('SELECT legacy_character_id,phase,server,installation FROM ' + namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
    return None if not row else {'legacy_character_id': row[0], 'phase': row[1], 'server': row[2], 'installation': row[3]}


def install_frozen_legacy_baseline(db, server, installation, *, namespace=None):
    """Bind a frozen v1 import to its server without replacing an older import."""
    _write(db)
    if not isinstance(server, str) or not server or not isinstance(installation, str) or not installation:
        raise ValueError('baseline_conflict')
    namespace = _namespace(namespace)
    _check_origin(namespace, server)
    _schema(db, namespace=namespace)
    protocol = namespace.quoted('leaderboard_character_protocol')
    baseline_state = namespace.quoted('leaderboard_baseline_state')
    baseline_events = namespace.quoted('leaderboard_baseline_events')
    row = db.execute('SELECT import_id,payload,server,installation,legacy_character_id FROM ' + protocol + ' WHERE id=1').fetchone()
    if not row or (row[2] and row[2] != server) or (row[3] and row[3] != installation):
        raise ValueError('baseline_conflict')
    if namespace.origin is not None and not character_consent.allowed(db, row[4], namespace=namespace):
        raise ValueError('character_consent_required')
    db.execute('UPDATE ' + protocol + ' SET server=?,installation=? WHERE id=1', (server, installation))
    db.execute('CREATE TABLE IF NOT EXISTS ' + baseline_state + ' (id INTEGER PRIMARY KEY CHECK(id=1), server TEXT NOT NULL, installation TEXT NOT NULL, import_id TEXT NOT NULL, payload BLOB NOT NULL, complete INTEGER NOT NULL DEFAULT 0)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + baseline_events + ' (event_id TEXT PRIMARY KEY)')
    old = db.execute('SELECT server,installation,complete FROM ' + baseline_state + ' WHERE id=1').fetchone()
    if old:
        if (old[0], old[1]) != (server, installation):
            raise ValueError('baseline_conflict')
        return False
    db.execute('INSERT INTO ' + baseline_state + '(id,server,installation,import_id,payload,complete) VALUES(1,?,?,?,?,0)',
               (server, installation, row[0], row[1]))
    withdrawn = _exists(db, namespace, 'leaderboard_character_withdrawn_events')
    excluded = (' AND NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_withdrawn_events') + ' w WHERE w.event_id=o.event_id)'
                if withdrawn else '')
    db.execute('INSERT OR IGNORE INTO ' + baseline_events + '(event_id) '
               'SELECT l.event_id FROM ' + namespace.quoted('leaderboard_character_legacy_events') + ' l '
               'JOIN ' + namespace.quoted('leaderboard_event_outbox') + ' o ON o.event_id=l.event_id '
               'WHERE NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_matches') + ' m '
               'WHERE m.match_id=o.match_id AND m.consented=0)' + excluded)
    return True


def mark_adopted(db, character_id, server, installation, *, namespace=None):
    """Persist a verified idempotent server acknowledgement, never before it."""
    _write(db)
    ident = _id(character_id)
    namespace = _namespace(namespace)
    _check_origin(namespace, server)
    protocol = namespace.quoted('leaderboard_character_protocol')
    row = db.execute('SELECT legacy_character_id,phase,server,installation FROM ' + protocol + ' WHERE id=1').fetchone()
    if not row or row[0] != ident or row[2:] != (server, installation):
        raise ValueError('character_protocol_conflict')
    db.execute('UPDATE ' + protocol + " SET phase='adopted' WHERE id=1")
    # Successful adoption proves that no legacy combat remains open remotely.
    if _exists(db, namespace, 'leaderboard_character_submitted_matches'):
        db.execute('DELETE FROM ' + namespace.quoted('leaderboard_character_submitted_matches') + " WHERE character_id=? AND source='deferred_legacy'", (ident,))
    if _exists(db, namespace, 'leaderboard_character_deferred_state'):
        db.execute('DELETE FROM ' + namespace.quoted('leaderboard_character_deferred_state') + ' WHERE id=1')


def freeze_baseline(db, character_id, *, namespace=None):
    """Freeze a character's totals and its exact queued events."""
    _write(db)
    ident = _id(character_id)
    namespace = _namespace(namespace)
    if namespace.origin is not None and not character_consent.allowed(db, ident, namespace=namespace):
        raise ValueError('character_consent_required')
    _schema(db, namespace=namespace)
    protocol = db.execute('SELECT legacy_character_id,phase,server,installation FROM ' + namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
    deferred = db.execute('SELECT server,installation FROM ' + namespace.quoted('leaderboard_character_deferred_state') + ' WHERE id=1').fetchone()
    if namespace.origin is not None:
        if (protocol and ((protocol[2] is not None and protocol[2] != namespace.origin) or
                          ((protocol[2] is None) != (protocol[3] is None)) or
                          (protocol[1] == 'adopted' and (not protocol[2] or not protocol[3])))):
            raise ValueError('character_protocol_conflict')
        if deferred and (deferred[0] != namespace.origin or not deferred[1] or
                         (protocol and protocol[3] is not None and protocol[3] != deferred[1])):
            raise ValueError('character_protocol_conflict')
    if not protocol or (protocol[1] != 'adopted' and not (protocol[1] == 'pending' and deferred and ident != protocol[0])):
        raise ValueError('character_protocol_conflict')
    baselines = namespace.quoted('leaderboard_character_baselines')
    baseline_events = namespace.quoted('leaderboard_character_baseline_events')
    row = db.execute('SELECT payload,complete FROM ' + baselines + ' WHERE character_id=?', (ident,)).fetchone()
    if row:
        return None if row[1] else _decode(row[0])
    active = db.execute('SELECT s.active_match FROM ' + namespace.quoted('leaderboard_event_state') + ' s '
                        'JOIN ' + namespace.quoted('leaderboard_character_matches') + ' m ON m.match_id=s.active_match WHERE m.character_id=?', (ident,)).fetchone()
    if active:
        raise ValueError('baseline_wait')
    if namespace.origin is not None:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_stats'").fetchone():
            raise ValueError('invalid_character_statistics')
        modes = [row[0] for row in db.execute('SELECT mode FROM tracker_character_stats WHERE character_id=?', (ident,))]
        if len(modes) != len(character_stats.MODES) or set(modes) != set(character_stats.MODES):
            raise ValueError('invalid_character_statistics')
    payload = {'character_id': ident, 'import_id': str(uuid.uuid4()), 'modes': character_stats.snapshot(db, ident)}
    db.execute('INSERT INTO ' + baselines + '(character_id,import_id,payload,complete) VALUES(?,?,?,0)',
               (ident, payload['import_id'], _encode(payload)))
    withdrawn = _exists(db, namespace, 'leaderboard_character_withdrawn_events')
    excluded = (' AND NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_withdrawn_events') + ' w WHERE w.event_id=o.event_id)'
                if withdrawn else '')
    db.execute('INSERT INTO ' + baseline_events + '(character_id,event_id) '
               'SELECT ?,o.event_id FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o JOIN ' + namespace.quoted('leaderboard_character_events') + ' c '
               'ON c.event_id=o.event_id JOIN ' + namespace.quoted('leaderboard_character_matches') + ' m '
               'ON m.match_id=o.match_id AND m.character_id=c.character_id AND m.consented=1 '
               'WHERE c.character_id=?' + excluded, (ident, ident))
    return payload


def acknowledge_events(db, character_id, requested, accepted, *, baseline_only=False, namespace=None):
    """Delete only exactly acknowledged IDs from the expected character."""
    _write(db)
    ident = _id(character_id)
    namespace = _namespace(namespace)
    if not isinstance(requested, list) or not requested or accepted != requested or len(set(requested)) != len(requested):
        raise ValueError('invalid_event_acknowledgement')
    placeholders = ','.join('?' for _ in requested)
    rows = db.execute('SELECT o.event_id FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o JOIN ' + namespace.quoted('leaderboard_character_events') + ' c '
                      'ON c.event_id=o.event_id WHERE c.character_id=? AND o.event_id IN (' + placeholders + ')', [ident, *requested]).fetchall()
    if {row[0] for row in rows} != set(requested):
        raise ValueError('event_conflict')
    if baseline_only:
        frozen = db.execute('SELECT event_id FROM ' + namespace.quoted('leaderboard_character_baseline_events') + ' WHERE character_id=? AND event_id IN (' + placeholders + ')', [ident, *requested]).fetchall()
        if {row[0] for row in frozen} != set(requested):
            raise ValueError('event_conflict')
        db.executemany('DELETE FROM ' + namespace.quoted('leaderboard_character_baseline_events') + ' WHERE character_id=? AND event_id=?', [(ident, event) for event in requested])
    db.executemany('DELETE FROM ' + namespace.quoted('leaderboard_character_events') + ' WHERE character_id=? AND event_id=?', [(ident, event) for event in requested])
    db.executemany('DELETE FROM ' + namespace.quoted('leaderboard_event_outbox') + ' WHERE event_id=?', [(event,) for event in requested])


def complete_baseline(db, character_id, import_id, *, namespace=None):
    """Complete only the frozen import after its events and ACK match."""
    _write(db)
    ident = _id(character_id)
    namespace = _namespace(namespace)
    if db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_character_baseline_events') + ' WHERE character_id=? LIMIT 1', (ident,)).fetchone():
        raise ValueError('baseline_conflict')
    changed = db.execute('UPDATE ' + namespace.quoted('leaderboard_character_baselines') + ' SET complete=1 WHERE character_id=? AND import_id=?', (ident, import_id)).rowcount
    if changed != 1:
        raise ValueError('baseline_conflict')


def reset_after_remote_deletion(db, *, namespace=None):
    """Reset remote synchronization only after deletion was acknowledged.

    Character records and their local counters remain intact. A future opt-in
    gets a new frozen legacy baseline and separate per-character imports.
    """
    _write(db)
    namespace = _namespace(namespace)
    current = state(db, namespace=namespace)
    if current is None:
        return False
    ident = _id(current['legacy_character_id'])
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_stats'").fetchone() or db.execute('SELECT count(*) FROM tracker_character_stats WHERE character_id=?', (ident,)).fetchone()[0] != len(character_stats.MODES):
        raise ValueError('invalid_character_statistics')
    import_id = str(uuid.uuid4())
    payload = {'import_id': import_id, 'modes': character_stats.snapshot(db, ident)}
    db.execute('UPDATE ' + namespace.quoted('leaderboard_character_protocol') + " SET phase='pending',import_id=?,payload=?,server=NULL,installation=NULL WHERE id=1",
               (import_id, _encode(payload)))
    for table in ('leaderboard_character_deferred_state', 'leaderboard_character_legacy_events', 'leaderboard_character_baseline_events',
                  'leaderboard_character_baselines', 'leaderboard_character_events'):
        if _exists(db, namespace, table):
            db.execute('DELETE FROM ' + namespace.quoted(table))
    # A match begun before consent was withdrawn must never produce a result
    # under a later consent without its original start event.
    if _exists(db, namespace, 'leaderboard_character_matches'):
        db.execute('UPDATE ' + namespace.quoted('leaderboard_character_matches') + ' SET consented=0')
    return True


def clear_after_remote_deletion(db, *, namespace=None):
    """Clear acknowledged remote data while preserving local match identity."""
    namespace = _namespace(namespace)
    character_protocol = (reset_after_remote_deletion(db) if namespace.origin is None else
                          reset_after_remote_deletion(db, namespace=namespace))
    for table in ('leaderboard_event_outbox', 'leaderboard_event_state',
                  'leaderboard_baseline_events', 'leaderboard_baseline_state'):
        if table == 'leaderboard_event_state' and character_protocol:
            continue
        if _exists(db, namespace, table):
            db.execute('DELETE FROM ' + namespace.quoted(table))
