"""Private data-backed upgrade rehearsal. Originals are only read as files.

The 1.0.11 baseline is a projection into schemas read from the installed signed
Store executable, not a claim that the installed executable or MSIX was run.
Network tests use separately created credentials and a disposable local site.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.version import APP_VERSION

DATABASES = ('database_user.db', 'database_capture.db', 'database_multi.db',
             'database_setting.db', 'usage_metrics.db')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_stable_files(source, destination, names):
    """Accept only an unchanged set of ordinary source files; never open its DB."""
    from application.tools.prepare_local_test import _no_links
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError('Source and destination must be disjoint')
    _no_links(source)
    _no_links(destination)
    destination.mkdir(parents=True, exist_ok=False)
    paths = [source / name for name in names if (source / name).exists()]
    for path in paths:
        _no_links(path)
        if not path.is_file() or path.parent != source:
            raise ValueError('Only ordinary files in the source folder are accepted')
    before = {path.name: digest(path) for path in paths}
    for path in paths:
        shutil.copy2(path, destination / path.name)
    after = {path.name: digest(path) for path in paths}
    if before != after or any(digest(destination / name) != value for name, value in before.items()):
        raise RuntimeError('Source changed during the read-only copy; discard this test copy and retry')
    if {name for name in names if (source / name).exists()} != set(before):
        raise RuntimeError('Source file set changed during copy')
    return before


def snapshot_source(source, saves, workspace):
    workspace = Path(workspace).resolve()
    private = workspace / 'private'
    names = [name + suffix for name in DATABASES for suffix in ('', '-wal', '-shm', '-journal')]
    names += ['data-key.dpapi']
    fingerprints = copy_stable_files(source, private / 'source-raw', names)
    data = private / 'source-snapshot' / 'Elden Ring PvP Tracker'
    data.mkdir(parents=True)
    for name in DATABASES:
        raw = private / 'source-raw' / name
        if not raw.exists():
            continue
        with closing(sqlite3.connect(raw)) as old, closing(sqlite3.connect(data / name)) as new:
            old.backup(new)
            if new.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise RuntimeError('Copied database failed integrity check: ' + name)
    key = private / 'source-raw' / 'data-key.dpapi'
    if key.exists():
        shutil.copy2(key, data / key.name)
    save_fingerprints = {}
    for account in sorted(Path(saves).iterdir()):
        if account.is_dir() and account.name.isdecimal() and (account / 'ER0000.sl2').is_file():
            save_fingerprints[account.name] = copy_stable_files(
                account, private / 'save-source' / account.name, ['ER0000.sl2'])
    # This manifest stays beside private copies and is never a public report.
    manifest = {'source': str(Path(source).resolve()), 'files': fingerprints,
                'save_source': str(Path(saves).resolve()), 'saves': save_fingerprints}
    (private / 'source-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return data


def rows_digest(db, table, columns):
    rows = db.execute('SELECT ' + ','.join('"' + c + '"' for c in columns) +
                      ' FROM "' + table + '" ORDER BY rowid').fetchall()
    payload = repr(rows).encode('utf-8')
    return {'rows': len(rows), 'sha256': hashlib.sha256(payload).hexdigest()}


def seed_baseline(executable, workspace):
    from store.simulate_store_upgrade import verified_store_baseline, create_baseline
    executable = verified_store_baseline(executable)
    workspace = Path(workspace).resolve()
    source = workspace / 'private/source-snapshot/Elden Ring PvP Tracker'
    target = workspace / 'private/baseline-1.0.11/roaming/Elden Ring PvP Tracker'
    target.mkdir(parents=True, exist_ok=False)
    paths, _, _, _ = create_baseline(executable, target)
    tables = {'user': ('tabel_user', 'mode_stats'),
              'capture': ('tabel_captures', 'capture_steam_names', 'detection_history',
                          'detection_history_sequence', 'history_archives', 'history_archive_events'),
              'multi': ('table_multi',), 'setting': ('table_setting',)}
    inventory = {}
    for name, names in tables.items():
        with closing(sqlite3.connect(source / ('database_' + name + '.db'))) as src, \
                closing(sqlite3.connect(paths[name])) as dst, dst:
            for table in names:
                columns = [r[1] for r in dst.execute('PRAGMA table_info("' + table + '")')]
                source_columns = {r[1] for r in src.execute('PRAGMA table_info("' + table + '")')}
                if not columns or not set(columns) <= source_columns:
                    raise RuntimeError('Old schema not supported by copied data: ' + table)
                projection = ','.join('"' + c + '"' for c in columns)
                dst.execute('DELETE FROM "' + table + '"')
                values = src.execute('SELECT ' + projection + ' FROM "' + table + '" ORDER BY rowid').fetchall()
                dst.executemany('INSERT INTO "' + table + '" (' + projection + ') VALUES(' +
                                ','.join('?' for _ in columns) + ')', values)
                before, after = rows_digest(src, table, columns), rows_digest(dst, table, columns)
                if before != after:
                    raise RuntimeError('Legacy projection changed copied data: ' + table)
                inventory[table] = {'database': name, 'columns': columns, **after}
    with closing(sqlite3.connect(paths['user'])) as db, db:
        db.execute('DELETE FROM leaderboard_event_outbox')
        db.execute('DELETE FROM leaderboard_event_state')
    with closing(sqlite3.connect(paths['setting'])) as db, db:
        db.execute('DELETE FROM online_leaderboard')
    if (source / 'data-key.dpapi').exists():
        shutil.copy2(source / 'data-key.dpapi', target / 'data-key.dpapi')
    inventory['baseline'] = {'version': '1.0.11.0', 'signed_store_executable_sha256': digest(executable),
                             'method': 'legacy schema projection of copied 1.0.12 data; no installed executable run',
                             'live_credentials_copied': False}
    (workspace / 'reports/baseline-inventory.json').write_text(json.dumps(inventory, indent=2), encoding='utf-8')
    print('Legacy projection verified:', {table: item['rows'] for table, item in inventory.items() if 'rows' in item})


def migrate_case(workspace, case):
    """Run in a fresh process: all imports and writes follow isolated APPDATA."""
    import socket
    import threading
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import patch
    workspace = Path(workspace).resolve()
    folder = workspace / 'private' / ('case-' + case)
    revision = 1
    while folder.exists():
        revision += 1
        folder = workspace / 'private' / ('case-' + case + '-' + str(revision))
    shutil.copytree(workspace / 'private/baseline-1.0.11', folder)
    data = folder / 'roaming/Elden Ring PvP Tracker'
    (folder / 'images').mkdir()
    (folder / 'local').mkdir()
    os.environ.update(APPDATA=str(folder / 'roaming'), LOCALAPPDATA=str(folder / 'local'),
                      ELDEN_TRACKER_OFFLINE='1', ELDEN_TRACKER_LOCAL_TEST='0')
    from application import runtime_paths
    runtime_paths.image_dir = lambda: folder / 'images'
    def blocked(*args, **kwargs):
        raise RuntimeError('Network forbidden in migration-only rehearsal')
    with patch.object(socket.socket, 'connect', blocked), patch.object(socket.socket, 'connect_ex', blocked), \
            patch.object(socket.socket, 'sendto', blocked), patch.object(socket, 'getaddrinfo', blocked):
        import __main__
        from flask import Flask
        __main__.app = Flask('data-backed-upgrade')
        from application import init, capture_ownership, character_recovery, character_profiles
        from application import character_stats, detection_history, leaderboard_characters
        from application.character_service import CharacterService, CharacterServiceError
        from application.elden_save_reader import parse_character_summaries
        from application.elden_save_snapshot import Snapshot, SnapshotError
        from application.secur import decrypt_value, encrypt_value
        paths = {name: data / ('database_' + name + '.db') for name in ('user', 'capture', 'multi', 'setting')}
        for name, path in paths.items():
            if Path(getattr(init, 'database_' + name)).resolve() != path.resolve():
                raise RuntimeError('Data isolation failed')
        files = list((workspace / 'private/save-source').glob('*/ER0000.sl2'))
        if len(files) != 1:
            raise RuntimeError('Choose the copied Steam save account explicitly')
        saved = parse_character_summaries(files[0].read_bytes())
        with closing(sqlite3.connect(paths['user'])) as db:
            legacy = db.execute('SELECT name,userLevel FROM tabel_user WHERE id=1').fetchone()
            name, level = (decrypt_value(value).decode('utf-8') for value in legacy)
            from application.leaderboard_baseline import _snapshot
            expected_stats = _snapshot(db)
        expected = [c for c in saved.characters if c.name == name and str(c.level) == level]
        if len(expected) != 1:
            raise RuntimeError('Copied baseline does not identify a unique expected character')
        expected = expected[0]
        summary = saved
        if case == 'ambiguous':
            other = next(c for c in saved.characters if c.slot_index != expected.slot_index)
            summary = replace(saved, characters=tuple(replace(c, name=name, level=int(level))
                                                     if c.slot_index == other.slot_index else c for c in saved.characters))
        elif case == 'level-changed':
            summary = replace(saved, characters=tuple(replace(c, level=c.level - 1)
                                                     if c.slot_index == expected.slot_index else c for c in saved.characters))
        elif case == 'renamed':
            summary = replace(saved, characters=tuple(replace(c, name='Rehearsal renamed profile')
                                                     if c.slot_index == expected.slot_index else c for c in saved.characters))
        elif case not in ('exact', 'save-unavailable'):
            raise ValueError('Unknown scenario')
        class CopiedSave:
            def accounts(self):
                return [str(saved.steam_id)]
            def snapshot(self, account=None):
                if case == 'save-unavailable':
                    raise SnapshotError('source_unavailable')
                return Snapshot(str(saved.steam_id), files[0].parent, digest(files[0]))
            def _has_link_component(self, path):
                return path.is_symlink()
        CopiedSave.SnapshotError = SnapshotError
        tracking = SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
        ranking = SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                  _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None,
                                  _database=lambda: paths['setting'])
        # Only adversarial variants replace the parsed summary; exact uses the
        # real parser against the immutable copy of the user's game save.
        parser = parse_character_summaries if case == 'exact' else lambda data: summary
        service = CharacterService(paths['user'], tracking, ranking, snapshot_module=CopiedSave(), parse=parser)
        with patch.object(character_recovery, 'startup_error', return_value=None):
            status = service.refresh()
            selected = status.get('selected')
            if case == 'exact':
                assert status['state'] == 'ready' and selected, status['state']
                assert selected['slot_index'] == expected.slot_index and selected['level'] == expected.level
                assert service.refresh()['selected']['id'] == selected['id']
            else:
                assert not selected, 'An uncertain legacy character was silently selected'
                assert not service.refresh().get('selected')
            capture_ownership.migrate_legacy(str(paths['capture']), str(paths['user']))
            assert not capture_ownership.migrate_legacy(str(paths['capture']), str(paths['user']))
            with closing(detection_history._connect()):
                pass
            inventory = json.loads((workspace / 'reports/baseline-inventory.json').read_text())
            checked = {}
            for table, item in inventory.items():
                if 'columns' not in item:
                    continue
                with closing(sqlite3.connect(paths[item['database']])) as db:
                    current = rows_digest(db, table, item['columns'])
                assert current == {'rows': item['rows'], 'sha256': item['sha256']}, table + ' changed during migration'
                checked[table] = current['rows']
            with closing(sqlite3.connect(paths['user'])) as db:
                if selected:
                    assert character_stats.snapshot(db, selected['id']) == expected_stats
                    old_avatar = decrypt_value(db.execute('SELECT base64 FROM tabel_user WHERE id=1').fetchone()[0]).decode()
                    assert character_profiles.avatar_for(db, selected['id']) == old_avatar
                    assert leaderboard_characters.state(db)['legacy_character_id'] == selected['id']
                else:
                    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracker_character_legacy_stats'").fetchone()
                    assert not exists or db.execute('SELECT COUNT(*) FROM tracker_character_legacy_stats').fetchone()[0] == 0
            with closing(sqlite3.connect(paths['capture'])) as db:
                ownership = dict(db.execute('SELECT COALESCE(character_id,\'unassigned\'),COUNT(*) FROM detection_history GROUP BY character_id'))
                capture_count = db.execute('SELECT COUNT(*) FROM capture_character_owner').fetchone()[0]
                if selected:
                    assert capture_count == checked['tabel_captures']
                    assert ownership == {selected['id']: checked['detection_history']}, 'Legacy events left unassigned'
                    assert db.execute('SELECT COUNT(*) FROM history_archive_events WHERE character_id=?',
                                      (selected['id'],)).fetchone()[0] == checked['history_archive_events']
                else:
                    assert capture_count == 0 and set(ownership) == {'unassigned'}
            result = {'case': case, 'passed': True, 'state': status['state'], 'selected_slot': selected['slot_index'] if selected else None,
                      'selected_level': selected['level'] if selected else None, 'preserved_tables': checked,
                      'attributed_captures': capture_count, 'history_ownership_counts': sorted(ownership.values()),
                      'network_calls': 0, 'idempotent': True}
            (workspace / 'reports' / ('migration-' + case + '.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
            (folder / 'migration-complete.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
            print(json.dumps(result))


def frozen_case(workspace, executable):
    """Start only the diagnostic build's no-listener/no-monitor smoke mode."""
    workspace, executable = Path(workspace).resolve(), Path(executable).resolve(strict=True)
    if workspace not in executable.parents or executable.name != 'EldenRingTracker.exe':
        raise ValueError('Use the candidate built inside this private workspace')
    folder = workspace / 'private/frozen-legacy-profile'
    revision = 1
    while folder.exists():
        revision += 1
        folder = workspace / 'private' / ('frozen-legacy-profile-' + str(revision))
    shutil.copytree(workspace / 'private/baseline-1.0.11/roaming', folder / 'roaming')
    (folder / 'local').mkdir()
    environment = dict(os.environ, APPDATA=str(folder / 'roaming'), LOCALAPPDATA=str(folder / 'local'))
    environment.pop('ELDEN_TRACKER_LOCAL_TEST', None)
    result = folder / 'result.json'
    try:
        subprocess.run([str(executable), '--distribution-smoke-test', str(result)], env=environment,
                       timeout=60, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.CalledProcessError as error:
        raise RuntimeError('Use an executable built with -Diagnostic -ExecutableOnly.') from error
    report = json.loads(result.read_text(encoding='utf-8'))
    if report.get('application_version') != APP_VERSION or report.get('status') != 200:
        raise RuntimeError('Diagnostic build version or interface status does not match the current release')
    assert report['interface'] and all(value for value in report.values() if isinstance(value, bool))
    checked = {}
    inventory = json.loads((workspace / 'reports/baseline-inventory.json').read_text(encoding='utf-8'))
    for table, item in inventory.items():
        if 'columns' not in item:
            continue
        database = folder / 'roaming/Elden Ring PvP Tracker' / ('database_' + item['database'] + '.db')
        with closing(sqlite3.connect(database)) as db:
            assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
            assert rows_digest(db, table, item['columns']) == {'rows': item['rows'], 'sha256': item['sha256']}, table
        checked[table] = item['rows']
    report['preserved_tables'] = checked
    (workspace / 'reports/frozen-legacy-startup.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('Frozen candidate started; all ten legacy tables preserved')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['snapshot', 'seed', 'migrate', 'frozen'])
    parser.add_argument('--source-data', type=Path)
    parser.add_argument('--source-saves', type=Path)
    parser.add_argument('--baseline-exe', type=Path)
    parser.add_argument('--candidate-exe', type=Path)
    parser.add_argument('--case', choices=['exact', 'ambiguous', 'level-changed', 'renamed', 'save-unavailable'], default='exact')
    parser.add_argument('--workspace', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'snapshot':
        data = snapshot_source(args.source_data, args.source_saves, args.workspace)
        print('Read-only snapshot verified:', data)
    elif args.command == 'seed':
        seed_baseline(args.baseline_exe, args.workspace)
    elif args.command == 'frozen':
        frozen_case(args.workspace, args.candidate_exe)
    else:
        migrate_case(args.workspace, args.case)


if __name__ == '__main__':
    main()
