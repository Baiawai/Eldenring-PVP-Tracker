"""Private, authenticated local channels for the native ping collector."""
import ctypes
from ctypes import wintypes
import os
import subprocess
import time
import uuid
from pathlib import Path

import pythoncom
import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32pipe
import win32process
import win32security
from win32com.shell import shell, shellcon

_FIRST_PIPE_INSTANCE = 0x00080000
_LOGON_ID = 0xc0000000


class NativeLaunchError(OSError):
    def __init__(self, cause, process):
        super().__init__('native ping launch failed')
        self.winerror = getattr(cause, 'winerror', None)
        self.process_handle = process


def _process_creation_filetime(process=None):
    get_times = ctypes.windll.kernel32.GetProcessTimes
    get_times.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    get_times.restype = wintypes.BOOL
    creation, exit_time, kernel, user = (wintypes.FILETIME() for _ in range(4))
    handle = process if process is not None else win32api.GetCurrentProcess()
    if not get_times(int(handle), ctypes.byref(creation),
                     ctypes.byref(exit_time), ctypes.byref(kernel), ctypes.byref(user)):
        raise ctypes.WinError()
    return (creation.dwHighDateTime << 32) | creation.dwLowDateTime


def _security_attributes():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
    finally:
        token.Close()
    sids = [sid for sid, attrs in groups if (attrs & _LOGON_ID) == _LOGON_ID]
    if len(sids) != 1:
        raise OSError('native ping logon SID unavailable')
    sid = win32security.ConvertSidToStringSid(sids[0])
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        'D:P(A;;GRGW;;;' + sid + ')', win32security.SDDL_REVISION_1)
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    attributes.bInheritHandle = False
    return attributes


def _image_path(process):
    query = ctypes.windll.kernel32.QueryFullProcessImageNameW
    query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    query.restype = wintypes.BOOL
    length = wintypes.DWORD(32768)
    result = ctypes.create_unicode_buffer(length.value)
    if not query(int(process), 0, result, ctypes.byref(length)):
        raise ctypes.WinError()
    return result.value


def _close(handle):
    if handle is not None:
        try:
            handle.Close()
        except (OSError, pywintypes.error):
            pass


def write_frame(handle, data, timeout=1.0):
    """Write a bounded frame without blocking indefinitely on a stalled peer."""
    if not isinstance(data, bytes) or len(data) > 1024:
        raise ValueError('invalid native ping command')
    write = ctypes.windll.kernel32.WriteFile
    write.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                      ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    write.restype = wintypes.BOOL
    deadline = time.monotonic() + timeout
    offset = 0
    while offset < len(data):
        pending = data[offset:]
        buf = ctypes.create_string_buffer(pending)
        count = wintypes.DWORD()
        if write(int(handle), buf, len(pending), ctypes.byref(count), None):
            if count.value:
                offset += count.value
                continue
        else:
            raise ctypes.WinError(ctypes.windll.kernel32.GetLastError())
        if time.monotonic() >= deadline:
            raise OSError('native ping command timeout')
        time.sleep(.02)


def open_channels(executable, recovery=None, timeout=20):
    """Launch one verified child. Returned handles and process are caller-owned.

    No peer data is included in command-line arguments. A file handle denies
    replacement while Windows starts and the child's image is verified.
    """
    executable = Path(executable).resolve(strict=True)
    base = 'EldenPing-' + uuid.uuid4().hex
    data = commands = process = file_lock = None
    success = False
    try:
        security = _security_attributes()
        def make_pipe(name):
            return win32pipe.CreateNamedPipe(
                '\\\\.\\pipe\\' + name,
                win32pipe.PIPE_ACCESS_DUPLEX | _FIRST_PIPE_INSTANCE,
                win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE |
                win32pipe.PIPE_NOWAIT | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
                1, 65536, 65536, 0, security)
        data, commands = make_pipe(base), make_pipe(base + '-cmd')
        file_lock = win32file.CreateFile(str(executable), win32con.GENERIC_READ,
                                         win32con.FILE_SHARE_READ, None,
                                         win32con.OPEN_EXISTING, 0, None)
        arguments = [str(os.getpid()), format(_process_creation_filetime(), '016x'), base]
        if recovery is not None:
            arguments.extend((recovery['nonce'], str(recovery['pid']), recovery['created']))
        parameters = subprocess.list2cmdline(arguments)
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED | pythoncom.COINIT_DISABLE_OLE1DDE)
        try:
            launched = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                lpVerb='runas', lpFile=str(executable), lpParameters=parameters,
                lpDirectory=str(executable.parent), nShow=win32con.SW_HIDE)
        finally:
            pythoncom.CoUninitialize()
        process = launched['hProcess']
        pid = win32process.GetProcessId(process)
        created = format(_process_creation_filetime(process), '016x')
        if not os.path.samefile(str(executable), _image_path(process)):
            raise OSError('native ping executable identity mismatch')
        deadline = time.monotonic() + timeout
        for handle in (data, commands):
            while time.monotonic() < deadline:
                try:
                    win32pipe.ConnectNamedPipe(handle, None)
                    break
                except pywintypes.error as exc:
                    if exc.winerror == 535:
                        break
                    if exc.winerror not in (536, 231):
                        raise
                    if win32event.WaitForSingleObject(process, 0) == win32event.WAIT_OBJECT_0:
                        raise OSError('native ping helper exited')
                    time.sleep(.1)
            else:
                raise OSError('native ping connection timeout')
            if win32pipe.GetNamedPipeClientProcessId(handle) != pid:
                raise OSError('native ping client identity mismatch')
        win32pipe.SetNamedPipeHandleState(data, win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT, None, None)
        success = True
        record = {'version': 1, 'nonce': base[len('EldenPing-'):], 'pid': pid, 'created': created}
        return data, commands, process, record
    except Exception as error:
        if process is not None:
            # Transfer the live handle to the caller's cleanup/reaper guard.
            # Closing the pipes alone does not confirm that the child exited.
            saved_process, process = process, None
            raise NativeLaunchError(error, saved_process) from None
        raise
    finally:
        _close(file_lock)
        if not success:
            # Closing the server pipes tells a connected child to stop. If it
            # has not connected yet, its parent-identity/connection timeout
            # remains responsible for exit; never terminate by a recycled PID.
            _close(data)
            _close(commands)
            _close(process)
