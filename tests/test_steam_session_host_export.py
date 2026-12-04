"""Consent, provenance and compatibility checks for session-host export."""
import json
import sqlite3
import unittest

from application import steam_observation_export as export


A = '76561198000000001'
B = '76561198000000002'


class SessionHostExportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE detection_history (id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')
        self.db.execute('CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, recorded_at TEXT, mode TEXT, kind TEXT, metadata BLOB, character_id TEXT)')

    def insert(self, ident, mode, steam_id, **values):
        metadata = {'id': steam_id, 'name': 'Synthetic', '_directory_character': 'c',
                    '_directory_origin': 'o', **values}
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?,?)',
                        (ident, '2026-12-03 10:00:00', mode, 'steam_encounter',
                         json.dumps(metadata).encode(), 'c'))
        return metadata

    def page(self, *, outcomes=True, allow=None):
        return export.page(self.db, decrypt=lambda x: x, include_outcomes=outcomes,
                           allow_observation=allow, require_consistent_provenance=allow is not None)[0]

    @staticmethod
    def allow(metadata, character, ident):
        return character == 'c' and metadata.get('_directory_character') == 'c' and metadata.get('_directory_origin') == 'o'

    def test_arena_peer_must_be_this_row_and_proof_is_not_exported_without_consent(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                           session_host='peer', session_host_basis='steam_lobby_v1',
                           session_host_peer_id=A, _session_host_peer_event_id=1)
        self.assertNotIn('session_host', self.page(outcomes=False)[0])
        exported = self.page(allow=self.allow)[0]
        self.assertEqual((exported['session_host'], exported['session_host_peer_id']), ('peer', A))
        self.assertNotIn('_session_host_peer_event_id', exported)
        item['session_host_peer_id'] = B
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        self.assertNotIn('session_host', self.page(allow=self.allow)[0])

    def test_duration_requires_trusted_result_scope_and_consent(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                           session_duration_seconds=37, _session_duration_scope='tracker_ocr_v1')
        self.assertEqual(self.page(allow=self.allow)[0]['session_duration_seconds'], 37)
        self.assertNotIn('_session_duration_scope', self.page(allow=self.allow)[0])
        self.assertNotIn('session_duration_seconds', self.page(outcomes=False)[0])
        self.assertEqual(self.page(allow=lambda *_: False), [])
        for value in (True, -1, 86401, 1.5, '37'):
            with self.subTest(value=value):
                self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1',
                                (json.dumps({**item, 'session_duration_seconds': value}).encode(),))
                self.assertNotIn('session_duration_seconds', self.page(allow=self.allow)[0])
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1',
                        (json.dumps({**item, '_session_duration_scope': 'other'}).encode(),))
        self.assertNotIn('session_duration_seconds', self.page(allow=self.allow)[0])

    def test_duration_capability_and_explicit_clear(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                           session_duration_seconds=37, _session_duration_scope='tracker_ocr_v1')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support, *, outcomes=True):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': True, 'session_duration_supported': support}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x,
                                    send=send, allowed=lambda: True, include_outcomes=outcomes,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_duration_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(len(batches), 2)
        item.pop('session_duration_seconds')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        run(True, outcomes=False)
        self.assertNotIn('session_duration_action', batches[-1][0])
        run(False)
        self.assertEqual(batches[-1][0]['session_duration_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_duration_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(batches[-1][0]['session_duration_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_duration_ack').fetchone()[0], 0)
        count = len(batches)
        run(True)
        self.assertEqual(len(batches), count)

    def test_invasion_multi_host_requires_authorized_matching_participant(self):
        host = self.insert(1, 'Invasion', A, tracker_outcome='victory',
                           tracker_outcome_scope='observed_during_fight_v1',
                           session_host='peer', session_host_basis='steam_lobby_v1',
                           session_host_peer_id=A, _session_host_peer_event_id=1)
        self.insert(2, 'Invasion', B, tracker_outcome='victory',
                            tracker_outcome_scope='observed_during_fight_v1',
                            session_host='peer', session_host_basis='steam_lobby_v1',
                            session_host_peer_id=A, _session_host_peer_event_id=1)
        rows = self.page(allow=self.allow)
        self.assertEqual([row['session_host_peer_id'] for row in rows], [A, A])
        self.assertNotIn('_session_host_peer_event_id', rows[1])
        # A conflicting restored copy, changed character or refusal cannot
        # authorize another participant to expose this host's identity.
        foreign = dict(host, _directory_origin='other')
        self.db.execute('INSERT INTO history_archive_events VALUES (?,?,?,?,?,?,?)',
                        (1, 1, '2026-12-03 10:00:00', 'Invasion', 'steam_encounter',
                         json.dumps(foreign).encode(), 'c'))
        rows = self.page(allow=self.allow)
        self.assertNotIn('session_host', next(row for row in rows if row['event_id'] == 2))
        self.db.execute('DELETE FROM history_archive_events')
        self.db.execute('DELETE FROM detection_history WHERE id=1')
        self.assertNotIn('session_host', self.page(allow=self.allow)[0])
        self.assertNotIn('_session_host_peer_event_id', self.page(allow=self.allow)[0])

    def test_defense_historical_reporter_needs_a_trusted_result(self):
        self.insert(1, 'Defense', A)
        self.insert(2, 'Defense', A, outcome='victory', result_scope='tracker_encounter_v1')
        self.insert(3, 'Defense', A, tracker_outcome='defeat',
                    tracker_outcome_scope='observed_during_fight_v1')
        self.insert(4, 'Defense', A, outcome='victory', result_scope='other')
        rows = self.page()
        self.assertNotIn('session_host', rows[0])
        self.assertEqual([(rows[i]['session_host'], rows[i]['session_host_basis']) for i in (1, 2)],
                         [('reporter', 'defense_world_v1')] * 2)
        self.assertNotIn('session_host', rows[3])
        self.assertTrue(all('session_host' not in row for row in self.page(outcomes=False)))
        self.assertEqual(self.page(allow=lambda *_: False), [])

    def test_confirmed_live_defense_exports_host_and_invader_without_a_result(self):
        self.insert(1, 'Defense', A, session_host='reporter', session_host_basis='defense_world_v1',
                    _session_host_scope='observed_during_defense_v1', peer_role='invader',
                    peer_role_basis='session_inference_v1', _peer_role_scope='observed_during_defense_v1')
        row = self.page(allow=self.allow)[0]
        self.assertIsNone(row['outcome'])
        self.assertNotIn('tracker_outcome', row)
        self.assertEqual((row['session_host'], row['session_host_basis']), ('reporter', 'defense_world_v1'))
        self.assertEqual((row['peer_role'], row['peer_role_basis']), ('invader', 'session_inference_v1'))
        self.assertNotIn('_session_host_scope', row)
        self.assertNotIn('_peer_role_scope', row)
        disabled = self.page(outcomes=False, allow=self.allow)[0]
        self.assertNotIn('session_host', disabled)
        self.assertNotIn('peer_role', disabled)
        self.assertEqual(self.page(allow=lambda *_: False), [])

    def test_live_scope_cannot_authorize_other_modes_or_forged_basis(self):
        item = self.insert(1, 'Defense', A, session_host='reporter', session_host_basis='defense_world_v1',
                           _session_host_scope='other', peer_role='invader', peer_role_basis='session_inference_v1',
                           _peer_role_scope='other')
        row = self.page(allow=self.allow)[0]
        self.assertNotIn('session_host', row)
        self.assertNotIn('peer_role', row)
        item.update(_session_host_scope='observed_during_defense_v1', _peer_role_scope='observed_during_defense_v1',
                    session_host_basis='steam_lobby_v1', peer_role_basis='other')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        row = self.page(allow=self.allow)[0]
        self.assertNotIn('session_host', row)
        self.assertNotIn('peer_role', row)
        item.update(session_host_basis='defense_world_v1', peer_role_basis='session_inference_v1')
        self.db.execute('UPDATE detection_history SET mode=?,metadata=? WHERE id=1',
                        ('Invasion', json.dumps(item).encode()))
        row = self.page(allow=self.allow)[0]
        self.assertNotIn('session_host', row)
        self.assertNotIn('peer_role', row)

    def test_live_role_clear_waits_for_server_support_and_keeps_host(self):
        item = self.insert(1, 'Defense', A, session_host='reporter', session_host_basis='defense_world_v1',
                           _session_host_scope='observed_during_defense_v1', peer_role='invader',
                           peer_role_basis='session_inference_v1', _peer_role_scope='observed_during_defense_v1')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(role_supported):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': True, 'peer_role_supported': role_supported}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                                    allowed=lambda: True, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_role_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_role_ack').fetchone()[0], 1)
        for key in ('peer_role', 'peer_role_basis', '_peer_role_scope'):
            item.pop(key)
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        run(False)
        self.assertEqual(batches[-1][0]['peer_role_action'], 'clear')
        self.assertNotIn('session_host_action', batches[-1][0])
        self.assertEqual(batches[-1][0]['session_host'], 'reporter')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_role_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(batches[-1][0]['peer_role_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_role_ack').fetchone()[0], 0)
        count = len(batches)
        run(True)
        self.assertEqual(len(batches), count)

    def test_pending_failed_revocation_never_reexports_old_live_proof(self):
        item = self.insert(1, 'Defense', A, session_host='reporter', session_host_basis='defense_world_v1',
                           _session_host_scope='observed_during_defense_v1', peer_role='invader',
                           peer_role_basis='session_inference_v1', _peer_role_scope='observed_during_defense_v1')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches, pending = [], [False]
        def suppression(metadata, owner, ident):
            self.assertEqual((owner, ident, metadata['_directory_origin']), ('c', 1, 'o'))
            return (pending[0], pending[0])
        def run():
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': True, 'peer_role_supported': True}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                                    allowed=lambda: True, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True,
                                    pending_revocation=suppression)
        run()
        pending[0] = True
        run()
        self.assertEqual(batches[-1][0]['session_host_action'], 'clear')
        self.assertEqual(batches[-1][0]['peer_role_action'], 'clear')
        self.assertNotIn('session_host', batches[-1][0])
        self.assertNotIn('peer_role', batches[-1][0])
        # If writing the local event still fails, the old metadata on disk
        # must not be sent again after the successful remote clear.
        run()
        self.assertNotIn('session_host', batches[-1][0])
        self.assertNotIn('peer_role', batches[-1][0])
        for key in ('session_host', 'session_host_basis', '_session_host_scope',
                    'peer_role', 'peer_role_basis', '_peer_role_scope'):
            item.pop(key)
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        pending[0] = False
        run()
        self.assertNotIn('session_host', batches[-1][0])
        self.assertNotIn('peer_role', batches[-1][0])

    def test_participant_results_are_consent_gated_and_require_server_ack(self):
        result = {'event_id': '123e4567-e89b-42d3-a456-426614174000',
                  'role': 'ally', 'outcome': 'victory', 'basis': 'defense_death_inference_v1',
                  'occurred_at': '2026-12-03T10:00:00Z'}
        item = self.insert(1, 'Defense', A, participant_results=[result],
                           _participant_results_scope='defense_death_inference_v1')
        self.assertEqual(self.page(allow=self.allow)[0]['participant_results'], [result])
        self.assertNotIn('_participant_results_scope', self.page(allow=self.allow)[0])
        self.assertNotIn('participant_results', self.page(outcomes=False, allow=self.allow)[0])
        self.assertEqual(self.page(allow=lambda *_: False), [])
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows], 'participant_results_supported': support}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                                    allowed=lambda: True, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_participant_results_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 1)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_participant_results_ack').fetchone()[0], 1)
        self.assertEqual(len(batches), 2)
        run(True)
        self.assertEqual(len(batches), 2)
        item['participant_results'] = []
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        run(False)
        self.assertEqual(batches[-1][0]['participant_results'], [])
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_participant_results_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(batches[-1][0]['participant_results'], [])
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_participant_results_ack').fetchone()[0], 0)

    def test_invalid_participant_result_is_omitted_not_sent_as_destructive_empty_list(self):
        valid = {'event_id': '123e4567-e89b-42d3-a456-426614174000',
                 'role': 'hunter', 'outcome': 'victory', 'basis': 'defense_death_inference_v1',
                 'occurred_at': '2026-12-03T10:00:00Z'}
        item = self.insert(1, 'Defense', A, participant_results=[valid],
                           _participant_results_scope='defense_death_inference_v1')
        for invalid in ([dict(valid, role='cooperator')], [dict(valid, outcome='defeat')],
                        [dict(valid, occurred_at='2026-1-3T10:00:00Z')], [valid, valid],
                        [dict(valid, event_id='not-a-uuid')], [valid] * 257, None):
            with self.subTest(invalid=invalid if invalid is None else len(invalid)):
                item['participant_results'] = invalid
                self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
                self.assertNotIn('participant_results', self.page(allow=self.allow)[0])

    def test_rejects_malformed_or_unsupported_owner_provenance(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1')
        cases = [
            {'session_host': 'reporter', 'session_host_basis': 'other'},
            {'session_host': 'reporter', 'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': B},
            {'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': A},
            {'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': B,
             '_session_host_peer_event_id': 1},
            {'session_host': 'peer', 'session_host_basis': 'steam_lobby_v1', 'session_host_peer_id': A,
             '_session_host_peer_event_id': True},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1',
                                (json.dumps({**item, **fields}).encode(),))
                self.assertNotIn('session_host', self.page(allow=self.allow)[0])

    def test_server_must_acknowledge_session_host_capability(self):
        self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                    session_host='peer', session_host_basis='steam_lobby_v1',
                    session_host_peer_id=A, _session_host_peer_event_id=1)
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': support}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x,
                                    send=send, allowed=lambda: True, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run(False)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 1)
        self.assertEqual(len(batches), 2)
        run(True)
        self.assertEqual(len(batches), 2)

    def test_known_host_is_explicitly_cleared_once_if_its_proof_disappears(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                           session_host='peer', session_host_basis='steam_lobby_v1',
                           session_host_peer_id=A, _session_host_peer_event_id=1)
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def run(support, allowed=lambda: True):
            def send(rows):
                batches.append(rows)
                return {'accepted': [row['event_id'] for row in rows],
                        'session_host_supported': support}
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x,
                                    send=send, allowed=allowed, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run(True)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 1)
        for key in ('session_host', 'session_host_basis', 'session_host_peer_id', '_session_host_peer_event_id'):
            item.pop(key)
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        run(True, allowed=lambda: False)
        self.assertEqual(len(batches), 1)
        run(False)
        self.assertEqual(batches[-1][0]['session_host_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 1)
        run(True)
        self.assertEqual(batches[-1][0]['session_host_action'], 'clear')
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 0)
        run(True)
        self.assertEqual(len(batches), 3)

    def test_host_ack_is_tracked_even_if_other_enrichment_is_not_supported(self):
        item = self.insert(1, 'Invasion', A, tracker_outcome='victory',
                           tracker_outcome_scope='observed_during_fight_v1',
                           session_host='peer', session_host_basis='steam_lobby_v1',
                           session_host_peer_id=A, _session_host_peer_event_id=1)
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        batches = []
        def send(rows):
            batches.append(rows)
            return {'accepted': [row['event_id'] for row in rows], 'session_host_supported': True}
        def run():
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x,
                                    send=send, allowed=lambda: True, include_outcomes=True,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run()
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_ack').fetchone()[0], 0)
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 1)
        item.pop('session_host')
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=1', (json.dumps(item).encode(),))
        run()
        self.assertEqual(batches[-1][0]['session_host_action'], 'clear')

    def test_old_client_or_unknown_historical_row_never_generates_clear(self):
        self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1')
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        sent = []
        export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x,
                         send=lambda rows: sent.extend(rows) or {'accepted': [1]},
                         allowed=lambda: True, include_outcomes=True, allow_observation=self.allow)
        self.assertNotIn('session_host_action', sent[0])

    def test_unknown_mode_clear_does_not_block_other_rows(self):
        item = self.insert(1, 'Arena', A, outcome='victory', result_scope='tracker_encounter_v1',
                           session_host='peer', session_host_basis='steam_lobby_v1',
                           session_host_peer_id=A, _session_host_peer_event_id=1)
        state = sqlite3.connect(':memory:')
        self.addCleanup(state.close)
        sent = []
        def send(rows):
            sent.append(rows)
            return {'accepted': [row['event_id'] for row in rows], 'session_host_supported': True}
        def run(outcomes=True):
            return export.sync_page(self.db, state, 'local', 0, decrypt=lambda x: x, send=send,
                                    allowed=lambda: True, include_outcomes=outcomes,
                                    allow_observation=self.allow, require_consistent_provenance=True)
        run()
        item.pop('session_host')
        self.db.execute('UPDATE detection_history SET mode=?, metadata=? WHERE id=1',
                        ('Unknown', json.dumps(item).encode()))
        self.insert(2, 'Arena', B)
        run()
        self.assertEqual([row['event_id'] for row in sent[-1]], [2])
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 1)
        self.db.execute('UPDATE detection_history SET mode=? WHERE id=1', ('Arena',))
        run(outcomes=False)
        self.assertTrue(all('session_host_action' not in row for row in sent[-1]))
        self.assertEqual(state.execute('SELECT COUNT(*) FROM observation_host_ack').fetchone()[0], 1)
        run()
        self.assertEqual(sent[-1][0]['session_host_action'], 'clear')


if __name__ == '__main__':
    unittest.main()
