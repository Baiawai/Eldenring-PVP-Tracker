"""Conservative orchestration for Steam's per-account launch setting.

The Steam writer is deliberately unavailable until its Windows security and
atomic-replacement guarantees are verified. The journal below contains the
previous option only after DPAPI encryption and is committed before writes.
"""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
from contextlib import closing

from application import runtime_paths, steam_game_language, steam_launch_command, steam_launch_options


class LaunchSettingError(RuntimeError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


_LOCK = threading.RLock()
# This protects only one tracker process. Before enabling the writer, a
# cross-process lock must also cover journal validation through TxF commit.
_STEAM_ID_BASE = 76561197960265728
_TABLE = 'steam_game_launch_journal'


def _capable():
    """Never expose the toggle when the Steam writer is still blocked."""
    return bool(getattr(steam_launch_options, 'writes_available', lambda: False)())


def _steam_running():
    """Use a process snapshot; an uninspectable system is not treated as closed."""
    if os.name != 'nt':
        raise LaunchSettingError('unavailable')
    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                    ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                    ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG),
                    ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise LaunchSettingError('unavailable')
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        if not kernel.Process32FirstW(handle, ctypes.byref(entry)):
            raise LaunchSettingError('unavailable')
        while True:
            if entry.szExeFile.casefold() == 'steam.exe':
                return True
            if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise LaunchSettingError('unavailable')
                return False
    finally:
        kernel.CloseHandle(handle)


def _active_steam_account(root):
    """Verify the current user's Steam session before trusting ActiveUser."""
    try:
        import winreg
        from application.steam_log_auto import steam_session
        session = steam_session()
        if session is None or Path(session[2]).resolve(strict=True) != root / 'steam.exe':
            raise LaunchSettingError('unavailable')
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam\ActiveProcess') as key:
            account = int(winreg.QueryValueEx(key, 'ActiveUser')[0])
        if not 0 < account <= 0xffffffff:
            raise LaunchSettingError('unavailable')
        return str(account)
    except (OSError, ValueError, TypeError, IndexError, ImportError) as exc:
        raise LaunchSettingError('unavailable') from exc


def _context(*, verify_file=True):
    """Resolve an unambiguous account and validate an active Steam session."""
    try:
        root = steam_game_language._steam_root()
        if root is None:
            raise LaunchSettingError('unavailable')
        root = Path(root).resolve(strict=True)
        if not (root / 'steam.exe').is_file():
            raise LaunchSettingError('unavailable')
        login_path = (root / 'config' / 'loginusers.vdf').resolve(strict=True)
        if login_path != root / 'config' / 'loginusers.vdf':
            raise LaunchSettingError('unavailable')
        document = steam_game_language._read_vdf(login_path)
        users = document.get('users') if isinstance(document, dict) else None
        if not isinstance(users, dict):
            raise LaunchSettingError('unavailable')
        accounts, recent = [], []
        for account, value in users.items():
            if (not isinstance(value, dict) or not isinstance(account, str)
                    or not account.isascii() or not account.isdigit()):
                raise LaunchSettingError('unavailable')
            account_id = int(account) - _STEAM_ID_BASE
            if not 0 < account_id <= 0xffffffff or str(account_id + _STEAM_ID_BASE) != account:
                raise LaunchSettingError('unavailable')
            accounts.append(str(account_id))
            if value.get('mostrecent') == '1':
                recent.append(str(account_id))
        if len(recent) == 1:
            account = recent[0]
        elif not recent and len(accounts) == 1:
            # Some installations have no MostRecent marker after logout. A
            # single valid account remains unambiguous; never guess among two.
            account = accounts[0]
        else:
            raise LaunchSettingError('unavailable')
        if _steam_running() and _active_steam_account(root) != account:
            raise LaunchSettingError('unavailable')
        expected = root / 'userdata' / account / 'config' / 'localconfig.vdf'
        if verify_file:
            resolved = expected.resolve(strict=True)
            if resolved != expected or not resolved.is_file():
                raise LaunchSettingError('unavailable')
            return root, account, resolved
        # The TxF writer holds the file exclusively. Revalidate its parent
        # without reopening the locked file; the writer itself verifies the
        # final path and metadata using the file handle.
        if expected.parent.resolve(strict=True) != expected.parent:
            raise LaunchSettingError('unavailable')
        return root, account, expected
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise LaunchSettingError('unavailable') from exc


def _wrapper_prefix():
    if getattr(sys, 'frozen', False):
        # A Store execution alias must first be verified as owned by this
        # package. Existence alone is not proof of ownership.
        raise LaunchSettingError('unavailable')
    root = Path(__file__).resolve().parent.parent
    interpreter = root / '.venv' / 'Scripts' / 'pythonw.exe'
    script = root / 'ELDENRING_Tracker.py'
    if not interpreter.is_file() or not script.is_file():
        raise LaunchSettingError('unavailable')
    return [str(interpreter), str(script), '--steam-wrapper']


def _database():
    path = runtime_paths.database_path('database_setting.db')
    if not path.is_file():
        raise LaunchSettingError('unavailable')
    return path


def _protect(value):
    try:
        import win32crypt
        return win32crypt.CryptProtectData(value, 'Elden Ring PvP Tracker Steam launch', None, None, None, 0)
    except Exception as exc:
        raise LaunchSettingError('unavailable') from exc


def _unprotect(value):
    try:
        import win32crypt
        return win32crypt.CryptUnprotectData(value, None, None, None, 0)[1]
    except Exception as exc:
        raise LaunchSettingError('unavailable') from exc


def _load_state():
    path = _database()
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_TABLE,)).fetchone()
        if not exists:
            return None
        row = db.execute('SELECT payload FROM ' + _TABLE + ' WHERE id=1').fetchone()
    if row is None:
        return None
    state = json.loads(_unprotect(bytes(row[0])).decode('utf-8'))
    if (not isinstance(state, dict)
            or set(state) not in ({'version', 'root', 'account', 'edit'},
                                  {'version', 'root', 'account', 'edit', 'proof'})
            or state['version'] != 1 or not isinstance(state['root'], str)
            or not isinstance(state['account'], str) or not isinstance(state['edit'], dict)):
        raise LaunchSettingError('unavailable')
    return state


def _write_state(state):
    payload = _protect(json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    if not isinstance(payload, bytes) or not payload:
        raise LaunchSettingError('unavailable')
    with closing(sqlite3.connect(_database(), timeout=5)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS ' + _TABLE + ' (id INTEGER PRIMARY KEY CHECK(id=1), payload BLOB NOT NULL)')
        db.execute('INSERT OR REPLACE INTO ' + _TABLE + '(id, payload) VALUES(1, ?)', (payload,))
        db.commit()


def _delete_state():
    with closing(sqlite3.connect(_database(), timeout=5)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_TABLE,)).fetchone():
            db.execute('DELETE FROM ' + _TABLE + ' WHERE id=1')
        db.commit()


def _option(data):
    text, _, _, option = steam_launch_options._find_option(data)
    return None if option is None else (option[4], text[option[2]:option[3]])


def _operation_state(state, config, expected, replacement, enabled):
    """Commit an encrypted full preimage and bind it to this exact edit."""
    next_state = dict(state)
    next_state['proof'] = {
        'path': str(config), 'before': base64.b64encode(expected).decode('ascii'),
        'after_sha256': hashlib.sha256(replacement).hexdigest(), 'enabled': enabled,
    }
    _write_state(next_state)
    return next_state


def _verified_proof(state, root, account, config, expected, replacement, enabled):
    """Re-read the durable journal and prove the entire transformation."""
    try:
        saved = _load_state()
        if saved != state or saved['root'] != str(root) or saved['account'] != account:
            return False
        proof = saved['proof']
        if (not isinstance(proof, dict) or set(proof) != {'path', 'before', 'after_sha256', 'enabled'}
                or proof['path'] != str(config) or proof['enabled'] is not enabled
                or not isinstance(proof['before'], str)
                or base64.b64decode(proof['before'], validate=True) != expected
                or proof['after_sha256'] != hashlib.sha256(replacement).hexdigest()):
            return False
        if enabled:
            transformed, edit = steam_launch_options.prepare_enable(expected, saved['edit']['installed'])
            return (edit == saved['edit'] and transformed == replacement
                    and steam_launch_options.prepare_disable(replacement, edit) == expected)
        return steam_launch_options.prepare_disable(expected, saved['edit']) == replacement
    except (KeyError, TypeError, ValueError, OSError, sqlite3.Error, UnicodeError,
            steam_launch_options.SteamConfigError, LaunchSettingError):
        return False


def _effective(data, state):
    option = _option(data)
    if state is None:
        # Never silently claim ownership of an unjournaled wrapper.
        if option and '--steam-wrapper' in option[0]:
            raise LaunchSettingError('incompatible')
        return False
    edit = state['edit']
    if not isinstance(edit, dict) or set(edit) != {'previous_token', 'installed'}:
        raise LaunchSettingError('unavailable')
    if option and option[0] == edit['installed']:
        return True
    previous = edit['previous_token']
    if (previous is None and option is None) or (option and option[1] == previous):
        return False
    raise LaunchSettingError('incompatible')


def _resolve():
    # The isolated test tracker still sees HKCU's real Steam registry. Never
    # resolve or edit a real Steam account from that instance.
    if os.environ.get('ELDEN_TRACKER_LOCAL_TEST') == '1':
        raise LaunchSettingError('unavailable')
    if not _capable():
        raise LaunchSettingError('not_ready')
    root, account, config = _context()
    _wrapper_prefix()  # fail closed when this build cannot launch the tracker
    state = _load_state()
    if state and (state['root'] != str(root) or state['account'] != account):
        raise LaunchSettingError('incompatible')
    data = config.read_bytes()
    return root, account, config, state, data


def get_status():
    if getattr(sys, 'frozen', False) or os.environ.get('ELDEN_TRACKER_LOCAL_TEST') == '1':
        raise LaunchSettingError('unavailable')
    try:
        with _LOCK:
            if not _capable():
                raise LaunchSettingError('not_ready')
            if _steam_running():
                raise LaunchSettingError('steam_open')
            _, _, _, state, data = _resolve()
            result = _effective(data, state)
            if _steam_running():
                raise LaunchSettingError('steam_open')
            return result
    except LaunchSettingError:
        raise
    except steam_launch_options.SteamConfigError as exc:
        raise LaunchSettingError('incompatible') from exc
    except (OSError, ValueError, TypeError, sqlite3.Error, UnicodeError) as exc:
        raise LaunchSettingError('unavailable') from exc


def set_enabled(enabled):
    if os.environ.get('ELDEN_TRACKER_LOCAL_TEST') == '1' or getattr(sys, 'frozen', False):
        raise LaunchSettingError('unavailable')
    if type(enabled) is not bool:
        raise LaunchSettingError('unavailable')
    try:
        with _LOCK:
            if not _capable():
                raise LaunchSettingError('not_ready')
            if _steam_running():
                raise LaunchSettingError('steam_open')
            root, account, config, state, data = _resolve()
            current = _effective(data, state)
            if current == enabled:
                if not enabled and state is not None:
                    _delete_state()
                return enabled
            if enabled:
                if state is None:
                    option = _option(data)
                    existing = option[0] if option else ''
                    installed = steam_launch_command.compose(existing, _wrapper_prefix())
                    replacement, edit = steam_launch_options.prepare_enable(data, installed)
                    state = {'version': 1, 'root': str(root), 'account': account, 'edit': edit}
                else:
                    replacement, edit = steam_launch_options.prepare_enable(data, state['edit']['installed'])
                    if edit != state['edit']:
                        raise LaunchSettingError('incompatible')
            else:
                replacement = steam_launch_options.prepare_disable(data, state['edit'])

            # The complete original VDF is encrypted and committed before
            # touching Steam. A new proof is saved for every operation.
            state = _operation_state(state, config, data, replacement, enabled)

            def recheck():
                if _steam_running():
                    return True
                current_root, current_account, current_config = _context(verify_file=False)
                if (current_root, current_account, current_config) != (root, account, config):
                    raise LaunchSettingError('incompatible')
                return False

            def recovery_proof(path, expected, after):
                return (path == config and _verified_proof(state, root, account, config,
                                                            expected, after, enabled))

            steam_launch_options.replace_config(config, data, replacement, steam_running=recheck,
                                                recovery_proof=recovery_proof)
            if _steam_running():
                raise LaunchSettingError('steam_open')
            if _context() != (root, account, config):
                raise LaunchSettingError('incompatible')
            actual = config.read_bytes()
            if actual != replacement or _effective(actual, state) != enabled:
                raise LaunchSettingError('incompatible')
            if not enabled:
                _delete_state()
            return enabled
    except LaunchSettingError:
        raise
    except (steam_launch_options.SteamConfigError, steam_launch_command.UnsupportedLaunchOptions) as exc:
        reason = ('not_ready' if str(exc) == 'not_ready' else
                  'steam_open' if str(exc) == 'steam_running_or_unknown' else
                  'incompatible' if str(exc) in ('config_changed', 'path_redirection',
                                                  'recovery_not_verified', 'ambiguous_game_config',
                                                  'launch_options_changed', 'already_enabled_or_unowned',
                                                  'ambiguous_existing_options', 'options_changed',
                                                  'invalid_wrapper', 'options_too_long') else 'unavailable')
        raise LaunchSettingError(reason) from exc
    except (OSError, ValueError, TypeError, sqlite3.Error, UnicodeError) as exc:
        raise LaunchSettingError('unavailable') from exc
