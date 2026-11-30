"""Recovery uses synthetic databases and never contacts a remote service."""
import sqlite3
import tempfile
import threading
import types
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from application import character_bootstrap, character_consent, character_recovery as recovery, character_stats, leaderboard_events, leaderboard_characters
from application.leaderboard_namespaces import LeaderboardNamespace, register_namespace


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'user.db'
        self.settings = Path(self.tmp.name) / 'settings.db'
        self.ident = str(uuid.uuid4())
        for obj, name, fn in (
            (recovery, '_encrypt', lambda value: str(value).encode()),
            (recovery, '_decrypt', lambda value: value),
            (character_stats, '_encrypt', lambda value: str(value).encode()),
            (character_stats, '_decrypt', lambda value: value),
            (leaderboard_events, 'encrypt_value', lambda value: str(value).encode()),
            (leaderboard_characters, '_encrypt', lambda value: str(value).encode()),
        ):
            p = patch.object(obj, name, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('CREATE TABLE online_leaderboard(id INTEGER,enabled INTEGER,delete_pending INTEGER,event_permission INTEGER)')
            db.execute('INSERT INTO online_leaderboard VALUES (1,1,0,1)')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES (?)', (self.ident,))
            db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
            db.execute("INSERT INTO tracker_character_selection VALUES (1,?,'associated',?)", (self.ident,self.ident))
            db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (self.ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT, import_id TEXT, payload BLOB, server TEXT, installation TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES (1,?,'adopted','old',X'00','server','installation')", (self.ident,))
            character_consent.set_decision(db, self.ident, True)
            fields = ','.join(name + ' BLOB' for name in recovery._FIELDS)
            db.execute('CREATE TABLE tabel_user(id INTEGER PRIMARY KEY,' + fields + ',score BLOB)')
            db.execute('INSERT INTO tabel_user VALUES (1,?,?,?,?,?,?,?,?,?,?)', tuple(str(n).encode() for n in (0,0,0,1,0,0,0,0,0,0)))
            db.execute('CREATE TABLE mode_stats(mode TEXT PRIMARY KEY,' + fields + ',score REAL)')
            db.executemany('INSERT INTO mode_stats VALUES (?,?,?,?,?,?,?,?,?,?,?)', [(mode,0,0,0,1,0,0,0,0,0,0) for mode in ('Invasion','Defense')])

    def start(self, mode):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.ident, mode, (0,0,0,1,0,0,0,0,0))
            leaderboard_events.record_delta(db, mode, (0,0,0,1,0,0,0,0,0), self.settings)

    def test_recovery_all_modes_and_idempotence(self):
        for mode in character_stats.MODES:
            with self.subTest(mode=mode):
                self.start(mode)
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('BEGIN IMMEDIATE')
                    self.assertEqual(recovery.recover_interrupted(db, self.settings), 1)
                    self.assertEqual(recovery.recover_interrupted(db, self.settings), 0)
                    self.assertEqual(character_stats.snapshot(db, self.ident)[mode]['noResult'], 1)
                    table, key = ('tabel_user', 1) if mode == 'Arena' else ('mode_stats', mode)
                    field = 'id' if mode == 'Arena' else 'mode'
                    self.assertEqual(int(db.execute('SELECT noResult FROM '+table+' WHERE '+field+'=?', (key,)).fetchone()[0]), 1)
                    self.assertEqual(float(db.execute('SELECT score FROM '+table+' WHERE '+field+'=?', (key,)).fetchone()[0]), 0)
                    self.assertEqual([r[0] for r in db.execute('SELECT kind FROM leaderboard_event_outbox WHERE mode=? ORDER BY rowid', (mode.encode(),))], [b'start', b'no_result'])

    def test_failure_rolls_back_stats_and_outbox(self):
        self.start('Arena')
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with patch.object(leaderboard_events, 'record_delta', side_effect=RuntimeError('synthetic failure')):
                with self.assertRaises(RuntimeError):
                    recovery.recover_interrupted(db, self.settings)
            db.rollback()
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 0)
            self.assertEqual(db.execute('SELECT noResult FROM tabel_user WHERE id=1').fetchone()[0], b'0')
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT active_character_id FROM tracker_character_match_state WHERE mode='Arena'").fetchone()[0], self.ident)

    def test_unconsented_offline_match_never_enqueues_result(self):
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET event_permission=0')
        self.start('Invasion')
        with closing(sqlite3.connect(self.settings)) as db, db:
            db.execute('UPDATE online_leaderboard SET event_permission=1')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 1)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)
            self.assertEqual(character_stats.snapshot(db, self.ident)['Invasion']['noResult'], 1)

    def test_mismatched_identity_fails_closed(self):
        self.start('Defense')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE leaderboard_character_matches SET character_id=?', (str(uuid.uuid4()),))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'character_event_conflict'):
                recovery.recover_interrupted(db, self.settings)
            db.rollback()
            self.assertEqual(character_stats.snapshot(db, self.ident)['Defense']['noResult'], 0)

    def test_remote_withdrawal_then_crash_recovers_without_republishing(self):
        self.start('Arena')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            for mode in ('Invasion', 'Defense'):
                character_stats._put(db, self.ident, mode, {})
            match = db.execute("SELECT active_match FROM leaderboard_event_state WHERE mode='Arena'").fetchone()[0]
            leaderboard_characters.clear_after_remote_deletion(db)
            self.assertEqual(db.execute('SELECT consented FROM leaderboard_character_matches WHERE match_id=?', (match,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)
        # A restart can close the match locally even if consent was restored;
        # its discarded start must not be followed by an orphan remote result.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 1)
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 0)
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM leaderboard_event_outbox').fetchone()[0], 0)

    def local_namespace(self, db, *, protocol=True):
        ns = LeaderboardNamespace.development('http://127.0.0.1:8000')
        db.execute('CREATE TABLE ' + ns.quoted('online_leaderboard') +
                   '(id INTEGER PRIMARY KEY, enabled INTEGER,delete_pending INTEGER,event_permission INTEGER,'
                   'uuid TEXT,token BLOB,server_url TEXT,server_consent_url TEXT)')
        db.execute('INSERT INTO ' + ns.quoted('online_leaderboard') + ' VALUES(1,1,0,1,?,?,?,?)',
                   ('local-id', b'local-token', ns.origin, ns.origin))
        if protocol:
            db.execute('CREATE TABLE ' + ns.quoted('leaderboard_character_protocol') +
                       '(id INTEGER PRIMARY KEY,phase TEXT,server TEXT,installation TEXT)')
            db.execute('INSERT INTO ' + ns.quoted('leaderboard_character_protocol') + "(id,phase) VALUES(1,'pending')")
            character_consent.set_decision(db, self.ident, True, namespace=ns)
        return ns

    def test_recovery_closes_each_origin_once_without_touching_the_other(self):
        self.start('Arena')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events.record_delta(db, 'Arena', (0,0,0,1,0,0,0,0,0), self.settings, namespace=ns)
            db.execute('UPDATE tabel_user SET combats=? WHERE id=1', (b'2',))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(recovery.recover_interrupted(db, self.settings, namespace=ns), 1)
            self.assertEqual(recovery.recover_interrupted(db, self.settings, namespace=ns), 0)
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM ' + ns.quoted('leaderboard_event_outbox') + ' ORDER BY rowid')], [b'start', b'no_result'])
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM leaderboard_event_outbox ORDER BY rowid')], [b'start'])
            self.assertEqual(db.execute("SELECT active_character_id FROM tracker_character_match_state WHERE mode='Arena'").fetchone()[0], self.ident)
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 1)
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 1)
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 0)
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM leaderboard_event_outbox ORDER BY rowid')], [b'start', b'no_result'])
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 2)

    def test_bootstrap_recovers_registered_origins_atomically_and_idempotently(self):
        self.start('Arena')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db)
            register_namespace(db, ns)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events.record_delta(db, 'Arena', (0,0,0,1,0,0,0,0,0), self.settings, namespace=ns)
            db.execute('UPDATE tabel_user SET combats=? WHERE id=1', (b'2',))
        tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False, user=None)
        ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                        _LOCK=threading.RLock(), _RUNNING=False)
        for _ in range(2):
            self.assertTrue(character_bootstrap.recover_before_workers(
                tracking, ranking, self.path, self.settings, lambda: [['profile']], recover_all_origins=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 2)
            for namespace in (LeaderboardNamespace.production(), ns):
                self.assertEqual([row[0] for row in db.execute('SELECT kind FROM ' +
                    namespace.quoted('leaderboard_event_outbox') + ' ORDER BY rowid')],
                    [b'start', b'no_result'])

    def test_legacy_store_recovery_does_not_touch_local_active_match(self):
        self.start('Arena')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events.record_delta(db, 'Arena', (0,0,0,1,0,0,0,0,0), self.settings, namespace=ns)
            db.execute('UPDATE tabel_user SET combats=? WHERE id=1', (b'2',))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(recovery.recover_interrupted(db, self.settings), 1)
            self.assertEqual(db.execute('SELECT active_character_id FROM ' + ns.quoted('tracker_character_match_state') + " WHERE mode='Arena'").fetchone()[0], self.ident)
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM ' + ns.quoted('leaderboard_event_outbox'))], [b'start'])

    def test_local_gameplay_without_a_network_protocol_recovers_without_sending(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db, protocol=False)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events.record_delta(db, 'Arena', (0,0,0,1,0,0,0,0,0), self.settings, namespace=ns)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self.assertEqual(recovery.recover_interrupted(db, self.settings, namespace=ns), 1)
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 1)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                         (ns.table('leaderboard_event_outbox'),)).fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_event_outbox'").fetchone())

    def test_recovery_refuses_an_ambiguous_local_network_match(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events.record_delta(db, 'Arena', (0,0,0,1,0,0,0,0,0), self.settings, namespace=ns)
            db.execute('DELETE FROM ' + ns.quoted('leaderboard_character_matches'))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'character_event_conflict'):
                recovery.recover_interrupted(db, self.settings, namespace=ns)
            db.rollback()
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 0)
            self.assertEqual(db.execute('SELECT active_character_id FROM ' + ns.quoted('tracker_character_match_state') + " WHERE mode='Arena'").fetchone()[0], self.ident)

    def test_local_only_recovery_refuses_unexplained_network_remnants_in_another_mode(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            ns = self.local_namespace(db, protocol=False)
            character_stats.record_delta(db, self.ident, 'Arena', (0,0,0,1,0,0,0,0,0), namespace=ns)
            leaderboard_events._schema(db, namespace=ns)
            db.execute('INSERT INTO ' + ns.quoted('leaderboard_event_state') + " VALUES('Defense','unknown-match',NULL)")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'character_event_conflict'):
                recovery.recover_interrupted(db, self.settings, namespace=ns)
            db.rollback()
            self.assertEqual(character_stats.snapshot(db, self.ident)['Arena']['noResult'], 0)
            self.assertEqual(db.execute('SELECT active_match FROM ' + ns.quoted('leaderboard_event_state') +
                                        " WHERE mode='Defense'").fetchone()[0], 'unknown-match')

    def test_local_correction_cannot_consume_an_old_public_correction(self):
        self.start('Invasion')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_stats.record_delta(db, self.ident, 'Invasion', (0,0,0,0,1,0,0,0,0))
            leaderboard_events.record_delta(db, 'Invasion', (0,0,0,0,1,0,0,0,0), self.settings)
            ns = self.local_namespace(db)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(ValueError, 'character_event_conflict'):
                character_stats.record_selected_connection_correction(db, 'Invasion', namespace=ns)
            db.rollback()
            self.assertEqual(db.execute("SELECT last_no_result_character_id FROM tracker_character_match_state WHERE mode='Invasion'").fetchone()[0], self.ident)
            self.assertEqual(character_stats.snapshot(db, self.ident)['Invasion']['noResult'], 1)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            start = (0,0,0,1,0,0,0,0,0)
            victory = (1,0,0,0,0,0,0,0,0)
            character_stats.record_delta(db, self.ident, 'Invasion', start, namespace=ns)
            leaderboard_events.record_delta(db, 'Invasion', start, self.settings, namespace=ns)
            character_stats.record_delta(db, self.ident, 'Invasion', victory, namespace=ns)
            leaderboard_events.record_delta(db, 'Invasion', victory, self.settings, namespace=ns)
            self.assertEqual(db.execute("SELECT last_no_result_character_id FROM tracker_character_match_state WHERE mode='Invasion'").fetchone()[0], self.ident)
            character_stats.record_selected_connection_correction(db, 'Invasion')
            leaderboard_events.record_correction(db, 'Invasion', self.settings)
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM leaderboard_event_outbox ORDER BY rowid')],
                             [b'start', b'no_result', b'correct_connection_error'])
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM ' + ns.quoted('leaderboard_event_outbox') + ' ORDER BY rowid')],
                             [b'start', b'victory'])
            stats = character_stats.snapshot(db, self.ident)['Invasion']
            self.assertEqual((stats['victory'], stats['noResult'], stats['connexionError']), (1, 0, 1))
