"""Character-specific guide visibility using only isolated SQLite data."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch
import uuid

from application import character_stats, onboarding_character
from application.leaderboard_namespaces import LeaderboardNamespace


class OnboardingCharacterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'user.db'
        self.first = str(uuid.uuid4())
        self.second = str(uuid.uuid4())
        # These tests exercise the real counters without accessing user keys.
        for name in ('_encrypt', '_decrypt'):
            mock = patch.object(character_stats, name, side_effect=lambda value: value)
            mock.start()
            self.addCleanup(mock.stop)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.executemany('INSERT INTO tracker_characters VALUES(?)', [(self.first,), (self.second,)])
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT)')
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1, 'pending')")
            character_stats._schema(db)

    def select(self, ident):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO tracker_character_selection VALUES(1, ?)', (ident,))

    def set_stats(self, ident, mode, **values):
        with closing(sqlite3.connect(self.path)) as db, db:
            character_stats._put(db, ident, mode, values)

    def set_active(self, ident, mode):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO tracker_character_match_state '
                       '(mode,active_character_id,last_no_result_character_id) VALUES(?,?,NULL)', (mode, ident))

    def test_no_selection_retains_legacy_path_and_profiles_are_independent(self):
        self.assertEqual(onboarding_character.completed_combat(self.path), (None, None))
        self.set_stats(self.first, 'Invasion', combats=2, victory=2)
        self.select(self.first)
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))
        self.select(self.second)
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.second, False))
        self.select(self.first)
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))

    def test_active_local_context_uses_its_own_match_state(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.select(self.first)
        self.set_stats(self.first, 'Arena', combats=1)
        with closing(sqlite3.connect(self.path)) as db, db:
            character_stats._schema(db, namespace=local)
            db.execute(f'CREATE TABLE {local.quoted("leaderboard_character_protocol")} (id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT)')
            db.execute(f'INSERT INTO {local.quoted("leaderboard_character_protocol")}(id,phase) VALUES(1,?)', ('pending',))
            db.execute(f'INSERT INTO {local.quoted("tracker_character_match_state")} '
                       '(mode,active_character_id,last_no_result_character_id) VALUES(?,?,NULL)', ('Arena', self.first))
        with patch.object(onboarding_character, 'active_namespace', return_value=local):
            self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, False))

    def test_all_modes_draws_and_no_result_count_after_completion(self):
        self.select(self.first)
        for mode, outcome in (('Arena', 'egality'), ('Invasion', 'noResult'), ('Defense', 'victory')):
            with self.subTest(mode=mode):
                self.set_stats(self.first, mode, combats=1, **{outcome: 1})
                self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))
                self.set_stats(self.first, mode)

    def test_first_active_combat_is_not_treated_as_completed(self):
        self.select(self.first)
        self.set_stats(self.first, 'Arena', combats=1)
        self.set_active(self.first, 'Arena')
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, False))
        # A finished earlier match still counts while a second is active.
        self.set_stats(self.first, 'Arena', combats=2, victory=1)
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))

    def test_real_combat_transitions_keep_guide_until_result(self):
        self.select(self.first)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.first, 'Arena', (0, 0, 0, 1, 0, 0, 1, 0, 0))
            db.commit()
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, False))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.first, 'Arena', (0, 0, 1, 0, 0, 0, 0, 0, 0))
            db.commit()
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))

    def test_abandon_derived_during_active_combat_does_not_hide_guide(self):
        self.select(self.first)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.first, 'Arena', (0, 0, 0, 1, 0, 0, 0, 0, 0))
            db.commit()
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, False))

    def test_migrated_outcome_is_evidence_even_with_an_incomplete_old_count(self):
        self.select(self.first)
        self.set_stats(self.first, 'Arena', defeat=1)
        self.assertEqual(onboarding_character.completed_combat(self.path), (self.first, True))

    def test_real_selection_stages_empty_first_and_later_characters(self):
        from application import character_profiles, leaderboard_characters
        from application.character_service import CharacterService
        from application.elden_save_reader import CharacterSummary, SaveSummary
        path = Path(self.temp.name) / 'actual-selection.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE tabel_user(id INTEGER PRIMARY KEY, victory TEXT, defeat TEXT, '
                       'combats TEXT, name TEXT, base64 TEXT, userLevel TEXT)')
            db.execute("INSERT INTO tabel_user VALUES(1, '0', '0', '0', '', '', '0')")
        baseline = ModuleType('application.leaderboard_baseline')
        baseline._snapshot = lambda db: {mode: character_stats._values({}) for mode in character_stats.MODES}
        summary = SaveSummary(76561197960265730, (
            CharacterSummary(0, 'First', 42, 'samurai', 300),
            CharacterSummary(1, 'Second', 10, 'warrior', 100),
        ))
        with patch.dict(sys.modules, {'application.leaderboard_baseline': baseline}), \
                patch.object(character_profiles, '_encrypt', side_effect=lambda value: value), \
                patch.object(character_profiles, '_decrypt', side_effect=lambda value: value), \
                patch.object(leaderboard_characters, '_encrypt', side_effect=lambda value: value):
            first = character_profiles.select(path, summary, 0, on_selected=CharacterService._prepare_selected)
            self.assertEqual(onboarding_character.completed_combat(path), (first, False))
            second = character_profiles.select(path, summary, 1, on_selected=CharacterService._prepare_selected)
            self.assertEqual(onboarding_character.completed_combat(path), (second, False))

    def test_corrupt_statistics_or_inconsistent_active_match_are_unknown(self):
        self.select(self.first)
        self.set_active(self.second, 'Arena')
        with self.assertRaises(ValueError):
            onboarding_character.completed_combat(self.path)
        self.set_active(None, 'Arena')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO tracker_character_stats VALUES(?,?,?)', (self.first, 'Arena', 'not-json'))
        with self.assertRaises(ValueError):
            onboarding_character.completed_combat(self.path)


if __name__ == '__main__':
    unittest.main()
