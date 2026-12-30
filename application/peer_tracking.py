"""Supervise the Steam session reader and report peer observations."""
import ctypes
import base64
import binascii
import json
import logging
import math
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import winreg
import uuid
import msvcrt
from collections import OrderedDict
import win32api
import win32con
import win32event
import win32file
import win32pipe
import win32process
import pywintypes
import pythoncom
from win32com.shell import shell, shellcon
from contextlib import closing
from pathlib import Path
from application import error_log
from application.init import database_setting
from application.geoip_country import country_code
from application.runtime_paths import STORE_BUILD, database_path
from application.steam_peer_enrichment import PeerCache
from application.steam_log_diagnostics import LogProbe
from application import native_ping_journal, native_ping_protocol, native_ping_transport, ping_flight_diagnostics

HELPER = Path(__file__).with_name('steam_peers') / 'TrackerSteamPeersV9.exe'
NATIVE_PING_HELPER = Path(__file__).with_name('steam_peers') / 'TrackerPingNative.exe'
_PING_FLIGHT_ENABLED = ping_flight_diagnostics.enabled()
_lock = threading.Lock()
# Serialize the published snapshots and their observer callbacks. A watchdog
# expiry must never be delivered after a newer, healthy helper snapshot.
_publish_lock = threading.RLock()
_started = False
_process = None
_waiting_reader = None
_command_writer = None
_command_lock = threading.Lock()
_snapshot = {'status': 'starting', 'ping_mode': 'admin_required', 'peers': []}
_last_snapshot_at = None
_SNAPSHOT_TIMEOUT_SECONDS = 30.0
_WATCHDOG_INTERVAL_SECONDS = 1.0
_FIRST_PEER_PRESENTATION_DELAY = 1.5
_first_peer_wait_until = None
_first_peer_observed_at = None
_ask_elevation = False
# Each Start has its own identity so a late UAC answer only affects that
# tracking session. Stop cancels a pending request and keeps a live helper.
_auto_ping_session = None
_auto_ping_pending = False
_upgrade_job = None
# Entries remain here until both the reader thread and asynchronous cleanup
# have finished.  A late UAC response must not overlap a new attempt.
_active_ping_attempts = set()
# A process whose exit has not been confirmed must also block new helpers.
# Its handle is owned by a daemon reaper until Windows signals termination.
_pending_ping_processes = set()
# Retain cross-process collector locks if a child could not be confirmed dead.
_retained_ping_journals = set()
_last_elevation_failure = None
_seed_ids = []
_observer = None
_peer_cache = PeerCache()
_log_diagnostic = 'unknown'
_log_receiving_until = None
_ping_diagnostic = None
_ping_progress = None
_ping_event_thread = None

# Historical avatar requests reuse the existing Steam helper.  Keep only a
# small number in flight, and avoid repeatedly asking Steam for unavailable
# avatars.  These IDs never appear in the public status snapshot or logs.
_HISTORICAL_AVATAR_MAX_PENDING = 4
_HISTORICAL_AVATAR_TIMEOUT = 35.0
_HISTORICAL_AVATAR_COOLDOWN = 300.0
_HISTORICAL_AVATAR_MAX_COOLDOWNS = 512
_HISTORICAL_AVATAR_MAX_BASE64 = 4 * ((128 * 1024 + 2) // 3)
_HISTORICAL_AVATAR_MAX_EVENT_IDS = 128
_historical_avatar_lock = threading.Lock()
_historical_avatar_pending = {}
_historical_avatar_cooldown = OrderedDict()
_historical_avatar_outcomes = OrderedDict()
_historical_avatar_save_queue = queue.Queue(maxsize=_HISTORICAL_AVATAR_MAX_PENDING)
_historical_avatar_save_start_lock = threading.Lock()
_historical_avatar_save_thread = None


def _historical_avatar_id(value):
    return (isinstance(value, str) and len(value) == 17 and value.isascii() and value.isdigit()
            and '76561197960265729' <= value <= '76561202255233023')


def _historical_avatar_set_cooldown(steam_id, now):
    _historical_avatar_cooldown.pop(steam_id, None)
    _historical_avatar_cooldown[steam_id] = now + _HISTORICAL_AVATAR_COOLDOWN
    while len(_historical_avatar_cooldown) > _HISTORICAL_AVATAR_MAX_COOLDOWNS:
        _historical_avatar_cooldown.popitem(last=False)


def _historical_avatar_set_outcome(steam_id, outcome):
    # Called under _historical_avatar_lock. This bounded in-memory result is
    # shared by the page and the one-time background recovery worker.
    _historical_avatar_outcomes.pop(steam_id, None)
    _historical_avatar_outcomes[steam_id] = outcome
    while len(_historical_avatar_outcomes) > _HISTORICAL_AVATAR_MAX_COOLDOWNS:
        _historical_avatar_outcomes.popitem(last=False)


def historical_avatar_result(steam_id):
    with _historical_avatar_lock:
        _prune_historical_avatar_requests(time.monotonic())
        if steam_id in _historical_avatar_pending:
            return 'pending'
        return _historical_avatar_outcomes.get(steam_id)


def _prune_historical_avatar_requests(now):
    for steam_id, request in list(_historical_avatar_pending.items()):
        if not request['saving'] and now - request['started'] >= _HISTORICAL_AVATAR_TIMEOUT:
            del _historical_avatar_pending[steam_id]
            _historical_avatar_set_cooldown(steam_id, now)
            _historical_avatar_set_outcome(steam_id, 'interrupted')
    for steam_id, until in list(_historical_avatar_cooldown.items()):
        if now >= until:
            del _historical_avatar_cooldown[steam_id]


def historical_avatar_transport_available():
    """Check the existing reader without launching Steam or the game."""
    try:
        if not enabled() or not ctypes.windll.user32.FindWindowW(None, 'ELDEN RING™'):
            return False
        steam = sys.modules.get('application.steam_log_auto')
        steam_session = getattr(steam, 'steam_session', None)
        if not callable(steam_session) or steam_session() is None:
            return False
    except (OSError, sqlite3.Error):
        return False
    with _lock:
        if _snapshot.get('status') not in ('active', 'waiting_log'):
            return False
    with _command_lock:
        return _command_writer is not None


def request_historical_avatar(steam_id, event_ids):
    """Ask an already-running compatible helper for an authorized historical avatar.

    The caller checks that the ID occurs in active history.  The store repeats
    that check atomically when a response arrives.  Never starts Steam or the
    helper, including when Elden Ring is closed.
    """
    if (not _historical_avatar_id(steam_id) or HELPER.name not in ('TrackerSteamPeersV7.exe', 'TrackerSteamPeersV8.exe', 'TrackerSteamPeersV9.exe')
            or not isinstance(event_ids, (list, tuple)) or not event_ids
            or len(event_ids) > _HISTORICAL_AVATAR_MAX_EVENT_IDS
            or any(type(value) is not int or not 0 < value <= 9223372036854775807 for value in event_ids)):
        return 'unavailable'
    event_ids = tuple(dict.fromkeys(event_ids))
    try:
        if not enabled() or not ctypes.windll.user32.FindWindowW(None, 'ELDEN RING™'):
            return 'unavailable'
        steam = sys.modules.get('application.steam_log_auto')
        steam_session = getattr(steam, 'steam_session', None)
        if not callable(steam_session) or steam_session() is None:
            return 'unavailable'
    except (OSError, sqlite3.Error):
        return 'unavailable'
    with _lock:
        if _snapshot.get('status') not in ('active', 'waiting_log'):
            return 'unavailable'
    with _command_lock:
        if _command_writer is None:
            return 'unavailable'
        now = time.monotonic()
        with _historical_avatar_lock:
            _prune_historical_avatar_requests(now)
            if steam_id in _historical_avatar_pending:
                request = _historical_avatar_pending[steam_id]
                request['event_ids'] = tuple(dict.fromkeys(event_ids + request['event_ids']))[:_HISTORICAL_AVATAR_MAX_EVENT_IDS]
                return 'queued'
            if steam_id in _historical_avatar_cooldown or len(_historical_avatar_pending) >= _HISTORICAL_AVATAR_MAX_PENDING:
                return 'rate_limited'
            _historical_avatar_pending[steam_id] = {'started': now, 'saving': False, 'event_ids': event_ids}
            _historical_avatar_set_outcome(steam_id, 'pending')
            try:
                _command_writer('avatar:' + steam_id)
            except (OSError, pywintypes.error, ValueError):
                _historical_avatar_pending.pop(steam_id, None)
                _historical_avatar_set_cooldown(steam_id, now)
                _historical_avatar_set_outcome(steam_id, 'interrupted')
                return 'unavailable'
    return 'queued'


def _save_historical_avatars():
    """Persist off the peer-reader thread so a busy database cannot stall ping."""
    global _historical_avatar_save_thread
    while True:
        outcome = 'saved'
        try:
            steam_id, png, request = _historical_avatar_save_queue.get(timeout=5)
        except queue.Empty:
            with _historical_avatar_save_start_lock:
                if _historical_avatar_save_queue.empty():
                    _historical_avatar_save_thread = None
                    return
            continue
        try:
            from application import steam_avatar_store
            with _historical_avatar_lock:
                event_ids = request['event_ids']
            steam_avatar_store.save_historical(steam_id, png, event_ids)
        except Exception:
            # A storage failure must never stop Steam peer detection. Avoid
            # logging identifiers or file paths from exception details.
            logging.getLogger(__name__).warning('Unable to save a historical Steam avatar')
            outcome = 'interrupted'
        finally:
            with _historical_avatar_lock:
                if _historical_avatar_pending.get(steam_id) is request:
                    _historical_avatar_pending.pop(steam_id, None)
                    _historical_avatar_set_cooldown(steam_id, time.monotonic())
                    _historical_avatar_set_outcome(steam_id, outcome)
            _historical_avatar_save_queue.task_done()


def _enqueue_historical_avatar_save(steam_id, png, request):
    global _historical_avatar_save_thread
    with _historical_avatar_save_start_lock:
        try:
            _historical_avatar_save_queue.put_nowait((steam_id, png, request))
        except queue.Full:
            return False
        if _historical_avatar_save_thread is None:
            _historical_avatar_save_thread = threading.Thread(
                target=_save_historical_avatars, name='historical-steam-avatars', daemon=True)
            try:
                _historical_avatar_save_thread.start()
            except RuntimeError:
                _historical_avatar_save_thread = None
                # Starting failed, so no other thread can have taken this item.
                _historical_avatar_save_queue.get_nowait()
                _historical_avatar_save_queue.task_done()
                return False
    return True


def _handle_historical_avatar(data):
    """Consume only a response to a pending request; leave peer state intact."""
    steam_id = data.get('id')
    if not _historical_avatar_id(steam_id):
        return
    now = time.monotonic()
    with _historical_avatar_lock:
        _prune_historical_avatar_requests(now)
        request = _historical_avatar_pending.get(steam_id)
        if request is None or request['saving']:
            return
        encoded = data.get('avatar_png')
        if data.get('state') != 'ready' or not isinstance(encoded, str) or len(encoded) > _HISTORICAL_AVATAR_MAX_BASE64:
            del _historical_avatar_pending[steam_id]
            _historical_avatar_set_cooldown(steam_id, now)
            _historical_avatar_set_outcome(steam_id, 'unavailable' if data.get('state') == 'unavailable' else 'interrupted')
            return
        try:
            png = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            del _historical_avatar_pending[steam_id]
            _historical_avatar_set_cooldown(steam_id, now)
            _historical_avatar_set_outcome(steam_id, 'interrupted')
            return
        request['saving'] = True
    if not _enqueue_historical_avatar_save(steam_id, png, request):
        with _historical_avatar_lock:
            if _historical_avatar_pending.get(steam_id) is request:
                _historical_avatar_pending.pop(steam_id, None)
                _historical_avatar_set_cooldown(steam_id, time.monotonic())
                _historical_avatar_set_outcome(steam_id, 'interrupted')


def _clear_historical_avatar_requests():
    now = time.monotonic()
    with _historical_avatar_lock:
        _prune_historical_avatar_requests(now)
        for steam_id in _historical_avatar_pending:
            _historical_avatar_set_cooldown(steam_id, now)
            _historical_avatar_set_outcome(steam_id, 'interrupted')
        _historical_avatar_pending.clear()


def _set_log_diagnostic(value, receiving_until=None):
    global _log_diagnostic, _log_receiving_until
    with _lock:
        _log_diagnostic = value
        _log_receiving_until = receiving_until if value == 'receiving' else None


def _observe_log(probe, path):
    value = probe.observe(path)
    _set_log_diagnostic(value, probe.receiving_until)


def _diagnostic():
    # Neither the path nor the log content is exposed to the browser.
    with _lock:
        log = _log_diagnostic
        if log == 'receiving' and (_log_receiving_until is None or time.monotonic() >= _log_receiving_until):
            log = 'waiting'
        ping_detail = dict(_ping_diagnostic) if _ping_diagnostic is not None else None
        ping_progress = _ping_progress
        ping_event_thread = _ping_event_thread
        ping_job = _upgrade_job
    auto = sys.modules.get('application.steam_log_auto')
    result = {'log': log, 'auto': auto.status() if auto is not None else 'unknown'}
    detail = getattr(auto, 'diagnostic_detail', None)
    if callable(detail):
        result['auto_detail'] = detail()
    if ping_detail is not None:
        result['ping_detail'] = ping_detail
    if ping_progress is not None:
        result['ping_progress'] = ping_progress
    if ping_event_thread is not None:
        result['ping_event_thread'] = ping_event_thread
    if _PING_FLIGHT_ENABLED and isinstance(ping_job, _NativeElevationAttempt):
        result['native_ping'] = ping_job.diagnostic_counts()
        result['native_ping']['journal'] = ping_flight_diagnostics.status()
    return result


def _record_ping_diagnostic(stage, reason, error=None, code=None, *, update_status=True):
    """Record fixed labels and an optional Windows code, never exception text."""
    global _ping_diagnostic
    if code is None and error is not None:
        code = getattr(error, 'winerror', None)
        if code is None and getattr(error, 'args', ()):
            code = error.args[0]
    if type(code) is int and -0x80000000 <= code < 0:
        code &= 0xffffffff
    if type(code) is not int or not 0 <= code <= 0xffffffff:
        code = None
    with _lock:
        if update_status:
            _ping_diagnostic = {'stage': stage, 'reason': reason, 'code': code}
        progress = _ping_progress
        event_thread = _ping_event_thread
    if reason not in ('connected', 'active'):
        logging.getLogger(__name__).warning('Steam ping: stage=%s reason=%s code=%s', stage, reason, code)
        # A windowed Store app may have no console logger. Persist only the
        # fixed diagnostic fields so the user can inspect the local failure.
        from application.error_log import record_ping_failure
        record_ping_failure(stage, reason, code, progress, event_thread)

def _valid_active_peer_list(peers):
    """Reject malformed raw snapshots before sanitizing can turn them empty."""
    if not isinstance(peers, list):
        return False
    for peer in peers:
        if not isinstance(peer, dict):
            return False
        steam_id = str(peer.get('id', ''))
        if len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit():
            return False
    return True


def enabled():
    with closing(sqlite3.connect(database_setting, timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS steam_peers_setting (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL)')
        row = db.execute('SELECT enabled FROM steam_peers_setting WHERE id=1').fetchone()
        db.commit()
    return bool(row[0]) if row else True

def set_enabled(value):
    global _ask_elevation, _auto_ping_session, _auto_ping_pending, _upgrade_job
    with closing(sqlite3.connect(database_setting, timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS steam_peers_setting (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL)')
        db.execute('INSERT OR REPLACE INTO steam_peers_setting(id,enabled) VALUES(1,?)', (int(value),))
        db.commit()
    if not value:
        with _lock:
            _ask_elevation = False
            _auto_ping_session = None
            _auto_ping_pending = False
            job, _upgrade_job = _upgrade_job, None
        if job is not None:
            job.cancel()
            if isinstance(job, _NativeElevationAttempt):
                _set_private_endpoint_stream(False)

def _steam_path():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            return Path(winreg.QueryValueEx(key, 'SteamPath')[0])
    except OSError:
        return None

def set_observer(callback):
    global _observer
    _observer = callback


def _owner_seen_time(value):
    """Accept only a plausible UTC timestamp from the native helper."""
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not 0 < value <= time.time() + 5 or not math.isfinite(value)):
        return None
    return value


def _publish(status, peers=None, ping_mode='admin_required', lobby_owner_observed=None,
             lobby_owner_seen_at=None, lobby_owner_is_local=None, lobby_owner_revision=None,
             lobby_owner_departed_revision=None, lobby_owner_departed_at=None,
             lobby_owner_expired_revision=None, lobby_owner_expired_at=None):
    """Publish a helper snapshot and its observer notification in order."""
    timed_out = False
    with _publish_lock:
        # A buffered snapshot can arrive before the watchdog gets the lock.
        # Report the blind interval first so history never treats it as an
        # uninterrupted stream merely because the helper resumed.
        with _lock:
            stale = _snapshot_stale_locked(time.monotonic())
            previous_ping = _snapshot.get('ping_mode', 'admin_required')
        if stale and status != 'helper_error':
            _publish_locked('helper_error', None, previous_ping, None, None, None,
                            None, None, None, None, None)
            timed_out = True
        result = _publish_locked(status, peers, ping_mode, lobby_owner_observed,
                                 lobby_owner_seen_at, lobby_owner_is_local, lobby_owner_revision,
                                 lobby_owner_departed_revision, lobby_owner_departed_at,
                                 lobby_owner_expired_revision, lobby_owner_expired_at)
    if timed_out:
        error_log.record_diagnostic('steam_helper', 'timeout', category='timeout', helper_phase='snapshot')
    return result


def _publish_locked(status, peers, ping_mode, lobby_owner_observed,
                    lobby_owner_seen_at, lobby_owner_is_local, lobby_owner_revision,
                    lobby_owner_departed_revision, lobby_owner_departed_at,
                    lobby_owner_expired_revision, lobby_owner_expired_at):
    global _snapshot, _last_snapshot_at, _first_peer_wait_until, _first_peer_observed_at
    owner_observed = status == 'active' and lobby_owner_observed is True
    owner_seen_at = _owner_seen_time(lobby_owner_seen_at) if owner_observed else None
    owner_is_local = (lobby_owner_is_local if owner_seen_at is not None and
                      type(lobby_owner_is_local) is bool else None)
    owner_revision = (lobby_owner_revision if owner_seen_at is not None and
                      type(lobby_owner_revision) is int and 0 < lobby_owner_revision <= 9007199254740991
                      else None)
    departed_at = _owner_seen_time(lobby_owner_departed_at) if status == 'active' and not owner_observed else None
    departed_revision = (lobby_owner_departed_revision if departed_at is not None and
                         type(lobby_owner_departed_revision) is int and
                         0 < lobby_owner_departed_revision <= 9007199254740991 else None)
    expired_at = _owner_seen_time(lobby_owner_expired_at) if status == 'active' and not owner_observed else None
    expired_revision = (lobby_owner_expired_revision if expired_at is not None and
                        type(lobby_owner_expired_revision) is int and
                        0 < lobby_owner_expired_revision <= 9007199254740991 and departed_revision is None else None)
    if departed_revision is not None and expired_at is not None:
        # Two incompatible reasons in one snapshot cannot establish a state.
        departed_revision = None
    with _lock:
        safe = _peer_cache.update(peers or [])
        _last_snapshot_at = time.monotonic()
        previously_present = _snapshot.get('status') == 'active' and bool(_snapshot.get('peers'))
        currently_present = status == 'active' and bool(safe)
        if currently_present and not previously_present:
            _first_peer_wait_until = _last_snapshot_at + _FIRST_PEER_PRESENTATION_DELAY
            _first_peer_observed_at = time.time() if _snapshot.get('status') == 'active' else None
        elif not currently_present:
            _first_peer_wait_until = None
            _first_peer_observed_at = None
        _snapshot = {'status': status, 'ping_mode': ping_mode, 'peers': safe,
                     '_first_peer_wait_until': _first_peer_wait_until,
                     '_first_peer_observed_at': _first_peer_observed_at,
                     'lobby_owner_observed': owner_observed,
                     'lobby_owner_seen_at': owner_seen_at,
                     'lobby_owner_is_local': owner_is_local,
                     'lobby_owner_revision': owner_revision,
                     'lobby_owner_departed_revision': departed_revision,
                     'lobby_owner_departed_at': departed_at if departed_revision is not None else None,
                     'lobby_owner_expired_revision': expired_revision,
                     'lobby_owner_expired_at': expired_at if expired_revision is not None else None}
    if _observer:
        try:
            _observer(status, safe, {'observed': owner_observed, 'seen_at': owner_seen_at,
                                     'is_local': owner_is_local, 'revision': owner_revision,
                                     'departed_revision': departed_revision,
                                     'departed_at': departed_at if departed_revision is not None else None,
                                     'expired_revision': expired_revision,
                                     'expired_at': expired_at if expired_revision is not None else None})
        except Exception:
            logging.getLogger(__name__).exception('Unable to record Steam observations')


def _snapshot_stale_locked(now):
    """Check helper liveness, independently of the Steam owner's observation time."""
    return (_snapshot.get('status') == 'active' and _last_snapshot_at is not None
            and (now < _last_snapshot_at or now - _last_snapshot_at > _SNAPSHOT_TIMEOUT_SECONDS))


def _expire_stale_snapshot(now=None):
    """Notify history once when an active helper stops sending snapshots."""
    with _publish_lock:
        with _lock:
            now = time.monotonic() if now is None else now
            if not _snapshot_stale_locked(now):
                return False
            ping_mode = _snapshot.get('ping_mode', 'admin_required')
        _publish_locked('helper_error', None, ping_mode, None, None, None, None,
                        None, None, None, None)
    # A previously active reader went silent; publish first and record outside
    # the peer lock so diagnostic I/O cannot delay other observations.
    error_log.record_diagnostic('steam_helper', 'timeout', category='timeout', helper_phase='snapshot')
    return True


class _SteamReader:
    """Watch only a blocked read on our own ordinary Steam child."""

    def __init__(self, process):
        self.process = process
        self.expired = False
        self.deadline = 0.0

    def __iter__(self):
        global _waiting_reader
        lines = iter(self.process.stdout)
        while True:
            with _lock:
                self.deadline = time.monotonic() + _SNAPSHOT_TIMEOUT_SECONDS
                _waiting_reader = self
            try:
                line = next(lines, None)
            finally:
                with _lock:
                    if _waiting_reader is self:
                        _waiting_reader = None
            if self.expired or line is None:
                return
            yield line


def _restart_silent_reader():
    # Once the read is unblocked, _worker waits for exit, clears the private
    # endpoints and restarts the reader with the existing authorized collector.
    with _lock:
        reader = _waiting_reader
        if (reader is None or reader.expired or reader.process is not _process or
                time.monotonic() <= reader.deadline):
            return False
        try:
            if reader.process.poll() is not None:
                return False
            reader.process.kill()
        except OSError:
            return False
        reader.expired = True
        return True


def _snapshot_watchdog():
    while True:
        time.sleep(_WATCHDOG_INTERVAL_SECONDS)
        expired = _expire_stale_snapshot()
        if _restart_silent_reader() and not expired:
            error_log.record_diagnostic('steam_helper', 'timeout', category='timeout', helper_phase='snapshot')


def _safe_snapshot_locked():
    """Never return a frozen active snapshot while a callback is finishing."""
    result = dict(_snapshot)
    if _snapshot_stale_locked(time.monotonic()):
        result.update(status='helper_error', peers=[], lobby_owner_observed=False,
                      lobby_owner_seen_at=None, lobby_owner_is_local=None,
                      lobby_owner_revision=None, lobby_owner_departed_revision=None,
                      lobby_owner_departed_at=None, lobby_owner_expired_revision=None,
                      lobby_owner_expired_at=None)
    return result


def hold_first_peer_cards(snapshot, cards, *, enabled, now=None):
    """Briefly wait for owner evidence without delaying the Steam observer."""
    if not enabled or not cards or snapshot.get('status') != 'active':
        return False
    deadline = snapshot.get('_first_peer_wait_until')
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        return False
    now = time.monotonic() if now is None else now
    if not math.isfinite(deadline) or not math.isfinite(now) or now >= deadline:
        return False
    if snapshot.get('lobby_owner_observed') is True and snapshot.get('lobby_owner_is_local') is True:
        return False
    return not any(isinstance(card, dict) and card.get('lobby_host') is True for card in cards)

def activate_ping():
    global _ask_elevation, _auto_ping_pending, _seed_ids, _last_elevation_failure, _ping_diagnostic
    if not enabled() or not ctypes.windll.user32.FindWindowW(None, 'ELDEN RING™'):
        return False
    with _lock:
        if (_ask_elevation or _upgrade_job is not None or
                (_snapshot.get('ping_mode') in ('active', 'requesting') and not _active_ping_attempts and not _pending_ping_processes)):
            return True
        _ask_elevation = True
        _auto_ping_pending = False
        _last_elevation_failure = None
        _ping_diagnostic = None
        _seed_ids = [p['id'] for p in _snapshot.get('peers', []) if p.get('id', '').isdigit()][:16]
    return True


def request_auto_ping():
    """Keep advanced ping available across game launches during tracking."""
    global _auto_ping_session
    global _ask_elevation, _auto_ping_pending, _seed_ids, _last_elevation_failure, _ping_diagnostic
    if not enabled():
        return False
    snapshot()  # Start the supervisor even if the page has not requested its status.
    with _lock:
        _auto_ping_session = object()
        if (_ask_elevation or _upgrade_job is not None or
                (_snapshot.get('ping_mode') in ('active', 'requesting') and not _active_ping_attempts and not _pending_ping_processes)):
            return True
        _ask_elevation = True
        _auto_ping_pending = True
        _last_elevation_failure = None
        _ping_diagnostic = None
        _seed_ids = [p['id'] for p in _snapshot.get('peers', []) if p.get('id', '').isdigit()][:16]
    return True


def cancel_auto_ping():
    global _ask_elevation, _auto_ping_session, _auto_ping_pending, _upgrade_job
    job = None
    with _lock:
        _auto_ping_session = None
        if _auto_ping_pending:
            _ask_elevation = False
            _auto_ping_pending = False
            job, _upgrade_job = _upgrade_job, None
    if job is not None:
        job.cancel()
        if isinstance(job, _NativeElevationAttempt):
            _set_private_endpoint_stream(False)


def open_profile(steam_id, allow_historical=False):
    if not isinstance(steam_id, str) or not steam_id.isascii() or not steam_id.isdigit():
        return False
    with _lock:
        if not allow_historical and not any(p.get('id') == steam_id for p in _snapshot.get('peers', [])):
            return False
    with _command_lock:
        if _command_writer is None:
            return False
        try:
            _command_writer(steam_id)
            return True
        except (OSError, pywintypes.error, ValueError):
            return False


def _close_owned_handle(handle):
    if handle is None:
        return
    try:
        handle.Close() if hasattr(handle, 'Close') else handle.close()
    except (OSError, pywintypes.error, TypeError, ValueError):
        pass


def _reap_ping_process(process, token):
    confirmed = False
    try:
        confirmed = win32event.WaitForSingleObject(process, win32event.INFINITE) == win32event.WAIT_OBJECT_0
    except (OSError, pywintypes.error, TypeError, ValueError):
        # If Windows cannot confirm exit, retain the guard until restart.
        pass
    finally:
        _close_owned_handle(process)
    if confirmed:
        with _lock:
            _pending_ping_processes.discard(token)


def _defer_ping_process_cleanup(process):
    token = object()
    with _lock:
        _pending_ping_processes.add(token)
    try:
        threading.Thread(target=_reap_ping_process, args=(process, token),
                         name='steam-ping-process-reaper', daemon=True).start()
    except RuntimeError:
        # Keep the guard even if a reaper cannot be created.
        _close_owned_handle(process)


def _stop_elevated_helper(process, commands):
    """Ask our helper to stop, then use its process handle as a fallback."""
    if commands is not None:
        try:
            win32file.WriteFile(commands, b'__shutdown__\n')
        except (OSError, pywintypes.error, TypeError, ValueError):
            # Closing the pipe also signals EOF to the new helper; it can
            # fail to connect at all if launch was interrupted.
            pass
        finally:
            _close_owned_handle(commands)
    if process is not None:
        confirmed = False
        cleanup_error = None
        try:
            # Cleanup runs off the tracking thread. Give the helper time to
            # dispose its ETW session before considering a forced exit.
            confirmed = win32event.WaitForSingleObject(process, 10000) == win32event.WAIT_OBJECT_0
            if not confirmed:
                # Only this helper's returned process handle is used. A
                # medium-integrity tracker may be unable to terminate an
                # elevated process, so pipe closure remains essential.
                win32process.TerminateProcess(process, 0)
                # TerminateProcess is asynchronous; do not assume success
                # means the process has already released its ETW session.
                confirmed = win32event.WaitForSingleObject(process, 1000) == win32event.WAIT_OBJECT_0
        except (OSError, pywintypes.error, TypeError, ValueError) as error:
            cleanup_error = error
        finally:
            if confirmed:
                _close_owned_handle(process)
            else:
                # Preserve the diagnostic for the original ping failure while
                # also recording why its helper could not be reaped. Never
                # let diagnostic I/O prevent the existing deferred cleanup.
                try:
                    _record_ping_diagnostic('helper_cleanup', 'failed' if cleanup_error else 'timeout',
                                            cleanup_error, update_status=False)
                except Exception:
                    pass
                _defer_ping_process_cleanup(process)


def _elevated_stream(log_path, seeds=()):
    # A random local-only pipe carries results from the elevated helper.
    name = 'EldenTracker-' + uuid.uuid4().hex
    def make_pipe(pipe_name):
        return win32pipe.CreateNamedPipe(
            r'\\.\pipe' + chr(92) + pipe_name, win32pipe.PIPE_ACCESS_DUPLEX,
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT | 8,
            1, 65536, 65536, 0, None)
    handle = command_handle = process_handle = None
    stage = 'create_data_pipe'
    try:
        handle = make_pipe(name)
        stage = 'create_command_pipe'
        command_handle = make_pipe(name + '-cmd')
        parameters = subprocess.list2cmdline([str(log_path), str(os.getpid()), name, ','.join(seeds)])
        # This request runs on a Python-created worker thread. ShellExecuteEx
        # may invoke COM shell extensions, so initialize the thread's own STA.
        stage = 'initialize_com'
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED | pythoncom.COINIT_DISABLE_OLE1DDE)
        try:
            stage = 'launch'
            launched = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                lpVerb='runas', lpFile=str(HELPER), lpParameters=parameters,
                lpDirectory=str(HELPER.parent), nShow=win32con.SW_HIDE)
        finally:
            pythoncom.CoUninitialize()
        process_handle = launched['hProcess']
        deadline = time.monotonic() + 20
        for stage, pipe_handle in (('connect_data_pipe', handle), ('connect_command_pipe', command_handle)):
            while time.monotonic() < deadline:
                try:
                    win32pipe.ConnectNamedPipe(pipe_handle, None)
                    break
                except pywintypes.error as exc:
                    if exc.winerror == 535:
                        break
                    if exc.winerror not in (536, 231):
                        raise
                    if win32event.WaitForSingleObject(process_handle, 0) == win32event.WAIT_OBJECT_0:
                        raise OSError('Elevated helper exited before connecting')
                    time.sleep(.1)
            else:
                raise OSError('Elevated helper did not connect')
            win32pipe.SetNamedPipeHandleState(pipe_handle, win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT, None, None)
        stage = 'open_data_stream'
        fd = msvcrt.open_osfhandle(handle.Detach(), os.O_RDONLY | os.O_BINARY)
        return os.fdopen(fd, 'r', encoding='utf-8-sig', errors='replace'), process_handle, command_handle
    except Exception as error:
        reason = 'refused' if getattr(error, 'winerror', None) == 1223 else 'failed'
        _record_ping_diagnostic(stage, reason, error)
        _close_owned_handle(handle)
        _stop_elevated_helper(process_handle, command_handle)
        raise


def _close_elevated_resources(resources):
    """Stop an unused elevated helper and close only handles owned by us."""
    if resources is None:
        return
    stream, process, commands = resources
    _stop_elevated_helper(process, commands)
    _close_owned_handle(stream)


class _ElevationAttempt:
    """Read only ping metrics; the ordinary reader owns all peer evidence."""
    _STALE_SECONDS = 5.0

    def __init__(self, path, seeds):
        self._path, self._seeds = path, seeds
        self._auto_session = _auto_ping_session
        self._lock = threading.Lock()
        self._resources = None
        self._failure = None
        self._finished = False
        self._cancelled = False
        self._game_paused = False
        self._connected_at = None
        self._last_line_at = None
        self._active = False
        self._current_ids = set()
        self._retired_ids = set()
        self._metrics = {}
        self._worker_done = False
        self._cleanup_pending = False
        self._thread = threading.Thread(target=self._run, name='steam-ping-elevation', daemon=True)

    def start(self):
        global _ping_progress, _ping_event_thread
        with self._lock:
            if self._cancelled:
                return False
            with _lock:
                _ping_progress = None
                _ping_event_thread = None
                _active_ping_attempts.add(self)
            try:
                self._thread.start()
            except Exception as error:
                with _lock:
                    _active_ping_attempts.discard(self)
                try:
                    _record_ping_diagnostic('start_thread', 'failed', error)
                except Exception:
                    pass
                raise
        return True

    def _release_if_finished(self, *, worker=False, cleanup=False):
        with self._lock:
            if worker:
                self._worker_done = True
            if cleanup:
                self._cleanup_pending = False
            release = self._worker_done and not self._cleanup_pending
        if release:
            self._release_attempt()

    def _release_attempt(self):
        with _lock:
            _active_ping_attempts.discard(self)

    def _cleanup_async(self, resources):
        try:
            _close_elevated_resources(resources)
        finally:
            self._release_if_finished(cleanup=True)

    def _fail(self, error):
        global _ask_elevation, _auto_ping_pending, _last_elevation_failure
        failure = 'denied' if getattr(error, 'winerror', None) == 1223 else 'unavailable'
        with self._lock:
            cancelled = self._cancelled
            if not cancelled:
                self._failure = failure
                self._finished = True
        # The game can close before the supervisor polls this attempt, or
        # even while the user is still answering its Windows prompt.
        if failure == 'denied' and self._auto_session is not None:
            with _lock:
                if self._auto_session is _auto_ping_session:
                    _last_elevation_failure = 'denied'
                    if _auto_ping_pending:
                        _ask_elevation = _auto_ping_pending = False
        return cancelled

    def _run(self):
        resources = None
        registered = False
        stage = 'startup'
        try:
            with self._lock:
                if self._cancelled:
                    return
            resources = _elevated_stream(self._path, self._seeds)
            stage = 'stream'
            with self._lock:
                if self._cancelled:
                    return
                self._resources = resources
                registered = True
                self._connected_at = time.monotonic()
            _record_ping_diagnostic('helper', 'connected')
            for line in resources[0]:
                try:
                    message = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(message, dict) and message.get('type') == 'ping_progress':
                    # Checkpoints are neither heartbeats nor ping samples. In
                    # particular they must not mask a stalled helper by
                    # extending its 30-second data timeout.
                    self._observe_progress(message.get('stage'))
                    continue
                if isinstance(message, dict) and message.get('type') == 'ping_event_thread':
                    # The main helper thread reports this atomic ETW state.
                    # It is diagnostic context, not a ping-data heartbeat.
                    self._observe_event_thread(message.get('state'))
                    continue
                if isinstance(message, dict) and message.get('type') == 'ping_diagnostic':
                    # The helper may report only this fixed stage and a
                    # numeric HRESULT. Never copy arbitrary child text.
                    code = message.get('code')
                    if (message.get('stage') == 'etw_start' and type(code) is int and
                            -0x80000000 <= code <= 0xffffffff):
                        _record_ping_diagnostic('etw_start', 'failed', code=message['code'])
                        # ETW setup has already failed. Continuing to consume
                        # waiting_log would keep refreshing liveness forever.
                        raise OSError('Advanced ping is unavailable')
                    continue
                if isinstance(message, dict) and message.get('status') == 'steam_unavailable':
                    _record_ping_diagnostic('steam_init', 'unavailable')
                elif isinstance(message, dict) and message.get('status') == 'helper_error':
                    _record_ping_diagnostic('helper', 'error')
                elif (isinstance(message, dict) and message.get('status') == 'active' and
                      message.get('ping_mode') == 'active'):
                    _record_ping_diagnostic('helper', 'active')
                if not self._observe(message):
                    return
            raise OSError('Elevated ping helper stopped')
        except Exception as error:
            cancelled = self._fail(error)
            if not cancelled and stage == 'stream':
                with _lock:
                    previous = dict(_ping_diagnostic) if _ping_diagnostic is not None else None
                if not previous or previous['stage'] not in ('etw_start', 'steam_init', 'helper') or previous['reason'] == 'connected':
                    _record_ping_diagnostic('helper_stream', 'failed', error)
        finally:
            with self._lock:
                if resources is not None and self._resources is resources:
                    self._resources = None
                elif resources is not None and registered and self._cancelled:
                    # cancel() already owns and closed the connected handles.
                    resources = None
            try:
                if resources is not None:
                    _close_elevated_resources(resources)
            finally:
                self._release_if_finished(worker=True)

    def _observe(self, message):
        if isinstance(message, dict) and message.get('ping_mode') == 'unavailable':
            raise OSError('Advanced ping is unavailable')
        if not isinstance(message, dict):
            return True
        with self._lock:
            if self._cancelled:
                return False
            self._last_line_at = time.monotonic()
            if message.get('status') == 'game_closed':
                # The .NET reader has stopped ETW and discarded every sample.
                self._current_ids.clear()
                self._retired_ids.clear()
            if (self._game_paused or message.get('status') != 'active' or
                    message.get('ping_mode') != 'active' or not _valid_active_peer_list(message.get('peers'))):
                self._active = False
                self._metrics.clear()
                return True
            self._active = True
            peers = message['peers'][:16]
            observed = {str(peer['id']) for peer in peers}
            # A reconnect must not inherit samples until the auxiliary reader
            # has independently observed absence and discarded its samples.
            self._retired_ids.intersection_update(observed)
            self._metrics = {str(peer['id']): (self._last_line_at, {
                name: peer.get(name) for name in ('ping', 'average_ping', 'jitter', 'ping_sample')})
                for peer in peers if str(peer['id']) in self._current_ids and
                str(peer['id']) not in self._retired_ids}
            return True

    def _observe_progress(self, stage):
        """Keep only a fixed helper checkpoint, without peer or path data."""
        global _ping_progress
        from application.error_log import PING_PROGRESS_STAGES
        if not isinstance(stage, str) or stage not in PING_PROGRESS_STAGES:
            return
        with self._lock:
            if self._cancelled:
                return
            with _lock:
                _ping_progress = stage

    def _observe_event_thread(self, state):
        """Store only a recognized ETW thread state; never infer liveness."""
        global _ping_event_thread
        from application.error_log import PING_EVENT_THREAD_STATES
        if not isinstance(state, str) or state not in PING_EVENT_THREAD_STATES:
            return
        with self._lock:
            if self._cancelled:
                return
            with _lock:
                _ping_event_thread = state

    def poll(self):
        with self._lock:
            return self._finished, self._failure, self._connected_at, self._last_line_at, self._active

    def pause_for_game(self):
        with self._lock:
            if self._game_paused or self._cancelled:
                return
            self._game_paused = True
            self._active = False
        _clear_ping_peers(self)

    def resume_for_game(self):
        with self._lock:
            if not self._game_paused:
                return True
            reference = self._last_line_at if self._last_line_at is not None else self._connected_at
            if self._finished or self._cancelled or self._stream_timed_out_locked(reference, time.monotonic()):
                return False
            self._game_paused = False
            return True

    def _stream_timed_out_locked(self, reference, now):
        return reference is not None and now - reference > _SNAPSHOT_TIMEOUT_SECONDS

    def stream_timed_out(self):
        with self._lock:
            reference = self._last_line_at if self._last_line_at is not None else self._connected_at
            return self._stream_timed_out_locked(reference, time.monotonic())

    def merge(self, peers):
        """Merge fresh samples for current presences, never identities/roles."""
        now = time.monotonic()
        with self._lock:
            ids = {str(peer['id']) for peer in peers}
            self._retired_ids.update(self._current_ids - ids)
            self._current_ids = ids
            self._metrics = {ident: sample for ident, sample in self._metrics.items() if ident in ids}
            result = []
            for peer in peers:
                item = dict(peer)
                sample = self._metrics.get(str(item['id']))
                if sample and 0 <= now - sample[0] <= self._STALE_SECONDS:
                    for name, value in sample[1].items():
                        if name == 'ping_sample':
                            if (type(value) is int and 0 < value <= 2147483647 and
                                    type(sample[1].get('ping')) is int and 0 <= sample[1]['ping'] <= 60000):
                                item[name] = value
                            continue
                        if (not isinstance(value, bool) and isinstance(value, (int, float)) and
                                math.isfinite(value) and 0 <= value <= 60000):
                            item[name] = value
                result.append(item)
            return result

    def cancel(self):
        with self._lock:
            self._cancelled = True
            resources, self._resources = self._resources, None
            if resources is not None:
                self._cleanup_pending = True
        if resources is not None:
            # A pipe read can be blocked while Windows is closing the helper.
            # Never make the user's Stop action wait for that cleanup.
            threading.Thread(target=self._cleanup_async, args=(resources,),
                             name='steam-ping-cleanup', daemon=True).start()


def _set_private_endpoint_stream(enabled):
    with _command_lock:
        if _command_writer is None:
            return False
        try:
            _command_writer('private_endpoints_on' if enabled else 'private_endpoints_off')
            return True
        except (OSError, pywintypes.error, ValueError):
            return False


def _native_ping_journal():
    return native_ping_journal.Journal(database_path('database_setting.db').parent)


class _NativeElevationAttempt(_ElevationAttempt):
    """Use a native elevated ETW collector; Steam identity stays in this process."""
    def __init__(self, path, seeds):
        super().__init__(path, seeds)
        self._table = native_ping_protocol.PeerTable()
        self._desired_endpoints = []
        self._changed = threading.Event()
        self._ready = threading.Event()
        self._writer_stop = threading.Event()
        self._reader_stop = threading.Event()
        self._probe_deadline = None
        self._cleaned_ack = threading.Event()
        self._writer = None
        self._observation_revision = 0
        self._sent_revision = -1
        self._journal = None
        self._hold_journal = False
        self._endpoints_received = False
        self._snapshot_count = 0
        self._snapshot_ping_count = 0
        self._steam_counts = None
        self._etw_counts = None

    def _stream_timed_out_locked(self, reference, now):
        if not super()._stream_timed_out_locked(reference, now):
            self._probe_deadline = None
            return False
        if not self._ready.is_set():
            return True
        # A long scheduler pause can delay both ends of a healthy pipe.
        # Ask for a fresh snapshot once before giving up the elevated process.
        if self._probe_deadline is None:
            self._probe_deadline = now + 5
            self._metrics.clear()
            self._active = False
            self._changed.set()
        return now >= self._probe_deadline

    def diagnostic_counts(self):
        """Return anonymous, bounded, in-memory state, never endpoints or IDs."""
        with self._lock:
            return {**self._table.diagnostic,
                    'endpoints_received': self._endpoints_received,
                    'ready': self._ready.is_set(),
                    'table_current': self._sent_revision == self._observation_revision,
                    'snapshots': self._snapshot_count,
                    'with_ping': self._snapshot_ping_count,
                    'steam': dict(self._steam_counts) if self._steam_counts is not None else None,
                    'etw': dict(self._etw_counts) if self._etw_counts is not None else None}

    def update_steam_counts(self, counts):
        names = ('modern', 'modern_ping', 'legacy', 'legacy_endpoint', 'legacy_relay',
                 'modern_legacy', 'modern_legacy_endpoint', 'modern_legacy_relay')
        if not isinstance(counts, dict) or any(type(counts.get(k)) is not int or
                                               not 0 <= counts[k] <= 16 for k in names):
            counts = None
        else:
            counts = {k: counts[k] for k in names}
        with self._lock:
            self._steam_counts = counts

    def _release_attempt(self):
        # A quick relaunch must not race the previous collector's file lock.
        journal, self._journal = self._journal, None
        if journal is not None:
            if self._hold_journal:
                with _lock:
                    _retained_ping_journals.add(journal)
            else:
                journal.release()
        super()._release_attempt()

    def update_endpoints(self, peers, *, received=True):
        # A malformed message cannot preserve endpoints from a previous poll.
        safe = []
        if isinstance(peers, list) and len(peers) <= native_ping_protocol.MAX_PEERS:
            for peer in peers:
                if isinstance(peer, dict) and isinstance(peer.get('id'), str):
                    safe.append({'id': peer['id'], 'ipv4': peer.get('ipv4'), 'port': peer.get('port')})
        with self._lock:
            if not self._cancelled:
                self._endpoints_received = received
                if not received:
                    self._steam_counts = None
                if self._desired_endpoints != safe:
                    # Do not keep a previous endpoint's ping during the
                    # interval before the next TABLE acknowledgement.
                    self._metrics.clear()
                    self._snapshot_ping_count = 0
                    self._observation_revision += 1
                self._desired_endpoints = safe
        self._changed.set()

    def merge(self, peers):
        with self._lock:
            previous = set(self._current_ids)
        result = super().merge(peers)
        with self._lock:
            # Native replies use per-connection tokens. The .NET reader's
            # retired Steam IDs would otherwise accumulate across games.
            self._retired_ids.clear()
            if previous != self._current_ids:
                self._table.retire(previous - self._current_ids)
                self._metrics.clear()
                self._snapshot_ping_count = 0
                self._observation_revision += 1
        self._changed.set()
        return result

    def _send_commands(self, commands):
        paused = False
        try:
            while not self._writer_stop.is_set():
                if not self._ready.wait(.2):
                    continue
                with self._lock:
                    if self._cancelled:
                        break
                    pause = self._game_paused
                    previous_seq = self._table.seq
                    update = (self._table.update([], set()) if pause else
                              self._table.update(self._desired_endpoints, self._current_ids))
                    query = self._table.query()
                    revision = self._observation_revision
                # Both transitions require an empty table. Resume before
                # registering a new peer, pause only after retiring the old ones.
                if paused and not pause:
                    native_ping_transport.write_frame(commands, native_ping_protocol.frame(
                        native_ping_protocol.RESUME, previous_seq))
                if update:
                    native_ping_transport.write_frame(commands, update)
                if pause and not paused:
                    native_ping_transport.write_frame(commands, native_ping_protocol.frame(
                        native_ping_protocol.PAUSE, self._table.seq))
                paused = pause
                native_ping_transport.write_frame(commands, query)
                with self._lock:
                    if revision == self._observation_revision:
                        self._sent_revision = revision
                self._changed.wait(3 if paused else 1)
                self._changed.clear()
        except Exception as error:
            with self._lock:
                cancelled = self._cancelled
                if not cancelled:
                    self._failure = 'unavailable'
                    self._finished = True
            if not cancelled:
                _record_ping_diagnostic('helper_stream', 'failed', error)
        finally:
            if self._ready.is_set():
                try:
                    with self._lock:
                        stop = self._table.stop()
                    native_ping_transport.write_frame(commands, stop)
                except Exception:
                    pass
            native_ping_transport._close(commands)

    def _close_native_resources(self, resources):
        data, commands, process, record = resources
        self._writer_stop.set()
        self._changed.set()
        writer = self._writer
        if writer is not None and writer.is_alive():
            writer.join(3)
            if writer.is_alive():
                native_ping_transport._close(commands)
        else:
            native_ping_transport._close(commands)
        if process is not None:
            confirmed = False
            try:
                confirmed = win32event.WaitForSingleObject(process, 25000) == win32event.WAIT_OBJECT_0
                if not confirmed:
                    win32process.TerminateProcess(process, 0)
                    confirmed = win32event.WaitForSingleObject(process, 1000) == win32event.WAIT_OBJECT_0
            except (OSError, pywintypes.error, TypeError, ValueError):
                pass
            if confirmed:
                _close_owned_handle(process)
            else:
                self._hold_journal = True
                _record_ping_diagnostic('helper_cleanup', 'timeout', update_status=False)
                _defer_ping_process_cleanup(process)
        if process is None or confirmed:
            # The data reader may still need to consume the final CLEANED
            # frame already queued by the exited process.
            self._cleaned_ack.wait(1)
        self._reader_stop.set()
        native_ping_transport._close(data)

    def _cleanup_async(self, resources):
        try:
            self._close_native_resources(resources)
        finally:
            self._release_if_finished(cleanup=True)

    def _run(self):
        resources = None
        registered = False
        try:
            with self._lock:
                if self._cancelled:
                    return
            journal = _native_ping_journal()
            journal.acquire()
            self._journal = journal
            old_record = journal.read()
            resources = native_ping_transport.open_channels(NATIVE_PING_HELPER, old_record)
            with self._lock:
                if self._cancelled:
                    return
                self._resources = resources
                registered = True
                self._connected_at = time.monotonic()
            _record_ping_diagnostic('helper', 'connected')
            data, commands, process, record = resources
            self._writer = threading.Thread(target=self._send_commands, args=(commands,),
                                            name='native-ping-commands', daemon=True)
            self._writer.start()
            def read_exact(size):
                result = bytearray()
                while len(result) < size:
                    if self._reader_stop.is_set():
                        break
                    _, available, _ = win32pipe.PeekNamedPipe(data, 0)
                    if not available:
                        self._reader_stop.wait(.1)
                        continue
                    _, chunk = win32file.ReadFile(data, min(available, size - len(result)))
                    if not chunk:
                        break
                    result.extend(chunk)
                return bytes(result)
            hello = False
            old_recovered = old_record is None
            started = False
            error_seen = False
            while True:
                kind, seq, payload = native_ping_protocol.read_frame(read_exact)
                if error_seen and kind not in (native_ping_protocol.ERROR, native_ping_protocol.CLEANED):
                    raise ValueError('invalid native ping message after error')
                if kind == native_ping_protocol.HELLO and seq == 0 and not payload and not hello:
                    hello = True
                    if old_recovered:
                        with self._lock:
                            if self._cancelled:
                                return
                            journal.write(record)
                            native_ping_transport.write_frame(commands, native_ping_protocol.frame(native_ping_protocol.START, 0))
                            started = True
                    continue
                if (kind == native_ping_protocol.RECOVERED and seq == 0 and not payload and hello
                        and old_record is not None and not old_recovered):
                    with self._lock:
                        if self._cancelled:
                            return
                        if not journal.clear_if_matching(old_record):
                            raise OSError('native ping recovery identity changed')
                        old_recovered = True
                        journal.write(record)
                        native_ping_transport.write_frame(commands, native_ping_protocol.frame(native_ping_protocol.START, 0))
                        started = True
                    continue
                if kind == native_ping_protocol.CLEANED and seq == 0 and not payload:
                    if started:
                        journal.clear_if_matching(record)
                        self._cleaned_ack.set()
                    with self._lock:
                        if not self._cancelled:
                            self._failure = 'unavailable'
                            self._finished = True
                    break
                if (kind == native_ping_protocol.READY and seq == 0 and not payload and started
                        and not self._ready.is_set()):
                    self._ready.set()
                    continue
                if kind == native_ping_protocol.ERROR and len(payload) == 4:
                    code = int.from_bytes(payload, 'little')
                    _record_ping_diagnostic('helper_cleanup' if code in (3, 5) else 'etw_start',
                                            'failed', code=code if code in (1, 2, 3, 4, 5) else None)
                    with self._lock:
                        if not self._cancelled:
                            self._failure = 'unavailable'
                            self._finished = True
                    error_seen = True
                    self._writer_stop.set()
                    continue
                if kind == native_ping_protocol.DIAGNOSTIC and self._ready.is_set():
                    counts = native_ping_protocol.diagnostic_counts(payload)
                    with self._lock:
                        if (not self._cancelled and seq == self._table.seq and
                                self._sent_revision == self._observation_revision):
                            self._etw_counts = counts
                    continue
                if kind != native_ping_protocol.SNAPSHOT or not self._ready.is_set():
                    raise ValueError('invalid native ping message')
                now = time.monotonic()
                with self._lock:
                    if self._cancelled:
                        # A snapshot can already be queued when STOP is sent;
                        # keep draining until CLEANED or the cleanup deadline.
                        continue
                    metrics = self._table.snapshot(seq, payload)
                    # A matching response still proves liveness when the
                    # endpoint list changed in flight. Never merge its samples.
                    if metrics is not None:
                        self._last_line_at = now
                        self._probe_deadline = None
                    if metrics is not None and self._sent_revision == self._observation_revision:
                        self._snapshot_count = min(self._snapshot_count + 1, 65535)
                        self._snapshot_ping_count = sum(
                            value.get('ping') is not None for value in metrics.values())
                        self._metrics = {ident: (now, value) for ident, value in metrics.items()
                                         if ident in self._current_ids}
                        self._active = not self._game_paused
        except Exception as error:
            pending_process = getattr(error, 'process_handle', None)
            if pending_process is not None:
                self._hold_journal = True
                _defer_ping_process_cleanup(pending_process)
            cancelled = self._fail(error)
            if not cancelled and not registered and getattr(error, 'winerror', None) == 1223:
                # The native Store launch has no _elevated_stream wrapper.
                # As in development, a declined prompt is a local decision.
                _record_ping_diagnostic('launch', 'refused', error)
            elif not cancelled:
                with _lock:
                    previous = dict(_ping_diagnostic) if _ping_diagnostic is not None else None
                if not previous or previous['reason'] == 'connected':
                    _record_ping_diagnostic('helper_stream', 'failed', error)
        finally:
            with self._lock:
                if resources is not None and self._resources is resources:
                    self._resources = None
                elif resources is not None and registered and self._cancelled:
                    resources = None
            try:
                if resources is not None:
                    self._close_native_resources(resources)
            finally:
                self._release_if_finished(worker=True)


def _start_steam_helper(command, directory):
    """Read the helper's optional BOM, but never send one on its command pipe."""
    process = subprocess.Popen(command, cwd=str(directory), stdout=subprocess.PIPE,
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        encoding='utf-8-sig', errors='replace',
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    # utf-8-sig is useful when reading stdout, but its encoder inserts a BOM
    # before the first command. Console.In can decode that BOM as characters,
    # causing the Steam reader to ignore private_endpoints_on.
    process.stdin.reconfigure(encoding='utf-8')
    return process


def _clear_ping_peers(job):
    job.merge([])
    if isinstance(job, _NativeElevationAttempt):
        job.update_endpoints([], received=False)


def _game_closed():
    """Keep the authorized helper idle only while tracking is requested."""
    global _upgrade_job, _ask_elevation, _auto_ping_pending, _last_elevation_failure, _ping_diagnostic
    with _lock:
        job = _upgrade_job
        keep = _auto_ping_session is not None and _last_elevation_failure != 'denied'
        if keep:
            _auto_ping_pending = True
            if job is None:
                _ask_elevation = True
                _last_elevation_failure = _ping_diagnostic = None
        else:
            _upgrade_job = None
    if job is not None:
        if keep:
            job.pause_for_game()
        else:
            job.cancel()
    _publish('game_closed')


def _resume_ping():
    """Reuse the same channels. Only replace a collector lost between games."""
    global _upgrade_job, _ask_elevation, _auto_ping_pending
    with _lock:
        job = _upgrade_job
        if job is None or _auto_ping_session is None:
            return job
    if job.resume_for_game():
        return job
    with _lock:
        if _upgrade_job is job:
            _upgrade_job = None
            if _auto_ping_session is not None and _last_elevation_failure != 'denied':
                _ask_elevation = _auto_ping_pending = True
    job.cancel()
    return None


def _worker():
    global _process, _ask_elevation, _auto_ping_pending, _command_writer, _last_elevation_failure, _upgrade_job
    log_probe = LogProbe()
    while True:
        if not enabled():
            log_probe.reset()
            _set_log_diagnostic('unknown')
            _publish('disabled')
            time.sleep(2)
            continue
        if not ctypes.windll.user32.FindWindowW(None, 'ELDEN RING™'):
            log_probe.reset()
            _set_log_diagnostic('unknown')
            _game_closed()
            time.sleep(3)
            continue
        steam = _steam_path()
        helper_present = HELPER.exists() if steam else False
        if not steam or not helper_present:
            log_probe.reset()
            _set_log_diagnostic('unknown')
            _publish('steam_unavailable')
            if steam and not helper_present:
                # Steam can simply be closed or absent; a missing packaged
                # reader, however, requires a repair or installation update.
                error_log.record_diagnostic('steam_helper', 'unavailable')
            time.sleep(5)
            continue
        # A newly started helper must observe fresh file activity itself;
        # evidence from a previous reader session is not proof for this one.
        log_probe.reset()
        _set_log_diagnostic('unknown')
        _publish('starting', ping_mode=_last_elevation_failure or 'admin_required')
        stream = None
        expected_exit = False
        stopped_by_setting = False
        shutdown_wait = False
        try:
            log = steam / 'logs' / 'ipc_SteamClient.log'
            _process = _start_steam_helper([str(HELPER), str(log), str(os.getpid())], HELPER.parent)
            stream = _process.stdout
            with _command_lock:
                def write_stdin(value):
                    _process.stdin.write(value + "\n")
                    _process.stdin.flush()
                _command_writer = write_stdin
            existing_job = _resume_ping()
            if isinstance(existing_job, _NativeElevationAttempt):
                # The replacement Steam process has forgotten its opt-in and
                # its old endpoints no longer prove a current connection.
                _clear_ping_peers(existing_job)
                with _command_lock:
                    _command_writer('private_endpoints_on')
            reader = _SteamReader(_process)
            malformed = 0
            for line in reader:
                if not enabled():
                    stopped_by_setting = True
                    break
                _observe_log(log_probe, log)
                try:
                    data = json.loads(line)
                    if not isinstance(data, dict):
                        raise ValueError('invalid_peer_message')
                    if data.get('type') == 'private_endpoints':
                        # This envelope contains network endpoints. It never
                        # reaches _publish, observers, storage, or diagnostics.
                        with _lock:
                            endpoint_job = _upgrade_job
                        if isinstance(endpoint_job, _NativeElevationAttempt):
                            endpoint_job.update_endpoints(data.get('peers'))
                            if _PING_FLIGHT_ENABLED:
                                endpoint_job.update_steam_counts(data.get('steam_counts'))
                        continue
                    if isinstance(data, dict) and data.get('type') == 'avatar':
                        _handle_historical_avatar(data)
                        continue
                    helper_status = data.get('status', 'helper_error')
                    if helper_status == 'helper_error':
                        error_log.record_diagnostic('steam_helper', 'failed')
                    expected_exit = helper_status in ('game_closed', 'steam_unavailable', 'log_missing')
                    if helper_status == 'game_closed':
                        # The next window check can already see a new game.
                        _game_closed()
                        continue
                    peers = data.get('peers', [])
                    if data.get('status') == 'active' and not _valid_active_peer_list(data.get('peers')):
                        # A malformed response is not evidence that the game
                        # has no peers. In particular it must not unlock an
                        # in-progress defense as though an empty poll arrived.
                        raise ValueError('invalid_peer_message')
                    malformed = 0
                    if not isinstance(peers, list):
                        peers = []
                    safe = [{'id':str(p.get('id', '')), 'name':str(p.get('name', '')), 'ping':p.get('ping'),
                             'average_ping':p.get('average_ping'), 'jitter':p.get('jitter'), 'quality':p.get('quality'),
                             'remote_quality':p.get('remote_quality'),
                             'avatar_png':p.get('avatar_png'), 'country_code':country_code(p.get('ip')),
                             'steam_friend':p.get('steam_friend') if type(p.get('steam_friend')) is bool else None,
                             'lobby_owner':p.get('lobby_owner') is True}
                            for p in peers if isinstance(p, dict)][:16]
                    ping_mode = str(data.get('ping_mode', 'admin_required'))
                    with _lock:
                        if (helper_status in ('waiting_log', 'active') and _ask_elevation
                                and _upgrade_job is None and not _active_ping_attempts
                                and not _pending_ping_processes):
                            _ask_elevation = False
                            seeds = [p['id'] for p in safe if p['id'].isdigit()][:16]
                            job = (_NativeElevationAttempt(log, seeds) if STORE_BUILD
                                   else _ElevationAttempt(log, seeds))
                            _upgrade_job = job
                            start_job = True
                        else:
                            job, start_job = _upgrade_job, False
                    if start_job:
                        try:
                            if not job.start():
                                job = None
                            elif isinstance(job, _NativeElevationAttempt):
                                if not _set_private_endpoint_stream(True):
                                    raise OSError('Steam command channel unavailable')
                        except (RuntimeError, OSError, ValueError):
                            with _lock:
                                if _upgrade_job is job:
                                    _upgrade_job = None
                                    _auto_ping_pending = False
                                    _last_elevation_failure = 'unavailable'
                            job.cancel()
                            job = None
                    if job is not None:
                        finished, failure, connected_at, last_line_at, advanced = job.poll()
                        reference = last_line_at if last_line_at is not None else connected_at
                        if (not finished and reference is not None and
                                time.monotonic() - reference > _SNAPSHOT_TIMEOUT_SECONDS and job.stream_timed_out()):
                            finished, failure = True, 'unavailable'
                            _record_ping_diagnostic('helper_stream', 'timeout')
                        if finished:
                            with _lock:
                                owns = _upgrade_job is job
                                if owns:
                                    _upgrade_job = None
                                    _auto_ping_pending = False
                                    _last_elevation_failure = failure or 'unavailable'
                            job.cancel()
                            if isinstance(job, _NativeElevationAttempt):
                                _set_private_endpoint_stream(False)
                            ping_mode = _last_elevation_failure or 'admin_required'
                        else:
                            if data.get('status') == 'active':
                                safe = job.merge(safe)
                            else:
                                job.merge([])
                            if advanced and last_line_at is not None and 0 <= time.monotonic() - last_line_at <= job._STALE_SECONDS:
                                with _lock:
                                    if _upgrade_job is job:
                                        _last_elevation_failure = None
                                        _auto_ping_pending = False
                                ping_mode = 'active'
                            else:
                                # An existing connection already passed UAC,
                                # including while ETW resumes after a game exit.
                                ping_mode = 'requesting' if connected_at is None and not advanced else 'unavailable'
                    elif _last_elevation_failure and ping_mode == 'admin_required':
                        ping_mode = _last_elevation_failure
                    _publish(str(data.get('status', 'helper_error')), safe, ping_mode,
                             lobby_owner_observed=data.get('lobby_owner_observed') is True,
                             lobby_owner_seen_at=data.get('lobby_owner_seen_at'),
                             lobby_owner_is_local=data.get('lobby_owner_is_local'),
                             lobby_owner_revision=data.get('lobby_owner_revision'),
                             lobby_owner_departed_revision=data.get('lobby_owner_departed_revision'),
                             lobby_owner_departed_at=data.get('lobby_owner_departed_at'),
                             lobby_owner_expired_revision=data.get('lobby_owner_expired_revision'),
                             lobby_owner_expired_at=data.get('lobby_owner_expired_at'))
                    if _PING_FLIGHT_ENABLED and isinstance(job, _NativeElevationAttempt):
                        ping_flight_diagnostics.record(job.diagnostic_counts())
                except (ValueError, TypeError):
                    with _lock:
                        job = _upgrade_job
                    if job is not None:
                        _clear_ping_peers(job)
                    _publish('helper_error')
                    error_log.record_diagnostic('steam_helper', 'invalid_data')
                    malformed += 1
                    if malformed >= 3:
                        expected_exit = True
                        if _process.poll() is None:
                            _process.kill()
                        break
            if _process:
                shutdown_wait = True
                exit_code = _process.wait(timeout=3)
                shutdown_wait = False
                if not stopped_by_setting and not expected_exit:
                    if reader.expired or (type(exit_code) is int and exit_code != 0):
                        _publish('helper_error', ping_mode=_last_elevation_failure or 'admin_required')
                    if not reader.expired and type(exit_code) is int and exit_code != 0:
                        error_log.record_diagnostic('steam_helper', 'stopped', code=exit_code)
        except (OSError, subprocess.TimeoutExpired, pywintypes.error) as error:
            if _process and _process.poll() is None:
                _process.kill()
            _observe_log(log_probe, steam / 'logs' / 'ipc_SteamClient.log')
            _publish('helper_error', ping_mode=_last_elevation_failure or 'admin_required')
            timed_out = isinstance(error, subprocess.TimeoutExpired)
            details = {'category': 'timeout' if timed_out else 'other', 'code': getattr(error, 'winerror', None)}
            if timed_out and shutdown_wait:
                details['helper_phase'] = 'shutdown'
            error_log.record_diagnostic('steam_helper', 'timeout' if timed_out else 'failed', **details)
        finally:
            with _lock:
                job = _upgrade_job
            if job is not None:
                _clear_ping_peers(job)
            with _command_lock:
                _command_writer = None
            _clear_historical_avatar_requests()
            if stream:
                stream.close()
            _process = None
        time.sleep(4)

def snapshot():
    global _started
    with _lock:
        if not _started:
            _started = True
            threading.Thread(target=_worker, name='steam-peers', daemon=True).start()
            threading.Thread(target=_snapshot_watchdog, name='steam-peers-watchdog', daemon=True).start()
        result = _safe_snapshot_locked()
        result['peers'] = _peer_cache.display_peers(result.get('peers', []))
    result['enabled'] = enabled()
    result['diagnostic'] = _diagnostic()
    return result


def passive_snapshot():
    """Read existing observations without starting the Steam supervisor."""
    with closing(sqlite3.connect(database_setting, timeout=10)) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steam_peers_setting'").fetchone()
        row = db.execute('SELECT enabled FROM steam_peers_setting WHERE id=1').fetchone() if exists else None
    is_enabled = bool(row[0]) if row else True
    with _lock:
        result = _safe_snapshot_locked()
        result['peers'] = _peer_cache.display_peers(result.get('peers', [])) if is_enabled else []
    result['enabled'] = is_enabled
    if not is_enabled:
        result['status'] = 'disabled'
    result['diagnostic'] = _diagnostic()
    return result


def with_current_snapshot(callback):
    """Use one snapshot after its observer finished and before the next one."""
    with _publish_lock:
        with _lock:
            result = _safe_snapshot_locked()
            result['peers'] = [dict(peer) for peer in result.get('peers', [])]
        return callback(result)


def avatar_png(steam_id):
    """Return an in-memory PNG for a currently observed Steam peer only."""
    with _lock:
        return _peer_cache.avatar(steam_id)

