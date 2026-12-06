"""Combined sharing decisions use only synthetic, isolated profiles."""
import hashlib
import sqlite3
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from application import character_bundle_consent as bundle, character_consent, character_rich_consent
from application import steam_observation_consent as observations
from application.character_service import CharacterService, CharacterServiceError
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.elden_save_snapshot import Snapshot, SnapshotError
from application.leaderboard_namespaces import LeaderboardNamespace

OWNER = '550e8400-e29b-41d4-a716-446655440000'
OTHER = '550e8400-e29b-41d4-a716-446655440001'
INSTALL = '550e8400-e29b-41d4-a716-446655440002'
NEW_INSTALL = '550e8400-e29b-41d4-a716-446655440003'
ACCOUNT = '76561197960265729'
ROOT = 'https://eldenringpvp.com'


class SnapshotFixture:
    SnapshotError = SnapshotError

    def __init__(self, path):
        self.path = path

    def snapshot(self, account=None):
        return Snapshot(account or ACCOUNT, self.path, 'synthetic-fingerprint')

    def _has_link_component(self, path):
        return False


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'user.db'
        self.save = self.root / 'ER0000.sl2'
        self.save.write_bytes(b'only synthetic test data')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
            db.executemany('INSERT INTO tracker_characters VALUES (?)', [(OWNER,), (OTHER,)])
        self.settings = [False, None, None, False, None]
        self.ranking = types.SimpleNamespace(
            _CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
            _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None,
            _settings=lambda **kwargs: tuple(self.settings), _base_url=lambda: ROOT,
            _event_permission=lambda **kwargs: True, start_sync=Mock())
        self.tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        self.summary = SaveSummary(int(ACCOUNT), (CharacterSummary(0, 'Fixture', 42, 'samurai', 300),))
        self.service = CharacterService(self.path, self.tracking, self.ranking,
                                        snapshot_module=SnapshotFixture(self.root), parse=lambda value: self.summary)
        self.service._state = 'ready'
        self.service._summary = self.summary
        self.service._token = 'test-token'
        self.service._fingerprint = 'synthetic-fingerprint'
        self.service._digest = hashlib.sha256(self.save.read_bytes()).digest()
        self.saved = {'id': OWNER, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fixture', 'level': 42}
        self.observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': OWNER, 'match': 'consistent_unverified'}]}],
                         'known_characters': [], 'selected_id': OWNER}
        self.patches = [
            patch('application.runtime_paths.FROZEN', True),
            patch('application.runtime_paths.STORE_BUILD', True),
            patch('application.character_service._observation_feature_available', return_value=True),
            patch('application.character_service.character_profiles.selected', return_value=self.saved),
            patch('application.character_service.character_profiles.selected_on_connection', return_value=self.saved),
            patch('application.character_service.character_profiles.verify_selected_legacy', return_value=(False, False)),
            patch('application.character_service.character_profiles.observe', return_value=self.observed),
            patch('application.steam_game_names.rotate_share_token'),
            patch('application.steam_game_names.wake_sync'),
            patch('application.secur.encrypt_value', side_effect=lambda value: value),
            patch.object(self.service, '_status_locked', return_value={}),
            patch.object(self.service, '_schedule_bundle_reconcile'),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def request(self, consent=True, version=True):
        result = {'character_id': OWNER, 'consent': consent, 'snapshot_token': 'test-token'}
        if version:
            result['consent_version'] = bundle.VERSION
        return result

    def read(self, function):
        with closing(sqlite3.connect(self.path)) as db:
            return function(db)

    def test_old_client_ranking_yes_enables_both_shares(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request(version=False))
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: character_rich_consent.allowed(db, OWNER, ROOT, INSTALL)))
        self.assertTrue(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OTHER)))

    def test_existing_ranking_grant_needs_no_new_decision(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, OWNER, True)
            character_rich_consent.set_decision(db, OWNER, False)
            observations.set_publication_consent(db, LeaderboardNamespace.production(), OWNER, False)
        with patch('application.character_service._leaderboard_previews', return_value=(True, {OWNER})), \
             patch('application.character_service.character_profiles.avatar_previews', return_value={}), \
             patch('application.character_service.character_profiles.stats_previews', return_value={}):
            status = CharacterService._status_locked(self.service)
        self.assertFalse(status['selected']['ranking_consent_update_required'])
        self.assertTrue(status['selected']['ranking_bundle_pending'])
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertTrue(self.read(lambda db: character_rich_consent.allowed(db, OWNER, ROOT, INSTALL)))

    def test_prior_withdrawal_delays_sharing_but_keeps_ranking_choice(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            observations._schema(db)
            db.execute('INSERT INTO steam_observation_global_withdrawal VALUES (?,1)', ('store:production',))
        self.service.set_consent(self.request(version=False))
        self.assertFalse(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: character_consent.allowed(db, OWNER)))
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM steam_observation_global_withdrawal')
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))

    def test_pending_rich_withdrawal_delays_both_until_acknowledged(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, OWNER, True)
            character_rich_consent.set_decision(db, OWNER, True, ROOT, INSTALL,
                                                encrypt=lambda value: value)
            character_rich_consent.set_decision(db, OWNER, False)
        self.assertFalse(self.service._reconcile_bundle_once())
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_rich_consent.acknowledge_deletion(db, OWNER, ROOT, INSTALL)
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: character_rich_consent.allowed(db, OWNER, ROOT, INSTALL)))
        self.assertTrue(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))

    def test_absent_or_refused_ranking_does_not_enable_sharing(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.assertTrue(self.service._reconcile_bundle_once())
        self.service.set_consent(self.request(consent=False, version=False))
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertFalse(self.read(lambda db: character_rich_consent.decision(db, OWNER)['allowed']))

    def test_bundle_decisions_are_isolated_by_origin_and_character(self):
        local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            bundle.record(db, OWNER, ROOT, INSTALL)
            self.assertIsNone(bundle.decision(db, OTHER))
            self.assertIsNone(bundle.decision(db, OWNER, namespace=local))
            bundle.record(db, OTHER, local.origin, NEW_INSTALL, namespace=local)
            self.assertIsNone(bundle.decision(db, OTHER))
            self.assertEqual(bundle.decision(db, OTHER, namespace=local)['installation'], NEW_INSTALL)
            with self.assertRaisesRegex(ValueError, 'bundle_identity_changed'):
                bundle.bind_installation(db, OWNER, ROOT, NEW_INSTALL)

    def test_status_reports_old_rich_grant_bound_to_another_installation(self):
        self.settings[:] = [True, NEW_INSTALL, 'synthetic-token', False, ROOT]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, OWNER, True)
            character_rich_consent.set_decision(db, OWNER, True, ROOT, INSTALL,
                                                encrypt=lambda value: value)
            bundle.record(db, OWNER, ROOT, NEW_INSTALL)
        with patch.object(self.service, '_observation_current_installation', return_value=NEW_INSTALL), \
             patch('application.character_service._leaderboard_previews', return_value=(True, {OWNER})), \
             patch('application.character_service.character_profiles.avatar_previews', return_value={}), \
             patch('application.character_service.character_profiles.stats_previews', return_value={}):
            status = CharacterService._status_locked(self.service)
        self.assertTrue(status['selected']['ranking_bundle_pending'])
        self.assertTrue(status['selected']['ranking_bundle_reconnect_required'])
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertTrue(self.read(lambda db: character_rich_consent.allowed(db, OWNER, ROOT, INSTALL)))
        self.assertFalse(self.read(lambda db: character_rich_consent.allowed(db, OWNER, ROOT, NEW_INSTALL)))

    def test_explicit_intent_waits_for_account_and_activates_during_tracking(self):
        self.service.set_consent(self.request())
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertFalse(self.service._reconcile_bundle_once())
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.tracking.run_monitor = self.tracking.fight = True
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertEqual(self.read(lambda db: bundle.decision(db, OWNER)['installation']), INSTALL)
        self.assertTrue(self.read(lambda db: character_rich_consent.decision(db, OWNER)['allowed']))
        self.assertTrue(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OTHER)))
        self.assertTrue(self.read(lambda db: bundle.allows_identity(db, OWNER, ROOT, INSTALL)))
        self.assertFalse(self.read(lambda db: bundle.allows_identity(db, OWNER, ROOT, NEW_INSTALL)))
        self.settings[1] = NEW_INSTALL
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertEqual(self.read(lambda db: bundle.decision(db, OWNER)['installation']), INSTALL)

    def test_withdrawal_during_fight_is_durable_and_not_restored(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request())
        self.assertTrue(self.service._reconcile_bundle_once())
        self.tracking.run_monitor = self.tracking.fight = True
        self.service.set_consent({'character_id': OWNER, 'consent': False, 'snapshot_token': ''})
        self.assertFalse(self.read(lambda db: character_consent.allowed(db, OWNER)))
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertTrue(self.read(lambda db: character_rich_consent.decision(db, OWNER)['delete_pending']))
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))

    def test_withdrawal_is_durable_when_optional_transport_is_unavailable(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request())
        self.assertTrue(self.service._reconcile_bundle_once())
        self.tracking.run_monitor = self.tracking.fight = True
        with patch('application.character_service._observation_feature_available', return_value=False):
            self.service.set_consent({'character_id': OWNER, 'consent': False, 'snapshot_token': ''})
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))

    def test_old_individual_withdrawal_disables_the_whole_participation(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request(version=False))
        self.assertTrue(self.service._reconcile_bundle_once())
        with self.assertRaisesRegex(CharacterServiceError, 'sharing_managed_by_ranking'):
            self.service.set_consent(self.request(version=False), observations=True)
        self.service.set_consent(self.request(consent=False, version=False), rich=True)
        self.assertFalse(self.read(lambda db: character_consent.allowed(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))

    def test_old_client_selection_refusal_never_revives_bundle(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request())
        self.assertTrue(self.service._reconcile_bundle_once())
        def select(path, summary, slot, **kwargs):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                kwargs['on_selected'](db, OWNER)
            return OWNER
        request = {'account_id': ACCOUNT, 'slot_index': 0, 'existing_id': OWNER,
                   'confirm_ambiguous': False, 'associate_legacy': False,
                   'snapshot_token': 'test-token', 'ranking_consent': False}
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch.object(self.service, '_prepare_selected_scoped'):
            self.service.select(request)
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))
        self.assertFalse(self.read(lambda db: character_consent.allowed(db, OWNER)))
        self.assertFalse(self.read(lambda db: observations.publication_allowed(db, LeaderboardNamespace.production(), OWNER)))

    def test_regrant_rotates_observation_epoch_and_does_not_inherit_history(self):
        self.settings[:] = [True, INSTALL, 'synthetic-token', False, ROOT]
        self.service.set_consent(self.request())
        self.assertTrue(self.service._reconcile_bundle_once())
        def epoch(db):
            return db.execute('SELECT token FROM steam_observation_authorizations WHERE owner=?', (OWNER,)).fetchone()[0]
        before = self.read(epoch)
        self.service.set_consent({'character_id': OWNER, 'consent': False, 'snapshot_token': ''})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            # Simulate the server's acknowledgement of deletion in isolation.
            db.execute('UPDATE character_rich_consent SET delete_pending=0,server=NULL,installation=NULL,token=NULL')
        self.service.set_consent(self.request())
        self.assertTrue(self.service._reconcile_bundle_once())
        self.assertNotEqual(before, self.read(epoch))

    def test_wrong_version_and_false_with_version_are_rejected(self):
        for value in ('unknown', '', 'ranking-bundle-v2'):
            with self.assertRaisesRegex(CharacterServiceError, 'invalid_request'):
                self.service.set_consent(dict(self.request(), consent_version=value))
        with self.assertRaisesRegex(CharacterServiceError, 'invalid_request'):
            self.service.set_consent(self.request(consent=False))
        self.assertIsNone(self.read(lambda db: bundle.decision(db, OWNER)))


if __name__ == '__main__':
    unittest.main()
