"""End-to-end ownership and archive checks with isolated tracker databases."""
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CharacterHistoryScopeTests(unittest.TestCase):
    def test_reencrypted_legacy_copies_match_by_content_and_real_conflicts_stay_unassigned(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value
with closing(detection_history._connect()):
    pass
when = '2020-01-01 00:00:00'
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('INSERT INTO history_archives VALUES(1,?,4,4)', (when,))
    for ident, kind in ((21, 'detection'), (22, 'steam_encounter'), (23, 'detection'), (24, 'detection')):
        active = encrypt_value('same event') if ident != 24 else b'invalid ciphertext'
        archived = encrypt_value('different' if ident == 23 else 'same event') if ident != 24 else active
        if ident in (21, 22):
            assert active != archived
        metadata = '{"id":"76561197960265729","name":"Synthetic"}'
        left = encrypt_value(metadata) if kind == 'steam_encounter' else None
        right = encrypt_value(metadata) if kind == 'steam_encounter' else None
        db.execute("INSERT INTO detection_history(id,recorded_at,mode,kind,message,metadata,legacy_candidate) VALUES(?,?,'Arena',?,?,?,1)", (ident, when, kind, active, left))
        db.execute("INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,kind,message,metadata,legacy_candidate) VALUES(1,?,?,'Arena',?,?,?,1)", (ident, when, kind, archived, right))
    originals = db.execute('SELECT id,message,metadata FROM detection_history ORDER BY id').fetchall()
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT id,character_id,legacy_candidate FROM detection_history ORDER BY id').fetchall() == [(21,None,1),(22,None,1),(23,None,2),(24,None,2)]
legacy = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (legacy,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY,selected_id TEXT,legacy_state TEXT,legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (legacy,legacy))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY,character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (legacy,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY,phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
for _ in range(2):
    with closing(detection_history._connect()) as db:
        expected = [(21,legacy,0),(22,legacy,0),(23,None,2),(24,None,2)]
        assert db.execute('SELECT id,character_id,legacy_candidate FROM detection_history ORDER BY id').fetchall() == expected
        assert db.execute('SELECT original_id,character_id,legacy_candidate FROM history_archive_events ORDER BY original_id').fetchall() == expected
        assert db.execute('SELECT id,message,metadata FROM detection_history ORDER BY id').fetchall() == originals
'''
        with tempfile.TemporaryDirectory(prefix='tracker-reencrypted-history-') as directory:
            env = dict(os.environ, APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_legacy_copies_with_invalid_or_missing_profile_owner_remain_unassigned(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value
legacy, orphan = str(uuid.uuid4()), str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (legacy,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (legacy, legacy))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
with closing(detection_history._connect()):
    pass
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("INSERT INTO history_archives VALUES(1,'2020-01-01 00:00:00',2,2)")
    for ident, owner in ((11, 'invalid'), (12, orphan)):
        blob = encrypt_value('event %s' % ident)
        fields = (ident, '2020-01-01 00:00:00', 'Arena', blob, 'detection', None)
        db.execute("""INSERT INTO detection_history(id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
                      VALUES(?,?,?,?,?,?,?,0)""", (*fields, owner))
        db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
                      VALUES(1,?,?,?,?,?,?,NULL,1)""", fields)
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT original_id,character_id,legacy_candidate FROM history_archive_events ORDER BY original_id').fetchall() == [(11,None,2),(12,None,2)]
    assert db.execute('SELECT id,character_id FROM detection_history ORDER BY id').fetchall() == [(11,'invalid'),(12,orphan)]
# Removing the corrupt evidence must not make the quarantined copies appear
# safe to assign to the selected legacy character at a later startup.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('DELETE FROM detection_history')
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT original_id,character_id,legacy_candidate FROM history_archive_events ORDER BY original_id').fetchall() == [(11,None,2),(12,None,2)]
'''
        with tempfile.TemporaryDirectory(prefix='tracker-history-invalid-owner-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_ambiguity_is_preserved_before_legacy_identity_is_resolved(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value

with closing(detection_history._connect()):
    pass
when = '2020-01-01 00:00:00'
same = encrypt_value('same')
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.executemany('INSERT INTO history_archives(id,created_at,event_count,payload_bytes) VALUES(?,?,1,1)',
                   [(1,when), (2,when), (3,when)])
    db.execute("INSERT INTO detection_history(id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(10,?,'Arena','detection',?,NULL,1)", (when,encrypt_value('active')))
    db.execute("INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(1,10,?,'Arena','detection',?,NULL,1)", (when,encrypt_value('different')))
    # An earlier quarantine must not be treated as proof for a new candidate.
    db.execute("INSERT INTO detection_history(id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(11,?,'Arena','detection',?,NULL,1)", (when,same))
    db.execute("INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(2,11,?,'Arena','detection',?,NULL,2)", (when,same))
    # Identical unowned legacy copies remain eligible while resolution is pending.
    db.execute("INSERT INTO detection_history(id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(12,?,'Arena','detection',?,NULL,1)", (when,same))
    db.execute("INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,kind,message,character_id,legacy_candidate) VALUES(3,12,?,'Arena','detection',?,NULL,1)", (when,same))
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT id,character_id,legacy_candidate FROM detection_history ORDER BY id').fetchall() == [(10,None,2),(11,None,2),(12,None,1)]
    assert db.execute('SELECT original_id,character_id,legacy_candidate FROM history_archive_events ORDER BY original_id').fetchall() == [(10,None,2),(11,None,2),(12,None,1)]

# Remove evidence before the legacy identity becomes available. Quarantine is
# durable; the remaining harmless identical legacy candidate may be assigned.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('DELETE FROM history_archive_events')
a = str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.execute('INSERT INTO tracker_characters VALUES(?)', (a,))
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (a,a))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (a,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT id,character_id,legacy_candidate FROM detection_history ORDER BY id').fetchall() == [(10,None,2),(11,None,2),(12,a,0)]
'''
        with tempfile.TemporaryDirectory(prefix='tracker-history-quarantine-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_legacy_ownership_never_follows_an_unproven_reused_identifier(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value

with closing(detection_history._connect()):
    pass
a,b = str(uuid.uuid4()),str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.executemany('INSERT INTO tracker_characters VALUES(?)', [(a,), (b,)])
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (b,a))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (a,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")

with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.executemany('INSERT INTO history_archives(id,created_at,event_count,payload_bytes) VALUES(?,?,1,1)',
                   [(n,'2020-01-01 00:00:00') for n in range(1,11)])
    def active(ident, timestamp, text, owner, candidate):
        db.execute("""INSERT INTO detection_history(id,recorded_at,mode,kind,message,metadata,character_id,legacy_candidate)
                      VALUES(?,?,'Arena','detection',?,NULL,?,?)""", (ident,timestamp,text,owner,candidate))
    def archived(archive, ident, timestamp, text, owner, candidate):
        db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,kind,message,metadata,character_id,legacy_candidate)
                      VALUES(?,?,?,'Arena','detection',?,NULL,?,?)""", (archive,ident,timestamp,text,owner,candidate))
    t1,t2 = '2020-01-01 00:00:00','2020-01-01 00:00:01'
    # Different time or different ciphertext at the same time: never use B as evidence.
    active(101,t1,encrypt_value('B'),b,0); archived(1,101,t2,encrypt_value('A'),None,1)
    active(102,t1,encrypt_value('B'),b,0); archived(2,102,t1,encrypt_value('A'),None,1)
    # A byte-identical canonical archive copy proves the earlier owner.
    copied=encrypt_value('copy'); active(103,t1,copied,b,0); archived(3,103,t1,copied,None,1)
    # Dates in an old noncanonical format cannot prove two rows are copies.
    old=encrypt_value('old'); active(104,'legacy date',old,b,0); archived(4,104,'legacy date',old,None,1)
    # A single old candidate still belongs to the resolved legacy profile.
    active(105,'legacy date',encrypt_value('single'),None,1)
    # Both unowned byte-identical copies can be associated with the legacy profile.
    shared=encrypt_value('same'); active(106,t1,shared,None,1); archived(5,106,t1,shared,None,1)
    # Conflicting owners for identical copies never get resolved by inference.
    conflict=encrypt_value('conflict'); active(107,t1,conflict,b,0)
    archived(6,107,t1,conflict,a,0); archived(7,107,t1,conflict,None,1)
    # A matching timestamp and ciphertext alone cannot override a different mode or metadata.
    mode=encrypt_value('mode'); active(108,t1,mode,b,0); archived(8,108,t1,mode,None,1)
    db.execute("UPDATE history_archive_events SET mode='Invasion' WHERE archive_id=8")
    metadata=encrypt_value('metadata'); active(109,t1,metadata,b,0); archived(9,109,t1,metadata,None,1)
    db.execute('UPDATE history_archive_events SET metadata=? WHERE archive_id=9', (encrypt_value('{}'),))

for _ in range(2):
    with closing(detection_history._connect()) as db:
        for event in (101,102,104,107,108,109):
            row = db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=? AND character_id IS NULL', (event,)).fetchone()
            assert row == (None,2), (event,row)
        assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=103').fetchone() == (b,0)
        assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=105').fetchone() == (a,0)
        assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=106').fetchone() == (a,0)
        assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=106').fetchone() == (a,0)

# Removing the conflicting active or owned archive rows must not turn a
# quarantined candidate into a new proof of ownership on the next connection.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute('DELETE FROM detection_history WHERE id IN (101,102,104,107,108,109)')
    db.execute('DELETE FROM history_archive_events WHERE original_id=107 AND character_id IS NOT NULL')
with closing(detection_history._connect()) as db:
    for event in (101,102,104,107,108,109):
        assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=?', (event,)).fetchone() == (None,2)
'''
        with tempfile.TemporaryDirectory(prefix='tracker-history-reused-id-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_history_ids_remain_unique_after_an_old_version_archives_new_events(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value

# Initialize both the sequence and ownership migration, as a recent tracker does.
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT last_id FROM detection_history_sequence WHERE id=1').fetchone() == (0,)

# An older version can record and archive an event without updating the newer
# sequence table. The archived ID must remain reserved when this version starts.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("INSERT INTO history_archives(id,created_at,event_count,payload_bytes) VALUES(1,'2020-01-01 00:00:00',1,1)")
    db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata)
                  VALUES(1,31,'2020-01-01 00:00:00','Arena',?,'detection',NULL)""", (encrypt_value('archived'),))
new_id = detection_history.record_detection('new event', 'Arena')
assert new_id > 31, new_id
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT original_id FROM history_archive_events WHERE archive_id=1').fetchone() == (31,)
    assert db.execute('SELECT last_id FROM detection_history_sequence WHERE id=1').fetchone() == (new_id,)
'''
        with tempfile.TemporaryDirectory(prefix='tracker-history-sequence-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_existing_archive_rows_remain_unassigned_and_unchanged(self):
        from application import history_archive_schema
        with tempfile.TemporaryDirectory(prefix='tracker-history-migration-') as directory:
            with closing(sqlite3.connect(Path(directory) / 'history.db')) as db:
                db.execute('CREATE TABLE history_archives(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, event_count INTEGER NOT NULL, payload_bytes INTEGER NOT NULL)')
                db.execute('CREATE TABLE history_archive_events(archive_id INTEGER NOT NULL, original_id INTEGER NOT NULL, '
                           'recorded_at TEXT NOT NULL, mode TEXT NOT NULL, message BLOB NOT NULL, kind TEXT NOT NULL, metadata BLOB, '
                           'PRIMARY KEY(archive_id, original_id))')
                db.execute("INSERT INTO history_archives VALUES(1,'2020-01-01 00:00:00',1,6)")
                db.execute("INSERT INTO history_archive_events VALUES(1,8,'2020-01-01 00:00:00','Arena',?,'detection',NULL)", (b'cipher',))
                db.commit()
                history_archive_schema.ensure(db)
                history_archive_schema.ensure(db)
                self.assertEqual(db.execute('SELECT original_id,message,character_id FROM history_archive_events').fetchone(), (8, b'cipher', None))

    def test_legacy_candidates_survive_late_resolution_restore_and_failure(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, sys, threading, types, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init
from application.secur import encrypt_value
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("CREATE TABLE detection_history(id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, mode TEXT NOT NULL, message BLOB NOT NULL, kind TEXT NOT NULL, metadata BLOB)")
    db.execute("INSERT INTO detection_history VALUES(5,'2020-01-01 00:00:00','Arena',?,'detection',NULL)", (encrypt_value('legacy active'),))
    db.execute("CREATE TABLE history_archives(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, event_count INTEGER NOT NULL, payload_bytes INTEGER NOT NULL)")
    db.execute("CREATE TABLE history_archive_events(archive_id INTEGER NOT NULL, original_id INTEGER NOT NULL, recorded_at TEXT NOT NULL, mode TEXT NOT NULL, message BLOB NOT NULL, kind TEXT NOT NULL, metadata BLOB, PRIMARY KEY(archive_id,original_id))")
    db.execute("INSERT INTO history_archives VALUES(1,'2020-01-01 00:00:00',1,1)")
    db.execute("INSERT INTO history_archive_events VALUES(1,9,'2020-01-01 00:00:00','Arena',?,'detection',NULL)", (encrypt_value('legacy archive'),))
functions = types.ModuleType('application.functions')
functions.run_monitor = False; functions.monitor_lock = threading.Lock(); functions.invasion_search_history_id = None
online = types.ModuleType('application.online_leaderboard')
online._CHARACTER_SELECTION_LOCK = threading.Lock()
sys.modules['application.functions'] = functions
sys.modules['application.online_leaderboard'] = online
from application import detection_history, history_archives
client = app.test_client()
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT legacy_candidate FROM detection_history WHERE id=5').fetchone() == (1,)
    assert db.execute('SELECT legacy_candidate FROM history_archive_events WHERE original_id=9').fetchone() == (1,)
assert client.post('/history-archives/1/restore').json['restored'] == 1
late = detection_history.record_detection('new but unattributed', 'Arena')
assert late > 9
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT legacy_candidate FROM detection_history WHERE id=9').fetchone() == (1,)
    assert db.execute('SELECT legacy_candidate FROM detection_history WHERE id=?', (late,)).fetchone() == (0,)
a,b = str(uuid.uuid4()),str(uuid.uuid4())
with closing(sqlite3.connect(init.database_capture)) as db, db:
    # An explicitly owned active copy beats the legacy default for the same
    # archived event; neither copy may be overwritten with another owner.
    db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
                  SELECT 1,id,recorded_at,mode,message,kind,metadata,NULL,1 FROM detection_history WHERE id=5""")
    db.execute('UPDATE detection_history SET character_id=?,legacy_candidate=0 WHERE id=5', (b,))
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.executemany('INSERT INTO tracker_characters VALUES(?)', [(a,), (b,)])
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT, legacy_state TEXT, legacy_character_id TEXT)')
    db.execute("INSERT INTO tracker_character_selection VALUES(1,?,'associated',?)", (b,a))
    db.execute('CREATE TABLE tracker_character_legacy_stats(id INTEGER PRIMARY KEY, character_id TEXT)')
    db.execute('INSERT INTO tracker_character_legacy_stats VALUES(1,?)', (a,))
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("CREATE TRIGGER fail_owner_migration BEFORE UPDATE OF character_id ON detection_history WHEN OLD.legacy_candidate=1 BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
try:
    detection_history._connect()
    raise AssertionError('migration failure was not propagated')
except sqlite3.IntegrityError:
    pass
with closing(sqlite3.connect(init.database_capture)) as db, db:
    assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=5').fetchone() == (b,0)
    assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=5').fetchone() == (None,1)
    assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=9').fetchone() == (None,1)
    db.execute('DROP TRIGGER fail_owner_migration')
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=5').fetchone() == (b,0)
    assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=5').fetchone() == (b,0)
    assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=9').fetchone() == (a,0)
    assert db.execute('SELECT character_id,legacy_candidate FROM history_archive_events WHERE original_id=9').fetchone() == (a,0)
    assert db.execute('SELECT character_id,legacy_candidate FROM detection_history WHERE id=?', (late,)).fetchone() == (None,0)
with closing(detection_history._connect()) as db:
    assert db.execute('SELECT character_id FROM detection_history WHERE id=5').fetchone() == (b,)
assert [event['id'] for event in client.get('/detection-history?scope=unassigned').json['events']] == [late]
assert [event['id'] for event in client.get('/detection-history').json['events']] == [5]  # selected B
print('Historical candidates, pending archive, rollback and resolved owner verified.')
'''
        with tempfile.TemporaryDirectory(prefix='tracker-history-legacy-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scoped_events_and_archive_transactions(self):
        script = r'''
from contextlib import closing
from pathlib import Path
import os, sqlite3, sys, threading, types, uuid
from flask import Flask
app = Flask(__name__)
from application import runtime_paths
runtime_paths.image_dir = lambda: Path(os.environ['APPDATA'])
from application import init, detection_history
from application.secur import encrypt_value
functions = types.ModuleType('application.functions')
functions.run_monitor = False
functions.monitor_lock = threading.Lock()
functions.invasion_search_history_id = None
online = types.ModuleType('application.online_leaderboard')
online._CHARACTER_SELECTION_LOCK = threading.Lock()
sys.modules['application.functions'] = functions
sys.modules['application.online_leaderboard'] = online
from application import history_archives
client = app.test_client()

old = detection_history.record_detection('Ancien événement', 'Arena')
old_archived = detection_history.record_detection('Ancien événement archivé', 'Arena')
with closing(detection_history._connect()) as db:
    history_archives._schema(db)
    with db:
        db.execute("INSERT INTO history_archives(created_at,event_count,payload_bytes) VALUES('2020-01-01 00:00:00',1,1)")
        old_archive = db.execute('SELECT MAX(id) FROM history_archives').fetchone()[0]
        db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id)
                      SELECT ?,id,recorded_at,mode,message,kind,metadata,character_id FROM detection_history WHERE id=?""",
                   (old_archive, old_archived))
        db.execute('DELETE FROM detection_history WHERE id=?', (old_archived,))
a, b = str(uuid.uuid4()), str(uuid.uuid4())
with closing(sqlite3.connect(init.database_user)) as db, db:
    db.execute('CREATE TABLE tracker_characters(id TEXT PRIMARY KEY)')
    db.executemany('INSERT INTO tracker_characters VALUES(?)', [(a,), (b,)])
    db.execute('CREATE TABLE tracker_character_selection(id INTEGER PRIMARY KEY, selected_id TEXT)')
    db.execute('CREATE TABLE leaderboard_character_protocol(id INTEGER PRIMARY KEY, phase TEXT)')
    db.execute("INSERT INTO leaderboard_character_protocol VALUES(1,'pending')")
    db.execute('INSERT INTO tracker_character_selection VALUES(1,?)', (a,))
def select(value):
    with closing(sqlite3.connect(init.database_user)) as db, db:
        db.execute('UPDATE tracker_character_selection SET selected_id=? WHERE id=1', (value,))
def ids(scope='current'):
    response = client.get('/detection-history', query_string={'scope':scope})
    assert response.status_code == 200, response.get_data(as_text=True)
    return [e['id'] for e in response.get_json()['events']]

a1 = detection_history.record_detection('Combat A', 'Arena')
select(b)
b1 = detection_history.record_detection('Combat B', 'Defense')
assert ids() == [b1]
assert ids('unassigned') == [old]
legacy_storage = client.get('/history-storage?scope=unassigned').get_json()
assert [item['id'] for item in legacy_storage['archives']] == [old_archive]
assert [event['id'] for event in client.get('/detection-history', query_string={
    'scope':'unassigned', 'archive_id':old_archive}).json['events']] == [old_archived]
assert client.post('/history-archives/%s/restore?scope=unassigned' % old_archive).status_code == 403
assert client.post('/history-archives/%s/delete?scope=unassigned' % old_archive).status_code == 403
select(a)
assert ids() == [a1]
assert client.post('/history-purge?scope=unassigned').status_code == 403
assert client.post('/history-archives?scope=unassigned').status_code == 403
assert client.post('/history-purge').status_code == 409
assert client.post('/history-archives').status_code == 409
assert client.post('/history-archives?scope=current&expected_character=' + b).status_code == 409
assert ids() == [a1]
archive = client.post('/history-archives?scope=current&expected_character=' + a)
assert archive.status_code == 200 and archive.json['archived'] == 1
assert ids() == [] and ids('unassigned') == [old]
info = client.get('/history-storage?scope=current').get_json()
assert len(info['archives']) == 1 and info['archives'][0]['events'] == 1
archive_id = info['archives'][0]['id']
select(b)
assert ids() == [b1]
assert client.get('/history-storage?scope=current').json['archives'] == []
assert client.post('/history-archives/%s/restore' % archive_id).status_code == 409
assert client.post('/history-archives/%s/delete' % archive_id).status_code == 409
assert client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, b)).status_code == 404
assert client.post('/history-archives/%s/delete?expected_character=%s' % (archive_id, b)).status_code == 404
select(a)
with closing(sqlite3.connect(init.database_capture)) as db:
    archived_date = db.execute('SELECT recorded_at FROM history_archive_events WHERE archive_id=? AND original_id=?', (archive_id, a1)).fetchone()[0]
for conflicting_owner, conflicting_date in ((b, archived_date), (a, '2099-01-01 00:00:00')):
    with closing(sqlite3.connect(init.database_capture)) as db, db:
        db.execute("""INSERT INTO detection_history(id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
                      VALUES(? ,?,'Arena',?,'detection',NULL,?,0)""",
                   (a1, conflicting_date, encrypt_value('unrelated event'), conflicting_owner))
    functions.invasion_search_history_id = 123
    conflict = client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, a))
    assert conflict.status_code == 409 and conflict.json['reason'] == 'archive_id_conflict'
    assert functions.invasion_search_history_id == 123
    with closing(sqlite3.connect(init.database_capture)) as db, db:
        assert db.execute('SELECT character_id,recorded_at FROM detection_history WHERE id=?', (a1,)).fetchone() == (conflicting_owner, conflicting_date)
        assert db.execute('SELECT character_id FROM history_archive_events WHERE archive_id=? AND original_id=?', (archive_id, a1)).fetchone() == (a,)
        db.execute('DELETE FROM detection_history WHERE id=?', (a1,))
# A missing historical owner with an unchanged date is insufficient evidence
# to identify a collision; retain the existing row without claiming its owner.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("""INSERT INTO detection_history(id,recorded_at,mode,message,kind,metadata,character_id,legacy_candidate)
                  VALUES(? ,?,'Arena',?,'detection',NULL,NULL,0)""", (a1, archived_date, encrypt_value('uncertain owner')))
assert client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, a)).json['restored'] == 0
with closing(sqlite3.connect(init.database_capture)) as db, db:
    assert db.execute('SELECT character_id FROM detection_history WHERE id=?', (a1,)).fetchone() == (None,)
    db.execute('DELETE FROM detection_history WHERE id=?', (a1,))
restored = client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, a))
assert restored.status_code == 200 and restored.json['restored'] == 1
assert client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, a)).json['restored'] == 0
# An old noncanonical date is not enough evidence to reject an otherwise
# possible duplicate; its event remains intact and is not inserted twice.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("UPDATE detection_history SET recorded_at='old date format' WHERE id=?", (a1,))
assert client.post('/history-archives/%s/restore?expected_character=%s' % (archive_id, a)).json['restored'] == 0
assert ids() == [a1]
assert client.post('/history-purge?expected_character=' + a).json['removed'] == 1
assert ids() == []
select(b)
assert ids() == [b1] and ids('unassigned') == [old]
with closing(sqlite3.connect(init.database_capture)) as db:
    assert db.execute('SELECT character_id FROM history_archive_events WHERE original_id=?', (a1,)).fetchone()[0] == a
# Deleting a character's part of an older mixed archive never removes its
# unrelated or unassigned entries or the archive containing those entries.
with closing(sqlite3.connect(init.database_capture)) as db, db:
    db.execute("""INSERT INTO history_archive_events(archive_id,original_id,recorded_at,mode,message,kind,metadata,character_id)
                  SELECT ?,original_id,recorded_at,mode,message,kind,metadata,character_id FROM history_archive_events
                  WHERE archive_id=? AND original_id=?""", (old_archive, archive_id, a1))
select(a)
assert client.post('/history-archives/%s/delete?expected_character=%s' % (old_archive, a)).status_code == 200
assert [event['id'] for event in client.get('/detection-history', query_string={
    'scope':'unassigned', 'archive_id':old_archive}).json['events']] == [old_archived]
# A simultaneous selection cannot bind an event to the wrong profile. Never
# wait while the Steam observation lock may be held: keep the event unassigned.
online._CHARACTER_SELECTION_LOCK.acquire()
try:
    racing = detection_history.record_detection('Événement pendant sélection', 'Arena')
finally:
    online._CHARACTER_SELECTION_LOCK.release()
assert racing in ids('unassigned') and racing not in ids()
steam = {'id':'76561198000000001', 'name':'Fictif', '_directory_character':False}
steam_a = detection_history.record_detection('Joueur Steam A', 'Arena', 'steam_encounter', steam)
select(b)
steam_b = detection_history.record_detection('Joueur Steam B', 'Arena', 'steam_encounter', steam)
assert [event['id'] for event in detection_history.read_steam_history(character_id=a)] == [steam_a]
assert [event['id'] for event in detection_history.read_steam_history(character_id=b)] == [steam_b]
assert {steam_a, steam_b}.issubset({event['id'] for event in detection_history.read_steam_history()})
print('Character history scope and archive lifecycle verified.')
'''
        with tempfile.TemporaryDirectory(prefix='tracker-character-history-') as directory:
            env = os.environ.copy()
            env.update(APPDATA=directory, LOCALAPPDATA=directory)
            result = subprocess.run([sys.executable, '-c', script], cwd=ROOT, env=env,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
