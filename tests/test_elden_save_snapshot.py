"""Exercise snapshots with synthetic files only; never open game data."""
import json
import os
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from application import elden_save_snapshot as saves
from application import runtime_paths


class SaveSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source' / 'EldenRing'
        self.target = self.root / 'tracker'
        self.account = '76561198000000001'

    def create_account(self, account=None):
        folder = self.source / (account or self.account)
        folder.mkdir(parents=True)
        (folder / 'ER0000.sl2').write_bytes(b'synthetic save content')
        return folder

    def test_single_account_full_folder_is_copied_and_original_is_unchanged(self):
        source = self.create_account()
        (source / 'nested').mkdir()
        (source / 'nested' / 'other.bin').write_bytes(b'another synthetic file')
        (source / 'empty').mkdir()
        original = (source / 'ER0000.sl2').read_bytes()
        result = saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertEqual(result.account_id, self.account)
        self.assertEqual((result.path / 'ER0000.sl2').read_bytes(), original)
        self.assertEqual((result.path / 'nested' / 'other.bin').read_bytes(), b'another synthetic file')
        self.assertTrue((result.path / 'empty').is_dir())
        self.assertEqual((source / 'ER0000.sl2').read_bytes(), original)
        self.assertEqual(saves.current(self.account, tracker_root=self.target), result)
        self.assertEqual(saves.snapshot(source_root=self.source, tracker_root=self.target), result)

    def test_multiple_accounts_require_explicit_choice(self):
        self.create_account()
        other = '76561198000000002'
        self.create_account(other)
        self.assertEqual(saves.accounts(source_root=self.source), [self.account, other])
        with self.assertRaisesRegex(saves.SnapshotError, 'account_selection_required'):
            saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertFalse(self.target.exists())
        result = saves.snapshot(other, source_root=self.source, tracker_root=self.target)
        self.assertEqual(result.account_id, other)

    def test_no_save_bad_account_and_overlapping_destination_are_rejected(self):
        self.assertEqual(saves.accounts(source_root=self.source), [])
        with self.assertRaisesRegex(saves.SnapshotError, 'no_save'):
            saves.snapshot(source_root=self.source, tracker_root=self.target)
        folder = self.create_account()
        with self.assertRaisesRegex(saves.SnapshotError, 'invalid_account'):
            saves.snapshot('../other', source_root=self.source, tracker_root=self.target)
        with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
            saves.snapshot(self.account, source_root=self.source, tracker_root=folder / 'inside')
        with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
            saves.snapshot(self.account, source_root=self.source, tracker_root=self.source / 'other')
        with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
            saves.snapshot(self.account, source_root=self.source, tracker_root=self.source.parent)
        self.assertFalse((self.source / 'other').exists())
        self.assertEqual((folder / 'ER0000.sl2').read_bytes(), b'synthetic save content')

    def test_failed_snapshot_preserves_previously_published_generation(self):
        folder = self.create_account()
        previous = saves.snapshot(source_root=self.source, tracker_root=self.target)
        (folder / 'ER0000.sl2').write_bytes(b'changed')
        real_digest = saves._digest_file

        def changed(path):
            if Path(path) == folder / 'ER0000.sl2':
                return '0' * 64
            return real_digest(path)

        with patch.object(saves, '_digest_file', side_effect=changed):
            with self.assertRaisesRegex(saves.SnapshotError, 'source_changed'):
                saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertEqual(saves.current(self.account, tracker_root=self.target), previous)
        self.assertEqual((previous.path / 'ER0000.sl2').read_bytes(), b'synthetic save content')
        self.assertEqual((folder / 'ER0000.sl2').read_bytes(), b'changed')

    def test_changed_source_generates_new_copy_and_retains_previous(self):
        folder = self.create_account()
        old = saves.snapshot(source_root=self.source, tracker_root=self.target)
        (folder / 'ER0000.sl2').write_bytes(b'new synthetic save')
        new = saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertNotEqual(old.path, new.path)
        self.assertEqual((old.path / 'ER0000.sl2').read_bytes(), b'synthetic save content')
        self.assertEqual((new.path / 'ER0000.sl2').read_bytes(), b'new synthetic save')
        self.assertEqual(saves.current(self.account, tracker_root=self.target), new)

    def test_empty_directory_changes_create_distinct_snapshot(self):
        folder = self.create_account()
        old = saves.snapshot(source_root=self.source, tracker_root=self.target)
        (folder / 'empty').mkdir()
        new = saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertNotEqual(old.path, new.path)
        self.assertTrue((new.path / 'empty').is_dir())

    def test_link_in_existing_parent_is_rejected_without_writes(self):
        self.create_account()
        original_is_link = saves._is_link

        def pretend_parent_is_junction(path):
            if Path(path) == self.root:
                return True
            return original_is_link(path)

        with patch.object(saves, '_is_link', side_effect=pretend_parent_is_junction):
            with self.assertRaisesRegex(saves.SnapshotError, 'unsupported_entry'):
                saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertFalse(self.target.exists())

    def test_rejects_link_inside_source_if_supported(self):
        folder = self.create_account()
        try:
            (folder / 'link').symlink_to(folder / 'ER0000.sl2')
        except (OSError, NotImplementedError):
            self.skipTest('Symlink creation is unavailable')
        with self.assertRaisesRegex(saves.SnapshotError, 'unsupported_entry'):
            saves.snapshot(source_root=self.source, tracker_root=self.target)
        self.assertEqual((folder / 'ER0000.sl2').read_bytes(), b'synthetic save content')

    def test_pointer_with_external_path_is_never_followed(self):
        self.create_account()
        saves.snapshot(source_root=self.source, tracker_root=self.target)
        pointer = self.target / 'game_save_snapshots' / self.account / 'current.json'
        pointer.write_text(json.dumps({'generation': '../elsewhere', 'fingerprint': 'f' * 64}), encoding='utf-8')
        self.assertIsNone(saves.current(self.account, tracker_root=self.target))

    def test_default_destination_follows_selected_store_database(self):
        folder = self.create_account()
        local = self.root / 'local'
        roaming = self.root / 'roaming'
        with patch.dict(os.environ, {'APPDATA': str(roaming), 'LOCALAPPDATA': str(local)}), \
             patch.object(runtime_paths, 'FROZEN', True), \
             patch.object(runtime_paths, 'package_family_name', return_value='Example.Tracker_family'):
            private = runtime_paths._private_data_dir()
            private.mkdir(parents=True)
            (private / 'database_user.db').write_bytes(b'synthetic db marker')
            result = saves.snapshot(source_root=self.source)
            self.assertTrue(result.path.is_relative_to(private))
            self.assertEqual((folder / 'ER0000.sl2').read_bytes(), b'synthetic save content')

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions are required')
    def test_store_cache_junction_is_resolved_without_accepting_other_links(self):
        self.create_account()
        local = self.root / 'local'
        roaming = self.root / 'roaming'
        family = 'Example.Tracker_family'
        package = local / 'Packages' / family
        package.mkdir(parents=True)
        physical_cache = self.root / 'physical-cache'
        physical_cache.mkdir()
        junction = package / 'LocalCache'
        created = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(physical_cache)],
                                 capture_output=True, check=False)
        if created.returncode:
            self.skipTest('Creating an isolated junction is unavailable')
        private = junction / 'Roaming' / runtime_paths.DATA_FOLDER
        private.mkdir(parents=True)
        (private / 'database_user.db').write_bytes(b'synthetic db marker')
        with patch.dict(os.environ, {'APPDATA': str(roaming), 'LOCALAPPDATA': str(local)}), \
             patch.object(runtime_paths, 'FROZEN', True), \
             patch.object(runtime_paths, 'STORE_BUILD', True), \
             patch.object(runtime_paths, 'package_family_name', return_value=family):
            result = saves.snapshot(source_root=self.source)
            self.assertTrue(result.path.is_relative_to(physical_cache.resolve()))
            self.assertEqual(saves.current(self.account), result)
            self.assertFalse(saves._has_link_component(result.path / 'ER0000.sl2'))

            # Exercise the actual service path too: it performs another link
            # check after copying and must return the synthetic character.
            from application.character_service import CharacterService
            from application.elden_save_reader import CharacterSummary, SaveSummary
            tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
            ranking = types.SimpleNamespace(_RUNNING=False, _RECOVERY_GRANT=None)
            summary = SaveSummary(int(self.account), (CharacterSummary(0, 'Fictif', 42, 'samurai', 300),))
            observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                        'main_weapon': None, 'candidates': []}],
                        'known_characters': [], 'selected_id': None}
            service = CharacterService(private / 'database_user.db', tracking, ranking,
                                       parse=lambda data: summary)
            with patch.object(saves, '_source_root', return_value=self.source), \
                 patch.object(service, '_selected', return_value=None), \
                 patch.object(service, '_blocked', return_value=False), \
                 patch.object(service, '_update_selected_if_safe'), \
                 patch.object(service, '_auto_associate_legacy'), \
                 patch.object(service, '_migrate_legacy_consent'), \
                 patch('application.character_service.character_profiles.observe', return_value=observed), \
                 patch('application.character_service.character_profiles.verified_legacy_character', return_value=None):
                status = service.refresh()
            self.assertEqual(status['state'], 'ready')
            self.assertEqual([character['name'] for character in status['characters']], ['Fictif'])

            # A symbolic link or another reparse type at LocalCache is not the
            # expected Windows junction and is rejected before resolving it.
            with patch.object(Path, 'is_junction', return_value=False):
                with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
                    saves.snapshot(self.account, source_root=self.source)
            with patch.object(saves, '_MOUNT_POINT', 0xA000000C):
                with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
                    saves.snapshot(self.account, source_root=self.source)

            # A second junction below the package-managed root is never trusted.
            account_dir = physical_cache / 'Roaming' / runtime_paths.DATA_FOLDER / 'game_save_snapshots' / self.account
            child = account_dir / 'untrusted'
            other = self.root / 'other'
            other.mkdir()
            created = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(child), str(other)],
                                     capture_output=True, check=False)
            self.assertEqual(created.returncode, 0)
            self.assertTrue(saves._has_link_component(child / 'outside.sl2'))
            second_account = '76561198000000002'
            self.create_account(second_account)
            account_link = account_dir.parent / second_account
            created = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(account_link), str(other)],
                                     capture_output=True, check=False)
            self.assertEqual(created.returncode, 0)
            with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
                saves.snapshot(second_account, source_root=self.source)
            self.assertEqual(list(other.iterdir()), [])
            source_link = self.root / 'source-link'
            created = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(source_link), str(self.source)],
                                     capture_output=True, check=False)
            self.assertEqual(created.returncode, 0)
            with self.assertRaisesRegex(saves.SnapshotError, 'unsupported_entry'):
                saves.snapshot(source_root=source_link)

        # A development build or a different package must not inherit the
        # exception simply because its database happens to be below a junction.
        for is_store, actual_family in ((False, family), (True, 'Other.Tracker_family')):
            with self.subTest(store=is_store, family=actual_family), \
                 patch.dict(os.environ, {'APPDATA': str(roaming), 'LOCALAPPDATA': str(local)}), \
                 patch.object(runtime_paths, 'FROZEN', True), \
                 patch.object(runtime_paths, 'STORE_BUILD', is_store), \
                 patch.object(runtime_paths, 'package_family_name', return_value=actual_family), \
                 patch.object(runtime_paths, 'database_path', return_value=private / 'database_user.db'):
                with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
                    saves.snapshot(self.account, source_root=self.source)

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions are required')
    def test_store_rejects_junction_inside_private_profile(self):
        self.create_account()
        local = self.root / 'local'
        roaming = self.root / 'roaming'
        family = 'Example.Tracker_family'
        cache = local / 'Packages' / family / 'LocalCache'
        (cache / 'Roaming').mkdir(parents=True)
        elsewhere = self.root / 'other'
        elsewhere.mkdir()
        profile = cache / 'Roaming' / runtime_paths.DATA_FOLDER
        created = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(profile), str(elsewhere)],
                                 capture_output=True, check=False)
        if created.returncode:
            self.skipTest('Creating an isolated junction is unavailable')
        (elsewhere / 'database_user.db').write_bytes(b'synthetic db marker')
        with patch.dict(os.environ, {'APPDATA': str(roaming), 'LOCALAPPDATA': str(local)}), \
             patch.object(runtime_paths, 'FROZEN', True), \
             patch.object(runtime_paths, 'STORE_BUILD', True), \
             patch.object(runtime_paths, 'package_family_name', return_value=family):
            with self.assertRaisesRegex(saves.SnapshotError, 'invalid_destination'):
                saves.snapshot(source_root=self.source)
        self.assertFalse((elsewhere / 'game_save_snapshots').exists())


if __name__ == '__main__':
    unittest.main()
