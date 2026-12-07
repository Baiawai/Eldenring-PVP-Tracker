"""Exercise compact player cards using synthetic data and every UI language."""
import json
import unittest
from pathlib import Path

from application import tracker_overlay_window as overlay
from application.overlay_country_names import country_name


ROOT = Path(__file__).resolve().parents[1]
PACKS = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))


def scene(host, tracker, country='France'):
    return {
        'mode': '', 'event': '', 'player_count': 1,
        'labels': {'role_host': host, 'tracker_user': tracker},
        'cards': [{
            'id': '76561198000000001', 'name': 'Player', 'ping': 42,
            'country_code': 'FR', 'country_name': country,
            'role': 'host', 'lobby_host': True, 'tracker_member': True,
            'tags': [{'name': 'Rival', 'color': '#dc6a6a'},
                     {'name': 'Amis', 'color': '#3b8db7'},
                     {'name': 'Troisième catégorie', 'color': '#69c37b'}],
            'recent_results': ['victory', 'defeat', 'neutral'] * 3 + ['victory'],
        }],
    }


def options(**changes):
    values = {'show_mode': False, 'show_event': False, 'show_recent_results': True,
              'show_duration': False, 'show_ping_average': False, 'show_player_stats': False,
              'width_percent': 80, 'font_size': 15}
    values.update(changes)
    return overlay._scene_options(values)


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class CompactPlayerCardsTests(unittest.TestCase):
    def test_badges_and_country_history_share_space_without_widening(self):
        view = scene('Hôte', 'Utilisateur du tracker')
        view['cards'][0]['tags'] = view['cards'][0]['tags'][:1]
        plan = overlay._scene_plan(view, options(), (0, 0, 1920, 1080))
        card = plan['cards'][0][0]
        # Before compacting this same synthetic card occupied 161 px at this
        # width; ensure the result buys meaningful height without widening it.
        self.assertEqual(card[2] - card[0], 283)
        self.assertLess(card[3] - card[1], 150)
        labels = {value: rect for value, rect, _ in plan['entries']}
        self.assertIn('Hôte', labels)
        self.assertIn('Utilisateur du tracker', labels)
        self.assertIn('France', labels)
        self.assertEqual(len(plan['result_squares']), 10)
        flag, (_, flag_y) = plan['cards'][0][4]
        result_top = plan['result_squares'][0][0][1]
        self.assertLess(abs(result_top - flag_y), max(flag.height, 15))
        self.assertEqual(labels['Hôte'][1], labels['Utilisateur du tracker'][1])

    def test_localized_labels_flags_tags_and_results_fit_cards(self):
        languages = {'fra': {'steam_host_probable': 'Hôte', 'tracker_user_badge': 'Utilisateur du tracker'}}
        languages.update({code: pack['modern'] for code, pack in PACKS.items()})
        for language, translations in languages.items():
            for width in (320, 1920):
                with self.subTest(language=language, width=width):
                    host = translations['steam_host_probable']
                    tracker = translations['tracker_user_badge']
                    name = country_name('FR', language)
                    view = scene(host, tracker, name)
                    plan = overlay._scene_plan(view, options(font_size=15), (0, 0, width, 2000))
                    self.assertEqual(plan['visible_cards'], 1)
                    self.assertEqual(len(plan['result_squares']), 10)
                    card = plan['cards'][0][0]
                    self.assertIsNotNone(plan['cards'][0][4])
                    flag, (x, y) = plan['cards'][0][4]
                    flag_rect = (x, y, x + flag.width, y + flag.height)
                    expected_colors = {'victory': '#8dc9a0', 'defeat': '#d58b85', 'neutral': '#f0eee8'}
                    self.assertEqual([color for _, color in plan['result_squares']],
                                     [expected_colors[value] for value in reversed(view['cards'][0]['recent_results'])])
                    country_entries = [(value, rect) for value, rect, _ in plan['entries']
                                       if value == name or (value.endswith('…') and name.startswith(value[:-1]))]
                    self.assertEqual(len(country_entries), 1, (language, name, plan['entries']))
                    country_rect = country_entries[0][1]
                    self.assertTrue(all(not overlap(country_rect, rect) for rect, _ in plan['result_squares']), language)
                    self.assertTrue(all(not overlap(country_rect, rect) for rect, _ in plan['badges']), language)
                    for value in ('Player', '42 ms'):
                        for item, text_rect, _ in plan['entries']:
                            if item == value:
                                self.assertFalse(overlap(text_rect, flag_rect), (language, value, flag_rect))
                                self.assertTrue(all(not overlap(text_rect, rect) for rect, _ in plan['badges']), language)
                                self.assertTrue(all(not overlap(text_rect, rect) for rect, _ in plan['result_squares']), language)
                    shapes = [rect for rect, _ in plan['badges']] + [rect for rect, _ in plan['result_squares']] + [flag_rect]
                    for rect in shapes:
                        self.assertTrue(card[0] <= rect[0] <= rect[2] <= card[2], (language, rect, card))
                        self.assertTrue(card[1] <= rect[1] <= rect[3] <= card[3], (language, rect, card))
                    for index, rect in enumerate(shapes):
                        self.assertFalse(any(overlap(rect, other) for other in shapes[index + 1:]), (language, rect, shapes))
                    # The two confirmed labels are never silently lost even
                    # if a longer translation needs multiple badge rows.
                    gold = ''.join(value for value, _, color in plan['entries'] if color == '#d4af37')
                    normalized = lambda text: ''.join(text.split())
                    self.assertIn(normalized(host), normalized(gold))
                    self.assertIn(normalized(tracker), normalized(gold))
                    # Category overflow must be explicit, not silently lost.
                    values = [value for value, _, _ in plan['entries']]
                    tag_names = [tag['name'] for tag in view['cards'][0]['tags']]
                    self.assertTrue(any(value in tag_names or value.startswith('+') for value in values))

    def test_badges_and_country_history_keep_independent_switches(self):
        view = scene('Hôte', 'Utilisateur du tracker')
        for key, absent in (('show_role', 'Hôte'), ('show_tracker_user', 'Utilisateur du tracker'),
                            ('show_country', 'France')):
            with self.subTest(setting=key):
                plan = overlay._scene_plan(view, options(**{key: False}), (0, 0, 1920, 1080))
                values = [value for value, _, _ in plan['entries']]
                self.assertNotIn(absent, values)
                self.assertEqual(len(plan['result_squares']), 10)
                for other in {'Hôte', 'Utilisateur du tracker', 'France'} - {absent}:
                    self.assertIn(other, values)
                if key == 'show_country':
                    self.assertIsNone(plan['cards'][0][4])
        plan = overlay._scene_plan(view, options(show_recent_results=False), (0, 0, 1920, 1080))
        self.assertEqual(plan['result_squares'], [])
        self.assertIn('France', [value for value, _, _ in plan['entries']])
        no_tags = overlay._scene_plan(view, options(show_player_tags=False), (0, 0, 1920, 1080))
        self.assertEqual([color for _, color in no_tags['badges']], ['#d4af37', '#d4af37'])

    def test_long_country_and_large_font_do_not_overlap_at_narrow_width(self):
        view = scene('Hôte du monde reconnu', 'Utilisateur du tracker confirmé',
                     'Pays au nom particulièrement long qui ne tient pas sur une ligne')
        plan = overlay._scene_plan(view, options(font_size=24, avatar_size=96, width_percent=60),
                                   (0, 0, 360, 2400))
        self.assertEqual(plan['visible_cards'], 1)
        self.assertEqual(len(plan['result_squares']), 10)
        card = plan['cards'][0][0]
        flag, (x, y) = plan['cards'][0][4]
        flag_rect = (x, y, x + flag.width, y + flag.height)
        for rect, _ in plan['result_squares']:
            self.assertFalse(overlap(rect, flag_rect))
            self.assertTrue(card[0] <= rect[0] <= rect[2] <= card[2])
        values = [value for value, _, _ in plan['entries']]
        country = [value for value in values if value.startswith('Pays')]
        self.assertEqual(len(country), 1)
        self.assertTrue(country[0].endswith('…'))
        gold = ''.join(value for value, _, color in plan['entries'] if color == '#d4af37')
        normalized = lambda text: ''.join(text.split())
        self.assertIn(normalized('Hôte du monde reconnu'), normalized(gold))
        self.assertIn(normalized('Utilisateur du tracker confirmé'), normalized(gold))

    def test_badges_and_results_stay_inside_card_at_font_extremes(self):
        view = scene('Hôte du monde reconnu', 'Utilisateur du tracker confirmé',
                     'Pays au nom très long même sur des cartes de très petite taille')
        for width in (240, 320, 500):
            for font in (12, 32):
                with self.subTest(width=width, font=font):
                    plan = overlay._scene_plan(view, options(font_size=font, avatar_size=96, width_percent=60),
                                               (0, 0, width, 2400))
                    self.assertEqual(plan['visible_cards'], 1)
                    self.assertEqual(len(plan['result_squares']), 10)
                    card = plan['cards'][0][0]
                    flag, (x, y) = plan['cards'][0][4]
                    shapes = ([rect for rect, _ in plan['badges']] +
                              [rect for rect, _ in plan['result_squares']] +
                              [(x, y, x + flag.width, y + flag.height)])
                    for index, rect in enumerate(shapes):
                        self.assertTrue(card[0] <= rect[0] <= rect[2] <= card[2])
                        self.assertTrue(card[1] <= rect[1] <= rect[3] <= card[3])
                        self.assertFalse(any(overlap(rect, other) for other in shapes[index + 1:]))


if __name__ == '__main__':
    unittest.main()
