"""Elevated helper checkpoints cannot prolong liveness or expose data."""
import io
import json
import unittest
from unittest.mock import patch

from tests.test_store_ping import load_peer_tracking


class PingProgressTests(unittest.TestCase):
    def setUp(self):
        self.module = load_peer_tracking()
        self.job = self.module._ElevationAttempt('not-a-real-log', [])

    def test_checkpoint_does_not_change_liveness_or_samples(self):
        job = self.job
        self.assertTrue(job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []}))
        before = job.poll()
        job._observe_progress('before_chat')
        self.assertEqual(job.poll(), before)
        self.assertEqual(self.module._diagnostic()['ping_progress'], 'before_chat')

    def test_only_fixed_checkpoint_is_exposed(self):
        self.job._observe_progress('before_etw')
        self.job._observe_progress('player name / private path')
        self.job._observe_progress(['not', 'a', 'stage'])
        self.assertEqual(self.module._diagnostic()['ping_progress'], 'before_etw')

    def test_peer_checkpoints_are_fixed_and_do_not_refresh_liveness(self):
        areas = ('network_messages', 'network_legacy', 'persona', 'relationship',
                 'etw_register', 'etw_get_ping', 'etw_statistics', 'etw_unregister',
                 'avatar', 'avatar_request', 'avatar_handle', 'avatar_size',
                 'avatar_pixels', 'avatar_encode')
        self.assertTrue(self.job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []}))
        before = self.job.poll()
        for area in areas:
            for boundary in ('before', 'after'):
                stage = f'{boundary}_{area}'
                with self.subTest(stage=stage):
                    self.job._observe_progress(stage)
                    self.assertEqual(self.module._diagnostic()['ping_progress'], stage)
                    self.assertEqual(self.job.poll(), before)
                    self.job._observe_progress(stage + '_private_identifier')
                    self.assertEqual(self.module._diagnostic()['ping_progress'], stage)

    def test_timeout_logs_last_safe_checkpoint(self):
        self.job._observe_progress('before_log')
        with patch('application.error_log.record_ping_failure') as record:
            self.module._record_ping_diagnostic('helper_stream', 'timeout')
        record.assert_called_once_with('helper_stream', 'timeout', None, 'before_log', None)

    def test_event_thread_state_is_fixed_and_not_a_data_heartbeat(self):
        job = self.job
        self.assertTrue(job._observe({'status': 'active', 'ping_mode': 'active', 'peers': []}))
        before = job.poll()
        job._observe_event_thread('event_thread_started')
        job._observe_event_thread('private name / path')
        job._observe_event_thread(['not', 'a', 'state'])
        self.assertEqual(job.poll(), before)
        self.assertEqual(self.module._diagnostic()['ping_event_thread'], 'event_thread_started')
        job._observe_event_thread('event_thread_returned')
        with patch('application.error_log.record_ping_failure') as record:
            self.module._record_ping_diagnostic('helper_stream', 'timeout')
        record.assert_called_once_with('helper_stream', 'timeout', None, None, 'event_thread_returned')

    def test_cancelled_job_cannot_publish_new_checkpoint(self):
        self.job._observe_progress('after_etw')
        self.job.cancel()
        self.job._observe_progress('before_chat')
        self.assertEqual(self.module._diagnostic()['ping_progress'], 'after_etw')

    def test_pipe_diagnostics_do_not_refresh_data_liveness(self):
        frames = [
            {'type': 'ping_progress', 'stage': 'before_callbacks'},
            {'type': 'ping_event_thread', 'state': 'event_thread_returned'},
        ]
        stream = io.StringIO(''.join(json.dumps(frame) + '\n' for frame in frames))
        resources = (stream, None, None)
        with patch.object(self.module, '_elevated_stream', return_value=resources), \
             patch.object(self.module, '_close_elevated_resources'), \
             patch('application.error_log.record_ping_failure') as record:
            self.job._run()
        finished, failure, connected, last_line, active = self.job.poll()
        self.assertTrue(finished)
        self.assertEqual(failure, 'unavailable')
        self.assertIsNotNone(connected)
        self.assertIsNone(last_line)
        self.assertFalse(active)
        record.assert_called_once_with('helper_stream', 'failed', None,
                                       'before_callbacks', 'event_thread_returned')


if __name__ == '__main__':
    unittest.main()
