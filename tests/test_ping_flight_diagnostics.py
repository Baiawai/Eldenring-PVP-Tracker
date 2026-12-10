import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from application import ping_flight_diagnostics as diag


class PingFlightDiagnosticsTests(unittest.TestCase):
    def test_only_a_store_build_with_marker_is_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(diag, 'RESOURCE_DIR', Path(tmp)), patch.object(diag, 'STORE_BUILD', False):
                (Path(tmp) / diag.MARKER).write_text('test', encoding='ascii')
                self.assertFalse(diag.enabled())
            with patch.object(diag, 'RESOURCE_DIR', Path(tmp)), patch.object(diag, 'STORE_BUILD', True):
                self.assertTrue(diag.enabled())
                (Path(tmp) / diag.MARKER).unlink()
                self.assertFalse(diag.enabled())

    def test_whitelist_sampling_and_bounded_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ping-flight-diagnostic.jsonl'
            recorder = diag.Recorder(path)
            counters = {'visible': 1, 'accepted': 1, 'with_ping': 0, 'id': 'secret-player',
                        'steam': {'legacy': 1, 'ipv4': 16909060},
                        'etw': {'udp_send': 1, 'matched_send': 0, 'port': 54321}}
            recorder.submit(counters, now=10)
            recorder.queue.join()
            self.assertEqual(recorder.status(), 'ready')
            recorder.submit(counters, now=11)
            recorder.queue.join()
            first = path.read_text(encoding='ascii')
            self.assertEqual(len(first.splitlines()), 1)
            self.assertNotIn('secret-player', first)
            self.assertNotIn('16909060', first)
            self.assertNotIn('54321', first)
            self.assertEqual(json.loads(first)['counters']['steam'], {'legacy': 1})
            counters['etw']['udp_send'] = 2
            recorder.submit(counters, now=12)
            recorder.queue.join()
            self.assertEqual(path.read_text(encoding='ascii'), first)
            with patch.object(diag, 'MAX_BYTES', len(first.encode('ascii')) + 1):
                recorder.submit(counters, now=16)
                recorder.queue.join()
            self.assertEqual(path.with_name(path.name + '.1').read_text(encoding='ascii'), first)
            self.assertEqual(len(path.read_text(encoding='ascii').splitlines()), 1)

    def test_write_failure_exposes_only_fixed_error_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'not-a-file'
            path.mkdir()
            recorder = diag.Recorder(path)
            recorder.submit({'visible': 1}, now=10)
            recorder.queue.join()
            self.assertEqual(recorder.status(), 'error')
            self.assertNotIn(str(path), recorder.status())


if __name__ == '__main__':
    unittest.main()
