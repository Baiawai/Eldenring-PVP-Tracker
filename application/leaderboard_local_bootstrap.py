"""Prepare origin-scoped local baselines; no runtime activation or network I/O.

The caller must hold the tracker/leaderboard locks and an immediate write
transaction on the shared character database. Production tables are never
written by these helpers. Encoding uses the existing protected data format.
"""
from __future__ import annotations

import sqlite3
import re
import uuid

from application import character_stats, leaderboard_characters
from application.leaderboard_namespaces import LeaderboardNamespace


def _validate(db, namespace, character_id):
    if not isinstance(db, sqlite3.Connection) or not db.in_transaction:
        raise ValueError('write_transaction_required')
    if type(namespace) is not LeaderboardNamespace or namespace.origin is None or not namespace.network_allowed:
        raise ValueError('local_namespace_required')
    try:
        parsed = uuid.UUID(character_id)
        if parsed.version != 4 or str(parsed) != character_id:
            raise ValueError
    except (TypeError, AttributeError, ValueError) as exc:
        raise ValueError('invalid_character') from exc
    return character_id


def _exists(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _require_no_active_match(db):
    """Do not freeze counters while any origin has an unfinished combat."""
    bases = {'tracker_character_match_state': 'active_character_id',
             'leaderboard_event_state': 'active_match'}
    tables = (row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    for name in tables:
        if name in bases:
            base = name
        else:
            match = re.fullmatch(r'dev_[0-9a-f]{64}_(tracker_character_match_state|leaderboard_event_state)', name)
            if not match:
                continue
            base = match.group(1)
        # Every accepted name consists solely of a fixed identifier or a
        # hash-derived prefix; it cannot contain quotes or SQL syntax.
        quoted = '"' + name + '"'
        columns = {row[1] for row in db.execute('PRAGMA table_info(' + quoted + ')')}
        if bases[base] not in columns:
            raise ValueError('ambiguous_match_state')
        if db.execute('SELECT 1 FROM ' + quoted + ' WHERE ' + bases[base] + ' IS NOT NULL LIMIT 1').fetchone():
            raise ValueError('active_match')


def _snapshot(db, namespace, character_id):
    required = ('tracker_characters', 'tracker_character_stats', namespace.table('tracker_character_match_state'))
    if any(not _exists(db, name) for name in required):
        raise ValueError('character_data_unavailable')
    if not db.execute('SELECT 1 FROM tracker_characters WHERE id=?', (character_id,)).fetchone():
        raise ValueError('unknown_character')
    _require_no_active_match(db)
    modes = [row[0] for row in db.execute('SELECT mode FROM tracker_character_stats WHERE character_id=?', (character_id,))]
    if len(modes) != len(character_stats.MODES) or set(modes) != set(character_stats.MODES):
        raise ValueError('invalid_character_statistics')
    return character_stats.snapshot(db, character_id)


def _encode(value, encoder):
    result = (encoder or leaderboard_characters._encode)(value)
    if not isinstance(result, (bytes, str)) or not result:
        raise ValueError('invalid_baseline_payload')
    return result


def _decode(value, decoder, import_id, character_id=None):
    payload = (decoder or leaderboard_characters._decode)(value)
    if (not isinstance(payload, dict) or payload.get('import_id') != import_id or
            not isinstance(payload.get('modes'), dict) or set(payload['modes']) != set(character_stats.MODES) or
            (character_id is not None and payload.get('character_id') != character_id)):
        raise ValueError('invalid_baseline_payload')
    try:
        parsed = uuid.UUID(import_id)
        if parsed.version != 4 or str(parsed) != import_id:
            raise ValueError
        for mode in character_stats.MODES:
            if character_stats._values(payload['modes'][mode]) != payload['modes'][mode]:
                raise ValueError
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError('invalid_baseline_payload') from exc
    return payload


def _protocol_schema(db, namespace):
    table = namespace.quoted('leaderboard_character_protocol')
    db.execute('CREATE TABLE IF NOT EXISTS ' + table + ' ('
               "id INTEGER PRIMARY KEY CHECK(id=1), legacy_character_id TEXT NOT NULL, "
               "phase TEXT NOT NULL CHECK(phase IN ('pending','adopted')), "
               'import_id TEXT NOT NULL, payload BLOB NOT NULL, server TEXT, installation TEXT)')


def stage_legacy(db, namespace, legacy_character_id, *, encode=None, decode=None):
    """Freeze the verified historical character for a new local protocol.

    The snapshot remains local and encrypted. Sending it still requires that
    character's separate local consent; other characters may use the existing
    deferred-adoption protocol without granting that consent. A pre-existing
    local outbox is rejected rather than guessing which events were counted.
    """
    ident = _validate(db, namespace, legacy_character_id)
    if not _exists(db, 'tracker_character_legacy_stats') or not _exists(db, 'tracker_character_selection'):
        raise ValueError('legacy_association_required')
    binding = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
    selection = db.execute('SELECT legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
    if (not binding or binding[0] != ident or not selection or selection[0] not in ('associated', 'none') or
            (selection[0] == 'associated' and selection[1] != ident) or
            (selection[0] == 'none' and selection[1] is not None)):
        raise ValueError('legacy_association_required')
    _protocol_schema(db, namespace)
    protocol = namespace.quoted('leaderboard_character_protocol')
    existing = db.execute('SELECT legacy_character_id,phase,import_id,payload,server,installation FROM ' + protocol + ' WHERE id=1').fetchone()
    if existing:
        if (existing[0] != ident or existing[1] not in ('pending', 'adopted') or
                (existing[4] is not None and existing[4] != namespace.origin) or
                ((existing[4] is None) != (existing[5] is None)) or
                (existing[1] == 'adopted' and (not existing[4] or not existing[5]))):
            raise ValueError('character_protocol_conflict')
        return _decode(existing[3], decode, existing[2])
    outbox_name = namespace.table('leaderboard_event_outbox')
    if _exists(db, outbox_name) and db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_event_outbox') + ' LIMIT 1').fetchone():
        raise ValueError('local_events_pending')
    payload = {'import_id': str(uuid.uuid4()), 'modes': _snapshot(db, namespace, ident)}
    db.execute('INSERT INTO ' + protocol + " (id,legacy_character_id,phase,import_id,payload) VALUES(1,?,'pending',?,?)",
               (ident, payload['import_id'], _encode(payload, encode)))
    return payload


def freeze_legacy_on_consent(db, namespace, character_id, *, encode=None, decode=None):
    """Replace a never-submitted draft at the first individual local opt-in.

    Caller holds the same transaction for the consent write. A bound import,
    acknowledged baseline, or previously attributed event must never be
    rebuilt: an earlier request may already have reached the server.
    """
    ident = _validate(db, namespace, character_id)
    protocol_name = namespace.table('leaderboard_character_protocol')
    if not _exists(db, protocol_name):
        raise ValueError('character_protocol_conflict')
    table = namespace.quoted('leaderboard_character_protocol')
    row = db.execute('SELECT legacy_character_id,phase,import_id,payload,server,installation FROM ' +
                     table + ' WHERE id=1').fetchone()
    if not row or row[0] != ident or row[1] not in ('pending', 'adopted'):
        raise ValueError('character_protocol_conflict')
    _decode(row[3], decode, row[2])
    consent_name = namespace.table('leaderboard_character_consent')
    if _exists(db, consent_name):
        consent = db.execute('SELECT allowed FROM ' + namespace.quoted('leaderboard_character_consent') +
                             ' WHERE character_id=?', (ident,)).fetchone()
        if consent and consent[0] not in (0, 1):
            raise ValueError('character_consent_conflict')
        if consent and consent[0] == 1:
            return False
    # After a first attempt, even a lost ACK makes its payload immutable.
    baseline_name = namespace.table('leaderboard_baseline_state')
    baseline = (_exists(db, baseline_name) and db.execute('SELECT server,installation,import_id,payload,complete FROM ' +
                namespace.quoted('leaderboard_baseline_state') + ' WHERE id=1').fetchone())
    if baseline and ((baseline[0], baseline[1], baseline[2], baseline[3]) !=
                     (row[4], row[5], row[2], row[3]) or baseline[0] != namespace.origin or
                     not baseline[1] or baseline[4] not in (0, 1)):
        raise ValueError('baseline_conflict')
    if row[1] == 'adopted' and (row[4] != namespace.origin or not row[5]):
        raise ValueError('character_protocol_conflict')
    if row[1] == 'adopted' or baseline:
        return False
    if row[4] is not None or row[5] is not None:
        raise ValueError('character_protocol_conflict')
    for name, column in (('leaderboard_character_legacy_events', None),
                         ('leaderboard_character_matches', 'character_id'),
                         ('leaderboard_character_events', 'character_id'),
                         ('leaderboard_character_submitted_matches', 'character_id')):
        if _exists(db, namespace.table(name)):
            where = '' if column is None else ' WHERE ' + column + '=?'
            if name == 'leaderboard_character_matches':
                # Tracking records unconsented local matches too, so their
                # corrections remain attributable. They created no outbox
                # event and are already represented by the new snapshot.
                where += ' AND consented IS NOT 0'
            if db.execute('SELECT 1 FROM ' + namespace.quoted(name) + where + ' LIMIT 1',
                          () if column is None else (ident,)).fetchone():
                raise ValueError('local_events_pending')
    deferred_name = namespace.table('leaderboard_character_deferred_state')
    if _exists(db, deferred_name):
        deferred = db.execute('SELECT server,installation FROM ' +
                              namespace.quoted('leaderboard_character_deferred_state') + ' WHERE id=1').fetchone()
        if deferred and (deferred[0] != namespace.origin or not deferred[1]):
            raise ValueError('character_protocol_conflict')
    payload = {'import_id': str(uuid.uuid4()), 'modes': _snapshot(db, namespace, ident)}
    db.execute('UPDATE ' + table + ' SET import_id=?,payload=? WHERE id=1',
               (payload['import_id'], _encode(payload, encode)))
    return True


def freeze_character(db, namespace, character_id, *, encode=None, decode=None):
    """Freeze an authorized non-legacy character and its local event cutoff."""
    ident = _validate(db, namespace, character_id)
    consent_name = namespace.table('leaderboard_character_consent')
    consent = (db.execute('SELECT allowed FROM ' + namespace.quoted('leaderboard_character_consent') +
                          ' WHERE character_id=?', (ident,)).fetchone() if _exists(db, consent_name) else None)
    if not consent or consent[0] != 1:
        raise ValueError('character_consent_required')
    protocol_name = namespace.table('leaderboard_character_protocol')
    if not _exists(db, protocol_name):
        raise ValueError('character_protocol_conflict')
    protocol = db.execute('SELECT legacy_character_id,phase,server,installation FROM ' + namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
    if (not protocol or protocol[0] == ident or
            (protocol[2] is not None and protocol[2] != namespace.origin) or
            ((protocol[2] is None) != (protocol[3] is None)) or
            (protocol[1] == 'adopted' and (not protocol[2] or not protocol[3]))):
        raise ValueError('character_protocol_conflict')
    deferred_name = namespace.table('leaderboard_character_deferred_state')
    deferred = (_exists(db, deferred_name) and db.execute('SELECT server,installation FROM ' +
                namespace.quoted('leaderboard_character_deferred_state') + ' WHERE id=1').fetchone())
    if deferred and (deferred[0] != namespace.origin or not deferred[1] or
                     (protocol[3] is not None and protocol[3] != deferred[1])):
        raise ValueError('character_protocol_conflict')
    if protocol[1] != 'adopted' and not (protocol[1] == 'pending' and deferred):
        raise ValueError('character_protocol_conflict')
    baselines = namespace.quoted('leaderboard_character_baselines')
    events = namespace.quoted('leaderboard_character_baseline_events')
    db.execute('CREATE TABLE IF NOT EXISTS ' + baselines +
               ' (character_id TEXT PRIMARY KEY, import_id TEXT NOT NULL, payload BLOB NOT NULL, complete INTEGER NOT NULL DEFAULT 0 CHECK(complete IN (0,1)))')
    db.execute('CREATE TABLE IF NOT EXISTS ' + events +
               ' (character_id TEXT NOT NULL, event_id TEXT NOT NULL, PRIMARY KEY(character_id,event_id))')
    existing = db.execute('SELECT import_id,payload,complete FROM ' + baselines + ' WHERE character_id=?', (ident,)).fetchone()
    if existing:
        if existing[2] not in (0, 1):
            raise ValueError('invalid_baseline_payload')
        payload = _decode(existing[1], decode, existing[0], ident)
        return None if existing[2] == 1 else payload
    event_names = ('leaderboard_event_outbox', 'leaderboard_event_state',
                   'leaderboard_character_events', 'leaderboard_character_matches')
    present = [_exists(db, namespace.table(name)) for name in event_names]
    if any(present) and not all(present):
        raise ValueError('incomplete_local_event_schema')
    if all(present):
        if db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_event_state') +
                      ' WHERE active_match IS NOT NULL LIMIT 1').fetchone():
            raise ValueError('active_match')
    payload = {'character_id': ident, 'import_id': str(uuid.uuid4()), 'modes': _snapshot(db, namespace, ident)}
    db.execute('INSERT INTO ' + baselines + ' (character_id,import_id,payload,complete) VALUES(?,?,?,0)',
               (ident, payload['import_id'], _encode(payload, encode)))
    if all(present):
        withdrawn_name = namespace.table('leaderboard_character_withdrawn_events')
        excluded = (' AND NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_withdrawn_events') +
                    ' w WHERE w.event_id=o.event_id)' if _exists(db, withdrawn_name) else '')
        db.execute('INSERT INTO ' + events + ' (character_id,event_id) '
                   'SELECT ?,o.event_id FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o JOIN ' +
                   namespace.quoted('leaderboard_character_events') + ' c ON c.event_id=o.event_id JOIN ' +
                   namespace.quoted('leaderboard_character_matches') +
                   ' m ON m.match_id=o.match_id AND m.character_id=c.character_id AND m.consented=1 '
                   'WHERE c.character_id=?' + excluded, (ident, ident))
    return payload
