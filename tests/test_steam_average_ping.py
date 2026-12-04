"""Encounter ping aggregation and export using in-memory fake observations."""
import importlib.util
import json
import sqlite3
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from application import steam_observation_export as export

A = '76561198000000001'
B = '76561198000000002'


class PingHistoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        def record(message, mode, kind, metadata, **kwargs):
            ident = len(self.rows) + 1
            self.rows[ident] = dict(metadata)
            return ident
        def update(ident, message, mode=None, metadata=None):
            self.rows[ident] = dict(metadata)
            return True
        detection = types.ModuleType('application.detection_history')
        detection.record_detection, detection.update_detection = record, update
        spec = importlib.util.spec_from_file_location('application._ping_history_test',
                 Path(__file__).resolve().parents[1] / 'application' / 'steam_history.py')
        self.history = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'application.detection_history': detection}):
            spec.loader.exec_module(self.history)
        self.namespace = types.SimpleNamespace(origin='http://127.0.0.1:8000')
        self.history._directory_metadata = lambda namespace: {'_directory_character': 'c', '_directory_origin': 'o'}

    def observe(self, mode, *peers):
        self.history.observe('active', list(peers), mode, namespace=self.namespace)

    @staticmethod
    def peer(sid, ping):
        return {'id': sid, 'name': 'Synthetic', 'ping': ping}

    def begin(self, mode, *peers):
        self.observe(mode, *peers)
        if mode == 'Arena':
            self.history.begin_arena(namespace=self.namespace)
            return self.history._arena
        self.history.begin_pvp_encounter(mode, namespace=self.namespace)
        return self.history._pvp_encounter

    def finish(self, mode):
        if mode == 'Arena':
            self.history.finish_arena('victory', '2026-12-03 10:00:00')
        else:
            self.history.finish_pvp_encounter('victory', '2026-12-03 10:00:00', mode)

    def test_per_fight_averages_and_absent_values(self):
        for mode in ('Arena', 'Invasion', 'Defense'):
            with self.subTest(mode=mode):
                self.setUp()
                session = self.begin(mode, self.peer(A, 900))
                ident = session['participants'][A]['id']
                for value in (20, 40, None, True, -1, 60001, float('nan'), '20'):
                    self.observe(mode, self.peer(A, value))
                self.finish(mode)
                # In Defense the peer can already be present before the
                # invader arrives; include the measurement for that same
                # observation instead of dropping the waiting period.
                self.assertEqual(self.rows[ident]['average_ping_ms'], 320 if mode == 'Defense' else 30)
                self.assertEqual(self.rows[ident]['_average_ping_scope'], 'tracker_peer_samples_v1')
                session = self.begin(mode, self.peer(A, 100))
                next_id = session['participants'][A]['id']
                self.observe(mode, self.peer(A, None))
                self.finish(mode)
                self.assertNotEqual(ident, next_id)
                self.assertNotIn('average_ping_ms', self.rows[next_id])

    def test_freeze_and_reconnection_keep_observation_samples_separate(self):
        session = self.begin('Arena', self.peer(A, 80))
        first_id = session['participants'][A]['id']
        self.observe('Arena', self.peer(A, 20))
        self.observe('Arena')
        self.observe('Arena', self.peer(A, 60))
        ident = session['participants'][A]['id']
        self.assertNotEqual(first_id, ident)
        self.history.seal_arena_participant()
        self.observe('Arena', self.peer(A, 400))
        self.finish('Arena')
        self.assertNotIn('average_ping_ms', self.rows[first_id])
        self.assertEqual(self.rows[ident]['average_ping_ms'], 60)

    def test_each_peer_has_own_average(self):
        session = self.begin('Invasion', self.peer(A, 1), self.peer(B, 1))
        self.observe('Invasion', self.peer(A, 20), self.peer(B, 300))
        self.observe('Invasion', self.peer(A, 40), self.peer(B, 200))
        self.finish('Invasion')
        self.assertEqual(self.rows[session['participants'][A]['id']]['average_ping_ms'], 30)
        self.assertEqual(self.rows[session['participants'][B]['id']]['average_ping_ms'], 250)

    def test_changed_provenance_never_receives_previous_samples(self):
        session = self.begin('Arena', self.peer(A, 50))
        self.observe('Arena', self.peer(A, 40))
        self.history._directory_metadata = lambda namespace: {'_directory_character': 'other', '_directory_origin': 'o'}
        self.observe('Arena', self.peer(A, 60))
        ident = session['participants'][A]['id']
        self.finish('Arena')
        self.assertNotIn('average_ping_ms', self.rows[ident])


class PingExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        self.db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        self.item = {'id': A, 'name': 'Synthetic', '_directory_character': 'c', '_directory_origin': 'o',
                     'outcome': 'victory', 'result_scope': 'tracker_encounter_v1',
                     'average_ping_ms': 42, '_average_ping_scope': 'tracker_peer_samples_v1'}
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)',
                        (1, '2026-12-03 10:00:00', 'Arena', 'steam_encounter', json.dumps(self.item).encode(), 'c'))

    def write(self):
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(self.item).encode(),))

    @staticmethod
    def allowed(metadata, character, ident):
        return character == 'c' and metadata.get('_directory_character') == 'c' and metadata.get('_directory_origin') == 'o'

    def page(self, outcomes=True, allow=None):
        return export.page(self.db, decrypt=lambda x: x, include_outcomes=outcomes,
                           allow_observation=allow, require_consistent_provenance=allow is not None)[0]

    def test_validation_consent_and_provenance(self):
        self.assertEqual(self.page(allow=self.allowed)[0]['average_ping_ms'], 42)
        self.assertNotIn('_average_ping_scope', self.page(allow=self.allowed)[0])
        self.assertNotIn('average_ping_ms', self.page(outcomes=False)[0])
        self.assertEqual(self.page(allow=lambda *_: False), [])
        for value in (True, -1, 60001, 1.5, '42', None):
            self.item['average_ping_ms'] = value
            self.write()
            self.assertNotIn('average_ping_ms', self.page(allow=self.allowed)[0])
        self.item.update(average_ping_ms=42, _average_ping_scope='unknown')
        self.write()
        self.assertNotIn('average_ping_ms', self.page(allow=self.allowed)[0])

    def test_scoped_ping_is_exported_without_legacy_pvp_outcomes(self):
        # Per-player events deliberately hide legacy reporter results, but
        # this must not hide an independently measured peer latency.
        for mode, result_field in (('Invasion', 'outcome'), ('Defense', 'tracker_outcome')):
            with self.subTest(mode=mode):
                self.db.execute('UPDATE detection_history SET mode=? WHERE id=1', (mode,))
                self.item.pop('outcome', None)
                self.item.pop('tracker_outcome', None)
                self.item[result_field] = 'victory'
                self.item['result_scope'] = 'tracker_encounter_v1'
                self.item['tracker_outcome_scope'] = 'observed_during_fight_v1'
                self.item['_pvp_managed'] = True
                self.write()
                row = self.page(allow=self.allowed)[0]
                self.assertEqual(row['average_ping_ms'], 42)
                self.assertNotIn('_average_ping_sample_count', row)
                self.assertIsNone(row['outcome'])
                self.assertNotIn('tracker_outcome', row)
                self.assertNotIn('average_ping_ms', self.page(outcomes=False)[0])
                self.assertEqual(self.page(allow=lambda *_: False), [])

    def test_unknown_mode_does_not_export_scoped_ping(self):
        self.db.execute("UPDATE detection_history SET mode='Unknown' WHERE id=1")
        self.assertNotIn('average_ping_ms', self.page(allow=self.allowed)[0])

    def test_capability_acknowledgement_and_clear(self):
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support, outcomes=True):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows], 'average_ping_supported': support}
            export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                             allowed=lambda: True, include_outcomes=outcomes,
                             allow_observation=self.allowed, require_consistent_provenance=True)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ping_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(len(batches), 2)
        del self.item['average_ping_ms']
        self.write()
        run(True, outcomes=False)
        self.assertNotIn('average_ping_action', batches[-1][0])
        run(False)
        self.assertEqual(batches[-1][0]['average_ping_action'], 'clear')
        run(True)
        self.assertEqual(batches[-1][0]['average_ping_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ping_ack').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
