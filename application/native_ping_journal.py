"""Crash-recovery identity for the one optional native ETW session.

Only a random nonce and a process identity are stored; never peer data.
"""
import json
import ctypes
from ctypes import wintypes
import os
import msvcrt
from pathlib import Path
import re
import uuid

_NONCE = re.compile(r'^[0-9a-f]{32}$')
_CREATED = re.compile(r'^[0-9a-f]{16}$')


def _publish_marker(source, destination):
    # Do not replace an existing marker. MOVEFILE_WRITE_THROUGH requests that
    # Windows finish the move on disk before we permit START; the preceding
    # fsync covers the contents. Hardware/OS crash durability still depends
    # on the filesystem and storage stack.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    move = kernel.MoveFileExW
    move.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    move.restype = wintypes.BOOL
    if not move(str(source), str(destination), 0x8):
        raise ctypes.WinError(ctypes.get_last_error())


def _validate(value):
    if not isinstance(value, dict) or set(value) != {'version', 'nonce', 'pid', 'created'}:
        raise ValueError('invalid native ping recovery record')
    if (value['version'] != 1 or type(value['version']) is not int or
            not isinstance(value['nonce'], str) or not _NONCE.fullmatch(value['nonce']) or
            type(value['pid']) is not int or not 1 <= value['pid'] <= 0xffffffff or
            not isinstance(value['created'], str) or not _CREATED.fullmatch(value['created']) or
            int(value['created'], 16) == 0):
        raise ValueError('invalid native ping recovery record')
    return dict(value)


class Journal:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._guard = None

    def acquire(self):
        """Prevent concurrent tracker instances from starting collectors."""
        if self._guard is not None:
            raise RuntimeError('native ping guard already held')
        guard = (self.directory / '.native-ping.lock').open('a+b')
        try:
            if not guard.seek(0, os.SEEK_END):
                guard.write(b'0')
                guard.flush()
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            self._guard = guard
        except Exception:
            guard.close()
            raise

    def release(self):
        guard, self._guard = self._guard, None
        if guard is not None:
            try:
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                guard.close()

    def _read_path(self, path):
        try:
            with path.open('rb') as stream:
                raw = stream.read(1025)
        except FileNotFoundError:
            return None
        if len(raw) > 1024:
            raise ValueError('invalid native ping recovery record')
        try:
            record = _validate(json.loads(raw.decode('ascii')))
            if path.name != 'native-ping-' + record['nonce'] + '.json':
                raise ValueError('invalid native ping recovery record')
            return record
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ValueError('invalid native ping recovery record') from error

    def read(self):
        markers = list(self.directory.glob('native-ping-*.json'))
        if len(markers) > 1:
            raise ValueError('multiple native ping recovery records')
        return self._read_path(markers[0]) if markers else None

    def write(self, record):
        record = _validate(record)
        if self.read() is not None:
            raise ValueError('native ping recovery is pending')
        path = self.directory / ('native-ping-' + record['nonce'] + '.json')
        temporary = self.directory / ('.native-ping-' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(json.dumps(record, separators=(',', ':'), sort_keys=True).encode('ascii'))
                stream.flush()
                os.fsync(stream.fileno())
            _publish_marker(temporary, path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def clear_if_matching(self, record):
        # Never erase another attempt's identity after a late acknowledgement.
        record = _validate(record)
        path = self.directory / ('native-ping-' + record['nonce'] + '.json')
        if self._read_path(path) == record:
            path.unlink()
            return True
        return False
