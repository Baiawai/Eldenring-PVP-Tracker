"""Durable, origin-scoped consent handshakes for Steam observations.

No network operation occurs here without an explicitly supplied transport.
Revocations are queued inside the same SQLite transaction as the local change;
grants are derived from current tokens and acknowledged separately.
"""
import hashlib
import re
import sqlite3
import uuid

from application.leaderboard_namespaces import LeaderboardNamespace


_UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
_UNSPECIFIED = object()


def _uuid(value):
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def _key(namespace):
    # Production keeps historical, unprefixed database tables. Use an
    # explicit key for this protocol rather than conflating it with a local
    # development origin. No transport is enabled by this helper.
    if not isinstance(namespace, LeaderboardNamespace) or not namespace.network_allowed:
        return None
    if namespace == LeaderboardNamespace.production():
        return 'store:production'
    origin, prefix = getattr(namespace, 'origin', None), getattr(namespace, 'prefix', None)
    return prefix if isinstance(origin, str) and origin and isinstance(prefix, str) and prefix else None


def _origin(namespace):
    if isinstance(namespace, LeaderboardNamespace) and namespace == LeaderboardNamespace.production():
        return 'https://eldenringpvp.com'
    return getattr(namespace, 'origin', None)


def _prefix(schema):
    if not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema):
        raise ValueError('invalid_observation_schema')
    return '"' + schema + '".'


def _schema(db, schema='main'):
    prefix = _prefix(schema)
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_authorizations ('
               'namespace TEXT NOT NULL, owner TEXT NOT NULL, token TEXT NOT NULL, '
               'PRIMARY KEY(namespace,owner))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_consent_revocations ('
               'id INTEGER PRIMARY KEY AUTOINCREMENT, namespace TEXT NOT NULL, installation TEXT NOT NULL, '
               'action TEXT NOT NULL, global_epoch TEXT NOT NULL, character_id TEXT NOT NULL DEFAULT \'\', '
               'character_epoch TEXT NOT NULL DEFAULT \'\', '
               'UNIQUE(namespace,installation,action,global_epoch,character_id,character_epoch))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_consent_grants ('
               'namespace TEXT NOT NULL, installation TEXT NOT NULL, owner TEXT NOT NULL, '
               'global_epoch TEXT NOT NULL, character_epoch TEXT NOT NULL DEFAULT \'\', '
               'PRIMARY KEY(namespace,installation,owner,global_epoch,character_epoch))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_consent_attempts ('
               'namespace TEXT NOT NULL, installation TEXT NOT NULL, owner TEXT NOT NULL, '
               'global_epoch TEXT NOT NULL, character_epoch TEXT NOT NULL DEFAULT \'\', '
               'PRIMARY KEY(namespace,installation,owner,global_epoch,character_epoch))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_global_withdrawal ('
               'namespace TEXT PRIMARY KEY, pending INTEGER NOT NULL CHECK(pending=1))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_publication_consent ('
               'namespace TEXT NOT NULL, owner TEXT NOT NULL, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)), '
               'PRIMARY KEY(namespace,owner))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + prefix + 'steam_observation_reconnect_needed ('
               'namespace TEXT NOT NULL, installation TEXT NOT NULL, PRIMARY KEY(namespace,installation))')


def publication_allowed(db, namespace, owner, *, schema='main'):
    """An absent or unreadable separate publication decision is a refusal."""
    key = _key(namespace)
    if not key or not _uuid(owner) or not isinstance(db, sqlite3.Connection):
        return False
    try:
        prefix = _prefix(schema)
        if not db.execute('SELECT 1 FROM ' + prefix + "sqlite_master WHERE type='table' AND name='steam_observation_publication_consent'").fetchone():
            return False
        row = db.execute('SELECT allowed FROM ' + prefix + 'steam_observation_publication_consent WHERE namespace=? AND owner=?', (key, owner)).fetchone()
        return bool(row and type(row[0]) is int and row[0] == 1)
    except (sqlite3.Error, ValueError, TypeError):
        return False


def publication_decision(db, namespace, owner, *, current_installation=_UNSPECIFIED):
    """Return the separate, fail-closed local choice and pending withdrawal."""
    key = _key(namespace)
    if not key or not _uuid(owner) or not isinstance(db, sqlite3.Connection):
        raise ValueError('invalid_observation_publication_consent')
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    row = (db.execute('SELECT allowed FROM steam_observation_publication_consent WHERE namespace=? AND owner=?',
                      (key, owner)).fetchone() if 'steam_observation_publication_consent' in tables else None)
    if row and (type(row[0]) is not int or row[0] not in (0, 1)):
        raise ValueError('invalid_observation_publication_consent')
    pending = bool(('steam_observation_consent_revocations' in tables and db.execute(
        'SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? AND (character_id=? OR action=?) LIMIT 1',
        (key, owner, 'revoke_global')).fetchone()) or ('steam_observation_global_withdrawal' in tables and db.execute(
            'SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone()))
    result = {'allowed': bool(row and row[0] == 1), 'decided': row is not None, 'delete_pending': pending}
    if current_installation is not _UNSPECIFIED:
        installations = ({value[0] for value in db.execute(
            'SELECT DISTINCT installation FROM steam_observation_consent_revocations '
            'WHERE namespace=? AND (character_id=? OR action=?)', (key, owner, 'revoke_global'))}
            if 'steam_observation_consent_revocations' in tables else set())
        failed = ({value[0] for value in db.execute('SELECT installation FROM steam_observation_reconnect_needed WHERE namespace=?', (key,))}
                  if 'steam_observation_reconnect_needed' in tables else set())
        result['reconnect_required'] = bool(installations and
            (not _uuid(current_installation) or any(value != current_installation or value in failed for value in installations)))
    return result


def pending_installations(db, namespace):
    """List installation IDs whose revocations must not be discarded."""
    key = _key(namespace)
    if not key or not isinstance(db, sqlite3.Connection):
        raise ValueError('invalid_observation_authorization')
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_consent_revocations'").fetchone()
    if not exists:
        return frozenset()
    values = {row[0] for row in db.execute('SELECT DISTINCT installation FROM steam_observation_consent_revocations WHERE namespace=?', (key,))}
    if not all(_uuid(value) for value in values):
        raise ValueError('invalid_observation_installation')
    return frozenset(values)


def set_publication_consent(db, namespace, owner, enabled):
    """Record only an explicit publication choice in the caller's transaction."""
    key = _key(namespace)
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not key or not _uuid(owner) or type(enabled) is not bool:
        raise ValueError('invalid_observation_publication_consent')
    _schema(db)
    prior = publication_allowed(db, namespace, owner)
    if enabled and not prior:
        if (db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone() or
                db.execute('SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? LIMIT 1', (key,)).fetchone()):
            raise ValueError('observation_withdrawal_pending')
        ensure_initial_epochs(db, namespace, owner)
        rotate_authorization(db, namespace, owner)
    elif not enabled and prior:
        rotate_authorization(db, namespace, owner)
    db.execute('INSERT INTO steam_observation_publication_consent(namespace,owner,allowed) VALUES(?,?,?) '
               'ON CONFLICT(namespace,owner) DO UPDATE SET allowed=excluded.allowed', (key, owner, int(enabled)))


def rotate_authorization(db, namespace, owner, *, schema='main', settings_schema='main'):
    """Revoke the old epoch and create a fresh one in the caller's transaction.

    This function records no permission by itself. Its caller must change and
    recheck the separate local consent decision in the same transaction.
    """
    key = _key(namespace)
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not key or not (owner == '*' or _uuid(owner)):
        raise ValueError('invalid_observation_authorization')
    prefix = _prefix(schema)
    _schema(db, schema)
    enqueue_rotation(db, namespace, owner, schema=schema, settings_schema=settings_schema)
    epoch = str(uuid.uuid4())
    db.execute('INSERT OR REPLACE INTO ' + prefix + 'steam_observation_authorizations(namespace,owner,token) VALUES(?,?,?)',
               (key, owner, epoch))
    return epoch


def ensure_initial_epochs(db, namespace, owner):
    """Create missing epochs within a transaction after separate consent checks.

    Existing epochs are never replaced: changes to permissions require
    ``rotate_authorization`` so any possibly transmitted grant is revoked.
    """
    key = _key(namespace)
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not key or not _uuid(owner):
        raise ValueError('invalid_observation_authorization')
    _schema(db)
    if db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone():
        raise ValueError('observation_withdrawal_pending')
    for identity in ('*', owner):
        row = db.execute('SELECT token FROM steam_observation_authorizations WHERE namespace=? AND owner=?',
                         (key, identity)).fetchone()
        if row and not _uuid(row[0]):
            raise ValueError('invalid_observation_epoch')
        if not row:
            for table in ('steam_observation_consent_grants', 'steam_observation_consent_attempts'):
                query = 'SELECT 1 FROM ' + table + ' WHERE namespace=?'
                params = (key,)
                if identity != '*':
                    query += ' AND owner=?'
                    params += (owner,)
                if db.execute(query + ' LIMIT 1', params).fetchone():
                    raise ValueError('missing_observation_epoch')
            db.execute('INSERT INTO steam_observation_authorizations(namespace,owner,token) VALUES(?,?,?)',
                       (key, identity, str(uuid.uuid4())))
    rows = dict(db.execute('SELECT owner,token FROM steam_observation_authorizations WHERE namespace=? AND owner IN (?,?)',
                           (key, '*', owner)))
    return rows['*'], rows[owner]


def provenance_key(namespace, installation, owner, epochs):
    """Bind captured evidence to one origin, installation, character and epoch."""
    origin = _origin(namespace)
    if (not _key(namespace) or not isinstance(origin, str) or not origin
            or not _uuid(installation) or not _uuid(owner) or not isinstance(epochs, tuple)
            or len(epochs) != 2 or not all(_uuid(epoch) for epoch in epochs)):
        raise ValueError('invalid_observation_provenance')
    value = '\0'.join(('steam-observation-v1', origin, installation, owner, *epochs))
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def begin_global_withdrawal(db, namespace):
    """Durably stage revocation in the user database before settings change.

    The caller must commit this transaction before changing any separate
    settings database. A pending marker blocks capture and new grants until
    recovery has verified that participation was actually disabled.
    """
    key = _key(namespace)
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not key:
        raise ValueError('invalid_observation_authorization')
    _schema(db)
    if db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone():
        return
    rotate_authorization(db, namespace, '*')
    db.execute('UPDATE steam_observation_publication_consent SET allowed=0 WHERE namespace=?', (key,))
    db.execute('INSERT INTO steam_observation_global_withdrawal(namespace,pending) VALUES(?,1)', (key,))


def finish_global_withdrawal(db, namespace, *, participation_disabled):
    """Clear the marker only after the caller re-read a disabled setting."""
    key = _key(namespace)
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if not key or participation_disabled is not True:
        raise ValueError('observation_withdrawal_not_confirmed')
    _schema(db)
    db.execute('DELETE FROM steam_observation_global_withdrawal WHERE namespace=?', (key,))


def enqueue_rotation(db, namespace, owner, *, schema='main', settings_schema='main'):
    """Record an old grant's revocation before its token is replaced, atomically."""
    key = _key(namespace)
    if not key or not isinstance(owner, str) or not (owner == '*' or _uuid(owner)):
        return
    if not db.in_transaction:
        raise ValueError('write_transaction_required')
    prefix = _prefix(schema)
    _prefix(settings_schema)
    _schema(db, schema)
    if not db.execute("SELECT 1 FROM " + prefix + "sqlite_master WHERE type='table' AND name='steam_observation_authorizations'").fetchone():
        return
    tokens = dict(db.execute('SELECT owner,token FROM ' + prefix + 'steam_observation_authorizations WHERE namespace=? AND owner IN (?,?)',
                             (key, '*', owner)))
    global_epoch = tokens.get('*')
    character_epoch = tokens.get(owner) if owner != '*' else ''
    if global_epoch is not None and not _uuid(global_epoch):
        raise ValueError('invalid_observation_epoch')
    if global_epoch is None:
        for table in ('steam_observation_consent_grants', 'steam_observation_consent_attempts'):
            if db.execute('SELECT 1 FROM ' + prefix + table + ' WHERE namespace=? LIMIT 1', (key,)).fetchone():
                raise ValueError('missing_observation_epoch')
        return
    if owner != '*' and character_epoch is not None and not _uuid(character_epoch):
        raise ValueError('invalid_observation_epoch')
    if owner != '*' and character_epoch is None:
        for table in ('steam_observation_consent_grants', 'steam_observation_consent_attempts'):
            if db.execute('SELECT 1 FROM ' + prefix + table + ' WHERE namespace=? AND owner=? LIMIT 1', (key, owner)).fetchone():
                raise ValueError('missing_observation_epoch')
        return
    action = 'revoke_global' if owner == '*' else 'revoke_character'
    character_id = '' if owner == '*' else owner
    # Keep a withdrawal for every installation that acknowledged this exact
    # grant. If settings have temporarily lost their server binding, do not
    # silently forget the old installation's pending withdrawal.
    if owner == '*':
        existing = db.execute('SELECT installation FROM ' + prefix + 'steam_observation_consent_grants WHERE namespace=? AND global_epoch=? '
                              'UNION SELECT installation FROM ' + prefix + 'steam_observation_consent_attempts WHERE namespace=? AND global_epoch=?',
                              (key, global_epoch, key, global_epoch)).fetchall()
    else:
        existing = db.execute('SELECT installation FROM ' + prefix + 'steam_observation_consent_grants WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=? '
                              'UNION SELECT installation FROM ' + prefix + 'steam_observation_consent_attempts WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=?',
                              (key, owner, global_epoch, character_epoch, key, owner, global_epoch, character_epoch)).fetchall()
    if any(not _uuid(value[0]) for value in existing):
        raise ValueError('invalid_observation_installation')
    installations = {value[0] for value in existing}
    for installation in installations:
        db.execute('INSERT OR IGNORE INTO ' + prefix + 'steam_observation_consent_revocations(namespace,installation,action,global_epoch,character_id,character_epoch) VALUES(?,?,?,?,?,?)',
                   (key, installation, action, global_epoch, character_id, character_epoch))
    if owner == '*':
        db.execute('DELETE FROM ' + prefix + 'steam_observation_consent_grants WHERE namespace=? AND global_epoch=?', (key, global_epoch))
        db.execute('DELETE FROM ' + prefix + 'steam_observation_consent_attempts WHERE namespace=? AND global_epoch=?', (key, global_epoch))
    else:
        db.execute('DELETE FROM ' + prefix + 'steam_observation_consent_grants WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=?',
                   (key, owner, global_epoch, character_epoch))
        db.execute('DELETE FROM ' + prefix + 'steam_observation_consent_attempts WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=?',
                   (key, owner, global_epoch, character_epoch))


def _payload(action, global_epoch, owner='', character_epoch=''):
    result = {'action': action, 'global_epoch': global_epoch}
    if owner:
        result.update(character_id=owner, character_epoch=character_epoch)
    return result


def _send(send, payload):
    result = send({'observation_consent': payload})
    if not isinstance(result, dict) or result.get('observation_consent_supported') is not True or result.get('observation_consent') != payload:
        raise ValueError('invalid_observation_consent_acknowledgement')


def drain_revocations(db, namespace, installation, send, *, limit=32):
    """Send pending revocations first; retain unacknowledged items across restarts."""
    key = _key(namespace)
    if not key or not _uuid(installation):
        return False
    _schema(db)
    rows = db.execute('SELECT id,action,global_epoch,character_id,character_epoch FROM steam_observation_consent_revocations '
                      'WHERE namespace=? AND installation=? ORDER BY id LIMIT ?', (key, installation, limit)).fetchall()
    for row_id, action, global_epoch, owner, character_epoch in rows:
        if action not in ('revoke_global', 'revoke_character') or not _uuid(global_epoch) or (action == 'revoke_character' and (not _uuid(owner) or not _uuid(character_epoch))) or (action == 'revoke_global' and (owner or character_epoch)):
            raise ValueError('invalid_observation_revocation')
        try:
            _send(send, _payload(action, global_epoch, owner, character_epoch))
        except Exception as error:
            if getattr(error, 'code', None) in (401, 403):
                with db:
                    db.execute('INSERT OR IGNORE INTO steam_observation_reconnect_needed(namespace,installation) VALUES(?,?)',
                               (key, installation))
            raise
        with db:
            db.execute('DELETE FROM steam_observation_consent_revocations WHERE id=? AND namespace=? AND installation=?',
                       (row_id, key, installation))
            db.execute('DELETE FROM steam_observation_reconnect_needed WHERE namespace=? AND installation=?', (key, installation))
    return not db.execute('SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? AND installation=? LIMIT 1',
                          (key, installation)).fetchone()


def _reserve_or_ack(db, key, installation, owner, global_epoch, character_epoch, allowed, *, acknowledge=False):
    """Atomically compare epochs to rotation and reserve or confirm a grant."""
    if db.in_transaction:
        raise ValueError('unexpected_open_transaction')
    db.execute('BEGIN IMMEDIATE')
    try:
        current = dict(db.execute('SELECT owner,token FROM steam_observation_authorizations WHERE namespace=? AND owner IN (?,?)',
                                  (key, '*', owner)))
        if (not allowed() or current.get('*') != global_epoch or
                (owner != '*' and current.get(owner) != character_epoch) or
                db.execute('SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? LIMIT 1',
                           (key,)).fetchone() or
                db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone()):
            db.rollback()
            return False
        table = 'steam_observation_consent_grants' if acknowledge else 'steam_observation_consent_attempts'
        db.execute('INSERT OR IGNORE INTO ' + table + '(namespace,installation,owner,global_epoch,character_epoch) VALUES(?,?,?,?,?)',
                   (key, installation, owner, global_epoch, character_epoch))
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise


def prepare_grants(db, namespace, installation, owners, send, allowed, *, limit=16):
    """Acknowledge current grants only while the caller's consent remains valid."""
    key = _key(namespace)
    if not key or not _uuid(installation) or not allowed():
        return False
    if db.in_transaction:
        raise ValueError('unexpected_open_transaction')
    _schema(db)
    if (db.execute('SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? LIMIT 1', (key,)).fetchone() or
            db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone()):
        return False
    owners = {owner for owner in owners if _uuid(owner) and publication_allowed(db, namespace, owner)}
    if not owners:
        return False
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_authorizations'").fetchone():
        return False
    rows = dict(db.execute('SELECT owner,token FROM steam_observation_authorizations WHERE namespace=?', (key,)))
    global_epoch = rows.get('*')
    if not _uuid(global_epoch):
        return False
    entries = [('*', '')]
    for owner in sorted(owner for owner in owners if _uuid(owner)):
        character_epoch = rows.get(owner)
        if not _uuid(character_epoch):
            continue
        if db.execute('SELECT 1 FROM steam_observation_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                      (key, installation, owner, global_epoch, character_epoch)).fetchone():
            continue
        entries.append((owner, character_epoch))
        if len(entries) > limit:
            break
    changed = False
    for owner, character_epoch in entries:
        if not allowed():
            return changed
        if db.execute('SELECT 1 FROM steam_observation_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                      (key, installation, owner, global_epoch, character_epoch)).fetchone():
            continue
        action = 'grant_global' if owner == '*' else 'grant_character'
        # A request may reach the server even when its response is lost.
        # Persist its target before sending, so a later consent rotation can
        # revoke that epoch even after the local settings lose their binding.
        def consent_still_allowed():
            return allowed() and (any(publication_allowed(db, namespace, ident) for ident in owners)
                                  if owner == '*' else publication_allowed(db, namespace, owner))
        if not _reserve_or_ack(db, key, installation, owner, global_epoch, character_epoch, consent_still_allowed):
            return changed
        _send(send, _payload(action, global_epoch, '' if owner == '*' else owner, character_epoch))
        # A concurrent local withdrawal must never be acknowledged as active.
        if not _reserve_or_ack(db, key, installation, owner, global_epoch, character_epoch,
                               consent_still_allowed, acknowledge=True):
            return changed
        changed = True
    return changed


def acknowledged(db, namespace, installation, owners):
    """Snapshot exactly the current fully acknowledged tokens for allowed owners."""
    key = _key(namespace)
    if not key or not _uuid(installation):
        return {}
    _schema(db)
    if (db.execute('SELECT 1 FROM steam_observation_consent_revocations WHERE namespace=? LIMIT 1', (key,)).fetchone() or
            db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone()):
        return {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_authorizations'").fetchone():
        return {}
    tokens = dict(db.execute('SELECT owner,token FROM steam_observation_authorizations WHERE namespace=?', (key,)))
    glob = tokens.get('*')
    if not _uuid(glob) or not db.execute('SELECT 1 FROM steam_observation_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?', (key, installation, '*', glob, '')).fetchone():
        return {}
    result = {}
    for owner in owners:
        token = tokens.get(owner)
        if _uuid(owner) and publication_allowed(db, namespace, owner) and _uuid(token) and db.execute('SELECT 1 FROM steam_observation_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                                                        (key, installation, owner, glob, token)).fetchone():
            result[owner] = (glob, token)
    return result
