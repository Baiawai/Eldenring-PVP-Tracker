"""Resolve the owner of local, character-specific tracker data.

Unattributed records remain available as their own read-only view. A separate
explicitly authorized legacy migration uses only the recorded legacy identity.
"""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from application.leaderboard_namespaces import LeaderboardNamespace, active_namespace


class ScopeUnavailable(ValueError):
    """The selected identity or the requested data scope cannot be verified."""


def current_character_on_connection(db, schema='main', *, namespace=None):
    """Read the selected identity from an existing transaction and database.

    Callers using an attached profile database must keep the transaction open
    through their own related write. Only a schema identifier, not SQL, is
    accepted; this function never mutates the profile database.
    """
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ScopeUnavailable('character_scope_transaction_required')
    if not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema):
        raise ScopeUnavailable('invalid_scope_schema')
    ns = namespace if namespace is not None else active_namespace()
    if not isinstance(ns, LeaderboardNamespace):
        raise ScopeUnavailable('invalid_scope_namespace')
    try:
        from application.character_stats import _character_id
        prefix = '"' + schema + '".'
        def exists(table):
            return db.execute('SELECT 1 FROM ' + prefix + 'sqlite_master WHERE type=? AND name=?',
                              ('table', table)).fetchone() is not None
        if not exists('tracker_character_selection'):
            return None
        row = db.execute('SELECT selected_id FROM ' + prefix + 'tracker_character_selection WHERE id=1').fetchone()
        if not row:
            return None
        ident = _character_id(row[0])
        if not ns.network_allowed:
            selected = db.execute('SELECT legacy_state,legacy_character_id FROM ' + prefix + 'tracker_character_selection WHERE id=1').fetchone()
            binding = db.execute('SELECT character_id FROM ' + prefix + 'tracker_character_legacy_stats WHERE id=1').fetchone()
            if not selected or not binding:
                raise ValueError('character_protocol_conflict')
            legacy_id = _character_id(binding[0])
            if (selected[0] not in ('associated', 'none') or
                    (selected[0] == 'associated' and selected[1] != legacy_id) or
                    (selected[0] == 'none' and selected[1] is not None)):
                raise ValueError('character_protocol_conflict')
            for candidate in (ident, legacy_id):
                if not db.execute('SELECT 1 FROM ' + prefix + 'tracker_characters WHERE id=?', (candidate,)).fetchone():
                    raise ValueError('character_protocol_conflict')
            return ident
        if ns.origin is not None:
            from application.leaderboard_protocol_guard import validate
            present = validate(db, ns, schema=schema)
            if not present:
                # A verified historical selection is still the same local
                # game character before the local ranking is initialized.
                ns = LeaderboardNamespace.production()
                binding = db.execute('SELECT character_id FROM ' + prefix + 'tracker_character_legacy_stats WHERE id=1').fetchone()
                selected = db.execute('SELECT legacy_state,legacy_character_id FROM ' + prefix + 'tracker_character_selection WHERE id=1').fetchone()
                protocol = db.execute('SELECT legacy_character_id,phase FROM ' + prefix + ns.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
                if not binding or not selected or not protocol:
                    raise ValueError('character_protocol_conflict')
                legacy = _character_id(binding[0])
                if (selected[0] not in ('associated', 'none') or
                        (selected[0] == 'associated' and selected[1] != legacy) or
                        (selected[0] == 'none' and selected[1] is not None) or
                        protocol[0] != legacy or protocol[1] not in ('pending', 'adopted') or
                        not db.execute('SELECT 1 FROM ' + prefix + 'tracker_characters WHERE id=?', (legacy,)).fetchone()):
                    raise ValueError('character_protocol_conflict')
        if ns.origin is None:
            protocol = ns.table('leaderboard_character_protocol')
            if (not exists(protocol) or
                    not db.execute('SELECT 1 FROM ' + prefix + ns.quoted('leaderboard_character_protocol') + " WHERE id=1 AND phase IN ('pending','adopted')").fetchone()):
                raise ValueError('character_protocol_conflict')
        if not exists('tracker_characters') or not db.execute(
                'SELECT 1 FROM ' + prefix + 'tracker_characters WHERE id=?', (ident,)).fetchone():
            raise ValueError('character_selection_required')
        return ident
    except (sqlite3.Error, TypeError, ValueError, AttributeError) as exc:
        raise ScopeUnavailable('character_scope_unavailable') from exc


def legacy_character_on_connection(db, schema='main', *, namespace=None):
    """Return the previously resolved legacy UUID, or None while unresolved.

    Mirrors character_profiles._legacy_character_id, but supports an attached
    profile database and checks UUID and profile existence before migration.
    A changed current selection is never treated as the historical owner.
    """
    selected = current_character_on_connection(db, schema, namespace=namespace)
    if selected is None:
        return None
    try:
        from application.character_stats import _character_id
        prefix = '"' + schema + '".'
        row = db.execute('SELECT legacy_state,legacy_character_id FROM ' + prefix +
                         'tracker_character_selection WHERE id=1').fetchone()
        if not row or row[0] not in ('associated', 'none'):
            raise ValueError('legacy_profile_unreadable')
        ident = row[1] if row[0] == 'associated' else None
        exists = db.execute('SELECT 1 FROM ' + prefix +
                            "sqlite_master WHERE type='table' AND name='tracker_character_legacy_stats'").fetchone()
        if exists:
            stats = db.execute('SELECT character_id FROM ' + prefix +
                               'tracker_character_legacy_stats WHERE id=1').fetchone()
            if stats:
                if ident and ident != stats[0]:
                    raise ValueError('legacy_profile_unreadable')
                ident = stats[0]
        if ident is None:
            return None
        ident = _character_id(ident)
        if not db.execute('SELECT 1 FROM ' + prefix + 'tracker_characters WHERE id=?', (ident,)).fetchone():
            raise ValueError('legacy_profile_unreadable')
        return ident
    except (sqlite3.Error, TypeError, ValueError, AttributeError) as exc:
        raise ScopeUnavailable('legacy_character_unavailable') from exc


def legacy_character(database_path=None, *, namespace=None):
    """Resolve the saved legacy owner without modifying the profile database."""
    try:
        if database_path is None:
            from application.init import database_user
            database_path = database_user
        uri = Path(database_path).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            db.execute('BEGIN')
            return legacy_character_on_connection(db, namespace=namespace)
    except (ImportError, OSError, sqlite3.Error, TypeError, ValueError, AttributeError) as exc:
        raise ScopeUnavailable('legacy_character_unavailable') from exc


def current_character(database_path=None, *, namespace=None):
    """Return the staged selected UUID, or None when no character is selected.

    The profile database is opened read-only; an inaccessible or inconsistent
    profile must never silently become the unattributed view.
    """
    try:
        if database_path is None:
            from application.init import database_user
            database_path = database_user
        uri = Path(database_path).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            db.execute('BEGIN')
            return current_character_on_connection(db, namespace=namespace)
    except (ImportError, OSError, sqlite3.Error, TypeError, ValueError, AttributeError) as exc:
        raise ScopeUnavailable('character_scope_unavailable') from exc


def view_character(scope=None, database_path=None, *, namespace=None):
    """Resolve a current or explicitly unattributed read-only view.

    ``None`` is a real owner scope for old records, not a wildcard.
    """
    if scope not in (None, '', 'current', 'unassigned'):
        raise ScopeUnavailable('invalid_scope')
    current = current_character(database_path, namespace=namespace)
    return None if scope == 'unassigned' else current


def require_writable(scope=None, database_path=None, *, namespace=None):
    """Reject changes through the explicit unattributed read-only view."""
    if scope == 'unassigned':
        raise ScopeUnavailable('scope_read_only')
    if scope not in (None, '', 'current'):
        raise ScopeUnavailable('invalid_scope')
    return current_character(database_path, namespace=namespace)
