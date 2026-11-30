"""Windows restart registration and update-specific shutdown handling."""
import ctypes
import logging
import threading

_LOGGER = logging.getLogger(__name__)

# Only opt in to restarts caused by application updates, not crashes, hangs,
# or OS restarts. Windows may decline to restart a process younger than 60s.
_RESTART_FLAGS = 1 | 2 | 8
_WM_CLOSE = 0x0010
_WM_QUERYENDSESSION = 0x0011
_WM_ENDSESSION = 0x0016


def register():
    """Ask Windows to restart this packaged desktop process after an update."""
    try:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        function = kernel.RegisterApplicationRestart
        function.argtypes = (ctypes.c_wchar_p, ctypes.c_ulong)
        function.restype = ctypes.c_long
        result = function(None, _RESTART_FLAGS)
        if result != 0:
            _LOGGER.warning('Windows restart registration failed (HRESULT 0x%08X)', result & 0xffffffff)
            return False
        return True
    except (AttributeError, OSError):
        _LOGGER.warning('Windows restart registration is unavailable')
        return False


def unregister():
    """Do not retain the request if the update is canceled or ends in-process."""
    try:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        function = kernel.UnregisterApplicationRestart
        function.argtypes = ()
        function.restype = ctypes.c_long
        result = function()
        if result != 0:
            _LOGGER.warning('Windows restart unregistration failed (HRESULT 0x%08X)', result & 0xffffffff)
    except (AttributeError, OSError):
        _LOGGER.warning('Windows restart unregistration is unavailable')


def install_shutdown_handlers(icon, update_active, shutdown):
    """Let Windows close the process during an update, without blocking WndProc.

    pystray's Win32 dispatcher otherwise returns zero for an unhandled
    WM_QUERYENDSESSION, which rejects the shutdown request. Restrict these
    handlers to the already-stopped, explicitly requested Store operation.
    """
    handlers = getattr(icon, '_message_handlers', None)
    if not isinstance(handlers, dict):
        return False
    previous = {message: handlers.get(message) for message in
                (_WM_QUERYENDSESSION, _WM_ENDSESSION, _WM_CLOSE)}
    scheduled = threading.Event()

    def fallback(message, wparam, lparam):
        callback = previous[message]
        return callback(wparam, lparam) if callback else 0

    def query(wparam, lparam):
        return 1 if update_active() else fallback(_WM_QUERYENDSESSION, wparam, lparam)

    def schedule():
        if not scheduled.is_set():
            scheduled.set()
            threading.Thread(target=shutdown, name='store-update-shutdown', daemon=True).start()

    def end_session(wparam, lparam):
        if update_active() and wparam:
            schedule()
            return 0
        return fallback(_WM_ENDSESSION, wparam, lparam)

    def close(wparam, lparam):
        if update_active():
            schedule()
            return 0
        return fallback(_WM_CLOSE, wparam, lparam)

    handlers[_WM_QUERYENDSESSION] = query
    handlers[_WM_ENDSESSION] = end_session
    handlers[_WM_CLOSE] = close
    return True
