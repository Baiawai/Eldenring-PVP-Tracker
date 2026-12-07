"""Create explicitly requested Windows shortcuts without replacing user files."""
import os
import sys
import tempfile
from pathlib import Path

from flask import jsonify, request

from application import local_test
from application import runtime_paths


class ShortcutUnavailable(Exception):
    pass


def _create_shell_link(destination, target, *, packaged=False, working_dir=None, icon=None):
    """Use a Shell PIDL for packaged apps so updates do not change the target."""
    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    try:
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        if packaged:
            pidl, _ = shell.SHParseDisplayName(target, 0)
            link.SetIDList(pidl)
        else:
            link.SetPath(str(target))
            if working_dir:
                link.SetWorkingDirectory(str(working_dir))
            if icon:
                link.SetIconLocation(str(icon), 0)
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(destination), 1)
    finally:
        pythoncom.CoUninitialize()


def _known_folder(target):
    from win32com.shell import shell
    folder_id = shell.FOLDERID_Desktop if target == 'desktop' else shell.FOLDERID_Programs
    return Path(shell.SHGetKnownFolderPath(folder_id, 0, None))


def _launch_target():
    """Use this process's Store identity, not a versioned WindowsApps path."""
    if runtime_paths.STORE_BUILD:
        family = runtime_paths.package_family_name()
        if not family or not all(c.isalnum() or c in '._-' for c in family):
            raise ShortcutUnavailable()
        return 'shell:AppsFolder\\' + family + '!Tracker', True, None, None
    if runtime_paths.FROZEN:
        executable = Path(sys.executable)
        if not executable.is_file():
            raise ShortcutUnavailable()
        return executable, False, executable.parent, executable
    root = runtime_paths.RESOURCE_DIR.parent
    launcher = root / 'Lancer le tracker.bat'
    if not launcher.is_file():
        raise ShortcutUnavailable()
    icon = root / 'static' / 'tracker-eye-ornament.ico'
    return launcher, False, root, icon if icon.is_file() else None


def create_shortcut(target):
    if target not in ('desktop', 'start_menu'):
        raise ValueError('invalid_target')
    if os.name != 'nt' or local_test.enabled():
        raise ShortcutUnavailable()
    # Windows registers the package in its app list. This does not pin it.
    if target == 'start_menu' and runtime_paths.STORE_BUILD:
        if not runtime_paths.package_family_name():
            raise ShortcutUnavailable()
        return 'already_available'
    destination = _known_folder(target)
    if not destination.is_dir():
        raise ShortcutUnavailable()
    suffix = ' (développement)' if not runtime_paths.FROZEN else ''
    output = destination / ('Elden Ring PvP Tracker' + suffix + '.lnk')
    if os.path.lexists(output):
        raise FileExistsError()
    app_target, packaged, working_dir, icon = _launch_target()
    # The temporary file is ours; rename on Windows refuses to replace an
    # existing shortcut even if another program creates one concurrently.
    handle, temporary = tempfile.mkstemp(prefix='.tracker-shortcut-', suffix='.lnk', dir=destination)
    os.close(handle)
    try:
        _create_shell_link(temporary, app_target, packaged=packaged, working_dir=working_dir, icon=icon)
        os.rename(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return 'created'


def register_routes(app):
    @app.post('/shortcuts')
    def create():
        payload = request.get_json(silent=True)
        target = payload.get('target') if isinstance(payload, dict) else None
        if target not in ('desktop', 'start_menu'):
            return jsonify(ok=False, error='invalid_target'), 400
        try:
            status = create_shortcut(target)
        except ShortcutUnavailable:
            return jsonify(ok=False, error='unavailable'), 409
        except FileExistsError:
            return jsonify(ok=False, error='already_exists'), 409
        except Exception:
            app.logger.exception('Unable to create Windows shortcut')
            return jsonify(ok=False, error='failed'), 500
        return jsonify(ok=True, status=status)
