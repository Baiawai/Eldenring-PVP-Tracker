"""Polling for Elden Ring releases every Process object without changing detection."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PEERS = ROOT / 'application' / 'steam_peers'
CSC = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(os.name == 'nt' and CSC.is_file(), 'Requires Windows .NET Framework compiler')
class SteamGameProcessDisposalTests(unittest.TestCase):
    def test_elevated_reader_reuses_one_process_and_releases_steam_between_games(self):
        with tempfile.TemporaryDirectory(prefix='tracker-ping-reuse-') as folder:
            directory = Path(folder)
            harness = directory / 'game-cycles.exe'
            library = directory / 'Steamworks.NET.dll'
            shutil.copyfile(PEERS / library.name, library)
            sources = ('TrackerSteamPeers.cs', 'ETWPingMonitor.cs', 'SteamLogTail.cs',
                       'SteamAvatarRequests.cs', 'SteamPeerCommandLoop.cs', 'TrackerJson.cs')
            command = [str(CSC), '/nologo', '/target:exe', '/platform:x64', '/main:TrackerSteamPeers',
                       '/out:' + str(harness), '/reference:System.Drawing.dll', '/reference:' + str(library)]
            command.extend(str(PEERS / name) for name in sources)
            command.extend(str(ROOT / 'tests' / 'support' / name) for name in
                           ('steam_ping_etw_harness.cs', 'steam_ping_game_lifecycle_harness.cs'))
            result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(harness), 'synthetic', '1', 'test-pipe'], cwd=directory,
                                    capture_output=True, text=True, encoding='utf-8-sig', timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual([json.loads(line)['status'] for line in result.stdout.splitlines()],
                             ['waiting_log', 'game_closed'] * 3)

    def test_presence_and_cleanup_even_when_one_disposal_fails(self):
        with tempfile.TemporaryDirectory(prefix='tracker-game-process-test-') as folder:
            directory = Path(folder)
            harness = directory / 'game-process-disposal.exe'
            dependencies = ('Steamworks.NET.dll', 'Microsoft.Diagnostics.Tracing.TraceEvent.dll',
                            'Microsoft.Diagnostics.FastSerialization.dll', 'OSExtensions.dll')
            for name in dependencies:
                shutil.copyfile(PEERS / name, directory / name)
            sources = ('TrackerSteamPeers.cs', 'ETWPingMonitor.cs', 'SteamLogTail.cs',
                       'SteamAvatarRequests.cs', 'SteamPeerCommandLoop.cs', 'NativeSteamPipes.cs', 'TrackerJson.cs')
            command = [str(CSC), '/nologo', '/target:exe', '/platform:x64',
                       '/main:SteamGameProcessDisposalHarness', '/out:' + str(harness),
                       '/reference:System.Drawing.dll']
            command.extend('/reference:' + str(directory / name) for name in dependencies)
            command.extend(str(PEERS / name) for name in sources)
            command.append(str(ROOT / 'tests' / 'support' / 'steam_game_process_disposal_harness.cs'))
            result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([str(harness)], capture_output=True, text=True, errors='replace', timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
