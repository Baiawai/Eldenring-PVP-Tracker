"""Opt-in Windows startup for the companion; never change Steam or capture settings."""
import asyncio
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from application import local_test

TASK_ID = 'EldenRingTrackerGameLauncher'
INSTANCE = r'Local\EldenRingPvPTracker.Instance.v1'
_lock = threading.RLock()
_instance_handle = None
_children = {}


class LauncherError(Exception):
    def __init__(self, reason='unavailable'):
        self.reason = reason
        super().__init__(reason)


def _context():
    from application.runtime_paths import package_family_name
    family = package_family_name()
    root = Path(__file__).resolve().parent.parent
    if family:
        scope = family
        state = Path(os.environ['LOCALAPPDATA']) / 'Packages' / family / 'LocalState' / 'GameLauncher'
        executable = Path(sys.executable).parent / 'EldenRingTrackerLauncher.exe'
    elif not getattr(sys, 'frozen', False):
        scope = 'dev-' + hashlib.sha256(str(root).lower().encode('utf-8')).hexdigest()[:16]
        state = Path(os.environ['LOCALAPPDATA']) / 'Elden Ring PvP Tracker' / 'GameLauncher' / scope
        executable = root / 'build' / 'game-launcher' / 'EldenRingTrackerLauncher.exe'
    else:
        raise LauncherError('unavailable')
    return family, scope, state, executable


def _kernel():
    dll = ctypes.WinDLL('kernel32', use_last_error=True)
    dll.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    dll.CreateMutexW.restype = wintypes.HANDLE
    dll.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    dll.OpenMutexW.restype = wintypes.HANDLE
    dll.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    dll.OpenEventW.restype = wintypes.HANDLE
    dll.SetEvent.argtypes = (wintypes.HANDLE,)
    dll.SetEvent.restype = wintypes.BOOL
    dll.CloseHandle.argtypes = (wintypes.HANDLE,)
    return dll


def _name(scope, suffix):
    return r'Local\EldenRingPvPTracker.GameLauncher.' + scope + '.' + suffix


def _running(scope):
    api = _kernel()
    handle = api.OpenMutexW(0x100000, False, _name(scope, 'Instance'))
    if handle:
        api.CloseHandle(handle)
        return True
    if ctypes.get_last_error() != 2:
        raise LauncherError()
    return False


def _signal(scope, suffix):
    api = _kernel()
    handle = api.OpenEventW(2, False, _name(scope, suffix))
    if handle:
        try:
            if not api.SetEvent(handle):
                raise LauncherError()
        finally:
            api.CloseHandle(handle)


def _configured(state):
    try:
        data = json.loads((state / 'config.json').read_text(encoding='utf-8'))
        if data.get('version') != 1 or type(data.get('enabled')) is not bool:
            raise LauncherError('invalid_configuration')
        return data['enabled']
    except FileNotFoundError:
        return False
    except (ValueError, AttributeError):
        raise LauncherError('invalid_configuration') from None


def _save(state, enabled):
    state.mkdir(parents=True, exist_ok=True)
    temporary = state / 'config.pending'
    temporary.write_text(json.dumps({'version': 1, 'enabled': enabled}), encoding='utf-8')
    os.replace(temporary, state / 'config.json')


def _store_startup(action=None):
    import winrt.runtime
    from winrt.windows.applicationmodel import StartupTask
    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.MULTI_THREADED)
    try:
        async def operation():
            task = await asyncio.wait_for(StartupTask.get_async(TASK_ID), timeout=8)
            if action is False:
                task.disable()
            elif action is True and int(task.state) == 0:
                await asyncio.wait_for(task.request_enable_async(), timeout=8)
            return {0: 'disabled', 1: 'disabled_by_user', 2: 'enabled',
                    3: 'disabled_by_policy', 4: 'enabled_by_policy'}.get(int(task.state), 'unavailable')
        return asyncio.run(operation())
    finally:
        winrt.runtime.uninit_apartment()


def _development_startup(scope, executable, action=None):
    import winreg
    value_name = 'EldenRingTrackerGameLauncher-' + scope
    key_name = r'Software\Microsoft\Windows\CurrentVersion\Run'
    command = subprocess.list2cmdline([str(executable)])
    if len(command) > 260:
        raise LauncherError('unavailable')
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
            stored, kind = winreg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        stored, kind = None, None
    if stored is not None and (stored != command or kind != winreg.REG_SZ):
        raise LauncherError('startup_conflict')
    approved = 'enabled'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run') as key:
            value, kind = winreg.QueryValueEx(key, value_name)
        # Read only: never undo a choice made in Windows Task Manager.
        state = int.from_bytes(value[:4], 'little') if kind == winreg.REG_BINARY and len(value) >= 4 else 0
        approved = {2: 'enabled', 6: 'enabled', 3: 'disabled_by_user',
                    7: 'disabled_by_user'}.get(state, 'unavailable')
    except FileNotFoundError:
        pass
    if action is True:
        if approved != 'enabled':
            return approved
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_name, access=winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
        stored = command
    elif action is False and stored is not None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
        stored = None
    return approved if stored is not None else 'disabled'


def _startup(context, action=None):
    family, scope, _, executable = context
    return _store_startup(action) if family else _development_startup(scope, executable, action)


def _allowed():
    if os.name != 'nt' or local_test.enabled():
        raise LauncherError('unavailable')


def _read_health(state):
    """Windows can briefly deny a read while the helper replaces its status."""
    path = state / 'status.json'
    for attempt in range(4):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (PermissionError, FileNotFoundError):
            if attempt == 3:
                raise
            time.sleep(.02)


def _start(context):
    _, scope, state, executable = context
    if _running(scope):
        return
    if not executable.is_file():
        raise LauncherError('helper_missing')
    started = time.time()
    process = subprocess.Popen([str(executable)], cwd=str(executable.parent),
                               creationflags=subprocess.CREATE_NO_WINDOW,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _children[scope] = process
    for _ in range(50):
        if _running(scope):
            try:
                health_file = state / 'status.json'
                health = _read_health(state)
                if health_file.stat().st_mtime >= started - 0.1 and health.get('reason') != 'launcher_failed':
                    return
            except (OSError, ValueError, AttributeError):
                pass
        if process.poll() is not None:
            _children.pop(scope, None)
            break
        time.sleep(0.1)
    raise LauncherError('helper_stopped')


def _stop(scope):
    _signal(scope, 'Stop')
    for _ in range(60):
        if not _running(scope):
            child = _children.get(scope)
            if child is not None:
                try:
                    child.wait(timeout=1)
                    _children.pop(scope, None)
                except subprocess.TimeoutExpired:
                    pass
            return
        time.sleep(0.1)
    raise LauncherError('helper_stopped')


def get_status():
    _allowed()
    with _lock:
        context = _context()
        _, scope, state, executable = context
        enabled = _configured(state)
        startup = _startup(context)
        running = _running(scope)
        reason = None
        if enabled:
            if startup not in ('enabled', 'enabled_by_policy'):
                reason = startup if startup.startswith('disabled_by_') else 'startup_disabled'
            elif not running:
                reason = 'helper_stopped'
            else:
                try:
                    health = _read_health(state)
                    if health.get('reason') in ('launch_failed', 'detection_unavailable'):
                        reason = health['reason']
                    updated = datetime.fromisoformat(health['updatedUtc'].replace('Z', '+00:00'))
                    if (datetime.now(timezone.utc) - updated).total_seconds() > 90:
                        reason = 'helper_stopped'
                except (OSError, ValueError, AttributeError, KeyError, TypeError):
                    reason = 'helper_stopped'
        if not executable.is_file():
            reason = 'helper_missing'
        return {'enabled': enabled, 'running': running, 'startup_state': startup, 'reason': reason}


def set_enabled(enabled):
    _allowed()
    if type(enabled) is not bool:
        raise LauncherError('invalid_setting')
    with _lock:
        context = _context()
        _, scope, state, executable = context
        if not enabled:
            # Stopping must remain possible even if a package or registration is broken.
            _save(state, False)
            _stop(scope)
            startup = _startup(context, False)
            if startup in ('enabled', 'enabled_by_policy'):
                raise LauncherError('disabled_by_policy')
        else:
            if not executable.is_file():
                raise LauncherError('helper_missing')
            previous = _configured(state)
            old_startup = _startup(context)
            startup = _startup(context, True)
            if startup not in ('enabled', 'enabled_by_policy'):
                raise LauncherError(startup if startup.startswith('disabled_by_') else 'unavailable')
            try:
                _save(state, True)
                _start(context)
            except Exception:
                _save(state, previous)
                if old_startup == 'disabled':
                    _startup(context, False)
                if not previous:
                    _stop(scope)
                raise
        return get_status()


def resume_if_enabled():
    """Called once by the normal entry point, including after a Store update."""
    try:
        _allowed()
        with _lock:
            context = _context()
            if _configured(context[2]) and _startup(context) in ('enabled', 'enabled_by_policy'):
                _start(context)
    except Exception:
        # A failure here must not prevent manual tracking; GET exposes actual state.
        pass


def automatic_launch_allowed():
    """Recheck Windows immediately before an automatic app launch, also if
    the user disabled Startup in Windows while the companion was still alive.
    This guard runs before databases, OCR, notifications or a browser are loaded.
    """
    try:
        _allowed()
        context = _context()
        return _configured(context[2]) and _startup(context) in ('enabled', 'enabled_by_policy')
    except Exception:
        return False


def suppress_current_game():
    if os.name != 'nt' or local_test.enabled():
        return
    try:
        _signal(_context()[1], 'Suppress')
    except Exception:
        pass


def acquire_tracker_instance(automatic=False):
    """Hold the OS handle until process exit, before initializing any databases."""
    global _instance_handle
    if os.name != 'nt' or local_test.enabled():
        return True
    api = _kernel()
    handle = api.CreateMutexW(None, False, INSTANCE)
    error = ctypes.get_last_error()
    if not handle:
        raise LauncherError()
    if error == 183:
        api.CloseHandle(handle)
        if not automatic:
            import webbrowser
            webbrowser.open_new('http://localhost:5000/')
        return False
    _instance_handle = handle
    return True
