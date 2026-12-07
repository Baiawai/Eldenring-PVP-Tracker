"""Verify elevated helper shutdown without connecting to Steam or ETW."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework compiler')
class SteamPeerCommandLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='tracker-command-loop-test-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.harness = Path(cls.temporary.name) / 'command-loop.exe'
        result = subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(cls.harness),
                                 str(ROOT / 'application/steam_peers/SteamPeerCommandLoop.cs'),
                                 str(ROOT / 'tests/support/steam_peer_command_harness.cs')],
                                capture_output=True, text=True, errors='replace', timeout=30)
        if result.returncode:
            raise AssertionError('Cannot compile command test: ' + result.stdout + result.stderr)
        cls.etw_harness = Path(cls.temporary.name) / 'etw-cleanup.exe'
        result = subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(cls.etw_harness),
                                 str(ROOT / 'application/steam_peers/ETWPingMonitor.cs'),
                                 str(ROOT / 'tests/support/steam_ping_etw_harness.cs')],
                                capture_output=True, text=True, errors='replace', timeout=30)
        if result.returncode:
            raise AssertionError('Cannot compile ETW cleanup test: ' + result.stdout + result.stderr)

    def test_explicit_shutdown_is_not_dispatched(self):
        self.run_case('shutdown')

    def test_elevated_command_eof_stops_the_helper(self):
        self.run_case('eof')

    def test_ordinary_reader_does_not_use_the_elevated_shutdown_protocol(self):
        self.run_case('ordinary')

    def test_real_pipe_disconnect_wakes_the_reader(self):
        self.run_case('pipe-close')

    def test_failed_etw_setup_disposes_the_partial_session(self):
        self.run_case('failed-start', self.etw_harness)

    def test_etw_start_stop_is_idempotent(self):
        self.run_case('start-stop', self.etw_harness)

    def test_event_thread_state_tracks_start_and_return_without_changing_running(self):
        self.run_case('event-thread-return', self.etw_harness)

    def test_event_thread_failure_is_recorded_and_propagated(self):
        self.run_case('event-thread-failed', self.etw_harness)

    def run_case(self, scenario, harness=None):
        result = subprocess.run([str(harness or self.harness), scenario], capture_output=True, text=True,
                                errors='replace', timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
