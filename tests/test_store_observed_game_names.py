import json
import sqlite3
import sys
import tempfile
import types
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import application
from application import runtime_paths, steam_game_names as names, steam_observation_consent as consent
from application.leaderboard_namespaces import LeaderboardNamespace


class StoreObservedGameNamesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.user, self.history = self.root / 'user.db', self.root / 'history.db'
        self.owner = str(uuid.uuid4())
        self.ns = LeaderboardNamespace.production()
        self.sid = '76561198000000002'
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('CREATE TABLE synthetic(id INTEGER)')
            db.commit()
        with closing(sqlite3.connect(self.history)) as db:
            db.execute('CREATE TABLE detection_history(id INTEGER,kind TEXT,metadata BLOB,character_id TEXT)')
            db.execute('INSERT INTO detection_history VALUES(1,?,?,?)',
                       ('steam_encounter', json.dumps({'id': self.sid, '_directory_character': self.owner,
                        '_directory_origin': 'synthetic-provenance'}).encode(), self.owner))
            db.commit()
        init = types.ModuleType('application.init')
        init.database_user = str(self.user)
        detection = types.SimpleNamespace(_connect=lambda: sqlite3.connect(self.history))
        secur = types.SimpleNamespace(encrypt_value=lambda value: value.encode(), decrypt_value=lambda value: value)
        sync = types.SimpleNamespace(notify=lambda _: None)
        for item in (patch.object(runtime_paths, 'FROZEN', True), patch.object(runtime_paths, 'STORE_BUILD', True),
                     patch.dict(sys.modules, {'application.init': init, 'application.secur': secur}),
                     patch.object(application, 'detection_history', detection, create=True),
                     patch.object(application, 'steam_observation_sync', sync, create=True),
                     patch.object(names, '_decode', side_effect=lambda raw: json.loads(raw.decode()))):
            item.start()
            self.addCleanup(item.stop)

    def test_explicit_store_consent_controls_name_epochs_without_creating_on_read(self):
        self.assertIsNone(names._share_tokens(self.ns, self.owner, create=True))
        with closing(sqlite3.connect(self.user)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='steam_observation_authorizations'").fetchone())
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, True)
            epochs = consent.ensure_initial_epochs(db, self.ns, self.owner)
            db.commit()
        self.assertEqual(names._share_tokens(self.ns, self.owner, create=True), epochs)
        self.assertIsNone(names._share_tokens(self.ns, str(uuid.uuid4()), create=True))
        with patch.object(runtime_paths, 'FROZEN', False):
            self.assertIsNone(names._share_tokens(self.ns, self.owner, create=True))

    def test_old_ocr_names_are_not_shareable_after_withdrawal_and_new_opt_in(self):
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, True)
            old = consent.ensure_initial_epochs(db, self.ns, self.owner)
            db.commit()
        provenance = {'_directory_character': self.owner, '_directory_origin': 'synthetic-provenance'}
        self.assertTrue(names.store_name(1, self.sid, self.owner, 'Fictif', shared_provenance=provenance, shared_tokens=old))
        with closing(sqlite3.connect(self.history)) as db:
            metadata = json.loads(db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0])
        self.assertEqual(names.shareable_names(metadata, old), ['Fictif'])
        with closing(sqlite3.connect(self.user)) as db:
            db.execute('BEGIN IMMEDIATE')
            consent.set_publication_consent(db, self.ns, self.owner, False)
            consent.set_publication_consent(db, self.ns, self.owner, True)
            current = consent.ensure_initial_epochs(db, self.ns, self.owner)
            db.commit()
        self.assertNotEqual(old, current)
        self.assertEqual(names.shareable_names(metadata, current), [])


if __name__ == '__main__':
    unittest.main()
