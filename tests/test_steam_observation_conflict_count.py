"""Count conflicts against isolated active/archive histories, without writes."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import steam_observation_export as export


class VisibleConflictCountTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.history = Path(temporary.name) / 'capture.db'
        self.state = sqlite3.connect(':memory:')
        self.addCleanup(self.state.close)
        self.state.execute('CREATE TABLE observation_conflict(origin TEXT,event_id INTEGER,digest TEXT,retry_at REAL)')
        self.state.executemany('INSERT INTO observation_conflict VALUES(?,?,?,?)', [
            ('first', 1, 'synthetic', 0), ('first', 2, 'synthetic', 0),
            ('first', 3, 'synthetic', 0), ('second', 4, 'synthetic', 0)])
        self.state.commit()
        with closing(sqlite3.connect(self.history)) as history, history:
            history.execute('CREATE TABLE detection_history(id INTEGER,kind TEXT)')
            history.execute('CREATE TABLE history_archive_events(original_id INTEGER,kind TEXT)')
            history.executemany('INSERT INTO detection_history VALUES(?,?)', [(1, 'steam_encounter'), (4, 'steam_encounter')])
            history.execute('INSERT INTO history_archive_events VALUES(2,?)', ('steam_encounter',))

    def test_active_and_archived_count_but_purged_do_not_and_markers_are_kept(self):
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 2)
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'second'), 1)
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'another'), 0)
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict').fetchone()[0], 4)

    def test_row_with_unexpected_kind_remains_visible(self):
        with closing(sqlite3.connect(self.history)) as history, history:
            history.execute("INSERT INTO detection_history VALUES(3,'unexpected_kind')")
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)

    def test_missing_unreadable_or_ambiguous_history_returns_raw_count(self):
        self.assertEqual(export.visible_conflict_count(self.state, None, 'first'), 3)
        self.assertEqual(export.visible_conflict_count(self.state, self.history.with_name('missing.db'), 'first'), 3)
        invalid = self.history.with_name('invalid.db')
        invalid.write_text('not a database', encoding='utf-8')
        self.assertEqual(export.visible_conflict_count(self.state, invalid, 'first'), 3)
        with closing(sqlite3.connect(self.history)) as history, history:
            history.execute('DROP TABLE history_archive_events')
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)
        with closing(sqlite3.connect(self.history)) as history, history:
            history.execute('CREATE TABLE history_archive_events(unexpected INTEGER)')
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)
        with closing(sqlite3.connect(self.history)) as history, history:
            history.execute('DROP TABLE history_archive_events')
            history.execute('CREATE TABLE history_archive_events(original_id TEXT)')
        self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)

    def test_read_failure_returns_raw_count(self):
        with patch.object(export.sqlite3, 'connect', side_effect=sqlite3.OperationalError('unavailable')):
            self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)

    def test_logical_and_resolved_history_must_be_the_same_file(self):
        # A virtualized package may expose divergent history files despite
        # similar-looking paths. Do not infer a purge across those views.
        other = self.history.with_name('other-capture.db')
        with closing(sqlite3.connect(other)) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER,kind TEXT)')
            db.execute('CREATE TABLE history_archive_events(original_id INTEGER,kind TEXT)')
        with patch.object(Path, 'resolve', return_value=other):
            self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)
        with patch.object(export.os.path, 'samefile', return_value=False):
            self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)
        with patch.object(export.os.path, 'samefile', side_effect=OSError('unavailable')):
            self.assertEqual(export.visible_conflict_count(self.state, self.history, 'first'), 3)

    def test_bounded_scan_keeps_uninspected_conflicts_visible(self):
        self.state.executemany('INSERT INTO observation_conflict VALUES(?,?,?,?)',
                               [('first', index, 'synthetic', 0) for index in range(10, 1020)])
        self.state.commit()
        count = export.visible_conflict_count(self.state, self.history, 'first')
        self.assertGreaterEqual(count, 2 + 13)
        self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict WHERE origin=?', ('first',)).fetchone()[0], 1013)

    def test_conflict_recorded_between_state_and_history_snapshots_is_not_hidden(self):
        # WAL allows a writer to add an event while the reader holds its
        # history snapshot. The ID list must be fixed before that snapshot.
        with closing(sqlite3.connect(self.history)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            injected = []
            state = self.state

            class InterleavedState:
                def execute(self, sql, parameters=()):
                    if 'SELECT event_id FROM observation_conflict' in sql and not injected:
                        injected.append(True)
                        writer.execute("INSERT INTO detection_history VALUES(9,'steam_encounter')")
                        writer.commit()
                        state.execute('INSERT INTO observation_conflict VALUES(?,?,?,?)', ('first', 9, 'synthetic', 0))
                        state.commit()
                    return state.execute(sql, parameters)

            self.assertEqual(export.visible_conflict_count(InterleavedState(), self.history, 'first'), 3)
            self.assertEqual(injected, [True])
            self.assertEqual(self.state.execute('SELECT COUNT(*) FROM observation_conflict WHERE origin=?', ('first',)).fetchone()[0], 4)


if __name__ == '__main__':
    unittest.main()
