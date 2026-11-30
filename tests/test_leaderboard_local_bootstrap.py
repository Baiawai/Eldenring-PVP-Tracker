import json
import sqlite3
import unittest
import uuid
from unittest.mock import patch

from application import character_stats, leaderboard_events, leaderboard_local_bootstrap as bootstrap
from application.leaderboard_namespaces import LeaderboardNamespace


def encode(value):
    return json.dumps(value, sort_keys=True).encode('utf-8')


def decode(value):
    return json.loads(value.decode('utf-8'))


class LocalBootstrapTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('BEGIN IMMEDIATE')
        self.ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other_ns = LeaderboardNamespace.development('http://localhost:8000')
        self.legacy, self.other = str(uuid.uuid4()), str(uuid.uuid4())
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
        self.db.executemany('INSERT INTO tracker_characters VALUES (?,?)', [(self.legacy, b'a'), (self.other, b'b')])
        self.db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
        # The selected character may differ from the verified historical one.
        self.db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (self.other, 'associated', self.legacy))
        self.db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)', (self.legacy,))
        self.db.execute('CREATE TABLE tracker_character_match_state (mode TEXT, active_character_id TEXT, last_no_result_character_id TEXT)')
        for ns in (self.ns, self.other_ns):
            self.db.execute('CREATE TABLE ' + ns.quoted('tracker_character_match_state') + ' (mode TEXT, active_character_id TEXT, last_no_result_character_id TEXT)')
        self.db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB)')
        self.db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)',
                            [(ident, mode, b'cipher') for ident in (self.legacy, self.other) for mode in character_stats.MODES])
        self.db.execute('CREATE TABLE leaderboard_character_protocol (sentinel TEXT)')
        self.db.execute("INSERT INTO leaderboard_character_protocol VALUES ('public-state')")
        self.db.execute('CREATE TABLE leaderboard_event_outbox (event_id TEXT)')
        self.db.execute("INSERT INTO leaderboard_event_outbox VALUES ('public-event')")
        self.values = {mode: character_stats._values({'victory': 1}) for mode in character_stats.MODES}
        patcher = patch.object(character_stats, 'snapshot', side_effect=lambda db, ident: self.values.copy())
        patcher.start()
        self.addCleanup(patcher.stop)

    def stage(self):
        return bootstrap.stage_legacy(self.db, self.ns, self.legacy, encode=encode, decode=decode)

    def allow(self, ident):
        self.db.execute('CREATE TABLE IF NOT EXISTS ' + self.ns.quoted('leaderboard_character_consent') +
                        ' (character_id TEXT PRIMARY KEY, allowed INTEGER)')
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_consent') + ' VALUES (?,1)', (ident,))

    def setup_event_tables(self):
        for name, columns in (
            ('leaderboard_event_outbox', 'event_id TEXT, match_id TEXT'),
            ('leaderboard_event_state', 'mode TEXT, active_match TEXT'),
            ('leaderboard_character_events', 'event_id TEXT, character_id TEXT'),
            ('leaderboard_character_matches', 'match_id TEXT, character_id TEXT, consented INTEGER'),
            ('leaderboard_character_withdrawn_events', 'event_id TEXT'),
        ):
            self.db.execute('CREATE TABLE ' + self.ns.quoted(name) + ' (' + columns + ')')

    def test_legacy_cutoff_is_idempotent_and_keeps_public_state(self):
        first = self.stage()
        self.values = {mode: character_stats._values({'victory': 7}) for mode in character_stats.MODES}
        self.assertEqual(self.stage(), first)
        self.assertEqual(first['modes']['Arena']['victory'], 1)
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_character_protocol').fetchall(), [('public-state',)])
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_event_outbox').fetchall(), [('public-event',)])
        with self.assertRaisesRegex(ValueError, 'local_namespace_required'):
            bootstrap.stage_legacy(self.db, LeaderboardNamespace.production(), self.legacy, encode=encode, decode=decode)

    def test_first_legacy_consent_refreshes_stats_and_preserves_public_state(self):
        draft = self.stage()
        self.values = {mode: character_stats._values({'victory': 4}) for mode in character_stats.MODES}
        self.assertTrue(bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode))
        import_id, raw = self.db.execute('SELECT import_id,payload FROM ' + self.ns.quoted('leaderboard_character_protocol')).fetchone()
        self.assertNotEqual(import_id, draft['import_id'])
        self.assertEqual(decode(raw)['modes']['Arena']['victory'], 4)
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_event_outbox').fetchall(), [('public-event',)])

    def test_real_unconsented_combats_are_included_without_creating_events(self):
        self.stage()
        self.db.execute('UPDATE tracker_character_selection SET selected_id=?', (self.legacy,))
        # The installation can already participate while this character has
        # not yet granted its individual authorization.
        with patch.object(leaderboard_events, '_enabled', return_value=True):
            for _ in range(3):
                leaderboard_events.record_delta(self.db, 'Arena', (0,0,0,1,0,0,0,0,0), 'unused', namespace=self.ns)
                leaderboard_events.record_delta(self.db, 'Arena', (1,0,0,0,0,0,0,0,0), 'unused', namespace=self.ns)
        matches = self.db.execute('SELECT consented FROM ' + self.ns.quoted('leaderboard_character_matches')).fetchall()
        self.assertEqual(matches, [(0,), (0,), (0,)])
        self.assertEqual(self.db.execute('SELECT * FROM ' + self.ns.quoted('leaderboard_event_outbox')).fetchall(), [])
        self.values = {mode: character_stats._values({'victory': 4}) for mode in character_stats.MODES}
        self.assertTrue(bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode))
        payload = self.db.execute('SELECT payload FROM ' + self.ns.quoted('leaderboard_character_protocol')).fetchone()[0]
        self.assertEqual(decode(payload)['modes']['Arena']['victory'], 4)

    def test_deferred_other_character_does_not_prevent_cutoff(self):
        self.stage()
        self.setup_event_tables()
        self.db.execute('CREATE TABLE ' + self.ns.quoted('leaderboard_character_deferred_state') +
                        ' (id INTEGER PRIMARY KEY, server TEXT, installation TEXT)')
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_deferred_state') +
                        ' VALUES (1,?,?)', (self.ns.origin, 'local-installation'))
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_events') + ' VALUES (?,?)', ('other-event', self.other))
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_matches') + ' VALUES (?,?,1)', ('other-match', self.other))
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_matches') + ' VALUES (?,?,0)', ('unconsented-legacy-match', self.legacy))
        self.assertTrue(bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode))

    def test_ack_loss_and_repeated_consent_never_replace_frozen_import(self):
        self.stage()
        table = self.ns.quoted('leaderboard_character_protocol')
        original = self.db.execute('SELECT import_id,payload FROM ' + table).fetchone()
        self.db.execute('UPDATE ' + table + ' SET server=?,installation=?', (self.ns.origin, 'installation'))
        self.db.execute('CREATE TABLE ' + self.ns.quoted('leaderboard_baseline_state') +
                        ' (id INTEGER, server TEXT, installation TEXT, import_id TEXT, payload BLOB, complete INTEGER)')
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_baseline_state') + ' VALUES (1,?,?,?,?,0)',
                        (self.ns.origin, 'installation', *original))
        self.assertFalse(bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode))
        self.assertEqual(self.db.execute('SELECT import_id,payload FROM ' + table).fetchone(), original)
        self.db.execute('DELETE FROM ' + self.ns.quoted('leaderboard_baseline_state'))
        self.db.execute('UPDATE ' + table + ' SET server=NULL,installation=NULL')
        self.allow(self.legacy)
        self.assertFalse(bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode))
        self.assertEqual(self.db.execute('SELECT import_id,payload FROM ' + table).fetchone(), original)

    def test_cutoff_refuses_active_or_previously_attributed_local_events(self):
        self.stage()
        self.setup_event_tables()
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_matches') + ' VALUES (?,?,1)', ('legacy-match', self.legacy))
        with self.assertRaisesRegex(ValueError, 'local_events_pending'):
            bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode)
        self.db.execute('DELETE FROM ' + self.ns.quoted('leaderboard_character_matches'))
        self.db.execute('INSERT INTO tracker_character_match_state VALUES (?,?,NULL)', ('Arena', self.legacy))
        with self.assertRaisesRegex(ValueError, 'active_match'):
            bootstrap.freeze_legacy_on_consent(self.db, self.ns, self.legacy, encode=encode, decode=decode)

    def test_cannot_guess_legacy_or_stage_during_combat(self):
        self.db.execute('UPDATE tracker_character_legacy_stats SET character_id=?', (self.other,))
        with self.assertRaisesRegex(ValueError, 'legacy_association_required'):
            self.stage()
        self.db.execute('UPDATE tracker_character_legacy_stats SET character_id=?', (self.legacy,))
        self.db.execute('INSERT INTO ' + self.ns.quoted('tracker_character_match_state') + ' VALUES (?,?,NULL)', ('Arena', self.legacy))
        with self.assertRaisesRegex(ValueError, 'active_match'):
            self.stage()

    def test_legacy_initialization_refuses_an_unaccounted_local_outbox(self):
        self.db.execute('CREATE TABLE ' + self.ns.quoted('leaderboard_event_outbox') + ' (event_id TEXT)')
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_event_outbox') + " VALUES ('local-event')")
        with self.assertRaisesRegex(ValueError, 'local_events_pending'):
            self.stage()

    def test_nonlegacy_consent_is_per_origin_and_cutoff_excludes_public_and_withdrawn(self):
        self.stage()
        self.db.execute('CREATE TABLE leaderboard_character_consent (character_id TEXT PRIMARY KEY, allowed INTEGER)')
        self.db.execute('INSERT INTO leaderboard_character_consent VALUES (?,1)', (self.other,))
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode)
        self.allow(self.other)
        self.db.execute('UPDATE ' + self.ns.quoted('leaderboard_character_protocol') + " SET phase='adopted',server=?,installation=?", (self.ns.origin, 'installation'))
        self.setup_event_tables()
        self.db.executemany('INSERT INTO ' + self.ns.quoted('leaderboard_event_outbox') + ' VALUES (?,?)',
                            [('included','match-1'), ('withdrawn','match-2'), ('another-character','match-3')])
        self.db.executemany('INSERT INTO ' + self.ns.quoted('leaderboard_character_events') + ' VALUES (?,?)',
                            [('included',self.other), ('withdrawn',self.other), ('another-character',self.legacy)])
        self.db.executemany('INSERT INTO ' + self.ns.quoted('leaderboard_character_matches') + ' VALUES (?,?,1)',
                            [('match-1',self.other), ('match-2',self.other), ('match-3',self.legacy)])
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_withdrawn_events') + " VALUES ('withdrawn')")
        first = bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode)
        self.assertEqual(self.db.execute('SELECT event_id FROM ' + self.ns.quoted('leaderboard_character_baseline_events')).fetchall(), [('included',)])
        self.assertEqual(bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode), first)
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_event_outbox').fetchall(), [('public-event',)])

    def test_freeze_rejects_partial_local_event_schema(self):
        self.stage()
        self.allow(self.other)
        self.db.execute('UPDATE ' + self.ns.quoted('leaderboard_character_protocol') + " SET phase='adopted',server=?,installation=?", (self.ns.origin, 'installation'))
        self.db.execute('CREATE TABLE ' + self.ns.quoted('leaderboard_event_outbox') + ' (event_id TEXT)')
        with self.assertRaisesRegex(ValueError, 'incomplete_local_event_schema'):
            bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode)

    def test_requires_caller_transaction_and_complete_statistics(self):
        self.db.execute('DELETE FROM tracker_character_stats WHERE character_id=? AND mode=?', (self.legacy, 'Arena'))
        with self.assertRaisesRegex(ValueError, 'invalid_character_statistics'):
            self.stage()
        self.db.commit()
        with self.assertRaisesRegex(ValueError, 'write_transaction_required'):
            self.stage()

    def test_rollback_does_not_change_shared_or_public_state(self):
        self.db.execute('SAVEPOINT prepare_local')
        self.stage()
        self.db.execute('ROLLBACK TO SAVEPOINT prepare_local')
        self.db.execute('RELEASE SAVEPOINT prepare_local')
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                         (self.ns.table('leaderboard_character_protocol'),)).fetchone())
        self.assertEqual(self.db.execute('SELECT * FROM leaderboard_character_protocol').fetchall(), [('public-state',)])
        self.assertEqual(self.db.execute('SELECT count(*) FROM tracker_character_stats').fetchone()[0], 6)

    def test_exact_local_origins_keep_distinct_imports(self):
        first = self.stage()
        second = bootstrap.stage_legacy(self.db, self.other_ns, self.legacy, encode=encode, decode=decode)
        self.assertNotEqual(first['import_id'], second['import_id'])
        self.assertEqual(bootstrap.stage_legacy(self.db, self.other_ns, self.legacy, encode=encode, decode=decode), second)

    def test_cutoff_waits_for_active_matches_from_other_origins_without_changing_them(self):
        self.db.execute('INSERT INTO tracker_character_match_state VALUES (?,?,NULL)', ('Arena', self.legacy))
        with self.assertRaisesRegex(ValueError, 'active_match'):
            self.stage()
        self.assertEqual(self.db.execute('SELECT active_character_id FROM tracker_character_match_state').fetchone()[0], self.legacy)
        self.db.execute('DELETE FROM tracker_character_match_state')
        self.db.execute('INSERT INTO ' + self.other_ns.quoted('tracker_character_match_state') + ' VALUES (?,?,NULL)', ('Arena', self.other))
        with self.assertRaisesRegex(ValueError, 'active_match'):
            self.stage()
        self.assertEqual(self.db.execute('SELECT active_character_id FROM ' + self.other_ns.quoted('tracker_character_match_state')).fetchone()[0], self.other)

    def test_old_correction_remains_on_its_origin_without_blocking_cutoff(self):
        self.db.execute('CREATE TABLE leaderboard_event_state (mode TEXT, active_match TEXT, last_no_result TEXT)')
        self.db.execute("INSERT INTO leaderboard_event_state VALUES ('Arena',NULL,'public-correction')")
        self.db.execute('INSERT INTO tracker_character_match_state VALUES (?,?,?)', ('Arena', None, self.legacy))
        self.stage()
        self.assertEqual(self.db.execute('SELECT last_no_result FROM leaderboard_event_state').fetchone()[0], 'public-correction')
        self.assertEqual(self.db.execute('SELECT last_no_result_character_id FROM tracker_character_match_state').fetchone()[0], self.legacy)
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                         (self.ns.table('leaderboard_event_outbox'),)).fetchone())

    def test_future_local_events_are_not_added_to_the_frozen_cutoff(self):
        self.stage()
        self.allow(self.other)
        self.db.execute('UPDATE ' + self.ns.quoted('leaderboard_character_protocol') + " SET phase='adopted',server=?,installation=?", (self.ns.origin, 'installation'))
        self.setup_event_tables()
        first = bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode)
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_event_outbox') + " VALUES ('later', 'later-match')")
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_events') + " VALUES ('later', ?)", (self.other,))
        self.db.execute('INSERT INTO ' + self.ns.quoted('leaderboard_character_matches') + " VALUES ('later-match', ?, 1)", (self.other,))
        self.assertEqual(bootstrap.freeze_character(self.db, self.ns, self.other, encode=encode, decode=decode), first)
        self.assertEqual(self.db.execute('SELECT event_id FROM ' + self.ns.quoted('leaderboard_character_baseline_events')).fetchall(), [])


if __name__ == '__main__':
    unittest.main()
