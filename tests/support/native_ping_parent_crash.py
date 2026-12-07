"""Synthetic parent: authenticate helper, wait for HELLO, then exit abruptly.

No START command is sent and no ETW session can be created by this test.
"""
import json
import os
import subprocess
import sys
import time
from unittest.mock import patch

import win32api
import win32file
import win32pipe
from application import native_ping_journal, native_ping_protocol, native_ping_transport

executable, directory = sys.argv[1:]
journal = native_ping_journal.Journal(directory)
journal.acquire()

def launch(**kwargs):
    child = subprocess.Popen([kwargs['lpFile']] + kwargs['lpParameters'].split(),
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return {'hProcess': win32api.OpenProcess(0x00100000 | 0x1000, False, child.pid)}

with patch.object(native_ping_transport.shell, 'ShellExecuteEx', side_effect=launch):
    data, commands, process, record = native_ping_transport.open_channels(executable)

deadline = time.monotonic() + 8
def read_exact(size):
    out = bytearray()
    while len(out) < size and time.monotonic() < deadline:
        _, available, _ = win32pipe.PeekNamedPipe(data, 0)
        if available:
            _, chunk = win32file.ReadFile(data, min(available, size - len(out)))
            out.extend(chunk)
        else:
            time.sleep(.02)
    return bytes(out)

if native_ping_protocol.read_frame(read_exact) != (native_ping_protocol.HELLO, 0, b''):
    raise SystemExit(2)
print(json.dumps({'pid': record['pid'], 'created': record['created']}), flush=True)
sys.stdin.readline()
os._exit(17)
