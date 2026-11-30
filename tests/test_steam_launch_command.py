import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from application import steam_launch_command, steam_launch_wrapper


class SteamLaunchCommandTests(unittest.TestCase):
    def setUp(self):
        self.wrapper = [r'C:\Tracker folder\pythonw.exe', r'C:\Tracker folder\wrapper.py', '--steam-wrapper']

    def test_original_options_are_preserved_exactly(self):
        for original in ('', '-novid', '   -novid  -windowed  '):
            with self.subTest(original=original):
                current = steam_launch_command.compose(original, self.wrapper)
                self.assertIn(' %command%', current)
                self.assertEqual(original, steam_launch_command.restore(current, original, self.wrapper))

    def test_changed_options_cannot_be_overwritten_on_restore(self):
        options = steam_launch_command.compose('-novid', self.wrapper)
        with self.assertRaises(steam_launch_command.UnsupportedLaunchOptions):
            steam_launch_command.restore(options + ' -windowed', '-novid', self.wrapper)

    def test_ambiguous_options_and_unsafe_wrapper_are_refused(self):
        for value in ('"quoted option"', 'wrapper %command%', '-test & more', '-test\nmore', '%PATH%'):
            with self.subTest(value=value), self.assertRaises(steam_launch_command.UnsupportedLaunchOptions):
                steam_launch_command.compose(value, self.wrapper)
        for prefix in ([], [r'\\server\share\wrapper.exe'], [r'C:\unsafe & folder\wrapper.exe'],
                       [r'C:\fake\wrapper.cmd'], ['relative.exe']):
            with self.subTest(prefix=prefix), self.assertRaises(steam_launch_command.UnsupportedLaunchOptions):
                steam_launch_command.compose('', prefix)

    def test_relay_preserves_tokenized_arguments_and_game_exit_code(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-relay-') as directory:
            folder = Path(directory)
            game = folder / 'fake game & test.py'
            out = folder / 'output.json'
            game.write_text('import json,sys\nfrom pathlib import Path\n'
                            'Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]), encoding="utf-8")\n'
                            'sys.exit(37)\n', encoding='utf-8')
            expected = ['spaced argument', 'amp&value', 'bang!value', 'percent%VALUE%', '', 'quote"value', 'é']
            tracker = folder / 'fake tracker.py'
            tracker.write_text('pass\n', encoding='utf-8')
            children = []
            def start(*args, **kwargs):
                process = subprocess.Popen(*args, **kwargs)
                children.append(process)
                return process
            result = steam_launch_wrapper.relay([sys.executable, str(game), str(out), *expected],
                                                [sys.executable, str(tracker)], str(folder), popen=start,
                                                occupied=lambda: False)
            for child in children:
                child.wait(timeout=10)
            self.assertEqual(result, 37)
            self.assertEqual(json.loads(out.read_text(encoding='utf-8')), expected)

    def test_tracker_start_failure_does_not_prevent_game(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-relay-') as directory:
            missing = str(Path(directory) / 'missing-tracker.exe')
            self.assertEqual(steam_launch_wrapper.relay([sys.executable, '-c', 'raise SystemExit(23)'],
                                                       [missing], occupied=lambda: False), 23)

    @unittest.skipUnless(os.name == 'nt', 'Windows process semantics')
    def test_game_executable_path_with_windows_metacharacters(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-relay-') as directory:
            folder = Path(directory) / 'space & ! %POTENTIAL_VAR%'
            folder.mkdir()
            executable = folder / 'game.exe'
            shutil.copy2(Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe', executable)
            self.assertEqual(steam_launch_wrapper.relay(
                [str(executable), '/d', '/c', 'exit', '37'], [str(folder / 'missing.exe')],
                occupied=lambda: False), 37)

    def test_empty_game_is_rejected(self):
        with self.assertRaises(ValueError):
            steam_launch_wrapper.relay([], ['tracker.exe'])

    def test_store_target_uses_stable_package_activation(self):
        command, cwd = steam_launch_wrapper.tracker_target(
            frozen=True, family='Example.Tracker_abcdef', windows_directory=r'C:\Windows')
        self.assertEqual(command, [r'C:\Windows\explorer.exe',
                                   r'shell:AppsFolder\Example.Tracker_abcdef!Tracker'])
        self.assertIsNone(cwd)
        with self.assertRaises(ValueError):
            steam_launch_wrapper.tracker_target(frozen=True, family='invalid!identity',
                                                windows_directory=r'C:\Windows')

    def test_development_target_preserves_its_own_project(self):
        with tempfile.TemporaryDirectory(prefix='tracker-steam-project-') as folder:
            command, cwd = steam_launch_wrapper.tracker_target(frozen=False, project=folder)
            self.assertEqual(command, [str(Path(folder) / '.venv' / 'Scripts' / 'pythonw.exe'),
                                       '-m', 'application.tools.development_launcher'])
            self.assertEqual(cwd, folder)

    def test_failure_to_resolve_store_identity_does_not_block_game(self):
        for exception in (ValueError('missing identity'), ImportError('missing module')):
            with self.subTest(exception=type(exception).__name__), \
                 patch.object(steam_launch_wrapper, 'tracker_target', side_effect=exception):
                self.assertEqual(steam_launch_wrapper.relay([sys.executable, '-c', 'raise SystemExit(29)'],
                                                           occupied=lambda: False), 29)

    def test_listening_port_prevents_second_tracker_but_not_game(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            port = listener.getsockname()[1]
            self.assertTrue(steam_launch_wrapper.tracker_port_occupied(port))
            with patch.object(steam_launch_wrapper, 'tracker_target', side_effect=AssertionError('must not launch')):
                result = steam_launch_wrapper.relay([sys.executable, '-c', 'raise SystemExit(31)'],
                    occupied=lambda: steam_launch_wrapper.tracker_port_occupied(port))
            self.assertEqual(result, 31)

    def test_uncertain_port_probe_never_starts_tracker(self):
        with patch.object(steam_launch_wrapper.socket, 'socket', side_effect=OSError('inaccessible')):
            self.assertTrue(steam_launch_wrapper.tracker_port_occupied(12345))

    def test_unbound_port_is_available(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        self.assertFalse(steam_launch_wrapper.tracker_port_occupied(port))

    def test_entry_dispatches_before_database_or_singleton_initialization(self):
        source = (Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
        preamble = source[:source.index("if _LOCAL_TEST and __name__ == '__main__':")]
        game = [r'C:\fake\game.exe', 'space value']
        with patch.object(sys, 'argv', ['tracker.exe', '--steam-wrapper', *game]), \
             patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '0'}), \
             patch.object(steam_launch_wrapper, 'relay', return_value=37) as relay, \
             self.assertRaises(SystemExit) as error:
            exec(compile(preamble, 'tracker-preamble', 'exec'), {'__name__': '__main__'})
        self.assertEqual(error.exception.code, 37)
        relay.assert_called_once_with(game)

    def test_entry_refuses_steam_dispatch_in_isolated_test_mode(self):
        source = (Path(__file__).resolve().parents[1] / 'ELDENRING_Tracker.py').read_text(encoding='utf-8')
        preamble = source[:source.index("if _LOCAL_TEST and __name__ == '__main__':")]
        with patch.object(sys, 'argv', ['tracker.exe', '--steam-wrapper', r'C:\fake\game.exe']), \
             patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}), \
             patch.object(steam_launch_wrapper, 'relay') as relay, \
             self.assertRaises(SystemExit):
            exec(compile(preamble, 'tracker-preamble', 'exec'), {'__name__': '__main__'})
        relay.assert_not_called()


if __name__ == '__main__':
    unittest.main()
