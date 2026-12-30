"""Capture a Store observation's authorization without sending it.

This module is not wired into the Store transport. The caller must hold the
character-selection and network guards through the surrounding transaction.
"""
import hmac
import re
import sqlite3

from application import runtime_paths, steam_observation_consent
from application.leaderboard_namespaces import LeaderboardNamespace, active_namespace

_STORE_ORIGIN = 'https://eldenringpvp.com'


def capture_on_connection(db, namespace, *, schema='main', settings_schema='main', retry_database_errors=False):
    """Return immutable provenance only for a currently consented Store owner."""
    if (not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD or
            namespace != LeaderboardNamespace.production() or not isinstance(db, sqlite3.Connection) or
            not db.in_transaction or not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema) or
            not isinstance(settings_schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', settings_schema)):
        return None
    try:
        from application import character_bundle_consent, character_data_scope
        owner = character_data_scope.current_character_on_connection(db, schema, namespace=namespace)
        if not steam_observation_consent._uuid(owner):
            return None
        prefix = '"' + schema + '".'
        settings_prefix = '"' + settings_schema + '".'
        settings = db.execute('SELECT enabled,delete_pending,event_permission,uuid,token,server_url,server_consent_url FROM '
                              + settings_prefix + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        if (not settings or any(type(value) is not int for value in settings[:3]) or
                settings[:3] != (1, 0, 1) or
                not steam_observation_consent._uuid(settings[3]) or not settings[4] or
                settings[5] != _STORE_ORIGIN or settings[6] != _STORE_ORIGIN):
            return None
        if not character_bundle_consent.allows_identity(
                db, owner, settings[5], settings[3], namespace=namespace, schema=schema,
                retry_database_errors=retry_database_errors):
            return None
        protocol = db.execute('SELECT phase,server,installation FROM ' + prefix +
                              namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
        if (not protocol or protocol[0] not in ('pending', 'adopted') or
                (protocol[1] and protocol[1] != _STORE_ORIGIN) or
                (protocol[2] and protocol[2] != settings[3]) or
                (protocol[0] == 'adopted' and (protocol[1], protocol[2]) != (_STORE_ORIGIN, settings[3]))):
            return None
        permission = db.execute('SELECT allowed FROM ' + prefix + namespace.quoted('leaderboard_character_consent') +
                                ' WHERE character_id=?', (owner,)).fetchone()
        if not permission or type(permission[0]) is not int or permission[0] != 1:
            return None
        if not steam_observation_consent.publication_allowed(db, namespace, owner, schema=schema):
            return None
        pending = db.execute('SELECT 1 FROM ' + prefix +
                             'steam_observation_global_withdrawal WHERE namespace=?',
                             (steam_observation_consent._key(namespace),)).fetchone()
        if pending:
            return None
        tokens = dict(db.execute('SELECT owner,token FROM ' + prefix +
                                 'steam_observation_authorizations WHERE namespace=? AND owner IN (?,?)',
                                 (steam_observation_consent._key(namespace), '*', owner)))
        epochs = (tokens.get('*'), tokens.get(owner))
        key = steam_observation_consent.provenance_key(namespace, settings[3], owner, epochs)
        return {'character_id': owner, 'origin_key': key, 'epochs': epochs}
    except (sqlite3.Error, ValueError, TypeError, AttributeError) as error:
        if retry_database_errors:
            cause = error
            while cause is not None:
                if isinstance(cause, sqlite3.Error):
                    raise cause
                cause = cause.__cause__
        return None


def scope_for_metadata(namespace, installation, metadata, owner, grants):
    """Return acknowledged epochs only when they match capture-time evidence."""
    if (not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD or
            namespace != LeaderboardNamespace.production() or not isinstance(metadata, dict) or
            not isinstance(grants, dict) or not steam_observation_consent._uuid(owner) or
            metadata.get('_directory_character') != owner):
        return None
    epochs = grants.get(owner)
    try:
        expected = steam_observation_consent.provenance_key(namespace, installation, owner, epochs)
    except (ValueError, TypeError):
        return None
    recorded = metadata.get('_directory_origin')
    if not isinstance(recorded, str) or not re.fullmatch(r'[0-9a-f]{64}', recorded) or not hmac.compare_digest(recorded, expected):
        return None
    return epochs


def batch_uses_acknowledged_epochs(items, grants):
    """Reject a stale or unscoped batch after re-reading acknowledged grants."""
    if not isinstance(items, list) or not items or not isinstance(grants, dict):
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        owner = item.get('observation_character_id')
        if not steam_observation_consent._uuid(owner):
            return False
        epochs = grants.get(owner)
        if (not isinstance(epochs, tuple) or len(epochs) != 2 or
                not all(steam_observation_consent._uuid(epoch) for epoch in epochs) or
                (item.get('observation_global_epoch'), item.get('observation_character_epoch')) != epochs):
            return False
        if ('game_names' in item and
                (item.get('game_names_character_id') != owner or
                 (item.get('game_names_global_epoch'), item.get('game_names_character_epoch')) != epochs)):
            return False
    return True


class CharacterSelectionBusy(RuntimeError):
    """The selected-character guard is temporarily owned by another operation."""

    def __init__(self):
        super().__init__('character_selection_busy')


def send_guarded(items, *, selection_lock, synchronization_lock, context, current_context,
                 acknowledged_grants, send_scoped_v2):
    """Send only through a caller-supplied V2 transport after locked revalidation.

    The caller must enforce the fixed Store origin and use the dedicated V2
    operation without fallback to an older endpoint. No transport is enabled
    or selected by this function.
    """
    if not selection_lock.acquire(blocking=False):
        raise CharacterSelectionBusy()
    try:
        with synchronization_lock:
            if not context or current_context() != context:
                raise ValueError('participation_changed')
            if not batch_uses_acknowledged_epochs(items, acknowledged_grants()):
                raise ValueError('observation_consent_changed')
            result = send_scoped_v2(items)
            if not isinstance(result, dict) or result.get('observation_consent_supported') is not True:
                raise ValueError('observation_consent_capability_missing')
            return result
    finally:
        selection_lock.release()


def request_scoped_v2(payload, *, expected_steam_id=None):
    """Use only the fixed Store origin and the dedicated, no-fallback operation.

    This transport is not started by the application. Callers must acquire
    the relevant guards and revalidate consent immediately before invoking it.
    """
    if (not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD or
            active_namespace() != LeaderboardNamespace.production()):
        raise ValueError('store_observation_transport_unavailable')
    if not isinstance(payload, dict) or set(payload) not in ({'observations'}, {'observation_consent'}, {'game_name_consent'}):
        raise ValueError('invalid_observation_payload')
    requires_identity = 'observations' in payload
    if 'observations' in payload:
        items = payload['observations']
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise ValueError('invalid_observation_payload')
        for item in items:
            if (not isinstance(item, dict) or
                    not all(steam_observation_consent._uuid(item.get(key)) for key in
                            ('observation_character_id', 'observation_global_epoch', 'observation_character_epoch'))):
                raise ValueError('invalid_observation_payload')
    else:
        command = payload.get('observation_consent', payload.get('game_name_consent'))
        if not isinstance(command, dict) or command.get('action') not in (
                'grant_global', 'revoke_global', 'grant_character', 'revoke_character'):
            raise ValueError('invalid_observation_payload')
        character = command['action'].endswith('_character')
        requires_identity = command['action'].startswith('grant_')
        required = {'action', 'global_epoch'} | ({'character_id', 'character_epoch'} if character else set())
        if (set(command) != required or not steam_observation_consent._uuid(command.get('global_epoch')) or
                (character and (not steam_observation_consent._uuid(command.get('character_id')) or
                                not steam_observation_consent._uuid(command.get('character_epoch'))))):
            raise ValueError('invalid_observation_payload')
    if requires_identity:
        if (not isinstance(expected_steam_id, str) or not re.fullmatch(r'[0-9]{17}', expected_steam_id) or
                not '76561197960265729' <= expected_steam_id <= '76561202255233023'):
            raise ValueError('steam_identity_unavailable')
        wire = dict(payload, expected_steam_id=expected_steam_id)
    else:
        if expected_steam_id is not None:
            raise ValueError('invalid_observation_payload')
        wire = payload
    from application import online_leaderboard as online
    if online._base_url() != _STORE_ORIGIN:
        raise ValueError('server_not_allowed')
    token = online._stored_token(_STORE_ORIGIN, namespace=LeaderboardNamespace.production())
    result = online._call('POST', 'remote:observations_scoped', wire, token, root=_STORE_ORIGIN)
    if requires_identity and (not isinstance(result, dict) or result.get('expected_steam_id') != expected_steam_id):
        raise ValueError('steam_identity_not_confirmed')
    return result
