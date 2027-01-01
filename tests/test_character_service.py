import tempfile
import threading
import types
import unittest
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from application.character_service import CharacterService, CharacterServiceError
from application.elden_save_reader import CharacterSummary, SaveFormatError, SaveSummary
from application.elden_save_snapshot import Snapshot, SnapshotError
from application.leaderboard_namespaces import LeaderboardNamespace


ACCOUNT = '76561197960265729'
IDENT = '550e8400-e29b-41d4-a716-446655440000'


class FakeSnapshot:
    SnapshotError = SnapshotError

    def __init__(self, folder):
        self.folder = folder
        self.available = [ACCOUNT]
        self.failures = []
        self.calls = 0
        self.fingerprint = 'fingerprint'

    def accounts(self):
        return self.available[:]

    def snapshot(self, account_id=None):
        self.calls += 1
        if self.failures:
            raise SnapshotError(self.failures.pop(0))
        if len(self.available) > 1 and account_id is None:
            raise SnapshotError('account_selection_required')
        if not self.available:
            raise SnapshotError('no_save')
        return Snapshot(account_id or self.available[0], self.folder, self.fingerprint)

    def _has_link_component(self, path):
        return path.is_symlink()


class CharacterServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.save = self.root / 'ER0000.sl2'
        self.save.write_bytes(b'copied save only')
        with closing(sqlite3.connect(self.root / 'isolated.db')):
            pass
        self.fake = FakeSnapshot(self.root)
        self.tracking = types.SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        self.ranking = types.SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(), _LOCK=threading.RLock(),
                                             _RUNNING=False, _RECOVERY_GRANT=None)
        self.summary = SaveSummary(int(ACCOUNT), (CharacterSummary(0, 'Fictif', 42, 'samurai', 300),))
        self.service = CharacterService(self.root / 'isolated.db', self.tracking, self.ranking,
                                        snapshot_module=self.fake, parse=lambda data: self.summary)
        self.selected = patch('application.character_service.character_profiles.selected', return_value=None)
        self.verify_legacy = patch('application.character_service.character_profiles.verify_selected_legacy', return_value=(False, False))
        self.observe = patch('application.character_service.character_profiles.observe', return_value={
            'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42, 'starting_class': 'samurai',
                            'main_weapon': None, 'candidates': []}],
            'known_characters': [], 'selected_id': None, 'legacy_association_required': True})
        self.selected.start()
        self.verify_legacy.start()
        self.observe.start()
        self.addCleanup(self.selected.stop)
        self.addCleanup(self.verify_legacy.stop)
        self.addCleanup(self.observe.stop)

    def request(self, status):
        return {'account_id': ACCOUNT, 'slot_index': 0, 'existing_id': None,
                'confirm_ambiguous': False, 'associate_legacy': True,
                'snapshot_token': status['snapshot_token'], 'ranking_consent': False}

    def test_refresh_diagnostic_records_only_fixed_codes_and_clears_after_retry(self):
        self.fake.failures = ['copy_unavailable'] * 3
        with patch('application.character_service.time.sleep'), \
             patch.object(self.service, '_notify_selection_status', side_effect=lambda value: value):
            self.service.refresh()
            self.assertEqual(self.service.diagnostic_status(), {
                'state': 'copy_error', 'stage': 'snapshot', 'reason': 'copy_unavailable'})
            self.fake.failures = ['private-account-name']
            self.service.refresh()
            self.assertEqual(self.service.diagnostic_status()['reason'], 'other')
            with patch.object(self.service, '_update_selected_if_safe'), \
                 patch.object(self.service, '_auto_associate_legacy'), \
                 patch.object(self.service, '_migrate_legacy_consent'):
                self.service.refresh()
            self.assertEqual(self.service.diagnostic_status(), {
                'state': 'ready', 'stage': None, 'reason': None})

    def test_refresh_diagnostic_masks_exception_text_and_status_failure(self):
        self.service.parse = Mock(side_effect=OSError('private path or name'))
        with patch.object(self.service, '_notify_selection_status', side_effect=lambda value: value):
            self.service.refresh()
        self.assertEqual(self.service.diagnostic_status(), {
            'state': 'error', 'stage': 'parse_save', 'reason': 'os_error'})
        with patch.object(self.service, '_status_locked', return_value={'state': 'error'}):
            self.service._state = 'ready'
            self.assertEqual(self.service.diagnostic_status(), {
                'state': 'error', 'stage': 'status', 'reason': 'unavailable'})

    def test_participation_diagnostic_tracks_real_consent_requirements_without_work(self):
        candidate = {'id': IDENT, 'match': 'consistent_unverified'}
        status = {'state': 'ready', 'account_id': ACCOUNT, 'requires_selection': False,
                  'selected': {'id': IDENT, 'name': 'Fictif', 'account_id': ACCOUNT, 'ranking_consent': True},
                  'characters': [{'candidates': [candidate]}], 'snapshot_token': 'private-token',
                  'tracking_active': True, 'active_combat': True, 'change_blocked': True}
        self.service._state = 'ready'
        with patch.object(self.service, '_status_locked', return_value=status), \
             patch.object(self.service, '_schedule_bundle_reconcile') as reconcile:
            result = self.service.diagnostic_status(participation=True)
            for key in ('selected', 'snapshot_ready', 'tracking', 'combat', 'blocked', 'character_consent'):
                self.assertIs(result[key], True)
            for value in (IDENT, ACCOUNT, 'private-token', 'Fictif'):
                self.assertNotIn(value, repr(result))
            for changes, needs_selection in (
                ({'snapshot_token': ''}, False), ({'requires_selection': True}, True),
                ({'account_id': 'preview-account'}, True), ({'selected': None}, True),
                ({'characters': [{'candidates': [candidate, candidate]}]}, True),
                ({'characters': [{'candidates': [candidate]}] * 2}, True),
            ):
                with self.subTest(changes=changes), patch.dict(status, changes):
                    result = self.service.diagnostic_status(participation=True)
                    self.assertFalse(result['snapshot_ready'])
                    self.assertIs(result['requires_selection'], needs_selection)
            reconcile.assert_not_called()
        self.assertEqual(self.fake.calls, 0)

    def test_diagnostic_separates_saved_consent_from_current_save_without_previews(self):
        from application import character_consent
        with closing(sqlite3.connect(self.service.database_path)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES (?)', (IDENT,))
            character_consent.set_decision(db, IDENT, True)
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'name': 'Fictif'}
        observed = {'selected_id': IDENT, 'characters': [
            {'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}]}
        with patch.object(self.service, '_selected', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch('application.character_service.character_profiles.avatar_previews') as avatars, \
             patch('application.character_service.character_profiles.stats_previews') as stats:
            self.service._state = 'copy_error'
            failed = self.service.diagnostic_status(participation=True)
            self.assertIs(failed['character_consent'], True)
            self.assertIs(failed['snapshot_ready'], False)
            self.service._state, self.service._summary, self.service._token = 'ready', self.summary, 'private'
            ready = self.service.diagnostic_status(participation=True)
            self.assertIs(ready['character_consent'], True)
            self.assertIs(ready['snapshot_ready'], True)
            avatars.assert_not_called()
            stats.assert_not_called()

    def test_development_never_migrates_the_public_consent(self):
        self.service.namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service._scope = {'namespace': self.service.namespace}
        with patch('application.character_service._global_participation', side_effect=AssertionError('public state read')), \
             patch('application.character_service.character_consent.migrate_legacy') as migration:
            self.service._migrate_legacy_consent()
        migration.assert_not_called()

    def test_local_preview_never_infers_public_ranking_or_rich_consent(self):
        from application import character_consent, character_rich_consent
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300, 'main_weapon': None}
        observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                    'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                    'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 42}], 'selected_id': IDENT}
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES (?)', (IDENT,))
            character_consent.set_decision(db, IDENT, True)
            character_rich_consent.set_decision(db, IDENT, True, 'https://server.invalid', 'public-installation',
                                                encrypt=lambda value: value.encode('ascii'))
        self.service._state, self.service._summary = 'ready', self.summary
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed):
            result = self.service.status()
        self.assertIsNone(result['selected']['ranking_consent'])
        self.assertFalse(result['selected']['rich_consent']['decided'])
        self.assertFalse(result['characters'][0]['tracker_summary']['leaderboard'])

    def test_local_bootstrap_binds_historical_owner_without_mutating_public_protocol(self):
        from application import character_stats, character_consent
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        historical = IDENT
        current = '550e8400-e29b-41d4-a716-446655440001'
        values = {mode: character_stats._values({'victory': 1}) for mode in character_stats.MODES}
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
            db.executemany('INSERT INTO tracker_characters VALUES (?,?)', [(historical, b'first'), (current, b'second')])
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (current, 'associated', historical))
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)', (historical,))
            db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB, PRIMARY KEY(character_id,mode))')
            db.executemany('INSERT INTO tracker_character_stats VALUES (?,?,?)', [(historical, mode, b'cipher') for mode in character_stats.MODES])
            db.execute('CREATE TABLE leaderboard_character_protocol (sentinel TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES ('public-state')")
            db.execute('CREATE TABLE leaderboard_event_outbox (event_id TEXT)')
            db.execute("INSERT INTO leaderboard_event_outbox VALUES ('public-event')")
            character_consent.set_decision(db, historical, True)
            with patch('application.character_service.character_stats.snapshot', return_value=values), \
                 patch('application.leaderboard_characters._encode', side_effect=lambda value: b'local-baseline'):
                self.service._prepare_selected_scoped(db, current)
            self.assertEqual(db.execute('SELECT * FROM leaderboard_character_protocol').fetchall(), [('public-state',)])
            self.assertEqual(db.execute('SELECT * FROM leaderboard_event_outbox').fetchall(), [('public-event',)])
            self.assertEqual(db.execute('SELECT legacy_character_id,phase FROM ' + namespace.quoted('leaderboard_character_protocol')).fetchone(), (historical, 'pending'))
            self.assertIsNone(character_consent.decision(db, historical, namespace=namespace))
            self.assertTrue(character_consent.allowed(db, historical))
            db.rollback()

    def test_first_local_bootstrap_never_creates_historical_server_tables(self):
        import sys
        from application import character_stats
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        values = {mode: character_stats._values({'victory': 1}) for mode in character_stats.MODES}
        baseline = types.ModuleType('application.leaderboard_baseline')
        baseline._snapshot = lambda db: values
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (IDENT, b'fixture'))
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (IDENT, 'none', None))
            with patch.dict(sys.modules, {'application.leaderboard_baseline': baseline}), \
                 patch('application.character_stats._encrypt', side_effect=lambda value: value.encode()), \
                 patch('application.character_stats._decrypt', side_effect=lambda value: value), \
                 patch('application.leaderboard_characters._encode', return_value=b'local-baseline'):
                self.service._prepare_selected_scoped(db, IDENT)
            self.assertEqual(db.execute('SELECT character_id FROM tracker_character_legacy_stats').fetchone(), (IDENT,))
            self.assertEqual(db.execute('SELECT legacy_character_id FROM ' + namespace.quoted('leaderboard_character_protocol')).fetchone(), (IDENT,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_protocol'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_match_state'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_event_outbox'").fetchone())
            db.rollback()

    def test_offline_first_profile_creates_only_local_stats_without_network_consent(self):
        import sys
        from application import character_stats
        namespace = LeaderboardNamespace.offline()
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        values = {mode: character_stats._values({'victory': 1}) for mode in character_stats.MODES}
        baseline = types.ModuleType('application.leaderboard_baseline')
        baseline._snapshot = lambda db: values
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (IDENT, b'fixture'))
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (IDENT, 'none', None))
            with patch.dict(sys.modules, {'application.leaderboard_baseline': baseline}), \
                 patch('application.character_stats._encrypt', side_effect=lambda value: value.encode()), \
                 patch('application.character_stats._decrypt', side_effect=lambda value: value):
                self.service._prepare_selected_scoped(db, IDENT)
                self.assertEqual(character_stats.selected_character(db, namespace=namespace), IDENT)
            self.assertEqual(db.execute('SELECT character_id FROM tracker_character_legacy_stats').fetchone(), (IDENT,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('leaderboard_character_protocol'),)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('leaderboard_character_consent'),)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_protocol'").fetchone())
            db.rollback()
        with self.assertRaisesRegex(CharacterServiceError, 'not_configured'):
            self.service.set_consent({'character_id': IDENT, 'consent': True, 'snapshot_token': 'fixture'})

    def test_offline_selection_never_records_ranking_or_enriched_consent(self):
        namespace = LeaderboardNamespace.offline()
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        ready = self.service.refresh()
        fake_db = object()
        def select(path, summary, slot, **kwargs):
            kwargs['on_selected'](fake_db, IDENT)
            return IDENT
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch.object(self.service, '_prepare_selected_scoped') as prepare, \
             patch('application.character_service.character_consent.set_decision') as consent, \
             patch('application.character_service.character_rich_consent.set_decision') as rich:
            result = self.service.select(self.request(ready))
            self.assertTrue(result['success'])
            prepare.assert_called_once_with(fake_db, IDENT)
            consent.assert_not_called()
            rich.assert_not_called()
            request = self.request(ready)
            request['ranking_consent'] = True
            with self.assertRaisesRegex(CharacterServiceError, 'not_configured'):
                self.service.select(request)

    def test_local_bootstrap_refuses_active_match_of_other_origin(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY, payload BLOB)')
            db.execute('INSERT INTO tracker_characters VALUES (?,?)', (IDENT, b'fixture'))
            db.execute('CREATE TABLE tracker_character_selection (id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_selection VALUES (1,?,?,?)', (IDENT, 'associated', IDENT))
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES (1,?)', (IDENT,))
            db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB, PRIMARY KEY(character_id,mode))')
            db.execute('CREATE TABLE tracker_character_match_state (mode TEXT, active_character_id TEXT, last_no_result_character_id TEXT)')
            db.execute('INSERT INTO tracker_character_match_state VALUES (?,?,NULL)', ('Arena', IDENT))
            with self.assertRaisesRegex(ValueError, 'active_match'):
                self.service._prepare_selected_scoped(db, IDENT)
            db.rollback()

    def test_local_rich_consent_reads_identity_on_the_same_write_transaction(self):
        from application import character_consent, character_rich_consent
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace = namespace
        self.service._scope = {'namespace': namespace}
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300, 'main_weapon': None}
        observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                    'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                    'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 42}], 'selected_id': IDENT}
        path = self.root / 'isolated.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES (?)', (IDENT,))
            character_consent.set_decision(db, IDENT, True, namespace=namespace)
            db.execute('CREATE TABLE ' + namespace.quoted('online_leaderboard') +
                       ' (id INTEGER PRIMARY KEY, enabled INTEGER, uuid TEXT, token BLOB, delete_pending INTEGER, server_url TEXT, event_permission INTEGER)')
            db.execute('INSERT INTO ' + namespace.quoted('online_leaderboard') + ' VALUES (1,1,?,?,0,?,1)',
                       ('local-installation', b'local-token', namespace.origin))
        ready = self.service.refresh()
        calls = []
        def settings(*, namespace, connection):
            calls.append(connection)
            self.assertIsInstance(connection, sqlite3.Connection)
            self.assertTrue(connection.in_transaction)
            # A second writer really would block; read through the existing
            # transaction instead of opening an initializing connection.
            with closing(sqlite3.connect(path, timeout=.01)) as other:
                with self.assertRaises(sqlite3.OperationalError):
                    other.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT enabled,uuid,token,delete_pending,server_url FROM ' +
                                     namespace.quoted('online_leaderboard') + ' WHERE id=1').fetchone()
            return bool(row[0]), row[1], row[2], bool(row[3]), row[4]
        self.ranking._settings = settings
        self.ranking._base_url = lambda: namespace.origin
        self.ranking._db = Mock(side_effect=AssertionError('must not initialize through a second connection'))
        self.ranking.start_sync = Mock(side_effect=AssertionError('namespace is not active at runtime'))
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.selected_on_connection', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch('application.secur.encrypt_value', side_effect=lambda value: value):
            result = self.service._reconcile_bundle_once()
        self.assertTrue(result)
        self.assertEqual(len(calls), 1)
        self.ranking._db.assert_not_called()
        self.ranking.start_sync.assert_not_called()
        with closing(sqlite3.connect(path)) as db:
            self.assertTrue(character_rich_consent.decision(db, IDENT, namespace=namespace)['allowed'])
            self.assertFalse(character_rich_consent.decision(db, IDENT)['decided'])

    def test_local_ranking_consent_freezes_before_recording_in_same_transaction(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace, self.service._scope = namespace, {'namespace': namespace}
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif', 'level': 42}
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                    'known_characters': [], 'selected_id': IDENT}
        ready = self.service.refresh()
        # A changed auxiliary save-folder file must not reject consent for
        # the same independently validated ER0000.sl2 contents.
        self.fake.fingerprint = 'auxiliary file changed'
        seen = []
        def freeze(db, ident):
            self.assertTrue(db.in_transaction)
            seen.append(('freeze', db, ident))
        def grant(db, ident, value, **scope):
            self.assertEqual(seen, [('freeze', db, ident)])
            self.assertTrue(value)
            self.assertEqual(scope, {'namespace': namespace})
            seen.append(('consent', db, ident))
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.selected_on_connection', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch.object(self.service, '_prepare_selected_scoped'), \
             patch.object(self.service, '_freeze_legacy_for_local_consent', side_effect=freeze), \
             patch('application.character_service.character_consent.set_decision', side_effect=grant), \
             patch.object(self.service, '_status_locked', return_value={}):
            result = self.service.set_consent({'character_id': IDENT, 'consent': True,
                                               'snapshot_token': ready['snapshot_token']})
        self.assertTrue(result['success'])
        self.assertEqual([item[0] for item in seen], ['freeze', 'consent'])

    def test_service_revoke_and_regrant_invalidates_pending_ping(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace, self.service._scope = namespace, {'namespace': namespace}
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif', 'level': 42}
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                    'known_characters': [], 'selected_id': IDENT}
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES(?)', (IDENT,))
        ready = self.service.refresh()
        invalidations = []
        def invalidate():
            self.assertTrue(self.ranking._CHARACTER_SELECTION_LOCK.locked())
            invalidations.append(1)
        history = types.SimpleNamespace(invalidate_peer_ping_authorization=invalidate)
        with patch.dict('sys.modules', {'application.steam_history': history}), \
             patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.selected_on_connection', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch.object(self.service, '_prepare_selected_scoped'), \
             patch.object(self.service, '_freeze_legacy_for_local_consent'), \
             patch.object(self.service, '_status_locked', return_value={}):
            request = {'character_id': IDENT, 'consent': False, 'snapshot_token': ready['snapshot_token']}
            self.service.set_consent(request)
            self.assertEqual(invalidations, [1])
            request['consent'] = True
            self.service.set_consent(request)
            self.assertEqual(invalidations, [1, 1])

    def test_selection_revoke_and_regrant_invalidates_pending_ping(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace, self.service._scope = namespace, {'namespace': namespace}
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db, db:
            db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO tracker_characters VALUES(?)', (IDENT,))
        invalidations = []
        def invalidate():
            self.assertTrue(self.ranking._CHARACTER_SELECTION_LOCK.locked())
            invalidations.append(1)
        def select(path, summary, slot, **kwargs):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                kwargs['on_selected'](db, IDENT)
            return IDENT
        history = types.SimpleNamespace(invalidate_peer_ping_authorization=invalidate)
        ready = self.service.refresh()
        with patch.dict('sys.modules', {'application.steam_history': history}), \
             patch('application.character_service.character_profiles.select', side_effect=select), \
             patch.object(self.service, '_prepare_selected_scoped'), \
             patch.object(self.service, '_freeze_legacy_for_local_consent'), \
             patch.object(self.service, '_status_locked', return_value={}):
            for consent in (False, True):
                request = self.request(ready)
                request['ranking_consent'] = consent
                self.service.select(request)
                self.assertEqual(len(invalidations), 1 if not consent else 2)
        self.assertEqual(invalidations, [1, 1])

    def test_local_selection_with_consent_freezes_before_recording(self):
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        self.service.namespace, self.service._scope = namespace, {'namespace': namespace}
        ready = self.service.refresh()
        request = self.request(ready)
        request['ranking_consent'] = True
        seen = []
        def select(path, summary, slot, **kwargs):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                kwargs['on_selected'](db, IDENT)
            return IDENT
        def freeze(db, ident):
            self.assertTrue(db.in_transaction)
            seen.append(('freeze', db, ident))
        def grant(db, ident, value, **scope):
            self.assertEqual(seen, [('freeze', db, ident)])
            self.assertTrue(value)
            seen.append(('consent', db, ident))
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch.object(self.service, '_prepare_selected_scoped'), \
             patch.object(self.service, '_freeze_legacy_for_local_consent', side_effect=freeze), \
             patch('application.character_service.character_consent.set_decision', side_effect=grant), \
             patch.object(self.service, '_status_locked', return_value={}):
            result = self.service.select(request)
        self.assertTrue(result['success'])
        self.assertEqual([item[0] for item in seen], ['freeze', 'consent'])

    def test_retry_and_no_implicit_choice_for_multiple_accounts(self):
        self.fake.failures = ['copy_unavailable']
        self.assertEqual(self.service.refresh()['state'], 'ready')
        self.assertEqual(self.fake.calls, 2)
        self.fake.available.append('76561197960265730')
        before = self.fake.calls
        self.assertEqual(self.service.refresh()['state'], 'account_selection_required')
        self.assertEqual(self.fake.calls, before)

    def test_browsing_other_account_preserves_only_the_confirmed_profile(self):
        other = '76561197960265730'
        self.fake.available.append(other)
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300, 'main_weapon': None}
        self.selected.stop()
        self.selected = patch('application.character_service.character_profiles.selected', return_value=saved)
        self.selected.start()
        self.addCleanup(self.selected.stop)
        self.observe.stop()
        def observe(_db, summary):
            same = str(summary.steam_id) == ACCOUNT
            return {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                    'starting_class': 'samurai', 'main_weapon': None,
                                    'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}] if same else []}],
                    'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 42}],
                    'selected_id': IDENT, 'legacy_association_required': False}
        self.observe = patch('application.character_service.character_profiles.observe', side_effect=observe)
        self.observe.start()
        self.addCleanup(self.observe.stop)
        notices = []
        self.service._on_selection_status = notices.append
        self.assertFalse(self.service.refresh(ACCOUNT)['requires_selection'])
        other_summary = SaveSummary(int(other), (CharacterSummary(0, 'Autre', 12, 'samurai', 100),))
        self.service.parse = lambda data: other_summary
        preview = self.service.refresh(other)
        self.assertFalse(preview['requires_selection'])
        self.assertTrue(preview['preview_requires_selection'])
        self.assertEqual(preview['account_id'], other)
        self.assertFalse(self.service.status()['requires_selection'])
        self.assertEqual(self.service._tracking_status_locked()['account_id'], ACCOUNT)
        self.assertFalse(self.service._tracking_status_locked()['requires_selection'])
        self.assertFalse(notices[-1]['requires_selection'])

        # A newly incompatible active character must still require selection,
        # even though a previously valid snapshot was retained for tracking.
        def incompatible(db, summary):
            value = observe(db, summary)
            for character in value['characters']:
                character['candidates'] = []
            return value
        with patch('application.character_service.character_profiles.observe', side_effect=incompatible):
            self.assertTrue(self.service.status()['requires_selection'])

        # A failed preview must not invalidate the verified account, but a
        # failed refresh of the verified account must still block tracking.
        self.fake.failures = ['copy_unavailable'] * 3
        with patch('application.character_service.time.sleep'):
            failed_preview = self.service.refresh(other)
        self.assertEqual(failed_preview['state'], 'copy_error')
        self.assertFalse(failed_preview['requires_selection'])
        self.assertFalse(self.service.status()['requires_selection'])
        self.assertFalse(self.service._tracking_status_locked()['requires_selection'])
        self.fake.failures = ['copy_unavailable'] * 3
        with patch('application.character_service.time.sleep'):
            self.assertEqual(self.service.refresh(ACCOUNT)['state'], 'copy_error')
        self.assertEqual(self.service._tracking_status_locked()['state'], 'copy_error')

        # A failed account enumeration on an implicit refresh is also an
        # attempted refresh of the confirmed account, not a harmless preview.
        self.service.parse = lambda data: self.summary
        self.assertFalse(self.service.refresh(ACCOUNT)['requires_selection'])
        with patch.object(self.fake, 'accounts', side_effect=SnapshotError('source_unavailable')):
            self.assertEqual(self.service.refresh()['state'], 'copy_error')
        self.assertEqual(self.service._tracking_status_locked()['state'], 'copy_error')

        # Database errors must fail closed even when a confirmed snapshot exists.
        self.assertFalse(self.service.refresh(ACCOUNT)['requires_selection'])
        with patch.object(self.service, '_selected', side_effect=sqlite3.OperationalError('unavailable')):
            self.assertEqual(self.service._tracking_status_locked()['state'], 'error')

    def test_optional_usage_notification_follows_fresh_status_and_fails_open(self):
        seen = []
        self.service._on_selection_status = lambda status: seen.append((status['state'], status['requires_selection']))
        ready = self.service.refresh()
        self.assertEqual(seen[-1], ('ready', True))
        self.save.write_bytes(b'changed after selection was displayed')
        with self.assertRaisesRegex(CharacterServiceError, 'stale_snapshot'):
            self.service.select(self.request(ready))
        self.assertEqual(seen[-1], ('stale_snapshot', True))
        self.service._on_selection_status = lambda status: (_ for _ in ()).throw(OSError('instrumentation'))
        self.assertEqual(self.service.refresh()['state'], 'ready')

    def test_real_profile_validation_accepts_two_classes_in_same_save(self):
        # Use the real profile validation/observation path rather than the
        # service fixtures' mocked profile functions.
        self.selected.stop()
        self.verify_legacy.stop()
        self.observe.stop()
        self.summary = SaveSummary(int(ACCOUNT), (
            CharacterSummary(0, 'Premier fictif', 42, 'samurai', 300),
            CharacterSummary(1, 'Second fictif', 7, 'idus_knight', 100, 67530000),
        ))
        status = self.service.refresh()
        self.assertEqual(status['state'], 'ready')
        self.assertEqual([char['starting_class'] for char in status['characters']],
                         ['samurai', 'idus_knight'])
        self.assertEqual([char['seconds_played'] for char in status['characters']], [300, 100])
        self.assertEqual(status['characters'][1]['main_weapon_labels']['fra'], "Épée d'Idus")

    def test_character_status_includes_only_its_safe_local_avatar(self):
        with patch('application.character_service.character_profiles.avatar_previews', return_value={0: 'safe-jpeg'}):
            result = self.service.refresh()
        self.assertEqual(result['characters'][0]['avatar'], 'safe-jpeg')
        self.assertNotIn('avatar', result['selected'] or {})

    def test_status_exposes_names_for_each_weapon_and_selected_character(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300,
                 'main_weapon': 6011125}
        observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                    'main_weapon': 6011125,
                                    'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
                    'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 42}],
                    'selected_id': IDENT}
        labels = {'fra': 'Arme fictive +25', 'eng': 'Fictional weapon +25'}
        self.service._state, self.service._summary = 'ready', self.summary
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch('application.character_service.weapon_names.names', return_value=labels):
            status = self.service.status()
        self.assertEqual(status['selected']['main_weapon_labels'], labels)
        self.assertEqual(status['characters'][0]['main_weapon_labels'], labels)
        self.assertNotIn('main_weapon_labels', saved)

    def test_missing_weapon_catalog_does_not_block_selection(self):
        with patch('application.character_service.weapon_names.names', side_effect=OSError('missing catalogue')):
            status = self.service.refresh()
        self.assertEqual(status['state'], 'ready')
        self.assertEqual(status['characters'][0]['main_weapon_labels'], {})

    def test_known_equipped_weapon_uses_local_translations_in_status(self):
        observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                    'main_weapon': 6011125, 'candidates': []}],
                    'known_characters': [], 'selected_id': None}
        self.service._state, self.service._summary = 'ready', self.summary
        with patch('application.character_service.character_profiles.observe', return_value=observed):
            status = self.service.status()
        labels = status['characters'][0]['main_weapon_labels']
        self.assertEqual(labels['fra'], 'Aiguille sanctechair sanguine +25')
        self.assertEqual(labels['eng'], 'Blood Godskin Stitcher +25')

    def test_changed_weapon_is_refreshed_even_without_level_or_time_change(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300,
                 'main_weapon': None}
        summary = SaveSummary(int(ACCOUNT), (CharacterSummary(0, 'Fictif', 42, 'samurai', 300, 6011125),))
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}]}
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(summary, observed)
        select.assert_called_once()
        self.assertEqual(select.call_args.kwargs['existing_id'], IDENT)

    def test_avatar_collision_is_refreshed_when_only_the_other_slot_changes(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'نورLuna',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300, 'main_weapon': None}
        first = CharacterSummary(0, 'نورLuna', 42, 'samurai', 300)
        other = CharacterSummary(1, 'Lunaنور', 42, 'samurai', 600)
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}]}
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(SaveSummary(int(ACCOUNT), (first, other)), observed)
            select.assert_called_once()
            select.reset_mock()
            saved['avatar_name_ambiguous'] = True
            self.service._update_selected_if_safe(SaveSummary(int(ACCOUNT), (first,)), observed)
            select.assert_called_once()

    def test_unreadable_avatar_does_not_block_character_selection(self):
        with patch('application.character_service.character_profiles.avatar_previews', side_effect=sqlite3.Error('unreadable')):
            result = self.service.refresh()
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['characters'][0]['avatar'], '')

    def test_status_exposes_only_the_previews_provided_for_each_slot(self):
        counters = {'Arena': {'victory': 1, 'defeat': 0, 'egality': 0, 'combats': 1},
                    'Invasion': {'victory': 0, 'defeat': 0, 'egality': 0, 'combats': 0},
                    'Defense': {'victory': 0, 'defeat': 0, 'egality': 0, 'combats': 0}}
        with patch('application.character_service.character_profiles.stats_previews', return_value={0: counters}):
            result = self.service.refresh()
        self.assertEqual(result['characters'][0]['stats'], counters)
        self.assertEqual(result['characters'][0]['tracker_summary'],
                         {'tracker_seconds': None, 'leaderboard': None, 'combats': 1})
        with patch('application.character_service.character_profiles.stats_previews', side_effect=sqlite3.Error('unreadable')):
            result = self.service.refresh()
        self.assertEqual(result['state'], 'ready')
        self.assertIsNone(result['characters'][0]['stats'])

    def test_compact_summary_never_attributes_an_ambiguous_profile(self):
        counters = {'Arena': {'combats': 3}, 'Invasion': {'combats': 4}, 'Defense': {'combats': 2}}
        candidate = {'id': IDENT, 'match': 'consistent_unverified'}
        observed = {'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                                     'candidates': [candidate]}],
                    'known_characters': [], 'selected_id': IDENT}
        with patch('application.character_service.character_profiles.observe', return_value=observed), \
             patch('application.character_service.character_profiles.stats_previews', return_value={0: counters}), \
             patch('application.character_service._leaderboard_previews', return_value=(True, {IDENT})), \
             patch('application.character_service.character_consent.decision', return_value=True), \
             patch('application.character_service.usage_metrics.character_seconds', return_value=123) as duration:
            result = self.service.refresh()
            self.assertEqual(result['characters'][0]['tracker_summary'],
                             {'tracker_seconds': 123, 'leaderboard': True, 'combats': 9})
            duration.assert_called_with(IDENT)
            observed['characters'][0]['candidates'].append({'id': 'other', 'match': 'ambiguous'})
            duration.reset_mock()
            result = self.service.status()
            self.assertIsNone(result['characters'][0]['tracker_summary']['tracker_seconds'])
            self.assertIsNone(result['characters'][0]['tracker_summary']['leaderboard'])
            duration.assert_not_called()

    def test_character_routes_disable_caching_of_profile_images(self):
        from flask import Flask
        from application.character_service import register_routes
        app = Flask(__name__)
        register_routes(app, self.service)
        client = app.test_client()
        self.assertEqual(client.get('/characters/status').headers.get('Cache-Control'), 'no-store')
        self.assertEqual(client.post('/characters/refresh', json={}).headers.get('Cache-Control'), 'no-store')

    def test_rejects_wrong_internal_account_and_does_not_offer_old_snapshot(self):
        ready = self.service.refresh()
        self.assertEqual(ready['state'], 'ready')
        self.service.parse = lambda data: SaveSummary(int(ACCOUNT) + 1, self.summary.characters)
        bad = self.service.refresh()
        self.assertEqual(bad['state'], 'unsupported_save')
        self.assertNotIn('snapshot_token', bad)
        with self.assertRaisesRegex(CharacterServiceError, 'stale_snapshot'):
            self.service.select(self.request(ready))

    def test_token_and_copied_bytes_revalidated_before_selection(self):
        ready = self.service.refresh()
        self.save.write_bytes(b'changed after viewing')
        with self.assertRaisesRegex(CharacterServiceError, 'stale_snapshot'):
            self.service.select(self.request(ready))
        self.assertFalse(self.tracking.monitor_lock.locked())
        self.assertEqual(self.service.status()['state'], 'stale_snapshot')

    def test_recovery_failure_between_gate_and_lock_blocks_selection(self):
        ready = self.service.refresh()
        with patch('application.character_service.character_recovery.startup_error', side_effect=[None, 'character_recovery_error']):
            with self.assertRaisesRegex(CharacterServiceError, 'character_recovery_error'):
                self.service.select(self.request(ready))
        self.assertFalse(self.tracking.monitor_lock.locked())

    def test_auxiliary_save_file_change_does_not_invalidate_selection(self):
        ready = self.service.refresh()
        self.fake.fingerprint = 'auxiliary file changed'
        with patch('application.character_service.character_profiles.select', return_value=IDENT) as select:
            self.assertTrue(self.service.select(self.request(ready))['success'])
            select.assert_called_once()

    def test_auxiliary_save_file_change_does_not_block_automatic_association(self):
        ready = self.service.refresh()
        self.assertEqual(ready['state'], 'ready')
        self.fake.fingerprint = 'auxiliary file changed'
        with patch('application.character_service.character_profiles.legacy_unique_slot', return_value=0), \
             patch('application.character_service.character_profiles.select', return_value=IDENT) as select:
            self.service._auto_associate_legacy(self.summary)
            select.assert_called_once()
            self.assertTrue(select.call_args.kwargs['automatic_legacy'])

    def test_failed_fresh_copy_invalidates_the_previously_presented_choice(self):
        ready = self.service.refresh()
        self.fake.failures = ['copy_unavailable']
        with self.assertRaisesRegex(CharacterServiceError, 'stale_snapshot'):
            self.service.select(self.request(ready))
        self.assertEqual(self.service.status()['state'], 'stale_snapshot')
        self.assertFalse(self.tracking.monitor_lock.locked())
        self.assertFalse(self.ranking._CHARACTER_SELECTION_LOCK.locked())

    def test_refuses_tracking_or_synchronization_without_releasing_foreign_locks(self):
        ready = self.service.refresh()
        self.tracking.run_monitor = True
        with self.assertRaisesRegex(CharacterServiceError, 'tracking_running'):
            self.service.select(self.request(ready))
        self.tracking.run_monitor = False
        self.ranking._RUNNING = True
        with self.assertRaisesRegex(CharacterServiceError, 'busy'):
            self.service.select(self.request(ready))
        self.assertFalse(self.tracking.monitor_lock.locked())

    def test_first_choice_requires_explicit_legacy_confirmation_even_without_local_scores(self):
        ready = self.service.refresh()
        self.assertTrue(ready['legacy_association_required'])
        request = self.request(ready)
        request['associate_legacy'] = False
        with self.assertRaisesRegex(CharacterServiceError, 'legacy_association_required'):
            self.service.select(request)
        self.assertFalse(self.tracking.monitor_lock.locked())
        self.assertFalse(self.ranking._CHARACTER_SELECTION_LOCK.locked())

    def test_explicit_legacy_rename_confirmation_reaches_transactional_selection(self):
        ready = self.service.refresh()
        request = self.request(ready)
        request.update(confirm_legacy_rename=True, legacy_name_confirmation='Ancien pseudo')
        with patch('application.character_service.character_profiles.select', return_value=IDENT) as select:
            self.assertTrue(self.service.select(request)['success'])
        self.assertTrue(select.call_args.kwargs['confirm_legacy_rename'])
        self.assertEqual(select.call_args.kwargs['legacy_name_confirmation'], 'Ancien pseudo')

    def test_initial_mismatch_returns_original_name_without_caching(self):
        from flask import Flask
        from application.character_profiles import CharacterProfileError
        from application.character_service import register_routes
        ready = self.service.refresh()
        app = Flask(__name__)
        register_routes(app, self.service)
        with patch('application.character_service.character_profiles.select', side_effect=CharacterProfileError('legacy_name_mismatch')), \
             patch('application.character_service.character_profiles.legacy_name_for_confirmation', return_value='<img src=x>'):
            response = app.test_client().post('/characters/select', json=self.request(ready))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json(), {'error': 'legacy_name_mismatch', 'legacy_name': '<img src=x>'})
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')

    def test_legacy_rename_rejects_invalid_confirmation_types_before_selection(self):
        ready = self.service.refresh()
        for extra in ({'confirm_legacy_rename': 'yes'}, {'legacy_name_confirmation': 7},
                      {'legacy_name_confirmation': 'x' * 129}):
            with self.subTest(extra=extra):
                request = self.request(ready)
                request.update(extra)
                with self.assertRaisesRegex(CharacterServiceError, 'invalid_request'):
                    self.service.select(request)

    def test_explicit_choice_uses_one_callback_and_releases_all_locks(self):
        ready = self.service.refresh()
        seen = []
        steam = types.SimpleNamespace(character_changed=Mock())
        counts = types.SimpleNamespace(invalidate=Mock())
        fake_db = types.SimpleNamespace(execute=lambda query: types.SimpleNamespace(fetchone=lambda: None))
        def select(path, summary, slot, **kwargs):
            self.assertTrue(self.tracking.monitor_lock.locked())
            self.assertTrue(self.ranking._START_LOCK.locked())
            self.assertTrue(self.ranking._CHARACTER_SELECTION_LOCK.locked())
            kwargs['on_selected'](fake_db, IDENT)
            return IDENT
        with patch.object(self.tracking, 'steam_history', steam, create=True), \
             patch.object(self.tracking, 'steam_encounter_counts', counts, create=True), \
             patch('application.character_service.character_profiles.select', side_effect=select), \
             patch('application.legacy_interrupted_match.park_for_first_selection') as park, \
             patch('application.character_service.leaderboard_characters.state', return_value=None), \
             patch('application.character_service.character_stats.legacy_snapshot', side_effect=lambda db, ident: seen.append(('legacy', ident))), \
             patch('application.character_service.leaderboard_characters.stage', side_effect=lambda db, ident: seen.append(('stage', ident))), \
             patch('application.character_service.character_consent.set_decision') as consent, \
             patch('application.character_service.character_rich_consent.set_decision') as rich_consent, \
             patch('application.character_service.character_bundle_consent.withdraw') as bundle_withdraw:
            result = self.service.select(self.request(ready))
        self.assertTrue(result['success'])
        park.assert_called_once_with(fake_db, IDENT)
        steam.character_changed.assert_called_once_with()
        counts.invalidate.assert_called_once_with()
        consent.assert_called_once_with(fake_db, IDENT, False)
        rich_consent.assert_called_once_with(fake_db, IDENT, False)
        bundle_withdraw.assert_called_once_with(fake_db, IDENT)
        self.assertEqual(seen, [('legacy', IDENT), ('stage', IDENT)])
        self.assertFalse(self.tracking.monitor_lock.locked())
        self.assertFalse(self.ranking._START_LOCK.locked())
        self.assertFalse(self.ranking._CHARACTER_SELECTION_LOCK.locked())

    def test_selection_without_ranking_decision_never_grants_consent(self):
        from application import character_consent

        ready = self.service.refresh()
        request = self.request(ready)
        del request['ranking_consent']
        def select(path, summary, slot, **kwargs):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE tracker_characters (id TEXT PRIMARY KEY)')
                db.execute('INSERT INTO tracker_characters VALUES (?)', (IDENT,))
                kwargs['on_selected'](db, IDENT)
            return IDENT
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch.object(self.service, '_prepare_selected'), \
             patch('application.character_service.character_consent.set_decision') as decision:
            result = self.service.select(request)
        self.assertTrue(result['success'])
        decision.assert_not_called()
        with closing(sqlite3.connect(self.root / 'isolated.db')) as db:
            self.assertIsNone(character_consent.decision(db, IDENT))
            self.assertFalse(character_consent.allowed(db, IDENT))

    def test_reselecting_same_character_keeps_live_peer_state(self):
        ready = self.service.refresh()
        steam = types.SimpleNamespace(character_changed=Mock())
        counts = types.SimpleNamespace(invalidate=Mock())
        with patch.object(self.tracking, 'steam_history', steam, create=True), \
             patch.object(self.tracking, 'steam_encounter_counts', counts, create=True), \
             patch.object(self.service, '_selected', return_value={'id':IDENT}), \
             patch.object(self.service, '_status_locked', return_value={}), \
             patch('application.character_service.character_profiles.select', return_value=IDENT):
            result = self.service.select(self.request(ready))
        self.assertTrue(result['success'])
        steam.character_changed.assert_not_called()
        counts.invalidate.assert_not_called()

    def test_persisted_unfinished_match_blocks_attribution(self):
        ready = self.service.refresh()
        class MatchDB:
            def execute(self, query):
                match = 'tracker_character_match_state' in query
                return types.SimpleNamespace(fetchone=lambda: (1,) if match else None)
        def select(path, summary, slot, **kwargs):
            kwargs['on_selected'](MatchDB(), IDENT)
            self.fail('An unfinished match must refuse the selection')
        with patch('application.character_service.character_profiles.select', side_effect=select), \
             patch('application.legacy_interrupted_match.park_for_first_selection'), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}):
            with self.assertRaisesRegex(CharacterServiceError, 'active_match'):
                self.service.select(self.request(ready))
        self.assertFalse(self.tracking.monitor_lock.locked())
        self.assertFalse(self.ranking._CHARACTER_SELECTION_LOCK.locked())

    def test_reader_failure_never_offers_a_snapshot(self):
        self.service.parse = lambda data: (_ for _ in ()).throw(SaveFormatError('unsupported'))
        self.assertEqual(self.service.refresh()['state'], 'unsupported_save')
        self.assertIsNone(self.service._token)

    def test_matching_selected_details_refresh_only_when_tracking_is_stopped(self):
        selected = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                    'level': 41, 'starting_class': 'samurai', 'seconds_played': 200}
        self.selected.stop()
        self.observe.stop()
        self.selected = patch('application.character_service.character_profiles.selected', return_value=selected)
        self.observe = patch('application.character_service.character_profiles.observe', return_value={
            'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42, 'starting_class': 'samurai',
                            'main_weapon': None, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
            'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 41}],
            'selected_id': IDENT, 'legacy_association_required': False})
        self.selected.start()
        self.observe.start()
        self.addCleanup(self.selected.stop)
        self.addCleanup(self.observe.stop)
        self.tracking.run_monitor = True
        with patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.select') as select:
            status = self.service.refresh()
            self.assertTrue(status['profile_refresh_pending'])
            self.assertFalse(status['requires_selection'])
            select.assert_not_called()
            self.tracking.run_monitor = False
            with patch('application.character_service.character_recovery.startup_error', return_value='character_recovery_error'):
                status = self.service.refresh()
                self.assertTrue(status['profile_refresh_pending'])
                self.assertTrue(status['change_blocked'])
                select.assert_not_called()
            status = self.service.refresh()
            self.assertFalse(status['profile_refresh_pending'])
            select.assert_called_once()
            self.assertEqual(select.call_args.kwargs['existing_id'], IDENT)

    def test_ambiguous_reused_slot_never_updates_saved_profile(self):
        self.selected.stop()
        self.observe.stop()
        self.selected = patch('application.character_service.character_profiles.selected', return_value={
            'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Ancien', 'level': 713,
            'starting_class': 'samurai', 'seconds_played': 999})
        self.observe = patch('application.character_service.character_profiles.observe', return_value={
            'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                            'candidates': [{'id': IDENT, 'match': 'ambiguous'}]}],
            'known_characters': [{'id': IDENT, 'name': 'Ancien', 'level': 713}],
            'selected_id': IDENT, 'legacy_association_required': False})
        self.selected.start()
        self.observe.start()
        self.addCleanup(self.selected.stop)
        self.addCleanup(self.observe.stop)
        with patch('application.character_service.character_profiles.select') as select:
            status = self.service.refresh()
            self.assertTrue(status['requires_selection'])
            self.assertFalse(status['profile_refresh_pending'])
            select.assert_not_called()

    def test_resolved_name_disagreement_clears_ack_after_tracking_stops(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300, 'main_weapon': None,
                 'name_mismatch_ack': 'prior-confirmation'}
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}]}
        self.tracking.run_monitor = True
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(self.summary, observed)
            self.assertTrue(self.service._profile_refresh_pending)
            select.assert_not_called()
            self.tracking.run_monitor = False
            self.service._update_selected_if_safe(self.summary, observed)
            select.assert_called_once()
            self.assertEqual(select.call_args.kwargs['existing_id'], IDENT)
            self.assertFalse(select.call_args.kwargs['confirm_ambiguous'])

    def test_only_verified_legacy_profile_can_fill_previously_unknown_class(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': None, 'seconds_played': 300, 'main_weapon': None}
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'ambiguous'}]}]}
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.verify_selected_legacy', return_value=(True, False)), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.verified_legacy_character', return_value=IDENT), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(self.summary, observed)
            select.assert_called_once()
            self.assertTrue(select.call_args.kwargs['confirm_ambiguous'])
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.verified_legacy_character', return_value=None), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(self.summary, observed)
            select.assert_not_called()

    def test_legacy_mismatch_requires_a_new_selection_even_when_save_is_consistent(self):
        from application.character_profiles import CharacterProfileError
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300}
        self.selected.stop()
        self.observe.stop()
        self.verify_legacy.stop()
        self.selected = patch('application.character_service.character_profiles.selected', return_value=saved)
        self.observe = patch('application.character_service.character_profiles.observe', return_value={
            'characters': [{'slot_index': 0, 'name': 'Fictif', 'level': 42,
                            'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}],
            'known_characters': [{'id': IDENT, 'name': 'Fictif', 'level': 42}],
            'selected_id': IDENT})
        self.verify_legacy = patch('application.character_service.character_profiles.verify_selected_legacy',
                                   side_effect=CharacterProfileError('legacy_name_mismatch'))
        self.selected.start(); self.observe.start(); self.verify_legacy.start()
        self.addCleanup(self.selected.stop); self.addCleanup(self.observe.stop); self.addCleanup(self.verify_legacy.stop)
        with patch('application.character_service.character_profiles.select') as select:
            status = self.service.refresh()
            self.assertTrue(status['requires_selection'])
            self.assertEqual(status['legacy_error'], 'legacy_name_mismatch')
            select.assert_not_called()

    def test_missing_legacy_avatar_is_recovered_even_when_details_unchanged(self):
        saved = {'id': IDENT, 'account_id': ACCOUNT, 'slot_index': 0, 'name': 'Fictif',
                 'level': 42, 'starting_class': 'samurai', 'seconds_played': 300}
        observed = {'characters': [{'slot_index': 0, 'candidates': [{'id': IDENT, 'match': 'consistent_unverified'}]}]}
        with patch('application.character_service.character_profiles.selected', return_value=saved), \
             patch('application.character_service.character_profiles.verify_selected_legacy', return_value=(True, True)), \
             patch('application.character_service.leaderboard_characters.state', return_value={'phase': 'pending'}), \
             patch('application.character_service.character_profiles.select') as select:
            self.service._update_selected_if_safe(self.summary, observed)
            select.assert_called_once()
            self.assertEqual(select.call_args.kwargs['existing_id'], IDENT)
            self.assertFalse(self.service._profile_refresh_pending)


if __name__ == '__main__':
    unittest.main()
