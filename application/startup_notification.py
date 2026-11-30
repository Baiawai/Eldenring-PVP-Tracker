"""Best-effort native startup notification, independent of tracker data."""
import ctypes
import json
import logging
import socket
import sys
import threading
from pathlib import Path

from application.browser_language import browser_language

_LOGGER = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parent.parent


def _windows_language():
    """The browser language is not available until its first request."""
    try:
        buffer = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buffer, len(buffer)):
            return browser_language([(buffer.value, 1)])
    except (AttributeError, OSError, ValueError):
        pass
    return 'eng'


def _startup_text(language=None):
    language = language or _windows_language()
    fallback = ('Le tracker démarre. L’interface va bientôt s’ouvrir.' if language == 'fra'
                else 'The tracker is starting. The interface will open shortly.')
    try:
        with (_ROOT / 'application' / 'locales' / 'ui_packs.json').open(encoding='utf-8') as stream:
            text = json.load(stream).get(language, {}).get('modern', {}).get('startup_initializing')
        return text if isinstance(text, str) and text else fallback
    except (OSError, ValueError, TypeError, AttributeError):
        return fallback


def _server_listening(port=5000):
    # Skip the notification when a tracker is already running. This early
    # check does not replace the regular single-instance check at startup.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(0.2)
            return connection.connect_ex(('127.0.0.1', port)) == 0
    except OSError:
        return True


class StartupNotification:
    """A detached, cancellable notification. Never waits for Explorer or UI."""
    def __init__(self):
        self._closed = threading.Event()

    def close(self):
        """Request removal even if the notification window is not ready yet."""
        self._closed.set()

    def _run(self):
        icon = None
        try:
            if self._closed.is_set():
                return
            # Delayed imports keep failures in the optional Windows UI from
            # preventing the web server or the actual tracker from starting.
            import pystray
            from PIL import Image
            with Image.open(_ROOT / 'static' / 'tracker-eye-ornament.ico') as source:
                image = source.copy()
            icon = pystray.Icon('EldenRingTrackerStartup', image, 'Elden PVP Tracker')
            closed = self._closed

            def setup(tray):
                # pystray invokes this only after its Windows message loop is
                # ready; an earlier close therefore cannot strand the loop.
                try:
                    if not closed.is_set():
                        tray.visible = True
                        if not closed.is_set():
                            tray.notify(_startup_text(), 'Elden PVP Tracker')
                    closed.wait()
                except Exception:
                    _LOGGER.debug('Unable to show startup notification', exc_info=True)
                finally:
                    try:
                        if tray.visible:
                            tray.remove_notification()
                    except Exception:
                        pass
                    try:
                        # This is pystray's own setup thread, so stop() does
                        # not wait for or join this same thread.
                        tray.stop()
                    except Exception:
                        _LOGGER.debug('Unable to close startup notification', exc_info=True)

            # Both pystray threads inherit daemon=True from this worker.
            icon.run_detached(setup=setup)
        except Exception:
            _LOGGER.debug('Unable to start native startup notification', exc_info=True)
            if icon is not None:
                try:
                    icon.stop()
                except Exception:
                    pass


def start_if_needed(argv=None):
    """Start once for a normal launch; never import or mutate tracker data."""
    args = sys.argv if argv is None else argv
    if (sys.platform != 'win32' or any(str(arg).startswith('--') for arg in args[1:])
            or _server_listening()):
        return None
    notice = StartupNotification()
    try:
        threading.Thread(target=notice._run, name='startup-notification', daemon=True).start()
    except (OSError, RuntimeError):
        return None
    return notice
