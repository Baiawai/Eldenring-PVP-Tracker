import json
import sqlite3
import unittest

from application import steam_observation_export


class SteamObservationExportTest(unittest.TestCase):
    def test_country_is_exported_without_network_addresses_and_retried_until_supported(self):
        metadata = {'id': '76561198000000002', 'name': 'Opponent', 'country_code': 'fr',
                    'ip': '192.0.2.1', 'port': 27015}
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(metadata).encode(),))
        observations, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value)
        self.assertEqual(observations[0]['country_code'], 'FR')
        self.assertNotIn('ip', observations[0])
        self.assertNotIn('port', observations[0])
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []

        def run(supported):
            def send(items):
                batches.append(items)
                return {'accepted': [item['event_id'] for item in items], 'country_supported': supported}
            steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda value: value,
                                               send=send, allowed=lambda: True)

        run(False)
        self.assertIsNone(state.execute('SELECT digest FROM observation_ack WHERE event_id=1').fetchone())
        run(True)
        self.assertEqual([item['event_id'] for item in batches[-1]], [1])
        self.assertIsNotNone(state.execute('SELECT digest FROM observation_ack WHERE event_id=1').fetchone())
        run(True)
        self.assertEqual(len(batches), 2)
        metadata['country_code'] = 'DE'
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(metadata).encode(),))
        run(True)
        self.assertEqual(batches[-1][0]['country_code'], 'DE')
        for invalid in (None, '', 'France', 'F1', 'ＦＲ', ['FR'], '<img>'):
            metadata['country_code'] = invalid
            self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(metadata).encode(),))
            items, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value)
            self.assertNotIn('country_code', items[0])

    def test_defense_role_requires_exact_evidence_and_outcome_permission(self):
        metadata = {'id': '76561198000000003', 'name': 'Peer', 'peer_role': 'invader',
                    'peer_role_basis': 'session_inference_v1', 'outcome': 'victory',
                    'result_scope': 'tracker_encounter_v1'}
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Defense','steam_encounter',?)",
                        (json.dumps(metadata).encode(),))
        rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value)
        self.assertNotIn('peer_role', rows[-1])
        rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
        self.assertEqual((rows[-1]['peer_role'], rows[-1]['peer_role_basis']), ('invader', 'session_inference_v1'))
        for role, basis, mode in [('invader', None, 'Defense'), ('ally', 'session_inference_v1', 'Defense'),
                                  ('invader', 'operator_confirmed_v1', 'Defense'), ('invader', 'session_inference_v1', 'Invasion'),
                                  ('invader', 'session_inference_v1', 'Arena')]:
            metadata.update(peer_role=role, peer_role_basis=basis)
            self.db.execute('UPDATE detection_history SET mode=?,metadata=? WHERE id=3', (mode, json.dumps(metadata).encode()))
            rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
            self.assertNotIn('peer_role', rows[-1], (role, basis, mode))
        metadata.update(peer_role='invader', peer_role_basis='session_inference_v1')
        metadata.pop('result_scope')
        self.db.execute('UPDATE detection_history SET mode=?,metadata=? WHERE id=3', ('Defense', json.dumps(metadata).encode()))
        rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
        self.assertNotIn('peer_role', rows[-1])

    def test_role_observation_is_retried_until_server_explicitly_supports_it(self):
        metadata = {'id': '76561198000000003', 'name': 'Peer', 'peer_role': 'invader',
                    'peer_role_basis': 'session_inference_v1', 'outcome': 'victory',
                    'result_scope': 'tracker_encounter_v1'}
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Defense','steam_encounter',?)",
                        (json.dumps(metadata).encode(),))
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support):
            def send(items):
                batches.append(items)
                return {'accepted': [item['event_id'] for item in items], 'peer_role_supported': support,
                        'session_host_supported': True}
            return steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda value: value,
                        send=send, allowed=lambda: True, include_outcomes=True)
        run(False)
        self.assertIsNone(state.execute('SELECT digest FROM observation_ack WHERE event_id=3').fetchone())
        run(True)
        self.assertEqual([item['event_id'] for item in batches[-1]], [3])
        self.assertIsNotNone(state.execute('SELECT digest FROM observation_ack WHERE event_id=3').fetchone())
        run(True)
        self.assertEqual(len(batches), 2)

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB)')
        self.db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB)')
        self.metadata = json.dumps({'id': '76561198000000002', 'name': 'Opponent', 'outcome': 'victory', 'ip': '192.0.2.1'}).encode()
        self.db.execute("INSERT INTO detection_history VALUES (1,'2026-11-01 10:00:00','Arena','steam_encounter',?)", (self.metadata,))
        self.db.execute("INSERT INTO history_archive_events VALUES (1,1,'2026-11-01 10:00:00','Arena','steam_encounter',?)", (self.metadata,))
        self.db.execute("INSERT INTO history_archive_events VALUES (1,2,'2026-11-02 10:00:00','Defense','steam_encounter',?)", (self.metadata,))
        self.db.execute("INSERT INTO history_archive_events VALUES (2,2,'2026-11-02 10:00:00','Defense','steam_encounter',?)", (self.metadata,))

    def test_restored_and_repeated_archives_do_not_duplicate_and_results_require_permission(self):
        observations, cursor, more = steam_observation_export.page(self.db, decrypt=lambda value: value)
        self.assertEqual([item['event_id'] for item in observations], [1, 2])
        self.assertEqual(cursor, 2)
        self.assertFalse(more)
        self.assertTrue(all(item['outcome'] is None and 'ip' not in item for item in observations))
        observations, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
        self.assertEqual(observations[0]['outcome'], 'victory')
        self.assertIsNone(observations[1]['outcome'])

    def test_pagination_is_bounded(self):
        first, cursor, more = steam_observation_export.page(self.db, limit=1, decrypt=lambda value: value)
        second, _, more2 = steam_observation_export.page(self.db, after=cursor, limit=1, decrypt=lambda value: value)
        self.assertTrue(more)
        self.assertEqual([first[0]['event_id'], second[0]['event_id']], [1, 2])

    def test_only_explicit_utc_timestamps_are_exported(self):
        metadata = json.loads(self.metadata)
        metadata.update(match_at_utc='2026-11-01T10:05:00Z', match_date='2026-11-01 11:05:00')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(metadata).encode(),))
        rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
        self.assertEqual(rows[0]['match_at_utc'], '2026-11-01T10:05:00Z')
        self.assertIsNone(rows[1]['match_at_utc'])
        metadata['match_at_utc'] = '2026-11-01 11:05:00'
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(metadata).encode(),))
        rows, _, _ = steam_observation_export.page(self.db, decrypt=lambda value: value, include_outcomes=True)
        self.assertIsNone(rows[0]['match_at_utc'])

    def test_tracker_fight_outcome_is_distinct_and_requires_consent_and_scope(self):
        metadata = {'id':'76561198000000003', 'name':'Observed peer',
                    'tracker_outcome':'victory', 'tracker_outcome_scope':'observed_during_fight_v1',
                    'match_date':'2026-11-03 10:01:00', 'match_at_utc':'2026-11-03T09:01:00Z'}
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Invasion','steam_encounter',?)",
                        (json.dumps(metadata).encode(),))
        private, _, _ = steam_observation_export.page(self.db, decrypt=lambda value:value)
        self.assertNotIn('tracker_outcome', private[-1])
        self.assertIsNone(private[-1]['match_at'])
        shared, _, _ = steam_observation_export.page(self.db, decrypt=lambda value:value, include_outcomes=True)
        self.assertEqual(shared[-1]['tracker_outcome'], 'victory')
        self.assertIsNone(shared[-1]['outcome'])
        self.assertEqual(shared[-1]['match_at'], '2026-11-03 10:01:00')
        self.assertEqual(shared[-1]['match_at_utc'], '2026-11-03T09:01:00Z')
        metadata.pop('tracker_outcome_scope')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=3', (json.dumps(metadata).encode(),))
        shared, _, _ = steam_observation_export.page(self.db, decrypt=lambda value:value, include_outcomes=True)
        self.assertNotIn('tracker_outcome', shared[-1])
        self.assertIsNone(shared[-1]['match_at'])

    def test_new_result_is_retried_until_api_explicitly_confirms_capability(self):
        metadata = {'id':'76561198000000003', 'name':'Peer', 'tracker_outcome':'defeat',
                    'tracker_outcome_scope':'observed_during_fight_v1', 'match_date':'2026-11-03 10:01:00'}
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Invasion','steam_encounter',?)",
                        (json.dumps(metadata).encode(),))
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def send(items, supported=False):
            batches.append(items)
            response = {'accepted':[item['event_id'] for item in items]}
            if supported:
                response['tracker_outcome_supported'] = True
            return response
        def run(supported):
            steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda v:v,
                send=lambda items:send(items, supported), allowed=lambda:True, include_outcomes=True)
        run(False)
        self.assertEqual([row[0] for row in state.execute('SELECT event_id FROM observation_ack ORDER BY event_id')], [1, 2])
        run(False)
        self.assertEqual([item['event_id'] for item in batches[-1]], [3])
        run(True)
        self.assertEqual([item['event_id'] for item in batches[-1]], [3])
        self.assertEqual([row[0] for row in state.execute('SELECT event_id FROM observation_ack ORDER BY event_id')], [1, 2, 3])
        run(True)
        self.assertEqual(len(batches), 3)

    def test_acknowledgement_prevents_duplicates_but_changed_results_are_resent(self):
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def send(items):
            batches.append(items)
            return {'accepted': [item['event_id'] for item in items]}
        run = lambda outcomes: steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda value: value,
                                                                  send=send, allowed=lambda: True, include_outcomes=outcomes)
        run(False)
        run(False)
        self.assertEqual(len(batches), 1)
        run(True)
        self.assertEqual(len(batches), 2)
        self.assertEqual([item['event_id'] for item in batches[1]], [1])

    def test_failed_acknowledgement_or_withdrawal_never_marks_rows_as_sent(self):
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        with self.assertRaises(ValueError):
            steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda value: value,
                                               send=lambda _: {'accepted': []}, allowed=lambda: True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda value: value,
                                                           send=lambda _: self.fail('unexpected send'), allowed=lambda: False), (0, False))

    def test_import_respects_decision_recorded_with_the_observation(self):
        metadata = json.dumps({'id': '76561198000000003', 'name': 'Private', '_directory_character': False}).encode()
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Arena','steam_encounter',?)", (metadata,))
        observations, _, _ = steam_observation_export.page(
            self.db, decrypt=lambda value: value,
            allow_metadata=lambda data: data.get('_directory_character', 'legacy') == 'legacy')
        self.assertEqual([item['event_id'] for item in observations], [1, 2])

    def test_explicit_tracker_results_include_interrupted_and_non_arena_encounters(self):
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        metadata = {'id':'76561198000000003', 'name':'Peer', 'outcome':'no_result',
                    'match_date':'2026-11-03 10:01:00', 'result_scope':'tracker_encounter_v1'}
        self.db.execute("INSERT INTO detection_history VALUES (3,'2026-11-03 10:00:00','Invasion','steam_encounter',?)",
                        (json.dumps(metadata).encode(),))
        batches = []
        def send(items):
            batches.append(items)
            return {'accepted':[item['event_id'] for item in items]}
        def run():
            return steam_observation_export.sync_page(self.db, state, 'local', 0, decrypt=lambda v:v,
                                                       send=send, allowed=lambda: True, include_outcomes=True)
        run()
        self.assertEqual(batches[-1][-1]['outcome'], 'no_result')
        metadata['outcome'] = 'connection_error'
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=3', (json.dumps(metadata).encode(),))
        run()
        self.assertEqual([(item['event_id'], item['outcome']) for item in batches[-1]], [(3, 'connection_error')])
        run()
        self.assertEqual(len(batches), 2)
        metadata.pop('result_scope')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=3', (json.dumps(metadata).encode(),))
        observations, _, _ = steam_observation_export.page(self.db, decrypt=lambda v:v, include_outcomes=True)
        self.assertIsNone(observations[-1]['outcome'])


if __name__ == '__main__':
    unittest.main()
