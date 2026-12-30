"""Transactional per-character counters for tracking and the leaderboard.

The existing aggregate counters remain untouched. Callers must supply a
connection with an active write transaction, so recording a combat, its
character totals and its leaderboard event can commit or roll back together.
Tracking updates these counters in the same transaction as aggregate scores
and the character-bound leaderboard queue.
"""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from application.leaderboard_namespaces import LeaderboardNamespace, register_namespace

MODES = ('Arena', 'Invasion', 'Defense')
COUNTERS = ('victory', 'defeat', 'egality', 'combats', 'noResult', 'fight_exit',
            'abandon', 'maxVictory', 'maxDefeat', 'connexionError', 'gameExit')


class ArenaMatchAlreadyActive(ValueError):
    """A repeated arena start for the same selected character."""


def _encrypt(value):
    from application.secur import encrypt_value
    return encrypt_value(value)


def _decrypt(value):
    from application.secur import decrypt_value
    return decrypt_value(value)


def _character_id(value):
    try:
        parsed = uuid.UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError('invalid_character') from exc
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError('invalid_character')
    return value


def _namespace(namespace):
    if namespace is None:
        return LeaderboardNamespace.production()
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _schema(db, *, namespace=None):
    namespace = _namespace(namespace)
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_stats '
               '(character_id TEXT NOT NULL, mode TEXT NOT NULL, payload BLOB NOT NULL, '
               'PRIMARY KEY(character_id, mode))')
    db.execute('CREATE TABLE IF NOT EXISTS tracker_character_legacy_stats '
               '(id INTEGER PRIMARY KEY CHECK(id=1), character_id TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('tracker_character_match_state') + ' '
               '(mode TEXT PRIMARY KEY, active_character_id TEXT, last_no_result_character_id TEXT)')


def _write_transaction(db):
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')


def _values(value):
    if not isinstance(value, dict):
        raise ValueError('invalid_character_statistics')
    result = {}
    for name in COUNTERS:
        raw = value.get(name, 0)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or not float(raw).is_integer():
            raise ValueError('invalid_character_statistics')
        minimum = -100000000 if name == 'abandon' else 0
        if not minimum <= raw <= 100000000:
            raise ValueError('invalid_character_statistics')
        result[name] = int(raw)
    duration = value.get('ratioTime', 0)
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 <= duration <= 100000000:
        raise ValueError('invalid_character_statistics')
    result['ratioTime'] = duration
    return result


def _read(db, ident, mode):
    row = db.execute('SELECT payload FROM tracker_character_stats WHERE character_id=? AND mode=?',
                     (ident, mode)).fetchone()
    if not row:
        return _values({})
    try:
        payload = _decrypt(row[0])
        return _values(json.loads(payload.decode('utf-8') if isinstance(payload, bytes) else payload))
    except Exception as exc:
        raise ValueError('invalid_character_statistics') from exc


def _put(db, ident, mode, value):
    payload = json.dumps(_values(value), ensure_ascii=False, separators=(',', ':'))
    db.execute('INSERT INTO tracker_character_stats(character_id,mode,payload) VALUES(?,?,?) '
               'ON CONFLICT(character_id,mode) DO UPDATE SET payload=excluded.payload',
               (ident, mode, _encrypt(payload)))


def snapshot(db, character_id):
    """Return the three independent mode totals in baseline-compatible form."""
    ident = _character_id(character_id)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_stats'").fetchone():
        return {mode: _values({}) for mode in MODES}
    return {mode: _read(db, ident, mode) for mode in MODES}


def last_played_mode(db, character_id):
    """Read a confirmed combat start without creating or changing any data."""
    ident = _character_id(character_id)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_last_mode'").fetchone():
        return None
    row = db.execute('SELECT mode FROM tracker_character_last_mode WHERE character_id=?', (ident,)).fetchone()
    if row is None:
        return None
    if row[0] not in MODES:
        raise ValueError('invalid_last_played_mode')
    return row[0]


def legacy_snapshot(db, character_id, *, namespace=None):
    """Bind old aggregate scores once after the user's explicit choice.

    The caller must hold the same write transaction used to store the explicit
    association. Existing aggregate tables and already queued events remain
    untouched. A repeated call for the same character is idempotent.
    """
    _write_transaction(db)
    ident = _character_id(character_id)
    _schema(db, namespace=namespace)
    previous = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
    if previous:
        if previous[0] != ident:
            raise ValueError('legacy_already_associated')
        return False
    if db.execute('SELECT 1 FROM tracker_character_stats WHERE character_id=? LIMIT 1', (ident,)).fetchone():
        raise ValueError('character_statistics_exist')
    from application.leaderboard_baseline import _snapshot
    old = _snapshot(db)
    for mode in MODES:
        _put(db, ident, mode, old[mode])
    db.execute('INSERT INTO tracker_character_legacy_stats(id,character_id) VALUES(1,?)', (ident,))
    return True


def record_delta(db, character_id, mode, args, *, independent_victory=False, active_match_pending=False, namespace=None):
    """Record one accepted combat transition inside the caller's transaction."""
    _write_transaction(db)
    ident = _character_id(character_id)
    if mode not in MODES or not isinstance(args, (list, tuple)) or len(args) != 9:
        raise ValueError('invalid_character_event')
    if any(type(value) is not int or value not in (0, 1) for value in args):
        raise ValueError('invalid_character_event')
    if independent_victory and (mode != 'Defense' or tuple(args) != (1, 0, 0, 1, 0, 0, 0, 0, 0)):
        raise ValueError('invalid_character_event')
    if active_match_pending and not independent_victory:
        raise ValueError('invalid_character_event')
    if not any(args):
        return
    namespace = _namespace(namespace)
    if args[3] and namespace.origin is not None:
        # The recovery index and the match state share the same transaction as
        # character counters and the origin-specific outbox.
        register_namespace(db, namespace)
    _schema(db, namespace=namespace)
    state_table = namespace.quoted('tracker_character_match_state')
    db.execute('INSERT OR IGNORE INTO ' + state_table + '(mode) VALUES(?)', (mode,))
    state = db.execute('SELECT active_character_id,last_no_result_character_id '
                       'FROM ' + state_table + ' WHERE mode=?', (mode,)).fetchone()
    if not independent_victory:
        if args[3]:
            if state[0] is not None:
                if mode == 'Arena' and state[0] == ident and tuple(args) == (0, 0, 0, 1, 0, 0, 1, 0, 0):
                    raise ArenaMatchAlreadyActive('character_match_active')
                raise ValueError('character_match_active')
            db.execute('UPDATE ' + state_table + ' SET active_character_id=?,last_no_result_character_id=NULL WHERE mode=?',
                       (ident, mode))
        elif any(args[index] for index in (0, 1, 2, 4, 5, 7, 8)):
            if state[0] is not None and state[0] != ident:
                raise ValueError('character_match_conflict')
            db.execute('UPDATE ' + state_table + ' SET active_character_id=NULL,last_no_result_character_id=? WHERE mode=?',
                       (ident if args[4] else None, mode))
    data = _read(db, ident, mode)
    for key, delta in zip(('victory', 'defeat', 'egality', 'combats', 'noResult', 'fight_exit',
                           'abandon', 'connexionError', 'gameExit'), args):
        if key != 'abandon':
            data[key] += delta
    data['abandon'] = max(0, data['combats'] - data['victory'] - data['defeat'] - data['egality'] -
                          data['noResult'] - data['fight_exit'] - data['connexionError'] - data['gameExit'] -
                          args[6] - int(active_match_pending))
    if any(args[:3]):
        data['maxVictory'] = data['maxVictory'] + 1 if args[0] else 0
        data['maxDefeat'] = data['maxDefeat'] + 1 if args[1] else 0
    _put(db, ident, mode, data)
    if args[3]:
        # A combat start is a confirmed mode, unlike the provisional default
        # at tracker startup or an invasion search which never found a fight.
        # Keep it with the character totals in the same transaction.
        db.execute('CREATE TABLE IF NOT EXISTS tracker_character_last_mode '
                   '(character_id TEXT PRIMARY KEY, mode TEXT NOT NULL)')
        db.execute('INSERT INTO tracker_character_last_mode(character_id,mode) VALUES(?,?) '
                   'ON CONFLICT(character_id) DO UPDATE SET mode=excluded.mode', (ident, mode))


def record_connection_correction(db, character_id, mode, *, namespace=None):
    """Reclassify one already-recorded no-result without changing the total."""
    _write_transaction(db)
    ident = _character_id(character_id)
    if mode != 'Invasion':
        raise ValueError('invalid_character_event')
    namespace = _namespace(namespace)
    _schema(db, namespace=namespace)
    data = _read(db, ident, mode)
    if data['noResult'] < 1:
        raise ValueError('invalid_character_event')
    data['noResult'] -= 1
    data['connexionError'] += 1
    _put(db, ident, mode, data)
    db.execute('UPDATE ' + namespace.quoted('tracker_character_match_state') +
               ' SET last_no_result_character_id=NULL WHERE mode=?', (mode,))


def selected_character(db, *, namespace=None):
    """Return the selected ID only after the protocol is fully staged.

    A partially written or inconsistent selection fails closed. With no new
    selection this leaves existing installations on their unchanged v1 path.
    """
    has_selection = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_selection'").fetchone()
    if not has_selection:
        return None
    row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
    if not row:
        return None
    ident = _character_id(row[0])
    namespace = _namespace(namespace)
    if not namespace.network_allowed:
        # An offline selection is a gameplay identity, not network consent.
        # Require its durable shared binding rather than inventing a protocol.
        try:
            selected = db.execute('SELECT legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
            binding = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
            if not selected or not binding:
                raise ValueError('character_protocol_conflict')
            legacy_id = _character_id(binding[0])
            if ((selected[0] == 'associated' and selected[1] != legacy_id) or
                    (selected[0] == 'none' and selected[1] is not None) or
                    selected[0] not in ('associated', 'none')):
                raise ValueError('character_protocol_conflict')
            for candidate in (ident, legacy_id):
                if not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (candidate,)).fetchone():
                    raise ValueError('character_protocol_conflict')
            return ident
        except sqlite3.Error as exc:
            raise ValueError('character_protocol_conflict') from exc
    protocol_name = namespace.table('leaderboard_character_protocol')
    has_protocol = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (protocol_name,)).fetchone()
    if namespace.origin is not None and has_protocol:
        from application.leaderboard_protocol_guard import validate
        validate(db, namespace)
    if not has_protocol and namespace.origin is not None:
        # A previously verified historical selection remains the same local
        # character before its independent local protocol is staged, but only
        # when the shared association and the historical protocol agree.
        try:
            selection = db.execute('SELECT legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
            binding = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
            old_protocol = db.execute('SELECT legacy_character_id,phase FROM leaderboard_character_protocol WHERE id=1').fetchone()
            if not selection or not binding or not old_protocol:
                raise ValueError('character_protocol_conflict')
            legacy = _character_id(binding[0])
            if (old_protocol[0] != legacy or old_protocol[1] not in ('pending', 'adopted') or
                    (selection[0] == 'associated' and selection[1] != legacy) or
                    (selection[0] == 'none' and selection[1] is not None) or
                    selection[0] not in ('associated', 'none') or
                    not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (legacy,)).fetchone()):
                raise ValueError('character_protocol_conflict')
        except sqlite3.Error as exc:
            raise ValueError('character_protocol_conflict') from exc
        namespace = LeaderboardNamespace.production()
        protocol_name = namespace.table('leaderboard_character_protocol')
        has_protocol = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (protocol_name,)).fetchone()
    if not has_protocol or not db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_character_protocol') +
                                          " WHERE id=1 AND phase IN ('pending','adopted')").fetchone():
        raise ValueError('character_protocol_conflict')
    if not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (ident,)).fetchone():
        raise ValueError('character_selection_required')
    return ident


def record_selected_delta(db, mode, args, *, independent_victory=False, active_match_pending=False, namespace=None):
    """Update selected-character totals in the enclosing score transaction."""
    ident = selected_character(db, namespace=namespace)
    if ident:
        record_delta(db, ident, mode, args, independent_victory=independent_victory,
                     active_match_pending=active_match_pending, namespace=namespace)
    return ident


def record_selected_connection_correction(db, mode, *, namespace=None):
    """Correct the character bound to the earlier result, not the current one."""
    namespace = _namespace(namespace)
    ident = selected_character(db, namespace=namespace)
    if not ident:
        return None
    _schema(db, namespace=namespace)
    row = db.execute('SELECT last_no_result_character_id FROM ' + namespace.quoted('tracker_character_match_state') +
                     ' WHERE mode=?', (mode,)).fetchone()
    target = row[0] if row else None
    if not target and namespace.origin is None:
        # A pending no-result from before the explicit migration belongs to the
        # historical character chosen for the legacy scores.
        row = db.execute('SELECT legacy_character_id FROM leaderboard_character_protocol WHERE id=1').fetchone()
        target = row[0] if row else None
    if not target:
        raise ValueError('character_event_conflict')
    record_connection_correction(db, target, mode, namespace=namespace)
    return target
