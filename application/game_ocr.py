"""One bounded OCR worker per tracking session, with same-frame CLI fallback."""
import logging
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import unicodedata

import cv2
import numpy as np
from pytesseract import pytesseract

from application import error_log, ocr_runner
from application.locale_catalog import classify, tracker_notifications
from application.ocr_worker import REQUEST, RESPONSE, MAX_IMAGE, MAX_RESULT, read_exact, write_all
from application.runtime_paths import RESOURCE_DIR

logger = logging.getLogger(__name__)


def _failure_reason(error):
    """Classify OCR failures without saving text, image data or paths."""
    if isinstance(error, TimeoutError):
        return 'timeout'
    detail = error.args[0] if error.args and isinstance(error.args[0], str) else ''
    if detail == 'ocr_worker_timeout':
        return 'timeout'
    if detail in ('invalid_ocr_response', 'invalid_ocr_columns') or isinstance(error, ValueError):
        return 'invalid_data'
    if detail == 'ocr_worker_unavailable':
        return 'unavailable'
    return 'failed'


class ParticipantNotificationVerifier:
    """Bound an independent same-frame OCR confirmation to named participants."""

    _EVENTS = {
        'ally_joined': ('joinName', 'Doigt crochu allié ', ' invoqué.'),
        'cooperator_left': ('leaveName', 'Le Doigt crochu ', ' est retourné dans son monde.'),
        'cooperator_dismissed': ('leaveName', 'Le Doigt crochu ', ' a été renvoyé dans son monde.'),
        'defense_invaded': ('joinName', 'Le Doigt sanglant ', ' a envahi votre monde !'),
        'hunter_joined': ('joinName', 'Chasseur ', ' invoqué.'),
        'hunter_summoning': ('joinName', 'Invocation du Chasseur ', '.'),
        'hunter_observed': ('joinName', 'Invocation du Chasseur ', '.'),
    }

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._recent = {}
        self._next_attempt = 0.0

    @staticmethod
    def _identity(events):
        names = set()
        for item in events:
            if not isinstance(item, dict) or item.get('event') not in ParticipantNotificationVerifier._EVENTS:
                continue
            event = item['event']
            field = ParticipantNotificationVerifier._EVENTS[event][0]
            values = item.get('values')
            name = values.get(field) if isinstance(values, dict) else None
            if isinstance(name, str) and name.strip():
                names.add((event, ' '.join(unicodedata.normalize('NFKC', name).split()).casefold()))
        return next(iter(names)) if len(names) == 1 else None

    def confirm(self, events, language, image, read_text, *, primary_text):
        """Return independent French compatibility messages when readings agree.

        The reader is invoked only for one recognizable participant event, on a
        separately contrast-enhanced copy of the same captured image. Unknown,
        conflicting, or failed readings never become confirmation evidence.
        """
        identity = self._identity(events)
        if not identity:
            return None
        now = self._clock()
        self._recent = {key: when for key, when in self._recent.items() if now - when < 8}
        key = (language, *identity)
        if key in self._recent or now < self._next_attempt:
            return None
        self._next_attempt = now + 1
        try:
            enhanced = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(image)
            alternate = read_text(enhanced)
            alternate_events = classify(alternate or '', language)
            if (self._identity(alternate_events) != identity or
                    self._identity(classify(primary_text or '', language)) != identity):
                return None
            # Use only the independently recognized notification: do not
            # feed unrelated fragments from the second OCR into other paths.
            _, prefix, suffix = self._EVENTS[identity[0]]
            def canonical(text):
                matches = [value for value in tracker_notifications(text, language)
                           if value.startswith(prefix) and value.endswith(suffix)]
                return matches[0] if len(matches) == 1 else None
            primary, secondary = canonical(primary_text), canonical(alternate)
            if primary and secondary:
                # Only a successful confirmation suppresses repeated reads of
                # the same notification. Failed OCR can be retried on a later
                # frame, subject to the global attempt limit above.
                self._recent[key] = now
                return primary, secondary
            return None
        except Exception:
            logger.warning('Unable to verify a participant notification with additional OCR')
            return None


def worker_command(model):
    arguments = ['--ocr-worker', model]
    if getattr(sys, 'frozen', False):
        return [sys.executable, *arguments]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py'), *arguments]


class OcrWorker:
    def __init__(self, model):
        environment = dict(os.environ)
        environment.setdefault('OMP_THREAD_LIMIT', '1')
        environment['TESSDATA_PREFIX'] = str(RESOURCE_DIR / 'locales' / 'tessdata')
        self.process = subprocess.Popen(worker_command(model), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=environment, bufsize=0,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.requests = queue.Queue(maxsize=1)
        self.responses = queue.Queue(maxsize=1)
        self.closed = False
        self.thread = threading.Thread(target=self._exchange, name='ocr-pipe', daemon=True)
        self.thread.start()

    def _exchange(self):
        try:
            while not self.closed:
                request = self.requests.get()
                if request is None:
                    return
                width, height, pixels = request
                write_all(self.process.stdin, REQUEST.pack(b'OCR1', width, height, len(pixels)))
                write_all(self.process.stdin, pixels)
                magic, size = RESPONSE.unpack(read_exact(self.process.stdout, RESPONSE.size))
                if magic != b'TSV1' or not 0 < size <= MAX_RESULT:
                    raise OSError('invalid_ocr_response')
                self.responses.put_nowait(read_exact(self.process.stdout, size).decode('utf-8'))
        except (OSError, EOFError, ValueError, queue.Full):
            try:
                self.responses.put_nowait(None)
            except queue.Full:
                pass

    def recognize(self, image, timeout=10):
        if self.closed or self.process.poll() is not None:
            raise OSError('ocr_worker_unavailable')
        height, width = image.shape
        self.requests.put_nowait((width, height, image.tobytes()))
        try:
            text = self.responses.get(timeout=timeout)
        except queue.Empty as error:
            raise OSError('ocr_worker_timeout') from error
        if text is None:
            raise OSError('ocr_worker_failed')
        data = pytesseract.file_to_dict(text, '\t', -1)
        if set(data) != set(('level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num',
                             'left', 'top', 'width', 'height', 'conf', 'text')) or \
                len({len(column) for column in data.values()}) != 1:
            raise ValueError('invalid_ocr_columns')
        return data

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.requests.put_nowait(None)
        except queue.Full:
            pass
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        self.thread.join(timeout=2)
        for stream in (self.process.stdin, self.process.stdout):
            stream.close()


class GameOcrSession:
    def __init__(self, worker_factory=OcrWorker):
        self.worker_factory = worker_factory
        self.worker = None
        self.model = None
        self.failed = False
        self._retry_at = None
        self._restart_used = False

    def _discard_worker(self):
        self.failed = True
        self._retry_at = None if self._restart_used else time.monotonic() + 10
        try:
            self.close()
        except (OSError, subprocess.TimeoutExpired):
            logger.warning('Unable to close OCR worker')

    def image_to_data(self, image, lang=None, config=''):
        compatible = (os.name == 'nt' and config.strip() == '--psm 6 --oem 1' and
                      isinstance(image, np.ndarray) and image.dtype == np.uint8 and image.ndim == 2 and
                      0 < image.size <= MAX_IMAGE and isinstance(lang, str))
        if compatible and os.environ.get('ELDEN_TRACKER_OCR_BACKEND') != 'cli':
            if lang != self.model:
                self.close()
                self.model, self.failed = lang, False
                self._retry_at, self._restart_used = None, False
            if self._retry_at is not None and time.monotonic() >= self._retry_at:
                # Retry once on a later frame, with fresh pipes. No model
                # reload loop if the installation itself is unavailable.
                self._retry_at, self._restart_used, self.failed = None, True, False
            if not self.failed:
                try:
                    if self.worker is None:
                        self.worker = self.worker_factory(lang)
                    return self.worker.recognize(image)
                except (OSError, ValueError, IndexError, EOFError, queue.Full) as error:
                    # Never reuse a previous frame's result or repeat a failing
                    # native startup on every frame in the same session.
                    reason = _failure_reason(error)
                    error_log.record_diagnostic('capture_ocr', reason,
                                                category='timeout' if reason == 'timeout' else 'other',
                                                code=getattr(error, 'winerror', None))
                    self._discard_worker()
                    logger.warning('Persistent OCR unavailable, using command-line OCR')
        return ocr_runner.image_to_data(image, lang=lang, config=config)

    def confirmation_image_to_data(self, image, lang=None, config=''):
        """Use only the current native worker for a short optional second read."""
        if (self.failed or self.worker is None or lang != self.model or
                config.strip() != '--psm 6 --oem 1'):
            return None
        try:
            return self.worker.recognize(image, timeout=.75)
        except Exception as error:
            # A late reply cannot be allowed to masquerade as the next frame.
            # Only a later primary read may attempt a new worker.
            reason = _failure_reason(error)
            error_log.record_diagnostic('capture_ocr_confirm',
                                        'timeout' if reason == 'timeout' else 'failed',
                                        category='timeout' if reason == 'timeout' else 'other',
                                        code=getattr(error, 'winerror', None))
            self._discard_worker()
            return None

    def close(self):
        if self.worker is not None:
            worker, self.worker = self.worker, None
            worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        self.close()
