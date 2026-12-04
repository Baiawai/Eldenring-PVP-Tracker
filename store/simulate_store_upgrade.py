"""Simulate a Store upgrade with synthetic data and a verified installed baseline.

This does not execute the installed application or install a package. It reads
selected schema declarations from its PyInstaller archive, creates fresh data
under a temporary APPDATA and exercises the current source against those data.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def verified_store_baseline(executable):
    """Accept only the executable belonging to this user's installed Store app."""
    query = ("Get-AppxPackage -Name 'Baiawai.EldenRingPvPTracker' | "
             "ForEach-Object { [PSCustomObject]@{ Name=$_.Name; Version=$_.Version.ToString(); "
             "InstallLocation=$_.InstallLocation; SignatureKind=$_.SignatureKind.ToString(); "
             "IsDevelopmentMode=$_.IsDevelopmentMode } } | ConvertTo-Json -Compress")
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', query],
                            capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=20, check=True)
    package = json.loads(result.stdout.lstrip('\ufeff'))
    if not isinstance(package, dict) or package.get('Name') != 'Baiawai.EldenRingPvPTracker':
        raise ValueError('Installed Store package not uniquely identified')
    if (package.get('SignatureKind') != 'Store' or package.get('IsDevelopmentMode') is not False
            or package.get('Version') != '1.0.11.0'):
        raise ValueError('Expected a Store-signed 1.0.11.0 baseline')
    expected = (Path(package['InstallLocation']) / 'EldenRingTracker.exe').resolve(strict=True)
    if Path(executable).resolve(strict=True) != expected:
        raise ValueError('Executable does not match the installed Store package')
    return expected


def code_function(archive, module, function):
    code = archive.extract(module)
    found = [item for item in code.co_consts if getattr(item, 'co_name', None) == function]
    if len(found) != 1:
        raise ValueError('Baseline function unavailable: ' + module + '.' + function)
    return found[0]


def sql(function, table):
    prefix = 'CREATE TABLE IF NOT EXISTS ' + table + ' '
    matches = [item for item in function.co_consts if isinstance(item, str) and item.startswith(prefix)]
    if len(matches) != 1 or ';' in matches[0]:
        raise ValueError('Unsupported baseline table definition: ' + table)
    return matches[0]


def create_baseline(executable, folder):
    """Create fixtures from observed old schema declarations, never old code."""
    from cryptography.fernet import Fernet
    from PIL import Image
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(executable)).open_embedded_archive('PYZ.pyz')
    init = code_function(archive, 'application.init', 'create_tables')
    history = code_function(archive, 'application.detection_history', '_connect')
    archives = code_function(archive, 'application.history_archives', '_schema')
    events = code_function(archive, 'application.leaderboard_events', '_schema')
    online = code_function(archive, 'application.online_leaderboard', '_db')
    paths = {name: folder / ('database_' + name + '.db') for name in ('user', 'capture', 'multi', 'setting')}
    tables = {'user': ('tabel_user',), 'capture': ('tabel_captures', 'capture_steam_names'),
              'multi': ('table_multi',), 'setting': ('table_setting',)}
    for name, names in tables.items():
        with closing(sqlite3.connect(paths[name])) as db, db:
            for table in names:
                db.execute(sql(init, table))

    # The old client constructs mode_stats dynamically from its own FIELDS.
    mode_module = archive.extract('application.mode_stats')
    expected_fields = ('victory', 'defeat', 'egality', 'combats', 'noResult', 'fight_exit',
                       'abandon', 'maxVictory', 'maxDefeat', 'ratioTime', 'score',
                       'connexionError', 'gameExit', 'ratio')
    if expected_fields not in mode_module.co_consts:
        raise ValueError('Unsupported baseline mode statistics fields')
    key = Fernet(base64.urlsafe_b64encode(('_Elden_ring_Pvp_' * 2).encode()))
    enc = lambda value: key.encrypt(str(value).encode('utf-8'))
    image = io.BytesIO()
    Image.new('RGB', (2, 2), (31, 83, 127)).save(image, format='JPEG')
    avatar = base64.b64encode(image.getvalue()).decode('ascii')
    fake_installation = str(uuid.uuid4())
    fake_token = b'synthetic-not-a-credential'
    with closing(sqlite3.connect(paths['user'])) as db, db:
        db.execute('CREATE TABLE mode_stats (mode TEXT PRIMARY KEY, ' +
                   ', '.join(name + ' REAL NOT NULL DEFAULT 0' for name in expected_fields) + ')')
        db.execute(sql(events, 'leaderboard_event_outbox'))
        db.execute(sql(events, 'leaderboard_event_state'))
        values = {'name':'Fictif', 'userLevel':'niveau: 50', 'base64':avatar, 'victory':'3', 'defeat':'1',
                  'egality':'0', 'combats':'4', 'noResult':'0', 'fight_exit':'0', 'abandon':'0',
                  'maxVictory':'2', 'maxDefeat':'1', 'ratioTime':'0', 'score':'0',
                  'connexionError':'0', 'gameExit':'0', 'ratio':'75'}
        names = ','.join(values)
        db.execute('INSERT INTO tabel_user(id,' + names + ') VALUES(1,' + ','.join('?' for _ in values) + ')',
                   tuple(enc(value) for value in values.values()))
        db.execute("INSERT INTO mode_stats(mode,victory,defeat,combats) VALUES('Invasion',2,1,3)")
        db.execute("INSERT INTO leaderboard_event_outbox VALUES(?,?,'Arena','victory','2026-01-01T00:00:00Z')",
                   (str(uuid.uuid4()), str(uuid.uuid4())))
    with closing(sqlite3.connect(paths['setting'])) as db, db:
        db.execute(sql(online, 'online_leaderboard'))
        expected_columns = ('delete_pending', 'server_url', 'language_permission', 'steam_permission',
                            'steam_remove_pending', 'language_remove_pending', 'steam_login_cancel_pending',
                            'rotation_token', 'recovery_payload', 'previous_token', 'event_permission',
                            'server_transition_nonce', 'server_consent_url', 'legacy_unbound_guard')
        schema = next((v for v in online.co_consts if isinstance(v, tuple) and len(v) == len(expected_columns)
                       and all(isinstance(pair, tuple) and len(pair) == 2 for pair in v)
                       and tuple(pair[0] for pair in v) == expected_columns), None)
        if schema is None or any(kind not in ('INTEGER NOT NULL DEFAULT 0', 'TEXT', 'BLOB') for _, kind in schema):
            raise ValueError('Unsupported baseline consent settings')
        for name, kind in schema:
            db.execute('ALTER TABLE online_leaderboard ADD COLUMN ' + name + ' ' + kind)
        db.execute("INSERT INTO online_leaderboard(id,enabled,uuid,token,server_url,event_permission) VALUES(1,1,?,?,?,1)",
                   (fake_installation, fake_token, 'https://example.invalid'))
    with closing(sqlite3.connect(paths['capture'])) as db, db:
        db.execute(sql(history, 'detection_history'))
        for column in ('metadata BLOB', "kind TEXT NOT NULL DEFAULT 'detection'"):
            statement = 'ALTER TABLE detection_history ADD COLUMN ' + column
            if statement not in history.co_consts:
                raise ValueError('Unsupported baseline history schema')
            db.execute(statement)
        db.execute(sql(history, 'detection_history_sequence'))
        db.execute(sql(archives, 'history_archives'))
        db.execute(sql(archives, 'history_archive_events'))
        db.execute('INSERT INTO tabel_captures VALUES(1,?,?,?,?,?,?,?,?)',
                   tuple(enc(v) for v in ('Combat fictif', 'True', 'False', 'False', '12:00:00', '2026-01-01', 'Arena', 'fake-image')))
        metadata = enc(json.dumps({'id':'76561197960265729', 'name':'Joueur fictif'}))
        db.execute("INSERT INTO detection_history VALUES(1,'2026-01-01 12:00:00','Arena',?,?,?)",
                   (enc('Événement fictif'), None, 'detection'))
        db.execute("INSERT INTO detection_history VALUES(2,'2026-01-01 12:01:00','Arena',?,?,?)",
                   (enc('Rencontre fictive'), metadata, 'steam_encounter'))
        db.execute("INSERT INTO detection_history VALUES(4,'2026-01-01 12:03:00','Arena',?,?,?)",
                   (enc('Collision active fictive'), None, 'detection'))
        db.execute('INSERT INTO detection_history_sequence VALUES(1,4)')
        db.execute("INSERT INTO history_archives VALUES(1,'2026-01-01 12:02:00',2,2)")
        db.execute("INSERT INTO history_archive_events VALUES(1,3,'2026-01-01 12:02:00','Arena',?,'detection',NULL)",
                   (enc('Archive fictive'),))
        db.execute("INSERT INTO history_archive_events VALUES(1,4,'2026-01-01 12:03:00','Arena',?,'detection',NULL)",
                   (enc('Collision archive fictive'),))
    return paths, fake_installation, fake_token, avatar


def simulate(executable):
    from application.elden_save_reader import CharacterSummary, SaveSummary
    from application.elden_save_snapshot import Snapshot, SnapshotError

    with tempfile.TemporaryDirectory(prefix='tracker-store-upgrade-') as tmp:
        base = Path(tmp).resolve()
        appdata, local, images = base / 'roaming', base / 'local', base / 'images'
        data = appdata / 'Elden Ring PvP Tracker'
        for folder in (data, local, images):
            folder.mkdir(parents=True)
        paths, installation, token, avatar = create_baseline(executable, data)
        with closing(sqlite3.connect(paths['user'])) as db:
            old_profile = db.execute('SELECT name,userLevel,base64,victory FROM tabel_user').fetchone()
            old_outbox = db.execute('SELECT * FROM leaderboard_event_outbox').fetchall()
        with closing(sqlite3.connect(paths['capture'])) as db:
            old_capture = db.execute('SELECT * FROM tabel_captures').fetchall()
            old_events = db.execute('SELECT id,recorded_at,mode,message,metadata,kind FROM detection_history ORDER BY id').fetchall()
            old_archive = db.execute('SELECT archive_id,original_id,recorded_at,mode,message,kind,metadata FROM history_archive_events').fetchall()
        env = {'APPDATA':str(appdata), 'LOCALAPPDATA':str(local), 'ELDEN_TRACKER_OFFLINE':'1',
               'ELDEN_TRACKER_LOCAL_TEST':'0'}
        def blocked(*_args, **_kwargs):
            raise RuntimeError('Network access is forbidden during this simulation')
        with patch.dict(os.environ, env), patch.object(socket.socket, 'connect', blocked), \
                patch.object(socket.socket, 'connect_ex', blocked), \
                patch.object(socket.socket, 'sendto', blocked), patch.object(socket, 'getaddrinfo', blocked):
            from flask import Flask
            import __main__
            __main__.app = Flask('synthetic-store-upgrade')
            from application import runtime_paths
            runtime_paths.image_dir = lambda: images
            # Import triggers the current startup schema migration on fake files.
            from application import init, capture_ownership, character_recovery, detection_history
            from application import character_profiles, character_stats, leaderboard_characters, steam_observation_export, steam_observation_sync
            from application.character_service import CharacterService
            from application.secur import decrypt_value

            for name in paths:
                if Path(getattr(init, 'database_' + name)).resolve() != paths[name].resolve():
                    raise RuntimeError('Synthetic data isolation check failed')
            save = base / 'snapshot'
            save.mkdir()
            (save / 'ER0000.sl2').write_bytes(b'synthetic save; parser replaced by a fixture')
            account = '76561197960265729'
            class SaveFixture:
                def accounts(self): return [account]
                def snapshot(self, _account=None): return Snapshot(account, save, 'synthetic')
                def _has_link_component(self, path): return path.is_symlink()
            SaveFixture.SnapshotError = SnapshotError
            tracking = SimpleNamespace(monitor_lock=threading.Lock(), run_monitor=False, fight=False)
            ranking = SimpleNamespace(_CHARACTER_SELECTION_LOCK=threading.Lock(), _START_LOCK=threading.Lock(),
                                      _LOCK=threading.RLock(), _RUNNING=False, _RECOVERY_GRANT=None,
                                      _database=lambda: paths['setting'])
            summary = SaveSummary(int(account), (CharacterSummary(0, 'Fictif', 50, 'samurai', 100),))
            service = CharacterService(paths['user'], tracking, ranking, snapshot_module=SaveFixture(), parse=lambda _: summary)
            with patch.object(character_recovery, 'startup_error', return_value=None):
                status = service.refresh()
                if status['state'] != 'ready' or not status['selected']:
                    raise RuntimeError('Synthetic legacy profile could not be associated: ' + str(status.get('state')))
                character = status['selected']['id']
                with closing(sqlite3.connect(paths['user'])) as profile_db:
                    if character_profiles.avatar_for(profile_db, character) != avatar:
                        raise RuntimeError('Synthetic legacy avatar was not retained')
                if service.refresh()['selected']['id'] != character:
                    raise RuntimeError('Repeated migration changed the character')
            capture_ownership.migrate_legacy(str(paths['capture']), str(paths['user']))
            if capture_ownership.migrate_legacy(str(paths['capture']), str(paths['user'])):
                raise RuntimeError('Capture migration was not idempotent')
            with closing(detection_history._connect()):
                pass
            def require(condition, message):
                if not condition:
                    raise RuntimeError(message)
            with closing(sqlite3.connect(paths['user'])) as db:
                arena = character_stats.snapshot(db, character)['Arena']
                invasion = character_stats.snapshot(db, character)['Invasion']
                require((arena['victory'], arena['defeat'], arena['combats']) == (3, 1, 4), 'Arena totals changed')
                require((invasion['victory'], invasion['defeat'], invasion['combats']) == (2, 1, 3), 'Invasion totals changed')
                require(db.execute('SELECT * FROM leaderboard_event_outbox').fetchall() == old_outbox, 'Pending event changed')
                require(db.execute('SELECT name,userLevel,base64,victory FROM tabel_user').fetchone() == old_profile, 'Legacy profile changed')
                require(character_profiles.verified_legacy_character(paths['user'], summary) == character, 'Legacy association changed')
                require(leaderboard_characters.state(db)['phase'] == 'pending', 'Legacy protocol state changed')
            with closing(sqlite3.connect(paths['capture'])) as db:
                require(db.execute('SELECT capture_id,character_id FROM capture_character_owner').fetchall() == [(1, character)], 'Capture owner changed')
                require(db.execute('SELECT * FROM tabel_captures').fetchall() == old_capture, 'Legacy capture changed')
                require(db.execute('SELECT id,recorded_at,mode,message,metadata,kind FROM detection_history ORDER BY id').fetchall() == old_events, 'History or Steam encounter changed')
                require(db.execute('SELECT archive_id,original_id,recorded_at,mode,message,kind,metadata FROM history_archive_events').fetchall() == old_archive, 'Archive changed')
                require(db.execute('SELECT id,character_id,legacy_candidate FROM detection_history ORDER BY id').fetchall() == [(1, character, 0), (2, character, 0), (4, None, 2)], 'History ownership or collision quarantine changed')
                require(db.execute('SELECT original_id,character_id,legacy_candidate FROM history_archive_events ORDER BY original_id').fetchall() == [(3, character, 0), (4, None, 2)], 'Archive ownership or collision quarantine changed')
                observations, _, _ = steam_observation_export.page(db, decrypt=decrypt_value, include_outcomes=True,
                    allow_observation=lambda metadata, owner, event_id: steam_observation_sync._allow_observation(
                        metadata, owner, event_id, historical_through=None, legacy=character, permitted={character}))
                require(len(observations) == 1 and observations[0]['event_id'] == 2, 'Legacy Steam encounter could not be read by the export module')
            with closing(sqlite3.connect(paths['setting'])) as db:
                require(db.execute('SELECT enabled,uuid,token,event_permission FROM online_leaderboard WHERE id=1').fetchone() == (1, installation, token, 1), 'Consent or installation changed')
            print('Version de départ : application installée 1.0.11.0 signée Store ; schémas lus sans exécuter le programme.')
            print('OK : profil et avatar fictifs, statistiques d’arène et d’invasion, enregistrement de capture, rencontre Steam, historique, archive, consentement et événement en attente conservés.')
            print('OK : migration répétée sans doublon ; événements ambigus conservés sans attribution.')
            print('OK : ancienne rencontre Steam lisible par le module d’export, sans aucune requête envoyée.')
            print('Les anciennes rencontres ne sont pas publiées sans nouvel accord et nouvelle observation.')
            print('Limites : code source actuel seulement ; installation MSIX, mise à jour Store, vraie sauvegarde, données protégées par DPAPI et serveur réel non testés.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-exe', required=True, type=Path, help='EldenRingTracker.exe in the installed Store package')
    args = parser.parse_args()
    try:
        simulate(verified_store_baseline(args.baseline_exe))
    except (AssertionError, ImportError, KeyError, OSError, TypeError, ValueError, RuntimeError,
            subprocess.SubprocessError, sqlite3.Error) as error:
        raise SystemExit('Simulation failed: ' + (str(error) or type(error).__name__)) from error


if __name__ == '__main__':
    main()
