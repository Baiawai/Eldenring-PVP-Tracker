"""Disposable, bounded membership cache; no clear Steam IDs or credentials."""
from contextlib import closing
import hashlib
import json
import logging
import math
import sqlite3
import time


TTL = 24 * 60 * 60.0
MAX_ENTRIES = 65536
_LOG = logging.getLogger(__name__)


def _database():
    from application.runtime_paths import database_path
    return database_path('player_tracker_members.db')


def _digest(value):
    return hashlib.sha256(json.dumps(value, separators=(',', ':')).encode('utf-8')).hexdigest()


class MemberCache:
    def __init__(self, database=_database, clock=time.time):
        self._database, self._clock = database, clock

    def _connect(self):
        db = sqlite3.connect(self._database(), timeout=1)
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS members (
                context TEXT NOT NULL, steam_key TEXT NOT NULL,
                checked_at REAL NOT NULL, member INTEGER NOT NULL CHECK(member IN (0,1)),
                PRIMARY KEY(context,steam_key))''')
        except Exception:
            db.close()
            raise
        return db

    def load(self, context, scope):
        """Return hashed keys and remaining lifetimes, never extend old checks."""
        now = self._clock()
        try:
            with closing(self._connect()) as db:
                rows = db.execute('SELECT steam_key,checked_at,member FROM members '
                                  'WHERE context=? AND checked_at>? AND checked_at<=? '
                                  'ORDER BY checked_at DESC LIMIT ?',
                                  (_digest((context, scope)), now - TTL, now, MAX_ENTRIES)).fetchall()
            return {key: (checked + TTL - now, bool(member)) for key, checked, member in rows
                    if isinstance(checked, (int, float)) and math.isfinite(checked) and member in (0, 1)}
        except (OSError, sqlite3.Error):
            _LOG.warning('Unable to read optional player membership cache')
            return {}

    def save(self, context, scope, values):
        now = self._clock()
        try:
            with closing(self._connect()) as db, db:
                db.executemany('INSERT INTO members(context,steam_key,checked_at,member) VALUES(?,?,?,?) '
                               'ON CONFLICT(context,steam_key) DO UPDATE SET '
                               'checked_at=excluded.checked_at,member=excluded.member',
                               [(_digest((context, scope)), self.key(ident), now, int(member))
                                for ident, member in values.items()])
                db.execute('DELETE FROM members WHERE checked_at<=? OR checked_at>?', (now - TTL, now))
                db.execute('DELETE FROM members WHERE rowid IN '
                           '(SELECT rowid FROM members ORDER BY checked_at DESC,rowid DESC LIMIT -1 OFFSET ?)',
                           (MAX_ENTRIES,))
        except (OSError, sqlite3.Error):
            _LOG.warning('Unable to save optional player membership cache')

    def forget(self, context, scope):
        try:
            with closing(self._connect()) as db, db:
                db.execute('DELETE FROM members WHERE context=?', (_digest((context, scope)),))
        except (OSError, sqlite3.Error):
            _LOG.warning('Unable to clear optional player membership cache')

    @staticmethod
    def key(ident):
        return _digest(('player-membership-v1', ident))
