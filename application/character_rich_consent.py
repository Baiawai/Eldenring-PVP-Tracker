"""Explicit, per-character permission for the enriched game profile.

Missing, malformed or unreadable decisions never authorize transmission. A
revocation keeps its encrypted generation token until the server confirms it.
"""
import secrets
import sqlite3

from application import character_consent
from application.leaderboard_namespaces import LeaderboardNamespace

VERSION = 'enriched-profile-1'


def _namespace(namespace):
    namespace = LeaderboardNamespace.production() if namespace is None else namespace
    if not isinstance(namespace, LeaderboardNamespace):
        raise ValueError('invalid_leaderboard_namespace')
    return namespace


def _ranking_allowed(db, ident, namespace):
    # Preserve the legacy call contract; a development namespace must always
    # supply its own separate per-character decision.
    if namespace.origin is None:
        return character_consent.allowed(db, ident)
    return character_consent.allowed(db, ident, namespace=namespace)


def _exists(db, namespace=None):
    namespace = _namespace(namespace)
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                           (namespace.table('character_rich_consent'),)).fetchone())


def _schema(db, namespace=None):
    namespace = _namespace(namespace)
    db.execute('CREATE TABLE IF NOT EXISTS ' + namespace.quoted('character_rich_consent') + ' ('
               'character_id TEXT PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)), '
               'version TEXT NOT NULL, server TEXT, installation TEXT, token BLOB, '
               'delete_pending INTEGER NOT NULL DEFAULT 0 CHECK(delete_pending IN (0,1)))')


def decision(db, character_id, *, namespace=None):
    """Return UI-safe state without the secret token or account identity."""
    ident = character_consent._character_id(character_id)
    namespace = _namespace(namespace)
    if not _exists(db, namespace):
        return {'allowed': False, 'decided': False, 'delete_pending': False}
    row = db.execute('SELECT allowed,version,delete_pending FROM ' + namespace.quoted('character_rich_consent') + ' WHERE character_id=?', (ident,)).fetchone()
    if not row:
        return {'allowed': False, 'decided': False, 'delete_pending': False}
    return {'allowed': row[0] == 1 and row[1] == VERSION and row[2] == 0,
            'decided': True, 'delete_pending': row[2] == 1}


def allowed(db, character_id, server, installation, *, namespace=None):
    """Require the same active origin and installation used for consent."""
    try:
        ident = character_consent._character_id(character_id)
        namespace = _namespace(namespace)
        if namespace.origin is not None and namespace.origin != server:
            return False
        if not _exists(db, namespace):
            return False
        row = db.execute('SELECT allowed,version,server,installation,token,delete_pending '
                         'FROM ' + namespace.quoted('character_rich_consent') + ' WHERE character_id=?', (ident,)).fetchone()
        return bool(row and row[0] == 1 and row[1] == VERSION and row[2] == server and
                    row[3] == installation and row[4] and row[5] == 0)
    except (sqlite3.Error, ValueError, TypeError):
        return False


def set_decision(db, character_id, consent, server=None, installation=None, *, encrypt=None, namespace=None):
    character_consent._write(db)
    namespace = _namespace(namespace)
    ident = character_consent._character_id(character_id)
    if type(consent) is not bool:
        raise ValueError('invalid_character_consent')
    if not character_consent._exists(db, 'tracker_characters') or not db.execute(
            'SELECT 1 FROM tracker_characters WHERE id=?', (ident,)).fetchone():
        raise ValueError('unknown_character')
    _schema(db, namespace)
    table = namespace.quoted('character_rich_consent')
    row = db.execute('SELECT allowed,server,installation,token,delete_pending FROM ' + table + ' WHERE character_id=?', (ident,)).fetchone()
    if consent:
        if row and row[4]:
            raise ValueError('rich_deletion_pending')
        if not _ranking_allowed(db, ident, namespace):
            raise ValueError('character_consent_required')
        if not isinstance(server, str) or not server or not isinstance(installation, str) or not installation:
            raise ValueError('rich_account_required')
        if namespace.origin is not None and namespace.origin != server:
            raise ValueError('rich_server_changed')
        if row and row[0] == 1:
            if row[1] != server or row[2] != installation or not row[3]:
                raise ValueError('rich_server_changed')
            return
        if encrypt is None:
            from application.secur import encrypt_value
            encrypt = encrypt_value
        token = encrypt(secrets.token_hex(32))
        if not isinstance(token, (str, bytes)) or not token:
            raise ValueError('rich_token_unavailable')
        db.execute('INSERT OR REPLACE INTO ' + table + ' '
                   '(character_id,allowed,version,server,installation,token,delete_pending) VALUES(?,1,?,?,?,?,0)',
                   (ident, VERSION, server, installation, token))
    elif row and row[0] == 1:
        db.execute('UPDATE ' + table + ' SET allowed=0,delete_pending=1 WHERE character_id=?', (ident,))
    elif not row:
        db.execute('INSERT INTO ' + table + '(character_id,allowed,version) VALUES(?,0,?)', (ident, VERSION))


def pending_deletions(db, *, namespace=None):
    namespace = _namespace(namespace)
    if not _exists(db, namespace):
        return []
    return db.execute('SELECT character_id,server,installation,token FROM ' + namespace.quoted('character_rich_consent') + ' '
                      'WHERE delete_pending=1 ORDER BY character_id').fetchall()


def acknowledge_deletion(db, character_id, server, installation, *, namespace=None):
    character_consent._write(db)
    namespace = _namespace(namespace)
    ident = character_consent._character_id(character_id)
    if namespace.origin is not None and namespace.origin != server:
        raise ValueError('rich_server_changed')
    if _exists(db, namespace):
        db.execute('UPDATE ' + namespace.quoted('character_rich_consent') + ' SET delete_pending=0,server=NULL,installation=NULL,token=NULL '
                   'WHERE character_id=? AND allowed=0 AND delete_pending=1 AND server=? AND installation=?',
                   (ident, server, installation))
