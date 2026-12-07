"""Automatic WGC capture with a safe fallback. No game memory or files are accessed."""
from dataclasses import dataclass
import logging
import os
import time

from application import capture_display, error_log

logger = logging.getLogger(__name__)


def _failure_reason(error):
    """Use fixed labels; capture exceptions can contain private paths."""
    if isinstance(error, TimeoutError):
        return 'timeout'
    detail = error.args[0] if error.args and isinstance(error.args[0], str) else ''
    if detail in ('capture_frame_timeout', 'stale_capture_frame'):
        return 'timeout'
    if detail in ('geometry_mismatch', 'blank_frame', 'invalid_capture_frame', 'invalid_border_status') or isinstance(error, ValueError):
        return 'invalid_data'
    if detail in ('capture_worker_unavailable', 'capture_worker_closed') or isinstance(error, ImportError):
        return 'unavailable'
    return 'failed'


def load(database=None):
    """Ignore the retired database preference; retain the emergency process override."""
    if os.environ.get('ELDEN_TRACKER_CAPTURE_BACKEND') == 'screen':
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
        self.mode = mode
        self._factory = worker_factory or WindowCaptureWorker
        self._clock = clock
        self._worker = None
        self._key = None
        self._retry_at = 0.0
        self._overlay_owner = None
        self._screen_failure_since = None
        self._screen_failure_reported = False
        self.status = {'backend': 'waiting', 'reason': ''}

    def close(self):
        worker = self._worker
        self._worker = None
        self._key = None
        if worker is not None:
            try:
                worker.close()
            except Exception:
                logger.exception('Unable to close capture helper')

    def _failed(self, reason, error):
        self.close()
        self._retry_at = self._clock() + 30
        self.status = {'backend': 'waiting', 'reason': reason}
        logger.warning('Window capture unavailable (%s); foreground screen fallback enabled', reason)
        diagnostic = _failure_reason(error)
        error_log.record_diagnostic('capture_wgc', diagnostic,
                                    category='timeout' if diagnostic == 'timeout' else 'other',
                                    code=getattr(error, 'winerror', None))

    def capture(self, hwnd, display, overlay_blocked=False):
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
        if self._key != key:
            self.close()
            self._key = key
        if self.mode == 'auto' and self._clock() >= self._retry_at:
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
                    if max(high for low, high in image.getextrema()) <= 2:
                        raise OSError('blank_frame')
                    self.status = {'backend': 'wgc', 'reason': ''}
                    self._screen_failure_since = None
                    self._screen_failure_reported = False
                    return CapturedFrame(image, ['wgc', hwnd, state['pid'], *state['client']], 'wgc')
            except (OSError, RuntimeError, ValueError, ImportError) as error:
                self._failed('wgc_unavailable', error)
        # Recheck foreground immediately before and after desktop capture.
        # A failed WGC session must never turn the user's browser into game OCR.
        if display and capture_display.foreground_game(hwnd):
            try:
                image = capture_display.capture(display)
            except OSError as error:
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
                self.status = {'backend': 'waiting', 'reason': 'window_changed'}
                return None
            reason = self.status['reason'] if self.mode == 'auto' else ''
            self.status = {'backend': 'screen', 'reason': reason}
            return CapturedFrame(image, capture_display.game_geometry(display), 'screen')
        self._screen_failure_since = None
        self._screen_failure_reported = False
        self.status = {'backend': 'waiting', 'reason': self.status['reason'] or 'no_frame'}
        return None
