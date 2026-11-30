"""Exercise the real tracker synchronization against a disposable Laravel site.

All data and credentials belong to this private rehearsal. Steam verification
is a database fixture, not a real OpenID login. No production server is used.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--website', required=True, type=Path)
    parser.add_argument('--php', type=Path, default=Path('C:/php/php.exe'))
    args = parser.parse_args()
    workspace, website = args.workspace.resolve(), args.website.resolve()
    run = workspace / 'private/http-rehearsal'
    count = 1
    while run.exists():
        count += 1
        run = workspace / 'private' / ('http-rehearsal-' + str(count))
    run.mkdir()
    for part in ('storage/framework/cache/data', 'storage/framework/views', 'storage/framework/sessions',
                 'storage/logs', 'cache', 'local', 'images'):
        (run / part).mkdir(parents=True, exist_ok=True)
    # The latest successful exact migration remains immutable during API tests.
    candidates = [p for p in (workspace / 'private').glob('case-exact*') if (p / 'migration-complete.json').is_file()]
    if not candidates:
        raise RuntimeError('Run a successful exact migration first')
    migrated = max(candidates, key=lambda p: p.stat().st_mtime_ns)
    shutil.copytree(migrated / 'roaming', run / 'roaming')
    data = run / 'roaming/Elden Ring PvP Tracker'
    database = run / 'site.sqlite'
    database.touch()
    with socket.socket() as reserved:
        reserved.bind(('127.0.0.1', 0))
        port = reserved.getsockname()[1]
    origin = 'http://127.0.0.1:' + str(port)
    environment = dict(os.environ, APP_ENV='testing', APP_URL=origin,
                       APP_KEY='base64:' + base64.b64encode(os.urandom(32)).decode(),
                       DB_CONNECTION='sqlite', DB_DATABASE=str(database), DB_URL='',
                       CACHE_STORE='file', SESSION_DRIVER='file', QUEUE_CONNECTION='sync',
                       MAIL_MAILER='array', LARAVEL_STORAGE_PATH=str(run / 'storage'))
    for key, name in [('APP_CONFIG_CACHE', 'config'), ('APP_SERVICES_CACHE', 'services'),
                      ('APP_PACKAGES_CACHE', 'packages'), ('APP_ROUTES_CACHE', 'routes'), ('APP_EVENTS_CACHE', 'events')]:
        environment[key] = str(run / 'cache' / (name + '.php'))
    # Use the real application and its middleware, with an empty environment
    # file and isolated storage. Outbound service HTTP is explicitly refused.
    bootstrap = '''<?php
require getenv('REHEARSAL_SITE').'/vendor/autoload.php';
$app = require getenv('REHEARSAL_SITE').'/bootstrap/app.php';
$app->addAbsoluteCachePathPrefix(substr(getenv('APP_CONFIG_CACHE'), 0, 2));
$app->useEnvironmentPath(__DIR__);
$app->loadEnvironmentFrom('no-live-environment.env');
$app->booted(function () { Illuminate\\Support\\Facades\\Http::preventStrayRequests(); });
if (PHP_SAPI === 'cli') {
    exit($app->handleCommand(new Symfony\\Component\\Console\\Input\\ArgvInput));
}
$app->handleRequest(Illuminate\\Http\\Request::capture());
'''
    (run / 'bootstrap.php').write_text(bootstrap, encoding='utf-8')
    environment['REHEARSAL_SITE'] = str(website)
    schema_copy = workspace / 'private/http-empty-schema.sqlite'
    if schema_copy.exists():
        shutil.copy2(schema_copy, database)
    else:
        with (run / 'migrate.log').open('w', encoding='utf-8') as log:
            subprocess.run([str(args.php), str(run / 'bootstrap.php'), 'migrate', '--force', '--no-interaction'],
                           cwd=website, env=environment, stdout=log, stderr=subprocess.STDOUT, check=True)
        with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(schema_copy)) as target:
            source.backup(target)
    log = (run / 'http.log').open('w', encoding='utf-8')
    server = subprocess.Popen([str(args.php), '-S', '127.0.0.1:' + str(port), str(run / 'bootstrap.php')],
                              cwd=website, env=environment, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        opener = build_opener(ProxyHandler({}))
        for _ in range(60):
            try:
                with opener.open(origin + '/up', timeout=2) as response:
                    assert response.status == 200
                break
            except (OSError, URLError):
                if server.poll() is not None:
                    raise RuntimeError('Isolated PHP server stopped; see private http.log')
                time.sleep(.2)
        else:
            raise RuntimeError('Isolated PHP server did not become ready')
        os.environ.update(APPDATA=str(run / 'roaming'), LOCALAPPDATA=str(run / 'local'),
                          ELDEN_TRACKER_LOCAL_TEST='1')
        os.environ.pop('ELDEN_TRACKER_OFFLINE', None)
        (data / 'leaderboard-config.json').write_text(json.dumps({'environment': 'local', 'urls': {'local': origin}}))
        from application import runtime_paths
        runtime_paths.image_dir = lambda: run / 'images'
        import __main__
        from flask import Flask
        __main__.app = Flask('isolated-http-upgrade')
        from application import init, online_leaderboard as online, character_profiles, character_stats
        from application import character_consent, leaderboard_characters as protocol, leaderboard_characters_sync as sync
        from application import character_recovery, leaderboard_events
        from application.character_service import CharacterService
        from application.elden_save_reader import parse_character_summaries
        from application.elden_save_snapshot import Snapshot, SnapshotError
        if Path(init.database_user).resolve() != (data / 'database_user.db').resolve():
            raise RuntimeError('Tracker database isolation failed')
        transport = online._call
        traces = []
        raw_routes = []
        def call(method, path, payload=None, token=None, root=None, **kwargs):
            if root not in (None, origin) or not path.startswith('remote:'):
                raise RuntimeError('Test transport destination rejected')
            normalized = re.sub(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', '{uuid}', path)
            raw_routes.append((method, path))
            try:
                result = transport(method, path, payload, token, root=origin, **kwargs)
                traces.append({'method': method, 'path': normalized, 'result': 'ok'})
                return result
            except HTTPError as error:
                traces.append({'method': method, 'path': normalized, 'result': error.code})
                raise
        online._call = call
        original_connect = socket.socket.connect
        original_connect_ex = socket.socket.connect_ex
        def guarded_connect(sock, address):
            if address != ('127.0.0.1', port):
                raise RuntimeError('Non-rehearsal network destination refused')
            return original_connect(sock, address)
        def guarded_connect_ex(sock, address):
            if address != ('127.0.0.1', port):
                raise RuntimeError('Non-rehearsal network destination refused')
            return original_connect_ex(sock, address)
        with patch.object(socket.socket, 'connect', guarded_connect), patch.object(socket.socket, 'connect_ex', guarded_connect_ex):
            installation = str(uuid.uuid4())
            registered = call('POST', 'remote:register', {'uuid': installation, 'consent_version': '1'})
            token = registered['token']
            user_path, settings_path = data / 'database_user.db', data / 'database_setting.db'
            with closing(sqlite3.connect(user_path)) as db:
                state = protocol.state(db)
                legacy_id = state['legacy_character_id']
                expected = character_stats.snapshot(db, legacy_id)
            legacy = character_profiles.get_character(user_path, legacy_id)
            # Simulate only the external Steam verification prerequisite.
            # This fixture touches the disposable database, never a live site.
            with closing(sqlite3.connect(database)) as db, db:
                db.execute('UPDATE leaderboard_installations SET verified_steam_id=?,steam_id=? WHERE uuid=?',
                           (legacy['account_id'], legacy['account_id'], installation))
            online._ensure_event_consent(origin, token)
            call('PUT', 'remote:profile', {'name': legacy['name'], 'level': legacy['level'],
                                          'avatar': None, 'event_protocol': 1}, token)
            with closing(online._db()) as db, db:
                encrypted = online.win32crypt.CryptProtectData(token.encode('ascii'), None, None, None, None, 0)
                db.execute('UPDATE online_leaderboard SET enabled=1,uuid=?,token=?,server_url=?,server_consent_url=?,event_permission=1 WHERE id=1',
                           (installation, encrypted, origin, origin))
            with closing(sqlite3.connect(user_path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                character_consent.set_decision(db, legacy_id, True)
            capabilities = call('GET', 'remote:steam_status', token=token)['capabilities']
            throttle_waits = []
            def synchronize(callback=call):
                for attempt in range(4):
                    try:
                        return sync.synchronize(user_path, origin, installation, token, legacy['account_id'], capabilities,
                            call=callback, allowed=lambda: True, ensure_legacy_baseline=online._ensure_baseline,
                            send_legacy_events=online._send_events, character_avatar=online._character_avatar_for_upload,
                            ensure_deferred_baseline=lambda root, auth: online._ensure_baseline(root, auth, baseline_route='remote:deferred_baseline', events_route='remote:deferred_events'),
                            send_deferred_events=lambda root, auth: online._send_events(root, auth, route='remote:deferred_events'))
                    except HTTPError as error:
                        if error.code != 429 or attempt == 3:
                            raise
                        delay = int(error.headers.get('Retry-After', '60'))
                        if not 0 <= delay <= 60:
                            raise
                        error.close()
                        throttle_waits.append(delay)
                        time.sleep(delay + 0.1)
            # A response lost after server adoption must be recoverable.
            dropped = []
            def lose_adoption(method, path, payload=None, token=None, root=None):
                result = call(method, path, payload, token, root)
                if path == 'remote:adopt' and not dropped:
                    dropped.append(True)
                    raise URLError('Synthetic lost adoption acknowledgement')
                return result
            try:
                synchronize(lose_adoption)
            except URLError:
                pass
            assert dropped, 'The legacy adoption path was not exercised'
            assert synchronize()
            assert synchronize()
            with closing(sqlite3.connect(database)) as db:
                ident = db.execute('SELECT id FROM leaderboard_installations WHERE uuid=?', (installation,)).fetchone()[0]
                remote_rows = db.execute('SELECT s.mode,s.stats FROM leaderboard_character_scores s JOIN leaderboard_characters c ON c.id=s.character_id WHERE c.installation_id=? AND c.uuid=?', (ident, legacy_id)).fetchall()
                assert len(remote_rows) == 3
                for mode, raw in remote_rows:
                    remote = json.loads(raw)
                    assert all(remote[key] == value for key, value in expected[mode].items()), mode
                assert db.execute('SELECT COUNT(*) FROM leaderboard_characters WHERE installation_id=?', (ident,)).fetchone()[0] == 1
            saved_file = next((workspace / 'private/save-source').glob('*/ER0000.sl2'))
            saved = parse_character_summaries(saved_file.read_bytes())
            class CopiedSave:
                def accounts(self): return [str(saved.steam_id)]
                def snapshot(self, account=None): return Snapshot(str(saved.steam_id), saved_file.parent, 'private-copy')
                def _has_link_component(self, path): return path.is_symlink()
            CopiedSave.SnapshotError = SnapshotError
            tracking = SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
            ranking = SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                      _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None,
                                      _database=lambda: settings_path)
            service = CharacterService(user_path, tracking, ranking, snapshot_module=CopiedSave())
            with patch.object(character_recovery, 'startup_error', return_value=None):
                status = service.refresh()
                other = next(c for c in saved.characters if c.slot_index != legacy['slot_index'])
                selected = service.select({'account_id': str(saved.steam_id), 'snapshot_token': status['snapshot_token'],
                                           'slot_index': other.slot_index, 'ranking_consent': True})
            second_id = selected['character_id']
            assert second_id != legacy_id
            assert synchronize()
            with closing(sqlite3.connect(user_path)) as db:
                assert all(mode['combats'] == 0 for mode in character_stats.snapshot(db, second_id).values())
                assert character_stats.snapshot(db, legacy_id) == expected
            with closing(sqlite3.connect(database)) as db:
                assert db.execute('SELECT COUNT(*) FROM leaderboard_characters WHERE installation_id=?', (ident,)).fetchone()[0] == 2
                rows = db.execute('SELECT s.stats FROM leaderboard_character_scores s JOIN leaderboard_characters c ON c.id=s.character_id WHERE c.installation_id=? AND c.uuid=?', (ident, second_id)).fetchall()
                assert rows and all(json.loads(row[0])['combats'] == 0 for row in rows)
            # Record a new fight through the actual counters/outbox, then lose
            # the HTTP acknowledgement after the site has accepted its events.
            with closing(sqlite3.connect(user_path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                for delta in ((0, 0, 0, 1, 0, 0, 1, 0, 0), (1, 0, 0, 0, 0, 0, 0, 0, 0)):
                    character_stats.record_delta(db, second_id, 'Arena', delta)
                    leaderboard_events.record_delta(db, 'Arena', delta, settings_path)
            lost_events = []
            def lose_events(method, path, payload=None, token=None, root=None):
                result = call(method, path, payload, token, root)
                if path == 'remote:character_events' and not lost_events:
                    lost_events.append(True)
                    raise URLError('Synthetic lost fight acknowledgement')
                return result
            try:
                synchronize(lose_events)
            except URLError:
                pass
            assert lost_events, 'The new fight was not sent'
            assert synchronize()
            assert synchronize()
            with closing(sqlite3.connect(database)) as db:
                raw = db.execute('SELECT s.stats FROM leaderboard_character_scores s JOIN leaderboard_characters c ON c.id=s.character_id WHERE c.installation_id=? AND c.uuid=? AND s.mode=?', (ident, second_id, 'Arena')).fetchone()[0]
                stats = json.loads(raw)
                assert stats['combats'] == 1 and stats['victory'] == 1
                first = db.execute('SELECT s.mode,s.stats FROM leaderboard_character_scores s JOIN leaderboard_characters c ON c.id=s.character_id WHERE c.installation_id=? AND c.uuid=?', (ident, legacy_id)).fetchall()
                assert all(all(json.loads(raw)[key] == value for key, value in expected[mode].items()) for mode, raw in first)
            # Real API validation rejects unauthenticated reads without changes.
            try:
                call('GET', 'remote:characters')
            except HTTPError as error:
                assert error.code == 401
                error.close()
            else:
                raise AssertionError('Unauthenticated access accepted')
            with closing(sqlite3.connect(user_path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                character_consent.set_decision(db, second_id, False)
            calls_before = len(raw_routes)
            assert synchronize()
            assert ('PUT', 'remote:character/' + second_id) not in raw_routes[calls_before:]
            report = {'passed': True, 'loopback_only': True, 'site_database': 'disposable SQLite',
                      'steam_verification': 'fixture only; no real OpenID login', 'legacy_adoption': True,
                      'lost_adoption_reply_recovered': True, 'repeated_sync_no_duplicates': True,
                      'same_name_second_character_separate': True, 'original_statistics_preserved': True,
                      'new_fight_synchronized_once_after_lost_reply': True,
                      'server_throttle_retry_after_seconds': throttle_waits,
                      'unauthenticated_request_refused': True, 'requests': traces}
            (workspace / 'reports/local-api.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            print('Local HTTP upgrade rehearsal passed:', len(traces), 'requests; 2 separate characters')
    finally:
        server.terminate()
        try: server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        log.close()


if __name__ == '__main__':
    main()
