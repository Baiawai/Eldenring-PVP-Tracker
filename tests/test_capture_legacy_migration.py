"""Verify the one-time legacy capture assignment on isolated SQLite data."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from application import capture_ownership


class CaptureLegacyMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tracker-legacy-capture-')
        self.addCleanup(self.temp.cleanup)
        self.capture = str(Path(self.temp.name) / 'capture.db')
        self.profile = str(Path(self.temp.name) / 'profile.db')
        self.original, self.selected = str(uuid.uuid4()), str(uuid.uuid4())
        with closing(sqlite3.connect(self.capture)) as db, db:
            db.execute('CREATE TABLE tabel_captures(id INTEGER PRIMARY KEY, value TEXT)')
            db.executemany('INSERT INTO tabel_captures VALUES(?,?)', [(1,'old-1'), (2,'old-2')])
            capture_ownership.ensure_schema(db)
        with closing(sqlite3.connect(self.profile)) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.original,), (self.selected,)])
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")

    def resolve(self):
        with closing(sqlite3.connect(self.profile)) as db, db:
            db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (self.selected, self.original))

    def test_deferred_migration_preserves_new_and_reused_unassigned_ids(self):
        self.assertFalse(capture_ownership.migrate_legacy(self.capture, self.profile))
        with closing(sqlite3.connect(self.capture)) as db, db:
            # New software and old software can both reuse a deleted ID.
            db.execute('DELETE FROM tabel_captures WHERE id=1')
            db.execute("INSERT INTO tabel_captures VALUES(1,'new-id-1')")
            db.execute("INSERT INTO tabel_captures VALUES(3,'new-id-3')")
            self.assertEqual(db.execute('SELECT capture_id FROM legacy_capture_candidate').fetchall(), [(2,)])
        self.resolve()
        self.assertTrue(capture_ownership.migrate_legacy(self.capture, self.profile))
        with closing(sqlite3.connect(self.capture)) as db:
            self.assertEqual(db.execute('SELECT capture_id,character_id FROM capture_character_owner').fetchall(), [(2,self.original)])
            self.assertEqual(db.execute('SELECT complete,character_id FROM capture_owner_migration').fetchone(), (1,self.original))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM legacy_capture_candidate').fetchone(), (0,))
        with closing(sqlite3.connect(self.profile)) as db, db:
            db.execute('UPDATE tracker_character_selection SET selected_id=?', (self.original,))
        self.assertFalse(capture_ownership.migrate_legacy(self.capture, self.profile))
        with closing(sqlite3.connect(self.capture)) as db:
            self.assertEqual(db.execute('SELECT capture_id,character_id FROM capture_character_owner').fetchall(), [(2,self.original)])

    def test_failure_rolls_back_assignment_and_retries(self):
        self.resolve()
        with closing(sqlite3.connect(self.capture)) as db, db:
            db.execute("CREATE TRIGGER fail_migration BEFORE UPDATE ON capture_owner_migration BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            capture_ownership.migrate_legacy(self.capture, self.profile)
        with closing(sqlite3.connect(self.capture)) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM capture_character_owner').fetchone(), (0,))
            self.assertEqual(db.execute('SELECT capture_id FROM legacy_capture_candidate ORDER BY capture_id').fetchall(), [(1,), (2,)])
            self.assertEqual(db.execute('SELECT complete FROM capture_owner_migration').fetchone(), (0,))
            db.execute('DROP TRIGGER fail_migration')
        self.assertTrue(capture_ownership.migrate_legacy(self.capture, self.profile))
        with closing(sqlite3.connect(self.capture)) as db:
            self.assertEqual(db.execute('SELECT capture_id,character_id FROM capture_character_owner ORDER BY capture_id').fetchall(), [(1,self.original), (2,self.original)])

    def test_boundary_snapshot_holds_capture_write_lock(self):
        with closing(sqlite3.connect(self.capture, timeout=.1)) as first, closing(sqlite3.connect(self.capture, timeout=.1)) as second:
            first.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                second.execute("INSERT INTO tabel_captures VALUES(3,'concurrent')")
            first.rollback()
