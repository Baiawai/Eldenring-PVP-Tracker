"""Recover a character-bound match interrupted by a tracker shutdown.

The caller owns the write transaction and must prevent tracking and leaderboard
synchronization from starting until it commits. No network requests are made.
"""
import sqlite3
import threading

from application import character_stats, leaderboard_events
from application.leaderboard_namespaces import LeaderboardNamespace

_barrier_lock = threading.Lock()
_startup_state = 'ready'


def begin_startup():
    """Close the gate before the process starts background workers."""
    global _startup_state
    with _barrier_lock:
        _startup_state = 'pending'


def finish_startup(*, success):
    """Open the gate only after the recovery transaction commits."""
    global _startup_state
    with _barrier_lock:
        _startup_state = 'ready' if success is True else 'character_recovery_error'


def startup_error():
    """Return a stable public error while recovery is pending or failed."""
    with _barrier_lock:
        return None if _startup_state == 'ready' else 'character_recovery_error'


def _decrypt(value):
    from application.secur import decrypt_value
    return decrypt_value(value)


def _encrypt(value):
    from application.secur import encrypt_value
    return encrypt_value(value)


_FIELDS = ('victory', 'defeat', 'egality', 'combats', 'noResult', 'fight_exit',
           'abandon', 'connexionError', 'gameExit')
_RESULT = (0, 0, 0, 0, 1, 0, 0, 0, 0)


def _global_result(db, mode):
    table = 'tabel_user' if mode == 'Arena' else 'mode_stats'
    key = 1 if mode == 'Arena' else mode
    key_column = 'id' if mode == 'Arena' else 'mode'
    row = db.execute('SELECT ' + ','.join(_FIELDS) + ' FROM ' + table +
                     ' WHERE ' + key_column + '=?', (key,)).fetchone()
    if row is None:
        raise ValueError('character_event_conflict')
    try:
        values = [int(_decrypt(item)) if mode == 'Arena' else int(item) for item in row]
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError('character_event_conflict') from exc
    victory, defeat, draw, combats, no_result, left, _, connection, closed = values
    # A recovery is valid only when the aggregate contains a previously
    # counted, unfinished combat. Never invent a second result.
    if min(victory, defeat, draw, combats, no_result, left, connection, closed) < 0 or \
            combats <= victory + defeat + draw + no_result + left + connection + closed:
        raise ValueError('character_event_conflict')
    no_result += 1
    abandon = combats - victory - defeat - draw - no_result - left - connection - closed
    from application.score import calculate_score
    score = calculate_score(victory, defeat, draw, left, closed)
    if mode == 'Arena':
        values = (_encrypt(no_result), _encrypt(abandon), _encrypt(score), key)
    else:
        values = (no_result, abandon, score, key)
    db.execute('UPDATE ' + table + ' SET noResult=?,abandon=?,score=? WHERE ' + key_column + '=?', values)


def recover_interrupted(db, settings_path, *, namespace=None):
    """Finish one interrupted character match as no-result, once.

    The caller supplies an already-open SQLite write transaction and must roll
    it back on error. Conflicting/missing identities are never guessed.
    """
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if namespace is None:
        namespace = LeaderboardNamespace.production()
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    state_table = namespace.quoted('tracker_character_match_state')
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                      (namespace.table('tracker_character_match_state'),)).fetchone():
        return 0
    rows = db.execute('SELECT mode,active_character_id FROM ' + state_table +
                      ' WHERE active_character_id IS NOT NULL').fetchall()
    if not rows:
        return 0
    if len(rows) != 1:
        raise ValueError('character_event_conflict')
    mode, ident = rows[0]
    if mode not in character_stats.MODES or character_stats.selected_character(db, namespace=namespace) != ident:
        raise ValueError('character_event_conflict')
    try:
        state_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                  (namespace.table('leaderboard_event_state'),)).fetchone()
        active = db.execute('SELECT active_match FROM ' + namespace.quoted('leaderboard_event_state') +
                            ' WHERE mode=?', (mode,)).fetchone() if state_exists else None
        match = active[0] if active else None
        bound = db.execute('SELECT character_id FROM ' + namespace.quoted('leaderboard_character_matches') +
                           ' WHERE match_id=?', (match,)).fetchone() if match else None
    except sqlite3.Error as exc:
        raise ValueError('character_event_conflict') from exc
    local_only = False
    if namespace.origin is not None and not match:
        protocol_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                     (namespace.table('leaderboard_character_protocol'),)).fetchone()
        ambiguous_state = state_exists and db.execute('SELECT 1 FROM ' +
            namespace.quoted('leaderboard_event_state') +
            ' WHERE active_match IS NOT NULL OR last_no_result IS NOT NULL LIMIT 1').fetchone()
        remnants = False
        for name in ('leaderboard_event_outbox', 'leaderboard_character_events', 'leaderboard_character_matches'):
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                (namespace.table(name),)).fetchone()
            if exists and db.execute('SELECT 1 FROM ' + namespace.quoted(name) + ' LIMIT 1').fetchone():
                remnants = True
                break
        local_only = not protocol_exists and not ambiguous_state and not remnants
    if not local_only and (not bound or bound[0] != ident):
        raise ValueError('character_event_conflict')
    stats = character_stats.snapshot(db, ident)[mode]
    finished = sum(stats[key] for key in ('victory', 'defeat', 'egality', 'noResult', 'fight_exit', 'connexionError', 'gameExit'))
    if stats['combats'] <= finished:
        raise ValueError('character_event_conflict')
    _global_result(db, mode)
    character_stats.record_delta(db, ident, mode, _RESULT, namespace=namespace)
    leaderboard_events.record_delta(db, mode, _RESULT, settings_path, namespace=namespace)
    return 1
