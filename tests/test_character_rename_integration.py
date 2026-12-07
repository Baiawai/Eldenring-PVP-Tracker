"""Exercise confirmed legacy renames and retry-safe synchronization on a copy."""
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from application import character_consent, character_profiles, character_stats
from application import leaderboard_characters as protocol, leaderboard_characters_sync as sync
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.leaderboard_namespaces import LeaderboardNamespace


ACCOUNT = 76561197960265730
ROOT = 'https://server.test'
INSTALLATION = 'installation'


def encrypted(value):
    return b'fixture:' + value.encode('utf-8')


def decrypted(value):
    if isinstance(value, str):
        value = value.encode('ascii')
    if not value.startswith(b'fixture:'):
        raise ValueError('invalid fixture ciphertext')
    return value[len(b'fixture:'):]


def save(name, played):
    return SaveSummary(ACCOUNT, (CharacterSummary(0, name, 50, 'samurai', played),))


class CharacterRenameIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='tracker-rename-integration-')
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'user.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, victory BLOB, defeat BLOB, combats BLOB, name BLOB, base64 BLOB, userLevel BLOB)')
            db.execute('INSERT INTO tabel_user VALUES(1,?,?,?,?,?,?)',
                       (encrypted('1'), encrypted('0'), encrypted('1'), encrypted('Name A'), encrypted(''), encrypted('50')))
        modes = {mode: {'victory': 1, 'combats': 1} for mode in character_stats.MODES}
        for entry in (patch.object(character_profiles, '_encrypt', side_effect=encrypted),
                      patch.object(character_profiles, '_decrypt', side_effect=decrypted),
                      patch.object(protocol, '_encrypt', side_effect=encrypted),
                      patch.object(protocol, '_decrypt', side_effect=decrypted),
                      patch.object(character_stats, 'snapshot', return_value=modes)):
            entry.start()
            self.addCleanup(entry.stop)

    def stage(self, db, ident):
        character_stats._schema(db)
        db.execute('INSERT INTO tracker_character_legacy_stats(id,character_id) VALUES(1,?)', (ident,))
        db.executemany('INSERT INTO tracker_character_stats(character_id,mode,payload) VALUES(?,?,?)',
                       [(ident, mode, b'fixture') for mode in character_stats.MODES])
        protocol.stage(db, ident)
        character_consent.set_decision(db, ident, True)

    def adopted(self, ident):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            protocol.install_frozen_legacy_baseline(db, ROOT, INSTALLATION)
            db.execute('UPDATE leaderboard_baseline_state SET complete=1')
            protocol.mark_adopted(db, ident, ROOT, INSTALLATION)

    def synchronize(self, ident, remote, calls):
        def call(method, route, payload, token, *, root):
            calls.append((method, route))
            if route == 'remote:characters':
                return {'adopted': True, 'characters': [{'uuid': ident, 'legacy': True, 'name': remote['name']}]}
            if route == 'remote:character_baseline':
                return {'import_id': payload['import_id']}
            if method == 'PUT' and route == 'remote:character/' + ident:
                remote['name'] = payload['name']
                if remote.pop('lose_ack', False):
                    raise URLError('synthetic lost reply')
            return {'ok': True}
        return sync.synchronize(str(self.path), ROOT, INSTALLATION, 'token', str(ACCOUNT),
            ['character_leaderboard_v2', 'character_legacy_name_guard'], call=call, allowed=lambda: True,
            ensure_legacy_baseline=lambda root, token: self.fail('already adopted'),
            send_legacy_events=lambda root, token: self.fail('already adopted'))

    def test_save_rename_with_stale_menu_requires_confirmation_and_preserves_stats(self):
        # Build every byte in memory: no game save or live tracker data is used.
        fixture_path = Path(__file__).with_name('test_elden_save_reader.py')
        spec = spec_from_file_location('synthetic_elden_save', fixture_path)
        fixture = module_from_spec(spec)
        spec.loader.exec_module(fixture)
        from application.elden_save_reader import parse_character_summaries

        original = bytearray(fixture.synthetic_save())
        struct.pack_into('<Q', original, fixture.GLOBAL_OFFSET + 16 + 4, ACCOUNT)
        fixture._digest(original, fixture.GLOBAL_OFFSET, fixture.SUMMARY_SIZE)
        summary = parse_character_summaries(bytes(original))
        self.assertEqual(summary.characters[0].name, 'Aurore')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=? WHERE id=1',
                       (encrypted('Aurore'), encrypted('713')))
        ident = character_profiles.select(self.path, summary, 0, associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        with closing(sqlite3.connect(self.path)) as db:
            before = db.execute('SELECT character_id,mode,payload FROM tracker_character_stats ORDER BY mode').fetchall()

        # Only the slot's current name has changed; its menu summary remains
        # stale as in the observed case. Recompute the synthetic slot checksum.
        player = fixture.HEADER + 16 + 0x20 + 0x1400 * 8
        fixture._name(original, player + 0x94, 'Nouveau')
        fixture._digest(original, fixture.HEADER, fixture.SLOT_SIZE)
        renamed = parse_character_summaries(bytes(original))
        self.assertEqual(renamed.characters[0].name, 'Nouveau')
        candidate = character_profiles.observe(self.path, renamed)['characters'][0]['candidates']
        self.assertEqual(candidate, [{'id': ident, 'match': 'ambiguous'}])
        self.assertEqual(character_profiles.selected(self.path)['name'], 'Aurore')
        with self.assertRaisesRegex(character_profiles.CharacterProfileError, 'confirmation_required'):
            character_profiles.select(self.path, renamed, 0, existing_id=ident)
        self.assertEqual(character_profiles.select(self.path, renamed, 0, existing_id=ident,
                                                   confirm_ambiguous=True), ident)
        self.assertEqual(character_profiles.selected(self.path)['name'], 'Nouveau')
        with closing(sqlite3.connect(self.path)) as db:
            after = db.execute('SELECT character_id,mode,payload FROM tracker_character_stats ORDER BY mode').fetchall()
        self.assertEqual(after, before)

    def test_save_with_new_menu_and_old_slot_never_auto_matches_existing_profile(self):
        fixture_path = Path(__file__).with_name('test_elden_save_reader.py')
        spec = spec_from_file_location('synthetic_elden_save_reverse', fixture_path)
        fixture = module_from_spec(spec)
        spec.loader.exec_module(fixture)
        from application.elden_save_reader import parse_character_summaries

        data = bytearray(fixture.synthetic_save())
        struct.pack_into('<Q', data, fixture.GLOBAL_OFFSET + 16 + 4, ACCOUNT)
        fixture._digest(data, fixture.GLOBAL_OFFSET, fixture.SUMMARY_SIZE)
        original = parse_character_summaries(bytes(data))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=? WHERE id=1',
                       (encrypted('Aurore'), encrypted('713')))
        ident = character_profiles.select(self.path, original, 0, associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        profile = fixture.GLOBAL_OFFSET + 16 + fixture.SUMMARY_PREFIX + 10
        fixture._name(data, profile, 'Nouveau')
        fixture._digest(data, fixture.GLOBAL_OFFSET, fixture.SUMMARY_SIZE)
        inconsistent = parse_character_summaries(bytes(data))
        self.assertEqual(inconsistent.characters[0].name, 'Aurore')
        self.assertEqual(inconsistent.characters[0].summary_name, 'Nouveau')
        def candidate():
            return character_profiles.observe(self.path, inconsistent)['characters'][0]['candidates'][0]['match']
        self.assertEqual(candidate(), 'ambiguous')
        with self.assertRaisesRegex(character_profiles.CharacterProfileError, 'confirmation_required'):
            character_profiles.select(self.path, inconsistent, 0, existing_id=ident)
        self.assertEqual(character_profiles.select(self.path, inconsistent, 0, existing_id=ident,
                                                   confirm_ambiguous=True), ident)
        self.assertEqual(candidate(), 'consistent_unverified')

    def test_confirmed_rename_reaches_the_scoped_development_leaderboard(self):
        root = 'http://127.0.0.1:8000'
        namespace = LeaderboardNamespace.development(root)
        installation = 'local-installation'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=? WHERE id=1',
                       (encrypted('Ancien fictif'), encrypted('50')))
        ident = character_profiles.select(self.path, save('Ancien fictif', 1000), 0,
                                          associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            protocol._schema(db, namespace=namespace)
            character_consent.set_decision(db, ident, True, namespace=namespace)
            payload = {'import_id': 'synthetic-import', 'modes': {}}
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_protocol') +
                       "(id,legacy_character_id,phase,import_id,payload,server,installation) "
                       "VALUES(1,?,'adopted',?,?,?,?)",
                       (ident, payload['import_id'], protocol._encode(payload), root, installation))
            before_stats = db.execute('SELECT character_id,mode,payload FROM tracker_character_stats ORDER BY mode').fetchall()
            before_production = protocol.state(db)
        self.assertEqual(character_profiles.select(self.path, save('Nouveau fictif', 1001), 0,
                                                   existing_id=ident, confirm_ambiguous=True,
                                                   namespace=namespace), ident)
        remote = {'name': 'Ancien fictif (dev)', 'uuid': ident}
        calls = []

        def call(method, route, payload, token, *, root):
            calls.append((method, route, payload))
            if route == 'remote:characters':
                return {'adopted': True, 'characters': [{'uuid': remote['uuid'], 'legacy': True, 'name': remote['name']}]}
            if route == 'remote:character_baseline':
                return {'import_id': payload['import_id']}
            if method == 'PUT' and route == 'remote:character/' + ident:
                remote['name'] = payload['name']
            return {'ok': True}

        def unused_baseline(root, token, *, namespace):
            self.fail('An adopted legacy baseline must not be reimported')

        def unused_events(root, token, *, namespace):
            self.fail('The legacy event queue must not be replayed')

        options = dict(call=call, allowed=lambda: True, ensure_legacy_baseline=unused_baseline,
                       send_legacy_events=unused_events, development=True, namespace=namespace)
        capabilities = ['character_leaderboard_v2', 'character_legacy_name_guard']
        self.assertTrue(sync.synchronize(str(self.path), root, installation, 'token', str(ACCOUNT),
                                         capabilities, **options))
        self.assertEqual(remote['name'], 'Nouveau fictif (dev)')
        self.assertEqual(character_profiles.selected(self.path)['id'], ident)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT character_id,mode,payload FROM tracker_character_stats ORDER BY mode').fetchall(), before_stats)
            self.assertEqual(protocol.state(db), before_production)
        remote['name'] = 'Unconfirmed name (dev)'
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            sync.synchronize(str(self.path), root, installation, 'token', str(ACCOUNT), capabilities, **options)
        self.assertEqual([item[1] for item in calls], ['remote:characters'])
        remote['name'] = 'Ancien fictif (dev)'
        remote['uuid'] = '00000000-0000-4000-8000-000000000000'
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            sync.synchronize(str(self.path), root, installation, 'token', str(ACCOUNT), capabilities, **options)
        self.assertEqual([item[1] for item in calls], ['remote:characters'])
        remote['uuid'] = ident
        for bad_root, bad_installation in (('http://localhost:8000', installation), (root, 'other-installation')):
            calls.clear()
            with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                sync.synchronize(str(self.path), bad_root, bad_installation, 'token', str(ACCOUNT), capabilities, **options)
            self.assertEqual(calls, [])
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'character_account_mismatch'):
            sync.synchronize(str(self.path), root, installation, 'token', '76561197960265731', capabilities, **options)
        self.assertEqual(calls, [])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, ident, False, namespace=namespace)
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'character_consent_required'):
            sync.synchronize(str(self.path), root, installation, 'token', str(ACCOUNT), capabilities, **options)
        self.assertEqual(calls, [])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, ident, True, namespace=namespace)
            original_proof = db.execute('SELECT proof FROM tracker_character_legacy_renames WHERE character_id=?', (ident,)).fetchone()[0]
        for proof in (None, b'corrupt'):
            with self.subTest(proof=proof):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('DELETE FROM tracker_character_legacy_renames WHERE character_id=?', (ident,))
                    if proof is not None:
                        db.execute('INSERT INTO tracker_character_legacy_renames VALUES (?,?)', (ident, proof))
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'character_sync_conflict|legacy_remote_name_mismatch'):
                    sync.synchronize(str(self.path), root, installation, 'token', str(ACCOUNT), capabilities, **options)
                self.assertFalse(any(item[0] == 'PUT' for item in calls))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DELETE FROM tracker_character_legacy_renames WHERE character_id=?', (ident,))
            db.execute('INSERT INTO tracker_character_legacy_renames VALUES (?,?)', (ident, original_proof))

    def test_successive_renames_retry_lost_ack_and_reject_unknown_remote_name(self):
        ident = character_profiles.select(self.path, save('Name A', 1000), 0, associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        with closing(sqlite3.connect(self.path)) as db:
            original = db.execute('SELECT name,victory,combats FROM tabel_user').fetchone()
        remote, calls = {'name': 'Name A'}, []
        character_profiles.select(self.path, save('Name B', 1001), 0, existing_id=ident, confirm_ambiguous=True)
        self.assertTrue(self.synchronize(ident, remote, calls))
        self.assertEqual(remote['name'], 'Name B')
        character_profiles.select(self.path, save('Name C', 1002), 0, existing_id=ident, confirm_ambiguous=True)
        remote['lose_ack'] = True
        with self.assertRaises(URLError):
            self.synchronize(ident, remote, calls)
        self.assertEqual(remote['name'], 'Name C')
        self.assertTrue(self.synchronize(ident, remote, calls))
        self.assertEqual(character_profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Name C'),
                         {'legacy_name': 'Name A', 'previous_names': ('Name B',)})
        remote['name'] = 'Unknown name'
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            self.synchronize(ident, remote, calls)
        self.assertEqual(calls, [('GET', 'remote:characters')])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT name,victory,combats FROM tabel_user').fetchone(), original)

    def test_new_profile_with_empty_original_can_sync_its_confirmed_rename(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?,userLevel=?',
                       (encrypted(''), encrypted('0'), encrypted('0'), encrypted('0')))
        ident = character_profiles.select(self.path, save('Name A', 1000), 0, associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        character_profiles.select(self.path, save('Name B', 1001), 0, existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(character_profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Name B'),
                         {'legacy_name': '', 'previous_names': ('Name A',)})
        remote = {'name': 'Name A'}
        self.assertTrue(self.synchronize(ident, remote, []))
        self.assertEqual(remote['name'], 'Name B')

    def test_rename_after_lost_adoption_ack_requires_bound_completed_import(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?,userLevel=?',
                       (encrypted(''), encrypted('0'), encrypted('0'), encrypted('0')))
        ident = character_profiles.select(self.path, save('Name A', 1000), 0, associate_legacy=True, on_selected=self.stage)
        remote = {'adopted': False, 'name': None}
        calls = []
        def call(method, route, payload, token, *, root):
            calls.append((method, route))
            if route == 'remote:characters':
                return {'adopted': remote['adopted'], 'characters': ([{'uuid': ident, 'legacy': True, 'name': remote['name']}] if remote['adopted'] else [])}
            if route == 'remote:adoption_prepare':
                return {'ok': True}
            if route == 'remote:adopt':
                remote.update(adopted=True, name=payload['name'])
                raise URLError('synthetic lost adoption acknowledgement')
            if route == 'remote:character_baseline':
                return {'import_id': payload['import_id']}
            if method == 'PUT':
                remote['name'] = payload['name']
            return {'ok': True}
        def complete_baseline(root, token):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE leaderboard_baseline_state SET complete=1')
        def synchronize():
            return sync.synchronize(str(self.path), ROOT, INSTALLATION, 'token', str(ACCOUNT),
                ['character_leaderboard_v2', 'character_legacy_name_guard'], call=call, allowed=lambda: True,
                ensure_legacy_baseline=complete_baseline, send_legacy_events=lambda root, token: None)
        with self.assertRaises(URLError):
            synchronize()
        self.assertEqual(remote['name'], 'Name A')
        self.assertEqual(sync._state(self.path)['phase'], 'pending')
        # The same-name path must enforce exactly the same import binding and
        # acknowledgement checks as recovery after a rename.
        for column, bad_value in (('complete', 0), ('server', 'https://other.test'), ('installation', 'other')):
            with self.subTest(same_name_baseline_column=column):
                with closing(sqlite3.connect(self.path)) as db, db:
                    original = db.execute('SELECT ' + column + ' FROM leaderboard_baseline_state').fetchone()[0]
                    db.execute('UPDATE leaderboard_baseline_state SET ' + column + '=?', (bad_value,))
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                    synchronize()
                self.assertEqual(calls, [('GET', 'remote:characters')])
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE leaderboard_baseline_state SET ' + column + '=?', (original,))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO leaderboard_event_outbox VALUES('event','match','Arena','start','now')")
            db.execute("INSERT INTO leaderboard_character_legacy_events VALUES('event')")
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            synchronize()
        self.assertEqual(calls, [('GET', 'remote:characters')])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM leaderboard_character_legacy_events WHERE event_id='event'")
            db.execute("DELETE FROM leaderboard_event_outbox WHERE event_id='event'")
        character_profiles.select(self.path, save('Name B', 1001), 0, existing_id=ident, confirm_ambiguous=True)
        for column in ('server', 'installation'):
            with self.subTest(protocol_column=column):
                with closing(sqlite3.connect(self.path)) as db, db:
                    original = db.execute('SELECT ' + column + ' FROM leaderboard_character_protocol').fetchone()[0]
                    db.execute('UPDATE leaderboard_character_protocol SET ' + column + '=?', ('other',))
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
                    synchronize()
                self.assertEqual(calls, [])
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE leaderboard_character_protocol SET ' + column + '=?', (original,))
        for column, bad_value in (('complete', 0), ('server', 'https://other.test'), ('installation', 'other')):
            with self.subTest(column=column):
                with closing(sqlite3.connect(self.path)) as db, db:
                    original = db.execute('SELECT ' + column + ' FROM leaderboard_baseline_state').fetchone()[0]
                    db.execute('UPDATE leaderboard_baseline_state SET ' + column + '=?', (bad_value,))
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
                    synchronize()
                self.assertEqual(calls, [('GET', 'remote:characters')])
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE leaderboard_baseline_state SET ' + column + '=?', (original,))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO leaderboard_event_outbox VALUES('event','match','Arena','start','now')")
            db.execute("INSERT INTO leaderboard_character_legacy_events VALUES('event')")
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            synchronize()
        self.assertEqual(calls, [('GET', 'remote:characters')])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM leaderboard_character_legacy_events WHERE event_id='event'")
            db.execute("DELETE FROM leaderboard_event_outbox WHERE event_id='event'")
        remote['name'] = 'Unknown name'
        calls.clear()
        with self.assertRaisesRegex(ValueError, 'legacy_remote_name_mismatch'):
            synchronize()
        self.assertEqual(calls, [('GET', 'remote:characters')])
        remote['name'] = 'Name A'
        calls.clear()
        self.assertTrue(synchronize())
        self.assertEqual(remote['name'], 'Name B')
        self.assertEqual(sync._state(self.path)['phase'], 'adopted')
        self.assertNotIn(('POST', 'remote:adopt'), calls)

    def test_corrupt_proof_blocks_even_if_server_already_has_current_name(self):
        ident = character_profiles.select(self.path, save('Name A', 1000), 0, associate_legacy=True, on_selected=self.stage)
        self.adopted(ident)
        character_profiles.select(self.path, save('Name B', 1001), 0, existing_id=ident, confirm_ambiguous=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tracker_character_legacy_renames SET proof=? WHERE character_id=?', (b'corrupt', ident))
        calls = []
        with self.assertRaisesRegex(ValueError, 'character_sync_conflict'):
            self.synchronize(ident, {'name': 'Name B'}, calls)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
