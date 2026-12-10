"""Synthetic native-ping contract checks; never starts ETW or contacts Steam."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]


class NativePingProtocolTests(unittest.TestCase):
    def test_synthetic_protocol_and_events(self):
        if sys.platform != "win32":
            self.skipTest("the native collector targets Windows")
        zig = os.environ.get("TRACKER_NATIVE_TEST_ZIG") or shutil.which("zig")
        if not zig:
            self.skipTest("set TRACKER_NATIVE_TEST_ZIG to the Zig compiler for native tests")
        with tempfile.TemporaryDirectory(prefix="tracker-native-ping-test-") as temp:
            temp_path = Path(temp)
            env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=os.environ.get("TRACKER_NATIVE_TEST_CACHE", str(temp_path / "global-cache")),
                       ZIG_LOCAL_CACHE_DIR=str(temp_path / "local-cache"))
            for flight in (False, True):
                with self.subTest(ping_diagnostic_flight=flight):
                    exe = temp_path / ("flight.exe" if flight else "public.exe")
                    flags = ["-DPING_FLIGHT_DIAGNOSTIC=1"] if flight else []
                    subprocess.run([zig, "cc", "-target", "x86_64-windows-gnu", "-O2", "-Wall", "-Wextra",
                                    "-Wno-unused-function", *flags, str(ROOT / "tests/support/native_ping_harness.c"),
                                    "-o", str(exe)], check=True, env=env, timeout=180, capture_output=True)
                    result = subprocess.run([str(exe)], check=True, text=True, capture_output=True, timeout=15)
                    self.assertIn("synthetic protocol and event tests passed", result.stdout)

    def test_stop_before_start_never_opens_an_etw_session(self):
        if sys.platform != "win32":
            self.skipTest("the native collector targets Windows")
        zig = os.environ.get("TRACKER_NATIVE_TEST_ZIG") or shutil.which("zig")
        if not zig:
            self.skipTest("set TRACKER_NATIVE_TEST_ZIG to the Zig compiler for native tests")
        import ctypes
        from ctypes import wintypes
        import struct
        import pywintypes
        import win32api
        import win32file
        import win32pipe

        zig_root = Path(zig).resolve().parent
        with tempfile.TemporaryDirectory(prefix="tracker-native-handshake-test-") as temp:
            temp_path = Path(temp)
            exe = temp_path / "collector.exe"
            env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=os.environ.get("TRACKER_NATIVE_TEST_CACHE", str(temp_path / "global-cache")),
                       ZIG_LOCAL_CACHE_DIR=str(temp_path / "local-cache"))
            subprocess.run([zig, "cc", "-target", "x86_64-windows-gnu", "-O2", "-nostdlib", "-g0",
                            "-isystem", str(zig_root / "lib/libc/include/x86_64-windows-gnu"),
                            "-isystem", str(zig_root / "lib/libc/include/any-windows-any"),
                            "-Wl,-e,WinMainCRTStartup", "-Wl,--subsystem,windows",
                            str(ROOT / "application/steam_peers/native_ping/collector.c"),
                            "-lkernel32", "-ladvapi32", "-lbcrypt", "-o", str(exe)],
                           check=True, env=env, timeout=180, capture_output=True)
            creation, exit_time, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            self.assertTrue(kernel.GetProcessTimes(kernel.GetCurrentProcess(), ctypes.byref(creation),
                                                   ctypes.byref(exit_time), ctypes.byref(kernel_time),
                                                   ctypes.byref(user_time)))
            created = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            name = "EldenPing-" + uuid.uuid4().hex
            pipes = []
            process = None
            try:
                for suffix in ("", "-cmd"):
                    pipes.append(win32pipe.CreateNamedPipe(
                        "\\\\.\\pipe\\" + name + suffix, win32pipe.PIPE_ACCESS_DUPLEX,
                        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT | 8,
                        1, 4096, 4096, 0, None))
                errors = []

                def connect(pipe):
                    try:
                        win32pipe.ConnectNamedPipe(pipe, None)
                    except pywintypes.error as exc:
                        if exc.winerror != 535:
                            errors.append(exc.winerror)

                threads = [threading.Thread(target=connect, args=(p,), daemon=True) for p in pipes]
                for thread in threads:
                    thread.start()
                process = subprocess.Popen([str(exe), str(os.getpid()), f"{created:016x}", name],
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                for thread in threads:
                    thread.join(10)
                self.assertFalse(any(thread.is_alive() for thread in threads), "helper did not connect")
                self.assertFalse(errors)
                win32pipe.SetNamedPipeHandleState(pipes[0], win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_NOWAIT,
                                                 None, None)

                def read_frame():
                    result = b""
                    deadline = time.monotonic() + 10
                    while len(result) < 20 and time.monotonic() < deadline:
                        try:
                            result += win32file.ReadFile(pipes[0], 20 - len(result))[1]
                        except pywintypes.error as exc:
                            if exc.winerror not in (232, 233):
                                raise
                            time.sleep(.02)
                    self.assertEqual(len(result), 20)
                    return struct.unpack("<4sHHIQ", result)

                self.assertEqual(read_frame(), (b"EPG1", 1, 20, 0, 0))  # HELLO
                win32file.WriteFile(pipes[1], struct.pack("<4sHHIQ", b"EPG1", 1, 3, 0, 0))  # STOP
                self.assertEqual(read_frame(), (b"EPG1", 1, 21, 0, 0))  # CLEANED
                self.assertEqual(process.wait(timeout=10), 0)
                # GUID_NULL lets Windows generate an unrelated session GUID;
                # refuse it before connecting or starting ETW.
                zero_nonce = subprocess.run([str(exe), str(os.getpid()), f"{created:016x}",
                                             "EldenPing-" + "0" * 32], timeout=10,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertNotEqual(zero_nonce.returncode, 0)
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                for pipe in pipes:
                    win32api.CloseHandle(pipe)


if __name__ == "__main__":
    unittest.main()
