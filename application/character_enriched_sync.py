"""Retry-safe orchestration for per-character enriched profile sharing.

Callers must hold the existing leaderboard lock across these operations and
all participation changes. This module does not create a worker or select a
network destination; the online leaderboard supplies its guarded transport.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from application import character_enriched_export, character_rich_consent


def _open(path, *, write=False):
    return sqlite3.connect(Path(path).resolve().as_uri() + ('?mode=rw' if write else '?mode=ro'),
                           uri=True, timeout=10)


def _decode_token(value, decrypt):
    decoded = decrypt(value)
    if isinstance(decoded, bytes):
        decoded = decoded.decode('ascii')
    return character_enriched_export._token(decoded)


def _encode_payload(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _stage(path, root, installation, ident, token, payload, *, encrypt, decrypt, namespace=None):
    """Atomically persist the generation, revision and encrypted retry payload."""
    generation = hashlib.sha256(token.encode('ascii')).hexdigest()
    namespace = character_rich_consent._namespace(namespace)
    if namespace.origin is not None and namespace.origin != root:
        raise ValueError('rich_server_changed')
    table = namespace.quoted('character_rich_upload_state')
    canonical = _encode_payload(payload)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    with closing(_open(path, write=True)) as db:
        db.execute('BEGIN IMMEDIATE')
        if not (character_rich_consent._ranking_allowed(db, ident, namespace) and character_rich_consent.allowed(db, ident, root, installation, namespace=namespace)):
            raise ValueError('enriched_sharing_not_permitted')
        db.execute('CREATE TABLE IF NOT EXISTS ' + table + ' ('
                   'character_id TEXT PRIMARY KEY, generation TEXT NOT NULL, revision INTEGER NOT NULL, '
                   'pending_payload BLOB, pending_digest TEXT, confirmed_digest TEXT)')
        row = db.execute('SELECT generation,revision,pending_payload,pending_digest,confirmed_digest '
                         'FROM ' + table + ' WHERE character_id=?', (ident,)).fetchone()
        if row and row[0] != generation:
            if row[2] is not None:
                raise ValueError('previous_enriched_upload_pending')
            db.execute('DELETE FROM ' + table + ' WHERE character_id=?', (ident,))
            row = None
        if row is None:
            db.execute('INSERT INTO ' + table + '(character_id,generation,revision) VALUES(?,?,0)',
                       (ident, generation))
            row = (generation, 0, None, None, None)
        if row[2] is not None:
            raw = decrypt(row[2])
            text = raw.decode('utf-8') if isinstance(raw, bytes) else raw
            pending = json.loads(text)
            if (not isinstance(pending, dict) or pending.get('revision') != row[1] or
                    hashlib.sha256(_encode_payload({k: v for k, v in pending.items() if k != 'revision'}).encode('utf-8')).hexdigest() != row[3]):
                raise ValueError('invalid_enriched_queue')
            db.commit()
            return pending, row[3], digest
        if row[4] == digest:
            db.commit()
            return None, digest, digest
        if type(row[1]) is not int or not 0 <= row[1] < 2147483647:
            raise ValueError('enriched_revision_exhausted')
        pending = dict(payload, revision=row[1] + 1)
        encrypted = encrypt(_encode_payload(pending))
        if not isinstance(encrypted, (str, bytes)) or not encrypted:
            raise ValueError('enriched_queue_encryption_failed')
        db.execute('UPDATE ' + table + ' SET revision=?,pending_payload=?,pending_digest=? WHERE character_id=?',
                   (pending['revision'], encrypted, digest, ident))
        db.commit()
        return pending, digest, digest


def _acknowledge(path, ident, token, revision, digest, *, namespace=None):
    generation = hashlib.sha256(token.encode('ascii')).hexdigest()
    namespace = character_rich_consent._namespace(namespace)
    with closing(_open(path, write=True)) as db:
        db.execute('BEGIN IMMEDIATE')
        result = db.execute('UPDATE ' + namespace.quoted('character_rich_upload_state') + ' SET pending_payload=NULL,pending_digest=NULL,confirmed_digest=? '
                            'WHERE character_id=? AND generation=? AND revision=? AND pending_digest=? AND pending_payload IS NOT NULL',
                            (digest, ident, generation, revision, digest))
        if result.rowcount != 1:
            raise ValueError('invalid_enriched_queue')
        db.commit()


def has_pending(path, *, namespace=None):
    """Do not create a database just to check for unfinished withdrawals."""
    if not Path(path).is_file():
        raise FileNotFoundError('character_consent_database_unavailable')
    with closing(_open(path)) as db:
        return bool(character_rich_consent.pending_deletions(db, namespace=namespace))


def has_active(path, *, namespace=None):
    namespace = character_rich_consent._namespace(namespace)
    if not Path(path).is_file():
        return False
    with closing(_open(path)) as db:
        if not character_rich_consent._exists(db, namespace):
            return False
        return bool(db.execute('SELECT 1 FROM ' + namespace.quoted('character_rich_consent') + ' '
                               'WHERE allowed=1 AND delete_pending=0 AND version=? LIMIT 1',
                               (character_rich_consent.VERSION,)).fetchone())


def selected_active(path, *, namespace=None):
    namespace = character_rich_consent._namespace(namespace)
    if not Path(path).is_file():
        return None
    with closing(_open(path)) as db:
        if not character_rich_consent._exists(db, namespace):
            return None
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_selection'").fetchone():
            return None
        row = db.execute('SELECT s.selected_id FROM tracker_character_selection s '
                         'JOIN ' + namespace.quoted('character_rich_consent') + ' c ON c.character_id=s.selected_id '
                         'WHERE s.id=1 AND c.allowed=1 AND c.delete_pending=0 AND c.version=?',
                         (character_rich_consent.VERSION,)).fetchone()
        return row[0] if row else None


def withdraw_pending(path, root, installation, installation_token, *, send, decrypt, namespace=None):
    """Retry withdrawals for the bound installation before discarding credentials."""
    namespace = character_rich_consent._namespace(namespace)
    if namespace.origin is not None and namespace.origin != root:
        raise ValueError('rich_server_changed')
    with closing(_open(path)) as db:
        pending = character_rich_consent.pending_deletions(db, namespace=namespace)
    for ident, origin, owner, encrypted in pending:
        if origin != root or owner != installation or not encrypted:
            raise ValueError('enriched_withdrawal_origin_mismatch')
        consent_token = _decode_token(encrypted, decrypt)

        def still_pending():
            with closing(_open(path)) as db:
                return (ident, origin, owner, encrypted) in character_rich_consent.pending_deletions(db, namespace=namespace)

        character_enriched_export.withdraw(root, ident, consent_token,
            installation_token=installation_token, send=send, pending=still_pending)
        with closing(_open(path, write=True)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.acknowledge_deletion(db, ident, origin, owner, namespace=namespace)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('character_rich_upload_state'),)).fetchone():
                db.execute('DELETE FROM ' + namespace.quoted('character_rich_upload_state') + ' WHERE character_id=? AND generation=?',
                           (ident, hashlib.sha256(consent_token.encode('ascii')).hexdigest()))
            db.commit()


def publish(path, root, installation, installation_token, capabilities, *, send, decrypt, permitted, encrypt=None, namespace=None):
    """Upsert current snapshots only for separately authorized characters."""
    namespace = character_rich_consent._namespace(namespace)
    if namespace.origin is not None and namespace.origin != root:
        raise ValueError('rich_server_changed')
    if not isinstance(capabilities, list) or 'character_enriched_profile_v1' not in capabilities:
        return []
    if not callable(permitted) or permitted() is not True:
        return []
    if encrypt is None:
        from application.secur import encrypt_value
        encrypt = encrypt_value
    with closing(_open(path)) as db:
        if not character_rich_consent._exists(db, namespace):
            return []
        records = db.execute('SELECT character_id,token FROM ' + namespace.quoted('character_rich_consent') + ' '
                             'WHERE allowed=1 AND delete_pending=0 AND server=? AND installation=? '
                             'ORDER BY character_id', (root, installation)).fetchall()
    confirmed = []
    for ident, encrypted in records:
        def allowed():
            if permitted() is not True:
                return False
            with closing(_open(path)) as db:
                return (character_rich_consent._ranking_allowed(db, ident, namespace) and
                        character_rich_consent.allowed(db, ident, root, installation, namespace=namespace))

        if not allowed():
            continue
        consent_token = _decode_token(encrypted, decrypt)
        character_enriched_export.grant(root, ident, consent_token,
            installation_token=installation_token, send=send, permitted=allowed)
        with closing(_open(path)) as db:
            db.execute('BEGIN')
            payload = character_enriched_export.snapshot(db, ident, permitted=allowed)
        # Retry a persisted, previously sent snapshot before staging its newer
        # replacement. A lost acknowledgement cannot reuse a revision for
        # different content, and no old response may overwrite a newer PUT.
        for _ in range(2):
            staged, staged_digest, current_digest = _stage(path, root, installation, ident, consent_token,
                                                           payload, encrypt=encrypt, decrypt=decrypt, namespace=namespace)
            if staged is None:
                break
            character_enriched_export.upload_snapshot(root, ident, consent_token, staged,
                installation_token=installation_token, send=send, permitted=allowed)
            _acknowledge(path, ident, consent_token, staged['revision'], staged_digest, namespace=namespace)
            if staged_digest == current_digest:
                break
        confirmed.append(ident)
    return confirmed
