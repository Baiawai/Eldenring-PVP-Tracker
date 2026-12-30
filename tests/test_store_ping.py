import importlib.util
import io
import json
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from application import store_smoke


def load_peer_tracking():
    init = types.ModuleType('application.init')
    init.database_setting = 'unused.db'
    path = Path(__file__).resolve().parents[1] / 'application' / 'peer_tracking.py'
    spec = importlib.util.spec_from_file_location('application._peer_tracking_test', path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'application.init': init}):
        spec.loader.exec_module(module)
    return module


class StorePingTests(unittest.TestCase):
    def setUp(self):
        self.peers = load_peer_tracking()

    def test_advanced_sample_id_stays_local_and_only_counts_new_etw_replies(self):
        p = self.peers
        peer = dict(id='76561198000000001', ping=32, quality=.99)
        job = p._ElevationAttempt('unused', [])
        job.merge([peer])
        for counter in (1, 1, 2, 2, 3, 4, 5):
            job._observe({'status': 'active', 'ping_mode': 'active',
                          'peers': [dict(peer, ping=41, ping_sample=counter)]})
            merged = job.merge([peer])
            clean = p._peer_cache.update(merged)
            self.assertNotIn('ping_sample', clean[0])
            summary = p._peer_cache.display_peers(clean)[0]['network']
            self.assertEqual(summary['samples'], counter)
        self.assertEqual(summary['risk'], 0)
        job._observe({'status': 'game_closed'})
        self.assertEqual(job.merge([peer]), [peer])

    def test_start_requests_elevation_without_stopping_the_reader(self):
        p = self.peers
        for store in (False, True):
            with self.subTest(store=store):
                process = Mock()
                p._process = process
                p._ask_elevation = p._auto_ping_pending = False
                with patch.object(p, 'STORE_BUILD', store), patch.object(p, 'enabled', return_value=True), \
                     patch.object(p, 'snapshot') as snapshot:
                    self.assertTrue(p.request_auto_ping())
                snapshot.assert_called_once()
                process.terminate.assert_not_called()
                self.assertTrue(p._ask_elevation)
                self.assertTrue(p._auto_ping_pending)

    def test_store_manual_ping_can_retry_without_stopping_the_reader(self):
        p = self.peers
        process = Mock()
        p._process = process
        with patch.object(p, 'STORE_BUILD', True), patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1):
            self.assertTrue(p.activate_ping())
        process.terminate.assert_not_called()
        self.assertTrue(p._ask_elevation)

    def test_store_preserves_reported_ping_mode(self):
        p = self.peers
        with patch.object(p, 'STORE_BUILD', True):
            for status in ('starting', 'disabled', 'game_closed', 'waiting_log', 'active', 'helper_error'):
                with self.subTest(status=status):
                    p._publish(status, ping_mode='admin_required')
                    self.assertEqual(p._snapshot['ping_mode'], 'admin_required')

    def test_log_activity_expires_even_if_helper_stops_emitting(self):
        p = self.peers
        p._set_log_diagnostic('receiving', receiving_until=100.0)
        auto = types.SimpleNamespace(status=lambda: 'requested')
        with patch.dict(sys.modules, {'application.steam_log_auto': auto}), \
             patch.object(p.time, 'monotonic', return_value=99.0):
            self.assertEqual(p._diagnostic(), {'log': 'receiving', 'auto': 'requested'})
        with patch.dict(sys.modules, {'application.steam_log_auto': auto}), \
             patch.object(p.time, 'monotonic', return_value=100.0):
            self.assertEqual(p._diagnostic(), {'log': 'waiting', 'auto': 'requested'})

    def test_log_activation_diagnostic_contains_only_the_safe_detail(self):
        p = self.peers
        detail = {'stage': 'elevation', 'reason': 'failed', 'code': 740}
        auto = types.SimpleNamespace(status=lambda: 'failed', diagnostic_detail=lambda: detail)
        p._set_log_diagnostic('waiting')
        with patch.dict(sys.modules, {'application.steam_log_auto': auto}):
            self.assertEqual(p._diagnostic(), {'log': 'waiting', 'auto': 'failed', 'auto_detail': detail})

    def test_frozen_smoke_exercises_automatic_request_without_launching_helper(self):
        p = self.peers
        with patch.object(p, 'STORE_BUILD', True):
            self.assertTrue(store_smoke.ping_automatic_request(p))
            with patch.object(p, 'request_auto_ping', return_value=False):
                self.assertFalse(store_smoke.ping_automatic_request(p))
            with patch.object(p, 'request_auto_ping', side_effect=AssertionError('unsafe')):
                self.assertFalse(store_smoke.ping_automatic_request(p))
        with patch.object(p, 'STORE_BUILD', False):
            self.assertFalse(store_smoke.ping_automatic_request(p))

    def test_manual_request_is_available_and_can_retry(self):
        p = self.peers
        p._last_elevation_failure = 'denied'
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1):
            self.assertTrue(p.activate_ping())
        self.assertTrue(p._ask_elevation)
        self.assertIsNone(p._last_elevation_failure)

    def test_auto_cancel_during_uac_preserves_reader_and_cancels_pending_helper(self):
        p = self.peers
        process, job = Mock(), Mock()
        p._process, p._upgrade_job = process, job
        p._auto_ping_pending = True
        p.cancel_auto_ping()
        job.cancel.assert_called_once()
        process.terminate.assert_not_called()
        self.assertIsNone(p._upgrade_job)
        self.assertFalse(p._auto_ping_pending)

    def test_stop_does_not_cancel_an_already_active_ping_helper(self):
        p = self.peers
        job = Mock()
        p._upgrade_job = job
        p._auto_ping_pending = False
        p.cancel_auto_ping()
        job.cancel.assert_not_called()
        self.assertIs(p._upgrade_job, job)

    def test_game_close_cancels_auxiliary_helper_without_tracking(self):
        p = self.peers
        job = Mock()
        p._upgrade_job = job
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=0), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        job.cancel.assert_called_once()
        self.assertIsNone(p._upgrade_job)
        self.assertFalse(p._ask_elevation)

    def _run_game_sessions(self, p, sessions, start):
        """One worker, one monitoring session. None represents an absent game window."""
        readers = []
        for lines in sessions:
            if lines is not None:
                reader = Mock()
                reader.stdout = lines
                reader.wait.return_value = 0
                readers.append(reader)
        with patch.object(p, 'enabled', return_value=True), patch.object(p, 'snapshot'), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW',
                          side_effect=[int(lines is not None) for lines in sessions]), \
             patch.object(p, '_steam_path', return_value=Path('synthetic')), \
             patch.object(p, '_observe_log'), patch.object(p, 'country_code', return_value=None), \
             patch.object(p, '_start_steam_helper', side_effect=readers) as launch, \
             patch.object(p._ElevationAttempt, 'start', start), \
             patch.object(p.time, 'sleep', side_effect=[None] * (len(sessions) - 1) + [StopIteration]):
            self.assertTrue(p.request_auto_ping())
            with self.assertRaises(StopIteration):
                p._worker()
            self.assertEqual(launch.call_count, len(readers))
        return readers

    def test_auto_ping_resumes_with_fresh_samples_after_game_exit_and_crash(self):
        for store in (False, True):
            with self.subTest(store=store):
                p = load_peer_tracking()
                p.STORE_BUILD = store
                jobs, readings = [], []
                peer = {'id': '76561198000000001', 'ping': 42}
                active = json.dumps({'status': 'active', 'peers': [peer]})

                def start(job):
                    jobs.append(job)
                    return True

                def session(ping, *, closed=False):
                    yield '{"status":"waiting_log"}'
                    yield active
                    job = p._upgrade_job
                    self.assertIsNotNone(job)
                    if store:
                        self.assertFalse(job.diagnostic_counts()['endpoints_received'])
                        yield json.dumps({'type': 'private_endpoints', 'peers': [
                            {'id': peer['id'], 'ipv4': 1, 'port': 2}]})
                        self.assertTrue(job.diagnostic_counts()['endpoints_received'])
                        # The native pipe test exercises the binary decoder.
                        job._last_line_at = p.time.monotonic()
                        job._active = True
                        job._metrics = {peer['id']: (job._last_line_at, {'ping': ping})}
                    else:
                        job._observe({'status': 'active', 'ping_mode': 'active', 'peers': [dict(peer, ping=ping)]})
                    yield active
                    if closed:
                        yield '{"status":"game_closed"}'
                        self.assertTrue(job._game_paused)
                        self.assertFalse(job._metrics)
                        self.assertFalse(p._ask_elevation)
                    if not store:
                        job._observe({'status': 'game_closed'})

                p._observer = lambda status, peers, owner: readings.extend(item['ping'] for item in peers)
                # Restart before the next window check, then lose the reader
                # without a final message and leave the game closed for two polls.
                readers = self._run_game_sessions(p, [session(17, closed=True), session(23),
                                                       None, None, session(31)], start)
                self.assertEqual(readings, [42, 17, 42, 23, 42, 31])
                self.assertEqual(len(jobs), 1)
                self.assertFalse(jobs[0]._cancelled)
                self.assertFalse(jobs[0]._game_paused)
                self.assertIs(p._upgrade_job, jobs[0])
                self.assertFalse(p._auto_ping_pending)
                for reader in readers:
                    if store:
                        reader.stdin.write.assert_called_once_with('private_endpoints_on\n')
                    else:
                        reader.stdin.write.assert_not_called()
                if store:
                    self.assertTrue(all(not job.diagnostic_counts()['endpoints_received'] for job in jobs))

    def test_no_automatic_relaunch_after_stop_or_refusal(self):
        for action in ('stop', 'stop_while_closed', 'denied', 'denied_while_closed'):
            with self.subTest(action=action):
                p = load_peer_tracking()
                jobs = []
                active = '{"status":"active","peers":[]}'

                def start(job):
                    jobs.append(job)
                    if action == 'denied':
                        job._fail(p.pywintypes.error(1223, 'ShellExecuteEx', 'cancelled'))
                    elif action != 'denied_while_closed':
                        job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []})
                    return True

                def first_session():
                    yield active
                    if action == 'stop':
                        p.cancel_auto_ping()
                    yield '{"status":"game_closed"}'
                    if action == 'stop_while_closed':
                        p.cancel_auto_ping()
                    if action == 'denied_while_closed':
                        jobs[0]._fail(p.pywintypes.error(1223, 'ShellExecuteEx', 'cancelled'))

                self._run_game_sessions(p, [first_session(), None, io.StringIO(active)], start)
                self.assertEqual(len(jobs), 1)
                self.assertFalse(p._ask_elevation)
                self.assertIsNone(p._upgrade_job)

    def test_disabling_peer_detection_clears_automatic_restart(self):
        p = self.peers
        with patch.object(p, 'database_setting', ':memory:'), patch.object(p, 'snapshot'):
            p.request_auto_ping()
            p.set_enabled(False)
            p.set_enabled(True)
            p._game_closed()
        self.assertFalse(p._ask_elevation)
        self.assertFalse(p._auto_ping_pending)

    def test_late_refusal_does_not_cancel_a_new_tracking_session(self):
        p = self.peers
        with patch.object(p, 'enabled', return_value=True), patch.object(p, 'snapshot'):
            p.request_auto_ping()
            old = p._upgrade_job = p._NativeElevationAttempt(Path('.'), [])
            p.cancel_auto_ping()
            p.request_auto_ping()
            old._fail(p.pywintypes.error(1223, 'ShellExecuteEx', 'cancelled'))
        self.assertTrue(p._ask_elevation)
        self.assertTrue(p._auto_ping_pending)
        self.assertIsNone(p._last_elevation_failure)

    def test_game_closure_rearms_ping_even_if_auxiliary_exited_first(self):
        p = self.peers
        jobs = []
        active = '{"status":"active","peers":[]}'

        def start(job):
            jobs.append(job)
            job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []})
            return True

        def session():
            yield active
            jobs[0]._fail(OSError('synthetic EOF'))
            yield active
            self.assertIsNone(p._upgrade_job)
            yield '{"status":"game_closed"}'

        self._run_game_sessions(p, [session(), io.StringIO(active)], start)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(p._snapshot['ping_mode'], 'active')

    def test_lost_idle_collector_is_replaced_once_on_return(self):
        p = self.peers
        p.STORE_BUILD = True
        active = '{"status":"active","peers":[]}'
        jobs = []

        def start(job):
            jobs.append(job)
            job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []})
            return True

        def first_session():
            yield active
            yield '{"status":"game_closed"}'
            jobs[0]._fail(OSError('synthetic EOF'))

        self._run_game_sessions(p, [first_session(), None, None, io.StringIO(active)], start)
        self.assertEqual(len(jobs), 2)
        self.assertTrue(jobs[0]._cancelled)
        self.assertIs(p._upgrade_job, jobs[1])

    def test_native_restart_waits_for_journal_release(self):
        p = self.peers
        job = p._NativeElevationAttempt(Path('.'), [])
        journal = job._journal = Mock()
        p._active_ping_attempts.add(job)
        job._cleanup_pending = True
        job._release_if_finished(worker=True)
        journal.release.assert_not_called()
        journal.release.side_effect = lambda: self.assertIn(job, p._active_ping_attempts)
        job._release_if_finished(cleanup=True)
        journal.release.assert_called_once()
        self.assertNotIn(job, p._active_ping_attempts)

    def test_shell_elevation_initializes_com_and_releases_it_on_refusal(self):
        p = self.peers
        first, second = Mock(), Mock()
        calls = []
        denied = p.pywintypes.error(1223, 'ShellExecuteEx', 'cancelled')
        with patch.object(p.win32pipe, 'CreateNamedPipe', side_effect=[first, second]), \
             patch.object(p.pythoncom, 'CoInitializeEx', side_effect=lambda *_: calls.append('init')), \
             patch.object(p.pythoncom, 'CoUninitialize', side_effect=lambda: calls.append('uninit')), \
             patch.object(p.shell, 'ShellExecuteEx', side_effect=denied):
            with self.assertRaises(p.pywintypes.error):
                p._elevated_stream(Path('synthetic-log'))
        self.assertEqual(calls, ['init', 'uninit'])
        first.Close.assert_called_once()
        second.Close.assert_called_once()

    def test_second_pipe_failure_closes_first_without_requesting_uac(self):
        p = self.peers
        first = Mock()
        with patch.object(p.win32pipe, 'CreateNamedPipe', side_effect=[first, OSError('synthetic')]), \
             patch.object(p.shell, 'ShellExecuteEx') as shell:
            with self.assertRaises(OSError):
                p._elevated_stream(Path('synthetic-log'))
        first.Close.assert_called_once()
        shell.assert_not_called()

    def test_elevated_cleanup_requests_shutdown_and_waits_before_fallback(self):
        p = self.peers
        stream, process, commands = Mock(), Mock(), Mock()
        events = []
        with patch.object(p.win32file, 'WriteFile', side_effect=lambda *a: events.append(('write', a))), \
             patch.object(p.win32event, 'WaitForSingleObject',
                          side_effect=lambda *a: events.append(('wait', a)) or p.win32event.WAIT_OBJECT_0), \
             patch.object(p.win32process, 'TerminateProcess') as terminate:
            p._close_elevated_resources((stream, process, commands))
        self.assertEqual(events[0], ('write', (commands, b'__shutdown__\n')))
        self.assertEqual(events[1], ('wait', (process, 10000)))
        terminate.assert_not_called()
        commands.Close.assert_called_once()
        stream.Close.assert_called_once()
        process.Close.assert_called_once()

    def test_denied_termination_blocks_new_helpers_until_exit_is_confirmed(self):
        p = self.peers
        stream, process, commands = Mock(), Mock(), Mock()
        denied = p.pywintypes.error(5, 'TerminateProcess', 'private detail')
        waiting, release, reaped = threading.Event(), threading.Event(), threading.Event()
        def wait(handle, timeout):
            if timeout == p.win32event.INFINITE:
                waiting.set()
                release.wait(2)
                reaped.set()
                return p.win32event.WAIT_OBJECT_0
            return p.win32event.WAIT_TIMEOUT
        with patch.object(p.win32file, 'WriteFile'), \
             patch.object(p.win32event, 'WaitForSingleObject', side_effect=wait), \
             patch.object(p.win32process, 'TerminateProcess', side_effect=denied) as terminate, \
             patch.object(p.logging, 'getLogger') as logger:
            try:
                p._close_elevated_resources((stream, process, commands))
                self.assertTrue(waiting.wait(2))
                with p._lock:
                    self.assertTrue(p._pending_ping_processes)
                process.Close.assert_not_called()
            finally:
                release.set()
            self.assertTrue(reaped.wait(2))
            for _ in range(100):
                with p._lock:
                    if not p._pending_ping_processes:
                        break
                threading.Event().wait(.01)
            with p._lock:
                self.assertFalse(p._pending_ping_processes)
        terminate.assert_called_once_with(process, 0)
        commands.Close.assert_called_once()
        stream.Close.assert_called_once()
        process.Close.assert_called_once()
        self.assertNotIn('private detail', str(logger.mock_calls))

    def test_successful_termination_still_requires_confirmed_exit(self):
        p = self.peers
        process, commands = Mock(), Mock()
        with patch.object(p.win32file, 'WriteFile'), \
             patch.object(p.win32event, 'WaitForSingleObject',
                          side_effect=[p.win32event.WAIT_TIMEOUT, p.win32event.WAIT_TIMEOUT]), \
             patch.object(p.win32process, 'TerminateProcess') as terminate, \
             patch.object(p, '_defer_ping_process_cleanup') as defer:
            p._stop_elevated_helper(process, commands)
        terminate.assert_called_once_with(process, 0)
        defer.assert_called_once_with(process)
        process.Close.assert_not_called()

    def test_reaper_keeps_guard_when_windows_cannot_confirm_exit(self):
        p = self.peers
        process, token = Mock(), object()
        p._pending_ping_processes.add(token)
        with patch.object(p.win32event, 'WaitForSingleObject', side_effect=OSError('synthetic')):
            p._reap_ping_process(process, token)
        process.Close.assert_called_once()
        self.assertIn(token, p._pending_ping_processes)

    def test_pipe_failure_after_elevation_stops_the_started_helper(self):
        p = self.peers
        data, commands, process = Mock(), Mock(), Mock()
        failure = p.pywintypes.error(5, 'ConnectNamedPipe', 'private detail')
        with patch.object(p.win32pipe, 'CreateNamedPipe', side_effect=[data, commands]), \
             patch.object(p.pythoncom, 'CoInitializeEx'), patch.object(p.pythoncom, 'CoUninitialize'), \
             patch.object(p.shell, 'ShellExecuteEx', return_value={'hProcess': process}), \
             patch.object(p.win32pipe, 'ConnectNamedPipe', side_effect=failure), \
             patch.object(p.win32file, 'WriteFile') as write, \
             patch.object(p.win32event, 'WaitForSingleObject',
                          side_effect=[p.win32event.WAIT_TIMEOUT, p.win32event.WAIT_OBJECT_0]), \
             patch.object(p.win32process, 'TerminateProcess') as terminate:
            with self.assertRaises(p.pywintypes.error):
                p._elevated_stream(Path('synthetic-log'))
        data.Close.assert_called_once()
        commands.Close.assert_called_once()
        process.Close.assert_called_once()
        write.assert_called_once_with(commands, b'__shutdown__\n')
        terminate.assert_called_once_with(process, 0)
        self.assertEqual(p._diagnostic()['ping_detail'], {'stage': 'connect_data_pipe', 'reason': 'failed', 'code': 5})

    def test_helper_etw_diagnostic_accepts_only_fixed_stage_and_numeric_code(self):
        p = self.peers
        diagnostic = json.dumps({'type': 'ping_diagnostic', 'stage': 'etw_start', 'code': -2147024891,
                                 'message': 'sensitive text is ignored'})
        unavailable = json.dumps({'status': 'active', 'ping_mode': 'unavailable', 'peers': []})
        resources = (io.StringIO(diagnostic + '\n' + unavailable + '\n'), Mock(), Mock())
        with patch.object(p, '_elevated_stream', return_value=resources), \
             patch.object(p, '_close_elevated_resources'):
            job = p._ElevationAttempt(Path('synthetic-log'), [])
            job._run()
        self.assertEqual(p._diagnostic()['ping_detail'], {'stage': 'etw_start', 'reason': 'failed', 'code': 2147942405})
        self.assertEqual(job.poll()[:2], (True, 'unavailable'))

    def test_etw_failure_is_terminal_even_when_helper_is_waiting_for_log(self):
        p = self.peers
        failure = json.dumps({'type': 'ping_diagnostic', 'stage': 'etw_start', 'code': 5})
        waiting = json.dumps({'status': 'waiting_log', 'ping_mode': 'unavailable', 'peers': []})
        resources = (io.StringIO(failure + '\n' + waiting + '\n'), Mock(), Mock())
        with patch.object(p, '_elevated_stream', return_value=resources), \
             patch.object(p, '_close_elevated_resources') as close:
            job = p._ElevationAttempt(Path('synthetic-log'), [])
            job._run()
        self.assertEqual(job.poll()[:2], (True, 'unavailable'))
        self.assertEqual(p._diagnostic()['ping_detail'], {'stage': 'etw_start', 'reason': 'failed', 'code': 5})
        close.assert_called_once_with(resources)

    def test_unavailable_ping_is_terminal_even_before_log_is_active(self):
        p = self.peers
        job = p._ElevationAttempt(Path('synthetic-log'), [])
        with self.assertRaises(OSError):
            job._observe({'status': 'waiting_log', 'ping_mode': 'unavailable', 'peers': []})

    def test_cancel_before_uac_returns_disposes_the_late_helper(self):
        p = self.peers
        entered, release = threading.Event(), threading.Event()
        resources = (Mock(), Mock(), Mock())
        def delayed(*_):
            entered.set()
            self.assertTrue(release.wait(2))
            return resources
        with patch.object(p, '_elevated_stream', side_effect=delayed), \
             patch.object(p, '_close_elevated_resources') as close:
            job = p._ElevationAttempt(Path('.'), [])
            job.start()
            self.assertTrue(entered.wait(2))
            job.cancel()
            release.set()
            job._thread.join(2)
            self.assertFalse(job._thread.is_alive())
            close.assert_called_once_with(resources)

    def test_cancel_before_start_never_opens_uac(self):
        p = self.peers
        job = p._ElevationAttempt(Path('.'), [])
        job.cancel()
        with patch.object(p, '_elevated_stream') as elevated:
            self.assertFalse(job.start())
        elevated.assert_not_called()

    def test_cancel_connected_upgrade_does_not_block_tracking_stop(self):
        p = self.peers
        entered, release, completed = threading.Event(), threading.Event(), threading.Event()
        resources = (Mock(), Mock(), Mock())
        def delayed_close(value):
            self.assertEqual(value, resources)
            entered.set()
            release.wait(2)
            completed.set()
        job = p._ElevationAttempt(Path('.'), [])
        job._resources = resources
        with patch.object(p, '_close_elevated_resources', side_effect=delayed_close):
            try:
                job.cancel()
                self.assertTrue(entered.wait(2))
                self.assertFalse(completed.is_set())
            finally:
                release.set()
            self.assertTrue(completed.wait(2))

    def test_retired_attempt_remains_registered_until_async_cleanup_finishes(self):
        p = self.peers
        reading, reader_release, cleaning, cleanup_release, cleanup_done = (threading.Event() for _ in range(5))
        class BlockingStream:
            def __iter__(self):
                reading.set()
                reader_release.wait(2)
                return iter(())
        resources = (BlockingStream(), Mock(), Mock())
        def delayed_close(value):
            self.assertEqual(value, resources)
            cleaning.set()
            reader_release.set()
            cleanup_release.wait(2)
            cleanup_done.set()
        with patch.object(p, '_elevated_stream', return_value=resources), \
             patch.object(p, '_close_elevated_resources', side_effect=delayed_close):
            job = p._ElevationAttempt(Path('.'), [])
            try:
                self.assertTrue(job.start())
                self.assertTrue(reading.wait(2))
                job.cancel()
                self.assertTrue(cleaning.wait(2))
                job._thread.join(2)
                self.assertFalse(job._thread.is_alive())
                with p._lock:
                    self.assertIn(job, p._active_ping_attempts)
            finally:
                cleanup_release.set()
            self.assertTrue(cleanup_done.wait(2))
            for _ in range(100):
                with p._lock:
                    if job not in p._active_ping_attempts:
                        break
                threading.Event().wait(.01)
            with p._lock:
                self.assertNotIn(job, p._active_ping_attempts)

    def test_worker_defers_a_new_elevation_until_retired_helper_cleanup(self):
        p = self.peers
        p._ask_elevation = True
        retired = object()
        p._active_ping_attempts.add(retired)
        line = '{"status":"active","ping_mode":"admin_required","peers":[]}\n'
        process = Mock()
        process.stdout = io.StringIO(line)
        process.poll.return_value = 0
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p, '_ElevationAttempt') as attempt, \
             patch.object(p.subprocess, 'Popen', return_value=process), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        attempt.assert_not_called()
        self.assertTrue(p._ask_elevation)

    def test_worker_defers_elevation_while_process_exit_is_unconfirmed(self):
        p = self.peers
        p._ask_elevation = True
        p._pending_ping_processes.add(object())
        process = Mock()
        process.stdout = io.StringIO('{"status":"active","ping_mode":"admin_required","peers":[]}\n')
        process.poll.return_value = 0
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p, '_ElevationAttempt') as attempt, \
             patch.object(p.subprocess, 'Popen', return_value=process), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        attempt.assert_not_called()
        self.assertTrue(p._ask_elevation)

    def test_advanced_metrics_never_replace_peer_identity_or_host_evidence(self):
        p = self.peers
        job = p._ElevationAttempt(Path('.'), [])
        normal = {'id': '76561198000000001', 'name': 'Host', 'lobby_owner': True, 'ping': 42}
        job.merge([normal])
        auxiliary = {'id': normal['id'], 'name': 'Ignored', 'lobby_owner': False,
                     'ping': 10, 'average_ping': 11, 'jitter': 2}
        job._observe({'status': 'active', 'ping_mode': 'active', 'peers': [auxiliary]})
        result = job.merge([normal])[0]
        self.assertEqual(result['name'], 'Host')
        self.assertIs(result['lobby_owner'], True)
        self.assertEqual((result['ping'], result['average_ping'], result['jitter']), (10, 11, 2))

    def test_reconnected_id_does_not_receive_a_previous_sessions_samples(self):
        p = self.peers
        job = p._ElevationAttempt(Path('.'), [])
        normal = {'id': '76561198000000001', 'ping': 42}
        def observation(peers):
            return {'status': 'active', 'ping_mode': 'active', 'peers': peers}
        old = {'id': normal['id'], 'ping': 10, 'average_ping': 11}
        job.merge([normal]); job._observe(observation([old]))
        self.assertEqual(job.merge([normal])[0]['ping'], 10)
        job.merge([]); job.merge([normal])  # Normal reader sees disconnect and reconnect.
        job._observe(observation([old]))  # Auxiliary missed the brief disconnect.
        self.assertEqual(job.merge([normal])[0]['ping'], 42)
        job._observe(observation([]))  # Auxiliary confirms absence and resets samples.
        job._observe(observation([{'id': normal['id'], 'ping': 20}]))
        self.assertEqual(job.merge([normal])[0]['ping'], 20)

    def test_stale_auxiliary_samples_fall_back_to_steam_ping(self):
        p = self.peers
        job = p._ElevationAttempt(Path('.'), [])
        peer = {'id': '76561198000000001', 'ping': 42}
        with patch.object(p.time, 'monotonic', return_value=100):
            job.merge([peer])
            job._observe({'status':'active', 'ping_mode':'active', 'peers':[{'id':peer['id'], 'ping':10}]})
        with patch.object(p.time, 'monotonic', return_value=106):
            self.assertEqual(job.merge([peer])[0]['ping'], 42)

    def test_unavailable_advanced_monitor_does_not_replace_ordinary_reader(self):
        p = self.peers
        p._ask_elevation = p._auto_ping_pending = True
        peer = {'id': '76561198000000001', 'name': 'Test', 'ping': 42}
        normal = json.dumps({'status': 'active', 'ping_mode': 'admin_required', 'peers': [peer]}) + '\n'
        unavailable = json.dumps({'status': 'active', 'ping_mode': 'unavailable', 'peers': [peer]}) + '\n'
        process = Mock()
        process.stdout = io.StringIO(normal * 3)
        process.poll.return_value = 0
        advanced = (io.StringIO(unavailable), Mock(), Mock())
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p, '_elevated_stream', return_value=advanced), \
             patch.object(p, '_close_elevated_resources') as close, \
             patch.object(p._ElevationAttempt, 'start', lambda job: (job._run() or True)), \
             patch.object(p.subprocess, 'Popen', return_value=process), \
             patch.object(p, 'country_code', return_value=None), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        close.assert_called_once_with(advanced)
        process.terminate.assert_not_called()
        self.assertEqual(p._snapshot['status'], 'active')
        self.assertEqual(p._snapshot['ping_mode'], 'unavailable')
        self.assertEqual(p._snapshot['peers'][0]['ping'], 42)

    def test_refusal_keeps_active_peers_and_ordinary_reader(self):
        p = self.peers
        p._ask_elevation = True
        denied = p.pywintypes.error(1223, 'ShellExecuteEx', 'cancelled')
        line = '{"status":"active","ping_mode":"admin_required","peers":[{"id":"76561198000000001","name":"Test","ping":42}]}\n'
        stream = io.StringIO(line * 3)
        process = Mock()
        process.stdout = stream
        process.poll.return_value = 0
        published = []
        p._observer = lambda status, peers, owner: published.append((status, [peer['id'] for peer in peers]))
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p, '_elevated_stream', side_effect=denied) as elevated, \
             patch.object(p._ElevationAttempt, 'start', lambda job: (job._run() or True)), \
             patch.object(p.subprocess, 'Popen', return_value=process) as fallback, \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        elevated.assert_called_once()
        fallback.assert_called_once()
        self.assertEqual(p._snapshot['status'], 'active')
        self.assertEqual(p._snapshot['ping_mode'], 'denied')
        self.assertTrue(all(status != 'helper_error' for status, _ in published))
        self.assertTrue(all(ids == ['76561198000000001'] for status, ids in published if status == 'active'))
        process.terminate.assert_not_called()
        self.assertFalse(p._ask_elevation)

    def test_blind_normal_reader_retires_auxiliary_samples(self):
        p = self.peers
        peer = {'id': '76561198000000001', 'name': 'Test', 'ping': 42}
        active = json.dumps({'status': 'active', 'ping_mode': 'admin_required', 'peers': [peer]}) + '\n'
        malformed = json.dumps({'status': 'active', 'peers': 'invalid'}) + '\n'
        process = Mock()
        process.stdout = io.StringIO(active + malformed + active)
        process.poll.return_value = 0
        merged = []
        class FakeAuxiliary:
            _STALE_SECONDS = 5
            def poll(self): return False, None, 100, 100, True
            def merge(self, peers):
                merged.append([item['id'] for item in peers])
                return peers
            def cancel(self): pass
        p._upgrade_job = FakeAuxiliary()
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p.subprocess, 'Popen', return_value=process), \
             patch.object(p, 'country_code', return_value=None), \
             patch.object(p.time, 'monotonic', return_value=100), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        self.assertEqual(merged[:3], [[peer['id']], [], [peer['id']]])

    def test_approved_auxiliary_adds_ping_without_changing_lobby_owner(self):
        p = self.peers
        p._ask_elevation = True
        peer = {'id': '76561198000000001', 'name': 'Test', 'ping': 42}
        normal = json.dumps({'status': 'active', 'ping_mode': 'admin_required', 'peers': [peer],
                             'lobby_owner_observed': True, 'lobby_owner_seen_at': 200,
                             'lobby_owner_is_local': False, 'lobby_owner_revision': 17}) + '\n'
        process = Mock()
        process.stdout = io.StringIO(normal * 2)
        process.poll.return_value = 0
        class LiveAuxiliary:
            _STALE_SECONDS = 5
            def __init__(self, path, seeds): pass
            def start(self): return True
            def poll(self): return False, None, 100, 100, True
            def merge(self, peers): return [dict(item, ping=15, average_ping=16) for item in peers]
            def cancel(self): pass
        published = []
        p._observer = lambda status, peers, owner: published.append((status, [item['id'] for item in peers], owner))
        with patch.object(p, 'enabled', return_value=True), \
             patch.object(p.ctypes.windll.user32, 'FindWindowW', return_value=1), \
             patch.object(p, '_steam_path', return_value=Path('.')), \
             patch.object(p, '_ElevationAttempt', LiveAuxiliary), \
             patch.object(p.subprocess, 'Popen', return_value=process), \
             patch.object(p, 'country_code', return_value=None), \
             patch.object(p.time, 'monotonic', return_value=100), \
             patch.object(p.time, 'time', return_value=200), \
             patch.object(p.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                p._worker()
        self.assertEqual(p._snapshot['status'], 'active')
        self.assertEqual(p._snapshot['ping_mode'], 'active')
        self.assertEqual(p._snapshot['peers'][0]['ping'], 15)
        self.assertEqual(p._snapshot['lobby_owner_revision'], 17)
        self.assertTrue(all(status != 'helper_error' for status, _, _ in published))
        self.assertTrue(all(ids == [peer['id']] and owner['revision'] == 17
                            for status, ids, owner in published if status == 'active'))
        process.terminate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
