import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application import steam_launch_options as steam


def sample(option=''):
    return ('"UserLocalConfigStore"\n{\n "Software"\n {\n "Valve"\n {\n "Steam"\n {\n'
            ' "apps"\n {\n "1245620"\n {\n "Other" "keep"\n' + option +
            '\n }\n "5678" { "LaunchOptions" "untouched" }\n }\n }\n }\n }\n}\n').encode()


class SteamLaunchOptionsTest(unittest.TestCase):
    def test_install_and_restore_original_exactly_while_other_keys_change(self):
        original = sample(' "LaunchOptions" "-windowed \\\"quoted\\\""')
        enabled, state = steam.prepare_enable(original, '"C:\\Program Files\\Tracker.exe" %command%')
        self.assertEqual(steam.prepare_disable(enabled, state), original)
        updated = enabled.replace(b'"Other" "keep"', b'"Other" "changed"')
        self.assertEqual(steam.prepare_disable(updated, state), original.replace(b'"Other" "keep"', b'"Other" "changed"'))

    def test_missing_option_inserts_then_removes_only_ours(self):
        original = sample()
        enabled, state = steam.prepare_enable(original, 'wrapper %command%')
        self.assertIn(b'wrapper %command%', enabled)
        self.assertEqual(steam.prepare_disable(enabled, state), original)
        restored = steam.prepare_disable(enabled.replace(b'"Other" "keep"', b'"Other" "changed"'), state)
        self.assertEqual(restored, original.replace(b'"Other" "keep"', b'"Other" "changed"'))
        self.assertNotIn(b'wrapper %command%', restored)
        self.assertIn(b'"Other" "changed"', restored)
        self.assertIn(b'"LaunchOptions" "untouched"', restored)

    def test_refuses_altered_or_missing_ours(self):
        enabled, state = steam.prepare_enable(sample(), 'wrapper %command%')
        with self.assertRaisesRegex(steam.SteamConfigError, 'launch_options_changed'):
            steam.prepare_disable(enabled.replace(b'wrapper %command%', b'other'), state)
        with self.assertRaisesRegex(steam.SteamConfigError, 'launch_options_changed'):
            steam.prepare_disable(sample(), state)

    def test_fails_closed_on_duplicate_options_or_blocks_and_invalid_data(self):
        for content in (sample('"LaunchOptions" "a" "LaunchOptions" "b"'),
                        sample('"LaunchOptions" { "value" "a" }'),
                        sample().replace(b'"5678"', b'"1245620"'), sample().replace(b'"1245620"', b'"5679"'),
                        b'"UserLocalConfigStore" {', b'\xff'):
            with self.subTest(content=content), self.assertRaises(steam.SteamConfigError):
                steam.prepare_enable(content, 'wrapper %command%')

    def test_preserves_bom_crlf_and_quotes_and_unicode(self):
        original = b'\xef\xbb\xbf' + sample('"LaunchOptions" "ancien"').replace(b'\n', b'\r\n')
        enabled, state = steam.prepare_enable(original, 'C:\\équipe\\programme.exe %command%')
        self.assertTrue(enabled.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(steam.prepare_disable(enabled, state), original)

    @unittest.skipUnless(os.name == 'nt', 'TxF is only available on Windows')
    def test_atomic_write_checks_steam_and_source_without_touching_real_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'localconfig.vdf'
            original = sample()
            path.write_bytes(original)
            enabled, _ = steam.prepare_enable(original, 'wrapper %command%')
            with patch.object(steam, '_ENABLE_TRANSACTIONAL_WRITER', True):
                with self.assertRaisesRegex(steam.SteamConfigError, 'steam_running_or_unknown'):
                    steam.replace_config(path, original, enabled, steam_running=lambda: True,
                                         recovery_proof=lambda *args: False)
                self.assertEqual(path.read_bytes(), original)
                with self.assertRaisesRegex(steam.SteamConfigError, 'recovery_not_verified'):
                    steam.replace_config(path, original, enabled, steam_running=lambda: False,
                                         recovery_proof=lambda *args: False)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_writer_itself_refuses_when_capability_is_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'localconfig.vdf'
            original = sample()
            path.write_bytes(original)
            enabled, _ = steam.prepare_enable(original, 'wrapper %command%')
            with patch.object(steam, '_ENABLE_TRANSACTIONAL_WRITER', False), \
                 self.assertRaisesRegex(steam.SteamConfigError, 'not_ready'):
                steam.replace_config(path, original, enabled, steam_running=lambda: False,
                                     recovery_proof=lambda *args: True)
            self.assertEqual(path.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
