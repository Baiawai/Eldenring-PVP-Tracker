import sqlite3
import json
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import character_stats, character_view
from application.leaderboard_namespaces import LeaderboardNamespace


class CharacterViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'isolated.db'
        self.ident = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.profile = [str(i) for i in range(20)]
        self.profile[1] = 'ancien profil'
        self.profile[6] = 'ancienne image'
        self.selected = {'id': self.ident, 'name': 'personnage fictif', 'level': 42}
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY,payload BLOB)')
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
            db.execute('INSERT INTO tracker_characters VALUES(?,?)', (self.ident, json.dumps({'name':'personnage fictif', 'level':42}).encode()))
            db.execute('INSERT INTO tracker_character_selection VALUES(1,?,?,?)', (self.ident, 'associated', self.ident))
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
        self.crypt = patch.object(character_stats, '_encrypt', side_effect=lambda value: value.encode())
        self.decrypt = patch.object(character_stats, '_decrypt', side_effect=lambda value: value)
        self.crypt.start()
        self.decrypt.start()
        self.addCleanup(self.crypt.stop)
        self.addCleanup(self.decrypt.stop)
        profile_decrypt = patch.object(character_profiles(), '_decrypt', side_effect=lambda value: value)
        profile_decrypt.start()
        self.addCleanup(profile_decrypt.stop)

    def test_no_selection_preserves_existing_profile(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DELETE FROM tracker_character_selection')
        self.assertEqual(character_view.project(self.profile, 'Arena', self.db), self.profile)

    def test_view_uses_the_active_local_protocol_without_a_public_protocol(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TABLE leaderboard_character_protocol')
            db.execute(f'CREATE TABLE {local.quoted("leaderboard_character_protocol")} (id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT)')
            db.execute(f'INSERT INTO {local.quoted("leaderboard_character_protocol")}(id,phase) VALUES(1,?)', ('pending',))
        with patch.object(character_view, 'active_namespace', return_value=local):
            self.assertEqual(character_view.project(self.profile, 'Arena', self.db)[1], 'personnage fictif')
        with self.assertRaises(ValueError):
            character_view.project(self.profile, 'Arena', self.db)

    def test_selected_profile_uses_own_stats_and_never_inherits_legacy_avatar(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.ident, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
            character_stats.record_delta(db, self.ident, 'Arena', (1, 0, 0, 0, 0, 0, 0, 0, 0))
        projected = character_view.project(self.profile, 'Arena', self.db)
        invasion = character_view.project(self.profile, 'Invasion', self.db)
        self.assertEqual((projected[1], projected[6], projected[19]), ('personnage fictif', '', '42'))
        self.assertEqual((projected[2], projected[9], projected[7]), ('1', '1', '100'))
        self.assertEqual((invasion[2], invasion[9]), ('0', '0'))
        self.assertEqual(self.profile[6], 'ancienne image')

    def test_historical_character_totals_use_current_score_without_new_event(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._schema(db)
            character_stats._put(db, self.ident, 'Arena', {
                'victory': 20, 'defeat': 12, 'egality': 2, 'combats': 41,
                'noResult': 6, 'abandon': 1,
            })
        self.assertEqual(character_view.project(self.profile, 'Arena', self.db)[16], '1.27')

    def test_switch_or_incomplete_protocol_never_returns_aggregate_scores(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DELETE FROM leaderboard_character_protocol')
        with self.assertRaisesRegex(ValueError, 'character_protocol_conflict'):
            character_view.project(self.profile, 'Arena', self.db)

    def test_concurrent_selection_does_not_mix_character_and_statistics(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (self.other, json.dumps({'name':'autre', 'level':90}).encode()))
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0))
        select = character_profiles().selected_on_connection
        def concurrent_switch(db):
            result = select(db)
            with closing(sqlite3.connect(self.db)) as writer, writer:
                writer.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (self.other,))
            return result
        with patch.object(character_profiles(), 'selected_on_connection', side_effect=concurrent_switch):
            projected = character_view.project(self.profile, 'Arena', self.db)
        self.assertEqual((projected[1], projected[19], projected[9]), ('personnage fictif', '42', '1'))
        self.assertEqual(character_view.project(self.profile, 'Arena', self.db)[1], 'autre')


def character_profiles():
    return character_view.character_profiles


if __name__ == '__main__':
    unittest.main()
