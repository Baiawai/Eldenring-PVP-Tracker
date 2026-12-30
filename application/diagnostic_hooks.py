"""Capture unexpected application failures without serializing runtime data.

Only fixed event names and allowlisted source metadata are sent to the shared
diagnostic writer. Request contents, exception messages and log arguments are
never copied into the new diagnostics.
"""
import logging
import os
import sys
import threading
from urllib.error import HTTPError


_local = threading.local()
_handler = None
_previous_sys_hook = None
_previous_thread_hook = None
_already_reported = None
_app_logger_names = set()


def _trace_source(tb):
    """Use the last allowlisted application frame, never a full file path."""
    try:
        from application.error_log import DIAGNOSTIC_SOURCES
    except (ImportError, AttributeError):
        return None, None
    source, line = None, None
    while tb is not None:
        name = os.path.basename(tb.tb_frame.f_code.co_filename)
        if name in DIAGNOSTIC_SOURCES:
            source, line = name, tb.tb_lineno
        tb = tb.tb_next
    return source, line


def _emit(reason, *, stage='application', category='other', exc_type=None, tb=None,
          source=None, line=None, report=True, http_status=None, remote_reason=None):
    """A failure in diagnostics must never cause a second application error."""
    if getattr(_local, 'recording', False):
        return
    _local.recording = True
    try:
        from application.error_log import record_diagnostic
        if tb is not None:
            trace_source, trace_line = _trace_source(tb)
            if trace_source is not None:
                source, line = trace_source, trace_line
        exception = getattr(exc_type, '__name__', None) if exc_type is not None else None
        fields = {'category': category, 'source': source, 'line': line,
                  'exception': exception, 'report': report}
        if http_status is not None:
            fields['http_status'] = http_status
        if remote_reason is not None:
            fields['remote_reason'] = remote_reason
        record_diagnostic(stage, reason, **fields)
    except Exception:
        # Reporting may itself fail because storage is unavailable or Python is
        # shutting down. Avoid recursion through logging or the exception hook.
        pass
    finally:
        _local.recording = False


def report_request_exception(sender, exception, **extra):
    """Flask signal for an unhandled request failure; ignore request contents."""
    _emit('request_exception', exc_type=type(exception), tb=exception.__traceback__)


def report_exception(stage, reason, exception, *, category='other', report=True):
    """Record an explicitly handled exception without copying its message."""
    _emit(reason, stage=stage, category=category, exc_type=type(exception),
          tb=exception.__traceback__, report=report)


def report_recovery_exception(exception):
    """Record why the interrupted-match recovery gate remains closed."""
    _emit('character_recovery_failed', category='storage', exc_type=type(exception),
          tb=exception.__traceback__)


def mark_already_reported(exception):
    """Avoid re-reporting a fatal startup exception handled by first_run."""
    global _already_reported
    _already_reported = exception


class DiagnosticLogHandler(logging.Handler):
    """Record ERROR-level app log sites, not free-form log messages."""
    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, record):
        if not (record.name.startswith('application.') or record.name in _app_logger_names):
            return
        if getattr(record, 'tracker_diagnostic_handled', False):
            return
        # Flask emits this record after its exception signal, which has already
        # recorded it. The capture monitor likewise has its existing explicit
        # local and remote error report.
        if record.name in _app_logger_names and record.funcName == 'log_exception':
            return
        if (os.path.basename(record.pathname) == 'functions.py' and
                record.funcName == '_run_monitor' and record.msg == 'Capture monitor failed: %s'):
            return
        exc_type = record.exc_info[0] if record.exc_info else None
        exception = record.exc_info[1] if record.exc_info else None
        tb = record.exc_info[2] if record.exc_info else None
        status = exception.code if isinstance(exception, HTTPError) else None
        if type(status) is not int or not 100 <= status <= 599:
            status = None
        remote_reason = getattr(exception, 'tracker_observation_reason', None) if status == 409 else None
        _emit('logging_error', exc_type=exc_type, tb=tb,
              source=os.path.basename(record.pathname), line=record.lineno,
              category='http' if status is not None else 'other', http_status=status,
              remote_reason=remote_reason)


def register_flask_logger(name):
    if isinstance(name, str) and name:
        _app_logger_names.add(name)


def _sys_exception_hook(exc_type, exc_value, tb):
    if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)) and exc_value is not _already_reported:
        _emit('main_exception', exc_type=exc_type, tb=tb)
    if _previous_sys_hook:
        _previous_sys_hook(exc_type, exc_value, tb)


def _thread_exception_hook(args):
    if not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
        # A failed report worker must not spawn an endless chain of reports.
        name = getattr(args.thread, 'name', '')
        _emit('thread_exception', exc_type=args.exc_type, tb=args.exc_traceback,
              report=name not in ('error-reports', 'queue-error-report'))
    if _previous_thread_hook:
        _previous_thread_hook(args)


def install():
    """Install once in the actual tracker process, not helper processes."""
    global _handler, _previous_sys_hook, _previous_thread_hook
    if _handler is not None:
        return
    _handler = DiagnosticLogHandler()
    logging.getLogger().addHandler(_handler)
    _previous_sys_hook, sys.excepthook = sys.excepthook, _sys_exception_hook
    _previous_thread_hook, threading.excepthook = threading.excepthook, _thread_exception_hook
