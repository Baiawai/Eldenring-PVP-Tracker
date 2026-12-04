import unittest
from threading import Event, Thread

from application import tracker_overlay_event as event


class TrackerOverlayEventTests(unittest.TestCase):
    def setUp(self):
        event.clear()

    def tearDown(self):
        event.clear()

    def test_removes_internal_markup_decodes_entities_and_does_not_consume(self):
        event.publish_html('<!--search-update--><span data-opponent="hidden">Victoire contre &lt;Joueur&gt;&#44; ami</span><br> Time: 42 s')
        self.assertEqual(event.latest(), 'Victoire contre <Joueur>, ami\nTime: 42 s')
        self.assertEqual(event.latest(), 'Victoire contre <Joueur>, ami\nTime: 42 s')

    def test_empty_events_do_not_erase_previous_event_and_clear_does(self):
        event.publish_html('Joueur détecté')
        event.publish_html('<!--internal-->')
        self.assertEqual(event.latest(), 'Joueur détecté')
        event.clear()
        self.assertEqual(event.latest(), '')

    def test_complete_long_event_preserves_separate_lines(self):
        long_name = 'Joueur' * 100
        event.publish_html('Victoire contre ' + long_name + '<br>Durée de votre duel : 42 s')
        self.assertEqual(event.latest(), 'Victoire contre ' + long_name + '\nDurée de votre duel : 42 s')

    def test_kind_is_preserved_without_consuming_event(self):
        for kind in ('victory', 'defeat', 'draw', 'unexpected', 'default'):
            with self.subTest(kind=kind):
                event.publish_html('Message<br>Deuxième ligne', kind=kind)
                self.assertEqual(event.snapshot(), {'text': 'Message\nDeuxième ligne', 'kind': kind})
                self.assertEqual(event.snapshot(), {'text': 'Message\nDeuxième ligne', 'kind': kind})

    def test_empty_event_does_not_replace_kind_and_unknown_kind_is_safe(self):
        event.publish_html('Victoire', kind='victory')
        event.publish_html('<!--ignored-->', kind='defeat')
        self.assertEqual(event.snapshot(), {'text': 'Victoire', 'kind': 'victory'})
        event.publish_html('Message', kind='unsupported')
        self.assertEqual(event.snapshot(), {'text': 'Message', 'kind': 'default'})
        event.clear()
        self.assertEqual(event.snapshot(), {'text': '', 'kind': 'default'})

    def test_translation_retains_multiline_text_and_kind(self):
        event.publish_html('Victoire<br>Durée : 42 s', language='fra', kind='victory',
                           renderer=lambda language: 'Victory<br>Duration: 42 s')
        self.assertEqual(event.snapshot('eng'), {'text': 'Victory\nDuration: 42 s', 'kind': 'victory'})
        self.assertEqual(event.snapshot('fra'), {'text': 'Victoire\nDurée : 42 s', 'kind': 'victory'})

    def test_named_opponent_stays_with_the_matching_snapshot_and_is_cleared(self):
        event.publish_html('Victoire contre A &amp; B !', language='fra', kind='victory',
                           opponent='A & B', renderer=lambda language: 'Victory against A &amp; B!')
        self.assertEqual(event.snapshot('eng'), {'text': 'Victory against A & B!', 'kind': 'victory', 'opponent': 'A & B'})
        event.publish_html('Une autre notification', kind='default')
        self.assertNotIn('opponent', event.snapshot())
        event.publish_html('Nouvelle victoire', kind='victory', opponent='Joueur')
        event.clear()
        self.assertNotIn('opponent', event.snapshot())

    def test_concurrent_publish_keeps_snapshot_text_and_kind_together(self):
        translating, proceed = Event(), Event()
        def translate(_language):
            translating.set()
            self.assertTrue(proceed.wait(2))
            return 'Victory against Old Name!<br>Duration: 42 s'
        event.publish_html('Victoire contre Old Name !<br>Durée : 42 s', language='fra', kind='victory',
                           opponent='Old Name', renderer=translate)
        result = []
        reader = Thread(target=lambda: result.append(event.snapshot('eng')))
        reader.start()
        try:
            self.assertTrue(translating.wait(2))
            event.publish_html('Défaite contre New Name.', language='fra', kind='defeat', opponent='New Name')
        finally:
            proceed.set()
            reader.join(3)
        self.assertFalse(reader.is_alive())
        self.assertEqual(result, [{'text': 'Victory against Old Name!\nDuration: 42 s', 'kind': 'victory',
                                   'opponent': 'Old Name'}])
        self.assertEqual(event.snapshot()['kind'], 'defeat')
        self.assertEqual(event.snapshot()['opponent'], 'New Name')

    def test_language_change_retranslates_the_last_event_without_consuming_it(self):
        event.publish_html('Arrivée : &lt;Joueur&gt;', language='fra',
                           renderer=lambda language: 'Arrival : &lt;Joueur&gt;' if language == 'eng' else 'Ankunft')
        self.assertEqual(event.latest(), 'Arrivée : <Joueur>')
        self.assertEqual(event.latest('fra'), 'Arrivée : <Joueur>')
        self.assertEqual(event.latest('eng'), 'Arrival : <Joueur>')
        self.assertEqual(event.latest('deu'), 'Ankunft')
        self.assertEqual(event.latest('fra'), 'Arrivée : <Joueur>')
        event.publish_html('Nouvel événement')
        self.assertEqual(event.latest('eng'), 'Nouvel événement')

    def test_translation_failure_keeps_the_last_event_available(self):
        def fail(_language):
            raise RuntimeError('synthetic error')
        event.publish_html('Événement', language='fra', renderer=fail)
        with self.assertLogs('application.tracker_overlay_event', level='ERROR'):
            self.assertEqual(event.latest('eng'), 'Événement')

    def test_inventory_warning_tracks_translated_paragraphs_and_does_not_leak(self):
        event.publish_html('Impossible d’acquérir Arc runique.<br><span class="other inventory-warning">Retirez &amp; libérez <b>de la place</b>.</span>',
                           language='fra', renderer=lambda _: 'Cannot acquire item.<br>Inventory full.<br><span class="inventory-warning">Free some space.</span>')
        self.assertEqual(event.snapshot(), {'text': 'Impossible d’acquérir Arc runique.\nRetirez & libérez de la place.',
                                            'kind': 'default', 'warning_lines': (1,)})
        self.assertEqual(event.snapshot('eng'), {'text': 'Cannot acquire item.\nInventory full.\nFree some space.',
                                                'kind': 'default', 'warning_lines': (2,)})
        event.publish_html('Normal<br><span class="inventory-warning-other">Normal aussi</span>')
        self.assertNotIn('warning_lines', event.snapshot())
        event.publish_html('Texte normal <span class="inventory-warning">conseil sur la même ligne</span>')
        self.assertNotIn('warning_lines', event.snapshot())
        event.clear()
        self.assertNotIn('warning_lines', event.snapshot())

    def test_failed_inventory_warning_translation_keeps_its_original_marker(self):
        def fail(_):
            raise RuntimeError('synthetic error')
        event.publish_html('Objet<br><span class="inventory-warning">Retirez-le</span>', language='fra', renderer=fail)
        with self.assertLogs('application.tracker_overlay_event', level='ERROR'):
            self.assertEqual(event.snapshot('eng'), {'text': 'Objet\nRetirez-le', 'kind': 'default', 'warning_lines': (1,)})

    def test_inventory_warning_is_structured_in_every_interface_language(self):
        from test_counter_localization import load_localization
        _, localization = load_localization()
        source = ('Impossible d’acquérir Arc runique.<br><span class="inventory-warning">'
                  'Pensez à retirer une partie de cet objet de votre inventaire ou de votre stockage pour ne pas gêner la détection.</span>')
        event.publish_html(source, language='fra', renderer=lambda language: localization.localize_counter(source, language))
        for language in localization.packs():
            with self.subTest(language=language):
                snapshot = event.snapshot(language)
                lines = snapshot['text'].splitlines()
                self.assertGreaterEqual(len(lines), 2)
                self.assertEqual(snapshot['warning_lines'], (len(lines) - 1,))


if __name__ == '__main__':
    unittest.main()
