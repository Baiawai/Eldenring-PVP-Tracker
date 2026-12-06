"""Isolated checks for preserving an old, unattributed active match."""
import sqlite3
import unittest

from application import legacy_interrupted_match as legacy


CHARACTER = '550e8400-e29b-41d4-a716-446655440000'
OTHER = '6ba7b810-9dad-41d1-80b4-00c04fd430c8'
MATCH = '8d09101a-1b1e-4dc1-8036-27be86270603'


class LegacyInterruptedMatchTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE tracker_characters(id TEXT PRIMARY KEY, payload BLOB);
            CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,
                legacy_state TEXT,legacy_character_id TEXT);
            CREATE TABLE leaderboard_event_state(mode TEXT PRIMARY KEY,active_match TEXT,last_no_result TEXT);
            CREATE TABLE leaderboard_event_outbox(event_id TEXT PRIMARY KEY,match_id TEXT,mode BLOB,kind BLOB,occurred_at BLOB);
            CREATE TABLE leaderboard_character_matches(match_id TEXT PRIMARY KEY,character_id TEXT,consented INTEGER);
            CREATE TABLE leaderboard_character_events(event_id TEXT PRIMARY KEY,character_id TEXT);
            CREATE TABLE tracker_character_match_state(mode TEXT PRIMARY KEY,active_character_id TEXT,last_no_result_character_id TEXT);
            CREATE TABLE tabel_user(id INTEGER PRIMARY KEY,victory BLOB,defeat BLOB);
            CREATE TABLE mode_stats(mode TEXT PRIMARY KEY,victory REAL,defeat REAL);
        ''')
        self.db.execute('INSERT INTO tracker_characters VALUES (?,?)', (CHARACTER, b'profile'))
        self.db.execute('INSERT INTO tracker_character_selection VALUES(1,?,?,?)', (CHARACTER,'associated',CHARACTER))
        self.db.execute('INSERT INTO leaderboard_event_state VALUES(?,?,NULL)', ('Arena',MATCH))
        self.db.execute('INSERT INTO leaderboard_event_outbox VALUES (?,?,?,?,?)', ('event-1',MATCH,b'mode',b'start',b'time'))
        self.db.execute('INSERT INTO tabel_user VALUES (1,?,?)', (b'victory',b'defeat'))
        self.db.execute("INSERT INTO mode_stats VALUES ('Defense',3,2)")
        self.db.commit()

    def start(self):
        self.db.execute('BEGIN IMMEDIATE')

    def saved_data(self):
        return tuple(self.db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
                     for table in ('leaderboard_event_outbox','leaderboard_character_events',
                                   'leaderboard_character_matches','tabel_user','mode_stats'))

    def test_explicit_choice_parks_exact_state_without_changing_results_or_outbox(self):
        before = self.saved_data()
        self.start()
        self.assertTrue(legacy.park_for_first_selection(self.db, CHARACTER))
        self.assertEqual(self.saved_data(), before)
        self.assertEqual(self.db.execute('SELECT * FROM tracker_legacy_interrupted_matches').fetchall(),
                         [(MATCH, 'Arena', None)])
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_event_state').fetchall(), [('Arena',None,None)])
        self.assertFalse(legacy.park_for_first_selection(self.db, CHARACTER))
        self.db.commit()
        self.assertEqual(self.saved_data(), before)

    def test_no_outbox_still_preserves_the_active_marker(self):
        self.db.execute('DELETE FROM leaderboard_event_outbox')
        self.db.commit()
        self.start()
        self.assertTrue(legacy.park_for_first_selection(self.db, CHARACTER))
        self.assertEqual(self.db.execute('SELECT * FROM tracker_legacy_interrupted_matches').fetchall(),
                         [(MATCH,'Arena',None)])
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_event_outbox').fetchall(), [])

    def test_later_transaction_failure_restores_original_state(self):
        before = self.saved_data()
        self.start()
        self.assertTrue(legacy.park_for_first_selection(self.db, CHARACTER))
        self.db.rollback()
        self.assertEqual(self.saved_data(), before)
        self.assertEqual(self.db.execute('SELECT active_match FROM leaderboard_event_state').fetchone(), (MATCH,))
        self.assertFalse(legacy._exists(self.db,'tracker_legacy_interrupted_matches'))

    def test_existing_identical_archive_is_idempotent(self):
        self.db.execute('CREATE TABLE tracker_legacy_interrupted_matches(match_id TEXT PRIMARY KEY,mode TEXT,last_no_result TEXT)')
        self.db.execute('INSERT INTO tracker_legacy_interrupted_matches VALUES (?,?,NULL)',(MATCH,'Arena'))
        self.db.commit()
        self.start()
        self.assertTrue(legacy.park_for_first_selection(self.db, CHARACTER))
        self.assertFalse(legacy.park_for_first_selection(self.db, CHARACTER))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tracker_legacy_interrupted_matches').fetchone(), (1,))

    def test_ambiguous_or_bound_states_fail_closed_and_rollback(self):
        scenarios = (
            ('bound match', lambda db: db.execute('INSERT INTO leaderboard_character_matches VALUES (?,?,1)',(MATCH,OTHER))),
            ('bound event', lambda db: db.execute('INSERT INTO leaderboard_character_events VALUES (?,?)',('event-1',OTHER))),
            ('submitted match', lambda db: (db.execute('CREATE TABLE leaderboard_character_submitted_matches(match_id TEXT,character_id TEXT)'), db.execute('INSERT INTO leaderboard_character_submitted_matches VALUES (?,?)',(MATCH,OTHER)))),
            ('withdrawn event', lambda db: (db.execute('CREATE TABLE leaderboard_character_withdrawn_events(event_id TEXT)'), db.execute('INSERT INTO leaderboard_character_withdrawn_events VALUES (?)',('event-1',)))),
            ('already staged event', lambda db: (db.execute('CREATE TABLE leaderboard_character_legacy_events(event_id TEXT)'), db.execute('INSERT INTO leaderboard_character_legacy_events VALUES (?)',('event-1',)))),
            ('character baseline event', lambda db: (db.execute('CREATE TABLE leaderboard_character_baseline_events(event_id TEXT)'), db.execute('INSERT INTO leaderboard_character_baseline_events VALUES (?)',('event-1',)))),
            ('character fight', lambda db: db.execute('INSERT INTO tracker_character_match_state VALUES (?,?,NULL)',('Arena',OTHER))),
            ('previous protocol', lambda db: (db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER)'), db.execute('INSERT INTO leaderboard_character_protocol VALUES (1)'))),
            ('old binding', lambda db: (db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER,character_id TEXT)'), db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)',(OTHER,)))),
            ('another profile', lambda db: db.execute('INSERT INTO tracker_characters VALUES (?,?)',(OTHER,b'old'))),
            ('additional active match', lambda db: db.execute('INSERT INTO leaderboard_event_state VALUES (?,?,NULL)',('Invasion',OTHER))),
            ('inconsistent correction', lambda db: db.execute("UPDATE leaderboard_event_state SET last_no_result='old'")),
            ('invalid match id', lambda db: db.execute("UPDATE leaderboard_event_state SET active_match='unknown'")),
            ('conflicting archive', lambda db: (db.execute('CREATE TABLE tracker_legacy_interrupted_matches(match_id TEXT PRIMARY KEY,mode TEXT,last_no_result TEXT)'), db.execute('INSERT INTO tracker_legacy_interrupted_matches VALUES (?,?,NULL)',(MATCH,'Defense')))),
        )
        for label, arrange in scenarios:
            with self.subTest(label=label):
                self.db.execute('SAVEPOINT scenario')
                arrange(self.db)
                before = self.saved_data()
                original = self.db.execute('SELECT * FROM leaderboard_event_state ORDER BY mode').fetchall()
                with self.assertRaises((ValueError, sqlite3.Error)):
                    legacy.park_for_first_selection(self.db, CHARACTER)
                self.assertEqual(self.saved_data(), before)
                self.db.execute('ROLLBACK TO scenario')
                self.db.execute('RELEASE scenario')
                self.assertEqual(self.db.execute('SELECT active_match FROM leaderboard_event_state').fetchone(),(MATCH,))

    def test_requires_existing_transaction(self):
        with self.assertRaisesRegex(ValueError,'write_transaction_required'):
            legacy.park_for_first_selection(self.db, CHARACTER)

    def test_absent_or_inactive_historical_state_never_creates_archive(self):
        self.db.execute('DROP TABLE leaderboard_event_state')
        self.db.commit()
        self.start()
        self.assertFalse(legacy.park_for_first_selection(self.db, CHARACTER))
        self.assertFalse(legacy._exists(self.db,'tracker_legacy_interrupted_matches'))


if __name__ == '__main__':
    unittest.main()
