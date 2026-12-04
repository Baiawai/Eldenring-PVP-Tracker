"""Exercise Store identity changes using disposable character/settings databases."""
import importlib.util
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import __main__
from flask import Flask

from application import steam_observation_consent as consent
from application.leaderboard_namespaces import LeaderboardNamespace


class StoreIdentityLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_patch = patch.object(__main__, 'app', Flask('store-identity-lifecycle'), create=True)
        cls.app_patch.start()
        path = Path(__file__).resolve().parents[1] / 'application' / 'online_leaderboard.py'
        spec = importlib.util.spec_from_file_location('application._online_store_identity_test', path)
        cls.online = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.online)

    @classmethod
    def tearDownClass(cls):
        cls.app_patch.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.user = Path(self.tmp.name) / 'user.db'
        self.setting = Path(self.tmp.name) / 'settings.db'
        sqlite3.connect(self.user).close()
        self.ns = LeaderboardNamespace.production()
        self.owner, self.installation = str(uuid.uuid4()), str(uuid.uuid4())
        for item in (patch.object(self.online, 'FROZEN', True), patch.object(self.online, 'STORE_BUILD', True),
                     patch.object(self.online.init, 'database_user', str(self.user)),
                     patch.object(self.online.init, 'database_setting', str(self.setting)),
                     patch.object(self.online, 'active_namespace', return_value=self.ns)):
            item.start()
            self.addCleanup(item.stop)

    def grant(self):
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, True)
            db.commit()
            def acknowledge(payload):
                return {'observation_consent_supported': True,
                        'observation_consent': payload['observation_consent']}
            self.assertTrue(consent.prepare_grants(db, self.ns, self.installation,
                                                   {self.owner}, acknowledge, lambda: True))

    def test_removal_intent_survives_restart_before_settings_change(self):
        self.grant()
        self.online._store_begin_observation_withdrawal(self.ns)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertFalse(consent.publication_allowed(db, self.ns, self.owner))
            self.assertTrue(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])
        self.assertTrue(self.online._store_observation_identity_in_use(self.ns))
        with self.assertRaises(ValueError):
            self.online._store_finish_observation_withdrawal(self.ns, disabled=False)
        self.online._store_finish_observation_withdrawal(self.ns, disabled=True)
        self.assertTrue(self.online._store_observation_identity_in_use(self.ns))

    def test_no_credential_loss_when_remote_withdrawal_is_unavailable(self):
        self.grant()
        self.online._store_begin_observation_withdrawal(self.ns)
        self.online._store_finish_observation_withdrawal(self.ns, disabled=True)
        from application import steam_observation_sync
        with patch.object(steam_observation_sync, 'drain_for_identity_change', return_value=False, create=True):
            self.assertFalse(self.online._store_drain_observations_before_identity_change(self.ns))
        self.assertTrue(self.online._store_observation_identity_in_use(self.ns))

    def test_acknowledged_withdrawal_releases_identity(self):
        self.grant()
        self.online._store_begin_observation_withdrawal(self.ns)
        self.online._store_finish_observation_withdrawal(self.ns, disabled=True)
        def drain():
            with closing(sqlite3.connect(self.user)) as db:
                return consent.drain_revocations(db, self.ns, self.installation,
                    lambda payload: {'observation_consent_supported': True,
                                     'observation_consent': payload['observation_consent']})
        from application import steam_observation_sync
        with patch.object(steam_observation_sync, 'drain_for_identity_change', side_effect=drain, create=True):
            self.assertTrue(self.online._store_drain_observations_before_identity_change(self.ns))
        self.assertFalse(self.online._store_observation_identity_in_use(self.ns))

    def test_missing_user_database_fails_closed_instead_of_creating_one(self):
        self.user.unlink()
        with self.assertRaises(ValueError):
            self.online._store_observation_identity_in_use(self.ns)
        self.assertFalse(self.user.exists())

    def test_development_mode_does_not_change_or_require_store_state(self):
        with patch.object(self.online, 'FROZEN', False):
            self.user.unlink()
            self.online._store_begin_observation_withdrawal(self.ns)
            self.assertFalse(self.online._store_observation_identity_in_use(self.ns))
            self.assertTrue(self.online._store_drain_observations_before_identity_change(self.ns))
        self.assertFalse(self.user.exists())

    def test_global_disable_with_keep_does_not_revoke_observations(self):
        self.grant()
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=1,event_permission=1,uuid=?,token=?,server_url=?,server_consent_url=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com', 'https://eldenringpvp.com'))
        from application import steam_game_names
        with patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'), \
             patch.object(self.online, 'start_sync'), \
             patch.object(steam_game_names, 'rotate_share_token'), \
             patch.object(steam_game_names, 'wake_sync'):
            with self.online.app.test_request_context('/online-leaderboard/settings', method='POST',
                                                      json={'enabled': False, 'remove': False}):
                result = self.online._online_leaderboard_settings_impl()
        self.assertEqual(result.status_code, 200)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertTrue(consent.publication_allowed(db, self.ns, self.owner))
            self.assertFalse(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])

    def test_global_disable_with_remove_persists_intent_before_settings(self):
        self.grant()
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=1,event_permission=1,uuid=?,token=?,server_url=?,server_consent_url=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com', 'https://eldenringpvp.com'))
        from application import steam_game_names
        with patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'), \
             patch.object(self.online, 'start_sync'), \
             patch.object(steam_game_names, 'rotate_share_token'), \
             patch.object(steam_game_names, 'wake_sync'):
            with self.online.app.test_request_context('/online-leaderboard/settings', method='POST',
                                                      json={'enabled': False, 'remove': True}):
                result = self.online._online_leaderboard_settings_impl()
        self.assertEqual(result.status_code, 200)
        with closing(sqlite3.connect(self.user)) as db:
            self.assertFalse(consent.publication_allowed(db, self.ns, self.owner))
            self.assertTrue(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])
        self.assertEqual(self.online._settings()[:4], (False, self.installation, b'synthetic', True))

    def test_invalid_transition_does_not_create_withdrawal_intent(self):
        self.grant()
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=1,event_permission=1,uuid=?,token=?,server_url=?,server_consent_url=?,server_transition_nonce=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com', 'https://eldenringpvp.com', 'expected-token'))
        with patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'):
            with self.online.app.test_request_context('/online-leaderboard/settings', method='POST',
                                                      json={'enabled': False, 'remove': True, 'transition_nonce': 'wrong'}):
                result, status = self.online._online_leaderboard_settings_impl()
        self.assertEqual(status, 409)
        self.assertEqual(result.get_json()['error'], 'fresh_consent_required')
        with closing(sqlite3.connect(self.user)) as db:
            self.assertTrue(consent.publication_allowed(db, self.ns, self.owner))
            self.assertFalse(consent.publication_decision(db, self.ns, self.owner)['delete_pending'])

    def test_interrupted_global_removal_cannot_be_replaced_by_keep(self):
        self.grant()
        self.online._store_begin_observation_withdrawal(self.ns)
        with patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'):
            with self.online.app.test_request_context('/online-leaderboard/settings', method='POST',
                                                      json={'enabled': False, 'remove': False}):
                result, status = self.online._online_leaderboard_settings_impl()
        self.assertEqual(status, 409)
        self.assertEqual(result.get_json()['error'], 'observation_withdrawal_pending')
        self.assertTrue(self.online._store_observation_global_withdrawal_pending(self.ns))

    def test_profile_delete_waits_for_observation_withdrawal(self):
        self.grant()
        self.online._store_begin_observation_withdrawal(self.ns)
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=0,delete_pending=1,uuid=?,token=?,server_url=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com'))
        from application import character_enriched_sync
        with patch.object(character_enriched_sync, 'has_pending', return_value=False), \
             patch.object(self.online, '_store_drain_observations_before_identity_change', return_value=False), \
             patch.object(self.online, '_call') as request, \
             patch.object(self.online, '_clear_event_outbox') as clear:
            self.assertEqual(self.online._sync_impl(), 'delete_failed')
        request.assert_not_called()
        clear.assert_not_called()
        self.assertEqual(self.online._settings()[:4], (False, self.installation, b'synthetic', True))

    def test_profile_delete_can_proceed_after_withdrawal_acknowledgement(self):
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=0,delete_pending=1,uuid=?,token=?,server_url=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com'))
        from application import character_enriched_sync
        with patch.object(character_enriched_sync, 'has_pending', return_value=False), \
             patch.object(self.online, '_stored_token', return_value='synthetic-token'), \
             patch.object(self.online, '_call') as request, \
             patch.object(self.online, '_clear_event_outbox') as clear:
            self.assertEqual(self.online._sync_impl(), 'deleted')
        request.assert_called_once()
        self.assertEqual(request.call_args.args[:2], ('DELETE', 'remote:profile'))
        clear.assert_called_once()
        self.assertEqual(self.online._settings()[:4], (False, None, None, False))

    def test_expired_login_does_not_replace_identity_with_active_grant(self):
        self.grant()
        with closing(self.online._db()) as db, db:
            db.execute('UPDATE online_leaderboard SET enabled=1,uuid=?,token=?,server_url=?,server_consent_url=? WHERE id=1',
                       (self.installation, b'synthetic', 'https://eldenringpvp.com', 'https://eldenringpvp.com'))
        failure = HTTPError('https://invalid.example', 401, 'unauthorized', None, None)
        with patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'), \
             patch.object(self.online, '_credentials', return_value='synthetic-token'), \
             patch.object(self.online.init, 'get_selected_language', return_value='eng'), \
             patch.object(self.online, '_call', side_effect=failure):
            with self.online.app.test_request_context('/online-leaderboard/steam-login', method='POST'):
                result, status = self.online.online_leaderboard_steam_login()
        self.assertEqual(status, 409)
        self.assertEqual(result.get_json()['error'], 'observation_identity_in_use')
        self.assertEqual(self.online._settings()[1:3], (self.installation, b'synthetic'))

    def test_recovery_does_not_replace_identity_with_active_grant(self):
        self.grant()
        with patch.object(self.online, '_RECOVERY_GRANT', 'a' * 64), \
             patch.object(self.online, '_base_url', return_value='https://eldenringpvp.com'), \
             patch.object(self.online, '_credentials', return_value='synthetic-token'), \
             patch.object(self.online, '_call') as request:
            with self.online.app.test_request_context('/online-leaderboard/steam-recovery', method='POST',
                                                      json={'uuid': str(uuid.uuid4())}):
                result, status = self.online.online_leaderboard_steam_recovery()
        self.assertEqual(status, 409)
        self.assertEqual(result.get_json()['error'], 'observation_identity_in_use')
        request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
