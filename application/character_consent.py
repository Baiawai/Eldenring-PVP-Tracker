"""Local, per-character permission to participate in the leaderboard.

An absent decision is not consent.  This module never sends data and never
changes the installation-wide preference; callers serialize updates with the
tracker and synchronization locks and supply a single write transaction.
"""
from __future__ import annotations

import sqlite3
import sys
import uuid
from application.leaderboard_namespaces import LeaderboardNamespace


def _namespace(namespace):
    if namespace is None:
        return LeaderboardNamespace.production()
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _character_id(value):
    try:
        parsed = uuid.UUID(value)
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError('invalid_character') from exc
    return value


def _write(db):
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')


def _exists(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _schema(db, *, namespace=None):
    ns = _namespace(namespace)
    db.execute(f'CREATE TABLE IF NOT EXISTS {ns.quoted("leaderboard_character_consent")} ('
               'character_id TEXT PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)))')
    db.execute(f'CREATE TABLE IF NOT EXISTS {ns.quoted("leaderboard_character_consent_migration")} ('
               'id INTEGER PRIMARY KEY CHECK(id=1), legacy_character_id TEXT, '
               'prior_global INTEGER NOT NULL CHECK(prior_global IN (0,1)), '
               'applied INTEGER NOT NULL DEFAULT 0 CHECK(applied IN (0,1)))')
    db.execute(f'CREATE TABLE IF NOT EXISTS {ns.quoted("leaderboard_character_withdrawn_events")} '
               '(event_id TEXT PRIMARY KEY)')
    db.execute(f'CREATE TABLE IF NOT EXISTS {ns.quoted("leaderboard_character_submitted_matches")} '
               '(character_id TEXT NOT NULL, source TEXT NOT NULL, match_id TEXT NOT NULL, '
               'withdrawn INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(character_id,source,match_id))')


def decision(db, character_id, *, namespace=None):
    """Return True, False, or None when no trustworthy decision exists."""
    ident = _character_id(character_id)
    ns = _namespace(namespace)
    if not _exists(db, ns.table('leaderboard_character_consent')):
        return None
    row = db.execute(f'SELECT allowed FROM {ns.quoted("leaderboard_character_consent")} WHERE character_id=?', (ident,)).fetchone()
    if not row or type(row[0]) is not int or row[0] not in (0, 1):
        return None
    return bool(row[0])


def allowed(db, character_id, *, namespace=None):
    """Fail closed when consent is missing, invalid or unreadable."""
    try:
        return decision(db, character_id, namespace=namespace) is True
    except (sqlite3.Error, ValueError, TypeError):
        return False


def set_decision(db, character_id, consent, *, namespace=None):
    """Persist an explicit choice for an existing profile, atomically."""
    _write(db)
    ident = _character_id(character_id)
    if type(consent) is not bool:
        raise ValueError('invalid_character_consent')
    if not _exists(db, 'tracker_characters') or not db.execute(
            'SELECT 1 FROM tracker_characters WHERE id=?', (ident,)).fetchone():
        raise ValueError('unknown_character')
    ns = _namespace(namespace)
    if consent and not ns.network_allowed:
        raise ValueError('not_configured')
    if decision(db, ident, namespace=ns) is not consent:
        # A local-only OCR observation must not inherit a later grant.
        history = sys.modules.get('application.steam_history')
        invalidate = getattr(history, 'invalidate_peer_ping_authorization', None)
        if callable(invalidate):
            invalidate()
        from application import steam_game_names
        steam_game_names.rotate_share_token(db, ns, owner=ident)
        if not consent and ns.origin is None:
            from application import runtime_paths
            if runtime_paths.FROZEN and runtime_paths.STORE_BUILD:
                # The separate publication consent belongs to the same
                # character and transaction; its old epoch must not become
                # eligible after ranking consent is granted again.
                from application import steam_observation_consent
                steam_observation_consent.set_publication_consent(db, ns, ident, False)
    _schema(db, namespace=ns)
    db.execute(f'INSERT INTO {ns.quoted("leaderboard_character_consent")}(character_id,allowed) VALUES(?,?) '
               'ON CONFLICT(character_id) DO UPDATE SET allowed=excluded.allowed', (ident, int(consent)))
    if not consent:
        db.execute(f'UPDATE {ns.quoted("leaderboard_character_submitted_matches")} SET withdrawn=1 WHERE character_id=?', (ident,))
    if not consent and _exists(db, ns.table('leaderboard_character_matches')):
        # A match or correction that began under an earlier permission must
        # never become publishable just because permission is granted again.
        columns = {row[1] for row in db.execute(f'PRAGMA table_info({ns.quoted("leaderboard_character_matches")})')}
        if 'consented' not in columns:
            db.execute(f'ALTER TABLE {ns.quoted("leaderboard_character_matches")} ADD COLUMN consented INTEGER NOT NULL DEFAULT 1')
        db.execute(f'UPDATE {ns.quoted("leaderboard_character_matches")} SET consented=0 WHERE character_id=?', (ident,))
    if not consent and _exists(db, ns.table('leaderboard_event_outbox')):
        if _exists(db, ns.table('leaderboard_character_events')):
            db.execute(f'INSERT OR IGNORE INTO {ns.quoted("leaderboard_character_withdrawn_events")}(event_id) '
                       f'SELECT c.event_id FROM {ns.quoted("leaderboard_character_events")} c '
                       f'JOIN {ns.quoted("leaderboard_event_outbox")} o ON o.event_id=c.event_id WHERE c.character_id=?', (ident,))
        if _exists(db, ns.table('leaderboard_character_protocol')) and _exists(db, ns.table('leaderboard_character_legacy_events')):
            row = db.execute(f'SELECT legacy_character_id FROM {ns.quoted("leaderboard_character_protocol")} WHERE id=1').fetchone()
            if row and row[0] == ident:
                db.execute(f'INSERT OR IGNORE INTO {ns.quoted("leaderboard_character_withdrawn_events")}(event_id) '
                           f'SELECT l.event_id FROM {ns.quoted("leaderboard_character_legacy_events")} l '
                           f'JOIN {ns.quoted("leaderboard_event_outbox")} o ON o.event_id=l.event_id')
        # Baseline snapshots must not wait for acknowledgements of quarantined
        # events. Their outbox rows and historical mappings remain intact.
        if _exists(db, ns.table('leaderboard_character_baseline_events')):
            db.execute(f'DELETE FROM {ns.quoted("leaderboard_character_baseline_events")} WHERE event_id IN '
                       f'(SELECT event_id FROM {ns.quoted("leaderboard_character_withdrawn_events")})')
        if _exists(db, ns.table('leaderboard_baseline_events')):
            db.execute(f'DELETE FROM {ns.quoted("leaderboard_baseline_events")} WHERE event_id IN '
                       f'(SELECT event_id FROM {ns.quoted("leaderboard_character_withdrawn_events")})')


def migrate_legacy(db, global_enabled):
    """Preserve the old installation consent for its bound historical profile.

    No other existing profile receives consent.  The one-time marker prevents
    re-enabling a decision later withdrawn, including across restarts.
    Missing/undecipherable global configuration must be retried, not guessed.
    """
    _write(db)
    if type(global_enabled) is not bool:
        raise ValueError('invalid_global_consent')
    from application import character_profiles, leaderboard_characters

    _schema(db)
    # Freeze the historical installation preference even if the save has not
    # yet been read. A later global opt-in must not be mistaken for an earlier
    # per-character decision.
    db.execute('INSERT OR IGNORE INTO leaderboard_character_consent_migration '
               '(id,legacy_character_id,prior_global,applied) VALUES(1,NULL,?,0)', (int(global_enabled),))
    marker = db.execute('SELECT prior_global,applied FROM leaderboard_character_consent_migration WHERE id=1').fetchone()
    if not marker or marker[1] == 1:
        return False
    state = character_profiles._selection(db)
    protocol = leaderboard_characters.state(db)
    if state is None or protocol is None or not _exists(db, 'tracker_character_legacy_stats'):
        return False
    legacy = character_profiles._legacy_character_id(db, state)
    row = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
    if not row or not legacy or row[0] != legacy or protocol['legacy_character_id'] != legacy:
        return False
    _character_id(legacy)
    if not _exists(db, 'tracker_characters') or not db.execute(
            'SELECT 1 FROM tracker_characters WHERE id=?', (legacy,)).fetchone():
        return False
    if marker[0] == 1:
        db.execute('INSERT OR IGNORE INTO leaderboard_character_consent(character_id,allowed) VALUES(?,1)', (legacy,))
    db.execute('UPDATE leaderboard_character_consent_migration SET legacy_character_id=?,applied=1 WHERE id=1', (legacy,))
    return True


def record_submitted_starts(db, character_id, source, events, *, namespace=None):
    """Durably remember attempts made under consent, even if their ACK is lost."""
    _write(db)
    ident = _character_id(character_id)
    ns = _namespace(namespace)
    if source not in ('character', 'deferred_legacy') or not allowed(db, ident, namespace=ns):
        raise ValueError('character_consent_required')
    _schema(db, namespace=ns)
    for event in events:
        if event.get('kind') == 'start':
            match = _character_id(event.get('match_id'))
            db.execute(f'INSERT OR IGNORE INTO {ns.quoted("leaderboard_character_submitted_matches")} '
                       '(character_id,source,match_id) VALUES(?,?,?)', (ident, source, match))
