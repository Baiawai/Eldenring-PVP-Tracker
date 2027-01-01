"""Automatic WGC capture with a safe fallback. No game memory or files are accessed."""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import logging
import os
import sys
import time

from application import capture_display, error_log

logger = logging.getLogger(__name__)

# A game's loading transition can briefly produce an entirely black frame.
# Keep trying WGC briefly before abandoning its worker for the normal cooldown.
_BLANK_FRAME_GRACE_SECONDS = 1.0
_RECOVERY_DELAYS = (2, 5, 15, 30)
# A static window can stop producing new compositor frames. Never keep
# waiting indefinitely for a silent process, even on a static screen.
_MAX_QUIET_SECONDS = 15.0


def _blank_frame(image):
    return max(high for low, high in image.getextrema()) <= 2


def _client_box(image, display, client):
    """Translate physical client coordinates into the monitor capture."""
    x, y = display['x'], display['y']
    left, top, right, bottom = client
    if (0 <= left - x < right - x <= image.width and
            0 <= top - y < bottom - y <= image.height):
        return left - x, top - y, right - x, bottom - y
    return None


def _failure_reason(error):
    """Use fixed labels; capture exceptions can contain private paths."""
    detail = error.args[0] if error.args and isinstance(error.args[0], str) else ''
    known = {
        'capture_frame_timeout': 'frame_timeout',
        'stale_capture_frame': 'stale_frame',
        'geometry_mismatch': 'geometry_mismatch',
        'blank_frame': 'blank_frame',
        'invalid_capture_frame': 'invalid_capture_frame',
        'invalid_border_status': 'invalid_border_status',
        'capture_worker_unavailable': 'worker_unavailable',
        'capture_worker_closed': 'worker_closed',
        'capture_worker_failed': 'worker_failed',
    }
    if detail in known:
        return known[detail]
    if isinstance(error, TimeoutError):
        return 'timeout'
    if isinstance(error, ValueError):
        return 'invalid_data'
    if isinstance(error, ImportError):
        return 'unavailable'
    return 'failed'


class _WindowsVersionInfo(ctypes.Structure):
    # RTL_OSVERSIONINFOEXW. Product type separates client from server builds.
    _fields_ = [('size', wintypes.DWORD), ('major', wintypes.DWORD),
                ('minor', wintypes.DWORD), ('build', wintypes.DWORD),
                ('platform', wintypes.DWORD), ('service_pack', wintypes.WCHAR * 128),
                ('service_pack_major', wintypes.WORD), ('service_pack_minor', wintypes.WORD),
                ('suite_mask', wintypes.WORD), ('product_type', wintypes.BYTE),
                ('reserved', wintypes.BYTE)]


def _windows_version_info():
    """Query the actual OS version without a shell or compatibility manifest."""
    info = _WindowsVersionInfo()
    info.size = ctypes.sizeof(info)
    get_version = ctypes.WinDLL('ntdll').RtlGetVersion
    get_version.argtypes = [ctypes.POINTER(_WindowsVersionInfo)]
    get_version.restype = ctypes.c_long
    if get_version(ctypes.byref(info)) != 0:
        raise OSError('Windows version unavailable')
    return info.major, info.minor, info.build, info.product_type


def _wgc_disabled_by_windows_version():
    """Disable WGC on Windows 10 and when Windows cannot report its version."""
    if sys.platform != 'win32':
        return False
    try:
        major, minor, build, product_type = _windows_version_info()
        if (any(type(value) is not int or value < 0 for value in (major, minor, build, product_type)) or
                not major or not build or product_type not in (1, 2, 3)):
            raise ValueError('Invalid Windows version')
        return product_type == 1 and (major, minor) == (10, 0) and build < 22000
    except (AttributeError, OSError, TypeError, ValueError):
        # If Windows cannot report its version, prefer the existing screen
        # capture to accidentally starting WGC with a permanent border.
        return True


def load(database=None):
    """Ignore the retired database preference; retain the emergency process override."""
    if _wgc_disabled_by_windows_version() or os.environ.get('ELDEN_TRACKER_CAPTURE_BACKEND') == 'screen':
        return 'screen'
    return 'auto'


@dataclass(frozen=True)
class CapturedFrame:
    image: object
    geometry: list
    backend: str


class CaptureSession:
    """Use fresh window frames; desktop fallback is strictly foreground-only."""
    def __init__(self, mode='auto', worker_factory=None, clock=time.monotonic):
        from application.wgc_capture import WindowCaptureWorker
        # Enforce the policy even for callers that request auto directly,
        # independently of the retired saved capture preference.
        self._wgc_disabled_by_os = _wgc_disabled_by_windows_version()
        self.mode = 'screen' if self._wgc_disabled_by_os else mode
        self._factory = worker_factory or WindowCaptureWorker
        self._clock = clock
        self._worker = None
        self._key = None
        self._retry_at = 0.0
        self._retry_key = None
        self._retry_index = 0
        self._overlay_owner = None
        self._screen_failure_since = None
        self._screen_failure_reported = False
        self._wgc_failed = False
        self._worker_ready = False
        self._screen_signature = self._unchanged_since = None
        self._blank_since = None
        self.status = {'backend': 'waiting', 'reason': ''}

    def close(self):
        self._wgc_failed = False
        self._key = None
        self._close_worker()

    def _close_worker(self):
        worker = self._worker
        self._worker = None
        self._worker_ready = False
        self._screen_signature = self._unchanged_since = None
        self._blank_since = None
        if worker is not None:
            try:
                worker.close()
            except Exception:
                logger.exception('Unable to close capture helper')

    def _failed(self, error):
        diagnostic = _failure_reason(error)
        # A previously healthy reader that diverges from a moving game
        # gets a fresh session on the next pass. Failed starts back off.
        restart = self._worker_ready and diagnostic in ('frame_timeout', 'blank_frame')
        self._close_worker()
        if restart:
            self._retry_at = 0
        else:
            self._retry_at = self._clock() + _RECOVERY_DELAYS[self._retry_index]
            self._retry_index = min(self._retry_index + 1, len(_RECOVERY_DELAYS) - 1)
        self._wgc_failed = True
        fallback = ('screen' if self.status['backend'] == 'screen' else
                    'failed' if self.status['reason'] in ('screen_unavailable', 'screen_blank') else 'waiting')
        if fallback != 'failed' and self.status['reason'] != 'window_changed':
            self.status['reason'] = 'wgc_unavailable'
        logger.warning('Window capture unavailable (%s), fallback=%s', diagnostic, fallback)
        error_log.record_diagnostic('capture_wgc', diagnostic,
                                    category='timeout' if diagnostic in ('timeout', 'frame_timeout', 'stale_frame') else 'other',
                                    code=getattr(error, 'winerror', None), fallback=fallback)

    def _observe_screen(self, image, display):
        # Compare only the verified foreground game's area. No screenshot is
        # kept between calls, and no desktop capture is requested for this.
        box = _client_box(image, display, self._key[2])
        client = image if box is None or box == (0, 0, *image.size) else image.crop(box)
        blank = _blank_frame(client)
        if box is not None and self._worker_ready:
            signature = hash(client.resize((64, 36), resample=0).tobytes())
            now = self._clock()
            if self._screen_signature != signature or self._unchanged_since is None or now < self._unchanged_since:
                self._unchanged_since = now
            self._screen_signature = signature
        else:
            self._screen_signature = self._unchanged_since = None
        return blank

    def capture(self, hwnd, display, overlay_blocked=False):
        wgc_error = None
        state = capture_display.window_state(hwnd)
        overlay_blocked = overlay_blocked or bool(state and capture_display.overlay_blocks(hwnd))
        owner = (hwnd, state['pid']) if state else None
        if overlay_blocked:
            self._overlay_owner = owner
        elif self._overlay_owner and self._overlay_owner == owner and not capture_display.foreground_game(hwnd):
            # Steam's cursor heuristics are meaningful only in the foreground.
            # If it was open before Alt-Tab, wait for a verified return to game.
            overlay_blocked = True
        else:
            self._overlay_owner = None
        if overlay_blocked or state is None:
            self.close()
            self._screen_failure_since = None
            self._screen_failure_reported = False
            self.status = {'backend': 'waiting', 'reason': 'overlay' if overlay_blocked else 'window_unavailable'}
            return None
        key = (hwnd, state['pid'], tuple(state['client']))
        if self._retry_key != key:
            self._retry_key = key
            self._retry_at = self._retry_index = 0
        if self._key != key:
            self.close()
            self._key = key
        if self.mode == 'auto' and not self._wgc_disabled_by_os and self._clock() >= self._retry_at:
            try:
                if self._worker is None:
                    self._worker = self._factory(hwnd, state['pid'])
                image = self._worker.frame()
                if image is not None:
                    after = capture_display.window_state(hwnd)
                    if (after is None or after['pid'] != state['pid'] or after['client'] != state['client'] or
                            capture_display.overlay_blocks(hwnd)):
                        self.close()
                        self.status = {'backend': 'waiting', 'reason': 'window_changed'}
                        return None
                    expected = (state['client'][2] - state['client'][0], state['client'][3] - state['client'][1])
                    if image.size != expected:
                        raise OSError('geometry_mismatch')
                    # A solid black frame is not a usable source for OCR.
                    if _blank_frame(image):
                        now = self._clock()
                        if self._blank_since is None or now < self._blank_since:
                            self._blank_since = now
                        elif now - self._blank_since >= _BLANK_FRAME_GRACE_SECONDS:
                            wgc_error = OSError('blank_frame')
                        # The normal foreground-only fallback remains available
                        # immediately; never send the black WGC frame to OCR.
                        self.status = {'backend': 'waiting', 'reason': 'no_frame'}
                    else:
                        self._worker_ready = True
                        self._screen_signature = self._unchanged_since = None
                        self._blank_since = None
                        self._retry_at = self._retry_index = 0
                        self.status = {'backend': 'wgc', 'reason': ''}
                        if self._wgc_failed:
                            # Recovery is useful locally but must not create an
                            # additional error report for the administrator.
                            error_log.record_diagnostic('capture_wgc', 'recovered', report=False)
                            self._wgc_failed = False
                        self._screen_failure_since = None
                        self._screen_failure_reported = False
                        return CapturedFrame(image, ['wgc', hwnd, state['pid'], *state['client']], 'wgc')
            except (OSError, RuntimeError, ValueError, ImportError) as error:
                # The window can go away while the worker is waiting. Discard
                # the old session before attempting any desktop fallback.
                if capture_display.window_state(hwnd) != state or capture_display.overlay_blocks(hwnd):
                    self.close()
                    self.status = {'backend': 'waiting', 'reason': 'window_changed'}
                    return None
                wgc_error = error
        # Recheck foreground immediately before and after desktop capture.
        # A failed WGC session must never turn the user's browser into game OCR.
        frame = self._capture_fallback(hwnd, display)
        if self.status['reason'] == 'screen_blank' and self._blank_since is not None:
            # Two independent black views agree. Keep the live WGC stream
            # through the fade and start the mismatch timer only on divergence.
            self._blank_since = None
            if wgc_error is not None and _failure_reason(wgc_error) == 'blank_frame':
                return None
        if wgc_error is not None:
            if _failure_reason(wgc_error) == 'frame_timeout' and self._unchanged_since is not None:
                quiet = self._clock() - self._unchanged_since
                if _BLANK_FRAME_GRACE_SECONDS <= quiet < _MAX_QUIET_SECONDS:
                    # The pending request is still armed for the first new
                    # frame. Closing it here loses that frame on resume.
                    return frame
            self._failed(wgc_error)
        return frame

    def _capture_fallback(self, hwnd, display):
        reason = 'wgc_unavailable' if self._wgc_failed else ''
        if self._blank_since is not None:
            reason = 'no_frame'
        if display and capture_display.foreground_game(hwnd):
            try:
                image = capture_display.capture(display)
            except OSError as error:
                self._screen_signature = self._unchanged_since = None
                now = self._clock()
                if self._screen_failure_since is None:
                    self._screen_failure_since = now
                elif not self._screen_failure_reported and now - self._screen_failure_since >= 30:
                    # Brief desktop-capture failures occur during UAC prompts.
                    # Report only a persistent failure; the shared writer also
                    # bounds repeated reports during an extended outage.
                    self._screen_failure_reported = True
                    error_log.record_diagnostic('capture_screen', 'io_error',
                                                code=getattr(error, 'winerror', None))
                self.status = {'backend': 'waiting', 'reason': 'screen_unavailable'}
                return None
            self._screen_failure_since = None
            self._screen_failure_reported = False
            if not capture_display.foreground_game(hwnd):
                self._screen_signature = self._unchanged_since = None
                self.status = {'backend': 'waiting', 'reason': 'window_changed'}
                return None
            # Even before the worker times out, a black desktop fallback
            # supplies no OCR pixels. The foreground game is still visible.
            if self.mode == 'auto' and self._observe_screen(image, display):
                self.status = {'backend': 'waiting', 'reason': 'screen_blank'}
                return None
            self.status = {'backend': 'screen', 'reason': reason}
            return CapturedFrame(image, capture_display.game_geometry(display), 'screen')
        self._screen_failure_since = None
        self._screen_failure_reported = False
        self._screen_signature = self._unchanged_since = None
        self.status = {'backend': 'waiting', 'reason': reason or 'no_frame'}
        return None
