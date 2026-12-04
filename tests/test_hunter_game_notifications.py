"""Distinguish the game's hunter-rescue guide from a named arrival."""
import unittest
from unittest.mock import Mock

import numpy as np

from application import game_ocr
from application.locale_catalog import (classify, exact_hunter_notification, hunter_notification_templates,
                                        messages, tracker_notifications)
from tests.test_coinvader_sightings import load_sightings


class HunterGameNotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sightings = load_sightings()

    def test_exact_rescue_guide_is_not_a_named_hunter_in_any_game_language(self):
        for language, catalog in messages().items():
            with self.subTest(language=language):
                guide = catalog['2120200']
                events = classify(guide, language)
                self.assertEqual([event['event'] for event in events], ['hunter_assistance_enabled'])
                self.assertEqual(exact_hunter_notification([guide], language), guide)
                self.assertFalse(any('Chasseur ' in line for line in tracker_notifications(guide, language)))
                self.assertIsNone(game_ocr.ParticipantNotificationVerifier._identity(events))

    def test_exact_rescue_deactivation_never_creates_a_hunter_in_any_language(self):
        for language, catalog in messages().items():
            with self.subTest(language=language):
                notice = catalog['2120201']
                events = classify(notice, language)
                self.assertEqual([item['event'] for item in events], ['hunter_assistance_disabled'])
                self.assertEqual(exact_hunter_notification([notice], language, assistance_id='2120201'), notice)
                self.assertIsNone(exact_hunter_notification([notice], language))
                self.assertFalse(any('Chasseur ' in line for line in tracker_notifications(notice, language)))
                self.assertEqual(hunter_notification_templates([notice], language), {})

    def test_complete_deactivation_ocr_variants_are_recovered_conservatively(self):
        canonical = messages()['frafr']['2120201']
        for text in ('Les Chasseur s ne seron plus invoqués automatiquement.',
                     'Les Chasseurs ne seront plus invoque automatiquement'):
            with self.subTest(text=text):
                self.assertEqual([item['event'] for item in classify(text, 'frafr')],
                                 ['hunter_assistance_disabled'])
                self.assertEqual(exact_hunter_notification([text], 'frafr', assistance_id='2120201'), canonical)
        # A cropped phrase remains ambiguous and must not invent a setting.
        for text in ('Chasseur s ne seron plus invoqué.', 'Les Chasseur s ne seron plus invoqué.',
                     'Chasseur s ne seron plus invoqués automatiquement.',
                     'Chasseur s ne seront plus invoqués automatiquement invoqué.'):
            self.assertFalse(any(item['event'] == 'hunter_assistance_disabled' for item in classify(text, 'frafr')))
            self.assertIsNone(exact_hunter_notification([text], 'frafr', assistance_id='2120201'))
        self.assertIsNone(exact_hunter_notification([canonical], 'frafr', assistance_id='invalid'))
        self.assertIsNone(exact_hunter_notification([canonical], 'frafr', name='x', assistance_id='2120201'))

    def test_degraded_deactivation_inside_real_hunter_name_is_not_a_setting(self):
        name = 'Les Chasseur s ne seron plus invoqués automatiquement'
        notice = 'Chasseur ' + name + ' invoqué.'
        events = classify(notice, 'frafr')
        self.assertEqual([event['event'] for event in events], ['hunter_joined'])
        self.assertEqual(events[0]['values']['joinName'], name)
        self.assertIsNone(exact_hunter_notification([notice], 'frafr', assistance_id='2120201'))

    def test_deactivation_ocr_does_not_invent_a_hunter_name(self):
        samples = [
            'Les Chasseurs ne seront plus invoqués automatiquement.',
            'Les Chasseur s ne seron plus invoqués automatiquement.',
            'Les Chasseur s ne seron plus invoqué.',
            'Chasseur s ne seron plus invoqués automatiquement.',
        ]
        for text in samples:
            with self.subTest(text=text):
                events = classify(text, 'frafr')
                self.assertFalse(any(item['event'] == 'hunter_joined' for item in events), events)
                self.assertEqual(hunter_notification_templates([text], 'frafr'), {})
                self.assertFalse(self.sightings.parse_sightings(text, 'Defense', True, in_combat=True))
                self.assertFalse(any('Chasseur ' in line for line in tracker_notifications(text, 'frafr')))

    def test_genuine_hunter_survives_next_to_deactivation_and_short_name(self):
        notice = messages()['frafr']['2120201']
        for name in ('9527', 's'):
            individual = f'Chasseur {name} invoqué.'
            for text in (notice + '\n' + individual, individual + '\n' + notice,
                         notice + ' ' + individual, individual + ' ' + notice):
                with self.subTest(name=name, text=text):
                    events = [item for item in classify(text, 'frafr') if item['event'] == 'hunter_joined']
                    self.assertEqual([item['values']['joinName'] for item in events], [name])
                    self.assertEqual(exact_hunter_notification([text], 'frafr', name=name), individual)
                    sightings = self.sightings.parse_sightings(text, 'Defense', True, in_combat=True)
                    self.assertEqual([item['name'] for item in sightings if item['role'] == 'hunter'], [name])

    def test_deactivation_words_inside_a_real_hunter_name_are_not_a_guide(self):
        for language, catalog in messages().items():
            name = catalog['2120201'].rstrip('.。!！') + 'X'
            notice = catalog['2600304'].replace('<?joinName?>', name)
            with self.subTest(language=language):
                events = classify(notice, language)
                self.assertEqual([item['event'] for item in events], ['hunter_joined'])
                self.assertEqual(events[0]['values']['joinName'], name)

    def test_deactivation_and_named_arrival_stay_distinct_in_every_language(self):
        for language, catalog in messages().items():
            guide = catalog['2120201']
            notice = catalog['2600304'].replace('<?joinName?>', '9527')
            for separator in (' ', '\n'):
                for text in (guide + separator + notice, notice + separator + guide):
                    with self.subTest(language=language, separator=separator, text=text):
                        events = classify(text, language)
                        names = [item['values'].get('joinName') for item in events if item['event'] == 'hunter_joined']
                        self.assertEqual(names, ['9527'])
                        self.assertEqual(sum(item['event'] == 'hunter_assistance_disabled' for item in events), 1)

    def test_ocr_split_plural_and_cropped_guide_never_create_a_hunter(self):
        samples = [
            "Des Chasseur s d'autres mondes seront automatiquement invoqué\npour vous secourir en cas d'invasion.",
            "Chasseur s d'autres mondes seront automatiquement invoqué",
            "Chasseurs d'autres mondes seront automatiquement invoqués",
        ]
        for text in samples:
            with self.subTest(text=text):
                events = classify(text, 'frafr')
                self.assertFalse(any(item['event'] == 'hunter_joined' for item in events), events)
                self.assertIsNone(exact_hunter_notification([text], 'frafr'))
                self.assertFalse(self.sightings.parse_sightings(text, 'Defense', True, in_combat=True))
                verifier = game_ocr.ParticipantNotificationVerifier(clock=lambda: 1.0)
                reader = Mock(return_value=text)
                self.assertIsNone(verifier.confirm(events, 'frafr', np.zeros((20, 20), dtype=np.uint8),
                                                   reader, primary_text=text))
                reader.assert_not_called()

    def test_cropped_original_first_line_never_creates_a_hunter_in_any_language(self):
        for language, catalog in messages().items():
            with self.subTest(language=language):
                first = catalog['2120200'].split('\n', 1)[0]
                self.assertFalse(any(item['event'] == 'hunter_joined' for item in classify(first, language)))

    def test_distinct_named_arrival_survives_alongside_the_guide(self):
        guide = messages()['frafr']['2120200']
        individual = 'Chasseur Automatiquement invoqué.'
        text = guide + '\n' + individual
        events = classify(text, 'frafr')
        self.assertIn({'event': 'hunter_joined', 'values': {'joinName': 'Automatiquement'}}, events)
        self.assertEqual(exact_hunter_notification([text], 'frafr', name='Automatiquement'), individual)
        sightings = self.sightings.parse_sightings(text, 'Defense', True, in_combat=True)
        self.assertEqual([item['name'] for item in sightings if item['role'] == 'hunter'], ['Automatiquement'])

    def test_long_guide_letters_inside_a_real_name_do_not_truncate_it(self):
        name = 'MonPseudoAvecChasseursDautresMondesSerontAutomatiquementX'
        text = f'Chasseur {name} invoqué.'
        sightings = self.sightings.parse_sightings(text, 'Defense', True, in_combat=True)
        self.assertEqual([item['name'] for item in sightings if item['role'] == 'hunter'], [name])
        self.assertEqual(exact_hunter_notification([text], 'frafr', name=name), text)

    def test_two_distinct_real_hunter_notices_keep_their_own_names(self):
        one = 'Chasseur Alpha invoqué.'
        two = 'Chasseur Beta invoqué.'
        text = one + '\n' + two
        sightings = self.sightings.parse_sightings(text, 'Defense', True, in_combat=True)
        self.assertEqual([item['name'] for item in sightings if item['role'] == 'hunter'], ['Alpha', 'Beta'])
        for name, expected in (('Alpha', one), ('Beta', two)):
            self.assertEqual(exact_hunter_notification([text], 'frafr', name=name), expected)

    def test_two_invocations_on_one_line_preserve_dots_inside_names(self):
        one = 'Invocation du Chasseur Alpha.The One.'
        two = 'Invocation du Chasseur Beta.Two.'
        text = one + ' ' + two
        sightings = self.sightings.parse_sightings(text, 'Defense', True, in_combat=True)
        names = [item['name'] for item in sightings if item['role'] == 'hunter']
        self.assertEqual(names, ['Alpha.The One', 'Beta.Two'])
        for name, expected in (('Alpha.The One', one), ('Beta.Two', two)):
            self.assertEqual(exact_hunter_notification([text], 'frafr', name=name), expected)

    def test_exact_hunter_template_and_game_language_not_adapter(self):
        cases = [('frafr', '2600304', 'Alice'), ('frafr', '2602354', '<b>Alice</b>'),
                 ('engus', '2600304', 'Alice'), ('jpnjp', '2602354', 'Alice')]
        for language, ident, name in cases:
            with self.subTest(language=language, ident=ident):
                exact = messages()[language][ident].replace('<?joinName?>', name)
                self.assertEqual(exact_hunter_notification([exact], language, name=name), exact)
                self.assertIsNone(exact_hunter_notification([exact], language, name='Different'))

    def test_ambiguous_distinct_variants_do_not_invent_a_template(self):
        one = messages()['frafr']['2600304'].replace('<?joinName?>', 'Alice')
        two = messages()['frafr']['2602354'].replace('<?joinName?>', 'Alice')
        self.assertIsNone(exact_hunter_notification([one, two], 'frafr', name='Alice'))

    def test_exact_template_follows_the_matching_candidate_across_two_frames(self):
        tracker = self.sightings.SightingTracker()
        first = 'Chasseur Alpha invoqué.'
        second = 'Chasseur Alpha a rejoint votre monde.'
        tracker.stage_hunter_templates(hunter_notification_templates([first], 'frafr'), ('frafr', 'world-a'))
        self.assertEqual(tracker.observe(first, None, 'Defense', True, now=1), [])
        tracker.stage_hunter_templates({}, ('frafr', 'world-a'))
        result = tracker.observe(second, None, 'Defense', True, now=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['name'], 'Alpha')
        self.assertEqual(result[0]['_hunter_game_template'].replace('<?joinName?>', 'Alpha'), first)

    def test_pending_template_does_not_cross_time_or_world(self):
        first = 'Chasseur Alpha invoqué.'
        second = 'Chasseur Alpha a rejoint votre monde.'
        for context, now in ((('frafr', 'world-a'), 17), (('frafr', 'world-b'), 2)):
            with self.subTest(context=context, now=now):
                tracker = self.sightings.SightingTracker()
                tracker.stage_hunter_templates(hunter_notification_templates([first], 'frafr'), ('frafr', 'world-a'))
                tracker.observe(first, None, 'Defense', True, now=1)
                tracker.stage_hunter_templates({}, context)
                self.assertEqual(tracker.observe(second, None, 'Defense', True, now=now), [])

    def test_conflicting_templates_and_other_names_are_not_reused(self):
        one = 'Chasseur Alpha invoqué.'
        two = 'Invocation du Chasseur Alpha.'
        tracker = self.sightings.SightingTracker()
        tracker.stage_hunter_templates(hunter_notification_templates([one], 'frafr'), ('frafr', 'world'))
        tracker.observe(one, None, 'Defense', True, now=1)
        tracker.stage_hunter_templates(hunter_notification_templates([two], 'frafr'), ('frafr', 'world'))
        result = tracker.observe(two, None, 'Defense', True, now=2)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]['_hunter_game_ambiguous'])
        self.assertIsNone(result[0]['_hunter_game_template'])
        other = self.sightings.SightingTracker()
        other.stage_hunter_templates(hunter_notification_templates([one], 'frafr'), ('frafr', 'world'))
        other.observe(one, None, 'Defense', True, now=1)
        other.stage_hunter_templates({}, ('frafr', 'world'))
        self.assertEqual(other.observe('Chasseur Beta a rejoint votre monde.', None,
                                       'Defense', True, now=2), [])


if __name__ == '__main__':
    unittest.main()
