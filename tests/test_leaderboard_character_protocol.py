"""Offline, transaction-only tests for character leaderboard preparation."""
import json
import sqlite3
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

from application import leaderboard_characters as protocol


class CharacterProtocolTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.id = str(uuid.uuid4())
        self.other = str(uuid.uuid4())
        self.modes = {mode: {'combats': 2, 'victory': 1} for mode in ('Arena', 'Invasion', 'Defense')}
        self.mock1 = patch.object(protocol, '_encrypt', side_effect=lambda x: x.encode())
        self.mock2 = patch.object(protocol, '_decrypt', side_effect=lambda x: x)
        self.mock3 = patch.object(protocol.character_stats, 'snapshot', return_value=self.modes)
        for mock in (self.mock1, self.mock2, self.mock3):
            mock.start()
            self.addCleanup(mock.stop)
        self.db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
        self.db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (self.id, 'associated', self.id))
        self.db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
        self.db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)', (self.id,))
        self.db.execute('CREATE TABLE tracker_character_stats(character_id TEXT,mode TEXT,payload BLOB)')
        self.db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)', [(self.id, mode, b'local-score') for mode in ('Arena', 'Invasion', 'Defense')])
        protocol._schema(self.db)
        self.db.execute("INSERT INTO leaderboard_event_outbox VALUES ('old-event','old-match',X'41',X'42',X'43')")
        self.db.execute("INSERT INTO leaderboard_event_state VALUES ('Invasion', NULL, 'old-match')")
        self.db.commit()

    def begin(self):
        self.db.execute('BEGIN IMMEDIATE')

    def test_freeze_is_atomic_and_preserves_old_rows_and_correction(self):
        self.begin()
        self.assertTrue(protocol.stage(self.db, self.id))
        self.assertFalse(protocol.stage(self.db, self.id))
        self.assertEqual(self.db.execute('SELECT character_id FROM leaderboard_character_matches WHERE match_id=?', ('old-match',)).fetchone()[0], self.id)
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('old-event',)])
        self.assertEqual(self.db.execute('SELECT count(*) FROM leaderboard_character_events').fetchone()[0], 0)
        self.assertTrue(protocol.install_frozen_legacy_baseline(self.db, 'https://server.test', 'installation'))
        frozen = self.db.execute('SELECT event_id FROM leaderboard_baseline_events').fetchall()
        self.assertEqual(frozen, [('old-event',)])
        payload = protocol._decode(self.db.execute('SELECT payload FROM leaderboard_baseline_state').fetchone()[0])
        self.assertEqual(payload['modes'], self.modes)
        self.db.rollback()
        self.assertIsNone(protocol.state(self.db))
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('old-event',)])

    def test_running_legacy_match_blocks_stage_without_mutating_queue(self):
        self.db.execute("UPDATE leaderboard_event_state SET active_match='active'")
        self.db.commit()
        self.begin()
        with self.assertRaisesRegex(ValueError, 'active_match'):
            protocol.stage(self.db, self.id)
        self.db.rollback()
        self.assertIsNone(protocol.state(self.db))
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('old-event',)])

    def test_missing_legacy_statistics_never_produces_zero_baseline(self):
        self.db.execute("DELETE FROM tracker_character_stats WHERE mode='Defense'")
        self.db.commit()
        self.begin()
        with self.assertRaisesRegex(ValueError, 'invalid_character_statistics'):
            protocol.stage(self.db, self.id)
        self.db.rollback()
        self.assertIsNone(protocol.state(self.db))
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('old-event',)])

    def test_existing_baseline_is_never_replaced_and_server_is_bound(self):
        self.begin()
        protocol.stage(self.db, self.id)
        self.db.execute('CREATE TABLE leaderboard_baseline_state(id INTEGER PRIMARY KEY,server TEXT,installation TEXT,import_id TEXT,payload BLOB,complete INTEGER)')
        self.db.execute('CREATE TABLE leaderboard_baseline_events(event_id TEXT PRIMARY KEY)')
        self.db.execute("INSERT INTO leaderboard_baseline_state VALUES(1,'https://server.test','installation','original',X'01',0)")
        self.assertFalse(protocol.install_frozen_legacy_baseline(self.db, 'https://server.test', 'installation'))
        self.assertEqual(self.db.execute('SELECT import_id,payload FROM leaderboard_baseline_state').fetchone(), ('original', b'\x01'))
        with self.assertRaisesRegex(ValueError, 'baseline_conflict'):
            protocol.install_frozen_legacy_baseline(self.db, 'https://other.test', 'installation')

    def test_v2_baseline_is_stable_and_acknowledgements_are_exact(self):
        self.begin()
        protocol.stage(self.db, self.id)
        protocol.install_frozen_legacy_baseline(self.db, 'https://server.test', 'installation')
        protocol.mark_adopted(self.db, self.id, 'https://server.test', 'installation')
        self.db.execute("INSERT INTO leaderboard_event_outbox VALUES ('new-event','new-match',X'41',X'42',X'43')")
        self.db.execute('INSERT INTO leaderboard_character_events VALUES (?,?)', ('new-event', self.other))
        self.db.execute('INSERT INTO leaderboard_character_matches VALUES (?,?,1)', ('new-match', self.other))
        baseline = protocol.freeze_baseline(self.db, self.other)
        self.assertEqual(protocol.freeze_baseline(self.db, self.other), baseline)
        with self.assertRaisesRegex(ValueError, 'invalid_event_acknowledgement'):
            protocol.acknowledge_events(self.db, self.other, ['new-event'], [], baseline_only=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM leaderboard_event_outbox WHERE event_id='new-event'").fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, 'baseline_conflict'):
            protocol.complete_baseline(self.db, self.other, baseline['import_id'])
        protocol.acknowledge_events(self.db, self.other, ['new-event'], ['new-event'], baseline_only=True)
        protocol.complete_baseline(self.db, self.other, baseline['import_id'])
        self.assertIsNone(protocol.freeze_baseline(self.db, self.other))
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('old-event',)])

    def test_baseline_waits_for_active_character_match(self):
        self.begin()
        protocol.stage(self.db, self.id)
        protocol.install_frozen_legacy_baseline(self.db, 'https://server.test', 'installation')
        protocol.mark_adopted(self.db, self.id, 'https://server.test', 'installation')
        self.db.execute('INSERT INTO leaderboard_character_matches(match_id,character_id) VALUES (?,?)', ('current-match', self.other))
        self.db.execute("INSERT INTO leaderboard_event_state VALUES ('Arena','current-match',NULL)")
        with self.assertRaisesRegex(ValueError, 'baseline_wait'):
            protocol.freeze_baseline(self.db, self.other)
        self.assertEqual(self.db.execute('SELECT count(*) FROM leaderboard_character_baselines').fetchone()[0], 0)

    def test_remote_deletion_resets_only_sync_state_and_preserves_local_scores(self):
        self.begin()
        protocol.stage(self.db, self.id)
        protocol.install_frozen_legacy_baseline(self.db, 'https://server.test', 'installation')
        protocol.mark_adopted(self.db, self.id, 'https://server.test', 'installation')
        self.db.execute('INSERT INTO leaderboard_character_matches(match_id,character_id) VALUES (?,?)', ('pending-match', self.id))
        old_import = self.db.execute('SELECT import_id FROM leaderboard_character_protocol').fetchone()[0]
        self.assertTrue(protocol.reset_after_remote_deletion(self.db))
        state = protocol.state(self.db)
        self.assertEqual((state['phase'], state['server'], state['installation']), ('pending', None, None))
        self.assertNotEqual(self.db.execute('SELECT import_id FROM leaderboard_character_protocol').fetchone()[0], old_import)
        self.assertEqual(self.db.execute('SELECT payload FROM tracker_character_stats').fetchone()[0], b'local-score')
        self.assertEqual(self.db.execute('SELECT selected_id FROM tracker_character_selection').fetchone()[0], self.id)
        self.assertEqual(self.db.execute("SELECT consented FROM leaderboard_character_matches WHERE match_id='pending-match'").fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
