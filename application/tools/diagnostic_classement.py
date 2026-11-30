"""Diagnostic local du classement, sans modifier les bases ni envoyer de données.

À lancer avec le Python du projet depuis l'Explorateur de l'utilisateur.
Les origines non reconnues et tous les identifiants restent masqués.
"""
from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from application import local_test
from application.leaderboard_namespaces import LeaderboardNamespace, OFFLINE_ORIGIN

ROOT = Path(__file__).resolve().parents[2]
DATA_FOLDER = 'Elden Ring PvP Tracker'
MAX_RESPONSE = 2 * 1024 * 1024
ALLOWED_STATUS = {
    'server_changed', 'success', 'disabled', 'offline', 'syncing', 'idle',
    'not_configured', 'profile_required', 'invalid_statistics', 'fresh_consent_required',
    'event_consent_required', 'steam_login_required', 'delete_pending', 'pending_events',
    'active_match', 'server_update_required', 'baseline_conflict', 'baseline_wait',
    'character_sync_conflict', 'character_account_mismatch', 'character_selection_required',
    'character_consent_required', 'legacy_character_consent_required',
    'character_consent_initialization_required', 'character_recovery_error',
    'legacy_remote_name_mismatch', 'legacy_remote_name_missing',
}


def configured_url(root, data_dir):
    """Report the actual development origin and its configuration source."""
    project_config = root / 'leaderboard-config.json'
    data_config = data_dir / 'leaderboard-config.json'
    isolated = local_test.enabled()
    source = 'données' if isolated else 'projet'
    try:
        (data_config if isolated else project_config).stat()
    except FileNotFoundError:
        if not isolated:
            source = 'données'
            try:
                data_config.stat()
            except FileNotFoundError:
                source = 'aucune'
            except OSError:
                pass
        else:
            source = 'aucune'
    except OSError:
        pass
    return local_test.development_origin(project_config, data_dir, isolated=isolated), source


def describe_url(value):
    """Expose only trusted standard hosts; never print paths or credentials."""
    if not value:
        return 'indisponible'
    try:
        parsed = urlsplit(value)
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.scheme not in ('http', 'https'):
            return 'adresse non affichée'
        host = parsed.hostname
        if host not in ('localhost', '127.0.0.1', '::1', 'eldenringpvp.com'):
            return 'serveur distant (adresse masquée)'
        port = parsed.port
        printable_host = '[::1]' if host == '::1' else host
        result = parsed.scheme + '://' + printable_host + (':' + str(port) if port else '')
        if parsed.path not in ('', '/'):
            result += ' (chemin masqué)'
        return result
    except (ValueError, TypeError, AttributeError):
        return 'adresse non affichée'


def _journal_present(path):
    """An immutable read ignores SQLite journals; never report stale state."""
    for suffix in ('-wal', '-journal'):
        try:
            Path(str(path) + suffix).stat()
            return True
        except FileNotFoundError:
            continue
    return False


def read_settings(path, *, namespace=None):
    """Read only non-secret fields from a stable database without sidecars."""
    if not path.is_file():
        return None, 'base de paramètres introuvable'
    try:
        ns = namespace if namespace is not None else LeaderboardNamespace.production()
        if not isinstance(ns, LeaderboardNamespace):
            return None, 'contexte du classement invalide'
        if _journal_present(path):
            return None, 'journal SQLite actif : lecture sûre indisponible'
        before = path.stat()
        uri = path.resolve().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            table = ns.quoted('online_leaderboard')
            columns = {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}
            required = {'enabled', 'uuid', 'token', 'server_url', 'event_permission', 'delete_pending'}
            if not required <= columns:
                return None, 'paramètres de classement absents ou incomplets'
            row = db.execute("SELECT enabled, server_url, (uuid IS NOT NULL AND uuid != ''), "
                             "(token IS NOT NULL AND length(token)>0), event_permission, delete_pending "
                             'FROM ' + table + ' WHERE id=1').fetchone()
        after = path.stat()
        if _journal_present(path) or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            return None, 'journal SQLite apparu pendant la lecture : résultat non confirmé'
        if not row:
            return None, 'paramètres de classement absents'
        return {'enabled':bool(row[0]), 'server':row[1], 'identity':bool(row[2]),
                'token_present':bool(row[3]), 'events':bool(row[4]), 'removal':bool(row[5])}, None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None, 'lecture des paramètres indisponible'


def local_tracker():
    """Ask only the loopback tracker for its status and database-size metadata."""
    connection = None
    try:
        connection = HTTPConnection('127.0.0.1', 5000, timeout=8)
        connection.request('GET', '/', headers={'Connection':'keep-alive'})
        response = connection.getresponse()
        cookie = (response.getheader('Set-Cookie') or '').split(';', 1)[0]
        response.read(MAX_RESPONSE + 1)
        if response.status != 200 or not cookie.startswith('tracker_session='):
            return None
        headers = {'Cookie':cookie, 'Accept':'application/json'}
        connection.request('GET', '/online-leaderboard/status', headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        if response.status != 200 or len(raw) > MAX_RESPONSE:
            return None
        status = json.loads(raw)
        state = status.get('state')
        state = state if state in ALLOWED_STATUS else 'indisponible'
        connection.request('GET', '/system-details', headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        if response.status != 200 or len(raw) > MAX_RESPONSE:
            result = {'state':state, 'sizes':None}
            if 'namespace_origin' in status:
                result['namespace_origin'] = status['namespace_origin']
            return result
        system = json.loads(raw)
        databases = system.get('storage', {}).get('databases')
        sizes = {entry['name']:entry['bytes'] for entry in databases
                 if isinstance(entry, dict) and isinstance(entry.get('name'), str)
                 and type(entry.get('bytes')) is int} if isinstance(databases, list) else None
        result = {'state':state, 'sizes':sizes}
        if 'namespace_origin' in status:
            result['namespace_origin'] = status['namespace_origin']
        return result
    except (OSError, ValueError, TypeError, AttributeError, HTTPException):
        return None
    finally:
        if connection is not None:
            connection.close()


def database_size(path):
    """Match the local tracker's reported database-plus-sidecars measurement."""
    try:
        if not path.is_file():
            return None
        size = 0
        for suffix in ('', '-wal', '-shm', '-journal'):
            try:
                size += Path(str(path) + suffix).stat().st_size
            except FileNotFoundError:
                continue
        return size
    except OSError:
        return None


def yes_no(value):
    return 'oui' if value else 'non'


def main():
    print('DIAGNOSTIC LOCAL DU CLASSEMENT')
    print('Lecture seule : aucun jeton affiché, aucune synchronisation lancée.\n')
    if not os.environ.get('APPDATA'):
        print('Dossier Windows des données indisponible ; diagnostic interrompu.')
        return
    data_dir = Path(os.environ['APPDATA']) / DATA_FOLDER
    configured, source = configured_url(ROOT, data_dir)
    print('Configuration utilisée : ' + source)
    print('Adresse configurée : ' + describe_url(configured))
    tracker = local_tracker()
    namespace = LeaderboardNamespace.production()
    if tracker is not None and 'namespace_origin' in tracker:
        origin = tracker['namespace_origin']
        try:
            if origin == OFFLINE_ORIGIN:
                namespace = LeaderboardNamespace.offline()
            elif origin is not None:
                namespace = LeaderboardNamespace.development(origin)
        except (TypeError, ValueError):
            print('Contexte du classement actif : invalide ou indisponible ; aucune identité lue.')
            return
        print('Contexte actif : ' + ('historique' if namespace.origin is None else
                                  ('développement hors ligne' if not namespace.network_allowed else 'développement local')))
    settings_path = data_dir / ('database_setting.db' if namespace.origin is None else 'database_user.db')
    settings, error = read_settings(settings_path, namespace=namespace)
    if error:
        print('Identité enregistrée : ' + error)
    else:
        print('Adresse associée à l’identité : ' + describe_url(settings['server']))
        if configured and settings['server']:
            print('Adresses exactement identiques : ' + yes_no(configured == settings['server']))
        else:
            print('Comparaison des adresses : indisponible')
        print('Participation activée : ' + yes_no(settings['enabled']))
        print('Identité et jeton présents : ' + yes_no(settings['identity'] and settings['token_present']))
        print('Accord pour les événements enregistré : ' + yes_no(settings['events']))
        print('Retrait en attente : ' + yes_no(settings['removal']))

    if tracker is None:
        print('\nTracker en cours : statut indisponible sur 127.0.0.1:5000.')
        return
    print('\nDernier état indiqué par le tracker : ' + tracker['state'])
    sizes = tracker['sizes']
    names = ('database_user.db', 'database_setting.db')
    own_sizes = {name:database_size(data_dir / name) for name in names}
    if not isinstance(sizes, dict) or any(own_sizes[name] is None or name not in sizes for name in names):
        print('Correspondance des fichiers avec le tracker : non confirmée.')
    elif any(own_sizes[name] != sizes[name] for name in names):
        print('Correspondance des fichiers avec le tracker : non confirmée (tailles différentes).')
    else:
        print('Tailles des fichiers identiques à celles rapportées par le tracker ; leur identité reste à confirmer.')
    print('Une différence peut aussi venir d’une écriture ou d’un journal SQLite actif.')


if __name__ == '__main__':
    main()
