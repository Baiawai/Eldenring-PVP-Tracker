"""Safe names for future origin-specific leaderboard tables.

This module only computes identifiers. It does not open databases, migrate
data, change the active tracker, or enable synchronization. Existing Store
tables remain unprefixed until the rest of origin isolation is implemented.
"""
from dataclasses import dataclass
import hashlib
import re
import sqlite3
import sys
import threading

from application import local_test


NETWORK_TABLES_VERSION = 1
OFFLINE_ORIGIN = 'offline:development'
REGISTRY_FORMAT_VERSION = 1
_REGISTRY_TABLE = 'leaderboard_namespace_registry'

# Explicit inventory of the existing network state. Character selection,
# statistics, captures and history remain shared; only transient match state
# is scoped because a different origin must not recover or close that match.
SETTINGS_TABLES = frozenset({
    'online_leaderboard',
    'online_leaderboard_archived_identities',
})
USER_TABLES = frozenset({
    'leaderboard_event_outbox',
    'leaderboard_event_state',
    'leaderboard_character_events',
    'leaderboard_character_matches',
    'leaderboard_character_protocol',
    'leaderboard_character_legacy_events',
    'leaderboard_character_baselines',
    'leaderboard_character_baseline_events',
    'leaderboard_character_deferred_state',
    'leaderboard_baseline_state',
    'leaderboard_baseline_events',
    'leaderboard_character_consent',
    'leaderboard_character_bundle',
    'leaderboard_character_consent_migration',
    'leaderboard_character_withdrawn_events',
    'leaderboard_character_submitted_matches',
    'character_rich_consent',
    'character_rich_upload_state',
})
SCOPED_MATCH_TABLES = frozenset({'tracker_character_match_state'})
NETWORK_TABLES = SETTINGS_TABLES | USER_TABLES | SCOPED_MATCH_TABLES


def _valid_origin(origin):
    return (isinstance(origin, str) and 0 < len(origin) <= 2048 and
            origin == origin.strip() and
            not any(ord(char) < 32 or ord(char) == 127 for char in origin) and
            local_test.is_loopback_origin(origin))


def _development_prefix(origin):
    return 'dev_' + hashlib.sha256(origin.encode('utf-8')).hexdigest() + '_'


@dataclass(frozen=True)
class LeaderboardNamespace:
    """Compute validated SQL names without modifying any data."""

    origin: str | None
    prefix: str

    def __post_init__(self):
        if self.origin is None and self.prefix == '':
            return
        if self.origin == OFFLINE_ORIGIN and self.prefix == _development_prefix(OFFLINE_ORIGIN):
            return
        if not _valid_origin(self.origin) or self.prefix != _development_prefix(self.origin):
            raise ValueError('invalid_leaderboard_namespace')

    @classmethod
    def production(cls):
        """Keep the historical names expected by existing Store builds."""
        return cls(None, '')

    @classmethod
    def development(cls, origin, *, isolated=False):
        """Distinguish exact local origins without broadening network access."""
        if (type(isolated) is not bool or not _valid_origin(origin) or
                ((isolated or local_test.enabled()) and not local_test.is_loopback_url(origin))):
            raise ValueError('invalid_development_origin')
        return cls(origin, _development_prefix(origin))

    @classmethod
    def offline(cls):
        """Use a separate non-routable context when development is offline."""
        return cls(OFFLINE_ORIGIN, _development_prefix(OFFLINE_ORIGIN))

    @property
    def network_allowed(self):
        return self.origin != OFFLINE_ORIGIN

    def table(self, logical_name):
        if not isinstance(logical_name, str) or logical_name not in NETWORK_TABLES:
            raise ValueError('invalid_leaderboard_table')
        return self.prefix + logical_name

    def quoted(self, logical_name):
        return '"' + self.table(logical_name) + '"'


_active_lock = threading.Lock()
_active_namespace = None


def active_namespace():
    """Return the fixed process context, defaulting to historical Store names."""
    with _active_lock:
        return _active_namespace or LeaderboardNamespace.production()


def activate(namespace):
    """Bind this process once; a different origin requires a fresh process.

    No module activates this context yet. Callers must validate the selected
    runtime origin and complete all required isolation before invoking it.
    """
    if type(namespace) is not LeaderboardNamespace:
        raise ValueError('invalid_leaderboard_namespace')
    if namespace.origin is not None and getattr(sys, 'frozen', False):
        raise ValueError('local_namespace_forbidden_in_frozen_build')
    if namespace.origin is not None and namespace.network_allowed and local_test.enabled() and not local_test.is_loopback_url(namespace.origin):
        raise ValueError('invalid_development_origin')
    global _active_namespace
    with _active_lock:
        if _active_namespace is not None and _active_namespace != namespace:
            raise ValueError('leaderboard_namespace_already_active')
        _active_namespace = namespace
        return namespace


def _registered_dev_namespaces(db):
    if not isinstance(db, sqlite3.Connection):
        raise ValueError('invalid_leaderboard_connection')
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_REGISTRY_TABLE,)).fetchone()
    if not exists:
        return ()
    try:
        rows = db.execute('SELECT origin,prefix,format_version FROM "' + _REGISTRY_TABLE + '" ORDER BY origin').fetchall()
        result = []
        seen_origins, seen_prefixes = set(), set()
        for origin, prefix, version in rows:
            if (type(version) is not int or version != REGISTRY_FORMAT_VERSION or
                    not isinstance(origin, str) or not isinstance(prefix, str) or
                    origin in seen_origins or prefix in seen_prefixes):
                raise ValueError('invalid_namespace_registry')
            try:
                namespace = LeaderboardNamespace(origin, prefix)
            except (TypeError, ValueError) as exc:
                raise ValueError('invalid_namespace_registry') from exc
            if namespace.origin is None:
                raise ValueError('invalid_namespace_registry')
            seen_origins.add(origin)
            seen_prefixes.add(prefix)
            result.append(namespace)
        return tuple(result)
    except sqlite3.Error as exc:
        raise ValueError('invalid_namespace_registry') from exc


def _check_unknown_active_matches(db, namespaces):
    """Refuse unknown/corrupt scoped match state without changing it."""
    known = {namespace.prefix for namespace in namespaces}
    scoped = {'tracker_character_match_state': ('active_character_id', 'last_no_result_character_id'),
              'leaderboard_event_state': ('active_match', 'last_no_result')}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if not isinstance(name, str) or not name.startswith('dev_'):
            continue
        base = next((item for item in scoped if name.endswith('_' + item)), None)
        if base is None:
            continue
        match = re.fullmatch(r'dev_[0-9a-f]{64}_' + base, name)
        if not match:
            raise ValueError('invalid_scoped_match_state')
        prefix = name[:-len(base)]
        if prefix in known:
            continue
        # The regular expression above permits only identifier-safe names.
        quoted = '"' + name + '"'
        try:
            if not db.execute('SELECT 1 FROM ' + quoted + ' LIMIT 1').fetchone():
                continue
            columns = {row[1] for row in db.execute('PRAGMA table_info(' + quoted + ')')}
            active, correction = scoped[base]
            if active not in columns or correction not in columns:
                raise ValueError('invalid_scoped_match_state')
            if db.execute('SELECT 1 FROM ' + quoted + ' WHERE ' + active + ' IS NOT NULL OR ' +
                          correction + ' IS NOT NULL LIMIT 1').fetchone():
                raise ValueError('unknown_pending_match_origin')
        except sqlite3.Error as exc:
            raise ValueError('invalid_scoped_match_state') from exc


def registered_namespaces(db):
    """Enumerate verified local origins plus the implicit historical origin."""
    namespaces = _registered_dev_namespaces(db)
    _check_unknown_active_matches(db, namespaces)
    return (LeaderboardNamespace.production(), *namespaces)


def register_namespace(db, namespace):
    """Atomically register local provenance within the caller's transaction."""
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if type(namespace) is not LeaderboardNamespace:
        raise ValueError('invalid_leaderboard_namespace')
    if namespace.origin is None:
        return False
    if getattr(sys, 'frozen', False):
        raise ValueError('local_namespace_forbidden_in_frozen_build')
    namespaces = _registered_dev_namespaces(db)
    _check_unknown_active_matches(db, namespaces)
    for existing in namespaces:
        if existing == namespace:
            return False
        if existing.origin == namespace.origin or existing.prefix == namespace.prefix:
            raise ValueError('namespace_registry_conflict')
    try:
        db.execute('CREATE TABLE IF NOT EXISTS "' + _REGISTRY_TABLE + '" '
                   '(origin TEXT PRIMARY KEY, prefix TEXT NOT NULL UNIQUE, format_version INTEGER NOT NULL)')
        db.execute('INSERT INTO "' + _REGISTRY_TABLE + '" (origin,prefix,format_version) VALUES (?,?,?)',
                   (namespace.origin, namespace.prefix, REGISTRY_FORMAT_VERSION))
    except sqlite3.Error as exc:
        raise ValueError('invalid_namespace_registry') from exc
    return True
