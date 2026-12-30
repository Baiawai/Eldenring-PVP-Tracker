import io
import json
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

import win32con
import win32file
import win32pipe
from application import native_ping_protocol as protocol
from application import native_ping_transport as transport
from application import native_ping_journal
from test_store_ping import load_peer_tracking


class NativePingBridgeTests(unittest.TestCase):
    def test_silent_channel_gets_one_bounded_probe_without_old_samples(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        job._ready.set()
        job._last_line_at = 10
        job._metrics = {'old': (10, {'ping': 21})}
        job._active = True
        with patch.object(tracking.time, 'monotonic', side_effect=[41, 43, 46, 47, 80]):
            self.assertFalse(job.stream_timed_out())
            self.assertTrue(job._changed.is_set())
            self.assertFalse(job._metrics)
            self.assertFalse(job.poll()[-1])
            job._changed.clear()
            self.assertFalse(job.stream_timed_out())
            self.assertFalse(job._changed.is_set())
            self.assertTrue(job.stream_timed_out())
            job._last_line_at = 46
            self.assertFalse(job.stream_timed_out())
            self.assertFalse(job.stream_timed_out())
            self.assertTrue(job._changed.is_set())

    def test_declined_native_launch_is_not_a_remote_ping_failure(self):
        from application import error_log
        tracking = load_peer_tracking()
        tracking._auto_ping_session = object()
        tracking._auto_ping_pending = True
        job = tracking._NativeElevationAttempt(Path('.'), [])
        error = tracking.pywintypes.error(1223, 'ShellExecuteEx', 'synthetic')
        with patch.object(transport, 'open_channels', side_effect=error), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(error_log, '_diagnostic_paths', return_value=[]), \
             patch.object(error_log, '_PING_LOG_RECENT', {}), \
             patch.object(error_log, '_send_fixed_report') as report:
            job._run()
        self.assertEqual(job.poll()[1], 'denied')
        self.assertEqual(tracking._ping_diagnostic['reason'], 'refused')
        self.assertFalse(tracking._auto_ping_pending)
        self.assertIsNone(self.journal.read())
        report.assert_not_called()

    def test_steam_aggregate_rejects_private_or_unbounded_values(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        counts = {'modern': 1, 'modern_ping': 0, 'legacy': 1,
                  'legacy_endpoint': 1, 'legacy_relay': 0, 'modern_legacy': 0,
                  'modern_legacy_endpoint': 0, 'modern_legacy_relay': 0, 'id': 'private'}
        job.update_steam_counts(counts)
        self.assertNotIn('private', repr(job.diagnostic_counts()))
        self.assertEqual(job.diagnostic_counts()['steam']['legacy_endpoint'], 1)
        counts['legacy'] = 999
        job.update_steam_counts(counts)
        self.assertIsNone(job.diagnostic_counts()['steam'])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='native-ping-bridge-')
        self.addCleanup(self.tmp.cleanup)
        self.journal = native_ping_journal.Journal(self.tmp.name)
        self.record = {'version': 1, 'nonce': uuid.uuid4().hex, 'pid': 42, 'created': '0000000000001234'}

    def test_private_envelope_is_not_published_or_observed(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        job.poll = lambda: (False, None, None, None, False)
        tracking._upgrade_job = job
        private = {'type': 'private_endpoints', 'peers': [{'id': 'synthetic', 'ipv4': 16909060, 'port': 6543}]}
        public = {'status': 'active', 'ping_mode': 'admin_required', 'peers': []}
        process = Mock()
        process.stdout = io.StringIO(json.dumps(private) + '\n' + json.dumps(public) + '\n')
        process.poll.return_value = 0
        observed = []
        tracking._observer = lambda status, peers, owner: observed.append((status, peers, owner))
        with patch.object(tracking, 'enabled', return_value=True), \
             patch.object(tracking.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(tracking, '_steam_path', return_value=Path('.')), \
             patch.object(tracking.subprocess, 'Popen', return_value=process), \
             patch.object(tracking.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                tracking._worker()
        exposed = repr((tracking._snapshot, tracking._ping_diagnostic, observed))
        self.assertNotIn('16909060', exposed)
        self.assertNotIn('6543', exposed)
        self.assertNotIn('synthetic', exposed)

    def test_malformed_private_envelope_clears_previous_endpoints(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        job.update_endpoints([{'id': 'synthetic', 'ipv4': 1, 'port': 2}])
        job.update_endpoints({'not': 'a list'})
        self.assertEqual(job._desired_endpoints, [])

    def test_crash_before_hello_creates_no_new_recovery_record(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(protocol, 'read_frame', side_effect=EOFError()), \
             patch.object(job, '_close_native_resources'), patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        self.assertIsNone(self.journal.read())

    def test_malformed_native_diagnostic_frame_is_rejected(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        frames = [(protocol.HELLO, 0, b''), (protocol.READY, 0, b''),
                  (protocol.DIAGNOSTIC, 1, b'bad')]
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(transport, 'write_frame'), patch.object(protocol, 'read_frame', side_effect=frames), \
             patch.object(job, '_send_commands'), patch.object(job, '_close_native_resources'), \
             patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        self.assertEqual(job.poll()[1], 'unavailable')
        self.assertIsNone(job.diagnostic_counts()['etw'])

    def test_crash_after_start_preserves_record_for_recovery(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        writes = []
        def verify_write(handle, value):
            writes.append(value)
            self.assertEqual(self.journal.read(), self.record)
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(transport, 'write_frame', side_effect=verify_write), \
             patch.object(protocol, 'read_frame', side_effect=[(protocol.HELLO, 0, b''), EOFError()]), \
             patch.object(job, '_close_native_resources'), patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        self.assertEqual(writes, [protocol.frame(protocol.START, 0)])
        self.assertEqual(self.journal.read(), self.record)

    def test_old_record_remains_without_recovery_ack(self):
        tracking = load_peer_tracking()
        old = {'version': 1, 'nonce': uuid.uuid4().hex, 'pid': 43, 'created': '0000000000004321'}
        self.journal.write(old)
        job = tracking._NativeElevationAttempt(Path('.'), [])
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)) as launch, \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(transport, 'write_frame') as write, \
             patch.object(protocol, 'read_frame', side_effect=[(protocol.HELLO, 0, b''), EOFError()]), \
             patch.object(job, '_close_native_resources'), patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        launch.assert_called_once_with(tracking.NATIVE_PING_HELPER, old)
        write.assert_not_called()
        self.assertEqual(self.journal.read(), old)

    def test_start_failure_drains_cleanup_confirmation(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        frames = [(protocol.HELLO, 0, b''), (protocol.ERROR, 0, (2).to_bytes(4, 'little')),
                  (protocol.CLEANED, 0, b'')]
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(transport, 'write_frame'), patch.object(protocol, 'read_frame', side_effect=frames), \
             patch.object(job, '_close_native_resources'), patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        self.assertIsNone(self.journal.read())
        self.assertEqual(job.poll()[1], 'unavailable')

    def test_recovery_ack_precedes_replacement_and_start(self):
        tracking = load_peer_tracking()
        old = {'version': 1, 'nonce': uuid.uuid4().hex, 'pid': 43, 'created': '0000000000004321'}
        self.journal.write(old)
        job = tracking._NativeElevationAttempt(Path('.'), [])
        def verify_write(handle, value):
            self.assertEqual(value, protocol.frame(protocol.START, 0))
            self.assertEqual(self.journal.read(), self.record)
        with patch.object(transport, 'open_channels', return_value=(Mock(), Mock(), None, self.record)), \
             patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
             patch.object(transport, 'write_frame', side_effect=verify_write), \
             patch.object(protocol, 'read_frame', side_effect=[(protocol.HELLO, 0, b''), (protocol.RECOVERED, 0, b''), EOFError()]), \
             patch.object(job, '_close_native_resources'), patch.object(tracking, '_record_ping_diagnostic'):
            job._run()
        self.assertEqual(self.journal.read(), self.record)

    def test_restarted_steam_reader_reenables_private_endpoints(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        job.update_endpoints([])
        self.assertTrue(job.diagnostic_counts()['endpoints_received'])
        job.poll = lambda: (False, None, None, None, False)
        tracking._upgrade_job = job
        processes = []
        for _ in range(2):
            process = Mock()
            process.stdout = io.StringIO('{"status":"active","peers":[]}\n')
            process.poll.return_value = 0
            processes.append(process)
        with patch.object(tracking, 'enabled', return_value=True), \
             patch.object(tracking.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(tracking, '_steam_path', return_value=Path('.')), \
             patch.object(tracking.subprocess, 'Popen', side_effect=processes), \
             patch.object(tracking.time, 'sleep', side_effect=[None, StopIteration]):
            with self.assertRaises(StopIteration):
                tracking._worker()
        for process in processes:
            process.stdin.write.assert_any_call('private_endpoints_on\n')
        self.assertFalse(job.diagnostic_counts()['endpoints_received'])

    def test_failed_native_job_disables_private_endpoints(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        job.poll = lambda: (True, 'unavailable', None, None, False)
        tracking._upgrade_job = job
        process = Mock()
        process.stdout = io.StringIO('{"status":"active","peers":[]}\n')
        process.poll.return_value = 0
        with patch.object(tracking, 'enabled', return_value=True), \
             patch.object(tracking.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(tracking, '_steam_path', return_value=Path('.')), \
             patch.object(tracking.subprocess, 'Popen', return_value=process), \
             patch.object(tracking.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                tracking._worker()
        process.stdin.write.assert_any_call('private_endpoints_off\n')

    def test_silent_live_pipe_does_not_prevent_cancel(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        prefix = r'\\.\pipe\EldenPingSilent-' + uuid.uuid4().hex
        security = transport._security_attributes()
        servers, clients = [], []
        try:
            for suffix in ('-data', '-cmd'):
                path = prefix + suffix
                server = win32pipe.CreateNamedPipe(path, win32pipe.PIPE_ACCESS_DUPLEX | transport._FIRST_PIPE_INSTANCE,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT |
                    win32pipe.PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, security)
                servers.append(server)
                clients.append(win32file.CreateFile(path, win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                                    0, None, win32con.OPEN_EXISTING, 0, None))
            win32pipe.SetNamedPipeHandleState(servers[0], win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT, None, None)
            with patch.object(transport, 'open_channels', return_value=(servers[0], servers[1], None, self.record)), \
                 patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
                 patch.object(tracking, '_record_ping_diagnostic'):
                job.start()
                deadline = time.monotonic() + 2
                while job.poll()[2] is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(job.poll()[2])
                job.cancel()
                job._thread.join(3)
                self.assertFalse(job._thread.is_alive())
        finally:
            job.cancel()
            for handle in servers + clients:
                try:
                    handle.Close()
                except Exception:
                    pass

    def test_synthetic_pipe_lifecycle_and_metric_merge(self):
        tracking = load_peer_tracking()
        job = tracking._NativeElevationAttempt(Path('.'), [])
        prefix = r'\\.\pipe\EldenPingTest-' + uuid.uuid4().hex
        security = transport._security_attributes()
        servers = []
        clients = []
        done = threading.Event()
        paused, resumed = threading.Event(), threading.Event()
        tokens = []
        errors = []
        try:
            for suffix in ('-data', '-cmd'):
                path = prefix + suffix
                server = win32pipe.CreateNamedPipe(path, win32pipe.PIPE_ACCESS_DUPLEX | transport._FIRST_PIPE_INSTANCE,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT |
                    win32pipe.PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, security)
                servers.append(server)
                client = win32file.CreateFile(path, win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                              0, None, win32con.OPEN_EXISTING, 0, None)
                clients.append(client)
            win32pipe.SetNamedPipeHandleState(servers[0], win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT, None, None)
            def simulated_helper():
                try:
                    transport.write_frame(clients[0], protocol.frame(protocol.HELLO, 0))
                    def read_exact(size):
                        chunks = bytearray()
                        while len(chunks) < size:
                            _, part = win32file.ReadFile(clients[1], size - len(chunks))
                            if not part:
                                break
                            chunks.extend(part)
                        return bytes(chunks)
                    token = None
                    while True:
                        kind, seq, payload = protocol.read_frame(read_exact)
                        if kind == protocol.START:
                            if self.journal.read() != self.record:
                                raise AssertionError('START preceded durable identity')
                            transport.write_frame(clients[0], protocol.frame(protocol.READY, 0))
                        elif kind == protocol.TABLE:
                            self.assertFalse(paused.is_set() and not resumed.is_set())
                            count, _ = protocol.COUNT.unpack_from(payload)
                            token = protocol.ENTRY.unpack_from(payload, protocol.COUNT.size)[0] if count else None
                            if token:
                                tokens.append(token)
                            table_seq = seq
                        elif kind in (protocol.PAUSE, protocol.RESUME):
                            self.assertIsNone(token)
                            self.assertEqual((payload, seq), (b'', table_seq))
                            if kind == protocol.PAUSE:
                                self.assertFalse(paused.is_set())
                                paused.set()
                            else:
                                self.assertTrue(paused.is_set())
                                self.assertFalse(resumed.is_set())
                                resumed.set()
                        elif kind == protocol.QUERY:
                            result = protocol.COUNT.pack(1 if token else 0, 0)
                            if token:
                                result += protocol.RESULT.pack(token, 47 if resumed.is_set() else 31, 0, 315, 27)
                            transport.write_frame(clients[0], protocol.frame(protocol.SNAPSHOT, seq, result))
                            transport.write_frame(clients[0], protocol.frame(protocol.DIAGNOSTIC, seq,
                                protocol.DIAGNOSTIC_COUNTERS.pack(12, 11, 10, 9, 8, 2)))
                        elif kind == protocol.STOP:
                            # A queued snapshot must not hide the subsequent
                            # proof that the collector stopped its session.
                            result = protocol.COUNT.pack(1 if token else 0, 0)
                            if token:
                                result += protocol.RESULT.pack(token, 31, 0, 315, 27)
                            transport.write_frame(clients[0], protocol.frame(protocol.SNAPSHOT, seq, result))
                            transport.write_frame(clients[0], protocol.frame(protocol.CLEANED, 0))
                            done.set()
                            return
                except Exception as error:
                    errors.append(type(error).__name__)
                finally:
                    for handle in clients:
                        handle.Close()
            helper = threading.Thread(target=simulated_helper, daemon=True)
            helper.start()
            job.merge([{'id': 'synthetic', 'ping': 45}])
            job.update_endpoints([{'id': 'synthetic', 'ipv4': 0x01020304, 'port': 1234}])
            with patch.object(transport, 'open_channels', return_value=(servers[0], servers[1], None, self.record)), \
                 patch.object(tracking, '_native_ping_journal', return_value=self.journal), \
                 patch.object(tracking, '_record_ping_diagnostic'):
                job.start()
                deadline = time.monotonic() + 5
                value = None
                while time.monotonic() < deadline:
                    value = job.merge([{'id': 'synthetic', 'ping': 45}])[0]
                    if value.get('ping') == 31:
                        break
                    time.sleep(.02)
                self.assertEqual(value['ping'], 31)
                self.assertEqual(value['average_ping'], 31.5)
                deadline = time.monotonic() + 5
                while job.diagnostic_counts()['etw'] is None and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertEqual(job.diagnostic_counts()['etw']['samples'], 8)
                from application.ping_flight_diagnostics import Recorder
                recorder = Recorder(Path(self.tmp.name) / 'anonymous.jsonl')
                recorder.submit(job.diagnostic_counts())
                recorder.queue.join()
                saved = json.loads(recorder.path.read_text(encoding='ascii'))
                self.assertEqual(saved['counters']['etw']['matched_receive'], 9)
                self.assertNotIn('synthetic', repr(saved))
                with patch.object(tracking, '_upgrade_job', job), patch.object(tracking, '_PING_FLIGHT_ENABLED', True):
                    diag = tracking._diagnostic()['native_ping']
                self.assertEqual({key: diag[key] for key in ('visible', 'with_endpoint', 'accepted', 'ambiguous')},
                                 {'visible': 1, 'with_endpoint': 1, 'accepted': 1, 'ambiguous': 0})
                self.assertTrue(diag['ready'])
                self.assertTrue(diag['endpoints_received'])
                self.assertTrue(diag['table_current'])
                self.assertGreater(diag['snapshots'], 0)
                self.assertEqual(diag['with_ping'], 1)
                self.assertNotIn('synthetic', repr(diag))
                self.assertNotIn(str(0x01020304), repr(diag))
                self.assertNotIn('1234', repr(diag))
                job.pause_for_game()
                job.pause_for_game()
                self.assertTrue(paused.wait(5))
                self.assertFalse(job.diagnostic_counts()['endpoints_received'])
                self.assertEqual(job.diagnostic_counts()['with_ping'], 0)
                self.assertIsNotNone(self.journal.read())
                self.assertTrue(job.resume_for_game())
                self.assertEqual(job.merge([{'id': 'synthetic', 'ping': 45}])[0]['ping'], 45)
                job.update_endpoints([{'id': 'synthetic', 'ipv4': 0x01020304, 'port': 1234}])
                self.assertTrue(resumed.wait(5))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    value = job.merge([{'id': 'synthetic', 'ping': 45}])[0]
                    if value.get('ping') == 47:
                        break
                    time.sleep(.02)
                self.assertEqual(value['ping'], 47)
                self.assertEqual(len(set(tokens)), 2)
                job.cancel()
                self.assertTrue(done.wait(5))
                helper.join(2)
                self.assertEqual(errors, [])
                job._thread.join(3)
                self.assertIsNone(self.journal.read())
        finally:
            job.cancel()
            for handle in servers + clients:
                try:
                    handle.Close()
                except Exception:
                    pass


if __name__ == '__main__':
    unittest.main()
