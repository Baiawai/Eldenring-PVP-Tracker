import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask

from application import support_diagnostics


class _Service:
    def __init__(self):
        self.ranking = mock.Mock()
        self.ranking.participation_diagnostic.return_value = {
            'configured': True, 'enabled': False, 'sync': 'steam_login_required', 'identity': 'bound',
            'transition_nonce': 'private-nonce', 'uuid': 'private-id', 'server': 'private-url'}

    def diagnostic_status(self, *, participation=False):
        return {'state': 'copy_error', 'stage': 'snapshot', 'reason': 'source_changed',
                'secret': 'player-name-and-account', 'selected': True, 'snapshot_ready': False,
                'character_consent': False, 'tracking': True, 'blocked': True}


class SupportDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        self.service = _Service()
        support_diagnostics.register_routes(app, self.service)
        self.client = app.test_client()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'tracker-errors.log'

    def _log(self, content):
        self.path.write_text(content, encoding='utf-8')
        return mock.patch.object(support_diagnostics.error_log, 'selected_log',
                                 return_value=(self.path, True))

    def test_character_report_does_not_expose_extra_status_fields(self):
        response = self.client.get('/diagnostics/characters')
        text = response.get_data(as_text=True)
        self.assertIn('character_state=copy_error', text)
        self.assertIn('character_reason=source_changed', text)
        self.assertNotIn('player-name-and-account', text)
        self.assertEqual('no-store', response.headers['Cache-Control'])
        self.assertTrue(response.content_type.startswith('text/plain'))

    def test_character_report_rejects_unrecognized_reason_and_stage(self):
        with mock.patch.object(_Service, 'diagnostic_status', return_value={
            'state': 'error', 'stage': 'private_name', 'reason': 'private_name'}):
            text = self.client.get('/diagnostics/characters').get_data(as_text=True)
        self.assertIn('character_stage=none', text)
        self.assertIn('character_reason=none', text)
        self.assertNotIn('private_name', text)

    def test_participation_report_is_short_plain_text_without_credentials(self):
        response = self.client.get('/diagnostics/participation?name=private-name')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'text/plain')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        text = response.get_data(as_text=True)
        self.assertLess(len(text), 600)
        for line in ('character_state=copy_error', 'character_reason=source_changed', 'selected=yes',
                     'snapshot_ready=no', 'blocked=yes', 'tracking=yes', 'character_consent=no',
                     'configured=yes', 'enabled=no', 'identity=bound', 'sync=steam_login_required'):
            self.assertIn(line, text.splitlines())
        for field in ('private-', 'player-name', 'transition_nonce', 'uuid', 'token'):
            self.assertNotIn(field, text)
        self.assertEqual(self.client.post('/diagnostics/participation').status_code, 405)

    def test_participation_report_rejects_injected_codes_and_non_boolean_flags(self):
        self.service.ranking.participation_diagnostic.return_value = {
            'sync': 'success\nprivate', 'identity': 'private', 'enabled': 1, 'configured': 'private'}
        with mock.patch.object(self.service, 'diagnostic_status', return_value={
                'state': 'private', 'stage': 'private', 'reason': 'private', 'selected': {'name': 'private'},
                'snapshot_ready': 'private', 'character_consent': 'private'}):
            text = self.client.get('/diagnostics/participation').get_data(as_text=True)
        self.assertNotIn('private', text)
        self.assertIn('enabled=unknown', text)
        self.assertIn('character_consent=unknown', text)
        self.assertIn('sync=unavailable', text)
        self.assertIn('identity=unavailable', text)

    def test_participation_report_keeps_available_half_after_failure(self):
        with mock.patch.object(self.service, 'diagnostic_status', side_effect=OSError('private-path')):
            text = self.client.get('/diagnostics/participation').get_data(as_text=True)
        self.assertIn('character_state=unavailable', text)
        self.assertIn('sync=steam_login_required', text)
        self.assertNotIn('private-path', text)
        self.service.ranking.participation_diagnostic.side_effect = ValueError('private-id')
        text = self.client.get('/diagnostics/participation').get_data(as_text=True)
        self.assertIn('character_state=copy_error', text)
        self.assertIn('enabled=unknown', text)
        self.assertNotIn('private-id', text)

    def test_participation_report_shows_only_known_migration_blocks(self):
        for state in ('legacy_local_migration_pending', 'legacy_local_migration_unverifiable', 'private-name'):
            app = Flask(__name__)
            support_diagnostics.register_routes(app, self.service, migration_state=state)
            text = app.test_client().get('/diagnostics/participation').get_data(as_text=True)
            self.assertEqual('migration=' + state in text.splitlines(), state != 'private-name')
            self.assertNotIn('private-name', text)

    def test_shareable_log_is_allowlisted_but_raw_report_shows_excerpt(self):
        log = ('2026-12-10T12:00:00 - diagnostic=capture_wgc:failed source=capture_backend.py line=20 exception=OSError\n'
               '2026-12-10T12:00:01 - character selection stage=request reason=sqlite sqlite_code=5\n'
               '2026-12-10T12:00:02 - Steam ping stage=helper reason=failed code=3\n'
               '2026-12-10T12:00:03 - diagnostic=capture_wgc:failed source=C:/Users/Secret\n'
               'Traceback: C:/Users/Secret player@example.com\n')
        with self._log(log):
            safe = self.client.get('/diagnostics/log').get_data(as_text=True)
            raw = self.client.get('/diagnostics/log/raw').get_data(as_text=True)
        self.assertIn('source=capture_backend.py', safe)
        self.assertIn('character selection stage=request', safe)
        self.assertIn('Steam ping stage=helper', safe)
        self.assertNotIn('Secret', safe)
        self.assertNotIn('player@example.com', safe)
        self.assertIn('C:/Users/Secret', raw)
        self.assertIn('WARNING', raw)

    def test_output_is_bounded_and_only_recent_entries_are_included(self):
        log = 'X' * (70 * 1024) + '\n' + ''.join(
            f'2026-12-10T12:00:00 - diagnostic=capture_wgc:failed winerror={i}\n' for i in range(30))
        with self._log(log):
            safe = self.client.get('/diagnostics/log').get_data(as_text=True)
            raw = self.client.get('/diagnostics/log/raw').get_data(as_text=True)
        self.assertIn('tail_truncated=true', safe)
        self.assertIn('older_valid_entries_omitted=5', safe)
        self.assertNotIn('winerror=0\n', safe)
        self.assertIn('winerror=29\n', safe)
        self.assertLess(len(raw), 66 * 1024)

    def test_missing_and_unreadable_logs_are_distinguished(self):
        with mock.patch.object(support_diagnostics.error_log, 'selected_log', return_value=(self.path, False)):
            self.assertIn('log=missing_or_unavailable', self.client.get('/diagnostics/log').get_data(as_text=True))
        with mock.patch.object(support_diagnostics.error_log, 'selected_log', return_value=(self.path, True)):
            self.assertIn('log=unavailable', self.client.get('/diagnostics/log').get_data(as_text=True))

    def test_http_observation_reason_is_allowlisted_for_sharing(self):
        log = ('2026-12-10T12:00:00 - diagnostic=application:logging_error exception=HTTPError remote_reason=participation_changed\n'
               '2026-12-10T12:00:01 - diagnostic=application:logging_error exception=HTTPError remote_reason=private-user\n')
        with self._log(log):
            text = self.client.get('/diagnostics/log').get_data(as_text=True)
        self.assertIn('remote_reason=participation_changed', text)
        self.assertNotIn('private-user', text)

    def test_helper_timeout_phase_is_allowlisted_for_sharing(self):
        log = ('2026-12-10T12:00:00 - diagnostic=steam_helper:timeout helper_phase=snapshot\n'
               '2026-12-10T12:00:01 - diagnostic=steam_helper:timeout helper_phase=shutdown\n'
               '2026-12-10T12:00:02 - diagnostic=steam_helper:timeout helper_phase=private-user\n'
               '2026-12-10T12:00:03 - diagnostic=steam_helper:failed helper_phase=snapshot\n')
        with self._log(log):
            text = self.client.get('/diagnostics/log').get_data(as_text=True)
        self.assertIn('helper_phase=snapshot', text)
        self.assertIn('helper_phase=shutdown', text)
        self.assertNotIn('private-user', text)
        self.assertNotIn('diagnostic=steam_helper:failed', text)


if __name__ == '__main__':
    unittest.main()
