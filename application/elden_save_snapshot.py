"""Copy Elden Ring save folders into the tracker, without editing the originals.

The module has no startup side effects. Consumers must parse only the folder
returned by ``snapshot``. A completed generation is published by replacing a
small pointer file, so an interrupted copy never replaces the previous one.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import uuid
from pathlib import Path
from typing import NamedTuple

from application import runtime_paths, local_test

_ACCOUNT = re.compile(r'^[0-9]{17}$')
_GENERATION = re.compile(r'^generation-[0-9a-f]{32}$')
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
_MOUNT_POINT = getattr(stat, 'IO_REPARSE_TAG_MOUNT_POINT', 0xA0000003)
_LOCK = threading.Lock()
_CHUNK = 1024 * 1024


class SnapshotError(Exception):
    """A non-sensitive reason suitable for handling at an application boundary."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Snapshot(NamedTuple):
    account_id: str
    path: Path
    fingerprint: str


def _source_root():
    if local_test.enabled() and os.environ.get('ELDEN_TRACKER_GAME_SAVE_SOURCE'):
        root = Path(os.environ['ELDEN_TRACKER_GAME_SAVE_SOURCE'])
        if not root.is_absolute():
            raise SnapshotError('source_unavailable')
        return root
    appdata = os.environ.get('APPDATA')
    if not appdata:
        raise SnapshotError('source_unavailable')
    return Path(appdata) / 'EldenRing'


def _tracker_root():
    # Store may resolve the existing profile database to package-private data.
    root = runtime_paths.database_path('database_user.db').parent
    private = runtime_paths._private_data_dir() if runtime_paths.STORE_BUILD else None
    if private is None or os.path.normcase(os.path.abspath(root)) != os.path.normcase(os.path.abspath(private)):
        return root

    # Windows may make this one package-managed component a junction when an
    # MSIX application is installed on another volume. Resolve only that
    # component, not the profile folder: otherwise a link in Roaming or in the
    # profile itself could silently redirect the copied saves.
    cache = private.parent.parent
    try:
        for component in (root, *root.parents):
            if component == cache:
                continue
            try:
                if _is_link(component):
                    raise SnapshotError('invalid_destination')
            except FileNotFoundError:
                continue
        if not _is_link(cache):
            return root
        # A symlink (or another reparse type) is not the package-managed
        # junction and must not be followed. Fail closed on older Python
        # versions that cannot identify Windows junctions.
        is_junction = getattr(cache, 'is_junction', None)
        if (not callable(is_junction) or not is_junction() or
                getattr(cache.lstat(), 'st_reparse_tag', None) != _MOUNT_POINT):
            raise SnapshotError('invalid_destination')
        resolved_cache = cache.resolve(strict=True)
        if _has_link_component(resolved_cache):
            raise SnapshotError('invalid_destination')
        return resolved_cache / root.relative_to(cache)
    except SnapshotError:
        raise
    except (OSError, ValueError):
        raise SnapshotError('invalid_destination') from None


def _is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & _REPARSE)


def _has_link_component(path):
    """Reject a link or Windows junction anywhere in an existing path."""
    path = Path(os.path.abspath(path))
    for component in (path, *path.parents):
        try:
            if _is_link(component):
                return True
        except FileNotFoundError:
            continue
    return False


def _checked_tree(root):
    """Inventory ordinary files without following links or junctions."""
    result = {}

    def visit(folder):
        if _is_link(folder) or not folder.is_dir():
            raise SnapshotError('unsupported_entry')
        info = folder.stat()
        result[folder.relative_to(root).as_posix()] = ('dir', info.st_mtime_ns)
        with os.scandir(folder) as entries:
            children = sorted(entries, key=lambda entry: entry.name.casefold())
        for entry in children:
            path = Path(entry.path)
            if _is_link(path):
                raise SnapshotError('unsupported_entry')
            info = path.stat()
            relative = path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                result[relative] = ('file', info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                                    info.st_dev, info.st_ino)
            else:
                raise SnapshotError('unsupported_entry')
    visit(root)
    return result


def accounts(*, source_root=None):
    """List local Steam save directories; no account is selected implicitly if ambiguous."""
    root = Path(source_root) if source_root is not None else _source_root()
    try:
        if not root.exists():
            return []
        if _has_link_component(root) or not root.is_dir():
            raise SnapshotError('unsupported_entry')
        found = []
        with os.scandir(root) as entries:
            for entry in entries:
                if not _ACCOUNT.fullmatch(entry.name):
                    continue
                path = Path(entry.path)
                if _is_link(path) or not path.is_dir():
                    continue
                save = path / 'ER0000.sl2'
                if save.exists() and not _is_link(save) and save.is_file():
                    found.append(entry.name)
        return sorted(found)
    except SnapshotError:
        raise
    except OSError:
        raise SnapshotError('source_unavailable') from None


def _digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(_CHUNK), b''):
            digest.update(block)
    return digest.hexdigest()


def _fingerprint(files):
    digest = hashlib.sha256()
    for path, value in sorted(files.items()):
        digest.update(path.encode('utf-8', errors='surrogatepass'))
        digest.update(b'\0')
        digest.update(value.encode('ascii'))
        digest.update(b'\0')
    return digest.hexdigest()


def _current(account_id, root):
    account_dir = root / account_id
    try:
        if _is_link(account_dir) or _is_link(account_dir / 'current.json'):
            return None
        pointer = json.loads((account_dir / 'current.json').read_text(encoding='utf-8'))
        generation = pointer.get('generation')
        fingerprint = pointer.get('fingerprint')
        if not isinstance(generation, str) or not _GENERATION.fullmatch(generation):
            return None
        if not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
            return None
        folder = account_dir / generation
        if _is_link(folder) or _is_link(folder / 'files') or not (folder / 'files').is_dir():
            return None
        return Snapshot(account_id, folder / 'files', fingerprint)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def current(account_id, *, tracker_root=None):
    """Get the latest complete copied folder without accessing the game's save."""
    if not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id):
        raise SnapshotError('invalid_account')
    root = (Path(tracker_root) if tracker_root is not None else _tracker_root()) / 'game_save_snapshots'
    try:
        if _has_link_component(root):
            raise SnapshotError('invalid_destination')
    except OSError:
        raise SnapshotError('copy_unavailable') from None
    return _current(account_id, root)


def snapshot(account_id=None, *, source_root=None, tracker_root=None):
    """Copy one selected account folder and return its immutable local copy.

    A source metadata check and second content read detect ordinary concurrent
    writes, but cannot guarantee a consistent snapshot against all possible
    concurrent filesystem mutations. Old successful generations are retained.
    """
    src_root = Path(source_root) if source_root is not None else _source_root()
    target_root = Path(tracker_root) if tracker_root is not None else _tracker_root()
    candidates = accounts(source_root=src_root)
    if account_id is None:
        if not candidates:
            raise SnapshotError('no_save')
        if len(candidates) != 1:
            raise SnapshotError('account_selection_required')
        account_id = candidates[0]
    if not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id):
        raise SnapshotError('invalid_account')
    if account_id not in candidates:
        raise SnapshotError('account_unavailable')

    # Never put a destination inside the source tree, or vice versa.
    try:
        selected_source = src_root / account_id
        unverified_dest = target_root / 'game_save_snapshots'
        if _has_link_component(selected_source) or _has_link_component(unverified_dest):
            raise SnapshotError('invalid_destination')
        source = selected_source.resolve(strict=True)
        source_directory = src_root.resolve(strict=True)
        dest = unverified_dest.resolve(strict=False)
        target = target_root.resolve(strict=False)
        if (source_directory == target or source_directory in target.parents or target in source_directory.parents
                or source_directory == dest or source_directory in dest.parents or dest in source_directory.parents):
            raise SnapshotError('invalid_destination')
        with _LOCK:
            target_root.mkdir(parents=True, exist_ok=True)
            if _is_link(target_root):
                raise SnapshotError('invalid_destination')
            dest.mkdir(exist_ok=True)
            if _is_link(dest):
                raise SnapshotError('invalid_destination')
            account_dir = dest / account_id
            account_dir.mkdir(exist_ok=True)
            if _is_link(account_dir):
                raise SnapshotError('invalid_destination')
            before = _checked_tree(source)
            stage = Path(tempfile.mkdtemp(prefix='.copy-', dir=account_dir))
            generation = account_dir / ('generation-' + uuid.uuid4().hex)
            staged_files = stage / 'files'
            staged_files.mkdir()
            try:
                hashes = {}
                for name, entry in before.items():
                    if name == '.':
                        continue
                    original, copied = source / name, staged_files / name
                    if entry[0] == 'dir':
                        copied.mkdir(exist_ok=True)
                        continue
                    if _has_link_component(original):
                        raise SnapshotError('unsupported_entry')
                    copied.parent.mkdir(parents=True, exist_ok=True)
                    digest = hashlib.sha256()
                    with original.open('rb') as reader, copied.open('xb') as writer:
                        for block in iter(lambda: reader.read(_CHUNK), b''):
                            writer.write(block)
                            digest.update(block)
                    hashes[name] = digest.hexdigest()
                if before != _checked_tree(source):
                    raise SnapshotError('source_changed')
                for name, digest in hashes.items():
                    if _digest_file(source / name) != digest:
                        raise SnapshotError('source_changed')
                    if _digest_file(staged_files / name) != digest:
                        raise SnapshotError('copy_verification_failed')
                if before != _checked_tree(source):
                    raise SnapshotError('source_changed')
                directories = {name for name, entry in before.items() if entry[0] == 'dir'}
                fingerprint = _fingerprint({**{name: 'dir' for name in directories},
                                            **{name: 'file:' + value for name, value in hashes.items()}})
                previous = _current(account_id, dest)
                if previous and previous.fingerprint == fingerprint:
                    # Check the tracker-owned copy, not just the pointer, before
                    # deciding to reuse it (it may have been externally changed).
                    copied_tree = _checked_tree(previous.path)
                    copied_hashes = {name: _digest_file(previous.path / name)
                                     for name, info in copied_tree.items() if info[0] == 'file'}
                    copied_directories = {name for name, info in copied_tree.items() if info[0] == 'dir'}
                    if copied_hashes == hashes and copied_directories == directories:
                        return previous
                os.replace(stage, generation)
                pointer = {'generation': generation.name, 'fingerprint': fingerprint}
                fd, temp = tempfile.mkstemp(prefix='.pointer-', dir=account_dir)
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as output:
                        json.dump(pointer, output)
                        output.flush()
                        os.fsync(output.fileno())
                    os.replace(temp, account_dir / 'current.json')
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
                return Snapshot(account_id, generation / 'files', fingerprint)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
    except SnapshotError:
        raise
    except OSError:
        raise SnapshotError('copy_unavailable') from None
