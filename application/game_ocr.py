"""One bounded OCR worker per tracking session, with same-frame CLI fallback."""
import logging
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

import numpy as np
from pytesseract import pytesseract

from application import ocr_runner
from application.ocr_worker import REQUEST, RESPONSE, MAX_IMAGE, MAX_RESULT, read_exact, write_all
from application.runtime_paths import RESOURCE_DIR

logger = logging.getLogger(__name__)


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

    def image_to_data(self, image, lang=None, config=''):
        compatible = (os.name == 'nt' and config.strip() == '--psm 6 --oem 1' and
                      isinstance(image, np.ndarray) and image.dtype == np.uint8 and image.ndim == 2 and
                      0 < image.size <= MAX_IMAGE and isinstance(lang, str))
        if compatible and os.environ.get('ELDEN_TRACKER_OCR_BACKEND') != 'cli':
            if lang != self.model:
                self.close()
                self.model, self.failed = lang, False
            if not self.failed:
                try:
                    if self.worker is None:
                        self.worker = self.worker_factory(lang)
                    return self.worker.recognize(image)
                except (OSError, ValueError, EOFError, queue.Full):
                    # Never reuse a previous frame's result or repeat a failing
                    # native startup on every frame in the same session.
                    self.failed = True
                    self.close()
                    logger.warning('Persistent OCR unavailable; using command-line OCR for this session')
        return ocr_runner.image_to_data(image, lang=lang, config=config)

    def close(self):
        if self.worker is not None:
            worker, self.worker = self.worker, None
            worker.close()

    def __enter__(self):
        return self

    def __exit__(self, *arguments):
        self.close()
