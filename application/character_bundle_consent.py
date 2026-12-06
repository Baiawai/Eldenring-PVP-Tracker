"""Installation binding for the sharing associated with ranking participation.

This marker does not itself permit uploads: ranking and publication gates
remain in force, scoped to the current server and installation.
"""
import sqlite3
import re

from application import character_consent
from application.leaderboard_namespaces import LeaderboardNamespace

VERSION = 'ranking-bundle-v1'


def _namespace(namespace):
    if namespace is None:
        return LeaderboardNamespace.production()
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _exists(db, namespace):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                           (namespace.table('leaderboard_character_bundle'),)).fetchone())


def decision(db, character_id, *, namespace=None):
    ident = character_consent._character_id(character_id)
    namespace = _namespace(namespace)
    if not _exists(db, namespace):
        return None
    row = db.execute('SELECT version,server,installation FROM ' +
                     namespace.quoted('leaderboard_character_bundle') +
                     ' WHERE character_id=?', (ident,)).fetchone()
    if not row or row[0] != VERSION or not isinstance(row[1], str) or not row[1]:
        return None
    if row[2] is not None and (not isinstance(row[2], str) or not row[2]):
        return None
    return {'version': row[0], 'server': row[1], 'installation': row[2]}


def record(db, character_id, server, installation=None, *, namespace=None):
    character_consent._write(db)
    ident = character_consent._character_id(character_id)
    namespace = _namespace(namespace)
    if not namespace.network_allowed or not isinstance(server, str) or not server:
        raise ValueError('not_configured')
    if namespace.origin is not None and namespace.origin != server:
        raise ValueError('server_changed')
    if installation is not None and (not isinstance(installation, str) or not installation):
        raise ValueError('invalid_installation')
    if not character_consent._exists(db, 'tracker_characters') or not db.execute(
            'SELECT 1 FROM tracker_characters WHERE id=?', (ident,)).fetchone():
        raise ValueError('unknown_character')
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('leaderboard_character_bundle') +
               ' (character_id TEXT PRIMARY KEY, version TEXT NOT NULL, server TEXT NOT NULL, installation TEXT)')
    db.execute('INSERT OR REPLACE INTO ' + namespace.quoted('leaderboard_character_bundle') +
               ' (character_id,version,server,installation) VALUES (?,?,?,?)',
               (ident, VERSION, server, installation))


def withdraw(db, character_id, *, namespace=None):
    character_consent._write(db)
    ident = character_consent._character_id(character_id)
    namespace = _namespace(namespace)
    if _exists(db, namespace):
        db.execute('DELETE FROM ' + namespace.quoted('leaderboard_character_bundle') +
                   ' WHERE character_id=?', (ident,))


def bind_installation(db, character_id, server, installation, *, namespace=None):
    """Bind an existing scope without transferring it to another identity."""
    character_consent._write(db)
    current = decision(db, character_id, namespace=namespace)
    if not current or current['server'] != server or not isinstance(installation, str) or not installation:
        raise ValueError('bundle_identity_changed')
    if current['installation'] not in (None, installation):
        raise ValueError('bundle_identity_changed')
    namespace = _namespace(namespace)
    db.execute('UPDATE ' + namespace.quoted('leaderboard_character_bundle') +
               ' SET installation=? WHERE character_id=? AND installation IS NULL',
               (installation, character_id))


def allows_identity(db, character_id, server, installation, *, namespace=None, schema='main',
                    retry_database_errors=False):
    """Keep old standalone grants compatible; scope bundle grants to their identity."""
    namespace = _namespace(namespace)
    if not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema):
        return False
    try:
        ident = character_consent._character_id(character_id)
        prefix = '"' + schema + '".'
        if not db.execute('SELECT 1 FROM ' + prefix +
                          "sqlite_master WHERE type='table' AND name=?",
                          (namespace.table('leaderboard_character_bundle'),)).fetchone():
            return True
        row = db.execute('SELECT version,server,installation FROM ' + prefix +
                         namespace.quoted('leaderboard_character_bundle') +
                         ' WHERE character_id=?', (ident,)).fetchone()
        if row is None:
            return True
        return bool(row[0] == VERSION and isinstance(installation, str) and installation and
                    row[1] == server and row[2] == installation)
    except sqlite3.Error:
        if retry_database_errors:
            raise
        return False
    except (TypeError, ValueError):
        return False
