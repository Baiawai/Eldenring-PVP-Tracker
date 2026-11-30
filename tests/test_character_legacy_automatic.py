"""Automatic migration uses isolated fixtures and never touches player data."""
from contextlib import closing
import base64
import io
import sqlite3
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from application import character_consent, character_profiles as profiles, character_stats as stats, leaderboard_characters, usage_metrics
from application.character_service import CharacterService, CharacterServiceError
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.elden_save_snapshot import Snapshot, SnapshotError

ACCOUNT = '76561197960265729'


def encrypt(value):
    return b'enc:' + str(value).encode('utf-8')


def decrypt(value):
    if not isinstance(value, bytes) or not value.startswith(b'enc:'):
        raise ValueError('invalid fixture')
    return value[4:]


class SnapshotFixture:
    SnapshotError = SnapshotError

    def __init__(self, path):
        self.path = path
        self.calls = 0
        self.changed = False

    def accounts(self):
        return [ACCOUNT]

    def snapshot(self, account_id=None):
        self.calls += 1
        fingerprint = 'changed' if self.changed and self.calls > 1 else 'stable'
        return Snapshot(ACCOUNT, self.path, fingerprint)

    def _has_link_component(self, path):
        return path.is_symlink()


class AutomaticLegacyServiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / 'user.db'
        # Isolate metric writes even when this test runs independently with
        # the real APPDATA inherited by the process.
        for key, value in (('DB', self.root / 'usage.db'), ('_session', None), ('_started', None),
                           ('_character', None), ('_character_since', None)):
            mock = patch.object(usage_metrics, key, value)
            mock.start()
            self.addCleanup(mock.stop)
        with closing(usage_metrics._connect()) as db, db:
            db.execute("INSERT INTO sessions(id,started,seconds) VALUES ('historic','2025-01-01',120)")
        (self.root / 'ER0000.sl2').write_bytes(b'isolated save fixture')
        img = io.BytesIO()
        Image.new('RGB', (2, 2), (0, 0, 0)).save(img, format='JPEG')
        self.avatar = base64.b64encode(img.getvalue()).decode('ascii')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE tabel_user(id INTEGER PRIMARY KEY, name BLOB, userLevel BLOB, base64 BLOB, victory BLOB, defeat BLOB, combats BLOB)')
            db.execute('INSERT INTO tabel_user VALUES (1,?,?,?,?,?,?)',
                       (encrypt('Fictif'), encrypt('niveau: 50'), encrypt(self.avatar), encrypt('3'), encrypt('1'), encrypt('4')))
        for module in (profiles, stats, leaderboard_characters):
            for attr, fn in (('_encrypt', encrypt), ('_decrypt', decrypt)):
                mocked = patch.object(module, attr, side_effect=fn)
                mocked.start()
                self.addCleanup(mocked.stop)
        recover = patch('application.character_service.character_recovery.startup_error', return_value=None)
        recover.start()
        self.addCleanup(recover.stop)
        # The legacy snapshot is supplied as an isolated fixture; the real
        # staging protocol and database transaction are exercised unchanged.
        baseline = types.ModuleType('application.leaderboard_baseline')
        baseline._snapshot = lambda db: {mode: stats._values({'victory': 3, 'defeat': 1, 'combats': 4} if mode == 'Arena' else {}) for mode in stats.MODES}
        replacement = patch.dict('sys.modules', {'application.leaderboard_baseline': baseline})
        replacement.start()
        self.addCleanup(replacement.stop)
        self.snapshot = SnapshotFixture(self.root)
        self.tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        self.ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                             _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None)
        self.summary = SaveSummary(int(ACCOUNT), (CharacterSummary(0, 'Fictif', 50, 'samurai', 100),
                                                  CharacterSummary(1, 'Autre', 7, 'idus_knight', 200)))
        self.service = CharacterService(self.db, self.tracking, self.ranking, snapshot_module=self.snapshot,
                                        parse=lambda data: self.summary)

    def test_unique_match_migrates_statistics_avatar_and_protocol_once(self):
        status = self.service.refresh()
        self.assertEqual(status['state'], 'ready')
        self.assertFalse(status['requires_selection'])
        ident = status['selected']['id']
        self.assertEqual(status['characters'][0]['tracker_summary']['combats'], 4)
        self.assertEqual(status['characters'][0]['avatar'], self.avatar)
        self.assertEqual(profiles.verified_legacy_character(self.db, self.summary), ident)
        self.assertEqual(usage_metrics.character_seconds(ident), 120)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(stats.snapshot(db, ident)['Arena']['victory'], 3)
            self.assertEqual(leaderboard_characters.state(db)['phase'], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM tracker_characters').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT name,userLevel,victory FROM tabel_user').fetchone(),
                             (encrypt('Fictif'), encrypt('niveau: 50'), encrypt('3')))
        self.assertEqual(self.service.refresh()['selected']['id'], ident)
        self.assertEqual(usage_metrics.character_seconds(ident), 120)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tracker_characters').fetchone()[0], 1)
            self.assertEqual(stats.snapshot(db, ident)['Arena']['combats'], 4)

    def test_matching_legacy_character_retains_local_leaderboard_consent(self):
        settings = self.root / 'settings.db'
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, delete_pending INTEGER, server_url TEXT)')
            db.execute("INSERT INTO online_leaderboard VALUES(1,1,'old-install',X'01',0,'https://old.invalid')")
        self.ranking._database = lambda: settings
        before = settings.read_bytes()
        status = self.service.refresh()
        self.assertEqual(status['characters'][0]['tracker_summary']['leaderboard'], True)
        self.assertIsNone(status['characters'][1]['tracker_summary']['leaderboard'])
        self.assertEqual(settings.read_bytes(), before)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(leaderboard_characters.state(db)['phase'], 'pending')

    def test_character_selection_requires_no_consent_but_publication_does(self):
        settings = self.root / 'settings.db'
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, delete_pending INTEGER, server_url TEXT)')
            db.execute("INSERT INTO online_leaderboard VALUES(1,1,'old-install',X'01',0,'https://old.invalid')")
        self.ranking._database = lambda: settings
        status = self.service.refresh()
        legacy = status['selected']['id']
        self.assertTrue(status['selected']['ranking_consent'])
        self.assertIsNone(status['characters'][1]['ranking_consent'])
        request = {'account_id': ACCOUNT, 'slot_index': 1, 'existing_id': None,
                   'confirm_ambiguous': False, 'associate_legacy': False,
                   'snapshot_token': status['snapshot_token']}
        result = self.service.select(request)
        self.assertIsNone(result['status']['selected']['ranking_consent'])
        selected_id = result['character_id']
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM tracker_characters').fetchone()[0], 2)
            self.assertIsNone(character_consent.decision(db, selected_id))
            self.assertFalse(character_consent.allowed(db, selected_id))
            self.assertTrue(character_consent.allowed(db, legacy))
        change = {'character_id': selected_id, 'consent': True,
                  'snapshot_token': result['status']['snapshot_token']}
        self.tracking.run_monitor = True
        with self.assertRaisesRegex(CharacterServiceError, 'busy'):
            self.service.set_consent(change)
        self.tracking.run_monitor = False
        result = self.service.set_consent(change)
        self.assertTrue(result['status']['selected']['ranking_consent'])
        change['consent'] = False
        self.assertFalse(self.service.set_consent(change)['status']['selected']['ranking_consent'])

    def test_duplicates_and_level_mismatch_do_not_assign_legacy(self):
        for chars in ((CharacterSummary(0, 'Fictif', 50, 'samurai', 100),
                       CharacterSummary(1, 'Fictif', 50, 'hero', 200)),
                      (CharacterSummary(0, 'Fictif', 51, 'samurai', 100),)):
            with self.subTest(characters=len(chars)):
                self.summary = SaveSummary(int(ACCOUNT), chars)
                result = self.service.refresh()
                self.assertTrue(result['requires_selection'])
                self.assertIsNone(profiles.selected(self.db))

    def test_active_tracking_or_changed_snapshot_defers_migration(self):
        self.tracking.run_monitor = True
        self.assertTrue(self.service.refresh()['requires_selection'])
        self.assertIsNone(profiles.selected(self.db))
        self.tracking.run_monitor = False
        self.snapshot.changed = True
        self.snapshot.calls = 0
        self.assertTrue(self.service.refresh()['requires_selection'])
        self.assertIsNone(profiles.selected(self.db))

    def test_unfinished_match_rolls_back_all_migration_writes(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE leaderboard_event_state(mode TEXT PRIMARY KEY, active_match TEXT, last_no_result TEXT)')
            db.execute("INSERT INTO leaderboard_event_state VALUES('Arena','unfinished',NULL)")
        self.assertTrue(self.service.refresh()['requires_selection'])
        self.assertIsNone(profiles.selected(self.db))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_characters'").fetchone())


if __name__ == '__main__':
    unittest.main()
