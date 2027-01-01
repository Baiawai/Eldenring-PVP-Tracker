"""Start the local development site and tracker without replacing a running instance."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import webbrowser
import ctypes
from ctypes import wintypes
from contextlib import contextmanager
from urllib.parse import urlsplit

from application import local_test
from application.runtime_paths import data_dir

PROJECT = Path(__file__).resolve().parents[2]
SITE = PROJECT.parent / 'Eldenring-PVP-WebSite'
SITE_URL = 'http://127.0.0.1:8000'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


@contextmanager
def launcher_lock():
    """Serialize close double-clicks until the first tracker starts listening."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, True, 'Local\\EldenRingPvPTrackerDevelopmentLauncher')
    if not handle:
        raise OSError('Could not acquire launcher lock')
    acquired = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    try:
        yield acquired
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def configured_local_site():
    try:
        origin = local_test.development_origin(PROJECT / 'leaderboard-config.json', data_dir(),
                                               isolated=local_test.enabled())
        parsed = urlsplit(origin or '')
        return (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost')
                and parsed.port == 8000 and not parsed.path)
    except (KeyError, OSError, TypeError, ValueError):
        return False


def _powershell_list(script):
    script = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
''' + script
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', script],
                            capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=20, creationflags=NO_WINDOW, check=True)
    values = json.loads(result.stdout.lstrip('\ufeff'))
    if not isinstance(values, list):
        raise ValueError('Invalid PowerShell response')
    return values


def listeners(port):
    """Read listener identities without touching their processes or application data."""
    return _powershell_list(r'''
$null = Get-Command Get-NetTCPConnection -ErrorAction Stop
$items = @(Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue)
$rows = @($items | ForEach-Object {
    $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess)
    [PSCustomObject]@{ address = $_.LocalAddress; executable = $p.ExecutablePath; command = $p.CommandLine }
})
ConvertTo-Json -InputObject $rows -Compress
''' % port)


def expected_site(rows, site=SITE):
    if len(rows) != 1 or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    executable = row.get('executable') or ''
    command = (row.get('command') or '').replace('/', '\\').lower()
    site_prefix = str(site).replace('/', '\\').rstrip('\\').lower() + '\\'
    return (row.get('address') == '127.0.0.1'
            and Path(executable).name.lower() == 'php.exe'
            and site_prefix in command
            and re.search(r'(?:^|\s)-s\s+127\.0\.0\.1:8000(?:\s|$)', command) is not None
            and re.search(r'\\server\.php(?:["\s]|$)', command) is not None)


def start_site():
    script = SITE / 'scripts' / 'start-local-site.ps1'
    if not script.is_file():
        raise FileNotFoundError('Le script du site local est introuvable.')
    subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                   cwd=SITE, capture_output=True, timeout=90, creationflags=NO_WINDOW, check=True)


def site_start_error(error):
    """Give a useful local diagnostic without printing subprocess output or secrets."""
    if isinstance(error, subprocess.TimeoutExpired):
        return "Le démarrage du site local a dépassé le délai d'attente."
    if isinstance(error, subprocess.CalledProcessError):
        # Only display known, fixed messages: PowerShell output may contain paths or secrets.
        output = error.output or b''
        stderr = error.stderr or b''
        if isinstance(output, bytes):
            output = output.decode('utf-8', errors='replace')
        if isinstance(stderr, bytes):
            stderr = stderr.decode('utf-8', errors='replace')
        details = output + '\n' + stderr
        known_errors = (
            ('Le PHP local du site est introuvable', 'Aucun PHP compatible avec le site local n’a été trouvé. Vérifiez son installation et ses extensions.'),
            ('Composer du site local sont introuvables', 'Les dépendances Composer du site local sont introuvables.'),
            ('Le port 8000 est d', 'Le port 8000 était déjà occupé lors du démarrage du site.'),
            ('Un autre serveur occupe le port 8000', 'Un autre serveur a occupé le port 8000 pendant le démarrage.'),
            ("Le serveur local n'a pas démarré sur le port 8000.", "Le serveur local n'a pas démarré sur le port 8000."),
        )
        for marker, message in known_errors:
            if marker in details:
                return message
        return f"Le script de démarrage du site local a échoué (code {error.returncode})."
    if isinstance(error, FileNotFoundError):
        return "Le script ou un programme nécessaire au démarrage du site local est introuvable."
    if isinstance(error, PermissionError):
        return "Windows a refusé l'accès à un fichier nécessaire au démarrage du site local."
    if isinstance(error, ValueError):
        return "La vérification des processus réseau a renvoyé une réponse invalide."
    return "Windows n'a pas permis de démarrer ou de vérifier le site local."


def _runs_tracker(command):
    """Only Python's entry point counts, never inline code or a script's arguments."""
    from win32api import CommandLineToArgv

    args = iter(CommandLineToArgv(command)[1:])
    for arg in args:
        if arg in ('-W', '-X', '--check-hash-based-pycs'):
            next(args, None)
            continue
        if arg.startswith(('-W', '-X')) or re.fullmatch(r'-[bBdEiIOPqsSuvx]+', arg):
            continue
        if arg == '-m':
            tracker = next(args, '').casefold() == 'eldenring_tracker'
        else:
            if arg == '--':
                arg = next(args, '')
            elif arg.startswith('-'):
                return False
            tracker = Path(arg).name.casefold() == 'eldenring_tracker.py'
        # These entry points exit before the tracker starts its server.
        return tracker and next(args, None) not in ('--ocr-worker', '--wgc-worker', '--steam-wrapper')
    return False


def tracker_process_running():
    commands = _powershell_list(r'''
$commands = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like '*ELDENRING_Tracker*' } |
    Select-Object -ExpandProperty CommandLine)
ConvertTo-Json -InputObject $commands -Compress
''')
    if not all(isinstance(command, str) and command for command in commands):
        raise ValueError('Invalid process response')
    return any(_runs_tracker(command) for command in commands)


def launch_tracker(*, offline=False):
    pythonw = PROJECT / '.venv' / 'Scripts' / 'pythonw.exe'
    if not pythonw.is_file():
        raise FileNotFoundError('Python du tracker est introuvable dans .venv.')
    environment = os.environ.copy()
    if offline:
        environment['ELDEN_TRACKER_OFFLINE'] = '1'
    process = subprocess.Popen([str(pythonw), str(PROJECT / 'ELDENRING_Tracker.py')],
                               cwd=PROJECT, creationflags=NO_WINDOW, close_fds=True, env=environment)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', 5000), timeout=0.5):
                return
        except OSError:
            if process.poll() is not None:
                raise OSError('Tracker stopped during startup')
            time.sleep(0.25)
    raise OSError('Tracker still starting; check its process before retrying')


def _start():
    offline = False
    failed = False
    try:
        if not configured_local_site():
            print("Configuration invalide : le tracker doit cibler le site local sur le port 8000.")
            offline = failed = True
        else:
            try:
                site_rows = listeners(8000)
                if not site_rows:
                    print('Démarrage du site local...')
                    start_site()
                    site_rows = listeners(8000)
                if not expected_site(site_rows):
                    print("Le port 8000 est occupé par un serveur différent ou non identifiable.")
                    offline = failed = True
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(site_start_error(error))
                offline = failed = True
        if not offline:
            try:
                if not webbrowser.open(SITE_URL):
                    raise OSError('Browser unavailable')
            except (OSError, webbrowser.Error):
                print("Le site local est démarré, mais le navigateur n'a pas pu être ouvert.")
                failed = True
        if listeners(5000):
            print("Le port 5000 est déjà occupé. Aucun second tracker n'a été lancé.")
            print("Si le tracker est ouvert, utilisez son icône de notification. "
                  "Pour changer de session, quittez-le après le combat puis relancez ce fichier.")
            return 2
        if tracker_process_running():
            print("Le tracker est déjà en cours de démarrage. Aucun second tracker n'a été lancé.")
            return 2
        if offline:
            print("Le tracker démarre hors ligne pour cette session ; corrigez le problème puis relancez-le.")
        launch_tracker(offline=offline)
        return 1 if failed else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Impossible de démarrer ou d'identifier le site local ou le tracker. Vérifiez leurs dossiers et les ports 8000 et 5000.")
        return 1


def main():
    try:
        with launcher_lock() as acquired:
            if not acquired:
                print("Un autre lancement du tracker est déjà en cours. Patientez avant de réessayer.")
                return 2
            return _start()
    except OSError:
        print("Impossible de vérifier si un autre lancement du tracker est en cours.")
        return 1


if __name__ == '__main__':
    sys.exit(main())
