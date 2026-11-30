"""Experimental TxF writer for Steam VDF; not enabled by production code.

TxF is deprecated and is not available on every Windows volume. Refuse the
operation whenever it cannot provide an exclusive, atomic transaction. The
caller must verify a committed recovery journal before providing the proof
callback. No fallback to non-transactional writing is allowed.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path

from application.steam_launch_options import SteamConfigError, _find_option

_MAX_SIZE = 64 * 1024 * 1024
_INVALID = ctypes.c_void_p(-1).value


class _Native:
    def __init__(self):
        if os.name != 'nt':
            raise SteamConfigError('transactions_unavailable')
        try:
            self.k = ctypes.WinDLL('kernel32', use_last_error=True)
            self.t = ctypes.WinDLL('KtmW32', use_last_error=True)
            self.t.CreateTransaction.argtypes = [wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD,
                                                  wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                                  wintypes.LPWSTR]
            self.t.CreateTransaction.restype = wintypes.HANDLE
            self.t.CommitTransaction.argtypes = [wintypes.HANDLE]
            self.t.CommitTransaction.restype = wintypes.BOOL
            self.t.RollbackTransaction.argtypes = [wintypes.HANDLE]
            self.t.RollbackTransaction.restype = wintypes.BOOL
            self.k.CreateFileTransactedW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                                     wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                                     wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID,
                                                     wintypes.LPVOID]
            self.k.CreateFileTransactedW.restype = wintypes.HANDLE
            self.k.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
            self.k.GetFileSizeEx.restype = wintypes.BOOL
            self.k.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong,
                                               ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
            self.k.SetFilePointerEx.restype = wintypes.BOOL
            for method in ('ReadFile', 'WriteFile'):
                function = getattr(self.k, method)
                function.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
                function.restype = wintypes.BOOL
            self.k.SetEndOfFile.argtypes = [wintypes.HANDLE]
            self.k.SetEndOfFile.restype = wintypes.BOOL
            self.k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
            self.k.FlushFileBuffers.restype = wintypes.BOOL
            self.k.CloseHandle.argtypes = [wintypes.HANDLE]
            self.k.CloseHandle.restype = wintypes.BOOL
            self.k.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR,
                                                         wintypes.DWORD, wintypes.DWORD]
            self.k.GetFinalPathNameByHandleW.restype = wintypes.DWORD
        except (AttributeError, OSError) as exc:
            raise SteamConfigError('transactions_unavailable') from exc

    def create_transaction(self):
        handle = self.t.CreateTransaction(None, None, 0, 0, 0, 0, None)
        if handle in (None, _INVALID):
            raise SteamConfigError('transactions_unavailable')
        return handle

    def open_exclusive(self, path, transaction):
        # GENERIC_READ | GENERIC_WRITE, no sharing, OPEN_EXISTING, write-through
        # and OPEN_REPARSE_POINT. Reject reparse points after opening.
        handle = self.k.CreateFileTransactedW(str(path), 0xC0000000, 0, None, 3,
                                              0x80200000, None, transaction, None, None)
        if handle in (None, _INVALID):
            raise SteamConfigError('exclusive_open_failed')
        return handle

    def metadata(self, handle):
        try:
            import win32security
            import win32file
            information = win32file.GetFileInformationByHandle(handle)
            if information[0] & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                raise SteamConfigError('reparse_point')
            mask = (win32security.OWNER_SECURITY_INFORMATION | win32security.GROUP_SECURITY_INFORMATION |
                    win32security.DACL_SECURITY_INFORMATION)
            descriptor = win32security.GetSecurityInfo(handle, win32security.SE_FILE_OBJECT, mask)
            sddl = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, mask)
            # Attributes, creation time, volume, file index. Access/write time
            # and size change naturally when writing the contents.
            return (information[0], information[1], information[4], information[8], information[9], sddl)
        except SteamConfigError:
            raise
        except Exception as exc:
            raise SteamConfigError('security_unavailable') from exc

    def final_path(self, handle):
        buffer = ctypes.create_unicode_buffer(32768)
        length = self.k.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise SteamConfigError('file_path_unavailable')
        value = buffer.value
        if value.startswith('\\\\?\\UNC\\'):
            value = '\\\\' + value[8:]
        elif value.startswith('\\\\?\\'):
            value = value[4:]
        return os.path.normcase(os.path.normpath(value))

    def seek_start(self, handle):
        if not self.k.SetFilePointerEx(handle, 0, None, 0):
            raise SteamConfigError('file_access_failed')

    def read_all(self, handle):
        size = ctypes.c_longlong()
        if not self.k.GetFileSizeEx(handle, ctypes.byref(size)) or not 0 <= size.value <= _MAX_SIZE:
            raise SteamConfigError('invalid_config')
        self.seek_start(handle)
        chunks = []
        remaining = size.value
        while remaining:
            length = min(1024 * 1024, remaining)
            buffer = ctypes.create_string_buffer(length)
            read = wintypes.DWORD()
            if not self.k.ReadFile(handle, buffer, length, ctypes.byref(read), None) or not read.value:
                raise SteamConfigError('file_access_failed')
            chunks.append(buffer.raw[:read.value])
            remaining -= read.value
        return b''.join(chunks)

    def write_all(self, handle, data):
        self.seek_start(handle)
        for start in range(0, len(data), 1024 * 1024):
            part = data[start:start + 1024 * 1024]
            buffer = ctypes.create_string_buffer(part, len(part))
            written = wintypes.DWORD()
            if not self.k.WriteFile(handle, buffer, len(part), ctypes.byref(written), None) or written.value != len(part):
                raise SteamConfigError('write_failed')
        if not self.k.SetEndOfFile(handle) or not self.k.FlushFileBuffers(handle):
            raise SteamConfigError('write_failed')

    def commit(self, transaction):
        if not self.t.CommitTransaction(transaction):
            raise SteamConfigError('commit_failed')

    def rollback(self, transaction):
        self.t.RollbackTransaction(transaction)

    def close(self, handle):
        self.k.CloseHandle(handle)


def replace_config(path, expected, replacement, *, steam_running, recovery_proof, native=None):
    """Replace bytes in a transaction only after exclusive checks and proof.

    `recovery_proof` must verify independently committed durable recovery
    state for this exact file and both byte sequences. A successful return
    does not clear the journal; its owner must reconcile it after commit.
    """
    if not isinstance(expected, bytes) or not isinstance(replacement, bytes):
        raise SteamConfigError('invalid_arguments')
    if not callable(steam_running) or not callable(recovery_proof):
        raise SteamConfigError('invalid_arguments')
    _find_option(expected)
    _find_option(replacement)
    if steam_running() is not False:
        raise SteamConfigError('steam_running_or_unknown')
    try:
        absolute = os.path.abspath(os.fspath(path))
        resolved = str(Path(absolute).resolve(strict=True))
    except (OSError, ValueError, TypeError) as exc:
        raise SteamConfigError('file_path_unavailable') from exc
    if os.path.normcase(os.path.normpath(absolute)) != os.path.normcase(os.path.normpath(resolved)):
        raise SteamConfigError('path_redirection')
    native = native or _Native()
    transaction = native.create_transaction()
    handle = None
    committed = False
    try:
        handle = native.open_exclusive(path, transaction)
        if native.final_path(handle) != os.path.normcase(os.path.normpath(resolved)):
            raise SteamConfigError('path_redirection')
        metadata = native.metadata(handle)
        if steam_running() is not False:
            raise SteamConfigError('steam_running_or_unknown')
        if native.read_all(handle) != expected:
            raise SteamConfigError('config_changed')
        if recovery_proof(path, expected, replacement) is not True:
            raise SteamConfigError('recovery_not_verified')
        native.write_all(handle, replacement)
        if native.read_all(handle) != replacement or native.metadata(handle) != metadata:
            raise SteamConfigError('verification_failed')
        if steam_running() is not False:
            raise SteamConfigError('steam_running_or_unknown')
        native.commit(transaction)
        committed = True
    finally:
        if not committed:
            native.rollback(transaction)
        if handle is not None:
            native.close(handle)
        native.close(transaction)
