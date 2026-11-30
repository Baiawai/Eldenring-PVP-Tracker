"""Choose a fail-closed ranking context before the tracker starts workers.

This helper does not change configuration, create databases or start network
activity. The caller must complete origin-scoped recovery before enabling any
worker; selecting a namespace does not grant participation.
"""
from pathlib import Path
from contextlib import closing
import shutil
import sqlite3
import stat
import tempfile

from application import local_test
from application.leaderboard_namespaces import LeaderboardNamespace


def namespace_for_runtime(project, data_directory, *, frozen, isolated=False):
    if type(frozen) is not bool or type(isolated) is not bool:
        raise ValueError('invalid_runtime_context')
    if frozen:
        return LeaderboardNamespace.production()
    origin = local_test.development_origin(Path(project) / 'leaderboard-config.json',
                                           Path(data_directory), isolated=isolated)
    if not origin:
        return LeaderboardNamespace.offline()
    try:
        return LeaderboardNamespace.development(origin, isolated=isolated)
    except ValueError:
        return LeaderboardNamespace.offline()


def legacy_local_migration_pending(*database_paths):
    """Detect local or ambiguous old identities without touching source DBs.

    The original databases and SQLite sidecars are copied before SQLite opens
    anything, so even SQLite's WAL/shared-memory maintenance affects only the
    temporary copy. An unreadable copy fails closed rather than guessing.
    """
    def regular_file(path):
        # Path.is_file() suppresses some access errors: those must not be
        # mistaken for an absent identity during this safety check.
        try:
            mode = path.stat().st_mode
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(mode):
            raise ValueError('legacy_local_migration_unverifiable')
        return True

    with tempfile.TemporaryDirectory(prefix='tracker-origin-check-') as folder:
        for number, original in enumerate(map(Path, database_paths)):
            if not regular_file(original):
                continue
            copied = Path(folder) / (str(number) + '.db')
            for suffix in ('', '-wal', '-shm', '-journal'):
                item = Path(str(original) + suffix)
                if regular_file(item):
                    shutil.copyfile(item, Path(str(copied) + suffix))
            uri = copied.resolve().as_uri() + '?mode=ro'
            try:
                with closing(sqlite3.connect(uri, uri=True)) as db:
                    if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise ValueError('legacy_local_migration_unverifiable')
                    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='online_leaderboard'").fetchone():
                        continue
                    columns = {row[1] for row in db.execute('PRAGMA table_info(online_leaderboard)')}
                    candidates = [name for name in ('server_url', 'server_consent_url', 'uuid', 'token') if name in columns]
                    if not candidates:
                        continue
                    for row in db.execute('SELECT ' + ','.join(candidates) + ' FROM online_leaderboard'):
                        values = dict(zip(candidates, row))
                        server = values.get('server_url')
                        consent_server = values.get('server_consent_url')
                        ident, token = values.get('uuid'), values.get('token')
                        if any(value and not isinstance(value, str) for value in (server, consent_server)):
                            return True
                        has_identity = bool(ident or token)
                        if has_identity:
                            # The identity's binding is authoritative, not a
                            # later consent click aimed at another server.
                            public_bound = (isinstance(ident, str) and bool(ident.strip()) and
                                            isinstance(token, (str, bytes)) and bool(token) and
                                            server == local_test.DEFAULT_URL)
                            if not public_bound:
                                return True
                        elif ((server and local_test.is_loopback_origin(server)) or
                              (consent_server and local_test.is_loopback_origin(consent_server))):
                            return True
            except sqlite3.Error as exc:
                raise ValueError('legacy_local_migration_unverifiable') from exc
    return False
