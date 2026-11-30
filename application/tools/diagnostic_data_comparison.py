"""Compare two tracker data sets without writes, copies, network or secrets."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
import win32crypt

from application.data_protection import LEGACY_KEY

DATA_FOLDER = 'Elden Ring PvP Tracker'
TEST_FOLDER = 'Elden Ring PvP Tracker - Test local'


class DiagnosticUnavailable(Exception):
    """Only a non-sensitive reason crosses the diagnostic boundary."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _port_busy():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(.5)
            return sock.connect_ex(('127.0.0.1', 5000)) == 0
    except OSError:
        # An uncheckable listener is not proof that the data are stable.
        return True


def _signature(path):
    try:
        stat = path.stat()
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_dev, stat.st_ino)
    except FileNotFoundError:
        return None


def _inventory(roots):
    result = {}
    for root in roots:
        if not root.is_dir():
            raise DiagnosticUnavailable('missing_data')
        for name in ('database_user.db', 'database_capture.db'):
            base = root / name
            if not base.is_file():
                raise DiagnosticUnavailable('missing_data')
            for suffix in ('', '-wal', '-shm', '-journal'):
                path = Path(str(base) + suffix)
                signature = _signature(path)
                result[str(path)] = signature
                # immutable=1 cannot see committed WAL frames or recover a hot
                # rollback journal; never report a stale snapshot as current.
                if suffix in ('-wal', '-journal') and signature is not None and signature[0] > 0:
                    raise DiagnosticUnavailable('sqlite_journal')
        key = root / 'data-key.dpapi'
        result[str(key)] = _signature(key)
    return result


def _decryptor(root):
    legacy = Fernet(LEGACY_KEY)
    key = None
    protected = root / 'data-key.dpapi'
    if protected.is_file():
        try:
            key = Fernet(win32crypt.CryptUnprotectData(protected.read_bytes(), None, None, None, 0)[1])
        except Exception:
            # Legacy values may still be readable without the personal key.
            key = None

    def decrypt(value):
        raw = value.encode('ascii') if isinstance(value, str) else value
        if not isinstance(raw, bytes):
            raise ValueError('invalid ciphertext')
        if raw.startswith(b'v2:'):
            if key is None:
                raise ValueError('key unavailable')
            return key.decrypt(raw[3:])
        return legacy.decrypt(raw)

    return decrypt


def _valid_steam_id(value):
    return (isinstance(value, str) and len(value) == 17 and value.isascii() and value.isdigit() and
            '76561197960265729' <= value <= '76561202255233023')


def _digest(value, decrypt, *, character=False):
    try:
        decoded = json.loads(decrypt(value).decode('utf-8'))
        if not isinstance(decoded, dict):
            return None
        if character:
            if (not _valid_steam_id(decoded.get('account_id')) or
                    type(decoded.get('slot_index')) is not int or not 0 <= decoded['slot_index'] <= 9 or
                    not isinstance(decoded.get('name'), str) or not decoded['name'].strip() or
                    type(decoded.get('level')) is not int or not 1 <= decoded['level'] <= 713):
                return None
        elif not _valid_steam_id(str(decoded.get('id', ''))):
            return None
        canonical = json.dumps(decoded, sort_keys=True, ensure_ascii=False,
                               separators=(',', ':'), allow_nan=False).encode('utf-8')
        return hashlib.sha256(canonical).digest()
    except (ValueError, TypeError, UnicodeError, InvalidToken, AttributeError):
        return None


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(db, table):
    # Names are literals supplied only by this module.
    return {row[1] for row in db.execute('PRAGMA table_info(' + table + ')')}


def _read_profiles(db, decrypt):
    tables = _tables(db)
    if 'tracker_characters' not in tables or not {'id', 'payload'} <= _columns(db, 'tracker_characters'):
        raise DiagnosticUnavailable('profile_schema')
    profiles = {}
    for ident, payload in db.execute('SELECT id,payload FROM tracker_characters'):
        try:
            parsed = uuid.UUID(ident)
            if parsed.version != 4 or str(parsed) != ident or ident in profiles:
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            raise DiagnosticUnavailable('profile_schema') from None
        profiles[ident] = _digest(payload, decrypt, character=True)

    selection = None
    if 'tracker_character_selection' in tables and {'id', 'selected_id', 'legacy_state', 'legacy_character_id'} <= _columns(db, 'tracker_character_selection'):
        row = db.execute('SELECT selected_id,legacy_state,legacy_character_id FROM tracker_character_selection WHERE id=1').fetchone()
        if (row and (row[0] is None or row[0] in profiles) and row[1] in ('associated', 'none') and
                ((row[1] == 'associated' and row[2] in profiles) or (row[1] == 'none' and row[2] is None))):
            selection = tuple(row)
    legacy = None
    if 'tracker_character_legacy_stats' in tables and {'id', 'character_id'} <= _columns(db, 'tracker_character_legacy_stats'):
        row = db.execute('SELECT character_id FROM tracker_character_legacy_stats WHERE id=1').fetchone()
        if row and row[0] in profiles:
            legacy = tuple(row)
    return profiles, selection, legacy


def _read_encounters(db, decrypt, known_profiles):
    tables = _tables(db)
    required = {'id', 'recorded_at', 'mode', 'kind', 'metadata', 'character_id'}
    if 'detection_history' not in tables or not required <= _columns(db, 'detection_history'):
        raise DiagnosticUnavailable('history_schema')
    records = {}
    unreadable = 0
    invalid_owners = set()

    def add(ident, recorded, mode, metadata, owner, category):
        nonlocal unreadable
        if type(ident) is not int or ident <= 0:
            raise DiagnosticUnavailable('history_schema')
        if not isinstance(owner, str) or owner not in known_profiles:
            invalid_owners.add(ident)
        payload = _digest(metadata, decrypt)
        if payload is None:
            unreadable += 1
            digest = None
        else:
            # Include ownership, date and mode without exposing the values.
            fields = json.dumps([recorded, mode, owner], ensure_ascii=False,
                                separators=(',', ':'), allow_nan=False).encode('utf-8')
            digest = hashlib.sha256(fields + b'\0' + payload).digest()
        records.setdefault(ident, []).append((category, digest))

    for row in db.execute("SELECT id,recorded_at,mode,metadata,character_id FROM detection_history WHERE kind='steam_encounter'"):
        add(*row, 'active')
    if 'history_archive_events' in tables:
        needed = {'original_id', 'recorded_at', 'mode', 'kind', 'metadata', 'character_id'}
        if not needed <= _columns(db, 'history_archive_events'):
            raise DiagnosticUnavailable('history_schema')
        for row in db.execute("SELECT original_id,recorded_at,mode,metadata,character_id FROM history_archive_events WHERE kind='steam_encounter'"):
            add(*row, 'archived')

    ambiguous = 0
    for ident, variants in records.items():
        known = {digest for _, digest in variants if digest is not None}
        if len(known) > 1 or ident in invalid_owners:
            ambiguous += 1
        records[ident] = tuple(sorted(variants, key=lambda item: (item[0], item[1] or b'')))
    return records, unreadable, ambiguous


def _read_database(path, reader, decrypt):
    try:
        uri = path.resolve().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if db.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
                raise DiagnosticUnavailable('database_unreadable')
            return reader(db, decrypt)
    except DiagnosticUnavailable:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        raise DiagnosticUnavailable('database_unreadable') from None


def _compare_maps(left, right, *, left_unreadable=0, right_unreadable=0, ambiguous=None):
    shared = left.keys() & right.keys()
    different = 0
    unreadable = left_unreadable + right_unreadable
    for ident in shared:
        a, b = left[ident], right[ident]
        if a is None or b is None:
            continue
        if isinstance(a, tuple) and (any(item[1] is None for item in a) or any(item[1] is None for item in b)):
            continue
        if a != b:
            different += 1
    if not left_unreadable and not right_unreadable:
        unreadable = sum(value is None for value in left.values()) + sum(value is None for value in right.values())
    result = {'source': len(left), 'test': len(right), 'shared': len(shared),
              'source_only': len(left.keys() - right.keys()), 'test_only': len(right.keys() - left.keys()),
              'different': different, 'unreadable': unreadable}
    if ambiguous is not None:
        result['ambiguous'] = ambiguous
    return result


def compare_roots(source_dir, test_dir):
    """Compare verified logical records, never copying or writing the sources."""
    source, test = Path(source_dir), Path(test_dir)
    try:
        before = _inventory((source, test))
        source_decrypt, test_decrypt = _decryptor(source), _decryptor(test)
        source_profiles, source_selection, source_legacy = _read_database(source / 'database_user.db', _read_profiles, source_decrypt)
        test_profiles, test_selection, test_legacy = _read_database(test / 'database_user.db', _read_profiles, test_decrypt)
        source_events, source_unreadable, source_ambiguous = _read_database(
            source / 'database_capture.db', lambda db, dec: _read_encounters(db, dec, source_profiles), source_decrypt)
        test_events, test_unreadable, test_ambiguous = _read_database(
            test / 'database_capture.db', lambda db, dec: _read_encounters(db, dec, test_profiles), test_decrypt)
        same_user = os.path.samefile(source / 'database_user.db', test / 'database_user.db')
        same_capture = os.path.samefile(source / 'database_capture.db', test / 'database_capture.db')
        if before != _inventory((source, test)):
            raise DiagnosticUnavailable('data_changed')
        return {
            'profiles': _compare_maps(source_profiles, test_profiles),
            'selection_equal': None if source_selection is None or test_selection is None else source_selection == test_selection,
            'legacy_equal': None if source_legacy is None or test_legacy is None else source_legacy == test_legacy,
            'encounters': _compare_maps(source_events, test_events, left_unreadable=source_unreadable,
                                        right_unreadable=test_unreadable, ambiguous=source_ambiguous + test_ambiguous),
            'same_user_file': same_user, 'same_capture_file': same_capture,
        }
    except DiagnosticUnavailable:
        raise
    except (OSError, ValueError, TypeError, sqlite3.Error):
        raise DiagnosticUnavailable('database_unreadable') from None


def _describe_counts(label, item):
    print(label + ' : source ' + str(item['source']) + ', copie ' + str(item['test']) +
          ', communs ' + str(item['shared']) + '.')
    print('  Uniquement source : ' + str(item['source_only']) +
          ' ; uniquement copie : ' + str(item['test_only']) +
          ' ; contenu différent : ' + str(item['different']) +
          ' ; illisibles : ' + str(item['unreadable']) + '.')
    if item.get('ambiguous'):
        print('  Variantes contradictoires détectées : ' + str(item['ambiguous']) + '.')


def _answer(value):
    return 'indéterminé' if value is None else ('oui' if value else 'non')


def main():
    print('COMPARAISON LOCALE DES DONNÉES DU TRACKER')
    print('Lecture seule : aucune donnée copiée, fusionnée ou envoyée.\n')
    appdata, profile = os.environ.get('APPDATA'), os.environ.get('USERPROFILE')
    if not appdata or not profile:
        print('Dossiers Windows indisponibles : comparaison impossible.')
        return 1
    if _port_busy():
        print('Le port 5000 est occupé. Terminez le combat puis quittez normalement le tracker avant ce diagnostic.')
        return 1
    try:
        result = compare_roots(Path(appdata) / DATA_FOLDER, Path(profile) / TEST_FOLDER / 'appdata' / DATA_FOLDER)
        if _port_busy():
            raise DiagnosticUnavailable('data_changed')
    except DiagnosticUnavailable as error:
        messages = {
            'sqlite_journal': 'Un journal SQLite non vide est présent. Son contenu ne peut pas être ignoré ; comparaison interrompue sans toucher aux fichiers.',
            'missing_data': 'Une des bases ou une copie attendue est absente.',
            'profile_schema': 'Les personnages ne peuvent pas être comparés avec les schémas présents.',
            'history_schema': 'Les rencontres ne peuvent pas être comparées avec les schémas présents.',
            'data_changed': 'Les données ont changé pendant la lecture ; résultat non fiable.',
            'database_unreadable': 'Une base ne peut pas être lue ou vérifiée en sécurité.',
        }
        print(messages.get(error.reason, 'La comparaison ne peut pas être effectuée en sécurité.'))
        return 1
    _describe_counts('Personnages', result['profiles'])
    print('Sélection identique : ' + _answer(result['selection_equal']) +
          ' ; personnage historique identique : ' + _answer(result['legacy_equal']) + '.')
    _describe_counts('Rencontres Steam', result['encounters'])
    print('Bases physiquement identiques : profils ' + _answer(result['same_user_file']) +
          ', captures/historique ' + _answer(result['same_capture_file']) + '.')
    print('\nCes contrôles ne comparent pas toutes les statistiques, captures, préférences ou autorisations ; ils ne suffisent pas à autoriser une fusion. Les vues de fichiers Windows peuvent aussi dépendre du contexte de lancement.')
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main())
