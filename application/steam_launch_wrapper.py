"""Experimental process relay; this module never configures Steam.

The caller provides an already-tokenized command, exactly as received from
Steam. Compatibility with Steam, the packaged build and anti-cheat requires a
real installation test and is not established by the isolated process tests.
"""
from pathlib import Path
import re
import socket
import subprocess
import sys


def tracker_target(*, frozen=None, family=None, project=None, windows_directory=None):
    """Select the current build without storing a versioned WindowsApps path."""
    frozen = bool(getattr(sys, 'frozen', False)) if frozen is None else frozen
    if frozen:
        if family is None:
            from application.runtime_paths import package_family_name
            family = package_family_name()
        if not isinstance(family, str) or not re.fullmatch(r'[A-Za-z0-9._-]+', family):
            raise ValueError('package_identity_unavailable')
        if windows_directory is None:
            # Resolve the real Windows directory rather than trusting PATH or
            # the current directory supplied by the game launcher.
            import ctypes
            buffer = ctypes.create_unicode_buffer(32768)
            length = ctypes.windll.kernel32.GetWindowsDirectoryW(buffer, len(buffer))
            if not length or length >= len(buffer):
                raise OSError('windows_directory_unavailable')
            windows_directory = buffer.value
        explorer = str(Path(windows_directory) / 'explorer.exe')
        return [explorer, 'shell:AppsFolder\\' + family + '!Tracker'], None
    root = Path(project) if project is not None else Path(__file__).resolve().parent.parent
    interpreter = root / '.venv' / 'Scripts' / 'pythonw.exe'
    return [str(interpreter), '-m', 'application.tools.development_launcher'], str(root)


def tracker_port_occupied(port=5000):
    """Fail closed on an inaccessible or unexpected listener state."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(('127.0.0.1', port))
        return False
    except OSError:
        return True


def relay(game_command, tracker_command=None, tracker_cwd=None, *, popen=subprocess.Popen, occupied=None):
    """Start the game, request the tracker independently, and relay exit status."""
    if not isinstance(game_command, (tuple, list)) or not game_command:
        raise ValueError('missing_game_command')
    if not isinstance(game_command[0], str) or not game_command[0] or '\x00' in game_command[0]:
        raise ValueError('invalid_executable')
    game = popen(list(game_command), shell=False)
    try:
        check_occupied = tracker_port_occupied if occupied is None else occupied
        if not check_occupied():
            if tracker_command is None:
                tracker_command, tracker_cwd = tracker_target()
            popen(list(tracker_command), cwd=tracker_cwd, shell=False,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except Exception:
        # A tracker launch problem must not prevent the game from running.
        pass
    return game.wait()
