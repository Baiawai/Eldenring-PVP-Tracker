from contextlib import closing
import base64
from dataclasses import replace
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from application import character_profiles as profiles
from application.elden_save_reader import CharacterSummary, SaveSummary
from application.leaderboard_namespaces import LeaderboardNamespace


ACCOUNT = 76561197960265730
OTHER_ACCOUNT = 76561197960265731


def save(*characters, account=ACCOUNT):
    return SaveSummary(account, tuple(characters))


def character(slot=0, name='Joueur fictif', level=50, played=1000, kind='samurai'):
    return CharacterSummary(slot, name, level, kind, played)


def encrypt(value):
    return b'enc:' + value.encode('utf-8')


def decrypt(value):
    value = value.encode('ascii') if isinstance(value, str) else value
    if not value.startswith(b'enc:'):
        raise ValueError('bad test ciphertext')
    return value[4:]


def jpeg():
    output = io.BytesIO()
    Image.new('RGB', (5, 4), (20, 40, 60)).save(output, format='JPEG')
    return base64.b64encode(output.getvalue()).decode('ascii')


class CharacterProfilesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'user.db'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, victory BLOB, defeat BLOB, combats BLOB, name BLOB, base64 BLOB, userLevel BLOB)')
            db.execute('INSERT INTO tabel_user VALUES(1,?,?,?,?,?,?)', (encrypt('0'), encrypt('0'), encrypt('0'), encrypt(''), encrypt(''), encrypt('0')))
            db.execute('CREATE TABLE mode_stats (mode TEXT PRIMARY KEY, victory REAL, defeat REAL, combats REAL)')
            db.execute('INSERT INTO mode_stats VALUES(?,?,?,?)', ('Defense', 0, 0, 0))
            db.execute('CREATE TABLE detection_history (id INTEGER PRIMARY KEY, message TEXT)')
            db.execute("INSERT INTO detection_history VALUES(1,'event remains unchanged')")
        self.enc = patch.object(profiles, '_encrypt', side_effect=encrypt)
        self.dec = patch.object(profiles, '_decrypt', side_effect=decrypt)
        self.enc.start(); self.dec.start()
        self.addCleanup(self.enc.stop); self.addCleanup(self.dec.stop)

    def test_observe_is_read_only_and_does_not_create_db(self):
        missing = Path(self.temp.name) / 'missing.db'
        with self.assertRaises(sqlite3.OperationalError):
            profiles.observe(missing, save(character()))
        self.assertFalse(missing.exists())
        before = self.path.read_bytes()
        result = profiles.observe(self.path, save(character()))
        self.assertEqual(result['characters'][0]['candidates'], [])
        self.assertFalse(result['legacy_association_required'])
        self.assertEqual(self.path.read_bytes(), before)

    def test_conflicting_save_names_require_confirmation_of_the_exact_pair(self):
        original = save(character())
        ident = profiles.select(self.path, original, 0)
        first = save(replace(character(), summary_name='Autre nom'))
        def candidate(summary):
            return profiles.observe(self.path, summary)['characters'][0]['candidates'][0]['match']

        # A stale menu with a newer name must not identify an old slot merely
        # because the slot still has the stored profile's name.
        self.assertEqual(candidate(first), 'ambiguous')
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'confirmation_required'):
            profiles.select(self.path, first, 0, existing_id=ident)
        self.assertEqual(profiles.select(self.path, first, 0, existing_id=ident,
                                         confirm_ambiguous=True), ident)
        self.assertEqual(candidate(first), 'consistent_unverified')
        second = save(replace(character(), summary_name='Un autre nom'))
        self.assertEqual(candidate(second), 'ambiguous')
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'confirmation_required'):
            profiles.select(self.path, second, 0, existing_id=ident)
        self.assertEqual(profiles.select(self.path, second, 0, existing_id=ident,
                                         confirm_ambiguous=True), ident)
        self.assertEqual(candidate(second), 'consistent_unverified')
        self.assertEqual(candidate(first), 'ambiguous')

        # The confirmation also covers both values, not just the menu name.
        changed_slot = save(replace(character(name='Nom modifié'), summary_name='Un autre nom'))
        self.assertEqual(candidate(changed_slot), 'ambiguous')

        # Once the two save records agree again, discard the acknowledgement;
        # a later recurrence of the same disagreement must be confirmed again.
        self.assertEqual(profiles.select(self.path, original, 0, existing_id=ident), ident)
        self.assertNotIn('name_mismatch_ack', profiles.selected(self.path))
        self.assertEqual(candidate(second), 'ambiguous')

    def test_legacy_auto_match_refuses_name_conflict_without_ignoring_other_slots(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt('50'), encrypt('1'), encrypt('1')))
        conflict = save(replace(character(), summary_name='Autre nom'))
        self.assertIsNone(profiles.legacy_unique_slot(self.path, conflict))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_auto_match_changed'):
            profiles.select(self.path, conflict, 0, associate_legacy=True, automatic_legacy=True)
        self.assertIsNone(profiles.selected(self.path))
        # A conflicting duplicate still prevents a different, consistent slot
        # from appearing to be a unique legacy match.
        duplicate = save(character(), replace(character(slot=1), summary_name='Autre nom'))
        self.assertIsNone(profiles.legacy_unique_slot(self.path, duplicate))

    def test_historical_avatar_preview_never_guesses_a_conflicting_name(self):
        image = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=? WHERE id=1',
                       (encrypt('Joueur fictif'), encrypt(image), encrypt('50')))
        conflict = save(replace(character(), summary_name='Autre nom'))
        self.assertEqual(profiles.avatar_previews(self.path, conflict), {})
        self.assertEqual(profiles.avatar_previews(self.path, save(character())), {0: image})
        duplicate = save(character(), replace(character(slot=1), summary_name='Autre nom'))
        self.assertEqual(profiles.avatar_previews(self.path, duplicate), {})

    def test_local_rename_proof_and_stats_work_without_public_protocol(self):
        from application import character_stats
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        other = character(1, name='Autre fictif', level=12)
        summary = save(character(name='Nouveau fictif'), other)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Ancien fictif'), encrypt('50'), encrypt('1'), encrypt('1')))
        def prepare(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE tracker_character_stats (character_id TEXT, mode TEXT, payload BLOB)')
            db.execute('INSERT INTO tracker_character_stats VALUES (?,?,?)', (ident, 'Arena', b'fixture'))
            db.execute('CREATE TABLE ' + namespace.quoted('leaderboard_character_protocol') +
                       ' (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT, server TEXT, installation TEXT)')
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_protocol') + ' VALUES (1,?,?,NULL,NULL)',
                       (ident, 'pending'))
        ident = profiles.select(self.path, summary, 0, associate_legacy=True,
                                confirm_legacy_rename=True, legacy_name_confirmation='Ancien fictif',
                                on_selected=prepare, namespace=namespace)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident, namespace=namespace), (True, False))
        self.assertEqual(profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Nouveau fictif',
                                                             namespace=namespace)['legacy_name'], 'Ancien fictif')
        values = {mode: {'victory': 1, 'defeat': 0, 'egality': 0, 'combats': 1} for mode in character_stats.MODES}
        with patch.object(character_stats, 'snapshot', return_value=values):
            previews = profiles.stats_previews(self.path, summary, namespace=namespace)
        self.assertEqual(previews[0]['Arena']['victory'], 1)
        self.assertNotIn(1, previews)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_protocol'").fetchone())
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_profile_unreadable'):
            profiles.verify_selected_legacy(self.path, ident)

    def test_local_missing_protocol_may_verify_historical_identity_but_inconsistent_local_never_falls_back(self):
        from application import character_consent
        namespace = LeaderboardNamespace.development('http://127.0.0.1:8000')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Ancien fictif'), encrypt('50'), encrypt('1'), encrypt('1')))
        def prepare(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute('INSERT INTO leaderboard_character_protocol VALUES (1,?,?)', (ident, 'pending'))
        ident = profiles.select(self.path, save(character(name='Nouveau fictif')), 0, associate_legacy=True,
                                confirm_legacy_rename=True, legacy_name_confirmation='Ancien fictif', on_selected=prepare)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident, namespace=namespace), (True, False))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            character_consent.set_decision(db, ident, True)
            self.assertIsNone(character_consent.decision(db, ident, namespace=namespace))
            db.execute('CREATE TABLE ' + namespace.quoted('leaderboard_character_protocol') +
                       ' (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT, server TEXT, installation TEXT)')
            db.execute('INSERT INTO ' + namespace.quoted('leaderboard_character_protocol') + ' VALUES (1,?,?,NULL,NULL)',
                       ('550e8400-e29b-41d4-a716-446655440001', 'pending'))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_profile_unreadable'):
            profiles.verify_selected_legacy(self.path, ident, namespace=namespace)

    def test_offline_rename_uses_local_binding_without_creating_network_protocol(self):
        namespace = LeaderboardNamespace.offline()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Ancien fictif'), encrypt('50'), encrypt('1'), encrypt('1')))
        def prepare(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
        ident = profiles.select(self.path, save(character(name='Nouveau fictif')), 0, associate_legacy=True,
                                confirm_legacy_rename=True, legacy_name_confirmation='Ancien fictif',
                                on_selected=prepare, namespace=namespace)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident, namespace=namespace), (True, False))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='leaderboard_character_protocol'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (namespace.table('leaderboard_character_protocol'),)).fetchone())

    def test_automatic_legacy_match_requires_unique_exact_name_and_level(self):
        def legacy(name, level):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE tabel_user SET name=?,userLevel=? WHERE id=1', (encrypt(name), encrypt(level)))
        summary = save(character(), character(1, name='Autre', level=7))
        for level in ('50', 'niveau: 50', 'Level:50'):
            legacy('Joueur fictif', level)
            self.assertEqual(profiles.legacy_unique_slot(self.path, summary), 0)
        for name, level in (('Joueur fictif', '49'), ('joueur fictif', '50'),
                            ('Joueur fictif', 'valeur 50'), ('Joueur fictif', '50 combat'),
                            ('Joueur fictif', ''), ('', '50')):
            legacy(name, level)
            self.assertIsNone(profiles.legacy_unique_slot(self.path, summary))
        legacy('Joueur fictif', '50')
        self.assertIsNone(profiles.legacy_unique_slot(self.path, save(character(), character(1))))
        self.assertEqual(profiles.legacy_unique_slot(self.path, save(character(), character(1, level=51))), 0)

    def test_automatic_association_is_atomic_and_existing_legacy_uuid_can_be_verified(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Joueur fictif'), encrypt('niveau: 50'), encrypt('3'), encrypt('4')))
        summary = save(character(), character(1, name='Autre', level=7))
        def bind(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_auto_match_changed'):
            profiles.select(self.path, summary, 1, associate_legacy=True, automatic_legacy=True, on_selected=bind)
        self.assertIsNone(profiles.selected(self.path))
        ident = profiles.select(self.path, summary, 0, associate_legacy=True, automatic_legacy=True, on_selected=bind)
        self.assertEqual(profiles.verified_legacy_character(self.path, summary), ident)
        self.assertIsNone(profiles.legacy_unique_slot(self.path, summary))
        self.assertIsNone(profiles.verified_legacy_character(self.path, save(character(), character(1))))
        self.assertIsNone(profiles.verified_legacy_character(self.path, save(character(), account=OTHER_ACCOUNT)))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_auto_match_changed'):
            profiles.select(self.path, summary, 0, associate_legacy=True, automatic_legacy=True)
        self.assertEqual(profiles.selected(self.path)['id'], ident)

    def test_failed_automatic_selection_rolls_back_identity(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=? WHERE id=1', (encrypt('Joueur fictif'), encrypt('50')))
        def fail(db, ident):
            raise ValueError('failure')
        with self.assertRaisesRegex(ValueError, 'failure'):
            profiles.select(self.path, save(character()), 0, associate_legacy=True, automatic_legacy=True, on_selected=fail)
        self.assertIsNone(profiles.selected(self.path))

    def test_legacy_usage_can_match_a_previously_unknown_starting_class(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,userLevel=?,victory=?,combats=? WHERE id=1',
                       (encrypt('Joueur fictif'), encrypt('50'), encrypt('2'), encrypt('2')))
        def bind(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
        ident = profiles.select(self.path, save(character(kind=None)), 0, associate_legacy=True, on_selected=bind)
        now_known = save(character(kind='idus_knight'))
        self.assertEqual(profiles.verified_legacy_character(self.path, now_known), ident)
        self.assertEqual(profiles.observe(self.path, now_known)['characters'][0]['candidates'][0]['match'], 'ambiguous')
        self.assertIsNone(profiles.verified_legacy_character(self.path, save(character(kind='idus_knight', played=999))))
        # A genuinely different previously known class remains ambiguous.
        profiles.select(self.path, save(character(kind='samurai')), 0, existing_id=ident,
                        confirm_ambiguous=True, associate_legacy=True)
        self.assertIsNone(profiles.verified_legacy_character(self.path, now_known))

    def test_weapon_id_is_stored_as_part_of_the_character(self):
        summary = save(CharacterSummary(0, 'Joueur fictif', 50, 'samurai', 1000, 6011125))
        self.assertEqual(profiles.observe(self.path, summary)['characters'][0]['main_weapon'], 6011125)
        ident = profiles.select(self.path, summary, 0, associate_legacy=True)
        self.assertEqual(profiles.get_character(self.path, ident)['main_weapon'], 6011125)
        for invalid in (True, -1, 0, 0x10000000, '6011125'):
            with self.subTest(weapon=invalid):
                value = save(CharacterSummary(0, 'Joueur fictif', 50, 'samurai', 1000, invalid))
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'unsupported_equipment'):
                    profiles.observe(self.path, value)

    def test_legacy_avatar_is_previewed_only_for_one_matching_character(self):
        avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=?',
                       (encrypt('Joueur fictif'), encrypt(avatar), encrypt('45')))
        before = self.path.read_bytes()
        summary = save(character(), character(1, 'Autre'))
        self.assertEqual(profiles.avatar_previews(self.path, summary), {0: avatar})
        self.assertIsNone(profiles.selected(self.path))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='Autre'))), {})
        self.assertEqual(profiles.avatar_previews(self.path, save(character(), character(1))), {})
        self.assertEqual(profiles.avatar_previews(self.path, save(character(level=44))), {})

    def test_legacy_avatar_accepts_canonical_accents_but_not_distinct_names(self):
        avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=?',
                       (encrypt('Épée'), encrypt(avatar), encrypt('45')))
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='E\u0301pée'))), {0: avatar})
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='épée'))), {})
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='Épée '))), {})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('sakurai'),))
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='𝖘𝖆𝖐𝖚𝖗𝖆𝖎'))), {})
        # Two canonically equivalent names are still ambiguous.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Épée'),))
        self.assertEqual(profiles.avatar_previews(self.path, save(character(name='Épée'), character(1, name='E\u0301pée'))), {})

    def test_stored_avatar_requires_one_consistent_confirmed_profile(self):
        avatar = jpeg()
        summary = save(character())
        ident = profiles.select(self.path, summary, 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_avatars (character_id TEXT PRIMARY KEY, avatar BLOB NOT NULL)')
            db.execute('INSERT INTO tracker_character_avatars VALUES(?,?)', (ident, encrypt(avatar)))
        before = self.path.read_bytes()
        self.assertEqual(profiles.avatar_previews(self.path, summary), {0: avatar})
        self.assertEqual(self.path.read_bytes(), before)
        # Reusing a slot with a new name, class or regressed level/time must
        # not display the previous owner's avatar.
        for changed in (character(name='Autre'), character(kind='hero'), character(level=49), character(played=999)):
            self.assertEqual(profiles.avatar_previews(self.path, save(changed)), {})
        profiles.select(self.path, summary, 0)  # two possible UUIDs for the same slot
        self.assertEqual(profiles.avatar_previews(self.path, summary), {})

    def test_preview_rejects_invalid_or_oversized_avatar(self):
        for avatar in ('not-base64', base64.b64encode(b'not a jpeg').decode('ascii'),
                       base64.b64encode(b'\xff\xd8\xfftruncated').decode('ascii'), 'a' * (2 * 1024 * 1024 + 1)):
            with self.subTest(avatar=avatar[:16]), closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=?',
                           (encrypt('Joueur fictif'), encrypt(avatar), encrypt('50')))
            self.assertEqual(profiles.avatar_previews(self.path, save(character())), {})

    def test_legacy_name_conflict_hides_existing_legacy_avatar(self):
        summary = save(character())
        ident = profiles.select(self.path, summary, 0)
        avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_avatars (character_id TEXT PRIMARY KEY, avatar BLOB NOT NULL)')
            db.execute('INSERT INTO tracker_character_avatars VALUES(?,?)', (ident, encrypt(avatar)))
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('UPDATE tabel_user SET name=?,base64=?', (encrypt('Autre'), encrypt(avatar)))
        self.assertEqual(profiles.avatar_previews(self.path, summary), {})

    def test_first_selection_is_explicit_and_profile_is_encrypted(self):
        summary = save(character())
        ident = profiles.select(self.path, summary, 0)
        stored = profiles.selected(self.path)
        self.assertEqual(stored['id'], ident)
        self.assertEqual(stored['name'], 'Joueur fictif')
        self.assertEqual(stored['legacy_state'], 'none')
        with closing(sqlite3.connect(self.path)) as db, db:
            payload = db.execute('SELECT payload FROM tracker_characters').fetchone()[0]
            self.assertTrue(payload.startswith(b'enc:'))
            self.assertEqual(db.execute('SELECT message FROM detection_history').fetchone()[0], 'event remains unchanged')
        self.assertEqual(profiles.observe(self.path, summary)['characters'][0]['candidates'],
                         [{'id': ident, 'match': 'consistent_unverified'}])

    def test_previously_unknown_class_requires_confirmation_and_keeps_identity(self):
        old = save(character(kind=None))
        ident = profiles.select(self.path, old, 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE test_character_scores (character_id TEXT, score INTEGER)')
            db.execute('INSERT INTO test_character_scores VALUES (?, ?)', (ident, 123))
        updated = save(character(kind='idus_knight'))
        candidate = profiles.observe(self.path, updated)['characters'][0]['candidates']
        self.assertEqual(candidate, [{'id': ident, 'match': 'ambiguous'}])
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'confirmation_required'):
            profiles.select(self.path, updated, 0, existing_id=ident)
        self.assertIsNone(profiles.get_character(self.path, ident)['starting_class'])
        self.assertEqual(profiles.select(self.path, updated, 0, existing_id=ident,
                                         confirm_ambiguous=True), ident)
        self.assertEqual(profiles.get_character(self.path, ident)['starting_class'], 'idus_knight')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT character_id,score FROM test_character_scores').fetchone(),
                             (ident, 123))

    def test_get_character_is_read_only_and_checks_uuid(self):
        ident = profiles.select(self.path, save(character()), 0)
        before = self.path.read_bytes()
        self.assertEqual(profiles.get_character(self.path, ident)['name'], 'Joueur fictif')
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'invalid_character'):
            profiles.get_character(self.path, 'invalid')
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'unknown_character'):
            profiles.get_character(self.path, 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')

    def test_selection_callback_is_transactional(self):
        def fail(db, ident):
            self.assertTrue(db.in_transaction)
            db.execute('CREATE TABLE callback_write (id TEXT)')
            db.execute('INSERT INTO callback_write VALUES (?)', (ident,))
            raise ValueError('simulation')
        with self.assertRaisesRegex(ValueError, 'simulation'):
            profiles.select(self.path, save(character()), 0, on_selected=fail)
        self.assertIsNone(profiles.selected(self.path))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='callback_write'").fetchone())

        def accept(db, ident):
            db.execute('CREATE TABLE callback_write (id TEXT)')
            db.execute('INSERT INTO callback_write VALUES (?)', (ident,))
        ident = profiles.select(self.path, save(character()), 0, on_selected=accept)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT id FROM callback_write').fetchone()[0], ident)

    def test_legacy_scores_require_explicit_choice_and_are_never_moved(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET victory=?,combats=?,name=?', (encrypt('3'), encrypt('4'), encrypt('Joueur fictif')))
        self.assertTrue(profiles.observe(self.path, save(character()))['legacy_association_required'])
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_association_required'):
            profiles.select(self.path, save(character()), 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='tracker_characters'").fetchone())
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        self.assertEqual(profiles.selected(self.path)['legacy_character_id'], ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT victory,combats FROM tabel_user').fetchone(), (encrypt('3'), encrypt('4')))
        second = profiles.select(self.path, save(character(1, 'Second')), 1)
        self.assertNotEqual(second, ident)
        self.assertEqual(profiles.selected(self.path)['legacy_character_id'], ident)

    def test_initial_renamed_legacy_profile_needs_exact_name_and_durable_staging(self):
        old_avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,victory=?,combats=?',
                       (encrypt('Ancien pseudo'), encrypt(old_avatar), encrypt('3'), encrypt('4')))
            before = db.execute('SELECT name,base64,victory,combats FROM tabel_user').fetchone()
        renamed = save(character(name='Nouveau pseudo'))
        def stage(db, ident):
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
        for confirmation in ('Faux pseudo', 'ancien pseudo', ' Ancien pseudo'):
            with self.subTest(confirmation=confirmation):
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
                    profiles.select(self.path, renamed, 0, associate_legacy=True, on_selected=stage,
                                    confirm_legacy_rename=True, legacy_name_confirmation=confirmation)
                self.assertIsNone(profiles.selected(self.path))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_profile_unreadable'):
            profiles.select(self.path, renamed, 0, associate_legacy=True,
                            confirm_legacy_rename=True, legacy_name_confirmation='Ancien pseudo')
        self.assertIsNone(profiles.selected(self.path))
        ident = profiles.select(self.path, renamed, 0, associate_legacy=True, on_selected=stage,
                                confirm_legacy_rename=True, legacy_name_confirmation='Ancien pseudo')
        self.assertEqual(profiles.selected(self.path)['name'], 'Nouveau pseudo')
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        self.assertEqual(profiles.verified_legacy_rename_reference(
            self.path, ident, str(ACCOUNT), 'Nouveau pseudo'), 'Ancien pseudo')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT name,base64,victory,combats FROM tabel_user').fetchone(), before)
            self.assertEqual(profiles.avatar_for(db, ident), old_avatar)

    def test_initial_rename_never_accepts_absent_or_unreadable_legacy_name(self):
        for name in (encrypt(''), b'broken'):
            with self.subTest(name=name):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                               (name, encrypt('1'), encrypt('1')))
                with self.assertRaises(profiles.CharacterProfileError):
                    profiles.select(self.path, save(character(name='Nouveau')), 0,
                                    associate_legacy=True, confirm_legacy_rename=True,
                                    legacy_name_confirmation='Ancien')
                self.assertIsNone(profiles.selected(self.path))

    def test_initial_rename_stages_and_adopts_the_verified_old_name_end_to_end(self):
        from application import character_consent, character_stats, leaderboard_characters as protocol
        from application import leaderboard_characters_sync as sync
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                       (encrypt('Ancien pseudo'), encrypt('1'), encrypt('1')))
        modes = {mode: {'victory': 1, 'combats': 1} for mode in character_stats.MODES}
        def stage(db, ident):
            character_stats._schema(db)
            db.execute('INSERT INTO tracker_character_legacy_stats(id,character_id) VALUES(1,?)', (ident,))
            db.executemany('INSERT INTO tracker_character_stats(character_id,mode,payload) VALUES(?,?,?)',
                           [(ident, mode, b'fixture') for mode in character_stats.MODES])
            protocol.stage(db, ident)
            character_consent.set_decision(db, ident, True)
        calls = []
        def call(method, route, payload, token, *, root):
            calls.append((method, route, payload))
            if route == 'remote:characters':
                return {'adopted': False, 'characters': []}
            if route == 'remote:adoption_prepare':
                self.assertEqual(payload, {'name': 'Ancien pseudo'})
                return {'ok': True}
            if route == 'remote:adopt':
                self.assertEqual(payload, {'character_id': ident, 'name': 'Ancien pseudo'})
                return {'adopted': True, 'character_id': ident}
            if route == 'remote:character_baseline':
                return {'import_id': payload['import_id']}
            return {'ok': True}
        def complete_baseline(root, token):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('DELETE FROM leaderboard_baseline_events')
                db.execute('UPDATE leaderboard_baseline_state SET complete=1')
        with patch.object(protocol, '_encrypt', side_effect=encrypt), \
             patch.object(protocol, '_decrypt', side_effect=decrypt), \
             patch.object(character_stats, 'snapshot', return_value=modes):
            ident = profiles.select(self.path, save(character(name='Nouveau pseudo')), 0,
                                    associate_legacy=True, on_selected=stage,
                                    confirm_legacy_rename=True, legacy_name_confirmation='Ancien pseudo')
            self.assertTrue(sync.synchronize(str(self.path), 'https://server.test', 'installation', 'token', str(ACCOUNT),
                ['character_leaderboard_v2', 'character_legacy_name_guard'], call=call, allowed=lambda: True,
                ensure_legacy_baseline=complete_baseline, send_legacy_events=lambda root, token: None))
        update = next(item for item in calls if item[0] == 'PUT' and item[1] == 'remote:character/' + ident)
        self.assertEqual(update[2]['name'], 'Nouveau pseudo')
    def test_first_matching_selection_copies_avatar_without_modifying_legacy_profile(self):
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic-image').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt(avatar), encrypt('50'), encrypt('2'), encrypt('2')))
            original = db.execute('SELECT * FROM tabel_user').fetchone()
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), avatar)
            self.assertEqual(db.execute('SELECT * FROM tabel_user').fetchone(), original)
        second = profiles.select(self.path, save(character(1, 'Second')), 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, second), '')
            self.assertEqual(profiles.avatar_for(db, ident), avatar)

    def test_legacy_profile_migrates_using_tracker_encryption(self):
        from application.secur import encrypt_value
        self.enc.stop()
        self.dec.stop()
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic-image').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET victory=?,defeat=?,combats=?,name=?,base64=?,userLevel=?',
                       tuple(encrypt_value(value) for value in ('1', '0', '1', 'Joueur fictif', avatar, '50')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), avatar)

    def test_mismatched_name_rolls_back_before_any_migration_callback(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Ancien joueur'),))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.select(self.path, save(character()), 0, associate_legacy=True,
                            on_selected=lambda db, ident: self.fail('migration must not run'))
        self.assertIsNone(profiles.selected(self.path))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='tracker_characters'").fetchone())
            self.assertEqual(db.execute('SELECT name FROM tabel_user').fetchone()[0], encrypt('Ancien joueur'))

    def test_later_migration_failure_rolls_back_avatar_and_profile_together(self):
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic-image').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?', (encrypt('Joueur fictif'), encrypt(avatar)))
        def fail_after_avatar(db, ident):
            self.assertEqual(profiles.avatar_for(db, ident), avatar)
            raise ValueError('later stage failed')
        with self.assertRaisesRegex(ValueError, 'later stage failed'):
            profiles.select(self.path, save(character()), 0, associate_legacy=True, on_selected=fail_after_avatar)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='tracker_character_avatars'").fetchone())
            self.assertEqual(db.execute('SELECT base64 FROM tabel_user').fetchone()[0], encrypt(avatar))
        self.assertIsNone(profiles.selected(self.path))

    def test_name_comparison_normalizes_unicode_but_does_not_ignore_case(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Épée'),))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.select(self.path, save(character(name='épée')), 0, associate_legacy=True)
        ident = profiles.select(self.path, save(character(name='E\u0301pée')), 0, associate_legacy=True)
        self.assertEqual(profiles.selected(self.path)['id'], ident)

    def test_confirmation_hint_is_available_only_before_first_selection(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Ancien <pseudo>'),))
        self.assertEqual(profiles.legacy_name_for_confirmation(self.path), 'Ancien <pseudo>')
        profiles.select(self.path, save(character(name='Ancien <pseudo>')), 0, associate_legacy=True)
        self.assertIsNone(profiles.legacy_name_for_confirmation(self.path))

    def test_name_comparison_distinguishes_stylized_characters_and_spaces(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Joueur'),))
        for name in ('𝙅𝙤𝙪𝙚𝙪𝙧', ' Joueur', 'Joueur '):
            with self.subTest(name=name):
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
                    profiles.select(self.path, save(character(name=name)), 0, associate_legacy=True)
                self.assertIsNone(profiles.selected(self.path))

    def test_captured_avatar_requires_same_exact_unicode_name(self):
        ident = profiles.select(self.path, save(character(name='Joueur')), 0)
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic').decode('ascii')
        for name in ('𝙅𝙤𝙪𝙚𝙪𝙧', ' Joueur', 'Joueur ', 'joueur'):
            with self.subTest(name=name), closing(sqlite3.connect(self.path)) as db:
                db.execute('BEGIN IMMEDIATE')
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'captured_character_mismatch'):
                    profiles.save_captured_avatar(db, ident, {'name': name, 'level': 50, 'avatar': avatar})
                db.rollback()
                self.assertEqual(profiles.avatar_for(db, ident), '')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            profiles.save_captured_avatar(db, ident, {'name': 'Joueur', 'level': 50, 'avatar': avatar})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), avatar)

    def test_captured_avatar_accepts_canonically_equivalent_accents(self):
        ident = profiles.select(self.path, save(character(name='Épée')), 0)
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            profiles.save_captured_avatar(db, ident, {'name': 'E\u0301pée', 'level': 50, 'avatar': avatar})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), avatar)

    def test_other_han_spelling_or_level_cannot_replace_the_selected_avatar(self):
        ident = profiles.select(self.path, save(character(name='劍客', level=150)), 0)
        original = jpeg()
        other = base64.b64encode(b'\xff\xd8\xffother').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            profiles.save_captured_avatar(db, ident, {'name': '劍客', 'level': 150, 'avatar': original})
        for name, level in (('剑客', 150), ('劍客', 151)):
            with self.subTest(name=name, level=level), closing(sqlite3.connect(self.path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'captured_character_mismatch'):
                    profiles.save_captured_avatar(db, ident, {'name': name, 'level': level, 'avatar': other})
                self.assertEqual(profiles.avatar_for(db, ident), original)

    def test_same_level_arabic_order_collision_blocks_only_the_ambiguous_avatar(self):
        first = character(name='Luna نور')
        other = character(slot=1, name='نور Luna')
        ident = profiles.select(self.path, save(first, other), 0)
        avatar = jpeg()
        capture = {'name': first.name, 'level': first.level, 'avatar': avatar}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(profiles.CharacterProfileError, 'captured_character_mismatch'):
                profiles.save_captured_avatar(db, ident, capture)
            self.assertEqual(profiles.avatar_for(db, ident), '')
        # A refreshed snapshot with distinct levels resolves the ambiguity.
        profiles.select(self.path, save(first, replace(other, level=first.level + 1)), 0, existing_id=ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            profiles.save_captured_avatar(db, ident, capture)
            self.assertEqual(profiles.avatar_for(db, ident), avatar)

    def test_missing_name_blocks_historical_scores_avatar_or_level_but_not_empty_profile(self):
        avatar = base64.b64encode(b'\xff\xd8\xffsynthetic').decode('ascii')
        for column, value in [('combats', '1'), ('base64', avatar), ('userLevel', '12')]:
            with self.subTest(column=column):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE tabel_user SET combats=?,base64=?,userLevel=?', (encrypt('0'), encrypt(''), encrypt('0')))
                    db.execute('UPDATE tabel_user SET ' + column + '=?', (encrypt(value),))
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_missing'):
                    profiles.select(self.path, save(character()), 0, associate_legacy=True)
                self.assertIsNone(profiles.selected(self.path))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET combats=?,base64=?,userLevel=?', (encrypt('0'), encrypt(''), encrypt('0')))
        self.assertTrue(profiles.select(self.path, save(character()), 0, associate_legacy=True))

    def test_unreadable_legacy_profile_or_avatar_blocks_and_preserves_data(self):
        for name, avatar in [(b'broken', encrypt('')), (encrypt('Joueur fictif'), b'broken'),
                             (encrypt('Joueur fictif'), encrypt('not base64'))]:
            with self.subTest(name=name, avatar=avatar):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE tabel_user SET name=?,base64=?', (name, avatar))
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_profile_unreadable'):
                    profiles.select(self.path, save(character()), 0, associate_legacy=True)
                self.assertIsNone(profiles.selected(self.path))

    def test_existing_legacy_binding_recovers_avatar_without_overwriting_own_avatar(self):
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        old = base64.b64encode(b'\xff\xd8\xffold-image').decode('ascii')
        own = base64.b64encode(b'\xff\xd8\xffnew-image').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?', (encrypt('Joueur fictif'), encrypt(old)))
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, True))
        profiles.select(self.path, save(character(played=1001)), 0, existing_id=ident)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(profiles.avatar_for(db, ident), old)
            db.execute('UPDATE tracker_character_avatars SET avatar=? WHERE character_id=?', (encrypt(own), ident))
        profiles.select(self.path, save(character(played=1002)), 0, existing_id=ident)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), own)

    def test_existing_legacy_binding_rechecks_name_before_recovering_avatar(self):
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        avatar = base64.b64encode(b'\xff\xd8\xffold-image').decode('ascii')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?', (encrypt('Autre joueur'), encrypt(avatar)))
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.select(self.path, save(character(played=1001)), 0, existing_id=ident)
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.verify_selected_legacy(self.path, ident)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), '')
        self.assertEqual(profiles.selected(self.path)['seconds_played'], 1000)
        other = profiles.select(self.path, save(character(1, 'Second')), 1)
        self.assertNotEqual(other, ident)
        self.assertEqual(profiles.verify_selected_legacy(self.path, other), (False, False))

    def test_confirmed_rename_preserves_verified_legacy_binding_and_existing_avatar(self):
        old_avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt(old_avatar), encrypt('3'), encrypt('4')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'adopted')", (ident,))
            previous = db.execute('SELECT name,base64,victory,combats FROM tabel_user').fetchone()

        renamed = save(character(name='Nouveau nom', level=51, played=1001))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'confirmation_required'):
            profiles.select(self.path, renamed, 0, existing_id=ident)
        self.assertEqual(profiles.select(self.path, renamed, 0, existing_id=ident,
                                         confirm_ambiguous=True), ident)
        self.assertEqual(profiles.selected(self.path)['name'], 'Nouveau nom')
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        self.assertEqual(profiles.verified_legacy_rename_reference(
            self.path, ident, str(ACCOUNT), 'Nouveau nom'), 'Joueur fictif')
        self.assertIsNone(profiles.verified_legacy_rename_reference(
            self.path, ident, str(OTHER_ACCOUNT), 'Nouveau nom'))
        self.assertIsNone(profiles.verified_legacy_rename_reference(
            self.path, ident, str(ACCOUNT), 'Autre nom'))
        self.assertEqual(profiles.avatar_previews(self.path, renamed)[0], old_avatar)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT name,base64,victory,combats FROM tabel_user').fetchone(), previous)
            self.assertEqual(profiles.avatar_for(db, ident), old_avatar)

        # Proof survives subsequent selections and another explicitly confirmed rename.
        self.assertEqual(profiles.select(self.path, renamed, 0, existing_id=ident), ident)
        newer = save(character(name='Nom suivant', level=52, played=1002))
        self.assertEqual(profiles.select(self.path, newer, 0, existing_id=ident,
                                         confirm_ambiguous=True), ident)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        proof = profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Nom suivant')
        self.assertEqual(proof, {'legacy_name': 'Joueur fictif', 'previous_names': ('Nouveau nom',)})

    def test_existing_v1_rename_proof_is_upgraded_after_another_confirmed_rename(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt('1'), encrypt('1')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'adopted')", (ident,))
        first = save(character(name='Nom B', played=1001))
        profiles.select(self.path, first, 0, existing_id=ident, confirm_ambiguous=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            legacy = {'version': 1, 'character_id': ident, 'account_id': str(ACCOUNT), 'legacy_name': 'Joueur fictif'}
            db.execute('UPDATE tracker_character_legacy_renames SET proof=? WHERE character_id=?', (profiles._encode(legacy), ident))
        self.assertEqual(profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Nom B'),
                         {'legacy_name': 'Joueur fictif', 'previous_names': ()})
        profiles.select(self.path, save(character(name='Nom C', played=1002)), 0,
                        existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Nom C'),
                         {'legacy_name': 'Joueur fictif', 'previous_names': ('Nom B',)})

    def test_renamed_binding_does_not_import_a_later_legacy_avatar(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt('1'), encrypt('1')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
            db.execute('UPDATE tabel_user SET base64=?', (encrypt(jpeg()),))
        renamed = save(character(name='Nouveau nom', played=1001))
        profiles.select(self.path, renamed, 0, existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(profiles.avatar_for(db, ident), '')

    def test_confirmed_legacy_rename_also_preserves_a_bound_profile_without_old_scores(self):
        old_avatar = jpeg()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,base64=?',
                       (encrypt('Joueur fictif'), encrypt(old_avatar)))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
        renamed = save(character(name='Nouveau nom', played=1001))
        profiles.select(self.path, renamed, 0, existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(profiles.avatar_for(db, ident), old_avatar)
            db.execute('UPDATE tabel_user SET name=?,base64=?,userLevel=?',
                       (encrypt(''), encrypt(''), encrypt('0')))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_missing'):
            profiles.verify_selected_legacy(self.path, ident)

    def test_fresh_profile_with_empty_original_records_confirmed_previous_name(self):
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
        profiles.select(self.path, save(character(name='Renommé', played=1001)), 0,
                        existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        proof = profiles.checked_legacy_rename_proof(self.path, ident, str(ACCOUNT), 'Renommé')
        self.assertEqual(proof, {'legacy_name': '', 'previous_names': ('Joueur fictif',)})

    def test_legacy_rename_requires_consistent_binding_and_nonregressing_identity(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt('1'), encrypt('1')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
        for changed in (character(name='Renommé', played=999), character(name='Renommé', level=49),
                        character(name='Renommé', kind='warrior')):
            with self.subTest(changed=changed):
                with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
                    profiles.select(self.path, save(changed), 0, existing_id=ident, confirm_ambiguous=True)
                self.assertEqual(profiles.selected(self.path)['name'], 'Joueur fictif')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE leaderboard_character_protocol SET legacy_character_id='other'")
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.select(self.path, save(character(name='Renommé', played=1001)), 0,
                            existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.selected(self.path)['name'], 'Joueur fictif')

    def test_confirmed_rename_rejects_changed_legacy_profile_or_binding(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?,victory=?,combats=?',
                       (encrypt('Joueur fictif'), encrypt('1'), encrypt('1')))
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            db.execute('CREATE TABLE leaderboard_character_protocol (id INTEGER PRIMARY KEY, legacy_character_id TEXT, phase TEXT)')
            db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,?,'pending')", (ident,))
        renamed = save(character(name='Nouveau nom', played=1001))
        profiles.select(self.path, renamed, 0, existing_id=ident, confirm_ambiguous=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Profil différent'),))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.verify_selected_legacy(self.path, ident)
        self.assertIsNone(profiles.verified_legacy_rename_reference(
            self.path, ident, str(ACCOUNT), 'Nouveau nom'))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_name_mismatch'):
            profiles.select(self.path, renamed, 0, existing_id=ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET name=?', (encrypt('Joueur fictif'),))
            db.execute("UPDATE leaderboard_character_protocol SET legacy_character_id='different'")
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_profile_unreadable'):
            profiles.verify_selected_legacy(self.path, ident)
        self.assertEqual(profiles.selected(self.path)['name'], 'Nouveau nom')

    def test_new_combats_do_not_turn_an_initially_empty_legacy_profile_into_an_error(self):
        ident = profiles.select(self.path, save(character()), 0, associate_legacy=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE tracker_character_legacy_stats (id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
            db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (ident,))
            # Aggregate counters continue to grow after the first selection.
            db.execute('UPDATE tabel_user SET victory=?,combats=?', (encrypt('1'), encrypt('1')))
        self.assertEqual(profiles.verify_selected_legacy(self.path, ident), (True, False))
        self.assertEqual(profiles.select(self.path, save(character(played=1001)), 0, existing_id=ident), ident)

    def test_plaintext_legacy_scores_and_invasion_totals_are_not_ignored(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET victory=0,defeat=0,combats=0')
            db.execute('UPDATE mode_stats SET combats=1')
        self.assertTrue(profiles.observe(self.path, save(character()))['legacy_association_required'])

    def test_invalid_legacy_score_blocks_selection(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tabel_user SET victory=?', (b'bad',))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'legacy_scores_unreadable'):
            profiles.select(self.path, save(character()), 0, associate_legacy=True)
        self.assertIsNone(profiles.selected(self.path))

    def test_reused_slot_or_rollback_requires_explicit_confirmation(self):
        ident = profiles.select(self.path, save(character()), 0)
        reused = save(character(name='Autre', played=30))
        candidate = profiles.observe(self.path, reused)['characters'][0]['candidates'][0]
        self.assertEqual(candidate['match'], 'ambiguous')
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'confirmation_required'):
            profiles.select(self.path, reused, 0, existing_id=ident)
        self.assertEqual(profiles.selected(self.path)['name'], 'Joueur fictif')
        self.assertEqual(profiles.select(self.path, reused, 0, existing_id=ident, confirm_ambiguous=True), ident)
        self.assertEqual(profiles.selected(self.path)['name'], 'Autre')

    def test_separate_accounts_never_share_candidate_or_binding(self):
        ident = profiles.select(self.path, save(character()), 0)
        other = save(character(), account=OTHER_ACCOUNT)
        self.assertEqual(profiles.observe(self.path, other)['characters'][0]['candidates'], [])
        self.assertEqual(profiles.observe(self.path, other)['known_characters'], [])
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'account_mismatch'):
            profiles.select(self.path, other, 0, existing_id=ident, confirm_ambiguous=True)
        self.assertEqual(profiles.selected(self.path)['id'], ident)

    def test_same_slot_same_name_is_not_proof_and_new_id_is_explicit(self):
        ident = profiles.select(self.path, save(character()), 0)
        observed = profiles.observe(self.path, save(character(played=1100)))
        self.assertEqual(observed['characters'][0]['candidates'][0]['match'], 'consistent_unverified')
        new_id = profiles.select(self.path, save(character(played=1100)), 0)
        self.assertNotEqual(new_id, ident)
        self.assertEqual(len(profiles.observe(self.path, save(character(played=1100)))['known_characters']), 2)

    def test_invalid_or_missing_slot_does_not_change_selected_profile(self):
        ident = profiles.select(self.path, save(character()), 0)
        for bad, slot in ((save(character(level=0)), 0), (save(character()), 1),
                          (save(character(), character()), 0), (save(character(), account=5), 0)):
            with self.assertRaises(profiles.CharacterProfileError):
                profiles.select(self.path, bad, slot)
            self.assertEqual(profiles.selected(self.path)['id'], ident)

    def test_unreadable_existing_profile_does_not_get_replaced(self):
        ident = profiles.select(self.path, save(character()), 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE tracker_characters SET payload=? WHERE id=?', (b'corrupt', ident))
        with self.assertRaisesRegex(profiles.CharacterProfileError, 'profile_unreadable'):
            profiles.select(self.path, save(character()), 0, existing_id=ident)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT payload FROM tracker_characters WHERE id=?', (ident,)).fetchone()[0], b'corrupt')


if __name__ == '__main__':
    unittest.main()
