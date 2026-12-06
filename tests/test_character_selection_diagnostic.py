"""Selection diagnostics never expose a player's private data."""
import hashlib
import sqlite3
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from application.character_service import CharacterService, CharacterServiceError, register_routes
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.elden_save_snapshot import Snapshot, SnapshotError


class SelectionDiagnosticTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'ER0000.sl2').write_bytes(b'test save')
        account = '76561197960265729'
        self.summary = SaveSummary(int(account), (CharacterSummary(0, 'Private Name', 42, 'samurai', 100),))
        class FakeSnapshot:
            SnapshotError = SnapshotError
            def snapshot(inner, account_id):
                return Snapshot(account_id, self.root, 'fixture')
            def _has_link_component(inner, path):
                return False
        tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                        _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None)
        self.service = CharacterService(self.root / 'isolated.db', tracking, ranking,
                                        snapshot_module=FakeSnapshot(), parse=lambda _: self.summary)
        self.service._state = 'ready'
        self.service._summary = self.summary
        self.service._token = 'token'
        self.service._digest = hashlib.sha256(b'test save').digest()
        app = Flask(__name__)
        register_routes(app, self.service)
        self.client = app.test_client()
        self.request = {'account_id': account, 'slot_index': 0, 'existing_id': None,
                        'confirm_ambiguous': False, 'associate_legacy': True, 'snapshot_token': 'token'}
        self.patches = [patch('application.character_service.runtime_paths.data_dir', return_value=self.root),
                        patch.object(self.service, '_selected', return_value=None)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_sqlite_failure_logs_stage_and_code_not_exception_message(self):
        error = sqlite3.OperationalError('private path and Private Name')
        error.sqlite_errorcode = 5
        with patch('application.character_service.character_profiles.select', side_effect=error):
            response = self.client.post('/characters/select', json=self.request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['error'], 'unavailable')
        log = (self.root / 'tracker-errors.log').read_text(encoding='utf-8')
        self.assertIn('stage=selection_profile reason=sqlite sqlite_code=5', log)
        self.assertNotIn('private path', log)
        self.assertNotIn('Private Name', log)
        self.assertNotIn(self.request['account_id'], log)

    def test_active_match_records_only_fixed_reason_and_preserves_response(self):
        def select(*args, on_selected, **kwargs):
            on_selected(None, 'fixture')
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch('application.legacy_interrupted_match.park_for_first_selection', return_value=False), \
             patch.object(self.service, '_prepare_selected_scoped', side_effect=CharacterServiceError('active_match')):
            response = self.client.post('/characters/select', json=self.request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['error'], 'active_match')
        log = (self.root / 'tracker-errors.log').read_text(encoding='utf-8')
        self.assertIn('stage=selection_legacy_preparation reason=active_match', log)
        self.assertEqual(len(log.splitlines()), 1)
        self.assertNotIn('Private Name', log)

    def test_allowed_legacy_failure_codes_are_recorded(self):
        for reason in ('legacy_scores_unreadable', 'ambiguous_match_state'):
            with self.subTest(reason=reason), \
                 patch('application.character_service.character_profiles.select', side_effect=ValueError(reason)):
                response = self.client.post('/characters/select', json=self.request)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.get_json()['error'], reason)
        log = (self.root / 'tracker-errors.log').read_text(encoding='utf-8')
        self.assertIn('reason=legacy_scores_unreadable', log)
        self.assertIn('reason=ambiguous_match_state', log)
        self.assertEqual(len(log.splitlines()), 2)

    def test_unknown_error_message_and_request_are_never_recorded(self):
        error = ValueError('private path and Private Name')
        with patch('application.character_service.character_profiles.select', side_effect=error):
            response = self.client.post('/characters/select', json=self.request)
        self.assertEqual(response.status_code, 409)
        log = (self.root / 'tracker-errors.log').read_text(encoding='utf-8')
        self.assertIn('stage=selection_profile reason=other', log)
        self.assertNotIn('private path', log)
        self.assertNotIn('Private Name', log)
        self.assertNotIn(self.request['account_id'], log)

    def test_unavailable_log_destination_does_not_change_selection_error(self):
        with patch('application.character_service.runtime_paths.data_dir', side_effect=OSError('unavailable')), \
             patch('application.character_service.tempfile.gettempdir', side_effect=OSError('unavailable')), \
             patch('application.character_service.character_profiles.select',
                   side_effect=sqlite3.OperationalError('private database path')):
            response = self.client.post('/characters/select', json=self.request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['error'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
