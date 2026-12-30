import io
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image
from application import wgc_capture


class WgcFrameTests(TestCase):
    def worker(self, age=0, last=0, waiting=0):
        worker = object.__new__(wgc_capture.WindowCaptureWorker)
        worker._condition = threading.Condition()
        worker._process = Mock()
        worker._process.poll.return_value = None
        worker._error = worker._closed = worker._pending = False
        worker._last_timestamp = last
        worker._received_at = None
        worker._last_fresh = time.monotonic() - waiting
        worker._requested = time.monotonic()
        worker._frame = (time.perf_counter() - age, Image.new('RGB', (4, 3), 'red'))
        return worker

    def test_recent_unique_frame_is_consumed_once(self):
        worker = self.worker()
        self.assertEqual(worker.frame().size, (4, 3))
        self.assertIsNone(worker._frame)
        self.assertGreater(worker._last_timestamp, 0)

    def test_stale_or_invalid_time_never_reaches_ocr(self):
        for age in (2, -.051, -2, float('nan'), float('inf')):
            with self.subTest(age=age):
                with patch.object(wgc_capture.time, 'perf_counter', return_value=100):
                    self.assertIsNone(self.worker(age=age).frame())

    def test_small_compositor_clock_lead_is_accepted(self):
        with patch.object(wgc_capture.time, 'perf_counter', return_value=100):
            for lead in (.002, .006, .05):
                with self.subTest(lead=lead):
                    self.assertEqual(self.worker(age=-lead).frame().size, (4, 3))

    def test_repeated_frame_is_rejected(self):
        worker = self.worker(last=time.perf_counter() + 1)
        self.assertIsNone(worker.frame())

    def test_frozen_stream_eventually_requests_fallback(self):
        worker = self.worker(age=3, last=time.perf_counter() - 4, waiting=3)
        with self.assertRaisesRegex(OSError, 'stale_capture_frame'):
            worker.frame()

    def test_old_buffered_reply_after_slow_ocr_requests_a_new_frame(self):
        worker = self.worker(age=4, last=time.perf_counter() - 6, waiting=5)
        worker._received_at = time.monotonic() - 3
        def fresh(request):
            worker._frame = (time.perf_counter(), Image.new('RGB', (4, 3), 'blue'))
            worker._pending = False
        worker._process.stdin.write.side_effect = fresh
        self.assertEqual(worker.frame().getpixel((0, 0)), (0, 0, 255))
        worker._process.stdin.write.assert_called_once_with(b'F')

    def test_partial_pipe_reads_and_closed_pipe(self):
        self.assertEqual(wgc_capture.read_exact(io.BytesIO(b'abc'), 3), b'abc')
        with self.assertRaisesRegex(OSError, 'capture_worker_closed'):
            wgc_capture.read_exact(io.BytesIO(b'a'), 3)

    def test_invalid_header_is_rejected_before_reading_pixels(self):
        for width, height, length in ((10, 10, 1), (0, 10, 0), (9000, 9000, 9000*9000*3)):
            worker = self.worker()
            worker._frame = None
            worker._process.stdout = io.BytesIO(wgc_capture.HEADER.pack(b'WGC1', time.perf_counter(), width, height, length))
            worker._read()
            self.assertTrue(worker._error)
            self.assertIsNone(worker._frame)
