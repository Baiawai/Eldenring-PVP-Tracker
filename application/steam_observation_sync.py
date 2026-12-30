"""Background, consent-gated import of local Steam observations."""
import hashlib
import json
import logging
import math
import re
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

from application import character_consent, init, network_retry, steam_observation_export
from application import local_test
from application.runtime_paths import FROZEN, data_dir
from application.leaderboard_namespaces import LeaderboardNamespace, active_namespace
from application.secur import decrypt_value

_wake = threading.Event()
_lock = threading.Lock()
_started = False
_priority = None
_FULL_RESCAN_SECONDS = 15 * 60


def _history_floor():
    """Never export observations copied into an isolated test environment."""
    if not local_test.enabled():
        return 0
    try:
        value = (data_dir() / 'local-test-steam-min-id.txt').read_text(encoding='ascii').strip()
        if not value.isascii() or not value.isdecimal() or len(value) > 19:
            return None
        result = int(value)
        return result if result <= 9223372036854775807 else None
    except (OSError, UnicodeError, ValueError):
        return None


def _bounded_cursor(cursor, priority, floor):
    # A new observation must never skip an unfinished historical page.
    return max(floor, min(cursor, priority - 1) if priority is not None else cursor)


class _ScanProgress:
    """Incremental scan with bounded recovery for changes without a notification."""

    def __init__(self):
        self.policy = None
        self.cursor = 0
        self.full_scan_due = None


    def prepare(self, policy, floor, priority, now):
        if policy != self.policy:
            self.policy = policy
            self.cursor = floor
            self.full_scan_due = None
        elif self.full_scan_due is not None and now >= self.full_scan_due:
            self.cursor = floor
            self.full_scan_due = None
        self.cursor = _bounded_cursor(self.cursor, priority, floor)
        return self.cursor

    def complete(self, cursor, more, now):
        self.cursor = cursor
        if not more and self.full_scan_due is None:
            self.full_scan_due = now + _FULL_RESCAN_SECONDS

    def failed(self):
        # A failed request or database read cannot acknowledge an entire page.
        # Revisit it, including records changed while the request was in flight.
        self.cursor = 0
        self.full_scan_due = None


class _RateLimit:
    """Respect a server's retry deadline without dropping wake notifications."""

    def __init__(self):
        self.origin = None
        self.until = 0

    def defer(self, context, error, now):
        delay = network_retry.retry_after(error)
        if context and delay is not None and math.isfinite(delay) and delay > 0:
            previous = self.until if self.origin == context[0] else 0
            self.origin = context[0]
            self.until = max(previous, now + delay)

    def remaining(self, context, now):
        return max(0, self.until - now) if context and context[0] == self.origin else 0


def _history_policy(context):
    """Apply an explicit historical import only to its local installation."""
    floor = _history_floor()
    if floor is None:
        return None, None
    if not local_test.enabled():
        return floor, None
    try:
        root, ident = context[:2]
        if not isinstance(root, str) or not root or not isinstance(ident, str) or not ident:
            return floor, None
        marker = json.loads((data_dir() / 'local-test-steam-history-opt-in.json').read_text(encoding='utf-8'))
        expected = hashlib.sha256((root + '\0' + ident).encode()).hexdigest()
        if (not isinstance(marker, dict) or set(marker) != {'version', 'origin', 'through_event_id'} or
                type(marker['version']) is not int or marker['version'] != 1 or
                marker['origin'] != expected or type(marker['through_event_id']) is not int or
                not floor <= marker['through_event_id'] <= 9223372036854775807):
            return floor, None
        return 0, marker['through_event_id']
    except (OSError, UnicodeError, ValueError, TypeError, IndexError, KeyError):
        return floor, None


def _origin_key(origin, installation):
    """Bind a local observation to one exact origin and installation, without a token."""
    if not isinstance(origin, str) or not local_test.is_loopback_origin(origin):
        raise ValueError('invalid_observation_origin')
    try:
        parsed = uuid.UUID(installation)
        if parsed.version != 4 or str(parsed) != installation:
            raise ValueError
    except (TypeError, ValueError, AttributeError) as error:
        raise ValueError('invalid_observation_installation') from error
    return hashlib.sha256((origin + '\0' + installation).encode('utf-8')).hexdigest()


def conflict_count(context):
    """Read the current installation's unresolved conflicts without creating a database.

    Missing storage or schema means no recorded conflicts; other read errors
    return None so a failure cannot be mistaken for a clean synchronization.
    """
    if not context:
        return 0
    try:
        origin = _origin_key(context[0], context[1])
        path = data_dir() / 'steam-observation-sync.db'
        if not path.is_file():
            return 0
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observation_conflict'").fetchone():
                return 0
            return steam_observation_export.visible_conflict_count(
                db, getattr(init, 'database_capture', None), origin)
    except (OSError, sqlite3.Error, ValueError, TypeError, IndexError):
        return None


def _allow_observation(metadata, character_id, event_id, *, historical_through, legacy, permitted,
                       namespace=None, installation=None):
    """Require explicit local historical permission and a verifiable owner."""
    if not isinstance(metadata, dict):
        return False
    if namespace is not None:
        if not isinstance(namespace, LeaderboardNamespace) or namespace.origin is None or not namespace.network_allowed:
            return False
        try:
            expected = _origin_key(namespace.origin, installation)
        except ValueError:
            return False
        marker = metadata.get('_directory_origin')
        if marker != expected:
            # A recorded foreign identity can never be moved. Only unmarked
            # historical observations can be included by the existing,
            # explicitly installation-bound historical import decision.
            if (('_directory_origin' in metadata and marker is not False) or
                    historical_through is None or event_id > historical_through):
                return False
        elif (not isinstance(metadata.get('_directory_character'), str) or
              metadata['_directory_character'] != character_id):
            return False
    if historical_through is not None and event_id <= historical_through:
        if not isinstance(character_id, str) or character_id not in permitted:
            return False
        # An explicit old refusal may be imported only under the new historic
        # opt-in; a conflicting recorded character must never be reassigned.
        if '_directory_character' not in metadata:
            return True
        provenance = metadata['_directory_character']
        return provenance is False or (isinstance(provenance, str) and provenance == character_id)
    # Even outside the explicit historical import, metadata captured before a
    # selection change must never authorize a different persisted owner.
    if not isinstance(character_id, str) or character_id not in permitted:
        return False
    if '_directory_character' not in metadata:
        # Old rows can use the resolved legacy owner, never an inferred owner.
        return character_id == legacy
    character = metadata['_directory_character']
    return isinstance(character, str) and character == character_id


def _pending_defense_revocation(metadata, character_id, event_id):
    # Read the live in-memory guard only after the history row and its owner
    # passed the usual origin/consent checks. An unloaded history module has
    # no in-memory revocations; do not initialize the live Flask application
    # merely to export a stored observation.
    history = sys.modules.get('application.steam_history')
    if history is None:
        return False, False
    guard = getattr(history, 'pending_defense_revocation', None)
    # During partial initialization, suppress live evidence until the guard
    # becomes available instead of accidentally exporting a pending revoke.
    return guard(metadata, character_id, event_id) if callable(guard) else (True, True)


def _pending_pvp_revocation(metadata, character_id, event_id):
    history = sys.modules.get('application.steam_history')
    if history is None:
        return False
    guard = getattr(history, 'pending_pvp_revocation', None)
    return guard(metadata, character_id, event_id) if callable(guard) else True


def capture_provenance_on_connection(db, namespace, *, schema='main', retry_database_errors=False):
    """Read local consent and identity from the caller's existing transaction.

    No token or raw account ID is returned. The caller must hold the
    character-selection and synchronization guards through its history write.
    A missing, incomplete or changed binding fails closed.
    """
    if (FROZEN or not isinstance(namespace, LeaderboardNamespace) or namespace.origin is None or not namespace.network_allowed or
            not isinstance(db, sqlite3.Connection) or not db.in_transaction or
            not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema)):
        return None
    try:
        from application import character_data_scope
        owner = character_data_scope.current_character_on_connection(db, schema, namespace=namespace)
        if not owner:
            return None
        prefix = '"' + schema + '".'
        settings = db.execute('SELECT enabled,delete_pending,event_permission,uuid,token,server_url,server_consent_url FROM ' +
                              prefix + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        if not settings or not settings[0] or settings[1] or not settings[2]:
            return None
        installation, token, origin, consent_origin = settings[3:]
        if not installation or not token or origin != namespace.origin or consent_origin != namespace.origin:
            return None
        protocol = db.execute('SELECT phase,server,installation FROM ' + prefix +
                              namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
        if (not protocol or protocol[0] not in ('pending', 'adopted') or
                (protocol[1] and protocol[1] != origin) or
                (protocol[2] and protocol[2] != installation) or
                (protocol[0] == 'adopted' and (protocol[1], protocol[2]) != (origin, installation))):
            return None
        consent = db.execute('SELECT allowed FROM ' + prefix + namespace.quoted('leaderboard_character_consent') +
                             ' WHERE character_id=?', (owner,)).fetchone()
        if not consent or type(consent[0]) is not int or consent[0] != 1:
            return None
        return {'character_id': owner, 'origin_key': _origin_key(origin, installation)}
    except (sqlite3.Error, ValueError, TypeError, AttributeError) as error:
        if retry_database_errors:
            # Character/protocol validators can wrap the original SQLite
            # exception. Preserve it for an asynchronous caller that can
            # safely retry; a genuine missing/withdrawn consent remains None.
            cause = error
            while cause is not None:
                if isinstance(cause, sqlite3.Error):
                    raise cause
                cause = cause.__cause__
        return None


def _namespace(namespace):
    namespace = active_namespace() if namespace is None else namespace
    return None if namespace.origin is None else namespace


def capture_provenance(namespace=None):
    """Take a read-only pre-observation candidate to compare under the guard."""
    namespace = _namespace(namespace)
    if namespace is None or not namespace.network_allowed:
        return None
    try:
        uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=.1)) as db:
            db.execute('BEGIN')
            return capture_provenance_on_connection(db, namespace)
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def capture_provenance_for_retry(namespace=None):
    """Like capture_provenance, but let temporary database errors be retried."""
    namespace = _namespace(namespace)
    if namespace is None or not namespace.network_allowed:
        return None
    uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=.1)) as db:
        db.execute('BEGIN')
        return capture_provenance_on_connection(db, namespace, retry_database_errors=True)


def capture_character_for_retry():
    """Distinguish a refused legacy consent from a temporary SQLite failure."""
    namespace = _namespace(None)
    if namespace is not None:
        proof = capture_provenance_for_retry(namespace)
        return proof['character_id'] if proof else False
    setting_uri = Path(init.database_setting).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(setting_uri, uri=True, timeout=.1)) as settings:
        decision = settings.execute('SELECT enabled,delete_pending,event_permission FROM online_leaderboard WHERE id=1').fetchone()
    if not decision or not decision[0] or decision[1] or not decision[2]:
        return False
    user_uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(user_uri, uri=True, timeout=.1)) as db:
        row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
        if not row or not row[0]:
            return False
        try:
            return row[0] if character_consent.decision(db, row[0]) is True else False
        except (ValueError, TypeError):
            return False


def _context_allowed(context, policy, *, namespace=None):
    """Recheck both participation and historical permission before sending."""
    current = _context() if namespace is None else _context(namespace=namespace)
    return bool(current and current == context and _history_policy(current) == policy)


def capture_character():
    """Freeze the character's decision when a new observation is created."""
    namespace = _namespace(None)
    if namespace is not None:
        proof = capture_provenance(namespace)
        return proof['character_id'] if proof else False
    try:
        setting_uri = Path(init.database_setting).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(setting_uri, uri=True, timeout=.1)) as settings:
            decision = settings.execute('SELECT enabled,delete_pending,event_permission FROM online_leaderboard WHERE id=1').fetchone()
        if not decision or not decision[0] or decision[1] or not decision[2]:
            return False
        with closing(sqlite3.connect(Path(init.database_user).resolve().as_uri() + '?mode=ro', uri=True, timeout=.1)) as db:
            row = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
            return row[0] if row and row[0] and character_consent.allowed(db, row[0]) else False
    except Exception:
        return False


def notify(event_id):
    global _priority
    if isinstance(event_id, int) and event_id > 0:
        with _lock:
            _priority = event_id if _priority is None else min(_priority, event_id)
    _wake.set()


def _context(*, namespace=None):
    namespace = _namespace(namespace)
    from application import online_leaderboard as online, leaderboard_characters
    if namespace is not None:
        if (FROZEN or not isinstance(namespace, LeaderboardNamespace) or
                namespace.origin is None or not namespace.network_allowed or online._base_url() != namespace.origin):
            return None
        try:
            uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
                db.execute('BEGIN')
                proof = capture_provenance_on_connection(db, namespace)
                if not proof:
                    return None
                settings = db.execute('SELECT uuid FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
                protocol = db.execute('SELECT phase,server,installation,legacy_character_id FROM ' +
                                      namespace.quoted('leaderboard_character_protocol') + ' WHERE id=1').fetchone()
                if (not settings or not protocol or protocol[0] != 'adopted' or
                        (protocol[1], protocol[2]) != (namespace.origin, settings[0])):
                    return None
                legacy = protocol[3]
                selected = db.execute('SELECT selected_id,legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
                if (not selected or selected[0] != proof['character_id'] or
                        (selected[1] == 'associated' and selected[2] != legacy)):
                    return None
                permitted = {row[0] for row in db.execute('SELECT character_id FROM ' +
                             namespace.quoted('leaderboard_character_consent') + ' WHERE allowed=1')}
            return namespace.origin, settings[0], legacy, permitted
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            return None
    enabled, ident, encrypted, pending, server = online._settings()
    root = online._base_url()
    parsed = urlparse(root or '')
    if FROZEN or parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
        return None
    if not enabled or not ident or not encrypted or pending or not root or server != root or not online._event_permission():
        return None
    with closing(sqlite3.connect(Path(init.database_user).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        protocol = leaderboard_characters.state(db)
        if not protocol or protocol['phase'] != 'adopted' or protocol['server'] != root or protocol['installation'] != ident:
            return None
        legacy = protocol['legacy_character_id']
        selected = db.execute('SELECT selected_id,legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
        if not selected or not selected[0] or not character_consent.allowed(db, selected[0]):
            return None
        if selected[1] == 'associated' and selected[2] != legacy:
            return None
        if not character_consent.allowed(db, legacy):
            return None
        permitted = {row[0] for row in db.execute('SELECT character_id FROM leaderboard_character_consent WHERE allowed=1')}
    return root, ident, legacy, permitted


def _game_name_consent_cycle(namespace, context):
    """Drain durable withdrawals before preparing any current local grants."""
    if FROZEN or not isinstance(namespace, LeaderboardNamespace) or not namespace.origin or not namespace.network_allowed:
        return {}
    from application import online_leaderboard as online, steam_name_consent_sync as consent
    root = online._base_url()
    if root != namespace.origin or not local_test.is_loopback_origin(root):
        return {}
    enabled, installation, encrypted, pending, server = online._settings(namespace=namespace)
    if not installation or not encrypted or server != root:
        return {}

    def send(payload):
        guard = online._CHARACTER_SELECTION_LOCK
        if not guard.acquire(blocking=False):
            raise steam_observation_export.ObservationStateChanged('character_selection_busy')
        try:
            with online._LOCK:
                current = online._settings(namespace=namespace)
                if current[1] != installation or current[4] != root or not current[2] or online._base_url() != root:
                    raise ValueError('installation_changed')
                action = payload['game_name_consent']['action']
                if action.startswith('grant_') and (context is None or _context(namespace=namespace) != context):
                    raise ValueError('participation_changed')
                token = online._stored_token(root, namespace=namespace)
                return online._call('POST', 'remote:observations', payload, token, root=root)
        finally:
            guard.release()

    uri = Path(init.database_user).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        if not consent.drain_revocations(db, namespace, installation, send):
            return {}
        if context is None or context[0] != root or context[1] != installation:
            return {}
        allowed = lambda: _context(namespace=namespace) == context
        if consent.prepare_grants(db, namespace, installation, context[3], send, allowed):
            # Names omitted while a grant was pending need a fresh scan.
            notify(1)
        return consent.acknowledged(db, namespace, installation, context[3])


def _run(*, namespace=None):
    global _priority
    namespace = _namespace(namespace)
    progress = _ScanProgress()
    rate_limit = _RateLimit()
    retry_at = 0.0
    while True:
        delay = 60
        context = None
        rate_context = None
        try:
            context = _context() if namespace is None else _context(namespace=namespace)
            # Withdrawals also run when participation has been disabled. They
            # still share the same server's Retry-After deadline.
            rate_context = context or ((namespace.origin,) if namespace is not None and namespace.origin else None)
            now = time.monotonic()
            remaining = max(retry_at - now, rate_limit.remaining(rate_context, now))
            if remaining:
                _wake.wait(min(remaining, 60))
                _wake.clear()
                continue
            try:
                name_grants = _game_name_consent_cycle(namespace, context)
            except steam_observation_export.ObservationStateChanged:
                raise
            except Exception as error:
                # The local observation sync must continue if the server does
                # not yet understand this optional consent protocol.
                name_grants = {}
                logging.getLogger(__name__).exception('Unable to synchronize game-name consent')
                rate_limit.defer(rate_context, error, time.monotonic())
            remaining = rate_limit.remaining(rate_context, time.monotonic())
            if remaining:
                # Wake notifications remain represented by _priority and are
                # processed after the server permits another request.
                _wake.wait(min(remaining, 60))
                _wake.clear()
                continue
            floor, historical_through = _history_policy(context) if context else (None, None)
            if context:
                if floor is None:
                    raise ValueError('invalid_history_floor')
                root, ident, legacy, permitted = context
                # A character's new consent can make earlier observations
                # eligible, even if the origin and historical policy are stable.
                policy = (root, ident, floor, historical_through, legacy, frozenset(permitted))
                from application import online_leaderboard as online
                with _lock:
                    cursor = progress.prepare(policy, floor, _priority, time.monotonic())
                    _priority = None
                origin = hashlib.sha256((root + '\0' + ident).encode()).hexdigest()
                def allowed():
                    return _context_allowed(context, (floor, historical_through), namespace=namespace)
                def allow_observation(metadata, character_id, event_id):
                    return _allow_observation(metadata, character_id, event_id,
                                              historical_through=historical_through,
                                              legacy=legacy, permitted=permitted,
                                              namespace=namespace, installation=ident)
                def send(items):
                    if not online._CHARACTER_SELECTION_LOCK.acquire(blocking=False):
                        raise steam_observation_export.ObservationStateChanged('character_selection_busy')
                    try:
                        with online._LOCK:
                            if not allowed():
                                raise ValueError('participation_changed')
                            if any('game_names' in item for item in items):
                                from application import steam_name_consent_sync as consent
                                uri = Path(init.database_user).resolve().as_uri() + '?mode=rw'
                                with closing(sqlite3.connect(uri, uri=True, timeout=2)) as consent_db:
                                    current_grants = consent.acknowledged(consent_db, namespace, ident, permitted)
                                for item in items:
                                    if 'game_names' in item and current_grants.get(item.get('game_names_character_id')) != (item.get('game_names_global_epoch'), item.get('game_names_character_epoch')):
                                        raise ValueError('game_name_consent_changed')
                            token = online._stored_token(root) if namespace is None else online._stored_token(root, namespace=namespace)
                            return online._call('POST', 'remote:observations', {'observations': items}, token, root=root)
                    finally:
                        online._CHARACTER_SELECTION_LOCK.release()
                state_path = data_dir() / 'steam-observation-sync.db'
                state_path.parent.mkdir(parents=True, exist_ok=True)
                history_uri = Path(init.database_capture).resolve().as_uri() + '?mode=ro'
                with closing(sqlite3.connect(history_uri, uri=True, timeout=2)) as history, closing(sqlite3.connect(state_path, timeout=2)) as state:
                    scoped_checks = {} if namespace is None else {'require_consistent_provenance': True}
                    cursor, more = steam_observation_export.sync_page(history, state, origin, cursor, decrypt=decrypt_value,
                        send=send, allowed=allowed, include_outcomes=True, allow_observation=allow_observation,
                        allow_game_names=lambda metadata, owner, event_id: name_grants.get(owner),
                        cleanup_purged=cursor == floor, pending_revocation=_pending_defense_revocation,
                        pending_pvp_revocation=_pending_pvp_revocation, **scoped_checks)
                progress.complete(cursor, more, time.monotonic())
                if more:
                    delay = 1
        except steam_observation_export.ObservationStateChanged:
            progress.failed()
            delay = 5
            retry_at = time.monotonic() + delay
        except Exception as error:
            logging.getLogger(__name__).exception('Unable to synchronize Steam observations')
            progress.failed()
            rate_limit.defer(rate_context, error, time.monotonic())
        _wake.wait(delay)
        _wake.clear()


def start(*, namespace=None):
    # This first integration is restricted to the development PC and its
    # loopback server until per-character withdrawal is implemented remotely.
    from application import online_leaderboard as online
    namespace = _namespace(namespace)
    root = online._base_url()
    parsed = urlparse(root or '')
    if FROZEN or parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
        return False
    if namespace is not None:
        # The scoped transport is not yet activated by the tracker. Never let
        # an unscoped credential accessor send a production token to localhost.
        import inspect
        try:
            scoped_transport = 'namespace' in inspect.signature(online._stored_token).parameters
        except (AttributeError, TypeError, ValueError):
            scoped_transport = False
        if (not isinstance(namespace, LeaderboardNamespace) or not namespace.network_allowed or
                namespace.origin != root or not scoped_transport):
            return False
    global _started
    with _lock:
        if not _started:
            threading.Thread(target=_run, kwargs={'namespace': namespace}, name='steam-observation-sync', daemon=True).start()
            _started = True
    return True
