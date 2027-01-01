"""Startup registration is mocked; all launcher files use a private temporary directory."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from application import game_launcher as launcher
REAL_ALLOWED = launcher._allowed


class GameLauncherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='tracker-game-launcher-')
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name)
        self.executable = self.state / 'launcher.exe'
        self.executable.write_bytes(b'fixture, not executable')
        self.context = (None, 'isolated-test', self.state, self.executable)
        for name, value in (('_allowed', None), ('_context', self.context), ('_running', False)):
            mock = patch.object(launcher, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.start = self.patch('_start')
        self.stop = self.patch('_stop')
        self.os_state = 'disabled'
        def startup(context, action=None):
            if action is not None:
                self.os_state = 'enabled' if action else 'disabled'
            return self.os_state
        self.startup = self.patch('_startup', side_effect=startup)

    def patch(self, name, **kwargs):
        mocked = patch.object(launcher, name, **kwargs)
        self.addCleanup(mocked.stop)
        return mocked.start()

    def test_defaults_are_off_and_read_only(self):
        self.assertFalse(launcher.get_status()['enabled'])
        self.assertFalse((self.state / 'config.json').exists())
        self.start.assert_not_called()
        self.startup.assert_called_once_with(self.context)

    def test_status_survives_windows_file_replacement_but_reports_persistent_failure(self):
        self.os_state = 'enabled'
        healthy = json.dumps({'updatedUtc': launcher.datetime.now(launcher.timezone.utc).isoformat()})
        with patch.object(launcher, '_configured', return_value=True), \
                patch.object(launcher, '_running', return_value=True), \
                patch.object(launcher.time, 'sleep') as sleep, patch.object(Path, 'read_text') as read:
            read.side_effect = [PermissionError(), FileNotFoundError(), healthy]
            self.assertIsNone(launcher.get_status()['reason'])
            self.assertEqual(sleep.call_count, 2)
            read.reset_mock()
            read.side_effect = PermissionError()
            self.assertEqual(launcher.get_status()['reason'], 'helper_stopped')
            self.assertEqual(read.call_count, 4)
            read.reset_mock()
            read.side_effect = ['{invalid']
            self.assertEqual(launcher.get_status()['reason'], 'helper_stopped')
            read.assert_called_once()

    def test_enable_registers_starts_and_disable_stops_removes(self):
        self.assertTrue(launcher.set_enabled(True)['enabled'])
        self.assertEqual(self.os_state, 'enabled')
        self.start.assert_called_once_with(self.context)
        self.assertFalse(launcher.set_enabled(False)['enabled'])
        self.assertEqual(self.os_state, 'disabled')
        self.stop.assert_called_once_with('isolated-test')

    def test_cannot_override_windows_user_or_policy_disable(self):
        for reason in ('disabled_by_user', 'disabled_by_policy'):
            self.startup.side_effect = None
            self.startup.return_value = reason
            with self.assertRaisesRegex(launcher.LauncherError, reason):
                launcher.set_enabled(True)
            self.assertFalse((self.state / 'config.json').exists())
        self.start.assert_not_called()

    def test_launch_failure_rolls_back_new_config_and_registration(self):
        self.start.side_effect = launcher.LauncherError('helper_stopped')
        with self.assertRaisesRegex(launcher.LauncherError, 'helper_stopped'):
            launcher.set_enabled(True)
        self.assertFalse(launcher._configured(self.state))
        self.assertEqual(self.os_state, 'disabled')

    def test_failure_preserves_existing_registration(self):
        launcher._save(self.state, True)
        self.os_state = 'enabled'
        self.start.side_effect = launcher.LauncherError('helper_stopped')
        with self.assertRaises(launcher.LauncherError):
            launcher.set_enabled(True)
        self.assertTrue(launcher._configured(self.state))
        self.assertEqual(self.os_state, 'enabled')

    def test_disable_works_with_missing_binary_and_invalid_configuration(self):
        self.executable.unlink()
        (self.state / 'config.json').write_text('broken')
        self.assertFalse(launcher.set_enabled(False)['enabled'])
        self.stop.assert_called_once()
        with self.assertRaisesRegex(launcher.LauncherError, 'helper_missing'):
            launcher.set_enabled(True)

    def test_background_resume_only_when_both_preferences_allow(self):
        launcher.resume_if_enabled()
        self.start.assert_not_called()
        launcher._save(self.state, True)
        launcher.resume_if_enabled()
        self.start.assert_not_called()
        self.os_state = 'enabled'
        launcher.resume_if_enabled()
        self.start.assert_called_once_with(self.context)

    def test_external_disable_is_visible_and_does_not_reregister(self):
        launcher._save(self.state, True)
        self.os_state = 'disabled_by_user'
        self.assertEqual(launcher.get_status()['reason'], 'disabled_by_user')
        self.startup.assert_called_once_with(self.context)

    def test_late_windows_disable_prevents_automatic_main_app_start(self):
        launcher._save(self.state, True)
        self.os_state = 'enabled'
        self.assertTrue(launcher.automatic_launch_allowed())
        self.os_state = 'disabled_by_user'
        self.assertFalse(launcher.automatic_launch_allowed())
        self.os_state = 'disabled_by_policy'
        self.assertFalse(launcher.automatic_launch_allowed())
        self.start.assert_not_called()
        self.assertTrue(all(call.args == (self.context,) for call in self.startup.call_args_list))

    def test_invalid_config_never_silently_enables(self):
        for value in ('{', '[]', '{"version":1,"enabled":"yes"}'):
            (self.state / 'config.json').write_text(value)
            with self.assertRaisesRegex(launcher.LauncherError, 'invalid_configuration'):
                launcher.get_status()

    def test_local_test_cannot_register_startup(self):
        # Exercise the real guard, not a mocked persistence backend.
        with patch.object(launcher.local_test, 'enabled', return_value=True):
            with self.assertRaises(launcher.LauncherError):
                REAL_ALLOWED()


@unittest.skipUnless(os.name == 'nt', 'Windows registry contract')
class DevelopmentStartupTests(unittest.TestCase):
    def test_only_exact_owned_registration_can_be_deleted(self):
        import winreg
        with patch.object(winreg, 'OpenKey') as opened, patch.object(winreg, 'QueryValueEx', return_value=('unrelated command', winreg.REG_SZ)), \
                patch.object(winreg, 'DeleteValue') as delete:
            with self.assertRaisesRegex(launcher.LauncherError, 'startup_conflict'):
                launcher._development_startup('test', Path(r'C:\test\helper.exe'), False)
            delete.assert_not_called()

    def test_startup_approved_is_never_overridden(self):
        import subprocess
        import winreg
        executable = Path(r'C:\test\helper.exe')
        with patch.object(winreg, 'OpenKey'), patch.object(winreg, 'QueryValueEx', side_effect=[
                (subprocess.list2cmdline([str(executable)]), winreg.REG_SZ), (b'\x03\x00\x00\x00' + b'\x00' * 8, winreg.REG_BINARY)]), \
                patch.object(winreg, 'CreateKeyEx') as create:
            self.assertEqual(launcher._development_startup('test', executable, True), 'disabled_by_user')
            create.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Windows Runtime integration')
class StoreStartupTests(unittest.TestCase):
    def test_request_enable_obeys_windows_state_and_always_releases_apartment(self):
        for initial in range(5):
            task = SimpleNamespace(state=initial, disable=Mock())
            async def enable():
                task.state = 2
                return 2
            task.request_enable_async = Mock(side_effect=enable)
            async def get(task_id):
                self.assertEqual(task_id, launcher.TASK_ID)
                return task
            with patch('winrt.runtime.init_apartment'), patch('winrt.runtime.uninit_apartment') as uninit, \
                    patch('winrt.windows.applicationmodel.StartupTask', SimpleNamespace(get_async=get)):
                state = launcher._store_startup(True)
                self.assertEqual(state, {0: 'enabled', 1: 'disabled_by_user', 2: 'enabled',
                                         3: 'disabled_by_policy', 4: 'enabled_by_policy'}[initial])
                self.assertEqual(task.request_enable_async.call_count, 1 if initial == 0 else 0)
                uninit.assert_called_once()

    def test_store_disable_and_read_do_not_request_enable(self):
        task = SimpleNamespace(state=2, request_enable_async=Mock())
        task.disable = Mock(side_effect=lambda: setattr(task, 'state', 0))
        async def get(task_id):
            return task
        with patch('winrt.runtime.init_apartment'), patch('winrt.runtime.uninit_apartment'), \
                patch('winrt.windows.applicationmodel.StartupTask', SimpleNamespace(get_async=get)):
            self.assertEqual(launcher._store_startup(), 'enabled')
            self.assertEqual(launcher._store_startup(False), 'disabled')
            task.disable.assert_called_once()
            task.request_enable_async.assert_not_called()


if __name__ == '__main__':
    unittest.main()
