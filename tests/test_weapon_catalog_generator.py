"""Reproducible catalog generation from synthetic XML, without player data."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from application.tools import generate_weapon_catalog as generator


class WeaponCatalogGeneratorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'Xml_msg'
        hashes = {}
        for language, folder in generator.LANGUAGES.items():
            for name in generator.FILES:
                relative = f'{folder.lower()}/item_dlc02-msgbnd-dcx/GR/data/INTERROOT_win64/msg/{folder}/{name}.fmg.xml'
                path = self.source / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                if name == 'WeaponName':
                    entries = '<text id="6011100">Weapon</text><text id="6011200">[ERROR]Invalid</text><text id="1000">DLC dummy</text>'
                elif name == 'WeaponName_dlc01':
                    entries = '<text id="6011100">Updated weapon</text>'
                else:
                    entries = ''
                raw = ('<fmg><entries>' + entries + '</entries></fmg>').encode()
                path.write_bytes(raw)
                hashes[relative] = hashlib.sha256(raw).hexdigest()
        self.manifest = self.root / 'manifest.json'
        self.manifest.write_text(json.dumps(hashes), encoding='utf-8')

    def test_build_is_deterministic_and_filters_invalid_entries(self):
        with patch.object(generator, 'MANIFEST', self.manifest):
            result = generator.build(self.source)
            self.assertEqual(generator.build(self.root), result)
        self.assertEqual(result['revision'], generator.REVISION)
        self.assertEqual(result['languages']['fra'], {'6011100':'Updated weapon'})
        self.assertEqual(result['languages']['eng'], {'6011100':'Updated weapon'})

    def test_changed_source_is_rejected(self):
        file = next(self.source.rglob('WeaponName.fmg.xml'))
        file.write_text('<fmg/>', encoding='utf-8')
        with patch.object(generator, 'MANIFEST', self.manifest):
            with self.assertRaisesRegex(ValueError, 'pinned revision'):
                generator.build(self.source)

    def test_existing_output_is_not_overwritten(self):
        output = self.root / 'existing.json'
        output.write_text('unchanged', encoding='utf-8')
        with patch.object(generator, 'MANIFEST', self.manifest), \
             patch('sys.argv', ['generate_weapon_catalog', str(self.source), str(output)]):
            with self.assertRaises(FileExistsError):
                generator.main()
        self.assertEqual(output.read_text(encoding='utf-8'), 'unchanged')


if __name__ == '__main__':
    unittest.main()
