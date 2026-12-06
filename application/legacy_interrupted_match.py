"""Preserve an unattributed interrupted legacy match during first selection.

This module never supplies a match result or changes an outbox or a score.
The caller must hold all tracker/leaderboard selection locks, have confirmed
that the monitor is stopped and be inside the first explicit selection's
SQLite write transaction. Ambiguous or character-bound states fail closed.
"""
import sqlite3
import uuid

from application.leaderboard_namespaces import registered_namespaces


def _exists(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def park_for_first_selection(db, character_id):
    """Keep the old active marker as evidence without assigning an outcome.

    Return True when a marker was parked, False when there was no active
    historical marker. Any uncertainty raises and the caller must roll back.
    This function is not a recovery of a character-bound match.
    """
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not _exists(db, 'leaderboard_event_state'):
        return False
    rows = db.execute('SELECT mode,active_match,last_no_result FROM leaderboard_event_state '
                      'WHERE active_match IS NOT NULL').fetchall()
    if not rows:
        return False
    if len(rows) != 1:
        raise ValueError('active_match')
    mode, match_id, last_no_result = rows[0]
    try:
        parsed = uuid.UUID(match_id)
        if (mode not in ('Arena', 'Invasion', 'Defense') or parsed.version != 4 or
                str(parsed) != match_id or last_no_result is not None):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError('active_match') from None

    # The first selection has just been inserted in this same transaction;
    # anything else may be an existing association, not an orphaned legacy
    # match. The caller additionally proves there was no prior selection.
    if (not _exists(db, 'tracker_character_selection') or not _exists(db, 'tracker_characters') or
            db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone() != (character_id,) or
            db.execute('SELECT id FROM tracker_characters').fetchall() != [(character_id,)]):
        raise ValueError('active_match')
    for table in ('tracker_character_legacy_stats', 'leaderboard_character_protocol'):
        if _exists(db, table) and db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone():
            raise ValueError('active_match')

    # A match already mapped to a character, directly or through a queued
    # event, is not eligible. No existing mapping or queued event is changed.
    if (_exists(db, 'leaderboard_character_matches') and
            db.execute('SELECT 1 FROM leaderboard_character_matches WHERE match_id=?', (match_id,)).fetchone()):
        raise ValueError('active_match')
    if (_exists(db, 'leaderboard_character_submitted_matches') and
            db.execute('SELECT 1 FROM leaderboard_character_submitted_matches WHERE match_id=?', (match_id,)).fetchone()):
        raise ValueError('active_match')
    if _exists(db, 'leaderboard_event_outbox'):
        for table in ('leaderboard_character_events', 'leaderboard_character_withdrawn_events',
                      'leaderboard_character_legacy_events', 'leaderboard_character_baseline_events'):
            if (_exists(db, table) and
                    db.execute('SELECT 1 FROM leaderboard_event_outbox o JOIN ' + table +
                               ' e ON e.event_id=o.event_id WHERE o.match_id=? LIMIT 1', (match_id,)).fetchone()):
                raise ValueError('active_match')

    # Refuse any other active origin or character match, including unknown
    # scoped tables rejected by registered_namespaces. Read-only inspection.
    for namespace in registered_namespaces(db):
        for logical, column in (('tracker_character_match_state', 'active_character_id'),
                                ('leaderboard_event_state', 'active_match')):
            if namespace.origin is None and logical == 'leaderboard_event_state':
                continue
            if (_exists(db, namespace.table(logical)) and
                    db.execute('SELECT 1 FROM ' + namespace.quoted(logical) +
                               ' WHERE ' + column + ' IS NOT NULL LIMIT 1').fetchone()):
                raise ValueError('active_match')

    db.execute('CREATE TABLE IF NOT EXISTS tracker_legacy_interrupted_matches '
               '(match_id TEXT PRIMARY KEY, mode TEXT NOT NULL, last_no_result TEXT)')
    prior = db.execute('SELECT mode,last_no_result FROM tracker_legacy_interrupted_matches '
                       'WHERE match_id=?', (match_id,)).fetchone()
    if prior is not None and prior != (mode, last_no_result):
        raise ValueError('active_match')
    if prior is None:
        db.execute('INSERT INTO tracker_legacy_interrupted_matches(match_id,mode,last_no_result) '
                   'VALUES (?,?,?)', (match_id, mode, last_no_result))
    changed = db.execute('UPDATE leaderboard_event_state SET active_match=NULL '
                         'WHERE mode=? AND active_match=? AND last_no_result IS NULL', (mode, match_id)).rowcount
    if changed != 1:
        raise ValueError('active_match')
    return True
