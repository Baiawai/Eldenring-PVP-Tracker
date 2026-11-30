"""Persistent local history of messages emitted by the detection counter."""
import json
import sqlite3
import sys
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
            values.append(encrypt_value(json.dumps(metadata, ensure_ascii=False)))
        values.append(event_id)
        cursor = con.execute('UPDATE detection_history SET ' + ','.join(fields) + ' WHERE id=?', values)
        con.commit()
        if cursor.rowcount == 1 and isinstance(metadata, dict) and 'id' in metadata:
            from application import steam_observation_sync
            steam_observation_sync.notify(event_id)
        return cursor.rowcount == 1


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
    if mode != 'all':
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
    if before:
        conditions.append(id_column + '<?')
        params.append(before)
    where = ' WHERE ' + ' AND '.join(conditions)
    events = []
    with closing(_connect()) as con:
        if archive_id is not None:
            from application import history_archive_schema
            history_archive_schema.ensure(con)
        # Text and metadata are encrypted. Scan small batches without a plaintext
        # index, continuing until the next matching page is known or exhausted.
        cursor = None
        while len(events) < 31:
            page_where = where + (' AND ' + id_column + '<?' if cursor is not None else '')
            page_params = params + ([cursor] if cursor is not None else [])
            rows = con.execute('SELECT ' + id_column + ',recorded_at,mode,message,kind,metadata FROM ' + table + page_where +
                               ' ORDER BY ' + id_column + ' DESC LIMIT 128', page_params).fetchall()
            if not rows:
                break
            for row in rows:
                text = decrypt_value(row[3]).decode('utf-8')
                kind = row[4]
                if text.startswith("Let's gooo !"):
                    text, kind = 'Suivi démarré', 'monitor_start'
                category = ('steam' if kind.startswith('steam_') else
                            'monitor' if kind in ('monitor_start', 'monitor_stop', 'monitor_error') else
                            'detection' if kind == 'detection' else 'other')
                if event_type != 'all' and event_type != category:
                    continue
                metadata = json.loads(decrypt_value(row[5]).decode('utf-8')) if row[5] else None
                if query:
                    names = [text]
                    if isinstance(metadata, dict):
                        names.extend(value for key in ('name', 'opponent')
                                     if isinstance((value := metadata.get(key)), str))
                    if not any(query in value.casefold() for value in names):
                        continue
                event_mode = 'System' if category == 'monitor' else row[2]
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
                if len(events) == 31:
                    break
            cursor = rows[-1][0]
            if len(rows) < 128:
                break
    return jsonify({'request':'success', 'events':events[:30], 'has_more':len(events)>30})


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
