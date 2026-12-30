import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask

from application import support_diagnostics


class _Service:
    def diagnostic_status(self):
        return {'state': 'copy_error', 'stage': 'snapshot', 'reason': 'source_changed',
                'secret': 'player-name-and-account'}


class SupportDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        support_diagnostics.register_routes(app, _Service())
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
