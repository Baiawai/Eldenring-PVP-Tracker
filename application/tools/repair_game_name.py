"""Remove one mistaken potential name from an identified local Steam account.

This utility never stops the tracker.  Its interactive entry point first proves
that it sees the very database opened by the running tracker, then waits for
the user to close the tracker before making one guarded SQLite transaction.
It does not delete sightings, captures, encounters or history messages.
"""
import base64
from contextlib import closing
import ctypes
from ctypes import wintypes
import http.cookiejar
import json
import os
from pathlib import Path
import socket
import sqlite3
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid


class RepairError(Exception):
    pass


def _decode_metadata(raw, decrypt):
    try:
        value = decrypt(raw)
        data = json.loads(value.decode('utf-8') if isinstance(value, bytes) else value)
    except Exception as error:
        raise RepairError('Une métadonnée Steam est illisible ; aucune modification.') from error
    if not isinstance(data, dict):
        raise RepairError('Une métadonnée Steam est invalide ; aucune modification.')
    return data


def collect_changes(db, *, owner, steam_id, incorrect, evidence, decrypt):
    """Prepare exact changes for one owner and Steam ID, including archive copies."""
    if not all(isinstance(value, str) and value for value in (owner, steam_id, incorrect, evidence)) or incorrect == evidence:
        raise RepairError('Les informations de contrôle sont incomplètes.')
    if len(steam_id) != 17 or not steam_id.isascii() or not steam_id.isdigit():
        raise RepairError('Le profil Steam ne peut pas être vérifié.')
    changes, has_evidence = [], False
    for table, ident, original in (('detection_history', 'id', 'id'),
                                   ('history_archive_events', 'rowid', 'original_id')):
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not exists:
            if table == 'detection_history':
                raise RepairError('La base historique attendue est introuvable.')
            continue
        rows = db.execute(f"SELECT {ident},{original},metadata FROM {table} "
                          "WHERE kind='steam_encounter' AND character_id=? AND metadata IS NOT NULL", (owner,))
        for row_id, original_id, raw in rows:
            data = _decode_metadata(raw, decrypt)
            if data.get('id') != steam_id:
                continue
            names, shared = data.get('game_names'), data.get('_shared_game_names')
            if names is not None and (not isinstance(names, list) or not all(isinstance(value, str) for value in names)):
                raise RepairError('Les noms enregistrés sont incohérents ; aucune modification.')
            if shared is not None and (not isinstance(shared, list) or not all(isinstance(value, str) for value in shared)):
                raise RepairError('Les noms partagés sont incohérents ; aucune modification.')
            if incorrect in (names or []) or evidence in (names or []) or incorrect in (shared or []):
                if data.get('game_names_scope') != 'live_ocr_steam_v1':
                    raise RepairError('La provenance des noms est incohérente ; aucune modification.')
                if shared is not None and (data.get('_shared_game_names_scope') != 'live_ocr_steam_v1'
                                           or any(name not in (names or []) for name in shared)):
                    raise RepairError('Les noms partagés sont incohérents ; aucune modification.')
            if isinstance(names, list) and evidence in names:
                has_evidence = True
            if incorrect not in (names or []) and incorrect not in (shared or []):
                continue
            updated = dict(data)
            if isinstance(names, list) and incorrect in names:
                remaining = [value for value in names if value != incorrect]
                if remaining:
                    updated['game_names'] = remaining
                else:
                    updated.pop('game_names', None)
                    updated.pop('game_names_scope', None)
            if isinstance(shared, list) and incorrect in shared:
                remaining = [value for value in shared if value != incorrect]
                if remaining:
                    updated['_shared_game_names'] = remaining
                else:
                    for field in ('_shared_game_names', '_shared_game_names_scope', '_shared_game_names_tokens'):
                        updated.pop(field, None)
            changes.append((table, row_id, original_id, raw, updated))
    if not has_evidence:
        raise RepairError('Le second nom n’est pas enregistré pour ce compte et ce personnage.')
    if not changes:
        raise RepairError('Le nom à retirer est absent des associations Steam de ce personnage.')
    return changes


def apply_changes(db, *, owner, steam_id, incorrect, evidence, decrypt, encrypt, backup):
    """Revalidate and atomically update metadata; save encrypted originals first."""
    db.execute('BEGIN IMMEDIATE')
    try:
        changes = collect_changes(db, owner=owner, steam_id=steam_id, incorrect=incorrect,
                                  evidence=evidence, decrypt=decrypt)
        originals = [{'table': table, 'rowid': row_id, 'original_id': original_id,
                      'metadata': base64.b64encode(raw if isinstance(raw, bytes) else raw.encode('ascii')).decode('ascii')}
                     for table, row_id, original_id, raw, _ in changes]
        backup(json.dumps(originals, ensure_ascii=False))
        for table, row_id, _, previous, updated in changes:
            key = 'id' if table == 'detection_history' else 'rowid'
            cursor = db.execute(f'UPDATE {table} SET metadata=? WHERE {key}=? AND metadata=?',
                                (encrypt(json.dumps(updated, ensure_ascii=False)), row_id, previous))
            if cursor.rowcount != 1:
                raise RepairError('Les données ont changé pendant la vérification.')
        db.commit()
        return len(changes)
    except BaseException:
        db.rollback()
        raise


def _listener_pid():
    """Identify the only listening server on port 5000, never established peers."""
    pids = set()
    for row in _tcp_rows():
        address = socket.inet_ntoa(struct.pack('=I', row.local_address))
        port = socket.ntohs(row.local_port & 0xffff)
        if row.state == 2 and port == 5000:
            if address != '127.0.0.1' or row.pid <= 0:
                raise RepairError('Un serveur écoute sur une autre adresse du port 5000 ; aucune modification.')
            pids.add(row.pid)
    if _ipv6_port_5000_listening():
        raise RepairError('Un serveur IPv6 écoute sur le port 5000 ; aucune modification.')
    if len(pids) > 1:
        raise RepairError('Le processus du tracker ne peut pas être identifié de façon unique.')
    return next(iter(pids)) if pids else None


class _TcpRow(ctypes.Structure):
    _fields_ = [('state', wintypes.DWORD), ('local_address', wintypes.DWORD), ('local_port', wintypes.DWORD),
                ('remote_address', wintypes.DWORD), ('remote_port', wintypes.DWORD), ('pid', wintypes.DWORD)]


class _Tcp6Row(ctypes.Structure):
    _fields_ = [('local_address', ctypes.c_ubyte * 16), ('local_scope', wintypes.DWORD),
                ('local_port', wintypes.DWORD), ('remote_address', ctypes.c_ubyte * 16),
                ('remote_scope', wintypes.DWORD), ('remote_port', wintypes.DWORD),
                ('state', wintypes.DWORD), ('pid', wintypes.DWORD)]


def _tcp_table(family, row_type):
    api = ctypes.WinDLL('iphlpapi', use_last_error=True).GetExtendedTcpTable
    api.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL,
                    wintypes.ULONG, wintypes.ULONG, wintypes.ULONG]
    api.restype = wintypes.ULONG
    size = wintypes.ULONG()
    if api(None, ctypes.byref(size), False, family, 5, 0) != 122 or not size.value:
        raise RepairError('Le serveur local ne peut pas être vérifié.')
    for _ in range(3):
        buffer = ctypes.create_string_buffer(size.value)
        status = api(buffer, ctypes.byref(size), False, family, 5, 0)
        if status == 122:
            continue
        if status != 0:
            break
        count = wintypes.DWORD.from_buffer(buffer).value
        offset = ctypes.sizeof(wintypes.DWORD)
        if count <= (len(buffer) - offset) // ctypes.sizeof(row_type):
            return [row_type.from_buffer_copy(buffer, offset + index * ctypes.sizeof(row_type))
                    for index in range(count)]
        break
    raise RepairError('Le serveur local ne peut pas être vérifié.')


def _tcp_rows():
    return _tcp_table(socket.AF_INET, _TcpRow)


def _ipv6_port_5000_listening():
    return any(row.state == 2 and socket.ntohs(row.local_port & 0xffff) == 5000
               for row in _tcp_table(socket.AF_INET6, _Tcp6Row))


def _tracker_context(incorrect, evidence):
    """Use a fresh local session; never access /interval or print profile IDs."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))
    headers = {'Accept-Language': 'fr-FR,fr;q=0.9', 'Sec-Fetch-Site': 'same-origin'}
    def get(path):
        with opener.open(urllib.request.Request('http://127.0.0.1:5000' + path, headers=headers), timeout=15) as response:
            return response.read()
    get('/')
    scope = json.loads(get('/character-data-scope-status'))
    owner = scope.get('character_id') if scope.get('selected') is True else None
    try:
        if not isinstance(owner, str) or str(uuid.UUID(owner)) != owner:
            raise ValueError
    except (ValueError, TypeError):
        raise RepairError('Le personnage sélectionné ne peut pas être vérifié.')
    query = urllib.parse.urlencode({'limit': '30', 'q': incorrect})
    data = json.loads(get('/players?' + query))
    matches = []
    for player in data.get('players') or []:
        steam = player.get('steam') if isinstance(player, dict) else None
        names = steam.get('game_names') if isinstance(steam, dict) else None
        if isinstance(names, list) and incorrect in names and evidence in names:
            matches.append(steam.get('id'))
    if len(matches) != 1 or data.get('has_more'):
        raise RepairError('Les deux noms ne désignent pas un unique compte Steam vérifiable.')
    return owner, matches[0], lambda: get('/players?' + query)


class _HandleEntry(ctypes.Structure):
    _fields_ = [('obj', ctypes.c_void_p), ('pid', ctypes.c_size_t), ('value', ctypes.c_size_t),
                ('access', wintypes.ULONG), ('bt', wintypes.USHORT), ('typ', wintypes.USHORT),
                ('attr', wintypes.ULONG), ('reserved', wintypes.ULONG)]


class _FileInfo(ctypes.Structure):
    _fields_ = [('attrs', wintypes.DWORD), ('create', wintypes.FILETIME), ('access', wintypes.FILETIME),
                ('write', wintypes.FILETIME), ('volume', wintypes.DWORD), ('sizehi', wintypes.DWORD),
                ('sizelo', wintypes.DWORD), ('links', wintypes.DWORD),
                ('indexhi', wintypes.DWORD), ('indexlo', wintypes.DWORD)]


def _winapi():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    ntdll = ctypes.WinDLL('ntdll', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                      ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.DuplicateHandle.restype = wintypes.BOOL
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInfo)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    ntdll.NtQuerySystemInformation.argtypes = [wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQuerySystemInformation.restype = ctypes.c_long
    return kernel, ntdll


def _file_id(kernel, handle):
    info = _FileInfo()
    if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise RepairError('L’identité du fichier ne peut pas être vérifiée.')
    return info.volume, info.indexhi, info.indexlo


def _path_file_id(kernel, path):
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0, None)
    if handle in (None, 0, ctypes.c_void_p(-1).value):
        raise RepairError('La base locale est introuvable ou inaccessible.')
    try:
        return _file_id(kernel, handle)
    finally:
        kernel.CloseHandle(handle)


def _live_database_id(kernel, ntdll, process, pid, activity):
    """Compare a duplicated, open tracker handle; do not rely on path alone."""
    stop = threading.Event()
    def traffic():
        while not stop.is_set():
            try:
                activity()
            except Exception:
                return
            if stop.wait(.75):
                return
    thread = threading.Thread(target=traffic, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            size = 1024 * 1024
            for _ in range(10):
                buffer = ctypes.create_string_buffer(size)
                needed = wintypes.ULONG()
                status = ntdll.NtQuerySystemInformation(64, buffer, size, ctypes.byref(needed))
                if status >= 0:
                    break
                size = max(size * 2, needed.value + 65536)
            else:
                break
            count = ctypes.c_size_t.from_buffer(buffer).value
            offset = ctypes.sizeof(ctypes.c_size_t) * 2
            if count > (size - offset) // ctypes.sizeof(_HandleEntry):
                break
            for index in range(count):
                entry = _HandleEntry.from_buffer(buffer, offset + index * ctypes.sizeof(_HandleEntry))
                if entry.pid != pid:
                    continue
                duplicate = wintypes.HANDLE()
                if not kernel.DuplicateHandle(process, wintypes.HANDLE(entry.value), kernel.GetCurrentProcess(),
                                              ctypes.byref(duplicate), 0, False, 2):
                    continue
                try:
                    if kernel.GetFileType(duplicate) != 1:
                        continue
                    path = ctypes.create_unicode_buffer(32768)
                    length = kernel.GetFinalPathNameByHandleW(duplicate, path, len(path), 0)
                    if length and length < len(path) and path.value.lower().endswith('\\database_capture.db'):
                        return _file_id(kernel, duplicate)
                finally:
                    kernel.CloseHandle(duplicate)
            time.sleep(.1)
    finally:
        stop.set()
        thread.join(timeout=16)
    raise RepairError('La base ouverte par le tracker ne peut pas être identifiée ; aucune modification.')


def main():
    if os.name != 'nt' or getattr(sys, 'frozen', False):
        raise RepairError('Cet outil est réservé au tracker de développement Windows.')
    print('Cet outil retire une association Steam erronée sans supprimer de rencontres.')
    print('Pour éviter de ralentir le suivi, terminez votre combat avant de poursuivre.')
    incorrect = input('Nom en jeu incorrect, exactement : ').strip()
    evidence = input('Autre nom connu du même compte, exactement : ').strip()
    if not incorrect or not evidence or incorrect == evidence:
        raise RepairError('Les deux noms doivent être distincts et non vides.')
    pid = _listener_pid()
    if not pid:
        raise RepairError('Lancez d’abord le tracker habituel pour vérifier sa base.')
    owner, steam_id, activity = _tracker_context(incorrect, evidence)
    from application.runtime_paths import database_path
    path = database_path('database_capture.db')
    kernel, ntdll = _winapi()
    process = kernel.OpenProcess(0x0040 | 0x00100000, False, pid)  # duplicate handles + wait
    if not process:
        raise RepairError('Le processus du tracker ne peut pas être vérifié.')
    try:
        verified = _live_database_id(kernel, ntdll, process, pid, activity)
        if _path_file_id(kernel, path) != verified:
            raise RepairError('Cette fenêtre ne voit pas la base utilisée par le tracker ; aucune modification.')
        print('Base confirmée. Terminez votre combat, puis fermez le tracker.')
        input('Quand le tracker est fermé, appuyez sur Entrée pour continuer : ')
        if kernel.WaitForSingleObject(process, 0) != 0 or _listener_pid() is not None:
            raise RepairError('Le tracker ou le serveur local est encore actif ; aucune modification.')
        from application import game_launcher, local_test
        if local_test.enabled():
            raise RepairError('Le mode de test ne permet pas de verrouiller le tracker ; aucune modification.')
        if not game_launcher.acquire_tracker_instance(automatic=True):
            raise RepairError('Une instance du tracker est active ; aucune modification.')
        if _listener_pid() is not None:
            raise RepairError('Un serveur local est actif ; aucune modification.')
        if _path_file_id(kernel, path) != verified:
            raise RepairError('La base a changé depuis le contrôle ; aucune modification.')
        from application.secur import decrypt_value, encrypt_value
        from application.tools.diagnose_lobby_owner import create_private
        backup_dir = path.parent / 'repair-backups'
        def backup(content):
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup_path = backup_dir / ('steam-name-' + uuid.uuid4().hex + '.enc')
            with create_private(backup_path) as output:
                output.write(base64.b64encode(encrypt_value(content)).decode('ascii'))
            print('Sauvegarde chiffrée enregistrée dans : ' + str(backup_path))
        uri = path.resolve().as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
            count = apply_changes(db, owner=owner, steam_id=steam_id, incorrect=incorrect, evidence=evidence,
                                  decrypt=decrypt_value, encrypt=encrypt_value, backup=backup)
        print(str(count) + ' copie(s) d’association corrigée(s). Vous pouvez relancer le tracker.')
        print('Les fiches et événements OCR historiques ne sont pas modifiés.')
    finally:
        kernel.CloseHandle(process)


if __name__ == '__main__':
    try:
        main()
    except (RepairError, OSError, sqlite3.Error, ValueError, TimeoutError) as error:
        print('Correction interrompue : ' + str(error))
        raise SystemExit(1)
