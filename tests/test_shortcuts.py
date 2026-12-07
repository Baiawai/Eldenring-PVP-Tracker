import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from application import shortcuts


@unittest.skipUnless(os.name == 'nt', 'Windows shortcuts require Windows Shell')
class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.folder_patch = patch.object(shortcuts, '_known_folder', return_value=self.folder)
        self.folder_patch.start()
        self.addCleanup(self.folder_patch.stop)
        self.frozen_patch = patch.object(shortcuts.runtime_paths, 'FROZEN', False)
        self.frozen_patch.start()
        self.addCleanup(self.frozen_patch.stop)
        self.store_patch = patch.object(shortcuts.runtime_paths, 'STORE_BUILD', False)
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)

    def test_development_link_points_to_launcher_and_does_not_replace_existing_file(self):
        import pythoncom
        from win32com.shell import shell

        self.assertEqual(shortcuts.create_shortcut('desktop'), 'created')
        output = self.folder / 'Elden Ring PvP Tracker (développement).lnk'
        pythoncom.CoInitialize()
        try:
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                              pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(output))
            self.assertEqual(Path(link.GetPath(0)[0]), shortcuts.runtime_paths.RESOURCE_DIR.parent / 'Lancer le tracker.bat')
        finally:
            pythoncom.CoUninitialize()
        before = output.read_bytes()
        with self.assertRaises(FileExistsError):
            shortcuts.create_shortcut('desktop')
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_store_shortcut_uses_current_stable_package_identity(self):
        with patch.object(shortcuts.runtime_paths, 'STORE_BUILD', True), \
             patch.object(shortcuts.runtime_paths, 'FROZEN', True), \
             patch.object(shortcuts.runtime_paths, 'package_family_name', return_value='Example.Tracker_abc'), \
             patch.object(shortcuts, '_create_shell_link') as create:
            self.assertEqual(shortcuts.create_shortcut('desktop'), 'created')
        self.assertEqual(create.call_args.args[1], r'shell:AppsFolder\Example.Tracker_abc!Tracker')
        self.assertTrue(create.call_args.kwargs['packaged'])
        self.assertTrue((self.folder / 'Elden Ring PvP Tracker.lnk').exists())

    def test_store_start_menu_requires_identity_and_creates_no_link(self):
        with patch.object(shortcuts.runtime_paths, 'STORE_BUILD', True), \
             patch.object(shortcuts.runtime_paths, 'package_family_name', return_value='Example.Tracker_abc'):
            self.assertEqual(shortcuts.create_shortcut('start_menu'), 'already_available')
        self.assertEqual(list(self.folder.iterdir()), [])
        with patch.object(shortcuts.runtime_paths, 'STORE_BUILD', True), \
             patch.object(shortcuts.runtime_paths, 'package_family_name', return_value=None):
            with self.assertRaises(shortcuts.ShortcutUnavailable):
                shortcuts.create_shortcut('start_menu')

    def test_bad_family_or_creation_error_does_not_leave_temporary_files(self):
        with patch.object(shortcuts.runtime_paths, 'STORE_BUILD', True), \
             patch.object(shortcuts.runtime_paths, 'package_family_name', return_value='bad\\family'):
            with self.assertRaises(shortcuts.ShortcutUnavailable):
                shortcuts.create_shortcut('desktop')
        with patch.object(shortcuts, '_create_shell_link', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                shortcuts.create_shortcut('desktop')
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_existing_unrelated_file_never_overwritten(self):
        output = self.folder / 'Elden Ring PvP Tracker (développement).lnk'
        output.write_bytes(b'user file')
        with self.assertRaises(FileExistsError):
            shortcuts.create_shortcut('start_menu')
        self.assertEqual(output.read_bytes(), b'user file')

    def test_isolated_mode_never_touches_real_windows_folders(self):
        with patch.object(shortcuts.local_test, 'enabled', return_value=True), \
             patch.object(shortcuts, '_known_folder') as get_folder:
            for target in ('desktop', 'start_menu'):
                with self.assertRaises(shortcuts.ShortcutUnavailable):
                    shortcuts.create_shortcut(target)
            get_folder.assert_not_called()


class ShortcutRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        shortcuts.register_routes(app)
        self.client = app.test_client()

    def test_validate_target_and_report_result(self):
        for value in (None, {}, {'target': '../desktop'}, {'target': []}):
            response = self.client.post('/shortcuts', json=value)
            self.assertEqual(response.status_code, 400)
        with patch.object(shortcuts, 'create_shortcut', return_value='created'):
            response = self.client.post('/shortcuts', json={'target': 'desktop'})
        self.assertEqual(response.get_json(), {'ok': True, 'status': 'created'})

    def test_report_existing_or_unavailable(self):
        for exc, error in ((FileExistsError(), 'already_exists'), (shortcuts.ShortcutUnavailable(), 'unavailable')):
            with patch.object(shortcuts, 'create_shortcut', side_effect=exc):
                response = self.client.post('/shortcuts', json={'target': 'start_menu'})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.get_json(), {'ok': False, 'error': error})

    def test_internal_errors_are_not_exposed_in_json(self):
        with patch.object(shortcuts, 'create_shortcut', side_effect=OSError('private Windows path')):
            with self.assertLogs(level='ERROR'):
                response = self.client.post('/shortcuts', json={'target': 'desktop'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {'ok': False, 'error': 'failed'})

    @unittest.skipUnless(os.name == 'nt', 'Tracker integration runs on Windows')
    def test_real_request_guard_in_isolated_process(self):
        script = Path(__file__).parent / 'support' / 'check_shortcuts_security.py'
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, TRACKER_SECURITY_TEST_DIR=directory)
            result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
