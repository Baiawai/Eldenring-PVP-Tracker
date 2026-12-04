"""Potential OCR-to-Steam associations, scoped to a local character.

These are observations, never evidence for a role or combat result. Names are
attached to the encounter that produced them, so archiving and deletion keep
their ordinary history semantics.
"""
from collections import OrderedDict
from contextlib import closing
import json
import logging
import queue
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from cryptography.fernet import InvalidToken

SCOPE = 'live_ocr_steam_v1'
MAX_NAMES = 8
_pending = set()
_completed = OrderedDict()
_queue = queue.Queue(maxsize=64)
_lock = threading.Lock()
_started = False
_cache_owner = None
_cache_values = None
_cache_generation = 0
_cache_next = 0.0
_cache_running = False
_observation_generation = 0


def _namespace_key(namespace):
    if not getattr(namespace, 'network_allowed', False) or not getattr(namespace, 'origin', None):
        return ''
    prefix = getattr(namespace, 'prefix', None)
    return prefix if isinstance(prefix, str) and prefix else ''


def rotate_share_token(db, namespace, owner='*'):
    """Rotate inside the caller's existing consent transaction."""
    key = _namespace_key(namespace)
    if not key or not isinstance(owner, str) or not owner:
        return
    if not db.in_transaction:
        raise ValueError('write_transaction_required')
    from application import steam_name_consent_sync
    steam_name_consent_sync.enqueue_rotation(db, namespace, owner)
    db.execute('CREATE TABLE IF NOT EXISTS steam_game_name_authorizations (namespace TEXT NOT NULL, owner TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(namespace,owner))')
    db.execute('INSERT OR REPLACE INTO steam_game_name_authorizations(namespace,owner,token) VALUES(?,?,?)',
               (key, owner, str(uuid.uuid4())))


def _share_tokens(namespace, owner, *, create=False):
    # Store publication has a separate, explicit per-character decision. Its
    # name evidence uses the same durable epochs as the scoped observation;
    # never create or revive an authorization from an OCR worker.
    from application.leaderboard_namespaces import LeaderboardNamespace
    from application import runtime_paths
    if (namespace == LeaderboardNamespace.production() and runtime_paths.FROZEN and runtime_paths.STORE_BUILD):
        from application import steam_observation_consent as observation_consent
        from application.init import database_user
        uri = Path(database_user).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=.2)) as db:
            db.execute('BEGIN')
            if not observation_consent.publication_allowed(db, namespace, owner):
                return None
            key = observation_consent._key(namespace)
            try:
                if db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?', (key,)).fetchone():
                    return None
                rows = dict(db.execute('SELECT owner,token FROM steam_observation_authorizations WHERE namespace=? AND owner IN (?,?)',
                                       (key, '*', owner)))
            except sqlite3.Error:
                return None
            result = (rows.get('*'), rows.get(owner))
            return result if all(_valid_token(token) for token in result) else None
    key = _namespace_key(namespace)
    if not key or not isinstance(owner, str) or not owner:
        return None
    from application.init import database_user
    uri = Path(database_user).resolve().as_uri() + '?mode=rw' if create else Path(database_user).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=.2)) as db:
        db.execute('BEGIN IMMEDIATE' if create else 'BEGIN')
        if create:
            db.execute('CREATE TABLE IF NOT EXISTS steam_game_name_authorizations (namespace TEXT NOT NULL, owner TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(namespace,owner))')
            for identity in ('*', owner):
                db.execute('INSERT OR IGNORE INTO steam_game_name_authorizations(namespace,owner,token) VALUES(?,?,?)',
                           (key, identity, str(uuid.uuid4())))
        elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_game_name_authorizations'").fetchone():
            return None
        rows = dict(db.execute('SELECT owner,token FROM steam_game_name_authorizations WHERE namespace=? AND owner IN (?,?)', (key, '*', owner)))
        result = (rows.get('*'), rows.get(owner))
        if create:
            db.commit()
        return result if all(_valid_token(token) for token in result) else None


def _valid_token(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value, version=4)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def clean_name(value):
    if not isinstance(value, str) or any(unicodedata.category(c).startswith('C') for c in value):
        return ''
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    if not value or len(value) > 100 or not any(c.isalnum() for c in value):
        return ''
    if re.search(r'(?<!\d)\d{17}(?!\d)', value):
        return ''
    return value


def _valid_steam_id(value):
    return isinstance(value, str) and len(value) == 17 and value.isascii() and value.isdigit()


def _names(metadata):
    if not isinstance(metadata, dict) or metadata.get('game_names_scope') != SCOPE:
        return []
    raw = metadata.get('game_names')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_NAMES:
        return []
    result, keys = [], set()
    for item in raw:
        name = clean_name(item)
        if not name or name != item or name.casefold() in keys:
            return []
        keys.add(name.casefold())
        result.append(name)
    return result


def shareable_names(metadata, tokens):
    """Return only names separately authorized when their OCR was observed."""
    if (not isinstance(metadata, dict) or metadata.get('_shared_game_names_scope') != SCOPE
            or not isinstance(tokens, tuple) or len(tokens) != 2
            or tuple(metadata.get('_shared_game_names_tokens') or ()) != tokens):
        return []
    local = _names(metadata)
    shared = metadata.get('_shared_game_names')
    if not isinstance(shared, list) or not 1 <= len(shared) <= MAX_NAMES:
        return []
    if any(not isinstance(value, str) or value not in local for value in shared):
        return []
    if len({value.casefold() for value in shared}) != len(shared):
        return []
    return list(shared)


def _decode(value):
    from application.secur import decrypt_value
    decoded = decrypt_value(value)
    return json.loads(decoded.decode('utf-8') if isinstance(decoded, bytes) else decoded)


def store_name(event_id, steam_id, owner, name, *, shared_provenance=None, shared_tokens=None, on_saved=None,
               generation=None):
    """Merge one direct OCR observation atomically into its original event."""
    from application import detection_history
    from application.secur import encrypt_value
    name = clean_name(name)
    if type(event_id) is not int or event_id <= 0 or not _valid_steam_id(steam_id) or not isinstance(owner, str) or not owner or not name:
        return False
    with closing(detection_history._connect()) as db:
        db.execute('BEGIN IMMEDIATE')
        # A purge/restore can run while this asynchronous task waits for the
        # database. Once the write lock is held, stale tasks must abort.
        with _lock:
            if generation is not None and generation != _observation_generation:
                return False
        row = db.execute('SELECT kind,metadata,character_id FROM detection_history WHERE id=?', (event_id,)).fetchone()
        if not row or row[0] != 'steam_encounter' or row[2] != owner or not row[1]:
            return False
        try:
            data = _decode(row[1])
        except (InvalidToken, ValueError, TypeError, UnicodeError):
            return False
        if not isinstance(data, dict) or data.get('id') != steam_id:
            return False
        before = json.dumps(data, ensure_ascii=False, sort_keys=True)
        old = _names(data)
        if ('game_names' in data or 'game_names_scope' in data) and not old:
            return False
        old_shared = shareable_names(data, shared_tokens)
        existing = next((value for value in old if value.casefold() == name.casefold()), None)
        name = existing or name
        data['game_names'] = ([name] + [value for value in old if value.casefold() != name.casefold()])[:MAX_NAMES]
        data['game_names_scope'] = SCOPE
        shared = [value for value in old_shared if value in data['game_names']]
        if (isinstance(shared_provenance, dict) and
                all(isinstance(shared_provenance.get(key), str) and shared_provenance[key]
                    and data.get(key) == shared_provenance[key] for key in ('_directory_character', '_directory_origin'))
                and shared_provenance['_directory_character'] == owner
                and isinstance(shared_tokens, tuple) and len(shared_tokens) == 2
                and all(_valid_token(value) for value in shared_tokens)):
            shared = [name] + [value for value in shared if value.casefold() != name.casefold()]
        if shared_tokens is not None:
            if shared:
                data['_shared_game_names'], data['_shared_game_names_scope'] = shared[:MAX_NAMES], SCOPE
                data['_shared_game_names_tokens'] = list(shared_tokens)
            else:
                data.pop('_shared_game_names', None)
                data.pop('_shared_game_names_scope', None)
                data.pop('_shared_game_names_tokens', None)
        if json.dumps(data, ensure_ascii=False, sort_keys=True) == before:
            return True
        db.execute('UPDATE detection_history SET metadata=? WHERE id=?',
                   (encrypt_value(json.dumps(data, ensure_ascii=False)), event_id))
        db.commit()
    try:
        from application import steam_observation_sync
        steam_observation_sync.notify(event_id)
    except Exception:
        logging.getLogger(__name__).exception('Unable to queue OCR association sync')
    invalidate()
    if on_saved:
        on_saved()
    return True


def read_names(character_id):
    """Read potential names by Steam ID, newest first, from active and archived events."""
    if not isinstance(character_id, str) or not character_id:
        return {}
    from application import detection_history
    with closing(detection_history._connect()) as db:
        return _read_connection(db, character_id)


def _read_connection(db, character_id, decrypt=_decode):
    if not isinstance(character_id, str) or not character_id:
        return {}
    try:
        db.execute('BEGIN')
        candidates = """SELECT id FROM detection_history WHERE kind='steam_encounter' AND character_id IS ?
            UNION SELECT original_id FROM history_archive_events WHERE kind='steam_encounter' AND character_id IS ?"""
        active = db.execute("SELECT id,metadata,character_id,kind FROM detection_history WHERE id IN (" + candidates + ") ORDER BY id DESC", (character_id, character_id)).fetchall()
        archives = db.execute("SELECT original_id,metadata,character_id,kind FROM history_archive_events WHERE original_id IN (" + candidates + ") ORDER BY archive_id DESC,original_id DESC", (character_id, character_id)).fetchall()
    finally:
        db.rollback()
    # One restored event can have multiple copies; contradictory owners or
    # identities invalidate it, while an active copy supersedes stale archives.
    groups = {}
    invalid = set()
    for ident, encrypted, owner, kind in active + archives:
        if type(ident) is not int or ident <= 0:
            continue
        if not encrypted or kind != 'steam_encounter':
            invalid.add(ident)
            continue
        try:
            data = decrypt(encrypted)
        except (InvalidToken, ValueError, TypeError, UnicodeError):
            invalid.add(ident)
            continue
        if not isinstance(data, dict) or not _valid_steam_id(data.get('id')):
            invalid.add(ident)
            continue
        group = groups.setdefault(ident, {'owner': owner, 'sid': data['id'], 'data': data, 'conflict': False})
        if group['owner'] != owner or group['sid'] != data['id']:
            group['conflict'] = True
    result = {}
    for ident in sorted(groups, reverse=True):
        group = groups[ident]
        if ident in invalid or group['conflict'] or group['owner'] != character_id:
            continue
        names = _names(group['data'])
        if not names:
            continue
        destination = result.setdefault(group['sid'], [])
        for name in names:
            if len(destination) < MAX_NAMES and all(existing.casefold() != name.casefold() for existing in destination):
                destination.append(name)
    return result


def invalidate(*, clear_observations=False):
    global _cache_values, _cache_next, _cache_generation, _observation_generation
    with _lock:
        _cache_generation += 1
        _cache_values = None
        _cache_next = 0.0
        if clear_observations:
            _observation_generation += 1
            _completed.clear()


def wake_sync():
    """Wake the existing sender after a consent transaction has committed."""
    import sys
    sync = sys.modules.get('application.steam_observation_sync')
    notify = getattr(sync, 'notify', None)
    if callable(notify):
        notify(1)


def _refresh(owner, generation):
    global _cache_running, _cache_values, _cache_next
    try:
        from application.character_data_scope import current_character
        values = read_names(owner) if current_character() == owner else None
        if current_character() != owner:
            values = None
    except Exception:
        values = None
        logging.getLogger(__name__).exception('Unable to read potential Steam names')
    with _lock:
        _cache_running = False
        if owner == _cache_owner and generation == _cache_generation:
            _cache_values = values
            _cache_next = time.monotonic() + 60.0


def snapshot(ids, *, owner=None):
    """Return cached potential names without making the Steam reader wait for history."""
    global _cache_owner, _cache_values, _cache_generation, _cache_running, _cache_next
    if not isinstance(ids, (list, tuple, set)):
        return {}
    if not isinstance(owner, str) or not owner:
        return {}
    requested = [sid for sid in ids if _valid_steam_id(sid)]
    if not requested:
        return {}
    with _lock:
        if owner != _cache_owner:
            _cache_owner, _cache_values, _cache_next = owner, None, 0.0
            _cache_generation += 1
        if not _cache_running and time.monotonic() >= _cache_next:
            _cache_running = True
            try:
                threading.Thread(target=_refresh, args=(owner, _cache_generation), name='steam-game-name-reader', daemon=True).start()
            except Exception:
                _cache_running = False
                _cache_next = time.monotonic() + 5.0
        values = _cache_values or {}
        return {sid: list(values[sid]) for sid in requested if sid in values}


def _writer():
    while True:
        generation, event_id, sid, name, epoch, namespace, provenance, on_saved = _queue.get()
        key = (generation, event_id, sid, name, epoch)
        saved, retry = False, False
        try:
            # Selection takes this same nonblocking guard. This worker may
            # retry later; the Steam reader never waits for a database.
            import sys
            online = sys.modules.get('application.online_leaderboard')
            guard = getattr(online, '_CHARACTER_SELECTION_LOCK', None)
            if guard and guard.acquire(blocking=False):
                try:
                    with _lock:
                        current = generation == _observation_generation
                    if current:
                        from application.character_data_scope import current_character
                        owner = current_character()
                        if isinstance(owner, str) and owner:
                            # Network consent is optional for local memory. It
                            # is checked independently under both normal guards,
                            # against the epoch captured with the actual OCR.
                            network = getattr(online, '_LOCK', None)
                            authorized, tokens = None, None
                            if network and network.acquire(blocking=False):
                                try:
                                    history = sys.modules.get('application.steam_history')
                                    get_epoch = getattr(history, '_current_ping_epoch', None)
                                    get_provenance = getattr(history, '_ping_current_provenance', None)
                                    if (type(epoch) is int and callable(get_epoch) and callable(get_provenance)
                                            and get_epoch() == epoch and get_provenance(namespace) == provenance
                                            and isinstance(provenance, dict)
                                            and provenance.get('_directory_character') == owner
                                            and isinstance(provenance.get('_directory_origin'), str)):
                                        tokens = _share_tokens(namespace, owner, create=True)
                                        authorized = provenance if tokens else None
                                        retry = tokens is None
                                except (OSError, sqlite3.Error, ValueError, TypeError):
                                    retry = True
                                finally:
                                    network.release()
                            elif type(epoch) is int:
                                retry = True
                            saved = store_name(event_id, sid, owner, name,
                                               shared_provenance=authorized, shared_tokens=tokens,
                                               on_saved=on_saved, generation=generation)
                finally:
                    guard.release()
        except Exception:
            logging.getLogger(__name__).exception('Unable to save potential Steam name')
        finally:
            with _lock:
                _pending.discard(key)
                if saved and not retry:
                    _completed[key] = None
                    _completed.move_to_end(key)
                    while len(_completed) > 2048:
                        _completed.popitem(last=False)
            _queue.task_done()


def submit_candidates(candidates, on_saved=None):
    """Queue genuinely live OCR bindings after history resolved their event IDs."""
    global _started
    if not isinstance(candidates, list) or not candidates:
        return
    prepared = [(ident, sid, clean_name(name), epoch, namespace, provenance)
                for ident, sid, name, epoch, namespace, provenance in candidates]
    with _lock:
        generation = _observation_generation
        done = {(key[1], key[2], key[3], key[4]) for key in (*_pending, *_completed) if key[0] == generation}
        outstanding = [(ident, sid, name, epoch, namespace, provenance) for ident, sid, name, epoch, namespace, provenance in prepared
                       if name and (ident, sid, name, epoch) not in done]
    if not outstanding:
        return
    for event_id, sid, name, epoch, namespace, provenance in outstanding:
        if type(event_id) is not int or event_id <= 0 or not _valid_steam_id(sid) or not name:
            continue
        key = (generation, event_id, sid, name, epoch)
        with _lock:
            if generation != _observation_generation:
                return
            if key in _pending or key in _completed:
                continue
            if not _started:
                try:
                    threading.Thread(target=_writer, name='steam-game-name-writer', daemon=True).start()
                except Exception:
                    continue
                _started = True
            try:
                _queue.put_nowait((generation, event_id, sid, name, epoch, namespace, provenance, on_saved))
            except queue.Full:
                continue
            _pending.add(key)
