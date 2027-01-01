"""History pages stay bounded, ordered and stable while events arrive."""
import importlib.util
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from flask import Flask


class HistoryPaginationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(Path(self.directory.name) / 'history.sqlite')
        app = Flask(__name__)
        fake_main = types.ModuleType('__main__')
        fake_main.app = app
        fake_init = types.ModuleType('application.init')
        fake_init.database_capture = self.path
        fake_init.database_user = str(Path(self.directory.name) / 'user.sqlite')
        fake_secur = types.ModuleType('application.secur')
        fake_secur.encrypt_value = lambda value: str(value).encode()
        fake_secur.decrypt_value = lambda value: value if isinstance(value, bytes) else value.encode()
        fake_geo = types.ModuleType('application.geoip_country')
        fake_geo.country_code = lambda value: None
        with patch.dict(sys.modules, {'__main__': fake_main, 'application.init': fake_init,
                                      'application.secur': fake_secur, 'application.geoip_country': fake_geo}):
            spec = importlib.util.spec_from_file_location('_test_history_pagination', Path(__file__).resolve().parents[1] / 'application' / 'detection_history.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        module._connect = lambda: sqlite3.connect(self.path)
        self.history = module
        scope = patch('application.character_data_scope.view_character', return_value=None)
        scope.start()
        self.addCleanup(scope.stop)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE detection_history(id INTEGER PRIMARY KEY, recorded_at TEXT, mode TEXT, message BLOB, kind TEXT, metadata BLOB, character_id TEXT)')
            db.executemany('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, NULL, NULL)', [
                (i, '2026-01-01 12:00:00', 'Arena' if i % 2 else 'Defense', str(i).encode(),
                 'steam_suppressed' if i == 74 else 'detection') for i in range(1, 77)])
        self.client = app.test_client()

    def test_summary_is_global_but_only_the_first_page_is_decrypted(self):
        with patch.object(self.history, 'decrypt_value', wraps=self.history.decrypt_value) as decrypt:
            data = self.client.get('/detection-history?summary=1').get_json()
        self.assertEqual(len(data['events']), 30)
        self.assertEqual(decrypt.call_count, 30)
        summary = data['summary']
        self.assertEqual(summary['total'], 75)
        self.assertEqual(summary['modes'], dict(Arena=38, Defense=37, Invasion=0, Unknown=0, System=0))
        self.assertEqual(summary['types'], dict(detection=75, steam=0, monitor=0))
        self.assertEqual(summary['activity']['bins'], [
            dict(id=76, total=75, counts=dict(Arena=38, Defense=37))])
        older = self.client.get('/detection-history?before=30&summary=1').get_json()
        self.assertEqual(older['summary'], summary)
        self.assertEqual(len(older['events']), 29)
        self.assertFalse(older['has_more'])
        self.assertNotIn('summary', self.client.get('/detection-history?before=30').get_json())
        self.assertEqual(self.client.get('/detection-history?summary=invalid').status_code, 400)

    def test_summary_spans_many_pages_and_preserves_a_direct_cursor_for_each_interval(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM detection_history')
            db.executemany('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, NULL, NULL)', [
                (i, f'2026-01-{i//100+1:02} 12:00:00', 'Arena', b'fight', 'detection') for i in range(1, 2001)])
        data = self.client.get('/detection-history?summary=1').get_json()
        summary = data['summary']
        self.assertEqual(summary['total'], 2000)
        bins = summary['activity']['bins']
        self.assertLessEqual(len(bins), 19)
        self.assertEqual(sum(b['total'] for b in bins), 2000)
        self.assertLess(bins[0]['id'], data['events'][-1]['id'])
        target = self.client.get('/detection-history', query_string={
            'before': bins[0]['id'] + 1, 'summary': 1}).get_json()
        self.assertEqual(target['events'][0]['id'], bins[0]['id'])
        self.assertEqual(target['summary'], summary)
        filtered = self.client.get('/detection-history?summary=1&from_date=2026-01-19&to_date=2026-01-19').get_json()
        self.assertEqual(filtered['summary']['total'], 100)
        self.assertEqual(filtered['summary']['activity']['bins'][0]['id'], 1899)
        empty = self.client.get('/detection-history?summary=1&mode=Invasion').get_json()
        self.assertEqual(empty['summary']['total'], 0)
        self.assertIsNone(empty['summary']['activity'])

    def test_pages_do_not_duplicate_or_skip_when_new_event_arrives(self):
        first = self.client.get('/detection-history').get_json()
        self.assertEqual(len(first['events']), 30)
        self.assertTrue(first['has_more'])
        self.assertEqual(first['events'][0]['id'], 76)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO detection_history VALUES(77, '2026-01-01 12:01:00', 'Arena', ?, 'detection', NULL, NULL)", (b'77',))
        second = self.client.get('/detection-history', query_string={'before': first['events'][-1]['id']}).get_json()
        third = self.client.get('/detection-history', query_string={'before': second['events'][-1]['id']}).get_json()
        self.assertEqual([len(second['events']), len(third['events'])], [30, 15])
        self.assertTrue(second['has_more'])
        self.assertFalse(third['has_more'])
        ids = [event['id'] for page in (first, second, third) for event in page['events']]
        self.assertEqual(ids, [i for i in range(76, 0, -1) if i != 74])

    def test_filters_and_invalid_cursors(self):
        first = self.client.get('/detection-history?mode=Defense').get_json()
        self.assertEqual(len(first['events']), 30)
        self.assertTrue(first['has_more'])
        self.assertTrue(all(event['mode'] == 'Defense' for event in first['events']))
        second = self.client.get('/detection-history', query_string={'mode': 'Defense', 'before': first['events'][-1]['id']}).get_json()
        self.assertEqual(len(second['events']), 7)
        self.assertFalse(second['has_more'])
        for query in ('before=-1', 'before=invalid', 'mode=invalid'):
            self.assertEqual(self.client.get('/detection-history?' + query).status_code, 400)


    def test_sparse_search_scans_all_batches_before_deciding_has_more(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM detection_history')
            db.executemany('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (i, '2026-01-01 12:00:00', 'Arena',
                 ('Rencontre recherchée' if i % 7 == 0 else 'Autre').encode('utf-8'),
                 'detection', None, None) for i in range(1, 351)])
        first = self.client.get('/detection-history', query_string={'q': 'RECHERCHÉE', 'summary': 1}).get_json()
        self.assertEqual(first['summary']['total'], 50)
        second = self.client.get('/detection-history', query_string={
            'q': 'RECHERCHÉE', 'before': first['events'][-1]['id']}).get_json()
        self.assertTrue(first['has_more'])
        self.assertFalse(second['has_more'])
        self.assertEqual([e['id'] for e in first['events'] + second['events']],
                         [i for i in range(350, 0, -1) if i % 7 == 0])

    def test_search_only_uses_allowed_fields_and_respects_character(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM detection_history')
            rows = [
                (1, 'owner-a', 'detection', 'Combat', {'opponent': 'Éowyn', 'secret': 'unique-secret'}),
                (2, 'owner-a', 'steam_encounter', 'Steam', {'name': 'Joueur CACHÉ', 'id': '7654321'}),
                (3, 'owner-b', 'detection', 'Combat privé', {'opponent': 'Éowyn'}),
            ]
            db.executemany('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, ?, ?)', [
                (ident, '2026-01-01 12:00:00', 'Arena', text.encode(), kind,
                 json.dumps(metadata, ensure_ascii=False).encode(), owner)
                for ident, owner, kind, text, metadata in rows])
        with patch('application.character_data_scope.view_character', return_value='owner-a'):
            for query, expected in [('éOWYN', [1]), ('caché', [2]),
                                    ('unique-secret', []), ('7654321', []), ('privé', [])]:
                result = self.client.get('/detection-history', query_string={'q': query, 'summary': 1}).get_json()
                self.assertEqual(result['summary']['total'], len(expected))
                self.assertEqual([e['id'] for e in result['events']], expected)

    def test_type_date_and_archive_filters_cover_legacy_events_and_owner(self):
        from application import history_archive_schema
        with closing(sqlite3.connect(self.path)) as db, db:
            history_archive_schema.ensure(db)
            db.executemany('''INSERT INTO history_archive_events
                (archive_id, original_id, recorded_at, mode, message, kind, metadata, character_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''', [
                    (1, 101, '2026-01-02 00:00:00', 'Arena', b'first', 'detection', None, 'owner-a'),
                    (1, 102, '2026-01-02 23:59:59', 'System', b'stop', 'monitor_stop', None, 'owner-a'),
                    (1, 103, '2026-01-03 00:00:00', 'Arena', b"Let's gooo !", 'detection', None, 'owner-a'),
                    (1, 104, '2026-01-02 12:00:00', 'Arena', b'steam', 'steam_encounter', None, 'owner-a'),
                    (1, 105, '2026-01-02 12:00:00', 'Arena', b'private', 'detection', None, 'owner-b'),
                    (2, 106, '2026-01-02 12:00:00', 'Arena', b'other archive', 'detection', None, 'owner-a'),
                ])
        with patch('application.character_data_scope.view_character', return_value='owner-a'):
            def ids(**params):
                return [e['id'] for e in self.client.get('/detection-history', query_string={
                    'archive_id': 1, **params}).get_json()['events']]
            self.assertEqual(ids(from_date='2026-01-02', to_date='2026-01-02'), [104, 102, 101])
            self.assertEqual(ids(type='monitor'), [103, 102])
            self.assertEqual(ids(type='detection'), [101])
            self.assertEqual(ids(type='steam'), [104])
            self.assertEqual(ids(type='monitor', q='démarré'), [103])
            self.assertEqual(ids(mode='System'), [103, 102])
            self.assertEqual(ids(mode='Arena'), [104, 101])
            summary = self.client.get('/detection-history?archive_id=1&summary=1').get_json()['summary']
            self.assertEqual(summary['total'], 4)
            self.assertEqual(summary['types'], dict(monitor=2, steam=1, detection=1))
            self.assertEqual(summary['modes']['System'], 2)

    def test_archived_sparse_search_preserves_pagination_and_owner_scope(self):
        from application import history_archive_schema
        with closing(sqlite3.connect(self.path)) as db, db:
            history_archive_schema.ensure(db)
            db.executemany("INSERT INTO history_archive_events (archive_id, original_id, recorded_at, mode, message, kind, metadata, character_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
                (1, i, '2026-01-02 12:00:00', 'Arena',
                 ('trouvable' if i % 4 == 0 else 'autre').encode(), 'detection', None,
                 'owner-a' if i % 5 else 'owner-b') for i in range(1, 701)])
        with patch('application.character_data_scope.view_character', return_value='owner-a'):
            params = {'archive_id': 1, 'q': 'trouvable', 'type': 'detection', 'summary': 1}
            events = []
            while True:
                page = self.client.get('/detection-history', query_string=params).get_json()
                self.assertEqual(page['summary']['total'], 140)
                events.extend(page['events'])
                if not page['has_more']:
                    break
                params['before'] = page['events'][-1]['id']
            self.assertEqual([event['id'] for event in events],
                             [i for i in range(700, 0, -1) if i % 4 == 0 and i % 5])

    def test_known_invasion_return_notice_label_is_derived_without_changing_history(self):
        from tests.test_counter_localization import load_localization
        from application.locale_catalog import messages
        _, localization = load_localization()
        notice = localization.display_game_text(messages()['engus']['2661210'])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany('INSERT INTO detection_history VALUES (?, ?, ?, ?, ?, NULL, NULL)', [
                (77, '2026-01-01 12:00:00', 'Invasion', notice.encode(), 'detection'),
                (78, '2026-01-01 12:00:00', 'Arena', notice.encode(), 'detection'),
                (79, '2026-01-01 12:00:00', 'Invasion', (notice + ' player').encode(), 'detection'),
            ])
        with patch.dict(sys.modules, {'application.ui_localization': localization}):
            result = self.client.get('/detection-history').get_json()
        by_id = {event['id']: event for event in result['events']}
        self.assertEqual(by_id[77]['return_notice_key'], 'tracking_host_objective_return')
        self.assertEqual(by_id[77]['message'], notice)
        self.assertNotIn('return_notice_key', by_id[78])
        self.assertNotIn('return_notice_key', by_id[79])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT message FROM detection_history WHERE id=77').fetchone()[0], notice.encode())

    def test_invalid_filter_parameters_are_rejected(self):
        for params in ({'type': 'wrong'}, {'from_date': '2026-2-01'},
                       {'from_date': '2026-02-30'}, {'to_date': 'not-a-date'},
                       {'from_date': '2026-02-01', 'to_date': '2026-01-31'},
                       {'q': 'x' * 101}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get('/detection-history', query_string=params).status_code, 400)


if __name__ == '__main__':
    unittest.main()
