"""Independent, bounded observation of the game's central death banner."""
import logging
import threading
import time

import cv2
import numpy as np

from application import ocr_runner
from application.locale_catalog import _normalize_with_offsets, messages, recognize

logger = logging.getLogger(__name__)

# Distinct from the timestamp used to identify a real, scored PvP combat.
WAITING_DEFENSE = ('defense-waiting',)


class ConfirmedBanner(str):
    """The same frame was recognized after two distinct image transforms."""


def death_banner_matches(text, language):
    """Require the entire catalogued banner on one line, not incidental prose."""
    for line in (text or '').splitlines():
        normalized, _ = _normalize_with_offsets(line)
        # Tesseract can confuse the final capital I in the Italian word SEI
        # with L. Require the complete remaining banner and no extra words.
        # This is an OCR variant of the catalog entry, not a new game text.
        if language == 'itait' and normalized.strip() == 'sel morto':
            expected, _ = _normalize_with_offsets(messages().get(language, {}).get('game:331305', ''))
            if expected.strip() == 'sei morto':
                return True
        for item in recognize(line, language):
            if item.get('id') != 'game:331305':
                continue
            left, right = item['span']
            if not any(char.isalnum() for char in normalized[:left] + normalized[right:]):
                return True
    return False


def central_crop(frame):
    """Use the original whole game frame, independently of notification bounds."""
    width, height = frame.size
    if width < 10 or height < 10:
        raise ValueError('invalid game frame')
    return frame.crop((int(width * .08), int(height * .32),
                       int(width * .92), int(height * .68)))


def game_frame_for_death(captured_frame, display, window_state):
    """For desktop fallback, resolve the game client within that monitor."""
    image = captured_frame.image
    if captured_frame.backend == 'wgc':
        return image
    if captured_frame.backend != 'screen' or not isinstance(display, dict) or not isinstance(window_state, dict):
        return None
    try:
        x, y = display['x'], display['y']
        width, height = display['width'], display['height']
        left, top, right, bottom = window_state['client']
        if (any(type(value) is not int for value in (x, y, width, height, left, top, right, bottom))
                or image.size != (width, height) or width <= 0 or height <= 0
                or not (x <= left < right <= x + width and y <= top < bottom <= y + height)):
            return None
        return image.crop((left - x, top - y, right - x, bottom - y))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def banner_language_model(language, default):
    # Several Asian game localizations display this particular banner in
    # English, even though their network notifications use another script.
    banner = messages().get(language, {}).get('game:331305', '')
    return 'eng' if banner.strip().upper() == 'YOU DIED' else default


def read_banner(frame, language_model, language):
    pixels = np.asarray(frame.convert('RGB'))
    # The death banner is a single line. PSM 6 attempts to segment the whole
    # background into a text block, which can run past the OCR timeout on
    # detailed game scenes and prevent timely sampling of the next frame.
    config = '--psm 7 --oem 1'
    # The game's death lettering is dark red; a normal greyscale conversion
    # can erase it against the dimmed scene. Isolate red contrast first.
    red = cv2.subtract(pixels[:, :, 0], np.maximum(pixels[:, :, 1], pixels[:, :, 2]))
    def confirm(text):
        if not death_banner_matches(text, language):
            return text
        # A second OCR on morphologically filtered pixels can corroborate a
        # short banner before the next game frame. The first recognition
        # remains provisional if this alternate reading fails or disagrees.
        size = max(7, min(31, int(round(red.shape[0] * 15 / 389))))
        if size % 2 == 0:
            size += 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        alternate = cv2.morphologyEx(red, cv2.MORPH_TOPHAT, kernel)
        if np.array_equal(alternate, red):
            return text
        try:
            second = ocr_runner.bounded_image_to_string(alternate, lang=language_model,
                                                         config=config, timeout=1.5)
        except Exception:
            return text
        return ConfirmedBanner(text) if death_banner_matches(second, language) else text
    try:
        text = ocr_runner.bounded_image_to_string(red, lang=language_model,
                                                  config=config, timeout=1.5)
    except Exception:
        # A failed red read is not an absence. Try the independent grey
        # interpretation; if that also fails, propagate the failure.
        text = ''
    if death_banner_matches(text, language):
        return confirm(text)
    # Preserve a neutral-colour route for accessibility and display variants.
    grey = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    enhanced = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(grey)
    return confirm(ocr_runner.bounded_image_to_string(enhanced, lang=language_model,
                                                        config=config, timeout=1.5))


class DefenseDeathObserver:
    """One background read at a time; no delayed result crosses a combat."""
    def __init__(self, *, reader=read_banner, clock=time.monotonic, interval=.7, max_age=4,
                 frame_gap=.75):
        self._reader, self._clock = reader, clock
        self._interval, self._max_age = interval, max_age
        self._frame_gap = frame_gap
        self._lock = threading.Lock()
        self._session = None
        self._generation = 0
        self._busy = False
        self._thread = None
        # Crops and results are bounded and stay in memory. Keeping a couple
        # of captured frames prevents a short banner being lost while the
        # preceding OCR request is still working on a busy scene.
        self._pending = []
        self._completed = None
        self._last_attempt = None
        self._last_frame_at = None
        self._missing_since = None
        self._positive = 0
        self._positive_at = None
        self._fired = False
        self._confirmed_at = None
        # A banner already reported in a world must disappear before another
        # neutral world-death event can be emitted, including across capture
        # suspensions and the transition from a scored defense.
        self._waiting_latched = False
        self._waiting_clear_reads = 0
        self._closed = False
        self._overlay_blocked = False
        # Aggregate counts only: no screenshots, OCR text, player names or
        # game identifiers are retained for diagnosis.
        self._diagnostic = {'frames': 0, 'reads_started': 0, 'reads_finished': 0,
                            'reads_positive': 0, 'same_frame_confirmed': 0,
                            'detections': 0, 'read_errors': 0, 'read_timeouts': 0,
                            'read_other_errors': 0, 'expired': 0,
                            'frame_gaps': 0, 'buffer_expired': 0,
                            'suspensions': 0, 'overlay_suspensions': 0}

    def diagnostic(self):
        """Return non-sensitive aggregate counts for the local session."""
        with self._lock:
            return {**self._diagnostic, 'active': self._session is not None, 'closed': self._closed}

    def _consume_locked(self, now):
        results, self._completed = self._completed or [], None
        for index, completed in enumerate(results):
            if self._consume_one_locked(completed, now):
                # Do not discard later observations: two negative readings may
                # be needed to rearm the next unscored world death.
                self._completed = results[index + 1:] or None
                return True
        return False

    def _consume_one_locked(self, completed, now):
        detected = False
        if completed and completed[0] == self._generation and 0 <= now - completed[1] <= self._max_age:
            matched = completed[2]
            if matched is False:
                self._positive = 0
                self._positive_at = None
                if self._waiting_latched:
                    self._waiting_clear_reads += 1
                    if self._waiting_clear_reads >= 2:
                        self._waiting_latched = False
                        self._waiting_clear_reads = 0
                        if self._session and self._session[0] == WAITING_DEFENSE:
                            self._fired = False
            elif matched is True:
                self._waiting_clear_reads = 0
                if self._session and self._session[0] == WAITING_DEFENSE and self._waiting_latched:
                    # The prior death is still visible; keep observing at the
                    # idle cadence until the banner has actually gone away.
                    self._positive = 0
                    self._positive_at = None
                else:
                    if self._positive_at is None or not 0 <= completed[1] - self._positive_at <= self._max_age:
                        self._positive = 0
                    self._positive += 1
                    self._positive_at = completed[1]
                    if (self._positive >= 2 or completed[3]) and not self._fired:
                        self._fired = detected = True
                        if self._session and self._session[0] == WAITING_DEFENSE:
                            self._waiting_latched = True
                            self._positive = 0
                            self._positive_at = None
                        self._confirmed_at = completed[1]
                        self._diagnostic['detections'] += 1
            else:
                self._positive = 0
                self._positive_at = None
                self._waiting_clear_reads = 0
        elif completed:
            # Never combine evidence across an expired or stale frame.
            self._diagnostic['expired'] += 1
            self._positive = 0
            self._positive_at = None
            self._waiting_clear_reads = 0
        return detected

    def _queue_frame_locked(self, frame, captured_at, language, language_model):
        try:
            image = central_crop(frame)
        except Exception:
            return False
        item = (self._generation, captured_at, image, language, language_model)
        if len(self._pending) < 3:
            self._pending.append(item)
        else:
            # Keep the first two opportunities plus the newest; never accumulate
            # unbounded screenshots while OCR or a callback is slow.
            self._pending[-1] = item
        return True

    def _next_pending_locked(self):
        now = self._clock()
        while self._pending:
            item = self._pending.pop(0)
            if item[0] == self._generation and 0 <= now - item[1] <= self._max_age:
                return item
            self._diagnostic['buffer_expired'] += 1
        return None

    def _start_locked(self, first):
        self._busy = True
        def work():
            item = first
            while item is not None:
                generation, captured_at, image, language, language_model = item
                error_kind = None
                try:
                    text = self._reader(image, language_model, language)
                    matched = death_banner_matches(text, language)
                    confirmed = matched and isinstance(text, ConfirmedBanner)
                except Exception as error:
                    logger.warning('Unable to read the optional defense death banner')
                    matched, confirmed = None, False
                    # Exception messages may contain paths or OCR data. Keep
                    # only the known timeout category in anonymous counters.
                    error_kind = ('timeout' if isinstance(error, TimeoutError) or
                                  (isinstance(error, RuntimeError) and str(error) == 'Tesseract process timeout')
                                  else 'other')
                with self._lock:
                    self._diagnostic['reads_finished'] += 1
                    if matched is None:
                        self._diagnostic['read_errors'] += 1
                        self._diagnostic['read_timeouts' if error_kind == 'timeout' else 'read_other_errors'] += 1
                    elif matched:
                        self._diagnostic['reads_positive'] += 1
                        if confirmed:
                            self._diagnostic['same_frame_confirmed'] += 1
                    if not self._closed and generation == self._generation:
                        if self._completed is None:
                            self._completed = []
                        self._completed.append((generation, captured_at, matched, confirmed))
                    # At most four unconsumed results: the current read and
                    # three queued crops. Never overwrite even a negative read.
                    item = None
                    if not self._closed and len(self._completed or []) < 4:
                        item = self._next_pending_locked()
                    if item is None:
                        self._busy = False
                    else:
                        self._diagnostic['reads_started'] += 1
                        self._last_attempt = item[1]
        self._diagnostic['reads_started'] += 1
        self._last_attempt = first[1]
        self._thread = threading.Thread(target=work, name='defense-death-ocr', daemon=True)
        self._thread.start()

    def poll(self, session, language):
        """Consume a finished read without waiting for or scheduling a frame."""
        with self._lock:
            if self._closed or self._session != (session, language):
                return False
            return self._consume_locked(self._clock())

    def confirmation_fresh(self, session, language):
        """Revalidate the source frame when processing other OCR took time."""
        with self._lock:
            now = self._clock()
            return bool(not self._closed and self._session == (session, language) and self._fired
                        and self._confirmed_at is not None
                        and 0 <= now - self._confirmed_at <= self._max_age)

    def update(self, frame, session, language, language_model, *, captured_at=None):
        """Consume previous read and schedule another without waiting for OCR."""
        language_model = banner_language_model(language, language_model)
        now = self._clock()
        captured_at = now if captured_at is None else captured_at
        with self._lock:
            if self._closed:
                return False
            self._overlay_blocked = False
            self._diagnostic['frames'] += 1
            if (self._missing_since is not None and
                    (now < self._missing_since or now - self._missing_since > self._frame_gap)):
                # The capture loop may itself have blocked after the first
                # missing frame. A late new frame cannot bridge that gap.
                self._suspend_locked()
            current = (session, language)
            if current != self._session:
                self._session = current
                self._generation += 1
                self._waiting_clear_reads = 0
                self._pending.clear()
                self._completed = None
                self._last_attempt = None
                self._positive = 0
                self._positive_at = None
                self._fired = self._waiting_latched if session == WAITING_DEFENSE else False
                self._confirmed_at = None
            detected = self._consume_locked(now)
            if (not isinstance(captured_at, (int, float)) or isinstance(captured_at, bool)
                    or not 0 <= now - captured_at <= self._max_age):
                # Never turn an old or unverifiable source image into a fresh
                # observation merely because profile OCR delayed this call.
                self._diagnostic['buffer_expired'] += 1
                return detected
            self._last_frame_at = captured_at
            self._missing_since = None
            eligible = not self._fired or session == WAITING_DEFENSE
            if not eligible:
                self._pending.clear()
            elif self._busy:
                # OCR is still working: retain the frame's capture time, not
                # the later time at which it will actually be processed.
                self._queue_frame_locked(frame, captured_at, language, language_model)
            elif (self._pending or self._positive or self._last_attempt is None
                  or now - self._last_attempt >= self._interval):
                self._queue_frame_locked(frame, captured_at, language, language_model)
                item = self._next_pending_locked()
                if item is not None:
                    self._start_locked(item)
            return detected

    def close(self):
        with self._lock:
            self._closed = True
            thread = self._thread
            self._completed = None
            self._pending.clear()
        if thread is not None:
            thread.join(timeout=3.5)

    def _suspend_locked(self):
        self._generation += 1
        self._session = None
        self._completed = None
        self._pending.clear()
        self._last_attempt = None
        self._last_frame_at = None
        self._missing_since = None
        self._positive = 0
        self._positive_at = None
        self._fired = False
        self._confirmed_at = None
        # An interruption cannot count as evidence that the banner vanished.
        self._waiting_clear_reads = 0

    def combat_finished(self):
        """Prevent a finished combat's banner being re-emitted while waiting."""
        with self._lock:
            self._waiting_latched = True
            self._waiting_clear_reads = 0
            self._suspend_locked()

    def missing_frame(self, session, language):
        """Allow a short WGC no-frame gap, without treating it as evidence."""
        with self._lock:
            self._overlay_blocked = False
            now = self._clock()
            if (self._session != (session, language) or self._last_frame_at is None or now < self._last_frame_at
                    or now - self._last_frame_at > self._max_age
                    or (self._missing_since is not None and
                        (now < self._missing_since or now - self._missing_since > self._frame_gap))):
                self._suspend_locked()
            elif self._missing_since is None:
                # The preceding frame may have spent over a second in the
                # ordinary notification OCR; the gap begins only now.
                self._missing_since = now
                self._diagnostic['frame_gaps'] += 1

    def suspend(self, *, reason=None):
        """Discard partial evidence when capture is no longer trustworthy."""
        with self._lock:
            if self._session is not None:
                self._diagnostic['suspensions'] += 1
            # Count episodes, including an overlay that was already open
            # before the observer received its first frame in this defense.
            if reason == 'overlay' and not self._overlay_blocked:
                self._diagnostic['overlay_suspensions'] += 1
            self._overlay_blocked = reason == 'overlay'
            self._suspend_locked()

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        self.close()
