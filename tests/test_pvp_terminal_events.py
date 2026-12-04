"""Terminal events must never turn an ambiguous return into a win or loss."""
import threading
import unittest
from unittest.mock import Mock
from uuid import UUID
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from application.pvp_terminal_events import (cancel_return, commit_return, correct_return,
                                             record_invasion_victory_and_finish,
                                             record_terminal, stage_return, terminal_spec)


class PvpTerminalEventsTests(unittest.TestCase):
    def setUp(self):
        self.event_id = UUID('123e4567-e89b-42d3-a456-426614174000')
        self.token = object()
        self.history = Mock()
        self.history.pvp_terminal_token.return_value = self.token
        self.history.record_pvp_terminal_event.return_value = True
        self.snapshot = {'peers': frozenset(), 'roles': {}, 'host_id': '76561198000000001'}
        self.roles = Mock()
        self.roles.with_pvp_terminal_snapshot.side_effect = lambda mode, callback, **kwargs: callback(self.snapshot)

    def test_confirmed_invasion_victory_freezes_host_death_and_shared_uuid(self):
        actual = record_terminal('Invasion', 'victory', self.history, self.roles,
                                 clock=lambda: 123.0, new_id=lambda: self.event_id)
        self.assertEqual(actual, str(self.event_id))
        self.history.record_pvp_terminal_event.assert_called_once_with(
            self.token, self.snapshot, event_type='death', subject_role='host',
            subject_is_reporter=False, subject_steam_id=self.snapshot['host_id'],
            reason=None, event_id=str(self.event_id), occurred_at=123.0)

    def test_confirmed_victory_records_and_seals_one_uuid_before_releasing_snapshot(self):
        order = []
        self.history.record_pvp_terminal_event.side_effect = lambda *a, **k: order.append('event') or True
        self.history.finish_pvp_encounter.side_effect = lambda *a, **k: order.append('finish') or ('', 42, {})
        result = record_invasion_victory_and_finish(self.history, self.roles, '2026-01-01 10:00:00',
            before_finish=lambda: order.append('departures'), clock=lambda: 123.0, new_id=lambda: self.event_id)
        self.assertEqual(result, ('', 42, {}))
        self.assertEqual(order, ['event', 'departures', 'finish'])
        self.history.record_pvp_terminal_event.assert_called_once()
        self.history.finish_pvp_encounter.assert_called_once_with(
            'victory', '2026-01-01 10:00:00', 'Invasion', pvp_result_event_id=str(self.event_id))

    def test_lobby_transfer_waits_until_record_and_session_seal(self):
        from application.overlay_peer_roles import RoleTracker
        roles = RoleTracker()
        owner = {'id': '76561198000000001', 'name': 'Host'}
        other = {'id': '76561198000000002', 'name': 'Other'}
        roles.begin_invasion()
        token = roles.update_peers('active', [owner, other])
        roles.set_invasion_steam_host(owner['id'], token)
        transfer_attempting, transfer_done = threading.Event(), threading.Event()
        sequence = []

        def transfer():
            transfer_attempting.set()
            roles.update_peers('active', [owner, other])
            sequence.append('transfer')
            transfer_done.set()

        def record(*args, **kwargs):
            sequence.append('record')
            worker = threading.Thread(target=transfer, daemon=True)
            worker.start()
            self.assertTrue(transfer_attempting.wait(2))
            self.assertFalse(transfer_done.wait(.05))
            return True

        def finish(*args, **kwargs):
            self.assertFalse(transfer_done.is_set())
            sequence.append('finish')
            return '', None, None

        self.history.record_pvp_terminal_event.side_effect = record
        self.history.finish_pvp_encounter.side_effect = finish
        self.assertEqual(record_invasion_victory_and_finish(self.history, roles, '2026-01-01 10:00:00',
                         clock=lambda: 123.0, new_id=lambda: self.event_id), ('', None, None))
        self.assertTrue(transfer_done.wait(2))
        self.assertEqual(sequence, ['record', 'finish', 'transfer'])

    def test_seal_failure_does_not_retry_the_recorded_event(self):
        self.history.finish_pvp_encounter.side_effect = RuntimeError('synthetic')
        with self.assertLogs('application.pvp_terminal_events', level='ERROR'):
            result = record_invasion_victory_and_finish(self.history, self.roles, '2026-01-01 10:00:00',
                        clock=lambda: 123.0, new_id=lambda: self.event_id)
        self.assertEqual(result, ('', None, None))
        self.history.record_pvp_terminal_event.assert_called_once()
        self.history.finish_pvp_encounter.assert_called_once()

    def test_local_death_and_neutral_endings_keep_their_distinct_meanings(self):
        expected = {
            ('Invasion', 'defeat'): ('death', 'invader', True, None),
            ('Defense', 'defeat'): ('death', 'host', True, None),
            ('Invasion', 'no_result'): ('return', 'invader', True, None),
            ('Invasion', 'connection_error'): ('departure', 'invader', True, 'connection_error'),
            ('Invasion', 'game_closed'): ('departure', 'invader', True, 'game_closed'),
            ('Defense', 'no_result'): ('session_end', 'host', True, None),
            ('Defense', 'connection_error'): ('session_end', 'host', True, 'connection_error'),
            ('Defense', 'game_closed'): ('session_end', 'host', True, 'game_closed'),
        }
        for (mode, outcome), values in expected.items():
            with self.subTest(mode=mode, outcome=outcome):
                self.assertEqual(terminal_spec(mode, outcome), values)
                self.assertEqual(record_terminal(mode, outcome, self.history, self.roles,
                                                 clock=lambda: 123.0, new_id=lambda: self.event_id), str(self.event_id))
                actual = self.history.record_pvp_terminal_event.call_args.kwargs
                self.assertEqual((actual['event_type'], actual['subject_role'],
                                  actual['subject_is_reporter'], actual['reason']), values)
                self.assertIsNone(actual['subject_steam_id'])

    def test_defense_victory_does_not_duplicate_invader_death(self):
        self.assertIsNone(record_terminal('Defense', 'victory', self.history, self.roles))
        self.history.record_pvp_terminal_event.assert_not_called()

    def test_missing_session_or_unsupported_role_never_guesses(self):
        self.history.pvp_terminal_token.return_value = None
        self.assertIsNone(record_terminal('Invasion', 'defeat', self.history, self.roles))
        self.assertIsNone(record_terminal('Arena', 'victory', self.history, self.roles))
        self.history.record_pvp_terminal_event.assert_not_called()

    def test_only_explicitly_corrected_return_can_change_its_reason(self):
        self.history.correct_pvp_terminal_event.return_value = True
        self.assertTrue(correct_return(self.history, str(self.event_id), 'connection_error'))
        self.history.correct_pvp_terminal_event.assert_called_once_with(str(self.event_id), reason='connection_error')
        self.assertFalse(correct_return(self.history, None, 'connection_error'))
        self.assertFalse(correct_return(self.history, str(self.event_id), 'disconnected'))

    def test_return_is_staged_with_frozen_snapshot_then_explicitly_committed_or_cancelled(self):
        self.history.stage_pvp_terminal_event.return_value = True
        self.history.commit_pvp_terminal_event.return_value = True
        self.history.cancel_pvp_terminal_event.return_value = True
        receipt = stage_return(self.history, self.roles, clock=lambda: 123.0, new_id=lambda: self.event_id)
        self.assertEqual(receipt, str(self.event_id))
        self.history.stage_pvp_terminal_event.assert_called_once_with(
            self.token, self.snapshot, event_type='return', subject_role='invader',
            subject_is_reporter=True, subject_steam_id=None, reason=None,
            event_id=receipt, occurred_at=123.0)
        self.history.record_pvp_terminal_event.assert_not_called()
        self.assertTrue(commit_return(self.history, receipt))
        self.history.commit_pvp_terminal_event.assert_called_once_with(receipt)
        self.assertTrue(cancel_return(self.history, receipt))
        self.history.cancel_pvp_terminal_event.assert_called_once_with(receipt)

    def test_real_role_and_history_snapshot_on_isolated_data(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='pvp-terminal-snapshot-') as folder:
            env = dict(os.environ, APPDATA=folder, LOCALAPPDATA=folder, PYTHONPATH=str(root))
            result = subprocess.run([sys.executable, str(root / 'tests/support/exercise_pvp_terminal_snapshot.py')],
                                    cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
