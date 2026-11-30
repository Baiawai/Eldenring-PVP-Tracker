"""The catalog must never manufacture a name for an unknown equipment ID."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from application import weapon_names


class WeaponNameTests(unittest.TestCase):
    def test_tarnished_pack_known_items_and_upgrade(self):
        self.assertEqual(weapon_names.names(67530000), {'eng': 'Idus Sword', 'fra': "Épée d'Idus", 'chi': '伊德斯剑'})
        self.assertEqual(weapon_names.names(67530005), {'eng': 'Idus Sword +5', 'fra': "Épée d'Idus +5", 'chi': '伊德斯剑 +5'})
        self.assertEqual(weapon_names.names(8530000), {'eng': 'Hefty Scimitar'})
        self.assertEqual(weapon_names.names(67530105), {'eng': 'Heavy Idus Sword +5', 'chi': '厚重伊德斯剑 +5'})
        self.assertEqual(weapon_names.names(67531225), {'eng': 'Occult Idus Sword +25', 'chi': '神秘伊德斯剑 +25'})
        self.assertEqual(weapon_names.names(67531300), {})

    def test_each_verified_idus_affinity_has_exact_english_name(self):
        expected = ('Heavy', 'Keen', 'Quality', 'Fire', 'Flame Art', 'Lightning',
                    'Sacred', 'Magic', 'Cold', 'Poison', 'Blood', 'Occult')
        for index, prefix in enumerate(expected, 1):
            with self.subTest(affinity=index):
                labels = weapon_names.names(67530000 + 100 * index)
                self.assertEqual(labels['eng'], prefix + ' Idus Sword')
                # Without a verified French name the UI uses English.
                self.assertNotIn('fra', labels)

    def test_existing_catalog_covers_different_equipment_categories(self):
        for item_id, expected in ((40000000, 'Shortbow'), (43020000, 'Light Crossbow'),
                                  (30010000, "Perfumer's Shield"), (24000000, 'Torch'),
                                  (34000000, 'Finger Seal'), (50000000, 'Arrow')):
            with self.subTest(item_id=item_id):
                self.assertEqual(weapon_names.names(item_id)['eng'], expected)

    def test_known_affinity_and_reinforcement_in_two_languages(self):
        found = weapon_names.names(6011125)
        self.assertEqual(found['fra'], 'Aiguille sanctechair sanguine +25')
        self.assertEqual(found['eng'], 'Blood Godskin Stitcher +25')
        self.assertGreaterEqual(len(found), 10)

    def test_exact_entry_takes_precedence(self):
        fake = {'eng': {'6011100': 'Blood weapon', '6011105': 'Special entry'},
                'fra': {'6011100': 'Arme sanguine', '6011105': 'Entrée spéciale'}}
        with patch.object(weapon_names, '_catalog', return_value=fake):
            self.assertEqual(weapon_names.names(6011105), {'eng': 'Special entry', 'fra': 'Entrée spéciale'})
            self.assertEqual(weapon_names.names(6011106), {'eng': 'Blood weapon +6', 'fra': 'Arme sanguine +6'})

    def test_unknown_affinity_is_not_guessed_from_base(self):
        fake = {'eng': {'6010000': 'Weapon'}, 'fra': {'6010000': 'Arme'}}
        with patch.object(weapon_names, '_catalog', return_value=fake):
            self.assertEqual(weapon_names.names(6011125), {})
            self.assertEqual(weapon_names.names(6010050), {})
            self.assertEqual(weapon_names.names(6010025), {'eng': 'Weapon +25', 'fra': 'Arme +25'})

    def test_missing_translation_and_non_game_sentinels_are_omitted(self):
        fake = {'eng': {'1110000': 'Weapon'}, 'fra': {'1110000': '[ERROR]weapon'},
                'deu': {'1110000': '%null%'}, 'ita': {}}
        with patch.object(weapon_names, '_catalog', return_value=fake):
            self.assertEqual(weapon_names.names(1110000), {'eng': 'Weapon'})

    def test_invalid_ids_do_not_resolve(self):
        for value in (None, True, False, -1, 0, 100_000_000, 4294967295, '6011125', 6011125.0):
            with self.subTest(value=value):
                self.assertEqual(weapon_names.names(value), {})

    def test_empty_catalog_or_missing_english_is_safe(self):
        for value in ({}, {'fra': {'6011100': 'Arme'}}, {'eng': {'6011100': '[ERROR]'}}):
            with self.subTest(value=value), patch.object(weapon_names, '_catalog', return_value=value):
                self.assertEqual(weapon_names.names(6011125), {})

    def test_unavailable_or_corrupt_file_cannot_interrupt_tracking(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'missing.json'
            with patch.object(weapon_names, 'CATALOG', path):
                try:
                    weapon_names._catalog.cache_clear()
                    self.assertEqual(weapon_names.names(6011125), {})
                    path.write_text('{ broken json', encoding='utf-8')
                    weapon_names._catalog.cache_clear()
                    self.assertEqual(weapon_names.names(6011125), {})
                finally:
                    weapon_names._catalog.cache_clear()


if __name__ == '__main__':
    unittest.main()
