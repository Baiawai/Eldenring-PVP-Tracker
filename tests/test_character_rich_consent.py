"""Enriched profile decisions use isolated databases and require explicit opt-in."""
import sqlite3
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from application import character_consent, character_rich_consent as rich
from application.character_service import CharacterService
from application.leaderboard_namespaces import LeaderboardNamespace

CHARACTER = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'
ROOT = 'http://127.0.0.1:8000'
INSTALLATION = '33333333-3333-4333-8333-333333333333'


class RichConsentTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
        self.db.executemany('INSERT INTO tracker_characters VALUES(?)', [(CHARACTER,), (OTHER,)])
        self.db.commit()

    def allow_ranking(self):
        self.db.execute('BEGIN IMMEDIATE')
        character_consent.set_decision(self.db, CHARACTER, True)
        self.db.commit()

    def test_no_consent_is_not_inherited_from_ranking(self):
        self.allow_ranking()
        self.assertFalse(rich.allowed(self.db, CHARACTER, ROOT, INSTALLATION))
        self.assertFalse(rich.decision(self.db, CHARACTER)['decided'])
        self.assertEqual([], rich.pending_deletions(self.db))

    def test_token_is_encrypted_before_persistence_and_bound_to_origin(self):
        self.allow_ranking()
        self.db.execute('BEGIN IMMEDIATE')
        rich.set_decision(self.db, CHARACTER, True, ROOT, INSTALLATION, encrypt=lambda value: b'ENC:' + value.encode())
        self.db.commit()
        row = self.db.execute('SELECT token FROM character_rich_consent WHERE character_id=?', (CHARACTER,)).fetchone()
        self.assertTrue(row[0].startswith(b'ENC:'))
        self.assertEqual(68, len(row[0]))
        self.assertTrue(rich.allowed(self.db, CHARACTER, ROOT, INSTALLATION))
        self.assertFalse(rich.allowed(self.db, CHARACTER, 'http://localhost:8000', INSTALLATION))
        self.assertNotIn('token', rich.decision(self.db, CHARACTER))
        self.assertFalse(rich.allowed(self.db, OTHER, ROOT, INSTALLATION))

    def test_revocation_is_durable_and_reenable_requires_matching_ack(self):
        self.allow_ranking()
        self.db.execute('BEGIN IMMEDIATE')
        rich.set_decision(self.db, CHARACTER, True, ROOT, INSTALLATION, encrypt=lambda value: ('encrypted:' + value).encode())
        self.db.commit()
        self.db.execute('BEGIN IMMEDIATE')
        rich.set_decision(self.db, CHARACTER, False)
        self.db.commit()
        pending = rich.pending_deletions(self.db)
        self.assertEqual((CHARACTER, ROOT, INSTALLATION), pending[0][:3])
        self.assertFalse(rich.allowed(self.db, CHARACTER, ROOT, INSTALLATION))
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'rich_deletion_pending'):
            rich.set_decision(self.db, CHARACTER, True, ROOT, INSTALLATION, encrypt=lambda value: value)
        rich.acknowledge_deletion(self.db, CHARACTER, ROOT, 'wrong-installation')
        self.assertTrue(rich.decision(self.db, CHARACTER)['delete_pending'])
        rich.acknowledge_deletion(self.db, CHARACTER, ROOT, INSTALLATION)
        self.db.commit()
        self.assertFalse(rich.decision(self.db, CHARACTER)['delete_pending'])
        self.assertEqual([], rich.pending_deletions(self.db))
        self.assertIsNone(self.db.execute('SELECT token FROM character_rich_consent').fetchone()[0])

    def test_opt_in_fails_closed_without_existing_character_consent_or_context(self):
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            rich.set_decision(self.db, CHARACTER, True, ROOT, INSTALLATION, encrypt=lambda value: value)
        self.db.rollback()
        self.allow_ranking()
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'rich_account_required'):
            rich.set_decision(self.db, CHARACTER, True, None, None, encrypt=lambda value: value)
        self.db.rollback()
        self.assertFalse(rich.allowed(self.db, CHARACTER, ROOT, INSTALLATION))

    def test_revoke_during_combat_with_no_snapshot_is_durable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
                db.execute('INSERT INTO tracker_characters VALUES(?)', (CHARACTER,))
                character_consent.set_decision(db, CHARACTER, True)
                rich.set_decision(db, CHARACTER, True, ROOT, INSTALLATION, encrypt=lambda value: ('encrypted:' + value).encode())
            service = object.__new__(CharacterService)
            service.database_path = path
            service.namespace = LeaderboardNamespace.production()
            service._scope = {}
            service._operation = threading.RLock()
            service._selected = lambda: {'id': CHARACTER}
            service._status_locked = lambda: {'selected': {'id': CHARACTER}}
            service.tracking = SimpleNamespace(run_monitor=True, fight=True)
            calls = []
            service.ranking = SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _LOCK=threading.Lock(), start_sync=lambda: calls.append(True))
            with patch('application.character_profiles.selected_on_connection', return_value={'id': CHARACTER}):
                result = service.set_consent({'character_id': CHARACTER, 'consent': False, 'snapshot_token': ''}, rich=True)
            self.assertTrue(result['success'])
            self.assertEqual([True], calls)
            with closing(sqlite3.connect(path)) as db:
                self.assertTrue(rich.decision(db, CHARACTER)['delete_pending'])
                self.assertFalse(rich.allowed(db, CHARACTER, ROOT, INSTALLATION))


if __name__ == '__main__':
    unittest.main()
