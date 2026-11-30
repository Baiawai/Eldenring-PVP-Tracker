import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from application import steam_observation_export as export


class SteamObservationConflictTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'state.db'
        self.state = sqlite3.connect(self.path)
        self.addCleanup(lambda: self.state.close())
        self.history = sqlite3.connect(':memory:')
        self.addCleanup(self.history.close)
        self.history.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB)')
        self.history.execute('CREATE TABLE history_archive_events(archive_id INTEGER, original_id INTEGER, kind TEXT, recorded_at TEXT, mode TEXT, metadata BLOB)')
        for ident in range(1, 4):
            value = json.dumps({'id': '76561198000000002', 'name': f'Player {ident}'}).encode()
            self.history.execute("INSERT INTO detection_history VALUES(?,'steam_encounter','2026-01-01 00:00:00','Arena',?)", (ident, value))
        self.calls = []

    def run_page(self, send, *, allowed=lambda: True, origin='first', now=0):
        return export.sync_page(self.history, self.state, origin, 0, decrypt=lambda value: value,
                                send=send, allowed=allowed, now=now)

    def test_conflict_does_not_ack_and_other_rows_resume_after_restart(self):
        def first(items):
            self.calls.append([item['event_id'] for item in items])
            if len(self.calls) == 1:
                raise export.ObservationConflict([2])
            return {'accepted': [item['event_id'] for item in items]}
        self.run_page(first)
        self.assertEqual(self.calls, [[1, 2, 3], [1, 3]])
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_ack ORDER BY event_id').fetchall(), [(1,), (3,)])
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_conflict').fetchall(), [(2,)])
        self.state.close()
        self.state = sqlite3.connect(self.path)
        self.run_page(lambda _: self.fail('retry was too early'), now=899)
        self.run_page(lambda items: {'accepted': [item['event_id'] for item in items]}, now=900)
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_ack ORDER BY event_id').fetchall(), [(1,), (2,), (3,)])
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 0)

    def test_changed_digest_retries_and_origin_isolation(self):
        def conflict(items):
            raise export.ObservationConflict([item['event_id'] for item in items])
        self.run_page(conflict)
        self.run_page(lambda items: {'accepted': [item['event_id'] for item in items]}, origin='second', now=1)
        self.assertEqual(self.state.execute("SELECT COUNT(*) FROM observation_conflict WHERE origin='first'").fetchone()[0], 3)
        self.history.execute('UPDATE detection_history SET metadata=? WHERE id=2', (json.dumps({'id': '76561198000000002', 'name': 'Changed'}).encode(),))
        def accept_changed(items):
            self.assertEqual([item['event_id'] for item in items], [2])
            return {'accepted': [2]}
        self.run_page(accept_changed, now=1)
        self.assertEqual(self.state.execute("SELECT event_id FROM observation_conflict WHERE origin='first' ORDER BY event_id").fetchall(), [(1,), (3,)])

    def test_return_to_previously_acknowledged_digest_still_requires_server_acceptance(self):
        self.run_page(lambda items: {'accepted': [item['event_id'] for item in items]})
        original = self.history.execute('SELECT metadata FROM detection_history WHERE id=2').fetchone()[0]
        self.history.execute('UPDATE detection_history SET metadata=? WHERE id=2', (json.dumps({'id': '76561198000000002', 'name': 'Changed'}).encode(),))
        self.run_page(lambda _: (_ for _ in ()).throw(export.ObservationConflict([2])), now=1)
        self.history.execute('UPDATE detection_history SET metadata=? WHERE id=2', (original,))
        calls = []
        def accept(items):
            calls.extend(item['event_id'] for item in items)
            return {'accepted': calls}
        self.run_page(accept, now=2)
        self.assertEqual(calls, [2])
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 0)

    def test_untrusted_ids_and_incomplete_ack_fail_closed(self):
        for ids in ([], [False], [1, 1], [99], ['1'], None):
            with self.subTest(ids=ids):
                with self.assertRaises(ValueError):
                    self.run_page(lambda _: (_ for _ in ()).throw(export.ObservationConflict(ids)))
                self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 0)
                self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        with self.assertRaisesRegex(ValueError, 'invalid_acknowledgement'):
            self.run_page(lambda _: {'accepted': [1, 2]})
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)

        calls = []
        def incomplete_after_conflict(items):
            calls.append(items)
            if len(calls) == 1:
                raise export.ObservationConflict([2])
            return {'accepted': [1]}
        with self.assertRaisesRegex(ValueError, 'invalid_acknowledgement'):
            self.run_page(incomplete_after_conflict)
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_conflict').fetchall(), [(2,)])

    def test_rate_limit_and_consent_after_conflict_do_not_ack_other_rows(self):
        calls = []
        def limited(items):
            calls.append(items)
            if len(calls) == 1:
                raise export.ObservationConflict([2])
            raise HTTPError('http://127.0.0.1:8000', 429, 'rate limited', {'Retry-After': '100'}, io.BytesIO())
        with self.assertRaises(HTTPError) as error:
            self.run_page(limited)
        error.exception.close()
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_conflict').fetchall(), [(2,)])
        self.state.execute('DELETE FROM observation_conflict')
        self.state.commit()
        consent = [True]
        def withdraw(items):
            consent[0] = False
            raise export.ObservationConflict([2])
        self.assertEqual(self.run_page(withdraw, allowed=lambda: consent[0]), (0, False))
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)

    def test_purge_only_forgets_events_missing_from_active_and_archived_history(self):
        def conflict(items):
            raise export.ObservationConflict([item['event_id'] for item in items])
        self.run_page(conflict)
        self.history.execute('INSERT INTO history_archive_events SELECT 1,id,kind,recorded_at,mode,metadata FROM detection_history WHERE id=2')
        self.history.execute('DELETE FROM detection_history WHERE id IN (1,2)')
        self.run_page(lambda _: self.fail('remaining conflicts should wait'), now=1)
        self.assertEqual(self.state.execute('SELECT event_id FROM observation_conflict ORDER BY event_id').fetchall(), [(2,), (3,)])


if __name__ == '__main__':
    unittest.main()
