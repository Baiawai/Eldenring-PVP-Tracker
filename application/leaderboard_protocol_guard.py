"""Validate local character protocol provenance without mutating storage."""
import re
import sqlite3

from application.leaderboard_namespaces import LeaderboardNamespace


def validate(db, namespace, *, schema='main'):
    """Return False if absent, True if coherent; reject contradictory state."""
    if (not isinstance(db, sqlite3.Connection) or not isinstance(namespace, LeaderboardNamespace) or
            namespace.origin is None or not namespace.network_allowed or
            not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', schema)):
        raise ValueError('character_protocol_conflict')
    prefix = '"' + schema + '".'
    table = namespace.table('leaderboard_character_protocol')
    try:
        if not db.execute('SELECT 1 FROM ' + prefix + "sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            return False
        row = db.execute('SELECT phase,server,installation FROM ' + prefix + namespace.quoted('leaderboard_character_protocol') +
                         ' WHERE id=1').fetchone()
        if not row:
            raise ValueError('character_protocol_conflict')
        phase, server, installation = row
        if phase == 'pending' and server is None and installation is None:
            identity_table = namespace.table('online_leaderboard')
            if db.execute('SELECT 1 FROM ' + prefix + "sqlite_master WHERE type='table' AND name=?", (identity_table,)).fetchone():
                identity = db.execute('SELECT uuid,token,server_url FROM ' + prefix + namespace.quoted('online_leaderboard') +
                                      ' WHERE id=1').fetchone()
                if not identity or (any(identity) and not (identity[0] and identity[1] and identity[2] == namespace.origin)):
                    raise ValueError('character_protocol_conflict')
            return True
        if phase not in ('pending', 'adopted') or server != namespace.origin or not isinstance(installation, str) or not installation:
            raise ValueError('character_protocol_conflict')
        identity = db.execute('SELECT uuid,token,server_url FROM ' + prefix + namespace.quoted('online_leaderboard') +
                              ' WHERE id=1').fetchone()
        if not identity or identity[0] != installation or not identity[1] or identity[2] != namespace.origin:
            raise ValueError('character_protocol_conflict')
        return True
    except sqlite3.Error as exc:
        raise ValueError('character_protocol_conflict') from exc
