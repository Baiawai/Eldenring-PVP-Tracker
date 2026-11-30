"""Prepare a separate development copy; never launch or change the source tracker."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
FOLDER = 'Elden Ring PvP Tracker'
DATABASES = ('database_user.db', 'database_capture.db', 'database_multi.db',
             'database_setting.db', 'usage_metrics.db')
GENERATED_IMAGES = {'steam.jpg', 'template_notif.jpg', 'start_.jpg', 'finish_.jpg',
                    'user.jpg', 'user_panel.jpg'}


@contextmanager
def _db(path):
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            yield connection


def _tracker_listening():
    with socket.socket() as sock:
        sock.settimeout(.5)
        return sock.connect_ex(('127.0.0.1', 5000)) == 0


def _no_links(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Un chemin contient un lien ou une jonction.')


def _copy_tree(source, destination, *, project=False):
    _no_links(source)
    destination.mkdir()
    for path in source.iterdir():
        _no_links(path)
        if path.is_dir():
            if project and path.name in ('__pycache__', '.git'):
                continue
            _copy_tree(path, destination / path.name, project=project)
        elif path.is_file():
            name = path.name.lower()
            if project and (name.endswith(('.pyc', '.pyo', '.db', '.log')) or name in GENERATED_IMAGES
                            or (name.startswith('simple_') and name.endswith('.jpg'))
                            or name.startswith('_private_')):
                continue
            shutil.copy2(path, destination / path.name)
        else:
            raise ValueError('Fichier non pris en charge dans la copie.')


def _snapshot_db(source, destination, scratch):
    # Work on a raw copy of the main file and its WAL/SHM: opening the real
    # SQLite database could otherwise create or modify its shared-memory file.
    for suffix in ('', '-wal', '-shm', '-journal'):
        item = Path(str(source) + suffix)
        if item.exists():
            _no_links(item)
            shutil.copy2(item, scratch / (source.name + suffix))
    raw = scratch / source.name
    with _db(raw) as src, _db(destination) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('La vérification SQLite a échoué.')


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _quoted_identifier(name):
    return '"' + name.replace('"', '""') + '"'


def _remove_scoped_network_state(db):
    """Discard origin-bound state only after proving no scoped match is active."""
    from application.leaderboard_namespaces import NETWORK_TABLES, SCOPED_MATCH_TABLES

    tables = _tables(db)
    scoped = []
    for name in tables:
        if not name.startswith('dev_'):
            continue
        logical = next((logical for logical in NETWORK_TABLES | SCOPED_MATCH_TABLES
                        if name.endswith('_' + logical)), None)
        if logical is None:
            continue
        if not re.fullmatch(r'dev_[a-f0-9]{64}_' + re.escape(logical), name):
            raise ValueError('État réseau local ambigu ; récupération nécessaire avant la copie.')
        scoped.append(name)
    scoped.sort()
    for name in scoped:
        active_column = next((column for suffix, column in (
            ('_tracker_character_match_state', 'active_character_id'),
            ('_leaderboard_event_state', 'active_match'),
        ) if name.endswith(suffix)), None)
        if active_column:
            quoted = _quoted_identifier(name)
            columns = {row[1] for row in db.execute('PRAGMA table_info(' + quoted + ')')}
            if active_column not in columns:
                raise ValueError('État de combat local illisible ; récupération nécessaire avant la copie.')
            if db.execute('SELECT 1 FROM ' + quoted + ' WHERE ' + active_column + ' IS NOT NULL LIMIT 1').fetchone():
                raise ValueError('Un combat local est actif ; terminez-le dans son contexte avant la copie.')
    for name in scoped:
        db.execute('DROP TABLE ' + _quoted_identifier(name))
    if 'leaderboard_namespace_registry' in tables:
        db.execute('DROP TABLE leaderboard_namespace_registry')


def _clean_other_database(db_path):
    with _db(db_path) as db:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('BEGIN IMMEDIATE')
        _remove_scoped_network_state(db)
    with _db(db_path) as db:
        db.execute('VACUUM')


def _clean_user(db_path):
    # Import after APPDATA is redirected: encryption keys are resolved lazily.
    from application import leaderboard_characters
    with _db(db_path) as db:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('BEGIN IMMEDIATE')
        tables = _tables(db)
        if 'leaderboard_event_state' in tables:
            cols = {row[1] for row in db.execute('PRAGMA table_info(leaderboard_event_state)')}
            if 'active_match' in cols and db.execute('SELECT 1 FROM leaderboard_event_state WHERE active_match IS NOT NULL LIMIT 1').fetchone():
                raise ValueError('Un combat actif figure dans la copie ; terminez-le avant de préparer le test.')
        if 'tracker_character_match_state' in tables:
            cols = {row[1] for row in db.execute('PRAGMA table_info(tracker_character_match_state)')}
            if 'active_character_id' in cols and db.execute('SELECT 1 FROM tracker_character_match_state WHERE active_character_id IS NOT NULL LIMIT 1').fetchone():
                raise ValueError('Un combat reste à récupérer ; laissez le tracker normal le traiter avant de préparer le test.')
        _remove_scoped_network_state(db)
        leaderboard_characters.clear_after_remote_deletion(db)
        for table in ('leaderboard_event_state', 'leaderboard_character_consent',
                      'leaderboard_character_withdrawn_events', 'leaderboard_character_submitted_matches',
                      'character_rich_upload_state', 'character_rich_consent'):
            if table in tables:
                db.execute('DELETE FROM ' + table)
        db.execute('CREATE TABLE IF NOT EXISTS leaderboard_character_consent_migration '
                   '(id INTEGER PRIMARY KEY CHECK(id=1), legacy_character_id TEXT, '
                   'prior_global INTEGER NOT NULL CHECK(prior_global IN (0,1)), '
                   'applied INTEGER NOT NULL DEFAULT 0 CHECK(applied IN (0,1)))')
        db.execute('DELETE FROM leaderboard_character_consent_migration')
        db.execute('INSERT INTO leaderboard_character_consent_migration (id,legacy_character_id,prior_global,applied) VALUES (1,NULL,0,0)')
    with _db(db_path) as db:
        db.execute('VACUUM')


def _clean_settings(db_path):
    with _db(db_path) as db:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('BEGIN IMMEDIATE')
        _remove_scoped_network_state(db)
        tables = _tables(db)
        for table in ('online_leaderboard', 'online_leaderboard_archived_identities'):
            if table in tables:
                db.execute('DELETE FROM ' + table)
        if 'table_setting' in tables:
            columns = {row[1] for row in db.execute('PRAGMA table_info(table_setting)')}
            if 'autoStart' in columns:
                db.execute('UPDATE table_setting SET autoStart=0')
    with _db(db_path) as db:
        db.execute('VACUUM')


def _history_high_water(db_path):
    with _db(db_path) as db:
        tables = _tables(db)
        highest = 0
        for table, column in (('detection_history', 'id'), ('history_archive_events', 'original_id'),
                              ('detection_history_sequence', 'last_id')):
            if table in tables:
                highest = max(highest, int(db.execute('SELECT COALESCE(MAX(' + column + '),0) FROM ' + table).fetchone()[0]))
        return highest


def prepare(source, destination, project=PROJECT):
    source, destination, project = map(lambda p: Path(os.path.abspath(p)), (source, destination, project))
    for path in (source, destination, project):
        _no_links(path)
    if not source.is_dir() or not project.is_dir():
        raise ValueError('Dossier de données ou projet introuvable.')
    if destination.exists() or destination.is_relative_to(source) or destination.is_relative_to(project) or source.is_relative_to(destination) or project.is_relative_to(destination):
        raise ValueError('La destination doit être nouvelle et distincte des dossiers source.')
    if _tracker_listening():
        raise ValueError('Fermez normalement le tracker après la fin du combat avant de préparer la copie.')
    for name in DATABASES[:4]:
        if not (source / name).is_file():
            raise ValueError('Une base du tracker est absente ; vérifiez le dossier source.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.tracker-test-', dir=destination.parent) as temporary:
        stage = Path(temporary)
        data = stage / 'appdata' / FOLDER
        data.mkdir(parents=True)
        scratch = stage / 'raw'
        scratch.mkdir()
        for name in DATABASES:
            if (source / name).is_file():
                _snapshot_db(source / name, data / name, scratch)
        for name in ('data-key.dpapi', 'initialization-status.json'):
            if (source / name).exists():
                _no_links(source / name)
                shutil.copy2(source / name, data / name)
        if (source / 'data-migration-incomplete').exists():
            raise ValueError('La migration des données source est incomplète.')
        if (source / 'game_save_snapshots').is_dir():
            _copy_tree(source / 'game_save_snapshots', data / 'game_save_snapshots')
        if _tracker_listening():
            raise ValueError('Le tracker a démarré pendant la copie ; recommencez après sa fermeture.')
        previous = os.environ.get('APPDATA')
        try:
            os.environ['APPDATA'] = str(stage / 'appdata')
            if (data / 'data-key.dpapi').is_file():
                from application.data_protection import active_data_key
                if not active_data_key():
                    raise ValueError('La clé de données de la copie est inaccessible.')
            _clean_settings(data / 'database_setting.db')
            _clean_user(data / 'database_user.db')
            for name in ('database_capture.db', 'database_multi.db', 'usage_metrics.db'):
                if (data / name).is_file():
                    _clean_other_database(data / name)
        finally:
            if previous is None:
                os.environ.pop('APPDATA', None)
            else:
                os.environ['APPDATA'] = previous
        (data / 'local-test-steam-min-id.txt').write_text(str(_history_high_water(data / 'database_capture.db')), encoding='ascii')
        (data / 'leaderboard-config.json').write_text(json.dumps({'environment': 'local', 'urls': {'local': 'http://127.0.0.1:8000'}}), encoding='utf-8')
        copy = stage / 'project'
        copy.mkdir()
        for name in ('application', 'static', 'templates'):
            _copy_tree(project / name, copy / name, project=True)
        for name in ('ELDENRING_Tracker.py', 'baia.ico'):
            _no_links(project / name)
            shutil.copy2(project / name, copy / name)
        tesseract = project / 'build' / 'tesseract-5.5.4'
        if tesseract.is_dir():
            (copy / 'build').mkdir()
            _copy_tree(tesseract, copy / 'build' / 'tesseract-5.5.4', project=True)
        (data / 'local-test-isolated.marker').write_text('isolated local test\n', encoding='ascii')
        python = project / '.venv' / 'Scripts' / 'python.exe'
        if not python.is_file():
            raise ValueError('Python du projet introuvable dans .venv.')
        # The launcher never closes an existing tracker or starts one during preparation.
        launcher = '@echo off\r\nsetlocal\r\nchcp 65001 >nul\r\nset "ELDEN_TRACKER_GAME_SAVE_SOURCE=%APPDATA%\\EldenRing"\r\nset "APPDATA=%~dp0appdata"\r\nset "ELDEN_TRACKER_LOCAL_TEST=1"\r\ncd /d "%~dp0project"\r\n"' + str(python) + '" "ELDENRING_Tracker.py"\r\nif errorlevel 1 pause\r\nendlocal\r\n'
        (stage / 'Lancer le test local.bat').write_text(launcher, encoding='utf-8')
        (stage / 'LISEZ-MOI.txt').write_text('Ce dossier contient une copie privée de vos données. Fermez le tracker normal après le combat avant de lancer le test. Le classement local demande un nouvel accord et une connexion Steam vérifiée. Les anciennes rencontres ne sont pas envoyées. Le test lit la sauvegarde du jeu en lecture seule et en crée une copie séparée. Les modifications du test ne sont pas reportées dans vos données normales.\n', encoding='utf-8')
        shutil.rmtree(scratch)
        if _tracker_listening():
            raise ValueError('Le tracker a démarré pendant la copie ; recommencez après sa fermeture.')
        # Rename the owned directory only; never replace an existing destination.
        os.rename(stage, destination)


def main():
    parser = argparse.ArgumentParser(description='Préparer une copie isolée sans lancer le tracker.')
    parser.add_argument('--source', type=Path, default=Path(os.environ['APPDATA']) / FOLDER)
    parser.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.source, args.destination)
    print('Copie de test préparée :', args.destination)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('Préparation interrompue :', exc, file=sys.stderr)
        sys.exit(1)
