"""Check for updates offered by Microsoft Store to the installed Store package."""
import asyncio
import logging
import math
import threading
import time
from datetime import datetime
from typing import NamedTuple, Optional

from flask import jsonify, render_template

from application.browser_language import browser_language
from application import local_test
from application.runtime_paths import FROZEN, data_dir
from application.version import APP_VERSION

STORE_FAMILY = 'Baiawai.EldenRingPvPTracker_edd608y7v4rk6'
STORE_URL = 'ms-windows-store://pdp/?productid=9P7J2LSRPPTF'
_REQUIRED = False
_PENDING = False
_AVAILABLE_VERSION = None
_AVAILABLE_VERSION_SOURCE = None
_METADATA_STARTED = False
_METADATA_LOOKUP_PENDING = False
_STATE_LOCK = threading.Lock()
_CHECK_LOCK = threading.Lock()
_PERIODIC_START_LOCK = threading.Lock()
_PERIODIC_STARTED = False
_PENDING_WAKE = threading.Event()
_DIAGNOSTIC_LOCK = threading.Lock()
_LAST_DIAGNOSTIC = 0.0
_LOGGER = logging.getLogger(__name__)
_INSTALL_LOCK = threading.Lock()
_INSTALL_STATUS = {'state': 'idle', 'progress': None}
_INSTALL_ACTIVE_STATES = ('preparing', 'checking', 'waiting', 'downloading', 'installing')


def _record_check_failure(stage, error):
    """Keep bounded local diagnostics without recording account or network data."""
    global _LAST_DIAGNOSTIC
    now = time.monotonic()
    with _DIAGNOSTIC_LOCK:
        if _LAST_DIAGNOSTIC and now - _LAST_DIAGNOSTIC < 1800:
            return
        _LAST_DIAGNOSTIC = now
    code = getattr(error, 'hresult', None)
    detail = type(error).__name__
    if isinstance(code, int):
        detail += f' (HRESULT 0x{code & 0xffffffff:08X})'
    _LOGGER.warning('Microsoft Store update check failed (%s): %s', stage, detail)
    try:
        directory = data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / 'tracker-errors.log').open('a', encoding='utf-8') as log:
            log.write(f'{datetime.now().isoformat(timespec="seconds")} - Store update check ({stage}): {detail}\n')
    except (OSError, KeyError):
        _LOGGER.warning('Unable to save Microsoft Store update diagnostic')


def _mark_pending(result):
    """Retain a confirmed update until it is safe to require it."""
    global _PENDING, _AVAILABLE_VERSION, _AVAILABLE_VERSION_SOURCE
    with _STATE_LOCK:
        if _REQUIRED:
            return
        _PENDING = True
        _AVAILABLE_VERSION = result.version
        _AVAILABLE_VERSION_SOURCE = 'store' if result.version else None
    _PENDING_WAKE.set()
    if result.version is None:
        _start_indicative_version_lookup()


class _StoreUpdateResult(NamedTuple):
    available: bool
    version: Optional[str]

    def __bool__(self):
        return self.available


def _normalize_result(value):
    # Preserve compatibility with callers and tests returning only a boolean.
    if isinstance(value, _StoreUpdateResult):
        return value
    return _StoreUpdateResult(bool(value), None)


def _newer_version_text(value):
    """Accept only a canonical numeric version newer than this installation."""
    if not isinstance(value, str):
        return None
    pieces = value.split('.')
    if len(pieces) != 4 or any(not p.isascii() or not p.isdigit() or len(p) > 5 for p in pieces):
        return None
    try:
        parsed = tuple(int(part) for part in pieces)
        installed = tuple(int(part) for part in APP_VERSION.split('.'))
    except (TypeError, ValueError):
        return None
    if len(installed) != 4 or any(part > 65535 for part in parsed) or parsed <= installed:
        return None
    return '.'.join(str(part) for part in parsed)


def _start_indicative_version_lookup():
    """Ask the optional private provider once, after Store confirmation only."""
    global _METADATA_STARTED, _METADATA_LOOKUP_PENDING
    if local_test.public_transport_blocked():
        return False
    with _STATE_LOCK:
        if not (_REQUIRED or _PENDING) or _AVAILABLE_VERSION is not None or _METADATA_STARTED:
            return False
        _METADATA_STARTED = True
        _METADATA_LOOKUP_PENDING = True

    def lookup():
        global _AVAILABLE_VERSION, _AVAILABLE_VERSION_SOURCE, _METADATA_LOOKUP_PENDING
        version = None
        try:
            if not local_test.public_transport_blocked():
                from application._private_store_version import fetch_version
                version = _newer_version_text(fetch_version(APP_VERSION, timeout=3.0))
        except Exception:
            # This optional provider never determines Store availability.
            pass
        finally:
            with _STATE_LOCK:
                if (_REQUIRED or _PENDING) and _AVAILABLE_VERSION is None and version:
                    _AVAILABLE_VERSION = version
                    _AVAILABLE_VERSION_SOURCE = 'site'
                _METADATA_LOOKUP_PENDING = False

    try:
        threading.Thread(target=lookup, name='store-update-version', daemon=True).start()
    except Exception:
        with _STATE_LOCK:
            _METADATA_LOOKUP_PENDING = False
        return False
    return True


def _is_store_package(package):
    """A frozen executable alone is not evidence of Store distribution."""
    return (int(package.signature_kind) == 3 and
            package.id.family_name.casefold() == STORE_FAMILY.casefold())


def _main_package_update(package, updates):
    """Keep only updates for our package and select the highest known version."""
    if not _is_store_package(package):
        return _StoreUpdateResult(False, None)
    family = package.id.family_name.casefold()
    found = False
    highest = None
    try:
        installed = tuple(int(part) for part in APP_VERSION.split('.'))
        if len(installed) != 4 or any(not 0 <= part <= 65535 for part in installed):
            installed = None
    except (TypeError, ValueError):
        installed = None
    for update in updates:
        try:
            identity = update.package.id
            if identity.family_name.casefold() != family:
                continue
        except (AttributeError, TypeError):
            continue
        found = True
        try:
            version = identity.version
            parts = (version.major, version.minor, version.build, version.revision)
            if any(type(part) is not int or not 0 <= part <= 65535 for part in parts):
                continue
        except (AttributeError, TypeError, ValueError):
            continue
        # StorePackageUpdate.Package can identify the installed package rather
        # than the offered build. Never present that as the newer version.
        if installed is None or parts <= installed:
            continue
        if highest is None or parts > highest:
            highest = parts
    return _StoreUpdateResult(found, '.'.join(str(part) for part in highest) if highest is not None else None)


def _has_main_package_update(package, updates):
    return bool(_main_package_update(package, updates))


def _matching_package_updates(package, updates):
    """Only pass updates for this Store-signed application to the Store API."""
    if not _is_store_package(package):
        return []
    family = package.id.family_name.casefold()
    matches = []
    for update in updates:
        try:
            if update.package.id.family_name.casefold() == family:
                matches.append(update)
        except (AttributeError, TypeError):
            continue
    return matches


def get_install_status():
    with _INSTALL_LOCK:
        return dict(_INSTALL_STATUS)


def install_active():
    with _INSTALL_LOCK:
        return _INSTALL_STATUS['state'] in _INSTALL_ACTIVE_STATES


def _set_install_status(state, progress=None):
    with _INSTALL_LOCK:
        _INSTALL_STATUS.update(state=state, progress=progress)


def _install_progress(status, multiple=False):
    """Expose only phases and progress actually reported by the Store."""
    try:
        state = int(status.package_update_state)
    except (AttributeError, TypeError, ValueError):
        return
    if state == 0:
        # A package may report Pending after another has begun downloading.
        # Never let that callback replace a more advanced or terminal state.
        with _INSTALL_LOCK:
            if _INSTALL_STATUS['state'] in ('checking', 'waiting'):
                _INSTALL_STATUS.update(state='waiting', progress=None)
    elif state in (1, 2):
        try:
            # The per-package figure combines download and deployment (80/20).
            # The total covers downloads only; Store provides no overall
            # installation percentage, even when there is just one package.
            if state == 2:
                value = float('nan')
            else:
                value = float(status.total_download_progress)
            progress = max(0, min(100, round(value * 100))) if math.isfinite(value) else None
        except (AttributeError, TypeError, ValueError, OverflowError):
            progress = None
        with _INSTALL_LOCK:
            if _INSTALL_STATUS['state'] in _INSTALL_ACTIVE_STATES:
                _INSTALL_STATUS.update(state='downloading' if state == 1 else 'installing', progress=progress)
    # Completion is determined by the overall result, not one package status.


async def _install_updates(context, package):
    # Store initialization is complete; the following request can take time
    # and may return Store-cached information rather than a live network result.
    with _INSTALL_LOCK:
        if _INSTALL_STATUS['state'] == 'preparing':
            _INSTALL_STATUS.update(state='checking', progress=None)
    updates = await asyncio.wait_for(
        context.get_app_and_optional_store_package_updates_async(), timeout=30)
    matches = _matching_package_updates(package, updates)
    if not matches:
        return 'unavailable'
    from application import store_update_confirmation
    store_update_confirmation.mark_requested()
    # The Store may take time to start reporting progress or ask for consent.
    # The request is about to be made, but we cannot know what causes a wait.
    with _INSTALL_LOCK:
        if _INSTALL_STATUS['state'] == 'checking':
            _INSTALL_STATUS.update(state='waiting', progress=None)
    operation = context.request_download_and_install_store_package_updates_async(matches)
    # Keep a Python reference to the delegate for the lifetime of the native
    # operation, even if the projection's event registration changes.
    def report_progress(_operation, status):
        _install_progress(status, multiple=len(matches) > 1)
    operation.progress = report_progress
    result = await operation
    overall = int(result.overall_state)
    if overall == 3:
        return 'completed'
    if overall == 4:
        return 'canceled'
    return 'error'


def _run_store_install():
    """Use a window on a dedicated STA for Store consent and progress callbacks."""
    import pythoncom
    import win32api
    import win32gui
    import winrt.runtime
    import winrt.windows.foundation
    import winrt.windows.foundation.collections
    import winrt.windows.storage.streams
    from winrt.runtime.interop import initialize_with_window
    from winrt.windows.applicationmodel import Package
    from winrt.windows.services.store import StoreContext
    from application import store_restart

    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.SINGLE_THREADED)
    hwnd = None
    context = None
    restart_registered = False
    package = None
    try:
        try:
            package = Package.current
        except OSError:
            return 'unavailable'
        if not _is_store_package(package):
            return 'unavailable'
        # Registration is best-effort: Store installation remains available if
        # Windows cannot promise to relaunch this process.
        restart_registered = store_restart.register()
        hwnd = win32gui.CreateWindowEx(0, 'STATIC', '', 0, 0, 0, 0, 0,
                                      0, 0, win32api.GetModuleHandle(None), None)
        context = StoreContext.get_default()
        initialize_with_window(context, hwnd)

        async def pump_messages():
            while True:
                pythoncom.PumpWaitingMessages()
                await asyncio.sleep(0.05)

        async def install():
            pump = asyncio.create_task(pump_messages())
            try:
                return await _install_updates(context, package)
            finally:
                pump.cancel()
                try:
                    await pump
                except asyncio.CancelledError:
                    pass

        return asyncio.run(install())
    finally:
        if restart_registered:
            store_restart.unregister()
        context = None
        package = None
        if hwnd:
            win32gui.DestroyWindow(hwnd)
        winrt.runtime.uninit_apartment()


def start_install():
    """Start at most one user-requested Store operation after tracking stops."""
    if not FROZEN or not is_required():
        return False
    with _INSTALL_LOCK:
        if _INSTALL_STATUS['state'] in (*_INSTALL_ACTIVE_STATES, 'completed'):
            return False
        _INSTALL_STATUS.update(state='preparing', progress=None)

    def worker():
        from application import store_update_confirmation
        try:
            state = _run_store_install()
            if state not in ('completed', 'canceled', 'unavailable', 'error'):
                state = 'error'
            if state != 'completed':
                store_update_confirmation.clear_request()
            _set_install_status(state, 100 if state == 'completed' else None)
        except Exception as error:
            store_update_confirmation.clear_request()
            _record_check_failure('install', error)
            _set_install_status('error')

    try:
        threading.Thread(target=worker, name='store-update-install', daemon=True).start()
    except Exception:
        _set_install_status('error')
        return False
    return True


def _query_store_update():
    # Desktop Bridge apps must associate StoreContext with a window owned by
    # the thread making the request, even though this application has no GUI.
    import win32api
    import win32gui
    import winrt.runtime
    import winrt.windows.foundation
    import winrt.windows.foundation.collections
    import winrt.windows.storage.streams
    from winrt.runtime.interop import initialize_with_window
    from winrt.windows.applicationmodel import Package
    from winrt.windows.services.store import StoreContext

    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.SINGLE_THREADED)
    hwnd = None
    package = None
    context = None
    try:
        package = Package.current
        if not _is_store_package(package):
            return False
        hwnd = win32gui.CreateWindowEx(0, 'STATIC', '', 0, 0, 0, 0, 0,
                                      0, 0, win32api.GetModuleHandle(None), None)
        context = StoreContext.get_default()
        initialize_with_window(context, hwnd)

        async def query():
            operation = context.get_app_and_optional_store_package_updates_async()
            updates = await asyncio.wait_for(operation, timeout=8)
            return _main_package_update(package, updates)

        return asyncio.run(query())
    finally:
        context = None
        package = None
        if hwnd:
            win32gui.DestroyWindow(hwnd)
        winrt.runtime.uninit_apartment()


def check_at_start(timeout=10):
    """Bound startup time; an unavailable Store must never prevent offline use."""
    global _REQUIRED, _PENDING, _AVAILABLE_VERSION, _AVAILABLE_VERSION_SOURCE
    if is_required():
        return True
    if not FROZEN:
        return False
    result = []
    finished = threading.Event()

    def check():
        try:
            # A timed-out Store call can outlive its caller. Never overlap it
            # with a later periodic check, even if the native API gets stuck.
            if not _CHECK_LOCK.acquire(blocking=False):
                return
            try:
                value = _normalize_result(_query_store_update())
                result.append(value)
                if value:
                    _mark_pending(value)
            finally:
                _CHECK_LOCK.release()
        except Exception as error:
            _record_check_failure('startup', error)
        finally:
            finished.set()

    threading.Thread(target=check, name='store-update-check', daemon=True).start()
    completed = finished.wait(timeout)
    if not completed:
        _record_check_failure('startup', TimeoutError())
    if completed and result and result[0]:
        with _STATE_LOCK:
            _REQUIRED = True
            _PENDING = False
            if result[0].version:
                _AVAILABLE_VERSION = result[0].version
                _AVAILABLE_VERSION_SOURCE = 'store'
    return is_required()


def is_required():
    with _STATE_LOCK:
        return _REQUIRED


def is_pending():
    """A Store update is confirmed, but an active fight may still finish."""
    with _STATE_LOCK:
        return _PENDING


def available_version():
    """Return the displayed version, which may be indicative; see its source."""
    with _STATE_LOCK:
        return _AVAILABLE_VERSION


def get_version_status():
    """Display-only status; this endpoint never triggers a network request."""
    with _STATE_LOCK:
        if not (_REQUIRED or _PENDING):
            return {'available_version': None, 'version_source': None, 'lookup_pending': False}
        return {'available_version': _AVAILABLE_VERSION,
                'version_source': _AVAILABLE_VERSION_SOURCE,
                'lookup_pending': _METADATA_LOOKUP_PENDING}


def _check_periodic_once():
    """Detect an update without blocking the caller on an overlapping query."""
    if not FROZEN:
        return False
    with _STATE_LOCK:
        if _REQUIRED or _PENDING:
            return True
    if not _CHECK_LOCK.acquire(blocking=False):
        return False
    try:
        try:
            result = _normalize_result(_query_store_update())
        except Exception as error:
            _record_check_failure('periodic', error)
            return False
    finally:
        _CHECK_LOCK.release()
    if result:
        _mark_pending(result)
    return bool(result)


def _periodic_worker(interval, prepare_block, stop_event):
    global _PENDING, _REQUIRED
    while not stop_event.is_set():
        if not is_pending():
            _PENDING_WAKE.wait(interval)
            _PENDING_WAKE.clear()
        if stop_event.is_set():
            return
        if is_required():
            return
        if not _check_periodic_once():
            continue
        failure_logged = False
        while is_pending() and not is_required():
            try:
                ready = bool(prepare_block())
                failure_logged = False
            except Exception:
                ready = False
                if not failure_logged:
                    _LOGGER.exception('Unable to prepare the required Store update')
                    failure_logged = True
            if ready:
                with _STATE_LOCK:
                    if _PENDING:
                        _REQUIRED = True
                        _PENDING = False
                return
            if stop_event.wait(1):
                return


def start_periodic_check(interval=600, prepare_block=None):
    """Start one background Store checker; never affect non-Store dev runs."""
    global _PERIODIC_STARTED
    if not FROZEN:
        return False
    if not callable(prepare_block):
        raise ValueError('A Store update preparation callback is required')
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval <= 0:
        raise ValueError('Invalid Store update interval')
    with _PERIODIC_START_LOCK:
        if _PERIODIC_STARTED or is_required():
            return False
        thread = threading.Thread(target=_periodic_worker,
                                  args=(interval, prepare_block, threading.Event()),
                                  name='store-update-periodic', daemon=True)
        thread.start()
        _PERIODIC_STARTED = True
    return True


def gate_response(request, selected_language, all_packs):
    """Prevent local operations when a Store update has been confirmed."""
    if (not _REQUIRED or request.path.startswith('/static/') or request.path == '/exit' or
            (request.path in ('/store-update-status', '/store-update-install-status') and request.method == 'GET') or
            (request.path == '/store-update-install' and request.method == 'POST')):
        return None
    if request.path == '/' and request.method in ('GET', 'HEAD'):
        try:
            language = selected_language()
        except Exception:
            language = None
        if not language:
            language = browser_language(request.accept_languages)
        pack = all_packs().get(language, {})
        text = pack.get('modern', {})
        french = language == 'fra'
        status = get_version_status()
        return render_template('store-update.html',
            language='fr' if french else pack.get('html_lang', 'en'),
            title=text.get('store_update_title', 'Mise à jour requise' if french else 'Update required'),
            message=text.get('store_update_message', 'Une nouvelle version est disponible. Mettez le tracker à jour depuis le Microsoft Store pour continuer.' if french else 'A new version is available. Update the tracker in Microsoft Store to continue.'),
            instruction=text.get('store_update_instruction', 'Le bouton ouvre le Microsoft Store et ferme le tracker. Installez la mise à jour, puis relancez le tracker.' if french else 'The button opens Microsoft Store and closes the tracker. Install the update, then restart the tracker.'),
            action=text.get('store_update_action', 'Ouvrir le Microsoft Store' if french else 'Open Microsoft Store'),
            current_version=APP_VERSION,
            available_version=status['available_version'],
            available_version_source=status['version_source'],
            current_version_label=text.get('store_update_current_version', 'Version actuelle' if french else 'Installed version'),
            new_version_label=text.get('store_update_new_version', 'Nouvelle version' if french else 'New version'),
            unavailable_label=text.get('store_update_version_unavailable', 'Indisponible' if french else 'Unavailable'),
            indicative_version_label=text.get('store_update_latest_published_indicative', 'Dernière version publiée (indicative)' if french else 'Latest published version (indicative)'),
            direct_action=text.get('store_update_direct_action', 'Mettre à jour' if french else 'Update now'),
            direct_instruction=text.get('store_update_direct_instruction', 'Windows peut demander deux confirmations, puis fermer le tracker. Il peut se relancer automatiquement ; sinon, ouvrez-le depuis le menu Démarrer.' if french else 'Windows may ask for two confirmations, then close the tracker. It may restart automatically; otherwise, open it from the Start menu.'),
            direct_disconnected=text.get('store_update_direct_disconnected', 'La connexion au tracker est interrompue. L’installation est peut-être en cours. Windows peut le relancer automatiquement ; sinon, ouvrez-le depuis le menu Démarrer.' if french else 'Connection to the tracker was lost. Installation may still be in progress. Windows may restart it automatically; otherwise, open it from the Start menu.'),
            direct_preparing=text.get('store_update_direct_preparing', 'Préparation de la mise à jour…' if french else 'Preparing the update…'),
            direct_checking=text.get('store_update_direct_checking', 'Recherche de la mise à jour…' if french else 'Checking for the update…'),
            direct_waiting=text.get('store_update_direct_waiting', 'En attente de Microsoft Store… Si une fenêtre de confirmation apparaît, acceptez-la pour continuer.' if french else 'Waiting for Microsoft Store… If a confirmation window appears, accept it to continue.'),
            direct_downloading=text.get('store_update_direct_downloading', 'Téléchargement…' if french else 'Downloading…'),
            direct_download_wait=text.get('store_update_direct_download_wait', 'Microsoft Store démarre le téléchargement… Cela peut prendre quelques instants.' if french else 'Microsoft Store is starting the download… This may take a few moments.'),
            direct_installing=text.get('store_update_direct_installing', 'Installation…' if french else 'Installing…'),
            direct_completed=text.get('store_update_direct_completed', 'Mise à jour terminée. Fermez le tracker, puis relancez-le depuis le menu Démarrer.' if french else 'Update completed. Close the tracker, then reopen it from the Start menu.'),
            direct_close=text.get('store_update_direct_close', 'Fermer le tracker' if french else 'Close the tracker'),
            direct_error=text.get('store_update_direct_error', 'La mise à jour a échoué.' if french else 'The update failed.'),
            direct_canceled=text.get('store_update_direct_canceled', 'Mise à jour annulée.' if french else 'Update canceled.'),
            direct_unavailable=text.get('store_update_direct_unavailable', 'Mise à jour indisponible.' if french else 'Update unavailable.'),
            direct_retry=text.get('store_update_direct_retry', 'Réessayer' if french else 'Try again'),
            store_url=STORE_URL)
    return jsonify(error='store_update_required'), 423
