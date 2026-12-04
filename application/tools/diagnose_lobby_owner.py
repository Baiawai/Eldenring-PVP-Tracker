"""Passive, opt-in observation of GetLobbyOwner in an existing Steam IPC log.

No Steam command, game API, network request, or raw log is produced by this
tool. It only observes lines written after it starts. A logged lobby owner is
not automatically the Elden Ring world host.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time


REPO = Path(__file__).resolve().parents[2]
MAX_LINE = 65536
MAX_EVENTS = 10000
STEAM_BASE = 0x0110000100000000
PROCESS = re.compile(r'\beldenring(?:\.exe)?(?=[:\s])', re.IGNORECASE)
CALL = re.compile(r'\bIClientMatchmaking::GetLobbyOwner\s*\(([^)]*)\)\s*(?:=\s*([^,\s]+))?')
TARGET = re.compile(r'\bIClientMatchmaking::GetLobbyOwner\b')
WITNESS = re.compile(r'\bIClient(?:User|Matchmaking)::(BeginAuthSession|EndAuthSession|LeaveLobby)\s*\(')
LOBBY3 = re.compile(r'\[L:1:([0-9]{1,10})\]')
USER3 = re.compile(r'\[U:1:([0-9]{1,10})\]')
DECIMAL = re.compile(r'[0-9]{1,20}')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def read_local_user():
    """Read Steam's current account number once, without changing its state."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam\ActiveProcess') as key:
            value, _ = winreg.QueryValueEx(key, 'ActiveUser')
    except (ImportError, OSError):
        return None
    return value if type(value) is int and 0 < value <= 0xffffffff else None


def create_private(path):
    """Create new output exclusively, restricting access to the current user."""
    if os.name != 'nt':
        return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                         'w', encoding='utf-8')
    import msvcrt
    import ntsecuritycon
    import pywintypes
    import win32api
    import win32file
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    acl = win32security.ACL()
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, sid)
    descriptor = win32security.SECURITY_DESCRIPTOR()
    descriptor.SetSecurityDescriptorDacl(1, acl, 0)
    descriptor.SetSecurityDescriptorControl(win32security.SE_DACL_PROTECTED,
                                             win32security.SE_DACL_PROTECTED)
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    handle = win32file.CreateFile(str(path), win32file.GENERIC_WRITE, 0, attributes,
                                  win32file.CREATE_NEW, win32file.FILE_ATTRIBUTE_NORMAL, None)
    raw_handle = handle.Detach()
    try:
        fd = msvcrt.open_osfhandle(raw_handle, os.O_WRONLY)
    except BaseException:
        win32api.CloseHandle(raw_handle)
        raise
    return os.fdopen(fd, 'w', encoding='utf-8')


class Observation:
    def __init__(self, show_identifiers=False, local_user_account=None):
        self.lobbies = {}
        self.owners = {}
        self.events = []
        self.count = 0
        self.unparsed = 0
        self.witness = {'BeginAuthSession': 0, 'EndAuthSession': 0, 'LeaveLobby': 0}
        self.dropped = 0
        self.show_identifiers = show_identifiers
        self.local_user_account = (local_user_account if type(local_user_account) is int
                                   and 0 < local_user_account <= 0xffffffff else None)

    @staticmethod
    def alias(table, value, prefix):
        if value not in table:
            if len(table) >= 4096:
                return prefix + '_other'
            table[value] = prefix + '_' + str(len(table) + 1)
        return table[value]

    def line(self, line):
        # Restrict the process marker to the prefix before the method. Never
        # keep arguments, names, unknown values, or any other raw log data.
        witness = WITNESS.search(line)
        if witness and PROCESS.search(line[:witness.start()]):
            self.witness[witness.group(1)] += 1
        target = TARGET.search(line)
        if not target or not PROCESS.search(line[:target.start()]):
            return
        self.count += 1
        match = CALL.match(line, target.start())
        if not match:
            self.unparsed += 1
            return
        if len(self.events) >= MAX_EVENTS:
            self.dropped += 1
            return
        argument = match.group(1).strip().rstrip(',').strip()
        lobby = None
        steam3 = LOBBY3.fullmatch(argument)
        if steam3 and 0 < int(steam3.group(1)) <= 0xffffffff:
            lobby = self.alias(self.lobbies, ('steam3', int(steam3.group(1))), 'lobby')
        # A decimal ID is accepted only if its SteamID type is chat and its
        # lobby-instance bit is set. Keep the 64-bit value in memory only.
        elif DECIMAL.fullmatch(argument):
            value = int(argument)
            if value < 2**64 and value >> 56 == 1 and (value >> 52) & 0xf == 8 and (value >> 32) & 0x40000:
                lobby = self.alias(self.lobbies, ('steam3', value & 0xffffffff), 'lobby')
        returned = match.group(2)
        owner = None
        owner_is_local = None
        status = 'return_not_recognized'
        if returned is not None:
            user = USER3.fullmatch(returned)
            if user:
                account = int(user.group(1))
                value = STEAM_BASE + account if 0 < account <= 0xffffffff else 0
            elif DECIMAL.fullmatch(returned):
                value = int(returned)
            else:
                value = 0
            if STEAM_BASE < value <= STEAM_BASE + 0xffffffff:
                previous = value in self.owners
                owner = self.alias(self.owners, value, 'owner')
                status = 'owner_recognized'
                if self.local_user_account is not None:
                    owner_is_local = value == STEAM_BASE + self.local_user_account
                if self.show_identifiers and not previous and owner != 'owner_other':
                    print(f'{owner} = {value}', flush=True)
            elif returned == '0' or (user and int(user.group(1)) == 0):
                status = 'invalid_zero_return'
        self.events.append({'observed_at_utc': now(), 'lobby': lobby,
                            'owner': owner, 'return_status': status,
                            'owner_is_local': owner_is_local})


class Tail:
    def __init__(self):
        self.started = False
        self.identity = None
        self.offset = 0
        self.anchor = b''
        self.pending = bytearray()
        self.dropping = False
        self.errors = 0
        self.resets = 0
        self.oversized_lines = 0

    def poll(self, path, callback):
        try:
            with path.open('rb') as stream:
                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                changed = self.started and (identity != self.identity or stat.st_size < self.offset)
                if self.started and not changed and self.anchor:
                    stream.seek(self.offset - len(self.anchor))
                    changed = stream.read(len(self.anchor)) != self.anchor
                if not self.started:
                    self.offset = stat.st_size
                    if self.offset:
                        stream.seek(self.offset - 1)
                        self.dropping = stream.read(1) != b'\n'
                    self.started = True
                elif changed:
                    self.resets += 1
                    self.offset = 0
                    self.pending.clear()
                    self.dropping = False
                self.identity = identity
                stream.seek(self.offset)
                data = stream.read(1024 * 1024)
                self.offset += len(data)
                for byte in data:
                    if byte == 10:
                        if not self.dropping:
                            callback(self.pending.decode('utf-8', errors='replace').rstrip('\r'))
                        self.pending.clear()
                        self.dropping = False
                    elif not self.dropping:
                        if len(self.pending) >= MAX_LINE:
                            self.pending.clear()
                            self.dropping = True
                            self.oversized_lines += 1
                        else:
                            self.pending.append(byte)
                length = min(self.offset, 64)
                stream.seek(self.offset - length)
                self.anchor = stream.read(length)
                return True
        except (OSError, ValueError):
            self.errors += 1
            return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--duration', default=3600, type=int, help='Seconds, from 1 to 86400')
    parser.add_argument('--show-identifiers', action='store_true',
                        help='Show observed owner SteamID64 in this console, never in the JSON')
    parser.add_argument('--compare-local-user', action='store_true',
                        help='Compare observed owners with the local Steam account, read once at start')
    args = parser.parse_args(argv)
    if not 1 <= args.duration <= 86400:
        parser.error('duration must be from 1 to 86400 seconds')
    output = args.output.resolve()
    if output == REPO or REPO in output.parents or output == args.log.resolve():
        parser.error('output must be a new file outside the repository and distinct from the log')
    try:
        destination = create_private(output)
    except (OSError, ImportError) as error:
        parser.error(f'cannot create output exclusively ({type(error).__name__})')
    if args.show_identifiers:
        print('Attention : les SteamID64 des propriétaires seront visibles dans cette console.', flush=True)
    local_user_account = read_local_user() if args.compare_local_user else None
    observation, tail = Observation(args.show_identifiers, local_user_account), Tail()
    started_at = now()
    started = time.monotonic()
    interrupted = False
    print('Observation démarrée. Ctrl+C pour enregistrer le rapport.', flush=True)
    try:
        while time.monotonic() - started < args.duration:
            tail.poll(args.log, observation.line)
            time.sleep(.25)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        report = {
            'schema_version': 1,
            'started_at_utc': started_at,
            'ended_at_utc': now(),
            'interrupted': interrupted,
            'limits': 'Passive existing log only; reads new complete lines. Timestamps are read times. Witness events show log activity, not that GetLobbyOwner is enabled in the filter. Absence of calls does not prove the game does not call the function. Lobby owner is not necessarily world host. The optional local account comparison uses a registry snapshot taken at startup, which can become stale after an account switch. Aliases are local to this report.',
            'local_user_comparison': ('available' if local_user_account is not None else 'unavailable')
                if args.compare_local_user else 'disabled',
            'reader': {'initialized': tail.started, 'read_errors': tail.errors,
                       'resets': tail.resets, 'oversized_lines': tail.oversized_lines,
                       'events_dropped_after_limit': observation.dropped},
            'get_lobby_owner_calls': observation.count,
            'unparsed_get_lobby_owner_lines': observation.unparsed,
            'witness_events': observation.witness,
            'events': observation.events,
        }
        with destination:
            json.dump(report, destination, indent=2, ensure_ascii=True)
            destination.write('\n')
    print('Diagnostic terminé ; rapport JSON écrit.', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
