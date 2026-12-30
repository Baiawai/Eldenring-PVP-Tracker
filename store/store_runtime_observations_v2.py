"""Prepared Store-only observation worker; activation is deliberately gated.

This module is not installed as the Store observation policy yet. All network
operations use the scoped V2 contract and the fixed Store origin. Existing
Store and development transports remain unchanged until integration tests pass.
"""
import hashlib
import logging
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import threading
import time

from application import runtime_paths, steam_observation_consent as consent
from application import steam_observation_export as export, steam_observation_store_scope as scope
from application.leaderboard_namespaces import LeaderboardNamespace
from application.secur import decrypt_value

TRANSPORT_ENABLED = False
_ORIGIN = 'https://eldenringpvp.com'
_wake = threading.Event()
_lock = threading.Lock()
_started = False
_priority = None


def publication_available():
    return bool(TRANSPORT_ENABLED and runtime_paths.FROZEN and runtime_paths.STORE_BUILD)


def _namespace(namespace):
    candidate = LeaderboardNamespace.production() if namespace is None else namespace
    return candidate if candidate == LeaderboardNamespace.production() else None


def _settings_alias(db):
    """Attach the settings DB read-only; never replace an existing attachment."""
    from application import init
    target = Path(init.database_setting).resolve()
    existing = {row[1]: row[2] for row in db.execute('PRAGMA database_list')}
    if 'store_observation_settings' in existing:
        return Path(existing['store_observation_settings']).resolve() == target
    db.execute('ATTACH DATABASE ? AS store_observation_settings', (target.as_uri() + '?mode=ro',))
    return True


def capture_provenance_on_connection(db, namespace, *, schema='main', retry_database_errors=False):
    if not TRANSPORT_ENABLED or _namespace(namespace) is None:
        return None
    try:
        if not _settings_alias(db):
            return None
        return scope.capture_on_connection(db, namespace, schema=schema,
                                           settings_schema='store_observation_settings',
                                           retry_database_errors=retry_database_errors)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        if retry_database_errors:
            raise
        return None


def capture_provenance(namespace=None):
    if not TRANSPORT_ENABLED or _namespace(namespace) is None:
        return None
    from application import init
    try:
        with closing(sqlite3.connect(Path(init.database_user).resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
            if not _settings_alias(db):
                return None
            db.execute('BEGIN')
            return scope.capture_on_connection(db, LeaderboardNamespace.production(),
                                               settings_schema='store_observation_settings')
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def capture_provenance_for_retry(namespace=None):
    if not TRANSPORT_ENABLED or _namespace(namespace) is None:
        return None
    from application import init
    with closing(sqlite3.connect(Path(init.database_user).resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
        if not _settings_alias(db):
            return None
        db.execute('BEGIN')
        return scope.capture_on_connection(db, LeaderboardNamespace.production(),
                                           settings_schema='store_observation_settings',
                                           retry_database_errors=True)


def capture_character():
    proof = capture_provenance()
    return proof['character_id'] if proof else False


def capture_character_for_retry():
    proof = capture_provenance_for_retry()
    return proof['character_id'] if proof else False


def notify(event_id):
    global _priority
    if type(event_id) is int and event_id > 0:
        with _lock:
            _priority = event_id if _priority is None else min(_priority, event_id)
    _wake.set()


def conflict_count(context):
    """Count unresolved conflicts without creating storage or exposing IDs."""
    if not isinstance(context, (tuple, list)) or len(context) < 2:
        return 0
    origin, installation = context[:2]
    if origin != _ORIGIN or not consent._uuid(installation):
        return None
    try:
        path = runtime_paths.data_dir() / 'steam-observation-sync.db'
        if not path.is_file():
            return 0
        key = hashlib.sha256((origin + '\0' + installation).encode()).hexdigest()
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_conflict'").fetchone():
                return 0
            from application import init
            return export.visible_conflict_count(db, getattr(init, 'database_capture', None), key)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def _settings_context():
    from application import online_leaderboard as online
    if (not TRANSPORT_ENABLED or not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD or
            online._base_url() != _ORIGIN):
        return None
    enabled, ident, token, pending, server = online._settings()
    if not consent._uuid(ident) or not token or server != _ORIGIN:
        return None
    return ident, bool(enabled), bool(pending)


def _context():
    from application import character_bundle_consent, init, online_leaderboard as online
    state = _settings_context()
    if not state or not state[1] or state[2] or not online._event_permission():
        return None
    proof = capture_provenance()
    if not proof:
        return None
    installation = state[0]
    try:
        with closing(sqlite3.connect(Path(init.database_user).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.execute('BEGIN')
            protocol = db.execute('SELECT phase,server,installation,legacy_character_id FROM leaderboard_character_protocol WHERE id=1').fetchone()
            if not protocol or protocol[:3] != ('adopted', _ORIGIN, installation):
                return None
            selected = db.execute('SELECT selected_id,legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
            if (not selected or selected[0] != proof['character_id'] or
                    (selected[1] == 'associated' and selected[2] != protocol[3])):
                return None
            owners = {row[0] for row in db.execute('SELECT character_id FROM leaderboard_character_consent WHERE allowed=1')
                      if consent.publication_allowed(db, LeaderboardNamespace.production(), row[0]) and
                      character_bundle_consent.allows_identity(db, row[0], _ORIGIN, installation,
                                                               namespace=LeaderboardNamespace.production())}
            if proof['character_id'] not in owners:
                return None
            return _ORIGIN, installation, protocol[3], frozenset(owners)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def _require_verified_characters(context, owners):
    """Never submit characters belonging to another verified Steam account."""
    from application import character_profiles, init, online_leaderboard as online
    if not context or context[0] != _ORIGIN or not consent._uuid(context[1]):
        raise ValueError('participation_changed')
    token = online._stored_token(_ORIGIN, namespace=LeaderboardNamespace.production())
    verified = online._verified_steam(_ORIGIN, token)
    proof = capture_provenance()
    if not isinstance(verified, str) or not proof:
        raise ValueError('steam_identity_unavailable')
    identities = set(owners) | {proof['character_id'], context[2]}
    if any(not consent._uuid(ident) for ident in identities):
        raise ValueError('character_account_mismatch')
    for ident in identities:
        profile = character_profiles.get_character(init.database_user, ident)
        if not isinstance(profile, dict) or profile.get('account_id') != verified:
            raise ValueError('character_account_mismatch')
    return verified


def _consent_cycle(context):
    from application import init, online_leaderboard as online, steam_observation_game_names
    current = _settings_context()
    if not current:
        return {}
    installation = current[0]
    namespace = LeaderboardNamespace.production()
    uri = Path(init.database_user).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        def send(command):
            if not online._CHARACTER_SELECTION_LOCK.acquire(blocking=False):
                raise scope.CharacterSelectionBusy()
            try:
                with online._LOCK:
                    latest = _settings_context()
                    if not latest or latest[0] != installation:
                        raise ValueError('installation_changed')
                    verified = None
                    if command['observation_consent']['action'].startswith('grant_'):
                        if _context() != context:
                            raise ValueError('participation_changed')
                        character = command['observation_consent'].get('character_id')
                        verified = _require_verified_characters(context, {character} if character else set())
                    return steam_observation_game_names.transmit(
                        command, lambda payload: scope.request_scoped_v2(payload, expected_steam_id=verified))
            finally:
                online._CHARACTER_SELECTION_LOCK.release()
        if not consent.drain_revocations(db, namespace, installation, send):
            return {}
        if context is None or context[1] != installation:
            return {}
        allowed = lambda: _context() == context
        if consent.prepare_grants(db, namespace, installation, context[3], send, allowed):
            notify(1)
        return consent.acknowledged(db, namespace, installation, context[3])


def drain_for_identity_change():
    """Drain current-installation withdrawals while the caller owns _LOCK.

    This never grants consent or acquires the selection lock: a withdrawal is
    independent of the selected character, and the identity lifecycle already
    holds the network lock. Unknown or unavailable credentials fail closed.
    """
    from application import init, steam_observation_game_names
    namespace = LeaderboardNamespace.production()
    uri = Path(init.database_user).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        pending = consent.pending_installations(db, namespace)
        if not pending:
            return True
        current = _settings_context()
        if not current or current[0] not in pending:
            return False
        installation = current[0]
        def send(command):
            latest = _settings_context()
            if not latest or latest[0] != installation:
                raise ValueError('installation_changed')
            if not command['observation_consent']['action'].startswith('revoke_'):
                raise ValueError('invalid_observation_consent')
            return steam_observation_game_names.transmit(command, scope.request_scoped_v2)
        if not consent.drain_revocations(db, namespace, installation, send):
            return False
        # A previous installation can still own unresolved withdrawals. Do
        # not report an identity change as safe while those remain stranded.
        return not consent.pending_installations(db, namespace)


def _pending_defense_revocation(metadata, owner, ident):
    history = sys.modules.get('application.steam_history')
    if history is None:
        return False, False
    guard = getattr(history, 'pending_defense_revocation', None)
    return guard(metadata, owner, ident) if callable(guard) else (True, True)


def _pending_pvp_revocation(metadata, owner, ident):
    history = sys.modules.get('application.steam_history')
    if history is None:
        return False
    guard = getattr(history, 'pending_pvp_revocation', None)
    return guard(metadata, owner, ident) if callable(guard) else True


def _run():
    global _priority
    from application import init, network_retry, online_leaderboard as online
    namespace = LeaderboardNamespace.production()
    cursor, policy, last_full, retry_until = 0, None, 0.0, 0.0
    while True:
        delay = 60
        try:
            remaining = retry_until - time.monotonic()
            if remaining > 0:
                _wake.wait(min(remaining, 60))
                _wake.clear()
                continue
            context = _context()
            grants = _consent_cycle(context)
            if context and grants:
                current_policy = (context, tuple(sorted(grants.items())))
                now = time.monotonic()
                with _lock:
                    priority, _priority = _priority, None
                if current_policy != policy or now - last_full >= 900:
                    cursor, policy, last_full = 0, current_policy, now
                if priority is not None:
                    cursor = min(cursor, max(0, priority - 1))
                origin = hashlib.sha256((context[0] + '\0' + context[1]).encode()).hexdigest()
                def allowed():
                    return _context() == context
                def permitted(metadata, owner, ident):
                    return scope.scope_for_metadata(namespace, context[1], metadata, owner, grants) is not None
                def scoped(metadata, owner, ident):
                    return scope.scope_for_metadata(namespace, context[1], metadata, owner, grants)
                def current_grants():
                    uri = Path(init.database_user).resolve().as_uri() + '?mode=rw'
                    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
                        return consent.acknowledged(db, namespace, context[1], context[3])
                def send(items):
                    def send_verified(batch):
                        verified = _require_verified_characters(context, {item['observation_character_id'] for item in batch})
                        return scope.request_scoped_v2({'observations': batch}, expected_steam_id=verified)
                    return scope.send_guarded(items, selection_lock=online._CHARACTER_SELECTION_LOCK,
                                              synchronization_lock=online._LOCK, context=context,
                                              current_context=_context, acknowledged_grants=current_grants,
                                              send_scoped_v2=send_verified)
                history_uri = Path(init.database_capture).resolve().as_uri() + '?mode=ro'
                state_path = runtime_paths.data_dir() / 'steam-observation-sync.db'
                with closing(sqlite3.connect(history_uri, uri=True, timeout=2)) as history, \
                     closing(sqlite3.connect(state_path, timeout=2)) as state:
                    cursor, more = export.sync_page(history, state, origin, cursor, decrypt=decrypt_value,
                        send=send, allowed=allowed, include_outcomes=True, allow_observation=permitted,
                        require_consistent_provenance=True, observation_scope=scoped,
                        allow_game_names=lambda metadata, owner, ident: grants.get(owner),
                        pending_revocation=_pending_defense_revocation,
                        pending_pvp_revocation=_pending_pvp_revocation)
                if more:
                    delay = 1
        except (scope.CharacterSelectionBusy, export.ObservationStateChanged):
            # Selection and sync share this guard. Contention is temporary;
            # restart the scan later without acknowledging or sending the
            # batch. Keep retry_until so frequent wake-ups cannot spin here.
            cursor, policy = 0, None
            delay = 5
            retry_until = max(retry_until, time.monotonic() + delay)
        except Exception as error:
            logging.getLogger(__name__).exception('Unable to synchronize scoped Steam observations')
            cursor, policy = 0, None
            retry = network_retry.retry_after(error)
            if isinstance(retry, (int, float)) and retry > 0:
                retry_until = max(retry_until, time.monotonic() + retry)
        _wake.wait(delay)
        _wake.clear()


def start():
    if not TRANSPORT_ENABLED or not runtime_paths.FROZEN or not runtime_paths.STORE_BUILD:
        return False
    global _started
    with _lock:
        if not _started:
            threading.Thread(target=_run, name='store-scoped-observations', daemon=True).start()
            _started = True
    return True
