"""Persistent local history of messages emitted by the detection counter."""
import json
import logging
import sqlite3
import sys
import uuid
from contextlib import closing
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from flask import jsonify, request
from cryptography.fernet import InvalidToken
from __main__ import app
from application.init import database_capture, database_user
from application.secur import encrypt_value, decrypt_value
from application.geoip_country import country_code
from application.history_summary import HistorySummary

_PVP_TRANSACTION_FIELDS = ('pvp_events', '_pvp_events_scope', '_pvp_event_subject_refs',
                           'local_pvp_events', '_local_pvp_events_scope',
                           '_local_pvp_event_subject_refs', '_local_pvp_event_host_refs',
                           '_session_host_revoked')


def _pvp_owner(provenance):
    """Return owner and storage fields without upgrading local-only consent."""
    if not isinstance(provenance, dict):
        return None
    if set(provenance) == {'_local_character'}:
        owner = provenance['_local_character']
        if not isinstance(owner, str) or not owner:
            return None
        return owner, True, 'local_pvp_events', '_local_pvp_events_scope', '_local_pvp_event_subject_refs', 'local_pvp_event_v1'
    if set(provenance) == {'_directory_character', '_directory_origin'} and all(
            isinstance(value, str) and value for value in provenance.values()):
        return provenance['_directory_character'], False, 'pvp_events', '_pvp_events_scope', '_pvp_event_subject_refs', 'pvp_event_v1'
    return None


class _MessageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == 'br':
            self.parts.append('\n')

    def handle_data(self, data):
        self.parts.append(data)


def message_text(message):
    parser = _MessageText()
    parser.feed(message)
    return '\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())


def _connect():
    con = sqlite3.connect(database_capture, timeout=10, uri=True)
    con.execute('''CREATE TABLE IF NOT EXISTS detection_history (
        id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, mode TEXT NOT NULL,
        message BLOB NOT NULL
    )''')
    columns = {row[1] for row in con.execute('PRAGMA table_info(detection_history)')}
    if 'metadata' not in columns:
        try:
            con.execute('ALTER TABLE detection_history ADD COLUMN metadata BLOB')
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    if 'kind' not in columns:
        try:
            con.execute("ALTER TABLE detection_history ADD COLUMN kind TEXT NOT NULL DEFAULT 'detection'")
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    if 'character_id' not in columns:
        try:
            con.execute('ALTER TABLE detection_history ADD COLUMN character_id TEXT')
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    if 'legacy_candidate' not in columns:
        try:
            con.execute('ALTER TABLE detection_history ADD COLUMN legacy_candidate INTEGER NOT NULL DEFAULT 0')
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    con.execute('CREATE INDEX IF NOT EXISTS detection_history_mode_id ON detection_history(mode, id DESC)')
    con.execute('CREATE INDEX IF NOT EXISTS detection_history_kind_id ON detection_history(kind, id DESC)')
    con.execute('CREATE INDEX IF NOT EXISTS detection_history_character_id ON detection_history(character_id, id DESC)')
    # Keep identifiers monotonic even after history is emptied: live Steam
    # references and archived events must never point to a different event.
    con.execute('CREATE TABLE IF NOT EXISTS detection_history_sequence (id INTEGER PRIMARY KEY CHECK(id=1), last_id INTEGER NOT NULL)')
    con.execute('INSERT OR IGNORE INTO detection_history_sequence(id,last_id) SELECT 1,COALESCE(MAX(id),0) FROM detection_history')
    con.commit()
    _consolidate_legacy_steam(con)
    _migrate_system_events(con)
    _remove_steam_addresses(con)
    try:
        _prepare_legacy_ownership(con)
    except Exception:
        con.close()
        raise
    if not con.execute('SELECT 1 FROM tracker_first_game_event WHERE id=1').fetchone():
        found = con.execute('SELECT 1 FROM detection_history WHERE kind=? AND mode!=? LIMIT 1', ('detection', 'System')).fetchone()
        if not found and con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone():
            found = con.execute('SELECT 1 FROM history_archive_events WHERE kind=? AND mode!=? LIMIT 1', ('detection', 'System')).fetchone()
        if found:
            con.execute('INSERT OR IGNORE INTO tracker_first_game_event(id) VALUES(1)')
            con.commit()
    return con


def _prepare_legacy_ownership(con):
    """Freeze old event candidates once, then bind them to the resolved legacy ID.

    Explicit per-row flags avoid reusing an old numeric cutoff after deletion.
    The archive copy keeps this flag through archive/restore while resolution is
    pending. Existing verified owners always take priority over inference.
    """
    from application import history_archive_schema
    history_archive_schema.ensure(con)
    name = 'history_owner_candidates_v1'
    initialized = con.execute('SELECT 1 FROM detection_history_migrations WHERE name=?', (name,)).fetchone()
    if initialized and not con.execute('''SELECT 1 FROM detection_history WHERE legacy_candidate=1 AND character_id IS NULL
        UNION ALL SELECT 1 FROM history_archive_events WHERE legacy_candidate=1 AND character_id IS NULL LIMIT 1''').fetchone():
        return
    attached = _attach_character_scope(con)
    try:
        con.execute('BEGIN IMMEDIATE')
        if not con.execute('SELECT 1 FROM detection_history_migrations WHERE name=?', (name,)).fetchone():
            con.execute('UPDATE detection_history SET legacy_candidate=1 WHERE character_id IS NULL')
            con.execute('UPDATE history_archive_events SET legacy_candidate=1 WHERE character_id IS NULL')
            con.execute('INSERT INTO detection_history_migrations(name) VALUES(?)', (name,))
        # Old versions can lack a sequence row after all events were archived.
        # An ID already used by an archive must never be reused for a new row.
        con.execute('UPDATE detection_history_sequence SET last_id=MAX(last_id, '
                    '(SELECT COALESCE(MAX(original_id),0) FROM history_archive_events)) WHERE id=1')
        legacy = None
        if attached:
            from application import character_data_scope
            try:
                legacy = character_data_scope.legacy_character_on_connection(con, 'history_owner')
            except character_data_scope.ScopeUnavailable:
                pass
        if legacy:
            candidates = con.execute('''SELECT id FROM detection_history WHERE legacy_candidate=1 AND character_id IS NULL
                                      UNION SELECT original_id FROM history_archive_events
                                      WHERE legacy_candidate=1 AND character_id IS NULL''').fetchall()
        else:
            # Until the historical identity exists, only collisions can be
            # resolved. Do not fetch and inspect each unrelated pending row on
            # every history connection while waiting for character selection.
            candidates = con.execute('''SELECT active.id FROM detection_history active
                WHERE active.legacy_candidate=1 AND active.character_id IS NULL
                  AND EXISTS (SELECT 1 FROM history_archive_events archived WHERE archived.original_id=active.id)
                UNION SELECT archived.original_id FROM history_archive_events archived
                WHERE archived.legacy_candidate=1 AND archived.character_id IS NULL AND (
                    EXISTS (SELECT 1 FROM detection_history active WHERE active.id=archived.original_id)
                    OR EXISTS (SELECT 1 FROM history_archive_events other
                               WHERE other.original_id=archived.original_id AND other.rowid!=archived.rowid)
                )''').fetchall()
        for (event_id,) in candidates:
            # Build groups once: comparing each copy to every other copy would
            # become quadratic when the same event has many archive copies.
            rows = con.execute('''SELECT 'active',id,recorded_at,mode,kind,message,metadata,character_id,legacy_candidate
                FROM detection_history WHERE id=?
                UNION ALL SELECT 'archive',rowid,recorded_at,mode,kind,message,metadata,character_id,legacy_candidate
                FROM history_archive_events WHERE original_id=?''', (event_id, event_id)).fetchall()
            groups = {}
            signatures = {}
            if len(rows) > 1:
                for row in rows:
                    # Archive/restore may encrypt the same content again.
                    # Fernet ciphertext is randomized and cannot identify an
                    # event. Compare authenticated plaintext without rewriting
                    # either copy; undecipherable evidence proves no owner.
                    try:
                        signature = (*row[2:5], decrypt_value(row[5]),
                                     decrypt_value(row[6]) if row[6] is not None else None)
                    except (InvalidToken, TypeError, ValueError, AttributeError):
                        signature = None
                    signatures[(row[0], row[1])] = signature
                    if signature is None:
                        continue
                    group = groups.setdefault(signature, {'count':0, 'owners':set(), 'uncertain':False})
                    group['count'] += 1
                    if row[7] is not None:
                        group['owners'].add(row[7])
                    elif row[8] != 1:
                        # 2 is a quarantined candidate; 0 is an unrelated
                        # unattributed event. Neither proves a legacy owner.
                        group['uncertain'] = True
            for row in rows:
                source, row_id, recorded_at, mode, kind, message, metadata, current_owner, candidate = row
                if current_owner is not None or candidate != 1:
                    continue
                owner = None
                quarantine = False
                if len(rows) == 1:
                    owner = legacy
                else:
                    try:
                        date = datetime.strptime(recorded_at, '%Y-%m-%d %H:%M:%S')
                        canonical = date.strftime('%Y-%m-%d %H:%M:%S') == recorded_at
                    except (TypeError, ValueError):
                        canonical = False
                    signature = signatures[(source, row_id)]
                    group = groups.get(signature)
                    owners = group['owners'] if group else set()
                    if not canonical or group is None or group['uncertain'] or len(owners) > 1:
                        quarantine = True
                    elif owners:
                        if legacy:
                            # A matching copy is only useful evidence if its
                            # owner still names a valid local character. A
                            # corrupt or orphaned ID must not hide the legacy
                            # candidate in a scope nobody can open.
                            from application.character_stats import _character_id
                            try:
                                known_owner = _character_id(next(iter(owners)))
                                if not con.execute('SELECT 1 FROM history_owner.tracker_characters WHERE id=?',
                                                   (known_owner,)).fetchone():
                                    raise ValueError('unknown_character')
                            except (ValueError, sqlite3.Error):
                                quarantine = True
                            else:
                                owner = known_owner
                        else:
                            # The evidence might disappear before the legacy
                            # identity is resolved; do not infer later from ID.
                            quarantine = True
                    elif group['count'] == len(rows):
                        owner = legacy
                    else:
                        quarantine = True
                table, key = ('detection_history', 'id') if source == 'active' else ('history_archive_events', 'rowid')
                if owner:
                    con.execute(f'UPDATE {table} SET character_id=?,legacy_candidate=0 '
                                f'WHERE {key}=? AND legacy_candidate=1 AND character_id IS NULL', (owner, row_id))
                elif quarantine:
                    # 2 means the row is permanently ambiguous until explicit
                    # recovery. Preserve it unassigned even if another copy is
                    # later purged, archived, restored, or otherwise removed.
                    con.execute(f'UPDATE {table} SET legacy_candidate=2 '
                                f'WHERE {key}=? AND legacy_candidate=1 AND character_id IS NULL', (row_id,))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        if attached:
            con.execute('DETACH DATABASE history_owner')


def _attach_character_scope(con):
    """Attach the profile read-only so identity and event share a transaction."""
    try:
        uri = Path(database_user).resolve().as_uri() + '?mode=ro'
        con.execute('ATTACH DATABASE ? AS history_owner', (uri,))
        return True
    except (OSError, sqlite3.Error, ValueError):
        # History itself must not be lost when the profile is unavailable.
        return False


def _consolidate_legacy_steam(con):
    # Preserve old detail rows, but hide them after folding them into the
    # connection that began the encounter. This migration runs only once.
    kinds = "('steam_connected','steam_updated','steam_disconnected')"
    if not con.execute('SELECT 1 FROM detection_history WHERE kind IN ' + kinds + ' LIMIT 1').fetchone():
        return
    con.execute('BEGIN IMMEDIATE')
    rows = con.execute('SELECT id,mode,kind,metadata FROM detection_history WHERE kind IN ' + kinds + ' ORDER BY id').fetchall()
    active, groups = {}, []
    for ident, mode, kind, encrypted in rows:
        if not encrypted:
            con.execute("UPDATE detection_history SET kind='steam_suppressed' WHERE id=?", (ident,))
            continue
        data = json.loads(decrypt_value(encrypted).decode('utf-8'))
        sid = str(data.get('id', ''))
        group = active.get(sid)
        if kind == 'steam_connected' or group is None:
            group = {'id':ident, 'mode':mode, 'steam':data, 'extra':[]}
            groups.append(group)
            active[sid] = group
        else:
            group['extra'].append(ident)
            old = group['steam']
            if data.get('name') and data['name'] != sid:
                old['name'] = data['name']
            if data.get('ip'):
                old['ip'], old['relay'] = data['ip'], bool(data.get('relay'))
            if group['mode'] == 'Unknown' and mode in ('Arena','Invasion','Defense'):
                group['mode'] = mode
        if kind == 'steam_disconnected':
            active.pop(sid, None)
    for group in groups:
        data = group['steam']
        text = 'Joueur Steam rencontré : ' + str(data.get('name') or data.get('id', ''))
        con.execute("UPDATE detection_history SET kind='steam_encounter', mode=?, message=?, metadata=? WHERE id=?",
                    (group['mode'], encrypt_value(text), encrypt_value(json.dumps(data, ensure_ascii=False)), group['id']))
        con.executemany("UPDATE detection_history SET kind='steam_suppressed' WHERE id=?", [(ident,) for ident in group['extra']])
    con.commit()



def _migrate_system_events(con):
    """Classify existing tracking lifecycle events without changing combat events."""
    con.execute('CREATE TABLE IF NOT EXISTS detection_history_migrations (name TEXT PRIMARY KEY)')
    if con.execute("SELECT 1 FROM detection_history_migrations WHERE name='system_events_v1'").fetchone():
        return
    con.execute("UPDATE detection_history SET mode='System' WHERE kind IN ('monitor_start','monitor_stop','monitor_error')")
    rows = con.execute("SELECT id,message FROM detection_history WHERE kind='detection'").fetchall()
    for ident, encrypted in rows:
        try:
            text = decrypt_value(encrypted).decode('utf-8')
        except Exception:
            continue
        if text.startswith("Let's gooo !"):
            con.execute("UPDATE detection_history SET mode='System', kind='monitor_start' WHERE id=?", (ident,))
    con.execute("INSERT OR IGNORE INTO detection_history_migrations(name) VALUES ('system_events_v1')")
    con.commit()


def _sanitize_steam_metadata(metadata):
    if not isinstance(metadata, dict):
        return metadata
    data = dict(metadata)
    address = data.pop('ip', None)
    data.pop('relay', None)
    if address and not data.get('country_code'):
        data['country_code'] = country_code(address)
    return data


def _remove_steam_addresses(con):
    """Migrate active and archived Steam events without discarding encounters."""
    name = 'steam_country_without_ip_v1'
    if con.execute('SELECT 1 FROM detection_history_migrations WHERE name=?', (name,)).fetchone():
        return
    con.execute('BEGIN IMMEDIATE')
    if con.execute('SELECT 1 FROM detection_history_migrations WHERE name=?', (name,)).fetchone():
        con.commit()
        return
    con.execute('PRAGMA secure_delete=ON')
    tables = [('detection_history', 'id')]
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone():
        tables.append(('history_archive_events', 'rowid'))
    for table, key in tables:
        rows = con.execute(f"SELECT {key},metadata FROM {table} WHERE kind LIKE 'steam_%' AND metadata IS NOT NULL").fetchall()
        for ident, encrypted in rows:
            data = json.loads(decrypt_value(encrypted).decode('utf-8'))
            cleaned = _sanitize_steam_metadata(data)
            if cleaned != data:
                con.execute(f'UPDATE {table} SET metadata=? WHERE {key}=?',
                            (encrypt_value(json.dumps(cleaned, ensure_ascii=False)), ident))
    con.execute('INSERT INTO detection_history_migrations(name) VALUES (?)', (name,))
    con.commit()


def record_detection(message, mode, kind='detection', metadata=None, *, namespace=None):
    if kind == 'steam_encounter' and namespace is None:
        from application.leaderboard_namespaces import active_namespace
        active = active_namespace()
        namespace = active if active.origin is not None else None
    text = message_text(message)
    if not text:
        return
    if text.startswith("Let's gooo !"):
        text, kind = 'Suivi démarré', 'monitor_start'
    mode = 'System' if kind in ('monitor_start', 'monitor_stop', 'monitor_error') else (mode if mode in ('Arena', 'Invasion', 'Defense') else 'Unknown')
    if kind.startswith('steam_'):
        metadata = _sanitize_steam_metadata(metadata)
    # A profile may use SQLite WAL, where a reader alone does not prevent a
    # selection being committed before our event. Use the same guard as the
    # selector. Never wait while the caller may own Steam's observation lock:
    # on contention we preserve the event as unattributed instead.
    online = sys.modules.get('application.online_leaderboard')
    guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
    guarded = bool(guard and guard.acquire(blocking=False))
    network_guard = getattr(online, '_LOCK', None) if namespace is not None and kind == 'steam_encounter' else None
    network_guarded = bool(guarded and network_guard and network_guard.acquire(blocking=False))
    try:
        with closing(_connect()) as con:
            attached = guarded and _attach_character_scope(con)
            con.execute('BEGIN IMMEDIATE')
            character_id = None
            if attached:
                from application import character_data_scope
                try:
                    if namespace is None:
                        character_id = character_data_scope.current_character_on_connection(con, 'history_owner')
                    else:
                        character_id = character_data_scope.current_character_on_connection(con, 'history_owner', namespace=namespace)
                except character_data_scope.ScopeUnavailable:
                    # Preserve the event separately instead of guessing its owner.
                    pass
            if kind == 'steam_encounter' and isinstance(metadata, dict):
                # The caller may have inspected Steam before a selection or
                # consent change. Freeze the decision only while the same
                # selection guard protects the owner written with this event.
                supplied = metadata.get('_directory_character', None)
                has_supplied = '_directory_character' in metadata
                confirmed = False
                if namespace is not None:
                    # A pre-observation candidate must still match under both
                    # guards, in the same attached transaction as its owner.
                    supplied_origin = metadata.get('_directory_origin')
                    confirmed_origin = False
                    if guarded and network_guarded and attached and character_id:
                        try:
                            from application import steam_observation_sync
                            current = steam_observation_sync.capture_provenance_on_connection(
                                con, namespace, schema='history_owner')
                            if (current and current['character_id'] == character_id and
                                    supplied == character_id and supplied_origin == current['origin_key']):
                                confirmed = character_id
                                confirmed_origin = current['origin_key']
                        except Exception:
                            pass
                    metadata['_directory_origin'] = confirmed_origin
                elif guarded and character_id:
                    try:
                        from application import steam_observation_sync
                        current = steam_observation_sync.capture_character()
                        if (isinstance(current, str) and current == character_id and
                                (not has_supplied or (isinstance(supplied, str) and supplied == current))):
                            confirmed = current
                    except Exception:
                        pass
                metadata['_directory_character'] = confirmed
            encoded = encrypt_value(json.dumps(metadata, ensure_ascii=False)) if metadata is not None else None
            # Another tracker version may have archived events without updating
            # our sequence. Reserve IDs in both tables in this same write
            # transaction, including archives added after ownership migration.
            last_id = con.execute('''SELECT MAX(last_id,
                (SELECT COALESCE(MAX(id),0) FROM detection_history),
                (SELECT COALESCE(MAX(original_id),0) FROM history_archive_events))
                FROM detection_history_sequence WHERE id=1''').fetchone()[0]
            next_id = last_id + 1
            con.execute('UPDATE detection_history_sequence SET last_id=? WHERE id=1', (next_id,))
            con.execute('INSERT INTO detection_history(id,recorded_at,mode,message,kind,metadata,character_id) VALUES (?,?,?,?,?,?,?)',
                        (next_id, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), mode, encrypt_value(text), kind, encoded, character_id))
            if kind == 'detection' and mode != 'System':
                con.execute('INSERT OR IGNORE INTO tracker_first_game_event(id) VALUES(1)')
            con.commit()
    finally:
        if network_guarded:
            network_guard.release()
        if guarded:
            guard.release()
    if kind == 'steam_encounter':
        from application import steam_observation_sync
        steam_observation_sync.notify(next_id)
    return next_id


def update_detection(event_id, message, mode=None, metadata=None):
    text = message_text(message)
    if not event_id or not text:
        return False
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        existing = con.execute('SELECT kind,metadata FROM detection_history WHERE id=?', (event_id,)).fetchone()
        if not existing:
            return False
        fields, values = ['message=?'], [encrypt_value(text)]
        if mode in ('Arena', 'Invasion', 'Defense'):
            fields.append('mode=?')
            values.append(mode)
        if metadata is not None:
            fields.append('metadata=?')
            metadata = _sanitize_steam_metadata(metadata)
            if existing[0] == 'steam_encounter':
                if not isinstance(metadata, dict):
                    return False
                # Updates may originate from stale in-memory Steam state. The
                # originally persisted decision, including False or a legacy
                # missing marker, must never be replaced by that state.
                if existing[1] is None:
                    metadata['_directory_character'] = False
                    metadata['_directory_origin'] = False
                    for field in _PVP_TRANSACTION_FIELDS:
                        metadata.pop(field, None)
                else:
                    try:
                        previous = json.loads(decrypt_value(existing[1]).decode('utf-8'))
                    except Exception:
                        return False
                    if not isinstance(previous, dict):
                        return False
                    if '_directory_character' in previous:
                        metadata['_directory_character'] = previous['_directory_character']
                    else:
                        metadata.pop('_directory_character', None)
                    if '_directory_origin' in previous:
                        metadata['_directory_origin'] = previous['_directory_origin']
                    else:
                        metadata.pop('_directory_origin', None)
                    # Participant events are committed by append_pvp_events.
                    # A Steam refresh can carry an older in-memory copy: it
                    # must not erase or resurrect these transaction-owned
                    # fields when a name, country or other detail changes.
                    for field in _PVP_TRANSACTION_FIELDS:
                        if field in previous:
                            metadata[field] = previous[field]
                        else:
                            metadata.pop(field, None)
                    # The OCR association worker merges names separately. A
                    # stale Steam snapshot must not erase or invent them.
                    for field in ('game_names', 'game_names_scope', '_shared_game_names', '_shared_game_names_scope', '_shared_game_names_tokens'):
                        if field in previous:
                            metadata[field] = previous[field]
                        else:
                            metadata.pop(field, None)
                    # The ping worker may have persisted newer samples after
                    # this caller copied its in-memory Steam state.  A stale
                    # refresh must not erase or roll back that measurement.
                    old_count = previous.get('_average_ping_sample_count')
                    new_count = metadata.get('_average_ping_sample_count')
                    if (type(old_count) is int and old_count > 0
                            and previous.get('_average_ping_scope') == 'tracker_peer_samples_v1'
                            and type(previous.get('average_ping_ms')) is int
                            and 0 <= previous['average_ping_ms'] <= 60000
                            and (type(new_count) is not int or new_count <= old_count)):
                        for field in ('average_ping_ms', '_average_ping_scope', '_average_ping_sample_count'):
                            if field in previous:
                                metadata[field] = previous[field]
                            else:
                                metadata.pop(field, None)
                    # Once a result is handled by the per-player pipeline,
                    # stale Steam refreshes must not republish its legacy
                    # reporter outcome or replace an already proven link.
                    if previous.get('_pvp_managed') is True:
                        metadata['_pvp_managed'] = True
                        if previous.get('_pvp_outcome_event_id'):
                            metadata['_pvp_outcome_event_id'] = previous['_pvp_outcome_event_id']
            values.append(encrypt_value(json.dumps(metadata, ensure_ascii=False)))
        values.append(event_id)
        cursor = con.execute('UPDATE detection_history SET ' + ','.join(fields) + ' WHERE id=?', values)
        con.commit()
        if cursor.rowcount == 1 and isinstance(metadata, dict) and 'id' in metadata:
            from application import steam_observation_sync
            steam_observation_sync.notify(event_id)
        return cursor.rowcount == 1


def store_steam_peer_ping(event_id, steam_id, mode, provenance, average_ms, sample_count):
    """Atomically merge a measured ping into one already-owned observation.

    The caller executes this outside Steam's live tracking lock.  Neither a
    result nor a new observation is created; all other current metadata is
    preserved.  A late worker cannot roll back a newer sample count.
    """
    if (type(event_id) is not int or event_id <= 0 or mode not in ('Arena', 'Invasion', 'Defense')
            or not isinstance(steam_id, str) or len(steam_id) != 17
            or not steam_id.isascii() or not steam_id.isdigit()
            or not '76561197960265729' <= steam_id <= '76561202255233023'
            or not isinstance(provenance, dict)
            or not set(provenance).issubset({'_directory_character', '_directory_origin'})
            or not isinstance(provenance.get('_directory_character'), str)
            or not provenance['_directory_character']
            or ('_directory_origin' in provenance and
                (not isinstance(provenance['_directory_origin'], str) or not provenance['_directory_origin']))
            or type(average_ms) is not int or not 0 <= average_ms <= 60000
            or type(sample_count) is not int or sample_count <= 0):
        return False
    changed = False
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?',
                          (event_id,)).fetchone()
        if not row or row[0] != 'steam_encounter' or row[1] != mode or not row[2] or row[3] != provenance['_directory_character']:
            return False
        try:
            item = json.loads(decrypt_value(row[2]).decode('utf-8'))
        except (ValueError, TypeError, UnicodeError, InvalidToken):
            return False
        if (not isinstance(item, dict) or item.get('id') != steam_id
                or any(item.get(key) != value for key, value in provenance.items())
                or ('_directory_origin' not in provenance and item.get('_directory_origin') not in (None, False))):
            return False
        previous_count = item.get('_average_ping_sample_count')
        if (type(previous_count) is int and previous_count >= sample_count
                and item.get('_average_ping_scope') == 'tracker_peer_samples_v1'):
            return True
        item.update(average_ping_ms=average_ms, _average_ping_scope='tracker_peer_samples_v1',
                    _average_ping_sample_count=sample_count)
        con.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                    (encrypt_value(json.dumps(item, ensure_ascii=False)), event_id))
        con.commit()
        changed = True
    if changed:
        from application import steam_observation_sync
        try:
            steam_observation_sync.notify(event_id)
        except Exception:
            logging.getLogger(__name__).exception('Unable to queue measured peer ping')
    return True


def revoke_live_defense_evidence(event_id, provenance, *, host=False, role=False):
    """Atomically remove only provisional evidence from the current event."""
    from application.defense_live_evidence import without_revoked_evidence

    if (type(event_id) is not int or event_id <= 0 or not isinstance(provenance, dict)
            or not isinstance(provenance.get('_directory_character'), str)
            or not isinstance(provenance.get('_directory_origin'), str)):
        return False, None
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT kind,metadata,character_id FROM detection_history WHERE id=?', (event_id,)).fetchone()
        rows = [('detection_history', event_id, *row)] if row is not None else []
        archived = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone()
        if archived:
            copies = con.execute('SELECT rowid,kind,metadata,character_id FROM history_archive_events '
                                 'WHERE original_id=? AND kind=? ORDER BY archive_id', (event_id, 'steam_encounter')).fetchall()
            rows.extend(('history_archive_events', *copy) for copy in copies)
        if not rows:
            return True, None
        updates, result = [], None
        for table, ident, kind, encrypted, character in rows:
            if kind != 'steam_encounter' or character != provenance['_directory_character'] or not encrypted:
                return False, None
            try:
                current = json.loads(decrypt_value(encrypted).decode('utf-8'))
            except Exception:
                return False, None
            if not isinstance(current, dict) or any(current.get(key) != value for key, value in provenance.items()):
                return False, None
            updated = without_revoked_evidence(current, host=host, role=role)
            if result is None:
                result = updated
            if updated != current:
                updates.append((table, ident, updated))
        for table, ident, updated in updates:
            key = 'id' if table == 'detection_history' else 'rowid'
            con.execute('UPDATE ' + table + ' SET metadata=? WHERE ' + key + '=?',
                        (encrypt_value(json.dumps(updated, ensure_ascii=False)), ident))
        if updates:
            con.commit()
            from application import steam_observation_sync
            steam_observation_sync.notify(event_id)
        return True, result


def revoke_invasion_death_host(provenance, ident, steam_id):
    """Revoke only the live invasion-host proof without deleting results."""
    if not isinstance(provenance, dict) or type(ident) is not int or ident <= 0:
        return None
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT kind,metadata,character_id FROM detection_history WHERE id=?', (ident,)).fetchone()
        if not row or row[0] != 'steam_encounter' or not row[1] or row[2] != provenance.get('_directory_character'):
            return None
        try:
            metadata = json.loads(decrypt_value(row[1]).decode('utf-8'))
        except Exception:
            return None
        if (not isinstance(metadata, dict) or metadata.get('id') != steam_id
                or any(metadata.get(k) != v for k, v in provenance.items())):
            return None
        scope = metadata.get('_session_host_scope')
        changed = (scope in ('observed_during_invasion_death_v1', 'observed_during_pvp_event_v1')
                   or scope is None)
        if not changed:
            # Unknown evidence cannot safely be declared revoked: keep the
            # caller's pending guard rather than exposing an archived copy.
            return None
        if changed:
            copies = []
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_archive_events'").fetchone():
                copies = con.execute('SELECT rowid,kind,metadata,character_id FROM history_archive_events '
                                     'WHERE original_id=?', (ident,)).fetchall()
            # Every archived copy can later become the exported/restored row.
            # Refuse the transaction if any copy has ambiguous provenance.
            archived = []
            host_keys = ('session_host', 'session_host_basis', 'session_host_peer_id',
                         '_session_host_peer_event_id')
            known_host = {key: metadata[key] for key in host_keys if metadata.get(key) is not None}
            for rowid, kind, encrypted, character in copies:
                if kind != 'steam_encounter' or character != provenance.get('_directory_character') or not encrypted:
                    return None
                try:
                    item = json.loads(decrypt_value(encrypted).decode('utf-8'))
                except Exception:
                    return None
                if (not isinstance(item, dict) or item.get('id') != steam_id
                        or any(item.get(k) != v for k, v in provenance.items())):
                    return None
                if item.get('_session_host_scope') not in (None, 'observed_during_invasion_death_v1',
                                                            'observed_during_pvp_event_v1'):
                    return None
                for key in host_keys:
                    value = item.get(key)
                    if value is not None and key in known_host and known_host[key] != value:
                        return None
                    if value is not None:
                        known_host[key] = value
                archived.append((rowid, item))
            for key in ('session_host', 'session_host_basis', 'session_host_peer_id',
                        '_session_host_peer_event_id', '_session_host_scope'):
                metadata.pop(key, None)
            # The export worker may see this transaction after its transient
            # pending guard has gone. Persist the explicit revocation so old
            # event references cannot resurrect or prevent clearing the host.
            metadata['_session_host_revoked'] = True
            con.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                        (encrypt_value(json.dumps(metadata, ensure_ascii=False)), ident))
            for rowid, item in archived:
                for key in ('session_host', 'session_host_basis', 'session_host_peer_id',
                            '_session_host_peer_event_id', '_session_host_scope'):
                    item.pop(key, None)
                item['_session_host_revoked'] = True
                con.execute('UPDATE history_archive_events SET metadata=? WHERE rowid=?',
                            (encrypt_value(json.dumps(item, ensure_ascii=False)), rowid))
        con.commit()
    if changed:
        from application import steam_observation_sync
        try:
            steam_observation_sync.notify(ident)
        except Exception:
            logging.getLogger(__name__).exception('Unable to queue invasion host revocation')
    return metadata


def append_invasion_cooperator_death(provenance, record):
    """Append a consent-bound invasion death and its validated host atomically."""
    if (not isinstance(provenance, dict) or not isinstance(provenance.get('_directory_character'), str)
            or not isinstance(provenance.get('_directory_origin'), str) or not isinstance(record, dict)):
        return None
    ident, steam_id, host_id, host_event, result = (record.get(k) for k in
        ('event_id', 'steam_id', 'host_id', 'host_event_id', 'result'))
    if (type(ident) is not int or ident <= 0 or type(host_event) is not int or host_event <= 0
            or not isinstance(steam_id, str) or not isinstance(host_id, str)
            or len(steam_id) != 17 or len(host_id) != 17 or not steam_id.isascii()
            or not host_id.isascii() or not steam_id.isdigit() or not host_id.isdigit()
            or steam_id == host_id or ident == host_event or not isinstance(result, dict)
            or set(result) != {'event_id', 'role', 'outcome', 'basis', 'occurred_at'}
            or result.get('role') != 'cooperator' or result.get('outcome') != 'defeat'
            or result.get('basis') != 'invasion_cooperator_death_v1'):
        return None
    try:
        parsed = uuid.UUID(result['event_id'])
        stamp = datetime.strptime(result['occurred_at'], '%Y-%m-%dT%H:%M:%SZ')
        if (parsed.version != 4 or str(parsed) != result['event_id']
                or stamp.strftime('%Y-%m-%dT%H:%M:%SZ') != result['occurred_at']):
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        data = []
        for event_id, expected in ((ident, steam_id), (host_event, host_id)):
            row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?', (event_id,)).fetchone()
            if (not row or row[0] != 'steam_encounter' or row[1] not in ('Invasion', 'Unknown')
                    or not row[2] or row[3] != provenance['_directory_character']):
                return None
            try:
                metadata = json.loads(decrypt_value(row[2]).decode('utf-8'))
            except Exception:
                return None
            if (not isinstance(metadata, dict) or metadata.get('id') != expected
                    or any(metadata.get(k) != v for k, v in provenance.items())):
                return None
            data.append(metadata)
        metadata = data[0]
        previous = metadata.get('invasion_participant_results', [])
        if not isinstance(previous, list) or any(not isinstance(item, dict) for item in previous):
            return None
        same = [item for item in previous if item.get('event_id') == result['event_id']]
        if len(same) > 1 or (same and same[0] != result) or (not same and len(previous) >= 256):
            return None
        if not same:
            metadata['invasion_participant_results'] = [*previous, result]
        metadata.update(_invasion_participant_results_scope='invasion_cooperator_death_v1',
                        session_host='peer', session_host_basis='steam_lobby_v1',
                        session_host_peer_id=host_id, _session_host_peer_event_id=host_event,
                        _session_host_scope='observed_during_invasion_death_v1')
        con.execute('UPDATE detection_history SET mode=?,metadata=? WHERE id=?',
                    ('Invasion', encrypt_value(json.dumps(metadata, ensure_ascii=False)), ident))
        con.commit()
    from application import steam_observation_sync
    try:
        steam_observation_sync.notify(ident)
    except Exception:
        logging.getLogger(__name__).exception('Unable to queue invasion participant result')
    return metadata


def mark_pvp_observation(provenance, event_id, steam_id, *, promote_mode=None):
    """Mark an active, authorized PvP observation before its first event."""
    owner_info = _pvp_owner(provenance)
    if (not owner_info or owner_info[1] or promote_mode not in (None, 'Defense', 'Invasion')
            or type(event_id) is not int or event_id <= 0
            or not isinstance(steam_id, str) or len(steam_id) != 17
            or not steam_id.isascii() or not steam_id.isdigit()
            or not '76561197960265729' <= steam_id <= '76561202255233023'):
        return None
    owner = owner_info[0]
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?',
                          (event_id,)).fetchone()
        if (not row or row[0] != 'steam_encounter' or row[3] != owner or not row[2]
                or row[1] not in ('Defense', 'Invasion', 'Unknown')
                or (row[1] == 'Unknown' and promote_mode is None)
                or (promote_mode is not None and row[1] not in ('Unknown', promote_mode))):
            return None
        try:
            metadata = json.loads(decrypt_value(row[2]).decode('utf-8'))
        except Exception:
            return None
        if (not isinstance(metadata, dict) or metadata.get('id') != steam_id
                or any(metadata.get(key) != value for key, value in provenance.items())):
            return None
        if 'pvp_events' in metadata or '_pvp_events_scope' in metadata:
            if (metadata.get('_pvp_events_scope') != 'pvp_event_v1'
                    or not isinstance(metadata.get('pvp_events'), list)):
                return None
            if row[1] != 'Unknown':
                return metadata
        else:
            metadata.update(pvp_events=[], _pvp_events_scope='pvp_event_v1')
        con.execute('UPDATE detection_history SET metadata=?,mode=? WHERE id=?',
                    (encrypt_value(json.dumps(metadata, ensure_ascii=False)), promote_mode or row[1], event_id))
        con.commit()
    from application import steam_observation_sync
    try:
        steam_observation_sync.notify(event_id)
    except Exception:
        logging.getLogger(__name__).exception('Unable to queue PvP observation marker')
    return metadata


def append_pvp_events(provenance, records, *, subject_ref=None, host_ref=None):
    """Append one participant-specific PvP event atomically.

    Local history IDs are evidence references, never network fields. A
    caller may enrich an existing event with a newly identified subject, but
    cannot change its episode, role, time, participant result or provenance.
    Return the current metadata by local ID, or None without any writes.
    """
    from application.pvp_event_rules import _outcome, validate_wire_event

    owner_info = _pvp_owner(provenance)
    if not owner_info or not isinstance(records, list) or not records or len(records) > 16:
        return None
    owner, local_only, events_field, scope_field, refs_field, expected_scope = owner_info

    def reference(value):
        if value is None:
            return True
        return (isinstance(value, tuple) and len(value) == 2
                and type(value[0]) is int and value[0] > 0
                and isinstance(value[1], str) and len(value[1]) == 17
                and value[1].isascii() and value[1].isdigit()
                and '76561197960265729' <= value[1] <= '76561202255233023')

    if not reference(subject_ref) or not reference(host_ref):
        return None

    shared_keys = ('event_id', 'event_type', 'occurred_at', 'reporter_role',
                   'reporter_outcome', 'reporter_duration_seconds',
                   'subject_role', 'subject_steam_id', 'subject_is_reporter', 'reason')
    local_ids, steam_ids, prepared, shared = set(), set(), [], None
    for record in records:
        if not isinstance(record, dict) or set(record) != {'event_id', 'steam_id', 'result'}:
            return None
        local_id, steam_id, result = record['event_id'], record['steam_id'], record['result']
        if (type(local_id) is not int or local_id <= 0 or local_id in local_ids
                or not reference((local_id, steam_id)) or steam_id in steam_ids
                or not validate_wire_event(result)):
            return None
        current_shared = tuple(result[key] for key in shared_keys)
        if shared is not None and current_shared != shared:
            return None
        shared = current_shared
        local_ids.add(local_id)
        steam_ids.add(steam_id)
        prepared.append((local_id, steam_id, dict(result)))

    event = prepared[0][2]
    if ((event['subject_steam_id'] is None) != (subject_ref is None)
            or (subject_ref is not None and subject_ref[1] != event['subject_steam_id'])):
        return None
    if event['subject_is_reporter'] and subject_ref is not None:
        return None
    if event['event_type'] == 'death':
        if (event['subject_role'] == 'unknown'
                or (event['subject_is_reporter'] and event['reporter_role'] != event['subject_role'])):
            return None
        if (event['subject_role'] == 'host' and event['reporter_role'] != 'invader'
                and not any(result['participant_role'] == 'invader' for _, _, result in prepared)):
            return None
        known = event['subject_is_reporter'] or event['subject_steam_id'] is not None
        expected_reporter = {
            _outcome(event['reporter_role'], event['subject_role'], event['subject_is_reporter'],
                     subject_known=known, survives_subject=survives)
            for survives in (False, True)
        }
        if event['reporter_role'] == 'host' and event['subject_role'] == 'invader' and not known:
            expected_reporter = {None}
        if event['reporter_outcome'] not in expected_reporter:
            return None
        for _, steam_id, result in prepared:
            is_subject = not event['subject_is_reporter'] and event['subject_steam_id'] == steam_id
            if is_subject and result['participant_role'] != event['subject_role']:
                return None
            # The caller freezes evidence of survival for same-role neutral
            # lines. This layer independently verifies the score matrix.
            expected = _outcome(result['participant_role'], event['subject_role'], is_subject,
                                subject_known=known, survives_subject=True)
            if result['outcome'] != expected:
                return None

    updates, current_rows, mode = {}, {}, None
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        reference_rows = {}

        def load_observation(local_id, steam_id, *, allow_unknown=False):
            row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?',
                              (local_id,)).fetchone()
            if (not row or row[0] != 'steam_encounter' or not row[2]
                    or row[3] != owner
                    or row[1] not in (('Invasion', 'Defense', 'Unknown') if allow_unknown else ('Invasion', 'Defense'))):
                return None
            try:
                metadata = json.loads(decrypt_value(row[2]).decode('utf-8'))
            except Exception:
                return None
            if (not isinstance(metadata, dict) or metadata.get('id') != steam_id
                    or (not local_only and any(metadata.get(key) != value for key, value in provenance.items()))):
                return None
            return row[1], metadata

        for local_id, steam_id, result in prepared:
            found = load_observation(local_id, steam_id)
            if not found or (mode is not None and mode != found[0]):
                return None
            mode = found[0]
            reference_rows[local_id] = (steam_id, *found)
        if ((mode == 'Defense' and event['reporter_role'] != 'host')
                or (mode == 'Invasion' and event['reporter_role'] != 'invader')
                or (host_ref is not None and mode != 'Invasion')):
            return None
        if (mode == 'Defense' and event['subject_role'] == 'host'
                and not event['subject_is_reporter']):
            return None
        if (mode == 'Defense' and any(result['participant_role'] == 'host' for _, _, result in prepared)):
            return None
        if (mode == 'Invasion' and host_ref is None
                and (any(result['participant_role'] == 'host' for _, _, result in prepared)
                     or (event['subject_role'] == 'host' and event['subject_steam_id'] is not None))):
            return None
        if host_ref is not None:
            if (event['subject_role'] == 'host' and event['subject_steam_id'] is not None
                    and event['subject_steam_id'] != host_ref[1]):
                return None
            if (event['subject_role'] != 'host' and event['subject_steam_id'] == host_ref[1]):
                return None
            if any(result['participant_role'] == 'host' and steam_id != host_ref[1]
                   for _, steam_id, result in prepared):
                return None
        for ref in (subject_ref, host_ref):
            if ref is None:
                continue
            cached = reference_rows.get(ref[0])
            if cached:
                if cached[0] != ref[1]:
                    return None
                ref_mode = cached[1]
            else:
                found = load_observation(*ref, allow_unknown=True)
                if not found:
                    return None
                ref_mode = found[0]
            if ref_mode not in (mode, 'Unknown'):
                return None

        for local_id, steam_id, result in prepared:
            metadata = reference_rows[local_id][2]
            previous = metadata.get(events_field, [])
            references = metadata.get(refs_field, {})
            if (not isinstance(previous, list) or not isinstance(references, dict)
                    or metadata.get(scope_field, expected_scope) != expected_scope
                    or any(not validate_wire_event(value) for value in previous)):
                return None
            matches = [index for index, value in enumerate(previous)
                       if value['event_id'] == result['event_id']]
            if len(matches) > 1 or (not matches and len(previous) >= 256):
                return None
            old_ref = references.get(result['event_id'])
            if old_ref is not None and (subject_ref is None or old_ref != subject_ref[0]):
                return None
            if matches:
                old = previous[matches[0]]
                # Only explicitly justified enrichments are accepted here;
                # a changed score requires separate revocation.
                allowed = dict(old)
                if old['subject_steam_id'] is None and result['subject_steam_id'] is not None:
                    allowed['subject_steam_id'] = result['subject_steam_id']
                # An unknown/null participant is a transport-only entry, not
                # an invented personal result. It can become a real role and
                # result when separate evidence later identifies this peer.
                if (old['participant_role'] == 'unknown' and old['outcome'] is None
                        and result['participant_role'] != 'unknown' and result['outcome'] is not None):
                    allowed['participant_role'] = result['participant_role']
                    allowed['outcome'] = result['outcome']
                if (old['reporter_outcome'] is None and result['reporter_outcome'] == 'victory'
                        and old['reporter_role'] == 'host' and old['subject_role'] == 'invader'
                        and old['event_type'] == 'death' and subject_ref is not None):
                    allowed['reporter_outcome'] = 'victory'
                # The tracking loop can confirm a connection error shortly
                # after a generic return. Keep the same neutral event UUID;
                # no other departure reason may be rewritten by this path.
                if (old['event_type'] == 'return' and old['reason'] is None
                        and result['reason'] == 'connection_error'):
                    allowed['reason'] = 'connection_error'
                if allowed != result:
                    return None
                previous = list(previous)
                previous[matches[0]] = result
            else:
                previous = [*previous, result]
            updated = dict(metadata, **{events_field: previous, scope_field: expected_scope})
            if subject_ref is not None:
                updated[refs_field] = {**references, result['event_id']: subject_ref[0]}
            if host_ref is not None:
                if local_only:
                    local_hosts = metadata.get('_local_pvp_event_host_refs', {})
                    local_host = {'event_id': host_ref[0], 'steam_id': host_ref[1]}
                    if (not isinstance(local_hosts, dict)
                            or local_hosts.get(result['event_id']) not in (None, local_host)):
                        return None
                    updated['_local_pvp_event_host_refs'] = {**local_hosts, result['event_id']: local_host}
                else:
                    if (metadata.get('session_host') not in (None, 'peer')
                            or metadata.get('session_host_peer_id') not in (None, host_ref[1])
                            or metadata.get('_session_host_peer_event_id') not in (None, host_ref[0])):
                        return None
                    updated.update(session_host='peer', session_host_basis='steam_lobby_v1',
                                   session_host_peer_id=host_ref[1], _session_host_peer_event_id=host_ref[0])
                    # The host may already have been attached by the fight
                    # result path without a live-event scope.  The newly
                    # verified host_ref proves this event regardless; retain
                    # an existing stronger scope but supply one when absent.
                    if metadata.get('_session_host_scope') is None:
                        updated['_session_host_scope'] = 'observed_during_pvp_event_v1'
            current_rows[local_id] = updated
            if updated != metadata:
                updates[local_id] = updated
        for local_id, metadata in updates.items():
            con.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                        (encrypt_value(json.dumps(metadata, ensure_ascii=False)), local_id))
        con.commit()
    if updates and not local_only:
        from application import steam_observation_sync
        for event_id in updates:
            try:
                steam_observation_sync.notify(event_id)
            except Exception:
                logging.getLogger(__name__).exception('Unable to queue PvP participant result')
    return current_rows


def revoke_pvp_events(provenance, records):
    """Remove only specified participant events after their evidence fails.

    An explicit empty list remains scoped for a supported site to replace its
    former version. Omission is reserved for old clients with no knowledge of
    PvP events. Foreign or malformed records abort the entire transaction.
    """
    from application.pvp_event_rules import validate_wire_event

    owner_info = _pvp_owner(provenance)
    if not owner_info or not isinstance(records, list) or not records or len(records) > 256:
        return None
    owner, local_only, events_field, scope_field, refs_field, expected_scope = owner_info
    targets = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != {'event_id', 'steam_id', 'pvp_event_id'}:
            return None
        local_id, steam_id, pvp_id = record['event_id'], record['steam_id'], record['pvp_event_id']
        if (type(local_id) is not int or local_id <= 0 or not isinstance(steam_id, str)
                or len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit()
                or not '76561197960265729' <= steam_id <= '76561202255233023'):
            return None
        try:
            parsed = uuid.UUID(pvp_id)
            if parsed.version != 4 or str(parsed) != pvp_id:
                return None
        except (ValueError, TypeError, AttributeError):
            return None
        target = targets.setdefault(local_id, {'steam_id': steam_id, 'events': set()})
        if target['steam_id'] != steam_id or pvp_id in target['events']:
            return None
        target['events'].add(pvp_id)

    updates, current_rows = {}, {}
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        for local_id, target in targets.items():
            row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?',
                              (local_id,)).fetchone()
            if (not row or row[0] != 'steam_encounter' or row[1] not in ('Invasion', 'Defense')
                    or not row[2] or row[3] != owner):
                return None
            try:
                metadata = json.loads(decrypt_value(row[2]).decode('utf-8'))
            except Exception:
                return None
            if (not isinstance(metadata, dict) or metadata.get('id') != target['steam_id']
                    or (not local_only and any(metadata.get(key) != value for key, value in provenance.items()))):
                return None
            events = metadata.get(events_field, [])
            refs = metadata.get(refs_field, {})
            if (not isinstance(events, list) or not isinstance(refs, dict)
                    or metadata.get(scope_field, expected_scope) != expected_scope
                    or any(not validate_wire_event(event) for event in events)):
                return None
            remaining = [event for event in events if event['event_id'] not in target['events']]
            updated = dict(metadata)
            if len(remaining) != len(events):
                updated[events_field] = remaining
                updated[scope_field] = expected_scope
                if refs_field in metadata:
                    updated[refs_field] = {
                        key: value for key, value in refs.items() if key not in target['events']}
                if local_only and '_local_pvp_event_host_refs' in metadata:
                    hosts = metadata['_local_pvp_event_host_refs']
                    if not isinstance(hosts, dict):
                        return None
                    updated['_local_pvp_event_host_refs'] = {
                        key: value for key, value in hosts.items() if key not in target['events']}
                updates[local_id] = updated
            current_rows[local_id] = updated
        for local_id, metadata in updates.items():
            con.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                        (encrypt_value(json.dumps(metadata, ensure_ascii=False)), local_id))
        con.commit()
    if updates and not local_only:
        from application import steam_observation_sync
        for event_id in updates:
            try:
                steam_observation_sync.notify(event_id)
            except Exception:
                logging.getLogger(__name__).exception('Unable to queue PvP participant revocation')
    return current_rows


def append_defense_participant_results(provenance, records):
    """Append one proven death to every participant atomically, or none."""
    if (not isinstance(provenance, dict) or not isinstance(provenance.get('_directory_character'), str)
            or not isinstance(provenance.get('_directory_origin'), str)
            or not isinstance(records, list) or not records or len(records) > 16):
        return None
    prepared = []
    local_ids, remote_ids, death_id, occurred_at = set(), set(), None, None
    for record in records:
        if not isinstance(record, dict) or set(record) != {'event_id', 'steam_id', 'result'}:
            return None
        local_id, steam_id, result = record['event_id'], record['steam_id'], record['result']
        if (type(local_id) is not int or local_id <= 0 or local_id in local_ids
                or not isinstance(steam_id, str) or not steam_id.isascii() or not steam_id.isdigit()
                or len(steam_id) != 17 or steam_id in remote_ids
                or not isinstance(result, dict)
                or set(result) != {'event_id', 'role', 'outcome', 'basis', 'occurred_at'}
                or result.get('basis') != 'defense_death_inference_v1'
                or (result.get('role'), result.get('outcome')) not in
                    (('invader', 'defeat'), ('ally', 'victory'), ('hunter', 'victory'))):
            return None
        try:
            parsed = uuid.UUID(result['event_id'])
            stamp = datetime.strptime(result['occurred_at'], '%Y-%m-%dT%H:%M:%SZ')
        except (ValueError, TypeError, AttributeError):
            return None
        if (parsed.version != 4 or str(parsed) != result['event_id']
                or stamp.strftime('%Y-%m-%dT%H:%M:%SZ') != result['occurred_at']):
            return None
        if death_id is not None and (death_id != result['event_id'] or occurred_at != result['occurred_at']):
            return None
        death_id, occurred_at = result['event_id'], result['occurred_at']
        local_ids.add(local_id)
        remote_ids.add(steam_id)
        prepared.append((local_id, steam_id, result))
    if sum(result['role'] == 'invader' for _, _, result in prepared) > 1:
        return None
    updates, current_rows = {}, {}
    with closing(_connect()) as con:
        con.execute('BEGIN IMMEDIATE')
        for local_id, steam_id, result in prepared:
            row = con.execute('SELECT kind,mode,metadata,character_id FROM detection_history WHERE id=?', (local_id,)).fetchone()
            if (not row or row[0] != 'steam_encounter' or row[1] != 'Defense' or not row[2]
                    or row[3] != provenance['_directory_character']):
                return None
            try:
                metadata = json.loads(decrypt_value(row[2]).decode('utf-8'))
            except Exception:
                return None
            if (not isinstance(metadata, dict) or metadata.get('id') != steam_id
                    or any(metadata.get(key) != value for key, value in provenance.items())):
                return None
            previous = metadata.get('participant_results', [])
            if (not isinstance(previous, list)
                    or metadata.get('_participant_results_scope', 'defense_death_inference_v1') != 'defense_death_inference_v1'
                    or any(not isinstance(value, dict) for value in previous)):
                return None
            same = [value for value in previous if value.get('event_id') == death_id]
            if len(same) > 1 or (same and same[0] != result) or (not same and len(previous) >= 256):
                return None
            if not same:
                metadata['participant_results'] = [*previous, result]
                metadata['_participant_results_scope'] = 'defense_death_inference_v1'
                updates[local_id] = metadata
            current_rows[local_id] = metadata
        for local_id, metadata in updates.items():
            con.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                        (encrypt_value(json.dumps(metadata, ensure_ascii=False)), local_id))
        con.commit()
    from application import steam_observation_sync
    for event_id in updates:
        try:
            steam_observation_sync.notify(event_id)
        except Exception:
            logging.getLogger(__name__).exception('Unable to queue defense participant result')
    return current_rows


@app.route('/detection-history', methods=['GET'])
def detection_history():
    from application import character_data_scope
    try:
        owner = character_data_scope.view_character(request.args.get('scope'))
    except character_data_scope.ScopeUnavailable as error:
        return jsonify(request='error', reason=str(error)), 400 if str(error) == 'invalid_scope' else 503
    mode = request.args.get('mode', 'all')
    if mode not in ('all', 'Arena', 'Invasion', 'Defense', 'Unknown', 'System'):
        return jsonify({'request': 'error'}), 400
    event_type = request.args.get('type', 'all')
    if event_type not in ('all', 'detection', 'steam', 'monitor'):
        return jsonify({'request': 'error'}), 400
    dates = []
    for name in ('from_date', 'to_date'):
        value = request.args.get(name, '')
        if value:
            try:
                if datetime.strptime(value, '%Y-%m-%d').strftime('%Y-%m-%d') != value:
                    raise ValueError
            except ValueError:
                return jsonify({'request': 'error'}), 400
        dates.append(value)
    if dates[0] and dates[1] and dates[0] > dates[1]:
        return jsonify({'request': 'error'}), 400
    query = request.args.get('q', '').strip()
    if len(query) > 100:
        return jsonify({'request': 'error'}), 400
    query = query.casefold()
    if request.args.get('summary', '0') not in ('0', '1'):
        return jsonify({'request':'error'}), 400
    summary = HistorySummary() if request.args.get('summary') == '1' else None
    try:
        before = int(request.args.get('before', '0'))
    except ValueError:
        return jsonify({'request': 'error'}), 400
    if before < 0:
        return jsonify({'request': 'error'}), 400
    archive_id = request.args.get('archive_id')
    if archive_id is not None:
        try:
            archive_id = int(archive_id)
        except ValueError:
            return jsonify({'request':'error'}), 400
        if archive_id <= 0:
            return jsonify({'request':'error'}), 400
    id_column = 'original_id' if archive_id is not None else 'id'
    table = 'history_archive_events' if archive_id is not None else 'detection_history'
    conditions, params = ["kind != 'steam_suppressed'", 'character_id IS ?'], [owner]
    if archive_id is not None:
        conditions.append('archive_id=?')
        params.append(archive_id)
    if mode == 'System' and archive_id is not None:
        # Some old archives stored tracking starts as ordinary detections.
        conditions.append("(mode='System' OR kind IN ('detection','monitor_start','monitor_stop','monitor_error'))")
    elif mode != 'all':
        conditions.append('mode=?')
        params.append(mode)
    if dates[0]:
        conditions.append('recorded_at>=?')
        params.append(dates[0] + ' 00:00:00')
    if dates[1]:
        conditions.append('recorded_at<=?')
        params.append(dates[1] + ' 23:59:59.999999')
    if event_type == 'steam':
        conditions.append("kind GLOB 'steam_*'")
    elif event_type in ('detection', 'monitor'):
        # Legacy archived starts can still be stored as detection messages.
        conditions.append("kind IN ('detection','monitor_start','monitor_stop','monitor_error')")
    if before and summary is None:
        conditions.append(id_column + '<?')
        params.append(before)
    where = ' WHERE ' + ' AND '.join(conditions)
    events = []
    has_more = False
    with closing(_connect()) as con:
        if archive_id is not None:
            from application import history_archive_schema
            history_archive_schema.ensure(con)
        # Feed rows and totals from the same descending scan. Release the
        # SQLite read lock between batches while searching encrypted fields.
        cursor = None
        while summary is not None or not has_more:
            page_where = where + (' AND ' + id_column + '<?' if cursor is not None else '')
            page_params = params + ([cursor] if cursor is not None else [])
            # Current history already has normalized tracking kinds. Outside
            # the visible page, ordinary totals require no encrypted payload.
            details = bool(query) or len(events) < 30
            message = 'message' if details or archive_id is not None else 'NULL'
            metadata_column = 'metadata' if details else 'NULL'
            rows = con.execute(f'SELECT {id_column},recorded_at,mode,{message},kind,{metadata_column} FROM {table}' +
                               page_where + f' ORDER BY {id_column} DESC LIMIT 128', page_params).fetchall()
            if not rows:
                break
            for row in rows:
                kind = row[4]
                in_page = not before or row[0] < before
                visible = in_page and len(events) < 30
                text = None
                if visible or query or (archive_id is not None and kind == 'detection'):
                    text = decrypt_value(row[3]).decode('utf-8')
                    if text.startswith("Let's gooo !"):
                        text, kind = 'Suivi démarré', 'monitor_start'
                category = ('steam' if kind.startswith('steam_') else
                            'monitor' if kind in ('monitor_start', 'monitor_stop', 'monitor_error') else
                            'detection' if kind == 'detection' else 'other')
                if event_type != 'all' and event_type != category:
                    continue
                event_mode = 'System' if category == 'monitor' else row[2]
                if mode != 'all' and mode != event_mode:
                    continue
                metadata = json.loads(decrypt_value(row[5]).decode('utf-8')) if (visible or query) and row[5] else None
                if query:
                    names = [text]
                    if isinstance(metadata, dict):
                        names.extend(value for key in ('name', 'opponent')
                                     if isinstance((value := metadata.get(key)), str))
                    if not any(query in value.casefold() for value in names):
                        continue
                if summary is not None:
                    summary.add(row[0], row[1], event_mode, category)
                if not in_page:
                    continue
                if not visible:
                    has_more = True
                    if summary is None:
                        break
                    continue
                event = {'id':row[0], 'date':row[1], 'mode':event_mode, 'message':text,
                         'kind':kind, 'metadata':metadata}
                if kind == 'detection' and event_mode == 'Invasion':
                    # A derived label for known complete messages only; keep the
                    # stored event and its ownership unchanged.
                    from application.ui_localization import return_notice_key
                    notice_key = return_notice_key(text)
                    if notice_key:
                        event['return_notice_key'] = notice_key
                events.append(event)
            cursor = rows[-1][0]
            if len(rows) < 128:
                break
    result = dict(request='success', events=events, has_more=has_more)
    if summary is not None:
        result['summary'] = summary.result()
    return jsonify(result)


_ALL_CHARACTERS = object()


def read_steam_history(character_id=_ALL_CHARACTERS):
    """Read active Steam encounters, optionally for one owner or unassigned."""
    condition, params = '', []
    if character_id is None:
        condition = ' AND character_id IS NULL'
    elif character_id is not _ALL_CHARACTERS:
        condition = ' AND character_id=?'
        params.append(character_id)
    with closing(_connect()) as con:
        rows = con.execute("SELECT id,recorded_at,mode,kind,metadata FROM detection_history WHERE kind='steam_encounter'" + condition + ' ORDER BY id DESC', params).fetchall()
    return [{'id':row[0], 'date':row[1], 'mode':row[2], 'event':row[3], 'steam':json.loads(decrypt_value(row[4]).decode('utf-8'))}
            for row in rows if row[4]]


def read_dominance_history(character_id):
    """Read each unambiguous arena encounter once across active and archived history.

    Copies are compared after decryption, including their owners. A reused ID
    with different content is ambiguous and cannot establish a dominance link.
    """
    candidates = """SELECT id FROM detection_history
        WHERE character_id IS ? AND kind='steam_encounter' AND mode='Arena'
        UNION SELECT original_id FROM history_archive_events
        WHERE character_id IS ? AND kind='steam_encounter' AND mode='Arena'"""
    with closing(_connect()) as con:
        rows = con.execute(
            "SELECT id,recorded_at,mode,kind,message,metadata,character_id FROM detection_history WHERE id IN (" + candidates + ") "
            "UNION ALL SELECT original_id,recorded_at,mode,kind,message,metadata,character_id FROM history_archive_events WHERE original_id IN (" + candidates + ")",
            (character_id,) * 4,
        ).fetchall()
    groups = {}
    for row in rows:
        ident, recorded_at, mode, kind, message, metadata, owner = row
        group = groups.setdefault(ident, {'copies': set(), 'invalid': False, 'steam': None})
        try:
            decoded_message = decrypt_value(message)
            steam = json.loads(decrypt_value(metadata).decode('utf-8')) if metadata else None
            canonical = json.dumps(steam, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
            group['copies'].add((recorded_at, mode, kind, decoded_message, canonical, owner))
            group['steam'] = steam
        except (InvalidToken, ValueError, TypeError, UnicodeError):
            group['invalid'] = True
    result = []
    for ident, group in groups.items():
        if group['invalid'] or len(group['copies']) != 1:
            continue
        recorded_at, mode, kind, _, _, owner = next(iter(group['copies']))
        if owner != character_id or mode != 'Arena' or kind != 'steam_encounter' or not isinstance(group['steam'], dict):
            continue
        result.append({'id': ident, 'date': recorded_at, 'mode': mode, 'event': kind,
                       'steam': group['steam']})
    return result
