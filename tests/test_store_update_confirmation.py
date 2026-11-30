"""Update notices use isolated data and never depend on Store availability."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application import store_update_confirmation as notice


class UpdateConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.data_dir = patch.object(notice, 'data_dir', return_value=self.directory)
        self.data_dir.start()
        self.addCleanup(self.data_dir.stop)
        self.eligible = patch.object(notice, '_eligible', return_value=True)
        self.eligible.start()
        self.addCleanup(self.eligible.stop)

    def test_only_newer_running_version_has_a_notice_and_read_does_not_consume(self):
        with patch.object(notice, 'APP_VERSION', '1.0.11.0'):
            self.assertTrue(notice.mark_requested())
            self.assertIsNone(notice.get_notice())
        with patch.object(notice, 'APP_VERSION', '1.0.10.0'):
            self.assertIsNone(notice.get_notice())
        with patch.object(notice, 'APP_VERSION', '1.0.12.0'):
            self.assertEqual(notice.get_notice(), {'version': '1.0.12.0'})
            self.assertEqual(notice.get_notice(), {'version': '1.0.12.0'})
            self.assertFalse(notice.acknowledge('1.0.11.0'))
            self.assertTrue(notice.acknowledge('1.0.12.0'))
            self.assertIsNone(notice.get_notice())

    def test_failed_request_does_not_generate_future_notice(self):
        with patch.object(notice, 'APP_VERSION', '1.0.11.0'):
            self.assertTrue(notice.mark_requested())
            self.assertTrue(notice.clear_request())
        with patch.object(notice, 'APP_VERSION', '1.0.12.0'):
            self.assertIsNone(notice.get_notice())

    def test_invalid_or_oversized_marker_is_ignored(self):
        path = self.directory / notice._MARKER
        for contents in ('invalid', json.dumps({'previous_version': '0.0.0.-1'}), 'x' * 1025):
            path.write_text(contents, encoding='utf-8')
            self.assertIsNone(notice.get_notice())

    def test_unavailable_storage_never_blocks_update(self):
        with patch.object(notice, 'data_dir', side_effect=OSError('unavailable')):
            self.assertFalse(notice.mark_requested())
            self.assertFalse(notice.clear_request())
            self.assertIsNone(notice.get_notice())
            self.assertFalse(notice.acknowledge('1.0.12.0'))

    def test_non_store_process_neither_reads_nor_consumes_store_marker(self):
        with patch.object(notice, 'APP_VERSION', '1.0.11.0'):
            self.assertTrue(notice.mark_requested())
        with patch.object(notice, '_eligible', return_value=False), patch.object(notice, 'APP_VERSION', '1.0.12.0'):
            self.assertIsNone(notice.get_notice())
            self.assertFalse(notice.acknowledge('1.0.12.0'))
            self.assertFalse(notice.mark_requested())
            self.assertFalse(notice.clear_request())
        with patch.object(notice, 'APP_VERSION', '1.0.12.0'):
            self.assertEqual(notice.get_notice(), {'version': '1.0.12.0'})

class EligibilityTests(unittest.TestCase):
    def test_development_build_is_ineligible_without_checking_package(self):
        with patch.object(notice, 'FROZEN', False):
            self.assertFalse(notice._eligible())


if __name__ == '__main__':
    unittest.main()
