"""Store locale selection preserves runtime catalogs and attribution."""
import tempfile
import unittest
from pathlib import Path

from store.local_data_assets import EXCLUDED_LOCAL_DATA, store_local_data_entries


ROOT = Path(__file__).resolve().parents[1]


class StoreLocalDataAssetsTests(unittest.TestCase):
    def test_only_development_data_is_omitted_from_a_synthetic_tree(self):
        with tempfile.TemporaryDirectory(prefix='tracker-local-data-test-') as directory:
            app = Path(directory) / 'application'
            locales, geoip = app / 'locales', app / 'geoip'
            locales.mkdir(parents=True)
            geoip.mkdir()
            (locales / 'faq.json').write_bytes(b'development catalog')
            (locales / 'weapon_names.source-sha256.json').write_bytes(b'development hashes')
            (geoip / 'requirements.txt').write_bytes(b'development dependency')
            (locales / 'ui_packs.json').write_bytes(b'interface translations')
            (locales / 'README.md').write_bytes(b'provenance')
            (locales / 'tessdata').mkdir()
            (geoip / 'README.md').write_bytes(b'license attribution')
            (geoip / 'user-country.mmdb').write_bytes(b'data')
            entries = {(Path(source).name, destination)
                       for source, destination in store_local_data_entries(directory)}
            self.assertEqual(entries, {
                ('ui_packs.json', 'application/locales'),
                ('README.md', 'application/locales'),
                ('tessdata', 'application/locales/tessdata'),
                ('README.md', 'application/geoip'),
                ('user-country.mmdb', 'application/geoip'),
            })
            self.assertTrue((locales / 'faq.json').exists())

    def test_current_catalogs_and_licenses_are_kept(self):
        entries = {(Path(source).name, destination)
                   for source, destination in store_local_data_entries(ROOT)}
        for name in ('ui_packs.json', 'network_messages.json', 'weapon_names.json',
                     'overlay_country_names.json', 'overlay-country-names-LICENSE.txt',
                     'README.md', 'weapon_names.README.md'):
            with self.subTest(asset=name):
                self.assertIn((name, 'application/locales'), entries)
        self.assertIn(('tessdata', 'application/locales/tessdata'), entries)
        for folder, font in (('hangul', 'NanumGothic-Regular.ttf'), ('han', 'NotoSansCJKsc-Regular.otf')):
            with self.subTest(font=font):
                self.assertIn((folder, 'application/locales/' + folder), entries)
                directory = ROOT / 'application/locales' / folder
                self.assertEqual({file.name for file in directory.iterdir()}, {font, 'OFL.txt'})
                self.assertIn('SIL OPEN FONT LICENSE Version 1.1', (directory / 'OFL.txt').read_text(encoding='utf-8'))
        self.assertIn(('user-country.mmdb', 'application/geoip'), entries)
        self.assertIn(('README.md', 'application/geoip'), entries)
        for name in EXCLUDED_LOCAL_DATA:
            group, filename = name.split('/')
            self.assertNotIn((filename, 'application/' + group), entries)


if __name__ == '__main__':
    unittest.main()
