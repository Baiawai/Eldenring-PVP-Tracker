import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from application.native_ping_journal import Journal


class NativePingJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='native-ping-journal-')
        self.addCleanup(self.tmp.cleanup)
        self.journal = Journal(self.tmp.name)
        self.record = {'version': 1, 'nonce': uuid.uuid4().hex, 'pid': 42, 'created': '0000000000001234'}

    def test_round_trip_and_matching_cleanup(self):
        self.assertIsNone(self.journal.read())
        self.journal.write(self.record)
        self.assertEqual(self.journal.read(), self.record)
        other = dict(self.record, pid=43)
        self.assertFalse(self.journal.clear_if_matching(other))
        self.assertEqual(self.journal.read(), self.record)
        self.assertTrue(self.journal.clear_if_matching(self.record))
        self.assertIsNone(self.journal.read())

    def test_failed_flush_does_not_publish_partial_marker(self):
        with patch.object(os, 'fsync', side_effect=OSError('synthetic disk error')):
            with self.assertRaises(OSError):
                self.journal.write(self.record)
        self.assertIsNone(self.journal.read())
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_failed_durable_move_does_not_publish_partial_marker(self):
        with patch('application.native_ping_journal._publish_marker', side_effect=OSError('synthetic move error')):
            with self.assertRaises(OSError):
                self.journal.write(self.record)
        self.assertIsNone(self.journal.read())
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_invalid_or_multiple_records_fail_closed(self):
        bad = Path(self.tmp.name) / ('native-ping-' + uuid.uuid4().hex + '.json')
        bad.write_text('{broken', encoding='ascii')
        with self.assertRaises(ValueError):
            self.journal.read()
        bad.unlink()
        self.journal.write(self.record)
        other = Path(self.tmp.name) / ('native-ping-' + uuid.uuid4().hex + '.json')
        other.write_text('{}', encoding='ascii')
        with self.assertRaises(ValueError):
            self.journal.read()

    def test_guard_excludes_a_second_process_until_release(self):
        code = ('import sys; from application.native_ping_journal import Journal; '
                'j=Journal(sys.argv[1]); j.acquire(); j.release()')
        self.journal.acquire()
        try:
            failed = subprocess.run([sys.executable, '-c', code, self.tmp.name], capture_output=True, timeout=10)
            self.assertNotEqual(failed.returncode, 0)
        finally:
            self.journal.release()
        succeeded = subprocess.run([sys.executable, '-c', code, self.tmp.name], capture_output=True, timeout=10)
        self.assertEqual(succeeded.returncode, 0, succeeded.stderr.decode(errors='replace'))

    def test_process_crash_releases_lock_and_preserves_published_record(self):
        code = ('import os,sys; from application.native_ping_journal import Journal; '
                'j=Journal(sys.argv[1]); j.acquire(); '
                "j.write({'version':1,'nonce':'" + self.record['nonce'] +
                "','pid':42,'created':'0000000000001234'}); os._exit(17)")
        child = subprocess.run([sys.executable, '-c', code, self.tmp.name], capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 17)
        self.journal.acquire()
        try:
            self.assertEqual(self.journal.read(), self.record)
        finally:
            self.journal.release()

    def test_process_crash_before_publication_leaves_no_record(self):
        code = ('import os,sys; from application.native_ping_journal import Journal; '
                'j=Journal(sys.argv[1]); j.acquire(); os._exit(17)')
        child = subprocess.run([sys.executable, '-c', code, self.tmp.name], capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 17)
        self.journal.acquire()
        try:
            self.assertIsNone(self.journal.read())
        finally:
            self.journal.release()


if __name__ == '__main__':
    unittest.main()
