"""Preview character counters without writing or guessing their owner."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from application import character_profiles as profiles, character_stats
from application.elden_save_reader import CharacterSummary, SaveSummary


ACCOUNT = 76561197960265730


def encrypt(value):
    return b'enc:' + value.encode('utf-8')


def decrypt(value):
    if not isinstance(value, bytes) or not value.startswith(b'enc:'):
        raise ValueError('invalid fixture')
    return value[4:]


def character(slot, name, level=50, played=100):
    return CharacterSummary(slot, name, level, 'samurai', played)


def summary(*characters, account=ACCOUNT):
    return SaveSummary(account, tuple(characters))


class CharacterStatsPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'user.db'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, victory BLOB, defeat BLOB, combats BLOB, name BLOB, base64 BLOB, userLevel BLOB)')
            db.execute('INSERT INTO tabel_user VALUES (1,?,?,?,?,?,?)',
                       (encrypt('0'), encrypt('0'), encrypt('0'), encrypt(''), encrypt(''), encrypt('0')))
        for module, attr, func in ((profiles, '_encrypt', encrypt), (profiles, '_decrypt', decrypt),
                                   (character_stats, '_encrypt', encrypt), (character_stats, '_decrypt', decrypt)):
            mocked = patch.object(module, attr, side_effect=func)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.first = character(0, 'Premier')
        self.second = character(1, 'Second')
        self.save = summary(self.first, self.second)

    @staticmethod
    def prepare(db, ident):
        character_stats._schema(db)
        db.execute('CREATE TABLE IF NOT EXISTS leaderboard_character_protocol (id INTEGER PRIMARY KEY, phase TEXT)')
        db.execute("INSERT OR IGNORE INTO leaderboard_character_protocol VALUES(1, 'pending')")

    def test_no_selection_and_no_stats_are_not_invented(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE tabel_user SET victory=?,combats=?,name=? WHERE id=1', (encrypt('1'), encrypt('1'), encrypt('Premier')))
        self.assertEqual(profiles.stats_previews(self.db, self.save), {})
        ident = profiles.select(self.db, self.save, 0, associate_legacy=True, on_selected=self.prepare)
        self.assertTrue(ident)
        self.assertEqual(profiles.stats_previews(self.db, self.save), {})

    def test_explicit_profiles_have_separate_mode_counters_without_database_writes(self):
        first = profiles.select(self.db, self.save, 0, on_selected=self.prepare)
        second = profiles.select(self.db, self.save, 1, on_selected=self.prepare)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._put(db, first, 'Arena', {'victory':2, 'defeat':1, 'egality':1, 'combats':4})
            character_stats._put(db, second, 'Invasion', {'victory':5, 'defeat':1, 'combats':6})
        before = self.db.read_bytes()
        result = profiles.stats_previews(self.db, self.save)
        self.assertEqual(result[0]['Arena'], {'victory':2, 'defeat':1, 'egality':1, 'combats':4})
        self.assertEqual(result[1]['Invasion'], {'victory':5, 'defeat':1, 'egality':0, 'combats':6})
        self.assertEqual(result[0]['Invasion']['combats'], 0)
        self.assertEqual(self.db.read_bytes(), before)
        changed = summary(character(0, 'Nom différent'), self.second)
        self.assertEqual(set(profiles.stats_previews(self.db, changed)), {1})
        self.assertEqual(profiles.stats_previews(self.db, summary(self.first, self.second, account=ACCOUNT+1)), {})

    def test_zero_row_is_existing_data_but_another_empty_profile_is_absent(self):
        first = profiles.select(self.db, self.save, 0, on_selected=self.prepare)
        profiles.select(self.db, self.save, 1, on_selected=self.prepare)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._put(db, first, 'Arena', {})
        result = profiles.stats_previews(self.db, self.save)
        self.assertEqual(set(result), {0})
        self.assertEqual(result[0]['Arena'], {'victory':0, 'defeat':0, 'egality':0, 'combats':0})

    def test_legacy_mismatch_does_not_expose_existing_counters(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Premier'), encrypt('1'), encrypt('1')))
        first = profiles.select(self.db, self.save, 0, associate_legacy=True, on_selected=self.prepare)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._put(db, first, 'Arena', {'victory':1, 'combats':1})
            db.execute('UPDATE tabel_user SET name=? WHERE id=1', (encrypt('Autre'),))
        self.assertEqual(profiles.stats_previews(self.db, self.save), {})

    def test_reused_slot_and_corrupt_record_do_not_leak_another_profile(self):
        first = profiles.select(self.db, self.save, 0, on_selected=self.prepare)
        second = profiles.select(self.db, self.save, 1, on_selected=self.prepare)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._put(db, first, 'Arena', {'combats':1, 'victory':1})
            character_stats._put(db, second, 'Defense', {'combats':1, 'defeat':1})
            db.execute('UPDATE tracker_character_stats SET payload=? WHERE character_id=?', (b'bad', first))
        self.assertEqual(set(profiles.stats_previews(self.db, self.save)), {1})
        duplicate = profiles.select(self.db, self.save, 1, on_selected=self.prepare)
        self.assertNotEqual(duplicate, second)
        self.assertEqual(profiles.stats_previews(self.db, self.save), {})

    def test_incomplete_protocol_never_exposes_counters(self):
        ident = profiles.select(self.db, self.save, 0, on_selected=self.prepare)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats._put(db, ident, 'Arena', {'victory':1, 'combats':1})
            db.execute('DELETE FROM leaderboard_character_protocol')
        self.assertEqual(profiles.stats_previews(self.db, self.save), {})


if __name__ == '__main__':
    unittest.main()
