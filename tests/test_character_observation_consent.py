import hashlib
import sqlite3
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import character_consent, runtime_paths, steam_observation_consent
from application.character_service import CharacterService, CharacterServiceError, _observation_feature_available as real_observation_feature_available
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.leaderboard_namespaces import LeaderboardNamespace
from tests.test_character_service import ACCOUNT, IDENT, FakeSnapshot


class CharacterObservationConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'ER0000.sl2').write_bytes(b'synthetic save')
        self.database = root / 'user.db'
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES (?)', (IDENT,))
        self.tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        self.ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
            _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None,
            _settings=lambda **_: (True, 'synthetic-installation', b'token', False, 'https://eldenringpvp.com'),
            _base_url=lambda: 'https://eldenringpvp.com', _event_permission=lambda **_: True)
        self.summary = SaveSummary(int(ACCOUNT), (CharacterSummary(0, 'Fictif', 42, 'samurai', 300),))
        self.service = CharacterService(self.database, self.tracking, self.ranking,
                                        snapshot_module=FakeSnapshot(root), parse=lambda _: self.summary)
        self.service._state, self.service._summary, self.service._fingerprint = 'ready', self.summary, 'fingerprint'
        self.service._digest = hashlib.sha256(b'synthetic save').digest()
        self.service._token = 'synthetic-snapshot'
        self.saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif', 'level': 42}
        self.observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                         'known_characters': [], 'selected_id': IDENT}
        for item in (patch.object(runtime_paths, 'FROZEN', True), patch.object(runtime_paths, 'STORE_BUILD', True),
                     patch('application.character_service._observation_feature_available',
                           side_effect=lambda: runtime_paths.FROZEN and runtime_paths.STORE_BUILD),
                     patch('application.character_service.character_profiles.selected', return_value=self.saved),
                     patch('application.character_service.character_profiles.selected_on_connection', return_value=self.saved),
                     patch('application.character_service.character_profiles.verify_selected_legacy', return_value=(False, False)),
                     patch('application.character_service.character_profiles.observe', return_value=self.observed),
                     patch.object(self.service, '_status_locked', return_value={})):
            item.start()
            self.addCleanup(item.stop)

    def test_explicit_opt_in_requires_ranking_consent_and_revokes_during_combat(self):
        request = {'character_id': IDENT, 'consent': True, 'snapshot_token': 'synthetic-snapshot'}
        with self.assertRaisesRegex(CharacterServiceError, 'character_consent_required'):
            self.service.set_consent(request, observations=True)
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, IDENT, True)
            db.commit()
        self.assertTrue(self.service.set_consent(request, observations=True)['success'])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertTrue(steam_observation_consent.publication_allowed(db, LeaderboardNamespace.production(), IDENT))
        self.tracking.run_monitor = self.tracking.fight = True
        request['consent'] = False
        self.assertTrue(self.service.set_consent(request, observations=True)['success'])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertFalse(steam_observation_consent.publication_allowed(db, LeaderboardNamespace.production(), IDENT))

    def test_unavailable_outside_store_and_stale_grant_rejected(self):
        request = {'character_id': IDENT, 'consent': True, 'snapshot_token': 'wrong'}
        with self.assertRaisesRegex(CharacterServiceError, 'stale_snapshot'):
            self.service.set_consent(request, observations=True)
        with patch.object(runtime_paths, 'STORE_BUILD', False):
            with self.assertRaisesRegex(CharacterServiceError, 'observation_unavailable'):
                self.service.set_consent(request, observations=True)

    def test_ranking_withdrawal_also_revokes_observation_opt_in_atomically(self):
        ns = LeaderboardNamespace.production()
        with closing(sqlite3.connect(self.database)) as db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, IDENT, True)
            steam_observation_consent.set_publication_consent(db, ns, IDENT, True)
            db.commit()
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, IDENT, False)
            self.assertFalse(steam_observation_consent.publication_allowed(db, ns, IDENT))
            db.rollback()
            self.assertTrue(character_consent.allowed(db, IDENT))
            self.assertTrue(steam_observation_consent.publication_allowed(db, ns, IDENT))
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, IDENT, False)
            db.commit()
            self.assertFalse(steam_observation_consent.publication_allowed(db, ns, IDENT))

    def test_feature_capability_is_not_claimed_by_an_old_store_stub(self):
        import application
        # Inspect the real capability function instead of the fixture override.
        with patch('application.character_service._observation_feature_available', real_observation_feature_available), \
             patch.object(application, 'steam_observation_sync', types.SimpleNamespace(), create=True):
            self.assertFalse(real_observation_feature_available())
        with patch('application.character_service._observation_feature_available', real_observation_feature_available), \
             patch.object(application, 'steam_observation_sync', types.SimpleNamespace(publication_available=lambda: True), create=True):
            self.assertTrue(real_observation_feature_available())

    def test_only_a_bound_store_credential_is_treated_as_current_installation(self):
        import uuid
        settings = self.database.parent / 'settings.db'
        ident = str(uuid.uuid4())
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard(id INTEGER,uuid TEXT,token BLOB,server_url TEXT)')
            db.execute('INSERT INTO online_leaderboard VALUES(1,?,?,?)', (ident, b'protected', 'https://eldenringpvp.com'))
        self.ranking._database = lambda **_: settings
        self.assertEqual(self.service._observation_current_installation(), ident)
        with closing(sqlite3.connect(settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET token=NULL')
        self.assertIsNone(self.service._observation_current_installation())


if __name__ == '__main__':
    unittest.main()
