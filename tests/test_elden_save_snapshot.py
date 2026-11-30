"""Exercise snapshots with synthetic files only; never open game data."""
import json
import os
import tempfile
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


if __name__ == '__main__':
    unittest.main()
