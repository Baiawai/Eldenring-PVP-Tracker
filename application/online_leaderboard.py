"""Optional leaderboard: participation requires consent; public reads do not."""
import base64
import re
import random
import hashlib
import io
import json
import math
import os
import secrets
import socket
import ssl
import sys
import sqlite3
import threading
import time
import tempfile
import uuid
import winreg
import ctypes
from ctypes import wintypes
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.error import HTTPError, URLError
from flask import jsonify, request
from __main__ import app
from application import init, mode_stats, leaderboard_baseline, network_retry, game_language, usage_metrics
from application import local_test, service_contract
from application.leaderboard_namespaces import LeaderboardNamespace, active_namespace
from application.runtime_paths import FROZEN, STORE_BUILD, data_dir
from application.secur import decrypt_value
import win32crypt
import pywintypes
from PIL import Image, UnidentifiedImageError

_LOCK = threading.RLock()
_START_LOCK = threading.Lock()
_CHARACTER_SELECTION_LOCK = threading.Lock()
_SCHEMA_LOCK = threading.Lock()
_RUNNING = False
_SCHEDULED_RETRY = None
_RETRY_ATTEMPT = 0
_RETRY_GENERATION = 0
_SERVER_RETRY_UNTIL = 0.0
_LAST_SYNC_START = None
_LAST_SYNC_FINISH = None
_SYNC_INTERVAL_SECONDS = 10
_PERIODIC_INTERVAL_SECONDS = 600
_PERIODIC_WAKE = threading.Event()
_PERIODIC_START_LOCK = threading.Lock()
_PERIODIC_STARTED = False
_STATUS = {'state': 'idle', 'enriched_sync_state': 'pending', 'enriched_confirmed': set()}
_SYNC_ACTIVITY = threading.local()
_DEFAULT_BASE_URL = 'https://eldenringpvp.com'
_LANGUAGE_SYNC_REQUIRED = False
_RECOVERY_GRANT = None
_AUTO_LOGIN_PROOF = None
_STEAM_FAILURES = {}
_STEAM_FAILURES_LOCK = threading.Lock()
_LANGUAGES = frozenset(('fra', 'eng', 'deu', 'ita', 'spaes', 'spaar', 'por', 'pol', 'rus', 'jap', 'kor', 'chi', 'zht', 'tha', 'ara'))
_FIELDS = dict(victory=2, defeat=3, egality=4, combats=9, noResult=10,
               fight_exit=11, abandon=12, maxVictory=13, maxDefeat=14,
               ratioTime=15, connexionError=17, gameExit=18, ratio=7)


def _store_observation_protocol(namespace):
    return bool(FROZEN and STORE_BUILD and namespace == LeaderboardNamespace.production())


def _store_observation_user_db():
    """Open the existing character database, without creating a replacement."""
    path = Path(init.database_user).resolve()
    if not path.is_file():
        raise ValueError('observation_withdrawal_pending')
    return sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5)


def _store_begin_observation_withdrawal(namespace):
    """Commit withdrawal intent before changing the separate settings DB."""
    if not _store_observation_protocol(namespace):
        return
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        db.execute('BEGIN IMMEDIATE')
        consent.begin_global_withdrawal(db, namespace)
        db.commit()


def _store_finish_observation_withdrawal(namespace, *, disabled):
    """Complete interrupted intent only after settings confirm deletion."""
    if not _store_observation_protocol(namespace):
        return
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        db.execute('BEGIN IMMEDIATE')
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_global_withdrawal'").fetchone()
        pending = exists and db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?',
                                        (consent._key(namespace),)).fetchone()
        if pending:
            consent.finish_global_withdrawal(db, namespace, participation_disabled=disabled is True)
        db.commit()


def _store_observation_identity_in_use(namespace):
    """Block losing credentials for outstanding or potentially sent grants."""
    if not _store_observation_protocol(namespace):
        return False
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('steam_observation_consent_revocations', 'steam_observation_consent_attempts',
                      'steam_observation_consent_grants', 'steam_observation_global_withdrawal'):
            if table in tables and db.execute('SELECT 1 FROM ' + table + ' WHERE namespace=? LIMIT 1',
                                              (consent._key(namespace),)).fetchone():
                return True
        return False


def _store_observation_withdrawal_pending(namespace):
    if not _store_observation_protocol(namespace):
        return False
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        if consent.pending_installations(db, namespace):
            return True
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_global_withdrawal'").fetchone()
        return bool(exists and db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?',
                                          (consent._key(namespace),)).fetchone())


def _store_observation_global_withdrawal_pending(namespace):
    if not _store_observation_protocol(namespace):
        return False
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_observation_global_withdrawal'").fetchone()
        return bool(exists and db.execute('SELECT 1 FROM steam_observation_global_withdrawal WHERE namespace=?',
                                          (consent._key(namespace),)).fetchone())


def _store_observation_identity_error(namespace):
    if _store_observation_withdrawal_pending(namespace):
        return 'observation_withdrawal_pending'
    if _store_observation_identity_in_use(namespace):
        return 'observation_identity_in_use'
    return None


def _store_drain_observations_before_identity_change(namespace):
    """Keep the old credential until every queued withdrawal is acknowledged."""
    if not _store_observation_protocol(namespace):
        return True
    from application import steam_observation_consent as consent
    with closing(_store_observation_user_db()) as db:
        if not consent.pending_installations(db, namespace):
            return True
    from application import steam_observation_sync
    drain = getattr(steam_observation_sync, 'drain_for_identity_change', None)
    return bool(callable(drain) and drain() is True)


class LeaderboardIdentityStore:
    """Explicit, transaction-bound identity storage for a single origin.

    This API is inert until a caller supplies a connection and a validated
    namespace. Existing routes still use the historical store; changing the
    active destination also requires origin-scoped queues and recovery.
    Callers own the transaction and must bind a credential only with the
    origin from which its registration response was actually received.
    """

    _DEFINITIONS = (
        ('enabled', 'INTEGER NOT NULL DEFAULT 0'), ('uuid', 'TEXT'), ('token', 'BLOB'),
        ('delete_pending', 'INTEGER NOT NULL DEFAULT 0'), ('server_url', 'TEXT'),
        ('language_permission', 'INTEGER NOT NULL DEFAULT 0'), ('steam_permission', 'INTEGER NOT NULL DEFAULT 0'),
        ('steam_remove_pending', 'INTEGER NOT NULL DEFAULT 0'), ('language_remove_pending', 'INTEGER NOT NULL DEFAULT 0'),
        ('steam_login_cancel_pending', 'INTEGER NOT NULL DEFAULT 0'), ('rotation_token', 'BLOB'),
        ('recovery_payload', 'BLOB'), ('previous_token', 'BLOB'), ('event_permission', 'INTEGER NOT NULL DEFAULT 0'),
        ('server_transition_nonce', 'TEXT'), ('server_consent_url', 'TEXT'),
        ('legacy_unbound_guard', 'INTEGER NOT NULL DEFAULT 0'),
    )
    _COLUMNS = tuple(item[0] for item in _DEFINITIONS)

    def __init__(self, db, namespace):
        from application.leaderboard_namespaces import LeaderboardNamespace
        if not isinstance(db, sqlite3.Connection) or not isinstance(namespace, LeaderboardNamespace):
            raise ValueError('invalid_leaderboard_store')
        self.db = db
        self.namespace = namespace
        self.table = namespace.quoted('online_leaderboard')
        self.origin = namespace.origin if namespace.origin is not None else _DEFAULT_BASE_URL

    def _transaction(self):
        if not self.db.in_transaction:
            raise ValueError('write_transaction_required')

    def _origin(self, origin):
        if not self.namespace.network_allowed or not isinstance(origin, str) or origin != self.origin:
            raise ValueError('server_changed')

    def initialize(self):
        """Create/upgrade only this namespace inside the caller's transaction."""
        self._transaction()
        self.db.execute('CREATE TABLE IF NOT EXISTS ' + self.table +
                        ' (id INTEGER PRIMARY KEY CHECK(id=1), ' +
                        ', '.join(name + ' ' + definition for name, definition in self._DEFINITIONS) + ')')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(' + self.table + ')')}
        for name, definition in self._DEFINITIONS:
            if name not in columns:
                self.db.execute('ALTER TABLE ' + self.table + ' ADD COLUMN ' + name + ' ' + definition)
        self.db.execute('INSERT OR IGNORE INTO ' + self.table + '(id) VALUES(1)')

    def load(self):
        """Read this origin's state without creating or changing a table."""
        try:
            row = self.db.execute('SELECT ' + ','.join(self._COLUMNS) + ' FROM ' + self.table + ' WHERE id=1').fetchone()
        except sqlite3.Error as exc:
            raise ValueError('identity_unavailable') from exc
        if row is None:
            raise ValueError('identity_unavailable')
        return dict(zip(self._COLUMNS, row))

    def grant_participation(self, origin, *, consent, event_consent, language_consent, transition_nonce=None):
        """Record a fresh, explicit agreement solely for this origin."""
        self._transaction()
        self._origin(origin)
        if consent is not True or type(event_consent) is not bool or type(language_consent) is not bool:
            raise ValueError('invalid_consent')
        state = self.load()
        if any(state[name] for name in ('delete_pending', 'steam_login_cancel_pending')):
            raise ValueError('pending_operations')
        nonce = state['server_transition_nonce']
        if nonce and (not isinstance(transition_nonce, str) or not transition_nonce.isascii() or
                      not secrets.compare_digest(nonce, transition_nonce)):
            raise ValueError('fresh_consent_required')
        if state['server_url'] and state['server_url'] != origin:
            raise ValueError('server_changed')
        if (state['uuid'] or state['token']) and (
                state['event_permission'] != int(event_consent) or
                state['language_permission'] != int(language_consent)):
            # Changes to an existing publication may require a server-side
            # withdrawal; this initial-grant helper must not silently skip it.
            raise ValueError('consent_change_requires_action')
        self.db.execute('UPDATE ' + self.table + ' SET enabled=1,event_permission=?,language_permission=?,'
                        'server_consent_url=?,server_transition_nonce=NULL,legacy_unbound_guard=0 WHERE id=1',
                        (int(event_consent), int(language_consent), origin))

    def bind_registration(self, origin, *, registration_origin, installation_id, encrypted_token):
        """Persist a registration received from this origin without replacing one."""
        self._transaction()
        self._origin(origin)
        self._origin(registration_origin)
        try:
            parsed = uuid.UUID(installation_id)
            if parsed.version != 4 or str(parsed) != installation_id:
                raise ValueError
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError('invalid_installation') from exc
        if not isinstance(encrypted_token, bytes) or not encrypted_token:
            raise ValueError('invalid_credential')
        state = self.load()
        if not state['enabled'] or state['delete_pending'] or state['server_consent_url'] != origin:
            raise ValueError('fresh_consent_required')
        if any(state[name] for name in ('rotation_token', 'recovery_payload', 'previous_token',
                                         'steam_login_cancel_pending', 'steam_remove_pending', 'language_remove_pending')):
            raise ValueError('pending_operations')
        old = (state['uuid'], state['token'], state['server_url'])
        if any(old) and old != (installation_id, encrypted_token, origin):
            raise ValueError('identity_conflict')
        self.db.execute('UPDATE ' + self.table + ' SET uuid=?,token=?,server_url=? WHERE id=1',
                        (installation_id, encrypted_token, origin))

    def encrypted_token_for(self, origin, *, withdrawal=False):
        """Return a credential only for its exact namespace and operation."""
        self._origin(origin)
        if type(withdrawal) is not bool:
            raise ValueError('invalid_request')
        state = self.load()
        if (state['server_url'] != origin or not state['uuid'] or not state['token'] or
                (not withdrawal and (not state['enabled'] or state['delete_pending'])) or
                (withdrawal and not state['delete_pending'])):
            raise ValueError('identity_unavailable')
        return state['token']

    def request_withdrawal(self, origin):
        """Keep credentials and queued state until the server acknowledges."""
        self._transaction()
        self._origin(origin)
        state = self.load()
        if state['server_url'] and state['server_url'] != origin:
            raise ValueError('server_changed')
        self.db.execute('UPDATE ' + self.table + ' SET enabled=0,delete_pending=1 WHERE id=1')


class _BrowserLoginError(Exception):
    pass


class _ParticipationDisabled(RuntimeError):
    """The Steam action no longer has an active ranking authorization."""


def _steam_failure(stage, error):
    """Report only a safe category and HTTP code, never request contents."""
    if isinstance(error, _ParticipationDisabled):
        return jsonify(error='participation_disabled'), 409
    reason = error.reason if isinstance(error, URLError) and not isinstance(error, HTTPError) else error
    if isinstance(error, _BrowserLoginError):
        category, http_status = 'browser', None
    elif isinstance(error, HTTPError):
        category, http_status = 'http', error.code
    elif isinstance(reason, ssl.SSLError):
        category, http_status = 'tls', None
    elif isinstance(reason, (TimeoutError, socket.timeout)):
        category, http_status = 'timeout', None
    elif isinstance(reason, socket.gaierror):
        category, http_status = 'dns', None
    elif isinstance(error, pywintypes.error) or isinstance(error, sqlite3.Error):
        category, http_status = 'storage', None
    elif isinstance(error, URLError) or isinstance(error, ConnectionError):
        category, http_status = 'network', None
    else:
        category, http_status = 'other', None
    from application import error_reports
    report_stage = {'credentials': 'steam_credentials', 'status': 'steam_status', 'confirmation': 'steam_confirmation', 'browser': 'steam_browser'}.get(stage, 'steam_login')
    error_reports.report(report_stage, category, reason, http_status)
    message = f'{time.strftime("%Y-%m-%d %H:%M:%S")} - Steam connection: stage={stage}, reason={category}'
    name = type(reason).__name__
    if name.isascii() and name.isidentifier() and len(name) < 80:
        message += f', exception={name}'
    for attr in ('errno', 'winerror'):
        number = getattr(reason, attr, None)
        if type(number) is int and -1000000 <= number <= 1000000:
            message += f', {attr}={number}'
    if http_status is not None:
        message += f', http_status={http_status}'
    request_id = error.headers.get('X-Request-ID', '') if isinstance(error, HTTPError) and error.headers else ''
    if not isinstance(request_id, str) or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', request_id):
        request_id = ''
    if request_id:
        message += f', request_id={request_id}'
    key = (stage, category, http_status, request_id)
    with _STEAM_FAILURES_LOCK:
        recent = _STEAM_FAILURES.get(key)
        if recent and time.monotonic() - recent[0] < 60:
            return jsonify(error='unavailable', stage=stage, reason=category, http_status=http_status, log_saved=True, diagnostic=recent[1]), 503
    saved = False
    try:
        primary = data_dir()
    except OSError:
        primary = None
    for directory in (primary, Path(tempfile.gettempdir()) / 'Elden Ring PvP Tracker'):
        if directory is None:
            continue
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / 'tracker-errors.log').open('a', encoding='utf-8') as stream:
                stream.write(message + '\n')
            saved = True
            break
        except OSError:
            continue
    if saved:
        with _STEAM_FAILURES_LOCK:
            _STEAM_FAILURES[key] = (time.monotonic(), message)
    return jsonify(error='unavailable', stage=stage, reason=category, http_status=http_status, log_saved=saved, diagnostic=message), 503


def _scope(namespace=None):
    value = active_namespace() if namespace is None else namespace
    if type(value) is not LeaderboardNamespace:
        raise ValueError('invalid_leaderboard_namespace')
    return value


def _table(logical_name, *, namespace=None):
    return _scope(namespace).quoted(logical_name)


def _database(*, namespace=None):
    return init.database_user if _scope(namespace).origin is not None else init.database_setting


def _db(*, namespace=None):
    # URI support is needed for attaching the existing user DB in mode=rw;
    # normal absolute paths continue to work unchanged.
    namespace = _scope(namespace)
    table = namespace.quoted('online_leaderboard')
    path = ':memory:' if not namespace.network_allowed else _database(namespace=namespace)
    if namespace.origin is not None and namespace.network_allowed:
        path = Path(path).resolve().as_uri() + '?mode=rw'
    db = sqlite3.connect(path, timeout=10, uri=True)
    try:
        with _SCHEMA_LOCK:
            db.execute('CREATE TABLE IF NOT EXISTS ' + table + ' (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0, uuid TEXT, token BLOB)')
            columns = {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}
            for name, definition in (
                ('delete_pending', 'INTEGER NOT NULL DEFAULT 0'), ('server_url', 'TEXT'),
                ('language_permission', 'INTEGER NOT NULL DEFAULT 0'), ('steam_permission', 'INTEGER NOT NULL DEFAULT 0'),
                ('steam_remove_pending', 'INTEGER NOT NULL DEFAULT 0'), ('language_remove_pending', 'INTEGER NOT NULL DEFAULT 0'),
                ('steam_login_cancel_pending', 'INTEGER NOT NULL DEFAULT 0'),
                ('rotation_token', 'BLOB'),
                ('recovery_payload', 'BLOB'),
                ('previous_token', 'BLOB'),
                ('event_permission', 'INTEGER NOT NULL DEFAULT 0'),
                ('server_transition_nonce', 'TEXT'),
                ('server_consent_url', 'TEXT'),
                ('legacy_unbound_guard', 'INTEGER NOT NULL DEFAULT 0'),
            ):
                if name not in columns:
                    db.execute('ALTER TABLE ' + table + ' ADD COLUMN ' + name + ' ' + definition)
            # A no-op INSERT still acquires a SQLite write lock. In a local
            # namespace this database also holds character snapshots, so a
            # consent check made during a read transaction can otherwise wait
            # on its own reader until the 10-second busy timeout expires.
            if db.execute('SELECT 1 FROM ' + table + ' WHERE id=1').fetchone() is None:
                db.execute('INSERT OR IGNORE INTO ' + table + '(id) VALUES (1)')
            if FROZEN:
                # An older Store build could have accepted participation while
                # configured to localhost without completing registration. Do
                # not let an already-open browser tab reuse that old approval
                # for the public service after this build starts.
                row = db.execute('SELECT enabled,uuid,token,server_url,server_consent_url,server_transition_nonce,legacy_unbound_guard FROM ' + table + ' WHERE id=1').fetchone()
                if row and row[0] and not any(row[1:4]) and row[4] != _DEFAULT_BASE_URL and (not row[5] or not row[6]):
                    db.execute('UPDATE ' + table + ''' SET server_transition_nonce=COALESCE(NULLIF(server_transition_nonce,''),?), legacy_unbound_guard=1
                        WHERE id=1 AND enabled=1 AND (uuid IS NULL OR uuid='')
                        AND (token IS NULL OR length(token)=0) AND (server_url IS NULL OR server_url='')
                        AND (server_transition_nonce IS NULL OR server_transition_nonce='' OR legacy_unbound_guard=0)
                        AND (server_consent_url IS NULL OR server_consent_url != ?)''',
                               (secrets.token_urlsafe(32), _DEFAULT_BASE_URL))
            db.commit()
    except Exception:
        db.close()
        raise
    return db


def settings_on_connection(db, *, namespace=None):
    """Read an already initialized scoped identity without creating or writing."""
    if not isinstance(db, sqlite3.Connection):
        raise ValueError('invalid_leaderboard_connection')
    namespace = _scope(namespace)
    if not namespace.network_allowed:
        return False, None, None, False, None
    row = db.execute('SELECT enabled,uuid,token,delete_pending,server_url FROM ' +
                     namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
    if not row:
        raise ValueError('identity_unavailable')
    enabled, ident, token, pending, server = row
    return bool(enabled), ident, token, bool(pending), server


def participation_diagnostic():
    """Inspect this installation without opening a writable DB or contacting Steam."""
    namespace = active_namespace()
    root = _base_url() if namespace.network_allowed else None
    result = {'configured': bool(root), 'sync': _STATUS['state']}
    if not namespace.network_allowed:
        return dict(result, sync='not_configured')
    # The settings endpoint can enable events, migrate a schema and rotate
    # credentials. A support request must do none of those things.
    try:
        uri = Path(_database(namespace=namespace)).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            db.execute('BEGIN')
            enabled, ident, token, pending, server = settings_on_connection(db, namespace=namespace)
            events, consent_url = db.execute('SELECT event_permission,server_consent_url FROM ' +
                                            namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
    except (OSError, sqlite3.Error, ValueError):
        return result
    unbound = not any((ident, token, server))
    identity = ('none' if unbound else 'partial' if not all((ident, token, server)) else
                'bound' if server == root else 'server_changed')
    needs_consent = bool(FROZEN and unbound and consent_url != _DEFAULT_BASE_URL)
    result.update(enabled=enabled, identity=identity, event_consent_pending=enabled and not events,
                  server_consent_required=enabled and needs_consent,
                  transition_blocked=needs_consent and bool(_unbound_events_pending()))
    if pending:
        result['sync'] = 'delete_pending'
    return result


def _settings(*, namespace=None, connection=None):
    namespace = _scope(namespace)
    if connection is not None:
        if namespace.origin is None:
            raise ValueError('invalid_leaderboard_connection')
        return settings_on_connection(connection, namespace=namespace)
    with closing(_db(namespace=namespace)) as db:
        return settings_on_connection(db, namespace=namespace)


def _language_permission():
    with closing(_db()) as db:
        return db.execute('SELECT language_permission FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()[0]


def _event_permission(*, namespace=None):
    namespace = _scope(namespace)
    if not namespace.network_allowed:
        return False
    connection = _db() if namespace.origin is None else _db(namespace=namespace)
    with closing(connection) as db:
        return bool(db.execute('SELECT event_permission FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()[0])


def _steam_settings():
    with closing(_db()) as db:
        permission, pending = db.execute('SELECT steam_permission,steam_remove_pending FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
        return bool(permission), bool(pending)


def _language_remove_pending():
    with closing(_db()) as db:
        return bool(db.execute('SELECT language_remove_pending FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()[0])


def _login_cancel_pending():
    with closing(_db()) as db:
        return bool(db.execute('SELECT steam_login_cancel_pending FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()[0])


def _active_steam_id():
    """Read the locally logged-in Steam account, never a recently seen peer."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam\ActiveProcess') as key:
            account, _ = winreg.QueryValueEx(key, 'ActiveUser')
            pid, _ = winreg.QueryValueEx(key, 'pid')
        if not isinstance(account, int) or not 0 < account <= 0xffffffff or not isinstance(pid, int) or pid <= 0:
            return None
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            length = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(length.value)
            if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)) or Path(path.value).name.lower() != 'steam.exe':
                return None
        finally:
            kernel.CloseHandle(handle)
        return str(76561197960265728 + account)
    except (OSError, ValueError, TypeError):
        return None


def _development_config_path():
    return Path(__file__).resolve().parent.parent / 'leaderboard-config.json'


def _base_url():
    # Store packages always use the public service, regardless of a previous
    # development configuration left in the user's data directory.
    if FROZEN:
        # A frozen executable is not necessarily a Store package.
        return _DEFAULT_BASE_URL if STORE_BUILD else None
    try:
        root = data_dir()
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return local_test.development_origin(_development_config_path(), root, isolated=local_test.enabled())


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _annotate_observation_http_error(method, path, details, error):
    """Keep only fixed diagnostic categories from observation conflict replies."""
    if method != 'POST' or path not in ('remote:observations', 'remote:observations_scoped'):
        return
    code = details.get('error')
    message = details.get('message')
    reason = ({'steam_observation_conflict': 'observation_conflict',
               'observation_consent_unavailable': 'observation_consent_unavailable'}.get(code)
              if isinstance(code, str) else None)
    if reason is None and isinstance(message, str):
        reason = {'Observation authorization unavailable or revoked.': 'observation_authorization',
                  'Game name authorization unavailable or revoked.': 'game_name_authorization',
                  'Participation changed.': 'participation_changed'}.get(message)
    if reason is not None:
        error.tracker_observation_reason = reason


def _call(method, path, data=None, token=None, root=None, extra_headers=None):
    configured = _base_url()
    if not configured:
        raise RuntimeError('not_configured')
    root = root or configured
    if not root:
        raise RuntimeError('not_configured')
    namespace = active_namespace()
    if not namespace.network_allowed:
        raise RuntimeError('not_configured')
    if namespace.origin is not None and (root != namespace.origin or configured != namespace.origin):
        raise RuntimeError('server_changed')
    # Check the destination independently of configuration resolution: old
    # withdrawals/rotations supply an explicit origin and retain their queue.
    if (FROZEN and (not STORE_BUILD or root != _DEFAULT_BASE_URL or configured != _DEFAULT_BASE_URL)) or \
            (not FROZEN and (not local_test.is_loopback_origin(configured) or root != configured)):
        raise RuntimeError('server_not_allowed')
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if extra_headers:
        headers.update(extra_headers)
    payload = json.dumps(data).encode('utf-8') if data is not None else None
    if payload:
        headers['Content-Type'] = 'application/json'
    try:
        if hasattr(_SYNC_ACTIVITY, 'attempted'):
            _SYNC_ACTIVITY.attempted = True
        def perform():
            # The file may have changed while a retry was waiting. Never send
            # an old-origin token after development has switched to localhost.
            current = _base_url()
            if namespace.origin is not None and current != namespace.origin:
                raise RuntimeError('server_changed')
            if (FROZEN and (not STORE_BUILD or current != _DEFAULT_BASE_URL or root != current)) or \
                    (not FROZEN and (not local_test.is_loopback_origin(current) or root != current)):
                raise RuntimeError('server_not_allowed')
            handlers = [_NoRedirect()]
            if not FROZEN:
                # A system proxy must not receive local test credentials.
                handlers.append(ProxyHandler({}))
            with build_opener(*handlers).open(Request(root + service_contract.resolve(path), data=payload, headers=headers, method=method), timeout=8) as response:
                body = response.read(2_000_001)
                if len(body) > 2_000_000:
                    raise ValueError('Response too large')
                return json.loads(body) if body else None
        return network_retry.execute(perform, safe=network_retry.replay_safe(method, path))
    except HTTPError as error:
        if error.code == 409:
            try:
                details = json.loads(error.read(4096))
                remote_error = details.get('error')
                if method == 'POST' and path in ('remote:observations', 'remote:observations_scoped') and remote_error == 'steam_observation_conflict':
                    ids = details.get('event_ids')
                    if (isinstance(ids, list) and 0 < len(ids) <= 100 and
                            all(type(ident) is int and 0 < ident <= 9223372036854775807 for ident in ids) and
                            len(set(ids)) == len(ids)):
                        from application.steam_observation_export import ObservationConflict
                        raise ObservationConflict(ids) from error
                _annotate_observation_http_error(method, path, details, error)
                if remote_error in ('legacy_remote_name_missing', 'legacy_remote_name_mismatch', 'steam_account_history_conflict'):
                    raise ValueError(remote_error) from error
            except (ValueError, AttributeError) as details_error:
                if str(details_error) in ('legacy_remote_name_missing', 'legacy_remote_name_mismatch', 'steam_account_history_conflict'):
                    raise
        if error.code == 422:
            try:
                if json.loads(error.read(4096)).get('error') == 'invalid_statistics':
                    raise ValueError('invalid_statistics') from error
            except (ValueError, AttributeError) as details_error:
                if str(details_error) == 'invalid_statistics':
                    raise
        raise


def _activity_character_allowed():
    """The v1 heartbeat updates the historical profile, not a new character."""
    from application import character_consent, leaderboard_characters
    try:
        uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.execute('BEGIN')
            namespace = active_namespace()
            state = leaderboard_characters.state(db) if namespace.origin is None else leaderboard_characters.state(db, namespace=namespace)
            if not state:
                return False
            selected = db.execute('SELECT selected_id FROM tracker_character_selection WHERE id=1').fetchone()
            if not selected or not selected[0]:
                return False
            if namespace.origin is None:
                return bool(character_consent.allowed(db, selected[0]) and
                            character_consent.allowed(db, state['legacy_character_id']))
            return bool(character_consent.allowed(db, selected[0], namespace=namespace) and
                        character_consent.allowed(db, state['legacy_character_id'], namespace=namespace))
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False


def send_tracker_activity():
    """Publish activity only for an enabled, already linked leaderboard account."""
    with _LOCK:
        from application import character_recovery
        if character_recovery.startup_error():
            return False
        enabled, ident, encrypted, pending, server = _settings()
        root = _base_url()
        if (not enabled or pending or not ident or not encrypted or not root or server != root
                or _login_cancel_pending() or not _activity_character_allowed()):
            return False
        token = _stored_token(root)
        _call('POST', 'remote:activity', token=token, root=root)
        return True


def _avatar_for_upload(value):
    """Apply the same size and image checks to v1 and character avatars."""
    avatar = str(value or '')
    try:
        if avatar and not avatar.startswith('data:'):
            avatar = 'data:image/jpeg;base64,' + avatar
        prefix, encoded = avatar.split(',', 1)
        if prefix not in ('data:image/jpeg;base64', 'data:image/png;base64', 'data:image/webp;base64'):
            raise ValueError('Unsupported avatar')
        image_bytes = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(image_bytes)) as image:
            if image.width > 8192 or image.height > 8192:
                raise ValueError('Avatar dimensions too large')
            if image.width > 1024 or image.height > 1024 or len(image_bytes) > 200_000:
                image.thumbnail((1024, 1024))
                output = io.BytesIO()
                image.convert('RGB').save(output, 'JPEG', quality=80, optimize=True)
                avatar = 'data:image/jpeg;base64,' + base64.b64encode(output.getvalue()).decode('ascii') if output.tell() <= 200_000 else None
    except (ValueError, TypeError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        avatar = None
    return avatar


def _character_avatar_for_upload(path, character_id):
    from application import character_profiles
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute('BEGIN')
        return _avatar_for_upload(character_profiles.avatar_for(db, character_id))


def _profile():
    profile = init.load_user()[0]
    name = str(profile[1]).strip()
    if not name or len(name) > 80:
        raise ValueError('profile_required')
    if not STORE_BUILD and not name.endswith(' (dev)'):
        # Preserve the local character profile; only the published name is
        # marked. Reserve space for the suffix within the API's 80-char limit.
        name = name[:74].rstrip() + ' (dev)'
    try:
        level = int(profile[19])
        if not 1 <= level <= 713:
            level = None
    except (ValueError, TypeError):
        level = None
    avatar = _avatar_for_upload(profile[6])
    locale = game_language.selected(str(profile[5] or '').strip())
    language = next((code for code, value in game_language.UI_TO_GAME.items() if value == locale), None)
    return {'name': name, 'level': level, 'avatar': avatar, 'language': language if language in _LANGUAGES else None, 'event_protocol': 1}


def _event_transition_blocker(db, schema='main', *, namespace=None):
    """Identify unresolved old combat data without reading its contents."""
    if schema not in ('main', 'tracker_user'):
        raise ValueError('invalid schema')
    namespace = _scope(namespace)
    tables = {row[0] for row in db.execute("SELECT name FROM " + schema + ".sqlite_master WHERE type='table'")}
    if namespace.table('leaderboard_event_outbox') in tables and db.execute('SELECT 1 FROM ' + schema + '.' + namespace.quoted('leaderboard_event_outbox') + ' LIMIT 1').fetchone():
        return 'pending_events'
    if namespace.table('leaderboard_event_state') in tables and db.execute('SELECT 1 FROM ' + schema + '.' + namespace.quoted('leaderboard_event_state') + ' WHERE active_match IS NOT NULL OR last_no_result IS NOT NULL LIMIT 1').fetchone():
        return 'active_match'
    return None


def _unbound_events_pending():
    """Fail closed if the old outbox cannot be inspected without writing."""
    try:
        path = Path(init.database_user)
        if not path.is_file():
            return 'invalid_data'
        with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
            return _event_transition_blocker(db)
    except (OSError, ValueError, sqlite3.Error):
        return 'invalid_data'


def _credentials(root):
    """Create or load the credential while holding _LOCK."""
    enabled, ident, encrypted, pending, server = _settings()
    namespace = active_namespace()
    if not namespace.network_allowed:
        raise RuntimeError('not_configured')
    if namespace.origin is not None and root != namespace.origin:
        raise RuntimeError('server_changed')
    if not enabled or pending:
        raise _ParticipationDisabled('disabled')
    if encrypted:
        if server != root:
            raise RuntimeError('server_changed')
        return _stored_token(root)
    # A Store build must not silently overwrite an incomplete old identity.
    if (FROZEN or namespace.origin is not None) and (ident or server):
        raise RuntimeError('server_changed')
    if FROZEN or namespace.origin is not None:
        with closing(_db()) as db:
            consent_url, legacy_guard = db.execute('SELECT server_consent_url,legacy_unbound_guard FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
        if legacy_guard:
            raise RuntimeError(_unbound_events_pending() or 'fresh_consent_required')
        if consent_url != root:
            raise RuntimeError('fresh_consent_required')
    ident = str(uuid.uuid4())
    result = _call('POST', 'remote:register', {'uuid': ident, 'consent_version': '1'}, root=root)
    if not isinstance(result, dict) or result.get('uuid') != ident or not isinstance(result.get('token'), str):
        raise ValueError('Invalid registration')
    token = result['token']
    encrypted = win32crypt.CryptProtectData(token.encode('utf-8'), 'Elden Ring PvP Tracker', None, None, None, 0)
    with closing(_db()) as db, db:
        db.execute('UPDATE ' + _table('online_leaderboard') + ' SET uuid=?,token=?,server_url=? WHERE id=1', (ident, encrypted, root))
    return token


def _stored_token(root, *, namespace=None):
    namespace = _scope(namespace)
    if not namespace.network_allowed:
        raise RuntimeError('not_configured')
    if namespace.origin is not None and root != namespace.origin:
        raise RuntimeError('server_changed')
    connection = _db() if namespace.origin is None else _db(namespace=namespace)
    with closing(connection) as db:
        current_token, pending_rotation, pending_recovery, server = db.execute('SELECT token,rotation_token,recovery_payload,server_url FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
    if server != root or not current_token:
        raise RuntimeError('server_changed')
    token = win32crypt.CryptUnprotectData(current_token, None, None, None, 0)[1].decode('utf-8')
    if pending_rotation:
        token = (_complete_token_rotation(root, token, pending_rotation) if namespace.origin is None else
                 _complete_token_rotation(root, token, pending_rotation, namespace=namespace))
    if pending_recovery:
        return (_complete_recovery(root, token, pending_recovery) if namespace.origin is None else
                _complete_recovery(root, token, pending_recovery, namespace=namespace))
    return token


def _complete_token_rotation(root, old_token, encrypted_new, *, namespace=None):
    namespace = _scope(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise RuntimeError('server_changed')
    new_token = win32crypt.CryptUnprotectData(encrypted_new, None, None, None, 0)[1].decode('utf-8')
    try:
        result = _call('POST', 'remote:rotate_token', {'new_token':new_token}, old_token, root=root)
    except HTTPError as error:
        if error.code != 401:
            raise
        # The server may have committed the rotation before its response was lost.
        result = _call('POST', 'remote:rotate_token', {'new_token':new_token}, new_token, root=root)
    if not isinstance(result, dict) or result.get('ok') is not True:
        raise ValueError('invalid_rotation_response')
    connection = _db() if namespace.origin is None else _db(namespace=namespace)
    with closing(connection) as db, db:
        db.execute('UPDATE ' + namespace.quoted('online_leaderboard') + ' SET token=?,rotation_token=NULL WHERE id=1 AND rotation_token=?', (encrypted_new, encrypted_new))
    return new_token


def _rotate_token(root, token):
    encrypted_new = win32crypt.CryptProtectData(secrets.token_hex(32).encode('ascii'), 'Elden Ring PvP Tracker', None, None, None, 0)
    with closing(_db()) as db, db:
        db.execute('UPDATE ' + _table('online_leaderboard') + ' SET rotation_token=? WHERE id=1', (encrypted_new,))
    return _complete_token_rotation(root, token, encrypted_new)


def _complete_recovery(root, token, encrypted_payload, *, namespace=None):
    namespace = _scope(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise RuntimeError('server_changed')
    payload = json.loads(win32crypt.CryptUnprotectData(encrypted_payload, None, None, None, 0)[1].decode('utf-8'))
    try:
        result = _call('POST', 'remote:steam_recovery', {'uuid':payload['uuid'], 'new_token':payload['new_token']}, token, root=root, extra_headers={'X-Steam-Recovery':payload['grant']})
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise ValueError('invalid_recovery_response')
    except HTTPError as error:
        if error.code == 409:
            connection = _db() if namespace.origin is None else _db(namespace=namespace)
            with closing(connection) as db, db:
                db.execute('UPDATE ' + namespace.quoted('online_leaderboard') + ' SET recovery_payload=NULL WHERE id=1 AND recovery_payload=?', (encrypted_payload,))
            raise
        if error.code != 401:
            raise
        # If the server committed before its response was lost, the new token
        # is already active even after the short-lived recovery grant expired.
        try:
            status = _remote_steam_status(root, payload['new_token'])
            if not status['connected'] or status['steam_id'] != payload['steam_id']:
                raise ValueError('invalid_recovery_identity')
        except HTTPError as token_error:
            if token_error.code == 401:
                connection = _db() if namespace.origin is None else _db(namespace=namespace)
                with closing(connection) as db, db:
                    db.execute('UPDATE ' + namespace.quoted('online_leaderboard') + ' SET recovery_payload=NULL WHERE id=1 AND recovery_payload=?', (encrypted_payload,))
            raise
    encrypted_token = win32crypt.CryptProtectData(payload['new_token'].encode('ascii'), 'Elden Ring PvP Tracker', None, None, None, 0)
    connection = _db() if namespace.origin is None else _db(namespace=namespace)
    with closing(connection) as db, db:
        db.execute('UPDATE ' + namespace.quoted('online_leaderboard') + ' SET uuid=?,token=?,recovery_payload=NULL,rotation_token=NULL WHERE id=1 AND recovery_payload=?', (payload['uuid'], encrypted_token, encrypted_payload))
    return payload['new_token']


def _remote_steam_status(root, token):
    result = _call('GET', 'remote:steam_status', token=token, root=root)
    if not isinstance(result, dict) or not isinstance(result.get('connected'), bool):
        raise ValueError('invalid_steam_status')
    if result['connected']:
        steam_id = result.get('steam_id')
        if not isinstance(steam_id, str) or len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit() or not '76561197960265729' <= steam_id <= '76561202255233023':
            raise ValueError('invalid_steam_identity')
    return result


def _verified_steam(root, token):
    result = _remote_steam_status(root, token)
    return result.get('steam_id') if result['connected'] else None


def _ensure_event_consent(root, token):
    try:
        result = _call('POST', 'remote:event_consent', {'consent':True, 'version':'events-1'}, token, root=root)
    except HTTPError as error:
        if error.code in (404, 405, 426):
            raise ValueError('server_update_required') from error
        raise
    if not isinstance(result, dict) or result.get('ok') is not True:
        raise ValueError('server_update_required')


def _send_events(root, token, baseline_only=False, *, route='remote:legacy_events', namespace=None):
    """Send ordered batches and remove only IDs acknowledged by the server."""
    namespace = _scope(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise ValueError('server_changed')
    names = {name: namespace.quoted(name) for name in (
        'leaderboard_event_outbox', 'leaderboard_character_events', 'leaderboard_character_legacy_events',
        'leaderboard_character_withdrawn_events', 'leaderboard_character_matches', 'leaderboard_baseline_events')}
    def exists(db, name):
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table(name),)).fetchone())
    def char_state(db):
        return leaderboard_characters.state(db) if namespace.origin is None else leaderboard_characters.state(db, namespace=namespace)
    def consented(db, ident):
        return character_consent.allowed(db, ident) if namespace.origin is None else character_consent.allowed(db, ident, namespace=namespace)
    while True:
        with closing(sqlite3.connect(init.database_user, timeout=10)) as db:
            from application import character_consent, leaderboard_characters
            state = char_state(db)
            if not state or not consented(db, state['legacy_character_id']):
                return
            if not exists(db, 'leaderboard_event_outbox'):
                return
            # Character-tagged events belong only to the v2 protocol. An old
            # baseline drain must never acknowledge or transmit them as v1.
            character_events = exists(db, 'leaderboard_character_events')
            unassigned = ' AND NOT EXISTS (SELECT 1 FROM ' + names['leaderboard_character_events'] + ' c WHERE c.event_id=o.event_id)' if character_events else ''
            legacy_events = exists(db, 'leaderboard_character_legacy_events')
            if not legacy_events:
                return
            unassigned += ' AND EXISTS (SELECT 1 FROM ' + names['leaderboard_character_legacy_events'] + ' l WHERE l.event_id=o.event_id)'
            if exists(db, 'leaderboard_character_withdrawn_events'):
                unassigned += ' AND NOT EXISTS (SELECT 1 FROM ' + names['leaderboard_character_withdrawn_events'] + ' w WHERE w.event_id=o.event_id)'
            if exists(db, 'leaderboard_character_matches'):
                unassigned += ' AND NOT EXISTS (SELECT 1 FROM ' + names['leaderboard_character_matches'] + ' m WHERE m.match_id=o.match_id AND m.consented=0)'
            if baseline_only:
                rows = db.execute('SELECT o.event_id,o.match_id,o.mode,o.kind,o.occurred_at FROM ' + names['leaderboard_event_outbox'] + ' o JOIN ' + names['leaderboard_baseline_events'] + ' b ON b.event_id=o.event_id WHERE 1=1' + unassigned + ' ORDER BY o.rowid LIMIT 100').fetchall()
            else:
                rows = db.execute('SELECT o.event_id,o.match_id,o.mode,o.kind,o.occurred_at FROM ' + names['leaderboard_event_outbox'] + ' o WHERE 1=1' + unassigned + ' ORDER BY o.rowid LIMIT 100').fetchall()
        with closing(_db(namespace=namespace)) as settings:
            allowed = settings.execute('SELECT enabled,event_permission FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        if not rows or not allowed[0] or not allowed[1]:
            return
        try:
            events = [{'event_id':row[0], 'match_id':row[1], 'mode':decrypt_value(row[2]).decode('utf-8'), 'kind':decrypt_value(row[3]).decode('utf-8'), 'occurred_at':decrypt_value(row[4]).decode('utf-8')} for row in rows]
        except Exception as error:
            raise ValueError('event_conflict') from error
        if any(event['kind'] == 'defense_extra_victory' for event in events):
            # Older servers interpret a new match as abandoning the current
            # defense. Never submit the new atomic event without an explicit
            # capability; leave this ordered batch untouched until supported.
            try:
                status = _remote_steam_status(root, token)
            except HTTPError as error:
                if error.code in (404, 405, 426):
                    raise ValueError('server_update_required') from error
                raise
            if not isinstance(status, dict):
                raise ValueError('server_update_required')
            capabilities = status.get('capabilities')
            if not isinstance(capabilities, list) or 'defense_extra_victory' not in capabilities:
                raise ValueError('server_update_required')
        try:
            # Re-check immediately before sending; opt-out is serialized with
            # sync in the application and is also fail-closed here.
            from application import character_consent, leaderboard_characters
            with closing(sqlite3.connect(init.database_user, timeout=10)) as check:
                current = char_state(check)
                if not current or not consented(check, current['legacy_character_id']):
                    return
            with closing(sqlite3.connect(init.database_user, timeout=10)) as submitted, submitted:
                submitted.execute('BEGIN IMMEDIATE')
                if namespace.origin is None:
                    character_consent.record_submitted_starts(submitted, current['legacy_character_id'], 'deferred_legacy', events)
                else:
                    character_consent.record_submitted_starts(submitted, current['legacy_character_id'], 'deferred_legacy', events, namespace=namespace)
            result = _call('POST', route, {'events':events}, token, root=root)
        except HTTPError as error:
            if error.code in (409, 422):
                raise ValueError('event_conflict') from error
            if error.code in (404, 405, 426):
                raise ValueError('server_update_required') from error
            raise
        identifiers = [row[0] for row in rows]
        if not isinstance(result, dict) or result.get('accepted') != identifiers:
            raise ValueError('invalid_event_acknowledgement')
        with closing(sqlite3.connect(init.database_user, timeout=10)) as db, db:
            db.executemany('DELETE FROM ' + names['leaderboard_event_outbox'] + ' WHERE event_id=?', [(ident,) for ident in identifiers])
            if baseline_only:
                db.executemany('DELETE FROM ' + names['leaderboard_baseline_events'] + ' WHERE event_id=?', [(ident,) for ident in identifiers])


def _ensure_baseline(root, token, *, baseline_route='remote:legacy_baseline', events_route='remote:legacy_events', namespace=None):
    """Import local totals once, after draining the snapshot's queued events."""
    namespace = _scope(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise ValueError('server_changed')
    enabled, ident, encrypted, pending, server = _settings() if namespace.origin is None else _settings(namespace=namespace)
    if not enabled or pending or not ident or not encrypted or server != root:
        raise ValueError('baseline_conflict')
    from application import character_consent, leaderboard_characters
    with closing(sqlite3.connect(init.database_user, timeout=10)) as db:
        state = leaderboard_characters.state(db) if namespace.origin is None else leaderboard_characters.state(db, namespace=namespace)
        allowed = (state and (character_consent.allowed(db, state['legacy_character_id']) if namespace.origin is None else
                             character_consent.allowed(db, state['legacy_character_id'], namespace=namespace)))
        if not allowed:
            raise ValueError('character_consent_required')
        present = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('leaderboard_baseline_state'),)).fetchone()
        if not present or not db.execute('SELECT 1 FROM ' + namespace.quoted('leaderboard_baseline_state') + ' WHERE id=1 AND server=? AND installation=?', (root, ident)).fetchone():
            raise ValueError('baseline_conflict')
    tracking = sys.modules.get('application.functions')
    payload = (leaderboard_baseline.capture(init.database_user, root, ident, bool(getattr(tracking, 'fight', False))) if namespace.origin is None else
               leaderboard_baseline.capture(init.database_user, root, ident, bool(getattr(tracking, 'fight', False)), namespace=namespace))
    if payload is None:
        return
    if namespace.origin is None:
        _send_events(root, token, baseline_only=True, route=events_route)
    else:
        _send_events(root, token, baseline_only=True, route=events_route, namespace=namespace)
    if namespace.origin is None:
        still_enabled = _settings()[0] and _event_permission()
    else:
        with closing(_db(namespace=namespace)) as settings:
            row = settings.execute('SELECT enabled,event_permission FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
            still_enabled = bool(row and row[0] and row[1])
    if not still_enabled:
        raise ValueError('baseline_wait')
    with closing(sqlite3.connect(init.database_user, timeout=10)) as db:
        current = leaderboard_characters.state(db) if namespace.origin is None else leaderboard_characters.state(db, namespace=namespace)
        allowed = (current and (character_consent.allowed(db, current['legacy_character_id']) if namespace.origin is None else
                               character_consent.allowed(db, current['legacy_character_id'], namespace=namespace)))
        if not allowed:
            raise ValueError('character_consent_required')
    try:
        result = _call('POST', baseline_route, payload, token, root=root)
    except HTTPError as error:
        if error.code == 409:
            raise ValueError('baseline_conflict') from error
        if error.code in (404, 405, 426):
            raise ValueError('server_update_required') from error
        raise
    if not isinstance(result, dict) or result.get('import_id') != payload['import_id']:
        raise ValueError('baseline_conflict')
    if namespace.origin is None:
        leaderboard_baseline.complete(init.database_user, root, ident, payload['import_id'])
    else:
        leaderboard_baseline.complete(init.database_user, root, ident, payload['import_id'], namespace=namespace)


def _clear_event_outbox(*, namespace=None):
    namespace = _scope(namespace)
    with closing(sqlite3.connect(init.database_user, timeout=10)) as db, db:
        from application import leaderboard_characters
        # This is called only after the server deletion succeeds (or when no
        # remote identity existed). Preserve all local character counters.
        db.execute('BEGIN IMMEDIATE')
        if namespace.origin is None:
            leaderboard_characters.clear_after_remote_deletion(db)
        else:
            leaderboard_characters.clear_after_remote_deletion(db, namespace=namespace)


def _sync():
    """Measure actual leaderboard sync attempts without initiating requests."""
    with _LOCK:
        started = time.monotonic()
        previous = getattr(_SYNC_ACTIVITY, 'attempted', None)
        _SYNC_ACTIVITY.attempted = False
        try:
            result = _sync_impl()
            state = _STATUS['state']
        except Exception:
            if _SYNC_ACTIVITY.attempted:
                _record_sync_metric(started, False)
            raise
        finally:
            attempted = _SYNC_ACTIVITY.attempted
            if previous is None:
                del _SYNC_ACTIVITY.attempted
            else:
                _SYNC_ACTIVITY.attempted = previous or attempted
        if attempted and state not in ('disabled', 'event_consent_required', 'steam_login_required',
                                        'deleted', 'delete_pending', 'steam_cancel_pending',
                                        'language_remove_pending', 'steam_remove_pending', 'baseline_wait'):
            _record_sync_metric(started, state == 'success')
        return result


def _record_sync_metric(started, success):
    try:
        usage_metrics.record_sync(time.monotonic() - started, success)
    except Exception:
        # Diagnostics must never change synchronization or retry behavior.
        app.logger.exception('Unable to record leaderboard synchronization metric')


def _publish_character_metadata(root, token, verified_steam, *, namespace=None):
    """Publish current optional metadata while holding the synchronization lock."""
    namespace = _scope(namespace)
    if namespace.origin is not None and root != namespace.origin:
        raise ValueError('server_changed')
    language = init.get_selected_language()
    if namespace.origin is None:
        share_steam, steam_removal = _steam_settings()
        share_language = _language_permission() == 1 and not _language_remove_pending()
        current = _settings()
        enabled = current[0] and not current[3] and _event_permission()
    else:
        with closing(_db(namespace=namespace)) as db:
            row = db.execute('SELECT enabled,delete_pending,event_permission,steam_permission,steam_remove_pending,language_permission,language_remove_pending FROM ' + namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
        if not row:
            raise ValueError('identity_unavailable')
        enabled = row[0] and not row[1] and row[2]
        share_steam, steam_removal = bool(row[3]), bool(row[4])
        share_language = row[5] == 1 and not row[6]
    payload = {
        'steam_id': verified_steam if share_steam and not steam_removal else None,
        'language': language if share_language and language in _LANGUAGES else None,
    }
    if not enabled:
        raise ValueError('event_consent_required')
    response = _call('PUT', 'remote:metadata', payload, token, root=root)
    if not isinstance(response, dict) or response.get('ok') is not True:
        raise ValueError('character_sync_conflict')


def _sync_impl():
    with _LOCK:
        from application import character_enriched_sync, character_recovery
        namespace = active_namespace()
        if not namespace.network_allowed:
            _STATUS['state'] = 'not_configured'
            return 'not_configured'
        enabled, ident, encrypted, pending, server = _settings()
        # An old or incomplete identity may still carry a pending operation.
        # Even without a readable token, a Store build must not treat that
        # operation as completed or clear its queued events locally.
        if FROZEN and server != _DEFAULT_BASE_URL and (server or ident or encrypted):
            if pending:
                _STATUS['state'] = 'delete_pending'
                return 'delete_failed'
            if _login_cancel_pending():
                _STATUS['state'] = 'steam_cancel_pending'
                return 'steam_cancel_failed'
            if _language_remove_pending():
                _STATUS['state'] = 'language_remove_pending'
                return 'language_delete_failed'
            if _steam_settings()[1]:
                _STATUS['state'] = 'steam_remove_pending'
                return 'steam_delete_failed'
        # Rich-profile revocations use a separate generation token. Process
        # them before a global deletion discards the installation credential.
        try:
            rich_pending = (character_enriched_sync.has_pending(init.database_user) if namespace.origin is None else
                            character_enriched_sync.has_pending(init.database_user, namespace=namespace))
            if rich_pending:
                if not ident or not encrypted or not server:
                    raise ValueError('enriched_withdrawal_origin_mismatch')
                if namespace.origin is None:
                    character_enriched_sync.withdraw_pending(
                        init.database_user, server, ident, _stored_token(server),
                        send=_call, decrypt=decrypt_value)
                else:
                    character_enriched_sync.withdraw_pending(
                        init.database_user, server, ident, _stored_token(server),
                        send=_call, decrypt=decrypt_value, namespace=namespace)
        except Exception:
            _STATUS['state'] = 'enriched_withdrawal_pending'
            _STATUS['enriched_sync_state'] = 'withdrawal_pending'
            return 'enriched_withdrawal_pending'
        if pending:
            try:
                # The intent lives in the user DB and was committed before
                # settings changed. Recover after a crash between those writes.
                _store_finish_observation_withdrawal(namespace, disabled=not enabled)
                if not _store_drain_observations_before_identity_change(namespace):
                    raise RuntimeError('observation_withdrawal_pending')
                if _store_observation_identity_in_use(namespace):
                    raise RuntimeError('observation_withdrawal_pending')
                if encrypted:
                    # A bearer credential must never fall back to a newly
                    # configured server when its original destination is lost.
                    if not server:
                        raise RuntimeError('server_changed')
                    _call('DELETE', 'remote:profile', token=_stored_token(server), root=server)
                elif ident or server:
                    # Never assume that an existing remote profile was deleted
                    # when its credential is missing or unreadable.
                    raise RuntimeError('delete_pending')
                _clear_event_outbox()
                with closing(_db()) as db, db:
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET uuid=NULL,token=NULL,rotation_token=NULL,recovery_payload=NULL,delete_pending=0,server_url=NULL,steam_permission=0,steam_remove_pending=0,language_remove_pending=0,steam_login_cancel_pending=0 WHERE id=1')
                _STATUS['state'] = 'deleted'
            except Exception:
                _STATUS['state'] = 'delete_pending'
                return 'delete_failed'
            return 'deleted'
        if _login_cancel_pending():
            try:
                if encrypted:
                    if not server:
                        raise RuntimeError('server_changed')
                    token = _stored_token(server)
                    _call('DELETE', 'remote:steam_login', token=token, root=server)
                with closing(_db()) as db, db:
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET steam_login_cancel_pending=0 WHERE id=1')
            except Exception:
                _STATUS['state'] = 'steam_cancel_pending'
                return 'steam_cancel_failed'
        if _language_remove_pending():
            try:
                if encrypted:
                    if not server:
                        raise RuntimeError('server_changed')
                    token = _stored_token(server)
                    _call('DELETE', 'remote:language', token=token, root=server)
                with closing(_db()) as db, db:
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET language_remove_pending=0 WHERE id=1')
            except Exception:
                _STATUS['state'] = 'language_remove_pending'
                return 'language_delete_failed'
        steam_allowed, steam_pending = _steam_settings()
        if steam_pending:
            try:
                if encrypted:
                    if not server:
                        raise RuntimeError('server_changed')
                    token = _stored_token(server)
                    _call('DELETE', 'remote:steam_unlink', token=token, root=server)
                with closing(_db()) as db, db:
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET steam_remove_pending=0 WHERE id=1')
            except Exception:
                _STATUS['state'] = 'steam_remove_pending'
                return 'steam_delete_failed'
        if character_recovery.startup_error():
            _STATUS['state'] = 'character_recovery_error'
            return 'character_recovery_error'
        if not enabled:
            _STATUS['state'] = 'disabled'
            return
        if not _event_permission():
            _STATUS['state'] = 'event_consent_required'
            return
        try:
            root = _base_url()
            if not root:
                raise RuntimeError('not_configured')
            token = _credentials(root)
            steam_id = _verified_steam(root, token)
            if not steam_id:
                _STATUS['state'] = 'steam_login_required'
                return
            if not _settings()[0] or not _event_permission():
                _STATUS['state'] = 'disabled' if not _settings()[0] else 'event_consent_required'
                return
            _ensure_event_consent(root, token)
            # A staged character selection has its own frozen legacy baseline
            # and per-character queues. Do not send it through the v1 profile
            # path, which has only one score per installation.
            from application import leaderboard_characters
            with closing(sqlite3.connect(init.database_user, timeout=10)) as character_db:
                character_protocol = (leaderboard_characters.state(character_db) if namespace.origin is None else
                                      leaderboard_characters.state(character_db, namespace=namespace))
            if character_protocol is None:
                # A v1 profile has no individual permission. Preserve its
                # old outbox, but do not publish it before binding a profile.
                _STATUS['state'] = 'character_consent_required'
                return
            if character_protocol is not None:
                from application import leaderboard_characters_sync
                # Registration may have just created the installation ID.
                current_settings = _settings()
                ident, encrypted = current_settings[1:3]
                if not ident or current_settings[4] != root:
                    raise ValueError('character_sync_conflict')
                status = _remote_steam_status(root, token)
                if not status['connected'] or status.get('steam_id') != steam_id:
                    raise ValueError('character_account_mismatch')
                capabilities = status.get('capabilities') if isinstance(status, dict) else None
                def still_allowed():
                    current = _settings()
                    return current[0] and not current[3] and _event_permission()
                if namespace.origin is None:
                    leaderboard_characters_sync.synchronize(
                        init.database_user, root, ident, token, steam_id, capabilities,
                        call=_call, allowed=still_allowed, ensure_legacy_baseline=_ensure_baseline,
                        send_legacy_events=_send_events,
                        ensure_deferred_baseline=lambda origin, auth: _ensure_baseline(
                            origin, auth, baseline_route='remote:deferred_baseline',
                            events_route='remote:deferred_events'),
                        send_deferred_events=lambda origin, auth: _send_events(
                            origin, auth, route='remote:deferred_events'),
                        development=not STORE_BUILD,
                        publish_metadata=_publish_character_metadata,
                        character_avatar=_character_avatar_for_upload)
                else:
                    def ensure_deferred(origin, auth, *, namespace):
                        return _ensure_baseline(origin, auth, baseline_route='remote:deferred_baseline',
                                                events_route='remote:deferred_events', namespace=namespace)
                    def send_deferred(origin, auth, *, namespace):
                        return _send_events(origin, auth, route='remote:deferred_events', namespace=namespace)
                    leaderboard_characters_sync.synchronize(
                        init.database_user, root, ident, token, steam_id, capabilities,
                        call=_call, allowed=still_allowed, ensure_legacy_baseline=_ensure_baseline,
                        send_legacy_events=_send_events, ensure_deferred_baseline=ensure_deferred,
                        send_deferred_events=send_deferred, development=not STORE_BUILD,
                        publish_metadata=_publish_character_metadata,
                        character_avatar=_character_avatar_for_upload, namespace=namespace)
                try:
                    rich_active = (character_enriched_sync.has_active(init.database_user) if namespace.origin is None else
                                   character_enriched_sync.has_active(init.database_user, namespace=namespace))
                    if rich_active:
                        if not isinstance(capabilities, list) or 'character_enriched_profile_v1' not in capabilities:
                            _STATUS['enriched_sync_state'] = 'server_update_required'
                            _STATUS['enriched_confirmed'] = set()
                        else:
                            if namespace.origin is None:
                                confirmed = character_enriched_sync.publish(
                                    init.database_user, root, ident, token, capabilities,
                                    send=_call, decrypt=decrypt_value, permitted=still_allowed)
                            else:
                                confirmed = character_enriched_sync.publish(
                                    init.database_user, root, ident, token, capabilities,
                                    send=_call, decrypt=decrypt_value, permitted=still_allowed, namespace=namespace)
                            _STATUS['enriched_confirmed'] = set(confirmed)
                            _STATUS['enriched_sync_state'] = 'synced' if confirmed else 'pending'
                    else:
                        _STATUS['enriched_sync_state'] = 'disabled'
                        _STATUS['enriched_confirmed'] = set()
                except Exception:
                    # Keep the independent leaderboard sync usable; retry the
                    # enriched snapshot on the next ordinary synchronization.
                    _STATUS['enriched_sync_state'] = 'offline'
                    _STATUS['enriched_confirmed'] = set()
                _STATUS['state'] = 'success'
                return
        except Exception as error:
            try:
                rich_active = (character_enriched_sync.has_active(init.database_user) if namespace.origin is None else
                               character_enriched_sync.has_active(init.database_user, namespace=namespace))
                if rich_active:
                    _STATUS['enriched_sync_state'] = 'offline'
                    _STATUS['enriched_confirmed'] = set()
            except (OSError, sqlite3.Error, ValueError):
                _STATUS['enriched_sync_state'] = 'offline'
            if isinstance(error, (HTTPError, URLError, OSError, sqlite3.Error)):
                from application import error_reports
                category = 'http' if isinstance(error, HTTPError) else ('storage' if isinstance(error, sqlite3.Error) else 'network')
                error_reports.report('leaderboard', category, error, error.code if isinstance(error, HTTPError) else None)
            _STATUS['state'] = str(error) if str(error) in ('not_configured', 'profile_required', 'invalid_statistics', 'server_changed', 'fresh_consent_required', 'pending_events', 'active_match', 'invalid_data', 'event_conflict', 'server_update_required', 'baseline_conflict', 'baseline_wait', 'character_sync_conflict', 'character_account_mismatch', 'character_selection_required', 'character_consent_required', 'legacy_character_consent_required', 'legacy_remote_name_missing', 'legacy_remote_name_mismatch') else 'offline'
            if (ident and encrypted and getattr(error, 'tracker_replay_safe', False) and network_retry.transient(error)):
                return ('retry_transient', network_retry.retry_after(error), ident, encrypted)


def _enable_existing_participation_events(namespace):
    """Enable future events for an existing, bound ranking installation.

    Locks and a single transaction prevent an old epoch from being reused or
    an interrupted withdrawal from being skipped. Missing identity is retried.
    """
    if not namespace.network_allowed or not _CHARACTER_SELECTION_LOCK.acquire(blocking=False):
        return False
    try:
        if not _LOCK.acquire(blocking=False):
            return False
        try:
            if _store_observation_withdrawal_pending(namespace):
                return False
            with closing(_db()) as db:
                store = _store_observation_protocol(namespace)
                if store:
                    path = Path(init.database_user).resolve()
                    if not path.is_file():
                        return False
                    db.execute('ATTACH DATABASE ? AS tracker_user', (path.as_uri() + '?mode=rw',))
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT enabled,event_permission,delete_pending,steam_login_cancel_pending,'
                                 'uuid,token,server_url,server_transition_nonce FROM ' +
                                 namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
                if (not row or row[0] != 1 or row[1] != 0 or row[2] or row[3] or
                        not row[4] or not row[5] or not row[6] or row[6] != _base_url() or row[7] or
                        (namespace.origin is not None and row[6] != namespace.origin)):
                    db.rollback()
                    return False
                if store:
                    from application import steam_observation_consent
                    if not steam_observation_consent._uuid(row[4]):
                        db.rollback()
                        return False
                from application import steam_game_names
                steam_game_names.rotate_share_token(db, namespace)
                if store:
                    steam_observation_consent.rotate_authorization(
                        db, namespace, '*', schema='tracker_user', settings_schema='main')
                db.execute('UPDATE ' + namespace.quoted('online_leaderboard') +
                           ' SET event_permission=1 WHERE id=1')
                db.commit()
            history = sys.modules.get('application.steam_history')
            invalidate = getattr(history, 'invalidate_peer_ping_authorization', None)
            if callable(invalidate):
                invalidate()
            steam_game_names.wake_sync()
            return True
        finally:
            _LOCK.release()
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return False
    finally:
        _CHARACTER_SELECTION_LOCK.release()


@app.route('/online-leaderboard/settings', methods=['GET', 'POST'])
def online_leaderboard_settings():
    # Character association and participation changes span different SQLite
    # databases. Serialize them so a concurrent opt-in cannot change whether
    # the legacy profile needs explicit association during the selection.
    if request.method != 'POST':
        _enable_existing_participation_events(active_namespace())
        return _online_leaderboard_settings_impl()
    if not _CHARACTER_SELECTION_LOCK.acquire(blocking=False):
        return jsonify(error='busy'), 409
    try:
        return _online_leaderboard_settings_impl()
    finally:
        _CHARACTER_SELECTION_LOCK.release()


def _character_consent_initialized():
    """Never reinterpret a new global opt-in as an historical one."""
    try:
        uri = Path(init.database_user).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            namespace = active_namespace()
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('leaderboard_character_consent_migration'),)).fetchone()
            if not exists:
                return False
            row = db.execute('SELECT prior_global,applied FROM ' + namespace.quoted('leaderboard_character_consent_migration') + ' WHERE id=1').fetchone()
            return bool(row and row[0] in (0, 1) and row[1] in (0, 1))
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return False


def _online_leaderboard_settings_impl():
    global _RECOVERY_GRANT, _AUTO_LOGIN_PROOF
    namespace = active_namespace()
    table = namespace.quoted('online_leaderboard')
    if request.method == 'POST':
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='invalid_request'), 400
        enabled = data.get('enabled')
        if not isinstance(enabled, bool) or (enabled and data.get('consent') is not True) or (not enabled and data.get('remove') not in (True, False)):
            return jsonify(error='invalid_request'), 400
        if not namespace.network_allowed:
            return jsonify(error='not_configured'), 409
        if namespace.origin is not None and enabled and _base_url() != namespace.origin:
            return jsonify(error='server_changed'), 409
        try:
            if enabled and _store_observation_withdrawal_pending(namespace):
                return jsonify(error='observation_withdrawal_pending'), 409
            if (not enabled and data.get('remove') is False and
                    _store_observation_global_withdrawal_pending(namespace)):
                return jsonify(error='observation_withdrawal_pending'), 409
        except (OSError, sqlite3.Error, ValueError):
            return jsonify(error='invalid_data'), 409
        # Do not transfer orphaned events from a prior, unbound installation
        # under a new server's consent. Lock both databases for the final check
        # and consent update; an old active monitor must first be stopped.
        tracking = None
        try:
            with closing(_db()) as db:
                prior = db.execute('SELECT uuid,token,server_url,server_consent_url,legacy_unbound_guard FROM ' + table + ' WHERE id=1').fetchone()
                inspect_old_events = bool(FROZEN and enabled and not any(prior[:3]) and prior[3] != _DEFAULT_BASE_URL)
                if inspect_old_events and prior[4]:
                    tracking = _tracking_module()
                    if not tracking.monitor_lock.acquire(blocking=False):
                        tracking = None
                        return jsonify(error='tracking_running'), 409
                    if tracking.run_monitor or tracking.fight:
                        return jsonify(error='tracking_running'), 409
                if not enabled and data.get('remove') is True:
                    # Check the transition token before committing a durable
                    # withdrawal intent in the other database. The token is
                    # checked again inside the settings transaction below.
                    nonce = db.execute('SELECT server_transition_nonce FROM ' + table + ' WHERE id=1').fetchone()[0]
                    supplied = data.get('transition_nonce')
                    if nonce and (not isinstance(supplied, str) or not supplied.isascii()
                                  or not secrets.compare_digest(supplied, nonce)):
                        return jsonify(error='fresh_consent_required'), 409
                    _store_begin_observation_withdrawal(namespace)
                attached_user = False
                user_schema = 'tracker_user'
                if inspect_old_events or not enabled:
                    path = Path(init.database_user)
                    if not path.is_file():
                        return jsonify(error='invalid_data'), 409
                    if namespace.origin is not None:
                        # Settings and character state share the same user DB
                        # in development, so never attach that file to itself.
                        user_schema = 'main'
                        attached_user = True
                    elif path.is_file():
                        db.execute('ATTACH DATABASE ? AS tracker_user', (path.absolute().as_uri() + '?mode=rw',))
                        attached_user = True
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute('SELECT delete_pending,steam_login_cancel_pending,server_transition_nonce,uuid,token,server_url,server_consent_url,legacy_unbound_guard FROM ' + table + ' WHERE id=1').fetchone()
                    pending, cancel_pending, transition_nonce = row[:3]
                    if enabled and (pending or cancel_pending):
                        return jsonify(error='delete_pending'), 409
                    old_enabled = db.execute('SELECT enabled,event_permission FROM ' + table + ' WHERE id=1').fetchone()
                    if (enabled and namespace.origin is None and old_enabled and not old_enabled[0]
                            and not _character_consent_initialized()):
                        return jsonify(error='character_consent_initialization_required'), 409
                    supplied_nonce = data.get('transition_nonce')
                    if transition_nonce and (not isinstance(supplied_nonce, str) or not supplied_nonce.isascii()
                                             or not secrets.compare_digest(supplied_nonce, transition_nonce)):
                        return jsonify(error='fresh_consent_required'), 409
                    check_old_events = bool(FROZEN and enabled and not any(row[3:6]) and row[6] != _DEFAULT_BASE_URL)
                    if check_old_events:
                        if not inspect_old_events or (row[7] and tracking is None):
                            return jsonify(error='busy'), 409
                        blocker = _event_transition_blocker(db, 'tracker_user')
                        if blocker:
                            return jsonify(error=blocker), 409
                    event_permission = enabled
                    if not old_enabled or bool(old_enabled[0]) != enabled or bool(old_enabled[1]) != event_permission:
                        # A queued local-only observation must not inherit a
                        # later permission. Rotate in the same transaction.
                        history = sys.modules.get('application.steam_history')
                        invalidate = getattr(history, 'invalidate_peer_ping_authorization', None)
                        if callable(invalidate):
                            invalidate()
                        from application import steam_game_names
                        steam_game_names.rotate_share_token(db, namespace)
                    if enabled:
                        db.execute('UPDATE ' + table + ' SET enabled=1,delete_pending=0,language_permission=?,event_permission=?,server_transition_nonce=NULL,server_consent_url=?,legacy_unbound_guard=0 WHERE id=1', (int(data.get('language_consent') is True), int(event_permission), _base_url()))
                    else:
                        db.execute('UPDATE ' + table + ' SET enabled=0,delete_pending=?,steam_login_cancel_pending=? WHERE id=1', (int(data.get('remove') is True), int(data.get('remove') is False)))
                        if attached_user and db.execute("SELECT 1 FROM " + user_schema + ".sqlite_master WHERE type='table' AND name=?", (namespace.table('character_rich_consent'),)).fetchone():
                            db.execute('UPDATE ' + user_schema + '.' + namespace.quoted('character_rich_consent') + ' SET allowed=0,delete_pending=1 WHERE allowed=1')
        except (OSError, ValueError, sqlite3.Error):
            return jsonify(error='invalid_data'), 409
        finally:
            if tracking is not None:
                tracking.monitor_lock.release()
        from application import steam_game_names
        steam_game_names.wake_sync()
        if not enabled:
            _RECOVERY_GRANT = None
            _AUTO_LOGIN_PROOF = None
            _STATUS['state'] = 'delete_pending' if data.get('remove') else 'disabled'
            start_sync()
    enabled, ident, token, pending, server = _settings()
    permission = _language_permission()
    with closing(_db()) as db:
        event_value, transition_nonce, consent_url = db.execute('SELECT event_permission,server_transition_nonce,server_consent_url FROM ' + table + ' WHERE id=1').fetchone()
        event_permission = bool(event_value)
    migration_available = bool(FROZEN and STORE_BUILD and ident and token and server and server != _DEFAULT_BASE_URL)
    server_consent_required = bool(FROZEN and enabled and not ident and not token and not server and consent_url != _DEFAULT_BASE_URL)
    partial_identity = bool(FROZEN and any((ident, token, server)) and not all((ident, token, server)))
    transition_blocked = bool(FROZEN and not any((ident, token, server)) and consent_url != _DEFAULT_BASE_URL and _unbound_events_pending())
    from application import character_enriched_sync
    try:
        selected_rich = (character_enriched_sync.selected_active(init.database_user) if namespace.origin is None else
                         character_enriched_sync.selected_active(init.database_user, namespace=namespace))
        rich_pending = (character_enriched_sync.has_pending(init.database_user) if namespace.origin is None else
                        character_enriched_sync.has_pending(init.database_user, namespace=namespace))
        if rich_pending:
            enriched_state = 'withdrawal_pending'
        elif not selected_rich:
            enriched_state = 'disabled'
        else:
            enriched_state = _STATUS.get('enriched_sync_state', 'pending')
            if enriched_state == 'synced' and selected_rich not in _STATUS.get('enriched_confirmed', set()):
                enriched_state = 'pending'
    except (OSError, sqlite3.Error, ValueError):
        enriched_state = 'offline'
    observation_conflicts = 0
    if enabled and not pending and ident and server and server == _base_url():
        from application import steam_observation_sync
        available = getattr(steam_observation_sync, 'publication_available', None)
        if not FROZEN or (callable(available) and available() is True):
            observation_conflicts = steam_observation_sync.conflict_count((server, ident))
    return jsonify(enabled=enabled, configured=bool(namespace.network_allowed and _base_url()), language_consent_pending=enabled and permission == 0, event_consent_pending=enabled and not event_permission, language_shared=permission == 1, steam_status_observe=True, language_remove_pending=_language_remove_pending(), steam_consent=_steam_settings()[0], steam_remove_pending=_steam_settings()[1], state='delete_pending' if pending else _STATUS['state'], enriched_sync_state=enriched_state, steam_observation_conflicts=observation_conflicts, retry_after_ms=sync_cooldown_remaining_ms(), transition_nonce=transition_nonce, migration_available=migration_available, server_consent_required=server_consent_required, partial_identity=partial_identity, transition_blocked=transition_blocked)


def _tracking_module():
    # Import only during this explicit action, once the tracker has started.
    from application import functions
    return functions


@app.route('/online-leaderboard/migrate-server', methods=['POST'])
def online_leaderboard_migrate_server():
    global _LAST_SYNC_START, _LAST_SYNC_FINISH, _LANGUAGE_SYNC_REQUIRED
    if not FROZEN or not STORE_BUILD:
        return jsonify(error='not_available'), 404
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('confirm') is not True:
        return jsonify(error='invalid_request'), 400
    from application import leaderboard_migration
    tracking = _tracking_module()
    if not tracking.monitor_lock.acquire(blocking=False):
        return jsonify(error='tracking_running'), 409
    try:
        if tracking.run_monitor or tracking.fight:
            return jsonify(error='tracking_running'), 409
        if not _START_LOCK.acquire(blocking=False):
            return jsonify(error='busy'), 409
        try:
            if _RUNNING or _RECOVERY_GRANT:
                return jsonify(error='busy'), 409
            if not _LOCK.acquire(blocking=False):
                return jsonify(error='busy'), 409
            try:
                if _RECOVERY_GRANT:
                    return jsonify(error='busy'), 409
                # Ensure the settings schema is initialized before the
                # cross-database transaction reads its transition fields.
                with closing(_db()):
                    pass
                leaderboard_migration.migrate(_database(), init.database_user, _DEFAULT_BASE_URL)
                _LAST_SYNC_START = None
                _LAST_SYNC_FINISH = None
                _LANGUAGE_SYNC_REQUIRED = False
                _STATUS['state'] = 'disabled'
                return jsonify(ok=True)
            except leaderboard_migration.MigrationError as error:
                code = str(error)
                if code not in ('no_identity', 'already_current', 'pending_operations', 'pending_events', 'active_match', 'invalid_data'):
                    code = 'invalid_data'
                return jsonify(error=code), 409
            except sqlite3.Error:
                return jsonify(error='unavailable'), 503
            finally:
                _LOCK.release()
        finally:
            _START_LOCK.release()
    finally:
        tracking.monitor_lock.release()


@app.route('/online-leaderboard/event-consent', methods=['POST'])
def online_leaderboard_event_consent():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('consent') is not True:
        return jsonify(error='invalid_request'), 400
    if not _CHARACTER_SELECTION_LOCK.acquire(blocking=False):
        return jsonify(error='busy'), 409
    try:
        with _LOCK, closing(_db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            enabled, pending, event_permission = db.execute('SELECT enabled,delete_pending,event_permission FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
            if not enabled or pending:
                return jsonify(error='participation_disabled'), 409
            if not event_permission:
                history = sys.modules.get('application.steam_history')
                invalidate = getattr(history, 'invalidate_peer_ping_authorization', None)
                if callable(invalidate):
                    invalidate()
                from application import steam_game_names
                steam_game_names.rotate_share_token(db, active_namespace())
            db.execute('UPDATE ' + _table('online_leaderboard') + ' SET event_permission=1 WHERE id=1')
    finally:
        _CHARACTER_SELECTION_LOCK.release()
    from application import steam_game_names
    steam_game_names.wake_sync()
    return jsonify(ok=True)


@app.route('/online-leaderboard/language-consent', methods=['POST'])
def online_leaderboard_language_consent():
    global _LANGUAGE_SYNC_REQUIRED
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error='invalid_request'), 400
    consent = data.get('consent')
    if not isinstance(consent, bool):
        return jsonify(error='invalid_request'), 400
    with closing(_db()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        enabled, pending = db.execute('SELECT enabled,delete_pending FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
        if not enabled or pending:
            return jsonify(error='participation_disabled'), 409
        db.execute('UPDATE ' + _table('online_leaderboard') + ' SET language_permission=?, language_remove_pending=? WHERE id=1', (1 if consent else -1, 0 if consent else 1))
    # Also publish a null value when sharing is refused, removing any old flag.
    with _START_LOCK:
        _LANGUAGE_SYNC_REQUIRED = True
    start_sync()
    return jsonify(ok=True)


@app.route('/online-leaderboard/steam-consent', methods=['POST'])
def online_leaderboard_steam_consent():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error='invalid_request'), 400
    consent = data.get('consent')
    if not isinstance(consent, bool):
        return jsonify(error='invalid_request'), 400
    with closing(_db()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        enabled, pending, token = db.execute('SELECT enabled,delete_pending,token FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
        if consent and (not enabled or pending):
            return jsonify(error='participation_disabled'), 409
        db.execute('UPDATE ' + _table('online_leaderboard') + ' SET steam_permission=?,steam_remove_pending=? WHERE id=1',
                   (int(consent), int(not consent and (bool(token) or bool(enabled)) and not pending)))
    # The next normal synchronization verifies Steam before publishing.  Keep
    # this route local, even while a network request is already in progress.
    return jsonify(ok=True, steam_consent=consent, steam_remove_pending=_steam_settings()[1])


@app.route('/online-leaderboard/steam-login', methods=['POST'])
def online_leaderboard_steam_login():
    global _RECOVERY_GRANT, _AUTO_LOGIN_PROOF
    _RECOVERY_GRANT = None
    stage = 'credentials'
    try:
        with _LOCK:
            _AUTO_LOGIN_PROOF = None
            root = _base_url()
            if not root:
                return jsonify(error='not_configured'), 503
            try:
                token = _credentials(root)
            except pywintypes.error:
                # Preserve a Windows-protected token from another account or
                # PC. Re-register only on this explicit login action and never
                # while a previous withdrawal or recovery remains pending.
                with closing(_db()) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute('SELECT enabled,delete_pending,server_url,token,rotation_token,recovery_payload,steam_remove_pending,language_remove_pending,steam_login_cancel_pending FROM ' + _table('online_leaderboard') + ' WHERE id=1').fetchone()
                    if not row[0] or row[1] or row[2] != root or not row[3] or any(row[4:]):
                        raise
                    observation_error = _store_observation_identity_error(active_namespace())
                    if observation_error:
                        return jsonify(error=observation_error), 409
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET previous_token=COALESCE(previous_token,token),uuid=NULL,token=NULL,server_url=NULL,server_consent_url=? WHERE id=1', (root,))
                token = _credentials(root)
            settings = _settings()
            if not settings[0] or settings[3]:
                return jsonify(error='participation_disabled'), 409
            language = init.get_selected_language()
            selected = language if _language_permission() == 1 and language in _LANGUAGES else 'browser'
            proof = secrets.token_hex(32)
            payload = {'language': selected, 'proof_challenge': hashlib.sha256(proof.encode('ascii')).hexdigest()}
            stage = 'login'
            try:
                result = _call('POST', 'remote:steam_login', payload, token=token, root=root)
            except HTTPError as error:
                if error.code != 401 or not _settings()[0] or _settings()[3]:
                    raise
                # An abandoned unverified installation may have expired on the
                # server. Re-register only when the user explicitly reconnects.
                observation_error = _store_observation_identity_error(active_namespace())
                if observation_error:
                    return jsonify(error=observation_error), 409
                with closing(_db()) as db, db:
                    db.execute('UPDATE ' + _table('online_leaderboard') + ' SET uuid=NULL,token=NULL,rotation_token=NULL,recovery_payload=NULL,server_url=NULL,server_consent_url=? WHERE id=1 AND enabled=1 AND delete_pending=0', (root,))
                token = _credentials(root)
                result = _call('POST', 'remote:steam_login', payload, token=token, root=root)
            url = result.get('url') if isinstance(result, dict) else None
            parsed = urlparse(url or '')
            if parsed.scheme != 'https' or parsed.netloc != 'steamcommunity.com' or parsed.path != '/openid/login' or not parsed.query or parsed.fragment:
                raise ValueError('invalid_login_url')
            settings = _settings()
            if not settings[0] or settings[3]:
                return jsonify(error='participation_disabled'), 409
            automatic = result.get('confirmation_method') == 'proof'
            _AUTO_LOGIN_PROOF = proof if automatic else None
            return jsonify(url=url, automatic=automatic)
    except Exception as error:
        return _steam_failure(stage, error)
    finally:
        if _settings()[3] or _login_cancel_pending():
            start_sync()


@app.route('/online-leaderboard/steam-cancel', methods=['POST'])
def online_leaderboard_steam_cancel():
    global _RECOVERY_GRANT, _AUTO_LOGIN_PROOF
    _RECOVERY_GRANT = None
    try:
        with _LOCK:
            _AUTO_LOGIN_PROOF = None
            root = _base_url()
            if not root:
                return jsonify(error='not_configured'), 503
            _call('DELETE', 'remote:steam_login', token=_credentials(root), root=root)
        return jsonify(ok=True)
    except Exception:
        return jsonify(error='unavailable'), 503


@app.route('/online-leaderboard/steam-status', methods=['GET'])
def online_leaderboard_steam_status():
    global _LANGUAGE_SYNC_REQUIRED
    stage = 'credentials'
    try:
        with _LOCK:
            root = _base_url()
            if not root:
                return jsonify(error='not_configured'), 503
            token = _credentials(root)
            stage = 'status'
            status = _remote_steam_status(root, token)
            connected = status['connected']
        observe = request.args.get('observe') == '1'
        if connected and not observe:
            with _START_LOCK:
                _LANGUAGE_SYNC_REQUIRED = True
            start_sync()
        return jsonify(connected=connected, confirmation_pending=status.get('confirmation_pending') is True, observation_only=observe)
    except Exception as error:
        return _steam_failure(stage, error)


@app.route('/online-leaderboard/steam-auto-confirm', methods=['POST'])
def online_leaderboard_steam_auto_confirm():
    global _RECOVERY_GRANT, _AUTO_LOGIN_PROOF
    try:
        with _LOCK:
            if not _AUTO_LOGIN_PROOF:
                return jsonify(error='no_pending_login'), 409
            root = _base_url()
            token = _credentials(root)
            result = _call('POST', 'remote:steam_confirm', {'proof': _AUTO_LOGIN_PROOF}, token, root=root)
            if not isinstance(result, dict) or result.get('connected') is not True:
                raise ValueError('invalid_confirmation')
            grant = result.get('recovery_grant')
            _RECOVERY_GRANT = grant if isinstance(grant, str) and len(grant) == 64 and all(c in '0123456789abcdef' for c in grant) else None
            _AUTO_LOGIN_PROOF = None
            try:
                _rotate_token(root, token)
            except Exception:
                pass  # Pending rotation is retried before the next authenticated request.
        return jsonify(connected=True)
    except ValueError as error:
        if str(error) == 'steam_account_history_conflict':
            return jsonify(error='steam_account_history_conflict'), 409
        return _steam_failure('confirmation', error)
    except Exception as error:
        return _steam_failure('confirmation', error)


@app.route('/online-leaderboard/steam-browser-diagnostic', methods=['POST'])
def online_leaderboard_steam_browser_diagnostic():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('event') not in ('popup_blocked', 'popup_failed', 'client_error'):
        return jsonify(error='invalid_request'), 400
    if data['event'] == 'client_error':
        return _steam_failure('login', ValueError())
    return _steam_failure('browser', _BrowserLoginError())


@app.route('/online-leaderboard/steam-confirm', methods=['POST'])
def online_leaderboard_steam_confirm():
    global _RECOVERY_GRANT
    data = request.get_json(silent=True)
    code = data.get('code') if isinstance(data, dict) else None
    if not isinstance(code, str) or len(code) != 8 or not code.isascii() or not code.isdigit():
        return jsonify(error='invalid_code'), 400
    try:
        with _LOCK:
            root = _base_url()
            if not root:
                return jsonify(error='not_configured'), 503
            result = _call('POST', 'remote:steam_confirm', {'code': code}, _credentials(root), root=root)
            if not isinstance(result, dict) or result.get('connected') is not True:
                return jsonify(error='invalid_code'), 400
            grant = result.get('recovery_grant')
            _RECOVERY_GRANT = grant if isinstance(grant, str) and len(grant) == 64 and all(c in '0123456789abcdef' for c in grant) else None
            try:
                _rotate_token(root, _credentials(root))
            except Exception:
                # The saved pending token is retried before the next authenticated request.
                pass
        return jsonify(connected=True)
    except _ParticipationDisabled:
        return jsonify(error='participation_disabled'), 409
    except HTTPError as error:
        return jsonify(error='invalid_code' if error.code == 422 else 'unavailable'), (400 if error.code == 422 else 503)
    except ValueError as error:
        if str(error) == 'steam_account_history_conflict':
            return jsonify(error='steam_account_history_conflict'), 409
        return jsonify(error='unavailable'), 503
    except Exception:
        return jsonify(error='unavailable'), 503


@app.route('/online-leaderboard/steam-recovery', methods=['GET', 'POST'])
def online_leaderboard_steam_recovery():
    if not _RECOVERY_GRANT:
        return jsonify(error='fresh_confirmation_required'), 401
    try:
        with _LOCK:
            root = _base_url()
            if not root:
                return jsonify(error='not_configured'), 503
            token = _credentials(root)
            if request.method == 'GET':
                result = _call('GET', 'remote:steam_recovery', token=token, root=root, extra_headers={'X-Steam-Recovery':_RECOVERY_GRANT})
                if not isinstance(result, dict) or not isinstance(result.get('installations'), list):
                    raise ValueError('invalid_recovery_response')
                return jsonify(installations=result['installations'])
            data = request.get_json(silent=True)
            uuid_value = data.get('uuid') if isinstance(data, dict) else None
            try:
                if not isinstance(uuid_value, str) or str(uuid.UUID(uuid_value, version=4)) != uuid_value:
                    raise ValueError('invalid_uuid')
            except (ValueError, AttributeError):
                return jsonify(error='invalid_request'), 400
            observation_error = _store_observation_identity_error(active_namespace())
            if observation_error:
                return jsonify(error=observation_error), 409
            identity = _verified_steam(root, token)
            if not identity:
                return jsonify(error='steam_login_required'), 409
            payload = json.dumps({'uuid':uuid_value, 'new_token':secrets.token_hex(32), 'steam_id':identity, 'grant':_RECOVERY_GRANT}).encode('utf-8')
            protected = win32crypt.CryptProtectData(payload, 'Elden Ring PvP Tracker recovery', None, None, None, 0)
            with closing(_db()) as db, db:
                db.execute('UPDATE ' + _table('online_leaderboard') + ' SET recovery_payload=? WHERE id=1', (protected,))
            _complete_recovery(root, token, protected)
            return jsonify(ok=True)
    except HTTPError as error:
        return jsonify(error='fresh_confirmation_required' if error.code == 401 else 'unavailable'), (401 if error.code == 401 else 503)
    except Exception:
        return jsonify(error='unavailable'), 503


def _retry_scheduled(expected_ident, expected_token, generation):
    global _SCHEDULED_RETRY, _RETRY_GENERATION
    with _START_LOCK:
        if generation != _RETRY_GENERATION:
            return
        try:
            enabled, ident, encrypted, pending, _ = _settings()
            if not enabled or pending or ident != expected_ident or encrypted != expected_token:
                _SCHEDULED_RETRY = None
                _RETRY_GENERATION += 1
                return
            # Keep the identity check, cooldown and new worker start atomic.
            # A manual start either invalidates this timer first, or sees the
            # worker already running; it cannot finish in between these steps.
            _SCHEDULED_RETRY = None
            state = _start_sync_locked(rate_limit=True)
            if state == 'rate_limited':
                now = time.monotonic()
                delay = _sync_cooldown_remaining_locked(now)
                _schedule_retry_locked(expected_ident, expected_token, generation, delay)
            else:
                # The retry is consumed or another worker already covers it.
                _RETRY_GENERATION += 1
        except Exception:
            # A transient local database failure must not silently lose the retry.
            app.logger.exception('Unable to start scheduled leaderboard retry')
            _schedule_retry_locked(expected_ident, expected_token, generation, 60)


def _schedule_retry_locked(ident, token, generation, delay):
    """Re-arm a retry under _START_LOCK without shortening a server cooldown."""
    global _SCHEDULED_RETRY
    # Recheck exceptionally long server cooldowns at most once per day.
    delay = min(86400, max(0.001, delay)) if math.isfinite(delay) else 86400
    timer = threading.Timer(delay, _retry_scheduled, args=(ident, token, generation))
    timer.daemon = True
    timer.start()
    _SCHEDULED_RETRY = timer


def _retry_after_local_failure(generation):
    """Retry a failed local worker, including outstanding privacy operations."""
    global _SCHEDULED_RETRY, _RETRY_GENERATION
    with _START_LOCK:
        if generation != _RETRY_GENERATION:
            return
        _SCHEDULED_RETRY = None
        try:
            state = _start_sync_locked(rate_limit=True)
            if state == 'rate_limited':
                _schedule_local_retry_locked(generation, _sync_cooldown_remaining_locked(time.monotonic()))
            else:
                _RETRY_GENERATION += 1
        except Exception:
            app.logger.exception('Unable to retry leaderboard synchronization after local failure')
            _schedule_local_retry_locked(generation, 60)


def _schedule_local_retry_locked(generation, delay):
    global _SCHEDULED_RETRY
    delay = min(86400, max(0.001, delay)) if math.isfinite(delay) else 86400
    timer = threading.Timer(delay, _retry_after_local_failure, args=(generation,))
    timer.daemon = True
    timer.start()
    _SCHEDULED_RETRY = timer


def _worker():
    global _RUNNING, _LAST_SYNC_FINISH, _RETRY_GENERATION
    try:
        _worker_impl()
    except Exception:
        app.logger.exception('Unexpected local leaderboard synchronization failure')
        with _START_LOCK:
            _RUNNING = False
            _LAST_SYNC_FINISH = time.monotonic()
            if _STATUS['state'] not in ('delete_pending', 'steam_cancel_pending', 'steam_remove_pending', 'language_remove_pending'):
                _STATUS['state'] = 'offline'
            _PERIODIC_WAKE.set()
            if _SCHEDULED_RETRY is None:
                _RETRY_GENERATION += 1
                try:
                    _schedule_local_retry_locked(_RETRY_GENERATION, 60)
                except Exception:
                    # The periodic scheduler can still try again later.
                    app.logger.exception('Unable to schedule local leaderboard retry')


def _worker_impl():
    global _RUNNING, _LANGUAGE_SYNC_REQUIRED, _SCHEDULED_RETRY, _RETRY_ATTEMPT, _RETRY_GENERATION, _SERVER_RETRY_UNTIL, _LAST_SYNC_FINISH
    while True:
        with _START_LOCK:
            _LANGUAGE_SYNC_REQUIRED = False
        result = _sync()
        if result == 'character_recovery_error':
            with _START_LOCK:
                _RUNNING = False
                _PERIODIC_WAKE.set()
            return
        if _STATUS['state'] == 'baseline_wait' and _settings()[0]:
            # Wait locally while a fight prevents the first snapshot. Repeating
            # _sync here would contact Steam and resend consent every two seconds.
            # Pending privacy operations must still run without waiting for it.
            while True:
                time.sleep(2)
                tracking = sys.modules.get('application.functions')
                enabled, _, _, pending, _ = _settings()
                if (not enabled or not _event_permission() or pending or _login_cancel_pending() or _language_remove_pending()
                        or _steam_settings()[1] or not bool(getattr(tracking, 'fight', False))):
                    break
            continue
        with _START_LOCK:
            # A withdrawal during upload must be handled even if no browser
            # remains open. Do not spin when the server is unavailable.
            if _settings()[3] and result not in ('delete_failed', 'enriched_withdrawal_pending'):
                _STATUS['state'] = 'syncing'
                continue
            if _login_cancel_pending() and result not in ('steam_cancel_failed', 'enriched_withdrawal_pending'):
                _STATUS['state'] = 'syncing'
                continue
            if _LANGUAGE_SYNC_REQUIRED and (_settings()[0] or (_steam_settings()[1] and result != 'steam_delete_failed') or (_language_remove_pending() and result != 'language_delete_failed')):
                _STATUS['state'] = 'syncing'
                continue
            _LAST_SYNC_FINISH = time.monotonic()
            _RUNNING = False
            _PERIODIC_WAKE.set()
            if isinstance(result, tuple) and result[0] == 'retry_transient':
                _, retry_after, ident, encrypted = result
                if retry_after is not None:
                    _SERVER_RETRY_UNTIL = max(_SERVER_RETRY_UNTIL, time.monotonic() + retry_after)
                # Do not shorten very long server cooldowns by imposing a cap.
                if retry_after is None or retry_after <= 86400:
                    delay = max(retry_after or 0, min(900, 30 * (2 ** min(_RETRY_ATTEMPT, 5))) * random.uniform(0.8, 1.2))
                    _RETRY_ATTEMPT += 1
                    _RETRY_GENERATION += 1
                    _schedule_retry_locked(ident, encrypted, _RETRY_GENERATION, delay)
            else:
                _RETRY_ATTEMPT = 0
            return


def start_sync(rate_limit=False, *, periodic=False):
    with _START_LOCK:
        return _start_sync_locked(rate_limit=rate_limit, periodic=periodic)


def _start_sync_locked(rate_limit=False, *, periodic=False):
    """Apply synchronization gates while the caller holds _START_LOCK."""
    global _RUNNING, _LAST_SYNC_START, _SCHEDULED_RETRY, _RETRY_GENERATION
    if not active_namespace().network_allowed:
        _STATUS['state'] = 'not_configured'
        return 'not_configured'
    enabled, _, _, pending, _ = _settings()
    steam_pending = _steam_settings()[1]
    language_pending = _language_remove_pending()
    cancel_pending = _login_cancel_pending()
    from application import character_enriched_sync
    try:
        namespace = active_namespace()
        enriched_pending = (character_enriched_sync.has_pending(init.database_user) if namespace.origin is None else
                            character_enriched_sync.has_pending(init.database_user, namespace=namespace))
    except (OSError, sqlite3.Error, ValueError):
        # An unreadable queue cannot be treated as a completed withdrawal.
        enriched_pending = True
    from application import character_recovery
    if character_recovery.startup_error() and not (pending or steam_pending or language_pending or cancel_pending or enriched_pending):
        _STATUS['state'] = 'character_recovery_error'
        return 'character_recovery_error'
    if not enabled and not pending and not steam_pending and not language_pending and not cancel_pending and not enriched_pending:
        return 'disabled'
    if _RUNNING:
        return 'syncing'
    now = time.monotonic()
    if not pending and not steam_pending and not language_pending and not cancel_pending and not enriched_pending and now < _SERVER_RETRY_UNTIL:
        return 'rate_limited'
    last_activity = max((stamp for stamp in (_LAST_SYNC_START, _LAST_SYNC_FINISH) if stamp is not None), default=None)
    if rate_limit and not pending and not steam_pending and not language_pending and not cancel_pending and not enriched_pending and last_activity is not None and now - last_activity < _SYNC_INTERVAL_SECONDS:
        return 'rate_limited'
    # A periodic tick must not shorten a previously scheduled retry's backoff.
    if periodic and _SCHEDULED_RETRY is not None and not pending and not steam_pending and not language_pending and not cancel_pending and not enriched_pending:
        return 'retry_scheduled'
    previous_start = _LAST_SYNC_START
    previous_state = _STATUS['state']
    if not pending:
        _LAST_SYNC_START = now
    _RUNNING = True
    _STATUS['state'] = 'syncing'
    try:
        threading.Thread(target=_worker, daemon=True).start()
    except Exception:
        _RUNNING = False
        _LAST_SYNC_START = previous_start
        _STATUS['state'] = previous_state
        raise
    # The new worker waits on _START_LOCK before doing work, so an existing
    # retry can be cancelled only after the thread has actually started.
    if _SCHEDULED_RETRY is not None:
        _SCHEDULED_RETRY.cancel()
        _SCHEDULED_RETRY = None
        _RETRY_GENERATION += 1
    return _STATUS['state']


def _sync_cooldown_remaining_locked(now):
    last_activity = max((stamp for stamp in (_LAST_SYNC_START, _LAST_SYNC_FINISH) if stamp is not None), default=None)
    local_wait = 0 if last_activity is None else max(0, _SYNC_INTERVAL_SECONDS - (now - last_activity))
    return max(local_wait, _SERVER_RETRY_UNTIL - now)


def sync_cooldown_remaining_ms():
    with _START_LOCK:
        now = time.monotonic()
        remaining = _sync_cooldown_remaining_locked(now)
        return 86400000 if not math.isfinite(remaining) else max(0, math.ceil(remaining * 1000))


def _periodic_tick():
    """Use the same gate as a manual refresh, preserving scheduled retries."""
    return start_sync(rate_limit=True, periodic=True)


def _periodic_worker():
    next_due = time.monotonic() + _PERIODIC_INTERVAL_SECONDS
    while True:
        with _START_LOCK:
            if _LAST_SYNC_FINISH is not None:
                next_due = max(next_due, _LAST_SYNC_FINISH + _PERIODIC_INTERVAL_SECONDS)
            delay = max(0, next_due - time.monotonic())
        if _PERIODIC_WAKE.wait(delay):
            _PERIODIC_WAKE.clear()
            continue
        try:
            _periodic_tick()
        except Exception:
            app.logger.exception('Unable to start periodic leaderboard synchronization')
            # Transient local failures must not kill the scheduler or spin.
            next_due = time.monotonic() + 60
        else:
            next_due = time.monotonic() + _PERIODIC_INTERVAL_SECONDS


def start_periodic_sync():
    """Start once for this tracker process, even with no browser open."""
    global _PERIODIC_STARTED
    if not active_namespace().network_allowed:
        return
    with _PERIODIC_START_LOCK:
        if _PERIODIC_STARTED:
            return
        thread = threading.Thread(target=_periodic_worker, name='leaderboard-periodic-sync', daemon=True)
        thread.start()
        _PERIODIC_STARTED = True


@app.route('/online-leaderboard/sync', methods=['POST'])
def online_leaderboard_sync():
    state = start_sync(rate_limit=True)
    return jsonify(state=state, retry_after_ms=sync_cooldown_remaining_ms())


@app.route('/online-leaderboard/status', methods=['GET'])
def online_leaderboard_status():
    return jsonify(state=_STATUS['state'], namespace_origin=_scope().origin)


@app.route('/online-leaderboard/entries', methods=['GET'])
def online_leaderboard_entries():
    mode = request.args.get('mode', 'Arena')
    if mode not in mode_stats.MODES:
        return jsonify(error='invalid_mode'), 400
    try:
        # Older cached front ends do not send a page size and expect five rows.
        per_page = int(request.args.get('per_page', '5'))
    except (TypeError, ValueError):
        return jsonify(error='invalid_request'), 400
    if per_page not in (5, 10, 20):
        return jsonify(error='invalid_request'), 400
    try:
        page = max(1, min(int(request.args.get('page', '1')), 1000000))
        search = request.args.get('search', '')
        sort = request.args.get('sort', 'rank')
        direction = request.args.get('direction', 'asc')
        if len(search) > 80 or sort not in ('rank', 'language', 'name', 'level', 'score', 'victory', 'defeat', 'egality', 'ratio', 'combats') or direction not in ('asc', 'desc'):
            return jsonify(error='invalid_request'), 400
        query = urlencode({'mode': mode, 'per_page': per_page, 'page': page, 'search': search, 'sort': sort, 'direction': direction})
        return jsonify(_call('GET', 'remote:ranking?' + query))
    except Exception:
        return jsonify(error='unavailable'), 503
