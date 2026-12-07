"""Explicit, retry-safe v2 leaderboard synchronization.

This module is deliberately not started automatically. The caller must hold
the leaderboard synchronization lock, verify Steam and consent, and provide
the existing authenticated transport and legacy drain functions. No save file
or Steam identifier is sent to the character API.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import inspect
import unicodedata
from urllib.error import HTTPError

from application import character_consent, character_profiles, leaderboard_characters


def _decrypt(value):
    from application.secur import decrypt_value
    return decrypt_value(value)


def _allowed(check):
    if not check():
        raise ValueError('event_consent_required')


def _call(call, allowed, method, route, payload, token, root):
    _allowed(allowed)
    try:
        return call(method, route, payload, token, root=root)
    except HTTPError as error:
        if error.code in (404, 405, 426):
            raise ValueError('server_update_required') from error
        if error.code in (409, 422):
            raise ValueError('character_sync_conflict') from error
        raise


def _write(path, callback):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            result = callback(db)
            db.commit()
            return result
        except BaseException:
            db.rollback()
            raise


def _state(path, *, namespace=None):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        return leaderboard_characters.state(db, namespace=namespace)


def _deferred_state(path, *, namespace=None):
    namespace = leaderboard_characters._namespace(namespace)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        if not leaderboard_characters._exists(db, namespace, 'leaderboard_character_deferred_state'):
            return None
        return db.execute('SELECT server,installation FROM ' + namespace.quoted('leaderboard_character_deferred_state') + ' WHERE id=1').fetchone()


def _character_ids(path, *, namespace=None):
    namespace = leaderboard_characters._namespace(namespace)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        ids = set()
        ids.update(row[0] for row in db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1') if row[0])
        ids.update(row[0] for row in db.execute('SELECT DISTINCT character_id FROM ' + namespace.quoted('leaderboard_character_events')))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_stats'").fetchone():
            ids.update(row[0] for row in db.execute('SELECT DISTINCT character_id FROM tracker_character_stats'))
    return sorted(ids)


def _character_allowed(path, character_id, *, namespace=None):
    """Check the current per-character decision without creating a database."""
    try:
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
            return character_consent.allowed(db, character_id, namespace=namespace)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False


def _character_check(path, character_id, allowed, *, namespace=None):
    return bool(allowed() and _character_allowed(path, character_id, namespace=namespace))


def _selected_id(path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
    if not row or not row[0]:
        raise ValueError('character_selection_required')
    return row[0]


def _pending_legacy_adoption_acknowledged(path, root, installation, *, namespace=None):
    """Verify the exact frozen import and its old queue were acknowledged."""
    namespace = leaderboard_characters._namespace(namespace)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        excluded = (' AND NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_withdrawn_events') + ' w WHERE w.event_id=o.event_id)'
                    if leaderboard_characters._exists(db, namespace, 'leaderboard_character_withdrawn_events') else '')
        pending = db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o '
                             'JOIN ' + namespace.quoted('leaderboard_character_legacy_events') + ' l ON l.event_id=o.event_id '
                             'WHERE NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_matches') + ' m '
                             'WHERE m.match_id=o.match_id AND m.consented=0)' + excluded + ' LIMIT 1').fetchone()
        has_baseline = leaderboard_characters._exists(db, namespace, 'leaderboard_baseline_state')
        baseline = db.execute('SELECT complete,server,installation FROM ' + namespace.quoted('leaderboard_baseline_state') + ' WHERE id=1').fetchone() if has_baseline else None
    return not pending and baseline == (1, root, installation)


def _rows(path, character_id, baseline_only, *, namespace=None):
    namespace = leaderboard_characters._namespace(namespace)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        withdrawn = leaderboard_characters._exists(db, namespace, 'leaderboard_character_withdrawn_events')
        blocked = (' AND NOT EXISTS (SELECT 1 FROM ' + namespace.quoted('leaderboard_character_withdrawn_events') + ' w WHERE w.event_id=o.event_id)'
                   if withdrawn else '')
        if baseline_only:
            query = ('SELECT o.event_id,o.match_id,o.mode,o.kind,o.occurred_at FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o '
                     'JOIN ' + namespace.quoted('leaderboard_character_events') + ' c ON c.event_id=o.event_id '
                     'JOIN ' + namespace.quoted('leaderboard_character_matches') + ' m ON m.match_id=o.match_id AND m.character_id=c.character_id AND m.consented=1 '
                     'JOIN ' + namespace.quoted('leaderboard_character_baseline_events') + ' b ON b.event_id=o.event_id AND b.character_id=c.character_id '
                     'WHERE c.character_id=?' + blocked + ' ORDER BY o.rowid LIMIT 100')
        else:
            query = ('SELECT o.event_id,o.match_id,o.mode,o.kind,o.occurred_at FROM ' + namespace.quoted('leaderboard_event_outbox') + ' o '
                     'JOIN ' + namespace.quoted('leaderboard_character_events') + ' c ON c.event_id=o.event_id '
                     'JOIN ' + namespace.quoted('leaderboard_character_matches') + ' m ON m.match_id=o.match_id AND m.character_id=c.character_id AND m.consented=1 '
                     'WHERE c.character_id=?' + blocked + ' ORDER BY o.rowid LIMIT 100')
        return db.execute(query, (character_id,)).fetchall()


def _events(rows, character_id):
    try:
        return [{'event_id': row[0], 'match_id': row[1], 'character_id': character_id,
                 'mode': _decrypt(row[2]).decode('utf-8'),
                 'kind': _decrypt(row[3]).decode('utf-8'),
                 'occurred_at': _decrypt(row[4]).decode('utf-8')} for row in rows]
    except Exception as exc:
        raise ValueError('event_conflict') from exc


def _send_events(path, character_id, root, token, call, allowed, *, baseline_only, namespace=None):
    while True:
        _allowed(lambda: _character_check(path, character_id, allowed, namespace=namespace))
        rows = _rows(path, character_id, baseline_only, namespace=namespace)
        if not rows:
            return
        events = _events(rows, character_id)
        _write(path, lambda db: character_consent.record_submitted_starts(db, character_id, 'character', events, namespace=namespace))
        result = _call(call, lambda: _character_check(path, character_id, allowed, namespace=namespace),
                       'POST', 'remote:character_events', {'events': events}, token, root)
        requested = [row[0] for row in rows]
        accepted = result.get('accepted') if isinstance(result, dict) else None
        _write(path, lambda db: leaderboard_characters.acknowledge_events(
            db, character_id, requested, accepted, baseline_only=baseline_only, namespace=namespace))



def _withdrawn_matches(path, character_id, source, *, namespace=None):
    namespace = leaderboard_characters._namespace(namespace)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        if not leaderboard_characters._exists(db, namespace, 'leaderboard_character_submitted_matches'):
            return []
        return [row[0] for row in db.execute(
            'SELECT match_id FROM ' + namespace.quoted('leaderboard_character_submitted_matches') + ' '
            'WHERE character_id=? AND source=? AND withdrawn=1 ORDER BY match_id', (character_id, source))]


def _close_withdrawn(path, character_id, source, capabilities, root, token, call, allowed, *, namespace=None):
    namespace = leaderboard_characters._namespace(namespace)
    while True:
        matches = _withdrawn_matches(path, character_id, source, namespace=namespace)[:100]
        if not matches:
            return
        if 'character_withdrawn_match_close_v1' not in capabilities:
            raise ValueError('server_update_required')
        result = _call(call, lambda: _character_check(path, character_id, allowed, namespace=namespace), 'POST',
                       'remote:withdrawn_close',
                       {'character_id': character_id, 'source': source, 'match_ids': matches}, token, root)
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise ValueError('character_sync_conflict')
        _write(path, lambda db: db.executemany(
            'DELETE FROM ' + namespace.quoted('leaderboard_character_submitted_matches') + ' WHERE character_id=? AND source=? AND withdrawn=1 AND match_id=?',
            [(character_id, source, match) for match in matches]))


def _require_scoped_callback(callback, positional_count):
    """Reject legacy callbacks that cannot explicitly receive an origin scope."""
    if not callable(callback):
        raise ValueError('scoped_callback_required')
    try:
        signature = inspect.signature(callback)
        parameter = signature.parameters.get('namespace')
    except (TypeError, ValueError) as exc:
        raise ValueError('scoped_callback_required') from exc
    if parameter is None or parameter.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
        raise ValueError('scoped_callback_required')
    try:
        signature.bind(*([None] * positional_count), namespace=None)
    except TypeError as exc:
        raise ValueError('scoped_callback_required') from exc


def _invoke_scoped(callback, namespace, *args):
    if namespace.origin is None:
        return callback(*args)
    return callback(*args, namespace=namespace)


def synchronize(path, root, installation, token, steam_id, capabilities, *, call,
                allowed, ensure_legacy_baseline, send_legacy_events, development=False,
                publish_metadata=None, character_avatar=None,
                ensure_deferred_baseline=None, send_deferred_events=None, namespace=None):
    """Synchronize only an explicitly staged installation and its characters.

    Raises without deleting pending data on unsupported servers, account
    mismatch, malformed acknowledgements, conflicts or network failures.
    Callbacks run under the caller's existing leaderboard lock.
    """
    namespace = leaderboard_characters._namespace(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise ValueError('character_sync_conflict')
    state = _state(path, namespace=namespace)
    if state is None:
        return False
    if namespace.origin is not None:
        _require_scoped_callback(ensure_legacy_baseline, 2)
        _require_scoped_callback(send_legacy_events, 2)
        for callback in (ensure_deferred_baseline, send_deferred_events):
            if callback is not None:
                _require_scoped_callback(callback, 2)
        if publish_metadata is not None:
            _require_scoped_callback(publish_metadata, 3)
    _allowed(allowed)
    # A legacy adoption publishes the historical profile and its baseline.
    # The existing server protocol cannot adopt a different profile instead.
    # Never initiate that transition without this character's own agreement.
    if not any(_character_allowed(path, ident, namespace=namespace) for ident in _character_ids(path, namespace=namespace)):
        raise ValueError('character_consent_required')
    if (not isinstance(capabilities, list) or 'character_leaderboard_v2' not in capabilities or
            'character_legacy_name_guard' not in capabilities):
        raise ValueError('server_update_required')
    deferred_capable = 'character_deferred_legacy_v1' in capabilities
    legacy_opted_in = _character_allowed(path, state['legacy_character_id'], namespace=namespace)
    if state['phase'] == 'pending' and not legacy_opted_in and not deferred_capable:
        raise ValueError('legacy_character_consent_required')
    legacy = character_profiles.get_character(path, state['legacy_character_id'])
    legacy_name = legacy.get('name')
    if not isinstance(legacy_name, str) or not legacy_name.strip() or len(legacy_name) > 74:
        raise ValueError('character_sync_conflict')
    legacy_name = legacy_name.strip()
    if development and not legacy_name.endswith(' (dev)'):
        legacy_name += ' (dev)'
    if not isinstance(steam_id, str) or legacy.get('account_id') != steam_id:
        raise ValueError('character_account_mismatch')
    selected = character_profiles.get_character(path, _selected_id(path))
    if selected.get('account_id') != steam_id:
        raise ValueError('character_account_mismatch')
    if (state['server'] and state['server'] != root) or (state['installation'] and state['installation'] != installation):
        raise ValueError('character_sync_conflict')
    rename_proof = None
    if legacy_opted_in:
        try:
            rename_proof = character_profiles.checked_legacy_rename_proof(
                path, state['legacy_character_id'], steam_id, legacy.get('name'),
                **({} if namespace.origin is None else {'namespace': namespace}))
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
            raise ValueError('character_sync_conflict') from exc
        if rename_proof and state['phase'] == 'adopted' and (
                state['server'] != root or state['installation'] != installation):
            raise ValueError('character_sync_conflict')
    adoption_name = legacy_name
    if state['phase'] == 'pending' and rename_proof and _character_check(path, state['legacy_character_id'], allowed, namespace=namespace):
        previous_name = rename_proof.get('legacy_name')
        if isinstance(previous_name, str) and previous_name.strip():
            adoption_name = previous_name.strip()
            if development and not adoption_name.endswith(' (dev)'):
                adoption_name += ' (dev)'
    local_deferred = _deferred_state(path, namespace=namespace)
    if local_deferred and local_deferred != (root, installation):
        raise ValueError('character_sync_conflict')

    remote = _call(call, allowed, 'GET', 'remote:characters', None, token, root)
    if not isinstance(remote, dict) or type(remote.get('adopted')) is not bool or not isinstance(remote.get('characters'), list):
        raise ValueError('character_sync_conflict')
    if deferred_capable and (type(remote.get('legacy_deferred')) is not bool or
                             remote.get('legacy_pending_character') not in (None, state['legacy_character_id'])):
        raise ValueError('character_sync_conflict')
    deferred = bool(remote.get('legacy_deferred')) if deferred_capable else False
    if deferred and not remote['adopted']:
        raise ValueError('character_sync_conflict')
    if local_deferred and not remote['adopted']:
        raise ValueError('character_sync_conflict')
    legacy_rows = [item for item in remote['characters'] if isinstance(item, dict) and item.get('legacy') in (True, 1)]
    if deferred and legacy_rows:
        raise ValueError('character_sync_conflict')
    if remote['adopted'] and not deferred:
        if len(legacy_rows) != 1 or legacy_rows[0].get('uuid') != state['legacy_character_id']:
            raise ValueError('character_sync_conflict')
        # A refused, already-adopted historical profile is not updated. Its
        # later rename must not block a different authorized character. Name
        # proof remains mandatory during adoption/recovery and legacy updates.
        if state['phase'] == 'pending' or legacy_opted_in:
            remote_name = legacy_rows[0].get('name')
            if not isinstance(remote_name, str) or not remote_name.strip():
                raise ValueError('legacy_remote_name_missing')
            expected_name = adoption_name if state['phase'] == 'pending' else legacy_name
            if unicodedata.normalize('NFC', remote_name).strip() != unicodedata.normalize('NFC', expected_name).strip():
                previous_names = []
                if (state['phase'] == 'adopted' and legacy_opted_in and
                        state['server'] == root and state['installation'] == installation and
                        rename_proof and _character_check(path, state['legacy_character_id'], allowed, namespace=namespace)):
                    previous_names = [rename_proof.get('legacy_name'), *rename_proof.get('previous_names', ())]
                elif (state['phase'] == 'pending' and legacy_opted_in and rename_proof and
                      state['server'] == root and state['installation'] == installation and
                      _character_check(path, state['legacy_character_id'], allowed, namespace=namespace) and
                      _pending_legacy_adoption_acknowledged(path, root, installation, namespace=namespace)):
                    previous_names = [rename_proof.get('legacy_name'), *rename_proof.get('previous_names', ())]
                acceptable = []
                for previous_name in previous_names:
                    if isinstance(previous_name, str) and previous_name.strip():
                        previous_name = previous_name.strip()
                        if development and not previous_name.endswith(' (dev)'):
                            previous_name += ' (dev)'
                        acceptable.append(unicodedata.normalize('NFC', previous_name).strip())
                if unicodedata.normalize('NFC', remote_name).strip() not in acceptable:
                    raise ValueError('legacy_remote_name_mismatch')
        if state['phase'] == 'pending':
            # A server ACK may have been lost after adoption. Only reconcile
            # when the old queue was actually acknowledged locally first.
            if (state['server'] != root or state['installation'] != installation or
                    not _pending_legacy_adoption_acknowledged(path, root, installation, namespace=namespace)):
                raise ValueError('character_sync_conflict')
            _write(path, lambda db: leaderboard_characters.mark_adopted(db, state['legacy_character_id'], root, installation, namespace=namespace))
            state['phase'] = 'adopted'
    elif state['phase'] == 'adopted':
        # A restored/changed server must never receive the historical import a
        # second time under a different identity without an explicit recovery.
        raise ValueError('character_sync_conflict')

    legacy_withdrawn = _withdrawn_matches(path, state['legacy_character_id'], 'deferred_legacy', namespace=namespace)
    if state['phase'] == 'pending' and legacy_opted_in and legacy_withdrawn and not deferred:
        if not deferred_capable or 'character_withdrawn_match_close_v1' not in capabilities:
            raise ValueError('server_update_required')
        initialized = _call(call, lambda: _character_check(path, state['legacy_character_id'], allowed, namespace=namespace),
                            'POST', 'remote:characters_initialize', {'legacy':'defer'}, token, root)
        if not isinstance(initialized, dict) or initialized.get('initialized') is not True or initialized.get('legacy_deferred') is not True:
            raise ValueError('character_sync_conflict')
        deferred = True
        _write(path, lambda db: leaderboard_characters.mark_deferred(db, root, installation, namespace=namespace))

    if state['phase'] == 'pending' and not legacy_opted_in:
        if not deferred:
            initialized = _call(call, allowed, 'POST', 'remote:characters_initialize', {'legacy':'defer'}, token, root)
            if not isinstance(initialized, dict) or initialized.get('initialized') is not True or initialized.get('legacy_deferred') is not True:
                raise ValueError('character_sync_conflict')
            deferred = True
        _write(path, lambda db: leaderboard_characters.mark_deferred(db, root, installation, namespace=namespace))

    if state['phase'] == 'pending' and legacy_opted_in:
        legacy_allowed = lambda: _character_check(path, state['legacy_character_id'], allowed, namespace=namespace)
        if deferred:
            if not callable(ensure_deferred_baseline) or not callable(send_deferred_events):
                raise ValueError('server_update_required')
            prepare_route = 'remote:deferred_prepare'
            prepare_data = {'character_id':state['legacy_character_id'], 'name':adoption_name}
        else:
            prepare_route = 'remote:adoption_prepare'
            prepare_data = {'name':adoption_name}
        prepared = _call(call, legacy_allowed, 'POST', prepare_route, prepare_data, token, root)
        if (not isinstance(prepared, dict) or prepared.get('ok') is not True or
                (deferred and prepared.get('character_id') != state['legacy_character_id'])):
            raise ValueError('character_sync_conflict')
        if deferred:
            _close_withdrawn(path, state['legacy_character_id'], 'deferred_legacy', capabilities, root, token, call, allowed, namespace=namespace)
        _write(path, lambda db: leaderboard_characters.install_frozen_legacy_baseline(db, root, installation, namespace=namespace))
        _allowed(legacy_allowed)
        _invoke_scoped(ensure_deferred_baseline if deferred else ensure_legacy_baseline, namespace, root, token)
        _allowed(legacy_allowed)
        _invoke_scoped(send_deferred_events if deferred else send_legacy_events, namespace, root, token)
        result = _call(call, legacy_allowed, 'POST', 'remote:deferred_adopt' if deferred else 'remote:adopt',
                       {'character_id': state['legacy_character_id'], 'name': adoption_name}, token, root)
        if not isinstance(result, dict) or result.get('character_id') != state['legacy_character_id'] or result.get('adopted') is not True:
            raise ValueError('character_sync_conflict')
        _write(path, lambda db: leaderboard_characters.mark_adopted(db, state['legacy_character_id'], root, installation, namespace=namespace))

    if publish_metadata is not None:
        _allowed(allowed)
        _invoke_scoped(publish_metadata, namespace, root, token, steam_id)

    for ident in _character_ids(path, namespace=namespace):
        if not _character_allowed(path, ident, namespace=namespace):
            continue
        character_allowed = lambda: _character_check(path, ident, allowed, namespace=namespace)
        profile = character_profiles.get_character(path, ident)
        if profile.get('account_id') != steam_id:
            # Do not publish profiles belonging to another Steam account.
            continue
        name = profile.get('name')
        level = profile.get('level')
        if not isinstance(name, str) or not name.strip() or len(name) > 74 or type(level) is not int or not 1 <= level <= 713:
            raise ValueError('character_sync_conflict')
        name = name.strip()
        if development and not name.endswith(' (dev)'):
            name += ' (dev)'
        payload = {'name': name, 'level': level}
        if character_avatar is not None:
            _allowed(character_allowed)
            avatar = character_avatar(path, ident)
            # An unavailable local image must never erase a server avatar.
            if avatar:
                payload['avatar'] = avatar
        result = _call(call, character_allowed, 'PUT', 'remote:character/' + ident,
                       payload, token, root)
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise ValueError('character_sync_conflict')
        _close_withdrawn(path, ident, 'character', capabilities, root, token, call, allowed, namespace=namespace)
        _allowed(character_allowed)
        baseline = _write(path, lambda db: leaderboard_characters.freeze_baseline(db, ident, namespace=namespace))
        if baseline is not None:
            _send_events(path, ident, root, token, call, allowed, baseline_only=True, namespace=namespace)
            result = _call(call, character_allowed, 'POST', 'remote:character_baseline', baseline, token, root)
            if not isinstance(result, dict) or result.get('import_id') != baseline['import_id']:
                raise ValueError('baseline_conflict')
            _write(path, lambda db: leaderboard_characters.complete_baseline(db, ident, baseline['import_id'], namespace=namespace))
        _send_events(path, ident, root, token, call, allowed, baseline_only=False, namespace=namespace)
    return True
