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
from application.init import database_setting
from application.geoip_country import country_code
from application.runtime_paths import STORE_BUILD
from application.steam_peer_enrichment import PeerCache
from application.steam_log_diagnostics import LogProbe

HELPER = Path(__file__).with_name('steam_peers') / 'TrackerSteamPeersV9.exe'
_lock = threading.Lock()
# Serialize the published snapshots and their observer callbacks. A watchdog
# expiry must never be delivered after a newer, healthy helper snapshot.
_publish_lock = threading.RLock()
_started = False
_process = None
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
_auto_ping_pending = False
_upgrade_job = None
# Entries remain here until both the reader thread and asynchronous cleanup
# have finished.  A late UAC response must not overlap a new attempt.
_active_ping_attempts = set()
# A process whose exit has not been confirmed must also block new helpers.
# Its handle is owned by a daemon reaper until Windows signals termination.
_pending_ping_processes = set()
_last_elevation_failure = None
_seed_ids = []
_observer = None
_peer_cache = PeerCache()
_log_diagnostic = 'unknown'
_log_receiving_until = None
_ping_diagnostic = None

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
    auto = sys.modules.get('application.steam_log_auto')
    result = {'log': log, 'auto': auto.status() if auto is not None else 'unknown'}
    detail = getattr(auto, 'diagnostic_detail', None)
    if callable(detail):
        result['auto_detail'] = detail()
    if ping_detail is not None:
        result['ping_detail'] = ping_detail
    return result


def _record_ping_diagnostic(stage, reason, error=None, code=None):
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
        _ping_diagnostic = {'stage': stage, 'reason': reason, 'code': code}
    if reason not in ('connected', 'active'):
        logging.getLogger(__name__).warning('Steam ping: stage=%s reason=%s code=%s', stage, reason, code)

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
    global _ask_elevation, _auto_ping_pending, _upgrade_job
    with closing(sqlite3.connect(database_setting, timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS steam_peers_setting (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL)')
        db.execute('INSERT OR REPLACE INTO steam_peers_setting(id,enabled) VALUES(1,?)', (int(value),))
        db.commit()
    if not value:
        with _lock:
            _ask_elevation = False
            _auto_ping_pending = False
            job, _upgrade_job = _upgrade_job, None
        if job is not None:
            job.cancel()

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
        return _publish_locked(status, peers, ping_mode, lobby_owner_observed,
                               lobby_owner_seen_at, lobby_owner_is_local, lobby_owner_revision,
                               lobby_owner_departed_revision, lobby_owner_departed_at,
                               lobby_owner_expired_revision, lobby_owner_expired_at)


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
        return True


def _snapshot_watchdog():
    while True:
        time.sleep(_WATCHDOG_INTERVAL_SECONDS)
        _expire_stale_snapshot()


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
    """Queue one UAC request when tracking starts, even if the game opens later."""
    global _ask_elevation, _auto_ping_pending, _seed_ids, _last_elevation_failure, _ping_diagnostic
    if not enabled():
        return False
    snapshot()  # Start the supervisor even if the page has not requested its status.
    with _lock:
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
    global _ask_elevation, _auto_ping_pending, _upgrade_job
    job = None
    with _lock:
        if _auto_ping_pending:
            _ask_elevation = False
            _auto_ping_pending = False
            job, _upgrade_job = _upgrade_job, None
    if job is not None:
        job.cancel()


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
            code = getattr(error, 'winerror', None)
            if type(code) is not int:
                code = None
            logging.getLogger(__name__).warning('Steam ping helper cleanup failed: code=%s', code)
        finally:
            if confirmed:
                _close_owned_handle(process)
            else:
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
        self._lock = threading.Lock()
        self._resources = None
        self._failure = None
        self._finished = False
        self._cancelled = False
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
        with self._lock:
            if self._cancelled:
                return False
            with _lock:
                _active_ping_attempts.add(self)
            try:
                self._thread.start()
            except Exception:
                with _lock:
                    _active_ping_attempts.discard(self)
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
            with _lock:
                _active_ping_attempts.discard(self)

    def _cleanup_async(self, resources):
        try:
            _close_elevated_resources(resources)
        finally:
            self._release_if_finished(cleanup=True)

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
            with self._lock:
                cancelled = self._cancelled
                if not cancelled:
                    self._failure = 'denied' if getattr(error, 'winerror', None) == 1223 else 'unavailable'
                    self._finished = True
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
            if message.get('status') != 'active' or message.get('ping_mode') != 'active' or not _valid_active_peer_list(message.get('peers')):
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
                name: peer.get(name) for name in ('ping', 'average_ping', 'jitter')})
                for peer in peers if str(peer['id']) in self._current_ids and
                str(peer['id']) not in self._retired_ids}
            return True

    def poll(self):
        with self._lock:
            return self._finished, self._failure, self._connected_at, self._last_line_at, self._active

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
            with _lock:
                job, _upgrade_job = _upgrade_job, None
                if job is not None and _auto_ping_pending:
                    _ask_elevation = True
            if job is not None:
                job.cancel()
            log_probe.reset()
            _set_log_diagnostic('unknown')
            _publish('game_closed')
            time.sleep(3)
            continue
        steam = _steam_path()
        if not steam or not HELPER.exists():
            log_probe.reset()
            _set_log_diagnostic('unknown')
            _publish('steam_unavailable')
            time.sleep(5)
            continue
        # A newly started helper must observe fresh file activity itself;
        # evidence from a previous reader session is not proof for this one.
        log_probe.reset()
        _set_log_diagnostic('unknown')
        _publish('starting', ping_mode=_last_elevation_failure or 'admin_required')
        stream = None
        try:
            log = steam / 'logs' / 'ipc_SteamClient.log'
            _process = subprocess.Popen([str(HELPER), str(log), str(os.getpid())],
                cwd=str(HELPER.parent), stdout=subprocess.PIPE, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8-sig', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            stream = _process.stdout
            with _command_lock:
                def write_stdin(value):
                    _process.stdin.write(value + "\n")
                    _process.stdin.flush()
                _command_writer = write_stdin
            for line in stream:
                if not enabled():
                    break
                _observe_log(log_probe, log)
                try:
                    data = json.loads(line)
                    if isinstance(data, dict) and data.get('type') == 'avatar':
                        _handle_historical_avatar(data)
                        continue
                    peers = data.get('peers', [])
                    if data.get('status') == 'active' and not _valid_active_peer_list(data.get('peers')):
                        # A malformed response is not evidence that the game
                        # has no peers. In particular it must not unlock an
                        # in-progress defense as though an empty poll arrived.
                        with _lock:
                            job = _upgrade_job
                        if job is not None:
                            job.merge([])
                        _publish('helper_error')
                        continue
                    if not isinstance(peers, list):
                        peers = []
                    safe = [{'id':str(p.get('id', '')), 'name':str(p.get('name', '')), 'ping':p.get('ping'),
                             'average_ping':p.get('average_ping'), 'jitter':p.get('jitter'), 'quality':p.get('quality'),
                             'avatar_png':p.get('avatar_png'), 'country_code':country_code(p.get('ip')),
                             'steam_friend':p.get('steam_friend') if type(p.get('steam_friend')) is bool else None,
                             'lobby_owner':p.get('lobby_owner') is True}
                            for p in peers if isinstance(p, dict)][:16]
                    ping_mode = str(data.get('ping_mode', 'admin_required'))
                    with _lock:
                        if (_ask_elevation and _upgrade_job is None and not _active_ping_attempts
                                and not _pending_ping_processes):
                            _ask_elevation = False
                            seeds = [p['id'] for p in safe if p['id'].isdigit()][:16]
                            job = _ElevationAttempt(log, seeds)
                            _upgrade_job = job
                            start_job = True
                        else:
                            job, start_job = _upgrade_job, False
                    if start_job:
                        try:
                            if not job.start():
                                job = None
                        except RuntimeError:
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
                        if not finished and reference is not None and time.monotonic() - reference > 30:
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
                            ping_mode = _last_elevation_failure or 'admin_required'
                        else:
                            if data.get('status') == 'active':
                                safe = job.merge(safe)
                            else:
                                job.merge([])
                            if advanced and last_line_at is not None and 0 <= time.monotonic() - last_line_at <= job._STALE_SECONDS:
                                _last_elevation_failure = None
                                with _lock:
                                    if _upgrade_job is job:
                                        _auto_ping_pending = False
                                ping_mode = 'active'
                            else:
                                ping_mode = 'requesting' if not advanced else 'unavailable'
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
                except (ValueError, TypeError):
                    with _lock:
                        job = _upgrade_job
                    if job is not None:
                        job.merge([])
                    _publish('helper_error')
            if _process:
                _process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired, pywintypes.error) as error:
            if _process and _process.poll() is None:
                _process.kill()
            _observe_log(log_probe, steam / 'logs' / 'ipc_SteamClient.log')
            _publish('helper_error', ping_mode=_last_elevation_failure or 'admin_required')
        finally:
            with _lock:
                job = _upgrade_job
            if job is not None:
                job.merge([])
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
        result['peers'] = [dict(peer) for peer in result.get('peers', [])] if is_enabled else []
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

