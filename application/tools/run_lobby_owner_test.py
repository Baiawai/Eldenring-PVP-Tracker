"""Voluntary, temporary Steam IPC filter test with passive report capture.

Steam must already be running. This tool asks the existing client for the
tracker's normal filter, then asks for the same filter again on exit. A
successful launcher exit is not confirmation that Steam applied a filter.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

try:
    from . import diagnose_lobby_owner as diagnostic
except ImportError:
    import diagnose_lobby_owner as diagnostic


BASE_FILTER = 'BeginAuthSession,EndAuthSession,LeaveLobby,SendClanChatMessage,GetLobbyOwner'
# The experimental function is now part of the tracker's normal filter.
TEST_FILTER = BASE_FILTER


def steam_session():
    """Return verified running Steam identity or None, without starting it."""
    try:
        import ctypes
        import winreg
        import win32api
        import win32con
        import win32process

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            expected = Path(winreg.QueryValueEx(key, 'SteamPath')[0]) / 'steam.exe'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam\ActiveProcess') as key:
            pid = int(winreg.QueryValueEx(key, 'pid')[0])
        if pid <= 0 or not expected.is_file():
            return None
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = ctypes.c_ulong(len(buffer))
            query = ctypes.windll.kernel32.QueryFullProcessImageNameW
            query.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p,
                              ctypes.POINTER(ctypes.c_ulong))
            query.restype = ctypes.c_int
            if not query(int(handle), 0, buffer, ctypes.byref(size)):
                return None
            actual = Path(buffer.value)
            started = win32process.GetProcessTimes(handle)['CreationTime']
        finally:
            handle.Close()
        if os.path.normcase(os.path.realpath(actual)) != os.path.normcase(os.path.realpath(expected)):
            return None
        return (pid, str(started), expected)
    except Exception:
        # pywin32 can raise pywintypes.error, which is not an OSError.
        # Any uncertainty must fail closed instead of launching Steam.
        return None


def error_code(error):
    value = getattr(error, 'winerror', None)
    if not isinstance(value, int) and error.args and isinstance(error.args[0], int):
        value = error.args[0]
    return value if isinstance(value, int) and 0 <= value <= 0xffffffff else None


def request_elevated(expected_session, filter_text):
    """Use Windows consent only after a fresh identity check."""
    if steam_session() != expected_session:
        return 'skipped_session_unavailable_or_changed'
    handle = None
    try:
        import win32con
        import win32event
        import win32process
        from win32com.shell import shell, shellcon
        result = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb='runas',
            lpFile=str(expected_session[2]),
            lpParameters=subprocess.list2cmdline(['-console', '+log_ipc', filter_text]),
            lpDirectory=str(expected_session[2].parent), nShow=win32con.SW_HIDE)
        handle = result.get('hProcess')
        if not handle or win32event.WaitForSingleObject(handle, 15000) != win32event.WAIT_OBJECT_0:
            return 'elevated_delivery_uncertain'
        return ('launcher_exit_zero_elevated' if win32process.GetExitCodeProcess(handle) == 0
                else 'launcher_exit_nonzero_elevated')
    except Exception as error:
        code = error_code(error)
        if code == 1223:
            return 'elevation_refused'
        return ('elevated_delivery_uncertain_os_error_' + str(code)
                if code is not None else 'elevated_delivery_uncertain')
    finally:
        if handle:
            handle.Close()


def request_filter(expected_session, filter_text, allow_elevation=False):
    """Request a filter only for the same verified Steam session.

    Even exit code 0 is only a request outcome. A timeout or interruption may
    mean the command was delivered; callers must still attempt restoration.
    """
    if steam_session() != expected_session:
        return 'skipped_session_unavailable_or_changed'
    try:
        child = subprocess.Popen([str(expected_session[2]), '-console', '+log_ipc', filter_text],
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
    except OSError as error:
        code = error_code(error)
        if code == 740 and allow_elevation:
            print('Windows peut demander une autorisation pour cette commande Steam.', flush=True)
            return request_elevated(expected_session, filter_text)
        return 'not_started_os_error_' + str(code) if code is not None else 'not_started'
    try:
        return 'launcher_exit_zero' if child.wait(timeout=15) == 0 else 'launcher_exit_nonzero'
    except (OSError, subprocess.TimeoutExpired):
        return 'delivery_uncertain'


def request_accepted(result):
    return result in ('launcher_exit_zero', 'launcher_exit_zero_elevated')


def run_capture(log, output, duration, show_identifiers=False, allow_elevation=False):
    session = steam_session()
    if session is None:
        print('Steam fermé ou impossible à vérifier : aucun changement demandé.', file=sys.stderr)
        return 2
    destination = diagnostic.create_private(output)
    local_user_account = diagnostic.read_local_user()
    observation = diagnostic.Observation(show_identifiers=show_identifiers,
                                         local_user_account=local_user_account)
    tail = diagnostic.Tail()
    started_at = diagnostic.now()
    filter_result = 'not_requested'
    restore_result = 'not_requested'
    interrupted = False
    test_requested = False
    capture_error = None
    try:
        if not tail.poll(log, observation.line):
            capture_error = 'log_unavailable_before_request'
        else:
            # Set the latch before launching: Ctrl+C and other errors can occur
            # after Steam receives a command but before a result is available.
            test_requested = True
            filter_result = 'delivery_uncertain'
            filter_result = request_filter(session, TEST_FILTER, allow_elevation=allow_elevation)
            if request_accepted(filter_result):
                print('Commande transmise au lanceur Steam. Le filtre appliqué ne peut pas être confirmé.', flush=True)
                print('Capture en cours : Ctrl+C termine et demande la restauration.', flush=True)
                started = time.monotonic()
                while time.monotonic() - started < duration:
                    tail.poll(log, observation.line)
                    time.sleep(.25)
            else:
                capture_error = 'filter_request_not_confirmed'
    except KeyboardInterrupt:
        interrupted = True
    except Exception:
        capture_error = 'unexpected_capture_error'
    finally:
        if test_requested:
            try:
                restore_result = request_filter(session, BASE_FILTER, allow_elevation=allow_elevation)
            except BaseException:
                # Even a repeated Ctrl+C cannot be reported as a successful
                # restoration. Steam may have received the request.
                restore_result = 'delivery_uncertain'
        if tail.errors and capture_error is None:
            capture_error = 'log_read_errors'
        report = {
            'schema_version': 1,
            'started_at_utc': started_at,
            'ended_at_utc': diagnostic.now(),
            'interrupted': interrupted,
            'filter_request': filter_result,
            'restore_request': restore_result,
            'capture_error': capture_error,
            'limits': ('Only requests are reported; launcher exit zero does not confirm the filter. '
                       'Witness events do not prove GetLobbyOwner is enabled. '
                       'An absent call is inconclusive; the lobby owner is not necessarily the world host. '
                       'Aliases are local to this report. Times are observation times. '
                       'The local account is a registry snapshot taken at startup and can become stale '
                       'after a Steam account switch.'),
            'local_user_comparison': 'available' if local_user_account is not None else 'unavailable',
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
    if request_accepted(restore_result):
        print('Restauration demandée à Steam ; son application reste à vérifier.', flush=True)
    elif test_requested:
        print('Restauration non confirmée : vérifier le filtre habituel du tracker.', file=sys.stderr, flush=True)
    if capture_error:
        print('Capture incomplète ; consulter le résultat du diagnostic.', file=sys.stderr, flush=True)
    return 0 if (not capture_error and request_accepted(filter_result)
                 and request_accepted(restore_result)) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--duration', default=3600, type=int)
    parser.add_argument('--show-identifiers', action='store_true',
                        help='Afficher les SteamID64 propriétaires dans cette console uniquement')
    parser.add_argument('--allow-elevation', action='store_true',
                        help='Autoriser une demande de consentement Windows si Steam est élevé')
    args = parser.parse_args(argv)
    if not 1 <= args.duration <= 86400:
        parser.error('duration must be from 1 to 86400 seconds')
    output = args.output.resolve()
    if output == diagnostic.REPO or diagnostic.REPO in output.parents or output == args.log.resolve():
        parser.error('output must be new, outside the repository and distinct from the log')
    if args.show_identifiers:
        print('Attention : cette console affichera les SteamID64 des propriétaires.', flush=True)
    if args.allow_elevation:
        print('Windows peut demander une autorisation pour chaque demande, y compris la restauration.', flush=True)
    try:
        return run_capture(args.log, output, args.duration, args.show_identifiers, args.allow_elevation)
    except Exception:
        print('Impossible de créer le rapport privé ; aucun autre détail affiché.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
