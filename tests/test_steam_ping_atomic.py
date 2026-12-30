"""Ping writes run off the tracker lock and preserve observation ownership."""
import importlib.util
import json
import os
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flask import Flask


A = '76561198000000001'
B = '76561198000000002'


class PingAtomicWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = tempfile.TemporaryDirectory(prefix='ping-atomic-env-')
        cls.env_patch = patch.dict(os.environ, {'APPDATA': cls.environment.name, 'LOCALAPPDATA': cls.environment.name})
        cls.env_patch.start()
        import __main__
        cls.app_patch = patch.object(__main__, 'app', getattr(__main__, 'app', Flask('ping-atomic')), create=True)
        cls.app_patch.start()
        from application import detection_history
        cls.detection = detection_history

    @classmethod
    def tearDownClass(cls):
        cls.app_patch.stop()
        cls.env_patch.stop()
        cls.environment.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ping-atomic-db-')
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'history.sqlite'
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, mode TEXT, metadata BLOB, character_id TEXT, message BLOB)')
        self.provenance = {'_directory_character': 'character-a', '_directory_origin': 'origin-a'}
        self.current_provenance = dict(self.provenance)
        self.notifications = []
        import application
        patches = [
            patch.object(self.detection, '_connect', side_effect=lambda: sqlite3.connect(self.path)),
            patch.object(self.detection, 'encrypt_value', side_effect=lambda value: value.encode('utf-8')),
            patch.object(self.detection, 'decrypt_value', side_effect=lambda value: value),
            patch.object(application, 'steam_observation_sync', types.SimpleNamespace(notify=self.notifications.append), create=True),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        fake_online = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.RLock())
        self.online_patch = patch.dict(sys.modules, {'application.online_leaderboard': fake_online})
        self.online_patch.start()
        self.addCleanup(self.online_patch.stop)
        self.online = fake_online
        sequence = [0]
        def record(message, mode, kind, metadata, **kwargs):
            sequence[0] += 1
            ident = sequence[0]
            with closing(sqlite3.connect(self.path)) as con, con:
                con.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)',
                            (ident, kind, mode, json.dumps(metadata).encode(), 'character-a', b'synthetic'))
            return ident
        detection = types.ModuleType('application.detection_history')
        detection.record_detection = record
        detection.update_detection = self.detection.update_detection
        detection.store_steam_peer_ping = self.detection.store_steam_peer_ping
        spec = importlib.util.spec_from_file_location('application._test_ping_worker_history',
                    Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        self.history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(self.history)
        self.history._directory_metadata = lambda _: dict(self.current_provenance)
        self.history._ping_current_provenance = lambda _: dict(self.current_provenance)
        self.namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')

    def tearDown(self):
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))

    def observe(self, *peers):
        self.history.observe('active', list(peers), 'Invasion', namespace=self.namespace)

    def observe_defense(self, *peers):
        self.history.observe('active', list(peers), 'Defense', namespace=self.namespace)

    def observe_unknown(self, *peers):
        self.history.observe('active', list(peers), 'Unknown', namespace=self.namespace)

    @staticmethod
    def peer(sid, ping):
        return {'id': sid, 'name': 'Synthetic', 'ping': ping}

    def read(self, ident):
        with closing(sqlite3.connect(self.path)) as con:
            return json.loads(con.execute('SELECT metadata FROM detection_history WHERE id=?', (ident,)).fetchone()[0])

    def begin(self):
        self.observe(self.peer(A, None), self.peer(B, None))
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        return self.history._pvp_encounter

    def test_departure_and_reconnection_keep_independent_measures(self):
        session = self.begin()
        first_id = session['participants'][A]['id']
        self.observe(self.peer(A, 20), self.peer(B, 300))
        self.observe(self.peer(B, 200))
        self.history._ping_queue.join()
        self.assertEqual(self.read(first_id)['average_ping_ms'], 20)
        self.assertNotIn('outcome', self.read(first_id))
        self.observe(self.peer(A, 60), self.peer(B, 100))
        second_id = session['participants'][A]['id']
        self.assertNotEqual(first_id, second_id)
        self.history.finish_pvp_encounter('no_result', '2026-12-03 10:00:00', 'Invasion')
        self.history._ping_queue.join()
        self.assertEqual(self.read(first_id)['average_ping_ms'], 20)
        self.assertEqual(self.read(second_id)['average_ping_ms'], 60)
        self.assertEqual(self.read(session['participants'][B]['id'])['average_ping_ms'], 200)
        self.assertNotIn('tracker_outcome', self.read(second_id))

    def test_defense_samples_allies_before_and_between_invasions(self):
        # A cooperator can arrive before an invader, and the same world can
        # remain open after a victory without an active combat object.
        self.observe_defense(self.peer(A, 20))
        initial_id = self.history._known[A]['id']
        self.history._ping_queue.join()
        self.assertEqual(self.read(initial_id)['average_ping_ms'], 20)
        self.assertNotIn('outcome', self.read(initial_id))
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        first = self.history._pvp_encounter
        self.assertEqual(first['participants'][A]['id'], initial_id)
        self.observe_defense(self.peer(A, 40))
        self.history.finish_pvp_encounter('victory', '2026-12-03 10:00:00', 'Defense')
        self.assertIsNone(self.history._pvp_encounter)
        self.observe_defense(self.peer(A, 60), self.peer(B, 100))
        ally_id = self.history._known[B]['id']
        self.history._ping_queue.join()
        self.assertEqual(self.read(ally_id)['average_ping_ms'], 100)
        self.assertNotIn('outcome', self.read(ally_id))
        # Beginning a new invasion freezes the previous observation before
        # rotating it; its last valid sample remains with the old ID.
        self.history.begin_pvp_encounter('Defense', namespace=self.namespace)
        second = self.history._pvp_encounter
        self.history._ping_queue.join()
        self.assertNotEqual(second['participants'][A]['id'], initial_id)
        self.assertEqual(self.read(initial_id)['average_ping_ms'], 40)
        self.observe_defense(self.peer(A, 80), self.peer(B, 120))
        self.history.cancel_pvp_encounter()
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(second['participants'][A]['id'])['average_ping_ms'], 80)
        self.assertNotEqual(second['participants'][B]['id'], ally_id)
        self.assertEqual(self.read(ally_id)['average_ping_ms'], 100)
        self.assertEqual(self.read(second['participants'][B]['id'])['average_ping_ms'], 120)

    def test_helper_gap_does_not_mix_observations_without_proven_continuity(self):
        self.observe_defense(self.peer(A, 20))
        first_id = self.history._known[A]['id']
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.history.observe('helper_error', [], 'Defense', namespace=self.namespace)
        self.observe_defense(self.peer(A, 200))
        self.assertEqual(self.history._known[A]['id'], first_id)
        self.history.queue_active_peer_pings()
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(first_id)['average_ping_ms'], 20)
        # A subsequently observed departure and return has a new local ID.
        self.observe_defense()
        self.observe_defense(self.peer(A, 50))
        second_id = self.history._known[A]['id']
        self.assertNotEqual(first_id, second_id)
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(first_id)['average_ping_ms'], 20)
        self.assertEqual(self.read(second_id)['average_ping_ms'], 50)

    def test_unknown_samples_remain_local_until_same_observation_is_promoted(self):
        self.observe_unknown(self.peer(A, 10), self.peer(B, 40))
        first_id = self.history._known[A]['id']
        second_id = self.history._known[B]['id']
        self.observe_unknown(self.peer(A, 30), self.peer(B, 60))
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(first_id))
        self.assertNotIn('average_ping_ms', self.read(second_id))
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        self.assertEqual(self.history._pvp_encounter['participants'][A]['id'], first_id)
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(first_id)['average_ping_ms'], 20)
        self.assertEqual(self.read(second_id)['average_ping_ms'], 50)
        self.observe(self.peer(A, 50), self.peer(B, 110))
        self.history.finish_pvp_encounter('no_result', '2026-12-03 10:00:00', 'Invasion')
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(first_id)['average_ping_ms'], 30)
        self.assertEqual(self.read(second_id)['average_ping_ms'], 70)

    def test_unknown_promotion_to_defense_and_changed_origin_are_isolated(self):
        self.observe_unknown(self.peer(A, 20))
        old_id = self.history._known[A]['id']
        self.current_provenance = dict(self.provenance, _directory_origin='origin-b')
        self.observe_unknown(self.peer(A, 60))
        new_id = self.history._known[A]['id']
        self.assertNotEqual(old_id, new_id)
        self.observe_defense(self.peer(A, 80))
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(old_id))
        self.assertEqual(self.read(new_id)['average_ping_ms'], 70)

    def test_unknown_samples_are_discarded_after_unobserved_helper_gap(self):
        self.observe_unknown(self.peer(A, 10))
        ident = self.history._known[A]['id']
        self.history.observe('helper_error', [], 'Unknown', namespace=self.namespace)
        self.observe_unknown(self.peer(A, 90))
        self.history.begin_pvp_encounter('Invasion', namespace=self.namespace)
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(ident))

    def test_blocked_worker_does_not_block_tracking_or_overwrite_newer_samples(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        entered, release = threading.Event(), threading.Event()
        original = self.history.store_steam_peer_ping
        def slow(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release worker')
            return original(*args)
        self.history.store_steam_peer_ping = slow
        self.observe(self.peer(A, 20), self.peer(B, None))
        self.assertTrue(entered.wait(2))
        # A concurrent character/consent switch uses this same guard and
        # cannot interleave between authorization and the database commit.
        acquired = self.online._CHARACTER_SELECTION_LOCK.acquire(blocking=False)
        if acquired:
            self.online._CHARACTER_SELECTION_LOCK.release()
        self.assertFalse(acquired)
        finished = threading.Event()
        def track_more():
            self.observe(self.peer(A, 40), self.peer(B, None))
            self.history.finish_pvp_encounter('victory', '2026-12-03 10:00:00', 'Invasion')
            finished.set()
        thread = threading.Thread(target=track_more, daemon=True)
        thread.start()
        try:
            self.assertTrue(finished.wait(2), 'database worker blocked tracking')
        finally:
            release.set()
            thread.join(5)
        self.history._ping_queue.join()
        actual = self.read(ident)
        self.assertEqual(actual['average_ping_ms'], 30)
        self.assertEqual(actual['_average_ping_sample_count'], 2)

    def test_consent_or_character_change_prevents_queued_write(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        self.online._CHARACTER_SELECTION_LOCK.acquire()
        try:
            self.observe(self.peer(A, 20), self.peer(B, None))
            self.current_provenance = {'_directory_character': 'other', '_directory_origin': 'origin-a'}
        finally:
            self.online._CHARACTER_SELECTION_LOCK.release()
        self.history._ping_queue.join()
        self.assertNotIn('average_ping_ms', self.read(ident))

    def test_revocation_and_regrant_do_not_revive_queued_or_session_samples(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        # Same final provenance after regrant must not revive the old sample.
        with self.online._CHARACTER_SELECTION_LOCK:
            self.observe(self.peer(A, 20), self.peer(B, None))
            self.history.invalidate_peer_ping_authorization()
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(ident))
        self.observe(self.peer(A, 40), self.peer(B, None))
        self.history.finish_pvp_encounter('no_result', '2026-12-03 10:00:00', 'Invasion')
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(ident))

    def test_stale_generic_update_does_not_erase_or_roll_back_ping(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        stale = dict(self.read(ident))
        method = self.detection.store_steam_peer_ping
        self.assertTrue(method(ident, A, 'Invasion', self.provenance, 30, 2))
        self.assertTrue(self.detection.update_detection(ident, 'Synthetic', 'Invasion', stale))
        self.assertEqual(self.read(ident)['average_ping_ms'], 30)
        older = dict(stale, average_ping_ms=20, _average_ping_scope='tracker_peer_samples_v1',
                     _average_ping_sample_count=1)
        self.assertTrue(self.detection.update_detection(ident, 'Synthetic', 'Invasion', older))
        self.assertEqual(self.read(ident)['average_ping_ms'], 30)
        newer = dict(stale, average_ping_ms=40, _average_ping_scope='tracker_peer_samples_v1',
                     _average_ping_sample_count=3)
        self.assertTrue(self.detection.update_detection(ident, 'Synthetic', 'Invasion', newer))
        self.assertEqual(self.read(ident)['average_ping_ms'], 40)

    def test_atomic_write_rejects_wrong_owner_peer_origin_and_missing_row(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        method = self.detection.store_steam_peer_ping
        self.assertFalse(method(ident, B, 'Invasion', self.provenance, 25, 1))
        self.assertFalse(method(ident, A, 'Defense', self.provenance, 25, 1))
        self.assertFalse(method(ident, A, 'Invasion', dict(self.provenance, _directory_origin='other'), 25, 1))
        self.assertFalse(method(ident + 100, A, 'Invasion', self.provenance, 25, 1))
        self.assertFalse(method(ident, A, 'Invasion', dict(self.provenance, _directory_character='other'), 25, 1))
        self.assertNotIn('average_ping_ms', self.read(ident))

    def test_transient_database_failure_retries_without_new_samples(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        original = self.history.store_steam_peer_ping
        attempts = []
        def flaky(*args):
            attempts.append(1)
            if len(attempts) <= 3:
                raise sqlite3.OperationalError('synthetic busy database')
            return original(*args)
        self.history.store_steam_peer_ping = flaky
        self.observe(self.peer(A, 23), self.peer(B, None))
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertGreaterEqual(len(attempts), 4)
        self.assertEqual(self.read(ident)['average_ping_ms'], 23)

    def test_transient_provenance_read_retries_without_new_samples(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        calls = []
        def capture(_):
            calls.append(1)
            if len(calls) <= 3:
                raise sqlite3.OperationalError('synthetic busy settings')
            return dict(self.current_provenance)
        self.history._ping_current_provenance = capture
        self.observe(self.peer(A, 27), self.peer(B, None))
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertGreaterEqual(len(calls), 4)
        self.assertEqual(self.read(ident)['average_ping_ms'], 27)

    def test_busy_character_selection_defers_and_writes_the_same_measurement(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        pending = threading.Event()
        original = self.history._defer_ping
        def deferred(task):
            result = original(task)
            pending.set()
            return result
        with patch.object(self.history, '_defer_ping', side_effect=deferred):
            with self.online._CHARACTER_SELECTION_LOCK:
                self.observe(self.peer(A, 27), self.peer(B, None))
                self.assertTrue(pending.wait(3))
                self.assertNotIn('average_ping_ms', self.read(ident))
            self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(ident)['average_ping_ms'], 27)

    def test_full_queue_is_deferred_and_flushed(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        with patch.object(self.history._ping_queue, 'put_nowait', side_effect=queue.Full):
            self.observe(self.peer(A, 28), self.peer(B, None))
            self.assertTrue(self.history._ping_retry_pending)
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertEqual(self.read(ident)['average_ping_ms'], 28)

    def test_failed_write_never_retries_under_changed_consent(self):
        session = self.begin()
        ident = session['participants'][A]['id']
        failed = threading.Event()
        def fail(*args):
            failed.set()
            raise sqlite3.OperationalError('synthetic busy database')
        self.history.store_steam_peer_ping = fail
        self.observe(self.peer(A, 31), self.peer(B, None))
        self.assertTrue(failed.wait(2))
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            with self.history._ping_retry_lock:
                if self.history._ping_retry_pending:
                    break
            time.sleep(.02)
        else:
            self.fail('transient failure was not retained for retry')
        with self.online._CHARACTER_SELECTION_LOCK:
            self.current_provenance = {'_directory_character': 'character-a', '_directory_origin': 'other'}
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))
        self.assertNotIn('average_ping_ms', self.read(ident))

    def test_flush_has_bounded_timeout_while_write_is_blocked(self):
        self.begin()
        entered, release = threading.Event(), threading.Event()
        original = self.history.store_steam_peer_ping
        def slow(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release worker')
            return original(*args)
        self.history.store_steam_peer_ping = slow
        self.observe(self.peer(A, 33), self.peer(B, None))
        self.assertTrue(entered.wait(2))
        try:
            started = time.monotonic()
            self.assertFalse(self.history.flush_pending_peer_pings(timeout=.1))
            self.assertLess(time.monotonic() - started, .8)
        finally:
            release.set()
        self.assertTrue(self.history.flush_pending_peer_pings(timeout=5))

    def test_flush_cannot_miss_a_task_moving_from_queue_to_retry(self):
        task = (1, A, 'Invasion', self.namespace, dict(self.provenance), 20,
                self.history._current_ping_epoch(), 1)
        key = self.history._ping_task_key(task)
        self.history._ping_queue.put_nowait(task)
        moved, release = threading.Event(), threading.Event()
        def transition():
            with self.history._ping_retry_lock:
                self.history._ping_retry_pending[key] = (task, time.monotonic() + 10)
                self.history._ping_queue.get_nowait()
                self.history._ping_queue.task_done()
                moved.set()
                release.wait(2)
        moving = threading.Thread(target=transition, daemon=True)
        moving.start()
        self.assertTrue(moved.wait(2))
        result = []
        flushing = threading.Thread(target=lambda: result.append(self.history.flush_pending_peer_pings(timeout=2)), daemon=True)
        flushing.start()
        release.set()
        moving.join(2)
        time.sleep(.1)
        self.assertTrue(flushing.is_alive(), 'flush returned while a retry was still pending')
        with self.history._ping_retry_lock:
            self.history._ping_retry_pending.clear()
        flushing.join(2)
        self.assertEqual(result, [True])


class IsolatedPingAtomicTest(unittest.TestCase):
    def test_isolated_worker(self):
        with tempfile.TemporaryDirectory(prefix='ping-process-') as directory:
            environment = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory, PING_ATOMIC_WORKER='1')
            result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p',
                                     'test_steam_ping_atomic.py'], cwd=Path(__file__).resolve().parent.parent,
                                    env=environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def load_tests(loader, tests, pattern):
    case = PingAtomicWorkerTests if os.environ.get('PING_ATOMIC_WORKER') == '1' else IsolatedPingAtomicTest
    return loader.loadTestsFromTestCase(case)


if __name__ == '__main__':
    unittest.main()
