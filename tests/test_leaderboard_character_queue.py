"""Character ownership of queued matches; all databases are temporary."""
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import character_consent, leaderboard_events


class CharacterQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='character-queue-')
        self.addCleanup(self.tmp.cleanup)
        self.user = Path(self.tmp.name) / 'user.db'
        self.settings = Path(self.tmp.name) / 'settings.db'
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, delete_pending INTEGER, event_permission INTEGER)')
            db.execute('INSERT INTO online_leaderboard VALUES (1,1,0,1)')
        self.encrypt = patch.object(leaderboard_events, 'encrypt_value', side_effect=lambda value: str(value).encode())
        self.encrypt.start()
        self.addCleanup(self.encrypt.stop)
        self.first, self.second = str(uuid.uuid4()), str(uuid.uuid4())

    def _setup_protocol(self, db):
        db.execute("CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB NOT NULL)")
        db.executemany('INSERT INTO tracker_characters VALUES (?,?)', [(self.first, b'a'), (self.second, b'b')])
        db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT)')
        db.execute('INSERT INTO tracker_character_selection VALUES (1,?)', (self.first,))
        db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, phase TEXT NOT NULL)')
        db.execute("INSERT INTO leaderboard_character_protocol VALUES (1,'pending')")
        character_consent._schema(db)
        for ident in (self.first, self.second):
            character_consent.set_decision(db, ident, True)

    def test_unapproved_character_never_enqueues_new_events(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            character_consent.set_decision(db, self.first, False)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            match = db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Invasion'").fetchone()[0]
            self.assertEqual(db.execute('SELECT consented FROM leaderboard_character_matches WHERE match_id=?', (match,)).fetchone()[0], 0)
            character_consent.set_decision(db, self.first, True)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0), self.settings)
            leaderboard_events.record_correction(db, 'Invasion', self.settings)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)

    def test_withdrawal_prevents_result_and_correction_for_old_match(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            character_consent.set_decision(db, self.first, False)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0), self.settings)
            leaderboard_events.record_correction(db, 'Invasion', self.settings)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 1)
            leaderboard_events.record_independent_victory(db, 'Defense', self.settings)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 1)

    def test_legacy_schema_is_upgraded_without_attributing_existing_events(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE leaderboard_event_outbox (event_id TEXT PRIMARY KEY, match_id TEXT NOT NULL, mode TEXT NOT NULL, kind TEXT NOT NULL, occurred_at TEXT NOT NULL)')
            db.execute("INSERT INTO leaderboard_event_outbox VALUES ('old','match',X'41',X'42',X'43')")
            leaderboard_events.record_delta(db, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            rows = db.execute('SELECT o.event_id,c.character_id FROM leaderboard_event_outbox o LEFT JOIN leaderboard_character_events c ON c.event_id=o.event_id ORDER BY o.rowid').fetchall()
            self.assertEqual(rows, [('old', None)])

    def test_match_and_late_correction_keep_original_character(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0), self.settings)
            db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.second,))
            leaderboard_events.record_correction(db, 'Invasion', self.settings)
            leaderboard_events.record_delta(db, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            rows = db.execute('SELECT o.match_id,o.kind,c.character_id FROM leaderboard_event_outbox o JOIN leaderboard_character_events c ON c.event_id=o.event_id ORDER BY o.rowid').fetchall()
            self.assertEqual([r[2] for r in rows], [self.first, self.first, self.first, self.second])
            self.assertEqual(len({r[0] for r in rows[:3]}), 1)
            self.assertEqual([r[1].decode() for r in rows], ['start', 'no_result', 'correct_connection_error', 'start'])

    def test_missing_selected_character_rolls_back_the_whole_outbox_write(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            db.execute('UPDATE tracker_character_selection SET selected_id=NULL WHERE id=1')
            with self.assertRaisesRegex(ValueError, 'character_selection_required'):
                leaderboard_events.record_delta(db, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='leaderboard_event_outbox'").fetchone())

    def test_independent_victory_is_bound_to_selected_character(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            leaderboard_events.record_independent_victory(db, 'Defense', self.settings, active_match_pending=True)
            row = db.execute('SELECT o.kind,c.character_id FROM leaderboard_event_outbox o JOIN leaderboard_character_events c ON c.event_id=o.event_id').fetchone()
            self.assertEqual(row, (b'defense_extra_victory', self.first))

    def test_unconsented_match_keeps_local_identity_without_enqueuing_events(self):
        with closing(sqlite3.connect(self.settings)) as config, config:
            config.execute('UPDATE online_leaderboard SET event_permission=0')
        with closing(sqlite3.connect(self.user)) as db, db:
            self._setup_protocol(db)
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 1, 0, 0, 0, 0, 0), self.settings)
            match = db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Invasion'").fetchone()[0]
            self.assertEqual(db.execute('SELECT character_id,consented FROM leaderboard_character_matches WHERE match_id=?', (match,)).fetchone(), (self.first, 0))
            with closing(sqlite3.connect(self.settings)) as config, config:
                config.execute('UPDATE online_leaderboard SET event_permission=1')
            leaderboard_events.record_delta(db, 'Invasion', (0, 0, 0, 0, 1, 0, 0, 0, 0), self.settings)
            self.assertEqual(db.execute('SELECT last_no_result FROM leaderboard_event_state WHERE mode=?', ('Invasion',)).fetchone()[0], match)
            db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.second,))
            leaderboard_events.record_correction(db, 'Invasion', self.settings)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
