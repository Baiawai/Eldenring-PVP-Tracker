import sqlite3
import unittest
import uuid
from unittest.mock import patch

from application import character_consent, character_stats, leaderboard_characters as protocol
from application.leaderboard_namespaces import LeaderboardNamespace


class CharacterProtocolNamespacesTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('BEGIN IMMEDIATE')
        self.prod = LeaderboardNamespace.production()
        self.local = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.other = LeaderboardNamespace.development('http://localhost:8000')
        self.ident = str(uuid.uuid4())
        self.db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
        self.db.execute('INSERT INTO tracker_characters VALUES (?,?)', (self.ident, b'profile'))
        self.db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB)')
        self.db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)',
                            [(self.ident, mode, b'stats') for mode in character_stats.MODES])
        for ns, server in ((self.prod, 'https://public.example'), (self.local, self.local.origin), (self.other, self.other.origin)):
            protocol._schema(self.db, namespace=ns)
            self.db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') +
                            " VALUES (1,?,'pending',?,?,?,?)", (self.ident, 'import-id', b'payload', server, 'installation'))
        patcher = patch.object(protocol, '_encode', return_value=b'encrypted-baseline')
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(character_stats, 'snapshot', return_value={'Arena': {'victory': 5}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def consent(self, ns):
        character_consent.set_decision(self.db, self.ident, True, namespace=ns)

    def row(self, ns, table):
        return self.db.execute('SELECT * FROM ' + ns.quoted(table)).fetchall()

    def test_state_and_deferred_are_separated_by_exact_origin(self):
        protocol.mark_deferred(self.db, self.local.origin, 'installation', namespace=self.local)
        self.assertEqual(protocol.state(self.db, namespace=self.local)['server'], self.local.origin)
        self.assertEqual(protocol.state(self.db)['server'], 'https://public.example')
        self.assertEqual(self.row(self.local, 'leaderboard_character_deferred_state'), [(1, self.local.origin, 'installation')])
        self.assertEqual(self.row(self.other, 'leaderboard_character_deferred_state'), [])
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            protocol.mark_deferred(self.db, self.other.origin, 'installation', namespace=self.local)

    def test_legacy_snapshot_requires_local_consent_and_uses_only_local_events(self):
        self.consent(self.prod)
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            protocol.install_frozen_legacy_baseline(self.db, self.local.origin, 'installation', namespace=self.local)
        self.consent(self.local)
        self.db.execute('INSERT INTO ' + self.local.quoted('leaderboard_event_outbox') + " VALUES ('local-e','local-m',X'01',X'02',X'03')")
        self.db.execute('INSERT INTO ' + self.local.quoted('leaderboard_character_legacy_events') + " VALUES ('local-e')")
        self.db.execute("INSERT INTO leaderboard_event_outbox VALUES ('public-e','public-m',X'01',X'02',X'03')")
        self.db.execute("INSERT INTO leaderboard_character_legacy_events VALUES ('public-e')")
        self.assertTrue(protocol.install_frozen_legacy_baseline(self.db, self.local.origin, 'installation', namespace=self.local))
        self.assertEqual(self.row(self.local, 'leaderboard_baseline_events'), [('local-e',)])
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('public-e',)])

    def test_local_baseline_ack_does_not_delete_public_event_with_same_id(self):
        self.consent(self.prod)
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            protocol.freeze_baseline(self.db, self.ident, namespace=self.local)
        self.consent(self.local)
        self.db.execute('UPDATE ' + self.local.quoted('leaderboard_character_protocol') + " SET phase='adopted'")
        for ns in (self.prod, self.local):
            self.db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') + " VALUES ('same-id','match',X'01',X'02',X'03')")
            self.db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_events') + " VALUES ('same-id',?)", (self.ident,))
            self.db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_matches') + " VALUES ('match',?,1)", (self.ident,))
        payload = protocol.freeze_baseline(self.db, self.ident, namespace=self.local)
        with self.assertRaisesRegex(ValueError, 'baseline_conflict'):
            protocol.complete_baseline(self.db, self.ident, payload['import_id'], namespace=self.local)
        protocol.acknowledge_events(self.db, self.ident, ['same-id'], ['same-id'], baseline_only=True, namespace=self.local)
        protocol.complete_baseline(self.db, self.ident, payload['import_id'], namespace=self.local)
        self.assertEqual(self.db.execute('SELECT event_id FROM leaderboard_event_outbox').fetchall(), [('same-id',)])
        self.assertEqual(self.row(self.local, 'leaderboard_event_outbox'), [])

    def test_local_remote_deletion_reset_preserves_public_queue(self):
        for ns in (self.prod, self.local):
            self.db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_outbox') + " VALUES ('e','m',X'01',X'02',X'03')")
        protocol.clear_after_remote_deletion(self.db, namespace=self.local)
        self.assertEqual(len(self.row(self.prod, 'leaderboard_event_outbox')), 1)
        self.assertEqual(self.row(self.local, 'leaderboard_event_outbox'), [])
        self.assertEqual(protocol.state(self.db)['server'], 'https://public.example')
        self.assertIsNone(protocol.state(self.db, namespace=self.local)['server'])

    def test_dev_initialization_requires_explicit_local_bootstrap(self):
        with self.assertRaisesRegex(ValueError, 'local_bootstrap_required'):
            protocol.stage(self.db, self.ident, namespace=self.local)

    def test_local_baseline_fails_closed_for_incomplete_character_statistics(self):
        self.consent(self.local)
        self.db.execute('UPDATE ' + self.local.quoted('leaderboard_character_protocol') + " SET phase='adopted'")
        self.db.execute('DELETE FROM tracker_character_stats WHERE character_id=? AND mode=?', (self.ident, 'Arena'))
        with self.assertRaisesRegex(ValueError, 'invalid_character_statistics'):
            protocol.freeze_baseline(self.db, self.ident, namespace=self.local)

    def test_other_origin_cannot_bind_or_acknowledge_this_namespace(self):
        self.consent(self.local)
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            protocol.install_frozen_legacy_baseline(self.db, self.other.origin, 'installation', namespace=self.local)
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            protocol.mark_adopted(self.db, self.ident, self.other.origin, 'installation', namespace=self.local)


if __name__ == '__main__':
    unittest.main()
