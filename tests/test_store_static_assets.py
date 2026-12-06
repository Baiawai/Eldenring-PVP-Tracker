"""Store resource selection keeps dynamically addressed assets available."""
import tempfile
import unittest
from pathlib import Path

from store.static_assets import EXCLUDED_STATIC_ASSETS, store_static_entries


ROOT = Path(__file__).resolve().parents[1]


class StoreStaticAssetsTests(unittest.TestCase):
    def test_only_named_artwork_is_omitted_and_directories_keep_their_paths(self):
        with tempfile.TemporaryDirectory(prefix='tracker-static-test-') as directory:
            static = Path(directory) / 'static'
            static.mkdir()
            (static / 'home-logo-eye.png').write_bytes(b'excluded artwork')
            (static / 'notification-bell.wav').write_bytes(b'sound')
            (static / 'page-icon-history.png').write_bytes(b'icon')
            (static / 'flags').mkdir()
            (static / 'flags' / 'fr.svg').write_bytes(b'flag')
            (static / 'fonts').mkdir()
            entries = {(Path(source).name, destination)
                       for source, destination in store_static_entries(directory)}
            self.assertEqual(entries, {
                ('notification-bell.wav', 'static'),
                ('page-icon-history.png', 'static'),
                ('flags', 'static/flags'),
                ('fonts', 'static/fonts'),
            })
            self.assertTrue((static / 'home-logo-eye.png').exists())

    def test_current_dynamic_assets_and_cached_compatibility_resources_remain(self):
        entries = {(Path(source).name, destination)
                   for source, destination in store_static_entries(ROOT)}
        for name in ('notification-bell.wav', 'notification-chime.wav', 'notification-horn.wav',
                     'page-icon-history.png', 'page-icon-players.png', 'page-icon-statistics.png',
                     'sidebar-arabesques.png', 'home-logo-classic-eye.png', 'chart.min.js'):
            with self.subTest(asset=name):
                self.assertIn((name, 'static'), entries)
        self.assertIn(('flags', 'static/flags'), entries)
        self.assertIn(('fonts', 'static/fonts'), entries)
        self.assertFalse(any((name, 'static') in entries for name in EXCLUDED_STATIC_ASSETS))


if __name__ == '__main__':
    unittest.main()
