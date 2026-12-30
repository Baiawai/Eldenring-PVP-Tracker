"""Bounded pipe to a disposable Windows Graphics Capture helper process."""
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

from PIL import Image
from application.wgc_border import ACCESS_TIMEOUT, STATUS

HEADER = struct.Struct('<4sdIII')
MAX_BYTES = 64 * 1024 * 1024
MAX_AGE = 1.0
# The compositor timestamp can lead QPC slightly around presentation. Keep
# this small and bounded; future timestamps outside it remain invalid.
MAX_CLOCK_LEAD = 0.05


def worker_command(hwnd, pid):
    args = ['--wgc-worker', str(hwnd), str(pid), '--border-status']
    if getattr(sys, 'frozen', False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py'), *args]


def read_exact(stream, length):
    chunks = bytearray()
    while len(chunks) < length:
        part = stream.read(length - len(chunks))
        if not part:
            raise OSError('capture_worker_closed')
        chunks.extend(part)
    return bytes(chunks)


class WindowCaptureWorker:
    def __init__(self, hwnd, pid):
        self._process = subprocess.Popen(worker_command(hwnd, pid), stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                         bufsize=0)
        self._condition = threading.Condition()
        self._closed = False
        self._error = False
        self._pending = False
        self._frame = None
        self._received_at = None
        self._started = time.monotonic()
        self._requested = self._started
        self._last_timestamp = 0.0
        self._last_fresh = self._started
        self.border_status = 'unknown'
        self._reader = threading.Thread(target=self._read, name='wgc-reader', daemon=True)
        self._reader.start()

    def _read(self):
        try:
            while not self._closed:
                magic, timestamp, width, height, size = HEADER.unpack(read_exact(self._process.stdout, HEADER.size))
                if magic == b'WGB1':
                    statuses = {value: key for key, value in STATUS.items()}
                    if timestamp != 0 or width not in statuses or height != 0 or size != 0:
                        raise OSError('invalid_border_status')
                    with self._condition:
                        self.border_status = statuses[width]
                        if self.border_status != 'pending':
                            self._requested = self._last_fresh = time.monotonic()
                    continue
                if magic != b'WGC1' or width < 1 or height < 1 or size != width * height * 3 or size > MAX_BYTES:
                    raise OSError('invalid_capture_frame')
                pixels = read_exact(self._process.stdout, size)
                with self._condition:
                    self._frame = (timestamp, Image.frombytes('RGB', (width, height), pixels))
                    self._received_at = time.monotonic()
                    self._pending = False
                    self._condition.notify_all()
        except (OSError, ValueError, struct.error):
            with self._condition:
                self._error = True
                self._condition.notify_all()

    def frame(self):
        with self._condition:
            if self._error or self._closed or self._process.poll() is not None:
                raise OSError('capture_worker_unavailable')
            # A reply can arrive during foreground OCR after the short wait
            # below. A slow caller does not mean the renderer has frozen.
            if (self._frame is not None and self._received_at is not None
                    and time.monotonic() - self._received_at > MAX_AGE):
                self._frame = None
                self._received_at = None
                self._last_fresh = time.monotonic()
            if self._frame is None and not self._pending:
                self._pending = True
                self._requested = time.monotonic()
                self._process.stdin.write(b'F')
            self._condition.wait_for(lambda: self._frame is not None or self._error, timeout=.12)
            if self._error:
                raise OSError('capture_worker_failed')
            result, self._frame = self._frame, None
            self._received_at = None
            if result is None:
                # Allow native initialization, then fail if fresh frames cease.
                limit = (ACCESS_TIMEOUT + 5 if self.border_status == 'pending' else 5.0) if not self._last_timestamp else 1.5
                if time.monotonic() - self._requested > limit:
                    raise OSError('capture_frame_timeout')
                return None
            timestamp, image = result
            age = time.perf_counter() - timestamp
            if not -MAX_CLOCK_LEAD <= age <= MAX_AGE or timestamp <= self._last_timestamp:
                # WGC can emit the compositor's cached surface first. Discard
                # it and wait briefly for new rendering, without feeding OCR.
                limit = 5.0 if not self._last_timestamp else 1.5
                if time.monotonic() - self._last_fresh > limit:
                    raise OSError('stale_capture_frame')
                return None
            self._last_timestamp = timestamp
            self._last_fresh = time.monotonic()
            return image

    def close(self):
        self._closed = True
        process = self._process
        # Do not wait on a potentially blocked native graphics callback.
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        self._reader.join(timeout=.5)
        for stream in (process.stdin, process.stdout):
            stream.close()
        self._frame = None
