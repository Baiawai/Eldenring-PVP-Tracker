import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from application.tools import diagnose_lobby_owner as diagnostic


class ObservationTests(unittest.TestCase):
    def test_owner_and_lobby_are_pseudonymized_and_reused(self):
        obs = diagnostic.Observation()
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner( [L:1:345] ) = [U:1:456],')
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner( [L:1:345] ) = [U:1:456],')
        self.assertEqual(obs.count, 2)
        self.assertEqual(obs.events[0]['lobby'], 'lobby_1')
        self.assertEqual(obs.events[0]['owner'], 'owner_1')
        self.assertEqual(obs.events[1]['owner'], 'owner_1')
        self.assertEqual(obs.events[0]['return_status'], 'owner_recognized')
        output = json.dumps(obs.events)
        self.assertNotIn('345', output)
        self.assertNotIn('456', output)

    def test_unknown_return_and_zero_are_distinct_from_no_call(self):
        obs = diagnostic.Observation()
        obs.line('another.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:46]')
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = secret_token')
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = 0')
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:0]')
        self.assertEqual(obs.count, 3)
        self.assertEqual([x['return_status'] for x in obs.events],
                         ['return_not_recognized', 'invalid_zero_return', 'invalid_zero_return'])
        self.assertNotIn('secret_token', json.dumps(obs.events))

    def test_real_id_is_printed_only_when_requested(self):
        line = 'eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:46]'
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            silent = diagnostic.Observation()
            silent.line(line)
        self.assertEqual(output.getvalue(), '')
        with contextlib.redirect_stdout(output):
            visible = diagnostic.Observation(show_identifiers=True)
            visible.line(line)
            visible.line(line)
        self.assertEqual(output.getvalue().count(str(diagnostic.STEAM_BASE + 46)), 1)
        self.assertNotIn(str(diagnostic.STEAM_BASE + 46), json.dumps(visible.events))

    def test_strictly_ignore_malicious_values_and_other_process(self):
        obs = diagnostic.Observation()
        obs.line('other.exe > IClientMatchmaking::GetLobbyOwner([L:1:1]) = [U:1:2] eldenring.exe')
        obs.line('eldenring.exe > IClientMatchmaking::GetLobbyOwner(192.0.2.1, token) = 12345678901234567')
        self.assertEqual(obs.count, 1)
        self.assertEqual(obs.events[0]['lobby'], None)
        self.assertEqual(obs.events[0]['owner'], None)
        self.assertNotIn('token', json.dumps(obs.events))
        self.assertNotIn('192.0.2.1', json.dumps(obs.events))

    def test_decimal_owner_supported(self):
        obs = diagnostic.Observation()
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner([L:1:42]) = '
                 + str(diagnostic.STEAM_BASE + 46))
        self.assertEqual(obs.events[0]['return_status'], 'owner_recognized')

    def test_optional_local_comparison_is_true_false_or_unknown(self):
        obs = diagnostic.Observation(local_user_account=46)
        obs.line('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:46]')
        obs.line('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:47]')
        obs.line('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:42]) = 0')
        self.assertEqual([x['owner_is_local'] for x in obs.events], [True, False, None])
        self.assertNotIn(str(diagnostic.STEAM_BASE + 46), json.dumps(obs.events))
        without_local = diagnostic.Observation()
        without_local.line('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:46]')
        self.assertIsNone(without_local.events[0]['owner_is_local'])

    def test_witness_and_unparsed_call_do_not_claim_logging_filter(self):
        obs = diagnostic.Observation()
        obs.line('eldenring.exe:1 > IClientUser::BeginAuthSession([U:1:12])')
        obs.line('another.exe:1 > IClientUser::BeginAuthSession([U:1:12])')
        obs.line('eldenring.exe:1 > IClientMatchmaking::GetLobbyOwner partial syntax')
        self.assertEqual(obs.witness['BeginAuthSession'], 1)
        self.assertEqual(obs.count, 1)
        self.assertEqual(obs.unparsed, 1)
        self.assertEqual(obs.events, [])


class LocalAccountTests(unittest.TestCase):
    def test_read_only_snapshot_validates_the_account_number(self):
        fake = types.SimpleNamespace(HKEY_CURRENT_USER=object(), OpenKey=mock.MagicMock(),
                                     QueryValueEx=mock.MagicMock())
        with mock.patch.dict(sys.modules, {'winreg': fake}):
            for value, expected in ((46, 46), (0, None), (-1, None), (2**32, None),
                                    (True, None), ('46', None)):
                fake.QueryValueEx.return_value = (value, 4)
                self.assertEqual(diagnostic.read_local_user(), expected)
            fake.QueryValueEx.side_effect = OSError('unavailable')
            self.assertIsNone(diagnostic.read_local_user())
        fake.OpenKey.assert_called_with(fake.HKEY_CURRENT_USER, r'Software\Valve\Steam\ActiveProcess')
        self.assertTrue(all(call.args[1] == 'ActiveUser' for call in fake.QueryValueEx.call_args_list))

    def test_comparison_is_opt_in_and_id_is_not_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            log = folder / 'ipc.log'
            log.write_text('', encoding='utf-8')
            with mock.patch.object(diagnostic, 'read_local_user', return_value=46) as read_user:
                with mock.patch.object(diagnostic.time, 'monotonic', side_effect=[0, 2]):
                    with contextlib.redirect_stdout(io.StringIO()):
                        diagnostic.main(['--log', str(log), '--output', str(folder / 'disabled.json'),
                                         '--duration', '1'])
                read_user.assert_not_called()
                with mock.patch.object(diagnostic.time, 'monotonic', side_effect=[0, 2]):
                    with contextlib.redirect_stdout(io.StringIO()):
                        diagnostic.main(['--log', str(log), '--output', str(folder / 'enabled.json'),
                                         '--duration', '1', '--compare-local-user'])
                read_user.assert_called_once_with()
            disabled = json.loads((folder / 'disabled.json').read_text(encoding='utf-8'))
            enabled = json.loads((folder / 'enabled.json').read_text(encoding='utf-8'))
            self.assertEqual(disabled['local_user_comparison'], 'disabled')
            self.assertEqual(enabled['local_user_comparison'], 'available')
            self.assertNotIn(str(diagnostic.STEAM_BASE + 46), json.dumps(enabled))


class TailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'ipc.log'
        self.path.write_bytes(b'old line\n')
        self.reader = diagnostic.Tail()
        self.lines = []
        self.reader.poll(self.path, self.lines.append)

    def append(self, value):
        with self.path.open('ab') as stream:
            stream.write(value)

    def test_partial_and_repeated_polls(self):
        self.append(b'part')
        self.reader.poll(self.path, self.lines.append)
        self.assertEqual(self.lines, [])
        self.append(b'ial\n')
        self.reader.poll(self.path, self.lines.append)
        self.reader.poll(self.path, self.lines.append)
        self.assertEqual(self.lines, ['partial'])

    def test_rotation_and_truncation(self):
        replacement = Path(self.temp.name) / 'replacement.log'
        replacement.write_bytes(b'new line\n')
        replacement.replace(self.path)
        self.reader.poll(self.path, self.lines.append)
        self.path.write_bytes(b'x\n')
        self.reader.poll(self.path, self.lines.append)
        self.assertEqual(self.lines, ['new line', 'x'])
        self.assertEqual(self.reader.resets, 2)

    def test_missing_file_and_recovery(self):
        self.path.unlink()
        self.assertFalse(self.reader.poll(self.path, self.lines.append))
        self.path.write_bytes(b'new line\n')
        self.assertTrue(self.reader.poll(self.path, self.lines.append))
        self.assertEqual(self.reader.errors, 1)
        self.assertEqual(self.lines, ['new line'])


class CliTests(unittest.TestCase):
    def test_cli_writes_anonymized_report_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            log, report = folder / 'ipc.log', folder / 'report.json'
            log.write_text('', encoding='utf-8')
            args = [sys.executable, diagnostic.__file__, '--log', str(log), '--output', str(report),
                    '--duration', '2']
            process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertIn('Observation', process.stdout.readline())
            time.sleep(.4)
            with log.open('a', encoding='utf-8') as stream:
                stream.write('eldenring.exe > IClientMatchmaking::GetLobbyOwner([L:1:42]) = [U:1:46]\n')
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, stdout + stderr)
            data = json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(data['get_lobby_owner_calls'], 1)
            self.assertEqual(data['events'][0]['owner'], 'owner_1')
            self.assertNotIn(str(diagnostic.STEAM_BASE + 46), json.dumps(data))
            second = subprocess.run(args, capture_output=True, text=True)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(json.loads(report.read_text(encoding='utf-8')), data)

    def test_output_inside_repo_is_rejected(self):
        result = subprocess.run([sys.executable, diagnostic.__file__, '--log', 'missing',
                                 '--output', str(diagnostic.REPO / 'report.json'), '--duration', '1'],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((diagnostic.REPO / 'report.json').exists())


if __name__ == '__main__':
    unittest.main()
