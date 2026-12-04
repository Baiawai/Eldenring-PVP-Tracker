"""Durable, origin-scoped consent handshakes for optional observed game names.

No network operation occurs here without an explicitly supplied transport.
Revocations are queued inside the same SQLite transaction as the local change;
grants are derived from current tokens and acknowledged separately.
"""
import re


_UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')


def _uuid(value):
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def _key(namespace):
    origin, prefix = getattr(namespace, 'origin', None), getattr(namespace, 'prefix', None)
    return prefix if isinstance(origin, str) and origin and isinstance(prefix, str) and prefix else None


def _schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS steam_name_consent_revocations ('
               'id INTEGER PRIMARY KEY AUTOINCREMENT, namespace TEXT NOT NULL, installation TEXT NOT NULL, '
               'action TEXT NOT NULL, global_epoch TEXT NOT NULL, character_id TEXT NOT NULL DEFAULT \'\', '
               'character_epoch TEXT NOT NULL DEFAULT \'\', '
               'UNIQUE(namespace,installation,action,global_epoch,character_id,character_epoch))')
    db.execute('CREATE TABLE IF NOT EXISTS steam_name_consent_grants ('
               'namespace TEXT NOT NULL, installation TEXT NOT NULL, owner TEXT NOT NULL, '
               'global_epoch TEXT NOT NULL, character_epoch TEXT NOT NULL DEFAULT \'\', '
               'PRIMARY KEY(namespace,installation,owner,global_epoch,character_epoch))')


def enqueue_rotation(db, namespace, owner):
    """Record an old grant's revocation before its token is replaced, atomically."""
    key = _key(namespace)
    if not key or not isinstance(owner, str) or not (owner == '*' or _uuid(owner)):
        return
    if not db.in_transaction:
        raise ValueError('write_transaction_required')
    _schema(db)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_game_name_authorizations'").fetchone():
        return
    tokens = dict(db.execute('SELECT owner,token FROM steam_game_name_authorizations WHERE namespace=? AND owner IN (?,?)',
                             (key, '*', owner)))
    global_epoch = tokens.get('*')
    character_epoch = tokens.get(owner) if owner != '*' else ''
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('online_leaderboard'),)).fetchone():
        return
    row = db.execute('SELECT uuid,server_url FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
    if not _uuid(global_epoch):
        return
    if owner != '*' and not _uuid(character_epoch):
        return
    action = 'revoke_global' if owner == '*' else 'revoke_character'
    character_id = '' if owner == '*' else owner
    # Keep a withdrawal for every installation that acknowledged this exact
    # grant. If settings have temporarily lost their server binding, do not
    # silently forget the old installation's pending withdrawal.
    if owner == '*':
        existing = db.execute('SELECT DISTINCT installation FROM steam_name_consent_grants WHERE namespace=? AND global_epoch=?',
                              (key, global_epoch)).fetchall()
    else:
        existing = db.execute('SELECT DISTINCT installation FROM steam_name_consent_grants WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=?',
                              (key, owner, global_epoch, character_epoch)).fetchall()
    installations = {value[0] for value in existing if isinstance(value[0], str) and value[0]}
    if row and row[1] == namespace.origin and isinstance(row[0], str) and row[0]:
        # A grant could have reached the server even when its ACK was lost.
        installations.add(row[0])
    for installation in installations:
        db.execute('INSERT OR IGNORE INTO steam_name_consent_revocations(namespace,installation,action,global_epoch,character_id,character_epoch) VALUES(?,?,?,?,?,?)',
                   (key, installation, action, global_epoch, character_id, character_epoch))
    if owner == '*':
        db.execute('DELETE FROM steam_name_consent_grants WHERE namespace=? AND global_epoch=?', (key, global_epoch))
    else:
        db.execute('DELETE FROM steam_name_consent_grants WHERE namespace=? AND owner=? AND global_epoch=? AND character_epoch=?',
                   (key, owner, global_epoch, character_epoch))


def _payload(action, global_epoch, owner='', character_epoch=''):
    result = {'action': action, 'global_epoch': global_epoch}
    if owner:
        result.update(character_id=owner, character_epoch=character_epoch)
    return result


def _send(send, payload):
    result = send({'game_name_consent': payload})
    if not isinstance(result, dict) or result.get('game_names_supported') is not True or result.get('game_name_consent') != payload:
        raise ValueError('invalid_game_name_consent_acknowledgement')


def drain_revocations(db, namespace, installation, send, *, limit=32):
    """Send pending revocations first; retain unacknowledged items across restarts."""
    key = _key(namespace)
    if not key or not installation:
        return False
    _schema(db)
    rows = db.execute('SELECT id,action,global_epoch,character_id,character_epoch FROM steam_name_consent_revocations '
                      'WHERE namespace=? AND installation=? ORDER BY id LIMIT ?', (key, installation, limit)).fetchall()
    for row_id, action, global_epoch, owner, character_epoch in rows:
        if action not in ('revoke_global', 'revoke_character') or not _uuid(global_epoch) or (action == 'revoke_character' and (not _uuid(owner) or not _uuid(character_epoch))) or (action == 'revoke_global' and (owner or character_epoch)):
            raise ValueError('invalid_game_name_revocation')
        _send(send, _payload(action, global_epoch, owner, character_epoch))
        with db:
            db.execute('DELETE FROM steam_name_consent_revocations WHERE id=? AND namespace=? AND installation=?',
                       (row_id, key, installation))
    return not db.execute('SELECT 1 FROM steam_name_consent_revocations WHERE namespace=? AND installation=? LIMIT 1',
                          (key, installation)).fetchone()


def prepare_grants(db, namespace, installation, owners, send, allowed, *, limit=16):
    """Acknowledge current grants only while the caller's consent remains valid."""
    key = _key(namespace)
    if not key or not installation or not allowed():
        return False
    _schema(db)
    if db.execute('SELECT 1 FROM steam_name_consent_revocations WHERE namespace=? AND installation=? LIMIT 1', (key, installation)).fetchone():
        return False
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_game_name_authorizations'").fetchone():
        return False
    rows = dict(db.execute('SELECT owner,token FROM steam_game_name_authorizations WHERE namespace=?', (key,)))
    global_epoch = rows.get('*')
    if not _uuid(global_epoch):
        return False
    entries = [('*', '')]
    for owner in sorted(owner for owner in owners if _uuid(owner)):
        character_epoch = rows.get(owner)
        if not _uuid(character_epoch):
            continue
        if db.execute('SELECT 1 FROM steam_name_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                      (key, installation, owner, global_epoch, character_epoch)).fetchone():
            continue
        entries.append((owner, character_epoch))
        if len(entries) > limit:
            break
    changed = False
    for owner, character_epoch in entries:
        if not allowed():
            return changed
        if db.execute('SELECT 1 FROM steam_name_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                      (key, installation, owner, global_epoch, character_epoch)).fetchone():
            continue
        action = 'grant_global' if owner == '*' else 'grant_character'
        _send(send, _payload(action, global_epoch, '' if owner == '*' else owner, character_epoch))
        # A concurrent local withdrawal must never be acknowledged as active.
        if not allowed():
            return changed
        current = dict(db.execute('SELECT owner,token FROM steam_game_name_authorizations WHERE namespace=? AND owner IN (?,?)',
                                  (key, '*', owner)))
        if current.get('*') != global_epoch or (owner != '*' and current.get(owner) != character_epoch):
            return changed
        with db:
            db.execute('INSERT OR IGNORE INTO steam_name_consent_grants(namespace,installation,owner,global_epoch,character_epoch) VALUES(?,?,?,?,?)',
                       (key, installation, owner, global_epoch, character_epoch))
            changed = True
    return changed


def acknowledged(db, namespace, installation, owners):
    """Snapshot exactly the current fully acknowledged tokens for allowed owners."""
    key = _key(namespace)
    if not key or not installation:
        return {}
    _schema(db)
    if db.execute('SELECT 1 FROM steam_name_consent_revocations WHERE namespace=? AND installation=? LIMIT 1', (key, installation)).fetchone():
        return {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_game_name_authorizations'").fetchone():
        return {}
    tokens = dict(db.execute('SELECT owner,token FROM steam_game_name_authorizations WHERE namespace=?', (key,)))
    glob = tokens.get('*')
    if not _uuid(glob) or not db.execute('SELECT 1 FROM steam_name_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?', (key, installation, '*', glob, '')).fetchone():
        return {}
    result = {}
    for owner in owners:
        token = tokens.get(owner)
        if _uuid(owner) and _uuid(token) and db.execute('SELECT 1 FROM steam_name_consent_grants WHERE namespace=? AND installation=? AND owner=? AND global_epoch=? AND character_epoch=?',
                                                        (key, installation, owner, glob, token)).fetchone():
            result[owner] = (glob, token)
    return result
