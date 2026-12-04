import unittest

from application.locale_catalog import inventory_limit_notifications, messages


class InventoryLimitCatalogTests(unittest.TestCase):
    def test_complete_native_notices_in_each_game_language(self):
        for language, catalog in messages().items():
            for identifier in ('dialogue:334510', 'dialogue:334511', 'dialogue:334520'):
                with self.subTest(language=language, identifier=identifier):
                    text = catalog[identifier].replace('<?itemName?>', 'Arc runique')
                    expected_item = None if identifier.endswith('334520') else 'Arc runique'
                    self.assertEqual(inventory_limit_notifications(text, language), [
                        {'id': identifier, 'item': expected_item},
                    ])

    def test_incomplete_or_unrelated_french_text_cannot_assert_a_full_inventory(self):
        for text in (
            "Impossible d'acquérir Arc runique.",
            "Impossible d'acquérir Arc runique. La connexion a été interrompue.",
            "La quantité obtenue dépasserait la limite d'inventaire et de stockage.",
        ):
            with self.subTest(text=text):
                self.assertEqual(inventory_limit_notifications(text, 'frafr'), [])

    def test_mild_french_ocr_punctuation_and_accent_errors(self):
        text = ("Impossible dacquerir Arc runique en totalite\n"
                "La quantite obtenue depasserait la limite dinventaire et de stockage")
        self.assertEqual(inventory_limit_notifications(text, 'frafr'), [
            {'id': 'dialogue:334511', 'item': 'Arc runique'},
        ])

    def test_multiple_notices_are_preserved_in_order_in_each_language(self):
        for language, catalog in messages().items():
            for identifier in ('dialogue:334510', 'dialogue:334511', 'dialogue:334520'):
                with self.subTest(language=language, identifier=identifier):
                    template = catalog[identifier]
                    first = template.replace('<?itemName?>', 'Premier')
                    second = template.replace('<?itemName?>', 'Second')
                    expected = [
                        {'id': identifier, 'item': None if identifier.endswith('334520') else name}
                        for name in ('Premier', 'Second')
                    ]
                    self.assertEqual(inventory_limit_notifications(first + '\n' + second, language), expected)

    def test_specific_partial_and_unnamed_notices_win_over_overlapping_generic(self):
        for language, catalog in messages().items():
            with self.subTest(language=language):
                partial = catalog['dialogue:334511'].replace('<?itemName?>', 'Premier')
                unnamed = catalog['dialogue:334520']
                full = catalog['dialogue:334510'].replace('<?itemName?>', 'Second')
                self.assertEqual(inventory_limit_notifications('\n'.join((partial, unnamed, full)), language), [
                    {'id': 'dialogue:334511', 'item': 'Premier'},
                    {'id': 'dialogue:334520', 'item': None},
                    {'id': 'dialogue:334510', 'item': 'Second'},
                ])

    def test_final_combining_marks_remain_part_of_item_name(self):
        for language, catalog in messages().items():
            for identifier in ('dialogue:334510', 'dialogue:334511'):
                for name in ('Cafe\u0301', 'Rune\u0301\u0323', 'Rune\ufe0f'):
                    with self.subTest(language=language, identifier=identifier, name=name):
                        text = catalog[identifier].replace('<?itemName?>', name)
                        self.assertEqual(inventory_limit_notifications(text, language), [
                            {'id': identifier, 'item': name},
                        ])


if __name__ == '__main__':
    unittest.main()
