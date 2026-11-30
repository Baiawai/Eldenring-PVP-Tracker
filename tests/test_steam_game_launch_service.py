"""Steam integration orchestration using only temporary fictional files."""
from contextlib import ExitStack, closing
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from application import steam_game_launch as service
from application import steam_launch_options

ORIGINAL_CONTEXT = service._context
ORIGINAL_PROTECT = service._protect
ORIGINAL_UNPROTECT = service._unprotect


def config(option=''):
    return ('"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" {'
            ' "1245620" { "Other" "unchanged" ' + option + ' } } } } } }').encode()


class SteamGameLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tracker-steam-service-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.settings = self.root / 'settings.db'
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE base(value TEXT)')
        self.vdf = self.root / 'localconfig.vdf'
        self.original = config('"LaunchOptions" "-windowed"')
        self.vdf.write_bytes(self.original)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Tests use only the isolated fixture VDF and deliberately enable the
        # otherwise disabled writer within this test process.
        self.stack.enter_context(patch.object(steam_launch_options, '_ENABLE_TRANSACTIONAL_WRITER', True))
        for name, value in (
            ('_capable', lambda: True), ('_steam_running', lambda: False),
            ('_database', lambda: self.settings),
            ('_context', lambda **kwargs: (self.root, '42', self.vdf)),
            ('_wrapper_prefix', lambda: [r'C:\Program Files\Tracker\pythonw.exe', r'C:\Tracker\app.py', '--steam-wrapper']),
            ('_protect', lambda raw: b'fake-encrypted:' + bytes(value ^ 0x5a for value in raw)),
            ('_unprotect', lambda raw: bytes(value ^ 0x5a for value in raw.removeprefix(b'fake-encrypted:'))),
        ):
            self.stack.enter_context(patch.object(service, name, side_effect=value))

    def writer(self, path, expected, replacement, *, steam_running, recovery_proof):
        self.assertFalse(steam_running())
        self.assertEqual(path, self.vdf)
        self.assertEqual(path.read_bytes(), expected)
        self.assertTrue(recovery_proof(path, expected, replacement))
        path.write_bytes(replacement)

    def state_count(self):
        with closing(sqlite3.connect(self.settings)) as db:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (service._TABLE,)).fetchone()
            return db.execute('SELECT COUNT(*) FROM '+service._TABLE).fetchone()[0] if exists else 0

    def test_get_does_not_create_journal_and_capability_fails_closed(self):
        self.assertFalse(service.get_status())
        with closing(sqlite3.connect(self.settings)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (service._TABLE,)).fetchone())
        with patch.object(service, '_capable', return_value=False), \
             patch.object(service, '_context') as context:
            with self.assertRaisesRegex(service.LaunchSettingError, 'not_ready'):
                service.get_status()
            with self.assertRaisesRegex(service.LaunchSettingError, 'not_ready'):
                service.set_enabled(True)
            context.assert_not_called()
        self.assertEqual(self.vdf.read_bytes(), self.original)

    def test_get_requires_steam_to_remain_closed(self):
        with patch.object(service, '_steam_running', return_value=True), \
             patch.object(service, '_context') as context:
            with self.assertRaisesRegex(service.LaunchSettingError, 'steam_open'):
                service.get_status()
            context.assert_not_called()
        with patch.object(service, '_steam_running', side_effect=[False, True]):
            with self.assertRaisesRegex(service.LaunchSettingError, 'steam_open'):
                service.get_status()

    def test_enable_and_disable_preserve_other_fields_and_encrypt_old_options(self):
        with patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            self.assertTrue(service.set_enabled(True))
            self.assertTrue(service.get_status())
            self.assertEqual(self.state_count(), 1)
            with closing(sqlite3.connect(self.settings)) as db:
                payload = db.execute('SELECT payload FROM '+service._TABLE).fetchone()[0]
            self.assertNotIn(b'-windowed', payload)
            self.assertNotIn(b'pythonw.exe', payload)
            self.vdf.write_bytes(self.vdf.read_bytes().replace(b'"Other" "unchanged"', b'"Other" "changed"'))
            self.assertFalse(service.set_enabled(False))
            self.assertFalse(service.get_status())
            self.assertEqual(self.vdf.read_bytes(), self.original.replace(b'"Other" "unchanged"', b'"Other" "changed"'))
            self.assertEqual(self.state_count(), 0)

    def test_writer_refusal_leaves_original_and_a_recoverable_journal(self):
        with patch.object(steam_launch_options, 'replace_config',
                          side_effect=steam_launch_options.SteamConfigError('transactions_unavailable')):
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service.set_enabled(True)
        self.assertEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 1)
        self.assertFalse(service.get_status())
        with patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            self.assertTrue(service.set_enabled(True))
            self.assertFalse(service.set_enabled(False))
            self.assertEqual(self.vdf.read_bytes(), self.original)

    def test_crash_after_steam_write_keeps_journal_and_allows_restoration(self):
        def crash(path, expected, replacement, *, steam_running, recovery_proof):
            self.writer(path, expected, replacement, steam_running=steam_running, recovery_proof=recovery_proof)
            raise OSError('simulated interruption')
        with patch.object(steam_launch_options, 'replace_config', side_effect=crash):
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service.set_enabled(True)
        self.assertEqual(self.state_count(), 1)
        self.assertTrue(service.get_status())
        with patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            self.assertFalse(service.set_enabled(False))
        self.assertEqual(self.vdf.read_bytes(), self.original)

    def test_crash_after_restore_leaves_a_safe_journal_until_retried(self):
        with patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            self.assertTrue(service.set_enabled(True))
            with patch.object(service, '_delete_state', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                    service.set_enabled(False)
            self.assertEqual(self.vdf.read_bytes(), self.original)
            self.assertFalse(service.get_status())
            self.assertEqual(self.state_count(), 1)
            self.assertFalse(service.set_enabled(False))
            self.assertEqual(self.state_count(), 0)

    def test_steam_running_and_external_edits_are_never_overwritten(self):
        with patch.object(service, '_steam_running', return_value=True):
            with self.assertRaisesRegex(service.LaunchSettingError, 'steam_open'):
                service.set_enabled(True)
            self.assertEqual(self.state_count(), 0)
        with patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            self.assertTrue(service.set_enabled(True))
            self.vdf.write_bytes(config('"LaunchOptions" "user-changed"'))
            with self.assertRaisesRegex(service.LaunchSettingError, 'incompatible'):
                service.set_enabled(False)
            self.assertIn(b'user-changed', self.vdf.read_bytes())
            self.assertEqual(self.state_count(), 1)

    def test_rechecks_selected_account_before_changing_steam(self):
        original_context = (self.root, '42', self.vdf)
        other_context = (self.root, '43', self.vdf)
        with patch.object(service, '_context', side_effect=[original_context, other_context]), \
             patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            with self.assertRaisesRegex(service.LaunchSettingError, 'incompatible'):
                service.set_enabled(True)
        self.assertEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 1)

    def test_unowned_wrapper_or_unsafe_existing_options_are_not_modified(self):
        for option in ('"LaunchOptions" "other.exe %command% --steam-wrapper"',
                       '"LaunchOptions" "%command% & shell-command"'):
            self.vdf.write_bytes(config(option))
            before = self.vdf.read_bytes()
            with self.assertRaisesRegex(service.LaunchSettingError, 'incompatible'):
                service.set_enabled(True)
            self.assertEqual(self.vdf.read_bytes(), before)
            self.assertEqual(self.state_count(), 0)

    def test_unavailable_encryption_never_changes_steam(self):
        with patch.object(service, '_protect', side_effect=service.LaunchSettingError('unavailable')):
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service.set_enabled(True)
        self.assertEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 0)

    def test_requires_unambiguous_steam_account_under_configured_root(self):
        root = self.root / 'fake-steam'
        (root / 'config').mkdir(parents=True)
        (root / 'steam.exe').write_bytes(b'')
        user = root / 'userdata' / '42' / 'config'
        user.mkdir(parents=True)
        (user / 'localconfig.vdf').write_bytes(self.original)
        login = root / 'config' / 'loginusers.vdf'
        steam_id = str(service._STEAM_ID_BASE + 42)
        login.write_text('"users" { "' + steam_id + '" { "MostRecent" "1" } }', encoding='utf-8')
        with patch.object(service.steam_game_language, '_steam_root', return_value=root), \
             patch.object(service, '_context', ORIGINAL_CONTEXT):
            self.assertEqual(service._context(), (root.resolve(), '42', (user / 'localconfig.vdf').resolve()))
            login.write_text('"users" { "' + steam_id + '" { "MostRecent" "0" } }', encoding='utf-8')
            self.assertEqual(service._context(), (root.resolve(), '42', (user / 'localconfig.vdf').resolve()))
            login.write_text('"users" { "' + steam_id + '" { "AccountName" "example" } }', encoding='utf-8')
            self.assertEqual(service._context(), (root.resolve(), '42', (user / 'localconfig.vdf').resolve()))
            other_id = str(service._STEAM_ID_BASE + 43)
            login.write_text('"users" { "' + steam_id + '" { "MostRecent" "1" } "' + other_id + '" { "MostRecent" "1" } }', encoding='utf-8')
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._context()
            login.write_text('"users" { "' + steam_id + '" { } "' + other_id + '" { } }', encoding='utf-8')
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._context()
            login.write_text('"users" { "' + steam_id + '" { } "malformed" { } }', encoding='utf-8')
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._context()

    def test_context_requires_matching_active_account_when_steam_is_running(self):
        root = self.root / 'fake-steam'
        (root / 'config').mkdir(parents=True)
        (root / 'steam.exe').write_bytes(b'')
        user = root / 'userdata' / '42' / 'config'
        user.mkdir(parents=True)
        (user / 'localconfig.vdf').write_bytes(self.original)
        steam_id = str(service._STEAM_ID_BASE + 42)
        (root / 'config' / 'loginusers.vdf').write_text('"users" { "' + steam_id + '" { } }', encoding='utf-8')
        with patch.object(service.steam_game_language, '_steam_root', return_value=root), \
             patch.object(service, '_context', ORIGINAL_CONTEXT), \
             patch.object(service, '_steam_running', return_value=True), \
             patch.object(service, '_active_steam_account', return_value='42') as active:
            self.assertEqual(service._context(), (root.resolve(), '42', (user / 'localconfig.vdf').resolve()))
            active.assert_called_once_with(root.resolve())
            active.return_value = '43'
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._context()
            active.side_effect = service.LaunchSettingError('unavailable')
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._context()

    def test_active_account_requires_verified_steam_executable_and_nonzero_id(self):
        root = self.root / 'fake-steam'
        root.mkdir()
        executable = root / 'steam.exe'
        executable.write_bytes(b'')
        class Key:
            def __enter__(self): return self
            def __exit__(self, *_): pass
        registry = types.SimpleNamespace(HKEY_CURRENT_USER=object(), OpenKey=lambda *_: Key(),
                                         QueryValueEx=lambda *_: (42, 0))
        steam = types.SimpleNamespace(steam_session=lambda: (123, 'fixture', executable))
        with patch.dict(sys.modules, {'winreg': registry, 'application.steam_log_auto': steam}):
            self.assertEqual(service._active_steam_account(root.resolve()), '42')
            registry.QueryValueEx = lambda *_: (0, 0)
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._active_steam_account(root.resolve())
            registry.QueryValueEx = lambda *_: (42, 0)
            steam.steam_session = lambda: None
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._active_steam_account(root.resolve())
            steam.steam_session = lambda: (123, 'fixture', root / 'different.exe')
            with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                service._active_steam_account(root.resolve())

    def test_isolated_tracker_never_resolves_or_changes_real_steam(self):
        with patch.dict(os.environ, {'ELDEN_TRACKER_LOCAL_TEST': '1'}), \
             patch.object(service, '_context') as context, \
             patch.object(steam_launch_options, 'replace_config') as writer:
            for action in (service.get_status, lambda: service.set_enabled(True),
                           lambda: service.set_enabled(False)):
                with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                    action()
            context.assert_not_called()
            writer.assert_not_called()
        self.assertEqual(self.vdf.read_bytes(), self.original)

    def test_packaged_build_never_resolves_or_changes_steam(self):
        with patch.object(sys, 'frozen', True, create=True), \
             patch.object(service, '_context') as context, \
             patch.object(steam_launch_options, 'replace_config') as writer:
            for action in (service.get_status, lambda: service.set_enabled(True),
                           lambda: service.set_enabled(False)):
                with self.assertRaisesRegex(service.LaunchSettingError, 'unavailable'):
                    action()
            context.assert_not_called()
            writer.assert_not_called()
        self.assertEqual(self.vdf.read_bytes(), self.original)

    @unittest.skipUnless(os.name == 'nt', 'TxF is only available on Windows')
    def test_real_transaction_with_locked_file_and_real_account_resolution(self):
        root = self.root / 'fake-steam'
        (root / 'config').mkdir(parents=True)
        (root / 'steam.exe').write_bytes(b'')
        user = root / 'userdata' / '42' / 'config'
        user.mkdir(parents=True)
        config_path = user / 'localconfig.vdf'
        config_path.write_bytes(self.original)
        steam_id = str(service._STEAM_ID_BASE + 42)
        (root / 'config' / 'loginusers.vdf').write_text('"users" { "' + steam_id + '" { } }', encoding='utf-8')
        initial_file_id = config_path.stat().st_ino
        with patch.object(service.steam_game_language, '_steam_root', return_value=root), \
             patch.object(service, '_context', ORIGINAL_CONTEXT), \
             patch.object(service, '_protect', ORIGINAL_PROTECT), \
             patch.object(service, '_unprotect', ORIGINAL_UNPROTECT):
            self.assertFalse(service.get_status())
            self.assertTrue(service.set_enabled(True))
            self.assertEqual(config_path.stat().st_ino, initial_file_id)
            self.assertTrue(service.get_status())
            with closing(sqlite3.connect(self.settings)) as db:
                encrypted = db.execute('SELECT payload FROM '+service._TABLE).fetchone()[0]
            self.assertNotIn(self.original, encrypted)
            self.assertNotIn(b'-windowed', encrypted)
            # Other Steam properties can legitimately change between the two
            # choices and must survive the transactional restoration.
            changed = config_path.read_bytes().replace(b'"Other" "unchanged"', b'"Other" "changed"')
            config_path.write_bytes(changed)
            self.assertFalse(service.set_enabled(False))
            self.assertEqual(config_path.read_bytes(), self.original.replace(b'"Other" "unchanged"', b'"Other" "changed"'))
            self.assertEqual(config_path.stat().st_ino, initial_file_id)

    @unittest.skipUnless(os.name == 'nt', 'TxF is only available on Windows')
    def test_invalid_recovery_proof_blocks_real_writer_and_preserves_journal(self):
        with patch.object(service, '_verified_proof', return_value=False):
            with self.assertRaisesRegex(service.LaunchSettingError, 'incompatible'):
                service.set_enabled(True)
        self.assertEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 1)

    def test_steam_starting_after_commit_keeps_recovery_journal(self):
        with patch.object(service, '_steam_running', side_effect=[False, False, True]), \
             patch.object(steam_launch_options, 'replace_config', side_effect=self.writer):
            with self.assertRaisesRegex(service.LaunchSettingError, 'steam_open'):
                service.set_enabled(True)
        self.assertNotEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 1)

    def test_recovery_proof_rereads_committed_encrypted_journal(self):
        def corrupt(path, expected, replacement, *, steam_running, recovery_proof):
            state = service._load_state()
            state['proof']['after_sha256'] = '0' * 64
            service._write_state(state)
            self.assertFalse(recovery_proof(path, expected, replacement))
            raise steam_launch_options.SteamConfigError('recovery_not_verified')
        with patch.object(steam_launch_options, 'replace_config', side_effect=corrupt):
            with self.assertRaisesRegex(service.LaunchSettingError, 'incompatible'):
                service.set_enabled(True)
        self.assertEqual(self.vdf.read_bytes(), self.original)
        self.assertEqual(self.state_count(), 1)


if __name__ == '__main__':
    unittest.main()
