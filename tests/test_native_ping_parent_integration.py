"""Optional native handshake test: never sends START or creates an ETW session."""
import os
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32pipe
from application import native_ping_protocol as protocol
from application import native_ping_transport as transport
from application import native_ping_journal


class NativeParentIntegrationTests(unittest.TestCase):
    def test_native_exits_after_parent_crashes_before_start(self):
        exe = os.environ.get('TRACKER_NATIVE_TEST_EXE')
        if sys.platform != 'win32' or not exe:
            self.skipTest('set TRACKER_NATIVE_TEST_EXE to the reviewed synthetic helper')
        script = Path(__file__).parent / 'support' / 'native_ping_parent_crash.py'
        messages = queue.Queue()
        native = None
        with tempfile.TemporaryDirectory(prefix='native-parent-crash-') as directory:
            env = dict(os.environ)
            env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
            parent = subprocess.Popen([sys.executable, str(script), exe, directory], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            try:
                threading.Thread(target=lambda: messages.put(parent.stdout.readline()), daemon=True).start()
                info = json.loads(messages.get(timeout=12))
                native = win32api.OpenProcess(0x00100000 | 0x1000, False, info['pid'])
                self.assertEqual(format(transport._process_creation_filetime(native), '016x'), info['created'])
                self.assertTrue(os.path.samefile(exe, transport._image_path(native)))
                # The parent has received HELLO and has not sent START.
                parent.stdin.write('crash\n')
                parent.stdin.flush()
                self.assertEqual(parent.wait(timeout=8), 17)
                self.assertEqual(win32event.WaitForSingleObject(native, 8000), win32event.WAIT_OBJECT_0)
                journal = native_ping_journal.Journal(directory)
                journal.acquire()
                try:
                    self.assertIsNone(journal.read())
                finally:
                    journal.release()
            finally:
                if parent.poll() is None:
                    parent.terminate()
                    parent.wait(timeout=5)
                for stream in (parent.stdin, parent.stdout, parent.stderr):
                    if stream is not None:
                        stream.close()
                if native is not None:
                    native.Close()

    def test_production_transport_authenticates_native_child_before_start(self):
        exe = os.environ.get('TRACKER_NATIVE_TEST_EXE')
        if sys.platform != 'win32' or not exe:
            self.skipTest('set TRACKER_NATIVE_TEST_EXE to the reviewed synthetic helper')
        launched = []
        resources = None
        def standard_launch(**kwargs):
            # Only replace the UAC launch for this synthetic no-START test.
            child = subprocess.Popen([kwargs['lpFile']] + kwargs['lpParameters'].split(),
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            launched.append(child)
            handle = win32api.OpenProcess(0x00100000 | 0x1000 | 0x0001, False, child.pid)
            return {'hProcess': handle}
        try:
            with patch.object(transport.shell, 'ShellExecuteEx', side_effect=standard_launch):
                resources = transport.open_channels(exe)
            data, commands, process, record = resources
            self.assertEqual(record['pid'], launched[0].pid)
            deadline = time.monotonic() + 8
            def read_exact(size):
                result = bytearray()
                while len(result) < size and time.monotonic() < deadline:
                    _, available, _ = win32pipe.PeekNamedPipe(data, 0)
                    if available:
                        _, chunk = win32file.ReadFile(data, min(available, size - len(result)))
                        result.extend(chunk)
                    else:
                        time.sleep(.02)
                return bytes(result)
            self.assertEqual(protocol.read_frame(read_exact), (protocol.HELLO, 0, b''))
            transport.write_frame(commands, protocol.frame(protocol.STOP, 0))
            self.assertEqual(protocol.read_frame(read_exact), (protocol.CLEANED, 0, b''))
            self.assertEqual(launched[0].wait(timeout=5), 0)
        finally:
            if resources is not None:
                for handle in resources[:3]:
                    handle.Close()
            for child in launched:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)

    def test_native_hello_then_stop_without_start(self):
        exe = os.environ.get('TRACKER_NATIVE_TEST_EXE')
        if sys.platform != 'win32' or not exe:
            self.skipTest('set TRACKER_NATIVE_TEST_EXE to the reviewed synthetic helper')
        base = 'EldenPing-' + uuid.uuid4().hex
        security = transport._security_attributes()
        handles = []
        child = None
        try:
            for name in (base, base + '-cmd'):
                handles.append(win32pipe.CreateNamedPipe(
                    '\\\\.\\pipe\\' + name, win32pipe.PIPE_ACCESS_DUPLEX | transport._FIRST_PIPE_INSTANCE,
                    win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT |
                    win32pipe.PIPE_REJECT_REMOTE_CLIENTS, 1, 4096, 4096, 0, security))
            child = subprocess.Popen([exe, str(os.getpid()), format(transport._process_creation_filetime(), '016x'), base],
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 8
            for handle in handles:
                while True:
                    try:
                        win32pipe.ConnectNamedPipe(handle, None)
                        break
                    except pywintypes.error as exc:
                        if exc.winerror == 535:
                            break
                        if exc.winerror not in (536, 231) or child.poll() is not None or time.monotonic() > deadline:
                            raise
                        time.sleep(.02)
                self.assertEqual(win32pipe.GetNamedPipeClientProcessId(handle), child.pid)
            def read_exact(size):
                out = bytearray()
                while len(out) < size and time.monotonic() < deadline:
                    _, available, _ = win32pipe.PeekNamedPipe(handles[0], 0)
                    if available:
                        _, chunk = win32file.ReadFile(handles[0], min(available, size - len(out)))
                        out.extend(chunk)
                    else:
                        time.sleep(.02)
                return bytes(out)
            self.assertEqual(protocol.read_frame(read_exact), (protocol.HELLO, 0, b''))
            transport.write_frame(handles[1], protocol.frame(protocol.STOP, 0))
            self.assertEqual(protocol.read_frame(read_exact), (protocol.CLEANED, 0, b''))
            self.assertEqual(child.wait(timeout=5), 0)
        finally:
            for handle in handles:
                handle.Close()
            if child is not None and child.poll() is None:
                # The test never sends START: this child cannot own ETW.
                child.terminate()
                child.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
