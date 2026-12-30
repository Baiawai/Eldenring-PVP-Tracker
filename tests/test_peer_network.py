import unittest

from application import tracker_overlay_data as data, tracker_overlay_scene as scene, tracker_overlay_window as overlay
from application.steam_peer_enrichment import PeerCache


SID = '76561198000000001'


class PeerNetworkTests(unittest.TestCase):
    def setUp(self):
        self.cache = PeerCache()

    def report(self, now, ping, **values):
        peers = self.cache.update([dict(values, id=SID, ping=ping)], now)
        for key in ('network', 'ping_sample', 'remote_quality'):
            self.assertNotIn(key, peers[0])
        return self.cache.display_peers(peers, now)[0]['network']

    def test_unknown_warmup_and_fresh_identical_etw_readings(self):
        self.assertEqual(self.report(0, None, quality=-1, remote_quality=True),
                         dict(risk=None, stability=None, samples=0, spikes=None, delivery=None))
        for i in range(1, 5):
            result = self.report(i, 45, ping_sample=i)
            self.assertEqual(result['samples'], i)
            self.assertIsNone(result['risk'])
        for i in range(5, 9):
            self.assertEqual(self.report(i, 45, ping_sample=4)['samples'], 4)
        self.assertEqual(self.report(9, 45, ping_sample=5),
                         dict(risk=0, stability=0, spikes=0, samples=5, delivery=None))
        self.assertEqual(self.report(19, 45, ping_sample=5)['samples'], 0)
        self.assertEqual(self.report(20, 45, ping_sample=6)['samples'], 1)

    def test_sources_reset_and_reconnecting_cannot_inherit_an_estimate(self):
        for i in range(5):
            self.report(i, 187)
        self.assertEqual(self.report(5, 187)['risk'], 3)
        self.assertEqual(self.report(6, 40, ping_sample=32767)['samples'], 1)
        self.assertEqual(self.report(7, 40, ping_sample=1)['samples'], 1)
        self.assertEqual(self.report(8, 40)['samples'], 1)
        self.cache.update([], now=9)
        self.assertEqual(self.report(10, 40)['samples'], 1)
        self.assertEqual(self.report(11, float('nan'))['samples'], 0)

    def test_independent_players_and_display_refreshes(self):
        other = '76561198000000002'
        for i in range(6):
            peers = self.cache.update([dict(id=SID, ping=45), dict(id=other, ping=210, quality=.98)], i)
        for _ in range(20):
            results = [p['network'] for p in self.cache.display_peers(peers, 6)]
            self.assertEqual([r['risk'] for r in results], [0, 3])
            self.assertEqual([r['samples'] for r in results], [6, 6])
        stale = self.cache.display_peers(peers, 15)[1]['network']
        self.assertIsNone(stale['risk'])
        self.assertIsNone(stale['delivery'])

    def test_thresholds_and_delivery_in_both_directions(self):
        for key, levels in [('ping', (79, 80, 130, 180)), ('jitter', (9, 10, 25, 50)),
                            ('quality', (.99, .97000002, .94, .939))]:
            for expected, value in enumerate(levels):
                with self.subTest(key=key, value=value):
                    self.cache = PeerCache()
                    for i in range(5):
                        result = self.report(i, **dict({'ping': 40}, **{key: value}))
                    self.assertEqual(result['risk'], expected)
                    self.assertEqual(result['stability'], expected if key == 'jitter' else 0)
        self.assertEqual(self.report(5, 42, quality=.999, remote_quality=.935)['delivery'], 93.5)
        self.assertEqual(self.report(6, 42, quality=0, remote_quality=1)['delivery'], 0)
        self.assertEqual(self.report(7, 42, quality=-1, remote_quality=.98)['delivery'], 98)
        self.assertIsNone(self.report(8, 42, quality=1.1, remote_quality=float('nan'))['delivery'])

    def test_rolling_spikes_and_confirmed_recovery(self):
        for i in range(10):
            result = self.report(i, 40)
        self.assertEqual(result['risk'], 0)
        self.assertEqual(self.report(10, 99)['spikes'], 0)
        self.assertEqual(self.report(11, 100)['spikes'], 1)
        self.assertEqual(self.report(12, 100)['spikes'], 2)
        result = self.report(13, 100)
        self.assertEqual((result['spikes'], result['samples'], result['risk']), (3, 10, 3))
        for i in range(14, 25):
            result = self.report(i, 40)
        self.assertEqual((result['spikes'], result['risk']), (0, 0))
        self.assertEqual(self.report(25, 40, quality=.80)['risk'], 3)
        self.assertEqual(self.report(26, 40, quality=1)['risk'], 3)
        self.assertEqual(self.report(27, 40, quality=1)['risk'], 0)

    def test_overlay_labels_and_independent_controls(self):
        snapshot = {'status': 'active', 'peers': [dict(id=SID, name='Test', network=dict(
            risk=1, stability=1, samples=10, spikes=1, delivery=98.5, ignored='private'))]}
        cards = scene.cards(snapshot, {})
        self.assertNotIn('ignored', cards[0]['network'])
        expected = {'show_latency_risk': 'Risque de latence · Modéré',
                    'show_stability': 'Stabilité · Variable', 'show_ping_spikes': 'Pics de latence · 1/10',
                    'show_packet_delivery': 'Paquets reçus dans l’ordre · 98,5 %'}
        view = data.build_snapshot(language='fra')
        view['cards'] = cards
        for key in [None, *expected]:
            settings = {'show_event': False, 'show_avatars': False, 'width_percent': 100}
            if key:
                settings[key] = False
            plan = overlay._scene_plan(view, overlay._scene_options(settings), (0, 0, 1920, 1080))
            texts = [e[0] for e in plan['entries']]
            for name, value in expected.items():
                self.assertEqual(value in texts, name != key, texts)
            self.assertEqual(len(plan['quality_indicators']), int(key != 'show_latency_risk'))

    def test_network_labels_exist_in_every_language_and_fit_narrow_cards(self):
        for language in ['fra', *data._packs()]:
            with self.subTest(language=language):
                view = data.build_snapshot(language=language)
                view['cards'] = [dict(id=SID, name='Test', network=dict(
                    risk=3, stability=3, samples=10, spikes=2, delivery=99.5))]
                settings = overlay._scene_options({'show_event': False, 'show_avatars': False})
                plan = overlay._scene_plan(view, settings, (0, 0, 260, 1080))
                self.assertEqual(plan['quality_indicators'][0][2], '#ee7777')
                self.assertTrue(all(view['labels'][k] for k in data._FRENCH if k.startswith('network_')))

    def test_three_short_french_cards_fit_a_720p_window(self):
        labels = data.build_snapshot(language='fra')['labels']
        network = dict(risk=1, stability=0, samples=10, spikes=0, delivery=98.6)
        view = dict(labels=labels, mode='Invasion', event='Test', cards=[
            dict(name='Joueur ' + str(i), country_name='France', country_code='FR', ping=40,
                 duration='00:16:39', network=network) for i in range(3)])
        options = overlay._scene_options(dict(width_percent=80, font_size=15))
        plan = overlay._scene_plan(view, options, (0, 0, 1280, 720))
        self.assertEqual(plan['visible_cards'], 3)
        self.assertEqual(len(plan['quality_indicators']), 3)
        for value, (left, top, right, bottom), _ in plan['entries']:
            self.assertLessEqual(overlay._measure_text(value, 15), right - left, value)
            self.assertLessEqual(bottom, plan['bounds'][3])
