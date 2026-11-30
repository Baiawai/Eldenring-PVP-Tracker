"""Idempotent archive schema used by history and player readers."""
import sqlite3


def ensure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS history_archives (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
        event_count INTEGER NOT NULL, payload_bytes INTEGER NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS history_archive_events (
        archive_id INTEGER NOT NULL, original_id INTEGER NOT NULL,
        recorded_at TEXT NOT NULL, mode TEXT NOT NULL, message BLOB NOT NULL,
        kind TEXT NOT NULL, metadata BLOB,
        PRIMARY KEY(archive_id, original_id))''')
    columns = {row[1] for row in db.execute('PRAGMA table_info(history_archive_events)')}
    if 'character_id' not in columns:
        try:
            db.execute('ALTER TABLE history_archive_events ADD COLUMN character_id TEXT')
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    if 'legacy_candidate' not in columns:
        try:
            db.execute('ALTER TABLE history_archive_events ADD COLUMN legacy_candidate INTEGER NOT NULL DEFAULT 0')
        except sqlite3.OperationalError as exc:
            if 'duplicate column' not in str(exc).lower():
                raise
    db.execute('CREATE INDEX IF NOT EXISTS history_archive_character ON history_archive_events(character_id, archive_id, original_id)')
    db.execute('CREATE INDEX IF NOT EXISTS history_archive_original ON history_archive_events(original_id)')
    db.commit()
