"""Run capture ownership checks without touching tracker data."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CaptureCharacterScopeTests(unittest.TestCase):
    def test_isolated_character_captures(self):
        with tempfile.TemporaryDirectory(prefix='tracker-character-captures-') as directory:
            env = os.environ.copy()
            env['APPDATA'] = env['LOCALAPPDATA'] = directory
            result = subprocess.run([sys.executable, str(ROOT / 'tests/support/exercise_capture_character_scope.py')],
                                    cwd=ROOT, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_attached_profile_is_locked_during_capture_even_in_wal(self):
        with tempfile.TemporaryDirectory(prefix='tracker-capture-wal-') as directory:
            capture = str(Path(directory) / 'capture.db')
            profile = str(Path(directory) / 'profile.db')
            for path in (capture, profile):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('CREATE TABLE sample(value INTEGER)')
                    db.execute('INSERT INTO sample VALUES(1)')
            with closing(sqlite3.connect(capture, timeout=.1)) as writer, closing(sqlite3.connect(profile, timeout=.1)) as selection:
                writer.execute('ATTACH DATABASE ? AS capture_profile', (profile,))
                writer.execute('BEGIN IMMEDIATE')
                writer.execute('SELECT * FROM capture_profile.sample').fetchall()
                with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                    selection.execute('UPDATE sample SET value=2')
                writer.rollback()
                selection.execute('UPDATE sample SET value=2')
                selection.commit()
