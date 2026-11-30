"""Remember a Store update request until a newer version is actually running."""
import json
import threading

from application.runtime_paths import FROZEN, data_dir
from application.version import APP_VERSION

_MARKER = 'store-update-request.json'
_LOCK = threading.Lock()


def _eligible():
    """A dev build or an unsigned package must not read a Store marker."""
    if not FROZEN:
        return False
    try:
        from winrt.windows.applicationmodel import Package
        from application.store_update import _is_store_package
        return _is_store_package(Package.current)
    except (ImportError, OSError, RuntimeError, AttributeError, TypeError, ValueError):
        return False


def _version(value):
    if not isinstance(value, str):
        return None
    parts = value.split('.')
    if len(parts) != 4 or any(not part.isascii() or not part.isdigit() or len(part) > 5 for part in parts):
        return None
    result = tuple(int(part) for part in parts)
    return result if all(part <= 65535 for part in result) else None


def _path():
    return data_dir() / _MARKER


def _read():
    try:
        path = _path()
        if path.stat().st_size > 1024:
            return None
        value = json.loads(path.read_text(encoding='utf-8'))
        return value.get('previous_version') if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def mark_requested():
    """Record the running version before requesting installation, best effort."""
    if not _eligible() or _version(APP_VERSION) is None:
        return False
    with _LOCK:
        try:
            path = _path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'previous_version': APP_VERSION}), encoding='utf-8')
            return True
        except (OSError, KeyError):
            return False


def clear_request():
    """Discard this process's request after an explicit failure or cancel."""
    if not _eligible():
        return False
    with _LOCK:
        try:
            if _read() == APP_VERSION:
                _path().unlink(missing_ok=True)
                return True
        except (OSError, KeyError):
            pass
        return False


def _notice():
    previous = _version(_read())
    current = _version(APP_VERSION)
    if previous is not None and current is not None and current > previous:
        return {'version': APP_VERSION}
    return None


def get_notice():
    """Return a notice without consuming it before a browser can display it."""
    if not _eligible():
        return None
    with _LOCK:
        return _notice()


def acknowledge(version):
    """Consume a shown notice only for the current, confirmed version."""
    if not _eligible():
        return False
    with _LOCK:
        notice = _notice()
        if not notice or version != notice['version']:
            return False
        try:
            _path().unlink()
            return True
        except (OSError, KeyError):
            return False
