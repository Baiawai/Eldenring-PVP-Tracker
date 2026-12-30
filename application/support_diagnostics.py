"""Read-only local support reports with no client-supplied file paths."""
from __future__ import annotations

import re

from flask import Response

from application import character_service, error_log, runtime_paths
from application.version import APP_VERSION

_TAIL_BYTES = 64 * 1024
_MAX_ENTRIES = 25
_DATE = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}'
_LINE = re.compile(r'^(' + _DATE + r') - ([^\r\n]{1,500})$')
_NUMBER = re.compile(r'^[0-9]{1,10}$')
_FIELDS = frozenset(('source', 'line', 'exception', 'winerror', 'fallback', 'remote_reason', 'helper_phase'))
_STATES = frozenset(('loading', 'ready', 'account_selection_required', 'no_save',
                     'copy_error', 'unsupported_save', 'error', 'stale_snapshot'))
_CHARACTER_STAGES = frozenset(('accounts', 'snapshot', 'read_save', 'parse_save', 'profile', 'status'))
_CHARACTER_REASONS = frozenset(('source_unavailable', 'invalid_destination', 'unsupported_entry',
                                'invalid_account', 'copy_unavailable', 'no_save',
                                'account_selection_required', 'account_unavailable',
                                'source_changed', 'copy_verification_failed', 'unsupported_save',
                                'database_error', 'os_error', 'profile_error', 'value_error',
                                'unavailable', 'other'))


def _safe_integer(value, minimum, maximum):
    return bool(_NUMBER.fullmatch(value) and minimum <= int(value) <= maximum)


def _safe_diagnostic(detail):
    """Accept only exact records made from the application's fixed vocabularies."""
    tokens = detail.split(' ')
    if not tokens or any(not token or token.count('=') != 1 for token in tokens):
        return False
    pairs = [token.split('=', 1) for token in tokens]
    if len({key for key, _ in pairs}) != len(pairs):
        return False
    values = dict(pairs)
    if pairs[0][0] == 'diagnostic':
        if set(values) - (_FIELDS | {'diagnostic'}):
            return False
        parts = values['diagnostic'].split(':')
        if len(parts) != 2 or parts[1] not in error_log._DIAGNOSTIC_REASONS.get(parts[0], ()):
            return False
        if 'source' in values and values['source'] not in error_log.DIAGNOSTIC_SOURCES:
            return False
        if 'line' in values and ('source' not in values or not _safe_integer(values['line'], 1, 100000)):
            return False
        if 'exception' in values and values['exception'] not in error_log._DIAGNOSTIC_EXCEPTIONS:
            return False
        if 'remote_reason' in values and (parts != ['application', 'logging_error'] or
                values.get('exception') != 'HTTPError' or values['remote_reason'] not in error_log.OBSERVATION_HTTP_REASONS):
            return False
        if 'winerror' in values and not _safe_integer(values['winerror'], 0, 0xffffffff):
            return False
        if 'fallback' in values and (parts[0] != 'capture_wgc' or values['fallback'] not in ('screen', 'failed', 'waiting')):
            return False
        if 'helper_phase' in values and (parts != ['steam_helper', 'timeout'] or
                values['helper_phase'] not in ('snapshot', 'shutdown')):
            return False
        return True
    if pairs[0][0] == 'stage' and set(values) <= {'stage', 'reason', 'sqlite_code'}:
        return (values.get('stage') in character_service._SELECTION_DIAGNOSTIC_STAGES and
                (values.get('reason') in character_service._SELECTION_DIAGNOSTIC_REASONS or
                 values.get('reason') in ('sqlite', 'other')) and
                ('sqlite_code' not in values or (values.get('reason') == 'sqlite' and
                 _safe_integer(values['sqlite_code'], 0, 0x7fffffff))))
    return False


def _safe_log_line(line):
    match = _LINE.fullmatch(line)
    if not match:
        return None
    timestamp, detail = match.groups()
    if detail.startswith('character selection '):
        fields = detail[len('character selection '):]
        return line if _safe_diagnostic(fields) else None
    if detail.startswith('Steam ping '):
        tokens = detail[len('Steam ping '):].split(' ')
        if any(not token or token.count('=') != 1 for token in tokens):
            return None
        pairs = [token.split('=', 1) for token in tokens]
        values = dict(pairs)
        if (len(values) != len(pairs) or set(values) - {'stage', 'reason', 'code', 'progress', 'event_thread'} or
                values.get('stage') not in error_log._PING_STAGES or
                values.get('reason') not in error_log._PING_REASONS or
                ('code' in values and not _safe_integer(values['code'], 0, 0xffffffff)) or
                ('progress' in values and values['progress'] not in error_log.PING_PROGRESS_STAGES) or
                ('event_thread' in values and values['event_thread'] not in error_log.PING_EVENT_THREAD_STATES)):
            return None
        return line
    return line if _safe_diagnostic(detail) else None


def _log_tail():
    """Read a bounded suffix of the selected tracker log without creating it."""
    try:
        path, available = error_log.selected_log()
        if not available:
            # selected_log() also returns False when a candidate cannot be
            # stat'ed, so this does not prove that no log exists.
            return 'missing_or_unavailable', '', False
        if path.is_symlink():
            return 'unavailable', '', False
        with path.open('rb') as stream:
            stream.seek(0, 2)
            size = stream.tell()
            offset = max(0, size - _TAIL_BYTES)
            stream.seek(offset)
            content = stream.read(_TAIL_BYTES)
        return 'available', content.decode('utf-8', errors='replace'), bool(offset)
    except (OSError, ValueError, TypeError, KeyError):
        return 'unavailable', '', False


def _response(body):
    response = Response(body, content_type='text/plain; charset=utf-8')
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def register_routes(app, service):
    """Register reports behind the application's existing local session guard."""
    @app.get('/diagnostics/characters')
    def support_characters():
        try:
            status = service.diagnostic_status()
            state = status.get('state')
            state = state if state in _STATES else 'unavailable'
            def label(key, allowed):
                value = status.get(key)
                return value if isinstance(value, str) and value in allowed else 'none'
            reason, stage = label('reason', _CHARACTER_REASONS), label('stage', _CHARACTER_STAGES)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            state, reason, stage = 'unavailable', 'none', 'none'
        build = 'store' if runtime_paths.STORE_BUILD else 'development' if not runtime_paths.FROZEN else 'packaged'
        return _response(f'Elden Ring PvP Tracker\nversion={APP_VERSION}\nbuild={build}\n'
                         f'character_state={state}\ncharacter_stage={stage}\ncharacter_reason={reason}\n')

    @app.get('/diagnostics/log')
    def support_log():
        state, content, truncated = _log_tail()
        if truncated:
            # A suffix can start midway through an unrecognized line.
            content = content.partition('\n')[2]
        lines = [safe for line in content.splitlines() if (safe := _safe_log_line(line)) is not None]
        omitted = max(0, len(lines) - _MAX_ENTRIES)
        header = ('Elden Ring PvP Tracker - shareable diagnostic entries\n'
                  f'version={APP_VERSION}\nlog={state}\n'
                  f'tail_truncated={str(truncated).lower()}\n'
                  f'older_valid_entries_omitted={omitted}\n'
                  'Only recognized diagnostic entries are shown; other log content is omitted.\n')
        return _response(header + ('\n'.join(lines[-_MAX_ENTRIES:]) + '\n' if lines else ''))

    @app.get('/diagnostics/log/raw')
    def support_log_raw():
        state, content, truncated = _log_tail()
        header = ('Elden Ring PvP Tracker - local raw log\n'
                  'WARNING: This log may contain personal information, file paths and other private data. '
                  'Review it before sharing.\n'
                  f'log={state}\ntail_truncated={str(truncated).lower()}\n\n')
        return _response(header + content)
