"""Locate the tracker's own diagnostic log without accepting a client path."""
import os
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from application.runtime_paths import data_dir, database_path, _private_data_dir

_PING_LOG_LOCK = threading.Lock()
_PING_LOG_RECENT = {}
_PING_LOG_REPEAT_SECONDS = 600
_PING_LOG_MAX_PER_RUN = 64
_PING_LOG_COUNT = 0
_PING_REPORT_COUNT = 0
_PING_STAGES = frozenset(('create_data_pipe', 'create_command_pipe', 'initialize_com',
                          'launch', 'connect_data_pipe', 'connect_command_pipe',
                          'open_data_stream', 'helper', 'helper_stream', 'etw_start',
                          'steam_init', 'start_thread', 'helper_cleanup'))
_PING_REASONS = frozenset(('failed', 'refused', 'unavailable', 'timeout', 'error'))
PING_PROGRESS_STAGES = frozenset((
    'before_etw', 'after_etw', 'before_steam_init', 'after_steam_init',
    'before_loop_condition', 'after_loop_condition',
    'before_callbacks', 'after_callbacks', 'before_avatars', 'after_avatars',
    'before_chat', 'after_chat', 'before_log', 'after_log',
    'before_peers', 'after_peers', 'before_emit', 'after_emit',
    'before_shutdown', 'after_shutdown',
    'before_network_messages', 'after_network_messages',
    'before_network_legacy', 'after_network_legacy',
    'before_persona', 'after_persona',
    'before_relationship', 'after_relationship',
    'before_etw_register', 'after_etw_register',
    'before_etw_get_ping', 'after_etw_get_ping',
    'before_etw_statistics', 'after_etw_statistics',
    'before_etw_unregister', 'after_etw_unregister',
    'before_avatar', 'after_avatar',
    'before_avatar_request', 'after_avatar_request',
    'before_avatar_handle', 'after_avatar_handle',
    'before_avatar_size', 'after_avatar_size',
    'before_avatar_pixels', 'after_avatar_pixels',
    'before_avatar_encode', 'after_avatar_encode',
))
PING_EVENT_THREAD_STATES = frozenset((
    'event_thread_started', 'event_thread_returned', 'event_thread_failed',
))

# Only fixed diagnostic labels can cross the local/server boundary.  In
# particular, exception messages, URLs, paths and player data are not accepted.
DIAGNOSTIC_SOURCES = frozenset((
    'ELDENRING_Tracker.py', 'first_run.py', 'init.py', 'functions.py',
    'character_service.py', 'character_bootstrap.py', 'steam_history.py',
    'peer_tracking.py', 'detection_history.py', 'online_leaderboard.py',
    'steam_observation_sync.py', 'steam_observation_export.py',
    'steam_observation_store_scope.py', 'store_observation_policy.py',
    'capture_backend.py', 'game_ocr.py', 'store_update.py',
    'startup_notification.py', 'player_tracker_members.py',
    'tracker_overlay.py', 'tracker_overlay_window.py', 'steam_game_names.py',
    'pvp_terminal_events.py', 'metrics_routes.py',
    'browser-diagnostics.js', 'jquery.js', 'chart.min.js', 'datatables.min.js',
    'character-selection.js', 'capture-speed.js', 'capture-backend.js',
    'auto-game-start.js', 'app.js', 'display-preferences.js', 'country.js',
    'usage-metrics.js', 'ui-packs.js', 'ui-i18n.js', 'translate.js',
    'tracking-notifications.js', 'tracker-presence.js', 'system-details.js',
    'store-update.js', 'steam-peers.js', 'steam-log-auto.js',
    'steam-game-launch.js', 'stats-dashboard.js', 'stats-calculations.js',
    'sound-notifications.js', 'sidebar-minimal-grace.js', 'settings-yes-no.js',
    'retention.js', 'profile-capture.js', 'preference-migration.js',
    'players.js', 'overlay-settings.js', 'online-leaderboard.js',
    'notification-region.js', 'interface-mode.js', 'information.js',
    'history.js', 'game-language.js',
))
_DIAGNOSTIC_REASONS = {
    'application': frozenset(('request_exception', 'thread_exception', 'main_exception', 'logging_error',
                              'character_recovery_failed')),
    'initialization': frozenset(('request_exception', 'thread_exception', 'main_exception', 'logging_error',
                                 'finish_failed', 'fatal_error')),
    'browser': frozenset(('uncaught', 'unhandled_rejection', 'script_load_failed')),
    'capture_wgc': frozenset(('failed', 'timeout', 'invalid_data', 'unavailable',
                              'frame_timeout', 'stale_frame', 'geometry_mismatch', 'blank_frame',
                              'invalid_capture_frame', 'invalid_border_status',
                              'worker_unavailable', 'worker_closed', 'worker_failed', 'recovered')),
    'capture_screen': frozenset(('io_error',)),
    'capture_monitor': frozenset(('failed',)),
    'capture_ocr': frozenset(('failed', 'timeout', 'invalid_data', 'unavailable')),
    'capture_ocr_confirm': frozenset(('failed', 'timeout')),
    'steam_helper': frozenset(('failed', 'timeout', 'invalid_data', 'stopped', 'unavailable')),
    'steam_log': frozenset(('failed', 'timeout')),
    'steam_log_launch': frozenset(('failed', 'timeout')),
    'steam_log_process': frozenset(('failed', 'timeout')),
    'steam_log_com': frozenset(('failed', 'timeout')),
    'steam_log_elevation': frozenset(('failed', 'timeout')),
    'steam_log_worker': frozenset(('failed', 'timeout')),
    'store_update': frozenset(('startup_failed', 'periodic_failed', 'install_failed')),
}
_DIAGNOSTIC_CATEGORIES = frozenset(('browser', 'http', 'tls', 'timeout', 'dns', 'storage', 'network', 'other'))
OBSERVATION_HTTP_REASONS = frozenset(('observation_authorization', 'game_name_authorization',
                                      'participation_changed', 'observation_conflict',
                                      'observation_consent_unavailable'))
_DIAGNOSTIC_EXCEPTIONS = frozenset((
    'OSError', 'FileNotFoundError', 'PermissionError', 'TimeoutError', 'BlockingIOError',
    'ConnectionError', 'RuntimeError', 'ValueError', 'TypeError', 'AttributeError',
    'KeyError', 'IndexError', 'ImportError', 'ModuleNotFoundError',
    'OperationalError', 'DatabaseError', 'IntegrityError', 'HTTPError',
    'URLError', 'SSLError', 'gaierror', 'error', 'Exception', 'Error',
    'SyntaxError', 'ReferenceError', 'RangeError', 'URIError', 'EvalError',
))
_DIAGNOSTIC_LOCK = threading.Lock()
_DIAGNOSTIC_RECENT = {}
_DIAGNOSTIC_REPEAT_SECONDS = 600
_DIAGNOSTIC_MAX_PER_RUN = 256
_DIAGNOSTIC_COUNT = 0


def _diagnostic_paths():
    """Choose the visible existing log, then the temporary fallback."""
    paths = []
    try:
        path, _ = selected_log()
        paths.append(Path(path))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        fallback = Path(tempfile.gettempdir()) / 'Elden Ring PvP Tracker' / 'tracker-errors.log'
        if fallback not in paths:
            paths.append(fallback)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return paths


def append_local_details(details, *, label):
    """Preserve existing local tracebacks; never send these details remotely."""
    if not isinstance(details, str) or label not in ('initialization', 'capture monitor'):
        return None
    try:
        line = f'{datetime.now().isoformat(timespec="seconds")} - {label}\n{details}\n'
        for path in _diagnostic_paths():
            try:
                if path.is_symlink():
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('a', encoding='utf-8') as stream:
                    stream.write(line)
                return path
            except (OSError, ValueError, TypeError):
                continue
    except Exception:
        pass
    return None


def _send_fixed_report(stage, category, detail, http_status=None):
    """Use the existing asynchronous Store-only reporting and consent path."""
    try:
        from application import error_reports
        remote_stage = ('capture' if stage.startswith('capture_') else
                        'steam_status' if stage.startswith('steam_') else
                        'initialization' if stage == 'initialization' else 'application')
        if http_status is None:
            error_reports.report(remote_stage, category, RuntimeError(detail))
        else:
            error_reports.report(remote_stage, category, RuntimeError(detail), http_status)
    except Exception:
        pass


def record_diagnostic(stage, reason, *, category='other', code=None, source=None,
                      line=None, exception=None, fallback=None, report=True, http_status=None,
                      remote_reason=None, helper_phase=None):
    """Record a bounded diagnostic without serializing arbitrary data.

    The remote report is independent of local file availability and uses the
    existing settings and Store-only transport.  This function must never break
    capture or another failing operation if the diagnostic path itself fails.
    """
    global _DIAGNOSTIC_COUNT
    try:
        if not isinstance(stage, str) or not isinstance(reason, str):
            return False
        if reason not in _DIAGNOSTIC_REASONS.get(stage, ()):
            return False
        if not isinstance(category, str) or category not in _DIAGNOSTIC_CATEGORIES:
            category = 'other'
        if type(code) is not int or not 0 <= code <= 0xffffffff:
            code = None
        if not isinstance(source, str) or source not in DIAGNOSTIC_SOURCES:
            source = None
        if source is None or type(line) is not int or not 1 <= line <= 100000:
            line = None
        if not isinstance(exception, str) or exception not in _DIAGNOSTIC_EXCEPTIONS:
            exception = None
        if (exception != 'HTTPError' or category != 'http' or type(http_status) is not int or
                not 100 <= http_status <= 599):
            http_status = None
        if (stage != 'application' or reason != 'logging_error' or http_status != 409 or
                not isinstance(remote_reason, str) or remote_reason not in OBSERVATION_HTTP_REASONS):
            remote_reason = None
        if stage != 'capture_wgc' or fallback not in ('screen', 'failed', 'waiting'):
            fallback = None
        if (stage != 'steam_helper' or reason != 'timeout' or
                helper_phase not in ('snapshot', 'shutdown')):
            helper_phase = None
        key = (stage, reason, category, code, source, line, exception, fallback, http_status, remote_reason, helper_phase)
        fields = [f'diagnostic={stage}:{reason}']
        if source is not None:
            fields.append(f'source={source}')
        if line is not None:
            fields.append(f'line={line}')
        if exception is not None:
            fields.append(f'exception={exception}')
        if remote_reason is not None:
            fields.append(f'remote_reason={remote_reason}')
        if code is not None:
            fields.append(f'winerror={code}')
        if fallback is not None:
            fields.append(f'fallback={fallback}')
        if helper_phase is not None:
            fields.append(f'helper_phase={helper_phase}')
        detail = ' '.join(fields)
        now = time.monotonic()
        with _DIAGNOSTIC_LOCK:
            previous = _DIAGNOSTIC_RECENT.get(key)
            if previous is not None and 0 <= now - previous < _DIAGNOSTIC_REPEAT_SECONDS:
                return False
            if _DIAGNOSTIC_COUNT >= _DIAGNOSTIC_MAX_PER_RUN:
                return False
            written = False
            for path in _diagnostic_paths():
                try:
                    if path.is_symlink():
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(f'{datetime.now().isoformat(timespec="seconds")} - {detail}\n')
                    written = True
                    break
                except (OSError, ValueError, TypeError):
                    continue
            # Reserve the bounded slot even when storage is unavailable so a
            # persistent failure cannot create unbounded reporting threads.
            _DIAGNOSTIC_COUNT += 1
            if len(_DIAGNOSTIC_RECENT) >= _DIAGNOSTIC_MAX_PER_RUN:
                _DIAGNOSTIC_RECENT.clear()
            _DIAGNOSTIC_RECENT[key] = now
        if report is True:
            _send_fixed_report(stage, category, detail, http_status)
        return written
    except Exception:
        return False


def selected_log():
    logical = data_dir() / 'tracker-errors.log'
    private_dir = _private_data_dir()
    private = private_dir / logical.name if private_dir else None
    candidate = logical
    try:
        if private:
            if private.is_file() and (not logical.exists() or os.path.samefile(logical, private)):
                candidate = private
            elif not logical.exists() and not private.exists():
                # When no log exists yet, show the package's Explorer-visible
                # destination if the active databases already live there, or
                # when Windows has not created a logical roaming folder.
                if database_path('database_user.db').parent == private.parent or not logical.parent.exists():
                    candidate = private
    except OSError:
        pass
    fallback = Path(tempfile.gettempdir()) / 'Elden Ring PvP Tracker' / logical.name
    existing = []
    for path in (candidate, fallback):
        try:
            if path.is_file() and not path.is_symlink():
                existing.append((path.stat().st_mtime, path))
        except OSError:
            pass
    return (max(existing, key=lambda item: item[0])[1], True) if existing else (candidate, False)


def open_log():
    path, available = selected_log()
    if not available:
        return False
    try:
        os.startfile(str(path))
        return True
    except OSError:
        return False


def record_ping_failure(stage, reason, code=None, progress=None, event_thread=None):
    """Append a rate-limited fixed diagnostic; never serialize exception text."""
    global _PING_LOG_COUNT, _PING_REPORT_COUNT
    if stage not in _PING_STAGES or reason not in _PING_REASONS:
        return
    if type(code) is not int or not 0 <= code <= 0xffffffff:
        code = None
    if not isinstance(progress, str) or progress not in PING_PROGRESS_STAGES:
        progress = None
    if not isinstance(event_thread, str) or event_thread not in PING_EVENT_THREAD_STATES:
        event_thread = None
    key = (stage, reason, code, progress, event_thread)
    report_key = ('report',) + key
    now = time.monotonic()
    should_report = False
    with _PING_LOG_LOCK:
        previous = _PING_LOG_RECENT.get(key)
        written = False
        if (_PING_LOG_COUNT < _PING_LOG_MAX_PER_RUN and
                (previous is None or not 0 <= now - previous < _PING_LOG_REPEAT_SECONDS)):
            detail = f' code={code}' if code is not None else ''
            if progress is not None:
                detail += f' progress={progress}'
            if event_thread is not None:
                detail += f' event_thread={event_thread}'
            line = (f'{datetime.now().isoformat(timespec="seconds")} - '
                    f'Steam ping stage={stage} reason={reason}{detail}\n')
            for path in _diagnostic_paths():
                try:
                    if path.is_symlink():
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    # Preserve existing user diagnostics regardless of size.
                    with path.open('a', encoding='utf-8') as stream:
                        stream.write(line)
                    written = True
                    break
                except (OSError, ValueError, TypeError):
                    continue
        # Keep independent quotas: a full or inaccessible disk must not
        # prevent reporting, and a failed write should remain locally retryable.
        if len(_PING_LOG_RECENT) >= 128:
            _PING_LOG_RECENT.clear()
        if written:
            _PING_LOG_COUNT += 1
            _PING_LOG_RECENT[key] = now
        previous_report = _PING_LOG_RECENT.get(report_key)
        if (reason != 'refused' and _PING_REPORT_COUNT < _PING_LOG_MAX_PER_RUN and
                (previous_report is None or not 0 <= now - previous_report < _PING_LOG_REPEAT_SECONDS)):
            _PING_REPORT_COUNT += 1
            _PING_LOG_RECENT[report_key] = now
            should_report = True
    # A user refusing elevation is an expected decision, not an error report.
    # Other fixed, rate-limited ping diagnostics can also help the site admin.
    if should_report:
        fields = [f'diagnostic=steam_ping:{reason}', f'ping_stage={stage}']
        if code is not None:
            fields.append(f'winerror={code}')
        if progress is not None:
            fields.append(f'progress={progress}')
        if event_thread is not None:
            fields.append(f'event_thread={event_thread}')
        _send_fixed_report('steam_ping', 'timeout' if reason == 'timeout' else 'other', ' '.join(fields))
