"""Character summaries use local evidence and do not change user databases."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest

from application.character_service import _leaderboard_previews


class LeaderboardPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.settings = root / 'settings.db'
        self.user = root / 'user.db'
        self.ranking = types.SimpleNamespace(_database=lambda: self.settings)
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, delete_pending INTEGER, server_url TEXT)')
            db.execute("INSERT INTO online_leaderboard VALUES(1,1,'install',X'01',0,'https://example.invalid')")
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT, server TEXT, installation TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'legacy','adopted','https://example.invalid','install')")
            db.execute('CREATE TABLE leaderboard_character_baselines (character_id TEXT PRIMARY KEY, complete INTEGER)')
            db.executemany('INSERT INTO leaderboard_character_baselines VALUES(?,?)', [('completed', 1), ('pending', 0)])

    def test_only_confirmed_characters_in_same_account_and_server(self):
        before = self.settings.read_bytes(), self.user.read_bytes()
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (True, {'legacy', 'completed'}))
        self.assertEqual((self.settings.read_bytes(), self.user.read_bytes()), before)
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute("UPDATE leaderboard_character_protocol SET installation='different'")
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (None, set()))

    def test_disabled_or_unavailable_is_distinct_from_missing_ack(self):
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=0')
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (False, set()))
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=1,token=NULL')
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (None, set()))
        self.assertEqual(_leaderboard_previews(types.SimpleNamespace(), self.user), (None, set()))
        missing = self.user.parent / 'missing.db'
        fake = types.SimpleNamespace(_database=lambda: missing)
        self.assertEqual(_leaderboard_previews(fake, self.user), (None, set()))
        self.assertFalse(missing.exists())

    def _bind_legacy_profile(self):
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute("UPDATE leaderboard_character_protocol SET phase='pending', server=NULL, installation=NULL")
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute("INSERT INTO tracker_character_selection VALUES(1,'new-character','associated','legacy')")
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
            db.execute("INSERT INTO tracker_character_legacy_stats VALUES(1,'legacy')")

    def test_pending_adoption_shows_legacy_local_consent_without_network_or_writes(self):
        self._bind_legacy_profile()
        before = self.settings.read_bytes(), self.user.read_bytes()
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (True, {'legacy'}))
        self.assertEqual((self.settings.read_bytes(), self.user.read_bytes()), before)
        # Neither an unknown current server nor missing credentials undo the
        # prior local opt-in. They still do not assert server publication.
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute("UPDATE online_leaderboard SET uuid=NULL,token=NULL,server_url=NULL")
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (True, {'legacy'}))
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute("UPDATE online_leaderboard SET enabled=0")
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (False, set()))

    def test_historical_consent_survives_server_change_only_for_bound_legacy(self):
        self._bind_legacy_profile()
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute("UPDATE leaderboard_character_protocol SET phase='adopted', server='https://old.invalid', installation='install'")
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (True, {'legacy'}))
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute("UPDATE tracker_character_legacy_stats SET character_id='different'")
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (None, set()))

    def test_pending_without_unambiguous_binding_and_deletion_remains_unknown(self):
        self._bind_legacy_profile()
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute('DELETE FROM tracker_character_legacy_stats')
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (None, set()))
        with closing(sqlite3.connect(self.user)) as db, db:
            db.execute("INSERT INTO tracker_character_legacy_stats VALUES(1,'legacy')")
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET delete_pending=1')
        self.assertEqual(_leaderboard_previews(self.ranking, self.user), (None, set()))


if __name__ == '__main__':
    unittest.main()
