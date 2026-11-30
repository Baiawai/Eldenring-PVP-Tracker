"""Keep ownership separate from legacy nine-column capture rows."""
from contextlib import closing
import sqlite3


class CaptureId(int):
    """The persisted ID and its owner as decided by the insert transaction."""
    def __new__(cls, value, owner):
        result = super().__new__(cls, value)
        result.character_owner = owner
        return result


def ensure_schema(db):
    """Create the side table without rewriting existing captures.

    Old rows have no owner. Triggers prevent an ID reused by an older tracker
    or retention cleanup from inheriting a previous capture's owner.
    """
    db.execute('CREATE TABLE IF NOT EXISTS capture_character_owner '
               '(capture_id INTEGER PRIMARY KEY, character_id TEXT NOT NULL)')
    db.execute('CREATE INDEX IF NOT EXISTS capture_owner_character '
               'ON capture_character_owner(character_id, capture_id)')
    db.execute('CREATE TABLE IF NOT EXISTS capture_owner_migration '
               '(id INTEGER PRIMARY KEY CHECK(id=1), complete INTEGER NOT NULL, character_id TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS legacy_capture_candidate (capture_id INTEGER PRIMARY KEY)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS capture_character_owner_on_delete
                  AFTER DELETE ON tabel_captures BEGIN
                    DELETE FROM capture_character_owner WHERE capture_id=OLD.id;
                  END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS capture_character_owner_on_insert
                  AFTER INSERT ON tabel_captures BEGIN
                    DELETE FROM capture_character_owner WHERE capture_id=NEW.id;
                  END''')
    # Capture the exact original candidate set, not an ID cutoff: old IDs may
    # be reused after retention cleanup, even by a previous tracker version.
    started = db.execute('SELECT 1 FROM capture_owner_migration WHERE id=1').fetchone()
    if not started:
        db.execute('INSERT INTO capture_owner_migration(id,complete,character_id) VALUES(1,0,NULL)')
        db.execute('''INSERT INTO legacy_capture_candidate(capture_id)
                      SELECT c.id FROM tabel_captures c
                      WHERE NOT EXISTS (SELECT 1 FROM capture_character_owner o WHERE o.capture_id=c.id)''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS legacy_capture_candidate_on_delete
                  AFTER DELETE ON tabel_captures BEGIN
                    DELETE FROM legacy_capture_candidate WHERE capture_id=OLD.id;
                  END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS legacy_capture_candidate_on_insert
                  AFTER INSERT ON tabel_captures BEGIN
                    DELETE FROM legacy_capture_candidate WHERE capture_id=NEW.id;
                  END''')


def migrate_legacy_on_connection(db, profile_schema='capture_profile'):
    """Assign the frozen legacy candidates once, using a verified legacy ID.

    Caller must hold an explicit write transaction spanning the capture DB and
    its attached profile DB. A missing legacy ID leaves candidates untouched.
    """
    if not db.in_transaction:
        raise ValueError('write_transaction_required')
    from application.character_data_scope import legacy_character_on_connection
    ensure_schema(db)
    row = db.execute('SELECT complete FROM capture_owner_migration WHERE id=1').fetchone()
    if row[0]:
        return False
    owner = legacy_character_on_connection(db, profile_schema)
    if owner is None:
        return False
    db.execute('''INSERT OR IGNORE INTO capture_character_owner(capture_id,character_id)
                  SELECT c.id,? FROM legacy_capture_candidate l
                  JOIN tabel_captures c ON c.id=l.capture_id''', (owner,))
    db.execute('UPDATE capture_owner_migration SET complete=1,character_id=? WHERE id=1', (owner,))
    db.execute('DELETE FROM legacy_capture_candidate')
    return True


def migrate_legacy(capture_path, profile_path):
    """Try pending assignment atomically without opening or changing a UI."""
    with closing(sqlite3.connect(capture_path, timeout=10)) as db:
        row = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_owner_migration'").fetchone()
        if row and db.execute('SELECT complete FROM capture_owner_migration WHERE id=1').fetchone() == (1,):
            return False
        db.execute('ATTACH DATABASE ? AS capture_profile', (profile_path,))
        with db:
            db.execute('BEGIN IMMEDIATE')
            return migrate_legacy_on_connection(db)


def clause(db, alias, owner):
    """Return a SQL predicate and parameters for one trusted capture alias.

    None represents unassigned historical rows, never every character. A
    database without the optional table predates ownership and therefore has
    only unassigned captures. Alias is an internal constant, not user input.
    """
    if not isinstance(alias, str) or not alias.isidentifier() or not alias.isascii():
        raise ValueError('invalid_capture_alias')
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capture_character_owner'").fetchone()
    if not exists:
        return ('1=1', ()) if owner is None else ('0=1', ())
    if owner is None:
        return ('NOT EXISTS (SELECT 1 FROM capture_character_owner o WHERE o.capture_id=' + alias + '.id)', ())
    return ('EXISTS (SELECT 1 FROM capture_character_owner o WHERE o.capture_id=' + alias + '.id AND o.character_id=?)', (owner,))


def allowed_capture(db, capture_id, owner):
    predicate, params = clause(db, 'c', owner)
    return db.execute('SELECT 1 FROM tabel_captures c WHERE c.id=? AND ' + predicate,
                      (capture_id, *params)).fetchone() is not None
