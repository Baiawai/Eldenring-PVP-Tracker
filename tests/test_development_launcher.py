import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from contextlib import nullcontext, redirect_stdout
from unittest.mock import patch

from application.tools import development_launcher as launcher


class DevelopmentLauncherTests(unittest.TestCase):
    def site_row(self):
        return {'address': '127.0.0.1', 'executable': r'C:\php\php.exe',
                'command': f'php.exe -S 127.0.0.1:8000 {launcher.SITE}\\vendor\\laravel\\server.php'}

    def test_site_recognition_requires_expected_project_and_loopback(self):
        row = self.site_row()
        self.assertTrue(launcher.expected_site([row]))
        for key, value in [('address', '0.0.0.0'), ('executable', r'C:\other\server.exe'),
                           ('command', r'php.exe -S 127.0.0.1:8000 C:\elsewhere\server.php')]:
            with self.subTest(key=key):
                self.assertFalse(launcher.expected_site([{**row, key: value}]))
        self.assertFalse(launcher.expected_site([row, row]))

    def run_launcher(self, *, configured=True, responses=None, browser=True, site_error=None, commands=()):
        responses = responses if responses is not None else [[self.site_row()], []]
        reply = json.dumps([subprocess.list2cmdline(args) for args in commands])
        with patch.object(launcher, 'launcher_lock', return_value=nullcontext(True)), \
             patch.object(launcher.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=reply)), \
             patch.object(launcher, 'configured_local_site', return_value=configured), \
             patch.object(launcher, 'listeners', side_effect=responses) as listeners, \
             patch.object(launcher, 'start_site', side_effect=site_error) as start, \
             patch.object(launcher.webbrowser, 'open', return_value=browser) as browser_open, \
             patch.object(launcher, 'launch_tracker') as tracker:
            result = launcher.main()
        return result, listeners, start, browser_open, tracker

    def test_reuses_site_and_launches_tracker(self):
        result, _, start, browser, tracker = self.run_launcher()
        self.assertEqual(result, 0)
        start.assert_not_called()
        browser.assert_called_once_with(launcher.SITE_URL)
        tracker.assert_called_once_with(offline=False)

    def test_starts_missing_site_and_checks_its_identity(self):
        result, _, start, browser, tracker = self.run_launcher(responses=[[], [self.site_row()], []])
        self.assertEqual(result, 0)
        start.assert_called_once()
        browser.assert_called_once()
        tracker.assert_called_once_with(offline=False)

    def test_tracker_already_running_is_never_started_again(self):
        with redirect_stdout(io.StringIO()) as output:
            result, _, _, browser, tracker = self.run_launcher(responses=[[self.site_row()], [{'address': '127.0.0.1'}]])
        self.assertEqual(result, 2)
        self.assertIn('port 5000 est déjà occupé', output.getvalue())
        browser.assert_called_once()
        tracker.assert_not_called()

    def test_unknown_site_starts_tracker_offline_without_opening_browser(self):
        result, _, start, browser, tracker = self.run_launcher(responses=[[{'address': '127.0.0.1'}], []])
        self.assertEqual(result, 1)
        start.assert_not_called()
        browser.assert_not_called()
        tracker.assert_called_once_with(offline=True)

    def test_invalid_configuration_starts_tracker_offline(self):
        result, _, start, browser, tracker = self.run_launcher(configured=False, responses=[[]])
        self.assertEqual(result, 1)
        start.assert_not_called()
        browser.assert_not_called()
        tracker.assert_called_once_with(offline=True)

    def test_site_start_failure_starts_tracker_offline(self):
        result, _, _, browser, tracker = self.run_launcher(responses=[[], []], site_error=OSError())
        self.assertEqual(result, 1)
        browser.assert_not_called()
        tracker.assert_called_once_with(offline=True)

    def test_site_start_diagnostics_distinguish_timeout_and_script_failure(self):
        self.assertIn("délai", launcher.site_start_error(subprocess.TimeoutExpired('site', 90)))
        self.assertIn("code 7", launcher.site_start_error(subprocess.CalledProcessError(7, 'site')))
        self.assertIn("introuvable", launcher.site_start_error(FileNotFoundError()))
        self.assertIn("refusé", launcher.site_start_error(PermissionError()))

    def test_site_start_diagnostics_expose_only_known_messages(self):
        error = subprocess.CalledProcessError(
            1, 'site', stderr="secret-path: Le serveur local n'a pas démarré sur le port 8000.".encode('utf-8'))
        self.assertEqual(launcher.site_start_error(error), "Le serveur local n'a pas démarré sur le port 8000.")
        unknown = subprocess.CalledProcessError(1, 'site', stderr=b'secret-path')
        self.assertNotIn('secret-path', launcher.site_start_error(unknown))

    def test_php_and_composer_errors_give_actionable_diagnostics(self):
        php_error = subprocess.CalledProcessError(1, 'site', stderr=b'Le PHP local du site est introuvable ou incompatible')
        self.assertIn('PHP compatible', launcher.site_start_error(php_error))
        composer_error = subprocess.CalledProcessError(1, 'site', stderr=b'Les d\xe9pendances Composer du site local sont introuvables')
        self.assertIn('dépendances Composer', launcher.site_start_error(composer_error))

    def test_unavailable_browser_still_starts_tracker_online(self):
        result, _, _, browser, tracker = self.run_launcher(browser=False)
        self.assertEqual(result, 1)
        browser.assert_called_once()
        tracker.assert_called_once_with(offline=False)

    def test_offline_flag_is_sent_only_to_the_child_process(self):
        with patch.object(Path, 'is_file', return_value=True), \
             patch.object(launcher.subprocess, 'Popen') as process, \
             patch.object(launcher.socket, 'create_connection'), \
             patch.dict(os.environ, {}, clear=True):
            launcher.launch_tracker(offline=True)
            self.assertEqual(process.call_args.kwargs['env']['ELDEN_TRACKER_OFFLINE'], '1')
            self.assertNotIn('ELDEN_TRACKER_OFFLINE', os.environ)

    def test_a_second_launcher_cannot_start_another_tracker(self):
        with patch.object(launcher, 'launcher_lock', return_value=nullcontext(False)), \
             patch.object(launcher, '_start') as start:
            self.assertEqual(launcher.main(), 2)
            start.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows named mutex')
    def test_windows_lock_rejects_a_second_launcher(self):
        with launcher.launcher_lock() as first:
            self.assertTrue(first)
            with launcher.launcher_lock() as second:
                self.assertFalse(second)

    def test_process_initializing_without_listening_is_not_duplicated(self):
        with redirect_stdout(io.StringIO()) as output, \
             patch.object(launcher, 'launcher_lock', return_value=nullcontext(True)), \
             patch.object(launcher, 'tracker_process_running', return_value=True), \
             patch.object(launcher, 'configured_local_site', return_value=False), \
             patch.object(launcher, 'listeners', return_value=[]), \
             patch.object(launcher, 'launch_tracker') as tracker:
            self.assertEqual(launcher.main(), 2)
            tracker.assert_not_called()
        self.assertIn('en cours de démarrage', output.getvalue())
        self.assertNotIn('port 5000 est déjà occupé', output.getvalue())

    @unittest.skipUnless(os.name == 'nt', 'Windows command line parsing')
    def test_inline_code_script_arguments_and_helpers_do_not_prevent_launch(self):
        commands = [
            ['python.exe', '-c', "files = ('ELDENRING_Tracker.py', 'application', 'tests')"],
            ['python.exe', '-u', '-c', 'print("ok")', 'ELDENRING_Tracker.py'],
            ['python.exe', '-m', 'unittest', 'ELDENRING_Tracker.py'],
            ['python.exe', 'check.py', r'C:\Projet local\ELDENRING_Tracker.py'],
            ['python.exe', 'other_ELDENRING_Tracker.py'],
            ['python.exe', 'ELDENRING_Tracker.py.bak'],
            ['python.exe', '-', 'ELDENRING_Tracker.py'],
            *[['pythonw.exe', 'ELDENRING_Tracker.py', helper]
              for helper in ('--ocr-worker', '--wgc-worker', '--steam-wrapper')],
        ]
        result, _, _, _, tracker = self.run_launcher(commands=commands)
        self.assertEqual(result, 0)
        tracker.assert_called_once_with(offline=False)

    @unittest.skipUnless(os.name == 'nt', 'Windows command line parsing')
    def test_real_tracker_among_tests_is_detected_before_port_opens(self):
        for args in (
            [r'C:\Projet local\.venv\Scripts\pythonw.exe', r'C:\Projet local\ELDENRING_Tracker.py'],
            ['python.exe', 'ELDENRING_Tracker.py'],
            ['pythonw.exe', '-B', r'.\eldenring_tracker.PY', '--game-auto-launch'],
            ['python.exe', '-X', 'utf8', '-Wignore', '--', 'D:/Copie isolée/ELDENRING_Tracker.py'],
            ['python.exe', '-m', 'ELDENRING_Tracker'],
        ):
            with self.subTest(args=args):
                result, _, _, _, tracker = self.run_launcher(
                    commands=[['python.exe', '-m', 'unittest', 'ELDENRING_Tracker.py'], args])
                self.assertEqual(result, 2)
                tracker.assert_not_called()

    def test_unexpected_process_output_fails_closed(self):
        for reply in ('true', 'unreadable', '[null]'):
            response = subprocess.CompletedProcess([], 0, stdout=reply)
            with self.subTest(reply=reply), patch.object(launcher.subprocess, 'run', return_value=response):
                with self.assertRaises(ValueError):
                    launcher.tracker_process_running()

    def test_startup_wait_is_bounded(self):
        with patch.object(Path, 'is_file', return_value=True), \
             patch.object(launcher.subprocess, 'Popen'), \
             patch.object(launcher.time, 'monotonic', side_effect=[0, 46]):
            with self.assertRaises(OSError):
                launcher.launch_tracker()

    def test_listener_failure_never_starts_tracker(self):
        result, _, _, _, tracker = self.run_launcher(responses=OSError())
        self.assertEqual(result, 1)
        tracker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
